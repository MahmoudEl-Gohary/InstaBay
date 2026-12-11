"""Weekly bilingual campaign planner."""

from __future__ import annotations

from pathlib import Path

from app.core.llm_client import BaseLLMClient, LLMClientError
from app.schemas.brand import BrandIdentity
from app.schemas.campaign import Campaign, CampaignStatus, ContentCalendarItem


class CampaignPlanner:
    """Generates structured multi-day content calendars aligned with brand pillars."""

    def __init__(self, llm_client: BaseLLMClient, prompts_dir: Path) -> None:
        """Initialize the planner with an LLM client and prompt directory.

        Args:
            llm_client: Configured LLM client.
            prompts_dir: Directory containing `planner.md`.
        """
        self._llm = llm_client
        self._prompt_template = (prompts_dir / "planner.md").read_text(encoding="utf-8")

    def create_campaign(
        self,
        brand: BrandIdentity,
        name: str,
        objective: str,
        target_audience: str,
        duration_days: int = 7,
        optimization_insights: list[str] | None = None,
    ) -> Campaign:
        """Generate a validated Campaign with a structured content calendar.

        Args:
            brand: Validated Insta Bay brand identity.
            name: Campaign name.
            objective: Primary marketing objective.
            target_audience: Primary target audience segment or 'All Segments'.
            duration_days: Number of days to plan (default 7).
            optimization_insights: Optional recommendations from prior campaigns.

        Returns:
            Campaign instance with populated and validated `calendar_items`.

        Raises:
            LLMClientError: If the model returns malformed or invalid calendar items.
        """
        insights_list = optimization_insights or []
        insights_text = "; ".join(insights_list) if insights_list else "None (baseline campaign)"

        prompt = self._prompt_template.format(
            brand_name=brand.brand_name,
            location=brand.location,
            positioning=brand.positioning,
            tone_of_voice=", ".join(brand.tone_of_voice),
            content_pillars=", ".join(brand.pillar_names),
            audience_segments=", ".join(seg.name for seg in brand.audience_segments),
            posting_cadence=brand.posting_cadence,
            factual_constraints="; ".join(brand.factual_constraints),
            campaign_name=name,
            campaign_objective=objective,
            target_audience=target_audience,
            duration_days=duration_days,
            optimization_insights=insights_text,
        )

        response = self._llm.generate_json(prompt=prompt, task_type="planner")
        if not isinstance(response.parsed_json, dict) or "calendar_items" not in response.parsed_json:
            raise LLMClientError("Planner response missing 'calendar_items' key.")

        raw_items = response.parsed_json["calendar_items"]
        if not isinstance(raw_items, list) or len(raw_items) != duration_days:
            raise LLMClientError(
                f"Expected {duration_days} calendar items, got {len(raw_items) if isinstance(raw_items, list) else 'non-list'}."
            )

        valid_pillars = set(brand.pillar_names)
        calendar_items: list[ContentCalendarItem] = []
        for raw_item in raw_items:
            item = ContentCalendarItem.model_validate(raw_item)
            if item.pillar not in valid_pillars:
                raise LLMClientError(f"Planner returned unknown pillar '{item.pillar}'.")
            calendar_items.append(item)

        return Campaign(
            name=name,
            objective=objective,
            target_audience=target_audience,
            duration_days=duration_days,
            status=CampaignStatus.PLANNED,
            optimization_context=insights_list,
            calendar_items=calendar_items,
        )
