import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from src.core.storage import _ChunkReader
from src.meeting_bot.schemas import AttendeeScheduleBotRequest
from src.screening_pipeline import recording_import
from src.screening_pipeline.webhook_handler import process_state_change

KEY = "orgs/o/jobs/j/recordings/sess-1.mp4"


def test_bots_are_asked_to_record_mp4():
    payload = AttendeeScheduleBotRequest(meeting_url="https://meet.google.com/abc").model_dump(
        exclude_none=True
    )

    assert payload["recording_settings"] == {"format": "mp4"}


def test_chunk_reader_streams_chunks_as_a_file():
    reader = _ChunkReader(iter([b"abc", b"", b"defgh"]))

    assert reader.read(2) == b"ab"
    assert reader.read() == b"cdefgh"
    assert reader.read(4) == b""


def _fresh_storage_client():
    from src.core.storage import StorageClient

    return StorageClient()


def test_recordings_go_to_minio_when_s3_is_not_configured(monkeypatch):
    monkeypatch.setattr("src.core.storage.settings.recordings_s3_bucket", None)
    storage = _fresh_storage_client()

    client, bucket, label = storage.recordings_target()

    assert client is storage.s3_client
    assert bucket == storage_settings().minio_bucket_recordings
    assert label == "MinIO"


def test_recordings_go_to_aws_s3_when_a_bucket_is_configured(monkeypatch):
    for name, value in {
        "recordings_s3_bucket": "ezscreen-recordings",
        "recordings_s3_region": "ap-south-1",
        "recordings_s3_access_key_id": "AKIA-TEST",
        "recordings_s3_secret_access_key": "secret-test",
    }.items():
        monkeypatch.setattr(f"src.core.storage.settings.{name}", value)
    storage = _fresh_storage_client()

    with patch("src.core.storage.boto3.client") as make_client:
        client, bucket, label = storage.recordings_target()
        storage.recordings_target()  # reuses the same client

    make_client.assert_called_once()
    kwargs = make_client.call_args.kwargs
    assert make_client.call_args.args == ("s3",)
    assert "endpoint_url" not in kwargs  # real AWS, not the MinIO endpoint
    assert kwargs["region_name"] == "ap-south-1"
    assert kwargs["aws_access_key_id"] == "AKIA-TEST"
    assert (client, bucket, label) == (make_client.return_value, "ezscreen-recordings", "S3")


def test_recording_upload_streams_to_the_configured_store(monkeypatch):
    storage = _fresh_storage_client()
    s3 = MagicMock()
    monkeypatch.setattr(storage, "recordings_target", lambda: (s3, "ezscreen-recordings", "S3"))

    label = storage.upload_recording_stream(iter([b"mp4"]), KEY)

    assert label == "S3"
    args, kwargs = s3.upload_fileobj.call_args
    assert args[1:] == ("ezscreen-recordings", KEY)
    assert kwargs["ExtraArgs"] == {"ContentType": "video/mp4"}


def test_recording_upload_reads_in_full_parts(monkeypatch):
    """A short first read makes boto3 load the whole recording into memory."""
    storage = _fresh_storage_client()
    s3 = MagicMock()
    monkeypatch.setattr(storage, "recordings_target", lambda: (s3, "ezscreen-recordings", "S3"))
    mb = 1024 * 1024

    storage.upload_recording_stream((b"x" * mb for _ in range(20)), KEY)

    args, kwargs = s3.upload_fileobj.call_args
    assert kwargs["Config"].multipart_threshold == 8 * mb
    assert [len(args[0].read(8 * mb)) for _ in range(4)] == [8 * mb, 8 * mb, 4 * mb, 0]


def storage_settings():
    from src.core.storage import settings

    return settings


@pytest.mark.asyncio
async def test_successful_copy_reports_the_key():
    with patch.object(
        recording_import.attendee_client, "get_recording_url", AsyncMock(return_value="https://x/rec.mp4")
    ), patch.object(recording_import, "_copy_recording") as copy, patch.object(
        recording_import, "_report", AsyncMock()
    ) as report:
        await recording_import.import_recording("sess-1", "bot-1", KEY)

    copy.assert_called_once_with("https://x/rec.mp4", KEY)
    report.assert_awaited_once_with("sess-1", {"success": True, "s3_key": KEY})


@pytest.mark.asyncio
async def test_recording_not_ready_is_reported_as_retryable():
    with patch.object(
        recording_import.attendee_client, "get_recording_url", AsyncMock(return_value=None)
    ), patch.object(recording_import, "_copy_recording") as copy, patch.object(
        recording_import, "_report", AsyncMock()
    ) as report:
        await recording_import.import_recording("sess-1", "bot-1", KEY)

    copy.assert_not_called()
    payload = report.await_args.args[1]
    assert payload["success"] is False and payload["retryable"] is True


@pytest.mark.asyncio
async def test_a_failed_report_never_raises():
    with patch.object(
        recording_import.attendee_client, "get_recording_url", AsyncMock(return_value="https://x")
    ), patch.object(recording_import, "_copy_recording"), patch.object(
        recording_import, "_report", AsyncMock(side_effect=RuntimeError("core-api down"))
    ):
        await recording_import.import_recording("sess-1", "bot-1", KEY)


@pytest.mark.asyncio
async def test_poller_copies_every_claimed_import(monkeypatch):
    monkeypatch.setattr(recording_import.settings, "recording_import_poll_seconds", 0)
    claimed = [{"interview_session_id": "sess-1", "bot_id": "bot-1", "s3_key": KEY}]
    claim = AsyncMock(side_effect=[claimed, []])
    with patch.object(recording_import, "_claim_due", claim), patch.object(
        recording_import, "import_recording", AsyncMock()
    ) as do_import:
        poller = asyncio.create_task(recording_import.run_recording_import_poller())
        for _ in range(50):
            if claim.await_count >= 2:
                break
            await asyncio.sleep(0.01)
        poller.cancel()
        await asyncio.gather(poller, return_exceptions=True)

    do_import.assert_awaited_once_with("sess-1", "bot-1", KEY)


@pytest.mark.parametrize("state, scheduled", [("ended", True), ("left", False)])
@pytest.mark.asyncio
async def test_recording_copy_is_scheduled_only_once_the_bot_has_ended(state, scheduled):
    session = MagicMock()
    session.id = "sess-1"
    with patch(
        "src.screening_pipeline.webhook_handler.interview_session_repo.get_by_bot_id",
        new_callable=AsyncMock,
        return_value=session,
    ), patch(
        "src.screening_pipeline.webhook_handler.update_session_status",
        new_callable=AsyncMock,
    ), patch(
        "src.screening_pipeline.recording_import.schedule_recording_import",
        new_callable=AsyncMock,
    ) as schedule:
        await process_state_change({"bot_id": "bot-1", "data": {"new_state": state}})

    if scheduled:
        schedule.assert_awaited_once_with("sess-1", "bot-1")
    else:
        schedule.assert_not_awaited()
