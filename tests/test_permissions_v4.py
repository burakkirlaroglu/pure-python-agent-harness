import json
import tempfile
import unittest
from pathlib import Path
from harness.permission_engine import PermissionEngine, Rule


class PermissionV4Tests(unittest.TestCase):
    def prepare(self, tmp, approval, **kwargs):
        root = Path(tmp)
        ws = root / 'work'; ws.mkdir(exist_ok=True)
        return PermissionEngine(ws, root / 'state', 'alpha', approval, **kwargs)

    def test_internal_read_allow_external_asks(self):
        with tempfile.TemporaryDirectory() as tmp:
            answers = []
            def approve(*v):
                answers.append(v)
                return 'deny'
            engine = self.prepare(tmp, approve)
            self.assertTrue(engine.authorize('read_file', {'path':'notes.txt'}).allowed)
            self.assertFalse(engine.authorize('read_file', {'path':str(Path(tmp)/'secret')}).allowed)
            self.assertEqual(answers[0][1], 'external')
            log = (Path(tmp)/'state'/'permissions.jsonl').read_text()
            self.assertIn('permission_asked',log)
            self.assertIn('permission_denied',log)

    def test_session_grant_is_exact(self):
        with tempfile.TemporaryDirectory() as tmp:
            calls = []
            engine = self.prepare(tmp, lambda *p: (calls.append(p), 'session')[1])
            self.assertTrue(engine.authorize('write_file', {'path':'a.txt','content':'x'}).allowed)
            self.assertTrue(engine.authorize('write_file', {'path':'a.txt','content':'y'}).allowed)
            self.assertTrue(engine.authorize('write_file', {'path':'b.txt','content':'z'}).allowed)
            self.assertEqual(len(calls), 2)

    def test_project_grant_persisted(self):
        with tempfile.TemporaryDirectory() as tmp:
            first = self.prepare(tmp, lambda *_: 'project')
            self.assertTrue(first.authorize('write_file', {'path':'a.txt'}).allowed)
            second = PermissionEngine(first.workspace, first.state_dir,'beta',lambda *_: self.fail('should not ask'))
            self.assertTrue(second.authorize('write_file', {'path':'a.txt'}).allowed)
            second.revoke_project_grants()
            third = PermissionEngine(first.workspace, first.state_dir,'beta',lambda *_:'deny')
            self.assertFalse(third.authorize('write_file', {'path':'a.txt'}).allowed)

    def test_deny_rule_overrides_grant(self):
        with tempfile.TemporaryDirectory() as tmp:
            engine = self.prepare(tmp, lambda *_: 'project')
            self.assertTrue(engine.authorize('write_file', {'path':'a.txt'}).allowed)
            engine.rules.append(Rule('write_file','deny',str(engine.workspace/'a.txt')))
            self.assertFalse(engine.authorize('write_file', {'path':'a.txt'}).allowed)

    def test_external_grant_exact_tool_and_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            engine = self.prepare(tmp, lambda *_: 'session')
            outside = str(Path(tmp)/'secret.txt')
            ok = engine.authorize('read_file', {'path':outside})
            self.assertTrue(ok.allowed)
            self.assertEqual(ok.approved_external_path, Path(outside))
            self.assertFalse(engine.authorize('read_file', {'path':str(engine.state_dir/'permissions.json')}).allowed)

    def test_plan_and_dontask(self):
        with tempfile.TemporaryDirectory() as tmp:
            e = self.prepare(tmp, lambda *_: self.fail('should not ask'), mode='plan')
            self.assertFalse(e.authorize('write_file', {'path':'a'}).allowed)
            self.assertTrue(e.authorize('read_file', {'path':'a'}).allowed)
            e.mode = 'dontAsk'
            self.assertFalse(e.authorize('run_command', {'command':'pwd'}).allowed)

    def test_audit_does_not_include_content_or_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            e = self.prepare(tmp, lambda *_:'once')
            self.assertTrue(e.authorize('run_command', {'command':'git status --short'}).allowed)
            self.assertTrue(e.authorize('write_file', {'path':'a','content':'PRIVATE_PAYLOAD'}).allowed)
            log=e.audit_file.read_text()
            self.assertNotIn('PRIVATE_PAYLOAD',log)
            self.assertNotIn('git status --short',log)
            self.assertIn('permission_allowed',log)

    def test_protect_state_directory_inside_workspace(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws=Path(tmp)
            state=ws/'.agent_state'
            e=PermissionEngine(ws,state,'alpha',lambda *_:'once')
            self.assertFalse(e.authorize('write_file', {'path':'.agent_state/permissions.json','content':'hack'}).allowed)

if __name__ == '__main__':
    unittest.main()

class IntegrationPermissionTests(unittest.TestCase):
    def test_runner_logs_permission_request_and_success(self):
        from harness.runner import Harness
        from harness.config import get_provider
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp)
            events = []
            answers=iter([
                {'role':'assistant','content':'','tool_calls':[
                    {'id':'call-v4','type':'function','function':{'name':'write_file',
                     'arguments':json.dumps({'path':'created.txt','content':'hello'})}}]},
                {'role':'assistant','content':'finished'}
            ])
            h = Harness(base/'work',base/'state',get_provider('ollama'),lambda *_:False,
                        model_call=lambda *_:next(answers),
                        permission_approval=lambda *p:(events.append(p),'once')[1])
            self.assertEqual(h.ask('create a file'), 'finished')
            self.assertEqual((base/'work'/'created.txt').read_text(), 'hello')
            self.assertEqual(len(events),1)
            rows=[json.loads(line) for line in h.permission_engine.audit_file.read_text().splitlines()]
            self.assertIn('permission_asked',[r['event'] for r in rows])
            self.assertIn('permission_allowed',[r['event'] for r in rows])
            self.assertEqual(rows[-1]['tool'],'write_file')
