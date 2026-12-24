import io
import time

import boto3
import pytest
from moto import mock_aws

import db
import security
import storage
from models import FileRecord, FileTooLargeError, NoMatchingFileError
from ratelimit import RateLimiter

TABLE = "files-test"
BUCKET = "files-test-bucket"


@pytest.fixture
def aws(monkeypatch):
    monkeypatch.setenv("AWS_DEFAULT_REGION", "eu-west-2")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    with mock_aws():
        dynamodb = boto3.resource("dynamodb")
        dynamodb.create_table(
            TableName=TABLE,
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[
                {"AttributeName": "share_token", "AttributeType": "S"},
                {"AttributeName": "manager_token_hash", "AttributeType": "S"},
            ],
            KeySchema=[{"AttributeName": "share_token", "KeyType": "HASH"}],
            GlobalSecondaryIndexes=[{
                "IndexName": db.MANAGER_INDEX,
                "KeySchema": [{"AttributeName": "manager_token_hash", "KeyType": "HASH"}],
                "Projection": {"ProjectionType": "KEYS_ONLY"},
            }],
        )
        s3 = boto3.client("s3")
        s3.create_bucket(Bucket=BUCKET, CreateBucketConfiguration={"LocationConstraint": "eu-west-2"})
        yield dynamodb, s3


@pytest.fixture(params=["local", "aws"])
def stores(request, tmp_path):
    if request.param == "local":
        return db.SqliteRecordStore(tmp_path / "test.db"), storage.LocalFileStore(tmp_path / "uploads")
    dynamodb, s3 = request.getfixturevalue("aws")
    return db.DynamoRecordStore(TABLE, dynamodb), storage.S3FileStore(BUCKET, s3)


def test_full_file_lifecycle(stores):
    records, files = stores
    now = int(time.time())

    share_token = security.generate_share_code()
    manager_token = security.generate_manager_token()
    stored_name = security.generate_stored_name()

    size = files.save(io.BytesIO(b"hello world"), stored_name)

    record = FileRecord(
        stored_name=stored_name,
        original_name="hello.txt",
        share_token=share_token,
        manager_token_hash=security.hash_token(manager_token),
        password_hash=security.hash_password("sunflower42"),
        created_at=now,
        expire_at=now + 24 * 60 * 60,
        size_bytes=size,
        max_downloads=3,
    )
    records.save(record)

    found = records.get_by_share_token(share_token)
    assert found == record
    assert found.password_hash is not None
    assert not security.verify_password(found.password_hash, "wrong")
    assert security.verify_password(found.password_hash, "sunflower42")

    records.increment_downloads(share_token)
    assert b"".join(files.open(found.stored_name)) == b"hello world"

    managed = records.get_by_manager_token(manager_token)
    assert managed.num_downloads == 1

    assert records.delete_expired(now) == []
    next_week = now + 7 * 24 * 60 * 60
    for name in records.delete_expired(next_week):
        assert files.delete(name)

    with pytest.raises(NoMatchingFileError):
        records.get_by_share_token(share_token)
    with pytest.raises(FileNotFoundError):
        files.open(stored_name)
    assert not files.delete(stored_name)


def test_delete_by_manager_token(stores):
    records, _ = stores
    manager_token = security.generate_manager_token()
    record = FileRecord(
        stored_name="stored", original_name="a.txt", share_token="share",
        manager_token_hash=security.hash_token(manager_token), password_hash=None,
        created_at=0, expire_at=10, size_bytes=1, max_downloads=None,
    )
    records.save(record)
    assert records.get_by_manager_token(manager_token) == record
    assert records.delete_by_manager_token(manager_token) == "stored"
    with pytest.raises(NoMatchingFileError):
        records.delete_by_manager_token(manager_token)
    with pytest.raises(NoMatchingFileError):
        records.increment_downloads("share")


def test_too_large_file_leaves_nothing_behind(stores):
    _, files = stores
    with pytest.raises(FileTooLargeError):
        files.save(io.BytesIO(b"x" * 100), "big", max_size=10)
    with pytest.raises(FileNotFoundError):
        files.open("big")


def test_rate_limiter_blocks_then_recovers():
    limiter = RateLimiter(limit=2, window=60)
    assert limiter.allow("1.2.3.4", now=0)
    assert limiter.allow("1.2.3.4", now=1)
    assert not limiter.allow("1.2.3.4", now=2)
    assert limiter.allow("5.6.7.8", now=2)
    assert limiter.allow("1.2.3.4", now=61)
