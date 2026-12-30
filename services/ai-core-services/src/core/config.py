import sys
from pathlib import Path
from typing import Optional

from pydantic import ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent.parent


class Settings(BaseSettings):
    service_name: str 
    port: int
    environment: str 
    log_level: str

    # Ollama Cloud Credentials & Configuration
    ollama_url: str 
    ollama_model: str 
    ollama_api_key: str 

    # Attendee.dev Meeting Bot Credentials
    attendee_api_key: str
    attendee_api_url: str

    # Database & Storage Connection Credentials
    database_url: str

    # Object Storage (MinIO)
    minio_endpoint: str
    minio_access_key: str
    minio_secret_key: str
    minio_secure: bool = False
    minio_bucket_name: str
    # Screening meeting recordings copied from Attendee after each interview.
    # Kept in AWS S3 when RECORDINGS_S3_BUCKET is set; otherwise in this
    # MinIO bucket (local development without AWS).
    minio_bucket_recordings: str = "attendee-recordings"
    recordings_s3_bucket: Optional[str] = None
    recordings_s3_region: Optional[str] = None
    # Unset = boto3's default credentials (e.g. an EC2 instance role).
    recordings_s3_access_key_id: Optional[str] = None
    recordings_s3_secret_access_key: Optional[str] = None
    # Wait this long after the bot's `ended` webhook before copying, so
    # Attendee has finished post-processing and uploading the MP4.
    recording_save_delay_seconds: float = 300.0
    # How often ai-core asks core-api for recordings that are due to copy.
    recording_import_poll_seconds: float = 30.0

    # Real-time WebSocket Audio Stream Endpoint
    websocket_url: str
    
    # Webhook callback URL for Attendee to post lifecycle events to
    webhook_url: str
    
    # Internal URL for Core API (to update DB state)
    core_api_url: str
    
    # Speech-to-text for interview answers: "groq" (Whisper over an
    # OpenAI-style API, WHISPER_*) or "sarvam" (Sarvam's speech-to-text,
    # SARVAM_*). Switching back is just this setting.
    stt_provider: str = "groq"

    # Whisper STT (Cloud API)
    whisper_api_url: str | None = None
    whisper_api_key: str | None = None
    whisper_model: str = "whisper-large-v3"

    # Sarvam STT (https://docs.sarvam.ai): no daily cap, billed per audio minute.
    sarvam_api_key: str | None = None
    sarvam_stt_url: str = "https://api.sarvam.ai/speech-to-text"
    sarvam_stt_model: str = "saaras:v4"
    sarvam_language_code: str = "en-IN"
    
    # Kokoro TTS (Cloud API)
    kokoro_api_url: str | None = None
    kokoro_api_key: str | None = None
    ai_models_host_dir: str | None = None
    kokoro_model_path: str | None = None
    kokoro_voices_path: str | None = None
    kokoro_allow_download: bool = False

    # Docling. Its own OCR pipeline costs ~540 MB and duplicates the RapidOCR
    # pass resume_parser already runs on every PDF page, so it is off by
    # default; jd_parser falls back to RapidOCR for scanned JD PDFs.
    docling_do_ocr: bool = False

    # doc-extractor: the shared document reading service (PDF/DOCX -> JSON),
    # also used by 21 Nautica. When the URL is set, resumes and uploaded JD
    # files are read there; empty keeps the built-in Docling + RapidOCR + LLM
    # path. The key is EZScreen's own key at doc-extractor.
    doc_extractor_url: str = ""
    doc_extractor_api_key: str = ""
    doc_extractor_timeout_seconds: float = 300.0

    # RapidOCR settings for PDF page rendering
    ocr_scale: float = 3.0
    ocr_max_pages: int = 20

    # core-api (screening persistence callbacks)
    core_api_base_url: str = "http://127.0.0.1:8000"
    internal_service_token: str | None = None

    # Screening turn-latency tuning (docs/architecture/SCREENING_BOT_LATENCY_OPTIMIZATION.md Phase 2).
    # Time Pipecat's VAD waits after the candidate stops talking before finalizing
    # the STT segment. Hard floor is 1.0s — do not go lower without UX sign-off.
    screening_turn_end_silence_seconds: float = 1.5
    # Time the policy holds a finalized STT segment before evaluating it, so a
    # brief pause mid-answer is merged into one answer instead of two. Hard
    # floor is 1.5s — do not go lower without UX sign-off.
    screening_answer_settle_seconds: float = 2.0
    # Added to the settle when the answer so far ends mid-sentence (Bug-042).
    screening_unfinished_answer_extra_seconds: float = 5.0

    # Background noise / quiet-voice rejection. Pipecat's defaults are
    # confidence=0.7, min_volume=0.6.
    # Silero confidence needed to count a frame as speech. Raising it (0.8) did
    # not reject background voices in testing; only useful against non-speech
    # noise such as music.
    screening_vad_confidence: float = 0.7
    # Loudness gate over a 400ms window, mapped from -110..-10 LUFS to 0..1
    # (0.6 = -50 LUFS, normal speech is ~0.85+). This is the lever that rejects
    # quieter background voices. 0.65 drops voices ~28 dB below the candidate at
    # no cost to quiet candidates; 0.7 mostly drops ~20 dB voices too, but halves
    # detected speech for very quiet candidates and delays their speech start by
    # ~0.2s; 0.75+ misses very quiet candidates entirely.
    # A second speaker at similar volume cannot be rejected by volume alone.
    screening_vad_min_volume: float = 0.65
    # RNNoise denoising of candidate audio ahead of VAD and Whisper. Costs
    # roughly 10% of one CPU core per active interview and ~10ms of delay.
    screening_noise_suppression_enabled: bool = True
    # At the end of an interview, post the candidate feedback form link in the
    # meeting chat and mention it in the closing line.
    screening_feedback_form_enabled: bool = True
    # Bot connection watchdog (Bug-043). If the bot has joined the meeting but
    # Attendee never opened the audio WebSocket to ai-core (tunnel down, wrong
    # WEBSOCKET_URL), the bot can never speak. Start checking this long after
    # the scheduled join, keep checking for at most the max wait, and only
    # remove the bot once it has been joined-but-unconnected for the confirm time.
    screening_bot_connect_grace_seconds: float = 120.0
    screening_bot_connect_max_wait_seconds: float = 1800.0
    screening_bot_connect_poll_seconds: float = 30.0
    screening_bot_connect_confirm_seconds: float = 60.0

    model_config = SettingsConfigDict(
        env_file=(str(BASE_DIR / ".env"), str(BASE_DIR.parent.parent / ".env")),
        env_file_encoding="utf-8",
        extra="ignore",
    )


try:
    settings = Settings()
except ValidationError as err:
    sys.stderr.write(f"[FATAL] Configuration validation error loading settings from .env:\n{err}\n")
    sys.exit(1)
