"""Hidden ground-truth engagement simulator for comparing optimization strategies.

This module is strictly isolated from `app/optimizer/` so optimizers cannot
access the true pillar x format x time-slot conversion rates.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


PILLARS = [
    "Red Sea & Reef Discovery",
    "Relaxed-Luxury Stays & Spa",
    "Golden Hour & Dining",
    "Local Hurghada & Guest Moments",
]
FORMATS = ["reel", "carousel", "feed_post"]
SLOTS = ["12:30 EET", "19:30 EET"]

# Ground-truth hidden save-rate priors (not importable by app/optimizer/)
_TRUE_SAVE_RATE = {
    ("Red Sea & Reef Discovery", "reel", "12:30 EET"): 0.044,
    ("Red Sea & Reef Discovery", "reel", "19:30 EET"): 0.048,
    ("Red Sea & Reef Discovery", "carousel", "12:30 EET"): 0.039,
    ("Red Sea & Reef Discovery", "carousel", "19:30 EET"): 0.036,
    ("Red Sea & Reef Discovery", "feed_post", "12:30 EET"): 0.024,
    ("Red Sea & Reef Discovery", "feed_post", "19:30 EET"): 0.025,
    ("Relaxed-Luxury Stays & Spa", "reel", "12:30 EET"): 0.029,
    ("Relaxed-Luxury Stays & Spa", "reel", "19:30 EET"): 0.033,
    ("Relaxed-Luxury Stays & Spa", "carousel", "12:30 EET"): 0.031,
    ("Relaxed-Luxury Stays & Spa", "carousel", "19:30 EET"): 0.030,
    ("Relaxed-Luxury Stays & Spa", "feed_post", "12:30 EET"): 0.018,
    ("Relaxed-Luxury Stays & Spa", "feed_post", "19:30 EET"): 0.019,
    ("Golden Hour & Dining", "reel", "12:30 EET"): 0.026,
    ("Golden Hour & Dining", "reel", "19:30 EET"): 0.034,
    ("Golden Hour & Dining", "carousel", "12:30 EET"): 0.021,
    ("Golden Hour & Dining", "carousel", "19:30 EET"): 0.025,
    ("Golden Hour & Dining", "feed_post", "12:30 EET"): 0.017,
    ("Golden Hour & Dining", "feed_post", "19:30 EET"): 0.021,
    ("Local Hurghada & Guest Moments", "reel", "12:30 EET"): 0.032,
    ("Local Hurghada & Guest Moments", "reel", "19:30 EET"): 0.031,
    ("Local Hurghada & Guest Moments", "carousel", "12:30 EET"): 0.036,
    ("Local Hurghada & Guest Moments", "carousel", "19:30 EET"): 0.032,
    ("Local Hurghada & Guest Moments", "feed_post", "12:30 EET"): 0.020,
    ("Local Hurghada & Guest Moments", "feed_post", "19:30 EET"): 0.019,
}


@dataclass
class ArmOutcome:
    """Single simulated post outcome."""

    pillar: str
    content_format: str
    slot: str
    save_rate_pct: float


def simulate_arm(
    rng: np.random.Generator,
    pillar: str,
    content_format: str,
    slot: str,
) -> ArmOutcome:
    """Sample a noisy save rate (%) from the hidden ground-truth distribution."""
    mean_rate = _TRUE_SAVE_RATE[(pillar, content_format, slot)]
    noisy = float(np.clip(rng.normal(loc=mean_rate, scale=0.004), 0.005, 0.12))
    return ArmOutcome(
        pillar=pillar,
        content_format=content_format,
        slot=slot,
        save_rate_pct=round(noisy * 100.0, 3),
    )


def run_optimizer_comparison(seeds: int = 20, rounds: int = 4) -> dict[str, dict[str, float]]:
    """Compare No Optimizer vs Rule-Based vs Thompson Sampling Bandit over seeds x rounds."""
    arms = [(p, f, s) for p in PILLARS for f in FORMATS for s in SLOTS]
    strategy_uplifts: dict[str, list[float]] = {
        "no_optimizer": [],
        "rule_based": [],
        "thompson_bandit": [],
    }

    for seed in range(seeds):
        for strategy in strategy_uplifts:
            rng = np.random.default_rng(1000 + seed)
            alpha = {a: 1.0 for a in arms}
            beta = {a: 25.0 for a in arms}
            round_means: list[float] = []

            for rnd in range(rounds):
                chosen: list[tuple[str, str, str]] = []
                if strategy == "no_optimizer" or rnd == 0:
                    idx = rng.integers(0, len(arms), size=7)
                    chosen = [arms[int(i)] for i in idx]
                elif strategy == "rule_based":
                    # Pick top observed arm for 75% of slots, explore 25%
                    best_arm = max(arms, key=lambda a: alpha[a] / (alpha[a] + beta[a]))
                    chosen = [best_arm] * 5 + [arms[int(rng.integers(0, len(arms)))] for _ in range(2)]
                else:
                    # Thompson sampling over pillar x format x time slot
                    for _ in range(7):
                        samples = {a: float(rng.beta(alpha[a], beta[a])) for a in arms}
                        chosen.append(max(arms, key=lambda a: samples[a]))

                outcomes = [simulate_arm(rng, p, f, s) for (p, f, s) in chosen]
                round_means.append(float(np.mean([o.save_rate_pct for o in outcomes])))

                for o in outcomes:
                    arm = (o.pillar, o.content_format, o.slot)
                    # Convert save_rate_pct into pseudo-Bernoulli success count per 100 reach
                    successes = max(0.0, o.save_rate_pct)
                    alpha[arm] += successes * 0.25
                    beta[arm] += max(0.0, 25.0 - successes * 0.25)

            uplift = ((round_means[-1] - round_means[0]) / max(round_means[0], 0.01)) * 100.0
            strategy_uplifts[strategy].append(uplift)

    summary: dict[str, dict[str, float]] = {}
    for strategy, vals in strategy_uplifts.items():
        arr = np.array(vals, dtype=float)
        mean = float(np.mean(arr))
        std = float(np.std(arr, ddof=1)) if len(arr) > 1 else 0.0
        ci95 = 1.96 * (std / np.sqrt(len(arr)))
        summary[strategy] = {
            "mean_uplift_pct": round(mean, 2),
            "std_pct": round(std, 2),
            "ci95_half_width_pct": round(float(ci95), 2),
        }
    return summary
