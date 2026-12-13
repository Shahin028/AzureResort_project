FROM python:3.13-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

COPY services/pms-mock/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY services/pms-mock/app /app/app
COPY services/pms-mock/tests /app/tests

RUN useradd -r -u 1001 -m appuser && mkdir -p /app/outbox_queue && chown -R appuser:appuser /app

ENV PYTHONPATH=/app
EXPOSE 8002
USER appuser

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8002"]
