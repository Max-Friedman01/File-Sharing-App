FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DATA_DIR=/data

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY src/ ./src/

# Run as a normal user, not root
RUN useradd --create-home appuser && mkdir -p /data && chown appuser /data
USER appuser

VOLUME ["/data"]
EXPOSE 8000

# --proxy-headers makes links use https:// when behind Caddy.
# Trusting all forwarders is safe only because port 8000 is not published to the internet.
CMD ["uvicorn", "main:app", "--app-dir", "src", "--host", "0.0.0.0", "--port", "8000", \
     "--proxy-headers", "--forwarded-allow-ips", "*"]
