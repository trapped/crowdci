.DEFAULT_GOAL := check
.NOTPARALLEL:

TOOL_ROOT ?= $(CURDIR)/.cache
export TOOL_ROOT
export BLOOD_CACHE_DIR := $(HOME)/.cache/crowdci/blood-0.0.30
export PATH := $(TOOL_ROOT)/blood:$(TOOL_ROOT)/actionlint:$(TOOL_ROOT)/gitleaks:$(PATH)
export PYTHONDONTWRITEBYTECODE := 1
BLOOD = BLOOD_OFFLINE=1 "$(TOOL_ROOT)/blood/blood" --db .blood/build --frozen

.PHONY: setup build dev check test analyze accept release ci audit guard clean prune

setup:
	python3 scripts/tools.py setup

analyze:
	$(BLOOD) --all-errors check
	$(BLOOD) lint --dead
	"$(TOOL_ROOT)/actionlint/actionlint" -shellcheck= -pyflakes= .github/workflows/*.yml
	python3 tests/policy_test.py

test:
	BLOOD_NO_VERDICT_CACHE=1 $(BLOOD) test --engine native

guard:
	BLOOD_NO_VERDICT_CACHE=1 $(BLOOD) test --engine native --guard

build:
	mkdir -p .build
	$(BLOOD) build -o .build/crowdci

dev:
	mkdir -p .build
	$(BLOOD) build --dev -o .build/crowdci

accept:
	python3 tests/acceptance.py

check: analyze test dev accept

audit:
	python3 scripts/policy.py history

release: build accept
	python3 scripts/package.py

ci: audit analyze test guard release

clean prune:
	python3 scripts/tools.py $@
