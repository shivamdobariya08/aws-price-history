"""The one command: fetch what is new, update the tables, write the page."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter

from . import source
from .changes import build_price_lists, find_changes
from .config import SERVICES
from .page import Totals, Week, headline, render
from .tables import PriceTables


def main() -> None:
    parser = argparse.ArgumentParser(prog="aws-price-history", description=__doc__)
    parser.add_argument(
        "--week",
        type=Week.parse,
        help="the week to report on, such as 2025-W15 (default: the last full week)",
    )
    parser.add_argument("--data", type=Path, default=Path("data"), help="default: data")
    parser.add_argument(
        "--page", type=Path, default=Path("docs/index.html"), help="default: docs/index.html"
    )
    args = parser.parse_args()
    run(args.data, args.page, args.week)


def run(data: Path, page: Path, week: Week | None = None) -> None:
    started = perf_counter()
    raw = data / "raw"
    now = datetime.now(UTC)

    # 1. Fetch the files that are not on disk yet.
    http = source.connect()
    listed = {service: source.list_versions(http, service) for service in SERVICES}
    missing = [
        (service, version)
        for service, versions in listed.items()
        for version in versions
        if not source.raw_path(raw, service, version).exists()
    ]
    with ThreadPoolExecutor(source.WORKERS) as pool:
        sizes = list(pool.map(lambda job: source.download(http, raw, *job), missing))
    fetched = perf_counter()
    print(f"AWS lists {sum(map(len, listed.values())):,} versions of {len(SERVICES)} price lists.")
    print(
        f"Downloaded {len(sizes):,} files, {sum(sizes) / 1e6:.1f} MB, in {fetched - started:.1f} s."
    )

    # 2. Load the versions that are not in the tables yet.
    tables = PriceTables(data / "warehouse")
    rows = loaded = 0
    for service, versions in listed.items():
        new = sorted(set(versions) - tables.loaded_versions(service))
        if new:
            rows += tables.load(raw, service, new)
            loaded += len(new)
    done = perf_counter()
    print(f"Loaded {loaded:,} new versions, {rows:,} price rows, in {done - fetched:.1f} s.")

    # 3. Work out the changes from the full history, every time. It takes about a
    #    second, and a better rule then corrects the past as well.
    changes = [
        change
        for service in SERVICES
        for change in find_changes(build_price_lists(tables.read_prices(service)))
    ]
    tables.save_changes(changes)
    kinds = Counter(change.kind.value for change in changes)
    print(
        "Changes in the full history: "
        + ", ".join(f"{n} {kind}" for kind, n in kinds.most_common())
    )

    # 4. Write the page.
    week = week or Week.last_full(now)
    changes = tables.read_changes()
    loads = tables.read_versions()
    totals = Totals(
        versions=len(loads),
        rows=sum(row["price_rows"] for row in loads),
        first=min(row["published_at"] for row in loads),
    )
    page.parent.mkdir(parents=True, exist_ok=True)
    page.write_text(render(changes, totals, week, now), encoding="utf-8", newline="\n")
    this_week = [c for c in changes if Week.containing(c.published_at) == week]
    print(f"Wrote {page} for {week.code}: {headline(this_week)}")
    print(f"Finished in {perf_counter() - started:.1f} s.")


if __name__ == "__main__":
    main()
