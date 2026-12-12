"""Bounded feedback-driven content revision workflow."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from app.core.llm_client import BaseLLMClient, LLMClientError
from app.evaluator.llm_evaluator import LLMContentEvaluator
from app.evaluator.validator import ContentValidator
from app.schemas.brand import BrandIdentity
from app.schemas.campaign import ContentFormat
from app.schemas.content import ContentItem, ContentStatus, GeneratedPost, ReelStoryboard
from app.schemas.evaluation import (
    ContentEvaluation,
    EvaluationRecommendation,
    ValidationResult,
)


@dataclass
class QualityPipelineOutcome:
    """Combined result of validation, evaluation, and optional bounded revision."""

    item: ContentItem
    validation: ValidationResult
    evaluation: ContentEvaluation | None
    escalated_to_human: bool


class RevisionWorkflow:
    """Runs deterministic validation, LLM evaluation, and at most `max_revisions` retries."""

    def __init__(
        self,
        llm_client: BaseLLMClient,
        validator: ContentValidator,
        evaluator: LLMContentEvaluator,
        prompts_dir: Path,
        max_revisions: int = 1,
    ) -> None:
        """Initialize the bounded revision workflow.

        Args:
            llm_client: LLM client used for generating revisions.
            validator: Deterministic ContentValidator.
            evaluator: Subjective LLMContentEvaluator.
            prompts_dir: Directory containing `revision.md`.
            max_revisions: Hard upper bound on automatic revision attempts.
        """
        self._llm = llm_client
        self._validator = validator
        self._evaluator = evaluator
        self._revision_template = (prompts_dir / "revision.md").read_text(encoding="utf-8")
        self._max_revisions = max_revisions

    def run(self, item: ContentItem, brand: BrandIdentity) -> QualityPipelineOutcome:
        """Validate, evaluate, and optionally revise a ContentItem within bounds.

        Args:
            item: Initial ContentItem.
            brand: BrandIdentity rules.

        Returns:
            QualityPipelineOutcome with final item state, validation, and evaluation.
        """
        current = item.model_copy(deep=True)
        validation = self._validator.validate(current, brand)
        evaluation: ContentEvaluation | None = None

        if validation.is_valid:
            evaluation = self._evaluator.evaluate(current, brand)
            if evaluation is None or evaluation.recommendation == EvaluationRecommendation.PASS:
                current.status = ContentStatus.PENDING_APPROVAL
                return QualityPipelineOutcome(
                    item=current,
                    validation=validation,
                    evaluation=evaluation,
                    escalated_to_human=False,
                )

        # Attempt bounded revision only if budget remains
        while current.revision_count < self._max_revisions:
            current = self._revise_once(current, validation, evaluation)
            validation = self._validator.validate(current, brand)
            if not validation.is_valid:
                evaluation = None
                continue

            evaluation = self._evaluator.evaluate(current, brand)
            if evaluation is None or evaluation.recommendation == EvaluationRecommendation.PASS:
                current.status = ContentStatus.PENDING_APPROVAL
                return QualityPipelineOutcome(
                    item=current,
                    validation=validation,
                    evaluation=evaluation,
                    escalated_to_human=False,
                )

        # Revision budget exhausted: escalate to human review, never bypass validation
        current.status = (
            ContentStatus.PENDING_APPROVAL
            if validation.is_valid
            else ContentStatus.VALIDATION_FAILED
        )
        return QualityPipelineOutcome(
            item=current,
            validation=validation,
            evaluation=evaluation,
            escalated_to_human=True,
        )

    def _revise_once(
        self,
        item: ContentItem,
        validation: ValidationResult,
        evaluation: ContentEvaluation | None,
    ) -> ContentItem:
        """Request a single LLM revision using explicit validation/evaluation feedback."""
        content_payload = item.post.model_dump(mode="json")
        if item.reel_storyboard is not None:
            content_payload["reel_storyboard"] = item.reel_storyboard.model_dump(mode="json")

        eval_feedback = (
            "; ".join(evaluation.detected_problems + evaluation.suggested_improvements)
            if evaluation is not None
            else "None"
        )
        prompt = self._revision_template.format(
            validation_errors="; ".join(validation.errors) if validation.errors else "None",
            evaluator_feedback=eval_feedback,
            content_json=content_payload,
        )

        response = self._llm.generate_json(prompt=prompt, task_type="revision")
        if not isinstance(response.parsed_json, dict):
            raise LLMClientError("Revision response must be a JSON object.")

        revised_post = GeneratedPost.model_validate(response.parsed_json)
        revised_storyboard: ReelStoryboard | None = item.reel_storyboard
        if item.content_format == ContentFormat.REEL and "reel_storyboard" in response.parsed_json:
            revised_storyboard = ReelStoryboard.model_validate(response.parsed_json["reel_storyboard"])

        updated = item.model_copy(deep=True)
        updated.post = revised_post
        updated.reel_storyboard = revised_storyboard
        updated.revision_count += 1
        updated.generation_latency_ms += response.latency_ms
        updated.token_usage += response.token_usage
        return updated
