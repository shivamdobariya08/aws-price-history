"""Change detection. Each test is named after something AWS really did.

The samples are cut from AWS's own files. Tests that need a case AWS has not
produced yet (a price rise, for one) build it from a real sample.
"""

from collections import Counter
from dataclasses import replace
from decimal import Decimal

from aws_price_history.changes import (
    Kind,
    Tier,
    build_price_lists,
    compare_tiers,
    find_changes,
    price_steps,
)


def kinds(changes):
    return Counter(change.kind for change in changes)


def only_price(tiers):
    assert len(tiers) == 1
    return tiers[0].price_usd


# --- price moves ---------------------------------------------------------------


def test_s3_express_price_cut_of_april_2025(changes):
    found = {
        c.usage_type: (only_price(c.old_tiers), only_price(c.new_tiers))
        for c in changes("s3_price_cut")
    }

    assert found == {
        "TimedStorage-XZ-ByteHrs": (Decimal("0.16"), Decimal("0.11")),
        "Requests-XZ-Tier1": (Decimal("0.0000025"), Decimal("0.00000113")),
        "Requests-XZ-Tier2": (Decimal("0.0000002"), Decimal("0.00000003")),
        "Upload-XZ": (Decimal("0.008"), Decimal("0.0032")),
        "Retrieval-XZ": (Decimal("0.0015"), Decimal("0.0006")),
    }
    assert kinds(changes("s3_price_cut")) == {Kind.CHEAPER: 5}


def test_the_same_cut_in_reverse_is_a_price_rise(price_lists):
    before, after = price_lists("s3_price_cut")

    assert kinds(find_changes([after, before])) == {Kind.DEARER: 5}


def test_redrawn_tiers_are_one_price_cut_not_tiers_added_and_removed(changes):
    (change,) = changes("s3_tiers_redrawn")

    assert change.kind is Kind.CHEAPER
    assert [tuple(step) for step in price_steps(change.old_tiers, change.new_tiers)] == [
        (0, 1024, Decimal("0.03"), Decimal("0.023")),
        (1024, 51200, Decimal("0.0295"), Decimal("0.023")),
        (51200, 512000, Decimal("0.029"), Decimal("0.022")),
        (512000, 1024000, Decimal("0.0285"), Decimal("0.021")),
        (1024000, 5120000, Decimal("0.028"), Decimal("0.021")),
        (5120000, None, Decimal("0.0275"), Decimal("0.021")),
    ]


def test_a_new_volume_discount_is_a_price_cut_for_heavy_users_only(changes):
    (change,) = changes("s3_volume_discount")

    assert change.kind is Kind.CHEAPER
    assert [step.usage_from for step in price_steps(change.old_tiers, change.new_tiers)] == [
        25_000_000_000,
        100_000_000_000,
    ]


def test_cheaper_for_some_and_dearer_for_others():
    old = [Tier(0, 100, Decimal("2")), Tier(100, None, Decimal("1"))]
    new = [Tier(0, None, Decimal("1.5"))]

    assert compare_tiers(old, new) is Kind.MIXED


def test_a_tier_split_in_two_at_the_same_price_is_no_change():
    old = [Tier(0, None, Decimal("2"))]
    new = [Tier(0, 100, Decimal("2")), Tier(100, None, Decimal("2"))]

    assert compare_tiers(old, new) is None


# --- same item, another ID: must not be reported as a change ---------------------


def test_region_prefix_dropped(changes):
    assert kinds(changes("s3_prefix_dropped")) == {Kind.REKEYED: 4}


def test_usage_type_renamed(changes):
    (change,) = changes("cloudwatch_renamed")

    assert change.kind is Kind.REKEYED
    assert change.usage_type == "USE1-CW:RUM-events"


def test_operation_dropped(changes):
    assert kinds(changes("s3_operation_dropped")) == {Kind.REKEYED: 2}


def test_glacier_requests_split_by_operation_when_deep_archive_launched(changes):
    found = {c.operation: c.kind for c in changes("s3_glacier_split")}

    assert found == {
        "S3-GlacierTransition": Kind.REKEYED,
        "RestoreObject": Kind.REKEYED,
        # Deep Archive went on sale that week at the same price. It is new.
        "S3-GDATransition": Kind.NEW,
    }


def test_new_id_and_a_1000_times_lower_number_is_not_a_price_cut(changes):
    (change,) = changes("s3_listing_fixed")

    assert change.kind is Kind.UNCLEAR
    assert only_price(change.old_tiers) == 1000 * only_price(change.new_tiers)


def test_only_the_unit_label_changed(changes):
    (change,) = changes("glue_unit_label")

    assert change.kind is Kind.RELABELLED
    assert (change.old_unit, change.unit) == ("DPU-Hour", "M-DPU-Hour")


def test_unit_and_number_changed_together(price_lists):
    before, after = price_lists("s3_price_cut")
    for sku, item in after.items.items():
        rates = {key: replace(rate, unit="TB") for key, rate in item.rates.items()}
        after.items[sku] = replace(item, rates=rates)

    assert Kind.CHEAPER not in kinds(find_changes([before, after]))
    assert kinds(find_changes([before, after]))[Kind.UNCLEAR] == 5


def test_an_item_listed_twice_is_counted_once(files):
    before, after = files("cloudwatch_listed_twice")
    assert len(after.rows) == 2
    cut = [replace(row, price_usd=row.price_usd / 2) for row in after.rows]

    assert kinds(find_changes(build_price_lists([*before.rows, *cut]))) == {Kind.CHEAPER: 1}


# --- what is on sale -------------------------------------------------------------


def test_glue_6_is_new_and_the_old_price_did_not_move(changes):
    found = changes("glue_6_arrives")

    assert kinds(found) == {Kind.NEW: 2}
    assert "USE1-ETL-DPU-Hour" not in {c.usage_type for c in found}


def test_data_transfer_rows_that_moved_to_their_own_file_are_not_removed_items(changes):
    assert changes("s3_transfer_moved_out") == []


def test_contracts_withdrawn(changes):
    found = changes("redshift_contracts_end")

    assert set(kinds(found)) == {Kind.REMOVED}
    assert all(c.term.startswith("Reserved") for c in found)
    assert all(c.new_tiers == () and c.old_tiers for c in found)


def test_an_item_that_left_and_came_back_under_a_new_id(changes):
    found = [c for c in changes("redshift_ra3_returns") if c.usage_type.endswith("ra3.large")]
    on_demand = [c for c in found if c.term == "On demand"]
    contracts = [c for c in found if c.term != "On demand"]

    assert [c.kind for c in on_demand] == [Kind.REMOVED, Kind.RETURNED]
    assert on_demand[1].old_sku == on_demand[0].sku != on_demand[1].sku
    assert only_price(on_demand[1].old_tiers) == only_price(on_demand[1].new_tiers)
    # Its contracts had never been listed before, and the item had.
    assert {c.kind for c in contracts} == {Kind.NEW}
    assert all(c.first_listed_at < c.published_at for c in contracts)


def test_free_allowance_raised(changes):
    (change,) = changes("cloudwatch_allowance")

    assert change.kind is Kind.ALLOWANCE
    assert (change.old_tiers[0].tier_to, change.new_tiers[0].tier_to) == (100, 74000)


def test_nothing_changed(price_lists):
    before, _ = price_lists("s3_price_cut")

    assert find_changes([before, before]) == []
    assert find_changes([before]) == []
    assert find_changes([]) == []
