from typing import Optional, List, Dict, Any
from pydantic import BaseModel, Field


class AttendeeAudioSettings(BaseModel):
    url: str
    sample_rate: int = 24000


class AttendeeVideoSettings(BaseModel):
    """Per-participant webcam frames, used only to see whose camera is on."""
    url: str
    webcam_resolution: str = "360p"  # the lowest Attendee offers (2 frames a second)
    screenshare_resolution: str = "none"


class AttendeeWebsocketSettings(BaseModel):
    audio: AttendeeAudioSettings
    per_participant_video: Optional[AttendeeVideoSettings] = None


class AttendeeWebhookConfig(BaseModel):
    url: str
    triggers: list[str] = [
        "bot.state_change",
        "participant_events.speech_start_stop",
        "participant_events.join_leave",
    ]


class AttendeeScheduleBotRequest(BaseModel):
    meeting_url: str
    bot_name: str = "ezscreener"
    join_at: Optional[str] = None
    transcription_settings: Dict[str, Any] = Field(default_factory=dict)
    websocket_settings: Optional[AttendeeWebsocketSettings] = None
    webhooks: Optional[list[AttendeeWebhookConfig]] = None
    # Meeting recording that EZScreen copies into MinIO after the call.
    recording_settings: Optional[Dict[str, Any]] = Field(
        default_factory=lambda: {"format": "mp4"}
    )
    # When Attendee makes the bot leave on its own (time limit, note-takers).
    automatic_leave_settings: Optional[Dict[str, Any]] = None


class LeaveBotResponse(BaseModel):
    bot_id: str
    status: str = "leaving"
    error_message: Optional[str] = None


class DeleteBotResponse(BaseModel):
    bot_id: str
    status: str = "deleted"
    error_message: Optional[str] = None


class AttendeeScheduleBotResponse(BaseModel):
    id: str
    status: str = "scheduled"
    meeting_url: str
    bot_name: Optional[str] = "ezscreener"


class AttendeeBotStatusResponse(BaseModel):
    id: str
    status: str
    meeting_url: str
    duration_seconds: Optional[int] = 0


class DispatchBotRequest(BaseModel):
    interview_session_id: str
    meeting_url: Optional[str] = None


class AbortSessionRequest(BaseModel):
    interview_session_id: str
    bot_id: Optional[str] = None


class AbortSessionResponse(BaseModel):
    interview_session_id: str
    status: str = "aborted"
    error_message: Optional[str] = None


class InterviewSessionDetailResponse(BaseModel):
    id: str
    application_id: str
    scheduled_by: Optional[str] = None
    interview_type: str = "screening_ai"
    status: str
    scheduled_at: Optional[str] = None
    generated_questions: Optional[List[Dict[str, Any]] | Dict[str, Any]] = None
    interview_metadata: Optional[Dict[str, Any]] = None
    created_at: Optional[str] = None


class DispatchBotResponse(BaseModel):
    bot_id: Optional[str] = None
    interview_session_id: str
    status: str = "scheduled"
    meeting_url: Optional[str] = None
    scheduled_at: Optional[str] = None
    dispatched_at: Optional[str] = None
    error_message: Optional[str] = None


class BotStatusResponse(BaseModel):
    bot_id: Optional[str] = None
    status: str
    meeting_url: Optional[str] = None
    duration_seconds: Optional[int] = None
    error_message: Optional[str] = None
