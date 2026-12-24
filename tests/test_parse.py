"""Parsing, checked against lines read by eye in AWS's real files."""

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest

from aws_price_history.parse import check_no_duplicates, parse


def test_glue_job_prices(files):
    rows = {row.usage_type: row for row in files("glue_6_arrives")[-1].rows}

    assert rows["USE1-ETL-DPU-Hour"].price_usd == Decimal("0.44")
    assert rows["USE1-ETL-DPU-Hour-Gen2"].price_usd == Decimal("0.308")
    assert "AWS Glue ETL Job Run Glue 6.0+" in rows["USE1-ETL-DPU-Hour-Gen2"].description


def test_every_field_of_one_row(files):
    row = next(
        r for r in files("glue_6_arrives")[-1].rows if r.usage_type == "USE1-ETL-DPU-Hour-Gen2"
    )

    assert (row.service, row.version) == ("AWSGlue", "20261001231729")
    assert row.published_at == datetime(2026, 10, 1, 23, 17, 29, tzinfo=UTC)
    assert (row.term, row.charge, row.unit) == ("On demand", "usage", "DPU-Hour")
    assert (row.tier_from, row.tier_to) == (0, None)
    assert isinstance(row.effective_date, date)


def test_volume_tiers(files):
    rows = [r for r in files("s3_tiers_redrawn")[-1].rows if r.usage_type == "TimedStorage-ByteHrs"]
    tiers = sorted((r.tier_from, r.tier_to, r.price_usd) for r in rows)

    assert tiers == [
        (0, 51200, Decimal("0.023")),
        (51200, 512000, Decimal("0.022")),
        (512000, None, Decimal("0.021")),
    ]


def test_a_contract_has_an_upfront_fee_and_an_hourly_rate(files):
    rows = [
        r
        for r in files("redshift_contracts_end")[0].rows
        if r.term == "Reserved 1yr Partial Upfront"
    ]

    assert {r.charge: r.unit for r in rows} == {"upfront": "Quantity", "usage": "Hrs"}


def test_tiny_prices_stay_exact(files):
    prices = {r.usage_type: r.price_usd for r in files("s3_price_cut")[-1].rows}

    assert prices["Requests-XZ-Tier2"] == Decimal("0.00000003")


def test_copies_of_the_data_transfer_list_are_skipped_and_counted(files):
    before, after = files("s3_transfer_moved_out")

    assert {r.usage_type for r in before.rows} == {"TimedStorage-ByteHrs"}
    assert before.skipped_other_service > 0
    assert after.skipped_other_service == 0


def test_yuan_prices_are_skipped_and_counted(files):
    after = files("cloudwatch_yuan")[-1]

    assert len(after.rows) == 1
    assert after.skipped_other_currency == 1


def test_two_prices_for_one_tier_stop_the_run(files):
    rows = files("glue_6_arrives")[-1].rows

    with pytest.raises(ValueError, match="two prices"):
        check_no_duplicates("AWSGlue", "20261001231729", [*rows, rows[0]])


def test_an_empty_price_list_stops_the_run():
    empty = {
        "offerCode": "AWSGlue",
        "version": "20270101000000",
        "publicationDate": "2027-01-01T00:00:00Z",
        "products": {},
        "terms": {"OnDemand": {}},
    }

    with pytest.raises(ValueError, match="no prices"):
        parse(empty)
