"""Optional colorful CLI for the V5 harness. Never modifies harness/* files."""
from __future__ import annotations
import argparse
import json
import os
import sys
from pathlib import Path
from harness.config import get_provider
from harness.runner import Harness
from harness.skills import SkillError
from harness.model import ModelError
from harness.permission_engine import Rule
from harness.permission_cli import handle as handle_permission_command
from .theme import Theme
from .usage_view import usage_lines
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parents[1]


def read_rules(path: Path | None) -> list[Rule]:
    if path is None:
        return []
    raw = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(raw, list):
        raise ValueError('Rule file must be a JSON array')
    return [Rule(tool=r['tool'], effect=r['effect'], resource=r.get('resource','*')) for r in raw]


def start(args, output=None, input_fn=input):
    """UI controller; all agent behavior remains delegated to harness.Harness."""
    view = output or Theme(color=False if args.no_color else None)
    def ask_input(message):
        try:
            return input_fn(message).strip()
        except (KeyboardInterrupt, EOFError):
            return ''
    def approval(tool, arguments):
        print(view.panel('TOOL APPROVAL', [f'Tool: {tool}',f'Arguments: {str(arguments)[:500]}','Approve this call? [y/N]'], 'yellow'))
        return ask_input(view.yellow('approve › ')).lower() in ('y','yes','e','evet')
    def approval_external(tool, target):
        print(view.panel('EXTERNAL WORKSPACE ACCESS', [f'Tool: {tool}',f'Target: {target}', 'One call only · [y/N]'], 'yellow'))
        return ask_input(view.yellow('approve › ')).lower() in ('y','yes','e','evet')
    def permission_prompt(tool, kind, resource, mode):
        print(view.approval(tool,kind,resource))
        return {'1':'once','2':'session','3':'project'}.get(ask_input(view.yellow('permission [0] › ')),'deny')

    provider = get_provider(args.provider,args.model)
    workspace = args.workspace / '.agent_workspaces' / args.session if args.isolate_workspace else args.workspace
    runner = Harness(workspace,args.state_dir,provider,approval,
                     approve_external=approval_external,session_id=args.session,
                     permission_approval=permission_prompt,
                     permission_mode=args.permission_mode,
                     permission_rules=read_rules(args.permission_rules))
    print(view.header(provider.name,provider.model,runner.session_id,str(runner.workspace),args.permission_mode))
    while True:
        try:
            prompt = input_fn('\n'+view.prompt()).strip()
        except (EOFError, KeyboardInterrupt):
            print('\n'+view.notice('Goodbye.'))
            return 0
        if not prompt: continue
        if prompt == '/exit': return 0
        if prompt == '/skills':
            lines=[f'/{s.name}  {s.description}' for s in runner.skills.discover()]
            lines += [f'INVALID: {err}' for err in runner.skills.errors]
            print(view.panel('SKILLS', lines or ['No valid skills found']))
            continue
        if prompt == '/files':
            # A deterministic read-only CLI operation; no model or Docker needed.
            from harness.tools import list_files
            decision = runner.permission_engine.authorize('list_files', {'path': '.'})
            if decision.allowed:
                print(list_files(runner.workspace))
            else:
                print('File listing denied by permission policy.')
            continue
        if prompt == '/skill auto':
            runner.enable_auto_skills()
            print('Automatic skill selection enabled.')
            continue
        if prompt == '/skill status':
            print(f'Skill mode: {runner.skill_mode}; manual skill: {runner.active_skill or "none"}')
            continue
        if prompt == '/skill off':
            runner.select_skill(None)
            print(view.notice('Skill disabled.'))
            continue
        if prompt.startswith('/skill ') or (prompt.startswith('/') and prompt[1:] in {s.name for s in runner.skills.discover()}):
            name = prompt.split(' ',1)[1].strip() if prompt.startswith('/skill ') else prompt[1:]
            try:
                runner.select_skill(name)
                print(view.notice('Active skill: '+name))
            except SkillError as exc:
                print(view.error(str(exc)))
            continue
        if prompt in ('/help','/?'):
            print(view.panel('COMMANDS',[
                '/team                 Shared session statuses',
                '/task <label>         Publish task label',
                '/history              Current conversation history',
                '/usage                This session token/cost statistics',
                '/usage all            All sessions statistics',
                '/usage month          Current UTC month statistics',
                '/permissions          Permission summary',
                '/permission list|add|remove|reload   Manage manual rules',
                '/mode <name>          default / plan / dontAsk / acceptEdits',
                '/model <provider> [model]    openai / ollama',
                '/revoke-project       Revoke project grants',
                '/reset                Clear this session history',
                '/skills               List available skills',
                '/skill auto|status|off Auto/manual skill selection',
                '/files                List workspace files (no Docker)',
                '/debugging            Activate skill (/tdd, /code-review)',
                '/skill off            Deactivate selected skill',
                '/exit                 Quit',
            ]))
            continue
        if prompt in ('/usage', '/usage all', '/usage month'):
            store = runner.usage_store
            month = datetime.now(timezone.utc).strftime('%Y-%m')
            if prompt == '/usage all':
                report = store.summary()
                scope = 'all sessions'
            elif prompt == '/usage month':
                report = store.summary(month=month)
                scope = f'all sessions / {month} UTC'
            else:
                report = store.summary(session=runner.session_id)
                scope = f'session: {runner.session_id}'
            print(view.panel('TOKEN & COST USAGE', usage_lines(
                report, scope, runner.provider.name, store.local_monthly_budget(),
                store.summary(month=month))))
            continue
        if prompt == '/team':
            print(view.team(runner.board.list(),runner.session_id)); continue
        if prompt.startswith('/task '):
            runner.set_task(prompt[6:].strip()); print(view.notice('Task label shared.')); continue
        if prompt.startswith('/permission '):
            print(view.notice(handle_permission_command(prompt, runner.permission_engine))); continue
        if prompt == '/permissions':
            e=runner.permission_engine
            print(view.panel('PERMISSIONS',[f'Mode: {e.mode}',f'Session grants: {len(e.session_grants)}',
                  f'Project grants: {len(e.project_grants)}',f'Audit: {e.audit_file}'])); continue
        if prompt == '/revoke-project':
            runner.permission_engine.revoke_project_grants(); print(view.notice('Project grants revoked.')); continue
        if prompt.startswith('/mode'):
            parts=prompt.split()
            if len(parts)!=2 or parts[1] not in {'default','plan','dontAsk','acceptEdits'}:
                print(view.error('Usage: /mode default|plan|dontAsk|acceptEdits')); continue
            runner.permission_engine.mode=parts[1]
            print(view.notice('Permission mode: '+parts[1])); continue
        if prompt == '/reset':
            runner.reset(); print(view.notice('This session history was reset.')); continue
        if prompt == '/history':
            print(view.panel('HISTORY',[f'Messages: {len(runner.messages)}',f'File: {runner.history_file}'])); continue
        if prompt.startswith('/model'):
            parts=prompt.split()
            if len(parts) not in (2,3):
                print(view.error('Usage: /model openai [model] | /model ollama [model]')); continue
            try:
                runner.provider=get_provider(parts[1], parts[2] if len(parts)==3 else None)
            except ValueError as exc:
                print(view.error(str(exc))); continue
            print(view.notice(f'Model: {runner.provider.name}/{runner.provider.model}')); continue
        try:
            print(view.dim('Running…'))
            print(view.answer(runner.ask(prompt)))
        except (ModelError,OSError,ValueError) as exc:
            print(view.error(str(exc)), file=sys.stderr)


def main(argv=None):
    parser=argparse.ArgumentParser(description='Optional colorful terminal for Pure Agent Harness')
    parser.add_argument('--provider',choices=['openai','ollama'],default=os.getenv('AGENT_PROVIDER','openai'))
    parser.add_argument('--model')
    parser.add_argument('--session',default='default')
    parser.add_argument('--workspace',type=Path,default=Path.cwd())
    parser.add_argument('--isolate-workspace',action='store_true')
    parser.add_argument('--state-dir',type=Path,default=ROOT/'.agent_state')
    parser.add_argument('--permission-mode',choices=['default','acceptEdits','plan','dontAsk'],default='default')
    parser.add_argument('--permission-rules',type=Path)
    parser.add_argument('--no-color',action='store_true',help='Disable ANSI styling')
    args=parser.parse_args(argv)
    return start(args)
