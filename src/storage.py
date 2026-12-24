"""Where uploaded file contents live: a local folder, or an S3 bucket."""
from collections.abc import Iterator
from pathlib import Path
from tempfile import SpooledTemporaryFile
from typing import Any, BinaryIO, Protocol

import config
from models import FileTooLargeError

CHUNK_SIZE = 1024 * 1024


class FileStore(Protocol):
    def save(self, source: BinaryIO, stored_name: str, max_size: int = config.MAX_FILE_SIZE) -> int:
        """Store the file and return its size. Raises FileTooLargeError, leaving nothing behind."""
        ...

    def open(self, stored_name: str) -> Iterator[bytes]:
        """Stream the file's bytes. Raises FileNotFoundError if it is missing."""
        ...

    def delete(self, stored_name: str) -> bool:
        """Delete the file. Returns False if it did not exist."""
        ...


class Writable(Protocol):
    def write(self, data: bytes, /) -> int: ...


def copy_limited(source: BinaryIO, destination: Writable, max_size: int) -> int:
    num_bytes = 0
    while chunk := source.read(CHUNK_SIZE):
        num_bytes += len(chunk)
        if num_bytes > max_size:
            raise FileTooLargeError(f"File over max bytes of {max_size}")
        destination.write(chunk)
    return num_bytes


class LocalFileStore:
    def __init__(self, folder: Path = config.FILES_PATH) -> None:
        self.folder = folder

    def path(self, stored_name: str) -> Path:
        return self.folder / stored_name

    def save(self, source: BinaryIO, stored_name: str, max_size: int = config.MAX_FILE_SIZE) -> int:
        self.folder.mkdir(parents=True, exist_ok=True)
        path = self.path(stored_name)
        try:
            with open(path, "xb") as f:
                return copy_limited(source, f, max_size)
        except FileTooLargeError:
            path.unlink(missing_ok=True)
            raise

    def open(self, stored_name: str) -> Iterator[bytes]:
        f = open(self.path(stored_name), "rb")  # raises FileNotFoundError before streaming starts

        def chunks() -> Iterator[bytes]:
            with f:
                while chunk := f.read(CHUNK_SIZE):
                    yield chunk

        return chunks()

    def delete(self, stored_name: str) -> bool:
        try:
            self.path(stored_name).unlink()
        except FileNotFoundError:
            return False
        return True


class S3FileStore:
    def __init__(self, bucket: str, client: Any = None) -> None:
        if client is None:
            import boto3
            client = boto3.client("s3")
        self.bucket = bucket
        self.client = client

    def save(self, source: BinaryIO, stored_name: str, max_size: int = config.MAX_FILE_SIZE) -> int:
        # Check the size before anything reaches S3, so a too-large upload leaves nothing behind.
        with SpooledTemporaryFile(max_size=CHUNK_SIZE * 8) as buffer:
            size = copy_limited(source, buffer, max_size)
            buffer.seek(0)
            self.client.upload_fileobj(buffer, self.bucket, stored_name)
        return size

    def open(self, stored_name: str) -> Iterator[bytes]:
        try:
            response = self.client.get_object(Bucket=self.bucket, Key=stored_name)
        except self.client.exceptions.NoSuchKey:
            raise FileNotFoundError(stored_name) from None
        body = response["Body"]

        def chunks() -> Iterator[bytes]:
            try:
                yield from body.iter_chunks(CHUNK_SIZE)
            finally:
                body.close()

        return chunks()

    def delete(self, stored_name: str) -> bool:
        # S3 deletes succeed whether or not the object exists, so check first for the log message.
        try:
            self.client.head_object(Bucket=self.bucket, Key=stored_name)
        except self.client.exceptions.ClientError as e:
            if e.response["Error"]["Code"] in ("404", "NoSuchKey"):
                return False
            raise
        self.client.delete_object(Bucket=self.bucket, Key=stored_name)
        return True


def default_store() -> FileStore:
    if config.S3_BUCKET:
        return S3FileStore(config.S3_BUCKET)
    return LocalFileStore()
