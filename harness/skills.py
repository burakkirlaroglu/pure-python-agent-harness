"""Minimal, safe-by-default skill catalog and lazy Markdown loader.

Only a deliberately restricted frontmatter subset is supported; this is not a full YAML parser.
Skill text is UNTRUSTED content and never receives tool or permission privileges.
"""
from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path
import re

NAME = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
MAX_SKILL_BYTES = 32_000
MAX_SKILLS = 100

class SkillError(ValueError):
    pass

@dataclass(frozen=True)
class SkillInfo:
    name: str
    description: str
    path: Path
    disable_model_invocation: bool = False

class SkillRegistry:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.errors: list[str] = []

    def _parse(self, path: Path) -> tuple[SkillInfo, str]:
        # Resolve before opening; do not follow links outside the configured skill root.
        resolved = path.resolve()
        if not resolved.is_relative_to(self.root) or not resolved.is_file():
            raise SkillError('Skill path outside root or not a file')
        if resolved.stat().st_size > MAX_SKILL_BYTES:
            raise SkillError('Skill too large')
        raw = resolved.read_text(encoding='utf-8')
        lines = raw.splitlines()
        if len(lines) < 4 or lines[0] != '---':
            raise SkillError('Missing YAML frontmatter')
        try:
            end = lines.index('---', 1)
        except ValueError as exc:
            raise SkillError('Unclosed YAML frontmatter') from exc
        metadata: dict[str, str] = {}
        for line in lines[1:end]:
            if not line.strip() or line.lstrip().startswith('#'):
                continue
            if line.startswith((' ', '\t')) or ':' not in line:
                raise SkillError('Only scalar one-line YAML fields supported')
            key, val = line.split(':', 1)
            key, val = key.strip(), val.strip()
            if key in metadata or not re.fullmatch(r'[a-z][a-z0-9-]*', key):
                raise SkillError('Invalid or duplicate metadata key')
            if val.startswith(('[', '{', '|', '>', '&', '*', '!')):
                raise SkillError('Complex YAML values are unsupported')
            if len(val) > 1 and val[0] == val[-1] and val[0] in ('"', "'"):
                val = val[1:-1]
            metadata[key] = val
        name = metadata.get('name', '')
        desc = metadata.get('description', '')
        if not NAME.fullmatch(name) or len(name) > 64 or len(desc) < 3 or len(desc) > 512:
            raise SkillError('Invalid name or description')
        if resolved.parent.name != name:
            raise SkillError('Skill directory must match name')
        flag = metadata.get('disable-model-invocation', 'false').lower()
        if flag not in ('true', 'false'):
            raise SkillError('disable-model-invocation must be true or false')
        body = '\n'.join(lines[end+1:]).strip()
        if not body:
            raise SkillError('Skill has no instructions')
        return SkillInfo(name, desc, resolved, flag == 'true'), body

    def discover(self) -> list[SkillInfo]:
        self.errors = []
        if not self.root.exists():
            return []
        items = []
        seen = set()
        # Only immediate child folders, no recursive scanning of untrusted trees.
        for directory in sorted(self.root.iterdir(), key=lambda p: p.name)[:MAX_SKILLS+1]:
            path = directory / 'SKILL.md'
            if not path.exists():
                continue
            try:
                info, _ = self._parse(path)
                if info.name in seen:
                    raise SkillError('Duplicate skill name')
                seen.add(info.name)
                items.append(info)
            except (OSError, UnicodeError, SkillError) as exc:
                self.errors.append(f'{directory.name}: {exc}')
        if len(list(self.root.iterdir())) > MAX_SKILLS:
            self.errors.append('Skill directory count exceeds catalog limit')
        return items

    def load(self, name: str) -> str:
        if not NAME.fullmatch(name):
            raise SkillError('Invalid skill name')
        path = self.root / name / 'SKILL.md'
        try:
            info, body = self._parse(path)
        except (OSError, UnicodeError) as exc:
            raise SkillError(f'Cannot read skill: {exc}') from exc
        if info.name != name:
            raise SkillError('Skill name mismatch')
        return body
