import tempfile
import unittest
from pathlib import Path
from decimal import Decimal
from unittest.mock import patch, MagicMock
from harness.config import get_provider
from harness.usage import normalize_usage, estimate_cost, UsageStore
from harness.runner import Harness
from harness.model import chat
from ui.usage_view import usage_lines

class UsageTests(unittest.TestCase):
    def test_normalize_cached_and_ollama(self):
        self.assertEqual(normalize_usage({'prompt_tokens': 100, 'completion_tokens': 20,
            'prompt_tokens_details': {'cached_tokens': 40}})['cached_tokens'], 40)
        self.assertEqual(normalize_usage({'prompt_eval_count': 21, 'eval_count': 9})['total_tokens'], 30)
        self.assertIsNone(normalize_usage({}))

    def test_pricing_cached(self):
        self.assertEqual(estimate_cost('openai', 'gpt-4.1-mini', {
            'input_tokens': 1000000, 'output_tokens': 1000000, 'cached_tokens': 500000}), '1.85')
        self.assertIsNone(estimate_cost('ollama', 'llama3.2', {'input_tokens': 1, 'output_tokens': 1, 'cached_tokens': 0}))

    def test_session_isolation_and_aggregate(self):
        with tempfile.TemporaryDirectory() as d:
            store = UsageStore(Path(d))
            store.record('tea', 'openai', 'gpt-4.1-mini', {'prompt_tokens': 100, 'completion_tokens': 20})
            store.record('cleaning', 'ollama', 'llama3.2', {'prompt_tokens': 9, 'completion_tokens': 5})
            self.assertEqual(store.summary('tea')['total_tokens'], 120)
            self.assertEqual(store.summary('cleaning')['total_tokens'], 14)
            self.assertEqual(store.summary()['total_tokens'], 134)
            self.assertEqual(store.summary()['unpriced_calls'], 1)
            self.assertEqual(store.summary(month='1970-01')['calls'], 0)

    def test_runner_usage_saved_but_not_in_history(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            def fake(_provider, _messages, _tools):
                return {'role':'assistant', 'content':'ok', '_usage':{
                    'prompt_tokens': 12, 'completion_tokens': 4}, '_model': 'gpt-4.1-mini'}
            a = Harness(root/'ws', root/'state', get_provider('openai'), lambda *_: False,
                        model_call=fake, session_id='tea')
            b = Harness(root/'ws', root/'state', get_provider('openai'), lambda *_: False,
                        model_call=fake, session_id='cleaning')
            a.ask('first'); a.ask('second'); b.ask('only one')
            self.assertEqual(a.usage_store.summary('tea')['calls'], 2)
            self.assertEqual(b.usage_store.summary('cleaning')['calls'], 1)
            self.assertFalse(any('_usage' in m for m in a.messages))
            a.reset()
            self.assertEqual(a.usage_store.summary('tea')['calls'], 2)

    def test_tool_loop_counts_multiple_model_calls(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            calls = [
                {'role':'assistant', 'content':'', 'tool_calls':[{'id':'x1','type':'function','function':{'name':'calculator','arguments':'{"expression":"2+2"}'}}],
                 '_usage':{'prompt_tokens': 20, 'completion_tokens': 4}},
                {'role':'assistant', 'content':'4', '_usage':{'prompt_tokens': 25, 'completion_tokens': 7}},
            ]
            a = Harness(root/'ws', root/'state', get_provider('ollama'), lambda *_: True,
                        model_call=lambda *_: calls.pop(0), session_id='tea')
            self.assertEqual(a.ask('calculate'), '4')
            self.assertEqual(a.usage_store.summary('tea')['calls'], 2)
            self.assertEqual(a.usage_store.summary('tea')['total_tokens'], 56)

    def test_real_model_response_usage_extracted(self):
        from harness.config import Provider
        import io, json
        payload = {'id': 'req123', 'model': 'gpt-4.1-mini', 'choices': [{'message': {'role': 'assistant','content':'done'}}],
                   'usage': {'prompt_tokens': 11, 'completion_tokens': 5}}
        class Response:
            def __enter__(self): return io.BytesIO(json.dumps(payload).encode())
            def __exit__(self, *_): pass
        with patch('harness.model.request.urlopen', return_value=Response()):
            result = chat(Provider('openai','gpt-4.1-mini','https://example.test/v1','dummy'), [], [])
        self.assertEqual(result['_usage']['total_tokens'], 16)
        self.assertEqual(result['_request_id'], 'req123')

    def test_usage_panel_does_not_claim_balance(self):
        with tempfile.TemporaryDirectory() as d:
            store = UsageStore(Path(d))
            store.record('a', 'ollama','llama3.2',{'prompt_tokens':5,'completion_tokens':6})
            lines = usage_lines(store.summary(), 'all sessions', 'ollama', Decimal('5'),store.summary())
            text = '\n'.join(lines)
            self.assertIn('Unknown', text)
            self.assertIn('unpriced calls exist', text)

if __name__ == '__main__': unittest.main()
