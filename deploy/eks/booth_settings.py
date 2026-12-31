#!/usr/bin/env python3
"""Write the booth's settings into a Toolkit Manager env folder (default env/local).

    python3 booth_settings.py [ENV_DIR] [--allow-namespace NAME]... [--domain D [--tls-cert F --tls-key F]]

--domain sets the platform's domain (default blackjack.example.com). With --tls-cert and --tls-key (paths
inside the Toolkit Manager container), the gateway serves that certificate (gateway_tls_mode custom);
without them, its own self-signed one.

--allow-namespace adds a demo's namespace to the ones LiteLLM admits (cluster.sh new-demo uses it).
Namespaces added this way stay: the list keeps every entry already in it, so later runs never drop one.

Run inside the Toolkit Manager container, from its checkout, after `init agent-toolkit`.
cluster.sh install runs it before every install. It only changes the lines it owns, keeps
every comment and other setting, and is safe to run again: a second run changes nothing.
Standard library only, so it runs on the container's system Python.
"""
import re
import sys
from pathlib import Path

# file -> top-level key -> value, as YAML text. Why each one: deploy/eks/reference.md, "What install sets, and why".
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
    "qwen3-4b": {"cpu": "8", "node_selector": "{ booth/model-slot: a }", "runtime": None},
    "qwen3guard": {"cpu": "8", "node_selector": "{ booth/model-slot: a }"},
    # Its own Intel® Inference Microservices image (inference-xeon-meta-llama-llama-3.1-8b-instruct:0.1.0)
    # refuses the gated model without HF_TOKEN in the pod, even with the weights downloaded (fixed on
    # inference-toolkit release-1.2 by PR #104, not on main yet). The generic image serves the weights.
    # cpu 6, not 16: node b is the one with more platform pods (Langfuse, LiteLLM, monitoring, pgvector), and
    # their shared pool can take up to 9 of its 16 physical cores, so the NRI pre-flight finds only ~7 free.
    "llama-3-1-8b": {"cpu": "6", "node_selector": "{ booth/model-slot: b }",
                     "image": "docker.io/intel/inference-xeon-base:0.1.0", "runtime": None},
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


def allow_namespace(lines: list[str], namespace: str = AGENT_NAMESPACE, mark: str = MARK) -> bool:
    """Add a namespace to litellm_allowed_namespaces, keeping the entries already there."""
    for i, line in enumerate(lines):
        if re.match(rf"{ALLOWED_KEY}:(\s|$)", line):
            end = block_end(lines, i)
            items = [l for l in lines[i + 1:end] if l.lstrip().startswith("- ")]
            if line.split("#", 1)[0].strip() != f"{ALLOWED_KEY}:" or not items:
                raise SystemExit(f"{ALLOWED_KEY} is not a block list in config.agent-toolkit.yaml; add "
                                 f"{namespace} to it by hand")
            if any(l.split("#", 1)[0].strip().lstrip("- ").strip().strip('"') == namespace.strip('"') for l in items):
                return False
            indent = items[-1][: len(items[-1]) - len(items[-1].lstrip())]
            last = max(j for j in range(i + 1, end) if lines[j].lstrip().startswith("- "))
            lines.insert(last + 1, f"{indent}- {namespace}{mark}")
            return True
    lines += [f"{ALLOWED_KEY}:"] + [f"  - {n}" for n in ALLOWED_DEFAULT] + [f"  - {namespace}{mark}"]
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
        if value is None:  # drop the key
            if at is not None:
                del lines[at]
                end -= 1
                changed = True
            continue
        if at is None:
            lines.insert(start + 1, want)
            end += 1
            changed = True
        elif lines[at].split("#", 1)[0].rstrip() != want.split("#", 1)[0].rstrip():
            lines[at] = want
            changed = True
    return changed


def main() -> None:
    args = sys.argv[1:]
    extra = []
    opts = {}
    for flag in ("--domain", "--tls-cert", "--tls-key"):
        if flag in args:
            i = args.index(flag)
            if i + 1 >= len(args):
                raise SystemExit(f"{flag} needs a value")
            opts[flag] = args[i + 1]
            del args[i:i + 2]
    domain = opts.get("--domain", "blackjack.example.com")
    if not re.fullmatch(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+", domain):
        raise SystemExit(f"--domain needs a domain name, got {domain!r}")
    if ("--tls-cert" in opts) != ("--tls-key" in opts):
        raise SystemExit("--tls-cert and --tls-key go together")
    glob = SETTINGS["global_config.yaml"]
    glob["base_domain_name"] = f'"{domain}"'
    if "--tls-cert" in opts:
        glob.update(gateway_tls_mode='"custom"', gateway_tls_cert_file=f'"{opts["--tls-cert"]}"',
                    gateway_tls_key_file=f'"{opts["--tls-key"]}"')
    else:
        glob["gateway_tls_mode"] = '"selfsigned"'
    while "--allow-namespace" in args:
        i = args.index("--allow-namespace")
        name = args[i + 1] if i + 1 < len(args) else ""
        if not re.fullmatch(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?", name):
            raise SystemExit(f"--allow-namespace needs a Kubernetes namespace name, got {name!r}")
        extra.append(f'"{name}"')
        del args[i:i + 2]
    env = Path(args[0] if args else "env/local")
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
                for namespace in extra:
                    changed |= allow_namespace(lines, namespace, "   # a demo (cluster.sh new-demo)")
        if changed:
            path.write_text("\n".join(lines) + "\n")
        print(f"  {path}: {'updated' if changed else 'already set'}")


if __name__ == "__main__":
    main()
