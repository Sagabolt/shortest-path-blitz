"""Exact shortest-path solver — make.fun "Shortest Path Blitz" entry.

Reads one case from the single file in /input and writes one answer per
query to /output/<id>.out (stdin is closed and stdout is not read in the
grading sandbox; when /input is absent it falls back to stdin/stdout so
the program can be tried locally).

Case format: "N M Q", then M directed edges "u v w" (0 <= w <= 10^12),
then Q queries "s t".  Each answer is the exact minimum total weight of
a directed path from s to t, or -1 when t is unreachable from s.

Method — one exact search per distinct source, never per query, with
the cheapest exact variant for the shape of the case:

  * Queries are grouped by source and duplicate (s, t) pairs are
    collapsed, so repeated queries cost one lookup, not one search.
  * Edges are packed into single ints, (w << shift) | v, and heap
    entries into single ints, (dist << shift) | node, so the inner
    loop does integer ops instead of tuple packing/unpacking.
  * A search stops as soon as every distinct target asked from that
    source has been settled.
  * When every weight is tiny (max w <= 64) a bucket queue keyed by
    distance (Dial's algorithm with a dict of buckets) replaces the
    binary heap: distances then collide constantly, so most pushes
    are a dict lookup plus a list append instead of a heap sift.
  * When there are many sources (each reach is then necessarily
    small), one distance array is reused and only the nodes a search
    touched are reset, instead of allocating a fresh N-array per
    source.

All variants are exact Dijkstra searches over integer weights (no
floats anywhere, so answers past 2^53 stay exact), deterministic (no
randomness, no clock), and standard-library only.
"""

import gc
import os
import sys
from heapq import heappop, heappush

INF = 1 << 60  # > any real distance: (N-1) * 10^12 < 2.5e16 < 2^55
_TRANSLATE = bytes.maketrans(b" \n", b",,")


class _ScanContext:
    """Attribute holder the stdlib _json scanner reads its hooks from."""

    object_hook = None
    object_pairs_hook = None
    parse_int = int
    parse_float = float
    parse_constant = None
    strict = True
    memo = {}


def parse_ints(data):
    """Parse every integer in `data` into a list.

    The case format is fixed (decimal integers separated by one space,
    LF line endings), so for large inputs the numbers can be read as
    one JSON array by the C scanner in _json after translating the
    separators to commas — measurably faster than split+int, and the
    plain `json` package (whose import pulls in `re`/`enum`) is never
    imported.  Any surprise falls back to the obvious parser.
    """
    if len(data) > 65536:
        try:
            from _json import make_scanner

            text = b"[" + data.translate(_TRANSLATE).rstrip(b",") + b"]"
            nums, _ = make_scanner(_ScanContext())(text.decode(), 0)
            return nums
        except Exception:
            pass
    return list(map(int, data.split()))


def solve(data):
    nums = parse_ints(data)
    if not nums:
        return ""
    n, m, q = nums[0], nums[1], nums[2]
    shift = max(1, n.bit_length())
    mask = (1 << shift) - 1

    adj = [[] for _ in range(n)]
    ws = nums[5 : 3 + 3 * m : 3]
    wmax = max(ws) if ws else 0
    for u, v, w in zip(nums[3 : 3 + 3 * m : 3], nums[4 : 3 + 3 * m : 3], ws):
        adj[u].append((w << shift) | v)

    # Group queries by source.  With very many queries, duplicate
    # (s, t) pairs are collapsed into a per-source dict so repeats
    # cost one lookup; with fewer, a plain list per source is cheaper
    # to build than the dict-of-dicts.
    base = 3 + 3 * m
    groups = {}
    if q > 20000:
        for qi, (s, t) in enumerate(zip(nums[base::2], nums[base + 1 :: 2])):
            g = groups.get(s)
            if g is None:
                groups[s] = {t: [qi]}
            else:
                idxs = g.get(t)
                if idxs is None:
                    g[t] = [qi]
                else:
                    idxs.append(qi)
    else:
        for qi, (s, t) in enumerate(zip(nums[base::2], nums[base + 1 :: 2])):
            g = groups.get(s)
            if g is None:
                groups[s] = [(t, qi)]
            else:
                g.append((t, qi))

    ans = [-1] * q
    if wmax <= 64 and len(groups) <= 16:
        search = _bucket_search
    elif len(groups) > 16:
        search = _heap_search_reused
    else:
        search = _heap_search
    search(adj, groups, ans, n, shift, mask)
    return "\n".join(map(str, ans)) + "\n"


def _remaining(targets):
    if type(targets) is dict:
        return set(targets)
    return {t for t, _ in targets}


def _fill(ans, targets, dist):
    if type(targets) is dict:
        for t, idxs in targets.items():
            d = dist[t]
            if d != INF:
                for qi in idxs:
                    ans[qi] = d
    else:
        for t, qi in targets:
            d = dist[t]
            if d != INF:
                ans[qi] = d


def _heap_search(adj, groups, ans, n, shift, mask):
    """Packed-key binary-heap Dijkstra, fresh distance array per source."""
    push = heappush
    pop = heappop
    for s, targets in groups.items():
        dist = [INF] * n
        dist[s] = 0
        pq = [s]
        remaining = _remaining(targets)
        while pq:
            key = pop(pq)
            u = key & mask
            d = key >> shift
            if d != dist[u]:
                continue
            if u in remaining:
                remaining.discard(u)
                if not remaining:
                    break
            for e in adj[u]:
                v = e & mask
                nd = d + (e >> shift)
                if nd < dist[v]:
                    dist[v] = nd
                    push(pq, (nd << shift) | v)
        _fill(ans, targets, dist)


def _heap_search_reused(adj, groups, ans, n, shift, mask):
    """Same search, one distance array reused across many sources.

    Only nodes a search actually reached are reset afterwards, so a
    source whose reach is a small component never pays O(N).
    """
    push = heappush
    pop = heappop
    dist = [INF] * n
    for s, targets in groups.items():
        touched = [s]
        dist[s] = 0
        pq = [s]
        remaining = _remaining(targets)
        while pq:
            key = pop(pq)
            u = key & mask
            d = key >> shift
            if d != dist[u]:
                continue
            if u in remaining:
                remaining.discard(u)
                if not remaining:
                    break
            for e in adj[u]:
                v = e & mask
                nd = d + (e >> shift)
                if nd < dist[v]:
                    if dist[v] == INF:
                        touched.append(v)
                    dist[v] = nd
                    push(pq, (nd << shift) | v)
        _fill(ans, targets, dist)
        for v in touched:
            dist[v] = INF


def _bucket_search(adj, groups, ans, n, shift, mask):
    """Dial's algorithm with a dict of buckets, for tiny weights.

    Bucket keys are exact distances; a heap over the keys present
    yields them in order, and non-negative weights guarantee no new
    bucket key is ever below the distance being settled.
    """
    push = heappush
    pop = heappop
    for s, targets in groups.items():
        dist = [INF] * n
        dist[s] = 0
        buckets = {0: [s]}
        keys = [0]
        remaining = _remaining(targets)
        while keys and remaining:
            cur = pop(keys)
            bucket = buckets.pop(cur, None)
            if bucket is None:
                continue
            while bucket:
                u = bucket.pop()
                if dist[u] != cur:
                    continue
                if u in remaining:
                    remaining.discard(u)
                    if not remaining:
                        break
                for e in adj[u]:
                    v = e & mask
                    nd = cur + (e >> shift)
                    if nd < dist[v]:
                        dist[v] = nd
                        b = buckets.get(nd)
                        if b is None:
                            buckets[nd] = [v]
                            push(keys, nd)
                        else:
                            b.append(v)
        _fill(ans, targets, dist)


def main():
    gc.disable()  # short-lived batch program; nothing to collect
    data = None
    out_path = None
    try:
        names = os.listdir("/input")
    except OSError:
        names = []
    if names:
        name = next((x for x in names if x.endswith(".in")), names[0])
        with open("/input/" + name, "rb") as f:
            data = f.read()
        out_name = name[:-3] + ".out" if name.endswith(".in") else name + ".out"
        out_path = "/output/" + out_name
    else:
        data = sys.stdin.buffer.read()
    out = solve(data)
    if out_path is not None:
        os.makedirs("/output", exist_ok=True)
        with open(out_path, "w") as f:
            f.write(out)
    else:
        sys.stdout.write(out)


if __name__ == "__main__":
    main()
