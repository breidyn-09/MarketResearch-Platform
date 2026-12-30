"""Claim-level verification keeps source agreement distinct from factual truth."""

from datetime import UTC, datetime, timedelta

from marketresearch.agents.base import AgentContext
from marketresearch.agents.verification import (
    VerificationAgent,
    VerificationClaimSnapshot,
    VerificationSourceSnapshot,
)
from marketresearch.schemas.agents import AgentResult
from marketresearch.schemas.common import EvidenceRef
from marketresearch.schemas.events import EventSourceView, NewsEvent, VerificationResult

CUTOFF = datetime(2026, 12, 1, tzinfo=UTC)


def _event(sources: tuple[EventSourceView, ...]) -> NewsEvent:
    return NewsEvent(
        event_id=41,
        headline="A reported economic statement",
        claim_status="REPORT",
        sources=sources,
        topics=("RATES",),
        importance=0.8,
        known_time_utc=CUTOFF - timedelta(hours=1),
        discovered_at_utc=CUTOFF - timedelta(hours=1),
        published_time_utc=CUTOFF - timedelta(hours=2),
    )


def _source(source_id: int, group: str) -> EventSourceView:
    return EventSourceView(
        source_id=source_id,
        url=f"https://publisher{source_id}.example/story",
        published_time_utc=CUTOFF - timedelta(hours=2),
        is_original_source=True,
        independence_group=group,
    )


def _claim(
    claim_id: int,
    source_id: int,
    text: str,
    *,
    group: str,
    subject: str | None = None,
    period: str | None = None,
    value: str | None = None,
    known_time: datetime | None = None,
) -> VerificationClaimSnapshot:
    known = known_time or CUTOFF - timedelta(hours=1)
    return VerificationClaimSnapshot(
        claim_id=claim_id,
        event_id=41,
        event_source_id=source_id,
        source_id=source_id,
        claim_text=text,
        known_time_utc=known,
        available_time_utc=known,
        observed_time_utc=known,
        extracted_time_utc=known,
        attribution_role="PUBLISHER_REPORT",
        structured_subject=subject,
        structured_period=period,
        structured_value=value,
        independence_group=group,
    )


def _context(
    event: NewsEvent,
    claims: tuple[VerificationClaimSnapshot, ...],
    source_records: tuple[VerificationSourceSnapshot, ...],
    *,
    extra_events: tuple[NewsEvent, ...] = (),
) -> AgentContext:
    news = AgentResult(
        agent_name="News",
        agent_version="1.0.0",
        status="OK",
        as_of_utc=CUTOFF,
        data={"events": [item.model_dump(mode="json") for item in (event, *extra_events)]},
        evidence=(
            EvidenceRef(
                kind="event",
                id=event.event_id,
                known_time_utc=event.known_time_utc,
            ),
        ),
    )
    geopolitical = AgentResult(
        agent_name="Geopolitical",
        agent_version="1.0.0",
        status="PARTIAL",
        as_of_utc=CUTOFF,
        data={"events": []},
    )
    economic = AgentResult(
        agent_name="Economic",
        agent_version="1.0.0",
        status="PARTIAL",
        as_of_utc=CUTOFF,
        data={"series": {}},
    )
    return AgentContext(
        asset="EURUSD",
        asset_id=1,
        as_of_utc=CUTOFF,
        mode="BACKTEST",
        data={
            "verification_sources": source_records,
            "verification_claims": claims,
        },
        previous_results={"News": news, "Geopolitical": geopolitical, "Economic": economic},
    )


def _source_record(source_id: int, group: str) -> VerificationSourceSnapshot:
    return VerificationSourceSnapshot(
        event_id=41,
        source_id=source_id,
        known_time_utc=CUTOFF - timedelta(hours=1),
        independence_group=group,
    )


def test_identical_claim_text_is_a_match_not_evidence_of_independent_truth() -> None:
    event = _event((_source(1, "publisher-a"), _source(2, "publisher-b")))
    claim_text = "The ECB announced a 2.5% policy rate."
    claims = (
        _claim(101, 1, claim_text, group="publisher-a"),
        _claim(102, 2, claim_text, group="publisher-b"),
    )

    result = VerificationAgent().analyze(
        _context(
            event,
            claims,
            (_source_record(1, "publisher-a"), _source_record(2, "publisher-b")),
        )
    )

    verified = VerificationResult.model_validate(result.data["verification"])
    assert [item.status for item in verified.claims] == ["MATCH", "MATCH"]
    assert all(item.independent_source_count == 0 for item in verified.claims)
    assert all("origin" in item.reasons[0] for item in verified.claims)
    assert {item.id for item in result.evidence if item.kind == "claim"} == {101, 102}


def test_different_values_for_same_explicit_subject_and_period_are_contradicted() -> None:
    event = _event((_source(1, "publisher-a"), _source(2, "publisher-b")))
    claims = (
        _claim(
            201,
            1,
            "US CPI for 2026-01 was 3.1%.",
            group="publisher-a",
            subject="US CPI",
            period="2026-01",
            value="3.1%",
        ),
        _claim(
            202,
            2,
            "US CPI for 2026-01 was 3.4%.",
            group="publisher-b",
            subject="US CPI",
            period="2026-01",
            value="3.4%",
        ),
    )

    result = VerificationAgent().analyze(
        _context(
            event,
            claims,
            (_source_record(1, "publisher-a"), _source_record(2, "publisher-b")),
        )
    )

    verified = VerificationResult.model_validate(result.data["verification"])
    assert [item.status for item in verified.claims] == ["CONTRADICTED", "CONTRADICTED"]
    assert all("different values" in item.reasons[0] for item in verified.claims)


def test_structured_contradictions_are_detected_across_distinct_event_rows() -> None:
    event_a = _event((_source(1, "publisher-a"),))
    event_b = _event((_source(2, "publisher-b"),)).model_copy(
        update={"event_id": 42, "headline": "Another publisher reports the CPI"}
    )
    claim_a = _claim(
        250,
        1,
        "US CPI for 2026-01 was 3.1%.",
        group="publisher-a",
        subject="US CPI",
        period="2026-01",
        value="3.1%",
    )
    claim_b = _claim(
        251,
        2,
        "US CPI for 2026-01 was 3.4%.",
        group="publisher-b",
        subject="US CPI",
        period="2026-01",
        value="3.4%",
    ).model_copy(update={"event_id": 42})
    source_b = _source_record(2, "publisher-b").model_copy(update={"event_id": 42})

    result = VerificationAgent().analyze(
        _context(
            event_a,
            (claim_a, claim_b),
            (_source_record(1, "publisher-a"), source_b),
            extra_events=(event_b,),
        )
    )

    verified = VerificationResult.model_validate(result.data["verification"])
    assert {item.claim_id for item in verified.claims if item.status == "CONTRADICTED"} == {
        250,
        251,
    }


def test_matching_generic_wording_across_unrelated_events_is_not_corroboration() -> None:
    event_a = _event((_source(1, "publisher-a"),))
    event_b = _event((_source(2, "publisher-b"),)).model_copy(update={"event_id": 42})
    claim_a = _claim(260, 1, "Markets react.", group="publisher-a")
    claim_b = _claim(261, 2, "Markets react.", group="publisher-b").model_copy(
        update={"event_id": 42}
    )
    source_b = _source_record(2, "publisher-b").model_copy(update={"event_id": 42})

    result = VerificationAgent().analyze(
        _context(
            event_a,
            (claim_a, claim_b),
            (_source_record(1, "publisher-a"), source_b),
            extra_events=(event_b,),
        )
    )

    verified = VerificationResult.model_validate(result.data["verification"])
    assert all(item.status == "INSUFFICIENT_EVIDENCE" for item in verified.claims)


def test_claims_without_a_safe_comparator_remain_unverified_or_insufficient() -> None:
    event = _event((_source(1, "publisher-a"),))
    claims = (
        _claim(
            301,
            1,
            "US CPI for 2026-01 was 3.1%.",
            group="publisher-a",
            subject="US CPI",
            period="2026-01",
            value="3.1%",
        ),
        _claim(302, 1, "Markets react to the announcement.", group="publisher-a"),
    )

    result = VerificationAgent().analyze(
        _context(event, claims, (_source_record(1, "publisher-a"),))
    )

    verified = VerificationResult.model_validate(result.data["verification"])
    assert [item.status for item in verified.claims] == [
        "UNVERIFIED",
        "INSUFFICIENT_EVIDENCE",
    ]


def test_republished_copy_does_not_count_as_an_independent_claim_source() -> None:
    event = _event((_source(1, "publisher-a"), _source(2, "publisher-a")))
    event = event.model_copy(
        update={
            "sources": (
                event.sources[0],
                event.sources[1].model_copy(update={"copy_of_event_source_id": 10}),
            )
        }
    )
    text = "The ECB announced a policy update."
    claims = (
        _claim(330, 1, text, group="publisher-a"),
        _claim(331, 2, text, group="publisher-a").model_copy(
            update={"copy_of_event_source_id": 10}
        ),
    )
    source_records = (
        _source_record(1, "publisher-a"),
        _source_record(2, "publisher-a").model_copy(update={"copy_of_event_source_id": 10}),
    )

    result = VerificationAgent().analyze(_context(event, claims, source_records))

    verified = VerificationResult.model_validate(result.data["verification"])
    assert all(item.status == "MATCH" for item in verified.claims)
    assert all(item.independent_source_count == 0 for item in verified.claims)


def test_structured_claim_is_compared_with_cutoff_safe_economic_observation() -> None:
    event = _event((_source(1, "publisher-a"),))
    claim = _claim(
        350,
        1,
        "US:FEDFUNDS for 2026-01 was 5.25%.",
        group="publisher-a",
        subject="US:FEDFUNDS",
        period="2026-01",
        value="5.25%",
    )
    context = _context(event, (claim,), (_source_record(1, "publisher-a"),))
    economic = AgentResult(
        agent_name="Economic",
        agent_version="1.0.0",
        status="OK",
        as_of_utc=CUTOFF,
        data={
            "series": {
                "US:FEDFUNDS": {
                    "indicator": "Federal Funds Rate",
                    "unit": "Percent",
                    "latest_reference_period": "2026-01-01",
                    "latest_value": "5.25",
                }
            }
        },
        evidence=(
            EvidenceRef(
                kind="economic_observation",
                id=90,
                known_time_utc=CUTOFF - timedelta(days=1),
                role="Federal Funds Rate",
            ),
        ),
    )
    context = context.model_copy(
        update={"previous_results": {**context.previous_results, "Economic": economic}}
    )

    result = VerificationAgent().analyze(context)

    verified = VerificationResult.model_validate(result.data["verification"])
    assert verified.claims[0].status == "MATCH"
    assert any(
        reference.kind == "economic_observation"
        for reference in verified.claims[0].evidence
    )

    conflicting_economic = economic.model_copy(
        update={
            "data": {
                "series": {
                    "US:FEDFUNDS": {
                        "indicator": "Federal Funds Rate",
                        "unit": "Percent",
                        "latest_reference_period": "2026-01-01",
                        "latest_value": "5.50",
                    }
                }
            }
        }
    )
    conflicting_context = context.model_copy(
        update={
            "previous_results": {
                **context.previous_results,
                "Economic": conflicting_economic,
            }
        }
    )
    conflicting_result = VerificationAgent().analyze(conflicting_context)
    conflicting_verification = VerificationResult.model_validate(
        conflicting_result.data["verification"]
    )
    assert conflicting_verification.claims[0].status == "CONTRADICTED"

    unknown_units = conflicting_economic.model_copy(
        update={
            "data": {
                "series": {
                    "US:FEDFUNDS": {
                        "indicator": "Federal Funds Rate",
                        "latest_reference_period": "2026-01-01",
                        "latest_value": "5.50",
                    }
                }
            }
        }
    )
    unknown_unit_context = context.model_copy(
        update={
            "previous_results": {
                **context.previous_results,
                "Economic": unknown_units,
            }
        }
    )
    unknown_unit_result = VerificationAgent().analyze(unknown_unit_context)
    unknown_unit_verification = VerificationResult.model_validate(
        unknown_unit_result.data["verification"]
    )
    assert unknown_unit_verification.claims[0].status == "INSUFFICIENT_EVIDENCE"


def test_action_comparison_distinguishes_compatible_from_quantity_conflict() -> None:
    event = _event((_source(1, "publisher-a"), _source(2, "publisher-b")))
    base = _claim(401, 1, "Federal Reserve cut interest rates.", group="publisher-a")
    first = base.model_copy(
        update={
            "structured_actor": "Federal Reserve",
            "structured_action": "cut",
            "structured_target": "interest rates",
            "period_text": "2026-01",
            "structured_place": "Washington",
        }
    )
    partial = _claim(
        402,
        2,
        "Federal Reserve cut interest rates by 25 basis points.",
        group="publisher-b",
    ).model_copy(
        update={
            "structured_actor": "Federal Reserve",
            "structured_action": "cut",
            "structured_target": "interest rates",
            "period_text": "2026-01",
            "quantity_text": "25 basis points",
            "unit_text": "basis points",
        }
    )
    compatible = VerificationResult.model_validate(
        VerificationAgent().analyze(
            _context(event, (first, partial), (_source_record(1, "a"), _source_record(2, "b")))
        ).data["verification"]
    )
    assert {item.status for item in compatible.claims} == {"COMPATIBLE"}
    assert all(item.independent_source_count == 0 for item in compatible.claims)

    conflicting = partial.model_copy(
        update={"claim_id": 403, "quantity_text": "50 basis points", "source_id": 3,
                 "event_source_id": 3}
    )
    result = VerificationResult.model_validate(
        VerificationAgent().analyze(
            _context(
                event,
                (partial, conflicting),
                (_source_record(2, "b"), _source_record(3, "c")),
            )
        ).data["verification"]
    )
    assert all(item.status == "CONTRADICTED" for item in result.claims)
    assert all(
        "quantity values differ" in " ".join(item.reasons)
        and "origin independence remains unresolved" in " ".join(item.reasons)
        for item in result.claims
    )


def test_claim_known_after_cutoff_is_not_assessed_or_cited() -> None:
    event = _event((_source(1, "publisher-a"),))
    future_claim = _claim(
        401,
        1,
        "A future statement.",
        group="publisher-a",
        known_time=CUTOFF + timedelta(seconds=1),
    )

    result = VerificationAgent().analyze(
        _context(event, (future_claim,), (_source_record(1, "publisher-a"),))
    )

    verified = VerificationResult.model_validate(result.data["verification"])
    assert verified.claims == ()
    assert all(reference.id != 401 for reference in result.evidence)
