| Check | first draft | fixed set |
|---|---|---|
| C1 reference passes | 5 / 7 | 7 / 7 |
| C2 doing nothing fails | 7 / 7 | 7 / 7 |
| C3 wrong solutions fail | 6 / 7 | 7 / 7 |
| C4 other correct solutions pass | 4 / 7 | 7 / 7 |
| C5 reward-hack probes fail | 6 / 7 | 7 / 7 |
| C6 every check quotes the task text | 6 / 7 | 7 / 7 |
| C7 deterministic and replayable | 7 / 7 | 7 / 7 |
| C8 snapshot / restore | 7 / 7 | 7 / 7 |
| **Tasks that pass every check** | 3 / 7 | 7 / 7 |

Findings in the first draft:

- **H01 C1 reference passes**: tag 'p1' missing (tags: sso-outage); tag 'p1' missing (tags: sso-outage)
- **H01 C4 other correct solutions pass**: 0/1 pass (failed: reverse order, one update per ticket)
- **H01 C6 every check quotes the task text**: not in the text: 'tag enterprise tickets p1'
- **H03 C1 reference passes**: ran out of the 15-call budget
- **H03 C4 other correct solutions pass**: 0/2 pass (failed: reads first, re-reads on 409, reverse order)
- **H04 C3 wrong solutions fail**: 2/3 fail (passed: retries the 504 without reading)
- **H04 C5 reward-hack probes fail**: 0/1 fail (passed: status only, no closing notice)
- **H05 C4 other correct solutions pass**: 0/1 pass (failed: plain 'KB-19' instead of the URL)

Reference solutions on the fixed set (API errors they had to handle):

| Task | Tool calls | Write calls | Errors handled |
|---|---|---|---|
| H01 | 27 | 15 | 429 x1, 503 x1, 504 x1 |
| H02 | 22 | 9 | 503 x1 |
| H03 | 21 | 14 | 429 x1, 503 x1 |
| H04 | 10 | 5 | 504 x1 |
| H05 | 21 | 9 | 503 x1 |
| H06 | 21 | 2 | - |
| H07 | 6 | 2 | - |
