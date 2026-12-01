.PHONY: help get-port db-up db-setup db-reset gen-models proto proto-go proto-py
.PHONY: dev-db dev-db-migrate dev-db-seed dev-db-clean
.PHONY: dev-gen-models dev-proto dev-proto-go dev-proto-py
.PHONY: clean-gen dev-clean-gen
.PHONY: build-services up down logs smoke vet fmt
.PHONY: test test-go test-py test-integration test-gui test-clean
.PHONY: dev-install dev-up dev-logs dev-status dev-stop
.PHONY: dev-up-gateway dev-up-conversation dev-up-llm dev-up-stt dev-up-tts
.PHONY: dev-up-file dev-up-memory dev-up-agent dev-up-front
.PHONY: dev-all-infra-up dev-all-db-up
.PHONY: dev-infra-up dev-infra-down dev-infra-stop dev-infra-logs dev-infra-status
.PHONY: dev-postgres-up dev-postgres-stop dev-postgres-logs dev-postgres-status dev-postgres-check
.PHONY: dev-mongodb-up dev-mongodb-stop dev-mongodb-logs dev-mongodb-status dev-mongodb-check
.PHONY: dev-redis-up dev-redis-stop dev-redis-logs dev-redis-status dev-redis-check
.PHONY: dev-qdrant-up dev-qdrant-stop dev-qdrant-logs dev-qdrant-status dev-qdrant-check
.PHONY: dev-garage-up dev-garage-stop dev-garage-logs dev-garage-status dev-garage-check
.PHONY: dev-whisper-up dev-whisper-stop dev-whisper-logs dev-whisper-status dev-whisper-check
.PHONY: dev-kokoro-up dev-kokoro-stop dev-kokoro-logs dev-kokoro-status dev-kokoro-check
.PHONY: dev-mongo-express-up dev-mongo-express-stop dev-mongo-express-logs dev-mongo-express-status dev-mongo-express-check

.DEFAULT_GOAL := help

AIR ?= air
DEV_LOG_DIR := $(CURDIR)/back/dev/logs
DEV_PID_DIR := $(CURDIR)/back/dev/pids

DSN ?= postgres://postgres:password1234@localhost:6500/Aurora

# Per-service venv interpreters. Aurora gives every Python service its own
# venv instead of sharing one, so the targets below resolve them through this.
py = $(CURDIR)/back/services/$(1)/.venv/bin/python

PY_STT    := $(call py,stt)
PY_TTS    := $(call py,tts)
PY_FILE   := $(call py,file)
PY_MEMORY := $(call py,memory)
PY_AGENT  := $(call py,agent)

PY_SERVICES := stt tts file memory agent

GO_MODULES := back/services/gateway back/services/llm back/services/conversation back/shared/gen/go

help: ## Show this help message
	@echo 'Usage: make [target]'
	@echo ''
	@echo 'Available targets:'
	@awk 'BEGIN {FS = ":.*?## "} /^[a-zA-Z_-]+:.*?## / {printf "  %-18s %s\n", $$1, $$2}' $(MAKEFILE_LIST)
	@echo ''
	@echo 'Per-service logs:  make dev-log-<service>'
	@echo '  services: $(DEV_LOG_SERVICES)'

# --- ports --------------------------------------------------------------------
# One list of every service/port a dev needs. App services honour an exported
# *_PORT override and otherwise fall back to the same default the service code
# uses; infra values are the host side of the docker-compose port mappings.
get-port: ## List every service and infrastructure port
	@printf '%-15s %-20s %-6s %s\n' "SERVICE" "ENV" "PORT" "URL"
	@printf '%-15s %-20s %-6s %s\n' "gateway" "HTTP_PORT" "$${HTTP_PORT:-$${PORT:-8443}}" "https://localhost:$${HTTP_PORT:-$${PORT:-8443}}"
	@printf '%-15s %-20s %-6s %s\n' "conversation" "CONVERSATION_PORT" "$${CONVERSATION_PORT:-50052}" "grpc://localhost:$${CONVERSATION_PORT:-50052}"
	@printf '%-15s %-20s %-6s %s\n' "llm" "LLM_PORT" "$${LLM_PORT:-50053}" "grpc://localhost:$${LLM_PORT:-50053}"
	@printf '%-15s %-20s %-6s %s\n' "stt" "STT_PORT" "$${STT_PORT:-50054}" "grpc://localhost:$${STT_PORT:-50054}"
	@printf '%-15s %-20s %-6s %s\n' "tts" "TTS_PORT" "$${TTS_PORT:-50055}" "grpc://localhost:$${TTS_PORT:-50055}"
	@printf '%-15s %-20s %-6s %s\n' "file" "FILE_PORT" "$${FILE_PORT:-50056}" "grpc://localhost:$${FILE_PORT:-50056}"
	@printf '%-15s %-20s %-6s %s\n' "memory" "MEMORY_PORT" "$${MEMORY_PORT:-50057}" "grpc://localhost:$${MEMORY_PORT:-50057}"
	@printf '%-15s %-20s %-6s %s\n' "agent" "AGENT_PORT" "$${AGENT_PORT:-50101}" "http://localhost:$${AGENT_PORT:-50101}"
	@printf '%-15s %-20s %-6s %s\n' "front" "FRONT_PORT" "$${FRONT_PORT:-1420}" "https://localhost:$${FRONT_PORT:-1420}"
	@printf '%-15s %-20s %-6s %s\n' "postgres" "POSTGRES_PORT" "$${POSTGRES_PORT:-6500}" "postgresql://localhost:$${POSTGRES_PORT:-6500}/Aurora"
	@printf '%-15s %-20s %-6s %s\n' "mongodb" "-" "27017" "mongodb://localhost:27017"
	@printf '%-15s %-20s %-6s %s\n' "redis" "-" "6370" "redis://localhost:6370"
	@printf '%-15s %-20s %-6s %s\n' "qdrant (http)" "-" "6333" "http://localhost:6333"
	@printf '%-15s %-20s %-6s %s\n' "qdrant (grpc)" "-" "6334" "grpc://localhost:6334"
	@printf '%-15s %-20s %-6s %s\n' "mongo-express" "-" "8081" "http://localhost:8081"
	@printf '%-15s %-20s %-6s %s\n' "whisper" "-" "8888" "http://localhost:8888"
	@printf '%-15s %-20s %-6s %s\n' "garage (s3)" "S3_ENDPOINT" "$${S3_ENDPOINT:-localhost:3900}" "http://$${S3_ENDPOINT:-localhost:3900}"
	@printf '%-15s %-20s %-6s %s\n' "garage (admin)" "-" "3903" "http://localhost:3903"
	@printf '%-15s %-20s %-6s %s\n' "kokoro" "KOKORO_HTTP_ADDR" "8006" "$${KOKORO_HTTP_ADDR:-http://localhost:8006}"

db-up: ## Start postgres container via docker compose
	docker compose up -d postgres

db-setup: ## Apply schema + dev seed to the database
	@for f in back/migrations/*.sql; do \
		echo "--> $$f"; \
		psql "$(DSN)" -v ON_ERROR_STOP=1 -f "$$f" || exit 1; \
	done

db-reset: ## Drop and recreate the database (WARNING: destroys data)
	docker compose exec postgres dropdb -U postgres --if-exists Aurora
	docker compose exec postgres createdb -U postgres Aurora
	$(MAKE) db-setup

dev-db-migrate: ## Apply back/migrations/*.sql to the dev database
	@for f in back/migrations/*.sql; do \
		echo "--> $$f"; \
		psql "$(DSN)" -v ON_ERROR_STOP=1 -f "$$f" || exit 1; \
	done

dev-db-seed: ## Re-apply the migration set so a fresh dev database matches
	$(MAKE) dev-db-migrate

dev-db-clean: ## Drop and recreate the dev database (WARNING: destroys data)
	docker compose exec postgres dropdb -U postgres --if-exists Aurora
	docker compose exec postgres createdb -U postgres Aurora

gen-models: ## Regenerate the sqlc bindings into shared/gen/go/db
	cd back/shared && sqlc generate

# `buf generate` emits every language declared in shared/buf.gen.yaml, so each
# half runs the same generation with a narrowed inline template.
proto-go: ## Regenerate Go gRPC bindings into shared/gen/go/pb
	cd back/shared && buf generate --template '{version: v2, plugins: [{remote: buf.build/protocolbuffers/go, out: gen/go/pb, opt: paths=source_relative}, {remote: buf.build/grpc/go, out: gen/go/pb, opt: paths=source_relative}]}'

proto-py: ## Regenerate Python gRPC bindings into shared/gen/python
	cd back/shared && buf generate --template '{version: v2, plugins: [{remote: buf.build/protocolbuffers/python, out: gen/python}, {remote: buf.build/grpc/python, out: gen/python}]}'

proto: proto-go proto-py ## Regenerate all gRPC bindings

dev-gen-models: gen-models ## Regenerate the sqlc bindings into shared/gen/go/db
dev-proto-go: proto-go ## Regenerate Go gRPC bindings into shared/gen/go/pb
dev-proto-py: proto-py ## Regenerate Python gRPC bindings into shared/gen/python
dev-proto: dev-proto-go dev-proto-py ## Regenerate all gRPC bindings

clean-gen: ## Remove generated protobuf bindings and sqlc models
	rm -rf back/shared/gen/go/pb
	rm -rf back/shared/gen/go/db
	rm -rf back/shared/gen/python/aurora
	rm -rf back/shared/gen/python/aurora_shared
	@echo "Removed generated proto bindings + sqlc models. Regenerate with: make dev-gen-models dev-proto"

dev-clean-gen: clean-gen ## Alias of clean-gen for the dev-* workflow

build-services: ## Build Go service binaries into back/bin/
	mkdir -p back/bin
	cd back/services/gateway && go build -o ../../bin/gateway .
	cd back/services/llm && go build -o ../../bin/llm ./cmd/server
	cd back/services/conversation && go build -o ../../bin/conversation ./cmd/server

up: ## Start the infrastructure stack (postgres, mongo, redis, qdrant, ...) via docker compose
	docker compose up -d --build

down: ## Stop the infrastructure stack
	docker compose down

logs: ## Tail logs for all services
	docker compose logs -f --tail=100

# --- infra (all datastores + external tools) ---------------------------------
dev-infra-up: ## Start all infrastructure services (postgres,mongodb,redis,qdrant,garage,whisper-server,kokoro,mongo-express)
	docker compose up -d postgres mongodb redis qdrant garage whisper-server kokoro mongo-express

dev-all-infra-up: dev-infra-up ## Alias for dev-infra-up
dev-all-db-up: dev-infra-up ## Alias for dev-infra-up (all DBs + related infra)

dev-infra-down: ## Stop and remove all infrastructure containers (keeps volumes)
	docker compose down

dev-infra-stop: ## Stop all infrastructure containers (keep them)
	docker compose stop postgres mongodb redis qdrant garage whisper-server kokoro mongo-express

dev-infra-logs: ## Tail logs for all infrastructure services
	docker compose logs -f --tail=100 postgres mongodb redis qdrant garage whisper-server kokoro mongo-express

dev-infra-status: ## Show status of all infrastructure services
	docker compose ps postgres mongodb redis qdrant garage whisper-server kokoro mongo-express

# postgres
dev-postgres-up: ## Start postgres
	docker compose up -d postgres

dev-postgres-stop: ## Stop postgres
	docker compose stop postgres

dev-postgres-logs: ## Tail postgres logs
	docker compose logs -f --tail=100 postgres

dev-postgres-status: ## Show postgres status
	docker compose ps postgres

dev-postgres-check: ## Healthcheck postgres (pg_isready)
	@pg_isready -h localhost -p 6500 -U postgres -d Aurora >/dev/null 2>&1 && echo "postgres OK (localhost:6500/Aurora)" || echo "postgres NOT ready"

# mongodb
dev-mongodb-up: ## Start mongodb
	docker compose up -d mongodb

dev-mongodb-stop: ## Stop mongodb
	docker compose stop mongodb

dev-mongodb-logs: ## Tail mongodb logs
	docker compose logs -f --tail=100 mongodb

dev-mongodb-status: ## Show mongodb status
	docker compose ps mongodb

dev-mongodb-check: ## Healthcheck mongodb (ping)
	@docker compose exec -T mongodb mongosh --quiet --eval "db.adminCommand('ping').ok" 2>/dev/null | grep -q 1 && echo "mongodb OK (localhost:27017)" || echo "mongodb NOT ready"

# redis
dev-redis-up: ## Start redis
	docker compose up -d redis

dev-redis-stop: ## Stop redis
	docker compose stop redis

dev-redis-logs: ## Tail redis logs
	docker compose logs -f --tail=100 redis

dev-redis-status: ## Show redis status
	docker compose ps redis

dev-redis-check: ## Healthcheck redis (PING)
	@docker compose exec -T redis redis-cli ping 2>/dev/null | grep -q PONG && echo "redis OK (localhost:6379)" || echo "redis NOT ready"

# qdrant
dev-qdrant-up: ## Start qdrant
	docker compose up -d qdrant

dev-qdrant-stop: ## Stop qdrant
	docker compose stop qdrant

dev-qdrant-logs: ## Tail qdrant logs
	docker compose logs -f --tail=100 qdrant

dev-qdrant-status: ## Show qdrant status
	docker compose ps qdrant

dev-qdrant-check: ## Healthcheck qdrant (HTTP)
	@curl -fs -m 2 http://localhost:6333/ >/dev/null && echo "qdrant OK (localhost:6333)" || echo "qdrant NOT ready"

# garage (S3-compatible object storage)
dev-garage-up: ## Start garage
	docker compose up -d garage

dev-garage-stop: ## Stop garage
	docker compose stop garage

dev-garage-logs: ## Tail garage logs
	docker compose logs -f --tail=100 garage

dev-garage-status: ## Show garage status
	docker compose ps garage

dev-garage-check: ## Healthcheck garage (admin API /health)
	@curl -fs -m 2 http://localhost:3903/health >/dev/null && echo "garage OK (s3 localhost:3900, admin localhost:3903)" || echo "garage NOT ready"

# whisper-server
dev-whisper-up: ## Start whisper-server
	docker compose up -d whisper-server

dev-whisper-stop: ## Stop whisper-server
	docker compose stop whisper-server

dev-whisper-logs: ## Tail whisper-server logs
	docker compose logs -f --tail=100 whisper-server

dev-whisper-status: ## Show whisper-server status
	docker compose ps whisper-server

dev-whisper-check: ## Healthcheck whisper-server (HTTP)
	@curl -fs -m 2 http://localhost:8888/ >/dev/null && echo "whisper OK (localhost:8888)" || echo "whisper NOT ready"

# kokoro
dev-kokoro-up: ## Start kokoro TTS backend
	docker compose up -d kokoro

dev-kokoro-stop: ## Stop kokoro
	docker compose stop kokoro

dev-kokoro-logs: ## Tail kokoro logs
	docker compose logs -f --tail=100 kokoro

dev-kokoro-status: ## Show kokoro status
	docker compose ps kokoro

dev-kokoro-check: ## Healthcheck kokoro (HTTP /health)
	@curl -fs -m 2 http://localhost:8006/health >/dev/null && echo "kokoro OK (localhost:8006)" || echo "kokoro NOT ready"

# mongo-express
dev-mongo-express-up: ## Start mongo-express UI
	docker compose up -d mongo-express

dev-mongo-express-stop: ## Stop mongo-express
	docker compose stop mongo-express

dev-mongo-express-logs: ## Tail mongo-express logs
	docker compose logs -f --tail=100 mongo-express

dev-mongo-express-status: ## Show mongo-express status
	docker compose ps mongo-express

dev-mongo-express-check: ## Healthcheck mongo-express (HTTP)
	@curl -fs -m 2 http://localhost:8081/ >/dev/null && echo "mongo-express OK (localhost:8081)" || echo "mongo-express NOT ready"

smoke: ## End-to-end smoke test across the whole stack
	@curl -fs -k -m 3 https://localhost:8443/health >/dev/null \
		&& echo "gateway      OK  https://localhost:8443/health" \
		|| { echo "gateway      FAIL https://localhost:8443/health — make dev-up-gateway"; exit 1; }
	@curl -fs -m 3 http://localhost:50101/health >/dev/null \
		&& echo "agent        OK  http://localhost:50101/health" \
		|| { echo "agent        FAIL http://localhost:50101/health — make dev-up-agent"; exit 1; }
	@curl -fs -m 3 http://localhost:8006/health >/dev/null \
		&& echo "kokoro       OK  http://localhost:8006/health" \
		|| { echo "kokoro       FAIL http://localhost:8006/health — docker compose up -d kokoro"; exit 1; }
	@curl -fs -m 3 http://localhost:8888/ >/dev/null \
		&& echo "whisper      OK  http://localhost:8888/" \
		|| { echo "whisper      FAIL http://localhost:8888/ — docker compose up -d whisper-server"; exit 1; }
	@curl -fs -m 3 http://localhost:6333/ >/dev/null \
		&& echo "qdrant       OK  http://localhost:6333/" \
		|| { echo "qdrant       FAIL http://localhost:6333/ — docker compose up -d qdrant"; exit 1; }
	@curl -fs -m 3 http://localhost:3903/health >/dev/null \
		&& echo "garage       OK  s3://localhost:3900 (admin http://localhost:3903)" \
		|| { echo "garage       FAIL http://localhost:3903/health — docker compose up -d garage"; exit 1; }
	@pg_isready -h localhost -p 6500 -U postgres -d Aurora >/dev/null 2>&1 \
		&& echo "postgres     OK  localhost:6500/Aurora" \
		|| { echo "postgres     FAIL localhost:6500/Aurora — make db-up"; exit 1; }
	@curl -fs -m 3 http://localhost:6379/ >/dev/null \
		&& echo "redis        OK  localhost:6379" \
		|| { echo "redis        FAIL localhost:6379 — docker compose up -d redis"; exit 1; }
	@echo "✅ Smoke passed"

# --- test suites + frontend dashboard --------------------------------------
#
# Each Python service owns its venv, so the Python suites iterate over
# PY_SERVICES and run each service's own pytest against its own interpreter.
FRONT_PORT ?= 1420
FRONT_HOST ?= 127.0.0.1
FRONT_PID  := $(DEV_PID_DIR)/frontend.pid
FRONT_LOG  := $(DEV_LOG_DIR)/frontend.log
GW_HEALTH  := https://localhost:8443/health
OPEN := $(shell command -v xdg-open >/dev/null 2>&1 && echo xdg-open || (command -v open >/dev/null 2>&1 && echo open))

test-go: ## Go unit tests for every Go module
	@for m in $(GO_MODULES); do \
		echo "--> go test ./$$m"; \
		(cd $$m && go test ./...) || exit 1; \
	done
	@echo "✅ Go tests passed"

test-py: ## Python unit tests for every Python service (hermetic only)
	@for s in $(PY_SERVICES); do \
		py="$(call py,$$s)"; \
		if [ ! -x "$$py" ]; then \
			echo "!! back/services/$$s/.venv missing — run: make dev-install"; \
			exit 1; \
		fi; \
		if ! "$$py" -c "import pytest" 2>/dev/null; then \
			echo "!! back/services/$$s/.venv has no pytest — run: make dev-install"; \
			exit 1; \
		fi; \
		echo "--> pytest $$s"; \
		(cd back/services/$$s && "$$py" -m pytest -q) || exit 1; \
	done
	@echo "✅ Python tests passed"

test-integration: ## Agent integration tests against the live infrastructure
	cd back/services/agent && $(PY_AGENT) -m pytest -q -m integration

test-isolation: ## Real sandbox tests (bwrap/userns/Landlock); opt-in by design
	cd back/services/agent && AURORA_ISOLATION_TESTS=1 $(PY_AGENT) -m pytest -q -m isolation

test: test-go test-py ## Run every unit test suite in order

test-gui: ## Launch the Vite frontend (background) on :$(FRONT_PORT) and open the browser
	@curl -fs -k -m 2 $(GW_HEALTH) >/dev/null || { \
		echo "gateway not reachable on $(GW_HEALTH) — start it first:"; \
		echo "  make dev-up-gateway"; \
		exit 1; }
	@$(MAKE) --no-print-directory test-gui-stop >/dev/null 2>&1 || true
	@mkdir -p $(DEV_LOG_DIR) $(DEV_PID_DIR); \
	nohup npm --prefix front/Aurora run dev \
		> $(FRONT_LOG) 2>&1 & \
	echo "$$!" > $(FRONT_PID); \
	ready=0; \
	for i in $$(seq 1 40); do \
		if curl -fs -k -m 1 https://$(FRONT_HOST):$(FRONT_PORT)/ >/dev/null 2>&1; then \
			ready=1; break; \
		fi; \
		if ! kill -0 $$(cat $(FRONT_PID)) 2>/dev/null; then break; fi; \
		sleep 0.25; \
	done; \
	if [ "$$ready" = 1 ]; then \
		echo "frontend up: https://$(FRONT_HOST):$(FRONT_PORT)  (pid $$(cat $(FRONT_PID)))"; \
		echo "  logs: $(FRONT_LOG)   stop: make test-clean"; \
		[ -n "$(OPEN)" ] && $(OPEN) https://$(FRONT_HOST):$(FRONT_PORT) >/dev/null 2>&1 || true; \
	else \
		echo "frontend failed to start — see $(FRONT_LOG)"; \
		exit 1; \
	fi

test-gui-stop: ## Stop the frontend started by test-gui (waits for exit)
	-@pid=$$(cat $(FRONT_PID) 2>/dev/null); \
	if [ -n "$$pid" ] && kill -0 "$$pid" 2>/dev/null; then \
		echo "stopping frontend (pid $$pid)..."; \
		kill "$$pid" 2>/dev/null; \
		i=0; \
		while kill -0 "$$pid" 2>/dev/null && [ $$i -lt 20 ]; do \
			sleep 0.25; i=$$((i+1)); \
		done; \
		if kill -0 "$$pid" 2>/dev/null; then \
			echo "frontend still up after 5s — force killing"; \
			kill -9 "$$pid" 2>/dev/null || true; \
		else \
			echo "frontend stopped"; \
		fi; \
	else \
		echo "no frontend running (pid $(FRONT_PID) missing/stale)"; \
	fi; \
	rm -f $(FRONT_PID)

test-clean: test-gui-stop ## Stop the frontend + any leftover watchers
	-@pkill -f "[w]atchfiles.*Aurora/back/services" 2>/dev/null && echo "stopped lingering watchfiles" || true
	-@pkill -f "[v]ite.*Aurora/front/Aurora" 2>/dev/null && echo "stopped lingering vite" || true
	-@pkill -f "[a]ir.*Aurora/back/services" 2>/dev/null && echo "stopped lingering air" || true

dev-install: ## Install dev tooling (air for Go live-reload + service venvs)
	go install github.com/air-verse/air@latest
	@for s in $(PY_SERVICES); do \
		echo "--> venv back/services/$$s"; \
		(cd back/services/$$s && \
			{ [ -x .venv/bin/python ] || uv venv .venv; } && \
			uv pip install -q --python .venv/bin/python -e "../../shared/gen/python" && \
			uv pip install -q --python .venv/bin/python -e ".[dev]") || exit 1; \
	done
	@if [ ! -d front/Aurora/node_modules ]; then npm --prefix front/Aurora install; fi

dev-up: dev-infra-up dev-up-gateway dev-up-conversation dev-up-llm dev-up-stt dev-up-tts dev-up-file dev-up-memory dev-up-agent dev-up-front ## Start infra + all services with live-reload
	@echo ""
	@echo "Dev stack is up. Commands:"
	@echo "  make dev-logs     # Tail all service logs"
	@echo "  make dev-log-<s>  # Tail one watcher (e.g. make dev-log-agent)"
	@echo "  make dev-status   # Show which watchers are running"
	@echo "  make dev-stop     # Stop all watchers (postgres keeps running)"

dev-db: dev-postgres-up ## Start postgres for host-side dev

dev-up-gateway: ## Live-reload watcher for the gateway service
	@mkdir -p $(DEV_LOG_DIR) $(DEV_PID_DIR)
	@if [ -f $(DEV_PID_DIR)/gateway.pid ] && kill -0 $$(cat $(DEV_PID_DIR)/gateway.pid) 2>/dev/null; then \
		echo "gateway already running (pid $$(cat $(DEV_PID_DIR)/gateway.pid))"; \
	else \
		cd back/services/gateway; \
		nohup $(AIR) -c .air.toml > $(DEV_LOG_DIR)/gateway.log 2>&1 & \
		echo "$$!" > $(DEV_PID_DIR)/gateway.pid; \
		sleep 1; \
		echo "gateway watcher started (pid $$(cat $(DEV_PID_DIR)/gateway.pid)) -> $(DEV_LOG_DIR)/gateway.log"; \
	fi

dev-up-conversation: ## Live-reload watcher for the conversation service
	@mkdir -p $(DEV_LOG_DIR) $(DEV_PID_DIR)
	@if [ -f $(DEV_PID_DIR)/conversation.pid ] && kill -0 $$(cat $(DEV_PID_DIR)/conversation.pid) 2>/dev/null; then \
		echo "conversation already running (pid $$(cat $(DEV_PID_DIR)/conversation.pid))"; \
	else \
		cd back/services/conversation; \
		nohup $(AIR) -c .air.toml > $(DEV_LOG_DIR)/conversation.log 2>&1 & \
		echo "$$!" > $(DEV_PID_DIR)/conversation.pid; \
		sleep 1; \
		echo "conversation watcher started (pid $$(cat $(DEV_PID_DIR)/conversation.pid)) -> $(DEV_LOG_DIR)/conversation.log"; \
	fi

dev-up-llm: ## Live-reload watcher for the llm service
	@mkdir -p $(DEV_LOG_DIR) $(DEV_PID_DIR)
	@if [ -f $(DEV_PID_DIR)/llm.pid ] && kill -0 $$(cat $(DEV_PID_DIR)/llm.pid) 2>/dev/null; then \
		echo "llm already running (pid $$(cat $(DEV_PID_DIR)/llm.pid))"; \
	else \
		cd back/services/llm; \
		nohup $(AIR) -c .air.toml > $(DEV_LOG_DIR)/llm.log 2>&1 & \
		echo "$$!" > $(DEV_PID_DIR)/llm.pid; \
		sleep 1; \
		echo "llm watcher started (pid $$(cat $(DEV_PID_DIR)/llm.pid)) -> $(DEV_LOG_DIR)/llm.log"; \
	fi

dev-up-stt: ## Live-reload watcher for the stt service
	@mkdir -p $(DEV_LOG_DIR) $(DEV_PID_DIR)
	@if [ -f $(DEV_PID_DIR)/stt.pid ] && kill -0 $$(cat $(DEV_PID_DIR)/stt.pid) 2>/dev/null; then \
		echo "stt already running (pid $$(cat $(DEV_PID_DIR)/stt.pid))"; \
	else \
		cd back/services/stt; \
		nohup uv run --no-project --with watchfiles watchfiles --filter python --ignore-paths ".venv,$(CURDIR)/back/shared/gen/python" "$(PY_STT) -m stt_service" . ../../shared/gen/python > $(DEV_LOG_DIR)/stt.log 2>&1 & \
		echo "$$!" > $(DEV_PID_DIR)/stt.pid; \
		sleep 1; \
		echo "stt watcher started (pid $$(cat $(DEV_PID_DIR)/stt.pid)) -> $(DEV_LOG_DIR)/stt.log"; \
	fi

dev-up-tts: ## Live-reload watcher for the tts service
	@mkdir -p $(DEV_LOG_DIR) $(DEV_PID_DIR)
	@if [ -f $(DEV_PID_DIR)/tts.pid ] && kill -0 $$(cat $(DEV_PID_DIR)/tts.pid) 2>/dev/null; then \
		echo "tts already running (pid $$(cat $(DEV_PID_DIR)/tts.pid))"; \
	else \
		cd back/services/tts; \
		nohup uv run --no-project --with watchfiles watchfiles --filter python --ignore-paths ".venv,$(CURDIR)/back/shared/gen/python" "$(PY_TTS) -m tts_service" . ../../shared/gen/python > $(DEV_LOG_DIR)/tts.log 2>&1 & \
		echo "$$!" > $(DEV_PID_DIR)/tts.pid; \
		sleep 1; \
		echo "tts watcher started (pid $$(cat $(DEV_PID_DIR)/tts.pid)) -> $(DEV_LOG_DIR)/tts.log"; \
	fi

dev-up-file: ## Live-reload watcher for the file service
	@mkdir -p $(DEV_LOG_DIR) $(DEV_PID_DIR)
	@if [ -f $(DEV_PID_DIR)/file.pid ] && kill -0 $$(cat $(DEV_PID_DIR)/file.pid) 2>/dev/null; then \
		echo "file already running (pid $$(cat $(DEV_PID_DIR)/file.pid))"; \
	else \
		cd back/services/file; \
		nohup uv run --no-project --with watchfiles watchfiles --filter python --ignore-paths ".venv,$(CURDIR)/back/shared/gen/python" "$(PY_FILE) -m file_service" . ../../shared/gen/python > $(DEV_LOG_DIR)/file.log 2>&1 & \
		echo "$$!" > $(DEV_PID_DIR)/file.pid; \
		sleep 1; \
		echo "file watcher started (pid $$(cat $(DEV_PID_DIR)/file.pid)) -> $(DEV_LOG_DIR)/file.log"; \
	fi

dev-up-memory: ## Live-reload watcher for the memory service
	@mkdir -p $(DEV_LOG_DIR) $(DEV_PID_DIR)
	@if [ -f $(DEV_PID_DIR)/memory.pid ] && kill -0 $$(cat $(DEV_PID_DIR)/memory.pid) 2>/dev/null; then \
		echo "memory already running (pid $$(cat $(DEV_PID_DIR)/memory.pid))"; \
	else \
		cd back/services/memory; \
		nohup uv run --no-project --with watchfiles watchfiles --filter python --ignore-paths ".venv,$(CURDIR)/back/shared/gen/python" "$(PY_MEMORY) -m memory_service" . ../../shared/gen/python > $(DEV_LOG_DIR)/memory.log 2>&1 & \
		echo "$$!" > $(DEV_PID_DIR)/memory.pid; \
		sleep 1; \
		echo "memory watcher started (pid $$(cat $(DEV_PID_DIR)/memory.pid)) -> $(DEV_LOG_DIR)/memory.log"; \
	fi

# The agent reads bare os.environ and has no dotenv, so without the sourcing below
# the root .env is inert for it and AGENT_DB_URL / OLLAMA_MODEL / OLLAMA_MODELS all
# silently fall back to code defaults. Sourced rather than parsed: every line in
# .env is a comment, blank, or KEY=VALUE with no spaces or shell metacharacters.
# `set -a` exports them to the watcher, and the child it reloads inherits them.
dev-up-agent: ## Live-reload watcher for the agent service
	@mkdir -p $(DEV_LOG_DIR) $(DEV_PID_DIR)
	@if [ -f $(DEV_PID_DIR)/agent.pid ] && kill -0 $$(cat $(DEV_PID_DIR)/agent.pid) 2>/dev/null; then \
		echo "agent already running (pid $$(cat $(DEV_PID_DIR)/agent.pid))"; \
	else \
		cd back/services/agent; \
		if [ -f "$(CURDIR)/.env" ]; then set -a; . "$(CURDIR)/.env"; set +a; fi; \
		nohup uv run --no-project --with watchfiles watchfiles --filter python --ignore-paths ".venv,$(CURDIR)/back/shared/gen/python" "$(PY_AGENT) -m agent_service" . ../../shared/gen/python > $(DEV_LOG_DIR)/agent.log 2>&1 & \
		echo "$$!" > $(DEV_PID_DIR)/agent.pid; \
		sleep 1; \
		echo "agent watcher started (pid $$(cat $(DEV_PID_DIR)/agent.pid)) -> $(DEV_LOG_DIR)/agent.log"; \
	fi

dev-up-front: ## Vite dev server for the frontend
	@mkdir -p $(DEV_LOG_DIR) $(DEV_PID_DIR)
	@if [ -f $(DEV_PID_DIR)/frontend.pid ] && kill -0 $$(cat $(DEV_PID_DIR)/frontend.pid) 2>/dev/null; then \
		echo "frontend already running (pid $$(cat $(DEV_PID_DIR)/frontend.pid))"; \
	else \
		nohup npm --prefix front/Aurora run dev > $(DEV_LOG_DIR)/frontend.log 2>&1 & \
		echo "$$!" > $(DEV_PID_DIR)/frontend.pid; \
		sleep 1; \
		echo "frontend watcher started (pid $$(cat $(DEV_PID_DIR)/frontend.pid)) -> $(DEV_LOG_DIR)/frontend.log"; \
	fi

dev-logs: ## Tail logs of all dev watchers
	tail -f $(DEV_LOG_DIR)/*.log

# Per-service logs: `make dev-log-<service>` tails that watcher only.
# The front watcher writes frontend.log (its pid is frontend.pid), so it gets
# an explicit mapping like every other service.
DEV_LOG_SERVICES     := gateway conversation llm stt tts file memory agent front
DEV_LOG_gateway      := gateway
DEV_LOG_conversation := conversation
DEV_LOG_llm          := llm
DEV_LOG_stt          := stt
DEV_LOG_tts          := tts
DEV_LOG_file         := file
DEV_LOG_memory       := memory
DEV_LOG_agent        := agent
DEV_LOG_front        := frontend

.PHONY: dev-logs $(addprefix dev-log-,$(DEV_LOG_SERVICES))

define dev-log-rule
dev-log-$(1): ## Tail the $(1) dev log
	@tail -f $$(DEV_LOG_DIR)/$(2).log
endef

$(foreach s,$(DEV_LOG_SERVICES),$(eval $(call dev-log-rule,$(s),$(DEV_LOG_$(s)))))

dev-status: ## Show status of all dev watchers
	@for f in $(DEV_PID_DIR)/*.pid; do \
		if [ -f "$$f" ]; then \
			pid=$$(cat "$$f"); \
			if kill -0 "$$pid" 2>/dev/null; then \
				echo "$$(basename $$f .pid): RUNNING (pid $$pid)"; \
			else \
				echo "$$(basename $$f .pid): STOPPED (stale pid $$pid)"; \
			fi; \
		fi; \
	done

dev-stop: ## Stop all dev watchers (postgres container keeps running)
	@for f in $(DEV_PID_DIR)/*.pid; do \
		if [ -f "$$f" ]; then \
			pid=$$(cat "$$f"); \
			if kill -0 "$$pid" 2>/dev/null; then \
				kill "$$pid" 2>/dev/null; \
				echo "stopped $$(basename $$f .pid) (pid $$pid)"; \
			else \
				echo "$$(basename $$f .pid) already stopped"; \
			fi; \
			rm -f "$$f"; \
		fi; \
	done

vet: ## Run go vet on Go modules
	@for m in $(GO_MODULES); do \
		echo "--> go vet ./$$m"; \
		(cd $$m && go vet ./...) || exit 1; \
	done
	@echo "✅ Vet complete"

fmt: ## Format Go and Python sources
	@gofmt -w back/services/gateway/*.go back/services/llm/cmd/server/*.go back/services/conversation/cmd/server/*.go back/shared/gen/go/pb/aurora/*/*/*.go back/shared/gen/go/db/*.go
	@for s in $(PY_SERVICES); do \
		(cd back/services/$$s && uv run ruff format . 2>/dev/null) || true; \
	done
	@echo "✅ Code formatted"