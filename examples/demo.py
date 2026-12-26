"""Entirely fictional, offline demonstration. No live agent calls."""
import hashlib, json, subprocess, sys, tempfile
from dataclasses import asdict
from pathlib import Path
from agent_receipt_ledger.receipt_contract import Intent, Event

def main():
    with tempfile.TemporaryDirectory() as td:
        root=Path(td).resolve()
        def cli(*args, token=None, error=None):
            if token: args+=('--token-stdin',)
            p=subprocess.run([sys.executable,'-B','-m','agent_receipt_ledger','--db',str(root/'demo.sqlite'),*args],input=token+'\n' if token else None,capture_output=True,text=True,check=False)
            if error:
                if p.returncode==0 or error not in p.stderr: raise RuntimeError('expected refusal was not observed')
                return
            if p.returncode: raise RuntimeError(p.stderr)
            return json.loads(p.stdout)
        def add(k,lock):
            cli('add','--key',k,'--goal','fictional public document check','--source','fixture','--acceptance','review hash','--resource',lock)
        def claim(k,error=None):
            return cli('claim',k,'--authorization','fixture approval','--reason','demo',error=error)
        cli('init')
        add('task-A','worker-slot');add('task-B','worker-slot')
        digest=hashlib.sha256(b'fictional input').hexdigest()
        t=claim('task-A')['token']
        cli('start','task-A','--attempt-id','attempt-1','--provider','sample-adapter','--payload-sha256',digest,token=t)
        cli('unknown','task-A',token=t)
        claim('task-A',error='is unknown');claim('task-B',error='locked by')
        print('UNKNOWN: retry rejected; competing resource remains locked.')
        cli('receipt','task-A','--ref','run-1',token=t)
        doc=b'fictional complete output';(root/'output.txt').write_bytes(doc);h=hashlib.sha256(doc).hexdigest()
        i=Intent('task-A','attempt-1','sample-adapter',digest,'run-1')
        event=lambda n,k,**fields:Event(str(n),i.task_id,i.attempt_id,i.provider,digest,k,True,'run-1',**fields)
        events=[event(1,'terminal',terminal_reason='completed'),event(2,'artifact',artifact_sha256=h,artifact_complete=True),event(3,'budget',zero_extra_cost=True),event(4,'quality',artifact_sha256=h,independent_quality_pass=True)]
        proof={'intent':asdict(i),'events':[asdict(e) for e in events],'artifact_path':'output.txt','resource_locks':['worker-slot'],'seat':'coordinator'}
        raw=json.dumps(proof).encode();(root/'review.json').write_bytes(raw)
        cli('accept','task-A','--proof-root',str(root),'--proof-file','review.json','--proof-sha256',hashlib.sha256(raw).hexdigest(),'--review-ref','synthetic-review',token=t)
        claim('task-A',error='is accepted');claim('task-B')
        print('ACCEPTED: correlated synthetic terminal ACK, byte hash and reviewed evidence; next task can claim.')
        print('No provider requests made. All fixture data removed when demo exits.')
if __name__=='__main__':main()
