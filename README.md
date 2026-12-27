# Agent Receipt Ledger

**Know whether an AI-agent task was actually completed, not merely submitted.**

A dependency-free Python/SQLite control plane for local agent coordinators: stable tasks, resource locks and independently reviewed terminal evidence.

[Quick start](#quick-start) · [Architecture](#architecture) · [CLI reference](#cli-reference) · [Evidence contract](#evidence-contract) · [Security](#security-and-limits) · [中文说明](#中文说明)

## Who needs it?

For developers of local multi-agent coordinators, workflow automation and independent result verification. Your adapters execute the work; the ledger tracks whether the result has been proved.

| Problem | Mechanism | Result |
|---|---|---|
| Timeout hides a real remote job | Persist attempt before transport | Uncertainty retains locks; no blind resubmit |
| Workers target the same resource | Atomic task/resource claim | Competing claims refuse |
| HTTP acceptance mistaken for success | Record original run separately from terminal | Received is not accepted |
| Agent says it finished, file missing or wrong | Review and actual artifact SHA-256 | Only matching, complete evidence can be accepted |
| Failed, canceled or never-sent work | Independently reviewed closure | Release locks only after reconciliation |

## Architecture

![Coordinator, ledger, caller-owned adapter, provider and reviewer; uncertain outcomes hold locks and reviewed outcomes release locks](docs/receipt-flow.svg)

**Two layers:** the SQLite ledger owns immutable task input, transitions, resource locks and event history. The deterministic Python receipt contract assesses evidence without network, dispatch or writes. The caller owns the external transport and trusted reviewer.

| Ledger state | What is known | Locks |
|---|---|---|
| `queued` | Registered, no claimant | None |
| `claimed` | Worker and resources reserved, not sent | Held; release possible before start |
| `started` | Immutable attempt persisted before caller transport | Held |
| `unknown` | Submission uncertain | Held; recover original attempt |
| `received` | Original run reference recorded | Held; not terminal success |
| `accepted` | Review-ready evidence and artifact verified | Released |
| `failed`, `canceled`, `no-send` | Reviewed terminal evidence and side effects reconciled | Released; key stays closed |

## Quick start

Python 3.10+ on POSIX with secure directory file-descriptor operations. No installation, API key or dependency download is required after cloning.

```sh
git clone https://github.com/Wind2049/agent-receipt-ledger.git
cd agent-receipt-ledger
python3 -m agent_receipt_ledger --help
python3 -B -m unittest discover -s tests -v
python3 -B -m examples.demo
```

The [offline demo](examples/demo.py) holds an uncertain task, refuses repeat and competing claims, verifies the synthetic original terminal evidence and actual artifact bytes, then proves the next task can claim. All fixture data are temporary; no provider calls are made.

```text
UNKNOWN: retry rejected; competing resource remains locked.
ACCEPTED: correlated synthetic terminal ACK, byte hash and reviewed evidence; next task can claim.
No provider requests made. All fixture data removed when demo exits.
```

43 local tests were reported passing for the initial candidate on macOS.
The [CI configuration](.github/workflows/tests.yml) tests Ubuntu/Python 3.10 and 3.15; consult actual [hosted runs](https://github.com/Wind2049/agent-receipt-ledger/actions). This is not universal platform or live-provider validation.

### Register and inspect an offline task

From the repository root, with a new dedicated temporary database:

```sh
WORKDIR="$(mktemp -d)"
python3 -m agent_receipt_ledger --db "$WORKDIR/ledger.sqlite" init
python3 -m agent_receipt_ledger --db "$WORKDIR/ledger.sqlite" add \
  --key sample-001 --goal "Check a fictional report" \
  --source fixture --acceptance "Review matching output digest" \
  --resource worker-slot
python3 -m agent_receipt_ledger --db "$WORKDIR/ledger.sqlite" show sample-001
```

```json
{"key":"sample-001","status":"queued","seat":null,"receipt_ref":null}
```

The same key and input are idempotent (`created: false`). Changed input under that key is refused. The sample never claims or dispatches external work.

## CLI reference

All invocations use `python3 -m agent_receipt_ledger --db PATH COMMAND ...`. Successful commands emit JSON on stdout. Ledger refusals return code 1 and a JSON error on stderr; argparse handles argument errors (code 2).

| Command | Inputs | Output / effect |
|---|---|---|
| `init` | Dedicated database path | Database path, schema |
| `add` | `--key --goal --source --acceptance`; optional `--action`, repeatable `--resource` | Created flag, task status |
| `show`, `list` | Key for show; optional `--status` for list | Key, status, seat, receipt_ref; list returns array |
| `history` | Key | Ordered event sequence, time, event name, details |
| `claim` | Key, `--authorization --reason`; optional `--seat` (coordinator default) | Token, claimed status, sent=false; atomic locks |
| `card` | Claimed key | Full payload for trusted local caller |
| `start` | Key, token, `--attempt-id --provider --payload-sha256`; optional `--prompt-rpc-id` | Immutable attempt, started |
| `unknown` | Started key, token | Unknown; locks held |
| `receipt` | Started/unknown key, token, `--ref` | Received; locks held |
| `accept` | Received key, token, proof options below | Accepted only when proof and bytes agree |
| `release` | Claimed key, token, `--reason` | Return to queued; pre-start only |
| `close` | Started/unknown/received key, token, `--outcome` failed/canceled/no-send, proof options | Reviewed terminal closure; no success claim |

Capture the `claim` result only in a trusted process. Use `--token-stdin` for token-bearing commands, not process arguments or shell history. Resource keys are caller-chosen labels, never provider credentials; authorization and reason record a trusted caller decision, not external entitlement proof.

### Integrate your adapter

1. Add a stable task, then claim every required resource.
2. Read `card`, create the external payload and hash its exact bytes.
3. Persist `start` before making a single authenticated external request. Use provider idempotency where supported.
4. On timeout, mark `unknown`. Reconcile with original provider history, then record the true run reference through `receipt`. Never invent a run or resend blindly.
5. Authenticate evidence and independently inspect output and zero incremental cost; submit reviewed `accept` or `close`.

Sample refusal for a task in unknown state: `{"error":"'sample-001' is unknown; expected queued"}`. An unrelated task that requests the same locked resource also refuses. These refusals are intended protection.

## Evidence contract

The Python API is [receipt_contract.py](agent_receipt_ledger/receipt_contract.py): construct an `Intent`, pass observed `Event` objects to `assess(intent, events)`, and inspect `Advice`.

| Input | Fields and validation |
|---|---|
| Intent | task_id, attempt_id, provider, payload_sha256 (64 lowercase hex); optional provider_run_id and prompt_rpc_id |
| Event identity | event_id, matching task/attempt/provider/payload; verified=true only after trusted verification |
| Event kind | pre_send_failure, send_attempted, transport_accepted, provider_running, unknown, terminal, artifact, budget, quality |
| Run-bound event | Matching provider_run_id on provider_running/terminal/artifact/budget/quality; matching prompt_rpc_id for RPC |
| Terminal | completed for job provider; end_turn for RPC; failed/cancelled/max_tokens/max_turn_requests/refusal/tool_error are non-success |
| Artifact | artifact_complete=true, artifact_sha256 |
| Budget | zero_extra_cost=true |
| Quality | independent_quality_pass=true, same artifact_sha256 |

```python
from hashlib import sha256
from agent_receipt_ledger.receipt_contract import Intent, Event, assess

digest = sha256(b"fictional payload").hexdigest()
intent = Intent("sample-001", "attempt-1", "example-adapter", digest)
event = Event("event-1", intent.task_id, intent.attempt_id,
              intent.provider, digest, "transport_accepted", verified=True)
# Synthetic fixture only: real use requires an independent verifier.
advice = assess(intent, [event])
assert advice.state == "REMOTE_ACCEPTED"
assert not advice.dispatch_allowed and not advice.release_lock
```

| Advice.state | Meaning |
|---|---|
| NO_EVIDENCE, PRE_SEND_FAILURE_PROVEN | No new permission; adjudicate separately |
| REMOTE_ACCEPTED, RUNNING, UNKNOWN | Nonterminal evidence or uncertainty |
| TERMINAL_INCOMPLETE | Terminal ACK; complete artifact missing |
| TERMINAL_CANDIDATE | Terminal and artifact; quality or budget missing |
| REVIEW_READY | Terminal, complete artifact, quality and budget agree; reviewer only |
| TERMINAL_FAILED | Real non-success stop |
| CONFLICT | Identity, source verification, evidence or content contradiction |

Advice also contains reason, dispatch_allowed=false and release_lock=false. The advisory layer never changes the ledger.

### Proof input for accept and close

Both require `--proof-root ROOT --proof-file FILE --proof-sha256 HEX --review-ref REVIEW_ID`. Use a private canonical evidence root, bounded regular files, no traversal or symlink components. Proof JSON is bounded to 64 KiB; accepted artifact bytes to 256 MiB.

For **accept**, supply JSON with `intent`, `events`, `artifact_path`, `resource_locks` and `seat`. Serialize typed intent/events using `dataclasses.asdict`; match the persisted task, attempt, provider, payload, optional RPC, run, claimant and original lock list. The ledger hashes the actual artifact and compares it with independently reviewed artifact identity. [Complete executable synthetic example](examples/demo.py).

For **close**, supply separate JSON proof referencing original_intent_ref/original_intent_sha256 and primary_evidence_ref/primary_evidence_sha256, in addition to task_id, outcome, seat, resource_locks, proof_kind, no_active_work_confirmed=true and side_effects_reconciled=true. The two proved JSON artifacts must match original attempted-send identity. The outcome-specific fields prove either official failed/canceled terminal, or a durable pre-send journal and terminated worker. Prior received run must match for failure/cancel; timeout alone never proves no-send. [Exact positive and rejection fixtures](tests/test_ledger.py).

## Security and limits

- Local single-user cooperating processes; not a multi-tenant auth system, sandbox, network service, scheduler or credential manager.
- Keep SQLite, task payload, proof files and tokens private. `show/list` intentionally expose minimal status; `card` gives payload; `history` includes evidence details. Never store secrets in labels, task text or receipts.
- `verified=True` is a trusted evaluator assertion, **not a provider signature**. Reviewers independently authenticate origin, stop reasons, costs and quality. The ledger checks structural consistency, identity, bounded files and SHA-256.
- No distributed exactly-once guarantee. Persist intent and retain uncertainty; recover original attempt rather than automatically releasing locks.
- This release accepts zero incremental cost only; no arbitrary spending permission.
- Dedicated new database only; rejects unrelated/unversioned nonempty databases. Hostile same-user processes are outside scope.

[Security reporting](SECURITY.md) · [Contributing](CONTRIBUTING.md) · [Changelog](CHANGELOG.md)

## 中文说明

面向本地 AI Agent 调度器的轻量回执账本。任务超时不意味着任务未执行；服务端受理也不意味着交付完成。

- 用唯一任务键和资源锁防止竞争与重复。
- 持久化尝试身份后由调用方单次提交。超时保留原锁，核原任务回执。
- 真实终态、完整文件哈希、独立质量验收和零额外费用证据齐全，才由审核者验收。
- 失败、取消、明确未发送分别需要独立证据关闭，不冒充成功。

上方 CLI 表与证据字段表提供具体输入、输出和失败语义；[离线演示](examples/demo.py) 可直接运行并检验未知状态恢复。此工具不负责模型执行、账号授权、自动重试、付费，也不保证分布式 exactly-once。

## License

[MIT](LICENSE). See [NOTICE](NOTICE). All examples and tests use fictional data.
