"""Explicit tool permissions; deny by default for unknown tools."""
from dataclasses import dataclass, field
from typing import Callable
from pathlib import Path


@dataclass
class PermissionPolicy:
    approve: Callable[[str, dict], bool]
    auto_allow: set[str] = field(default_factory=set)
    denied: set[str] = field(default_factory=set)

    def decide(self, name: str, arguments: dict) -> str:
        if name in self.denied:
            return "deny"
        if name in self.auto_allow:
            return "allow"
        return "allow" if self.approve(name, arguments) else "deny"


@dataclass
class WorkspaceScope:
    """Per-call authorization; only exact external targets are granted."""
    workspace: Path
    approve_external: Callable[[str, Path], bool]

    def authorize(self, tool_name: str, arguments: dict) -> tuple[bool, Path | None]:
        if tool_name not in {"read_file", "write_file", "list_files"}:
            return True, None
        path = arguments.get("path", "." if tool_name == "list_files" else None)
        if not isinstance(path, str) or not path:
            return False, None
        root = self.workspace.resolve()
        target = (root / path).resolve()
        if target.is_relative_to(root):
            return True, None
        if self.approve_external(tool_name, target):
            return True, target
        return False, None
