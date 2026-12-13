FROM python:3.13-slim

WORKDIR /app

# Install system curl for container healthcheck
RUN apt-get update && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

COPY bff/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY bff/app /app/app
COPY bff/tests /app/tests
COPY scripts /app/scripts

# Directory for encrypted guest ID uploads & non-root runtime user
RUN useradd -r -u 1001 -m appuser && mkdir -p /app/encrypted_ids && chown -R appuser:appuser /app

ENV PYTHONPATH=/app
EXPOSE 8000
USER appuser

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
