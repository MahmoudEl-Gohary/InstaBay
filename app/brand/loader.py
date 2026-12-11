"""Load and validate the Insta Bay brand identity from JSON."""

from __future__ import annotations

import json
from pathlib import Path

from app.schemas.brand import BrandIdentity


def load_brand_identity(brand_path: Path) -> BrandIdentity:
    """Load and validate a BrandIdentity JSON specification.

    Args:
        brand_path: Path to the brand JSON file.

    Returns:
        Validated BrandIdentity instance.

    Raises:
        FileNotFoundError: If the brand JSON file does not exist.
        ValueError: If JSON parsing or Pydantic validation fails.
    """
    if not brand_path.exists():
        raise FileNotFoundError(f"Brand identity file not found: {brand_path}")

    raw_text = brand_path.read_text(encoding="utf-8")
    payload = json.loads(raw_text)
    return BrandIdentity.model_validate(payload)
