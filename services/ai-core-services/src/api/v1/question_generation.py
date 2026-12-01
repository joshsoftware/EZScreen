from fastapi import APIRouter
from src.question_generation.schemas import GenerateQuestionsRequest, GenerateQuestionsResponse
from src.question_generation.generator import question_generator
from src.core.logger import logger

router = APIRouter(tags=["Question Generation"])


@router.post("/generate", response_model=GenerateQuestionsResponse)
async def generate_questions_endpoint(request: GenerateQuestionsRequest):
    """
    Generates interview questions.

    Candidate sessions send question_sets=both (the default): a short screening
    set and the deeper L1/L2 set. Job-level banks send question_sets=l1_l2.
    """
    logger.info(
        f"Received question generation request for session: {request.interview_session_id}"
    )
    return await question_generator.generate(request)
