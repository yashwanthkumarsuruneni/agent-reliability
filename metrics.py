"""Reliability metrics computed from c passes observed in n trials."""
from math import comb, sqrt


def _check(c, n, k):
    if not 0 <= c <= n or not 1 <= k <= n:
        raise ValueError(f"need 0 <= c <= n and 1 <= k <= n, got c={c}, n={n}, k={k}")


def pass_at_k(c, n, k):
    """Share of k-trial subsets with at least one pass."""
    _check(c, n, k)
    return 1 - comb(n - c, k) / comb(n, k)


def pass_hat_k(c, n, k):
    """Share of k-trial subsets in which every trial passes (pass^k)."""
    _check(c, n, k)
    return comb(c, k) / comb(n, k)


def wilson(c, n, z=1.96):
    """95% interval for the underlying pass rate; behaves sensibly at 0% and 100%."""
    _check(c, n, 1)
    p = c / n
    mid = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return max(0.0, mid - half), min(1.0, mid + half)
