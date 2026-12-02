# Person candidate contract

## Identity

Strong existing-person matches, in order: `telegram_id`, canonical Telegram
username, normalized phone, normalized email. Name-only matches are ambiguous.
The index covers every Markdown file under `Persons/**`, including
`NewCandidates`.

## Required YAML

- `type: person`
- `full_name`
- `tags`, including `person`, `telegram`, and `candidate`
- `telegram_id`
- `telegram_chat_url`, built as `https://web.telegram.org/a/#<telegram_id>`
- `telegram_usernames.current`, `additional`, and `observed_at`
- `telegram_profile` metadata: verified, premium, status, emoji/photo IDs, common chats
- optional `telegram_personal_channel` with exact channel identity and links
- `links`: arbitrary safe profile/message URLs with type and source
- `telegram_contact_type: new | reengaged`
- `review_state: pending`
- `created`, `modified`
- `social.telegram`

New contacts use `first_contact`. Re-engaged contacts use `reengaged_at` and
`previous_contact`; the first message of the current period must not be called
their lifetime first contact.

`social.telegram` may use `https://t.me/<username>`, but `telegram_chat_url`
always uses the stable Telegram ID of this exact person. Evidence links use
`tg://openmessage?user_id=<same telegram_id>&message_id=<message id>`.

## Personal channel

Match the personal channel only when `full_user.personal_channel_id` equals the
`id` of one object in `telegram_profile.chats`. Never choose by title or array
position. Compute the Telegram Web marked ID as `-(10^12 + channel_id)`.

Store channel ID, marked ID, title, username, subscribers, verification, photo
ID, Web URL, public URL, profile-message ID/URL, and `observed_at`. Subscriber
counts are snapshots, not permanent facts.

## Generic links

Recognize common domains when possible, but never discard an unknown safe URL.
Store each link as `{type, label?, url, source}`. Supported types include
`telegram`, `academic_profile`, `code_profile`, `social`, `media`, and the
fallback `website`.

## History and profile photos

Keep the current snapshot in card YAML. Append changed values only to
`Telegram/ProfileHistory/<telegram_id>.jsonl`; repeating an identical snapshot
must append nothing. Store profile JPEGs at
`attachments/persons/telegram/<telegram_id>/<photo_id>.jpg`, verify size and
SHA-256 before writing, and never overwrite an existing content-addressed file.

Cards reference these artifacts through `telegram_history_file` and
`telegram_profile_photo`. Refresh may update only Telegram-managed YAML keys and
the managed `Telegram provenance` block of pending NewCandidates; every other
body section and manually maintained field must survive byte-for-byte where
possible.

## Russian name proposal

Use `references/russian-names.json` for canonical given names and known
surnames, then longest-match reverse-transliteration rules for unknown
surnames. Only `high` confidence may replace `full_name`; always keep the
Telegram spelling in `telegram_display_name` and `aliases`.

Store the decision in `name_transliteration` with source, value, confidence,
and method. Medium/low proposals remain in `name_ru_candidates` and set
`review_state: name-review`; they must not rename the person automatically.
Both source and Russian forms participate in deduplication.

## Evidence and privacy

Profile fields and non-forwarded incoming messages may supply person facts.
Outgoing or forwarded content cannot populate those fields. Every extracted
fact keeps a human-readable source. Credentials are redacted. Full transcripts
are opt-in; default evidence is bounded.

## Rendering

Use the live `Person ext template.md`, remove Templater execution code, replace
all placeholders, point Dataview at the candidate path, insert Telegram
provenance before Meetings, then round-trip parse YAML and validate balanced
code fences. No unresolved `{{...}}` or `<%...%>` may remain.

Meetings Dataview blocks use quoted aliases and the current note link:

```dataview
TABLE date AS "Дата", summary AS "Что произошло"
FROM "Meetings"
WHERE contains(attendees, this.file.link)
SORT date DESC
```

Do not hardcode `[[Persons/...]]`; `this.file.link` survives note renames and
moves. Multiword aliases without quotes are invalid in Dataview 0.5.68.

## Receipt categories

Each input belongs to exactly one decision category: `would_create`/`created`,
`skipped_existing`, `ambiguous`, `incomplete`, or `invalid`. Apply is blocked by
incomplete or invalid inputs and by `max_candidates`; ambiguous contacts are
reported and skipped.

- `would_create`: plan produced a valid new card, but wrote nothing.
- `created`: apply created the card atomically.
- `skipped_existing`: a strong identity already exists under `Persons/**`.
- `ambiguous`: only a weak/name collision exists; no card is written until review.
- `incomplete`: Telegram profile/history was not complete enough; apply is blocked.
- `invalid`: input, template, path, YAML, Markdown, or rendered card failed validation.
- `index_warnings`: an existing note could not be fully parsed. It is not a new
  candidate error; filename deduplication still applies, but its Telegram ID,
  username, phone, and email may be unavailable until that note is repaired.

An empty `ambiguous`, `incomplete`, or `invalid` list means no contacts had that
problem. `index_warnings` may be non-empty while the plan itself remains valid.
