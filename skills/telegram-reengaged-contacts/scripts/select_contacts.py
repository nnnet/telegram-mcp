#!/usr/bin/env python3
"""Project names or names with dates from collect_history.py JSON."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, TextIO


def open_input(path: str) -> TextIO:
    return sys.stdin if path == "-" else Path(path).open(encoding="utf-8")


def date_part(timestamp: str | None) -> str:
    return timestamp[:10] if timestamp else "none"


def project(records: list[dict[str, Any]], output: str) -> list[str]:
    lines, seen = [], set()
    for record in records:
        chat_id = record.get("chat_id")
        if chat_id in seen:
            continue
        seen.add(chat_id)
        name = str(
            record.get("name")
            or (f"@{record['username']}" if record.get("username") else "")
            or record.get("chat_id")
        )
        if output == "names":
            lines.append(name)
            continue
        first = record.get("first_message") or {}
        previous = record.get("previous_message") or {}
        columns = [
            name,
            date_part(first.get("timestamp")),
            date_part(previous.get("timestamp")),
        ]
        if output == "names-dates-reason":
            columns.append(str(record.get("classification") or "unknown"))
        lines.append("\t".join(columns))
    return lines


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", default="-", help="JSON array path, or - for stdin")
    parser.add_argument(
        "--output",
        choices=("names", "names-dates", "names-dates-reason"),
        default="names",
    )
    parser.add_argument("--self-test", action="store_true")
    return parser


def self_test() -> None:
    records = [
        {
            "chat_id": 1,
            "name": "Alice",
            "first_message": {"timestamp": "2026-11-27T10:00:00+03:00"},
            "previous_message": {"timestamp": "2026-08-01T09:00:00+03:00"},
            "classification": "returning after inactivity",
        }
    ]
    assert project(records, "names") == ["Alice"]
    assert project(records, "names-dates") == ["Alice\t2026-11-27\t2026-08-01"]
    assert project(records, "names-dates-reason") == [
        "Alice\t2026-11-27\t2026-08-01\treturning after inactivity"
    ]


def main() -> int:
    args = build_parser().parse_args()
    if args.self_test:
        self_test()
        print("selector-self-test=ok")
        return 0
    with open_input(args.input) as source:
        records = json.load(source)
    if not isinstance(records, list) or any(not isinstance(item, dict) for item in records):
        raise SystemExit("input must be a JSON array of objects")
    for line in project(records, args.output):
        print(line)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

