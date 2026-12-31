"""Loopback auth, isolation, capacity, cleanup and telemetry checks."""

import json
import os
import socket
import subprocess
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import urlsplit

from websockets.exceptions import ConnectionClosedOK, InvalidHandshake, InvalidStatus
from websockets.sync.client import connect

BIN = Path(__file__).resolve().parents[1] / "bloodstream"
TOKEN = "fixture-abcdefghijklmnopqrst"
env = dict(
    os.environ,
    BLOODSTREAM_PORT="0",
    BLOODSTREAM_TOKEN="",
    BLOODSTREAM_MAX_SESSIONS="2",
    BLOODSTREAM_JSON_LOGS="1",
)
assert (
    subprocess.run(
        [BIN, "stream-mock", "--bind-all"],
        env=env,
        timeout=3,
        check=False,
        capture_output=True,
    ).returncode
    != 0
)
env["BLOODSTREAM_TOKEN"] = TOKEN


def client(token=TOKEN):
    return connect(
        url,
        additional_headers={"Authorization": "Bearer " + token},
        open_timeout=2,
        close_timeout=2,
        proxy=None,
    )


def rejected(token, status=None):
    try:
        with client(token):
            raise AssertionError("Unexpected upgrade")
    except InvalidStatus as exc:
        if status is not None:
            assert exc.response.status_code == status, exc.response
    except (InvalidHandshake, ConnectionResetError):
        if status is not None:
            raise


def turn(ws):
    ws.send(b"\x00\x10" * 320)
    ws.send("turn_end")
    total = 0
    while (data := ws.recv(timeout=2)) != "turn_done":
        assert isinstance(data, bytes)
        total += len(data)
    assert total == 11520


with subprocess.Popen(
    [BIN, "stream-mock", "--serve"],
    env=env,
    text=True,
    stdout=subprocess.PIPE,
    stderr=subprocess.PIPE,
) as proc:
    try:
        url = proc.stdout.readline().split()[-1]
        port = urlsplit(url).port
        health = HTTPConnection("127.0.0.1", port, timeout=2)
        health.request("GET", "/healthz")
        assert health.getresponse().read() == b"ok"
        health.close()
        rejected("incorrect")
        with client() as a:
            with socket.create_connection(("127.0.0.1", port)) as slow:
                slow.sendall(b"GET /")
                rejected(TOKEN, 503)
                turn(a)
            with client() as b:
                a.send("interrupt")
                assert a.recv(timeout=2) == "interrupted"
                turn(b)
            turn(a)
        logs = [json.loads(proc.stderr.readline()) for _ in range(3)]
        assert [x["turn"] for x in logs] == [1, 1, 2], logs
        assert all(x["pcm_bytes"] == 11520 for x in logs)
        assert TOKEN not in str(logs)
        with client() as draining:
            for _ in range(10):
                draining.send(b"\x00\x10" * 320)
            draining.send("turn_end")
            draining.send("end")
            # The final reply drains in full, even when the control frames
            # arrive together and the input spans multiple dispatch budgets.
            for _ in range(12):
                assert len(draining.recv(timeout=2)) == 960
            assert draining.recv(timeout=2) == "turn_done"
            try:
                draining.recv(timeout=2)
            except ConnectionClosedOK:
                pass
            else:
                raise AssertionError("Expected graceful close after drain")
        print("Session isolation, limits, auth, health and JSON logs passed")
    finally:
        proc.terminate()
