# Everything CI runs, runnable locally. `make check` is the gate before a commit.
.PHONY: help install format lint test test-all security check up down index eval

PACKAGES := backend ai

help:
	@grep -E '^[a-z-]+:.*?## ' $(MAKEFILE_LIST) | sed 's/:.*## /\t/' | expand -t 14

install: ## Install dependencies and the pre-commit hooks
	uv sync --all-packages
	uv run pre-commit install

format: ## Reformat the code
	uv run ruff format $(PACKAGES)
	uv run ruff check --fix $(PACKAGES)

lint: ## Check formatting and lint, changing nothing
	uv run ruff format --check $(PACKAGES)
	uv run ruff check $(PACKAGES)

test: ## Unit tests only, no services needed
	uv run pytest -q

test-all: ## Unit and integration tests, against the running services
	ARTLENS_INTEGRATION=1 uv run pytest -q

security: ## Static analysis and known dependency vulnerabilities
	uv run bandit -q -r backend/artlens_api ai/artlens_ai
	uv export --all-packages --no-emit-workspace --format requirements-txt -q > /tmp/artlens-requirements.txt
	uv run pip-audit -r /tmp/artlens-requirements.txt --disable-pip

check: lint test-all security ## Everything CI runs

up: ## Start Qdrant, Postgres and Valkey
	docker compose --env-file .env -f infra/docker-compose.yml up -d --wait

down: ## Stop them, keeping the data
	docker compose --env-file .env -f infra/docker-compose.yml down

index: ## Fingerprint every stored artwork into the search index
	uv run python -m artlens_ai.build_index

eval: ## Measure the matcher on generated views
	uv run python -m artlens_ai.eval --synthetic 200
