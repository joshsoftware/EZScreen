#!/usr/bin/env python3
"""Move meeting recordings saved in MinIO to AWS S3.

New recordings go straight to S3 once RECORDINGS_S3_BUCKET is set. Recordings
saved before that are still in the MinIO recordings bucket; this moves each
one to the S3 bucket under the same key, so the keys stored in Postgres keep
working and no database change is needed.

Usage (from apps/core-api, or `docker compose exec core-api ...`):

    python -m scripts.migrate_recordings_to_s3                    # dry run
    python -m scripts.migrate_recordings_to_s3 --apply            # move
    python -m scripts.migrate_recordings_to_s3 --apply --keep-source  # copy only

Every copy is checked (same size in S3) before the MinIO copy is deleted, so
the server disk is freed only for recordings that are safely in S3. A
recording already in S3 with the same size is not copied again (its MinIO copy
is still deleted), so it is safe to run again after a failure. With
--keep-source nothing in MinIO is touched.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# Ensure apps/core-api is on sys.path when run as a script
_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from boto3.s3.transfer import TransferConfig
from botocore.exceptions import ClientError

from src.config.settings import settings
from src.services import storage_service

_TRANSFER = TransferConfig(multipart_chunksize=8 * 1024 * 1024, max_concurrency=2)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Move meeting recordings from MinIO to the AWS S3 recordings bucket."
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Actually move the recordings (default is a dry run).",
    )
    parser.add_argument(
        "--keep-source",
        action="store_true",
        help="Copy to S3 but keep the MinIO copy (needs --apply).",
    )
    return parser.parse_args()


def _s3_size(client, bucket: str, key: str) -> int | None:
    """Size of the object in S3, or None when it isn't there."""
    try:
        return client.head_object(Bucket=bucket, Key=key)["ContentLength"]
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") in {"404", "NoSuchKey", "NotFound"}:
            return None
        raise


def _minio_recordings(client, bucket: str):
    """(key, size) of every recording in the MinIO bucket."""
    for page in client.get_paginator("list_objects_v2").paginate(Bucket=bucket):
        for item in page.get("Contents", []):
            yield item["Key"], item["Size"]


def _gb(size: int) -> str:
    return f"{size / 1024**3:.2f} GB"


def main() -> int:
    args = parse_args()
    if args.keep_source and not args.apply:
        print("--keep-source needs --apply.")
        return 2
    if not storage_service.recordings_s3_enabled():
        print("RECORDINGS_S3_BUCKET is not set; configure the S3 recordings bucket first.")
        return 2

    minio = storage_service._s3_client(internal=True)
    minio_bucket = settings.minio_bucket_recordings
    s3, s3_bucket = storage_service.recordings_client_and_bucket()
    print(f"From MinIO bucket '{minio_bucket}' to S3 bucket '{s3_bucket}'.")

    copied = skipped = failed = deleted = 0
    copied_bytes = 0
    for key, size in _minio_recordings(minio, minio_bucket):
        try:
            existing = _s3_size(s3, s3_bucket, key)
            if existing == size:
                print(f"already in S3  {key}")
                skipped += 1
            else:
                verb = "copy" if args.keep_source else "move"
                print(f"{verb if args.apply else 'would ' + verb}  {key} ({_gb(size)})")
                if not args.apply:
                    copied += 1
                    copied_bytes += size
                    continue
                body = minio.get_object(Bucket=minio_bucket, Key=key)["Body"]
                s3.upload_fileobj(
                    body,
                    s3_bucket,
                    key,
                    ExtraArgs={"ContentType": "video/mp4"},
                    Config=_TRANSFER,
                )
                if _s3_size(s3, s3_bucket, key) != size:
                    raise RuntimeError("size in S3 does not match MinIO after the copy")
                copied += 1
                copied_bytes += size
            if args.apply and not args.keep_source:
                minio.delete_object(Bucket=minio_bucket, Key=key)
                print(f"deleted from MinIO  {key}")
                deleted += 1
        except Exception as err:  # keep going; a rerun retries what failed
            print(f"FAILED  {key}: {err}")
            failed += 1

    action = "Copied" if args.apply else "Would copy"
    print(
        f"{action} {copied} recordings ({_gb(copied_bytes)}); "
        f"{skipped} already in S3; {failed} failed."
    )
    if args.apply and not args.keep_source:
        print(f"Deleted {deleted} recordings from MinIO.")
    if not args.apply and copied:
        print("Run again with --apply to move them (copy to S3, then delete from MinIO).")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
