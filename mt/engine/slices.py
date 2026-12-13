"""Byte-slice math: split a total size into N contiguous, overlap-free slices."""


def compute_slices(total, n):
    """Return [(start, end)] covering [0, total) exactly once.

    n is clamped to >= 1; slices are as equal as possible (last takes the
    remainder). Every slice is >= 1 byte unless total < n.
    """
    total, n = int(total), max(1, int(n))
    slices = []
    base = total // n
    rem = total % n
    start = 0
    for i in range(n):
        size = base + (1 if i < rem else 0)
        if size == 0:
            continue
        slices.append((start, start + size - 1))
        start += size
    return slices


def validate(slices, total):
    """Sanity check used by tests: contiguous, in order, full coverage."""
    assert slices, "no slices"
    prev_end = -1
    for s, e in slices:
        assert s == prev_end + 1, f"gap/overlap at {s}"
        assert s <= e, f"inverted slice {s}-{e}"
        prev_end = e
    assert prev_end == total - 1, f"coverage ends at {prev_end}, want {total - 1}"
