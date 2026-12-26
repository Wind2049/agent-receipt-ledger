# Agent Receipt Ledger

A small standard-library control plane for trustworthy AI-agent work receipts.
A timeout is not permission to send a second request. HTTP acceptance is not
completion. A model's claim that it finished is not proof of a deliverable.

This package records immutable task inputs, atomically claims task/resource
locks, fences uncertain submissions, and requires independently reviewed
terminal evidence before closing a task. It does not run AI agents or make
network calls.

## Run locally

Python 3.10+ on a POSIX system with secure directory file-descriptor operations.
No installation, dependency download, API key or network connection is needed.
From the extracted repository:

```sh
python3 -m agent_receipt_ledger --help
python3 -B -m unittest discover -s tests -v
python3 -B -m examples.demo
```

The demo creates an isolated temporary database, simulates an uncertain remote
request, proves both repeat claim and competing resource claim fail, injects a
synthetic original terminal receipt and verifies the artifact bytes, then
demonstrates the next task can proceed. It prints no claim token and contacts no
provider. In the release candidate, 43 local tests passed on macOS and Python
3.15. This is not a claim of multi-platform validation or production integration.

## Workflow and contracts

1. Create a dedicated ledger with an explicit database path, and stable keys.
   `python3 -m agent_receipt_ledger --db ./ledger.sqlite init`.
   `add --key KEY --goal ... --source ... --acceptance ... --resource RESOURCE`
   registers work. Same key/same input is idempotent; changed input is rejected.
2. `claim KEY --seat WORKER --authorization REVIEW_ID --reason REASON` atomically
   claims the task and every requested resource, returning a local claim token.
   `card KEY` is an explicit trusted-local read of the task payload; ordinary
   `show/list` intentionally return minimal status. Protect the token.
3. Before any actual external transport, the operator runs
   `start KEY --token-stdin --attempt-id ID --provider ADAPTER --payload-sha256 HEX`
   (add `--prompt-rpc-id ID` for an adapter that uses an RPC-level terminal).
   Persist this immutable attempt before sending. Use the provider's documented
   idempotency mechanism if available. A caller-provided adapter performs the
   actual request; never send merely because a task card exists.
4. `unknown KEY --token-stdin` retains locks after uncertain transport. Once a
   trustworthy original run reference exists, `receipt KEY --ref RUN_ID --token-stdin`
   registers it, not success. Do not blindly send again or invent a run ID.
5. A trusted local reviewer independently authenticates the original provider's
   evidence, then uses `accept KEY --token-stdin --proof-root ROOT --proof-file
   FILE --proof-sha256 HEX --review-ref REVIEW_ID`. The proof JSON contains
   `intent` and `events` as documented by
   `agent_receipt_ledger.receipt_contract.Intent/Event`, `artifact_path`,
   `resource_locks` and `seat`. Terminal result, complete artifact digest,
   independent quality evidence and confirmed zero incremental cost must all
   agree. The ledger checks the persisted task/attempt/provider/payload/RPC/run,
   locks and hashes the actual bounded file under the explicit evidence root.
   It never treats an unverified event or a mismatched run as successful.
6. `close --outcome failed|canceled|no-send` is a distinct, reviewed terminal
   path. Supply the same proof-root/file/hash/review options and separate original
   intent and primary evidence JSON artifacts matched to task/attempt/provider/
   payload and claimant. See the synthetic failed-terminal test for schema.
   A durable pre-send journal and terminated worker are required for no-send.
   Closed keys cannot be claimed again. `release` is only for a pre-start claim.

`receipt_contract.assess(intent, events)` is an independent deterministic
advisory module. It produces typed states such as REMOTE_ACCEPTED, UNKNOWN,
TERMINAL_INCOMPLETE, REVIEW_READY or CONFLICT; always disallows dispatch and
lock release itself. Same event ID/same content is idempotent, same event ID
with distinct content conflicts. Budget and quality are assessed only after a
trusted verifier observes them. This deliberately small first release assumes
zero incremental cost, not arbitrary spend approval.

## Boundaries

- Local single-user cooperating processes; not a multi-tenant authentication,
  authorization, sandbox, network service, scheduler, or credential manager.
  Claim tokens are local coordination capabilities, not provider credentials.
  Use `--token-stdin` to avoid appearing in process arguments. Do not paste
  tokens or private tasks into shell history or logs.
- Task metadata lives in local SQLite. Keep it in a private directory; do not
  store secrets in task text, IDs, receipt references or reviewer labels. Cards
  deliberately expose their task payload to the trusted caller. Neither DB nor
  historical receipts belong in a public repository.
- The proof verifier checks structural consistency, identity, bounded regular
  file bytes and digests. It rejects traversal and symlinks through directory
  descriptor opens. Callers must independently validate real external events,
  provenance, stop reasons and quality/cost: `verified=True` is a trusted caller
  assertion, **not a cryptographic provider signature**. Supply a canonical,
  private, stable evidence directory; hostile same-user processes are outside
  this trust boundary.
- The state machine can prevent local duplicate claims and stale transitions.
  It cannot guarantee distributed exactly-once behavior for arbitrary external
  services. Persist the original intent and retain uncertain locks; recover
  with trustworthy evidence rather than restarting side-effecting work.
- No migration from an unrelated existing database is attempted. Use a dedicated
  new ledger. The module refuses unversioned nonempty databases and other
  application identities.

## License

MIT. See LICENSE and NOTICE. Tests and examples contain fictional data only.
