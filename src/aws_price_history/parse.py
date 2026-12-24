"""Turn one AWS price list file into flat, typed rows.

A price list is nested four deep: product -> contract -> price line -> currency.
Each row here is one price line: one tier of one charge of one item.
"""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal


@dataclass(frozen=True)
class PriceRow:
    service: str
    version: str
    published_at: datetime
    sku: str  # AWS's ID for the item
    usage_type: str
    operation: str
    product_family: str | None
    term: str  # "On demand", or a contract such as "Reserved 1yr No Upfront"
    charge: str  # "usage", or "upfront" for the one-off fee of a contract
    unit: str
    tier_from: int
    tier_to: int | None  # None means no upper limit
    price_usd: Decimal
    effective_date: date
    description: str


@dataclass(frozen=True)
class PriceFile:
    service: str
    version: str
    published_at: datetime
    rows: list[PriceRow]
    skipped_other_service: int
    skipped_other_currency: int


def parse(raw: dict) -> PriceFile:
    service, version = raw["offerCode"], raw["version"]
    published_at = datetime.fromisoformat(raw["publicationDate"])
    rows = []
    other_service = other_currency = 0

    for term_type, offers_by_sku in raw["terms"].items():
        for sku, offers in offers_by_sku.items():
            product = raw["products"][sku]
            attributes = product["attributes"]
            for offer in offers.values():
                for line in offer["priceDimensions"].values():
                    # Until March 2019 the S3, Redshift and Step Functions files
                    # also held copies of the data transfer price list. Each copy
                    # still names the service it belongs to.
                    if attributes["servicecode"] != service:
                        other_service += 1
                        continue
                    # One CloudWatch version listed its free tier in yuan as well.
                    if "USD" not in line["pricePerUnit"]:
                        other_currency += 1
                        continue
                    rows.append(
                        PriceRow(
                            service=service,
                            version=version,
                            published_at=published_at,
                            sku=sku,
                            usage_type=attributes["usagetype"],
                            operation=attributes.get("operation", ""),
                            product_family=product.get("productFamily"),
                            term=term_name(term_type, offer.get("termAttributes") or {}),
                            charge="upfront" if line["unit"] == "Quantity" else "usage",
                            unit=line["unit"],
                            tier_from=int(line.get("beginRange", 0)),
                            tier_to=upper_limit(line.get("endRange", "Inf")),
                            price_usd=Decimal(line["pricePerUnit"]["USD"]),
                            effective_date=datetime.fromisoformat(offer["effectiveDate"]).date(),
                            description=line["description"],
                        )
                    )

    # An empty list would read as "everything was removed". Stop instead.
    if not rows:
        raise ValueError(f"{service} {version}: no prices in the file")
    check_no_duplicates(service, version, rows)
    return PriceFile(service, version, published_at, rows, other_service, other_currency)


def term_name(term_type: str, attributes: dict) -> str:
    if term_type == "OnDemand":
        return "On demand"
    parts = [term_type, attributes["LeaseContractLength"], attributes["PurchaseOption"]]
    # Files before October 2016 leave the class out. Those contracts are "standard".
    if attributes.get("OfferingClass", "standard") != "standard":
        parts.append(attributes["OfferingClass"])
    return " ".join(parts)


def upper_limit(end_range: str) -> int | None:
    return None if end_range == "Inf" else int(end_range)


def check_no_duplicates(service: str, version: str, rows: list[PriceRow]) -> None:
    """Every later step relies on this key being unique, so stop if it is not."""
    seen = set()
    for row in rows:
        key = (row.sku, row.term, row.charge, row.tier_from)
        if key in seen:
            raise ValueError(f"{service} {version}: two prices for {key}")
        seen.add(key)
