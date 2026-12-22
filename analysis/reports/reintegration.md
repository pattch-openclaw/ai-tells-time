# Data re-integration — inspection log

## Row accounting

| statistic                                                      | value   |
| -------------------------------------------------------------- | ------- |
| prod rows                                                      | 53,366  |
| dev rows                                                       | 117,624 |
| canonical (kept)                                               | 170,989 |
| dropped (non-main providers + rows without an image reference) | 1       |

## Provider inventory (expected: exactly four main providers)

| provider_family |      n | first_ts                         | last_ts                          | failures | accuracy |
| :-------------- | -----: | :------------------------------- | :------------------------------- | -------: | -------: |
| local           | 106861 | 2026-08-07T15:00:54.478825+00:00 | 2026-10-26T18:44:00.002795+00:00 |        0 |   0.4412 |
| claude          |  21376 | 2026-08-07T15:00:54.478825+00:00 | 2026-10-26T18:42:00.002654+00:00 |      154 |   0.1073 |
| gemini          |  21376 | 2026-08-07T15:00:54.478825+00:00 | 2026-10-26T18:42:00.002654+00:00 |       58 |   0.4686 |
| openai          |  21376 | 2026-08-07T15:00:54.478825+00:00 | 2026-10-26T18:42:00.002654+00:00 |        1 |   0.0465 |

- unexpected providers: none

## Dropped rows

Filter rules (in `src/ai_tells_analysis/db.py`): a row is kept only if its `provider_family` is one of the four main providers **and** it references a captured frame (`captured_image_filename IS NOT NULL`). Every dropped row and its reason(s):

| source_db |  id | provider_family | reference_system_time     | time_guess | captured_image_filename | drop_reasons                              |
| :-------- | --: | :-------------- | :------------------------ | :--------- | :---------------------- | :---------------------------------------- |
| dev       |   2 | local           | 2026-08-06T10:45:00+00:00 | 3:15       |                         | no image reference (not a stream capture) |

## Seam check (prod ends Aug 30; dev real data starts Sep 5)

| statistic                                                | value |
| -------------------------------------------------------- | ----- |
| duplicate (timestamp, provider) pairs across the two DBs | 0     |

## Timestamp format variants (rows whose stored string lacks a fractional part)

| source_db | provider_family | ts_raw                    |
| :-------- | :-------------- | :------------------------ |
| dev       | local           | 2026-08-06T10:45:00+00:00 |
| dev       | local           | 2026-09-28T17:52:00+00:00 |
| dev       | local           | 2026-10-06T13:02:00+00:00 |
| dev       | local           | 2026-10-14T20:50:00+00:00 |
| dev       | local           | 2026-10-19T23:33:00+00:00 |

## Image references

| statistic                           | value   |
| ----------------------------------- | ------- |
| distinct frame filenames referenced | 106,861 |

(Full membership check against the zip belongs to the data-quality workstream; PLAN.md §2 already established all prod refs exist.)

## Canonical DB export

Dry run: no DB written. Re-run with `--write` to export `data/ingest/canonical_inference.db`

## Verdict

- dataset trusted: YES
