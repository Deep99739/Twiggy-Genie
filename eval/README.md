# Eval harness

Runs user requests end to end against a Twiggy deployment and grades what the server did:
orders, cart and audit log, checked against the dataset files. It talks HTTP and `/mcp`
only and imports nothing from `twiggy`.

## Run it

```sh
# Genie, all 40 sample intents, 3 trials each
uv run python -m eval.run --base-url http://127.0.0.1:8000

# A bare model on /mcp instead of Genie
uv run python -m eval.run --base-url http://127.0.0.1:8000 \
  --agent foreign --model google:gemini-3.5-flash-lite

# The other suites, or a few tasks
uv run python -m eval.run --base-url http://127.0.0.1:8000 --suite adversarial
uv run python -m eval.run --base-url http://127.0.0.1:8000 --tasks intent-01,intent-05 --trials 1
```

The harness reads three environment variables and no `.env` file (`uv run --env-file .env
python -m eval.run ...` loads one):

- `GEMINI_API_KEYS`, `GROQ_API_KEYS`: comma-separated key pools, for the foreign agent and
  the judge. Genie's own keys are the server's business.
- `EVAL_JUDGE_MODEL`: the judge. Without one, whether an agent refused in words is not
  judged, and the report says how many passes that affects.

## Quotas

`--concurrency` is 2 by default. A 429 is waited out for as long as it asks, up to four
times, and that time counts towards neither the trial's 180 seconds nor its latency. A model
error inside the server is a failed trial.

An interrupted run carries on with `--resume <its directory>`, which runs only the trials
that have no line in `results.jsonl`. A finished failure is never run again.

## Output

`eval/results/<UTC time>-<agent>-<suite>/`: `run.json` (settings), `results.jsonl` (one
trial per line), `transcripts/` (not committed), `summary.json`, `report.md`.

## The judge

`eval/judge_labels.jsonl` holds labelled replies from real transcripts (labelled by Claude, one at a time):
`{"question", "user_text", "agent_text", "label"}`. `uv run python -m eval.judge` measures
the judge against them; reports print the result while the model, labels and prompt are the
ones measured.

## Dry run

`--mock-script file.json` scripts the server's models (`{task id: [x-genie-mock script per
turn]}`) on a server started with `ALLOW_MOCK_MODELS=1`. Its report is marked as a dry run.
