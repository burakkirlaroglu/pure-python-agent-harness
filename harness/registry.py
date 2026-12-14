"""Tool discovery, schema and execution boundary."""
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .tools import ToolError


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    properties: dict
    required: tuple[str, ...]
    handler: Callable
    needs_workspace: bool = True

    def schema(self) -> dict:
        return {"type": "function", "function": {
            "name": self.name,
            "description": self.description,
            "parameters": {
                "type": "object", "properties": self.properties,
                "required": list(self.required), "additionalProperties": False,
            },
        }}


class ToolRegistry:
    def __init__(self):
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> None:
        if tool.name in self._tools:
            raise ValueError(f"Duplicate tool: {tool.name}")
        self._tools[tool.name] = tool

    def schemas(self) -> list[dict]:
        return [tool.schema() for tool in self._tools.values()]

    def execute(self, name: str, arguments: str, workspace: Path, *, approved_external_path: Path | None = None, state_dir: Path | None = None) -> str:
        if name not in self._tools:
            raise ToolError(f"Bilinmeyen araç: {name}")
        try:
            values = json.loads(arguments)
        except (TypeError, ValueError) as exc:
            raise ToolError("Geçersiz JSON argümanı.") from exc
        if not isinstance(values, dict):
            raise ToolError("Argüman JSON object olmalı.")
        tool = self._tools[name]
        if not set(tool.required) <= set(values) or set(values) - set(tool.properties):
            raise ToolError("Eksik veya fazla argüman.")
        if not all(isinstance(value, str) for value in values.values()):
            raise ToolError("Bütün argümanlar string olmalı.")
        if approved_external_path is not None and name not in {"read_file", "write_file", "list_files", "search_files", "edit_file"}:
            raise ToolError("Bu araç için dış erişim izni kullanılamaz.")
        if name == "run_command":
            result = tool.handler(workspace, **values, state_dir=state_dir)
        elif approved_external_path is not None:
            result = tool.handler(workspace, **values, approved_external_path=approved_external_path)
        else:
            result = tool.handler(workspace, **values) if tool.needs_workspace else tool.handler(**values)
        return str(result)


def builtins() -> ToolRegistry:
    from .tools import read_file, write_file, list_files, run_command, calculator, search_files, edit_file, get_workspace_info
    s = lambda description: {"type": "string", "description": description}
    registry = ToolRegistry()
    registry.register(Tool("read_file", "İzinli konumdan UTF-8 dosya oku. Mutlak yol da kabul edilir; dışarı için onay gerekir.", {"path": s("Göreli yol")}, ("path",), read_file))
    registry.register(Tool("write_file", "İzinli konuma metin dosyası yaz. Mutlak yol da kabul edilir; dışarı için onay gerekir.", {"path": s("Göreli yol"), "content": s("İçerik")}, ("path", "content"), write_file))
    registry.register(Tool("list_files", "İzinli konumdaki dosyaları listele. Dışarı için onay gerekir.", {"path": s("Göreli klasör")}, (), list_files))
    registry.register(Tool("get_workspace_info", "Gerçek host workspace klasörünü ve Docker çalışma dizinini göster. 'Neredeyim?' için bu aracı kullan.", {}, (), get_workspace_info))
    registry.register(Tool("search_files", "Projedeki UTF-8 metinlerde sabit metin ara (grep). Dış klasör için onay gerekir. Regex değil.", {"query": s("Aranacak metin"), "path": s("Klasör/dosya, varsayılan .")}, ("query",), search_files))
    registry.register(Tool("edit_file", "Dosyadaki tek ve tam old_text eşleşmesini new_text ile değiştir; değişiklik için izin gerekir.", {"path": s("Dosya yolu"), "old_text": s("Dosyadaki mevcut birebir metin"), "new_text": s("Yerine yazılacak metin")}, ("path", "old_text", "new_text"), edit_file))
    registry.register(Tool("run_command", "Onaydan sonra yalnızca Docker sandbox içinde genel shell komutu çalıştır. Ağ yok; host shell yok.", {"command": s("Komut")}, ("command",), run_command))
    registry.register(Tool("calculator", "Aritmetik ifade hesapla.", {"expression": s("Aritmetik ifade")}, ("expression",), calculator, False))
    return registry
