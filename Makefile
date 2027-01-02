# Everything CI runs, runnable locally. `make ci` is the gate before a commit.
.PHONY: android-apk android-scan android-key help image install format lint test test-all coverage security sast secrets check ci mobile website website-data website-pictures api-docs up down index eval model

PACKAGES := backend ai .github/scripts
TRIVY_IMAGE := ghcr.io/aquasecurity/trivy:0.77.0@sha256:6c905f47039ccead7e05e9c452b9a880e02d5a410d7eb6b70fa71fd9f7f54a36
SEMGREP_IMAGE := semgrep/semgrep:1.185.0@sha256:67518c174185a2043fdbed16c70631b79209499b3671178e7194379b48295a0d
GITLEAKS_IMAGE := zricethezav/gitleaks:v8.30.1@sha256:c00b6bd0aeb3071cbcb79009cb16a60dd9e0a7c60e2be9ab65d25e6bc8abbb7f
# CI has no indexed images, so `make ci` points the data folder at a path that never exists.
NO_DATA := $(CURDIR)/.ci-no-data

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
		--exclude '**/tests/**' --exclude '.github/scripts/test_*.py' --exclude '**/__tests__/**' --metrics=off --error \
		backend ai .github/scripts mobile/App.tsx mobile/src website/app.js website/photos.js

secrets: ## Gitleaks over everything this branch changes vs main, committed or not (needs Docker)
	{ git diff origin/main; git ls-files --others --exclude-standard -z | xargs -0 cat; } \
		| docker run --rm -i $(GITLEAKS_IMAGE) stdin --redact --no-banner --exit-code 1

image: ## Build, test and scan the API's container image, as CI does (needs Docker)
	docker build --build-arg "APT_DATE=$$(date +%F)" --tag artlens-api:local .
	bash infra/tests/test_api_image.sh artlens-api:local
	mkdir -p .image-scan && docker save artlens-api:local --output .image-scan/artlens-api.tar
	docker run --rm -v "$(CURDIR)/.image-scan:/image:ro" $(TRIVY_IMAGE) image --input /image/artlens-api.tar \
		--scanners vuln --severity HIGH,CRITICAL --ignore-unfixed --exit-code 1 --no-progress --skip-version-check
	docker run --rm -v "$(CURDIR)/.image-scan:/image:ro" $(TRIVY_IMAGE) image --input /image/artlens-api.tar \
		--scanners secret --exit-code 1 --no-progress --skip-version-check
	rm -r .image-scan

check: lint coverage security sast ## Lint, all tests with coverage, and the security scans

# Reproduces .github/workflows/ci.yml as closely as a laptop can: the same stages, per-module
# coverage, the merged gate, and no local data. Make stops at the first failing step.
ci: ## Reproduce CI exactly. Run before every commit (needs `make up` and Docker)
	uv sync --all-packages --locked
	uv run ruff format --check $(PACKAGES)
	uv run ruff check $(PACKAGES)
	$(MAKE) security sast secrets
	uv run coverage erase
	ARTLENS_INTEGRATION=1 DATA_DIR=$(NO_DATA) ARTLENS_DATA_DIR=$(NO_DATA) COVERAGE_FILE=.coverage.api \
		uv run pytest backend/tests -q --cov --cov-report= --cov-fail-under=0
	ARTLENS_INTEGRATION=1 DATA_DIR=$(NO_DATA) ARTLENS_DATA_DIR=$(NO_DATA) COVERAGE_FILE=.coverage.ai \
		uv run --all-packages --extra train pytest ai/tests -q --cov --cov-report= --cov-fail-under=0
	uv run pytest .github/scripts -q
	bash infra/tests/test_ci_slot.sh
	bash infra/tests/test_runner_keepalive.sh
	bash infra/tests/test_instabox.sh
	bash infra/tests/test_own_server.sh
	bash infra/tests/test_forward.sh
	node --test infra/tests/fallback.test.mjs
	bash infra/tests/test_backup.sh
	bash infra/tests/test_android_apk.sh
	bash infra/tests/test_small_opencv.sh
	bash infra/tests/test_metrics.sh
	bash infra/tests/test_helm_chart.sh
	bash infra/tests/test_k3s.sh
	bash infra/tests/test_load.sh
	bash infra/tests/test_argocd.sh
	uv run coverage combine -q
	uv run coverage report
	$(MAKE) image
	$(MAKE) mobile
	$(MAKE) website
	@echo "All CI checks passed."

mobile: ## The phone app's CI job: lint, types, tests with coverage, dependency audit (needs Node 22)
	cd mobile && npm ci --no-audit --no-fund && npm run lint && npm run typecheck && npm test -- --ci \
		&& npm audit --omit=dev --audit-level=high

website: ## The website's CI job: Playwright tests on desktop and phone, dependency audit (needs Node 22)
	cd website && npm ci --no-audit --no-fund && npx playwright install --only-shell chromium && npm test && npm audit --audit-level=low

android-apk: ## Build the signed Android APK into website/downloads (needs Java 17, the Android SDK and the release key)
	scripts/build-android-apk.sh

android-scan: ## Scan that APK with VirusTotal and save the result for the Downloads page (needs its API key)
	uv run python .github/scripts/virus_scan.py

android-key: ## One-time: create the Android release key (~/.artlens, Keychain, GitHub secrets)
	scripts/android-key.sh

website-data: ## Re-export the website's catalogue and release notes (needs the database), then commit website/data
	uv run python -m artlens_ai.export_website

website-pictures: ## Make the website's missing small copies of Chicago's pictures in ../artlens-pictures, then push that repository
	uv run python -m artlens_ai.website_pictures --out ../artlens-pictures

api-docs: ## Regenerate the API spec the Mintlify docs show, then commit api-docs/openapi.json
	uv run python -c "import json, pathlib; from artlens_api.main import app; pathlib.Path('api-docs/openapi.json').write_text(json.dumps(app.openapi() | {'servers': [{'url': 'https://8000-agrfki4gs3wyyzb6juwfh42isa.instabox.tech'}]}, indent=2, ensure_ascii=False) + chr(10), encoding='utf-8', newline=chr(10))"

up: ## Start Qdrant, Postgres and Valkey
	docker compose --env-file .env -f infra/docker-compose.yml up -d --wait

down: ## Stop them, keeping the data
	docker compose --env-file .env -f infra/docker-compose.yml down

model: ## Download the ArtLens-1 model from the GitHub release and check its SHA-256 (needs `gh auth login`)
	gh release download artlens-1 --pattern artlens-1.onnx --dir data/models --clobber
	uv run python -m artlens_ai.embedding --check

index: ## Fingerprint every stored artwork into the search index
	uv run python -m artlens_ai.build_index

eval: ## Measure the matcher on generated views
	uv run python -m artlens_ai.eval --synthetic 200
