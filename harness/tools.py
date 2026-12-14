"""Built-in tools with workspace path guards and sandboxed commands."""
import ast
import json
import operator
import os
import tempfile
from pathlib import Path
import shlex
import subprocess
from .text_safety import safe_text


class ToolError(Exception):
    pass


def inside(workspace: Path, user_path: str, approved_external_path: Path | None = None) -> Path:
    """Resolve symlinks; deny paths outside the workspace."""
    base = workspace.resolve()
    candidate = (base / user_path).resolve()
    if not candidate.is_relative_to(base) and (approved_external_path is None or candidate != approved_external_path.resolve()):
        raise ToolError("Çalışma alanı dışındaki dosyalara erişim engellendi.")
    return candidate


def read_file(workspace: Path, path: str, *, approved_external_path: Path | None = None) -> str:
    target = inside(workspace, path, approved_external_path)
    if not target.is_file():
        raise ToolError("Dosya bulunamadı.")
    if target.stat().st_size > 100_000:
        raise ToolError("Dosya çok büyük (100 KB sınırı).")
    return target.read_text(encoding="utf-8")


def write_file(workspace: Path, path: str, content: str, *, approved_external_path: Path | None = None) -> str:
    if len(content.encode("utf-8")) > 100_000:
        raise ToolError("İçerik çok büyük (100 KB sınırı).")
    target = inside(workspace, path, approved_external_path)
    if target == workspace.resolve():
        raise ToolError("Dosya adı gerekli.")
    if target.exists() and not target.is_file():
        raise ToolError("Hedef bir dosya değil.")
    target.parent.mkdir(parents=True, exist_ok=True)
    # Resolve again after mkdir to guard against new symlinks.
    target = inside(workspace, path, approved_external_path)
    target.write_text(content, encoding="utf-8")
    return f"Yazıldı: {target}"


def list_files(workspace: Path, path: str = ".", *, approved_external_path: Path | None = None) -> str:
    target = inside(workspace, path, approved_external_path)
    if not target.is_dir():
        raise ToolError("Klasör bulunamadı.")
    entries = sorted(target.iterdir(), key=lambda p: p.name.lower())[:100]
    return "\n".join(f"{'[DIR]' if item.is_dir() else '[FILE]'} {safe_text(item.name)}" for item in entries) or "(boş)"



def get_workspace_info(workspace: Path) -> str:
    """Return the real host workspace without running a Docker command."""
    root = workspace.resolve()
    return json.dumps({"workspace": safe_text(str(root)), "exists": root.is_dir(),
                       "docker_workdir": "/workspace", "note": "workspace is host path; Docker uses /workspace"},
                      ensure_ascii=True)


def search_files(workspace: Path, query: str, path: str = ".", *, approved_external_path: Path | None = None) -> str:
    """Bounded literal grep: no regex, no shell and no traversal into symlinks."""
    if not query or len(query) > 200:
        raise ToolError("Arama ifadesi 1-200 karakter olmalı.")
    target = inside(workspace, path, approved_external_path)
    if not target.exists():
        raise ToolError("Aranacak yol bulunamadı.")
    if not target.is_dir() and not target.is_file():
        raise ToolError("Arama hedefi dosya veya klasör olmalı.")
    hidden = {".git", ".agent_state", ".agent_workspaces", ".venv", "node_modules", "__pycache__"}
    root = workspace.resolve()
    def forbidden(p: Path) -> bool:
        resolved = p.resolve()
        # Never search state even when caller explicitly targets it.
        return any(part in hidden for part in p.parts) or (resolved.is_relative_to(root / '.agent_state'))
    if forbidden(target):
        raise ToolError("Bu klasörde arama yapılamaz.")
    candidates: list[Path] = []
    max_files = 300
    if target.is_file():
        candidates = [target]
    else:
        for current, dirs, names in os.walk(target, followlinks=False):
            base = Path(current)
            dirs[:] = sorted(d for d in dirs if d not in hidden and
                             not (base / d).is_symlink() and not forbidden(base / d))
            for name in sorted(names):
                candidate = base / name
                if candidate.is_symlink() or forbidden(candidate):
                    continue
                candidates.append(candidate)
                if len(candidates) >= max_files:
                    break
            if len(candidates) >= max_files:
                break
    matches: list[str] = []
    max_matches = 80
    total_chars = 0
    for candidate in candidates:
        try:
            if not candidate.is_file() or candidate.stat().st_size > 200_000:
                continue
            raw = candidate.read_bytes()
            if b"\x00" in raw:
                continue
            data = raw.decode('utf-8')
        except (OSError, UnicodeError):
            continue
        for number, line in enumerate(data.splitlines(), start=1):
            if query.casefold() not in line.casefold():
                continue
            # Keep both the number and snippet bounded; no unconstrained model context.
            snippet = safe_text(line[:220])
            display = safe_text(str(candidate.relative_to(root) if candidate.is_relative_to(root) else candidate))
            match = f"{display}:{number}: {snippet}"
            if total_chars + len(match) > 12_000:
                return "\n".join(matches) + "\n[Output truncated]"
            matches.append(match)
            total_chars += len(match)
            if len(matches) >= max_matches:
                return "\n".join(matches) + "\n[Match limit reached]"
    return "\n".join(matches) if matches else "(eşleşme bulunamadı)"


def edit_file(workspace: Path, path: str, old_text: str, new_text: str, *,
              approved_external_path: Path | None = None) -> str:
    """Replace one exact unique occurrence, atomically; refuse ambiguous edits."""
    if not old_text:
        raise ToolError("old_text boş olamaz.")
    if len(old_text.encode('utf-8')) > 100_000 or len(new_text.encode('utf-8')) > 100_000:
        raise ToolError("Düzenleme çok büyük.")
    target = inside(workspace, path, approved_external_path)
    if not target.is_file() or target.stat().st_size > 200_000:
        raise ToolError("Düzenlenecek dosya bulunamadı veya çok büyük.")
    original = target.read_text(encoding='utf-8')
    occurrences = original.count(old_text)
    if occurrences != 1:
        raise ToolError(f"old_text tam olarak bir kez geçmeli (bulunan: {occurrences}).")
    updated = original.replace(old_text, new_text, 1)
    if len(updated.encode('utf-8')) > 200_000:
        raise ToolError("Son dosya çok büyük.")
    # Atomic temp file and replace in same directory. Recheck symlink-boundary.
    fd, temp_path = tempfile.mkstemp(prefix='.agent-edit-', dir=target.parent)
    temp = Path(temp_path)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            f.write(updated)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(temp, target.stat().st_mode & 0o777)
        checked = inside(workspace, path, approved_external_path)
        if checked != target or target.is_symlink() or target.read_text(encoding='utf-8') != original:
            raise ToolError("Dosya düzenleme sırasında değişti; işlem durduruldu.")
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)
    return f"Düzenlendi: {safe_text(str(target))} (1 eşleşme)"


_BINOPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
           ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv,
           ast.Mod: operator.mod, ast.Pow: operator.pow}
_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg}


def _eval(node: ast.AST, depth: int = 0) -> float:
    if depth > 20:
        raise ToolError("İfade çok karmaşık.")
    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        if abs(node.value) > 1e12:
            raise ToolError("Sayı çok büyük.")
        return node.value
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY:
        return _UNARY[type(node.op)](_eval(node.operand, depth + 1))
    if isinstance(node, ast.BinOp) and type(node.op) in _BINOPS:
        left = _eval(node.left, depth + 1)
        right = _eval(node.right, depth + 1)
        if isinstance(node.op, ast.Pow) and (abs(right) > 10 or abs(left) > 1e6):
            raise ToolError("Üs işlemi sınırı aşıyor.")
        result = _BINOPS[type(node.op)](left, right)
        if abs(result) > 1e15:
            raise ToolError("Sonuç çok büyük.")
        return result
    raise ToolError("Yalnızca sayılar ve + - * / // % ** işlemleri desteklenir.")


def calculator(expression: str) -> str:
    if len(expression) > 200:
        raise ToolError("İfade çok uzun.")
    try:
        result = _eval(ast.parse(expression, mode="eval").body)
        return str(result)
    except (SyntaxError, ZeroDivisionError, OverflowError, ValueError) as exc:
        raise ToolError(f"Hesaplama hatası: {exc}") from exc


def run_command(workspace: Path, command: str, *, state_dir: Path | None = None) -> str:
    """Generic command execution is *always* containerized; never falls back to host."""
    from .command_executor import DockerCommandExecutor, CommandExecutionError
    try:
        return DockerCommandExecutor().run(workspace, command, state_dir=state_dir)
    except CommandExecutionError as exc:
        from .command_executor import SandboxInfrastructureError
        if isinstance(exc, SandboxInfrastructureError):
            raise
        raise ToolError(str(exc)) from exc


# Descriptions are also sent to the LLM. Keep schemas small and explicit.
def _schema(name: str, description: str, properties: dict, required: list[str]) -> dict:
    return {"type": "function", "function": {"name": name, "description": description,
            "parameters": {"type": "object", "properties": properties,
                           "required": required, "additionalProperties": False}}}


def _s(description: str) -> dict:
    return {"type": "string", "description": description}


TOOL_SCHEMAS = [
    _schema("read_file", "Çalışma alanındaki UTF-8 metin dosyasını oku.", {"path": _s("Göreli yol")}, ["path"]),
    _schema("write_file", "Çalışma alanında metin dosyası oluştur veya değiştir.",
            {"path": _s("Göreli yol"), "content": _s("Dosya içeriği")}, ["path", "content"]),
    _schema("list_files", "Çalışma alanındaki dosyaları listele.", {"path": _s("Göreli klasör, örn .")}, ["path"]),
    _schema("run_command", "Docker sandbox içinde genel shell komutu çalıştır. Her işlem permission kontrolünden geçer.",
            {"command": _s("İzin verilen tam komut")}, ["command"]),
    _schema("calculator", "Aritmetik ifadeyi güvenli şekilde hesapla.",
            {"expression": _s("Örn: (12 + 5) * 3")}, ["expression"]),
]

TOOLS = {"read_file": read_file, "write_file": write_file,
         "list_files": list_files, "run_command": run_command,
         "calculator": calculator}


def execute(name: str, arguments: str, workspace: Path) -> str:
    if name not in TOOLS:
        raise ToolError(f"Bilinmeyen araç: {name}")
    try:
        kwargs = json.loads(arguments)
    except json.JSONDecodeError as exc:
        raise ToolError("Geçersiz JSON argümanı.") from exc
    if not isinstance(kwargs, dict):
        raise ToolError("Argüman bir JSON object olmalı.")
    spec = next(x["function"]["parameters"] for x in TOOL_SCHEMAS if x["function"]["name"] == name)
    if set(kwargs) != set(spec["required"]):
        raise ToolError("Eksik veya fazla argüman.")
    if not all(isinstance(v, str) for v in kwargs.values()):
        raise ToolError("Bütün argümanlar string olmalı.")
    if name == "calculator":
        return calculator(**kwargs)
    return TOOLS[name](workspace, **kwargs)
