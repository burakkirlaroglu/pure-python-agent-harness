"""CLI: python main.py; stdlib-only."""
import argparse
import os
import sys
from pathlib import Path
from harness.config import get_provider
from harness.runner import Harness
from harness.skills import SkillError
from harness.model import ModelError
from harness.permission_engine import Rule
from harness.permission_cli import handle as handle_permission_command
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parent


def approval(name: str, arguments: dict) -> bool:
    print(f"\n[ARAÇ İZNİ] {name}: {str(arguments)[:600]}")
    try:
        return input("Çalıştırılsın mı? [e/H]: ").strip().lower() in ("e", "evet", "y", "yes")
    except EOFError:
        return False


def approval_external(name: str, target: Path) -> bool:
    print("\n[ÇALIŞMA ALANI DIŞI ERİŞİM İZNİ]")
    print(f"İşlem: {name}\nHedef: {target}")
    print("İzin yalnızca bu çağrı için geçerlidir.")
    try:
        return input("Bu konuma erişilsin mi? [e/H]: ").strip().lower() in ("e", "evet", "y", "yes")
    except EOFError:
        return False


def permission_prompt(tool: str, kind: str, resource: str, mode: str) -> str:
    print("\n[PERMISSION REQUEST]")
    print(f"Tool: {tool} | Type: {kind} | Target: {resource}")
    print("[1] Once  [2] This session  [3] This project  [0] Deny")
    try:
        value = input("Decision [0]: ").strip()
    except (EOFError, KeyboardInterrupt):
        return "deny"
    return {"1": "once", "2": "session", "3": "project"}.get(value, "deny")


def read_rules(path: Path | None) -> list[Rule]:
    if path is None:
        return []
    import json
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise ValueError("Rule file must be a JSON array")
    return [Rule(tool=r["tool"], effect=r["effect"], resource=r.get("resource", "*")) for r in raw]

def main() -> int:
    parser = argparse.ArgumentParser(description="Pure Python Agent Harness")
    parser.add_argument("--provider", choices=["openai", "ollama"], default=os.getenv("AGENT_PROVIDER", "openai"))
    parser.add_argument("--model", default=None)
    parser.add_argument("--session", default="default", help="Kalıcı konuşma oturumu")
    parser.add_argument("--workspace", type=Path, default=Path.cwd())
    parser.add_argument("--isolate-workspace", action="store_true", help="Use a separate workspace directory for each session")
    parser.add_argument("--state-dir", type=Path, default=ROOT / ".agent_state")
    parser.add_argument("--permission-mode", choices=["default", "acceptEdits", "plan", "dontAsk"], default="default")
    parser.add_argument("--permission-rules", type=Path, default=None, help="Explicitly selected JSON rule file")
    args = parser.parse_args()
    provider = get_provider(args.provider, args.model)
    workspace = args.workspace / ".agent_workspaces" / args.session if args.isolate_workspace else args.workspace
    runner = Harness(workspace, args.state_dir, provider, approval,
                     approve_external=approval_external, session_id=args.session,
                     permission_approval=permission_prompt,
                     permission_mode=args.permission_mode,
                     permission_rules=read_rules(args.permission_rules))
    print(f"Agent hazır. provider={provider.name}, model={provider.model}, session={runner.session_id}")
    print(f"İzinli çalışma alanı: {runner.workspace}")
    print("İzin modu:", args.permission_mode)
    print("Komutlar: /files, /skills, /skill auto|off|status, /model, /mode, /permissions, /permission list|add|remove|reload, /revoke-project, /reset, /history, /task <etiket>, /team, /usage, /usage all, /usage month, /exit")
    while True:
        try:
            prompt = input("\nSen > ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nGörüşürüz.")
            return 0
        if not prompt:
            continue
        if prompt == "/exit":
            return 0
        if prompt == "/skills":
            for skill in runner.skills.discover():
                print(f"/{skill.name}: {skill.description}")
            for error in runner.skills.errors:
                print(f"Invalid skill: {error}")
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
        if prompt == "/skill off":
            runner.select_skill(None)
            print("Skill disabled")
            continue
        if prompt.startswith("/skill ") or (prompt.startswith("/") and prompt[1:] in {s.name for s in runner.skills.discover()}):
            name = prompt.split(' ', 1)[1].strip() if prompt.startswith('/skill ') else prompt[1:]
            try:
                runner.select_skill(name)
                print(f"Active skill: {name}")
            except SkillError as exc:
                print(f"Skill error: {exc}")
            continue
        if prompt in ("/usage", "/usage all", "/usage month"):
            store = runner.usage_store
            month = datetime.now(timezone.utc).strftime("%Y-%m")
            if prompt == "/usage all":
                report = store.summary()
                scope = "all sessions"
            elif prompt == "/usage month":
                report = store.summary(month=month)
                scope = f"all sessions / {month} UTC"
            else:
                report = store.summary(session=runner.session_id)
                scope = f"session: {runner.session_id}"
            print(f"Usage scope: {scope}")
            for key in ("calls", "input_tokens", "output_tokens", "cached_tokens", "total_tokens"):
                print(f"  {key}: {report[key]:,}")
            print(f"  Estimated USD (known-price calls only): ${float(report['estimated_cost_usd']):.6f}")
            print(f"  Unpriced calls: {report['unpriced_calls']}")
            if prompt == "/usage all":
                for sid, info in sorted(report['sessions'].items()):
                    print(f"  session {sid}: {info['tokens']:,} tokens, {info['calls']} calls")
            budget = store.local_monthly_budget()
            print("Provider credit balance / limits: unknown (check provider dashboard)")
            print("Local monthly budget:", f"${budget:.2f}" if budget is not None else "not configured")
            if budget is not None:
                monthly = store.summary(month=month)
                if monthly['unpriced_calls']:
                    print("Local budget remaining: unknown (unpriced calls)")
                else:
                    from decimal import Decimal
                    remaining = budget - Decimal(monthly['estimated_cost_usd'])
                    print(f"Local budget remaining (estimate): ${max(remaining, Decimal(0)):.6f}")
            continue
        if prompt == "/team":
            print(f"Aktif session: {runner.session_id}")
            for item in runner.board.list():
                print(f"- {item['session_id']}: {item['status']} | {item['task'] or '(görev yok)'} | {item['updated_at']}")
            continue
        if prompt.startswith("/task "):
            runner.set_task(prompt[6:].strip())
            print("Paylaşılan görev etiketi güncellendi. Diğer session'lar yalnızca bu etiketi ve durumunu görür.")
            continue
        if prompt.startswith("/permission "):
            print(handle_permission_command(prompt, runner.permission_engine))
            continue
        if prompt == "/permissions":
            engine = runner.permission_engine
            print("Mode:", engine.mode)
            print("Session grants:", len(engine.session_grants))
            print("Project grants:", len(engine.project_grants))
            print("Permission log:", engine.audit_file)
            continue
        if prompt == "/revoke-project":
            runner.permission_engine.revoke_project_grants()
            print("Project permissions revoked.")
            continue
        if prompt.startswith("/mode"):
            parts = prompt.split()
            if len(parts) != 2 or parts[1] not in {"default", "plan", "dontAsk", "acceptEdits"}:
                print("Usage: /mode default|plan|dontAsk|acceptEdits")
                continue
            runner.permission_engine.mode = parts[1]
            print("Mode:", parts[1])
            continue
        if prompt == "/reset":
            runner.reset()
            print("Konuşma geçmişi sıfırlandı (audit log kalır).")
            continue
        if prompt == "/history":
            print(f"{len(runner.messages)} mesaj; kayıt: {runner.history_file}")
            continue
        if prompt.startswith("/model"):
            parts = prompt.split()
            if len(parts) not in (2, 3):
                print("Kullanım: /model openai [model] veya /model ollama [model]")
                continue
            try:
                runner.provider = get_provider(parts[1], parts[2] if len(parts) == 3 else None)
            except ValueError as exc:
                print(exc)
                continue
            print(f"Model: {runner.provider.name}/{runner.provider.model}")
            continue
        try:
            print("\nAgent >", runner.ask(prompt))
        except (ModelError, OSError, ValueError) as exc:
            print("Hata:", exc, file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
