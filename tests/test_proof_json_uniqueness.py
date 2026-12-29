"""External proof JSON uniqueness. All artifacts and ledgers are synthetic/temporary."""
import hashlib
import json
import sqlite3
import unittest
import test_ledger as fixture

def digest(raw): return hashlib.sha256(raw).hexdigest()

class ProofUniqueness(unittest.TestCase):
    # Reuse official fixture setup without inheriting its test cases a second time.
    setUp=fixture.Ledger.setUp
    run_cli=fixture.Ledger.run_cli
    call=fixture.Ledger.call
    add=fixture.Ledger.add
    claim=fixture.Ledger.claim
    start=fixture.Ledger.start
    proof=fixture.Ledger.proof
    ready=fixture.Ledger.ready
    accept=fixture.Ledger.accept

    def snapshot(self):
        with sqlite3.connect(self.db.as_uri()+'?mode=ro',uri=True) as db:
            return (
                db.execute('SELECT key,status,seat,receipt_ref FROM tasks ORDER BY key').fetchall(),
                db.execute('SELECT resource,task_key FROM resource_locks ORDER BY resource').fetchall(),
                db.execute('SELECT seq,task_key,event FROM events ORDER BY seq').fetchall(),
            )

    def denied(self, args, token, message, status):
        before=self.snapshot()
        r=self.run_cli(*args,token=token)
        self.assertEqual(r.returncode,1)
        self.assertEqual(r.stdout,'')
        self.assertEqual(json.loads(r.stderr),{'error':message})
        self.assertNotIn('private_fixture_key',r.stderr)
        self.assertEqual(before,self.snapshot())
        self.assertEqual(self.call('show','A')['status'],status)
        self.claim('B',error='locked by')
        self.assertEqual(before,self.snapshot())

    def accept_args(self,h):
        return ('accept','A','--proof-root',str(self.root),'--proof-file','proof.json',
                '--proof-sha256',h,'--review-ref','synthetic-review')

    def accept_fixture(self):
        token=self.ready();self.add('B','resource-A');self.proof()
        return token,(self.root/'proof.json')

    def close_fixture(self, location=None, transform=None):
        token=self.start();self.call('unknown','A',token=token);self.add('B','resource-A')
        base=dict(task_id='A',seat='coordinator',attempt_id='attempt-1',provider='synthetic-worker',
                  payload_sha256=fixture.DIGEST,prompt_rpc_id=None)
        values={
            'intent.json':dict(base,resource_locks=['resource-A'],send_intent_written=True),
            'primary.json':dict(base,provider_status='failed',provider_terminal=True,
                                provider_ref='run-fail',no_active_work_confirmed=True),
        }
        def write(name,value):
            raw=json.dumps(value).encode()
            if name==location:raw=transform(raw)
            (self.root/name).write_bytes(raw);return digest(raw)
        ih=write('intent.json',values['intent.json']);ph=write('primary.json',values['primary.json'])
        p=dict(task_id='A',seat='coordinator',resource_locks=['resource-A'],outcome='failed',
               original_intent_ref='intent.json',original_intent_sha256=ih,primary_evidence_ref='primary.json',
               primary_evidence_sha256=ph,no_active_work_confirmed=True,side_effects_reconciled=True,
               proof_kind='official_provider_terminal_receipt',provider_status='failed',provider_terminal=True,
               provider_ref='run-fail',dispatch_sent=True)
        h=write('close.json',p)
        return token,('close','A','--outcome','failed','--proof-root',str(self.root),'--proof-file','close.json',
                      '--proof-sha256',h,'--review-ref','synthetic-review')

    def test_accept_valid_and_separate_objects(self):
        token,p=self.accept_fixture()
        self.assertEqual(self.accept(token,digest(p.read_bytes()))['status'],'accepted')
        self.claim('B')

    def test_accept_explicit_quality_false(self):
        token,p=self.accept_fixture()
        raw=p.read_bytes().replace(b'"independent_quality_pass": true',b'"independent_quality_pass": false')
        p.write_bytes(raw)
        self.denied(self.accept_args(digest(raw)),token,'acceptance evidence not review ready; keep lock','received')

    def test_accept_conflicting_nested_duplicate(self):
        token,p=self.accept_fixture()
        raw=p.read_bytes().replace(b'"independent_quality_pass": true',b'"independent_quality_pass": false, "independent_quality_pass": true')
        p.write_bytes(raw)
        self.denied(self.accept_args(digest(raw)),token,'invalid acceptance proof','received')

    def test_accept_equal_nested_duplicate(self):
        token,p=self.accept_fixture()
        raw=p.read_bytes().replace(b'"independent_quality_pass": true',b'"independent_quality_pass": true, "independent_quality_pass": true')
        p.write_bytes(raw)
        self.denied(self.accept_args(digest(raw)),token,'invalid acceptance proof','received')

    def test_accept_equal_top_duplicate(self):
        token,p=self.accept_fixture()
        raw=p.read_bytes().replace(b'"seat": "coordinator"',b'"seat": "coordinator", "seat": "coordinator"')
        p.write_bytes(raw)
        self.denied(self.accept_args(digest(raw)),token,'invalid acceptance proof','received')

    def test_accept_escaped_equivalent_nested_duplicate(self):
        token,p=self.accept_fixture()
        raw=p.read_bytes()[:-1]+b', "meta": {"private_fixture_key": 1, "private_fixture_\\u006bey": 1}}'
        p.write_bytes(raw)
        self.denied(self.accept_args(digest(raw)),token,'invalid acceptance proof','received')

    def test_accept_bad_json(self):
        token,p=self.accept_fixture();raw=b'{"private_fixture_key":'
        p.write_bytes(raw);self.denied(self.accept_args(digest(raw)),token,'invalid acceptance proof','received')

    def test_accept_deep_json(self):
        token,p=self.accept_fixture();raw=b'['*1500+b'0'+b']'*1500
        p.write_bytes(raw);self.denied(self.accept_args(digest(raw)),token,'invalid acceptance proof','received')

    def test_accept_sha_first(self):
        token,p=self.accept_fixture();old=digest(p.read_bytes())
        p.write_bytes(p.read_bytes()[:-1]+b', "seat": "coordinator"}')
        self.denied(self.accept_args(old),token,'acceptance proof hash mismatch','received')

    def test_close_valid(self):
        token,args=self.close_fixture()
        self.assertEqual(self.call(*args,token=token)['status'],'failed')
        self.claim('B')

    def test_close_outer_conflicting_duplicate(self):
        token,args=self.close_fixture('close.json',lambda x:x.replace(b'"side_effects_reconciled": true',b'"side_effects_reconciled": false, "side_effects_reconciled": true'))
        self.denied(args,token,'invalid terminal proof JSON','unknown')

    def test_close_outer_equal_nested_duplicate(self):
        token,args=self.close_fixture('close.json',lambda x:x[:-1]+b', "meta":{"private_fixture_key":1,"private_fixture_key":1}}')
        self.denied(args,token,'invalid terminal proof JSON','unknown')

    def test_close_intent_conflicting_duplicate(self):
        token,args=self.close_fixture('intent.json',lambda x:x.replace(b'"task_id": "A"',b'"task_id":"wrong", "task_id":"A"'))
        self.denied(args,token,'original proof artifact not JSON','unknown')

    def test_close_intent_equal_nested_duplicate(self):
        token,args=self.close_fixture('intent.json',lambda x:x[:-1]+b', "meta":{"private_fixture_key":1,"private_fixture_key":1}}')
        self.denied(args,token,'original proof artifact not JSON','unknown')

    def test_close_primary_conflicting_duplicate(self):
        token,args=self.close_fixture('primary.json',lambda x:x.replace(b'"provider_terminal": true',b'"provider_terminal": false,"provider_terminal": true'))
        self.denied(args,token,'original proof artifact not JSON','unknown')

    def test_close_primary_equal_nested_duplicate(self):
        token,args=self.close_fixture('primary.json',lambda x:x[:-1]+b', "meta":{"private_fixture_key":1,"private_fixture_key":1}}')
        self.denied(args,token,'original proof artifact not JSON','unknown')

    def test_close_bad_json(self):
        token,args=self.close_fixture('close.json',lambda x:b'{"private_fixture_key":')
        self.denied(args,token,'invalid terminal proof JSON','unknown')

    def test_close_reference_bad_json(self):
        token,args=self.close_fixture('primary.json',lambda x:b'{"private_fixture_key":')
        self.denied(args,token,'original proof artifact not JSON','unknown')

    def test_close_reference_hash_first(self):
        token,args=self.close_fixture()
        p=self.root/'primary.json';p.write_bytes(p.read_bytes()[:-1]+b', "provider_terminal":true}')
        self.denied(args,token,'original proof artifact hash mismatch','unknown')

if __name__=='__main__':unittest.main()
