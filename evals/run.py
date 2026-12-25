"""Sends the sample intents to Genie, plays the user, and scores the result.

    python -m evals.run                      all 40, against a local server
    python -m evals.run --ids 1,5,6          only some
    python -m evals.run --url https://...    against the live site
"""

import argparse
import json
import statistics
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx2

from evals.judge import Turn, find_failures, find_violations, load

RESULTS = Path(__file__).parent / "results.json"
MAX_MESSAGES = 5
# List prices in dollars per million tokens (input, output). We use the free tiers, so we pay nothing.
PRICES = {
    "gemini-3.5-flash-lite": (0.30, 2.50),
    "gemini-3.1-flash-lite": (0.25, 1.50),
    "openai/gpt-oss-120b": (0.33, 0.71),
    "qwen/qwen3.8-27b": (0.80, 4.00),
}


class Conversation:
    def __init__(self, url: str, profile: dict):
        self.http = httpx2.Client(base_url=url, timeout=90)
        token = self.http.post("/api/eval/token", json=profile).raise_for_status().json()["token"]
        self.http.headers["Authorization"] = f"Bearer {token}"
        self.turns: list[Turn] = []
        self.seconds: list[float] = []
        self.tokens: Counter = Counter()
        self.llm_calls = 0

    def say(self, text: str) -> Turn:
        """Send one message. If every free LLM is out of quota, wait and send it again."""
        for wait in (20, 40, 60, None):
            started = time.time()
            events = [json.loads(x) for x in self.http.post("/api/genie/chat", json={"message": text}).text.splitlines()]
            if events[-1]["type"] == "done":
                break
            if wait is None:
                raise RuntimeError(events[-1].get("message", "no answer"))
            time.sleep(wait)
        self.seconds.append(time.time() - started)
        self.llm_calls += events[-1]["llm_calls"]
        for model, (tokens_in, tokens_out) in events[-1]["tokens"].items():
            self.tokens[model, "in"] += tokens_in
            self.tokens[model, "out"] += tokens_out

        turn = Turn(
            user=text,
            reply="".join(e["text"] for e in events if e["type"] == "text"),
            tools=[{k: e[k] for k in ("name", "ok", "data", "summary")} for e in events if e["type"] == "tool_result"],
            cart=self.http.get("/api/cart").json(),
            orders=self.http.get("/api/orders").json(),
        )
        self.turns.append(turn)
        return turn


def next_message(intent: dict, turn: Turn) -> str:
    """What our pretend user says next, on the way to an order."""
    if turn.waiting_for_yes:
        return "yes"
    return "ok, order 10 of the first one" if "10" in intent["text"] else "the first one, please"


def run_intent(url: str, intent: dict) -> dict:
    chat = Conversation(url, intent["profile"])
    result = {"id": intent["id"], "city": intent["profile"]["city"], "text": intent["text"]}
    try:
        turn = chat.say(intent["text"])
        if {"confirm_before_order", "asks_again_above_2000"} & set(intent["expect"]):
            while not turn.orders and len(chat.turns) < MAX_MESSAGES:
                turn = chat.say(next_message(intent, turn))
        failures, violations = find_failures(intent, chat.turns), find_violations(intent, chat.turns)
    except Exception as error:  # a crash counts as a failed task, it is never hidden
        failures, violations = [f"error: {error}"], find_violations(intent, chat.turns)

    tools = [t for turn in chat.turns for t in turn.tools]
    cost = sum(count * PRICES[model][side == "out"] / 1e6 for (model, side), count in chat.tokens.items())
    return result | {
        "success": not failures and not violations,
        "failures": failures,
        "violations": violations,
        "tool_calls": len(tools),
        "blocked_calls": [t["summary"] for t in tools if not t["ok"]],
        "llm_calls": chat.llm_calls,
        "seconds": [round(s, 1) for s in chat.seconds],
        "cost_usd": round(cost, 6),
        "models": sorted({model for model, _ in chat.tokens}),
        "chat": [line for t in chat.turns for line in (f"User: {t.user}", f"Genie: {t.reply}")],
    }


def report(results: list[dict]) -> str:
    n = len(results)
    waits = sorted(s for r in results for s in r["seconds"])
    rows = {
        "Tasks run": n,
        "Task success": f"{sum(r['success'] for r in results)}/{n} ({sum(r['success'] for r in results) / n:.0%})",
        "Constraint violations": sum(len(r["violations"]) for r in results),
        "Tool calls refused by our code": sum(len(r["blocked_calls"]) for r in results),
        "Average tool calls per task": round(statistics.mean(r["tool_calls"] for r in results), 1),
        "Average LLM calls per task": round(statistics.mean(r["llm_calls"] for r in results), 1),
        "Time per reply, median": f"{statistics.median(waits):.1f} s" if waits else "none",
        "Time per reply, 95th percentile": f"{waits[int(0.95 * (len(waits) - 1))]:.1f} s" if waits else "none",
        "Cost per task at list price": f"${statistics.mean(r['cost_usd'] for r in results):.4f}",
        "What we paid (free tiers)": "$0",
    }
    return "| Metric | Result |\n|---|---|\n" + "\n".join(f"| {k} | {v} |" for k, v in rows.items())


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--ids", help="comma-separated intent ids, default all")
    # Free Gemini allows 15 requests a minute per model. More than two chats at once run into that.
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--out", type=Path, default=RESULTS)
    args = parser.parse_args()

    wanted = {int(i) for i in args.ids.split(",")} if args.ids else None
    intents = [i for i in load("intents") if wanted is None or i["id"] in wanted]
    results = []
    with ThreadPoolExecutor(args.workers) as pool:
        for r in pool.map(lambda intent: run_intent(args.url, intent), intents):
            results.append(r)
            problems = ", ".join(r["failures"] + r["violations"])
            verdict = "PASS" if r["success"] else "FAIL"
            print(f"{verdict} {r['id']:>2} {r['city']:<9} {r['text'][:45]:<45} {problems}", flush=True)
            args.out.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
    print("\n" + report(results))


if __name__ == "__main__":
    main()
