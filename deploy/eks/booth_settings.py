#!/usr/bin/env python3
"""Write the booth's settings into a Toolkit Manager env folder (default env/local).

    python3 booth_settings.py [ENV_DIR]

Run inside the Toolkit Manager container, from its checkout, after `init agent-toolkit`.
cluster.sh install runs it before every install. It only changes the lines it owns, keeps
every comment and other setting, and is safe to run again: a second run changes nothing.
Standard library only, so it runs on the container's system Python.
"""
import re
import sys
from pathlib import Path

# file -> top-level key -> value, as YAML text. Why each one: deploy/eks/README.md, "What cluster.sh install sets, and why".
SETTINGS = {
    "global_config.yaml": {
        "existing_kubernetes": '"/work/eks-kubeconfig"',
        "storage_backend": "custom",
        "storage_custom_storageclass": '"efs-sc"',
        "postgresql_storage_class": '"gp3"',
        "seaweedfs_max_volumes": "10",
        "metallb_enabled": "false",
        "base_domain_name": '"blackjack.example.com"',
        "kubernetes_cpu_policy": '"nri-balloons"',
    },
    "config.inference.yaml": {
        "langfuse_pin_issuer_host": "false",
        "litellm_reconcile": "true",
    },
    "config.agent-toolkit.yaml": {
        "llm_services_autodeploy_models": '["qwen3-4b", "llama-3-1-8b"]',
        "hybrid_router_tier_candidates": "{SIMPLE: [qwen3-4b], COMPLEX: [llama-3-1-8b]}",
        "pgvector_storage_class": '"gp3"',
    },
}

# LiteLLM accepts mesh traffic only from these namespaces; the agent's must be one of them.
ALLOWED_KEY = "litellm_allowed_namespaces"
ALLOWED_DEFAULT = [
    "\"{{ gateway_namespace | default('envoy-gateway-system') }}\"",
    "\"{{ litellm_namespace | default('litellm') }}\"",
    '"{{ agent_sandbox_namespace }}"',
    '"{{ kuberay_namespace }}"',
]
AGENT_NAMESPACE = '"blackjack-booth"'

# models.yaml: each model on fixed, whole physical cores (cluster.sh up labels the nodes).
MODELS = {
    "qwen3-4b": {"cpu": "8", "node_selector": "{ booth/model-slot: a }"},
    "qwen3guard": {"cpu": "8", "node_selector": "{ booth/model-slot: a }"},
    "llama-3-1-8b": {"cpu": "16", "node_selector": "{ booth/model-slot: b }"},
}

MARK = "   # booth"


def block_end(lines: list[str], start: int) -> int:
    """Index after the indented (or blank/comment) lines that belong to the key at `start`."""
    i = start + 1
    while i < len(lines) and (lines[i].startswith((" ", "\t", "#")) or not lines[i].strip()):
        i += 1
    while i > start + 1 and (not lines[i - 1].strip() or lines[i - 1].startswith("#")):
        i -= 1  # trailing blanks and comments belong to whatever follows
    return i


def same_value(text: str, value: str) -> bool:
    """True when a value written as a block (lines) means the same as `value` written inline."""
    norm = lambda t: re.sub(r"[\s{},'\"]", "", "\n".join(l.split("#", 1)[0] for l in t.splitlines()))
    return norm(text) == norm(value)


def set_key(lines: list[str], key: str, value: str) -> bool:
    """Set a top-level key to an inline value, replacing a block value; append it if missing."""
    want = f"{key}: {value}{MARK}"
    for i, line in enumerate(lines):
        if re.match(rf"{re.escape(key)}:(\s|$)", line):
            end = block_end(lines, i)
            current = "\n".join([line.split(":", 1)[1]] + lines[i + 1:end])
            if same_value(current, value):
                return False
            lines[i:end] = [want]
            return True
    lines.append(want)
    return True


def allow_namespace(lines: list[str]) -> bool:
    """Add the agent's namespace to litellm_allowed_namespaces, keeping the entries already there."""
    for i, line in enumerate(lines):
        if re.match(rf"{ALLOWED_KEY}:(\s|$)", line):
            end = block_end(lines, i)
            items = [l for l in lines[i + 1:end] if l.lstrip().startswith("- ")]
            if line.split("#", 1)[0].strip() != f"{ALLOWED_KEY}:" or not items:
                raise SystemExit(f"{ALLOWED_KEY} is not a block list in config.agent-toolkit.yaml; add "
                                 f"{AGENT_NAMESPACE} to it by hand")
            if any(AGENT_NAMESPACE.strip('"') in l for l in items):
                return False
            indent = items[-1][: len(items[-1]) - len(items[-1].lstrip())]
            last = max(j for j in range(i + 1, end) if lines[j].lstrip().startswith("- "))
            lines.insert(last + 1, f"{indent}- {AGENT_NAMESPACE}{MARK}")
            return True
    lines += [f"{ALLOWED_KEY}:"] + [f"  - {n}" for n in ALLOWED_DEFAULT] + [f"  - {AGENT_NAMESPACE}{MARK}"]
    return True


def set_model(lines: list[str], name: str, fields: dict[str, str]) -> bool:
    """Set fields inside the `- name: <name>` entry of models.yaml."""
    start = next((i for i, l in enumerate(lines) if re.match(rf"\s*- name:\s*{re.escape(name)}\s*(#|$)", l)), None)
    if start is None:
        raise SystemExit(f"models.yaml has no model named {name}; run init agent-toolkit first")
    indent = " " * (len(lines[start]) - len(lines[start].lstrip()) + 2)
    end = start + 1
    while end < len(lines) and (lines[end].startswith(indent) or not lines[end].strip()) \
            and not re.match(r"\s*- name:", lines[end]):
        end += 1
    changed = False
    for key, value in fields.items():
        want = f"{indent}{key}: {value}{MARK}"
        at = next((j for j in range(start + 1, end) if re.match(rf"{indent}{key}:", lines[j])), None)
        if at is None:
            lines.insert(start + 1, want)
            end += 1
            changed = True
        elif lines[at].split("#", 1)[0].rstrip() != want.split("#", 1)[0].rstrip():
            lines[at] = want
            changed = True
    return changed


def main() -> None:
    env = Path(sys.argv[1] if len(sys.argv) > 1 else "env/local")
    files = list(SETTINGS) + ["models.yaml"]
    missing = [f for f in files if not (env / f).is_file()]
    if missing:
        raise SystemExit(f"{env} has no {', '.join(missing)}: run ./toolkit_manager.sh init agent-toolkit first")
    for name in files:
        path = env / name
        lines = path.read_text().splitlines()
        changed = False
        if name == "models.yaml":
            for model, fields in MODELS.items():
                changed |= set_model(lines, model, fields)
        else:
            for key, value in SETTINGS[name].items():
                changed |= set_key(lines, key, value)
            if name == "config.agent-toolkit.yaml":
                changed |= allow_namespace(lines)
        if changed:
            path.write_text("\n".join(lines) + "\n")
        print(f"  {path}: {'updated' if changed else 'already set'}")


if __name__ == "__main__":
    main()
