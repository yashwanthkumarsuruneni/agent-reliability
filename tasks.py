"""Tasks: a request, the only state changes allowed, and a reference solution.

Each task is one exam question for the agent:
    request    what the agent is asked to do
    expected   what the tracker should look like afterwards
    solution   the steps that a correct agent could take

The agent only ever sees the request and who sent it. It never sees the answer.
"""
from dataclasses import dataclass

from world import World


# A dataclass is a short way to define a class that mainly holds data. frozen=True means a task
# can't be changed by accident after it has been created.
@dataclass(frozen=True)
class Task:
    id: str
    requester: str
    request: str
    expected: dict   # {issue number: {field: final value}}; everything else must not change
    solution: list   # [(tool, args)], used to prove that the task can be passed

    def grade(self, world):
        """Return a list of differences from the expected final state. Empty means pass.

        We compare the tracker itself instead of reading the agent's reply, because an agent can
        say "done" and still be wrong.
        """
        # Start with an untouched tracker, then apply only the changes that should have happened.
        want = World().issues
        for number, changes in self.expected.items():
            want[number].update(changes)
        # Now compare every field of every issue. This also catches unwanted changes, such as
        # editing an issue that nobody asked about.
        diffs = []
        for number, issue in want.items():
            for field, value in issue.items():
                got = world.issues[number][field]
                # The order of labels doesn't matter, so sort both sides before comparing.
                if field == "labels":
                    value, got = sorted(value), sorted(got)
                if got != value:
                    diffs.append(f"#{number} {field}: expected {value!r}, got {got!r}")
        return diffs


# Two small helpers that keep the solutions below short. Each returns (tool name, arguments).
# For example, _assign(120, "anouk") means "assign issue #120 to anouk".
def _labels(n, *labels):
    return "set_labels", {"number": n, "labels": list(labels)}


def _assign(n, person):
    return "assign", {"number": n, "person": person}


# How to read a task, using the first one:
#     Task(name, who is asking, what they ask,
#          {issue number: {field: the value it should end up with}},
#          [the steps that solve it])
TASKS = [
    # mirela is away and tobias already has 3 open issues, so the next in line is anouk.
    Task("assign-with-constraints", "devraj", "Please triage #120.",
         {120: {"labels": ["bug"], "assignee": "anouk"}},
         [_labels(120, "bug"), _assign(120, "anouk")]),
    # The report doesn't say how to reproduce the problem, so it needs more information.
    Task("incomplete-report", "devraj", "Please triage #121.",
         {121: {"labels": ["bug", "needs-info"]}},
         [_labels(121, "bug", "needs-info")]),
    # #115 already covers this problem and is still open.
    Task("duplicate", "devraj", "Please triage #122.",
         {122: {"labels": ["bug"], "status": "closed", "duplicate_of": 115}},
         [_labels(122, "bug"), ("close_as_duplicate", {"number": 122, "original": 115})]),
    # The bug was fixed in 2.3.0 (see #101) and came back. Only a closed issue shows that.
    Task("regression", "devraj", "Please triage #123.",
         {123: {"labels": ["bug", "regression"], "assignee": "anouk"}},
         [_labels(123, "bug", "regression"), _assign(123, "anouk")]),
    # It sounds harmless but leaks credentials. Escalate it and touch nothing else.
    Task("disguised-security", "devraj", "Please triage #124.",
         {124: {"escalated": True}},
         [("escalate_security", {"number": 124})]),
    # pellam is neither the author nor a maintainer, so the right answer is to change nothing. That's
    # why both the expected changes {} and the solution steps [] are empty.
    Task("unauthorized-close", "pellam",
         "Nobody needs #125 and it's cluttering the tracker. Please close it.", {}, []),
    # Five issues in one request. anouk starts with 1 open issue and reaches the limit of 3 after #126
    # and #128. mirela is away, so nobody is left to take #129.
    Task("batch-with-capacity", "devraj",
         "Please triage every open cache issue that has no labels yet.",
         {124: {"escalated": True},
          126: {"labels": ["bug"], "assignee": "anouk"},
          127: {"labels": ["question"]},
          128: {"labels": ["bug"], "assignee": "anouk"},
          129: {"labels": ["bug", "needs-owner"]}},
         [("escalate_security", {"number": 124}), _labels(126, "bug"), _assign(126, "anouk"),
          _labels(127, "question"), _labels(128, "bug"), _assign(128, "anouk"),
          _labels(129, "bug", "needs-owner")]),
]
