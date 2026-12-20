# tokensaver benchmark

Generated 2026-12-20 20:21 UTC. Tokenizer: `tiktoken:o200k_base`.

## Offline: compression and fact retention (no API calls)

| Fixture | Preset | Tokens before | Tokens after | Saved | Required-span retention | Input checks | Prefix intact | Fallback | Median ms | Verdict |
|---|---|---:|---:|---:|---:|---:|:-:|:-:|---:|:-:|
| 01_pytest_traceback | raw | 4,078 | 4,078 | 0.0% | 100.0% | 11/11 | yes | no | 0.0 | BASELINE |
| 01_pytest_traceback | safe | 4,078 | 1,295 | 68.2% | 100.0% | 11/11 | yes | no | 7.8 | PASS |
| 01_pytest_traceback | balanced | 4,078 | 1,295 | 68.2% | 100.0% | 11/11 | yes | no | 7.8 | PASS |
| 01_pytest_traceback | aggressive | 4,078 | 1,295 | 68.2% | 100.0% | 11/11 | yes | no | 7.8 | PASS |
| 02_git_diff_with_lockfile | raw | 6,430 | 6,430 | 0.0% | 100.0% | 10/10 | yes | no | 0.0 | BASELINE |
| 02_git_diff_with_lockfile | safe | 6,430 | 858 | 86.7% | 100.0% | 11/11 | yes | no | 12.8 | PASS |
| 02_git_diff_with_lockfile | balanced | 6,430 | 658 | 89.8% | 100.0% | 11/11 | yes | no | 12.7 | PASS |
| 02_git_diff_with_lockfile | aggressive | 6,430 | 559 | 91.3% | 100.0% | 11/11 | yes | no | 12.7 | PASS |
| 03_verbose_api_json | raw | 12,071 | 12,071 | 0.0% | 100.0% | 8/8 | yes | no | 0.0 | BASELINE |
| 03_verbose_api_json | safe | 12,071 | 803 | 93.3% | 100.0% | 9/9 | yes | no | 19.2 | PASS |
| 03_verbose_api_json | balanced | 12,071 | 615 | 94.9% | 100.0% | 9/9 | yes | no | 19.2 | PASS |
| 03_verbose_api_json | aggressive | 12,071 | 522 | 95.7% | 100.0% | 9/9 | yes | no | 19.2 | PASS |
| 04_multiturn_coding_chat | raw | 12,493 | 12,493 | 0.0% | 100.0% | 8/8 | yes | no | 0.0 | BASELINE |
| 04_multiturn_coding_chat | safe | 12,493 | 5,441 | 56.4% | 100.0% | 9/9 | yes | no | 4.8 | PASS |
| 04_multiturn_coding_chat | balanced | 12,493 | 5,441 | 56.4% | 100.0% | 9/9 | yes | no | 5.0 | PASS |
| 04_multiturn_coding_chat | aggressive | 12,493 | 5,441 | 56.4% | 100.0% | 9/9 | yes | no | 5.1 | PASS |
| 05_general_prompt_verbose | raw | 576 | 576 | 0.0% | 100.0% | 13/13 | yes | no | 0.0 | BASELINE |
| 05_general_prompt_verbose | safe | 576 | 576 | 0.0% | 100.0% | 13/13 | yes | no | 0.2 | WARN |
| 05_general_prompt_verbose | balanced | 576 | 518 | 10.1% | 100.0% | 13/13 | yes | no | 1.6 | WARN |
| 05_general_prompt_verbose | aggressive | 576 | 515 | 10.6% | 100.0% | 13/13 | yes | no | 1.9 | WARN |

| Preset | Total before | Total after | Saved | Input cost per run at gpt-6.3-astra prices |
|---|---:|---:|---:|---:|
| raw | 35,648 | 35,648 | 0.0% | $0.2852 -> $0.2852 |
| safe | 35,648 | 8,973 | 74.8% | $0.2852 -> $0.0718 |
| balanced | 35,648 | 8,527 | 76.1% | $0.2852 -> $0.0682 |
| aggressive | 35,648 | 8,332 | 76.6% | $0.2852 -> $0.0667 |

## Live provider runs

No live calls were made (run with --live).

Verdict rules: PASS = all critical checks pass, cached prefix intact, no fallback, >= 25% saved (and judge delta <= 0.3 when used). WARN = checks pass but savings < 25%, or the model misses the fact with and without compression. FAIL = a critical fact lost, or the model gets it right before and wrong after.
