"""Reading resumes and JD files with doc-extractor (the shared document service)."""

import json
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from src.core.config import settings
from src.parsing import doc_extractor_client
from src.parsing.jd_form_prompt_builder import JD_FORM_INSTRUCTIONS, JD_FORM_TEMPLATE
from src.parsing.jd_parser import JDParser
from src.parsing.prompt_builder import RESUME_INSTRUCTIONS, RESUME_TEMPLATE, resume_prompt_builder
from src.parsing.resume_parser import ResumeParser


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setattr(settings, "doc_extractor_url", "http://doc-extractor.test/")
    monkeypatch.setattr(settings, "doc_extractor_api_key", "secret")


@pytest.fixture
def disabled(monkeypatch):
    monkeypatch.setattr(settings, "doc_extractor_url", "")


def fake_service(monkeypatch, status_code, body, seen=None):
    """Answers doc-extractor requests without a network."""

    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        return httpx.Response(status_code, json=body)

    real_client = httpx.AsyncClient

    def client(**kwargs):
        return real_client(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(doc_extractor_client.httpx, "AsyncClient", client)


# --- the client --------------------------------------------------------------


@pytest.mark.asyncio
async def test_client_sends_name_key_template_and_instructions(enabled, monkeypatch):
    seen = []
    fake_service(monkeypatch, 200, {"status": "success", "data": {"title": "Dev"}, "text": "JD text"}, seen)

    data, text = await doc_extractor_client.extract(b"%PDF-1.4", "jd.pdf", {"title": None}, "rules")

    assert (data, text) == ({"title": "Dev"}, "JD text")
    request = seen[0]
    assert str(request.url) == "http://doc-extractor.test/extract"
    assert request.headers["X-API-Key"] == "secret"
    body = request.content.decode(errors="replace")
    assert 'name="client_name"\r\n\r\nezscreen' in body
    assert 'name="instructions"\r\n\r\nrules' in body
    assert json.dumps({"title": None}) in body


@pytest.mark.asyncio
async def test_client_raises_the_service_error_message(enabled, monkeypatch):
    fake_service(monkeypatch, 422, {"status": "error", "error_message": "No text could be read from this file."})
    with pytest.raises(doc_extractor_client.DocExtractorError, match="No text could be read"):
        await doc_extractor_client.extract(b"%PDF-1.4", "r.pdf", {}, "")


@pytest.mark.asyncio
async def test_client_reports_a_wrong_key(enabled, monkeypatch):
    fake_service(monkeypatch, 401, {"detail": "Unknown client_name or wrong API key"})
    with pytest.raises(doc_extractor_client.DocExtractorError, match="wrong API key"):
        await doc_extractor_client.extract(b"%PDF-1.4", "r.pdf", {}, "")


def test_off_when_no_url(disabled):
    assert not doc_extractor_client.is_enabled()


# --- the resume request --------------------------------------------------------


def test_resume_template_and_rules_come_from_the_existing_prompt():
    assert set(RESUME_TEMPLATE) == {
        "personal_info", "primary_skills", "secondary_skills", "domain_expertise",
        "experience", "projects", "skill_experience", "education_certificates",
    }
    # doc-extractor sends the text once and adds the template and text itself.
    assert "INPUT TEXT FORMAT" not in RESUME_INSTRUCTIONS
    assert "__RESUME_SCHEMA__" not in RESUME_INSTRUCTIONS
    assert "__RESUME_TEXT__" not in RESUME_INSTRUCTIONS
    assert "ROLE HIGHLIGHTS" in RESUME_INSTRUCTIONS
    assert "CURRENT DATE: 2026-12-29" in resume_prompt_builder.build_instructions("2026-12-29")


@pytest.mark.asyncio
async def test_resume_is_read_by_doc_extractor_and_cleaned_up_here(enabled, tmp_path):
    resume = tmp_path / "download.pdf"
    resume.write_bytes(b"%PDF-1.4 resume")
    answer = {
        "personal_info": {"first_name": "Asha", "last_name": "Rao"},
        "primary_skills": ["Python"],
        "secondary_skills": None,  # left out by the LLM
        "domain_expertise": None,
        "experience": {"roles": [{"title": "Developer", "start_date": "2020-01", "end_date": "2022-01",
                                  "highlights": ["Built APIs"]}]},
        "projects": None,
        "skill_experience": None,
        "education_certificates": None,
    }
    parser = ResumeParser(llm_client=AsyncMock())
    with (
        patch("src.parsing.resume_parser.storage_client.download_to_tempfile", return_value=str(resume)),
        patch("src.parsing.resume_parser.doc_extractor_client.extract",
              AsyncMock(return_value=(answer, "Asha Rao Developer Built APIs"))) as extract,
        patch("src.parsing.resume_parser.docling_wrapper.extract_markdown") as docling,
        patch("src.parsing.resume_parser.extract_all_pages_ocr") as ocr,
    ):
        result = await parser.parse_s3_file("resumes/asha.pdf")

    docling.assert_not_called()
    ocr.assert_not_called()
    parser.llm_client.openai_chat_generate.assert_not_called()
    content, file_name, template, instructions = extract.call_args.args
    assert (content, file_name, template) == (b"%PDF-1.4 resume", "resume.pdf", RESUME_TEMPLATE)
    assert "CURRENT DATE:" in instructions
    # Nulls are dropped; the cleanup ran (years from dates, highlight groups).
    assert "secondary_skills" not in result
    role = result["experience"]["roles"][0]
    assert role["years"] == 2.1  # the end month counts to its last day
    assert role["highlight_groups"] == [{"heading": None, "highlights": ["Built APIs"]}]
    assert result["experience"]["total_years"] == 2.1
    assert not resume.exists()  # the downloaded copy is removed


@pytest.mark.asyncio
async def test_unsupported_resume_is_refused_before_sending(enabled, tmp_path):
    resume = tmp_path / "download.txt"
    resume.write_bytes(b"plain text")
    with (
        patch("src.parsing.resume_parser.storage_client.download_to_tempfile", return_value=str(resume)),
        patch("src.parsing.resume_parser.doc_extractor_client.extract") as extract,
    ):
        with pytest.raises(ValueError, match="Only PDF and DOCX resumes are supported"):
            await ResumeParser(llm_client=AsyncMock()).parse_s3_file("resumes/x.txt")
    extract.assert_not_called()


# --- the JD upload ---------------------------------------------------------------


def test_jd_form_template_and_rules_come_from_the_existing_prompt():
    assert "needs_review" in JD_FORM_TEMPLATE and "must_have_skills_text" in JD_FORM_TEMPLATE
    assert JD_FORM_INSTRUCTIONS.count("### Field rules") == 1
    assert "__JD_TEXT__" not in JD_FORM_INSTRUCTIONS


def test_only_pdf_and_docx_jds_go_to_doc_extractor(enabled):
    parser = JDParser(llm_client=AsyncMock())
    assert parser.reads_with_doc_extractor("jd.pdf")
    assert parser.reads_with_doc_extractor("JD.DOCX")
    assert not parser.reads_with_doc_extractor("jd.txt")


def test_no_jd_goes_to_doc_extractor_when_off(disabled):
    assert not JDParser(llm_client=AsyncMock()).reads_with_doc_extractor("jd.pdf")


@pytest.mark.asyncio
async def test_jd_file_fills_the_form_with_schema_defaults(enabled):
    answer = {"title": "Backend Developer", "experience_min": 3, "responsibilities": "Build APIs\nReview code",
              "qualifications": None, "needs_review": [{"label": "Benefits", "content": "Health cover"}]}
    with patch("src.parsing.jd_parser.doc_extractor_client.extract",
               AsyncMock(return_value=(answer, "JD text"))) as extract:
        form = await JDParser(llm_client=AsyncMock()).sectionize_file_for_form(b"%PDF-1.4", "jd.pdf")

    assert extract.call_args.args[2:] == (JD_FORM_TEMPLATE, JD_FORM_INSTRUCTIONS)
    assert form["title"] == "Backend Developer"
    assert form["responsibilities"] == ["Build APIs", "Review code"]
    assert form["qualifications"] == []
    assert form["needs_review"] == [{"label": "Benefits", "content": "Health cover"}]
