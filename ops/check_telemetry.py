"""Offline smoke test against a loopback OTLP collector."""

import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from opentelemetry.proto.collector.metrics.v1.metrics_service_pb2 import (
    ExportMetricsServiceRequest,
)
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
)
from telemetry import summary

TURN = {
    "turn": 12,
    "stt_ms": 3,
    "first_token_ms": 6,
    "first_audio_ms": 10,
    "total_ms": 245,
    "pcm_bytes": 11520,
    "interrupted": 3,
}
PAYLOAD = json.dumps(dict(**TURN, secret="private contents"))
CHILD = f"""
import os, sys
assert os.environ["BLOODSTREAM_JSON_LOGS"] == "1"
print("private contents", file=sys.stderr)
print({PAYLOAD!r}, file=sys.stderr)
print("stdout")
sys.exit(17)
"""


class Collector(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        payload = self.rfile.read(int(self.headers["content-length"]))
        self.server.received[self.path] = payload
        self.send_response(200)
        self.send_header("Content-Type", "application/x-protobuf")
        self.end_headers()


def check(server, export):
    env = {
        "PATH": os.environ["PATH"],
        "OTEL_EXPORTER_OTLP_ENDPOINT": f"http://127.0.0.1:{server.server_port}",
    }
    cmd = [sys.executable, "-B", str(Path(__file__).with_name("telemetry.py"))]
    if export:
        cmd.append("--otlp")
    child = subprocess.run(
        [*cmd, "--", sys.executable, "-c", CHILD],
        capture_output=True,
        check=False,
        env=env,
        timeout=15,
        text=True,
    )
    assert child.returncode == 17 and child.stdout == "stdout\n", child
    assert child.stderr == f"private contents\n{PAYLOAD}\n", child.stderr
    if not export:
        assert not server.received
        return
    assert set(server.received) == {"/v1/traces", "/v1/metrics"}
    assert all(b"private" not in body for body in server.received.values())
    traces = ExportTraceServiceRequest.FromString(server.received["/v1/traces"])
    (span,) = traces.resource_spans[0].scope_spans[0].spans
    assert span.name == "bloodstream.turn"
    assert span.end_time_unix_nano - span.start_time_unix_nano == 245_000_000
    assert {a.key: a.value.int_value for a in span.attributes} == TURN
    metrics = ExportMetricsServiceRequest.FromString(server.received["/v1/metrics"])
    series = {m.name: m for m in metrics.resource_metrics[0].scope_metrics[0].metrics}
    assert series["bloodstream.turns"].sum.data_points[0].as_int == 1
    assert series["bloodstream.pcm"].sum.data_points[0].as_int == 11520
    assert series["bloodstream.first_audio"].histogram.data_points[0].sum == 10


if __name__ == "__main__":
    assert summary(PAYLOAD.encode()) == TURN
    for invalid in [b"{}", b"{oops", b"other", b"{\xff}", b"{" + b"[" * 5000]:
        assert summary(invalid) is None
    for bad in [True, -1, 2**64, "secret", None]:
        assert summary(json.dumps(dict(TURN, turn=bad)).encode()) is None
    with HTTPServer(("127.0.0.1", 0), Collector) as collector:
        collector.received = {}
        thread = threading.Thread(target=collector.serve_forever, daemon=True)
        thread.start()
        try:
            check(collector, False)
            check(collector, True)
        finally:
            collector.shutdown()
            thread.join()
    print("OTLP telemetry checks passed")
