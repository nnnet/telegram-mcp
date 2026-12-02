#!/usr/bin/env python3
"""Pure Obsidian identity, extraction, rendering, validation, and apply engine."""

from __future__ import annotations

import copy
import json
import os
import re
import tempfile
import unicodedata
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml
from transliterate_name import suggest_russian_name

EMAIL_RE = re.compile(r"(?<![\w.+-])[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}(?!\w)")
PHONE_RE = re.compile(r"(?:\+\d[\d ()-]{7,19}\d)")
URL_RE = re.compile(r"https?://[^\s<>\"\[\]()]+", re.IGNORECASE)
TELEGRAM_RE = re.compile(r"(?:https?://(?:www\.)?t\.me/|@)([\w]+)/*", re.IGNORECASE)
SECRET_LINE_RE = re.compile(
    r"(?im)^.*(?:парол[ья]|(?:login|pass(?:word)?|secret|api[_ -]?key)\s*[:=]|"
    r"код\s+(?:подтверждения|входа)|seed phrase|recovery phrase).*$"
)
CREDENTIAL_RE = re.compile(
    r"(?:\b\d{7,12}:[A-Za-z0-9_-]{25,}\b|"
    r"\b(?:ghp_|github_pat_|sk-)[A-Za-z0-9_-]{15,}|"
    r"(?<=[?&])[^\s<>]*(?:token|key|password|signature|auth)=[^\s<>]+)",
    re.IGNORECASE,
)
TOPICS = {
    "разработка": r"\b(?:python|javascript|typescript|github|docker|разработ\w+|программирован\w+)\b",
    "ии": r"\b(?:chatgpt|openai|нейросет\w*|искусственн\w+ интеллект\w*|агент\w+\s+ии)\b",
    "образование": r"\b(?:обучени\w+|курс\w*|ментор\w*|университет\w+|лекци\w+)\b",
    "бизнес": r"\b(?:стартап\w*|консалтинг\w*|бизнес\w*|предпринимател\w*)\b",
    "финансы": r"\b(?:инвестиц\w+|трейдинг\w*|финанс\w+|polymarket)\b",
    "маркетинг": r"\b(?:smm|маркетинг\w*|реклам\w+)\b",
    "мероприятия": r"\b(?:конференци\w+|митап\w*|нетворкинг\w*|хакатон\w*)\b",
    "партнёрство": r"\b(?:сотрудничеств\w*|партн[её]рств\w*|коллабораци\w*)\b",
}
SELF_FACTS = {
    "location": r"(?:^|[.!?\n]\s*)(?:я\s+)?(?:живу|нахожусь|сейчас живу)\s+в\s+([^,;.!?\n]{2,65})",
    "company": r"(?:^|[.!?\n]\s*)(?:я\s+)?(?:работаю|тружусь)\s+в\s+([^,;.!?\n]{2,85})",
    "title": r"(?:^|[.!?\n]\s*)(?:я\s+)?работаю\s+([^,;.!?\n]{2,65}?)(?=\s+в\s|[,;.!?\n]|$)",
}
PROPOSAL_RE = re.compile(
    r"давай(?:те)?|могу|предлагаю|смогу|созвон\w*|встрет\w*|пришл\w*|отправ\w*",
    re.IGNORECASE,
)
ACCEPT_RE = re.compile(
    r"^(?:да[,!.\s]+)?(?:договорились|подтверждаю|мне подходит|соглас[её]н|"
    r"согласна|подходит|да,? подходит)(?:\b|$)",
    re.IGNORECASE,
)
NEGATIVE_RE = re.compile(r"\b(?:не|нет|отмен\w*|вместо|но)\b", re.IGNORECASE)


@dataclass(frozen=True)
class ExistingPerson:
    path: Path
    telegram_id: str | None
    usernames: frozenset[str]
    phones: frozenset[str]
    emails: frozenset[str]
    names: frozenset[str]


@dataclass(frozen=True)
class PreparedCard:
    chat_id: int
    name: str
    classification: str
    filename: str
    content: str


def safe_text(value: Any) -> str:
    text = str(value or "")
    return CREDENTIAL_RE.sub(
        "[скрыто]", SECRET_LINE_RE.sub("[скрыто: данные для входа]", text)
    )


def normalize_text(value: Any) -> str:
    text = unicodedata.normalize("NFKC", str(value or "")).casefold()
    text = re.sub(r"[^\w]+", " ", text, flags=re.UNICODE)
    return " ".join(text.split())


def normalize_username(value: Any) -> str:
    text = str(value or "").strip()
    match = TELEGRAM_RE.fullmatch(text)
    if match:
        text = match.group(1)
    return unicodedata.normalize("NFKC", text).casefold().lstrip("@").strip()


def normalize_phone(value: Any) -> str:
    return "".join(re.findall(r"\d", str(value or "")))


def normalize_email(value: Any) -> str:
    return str(value or "").strip().casefold()


def filename_for(name: str, chat_id: int) -> str:
    stem = re.sub(r'[<>:"/\\|?*\[\]#^\x00-\x1f]', " ", name)
    stem = " ".join(stem.split())[:105].strip(". ")
    return (stem or f"Telegram {chat_id}") + ".md"


def split_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    parts = text.split("---", 2)
    if len(parts) < 3 or parts[0].strip():
        raise ValueError("markdown has no leading YAML frontmatter")
    data = yaml.safe_load(parts[1]) or {}
    if not isinstance(data, dict):
        raise TypeError("YAML frontmatter is not an object")
    return data, parts[2].lstrip("\n")


def _values(value: Any) -> list[Any]:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def index_persons(persons_dir: Path) -> tuple[list[ExistingPerson], list[dict[str, str]]]:
    entries: list[ExistingPerson] = []
    warnings: list[dict[str, str]] = []
    if not persons_dir.is_dir():
        return entries, [{"path": str(persons_dir), "reason": "Persons directory missing"}]
    for path in sorted(persons_dir.rglob("*.md")):
        names = {normalize_text(path.stem)}
        telegram_id = None
        usernames: set[str] = set()
        phones: set[str] = set()
        emails: set[str] = set()
        try:
            data, _ = split_frontmatter(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeError, TypeError, ValueError, yaml.YAMLError) as exc:
            warnings.append({"path": str(path), "reason": type(exc).__name__})
        else:
            if data.get("telegram_id") is not None:
                telegram_id = str(data["telegram_id"])
            names.add(normalize_text(data.get("full_name")))
            for alias in _values(data.get("aliases")):
                if isinstance(alias, str) and alias.strip().startswith("@"): 
                    usernames.add(normalize_username(alias))
                else:
                    names.add(normalize_text(alias))
            social = data.get("social") or {}
            if isinstance(social, dict) and social.get("telegram"):
                usernames.add(normalize_username(social["telegram"]))
            phone = normalize_phone(data.get("phone"))
            email = normalize_email(data.get("email"))
            if phone:
                phones.add(phone)
            if email:
                emails.add(email)
        entries.append(
            ExistingPerson(
                path=path,
                telegram_id=telegram_id,
                usernames=frozenset(filter(None, usernames)),
                phones=frozenset(filter(None, phones)),
                emails=frozenset(filter(None, emails)),
                names=frozenset(filter(None, names)),
            )
        )
    return entries, warnings


def _entity(record: dict[str, Any]) -> dict[str, Any]:
    entity = ((record.get("dialog") or {}).get("entity") or {})
    return entity if isinstance(entity, dict) else {}


def _full_user(record: dict[str, Any]) -> dict[str, Any]:
    profile = record.get("telegram_profile") or {}
    full_user = profile.get("full_user") if isinstance(profile, dict) else None
    return full_user if isinstance(full_user, dict) else {}


def _personal_channel(record: dict[str, Any], observed_at: str) -> dict[str, Any] | None:
    profile = record.get("telegram_profile") or {}
    full = _full_user(record)
    channel_id = full.get("personal_channel_id")
    if not channel_id or not isinstance(profile, dict):
        return None
    channel = next(
        (
            item
            for item in profile.get("chats") or []
            if isinstance(item, dict) and item.get("id") == channel_id
        ),
        {},
    )
    username = channel.get("username")
    message_id = full.get("personal_channel_message")
    marked_id = -(10**12 + int(channel_id))
    public_url = f"https://t.me/{username}" if username else None
    if username and message_id:
        post_url = f"https://t.me/{username}/{message_id}"
    elif message_id:
        post_url = f"https://t.me/c/{channel_id}/{message_id}"
    else:
        post_url = None
    photo = channel.get("photo") or {}
    return {
        "id": int(channel_id),
        "marked_id": marked_id,
        "title": channel.get("title"),
        "username": username,
        "subscribers": channel.get("participants_count"),
        "verified": bool(channel.get("verified", False)),
        "web_url": f"https://web.telegram.org/a/#{marked_id}",
        "public_url": public_url,
        "profile_message_id": message_id,
        "profile_message_url": post_url,
        "photo_id": photo.get("photo_id") if isinstance(photo, dict) else None,
        "observed_at": observed_at,
    }


def _link_type(url: str) -> str:
    host = (urlsplit(url).hostname or "").casefold().removeprefix("www.")
    known = {
        "scholar.google.com": "academic_profile",
        "orcid.org": "academic_profile",
        "researchgate.net": "academic_profile",
        "github.com": "code_profile",
        "linkedin.com": "social",
        "x.com": "social",
        "twitter.com": "social",
        "instagram.com": "social",
        "facebook.com": "social",
        "vk.com": "social",
        "youtube.com": "media",
        "youtu.be": "media",
        "rutube.ru": "media",
        "dzen.ru": "media",
        "t.me": "telegram",
    }
    return known.get(host, "website")


def _message_rows(record: dict[str, Any]) -> list[dict[str, Any]]:
    result = []
    for message in record.get("messages") or []:
        attrs = message.get("attributes") or {}
        result.append(
            {
                "id": message.get("id"),
                "timestamp": message.get("timestamp"),
                "direction": message.get("direction"),
                "text": safe_text(attrs.get("message")),
                "forwarded": bool(attrs.get("fwd_from")),
                "reply_to": attrs.get("reply_to"),
                "media": (attrs.get("media") or {}).get("_")
                if isinstance(attrs.get("media"), dict)
                else None,
            }
        )
    return result


def _usernames(entity: dict[str, Any]) -> list[str]:
    values = [entity.get("username")]
    for item in entity.get("usernames") or []:
        if isinstance(item, dict) and item.get("active", True):
            values.append(item.get("username"))
    return list(dict.fromkeys(filter(None, (normalize_username(value) for value in values))))


def _safe_links(text: str) -> list[str]:
    links = []
    for link in URL_RE.findall(text):
        link = link.rstrip(".,;:!?")
        parsed = urlsplit(link)
        if (
            parsed.hostname
            and not parsed.username
            and not parsed.password
            and not re.search(
                r"(?:token|key|password|signature|auth)=",
                parsed.query,
                re.IGNORECASE,
            )
        ):
            links.append(link)
    return list(dict.fromkeys(links))


def extract_candidate(record: dict[str, Any], created: str) -> dict[str, Any]:
    entity = _entity(record)
    full = _full_user(record)
    rows = _message_rows(record)
    incoming = [row for row in rows if row["direction"] == "incoming" and not row["forwarded"]]
    first_name = entity.get("first_name")
    last_name = entity.get("last_name")
    usernames = _usernames(entity)
    display_name = " ".join(filter(None, (first_name, last_name))).strip()
    source_name = display_name or str(record.get("name") or "").strip()
    source_name = source_name or (
        f"@{usernames[0]}" if usernames else f"Telegram {record['chat_id']}"
    )
    name_proposal = suggest_russian_name(source_name, first_name, last_name)
    name = source_name
    russian_first = first_name
    russian_last = last_name
    if name_proposal and name_proposal["confidence"] == "high":
        name = name_proposal["value"]
        russian_parts = name.split(maxsplit=1)
        russian_first = russian_parts[0]
        russian_last = russian_parts[1] if len(russian_parts) > 1 else None

    about = safe_text(full.get("about"))
    business_intro = full.get("business_intro") or {}
    business_text = safe_text(
        business_intro.get("description") if isinstance(business_intro, dict) else None
    )
    source_texts = [(about, "Telegram profile"), (business_text, "Telegram business profile")]
    source_texts.extend((row["text"], f"message {row['id']}") for row in incoming)

    facts: dict[str, dict[str, str]] = {}
    links: dict[str, str] = {}
    tags = {"person", "telegram", "candidate"}
    for body, source in source_texts:
        if not body:
            continue
        for field, pattern in SELF_FACTS.items():
            match = re.search(pattern, body, re.IGNORECASE)
            if match:
                value = match.group(1).strip()
                if field != "title" or not re.match(r"^(?:в|из|на|над|по|с)\b", value, re.IGNORECASE):
                    facts.setdefault(field, {}).setdefault(value, source)
        for line in body.splitlines():
            if source.startswith("Telegram") or re.search(
                r"(?:мо[йя]|почта|e-?mail|пиши(?:те)? на)", line, re.IGNORECASE
            ):
                for match in EMAIL_RE.finditer(line):
                    facts.setdefault("email", {}).setdefault(match.group(0), source)
            if source.startswith("Telegram") or re.search(
                r"(?:мо[йя]|телефон|номер|звони(?:те)?)", line, re.IGNORECASE
            ):
                for match in PHONE_RE.finditer(line):
                    facts.setdefault("phone", {}).setdefault(match.group(0), source)
        for link in _safe_links(body):
            links.setdefault(link, source)
        tags.update(re.findall(r"(?<!\w)#([\w/-]{2,50})", body.casefold()))
        tags.update(f"тема/{topic}" for topic, pattern in TOPICS.items() if re.search(pattern, body, re.IGNORECASE))

    phone = normalize_phone(entity.get("phone"))
    phone_value = "+" + phone if phone else _single_value(facts.get("phone"))
    email_value = _single_value(facts.get("email"))
    birthday = None
    raw_birthday = full.get("birthday")
    if isinstance(raw_birthday, dict) and raw_birthday.get("day") and raw_birthday.get("month"):
        if raw_birthday.get("year"):
            birthday = f"{raw_birthday['year']:04d}-{raw_birthday['month']:02d}-{raw_birthday['day']:02d}"
        else:
            birthday = f"{raw_birthday['day']:02d}.{raw_birthday['month']:02d} (год не указан)"

    business_location = full.get("business_location") or {}
    location = _single_value(facts.get("location"))
    if not location and isinstance(business_location, dict):
        location = business_location.get("address")

    classification = record.get("classification")
    tags.add("новый-контакт" if classification == "first conversation" else "возобновлённый-контакт")
    first_at = ((record.get("first_message") or {}).get("timestamp"))
    previous_at = ((record.get("previous_message") or {}).get("timestamp"))
    aliases = [f"@{username}" for username in usernames]
    if normalize_text(source_name) != normalize_text(name):
        aliases.append(source_name)
    if record.get("name") and normalize_text(record["name"]) != normalize_text(name):
        aliases.append(str(record["name"]))

    telegram_chat_url = f"https://web.telegram.org/a/#{record['chat_id']}"
    personal_channel = _personal_channel(record, created)
    entity_photo = entity.get("photo") or {}
    entity_status = entity.get("status") or {}
    emoji_status = entity.get("emoji_status") or {}
    generic_links = [
        {"type": _link_type(url), "url": url, "source": source}
        for url, source in links.items()
    ]
    if personal_channel:
        for label, url in (
            ("personal_channel_web", personal_channel.get("web_url")),
            ("personal_channel_public", personal_channel.get("public_url")),
            ("personal_channel_post", personal_channel.get("profile_message_url")),
        ):
            if url:
                generic_links.append(
                    {"type": "telegram", "label": label, "url": url, "source": "Telegram profile"}
                )
    social = {
        "twitter": next((link for link in links if (urlsplit(link).hostname or "").casefold() in {"x.com", "twitter.com", "www.x.com", "www.twitter.com"}), None),
        "linkedin": next((link for link in links if (urlsplit(link).hostname or "").casefold().endswith("linkedin.com")), None),
        "telegram": f"https://t.me/{usernames[0]}" if usernames else telegram_chat_url,
    }
    yaml_data = {
        "type": "person",
        "aliases": list(dict.fromkeys(aliases)),
        "full_name": name,
        "first_name": russian_first,
        "last_name": russian_last,
        "birthday": birthday,
        "email": email_value,
        "phone": phone_value,
        "social": social,
        "location": location,
        "company": _single_value(facts.get("company")),
        "title": _single_value(facts.get("title")),
        "tags": sorted(tags, key=lambda tag: (tag != "person", tag)),
        "created": created,
        "modified": None,
        "telegram_id": int(record["chat_id"]),
        "telegram_chat_url": telegram_chat_url,
        "telegram_usernames": {
            "current": usernames[0] if usernames else None,
            "additional": usernames[1:],
            "observed_at": created,
        },
        "telegram_profile": {
            "verified": bool(entity.get("verified", False)),
            "premium": bool(entity.get("premium", False)),
            "status": entity_status.get("_") if isinstance(entity_status, dict) else None,
            "status_observed_at": created,
            "emoji_status_document_id": emoji_status.get("document_id")
            if isinstance(emoji_status, dict)
            else None,
            "photo_id": entity_photo.get("photo_id") if isinstance(entity_photo, dict) else None,
            "photo_has_video": bool(entity_photo.get("has_video", False))
            if isinstance(entity_photo, dict)
            else False,
            "common_chats_count": full.get("common_chats_count"),
        },
        "telegram_personal_channel": personal_channel,
        "links": generic_links,
        "telegram_contact_type": "new" if classification == "first conversation" else "reengaged",
        "first_contact": first_at if classification == "first conversation" else None,
        "reengaged_at": first_at if classification != "first conversation" else None,
        "previous_contact": previous_at,
        "source_account": ((record.get("window") or {}).get("account") or "default"),
        "telegram_display_name": source_name,
        "name_transliteration": name_proposal,
        "name_ru_candidates": (
            [name_proposal["value"]]
            if name_proposal and name_proposal["confidence"] != "high"
            else []
        ),
        "review_state": (
            "name-review"
            if name_proposal and name_proposal["confidence"] != "high"
            else "pending"
        ),
    }
    return {
        "chat_id": int(record["chat_id"]),
        "name": name,
        "usernames": usernames,
        "phones": list(filter(None, [normalize_phone(phone_value)])),
        "emails": list(filter(None, [normalize_email(email_value)])),
        "names": list(
            filter(
                None,
                {
                    normalize_text(name),
                    normalize_text(source_name),
                    normalize_text(record.get("name")),
                },
            )
        ),
        "classification": classification,
        "yaml": yaml_data,
        "facts": facts,
        "links": links,
        "rows": rows,
        "about": about,
        "business_intro": business_text,
        "personal_channel": personal_channel,
        "generic_links": generic_links,
    }


def _single_value(values: dict[str, str] | None) -> str | None:
    if not values or len(values) != 1:
        return None
    return next(iter(values))


def resolve_identity(candidate: dict[str, Any], entries: list[ExistingPerson]) -> tuple[str, str, str | None]:
    chat_id = str(candidate["chat_id"])
    usernames = set(candidate["usernames"])
    phones = set(candidate["phones"])
    emails = set(candidate["emails"])
    names = set(candidate["names"])
    for entry in entries:
        if entry.telegram_id == chat_id:
            return "existing", "telegram_id", str(entry.path)
        if usernames & set(entry.usernames):
            return "existing", "telegram_username", str(entry.path)
        if phones & set(entry.phones):
            return "existing", "phone", str(entry.path)
        if emails & set(entry.emails):
            return "existing", "email", str(entry.path)
    exact = [entry for entry in entries if names & set(entry.names)]
    if exact:
        return "ambiguous", "exact_name_without_strong_identity", str(exact[0].path)
    tokens = {frozenset(name.split()) for name in names if len(name.split()) >= 2}
    fuzzy = [entry for entry in entries if tokens & {frozenset(name.split()) for name in entry.names if len(name.split()) >= 2}]
    if fuzzy:
        return "ambiguous", "name_tokens", str(fuzzy[0].path)
    return "new", "no_identity_match", None


def validate_dataview(body: str) -> None:
    blocks = re.findall(r"```dataview\s*\n(.*?)```", body, flags=re.DOTALL)
    for query in blocks:
        for table_line in re.findall(r"^TABLE\s+(.+)$", query, flags=re.MULTILINE):
            for alias in re.findall(r"\bAS\s+([^,\n]+)", table_line):
                alias = alias.strip()
                if " " in alias and not (
                    len(alias) >= 2 and alias[0] == alias[-1] and alias[0] in {'"', "'"}
                ):
                    raise ValueError(f"Dataview alias with spaces must be quoted: {alias}")
        if 'FROM "Meetings"' in query:
            if "contains(attendees, [[" in query:
                raise ValueError("Meetings Dataview query must not hardcode a person link")
            if "contains(attendees, this.file.link)" not in query:
                raise ValueError("Meetings Dataview query must use this.file.link")


def validate_template(template_text: str) -> tuple[dict[str, Any], str]:
    data, body = split_frontmatter(template_text)
    if data.get("type") != "person":
        raise ValueError("template type must be person")
    for heading in ("## 👤 Основная информация", "## 📇 Контакты & Профили", "## 📅 Встречи и взаимодействия"):
        if heading not in body:
            raise ValueError(f"template missing heading: {heading}")
    if body.count("```") % 2:
        raise ValueError("template has an unclosed code fence")
    validate_dataview(body)
    return data, body


def markdown(value: Any) -> str:
    return (
        str(value or "")
        .replace("[", "&#91;")
        .replace("]", "&#93;")
        .replace("|", "&#124;")
        .replace("\n", " ")
    )


def _message_link(chat_id: int, message_id: Any) -> str:
    return f"tg://openmessage?user_id={chat_id}&message_id={message_id}"


def provenance_block(candidate: dict[str, Any], include_transcript: bool) -> str:
    evidence = [
        "### Telegram provenance",
        f"- **Telegram ID:** `{candidate['chat_id']}`",
        f"- **Чат:** [Открыть Telegram-диалог]({candidate['yaml']['telegram_chat_url']})",
        f"- **Классификация:** `{candidate['yaml']['telegram_contact_type']}`",
        f"- **Первое сообщение периода:** {candidate['yaml'].get('first_contact') or candidate['yaml'].get('reengaged_at')}",
        f"- **Предыдущее сообщение:** {candidate['yaml'].get('previous_contact') or 'не найдено'}",
    ]
    channel = candidate.get("personal_channel")
    if channel:
        channel_label = markdown(channel.get("title") or channel.get("username") or channel["id"])
        evidence.append(
            f"- **Персональный канал:** [{channel_label}]({channel['web_url']})"
            + (f" · подписчики: {channel['subscribers']}" if channel.get("subscribers") is not None else "")
        )
        if channel.get("public_url"):
            evidence.append(f"- **Публичная ссылка канала:** {channel['public_url']}")
        if channel.get("profile_message_url"):
            evidence.append(f"- **Профильный пост канала:** {channel['profile_message_url']}")
    if candidate.get("about"):
        evidence.append(f"- **О себе в Telegram:** {markdown(candidate['about'])}")
    if candidate.get("business_intro"):
        evidence.append(f"- **Бизнес-профиль:** {markdown(candidate['business_intro'])}")
    for field, values in candidate["facts"].items():
        for value, source in values.items():
            evidence.append(f"- **{field}:** {markdown(value)} · {markdown(source)}")
    for link, source in candidate["links"].items():
        evidence.append(f"- **Ссылка:** {markdown(link)} · {markdown(source)}")

    evidence.extend(["", "### Подтверждённые фрагменты"])
    rows = candidate["rows"] if include_transcript else candidate["rows"][:8]
    for row in rows:
        text = markdown(row["text"] or "Без текста")
        if not include_transcript and len(text) > 280:
            text = text[:277] + "..."
        evidence.append(
            f"- [{row['timestamp']} · №{row['id']}]({_message_link(candidate['chat_id'], row['id'])})"
            f" · {'Входящее' if row['direction'] == 'incoming' else 'Исходящее'}: {text}"
        )
    if not include_transcript and len(candidate["rows"]) > len(rows):
        evidence.append(f"- Ещё сообщений скрыто: {len(candidate['rows']) - len(rows)}")
    return "\n".join(evidence)


def render_card(candidate: dict[str, Any], template_text: str, filename: str, include_transcript: bool) -> str:
    template_yaml, body = validate_template(template_text)
    data = copy.deepcopy(template_yaml)
    data.update(candidate["yaml"])
    body = re.sub(r"<%.*?%>\s*", "", body, flags=re.DOTALL)
    stem = Path(filename).stem
    body = body.replace("# {{title}}", "# " + markdown(candidate["name"]), 1)
    replacements = {
        "full_name": candidate["name"],
        "first_name": data.get("first_name"),
        "last_name": data.get("last_name"),
        "birthday": data.get("birthday"),
        "email": data.get("email"),
        "phone": data.get("phone"),
        "location": data.get("location"),
        "company": data.get("company"),
        "title": data.get("title"),
        "social.twitter": (data.get("social") or {}).get("twitter"),
        "social.linkedin": (data.get("social") or {}).get("linkedin"),
        "social.telegram": (data.get("social") or {}).get("telegram"),
    }
    body = body.replace("[[{{full_name}}]]", f"[[Persons/NewCandidates/{stem}]]")
    body = re.sub(
        r"\{\{([^}]+)\}\}",
        lambda match: markdown(replacements.get(match.group(1)) or "не указано"),
        body,
    )
    marker = "## 📅 Встречи и взаимодействия"
    body = body.replace(marker, provenance_block(candidate, include_transcript) + "\n\n" + marker, 1)
    result = "---\n" + yaml.safe_dump(data, allow_unicode=True, sort_keys=False) + "---\n\n" + body.strip() + "\n"
    validate_card(result)
    return result


def validate_card(content: str) -> None:
    data, body = split_frontmatter(content)
    for key in (
        "type",
        "full_name",
        "tags",
        "telegram_id",
        "telegram_chat_url",
        "telegram_contact_type",
        "review_state",
    ):
        if data.get(key) in (None, "", []):
            raise ValueError(f"card missing required field: {key}")
    if data.get("type") != "person":
        raise ValueError("card type must be person")
    if "person" not in data.get("tags", []):
        raise ValueError("card tags must contain person")
    if re.search(r"\{\{[^}]+\}\}|<%.*?%>", content, re.DOTALL):
        raise ValueError("card contains unresolved template expression")
    if body.count("```") % 2:
        raise ValueError("card has an unclosed code fence")
    validate_dataview(body)
    if CREDENTIAL_RE.search(content) or SECRET_LINE_RE.search(content):
        raise ValueError("card contains possible credentials")


def plan_records(
    records: list[dict[str, Any]],
    vault: Path,
    template_path: Path,
    include_transcript: bool,
) -> tuple[dict[str, Any], list[PreparedCard]]:
    receipt: dict[str, Any] = {
        "would_create": [],
        "created": [],
        "skipped_existing": [],
        "ambiguous": [],
        "incomplete": [],
        "invalid": [],
        "index_warnings": [],
    }
    persons_dir = vault / "Persons"
    entries, warnings = index_persons(persons_dir)
    receipt["index_warnings"] = warnings
    try:
        template_text = template_path.read_text(encoding="utf-8")
        validate_template(template_text)
    except (OSError, UnicodeError, TypeError, ValueError, yaml.YAMLError) as exc:
        receipt["invalid"].append(
            {"scope": "template", "path": str(template_path), "reason": str(exc)}
        )
        return receipt, []

    prepared: list[PreparedCard] = []
    planned_by_filename: dict[str, dict[str, Any]] = {}
    collided_filenames: set[str] = set()
    for record in records:
        identity = {"chat_id": record.get("chat_id"), "name": record.get("name")}
        if record.get("profile_error"):
            receipt["incomplete"].append(
                {**identity, "reason": f"telegram_profile: {record['profile_error']}"}
            )
            continue
        try:
            candidate = extract_candidate(record, date.today().isoformat())
            status, reason, match = resolve_identity(candidate, entries)
            if status == "existing":
                receipt["skipped_existing"].append(
                    {**identity, "reason": reason, "match": match}
                )
                continue
            if status == "ambiguous":
                receipt["ambiguous"].append(
                    {**identity, "reason": reason, "match": match}
                )
                continue
            filename = filename_for(candidate["name"], candidate["chat_id"])
            destination = (persons_dir / "NewCandidates" / filename).resolve()
            target_root = (persons_dir / "NewCandidates").resolve()
            if destination.parent != target_root:
                raise ValueError("candidate path escapes NewCandidates")
            if filename in collided_filenames:
                receipt["ambiguous"].append(
                    {**identity, "reason": "batch_filename_collision", "match": filename}
                )
                continue
            if filename in planned_by_filename:
                previous = planned_by_filename.pop(filename)
                collided_filenames.add(filename)
                prepared = [card for card in prepared if card.filename != filename]
                receipt["would_create"] = [
                    item for item in receipt["would_create"] if Path(item["path"]).name != filename
                ]
                receipt["ambiguous"].extend(
                    [
                        {
                            "chat_id": previous["chat_id"],
                            "name": previous["name"],
                            "reason": "batch_filename_collision",
                            "match": filename,
                        },
                        {**identity, "reason": "batch_filename_collision", "match": filename},
                    ]
                )
                continue
            content = render_card(candidate, template_text, filename, include_transcript)
            prepared.append(
                PreparedCard(
                    chat_id=candidate["chat_id"],
                    name=candidate["name"],
                    classification=candidate["classification"],
                    filename=filename,
                    content=content,
                )
            )
            receipt["would_create"].append(
                {
                    "chat_id": candidate["chat_id"],
                    "name": candidate["name"],
                    "classification": candidate["classification"],
                    "path": str(destination),
                }
            )
            planned_by_filename[filename] = identity
        except (KeyError, TypeError, ValueError, yaml.YAMLError) as exc:
            receipt["invalid"].append({**identity, "reason": str(exc)})
    return receipt, prepared


class VaultLock:
    def __init__(self, path: Path):
        self.path = path
        self.fd: int | None = None

    def __enter__(self):
        try:
            self.fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError as exc:
            raise RuntimeError(f"another apply holds lock: {self.path}") from exc
        os.write(self.fd, json.dumps({"pid": os.getpid()}).encode("utf-8"))
        return self

    def __exit__(self, _type, _value, _traceback):
        if self.fd is not None:
            os.close(self.fd)
        self.path.unlink(missing_ok=True)


def apply_records(
    records: list[dict[str, Any]],
    vault: Path,
    template_path: Path,
    include_transcript: bool,
    max_candidates: int,
) -> dict[str, Any]:
    persons_dir = vault / "Persons"
    target = persons_dir / "NewCandidates"
    lock_path = persons_dir / ".telegram-obsidian-person-cards.lock"
    with VaultLock(lock_path):
        receipt, prepared = plan_records(records, vault, template_path, include_transcript)
        if receipt["invalid"] or receipt["incomplete"]:
            receipt["blocked"] = "invalid_or_incomplete"
            return receipt
        if len(prepared) > max_candidates:
            receipt["blocked"] = f"max_candidates_exceeded:{len(prepared)}>{max_candidates}"
            return receipt

        target.mkdir(parents=True, exist_ok=True)

        with tempfile.TemporaryDirectory(prefix=".person-cards-stage-", dir=persons_dir) as stage_raw:
            stage = Path(stage_raw)
            for card in prepared:
                staged = stage / card.filename
                staged.write_text(card.content, encoding="utf-8")
                os.chmod(staged, 0o600)
                validate_card(staged.read_text(encoding="utf-8"))

            created: list[Path] = []
            try:
                for card in prepared:
                    destination = target / card.filename
                    fd = os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                    try:
                        os.write(fd, card.content.encode("utf-8"))
                    finally:
                        os.close(fd)
                    created.append(destination)
                    receipt["created"].append(
                        {"chat_id": card.chat_id, "name": card.name, "path": str(destination)}
                    )
            except Exception:
                for path in created:
                    path.unlink(missing_ok=True)
                raise
    return receipt

