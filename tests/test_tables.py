"""The Iceberg tables: nothing lost, nothing doubled, safe to run again."""

import shutil
from collections import Counter
from pathlib import Path

import pytest

from aws_price_history import tables as tables_module
from aws_price_history.tables import PriceTables

SAMPLES = Path(__file__).parent / "samples"


@pytest.fixture
def tables(tmp_path):
    return PriceTables(tmp_path / "warehouse")


@pytest.fixture
def glue(raw):
    """The two Glue versions, oldest first."""
    return sorted(path.stem for path in (raw / "AWSGlue").glob("*.json"))


@pytest.fixture
def glue_rows(files):
    return Counter(row for file in files("glue_6_arrives") for row in file.rows)


def test_prices_come_back_exactly_as_parsed(raw, tables, glue, files, glue_rows):
    s3 = sorted(path.stem for path in (raw / "AmazonS3").glob("*.json"))
    written = tables.load(raw, "AWSGlue", glue) + tables.load(raw, "AmazonS3", s3)
    s3_rows = Counter(row for file in files("s3_price_cut") for row in file.rows)

    assert Counter(tables.read_prices("AWSGlue")) == glue_rows
    assert Counter(tables.read_prices("AmazonS3")) == s3_rows
    assert written == glue_rows.total() + s3_rows.total()


def test_loading_a_new_version_keeps_the_old_one(raw, tables, glue, glue_rows):
    for version in glue:
        tables.load(raw, "AWSGlue", [version])

    assert tables.loaded_versions("AWSGlue") == set(glue)
    assert Counter(tables.read_prices("AWSGlue")) == glue_rows


def test_loading_the_same_versions_twice_does_not_double_them(raw, tables, glue, glue_rows):
    tables.load(raw, "AWSGlue", glue)
    tables.load(raw, "AWSGlue", glue)

    assert Counter(tables.read_prices("AWSGlue")) == glue_rows
    assert [row["version"] for row in tables.read_versions()].count(glue[0]) == 1


def test_a_run_that_dies_halfway_is_repaired_by_the_next_one(
    raw, tables, glue, glue_rows, monkeypatch
):
    overwrite = tables_module.overwrite

    def die_at_the_second_table(table, *rest):
        if table is tables.versions:
            raise RuntimeError("power cut")
        overwrite(table, *rest)

    with monkeypatch.context() as patch:
        patch.setattr(tables_module, "overwrite", die_at_the_second_table)
        with pytest.raises(RuntimeError, match="power cut"):
            tables.load(raw, "AWSGlue", glue)

    # The prices are in, but nothing says so. The next run therefore loads them again.
    assert tables.read_prices("AWSGlue") != []
    assert tables.loaded_versions("AWSGlue") == set()
    tables.load(raw, "AWSGlue", glue)
    assert Counter(tables.read_prices("AWSGlue")) == glue_rows


def test_each_load_records_what_it_read_and_what_it_skipped(tmp_path, tables, files):
    # This version still held copies of the data transfer price list.
    before, _ = files("s3_transfer_moved_out")
    shutil.copytree(SAMPLES / "s3_transfer_moved_out", tmp_path / "AmazonS3")
    tables.load(tmp_path, "AmazonS3", [before.version])

    (row,) = tables.read_versions()
    assert row["price_rows"] == len(before.rows)
    assert row["skipped_other_service"] == before.skipped_other_service > 0
    assert row["file_bytes"] == (tmp_path / "AmazonS3" / f"{before.version}.json").stat().st_size
    assert row["source_url"].endswith(f"/AmazonS3/{before.version}/us-east-1/index.json")


def test_changes_come_back_exactly_as_found(tables, changes):
    # New, removed, returned, contracts, volume tiers and no upper limit.
    found = changes("redshift_ra3_returns") + changes("s3_tiers_redrawn")
    tables.save_changes(found)

    assert Counter(tables.read_changes()) == Counter(found)


def test_the_same_changes_are_not_written_again(tables, changes):
    found = changes("glue_6_arrives")

    assert tables.save_changes(found) is True
    snapshots = len(tables.changes.snapshots())
    assert tables.save_changes(reversed(found)) is False
    assert len(tables.changes.snapshots()) == snapshots


def test_a_better_rule_replaces_what_was_found_before(tables, changes):
    tables.save_changes(changes("glue_6_arrives") + changes("s3_price_cut"))
    tables.save_changes(changes("s3_price_cut"))

    assert Counter(tables.read_changes()) == Counter(changes("s3_price_cut"))


def test_the_tables_are_still_there_the_next_day(raw, tables, glue, glue_rows, tmp_path):
    tables.load(raw, "AWSGlue", glue)
    opened_again = PriceTables(tmp_path / "warehouse")

    assert opened_again.loaded_versions("AWSGlue") == set(glue)
    assert Counter(opened_again.read_prices("AWSGlue")) == glue_rows
