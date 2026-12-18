# Same Python as the local venv; "slim" is a small Debian base.
FROM python:3.12.8-slim

# Send print() output to the logs right away instead of buffering it.
ENV PYTHONUNBUFFERED=1

# Repo root inside the container: .env and data/documents are read relative to it.
WORKDIR /app

# psycopg2 builds from source: it needs a C compiler, the C library headers and the libpq headers.
RUN apt-get update \
    && apt-get install -y --no-install-recommends gcc libc6-dev libpq-dev \
    && rm -rf /var/lib/apt/lists/*

# Dependencies before code, so a code change doesn't reinstall them.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# The code and the source docs; .dockerignore decides what stays out.
COPY . .

# Run as a normal user, not root.
RUN useradd --create-home appuser
USER appuser

EXPOSE 8000

# Create the extension and tables (safe to repeat), then start the API.
# exec makes uvicorn the main process, so it gets Docker's stop signal.
CMD ["sh", "-c", "python -m scripts.init_db && exec uvicorn app.main:app --host 0.0.0.0 --port 8000"]
