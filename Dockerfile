FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md ./
COPY tribalpilot ./tribalpilot
# which LLM provider adapters get baked in — the TRIBALPILOT_LLM_*
# runtime env picks from what's installed; "all" builds a universal
# image (docker compose passes TRIBALPILOT_LLM_PROVIDER by default)
ARG LLM_PROVIDERS=ollama
RUN pip install --no-cache-dir ".[${LLM_PROVIDERS}]"
EXPOSE 8200
CMD ["uvicorn", "tribalpilot.api.app:app", "--host", "0.0.0.0", "--port", "8200"]
