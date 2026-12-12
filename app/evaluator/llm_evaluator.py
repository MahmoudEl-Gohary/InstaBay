"""LLM-based subjective content quality evaluator."""

from __future__ import annotations

from pathlib import Path

from app.core.llm_client import BaseLLMClient, LLMClientError
from app.schemas.brand import BrandIdentity
from app.schemas.content import ContentItem
from app.schemas.evaluation import (
    ContentEvaluation,
    EvaluationRecommendation,
    EvaluationScores,
)


class LLMContentEvaluator:
    """Evaluates generated content against a 6-dimension 1-5 rubric."""

    def __init__(
        self,
        llm_client: BaseLLMClient,
        prompts_dir: Path,
        pass_threshold: float = 3.5,
    ) -> None:
        """Initialize the evaluator.

        Args:
            llm_client: Configured LLM client.
            prompts_dir: Directory containing `evaluator.md`.
            pass_threshold: Minimum average score required to pass.
        """
        self._llm = llm_client
        self._template = (prompts_dir / "evaluator.md").read_text(encoding="utf-8")
        self._pass_threshold = pass_threshold

    def evaluate(self, item: ContentItem, brand: BrandIdentity) -> ContentEvaluation | None:
        """Score a ContentItem and return structured feedback, or None in offline demo mode.

        Args:
            item: ContentItem to evaluate.
            brand: BrandIdentity criteria.

        Returns:
            Validated ContentEvaluation, or None when running in offline demo mode.

        Raises:
            LLMClientError: If the LLM output is malformed or missing required fields.
        """
        content_payload = item.post.model_dump(mode="json")
        if item.reel_storyboard is not None:
            content_payload["reel_storyboard"] = item.reel_storyboard.model_dump(mode="json")

        prompt = self._template.format(
            positioning=brand.positioning,
            arabic_register=brand.language_guidelines.arabic_register,
            english_register=brand.language_guidelines.english_register,
            words_to_avoid=", ".join(brand.words_and_claims_to_avoid),
            factual_constraints="; ".join(brand.factual_constraints),
            content_json=content_payload,
            pass_threshold=self._pass_threshold,
        )

        response = self._llm.generate_json(prompt=prompt, task_type="evaluator")
        if not isinstance(response.parsed_json, dict):
            raise LLMClientError("Evaluator expected JSON object from LLM.")

        data = response.parsed_json
        if data.get("evaluated") is False or data.get("scores") is None:
            return None

        if "scores" not in data:
            raise LLMClientError("Evaluator response missing 'scores'.")

        scores = EvaluationScores.model_validate(data["scores"])
        raw_rec = str(data.get("recommendation", "")).lower().strip()
        if raw_rec not in {"pass", "revise"}:
            raise LLMClientError(f"Invalid evaluator recommendation: '{raw_rec}'.")

        recommendation = (
            EvaluationRecommendation.PASS
            if raw_rec == "pass" and scores.average_score >= self._pass_threshold
            else EvaluationRecommendation.REVISE
        )

        return ContentEvaluation(
            content_id=item.content_id,
            scores=scores,
            score_explanations={
                str(k): str(v) for k, v in dict(data.get("score_explanations", {})).items()
            },
            detected_problems=[str(x) for x in list(data.get("detected_problems", []))],
            suggested_improvements=[str(x) for x in list(data.get("suggested_improvements", []))],
            recommendation=recommendation,
            pass_threshold=self._pass_threshold,
        )
