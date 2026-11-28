# Full MANU Code Atlas (uploads, scans, worker) for a host with a persistent disk: Render, Railway, Fly.io, a VPS.
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
RUN useradd -m atlas && mkdir -p /data && chown atlas /data
USER atlas
# /data must be a persistent volume. Set ATLAS_ACCESS_TOKEN (the password in the link) and ATLAS_ALLOWED_HOSTS.
ENV ATLAS_DATA_DIR=/data ATLAS_BEHIND_PROXY=1 PYTHONUNBUFFERED=1
EXPOSE 8642
CMD ["sh", "-c", "python manage.py atlas_serve --host 0.0.0.0 --port ${PORT:-8642} --no-browser"]
