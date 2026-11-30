# Final working-code cache replay

All stores were fresh. Only frozen candidate API responses were used; no network or real key was used. Rejected responses remain explicit failure fixtures outside the success cache and are rejected again by the same transport before the native fallback runs.

| PMID | Result | Raw semantic digest equal | Curated semantic digest equal | Cache replays |
|---|---|---|---|---:|
| 42389160 | matched | True | True | 100 |
| 39796706 | matched | True | True | 383 |
| 41257737 | matched | True | True | 160 |

Working code remained unchanged: True. Actual API cost: $0. This checks implementation consistency, not scientific correctness or gold recall/precision.
