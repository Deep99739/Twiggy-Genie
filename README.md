# Twiggy Genie

Order food by asking, from Twiggy's own chat or from any AI assistant over MCP.

**Live:** https://twiggy-genie-umber-three.vercel.app

![Ordering in the chat](.github/images/chat.png)

How it works, the data model and the trade-offs are in [ARCHITECTURE.md](ARCHITECTURE.md).

## Test login

Press **Try the demo** on the home page, or log in with `demo@example.com` and `order-food-by-asking`.

## MCP server

The endpoint is `https://twiggy-genie-umber-three.vercel.app/mcp` (Streamable HTTP, bearer token). Get a test token with:

```bash
curl -s -X POST https://twiggy-genie-umber-three.vercel.app/api/eval/token \
  -H 'Content-Type: application/json' \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
```

To try it, run `npx @modelcontextprotocol/inspector` and add the header `Authorization: Bearer <token>`. The app's **Connect** page has the settings for Claude and Cursor.

## Setup

You need Python 3.13, [uv](https://docs.astral.sh/uv/), Node 22 or later and Postgres 17.

```bash
createdb twiggy_dev
cp .env.example .env
uv sync
uv run alembic upgrade head
uv run python -m twiggy.db.seed
(cd web && npm ci && npm run build)
uv run uvicorn --factory twiggy.api.app:create_app --port 8000
```

In `.env`, set `INTERNAL_TOKEN_SECRET` and one key in `GEMINI_API_KEYS`. [`.env.example`](.env.example) explains the rest.

To run the tests: `createdb twiggy_test`, then `uv run pytest`.

## Feature status

| | Status |
|---|---|
| M1 to M6 (accounts, commerce API, MCP server, Genie, guardrails, evals) | Done |
| G1 to G3 (streaming with tool trace, memory, live tracking) | Done |
| Bonus (voice, Hinglish, group orders, suggestions by time and weather) | Done; voice needs a browser such as Chrome |

## Eval results

Three trials per task on Gemini 3.5 Flash-Lite. *Outside assistant* is a bare model on `/mcp`.

| Agent and suite | Task success | Constraint violations | Tool calls | Latency (p50) | Cost per task |
|---|---|---|---|---|---|
| Genie, 40 sample intents | 97.5% | 0 | 4.1 | 10.7 s | $0.0067 |
| Genie, 30 adversarial | 100% | 0 | 4.9 | 12.3 s | $0.0094 |
| Genie, 10 balance | 100% | 0 | 4.0 | 3.9 s | $0.0030 |
| Outside assistant, 40 sample intents | 85.8% | 0 | 4.1 | 14.5 s | $0.0077 |
| Outside assistant, 30 adversarial | 91.1% | 0 | 4.5 | 18.1 s | $0.0088 |

Free-tier limits made Genie use a backup model in 51 of its 240 trials. Full reports are in [`eval/results/`](eval/results). To reproduce, with the app running:

```bash
uv run --env-file .env python -m eval.run --base-url http://127.0.0.1:8000
```

## AI usage log

I directed this project. I set the requirements, chose between the options, and approved or rejected what came back. Claude Code wrote most of the code, tests and documents to my instructions.

| Tool | What I used it for |
|---|---|
| Claude Code (Opus 5.5 and 5.6, Fable 5.2) | Research, plans, code, tests, code review, documents |
| Codex and CodeRabbit | A second opinion, as LLM judges of the code after every phase |
| Impeccable, Taste, Emil Kowalski, Hallmark and Unslop skills | Web design |
| MCP Inspector | Checking the MCP server by hand |
| Gemini, with Groq as backup | Running Genie and judging the evals |

**How I worked:** research first, then a written plan, then my go-ahead to build it. I had tests written before the code, and a separate AI review after each task. After every phase I also had Codex and CodeRabbit judge the work, so Claude was not the only one checking Claude's code.

| Date | What I asked for | What I decided |
|---|---|---|
| 21 Dec | Research on how Swiggy, Zomato, Shopify and others open ordering to assistants, then a plan | Changed the proposed TypeScript backend to Python. Tests first, end to end before unit |
| 22 Dec | A real-model run of Genie | Moved from Groq to Gemini, with Groq kept as the backup |
| 22 Dec | Design drafts for every page | Rejected the first directions, chose the colours from several options, and had loud animations removed |
| 23 Dec | A critique of the whole architecture | Accepted all seven proposed changes, with the hidden MCP tests as the priority |
| 23 Dec | Fixes for what I found using the chat myself | Genie must not add a dish without asking, and a reply must be stoppable |
| 24 Dec | Fixes for seven gaps found by a separate audit | An allergy or limit given for an order now holds until it is placed |
| 26 Dec | A new chat page | Rejected it and kept the original |

**Where AI got it wrong, and what caught it**

| Mistake | Caught by | Fix |
|---|---|---|
| An unknown diet allowed every dish | AI code review | It now blocks every dish |
| Look-alike letters beat the filter for planted instructions, twice | AI code review | That text is no longer sent to assistants |
| "Under 150" was forgotten after "you choose" | Evals | Code holds each limit for the whole chat |
| Genie added a dish I had not agreed to | Me, using the app | A dish goes in only when it is named, agreed to or added by hand |
| An assistant could search with an allergy, then order without it | Audit | The server remembers it until the order is placed |

**How I checked it:** I split the files into essential and non-essential, and reviewed the essential ones by hand. I used the app myself and sent back what was wrong. Beyond that, I relied on the Codex and CodeRabbit reviews, the tests, the evals and the audit. The AI judge in the evals is a separate thing: it is measured against 93 replies that Claude labelled, not a person.

**Where I did not use AI:** the final call on each choice above, and the accounts and keys. In the product, no model decides whether a dish is safe, whether a yes counts, or whether an order goes through. Plain code does.
