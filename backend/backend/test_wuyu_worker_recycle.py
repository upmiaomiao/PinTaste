"""op209: an idle worker stuck in memory_wait recycles itself; a busy one never does.

Exercises the actual workflow_worker.serve() loop with a synthetic app/service, so the
real exit path (heartbeat, drain, lock release, exit code) is what is tested.
"""
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import patch
import os
import tempfile
import threading
import unittest

import workflow_worker as worker
from services import wuyu_resource_limits as resource


class Clock:
    def __init__(self):self.now=0.0
    def __call__(self):return self.now


class LoopCap(Exception):
    """Raised by the fake heartbeat after N iterations: a never-ending loop fails fast."""


class FastEvent:
    """threading.Event stand-in whose wait() returns at once (no 2-second sleeps)."""
    def __init__(self):self._set=False
    def set(self):self._set=True
    def is_set(self):return self._set
    def wait(self,timeout=None):return self._set


class IdleMemoryRecycleTests(unittest.TestCase):
    WAIT={'allowed':False,'reason':'memory_wait'}

    def test_needs_continuous_idle_memory_wait_with_queued_work_for_the_whole_grace(self):
        clock=Clock();recycle=worker.IdleMemoryRecycle(180,clock)
        self.assertFalse(recycle.due(self.WAIT,True,True))
        clock.now=179;self.assertFalse(recycle.due(self.WAIT,True,True))
        clock.now=180;self.assertTrue(recycle.due(self.WAIT,True,True))

    def test_any_break_in_the_condition_restarts_the_grace(self):
        for interruption in [({'allowed':True,'reason':'available'},True,True),
                             (self.WAIT,False,True),(self.WAIT,True,False),
                             ({'allowed':False,'reason':'memory_state_unknown'},True,True)]:
            clock=Clock();recycle=worker.IdleMemoryRecycle(180,clock)
            recycle.due(self.WAIT,True,True);clock.now=170
            self.assertFalse(recycle.due(*interruption))
            clock.now=200;self.assertFalse(recycle.due(self.WAIT,True,True))
            clock.now=380;self.assertTrue(recycle.due(self.WAIT,True,True))

    def test_never_recycles_while_a_job_runs_however_long_memory_waits(self):
        clock=Clock();recycle=worker.IdleMemoryRecycle(180,clock)
        for second in range(0,3600,2):
            clock.now=second;self.assertFalse(recycle.due(self.WAIT,False,True))

    def test_nothing_queued_means_nobody_is_blocked_so_no_restart(self):
        clock=Clock();recycle=worker.IdleMemoryRecycle(180,clock)
        for second in range(0,3600,2):
            clock.now=second;self.assertFalse(recycle.due(self.WAIT,True,False))


class ServeLoopTests(unittest.TestCase):
    def setUp(self):
        self.directory=tempfile.mkdtemp(prefix='op209-worker-')
        self.env=patch.dict(os.environ,{'WUYU_WORKFLOW_EXECUTION_MODE':'worker','WUYU_STATE_DIR':self.directory})
        self.env.start();self.addCleanup(self.env.stop)

    def service(self,busy=False):
        state={'busy':busy}
        futures={'job':SimpleNamespace(done=lambda:not state['busy'])}
        calls=[]
        service=SimpleNamespace(execution_mode='worker',futures=futures,future_lock=threading.Lock(),
            scheduler=SimpleNamespace(is_alive=lambda:True),start_worker=lambda:None,
            shutdown=lambda:calls.append('shutdown'),state=state,
            terminal_status=lambda:{'pending_terminal':0,'active_terminal_attempts':0},
            terminal_owner=SimpleNamespace(occupied=lambda:{},retry_due=lambda:None))
        app=SimpleNamespace(config={'WUYU_WORKFLOW_MEMORY_HIGH_BYTES':3000},extensions={'wuyu_workflow':service},
            app_context=lambda:nullcontext(),logger=SimpleNamespace(warning=lambda *a,**k:calls.append('logged')))
        service.app=app
        return app,service,calls

    def run_serve(self,app,recycle,queued=True,memory=None,max_loops=200):
        """Drive the real loop. Each heartbeat counts one iteration; a hard cap turns a
        loop that would never end into a test failure instead of a hang."""
        memory=memory or {'allowed':False,'reason':'memory_wait'}
        service=app.extensions['wuyu_workflow']
        loops=[0]
        def heartbeat(state,*a,**k):
            if state=='ready':
                loops[0]+=1
                if loops[0]>max_loops:
                    service.state['busy']=False  # let the real drain finish without os._exit
                    raise LoopCap()
        def never_exit(code):raise AssertionError('serve() must not hard-exit in these tests')
        with patch.object(worker,'state_directory',return_value=self.directory), \
             patch.object(worker,'worker_owner',side_effect=lambda d:nullcontext()), \
             patch.object(worker,'write_heartbeat',side_effect=heartbeat), \
             patch.object(worker,'write_capacity_snapshot'), \
             patch.object(worker,'queued_job_waiting',return_value=queued), \
             patch.object(resource,'memory_admission',return_value=memory), \
             patch.object(worker.signal,'signal'), \
             patch.object(worker.os,'_exit',side_effect=never_exit), \
             patch.object(worker.threading,'Event',FastEvent):
            return worker.serve(factory=lambda:app,drain_seconds=0,recycle=recycle),loops[0]

    def test_idle_worker_stuck_in_memory_wait_exits_with_restart_code_after_clean_shutdown(self):
        app,service,calls=self.service()
        clock=Clock();recycle=worker.IdleMemoryRecycle(4,clock)
        original=recycle.due
        def tick(*args):clock.now+=2;return original(*args)
        recycle.due=tick
        code,loops=self.run_serve(app,recycle)
        self.assertEqual(code,worker.IDLE_RECYCLE_EXIT)
        self.assertEqual(loops,3)  # t=2 starts the clock, t=4 not yet, t=6 >= 4s grace
        self.assertEqual(calls,['logged','shutdown'])

    def test_busy_worker_is_never_recycled(self):
        app,service,calls=self.service(busy=True)
        clock=Clock();recycle=worker.IdleMemoryRecycle(4,clock)
        original=recycle.due
        def tick(*args):clock.now+=2;return original(*args)
        recycle.due=tick
        with self.assertRaises(LoopCap):self.run_serve(app,recycle,max_loops=100)
        self.assertNotIn('logged',calls)

    def test_disabled_grace_never_recycles(self):
        app,service,calls=self.service()
        with self.assertRaises(LoopCap):self.run_serve(app,worker.IdleMemoryRecycle(0),max_loops=60)
        self.assertNotIn('logged',calls)

    def test_memory_available_never_recycles(self):
        app,service,calls=self.service()
        clock=Clock();recycle=worker.IdleMemoryRecycle(4,clock)
        original=recycle.due
        def tick(*args):clock.now+=2;return original(*args)
        recycle.due=tick
        with self.assertRaises(LoopCap):
            self.run_serve(app,recycle,memory={'allowed':True,'reason':'available'},max_loops=60)
        self.assertNotIn('logged',calls)

    def test_main_turns_the_recycle_code_into_a_process_exit_code(self):
        with patch.object(worker,'serve',return_value=worker.IDLE_RECYCLE_EXIT), \
             patch('sys.argv',['workflow_worker']):
            with self.assertRaises(SystemExit) as raised:worker.main()
        self.assertEqual(raised.exception.code,75)
        with patch.object(worker,'serve',return_value=0),patch('sys.argv',['workflow_worker']):
            worker.main()  # clean stop: no SystemExit


if __name__=='__main__':
    unittest.main()
