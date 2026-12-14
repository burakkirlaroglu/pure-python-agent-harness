"""Scoped, auditable application-level permission decisions.

Command execution delegates to an isolated Docker executor; rules are a separate gate.
"""
from __future__ import annotations

from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Callable
import json
import os
import hashlib
import shlex

from .storage import audit

FILE_TOOLS = {"read_file", "list_files", "write_file", "search_files", "edit_file"}
READ_TOOLS = {"read_file", "list_files", "search_files", "get_workspace_info", "calculator"}


@dataclass(frozen=True)
class Rule:
    tool: str
    effect: str  # allow / ask / deny
    resource: str = "*"  # fnmatch; use narrow rules for sensitive operations

    def __post_init__(self):
        if self.effect not in {"allow", "ask", "deny"}:
            raise ValueError("effect must be allow, ask, or deny")


@dataclass(frozen=True)
class Grant:
    tool: str
    resource: str
    kind: str  # action, external
    scope: str  # session, project


@dataclass(frozen=True)
class Decision:
    allowed: bool
    reason: str
    approved_external_path: Path | None = None


# Callable returns one of: once/session/project/deny. bool compatibility supported.
Approval = Callable[[str, str, str, str], str | bool]


class PermissionEngine:
    def __init__(self, workspace: Path, state_dir: Path, session_id: str,
                 approval: Approval, rules: list[Rule] | None = None,
                 mode: str = "default", manual_rules=None):
        if mode not in {"default", "plan", "dontAsk", "acceptEdits"}:
            raise ValueError("Unknown permission mode")
        self.workspace = workspace.resolve()
        self.state_dir = state_dir.resolve()
        self.session_id = session_id
        self.approval = approval
        self.rules = rules if rules is not None else []
        self.manual_rules = manual_rules
        self.mode = mode
        self.audit_file = self.state_dir / "permissions.jsonl"
        self.grants_file = self.state_dir / "permissions.json"
        self.session_grants: list[Grant] = []
        self.project_grants = self._load_grants()

    def _load_grants(self) -> list[Grant]:
        if not self.grants_file.exists():
            return []
        items = json.loads(self.grants_file.read_text(encoding="utf-8"))
        # Project path must match: permissions from another workspace never transfer.
        if items.get("workspace") != str(self.workspace):
            return []
        return [Grant(**g) for g in items.get("grants", [])
                if set(g) == {"tool", "resource", "kind", "scope"} and g.get("scope") == "project"]

    def _save_grants(self) -> None:
        self.grants_file.parent.mkdir(parents=True, exist_ok=True)
        data = {"workspace": str(self.workspace), "grants": [g.__dict__ for g in self.project_grants]}
        temp = self.grants_file.with_suffix(".tmp")
        temp.write_text(json.dumps(data, indent=2, ensure_ascii=True), encoding="utf-8")
        os.replace(temp, self.grants_file)

    def _event(self, event: str, tool: str, kind: str, resource: str, **extra: object) -> None:
        # No file contents, prompts, command args or tokens in the audit log.
        # Paths and command names MAY themselves be sensitive, so protect state_dir.
        if tool == "run_command":
            digest = hashlib.sha256(resource.encode("utf-8", errors="backslashreplace")).hexdigest()[:16]
            # Do not persist command arguments: they could contain credentials.
            resource = "sha256:" + digest
        audit(self.audit_file, event, session=self.session_id, tool=tool,
              kind=kind, resource=resource, **extra)

    def _matching_rule(self, tool: str, resource: str) -> Rule | None:
        matching = [r for r in (self.rules + (self.manual_rules.list() if self.manual_rules else []))
                    if fnmatchcase(tool, r.tool) and (
                        (resource == r.resource if tool == "run_command" and r.effect == "allow" else
                         fnmatchcase(resource, r.resource)))]
        for effect in ("deny", "ask", "allow"):
            for r in matching:
                if r.effect == effect:
                    return r
        return None

    def _has_grant(self, tool: str, resource: str, kind: str) -> bool:
        return any(g.tool == tool and g.resource == resource and g.kind == kind
                   for g in self.session_grants + self.project_grants)

    def _gate(self, tool: str, kind: str, resource: str, *, default: str) -> bool:
        self._event("permission_checked", tool, kind, resource)
        rule = self._matching_rule(tool, resource)
        if rule and rule.effect == "deny":
            self._event("permission_denied", tool, kind, resource, reason="explicit_deny")
            return False
        if self._has_grant(tool, resource, kind) and not (rule and rule.effect == "ask"):
            self._event("permission_allowed", tool, kind, resource, reason="stored_grant")
            return True
        effect = rule.effect if rule else default
        # External file access is never allowed by a generic wildcard rule.
        if kind == "external" and effect == "allow" and rule and rule.resource == "*":
            effect = "ask"
        if effect == "allow":
            self._event("permission_allowed", tool, kind, resource, reason="rule_or_default")
            return True
        if effect == "deny" or self.mode == "dontAsk":
            self._event("permission_denied", tool, kind, resource, reason="mode_or_default")
            return False
        if self.mode == "plan" and tool not in READ_TOOLS:
            self._event("permission_denied", tool, kind, resource, reason="plan_mode")
            return False
        if self.mode == "acceptEdits" and kind == "action" and tool in {"write_file", "edit_file"}:
            self._event("permission_allowed", tool, kind, resource, reason="accept_edits_mode")
            return True
        self._event("permission_asked", tool, kind, resource)
        answer = self.approval(tool, kind, resource, self.mode)
        if answer is True:
            answer = "once"
        elif answer is False:
            answer = "deny"
        if answer not in {"once", "session", "project", "deny"}:
            answer = "deny"
        if answer == "deny":
            self._event("permission_denied", tool, kind, resource, reason="user_rejected")
            return False
        if answer in {"session", "project"}:
            grant = Grant(tool, resource, kind, answer)
            if answer == "session":
                if grant not in self.session_grants:
                    self.session_grants.append(grant)
            else:
                if grant not in self.project_grants:
                    self.project_grants.append(grant)
                    self._save_grants()
        self._event("permission_allowed", tool, kind, resource, reason="user_approved", scope=answer)
        return True

    def authorize(self, tool: str, args: dict) -> Decision:
        # Fail closed on unknown or malformed tool input.
        if tool not in FILE_TOOLS | {"run_command", "calculator", "get_workspace_info"} or not isinstance(args, dict):
            return Decision(False, "unknown_or_invalid_tool")
        if self.mode == "plan" and tool not in READ_TOOLS:
            self._event("permission_denied", tool, "action", tool, reason="plan_mode")
            return Decision(False, "plan_mode")
        external: Path | None = None
        resource = tool
        if tool in FILE_TOOLS:
            supplied_path = args.get("path", "." if tool in {"list_files", "search_files"} else None)
            if not isinstance(supplied_path, str) or not supplied_path:
                return Decision(False, "invalid_path")
            target = (self.workspace / supplied_path).resolve()
            resource = str(target)
            # Never permit an agent to overwrite its own permission database or audit logs.
            if target.is_relative_to(self.state_dir) or target == self.state_dir:
                self._event("permission_denied", tool, "action", resource,
                            reason="protected_state_directory")
                return Decision(False, "protected_state_directory")
            # Refuse to grant direct read/write to the manually configured agent policy.
            if self.manual_rules is not None and target == self.manual_rules.path:
                self._event("permission_denied", tool, "action", resource,
                            reason="protected_state_directory")
                return Decision(False, "protected_state_directory")
            if not target.is_relative_to(self.workspace):
                if not self._gate(tool, "external", resource, default="ask"):
                    return Decision(False, "external_not_approved")
                external = target
        if tool == "run_command":
            # Grant only exact command, not a wildcard affecting other commands.
            resource = args.get("command", "")
            if not isinstance(resource, str) or not resource:
                return Decision(False, "invalid_command")
        default = "allow" if tool in READ_TOOLS else "ask"
        if not self._gate(tool, "action", resource, default=default):
            return Decision(False, "action_not_approved")
        return Decision(True, "allowed", external)

    def revoke_project_grants(self) -> None:
        count = len(self.project_grants)
        self.project_grants.clear()
        self._save_grants()
        self._event("permissions_revoked", "*", "project", "*", count=count)
