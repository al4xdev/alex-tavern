FROM ghcr.io/astral-sh/uv:python3.14-alpine AS builder
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
WORKDIR /app

# Copy dependency files first to leverage Docker layer caching
COPY uv.lock pyproject.toml /app/

RUN uv sync --frozen --no-install-project --no-dev

COPY . /app

RUN uv sync --frozen --no-dev

# start.sh --docker runs the container as the host user (not appuser) so the mounted data
# directory keeps host ownership; the application tree must therefore be world-readable
# whatever modes the build context had.
RUN chmod -R a+rX /app

FROM python:3.14-alpine

RUN addgroup -g 10001 -S appgroup && \
    adduser -u 10001 -S appuser -G appgroup

WORKDIR /app

COPY --from=builder --chown=appuser:appgroup /app /app

RUN mkdir -p /app/.data && chown -R appuser:appgroup /app/.data

RUN chmod +x /app/start.sh

# The server reads its bind address from HOST and PORT.
ENV PATH="/app/.venv/bin:$PATH" HOST="0.0.0.0" PORT="8889"

EXPOSE 8889

VOLUME [ "/app/.data" ]

USER appuser

ENTRYPOINT ["/app/start.sh", "--entrypoint"]

# Run the supervisor so Experience/plugin switches replace the Python child (exit 75) and a
# plugin blamed at boot is retried without it (exit 76).
CMD ["python", "-m", "backend_frontend.http.supervisor"]
