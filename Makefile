PYTHON ?= python3
PYPATH := PYTHONPATH=src
CONFIG ?= config/config.example.json

.PHONY: help test lint validate check-pool status payouts install

help:
	@echo "Targets: test, lint, validate, check-pool, status, payouts, install"

test:
	$(PYPATH) $(PYTHON) -m unittest discover -s tests -v

lint:
	@command -v shellcheck >/dev/null 2>&1 && shellcheck scripts/*.sh || echo "shellcheck not installed; skipping"

validate:
	$(PYPATH) $(PYTHON) -m vbm validate --config $(CONFIG)

check-pool:
	$(PYPATH) $(PYTHON) -m vbm check-pool --config $(CONFIG)

status:
	$(PYPATH) $(PYTHON) -m vbm status --config $(CONFIG)

payouts:
	$(PYPATH) $(PYTHON) -m vbm verify-payouts --config $(CONFIG)

install:
	sudo bash scripts/install-ubuntu.sh
