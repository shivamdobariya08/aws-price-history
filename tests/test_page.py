"""The page: the right headline, the right numbers, and nothing misleading."""

import re
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from html import unescape

import pytest

from aws_price_history.changes import Kind, Tier
from aws_price_history.page import Totals, Week, price_text, render, scale_for, usage_text

TOTALS = Totals(versions=323, rows=28_460, first=datetime(2015, 12, 9, tzinfo=UTC))
NOW = datetime(2026, 12, 24, tzinfo=UTC)


def show(changes, week):
    return render(changes, TOTALS, Week.parse(week), NOW)


def headline(html):
    return re.search(r"<h1>(.*?)</h1>", html)[1]


def words(html):
    """What a reader sees, without tags and styles."""
    body = html.split("<body>")[1]
    return " ".join(unescape(re.sub(r"<[^>]*>", " ", body)).split())


def flat(price):
    return (Tier(0, None, Decimal(price)),)


# --- which week ------------------------------------------------------------------


def test_a_week_runs_from_monday_to_sunday_in_utc():
    assert Week.containing(datetime(2025, 4, 13, 23, 59, 59, tzinfo=UTC)).code == "2025-W15"
    assert Week.containing(datetime(2025, 4, 14, 0, 0, tzinfo=UTC)).code == "2025-W16"
    # One in the morning on Monday in India is still Sunday in UTC.
    india = timezone(timedelta(hours=5, minutes=30))
    assert Week.containing(datetime(2025, 4, 14, 1, 0, tzinfo=india)).code == "2025-W15"


def test_the_default_is_the_last_week_that_is_over():
    assert Week.last_full(datetime(2026, 12, 24, 12, 0, tzinfo=UTC)).code == "2026-W51"
    assert Week.last_full(datetime(2026, 12, 27, 23, 59, tzinfo=UTC)).code == "2026-W51"
    assert Week.last_full(datetime(2026, 12, 28, 5, 17, tzinfo=UTC)).code == "2026-W52"


def test_weeks_that_cross_a_month_or_a_year():
    assert Week.parse("2026-W51").days == "14 to 20 December 2026"
    assert Week.parse("2026-W49").days == "30 November to 6 December 2026"
    assert Week.parse("2026-W53").days == "28 December 2026 to 3 January 2027"
    assert Week.parse("2026-W53").title == "Week 53, 2026"


# --- what the page says ----------------------------------------------------------


def test_a_week_with_price_cuts(changes):
    html = show(changes("s3_price_cut"), "2025-W15")

    assert headline(html) == "5 prices fell."
    assert "$0.16 per GB-month $0.11 per GB-month −31.2%" in words(html)
    assert "$0.20 per 1 million requests $0.03 per 1 million requests −85.0%" in words(html)
    assert "None rose." in words(html)
    # The last price move was this week, so there is no need to say when it was.
    assert "The last time" not in words(html)


def test_every_change_links_to_the_two_aws_files_it_comes_from(changes):
    found = changes("s3_price_cut")
    html = show(found, "2025-W15")

    for version in (found[0].previous_version, found[0].version):
        assert f"/AmazonS3/{version}/us-east-1/index.csv" in html


def test_a_week_with_price_rises(changes):
    rises = [
        replace(c, kind=Kind.DEARER, old_tiers=c.new_tiers, new_tiers=c.old_tiers)
        for c in changes("s3_price_cut")
    ]
    html = show(rises, "2025-W15")

    assert headline(html) == "5 prices rose."
    assert "$0.11 per GB-month $0.16 per GB-month +45.5%" in words(html)
    assert "None rose." not in words(html)


def test_a_quiet_week(changes):
    html = show(changes("s3_price_cut"), "2025-W16")

    assert headline(html) == "Nothing changed."
    assert "This week" not in words(html)
    assert "The last time an existing price moved was 10 April 2025." in words(html)
    assert "7 to 13 April 2025: 5 prices fell." in words(html)


def test_a_week_does_not_know_the_future(changes):
    html = show(changes("s3_price_cut"), "2025-W14")

    assert headline(html) == "Nothing changed."
    assert "$0.11" not in words(html)


def test_a_cheaper_new_item_is_not_called_a_price_cut(changes):
    html = show(changes("glue_6_arrives"), "2026-W40")

    assert headline(html) == "No existing price moved. 2 new items were listed."
    assert "USE1-ETL-DPU-Hour-Gen2 / Jobrun $0.308 per DPU-hour" in words(html)


def test_new_items_at_zero_are_named_but_do_not_fill_the_table(changes):
    first, second = changes("glue_6_arrives")
    html = show([first, replace(second, new_tiers=flat(0))], "2026-W40")

    assert headline(html) == "No existing price moved. 2 new items were listed, 1 of them at $0."
    assert f"Also new, listed at $0: {second.usage_type} ." in words(html)
    assert "$0.00" not in words(html)


def test_contract_prices_are_listed_under_their_item(changes):
    html = show(changes("redshift_ra3_returns"), "2024-W40")

    assert headline(html) == (
        "No existing price moved. 1 item got new contract options. 1 item came back."
    )
    assert "Reserved 1yr Partial Upfront: $0.182 per hour + $1,594.00 upfront" in words(html)
    # An all-upfront contract has no hourly price worth showing.
    assert "Reserved 1yr All Upfront: $3,141.00 upfront" in words(html)


def test_the_page_says_from_when_a_price_applies(changes):
    first, second = changes("glue_6_arrives")
    same_day = replace(second, effective_date=second.published_at.date())

    assert "Applies from 1 August 2026. AWS's own files" in words(show([first, second], "2026-W40"))
    assert (
        "Applies from 1 August 2026 or 1 October 2026, depending on the item. AWS's own files"
    ) in words(show([first, same_day], "2026-W40"))
    assert "Applies from" not in words(show([same_day], "2026-W40"))


def test_a_new_id_makes_no_news_but_can_be_looked_up(changes):
    html = show(changes("s3_prefix_dropped"), "2021-W27")

    assert headline(html) == "Nothing changed."
    assert "This week" not in words(html)
    assert "Same item, new ID" in words(html)


def test_an_unclear_change_is_shown_but_not_counted_as_a_price_move(changes):
    html = show(changes("s3_listing_fixed"), "2024-W24")

    assert headline(html) == (
        "No existing price moved. 1 listing changed in a way that is unclear."
    )
    assert "Every price that moved" not in words(html)
    assert "$400.00 per 1 million requests $0.40 per 1 million requests" in words(html)


def test_a_price_that_moved_right_after_launch_may_be_a_correction(changes):
    (change, *_) = changes("s3_price_cut")
    young = replace(change, first_listed_at=change.published_at - timedelta(days=20))
    note = "First listed only 20 days earlier, so this may be a correction."

    assert note in words(show([young], "2025-W15"))
    assert note not in words(show([change], "2025-W15"))


def test_aws_wording_cannot_inject_html(changes):
    (change, *_) = changes("glue_6_arrives")
    html = show([replace(change, description="<script>alert(1)</script>")], "2026-W40")

    assert "<script>" not in html
    assert "&lt;script&gt;" in html


# --- numbers ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("price", "unit", "expected"),
    [
        ("0.44", "DPU-Hour", "$0.44 per DPU-hour"),
        ("0.000025", "StateTransitions", "$0.025 per 1,000 state transitions"),
        ("0.00000003", "Requests", "$0.03 per 1 million requests"),
        ("5", "Terabytes", "$5.00 per TB"),
        ("0.0000000001", "GB", "$0.0000000001 per GB"),
        ("0", "Requests", "$0.00 per request"),
        ("1.5", "Some-New-Unit", "$1.50 per Some-New-Unit"),
    ],
)
def test_prices_are_written_the_way_people_read_them(price, unit, expected):
    amount = Decimal(price)

    assert price_text(amount, unit, scale_for([amount], unit)) == expected


@pytest.mark.parametrize(
    ("start", "end", "unit", "expected"),
    [
        (0, None, "GB", ""),
        (0, 51_200, "GB-Mo", "First 50 TB"),
        (51_200, 512_000, "GB-Mo", "50 TB to 500 TB"),
        (5_120_000, None, "GB-Mo", "Over 5,000 TB"),
        (25_000_000_000, 100_000_000_000, "Objects", "25 billion to 100 billion"),
        (0, 74_000, "City-Network", "First 74,000"),
    ],
)
def test_usage_levels_are_written_the_way_aws_sells_them(start, end, unit, expected):
    assert usage_text(start, end, unit) == expected


def test_two_different_units_are_never_multiplied_by_the_same_number(changes):
    (change,) = changes("s3_listing_fixed")
    html = show([replace(change, old_unit="1K Requests")], "2024-W24")

    assert "$0.0004 per 1K Requests $0.0000004 per request" in words(html)
