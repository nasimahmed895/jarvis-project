"""
Tiny, capped benchmark of the configured AI providers.

Sends a handful of very short prompts (tiny max_tokens) to each provider that
has an API key in the environment, measures latency / tokens / estimated cost,
and writes a markdown + JSON report under .claude/project/reports/.

Safety rails:
    --max-calls   hard cap on the total number of API calls (default 8)
    --budget-usd  hard cap on estimated spend; checked BEFORE each call
    --dry-run     print the plan and exit without any network call
No keys set -> prints a clear message and exits 0 without calling anything.
Keys are read from ANTHROPIC_API_KEY / OPENAI_API_KEY / GEMINI_API_KEY only and
are never written to the report.

    python3 scripts/bench_providers.py --dry-run
    python3 scripts/bench_providers.py --max-calls 6 --budget-usd 0.02
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Optional, Sequence

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.providers import (  # noqa: E402
    ChatRequest, Message, ProviderError, build_default_router, load_config,
)

DEFAULT_OUT_DIR = ROOT / ".claude" / "project" / "reports"
MAX_TOKENS = 48

PROMPTS = [
    ("fast", "Reply with the single word: ready."),
    ("reasoning", "What is 17 * 23? Reply with just the number."),
    ("code", "Write a Python expression that reverses the string s. Code only."),
    ("general", "Name one primary colour. One word."),
]


def run_bench(adapters, max_calls: int, budget_usd: float, timeout: float = 30.0) -> list[dict]:
    rows: list[dict] = []
    calls = 0
    spent = 0.0
    for adapter in adapters:
        for task, prompt in PROMPTS:
            req = ChatRequest([Message("user", prompt)], max_tokens=MAX_TOKENS,
                              temperature=0.0, task_type=task)
            row = {"provider": adapter.name, "model": adapter.model, "task": task}
            if calls >= max_calls:
                rows.append({**row, "status": "skipped: call cap reached"})
                continue
            if spent + adapter.estimate_cost(req) > budget_usd:
                rows.append({**row, "status": "skipped: budget cap reached"})
                continue
            calls += 1
            try:
                resp = adapter.chat(req, timeout)
            except ProviderError as exc:
                rows.append({**row, "status": f"error: {type(exc).__name__}"})
                continue
            spent += resp.cost_usd
            rows.append({**row, "status": "ok", "latency_ms": resp.latency_ms,
                         "input_tokens": resp.input_tokens,
                         "output_tokens": resp.output_tokens,
                         "cost_usd": resp.cost_usd})
    return rows


def render_markdown(rows: list[dict], meta: dict) -> str:
    lines = [f"# Provider benchmark - {meta['when']}", "",
             f"Calls made: {meta['calls']} (cap {meta['max_calls']}); "
             f"estimated spend: ${meta['spent']:.6f} (cap ${meta['budget_usd']}).", "",
             "| provider | model | task | status | latency ms | in tok | out tok | cost USD |",
             "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        lines.append("| {provider} | {model} | {task} | {status} | {lat} | {i} | {o} | {c} |".format(
            lat=r.get("latency_ms", "-"), i=r.get("input_tokens", "-"),
            o=r.get("output_tokens", "-"), c=r.get("cost_usd", "-"), **r))
    lines += ["", "Costs are estimates from the configured price table, not invoices."]
    return "\n".join(lines) + "\n"


def main(argv: Optional[Sequence[str]] = None, out=print) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--providers", default="", help="comma-separated subset")
    ap.add_argument("--max-calls", type=int, default=8)
    ap.add_argument("--budget-usd", type=float, default=0.05)
    ap.add_argument("--timeout", type=float, default=30.0)
    ap.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)
    if args.max_calls < 1 or args.budget_usd <= 0:
        out("--max-calls must be >= 1 and --budget-usd > 0")
        return 2

    # Bench talks to adapters directly; no usage-log / budget files are touched.
    router = build_default_router(load_config(), usage_log_path=None, budget_path=None)
    wanted = {p.strip().lower() for p in args.providers.split(",") if p.strip()}
    adapters = [a for a in router.adapters.values()
                if a.is_configured() and (not wanted or a.name in wanted)]
    if not adapters:
        out("No provider has an API key set (ANTHROPIC_API_KEY, OPENAI_API_KEY, "
            "GEMINI_API_KEY) - nothing to benchmark. No calls were made.")
        return 0
    if args.dry_run:
        n = min(args.max_calls, len(adapters) * len(PROMPTS))
        out(f"Dry run: would make up to {n} calls to: "
            f"{', '.join(f'{a.name} ({a.model})' for a in adapters)}")
        return 0

    rows = run_bench(adapters, args.max_calls, args.budget_usd, args.timeout)
    meta = {"when": datetime.now().isoformat(timespec="seconds"),
            "calls": sum(1 for r in rows if r["status"] == "ok" or r["status"].startswith("error")),
            "max_calls": args.max_calls, "budget_usd": args.budget_usd,
            "spent": sum(r.get("cost_usd", 0.0) for r in rows)}
    args.out_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    (args.out_dir / f"provider_bench_{stamp}.json").write_text(
        json.dumps({"meta": meta, "rows": rows}, indent=2), encoding="utf-8")
    md = args.out_dir / f"provider_bench_{stamp}.md"
    md.write_text(render_markdown(rows, meta), encoding="utf-8")
    out(f"Report written to {md}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
