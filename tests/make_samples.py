"""Cut the small test samples out of the real price lists.

Run once after a full load:  uv run python tests/make_samples.py
Each sample keeps AWS's own structure and numbers. Only the products that the
test does not need are left out.
"""

import json
from pathlib import Path

RAW = Path("data/raw")
SAMPLES = Path(__file__).parent / "samples"

# name: (service, versions to keep, usage types to keep)
# A single version means "that version and the one before it".
WANTED = {
    "glue_6_arrives": (
        "AWSGlue",
        ["20261001231729"],
        ["USE1-ETL-DPU-Hour", "USE1-ETL-DPU-Hour-Gen2", "USE1-ETL-Flex-DPU-Hour-Gen2"],
    ),
    "glue_unit_label": ("AWSGlue", ["20261130201019"], ["USE1-ETL-M-DPU-Hour-Gen2"]),
    "s3_price_cut": (
        "AmazonS3",
        ["20250410204625"],
        [
            "TimedStorage-XZ-ByteHrs",
            "Requests-XZ-Tier1",
            "Requests-XZ-Tier2",
            "Upload-XZ",
            "Retrieval-XZ",
            "TimedStorage-ByteHrs",
        ],
    ),
    "s3_tiers_redrawn": (
        "AmazonS3",
        ["20161212202051"],
        ["TimedStorage-ByteHrs", "DataTransfer-Out-Bytes"],
    ),
    "s3_volume_discount": ("AmazonS3", ["20230123170643"], ["USE1-StorageLens-ObjCount"]),
    "s3_prefix_dropped": (
        "AmazonS3",
        ["20210708122740"],
        [
            "USE1-TimedStorage-INT-AA-ByteHrs",
            "TimedStorage-INT-AA-ByteHrs",
            "USE1-TimedStorage-INT-DAA-ByteHrs",
            "TimedStorage-INT-DAA-ByteHrs",
        ],
    ),
    "s3_operation_dropped": (
        "AmazonS3",
        ["20251022211455"],
        ["Vectors-Request-Tier1", "Vectors-Request-Tier2"],
    ),
    "s3_glacier_split": ("AmazonS3", ["20190329180643"], ["Requests-Tier3"]),
    "s3_listing_fixed": (
        "AmazonS3",
        ["20240615001341"],
        ["USE1-AdditionalRequest-INT", "AdditionalRequest-INT"],
    ),
    "s3_transfer_moved_out": (
        "AmazonS3",
        ["20190312224723"],
        ["DataTransfer-Out-Bytes", "USE1-USE2-AWS-Out-Bytes", "TimedStorage-ByteHrs"],
    ),
    "cloudwatch_renamed": (
        "AmazonCloudWatch",
        ["20220225171708"],
        ["USE1-CW:RUM-event", "USE1-CW:RUM-events"],
    ),
    "cloudwatch_listed_twice": (
        "AmazonCloudWatch",
        ["20261217171758"],
        ["TimedStorage-ByteHrs", "USE1-TimedStorage-ByteHrs"],
    ),
    "cloudwatch_yuan": ("AmazonCloudWatch", ["20200729045800"], ["Global-CW:AlarmMonitorUsage"]),
    "cloudwatch_allowance": (
        "AmazonCloudWatch",
        ["20231003183444"],
        ["Global-CW:InternetMonitor-CityNetwork"],
    ),
    "redshift_contracts_end": ("AmazonRedshift", ["20240520152916"], ["Node:dc2.large"]),
    "redshift_ra3_returns": (
        "AmazonRedshift",
        ["20240729222632", "20240828154322", "20241002033959"],
        ["USE1-Node:ra3.large", "Node:ra3.large", "Node:ra3.xlplus"],
    ),
}


def cut(price_list: dict, usage_types: list[str]) -> dict:
    products = {
        sku: product
        for sku, product in price_list["products"].items()
        if product["attributes"]["usagetype"] in usage_types
    }
    terms = {
        term_type: {sku: offers for sku, offers in by_sku.items() if sku in products}
        for term_type, by_sku in price_list["terms"].items()
    }
    header = {
        k: v for k, v in price_list.items() if k not in ("products", "terms", "attributesList")
    }
    return header | {"products": products, "terms": terms}


def main() -> None:
    for name, (service, versions, usage_types) in WANTED.items():
        published = sorted(path.stem for path in (RAW / service).glob("*.json"))
        if len(versions) == 1:
            versions = [published[published.index(versions[0]) - 1], versions[0]]
        folder = SAMPLES / name
        folder.mkdir(parents=True, exist_ok=True)
        for version in versions:
            full = json.loads((RAW / service / f"{version}.json").read_bytes())
            text = json.dumps(cut(full, usage_types), indent=1)
            (folder / f"{version}.json").write_text(text + "\n", encoding="utf-8", newline="\n")
        print(name, *versions)


if __name__ == "__main__":
    main()
