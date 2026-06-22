PYTHON ?= py -3.12

.PHONY: install lint test dev

install:
	$(PYTHON) -m pip install --upgrade pip
	$(PYTHON) -m pip install -e .[dev]

lint:
	$(PYTHON) -m ruff check .

test:
	$(PYTHON) -m pytest

dev:
	docker compose -f docker-compose.dev.yml up --build
