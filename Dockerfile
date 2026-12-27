# hk-regtech-mcp: MCP server over stdio.
#
# The default command starts the nine tools without governance:
#   docker run -i --rm IMAGE
# Governed mode needs TRUST_BROKER_SIGNING_KEY, TRUST_BROKER_AGENT_TOKEN and a
# registry in /data. See README, "Run the governed MCP server".
FROM python:3.12-slim

# The MCP Registry reads this label to verify who owns the image.
# It must match "name" in server.json.
LABEL io.modelcontextprotocol.server.name="io.github.serena-ai-architect/hk-regtech-mcp" \
      org.opencontainers.image.title="hk-regtech-mcp" \
      org.opencontainers.image.description="Agent Registry and Trust Broker for MCP tools, with Hong Kong regulatory tools behind it." \
      org.opencontainers.image.source="https://github.com/serena-ai-architect/hk-regtech-mcp" \
      org.opencontainers.image.licenses="Apache-2.0"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    TRUST_BROKER_DB=/data/trust_broker.db

WORKDIR /app

# Dependencies first, so a source edit does not rebuild this layer.
COPY pyproject.toml ./
RUN pip install uv && uv pip install --system --no-cache -r pyproject.toml

COPY . .

# The Trust Broker keeps its registry, approvals and audit log in SQLite.
# Mount a volume at /data to keep them between runs.
RUN useradd --create-home --uid 10001 app \
    && mkdir -p /data \
    && chown -R app:app /app /data
USER app
VOLUME ["/data"]

ENTRYPOINT ["python", "main.py"]
CMD ["mcp"]
