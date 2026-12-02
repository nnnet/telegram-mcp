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
- `telegram_contact_type: new | reengaged`
- `review_state: pending`
- `created`, `modified`
- `social.telegram`

New contacts use `first_contact`. Re-engaged contacts use `reengaged_at` and
`previous_contact`; the first message of the current period must not be called
their lifetime first contact.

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

## Receipt categories

Each input belongs to exactly one decision category: `would_create`/`created`,
`skipped_existing`, `ambiguous`, `incomplete`, or `invalid`. Apply is blocked by
incomplete or invalid inputs and by `max_candidates`; ambiguous contacts are
reported and skipped.
