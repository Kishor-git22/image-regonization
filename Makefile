# Everything CI runs, runnable locally. `make check` is the gate before a commit.
.PHONY: help install format lint test test-all coverage security sast check up down index eval

PACKAGES := backend ai .github/scripts
SEMGREP_IMAGE := semgrep/semgrep:1.185.0@sha256:67518c174185a2043fdbed16c70631b79209499b3671178e7194379b48295a0d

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

coverage: ## Integration tests with coverage, failing below the threshold in pyproject.toml
	ARTLENS_INTEGRATION=1 uv run pytest -q --cov --cov-report=term-missing

security: ## Static analysis and known dependency vulnerabilities, checked against the allow-list
	uv run bandit -q -r backend/artlens_api ai/artlens_ai .github/scripts -x '.github/scripts/test_*.py'
	uv export --all-packages --no-emit-workspace --format requirements-txt -q > /tmp/artlens-requirements.txt
	uv run pip-audit -r /tmp/artlens-requirements.txt --disable-pip -f json -o /tmp/artlens-audit.json || true
	uv run python .github/scripts/check_audit.py /tmp/artlens-audit.json .audit-allowlist.json

sast: ## Semgrep, the same pinned image and rules as CI (needs Docker)
	docker run --rm -v "$(CURDIR):/src" -w /src $(SEMGREP_IMAGE) semgrep scan \
		--config p/python --config p/secrets --config p/owasp-top-ten \
		--exclude '**/tests/**' --exclude '.github/scripts/test_*.py' --metrics=off --error \
		backend ai .github/scripts

check: lint coverage security sast ## Everything CI runs

up: ## Start Qdrant, Postgres and Valkey
	docker compose --env-file .env -f infra/docker-compose.yml up -d --wait

down: ## Stop them, keeping the data
	docker compose --env-file .env -f infra/docker-compose.yml down

index: ## Fingerprint every stored artwork into the search index
	uv run python -m artlens_ai.build_index

eval: ## Measure the matcher on generated views
	uv run python -m artlens_ai.eval --synthetic 200
