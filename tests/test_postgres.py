"""PostgresStore against a real PostgreSQL. Skipped unless KEYSTONE_PG_HOST is set (CI runs a postgres service).

The password comes through the same injectable secret reader the instances use, so the rotation path is real:
PostgreSQL rejects a stale password and the store reads the secret again.
"""

import json
import os
import sys
import threading
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "instance"))
import keystone_app as app  # noqa: E402

HOST = os.environ.get("KEYSTONE_PG_HOST")
pytestmark = pytest.mark.skipif(not HOST, reason="KEYSTONE_PG_HOST not set")

USER = os.environ.get("KEYSTONE_PG_USER", "postgres")
PASSWORD = os.environ.get("KEYSTONE_PG_PASSWORD", "postgres")
DBNAME = os.environ.get("KEYSTONE_PG_DB", "postgres")


def make_store(passwords=None, calls=None):
    """A store whose secret reader returns the given passwords in turn (the last one repeats)."""
    seq = list(passwords or [PASSWORD])

    def read():
        if calls is not None:
            calls.append(1)
        return {"username": USER, "password": seq.pop(0) if len(seq) > 1 else seq[0]}

    return app.PostgresStore(HOST, DBNAME, "arn:test", "us-east-2", sslmode="disable", read_secret=read)


@pytest.fixture(autouse=True)
def clean_table():
    import psycopg2

    conn = psycopg2.connect(host=HOST, dbname=DBNAME, user=USER, password=PASSWORD)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute("DROP TABLE IF EXISTS notes")
    conn.close()


def test_notes_round_trip_creates_the_schema():
    store = make_store()
    store.ping()
    ids = [store.add(f"note {i}", "i-a") for i in range(3)]
    notes, total = store.recent()
    assert total == 3 and [n["id"] for n in notes] == list(reversed(ids))
    assert notes[0] == {"id": ids[-1], "text": "note 2", "instance": "i-a"}


def test_instances_starting_together_create_the_table_once():
    stores = [make_store() for _ in range(6)]
    errors = []

    def first_write(s, i):
        try:
            s.add(f"from {i}", f"i-{i}")
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=first_write, args=(s, i)) for i, s in enumerate(stores)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert stores[0].recent()[1] == 6


def test_a_rotated_password_is_read_again():
    calls = []
    store = make_store(passwords=["stale-password", PASSWORD], calls=calls)
    store.ping()
    assert len(calls) == 2  # first read gave the stale password; PostgreSQL refused it; second read worked
    store.ping()
    assert len(calls) == 2  # cached from then on


def test_the_api_end_to_end_on_a_real_database():
    identity = {"instance": "i-int", "az": "us-east-2b"}
    srv = ThreadingHTTPServer(("127.0.0.1", 0), app.make_handler(make_store(), identity))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        req = urllib.request.Request(base + "/api/notes", data=json.dumps({"text": "hello"}).encode(), method="POST")
        with urllib.request.urlopen(req, timeout=5) as r:
            assert r.status == 201
        with urllib.request.urlopen(base + "/ready", timeout=5) as r:
            assert r.status == 200
        with urllib.request.urlopen(base + "/api/notes", timeout=5) as r:
            body = json.loads(r.read())
        assert body["total"] == 1 and body["notes"][0]["instance"] == "i-int"
    finally:
        srv.shutdown()
