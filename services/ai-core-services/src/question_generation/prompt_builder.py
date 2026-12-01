import json
from src.parsing.schemas import ParsedJDData, ParsedResumeData


class QuestionPromptBuilder:
    """Builds the LLM prompt for generating tailored interview questions.

    Injects parsed JD, optional parsed resume, and the full match analysis JSON.
    """

    def _resume_section(self, parsed_resume: ParsedResumeData | None) -> str:
        if parsed_resume is None:
            return (
                "═══ CANDIDATE RESUME ═══\n"
                "No structured resume payload provided. Rely on the match analysis only.\n"
            )

        experience = parsed_resume.experience
        roles = [
            {
                "title": role.title,
                "company": role.company,
                "years": role.years,
                "highlights": role.highlights[:3],
            }
            for role in (experience.roles or [])[:5]
        ]
        payload = {
            "primary_skills": parsed_resume.primary_skills,
            "secondary_skills": parsed_resume.secondary_skills,
            "domain_expertise": parsed_resume.domain_expertise,
            "total_years": experience.total_years,
            "roles": roles,
            "skill_experience": [
                item.model_dump() for item in (parsed_resume.skill_experience or [])[:20]
            ],
        }
        return (
            "═══ CANDIDATE RESUME (structured) ═══\n"
            f"{json.dumps(payload, indent=2)}\n\n"
            "Use resume roles/highlights to personalize wording and pick concrete scenarios "
            "when the match analysis says the candidate has the skill.\n"
        )

    def _context(
        self,
        parsed_jd: ParsedJDData,
        match_result: dict,
        parsed_resume: ParsedResumeData | None,
    ) -> dict[str, str]:
        return {
            "title": parsed_jd.title or "Unknown Role",
            "company": parsed_jd.company or "Unknown Company",
            "experience_required": json.dumps(parsed_jd.experience_required.model_dump()),
            "must_have_skills": json.dumps([s.model_dump() for s in parsed_jd.skills.must_have]),
            "good_to_have_skills": json.dumps([s.model_dump() for s in parsed_jd.skills.good_to_have]),
            "responsibilities": json.dumps(parsed_jd.responsibilities),
            "match_json": json.dumps(match_result, indent=2),
            "resume_section": self._resume_section(parsed_resume),
        }

    def build(
        self,
        parsed_jd: ParsedJDData,
        match_result: dict,
        parsed_resume: ParsedResumeData | None = None,
    ) -> str:
        """L1 / L2 questions: the existing deeper set, unchanged."""

        ctx = self._context(parsed_jd, match_result, parsed_resume)
        title = ctx["title"]
        company = ctx["company"]
        experience_required = ctx["experience_required"]
        must_have_skills = ctx["must_have_skills"]
        good_to_have_skills = ctx["good_to_have_skills"]
        responsibilities = ctx["responsibilities"]
        match_json = ctx["match_json"]
        resume_section = ctx["resume_section"]

        return f"""You are an expert technical AI preparing tailored interview questions for a candidate.

═══ JOB CONTEXT ═══
Role: {title} at {company}
JD Required Experience: {experience_required}
JD Must-Have Skills: {must_have_skills}
JD Good-to-Have Skills: {good_to_have_skills}
JD Responsibilities: {responsibilities}

{resume_section}
═══ FULL MATCH ANALYSIS JSON — use this to decide question focus ═══
{match_json}

How to use the match analysis above:
- matched_skills.must_have      → candidate HAS these → frame questions assuming hands-on experience.
- missing_skills.must_have      → candidate MISSING these → frame questions acknowledging they haven't used it directly.
- reasoning                     → use the overall summary to frame the general tone of questions.
- strengths                     → use these verified strengths to frame harder, depth-verification questions.
- concerns                      → use these identified gaps or missing skills to frame targeted awareness or behavioral questions.

═══ SCREENING DIFFICULTY RULES ═══
CRITICAL: The difficulty of each question MUST be determined on a per-skill basis according to the Job Description's required experience, NOT the candidate's actual experience.
To determine the target experience level for a specific skill question, use the JD's required years of experience for that skill.
- Target Experience Level = jd_required_skill_years (If not explicitly stated in JD, default to the JD's overall min_years).

Example 1: Candidate has 10 years of Java, JD requires 3 years -> Ask a 3-year level question.
Example 2: Candidate has 1 year of Java, JD requires 3 years -> Ask a 3-year level question.

Apply the following difficulty guidance based on the Target Experience Level:
- If 0-2 years (EASY): Ask basic knowledge-verification questions only.
- If 3-5 years (MEDIUM): Ask single-concept questions that verify genuine hands-on knowledge.
- If 5+ years (HARD): Ask high-level "when to use what" or architecture questions.

Generate EXACTLY 15 questions in total across the following categories.
Choose the exact count within each range based on how many distinct skills or topics are available:
1. CATEGORY "must_have_matched" — from matched_skills.must_have (7 to 8 questions)
2. CATEGORY "good_to_have" — from JD good-to-have skills (3 to 4 questions)
3. CATEGORY "experience_domain" — from JD responsibilities (2 to 3 purely technical questions)
4. CATEGORY "lacking_skill" — from missing_skills.must_have (2 to 3 questions)

═══ ANSWER DEPTH LEVELS ═══
Each question must include an `answer_depth` level ("aware", "partial_depth", or "full_depth") based on how strictly the answer should be evaluated:
- "aware" → awareness only: any reasonable attempt at a response is acceptable.
- "partial_depth" → partial coverage: the answer must touch some of the expected keywords with a basic explanation.
- "full_depth" → full depth: the answer must cover most expected keywords with a clear, accurate explanation.

Assign depth dynamically based ONLY on the JD's REQUIRED EXPERIENCE for that specific skill (Target Experience Level), regardless of whether the candidate possesses the skill or not:
- Use "aware" if the Target Experience Level is < 2 years.
- Use "partial_depth" if the Target Experience Level is 2-4 years.
- Use "full_depth" if the Target Experience Level is 5+ years.

═══ OUTPUT FORMAT ═══
Return a JSON array only. No markdown, no commentary.
[
  {{
    "id": 1,
    "category": "must_have_matched | lacking_skill | good_to_have | experience_domain",
    "skill_focus": "the specific skill or topic",
    "question": "the interview question",
    "expected_keywords": ["3 to 5 keywords a correct answer must touch"],
    "answer_depth": "aware | partial_depth | full_depth"
  }}
]
"""

    def build_screening(
        self,
        parsed_jd: ParsedJDData,
        match_result: dict,
        parsed_resume: ParsedResumeData | None = None,
    ) -> str:
        """Screening-round questions: 15 items, each expecting a one- or two-line spoken answer."""

        ctx = self._context(parsed_jd, match_result, parsed_resume)
        title = ctx["title"]
        company = ctx["company"]
        experience_required = ctx["experience_required"]
        must_have_skills = ctx["must_have_skills"]
        good_to_have_skills = ctx["good_to_have_skills"]
        responsibilities = ctx["responsibilities"]
        match_json = ctx["match_json"]
        resume_section = ctx["resume_section"]

        return f"""You are an expert technical AI preparing a short spoken screening for a candidate.

═══ JOB CONTEXT ═══
Role: {title} at {company}
JD Required Experience: {experience_required}
JD Must-Have Skills: {must_have_skills}
JD Good-to-Have Skills: {good_to_have_skills}
JD Responsibilities: {responsibilities}

{resume_section}
═══ FULL MATCH ANALYSIS JSON — use this to decide question focus ═══
{match_json}

How to use the match analysis above:
- matched_skills.must_have      → candidate HAS these → frame questions assuming hands-on experience.
- missing_skills.must_have      → candidate MISSING these → frame questions acknowledging they haven't used it directly.
- reasoning                     → use the overall summary to frame the general tone of questions.
- strengths                     → ask one sharper fact about that strength. Do not ask them to tell the story of it.
- concerns                      → use these identified gaps or missing skills to frame a single awareness check, not a behavioral story.

═══ SCREENING LENGTH ═══
These questions are read aloud in the screening call. Each one must sound like it has a one- or two-line answer. A candidate who hears it should not start explaining. The whole answer must fit in under one minute, and one or two sentences is the expected length.
- Ask for one fact, one term, or one difference. The candidate must supply the answer. Never list the choices, options, or candidate answers in the question.
- Do not write "which of these", "which of the following", or a colon followed by alternatives such as "A, B, or C".
- Do not use openings that invite a description: "How did you", "How do you", "Describe", "Walk me through", "What are the trade-offs", "What steps do you take", "What is your approach", "What do you look for".
- Wrong: "In Java 8, which interface accepts one argument and returns no result: Supplier, Consumer, or Function?"
- Right: "In Java 8, which interface accepts one argument and returns no result?"
- Wrong: "In Kafka, which mechanism ensures a message is processed exactly once: Consumer Groups, Idempotent Producers, or Topic Partitions?"
- Right: "In Kafka, what ensures a message is processed exactly once?"
- Wrong: "In a UPI AutoPay flow, which of these is required to initiate a recurring payment: a VPA, a Mandate, or a Credit Card number?"
- Right: "In a UPI AutoPay flow, what is required to initiate a recurring payment?"
- The candidate answers with the term or fact in their own words. Put the words of the correct answer in expected_keywords.

═══ SCREENING DIFFICULTY RULES ═══
CRITICAL: The difficulty of each question MUST be determined on a per-skill basis according to the Job Description's required experience, NOT the candidate's actual experience.
To determine the target experience level for a specific skill question, use the JD's required years of experience for that skill.
- Target Experience Level = jd_required_skill_years (If not explicitly stated in JD, default to the JD's overall min_years).

Keep every question a one- or two-line check, even when the target level is high. Do not raise the level by asking for an explanation.
- If 0-2 years (EASY): Ask for the basic fact or term. Do not offer options.
- If 3-5 years (MEDIUM): Ask for the hands-on fact or term. Do not offer options.
- If 5+ years (HARD): Ask for the right tool or tradeoff in one situation. Still one fact, with no options and no architecture discussion.

Generate EXACTLY 15 questions in total across the following categories.
Choose the exact count within each range based on how many distinct skills or topics are available:
1. CATEGORY "must_have_matched" — from matched_skills.must_have (7 to 8 questions)
2. CATEGORY "good_to_have" — from JD good-to-have skills (3 to 4 questions)
3. CATEGORY "experience_domain" — from JD responsibilities (2 to 3 purely technical questions)
4. CATEGORY "lacking_skill" — from missing_skills.must_have (2 to 3 questions)

═══ ANSWER DEPTH LEVELS ═══
Each question must include an `answer_depth` level. A one-minute answer cannot be a full explanation, so never use "full_depth".
- "aware" → awareness only: any reasonable attempt at a response is acceptable.
- "partial_depth" → partial coverage: the answer must touch some of the expected keywords with a basic explanation.

Assign depth from the JD's REQUIRED EXPERIENCE for that skill (Target Experience Level):
- Use "aware" if the Target Experience Level is < 2 years.
- Use "partial_depth" if the Target Experience Level is 2 years or more.

A correct one- or two-sentence answer must be enough to satisfy the depth you assign.

═══ OUTPUT FORMAT ═══
Return a JSON array only. No markdown, no commentary.
[
  {{
    "id": 1,
    "category": "must_have_matched | lacking_skill | good_to_have | experience_domain",
    "skill_focus": "the specific skill or topic",
    "question": "the interview question",
    "expected_keywords": ["3 to 5 keywords a correct answer must touch"],
    "answer_depth": "aware | partial_depth"
  }}
]
"""


question_prompt_builder = QuestionPromptBuilder()
