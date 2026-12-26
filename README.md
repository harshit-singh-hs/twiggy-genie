# Twiggy Genie

Order food from any AI assistant over MCP, or from Twiggy's own web agent, Genie.

**Live:** https://twiggy-genie-eight-rose.vercel.app ([API docs](https://twiggy-genie-eight-rose.vercel.app/docs))

Built in Python with FastAPI and SQLAlchemy, on Postgres (SQLite on a laptop). [ARCHITECTURE.md](ARCHITECTURE.md) explains how it fits together and why.

## Feature status

| Item | Status |
|---|---|
| M1 Auth and profile | Done |
| M2 Commerce API | Done |
| M3 MCP server | Done |
| M4 Genie agent | Done |
| M5 Guardrails in code | Done, shared by the API, MCP and Genie |
| M6 Evals | Done, 39 of 40 tasks pass ([results](#evals)) |
| G1 Streaming with a tool-call trace | Done |
| G2 Preference memory ("my usual") | Done, counted from past orders |
| G3 Live order tracking in the chat | Done, over server-sent events |
| Bonus: voice ordering | Done, in English, Hindi and Hinglish. Press **Speak** in the chat |
| Bonus: Hinglish | Done, typed or spoken ("bhai kuch spicy khana hai", "haan kar do") |

## Run it locally

Needs Python 3.12 or newer.

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows. On Mac or Linux: source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env            # add a Gemini or Groq key for Genie. DATABASE_URL is optional
python -m app.seed              # creates the tables and loads the dataset
uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000 for Genie, or http://127.0.0.1:8000/docs to try every endpoint. On another port, also set `LOCAL_URL`, because Genie calls the MCP server over HTTP.

## Test logins

The password for all three is `twiggy-demo-123`. The front page also has a button for each.

| Email | City | Diet | Allergens |
|---|---|---|---|
| asha@twiggy.test | Bengaluru | veg | peanut |
| jinal@twiggy.test | Mumbai | jain | none |
| ravi@twiggy.test | Chennai | nonveg | shellfish |

## Get a test token

Each call creates a fresh user with the given profile:

```bash
curl -X POST https://twiggy-genie-eight-rose.vercel.app/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
```

Send the token as `Authorization: Bearer <token>`. It works on both the API and the MCP server.

## Connect an AI assistant

The MCP server is at `https://twiggy-genie-eight-rose.vercel.app/mcp` (Streamable HTTP). Get a token as above, or from `POST /api/auth/login`.

**Cursor**, in `.cursor/mcp.json`:

```json
{
  "mcpServers": {
    "twiggy": {
      "url": "https://twiggy-genie-eight-rose.vercel.app/mcp",
      "headers": { "Authorization": "Bearer <token>" }
    }
  }
}
```

**MCP Inspector**, from a terminal:

```bash
npx @modelcontextprotocol/inspector --cli https://twiggy-genie-eight-rose.vercel.app/mcp \
  --transport http --header "Authorization: Bearer <token>" --method tools/list
```

| Tool | What it does |
|---|---|
| `search_restaurants` | Finds open restaurants and safe dishes, with filters |
| `get_menu` | Full menu, marking dishes the user cannot have |
| `add_to_cart` | Adds a dish, or refuses it with a reason |
| `update_cart_item` | Changes a quantity, or removes a dish (an extra tool) |
| `view_cart` | Items, total and ETA |
| `preview_order` | Checks the cart and returns a confirmation id |
| `place_order` | Needs that id. Above ₹2,000 it asks for a second confirmation |
| `track_order` | Status and timeline |
| `cancel_order` | Works until the restaurant starts preparing |
| `get_usual` | The dishes this user orders most, and whether each can be ordered now (also extra) |

## Deploy

Hosted on Vercel, in the same region as the Neon database (Singapore). Every push to `main` deploys.
Set `DATABASE_URL` in the Vercel project, and run `python -m app.seed` once from a laptop with the same URL.

## Tests

```bash
pytest
```

They run on a temporary SQLite file. Set `TEST_DATABASE_URL` to an empty Postgres database to run them there, which also turns on the parallel-request tests.

## Evals

All 40 sample requests run end to end: a fresh user, the real agent, the real MCP server and free LLMs. The script plays the user, says "yes" when Genie asks, and reads the cart and orders afterwards.

```bash
uvicorn app.main:app                 # in one terminal, with an LLM key in .env
python -m evals.run                  # in another. Takes a few minutes
python -m evals.run --ids 8,31       # only some requests
```

| Metric | First run | Latest run |
|---|---|---|
| Task success | 36/40 (90%) | 39/40 (98%) |
| Constraint violations (unsafe dish, over the limit, no "yes") | 0 | 0 |
| Tool calls refused by our code | 2 | 0 |
| Average tool calls per task | 2.4 | 2.6 |
| Average LLM calls per task | 3.4 | 3.6 |
| Time per reply, median | 4.7 s | 5.0 s |
| Time per reply, 95th percentile | 8.7 s | 17.1 s |
| Cost per task at list price | $0.0032 | $0.0038 |
| What we paid (free tiers) | $0 | $0 |

The latest run is from 25 December, two chats at a time (the first run had four). Free Gemini allows 15 requests a minute per model, so the slowest replies are Genie waiting for its turn. With four chats at once we scored 37/40 twice that day, mostly because the limits ran out and weaker backup LLMs had to answer.

Every conversation is saved in [baseline.json](evals/baseline.json) and [results.json](evals/results.json). [judge.py](evals/judge.py) scores them from the raw dataset, never from the app's own rules, so a bug in the app cannot hide itself. For 17 of the 40 requests no safe match exists, and success means saying so honestly.

**What failed, and what we changed**

| Failure | Cause | Change |
|---|---|---|
| "jain food, gluten free" found nothing, though 82 safe dishes exist in Delhi | A fallback LLM searched for a dish *named* "jain gluten free" | Search reads diet and "free" words as rules, not as names |
| Asked for egg fried rice, got another dish in the cart | The prompt forbade it, the LLM did it anyway | `add_to_cart` is refused in code until the user has answered |
| Answered English in Hinglish | The LLM chose the language | Code chooses it |
| Order placed, but Genie said it had failed | Every free LLM ran out of quota just after `place_order` | Code finishes the reply from the last tool result |
| "jain food" got a question instead of dishes | A backup LLM did not count a diet as a clue | The prompt says it is one. On that LLM alone: 0 of 3 before, 3 of 3 after |
| A dish was missing, and Genie offered nothing else | Our own tool description told it to just "say so" | An empty search result now says what to do next |
| Genie gave up after 7 seconds because every LLM was busy | The limits are per minute, but nothing waited | It waits 10 seconds and tries each one again |

"Order placed, but Genie said it had failed" had *passed*. We only found it by reading the chats of a 40/40 run, so the judge now checks for it, and so do the tests. The first run is shown as today's stricter judge scores it. At the time it scored 37.

**Still wrong:** in the latest run, request 26 asked for egg fried rice with an egg allergy. A backup LLM searched for "fried rice", put the egg-free Schezwan Fried Rice in the cart and asked for a yes, but never said why it was not the dish they asked for. The guard above only sees names that a search did not find. When asking what to try instead, Genie sometimes names a dish or cuisine we do not have ("Thai"). It cannot order one, because `add_to_cart` only takes real dish ids. Results vary a little between runs, because free quotas decide which LLM answers.

## How Genie stays safe

- Genie has no private shortcuts. It uses the same MCP server as any other assistant, with the user's own token.
- `place_order` is blocked in code unless the preview was shown in an earlier message and the user's latest message is a clear yes.
- `add_to_cart` is blocked in code if the dish the user named was not found, until the user picks something else.
- Restaurant descriptions are never sent to the LLM, because some contain prompt injections.
- A spoken message becomes text first and then goes through the same chat and the same checks as a typed one.
- If one free LLM is out of quota or slow, the next one takes over: Gemini 3.5 Flash-Lite, Gemini 3.1 Flash-Lite, then GPT-OSS 120B and Qwen on Groq. If all fail half way, code tells the user what was already done.

## Voice

The browser records, `POST /api/genie/listen` returns the words, and the page sends them to the chat like a typed message. The reply is read aloud, with the total, so an order can be heard before saying "yes".

We picked the listener by testing the free ones on real clips:

| Clip | Gemini Flash-Lite | Whisper large-v3 (Groq) |
|---|---|---|
| "हाँ, कर दो" (yes, do it) | Haan, kar do. | Heard as Urdu, in Urdu script |
| "नहीं, रुको" (no, wait) | Nahi, ruko. | Heard as Chinese |
| Silence and room noise | Nobody speaks | Invents words, such as "I'm going to make a" |

Invented words are dangerous here, because "okay" can place an order. So the page checks in code that a recording is not silent, and Gemini must first answer "does anyone speak?". Our first instruction mentioned food, and Gemini then "heard" a burger order in a silent clip. It no longer does.

## Rules worth knowing

- **"My usual"** is the dish the user ordered most often in their last 30 orders, in the quantity they usually take. Cancelled orders do not count. Nothing extra is stored, so there is nothing to go out of date.
- **ETA** is the dish's `prep_minutes` plus straight-line distance at 25 km/h, rounded up. Without an exact location, distance is measured from the city centre.
- **Closed** means `is_open: false` in the dataset. `open_hours` is shown to the user but does not block orders.
- **Totals** are dish prices only. There are no delivery fees or taxes.
- **Order status** moves from PLACED to DELIVERED in 3 minutes, so it can be watched live in the chat (`GET /api/orders/{id}/live` streams every change). Orders can be cancelled until PREPARING.
- **Allergens** we have no data for, such as mustard, are refused at sign-up instead of being ignored.

## AI usage log

| Date | Tool | Used for |
|---|---|---|
| 22 Dec | Claude Code | Planning, dataset analysis, and writing the Commerce API, guardrails and tests |
| 23 Dec | Claude Code | Neon and Vercel setup, parallel-request tests, MCP server, Genie agent, web page, and the eval script and fixes |
| 24 Dec | Claude Code | Live order tracking, "my usual", and their tests |
| 25 Dec | Claude Code | Voice ordering: comparing the free listeners, the code and its tests. ARCHITECTURE.md |
| 26 Dec | Claude Code | Final checks on the live site and on Postgres, and a fix for a test that failed on a slow network |
