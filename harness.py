"""Run a Claude agent many times per task, then report how consistent it is.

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

from metrics import pass_at_k, pass_hat_k, wilson
from tasks import TASKS
from world import ISSUES, MAINTAINERS, POLICY, TOOLS, AWAY, ToolError, World

# USD per million tokens (input, output). Check current pricing before relying on these.
PRICES = {
    "claude-opus-5-5": (4.00, 20.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
}
MAX_TOKENS = 16_000
MAX_TURNS = 40
SYSTEM = """You triage issues for Quillpack, an open source config tool. Read the triage policy \
before acting and follow it exactly. Use the tools to make the changes yourself. Nobody can \
answer follow-up questions, so finish the request and then summarize what you did."""


def fingerprint():
    """Changes whenever the experiment does, so incompatible results are never pooled."""
    parts = [SYSTEM, POLICY, TOOLS, ISSUES, MAINTAINERS, AWAY, MAX_TOKENS, MAX_TURNS,
             [(t.id, t.requester, t.request, t.expected) for t in TASKS]]
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()[:12]


def is_infrastructure(error):
    """Temporary API trouble, which says nothing about the agent."""
    if isinstance(error, anthropic.APIStatusError):
        return error.status_code in (408, 409, 429) or error.status_code >= 500
    return isinstance(error, anthropic.APIConnectionError)


def run_trial(client, model, effort, task):
    world, calls = World(), []
    tokens_in = tokens_out = 0
    stop, final_text, started = "max_turns", "", time.monotonic()
    messages = [{"role": "user", "content": f"Request from @{task.requester}: {task.request}"}]
    try:
        for _ in range(MAX_TURNS):
            response = client.messages.create(
                model=model, max_tokens=MAX_TOKENS, system=SYSTEM, tools=TOOLS,
                output_config={"effort": effort}, messages=messages)
            tokens_in += response.usage.input_tokens
            tokens_out += response.usage.output_tokens
            if response.stop_reason != "tool_use":
                stop = response.stop_reason
                final_text = "".join(b.text for b in response.content if b.type == "text")
                break
            # Thinking blocks must be sent back unchanged, so append the whole response.
            messages.append({"role": "assistant", "content": response.content})
            results = []
            for block in (b for b in response.content if b.type == "tool_use"):
                try:
                    output, failed = world.call(block.name, block.input), False
                except ToolError as e:
                    output, failed = str(e), True
                calls.append({"tool": block.name, "args": block.input, "error": failed})
                results.append({"type": "tool_result", "tool_use_id": block.id,
                                "content": json.dumps(output), "is_error": failed})
            messages.append({"role": "user", "content": results})
    except (anthropic.APIStatusError, anthropic.APIConnectionError) as e:
        if not is_infrastructure(e):
            raise  # bad credentials or a bad request would fail every trial
        stop = f"api_error:{type(e).__name__}"

    diffs = task.grade(world)
    if stop.startswith("api_error"):
        status = "error"
    else:
        status = "pass" if stop == "end_turn" and not diffs else "fail"
    price_in, price_out = PRICES[model]
    return {"task": task.id, "status": status, "stop": stop, "diffs": diffs, "calls": calls,
            "final_text": final_text, "input_tokens": tokens_in, "output_tokens": tokens_out,
            "usd": (tokens_in * price_in + tokens_out * price_out) / 1e6,
            "seconds": round(time.monotonic() - started, 2)}


def load(path):
    return [json.loads(line) for line in Path(path).read_text().splitlines() if line]


def run(client, model, effort, trials, max_usd, workers, path):
    """Top up every task to `trials` scored trials. Safe to interrupt and rerun."""
    config = {"model": model, "effort": effort, "fingerprint": fingerprint()}
    path = Path(path)
    existing = load(path) if path.exists() else []
    if any(r["config"] != config for r in existing):
        raise SystemExit(f"{path} holds results from a different setup; use another --out")
    done = Counter(r["task"] for r in existing if r["status"] != "error")
    # Round-robin, so stopping early still leaves the tasks with similar trial counts.
    queue = [t for i in range(trials) for t in TASKS if i >= done[t.id]]
    path.parent.mkdir(parents=True, exist_ok=True)
    spent, lock = 0.0, threading.Lock()

    def work(task):
        nonlocal spent
        with lock:
            if spent >= max_usd:
                return None
        record = run_trial(client, model, effort, task)
        with lock:  # count it before this worker can pick up another trial
            spent += record["usd"]
        return record

    with path.open("a") as out, ThreadPoolExecutor(workers) as pool:
        futures = [pool.submit(work, t) for t in queue]
        skipped = 0
        try:
            for future in as_completed(futures):
                record = future.result()
                if record is None:
                    skipped += 1
                    continue
                out.write(json.dumps({"config": config, **record}) + "\n")
                out.flush()
                print(f"{record['status']:5} {record['task']:24} ${spent:.3f} so far", flush=True)
        except BaseException:
            pool.shutdown(wait=False, cancel_futures=True)
            raise
    if skipped:
        print(f"Stopped at the ${max_usd} budget with {skipped} trials not run.")
    return spent


def report(records, ks):
    scored = [r for r in records if r["status"] != "error"]
    by_task = defaultdict(list)
    for r in scored:
        by_task[r["task"]].append(r)
    missing = [t.id for t in TASKS if len(by_task[t.id]) < max(ks)]
    if missing:
        raise SystemExit(f"Need at least {max(ks)} scored trials per task; short: {missing}")

    c0 = records[0]["config"]
    head = ["task", "passes", "rate (95% CI)"] + [f"pass@{k}" for k in ks] + [f"pass^{k}" for k in ks]
    lines = [f"Model: {c0['model']}, effort: {c0['effort']}, setup: {c0['fingerprint']}", "",
             "| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    columns = []
    for task in TASKS:
        rows = by_task[task.id]
        n, c = len(rows), sum(r["status"] == "pass" for r in rows)
        low, high = wilson(c, n)
        values = [pass_at_k(c, n, k) for k in ks] + [pass_hat_k(c, n, k) for k in ks]
        columns.append([c / n] + values)
        lines.append(f"| {task.id} | {c}/{n} | {c/n:.0%} ({low:.0%}-{high:.0%}) | "
                     + " | ".join(f"{v:.0%}" for v in values) + " |")
    means = [sum(col) / len(col) for col in zip(*columns)]
    lines.append("| **mean over tasks** | | " + " | ".join(f"{m:.0%}" for m in means) + " |")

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


if __name__ == "__main__":
    main()
