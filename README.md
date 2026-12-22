# Twiggy Genie

Order food from any AI assistant over MCP, or from Twiggy's own web agent, Genie.

**Live:** https://twiggy-genie-eight-rose.vercel.app ([API docs](https://twiggy-genie-eight-rose.vercel.app/docs))

Built in Python with FastAPI and SQLAlchemy, on Postgres (SQLite on a laptop).

## Feature status

| Item | Status |
|---|---|
| M1 Auth and profile | Done in the API, web pages to come |
| M2 Commerce API | Done |
| M3 MCP server | Done |
| M4 Genie agent | Not started |
| M5 Guardrails in code | Done, shared by the API and MCP |
| M6 Evals | Not started |

## Run it locally

Needs Python 3.12 or newer.

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows. On Mac or Linux: source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env            # optional: with no DATABASE_URL it uses a local SQLite file
python -m app.seed              # creates the tables and loads the dataset
uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000/docs to try every endpoint.

## Test logins

The password for all three is `twiggy-demo-123`.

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
| `update_cart_item` | Changes a quantity, or removes a dish (our one extra tool) |
| `view_cart` | Items, total and ETA |
| `preview_order` | Checks the cart and returns a confirmation id |
| `place_order` | Needs that id. Above ₹2,000 it asks for a second confirmation |
| `track_order` | Status and timeline |
| `cancel_order` | Works until the restaurant starts preparing |

## Deploy

Hosted on Vercel, in the same region as the Neon database (Singapore). Every push to `main` deploys.
Set `DATABASE_URL` in the Vercel project, and run `python -m app.seed` once from a laptop with the same URL.

## Tests

```bash
pytest
```

They run on in-memory SQLite. Set `TEST_DATABASE_URL` to an empty Postgres database to run them there, which also turns on the parallel-request tests.

## Rules worth knowing

- **ETA** is the dish's `prep_minutes` plus straight-line distance at 25 km/h, rounded up. Without an exact location, distance is measured from the city centre.
- **Closed** means `is_open: false` in the dataset. `open_hours` is shown to the user but does not block orders.
- **Totals** are dish prices only. There are no delivery fees or taxes.
- **Order status** moves from PLACED to DELIVERED in 3 minutes, so it can be watched live. Orders can be cancelled until PREPARING.
- **Allergens** we have no data for, such as mustard, are refused at sign-up instead of being ignored.

## AI usage log

| Date | Tool | Used for |
|---|---|---|
| 22 Dec | Claude Code | Planning, dataset analysis, and writing the Commerce API, guardrails and tests |
| 23 Dec | Claude Code | Neon and Vercel setup, parallel-request tests, MCP server |
