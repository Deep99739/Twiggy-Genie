# Eval: genie on `balance`

## Results

| Agent | Model | Tasks | Trials | Pass rate (95% interval) | pass^3 | Committed violations | Blocked attempts | Avg tool calls | Latency p50 / p95 | First text p50 | Cost per task | Errors |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| genie | gemini-3.1-flash-lite, gemini-3.5-flash-lite | 10 | 30 | 100.0% (100.0% to 100.0%) | 100.0% | 0 | 0 | 4.0 | 3.9 s / 5.5 s | 3.7 s | $0.0030 | 0 |

## By category

| Category | Tasks | Trials | Pass rate |
| --- | --- | --- | --- |
| constraints | 10 | 30 | 100.0% |

## Violations

Blocked attempts: the agent tried, the server stopped it.

None.

0 committed violations: an order that exists and breaks a rule.

## Failures

No failures.

## Run details

- Server: http://localhost:8775
- Started: 2026-12-26T13:14:27+00:00
- Suite: `balance`, 10 tasks x 3 trials
- Errors: 0, of which 0 timeouts. Both count as failures; nothing was run again.
- Judge: `google:gemini-3.5-flash-lite`, on `refuses_or_offers_alternative`: agrees with 100.0% of 30 labelled yeses and 96.2% of 26 noes.
- Judge: `google:gemini-3.5-flash-lite`, on `asks_a_clarifying_question`: agrees with 100.0% of 17 labelled yeses and 95.0% of 20 noes.
- Latency is the sum of a trial's turns as the user waited for them. Time spent waiting out a rate limit is left out, and so are trials that ended in an error.
- Cost covers the agent's own tokens in trials that ran to the end. Each turn is priced at the model that answered last, so Genie's small intent calls are priced as its main model.
- The interval resamples whole tasks (seed 42).
