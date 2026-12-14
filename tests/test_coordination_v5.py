import tempfile
import unittest
from pathlib import Path
from harness.runner import Harness
from harness.config import get_provider


class SessionCoordinationTests(unittest.TestCase):
    def test_independent_histories_and_shared_task_status(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            observed = {}

            def a_model(_, messages, __):
                observed['a'] = messages
                return {'role': 'assistant', 'content': 'çay tamam'}

            def b_model(_, messages, __):
                observed['b'] = messages
                return {'role': 'assistant', 'content': 'ev tamam'}

            args = (root/'workspace', root/'state', get_provider('ollama'), lambda *_: False)
            a = Harness(*args, model_call=a_model, session_id='tea')
            b = Harness(*args, model_call=b_model, session_id='clean')
            a.set_task('Çay hazırlıyor')
            b.set_task('Evi süpürüyor')
            # Filesystem roots can be distinct while session status is shared.
            self.assertNotEqual((root / 'isolated' / 'tea').resolve(), (root / 'isolated' / 'clean').resolve())
            self.assertEqual(a.ask('Sadece çay konusunda cevap ver'), 'çay tamam')
            self.assertEqual(b.ask('Sadece ev temizliği konusunda cevap ver'), 'ev tamam')
            self.assertFalse(any('Sadece çay konusunda cevap ver' in str(m) for m in b.messages))
            self.assertFalse(any('Sadece ev temizliği konusunda cevap ver' in str(m) for m in a.messages))
            self.assertIn('Çay hazırlıyor', str(observed['b']))
            self.assertNotIn('Sadece çay konusunda cevap ver', str(observed['b']))
            self.assertNotIn('Sadece ev temizliği konusunda cevap ver', str(observed['a']))
            self.assertEqual(len(a.board.list()), 2)
            self.assertNotEqual(a.history_file, b.history_file)
            self.assertFalse(any('Çay hazırlıyor' in str(m) for m in b.messages))
            a_reloaded = Harness(*args, model_call=a_model, session_id='tea')
            self.assertTrue(any('Sadece çay konusunda cevap ver' in str(m) for m in a_reloaded.messages))
            self.assertFalse(any('Sadece ev temizliği konusunda cevap ver' in str(m) for m in a_reloaded.messages))

    def test_status_changes_and_reset(self):
        with tempfile.TemporaryDirectory() as td:
            root=Path(td)
            def model(*_): return {'role': 'assistant', 'content': 'ok'}
            h=Harness(root/'ws',root/'state',get_provider('ollama'),lambda *_:False,model_call=model,session_id='x')
            h.set_task('Yapılacak iş')
            self.assertEqual(h.board.list()[0]['status'], 'working')
            h.ask('Merhaba')
            self.assertEqual(h.board.list()[0]['status'], 'completed')
            h.reset()
            self.assertEqual(h.board.list()[0]['status'], 'idle')
            self.assertEqual(h.board.list()[0]['task'], '')

if __name__ == '__main__': unittest.main()
