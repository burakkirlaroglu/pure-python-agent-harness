"""ANSI-only terminal rendering; no dependency on the agent core."""
from __future__ import annotations
import os
import re
import shutil
import sys
import textwrap
from harness.text_safety import safe_text

ANSI = re.compile(r"\x1b\[[0-9;]*m")

class Theme:
    def __init__(self, color: bool | None = None, width: int | None = None):
        self.color = (sys.stdout.isatty() and 'NO_COLOR' not in os.environ and os.getenv('TERM') != 'dumb') if color is None else color
        self.width = max(44, min(width or shutil.get_terminal_size((90, 24)).columns, 110))

    def styled(self, value: object, *codes: str) -> str:
        text = safe_text(str(value))
        return f"\033[{';'.join(codes)}m{text}\033[0m" if self.color and codes else text

    def teal(self, s): return self.styled(s, '36')
    def blue(self, s): return self.styled(s, '94')
    def green(self, s): return self.styled(s, '32')
    def yellow(self, s): return self.styled(s, '33')
    def red(self, s): return self.styled(s, '31')
    def dim(self, s): return self.styled(s, '2')
    def strong(self, s): return self.styled(s, '1')

    @staticmethod
    def _clip(text: str, width: int) -> str:
        if len(text) <= width:
            return text
        return text[:max(0, width-1)] + '…'

    def panel(self, title: str, lines: list[str], tone: str = 'blue') -> str:
        usable = self.width - 4
        output = ['┌' + '─'*(self.width-2) + '┐']
        heading = self._clip(title, usable)
        output.append('│ ' + self.strong(heading) + ' '*(usable-len(heading)) + ' │')
        output.append('├' + '─'*(self.width-2) + '┤')
        for line in lines:
            # Wrap raw text before styling; avoid untrusted ANSI escape injection.
            clean = ANSI.sub('', safe_text(line)).replace('\x1b','')
            for part in textwrap.wrap(clean, width=usable, break_long_words=True, break_on_hyphens=False, replace_whitespace=False, drop_whitespace=False) or ['']:
                output.append('│ ' + part + ' '*(usable-len(part)) + ' │')
        output.append('└' + '─'*(self.width-2) + '┘')
        border = {'blue':self.blue,'yellow':self.yellow,'red':self.red,'green':self.green}.get(tone,self.blue)
        return '\n'.join(border(x[0])+x[1:-1]+border(x[-1]) if x.startswith(('┌','├','└','│')) else x for x in output)

    def header(self, provider: str, model: str, session: str, workspace: str, mode: str) -> str:
        return self.panel('PURE AGENT  /  TERMINAL', [
            f'Model     {provider} / {model}',
            f'Session   {session}     Permission mode   {mode}',
            f'Workspace {workspace}',
            'Type /help for commands · /exit to quit',
        ])

    def answer(self, answer: str) -> str:
        return self.panel('AGENT', (answer or '(empty response)').splitlines(), 'green')

    def notice(self, message: str) -> str:
        return self.teal('• ') + message

    def error(self, message: str) -> str:
        return self.red('✖ ' + str(message))

    def prompt(self) -> str:
        return self.strong(self.teal('you')) + self.dim(' › ')

    def approval(self, tool: str, kind: str, target: str) -> str:
        return self.panel('PERMISSION REQUEST', [f'Tool     {tool}',f'Kind     {kind}',f'Target   {target}',
            '1  Once  |  2  Session  |  3  Project  |  0  Deny',
            'Default: deny'], 'yellow')

    def team(self, rows: list[dict], active: str) -> str:
        if not rows:
            return self.panel('TEAM STATUS', ['No sessions registered'])
        lines=[]
        for item in rows:
            name=str(item.get('session_id','?'))
            status=str(item.get('status','?'))
            task=str(item.get('task') or 'No task')
            marker='●' if name==active else '○'
            lines.append(f'{marker} {name}   [{status}]   {task}')
        return self.panel('TEAM STATUS', lines)
