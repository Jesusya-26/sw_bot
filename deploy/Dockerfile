FROM python:3.12-slim AS builder

ARG POETRY_VERSION=2.4.1
ENV POETRY_NO_INTERACTION=1 \
    POETRY_VIRTUALENVS_IN_PROJECT=true \
    POETRY_INSTALLER_ONLY_BINARY=:all: \
    PIP_DISABLE_PIP_VERSION_CHECK=1

RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --only-binary=:all: "poetry==${POETRY_VERSION}"

WORKDIR /app
COPY pyproject.toml poetry.lock README.md ./
RUN --mount=type=cache,target=/root/.cache/pypoetry \
    poetry check --lock \
    && poetry install --only main --all-extras --no-root --no-ansi

COPY src ./src
RUN poetry build --format wheel --output /tmp/wheels \
    && .venv/bin/python -m pip install --no-deps --no-cache-dir /tmp/wheels/*.whl \
    && .venv/bin/python -m pip check

FROM python:3.12-slim AS runtime

ENV PATH="/app/.venv/bin:${PATH}" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    CONFIG_PATH=/app/config.yaml

RUN groupadd --gid 1500 uvicorn \
    && useradd --gid 1500 --uid 1500 --create-home uvicorn \
    && mkdir -p /app/logs \
    && chown uvicorn:uvicorn /app/logs

WORKDIR /app
COPY --from=builder /app/.venv /app/.venv
COPY alembic.ini ./

USER uvicorn
CMD ["sw-api", "launch"]
