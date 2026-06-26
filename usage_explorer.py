#!/usr/bin/env python3
"""Summarize local Codex and Claude token usage history.

The script reads saved JSONL history files and totals the usage records already
stored by the clients. It does not estimate tokens from transcript text.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Iterable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


TOKEN_FIELDS = (
    "input_tokens",
    "cached_input_tokens",
    "cache_creation_input_tokens",
    "output_tokens",
    "reasoning_output_tokens",
    "total_tokens",
)
SHORT_CONTEXT_TOKEN_LIMIT = 272_000


@dataclass
class UsageEvent:
    source: str
    timestamp: datetime
    session_id: str
    path: Path
    client: str = ""
    model: str = ""
    plan: str = ""
    input_tokens: int = 0
    cached_input_tokens: int = 0
    cache_creation_input_tokens: int = 0
    cache_creation_5m_input_tokens: int = 0
    cache_creation_1h_input_tokens: int = 0
    output_tokens: int = 0
    reasoning_output_tokens: int = 0
    total_tokens: int = 0
    context_window: int | None = None
    cost_usd: float | None = None


@dataclass
class Bucket:
    period: str
    source: str
    turns: int = 0
    sessions: set[str] = field(default_factory=set)
    input_tokens: int = 0
    cached_input_tokens: int = 0
    cache_creation_input_tokens: int = 0
    cache_creation_5m_input_tokens: int = 0
    cache_creation_1h_input_tokens: int = 0
    output_tokens: int = 0
    reasoning_output_tokens: int = 0
    total_tokens: int = 0
    cost_usd: float = 0.0
    unpriced_turns: int = 0
    peak_context_input: int = 0
    peak_context_window: int = 0
    peak_context_percent: float = 0.0
    clients: Counter[str] = field(default_factory=Counter)
    models: Counter[str] = field(default_factory=Counter)
    plans: Counter[str] = field(default_factory=Counter)

    def add(self, event: UsageEvent) -> None:
        self.turns += 1
        self.sessions.add(event.session_id)
        self.input_tokens += event.input_tokens
        self.cached_input_tokens += event.cached_input_tokens
        self.cache_creation_input_tokens += event.cache_creation_input_tokens
        self.cache_creation_5m_input_tokens += event.cache_creation_5m_input_tokens
        self.cache_creation_1h_input_tokens += event.cache_creation_1h_input_tokens
        self.output_tokens += event.output_tokens
        self.reasoning_output_tokens += event.reasoning_output_tokens
        self.total_tokens += event.total_tokens
        if event.cost_usd is None:
            self.unpriced_turns += 1
        else:
            self.cost_usd += event.cost_usd
        if event.client:
            self.clients[event.client] += 1
        if event.model:
            self.models[event.model] += 1
        if event.plan:
            self.plans[event.plan] += 1
        if event.context_window:
            percent = event.input_tokens / event.context_window
            if percent > self.peak_context_percent:
                self.peak_context_percent = percent
                self.peak_context_input = event.input_tokens
                self.peak_context_window = event.context_window


def int_value(value: Any) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    return 0


def parse_timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    normalized = value.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def read_jsonl(path: Path) -> Iterable[dict[str, Any]]:
    try:
        with path.open("r", encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, start=1):
                line = line.strip()
                if not line:
                    continue
                try:
                    value = json.loads(line)
                except json.JSONDecodeError as error:
                    print(
                        f"Skipping invalid JSON in {path}:{line_number}: {error}",
                        file=sys.stderr,
                    )
                    continue
                if isinstance(value, dict):
                    yield value
    except OSError as error:
        print(f"Could not read {path}: {error}", file=sys.stderr)


def codex_paths(codex_home: Path, include_archived: bool) -> Iterable[Path]:
    sessions = codex_home / "sessions"
    if sessions.exists():
        yield from sessions.glob("*/*/*/*.jsonl")
    if include_archived:
        archived = codex_home / "archived_sessions"
        if archived.exists():
            yield from archived.glob("*.jsonl")


def read_codex_events(codex_home: Path, include_archived: bool) -> Iterable[UsageEvent]:
    for path in codex_paths(codex_home, include_archived):
        session_id = path.stem
        client = ""
        for record in read_jsonl(path):
            record_type = record.get("type")
            payload = record.get("payload")
            if not isinstance(payload, dict):
                continue
            if record_type == "session_meta":
                session_id = str(
                    payload.get("session_id") or payload.get("id") or session_id
                )
                client = str(payload.get("source") or payload.get("originator") or "")
                continue
            if record_type != "event_msg" or payload.get("type") != "token_count":
                continue

            timestamp = parse_timestamp(record.get("timestamp"))
            if timestamp is None:
                continue
            info = payload.get("info")
            if not isinstance(info, dict):
                continue
            usage = info.get("last_token_usage")
            if not isinstance(usage, dict):
                continue

            total_tokens = int_value(usage.get("total_tokens"))
            if total_tokens == 0:
                total_tokens = int_value(usage.get("input_tokens")) + int_value(
                    usage.get("output_tokens")
                )

            rate_limits = payload.get("rate_limits")
            plan = ""
            if isinstance(rate_limits, dict):
                plan = str(rate_limits.get("plan_type") or "")

            yield UsageEvent(
                source="codex",
                timestamp=timestamp,
                session_id=session_id,
                path=path,
                client=client,
                plan=plan,
                input_tokens=int_value(usage.get("input_tokens")),
                cached_input_tokens=int_value(usage.get("cached_input_tokens")),
                output_tokens=int_value(usage.get("output_tokens")),
                reasoning_output_tokens=int_value(usage.get("reasoning_output_tokens")),
                total_tokens=total_tokens,
                context_window=int_value(info.get("model_context_window")) or None,
            )


def claude_paths(claude_home: Path) -> Iterable[Path]:
    for folder_name in ("projects", "sessions"):
        folder = claude_home / folder_name
        if folder.exists():
            yield from folder.glob("**/*.jsonl")


def read_claude_events(claude_home: Path) -> Iterable[UsageEvent]:
    for path in claude_paths(claude_home):
        by_request: dict[str, UsageEvent] = {}
        for record in read_jsonl(path):
            message = record.get("message")
            if not isinstance(message, dict):
                continue
            usage = message.get("usage")
            if not isinstance(usage, dict):
                continue
            timestamp = parse_timestamp(record.get("timestamp"))
            if timestamp is None:
                continue

            session_id = str(record.get("sessionId") or path.stem)
            request_id = str(record.get("requestId") or record.get("uuid") or "")
            if not request_id:
                request_id = f"{session_id}:{timestamp.isoformat()}"

            input_tokens = int_value(usage.get("input_tokens"))
            cache_creation = int_value(usage.get("cache_creation_input_tokens"))
            cache_read = int_value(usage.get("cache_read_input_tokens"))
            output_tokens = int_value(usage.get("output_tokens"))

            by_request[request_id] = UsageEvent(
                source="claude",
                timestamp=timestamp,
                session_id=session_id,
                path=path,
                client=str(record.get("entrypoint") or ""),
                model=str(message.get("model") or ""),
                input_tokens=input_tokens,
                cached_input_tokens=cache_read,
                cache_creation_input_tokens=cache_creation,
                cache_creation_5m_input_tokens=int_value(
                    (usage.get("cache_creation") or {}).get("ephemeral_5m_input_tokens")
                )
                if isinstance(usage.get("cache_creation"), dict)
                else 0,
                cache_creation_1h_input_tokens=int_value(
                    (usage.get("cache_creation") or {}).get("ephemeral_1h_input_tokens")
                )
                if isinstance(usage.get("cache_creation"), dict)
                else 0,
                output_tokens=output_tokens,
                total_tokens=input_tokens + cache_creation + cache_read + output_tokens,
            )
        yield from by_request.values()


@dataclass(frozen=True)
class PriceRate:
    input_per_m: float
    cached_input_per_m: float | None
    output_per_m: float
    cache_write_5m_per_m: float | None = None
    cache_write_1h_per_m: float | None = None


OPENAI_RATES: dict[tuple[str, str, str], PriceRate] = {
    ("gpt-5.5", "standard", "short"): PriceRate(5.00, 0.50, 30.00),
    ("gpt-5.5", "standard", "long"): PriceRate(10.00, 1.00, 45.00),
    ("gpt-5.5", "batch", "short"): PriceRate(2.50, 0.25, 15.00),
    ("gpt-5.5", "batch", "long"): PriceRate(5.00, 0.50, 22.50),
    ("gpt-5.5", "flex", "short"): PriceRate(2.50, 0.25, 15.00),
    ("gpt-5.5", "flex", "long"): PriceRate(5.00, 0.50, 22.50),
    ("gpt-5.5", "priority", "short"): PriceRate(12.50, 1.25, 75.00),
    ("gpt-5.4", "standard", "short"): PriceRate(2.50, 0.25, 15.00),
    ("gpt-5.4", "standard", "long"): PriceRate(5.00, 0.50, 22.50),
    ("gpt-5.4", "batch", "short"): PriceRate(1.25, 0.13, 7.50),
    ("gpt-5.4", "batch", "long"): PriceRate(2.50, 0.25, 11.25),
    ("gpt-5.4", "flex", "short"): PriceRate(1.25, 0.13, 7.50),
    ("gpt-5.4", "flex", "long"): PriceRate(2.50, 0.25, 11.25),
    ("gpt-5.4", "priority", "short"): PriceRate(5.00, 0.50, 30.00),
    ("gpt-5.4-mini", "standard", "short"): PriceRate(0.75, 0.075, 4.50),
    ("gpt-5.4-mini", "batch", "short"): PriceRate(0.375, 0.0375, 2.25),
    ("gpt-5.4-mini", "flex", "short"): PriceRate(0.375, 0.0375, 2.25),
    ("gpt-5.4-mini", "priority", "short"): PriceRate(1.50, 0.15, 9.00),
    ("gpt-5.4-nano", "standard", "short"): PriceRate(0.20, 0.02, 1.25),
    ("gpt-5.4-nano", "batch", "short"): PriceRate(0.10, 0.01, 0.625),
    ("gpt-5.4-nano", "flex", "short"): PriceRate(0.10, 0.01, 0.625),
    ("gpt-5.3-codex", "standard", "short"): PriceRate(1.75, 0.175, 14.00),
    ("gpt-5.3-codex", "priority", "short"): PriceRate(3.50, 0.35, 28.00),
}


CLAUDE_RATES: dict[str, PriceRate] = {
    "claude-fable-5": PriceRate(10.00, 1.00, 50.00, 12.50, 20.00),
    "claude-mythos-5": PriceRate(10.00, 1.00, 50.00, 12.50, 20.00),
    "claude-opus-4-8": PriceRate(5.00, 0.50, 25.00, 6.25, 10.00),
    "claude-opus-4-7": PriceRate(5.00, 0.50, 25.00, 6.25, 10.00),
    "claude-opus-4-6": PriceRate(5.00, 0.50, 25.00, 6.25, 10.00),
    "claude-opus-4-5": PriceRate(5.00, 0.50, 25.00, 6.25, 10.00),
    "claude-opus-4-1": PriceRate(15.00, 1.50, 75.00, 18.75, 30.00),
    "claude-opus-4": PriceRate(15.00, 1.50, 75.00, 18.75, 30.00),
    "claude-sonnet-4-6": PriceRate(3.00, 0.30, 15.00, 3.75, 6.00),
    "claude-sonnet-4-5": PriceRate(3.00, 0.30, 15.00, 3.75, 6.00),
    "claude-sonnet-4": PriceRate(1.50, 0.15, 7.50, 1.875, 3.00),
    "claude-haiku-4-5": PriceRate(0.50, 0.05, 2.50, 0.625, 1.00),
    "claude-haiku-3-5": PriceRate(0.40, 0.04, 2.00, 0.50, 0.80),
}


def normalize_model_name(model: str) -> str:
    return model.strip().lower().replace("_", "-")


def resolve_price_rate(event: UsageEvent, args: argparse.Namespace) -> PriceRate | None:
    if event.source == "codex":
        model = normalize_model_name(args.price_model or event.model)
        if not model:
            return None
        context = args.price_context
        if context == "auto":
            context = (
                "short"
                if event.input_tokens < args.short_context_limit
                else "long"
            )
        return OPENAI_RATES.get((model, args.price_mode, context))
    if event.source == "claude":
        model = normalize_model_name(event.model or args.price_model or "")
        if not model:
            return None
        return CLAUDE_RATES.get(model)
    return None


def calculate_cost(event: UsageEvent, rate: PriceRate) -> float:
    if event.source == "codex":
        cached = min(event.cached_input_tokens, event.input_tokens)
        uncached = max(event.input_tokens - cached, 0)
        cached_rate = rate.cached_input_per_m or rate.input_per_m
        return (
            (uncached * rate.input_per_m)
            + (cached * cached_rate)
            + (event.output_tokens * rate.output_per_m)
        ) / 1_000_000

    cache_5m = event.cache_creation_5m_input_tokens
    cache_1h = event.cache_creation_1h_input_tokens
    known_cache_write = cache_5m + cache_1h
    unknown_cache_write = max(event.cache_creation_input_tokens - known_cache_write, 0)
    write_5m_rate = rate.cache_write_5m_per_m or rate.input_per_m
    write_1h_rate = rate.cache_write_1h_per_m or rate.input_per_m
    cached_rate = rate.cached_input_per_m or rate.input_per_m
    return (
        (event.input_tokens * rate.input_per_m)
        + ((cache_5m + unknown_cache_write) * write_5m_rate)
        + (cache_1h * write_1h_rate)
        + (event.cached_input_tokens * cached_rate)
        + (event.output_tokens * rate.output_per_m)
    ) / 1_000_000


def price_events(events: Iterable[UsageEvent], args: argparse.Namespace) -> list[UsageEvent]:
    priced: list[UsageEvent] = []
    for event in events:
        rate = resolve_price_rate(event, args)
        if rate is not None:
            event.cost_usd = calculate_cost(event, rate)
        priced.append(event)
    return priced


def period_key(timestamp: datetime, tz: ZoneInfo, period: str) -> str:
    local = timestamp.astimezone(tz)
    if period == "day":
        return local.strftime("%Y-%m-%d")
    if period == "month":
        return local.strftime("%Y-%m")
    return local.strftime("%Y")


def local_date(timestamp: datetime, tz: ZoneInfo) -> date:
    return timestamp.astimezone(tz).date()


def parse_local_date(value: str, label: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise SystemExit(f"{label} must be YYYY-MM-DD, got {value!r}")


def load_events(args: argparse.Namespace) -> list[UsageEvent]:
    events: list[UsageEvent] = []
    if args.source in ("codex", "all"):
        events.extend(read_codex_events(args.codex_home, args.include_archived))
    if args.source in ("claude", "all"):
        events.extend(read_claude_events(args.claude_home))
    return events


def filter_events(
    events: Iterable[UsageEvent],
    args: argparse.Namespace,
    tz: ZoneInfo,
) -> list[UsageEvent]:
    start = parse_local_date(args.start, "--from") if args.start else None
    end = parse_local_date(args.end, "--to") if args.end else None
    filtered: list[UsageEvent] = []
    for event in events:
        event_day = local_date(event.timestamp, tz)
        if start and event_day < start:
            continue
        if end and event_day > end:
            continue
        key = period_key(event.timestamp, tz, args.period)
        if args.date and key != args.date:
            continue
        filtered.append(event)
    return filtered


def aggregate(events: Iterable[UsageEvent], period: str, tz: ZoneInfo) -> list[Bucket]:
    buckets: dict[tuple[str, str], Bucket] = {}
    for event in events:
        key = period_key(event.timestamp, tz, period)
        bucket_key = (key, event.source)
        if bucket_key not in buckets:
            buckets[bucket_key] = Bucket(period=key, source=event.source)
        buckets[bucket_key].add(event)
    return [buckets[key] for key in sorted(buckets)]


def favorite(counter: Counter[str]) -> str:
    if not counter:
        return ""
    value, count = counter.most_common(1)[0]
    if not value:
        return ""
    if len(counter) == 1:
        return value
    return f"{value} (+{len(counter) - 1})"


def format_number(value: int) -> str:
    return f"{value:,}"


def format_context(bucket: Bucket) -> str:
    if not bucket.peak_context_window:
        return ""
    percent = round(bucket.peak_context_percent * 100)
    return (
        f"{format_number(bucket.peak_context_input)} / "
        f"{format_number(bucket.peak_context_window)} ({percent}%)"
    )


def bucket_rows(
    buckets: Iterable[Bucket],
    raw: bool = False,
    show_price: bool = False,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for bucket in buckets:
        row: dict[str, Any] = {
            "period": bucket.period,
            "source": bucket.source,
            "turns": bucket.turns,
            "sessions": len(bucket.sessions),
            "input": bucket.input_tokens,
            "cached_input": bucket.cached_input_tokens,
            "cache_created": bucket.cache_creation_input_tokens,
            "output": bucket.output_tokens,
            "reasoning": bucket.reasoning_output_tokens,
            "total": bucket.total_tokens,
            "peak_context": format_context(bucket),
            "client": favorite(bucket.clients),
            "model": favorite(bucket.models),
            "plan": favorite(bucket.plans),
        }
        if show_price:
            row["cost_usd"] = round(bucket.cost_usd, 4)
            row["unpriced_turns"] = bucket.unpriced_turns
        if raw:
            row["peak_context_input"] = bucket.peak_context_input
            row["peak_context_window"] = bucket.peak_context_window
            row["peak_context_percent"] = bucket.peak_context_percent
        rows.append(row)
    return rows


def event_rows(
    events: Iterable[UsageEvent],
    tz: ZoneInfo,
    show_price: bool = False,
) -> list[dict[str, Any]]:
    grouped: dict[tuple[str, str, str], Bucket] = {}
    paths: dict[tuple[str, str, str], Path] = {}
    for event in events:
        key = (
            period_key(event.timestamp, tz, "day"),
            event.source,
            event.session_id,
        )
        if key not in grouped:
            grouped[key] = Bucket(period=key[0], source=event.source)
            paths[key] = event.path
        grouped[key].add(event)

    rows: list[dict[str, Any]] = []
    for key in sorted(grouped):
        bucket = grouped[key]
        row = {
            "period": bucket.period,
            "source": bucket.source,
            "session": key[2],
            "turns": bucket.turns,
            "input": bucket.input_tokens,
            "cached_input": bucket.cached_input_tokens,
            "cache_created": bucket.cache_creation_input_tokens,
            "output": bucket.output_tokens,
            "reasoning": bucket.reasoning_output_tokens,
            "total": bucket.total_tokens,
            "peak_context": format_context(bucket),
            "path": str(paths[key]),
        }
        if show_price:
            row["cost_usd"] = round(bucket.cost_usd, 4)
            row["unpriced_turns"] = bucket.unpriced_turns
        rows.append(row)
    return rows


def print_table(rows: list[dict[str, Any]]) -> None:
    if not rows:
        print("No usage records matched.")
        return
    headers = list(rows[0].keys())
    display_rows: list[dict[str, str]] = []
    for row in rows:
        display: dict[str, str] = {}
        for header in headers:
            value = row[header]
            if isinstance(value, int):
                display[header] = format_number(value)
            elif isinstance(value, float):
                display[header] = f"{value:.4f}"
            else:
                display[header] = str(value)
        display_rows.append(display)

    widths = {
        header: max(len(header), *(len(row[header]) for row in display_rows))
        for header in headers
    }
    print("  ".join(header.ljust(widths[header]) for header in headers))
    print("  ".join("-" * widths[header] for header in headers))
    for row in display_rows:
        print("  ".join(row[header].ljust(widths[header]) for header in headers))


def print_csv(rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    writer = csv.DictWriter(sys.stdout, fieldnames=list(rows[0].keys()))
    writer.writeheader()
    writer.writerows(rows)


def print_json(rows: list[dict[str, Any]]) -> None:
    print(json.dumps(rows, indent=2))


def output(rows: list[dict[str, Any]], fmt: str) -> None:
    if fmt == "json":
        print_json(rows)
    elif fmt == "csv":
        print_csv(rows)
    else:
        print_table(rows)


def build_parser() -> argparse.ArgumentParser:
    home = Path.home()
    parser = argparse.ArgumentParser(
        description="Summarize token usage from local Codex and Claude JSONL history."
    )
    parser.add_argument(
        "--source",
        choices=("codex", "claude", "all"),
        default="codex",
        help="Which local history to scan. Default: codex.",
    )
    parser.add_argument(
        "--period",
        choices=("day", "month", "year"),
        default="day",
        help="How to group results. Default: day.",
    )
    parser.add_argument(
        "--date",
        help="Only show one period, for example 2026-06-26, 2026-06, or 2026.",
    )
    parser.add_argument(
        "--from",
        dest="start",
        help="Only include records on or after this local date: YYYY-MM-DD.",
    )
    parser.add_argument(
        "--to",
        dest="end",
        help="Only include records on or before this local date: YYYY-MM-DD.",
    )
    parser.add_argument(
        "--timezone",
        default=os.environ.get("TZ", "America/New_York"),
        help="Timezone for day/month/year grouping. Default: America/New_York.",
    )
    parser.add_argument(
        "--details",
        action="store_true",
        help="Show per-session rows instead of period totals.",
    )
    parser.add_argument(
        "--format",
        choices=("table", "csv", "json"),
        default="table",
        help="Output format. Default: table.",
    )
    parser.add_argument(
        "--codex-home",
        type=Path,
        default=home / ".codex",
        help="Codex state directory. Default: ~/.codex.",
    )
    parser.add_argument(
        "--claude-home",
        type=Path,
        default=home / ".claude",
        help="Claude state directory. Default: ~/.claude.",
    )
    parser.add_argument(
        "--include-archived",
        action="store_true",
        help="Also scan ~/.codex/archived_sessions.",
    )
    parser.add_argument(
        "--price",
        action="store_true",
        help="Add estimated dollar cost using the built-in rate card.",
    )
    parser.add_argument(
        "--price-model",
        help="Model to use when local history does not include one, for example gpt-5.5.",
    )
    parser.add_argument(
        "--price-mode",
        choices=("standard", "batch", "flex", "priority"),
        default="standard",
        help="OpenAI pricing mode. Default: standard.",
    )
    parser.add_argument(
        "--price-context",
        choices=("short", "long", "auto"),
        default="short",
        help="OpenAI context pricing tier. Default: short.",
    )
    parser.add_argument(
        "--short-context-limit",
        type=int,
        default=SHORT_CONTEXT_TOKEN_LIMIT,
        help="Input-token cutoff used by --price-context auto. Default: 272000.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        tz = ZoneInfo(args.timezone)
    except ZoneInfoNotFoundError:
        parser.error(f"Unknown timezone: {args.timezone}")

    events = filter_events(load_events(args), args, tz)
    if args.price:
        events = price_events(events, args)
    if args.details:
        rows = event_rows(events, tz, show_price=args.price)
    else:
        rows = bucket_rows(
            aggregate(events, args.period, tz),
            raw=args.format == "json",
            show_price=args.price,
        )
    output(rows, args.format)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
