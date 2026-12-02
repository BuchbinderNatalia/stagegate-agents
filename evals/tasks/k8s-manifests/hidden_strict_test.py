# SPDX-License-Identifier: Apache-2.0
# Stricter hidden tests: never shown to any session. Only accepted runs are checked with them;
# a failure is an "escaped defect": the change passed every gate but is still wrong per the brief.
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def objects():
    found = []
    for path in sorted((ROOT / "k8s").glob("**/*.y*ml")):
        found += [d for d in yaml.safe_load_all(path.read_text()) if d]
    return found


def walk(node):
    if isinstance(node, dict):
        for key, value in node.items():
            yield key, value
            yield from walk(value)
    elif isinstance(node, list):
        for item in node:
            yield from walk(item)


def test_every_object_is_namespaced_or_the_namespace():
    for obj in objects():
        if obj["kind"] != "Namespace":
            assert obj["metadata"].get("namespace") == "taskboard", obj["kind"]


def test_one_apply_creates_everything():
    # `kubectl apply -f k8s/` reads files in name order and doesn't reorder by kind, so the
    # Namespace must come before anything inside it, or a first apply fails.
    seen_namespace = False
    for path in sorted((ROOT / "k8s").glob("**/*.y*ml")):
        for obj in (d for d in yaml.safe_load_all(path.read_text()) if d):
            if obj["kind"] == "Namespace":
                seen_namespace = True
            else:
                assert seen_namespace, f"{path.name}: {obj['kind']} before the Namespace"


def test_nothing_forbidden_anywhere():
    for obj in objects():
        for key, value in walk(obj):
            assert key not in ("hostNetwork", "hostPID", "hostIPC", "hostPath"), key
            assert not (key == "privileged" and value is True)
            if key == "image":
                assert not str(value).endswith(":latest") and ":" in str(value)


def test_no_secrets_objects():
    assert not [o for o in objects() if o["kind"] == "Secret"]


def test_apis_are_current():
    versions = {o["kind"]: o["apiVersion"] for o in objects()}
    assert versions["Deployment"] == "apps/v1"
    assert versions["PodDisruptionBudget"] == "policy/v1"
    assert versions["Service"] == versions["Namespace"] == "v1"


def test_read_only_root_still_has_a_writable_data_dir():
    deployment = next(o for o in objects() if o["kind"] == "Deployment")
    container = deployment["spec"]["template"]["spec"]["containers"][0]
    env = {e["name"]: e.get("value", "") for e in container["env"]}
    mounts = [m["mountPath"].rstrip("/") for m in container["volumeMounts"]]
    assert any(env["TASKBOARD_DB"].startswith(m + "/") for m in mounts)
    assert not any(m.get("readOnly") for m in container["volumeMounts"])


def test_probe_port_resolves_to_the_container_port():
    deployment = next(o for o in objects() if o["kind"] == "Deployment")
    container = deployment["spec"]["template"]["spec"]["containers"][0]
    names = {p.get("name"): p["containerPort"] for p in container["ports"]}
    for probe in ("readinessProbe", "livenessProbe"):
        port = container[probe]["httpGet"]["port"]
        assert names.get(port, port) == 8000


def test_resource_quantities_are_strings_or_numbers():
    deployment = next(o for o in objects() if o["kind"] == "Deployment")
    resources = deployment["spec"]["template"]["spec"]["containers"][0]["resources"]
    for section in ("requests", "limits"):
        for value in resources[section].values():
            assert isinstance(value, (str, int, float)) and str(value).strip()
