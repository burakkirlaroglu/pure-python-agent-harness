"""Make untrusted OS/model text UTF-8 encodable without dropping information.

On POSIX, os.fsdecode may expose malformed filename bytes as surrogateescape
code points (e.g. U+DCC3). Those are not valid Unicode scalar values and
cannot be sent as UTF-8 JSON text. Represent them as visible \\udcc3 escapes.
"""
from __future__ import annotations


def safe_text(value: str) -> str:
    """Escape unpaired surrogate code points, preserving ordinary Unicode."""
    if not isinstance(value, str):
        raise TypeError("Expected string")
    try:
        value.encode("utf-8")
        return value
    except UnicodeEncodeError:
        return value.encode("utf-8", errors="backslashreplace").decode("utf-8")


def safe_data(value):
    """Recursively make JSON-compatible data UTF-8-safe, including dictionary keys."""
    if isinstance(value, str):
        return safe_text(value)
    if isinstance(value, list):
        return [safe_data(v) for v in value]
    if isinstance(value, tuple):
        return [safe_data(v) for v in value]
    if isinstance(value, dict):
        return {safe_text(k) if isinstance(k, str) else k: safe_data(v)
                for k, v in value.items()}
    return value
