"""Pydantic data contracts for deterministic validation and LLM evaluation."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum

from pydantic import BaseModel, Field


class EvaluationRecommendation(str, Enum):
    """Outcome recommended by the LLM evaluator."""

    PASS = "pass"
    REVISE = "revise"


class ValidationResult(BaseModel):
    """Deterministic validation result returned before LLM evaluation."""

    content_id: str
    is_valid: bool
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    checked_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class EvaluationScores(BaseModel):
    """Rubric scores on a 1-5 scale."""

    brand_consistency: float = Field(..., ge=1.0, le=5.0)
    arabic_fluency: float = Field(..., ge=1.0, le=5.0)
    english_quality: float = Field(..., ge=1.0, le=5.0)
    audience_relevance: float = Field(..., ge=1.0, le=5.0)
    creativity: float = Field(..., ge=1.0, le=5.0)
    cta_relevance: float = Field(..., ge=1.0, le=5.0)
    arabic_naturalness: float | None = Field(
        default=None,
        ge=1.0,
        le=5.0,
        description="Reads as native Arabic copy (not translationese) in the segment's register.",
    )

    @property
    def arabic_quality(self) -> float:
        """Arabic quality = mean of fluency and naturalness (fluency only for legacy rows)."""
        if self.arabic_naturalness is None:
            return round(self.arabic_fluency, 2)
        return round((self.arabic_fluency + self.arabic_naturalness) / 2.0, 2)

    @property
    def average_score(self) -> float:
        """Compute the arithmetic mean across all scored rubric dimensions."""
        values = [
            self.brand_consistency,
            self.arabic_fluency,
            self.english_quality,
            self.audience_relevance,
            self.creativity,
            self.cta_relevance,
        ]
        if self.arabic_naturalness is not None:
            values.append(self.arabic_naturalness)
        return round(sum(values) / len(values), 2)


class ContentEvaluation(BaseModel):
    """Structured LLM evaluation output for a content item."""

    content_id: str
    scores: EvaluationScores
    score_explanations: dict[str, str] = Field(default_factory=dict)
    detected_problems: list[str] = Field(default_factory=list)
    suggested_improvements: list[str] = Field(default_factory=list)
    recommendation: EvaluationRecommendation
    pass_threshold: float = Field(default=3.5, ge=1.0, le=5.0)
    judge_model: str = Field(default="")
    judge_tokens: int = Field(default=0, ge=0)
    evaluated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
