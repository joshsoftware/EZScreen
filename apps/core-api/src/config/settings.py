from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings. Secrets must come from environment / .env — never commit them."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Required. Set in apps/core-api/.env (not committed).
    database_url: str
    jwt_secret: str
    internal_service_token: str | None = None

    # dev | prod — candidate email masking / staging invite extras only run in dev.
    app_env: str = "dev"

    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 60
    refresh_token_expire_days: int = 7
    refresh_cookie_name: str = "ezscreen_refresh"
    refresh_cookie_path: str = "/api/v1/auth"
    refresh_cookie_secure: bool = False
    refresh_cookie_samesite: str = "lax"
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    # MinIO / S3 (local dev defaults match docker-compose)
    minio_endpoint: str = "host.docker.internal:9000"
    # Server-side boto3 (get_object). In Docker use minio:9000; presigned URLs use minio_endpoint.
    minio_internal_endpoint: str | None = None
    minio_access_key: str = "minio_admin"
    minio_secret_key: str = "minio_password"
    minio_secure: bool = False
    minio_bucket_resumes: str = "resumes"
    # Screening meeting recordings copied from Attendee (MP4, 0.5-3 GB each).
    # Kept in AWS S3 when RECORDINGS_S3_BUCKET is set; otherwise in this
    # MinIO bucket (local development without AWS).
    minio_bucket_recordings: str = "attendee-recordings"
    recordings_s3_bucket: str | None = None
    recordings_s3_region: str | None = None
    # Unset = boto3's default credentials (e.g. an EC2 instance role).
    recordings_s3_access_key_id: str | None = None
    recordings_s3_secret_access_key: str | None = None
    # A failed copy is retried with exponential backoff (retry_seconds,
    # doubling, capped at retry_max_seconds), up to the max attempts. Attendee
    # keeps recordings for days, so a network outage shouldn't lose one:
    # 8 attempts span ~2 hours.
    recording_import_max_attempts: int = 8
    recording_import_retry_seconds: int = 60
    recording_import_retry_max_seconds: int = 3600
    # An import claimed this long ago without a result is assumed abandoned
    # (ai-core restarted mid-copy) and becomes claimable again.
    recording_import_stale_seconds: int = 1800
    s3_presign_expires_seconds: int = 900

    # AI core host. Change this once; URL is derived unless PARSING_SERVICE_URL is set.
    ai_services_host: str = "127.0.0.1"
    ai_services_port: int = 8002
    ai_services_scheme: str = "http"
    parsing_service_url: str | None = None

    # Bulk resume ingest: cap parallel workers so we do not exhaust the DB pool
    # or overwhelm ai-core (OCR + LLM). Keep workers <= pool_size.
    ingest_max_workers: int = 3
    # ai-core runs PDF extraction one file at a time, so a request's wait includes
    # time queued behind other resumes (bulk + candidate applies). Keep this generous
    # and retry transient failures instead of dropping the resume.
    ai_parse_resume_timeout_seconds: float = 600.0
    ai_parse_resume_max_attempts: int = 3
    db_pool_size: int = 10
    db_max_overflow: int = 20

    @field_validator("parsing_service_url", mode="before")
    @classmethod
    def _optional_parsing_url(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        cleaned = value.split(",")[0].strip()
        return cleaned or None

    # Password reset (org admin / HR). Email delivery not wired yet —
    # when expose_link is true, API returns reset_url for local/dev use.
    frontend_base_url: str = "http://localhost:5173"
    password_reset_expire_minutes: int = 60
    password_reset_expose_link: bool = True

    # Outbound email. console = log invite body (local/dev). smtp reserved for later.
    email_mode: str = "console"
    email_from: str = "noreply@ezscreen.io"
    email_from_name: str = "EZScreen"
    # EMAIL_MODE=smtp (used by the candidate feedback email for now).
    # Port 587 + SMTP_USE_TLS=true (STARTTLS) for SES / Gmail; SMTP_USE_SSL for 465.
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_username: str | None = None
    smtp_password: str | None = None
    smtp_use_tls: bool = True
    smtp_use_ssl: bool = False
    smtp_timeout_seconds: float = 15.0

    # After a screening the candidate gets a thank-you email with the feedback form link.
    candidate_feedback_email_enabled: bool = True

    # Dev only: when set, rewrite candidate emails / Meet attendees to
    #   <first-override-local>+<candidate_at_domain>@<first-override-domain>
    # so invites never hit real candidate inboxes. Extra comma-separated
    # addresses are still added as additional invite recipients.
    # Empty / prod = real emails. Never default a real mailbox here —
    # prod images must stay safe.
    screening_invite_override_email: str | None = None

    # Param.ai ATS integration (import jobs and applicants). Base URL is the
    # team subdomain, e.g. https://acme.app.param.ai; the token belongs to an
    # Admin service account ("Authorization: Token <token>").
    param_base_url: str | None = None
    param_api_token: str | None = None
    param_request_timeout_seconds: float = 30.0
    # Automatic import of new applicants for jobs imported from Param.
    param_auto_sync_enabled: bool = True
    param_sync_interval_minutes: int = 30
    # A Param applicant that fails this many automatic imports is left for HR
    # to import by hand, instead of being retried every run.
    param_max_auto_attempts: int = 3

    @field_validator("app_env", mode="before")
    @classmethod
    def _normalize_app_env(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        cleaned = value.strip().lower()
        aliases = {
            "local": "dev",
            "development": "dev",
            "staging": "dev",
            "production": "prod",
        }
        cleaned = aliases.get(cleaned, cleaned)
        return cleaned if cleaned in {"dev", "prod"} else "dev"

    @field_validator("screening_invite_override_email", mode="before")
    @classmethod
    def _optional_invite_override(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        return value.strip() or None

    @field_validator("param_base_url", "param_api_token", mode="before")
    @classmethod
    def _optional_param_value(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        return value.strip().rstrip("/") or None

    @property
    def param_configured(self) -> bool:
        return bool(self.param_base_url and self.param_api_token)

    @property
    def is_dev(self) -> bool:
        return self.app_env == "dev"

    # Google Calendar + Meet for screening interviews.
    # mock = placeholder meet.google.com URL (local/dev default)
    # live = Calendar event with Meet link + Google attendee invites
    google_meet_mode: str = "mock"
    google_calendar_id: str = "primary"
    google_calendar_send_updates: str = "all"
    # After Calendar creates a Meet, PATCH space accessType via Meet API.
    # OPEN = anyone with the link joins without knocking (needed for anonymous bots).
    # Empty / "default" = skip the Meet API patch.
    google_meet_access_type: str = "OPEN"
    google_service_account_file: str | None = None
    google_meet_delegated_user: str | None = None
    google_oauth_client_id: str | None = None
    google_oauth_client_secret: str | None = None
    google_oauth_refresh_token: str | None = None

    @property
    def cors_origin_list(self) -> list[str]:
        origins = [o.strip() for o in self.cors_origins.split(",") if o.strip()]
        return origins or ["*"]

    @property
    def s3_endpoint_url(self) -> str:
        """Browser-facing MinIO/S3 URL (presigned uploads/downloads)."""
        scheme = "https" if self.minio_secure else "http"
        return f"{scheme}://{self.minio_endpoint}"

    @property
    def s3_internal_endpoint_url(self) -> str:
        """Server-side MinIO URL (health checks, get_object).

        When MINIO_INTERNAL_ENDPOINT is set (e.g. minio:9000 in Docker), always
        use http — TLS terminates at nginx for the public host only.
        """
        host = (self.minio_internal_endpoint or self.minio_endpoint).strip()
        if self.minio_internal_endpoint:
            return f"http://{host}"
        scheme = "https" if self.minio_secure else "http"
        return f"{scheme}://{host}"

    @property
    def ai_services_base_url(self) -> str:
        if self.parsing_service_url:
            base = self.parsing_service_url.rstrip("/")
            if base.endswith("/internal/v1"):
                return base[: -len("/internal/v1")]
            return base
        host = self.ai_services_host.strip()
        return f"{self.ai_services_scheme}://{host}:{self.ai_services_port}"

    @property
    def parsing_service_base_url(self) -> str:
        if self.parsing_service_url:
            return self.parsing_service_url.rstrip("/")
        return f"{self.ai_services_base_url}/internal/v1"


settings = Settings()
