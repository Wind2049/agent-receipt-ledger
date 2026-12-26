# Security policy

This is an initial open-source project. The latest repository version is the intended review target; no commercial support, guaranteed response time, bug bounty or production security certification is offered.

Ledger integrity, unexpected lock release, unsafe proof traversal, and inadvertent disclosure of local task metadata are security-relevant. The tool is designed for cooperating local processes and independently authenticated evidence, not untrusted multi-tenant callers. Keep the dedicated database and evidence directory private.

## Reporting a vulnerability

If GitHub's repository Security tab offers a private vulnerability report, use that feature. Private reporting availability is not asserted by this policy. If it is not available, open a non-sensitive [issue requesting a private reporting channel](https://github.com/Wind2049/agent-receipt-ledger/issues) without posting the vulnerability details, exploit, file contents, credentials or personal data. Wait for a secure contact route before sharing sensitive details. Do not probe systems or repositories you do not own or have permission to test.

For a safe report, include an affected version/commit, a minimal synthetic reproduction, observed impact, expected behavior and a proposed mitigation when possible. Redact tokens, local paths identifying people and other sensitive details. Do not upload secret-bearing logs, receipts, databases, private assets or scanner reports. If a secret is already exposed, revoke or rotate it and remove it from any published history as appropriate.

Review fixes with isolated tests; disclose only information needed for users to remediate after maintainers have had an opportunity to evaluate the issue. No fixed service-level or reward commitment is made.
