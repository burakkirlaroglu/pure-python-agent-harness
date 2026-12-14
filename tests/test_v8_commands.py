import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from harness.command_executor import DockerCommandExecutor, CommandExecutionError
from harness.manual_permissions import ManualRules
from harness.permission_engine import PermissionEngine
from harness.permission_cli import handle
from harness.tools import run_command, ToolError


class V8PermissionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ws = Path(self.tmp.name) / 'project'
        self.ws.mkdir()
        self.state = self.ws / '.agent_state'
        self.manual = ManualRules(self.state, self.ws, 'alpha')
        self.requests = []
        def approve(*args):
            self.requests.append(args)
            return 'once'
        self.engine = PermissionEngine(self.ws, self.state, 'alpha', approve, manual_rules=self.manual)

    def test_exact_command_allow_and_other_commands_ask(self):
        self.manual.add('run_command','allow','pytest -q')
        self.assertTrue(self.engine.authorize('run_command', {'command':'pytest -q'}).allowed)
        self.assertEqual(self.requests, [])
        self.assertTrue(self.engine.authorize('run_command', {'command':'pytest -vv'}).allowed)
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(self.requests[0][2], 'pytest -vv')

    def test_wildcard_allow_rejected(self):
        with self.assertRaises(ValueError):
            self.manual.add('run_command', 'allow', 'pytest *')

    def test_deny_outweighs_approval(self):
        self.manual.add('run_command','deny','rm -rf *')
        self.assertFalse(self.engine.authorize('run_command', {'command':'rm -rf /workspace'}).allowed)
        self.assertEqual(self.requests, [])

    def test_cli_add_remove_and_audit(self):
        self.assertIn('Added', handle('/permission add run_command allow "git status"',self.engine))
        self.assertIn('git status', handle('/permission list', self.engine))
        self.assertIn('Removed', handle('/permission remove 1', self.engine))
        self.assertIn('manual_rule_added', (self.state/'permissions.jsonl').read_text())
        self.assertIn('manual_rule_removed', (self.state/'permissions.jsonl').read_text())
        self.assertNotIn('git status', (self.state/'permissions.jsonl').read_text())

    def test_project_scoped_rules_not_usable_in_another_workspace(self):
        self.manual.add('run_command','allow','git status')
        other = self.ws / 'other'; other.mkdir()
        self.assertEqual(ManualRules(self.state, other, 'beta').list(), [])

    def test_state_files_denied_even_with_allow(self):
        self.manual.add('read_file', 'allow', '*')
        self.assertFalse(self.engine.authorize('read_file',{'path':'.agent_state/manual_rules.json'}).allowed)


class V8SandboxTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ws = Path(self.tmp.name); self.state = self.ws/'.agent_state'; self.state.mkdir()

    def test_docker_hardening_args(self):
        args = DockerCommandExecutor().build_argv(self.ws, 'pytest -q', state_dir=self.ws/'.agent_state')
        joined = ' '.join(args)
        self.assertIn('--network none', joined)
        self.assertIn('--cap-drop ALL', joined)
        self.assertIn('--read-only', args)
        self.assertIn('--tmpfs /workspace/.agent_state:', joined)
        self.assertEqual(args[-4:-1], ['30','sh','-lc'])
        self.assertEqual(args[-1], 'pytest -q')
        self.assertNotIn('/var/run/docker.sock', joined)

    def test_missing_docker_is_fail_closed(self):
        with patch('harness.command_executor.shutil.which',return_value=None):
            with self.assertRaises(ToolError):
                run_command(self.ws, 'echo hello')


    def test_runner_command_approval_audit_and_sandbox(self):
        from harness.runner import Harness
        from harness.config import get_provider
        answers = iter([
            {'role': 'assistant', 'content': '', 'tool_calls': [
                {'id': 'command-v8', 'type': 'function', 'function':
                 {'name':'run_command', 'arguments': json.dumps({'command':'pytest -q'})}}]},
            {'role': 'assistant', 'content': 'done'}
        ])
        with patch('harness.command_executor.shutil.which', return_value='/usr/bin/docker'), \
             patch('harness.command_executor.subprocess.run', return_value=Mock(returncode=0, stdout='tests passed', stderr='')):
            h = Harness(self.ws, self.state, get_provider('ollama'), lambda *_: False,
                        model_call=lambda *_: next(answers), session_id='alpha',
                        permission_approval=lambda *_: 'once')
            self.assertEqual(h.ask('run tests'), 'done')
        log = (self.state / 'permissions.jsonl').read_text()
        self.assertIn('permission_asked', log)
        self.assertIn('permission_allowed', log)
        self.assertNotIn('pytest -q', log)
        history = (self.state / 'sessions' / 'alpha.json').read_text()
        self.assertIn('tests passed', history)

    def test_invalid_cmd_never_runs(self):
        with self.assertRaises(CommandExecutionError):
            DockerCommandExecutor().build_argv(self.ws, ' ')

    def test_subprocess_result_is_returned(self):
        with patch('harness.command_executor.shutil.which',return_value='/bin/docker'), \
             patch('harness.command_executor.subprocess.run', return_value=Mock(returncode=0,stdout='OK',stderr='')) as run:
            result = json.loads(run_command(self.ws,'echo hello',state_dir=self.ws/'.agent_state'))
            self.assertEqual(result['stdout'],'OK')
            self.assertEqual(run.call_args.args[0][0:2], ['docker','run'])

if __name__ == '__main__': unittest.main()
