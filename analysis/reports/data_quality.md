# Data quality report

## Coverage

| statistic                                                | value |
| -------------------------------------------------------- | ----- |
| days of data                                             | 76    |
| days at full cadence (local 1440/day, externals 288/day) | 66    |
| large-gap days                                           | 2     |
| near-full days                                           | 8     |

Short days: 2 large-gap days (2026-08-07, 2026-09-05); 8 near-full days, missing at most 315 rows (local, 2026-10-26).

![Inference rows per day by provider](data_quality/rows_per_day.png)

## Gaps (>90 min)

- Aug 30 → Sep 05: 5.9 days, all 4 providers (documented stream outage)

## Integrity

| statistic                                                    | value   |
| ------------------------------------------------------------ | ------- |
| duplicate (timestamp, provider) rows                         | 0       |
| repeat (provider, image) inferences                          | 0       |
| successful rows with NULL parsed_time/offset                 | 0       |
| is_accurate inconsistent with \|offset\| ≤ 5                 | 0       |
| referenced frames missing from the image archive             | 0       |
| frames referenced                                            | 106,861 |
| archived frames unreferenced (e.g. recording-outage periods) | 3,978   |

## Image validity screen

| statistic                        | value   |
| -------------------------------- | ------- |
| frames scanned                   | 110,839 |
| degenerate (near-uniform) frames | 0       |
| referenced by kept rows          | 0       |

## Failures

| statistic         | value                           |
| ----------------- | ------------------------------- |
| failed inferences | 213                             |
| by provider       | claude 154, gemini 58, openai 1 |

## Verdict

- dataset clean for downstream work: YES
