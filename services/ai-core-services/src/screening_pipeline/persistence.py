"""Persistence helpers for completed questions and interview close (no websocket I/O)."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from src.screening_pipeline.evaluator import AnswerEvaluator
from src.screening_pipeline.session_api import SessionApiClient
from src.llm.client import OllamaClient
from src.screening_pipeline.routing_engine import calculate_final_weighted_score
from src.screening_pipeline.prompts import FINAL_QUALITATIVE_SUMMARY_PROMPT, RECOMMENDATION_THRESHOLD
from src.common.llm_utils import parse_llm_json
import json


def build_completed_question_payload(
    *,
    question_obj: dict,
    current_q: str,
    transcript: str,
    primary_eval: Optional[dict],
    current_eval: dict,
    question_number: int,
    follow_ups: Optional[list],
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Pure: build the Q&A entry and evaluation block for a completed question.

    Split out from persist_qa_and_evaluation (no I/O here) so the caller can
    update in-memory routing state (analysis_evaluations) synchronously, then
    persist to Core API in the background without blocking the next question.
    """
    qa_entry = AnswerEvaluator.build_qa_entry(
        question_obj, current_q, transcript, question_number, follow_ups
    )
    evaluation = AnswerEvaluator.build_evaluation_block(
        question_obj,
        current_q,
        transcript,
        primary_eval,
        current_eval,
        question_number,
        follow_ups,
    )
    return qa_entry, evaluation


async def persist_qa_and_evaluation(
    api_client: SessionApiClient,
    qa_entry: Dict[str, Any],
    evaluation: Dict[str, Any],
) -> None:
    """I/O only: save an already-built Q&A entry and evaluation to Core API.

    Saves transcript before evaluation, matching the previous synchronous
    order. Failures are logged inside SessionApiClient and do not raise —
    callers running this in the background rely on that.
    """
    await api_client.save_transcript(qa_entry)
    await api_client.save_evaluation(evaluation)


# The interview couldn't run because of EZScreen, not the candidate.
SYSTEM_FAILURE_REASONS = frozenset({"tts_unavailable", "pipeline_failed"})

_NO_SCORED_ANSWER_REASONS = {
    "candidate_absent": "the candidate did not join the meeting or never spoke",
    "candidate_silence": "the candidate stopped responding and the interview ended due to silence",
    "candidate_left": "the candidate left the meeting before answering a question",
    "meeting_ended": "the meeting ended before any question was answered",
    "transport_disconnected": "the call disconnected before any question was answered",
    "questions_completed": "the candidate skipped or did not answer every question",
    "speech_service_unavailable": (
        "our speech recognition service stopped working, so the bot could not hear "
        "the candidate (a technical problem on our side, not the candidate)"
    ),
}


# Fewer scored answers than this is too little to judge fit: the screening is
# shown as "Incomplete" instead of a score (core-api and the frontend use the
# same rule).
MIN_ANSWERS_FOR_VERDICT = 4

# Why an interview stopped before every question was asked, in HR's words.
END_REASON_TEXT = {
    "candidate_silence": "the candidate stopped responding",
    "candidate_left": "the candidate left the meeting",
    "candidate_absent": "the candidate did not join or never spoke",
    "meeting_ended": "the meeting was ended",
    "transport_disconnected": "the bot lost its connection to the meeting",
    "time_limit": "the booked interview time ran out",
    "rescheduled": "the screening was rescheduled",
    "tts_unavailable": "of a technical problem on our side",
    "pipeline_failed": "of a technical problem on our side",
    "speech_service_unavailable": (
        "our speech recognition service stopped working and the bot could not hear "
        "the candidate's answers"
    ),
}

# Ended by a problem on our side while the candidate was still answering:
# HR should reschedule, not judge the candidate on the partial result.
RESCHEDULE_REASONS = frozenset({"speech_service_unavailable"})


def is_incomplete(answered: int) -> bool:
    """Too few answers to judge the candidate's fit."""
    return answered < MIN_ANSWERS_FOR_VERDICT


def no_scored_answers_summary(termination_reason: str) -> Dict[str, Any]:
    """Final summary for an interview that ended with nothing to score."""
    why = _NO_SCORED_ANSWER_REASONS.get(
        termination_reason, "no question received a scorable answer"
    )
    return {
        "raw_must_have_score": 0.0,
        "raw_domain_expertise_score": 0.0,
        "raw_good_to_have_score": 0.0,
        "raw_lacking_skill_score": 0.0,
        "total_score": 0.0,
        "max_possible_score": 100.0,
        "overall_score": 0.0,
        "final_recommendation": (
            f"• No answers were scored: {why}.\n"
            + (
                "• Reschedule the screening; the candidate was not at fault."
                if termination_reason in RESCHEDULE_REASONS
                else "• Review the transcript and recording before deciding; "
                "consider rescheduling the screening."
            )
        ),
        "termination_reason": termination_reason,
    }


async def persist_interview_close(
    api_client: SessionApiClient,
    llm_client: OllamaClient,
    evaluations: List[Dict[str, Any]],
    transcript_log: List[Dict[str, Any]],
    termination_reason: str = "questions_completed",
) -> None:
    """Persist final summary and full conversational transcript."""
    # The conversation itself is valuable audit data even if the candidate
    # leaves before producing a scoreable answer.  Always save it.
    if not evaluations:
        # Bug-038: without a final summary the analysis page said "not
        # available yet" forever. Close every candidate-side interview with
        # a definite (zero-score) result that says why nothing was scored.
        # A failure on our side isn't the candidate's result, so skip those.
        if termination_reason not in SYSTEM_FAILURE_REASONS:
            await api_client.save_final_summary(
                no_scored_answers_summary(termination_reason)
            )
        await api_client.save_interview_metadata(transcript_log)
        return

    final_summary_payload = await build_final_summary(
        llm_client, evaluations, termination_reason=termination_reason
    )
    await api_client.save_final_summary(final_summary_payload)
    await api_client.save_interview_metadata(transcript_log)


async def build_final_summary(
    llm_client: OllamaClient,
    evaluations: List[Dict[str, Any]],
    *,
    termination_reason: str = "questions_completed",
) -> Dict[str, Any]:
    """Weighted scores plus the qualitative summary for scored evaluations.

    Shared by the live interview close and HR's re-evaluation, so both
    produce the same numbers from the same answers.
    """
    summary_math = calculate_final_weighted_score(evaluations)

    termination_context = "The interview completed successfully after asking the designated questions."
    if termination_reason == "fatal_failure":
        termination_context = "CRITICAL: The interview was terminated early because the candidate failed to recover their score across multiple categories. They struggled significantly."
    elif termination_reason == "not_eligible_early":
        termination_context = "The interview was ended early: the candidate's answers to the first 4 compulsory questions (must-have and domain) scored below 3 out of 10, so the remaining questions were not asked."
    elif termination_reason == "time_limit":
        termination_context = "The interview reached the end of its booked time after the compulsory questions, so the remaining questions were not asked. This is not a judgement on the candidate."
    elif termination_reason == "not_eligible":
        termination_context = "The interview was ended early: the candidate's answers to the 8 compulsory questions (must-have, domain, good-to-have and skill-gap) scored below 5 out of 10, so the remaining questions were not asked."
    elif termination_reason == "candidate_silence":
        termination_context = "CRITICAL: The interview was terminated early because the candidate became completely unresponsive and stopped answering."
    elif termination_reason == "speech_service_unavailable":
        termination_context = "IMPORTANT: The interview ended early because EZScreen's speech recognition service stopped working (a technical problem on our side). The candidate was still answering but could not be heard. Do NOT describe the candidate as unresponsive, silent or disengaged, and do not penalise them for the questions that were not asked."
    elif termination_reason == "re_evaluation":
        termination_context = "HR re-scored the saved answers after the interview. Do not speculate about how or why the interview ended."

    prompt = FINAL_QUALITATIVE_SUMMARY_PROMPT.format(
        category_scores=json.dumps(summary_math["category_averages"], indent=2),
        weighted_scores=json.dumps(summary_math["raw_scores"], indent=2),
        overall_score=summary_math["overall_score"],
        total_raw_score=summary_math["total_raw_score"],
        transcript=json.dumps(evaluations, indent=2),
    )
    incomplete = termination_reason != "re_evaluation" and is_incomplete(len(evaluations))
    if incomplete:
        termination_context += (
            f" Only {len(evaluations)} question(s) were answered, which is too few to judge "
            "the candidate's fit. Do NOT call the candidate a strong, moderate or weak fit; "
            "describe only the answers given and say the screening is incomplete."
        )
    prompt += f"\n\n═══ INTERVIEW TERMINATION REASON ═══\n{termination_context}\nIf the interview was terminated early, explicitly state why in the final bullet point."
    
    interview_summary_points = []
    try:
        res = await llm_client.openai_chat_generate(
            prompt=prompt, 
            system="You are a strict JSON returning AI.", 
            temperature=0.2
        )
        parsed = parse_llm_json(res.response)
        if isinstance(parsed, dict) and "interview_summary" in parsed:
            interview_summary_points = parsed["interview_summary"]
    except Exception as e:
        interview_summary_points = ["Evaluation complete, but failed to generate qualitative summary."]

    formatted_summary = "\n".join(f"• {pt}" for pt in interview_summary_points) if isinstance(interview_summary_points, list) else str(interview_summary_points)
    # Stated by us, not left to the AI summary (which may be unavailable).
    ended_early = {
        "not_eligible_early": (
            f"• Ended early: the first {len(evaluations)} compulsory questions scored "
            f"{summary_math['overall_score']}/10, below 3, so the remaining questions were not asked."
        ),
        "not_eligible": (
            f"• Ended early: the 8 compulsory questions scored {summary_math['overall_score']}/10, "
            "below 5, so the remaining questions were not asked."
        ),
        "time_limit": "• Ended at the booked interview time; the remaining questions were not asked.",
    }.get(termination_reason)
    if incomplete and termination_reason in RESCHEDULE_REASONS:
        ended_early = (
            f"• Incomplete: only {len(evaluations)} question(s) were answered before "
            f"{END_REASON_TEXT[termination_reason]}. This is a technical problem on our "
            "side, not the candidate's; reschedule the screening."
        )
    elif incomplete:
        why = END_REASON_TEXT.get(termination_reason)
        ended_early = (
            f"• Incomplete: only {len(evaluations)} question(s) were answered"
            + (f" because {why}" if why else "")
            + "; that is too few to judge fit. Consider rescheduling the screening."
        )
    elif termination_reason in RESCHEDULE_REASONS:
        ended_early = (
            f"• Ended early: {END_REASON_TEXT[termination_reason]}, so the remaining "
            "questions were not asked. The score covers only the answered questions; "
            "you can reschedule the screening for a complete result."
        )
    if ended_early:
        formatted_summary = f"{ended_early}\n{formatted_summary}" if formatted_summary else ended_early

    return {
        "raw_must_have_score": summary_math["raw_scores"].get("must_have_matched", 0.0),
        "raw_domain_expertise_score": summary_math["raw_scores"].get("experience_domain", 0.0),
        "raw_good_to_have_score": summary_math["raw_scores"].get("good_to_have", 0.0),
        "raw_lacking_skill_score": summary_math["raw_scores"].get("lacking_skill", 0.0),
        "total_score": summary_math["total_raw_score"],
        "max_possible_score": 100.0,
        "overall_score": summary_math["overall_score"],
        "final_recommendation": formatted_summary,
        # Kept for HR (why it ended); a re-evaluation keeps the original reason.
        **(
            {"termination_reason": termination_reason}
            if termination_reason != "re_evaluation"
            else {}
        ),
    }
