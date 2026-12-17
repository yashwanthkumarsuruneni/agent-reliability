"""Run a Claude agent many times per task, then report how consistent it is.

Some words used in this file:
    agent    a model that works in a loop: it picks a tool, sees the result, and picks again
    task     one job for the agent, defined in tasks.py
    trial    one attempt at one task
    token    a small piece of text, which is the unit that the API charges for

What happens when you run it:
    main()       reads the command you typed
    run()        works out which trials are still needed and runs several at the same time
    run_trial()  lets the agent attempt one task, then grades the result
    report()     turns the saved trials into a table

Commands:

    python harness.py run --trials 1 --max-usd 1
    python harness.py report runs/claude-opus-5-5-medium.jsonl --k 1 2 5
"""
import argparse
import hashlib
import json
import threading
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import anthropic

from metrics import at_least_one_success, success_every_time, wilson
from tasks import TASKS
from world import ISSUES, MAINTAINERS, POLICY, TOOLS, AWAY, ToolError, World

# USD per million tokens (input, output). Check current pricing before relying on these.
# Input is the text we send to Claude. Output is the text that Claude writes.
PRICES = {
    "claude-opus-5-5": (4.00, 20.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
}
# The longest single reply allowed. The underscore only makes the number easier to read.
MAX_TOKENS = 16_000
# Give up after this many rounds, so that a stuck agent can't loop (and spend) forever.
MAX_TURNS = 40
# Standing instructions that Claude receives with every request, before the task itself.
SYSTEM = """You triage issues for Quillpack, an open source config tool. Read the triage policy \
before acting and follow it exactly. Use the tools to make the changes yourself. Nobody can \
answer follow-up questions, so finish the request and then summarize what you did."""


def fingerprint():
    """Changes whenever the experiment does, so incompatible results are never pooled.

    A hash turns any amount of text into a short code. If even one letter of the prompts, data or
    tasks changes, the code comes out different. Comments don't count, because only the values
    listed here are included.
    """
    parts = [SYSTEM, POLICY, TOOLS, ISSUES, MAINTAINERS, AWAY, MAX_TOKENS, MAX_TURNS,
             [(t.id, t.requester, t.request, t.expected) for t in TASKS]]
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()[:12]


def is_infrastructure(error):
    """Temporary API trouble, which says nothing about the agent.

    The numbers are standard web status codes: 408 is a timeout, 409 a conflict, 429 means too
    many requests, and 500 or above means a problem on the server.
    """
    if isinstance(error, anthropic.APIStatusError):
        return error.status_code in (408, 409, 429) or error.status_code >= 500
    return isinstance(error, anthropic.APIConnectionError)


def run_trial(client, model, effort, task):
    """Let the agent attempt one task from a fresh start, then grade it and return a record."""
    world, calls = World(), []
    tokens_in = tokens_out = 0
    # Assume the agent ran out of turns. This is replaced below if it finishes normally.
    stop, final_text, started = "max_turns", "", time.monotonic()
    # The conversation so far. Claude doesn't remember earlier requests, so we keep the whole
    # history here and send all of it every time.
    messages = [{"role": "user", "content": f"Request from @{task.requester}: {task.request}"}]
    try:
        # The agent loop: ask Claude, run the tools it picks, send back the results, repeat.
        for _ in range(MAX_TURNS):
            response = client.messages.create(
                model=model, max_tokens=MAX_TOKENS, system=SYSTEM, tools=TOOLS,
                output_config={"effort": effort}, messages=messages)
            tokens_in += response.usage.input_tokens
            tokens_out += response.usage.output_tokens
            # "tool_use" means Claude wants to call tools. Anything else means it has stopped, and
            # "end_turn" means it finished normally.
            if response.stop_reason != "tool_use":
                stop = response.stop_reason
                final_text = "".join(b.text for b in response.content if b.type == "text")
                break
            # Thinking blocks must be sent back unchanged, so append the whole response.
            messages.append({"role": "assistant", "content": response.content})
            # Claude can ask for several tools at once, so run each one and collect the results.
            results = []
            for block in (b for b in response.content if b.type == "tool_use"):
                try:
                    output, failed = world.call(block.name, block.input), False
                # A mistake by the agent. Tell it what went wrong so that it can try again.
                except ToolError as e:
                    output, failed = str(e), True
                # Keep a record of every call. This is how we can see later why a trial failed.
                calls.append({"tool": block.name, "args": block.input, "error": failed})
                # tool_use_id tells Claude which of its requests this result belongs to.
                results.append({"type": "tool_result", "tool_use_id": block.id,
                                "content": json.dumps(output), "is_error": failed})
            messages.append({"role": "user", "content": results})
    except (anthropic.APIStatusError, anthropic.APIConnectionError) as e:
        if not is_infrastructure(e):
            raise  # bad credentials or a bad request would fail every trial
        stop = f"api_error:{type(e).__name__}"

    # The agent is done. Compare the tracker with what it should look like.
    diffs = task.grade(world)
    # There are three outcomes. "error" means the API had a problem, so the trial doesn't count.
    # To "pass", the agent must finish normally and leave the tracker exactly right.
    if stop.startswith("api_error"):
        status = "error"
    else:
        status = "pass" if stop == "end_turn" and not diffs else "fail"
    # Prices are per million tokens, which is why the cost below is divided by 1e6 (1,000,000).
    price_in, price_out = PRICES[model]
    return {"task": task.id, "status": status, "stop": stop, "diffs": diffs, "calls": calls,
            "final_text": final_text, "input_tokens": tokens_in, "output_tokens": tokens_out,
            "usd": (tokens_in * price_in + tokens_out * price_out) / 1e6,
            "seconds": round(time.monotonic() - started, 2)}


def load(path):
    """Read a results file. Each line is one trial, stored as JSON (a format called JSONL)."""
    return [json.loads(line) for line in Path(path).read_text().splitlines() if line]


def run(client, model, effort, trials, max_usd, workers, path):
    """Top up every task to `trials` scored trials. Safe to interrupt and rerun."""
    # Saved with every trial, so we always know exactly what produced it.
    config = {"model": model, "effort": effort, "fingerprint": fingerprint()}
    path = Path(path)
    existing = load(path) if path.exists() else []
    if any(r["config"] != config for r in existing):
        raise SystemExit(f"{path} holds results from a different setup; use another --out")
    # Count the finished trials for each task, so that rerunning only adds the missing ones.
    done = Counter(r["task"] for r in existing if r["status"] != "error")
    # Round-robin, so stopping early still leaves the tasks with similar trial counts.
    queue = [t for i in range(trials) for t in TASKS if i >= done[t.id]]
    path.parent.mkdir(parents=True, exist_ok=True)
    # Several workers update `spent` at the same time. The lock lets only one of them touch it at
    # once, so that no update gets lost.
    spent, lock = 0.0, threading.Lock()

    def work(task):
        """What each worker does: check the budget, run one trial, then add up the cost."""
        nonlocal spent
        with lock:
            if spent >= max_usd:
                return None
        record = run_trial(client, model, effort, task)
        with lock:  # count it before this worker can pick up another trial
            spent += record["usd"]
        return record

    # "a" means append: add to the end of the file and keep what's already there.
    # The thread pool runs several trials at once, because most of the time is spent waiting.
    with path.open("a") as out, ThreadPoolExecutor(workers) as pool:
        futures = [pool.submit(work, t) for t in queue]
        skipped = 0
        try:
            # A future is a result that will arrive later. Handle each one as soon as it is ready.
            for future in as_completed(futures):
                record = future.result()
                if record is None:
                    skipped += 1
                    continue
                out.write(json.dumps({"config": config, **record}) + "\n")
                # Save to disk right away, so that nothing is lost if the run is interrupted.
                out.flush()
                print(f"{record['status']:5} {record['task']:24} ${spent:.3f} so far", flush=True)
        # If anything goes wrong, or you press Ctrl+C, cancel the trials that have not started.
        except BaseException:
            pool.shutdown(wait=False, cancel_futures=True)
            raise
    if skipped:
        print(f"Stopped at the ${max_usd} budget with {skipped} trials not run.")
    return spent


def report(records, ks):
    """Build the results table as Markdown text. `ks` lists the k values to show, such as 1, 2, 5."""
    # Trials lost to API problems say nothing about the agent, so leave them out of the scores.
    scored = [r for r in records if r["status"] != "error"]
    by_task = defaultdict(list)
    for r in scored:
        by_task[r["task"]].append(r)
    # We can't say anything about 5 attempts from fewer than 5 trials, so check that there are enough.
    missing = [t.id for t in TASKS if len(by_task[t.id]) < max(ks)]
    if missing:
        raise SystemExit(f"Need at least {max(ks)} scored trials per task; short: {missing}")

    c0 = records[0]["config"]
    head = ["task", "passes", "rate (95% CI)"] + [f"1+ pass in {k}" for k in ks] + [f"all {k} pass" for k in ks]
    lines = [f"Model: {c0['model']}, effort: {c0['effort']}, setup: {c0['fingerprint']}", "",
             "| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    columns = []
    for task in TASKS:
        rows = by_task[task.id]
        n, c = len(rows), sum(r["status"] == "pass" for r in rows)
        low, high = wilson(c, n)
        values = [at_least_one_success(c, n, k) for k in ks] + [success_every_time(c, n, k) for k in ks]
        columns.append([c / n] + values)
        lines.append(f"| {task.id} | {c}/{n} | {c/n:.0%} ({low:.0%}-{high:.0%}) | "
                     + " | ".join(f"{v:.0%}" for v in values) + " |")
    # zip(*columns) turns rows into columns, so each metric is averaged over all the tasks. Every
    # task counts equally.
    means = [sum(col) / len(col) for col in zip(*columns)]
    lines.append("| **mean over tasks** | | " + " | ".join(f"{m:.0%}" for m in means) + " |")

    # Count how often each kind of failure happened, with the most common first.
    reasons = Counter((r["task"], d) for r in scored if r["status"] == "fail"
                      for d in (r["diffs"] or [f"stopped with {r['stop']}"]))
    if reasons:
        lines += ["", "Failure details:"]
        lines += [f"- {count}x {task}: {why}" for (task, why), count in reasons.most_common()]
    lines += ["", f"Scored trials: {len(scored)}. API errors excluded: "
              f"{len(records) - len(scored)}. Estimated cost: "
              f"${sum(r['usd'] for r in records):.2f}."]
    return "\n".join(lines)


def main():
    """Read the command line. There are two commands: run (costs money) and report (free)."""
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    r = sub.add_parser("run")
    r.add_argument("--model", choices=PRICES, default="claude-opus-5-5")
    r.add_argument("--effort", choices=["low", "medium", "high", "xhigh", "max"], default="medium")
    r.add_argument("--trials", type=int, required=True, help="scored trials wanted per task")
    r.add_argument("--max-usd", type=float, required=True,
                   help="start no new trials past this; those in flight still finish")
    r.add_argument("--workers", type=int, default=4)
    r.add_argument("--out")
    p = sub.add_parser("report")
    p.add_argument("path")
    p.add_argument("--k", type=int, nargs="+", default=[1, 2, 5])
    args = parser.parse_args()
    if args.command == "run":
        path = args.out or f"runs/{args.model}-{args.effort}.jsonl"
        run(anthropic.Anthropic(), args.model, args.effort, args.trials, args.max_usd,
            args.workers, path)
        print(f"Results: {path}")
    else:
        print(report(load(args.path), sorted(set(args.k))))


# True only when this file is run directly, not when the tests import it.
if __name__ == "__main__":
    main()
