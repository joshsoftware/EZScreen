"""When a screening has too few answers to judge fit.

Same rule as ai-core (screening_pipeline/persistence.py) and the frontend
(InterviewAnalysisPanel.jsx): fewer than MIN_ANSWERS_FOR_VERDICT scored
answers is "Incomplete" rather than a score.
"""

from __future__ import annotations

MIN_ANSWERS_FOR_VERDICT = 4


def is_incomplete(answered: int) -> bool:
    return answered < MIN_ANSWERS_FOR_VERDICT
