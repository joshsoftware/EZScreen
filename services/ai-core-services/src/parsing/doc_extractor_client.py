"""Client for doc-extractor, the shared document reading service.

doc-extractor reads a PDF or Word file (its text layer, or OCR for scanned
pages), asks the LLM to fill a JSON template and returns the answer. EZScreen
sends what to read (the template) and how (the instructions); the resume and
JD cleanup after it (highlights, experience years, schema checks) stays here.

POST <DOC_EXTRACTOR_URL>/extract, multipart: client_name, file, template,
instructions; EZScreen's key in the X-API-Key header.
"""

import json

import httpx

from src.core.config import settings
from src.core.logger import logger

# Our name at doc-extractor; it must match DOC_EXTRACTOR_API_KEY.
CLIENT_NAME = "ezscreen"


class DocExtractorError(ValueError):
    """doc-extractor could not be reached or could not read the file."""


def is_enabled() -> bool:
    return bool(settings.doc_extractor_url.strip())


async def extract(content: bytes, file_name: str, template: dict, instructions: str) -> tuple[dict, str]:
    """Returns (data, text): the filled template and the document text the LLM read."""
    url = f"{settings.doc_extractor_url.strip().rstrip('/')}/extract"
    try:
        async with httpx.AsyncClient(timeout=settings.doc_extractor_timeout_seconds) as client:
            response = await client.post(
                url,
                headers={"X-API-Key": settings.doc_extractor_api_key},
                data={
                    "client_name": CLIENT_NAME,
                    "template": json.dumps(template),
                    "instructions": instructions,
                },
                files={"file": (file_name, content)},
            )
    except httpx.HTTPError as err:
        raise DocExtractorError(f"Document reading service unavailable: {err}") from err

    try:
        body = response.json()
    except ValueError:
        body = None

    if (
        response.status_code == 200
        and isinstance(body, dict)
        and body.get("status") == "success"
        and isinstance(body.get("data"), dict)
    ):
        logger.info(
            "Document read by doc-extractor",
            extra={"file_name": file_name, "source": body.get("source"), "chars": len(body.get("text") or "")},
        )
        return body["data"], body.get("text") or ""

    message = None
    if isinstance(body, dict):
        message = body.get("error_message") or body.get("detail")
    raise DocExtractorError(str(message or f"Document reading service returned {response.status_code}"))
