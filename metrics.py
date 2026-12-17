"""Reliability metrics computed from c passes observed in n trials.

The names used throughout this file:
    n = how many times we ran a task        (for example 10)
    c = how many of those runs passed       (for example 3)
    k = how many attempts we're asking about (for example 2)

The idea: imagine writing each run's result on a card, then drawing k cards at random.
    at_least_one_success asks: how often does the hand contain at least one pass?
    success_every_time asks: how often is every card in the hand a pass?

Research papers call these pass@k and pass^k.

comb(n, k) is Python's built-in "n choose k": the number of different hands of k cards you
can draw from n cards. For example, comb(10, 2) is 45.
"""
from math import comb, sqrt


def _check(c, n, k):
    """Stop early on impossible input, such as asking about 5 attempts after only 3 runs."""
    if not 0 <= c <= n or not 1 <= k <= n:
        raise ValueError(f"need 0 <= c <= n and 1 <= k <= n, got c={c}, n={n}, k={k}")


def at_least_one_success(c, n, k):
    """Share of k-trial subsets with at least one pass.

    It's easier to count the opposite: hands with no passes at all. Those are drawn only from
    the n - c failures. Whatever is left must contain at least one pass.

    Example: 3 passes in 10 runs, k = 2. There are 45 pairs, and 21 contain only failures,
    so the answer is 1 - 21/45, about 53%.
    """
    _check(c, n, k)
    return 1 - comb(n - c, k) / comb(n, k)


def success_every_time(c, n, k):
    """Share of k-trial subsets in which every trial passes.

    Example: 3 passes in 10 runs, k = 2. Only 3 of the 45 pairs contain two passes,
    so the answer is 3/45, about 7%.
    """
    _check(c, n, k)
    return comb(c, k) / comb(n, k)


def wilson(c, n, z=1.96):
    """95% interval for the underlying pass rate; behaves sensibly at 0% and 100%.

    A few runs can't tell us the exact pass rate, only a plausible range for it. Passing 10 out
    of 10 gives roughly 72% to 100%, because a less-than-perfect agent can still get lucky.
    This is a standard formula called the Wilson score interval. z = 1.96 is the value that
    corresponds to 95% confidence.
    """
    _check(c, n, 1)
    p = c / n
    # The middle of the range, pulled slightly towards 50% when there are few runs.
    mid = (p + z * z / (2 * n)) / (1 + z * z / n)
    # How far the range reaches on each side. More runs make it narrower.
    half = z * sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    # A pass rate can't go below 0% or above 100%.
    return max(0.0, mid - half), min(1.0, mid + half)
