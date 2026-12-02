---
name: telegram-obsidian-person-cards
description: Plan or atomically create deduplicated Obsidian person candidate cards from new or re-engaged direct Telegram conversations. Use when Telegram contacts should become reviewable notes under Persons/NewCandidates. Do not use for groups, channels, mass outreach, or updating existing person cards.
---

# Telegram → Obsidian Person Cards

Create person candidates with deterministic code. Do not inspect or summarize the full collector JSON in the model context.

## Defaults

- Vault: `/mnt/82A23910A2390A65/OBSIDIAN/my-obsidian-vault`
- Template: `obsidian_settings/Templates/Person ext template.md`
- Destination: `Persons/NewCandidates`
- Mode: `plan`
- LLM enrichment: disabled; the implemented path uses no LLM.
- Existing cards: never modified or overwritten.

Read [references/card-schema.md](references/card-schema.md) when changing fields, identity rules, rendering, or validation. Use its **Receipt categories** section when explaining plan/apply output so empty lists and `index_warnings` are unambiguous.

## Plan

Run this first. It reads Telegram live, reuses the `$telegram-reengaged-contacts` collector, scans all `Persons/**`, and writes only a JSON receipt to stdout:

```bash
uv run --locked python skills/telegram-obsidian-person-cards/scripts/pipeline.py \
  --start 2026-11-27 --end 2026-11-29 \
  --timezone Europe/Moscow --inactivity-months 3 \
  --mode plan
```

Return the receipt categories and reasons. Do not proceed to apply merely because plan succeeded. Apply requires an explicit user request after reviewing `would_create`, `ambiguous`, `incomplete`, and `invalid`.

## Apply

On explicit authorization, repeat the exact parameters with `--mode apply`:

```bash
uv run --locked python skills/telegram-obsidian-person-cards/scripts/pipeline.py \
  --start 2026-11-27 --end 2026-11-29 \
  --timezone Europe/Moscow --inactivity-months 3 \
  --mode apply
```

Apply locks `Persons`, rebuilds the identity index, stages and validates every note, creates files with `O_EXCL`, and rolls back only files from the current batch if a write fails. It blocks when profile data is incomplete, cards are invalid, or `max_candidates` is exceeded. Ambiguous identities are skipped for review.

After creating notes, apply stores profile photos and append-only change events
only for notes created by that same run. It never refreshes a pre-existing note.
Existing candidates are updated only through explicit `--mode refresh`; manual
text outside the managed `Telegram provenance` block is preserved.

## Refresh pending candidates

Use explicit `--mode refresh` to update Telegram-managed fields, photos, and
history for matching notes under `Persons/NewCandidates` with
`review_state: pending`. Root `Persons` notes and non-pending candidates are
never modified. Legacy notes inside `NewCandidates` without `review_state` are
migrated to `pending` while their manual body remains intact.

```bash
uv run --locked python skills/telegram-obsidian-person-cards/scripts/pipeline.py \
  --start 2026-11-27 --end 2026-11-29 \
  --timezone Europe/Moscow --inactivity-months 3 \
  --mode refresh
```

## Deterministic identity and extraction

Strong identity matches are Telegram ID, canonical username, phone, and email. Exact or token-equivalent names without a strong identifier are `ambiguous`, never silently merged. The extractor attributes facts only to Telegram profile fields or non-forwarded incoming messages; outgoing and forwarded text may appear as bounded evidence but cannot populate person facts. Credentials are redacted before rendering.

The deterministic profile model includes current/additional Telegram usernames,
phone, birthday, bio links, premium/verified/status metadata, emoji/photo IDs,
common-chat count, and the exact personal channel with title, marked ID,
subscribers, Web/public/post URLs, and observation date. Unknown safe domains
remain in the generic `links` array instead of being discarded.

Latin-script display names receive a deterministic Russian-name proposal from
`references/russian-names.json` plus reverse-transliteration rules. Only high
confidence becomes `full_name`; the Telegram spelling always remains an alias.
Lower confidence is marked `name-review` and never auto-renamed. No LLM is used.

Current values remain in card YAML. Change events are appended only when a
value differs to `Telegram/ProfileHistory/<telegram_id>.jsonl`. Profile photos
are stored content-addressed at
`attachments/persons/telegram/<telegram_id>/<photo_id>.jpg`; cards contain
relative links to both artifacts.

By default the note contains at most eight bounded evidence snippets. Use `--include-transcript` only when the user explicitly asks to store the complete selected-period transcript.

## Offline input and tests

For a pre-collected JSON array, pass `--input-json FILE` or `--input-json -`. The pipeline never searches old exports automatically.

Run checks through named targets:

```bash
make person-cards-test && make person-cards-lint && make person-cards-validate
```
