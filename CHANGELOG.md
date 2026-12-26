# Changelog

This file documents substantive changes to this project. Dates are added only after a release is actually verified.

## v0.1.0 — release date not yet recorded

- Local SQLite task lifecycle with idempotent stable task identity, atomic claims and resource locks, and retention of uncertain submissions.
- Deterministic receipt assessment and bounded artifact/proof verification; acceptance and reviewed failed/canceled/no-send closure are separate from transport acceptance.
- Offline CLI, synthetic recovery demonstration, and 43 local regression tests reported passing for the initial candidate on macOS/Python 3.15.
- POSIX/local single-user scope, no network/model execution, no promise of distributed exactly-once behavior or authentication of provider-generated evidence.

No external adoption, supported production deployment, complete security audit or additional platform test result is implied.

## Unreleased

- Proposed contribution guidance, security reporting guidance and read-only unit-test CI. The hosted workflow is not yet verified.
