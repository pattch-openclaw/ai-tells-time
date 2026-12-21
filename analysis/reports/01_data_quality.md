# WS1 — Data quality report

## Coverage vs expected cadence

- days with data: 76 (expected span Aug 7 → Oct 26 minus outages)
- days below full cadence for any provider: 10

Days below expected cadence (local=1440, externals=288/day):

| day                 |   claude |   gemini |   local |   openai |
|:--------------------|---------:|---------:|--------:|---------:|
| 2026-08-07 00:00:00 |      110 |      110 |     540 |      110 |
| 2026-08-30 00:00:00 |      226 |      226 |    1130 |      226 |
| 2026-09-05 00:00:00 |       82 |       82 |     410 |       82 |
| 2026-09-06 00:00:00 |      288 |      288 |    1438 |      288 |
| 2026-09-17 00:00:00 |      287 |      287 |    1439 |      287 |
| 2026-09-22 00:00:00 |      288 |      288 |    1439 |      288 |
| 2026-10-06 00:00:00 |      288 |      288 |    1439 |      288 |
| 2026-10-16 00:00:00 |      287 |      287 |    1433 |      287 |
| 2026-10-17 00:00:00 |      285 |      285 |    1427 |      285 |
| 2026-10-26 00:00:00 |      225 |      225 |    1125 |      225 |

## Sub-hour+ gaps (>90 min between consecutive rows of a provider)

| provider_family   | gap_start                        | gap_end                          |   gap_minutes |
|:------------------|:---------------------------------|:---------------------------------|--------------:|
| claude            | 2026-08-30 18:48:00.001003+00:00 | 2026-09-05 17:10:05.274605+00:00 |       8542.09 |
| gemini            | 2026-08-30 18:48:00.001003+00:00 | 2026-09-05 17:10:05.274605+00:00 |       8542.09 |
| openai            | 2026-08-30 18:48:00.001003+00:00 | 2026-09-05 17:10:05.274605+00:00 |       8542.09 |
| local             | 2026-08-30 18:49:00.003408+00:00 | 2026-09-05 17:10:05.274605+00:00 |       8541.09 |

## Anomalies

- duplicate (timestamp, provider) rows: 0
- successful rows with NULL parsed_time/offset: 0
- rows where is_accurate disagrees with |guessed_offset_minutes| ≤ 5: 0

## Image-reference integrity (vs data/backup/ai-tells-time-images.zip)

- distinct frames referenced by the dataset: 106,861
- PNGs in the archive: 110,839
- referenced but missing from archive: 0
- archived but never referenced (e.g. recording-outage periods): 3,978

## Image-side validity screen (degenerate frames)

- frames scanned: 110,839 (from cache; delete data/frame_stats.csv to rescan)
- luminance: mean of per-frame means 99.3 (range 37.0–173.6); per-frame std range 25.1–81.9
- degenerate frames (std<10 or >0.9 extreme pixels or mean outside [20, 235]): 0
- degenerate frames referenced by kept rows (invalid rows): 0

## Failure inventory

| provider_family   |   failures |   pct_of_provider |
|:------------------|-----------:|------------------:|
| claude            |        154 |            72.3   |
| gemini            |         58 |            27.23  |
| openai            |          1 |             0.469 |

## Verdict

- dataset clean for downstream work: YES
