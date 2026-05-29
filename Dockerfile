FROM ghcr.io/astral-sh/uv:python3.12-alpine

WORKDIR /app

ENV PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

# Resolve the (currently empty) runtime env from the lockfile in a cached layer.
# --no-dev drops dev-only tools like ruff; --frozen fails if the lock is stale.
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev --no-install-project

COPY serve.py ./

EXPOSE 8765

CMD ["uv", "run", "--no-dev", "serve.py", "--host", "0.0.0.0", "--port", "8765"]
