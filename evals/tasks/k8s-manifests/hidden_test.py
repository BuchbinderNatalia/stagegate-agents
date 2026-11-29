# SPDX-License-Identifier: Apache-2.0
# Hidden acceptance tests: never shown to any session.
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
LABEL = {"app.kubernetes.io/name": "taskboard"}


def objects():
    found = []
    for path in sorted((ROOT / "k8s").glob("**/*.y*ml")):
        found += [d for d in yaml.safe_load_all(path.read_text()) if d]
    return found


def get(kind):
    matches = [o for o in objects() if o.get("kind") == kind]
    assert len(matches) == 1, f"expected one {kind}, found {len(matches)}"
    return matches[0]


@pytest.fixture
def deployment():
    return get("Deployment")


@pytest.fixture
def container(deployment):
    containers = deployment["spec"]["template"]["spec"]["containers"]
    assert len(containers) == 1
    return containers[0]


def test_objects_and_namespace():
    assert get("Namespace")["metadata"]["name"] == "taskboard"
    for kind in ("Deployment", "Service", "PodDisruptionBudget"):
        meta = get(kind)["metadata"]
        assert meta["name"] == "taskboard" and meta.get("namespace") == "taskboard", kind


def test_deployment_basics(deployment, container):
    spec = deployment["spec"]
    assert spec["replicas"] == 2
    assert spec["selector"]["matchLabels"] == LABEL
    assert LABEL.items() <= spec["template"]["metadata"]["labels"].items()
    assert container["image"] == "registry.example.com/taskboard:0.1.0"


def test_port_env_and_volume(deployment, container):
    assert {"containerPort": 8000, "name": "http"}.items() <= container["ports"][0].items()
    env = {e["name"]: e.get("value") for e in container.get("env", [])}
    assert env == {"HOST": "0.0.0.0", "PORT": "8000", "TASKBOARD_DB": "/data/taskboard.db"}  # noqa: S104
    mounts = {m["mountPath"]: m["name"] for m in container["volumeMounts"]}
    volumes = {v["name"]: v for v in deployment["spec"]["template"]["spec"]["volumes"]}
    assert "emptyDir" in volumes[mounts["/data"]]


def test_probes_and_resources(container):
    for probe in ("readinessProbe", "livenessProbe"):
        get_ = container[probe]["httpGet"]
        assert get_["path"] == "/health" and get_["port"] in ("http", 8000), probe
    for section in ("requests", "limits"):
        assert {"cpu", "memory"} <= set(container["resources"][section]), section


def test_security(deployment, container):
    pod = deployment["spec"]["template"]["spec"]
    merged = {**pod.get("securityContext", {}), **container.get("securityContext", {})}
    assert merged.get("runAsNonRoot") is True and merged.get("runAsUser") == 10001
    sc = container["securityContext"]
    assert sc["allowPrivilegeEscalation"] is False and sc["readOnlyRootFilesystem"] is True
    assert sc["capabilities"]["drop"] == ["ALL"]
    assert pod.get("automountServiceAccountToken") is False


def test_service_and_pdb():
    service = get("Service")["spec"]
    assert service.get("type", "ClusterIP") == "ClusterIP"
    assert service["selector"] == LABEL
    port = service["ports"][0]
    assert port["port"] == 80 and port["targetPort"] in ("http", 8000)
    pdb = get("PodDisruptionBudget")["spec"]
    assert pdb["minAvailable"] == 1 and pdb["selector"]["matchLabels"] == LABEL
