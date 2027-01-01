# Bloodstream security

## Report a vulnerability

Email [hello@aashsach.me](mailto:hello@aashsach.me) privately with “Bloodstream security” in the subject. Include the affected commit or version, operating system, relevant mode, expected behavior, impact and minimal reproduction steps using synthetic data. Keep sensitive details out of public issues and pull requests.

Remove API keys, access codes, recordings, customer data and private transcripts from examples and logs. If you exposed a credential, revoke it with its provider and replace it.

## Trust boundaries

- Keep provider keys on the server. Treat a gateway access code like a credential because it authorizes billable calls. See [provider configuration](docs/providers.md).
- Native microphone and playback code borrows macOS buffers. Review the pointer lifetime, size, alignment, channel count and callback teardown when changing device code.
- Review changes to the TLS packages, AWS-LC shim, native symbol lists and Wasm exports against the [documented boundaries](docs/languages.md#native-and-wasm-trust-boundaries). The scanner flags Blood's TLS dependencies as unaudited. A pinned dependency or passing scan does not establish an audit.
- Keep secrets and untrusted applications out of a shared Wasm instance. Validate model-generated arguments and authorize tool actions on the server.

## Run the Blood scan

The [read-only workflow](.github/workflows/blood-scan.yml) scans pull requests and pushes to `main` with Blood Scanner 0.20.2. It verifies the published scanner binary against the pinned action manifest. The optional separate HOL Guard agent scan is off.

To reproduce it locally, use a clean checkout and install [Blood Scanner v0.20.2](https://github.com/hashgraph-online/blood-scanner/releases/tag/v0.20.2). Verify the platform binary against the [pinned SHA-256 manifest](https://github.com/hashgraph-online/blood-scanner/blob/a2c68f07bcdee331dccb0f0f775c4a44af667569/scanner-release.json). From the repository root with Python 3.10 or newer, run

```sh
report=$(mktemp)
blood-scanner scan . --report json="$report"
python3 ops/check_scan.py "$report"
```

Keep reports private if they include sensitive paths or snippets. To inspect a published revision without local files, run the scan on a fresh extraction of `git archive HEAD`.

The [CI check](ops/check_scan.py) requires complete coverage and checks counts by rule, severity and path. It fails on a new category, path or extra occurrence. It leaves all findings and the public score visible. A change within a file can keep the same count, so review the actual code and dependency diff as well. Document why a new boundary is needed and test it before changing a limit. Remove limits for resolved findings.
