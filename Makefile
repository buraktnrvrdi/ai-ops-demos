PYTHON ?= python3.12
VENV := .venv
BIN := $(VENV)/bin
PYPATH := PYTHONPATH=.:doc-processing:email-agent

-include .env
export

.PHONY: setup test lint fmt up down clean samples run demo eval samples-regen run-email emails

setup:
	$(PYTHON) -m venv $(VENV)
	$(BIN)/pip install --upgrade pip
	$(BIN)/pip install -r requirements-dev.txt
	@test -f .env || cp .env.example .env

test:
	$(BIN)/pytest -q

lint:
	$(BIN)/ruff check .
	$(BIN)/ruff format --check .

fmt:
	$(BIN)/ruff check --fix .
	$(BIN)/ruff format .

up:
	docker compose up -d

down:
	docker compose down

clean:
	rm -rf .pytest_cache .ruff_cache data

samples:
	@test -d sample-data/documents || $(BIN)/python sample-data/generate.py

samples-regen:
	$(BIN)/python sample-data/generate.py

run:
	$(PYPATH) $(BIN)/uvicorn docproc.app:create_app --factory --reload --port 8000

demo: samples
	$(PYPATH) $(BIN)/python -m docproc.demo

eval: samples
	$(PYPATH) $(BIN)/python -m docproc.evaluate

emails:
	$(BIN)/python sample-data/generate_emails.py

run-email:
	$(PYPATH) $(BIN)/uvicorn emailagent.app:create_app --factory --reload --port 8001
