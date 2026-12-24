from pathlib import Path
import os

DATA_DIR = Path(os.environ.get("DATA_DIR", Path(__file__).resolve().parent.parent / "data"))

DB_PATH = DATA_DIR / "files.db"

FILES_PATH = DATA_DIR / "uploads"

MAX_FILE_SIZE = int(os.environ.get("MAX_FILE_SIZE", str(10 * 1024 * 1024)))

EXPIRY_OPTIONS = {
    60: "1 minute",
    60 * 60: "1 hour",
    60 * 60 * 12: "12 hours",
    60 * 60 * 24: "1 day",
    60 * 60 * 24 * 3: "3 days",
    60 * 60 * 24 * 7: "7 days"
}

CLEANUP_INTERVAL_SECONDS = int(os.environ.get("CLEANUP_INTERVAL_SECONDS", "300"))

UPLOAD_RATE_LIMIT = int(os.environ.get("UPLOAD_RATE_LIMIT", "10"))

UPLOAD_RATE_WINDOW_SECONDS = int(os.environ.get("UPLOAD_RATE_WINDOW_SECONDS", "3600"))

# Set both to store files in S3 and records in DynamoDB; leave unset for a local folder and SQLite.
S3_BUCKET = os.environ.get("S3_BUCKET", "")

DYNAMODB_TABLE = os.environ.get("DYNAMODB_TABLE", "")

# Set when the app runs behind CloudFront: client IP and https come from CloudFront's headers.
# Only safe when nothing but CloudFront can reach the app.
BEHIND_CLOUDFRONT = os.environ.get("BEHIND_CLOUDFRONT", "") == "1"
