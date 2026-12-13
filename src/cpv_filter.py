"""CPV code classification and tender exclusion filtering."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable

TARGET_CPV_CATEGORIES: dict[str, str] = {
    "43261000": "koparki",
    "43262000": "koparki",
    "43250000": "ladowarki",
    "43210000": "maszyny_ziemne",
    "43410000": "kruszarki_przesiewacze",
    "43411000": "kruszarki_przesiewacze",
    "34142000": "wozidla",
}

EXCLUSION_KEYWORDS: tuple[str, ...] = (
    "wynajem",
    "dzierżawa",
    "dzierzawa",
    "leasing",
    "używan",
    "uzywan",
    "części zamienn",
    "czesci zamienn",
    "serwis",
    "naprawa",
    "olej",
    "opony",
)


@dataclass(frozen=True)
class FilterResult:
    """Outcome of CPV and keyword eligibility checks."""

    accepted: bool
    category: str | None
    reason: str


def normalize_cpv(cpv_raw: str) -> str:
    """Extract the 8-digit CPV prefix from a code like '43261000-0'."""
    digits = re.sub(r"\D", "", cpv_raw or "")
    return digits[:8]


def evaluate_tender_row(
    title: str,
    cpv_codes: Iterable[str],
    description: str = "",
) -> FilterResult:
    """Determine whether a tender matches target machinery CPVs without exclusions."""
    combined_text = f"{title} {description}".lower()
    for kw in EXCLUSION_KEYWORDS:
        if kw in combined_text:
            return FilterResult(
                accepted=False,
                category=None,
                reason=f"Excluded by keyword: '{kw}'",
            )

    for raw_code in cpv_codes:
        prefix = normalize_cpv(raw_code)
        if prefix in TARGET_CPV_CATEGORIES:
            return FilterResult(
                accepted=True,
                category=TARGET_CPV_CATEGORIES[prefix],
                reason=f"Matched CPV {prefix}",
            )

    # Fallback keyword match for direct machinery titles without CPV
    if "kruszark" in combined_text or "przesiewacz" in combined_text:
        return FilterResult(True, "kruszarki_przesiewacze", "Matched mining keyword")
    if "kopark" in combined_text:
        return FilterResult(True, "koparki", "Matched excavator keyword")
    if "ładowark" in combined_text or "ladowark" in combined_text:
        return FilterResult(True, "ladowarki", "Matched loader keyword")

    return FilterResult(
        accepted=False,
        category=None,
        reason="No matching target CPV or machinery keyword",
    )
