FROM python:3.11-slim

WORKDIR /app

# Install system deps
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml .
RUN pip install --no-cache-dir networkx numpy pydantic fastapi uvicorn websockets python-jose passlib

COPY rescuesync/ ./rescuesync/
COPY run_api.py run_simulation.py run_protocol_test.py ./

EXPOSE 8000

CMD ["python3", "run_api.py"]
