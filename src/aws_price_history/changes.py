"""Work out what really changed between two versions of a price list.

Comparing numbers is the easy part. The hard part is knowing when two lines are
the same thing. AWS sometimes adds or drops a region prefix, renames a usage
type, or splits a volume tier. Compared line by line, that looks like one item
leaving and another arriving, or like a price that moved when nothing did.

So this works in two steps:
  1. decide which items in the old and the new list are the same thing;
  2. compare what each one costs, at every usage level.

Nothing here reads files or tables, which keeps the rules easy to test.
"""

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from itertools import pairwise
from typing import NamedTuple

from .config import USAGE_PREFIX
from .parse import PriceRow


class Kind(StrEnum):
    # The price of something that was already on sale.
    CHEAPER = "cheaper"
    DEARER = "dearer"
    MIXED = "mixed"  # cheaper at some usage levels, dearer at others
    ALLOWANCE = "allowance"  # a free allowance grew or shrank
    # What is on sale.
    NEW = "new"
    REMOVED = "removed"
    RETURNED = "returned"  # left the list earlier and is back
    # The number moved together with the ID or the unit, so it can't be trusted
    # as a price change. Usually AWS correcting its own list.
    UNCLEAR = "unclear"
    # Not changes at all. Kept so that "why isn't this reported?" has an answer.
    REKEYED = "rekeyed"  # same item, same price, new ID
    RELABELLED = "relabelled"  # same item, same number, new unit label


PRICE_MOVES = (Kind.CHEAPER, Kind.DEARER, Kind.MIXED)
NOT_CHANGES = (Kind.REKEYED, Kind.RELABELLED)


class Tier(NamedTuple):
    tier_from: int
    tier_to: int | None  # None means no upper limit
    price_usd: Decimal


@dataclass(frozen=True)
class Rate:
    """One charge of one item, such as the hourly rate of a 1-year contract."""

    unit: str
    tiers: tuple[Tier, ...]
    description: str
    effective_date: date


@dataclass(frozen=True)
class Item:
    """One thing AWS sells, with every way to pay for it."""

    sku: str
    usage_type: str
    operation: str
    rates: dict[tuple[str, str], Rate]  # (term, charge) -> rate

    @property
    def plain_usage_type(self) -> str:
        return self.usage_type.removeprefix(USAGE_PREFIX)

    @property
    def name(self) -> tuple[str, str]:
        """Identifies the item even when AWS gives it a new ID."""
        return self.plain_usage_type, self.operation

    @property
    def prices(self) -> dict:
        return {key: (rate.unit, rate.tiers) for key, rate in self.rates.items()}

    @property
    def wording(self) -> dict:
        return {key: rate.description for key, rate in self.rates.items()}

    @property
    def wording_names_a_price(self) -> bool:
        """False for stock phrases such as "Global", which many items share."""
        return any("$" in text or "USD" in text for text in self.wording.values())


@dataclass(frozen=True)
class PriceList:
    """One published version of one service's price list."""

    service: str
    version: str
    published_at: datetime
    items: dict[str, Item]  # sku -> item


@dataclass(frozen=True)
class Change:
    kind: Kind
    service: str
    version: str
    previous_version: str
    published_at: datetime
    first_listed_at: datetime  # when this item was first seen, under any ID
    effective_date: date | None  # when AWS says the new price applies from
    sku: str
    old_sku: str | None  # set when the item came from another ID
    usage_type: str
    operation: str
    term: str
    charge: str
    unit: str
    old_unit: str | None
    description: str
    old_tiers: tuple[Tier, ...]
    new_tiers: tuple[Tier, ...]


def build_price_lists(rows: Iterable[PriceRow]) -> list[PriceList]:
    """Group the flat rows of one service back into price lists, oldest first."""
    by_version = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
    for row in rows:
        by_version[row.version][row.sku][row.term, row.charge].append(row)

    price_lists = []
    for version, by_sku in sorted(by_version.items()):
        items = {}
        for sku, by_rate in sorted(by_sku.items()):
            rates = {}
            for key, lines in by_rate.items():
                lines.sort(key=lambda row: row.tier_from)
                first = lines[0]
                rates[key] = Rate(
                    unit=first.unit,
                    tiers=tuple(Tier(r.tier_from, r.tier_to, r.price_usd) for r in lines),
                    description=first.description,
                    effective_date=first.effective_date,
                )
            items[sku] = Item(sku, first.usage_type, first.operation, rates)
        price_lists.append(PriceList(first.service, version, first.published_at, drop_twins(items)))
    return price_lists


def drop_twins(items: dict[str, Item]) -> dict[str, Item]:
    """Keep one of two items that differ only in the region prefix.

    CloudWatch has listed log ingestion and log storage twice since 2017, with
    and without the prefix, at the same price. Without this step one price cut
    would be reported as two.
    """
    kept, seen = {}, set()
    for item in sorted(items.values(), key=lambda item: item.usage_type.startswith(USAGE_PREFIX)):
        fingerprint = (item.name, frozenset(item.prices.items()))
        if fingerprint not in seen:
            seen.add(fingerprint)
            kept[item.sku] = item
    return kept


def find_changes(history: Sequence[PriceList]) -> list[Change]:
    """Compare every version of one service with the version before it."""
    if not history:
        return []
    changes = []
    first_listed = {item.name: history[0].published_at for item in history[0].items.values()}
    gone = {}  # (name, term and charge) -> (sku, rate), for rates that left the list

    for before, after in pairwise(history):
        renamed = match_renamed(
            leaving={sku: old for sku, old in before.items.items() if sku not in after.items},
            arriving={sku: new for sku, new in after.items.items() if sku not in before.items},
        )
        # For every item in the new list, the same item in the old list (if any).
        former = {sku: before.items[sku] for sku in after.items if sku in before.items}
        former |= {new: before.items[old] for old, news in renamed.items() for new in news}

        for sku, new in after.items.items():
            old = former.get(sku)
            if old:
                first_listed[new.name] = first_listed[old.name]
            else:
                first_listed.setdefault(new.name, after.published_at)

            for key, rate in new.rates.items():
                if old and key in old.rates:
                    old_sku, old_rate = old.sku, old.rates[key]
                    kind = compare_rates(old_rate, rate, renamed=old_sku != sku)
                elif (new.name, key) in gone:
                    old_sku, old_rate = gone.pop((new.name, key))
                    kind = Kind.RETURNED
                else:
                    old_sku, old_rate = None, None
                    kind = Kind.NEW
                if kind:
                    listed = first_listed[new.name]
                    changes.append(
                        describe(kind, before, after, listed, new, key, old_sku, old_rate, rate)
                    )

        for sku, old in before.items.items():
            now = [after.items[new] for new in renamed.get(sku, [sku]) if new in after.items]
            for key, rate in old.rates.items():
                if not any(key in item.rates for item in now):
                    gone[old.name, key] = (sku, rate)
                    listed = first_listed[old.name]
                    changes.append(
                        describe(Kind.REMOVED, before, after, listed, old, key, sku, rate, None)
                    )
    return changes


def describe(
    kind: Kind,
    before: PriceList,
    after: PriceList,
    first_listed_at: datetime,
    item: Item,
    key: tuple[str, str],
    old_sku: str | None,
    old: Rate | None,
    new: Rate | None,
) -> Change:
    shown = new or old
    return Change(
        kind=kind,
        service=after.service,
        version=after.version,
        previous_version=before.version,
        published_at=after.published_at,
        first_listed_at=first_listed_at,
        effective_date=new.effective_date if new else None,
        sku=item.sku,
        old_sku=old_sku if old_sku != item.sku else None,
        usage_type=item.usage_type,
        operation=item.operation,
        term=key[0],
        charge=key[1],
        unit=shown.unit,
        old_unit=old.unit if old else None,
        description=shown.description,
        old_tiers=old.tiers if old else (),
        new_tiers=new.tiers if new else (),
    )


def match_renamed(leaving: dict[str, Item], arriving: dict[str, Item]) -> dict[str, list[str]]:
    """Pair items that left with items that arrived, when both are the same thing.

    The rules run from strongest to weakest evidence, and an item stops at the
    first rule that finds it a partner. That matters: when AWS split "Glacier
    requests" by operation, the two lines with the old wording were the old
    item, and a third line at the same price really was new.
    """
    rules = (
        # Only the region prefix differs.
        lambda old, new: old.name == new.name,
        # AWS describes both in the same words, at the same price.
        lambda old, new: (
            old.wording == new.wording and old.wording_names_a_price and old.prices == new.prices
        ),
        # Same usage type at the same price, filed under another operation.
        lambda old, new: old.plain_usage_type == new.plain_usage_type and old.prices == new.prices,
    )
    pairs = {}
    for old_sku, old in leaving.items():
        for is_same in rules:
            partners = sorted(sku for sku, new in arriving.items() if is_same(old, new))
            if partners:
                pairs[old_sku] = partners
                break
    return pairs


def compare_rates(old: Rate, new: Rate, renamed: bool) -> Kind | None:
    """What happened to one rate, or None if nothing did."""
    move = compare_tiers(old.tiers, new.tiers)
    if move and (renamed or old.unit != new.unit):
        return Kind.UNCLEAR
    if move:
        return move
    if renamed:
        return Kind.REKEYED
    if old.unit != new.unit:
        return Kind.RELABELLED
    return None


def compare_tiers(old: Sequence[Tier], new: Sequence[Tier]) -> Kind | None:
    """Compare the price per unit at every usage level.

    AWS sometimes redraws volume tiers. Comparing tier by tier would then report
    tiers removed and tiers added. Comparing the price at each usage level gives
    the answer a customer cares about: is this cheaper for me or not?
    """
    changed = price_steps(old, new)
    lower = any(after < before for _, _, before, after in changed)
    higher = any(after > before for _, _, before, after in changed)
    if lower and higher:
        return Kind.MIXED
    if lower:
        return Kind.CHEAPER
    if higher:
        return Kind.DEARER
    if (old[0].tier_from, old[-1].tier_to) != (new[0].tier_from, new[-1].tier_to):
        return Kind.ALLOWANCE
    return None


class PriceStep(NamedTuple):
    usage_from: int
    usage_to: int | None
    before: Decimal
    after: Decimal


def price_steps(old: Sequence[Tier], new: Sequence[Tier]) -> list[PriceStep]:
    """The usage levels where the price differs, with the price before and after."""
    # A price only changes where a tier begins or ends, so checking each of
    # those points covers every usage level.
    starts_and_ends = {edge for tier in (*old, *new) for edge in (tier.tier_from, tier.tier_to)}
    edges = sorted(starts_and_ends - {None})
    steps = []
    for i, start in enumerate(edges):
        before, after = price_at(old, start), price_at(new, start)
        if before is None or after is None or before == after:
            continue
        end = edges[i + 1] if i + 1 < len(edges) else None
        steps.append(PriceStep(start, end, before, after))
    return steps


def price_at(tiers: Sequence[Tier], usage: int) -> Decimal | None:
    for tier in tiers:
        if tier.tier_from <= usage and (tier.tier_to is None or usage < tier.tier_to):
            return tier.price_usd
    return None
