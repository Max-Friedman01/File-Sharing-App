"""Where file records live: a local SQLite database, or a DynamoDB table."""
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import asdict, fields
from pathlib import Path
from typing import Any, Protocol

import config
import security
from models import FileRecord, NoMatchingFileError


class RecordStore(Protocol):
    def save(self, record: FileRecord) -> None: ...
    def increment_downloads(self, share_token: str) -> None: ...
    def get_by_share_token(self, share_token: str) -> FileRecord: ...
    def get_by_manager_token(self, manager_token: str) -> FileRecord: ...
    def delete_by_manager_token(self, manager_token: str) -> str:
        """Delete the record and return its stored_name."""
        ...
    def delete_expired(self, now: int) -> list[str]:
        """Delete records expired at `now` and return their stored_names."""
        ...


SCHEMA = """
CREATE TABLE IF NOT EXISTS files (
    id                  INTEGER PRIMARY KEY,
    stored_name         TEXT NOT NULL UNIQUE,
    original_name       TEXT NOT NULL,
    share_token         TEXT NOT NULL UNIQUE,
    manager_token_hash  TEXT NOT NULL UNIQUE,
    password_hash       TEXT,
    created_at          INTEGER NOT NULL,
    expire_at           INTEGER NOT NULL,
    num_downloads       INTEGER NOT NULL DEFAULT 0,
    size_bytes          INTEGER NOT NULL,
    max_downloads       INTEGER
) STRICT;
"""

FILE_COLUMNS = """
    stored_name, original_name, share_token, manager_token_hash, password_hash,
    created_at, expire_at, num_downloads, size_bytes, max_downloads
"""


class SqliteRecordStore:
    def __init__(self, path: Path = config.DB_PATH) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            conn.execute(SCHEMA)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        # One connection per call: simple and safe across uvicorn's worker threads.
        with closing(sqlite3.connect(self.path)) as conn:
            conn.row_factory = sqlite3.Row
            with conn:  # commit on success, roll back on error
                yield conn

    def save(self, record: FileRecord) -> None:
        with self.connect() as conn:
            conn.execute(
                f"INSERT INTO files ({FILE_COLUMNS}) VALUES ("
                ":stored_name, :original_name, :share_token, :manager_token_hash, :password_hash, "
                ":created_at, :expire_at, :num_downloads, :size_bytes, :max_downloads)",
                asdict(record),
            )

    def increment_downloads(self, share_token: str) -> None:
        with self.connect() as conn:
            cursor = conn.execute(
                "UPDATE files SET num_downloads = num_downloads + 1 WHERE share_token = ?",
                (share_token,),
            )
        if cursor.rowcount == 0:
            raise NoMatchingFileError(f"No such file for {share_token}")

    def delete_by_manager_token(self, manager_token: str) -> str:
        with self.connect() as conn:
            row = conn.execute(
                "DELETE FROM files WHERE manager_token_hash = ? RETURNING stored_name",
                (security.hash_token(manager_token),),
            ).fetchone()
        if row is None:
            raise NoMatchingFileError("No file for this manager token")
        return row["stored_name"]

    def delete_expired(self, now: int) -> list[str]:
        with self.connect() as conn:
            rows = conn.execute(
                "DELETE FROM files WHERE expire_at <= ? RETURNING stored_name", (now,)
            ).fetchall()
        return [row["stored_name"] for row in rows]

    def get_by_share_token(self, share_token: str) -> FileRecord:
        return self._get_one("share_token", share_token, "No file for this share token")

    def get_by_manager_token(self, manager_token: str) -> FileRecord:
        hashed = security.hash_token(manager_token)
        return self._get_one("manager_token_hash", hashed, "No file for this manager token")

    def _get_one(self, column: str, value: str, error: str) -> FileRecord:
        with self.connect() as conn:
            row = conn.execute(
                f"SELECT {FILE_COLUMNS} FROM files WHERE {column} = ?", (value,)
            ).fetchone()
        if row is None:
            raise NoMatchingFileError(error)
        return FileRecord(**dict(row))


MANAGER_INDEX = "manager_token_hash-index"
RECORD_FIELDS = [f.name for f in fields(FileRecord)]


class DynamoRecordStore:
    """Table key: share_token. A global secondary index on manager_token_hash finds records
    for the manage page. DynamoDB's TTL on expire_at is a backstop for the cleanup loop."""

    def __init__(self, table_name: str, resource: Any = None) -> None:
        if resource is None:
            import boto3
            resource = boto3.resource("dynamodb")
        self.table = resource.Table(table_name)
        self.errors = self.table.meta.client.exceptions

    @staticmethod
    def _to_record(item: dict[str, Any]) -> FileRecord:
        def plain(value: Any) -> Any:
            return int(value) if value is not None and not isinstance(value, str) else value
        return FileRecord(**{name: plain(item.get(name)) for name in RECORD_FIELDS})

    def save(self, record: FileRecord) -> None:
        item = {k: v for k, v in asdict(record).items() if v is not None}
        self.table.put_item(Item=item, ConditionExpression="attribute_not_exists(share_token)")

    def increment_downloads(self, share_token: str) -> None:
        try:
            self.table.update_item(
                Key={"share_token": share_token},
                UpdateExpression="ADD num_downloads :one",
                ConditionExpression="attribute_exists(share_token)",
                ExpressionAttributeValues={":one": 1},
            )
        except self.errors.ConditionalCheckFailedException:
            raise NoMatchingFileError(f"No such file for {share_token}") from None

    def get_by_share_token(self, share_token: str) -> FileRecord:
        item = self.table.get_item(Key={"share_token": share_token}, ConsistentRead=True).get("Item")
        if item is None:
            raise NoMatchingFileError("No file for this share token")
        return self._to_record(item)

    def _find_share_token(self, manager_token: str) -> str:
        from boto3.dynamodb.conditions import Key
        response = self.table.query(
            IndexName=MANAGER_INDEX,
            KeyConditionExpression=Key("manager_token_hash").eq(security.hash_token(manager_token)),
        )
        if not response["Items"]:
            raise NoMatchingFileError("No file for this manager token")
        return response["Items"][0]["share_token"]

    def get_by_manager_token(self, manager_token: str) -> FileRecord:
        # The index is eventually consistent, so read the record itself from the table.
        return self.get_by_share_token(self._find_share_token(manager_token))

    def delete_by_manager_token(self, manager_token: str) -> str:
        share_token = self._find_share_token(manager_token)
        try:
            response = self.table.delete_item(
                Key={"share_token": share_token},
                ConditionExpression="attribute_exists(share_token)",
                ReturnValues="ALL_OLD",
            )
        except self.errors.ConditionalCheckFailedException:
            raise NoMatchingFileError("No file for this manager token") from None
        return response["Attributes"]["stored_name"]

    def delete_expired(self, now: int) -> list[str]:
        from boto3.dynamodb.conditions import Attr
        deleted = []
        scan_args: dict[str, Any] = {
            "FilterExpression": Attr("expire_at").lte(now),
            "ProjectionExpression": "share_token",
        }
        while True:
            page = self.table.scan(**scan_args)
            for item in page["Items"]:
                try:
                    old = self.table.delete_item(
                        Key={"share_token": item["share_token"]},
                        ConditionExpression=Attr("expire_at").lte(now),
                        ReturnValues="ALL_OLD",
                    )
                except self.errors.ConditionalCheckFailedException:
                    continue  # already deleted, by the manage page or another pass
                deleted.append(old["Attributes"]["stored_name"])
            if "LastEvaluatedKey" not in page:
                return deleted
            scan_args["ExclusiveStartKey"] = page["LastEvaluatedKey"]


def default_store() -> RecordStore:
    if config.DYNAMODB_TABLE:
        return DynamoRecordStore(config.DYNAMODB_TABLE)
    return SqliteRecordStore()
