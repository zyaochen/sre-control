#!/usr/bin/env python3
"""CTL-11 Kubernetes control plane overload: every number used in the article and its figures.

Standard library only. Run: python3 calc/11.py

Sources (pinned to Kubernetes v1.37.0 / client-go v0.37.0 unless noted):
- client-go tools/cache/reflector.go: watch timeout random in [5 min, 10 min]; ListAndWatch
  backoff 800 ms doubling to a 30 s cap with jitter 1.0; reset after 2 min.
- KEP-3157 (watch-list): LIST takes about O(5 * response) temporary memory; WatchList keeps
  about 2 MB per watcher; client-go pager default page size 500.
- staging/.../flowcontrol/apf_controller.go: nominal seats = ceil(total * shares / sum(shares));
  lendable = round(nominal * lendablePercent / 100) (Go math.Round, half away from zero);
  per-level max seats = max(1, min(ceil(0.15 * nominal), nominal / handSize)).
- staging/.../flowcontrol/bootstrap/default.go: default shares, lendable %, queues, hand size.
- staging/.../flowcontrol/request/{list_work_estimator.go,config.go}: LIST seat estimation.
- staging/.../flowcontrol/dropped_requests_tracker.go: Retry-After doubles up to 32 s.
- client-go util/workqueue/default_rate_limiters.go: max(5 ms * 2^k capped at 1000 s,
  token bucket 10 qps burst 100).
- Kubernetes API Priority and Fairness docs: shuffle-sharding table (used as a cross-check).
"""

import math
from decimal import ROUND_HALF_UP, Decimal

MIB = 1024 * 1024
KIB = 1024


def go_round(x):
    """Go math.Round for non-negative x: half away from zero."""
    return math.floor(x + 0.5)


# ---------------------------------------------------------------------------
# 1. Watch renewal rate (reflector.go: timeout uniform in [300 s, 600 s])
# ---------------------------------------------------------------------------
def watch_renewal_rate(watches, tmin_s=300.0, tmax_s=600.0):
    """Steady-state watch re-establishments per second = N / E[T], E[T] = (tmin + tmax) / 2."""
    return watches / ((tmin_s + tmax_s) / 2)


# ---------------------------------------------------------------------------
# 2. Relist memory (KEP-3157 rule of thumb)
# ---------------------------------------------------------------------------
def relist_memory_gib(
    clients, n_objects, obj_bytes, page=500, amp=5.0, watchlist_mib=2.0
):
    """Transient kube-apiserver memory for `clients` concurrent relists of one collection.

    full LIST     : clients * amp * collection_size            (KEP-3157: O(5 * response))
    paginated     : clients * amp * min(n, page) * obj_size     (KEP-3157: O(watchers*page*obj*5))
    WatchList     : clients * 2 MiB                             (KEP-3157: O(watchers*constant))
    Returns (collection MiB, full GiB, paginated GiB, watchlist GiB).
    """
    coll = n_objects * obj_bytes
    page_bytes = min(n_objects, page) * obj_bytes
    full = clients * amp * coll / (1024 * MIB)
    paged = clients * amp * page_bytes / (1024 * MIB)
    wl = clients * watchlist_mib / 1024
    return coll / MIB, full, paged, wl


# ---------------------------------------------------------------------------
# 3. Reflector backoff windows (reflector.go + apimachinery wait.Backoff)
# ---------------------------------------------------------------------------
def reflector_backoff_windows(init_s=0.8, factor=2.0, cap_s=30.0, steps=7):
    """Each retry waits Jitter(d, 1.0), uniform in [d, 2d). d doubles until the next value
    would exceed the cap; from then on d = cap, so the window is [30 s, 60 s)."""
    out, d = [], init_s
    for _ in range(steps):
        out.append((d, 2 * d))
        nxt = d * factor
        d = min(nxt, cap_s)
    return out


def arrival_rate(clients, window_lo, window_hi):
    """Clients that failed together retry uniformly inside [lo, hi): rate = M / (hi - lo)."""
    return clients / (window_hi - window_lo)


# ---------------------------------------------------------------------------
# 4. APF default priority levels (bootstrap/default.go + apf_controller.go)
# ---------------------------------------------------------------------------
# name, shares, lendable %, queues, hand size, queue length limit (None = Reject, no queues)
DEFAULT_PLS = [
    ("leader-election", 10, 0, 16, 4, 50),
    ("node-high", 40, 25, 64, 6, 50),
    ("system", 30, 33, 64, 6, 50),
    ("workload-high", 40, 50, 128, 6, 50),
    ("workload-low", 100, 90, 128, 6, 50),
    ("global-default", 20, 50, 128, 6, 50),
    ("catch-all", 5, 0, None, None, None),
]


def apf_levels(max_inflight=400, max_mutating=200, levels=DEFAULT_PLS):
    """Nominal seats, lower bound after lending, per-request max seats, per-flow queue cap."""
    total = max_inflight + max_mutating
    share_sum = sum(lv[1] for lv in levels)  # exempt has 0 shares
    rows = []
    for name, shares, lend, q, h, qlen in levels:
        nominal = math.ceil(total * shares / share_sum)
        lendable = go_round(nominal * lend / 100)
        if q is None:
            max_seats, flow_cap = None, None
        else:
            max_seats = max(1, min(math.ceil(nominal * 0.15), nominal // h))
            flow_cap = h * qlen
        rows.append(
            (name, shares, nominal, nominal - lendable, q, h, max_seats, flow_cap)
        )
    return total, share_sum, rows


# ---------------------------------------------------------------------------
# 5. LIST seat estimation (list_work_estimator.go, config.go)
# ---------------------------------------------------------------------------
def list_seats(
    n_objects, obj_bytes, limit=0, from_cache=False, size_based=True, pl_max=37
):
    """Seats for one LIST. Count-based: ceil(objects/100), cap 10. Size-based (1.34+ beta,
    on by default): ceil(bytes/100000), cache path capped at 1,000,000 bytes, cap 100.
    Both are further capped by the priority level's max seats (37 for workload-low)."""
    cap = min(pl_max, 100 if size_based else 10)
    limited = limit if 0 < limit < n_objects else n_objects
    if size_based:
        mem = limited * obj_bytes
        if from_cache:
            mem = min(mem, 1_000_000)
        seats = math.ceil(mem / 100_000)
    else:
        objs = n_objects if from_cache else 2 * limited
        seats = math.ceil(objs / 100)
    return max(1, min(cap, seats))


def pl_list_throughput(pl_seats, seats_per_list, duration_s):
    """LISTs a priority level can complete per second when only these LISTs run.

    Concurrency is a whole number of requests: floor(seats / seats_per_list).
    """
    return (pl_seats // seats_per_list) / duration_s


def half_up(x, places="0.1"):
    """Round half away from zero for display (781.25 -> 781.3, not banker's 781.2)."""
    return str(Decimal(str(x)).quantize(Decimal(places), rounding=ROUND_HALF_UP))


# ---------------------------------------------------------------------------
# 6. Shuffle sharding: chance a mouse flow is fully squished by E elephants
# ---------------------------------------------------------------------------
def squish_probability(queues, hand, elephants):
    """P(all H queues of a mouse are covered by the union of E random hands), by
    inclusion-exclusion over the mouse's H queues. Reproduces the APF docs table."""
    total = math.comb(queues, hand)
    p = 0.0
    for k in range(hand + 1):
        miss = math.comb(queues - k, hand) / total
        p += (-1) ** k * math.comb(hand, k) * miss**elephants
    return p


# ---------------------------------------------------------------------------
# 7. Client side: QPS/Burst, workers, workqueue
# ---------------------------------------------------------------------------
def drain_time_s(keys, calls_per_key, qps, burst, workers, reconcile_s):
    """Time to work off `keys` queued keys: the slower of the token bucket and the workers.
    qps <= 0 means client-side limiting is off."""
    t_workers = keys * reconcile_s / workers
    if qps <= 0:
        return t_workers, None, t_workers
    t_bucket = max(0.0, keys * calls_per_key - burst) / qps
    return max(t_bucket, t_workers), t_bucket, t_workers


def item_backoff_s(k, base=0.005, cap=1000.0):
    """ItemExponentialFailureRateLimiter: min(cap, base * 2^k) for the k-th failure (k from 0)."""
    return min(cap, base * 2**k)


def bucket_backlog_s(failed_keys, qps=10.0, burst=100):
    """Overall BucketRateLimiter: the first `burst` requeues are free, the rest come at qps."""
    return max(0, failed_keys - burst) / qps


def retry_after_ramp(cap=32):
    """dropped_requests_tracker.go: Retry-After doubles from 1, each doubling at least
    `retryAfter` seconds after the previous one, capped at 32. Returns (steps, seconds after
    the first doubling)."""
    ra, t, steps = 2, 0, 1
    while ra < cap:
        t += ra
        ra = min(cap, ra * 2)
        steps += 1
    return steps, t


def minutes_between(a, b):
    h1, m1 = map(int, a.split(":"))
    h2, m2 = map(int, b.split(":"))
    return (h2 * 60 + m2) - (h1 * 60 + m1)


if __name__ == "__main__":
    print("=== 1. Watch renewal ===")
    print(
        f"  30,000 watches, timeout U[300,600] s -> {watch_renewal_rate(30000):.1f} renewals/s"
    )

    print("\n=== 2. Relist memory, 51,200 objects x 8 KiB ===")
    for m in (1, 16, 50, 100, 500):
        coll, full, paged, wl = relist_memory_gib(m, 51200, 8 * KIB)
        print(
            f"  M={m:5d}: collection={coll:.0f} MiB | full={full:7.2f} GiB | "
            f"paged(500)={paged:6.2f} GiB | watchlist={wl:5.2f} GiB"
        )
    coll, full, paged, wl = relist_memory_gib(16, 400, MIB)
    print(
        f"  KEP-3157 test 400 x 1 MiB Secrets, M=16: collection={coll:.0f} MiB, "
        f"full={full:.2f} GiB, paged(500)={paged:.2f} GiB, watchlist={wl:.3f} GiB"
    )

    print("\n=== 3. Reflector backoff windows, 5,000 clients failing together ===")
    for k, (lo, hi) in enumerate(reflector_backoff_windows()):
        print(
            f"  retry {k + 1}: window [{lo:g}, {hi:g}) s -> {half_up(arrival_rate(5000, lo, hi)):>8} req/s"
        )

    print("\n=== 4. APF default levels (400 + 200 = 600 seats) ===")
    total, ssum, rows = apf_levels()
    print(
        f"  total={total}, share sum={ssum}, sum of nominal={sum(r[2] for r in rows)}"
    )
    for name, sh, nom, low, q, h, ms, fc in rows:
        print(
            f"  {name:16s} shares={sh:3d} nominal={nom:3d} min={low:3d} Q={q} H={h} "
            f"maxSeats={ms} flowQueueCap={fc}"
        )

    print("\n=== 5. LIST seats (51,200 Pods x 8 KiB) in workload-low (max 37) ===")
    n, b = 51200, 8 * KIB
    print(f"  collection bytes = {n * b:,}")
    for label, kw in [
        ("etcd, no limit, count-based", dict(size_based=False)),
        ("etcd, no limit, size-based", dict(size_based=True)),
        ("etcd, limit=500, count-based", dict(limit=500, size_based=False)),
        ("etcd, limit=500, size-based", dict(limit=500, size_based=True)),
        ("cache, size-based", dict(from_cache=True, size_based=True)),
        ("cache, count-based", dict(from_cache=True, size_based=False)),
    ]:
        print(f"  {label:30s}: {list_seats(n, b, **kw)} seats")
    for seats in (10, 37):
        conc = 245 // seats
        mem = conc * 5 * 400 / 1024
        thr = pl_list_throughput(245, seats, 2.0)
        print(
            f"  {seats} seats/LIST, 2 s each: max concurrent={conc}, "
            f"memory if each is a 400 MiB full LIST={mem:.2f} GiB, "
            f"throughput={thr:.2f} LIST/s, 5,000 relists drain in {5000 / thr:.1f} s"
        )

    print("\n=== 6. Shuffle sharding squish probability ===")
    print(f"  C(128,6) = {math.comb(128, 6):,}")
    print(
        f"  docs cross-check H=8,Q=64,E=16: {squish_probability(64, 8, 16):.6f} (docs 0.359351)"
    )
    print(
        f"  docs cross-check H=6,Q=256,E=4: {squish_probability(256, 6, 4):.4e} (docs 2.9516e-07)"
    )
    for q, h in ((16, 4), (64, 6), (128, 6)):
        vals = [squish_probability(q, h, e) * 100 for e in (1, 4, 16, 64)]
        print(
            f"  Q={q:3d} H={h}: E=1,4,16,64 -> " + ", ".join(f"{v:.4g}%" for v in vals)
        )

    print("\n=== 7. Client side ===")
    print(
        f"  1,000 DaemonSet pods x 5 QPS = {1000 * 5:,} QPS potential (one flow if same SA)"
    )
    for label, qps, burst in [
        ("client-go 5/10", 5, 10),
        ("KCM 20/30", 20, 30),
        ("unlimited", -1, 0),
    ]:
        tot, tb, tw = drain_time_s(10000, 2, qps, burst, workers=5, reconcile_s=0.05)
        print(
            f"  10,000 keys, 2 calls/key, 5 workers x 50 ms, {label}: "
            f"bucket={tb if tb is None else round(tb, 1)} s, workers={tw:.1f} s, total={tot:.1f} s"
        )
    print(
        "  per-item backoff: "
        + ", ".join(f"k={k}:{item_backoff_s(k):g}s" for k in (0, 1, 10, 17, 18))
    )
    cum = sum(item_backoff_s(k) for k in range(18))
    print(f"  cumulative k=0..17 = {cum:.3f} s = {cum / 60:.1f} min")
    for n_fail in (100, 1000, 5000):
        print(
            f"  {n_fail} keys fail at once -> overall bucket spreads requeues over {bucket_backlog_s(n_fail):.1f} s"
        )
    print("  client-go 429 retries: up to 1 + 10 = 11 attempts per call")
    steps, secs = retry_after_ramp()
    print(
        f"  APF Retry-After 1 -> 32 s: {steps} doublings, last one >= {secs} s after the first"
    )

    print("  figure 06 values (%, 2 decimals):")
    for q, h in ((16, 4), (64, 6), (128, 6)):
        print(
            f"    Q={q} H={h}: "
            + ", ".join(
                f"{squish_probability(q, h, e) * 100:.2f}" for e in (1, 4, 16, 64)
            )
        )

    print("\n=== 8. Palark cilium-pods level (5 shares added to the default 245) ===")
    print(
        f"  cilium-pods nominal = ceil(600*5/250) = {math.ceil(600 * 5 / 250)}, "
        f"workload-low = ceil(600*100/250) = {math.ceil(600 * 100 / 250)}, per-flow queue cap = 4*50 = {4 * 50}"
    )

    print("\n=== 9. OpenAI 2024-12-11 timeline (PST, from the postmortem) ===")
    print(f"  rollout 14:51 -> 15:20 = {minutes_between('14:51', '15:20')} min")
    print(
        f"  alert 15:13 -> rollout done 15:20 = {minutes_between('15:13', '15:20')} min"
    )
    print(
        f"  impact 15:16 -> first cluster 16:36 = {minutes_between('15:16', '16:36')} min"
    )
    print(
        f"  impact 15:16 -> all clusters 19:38 = {minutes_between('15:16', '19:38')} min"
    )

    print("\n=== 10. Small derived numbers used in the text ===")
    print(f"  pages for 51,200 objects at limit 500 = {math.ceil(51200 / 500)}")
    print(
        f"  first-round arrival vs workload-low throughput = {6250 / pl_list_throughput(245, 10, 2.0):.1f}x"
    )
    print(f"  API load after removing the client limiter = {10000 * 2 / 100:.0f} req/s")
    print(f"  watches per API server when 5,000 spread over 3 = {5000 / 3:.0f}")
    print(
        f"  worker count beyond which workers stop helping = t*QPS/c = {0.05 * 20 / 2}"
    )
    print(
        f"  count-based LIST from etcd: 2*51200/100 = {2 * 51200 // 100} seats before the cap; "
        f"size-based: ceil(419430400/100000) = {math.ceil(419430400 / 100000)}"
    )
