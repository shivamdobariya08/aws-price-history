"""Turn the list of changes into one plain HTML page.

This module decides what to say; templates/page.html.j2 decides how it looks.
A week runs from Monday to Sunday in UTC and is dated by when AWS published the
price list, because that is the first moment anyone could have known.
"""

from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from jinja2 import Environment, PackageLoader, StrictUndefined

from .changes import NOT_CHANGES, PRICE_MOVES, Change, Kind, Tier, price_steps
from .config import REGION_NAME, SERVICES
from .source import price_file_url

# How many weeks back the page lists in full.
EARLIER_WEEKS = 52

# Headings, in the order they appear.
HEADINGS = {
    Kind.DEARER: "Dearer",
    Kind.CHEAPER: "Cheaper",
    Kind.MIXED: "Cheaper for some, dearer for others",
    Kind.ALLOWANCE: "Free allowance changed",
    Kind.NEW: "New",
    Kind.RETURNED: "Back in the list",
    Kind.REMOVED: "Removed",
    Kind.UNCLEAR: "Unclear",
    Kind.REKEYED: "Same item, new ID",
    Kind.RELABELLED: "Same item, new unit label",
}

# Wording that AWS puts on many items, so it says nothing about this one.
STOCK_PHRASES = ("Global", "Upfront Fee")

# Units that are counted one by one, as (one, many).
COUNTED_UNITS = {
    "API Calls": ("API call", "API calls"),
    "API Requests": ("request", "requests"),
    "Events": ("event", "events"),
    "Metric Update": ("metric update", "metric updates"),
    "Obj-Month": ("object-month", "object-months"),
    "Objects": ("object", "objects"),
    "Observations": ("observation", "observations"),
    "Request": ("request", "requests"),
    "Requests": ("request", "requests"),
    "Signals": ("signal", "signals"),
    "StateTransitions": ("state transition", "state transitions"),
    "Tag-Mo": ("tag-month", "tag-months"),
    "Units": ("unit", "units"),
    "Updates": ("update", "updates"),
}

# Plainer names for some other units. A unit that is not here is shown as is.
PLAIN_UNITS = {
    "1000000 Flow-Hours": "1 million flow-hours",
    "ACU-Hours": "ACU-hour",
    "DPU-Hour": "DPU-hour",
    "GB-Mo": "GB-month",
    "GigaBytes": "GB",
    "Gigabyte Month": "GB-month",
    "Hours": "hour",
    "Hrs": "hour",
    "M-DPU-Hour": "M-DPU-hour",
    "Month": "month",
    "RPU-Hr": "RPU-hour",
    "Terabytes": "TB",
    "hours": "hour",
    "minutes": "minute",
    "seconds": "second",
    "vCPU-Hours": "vCPU-hour",
}


@dataclass(frozen=True, order=True)
class Week:
    start: date  # a Monday

    @classmethod
    def parse(cls, text: str) -> "Week":
        """Read an ISO week such as 2025-W15."""
        return cls(datetime.strptime(f"{text}-1", "%G-W%V-%u").date())

    @classmethod
    def containing(cls, moment: datetime) -> "Week":
        day = moment.astimezone(UTC).date()
        return cls(day - timedelta(days=day.weekday()))

    @classmethod
    def last_full(cls, now: datetime) -> "Week":
        return cls(cls.containing(now).start - timedelta(weeks=1))

    @property
    def end(self) -> date:
        return self.start + timedelta(days=6)

    @property
    def code(self) -> str:
        return self.start.strftime("%G-W%V")

    @property
    def title(self) -> str:
        return f"Week {self.start.isocalendar().week}, {self.start.isocalendar().year}"

    @property
    def days(self) -> str:
        if self.start.month == self.end.month:
            return f"{self.start.day} to {day_text(self.end)}"
        if self.start.year == self.end.year:
            return f"{self.start.day} {self.start:%B} to {day_text(self.end)}"
        return f"{day_text(self.start)} to {day_text(self.end)}"


@dataclass(frozen=True)
class Move:
    """A price before and after, at one usage level."""

    usage: str
    before: str
    after: str
    percent: str


@dataclass(frozen=True)
class Line:
    """One entry on the page. It has either moves or prices."""

    kind: Kind
    title: str
    code: str
    moves: list[Move] = field(default_factory=list)
    prices: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Publication:
    """The changes that one version of one price list brought."""

    service: str
    published: str
    applies_from: str
    before_url: str
    after_url: str
    groups: list[tuple[str, list[Line]]]  # (heading, lines)
    free: list[str]  # new items listed at $0, by usage type


@dataclass(frozen=True)
class Totals:
    versions: int
    rows: int
    first: datetime


def render(changes: Iterable[Change], totals: Totals, week: Week, now: datetime) -> str:
    known = [c for c in changes if c.published_at.astimezone(UTC).date() <= week.end]
    by_week = defaultdict(list)
    for change in known:
        if change.kind not in NOT_CHANGES:
            by_week[Week.containing(change.published_at)].append(change)

    this_week = by_week[week]
    oldest = week.start - timedelta(weeks=EARLIER_WEEKS)
    earlier = sorted((w for w in by_week if oldest <= w.start < week.start), reverse=True)
    moves = [c for c in known if c.kind in PRICE_MOVES]
    moved_this_week = any(c.kind in PRICE_MOVES for c in this_week)

    environment = Environment(
        loader=PackageLoader("aws_price_history"),
        autoescape=True,
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
    )
    return environment.get_template("page.html.j2").render(
        week=week,
        headline=headline(this_week),
        last_move=day_text(max(c.published_at for c in moves))
        if moves and not moved_this_week
        else None,
        this_week=publications(this_week),
        earlier=[(w, sentences(facts(by_week[w])), publications(by_week[w])) for w in earlier],
        moves=publications(moves),
        moves_text=sentences(facts(moves)),
        any_rise=any(c.kind in (Kind.DEARER, Kind.MIXED) for c in moves),
        unclear=publications(c for c in known if c.kind is Kind.UNCLEAR),
        not_changes=publications(c for c in known if c.kind in NOT_CHANGES),
        totals=totals,
        first_day=day_text(totals.first),
        services=list(SERVICES.values()),
        region=REGION_NAME,
        built=day_text(now),
    )


# --- what a week comes down to ---------------------------------------------------


def headline(changes: Sequence[Change]) -> str:
    """The answer to "did anything get cheaper or dearer?", then the rest."""
    parts = facts(changes)
    if not parts:
        return "Nothing changed."
    if not any(c.kind in PRICE_MOVES for c in changes):
        parts.insert(0, "No existing price moved")
    return sentences(parts)


def facts(changes: Iterable[Change]) -> list[str]:
    """What happened, most important first.

    Price moves are counted one by one. Everything else is counted by item,
    because one new item can bring a dozen contract prices.
    """
    changes = [c for c in changes if c.kind not in NOT_CHANGES]

    def items(kind: Kind) -> set:
        return {(c.service, c.sku) for c in changes if c.kind is kind}

    kinds = Counter(c.kind for c in changes)
    moved = [
        f"{count(kinds[kind], 'price')} {what}"
        for kind, what in (
            (Kind.DEARER, "rose"),
            (Kind.CHEAPER, "fell"),
            (Kind.MIXED, "rose at some usage levels and fell at others"),
        )
        if kinds[kind]
    ]
    parts = [join(moved)] if moved else []

    new = [c for c in changes if c.kind is Kind.NEW]
    first_seen = {(c.service, c.sku) for c in new if c.first_listed_at == c.published_at}
    if first_seen:
        priced = {(c.service, c.sku) for c in new if any(t.price_usd for t in c.new_tiers)}
        free = len(first_seen - priced)
        verb = "was" if len(first_seen) == 1 else "were"
        text = f"{count(len(first_seen), 'new item')} {verb} listed"
        if free:
            text += " at $0" if free == len(first_seen) else f", {free} of them at $0"
        parts.append(text)

    rest = (
        (len(items(Kind.NEW) - first_seen), "item", "got new contract options"),
        (len(items(Kind.RETURNED)), "item", "came back"),
        (len(items(Kind.REMOVED)), "item", "left the list or lost a contract option"),
        (len(items(Kind.ALLOWANCE)), "free allowance", "changed"),
        (len(items(Kind.UNCLEAR)), "listing", "changed in a way that is unclear"),
    )
    return parts + [f"{count(number, noun)} {what}" for number, noun, what in rest if number]


def sentences(parts: Sequence[str]) -> str:
    return "".join(f"{part}. " for part in parts).strip()


def publications(changes: Iterable[Change]) -> list[Publication]:
    """Group changes by the price list version that brought them, newest first."""
    by_version = defaultdict(list)
    for change in changes:
        by_version[change.published_at, change.service].append(change)
    newest_first = sorted(by_version, reverse=True)
    return [publication(by_version[key]) for key in newest_first]


def publication(changes: Sequence[Change]) -> Publication:
    """Turn the changes of one price list version into headings and lines."""
    changes = sorted(changes, key=lambda c: (c.usage_type, c.operation))
    priced = {c.sku for c in changes if any(t.price_usd for t in c.new_tiers)}
    groups, free = [], set()
    for kind, heading in HEADINGS.items():
        some = [c for c in changes if c.kind is kind]
        if kind is Kind.NEW:
            free = {c.usage_type for c in some if c.sku not in priced}
            lines = sale_lines(c for c in some if c.sku in priced)
        elif kind is Kind.REMOVED:
            lines = sale_lines(some)
        elif kind in NOT_CHANGES:
            lines = [same_item_line(c) for c in some]
        else:
            lines = [move_line(c) for c in some]
        if lines:
            groups.append((heading, lines))

    first = changes[0]
    return Publication(
        service=SERVICES[first.service],
        published=day_text(first.published_at),
        applies_from=applies_from(changes),
        before_url=price_file_url(first.service, first.previous_version, "csv"),
        after_url=price_file_url(first.service, first.version, "csv"),
        groups=groups,
        free=sorted(free),
    )


def applies_from(changes: Sequence[Change]) -> str:
    """When the prices start, if that is not simply the day they were published."""
    published = changes[0].published_at.astimezone(UTC).date()
    starts = sorted({c.effective_date for c in changes if c.effective_date})
    if starts in ([], [published]):
        return ""
    text = "Applies from " + " or ".join(day_text(day) for day in starts)
    return f"{text}." if len(starts) == 1 else f"{text}, depending on the item."


# --- entries ---------------------------------------------------------------------


def line(change: Change, **details) -> Line:
    return Line(
        kind=change.kind,
        title=title(change),
        code=" / ".join(filter(None, (change.usage_type, change.operation))),
        **details,
    )


def move_line(change: Change) -> Line:
    """An entry with a price before and a price after."""
    notes = []
    if change.term != "On demand":
        notes.append(change.term + (", upfront fee" if change.charge == "upfront" else ""))
    listed_for = (change.published_at - change.first_listed_at).days
    if change.kind in PRICE_MOVES and listed_for < 31:
        notes.append(f"First listed only {listed_for} days earlier, so this may be a correction.")

    old, new = change.old_tiers, change.new_tiers
    unit, old_unit = change.unit, change.old_unit
    same_unit = unit == old_unit
    scale = scale_for([t.price_usd for t in (*old, *new)], unit) if same_unit else 1
    steps = price_steps(old, new)
    if steps:
        whole_range = len(steps) == 1 and steps[0].usage_from == 0 and steps[0].usage_to is None
        moves = [
            Move(
                usage="" if whole_range else usage_text(step.usage_from, step.usage_to, unit),
                before=price_text(step.before, old_unit, scale),
                after=price_text(step.after, unit, scale),
                percent=percent_text(step.before, step.after),
            )
            for step in steps
        ]
    else:
        # Same price before and after: a free allowance, or an item that is back.
        moves = [
            Move(
                usage="",
                before=" ".join(tier_texts(old, old_unit, scale)),
                after=" ".join(tier_texts(new, unit, scale)),
                percent="",
            )
        ]
    return line(change, moves=moves, notes=notes)


def same_item_line(change: Change) -> Line:
    if change.kind is Kind.RELABELLED:
        why = f"Unit label changed from {change.old_unit} to {change.unit}."
    else:
        why = f"New ID {change.sku}, was {change.old_sku}."
    return line(change, notes=[why], prices=tier_texts(change.new_tiers, change.unit))


def sale_lines(changes: Iterable[Change]) -> list[Line]:
    """Entries for items that went on sale or left, one per item.

    An item can bring a dozen contract prices, so those are listed under it.
    Items that differ only in the operation, such as one charge listed for eight
    database engines, share an entry.
    """
    by_item = defaultdict(list)
    for change in changes:
        by_item[change.sku].append(change)

    alike = defaultdict(list)
    for item in by_item.values():
        item.sort(key=lambda c: (c.term != "On demand", c.term, c.charge != "usage"))
        prices = tuple((c.term, c.charge, c.unit, c.old_tiers, c.new_tiers) for c in item)
        alike[item[0].usage_type, prices].append(item)

    lines = []
    for same in alike.values():
        item = same[0]
        first = item[0]
        prices = []
        contracts = defaultdict(list)
        for change in item:
            texts = tier_texts(change.new_tiers or change.old_tiers, change.unit)
            if change.term == "On demand":
                prices += texts
            elif any(t.price_usd for t in change.new_tiers or change.old_tiers):
                contracts[change.term].append(
                    texts[0].removesuffix(" per Quantity") + " upfront"
                    if change.charge == "upfront"
                    else texts[0]
                )
        prices += [f"{term}: {' + '.join(texts)}" for term, texts in contracts.items()]
        notes = []
        if len(same) > 1:
            others = join(sorted(other[0].operation or other[0].usage_type for other in same[1:]))
            notes.append(f"Same price for {others}.")
        lines.append(line(first, prices=prices, notes=notes))
    return lines


def title(change: Change) -> str:
    """AWS's own wording, without the region that the whole page is about."""
    if change.description in STOCK_PHRASES:
        return change.usage_type
    text = change.description.strip()
    for region in (" in US East (N. Virginia)", " - US East (Northern Virginia)"):
        text = text.removesuffix(region)
    return text


# --- numbers and dates -----------------------------------------------------------


def scale_for(prices: Iterable[Decimal], unit: str) -> int:
    """$0.0000004 per request is unreadable; $0.40 per million is not."""
    smallest = min((price for price in prices if price), default=None)
    if smallest is None or unit not in COUNTED_UNITS or smallest >= Decimal("0.001"):
        return 1
    return 1_000 if smallest * 1_000 >= Decimal("0.001") else 1_000_000


def price_text(price: Decimal, unit: str, scale: int = 1) -> str:
    if unit in COUNTED_UNITS:
        one, many = COUNTED_UNITS[unit]
        name = {1: one, 1_000: f"1,000 {many}", 1_000_000: f"1 million {many}"}[scale]
    else:
        name = PLAIN_UNITS.get(unit, unit)
    return f"{usd(price * scale)} per {name}"


def usd(amount: Decimal) -> str:
    whole, _, cents = f"{amount.normalize():f}".partition(".")
    return f"${int(whole):,}.{cents.ljust(2, '0')}"


def percent_text(before: Decimal, after: Decimal) -> str:
    if not after:
        return "now free"
    if not before:
        return "was free"
    percent = (after - before) / before * 100
    return f"{percent:+.1f}%".replace("-", "\N{MINUS SIGN}")


def tier_texts(tiers: Sequence[Tier], unit: str, scale: int | None = None) -> list[str]:
    scale = scale or scale_for((t.price_usd for t in tiers), unit)
    texts = []
    for tier in tiers:
        usage = usage_text(tier.tier_from, tier.tier_to, unit)
        price = price_text(tier.price_usd, unit, scale)
        texts.append(f"{usage}: {price}" if usage else price)
    return texts


def usage_text(start: int, end: int | None, unit: str) -> str:
    if end is None:
        return f"Over {amount_text(start, unit)}" if start else ""
    if start == 0:
        return f"First {amount_text(end, unit)}"
    return f"{amount_text(start, unit)} to {amount_text(end, unit)}"


def amount_text(amount: int, unit: str) -> str:
    if unit in ("GB", "GB-Mo", "Gigabyte Month"):
        # AWS counts 1,024 GB to the TB.
        return f"{amount // 1024:,} TB" if amount % 1024 == 0 else f"{amount:,} GB"
    for size, word in ((10**9, "billion"), (10**6, "million")):
        if amount >= size and amount % size == 0:
            return f"{amount // size:,} {word}"
    return f"{amount:,}"


def day_text(moment: date | datetime) -> str:
    if isinstance(moment, datetime):
        moment = moment.astimezone(UTC).date()
    return f"{moment.day} {moment:%B %Y}"


def count(number: int, noun: str) -> str:
    return f"{number:,} {noun}{'' if number == 1 else 's'}"


def join(words: Sequence[str]) -> str:
    *start, last = words
    return f"{', '.join(start)} and {last}" if start else last
