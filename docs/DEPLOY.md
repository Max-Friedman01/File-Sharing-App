# Deploying to AWS

How it fits together: GitHub Actions tests the code, builds a Docker image and pushes it to
GitHub Container Registry (GHCR). On pushes to `main` it then connects to an EC2 server over SSH
and restarts the containers with the new image. On the server, Caddy sits in front of the app:
it gets HTTPS certificates automatically and caps upload size.

## Run it locally with Docker

```bash
docker compose up --build
```

Open https://localhost (Caddy uses a self-signed certificate locally, so the browser will warn).
Data lives in the `app-data` Docker volume; `docker compose down -v` deletes it.

## 1. AWS account

1. Create an AWS account and sign in as the root user.
2. Turn on MFA for root: account menu → Security credentials → Assign MFA device.
3. Create a budget alert: Billing → Budgets → Create budget → "Zero spend budget" or a monthly
   cost budget (for example $5) with your email.
4. Create an IAM user for daily use (with MFA) and stop using root.

## 2. EC2 server

1. EC2 → Launch instance: Ubuntu 24.04, `t3.micro` or `t2.micro` (free-tier eligible), 20 GB disk.
2. Create a key pair (ed25519) and download the `.pem` file.
3. Security group, inbound rules:
   - HTTP, port 80, from anywhere (needed for HTTPS certificates)
   - HTTPS, port 443, from anywhere
   - SSH, port 22, from **My IP** only
4. Allocate an Elastic IP and associate it with the instance, so the address doesn't change.
5. SSH in and install Docker:

   ```bash
   ssh -i key.pem ubuntu@<elastic-ip>
   curl -fsSL https://get.docker.com | sudo sh
   sudo usermod -aG docker ubuntu   # then log out and back in
   mkdir ~/app
   ```

## 3. Domain and HTTPS

1. Buy a domain (Route 53, Cloudflare, Namecheap, ...).
2. Add an `A` record pointing the domain (or a subdomain) at the Elastic IP.
3. Caddy requests the certificate the first time it starts with `DOMAIN` set. Nothing else to do.

## 4. GitHub setup

1. After the first push to `main`, make the image public so the server can pull it:
   GitHub profile → Packages → file-sharing-app → Package settings → Change visibility → Public.
2. Repo → Settings → Environments → New environment `production`, then add:
   - Secrets: `EC2_HOST` (the Elastic IP), `EC2_USER` (`ubuntu`), `EC2_SSH_KEY` (contents of the `.pem`)
   - Variables: `DOMAIN` (for example `files.example.com`)
3. Repo → Settings → Variables → add repository variable `DEPLOY_ENABLED` = `true`.

The deploy job is skipped until `DEPLOY_ENABLED` is set.

**SSH from GitHub:** GitHub's runners use changing IP addresses, so with SSH limited to your IP the
deploy job can't connect. Options: open port 22 to everyone but allow key login only (Ubuntu's
default), or use AWS Systems Manager instead of SSH.

## Settings

Environment variables read by `src/config.py`:

| Variable | Default |
| --- | --- |
| `DATA_DIR` | `data/` locally, `/data` in Docker |
| `MAX_FILE_SIZE` | 10485760 (10 MB) |
| `CLEANUP_INTERVAL_SECONDS` | 300 |
| `UPLOAD_RATE_LIMIT` | 10 uploads per IP |
| `UPLOAD_RATE_WINDOW_SECONDS` | 3600 |
