#!/usr/bin/env python3
"""CTL-03 metastable failures: every number used in the article and its figures.

Standard library only. Run: python3 calc/03.py
Parameters marked "illustrative" are example values chosen for the article, not measurements.
"""

import heapq
import math
import random


# ---------------------------------------------------------------------------
# 1. Bronson et al. (HotOS 2021) retry example, recomputed
# ---------------------------------------------------------------------------
def bronson_retry_example(capacity=300.0, load=280.0, attempts=2):
    """Database capacity 300 req/s, one retry per request (2 attempts), app load 280 req/s.

    Source: Bronson et al. HotOS 2021, section 2.1. In the failed state every query times out,
    so the database sees load * attempts. The stable/vulnerable boundary (hidden capacity) is
    capacity / attempts; recovery needs load below it, or retries below capacity - load.
    """
    failed_load = load * attempts
    hidden = capacity / attempts
    shed = 1 - hidden / load
    retry_cap = capacity - load
    return failed_load, hidden, shed, retry_cap


def cache_example(db_capacity=300.0, hit=0.90):
    """Look-aside cache: advertised capacity = db / (1 - hit); hidden capacity = db.

    Source: Bronson et al. HotOS 2021 section 2.2 (90% hit -> 3,000 vs 300 req/s) and
    Huang et al. OSDI 2022 section 6.5 (99% hit -> 100x amplification).
    """
    amp = 1 / (1 - hit)
    return db_capacity * amp, db_capacity, amp


# ---------------------------------------------------------------------------
# 2. Fixed-point retry model (illustrative): M/M/1 sojourn time with client timeout
# ---------------------------------------------------------------------------
MU = 1000.0  # service capacity, req/s (illustrative)
TAU = 0.050  # client timeout, s (illustrative)


def p_timeout(x, mu=MU, tau=TAU):
    """P(attempt exceeds timeout) when the server sees x attempts/s.

    M/M/1 FCFS sojourn time is exponential with rate (mu - x), so P(T > tau) = exp(-(mu-x) tau).
    For x >= mu the queue grows without bound and every attempt times out (p = 1).
    """
    if x >= mu:
        return 1.0
    return math.exp(-(mu - x) * tau)


def attempts_per_request(p, retries=3, budget=None):
    """Expected attempts per logical request: 1 + p + ... + p^retries.

    With a retry budget b (retries <= b * requests, as in the Google SRE per-client 10% budget),
    the multiplier is capped at 1 + b.
    """
    s = sum(p**k for k in range(retries + 1))
    if budget is not None:
        s = min(s, 1 + budget)
    return s


def healthy_branch(lam, retries=3, budget=None, mu=MU, tau=TAU):
    """Smallest fixed point x = lam * S(p(x)) below mu, or None if it does not exist.

    Iterating from x = lam converges monotonically to the smallest fixed point when one exists.
    """
    x = lam
    for _ in range(20000):
        if x >= mu:
            return None
        nx = lam * attempts_per_request(p_timeout(x, mu, tau), retries, budget)
        if abs(nx - x) < 1e-9:
            return nx
        x = nx
    return None


def collapse_load(retries=3, budget=None, mu=MU, tau=TAU, step=0.1):
    """Largest offered load (req/s) at which the healthy branch still exists."""
    lam = 1.0
    last = None
    while lam < mu * 1.5:
        if healthy_branch(lam, retries, budget, mu, tau) is None:
            return last
        last = lam
        lam += step
    return last


def recover_load(retries=3, budget=None, mu=MU):
    """Below this load the failed branch (all attempts time out) cannot sustain itself.

    Failed branch: x = lam * w_L with w_L = retries + 1 (or 1 + budget); needs x >= mu.
    This is C_stable = C_norm / w_L from Huang et al. OSDI 2022, Theorem 2 (w_C = 1).
    """
    w = retries + 1 if budget is None else 1 + budget
    return mu / w


def goodput_healthy(lam, retries=3):
    """Logical requests/s that finish within the timeout on the healthy branch.

    A logical request fails only if all retries + 1 attempts time out: lam * (1 - p^(r+1)).
    """
    x = healthy_branch(lam, retries)
    if x is None:
        return 0.0
    return lam * (1 - p_timeout(x) ** (retries + 1))


def hysteresis_curve(loads, retries=3):
    """Up path (start healthy, raise load) and down path (start failed, lower load)."""
    lam_c = collapse_load(retries)
    lam_r = recover_load(retries)
    up, down = [], []
    for lam in loads:
        up.append(round(goodput_healthy(lam, retries)) if lam <= lam_c else 0)
        down.append(round(goodput_healthy(lam, retries)) if lam < lam_r else 0)
    return up, down


# ---------------------------------------------------------------------------
# 3. Shed depth
# ---------------------------------------------------------------------------
def shed_depth(load_now, c_now, w_l=1.0, w_c=1.0, margin=0.0):
    """Fraction of load to drop so that load < C_now / (w_L * w_C) * (1 - margin).

    Generalises Huang et al. OSDI 2022 Theorem 2 (C_stable = C_norm / (w_L * w_C)) by using the
    capacity that is actually available now (C_now) instead of the nominal one.
    """
    target = c_now / (w_l * w_c) * (1 - margin)
    return max(0.0, 1 - target / load_now), target


def scale_needed(load_now, w_l, c_now):
    """Capacity multiple needed to escape the failed branch by adding capacity alone."""
    return load_now * w_l / c_now


# ---------------------------------------------------------------------------
# 4. Retry amplification and budgets
# ---------------------------------------------------------------------------
def layered_amplification(attempts_per_layer, layers):
    """Worst-case attempts at the bottom layer: attempts_per_layer ** layers."""
    return attempts_per_layer**layers


def grpc_throttle_breakeven(token_ratio=0.1):
    """Failure rate above which the gRPC A6 token bucket drains and retries stop.

    Each failure costs 1 token, each success adds token_ratio:
    drift = (1 - f) * token_ratio - f = 0  ->  f = token_ratio / (1 + token_ratio).
    """
    return token_ratio / (1 + token_ratio)


# ---------------------------------------------------------------------------
# 5. Backlog drain and ramp-up
# ---------------------------------------------------------------------------
def drain_time(backlog, mu, lam):
    """Time to drain a FIFO backlog when arrivals lam < service rate mu."""
    return backlog / (mu - lam)


def cache_ramp(db_capacity=300.0, hits=(0.0, 0.5, 0.8, 0.9), util=0.8):
    """Load allowed at each warm-up stage so misses stay below util * db_capacity."""
    return [(h, util * db_capacity / (1 - h)) for h in hits]


def hit_needed(load, db_capacity=300.0, util=0.8):
    """Hit rate needed before the full load can return."""
    return 1 - util * db_capacity / load


# ---------------------------------------------------------------------------
# 6. Discrete-event simulation of a bounded queue with timeouts and retries
# ---------------------------------------------------------------------------
def simulate(
    qbound,
    seed=7,
    mu=10.0,
    base=5.0,
    surge=15.0,
    timeout=5.0,
    retries=5,
    t_surge=300.0,
    t_end_surge=900.0,
    t_end=2700.0,
):
    """One FIFO server (exponential service, mean 1/mu s), bounded queue, open-loop clients.

    Parameters follow the running example described by Isaacs et al. HotOS 2025 (capacity 10 RPS,
    base load 5 RPS, surge 15 RPS for 10 min, timeout 5 s, 5 retries, queue bound 150 vs 35).
    This is our own simplified re-implementation, not the authors' simulator: a timed-out attempt
    stays in the queue and is still served (the server cannot see the client gave up); the client
    retries immediately after a timeout or a queue-full rejection.
    Returns per-minute goodput (logical requests/s answered within the timeout).
    """
    rng = random.Random(seed)
    ev = []  # (time, seq, kind, payload)
    seq = 0

    def push(t, kind, payload=None):
        nonlocal seq
        seq += 1
        heapq.heappush(ev, (t, seq, kind, payload))

    queue = []  # attempt ids waiting (FIFO)
    busy = None
    attempts = {}  # aid -> (rid, sent_time)
    req = {}  # rid -> {"left": retries remaining, "done": bool, "cur": aid}
    next_aid = 0
    good = [0] * int(t_end // 60 + 1)

    def rate(t):
        return surge if t_surge <= t < t_end_surge else base

    def send(rid, t):
        nonlocal next_aid, busy
        while True:
            aid = next_aid
            next_aid += 1
            attempts[aid] = (rid, t)
            req[rid]["cur"] = aid
            if busy is None:
                busy = aid
                push(t + rng.expovariate(mu), "done", aid)
            elif len(queue) < qbound:
                queue.append(aid)
            else:  # rejected: retry at once if any retries are left
                if req[rid]["left"] > 0:
                    req[rid]["left"] -= 1
                    continue
                req[rid]["done"] = True
                return
            push(t + timeout, "timeout", aid)
            return

    push(rng.expovariate(rate(0.0)), "arrive")
    rid = 0
    while ev:
        t, _, kind, aid = heapq.heappop(ev)
        if t > t_end:
            break
        if kind == "arrive":
            req[rid] = {"left": retries, "done": False, "cur": None}
            send(rid, t)
            rid += 1
            push(t + rng.expovariate(rate(t)), "arrive")
        elif kind == "done":
            r, sent = attempts[aid]
            st = req[r]
            if not st["done"] and st["cur"] == aid and t - sent <= timeout:
                st["done"] = True
                good[int(t // 60)] += 1
            busy = None
            if queue:
                busy = queue.pop(0)
                push(t + rng.expovariate(mu), "done", busy)
        elif kind == "timeout":
            r, sent = attempts[aid]
            st = req[r]
            if st["done"] or st["cur"] != aid:
                continue
            if st["left"] > 0:
                st["left"] -= 1
                send(r, t)
            else:
                st["done"] = True
    return [g / 60.0 for g in good[: int(t_end // 60)]]


def minutes_between(t0, t1):
    """Minutes between two clock times "H:MM" on the same day (24-hour)."""
    h0, m0 = map(int, t0.split(":"))
    h1, m1 = map(int, t1.split(":"))
    return (h1 * 60 + m1) - (h0 * 60 + m0)


def fmt_hm(minutes):
    return f"{minutes // 60} h {minutes % 60:02d} min"


def main():
    print("== 1. Bronson retry example")
    fl, hidden, shed, rc = bronson_retry_example()
    print(f"failed-state DB load      = {fl:.0f} req/s")
    print(f"hidden capacity           = {hidden:.0f} req/s")
    print(f"shed needed from 280 req/s  = {shed * 100:.1f}%")
    print(f"retry cap to recover      = {rc:.0f} req/s")
    adv, hid, amp = cache_example()
    print(
        f"cache 90%: advertised {adv:.0f}, hidden {hid:.0f}, miss amplification {amp:.0f}x"
    )
    adv99, _, amp99 = cache_example(hit=0.99)
    print(f"cache 99%: advertised {adv99:.0f}, miss amplification {amp99:.0f}x")

    print("\n== 2. Fixed-point retry model (mu=1000 req/s, timeout 50 ms)")
    for lam in (500, 800, 900):
        x = healthy_branch(lam)
        p = p_timeout(x)
        print(
            f"lam={lam}: attempts/s={x:.1f}, p_timeout={p * 100:.2f}%, "
            f"goodput={goodput_healthy(lam):.1f}"
        )
    policies = [
        ("no retry", 0, None),
        ("1 retry", 1, None),
        ("3 retries", 3, None),
        ("3 retries + 10% budget", 3, 0.10),
    ]
    for name, r, b in policies:
        lc = collapse_load(r, b)
        lr = recover_load(r, b)
        width = (lc - lr) if lc and lc > lr else 0.0
        print(
            f"{name:24s} collapse={lc:.1f} recover={lr:.1f} "
            f"recover/collapse={lr / lc * 100:.0f}% loop width={width:.1f} "
            f"(rounded {round(lc)} / {round(lr)})"
        )
    loads = [100, 200, 300, 400, 500, 600, 700, 800, 900, 1000]
    up, down = hysteresis_curve(loads)
    print("loads ", loads)
    print("up    ", up)
    print("down  ", down)

    print("\n== 3. Shed depth")
    s, tgt = shed_depth(900, MU, w_l=4)
    print(f"model, lam=900, 3 retries: target<{tgt:.0f}, shed>={s * 100:.1f}%")
    s, tgt = shed_depth(900, MU, w_l=4, margin=0.2)
    print(f"  with 20% margin: target {tgt:.0f}, shed {s * 100:.1f}%")
    s, tgt = shed_depth(900, MU * 0.5, w_l=4)
    print(f"  half the instances down: target<{tgt:.0f}, shed>={s * 100:.1f}%")
    s, tgt = shed_depth(900, MU, w_l=1.1)
    print(f"  with 10% retry budget: target<{tgt:.1f}, shed>={s * 100:.1f}%")
    s, tgt = shed_depth(11000, 10000 * 0.10)
    print(f"SRE book: 11,000 req/s, 10% healthy: target {tgt:.0f}, shed {s * 100:.1f}%")
    s9, _ = shed_depth(11000, 9000)
    print(f"SRE book: dropping to 9,000 is a shed of {(1 - 9000 / 11000) * 100:.1f}%")
    s, tgt = shed_depth(2800, 300)
    print(
        f"cold look-aside cache, 2800 req/s, DB 300: target {tgt:.0f}, shed {s * 100:.1f}%"
    )
    print(f"scale needed at lam=900, w_L=4: {scale_needed(900, 4, MU):.1f}x")
    print(f"scale needed at lam=900, w_L=1.1: {scale_needed(900, 1.1, MU):.2f}x")

    print("\n== 4. Retry amplification")
    print(f"SRE book 4 attempts x 3 layers = {layered_amplification(4, 3)}")
    print(f"AWS 3 tries x 5 layers        = {layered_amplification(3, 5)}")
    print(
        f"gRPC A6 tokenRatio 0.1 breakeven failure rate = "
        f"{grpc_throttle_breakeven() * 100:.1f}%"
    )

    print("\n== 5. Drain and ramp")
    print(f"DES backlog 150 at mu=10, lam=5: {drain_time(150, 10, 5):.0f} s")
    print(
        f"model backlog 20000 at mu=1000, lam=200: {drain_time(20000, 1000, 200):.0f} s"
    )
    for h, lim in cache_ramp():
        print(f"hit {h:.0%}: allowed load {lim:.0f} req/s")
    print(
        f"hit rate needed for 2800 req/s at 80% DB util: {hit_needed(2800) * 100:.1f}%"
    )
    print(
        f"illustrative cache case: 2800 / 3000 advertised = {2800 / 3000 * 100:.0f}% utilisation"
    )
    print(f"Huang Theorem 3 at 90% utilisation: w_L*w_C must stay below {1 / 0.9:.2f}")

    print("\n== 5b. Incident timelines (times from the official summaries)")
    for name, a, b in [
        ("DynamoDB 2015 disruption -> restored", "2:19", "7:10"),
        ("DynamoDB 2015 disruption -> pause", "2:19", "5:06"),
        ("DynamoDB 2015 pause -> restored", "5:06", "7:10"),
        ("DynamoDB 2015 restored -> Auto Scaling backlog done", "7:10", "10:52"),
        ("us-east-1 2021 trigger -> DNS moved", "7:30", "9:28"),
        ("us-east-1 2021 trigger -> devices recovered", "7:30", "14:22"),
    ]:
        print(f"{name}: {fmt_hm(minutes_between(a, b))}")

    print("\n== 6. DES: bounded queue + timeout + retries")
    for qb in (150, 35):
        g = simulate(qb)
        phases = {
            "base 0-5 min": sum(g[0:5]) / 5,
            "surge 5-15 min": sum(g[5:15]) / 10,
            "after 15-45 min": sum(g[15:45]) / 30,
            "last 35-45 min": sum(g[35:45]) / 10,
        }
        print(
            f"queue bound {qb}: " + ", ".join(f"{k} {v:.2f}" for k, v in phases.items())
        )
        blocks = [round(sum(g[i : i + 5]) / 5, 1) for i in range(0, 45, 5)]
        print("  5-min block goodput (ends at 5..45 min):", blocks)
    for qb in (35, 50, 80, 150):
        ok = sum(
            1 for sd in range(1, 11) if sum(simulate(qb, seed=sd)[35:45]) / 10 > 4.0
        )
        print(
            f"queue bound {qb}: recovered in {ok}/10 seeds (last-10-min goodput > 4 req/s)"
        )
    print(f"queue bound rule: mu * timeout = {10.0 * 5.0:.0f} requests")
    print(
        f"max mean wait with bound 150 = {150 / 10:.0f} s, bound 35 = {35 / 10:.1f} s"
    )


if __name__ == "__main__":
    main()
