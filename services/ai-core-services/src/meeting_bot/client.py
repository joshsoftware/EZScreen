from typing import Any
from datetime import datetime, timezone
from src.core.logger import logger
from src.core.config import settings
from src.meeting_bot.repository import interview_session_repo
from src.meeting_bot.attendee import attendee_client
from src.meeting_bot.connection_watchdog import bot_connection_watchdog
from src.screening_pipeline.prompts import build_greeting
from src.screening_pipeline.tts_prewarm import coerce_questions_list, tts_prewarm_registry
from src.meeting_bot.schemas import (
    AttendeeAudioSettings,
    AttendeeWebsocketSettings,
    AttendeeScheduleBotRequest,
    DispatchBotRequest,
    DispatchBotResponse,
    BotStatusResponse,
    LeaveBotResponse,
)


# Attendee keeps a bot in the meeting until it is alone, and by default has no
# time limit. On 14 Nov two forgotten bots stayed ~4 hours because an AI
# note-taker ("Nikhil's Assistant") sat in the meeting. So every bot gets:
# * a maximum running time: the booked interview plus this many minutes
#   (Attendee starts the bot ~5 min early; then the wait for the candidate,
#   the interview, and the 1-2 minute overrun for the final question);
BOT_EXTRA_MINUTES = 25
DEFAULT_INTERVIEW_MINUTES = 30
# * note-taker / recorder names counted as bots, so our bot also leaves when
#   only bots are left. Attendee matches whole words in the display name.
NOTE_TAKER_KEYWORDS = [
    "assistant",
    "notetaker",
    "notetakers",
    "bot",
    "recorder",
    "otter.ai",
    "otter",
    "fireflies.ai",
    "fireflies",
    "fathom",
    "read.ai",
    "tldv",
    "tl;dv",
    "meetgeek",
    "transcriber",
]


def automatic_leave_settings(duration_minutes: Any) -> dict:
    minutes = (
        duration_minutes
        if isinstance(duration_minutes, (int, float)) and not isinstance(duration_minutes, bool) and duration_minutes > 0
        else DEFAULT_INTERVIEW_MINUTES
    )
    return {
        "max_uptime_seconds": int((minutes + BOT_EXTRA_MINUTES) * 60),
        "bot_keywords": NOTE_TAKER_KEYWORDS,
    }


class AttendeeBotClient:
    """Business logic coordinator for scheduling and querying Attendee meeting bots."""

    async def dispatch_bot(self, request: DispatchBotRequest) -> DispatchBotResponse:
        """Schedule an Attendee meeting bot for the specified interview session's scheduled_at time."""
        session_detail = await interview_session_repo.get_by_id(request.interview_session_id)

        meeting_url = request.meeting_url
        scheduled_at = None
        scheduled_at_dt: datetime | None = None
        if session_detail:
            scheduled_at = session_detail.scheduled_at
            if scheduled_at:
                try:
                    dt = datetime.fromisoformat(scheduled_at.replace("Z", "+00:00"))

                    if dt < datetime.now(timezone.utc):
                        raise ValueError(
                            "Cannot dispatch bot. The scheduled interview time is in the past."
                        )
                    scheduled_at_dt = dt
                    scheduled_at = dt.isoformat()
                except ValueError:
                    raise
                except Exception as e:
                    logger.warning(f"Failed to parse scheduled_at: {e}")

            if not meeting_url:
                meta = session_detail.interview_metadata
                if isinstance(meta, dict):
                    link = meta.get("gmeet_link")
                    if isinstance(link, str) and link.strip():
                        meeting_url = link.strip()
            if not meeting_url and getattr(session_detail, "comment", None):
                meeting_url = session_detail.comment

        if not meeting_url:
            meeting_url = "https://meet.google.com/ezs-screener-demo"

        session_meta = getattr(session_detail, "interview_metadata", None) if session_detail else None
        duration_minutes = (
            session_meta.get("duration_minutes") if isinstance(session_meta, dict) else None
        )
        attendee_req = AttendeeScheduleBotRequest(
            meeting_url=meeting_url,
            automatic_leave_settings=automatic_leave_settings(duration_minutes),
            bot_name="ezscreener",
            join_at=scheduled_at,
            transcription_settings={
                "meeting_closed_captions": {}
            },
            websocket_settings=AttendeeWebsocketSettings(
                audio=AttendeeAudioSettings(
                    url=f"{settings.websocket_url.rstrip('/')}/{request.interview_session_id}",
                    sample_rate=24000
                )
            )
        )

        attendee_res = await attendee_client.schedule_bot(attendee_req)
        dispatched_at = datetime.now(timezone.utc).isoformat()
        bot_connection_watchdog.watch(
            request.interview_session_id, attendee_res.id, scheduled_at_dt
        )

        if session_detail:
            # Fire-and-forget: warms this session's TTS cache ahead of the
            # bot actually joining, instead of only starting once Attendee's
            # WebSocket connects (see tts_prewarm.py for why). Never blocks
            # the dispatch response and never raises on failure.
            questions = coerce_questions_list(
                getattr(session_detail, "generated_questions", None)
            )
            application_id = getattr(session_detail, "application_id", None)
            intro = (
                await interview_session_repo.get_interview_intro(application_id)
                if application_id
                else None
            )
            tts_prewarm_registry.schedule(
                request.interview_session_id,
                questions,
                join_at=scheduled_at_dt,
                extra_texts=[build_greeting(**intro)] if intro else (),
            )

        return DispatchBotResponse(
            bot_id=attendee_res.id,
            interview_session_id=request.interview_session_id,
            status=attendee_res.status,
            meeting_url=attendee_res.meeting_url,
            scheduled_at=scheduled_at,
            dispatched_at=dispatched_at,
        )

    async def get_bot_status(self, bot_id: str) -> BotStatusResponse:
        """Fetch bot status from Attendee API via attendee_client."""
        attendee_res = await attendee_client.get_bot(bot_id)
        return BotStatusResponse(
            bot_id=attendee_res.id,
            status=attendee_res.status,
            meeting_url=attendee_res.meeting_url,
            duration_seconds=attendee_res.duration_seconds,
        )

    async def send_chat_message(self, bot_id: str, message: str) -> bool:
        """Post a message in the meeting chat."""
        return await attendee_client.send_chat_message(bot_id, message)

    async def leave_bot(self, bot_id: str) -> LeaveBotResponse:
        """Instruct the bot to leave the meeting."""
        return await attendee_client.leave_bot(bot_id)

    async def delete_bot(self, bot_id: str) -> bool:
        """Delete the bot from Attendee."""
        return await attendee_client.delete_bot(bot_id)


bot_client = AttendeeBotClient()


# How far ahead a (re)started service re-schedules TTS pre-warm.
REWARM_WINDOW_SECONDS = 3 * 60 * 60


async def rewarm_upcoming_sessions() -> int:
    """Re-schedule the TTS pre-warm of screenings booked before this process
    started.

    The pre-warm is scheduled in memory when the bot is dispatched, so a
    service restart lost it: the next candidate waited ~1 minute in silence
    while the greeting was synthesized live (Dec 16, 14:00). Never raises.
    """
    try:
        sessions = await interview_session_repo.list_upcoming(within_seconds=REWARM_WINDOW_SECONDS)
    except Exception as err:
        logger.warning("Could not list upcoming screenings to pre-warm", extra={"error": str(err)})
        return 0
    scheduled = 0
    for session in sessions:
        try:
            join_at = (
                datetime.fromisoformat(session.scheduled_at.replace("Z", "+00:00"))
                if session.scheduled_at
                else None
            )
            if join_at is not None and join_at.tzinfo is None:
                join_at = join_at.replace(tzinfo=timezone.utc)
            intro = (
                await interview_session_repo.get_interview_intro(session.application_id)
                if session.application_id
                else None
            )
            tts_prewarm_registry.schedule(
                session.id,
                coerce_questions_list(session.generated_questions),
                join_at=join_at,
                extra_texts=[build_greeting(**intro)] if intro else (),
            )
            scheduled += 1
        except Exception as err:
            logger.warning(
                "Could not re-schedule TTS pre-warm",
                extra={"session_id": session.id, "error": str(err)},
            )
    logger.info("Re-scheduled TTS pre-warm for upcoming screenings", extra={"sessions": scheduled})
    return scheduled


# A (re)started service watches every booked bot again: bookings can be days
# ahead, and a bot that joined up to an hour ago may still be in the meeting.
REWATCH_AHEAD_SECONDS = 60 * 24 * 60 * 60
REWATCH_LATE_SECONDS = 60 * 60


async def rewatch_booked_bots() -> int:
    """Start the connection watchdog again for bots booked before this
    process started.

    The watch is kept in memory from dispatch, so a restart lost it. When the
    bot's audio then never reached ai-core (tunnel down), nothing removed it:
    it sat in the meeting until Attendee's max uptime, 55 minutes (Dec 31,
    local). Never raises.
    """
    try:
        sessions = await interview_session_repo.list_upcoming(
            within_seconds=REWATCH_AHEAD_SECONDS, late_seconds=REWATCH_LATE_SECONDS
        )
    except Exception as err:
        logger.warning("Could not list booked screenings to watch", extra={"error": str(err)})
        return 0
    watched = 0
    for session in sessions:
        try:
            meta = session.interview_metadata if isinstance(session.interview_metadata, dict) else {}
            bot_id = meta.get("bot_id")
            if not isinstance(bot_id, str) or not bot_id:
                continue
            join_at = (
                datetime.fromisoformat(session.scheduled_at.replace("Z", "+00:00"))
                if session.scheduled_at
                else None
            )
            if join_at is not None and join_at.tzinfo is None:
                join_at = join_at.replace(tzinfo=timezone.utc)
            bot_connection_watchdog.watch(session.id, bot_id, join_at)
            watched += 1
        except Exception as err:
            logger.warning(
                "Could not watch a booked bot",
                extra={"session_id": session.id, "error": str(err)},
            )
    logger.info("Watching booked bots again after start", extra={"bots": watched})
    return watched
