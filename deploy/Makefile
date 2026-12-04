.PHONY: up build down validate

up: build
	docker compose up --no-build -d

build:
	docker compose build api minio minio-init

validate:
	docker compose config --quiet

down:
	docker compose down
