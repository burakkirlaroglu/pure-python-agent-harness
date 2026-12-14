"""Human-managed permission rules, independent of CLI presentation."""
from __future__ import annotations

import json
import os
from pathlib import Path
from .permission_engine import Rule
from .storage import audit

ALLOWED_TOOLS = {'run_command', 'read_file', 'write_file', 'list_files', 'calculator'}


class ManualRules:
    def __init__(self, state_dir: Path, workspace: Path, session_id: str):
        self.state_dir = state_dir.resolve()
        self.workspace = workspace.resolve()
        self.session_id = session_id
        self.path = self.state_dir / 'manual_rules.json'
        self.log = self.state_dir / 'permissions.jsonl'

    def list(self) -> list[Rule]:
        if not self.path.exists():
            return []
        data = json.loads(self.path.read_text(encoding='utf-8'))
        if data.get('workspace') != str(self.workspace):
            return []
        return [Rule(**r) for r in data.get('rules', [])]

    def _save(self, rules: list[Rule]):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        data = {'workspace': str(self.workspace), 'rules': [r.__dict__ for r in rules]}
        temp = self.path.with_suffix('.tmp')
        temp.write_text(json.dumps(data, ensure_ascii=True, indent=2), encoding='utf-8')
        os.replace(temp, self.path)

    def add(self, tool: str, effect: str, resource: str) -> Rule:
        if tool not in ALLOWED_TOOLS or effect not in {'allow','ask','deny'}:
            raise ValueError('Geçersiz tool/effect')
        if not resource or len(resource) > 2000:
            raise ValueError('Geçersiz resource')
        # An automatically allowed shell command must be EXACT; wildcard allows would
        # turn the entire shell into a persistent unrestricted capability.
        if tool == 'run_command' and effect == 'allow' and any(x in resource for x in '*?[]'):
            raise ValueError('run_command allow yalnızca tam komut eşleşmesi kabul eder')
        new = Rule(tool, effect, resource)
        existing = self.list()
        if new not in existing:
            existing.append(new)
            self._save(existing)
            audit(self.log, 'manual_rule_added', session=self.session_id,
                  tool=tool, effect=effect, resource='[redacted]' if tool=='run_command' else resource)
        return new

    def remove(self, index: int) -> Rule:
        rules = self.list()
        if not (1 <= index <= len(rules)):
            raise ValueError('Kural numarası bulunamadı')
        removed = rules.pop(index - 1)
        self._save(rules)
        audit(self.log, 'manual_rule_removed', session=self.session_id,
              tool=removed.tool, effect=removed.effect,
              resource='[redacted]' if removed.tool=='run_command' else removed.resource)
        return removed
