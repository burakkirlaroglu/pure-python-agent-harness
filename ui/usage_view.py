"""Display-only formatting of core UsageStore summaries."""
from __future__ import annotations
from datetime import datetime, timezone
from decimal import Decimal


def usage_lines(summary: dict, scope: str, provider: str, budget: Decimal | None = None,
                monthly_total: dict | None = None) -> list[str]:
    lines = [f'Scope          {scope}',
             f'Model calls    {summary["calls"]}',
             f'Input tokens   {summary["input_tokens"]:,}',
             f'Output tokens  {summary["output_tokens"]:,}',
             f'Cached input   {summary["cached_tokens"]:,}',
             f'Total tokens   {summary["total_tokens"]:,}',
             f'Estimated USD  ${Decimal(summary["estimated_cost_usd"]):.6f} (known-price calls only)']
    if summary['unpriced_calls']:
        lines.append(f'No price data  {summary["unpriced_calls"]} calls (cost not included)')
    lines.append('')
    lines.append('Models:')
    for name, info in sorted(summary['models'].items()):
        lines.append(f'  {name}: {info["tokens"]:,} tokens / {info["calls"]} calls')
    if not summary['models']:
        lines.append('  No usage recorded yet')
    if scope == 'all sessions':
        lines.append('Sessions:')
        for sid, info in sorted(summary['sessions'].items()):
            lines.append(f'  {sid}: {info["tokens"]:,} tokens / {info["calls"]} calls')
    lines.append('')
    lines.append('Provider account balance   Unknown (not read from API)')
    lines.append('Provider rate/spend limits Unknown (check provider dashboard)')
    if budget is None:
        lines.append('Local monthly budget       Not configured')
    else:
        month_total = monthly_total if monthly_total is not None else summary
        estimated = Decimal(month_total['estimated_cost_usd'])
        remainder = budget - estimated
        lines.append(f'Local monthly budget       ${budget:.2f} (user-defined, NOT account credit)')
        if month_total['unpriced_calls']:
            lines.append('Local budget remaining     Unknown: unpriced calls exist')
        else:
            lines.append(f'Local budget remaining     ${max(Decimal(0), remainder):.6f} (estimate)')
    lines.append('Provider billing dashboard: https://platform.openai.com/settings/organization/billing/overview' if provider == 'openai' else 'Ollama local inference: no OpenAI API charge tracked')
    return lines
