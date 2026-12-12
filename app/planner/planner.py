"""Campaign planner: deterministic slot skeleton + LLM creative ideation per slot."""

from __future__ import annotations

from pathlib import Path

from pydantic import ValidationError

from app.core.llm_client import BaseLLMClient, LLMClientError
from app.planner.slot_plan import PlannedSlot, build_slot_plan, render_slot_plan
from app.schemas.brand import BrandIdentity
from app.schemas.campaign import Campaign, CampaignStatus, ContentCalendarItem, ContentFormat


class CampaignPlanner:
    """Generates multi-day content calendars whose mix is fixed in code and whose ideas come from the LLM."""

    def __init__(self, llm_client: BaseLLMClient, prompts_dir: Path, max_attempts: int = 2) -> None:
        """Initialize the planner with an LLM client and prompt directory.

        Args:
            llm_client: Configured LLM client.
            prompts_dir: Directory containing `planner.md`.
            max_attempts: Attempts when the model returns an unusable calendar.
        """
        self._llm = llm_client
        self._prompt_template = (prompts_dir / "planner.md").read_text(encoding="utf-8")
        self._max_attempts = max(1, max_attempts)
        self.last_token_usage = 0

    def plan_slots(
        self,
        brand: BrandIdentity,
        duration_days: int,
        target_audience: str,
        pillar_mix: dict[str, float] | None = None,
        format_mix: dict[str, float] | None = None,
        posting_time_by_format: dict[str, str] | None = None,
    ) -> list[PlannedSlot]:
        """Build the deterministic slot skeleton from explicit or brand-default mixes."""
        pillars = pillar_mix or {p.name: float(p.target_share_pct) for p in brand.content_pillars}
        pillars = {k: v for k, v in pillars.items() if k in set(brand.pillar_names)} or {
            p.name: float(p.target_share_pct) for p in brand.content_pillars
        }
        formats = format_mix or {k: float(v) for k, v in brand.format_mix.items()}
        formats = {k: v for k, v in formats.items() if k in {f.value for f in ContentFormat}}

        segment_names = [seg.name for seg in brand.audience_segments]
        if not target_audience or target_audience == "All Segments":
            audiences = segment_names
        else:
            requested = [a.strip() for a in target_audience.split(",") if a.strip()]
            audiences = [a for a in requested if a in segment_names] or requested or segment_names

        return build_slot_plan(
            duration_days=duration_days,
            pillar_mix=pillars,
            format_mix=formats,
            audiences=audiences,
            posting_times=brand.posting_times,
            posting_time_by_format=posting_time_by_format,
        )

    def create_campaign(
        self,
        brand: BrandIdentity,
        name: str,
        objective: str,
        target_audience: str,
        duration_days: int = 7,
        optimization_insights: list[str] | None = None,
        pillar_mix: dict[str, float] | None = None,
        format_mix: dict[str, float] | None = None,
        posting_time_by_format: dict[str, str] | None = None,
    ) -> Campaign:
        """Generate a validated Campaign with a structured content calendar.

        Raises:
            LLMClientError: If the model cannot return a usable calendar after retries.
        """
        insights_list = optimization_insights or []
        insights_text = "\n".join(f"- {i}" for i in insights_list) if insights_list else "None (baseline campaign)"
        slots = self.plan_slots(brand, duration_days, target_audience, pillar_mix, format_mix, posting_time_by_format)

        prompt = self._prompt_template.format(
            brand_name=brand.brand_name,
            location=brand.location,
            positioning=brand.positioning,
            tone_of_voice=", ".join(brand.tone_of_voice),
            content_pillars="\n".join(f"- {p.name}: {p.description} (goal: {p.objective})" for p in brand.content_pillars),
            audience_segments="\n".join(
                f"- {seg.name}: {seg.description} Motivators: {', '.join(seg.key_motivators)}"
                for seg in brand.audience_segments
            ),
            posting_cadence=brand.posting_cadence,
            factual_constraints="; ".join(brand.factual_constraints),
            campaign_name=name,
            campaign_objective=objective,
            target_audience=target_audience,
            duration_days=duration_days,
            optimization_insights=insights_text,
            slot_plan=render_slot_plan(slots),
        )

        last_error: Exception | None = None
        self.last_token_usage = 0
        for _ in range(self._max_attempts):
            response = self._llm.generate_json(prompt=prompt, task_type="planner")
            self.last_token_usage += response.token_usage
            try:
                calendar_items = self._merge(slots, response.parsed_json)
                break
            except (LLMClientError, ValidationError) as exc:
                last_error = exc
        else:
            raise LLMClientError(f"Planner could not produce a valid calendar: {last_error}")

        return Campaign(
            name=name,
            objective=objective,
            target_audience=target_audience,
            duration_days=duration_days,
            status=CampaignStatus.PLANNED,
            optimization_context=insights_list,
            calendar_items=calendar_items,
        )

    @staticmethod
    def _merge(slots: list[PlannedSlot], payload: object) -> list[ContentCalendarItem]:
        """Combine the deterministic skeleton with the LLM's creative fields for each day."""
        if not isinstance(payload, dict) or not isinstance(payload.get("calendar_items"), list):
            raise LLMClientError("Planner response missing 'calendar_items' list.")
        raw_items = [r for r in payload["calendar_items"] if isinstance(r, dict)]
        by_day: dict[int, dict] = {}
        for idx, raw in enumerate(raw_items):
            try:
                day = int(raw.get("day_number", idx + 1))
            except (TypeError, ValueError):
                day = idx + 1
            by_day.setdefault(day, raw)

        missing = [s.day_number for s in slots if s.day_number not in by_day]
        if missing:
            raise LLMClientError(f"Planner skipped day(s) {missing}.")

        items: list[ContentCalendarItem] = []
        for slot in slots:
            raw = by_day[slot.day_number]
            items.append(
                ContentCalendarItem.model_validate(
                    {
                        "day_number": slot.day_number,
                        # Skeleton fields are authoritative: the mix is decided in code.
                        "pillar": slot.pillar,
                        "content_format": slot.content_format,
                        "target_audience": slot.target_audience,
                        "suggested_posting_time": slot.posting_time,
                        "marketing_objective": str(raw.get("marketing_objective", "")).strip(),
                        "content_idea": str(raw.get("content_idea", "")).strip(),
                        "suggested_cta": str(raw.get("suggested_cta", "")).strip(),
                    }
                )
            )
        return items
