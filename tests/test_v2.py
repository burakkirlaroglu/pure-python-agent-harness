import tempfile
import unittest
from pathlib import Path
from harness.config import get_provider
from harness.permissions import PermissionPolicy
from harness.registry import Tool, ToolRegistry, builtins
from harness.runner import Harness
from harness.tools import ToolError


class RegistryTests(unittest.TestCase):
    def test_custom_tool_and_validation(self):
        registry = ToolRegistry()
        registry.register(Tool("hello", "Say hello", {"name": {"type": "string"}}, ("name",), lambda name: f"Hello {name}", False))
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(registry.execute("hello", '{"name":"Ada"}', Path(tmp)), "Hello Ada")
            with self.assertRaises(ToolError):
                registry.execute("hello", '{"name": 2}', Path(tmp))
            with self.assertRaises(ToolError):
                registry.execute("hello", '{"other": "Ada"}', Path(tmp))

    def test_permissions(self):
        policy = PermissionPolicy(lambda *_: False, auto_allow={"calculator"}, denied={"write_file"})
        self.assertEqual(policy.decide("calculator", {}), "allow")
        self.assertEqual(policy.decide("write_file", {}), "deny")
        self.assertEqual(policy.decide("read_file", {}), "deny")

    def test_sessions_isolated(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            def fake_model(*_):
                return {"role": "assistant", "content": "tamam"}
            a = Harness(root / "ws", root / "state", get_provider("ollama"), lambda *_: False, fake_model, session_id="alpha")
            b = Harness(root / "ws", root / "state", get_provider("ollama"), lambda *_: False, fake_model, session_id="beta")
            a.ask("sadece alpha")
            b.ask("sadece beta")
            self.assertNotEqual(a.history_file, b.history_file)
            self.assertFalse(any("sadece alpha" in str(m) for m in b.messages))
            with self.assertRaises(ValueError):
                Harness(root / "ws", root / "state", get_provider("ollama"), lambda *_: False, session_id="../escape")

if __name__ == "__main__":
    unittest.main()
