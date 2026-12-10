import json
import sys
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "instance"))
import keystone_app as app  # noqa: E402


class FakeStore:
    def __init__(self, healthy=True):
        self.healthy = healthy
        self.notes = []

    def ping(self):
        if not self.healthy:
            raise ConnectionError("db down")

    def add(self, text, instance):
        if not self.healthy:
            raise ConnectionError("db down")
        self.notes.append({"id": len(self.notes) + 1, "text": text, "instance": instance})
        return len(self.notes)

    def recent(self):
        if not self.healthy:
            raise ConnectionError("db down")
        return list(reversed(self.notes))[:20], len(self.notes)


@pytest.fixture
def serve():
    servers = []

    def start(store):
        identity = {"instance": "i-test", "az": "us-east-2a"}
        srv = ThreadingHTTPServer(("127.0.0.1", 0), app.make_handler(store, identity))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        servers.append(srv)
        return f"http://127.0.0.1:{srv.server_address[1]}"

    yield start
    for s in servers:
        s.shutdown()


def call(url, data=None):
    req = urllib.request.Request(url, data=data, method="POST" if data is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read()), r.headers
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read()), e.headers


def test_health_does_not_touch_the_database(serve):
    base = serve(FakeStore(healthy=False))
    status, body, headers = call(base + "/health")
    assert status == 200 and body["status"] == "ok"
    assert body["az"] == "us-east-2a" and headers["X-Served-By"] == "i-test us-east-2a"


def test_ready_reflects_the_database(serve):
    assert call(serve(FakeStore()) + "/ready")[0] == 200
    assert call(serve(FakeStore(healthy=False)) + "/ready")[0] == 503


def test_notes_round_trip(serve):
    store = FakeStore()
    base = serve(store)
    for i in range(3):
        status, body, _ = call(base + "/api/notes", json.dumps({"text": f"note {i}"}).encode())
        assert status == 201 and body["id"] == i + 1
    status, body, _ = call(base + "/api/notes")
    assert status == 200 and body["total"] == 3 and body["notes"][0]["text"] == "note 2"


@pytest.mark.parametrize("payload", [b"not json", b"{}", b'{"text": "   "}', json.dumps({"text": "x" * 201}).encode()])
def test_invalid_notes_are_rejected(serve, payload):
    status, body, _ = call(serve(FakeStore()) + "/api/notes", payload)
    assert status == 400 and "error" in body


def test_database_failure_is_a_503_not_a_crash(serve):
    base = serve(FakeStore(healthy=False))
    assert call(base + "/api/notes")[0] == 503
    assert call(base + "/api/notes", b'{"text": "hi"}')[0] == 503


def test_work_is_capped(serve):
    base = serve(FakeStore())
    status, body, _ = call(base + "/work?ms=5000")
    assert status == 200 and body["worked_ms"] == app.MAX_WORK_MS
    assert call(base + "/work?ms=abc")[0] == 400


def test_unknown_paths_are_404(serve):
    base = serve(FakeStore())
    assert call(base + "/admin")[0] == 404
    assert call(base + "/health", b"{}")[0] == 404


def test_identity_outside_ec2_is_local(monkeypatch):
    # CI runners can themselves be EC2 instances, so make the metadata service unreachable explicitly.
    def unreachable(*_args, **_kwargs):
        raise OSError("no instance metadata service")

    monkeypatch.setattr(app.urllib.request, "urlopen", unreachable)
    assert app.instance_identity(timeout=0.2) == {"instance": "local", "az": "local"}
