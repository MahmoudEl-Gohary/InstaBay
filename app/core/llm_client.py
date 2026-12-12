"""Reusable Gemini LLM client with structured JSON support and offline demo fallback."""

from __future__ import annotations

import json
import re
import threading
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


_RETRY_DELAY_RE = re.compile(r"retry(?:Delay)?[^0-9]{0,12}([0-9]+(?:\.[0-9]+)?)\s*s", re.IGNORECASE)


class _ModelPacer:
    """Process-wide request pacer keyed by model name (free-tier RPM limits are per model)."""

    _lock = threading.Lock()
    _next_allowed: dict[str, float] = {}

    @classmethod
    def wait_turn(cls, model_name: str, min_interval_seconds: float) -> None:
        """Block until this model's next request slot, then reserve the following slot."""
        if min_interval_seconds <= 0:
            return
        with cls._lock:
            now = time.monotonic()
            slot = max(now, cls._next_allowed.get(model_name, 0.0))
            cls._next_allowed[model_name] = slot + min_interval_seconds
        delay = slot - time.monotonic()
        if delay > 0:
            time.sleep(delay)

    @classmethod
    def push_back(cls, model_name: str, seconds: float) -> None:
        """Delay every caller of this model after a server-side 429 retry hint."""
        with cls._lock:
            cls._next_allowed[model_name] = max(
                cls._next_allowed.get(model_name, 0.0), time.monotonic() + seconds
            )


def parse_retry_delay_seconds(message: str) -> float | None:
    """Extract the server-suggested retry delay (e.g. 'retryDelay': '31s') from an error message."""
    match = _RETRY_DELAY_RE.search(message)
    if not match:
        return None
    try:
        return float(match.group(1))
    except ValueError:
        return None


class GeminiLLMClient:
    """Google AI Studio Gemini client using the official `google-genai` SDK.

    Free-tier friendly: requests are paced per model (``requests_per_minute``) across
    all threads, and HTTP 429 responses honour the server's ``retryDelay`` hint.
    """

    def __init__(
        self,
        api_key: str,
        model_name: str = "gemini-3.5-flash-lite",
        timeout_seconds: float = 60.0,
        rate_limit_delay_seconds: float = 0.0,
        max_retries: int = 5,
        requests_per_minute: float = 0.0,
        temperature: float | None = None,
    ) -> None:
        """Initialize the Gemini client.

        Args:
            api_key: Non-empty Google AI Studio API key.
            model_name: Target Gemini model name.
            timeout_seconds: Per-request HTTP timeout in seconds.
            rate_limit_delay_seconds: Optional fixed delay before each request.
            max_retries: Maximum attempts on HTTP 429 / 5xx / malformed JSON.
            requests_per_minute: Pacing budget for this model (0 disables pacing).
            temperature: Optional sampling temperature (None uses the model default).

        Raises:
            LLMClientError: If api_key is empty.
        """
        if not api_key.strip():
            raise LLMClientError("GEMINI_API_KEY is required for GeminiLLMClient.")
        self._api_key = api_key.strip()
        self._model_name = model_name
        self._timeout_seconds = timeout_seconds
        self._rate_limit_delay_seconds = rate_limit_delay_seconds
        self._max_retries = max(1, max_retries)
        self._min_interval = (60.0 / requests_per_minute) if requests_per_minute > 0 else 0.0
        self._temperature = temperature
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
        return any(code in msg for code in ("429", "RESOURCE_EXHAUSTED", "500", "502", "503", "504", "UNAVAILABLE"))

    def generate_json(self, prompt: str, task_type: str = "generic") -> LLMResponse:
        """Call Gemini with pacing, retry/backoff and JSON parsing.

        Args:
            prompt: Full prompt text.
            task_type: Logical task label for diagnostics.

        Returns:
            LLMResponse containing parsed JSON, latency, and token usage.

        Raises:
            LLMClientError: On API failure or malformed JSON output after all retries.
        """
        if self._rate_limit_delay_seconds > 0:
            time.sleep(self._rate_limit_delay_seconds)

        config: dict[str, Any] = {
            "response_mime_type": "application/json",
            "http_options": {"timeout": int(self._timeout_seconds * 1000)},
        }
        if self._temperature is not None:
            config["temperature"] = self._temperature

        last_exc: Exception | None = None
        for attempt in range(self._max_retries):
            _ModelPacer.wait_turn(self._model_name, self._min_interval)
            start = time.perf_counter()
            try:
                response = self._client.models.generate_content(
                    model=self._model_name,
                    contents=prompt,
                    config=config,
                )
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                if attempt < self._max_retries - 1 and self._is_retryable(exc):
                    hinted = parse_retry_delay_seconds(str(exc))
                    backoff = (hinted + 1.0) if hinted is not None else min(60.0, 2.0 * (2 ** attempt))
                    _ModelPacer.push_back(self._model_name, backoff)
                    time.sleep(backoff)
                    continue
                raise LLMClientError(f"Gemini API error during {task_type}: {exc}") from exc

            latency_ms = round((time.perf_counter() - start) * 1000.0, 2)
            raw_text = getattr(response, "text", "") or ""
            try:
                parsed = extract_json_payload(raw_text)
            except LLMClientError as exc:
                last_exc = exc
                if attempt < self._max_retries - 1:
                    continue
                raise

            usage_meta = getattr(response, "usage_metadata", None)
            input_tokens = int(getattr(usage_meta, "prompt_token_count", 0) or 0)
            output_tokens = int(getattr(usage_meta, "candidates_token_count", 0) or 0)
            thoughts = int(getattr(usage_meta, "thoughts_token_count", 0) or 0)
            total_tokens = int(
                getattr(usage_meta, "total_token_count", 0) or (input_tokens + output_tokens + thoughts)
            )

            return LLMResponse(
                raw_text=raw_text,
                parsed_json=parsed,
                latency_ms=latency_ms,
                token_usage=total_tokens,
                input_tokens=input_tokens,
                output_tokens=max(0, total_tokens - input_tokens),
                model_name=self._model_name,
                mode=self.mode,
            )

        raise LLMClientError(f"Gemini API failed during {task_type}: {last_exc}")


class OfflineDemoLLMClient:
    """Deterministic offline LLM responder for zero-cost demos and reproducible tests."""

    def __init__(self) -> None:
        self._variant_counter: dict[str, int] = {}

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
        # Pillar / format / audience / time are fixed by the slot plan; only the creative fields matter here.
        cycled = []
        for idx in range(max(1, duration_days)):
            entry = dict(items[idx % len(items)])
            entry["day_number"] = idx + 1
            cycled.append(entry)
        return {"calendar_items": cycled}

    def _pick_variant(self, prompt: str) -> tuple[str, int]:
        """Extract pillar key and deterministic variant index from prompt."""
        pillar_key = "reef"
        if "Stays & Spa" in prompt:
            pillar_key = "spa"
        elif "Golden Hour & Dining" in prompt:
            pillar_key = "dining"
        elif "Local Hurghada" in prompt:
            pillar_key = "local"
        # Rotate variants per pillar within this client's lifetime so a campaign never repeats copy
        counter: dict[str, int] = self.__dict__.setdefault("_variant_counter", {})
        seen = counter.get(pillar_key, 0)
        counter[pillar_key] = seen + 1
        return pillar_key, seen % 3

    def _build_demo_post(self, prompt: str) -> dict[str, Any]:
        """Return varied bilingual copy keyed by pillar and day (offline demo, not evaluated)."""
        templates: dict[str, list[tuple[str, str, str, str]]] = {
            "reef": [
                (
                    "في انستا باي، الصباح الباكر هو أفضل وقت لاكتشاف الشعاب المرجانية الهادئة أمام الشاطئ. مياه فيروزية صافية على بُعد خطوات من غرفتك. احفظ هذا الدليل لرحلتك القادمة إلى الغردقة.",
                    "Early mornings at Insta Bay offer the calmest window over our shallow Red Sea reef. Clear turquoise water sits steps from your terrace. Save this guide for your next Hurghada trip.",
                    "Save this reef timing guide for your next Hurghada escape.",
                    "Wide morning shot over clear turquoise shallows with sunlight hitting shallow coral.",
                ),
                (
                    "عشر دقائق من السباحة الهادئة تكفي لتشاهد عالم البحر الأحمر المضيء بالقرب من الرصيف الخشبي. بدون استعجال، بدون زحام. شارك المنشور مع رفيقك في الغوص.",
                    "Ten unhurried minutes off the wooden jetty reveal sunlit coral and parrotfish right along the shoreline. Send this to your snorkel partner for Hurghada.",
                    "Send this to your snorkel partner.",
                    "Natural underwater angle looking upward through clear Red Sea rays.",
                ),
                (
                    "قبل أن ترتفع حرارة الظهيرة، يكون سطح البحر كالمرآة الصافية في الغردقة. نصيحتنا البسيطة: ابدأ يومك على الشاطئ مبكراً واستمتع بالهدوء الحقيقي.",
                    "Before midday breezes arrive, the Red Sea lies glassy and clear. Start early on the shoreline for the quietest swim of the day.",
                    "Save this calm morning tip for your Red Sea stay.",
                    "Minimalist composition of snorkel mask on warm limestone beside turquoise water.",
                ),
            ],
            "spa": [
                (
                    "الراحة الحقيقية لا تحتاج لضجيج. أجنحة مشمسة، كابانات خاصة على الشاطئ، وجلسات سبا هادئة على إيقاع البحر الأحمر في انستا باي.",
                    "Rest does not need spectacle. Sunlit terraces, private shoreline cabanas, and quiet spa rituals paced to the Red Sea at Insta Bay.",
                    "Share with someone who needs an unhurried weekend.",
                    "Warm sand and sunlit linen curtains framing a private cabana.",
                ),
                (
                    "صباحك في السبا يبدأ بقهوة هادئة وإطلالة مباشرة على المياه الفيروزية. خُذ وقتك واستمتع بهدوء الغردقة بعيداً عن روتين الأسبوع.",
                    "Slow mornings move from shoreline coffee to mineral spa calm with direct sea views. Unwind at your own pace in Hurghada.",
                    "Save this view for your next sanctuary stay.",
                    "Close-up of herbal tea tray on limestone overlooking calm sea slate.",
                ),
                (
                    "بين الظل الهادئ والنسيم البحري الخفيف، صُممت مساحات انستا باي لتمنحك خصوصية وهدوءاً طوال اليوم.",
                    "Shaded terraces and soft coastal breezes turn quiet afternoons into the best part of your Hurghada stay.",
                    "Bookmark this for your next quiet Red Sea weekend.",
                    "Uncluttered architectural shot of shaded limestone lounge by the bay.",
                ),
            ],
            "dining": [
                (
                    "عند الغروب يتحول شاطئ الغردقة إلى لوحة دافئة من ألوان العنبر. طاولة قريبة من الماء وأجواء هادئة تختتم بها يومك في انستا باي.",
                    "As sunset turns the Hurghada horizon amber, shoreline tables fill with lantern light and fresh coastal flavors at Insta Bay.",
                    "Tag who you would bring to this sunset table.",
                    "Golden-hour sidelight across a linen-dressed coastal dining table.",
                ),
                (
                    "الأمسيات على البحر الأحمر لها إيقاع خاص: مأكولات بحرية طازجة، هواء لطيف، وإضاءة دافئة تعكس هدوء الموج.",
                    "Evenings on the Red Sea keep their own calm rhythm: fresh coastal plates, sea breeze, and warm lantern light beside the water.",
                    "Save this for your next Hurghada dinner evening.",
                    "Overhead dusk framing of coastal table settings with soft amber glow.",
                ),
                (
                    "من نسيم العصر حتى أول نجوم المساء، لحظة الغروب في انستا باي تستحق أن تعيشها ببطء.",
                    "From late-afternoon sea breeze to the first evening lanterns, golden hour at Insta Bay is best enjoyed slowly.",
                    "Sunrise or sunset by the Red Sea—which hour do you prefer?",
                    "Wide horizon silhouette looking out over calm amber Red Sea water.",
                ),
            ],
            "local": [
                (
                    "ماذا تحضر معك لعطلة هادئة لمدة ليلتين في الغردقة؟ واقي شمس آمن للشعاب، ملابس كتان خفيفة، وطبقات مريحة لنسيم المساء.",
                    "Packing for two calm nights in Hurghada? Bring reef-safe sunscreen, breathable linen, and a light layer for evening sea breezes.",
                    "Save this checklist before you pack for Hurghada.",
                    "Flat-lay of linen shirt, straw hat, and reef-safe sunscreen on warm sand.",
                ),
                (
                    "أفضل إيقاع لعطلة قصيرة في الغردقة: سباحة صباحية، قيلولة في الظل، ثم عشاء على الشاطئ مع الغروب.",
                    "A simple rhythm for 48 hours in Hurghada: early reef swim, shaded afternoon reset, and sunset dinner steps from the water.",
                    "Save this mini itinerary for your Red Sea trip.",
                    "Candid shoreline walking shot with warm morning clarity.",
                ),
                (
                    "من القاهرة أو الرياض أو أوروبا، طريقك إلى هدوء البحر الأحمر أقرب مما تتخيل. الغردقة تستقبلك بالشمس والبحر طوال العام.",
                    "Year-round warmth and direct coastal calm make Hurghada an effortless reset whether you arrive for a weekend or a full week.",
                    "Tell us which season you love visiting the Red Sea.",
                    "Wide sunlit bay shot capturing clear turquoise shallows and open sky.",
                ),
            ],
        }
        pillar_key, variant = self._pick_variant(prompt)
        ar, en, cta, brief = templates[pillar_key][variant]
        return {
            "arabic_caption": ar,
            "english_caption": en,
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
            "cta": cta,
            "visual_brief": brief,
            "content_objective": f"Offline demo ({pillar_key} variant {variant + 1}): drive saves and recall.",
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
        """Return explicit unscored status in offline demo mode — never fake numeric scores."""
        return {
            "evaluated": False,
            "status": "not evaluated (offline)",
            "scores": None,
            "score_explanations": {},
            "detected_problems": [],
            "suggested_improvements": [],
            "recommendation": "not_evaluated",
        }

    def _build_demo_revision(self, prompt: str) -> dict[str, Any]:
        """Return a revised bilingual post addressing feedback."""
        if '"reel_storyboard"' in prompt or "reel" in prompt.lower():
            return self._build_demo_reel(prompt)
        return self._build_demo_post(prompt)


def create_llm_client(
    api_key: str,
    model_name: str = "gemini-3.5-flash-lite",
    requests_per_minute: float = 0.0,
    timeout_seconds: float = 60.0,
    temperature: float | None = None,
) -> BaseLLMClient:
    """Factory returning live Gemini client when api_key is set, else OfflineDemoLLMClient.

    Args:
        api_key: Google AI Studio API key.
        model_name: Gemini model identifier.
        requests_per_minute: Per-model pacing budget (0 disables pacing).
        timeout_seconds: Per-request timeout.
        temperature: Optional sampling temperature.

    Returns:
        Configured LLM client instance.
    """
    if api_key.strip():
        return GeminiLLMClient(
            api_key=api_key,
            model_name=model_name,
            requests_per_minute=requests_per_minute,
            timeout_seconds=timeout_seconds,
            temperature=temperature,
        )
    return OfflineDemoLLMClient()
