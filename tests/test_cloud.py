import copy

import pytest

from office_climate.cloud import ROOT, Cloud, FirebaseGateway, identifier
from office_climate.compression import package, payload, restore


class MemoryGateway:
    def __init__(self):
        self.data = {}
        self.writes = 0
        self.failure = False

    def get(self, path, shallow=False):
        node = self.data
        for key in path.split("/"):
            if not isinstance(node, dict) or key not in node:
                return None
            node = node[key]
        return (
            {k: True for k in node} if shallow and isinstance(node, dict) else copy.deepcopy(node)
        )

    def set(self, path, value):
        self.writes += 1
        if self.failure and "/parts/" in path:
            raise ValueError("Injected transport failure")
        parts = path.split("/")
        node = self.data
        for key in parts[:-1]:
            node = node.setdefault(key, {})
        node[parts[-1]] = copy.deepcopy(value)


def test_upload_latest_download_and_idempotency(dataset):
    config, _, _, frame = dataset
    raw = payload("run", frame, config)
    bundle = package(raw, "bzip2")
    gateway = MemoryGateway()
    cloud = Cloud(gateway)
    assert cloud.check()["runs"] == 0
    receipt = cloud.upload(bundle)
    downloaded, manifest = cloud.download()
    assert downloaded == raw
    assert manifest["verified"]
    assert manifest["origin"] == "Test transport"
    assert receipt["origin"] == "Test transport"
    assert cloud.check()["runs"] == 1
    cloud.upload(bundle)
    assert cloud.check()["runs"] == 1
    assert restore(cloud._bundle("run", receipt["transfer_id"])) == raw


def test_interrupted_upload_does_not_publish_latest(dataset):
    config, _, _, frame = dataset
    gateway = MemoryGateway()
    gateway.failure = True
    cloud = Cloud(gateway)
    with pytest.raises(ValueError):
        cloud.upload(package(payload("run", frame, config), "gzip"))
    assert gateway.get(ROOT + "/latest") is None
    with pytest.raises(ValueError, match="No verified"):
        cloud.download()


def test_project_preserves_failure_diagnostics(tmp_path):
    from office_climate.config import Config
    from office_climate.project import Project

    gateway = MemoryGateway()
    gateway.failure = True
    project = Project(tmp_path)
    result = project.check(Config(days=1, step_minutes=60, repeats=1), Cloud(gateway))
    assert result["firebase"]["status"] == "failed"
    assert result["local"]["package_verified"]
    assert (tmp_path / "verification-results.zip").is_file()


def test_tampered_latest_pointer_is_rejected(dataset):
    config, _, _, frame = dataset
    gateway = MemoryGateway()
    cloud = Cloud(gateway)
    cloud.upload(package(payload("run", frame, config), "gzip"))
    pointer = gateway.get(ROOT + "/latest")
    pointer["raw_sha256"] = "bad"
    gateway.set(ROOT + "/latest", pointer)
    with pytest.raises(ValueError, match="pointer"):
        cloud.download()


@pytest.mark.parametrize("value", ["../run", "run/child", ".", "", "a.b", "x" * 81])
def test_cloud_paths_are_validated(value):
    with pytest.raises(ValueError):
        identifier(value)


@pytest.mark.parametrize(
    "url",
    [
        "http://x.firebaseio.com",
        "https://example.com",
        "https://x.firebaseio.com/path",
        "https://x.firebaseio.com#fragment",
    ],
)
def test_gateway_rejects_non_database_urls(url):
    with pytest.raises(ValueError):
        FirebaseGateway(url, service_account={})


def test_gateway_rejects_wrong_project():
    with pytest.raises(ValueError, match="office-climate"):
        FirebaseGateway(
            service_account={"type": "service_account", "project_id": "another_project"}
        )
