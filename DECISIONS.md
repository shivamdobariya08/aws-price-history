# Decisions

**Report new and removed items, not only price moves.** Only 10 of 323 versions moved an existing price, and CostPulse already publishes price moves. The news is mostly in new items. Rejected: adding every other service except EC2 and RDS (about 4,200 versions, over 2 GB), because each service brings its own odd cases.

**PyIceberg, not Spark.** All the raw data is 40 MB. Plain Python loads it in a few seconds, and anyone can run it without Java or Docker. Spark would be the choice for all services and regions, or to use `MERGE INTO`.

**Keep every row of every version, not SCD type 2.** Loading a version never touches the rows of another one, so a reload is safe. Changes are worked out from the full history on each run, so a better rule also corrects the past. Type 2 would be smaller and quicker to ask "what did this cost on that date", but a matching mistake would end up inside the history.

**Mark a version as loaded only after its prices are in.** Iceberg commits one table at a time. If a run dies in between, the next run loads the same versions again and overwrites them, so nothing is doubled.

**Match items by usage type and operation, not only by AWS's ID.** AWS gave 21 items a new ID at the same price. By ID alone, each would be reported as one item removed and one added.

**Compare the price at each usage level, not tier by tier.** AWS redraws volume tiers. In January 2023 S3 Storage Lens got cheaper only above 25 billion objects, which a tier-by-tier comparison reads as new tiers instead of a price cut.

**Keep a class for "unclear".** In June 2024 the price of one S3 request type became 1,000 times smaller at the moment its ID changed. That looks like AWS fixing its list, so the page shows it but does not count it.

**Date a week by when AWS published the list.** AWS often publishes a price after the date it applies from: 30 of the 35 cuts came later, by up to 30 days.

**Skip copies of other price lists.** Until March 2019 the S3, Redshift and Step Functions files also held data transfer prices (5,141 lines). They belong to another service. Eight lines in yuan are skipped too.

**SQLite as the Iceberg catalog.** It is one file and nothing has to be running. Several writers at once would need a real catalog, such as Glue.

**The weekly job starts from nothing.** AWS keeps every version online, so loading all of them again takes 6 seconds on GitHub's machine and needs no storage, no AWS account and no secrets. Rejected: keeping the tables in GitHub's cache, which drops anything unused for 7 days, and keeping them in S3, which needs an account and credentials.

**The weekly job commits the page as well as publishing it.** Every past page stays in the Git history, and the repository always shows the latest one. The price is that the job needs write access to the repository.
