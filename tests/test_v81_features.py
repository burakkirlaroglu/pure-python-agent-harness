import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from harness.config import get_provider
from harness.command_executor import DockerCommandExecutor, SandboxInfrastructureError
from harness.permission_engine import PermissionEngine
from harness.registry import builtins
from harness.runner import Harness
from harness.tools import ToolError


class V81FeatureTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.workspace = self.root / 'project'
        self.workspace.mkdir()
        self.state = self.workspace / '.agent_state'
        self.registry = builtins()

    def call(self, name, **args):
        return self.registry.execute(name, json.dumps(args), self.workspace, state_dir=self.state)

    def engine(self, approval=lambda *_: 'once', mode='default'):
        return PermissionEngine(self.workspace, self.state, 'test', approval, mode=mode)

    def test_workspace_tool_host_path_no_docker(self):
        info = json.loads(self.call('get_workspace_info'))
        self.assertEqual(info['workspace'], str(self.workspace.resolve()))
        self.assertEqual(info['docker_workdir'], '/workspace')
        self.assertTrue(self.engine().authorize('get_workspace_info', {}).allowed)

    def test_grep_case_insensitive_line_numbers(self):
        (self.workspace/'a.py').write_text('print("Hi")\nHello WORLD\n', encoding='utf-8')
        result = self.call('search_files', query='hello')
        self.assertIn('a.py:2: Hello WORLD', result)

    def test_search_skips_state_and_links(self):
        self.state.mkdir()
        (self.state/'secret.txt').write_text('canary', encoding='utf-8')
        external = self.root/'outside.txt'
        external.write_text('canary', encoding='utf-8')
        (self.workspace/'link.txt').symlink_to(external)
        self.assertEqual(self.call('search_files', query='canary'), '(eşleşme bulunamadı)')
        with self.assertRaises(ToolError):
            self.call('search_files', query='canary', path='.agent_state')

    def test_search_outside_needs_permission(self):
        target = self.root/'other'
        target.mkdir()
        (target/'notes.txt').write_text('searchterm')
        denied = self.engine(lambda *_: 'deny')
        self.assertFalse(denied.authorize('search_files', {'query':'searchterm', 'path':str(target)}).allowed)
        allowed = self.engine()
        decision = allowed.authorize('search_files', {'query':'searchterm', 'path':str(target)})
        self.assertTrue(decision.allowed)
        output = self.registry.execute('search_files', json.dumps({'query':'searchterm','path':str(target)}), self.workspace,
                                       approved_external_path=decision.approved_external_path)
        self.assertIn('searchterm', output)

    def test_edit_requires_permission_and_exact_match(self):
        file = self.workspace/'app.py'
        file.write_text('x=1\ny=2\n', encoding='utf-8')
        calls = []
        engine = self.engine(lambda *a: calls.append(a) or 'once')
        decision = engine.authorize('edit_file', {'path':'app.py','old_text':'x=1','new_text':'x=3'})
        self.assertTrue(decision.allowed)
        self.assertEqual(len(calls),1)
        self.assertIn('Düzenlendi',self.call('edit_file', path='app.py',old_text='x=1',new_text='x=3'))
        self.assertEqual(file.read_text(), 'x=3\ny=2\n')
        with self.assertRaises(ToolError):
            self.call('edit_file', path='app.py', old_text='unmatched', new_text='x')
        self.assertEqual(file.read_text(), 'x=3\ny=2\n')

    def test_edit_rejects_ambiguous_replacement(self):
        (self.workspace/'a.txt').write_text('abc abc')
        with self.assertRaisesRegex(ToolError, 'bir kez'):
            self.call('edit_file',path='a.txt',old_text='abc',new_text='hello')
        self.assertEqual((self.workspace/'a.txt').read_text(), 'abc abc')

    def test_plan_mode_reads_search_but_blocks_edit(self):
        engine = self.engine(mode='plan')
        self.assertTrue(engine.authorize('search_files', {'query':'x'}).allowed)
        self.assertFalse(engine.authorize('edit_file', {'path':'a','old_text':'x','new_text':'y'}).allowed)

    def test_registry_has_tools(self):
        schemas = self.registry.schemas()
        names = {x['function']['name'] for x in schemas}
        self.assertTrue({'get_workspace_info', 'search_files', 'edit_file'} <= names)

    def test_docker_mount_denied_categorized(self):
        err = 'docker: Error response from daemon: invalid mount config for type "bind": operation not permitted'
        with patch('harness.command_executor.shutil.which',return_value='/usr/bin/docker'),\
             patch('harness.command_executor.subprocess.run',return_value=Mock(returncode=125,stdout='',stderr=err)):
            with self.assertRaises(SandboxInfrastructureError) as cm:
                DockerCommandExecutor().run(self.workspace,'pwd')
        self.assertEqual(cm.exception.code, 'mount_denied')
        self.assertIn('File Sharing',str(cm.exception))

    def test_normal_command_failure_remains_tool_result(self):
        with patch('harness.command_executor.shutil.which',return_value='/usr/bin/docker'),\
             patch('harness.command_executor.subprocess.run',return_value=Mock(returncode=1,stdout='',stderr='failed')):
            output = json.loads(self.call('run_command',command='pytest -q'))
        self.assertEqual(output['exit_code'],1)

    def test_harness_no_retry_on_infrastructure_error(self):
        counter = []
        def model_call(*args):
            counter.append(1)
            return {'role':'assistant','content':'','tool_calls':[{'id':'t1','type':'function','function':{
                'name':'run_command','arguments':'{"command":"pwd"}'}}]}
        harness = Harness(self.workspace,self.state,get_provider('ollama'), lambda *_: False,
                          model_call=model_call,session_id='alpha', permission_approval=lambda *_:'once')
        with patch('harness.command_executor.shutil.which',return_value='/usr/bin/docker'),\
             patch('harness.command_executor.subprocess.run',return_value=Mock(returncode=125,stdout='',stderr='operation not permitted invalid mount config')):
            response = harness.ask('pwd?')
        self.assertIn('SANDBOX_INFRASTRUCTURE_ERROR',response)
        self.assertEqual(len(counter),1)
        audit = (self.state/'audit.jsonl').read_text()
        self.assertIn('sandbox_infrastructure_error',audit)

    def test_ephemeral_workspace_context(self):
        seen = []
        def model_call(provider, messages, schemas):
            seen.append(messages)
            return {'role':'assistant','content':'done'}
        harness = Harness(self.workspace,self.state,get_provider('ollama'),lambda *_:False,
                          model_call=model_call,session_id='alpha')
        self.assertEqual(harness.ask('where?'), 'done')
        self.assertIn(str(self.workspace), str(seen[0]))
        self.assertEqual(sum('Current HOST workspace:' in str(m.get('content')) for m in harness.messages),0)

if __name__=='__main__': unittest.main()
