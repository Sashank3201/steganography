"""Keep files in any storage that speaks the S3 protocol: SeaweedFS, Amazon S3, Cloudflare R2."""

import contextlib
import io
from collections.abc import Iterator
from typing import TYPE_CHECKING

import boto3
from botocore.config import Config

from service.settings import Settings

if TYPE_CHECKING:
    from types_boto3_s3 import S3Client

_CHUNK = 256 * 1024


class Storage:
    """One private bucket. Nobody reaches it except through the service."""

    def __init__(self, settings: Settings) -> None:
        self._bucket = settings.storage_bucket
        self._client: S3Client = boto3.client(
            "s3",
            endpoint_url=settings.storage_url,
            aws_access_key_id=settings.storage_access_key,
            aws_secret_access_key=settings.storage_secret_key.get_secret_value(),
            region_name="us-east-1",  # Required by the protocol, ignored by most servers.
            config=Config(connect_timeout=5, read_timeout=30, retries={"max_attempts": 3}),
        )

    def prepare(self) -> None:
        """Create the bucket unless it exists."""
        with contextlib.suppress(self._client.exceptions.BucketAlreadyOwnedByYou):
            self._client.create_bucket(Bucket=self._bucket)

    def put(self, key: str, content: bytes) -> None:
        # The library would glue bytes to the headers, in one more copy. And it holds on to what it
        # has sent until Python cleans up, but a closed stream is empty.
        with io.BytesIO(content) as stream:
            self._client.put_object(Bucket=self._bucket, Key=key, Body=stream)

    def get(self, key: str) -> bytes:
        return self._client.get_object(Bucket=self._bucket, Key=key)["Body"].read()

    def stream(self, key: str) -> Iterator[bytes]:
        """Return a file piece by piece, so that large ones need little memory."""
        body = self._client.get_object(Bucket=self._bucket, Key=key)["Body"]
        return body.iter_chunks(_CHUNK)

    def delete(self, key: str) -> None:
        """Delete a file. Deleting it twice is fine."""
        self._client.delete_object(Bucket=self._bucket, Key=key)
