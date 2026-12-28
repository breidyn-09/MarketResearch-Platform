"""Provenance-based event verification that preserves factual conflicts."""

from __future__ import annotations

import re
from collections import Counter
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Literal, cast

from pydantic import AnyHttpUrl, Field, JsonValue, model_validator

from marketresearch.agents.base import AgentContext
from marketresearch.config.settings import VerificationConfig, load_app_config
from marketresearch.schemas.agents import AgentResult
from marketresearch.schemas.common import (
    AgentStatus,
    ContractModel,
    EvidenceRef,
    PositiveId,
    Probability,
    Text,
    UtcDatetime,
)
from marketresearch.schemas.events import (
    ClaimVerificationItem,
    ClaimVerificationStatus,
    GeopoliticalEvent,
    NewsEvent,
    VerificationItem,
    VerificationResult,
    VerificationStatus,
)

VERIFICATION_VERSION = "1.1.0"
OriginMethod = Literal[
    "UNRESOLVED",
    "EXPLICIT_ORIGINAL_URL",
    "EXPLICIT_CANONICAL_URL",
    "OFFICIAL_FEED_ITEM",
]
_SPACE_PATTERN = re.compile(r"\s+")
_ALLOWED_FACTS = frozenset(
    {
        "actor",
        "actor_1",
        "actor_2",
        "amount",
        "date",
        "decision",
        "number",
        "release_date",
        "status",
        "value",
    }
)
_STATUS_ORDER: tuple[VerificationStatus, ...] = (
    "VERIFIED",
    "CONFLICTING",
    "UNVERIFIED",
    "OUTDATED",
)


class VerificationSourceSnapshot(ContractModel):
    """Cutoff-qualified source metadata and normalized factual assertions."""

    event_id: PositiveId
    source_id: PositiveId
    known_time_utc: UtcDatetime
    metadata_known_time_utc: UtcDatetime | None = None
    source_type: Text = "UNKNOWN"
    is_primary: bool = False
    independence_group: Text | None = None
    origin_url: str | None = None
    origin_method: OriginMethod = "UNRESOLVED"
    copy_of_event_source_id: PositiveId | None = None
    claims: dict[Text, Text] = Field(default_factory=dict)


class VerificationClaimSnapshot(ContractModel):
    """Persisted verbatim claim plus cutoff-visible source independence metadata."""

    claim_id: PositiveId
    event_id: PositiveId
    event_source_id: PositiveId
    source_id: PositiveId
    source_name: Text | None = None
    source_url: Text | None = None
    original_source_url: str | None = None
    origin_method: OriginMethod = "UNRESOLVED"
    claim_text: Text
    known_time_utc: UtcDatetime
    published_time_utc: UtcDatetime | None = None
    available_time_utc: UtcDatetime
    observed_time_utc: UtcDatetime
    extracted_time_utc: UtcDatetime
    attribution_role: Text
    attributed_actor_text: str | None = None
    attributed_actor_role: str | None = None
    structured_actor: str | None = None
    structured_action: str | None = None
    structured_target: str | None = None
    structured_place: str | None = None
    quantity_text: str | None = None
    unit_text: str | None = None
    period_text: str | None = None
    extraction_confidence: Probability | None = None
    structured_subject: str | None = None
    structured_period: str | None = None
    structured_value: str | None = None
    independence_group: str | None = None
    copy_of_event_source_id: PositiveId | None = None

    @model_validator(mode="after")
    def check_claim_snapshot(self) -> VerificationClaimSnapshot:
        if self.known_time_utc < max(
            self.available_time_utc,
            self.observed_time_utc,
            self.extracted_time_utc,
        ):
            raise ValueError("claim snapshot is known before availability or extraction")
        if self.published_time_utc is not None and self.published_time_utc > self.known_time_utc:
            raise ValueError("claim snapshot is known before publication")
        if (self.attributed_actor_text is None) != (self.attributed_actor_role is None):
            raise ValueError("claim actor text and role must both be set or both be empty")
        structured = (
            self.structured_subject,
            self.structured_period,
            self.structured_value,
        )
        if any(value is None for value in structured) and any(
            value is not None for value in structured
        ):
            raise ValueError("structured claim subject, period, and value must be complete")
        return self


class VerificationAgent:
    """Apply the plan's source-count, conflict, and staleness rules per event."""

    name = "Verification"
    version = VERIFICATION_VERSION
    stage = 20

    def __init__(self, config: VerificationConfig | None = None) -> None:
        self.config = config if config is not None else load_app_config().verification

    def analyze(self, context: AgentContext) -> AgentResult:
        events: dict[int, NewsEvent | GeopoliticalEvent] = {}
        dependency_errors: list[str] = []
        dependency_incomplete = False
        upstream_evidence: dict[tuple[str, int], EvidenceRef] = {}
        for name, model in (
            ("News", NewsEvent),
            ("Geopolitical", GeopoliticalEvent),
        ):
            result = context.result_for(name)
            if result is None or result.status == "FAILED":
                dependency_errors.append(f"{name} output is unavailable")
                continue
            dependency_incomplete = dependency_incomplete or result.status != "OK"
            raw_events = result.data.get("events", ())
            if not isinstance(raw_events, (list, tuple)):
                dependency_errors.append(f"{name} output has no event list")
                continue
            for raw_event in raw_events:
                if not isinstance(raw_event, dict):
                    continue
                event = model.model_validate(raw_event)
                if (
                    event.known_time_utc <= context.as_of_utc
                    and event.discovered_at_utc <= context.as_of_utc
                ):
                    events[event.event_id] = event
            for reference in result.evidence:
                upstream_evidence[reference.identity] = reference

        raw_sources = context.data.get("verification_sources", ())
        if not isinstance(raw_sources, (list, tuple)) or any(
            not isinstance(item, VerificationSourceSnapshot) for item in raw_sources
        ):
            raise ValueError("verification_sources must contain VerificationSourceSnapshot records")
        provided_sources: dict[tuple[int, int], VerificationSourceSnapshot] = {
            (item.event_id, item.source_id): item
            for item in raw_sources
            if isinstance(item, VerificationSourceSnapshot)
        }
        raw_claims = context.data.get("verification_claims", ())
        if not isinstance(raw_claims, (list, tuple)) or any(
            not isinstance(item, VerificationClaimSnapshot) for item in raw_claims
        ):
            raise ValueError("verification_claims must contain VerificationClaimSnapshot records")
        visible_claim_snapshots = tuple(
            item
            for item in raw_claims
            if isinstance(item, VerificationClaimSnapshot)
            and item.event_id in events
            and item.known_time_utc <= context.as_of_utc
            and item.available_time_utc <= context.as_of_utc
            and item.observed_time_utc <= context.as_of_utc
            and item.extracted_time_utc <= context.as_of_utc
        )
        latest_claims: dict[tuple[int, str], VerificationClaimSnapshot] = {}
        for item in visible_claim_snapshots:
            key = (item.event_source_id, _normalize_claim_text(item.claim_text))
            previous = latest_claims.get(key)
            if previous is None or (item.extracted_time_utc, item.claim_id) > (
                previous.extracted_time_utc,
                previous.claim_id,
            ):
                latest_claims[key] = item
        claim_snapshots = tuple(
            sorted(latest_claims.values(), key=lambda item: (item.event_id, item.claim_id))
        )

        economic_result = context.result_for("Economic")
        if economic_result is None or economic_result.status == "FAILED":
            dependency_errors.append("Economic output is unavailable")
        elif economic_result.status != "OK":
            dependency_incomplete = True
        economic_baselines = _economic_baselines(economic_result)
        economic_units = _economic_baseline_units(economic_result)
        economic_evidence = (
            tuple(
                reference
                for reference in economic_result.evidence
                if reference.known_time_utc <= context.as_of_utc
            )
            if economic_result is not None
            else ()
        )
        used_economic_baselines: set[str] = set()
        claim_assessments, claim_baselines = _assess_claims(
            claim_snapshots,
            economic_baselines,
            economic_units,
            economic_evidence,
            context.as_of_utc,
        )
        used_economic_baselines.update(claim_baselines)
        items: list[VerificationItem] = []
        details: list[dict[str, JsonValue]] = []
        for event_id, event in sorted(events.items()):
            event_sources = _source_records(event, provided_sources, context)
            usable_sources = tuple(
                source for source in event_sources if source.known_time_utc <= context.as_of_utc
            )
            independent = tuple(
                source for source in usable_sources if source.copy_of_event_source_id is None
            )
            groups = {
                source.independence_group
                for source in independent
                if source.independence_group is not None
                and source.origin_method in {"EXPLICIT_ORIGINAL_URL", "EXPLICIT_CANONICAL_URL"}
            }
            primary_present = any(
                source.copy_of_event_source_id is None
                and source.metadata_known_time_utc is not None
                and source.metadata_known_time_utc <= context.as_of_utc
                and (source.is_primary or source.source_type.upper() == "OFFICIAL")
                for source in usable_sources
            )
            contradictions, matched_economic = _find_conflicts(
                independent,
                economic_baselines,
            )
            used_economic_baselines.update(matched_economic)
            stale_hours = (
                self.config.geopolitical_max_age_hours
                if isinstance(event, GeopoliticalEvent)
                else self.config.news_max_age_hours
            )
            reference_time = (
                event.published_time_utc or event.event_time_utc or event.known_time_utc
            )
            age = max(0.0, (context.as_of_utc - reference_time).total_seconds() / 3600)
            is_outdated = age > stale_hours
            reasons: list[str] = []
            if contradictions:
                verification_status: VerificationStatus = "CONFLICTING"
                reasons.append(
                    "cutoff-visible source assertions disagree on a factual field; the "
                    "lineage does not establish independent reporting"
                )
                if matched_economic:
                    reasons.append(
                        "a source assertion also disagrees with cutoff-safe economic data"
                    )
                if is_outdated:
                    reasons.append(f"event age {age:.1f} hours exceeds {stale_hours} hours")
            elif is_outdated:
                verification_status = "OUTDATED"
                reasons.append(f"event age {age:.1f} hours exceeds {stale_hours} hours")
            elif primary_present:
                verification_status = "VERIFIED"
                reasons.append("a cutoff-visible primary or official source is present")
            else:
                verification_status = "UNVERIFIED"
                reasons.append(
                    "no cutoff-visible primary source is present; different domains or publisher "
                    "groups do not establish independent origins"
                )
            if not event_sources:
                reasons.append("no cutoff-visible source records were supplied")
            items.append(
                VerificationItem(
                    event_id=event_id,
                    status=verification_status,
                    independent_source_count=0,
                    primary_source_present=primary_present,
                    contradictions=contradictions,
                    reasons=tuple(reasons),
                )
            )
            details.append(
                {
                    "event_id": event_id,
                    "age_hours": age,
                    "validity_hours": stale_hours,
                    "source_count": len(usable_sources),
                    "explicit_origin_groups": len(groups),
                    "independent_groups": 0,
                    "claims_compared": sum(len(source.claims) for source in independent),
                    "economic_baselines_checked": cast(list[JsonValue], sorted(matched_economic)),
                }
            )

        counts_by_status = Counter(item.status for item in items)
        verification = VerificationResult(
            items=tuple(items),
            counts={status: counts_by_status.get(status, 0) for status in _STATUS_ORDER},
            claims=claim_assessments,
            claim_counts={
                status: sum(item.status == status for item in claim_assessments)
                for status in (
                    "MATCH",
                    "COMPATIBLE",
                    "CORROBORATED",
                    "CONTRADICTED",
                    "UNVERIFIED",
                    "INSUFFICIENT_EVIDENCE",
                )
            },
        )
        evidence = dict(upstream_evidence)
        for claim in claim_snapshots:
            evidence[("claim", claim.claim_id)] = EvidenceRef(
                kind="claim",
                id=claim.claim_id,
                known_time_utc=claim.known_time_utc,
                role="verbatim extracted claim",
            )
        if used_economic_baselines and economic_result is not None:
            for reference in economic_evidence:
                evidence[reference.identity] = reference
        events_without_claims = {
            event_id
            for event_id in events
            if not any(item.event_id == event_id for item in claim_snapshots)
        }
        status: AgentStatus = (
            "PARTIAL"
            if dependency_errors or dependency_incomplete or not events or events_without_claims
            else "OK"
        )
        errors = list(dependency_errors)
        if not events:
            errors.append("no News or Geopolitical event is available to verify")
        if events_without_claims:
            errors.append(
                f"{len(events_without_claims)} event(s) have no persisted extracted claim; "
                "older events are not backfilled"
            )
        return AgentResult(
            agent_name=self.name,
            agent_version=self.version,
            status=status,
            as_of_utc=context.as_of_utc,
            observation=(
                f"{len(items)} event(s) checked: "
                f"verified={verification.counts['VERIFIED']}, "
                f"conflicting={verification.counts['CONFLICTING']}, "
                f"unverified={verification.counts['UNVERIFIED']}, "
                f"outdated={verification.counts['OUTDATED']}; "
                f"claims={len(claim_assessments)} "
                f"(matched={verification.claim_counts['MATCH']}, "
                f"compatible={verification.claim_counts['COMPATIBLE']}, "
                f"contradicted={verification.claim_counts['CONTRADICTED']}, "
                f"unverified={verification.claim_counts['UNVERIFIED']}, "
                f"insufficient={verification.claim_counts['INSUFFICIENT_EVIDENCE']})."
            ),
            interpretation=(
                "Event VERIFIED describes that a cutoff-visible primary source was present, "
                "not that every claim was proven. Claim MATCH records a textual or structured "
                "agreement, COMPATIBLE records non-conflicting partial structure, and neither "
                "proves truth. Publisher domains and repeated text do not establish independent "
                "origins. Claims without a safe comparison remain insufficient or unverified."
            ),
            confidence=1.0 if events else 0.0,
            data={
                "verification": verification.model_dump(mode="json"),
                "event_details": cast(list[JsonValue], details),
                "version": self.version,
            },
            evidence=tuple(sorted(evidence.values(), key=lambda item: (item.kind, item.id))),
            errors=tuple(errors),
        )


def _source_records(
    event: NewsEvent | GeopoliticalEvent,
    provided: dict[tuple[int, int], VerificationSourceSnapshot],
    context: AgentContext,
) -> tuple[VerificationSourceSnapshot, ...]:
    records: dict[int, VerificationSourceSnapshot] = {}
    for source in event.sources:
        key = (event.event_id, source.source_id)
        supplied = provided.get(key)
        if supplied is not None:
            if supplied.known_time_utc > context.as_of_utc:
                continue
            metadata_visible = (
                supplied.metadata_known_time_utc is not None
                and supplied.metadata_known_time_utc <= context.as_of_utc
            )
            records[source.source_id] = supplied.model_copy(
                update={
                    "is_primary": supplied.is_primary if metadata_visible else False,
                    "source_type": supplied.source_type if metadata_visible else "UNKNOWN",
                    "origin_url": supplied.origin_url if metadata_visible else None,
                    "origin_method": supplied.origin_method if metadata_visible else "UNRESOLVED",
                }
            )
            continue
        records[source.source_id] = VerificationSourceSnapshot(
            event_id=event.event_id,
            source_id=source.source_id,
            known_time_utc=event.known_time_utc,
            independence_group=source.independence_group,
            origin_url=(str(source.origin_url) if source.origin_url is not None else None),
            origin_method=source.origin_method,
            copy_of_event_source_id=source.copy_of_event_source_id,
        )
    return tuple(records[key] for key in sorted(records))


def _assess_claims(
    claims: tuple[VerificationClaimSnapshot, ...],
    economic_baselines: dict[str, str],
    economic_units: dict[str, str | None],
    economic_evidence: tuple[EvidenceRef, ...],
    analysis_time_utc: UtcDatetime,
) -> tuple[tuple[ClaimVerificationItem, ...], set[str]]:
    """Compare literal and conservatively structured spans without inferring truth."""
    assessments: list[ClaimVerificationItem] = []
    matched_baselines: set[str] = set()
    claims_by_exact: dict[tuple[int, str], list[VerificationClaimSnapshot]] = {}
    claims_by_structured: dict[str, list[VerificationClaimSnapshot]] = {}
    claims_by_action: dict[str, list[VerificationClaimSnapshot]] = {}
    for claim in claims:
        exact = _normalize_claim_text(claim.claim_text)
        claims_by_exact.setdefault((claim.event_id, exact), []).append(claim)
        key = _structured_claim_key(claim)
        value = _structured_claim_value(claim)
        if key is not None and value is not None:
            claims_by_structured.setdefault(key, []).append(claim)
        action_key = _action_claim_key(claim)
        if action_key is not None:
            claims_by_action.setdefault(action_key, []).append(claim)

    for claim in sorted(claims, key=lambda item: (item.event_id, item.claim_id)):
        exact = _normalize_claim_text(claim.claim_text)
        exact_matches = [
            item
            for item in claims_by_exact[(claim.event_id, exact)]
            if item.claim_id != claim.claim_id
        ]
        structured_key = _structured_claim_key(claim)
        structured_value = _structured_claim_value(claim)
        structured_matches = [
            item
            for item in claims_by_structured.get(structured_key, [])
            if item.claim_id != claim.claim_id
        ] if structured_key is not None else []
        action_key = _action_claim_key(claim)
        action_matches = [
            item
            for item in claims_by_action.get(action_key, [])
            if item.claim_id != claim.claim_id and _action_details_compatible(claim, item)
        ] if action_key is not None else []
        key_baseline = (
            _normalize_field(
                "economic:"
                f"{claim.structured_subject}:{_canonical_claim_period(claim.structured_period)}"
            )
            if claim.structured_subject is not None and claim.structured_period is not None
            else None
        )
        baseline = economic_baselines.get(key_baseline) if key_baseline is not None else None
        baseline_value = _normalize_numeric_value(baseline) if baseline is not None else None
        baseline_unit = economic_units.get(key_baseline) if key_baseline is not None else None

        compared: list[VerificationClaimSnapshot] = []
        evidence: list[EvidenceRef] = [
            EvidenceRef(
                kind="claim",
                id=claim.claim_id,
                known_time_utc=claim.known_time_utc,
                role="claim under assessment",
            )
        ]
        reasons: list[str] = []
        basis: list[str] = []
        status: ClaimVerificationStatus
        source_count = 0

        if structured_key is not None and structured_value is not None:
            comparable = [
                item for item in structured_matches
                if _same_unit_value(item.structured_value, claim.structured_value) is not None
            ]
            compared = comparable
            other_values = {
                item.structured_value for item in comparable
                if _same_unit_value(item.structured_value, claim.structured_value) is False
            }
            basis.append(f"structured assertion {structured_key}")
            if other_values:
                status = "CONTRADICTED"
                reasons.append(
                    "cutoff-visible claims give different values with comparable units for the "
                    "same explicit subject and period; origin independence is unresolved"
                )
            elif baseline_value is not None:
                same_value = _same_structured_value(
                    structured_value,
                    baseline_value,
                    baseline_unit,
                )
                if same_value is True:
                    matched_baselines.add(key_baseline or structured_key)
                    status = "MATCH"
                    reasons.append(
                        "the assertion matches a cutoff-safe structured economic observation; "
                        "the match is evidence, not proof"
                    )
                elif same_value is False:
                    matched_baselines.add(key_baseline or structured_key)
                    status = "CONTRADICTED"
                    reasons.append(
                        "the assertion differs from the cutoff-safe structured economic observation"
                    )
                else:
                    status = "INSUFFICIENT_EVIDENCE"
                    reasons.append(
                        "an economic value is available, but its unit metadata is not "
                        "comparable to the claim, so it was not used as evidence"
                    )
            elif comparable:
                status = "MATCH"
                reasons.append(
                    "another cutoff-visible claim reports the same explicit value and unit; "
                    "publication lineage is unresolved and agreement is not proof"
                )
            else:
                status = "UNVERIFIED"
                reasons.append(
                    "the explicit subject and period are available, but there is no comparable "
                    "cutoff-safe baseline or claim"
                )
            if baseline_value is not None and baseline_unit is not None and status in {
                "MATCH", "CONTRADICTED"
            }:
                evidence.extend(economic_evidence)
        elif action_key is not None:
            compared = action_matches
            if action_matches:
                quantity_conflicts = [
                    item for item in action_matches
                    if _quantity_conflict(claim, item)
                ]
                if quantity_conflicts:
                    status = "CONTRADICTED"
                    compared = quantity_conflicts
                    reasons.append(
                        "explicit actor, action, target, period and unit align, but quantity "
                        "values differ; origin independence remains unresolved"
                    )
                elif all(_action_structure_equal(claim, item) for item in action_matches):
                    status = "MATCH"
                    reasons.append(
                        "the structured actor, action and target match another claim; "
                        "this does not establish factual truth"
                    )
                else:
                    status = "COMPATIBLE"
                    reasons.append(
                        "the structured claims share actor, action and target without a "
                        "comparable contradiction; some details are missing"
                    )
                basis.append("structured actor/action/target comparison")
            else:
                status = "UNVERIFIED"
                basis.append("structured actor/action/target without a comparable claim")
                reasons.append("no cutoff-visible claim provides a comparable relation")
        else:
            compared = exact_matches
            if exact_matches:
                status = "MATCH"
                basis.append("normalized literal excerpt match")
                reasons.append(
                    "the excerpt appears in another publication; shared origin and independent "
                    "reporting are unresolved, so repetition is not confirmation"
                )
            else:
                status = "INSUFFICIENT_EVIDENCE"
                basis.append("unstructured publication excerpt")
                reasons.append(
                    "the excerpt has no safely comparable structure or cutoff-visible comparison"
                )

        evidence.extend(
            EvidenceRef(
                kind="claim",
                id=item.claim_id,
                known_time_utc=item.known_time_utc,
                role="compared claim",
            )
            for item in compared
        )

        assessments.append(
            ClaimVerificationItem(
                claim_id=claim.claim_id,
                event_id=claim.event_id,
                event_source_id=claim.event_source_id,
                source_id=claim.source_id,
                source_name=claim.source_name,
                source_url=cast(AnyHttpUrl | None, claim.source_url),
                original_source_url=cast(AnyHttpUrl | None, claim.original_source_url),
                origin_method=claim.origin_method,
                claim_text=claim.claim_text,
                attribution_role=claim.attribution_role,
                attributed_actor_text=claim.attributed_actor_text,
                attributed_actor_role=claim.attributed_actor_role,
                structured_actor=claim.structured_actor,
                structured_action=claim.structured_action,
                structured_target=claim.structured_target,
                structured_place=claim.structured_place,
                quantity_text=claim.quantity_text,
                unit_text=claim.unit_text,
                period_text=claim.period_text,
                extraction_confidence=claim.extraction_confidence,
                independence_group=claim.independence_group,
                copy_of_event_source_id=claim.copy_of_event_source_id,
                published_time_utc=claim.published_time_utc,
                known_time_utc=claim.known_time_utc,
                available_time_utc=claim.available_time_utc,
                observed_time_utc=claim.observed_time_utc,
                extracted_time_utc=claim.extracted_time_utc,
                analysis_time_utc=analysis_time_utc,
                status=status,
                independent_source_count=source_count,
                comparison_basis=tuple(basis),
                compared_claim_ids=tuple(sorted(item.claim_id for item in compared)),
                reasons=tuple(reasons),
                evidence=tuple(
                    sorted(
                        {item.identity: item for item in evidence}.values(),
                        key=lambda item: (item.kind, item.id),
                    )
                ),
            )
        )
    return tuple(assessments), matched_baselines


def _claim_group(claim: VerificationClaimSnapshot) -> str:
    return claim.independence_group or f"source:{claim.source_id}"


def _action_claim_key(claim: VerificationClaimSnapshot) -> str | None:
    if not claim.structured_actor or not claim.structured_action or not claim.structured_target:
        return None
    action = _normalize_action_text(claim.structured_action)
    return ":".join(
        _normalize_field(value)
        for value in (claim.structured_actor, action, claim.structured_target)
    )


def _normalize_action_text(value: str) -> str:
    folded = _normalize_field(value)
    variants = {
        "cuts": "cut", "raised": "raise", "raises": "raise", "lowers": "lower",
        "lowered": "lower", "increases": "increase", "increased": "increase",
        "decreases": "decrease", "decreased": "decrease", "imposes": "impose",
        "imposed": "impose", "announces": "announce", "announced": "announce",
        "approves": "approve", "approved": "approve", "rejects": "reject",
        "rejected": "reject", "signs": "sign", "signed": "sign", "launches": "launch",
        "launched": "launch", "attacks": "attack", "attacked": "attack",
        "invades": "invade", "invaded": "invade", "halts": "halt", "halted": "halt",
        "suspends": "suspend", "suspended": "suspend", "keeps": "keep", "kept": "keep",
    }
    return variants.get(folded, folded)


def _action_details_compatible(
    left: VerificationClaimSnapshot, right: VerificationClaimSnapshot
) -> bool:
    for left_value, right_value in (
        (left.structured_place, right.structured_place),
        (left.period_text or left.structured_period, right.period_text or right.structured_period),
    ):
        if left_value is not None and right_value is not None:
            if _normalize_field(left_value) != _normalize_field(right_value):
                return False
    return True


def _action_structure_equal(
    left: VerificationClaimSnapshot, right: VerificationClaimSnapshot
) -> bool:
    same_details = _action_details_compatible(left, right)
    same_place = (left.structured_place is None) == (right.structured_place is None)
    same_period = (left.period_text or left.structured_period) == (
        right.period_text or right.structured_period
    )
    same_quantity = (left.quantity_text is None) == (right.quantity_text is None)
    same_unit = (left.unit_text is None) == (right.unit_text is None)
    if not same_details or not same_place or not same_period or not same_quantity or not same_unit:
        return False
    if left.quantity_text is None:
        return True
    return _same_unit_value(left.quantity_text, right.quantity_text) is True


def _quantity_conflict(
    left: VerificationClaimSnapshot, right: VerificationClaimSnapshot
) -> bool:
    left_period = left.period_text or left.structured_period
    right_period = right.period_text or right.structured_period
    if left_period is None or right_period is None:
        return False
    if _normalize_field(left_period) != _normalize_field(right_period):
        return False
    left_value = left.quantity_text or left.structured_value
    right_value = right.quantity_text or right.structured_value
    if left_value is None or right_value is None:
        return False
    return _same_unit_value(left_value, right_value) is False


def _same_unit_value(left: str | None, right: str | None) -> bool | None:
    left_parts = _numeric_parts(left) if left is not None else None
    right_parts = _numeric_parts(right) if right is not None else None
    if left_parts is None or right_parts is None or left_parts[1] != right_parts[1]:
        return None
    return left_parts[0] == right_parts[0]


def _normalize_claim_text(value: str) -> str:
    normalized = re.sub(r"[^\w\s]", " ", value.casefold(), flags=re.UNICODE)
    return _SPACE_PATTERN.sub(" ", normalized).strip()


def _structured_claim_key(claim: VerificationClaimSnapshot) -> str | None:
    if claim.structured_subject is None or claim.structured_period is None:
        return None
    return _normalize_field(
        f"{claim.structured_subject}:{_canonical_claim_period(claim.structured_period)}"
    )


def _canonical_claim_period(value: str) -> str:
    """Align month-only claims with economic observation dates on the first day."""
    return f"{value}-01" if re.fullmatch(r"\d{4}-\d{2}", value) else value


def _structured_claim_value(claim: VerificationClaimSnapshot) -> str | None:
    return _normalize_numeric_value(claim.structured_value)


def _normalize_numeric_value(value: str | None) -> str | None:
    if value is None:
        return None
    match = re.fullmatch(
        r"\s*([+-]?\d+(?:\.\d+)?)\s*(%|bp|bps|basis\s+points)?\s*",
        value,
        flags=re.IGNORECASE,
    )
    if match is None:
        return _normalize_value("value", value)
    number = Decimal(match.group(1))
    unit = (match.group(2) or "").casefold().replace(" ", "")
    unit = "bp" if unit in {"bps", "basispoints"} else unit
    return f"{number.normalize()} {unit}".strip()


def _same_structured_value(
    claim_value: str,
    baseline_value: str,
    baseline_unit: str | None,
) -> bool | None:
    claim_parts = _numeric_parts(claim_value)
    baseline_parts = _numeric_parts(baseline_value)
    normalized_baseline_unit = _normalize_unit(baseline_unit)
    if (
        claim_parts is None
        or baseline_parts is None
        or normalized_baseline_unit is None
        or claim_parts[1] != normalized_baseline_unit
    ):
        return None
    return claim_parts[0] == baseline_parts[0]


def _numeric_parts(value: str) -> tuple[Decimal, str] | None:
    match = re.fullmatch(
        r"\s*([+-]?\d+(?:\.\d+)?)\s*(%|bp|bps|basis\s+points)?\s*",
        value,
        flags=re.IGNORECASE,
    )
    if match is None:
        return None
    unit = _normalize_unit(match.group(2))
    return Decimal(match.group(1)), unit or ""


def _normalize_unit(value: str | None) -> str | None:
    if value is None or not value.strip():
        return None
    normalized = _SPACE_PATTERN.sub(" ", value.strip().casefold())
    if normalized in {"%", "percent", "percentage"}:
        return "%"
    if normalized in {"bp", "bps", "basis point", "basis points"}:
        return "bp"
    return normalized


def _find_conflicts(
    sources: tuple[VerificationSourceSnapshot, ...],
    economic_baselines: dict[str, str],
) -> tuple[tuple[str, ...], set[str]]:
    values_by_field: dict[str, dict[str, set[tuple[str, int]]]] = {}
    for source in sources:
        group = source.independence_group or f"source:{source.source_id}"
        for field, value in source.claims.items():
            normalized_field = _normalize_field(field)
            if normalized_field not in _ALLOWED_FACTS and not normalized_field.startswith(
                "economic:"
            ):
                continue
            normalized_value = _normalize_value(normalized_field, value)
            values_by_field.setdefault(normalized_field, {}).setdefault(group, set()).add(
                (normalized_value, source.source_id)
            )

    contradictions: list[str] = []
    matched_baselines: set[str] = set()
    for field, group_values in sorted(values_by_field.items()):
        observed = {
            value for source_values in group_values.values() for value, _source_id in source_values
        }
        if len(observed) > 1:
            contradictions.append(
                f"{field}: source groups reported different values ({', '.join(sorted(observed))})"
            )
        baseline = economic_baselines.get(field)
        if baseline is not None:
            matched_baselines.add(field)
            if any(value != baseline for value in observed):
                contradictions.append(
                    f"{field}: source assertion differs from the economic value known at cutoff"
                )
    return tuple(contradictions), matched_baselines


def _economic_baseline_units(result: AgentResult | None) -> dict[str, str | None]:
    """Expose unit metadata for series baselines so incompatible values stay unevaluated."""
    if result is None or result.status == "FAILED":
        return {}
    raw_series = result.data.get("series")
    if not isinstance(raw_series, dict):
        return {}
    units: dict[str, str | None] = {}
    units_by_indicator: dict[str, str | None] = {}
    for series_key, raw_summary in raw_series.items():
        if not isinstance(series_key, str) or not isinstance(raw_summary, dict):
            continue
        period = raw_summary.get("latest_reference_period")
        indicator = raw_summary.get("indicator")
        country, separator, _code = series_key.partition(":")
        raw_unit = raw_summary.get("unit")
        unit = raw_unit.strip() if isinstance(raw_unit, str) and raw_unit.strip() else None
        if isinstance(indicator, str) and indicator.strip() and separator:
            units_by_indicator[
                _normalize_field(f"{country}:{indicator}")
            ] = unit
        if isinstance(period, str):
            units[_normalize_field(f"economic:{series_key}:{period}")] = unit
            if isinstance(indicator, str) and indicator.strip():
                units[_normalize_field(f"economic:{indicator}:{period}")] = unit
                if separator:
                    units[
                        _normalize_field(f"economic:{country}:{indicator}:{period}")
                    ] = unit
    raw_analysis = result.data.get("analysis")
    if isinstance(raw_analysis, dict) and isinstance(raw_analysis.get("releases"), list):
        for release in cast(list[object], raw_analysis["releases"]):
            if not isinstance(release, dict):
                continue
            period = release.get("reference_period")
            indicator = release.get("indicator")
            release_country = release.get("country")
            if not all(isinstance(item, str) for item in (period, indicator, release_country)):
                continue
            key = _normalize_field(f"{release_country}:{indicator}")
            units[_normalize_field(f"economic:{release_country}:{indicator}:{period}")] = (
                units_by_indicator.get(key)
            )
    return units


def _normalize_field(value: str) -> str:
    raw = value.strip().casefold()
    if raw.startswith("economic:"):
        parts = raw.split(":")
        return ":".join((parts[0], *(_SPACE_PATTERN.sub("_", part) for part in parts[1:])))
    return _SPACE_PATTERN.sub("_", raw.replace("-", " "))


def _normalize_value(field: str, value: str) -> str:
    normalized = _SPACE_PATTERN.sub(" ", value.strip())
    if field in {"date", "release_date"}:
        try:
            return date.fromisoformat(normalized).isoformat()
        except ValueError:
            pass
    if field in {"amount", "number", "value"} or field.startswith("economic:"):
        try:
            number = Decimal(normalized)
        except InvalidOperation:
            pass
        else:
            if number.is_finite():
                return str(number.normalize())
    return normalized.casefold()


def _economic_baselines(result: AgentResult | None) -> dict[str, str]:
    if result is None or result.status == "FAILED":
        return {}
    raw_series = result.data.get("series")
    baselines: dict[str, str] = {}
    if isinstance(raw_series, dict):
        for series_key, raw_summary in raw_series.items():
            if not isinstance(series_key, str) or not isinstance(raw_summary, dict):
                continue
            period = raw_summary.get("latest_reference_period")
            value = raw_summary.get("latest_value")
            indicator = raw_summary.get("indicator")
            if not isinstance(period, str) or not isinstance(value, str):
                continue
            series_label = series_key.strip().casefold()
            baselines[_normalize_field(f"economic:{series_label}:{period}")] = value
            if isinstance(indicator, str) and indicator.strip():
                baselines[_normalize_field(f"economic:{indicator.strip()}:{period}")] = value
    raw_analysis = result.data.get("analysis")
    if isinstance(raw_analysis, dict) and isinstance(raw_analysis.get("releases"), list):
        for release in cast(list[object], raw_analysis["releases"]):
            if not isinstance(release, dict):
                continue
            period = release.get("reference_period")
            value = release.get("actual")
            indicator = release.get("indicator")
            country = release.get("country")
            if not all(isinstance(item, str) for item in (period, value, indicator, country)):
                continue
            baselines[_normalize_field(f"economic:{country}:{indicator}:{period}")] = str(value)
    return baselines
