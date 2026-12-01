from pydantic import BaseModel, Field
from typing import List, Literal, Optional, Dict, Any
from src.parsing.schemas import ParsedJDData, ParsedResumeData


class GenerateQuestionsRequest(BaseModel):
    interview_session_id: str = Field(
        ...,
        description="UUID of the interview session, or job id for job-level banks",
    )
    parsed_jd: ParsedJDData = Field(..., description="Parsed JD JSON from Pipeline A")
    job_fit_analysis: Dict[str, Any] | None = Field(
        default=None,
        description="Full match analysis JSON from matching; required for candidate sessions",
    )
    parsed_resume: ParsedResumeData | None = Field(
        default=None,
        description="Parsed resume JSON; used with job_fit for candidate-specific questions",
    )
    question_sets: Literal["both", "l1_l2"] = Field(
        default="both",
        description=(
            "both: screening set plus the deeper L1/L2 set. "
            "l1_l2: only the deeper set (job question bank)."
        ),
    )


class GeneratedQuestion(BaseModel):
    id: int = Field(..., description="Sequential question number (1-15)")
    category: str = Field(..., description="must_have_matched | lacking_skill | good_to_have | experience_domain")
    skill_focus: str = Field(..., description="The specific skill or topic being tested")
    question: str = Field(..., description="The interview question text")
    expected_keywords: List[str] = Field(default_factory=list, description="3 to 5 keywords a correct answer must touch")
    answer_depth: str = Field(..., description="aware | partial_depth | full_depth")


class GenerateQuestionsResponse(BaseModel):
    interview_session_id: str | None = None
    status: str = "success"
    # The set a caller that only reads `questions` should use. For "both" that
    # is the screening set; for "l1_l2" it is the deeper set.
    questions: Optional[List[GeneratedQuestion]] = None
    screening_questions: Optional[List[GeneratedQuestion]] = None
    l1_l2_questions: Optional[List[GeneratedQuestion]] = None
    count: int = 0
    l1_l2_count: int = 0
    error_message: Optional[str] = None
