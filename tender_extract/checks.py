"""Small consistency checks applied to every reported item."""

from __future__ import annotations

import re

_WORD_NUMS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
    "sixteen seventeen eighteen nineteen twenty".split())}
_SCALE = {"k": 1e3, "thousand": 1e3, "m": 1e6, "mil": 1e6, "mill": 1e6, "million": 1e6, "mn": 1e6,
          "bn": 1e9, "billion": 1e9}
_NUM_RE = re.compile(
    r"(?<![\w.])(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\s*(thousand|million|billion|mill|mil|mn|bn|k|m)?(?![\w])",
    re.IGNORECASE)


def numeric_values(text: str) -> set[float]:
    """All numbers in `text`; scaled amounts are recorded both raw and scaled ("£5m" -> 5, 5e6)."""
    vals: set[float] = set()
    for num, scale in _NUM_RE.findall(text):
        try:
            v = float(num.replace(",", ""))
        except ValueError:
            continue
        vals.add(v)
        if scale:
            vals.add(v * _SCALE[scale.lower()])
    for w in re.findall(r"[a-z]+", text.lower()):
        if w in _WORD_NUMS:
            vals.add(float(_WORD_NUMS[w]))
    return vals


def _primary_values(text: str) -> list[set[float]]:
    out = []
    for num, scale in _NUM_RE.findall(text):
        try:
            v = float(num.replace(",", ""))
        except ValueError:
            continue
        alts = {v}
        if scale:
            alts.add(v * _SCALE[scale.lower()])
        out.append(alts)
    return out


def numbers_missing_from_quote(requirement: str, quote: str) -> list[str]:
    """Numbers stated in the plain-English requirement that do not appear in the quote."""
    q = numeric_values(quote)
    missing = []
    for num, scale in _NUM_RE.findall(requirement):
        v = float(num.replace(",", ""))
        alts = {v} | ({v * _SCALE[scale.lower()]} if scale else set())
        if not alts & q:
            missing.append(f"{num}{(' ' + scale) if scale else ''}")
    return missing


def same_numbers(a: str, b: str) -> bool:
    def canon(t: str) -> set[float]:
        return {max(alts) for alts in _primary_values(t)}
    return canon(a) == canon(b)
