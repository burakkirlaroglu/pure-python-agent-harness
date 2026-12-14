"""Regression tests for UnicodeEncodeError: surrogates not allowed."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from harness.text_safety import safe_text, safe_data
from harness.storage import save_history, load_history, audit
from harness.tools import list_files, run_command
from harness.model import chat
from harness.config import Provider
from ui.theme import Theme


class UnicodeSafetyTests(unittest.TestCase):
    def test_invalid_surrogate_becomes_visible_escape(self):
        value = 'normal Türkçe\udcc3son'
        self.assertEqual(safe_text(value), r'normal Türkçe\udcc3son')
        safe_text(value).encode('utf-8')
        self.assertEqual(safe_text('İstanbul çay'), 'İstanbul çay')

    def test_nested_json_payload_and_tool_calls(self):
        payload = {'messages': [{'role': 'tool', 'content': 'name\udcc3.txt'}],
                   'tools': [{'name': 'read_file'}]}
        encoded = json.dumps(safe_data(payload), ensure_ascii=False).encode('utf-8')
        self.assertIn(b'\\udcc3', encoded)

    def test_history_and_audit_remain_writable(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            history = folder / 'sessions' / 'tea.json'
            save_history(history, [{'role': 'user', 'content': 'broken\udcc3'}])
            loaded = load_history(history)
            self.assertEqual(loaded[0]['content'], r'broken\udcc3')
            audit(folder / 'audit.jsonl', 'event', filename='oops\udcc3')
            record = json.loads((folder / 'audit.jsonl').read_text(encoding='utf-8'))
            self.assertEqual(record['filename'], r'oops\udcc3')

    def test_legacy_history_is_sanitized_on_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / 'session.json'
            f.write_text(json.dumps([{'role': 'tool', 'content': 'x\udcc3'}]), encoding='utf-8')
            self.assertEqual(load_history(f)[0]['content'], r'x\udcc3')

    def test_list_files_handles_surrogate_filename(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            filename = 'broken\udcc3.txt'
            try:
                (folder / filename).touch()
            except (UnicodeEncodeError, OSError):
                self.skipTest('OS does not support surrogateescaped filenames')
            result = list_files(folder)
            result.encode('utf-8')
            self.assertIn(r'broken\udcc3.txt', result)

    def test_cli_panel_handles_surrogate(self):
        panel = Theme(color=False, width=70).answer('bad\udcc3\nİyi')
        panel.encode('utf-8')
        self.assertIn(r'\udcc3', panel)

    def test_model_http_payload_sanitization(self):
        # urllib json.load consumes .read(), so return a JSON stream.
        import io
        class Resp(io.BytesIO):
            def __enter__(self): return self
            def __exit__(self, *args): self.close()
        def server(req, timeout):
            req.data.decode('utf-8')
            self.assertIn(r'\udcc3', req.data.decode('utf-8'))
            return Resp(b'{"choices":[{"message":{"role":"assistant","content":"ok"}}]}')
        provider = Provider('ollama', 'test', 'http://localhost:11434/v1', '')
        with patch('harness.model.request.urlopen', side_effect=server):
            self.assertEqual(chat(provider,[{'role':'user','content':'bad\udcc3'}],[])['content'], 'ok')

    def test_subprocess_invalid_byte_output(self):
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as tmp:
            with patch('harness.command_executor.shutil.which', return_value='/usr/bin/docker'), \
                 patch('harness.command_executor.subprocess.run') as runner:
                runner.return_value = Mock(returncode=0, stdout='x\udcc3', stderr='')
                result = run_command(Path(tmp), 'pwd')
                self.assertEqual(json.loads(result)['stdout'], r'x\udcc3')
                self.assertEqual(runner.call_args.kwargs['errors'], 'backslashreplace')
                # Sending the tool result via safe_data makes it UTF-8 encodable.
                json.dumps(safe_data({'result': result}), ensure_ascii=False).encode('utf-8')


if __name__ == '__main__': unittest.main()
