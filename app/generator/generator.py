"""Bilingual Instagram post and Reel storyboard generator."""

from __future__ import annotations

from pathlib import Path

from app.core.llm_client import BaseLLMClient, LLMClientError
from app.schemas.brand import BrandIdentity
from app.schemas.campaign import ContentCalendarItem, ContentFormat
from app.schemas.content import (
    ContentItem,
    ContentStatus,
    GeneratedPost,
    ReelStoryboard,
)


class ContentGenerator:
    """Generates bilingual posts and scene-by-scene Reel storyboards."""

    def __init__(self, llm_client: BaseLLMClient, prompts_dir: Path) -> None:
        """Initialize the generator with an LLM client and prompt templates.

        Args:
            llm_client: Configured LLM client.
            prompts_dir: Directory containing `post_generator.md` and `reel_generator.md`.
        """
        self._llm = llm_client
        self._post_template = (prompts_dir / "post_generator.md").read_text(encoding="utf-8")
        self._reel_template = (prompts_dir / "reel_generator.md").read_text(encoding="utf-8")

    def generate(
        self,
        brand: BrandIdentity,
        campaign_id: str,
        calendar_item: ContentCalendarItem,
    ) -> ContentItem:
        """Generate a bilingual ContentItem for a single calendar slot.

        Args:
            brand: Validated Insta Bay brand identity.
            campaign_id: Parent campaign identifier.
            calendar_item: Calendar slot specification.

        Returns:
            Populated ContentItem in DRAFT status.

        Raises:
            LLMClientError: If the LLM response cannot be validated against schemas.
        """
        is_reel = calendar_item.content_format == ContentFormat.REEL
        template = self._reel_template if is_reel else self._post_template

        hashtag_pool = (
            brand.hashtag_strategy.branded_tags
            + brand.hashtag_strategy.destination_tags
            + brand.hashtag_strategy.niche_tags
            + brand.hashtag_strategy.arabic_tags
        )

        segment_register = brand.language_guidelines.arabic_register
        for seg in brand.audience_segments:
            if seg.name.lower() == calendar_item.target_audience.lower():
                segment_register = seg.arabic_register
                break

        prompt = template.format(
            brand_name=brand.brand_name,
            location=brand.location,
            posting_time=calendar_item.suggested_posting_time,
            positioning=brand.positioning,
            tone_of_voice="; ".join(brand.tone_of_voice),
            arabic_register=segment_register,
            english_register=brand.language_guidelines.english_register,
            translation_policy=brand.language_guidelines.translation_policy,
            preferred_vocabulary=", ".join(brand.preferred_vocabulary),
            words_to_avoid=", ".join(brand.words_and_claims_to_avoid),
            factual_constraints="; ".join(brand.factual_constraints),
            hashtag_pool=", ".join(hashtag_pool),
            max_hashtags=brand.hashtag_strategy.max_hashtags_per_post,
            day_number=calendar_item.day_number,
            pillar=calendar_item.pillar,
            content_format=calendar_item.content_format.value,
            target_audience=calendar_item.target_audience,
            marketing_objective=calendar_item.marketing_objective,
            content_idea=calendar_item.content_idea,
            suggested_cta=calendar_item.suggested_cta,
        )

        task_type = "reel" if is_reel else "post"
        response = self._llm.generate_json(prompt=prompt, task_type=task_type)
        if not isinstance(response.parsed_json, dict):
            raise LLMClientError("Generator expected JSON object from LLM.")

        data = response.parsed_json
        post = GeneratedPost.model_validate(data)
        storyboard: ReelStoryboard | None = None
        if is_reel:
            if "reel_storyboard" not in data:
                raise LLMClientError("Reel generation response missing 'reel_storyboard'.")
            storyboard = ReelStoryboard.model_validate(data["reel_storyboard"])

        return ContentItem(
            campaign_id=campaign_id,
            calendar_item_id=calendar_item.item_id,
            day_number=calendar_item.day_number,
            pillar=calendar_item.pillar,
            content_format=calendar_item.content_format,
            post=post,
            reel_storyboard=storyboard,
            status=ContentStatus.DRAFT,
            revision_count=0,
            generation_latency_ms=response.latency_ms,
            token_usage=response.token_usage,
            input_tokens=response.input_tokens,
            output_tokens=response.output_tokens,
            generation_model=response.model_name,
            llm_mode=response.mode,
        )
