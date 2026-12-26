# Contributing

Thank you for improving this project. Focus on useful, reviewable changes rather than contribution volume.

## Reports

Open a non-sensitive issue at [agent-receipt-ledger issues](https://github.com/Wind2049/agent-receipt-ledger/issues). Include the commit or release, operating system and Python version, an exact command, a minimal reproducible synthetic example, expected behavior and actual behavior. Search existing issues first; use one issue per distinct bug or feature. Use fictional task keys, synthetic events, and temporary databases. Never post a real claim token, SQLite database, receipt, artifact or provider/account identifier. For security concerns follow [SECURITY.md](SECURITY.md).

## Development

Use Python 3.10+ and a separate checkout. Prefer a currently supported Python for daily use; the minimum version is a compatibility target. From the repository root:

```sh
python3 -m agent_receipt_ledger --help
python3 -B -m unittest discover -s tests -v
python3 -B -m examples.demo
```

Correct state transitions, immutable task identity, resource lock integrity, evidence hashes, and recovery that never blindly re-sends uncertain tasks. Add a focused regression test for each changed behavior. Keep pull requests small, explain the reason and limitations, and record the actual test command and result. Review changes to interfaces or safety boundaries explicitly. Never treat a passing test as proof of an untested provider or platform.

## Pre-publication checks

Review the staged diff and verify that every included file belongs in the public repository. If Gitleaks is installed from its [official distribution](https://github.com/gitleaks/gitleaks), run these locally in the dedicated public checkout:

```sh
gitleaks git --redact=100 --exit-code 1 .
gitleaks dir --redact=100 --exit-code 1 .
```

Resolve findings before pushing, revoke or rotate any accidentally exposed secret, and do not publish raw scan reports. These scans are defense in depth, not proof that a repository contains no sensitive information. Do not run them across unrelated directories or credential stores. Contributions are under the repository's MIT license.
