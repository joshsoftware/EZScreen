import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, SmallInteger, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.db.base import Base


class CandidateFeedback(Base):
    """A candidate's optional feedback on one AI screening attempt.

    Ratings are 1-5. A row exists only once the candidate submits the form
    linked from the meeting chat at the end of the interview.
    """

    __tablename__ = "candidate_feedback"
    __table_args__ = (
        UniqueConstraint(
            "interview_session_id", "attempt", name="uq_candidate_feedback_session_attempt"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    interview_session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("interview_session.id", ondelete="CASCADE"),
        nullable=False,
    )
    # The screening attempt (a reschedule reuses the session row).
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    overall_rating: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    communication_rating: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    question_clarity_rating: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    audio_timing_rating: Mapped[int | None] = mapped_column(SmallInteger, nullable=True)
    difficulties: Mapped[str | None] = mapped_column(Text, nullable=True)
    comments: Mapped[str | None] = mapped_column(Text, nullable=True)
    submitted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    interview_session = relationship("InterviewSession")
