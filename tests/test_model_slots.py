"""cluster.sh gives model slot a (two 8-core models) to the node with fewer CPU requests."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "deploy/eks/cluster.sh"
pytestmark = pytest.mark.skipif(not (shutil.which("jq") and shutil.which("bash")), reason="needs bash and jq")


def label(tmp_path, pods, labels=(None, None), models=()):
    """Run label_model_slots with a fake kubectl; returns its output."""
    source = SCRIPT.read_text()
    functions = "\n".join(re.search(rf"^{name}\(\) \{{\n.*?^\}}\n", source, re.S | re.M).group(0)
                          for name in ("label_model_slots", "nodes_by_load"))
    nodes = {"items": [{"metadata": {"name": n, "labels": {"booth/model-slot": s} if s else {}}}
                       for n, s in zip(("n1", "n2"), labels)]}
    items = [{"metadata": {"namespace": ns},
              "spec": {"nodeName": node, "containers": [{"resources": {"requests": {"cpu": c}} if c else {}} for c in cpus]}}
             for ns, node, cpus in pods]
    (tmp_path / "models.json").write_text(json.dumps({"items": list(models)}))
    (tmp_path / "nodes.json").write_text(json.dumps(nodes))
    (tmp_path / "pods.json").write_text(json.dumps({"items": items}))
    fake = f'''set -euo pipefail
say() {{ :; }}
k() {{ case "$*" in
  "get nodes"*jsonpath*) printf 'n2\\nn1\\n' ;;
  "get nodes"*) cat "{tmp_path}/nodes.json" ;;
  "get pods -n llm-inference"*) cat "{tmp_path}/models.json" ;;
  "get pods -A"*) cat "{tmp_path}/pods.json" ;;
  "label node"*) echo "$3 $4" ;;
esac; }}
'''
    run = subprocess.run(["bash", "-c", fake + functions + "label_model_slots"], capture_output=True, text=True, timeout=20)
    assert run.returncode == 0, run.stderr
    return run.stdout


def test_slot_a_goes_to_the_less_loaded_node(tmp_path):
    out = label(tmp_path, [("langfuse", "n1", ["2", "250m"]), ("istio-system", "n2", ["500m", None])], labels=("a", "b"))
    assert out.splitlines() == ["n2 booth/model-slot=a", "n1 booth/model-slot=b"]


def test_the_models_own_pods_do_not_count(tmp_path):
    out = label(tmp_path, [("llm-inference", "n1", ["8"]), ("litellm", "n2", ["2"]), ("litellm", None, ["4"])])
    assert out.splitlines() == ["n1 booth/model-slot=a", "n2 booth/model-slot=b"]


def test_equal_nodes_go_by_name(tmp_path):
    assert label(tmp_path, []).splitlines() == ["n1 booth/model-slot=a", "n2 booth/model-slot=b"]


def test_slots_stay_while_models_run(tmp_path):
    out = label(tmp_path, [("langfuse", "n1", ["2"])], labels=("a", "b"),
                models=[{"metadata": {"name": "qwen3-4b"}, "status": {"phase": "Running"}}])
    assert "stay as they are" in out and "booth/model-slot" not in out


def test_models_being_deleted_do_not_hold_the_slots(tmp_path):
    """Right after `up` clears the models, their pods still say Running."""
    out = label(tmp_path, [("langfuse", "n1", ["2"])], labels=("a", "b"),
                models=[{"metadata": {"name": "qwen3-4b", "deletionTimestamp": "2026-12-31T20:35:00Z"},
                         "status": {"phase": "Running"}}])
    assert out.splitlines() == ["n2 booth/model-slot=a", "n1 booth/model-slot=b"]
