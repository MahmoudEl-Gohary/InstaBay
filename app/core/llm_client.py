"""Reusable Gemini LLM client with structured JSON support and offline demo fallback."""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from typing import Any, Protocol


class LLMClientError(RuntimeError):
    """Raised when an LLM call fails or returns unparseable output."""


@dataclass(frozen=True)
class LLMResponse:
    """Standardized response returned by all LLM client implementations.

    Attributes:
        raw_text: Raw text returned by the model or deterministic responder.
        parsed_json: Parsed JSON dictionary or list when structured output is requested.
        latency_ms: Measured call latency in milliseconds.
        token_usage: Total tokens reported by the provider (0 in offline mode).
        mode: Execution mode identifier ('gemini_live' or 'offline_demo').
    """

    raw_text: str
    parsed_json: dict[str, Any] | list[Any] | None
    latency_ms: float
    token_usage: int
    mode: str
    input_tokens: int = 0
    output_tokens: int = 0
    model_name: str = ""


class BaseLLMClient(Protocol):
    """Protocol for LLM clients used across planner, generator, and evaluator."""

    @property
    def mode(self) -> str:
        """Return the client mode identifier."""
        ...

    def generate_json(self, prompt: str, task_type: str = "generic") -> LLMResponse:
        """Generate a structured JSON response for the given prompt."""
        ...


def extract_json_payload(raw_text: str) -> dict[str, Any] | list[Any]:
    """Extract and parse JSON from raw model text, stripping markdown code fences.

    Args:
        raw_text: Raw response string from the LLM.

    Returns:
        Parsed JSON object or array.

    Raises:
        LLMClientError: If no valid JSON payload can be parsed.
    """
    cleaned = raw_text.strip()
    fence_match = re.search(r"```(?:json)?\s*(.*?)```", cleaned, re.DOTALL | re.IGNORECASE)
    if fence_match:
        cleaned = fence_match.group(1).strip()

    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise LLMClientError(f"Malformed JSON from LLM: {exc}") from exc

    if not isinstance(parsed, (dict, list)):
        raise LLMClientError("Expected JSON object or array from LLM.")
    return parsed


class GeminiLLMClient:
    """Google AI Studio Gemini client using the official `google-genai` SDK."""

    def __init__(
        self,
        api_key: str,
        model_name: str = "gemini-2.5-flash",
        timeout_seconds: float = 60.0,
        rate_limit_delay_seconds: float = 0.0,
        max_retries: int = 3,
    ) -> None:
        """Initialize the Gemini client.

        Args:
            api_key: Non-empty Google AI Studio API key.
            model_name: Target Gemini model name.
            timeout_seconds: Per-request HTTP timeout in seconds.
            rate_limit_delay_seconds: Optional delay before each request for free-tier pacing.
            max_retries: Maximum retry attempts on HTTP 429 or 5xx errors.

        Raises:
            LLMClientError: If api_key is empty.
        """
        if not api_key.strip():
            raise LLMClientError("GEMINI_API_KEY is required for GeminiLLMClient.")
        self._api_key = api_key.strip()
        self._model_name = model_name
        self._timeout_seconds = timeout_seconds
        self._rate_limit_delay_seconds = rate_limit_delay_seconds
        self._max_retries = max_retries
        from google import genai  # Lazy import so offline tests need no client init

        self._client = genai.Client(api_key=self._api_key)

    @property
    def mode(self) -> str:
        """Return 'gemini_live'."""
        return "gemini_live"

    @property
    def model_name(self) -> str:
        """Return configured Gemini model name."""
        return self._model_name

    def _is_retryable(self, exc: Exception) -> bool:
        """Return True for rate limit (429) or transient server (5xx) errors."""
        msg = str(exc)
        status = getattr(exc, "status_code", None) or getattr(exc, "code", None)
        if status in (429, 500, 502, 503, 504):
            return True
        return any(code in msg for code in ("429", "RESOURCE_EXHAUSTED", "500", "502", "503", "504"))

    def generate_json(self, prompt: str, task_type: str = "generic") -> LLMResponse:
        """Call Gemini with timeout and exponential backoff retry, parsing JSON output.

        Args:
            prompt: Full prompt text.
            task_type: Logical task label for diagnostics.

        Returns:
            LLMResponse containing parsed JSON, latency, and token usage.

        Raises:
            LLMClientError: On API failure or malformed JSON output.
        """
        if self._rate_limit_delay_seconds > 0:
            time.sleep(self._rate_limit_delay_seconds)

        last_exc: Exception | None = None
        response: Any = None
        start = time.perf_counter()

        for attempt in range(self._max_retries):
            try:
                response = self._client.models.generate_content(
                    model=self._model_name,
                    contents=prompt,
                    config={
                        "response_mime_type": "application/json",
                        "http_options": {"timeout": int(self._timeout_seconds * 1000)},
                    },
                )
                break
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                if attempt < self._max_retries - 1 and self._is_retryable(exc):
                    backoff = 2.0 ** attempt
                    time.sleep(backoff)
                    continue
                raise LLMClientError(f"Gemini API error during {task_type}: {exc}") from exc

        if response is None:
            raise LLMClientError(f"Gemini API failed during {task_type}: {last_exc}")

        latency_ms = round((time.perf_counter() - start) * 1000.0, 2)
        raw_text = getattr(response, "text", "") or ""
        parsed = extract_json_payload(raw_text)

        usage_meta = getattr(response, "usage_metadata", None)
        input_tokens = int(getattr(usage_meta, "prompt_token_count", 0) or 0)
        output_tokens = int(getattr(usage_meta, "candidates_token_count", 0) or 0)
        total_tokens = int(getattr(usage_meta, "total_token_count", input_tokens + output_tokens) or 0)

        return LLMResponse(
            raw_text=raw_text,
            parsed_json=parsed,
            latency_ms=latency_ms,
            token_usage=total_tokens,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            model_name=self._model_name,
            mode=self.mode,
        )


class OfflineDemoLLMClient:
    """Deterministic offline LLM responder for zero-cost demos and reproducible tests."""

    @property
    def mode(self) -> str:
        """Return 'offline_demo'."""
        return "offline_demo"

    def generate_json(self, prompt: str, task_type: str = "generic") -> LLMResponse:
        """Return deterministic, brand-compliant JSON matching the requested task_type.

        Args:
            prompt: Prompt text (inspected for context clues such as format or revision).
            task_type: One of 'planner', 'post', 'reel', 'evaluator', 'revision'.

        Returns:
            LLMResponse with parsed_json and simulated minimal latency.
        """
        start = time.perf_counter()
        payload: dict[str, Any] | list[Any]

        if task_type == "planner":
            payload = self._build_demo_calendar(prompt)
        elif task_type == "reel":
            payload = self._build_demo_reel(prompt)
        elif task_type == "post":
            payload = self._build_demo_post(prompt)
        elif task_type == "evaluator":
            payload = self._build_demo_evaluation()
        elif task_type == "revision":
            payload = self._build_demo_revision(prompt)
        else:
            payload = {"status": "ok"}

        raw_text = json.dumps(payload, ensure_ascii=False)
        latency_ms = round((time.perf_counter() - start) * 1000.0, 2)
        return LLMResponse(
            raw_text=raw_text,
            parsed_json=payload,
            latency_ms=latency_ms,
            token_usage=0,
            mode=self.mode,
        )

    def _build_demo_calendar(self, prompt: str) -> dict[str, Any]:
        """Return a bilingual-ready calendar sized to the requested duration_days."""
        has_opt = "Optimization insights" in prompt and "None" not in prompt.split("Optimization insights")[-1][:40]
        day6_format = "reel" if has_opt else "feed_post"
        duration_match = re.search(r"Duration \(days\):\s*(\d+)", prompt)
        duration_days = int(duration_match.group(1)) if duration_match else 7
        items = [
                {
                    "day_number": 1,
                    "pillar": "Red Sea & Reef Discovery",
                    "content_format": "reel",
                    "target_audience": "European Tourists",
                    "marketing_objective": "Drive saves with a clear morning house-reef snorkeling guide.",
                    "content_idea": "6:30 AM calm Red Sea reef visibility and three easy entry points from the Insta Bay jetty.",
                    "suggested_cta": "Save this reef timing guide for your Hurghada morning.",
                    "suggested_posting_time": "12:30 EET",
                },
                {
                    "day_number": 2,
                    "pillar": "Relaxed-Luxury Stays & Spa",
                    "content_format": "carousel",
                    "target_audience": "GCC Visitors",
                    "marketing_objective": "Showcase private beachfront cabanas and calm morning spa rituals.",
                    "content_idea": "Five unhurried morning rituals by the Red Sea shoreline, from sea-breeze coffee to mineral spa calm.",
                    "suggested_cta": "Share with someone who needs a quiet Red Sea weekend.",
                    "suggested_posting_time": "19:30 EET",
                },
                {
                    "day_number": 3,
                    "pillar": "Golden Hour & Dining",
                    "content_format": "feed_post",
                    "target_audience": "Egyptian Domestic Travelers",
                    "marketing_objective": "Build emotional warmth around sunset shoreline dining.",
                    "content_idea": "Golden-hour table set steps from the water as the Hurghada sky turns amber.",
                    "suggested_cta": "Tag who you would bring to this sunset table.",
                    "suggested_posting_time": "19:30 EET",
                },
                {
                    "day_number": 4,
                    "pillar": "Local Hurghada & Guest Moments",
                    "content_format": "carousel",
                    "target_audience": "Egyptian Domestic Travelers",
                    "marketing_objective": "Increase saves with a practical 48-hour Hurghada packing and timing checklist.",
                    "content_idea": "What to pack for a calm two-night Red Sea escape: reef-safe sunscreen, linen, and sunset layers.",
                    "suggested_cta": "Save this checklist before you pack for Hurghada.",
                    "suggested_posting_time": "12:30 EET",
                },
                {
                    "day_number": 5,
                    "pillar": "Red Sea & Reef Discovery",
                    "content_format": "reel",
                    "target_audience": "European Tourists",
                    "marketing_objective": "Maximize organic reach through underwater turquoise clarity.",
                    "content_idea": "Ten seconds beneath the turquoise surface: parrotfish and sunlit coral along the Insta Bay shore.",
                    "suggested_cta": "Send this to your dive and snorkel partner.",
                    "suggested_posting_time": "19:30 EET",
                },
                {
                    "day_number": 6,
                    "pillar": "Relaxed-Luxury Stays & Spa",
                    "content_format": day6_format,
                    "target_audience": "GCC Visitors",
                    "marketing_objective": "Reinforce sanctuary positioning for family and couple stays.",
                    "content_idea": "Sunlight across the limestone terrace and quiet afternoon shade by the turquoise bay.",
                    "suggested_cta": "Save this view for your next Red Sea sanctuary stay.",
                    "suggested_posting_time": "19:30 EET",
                },
                {
                    "day_number": 7,
                    "pillar": "Golden Hour & Dining",
                    "content_format": "reel",
                    "target_audience": "Egyptian Domestic Travelers",
                    "marketing_objective": "Close the week with a shareable golden-hour transition.",
                    "content_idea": "From afternoon sea breeze to lantern-lit shoreline dinner in 15 calm seconds.",
                    "suggested_cta": "Which hour by the Red Sea is your favorite—sunrise or sunset?",
                    "suggested_posting_time": "19:30 EET",
                },
            ]
        return {"calendar_items": items[: max(1, min(duration_days, len(items)))]}

    def _build_demo_post(self, prompt: str) -> dict[str, Any]:
        """Return a natural bilingual feed/carousel post."""
        return {
            "arabic_caption": (
                "في انستا باي، صباح البحر الأحمر يبدأ بهدوء حقيقي. "
                "مياه فيروزية صافية على بُعد خطوات من غرفتك، ونسيم هادئ يجدد طاقتك قبل زحام اليوم. "
                "احفظ هذا المنشور لرحلتك القادمة إلى الغردقة."
            ),
            "english_caption": (
                "Mornings at Insta Bay move at the pace of the Red Sea. "
                "Clear turquoise shallows sit steps from your terrace, inviting an unhurried swim before the shoreline wakes. "
                "Save this post for your next Hurghada escape."
            ),
            "hashtags": [
                "#InstaBayHurghada",
                "#InstaBayRedSea",
                "#Hurghada",
                "#RedSeaEgypt",
                "#CoastalSanctuary",
                "#الغردقة",
                "#البحر_الأحمر",
                "#انستا_باي",
            ],
            "cta": "Save this post for your next Hurghada escape.",
            "visual_brief": (
                "Natural morning light over turquoise Red Sea shallows with warm limestone cabana framing in the foreground."
            ),
            "content_objective": "Drive saves and build calm coastal sanctuary recall.",
            "target_audience": "Egyptian Domestic Travelers",
        }

    def _build_demo_reel(self, prompt: str) -> dict[str, Any]:
        """Return a complete bilingual post + scene-by-scene Reel storyboard."""
        base = self._build_demo_post(prompt)
        base["reel_storyboard"] = {
            "hook": "Ten steps from your suite to the Red Sea reef.",
            "suggested_duration_seconds": 18,
            "audio_mood": "Warm acoustic guitar with soft Red Sea shoreline ambiance",
            "cta": "Save this reef timing guide for your Hurghada trip.",
            "scenes": [
                {
                    "scene_number": 1,
                    "duration_seconds": 4,
                    "visual_description": "Wide shot of sunlit terrace opening onto calm turquoise water at 6:30 AM.",
                    "arabic_voiceover": "عشر خطوات فقط تفصلك عن مياه البحر الأحمر الصافية.",
                    "english_voiceover": "Just ten steps from quiet morning coffee to clear Red Sea water.",
                    "text_overlay": "6:30 AM · Insta Bay, Hurghada",
                    "editing_notes": "Slow push-in, natural wave audio fade in.",
                },
                {
                    "scene_number": 2,
                    "duration_seconds": 5,
                    "visual_description": "Close-up of mask and fins resting on warm sand before stepping into shallow water.",
                    "arabic_voiceover": "في الصباح الباكر، الرؤية تحت الماء تكون في أوضح حالاتها.",
                    "english_voiceover": "Early morning brings the calmest surface and clearest reef visibility.",
                    "text_overlay": "Best reef clarity: 6:30 – 9:00 AM",
                    "editing_notes": "Crisp cut on acoustic beat.",
                },
                {
                    "scene_number": 3,
                    "duration_seconds": 5,
                    "visual_description": "Underwater glide over sunlit coral and parrotfish in shallow turquoise bay.",
                    "arabic_voiceover": "شعاب مرجانية قريبة من الشاطئ بدون أي استعجال.",
                    "english_voiceover": "Vibrant coral right off the shoreline, at your own unhurried pace.",
                    "text_overlay": "House Reef · No boat required",
                    "editing_notes": "Smooth stabilized underwater pan.",
                },
                {
                    "scene_number": 4,
                    "duration_seconds": 4,
                    "visual_description": "Guest stepping back onto the wooden jetty with a towel in golden morning light.",
                    "arabic_voiceover": "احفظ هذا الدليل لزيارتك القادمة للغردقة.",
                    "english_voiceover": "Save this guide for your next Red Sea morning.",
                    "text_overlay": "Save for Hurghada · @InstaBay",
                    "editing_notes": "Gentle fade to warm sand end card.",
                },
            ],
        }
        return base

    def _build_demo_evaluation(self) -> dict[str, Any]:
        """Return a structured 1-5 evaluation result."""
        return {
            "scores": {
                "brand_consistency": 4.5,
                "arabic_fluency": 4.5,
                "english_quality": 4.5,
                "audience_relevance": 4.2,
                "creativity": 4.0,
                "cta_relevance": 4.5,
            },
            "score_explanations": {
                "brand_consistency": "Reflects calm, relaxed-luxury Red Sea positioning without hype.",
                "arabic_fluency": "Natural Egyptian hospitality phrasing rather than literal translation.",
                "english_quality": "Editorial, sensory, and concise.",
                "audience_relevance": "Directly addresses coastal calm and practical Hurghada planning.",
                "creativity": "Strong morning-to-reef sensory framing.",
                "cta_relevance": "Clear, low-pressure save CTA aligned with pillar objective.",
            },
            "detected_problems": [],
            "suggested_improvements": [],
            "recommendation": "pass",
        }

    def _build_demo_revision(self, prompt: str) -> dict[str, Any]:
        """Return a revised bilingual post addressing feedback."""
        if '"reel_storyboard"' in prompt or "reel" in prompt.lower():
            return self._build_demo_reel(prompt)
        return self._build_demo_post(prompt)


def create_llm_client(api_key: str, model_name: str = "gemini-2.5-flash") -> BaseLLMClient:
    """Factory returning live Gemini client when api_key is set, else OfflineDemoLLMClient.

    Args:
        api_key: Google AI Studio API key.
        model_name: Gemini model identifier.

    Returns:
        Configured LLM client instance.
    """
    if api_key.strip():
        return GeminiLLMClient(api_key=api_key, model_name=model_name)
    return OfflineDemoLLMClient()
