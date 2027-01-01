"""Gate a Blood scanner v2 JSON report without hiding any findings."""

import json
import sys
from collections import Counter
from pathlib import Path

# Each entry bounds a reviewed rule at one path. A new path, additional
# occurrence or severity increase requires review. See docs/languages.md.
LIMITS = {
    ("UNSAFE_CODE", "high", "app/main.blood"): 5,
    ("UNSAFE_CODE", "high", "app/transports/local/audio.blood"): 1,
    ("UNSAFE_CODE", "high", "app/transports/local/callbacks.blood"): 7,
    ("UNSAFE_CODE", "high", "app/transports/local/device.blood"): 2,
    ("UNSAFE_CODE", "high", "app/transports/local/duplex.blood"): 1,
    ("UNSAFE_CODE", "low", "app/transports/local/pcm_tests.blood"): 3,
    ("FFI_SELF", "medium", "package.blood"): 1,
    ("FFI_SELF", "medium", "wasm/package.blood"): 1,
    ("FFI_DEP", "medium", "package.blood"): 1,
    ("UNAUDITED_CRYPTO_DEP", "medium", "package.blood"): 2,
}


def check(report):
    if (
        report["schemaVersion"] != "blood-scan-result.v2"
        or not report["coverage"]["complete"]
    ):
        raise SystemExit("Blood scan incomplete or unsupported report format")
    findings = Counter(
        (e["ruleId"], e["severity"], e["file"]) for e in report["evidence"]
    )
    additional = findings - Counter(LIMITS)
    for (rule, severity, path), count in additional.items():
        print(f"{path}: {count} new {severity} {rule} finding(s)")
    if additional:
        raise SystemExit("Review the new findings before merging")
    print(
        f"Blood scan passed with {sum(findings.values())} known findings. Score {report['decision']['score']}/100."
    )


if __name__ == "__main__":
    check(json.loads(Path(sys.argv[1]).read_text()))
