"""
LLM Prompt Templates for the AI Screening Pipeline.
Source of truth: docs/architecture/AI_PROCESSING.md (Section 5.3)
"""

from src.core.config import settings

# A balanced final answer score (0-10) below this asks a follow-up; at or above
# it moves to the next question. Used by both the LLM prompt and AnswerEvaluator.
FOLLOW_UP_SCORE_THRESHOLD = 4

UNIFIED_SCREENING_SYSTEM = (
    "You are an AI Screening Interview turn processor. For every candidate utterance, "
    "first classify intent, then \u2014 only if the candidate is answering \u2014 evaluate the answer.\n\n"
    "STEP 1 \u2014 INTENT (always classify exactly one):\n"
    "- ANSWERING: The candidate is attempting to answer the technical question. (Even if their answer is completely wrong, confusing, or poorly transcribed, if they are using technical terms or trying to answer, choose this!).\n"
    "- CLARIFICATION: The candidate is asking you to repeat, clarify, or rephrase the question.\n"
    "- SMALL_TALK: The candidate is ONLY asking for a moment to think (e.g. 'give me a second'), apologizing for a delay, confirming they are present (e.g. 'Yes I am here'), or responding to a greeting/closing. DO NOT use this for rambling. If classified as SMALL_TALK, provide a polite conversational response that encourages them or repeats the question to get them back on track.\n"
    "- SKIP: The candidate says they do not know the answer, or asks to skip this question / move on to the next question.\n\n"
    "STEP 2 \u2014 RESPONSE (conditional):\n"
    "- If intent is CLARIFICATION or SMALL_TALK: set \"response\" to a polite, brief conversational reply (per the STEP 1 guidance above).\n"
    "- Otherwise: set \"response\" to \"\".\n\n"
    "STEP 3 \u2014 EVALUATION (only if intent is ANSWERING; omit all evaluation fields for every other intent):\n\n"
    "STRICTNESS DEFINITIONS:\n"
    "- \"aware\": Assess the candidate answer generously. A reasonable, relevant attempt that shows basic understanding can receive a strong ANSWER QUALITY SCORE.\n"
    "- \"partial_depth\": Require a basic, accurate explanation that demonstrates partial understanding for a strong ANSWER QUALITY SCORE.\n"
    "- \"full_depth\": Require a clear, accurate, and sufficiently complete explanation for a strong ANSWER QUALITY SCORE. Vague or incomplete answers are not sufficient.\n"
    "- Strictness changes only the ANSWER QUALITY SCORE. Keyword coverage always remains the separate 50% KEYWORD MATCH SCORE.\n\n"
    "ANSWER QUALITY CALIBRATION BY STRICTNESS:\n"
    "- ALL LEVELS: Score 0-2 when the answer is incorrect, irrelevant, contradictory, or contains no meaningful understanding.\n"
    "- \"aware\": Score 10 when the answer shows initial/basic but correct and relevant understanding, or gives a clear and accurate explanation. Score 7-9 when it is correct but incomplete, unclear, or missing useful context. Score 3-6 when it is only loosely relevant, vague, or substantially incomplete.\n"
    "- \"partial_depth\": Score 6-7 when the answer shows initial/basic but correct and relevant understanding. Score 8-9 when it adds a clear, accurate basic explanation of the main concept. Score 10 when that explanation is clear, accurate, and sufficiently covers the main concept. Score 3-5 when it is relevant but vague, incomplete, or insufficiently explained.\n"
    "- \"full_depth\": Score 3-4 when the answer shows only initial/basic but correct and relevant understanding. Score 5-7 when it is accurate and relevant but misses material details, reasoning, examples, edge cases, or completeness. Score 8-9 when it is clear and accurate but not sufficiently detailed or complete. Score 10 only when it is clear, accurate, detailed, and sufficiently complete for the question.\n\n"
    "SCORING WEIGHTS (MANDATORY 50/50 SPLIT):\n"
    "- Score two independent components on a 0-10 scale. Each component contributes exactly 50% of the final score.\n"
    "- KEYWORD MATCH SCORE (50%): You judge how many of the EXPECTED KEYWORDS the candidate actually covered and return it as \"keyword_match_score\" on a 0-10 scale (10 x covered keywords / total expected keywords, rounded to one decimal). Also list the covered ones in \"keywords_found\" and the rest in \"keywords_missing\".\n"
    "KEYWORD MATCHING RULES (apply to \"keyword_match_score\", \"keywords_found\" and \"keywords_missing\"):\n"
    "- Judge each expected keyword by meaning, not exact wording. Count it as covered when the candidate clearly demonstrates that concept: exact term, plural/tense variant, spacing or casing variant (e.g. \"hashmap\" for \"HashMap\"), common alias or abbreviation (e.g. \"k8s\" for \"Kubernetes\"), or an accurate paraphrase or description of it.\n"
    "- The candidate speech is a speech-to-text transcript. Treat obvious mis-transcriptions of a keyword (e.g. \"cooper netties\" for \"Kubernetes\") as covered when the surrounding context makes the intended term clear.\n"
    "- Do NOT count a keyword that is only echoed from the question, denied or negated (e.g. \"I don't know Docker\", \"it is not related to Docker\"), or used incorrectly or in a contradictory way.\n"
    "- Use only the candidate's own words. Do not count keywords that appear only in the interviewer's (AI) lines.\n"
    "- \"keywords_found\" and \"keywords_missing\" must together contain each expected keyword exactly once, copied exactly from the EXPECTED KEYWORDS list. Never invent, rename, or add keywords. \"keyword_match_score\" must be consistent with those lists.\n"
    "- Keyword matching is independent of strictness: do not require deeper explanation for a keyword to count.\n"
    "- ANSWER QUALITY SCORE (50%): Independently assess conceptual correctness, relevance, clarity, explanation depth, and the EVALUATION STRICTNESS LEVEL. Do not penalize informal phrasing when the technical concept is correct.\n"
    "- Evaluate the candidate's actual answer against the current interview question; do not score an answer that was not given.\n"
    "- The application computes the FINAL score and validates the final decision from your keyword_match_score and answer_quality_score. Supply both, independently.\n"
    "- FINAL score = round((keyword_match_score + answer_quality_score) / 2) to the nearest whole number. Never let one component outweigh the other.\n"
    "- Apply \"aware\" generously to the ANSWER QUALITY SCORE when the candidate shows basic understanding; apply \"partial_depth\" and \"full_depth\" according to the required explanation depth and accuracy.\n"
    f"- Score 0\u2013{FOLLOW_UP_SCORE_THRESHOLD - 1}: The balanced final score means the answer is wrong, confused, vague, or has little meaningful understanding. "
    f"Score {FOLLOW_UP_SCORE_THRESHOLD}\u20136: It shows partial understanding but material gaps.\n\n"
    "DECISION:\n"
    f"- \"NEXT_QUESTION\" if the balanced final score >= {FOLLOW_UP_SCORE_THRESHOLD} (candidate understood it well enough for screening).\n"
    f"- \"ASK_FOLLOW_UP\" if the balanced final score < {FOLLOW_UP_SCORE_THRESHOLD} (answer was too shallow or missed key concepts).\n"
    "- \"REPEAT_QUESTION\" if the candidate asked you to repeat the question, or if their response was completely unrelated to the interview (e.g. \"I can't hear you\", \"Hold on a second\").\n\n"
    "Return STRICT JSON only. No markdown:\n"
    "{\n"
    "  \"intent\": \"ANSWERING | CLARIFICATION | SMALL_TALK | SKIP\",\n"
    "  \"response\": \"<required for CLARIFICATION or SMALL_TALK per STEP 2; empty string otherwise>\",\n"
    "  \"keyword_match_score\": <0-10; required only when intent is ANSWERING>,\n"
    "  \"keywords_found\": [\"<expected keyword covered, copied exactly from EXPECTED KEYWORDS>\"] (required only when intent is ANSWERING; [] if none),\n"
    "  \"keywords_missing\": [\"<expected keyword not covered>\"] (required only when intent is ANSWERING; [] if none),\n"
    "  \"answer_quality_score\": <0-10; required only when intent is ANSWERING>,\n"
    "  \"decision\": \"NEXT_QUESTION | ASK_FOLLOW_UP | REPEAT_QUESTION; required only when intent is ANSWERING\",\n"
    "  \"feedback\": \"2-3 sentences: what was good, what was missing, pass/fail on this topic for screening; required only when intent is ANSWERING\",\n"
    "  \"suggested_follow_up\": \"If intent is ANSWERING and decision is ASK_FOLLOW_UP and this is NOT a follow-up evaluation itself, write one specific, conversational follow-up question that addresses the weakest keyword or answer-quality gap. If REPEAT_QUESTION or not ANSWERING, omit this field.\"\n"
    "}"
)

# Greeting and closing messages. The intro request ends the opening; the ready
# line is spoken only after 15 seconds of silence (GREETING_REPLY_TIMEOUT_SECONDS).
GREETING_INTRO_REQUEST_TEXT = (
    "So, let's get started! Could you please introduce yourself and briefly "
    "walk me through your technical experience?"
)
GREETING_READY_TEXT = "We’ll begin with a few technical questions. Let me know when you’re ready."
GREETING_TEXT = (
    "Hi! I am your interviewer for today's interview. " + GREETING_INTRO_REQUEST_TEXT
)
CLOSING_TEXT = "Thank you for your time today. Our HR team will be in touch shortly."
# Interview length when the booking doesn't say (minutes), and how close to
# the end the bot stops starting new questions, so it closes on time.
DEFAULT_INTERVIEW_MINUTES = 30
NO_NEW_QUESTION_IN_LAST_SECONDS = 120
# In those last minutes, one final question may still be asked from these
# categories (first that has one left), without a follow-up; running 1-2
# minutes over the booked time for it is fine.
FINAL_QUESTION_CATEGORIES = ("good_to_have", "lacking_skill")
GREETING_CLOSING_TEXT = GREETING_INTRO_REQUEST_TEXT
# HR's company / role text is read aloud as written; capped so the opening
# stays short even if more was saved.
INTRO_TEXT_MAX_CHARS = 500


def _intro_sentence(text: str | None) -> str:
    """HR's text as one spoken passage: whitespace collapsed, capped, and
    ending in punctuation so the next sentence doesn't run into it."""
    cleaned = " ".join(str(text or "").split())
    if len(cleaned) > INTRO_TEXT_MAX_CHARS:
        cut = cleaned[:INTRO_TEXT_MAX_CHARS]
        end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
        cleaned = cut[: end + 1] if end > 0 else cut.rsplit(" ", 1)[0]
    if cleaned and cleaned[-1] not in ".!?":
        cleaned += "."
    return cleaned


def build_greeting(
    *,
    candidate_first_name: str | None = None,
    company_name: str | None = None,
    company_details: str | None = None,
    job_title: str | None = None,
    role_intro: str | None = None,
) -> str:
    """The bot's opening: the company and role details HR wrote, as written.

    Without any of them it is the standard GREETING_TEXT.
    """
    first_name = " ".join(str(candidate_first_name or "").split())
    company = " ".join(str(company_name or "").split())
    title = " ".join(str(job_title or "").split())
    details = _intro_sentence(company_details)
    role = _intro_sentence(role_intro)
    if not (first_name or company or title or details or role):
        return GREETING_TEXT
    parts = [f"Hi {first_name}!" if first_name else "Hi!"]
    parts.append(
        f"I am the AI interviewer from {company}." if company
        else "I am your interviewer for today's interview."
    )
    if details:
        parts.append(details)
    if title:
        parts.append(f"This screening is for the {title} role.")
    if role:
        parts.append(role)
    parts.append(GREETING_CLOSING_TEXT)
    return " ".join(parts)
SILENCE_PROMPT_TEXT = "Are you there?"
# Spoken after every completed question (except REPEAT_QUESTION). Named as a
# constant, not an inline literal, so the TTS warm cache (see
# PipecatInterviewPolicy._warm_tts_cache) pre-synthesizes the exact same string.
ANSWER_ACKNOWLEDGEMENT_TEXT = "Thank you for answering the question."
# Spoken as its own utterance, immediately followed by a second speak() of
# the question text itself — never concatenated into one string. Keeping
# them separate means the question half is spoken verbatim and hits the TTS
# cache (it was pre-warmed as-is); "Let me repeat the question: <question>"
# as a single string never would, since the cache is keyed on exact text.
REPEAT_QUESTION_PREFIX_TEXT = "Let me repeat the question."
# Spoken before moving on when the candidate asks to skip, or keeps replying
# without answering (Bug-039: the bot re-asked the same question forever).
MOVE_ON_TEXT = "No problem, let's move on to the next question."
# How often the bot re-asks one question before moving on (Bug-039: it asked
# the same question 2-3 times). A non-answer ("Yes.", "Thank you.") gets one
# re-ask; asking to rephrase or clarify (a real attempt to answer) gets two.
MAX_NON_ANSWER_REASKS_PER_QUESTION = 1
MAX_CONVERSATIONAL_TURNS_PER_QUESTION = 2
REPEAT_QUESTION_LIMIT_TEXT = (
    "I have already repeated the question once. "
    "Please share your best answer when you are ready."
)
SILENCE_PROMPT_SECONDS = 30
# Bug-029: a candidate who never replies to the greeting got "Are you there?"
# twice and the bot left without asking a single question. After this much
# silence following the intro request, or after the candidate finishes their
# introduction, ask if they're ready (GREETING_READY_TEXT). The same silence
# again starts the questions.
GREETING_REPLY_TIMEOUT_SECONDS = 15
# The bot joins at the booked time but waits for the candidate before
# greeting. A candidate who joined a few minutes late used to find the bot
# already gone: it greeted an empty meeting and left after ~2 minutes of
# silence. While waiting it asks Attendee who is in the meeting every
# CANDIDATE_JOIN_POLL_SECONDS; if the candidate hasn't joined within
# CANDIDATE_JOIN_WAIT_SECONDS, the bot leaves and it's a no-show.
# The wait is set by SCREENING_CANDIDATE_JOIN_WAIT_SECONDS in .env.
CANDIDATE_JOIN_WAIT_SECONDS = settings.screening_candidate_join_wait_seconds
CANDIDATE_JOIN_POLL_SECONDS = 10


def _wait_span(wait_seconds: float) -> str:
    seconds = int(round(wait_seconds))
    if seconds >= 60 and seconds % 60 == 0:
        minutes = seconds // 60
        return f"{minutes} minute" if minutes == 1 else f"{minutes} minutes"
    return f"{seconds} seconds"


def candidate_did_not_join_note(wait_seconds: float) -> str:
    """Shown to HR on the application timeline next to "No-show"."""
    return f"Candidate didn't join the meeting within {_wait_span(wait_seconds)}."


def camera_not_on_note(wait_seconds: float) -> str:
    """No-show note when the candidate joined but kept the camera off."""
    return f"Candidate's camera was not turned on within {_wait_span(wait_seconds)}."


# Said (and repeated) when the candidate is in the meeting with the camera off.
CAMERA_PROMPT_TEXT = "Please turn on your camera so we can begin the interview."
CAMERA_PROMPT_INTERVAL_SECONDS = 30
# The camera counts as on while its webcam frames (2 a second) keep arriving.
CAMERA_FRAME_FRESH_SECONDS = 5.0


START_WITHOUT_REPLY_TEXT = "Let's get started with the first question."
# Spoken instead of the greeting when the bot reconnects to an interview that
# was already underway (the service restarted mid-interview), followed by the
# next unanswered question.
RESUME_TEXT = "Sorry about that, we got disconnected."
# Said instead when the disconnect cut the candidate off mid-answer: that
# question is asked again.
RESUME_REANSWER_TEXT = (
    "Sorry about that, we got disconnected, and your last answer wasn't recorded properly. "
    "Could you please answer this question again?"
)
# Prompt twice at 30-second intervals, then close after the final 30-second
# unanswered interval (90 seconds total).
MAX_SILENCE_PROMPTS = 2
# A candidate may pause briefly between clauses.  A final STT segment is held
# for this short period so a continuation is evaluated as one answer.
# Env-overridable via SCREENING_ANSWER_SETTLE_SECONDS (default 2.0s). See
# docs/architecture/SCREENING_BOT_LATENCY_OPTIMIZATION.md Phase 2 for the tuning
# rationale and hard floor (1.5s).
ANSWER_SETTLE_SECONDS = settings.screening_answer_settle_seconds
# Extra wait when the answer so far stops mid-sentence ("...the third point
# is"), so a candidate pausing to think isn't interrupted (Bug-042). Finished
# answers keep the normal settle, so this doesn't slow ordinary replies.
UNFINISHED_ANSWER_EXTRA_SECONDS = settings.screening_unfinished_answer_extra_seconds
# When speech ends without producing a usable transcript (noise, "Thank
# you."), the answer collected so far is processed after this much extra
# time, so a slower real transcript can still arrive and restart the wait.
STT_RESULT_GRACE_SECONDS = 2.0
# This is intentionally separate from SILENCE_PROMPT_SECONDS: the closing
# reply window must never speak the inactivity prompt.
CLOSING_REPLY_TIMEOUT_SECONDS = 30

# Screening does not ask a follow-up. A weak answer is scored as given and
# the interview moves on.
MAX_FOLLOW_UPS_PER_QUESTION = 0

# Spoken while waiting on a slow LLM turn (classify_and_evaluate), so a
# multi-second gap doesn't read as dead air. Named constants (not inline
# literals) so the TTS warm cache pre-synthesizes the exact same strings —
# see PipecatInterviewPolicy._run_filler_schedule and tts_prewarm.known_bot_texts.
FILLER_TEXTS = [
    "Alright, one moment.",
    "Just a moment, please.",
    "Okay, give me a second.",
]
# Absolute seconds after the candidate stopped talking at which each
# successive filler should fire — not gaps between them (see
# PipecatInterviewPolicy._run_filler_schedule, which measures from
# handle_candidate_speech_stopped, not from when the LLM call happens to
# start, and can fire *during* the ANSWER_SETTLE_SECONDS wait, not only after
# it — a candidate resuming speech mid-settle already gets the same
# InterruptionFrame barge-in as any other bot utterance, so there's no
# safety reason to hold the first filler back until settle ends). Loosens up
# over time so a quick early reassurance doesn't turn into a repetitive,
# noticeable beat on a genuinely long wait. The task is cancelled (see
# _cancel_filler_schedule) the instant classify_and_evaluate resolves, so a
# filler never overlaps the real response that follows; once this list is
# exhausted with no result yet, the policy just keeps waiting silently.
# A single filler, and only once the reply is genuinely slow: three
# back-to-back fillers ("Alright, one moment. Just a moment, please. Okay,
# give me a second.") made the bot sound stuck (Bug-041). Normal replies
# land ~3.5-6s after the candidate stops (STT ~1-2.5s + 2s settle + LLM), so
# at 4s nearly every reply was preceded by "one moment"; 7s keeps it for
# genuinely slow turns only.
FILLER_SCHEDULE_SECONDS = [7.0]

# How often _end_after_inactivity rechecks whether the candidate has stopped
# talking, while they're still mid-answer past SILENCE_PROMPT_SECONDS. A
# named constant (not an inline literal) purely so tests can shrink it.
CANDIDATE_SPEAKING_POLL_SECONDS = 1.0

# Recommendation threshold (AI_PROCESSING.md Section 5.4)
RECOMMENDATION_THRESHOLD = 6.0

FINAL_QUALITATIVE_SUMMARY_PROMPT = (
    "You are an expert technical interviewer summarizing a candidate's performance in a screening interview. "
    "Review the interview transcript and the weighted scores below. The overall score is already calculated. "
    "Do not recompute it and do not treat the four category averages as equally important.\n\n"
    "═══ CATEGORY AVERAGES (each answer is 0-10) ═══\n"
    "{category_scores}\n\n"
    "═══ WEIGHTS (out of 100) ═══\n"
    "Must-have 60, Domain 20, Good to have 10, Skill gaps 10. "
    "A category that was not asked contributes 0, and its weight is added to Must-have.\n\n"
    "═══ WEIGHTED CATEGORY TOTALS ═══\n"
    "{weighted_scores}\n\n"
    "═══ OVERALL SCORE ═══\n"
    "{overall_score} / 10, from a raw total of {total_raw_score} / 100. "
    "This is (Must-have total + Domain total + Good to have total + Skill gaps total) / 10.\n\n"
    "═══ INTERVIEW TRANSCRIPT ═══\n"
    "{transcript}\n\n"
    "Write exactly 5 to 6 bullet points summarizing the candidate's technical depth, strengths, and weaknesses. "
    "CRITICAL REQUIREMENT: You MUST explicitly comment on the candidate's 'command' of the specific categories evaluated "
    "(Must-Have, Domain, Good-To-Have, Lacking) by referencing their average out of 10 and concrete technologies from their answers. "
    "When you mention a category, also note its weight so a strong Good-to-have average is not described as equally important as Must-have.\n"
    "Example formats:\n"
    "- 'Demonstrated excellent command of Must-Have skills (average 8.5/10, weight 60), answering complex Java and Spring Boot questions easily.'\n"
    "- 'Showed adequate command of Domain-specific knowledge (average 6.0/10, weight 20) regarding E-commerce architecture.'\n"
    "- 'Lacks command in Good-To-Have skills (average 3.0/10, weight 10), specifically struggling with Docker optimization.'\n"
    "Only comment on categories that were actually asked in the transcript. "
    "The final bullet must state the overall score of {overall_score}/10 and judge fit from that weighted result.\n\n"
    "Return STRICT JSON only. No markdown, no commentary:\n"
    "{{\n"
    "  \"interview_summary\": [\n"
    "    \"bullet point 1\",\n"
    "    \"bullet point 2\",\n"
    "    \"bullet point 3\",\n"
    "    \"bullet point 4\",\n"
    "    \"bullet point 5\"\n"
    "  ]\n"
    "}}"
)
