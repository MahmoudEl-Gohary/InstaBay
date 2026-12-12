"""Observable content features shared by analytics, the optimizer and the simulator."""

from __future__ import annotations

import re

_CTA_PATTERNS: dict[str, re.Pattern[str]] = {
    "save": re.compile(r"\b(save|bookmark|keep this)\b|احفظ|احفظي|احفظوا", re.IGNORECASE),
    "share": re.compile(r"\b(share|send this|send it|forward)\b|شارك|شاركي|ابعت|أرسل", re.IGNORECASE),
    "comment": re.compile(r"\b(tag|comment|tell us|which|who would)\b|منشن|اكتب|قول|قولي|أخبرنا|شاركنا رأيك", re.IGNORECASE),
}


def cta_intents(text: str) -> set[str]:
    """Detect which engagement intents a CTA asks for (English + Arabic keywords)."""
    return {name for name, pat in _CTA_PATTERNS.items() if pat.search(text or "")}


def posting_hour(posting_time: str | None) -> str:
    """Normalise '2026-12-13 19:30 EET' or '19:30 EET' to the hour bucket '19'."""
    if not posting_time:
        return "na"
    match = re.search(r"(\d{1,2}):\d{2}", posting_time)
    return match.group(1).zfill(2) if match else "na"
