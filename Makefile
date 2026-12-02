CHECK_LOG_DIR ?= .agent/check-logs
SKILL_DIR := skills/telegram-reengaged-contacts
PERSON_CARDS_SKILL_DIR := skills/telegram-obsidian-person-cards

.PHONY: bdd spec-coverage spec-validate skill-validate skill-test skill-lint person-cards-test person-cards-lint person-cards-validate acceptance-redundancy

bdd:
	@mkdir -p "$(CHECK_LOG_DIR)"; start=$$(date +%s); log="$(CHECK_LOG_DIR)/bdd.log"; set +e; pytest -p no:randomly -c bdd/pytest.ini bdd >"$$log" 2>&1; rc=$$?; duration=$$(($$(date +%s)-start)); printf 'target=bdd exit_code=%s duration_s=%s log=%s\\n' "$$rc" "$$duration" "$$log" | tee "$(CHECK_LOG_DIR)/bdd.receipt"; cat "$$log"; exit "$$rc"

spec-coverage:
	@mkdir -p "$(CHECK_LOG_DIR)"; start=$$(date +%s); log="$(CHECK_LOG_DIR)/spec-coverage.log"; set +e; agent-ops spec-coverage . >"$$log" 2>&1; rc=$$?; duration=$$(($$(date +%s)-start)); printf 'target=spec-coverage exit_code=%s duration_s=%s log=%s\\n' "$$rc" "$$duration" "$$log" | tee "$(CHECK_LOG_DIR)/spec-coverage.receipt"; cat "$$log"; exit "$$rc"

spec-validate:
	@mkdir -p "$(CHECK_LOG_DIR)"; start=$$(date +%s); log="$(CHECK_LOG_DIR)/spec-validate.log"; set +e; openspec validate --all --strict >"$$log" 2>&1; rc=$$?; duration=$$(($$(date +%s)-start)); printf 'target=spec-validate exit_code=%s duration_s=%s log=%s\\n' "$$rc" "$$duration" "$$log" | tee "$(CHECK_LOG_DIR)/spec-validate.receipt"; cat "$$log"; exit "$$rc"

skill-validate:
	@mkdir -p "$(CHECK_LOG_DIR)"; start=$$(date +%s); log="$(CHECK_LOG_DIR)/skill-validate.log"; set +e; python /home/uadmin/.codex/skills/.system/skill-creator/scripts/quick_validate.py "$(SKILL_DIR)" >"$$log" 2>&1; rc=$$?; duration=$$(($$(date +%s)-start)); printf 'target=skill-validate exit_code=%s duration_s=%s log=%s\\n' "$$rc" "$$duration" "$$log" | tee "$(CHECK_LOG_DIR)/skill-validate.receipt"; cat "$$log"; exit "$$rc"

skill-test:
	@mkdir -p "$(CHECK_LOG_DIR)"; start=$$(date +%s); log="$(CHECK_LOG_DIR)/skill-test.log"; : >"$$log"; set +e; output=$$(python "$(SKILL_DIR)/scripts/normalize_window.py" --start 2026-11-27 --end 2026-11-29 --timezone Europe/Moscow --inactivity-months 3 2>&1) && printf '%s\n' "$$output" | grep -F '"end_exclusive": "2026-11-30T00:00:00+03:00"' >/dev/null && printf '%s\n' "$$output" | grep -F '"inactivity_threshold": "2026-08-27T00:00:00+03:00"' >/dev/null && uv run --locked python "$(SKILL_DIR)/scripts/collect_history.py" --self-test >>"$$log" 2>&1 && python "$(SKILL_DIR)/scripts/select_contacts.py" --self-test >>"$$log" 2>&1; rc=$$?; printf '%s\n' "$$output" >>"$$log"; duration=$$(($$(date +%s)-start)); printf 'target=skill-test exit_code=%s duration_s=%s log=%s\\n' "$$rc" "$$duration" "$$log" | tee "$(CHECK_LOG_DIR)/skill-test.receipt"; cat "$$log"; exit "$$rc"

skill-lint:
	@mkdir -p "$(CHECK_LOG_DIR)"; start=$$(date +%s); log="$(CHECK_LOG_DIR)/skill-lint.log"; set +e; uv run --locked ruff check "$(SKILL_DIR)/scripts" >"$$log" 2>&1; rc=$$?; duration=$$(($$(date +%s)-start)); printf 'target=skill-lint exit_code=%s duration_s=%s log=%s\\n' "$$rc" "$$duration" "$$log" | tee "$(CHECK_LOG_DIR)/skill-lint.receipt"; cat "$$log"; exit "$$rc"

person-cards-test:
	@mkdir -p "$(CHECK_LOG_DIR)"; start=$$(date +%s); log="$(CHECK_LOG_DIR)/person-cards-test.log"; set +e; uv run --locked python "$(PERSON_CARDS_SKILL_DIR)/scripts/pipeline.py" --self-test >"$$log" 2>&1 && uv run --locked python "$(PERSON_CARDS_SKILL_DIR)/scripts/transliterate_name.py" --self-test >>"$$log" 2>&1; rc=$$?; duration=$$(($$(date +%s)-start)); printf 'target=person-cards-test exit_code=%s duration_s=%s log=%s\\n' "$$rc" "$$duration" "$$log" | tee "$(CHECK_LOG_DIR)/person-cards-test.receipt"; cat "$$log"; exit "$$rc"

person-cards-lint:
	@mkdir -p "$(CHECK_LOG_DIR)"; start=$$(date +%s); log="$(CHECK_LOG_DIR)/person-cards-lint.log"; set +e; uv run --locked ruff check "$(PERSON_CARDS_SKILL_DIR)/scripts" >"$$log" 2>&1; rc=$$?; duration=$$(($$(date +%s)-start)); printf 'target=person-cards-lint exit_code=%s duration_s=%s log=%s\\n' "$$rc" "$$duration" "$$log" | tee "$(CHECK_LOG_DIR)/person-cards-lint.receipt"; cat "$$log"; exit "$$rc"

person-cards-validate:
	@mkdir -p "$(CHECK_LOG_DIR)"; start=$$(date +%s); log="$(CHECK_LOG_DIR)/person-cards-validate.log"; set +e; python /home/uadmin/.codex/skills/.system/skill-creator/scripts/quick_validate.py "$(PERSON_CARDS_SKILL_DIR)" >"$$log" 2>&1; rc=$$?; duration=$$(($$(date +%s)-start)); printf 'target=person-cards-validate exit_code=%s duration_s=%s log=%s\\n' "$$rc" "$$duration" "$$log" | tee "$(CHECK_LOG_DIR)/person-cards-validate.receipt"; cat "$$log"; exit "$$rc"

acceptance-redundancy:
	@mkdir -p "$(CHECK_LOG_DIR)"; start=$$(date +%s); log="$(CHECK_LOG_DIR)/acceptance-redundancy.log"; set +e; duplicate_scenarios=$$(rg -o 'Сценарий:.*' bdd/features | sed 's/^[^:]*://' | sort | uniq -d); duplicate_steps=$$(rg -o '@(given|when|then)\([^)]+' bdd/steps | sed 's/^[^:]*://' | sort | uniq -d); compose_calls=$$(rg -n 'docker[ -]compose|compose (up|run)' bdd || true); if [ -n "$$duplicate_scenarios$$duplicate_steps$$compose_calls" ]; then printf 'duplicate_scenarios=%s\nduplicate_steps=%s\ncompose_calls=%s\n' "$$duplicate_scenarios" "$$duplicate_steps" "$$compose_calls" >"$$log"; rc=1; else printf 'no duplicate scenarios, step definitions, or nested Compose calls\n' >"$$log"; rc=0; fi; duration=$$(($$(date +%s)-start)); printf 'target=acceptance-redundancy exit_code=%s duration_s=%s log=%s\\n' "$$rc" "$$duration" "$$log" | tee "$(CHECK_LOG_DIR)/acceptance-redundancy.receipt"; cat "$$log"; exit "$$rc"
