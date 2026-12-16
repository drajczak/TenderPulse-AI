"""CPV code classification and tender exclusion filtering."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from unidecode import unidecode

TARGET_CPV_CATEGORIES: dict[str, str] = {
    "43261000": "koparki",
    "43262000": "koparki",
    "43250000": "ladowarki",
    "43210000": "maszyny_ziemne",
    "43410000": "kruszarki_przesiewacze",
    "43411000": "kruszarki_przesiewacze",
    "34142000": "wozidla",
}

CONTEXTUAL_ALLOW_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bnapraw\w*\s+gwarancyjn\w*\b"),
    re.compile(r"\bprzeglad\w*(?:\s+\w+){0,2}\s+(?:w\s+okresie\s+)?gwarancj\w*\b"),
    re.compile(r"\buslug\w*\s+serwisow\w*\s+w\s+okresie\s+gwarancj\w*\b"),
    re.compile(r"\bw\s+okresie\s+gwarancj\w*\b"),
    re.compile(r"\bserwis\w*\s+gwarancyjn\w*\b"),
    re.compile(r"\bgwarancj\w*\s+serwisow\w*\b"),
    re.compile(r"\b(?:wraz\s+)?z\s+serwisem\b"),
)

EXCLUSION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("wynajem", re.compile(r"\bwynajem\b")),
    ("najem", re.compile(r"\bnajem\b")),
    ("dzierzaw\\w*", re.compile(r"\bdzierzaw\w*\b")),
    ("uzywan\\w*", re.compile(r"\buzywan\w*\b")),
    ("czesci zamienn\\w*", re.compile(r"\bczesci\s+zamienn\w*\b")),
    ("napraw\\w*", re.compile(r"\bnapraw\w*\b")),
    ("uslug\\w* serwisow\\w*", re.compile(r"\buslug\w*\s+serwisow\w*\b")),
    ("serwisowani\\w*", re.compile(r"\bserwisowani\w*\b")),
    ("swiadczeni\\w* uslug serwis\\w*", re.compile(r"\bswiadczeni\w*\s+uslug\s+serwis\w*\b")),
    ("przeglad\\w* (okresow|techniczn)\\w*", re.compile(r"\bprzeglad\w*\s+(?:okresow|techniczn)\w*\b")),
    ("olej\\w*", re.compile(r"\bolej\w*\b")),
    ("opon\\w*", re.compile(r"\bopon\w*\b")),
)

LEASING_PATTERN: re.Pattern[str] = re.compile(r"\bleasing\w*\b")


@dataclass(frozen=True)
class FilterResult:
    """Outcome of CPV and keyword eligibility checks."""

    accepted: bool
    category: str | None
    reason: str
    flags: tuple[str, ...] = ()


def normalize_cpv(cpv_raw: str) -> str:
    """Extract the 8-digit CPV prefix from a code like '43261000-0'."""
    digits = re.sub(r"\D", "", cpv_raw or "")
    return digits[:8]


def _strip_contextual_exceptions(norm_text: str) -> str:
    cleaned = norm_text
    for pattern in CONTEXTUAL_ALLOW_PATTERNS:
        cleaned = pattern.sub(" ", cleaned)
    return cleaned


def find_exclusion_reason(text: str) -> str | None:
    """Return matching exclusion pattern label, or None if text is eligible."""
    norm = _strip_contextual_exceptions(unidecode(text or "").lower())
    for label, pattern in EXCLUSION_PATTERNS:
        if pattern.search(norm):
            return label
    return None


find_exclusion = find_exclusion_reason


def detect_cpv_flags(text: str) -> tuple[str, ...]:
    """Detect non-excluding commercial flags (e.g. LEASING)."""
    norm = unidecode(text or "").lower()
    flags: list[str] = []
    if LEASING_PATTERN.search(norm):
        flags.append("LEASING")
    return tuple(flags)


def evaluate_tender_row(
    title: str,
    cpv_codes: Iterable[str],
    description: str = "",
) -> FilterResult:
    """Determine whether a tender matches target machinery CPVs without exclusions."""
    combined_raw = f"{title} {description}"
    norm = unidecode(combined_raw).lower()
    flags = detect_cpv_flags(combined_raw)

    matched_excl = find_exclusion_reason(combined_raw)
    if matched_excl:
        return FilterResult(
            accepted=False,
            category=None,
            reason=f"Excluded by pattern: '{matched_excl}'",
            flags=flags,
        )

    for raw_code in cpv_codes:
        prefix = normalize_cpv(raw_code)
        if prefix in TARGET_CPV_CATEGORIES:
            return FilterResult(
                accepted=True,
                category=TARGET_CPV_CATEGORIES[prefix],
                reason=f"Matched CPV {prefix}",
                flags=flags,
            )

    # Fallback keyword match for direct machinery titles without CPV
    if "kruszark" in norm or "przesiewacz" in norm:
        return FilterResult(True, "kruszarki_przesiewacze", "Matched mining keyword", flags=flags)
    if "kopark" in norm:
        return FilterResult(True, "koparki", "Matched excavator keyword", flags=flags)
    if "ladowark" in norm:
        return FilterResult(True, "ladowarki", "Matched loader keyword", flags=flags)

    return FilterResult(
        accepted=False,
        category=None,
        reason="No matching target CPV or machinery keyword",
        flags=flags,
    )
