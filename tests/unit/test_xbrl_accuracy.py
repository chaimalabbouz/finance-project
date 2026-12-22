from app.processing.xbrl_parser import (
    accuracy_half_unit,
    deduplicate,
    facts_conflict,
)


CONCEPT = "{http://fasb.org/us-gaap/2025}Depreciation"
USD = {
    "numerator": ["{http://www.xbrl.org/2003/iso4217}USD"],
    "denominator": [],
}


def make_fact(
    value,
    *,
    decimals="-6",
    precision=None,
    dimensions=None,
    is_nil=False,
    value_text=None,
    source_id="source-1",
):
    numeric_value = None if value is None else str(value)
    if value_text is None and numeric_value is not None:
        value_text = numeric_value

    return {
        "source_document_id": "document-1",
        "source_ids": [source_id],
        "concept": CONCEPT,
        "concept_name": "Depreciation",
        "entity": "0001018724",
        "entity_scheme": "http://www.sec.gov/CIK",
        "period_kind": "duration",
        "period_start": "2023-01-01",
        "period_end": "2023-12-31",
        "dimensions": dimensions or {},
        "context_extra": [],
        "unit": USD,
        "unit_ref": "usd",
        "language": None,
        "value_numeric": numeric_value,
        "value_text": None if is_nil else value_text,
        "is_nil": is_nil,
        "decimals": decimals,
        "precision": precision,
        "context_ids": [f"context-{source_id}"],
    }


def test_amazon_values_with_different_decimals_are_compatible():
    # 30.2bn rounded to 100m and 30.225bn rounded to 1m.
    broad = make_fact("30200000000", decimals="-8", source_id="broad")
    precise = make_fact("30225000000", decimals="-6", source_id="precise")

    assert accuracy_half_unit(broad) == 50_000_000
    assert accuracy_half_unit(precise) == 500_000
    assert facts_conflict(broad, precise) is False

    result = deduplicate([broad, precise])
    assert len(result) == 2
    assert all(fact["possible_conflict"] is False for fact in result)


def test_disjoint_accuracy_intervals_are_flagged():
    first = make_fact("1000", decimals="-3", source_id="first")
    second = make_fact("3000", decimals="-3", source_id="second")

    assert facts_conflict(first, second) is True

    result = deduplicate([first, second])
    assert len(result) == 2
    assert all(fact["possible_conflict"] is True for fact in result)


def test_segment_facts_are_not_compared_with_consolidated_fact():
    segment_axis = "{http://fasb.org/us-gaap/2025}StatementBusinessSegmentsAxis"
    international = make_fact(
        "4016000000",
        decimals="-6",
        dimensions={
            segment_axis: {
                "member": "{http://www.amazon.com/20251231}InternationalSegmentMember"
            }
        },
        source_id="international",
    )
    consolidated = make_fact(
        "30225000000",
        decimals="-6",
        dimensions={},
        source_id="consolidated",
    )

    result = deduplicate([international, consolidated])
    assert len(result) == 2
    assert all(fact["possible_conflict"] is False for fact in result)


def test_equal_numeric_values_with_different_lexical_forms_are_deduplicated():
    first = make_fact("1000", decimals="-3", source_id="f1")
    second = make_fact("1000.0", decimals="-3", source_id="f2")

    result = deduplicate([first, second])

    assert len(result) == 1
    assert set(result[0]["source_ids"]) == {"f1", "f2"}
    assert result[0]["possible_conflict"] is False


def test_precision_attribute_is_used_when_decimals_is_absent():
    first = make_fact("12345", decimals=None, precision="3", source_id="p1")
    second = make_fact("12390", decimals=None, precision="3", source_id="p2")

    assert accuracy_half_unit(first) == 50
    assert facts_conflict(first, second) is False


def test_unknown_accuracy_is_conservatively_flagged():
    first = make_fact("100", decimals=None, precision=None, source_id="u1")
    second = make_fact("200", decimals=None, precision=None, source_id="u2")

    assert accuracy_half_unit(first) is None
    assert facts_conflict(first, second) is True


def test_infinite_decimals_means_exact_value():
    first = make_fact("1000", decimals="INF", source_id="i1")
    second = make_fact("1001", decimals="INF", source_id="i2")

    assert accuracy_half_unit(first) == 0
    assert facts_conflict(first, second) is True


def test_nil_and_non_nil_facts_with_same_aspects_conflict():
    nil_fact = make_fact(None, decimals=None, is_nil=True, source_id="nil")
    non_nil_fact = make_fact("1000", decimals="-3", source_id="not-nil")

    assert facts_conflict(nil_fact, non_nil_fact) is True
