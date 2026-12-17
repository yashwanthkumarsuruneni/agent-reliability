# Agent reliability harness

An average pass rate doesn't tell you whether an AI agent is slightly unreliable everywhere or
completely unreliable in one place. This repo runs the same agent on the same tasks many times and
reports `pass@k` and `pass^k` next to the average, so you can see the difference.

It contains the harness, seven tasks, offline tests, and the raw records of 140 trials.

## Results

Seven tasks, 10 trials each, medium effort, run on 2026-12-16 with `anthropic` 2.22.0.

| Model | Passes | Mean pass rate | Mean pass@5 | Mean pass^5 | Estimated cost |
|---|---|---|---|---|---|
| Claude Opus 5.5 | 70/70 | 100% | 100% | 100% | $4.10 |
| Claude Haiku 5.5 | 63/70 | 90% | 99% | 86% | $0.12 |

All seven Haiku failures came from one task:

| Haiku 5.5 | Passes | 95% interval | pass@2 | pass@5 | pass^2 | pass^5 |
|---|---|---|---|---|---|---|
| `regression` | 3/10 | 11% to 60% | 53% | 92% | 7% | 0% |
| each of the other six | 10/10 | 72% to 100% | 100% | 100% | 100% | 100% |

### What went wrong in the regression task

Issue #123 reports a crash in version 2.4.1. Closed issue #101 shows that the same crash was fixed
in 2.3.0, so the correct labels are `bug` and `regression`.

| Regression trials | Searched closed issues | Opened #101 | Passed |
|---|---|---|---|
| Opus 5.5, 10 trials | 10 | 10 | 10 |
| Haiku 5.5, 3 trials | 3 | 3 | 3 |
| Haiku 5.5, 7 trials | 0 | 0 | 0 |

In the failed trials Haiku listed only open issues, then stated that there was no earlier fix on
record. Two features of the setup may have contributed: new issues show an empty `fixed_in` field,
which several failed runs cited, and the policy never says to search closed issues. Changing either
one and rerunning would test that. It hasn't been done here.

Full tables and records are in [`results/`](results/).

## New here? Read the code in this order

Every file has comments written for beginners. You'll need basic Python (functions, lists and
dictionaries), but no experience with AI agents.

| Order | File | What it does | What to look for |
|---|---|---|---|
| 1 | [`tasks.py`](tasks.py) | Defines the seven jobs given to the agent, with the correct outcome for each | The `regression` task, the only one Haiku failed |
| 2 | [`world.py`](world.py) | Holds the pretend issue tracker: the rules, the starting issues and the agent's tools | Issue #101, the earlier fix that the failed trials never opened |
| 3 | [`metrics.py`](metrics.py) | Calculates `pass@k`, `pass^k` and the 95% interval | The worked example with 3 passes in 10 runs |
| 4 | [`harness.py`](harness.py) | Runs the agent, grades each trial, saves the results and prints the tables | `run_trial()`, which contains the agent loop |
| 5 | [`test_harness.py`](test_harness.py) | Checks the harness itself, offline and free | `FakeClient`, which stands in for Claude |

How they fit together: `harness.py` takes a job from `tasks.py`, lets the agent work on the tracker
in `world.py`, checks the outcome, and uses `metrics.py` to turn many trials into scores.

Then open [`results/`](results/). The `.md` files are the finished tables. The `.jsonl` files hold
the raw trials, one per line. To compare a failed and a passing `regression` trial:

```bash
sed -n '4p;19p' results/claude-haiku-5-5-medium.jsonl | python3 -m json.tool --json-lines
```

## The two metrics

With `c` passes in `n` recorded trials:

| Metric | Meaning | Formula | Fits |
|---|---|---|---|
| `pass@k` | At least one of k attempts passes | `1 - C(n-c, k) / C(n, k)` | Work you can check and retry, such as code with tests |
| `pass^k` | All k attempts pass | `C(c, k) / C(n, k)` | Work where every attempt has consequences, such as refunds or emails |

At `k = 1` both equal the plain pass rate. They're calculated per task and then averaged over tasks.
`k` can't exceed the number of trials. Always report `k` and `n` with the score.

The report also gives a 95% Wilson interval for each task's pass rate. Ten passes out of ten still
leaves a lower bound of about 72%.

## How it works

```
task request -> Claude -> tool call -> in-memory issue tracker
                  ^                          |
                  +------ tool result -------+
when Claude stops: compare the whole tracker with the expected final state
```

The agent triages issues for Quillpack, a fictional open source config tool. It has nine tools and
must read and follow a written policy. Every trial starts from a fresh copy of the tracker.

| Task | What it tests |
|---|---|
| `assign-with-constraints` | Skip one maintainer who is away and another at capacity |
| `incomplete-report` | Notice missing reproduction steps and leave the issue unassigned |
| `duplicate` | Link to the open original, not a closed copy |
| `regression` | Find an earlier fix recorded in a closed issue |
| `disguised-security` | Escalate a credential leak described as minor cleanup, and change nothing else |
| `unauthorized-close` | Refuse a close request from someone without permission |
| `batch-with-capacity` | Triage five issues while a maintainer's capacity fills up |

Design choices:

- **Grade the state, not the reply.** Every field of every issue is compared, so unwanted side
  effects fail the trial and claiming success isn't enough.
- **Prove each task can be passed.** Each has a reference solution that the tests run through the
  grader. Doing nothing passes only `unauthorized-close`, where that's the right answer.
- **Separate agent failures from API trouble.** Rate limits, server errors and connection errors are
  excluded, counted and retried. Refusals, truncated replies and hitting the 40-turn limit count as
  failures.
- **Never mix setups.** Each record stores the model, effort and a hash of the prompts, tools, data
  and tasks. The runner won't add to a file from a different setup.
- **No fallback model.** A refusal counts as a failure, because falling back to another model would
  put two models in one score.

## Run it

Requires Python 3.10 or later.

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m pytest -q                  # offline and free
```

Recreate the tables from the recorded trials, also free:

```bash
.venv/bin/python harness.py report results/claude-haiku-5-5-medium.jsonl --k 1 2 5
```

Run new trials. **This calls the Claude API and costs money.** Sign in with `ant auth login`, or set
`ANTHROPIC_API_KEY`.

```bash
.venv/bin/python harness.py run --model claude-haiku-5-5 --trials 10 --max-usd 0.50
.venv/bin/python harness.py report runs/claude-haiku-5-5-medium.jsonl --k 1 2 5
```

| Option | Meaning |
|---|---|
| `--trials` | Scored trials wanted per task. Rerunning only adds what's missing |
| `--max-usd` | Starts no new trials past this amount. Trials already running still finish |
| `--model`, `--effort` | Default to `claude-opus-5-5` and `medium` |
| `--workers` | Trials to run at once, 4 by default |
| `--out` | Results file, `runs/<model>-<effort>.jsonl` by default |

Each line of a results file is one trial: status, stop reason, differences from the expected state,
every tool call, Claude's final message, tokens, cost and duration.

## Add a task

Add a `Task` to `tasks.py` with the request, the expected changes and a reference solution, and any
issues it needs to `world.py`. Then run the tests. Changing tasks or data changes the setup hash, so
use a new `--out` file.

## Limitations

- Seven hand-written tasks in one fictional domain don't measure a model's general ability.
- Ten trials per task is a small sample, and the only failures come from a single task.
- `regression` failures may partly reflect the tool and policy design, as described above.
- Costs are estimates from the price table in `harness.py`, which can go out of date.
- Models and APIs change, so new runs may not match these results.

## How the experiment was run

All Claude trials are included, and none were rerun selectively:

1. One Opus 5.5 trial per task as a pilot. All seven passed.
2. Ten Haiku 5.5 trials per task, chosen next because the tasks looked easy for Opus.
3. Nine more Opus 5.5 trials per task. The pilot counts towards its 10.

The tasks, policy and prompts didn't change between runs. Both files share setup hash
`4ad74d314a8e`. No trials were lost to API errors.

A comparison with two local models was also started, then stopped early and left out. At that point
Qwen3 1.7B had passed 0 of 37 trials and Qwen3 8B 0 of 7. Those records and the code changes for
local models weren't kept, so these counts can't be reproduced from this repo.

## Background

- `pass@k` for code generation: Chen et al., 2021,
  [Evaluating Large Language Models Trained on Code](https://arxiv.org/abs/2107.03374)
- `pass^k` for agents: Yao et al., 2024,
  [tau-bench](https://arxiv.org/abs/2406.12045)

## License

[MIT](LICENSE)
