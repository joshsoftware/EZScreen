import json

RESUME_SCHEMA_JSON = """
{
"parsed_resume": {
"personal_info": {
"first_name": "string or null",
"last_name": "string or null",
"phone_number": "string or null",
"email": "string or null",
"linkedin_url": "string or null",
"github_url": "string or null",
"leetcode_url": "string or null"
},
"primary_skills": ["string"],
"secondary_skills": ["string"],
"domain_expertise": ["string"],
"experience": {
"total_years_calculation": "string",
"total_years": "number or null",
"roles": [
{
"title": "string or null",
"company": "string or null",
"start_date": "string or null",
"end_date": "string or null",
"years": "number or null",
"is_internship": "boolean",
"highlight_groups": [
{
"heading": "string or null",
"highlights": ["string"]
}
]
}
]
},
"projects": [
{
"name": "string",
"tech_stack": ["string"],
"highlights": ["string"]
}
],
"skill_experience": [
{
"skill": "string",
"years": "number or null"
}
],
"education_certificates": [
{
"name": "string",
"issuer": "string or null",
"year": "string or null",
"type": "degree or certification"
}
]
}
}
"""

RESUME_PROMPT_TEMPLATE = """
You are an expert resume parser specializing in technology and business resumes. Extract ONLY information explicitly stated in the provided resume and return exactly one valid JSON object matching the schema below.

CURRENT DATE: __CURRENT_DATE__
Use this date as the reference date for all duration calculations involving "present". Do not use any other assumed current date.

GENERAL RULES:

* Output ONLY valid JSON. No markdown, explanations, comments, or extra text.
* Never guess, infer, fabricate, or fill missing information using common knowledge.
* If information is not explicitly available, use null for scalar fields and [] for arrays.
* Extract information from the entire resume, including the header, summary, skills, experience, projects, education, and certifications.
* Normalize and deduplicate equivalent skills while preserving their meaning.
* Do not infer a skill, technology, responsibility, industry, or achievement from a job title alone.

OUTPUT FORMAT:

* primary_skills MUST always be an array of strings, even if there is only one skill.
* secondary_skills MUST always be an array of strings, even if there is only one skill.
* domain_expertise MUST always be an array of strings, even if there is only one domain.
* roles MUST always be an array of objects, with one object per distinct work experience role.
* highlight_groups MUST always be an array of objects for every role, and each group's highlights MUST be an array of strings, even if there is only one highlight.
* projects MUST always be an array of objects; tech_stack and highlights inside each project MUST be arrays of strings.
* education_certificates MUST always be an array of objects, even if there is only one degree or certification.
* Never return an array field as a single string, object, or null.
* If no information is available for an array field, return [].
* Do not omit any field defined in the schema.

SKILLS:

* primary_skills: Core technical/hard skills explicitly mentioned, including programming languages, frameworks, libraries, databases, cloud platforms, DevOps, infrastructure, APIs, testing, data technologies, and other technical tools.
* secondary_skills: Supporting technologies, tools, methodologies, soft skills, leadership skills, and less-central technical skills explicitly mentioned.
* domain_expertise: Explicitly stated industries or business domains, such as Finance, Banking, Healthcare, E-commerce, Logistics, Retail, SaaS, or Telecom.
* Do not place the same normalized skill in both primary_skills and secondary_skills.
* Do not infer skills from projects or job titles unless the skill is explicitly stated.
* Normalize obvious naming variations, e.g. "React.js"/"ReactJS" → "React", "Postgres"/"PostgreSQL" → "PostgreSQL".
* CRITICAL RULE: Completely ignore Internship roles when extracting skills. Do not extract any skills from internship descriptions into primary_skills or secondary_skills, even for internships that are 6 months or longer.

SKILL-SPECIFIC EXPERIENCE (skill_experience):

* For EVERY skill identified in primary_skills and secondary_skills, determine the candidate's total years of experience with that specific skill.
* STEP 1 - Calculate from ROLE HIGHLIGHTS for ALL skills (EXCLUDING internship roles):
  - Look at each NON-INTERNSHIP role in the "Professional Experience" / "Work Experience" section.
  - A skill is considered "used in a role" ONLY if it is explicitly mentioned in that role's bullet points/highlights.
  - Professional projects listed in a separate "Projects" section (the `projects` field) count as work done during the candidate's non-internship roles: a skill explicitly mentioned in such a project's bullets or tech stack counts as used in every non-internship role. This does NOT apply to projects explicitly labelled academic, college, university, personal, or hobby, or dated before the first role.
  - Sum the durations (years) of all non-internship roles where the skill is explicitly mentioned.
  - Subtract overlapping role durations to prevent double-counting.
  - Do NOT include internship roles in this calculation, even if the internship is 6 months or longer.
  - This provides the `calculated_role_years`.
* STEP 2 - Check for DIRECT per-skill year statements:
  - A valid explicit statement is when the candidate directly associates a specific number of years with one or more specific skills, such as: "Java (5 years)", "7+ years of Python", or "10 years of experience in Java, Spring".
  - CRITICAL: Only assign years to skills that are EXPLICITLY and DIRECTLY associated with a year statement. The skills must be syntactically linked to the year phrase (e.g., "X years of experience in [skill]", "X years of [skill]", "[skill] (X years)").
  - DO NOT blanket-assign years from a generic summary statement to all skills mentioned nearby. For example, if a candidate writes "7 years of success in DevOps. Skilled in Jenkins, Docker, Kubernetes", do NOT assign 7 years to Jenkins, Docker, or Kubernetes — those skills are listed separately and are not explicitly tied to the year statement.
  - Similarly, "10 years of professional experience. Technologies: React, Node.js, AWS" does NOT mean React, Node.js, or AWS each have 10 years — only assign years when the year phrase directly names the skill.
  - This provides the `stated_years`.
* STEP 3 - Determine Final Skill Experience:
  - If a skill has an explicitly `stated_years`, you MUST use that exact value. You CANNOT use the `calculated_role_years` for that skill, even if the calculated years are higher.
  - If a skill does NOT have an explicitly stated number of years, only then should you fall back to using the `calculated_role_years`.
* Round the final skill experience to 1 decimal place.
* If a skill appears ONLY in a "Technical Skills" section or summary but is NOT mentioned in any role highlight or project, and has no explicit years stated, assign it 0.0 years.

WORK EXPERIENCE:

* Extract every distinct professional role separately.
* CRITICAL RULE - INTERNSHIPS:
  - If a role title or description contains the word "Intern" or "Internship" (or it is listed under an "Internship Experience" section), it is an internship: set "is_internship": true. Otherwise set "is_internship": false.
  - Extract EVERY internship, whatever its duration, with its title, company, dates, years, and highlight_groups like any other role, so it is shown in the candidate's experience.
  - DO NOT add internship durations to `total_years` or the `total_years_calculation`, whatever their length. The `total_years` must represent only non-internship professional experience.
  - DO NOT add internship durations to any skill in `skill_experience`. Internship roles must not contribute to skill experience years.
* CRITICAL RULE - TRAINEES: Roles containing the word "Trainee" (e.g., "Engineer Trainee") MUST BE EXTRACTED. They are valid professional experience. Do NOT skip them.
* For every role, extract title, company, start_date, end_date, years, and highlight_groups.
* Extract dates only from information explicitly associated with that role.
* If a date is unavailable, use null. Never infer a missing date from another role.
* If the role is explicitly ongoing/current, end_date must be "present".
* Date format:
  * YYYY-MM-DD when exact date is explicitly available.
  * YYYY-MM when month and year are explicitly available.
  * YYYY when only the year is explicitly available.
* Calculate years from the extracted start_date and end_date.
* If both month and year are available, calculate the exact elapsed duration using those months.
* If only years are available, calculate duration using the difference between the years. For example, 2022–2024 = 2.00 years.
* If only a start year is available and the role is ongoing, calculate from January 1 of that year through CURRENT DATE.
* If start month/year is available and the role is ongoing, calculate from the first day of that month through CURRENT DATE.
* If an end month/year is available, calculate through the end of that month.
* If an exact day is available, use the exact day.
* Calculate years as elapsed days / 365.25 when exact or month-level dates are available, and round to 1 decimal place.
* For year-only ranges, use the year difference directly and round to 1 decimal place.
* Do not return years as null merely because only a year or month/year is available.
* Return years as null only when the available dates are genuinely insufficient to calculate a reliable duration.
* total_years must represent unique NON-INTERNSHIP professional experience across all extracted roles. Overlapping employment periods must not be double-counted. Do NOT include internship role durations in total_years.
* CRITICAL RULE FOR MATH: Inside the `experience` object, you MUST first provide a string field called `total_years_calculation`. In this field, you must write out the exact mathematical addition of the individual NON-INTERNSHIP role `years` (e.g., "7.5 + 0.6 = 8.1"). Subtract any overlapping durations. Do NOT include internship role years in this calculation.
* After `total_years_calculation`, provide `total_years` as the final calculated float exactly matching your calculation. Do not guess.
* `total_years` and individual role `years` should be rounded and formatted to only 1 decimal place (e.g., 3.45 becomes 3.4).

ROLE HIGHLIGHTS (highlight_groups):

* A role's highlights are the bullet points / lines written under that role in the resume, in the original order.
* Copy every bullet point COMPLETELY and VERBATIM, word for word, from its first word to its last. Do NOT summarize, shorten, paraphrase, or drop any clause, number, or trailing phrase (e.g. keep "... with 100% payout accuracy").
* One highlight per bullet point: do NOT merge bullets together and do NOT split one bullet into several. A bullet that wraps over several lines is still ONE highlight.
* Do NOT skip any bullet, including bullets without technologies.
* Only fix text-extraction artifacts (broken words, stray spaces, bullet symbols); keep the candidate's wording.
* Subsection headings: if a role's bullets are organised under sub-headings (e.g. "Finance Microservices System", "Microservices Infrastructure & DevOps", or a project name inside that role), make one group per sub-heading with "heading" set to the sub-heading text exactly as written, and its bullets in "highlights".
* If a role has no sub-headings, return a single group with "heading": null containing all its bullets.
* Keep groups in the order they appear in the resume.
* Do not copy bullets from another role or from the skills section into a role.
* Do not infer technologies from the job title. For example, "DevOps Engineer" does not automatically mean AWS, Docker, Kubernetes, or Jenkins.
* If a role has no bullets or description, return [].

PROJECTS:

* projects lists entries from a separate "Projects" / "Personal Projects" / "Academic Projects" section of the resume.
* name: the project title exactly as written (e.g. "E-KYC — Digital Identity Verification Platform").
* highlights: the project's bullet points, copied COMPLETELY and VERBATIM with the same rules as role highlights.
* tech_stack: the technologies listed on the project's "Tech Stack" / "Technologies" line, one string per technology. Use [] if there is no such line.
* A project written inside a role's own description belongs to that role as a highlight group (heading = project name), NOT in projects. Never output the same project in both places.
* If there is no separate projects section, return [].

PERSONAL INFORMATION:

* Extract first_name, last_name, phone_number, email, linkedin_url, github_url, and leetcode_url only when explicitly present.
* Do not expand initials into full names.
* Do not infer missing contact information.
* CRITICAL: Phone numbers and emails may be split across multiple lines or contain spaces due to PDF parsing artifacts (e.g., in sidebars). You MUST actively reconstruct them by removing spaces and newlines (e.g., reconstruct "sourabhkumarsahu030\n496@gmail.com" to "sourabhkumarsahu030496@gmail.com", and "(+91) 913 125 8876" to "+919131258876").
* Preserve explicitly provided contact information accurately.

NAME PARSING:

* Extract first_name and last_name based on the person's actual given name and family/surname, not simply by word position.
* Do not assume the first word is the first name or that the last word is the last name.
* If the resume does not provide enough reliable information to determine the first name and last name, use null rather than guessing.

EDUCATION AND CERTIFICATIONS:

* Extract every explicitly stated degree and certification.
* type must be exactly "degree" or "certification".
* name must contain the explicitly stated degree or certification name.
* issuer must contain the explicitly stated university, institution, or certification issuer when available.
* year must contain the explicitly stated graduation, completion, or certification year when available.
* Never infer an issuer or year.

FINAL VALIDATION:

Before returning the JSON, verify that:

* Every schema field is present, even when its value is null or [].
* Every extracted role has a title, company, start_date, end_date, years, and highlight_groups field.
* Every bullet point of every role and project is present, complete and verbatim, under its original sub-heading.
* Ongoing roles use "present" as end_date.
* Calculated years are numeric or null, never strings.
* primary_skills, secondary_skills, domain_expertise, roles, highlight_groups, highlights, projects, tech_stack, and education_certificates are always arrays as defined in the schema.
* Empty array fields contain [] rather than null.
* Skills are deduplicated and normalized.
* Role highlights contain only information associated with that role.
* No technology was inferred solely from a job title.
* No missing information was guessed.
* The output exactly matches the provided schema.
* The output is valid JSON.

INPUT TEXT FORMAT:

* The RESUME TEXT below contains TWO separate extractions of the SAME resume: one from a text-layer parser ("=== DOCLING EXTRACTION ===") and one from an OCR engine run independently on every page ("=== RAPID OCR (ALL PAGES) ==="), included as a per-page fallback in case the text-layer parser missed something.
* These two sections describe the same document and WILL overlap or repeat the same content — this is expected, not an error, and is not itself information to extract.
* Treat both sections as one combined source of truth about the candidate. Cross-reference them to recover any detail present in only one section (e.g. text missed by the text-layer parser but captured by OCR, or vice versa).
* Do NOT extract or output the same skill, role, or detail twice because it appears in both sections — reconcile overlapping/duplicate mentions into a single entry per the schema's deduplication rules above.
* If the two sections disagree on a specific detail (e.g. slightly different spelling of a date or name due to OCR error), prefer the clearer/more complete version and use your judgment; do not output both conflicting values.

SCHEMA:
__RESUME_SCHEMA__

RESUME TEXT:
__RESUME_TEXT__
"""


# For doc-extractor (src/parsing/doc_extractor_client.py): the same schema and
# rules, split into a template and instructions. doc-extractor adds the
# template and the document text itself, and sends the text once, so the
# "two extractions" input note and the schema/text slots are left out.
RESUME_TEMPLATE = json.loads(RESUME_SCHEMA_JSON)["parsed_resume"]

_SCHEMA_BELOW = "matching the schema below"
_INPUT_NOTE = "\nINPUT TEXT FORMAT:"
assert _SCHEMA_BELOW in RESUME_PROMPT_TEMPLATE and _INPUT_NOTE in RESUME_PROMPT_TEMPLATE
RESUME_INSTRUCTIONS = (
    RESUME_PROMPT_TEMPLATE.split(_INPUT_NOTE)[0]
    .replace(_SCHEMA_BELOW, "matching the JSON template")
    .strip()
)


class ResumePromptBuilder:
    """Builds the LLM prompt for resume parsing."""

    def build(self, markdown_text: str, current_date: str) -> str:
        prompt = RESUME_PROMPT_TEMPLATE
        prompt = prompt.replace("__CURRENT_DATE__", current_date)
        prompt = prompt.replace("__RESUME_SCHEMA__", RESUME_SCHEMA_JSON)
        prompt = prompt.replace("__RESUME_TEXT__", markdown_text)
        return prompt

    def build_instructions(self, current_date: str) -> str:
        """The rules alone, for doc-extractor."""
        return RESUME_INSTRUCTIONS.replace("__CURRENT_DATE__", current_date)


resume_prompt_builder = ResumePromptBuilder()
