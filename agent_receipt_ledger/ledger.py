#!/usr/bin/env python3
"""Durable receipt ledger for independently operated agents."""

import argparse
import hashlib
import re
from contextlib import contextmanager
import json
from pathlib import Path
import secrets
import sqlite3
import sys
import os
import stat
from .receipt_contract import Intent, Event, assess


APPLICATION_ID = 0x41524C31
SCHEMA_VERSION = 1
STATES = ('queued', 'claimed', 'started', 'unknown', 'received', 'accepted', 'failed', 'canceled', 'no-send')
READ_COMMANDS = ('list', 'show', 'history', 'card')
SCHEMA = (
    """CREATE TABLE IF NOT EXISTS tasks (
        key TEXT PRIMARY KEY,
        goal TEXT NOT NULL,
        action TEXT NOT NULL,
        acceptance TEXT NOT NULL,
        source TEXT NOT NULL,
        resources TEXT NOT NULL,
        status TEXT NOT NULL CHECK (
            status IN ('queued', 'claimed', 'started', 'unknown', 'received', 'accepted', 'failed', 'canceled', 'no-send')
        ),
        seat TEXT,
        authorization TEXT,
        reason TEXT,
        token TEXT,
        receipt_ref TEXT,
        evidence TEXT,
        attempt_id TEXT,
        provider TEXT,
        payload_sha256 TEXT,
        prompt_rpc_id TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS resource_locks (
        resource TEXT PRIMARY KEY,
        task_key TEXT NOT NULL REFERENCES tasks(key)
    )""",
    """CREATE TABLE IF NOT EXISTS events (
        seq INTEGER PRIMARY KEY,
        task_key TEXT NOT NULL REFERENCES tasks(key),
        at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
        event TEXT NOT NULL,
        details TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS task_events ON events(task_key, seq)",
)


class LedgerError(Exception):
    """A failed operation with no committed changes."""


def required(value):
    value = value.strip()
    if not value:
        raise argparse.ArgumentTypeError('value cannot be empty')
    return value


def parser():
    root = argparse.ArgumentParser(description=__doc__)
    root.add_argument('--db', type=Path, required=True, help='Dedicated ledger database path (never an existing application database)')
    commands = root.add_subparsers(dest='command', required=True)
    commands.add_parser('init')
    add = commands.add_parser('add')
    for option in ('key', 'goal', 'source', 'acceptance'):
        add.add_argument(f'--{option}', required=True, type=required)
    add.add_argument('--action', type=required)
    add.add_argument('--resource', action='append', default=[], type=required)
    listing = commands.add_parser('list')
    listing.add_argument('--status', choices=STATES)
    for name in ('show', 'history', 'card'):
        commands.add_parser(name).add_argument('key', type=required)
    claim = commands.add_parser('claim')
    claim.add_argument('key', type=required)
    claim.add_argument('--seat', default='coordinator', type=required)
    claim.add_argument('--authorization', type=required)
    claim.add_argument('--reason', type=required)
    for name in ('start', 'unknown', 'receipt', 'accept', 'release', 'close'):
        step = commands.add_parser(name)
        step.add_argument('key', type=required)
        token_group = step.add_mutually_exclusive_group(required=True)
        token_group.add_argument('--token', type=required, help='Local claim token; prefer --token-stdin to avoid argv exposure')
        token_group.add_argument('--token-stdin', action='store_true')
        if name == 'start':
            for option in ('attempt-id','provider','payload-sha256'):
                step.add_argument('--'+option,required=True,type=required)
            step.add_argument('--prompt-rpc-id',type=required)
        if name == 'receipt':
            step.add_argument('--ref', required=True, type=required)
        if name == 'accept':
            step.add_argument('--proof-root', required=True, type=Path, help='Dedicated directory of reviewed evidence; symlinks forbidden')
            step.add_argument('--proof-file', required=True, type=Path)
            step.add_argument('--proof-sha256', required=True, type=required)
            step.add_argument('--review-ref', required=True, type=required)
        if name == 'release':
            step.add_argument('--reason', required=True, type=required)
        if name == 'close':
            step.add_argument('--outcome', required=True, choices=('failed','canceled','no-send'))
            step.add_argument('--proof-root', required=True, type=Path, help='Dedicated directory of reviewed evidence; symlinks forbidden')
            step.add_argument('--proof-file', required=True, type=Path)
            step.add_argument('--proof-sha256', required=True, type=required)
            step.add_argument('--review-ref', required=True, type=required)
    return root


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


@contextmanager
def connect(args):
    path = args.db.expanduser().resolve()
    if args.command == 'init':
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch(mode=0o600, exist_ok=True)
    mode = 'ro' if args.command in READ_COMMANDS else 'rw'
    db = sqlite3.connect(f'{path.as_uri()}?mode={mode}', uri=True, isolation_level=None)
    db.row_factory = sqlite3.Row
    try:
        db.execute('PRAGMA foreign_keys = ON')
        if mode == 'rw':
            db.execute('BEGIN IMMEDIATE')
        version = db.execute('PRAGMA user_version').fetchone()[0]
        application_id = db.execute('PRAGMA application_id').fetchone()[0]
        if args.command == 'init' and version == 0 and application_id == 0:
            tables = db.execute("SELECT 1 FROM sqlite_schema WHERE type = 'table'").fetchone()
            if tables:
                raise LedgerError('refusing to initialize a nonempty unversioned database')
            for statement in SCHEMA:
                db.execute(statement)
            db.execute(f'PRAGMA application_id = {APPLICATION_ID}')
            db.execute(f'PRAGMA user_version = {SCHEMA_VERSION}')
        elif application_id != APPLICATION_ID or version != SCHEMA_VERSION:
            raise LedgerError(f'unsupported database identity or schema version {version}; expected dedicated schema {SCHEMA_VERSION}')
        yield db
        if db.in_transaction:
            db.commit()
    finally:
        db.close()


def audit(db, key, event, **details):
    db.execute(
        'INSERT INTO events (task_key, event, details) VALUES (?, ?, ?)',
        (key, event, encode(details)),
    )


def get_task(db, key):
    task = db.execute('SELECT * FROM tasks WHERE key = ?', (key,)).fetchone()
    if task is None:
        raise LedgerError(f'unknown task {key!r}')
    return task


def public_task(row):
    # Status output is deliberately minimal. Explicit card is the local payload read.
    return {k:row[k] for k in ('key','status','seat','receipt_ref')}


def require_state(task, allowed):
    if task['status'] not in allowed:
        expected = ', '.join(allowed)
        raise LedgerError(f"{task['key']!r} is {task['status']}; expected {expected}")


def add_task(db, args):
    fields = {
        'goal': args.goal,
        'action': args.action or args.goal,
        'acceptance': args.acceptance,
        'source': args.source,
        'resources': encode(sorted(set(args.resource))),
    }
    current = db.execute('SELECT * FROM tasks WHERE key = ?', (args.key,)).fetchone()
    if current is not None:
        if any(current[name] != value for name, value in fields.items()):
            raise LedgerError(f'task key {args.key!r} already has different input')
        return {'created': False, 'task': public_task(current)}
    db.execute(
        """INSERT INTO tasks (key, goal, action, acceptance, source, resources, status)
           VALUES (:key, :goal, :action, :acceptance, :source, :resources, 'queued')""",
        {'key': args.key, **fields},
    )
    audit(db, args.key, 'added')
    return {'created': True, 'task': public_task(get_task(db, args.key))}


def claim_task(db, args, task):
    require_state(task, ('queued',))
    seat = args.seat
    if not args.authorization or not args.reason:
        raise LedgerError('external seats require explicit --authorization and --reason')
    for resource in json.loads(task['resources']):
        lock = db.execute(
            'SELECT task_key FROM resource_locks WHERE resource = ?', (resource,)
        ).fetchone()
        if lock is not None:
            raise LedgerError(f"resource {resource!r} is locked by {lock['task_key']!r}")
        db.execute(
            'INSERT INTO resource_locks (resource, task_key) VALUES (?, ?)', (resource, args.key)
        )
    token = secrets.token_urlsafe(24)
    db.execute(
        """UPDATE tasks SET status = 'claimed', seat = ?, authorization = ?, reason = ?,
           token = ? WHERE key = ?""",
        (seat, args.authorization, args.reason, token, args.key),
    )
    audit(db, args.key, 'claimed', seat=seat, reviewed=True)
    return {'key': args.key, 'status': 'claimed', 'seat': seat, 'token': token, 'sent': False}


def dispatch_card(task):
    require_state(task, ('claimed',))
    card = {
        'key': task['key'],
        'seat': task['seat'],
        'goal': task['goal'],
        'action': task['action'],
        'source': task['source'],
        'acceptance': task['acceptance'],
        'resources': json.loads(task['resources']),
    }
    return card


def open_evidence(root, supplied, max_size):
    """Open a bounded regular file beneath the explicit root without symlink traversal.

    This is local integrity hygiene, not protection from hostile users sharing the
    process account or a concurrently mutable trusted workspace.
    """
    root=Path(root).expanduser().absolute()
    p=Path(supplied).expanduser()
    try:
        rel=p.relative_to(root) if p.is_absolute() else p
        if not rel.parts or any(x in ('.','..') for x in rel.parts):
            raise ValueError('invalid path')
        if not hasattr(os,'O_NOFOLLOW') or not hasattr(os,'O_DIRECTORY'):
            raise ValueError('unsupported secure path operations')
        # Start from filesystem root and walk each component without symlinks.
        flags=os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW
        fd=os.open(root.anchor,flags)
        try:
            for part in (*root.parts[1:],*rel.parts[:-1]):
                nxt=os.open(part,flags,dir_fd=fd); os.close(fd); fd=nxt
            data_fd=os.open(rel.parts[-1],os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd)
        finally:
            os.close(fd)
        f=os.fdopen(data_fd,'rb')
        st=os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_size>max_size:
            f.close();raise ValueError('not a bounded regular file')
        return f
    except (ValueError,OSError,TypeError) as exc:
        raise LedgerError('evidence path outside root, missing, nonregular, symlink or oversized') from exc

def read_evidence(root,path,limit=65536):
    with open_evidence(root,path,limit) as f:
        data=f.read(limit+1)
    if len(data)>limit: raise LedgerError('oversized evidence')
    return data

def strict_evidence_json(data):
    """Reject ambiguous external proof objects before semantic verification."""
    def unique_object(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                # Do not include the key, value, path, or full source in errors.
                raise ValueError('duplicate object member in proof JSON')
            obj[key] = value
        return obj
    try:
        return json.loads(data, object_pairs_hook=unique_object)
    except RecursionError:
        raise ValueError('invalid proof JSON depth') from None


def verified_close_proof(args, task):
    """Structural evidence gate, not a claim to independently authenticate provider.
    Active claim token plus explicit review authorizes the transition; the reviewer
    independently verifies the cited primary receipt, not just these flags.
    """
    data=read_evidence(args.proof_root,args.proof_file)
    if not re.fullmatch('[0-9a-f]{64}',args.proof_sha256) or hashlib.sha256(data).hexdigest()!=args.proof_sha256:
        raise LedgerError('terminal proof hash mismatch')
    try: proof=strict_evidence_json(data)
    except (ValueError,UnicodeError): raise LedgerError('invalid terminal proof JSON')
    def ref(v):return isinstance(v,str) and bool(v.strip()) and len(v)<=2048
    if not isinstance(proof,dict) or proof.get('task_id')!=task['key'] or proof.get('outcome')!=args.outcome or proof.get('seat')!=task['seat'] or proof.get('resource_locks')!=json.loads(task['resources']) or not ref(proof.get('original_intent_ref')) or not ref(proof.get('primary_evidence_ref')) or not ref(args.review_ref) or proof.get('no_active_work_confirmed') is not True or proof.get('side_effects_reconciled') is not True:
        raise LedgerError('terminal proof task/outcome/identity or reconciliation mismatch')
    def verified_artifact(path_value, digest):
        if not ref(path_value) or not isinstance(digest,str) or not re.fullmatch('[0-9a-f]{64}',digest):
            raise LedgerError('missing primary evidence or original intent digest')
        raw=read_evidence(args.proof_root,path_value)
        if hashlib.sha256(raw).hexdigest()!=digest: raise LedgerError('original proof artifact hash mismatch')
        try: data=strict_evidence_json(raw)
        except (ValueError,UnicodeError): raise LedgerError('original proof artifact not JSON')
        if not isinstance(data,dict) or data.get('task_id')!=task['key']: raise LedgerError('original proof artifact task mismatch')
        return data
    original=verified_artifact(proof['original_intent_ref'],proof.get('original_intent_sha256'))
    primary=verified_artifact(proof['primary_evidence_ref'],proof.get('primary_evidence_sha256'))
    if original.get('seat')!=task['seat'] or primary.get('seat')!=task['seat'] or original.get('resource_locks')!=json.loads(task['resources']) or any(row.get(k)!=task[k] for row in (original,primary) for k in ('attempt_id','provider','payload_sha256','prompt_rpc_id')):
        raise LedgerError('original proof artifact claimant/lock mismatch')
    if args.outcome in ('failed','canceled'):
        kind_ok=(proof.get('proof_kind')=='official_provider_terminal_receipt' and proof.get('provider_status')==args.outcome and proof.get('provider_terminal') is True and ref(proof.get('provider_ref')) and proof.get('dispatch_sent') is True and primary.get('provider_status')==args.outcome and primary.get('provider_terminal') is True and primary.get('provider_ref')==proof.get('provider_ref') and primary.get('no_active_work_confirmed') is True)
        if task['receipt_ref'] is not None and (proof.get('prior_receipt_ref')!=task['receipt_ref'] or proof.get('provider_ref')!=task['receipt_ref']):
            raise LedgerError('terminal proof does not link prior receipt')
    else:
        # Mere timeout, absent job ID, no final output, no model response or process
        # exit after send is NOT proof. Require original durable pre-send journal.
        kind_ok=(proof.get('proof_kind')=='original_durable_pre_send_journal' and proof.get('dispatch_sent') is False and proof.get('send_intent_written') is False and proof.get('provider_ref') is None and proof.get('provider_status')=='never_sent' and proof.get('worker_terminated') is True and task['receipt_ref'] is None and original.get('send_intent_written') is False and primary.get('dispatch_sent') is False and primary.get('send_intent_written') is False and primary.get('worker_terminated') is True and primary.get('provider_ref') is None)
    if not kind_ok: raise LedgerError('uncertain terminal evidence; keep original lock')
    return {'proof_sha256':args.proof_sha256,'original_intent_sha256':proof['original_intent_sha256'],'primary_evidence_sha256':proof['primary_evidence_sha256'],'provider_ref':proof.get('provider_ref'),'review_ref':args.review_ref,'terminal_proof_kind':proof['proof_kind']}


def verified_accept_proof(args, task):
    """Verify structure and file identity; the caller must independently authenticate events."""
    raw=read_evidence(args.proof_root,args.proof_file)
    if not re.fullmatch('[0-9a-f]{64}', args.proof_sha256) or hashlib.sha256(raw).hexdigest() != args.proof_sha256:
        raise LedgerError('acceptance proof hash mismatch')
    try:
        proof = strict_evidence_json(raw)
        intent = Intent(**proof['intent'])
        events = [Event(**e) for e in proof['events']]
        artifact = proof['artifact_path']
    except (ValueError, TypeError, KeyError) as exc:
        raise LedgerError('invalid acceptance proof') from exc
    if (intent.task_id != task['key'] or intent.provider_run_id != task['receipt_ref']
            or (intent.attempt_id,intent.provider,intent.payload_sha256,intent.prompt_rpc_id)!=(task['attempt_id'],task['provider'],task['payload_sha256'],task['prompt_rpc_id'])
            or proof.get('resource_locks') != json.loads(task['resources'])
            or proof.get('seat') != task['seat']):
        raise LedgerError('acceptance task/run/seat/lock identity mismatch')
    if assess(intent, events).state != 'REVIEW_READY':
        raise LedgerError('acceptance evidence not review ready; keep lock')
    h = hashlib.sha256()
    limit=256*1024*1024; total=0
    with open_evidence(args.proof_root,artifact,limit) as stream:
        for chunk in iter(lambda: stream.read(65536), b''):
            total+=len(chunk)
            if total>limit: raise LedgerError('oversized accepted artifact')
            h.update(chunk)
    expected = {e.artifact_sha256 for e in events if e.kind == 'artifact' and e.artifact_complete is True}
    if expected != {h.hexdigest()}:
        raise LedgerError('accepted artifact hash mismatch')
    return {'proof_sha256': args.proof_sha256, 'artifact_sha256': h.hexdigest(), 'provider_run_id': intent.provider_run_id, 'review_ref': args.review_ref}
    
def transition(db, args, task):
    if not args.token or task['token'] is None or not secrets.compare_digest(
        task['token'].encode(), args.token.encode()
    ):
        raise LedgerError('the active claim token is required')
    command = args.command
    if command == 'release':
        require_state(task, ('claimed',))
        db.execute(
            """UPDATE tasks SET status = 'queued', seat = NULL, authorization = NULL,
               reason = NULL, token = NULL WHERE key = ?""",
            (args.key,),
        )
        db.execute('DELETE FROM resource_locks WHERE task_key = ?', (args.key,))
        audit(db, args.key, 'released', seat=task['seat'])
    elif command == 'start':
        require_state(task, ('claimed',))
        if not re.fullmatch('[0-9a-f]{64}',args.payload_sha256): raise LedgerError('invalid immutable payload digest')
        db.execute("UPDATE tasks SET status='started', attempt_id=?, provider=?, payload_sha256=?, prompt_rpc_id=? WHERE key=?",(args.attempt_id,args.provider,args.payload_sha256,args.prompt_rpc_id,args.key))
        audit(db, args.key, 'started', seat=task['seat'])
    elif command == 'unknown':
        require_state(task, ('started',))
        db.execute("UPDATE tasks SET status = 'unknown' WHERE key = ?", (args.key,))
        audit(db, args.key, 'unknown', seat=task['seat'])
    elif command == 'receipt':
        require_state(task, ('started', 'unknown'))
        db.execute(
            "UPDATE tasks SET status = 'received', receipt_ref = ? WHERE key = ?",
            (args.ref, args.key),
        )
        audit(db, args.key, 'received', seat=task['seat'], receipt_ref=args.ref)
    elif command == 'close':
        require_state(task, ('started','unknown','received'))
        if not task['seat'] or (task['authorization'] is None): raise LedgerError('original authorized claimant required')
        proof=verified_close_proof(args, task)
        resources=set(json.loads(task['resources']))
        locks={r[0] for r in db.execute('SELECT resource FROM resource_locks WHERE task_key=?',(task['key'],))}
        if locks!=resources: raise LedgerError('original lock identity mismatch')
        db.execute('UPDATE tasks SET status=?, evidence=?, token=NULL WHERE key=?',(args.outcome,encode(proof),args.key))
        db.execute('DELETE FROM resource_locks WHERE task_key=?',(args.key,))
        audit(db,args.key,args.outcome,seat=task['seat'],**proof)
    elif command == 'accept':
        require_state(task, ('received',))
        proof = verified_accept_proof(args,task)
        if {r[0] for r in db.execute('SELECT resource FROM resource_locks WHERE task_key=?',(task['key'],))} != set(json.loads(task['resources'])):
            raise LedgerError('original lock identity mismatch')
        db.execute("UPDATE tasks SET status='accepted',evidence=?,token=NULL WHERE key=?",(encode(proof),args.key))
        db.execute('DELETE FROM resource_locks WHERE task_key=?',(args.key,))
        audit(db,args.key,'accepted',receipt_ref=task['receipt_ref'],evidence=proof)
    return public_task(get_task(db, args.key))


def handle(db, args):
    command = args.command
    if command == 'init':
        return {'db': str(args.db.expanduser().resolve()), 'schema': SCHEMA_VERSION}
    if command == 'add':
        return add_task(db, args)
    if command == 'list':
        if args.status is None:
            rows = db.execute('SELECT * FROM tasks ORDER BY rowid')
        else:
            rows = db.execute('SELECT * FROM tasks WHERE status = ? ORDER BY rowid', (args.status,))
        return [public_task(row) for row in rows]
    task = get_task(db, args.key)
    if command == 'show':
        return public_task(task)
    if command == 'history':
        rows = db.execute(
            'SELECT seq, at, event, details FROM events WHERE task_key = ? ORDER BY seq',
            (args.key,),
        )
        return [{**dict(row), 'details': json.loads(row['details'])} for row in rows]
    if command == 'claim':
        return claim_task(db, args, task)
    if command == 'card':
        return dispatch_card(task)
    return transition(db, args, task)


def main():
    args = parser().parse_args()
    if getattr(args,'token_stdin',False):
        args.token=sys.stdin.readline(1024).strip()
    try:
        with connect(args) as db:
            result = handle(db, args)
    except (LedgerError, OSError, sqlite3.Error) as error:
        print(encode({'error': str(error)}), file=sys.stderr)
        return 1
    print(encode(result))
    return 0


if __name__ == '__main__':
    sys.exit(main())
