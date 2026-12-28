"""Opt-in SQL Server tests. All synthetic rows are rolled back after each test."""

from __future__ import annotations

import hashlib
import os
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pyodbc
import pytest

from marketresearch.config.settings import load_app_config, load_settings
from marketresearch.db.connection import open_connection
from marketresearch.db.migrate import migrate_database
from marketresearch.db.repositories import (
    AgentOutputsRepository,
    ContextsRepository,
    EconomicRepository,
    EventsRepository,
    MarketDataRepository,
    OutcomesRepository,
    RepositoryIntegrityError,
    RunsRepository,
    SignalsRepository,
)
from marketresearch.db.repositories.records import (
    EconomicObservationInput,
    EconomicSeriesInput,
    EntityInput,
    EventAssetLink,
    EventClaimInput,
    EventEntityLink,
    EventInput,
    EventSourceInput,
    MarketBarInput,
    OutcomeInput,
    SignalDefinitionInput,
    SignalInput,
)
from marketresearch.memory import AgentOutputSnapshot, AnalysisCycle, MemoryManager
from marketresearch.schemas import AgentResult, AgentSummary, ContextFactor, MarketContext

T0 = datetime(2025, 1, 2, 12, tzinfo=UTC)
T1 = T0 + timedelta(hours=1)


def synthetic_hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


@pytest.fixture
def synthetic_database() -> Iterator[tuple[pyodbc.Connection, int, int, str]]:
    if os.getenv("MARKETRESEARCH_RUN_REPOSITORY_INTEGRATION") != "1":
        pytest.skip("Set MARKETRESEARCH_RUN_REPOSITORY_INTEGRATION=1 to run SQL Server tests.")
    settings = load_settings()
    migrate_database(settings)
    connection = open_connection(settings)
    symbol = f"SYN{uuid4().hex[:12]}"
    try:
        cursor = connection.cursor()
        try:
            cursor.execute(
                "INSERT INTO dbo.Assets (Symbol, AssetClass) "
                "OUTPUT INSERTED.AssetId VALUES (?, 'SYNTHETIC')",
                symbol,
            )
            asset_row = cursor.fetchone()
            cursor.execute(
                "INSERT INTO dbo.Sources (Name, SourceType) "
                "OUTPUT INSERTED.SourceId VALUES (?, 'OTHER')",
                f"SYNTHETIC-{symbol}",
            )
            source_row = cursor.fetchone()
            assert asset_row is not None and source_row is not None
            cursor.execute(
                "UPDATE dbo.Sources SET CreatedAtUtc = ? WHERE SourceId = ?",
                (T0 - timedelta(days=1)).replace(tzinfo=None),
                int(source_row[0]),
            )
        finally:
            cursor.close()
        yield connection, int(asset_row[0]), int(source_row[0]), symbol
    finally:
        connection.rollback()
        connection.close()


@pytest.mark.integration
def test_synthetic_records_never_cross_their_knowledge_cutoff(
    synthetic_database: tuple[pyodbc.Connection, int, int, str],
) -> None:
    connection, asset_id, source_id, symbol = synthetic_database
    market = MarketDataRepository(connection)
    economic = EconomicRepository(connection)
    events = EventsRepository(connection)
    runs = RunsRepository(connection)
    outputs = AgentOutputsRepository(connection)
    contexts = ContextsRepository(connection)
    signals = SignalsRepository(connection)
    outcomes = OutcomesRepository(connection)

    bar = MarketBarInput(
        asset_id=asset_id,
        timeframe="H1",
        bar_open_time_utc=T0 - timedelta(hours=1),
        open_price=Decimal("1.10"),
        high_price=Decimal("1.12"),
        low_price=Decimal("1.09"),
        close_price=Decimal("1.11"),
        known_time_utc=T0,
        source_id=source_id,
    )
    bar_id = market.add_bar(bar)
    assert bar_id is not None
    assert market.add_bar(bar) is None
    later_bar = bar.model_copy(update={"bar_open_time_utc": T0, "known_time_utc": T1})
    assert market.add_bar(later_bar) is not None
    assert [row.market_data_id for row in market.list_bars(asset_id, "H1", as_of=T0)] == [bar_id]
    assert len(market.list_bars(asset_id, "H1", as_of=T1)) == 2
    assert (
        outputs.get_reference("market_data", bar_id, as_of=T0 - timedelta(milliseconds=1)) is None
    )

    series_id = economic.ensure_series(
        EconomicSeriesInput(
            source_id=source_id,
            provider_series_code="SYNTHETIC",
            indicator="Synthetic",
            country="US",
        )
    )
    observation = EconomicObservationInput(
        series_id=series_id,
        reference_period=date(2025, 1, 1),
        value_numeric=Decimal("1"),
        known_time_utc=T0,
    )
    assert economic.add_observation(observation) is not None
    assert (
        economic.add_observation(
            observation.model_copy(
                update={
                    "known_time_utc": T1,
                    "value_numeric": Decimal("2"),
                }
            )
        )
        is not None
    )
    assert [row.value_numeric for row in economic.list_observations(series_id, as_of=T0)] == [
        Decimal("1")
    ]
    assert [row.value_numeric for row in economic.list_observations(series_id, as_of=T1)] == [
        Decimal("2")
    ]

    event_id = events.add_event(
        EventInput(
            event_kind="NEWS",
            known_time_utc=T0,
            discovered_at_utc=T0,
            headline="Synthetic test event",
            content_hash=synthetic_hash(symbol),
        )
    )
    assert event_id is not None
    url = "https://example.invalid/synthetic"
    assert (
        events.add_source(
            EventSourceInput(
                event_id=event_id,
                source_id=source_id,
                url=url,
                url_hash=synthetic_hash(url),
                published_time_utc=T1,
                origin_url=url,
                origin_method="EXPLICIT_ORIGINAL_URL",
                independence_group=f"origin:{synthetic_hash(url)}",
                known_time_utc=T1,
            )
        )
        is not None
    )
    event_source = events.get_source_by_url_hash(
        event_id,
        synthetic_hash(url),
        as_of=T1,
    )
    assert event_source is not None
    claim_id = events.add_claim(
        EventClaimInput(
            event_source_id=event_source.event_source_id,
            claim_text="Synthetic CPI for 2025-01 was 3.1%.",
            claim_hash=synthetic_hash("synthetic cpi 2025-01 3.1"),
            attribution_role="PUBLISHER_REPORT",
            structured_subject="Synthetic CPI",
            structured_period="2025-01",
            structured_value="3.1%",
            structured_actor="Synthetic Bureau",
            structured_action="reported",
            structured_target="CPI",
            structured_place="Synthetic City",
            quantity_text="3.1%",
            unit_text="%",
            period_text="2025-01",
            extraction_confidence=Decimal("0.9300"),
            extraction_method="VERBATIM_HEADLINE",
            extractor_version="1.1.0",
            published_time_utc=T1,
            available_time_utc=T1,
            observed_time_utc=T1,
            extracted_time_utc=T1,
            known_time_utc=T1,
        )
    )
    assert claim_id is not None
    assert (
        events.add_claim(
            EventClaimInput(
                event_source_id=event_source.event_source_id,
                claim_text="Synthetic CPI for 2025-01 was 3.1%.",
                claim_hash=synthetic_hash("synthetic cpi 2025-01 3.1"),
                attribution_role="PUBLISHER_REPORT",
                structured_subject="Synthetic CPI",
                structured_period="2025-01",
                structured_value="3.1%",
                extraction_method="VERBATIM_HEADLINE",
                extractor_version="1.1.0",
                published_time_utc=T1,
                available_time_utc=T1,
                observed_time_utc=T1,
                extracted_time_utc=T1,
                known_time_utc=T1,
            )
        )
        is None
    )
    revised_claim_id = events.add_claim(
        EventClaimInput(
            event_source_id=event_source.event_source_id,
            claim_text="Synthetic CPI for 2025-01 was 3.1%.",
            claim_hash=synthetic_hash("synthetic cpi 2025-01 3.1"),
            attribution_role="PUBLISHER_REPORT",
            structured_subject="Synthetic CPI",
            structured_period="2025-01",
            structured_value="3.1%",
            extraction_method="VERBATIM_HEADLINE",
            extractor_version="1.2.0",
            published_time_utc=T1,
            available_time_utc=T1,
            observed_time_utc=T1,
            extracted_time_utc=T1,
            known_time_utc=T1,
        )
    )
    assert revised_claim_id is not None
    entity_id = events.ensure_entity(EntityInput(name=f"Synthetic {symbol}", entity_type="OTHER"))
    assert events.link_entity(
        EventEntityLink(
            event_id=event_id,
            entity_id=entity_id,
            role="SYNTHETIC",
            known_time_utc=T1,
        )
    )
    assert events.link_asset(
        EventAssetLink(event_id=event_id, asset_id=asset_id, known_time_utc=T1)
    )
    assert events.list_sources(event_id, as_of=T0) == ()
    assert events.list_claims(event_id, as_of=T0) == ()
    assert events.list_entities(event_id, as_of=T0) == ()
    assert events.list_events(as_of=T0, kind="NEWS", asset_id=asset_id) == ()
    assert len(events.list_sources(event_id, as_of=T1)) == 1
    claims_at_t1 = events.list_claims(event_id, as_of=T1)
    assert len(claims_at_t1) == 2
    claim_row = next(item for item in claims_at_t1 if item.claim_id == claim_id)
    assert claim_row.source_id == source_id
    assert claim_row.source_name == f"SYNTHETIC-{symbol}"
    assert claim_row.source_url == url
    assert claim_row.original_source_url == url
    assert claim_row.origin_method == "EXPLICIT_ORIGINAL_URL"
    assert claim_row.structured_actor == "Synthetic Bureau"
    assert claim_row.extraction_confidence == Decimal("0.9300")
    assert events.list_all_claims(as_of=T1) == claims_at_t1
    assert outputs.get_reference("claim", claim_id, as_of=T0) is None
    claim_reference = outputs.get_reference("claim", claim_id, as_of=T1)
    assert claim_reference is not None
    assert claim_reference.known_time_utc == T1
    assert len(events.list_entities(event_id, as_of=T1)) == 1
    assert len(events.list_events(as_of=T1, kind="NEWS", asset_id=asset_id)) == 1

    memory = MemoryManager(connection, config=load_app_config())
    run_id = memory.create_run(symbol, T0, "BACKTEST")
    reference = outputs.get_reference("market_data", bar_id, as_of=T0)
    assert reference is not None
    result = AgentResult(
        agent_name="Technical",
        agent_version="synthetic-1",
        status="OK",
        as_of_utc=T0,
        confidence=0.50125,
        bias=-0.12345,
        data={"synthetic": True},
        evidence=(reference,),
    )
    output_id = memory.save_agent_result(run_id, result)
    assert outputs.get_result(output_id, as_of=T0) == result
    assert outputs.get_result(output_id, as_of=T0 - timedelta(milliseconds=1)) is None
    claim_run_id = memory.create_run(symbol, T1, "BACKTEST")
    claim_result = AgentResult(
        agent_name="Verification",
        agent_version="synthetic-1",
        status="OK",
        as_of_utc=T1,
        data={"claim_ids": [claim_id]},
        evidence=(claim_reference,),
    )
    claim_output_id = memory.save_agent_result(claim_run_id, claim_result)
    assert outputs.get_result(claim_output_id, as_of=T1) == claim_result
    assert runs.get_run(run_id, as_of=T0 - timedelta(milliseconds=1)) is None
    context = MarketContext(
        asset=symbol,
        as_of_utc=T0,
        overall_state="NEUTRAL",
        agent_summaries=(
            AgentSummary(
                agent_name="Technical",
                agent_output_id=output_id,
                status="OK",
                as_of_utc=T0,
                confidence=0.50125,
                bias=-0.12345,
                evidence=(reference,),
            ),
        ),
        key_factors=(ContextFactor(text="Synthetic factor", evidence_refs=(reference,)),),
    )
    context_id = memory.save_market_context(run_id, context)
    assert contexts.get_context(context_id, as_of=T0) == context.model_copy(
        update={
            "market_context_id": context_id,
        }
    )
    expected_cycle = AnalysisCycle(
        run=runs.get_run(run_id, as_of=T0),
        agent_outputs=(AgentOutputSnapshot(agent_output_id=output_id, result=result),),
        market_context=context.model_copy(update={"market_context_id": context_id}),
    )
    assert memory.reconstruct(run_id, as_of=T0) == expected_cycle
    assert memory.reconstruct(run_id, as_of=T0 - timedelta(milliseconds=1)) is None
    definition_id = signals.add_definition(
        SignalDefinitionInput(
            name=f"SYNTHETIC-{symbol}",
            version="1",
            definition_json='{"synthetic": true}',
            frozen_at_utc=T0 - timedelta(days=1),
        )
    )
    assert definition_id is not None
    signal_id = signals.add_signal(
        SignalInput(
            run_id=run_id,
            signal_def_id=definition_id,
            direction="LONG",
            signal_time_utc=T0,
            reference_price=Decimal("1.11"),
        )
    )
    assert signal_id is not None
    outcome = OutcomeInput(
        market_context_id=context_id,
        signal_id=signal_id,
        horizon_minutes=60,
        evaluation_time_utc=T1,
        future_price=Decimal("1.12"),
        return_value=Decimal("0.01"),
        outcome_state="INCONCLUSIVE",
    )
    with pytest.raises(RepositoryIntegrityError, match="horizon"):
        outcomes.add_outcome(
            outcome.model_copy(update={"evaluation_time_utc": T1 - timedelta(minutes=1)})
        )
    assert outcomes.add_outcome(outcome) is not None
    assert outcomes.list_outcomes(context_id, as_of=T0) == ()
    assert len(outcomes.list_outcomes(context_id, as_of=T1)) == 1

    # A backtest may register its frozen definition now for a historical bar;
    # its actual SQL run start must follow the freeze, while market cutoffs stay historical.
    freeze_time = datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=1)
    late_definition_id = signals.ensure_definition(
        SignalDefinitionInput(
            name=f"SYNTHETIC-LATE-{symbol}",
            version="1",
            definition_json='{"synthetic": true, "backtest": true}',
            frozen_at_utc=freeze_time,
        )
    )
    backtest_run_id = memory.create_run(symbol, T0, "BACKTEST")
    backtest_context_id = memory.save_market_context(
        backtest_run_id,
        MarketContext(
            asset=symbol,
            as_of_utc=T0,
            overall_state="INSUFFICIENT_DATA",
            uncertainty=1.0,
            insufficient_information=("Synthetic T26 outcome anchor",),
        ),
    )
    backtest_signal_id = signals.add_signal(
        SignalInput(
            run_id=backtest_run_id,
            signal_def_id=late_definition_id,
            direction="LONG",
            signal_time_utc=T0,
            reference_price=Decimal("1.11"),
        )
    )
    assert backtest_signal_id is not None
    assert signals.get_signal(backtest_signal_id, as_of=T0) is not None
    assert (
        signals.find_signal(
            late_definition_id,
            "LONG",
            T0,
            as_of=T1,
        )
        is not None
    )
    assert (
        outcomes.add_outcome(
            OutcomeInput(
                market_context_id=backtest_context_id,
                signal_id=backtest_signal_id,
                horizon_minutes=60,
                evaluation_time_utc=T1,
                future_price=Decimal("1.12"),
                return_value=Decimal("100"),
                outcome_state="CONFIRMED",
                outcome_json='{"synthetic": true}',
            )
        )
        is not None
    )
