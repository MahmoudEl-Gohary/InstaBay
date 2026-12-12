"""Brand strategist module generating a validated BrandIdentity draft from a thin brief."""

from __future__ import annotations

from app.brand.loader import load_brand_identity
from app.core.config import PROJECT_ROOT
from app.core.llm_client import BaseLLMClient, LLMClientError
from app.schemas.brand import BrandIdentity


class BrandStrategist:
    """Turns a short business brief into a validated BrandIdentity draft for human editing."""

    def __init__(self, llm_client: BaseLLMClient) -> None:
        self._llm = llm_client

    def generate_from_brief(self, brief_text: str) -> tuple[BrandIdentity, bool]:
        """Generate a BrandIdentity draft from a brief string.

        Returns:
            Tuple of (BrandIdentity, generated_by_live_llm).
        """
        if self._llm.mode == "offline_demo":
            seed = load_brand_identity(PROJECT_ROOT / "data" / "brand" / "instabay.json")
            return seed, False

        prompt = (
             "IMPORTANT: Match the required JSON types exactly. Every list field must be a JSON array, "
            "never a comma-separated string. Use arrays for personality_traits, audience_segments, "
            "tone_of_voice, preferred_vocabulary, words_and_claims_to_avoid, content_pillars, "
            "marketing_objectives, and factual_constraints. audience_segments and content_pillars "
            "must be arrays of objects. Nested list fields must also be arrays: primary_languages, "
            "key_motivators, arabic_style_rules, english_style_rules, branded_tags, destination_tags, "
            "niche_tags, and arabic_tags. Example: "
            '"tone_of_voice": ["Inspiring", "warm", "effortless"].\n\n'
            "visual_direction must be a JSON object with at least two string-valued entries, not a string. "
            'Example: "visual_direction": {"photography": "Bright, sun-drenched imagery", '
            '"video_style": "Smooth transitions for Reels"}.\n\n'
            "Generate a complete Instagram BrandIdentity JSON object matching these required keys: "
            "brand_name, location, positioning, mission, personality_traits, audience_segments "
            "(each with name, description, primary_languages, arabic_register, key_motivators), "
            "tone_of_voice, preferred_vocabulary, words_and_claims_to_avoid, content_pillars "
            "(each with name, description, objective, target_share_pct), visual_direction, "
            "language_guidelines (arabic_register, arabic_style_rules, english_register, "
            "english_style_rules, translation_policy), hashtag_strategy (branded_tags, destination_tags, "
            "niche_tags, arabic_tags, max_hashtags_per_post), posting_cadence, marketing_objectives, "
            "factual_constraints, posting_times (array of 2-3 'HH:MM TZ' strings in the destination's local time), "
            "format_mix (object with integer weights for reel, carousel, feed_post that sum to 100). "
            "content_pillars target_share_pct values must be integers that sum to 100. "
            "words_and_claims_to_avoid must include both English and Arabic phrases (hype, invented discounts, "
            "unverifiable superlatives).\n\n"
            f"Business brief:\n{brief_text}\n\nReturn ONLY valid JSON."
        )
        response = self._llm.generate_json(prompt=prompt, task_type="brand_strategist")
        if not isinstance(response.parsed_json, dict):
            raise LLMClientError("BrandStrategist expected JSON object from LLM.")
        return BrandIdentity.model_validate(response.parsed_json), True
