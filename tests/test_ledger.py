import hashlib, json, os, sqlite3, subprocess, sys, tempfile, unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from dataclasses import asdict
from agent_receipt_ledger.receipt_contract import Intent, Event

DIGEST=hashlib.sha256(b'synthetic-input').hexdigest()
class Ledger(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name).resolve();self.db=self.root/'ledger.sqlite'
        self.call('init')
    def run_cli(self,*args,token=None):
        if token: args+=('--token-stdin',)
        return subprocess.run([sys.executable,'-B','-m','agent_receipt_ledger','--db',str(self.db),*args],input=(token+'\n') if token else None,capture_output=True,text=True,timeout=10)
    def call(self,*args,token=None,error=None):
        r=self.run_cli(*args,token=token)
        if error:
            self.assertNotEqual(r.returncode,0);self.assertIn(error,r.stderr);return
        self.assertEqual(r.returncode,0,r.stderr);return json.loads(r.stdout)
    def add(self,key,*resources,goal='synthetic work'):
        options=[x for r in resources for x in ('--resource',r)]
        return self.call('add','--key',key,'--goal',goal,'--source','synthetic@1','--acceptance','check digest',*options)
    def claim(self,key,error=None):
        return self.call('claim',key,'--authorization','synthetic review','--reason','fixture',error=error)
    def start(self,key='A',*locks):
        self.add(key,*(locks or ('resource-A',)))
        token=self.claim(key)['token']
        self.call('start',key,'--attempt-id','attempt-1','--provider','synthetic-worker','--payload-sha256',DIGEST,token=token)
        return token
    def proof(self,key='A',run='run-1',attempt='attempt-1',artifact=b'synthetic result',path='output.txt',events=None):
        (self.root/'output.txt').write_bytes(artifact); h=hashlib.sha256(artifact).hexdigest()
        i=Intent(key,attempt,'synthetic-worker',DIGEST,run)
        if events is None:
            events=[Event(str(n),key,attempt,i.provider,DIGEST,kind,True,run,**kwargs) for n,kind,kwargs in [
                (1,'terminal',dict(terminal_reason='completed')),
                (2,'artifact',dict(artifact_sha256=h,artifact_complete=True)),
                (3,'budget',dict(zero_extra_cost=True)),
                (4,'quality',dict(artifact_sha256=h,independent_quality_pass=True))]]
        p={'intent':asdict(i),'events':[asdict(e) for e in events],'resource_locks':['resource-A'],'seat':'coordinator','artifact_path':path}
        raw=json.dumps(p).encode();(self.root/'proof.json').write_bytes(raw)
        return hashlib.sha256(raw).hexdigest()
    def accept(self,token,sha,error=None,key='A'):
        return self.call('accept',key,'--proof-root',str(self.root),'--proof-file','proof.json','--proof-sha256',sha,'--review-ref','synthetic-review',token=token,error=error)
    def ready(self):
        t=self.start();self.call('unknown','A',token=t);self.call('receipt','A','--ref','run-1',token=t);return t
    def test_stable_immutable(self):
        self.assertTrue(self.add('A','r')['created']);self.assertFalse(self.add('A','r')['created'])
        self.call('add','--key','A','--goal','changed','--source','synthetic@1','--acceptance','check digest','--resource','r',error='different input')
    def test_concurrent_claim(self):
        self.add('A','r');self.add('B','r')
        with ThreadPoolExecutor() as p:
            results=list(p.map(lambda k:self.run_cli('claim',k,'--authorization','fixture','--reason','fixture'),['A','B']))
        self.assertEqual(sorted(x.returncode for x in results),[0,1])
    def test_unknown_fenced_and_valid_terminal(self):
        t=self.start();self.add('B','resource-A');self.call('unknown','A',token=t)
        self.claim('A',error='is unknown');self.claim('B',error='locked by')
        self.call('release','A','--reason','no',token=t,error='expected claimed')
        self.call('receipt','A','--ref','run-1',token=t)
        self.claim('B',error='locked by')
        self.assertEqual(self.accept(t,self.proof())['status'],'accepted')
        self.claim('B');self.claim('A',error='is accepted')
    def test_no_proof_terminal_incomplete(self):
        t=self.ready();sha=self.proof(events=[]);self.accept(t,sha,error='not review ready')
        self.add('B','resource-A');self.claim('B',error='locked by')
    def test_wrong_attempt(self):
        t=self.ready();self.accept(t,self.proof(attempt='new-attempt'),error='identity mismatch')
    def test_wrong_run(self):
        t=self.ready();self.accept(t,self.proof(run='run-other'),error='identity mismatch')
    def test_artifact_tamper(self):
        t=self.ready();sha=self.proof();(self.root/'output.txt').write_bytes(b'altered')
        self.accept(t,sha,error='artifact hash mismatch')
    def test_proof_tamper(self):
        t=self.ready();sha=self.proof();(self.root/'proof.json').write_text('{}')
        self.accept(t,sha,error='proof hash mismatch')
    def test_artifact_outside_root(self):
        t=self.ready();self.accept(t,self.proof(path='../elsewhere'),error='evidence path')
    def test_artifact_symlink(self):
        t=self.ready();(self.root/'link').symlink_to(self.root/'output.txt')
        self.accept(t,self.proof(path='link'),error='evidence path')
    def test_status_redaction(self):
        self.add('A');claim=self.claim('A')
        self.assertNotIn(claim['token'],json.dumps(self.call('show','A')))
        c=self.call('card','A');self.assertNotIn('authorization',c);self.assertNotIn('reason',c)
        self.assertNotIn('synthetic review',json.dumps(self.call('history','A')))
    def test_foreign_db_rejected(self):
        self.db.unlink()
        with sqlite3.connect(self.db) as db: db.execute('CREATE TABLE other(x)')
        self.call('init',error='refusing');self.call('list',error='unsupported database')
    def test_missing_read_not_create(self):
        self.db.unlink();self.call('list',error='unable to open');self.assertFalse(self.db.exists())
    def test_failed_terminal(self):
        t=self.start();self.call('unknown','A',token=t);self.add('B','resource-A')
        base=dict(task_id='A',seat='coordinator',attempt_id='attempt-1',provider='synthetic-worker',payload_sha256=DIGEST,prompt_rpc_id=None)
        def write(name,data):
            raw=json.dumps(data).encode();(self.root/name).write_bytes(raw);return hashlib.sha256(raw).hexdigest()
        ih=write('intent.json',dict(base,resource_locks=['resource-A'],send_intent_written=True))
        ph=write('primary.json',dict(base,provider_status='failed',provider_terminal=True,provider_ref='run-fail',no_active_work_confirmed=True))
        p=dict(task_id='A',seat='coordinator',resource_locks=['resource-A'],outcome='failed',original_intent_ref='intent.json',original_intent_sha256=ih,primary_evidence_ref='primary.json',primary_evidence_sha256=ph,no_active_work_confirmed=True,side_effects_reconciled=True,proof_kind='official_provider_terminal_receipt',provider_status='failed',provider_terminal=True,provider_ref='run-fail',dispatch_sent=True)
        h=write('close.json',p)
        self.assertEqual(self.call('close','A','--outcome','failed','--proof-root',str(self.root),'--proof-file','close.json','--proof-sha256',h,'--review-ref','fixture',token=t)['status'],'failed')
        self.claim('A',error='is failed');self.claim('B')
    def test_no_send_requires_durable_journal(self):
        t=self.start();self.call('unknown','A',token=t);self.add('B','resource-A')
        base=dict(task_id='A',seat='coordinator',attempt_id='attempt-1',provider='synthetic-worker',payload_sha256=DIGEST,prompt_rpc_id=None)
        def write(name,data):
            raw=json.dumps(data).encode();(self.root/name).write_bytes(raw);return hashlib.sha256(raw).hexdigest()
        ih=write('intent.json',dict(base,resource_locks=['resource-A'],send_intent_written=False))
        ph=write('primary.json',dict(base,dispatch_sent=False,send_intent_written=False,worker_terminated=True,provider_ref=None))
        p=dict(task_id='A',seat='coordinator',resource_locks=['resource-A'],outcome='no-send',original_intent_ref='intent.json',original_intent_sha256=ih,primary_evidence_ref='primary.json',primary_evidence_sha256=ph,no_active_work_confirmed=True,side_effects_reconciled=True,proof_kind='original_durable_pre_send_journal',provider_status='never_sent',provider_ref=None,dispatch_sent=False,send_intent_written=True,worker_terminated=True)
        def close(h,error=None):return self.call('close','A','--outcome','no-send','--proof-root',str(self.root),'--proof-file','close.json','--proof-sha256',h,'--review-ref','fixture',token=t,error=error)
        close(write('close.json',p),error='uncertain terminal');self.claim('B',error='locked by')
        p['send_intent_written']=False
        self.assertEqual(close(write('close.json',p))['status'],'no-send');self.claim('B')
    def test_failed_receipt_ref_mismatch(self):
        t=self.ready();self.add('B','resource-A')
        base=dict(task_id='A',seat='coordinator',attempt_id='attempt-1',provider='synthetic-worker',payload_sha256=DIGEST,prompt_rpc_id=None)
        def write(name,data):
            raw=json.dumps(data).encode();(self.root/name).write_bytes(raw);return hashlib.sha256(raw).hexdigest()
        ih=write('intent.json',dict(base,resource_locks=['resource-A'],send_intent_written=True))
        ph=write('primary.json',dict(base,provider_status='failed',provider_terminal=True,provider_ref='other-run',no_active_work_confirmed=True))
        p=dict(task_id='A',seat='coordinator',resource_locks=['resource-A'],outcome='failed',original_intent_ref='intent.json',original_intent_sha256=ih,primary_evidence_ref='primary.json',primary_evidence_sha256=ph,no_active_work_confirmed=True,side_effects_reconciled=True,proof_kind='official_provider_terminal_receipt',provider_status='failed',provider_terminal=True,provider_ref='other-run',prior_receipt_ref='run-1',dispatch_sent=True)
        h=write('close.json',p)
        self.call('close','A','--outcome','failed','--proof-root',str(self.root),'--proof-file','close.json','--proof-sha256',h,'--review-ref','fixture',token=t,error='does not link prior receipt')
        self.claim('B',error='locked by')
if __name__=='__main__':unittest.main()
