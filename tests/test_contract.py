import unittest
from dataclasses import replace
from agent_receipt_ledger.receipt_contract import Intent,Event,assess
P='a'*64; A='b'*64
class Tests(unittest.TestCase):
    def setUp(self):
        self.i=Intent('t','attempt-1','synthetic-rpc',P,'session','rpc4')
    def e(self,kind,n=1,**kw):
        return replace(Event(str(n),'t','attempt-1','synthetic-rpc',P,kind,True,'session','rpc4'),**kw)
    def check(self,expected,events, intent=None):
        a=assess(intent or self.i, events);self.assertEqual(a.state,expected);self.assertFalse(a.release_lock);self.assertFalse(a.dispatch_allowed)
    def test_empty(self): self.check('NO_EVIDENCE',[])
    def test_before_boundary(self): self.check('PRE_SEND_FAILURE_PROVEN',[self.e('pre_send_failure')])
    def test_conflict(self): self.check('CONFLICT',[self.e('pre_send_failure'),self.e('send_attempted',2)])
    def test_job_unknown(self):
        i=Intent('t','attempt-1','synthetic-job',P)
        self.check('UNKNOWN',[self.e('unknown',provider='synthetic-job',provider_run_id=None,prompt_rpc_id=None)],i)
    def test_partial_history(self): self.check('UNKNOWN',[self.e('send_attempted'),self.e('unknown',2),self.e('artifact',3,artifact_complete=False,artifact_sha256=A)])
    def test_200_only(self): self.check('REMOTE_ACCEPTED',[self.e('transport_accepted')])
    def test_200_after_timeout_stays_unknown_without_terminal(self): self.check('UNKNOWN',[self.e('transport_accepted'),self.e('unknown',2)])
    def test_running(self): self.check('RUNNING',[self.e('provider_running')])
    def test_terminal_no_artifact(self): self.check('TERMINAL_INCOMPLETE',[self.e('terminal',terminal_reason='end_turn')])
    def test_terminal_overflow(self): self.check('TERMINAL_INCOMPLETE',[self.e('terminal',terminal_reason='end_turn'),self.e('artifact',2,artifact_complete=False,artifact_sha256=A)])
    def test_failed_terminal(self): self.check('TERMINAL_FAILED',[self.e('terminal',terminal_reason='refusal')])
    def test_duplicate_identical(self):
        e=self.e('transport_accepted');self.check('REMOTE_ACCEPTED',[e,e])
    def test_duplicate_different(self): self.check('CONFLICT',[self.e('transport_accepted'),self.e('unknown')])
    def test_mismatched_identity(self): self.check('CONFLICT',[self.e('terminal',provider_run_id='other',terminal_reason='end_turn')])
    def test_wrong_prompt_rpc(self): self.check('CONFLICT',[self.e('terminal',prompt_rpc_id='rpc5',terminal_reason='end_turn')])
    def test_forged_source(self): self.check('CONFLICT',[self.e('terminal',verified=False,terminal_reason='end_turn')])
    def test_wrong_payload(self): self.check('CONFLICT',[self.e('terminal',payload_sha256='c'*64,terminal_reason='end_turn')])
    def test_wrong_attempt(self): self.check('CONFLICT',[self.e('terminal',attempt_id='attempt-2',terminal_reason='end_turn')])
    def test_mismatched_terminal(self): self.check('CONFLICT',[self.e('terminal',terminal_reason='end_turn'),self.e('terminal',2,terminal_reason='refusal')])
    def test_no_budget(self): self.check('TERMINAL_CANDIDATE',[self.e('terminal',terminal_reason='end_turn'),self.e('artifact',2,artifact_complete=True,artifact_sha256=A)])
    def test_contradict_budget(self): self.check('CONFLICT',[self.e('budget',zero_extra_cost=False)])
    def test_quality_not_same_artifact(self): self.check('TERMINAL_CANDIDATE',[self.e('terminal',terminal_reason='end_turn'),self.e('artifact',2,artifact_complete=True,artifact_sha256=A),self.e('budget',3,zero_extra_cost=True),self.e('quality',4,independent_quality_pass=True,artifact_sha256='c'*64)])
    def test_correct_review(self): self.check('REVIEW_READY',[self.e('unknown'),self.e('terminal',2,terminal_reason='end_turn'),self.e('artifact',3,artifact_complete=True,artifact_sha256=A),self.e('budget',4,zero_extra_cost=True),self.e('quality',5,independent_quality_pass=True,artifact_sha256=A)])
    def quality_history(self):
        return [self.e('terminal',terminal_reason='end_turn'),
                self.e('artifact',2,artifact_complete=True,artifact_sha256=A),
                self.e('budget',3,zero_extra_cost=True)]
    def test_quality_same_artifact_pass_and_fail_conflict_in_both_orders(self):
        yes=self.e('quality',4,independent_quality_pass=True,artifact_sha256=A)
        no=self.e('quality',5,independent_quality_pass=False,artifact_sha256=A)
        for pair in ([yes,no],[no,yes]):
            with self.subTest(order=[x.event_id for x in pair]):
                self.check('CONFLICT',self.quality_history()+pair)
    def test_quality_fail_only_not_ready(self):
        self.check('TERMINAL_CANDIDATE',self.quality_history()+[
            self.e('quality',4,independent_quality_pass=False,artifact_sha256=A)])
    def test_quality_rejection_other_artifact_does_not_conflict(self):
        yes=self.e('quality',4,independent_quality_pass=True,artifact_sha256=A)
        no=self.e('quality',5,independent_quality_pass=False,artifact_sha256='c'*64)
        self.check('REVIEW_READY',self.quality_history()+[yes,no])
    def test_quality_missing_verdict_is_not_negative_verdict(self):
        yes=self.e('quality',4,independent_quality_pass=True,artifact_sha256=A)
        unknown=self.e('quality',5,independent_quality_pass=None,artifact_sha256=A)
        self.check('REVIEW_READY',self.quality_history()+[unknown,yes])
    def test_quality_repeated_identical_fail_remains_candidate(self):
        no=self.e('quality',4,independent_quality_pass=False,artifact_sha256=A)
        self.check('TERMINAL_CANDIDATE',self.quality_history()+[no,no])
    def test_invalid_optional_run_id_is_conflict(self):
        for value in (1, True, ' ', ''):
            with self.subTest(value=value):
                self.check('CONFLICT',[self.e('terminal',provider_run_id=value,terminal_reason='end_turn')],
                           replace(self.i,provider_run_id=value))
    def test_invalid_optional_rpc_id_is_conflict(self):
        for value in (1, True, ' ', ''):
            with self.subTest(value=value):
                self.check('CONFLICT',[self.e('terminal',prompt_rpc_id=value,terminal_reason='end_turn')],
                           replace(self.i,prompt_rpc_id=value))
    def test_bool_integer_equality_cannot_bind_run_or_rpc(self):
        self.check('CONFLICT',[self.e('terminal',provider_run_id=1,prompt_rpc_id=True,terminal_reason='end_turn')],
                   replace(self.i,provider_run_id=True,prompt_rpc_id=1))
    def test_unsupplied_optional_intent_ids_still_legal_before_send(self):
        i=replace(self.i,provider_run_id=None,prompt_rpc_id=None)
        self.check('REMOTE_ACCEPTED',[self.e('transport_accepted',provider_run_id=None,prompt_rpc_id=None)],i)
    def test_job_extra_rpc_metadata_does_not_change_job_contract(self):
        i=replace(self.i,prompt_rpc_id=None)
        self.check('TERMINAL_INCOMPLETE',[self.e('terminal',prompt_rpc_id='unused',terminal_reason='completed')],i)
    def test_job_needs_provider_terminal(self):
        i=Intent('t','attempt-1','synthetic-job',P,'run','')
        self.check('CONFLICT',[self.e('terminal',provider='synthetic-job',provider_run_id='run',prompt_rpc_id=None,terminal_reason='end_turn')],i)
    def test_job_real_terminal_candidate(self):
        i=Intent('t','attempt-1','synthetic-job',P,'run')
        self.check('TERMINAL_INCOMPLETE',[self.e('terminal',provider='synthetic-job',provider_run_id='run',prompt_rpc_id=None,terminal_reason='completed')],i)
    def test_missing_id(self): self.check('CONFLICT',[],replace(self.i,task_id=''))
    def test_no_send_with_artifact(self): self.check('CONFLICT',[self.e('pre_send_failure'),self.e('artifact',2,artifact_complete=True,artifact_sha256=A)])
if __name__=='__main__':unittest.main()
