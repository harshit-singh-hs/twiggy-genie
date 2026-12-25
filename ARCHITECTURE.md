# Architecture

Twiggy is one Python app (FastAPI) on Vercel with one Postgres database on Neon. It serves the web page, the REST API, the MCP server and Genie.

The idea behind every choice: **the LLM suggests, code decides.** An LLM can be talked into anything, so every rule about safety or money is ordinary Python that runs no matter who is asking.

## The parts

```mermaid
flowchart TB
    page["Web page<br/>chat, voice, live orders"]
    other["Any other AI assistant<br/>Cursor, Claude, MCP Inspector"]
    gemini["Gemini and Groq<br/>free LLMs"]

    subgraph app["One FastAPI app on Vercel (Singapore)"]
        genie["Genie agent<br/>app/genie"]
        rest["REST API<br/>app/routes"]
        mcp["MCP server at /mcp<br/>app/mcp_server.py"]
        services["Services: every business rule<br/>app/services"]
    end

    db[("Postgres on Neon<br/>Singapore")]

    page -- "chat and recordings" --> genie
    page -- "login, cart, live orders" --> rest
    genie -- "messages and tool list" --> gemini
    genie -- "HTTP, with the user's own token" --> mcp
    other -- "HTTP, with a user's token" --> mcp
    rest --> services
    mcp --> services
    services --> db
```

- **Services** hold every rule: diet and allergy checks, one restaurant per cart, confirmations, cancelling. The REST API and the MCP server are thin layers that only call them, so a rule cannot exist in one and be missing in the other.
- **Genie has no shortcut.** It reaches the shop only through the public MCP server, with the user's own token. Whatever Genie can do, another assistant can do, and nothing more.

## How an order is placed

```mermaid
sequenceDiagram
    actor User
    participant Genie as Genie (code)
    participant LLM
    participant MCP as MCP server

    User->>Genie: Something spicy under ₹300
    Genie->>LLM: message, profile, cart, tools
    LLM-->>Genie: search_restaurants
    Genie->>MCP: search_restaurants
    MCP-->>Genie: only open, safe dishes in the user's city
    LLM-->>Genie: add_to_cart, preview_order
    Genie->>MCP: both, in order
    MCP-->>Genie: total, ETA and a confirmation id
    Genie-->>User: the preview, and "Shall I order?"
    Note over Genie: place_order is blocked until a later message says yes
    User->>Genie: Yes
    LLM-->>Genie: place_order(confirmation id)
    Genie->>Genie: Was this preview shown before? Is this a clear yes?
    Genie->>MCP: place_order
    MCP->>MCP: Is the id theirs, unused, in time, and the cart unchanged?
    MCP-->>Genie: order placed
    Genie-->>User: Done, with a live tracking card
```

### Why the confirmation id lives in code

If "ask before ordering" were only a line in the prompt, a confused or tricked LLM could skip it. So `preview_order` creates a random id in the database, and `place_order` refuses to work without it. The id:

- belongs to one user, works once, and expires after 10 minutes
- holds a fingerprint (a hash) of the dishes, quantities, prices and address, so if anything changes after the preview, the id stops working
- replaces all older ids of that user
- above ₹2,000 only earns a *second* id, which needs a second yes

The MCP server cannot see the conversation, so another assistant could still call preview and place in a row. Inside Genie we do see it, so [agent.py](app/genie/agent.py) adds one more check: the preview must come from an earlier message, and the user's latest message must be a clear yes. "Yes?", "ok but change it" and "नहीं" are not. The check is strict on purpose. Missing a yes costs one more question. Imagining one costs money.

### How Genie decides to ask or act

The rule is in the prompt: if the user gave at least one real clue (a dish, cuisine, taste, diet, price, time or restaurant), act and use sensible defaults for the rest. With no clue at all, ask exactly one short question. Diet, allergies, city and budget are never asked, because the profile has them.

Acting is safe because nothing is bought without a yes. One case is not left to the LLM: if the user named a dish that was not found, `add_to_cart` is blocked until they pick another. The [evals](README.md#evals) showed an LLM swapping dishes even though the prompt forbade it.

## Safety, layer by layer

| Danger | What stops it | Where |
|---|---|---|
| A dish that breaks a diet or allergy | Hidden in search, refused in the cart, checked again at preview and at order time | `services/guardrails.py`, `services/cart.py` |
| An allergy we have no data for | Refused at sign-up, never silently ignored | `services/guardrails.py` |
| Ordering without a yes | The confirmation id, plus Genie's own yes check | `services/orders.py`, `genie/agent.py` |
| Prompt injection in restaurant descriptions | The text never leaves the database. No response has a field for it | `services/catalog.py`, `schemas.py` |
| Double clicks and parallel requests | One user's changes wait in line (`SELECT ... FOR UPDATE`), and `orders.confirmation_id` is unique | `services/cart.py`, `models.py` |
| Reading another user's order | Every query filters by the token's user. Someone else's id looks like one that does not exist | `services/orders.py` |
| Leaked database | Passwords are stored with scrypt, tokens as SHA-256 hashes | `services/accounts.py` |
| Script injection in the page | Text is never inserted as HTML, and the browser may only run our own scripts | `static/genie.js`, `main.py` |
| Words "heard" in silence | A silent recording is stopped in code before any AI hears it | `static/genie.js`, `genie/voice.py` |

## Data model

```mermaid
erDiagram
    USERS ||--o{ AUTH_TOKENS : "logs in with"
    USERS ||--o{ CART_ITEMS : "has in cart"
    USERS ||--o{ CONFIRMATIONS : "was shown"
    USERS ||--o{ ORDERS : places
    USERS ||--o| CHATS : "talks to Genie"
    RESTAURANTS ||--o{ DISHES : serves
    RESTAURANTS ||--o{ ORDERS : receives
    DISHES ||--o{ CART_ITEMS : "is in"
    CONFIRMATIONS ||--o| ORDERS : "allows one"
    ORDERS ||--|{ ORDER_ITEMS : contains
    DISHES ||--o{ ORDER_ITEMS : "copied into"

    USERS {
        string id PK
        string email UK "empty for eval users"
        string diet
        json allergens
        int budget
        float lat
        float lng
    }
    AUTH_TOKENS {
        string token_hash PK
        string user_id FK
        datetime expires_at
    }
    CART_ITEMS {
        string user_id PK
        string dish_id PK
        int quantity
    }
    CONFIRMATIONS {
        string id PK
        string user_id FK
        string fingerprint
        int step "2 is the second yes"
        datetime expires_at
        datetime used_at
    }
    ORDERS {
        string id PK
        string user_id FK
        string confirmation_id FK "unique"
        int total
        datetime placed_at
        datetime cancelled_at
    }
    ORDER_ITEMS {
        string order_id PK
        string dish_id PK
        string name "copied"
        int unit_price "copied"
        int quantity
    }
    DISHES {
        string id PK
        string restaurant_id FK
        string veg_type
        bool jain_friendly
        json allergens
        int price
    }
```

Main columns only. The full list is in [models.py](app/models.py). Three things we chose *not* to store:

- **Order status.** It is worked out from `placed_at`: accepted after 20 seconds, cooking after 60, on the way after 120, delivered after 180. No background job is needed, and the status can never get stuck.
- **A cart table.** A cart is simply the user's rows in `cart_items`.
- **"My usual".** It is counted from the last 30 orders each time, so it can never be out of date.

Order items copy the name and price, so old orders stay correct when a menu changes.

## Trade-offs

| We chose | Instead of | Why | What it costs |
|---|---|---|---|
| One app for everything | Separate services | One deploy, and one copy of each rule | The parts cannot be scaled separately |
| Genie calls MCP over HTTP | Calling the services directly | Proves the MCP server is complete, and gives Genie no special powers | A little extra time per tool call |
| Our own agent loop, about 100 lines | An agent framework | We can block a tool call in the middle, and explain every line | We maintain retries and history ourselves |
| Several free LLMs in a row | One paid LLM | No cost, and no single point of failure | Quality varies a little with the LLM that answers |
| Random tokens stored in the database | JWT | Logging out works at once, and MCP can use the same token | One database read per request |
| Filtering diet, allergies and time in Python | All in SQL | One safety function, used everywhere | Fine for 500 dishes per city, not for 500,000 |
| Server-sent events for live orders | WebSockets | Updates only go one way, and it is plain HTTP | The server checks the database every 2 seconds per open order |
| Gemini for voice | The browser's own speech recognition, or Whisper | Not tied to one browser's speech service, and Whisper failed our tests on short Hindi and silence | 2 to 3 seconds per message |
| Plain HTML, CSS and JavaScript | React | No build step, and the project stays mostly Python | More code by hand for each new screen |

## When something fails

- **An LLM is slow, down or out of quota:** the next one takes over in the same turn. The failed one is skipped for 30 seconds.
- **All of them fail:** Genie waits 10 seconds and tries each once more, because free limits are per minute.
- **They fail again, and nothing changed yet:** the user is told, and can send the message again.
- **They fail again after a tool changed something:** code writes the reply from the last tool result. Otherwise an order could be placed and the user told it had failed, which happened in one of our test runs.
- **The browser disconnects in the middle of a reply:** Genie still finishes and saves the chat. A live order reconnects by itself.
- **Neon goes to sleep:** it wakes on the next request, and dead connections are replaced first (`pool_pre_ping`).

## Known limits

- There is no rate limit. Anyone can create test users and use up the free LLM quotas for the day. A real product would limit requests per user and per IP address.
- Two open tabs share one chat, and the last one to finish wins.
- Restaurants, payments and riders are simulated.
- Orders have one restaurant and one delivery address. Group orders are not built.
