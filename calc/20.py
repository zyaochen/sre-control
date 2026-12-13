#!/usr/bin/env python3
"""CTL-20 global traffic shift as a controller: every number used in the text and figures.

Standard library only. Run: python3 calc/20.py
Parameters marked "illustrative" are assumptions of this chapter, not measured data.
Published numbers are quoted from: Route 53 / ALB health check docs, Envoy priority-level docs,
Netflix "Project Nimble" (2018), Maelstrom (OSDI 2018), Taiji (SOSP 2019), Scaling Memcache at
Facebook (NSDI 2013), AWS us-east-1 summary 2025-10-20, Azure Front Door PIR YKYN-BWZ (2025-10-29),
Cloudflare's analysis of the Facebook outage (2021-10-04).
"""

import math


def pct(x, nd=1):
    return round(100.0 * x, nd)


# ---------------------------------------------------------------------------
# 1. Detection time of health checks
# ---------------------------------------------------------------------------
def detection(interval_s, threshold):
    """Consecutive-check detection time = interval x threshold (ignores check timeout).

    Route 53: interval 30 s (standard) or 10 s (fast), failure threshold default 3; the same
    threshold is used for unhealthy->healthy and healthy->unhealthy.
    ALB target groups: interval default 30 s, UnhealthyThresholdCount 2, HealthyThresholdCount 5.
    """
    return interval_s * threshold


# ---------------------------------------------------------------------------
# 2. Netflix region failover before Nimble (Netflix TechBlog 2018)
# ---------------------------------------------------------------------------
def netflix_breakdown():
    """5 min decide + 3-5 min provision + 25 min start-up + 10 min proxy + 5 min DNS ~ 50 min."""
    lo = 5 + 3 + 25 + 10 + 5
    hi = 5 + 5 + 25 + 10 + 5
    return lo, hi


# ---------------------------------------------------------------------------
# 3. DNS execution tail (illustrative model)
# ---------------------------------------------------------------------------
JVM_TTL = 30.0  # OpenJDK InetAddressCachePolicy.DEFAULT_POSITIVE, no security manager


def dns_switch_time(t_r, t_j, jvm=JVM_TTL):
    """Time at which one client first resolves the new record.

    t_r: residual TTL of the record in the client's recursive resolver (uniform on [0, TTL]).
    t_j: residual time of the client's own JVM-style cache (uniform on [0, jvm]); that cache
    ignores the record TTL and refreshes every `jvm` seconds. The client sees the new record at
    its first refresh after the resolver entry expired.
    """
    if t_r <= t_j:
        return t_j
    k = math.ceil((t_r - t_j) / jvm)
    return t_j + k * jvm


def dns_cdf(ttl, t, steps=200):
    """Fraction of DNS-following clients switched by time t (grid integration)."""
    hit = 0
    for i in range(steps):
        t_r = (i + 0.5) / steps * ttl
        for j in range(steps // 4):
            t_j = (j + 0.5) / (steps // 4) * JVM_TTL
            if dns_switch_time(t_r, t_j) <= t:
                hit += 1
    return hit / (steps * (steps // 4))


CONN_SHARE = 0.20  # illustrative: share of traffic on long-lived pooled connections
CONN_MEAN = 600.0  # illustrative: mean remaining lifetime of such a connection, s


def moved_fraction(ttl, t):
    """Share of traffic moved at time t: DNS-following share plus long-lived connections."""
    conn = 1 - math.exp(-t / CONN_MEAN)
    return (1 - CONN_SHARE) * dns_cdf(ttl, t) + CONN_SHARE * conn


def time_to(ttl, target, t_max=7200):
    """First time (s, to 0.1 s) the moved fraction reaches target; bisection on a monotone curve."""
    if moved_fraction(ttl, t_max) < target:
        return None
    lo, hi = 0.0, float(t_max)
    while hi - lo > 0.05:
        mid = (lo + hi) / 2
        if moved_fraction(ttl, mid) >= target:
            hi = mid
        else:
            lo = mid
    return round(hi, 1)


# ---------------------------------------------------------------------------
# 4. Envoy priority levels: proportional failover with overprovisioning factor 1.4
# ---------------------------------------------------------------------------
def envoy_priority_load(healthy_p0_pct, factor=1.4):
    """health(P0) = min(100, factor * healthy%), integer; P1 (100% healthy) gets the rest."""
    h0 = min(100, int(factor * healthy_p0_pct))
    return h0, 100 - h0


# ---------------------------------------------------------------------------
# 5. Cold cache in the receiving region (illustrative model)
# ---------------------------------------------------------------------------
N_KEYS = 10**7  # illustrative key space of the shifted users' data
ZIPF = 0.9  # illustrative popularity skew
CACHEABLE = 0.9  # illustrative: share of requests that can be served from cache at all


def _zipf_buckets(n=N_KEYS, a=ZIPF):
    """Ranks grouped into buckets (exact for rank < 2000, 1%-wide above) with per-key probability."""
    out, r = [], 1
    while r <= n:
        w = 1 if r < 2000 else max(1, int(r * 0.01))
        hi = min(n, r + w - 1)
        out.append(((r + hi) / 2.0, hi - r + 1))
        r = hi + 1
    z = sum(c * m ** (-a) for m, c in out)
    return [(c, m ** (-a) / z) for m, c in out]


BUCKETS = _zipf_buckets()


def cacheable_hit(n_req):
    """Hit ratio of the cacheable part after n_req requests into an initially empty cache.

    Independent reference model with Zipf popularity; a key is cached once requested and is not
    evicted during the warm-up (cache sized for the shifted working set). Key i is present after
    n requests with probability 1 - exp(-p_i * n), so the hit ratio is sum p_i (1 - exp(-p_i n)).
    """
    return sum(c * p * (1 - math.exp(-p * n_req)) for c, p in BUCKETS)


def hit(n_req):
    return CACHEABLE * cacheable_hit(n_req)


B_OWN_ORIGIN = 5000.0  # illustrative: region B's own 50,000 req/s at 90% hit
DB_CAP = (
    12000.0  # illustrative: region B database capacity, req/s (sensitivity: 15,000)
)
SHIFT = 50000.0  # illustrative: region A traffic to move into B, req/s


def run_schedule(
    rate_fn, horizon=7200, controller=False, epoch=60, step_cap=None, db_cap=DB_CAP
):
    """Integrate origin (database) load second by second for a shift schedule.

    rate_fn(t) gives the shifted request rate for open-loop schedules. With controller=True the
    rate is set every `epoch` seconds from the measured hit ratio so that the database load at
    the moment of the step stays <= 90% of db_cap (a feedback pacing rule in the spirit of Maelstrom /
    Taiji), with an optional per-epoch increase cap.
    Returns (peak load, seconds above capacity, seconds to reach full shift, schedule list).
    """
    target = 0.9 * db_cap
    n = 0.0
    rate = 0.0
    peak, over, done = 0.0, 0, None
    steps = []
    for t in range(horizon):
        if controller:
            if t % epoch == 0 and rate < SHIFT:
                h = hit(n)
                allowed = (target - B_OWN_ORIGIN) / (1 - h)
                new = min(SHIFT, allowed)
                if step_cap is not None:
                    new = min(new, rate + step_cap)
                rate = max(rate, new)
                steps.append((t, round(rate)))
        else:
            rate = rate_fn(t)
        mid = n + rate * 0.5
        load = B_OWN_ORIGIN + rate * (1 - hit(mid))
        n += rate
        peak = max(peak, load)
        if load > db_cap:
            over += 1
        if done is None and rate >= SHIFT:
            done = t
    return peak, over, done, steps


def one_shot(t):
    return SHIFT


def two_steps(t):
    """Fixed open-loop plan: 50% now, 50% after 5 minutes."""
    return min(SHIFT, SHIFT * 0.5 * (1 + t // 300))


def five_steps(t):
    """Fixed open-loop plan: 5 steps of 20%, one every 5 minutes (Maelstrom's example step size)."""
    return min(SHIFT, SHIFT * 0.2 * (1 + t // 300))


# ---------------------------------------------------------------------------
# 6. Taiji pacing and dampening (SOSP 2019)
# ---------------------------------------------------------------------------
def taiji_damping(frac=0.8, deadband=0.01):
    """Each epoch moves 80% of the remaining gap; stop once the gap is below the 1% minimum shift."""
    gap, k, out = 1.0, 0, []
    while gap >= deadband:
        gap *= 1 - frac
        k += 1
        out.append(round(gap, 4))
    return k, out


def taiji_onloading(u_from, u_to, guard=0.04, epoch_min=5):
    """Onloading guard: utilization may rise at most 0.04 per 5-minute epoch."""
    k = math.ceil(round((u_to - u_from) / guard, 9))
    return k, k * epoch_min


# ---------------------------------------------------------------------------
# 7. Reconnect storm (illustrative)
# ---------------------------------------------------------------------------
CONNS = 2_000_000  # illustrative long-lived connections that must reconnect
ACCEPT = 40_000.0  # illustrative new-connection (TLS handshake) capacity of the target, conn/s


def reconnect_rate(window_s):
    """Mean arrival rate when reconnects are spread uniformly over a jitter window."""
    return CONNS / window_s


# ---------------------------------------------------------------------------
# 8. Flapping under a gray health signal (illustrative)
# ---------------------------------------------------------------------------
def runs_needed(p, k):
    """Expected checks until k consecutive events of probability p: (1 - p^k) / ((1 - p) p^k)."""
    return (1 - p**k) / ((1 - p) * p**k)


def flips_per_hour(q_fail, k_down, k_up, interval_s, hold_s=0.0):
    """Expected state changes per hour when each check fails independently with probability q.

    One cycle = k_down consecutive failures (healthy -> drained), optional hold time, then k_up
    consecutive successes (drained -> healthy). Two state changes per cycle.
    """
    checks = (
        runs_needed(q_fail, k_down)
        + hold_s / interval_s
        + runs_needed(1 - q_fail, k_up)
    )
    return 2 * 3600.0 / interval_s / checks


# ---------------------------------------------------------------------------
# 9. Incident arithmetic from the public reports
# ---------------------------------------------------------------------------
def minutes(h1, m1, h2, m2, next_day=False):
    return (h2 * 60 + m2 + (1440 if next_day else 0)) - (h1 * 60 + m1)


def hm(mins):
    return f"{mins // 60} h {mins % 60:02d} min"


def main():
    print("== 1. detection")
    print(
        "Route53 standard 30s x3 =",
        detection(30, 3),
        "s; fast 10s x3 =",
        detection(10, 3),
        "s",
    )
    print(
        "ALB down 30s x2 =", detection(30, 2), "s; up 30s x5 =", detection(30, 5), "s"
    )

    print("== 2. Netflix pre-Nimble failover")
    print("sum = %d-%d min" % netflix_breakdown())

    print(
        "== 3. DNS tail (illustrative: 20% long-lived conns, mean 600 s; JVM cache 30 s)"
    )
    for ttl in (60, 300):
        r = [time_to(ttl, x) for x in (0.5, 0.9, 0.99)]
        print(f"TTL {ttl}s: 50% at {r[0]} s, 90% at {r[1]} s, 99% at {r[2]} s")
    fig = []
    for t in (0, 60, 120, 300, 600, 1200, 1800):
        fig.append((t, pct(moved_fraction(60, t)), pct(moved_fraction(300, t))))
    print("fig-02 points (t s, TTL60 %, TTL300 %):", fig)
    print("DNS-only share switched by 90 s (TTL 60):", pct(dns_cdf(60, 90)), "%")
    print("DNS-only share switched by 330 s (TTL 300):", pct(dns_cdf(300, 330)), "%")

    print("== 4. Envoy priority load")
    for hp in (100, 72, 71, 50, 25):
        print(f"P0 healthy {hp}% -> P0/P1 traffic", envoy_priority_load(hp))
    print("P0 starts spilling below", round(100 / 1.4, 1), "% healthy")

    print("== 5. cold cache (illustrative N=1e7, zipf 0.9, cacheable 0.9)")
    for nreq in (1e5, 1e6, 1e7, 1e8, 1e9):
        print(
            f"after {nreq:.0e} requests: cacheable hit {pct(cacheable_hit(nreq))}%, overall hit {pct(hit(nreq))}%"
        )
    print("20,000 s =", round(20000 / 3600, 1), "h")
    for sec in (2, 20, 200, 2000):
        print(f"at 50,000 req/s, t={sec}s: hit {pct(hit(SHIFT * sec))}%")
    for cap in (DB_CAP, 15000.0):
        need = (1 - (cap - B_OWN_ORIGIN) / SHIFT) / CACHEABLE
        warm = B_OWN_ORIGIN + SHIFT * (1 - CACHEABLE)
        print(
            f"-- database capacity {cap:.0f} req/s: before shift {pct(B_OWN_ORIGIN / cap)}%, "
            f"after full shift warm {warm:.0f} req/s = {pct(warm / cap)}%; "
            f"one-shot back under capacity when cacheable hit >= {pct(need)}%"
        )
        for name, kw in (
            ("one-shot 100%", dict(rate_fn=one_shot)),
            ("2 x 50% every 5 min", dict(rate_fn=two_steps)),
            ("5 x 20% every 5 min", dict(rate_fn=five_steps)),
            ("feedback pacing, 60 s epoch", dict(rate_fn=None, controller=True)),
        ):
            peak, over, done, steps = run_schedule(db_cap=cap, **kw)
            print(
                f"{name}: peak db {round(peak)} req/s = {round(peak / cap, 2)}x capacity, "
                f"{over} s above capacity, full shift at {done} s"
            )
            if steps:
                print(
                    "   first steps (t s, rate):",
                    steps[:4],
                    "... total epochs",
                    len(steps),
                )
                print(
                    "   first step =",
                    steps[0][1],
                    "req/s =",
                    pct(steps[0][1] / SHIFT),
                    "% of shift",
                )

    print("== 6. Taiji")
    k, gaps = taiji_damping()
    print(
        "damping 80%: remaining gap per epoch", gaps, "->", k, "epochs =", k * 5, "min"
    )
    print("onloading 0.50->0.70:", taiji_onloading(0.50, 0.70), "(epochs, min)")
    print("Maelstrom restore/drain web traffic 50/10 =", 50 / 10)
    print("Memcache leases 17K/1.3K =", round(17 / 1.3, 1))

    print("== 7. reconnect storm (illustrative 2,000,000 conns, 40,000 conn/s)")
    for w in (1, 10, 30, 60, 120):
        r = reconnect_rate(w)
        print(
            f"window {w:>3} s: {round(r):>9,} conn/s = {round(r / ACCEPT, 2)}x capacity"
        )
    print("minimum window =", CONNS / ACCEPT, "s")

    print("== 8. flapping, each check fails with q=0.5 (gray signal)")
    cases = [
        ("1 down / 1 up, 10 s", 1, 1, 10, 0),
        ("3 / 3, 10 s (Route 53 fast)", 3, 3, 10, 0),
        ("2 / 5, 30 s (ALB defaults)", 2, 5, 30, 0),
        ("3 / 3, 10 s + 300 s hold", 3, 3, 10, 300),
        ("2 / 5, 30 s + 600 s hold", 2, 5, 30, 600),
    ]
    for name, kd, ku, iv, hold in cases:
        print(f"{name}: {round(flips_per_hour(0.5, kd, ku, iv, hold), 1)} changes/hour")
    f33 = flips_per_hour(0.5, 3, 3, 10)
    print("3/3 mean interval between changes =", round(3600 / f33), "s")
    print(
        "runs_needed(0.5,3)=",
        runs_needed(0.5, 3),
        "runs_needed(0.5,2)=",
        runs_needed(0.5, 2),
        "runs_needed(0.5,5)=",
        runs_needed(0.5, 5),
    )

    print("== 9. incidents")
    print("AWS NLB impact 05:30->14:09 =", hm(minutes(5, 30, 14, 9)))
    print("AWS NLB detect 06:52 -> disable 09:36 =", hm(minutes(6, 52, 9, 36)))
    print("AWS NLB impact start 05:30 -> disable 09:36 =", hm(minutes(5, 30, 9, 36)))
    print(
        "AWS whole event 23:48 -> 14:20 =", hm(minutes(23, 48, 14, 20, next_day=True))
    )
    print("AFD 15:41 -> 00:05 =", hm(minutes(15, 41, 0, 5, next_day=True)))
    print("AFD 15:41 -> 18:30 manual =", hm(minutes(15, 41, 18, 30)))
    print("AFD manual 18:30 -> automatic 20:20 =", hm(minutes(18, 30, 20, 20)))
    print(
        "AFD automatic 20:20 -> mitigated 00:05 =",
        hm(minutes(20, 20, 0, 5, next_day=True)),
    )
    print(
        "AFD LKG deploy 17:40 -> manual rebalance 18:30 =", hm(minutes(17, 40, 18, 30))
    )
    print("Facebook DNS on 1.1.1.1 15:50 -> 21:20 UTC =", hm(minutes(15, 50, 21, 20)))


if __name__ == "__main__":
    main()
