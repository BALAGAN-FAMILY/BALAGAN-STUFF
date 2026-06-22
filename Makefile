PYTHON ?= py -3.12
POSTGRES_TEST_HOST ?= 127.0.0.1
POSTGRES_EXPOSE_PORT ?= 55432
DATABASE_URL ?= postgresql+psycopg://balagan:change-me@$(POSTGRES_TEST_HOST):$(POSTGRES_EXPOSE_PORT)/balagan
TEST_DATABASE_URL ?= postgresql+psycopg://balagan:change-me@$(POSTGRES_TEST_HOST):$(POSTGRES_EXPOSE_PORT)/balagan_test
MSG ?= describe_changes

.PHONY: install lint test dev migrate migration db-reset

install:
	$(PYTHON) -m pip install --upgrade pip
	$(PYTHON) -m pip install -e .[dev]

lint:
	$(PYTHON) -m ruff check .

test:
	docker compose -f docker-compose.dev.yml up -d --wait --no-recreate postgres
	DATABASE_URL=$(DATABASE_URL) TEST_DATABASE_URL=$(TEST_DATABASE_URL) $(PYTHON) -m pytest

migrate:
	docker compose -f docker-compose.dev.yml up -d --wait --no-recreate postgres
	DATABASE_URL=$(DATABASE_URL) $(PYTHON) -m alembic upgrade head

migration:
	docker compose -f docker-compose.dev.yml up -d --wait --no-recreate postgres
	DATABASE_URL=$(DATABASE_URL) $(PYTHON) -m alembic revision --autogenerate -m "$(MSG)"

db-reset:
	docker compose -f docker-compose.dev.yml up -d --wait --no-recreate postgres
	DATABASE_URL=$(DATABASE_URL) $(PYTHON) -m packages.db.tools.reset_db

dev:
	docker compose -f docker-compose.dev.yml up --build
