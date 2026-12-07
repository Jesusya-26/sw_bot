CODE := src/sw_bot
CHECK_PATHS := $(CODE) tests
API_CONFIG ?= config.yaml
BOT_CONFIG ?= config.bot.yaml

.PHONY: lint format check test config-example-api config-example-bot run-api run-bot \
	install install-api install-bot install-dev install-dev-pip clean build \
	install-from-build prepare-migration apply-migrations

lint:
	poetry run pylint --persistent=n --fail-under=9.9 --fail-on=F,E $(CODE)

format:
	poetry run isort $(CHECK_PATHS)
	poetry run black $(CHECK_PATHS)

check:
	poetry check --lock
	poetry run isort --check-only $(CHECK_PATHS)
	poetry run black --check $(CHECK_PATHS)
	poetry run pylint --persistent=n --fail-under=9.9 --fail-on=F,E $(CODE)
	poetry run python -m unittest discover -s tests -t . -v

test:
	poetry run python -m unittest discover -s tests -t . -v

config-example-api:
	poetry run sw-api config-example --config_path "$(API_CONFIG)"

config-example-bot:
	poetry run sw-bot config-example --config_path "$(BOT_CONFIG)"

run-api:
	poetry run sw-api launch --config_path "$(API_CONFIG)"

run-bot:
	poetry run sw-bot launch --config_path "$(BOT_CONFIG)"

install:
	python -m pip install .

install-api:
	poetry install -E api

install-bot:
	poetry install -E bot

install-dev:
	poetry install --all-extras --with dev

install-dev-pip:
	python -m pip install -e ".[api,bot]" --group dev

clean:
	python -c "import pathlib, shutil; [path.unlink() for pattern in ('sw_bot-*.whl', 'sw_bot-*.tar.gz') for path in pathlib.Path('dist').glob(pattern) if path.is_file()]; shutil.rmtree('build', ignore_errors=True)"

build:
	poetry build

install-from-build:
	python -c "import pathlib, subprocess, sys; wheels = sorted(pathlib.Path('dist').glob('sw_bot-*.whl')); assert len(wheels) == 1, 'Expected exactly one sw_bot wheel in dist'; subprocess.check_call([sys.executable, '-m', 'pip', 'install', str(wheels[0]) + '[api,bot]'])"

prepare-migration:
	poetry run alembic -c alembic.ini -x config_path="$(API_CONFIG)" revision --autogenerate

apply-migrations:
	poetry run alembic -c alembic.ini -x config_path="$(API_CONFIG)" upgrade head
