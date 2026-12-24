"""Check every reported change against AWS's CSV files, with separate code.

The pipeline reads AWS's JSON files. This script downloads the CSV file of every
version instead and shares no parsing code with the pipeline. It needs a finished
run and an internet connection, so it is not part of the test suite:

    uv run python tests/check_against_csv.py
"""

import csv
import sys
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from itertools import pairwise
from pathlib import Path

import urllib3

from aws_price_history.tables import PriceTables

URL = "https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/{}/{}/us-east-1/index.csv"
http = urllib3.PoolManager(maxsize=8, retries=urllib3.Retry(5, backoff_factor=1))


def read(service: str, version: str) -> dict:
    """(sku, term, charge) -> {(tier start, price)}"""
    response = http.request("GET", URL.format(service, version))
    assert response.status == 200, (service, version, response.status)
    lines = response.data.decode("utf-8-sig").splitlines()
    header = next(i for i, line in enumerate(lines) if line.startswith('"SKU"'))
    prices = defaultdict(set)
    for row in csv.DictReader(lines[header:]):
        if row["Currency"] != "USD" or row["serviceCode"] != service:
            continue
        term = "On demand"
        if row["TermType"] == "Reserved":
            words = ["Reserved", row["LeaseContractLength"], row["PurchaseOption"]]
            # Files before October 2016 have no such column.
            if row.get("OfferingClass", "") not in ("", "standard"):
                words.append(row["OfferingClass"])
            term = " ".join(words)
        charge = "upfront" if row["Unit"] == "Quantity" else "usage"
        start = int(row["StartingRange"] or 0)
        prices[row["SKU"], term, charge].add((start, Decimal(row["PricePerUnit"])))
    return dict(prices)


def main(data: Path) -> int:
    tables = PriceTables(data / "warehouse")
    versions = sorted((row["service"], row["version"]) for row in tables.read_versions())
    with ThreadPoolExecutor(8) as pool:
        files = dict(zip(versions, pool.map(lambda key: read(*key), versions), strict=True))

    wrong, checked, reported = [], Counter(), set()
    for c in tables.read_changes():
        rate = (c.term, c.charge)
        before = files[c.service, c.previous_version].get((c.old_sku or c.sku, *rate), set())
        after = files[c.service, c.version].get((c.sku, *rate), set())
        old, new = ({(t.tier_from, t.price_usd) for t in x} for x in (c.old_tiers, c.new_tiers))
        # An item that came back is compared with a version further back.
        if after != new or (before != old and c.kind != "returned"):
            wrong.append(c)
        checked[c.kind.value] += 1
        reported.add((c.service, c.version, c.sku, *rate))
    print(f"{checked.total()} changes checked against {len(files)} CSV files: {dict(checked)}")
    print(f"Do not match: {len(wrong)}")
    for c in wrong[:20]:
        print("  ", c.kind.value, c.service, c.version, c.usage_type, c.operation, c.term, c.charge)

    # The other way round: a price that differs under the same ID must be reported.
    differ = [
        (service, new, *key)
        for (service, old), (next_service, new) in pairwise(versions)
        if service == next_service
        for key, prices in files[service, new].items()
        if key in files[service, old] and files[service, old][key] != prices
    ]
    missed = [entry for entry in differ if entry not in reported]
    print(f"Prices that differ under the same ID: {len(differ)}, not reported: {len(missed)}")
    for entry in missed[:20]:
        print("  ", *entry)
    return 1 if wrong or missed else 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1] if len(sys.argv) > 1 else "data")))
