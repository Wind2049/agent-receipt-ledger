"""Offline advisory projection; no IO, proof authentication, dispatch or ledger writes."""
from dataclasses import dataclass
import re
from typing import Optional

HEX = re.compile(r"[0-9a-f]{64}\Z")

def valid_hash(s):
    return isinstance(s, str) and HEX.fullmatch(s) is not None

@dataclass(frozen=True)
class Intent:
    task_id: str
    attempt_id: str
    provider: str
    payload_sha256: str
    provider_run_id: Optional[str] = None
    prompt_rpc_id: Optional[str] = None

@dataclass(frozen=True)
class Event:
    event_id: str
    task_id: str
    attempt_id: str
    provider: str
    payload_sha256: str
    kind: str
    # Set only by external trusted evidence verifier, NEVER from provider text.
    verified: bool = False
    provider_run_id: Optional[str] = None
    prompt_rpc_id: Optional[str] = None
    terminal_reason: Optional[str] = None
    artifact_sha256: Optional[str] = None
    artifact_complete: Optional[bool] = None
    zero_extra_cost: Optional[bool] = None
    independent_quality_pass: Optional[bool] = None

@dataclass(frozen=True)
class Advice:
    state: str
    reason: str
    dispatch_allowed: bool = False
    release_lock: bool = False


def assess(intent, events):
    if not isinstance(intent.provider,str) or not intent.provider.strip() or not valid_hash(intent.payload_sha256):
        return Advice('CONFLICT', 'unsupported intent')
    if not all(isinstance(x,str) and x.strip() for x in (intent.task_id,intent.attempt_id)):
        return Advice('CONFLICT','missing stable task/attempt')
    if any(value is not None and (not isinstance(value, str) or not value.strip())
           for value in (intent.provider_run_id, intent.prompt_rpc_id)):
        return Advice('CONFLICT', 'invalid provider run or prompt RPC identity')
    seen = {}
    attempted = accepted = running = no_send = unknown = False
    terminal = None
    artifact = None
    budget = False
    quality = None
    rejected_quality = set()
    for e in events:
        if (e.task_id, e.attempt_id, e.provider, e.payload_sha256) != (intent.task_id, intent.attempt_id, intent.provider, intent.payload_sha256):
            return Advice('CONFLICT', 'wrong task/attempt/provider/payload')
        if not isinstance(e.event_id,str) or not e.event_id.strip() or e.verified is not True:
            return Advice('CONFLICT', 'unverified event source')
        if e.event_id in seen:
            if seen[e.event_id] != e:
                return Advice('CONFLICT', 'same event ID with distinct content')
            continue
        seen[e.event_id] = e
        if e.kind not in ('pre_send_failure','send_attempted','transport_accepted','provider_running','unknown','terminal','artifact','budget','quality'):
            return Advice('CONFLICT','unrecognized event kind')
        if e.kind in ('provider_running','terminal','artifact','budget','quality'):
            if not intent.provider_run_id or e.provider_run_id != intent.provider_run_id:
                return Advice('CONFLICT', 'missing or wrong provider run identity')
            if intent.prompt_rpc_id is not None and (not intent.prompt_rpc_id or e.prompt_rpc_id != intent.prompt_rpc_id):
                return Advice('CONFLICT', 'missing or wrong original prompt RPC identity')
        if e.kind == 'pre_send_failure': no_send = True
        elif e.kind == 'send_attempted': attempted = True
        elif e.kind == 'transport_accepted': accepted = True
        elif e.kind == 'provider_running': running = True
        elif e.kind == 'unknown': unknown = True
        elif e.kind == 'terminal':
            if not isinstance(e.terminal_reason,str) or e.terminal_reason not in ('end_turn','completed','failed','cancelled','max_tokens','max_turn_requests','refusal','tool_error'):
                return Advice('CONFLICT', 'unsupported terminal reason')
            if intent.prompt_rpc_id is not None and e.terminal_reason == 'completed':
                return Advice('CONFLICT', 'RPC provider requires original terminal reason')
            if intent.prompt_rpc_id is None and e.terminal_reason == 'end_turn':
                return Advice('CONFLICT', 'Job provider requires its own terminal evidence')
            if terminal is not None and terminal != e.terminal_reason:
                return Advice('CONFLICT', 'contradictory terminal reason')
            terminal = e.terminal_reason
        elif e.kind == 'artifact':
            if e.artifact_complete is not True or not valid_hash(e.artifact_sha256):
                continue
            if artifact is not None and artifact != e.artifact_sha256:
                return Advice('CONFLICT', 'two allegedly complete artifact identities')
            artifact = e.artifact_sha256
        elif e.kind == 'budget':
            if e.zero_extra_cost is not True:
                return Advice('CONFLICT', 'budget not proven zero or contradicted')
            budget = True
        elif e.kind == 'quality':
            if not valid_hash(e.artifact_sha256):
                continue
            if e.independent_quality_pass is False:
                if quality == e.artifact_sha256:
                    return Advice('CONFLICT', 'contradictory quality evidence for same artifact')
                rejected_quality.add(e.artifact_sha256)
                continue
            if e.independent_quality_pass is not True:
                continue
            if e.artifact_sha256 in rejected_quality:
                return Advice('CONFLICT', 'contradictory quality evidence for same artifact')
            if quality is not None and quality != e.artifact_sha256:
                return Advice('CONFLICT', 'contradictory quality evidence')
            quality = e.artifact_sha256
    if no_send and (attempted or accepted or running or unknown or terminal is not None or any(e.kind in ('artifact','budget','quality') for e in seen.values())):
        return Advice('CONFLICT', 'pre-send failure conflicts with positive or uncertain send history')
    if terminal is not None:
        if terminal not in ('end_turn','completed'):
            return Advice('TERMINAL_FAILED','real stop; not accepted')
        if artifact is None:
            return Advice('TERMINAL_INCOMPLETE','actual terminal ACK; complete artifact missing')
        if budget and quality == artifact:
            return Advice('REVIEW_READY','terminal + complete matching output + budget + independent acceptance: reviewer only')
        return Advice('TERMINAL_CANDIDATE','terminal and artifact known; budget or independent quality missing')
    if unknown or (attempted and not (accepted or running)):
        return Advice('UNKNOWN','submission boundary crossed or uncertain; original locks remain')
    if running: return Advice('RUNNING','provider run evidence is not terminal')
    if accepted: return Advice('REMOTE_ACCEPTED','transport accepted only')
    if no_send: return Advice('PRE_SEND_FAILURE_PROVEN','reviewer must adjudicate; never automatic retry')
    return Advice('NO_EVIDENCE','no trusted evidence; no new permission')
