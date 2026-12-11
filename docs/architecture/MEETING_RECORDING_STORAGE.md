# Meeting Recording Storage

**Status:** Implemented
**Owner:** EZScreen
**Related:** [Attendee bot basics](https://docs.attendee.dev/guides/basics), [DB_DESIGN.md](./DB_DESIGN.md), [SETUP.md](../SETUP.md) §7.4

---

## 1. Summary

After an AI screening Meet ends, EZScreen waits **5 minutes** (configurable) and then copies Attendee's **MP4 recording** into **AWS S3** (the bucket in `RECORDINGS_S3_BUCKET`), using the same object-key layout as resumes. Without that setting (local development) it uses the **MinIO** `attendee-recordings` bucket instead. See §7a. HR plays the video in the screening analysis page.

Live screening audio (websocket) is unchanged. Transcripts and scoring never wait on the copy. If the copy fails, the session is still complete.

## 2. Why

The Attendee bot already records every meeting, but EZScreen never kept the file:

- `interview_analysis.recording_url` and the analysis page's "Session recording" link existed, but nothing wrote the field.
- Attendee only returns a **short-lived** download URL, so it can't be stored as the permanent link.
- Hosted Attendee (`app.attendee.dev`) stores the file in its own short-term storage, so EZScreen must copy it to own a durable file.

## 3. Decisions

| Decision | Choice | Reason |
|---|---|---|
| Format | **MP4** (`recording_settings: {"format": "mp4"}` on every bot) | Product requirement; also Attendee's default. |
| When to copy | On webhook state **`ended`**, then wait **5 minutes** | Recordings are only downloadable after `ended`; the delay covers upload lag. |
| Who owns the state | **core-api**, in `interview_session.interview_metadata.recording_import` | ai-core never writes to Postgres directly; all its writes already go through core-api internal endpoints. |
| Worker | **One poller inside ai-core** (asyncio task started in the app lifespan) | State is in Postgres, so the poller alone survives restarts. No in-memory "fast path" needed; it adds at most one poll interval (30 s) to the 5-minute delay. No new container, queue or Redis. |
| Object key | `orgs/{org}/jobs/{job}/recordings/{session_id}.mp4` in a **separate bucket** | Videos are 0.5–3 GB; kept apart from resume PDFs. Built by core-api. |
| Where | **AWS S3** (`RECORDINGS_S3_BUCKET`); MinIO only when that is unset | The server disk filled up with recordings (§9). Resumes stay in MinIO. |
| Stored in Postgres | The **object key**, not a URL | `GET .../analysis` returns a fresh presigned URL (~15 min). |
| Attendee `delete_data` | **Not called** | Never delete Attendee's copy in case ours failed. |
| Sessions marked `failed`/`cancelled` | **Not copied** | Nothing useful to replay. |

## 4. Flow

```mermaid
sequenceDiagram
    participant Att as Attendee bot
    participant AI as ai-core
    participant API as core-api
    participant MinIO as AWS S3 recordings bucket
    participant HR as Analysis page

    Att->>AI: webhook bot.state_change = ended
    AI->>API: PATCH status completed (as before)
    AI->>API: POST /interview-sessions/{id}/recording-import<br/>{bot_id, import_after = now + 5 min}
    loop every 30 s
        AI->>API: POST /interview-sessions/recording-imports/claim
        API-->>AI: due imports + s3_key (marked in_progress)
    end
    AI->>Att: GET /api/v1/bots/{bot_id}/recording
    Att-->>AI: short-lived MP4 URL
    AI->>MinIO: stream MP4 (multipart, 8 MB parts)
    AI->>API: POST /interview-sessions/{id}/recording-import/result {success, s3_key}
    HR->>API: GET /interview-sessions/{id}/analysis
    API-->>HR: recording_url = presigned GET (~15 min)
    HR->>MinIO: play MP4 in page
```

## 5. Import state

`interview_session.interview_metadata.recording_import`:

```json
{
  "status": "pending | in_progress | complete | failed",
  "bot_id": "bot_...",
  "import_after": "2026-10-22T10:05:00+00:00",
  "attempts": 0,
  "claimed_at": null,
  "s3_key": null,
  "last_error": null
}
```

- **Schedule** is idempotent: a redelivered `ended` webhook doesn't restart an import that is `in_progress` or `complete`.
- **Claim** returns imports that are `pending` and due, plus `in_progress` ones older than `RECORDING_IMPORT_STALE_SECONDS` (ai-core restarted mid-copy). Rows are locked with `FOR UPDATE SKIP LOCKED`, so the same recording is never handed out twice.
- **Result**: success saves the key on `interview_analysis.recording_url` (creating the analysis row if needed); the key must match the claimed one. A retryable failure goes back to `pending` with exponential backoff (`RECORDING_IMPORT_RETRY_SECONDS`, doubling, capped at `RECORDING_IMPORT_RETRY_MAX_SECONDS`), until `RECORDING_IMPORT_MAX_ATTEMPTS`; then `failed`. The defaults keep retrying for ~2 hours, so a network outage doesn't lose a recording.

## 6. Code

| Area | File |
|---|---|
| Ask Attendee for MP4 | `services/ai-core-services/src/meeting_bot/schemas.py` |
| Fetch recording URL | `services/ai-core-services/src/meeting_bot/attendee.py` (`get_recording_url`) |
| Schedule on `ended` | `services/ai-core-services/src/screening_pipeline/webhook_handler.py` |
| Poller + copy | `services/ai-core-services/src/screening_pipeline/recording_import.py` (started in `src/main.py`) |
| Streaming upload | `services/ai-core-services/src/core/storage.py` (`upload_recording_stream`, `recordings_target`) |
| State + key | `apps/core-api/src/services/recording_import_service.py` |
| Internal endpoints | `apps/core-api/src/api/routes/interview_sessions.py` |
| Presign on read | `apps/core-api/src/services/interview_analysis_service.py`, `storage_service.py` (`recordings_client_and_bucket`) |
| Move old recordings to S3 | `apps/core-api/scripts/migrate_recordings_to_s3.py` |
| Video player | `apps/frontend/src/features/jobs/InterviewAnalysisPanel.jsx` |

## 7. Config

| Variable | Default | Service |
|---|---|---|
| `RECORDING_SAVE_DELAY_SECONDS` | `300` | ai-core |
| `RECORDING_IMPORT_POLL_SECONDS` | `30` | ai-core |
| `RECORDINGS_S3_BUCKET` | empty (= MinIO) | ai-core + core-api |
| `RECORDINGS_S3_REGION` | empty | ai-core + core-api |
| `RECORDINGS_S3_ACCESS_KEY_ID` / `RECORDINGS_S3_SECRET_ACCESS_KEY` | empty (= instance role) | ai-core + core-api |
| `MINIO_BUCKET_RECORDINGS` | `attendee-recordings` (used only without S3) | ai-core + core-api |
| `RECORDING_IMPORT_MAX_ATTEMPTS` | `8` | core-api |
| `RECORDING_IMPORT_RETRY_SECONDS` | `60` (first retry; doubles) | core-api |
| `RECORDING_IMPORT_RETRY_MAX_SECONDS` | `3600` | core-api |
| `RECORDING_IMPORT_STALE_SECONDS` | `1800` | core-api |

`minio-init` already creates `attendee-recordings`. No database migration: the state uses the existing `interview_metadata` JSONB and `recording_url` columns.

## 7a. AWS S3

Set the four `RECORDINGS_S3_*` values in **both** `apps/core-api/.env` (playback links) and `services/ai-core-services/.env` (uploads), then restart both services. New recordings then go to S3; nothing else changes (same keys, same flow).

The bucket stays **private**: HR plays a recording through a presigned URL that expires after `S3_PRESIGN_EXPIRES_SECONDS`. No CORS rule is needed, since the page's `<video>` loads the file directly.

The IAM user (or instance role) needs, on the bucket:

| Action | Used by |
|---|---|
| `s3:PutObject`, `s3:AbortMultipartUpload` | ai-core upload (multipart, 8 MB parts) |
| `s3:GetObject` | playback links, migration check |
| `s3:ListBucket` | migration check (so a missing object reads as 404, not 403) |

### Moving existing recordings from MinIO

Recordings saved before the switch are still in MinIO. Move them under the same keys (the database stores keys only, so nothing else changes):

```bash
docker compose exec core-api python -m scripts.migrate_recordings_to_s3                        # dry run
docker compose exec core-api python -m scripts.migrate_recordings_to_s3 --apply                # move: copy to S3, then delete from MinIO
docker compose exec core-api python -m scripts.migrate_recordings_to_s3 --apply --keep-source  # copy only, keep MinIO
```

Each copy is checked (same size in S3) before its MinIO copy is deleted, so the disk is freed only for recordings that are safely in S3. Recordings already in S3 are not copied again, so a rerun picks up only what failed.

MinIO first moves deleted objects to `.minio.sys/tmp/.trash` and empties it in the background, so `df -h` can take a while to show the freed space.

## 8. Backfill after deploy

Copies are scheduled when a meeting ends, so interviews completed before this feature was deployed have none. Attendee keeps recordings only briefly (a 7-day-old one already returned 403 in testing), so run this right after deploying:

```bash
docker compose exec core-api python -m scripts.backfill_recording_imports          # dry run
docker compose exec core-api python -m scripts.backfill_recording_imports --apply  # queue copies
```

It queues every `completed` session that has a `bot_id` and no `recording_import`; ai-core's poller copies them within minutes.

Copies that **failed** (for example `XMinioStorageFull` when the server disk was full) can be retried once the cause is fixed, with a fresh set of attempts. Only worth it while Attendee still has the file (a few days):

```bash
docker compose exec core-api python -m scripts.backfill_recording_imports --retry-failed          # dry run
docker compose exec core-api python -m scripts.backfill_recording_imports --retry-failed --apply  # retry
```

## 8a. When there is no recording

The analysis page no longer hides the "Session recording" section when there is no video (Bug-49). `GET .../analysis` returns `recording_status` and `recording_note`, and the page shows the note:

| `recording_status` | Note shown to HR |
|---|---|
| `available` | (the video player) |
| `processing` | "The recording is still being saved. Refresh the page in a few minutes." / "…available after the interview ends." |
| `failed` | "The recording couldn't be saved because the server's storage was full." / "…the meeting service no longer had the file." / "…copying it from the meeting service failed." |
| `none` | "There is no recording because the interview did not take place." (no-show, failed, cancelled) |
| `missing` | "No recording was saved for this interview." (the copy was never scheduled, e.g. the `ended` webhook was missed) |

## 9. Capacity (MinIO on this host)

Files stay until deleted or the disk fills. No retention policy is enforced yet.

| | Typical |
|---|---|
| 30-min 1080p MP4 | ~0.5–1.5 GB (plan ~1 GB) |
| 60-min | ~1–3 GB |
| Host free space (last check) | ~141 GB |
| Recordings before disk full | ~100–120 of 30-min screens |
| 100 screens/month kept 2 years | ~2.4 TB — this disk cannot hold that |

Resumes are negligible. Video dominates, which is why recordings now go to S3 (§7a). A retention policy (e.g. an S3 lifecycle rule) is still to decide.

**Staging, Nov 2026:** the server disk is only 29 GB, and old Docker images and build cache from deployments filled it, so recording copies failed (`XMinioStorageFull`). Deploy with `./scripts/deploy.sh`, which keeps only the previous version's images (for `./scripts/rollback.sh`) and deletes older images and build cache. Recordings now go to S3 (§7a).

## 10. Out of scope

- Calling Attendee `delete_data` after a successful copy
- MinIO lifecycle / 2-year auto-delete
- 720p or MP3 options
- A live "importing recording…" indicator (the page shows a "still being saved" note; HR refreshes)

## 11. How to verify

1. Schedule a screening and let the bot record.
2. After the bot ends, `interview_metadata.recording_import.status` is `pending`.
3. Wait 5 minutes (locally: `RECORDING_SAVE_DELAY_SECONDS=30`).
4. The object `orgs/.../recordings/{session_id}.mp4` is in the S3 bucket (or, without S3, MinIO console `http://localhost:9003` → `attendee-recordings`).
5. Open the application's screening analysis → the video plays in the page.
6. Restart ai-core during the delay → the copy still happens.
