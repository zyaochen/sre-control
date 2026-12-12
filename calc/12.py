#!/usr/bin/env python3
"""CTL-12 reconcile loops and automation blast radius: every number used in the article and figures.

Standard library only. Run: python3 calc/12.py
Parameters marked "illustrative" are example values chosen for the article, not measurements.
"""

import math


# ---------------------------------------------------------------------------
# Chapter 1: workqueue backoff and the self-triggering reconcile loop
# ---------------------------------------------------------------------------
def item_backoff(k, base_s=0.005, cap_s=1000.0):
    """Per-item delay after the k-th consecutive failure (k = 0, 1, ...).

    Source: client-go util/workqueue/default_rate_limiters.go, DefaultTypedControllerRateLimiter:
    NewTypedItemExponentialFailureRateLimiter(5*time.Millisecond, 1000*time.Second).
    delay = min(cap, base * 2^k)
    """
    return min(cap_s, base_s * 2**k)


def first_capped_index(base_s=0.005, cap_s=1000.0):
    """Smallest k whose uncapped delay reaches the cap."""
    k = 0
    while base_s * 2**k < cap_s:
        k += 1
    return k


def bucket_tail_delay(n_items, qps=10.0, burst=100):
    """Delay of the last of n items re-queued at once through the shared token bucket.

    Source: same file, rate.NewLimiter(rate.Limit(10), 100), combined with the per-item
    limiter by MaxOf. The first `burst` items pass at once, the rest at `qps`.
    """
    return max(0, n_items - burst) / qps


def self_trigger_rate(workers, rt_s, objects):
    """Writes per second when every successful reconcile writes a changing value back.

    Illustrative model: each reconcile ends with one write whose watch event re-queues the
    object; success calls Forget, so no backoff applies. With objects >= workers, all
    workers stay busy: rate = workers / rt. Each object comes round every objects * rt / workers.
    """
    busy = min(workers, objects)
    rate = busy / rt_s
    period = objects * rt_s / busy
    return rate, rate * 60, period


# ---------------------------------------------------------------------------
# Chapter 2: Lease leader election margins
# ---------------------------------------------------------------------------
def lease_margin(lease_s, renew_s, retry_s):
    """Worst-case gap between the old leader giving up and a candidate taking over.

    client-go leaderelection: after a successful renew at t=0 the next renew round starts
    after RetryPeriod and gives up after RenewDeadline, so the old leader stops at most at
    R + D. A candidate that observed the renew at t=0 may acquire at t = L.
    margin = L - (D + R). Crash failover cannot be faster than L.
    Skew-rate tolerance (candidate clock faster by factor s): L / s >= D + R.
    """
    stop = renew_s + retry_s
    margin = lease_s - stop
    skew = lease_s / stop
    return stop, margin, skew


def stale_write_overlap(pause_s, lease_s, renew_s, retry_s):
    """A write decided at the last moment of leadership (t = D + R) and delayed by pause_s.

    Lands at t = D + R + pause; overlap with the new term = landing - L if positive.
    """
    land = renew_s + retry_s + pause_s
    return land, max(0.0, land - lease_s)


# ---------------------------------------------------------------------------
# Chapter 3: node lifecycle eviction rate, timelines and PDB rounding
# ---------------------------------------------------------------------------
def zone_rate(
    zone_nodes,
    unhealthy,
    multizone=False,
    all_zones_down=False,
    normal=0.1,
    secondary=0.01,
    threshold=0.55,
    large=50,
):
    """Eviction rate (nodes/s) for one zone, per the Kubernetes Nodes page and
    kube-controller-manager flags (defaults 0.1, 0.01, 0.55 with minimum 3 not Ready, 50).
    """
    if unhealthy == 0:
        return 0.0, "healthy"
    if all_zones_down:
        return 0.0, "all zones down: no eviction"
    if multizone and unhealthy == zone_nodes:
        return normal, "full zone down in multi-zone cluster: normal rate"
    if unhealthy >= 3 and unhealthy / zone_nodes >= threshold:
        if zone_nodes <= large:
            return 0.0, "unhealthy small zone: stopped"
        return secondary, "unhealthy large zone: secondary rate"
    return normal, "normal rate"


def eviction_timeline(
    unhealthy, rate, grace_s=50.0, toleration_s=300.0, window_s=900.0, pods_per_node=30
):
    """Illustrative timeline: first node tainted at grace_s, then one node every 1/rate s;
    pods on each node are evicted toleration_s after its taint (default tolerationSeconds=300).

    Returns nodes and pods evicted by window_s, and the time of the last eviction.
    """
    if rate == 0.0:
        return 0, 0, math.inf
    first = grace_s + toleration_s
    if window_s < first:
        n = 0
    else:
        n = min(unhealthy, 1 + math.floor((window_s - first) * rate + 1e-9))
    last = first + (unhealthy - 1) / rate
    return n, n * pods_per_node, last


def survivor_density(total_nodes, unhealthy, moved_pods, pods_per_node=30):
    """Pods per healthy node after moved_pods land on the remaining healthy nodes."""
    healthy = total_nodes - unhealthy
    d = (healthy * pods_per_node + moved_pods) / healthy
    return healthy, d, d / pods_per_node


def pdb_round(replicas, kind, pct):
    """PodDisruptionBudget percentages round up (configure-pdb docs).
    Returns (pods that must stay available, disruptions allowed)."""
    v = math.ceil(replicas * pct - 1e-9)
    if kind == "minAvailable":
        return v, replicas - v
    return replicas - v, v


def deployment_max_unavailable(replicas, pct):
    """Deployment rollingUpdate.maxUnavailable percentages round down (Deployment docs)."""
    return math.floor(replicas * pct + 1e-9)


# ---------------------------------------------------------------------------
# Chapter 4: blast radius of a bad desired set under guardrails (illustrative)
# ---------------------------------------------------------------------------
def deleted_by(
    t,
    planned,
    mode,
    workers=16,
    delete_s=0.05,
    rate=1.0,
    burst=10,
    cell_size=200,
    ratio_cap=0.05,
    total=2000,
):
    """Objects deleted by time t (s) after a bad desired set arrives.

    planned: deletes the controller computed. Modes:
      none   - unthrottled: workers / delete_s deletes per second
      bucket - token bucket: burst at once, then `rate` per second
      cell   - wave 0 touches one cell only (worst case: the whole cell), plus the bucket
      ratio  - refuse the round when planned / total > ratio_cap (fail-static): 0
    """
    if mode == "ratio":
        return 0 if planned / total > ratio_cap else planned
    if mode == "none":
        return min(planned, math.floor(t * workers / delete_s + 1e-9))
    cap = planned if mode == "bucket" else min(planned, cell_size)
    return 0 if t <= 0 else min(cap, burst + math.floor(t * rate + 1e-9))


def hms(sec):
    sec = int(round(sec))
    h, r = divmod(sec, 3600)
    m, s = divmod(r, 60)
    return f"{h} h {m} min {s} s" if h else f"{m} min {s} s"


def minutes_between(t0, t1):
    h0, m0 = map(int, t0.split(":"))
    h1, m1 = map(int, t1.split(":"))
    return (h1 * 60 + m1) - (h0 * 60 + m0)


def main():
    print("== 1. workqueue backoff")
    print("first 8 delays (ms):", [round(item_backoff(k) * 1000, 1) for k in range(8)])
    kc = first_capped_index()
    print(
        f"k=17 delay = {item_backoff(17):.2f} s; first capped k = {kc} -> {item_backoff(kc):.0f} s"
    )
    cum = sum(item_backoff(k) for k in range(kc))
    print(
        f"time spent in backoff before the first capped retry (k=0..{kc - 1}) = {cum:.3f} s = {cum / 60:.1f} min"
    )
    print(
        f"1,000 items re-queued at once: last waits {bucket_tail_delay(1000):.0f} s in the shared bucket"
    )

    print("\n== 1b. self-triggering loop (illustrative: rt 25 ms, 500 objects)")
    for w in (1, 8):
        r, rpm, period = self_trigger_rate(w, 0.025, 500)
        print(
            f"workers={w}: {r:.0f} writes/s, {rpm:,.0f} writes/min, each object every {period:.4g} s"
        )

    print("\n== 2. Lease margins")
    for L, D, R in ((15, 10, 2), (30, 20, 4), (60, 30, 2)):
        stop, margin, skew = lease_margin(L, D, R)
        print(
            f"L/D/R={L}/{D}/{R}: old leader stops by {stop} s, candidate may acquire at {L} s, "
            f"margin {margin} s, crash failover >= {L} s, skew tolerance {skew:.3f} "
            f"(source comment approximation L/D = {L / D:.2f})"
        )
    for L, D, R in ((15, 10, 2), (30, 20, 4), (60, 30, 2)):
        rows = []
        for p in (2, 5, 10, 20):
            land, ov = stale_write_overlap(p, L, D, R)
            rows.append(f"pause {p} s -> lands {land:.0f} s, overlap {ov:.0f} s")
        print(f"L/D/R={L}/{D}/{R}: " + "; ".join(rows))

    print("\n== 3. node eviction (zone of 200 nodes, 30 pods/node, 900 s partition)")
    cases = [
        ("200 nodes, 100 down", 200, 100, False, False),
        ("200 nodes, 109 down", 200, 109, False, False),
        ("200 nodes, 110 down", 200, 110, False, False),
        ("40 nodes, 20 down", 40, 20, False, False),
        ("40 nodes, 22 down", 40, 22, False, False),
        ("3 zones x 200, one zone 200 down", 200, 200, True, False),
        ("3 zones x 200, all 600 down", 200, 200, True, True),
    ]
    for name, zn, un, mz, alld in cases:
        rate, why = zone_rate(zn, un, mz, alld)
        n, pods, last = eviction_timeline(un, rate)
        last_s = "never" if math.isinf(last) else f"{last:,.0f} s ({hms(last)})"
        print(
            f"{name:34s} frac={un / zn:.3f} rate={rate:.2f}/s [{why}] "
            f"by 900 s: {n} nodes / {pods} pods; last eviction {last_s}"
        )
    for label, un, rate in (("109", 109, 0.1), ("110", 110, 0.01)):
        pts = []
        for t in (0, 300, 350, 450, 600, 750, 900):
            n, pods, _ = eviction_timeline(un, rate, window_s=t)
            pts.append(pods)
        print(f"evicted pods at t=0,300,350,450,600,750,900 s ({label} down): {pts}")
    h, d, x = survivor_density(200, 109, 1680)
    print(
        f"109 down, 1,680 pods moved by 900 s onto {h} nodes: {d:.2f} pods/node ({x:.2f}x)"
    )
    h, d, x = survivor_density(200, 109, 109 * 30)
    print(
        f"109 down, all {109 * 30:,} pods moved onto {h} nodes: {d:.2f} pods/node ({x:.2f}x)"
    )
    for moved in (1680, 109 * 30):
        _, _, x = survivor_density(200, 109, moved)
        print(
            f"illustrative 5.4: base CPU 50% x {x:.2f} = {0.5 * x:.0%} on surviving nodes"
        )
    h, d, x = survivor_density(600, 200, 200 * 30)
    print(
        f"one zone of 3 down, {200 * 30:,} pods onto {h} nodes: {d:.2f} pods/node ({x:.2f}x); "
        f"pre-failure utilization must stay <= {1 / x:.1%}"
    )
    for r, kind, p in (
        (7, "minAvailable", 0.5),
        (7, "maxUnavailable", 0.5),
        (7, "maxUnavailable", 0.25),
    ):
        avail, allowed = pdb_round(r, kind, p)
        print(
            f"PDB {kind}={p:.0%} on {r} replicas: keep {avail}, disruptions allowed {allowed}"
        )
    print(
        f"Deployment maxUnavailable=25% on 7 replicas: {deployment_max_unavailable(7, 0.25)}"
    )
    print(
        f"Karpenter default budget nodes: 10% on a 200-node pool: {math.ceil(200 * 0.10)} nodes (roundup per Karpenter docs)"
    )

    print(
        "\n== 4. bad desired set: 2,000 live objects, input truncated to 1 -> 1,999 planned deletes"
    )
    planned, total = 1999, 2000
    print(
        f"unthrottled rate = {16 / 0.05:.0f} deletes/s, all gone in {planned / (16 / 0.05):.2f} s"
    )
    for mode in ("none", "bucket", "cell", "ratio"):
        d240 = deleted_by(240, planned, mode)
        print(f"{mode:6s}: deleted by 240 s = {d240:5d} ({d240 / total:.2%})")
    print(
        f"bucket: all {planned:,} gone after {(planned - 10) / 1.0:,.0f} s ({hms(planned - 10)})"
    )
    print(
        f"ratio cap 5% of {total:,} = {int(total * 0.05)} deletes per round; planned share {planned / total:.2%}"
    )
    ts = [0, 10, 60, 120, 240, 600, 1200, 2000]
    for mode in ("none", "bucket", "cell", "ratio"):
        print(
            f"curve {mode:6s}:",
            [deleted_by(t, planned, mode) for t in ts],
            "at t =",
            ts,
        )
    t_cell = next(t for t in range(3000) if deleted_by(t, planned, "cell") >= 200)
    print(f"cell: reaches its 200-object cap at t = {t_cell} s")

    print("\n== 5. Cloudflare 2026-02-20 BYOIP (times from the postmortem, UTC)")
    start = "17:56"
    for t, what in (
        ("18:13", "Cloudflare engaged"),
        ("18:21", "Addressing API team paged"),
        ("18:46", "sub-process terminated"),
        ("19:19", "self-remediation guidance"),
        ("23:03", "last ~300 prefixes restored"),
    ):
        m = minutes_between(start, t)
        print(f"{t} {what:28s} +{m} min ({m // 60} h {m % 60} min)")
    run = minutes_between("17:56", "18:46")
    print(
        f"withdrawals 17:56-18:46 = {run} min; 1,100 prefixes -> {1100 / run:.0f} per min on average"
    )
    print(f"25% of 4,306 BYOIP prefixes = {0.25 * 4306:.0f}")
    cap = 0.05 * 4306
    print(
        f"inference: a 5% breaker = {cap:.0f} prefixes, reached after {cap / (1100 / run):.1f} min at the average pace"
    )
    print(
        f"deploy 17:46 -> impact 17:56 = {minutes_between('17:46', '17:56')} min; "
        f"stated start 17:48 -> 23:03 = {minutes_between('17:48', '23:03')} min"
    )
    print(
        f"  impact 17:56 -> 23:03 = {minutes_between('17:56', '23:03')} min "
        f"(the post's '6 hours and 7 minutes' does not match its own timeline)"
    )


if __name__ == "__main__":
    main()
