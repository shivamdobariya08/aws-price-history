"""Talk to AWS: find out which price list versions exist, and download them.

The files are public and need no AWS account. Each version has its own URL and
a timestamp for a name, so a version that is already on disk is never fetched
again.
"""

import json
from pathlib import Path

import urllib3

from .config import AWS, REGION

WORKERS = 8


def connect() -> urllib3.PoolManager:
    """One connection pool, safe to share between download threads."""
    return urllib3.PoolManager(
        maxsize=WORKERS,
        timeout=urllib3.Timeout(connect=10, read=60),
        retries=urllib3.Retry(
            total=5, backoff_factor=1, status_forcelist=(429, 500, 502, 503, 504)
        ),
    )


def fetch(http: urllib3.PoolManager, url: str) -> bytes:
    response = http.request("GET", url)
    if response.status != 200:
        raise RuntimeError(f"AWS answered {response.status} for {url}")
    return response.data


def list_versions(http: urllib3.PoolManager, service: str) -> list[str]:
    """Every published version of one service's price list, oldest first."""
    index = json.loads(fetch(http, f"{AWS}/offers/v1.0/aws/{service}/index.json"))
    return sorted(index["versions"])


def price_file_url(service: str, version: str, file_type: str = "json") -> str:
    return f"{AWS}/offers/v1.0/aws/{service}/{version}/{REGION}/index.{file_type}"


def raw_path(raw: Path, service: str, version: str) -> Path:
    return raw / service / f"{version}.json"


def download(http: urllib3.PoolManager, raw: Path, service: str, version: str) -> int:
    """Save one price list exactly as AWS serves it. Returns its size in bytes."""
    body = fetch(http, price_file_url(service, version))
    if json.loads(body)["version"] != version:
        raise ValueError(f"{service} {version}: the file says it is another version")

    # Write to a side file first. If the run is cut off here, no half-written
    # price list is left behind under the real name.
    target = raw_path(raw, service, version)
    target.parent.mkdir(parents=True, exist_ok=True)
    unfinished = target.with_suffix(".part")
    unfinished.write_bytes(body)
    unfinished.replace(target)
    return len(body)
