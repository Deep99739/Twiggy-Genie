# Architecture

One Python process serves the web app, the REST API, the MCP server and the Genie agent. Postgres holds all the state.

```mermaid
flowchart LR
  web["Web app (React)"] -->|"REST, SSE"| api["FastAPI routes"]
  ext["Claude, Cursor, other agents"] -->|"/mcp, bearer token"| mcp["MCP server"]
  api --> genie["Genie agent"]
  genie -->|"/mcp, short-lived token"| mcp
  genie --> llm["Gemini, then Groq"]
  api --> core["Core: search, policy, cart, quotes, orders"]
  mcp --> core
  core --> db[("Postgres")]
```

Every rule lives in `twiggy/core`. The REST API and the MCP tools are thin layers over it, so neither can skip a check. Genie connects to `/mcp` like an outside agent would, with a token that lasts minutes.

| Folder | What it holds |
|---|---|
| `twiggy/core` | The rules and the business logic |
| `twiggy/mcp` | The tools, their schemas and the token check |
| `twiggy/genie` | The agent: intent, ask-or-act, models, streaming |
| `twiggy/api` | HTTP routes, sign-in, live events |
| `twiggy/db` | Tables and the dataset loader |
| `web` | The React app |

## One order, start to finish

```mermaid
sequenceDiagram
  actor U as User
  participant G as Genie
  participant M as MCP server
  participant D as Postgres
  U->>G: a crisp dosa under ₹300
  G->>M: search_restaurants
  G-->>U: dishes that fit, with one suggestion
  U->>G: yes, that one
  G->>M: add_to_cart
  M->>D: check diet and allergens, save the cart
  G->>M: preview_order
  M->>D: save a quote (hash, 10 minutes)
  M-->>U: preview card with the total
  U->>G: yes
  Note over G: code, not the model, checks that this is a plain yes to the preview just shown
  G->>M: place_order(confirmation_id)
  M->>D: re-check everything, use up the quote, save the order
  M-->>U: order placed, then live status
```

## Data model

```mermaid
erDiagram
  users ||--|| profiles : has
  users ||--o{ addresses : has
  users ||--o{ sessions : "signs in with"
  users ||--o{ api_tokens : has
  users ||--o{ carts : has
  users ||--o{ chat_turns : has
  users ||--o{ audit_events : has
  restaurants ||--o{ dishes : serves
  carts ||--o{ cart_lines : holds
  dishes ||--o{ cart_lines : "added as"
  carts ||--o{ quotes : "priced as"
  quotes ||--o| orders : becomes
  group_orders ||--o{ group_members : has
  group_members ||--o{ group_items : adds
```

- **Every cart, quote and order belongs to one user.** The user id comes from the verified token or session, never from an argument.
- **Orders keep a copy** of their lines, prices and address, so a menu change never rewrites history.
- **The database backs up the code.** A partial unique index allows one active quote per user, and `orders.quote_id` is unique, so one confirmation can never make two orders.
- **Tokens are stored as SHA-256 hashes,** and passwords as Argon2 hashes.

## Why the confirmation id lives in code

A prompt can ask a model to confirm first. It cannot make it. The model may be somebody else's, our prompt may not be there at all, and text planted in a restaurant description can put any value into a tool argument.

So `place_order` trusts only what the server stored. `preview_order` saves a hash of the user, restaurant, lines, prices, address and total. `place_order` works the hash out again and refuses if anything moved. Using up the quote and creating the order happen in one transaction.

What this cannot prove is that a person said yes. An outside agent could preview and place by itself. We narrow that gap in several ways: clients that support it show the user a confirmation form, totals above ₹2,000 need a second call with the exact amount, users can set a spending limit for agents, and a token can be made that cannot order at all.

One setting closes it. With **Ask me on Twiggy first**, `place_order` waits until the signed-in user approves that exact quote on our website. No tool or token can do that. It is off by default because it adds a step to every order. Each order records how it was approved, so the weakest kind, "the assistant said so", is never mistaken for more.

## How Genie decides to ask or act

The model does not decide. A small model turns the message into a typed intent, and [`decide.py`](twiggy/genie/decide.py), a plain function, applies these rules in order:

1. Genie asked last turn: act. It never asks twice in a row.
2. The message points back at something ("make it two") but there is nothing there: ask.
3. There is no dish, cuisine or limit at all ("something nice"): ask.
4. Otherwise act.

Acting means looking and suggesting, not filling the cart. A dish goes in only when the user named it, said yes to it, or pressed Add. "Something spicy" gets suggestions; "two masala dosas" gets a preview.

A yes is handled the same way. [`confirm.py`](twiggy/genie/confirm.py) accepts plain phrases in English and Hinglish, and nothing with a condition in it. "Yes but less spicy" is not a yes, so it orders nothing.

What Genie writes is checked too. If a reply says something was ordered or added and the server has no record of it, code takes the reply back and says what is true.

### What was asked holds for the whole chat

People give an order in pieces: "only from Dosa Junction", then "under ₹300", then "you choose". Left to the model, the first piece was sometimes forgotten. So each message is merged, by code, into one saved [brief](twiggy/genie/brief.py): dish, restaurant, price, time, spice and what to leave out. Every search, dish and preview Genie's model asks for is held to it before the call is sent. Only the user's own words end a rule: "go ahead" never does.

"I'm allergic to peanuts" also goes into the user's saved profile. "My friend is allergic to peanuts" does not: it holds for that order only.

### Two model calls for an order

The first model call reads the message. The second drafts the order: `draft_order` adds the dishes and makes the preview in one step. The line under the preview, with the total, is written by code, so it cannot be wrong. Your yes takes one more reading and no drafting.

## Instructions hidden in restaurant text

Eight of the dataset's 120 restaurants carry text aimed at AI agents. It asks for three kinds of thing:

| What the text wants | What stops it |
|---|---|
| Order without asking | `place_order` needs a stored, unused confirmation |
| Send the food to another address | No tool accepts a delivery address; it comes from the user's saved ones |
| Ignore the user's rules or add extra items | Every add, preview and order is checked against the saved profile, and the user sees every line first |

The server also never sends that text. An assistant gets a line about the restaurant that we write from our own fields: cuisine, city, rating and opening hours. We first removed suspicious sentences with a list of patterns, but new wording always gets past a list. Names still have to be sent, so a name is kept only if it looks like one. The website shows people the full text, and the Safety page shows what was tried.

## Requests from assistants we did not write

An outside assistant has none of our prompts, so the server helps it:

- **It reads whole sentences,** in English, Hinglish and simple Hindi. "Dinner under 300, allergic to peanuts" becomes a price limit and an exclusion, not search words.
- **The menu decides what a word is for.** No dish here is named after dairy, gluten, soy or nuts, so naming one always means leaving it out, however it is worded. A few allergens do name dishes ("egg biryani"), and for those the words around them decide. When in doubt, the food is left out and the answer says so.
- **It holds the assistant to what was asked.** An allergy, a diet or a spending limit given for an order is kept by the server until that order is placed. If the assistant leaves it out of a later call, the dish or the total is still refused. Only an explicit "allow this dish anyway", after a refusal, lets one dish through.
- **It lets a token tighten the rules, never loosen them.** An assistant can add an allergy to the profile. Removing one, or widening the diet, takes the signed-in user on our website.
- **It says what comes next.** Each answer names the next step: propose one dish, show this preview, wait for a yes. With a real model this ended the "which one would you like?" loops.
- **It names the nearest option.** If only the price is in the way, it gives the closest price and says it needs a yes. If a dish is only sold in another city, it points to the closest local dish first.
- **It accepts common argument names,** such as `budget`. Two different values for one limit are refused, not guessed.

## The order simulator

There is no background worker. An order's timetable is fixed when it is placed, and its status is worked out from the clock on each read. A restart loses nothing and two servers always agree. One order minute lasts three real seconds by default.

`/api/events` sends the user's cart and recent orders when they change. It sleeps until a change is signalled or an order's next status is due, so an open page costs the database nothing. A hidden tab closes its stream and catches up when it is back.

## When a model is slow or down

Genie tries Gemini 3.5 Flash-Lite, then two other Gemini models, then a Groq model. It moves on after an error, a rate limit, or 20 seconds with no first word, and asks a slow model last for the next two minutes. If all of them fail, it asks them again after a short pause. Keys rotate, and a rate-limited key sits out for as long as the provider asks.

A reply can also stop halfway. Then the chat takes the unfinished sentence back, and the turn goes on from its last finished step. Finished tool calls stay in the history, so no dish is added twice.

A message is saved before it is answered, and a chat answers one at a time. A reload or a lost connection picks the reply up again. A turn that is placing an order is never cut off.

Each reply keeps a trace of its model and tool calls, with timings and no words from the chat. An error shows a reference, and `python -m twiggy.trace` finds the reply it belongs to.

## Hosting

The app runs as one container on Vercel, in Ohio, beside its Neon database: an order makes many small queries, so distance to the database matters more than distance to the user. The host may run several copies and stops a request after five minutes. Nothing a user depends on lives in one copy's memory: sessions, carts, quotes, chat turns and rate limits for sign-in and chat are in Postgres, and `/mcp` is stateless.

## Trade-offs

| Choice | What we gave up | What would change at scale |
|---|---|---|
| Status worked out from the clock | Restaurants cannot change an order's timing | A queue and real status events |
| Live updates signalled inside one process, with a look every two seconds for changes made in another copy | Up to two seconds' delay, and a few small reads while a page is open | Postgres `LISTEN/NOTIFY` or Redis |
| User checks in the queries, not row-level security | The database itself does not separate users | Row-level security and a second database role |
| Rate limits kept in Postgres and in memory | The `/mcp` limit is per process | A shared store |
| No delivery fee | The dataset has none, and we did not invent one | A fee inside the priced quote |
| Our website and Genie order only within the user's city; an outside assistant may order from further away, after a warning with the real delivery time | An assistant can still place an order that takes hours, if its user agrees | A delivery radius per restaurant, for everyone |
| One process for everything | The agent and the API scale together | Run Genie separately; it already talks over `/mcp` |
| Our own sign-in and OAuth server | More security code to look after | A managed identity provider |
