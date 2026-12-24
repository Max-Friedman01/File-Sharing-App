# Deploying to AWS

How it fits together:

```
browser --HTTPS--> CloudFront --HTTP--> EC2 (t3.micro, Docker) --> S3 (file contents)
                                                                --> DynamoDB (file records)
```

- **CloudFront** gives the app an HTTPS address (`https://xxxx.cloudfront.net`) without a domain.
- **EC2** runs the Docker image from **ECR**. Its security group only accepts traffic from
  CloudFront, and it has no SSH port: commands go through AWS Systems Manager (SSM).
- **S3** holds uploaded files and **DynamoDB** holds records, so the instance keeps no data and
  can be replaced at any time. A DynamoDB TTL and an S3 lifecycle rule (8 days) clean up anything
  the app's own cleanup loop misses.

Everything is defined in [`deploy/cloudformation.yml`](../deploy/cloudformation.yml).

## Run it locally with Docker

Without `S3_BUCKET`/`DYNAMODB_TABLE` the app uses a local folder and SQLite, so this needs no AWS:

```bash
docker compose up --build
```

Open https://localhost (Caddy uses a self-signed certificate locally, so the browser will warn).
Data lives in the `app-data` Docker volume; `docker compose down -v` deletes it.

## Deploy

Needs the AWS CLI (v2.32+) and Docker running.

```bash
aws configure set region eu-west-2
aws login                 # sign in through the browser
./deploy/deploy.sh        # optional argument: stack name, default file-share-app
```

The script creates or updates the CloudFormation stack, builds and pushes the image to ECR, restarts
the container through SSM, and prints the URL. The first run takes about 10 minutes, mostly
CloudFront. Run it again to deploy new code.

Useful commands:

```bash
# App logs
aws logs tail /file-share-app/app --follow
# Shell on the instance (needs the Session Manager plugin for the AWS CLI)
aws ssm start-session --target <InstanceId from the stack outputs>
# Delete everything except the bucket and table, which are kept so data isn't lost by accident
aws cloudformation delete-stack --stack-name file-share-app
```

Cost: roughly $12-13 a month (t3.micro, its public IPv4 address, an 8 GB disk) plus a few cents for
S3, DynamoDB and CloudFront at low traffic. Free-tier credits may cover it. Set a budget alert in
Billing → Budgets.

## Settings

Environment variables read by `src/config.py`:

| Variable | Default |
| --- | --- |
| `DATA_DIR` | `data/` locally, `/data` in Docker |
| `S3_BUCKET` | unset: files go in `DATA_DIR/uploads` |
| `DYNAMODB_TABLE` | unset: records go in SQLite at `DATA_DIR/files.db` |
| `BEHIND_CLOUDFRONT` | unset; `1` takes client IP and https from CloudFront's headers |
| `MAX_FILE_SIZE` | 10485760 (10 MB) |
| `CLEANUP_INTERVAL_SECONDS` | 300 |
| `UPLOAD_RATE_LIMIT` | 10 uploads per IP |
| `UPLOAD_RATE_WINDOW_SECONDS` | 3600 |
