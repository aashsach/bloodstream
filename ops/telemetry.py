"""Pass through server stderr and optionally export numeric turn summaries."""

import argparse
import json
import os
import signal
import subprocess
import sys
import time

DURATIONS = ("stt_ms", "first_token_ms", "first_audio_ms", "total_ms")
FIELDS = ("turn", *DURATIONS, "pcm_bytes", "interrupted")


def summary(line):
    if not line.startswith(b"{") or len(line) > 4096:
        return None
    try:
        data = json.loads(line)
    except (ValueError, RecursionError):
        return None
    if not isinstance(data, dict):
        return None
    for field in FIELDS:
        value = data.get(field)
        if type(value) is not int or not 0 <= value <= 2**63 - 1:
            return None
    if data["total_ms"] > time.time_ns() // 1_000_000:
        return None
    return {key: data[key] for key in FIELDS}


class Telemetry:
    def __init__(self):
        from opentelemetry.exporter.otlp.proto.http.metric_exporter import (
            OTLPMetricExporter,
        )
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import (
            OTLPSpanExporter,
        )
        from opentelemetry.sdk.metrics import MeterProvider
        from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor

        resource = Resource.create(
            {"service.name": os.getenv("OTEL_SERVICE_NAME", "bloodstream")}
        )
        self.traces = TracerProvider(resource=resource)
        self.traces.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
        self.tracer = self.traces.get_tracer("bloodstream")
        reader = PeriodicExportingMetricReader(OTLPMetricExporter())
        self.metrics = MeterProvider(resource=resource, metric_readers=[reader])
        meter = self.metrics.get_meter("bloodstream")
        self.turns = meter.create_counter("bloodstream.turns", unit="{turn}")
        self.histograms = {
            field: meter.create_histogram(
                "bloodstream." + field.removesuffix("_ms"), unit="ms"
            )
            for field in DURATIONS
        }
        self.pcm = meter.create_counter("bloodstream.pcm", unit="By")

    def record(self, data):
        # Only pass whitelisted numbers to the SDK. Never attach raw log lines.
        end = time.time_ns()
        start = end - data["total_ms"] * 1_000_000
        self.tracer.start_span(
            "bloodstream.turn", attributes=data, start_time=start
        ).end(end)
        self.turns.add(1)
        self.pcm.add(data["pcm_bytes"])
        for name, histogram in self.histograms.items():
            histogram.record(data[name])

    def shutdown(self):
        self.traces.shutdown()
        self.metrics.shutdown()


def run(command, telemetry):
    env = dict(os.environ, BLOODSTREAM_JSON_LOGS="1")
    with subprocess.Popen(
        command, env=env, stderr=subprocess.PIPE, start_new_session=True
    ) as child:

        def forward(signum, _frame):
            try:
                os.killpg(child.pid, signum)
            except ProcessLookupError:
                pass

        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, forward)
        for line in child.stderr:
            sys.stderr.buffer.write(line)
            sys.stderr.buffer.flush()
            if telemetry:
                data = summary(line)
                if data:
                    telemetry.record(data)
        code = child.wait()
    return code if code >= 0 else 128 - code


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--otlp", action="store_true", help="export traces and metrics over HTTP"
    )
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command
    if command[:1] == ["--"]:
        command = command[1:]
    if not command:
        parser.error("supply a command after --")
    telemetry = None
    if args.otlp:
        try:
            telemetry = Telemetry()
        except ImportError:
            parser.error("--otlp requires opentelemetry-exporter-otlp-proto-http")
    try:
        return run(command, telemetry)
    finally:
        if telemetry:
            telemetry.shutdown()


if __name__ == "__main__":
    raise SystemExit(main())
