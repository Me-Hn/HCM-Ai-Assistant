"""Small, deterministic request complexity estimate."""

from dataclasses import dataclass
from typing import Literal
import re

Complexity = Literal["simple", "medium", "complex"]


@dataclass(frozen=True)
class Classification:
    complexity: Complexity
    reason: str


def classify_complexity(question: str) -> Classification:
    text = question.lower()
    if re.search(r"\b(step[- ]by[- ]step|multi[- ]step|trade[- ]offs?|root cause|in depth|comprehensive analysis|analy[sz]e.*(?:impact|scenario|implication))\b", text):
        return Classification("complex", "multi_step_or_deep_analysis")
    if re.search(r"\b(compare|comparison|contrast|summari[sz]e|synthesi[sz]e|pros and cons|difference between)\b", text):
        return Classification("medium", "comparison_or_synthesis")
    if text.count("?") > 1 or re.search(r"\b(and also|as well as|in addition)\b", text):
        return Classification("medium", "multiple_questions")
    return Classification("simple", "direct_request")
