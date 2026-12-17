SHELL := /bin/bash

COMPOSE_PROD = docker compose -f docker-compose.yml -f docker-compose.prod.yml

.PHONY: migrate seed demo-seed test revision prod-up prod-migrate

migrate:
	./scripts/migrate.sh

seed:
	./scripts/seed.sh

demo-seed:
	./scripts/seed_demo.sh $(ARGS)

test:
	./scripts/test.sh $(ARGS)

revision:
	./scripts/revision.sh "$(m)"

prod-up:
	$(COMPOSE_PROD) up -d --build

prod-migrate:
	$(COMPOSE_PROD) run --rm --build migrate
