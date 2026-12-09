"""Keystone app tier: a small notes API behind the load balancer.

Python 3.9 standard library plus psycopg2 (python3-psycopg2 on Amazon Linux 2023).

  GET  /health      liveness for the load balancer; never touches the database, so a database outage does not
                    make the load balancer drain every instance at once
  GET  /ready       readiness: one round trip to PostgreSQL
  GET  /api/notes   the 20 most recent notes and the total count
  POST /api/notes   {"text": "..."} (1-200 characters)
  GET  /work?ms=N   burns N ms of CPU (capped at 500) so the scaling drill can load the tier

Every JSON response says which instance and Availability Zone served it, so the drills can see the load
balancer spread traffic across both zones. The database password is read from Secrets Manager at first use and
read again if PostgreSQL rejects it (the managed secret rotates).
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

LOG = logging.getLogger("keystone")
MAX_WORK_MS = 500
MAX_TEXT = 200


class BadRequest(ValueError):
    pass


def validate_note(body: bytes) -> str:
    try:
        payload = json.loads(body or b"{}")
    except ValueError as exc:
        raise BadRequest("body must be JSON") from exc
    text = payload.get("text") if isinstance(payload, dict) else None
    if not isinstance(text, str) or not text.strip():
        raise BadRequest("text is required")
    text = text.strip()
    if len(text) > MAX_TEXT:
        raise BadRequest(f"text is longer than {MAX_TEXT} characters")
    return text


def burn(ms: int) -> int:
    """Busy-loop for up to MAX_WORK_MS milliseconds; returns the milliseconds actually spent."""
    ms = max(0, min(ms, MAX_WORK_MS))
    end = time.perf_counter() + ms / 1000
    x = 0
    while time.perf_counter() < end:
        x += 1
    return ms


def instance_identity(timeout: float = 1.0) -> dict:
    """Instance ID and AZ from IMDSv2; 'local' outside EC2."""
    base = "http://169.254.169.254/latest"
    try:
        req = urllib.request.Request(  # noqa: S310 (fixed IMDS URL)
            f"{base}/api/token", method="PUT", headers={"X-aws-ec2-metadata-token-ttl-seconds": "60"}
        )
        token = urllib.request.urlopen(req, timeout=timeout).read().decode()  # noqa: S310 (fixed IMDS URL)
        hdr = {"X-aws-ec2-metadata-token": token}

        def get(path: str) -> str:
            r = urllib.request.Request(f"{base}/meta-data/{path}", headers=hdr)  # noqa: S310
            return urllib.request.urlopen(r, timeout=timeout).read().decode()  # noqa: S310

        return {"instance": get("instance-id"), "az": get("placement/availability-zone")}
    except OSError:
        return {"instance": "local", "az": "local"}


class PostgresStore:
    """Notes in PostgreSQL, one short-lived connection per request (the tier is small and stateless)."""

    def __init__(
        self, host: str, dbname: str, secret_arn: str, region: str, sslmode: str = "require", read_secret=None
    ):
        self.host, self.dbname, self.secret_arn, self.region = host, dbname, secret_arn, region
        self.sslmode = sslmode
        self._read_secret = read_secret or self._read_secret_with_cli
        self._creds: dict | None = None
        self._lock = threading.Lock()
        self._schema_ready = False

    def _read_secret_with_cli(self) -> dict:
        out = subprocess.run(  # noqa: S603 (fixed argv, no shell)
            [  # noqa: S607 (the AWS CLI is on PATH on Amazon Linux)
                "aws",
                "secretsmanager",
                "get-secret-value",
                "--region",
                self.region,
                "--secret-id",
                self.secret_arn,
                "--query",
                "SecretString",
                "--output",
                "text",
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=15,
        )
        return json.loads(out.stdout)

    def _connect(self):
        import psycopg2  # imported here so the module loads without it (tests)

        for attempt in (1, 2):
            with self._lock:
                if self._creds is None:
                    self._creds = self._read_secret()
                creds = self._creds
            try:
                return psycopg2.connect(
                    host=self.host,
                    dbname=self.dbname,
                    user=creds["username"],
                    password=creds["password"],
                    sslmode=self.sslmode,
                    connect_timeout=3,
                )
            except psycopg2.OperationalError as exc:
                if attempt == 1 and "password authentication failed" in str(exc):
                    LOG.warning("database rejected the cached password; reading the secret again")
                    with self._lock:
                        self._creds = None
                    continue
                raise
        raise RuntimeError("unreachable")

    def _ensure_schema(self, conn) -> None:
        if self._schema_ready:
            return
        with conn.cursor() as cur:
            # Several instances start at once; the advisory lock serialises the CREATE.
            cur.execute("SELECT pg_advisory_xact_lock(4242)")
            cur.execute(
                "CREATE TABLE IF NOT EXISTS notes ("
                " id bigserial PRIMARY KEY,"
                " text varchar(200) NOT NULL,"
                " instance text NOT NULL,"
                " created_at timestamptz NOT NULL DEFAULT now())"
            )
        conn.commit()
        self._schema_ready = True

    def ping(self) -> None:
        conn = self._connect()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
        finally:
            conn.close()

    def add(self, text: str, instance: str) -> int:
        conn = self._connect()
        try:
            self._ensure_schema(conn)
            with conn.cursor() as cur:
                cur.execute("INSERT INTO notes (text, instance) VALUES (%s, %s) RETURNING id", (text, instance))
                note_id = cur.fetchone()[0]
            conn.commit()
            return note_id
        finally:
            conn.close()

    def recent(self) -> tuple[list[dict], int]:
        conn = self._connect()
        try:
            self._ensure_schema(conn)
            with conn.cursor() as cur:
                cur.execute("SELECT id, text, instance FROM notes ORDER BY id DESC LIMIT 20")
                rows = [{"id": r[0], "text": r[1], "instance": r[2]} for r in cur.fetchall()]
                cur.execute("SELECT count(*) FROM notes")
                total = cur.fetchone()[0]
            return rows, total
        finally:
            conn.close()


def make_handler(store, identity: dict):
    class Handler(BaseHTTPRequestHandler):
        server_version = "keystone"
        sys_version = ""

        def _send(self, code: int, payload: dict) -> None:
            body = json.dumps({**payload, **identity}).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Served-By", f"{identity['instance']} {identity['az']}")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802 (http.server naming)
            url = urlparse(self.path)
            if url.path == "/health":
                return self._send(200, {"status": "ok"})
            if url.path == "/work":
                try:
                    ms = int(parse_qs(url.query).get("ms", ["100"])[0])
                except ValueError:
                    return self._send(400, {"error": "ms must be an integer"})
                return self._send(200, {"worked_ms": burn(ms)})
            if url.path == "/ready":
                try:
                    store.ping()
                except Exception:  # noqa: BLE001 (any database failure means not ready)
                    LOG.exception("readiness check failed")
                    return self._send(503, {"status": "database unavailable"})
                return self._send(200, {"status": "ready"})
            if url.path == "/api/notes":
                try:
                    notes, total = store.recent()
                except Exception:  # noqa: BLE001
                    LOG.exception("listing notes failed")
                    return self._send(503, {"error": "database unavailable"})
                return self._send(200, {"notes": notes, "total": total})
            return self._send(404, {"error": "not found"})

        def do_POST(self) -> None:  # noqa: N802
            if urlparse(self.path).path != "/api/notes":
                return self._send(404, {"error": "not found"})
            length = int(self.headers.get("Content-Length") or 0)
            if length > 4096:
                return self._send(413, {"error": "body too large"})
            try:
                text = validate_note(self.rfile.read(length))
            except BadRequest as exc:
                return self._send(400, {"error": str(exc)})
            try:
                note_id = store.add(text, identity["instance"])
            except Exception:  # noqa: BLE001
                LOG.exception("saving a note failed")
                return self._send(503, {"error": "database unavailable"})
            return self._send(201, {"id": note_id})

        def log_message(self, fmt: str, *args) -> None:
            LOG.info("%s %s", self.address_string(), fmt % args)

    return Handler


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    store = PostgresStore(
        host=os.environ["DB_HOST"],
        dbname=os.environ.get("DB_NAME", "app"),
        secret_arn=os.environ["DB_SECRET_ARN"],
        region=os.environ["AWS_REGION"],
    )
    identity = instance_identity()
    bind = os.environ.get("BIND", "0.0.0.0")
    port = int(os.environ.get("PORT", "8080"))
    server = ThreadingHTTPServer((bind, port), make_handler(store, identity))
    LOG.info("listening on %s:%s as %s in %s", bind, port, identity["instance"], identity["az"])
    server.serve_forever()


if __name__ == "__main__":
    main()
