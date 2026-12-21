FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md ./
COPY tribalpilot ./tribalpilot
RUN pip install --no-cache-dir .
EXPOSE 8200
CMD ["uvicorn", "tribalpilot.api.app:app", "--host", "0.0.0.0", "--port", "8200"]
