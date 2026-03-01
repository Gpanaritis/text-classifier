import boto3
from botocore.client import Config
from botocore.exceptions import ClientError

from app.config import settings


class StorageService:
    def __init__(self):
        self._client = None

    @property
    def client(self):
        if self._client is None:
            scheme = "https" if settings.minio_secure else "http"
            self._client = boto3.client(
                "s3",
                endpoint_url=f"{scheme}://{settings.minio_endpoint}",
                aws_access_key_id=settings.minio_access_key,
                aws_secret_access_key=settings.minio_secret_key,
                config=Config(signature_version="s3v4"),
                region_name="us-east-1",
            )
        return self._client

    def ensure_bucket(self) -> None:
        try:
            self.client.head_bucket(Bucket=settings.minio_bucket)
        except ClientError:
            self.client.create_bucket(Bucket=settings.minio_bucket)

    def upload(self, data: bytes, path: str, content_type: str = "application/octet-stream") -> str:
        self.client.put_object(
            Bucket=settings.minio_bucket,
            Key=path,
            Body=data,
            ContentType=content_type,
        )
        return path

    def download(self, path: str) -> bytes:
        response = self.client.get_object(Bucket=settings.minio_bucket, Key=path)
        return response["Body"].read()


storage_service = StorageService()
