#!/usr/bin/env python3
"""Refresh managed Telegram fields, append profile history, and store photos."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import tempfile
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

import yaml
from card_engine import (
    VaultLock,
    extract_candidate,
    normalize_text,
    provenance_block,
    split_frontmatter,
    validate_card,
)


@dataclass(frozen=True)
class PreparedRefresh:
    path: Path
    chat_id: int
    name: str
    content: str
    history_path: Path
    history_events: tuple[dict[str, Any], ...]
    photo_path: Path | None
    photo_bytes: bytes | None


def _candidate_notes(vault: Path) -> dict[int, Path]:
    result = {}
    root = vault / "Persons/NewCandidates"
    for path in root.glob("*.md") if root.is_dir() else []:
        try:
            data, _ = split_frontmatter(path.read_text(encoding="utf-8"))
            telegram_id = data.get("telegram_id")
            if telegram_id is not None and data.get("review_state") in (
                None,
                "pending",
                "name-review",
            ):
                result[int(telegram_id)] = path
        except (OSError, TypeError, ValueError, yaml.YAMLError):
            continue
    return result


def _snapshot(candidate: dict[str, Any]) -> dict[str, Any]:
    channel = candidate.get("personal_channel") or {}
    profile = candidate["yaml"].get("telegram_profile") or {}
    usernames = candidate["yaml"].get("telegram_usernames") or {}
    return {
        "username.current": usernames.get("current"),
        "username.additional": usernames.get("additional") or [],
        "channel.id": channel.get("id"),
        "channel.title": channel.get("title"),
        "channel.username": channel.get("username"),
        "channel.subscribers": channel.get("subscribers"),
        "bio": candidate.get("about") or None,
        "photo_id": profile.get("photo_id"),
    }


def _history_state(path: Path) -> dict[str, Any]:
    state = {}
    if not path.is_file():
        return state
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        event = json.loads(line)
        state[event["field"]] = event.get("new")
    return state


def _history_events(candidate: dict[str, Any], path: Path, observed_at: str):
    previous = _history_state(path)
    events = []
    for field, value in _snapshot(candidate).items():
        if value is None:
            continue
        if previous.get(field) != value:
            events.append(
                {
                    "observed_at": observed_at,
                    "field": field,
                    "old": previous.get(field),
                    "new": value,
                }
            )
    return events


def _profile_photo(record: dict[str, Any], vault: Path):
    photo = record.get("profile_photo") or {}
    if not photo:
        return None, None
    raw = base64.b64decode(photo.get("data_base64") or "", validate=True)
    if not raw.startswith(b"\xff\xd8"):
        raise ValueError("profile photo is not JPEG")
    if len(raw) != photo.get("size"):
        raise ValueError("profile photo size mismatch")
    if hashlib.sha256(raw).hexdigest() != photo.get("sha256"):
        raise ValueError("profile photo hash mismatch")
    photo_id = photo.get("photo_id")
    if not photo_id:
        raise ValueError("profile photo has no photo_id")
    relative = Path(
        f"attachments/persons/telegram/{record['chat_id']}/{photo_id}.jpg"
    )
    return vault / relative, raw


def _refresh_content(
    existing: str,
    candidate: dict[str, Any],
    history_relative: Path,
    photo_relative: Path | None,
    include_transcript: bool,
) -> str:
    data, body = split_frontmatter(existing)
    managed = (
        "telegram_id",
        "telegram_chat_url",
        "telegram_usernames",
        "telegram_profile",
        "telegram_personal_channel",
        "links",
        "telegram_contact_type",
        "first_contact",
        "reengaged_at",
        "previous_contact",
        "source_account",
        "telegram_display_name",
        "name_transliteration",
        "name_ru_candidates",
    )
    for key in managed:
        data[key] = candidate["yaml"].get(key)
    data["telegram_history_file"] = history_relative.as_posix()
    data["telegram_profile_photo"] = (
        photo_relative.as_posix() if photo_relative else None
    )
    data["aliases"] = list(
        dict.fromkeys([*(data.get("aliases") or []), *candidate["yaml"].get("aliases", [])])
    )
    proposal = candidate["yaml"].get("name_transliteration") or {}
    source_name = candidate["yaml"].get("telegram_display_name")
    old_full_name = data.get("full_name")
    if proposal.get("confidence") == "high" and (
        not old_full_name
        or normalize_text(old_full_name) == normalize_text(source_name)
        or data.get("review_state") == "name-review"
    ):
        data["full_name"] = candidate["yaml"]["full_name"]
        data["first_name"] = candidate["yaml"]["first_name"]
        data["last_name"] = candidate["yaml"]["last_name"]
        data["review_state"] = "pending"
        body = re.sub(
            r"^# .+$",
            "# " + candidate["yaml"]["full_name"],
            body,
            count=1,
            flags=re.MULTILINE,
        )
        body = re.sub(
            r"^- \*\*Полное имя:\*\*.*$",
            f"- **Полное имя:** {candidate['yaml']['full_name']}",
            body,
            count=1,
            flags=re.MULTILINE,
        )
        body = re.sub(
            r"^- \*\*Имя / Фамилия:\*\*.*$",
            f"- **Имя / Фамилия:** {candidate['yaml']['first_name']} {candidate['yaml']['last_name'] or ''}".rstrip(),
            body,
            count=1,
            flags=re.MULTILINE,
        )
    elif proposal and data.get("review_state") in (None, "pending"):
        data["review_state"] = "name-review"
    for key in ("birthday", "email", "phone", "location", "company", "title"):
        if not data.get(key) and candidate["yaml"].get(key):
            data[key] = candidate["yaml"][key]
    social = data.get("social") or {}
    if not isinstance(social, dict):
        social = {}
    social["telegram"] = candidate["yaml"]["social"]["telegram"]
    data["social"] = social
    data["modified"] = date.today().isoformat()
    data.setdefault("review_state", candidate["yaml"].get("review_state", "pending"))

    block = provenance_block(candidate, include_transcript)
    pattern = re.compile(
        r"### Telegram provenance.*?(?=## 📅 Встречи и взаимодействия)",
        re.DOTALL,
    )
    if pattern.search(body):
        body = pattern.sub(block + "\n", body, count=1)
    else:
        marker = "## 📅 Встречи и взаимодействия"
        body = body.replace(marker, block + "\n\n" + marker, 1)
    result = (
        "---\n"
        + yaml.safe_dump(data, allow_unicode=True, sort_keys=False)
        + "---\n\n"
        + body.lstrip("\n")
    )
    validate_card(result)
    return result


def plan_refresh(
    records: list[dict[str, Any]],
    vault: Path,
    include_transcript: bool,
) -> tuple[dict[str, Any], list[PreparedRefresh]]:
    notes = _candidate_notes(vault)
    receipt = {
        "would_refresh": [],
        "refreshed": [],
        "history_events": [],
        "photos_written": [],
        "skipped": [],
        "invalid": [],
    }
    prepared = []
    observed_at = datetime.now().astimezone().isoformat(timespec="seconds")
    for record in records:
        chat_id = int(record["chat_id"])
        path = notes.get(chat_id)
        if path is None:
            receipt["skipped"].append(
                {"chat_id": chat_id, "reason": "pending_candidate_not_found"}
            )
            continue
        try:
            candidate = extract_candidate(record, date.today().isoformat())
            history_relative = Path(f"Telegram/ProfileHistory/{chat_id}.jsonl")
            history_path = vault / history_relative
            events = _history_events(candidate, history_path, observed_at)
            photo_path, photo_bytes = _profile_photo(record, vault)
            photo_relative = photo_path.relative_to(vault) if photo_path else None
            existing = path.read_text(encoding="utf-8")
            content = _refresh_content(
                existing,
                candidate,
                history_relative,
                photo_relative,
                include_transcript,
            )
            changed = content != existing
            photo_missing = bool(photo_path and not photo_path.exists())
            if not changed and not events and not photo_missing:
                receipt["skipped"].append(
                    {"chat_id": chat_id, "reason": "no_profile_changes"}
                )
                continue
            prepared.append(
                PreparedRefresh(
                    path=path,
                    chat_id=chat_id,
                    name=candidate["name"],
                    content=content,
                    history_path=history_path,
                    history_events=tuple(events),
                    photo_path=photo_path,
                    photo_bytes=photo_bytes,
                )
            )
            receipt["would_refresh"].append(
                {
                    "chat_id": chat_id,
                    "name": candidate["name"],
                    "path": str(path),
                    "history_events": len(events),
                    "photo_missing": photo_missing,
                }
            )
        except (OSError, TypeError, ValueError, yaml.YAMLError) as exc:
            receipt["invalid"].append(
                {"chat_id": chat_id, "reason": f"{type(exc).__name__}: {exc}"}
            )
    return receipt, prepared


def apply_refresh(
    records: list[dict[str, Any]],
    vault: Path,
    include_transcript: bool,
) -> dict[str, Any]:
    lock_path = vault / "Persons/.telegram-obsidian-person-cards.lock"
    with VaultLock(lock_path):
        receipt, prepared = plan_refresh(records, vault, include_transcript)
        if receipt["invalid"]:
            receipt["blocked"] = "invalid_refresh"
            return receipt
        originals: dict[Path, str] = {}
        history_sizes: dict[Path, int] = {}
        created_photos: list[Path] = []
        try:
            for item in prepared:
                originals[item.path] = item.path.read_text(encoding="utf-8")
                item.history_path.parent.mkdir(parents=True, exist_ok=True)
                history_sizes[item.history_path] = (
                    item.history_path.stat().st_size if item.history_path.exists() else 0
                )
                if item.history_events:
                    with item.history_path.open("a", encoding="utf-8") as history:
                        for event in item.history_events:
                            history.write(json.dumps(event, ensure_ascii=False) + "\n")
                    os.chmod(item.history_path, 0o600)
                    receipt["history_events"].append(
                        {"chat_id": item.chat_id, "count": len(item.history_events)}
                    )
                if item.photo_path and item.photo_bytes and not item.photo_path.exists():
                    item.photo_path.parent.mkdir(parents=True, exist_ok=True)
                    fd = os.open(
                        item.photo_path,
                        os.O_CREAT | os.O_EXCL | os.O_WRONLY,
                        0o600,
                    )
                    try:
                        os.write(fd, item.photo_bytes)
                    finally:
                        os.close(fd)
                    created_photos.append(item.photo_path)
                    receipt["photos_written"].append(
                        {"chat_id": item.chat_id, "path": str(item.photo_path)}
                    )
                with tempfile.NamedTemporaryFile(
                    mode="w",
                    encoding="utf-8",
                    dir=item.path.parent,
                    prefix=f".{item.path.stem}.",
                    suffix=".tmp",
                    delete=False,
                ) as temporary:
                    temporary.write(item.content)
                    temporary_path = Path(temporary.name)
                os.chmod(temporary_path, 0o600)
                os.replace(temporary_path, item.path)
                receipt["refreshed"].append(
                    {"chat_id": item.chat_id, "name": item.name, "path": str(item.path)}
                )
        except Exception:
            for path, original in originals.items():
                path.write_text(original, encoding="utf-8")
                os.chmod(path, 0o600)
            for path, size in history_sizes.items():
                if path.exists():
                    with path.open("r+b") as history:
                        history.truncate(size)
                    if size == 0:
                        path.unlink(missing_ok=True)
            for path in created_photos:
                path.unlink(missing_ok=True)
            raise
    return receipt

