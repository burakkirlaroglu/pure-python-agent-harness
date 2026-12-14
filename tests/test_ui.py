"""UI tests don't require a live provider or modify harness modules."""
import unittest
from unittest.mock import patch, MagicMock
from argparse import Namespace
from pathlib import Path
from ui.theme import Theme
from ui.cli import start

class ThemeTests(unittest.TestCase):
    def test_panel_width_and_content(self):
        ui=Theme(color=False,width=55)
        output=ui.panel('TEST',['hello world','very long ' * 20])
        self.assertIn('hello world',output)
        self.assertTrue(all(len(line)==55 for line in output.splitlines()))

    def test_no_color(self):
        ui=Theme(color=False)
        self.assertNotIn('\x1b[',ui.header('ollama','model','tea','/tmp','default'))

    def test_color(self):
        ui=Theme(color=True)
        self.assertIn('\x1b[',ui.strong('agent'))

    def test_team(self):
        self.assertIn('cleaning',Theme(color=False).team([
            {'session_id':'cleaning','task':'vacuum','status':'working'}], 'tea'))

    def test_ui_does_not_change_core(self):
        runner=MagicMock()
        runner.session_id='tea'; runner.workspace=Path('/tmp/project')
        runner.board.list.return_value=[{'session_id':'tea','status':'idle','task':''}]
        args=Namespace(no_color=True, provider='ollama',model=None,session='tea',workspace=Path('/tmp/project'),
            isolate_workspace=False,state_dir=Path('/tmp/state'),permission_mode='default',permission_rules=None)
        with patch('ui.cli.get_provider',return_value=Namespace(name='ollama',model='test')):
            with patch('ui.cli.Harness',return_value=runner):
                with patch('builtins.print'):
                    inputs=iter(['/team','/exit'])
                    ret=start(args,output=Theme(color=False),input_fn=lambda _prompt: next(inputs))
        self.assertEqual(ret,0)
        runner.ask.assert_not_called()

if __name__=='__main__': unittest.main()
