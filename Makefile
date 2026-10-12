.PHONY: help install test test-unit test-integration test-e2e test-web mongo-up test-mongo up down logs verify demo benchmark-aiopslab benchmark-its benchmark-its-smoke benchmark-iot

help:
	@echo "AIOps Development Commands:"
	@echo "  make install        - Install python and frontend dependencies"
	@echo "  make test           - Run all unit, integration, e2e, and frontend tests"
	@echo "  make up             - Start local developer stack with Docker Compose"
	@echo "  make down           - Stop local developer stack"
	@echo "  make verify         - Run health verification on running stack"
	@echo "  make demo           - Trigger high_error mode demo on sample service"
	@echo "  make benchmark-aiopslab - Bootstrap kind and score AIOps-ITS on Hotel Reservation"
	@echo "  make benchmark-its  - ITS Scientific Benchmark Suite, offline full suite (benchmark/results/)"
	@echo "  make benchmark-its-smoke - Quick ITS benchmark sanity run (6 named cases)"

install:
	uv sync
	pnpm --dir src/web install --dangerously-allow-all-builds

test-unit:
	uv run pytest tests/unit -q

test-integration:
	uv run pytest tests/integration -q

test-e2e:
	uv run pytest tests/e2e -q

mongo-up:
	docker compose -f infra/local/compose.yaml up -d --wait mongodb

test-mongo:
	REQUIRE_MONGO=1 uv run pytest -m mongo -q

test-web:
	pnpm --dir src/web test --run
	pnpm --dir src/web typecheck

test: test-unit test-integration test-e2e test-web

up:
	powershell -ExecutionPolicy Bypass -File scripts/start-aiops-its.ps1

down:
	docker compose -f infra/local/compose.yaml down --remove-orphans

logs:
	docker compose -f infra/local/compose.yaml logs -f

verify:
	powershell -ExecutionPolicy Bypass -File scripts/verify-aiopslab-fleet.ps1


demo:
	powershell -ExecutionPolicy Bypass -File scripts/demo-trigger-alert.ps1 -Mode high_error

benchmark-aiopslab:
	powershell -ExecutionPolicy Bypass -File scripts/bootstrap-aiopslab-kind.ps1
	AIOpsLab\.venv\Scripts\python.exe scripts/run_aiopslab_benchmark.py

benchmark-its:
	uv run python scripts/run_its_benchmark.py

benchmark-its-smoke:
	uv run python scripts/run_its_benchmark.py --suite smoke

benchmark-iot:
	uv run python scripts/run_its_benchmark.py --suite iot
