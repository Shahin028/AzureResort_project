FROM python:3.11-slim

WORKDIR /app

# Install system curl for container healthcheck
RUN apt-get update && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

COPY bff/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY bff/app /app/app
COPY bff/tests /app/tests
COPY scripts /app/scripts

# Directory for encrypted guest ID uploads
RUN mkdir -p /app/encrypted_ids

ENV PYTHONPATH=/app
EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
