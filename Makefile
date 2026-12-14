PYTHON ?= python3.12
VENV := .venv
BIN := $(VENV)/bin
PYPATH := PYTHONPATH=.:doc-processing:email-agent

-include .env
export

.PHONY: prod-model-indir prod-2fa-kapat yeni-musteri prod-sifre-sifirla prod-kurulum-kodu prod-up prod-down prod-logs prod-status prod-backup prod-update eval-injection-v2-model eval-injection-v2 eval-doc-injection eval-injection eval-rag setup test lint fmt up down clean samples run demo eval samples-regen run-email emails eval-doc eval-email seed-mail n8n-build n8n-import n8n-digest backup retention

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

eval: eval-doc eval-email

eval-doc: samples
	$(PYPATH) $(BIN)/python -m docproc.evaluate

eval-email:
	$(PYPATH) $(BIN)/python -m emailagent.evaluate

eval-rag:
	$(PYPATH) $(BIN)/python -m emailagent.evaluate_rag

eval-injection:
	$(PYPATH) $(BIN)/python -m emailagent.evaluate_injection

eval-injection-v2-model:
	$(PYPATH) $(BIN)/python -m emailagent.evaluate_injection --v2

eval-injection-v2:
	$(PYPATH) $(BIN)/python -m emailagent.evaluate_injection_v2

eval-doc-injection:
	$(PYPATH) $(BIN)/python -m docproc.evaluate_injection

seed-mail:
	$(PYPATH) $(BIN)/python -m emailagent.seed_mail --temizle

emails:
	$(BIN)/python sample-data/generate_emails.py

run-email:
	$(PYPATH) $(BIN)/uvicorn emailagent.app:create_app --factory --reload --port 8001

N8N_IDS := aiOpsTriyaj00001 aiOpsOzet0000002 aiOpsEkIsleme003

n8n-build:
	$(BIN)/python email-agent/n8n/build_workflows.py

n8n-import:
	docker compose exec -T n8n n8n import:workflow --separate --input=/workflows
	for id in $(N8N_IDS); do docker compose exec -T n8n n8n update:workflow --id=$$id --active=true; done
	docker compose restart n8n

n8n-digest:
	docker compose exec -T n8n n8n execute --id=aiOpsOzet0000002

backup:
	$(PYPATH) $(BIN)/python -m docproc.backup

# --- Üretim (docker-compose.prod.yml; ayrıntı docs/KURULUM.md) ---
PROD = docker compose --env-file .env.prod -f docker-compose.prod.yml
prod-up:        ## HTTPS + PostgreSQL + yedek ile başlatır (ilk kurulumda imajı da derler)
	$(PROD) up -d --build
prod-down:      ## Durdurur (veri korunur)
	$(PROD) down
prod-status:    ## Servislerin sağlık durumu
	$(PROD) ps
prod-model-indir: ## Yerel kurulumda .env.prod'daki modelleri indirir (LLM_MODEL, LLM_VISION_MODEL, OLLAMA_EMBED_MODEL)
	@for m in $$(grep -E '^(LLM_MODEL|LLM_VISION_MODEL|OLLAMA_EMBED_MODEL)=' .env.prod | cut -d= -f2 | cut -d' ' -f1); do \
		if [ -n "$$m" ]; then echo "indiriliyor: $$m"; $(PROD) exec -T ollama ollama pull "$$m" || exit 1; fi; done
prod-logs:
	$(PROD) logs -f --tail 100
prod-backup:    ## Hemen bir yedek alır (backups/ klasörüne)
	$(PROD) exec backup /backup.sh once
prod-update:    ## Yeni sürümü çeker, yedek alır, yeniden başlatır
	git pull --ff-only
	$(PROD) exec backup /backup.sh once
	$(PROD) up -d --build

retention:
	$(PYPATH) $(BIN)/python -m docproc.retention
prod-sifre-sifirla: ## Unutulan şifre için tek kullanımlık bağlantı üretir (müşteriye siz iletirsiniz)
	$(PROD) exec doc-processing python -m docproc.sifre_sifirla
prod-2fa-kapat: ## Telefonunu ve kurtarma kodlarını kaybeden müşteri için iki adımlı doğrulamayı kapatır
	$(PROD) exec doc-processing python -m docproc.sifre_sifirla --iki-adim-kapat
prod-kurulum-kodu: ## Müşterinin ilk kurulumu için kurulum kodunu gösterir
	$(PROD) logs doc-processing | grep -A3 "KURULUM KODU" | tail -4
yeni-musteri:   ## Yeni müşteri: .env.prod üretir ve başlatır. Örn: make yeni-musteri ALAN=deniz.seninalanadin.com [SAGLAYICI=ollama]
	python3 deploy/yeni_musteri.py --alan-adi $(ALAN) --saglayici $(or $(SAGLAYICI),gemini) --baslat
