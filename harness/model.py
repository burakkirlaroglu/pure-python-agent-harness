"""Small OpenAI-compatible Chat Completions client using urllib."""
import json
from urllib import request, error
from .config import Provider
from .text_safety import safe_data
from .usage import normalize_usage


class ModelError(RuntimeError):
    pass


def chat(provider: Provider, messages: list[dict], tools: list[dict]) -> dict:
    if provider.name == "openai" and not provider.api_key:
        raise ModelError("OPENAI_API_KEY ayarlanmamış.")
    body = json.dumps(safe_data({
        "model": provider.model,
        "messages": messages,
        "tools": tools,
        "tool_choice": "auto",
        "stream": False,
    }), ensure_ascii=False).encode("utf-8")
    req = request.Request(
        provider.endpoint + "/chat/completions",
        data=body,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {provider.api_key}",
        },
        method="POST",
    )
    try:
        with request.urlopen(req, timeout=90) as resp:
            obj = json.load(resp)
    except error.HTTPError as exc:
        detail = exc.read(1500).decode("utf-8", errors="replace")
        raise ModelError(f"HTTP {exc.code}: {detail}") from exc
    except (error.URLError, TimeoutError, ValueError) as exc:
        raise ModelError(f"Model bağlantısı/yanıt hatası: {exc}") from exc
    try:
        msg = safe_data(obj["choices"][0]["message"])
        return {
            "_usage": normalize_usage(obj.get("usage")),
            "_model": str(obj.get("model") or provider.model),
            "_request_id": obj.get("id"),
            "role": "assistant",
            "content": msg.get("content") or "",
            **({"tool_calls": msg["tool_calls"]} if msg.get("tool_calls") else {}),
        }
    except (KeyError, IndexError, TypeError) as exc:
        raise ModelError("Beklenmeyen model yanıtı: " + str(obj)[:600]) from exc
