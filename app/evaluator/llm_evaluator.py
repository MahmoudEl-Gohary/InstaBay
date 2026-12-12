"""LLM-as-judge content evaluator (cross-model by default to limit self-preference bias)."""

from __future__ import annotations

import json
from pathlib import Path

from app.core.llm_client import BaseLLMClient, LLMClientError
from app.schemas.brand import BrandIdentity
from app.schemas.content import ContentItem
from app.schemas.evaluation import (
    ContentEvaluation,
    EvaluationRecommendation,
    EvaluationScores,
)

_SCORE_KEYS = (
    "brand_consistency",
    "arabic_fluency",
    "arabic_naturalness",
    "english_quality",
    "audience_relevance",
    "creativity",
    "cta_relevance",
)


def _clamp_score(value: object) -> float:
    try:
        num = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError) as exc:
        raise LLMClientError(f"Non-numeric judge score: {value!r}") from exc
    return round(min(5.0, max(1.0, num)), 2)


class LLMContentEvaluator:
    """Scores generated content on a 7-dimension 1-5 rubric with anchored descriptions.

    The judge client may be a different (stronger) model than the generator. When the judge is
    rate-limited or fails, an optional ``fallback_client`` is used and the evaluation records which
    model actually judged, so benchmark numbers stay attributable.
    """

    def __init__(
        self,
        llm_client: BaseLLMClient,
        prompts_dir: Path,
        pass_threshold: float = 3.5,
        fallback_client: BaseLLMClient | None = None,
    ) -> None:
        self._llm = llm_client
        self._fallback = fallback_client
        self._template = (prompts_dir / "evaluator.md").read_text(encoding="utf-8")
        self._pass_threshold = pass_threshold

    def _build_prompt(self, item: ContentItem, brand: BrandIdentity) -> str:
        content_payload = item.post.model_dump(mode="json")
        if item.reel_storyboard is not None:
            content_payload["reel_storyboard"] = item.reel_storyboard.model_dump(mode="json")

        segment_register = brand.language_guidelines.arabic_register
        for seg in brand.audience_segments:
            if seg.name.lower() == item.post.target_audience.lower():
                segment_register = seg.arabic_register
                break

        return self._template.format(
            brand_name=brand.brand_name,
            location=brand.location,
            positioning=brand.positioning,
            tone_of_voice="; ".join(brand.tone_of_voice),
            arabic_register=segment_register,
            arabic_style_rules="; ".join(brand.language_guidelines.arabic_style_rules),
            english_register=brand.language_guidelines.english_register,
            words_to_avoid=", ".join(brand.words_and_claims_to_avoid),
            factual_constraints="; ".join(brand.factual_constraints),
            pillar=item.pillar,
            content_format=item.content_format.value,
            target_audience=item.post.target_audience,
            content_json=json.dumps(content_payload, ensure_ascii=False, indent=2),
            pass_threshold=self._pass_threshold,
        )

    def evaluate(self, item: ContentItem, brand: BrandIdentity) -> ContentEvaluation | None:
        """Score a ContentItem and return structured feedback, or None in offline demo mode.

        Raises:
            LLMClientError: If neither judge nor fallback returns a valid evaluation.
        """
        prompt = self._build_prompt(item, brand)
        try:
            response = self._llm.generate_json(prompt=prompt, task_type="evaluator")
        except LLMClientError:
            if self._fallback is None:
                raise
            response = self._fallback.generate_json(prompt=prompt, task_type="evaluator")

        if not isinstance(response.parsed_json, dict):
            raise LLMClientError("Evaluator expected JSON object from LLM.")

        data = response.parsed_json
        if data.get("evaluated") is False or data.get("scores") is None:
            return None

        raw_scores = data["scores"]
        if not isinstance(raw_scores, dict):
            raise LLMClientError("Evaluator 'scores' must be an object.")
        scores_payload = {k: _clamp_score(raw_scores[k]) for k in _SCORE_KEYS if k in raw_scores}
        scores = EvaluationScores.model_validate(scores_payload)

        raw_rec = str(data.get("recommendation", "")).lower().strip()
        if raw_rec not in {"pass", "revise"}:
            raw_rec = "pass" if scores.average_score >= self._pass_threshold else "revise"
        problems = [str(x) for x in list(data.get("detected_problems", []) or [])]
        critical = bool(data.get("critical_issue", False))

        recommendation = (
            EvaluationRecommendation.PASS
            if raw_rec == "pass" and scores.average_score >= self._pass_threshold and not critical
            else EvaluationRecommendation.REVISE
        )

        return ContentEvaluation(
            content_id=item.content_id,
            scores=scores,
            score_explanations={
                str(k): str(v) for k, v in dict(data.get("score_explanations", {}) or {}).items()
            },
            detected_problems=problems,
            suggested_improvements=[str(x) for x in list(data.get("suggested_improvements", []) or [])],
            recommendation=recommendation,
            pass_threshold=self._pass_threshold,
            judge_model=response.model_name or response.mode,
            judge_tokens=response.token_usage,
        )
