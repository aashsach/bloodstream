"""Render the raw latency samples as an SVG strip plot, with one lane per trial."""

import json
import math
import sys
from pathlib import Path


def render(report):
    workload = "streaming runtime" if report.get("mode") == "stream-mock" else "mock pipeline"
    rows = report["samples"]
    ceiling = max(x for row in rows for x in row["ttfa_ms"])
    step = 10 ** math.floor(math.log10(ceiling / 5))
    step *= math.ceil(ceiling / 5 / step)
    summary = report["summary"]
    height = 136 + 78 * len(summary)
    yield f'<svg xmlns="http://www.w3.org/2000/svg" width="1100" height="{height}" viewBox="0 0 1100 {height}">'
    yield "<title>Local mock turns, from turn_end to the first audio chunk</title>"
    yield '<rect width="100%" height="100%" rx="14" fill="#0b090c"/>'
    yield '<g font-family="Arial, sans-serif" font-size="19" fill="#fff6ec">'
    yield f'<text x="36" y="42" font-size="26" font-weight="bold">Time to first audio · {workload}</text>'
    yield '<text x="1062" y="42" text-anchor="end" fill="#ccc4c6">Each mark is a turn · rows show trials</text>'
    for i in range(6):
        x = 270 + i * 154
        yield f'<path d="M{x} 76V{height - 54}" stroke="#393338"/>'
        yield f'<text x="{x}" y="{height - 22}" text-anchor="middle">{i * step:g} ms</text>'
    for i, group in enumerate(summary):
        engine, count = group["engine"], group["sessions"]
        label = engine.capitalize()
        color = {"bloodstream": "#ff5647", "pipecat": "#a7d7ff", "flowcat": "#ffbf69"}[engine]
        y = 109 + 78 * i
        yield f'<text x="36" y="{y - 3}" font-weight="bold" fill="{color}">{label}</text>'
        yield f'<text x="36" y="{y + 21}" fill="#ccc4c6">{count} session{"s" if count > 1 else ""}</text>'
        trials = [r["ttfa_ms"] for r in rows if (r["engine"], r["sessions"]) == (engine, count)]
        for j, points in enumerate(trials):
            lane = y - 22 + (j + 0.5) * 44 / len(trials)
            for value in points:
                x = 270 + value * 154 / step
                yield f'<path d="M{x:.2f} {lane - 5:.1f}v10" stroke="{color}" stroke-width="3" opacity=".7"/>'
    yield "</g></svg>"


if __name__ == "__main__":
    print("\n".join(render(json.loads(Path(sys.argv[1]).read_text()))))
