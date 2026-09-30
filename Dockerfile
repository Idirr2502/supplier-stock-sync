# One image for every demo service: data generator, mock BaseLinker API and the sync runner.
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.12 /uv /usr/local/bin/uv
ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 UV_PYTHON_DOWNLOADS=never \
    PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1

WORKDIR /app
# Dependencies first, so code changes do not reinstall them.
COPY pyproject.toml uv.lock README.md LICENSE ./
RUN uv sync --frozen --no-dev --group mock --group demo --no-install-project

COPY src/ src/
COPY mock_api/ mock_api/
COPY suppliers/ suppliers/
COPY config/ config/
COPY tools/ tools/
RUN uv sync --frozen --no-dev --group mock --group demo

RUN useradd --create-home --uid 10001 app && mkdir /data /sync && chown app /data /sync
USER app
CMD ["stocksync", "--help"]
