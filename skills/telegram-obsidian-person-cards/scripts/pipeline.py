#!/usr/bin/env python3
"""Plan or atomically create Obsidian person candidates from Telegram records."""

from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import importlib.util
import json
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

from card_engine import (
    apply_records,
    plan_records,
    split_frontmatter,
    validate_template,
)
from profile_sync import apply_refresh

SKILL_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = SKILL_ROOT.parents[1]
DEFAULT_VAULT = Path("/mnt/82A23910A2390A65/OBSIDIAN/my-obsidian-vault")
DEFAULT_TEMPLATE = Path("obsidian_settings/Templates/Person ext template.md")
COLLECTOR = REPO_ROOT / "skills/telegram-reengaged-contacts/scripts/collect_history.py"


def load_collector():
    scripts_dir = str(COLLECTOR.parent)
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    spec = importlib.util.spec_from_file_location("telegram_reengaged_collect", COLLECTOR)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load collector: {COLLECTOR}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_records(args) -> list[dict]:
    if args.input_json:
        if args.input_json == "-":
            records = json.load(sys.stdin)
        else:
            with Path(args.input_json).open(encoding="utf-8") as source:
                records = json.load(source)
        if not isinstance(records, list) or any(not isinstance(item, dict) for item in records):
            raise ValueError("input must be a JSON array of objects")
        return records
    if not args.start or not args.end:
        raise ValueError("--start and --end are required without --input-json")
    collector = load_collector()
    start = collector.parse_date(args.start)
    end = collector.parse_date(args.end)
    collector_args = SimpleNamespace(
        start=start,
        end=end,
        timezone=args.timezone,
        inactivity_months=args.inactivity_months,
        inactivity_days=None,
        population="direct-users",
        history_scope="window",
        include_profile=True,
        include_profile_photo=True,
        include_bots=False,
        account=args.account,
        concurrency=args.concurrency,
    )
    return asyncio.run(collector.collect(collector_args))


def run(args) -> dict:
    records = load_records(args)
    vault = args.vault.resolve()
    template = args.template
    if not template.is_absolute():
        template = vault / template
    if args.mode == "apply":
        receipt = apply_records(
            records,
            vault,
            template,
            args.include_transcript,
            args.max_candidates,
        )
        created_ids = {int(item["chat_id"]) for item in receipt.get("created", [])}
        if not receipt.get("blocked") and created_ids:
            created_records = [
                record for record in records if int(record["chat_id"]) in created_ids
            ]
            receipt["profile_sync"] = apply_refresh(
                created_records, vault, args.include_transcript
            )
        return receipt
    if args.mode == "refresh":
        return apply_refresh(records, vault, args.include_transcript)
    receipt, _ = plan_records(records, vault, template, args.include_transcript)
    if len(receipt["would_create"]) > args.max_candidates:
        receipt["blocked"] = (
            f"max_candidates_exceeded:{len(receipt['would_create'])}>{args.max_candidates}"
        )
    return receipt


def fixture_record(chat_id, name, classification, *, username=None, profile_error=None):
    first = "2026-11-27T10:00:00+03:00"
    previous = None if classification == "first conversation" else "2026-08-01T09:00:00+03:00"
    entity = {
        "_": "User",
        "id": chat_id,
        "first_name": name.split()[0],
        "last_name": " ".join(name.split()[1:]) or None,
        "username": username,
        "usernames": [],
        "phone": None,
        "verified": False,
        "premium": True,
        "status": {"_": "UserStatusRecently"},
        "emoji_status": {"_": "EmojiStatus", "document_id": 987654321},
        "photo": {"_": "UserProfilePhoto", "photo_id": 123456789, "has_video": False},
    }
    message = {
        "id": chat_id * 10,
        "timestamp": first,
        "direction": "outgoing",
        "attributes": {
            "_": "Message",
            "id": chat_id * 10,
            "message": "api_key=SECRET-VALUE\nРаботаю в Example Corp",
            "out": True,
            "fwd_from": None,
            "media": None,
        },
    }
    photo_bytes = b"\xff\xd8\xff\xd9"
    return {
        "chat_id": chat_id,
        "name": name,
        "username": username,
        "classification": classification,
        "window": {"account": "default"},
        "first_message": message,
        "previous_message": (
            {
                "id": chat_id * 10 - 1,
                "timestamp": previous,
                "direction": "incoming",
                "attributes": {"_": "Message", "message": "old", "out": False},
            }
            if previous
            else None
        ),
        "telegram_profile": {
            "full_user": {
                "about": "Python consultant https://example.net/profile",
                "personal_channel_id": 1632569361,
                "personal_channel_message": 2859,
                "common_chats_count": 1,
            },
            "chats": [
                {"id": 999, "title": "Wrong channel", "username": "wrong"},
                {
                    "id": 1632569361,
                    "title": "Tech Priestess",
                    "username": "tech_priestess",
                    "participants_count": 15175,
                    "verified": False,
                    "photo": {"photo_id": 444},
                },
            ],
        },
        "profile_error": profile_error,
        "profile_photo": {
            "photo_id": 123456789,
            "mime_type": "image/jpeg",
            "size": len(photo_bytes),
            "sha256": hashlib.sha256(photo_bytes).hexdigest(),
            "data_base64": base64.b64encode(photo_bytes).decode("ascii"),
        },
        "profile_photo_error": None,
        "dialog": {"entity": entity},
        "messages": [message],
    }


def self_test() -> None:
    template = """---
type: person
aliases: []
full_name:
first_name:
last_name:
birthday:
email:
phone:
social: {twitter: null, linkedin: null, telegram: null}
location:
company:
title:
tags: [person]
created:
modified:
---
# {{title}}
## 👤 Основная информация
- **Полное имя:** {{full_name}}
## 📇 Контакты & Профили
- Telegram: {{social.telegram}}
## 📝 Заметки / Описание
-
## 📅 Встречи и взаимодействия
```dataview
TABLE date AS "Дата", summary AS "Что произошло"
FROM "Meetings"
WHERE contains(attendees, this.file.link)
```
"""
    validate_template(template)
    for broken in (
        template.replace('summary AS "Что произошло"', "summary AS Что произошло"),
        template.replace("this.file.link", "[[Persons/NewCandidates/Alice]]"),
    ):
        try:
            validate_template(broken)
        except ValueError:
            pass
        else:
            raise AssertionError("broken Dataview query passed validation")
    with tempfile.TemporaryDirectory() as temp_raw:
        vault = Path(temp_raw)
        persons = vault / "Persons"
        candidates = persons / "NewCandidates"
        templates = vault / "obsidian_settings/Templates"
        candidates.mkdir(parents=True)
        templates.mkdir(parents=True)
        template_path = templates / "Person ext template.md"
        template_path.write_text(template, encoding="utf-8")
        (persons / "Existing.md").write_text(
            "---\ntype: person\nfull_name: Existing\ntelegram_id: 100\ntags: [person]\n---\n",
            encoding="utf-8",
        )
        (persons / "Same Name.md").write_text(
            "---\ntype: person\nfull_name: Same Name\ntags: [person]\n---\n",
            encoding="utf-8",
        )
        records = [
            fixture_record(1, "Outgoing New", "first conversation", username="outgoing_new"),
            fixture_record(2, "Returning Person", "returning after inactivity", username="returning"),
            fixture_record(100, "Existing", "first conversation", username="existing"),
            fixture_record(3, "Same Name", "first conversation", username="different"),
            fixture_record(5, "Twin Name", "first conversation", username="twin_one"),
            fixture_record(6, "Twin Name", "first conversation", username="twin_two"),
            fixture_record(4, "Incomplete", "first conversation", profile_error="TimeoutError"),
        ]
        plan, prepared = plan_records(records, vault, template_path, False)
        assert len(plan["would_create"]) == 2
        assert len(plan["skipped_existing"]) == 1
        assert len(plan["ambiguous"]) == 3
        assert len(plan["incomplete"]) == 1
        assert all("SECRET-VALUE" not in card.content for card in prepared)
        for card in prepared:
            card_yaml, _ = split_frontmatter(card.content)
            assert card_yaml.get("company") is None
            expected_chat_url = f"https://web.telegram.org/a/#{card.chat_id}"
            assert card_yaml.get("telegram_chat_url") == expected_chat_url
            assert f"[Открыть Telegram-диалог]({expected_chat_url})" in card.content
            assert f"tg://openmessage?user_id={card.chat_id}&message_id=" in card.content
            channel = card_yaml.get("telegram_personal_channel") or {}
            assert channel.get("id") == 1632569361
            assert channel.get("marked_id") == -1001632569361
            assert channel.get("web_url") == "https://web.telegram.org/a/#-1001632569361"
            assert channel.get("public_url") == "https://t.me/tech_priestess"
            assert channel.get("profile_message_url") == "https://t.me/tech_priestess/2859"
            assert channel.get("title") == "Tech Priestess"
            assert channel.get("subscribers") == 15175
            assert "Wrong channel" not in card.content
            assert any(
                link.get("url") == "https://example.net/profile"
                and link.get("type") == "website"
                for link in card_yaml.get("links") or []
            )
            if card.classification == "returning after inactivity":
                assert card_yaml.get("first_contact") is None
                assert card_yaml.get("reengaged_at")
        complete_records = records[:-1]
        applied = apply_records(complete_records, vault, template_path, False, 10)
        assert len(applied["created"]) == 2
        manual_path = candidates / "Outgoing New.md"
        manual_path.write_text(
            manual_path.read_text(encoding="utf-8") + "\nMANUAL TEXT MUST SURVIVE\n",
            encoding="utf-8",
        )
        refreshed = apply_refresh(complete_records, vault, False)
        assert len(refreshed["refreshed"]) == 2
        assert len(refreshed["history_events"]) == 2
        assert len(refreshed["photos_written"]) == 2
        assert "MANUAL TEXT MUST SURVIVE" in manual_path.read_text(encoding="utf-8")
        history_path = vault / "Telegram/ProfileHistory/1.jsonl"
        initial_history = history_path.read_text(encoding="utf-8")
        refreshed_again = apply_refresh(complete_records, vault, False)
        assert not refreshed_again["history_events"]
        assert not refreshed_again["photos_written"]
        assert history_path.read_text(encoding="utf-8") == initial_history
        repeated = apply_records(complete_records, vault, template_path, False, 10)
        assert not repeated["created"]
        assert len(repeated["skipped_existing"]) >= 3
        assert len(list(candidates.glob("*.md"))) == 2
    print("person-cards-self-test=ok")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--start")
    parser.add_argument("--end")
    parser.add_argument("--timezone", default="Europe/Moscow")
    parser.add_argument("--inactivity-months", type=int, default=3)
    parser.add_argument("--account")
    parser.add_argument("--concurrency", type=int, default=3)
    parser.add_argument("--input-json", help="collector JSON array path, or - for stdin")
    parser.add_argument("--vault", type=Path, default=DEFAULT_VAULT)
    parser.add_argument("--template", type=Path, default=DEFAULT_TEMPLATE)
    parser.add_argument("--mode", choices=("plan", "apply", "refresh"), default="plan")
    parser.add_argument("--include-transcript", action="store_true")
    parser.add_argument("--max-candidates", type=int, default=20)
    parser.add_argument("--self-test", action="store_true")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    if args.self_test:
        self_test()
        return 0
    try:
        receipt = run(args)
    except Exception as exc:  # noqa: BLE001 - CLI boundary returns a fatal receipt.
        receipt = {"fatal": {"type": type(exc).__name__, "reason": str(exc)}}
        print(json.dumps(receipt, ensure_ascii=False, indent=2))
        return 1
    print(json.dumps(receipt, ensure_ascii=False, indent=2))
    return 0 if not receipt.get("blocked") and not receipt.get("invalid") else 2


if __name__ == "__main__":
    raise SystemExit(main())

