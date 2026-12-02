#!/usr/bin/env python3
"""Deterministically propose Russian spellings for Latin-script person names."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

LEXICON = Path(__file__).resolve().parents[1] / "references/russian-names.json"
MULTI = (
    ("shch", "щ"),
    ("sch", "щ"),
    ("yo", "ё"),
    ("zh", "ж"),
    ("kh", "х"),
    ("ts", "ц"),
    ("ch", "ч"),
    ("sh", "ш"),
    ("yu", "ю"),
    ("ya", "я"),
    ("ye", "е"),
)
SINGLE = {
    "a": "а",
    "b": "б",
    "c": "к",
    "d": "д",
    "e": "е",
    "f": "ф",
    "g": "г",
    "h": "х",
    "i": "и",
    "j": "й",
    "k": "к",
    "l": "л",
    "m": "м",
    "n": "н",
    "o": "о",
    "p": "п",
    "q": "к",
    "r": "р",
    "s": "с",
    "t": "т",
    "u": "у",
    "v": "в",
    "w": "в",
    "x": "кс",
    "y": "й",
    "z": "з",
}
AMBIGUOUS = set("cjqwxy")
HIGH_SUFFIXES = (
    "ova",
    "eva",
    "ina",
    "ov",
    "ev",
    "in",
    "skiy",
    "sky",
    "skaya",
    "aya",
    "iy",
    "ua",
)


def load_lexicon() -> dict:
    return json.loads(LEXICON.read_text(encoding="utf-8"))


def _transliterate_token(token: str) -> tuple[str, bool]:
    source = token.casefold()
    output = []
    ambiguous = False
    index = 0
    while index < len(source):
        matched = False
        for latin, cyrillic in MULTI:
            if source.startswith(latin, index):
                output.append(cyrillic)
                index += len(latin)
                matched = True
                break
        if matched:
            continue
        char = source[index]
        if char in "-'":
            output.append(char)
        elif char in SINGLE:
            output.append(SINGLE[char])
            ambiguous = ambiguous or char in AMBIGUOUS
        else:
            ambiguous = True
            output.append(char)
        index += 1
    result = "".join(output)
    return result[:1].upper() + result[1:], ambiguous


def suggest_russian_name(
    display_name: str,
    first_name: str | None = None,
    last_name: str | None = None,
) -> dict | None:
    source = " ".join(str(display_name or "").split())
    if not source or re.search(r"[А-Яа-яЁё]", source):
        return None
    lexicon = load_lexicon()
    parts = source.split()
    first_source = first_name or (parts[0] if parts else "")
    last_source = last_name or (" ".join(parts[1:]) if len(parts) > 1 else "")
    first_ru = lexicon["first_names"].get(first_source.casefold())
    if not first_ru:
        fallback, _ = _transliterate_token(first_source)
        return {
            "source": source,
            "value": " ".join(filter(None, (fallback, last_source))),
            "confidence": "low",
            "method": "rules-only",
        }
    if not last_source:
        return {
            "source": source,
            "value": first_ru,
            "confidence": "medium",
            "method": "first-name-dictionary",
        }
    surname_key = last_source.casefold()
    surname_ru = lexicon["surnames"].get(surname_key)
    if surname_ru:
        return {
            "source": source,
            "value": f"{first_ru} {surname_ru}",
            "confidence": "high",
            "method": "first-and-surname-dictionary",
        }
    surname_ru, ambiguous = _transliterate_token(last_source)
    confidence = (
        "high"
        if not ambiguous and surname_key.endswith(HIGH_SUFFIXES)
        else "medium"
    )
    return {
        "source": source,
        "value": f"{first_ru} {surname_ru}",
        "confidence": confidence,
        "method": "first-name-dictionary+surname-rules",
    }


def self_test() -> None:
    serafima = suggest_russian_name(
        "Serafima Bocharova", "Serafima", "Bocharova"
    )
    assert serafima == {
        "source": "Serafima Bocharova",
        "value": "Серафима Бочарова",
        "confidence": "high",
        "method": "first-and-surname-dictionary",
    }
    assert suggest_russian_name("Laida", "Laida", None)["confidence"] == "low"
    assert suggest_russian_name("Серафима Бочарова") is None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", nargs="?")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        self_test()
        print("name-transliteration-self-test=ok")
        return 0
    if not args.name:
        parser.error("name is required")
    print(json.dumps(suggest_russian_name(args.name), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
