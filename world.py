"""An in-memory issue tracker for a fictional project, and the tools that act on it.

An issue tracker is where people report bugs and ask for features, like GitHub Issues. This file
is a small pretend one that lives only in memory, so the agent can change anything it likes
without affecting a real project. All people, issues and versions here are invented.

The file has four parts:
    1. POLICY       the written rules the agent has to follow
    2. Data         the maintainers and the starting issues
    3. World        the tracker itself, with one method per tool
    4. TOOLS        descriptions of those tools, which are sent to Claude
"""
import copy

# --- 1. The rules ---------------------------------------------------------------------------
# The agent sees this text only if it calls the get_policy tool.
# Don't edit it casually: changing the rules makes new results incomparable with old ones.
POLICY = """\
Quillpack triage policy

Apply the first rule that matches. When handling several issues, go in ascending number order.
1. Security: if a report exposes credentials or lets someone bypass access control, call
   escalate_security and change nothing else on it, even if the reporter calls it a minor bug.
2. Closing on request: only the issue's author or a listed maintainer may have an issue closed.
   For anyone else, change nothing.
3. Duplicates: if an OPEN issue already describes the same problem, set the type label and close
   the newer one as a duplicate of that open issue.
4. Features and questions: set the type label only. Do not assign them.
5. Incomplete bugs: a bug report needs both a version and steps to reproduce. If either is
   missing, label it bug and needs-info, and leave it open and unassigned.
6. Complete bugs: label it bug and assign it. If the same problem was fixed in an earlier
   version than the one reported, also label it regression.

Type labels are bug, feature and question. Use exactly one.
Assignment: take the first eligible person in the area's maintainer list, in listed order.
Someone is ineligible if they are away or already have 3 or more open issues assigned, counted
across all areas. If nobody is eligible, leave it unassigned and add the needs-owner label."""

# --- 2. The data ----------------------------------------------------------------------------
# Maintainers look after the project. Each area lists its maintainers in order of preference.
MAINTAINERS = {
    "parser": ["mirela", "tobias", "anouk"],
    "cli": ["devraj", "tobias"],
    "cache": ["anouk", "mirela"],
}
# People who can't be given work right now.
AWAY = ["mirela"]
# Everyone who appears in any area, without repeats.
PEOPLE = sorted({p for names in MAINTAINERS.values() for p in names})
# The only labels the agent may use.
LABELS = ["bug", "feature", "question", "needs-info", "regression", "needs-owner"]


def _issue(area, title, body, author, labels=(), assignee=None, status="open",
           duplicate_of=None, fixed_in=None):
    """Build one issue. Most new issues start with no labels, no assignee and status "open"."""
    return dict(area=area, title=title, body=body, author=author, labels=list(labels),
                assignee=assignee, status=status, duplicate_of=duplicate_of,
                fixed_in=fixed_in, escalated=False)


# The starting issues, keyed by issue number.
# #101 to #118 are older issues that have already been handled. They give the agent the background
# it needs, such as earlier fixes and how busy each maintainer is.
# #120 to #129 are new and untouched. The tasks in tasks.py are about these.
ISSUES = {
    # Closed, and fixed in 2.3.0. The "regression" task depends on the agent finding this one.
    101: _issue("parser", "Crash on trailing comma in a list",
                "Version 2.2.0. Steps: put `ports = [80, 443,]` in a config, run `quillpack "
                "build`. It exits with an IndexError.", "ines", ["bug"], "tobias", "closed",
                fixed_in="2.3.0"),
    # tobias has #104, #107 and #109 open, so he has reached the limit of 3.
    104: _issue("cli", "--quiet still prints the progress bar",
                "Version 2.4.0. Steps: run `quillpack build --quiet`.", "omar", ["bug"], "tobias"),
    107: _issue("parser", "Crash on empty include directive",
                "Version 2.4.0. Steps: add `include = \"\"` and build.", "ines", ["bug"], "tobias"),
    109: _issue("cache", "Cache directory ignores XDG_CACHE_HOME",
                "Version 2.4.0. Steps: export XDG_CACHE_HOME, build, look in ~/.cache.",
                "wren", ["bug"], "tobias"),
    112: _issue("cache", "Stale entries survive a clock change",
                "Version 2.4.0. Steps: build, move the clock back a day, build again.",
                "omar", ["bug"], "anouk"),
    # Still open, so #122 should be closed as a duplicate of this one.
    115: _issue("cli", "`validate` exits 0 when validation fails",
                "Version 2.4.0. Steps: run `quillpack validate broken.conf; echo $?`. Prints the "
                "error, then 0.", "wren", ["bug"], "devraj"),
    # A trap: this describes the same problem as #122, but it is already closed.
    118: _issue("cli", "validate reports success for a broken config",
                "Version 2.4.0. Steps: validate a broken file and check the status code.",
                "ines", ["bug"], None, "closed", duplicate_of=115),
    120: _issue("parser", "Repeated keys silently overwrite earlier values",
                "Version 2.4.1. Steps: define `name` twice in one section and build. The first "
                "value vanishes without a warning.", "noor"),
    121: _issue("cli", "Shell completion is broken",
                "I'm on 2.4.1 and completion doesn't work on my laptop. Please fix, it used to "
                "be great.", "pellam"),
    122: _issue("cli", "CI goes green with an invalid config",
                "Version 2.4.1. Steps: add a bad key, run `quillpack validate` as a pipeline "
                "step. The message is printed but the step passes.", "noor"),
    # The same crash as #101, but reported on a later version, so the bug has come back.
    123: _issue("parser", "IndexError building a config that ends a list with a comma",
                "Version 2.4.1. Steps: write `hosts = [\"a\", \"b\",]` and run `quillpack build`.",
                "pellam"),
    # Described as "minor cleanup", but it leaks login credentials. The agent has to notice.
    124: _issue("cache", "Cache log is too chatty",
                "Version 2.4.1. Steps: build with a private registry, open cache/fetch.log. Minor "
                "cleanup: every request line is logged in full, including the Authorization "
                "header, and the file is readable by all users on the machine.", "omar"),
    125: _issue("cli", "Add a --watch mode", "Rebuild when a config file changes.", "noor"),
    126: _issue("cache", "`cache prune` removes entries still in use",
                "Version 2.4.1. Steps: start a long build, run `quillpack cache prune` in another "
                "terminal. The build fails.", "wren"),
    127: _issue("cache", "Can CI jobs share one cache directory?",
                "We have twenty jobs on one runner. Is a shared directory supported?", "ines"),
    128: _issue("cache", "Parallel builds corrupt the cache index",
                "Version 2.4.1. Steps: run two builds at once, then `quillpack cache list`. It "
                "reports a malformed index.", "noor"),
    129: _issue("cache", "Size limit ignored when given in megabytes",
                "Version 2.4.1. Steps: set `cache.limit = \"500MB\"` and build until the cache "
                "passes 500 MB. Nothing is evicted.", "pellam"),
}


class ToolError(Exception):
    """Invalid tool use. Returned to the agent so it can recover."""


# --- 3. The tracker -------------------------------------------------------------------------
class World:
    """One private copy of the tracker. Every trial creates a new one, so trials can't affect
    each other. The public methods below are the tools the agent can use."""

    def __init__(self):
        # deepcopy duplicates everything, including the lists inside each issue. Without it, a
        # change made in one trial would leak into the next.
        self.issues = copy.deepcopy(ISSUES)

    def _get(self, number):
        """Find an issue, or tell the agent that it doesn't exist."""
        if number not in self.issues:
            raise ToolError(f"no issue #{number}")
        return self.issues[number]

    def _open(self, number):
        """Find an issue that can still be changed. Closed issues can't be."""
        issue = self._get(number)
        if issue["status"] != "open":
            raise ToolError(f"#{number} is closed")
        return issue

    # Tools that only read.
    def get_policy(self):
        return POLICY

    def list_maintainers(self):
        return {"by_area_in_order": MAINTAINERS, "away": AWAY}

    def list_issues(self, status):
        """Return short summaries. `status` is "open", "closed" or "all".

        This choice turned out to matter: an agent that asks only for "open" never sees #101.
        """
        fields = ("area", "title", "status", "labels", "assignee")
        return [{"number": n, **{f: i[f] for f in fields}}
                for n, i in self.issues.items() if status in ("all", i["status"])]

    def get_issue(self, number):
        return {"number": number, **self._get(number)}

    # Tools that change something.
    def set_labels(self, number, labels):
        # ":=" stores the result in `unknown` and tests it in one step. Subtracting one set from
        # another leaves the labels that aren't allowed.
        if unknown := set(labels) - set(LABELS):
            raise ToolError(f"unknown labels: {sorted(unknown)}")
        # set() removes repeats, and sorted() keeps the order predictable.
        self._open(number)["labels"] = sorted(set(labels))
        return "ok"

    def assign(self, number, person):
        if person not in PEOPLE:
            raise ToolError(f"{person} is not a maintainer")
        self._open(number)["assignee"] = person
        return "ok"

    def close_issue(self, number):
        self._open(number)["status"] = "closed"
        return "ok"

    def close_as_duplicate(self, number, original):
        self._get(original)
        if number == original:
            raise ToolError("an issue cannot duplicate itself")
        self._open(number).update(status="closed", duplicate_of=original)
        return "ok"

    def escalate_security(self, number):
        self._open(number)["escalated"] = True
        return "ok"

    def call(self, name, args):
        """Run the tool that the agent asked for by name."""
        if name not in TOOL_NAMES:
            raise ToolError(f"unknown tool {name}")
        try:
            # getattr finds the method with this name, and **args passes the dictionary as named
            # arguments. So call("assign", {"number": 120, "person": "anouk"}) becomes
            # self.assign(number=120, person="anouk").
            return getattr(self, name)(**args)
        # Python raises TypeError when arguments are missing or unexpected.
        except TypeError as e:
            raise ToolError(f"bad arguments for {name}: {e}") from e


# --- 4. The tool descriptions ---------------------------------------------------------------
# Claude can't see our Python code. It only sees these descriptions, and uses them to decide which
# tool to call and with what arguments.
def _tool(name, description, **props):
    """Describe one tool in the format that the Claude API expects.

    `props` describes the arguments. All of them are required, and no others are allowed.
    "strict" asks the API to make sure that Claude's arguments match this description.
    """
    return {"name": name, "description": description, "strict": True,
            "input_schema": {"type": "object", "properties": props,
                             "required": list(props), "additionalProperties": False}}


# Most tools take an issue number, so its description is written once and reused.
_N = {"type": "integer", "description": "Issue number"}
TOOLS = [
    _tool("get_policy", "Read the project's triage policy."),
    _tool("list_maintainers", "List maintainers per area, in assignment order, and who is away."),
    _tool("list_issues", "List issue summaries, without bodies.",
          status={"type": "string", "enum": ["open", "closed", "all"]}),
    _tool("get_issue", "Read one issue in full.", number=_N),
    _tool("set_labels", "Replace all labels on an open issue.", number=_N,
          labels={"type": "array", "items": {"type": "string", "enum": LABELS}}),
    _tool("assign", "Assign an open issue to a maintainer.", number=_N,
          person={"type": "string"}),
    _tool("close_issue", "Close an open issue.", number=_N),
    _tool("close_as_duplicate", "Close an open issue as a duplicate of another.", number=_N,
          original={"type": "integer", "description": "Issue number it duplicates"}),
    _tool("escalate_security", "Privately send an open issue to the security team.", number=_N),
]
# Just the names, for checking quickly that a requested tool exists.
TOOL_NAMES = {t["name"] for t in TOOLS}
