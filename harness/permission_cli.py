"""Shared human-facing permission command parser, not part of agent execution."""
from __future__ import annotations
import shlex

HELP = '/permission list\n/permission add run_command allow "pytest -q"\n/permission add run_command ask "git push *"\n/permission add run_command deny "rm -rf *"\n/permission remove 1\n/permission reload\n'

def handle(command, engine):
    try:
        parts = shlex.split(command)
        if len(parts) < 2:
            return HELP
        action = parts[1]
        store = engine.manual_rules
        if action == 'list' and len(parts) == 2:
            rules = store.list()
            return '\n'.join(f'{i}. {r.tool} | {r.effect} | {r.resource}' for i,r in enumerate(rules,1)) or '(Henüz manuel kural yok)'
        if action == 'add' and len(parts) == 5:
            r = store.add(parts[2], parts[3], parts[4])
            return f'Added: {r.tool} / {r.effect} / {r.resource}'
        if action == 'remove' and len(parts) == 3:
            r = store.remove(int(parts[2])); return f'Removed: {r.tool} / {r.effect}'
        if action == 'reload' and len(parts) == 2:
            return f'Reloaded: {len(store.list())} rule(s)'
        return HELP
    except (ValueError, OSError, KeyError) as exc:
        return 'Permission error: ' + str(exc)
