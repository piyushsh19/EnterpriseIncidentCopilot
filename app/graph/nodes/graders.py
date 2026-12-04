"""Phase 3: structured yes/no graders (relevance, hallucination, usefulness)."""
from pydantic import BaseModel, Field

from app.graph import prompts
import re

from app.services.llm import get_grader_llm, llm_service_name, structured_grader
from app.services.retry import call_upstream


class BinaryScore(BaseModel):
    binary_score: str = Field(description="'yes' or 'no'")


def _grade(prompt: str) -> bool:
    llm = structured_grader(BinaryScore)
    result = call_upstream(llm_service_name(), lambda: llm.invoke(prompt))
    if result is not None:
        return result.binary_score.strip().lower() == "yes"
    # Some OpenAI-compatible servers skip the forced tool call: ask for a plain yes/no instead.
    reply = call_upstream(llm_service_name(), lambda: get_grader_llm().invoke(
        prompt + "\n\nAnswer with exactly one word: yes or no.")).content
    match = re.search(r"\b(yes|no)\b", reply.lower())
    return bool(match) and match.group(1) == "yes"


def grade_relevance(question: str, document: str) -> bool:
    return _grade(prompts.GRADE_DOCUMENT_PROMPT.format(question=question, document=document))


def grade_hallucination(documents: str, generation: str) -> bool:
    """True = grounded in the documents."""
    return _grade(prompts.HALLUCINATION_PROMPT.format(documents=documents, generation=generation))


def grade_usefulness(question: str, generation: str) -> bool:
    """True = answer addresses the question."""
    return _grade(prompts.ANSWER_USEFULNESS_PROMPT.format(question=question, generation=generation))
