import boto3
import io
import os
import tempfile
from typing import Any, Iterator

from boto3.s3.transfer import TransferConfig
from botocore.client import Config
from src.core.config import settings
from src.core.logger import logger

class StorageClient:
    def __init__(self):
        self.endpoint_url = f"http://{settings.minio_endpoint}"
        self.access_key = settings.minio_access_key
        self.secret_key = settings.minio_secret_key
        self.secure = settings.minio_secure
        self.default_bucket = settings.minio_bucket_name

        self.s3_client = boto3.client(
            's3',
            endpoint_url=self.endpoint_url,
            aws_access_key_id=self.access_key,
            aws_secret_access_key=self.secret_key,
            config=Config(signature_version='s3v4'),
            verify=self.secure
        )
        # Created on first use, only when recordings go to AWS S3.
        self._recordings_s3_client = None
        logger.info(f"Initialized MinIO storage client targeting {self.endpoint_url}")

    def download_to_tempfile(self, s3_key: str, bucket_name: str = None) -> str:
        """
        Downloads a file from S3/MinIO and returns the path to a temporary file.
        The caller is responsible for deleting the temporary file.
        """
        bucket = bucket_name or self.default_bucket
        file_ext = os.path.splitext(s3_key)[1] if s3_key else ".pdf"
        
        with tempfile.NamedTemporaryFile(delete=False, suffix=file_ext) as tmp:
            tmp_path = tmp.name

        try:
            logger.info(f"Downloading s3://{bucket}/{s3_key} to {tmp_path}")
            self.s3_client.download_file(bucket, s3_key, tmp_path)
            return tmp_path
        except Exception as e:
            logger.error(f"Failed to download from S3: {str(e)}")
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
            raise

    def upload_stream(
        self,
        chunks: Iterator[bytes],
        s3_key: str,
        *,
        bucket_name: str,
        content_type: str,
        client=None,
    ) -> None:
        """Multipart-upload an iterator of byte chunks without buffering the
        whole object (meeting recordings are 0.5-3 GB). `client` defaults to
        MinIO."""
        # Buffered so every read returns a full part. boto3 takes a short first
        # read as "small file" and then reads the whole recording into memory,
        # which ran the server out of memory on a 1 GB recording.
        part_size = 8 * 1024 * 1024
        (client or self.s3_client).upload_fileobj(
            io.BufferedReader(_ChunkReader(chunks), buffer_size=part_size),
            bucket_name,
            s3_key,
            ExtraArgs={"ContentType": content_type},
            Config=TransferConfig(
                multipart_threshold=part_size, multipart_chunksize=part_size, max_concurrency=2
            ),
        )

    def recordings_target(self) -> tuple[Any, str, str]:
        """(client, bucket, label) for meeting recordings: AWS S3 when
        RECORDINGS_S3_BUCKET is set, otherwise the MinIO recordings bucket."""
        if not settings.recordings_s3_bucket:
            return self.s3_client, settings.minio_bucket_recordings, "MinIO"
        if self._recordings_s3_client is None:
            self._recordings_s3_client = boto3.client(
                "s3",
                region_name=settings.recordings_s3_region or None,
                aws_access_key_id=settings.recordings_s3_access_key_id or None,
                aws_secret_access_key=settings.recordings_s3_secret_access_key or None,
                config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}),
            )
        return self._recordings_s3_client, settings.recordings_s3_bucket, "S3"

    def upload_recording_stream(self, chunks: Iterator[bytes], s3_key: str) -> str:
        """Stream a meeting recording (MP4) to its store; returns the store
        name ("S3" or "MinIO") for logging."""
        client, bucket, label = self.recordings_target()
        self.upload_stream(
            chunks, s3_key, bucket_name=bucket, content_type="video/mp4", client=client
        )
        return label


class _ChunkReader(io.RawIOBase):
    """Expose an iterator of byte chunks as a readable file object."""

    def __init__(self, chunks: Iterator[bytes]):
        self._chunks = chunks
        self._buffer = b""

    def readable(self) -> bool:
        return True

    def readinto(self, target) -> int:
        while not self._buffer:
            try:
                self._buffer = next(self._chunks)
            except StopIteration:
                return 0
        size = min(len(target), len(self._buffer))
        target[:size] = self._buffer[:size]
        self._buffer = self._buffer[size:]
        return size


storage_client = StorageClient()
