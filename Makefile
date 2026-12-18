COMPOSE_PROJECT_NAME ?= nimbusdesk-agent
CONFIG ?= baseline
CONCURRENCY ?= 1
AGENT_PORT ?= 8000
export COMPOSE_PROJECT_NAME CONFIG AGENT_PORT

.PHONY: env up down clean health seed test release-check eval load rebuild-memory

env:
	python3 tools/init_env.py

up: env
	docker compose up -d --build --wait --wait-timeout 180

down:
	docker compose down --remove-orphans

clean:
	COMPOSE_PROJECT_NAME=nimbusdesk-agent docker compose down -v --remove-orphans
	COMPOSE_PROJECT_NAME=nimbusdesk-contract docker compose down -v --remove-orphans

health:
	curl -fsS http://127.0.0.1:$(AGENT_PORT)/health
	@echo

seed:
	docker compose exec -T agent python -m nimbus.seed

rebuild-memory:
	docker compose exec -T agent python -m nimbus.seed --rebuild-memory

test: env
	COMPOSE_PROJECT_NAME=nimbusdesk-contract AGENT_PORT=8010 LLM_MODE=fake DOMAIN_TEST_HOOKS=1 \
		docker compose down -v --remove-orphans
	COMPOSE_PROJECT_NAME=nimbusdesk-contract AGENT_PORT=8010 LLM_MODE=fake DOMAIN_TEST_HOOKS=1 \
		docker compose up -d --build --wait --wait-timeout 180
	COMPOSE_PROJECT_NAME=nimbusdesk-contract docker compose exec -T agent python -m nimbus.seed
	COMPOSE_PROJECT_NAME=nimbusdesk-contract docker compose exec -T agent python -m pytest -q tests
	COMPOSE_PROJECT_NAME=nimbusdesk-contract docker compose down -v --remove-orphans

release-check: test

eval:
	DOMAIN_TEST_HOOKS=1 CONFIG=$(CONFIG) docker compose up -d --no-deps --force-recreate --wait domain agent
	docker compose exec -T agent python -m nimbus.evaluate
	DOMAIN_TEST_HOOKS=0 docker compose up -d --no-deps --force-recreate --wait domain

load:
	CONFIG=$(CONFIG) docker compose up -d --no-deps --force-recreate --wait agent
	docker compose exec -T agent python -m nimbus.load --concurrency $(CONCURRENCY)
