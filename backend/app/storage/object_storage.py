import os
from pathlib import Path

import urllib3
from dotenv import load_dotenv
from minio import Minio
from minio.error import S3Error


class StorageError(Exception):
    """Base exception for object storage operations."""


class ObjectNotFoundError(StorageError):
    """Raised when an object cannot be found."""


class ObjectStorage:
    def __init__(self, client: Minio, bucket: str) -> None:
        self.client = client
        self.bucket = bucket

    def check_connection(self) -> bool:
        return self.client.bucket_exists(bucket_name=self.bucket)

    def upload_file(
        self,
        file_path: Path,
        object_name: str,
        content_type: str = "application/octet-stream",
    ) -> None:
        try:
            self.client.fput_object(
                bucket_name=self.bucket,
                object_name=object_name,
                file_path=str(file_path),
                content_type=content_type,
            )
        except S3Error as exc:
            raise StorageError(f"Upload failed: {exc.code}") from exc

    def download_file(self, object_name: str, destination: Path) -> None:
        try:
            self.client.fget_object(
                bucket_name=self.bucket,
                object_name=object_name,
                file_path=str(destination),
            )
        except S3Error as exc:
            if exc.code == "NoSuchKey":
                raise ObjectNotFoundError(f"Object not found: {object_name}") from exc
            raise StorageError(f"Download failed: {exc.code}") from exc

    def delete_file(self, object_name: str) -> None:
        try:
            self.client.remove_object(bucket_name=self.bucket, object_name=object_name)
        except S3Error as exc:
            raise StorageError(f"Deletion failed: {exc.code}") from exc


def get_storage() -> ObjectStorage:
    load_dotenv()

    # Plusieurs workers partagent ce client. Le PoolManager urllib3 par défaut
    # n'a qu'une connexion réutilisable par pool et émettait des avertissements
    # "Connection pool is full" pendant les traitements concurrents.
    http_client = urllib3.PoolManager(
        num_pools=8,
        maxsize=8,
        block=True,
        timeout=urllib3.Timeout(connect=5.0, read=60.0),
    )

    client = Minio(
        endpoint=os.environ["MINIO_ENDPOINT"],
        access_key=os.environ["MINIO_APP_ACCESS_KEY"],
        secret_key=os.environ["MINIO_APP_SECRET_KEY"],
        secure=os.environ["MINIO_SECURE"].lower() == "true",
        http_client=http_client,
    )

    return ObjectStorage(client=client, bucket=os.environ["MINIO_BUCKET"])
