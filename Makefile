
SHELL := /bin/bash

.PHONY: up down logs plan apply build

up:
	docker compose up -d

down:
	docker compose down

logs:
	docker compose logs -f

plan:
	docker compose run --rm provisioner --plan

apply:
	docker compose run --rm provisioner --apply

build:
	docker compose build --no-cache
