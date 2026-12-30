"""Conservative, verbatim claim candidate extraction for ingested publications."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal

_SPACE = re.compile(r"\s+")
_SENTENCE_BOUNDARY = re.compile(r"(?<=[.!?])\s+(?=[\w\"'“‘])")
_ABBREVIATION_END = re.compile(r"\b(?:u\.s|u\.k|e\.g|i\.e|mr|mrs|dr|prof|st)\.$", re.IGNORECASE)
_EXPLICIT_SPEAKER = re.compile(
    r"^\s*(?:according to\s+(?P<according>[^,:]{2,120}),|"
    r"(?P<speaker>[A-Z][\w’'.-]*(?:\s+[A-Z][\w’'.-]*){0,7})\s+"
    r"(?:said|stated|announced|reported|confirmed|denied)\b)",
    re.IGNORECASE,
)
_STRUCTURED_ASSERTION = re.compile(
    r"^\s*(?P<subject>[\w][\w .:/-]{1,100}?)\s+"
    r"(?:for|in)\s+(?P<period>\d{4}-\d{2}(?:-\d{2})?)\s+"
    r"(?:was|is|equals|=|:)\s*"
    r"(?P<value>[+-]?\d+(?:\.\d+)?\s*(?:%|bp|bps|basis points)?)\s*[.!]?\s*$",
    re.IGNORECASE,
)
_ACTION_ASSERTION = re.compile(
    r"^\s*(?P<actor>[A-Z][\w’'.&-]*(?:\s+[A-Z][\w’'.&-]*){0,5})\s+"
    r"(?P<action>cut|cuts|raise|raises|raised|lower|lowers|lowered|increase|increases|"
    r"increased|decrease|decreases|decreased|impose|imposes|imposed|announce|announces|"
    r"announced|approve|approves|approved|reject|rejects|rejected|sign|signs|signed|"
    r"launch|launches|launched|attack|attacks|attacked|invade|invades|invaded|"
    r"halt|halts|halted|suspend|suspends|suspended|keep|keeps|kept)\s+"
    r"(?P<target>(?:sanctions?|tariffs?)\s+on\s+(?:the United States|United States|"
    r"United Kingdom|China|Russia|Ukraine|Iran|Israel|Palestine|Taiwan|North Korea|"
    r"South Korea|Japan|France|Germany)|interest rates|policy rates|rates|sanctions|"
    r"tariffs|oil production|exports|imports|ceasefire|treaty|budget|prices|production|"
    r"taxes|restrictions|troops|forces|agreement|the United States|United States|"
    r"United Kingdom|China|Russia|Ukraine|Iran|Israel|Palestine|Taiwan|North Korea|"
    r"South Korea|Japan|France|Germany)\b",
    re.IGNORECASE,
)
_QUANTITY = re.compile(
    r"(?<!\w)(?P<number>[+-]?\d[\d,]*(?:\.\d+)?)\s*"
    r"(?P<unit>%|percent(?:age)?|basis points?|bps?|bp|million|billion|trillion|"
    r"jobs?|barrels?|tonnes?|tons?|people|deaths?|casualties|degrees?\s+celsius|°c)"
    r"(?=$|[\s,.!?;:)])",
    re.IGNORECASE,
)
_PERIOD = re.compile(
    r"\b(?:\d{4}-\d{2}(?:-\d{2})?|"
    r"(?:January|February|March|April|May|June|July|August|September|October|November|"
    r"December)\s+\d{4}|\d{4})\b",
    re.IGNORECASE,
)
_PLACE = re.compile(
    r"\b(?:in|at|near|from|to)\s+(?P<place>the United States|United States|U\.S\.|"
    r"United Kingdom|U\.K\.|Euro area|China|Russia|Ukraine|Iran|Israel|Palestine|"
    r"Taiwan|North Korea|South Korea|Japan|France|Germany|Brussels|Washington(?:, D\.C\.)?|"
    r"Moscow|Kyiv|Beijing|Jerusalem|Gaza|Tehran)(?=$|[,\s.!?])",
    re.IGNORECASE,
)
AttributionRole = Literal["PUBLISHER_REPORT", "EXPLICIT_SPEAKER", "EXPLICIT_SOURCE"]
ExplicitAttributionRole = Literal["EXPLICIT_SPEAKER", "EXPLICIT_SOURCE"]


@dataclass(frozen=True, slots=True)
class ClaimCandidate:
    """A verbatim text span plus only deterministic attribution/number fields."""

    text: str
    text_hash: str
    extraction_method: Literal["VERBATIM_HEADLINE", "VERBATIM_SUMMARY_SENTENCE"]
    attribution_role: AttributionRole
    attributed_actor_text: str | None = None
    attributed_actor_role: str | None = None
    structured_subject: str | None = None
    structured_period: str | None = None
    structured_value: str | None = None
    structured_actor: str | None = None
    structured_action: str | None = None
    structured_target: str | None = None
    structured_place: str | None = None
    quantity_text: str | None = None
    unit_text: str | None = None
    period_text: str | None = None
    extraction_confidence: Decimal = Decimal("0.5000")


def extract_claim_candidates(headline: str, summary: str | None) -> tuple[ClaimCandidate, ...]:
    """Keep exact headline/summary spans; never paraphrase or infer a missing subject."""
    candidates: list[ClaimCandidate] = []
    seen: set[str] = set()
    parts: list[tuple[str, Literal["VERBATIM_HEADLINE", "VERBATIM_SUMMARY_SENTENCE"]]] = []
    normalized_headline = _clean_span(headline)
    if normalized_headline:
        parts.append((normalized_headline, "VERBATIM_HEADLINE"))
    if summary:
        normalized_summary = _clean_span(summary)
        parts.extend(
            (sentence, "VERBATIM_SUMMARY_SENTENCE")
            for sentence in _split_summary(normalized_summary)
        )

    for text, method in parts:
        normalized = _normalize_claim(text)
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()
        attribution = _explicit_attribution(text)
        structured = _structured_assertion(text)
        action = _action_assertion(text)
        quantity = next(_QUANTITY.finditer(text), None)
        period_match = _PERIOD.search(text)
        place_match = _PLACE.search(text)
        quantity_text = quantity.group(0).strip() if quantity is not None else None
        unit_text = quantity.group("unit").strip() if quantity is not None else None
        if structured is not None:
            quantity_text = structured[2]
            unit_match = _QUANTITY.search(structured[2])
            unit_text = unit_match.group("unit") if unit_match is not None else None
        confidence = (
            Decimal("0.9500")
            if structured is not None
            else Decimal("0.9000")
            if action is not None
            else Decimal("0.7500")
            if attribution is not None
            else Decimal("0.5500")
        )
        candidates.append(
            ClaimCandidate(
                text=text,
                text_hash=digest,
                extraction_method=method,
                attribution_role=attribution[0] if attribution is not None else "PUBLISHER_REPORT",
                attributed_actor_text=attribution[1] if attribution is not None else None,
                attributed_actor_role=attribution[2] if attribution is not None else None,
                structured_subject=structured[0] if structured is not None else None,
                structured_period=structured[1] if structured is not None else None,
                structured_value=structured[2] if structured is not None else None,
                structured_actor=action[0] if action is not None else None,
                structured_action=action[1] if action is not None else None,
                structured_target=action[2] if action is not None else None,
                structured_place=(
                    _clean_span(place_match.group("place")) if place_match is not None else None
                ),
                quantity_text=quantity_text,
                unit_text=unit_text,
                period_text=(
                    _clean_span(period_match.group(0)) if period_match is not None else None
                ),
                extraction_confidence=confidence,
            )
        )
    return tuple(candidates)


def _clean_span(value: str) -> str:
    # Keep source spelling and internal spacing; only discard separator whitespace.
    return value.strip()


def _split_summary(value: str) -> tuple[str, ...]:
    if not value:
        return ()
    # A summary without a dependable sentence boundary remains one exact span.
    parts = [_clean_span(item) for item in _SENTENCE_BOUNDARY.split(value)]
    sentences: list[str] = []
    for part in parts:
        if sentences and _ABBREVIATION_END.search(sentences[-1]):
            sentences[-1] = f"{sentences[-1]} {part}"
        elif part:
            sentences.append(part)
    return tuple(sentences)


def _normalize_claim(value: str) -> str:
    folded = unicodedata.normalize("NFKC", value).casefold()
    folded = re.sub(r"[^\w\s]", " ", folded, flags=re.UNICODE)
    return _SPACE.sub(" ", folded).strip()


def _explicit_attribution(text: str) -> tuple[ExplicitAttributionRole, str, str] | None:
    match = _EXPLICIT_SPEAKER.match(text)
    if match is None:
        return None
    according = match.group("according")
    speaker = match.group("speaker")
    value = according or speaker
    if not value:
        return None
    if according is not None:
        return "EXPLICIT_SOURCE", _clean_span(value), "ATTRIBUTED_SOURCE"
    return "EXPLICIT_SPEAKER", _clean_span(value), "SPEAKER"


def _structured_assertion(text: str) -> tuple[str, str, str] | None:
    """Parse an explicitly period-qualified numeric form, not free prose generally."""
    match = _STRUCTURED_ASSERTION.match(text)
    if match is None:
        return None
    subject = _clean_span(match.group("subject"))
    period = match.group("period")
    value = _clean_span(match.group("value"))
    if not subject or not period or not value:
        return None
    try:
        date.fromisoformat(period if len(period) == 10 else f"{period}-01")
    except ValueError:
        return None
    return subject, period, value


def _action_assertion(text: str) -> tuple[str, str, str] | None:
    """Extract only a small, explicit actor-verb-object pattern from a literal span."""
    match = _ACTION_ASSERTION.match(text)
    if match is None:
        return None
    actor = _clean_span(match.group("actor"))
    action = _clean_span(match.group("action"))
    target = _clean_span(match.group("target"))
    if not actor or not action or not target:
        return None
    return actor, action, target
