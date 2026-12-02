#!/usr/bin/env python3
"""Collect live Telegram histories as a full-attribute JSON array."""

from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import json
import os
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dotenv import dotenv_values
from normalize_window import parse_date, subtract_calendar_months
from telethon import functions, types
from telethon.errors import FloodWaitError, RPCError

REPO_ROOT = Path(__file__).resolve().parents[3]


def midnight(value: date, zone: ZoneInfo) -> datetime:
    return datetime.combine(value, time.min, zone)


def jsonable(value: Any) -> Any:
    """Convert Telethon values without dropping fields or binary attributes."""
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, bytes):
        return {"encoding": "base64", "value": base64.b64encode(value).decode("ascii")}
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [jsonable(item) for item in value]
    if hasattr(value, "to_dict"):
        return jsonable(value.to_dict())
    return repr(value)


def message_record(message, zone: ZoneInfo) -> dict[str, Any]:
    return {
        "id": message.id,
        "timestamp": message.date.astimezone(zone).isoformat(),
        "direction": "outgoing" if getattr(message, "out", False) else "incoming",
        "attributes": jsonable(message),
    }


def dialog_record(dialog) -> dict[str, Any]:
    return {
        "id": dialog.id,
        "name": dialog.name or "",
        "title": getattr(dialog, "title", "") or "",
        "archived": bool(getattr(dialog, "archived", False)),
        "pinned": bool(getattr(dialog, "pinned", False)),
        "folder_id": getattr(dialog, "folder_id", None),
        "unread_count": getattr(dialog, "unread_count", 0),
        "unread_mentions_count": getattr(dialog, "unread_mentions_count", 0),
        "unread_reactions_count": getattr(dialog, "unread_reactions_count", 0),
        "entity": jsonable(dialog.entity),
        "input_entity": jsonable(dialog.input_entity),
        "dialog_attributes": jsonable(getattr(dialog, "dialog", None)),
        "draft_attributes": jsonable(getattr(dialog, "draft", None)),
    }


def ordinary(message: Any) -> bool:
    return isinstance(message, types.Message) and message.date is not None


def load_project_environment() -> None:
    for key, value in dotenv_values(REPO_ROOT / ".env").items():
        if value is not None:
            os.environ.setdefault(key, value)


def classify_contact(period_directions, previous_at, threshold):
    """Classify correspondence regardless of which side sent period messages."""
    if not period_directions:
        return None
    if previous_at is None:
        return "first conversation"
    if previous_at < threshold:
        return "returning after inactivity"
    return None


async def scan_history(client, peer, start, end, history_scope):
    """Return period messages and latest prior message from one history iterator."""
    period_messages = []
    previous = None
    selected_messages = []
    kwargs = {} if history_scope == "full" else {"offset_date": end}
    async for message in client.iter_messages(peer, **kwargs):
        message_date = getattr(message, "date", None)
        if message_date is None:
            continue
        if history_scope == "full":
            selected_messages.append(message)
        if message_date >= end:
            continue
        if message_date >= start:
            period_messages.append(message)
            continue
        if previous is None and ordinary(message):
            previous = message
            if history_scope != "full":
                break

    period_messages.sort(key=lambda item: (item.date, item.id))
    if history_scope == "full":
        selected_messages.sort(key=lambda item: (item.date, item.id))
    else:
        selected_messages = list(period_messages)
    return period_messages, previous, selected_messages


async def inspect_dialog(client, dialog, args, start, end, threshold, zone, semaphore):
    async with semaphore:
        period_messages, previous, selected_messages = await scan_history(
            client, dialog.input_entity, start, end, args.history_scope
        )
        correspondence = [message for message in period_messages if ordinary(message)]
        classification = classify_contact(
            ["outgoing" if message.out else "incoming" for message in correspondence],
            previous.date if previous else None,
            threshold,
        )
        if classification is None:
            return None
        first = correspondence[0]
        telegram_profile = None
        profile_error = None
        profile_photo = None
        profile_photo_error = None
        if args.include_profile:
            try:
                telegram_profile = jsonable(
                    await client(functions.users.GetFullUserRequest(dialog.input_entity))
                )
            except FloodWaitError:
                raise
            except RPCError as exc:
                profile_error = type(exc).__name__
        if getattr(args, "include_profile_photo", False):
            try:
                photo_bytes = await client.download_profile_photo(dialog.entity, file=bytes)
                if photo_bytes:
                    photo_id = getattr(getattr(dialog.entity, "photo", None), "photo_id", None)
                    profile_photo = {
                        "photo_id": photo_id,
                        "mime_type": "image/jpeg",
                        "size": len(photo_bytes),
                        "sha256": hashlib.sha256(photo_bytes).hexdigest(),
                        "data_base64": base64.b64encode(photo_bytes).decode("ascii"),
                    }
            except FloodWaitError:
                raise
            except (OSError, RPCError) as exc:
                profile_photo_error = type(exc).__name__

    person = dialog.entity
    return {
        "chat_id": person.id,
        "name": dialog.name or "",
        "username": getattr(person, "username", None),
        "classification": classification,
        "window": {
            "account": args.account or "default",
            "timezone": args.timezone,
            "start_inclusive": start.isoformat(),
            "end_exclusive": end.isoformat(),
            "inactivity_threshold": threshold.isoformat(),
            "history_scope": args.history_scope,
        },
        "first_message": message_record(first, zone),
        "previous_message": message_record(previous, zone) if previous else None,
        "telegram_profile": telegram_profile,
        "profile_error": profile_error,
        "profile_photo": profile_photo,
        "profile_photo_error": profile_photo_error,
        "dialog": dialog_record(dialog),
        "messages": [message_record(message, zone) for message in selected_messages],
    }


async def collect(args) -> list[dict[str, Any]]:
    load_project_environment()
    from telegram_mcp.runtime import (  # Import only after .env is loaded.
        get_client,
        is_chat_allowed,
        is_chat_blocked,
    )

    try:
        zone = ZoneInfo(args.timezone)
    except ZoneInfoNotFoundError as exc:
        raise ValueError(f"unknown IANA timezone: {args.timezone}") from exc
    if args.end < args.start:
        raise ValueError("--end must be on or after --start")

    start = midnight(args.start, zone)
    end = midnight(args.end + timedelta(days=1), zone)
    if args.inactivity_days is not None:
        threshold = start - timedelta(days=args.inactivity_days)
    else:
        threshold = midnight(
            subtract_calendar_months(args.start, args.inactivity_months), zone
        )

    client = get_client(args.account)
    await client.connect()
    try:
        me = await client.get_me()
        if not me or me.bot:
            raise ValueError("an authorized personal Telegram session is required")
        expected = os.getenv("TELEGRAM_EXPECTED_USERNAME")
        if expected and expected.lstrip("@").casefold() != (me.username or "").casefold():
            raise ValueError("the configured Telegram session belongs to another account")

        dialogs, seen = [], set()
        for folder in (0, 1):
            async for dialog in client.iter_dialogs(folder=folder):
                person = dialog.entity
                if not isinstance(person, types.User) or person.id in seen:
                    continue
                seen.add(person.id)
                if person.id in (me.id, 777000):
                    continue
                if person.bot and not args.include_bots:
                    continue
                if args.population == "saved-contacts" and not person.contact:
                    continue
                if is_chat_blocked(person.id, person) or not is_chat_allowed(person.id, person):
                    continue
                if dialog.message and dialog.message.date and dialog.message.date < start:
                    continue
                dialogs.append(dialog)

        semaphore = asyncio.Semaphore(args.concurrency)
        records = await asyncio.gather(
            *(
                inspect_dialog(
                    client, dialog, args, start, end, threshold, zone, semaphore
                )
                for dialog in dialogs
            )
        )
        result = [record for record in records if record is not None]
        return sorted(
            result,
            key=lambda record: (record["first_message"]["timestamp"], record["chat_id"]),
        )
    finally:
        await client.disconnect()


def positive_int(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return number


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start", type=parse_date)
    parser.add_argument("--end", type=parse_date)
    parser.add_argument("--timezone", default="Europe/Moscow")
    threshold = parser.add_mutually_exclusive_group()
    threshold.add_argument("--inactivity-months", type=int, default=3)
    threshold.add_argument("--inactivity-days", type=int)
    parser.add_argument(
        "--population", choices=("direct-users", "saved-contacts"), default="direct-users"
    )
    parser.add_argument("--history-scope", choices=("window", "full"), default="window")
    parser.add_argument("--include-profile", action="store_true")
    parser.add_argument("--include-profile-photo", action="store_true")
    parser.add_argument("--include-bots", action="store_true")
    parser.add_argument("--account")
    parser.add_argument("--concurrency", type=positive_int, default=6)
    parser.add_argument("--self-test", action="store_true")
    return parser


def self_test() -> None:
    zone = ZoneInfo("Europe/Moscow")
    start = midnight(date(2026, 11, 27), zone)
    end = midnight(date(2026, 11, 30), zone)
    threshold = midnight(date(2026, 8, 27), zone)
    assert classify_contact(["outgoing"], None, threshold) == "first conversation"
    assert classify_contact(["incoming"], None, threshold) == "first conversation"
    assert classify_contact(["incoming", "outgoing"], threshold - timedelta(seconds=1), threshold) == "returning after inactivity"
    assert classify_contact(["outgoing"], threshold, threshold) is None
    assert classify_contact(["incoming"], threshold + timedelta(seconds=1), threshold) is None
    assert classify_contact([], None, threshold) is None
    assert jsonable(b"abc") == {"encoding": "base64", "value": "YWJj"}
    assert subtract_calendar_months(date(2024, 5, 31), 3) == date(2024, 2, 29)

    class FakeClient:
        def __init__(self):
            self.calls = 0

        def iter_messages(self, _peer, **_kwargs):
            self.calls += 1

            async def messages():
                for message in (
                    types.Message(id=3, peer_id=types.PeerUser(1), date=end - timedelta(hours=1), message="period", out=True),
                    types.Message(id=2, peer_id=types.PeerUser(1), date=threshold - timedelta(days=1), message="previous", out=False),
                    types.Message(id=1, peer_id=types.PeerUser(1), date=threshold - timedelta(days=2), message="older", out=True),
                ):
                    yield message

            return messages()

    client = FakeClient()
    period, previous, selected = asyncio.run(
        scan_history(client, object(), start, end, "window")
    )
    assert client.calls == 1
    assert [message.id for message in period] == [3]
    assert previous.id == 2
    assert [message.id for message in selected] == [3]


def main() -> int:
    args = build_parser().parse_args()
    if args.self_test:
        self_test()
        print("collector-self-test=ok")
        return 0
    if args.start is None or args.end is None:
        raise SystemExit("--start and --end are required")
    if args.inactivity_months is not None and args.inactivity_months < 0:
        raise SystemExit("--inactivity-months must be non-negative")
    if args.inactivity_days is not None and args.inactivity_days < 0:
        raise SystemExit("--inactivity-days must be non-negative")
    try:
        records = asyncio.run(collect(args))
    except FloodWaitError as exc:
        raise SystemExit(f"Telegram rate limit: retry after {exc.seconds}s") from exc
    except (ValueError, RuntimeError) as exc:
        raise SystemExit(str(exc)) from exc
    json.dump(records, sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

