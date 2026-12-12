"""Bounded feedback-driven content revision workflow."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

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
    judge_tokens: int = 0
    judge_calls: int = 0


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
        self._brand: BrandIdentity | None = None

    def run(
        self,
        item: ContentItem,
        brand: BrandIdentity,
        on_stage: Callable[[str], None] | None = None,
    ) -> QualityPipelineOutcome:
        """Validate, evaluate, and optionally revise a ContentItem within bounds.

        Args:
            item: Initial ContentItem.
            brand: BrandIdentity rules.
            on_stage: Optional callback receiving 'evaluating' / 'revising' for progress UIs.
        """
        self._brand = brand
        notify = on_stage or (lambda _stage: None)
        current = item.model_copy(deep=True)
        judge_tokens = 0
        judge_calls = 0

        def _evaluate(target: ContentItem) -> ContentEvaluation | None:
            nonlocal judge_tokens, judge_calls
            notify("evaluating")
            result = self._evaluator.evaluate(target, brand)
            judge_calls += 1
            if result is not None:
                judge_tokens += result.judge_tokens
            return result

        def _done(final: ContentItem, val: ValidationResult, ev: ContentEvaluation | None, escalated: bool) -> QualityPipelineOutcome:
            return QualityPipelineOutcome(
                item=final,
                validation=val,
                evaluation=ev,
                escalated_to_human=escalated,
                judge_tokens=judge_tokens,
                judge_calls=judge_calls,
            )

        validation = self._validator.validate(current, brand)
        evaluation: ContentEvaluation | None = None

        if validation.is_valid:
            evaluation = _evaluate(current)
            if evaluation is None or evaluation.recommendation == EvaluationRecommendation.PASS:
                current.status = ContentStatus.PENDING_APPROVAL
                return _done(current, validation, evaluation, False)

        # Bounded self-refinement: at most `max_revisions` LLM rewrites guided by explicit feedback
        while current.revision_count < self._max_revisions:
            notify("revising")
            current = self._revise_once(current, validation, evaluation)
            validation = self._validator.validate(current, brand)
            if not validation.is_valid:
                evaluation = None
                continue
            evaluation = _evaluate(current)
            if evaluation is None or evaluation.recommendation == EvaluationRecommendation.PASS:
                current.status = ContentStatus.PENDING_APPROVAL
                return _done(current, validation, evaluation, False)

        # Revision budget exhausted: escalate to the human reviewer, never bypass validation
        current.status = ContentStatus.PENDING_APPROVAL if validation.is_valid else ContentStatus.VALIDATION_FAILED
        return _done(current, validation, evaluation, True)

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
        brand = self._brand
        if brand is None:
            raise LLMClientError("RevisionWorkflow.run must be called before revising.")
        hashtag_pool = (
            brand.hashtag_strategy.branded_tags
            + brand.hashtag_strategy.destination_tags
            + brand.hashtag_strategy.niche_tags
            + brand.hashtag_strategy.arabic_tags
        )
        prompt = self._revision_template.format(
            brand_name=brand.brand_name,
            location=brand.location,
            tone_of_voice="; ".join(brand.tone_of_voice),
            arabic_register=brand.language_guidelines.arabic_register,
            english_register=brand.language_guidelines.english_register,
            words_to_avoid=", ".join(brand.words_and_claims_to_avoid),
            factual_constraints="; ".join(brand.factual_constraints),
            hashtag_pool=", ".join(hashtag_pool),
            max_hashtags=brand.hashtag_strategy.max_hashtags_per_post,
            validation_errors="; ".join(validation.errors) if validation.errors else "None",
            evaluator_feedback=eval_feedback,
            content_json=json.dumps(content_payload, ensure_ascii=False, indent=2),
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
        updated.input_tokens += response.input_tokens
        updated.output_tokens += response.output_tokens
        return updated
