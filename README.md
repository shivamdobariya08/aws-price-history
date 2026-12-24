# AWS price history

AWS publishes a price list for every service and keeps the old versions online. This project loads every version for seven data services, keeps the full history in Apache Iceberg tables, and writes one page a week that says what got cheaper or dearer, what is new and what is gone.

The page is [docs/index.html](docs/index.html). It covers Glue, Athena, MWAA, Step Functions, Redshift, S3 and CloudWatch in US East (N. Virginia).

## Run it

You need [uv](https://docs.astral.sh/uv/). You do not need an AWS account, Java or Docker.

```sh
uv run aws-price-history                                   # the last full week
uv run aws-price-history --week 2025-W15 --page old.html   # an earlier week
uv run pytest                                              # needs no internet
```

The first run downloads everything. Later runs only fetch versions that are new.

## What the data says (24 December 2026)

| | |
|---|---|
| Price list versions | 323, the oldest from 9 December 2015 |
| Price rows | 28,460 |
| Prices that fell | 35, in 10 versions |
| Prices that rose | 0 |
| New items | 560 |
| Items that left the list or lost a contract option | 26 |
| Same item under a new ID or label, not counted | 22 |
| First run, from an empty folder | 19 to 32 s, most of it downloading 40 MB |
| Later run with nothing new | 3 to 5 s |

Prices of existing items rarely move, so the new items matter more. Glue's ETL job price has been $0.44 per DPU-hour in all 42 versions since August 2017. In October 2026 Glue 6.0 jobs arrived as a separate item at $0.308, and in November a Graviton one at $0.277. A tracker that only follows existing prices shows nothing for Glue.

## How it works

1. **Fetch.** List the versions of each service and download the JSON files that are not in `data/raw` yet.
2. **Load.** Turn each file into one row per price line and write the rows to `prices`.
3. **Compare.** Compare each version with the one before it and write the result to `price_changes`.
4. **Write the page.**

The rules for step 3 are in [changes.py](src/aws_price_history/changes.py). First decide which items in two versions are the same thing, then compare what each costs at every usage level. An item that only lost its `USE1-` prefix or got a new ID is not a change. If the number moved together with the ID or the unit, it is shown as unclear and not counted.

The reasons behind the design are in [DECISIONS.md](DECISIONS.md).

### The tables

| Iceberg table | One row is |
|---|---|
| `prices` | one price line of one version, as AWS published it (partitioned by service) |
| `price_list_versions` | one loaded file: its address, checksum, and how many rows were kept and skipped |
| `price_changes` | one change between a version and the one before it |

To look inside, run `uv run python` after a first run:

```python
from pathlib import Path
from aws_price_history.tables import PriceTables

tables = PriceTables(Path("data/warehouse"))
glue = tables.prices.scan("unit = 'DPU-Hour' and version = '20261215191914'")
for row in glue.to_arrow().to_pylist():
    print(row["price_usd"], row["description"])
```

## The weekly run

[weekly.yml](.github/workflows/weekly.yml) is a GitHub Actions job. Every Monday it runs the tests, rebuilds the page, commits it and publishes it with GitHub Pages. If a test or the run fails, last week's page stays up. To switch publishing on, open Settings > Pages and set the source to "GitHub Actions".

It has not run on GitHub yet. Its commands were run on Ubuntu 24.04, with a local repository in place of GitHub.

## How it was checked

- 73 tests cover the parser, the change rules, the tables, the page and the whole command. They use small samples cut from real AWS files.
- [check_against_csv.py](tests/check_against_csv.py) downloads AWS's CSV files, which the pipeline does not use, and compares them with separate code. On 24 December 2026 all 814 rows in `price_changes` matched, and all 35 prices that differ under the same ID were reported.

## Known limits

- Seven services and one region.
- No price rise appears in this data. That rule is only tested with real samples played backwards.
- An item that leaves one price list is reported as removed, even if AWS moved it to another list.
- It assumes AWS never edits a version after publishing it.
- Iceberg is more than 28,460 rows need. It is here to make reloads safe, and to learn it.
- Iceberg stores absolute paths. If the folder moves, delete `data/warehouse` and run again.
- GitHub switches off scheduled jobs in a public repository after 60 days without activity, and does not say whether the job's own commits count.

## Related work

[CostPulse](https://costpulse.io/aws-price-changes/) already publishes AWS price rises and cuts from the same price lists, for every service and region. This project is much narrower. It differs in also reporting new and removed items, and in having its code and rules open to read.

This project is not made or checked by AWS. If a price here differs from an AWS pricing page, the pricing page is right.

## Licence

The code is under the [MIT licence](LICENSE). The prices and their descriptions come from AWS.
