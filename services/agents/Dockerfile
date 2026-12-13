FROM python:3.13-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

COPY services/agents/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY services/agents/app /app/app
COPY services/agents/tests /app/tests

RUN useradd -r -u 1001 -m appuser && chown -R appuser:appuser /app

ENV PYTHONPATH=/app
EXPOSE 8001
USER appuser

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8001"]
