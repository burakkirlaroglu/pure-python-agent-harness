import json
import tempfile
import unittest
from pathlib import Path
from harness.config import get_provider
from harness.runner import Harness
from harness.tools import execute, ToolError, calculator, inside, run_command


class ToolTests(unittest.TestCase):
    def test_calculator(self):
        self.assertEqual(calculator("(12 + 5) * 3"), "51")
        with self.assertRaises(ToolError):
            calculator("__import__('os').system('echo BAD')")

    def test_file_guard(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            execute("write_file", json.dumps({"path": "notes.txt", "content": "hello"}), root)
            self.assertEqual(execute("read_file", '{"path":"notes.txt"}', root), "hello")
            with self.assertRaises(ToolError):
                inside(root, "../../etc/passwd")
            with self.assertRaises(ToolError):
                run_command(root, "rm -rf .")

    def test_symlink_guard(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "escape").symlink_to(Path(td).parent, target_is_directory=True)
            with self.assertRaises(ToolError):
                inside(root, "escape/something")


class RunnerTests(unittest.TestCase):
    def test_tool_then_answer_and_persistence(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            answers = iter([
                {"role": "assistant", "content": "", "tool_calls": [{
                    "id": "call_1", "type": "function", "function": {
                        "name": "calculator", "arguments": '{"expression":"2+3"}'}}]},
                {"role": "assistant", "content": "Sonuç 5"},
            ])
            def fake_model(provider, messages, tools):
                return next(answers)
            runner = Harness(root / "workspace", root / "state", get_provider("ollama"),
                             lambda name, args: True, fake_model)
            self.assertEqual(runner.ask("2+3?"), "Sonuç 5")
            self.assertTrue((root / "state" / "audit.jsonl").exists())
            resumed = Harness(root / "workspace", root / "state", get_provider("ollama"),
                              lambda name, args: False, fake_model)
            self.assertTrue(any(m.get("role") == "tool" and m.get("content") == "5" for m in resumed.messages))

    def test_denial(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            replies = iter([
                {"role": "assistant", "content": "", "tool_calls": [{
                    "id": "call_2", "type": "function", "function": {
                        "name": "write_file", "arguments": '{"path":"a.txt","content":"secret"}'}}]},
                {"role": "assistant", "content": "İzin verilmedi"},
            ])
            runner = Harness(root / "workspace", root / "state", get_provider("ollama"),
                             lambda *_: False, lambda *_: next(replies))
            self.assertEqual(runner.ask("Dosya oluştur"), "İzin verilmedi")
            self.assertFalse((root / "workspace" / "a.txt").exists())


if __name__ == "__main__":
    unittest.main()
