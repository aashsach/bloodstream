---
name: bloodscan
description: Run and interpret the Bloodstream security scan, compare findings with the awesome-blood catalog, and verify fixes to scanner or CI policy. Use for requested security reviews or scan regressions.
---

Read SECURITY.md and .github/workflows/blood-scan.yml for the scanner version, verification command and reporting policy. Run the local check from the repository root. For a catalog comparison, scan the public commit in a fresh directory using git archive. Record which revision or working tree each report covers.

Compare rule IDs, paths, severity and coverage before comparing scores. Inspect the affected source. The catalog counts bundled skill examples, and a high finding caps the score even when several other rules improve. For native audio and TLS work, check docs/languages.md and the actual grants and call sites.

Fix the underlying issue. Preserve the public Wasm exports and test audio buffers when changing the native boundary. Treat changes to accepted findings as security decisions requiring a specific rationale. Scan again, run the repository checks and report residual risks separately from the local gate result. Keep reports containing source or credentials private.
