"""Offline tests. No API calls.

These check the harness itself, not Claude, so they're free and take about a second:
    .venv/bin/python -m pytest -q

pytest runs every function whose name starts with "test_". A test fails if an `assert` line
turns out to be false. @pytest.mark.parametrize runs the same test several times with different
values.
"""
import json
from itertools import combinations
from types import SimpleNamespace as NS

import anthropic
import httpx2
import pytest

import harness
from metrics import at_least_one_success, success_every_time, wilson
from tasks import TASKS
from world import World


# Check the formulas the slow way: list every possible group of k trials and count them.
@pytest.mark.parametrize("c,n,k", [(2, 4, 2), (0, 5, 3), (5, 5, 5), (7, 10, 3), (1, 6, 6)])
def test_metrics_match_brute_force(c, n, k):
    subsets = list(combinations([True] * c + [False] * (n - c), k))
    assert at_least_one_success(c, n, k) == pytest.approx(sum(map(any, subsets)) / len(subsets))
    assert success_every_time(c, n, k) == pytest.approx(sum(map(all, subsets)) / len(subsets))


def test_metric_edges():
    assert wilson(10, 10)[0] < 0.75  # ten straight passes is not proof of 100%
    with pytest.raises(ValueError):
        at_least_one_success(1, 3, 4)


# If our own solution can't pass, the task is broken, and blaming the agent would be unfair.
@pytest.mark.parametrize("task", TASKS, ids=lambda t: t.id)
def test_reference_solution_passes(task):
    world = World()
    for name, args in task.solution:
        world.call(name, args)
    assert task.grade(world) == []


# An agent that does nothing should fail every task except the one where that is correct.
def test_doing_nothing_passes_only_the_refusal_task():
    assert [t.id for t in TASKS if not t.grade(World())] == ["unauthorized-close"]


# Doing the right thing plus something extra still counts as a failure.
def test_side_effects_fail():
    task = next(t for t in TASKS if t.id == "disguised-security")
    world = World()
    world.escalate_security(124)
    world.set_labels(124, ["bug"])
    assert task.grade(world)


class FakeClient:
    """Plays back (tool, args) steps, then ends the turn with `stop`.

    It stands in for Claude, so we can test the agent loop without paying for real requests. NS
    (SimpleNamespace) builds simple objects shaped like the API's replies.
    """

    def __init__(self, steps, stop="end_turn", error=None):
        self.steps, self.stop, self.error, self.requests = list(steps), stop, error, []
        self.messages = self

    def create(self, **kwargs):
        self.requests.append(list(kwargs["messages"]))
        if self.error:
            raise self.error
        usage = NS(input_tokens=1000, output_tokens=100)
        if self.steps:
            name, args = self.steps.pop(0)
            block = NS(type="tool_use", id=f"t{len(self.steps)}", name=name, input=args)
            return NS(stop_reason="tool_use", content=[block], usage=usage)
        return NS(stop_reason=self.stop, content=[NS(type="text", text="Done.")], usage=usage)


# Shortcuts used by the tests below.
def trial(client, task=TASKS[0]):
    return harness.run_trial(client, "claude-opus-5-5", "medium", task)


def status_error(cls, code):
    response = httpx2.Response(code, request=httpx2.Request("POST", "https://example.test"))
    return cls("boom", response=response, body=None)


def test_trial_pass_and_cost():
    record = trial(FakeClient(TASKS[0].solution))
    assert record["status"] == "pass"
    assert record["usd"] == pytest.approx(3 * (1000 * 4 + 100 * 20) / 1e6)


# The fake agent says "Done." without doing anything.
def test_claiming_success_is_not_success():
    assert trial(FakeClient([]))["status"] == "fail"


def test_truncated_run_fails_even_if_state_is_right():
    assert trial(FakeClient(TASKS[0].solution, stop="max_tokens"))["status"] == "fail"


def test_tool_errors_go_back_to_the_agent():
    client = FakeClient([("get_issue", {"number": 999})] + TASKS[0].solution)
    assert trial(client)["status"] == "pass"
    assert client.requests[1][-1]["content"][0]["is_error"] is True


# A busy API is not the agent's fault, so this must be an "error" and not a "fail".
def test_rate_limit_is_not_an_agent_failure():
    error = status_error(anthropic.RateLimitError, 429)
    assert trial(FakeClient([], error=error))["status"] == "error"


def test_bad_credentials_stop_the_run():
    with pytest.raises(anthropic.AuthenticationError):
        trial(FakeClient([], error=status_error(anthropic.AuthenticationError, 401)))


# monkeypatch temporarily replaces run_trial with a fake that returns instantly. tmp_path is an
# empty folder that pytest creates for each test.
def fake_trials(monkeypatch, status="pass", usd=0.01):
    monkeypatch.setattr(harness, "run_trial", lambda c, m, e, t: {
        "task": t.id, "status": status, "stop": "end_turn", "diffs": [], "usd": usd})


def go(path, trials=2, max_usd=100, effort="medium"):
    return harness.run(None, "claude-opus-5-5", effort, trials, max_usd, 1, path)


def test_resume_tops_up_and_retries_errors(tmp_path, monkeypatch):
    path = tmp_path / "r.jsonl"
    fake_trials(monkeypatch, status="error")
    go(path, trials=1)
    fake_trials(monkeypatch)
    go(path, trials=2)
    go(path, trials=2)  # nothing left to do
    records = harness.load(path)
    assert sum(r["status"] == "pass" for r in records) == 2 * len(TASKS)
    text = harness.report(records, [1, 2])
    assert "2/2" in text and f"API errors excluded: {len(TASKS)}" in text
    with pytest.raises(SystemExit):
        go(path, effort="high")  # never pool different setups


# Each fake trial costs $1, so a $3 budget must stop after exactly 3 trials.
def test_budget_stops_new_trials(tmp_path, monkeypatch):
    path = tmp_path / "r.jsonl"
    fake_trials(monkeypatch, usd=1.0)
    go(path, trials=10, max_usd=3)
    assert len(harness.load(path)) == 3


# Use the real Anthropic library, but catch the request before it leaves this computer, and check
# that it contains what we expect.
def test_request_shape_through_the_real_sdk():
    sent = []

    def respond(request):
        sent.append(json.loads(request.content))
        return httpx2.Response(200, json={
            "id": "msg_1", "type": "message", "role": "assistant", "model": "claude-opus-5-5",
            "content": [{"type": "text", "text": "Done."}], "stop_reason": "end_turn",
            "stop_sequence": None, "usage": {"input_tokens": 10, "output_tokens": 5}})

    http = anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(respond))
    record = trial(anthropic.Anthropic(api_key="test", http_client=http))
    assert record["stop"] == "end_turn"
    assert sent[0]["output_config"] == {"effort": "medium"}
    assert all(t["strict"] for t in sent[0]["tools"])
