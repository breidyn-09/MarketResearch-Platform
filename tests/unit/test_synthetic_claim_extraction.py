"""Deterministic verbatim claim extraction and explicit attribution checks."""

from marketresearch.ingest.claims import extract_claim_candidates


def test_claim_extraction_keeps_headline_and_summary_spans_verbatim() -> None:
    candidates = extract_claim_candidates(
        "ECB cuts rates.",
        "According to the ECB, the deposit rate is lower. Markets react.",
    )

    assert [item.text for item in candidates] == [
        "ECB cuts rates.",
        "According to the ECB, the deposit rate is lower.",
        "Markets react.",
    ]
    assert candidates[0].extraction_method == "VERBATIM_HEADLINE"
    assert candidates[1].attribution_role == "EXPLICIT_SOURCE"
    assert candidates[1].attributed_actor_text == "the ECB"
    assert candidates[1].attributed_actor_role == "ATTRIBUTED_SOURCE"
    assert candidates[2].attributed_actor_text is None


def test_claim_extraction_does_not_infer_structured_values_from_free_prose() -> None:
    candidates = extract_claim_candidates(
        "Inflation probably rose toward three percent.",
        "The report did not provide a period-specific value.",
    )

    assert all(item.structured_subject is None for item in candidates)
    assert all(item.structured_period is None for item in candidates)
    assert all(item.structured_value is None for item in candidates)
    assert all(item.attribution_role == "PUBLISHER_REPORT" for item in candidates)


def test_summary_sentence_split_does_not_treat_common_abbreviations_as_claims() -> None:
    candidates = extract_claim_candidates("Market note", "U.S. CPI rose in January. Markets moved.")

    assert [item.text for item in candidates] == [
        "Market note",
        "U.S. CPI rose in January.",
        "Markets moved.",
    ]


def test_claim_candidates_dedupe_punctuation_variants_without_rewriting_text() -> None:
    candidates = extract_claim_candidates("ECB rates moved.", "ECB rates moved!")

    assert len(candidates) == 1
    assert candidates[0].text == "ECB rates moved."


def test_claim_extraction_parses_only_explicit_period_qualified_numeric_form() -> None:
    candidates = extract_claim_candidates("US CPI for 2026-01 was 3.10%.", None)

    assert len(candidates) == 1
    assert candidates[0].structured_subject == "US CPI"
    assert candidates[0].structured_period == "2026-01"
    assert candidates[0].structured_value == "3.10%"
    assert candidates[0].quantity_text == "3.10%"
    assert candidates[0].unit_text == "%"
    assert candidates[0].period_text == "2026-01"
    assert float(candidates[0].extraction_confidence) == 0.95


def test_claim_extraction_parses_only_explicit_actor_action_target_and_place() -> None:
    candidate = extract_claim_candidates(
        "Federal Reserve cut interest rates by 25 basis points in Washington, D.C. in 2026-01.",
        None,
    )[0]

    assert candidate.structured_actor == "Federal Reserve"
    assert candidate.structured_action == "cut"
    assert candidate.structured_target == "interest rates"
    assert candidate.structured_place == "Washington, D.C."
    assert candidate.quantity_text == "25 basis points"
    assert candidate.unit_text == "basis points"
    assert candidate.period_text == "2026-01"
    assert float(candidate.extraction_confidence) == 0.9


def test_claim_extraction_preserves_literal_internal_spacing() -> None:
    candidate = extract_claim_candidates(" ECB   cuts rates. ", None)[0]

    assert candidate.text == "ECB   cuts rates."


def test_claim_extraction_captures_explicit_geopolitical_target() -> None:
    candidate = extract_claim_candidates("Russia invaded Ukraine in 2026-01.", None)[0]

    assert candidate.structured_actor == "Russia"
    assert candidate.structured_action == "invaded"
    assert candidate.structured_target == "Ukraine"
    assert candidate.period_text == "2026-01"
