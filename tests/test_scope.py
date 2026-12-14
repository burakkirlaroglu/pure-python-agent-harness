import json
import tempfile
import unittest
from pathlib import Path
from harness.permissions import WorkspaceScope
from harness.registry import builtins
from harness.runner import Harness
from harness.config import get_provider
from harness.tools import ToolError


class ScopeTests(unittest.TestCase):
    def test_internal_no_external_prompt(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / 'ws'
            root.mkdir()
            scope = WorkspaceScope(root, lambda *_: self.fail('should not ask'))
            self.assertEqual(scope.authorize('read_file', {'path':'hello.txt'}), (True, None))

    def test_external_deny_then_approve_single_call(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / 'ws'
            root.mkdir()
            secret = Path(td) / 'private.txt'
            secret.write_text('private')
            decisions = iter([False, True])
            prompted = []
            scope = WorkspaceScope(root, lambda name, path: (prompted.append((name,path)), next(decisions))[1])
            self.assertEqual(scope.authorize('read_file', {'path': str(secret)}), (False, None))
            ok, grant = scope.authorize('read_file', {'path':str(secret)})
            self.assertTrue(ok)
            self.assertEqual(builtins().execute('read_file', json.dumps({'path':str(secret)}), root, approved_external_path=grant), 'private')
            with self.assertRaises(ToolError):
                builtins().execute('read_file', json.dumps({'path':str(secret)}), root)
            self.assertEqual(len(prompted),2)

    def test_grant_cannot_read_different_path(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)/'ws'; root.mkdir()
            a = Path(td)/'a.txt'; b = Path(td)/'b.txt'
            a.write_text('a'); b.write_text('b')
            with self.assertRaises(ToolError):
                builtins().execute('read_file',json.dumps({'path':str(b)}),root,approved_external_path=a)

    def test_runner_rejection_and_approval(self):
        with tempfile.TemporaryDirectory() as td:
            base=Path(td)
            ws=base/'ws'; ws.mkdir()
            outside=base/'outside.txt'; outside.write_text('external')
            def responses():
                yield {'role':'assistant','content':'','tool_calls':[{'id':'c1','type':'function','function':{'name':'read_file','arguments':json.dumps({'path':str(outside)})}}]}
                yield {'role':'assistant','content':'ok'}
            stream=responses()
            h=Harness(ws,base/'state',get_provider('ollama'),lambda *_: True,
                      lambda *_: next(stream), approve_external=lambda *_: False)
            self.assertEqual(h.ask('read'), 'ok')
            self.assertIn('reddedildi',str(h.messages))

    def test_symlink_outside_requires_approval(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)/'ws'; root.mkdir()
            outside=Path(td)/'outside'; outside.mkdir()
            (root/'link').symlink_to(outside, target_is_directory=True)
            scope=WorkspaceScope(root,lambda *_: False)
            self.assertEqual(scope.authorize('list_files',{'path':'link'}),(False,None))

if __name__=='__main__':
    unittest.main()
