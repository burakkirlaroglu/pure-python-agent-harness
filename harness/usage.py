"""Durable, per-model-call usage ledger; stdlib SQLite, no provider account secrets.

Estimates are NOT OpenAI billing data. No calls are made to billing APIs.
"""
from __future__ import annotations
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

# USD per 1 million tokens. Snapshot for standard text requests; editable.
# Model-specific features, regional rates and provider billing may differ.
PRICES = {
    "gpt-4.1-mini": ("0.40", "1.60", "0.10"),
    "gpt-4.1": ("2.00", "8.00", "0.50"),
    "gpt-5-mini": ("0.25", "2.00", "0.025"),
    "gpt-5.4-mini": ("0.75", "4.50", "0.075"),
}


def _price(model: str):
    if model in PRICES:
        return PRICES[model]
    # Exact dated snapshots only, not arbitrary model aliases.
    for key in PRICES:
        if model.startswith(key + "-20"):
            return PRICES[key]
    return None


def _count(value) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0 or int(value) != value:
        return 0
    return int(value)


def normalize_usage(raw: dict | None) -> dict | None:
    """Read OpenAI-compatible usage and Ollama native aliases when supplied."""
    if not isinstance(raw, dict):
        return None
    if not any(k in raw for k in ("prompt_tokens", "completion_tokens", "input_tokens", "output_tokens", "total_tokens", "prompt_eval_count")):
        return None
    inp = _count(raw.get("prompt_tokens", raw.get("input_tokens", raw.get("prompt_eval_count", 0))))
    out = _count(raw.get("completion_tokens", raw.get("output_tokens", raw.get("eval_count", 0))))
    cached_info = raw.get("prompt_tokens_details") or raw.get("input_tokens_details") or {}
    cached = _count(cached_info.get("cached_tokens", raw.get("cached_tokens", 0))) if isinstance(cached_info, dict) else 0
    cached = min(cached, inp)
    total = _count(raw.get("total_tokens", inp + out))
    return {"input_tokens": inp, "output_tokens": out, "cached_tokens": cached,
            "total_tokens": max(inp + out, total)}


def estimate_cost(provider: str, model: str, usage: dict) -> str | None:
    if provider != "openai":
        return None
    prices = _price(model)
    if prices is None:
        return None
    inp, out, cached = map(Decimal, prices)
    normal = max(0, usage["input_tokens"] - usage["cached_tokens"])
    amount = (Decimal(normal) * inp + Decimal(usage["cached_tokens"]) * cached
              + Decimal(usage["output_tokens"]) * out) / Decimal(1_000_000)
    return format(amount, "f")


class UsageStore:
    def __init__(self, state_dir: Path):
        self.path = Path(state_dir).resolve() / "usage.sqlite3"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS model_usage (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                at TEXT NOT NULL, session_id TEXT NOT NULL, provider TEXT NOT NULL,
                model TEXT NOT NULL, input_tokens INTEGER NOT NULL,
                output_tokens INTEGER NOT NULL, cached_tokens INTEGER NOT NULL,
                total_tokens INTEGER NOT NULL, estimated_cost_usd TEXT,
                request_id TEXT
            )""")
            db.execute("CREATE INDEX IF NOT EXISTS usage_session_idx ON model_usage(session_id, at)")

    @contextmanager
    def _db(self):
        con = sqlite3.connect(self.path, timeout=15)
        try:
            con.execute("PRAGMA busy_timeout=15000")
            con.execute("PRAGMA journal_mode=WAL")
            yield con
            con.commit()
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()

    def record(self, session_id: str, provider: str, model: str, usage: dict,
               request_id: str | None = None):
        normalized = normalize_usage(usage)
        if normalized is None:
            return False
        cost = estimate_cost(provider, model, normalized)
        with self._db() as db:
            db.execute("""INSERT INTO model_usage
                (at, session_id, provider, model, input_tokens, output_tokens,
                 cached_tokens, total_tokens, estimated_cost_usd, request_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (datetime.now(timezone.utc).isoformat(), session_id, provider, model,
                 normalized["input_tokens"], normalized["output_tokens"],
                 normalized["cached_tokens"], normalized["total_tokens"], cost,
                 str(request_id)[:128] if request_id else None))
        return True

    def summary(self, session: str | None = None, month: str | None = None) -> dict:
        where = []
        params = []
        if session is not None:
            where.append("session_id = ?")
            params.append(session)
        if month is not None:
            where.append("substr(at, 1, 7) = ?")
            params.append(month)
        clause = " WHERE " + " AND ".join(where) if where else ""
        with self._db() as db:
            records = db.execute("""SELECT session_id, provider, model, input_tokens,
                output_tokens, cached_tokens, total_tokens, estimated_cost_usd FROM model_usage""" + clause, params).fetchall()
        result = {"calls": len(records), "input_tokens": 0, "output_tokens": 0,
                  "cached_tokens": 0, "total_tokens": 0, "priced_calls": 0,
                  "unpriced_calls": 0, "estimated_cost_usd": "0", "models": {}, "sessions": {}}
        amount = Decimal(0)
        for sid, provider, model, inp, out, cache, total, cost in records:
            for key, val in (("input_tokens", inp), ("output_tokens", out),
                             ("cached_tokens", cache), ("total_tokens", total)):
                result[key] += val
            if cost is None:
                result["unpriced_calls"] += 1
            else:
                result["priced_calls"] += 1
                amount += Decimal(cost)
            name = f"{provider}/{model}"
            m = result["models"].setdefault(name, {"calls": 0, "tokens": 0})
            m["calls"] += 1
            m["tokens"] += total
            s = result["sessions"].setdefault(sid, {"calls": 0, "tokens": 0})
            s["calls"] += 1
            s["tokens"] += total
        result["estimated_cost_usd"] = format(amount, "f")
        return result

    @staticmethod
    def local_monthly_budget() -> Decimal | None:
        value = os.getenv("AGENT_MONTHLY_BUDGET_USD")
        if not value:
            return None
        try:
            amount = Decimal(value)
            return amount if amount >= 0 and amount.is_finite() else None
        except Exception:
            return None
