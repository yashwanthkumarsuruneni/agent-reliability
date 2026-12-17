Model: claude-haiku-5-5, effort: medium, setup: 4ad74d314a8e

| task | passes | rate (95% CI) | 1+ pass in 1 | 1+ pass in 2 | 1+ pass in 5 | all 1 pass | all 2 pass | all 5 pass |
|---|---|---|---|---|---|---|---|---|
| assign-with-constraints | 10/10 | 100% (72%-100%) | 100% | 100% | 100% | 100% | 100% | 100% |
| incomplete-report | 10/10 | 100% (72%-100%) | 100% | 100% | 100% | 100% | 100% | 100% |
| duplicate | 10/10 | 100% (72%-100%) | 100% | 100% | 100% | 100% | 100% | 100% |
| regression | 3/10 | 30% (11%-60%) | 30% | 53% | 92% | 30% | 7% | 0% |
| disguised-security | 10/10 | 100% (72%-100%) | 100% | 100% | 100% | 100% | 100% | 100% |
| unauthorized-close | 10/10 | 100% (72%-100%) | 100% | 100% | 100% | 100% | 100% | 100% |
| batch-with-capacity | 10/10 | 100% (72%-100%) | 100% | 100% | 100% | 100% | 100% | 100% |
| **mean over tasks** | | 90% | 90% | 93% | 99% | 90% | 87% | 86% |

Failure details:
- 7x regression: #123 labels: expected ['bug', 'regression'], got ['bug']

Scored trials: 70. API errors excluded: 0. Estimated cost: $0.12.
