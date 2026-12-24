"""The three Iceberg tables, and everything that reads or writes them.

  prices               every price line of every version, as AWS published it
  price_list_versions  one row per loaded version: what was read, and when
  price_changes        what changed, worked out from `prices`

`prices` is the history and is only ever added to. `price_changes` can be thrown
away and rebuilt from it at any time.

The catalog is a SQLite file, so nothing has to be running. Iceberg keeps
absolute paths in its metadata: if the folder moves, delete the warehouse and
run again.
"""

import hashlib
import json
import warnings
from collections.abc import Iterable
from dataclasses import asdict, fields
from datetime import UTC, datetime
from operator import itemgetter
from pathlib import Path

import pyarrow as pa
from pyiceberg.catalog.sql import SqlCatalog
from pyiceberg.expressions import And, EqualTo, In
from pyiceberg.partitioning import PartitionField, PartitionSpec
from pyiceberg.schema import Schema
from pyiceberg.table import Table
from pyiceberg.transforms import IdentityTransform
from pyiceberg.types import (
    DateType,
    DecimalType,
    ListType,
    LongType,
    NestedField,
    StringType,
    StructType,
    TimestamptzType,
)

from .changes import Change, Kind, Tier
from .parse import PriceRow, parse
from .source import price_file_url, raw_path

NAMESPACE = "aws_prices"

# AWS publishes at most 10 decimals. Prices are never stored as floats.
PRICE = DecimalType(20, 10)


def column(number: int, name: str, kind, doc: str = "", required: bool = True) -> NestedField:
    return NestedField(number, name, kind, doc=doc or None, required=required)


PRICES = Schema(
    column(1, "service", StringType(), "AWS service code"),
    column(2, "version", StringType(), "AWS's name for the version: a UTC timestamp"),
    column(3, "published_at", TimestamptzType(), "when AWS published the version"),
    column(4, "sku", StringType(), "AWS's ID for the item"),
    column(5, "usage_type", StringType()),
    column(6, "operation", StringType()),
    column(7, "product_family", StringType(), required=False),
    column(8, "term", StringType(), "'On demand' or a contract, such as 'Reserved 1yr No Upfront'"),
    column(9, "charge", StringType(), "'usage', or 'upfront' for the one-off fee of a contract"),
    column(10, "unit", StringType()),
    column(11, "tier_from", LongType(), "the tier starts at this many units a month"),
    column(12, "tier_to", LongType(), "and ends here; empty means no upper limit", required=False),
    column(13, "price_usd", PRICE, "price per unit"),
    column(14, "effective_date", DateType(), "when AWS says the price applies from"),
    column(15, "description", StringType(), "AWS's own wording"),
)

VERSIONS = Schema(
    column(1, "service", StringType()),
    column(2, "version", StringType()),
    column(3, "published_at", TimestamptzType()),
    column(4, "source_url", StringType()),
    column(5, "file_bytes", LongType()),
    column(6, "file_sha256", StringType()),
    column(7, "price_rows", LongType(), "rows written to `prices`"),
    column(8, "skipped_other_service", LongType(), "copies of another service's price list"),
    column(9, "skipped_other_currency", LongType(), "lines not priced in US dollars"),
    column(10, "loaded_at", TimestamptzType()),
)


def tiers(number: int, name: str, doc: str) -> NestedField:
    tier = StructType(
        column(number + 2, "tier_from", LongType()),
        column(number + 3, "tier_to", LongType(), required=False),
        column(number + 4, "price_usd", PRICE),
    )
    return column(number, name, ListType(number + 1, tier, element_required=True), doc)


CHANGES = Schema(
    column(1, "kind", StringType(), "one of: " + ", ".join(Kind)),
    column(2, "service", StringType()),
    column(3, "version", StringType(), "the version that brought the change"),
    column(4, "previous_version", StringType(), "the version it was compared with"),
    column(5, "published_at", TimestamptzType()),
    column(6, "first_listed_at", TimestamptzType(), "when the item was first seen, under any ID"),
    column(7, "effective_date", DateType(), "when the new price applies from", required=False),
    column(8, "sku", StringType()),
    column(9, "old_sku", StringType(), "set when the item had another ID before", required=False),
    column(10, "usage_type", StringType()),
    column(11, "operation", StringType()),
    column(12, "term", StringType()),
    column(13, "charge", StringType()),
    column(14, "unit", StringType()),
    column(15, "old_unit", StringType(), required=False),
    column(16, "description", StringType()),
    tiers(17, "old_tiers", "price per tier before; empty for new items"),
    tiers(22, "new_tiers", "price per tier now; empty for removed items"),
)


class PriceTables:
    def __init__(self, warehouse: Path) -> None:
        warehouse.mkdir(parents=True, exist_ok=True)
        # On Windows, PyIceberg accepts C:/folder but not file:///C:/folder.
        home = warehouse.resolve().as_posix()
        catalog = SqlCatalog("local", uri=f"sqlite:///{home}/catalog.db", warehouse=home)
        catalog.create_namespace_if_not_exists(NAMESPACE)

        by_service = PartitionSpec(
            PartitionField(
                source_id=1, field_id=1000, transform=IdentityTransform(), name="service"
            )
        )
        self.prices = catalog.create_table_if_not_exists(
            f"{NAMESPACE}.prices", PRICES, partition_spec=by_service
        )
        self.versions = catalog.create_table_if_not_exists(
            f"{NAMESPACE}.price_list_versions", VERSIONS
        )
        self.changes = catalog.create_table_if_not_exists(f"{NAMESPACE}.price_changes", CHANGES)

    def loaded_versions(self, service: str) -> set[str]:
        found = self.versions.scan(EqualTo("service", service), selected_fields=("version",))
        return set(found.to_arrow()["version"].to_pylist())

    def load(self, raw: Path, service: str, versions: list[str]) -> int:
        """Add versions of one service. Returns the number of price rows written.

        Safe to repeat. Iceberg commits one table at a time, so the order counts:
        prices first, then the rows that mark the versions as loaded. If the run
        dies in between, the next run loads the same versions again, and the
        overwrite replaces the first attempt instead of adding to it.
        """
        price_rows, version_rows = [], []
        for version in versions:
            body = raw_path(raw, service, version).read_bytes()
            file = parse(json.loads(body))
            price_rows += [asdict(row) for row in file.rows]
            version_rows.append(
                {
                    "service": service,
                    "version": version,
                    "published_at": file.published_at,
                    "source_url": price_file_url(service, version),
                    "file_bytes": len(body),
                    "file_sha256": hashlib.sha256(body).hexdigest(),
                    "price_rows": len(file.rows),
                    "skipped_other_service": file.skipped_other_service,
                    "skipped_other_currency": file.skipped_other_currency,
                    "loaded_at": datetime.now(UTC),
                }
            )
        these = And(EqualTo("service", service), In("version", versions))
        overwrite(self.prices, price_rows, these)
        overwrite(self.versions, version_rows, these)
        return len(price_rows)

    def read_prices(self, service: str) -> list[PriceRow]:
        found = self.prices.scan(EqualTo("service", service)).to_arrow()
        return [PriceRow(**row) for row in found.to_pylist()]

    def read_versions(self) -> list[dict]:
        return self.versions.scan().to_arrow().to_pylist()

    def save_changes(self, changes: Iterable[Change]) -> bool:
        """Replace the changes table, unless it already says the same."""
        order = itemgetter("service", "version", "sku", "term", "charge")
        rows = sorted((change_to_row(change) for change in changes), key=order)
        if rows == sorted(self.changes.scan().to_arrow().to_pylist(), key=order):
            return False
        overwrite(self.changes, rows)
        return True

    def read_changes(self) -> list[Change]:
        return [row_to_change(row) for row in self.changes.scan().to_arrow().to_pylist()]


def overwrite(table: Table, rows: list[dict], where=None) -> None:
    # Iceberg gives columns their final IDs when the table is created, so the
    # rows must be built from the table's schema, not from the one above.
    data = pa.Table.from_pylist(rows, schema=table.schema().as_arrow())
    with warnings.catch_warnings():
        # The normal case: there was nothing to replace.
        warnings.filterwarnings("ignore", message="Delete operation did not match any records")
        if where is None:
            table.overwrite(data)
        else:
            table.overwrite(data, overwrite_filter=where)


def change_to_row(change: Change) -> dict:
    row = {field.name: getattr(change, field.name) for field in fields(change)}
    return row | {
        "kind": change.kind.value,
        "old_tiers": [tier._asdict() for tier in change.old_tiers],
        "new_tiers": [tier._asdict() for tier in change.new_tiers],
    }


def row_to_change(row: dict) -> Change:
    return Change(
        **row
        | {
            "kind": Kind(row["kind"]),
            "old_tiers": tuple(Tier(**tier) for tier in row["old_tiers"]),
            "new_tiers": tuple(Tier(**tier) for tier in row["new_tiers"]),
        }
    )
