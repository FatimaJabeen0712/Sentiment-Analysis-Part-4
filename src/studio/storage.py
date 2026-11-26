"""File storage: local disk by default, Cloudflare R2 (S3-compatible, free tier) when configured.

Keys look like ``users/<id>/images/<uuid>.jpg``. Users never choose a key, so one user cannot read
another's files; every lookup also checks ownership in the database (see service.py).
"""
from __future__ import annotations

import io
import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import BinaryIO, Iterator

from config import STUDIO_DIR, get_secret


class StorageError(Exception):
    pass


class LocalStorage:
    kind = "local"
    label = "Local disk (data/studio/media)"

    def __init__(self, root: Path | None = None):
        self.root = Path(root or STUDIO_DIR / "media").resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        p = (self.root / key).resolve()
        if self.root not in p.parents:
            raise StorageError("Invalid storage key.")
        return p

    def put(self, key: str, data: bytes | BinaryIO, content_type: str = "application/octet-stream") -> None:
        p = self._path(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "wb") as fh:
            if isinstance(data, (bytes, bytearray)):
                fh.write(data)
            else:
                shutil.copyfileobj(data, fh, 1024 * 1024)

    def get_bytes(self, key: str) -> bytes:
        try:
            return self._path(key).read_bytes()
        except FileNotFoundError as exc:
            raise StorageError("File not found in storage.") from exc

    @contextmanager
    def open_path(self, key: str) -> Iterator[Path]:
        p = self._path(key)
        if not p.is_file():
            raise StorageError("File not found in storage.")
        yield p

    def delete(self, key: str) -> None:
        try:
            self._path(key).unlink()
        except FileNotFoundError:
            pass

    def preview(self, key: str, expires: int = 3600) -> str | None:
        p = self._path(key)
        return str(p) if p.is_file() else None


class R2Storage:
    kind = "r2"

    def __init__(self, account_id: str, access_key: str, secret_key: str, bucket: str, client=None):
        self.bucket = bucket
        self.label = f"Cloudflare R2 (bucket {bucket})"
        if client is None:
            try:
                import boto3
                from botocore.config import Config
            except ImportError as exc:
                raise StorageError("Cloudflare R2 needs boto3: run  pip install boto3") from exc
            client = boto3.client("s3", endpoint_url=f"https://{account_id}.r2.cloudflarestorage.com",
                                  aws_access_key_id=access_key, aws_secret_access_key=secret_key,
                                  region_name="auto", config=Config(signature_version="s3v4",
                                                                    retries={"max_attempts": 3}))
        self.client = client

    def put(self, key: str, data: bytes | BinaryIO, content_type: str = "application/octet-stream") -> None:
        body = io.BytesIO(data) if isinstance(data, (bytes, bytearray)) else data
        try:
            self.client.upload_fileobj(body, self.bucket, key, ExtraArgs={"ContentType": content_type})
        except Exception as exc:  # noqa: BLE001 - botocore errors vary
            raise StorageError(f"R2 upload failed: {type(exc).__name__}") from exc

    def get_bytes(self, key: str) -> bytes:
        try:
            return self.client.get_object(Bucket=self.bucket, Key=key)["Body"].read()
        except Exception as exc:  # noqa: BLE001
            raise StorageError(f"R2 download failed: {type(exc).__name__}") from exc

    @contextmanager
    def open_path(self, key: str) -> Iterator[Path]:
        """Download to a temporary file (for the YouTube upload) and delete it afterwards."""
        tmp = tempfile.mkdtemp(prefix="studio_")
        path = Path(tmp) / "media"
        try:
            self.client.download_file(self.bucket, key, str(path))
            yield path
        except StorageError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise StorageError(f"R2 download failed: {type(exc).__name__}") from exc
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def delete(self, key: str) -> None:
        try:
            self.client.delete_object(Bucket=self.bucket, Key=key)
        except Exception as exc:  # noqa: BLE001
            raise StorageError(f"R2 delete failed: {type(exc).__name__}") from exc

    def preview(self, key: str, expires: int = 3600) -> str | None:
        try:
            return self.client.generate_presigned_url("get_object", Params={"Bucket": self.bucket, "Key": key},
                                                      ExpiresIn=expires)
        except Exception:  # noqa: BLE001
            return None


def r2_configured() -> bool:
    return all(get_secret(n) for n in ("R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "R2_BUCKET"))


def get_storage():
    """R2 when all four R2 settings exist, otherwise local disk."""
    if r2_configured():
        return R2Storage(get_secret("R2_ACCOUNT_ID"), get_secret("R2_ACCESS_KEY_ID"),
                         get_secret("R2_SECRET_ACCESS_KEY"), get_secret("R2_BUCKET"))
    return LocalStorage()
