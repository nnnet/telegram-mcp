#!/usr/bin/env python3
"""Normalize report dates for the telegram-reengaged-contacts skill."""

from __future__ import annotations

import argparse
import calendar
import json
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def parse_date(value: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            f"invalid date {value!r}; expected YYYY-MM-DD"
        ) from exc


def subtract_calendar_months(value: date, months: int) -> date:
    absolute_month = value.year * 12 + value.month - 1 - months
    year, zero_based_month = divmod(absolute_month, 12)
    month = zero_based_month + 1
    day = min(value.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def iso_midnight(value: date, timezone: ZoneInfo) -> str:
    return datetime.combine(value, time.min, timezone).isoformat()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Calculate an inclusive report window and inactivity threshold."
    )
    parser.add_argument("--start", required=True, type=parse_date)
    parser.add_argument("--end", required=True, type=parse_date)
    parser.add_argument("--timezone", required=True)
    threshold = parser.add_mutually_exclusive_group()
    threshold.add_argument("--inactivity-months", type=int)
    threshold.add_argument("--inactivity-days", type=int)
    parser.add_argument(
        "--population",
        choices=("direct-users", "saved-contacts"),
        default="direct-users",
    )
    return parser


def main() -> int:
    args = build_parser().parse_args()
    if args.end < args.start:
        raise SystemExit("--end must be on or after --start")

    months = args.inactivity_months
    days = args.inactivity_days
    if months is None and days is None:
        months = 3
    if months is not None and months < 0:
        raise SystemExit("--inactivity-months must be non-negative")
    if days is not None and days < 0:
        raise SystemExit("--inactivity-days must be non-negative")

    try:
        timezone = ZoneInfo(args.timezone)
    except ZoneInfoNotFoundError as exc:
        raise SystemExit(f"unknown IANA timezone: {args.timezone}") from exc

    end_exclusive = args.end + timedelta(days=1)
    if days is not None:
        threshold_date = args.start - timedelta(days=days)
        inactivity = {"kind": "days", "value": days}
    else:
        threshold_date = subtract_calendar_months(args.start, months)
        inactivity = {"kind": "calendar_months", "value": months}

    result = {
        "timezone": args.timezone,
        "start_inclusive": iso_midnight(args.start, timezone),
        "end_exclusive": iso_midnight(end_exclusive, timezone),
        "inactivity_threshold": iso_midnight(threshold_date, timezone),
        "comparison": "latest_previous_message < inactivity_threshold",
        "inactivity": inactivity,
        "population": args.population,
    }
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

