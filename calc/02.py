#!/usr/bin/env python3
"""CTL-02 queueing for controllers: every number used in the article and its figures.

Standard library only. Run: python3 calc/02.py
Parameters marked "illustrative" are example values chosen for the article, not measurements.
Formulas: Little's law L = lambda * W (Little 2011); M/M/1 sojourn time is exponential with rate
mu(1 - rho) and M/M/c delay probability (Erlang C) from Adan & Resing, Queueing Systems lecture
notes, sections 4.4 and 5.1-5.2; Pollaczek-Khinchin mean value formula (same notes, 7.6) and
Kingman's G/G/1 approximation; fan-out probability from Dean & Barroso, The Tail at Scale (2013).
"""

import math


# ---------------------------------------------------------------------------
# 1. Little's law
# ---------------------------------------------------------------------------
def little(lam, w):
    """L = lambda * W. lam in req/s, w in seconds; returns mean number in system."""
    return lam * w


def little_examples():
    """Same arrival rate, latency 50 ms -> 200 ms: in-flight requests scale by the same factor.

    Illustrative: 1,000 req/s per instance group; concurrency limit = target RPS * target latency.
    """
    base = little(1000, 0.050)
    slow = little(1000, 0.200)
    limit = little(1000, 0.080)
    return base, slow, limit


def threads_vs_cpu(lam=200.0, cpu_s=0.005, waits_ms=(45, 95, 145, 195), pool=32):
    """Thread-per-request server: busy threads = lam * W (Little), CPU cores = lam * cpu_s.

    Illustrative: 200 req/s per instance, 5 ms CPU per request, the rest of the latency is waiting
    on a backend. When busy threads would exceed the pool, throughput is capped at pool / W and
    CPU use drops with it. Returns rows of (W ms, offered busy threads, served req/s, CPU cores).
    """
    rows = []
    for wait in waits_ms:
        w = (wait + cpu_s * 1000) / 1000.0
        offered = lam * w
        served = min(lam, pool / w)
        rows.append((round(w * 1000), offered, served, served * cpu_s))
    return rows


# ---------------------------------------------------------------------------
# 2. M/M/1: utilization knee and plant gain
# ---------------------------------------------------------------------------
def mm1_sojourn(rho, s):
    """Mean sojourn time R = S / (1 - rho)."""
    return s / (1 - rho)


def mm1_quantile(rho, s, q):
    """Sojourn time is exponential with rate mu(1-rho): t_q = -ln(1-q) * S / (1-rho)."""
    return -math.log(1 - q) * s / (1 - rho)


def mm1_gain(rho, s):
    """dR/drho = S / (1 - rho)^2, the latency change per unit of utilization."""
    return s / (1 - rho) ** 2


def proportional_scaling(rho_now, r_target_over_s):
    """HPA-style proportional rule applied to a latency metric vs the replica factor M/M/1 needs.

    Proportional rule: factor = current / target metric (Kubernetes HPA algorithm).
    Needed: rho_target = 1 - 1/(R_target/S); factor = rho_now / rho_target.
    """
    r_now = 1 / (1 - rho_now)
    prop = r_now / r_target_over_s
    rho_t = 1 - 1 / r_target_over_s
    need = rho_now / rho_t
    return r_now, prop, need, prop / need


# ---------------------------------------------------------------------------
# 3. M/M/c (Erlang C) and pooling
# ---------------------------------------------------------------------------
def erlang_c(c, rho):
    """Delay probability Pi_W for M/M/c at per-server utilization rho (Adan & Resing eq. 5.1).

    Computed with the stable Erlang B recursion, then C = B / (1 - rho (1 - B)).
    """
    a = c * rho
    b = 1.0
    for k in range(1, c + 1):
        b = a * b / (k + a * b)
    return b / (1 - rho * (1 - b))


def mmc_wait(c, rho, s=1.0):
    """Mean waiting time E(W) = Pi_W / (1 - rho) * S / c (Adan & Resing eq. 5.3)."""
    return erlang_c(c, rho) / (1 - rho) * s / c


def mmc_wait_tail(c, rho, s, t):
    """P(W > t) = Pi_W * exp(-c mu (1 - rho) t)."""
    return erlang_c(c, rho) * math.exp(-c * (1 - rho) * t / s)


def max_rho_for_wait(c, target_over_s, s=1.0):
    """Largest utilization with mean wait <= target (bisection)."""
    lo, hi = 0.0, 0.999999
    for _ in range(200):
        mid = (lo + hi) / 2
        if mmc_wait(c, mid, s) <= target_over_s * s:
            lo = mid
        else:
            hi = mid
    return lo


def kingman_rho(ca2_plus_cs2, target_over_s=1.0):
    """Kingman: E(Wq) ~ rho/(1-rho) * (ca^2+cs^2)/2 * S. Max rho with E(Wq) <= target * S."""
    k = ca2_plus_cs2 / 2
    return target_over_s / (target_over_s + k)


def pooling(rho=0.8, s_ms=100.0, n=50, k=4):
    """Heroku-style comparison at the same per-worker utilization (illustrative).

    Random routing to single-threaded dynos = n independent M/M/1 queues;
    random routing to dynos with k workers each = M/M/k per dyno;
    one global queue in front of all n*k... here n single workers = M/M/n.
    Returns mean wait and p99 wait (ms) for each.
    """
    out = {}
    for name, c in (("M/M/1", 1), (f"M/M/{k}", k), (f"M/M/{n}", n)):
        w = mmc_wait(c, rho, s_ms)
        lo, hi = 0.0, 1e7
        for _ in range(200):
            mid = (lo + hi) / 2
            if mmc_wait_tail(c, rho, s_ms, mid) > 0.01:
                lo = mid
            else:
                hi = mid
        out[name] = (w, hi, erlang_c(c, rho))
    return out


# ---------------------------------------------------------------------------
# 4. Fan-out tail amplification
# ---------------------------------------------------------------------------
def fanout_slow(p, n):
    """P(at least one of n leaves is slow) = 1 - (1 - p)^n (Dean & Barroso)."""
    return 1 - (1 - p) ** n


def leaf_quantile_needed(n, q=0.99):
    """Leaf quantile so that the max of n independent leaves meets the root quantile q."""
    return q ** (1.0 / n)


def root_p99(rho, s_ms, n):
    """p99 of max of n independent M/M/1 sojourn times."""
    return mm1_quantile(rho, s_ms, leaf_quantile_needed(n))


def max_rho_root(n, s_ms, slo_ms):
    """Largest leaf utilization with root p99 <= SLO for fan-out n."""
    k = -math.log(1 - leaf_quantile_needed(n))
    return 1 - k * s_ms / slo_ms


def vegas_queue(limit, min_rtt, sample_rtt):
    """Netflix concurrency-limits Vegas estimate of the bottleneck queue: L * (1 - minRTT/sampleRtt)."""
    return limit * (1 - min_rtt / sample_rtt)


def proportional_loop(n0=20, rho0=0.9, s_ms=10.0, target_ms=20.0, tol=0.1, steps=8):
    """Illustrative: HPA-style rule desired = ceil(n * R / R_target) on mean latency of M/M/1
    instances; load fixed, so rho = rho0 * n0 / n. Skips the step when |ratio - 1| <= tol.
    Returns [(n, rho, R ms)]; no scale-rate policies or stabilization windows are modelled."""
    out, n = [], n0
    for _ in range(steps):
        rho = rho0 * n0 / n
        r = s_ms / (1 - rho)
        out.append((n, rho, r))
        ratio = r / target_ms
        if abs(ratio - 1) <= tol:
            break
        n = math.ceil(
            round(n * ratio, 9)
        )  # round first: 10/(1-0.9) is 100.00000000000001
    return out


def proportional_downstream(
    n0=20, rho0=0.5, s_ms=10.0, down_ms=200.0, target_ms=100.0, n_max=200, steps=6
):
    """Illustrative: latency = local M/M/1 sojourn + downstream wait that replicas cannot change.
    Before the incident the downstream adds 80 ms (local 20 + 80 = 100 ms = target); it jumps to
    200 ms. Returns [(n, R ms)] until n_max is reached."""
    out, n = [], n0
    for _ in range(steps):
        rho = rho0 * n0 / n
        r = s_ms / (1 - rho) + down_ms
        out.append((n, r))
        if n >= n_max:
            break
        n = min(n_max, math.ceil(n * r / target_ms))
    return out


# ---------------------------------------------------------------------------
# 5. Lagging signals
# ---------------------------------------------------------------------------
def detection_delay(scrape, window, evaluation, for_s):
    """Rough worst-case delay: one scrape interval + half the rate window + one rule evaluation
    interval + the alert 'for' duration (seconds). The half-window term is the lag of a moving
    average following a linear ramp."""
    return scrape + window / 2 + evaluation + for_s


def backlog(mu, overload, delay):
    """Queue built while the controller has not acted: (lambda - mu) * D; added wait = backlog/mu."""
    lam = mu * (1 + overload)
    q = (lam - mu) * delay
    return q, q / mu


def binom_cdf(k, n, p):
    """P(X <= k) for X ~ Binomial(n, p), via log-space terms."""
    total = 0.0
    for i in range(k + 1):
        lc = math.lgamma(n + 1) - math.lgamma(i + 1) - math.lgamma(n - i + 1)
        total += math.exp(lc + i * math.log(p) + (n - i) * math.log(1 - p))
    return total


def quantile_ci_ranks(n, q=0.99, conf=0.95):
    """Distribution-free CI for the q-quantile: order statistics (lo, hi), 1-based ranks.

    The interval [X_(lo), X_(hi)] covers the true quantile with prob >= conf.
    """
    alpha = (1 - conf) / 2
    lo = 0
    while binom_cdf(lo, n, q) < alpha:
        lo += 1
    hi = lo
    while binom_cdf(hi - 1, n, q) < 1 - alpha:
        if hi == n:
            return (
                lo,
                None,
            )  # no upper order statistic reaches conf: P(all n below q) too large
        hi += 1
    return lo, hi


def quantile_ci_ms(n, mean_ms, q=0.99):
    """Map the rank CI to latency for an exponential sojourn distribution with the given mean."""
    lo, hi = quantile_ci_ranks(n, q)
    f = lambda x: -math.log(1 - x) * mean_ms
    lo_q = lo / (n + 1)
    if hi is None:
        return lo, None, lo_q, None, f(lo_q), None, f(q)
    hi_q = hi / (n + 1)
    return lo, hi, lo_q, hi_q, f(lo_q), f(hi_q), f(q)


def cfs_throttle(
    quota_cpus=2.0, period_ms=100.0, threads=8, cpu_each_ms=50.0, window_s=1.0
):
    """CFS bandwidth: a burst of `threads` runnable threads each needing cpu_each_ms.

    Quota per period = quota_cpus * period. The burst burns the quota in quota/threads ms of wall
    time, then waits for the next period. Returns (finish ms, unthrottled finish ms, added ms,
    average utilization of the limit over the window).
    """
    quota = quota_cpus * period_ms
    need = threads * cpu_each_ms
    t, left = 0.0, need
    while left > 1e-9:
        burn = min(quota, left)
        if left > quota:
            t += period_ms
        else:
            t += burn / threads
        left -= burn
    util = need / (window_s * 1000 * quota_cpus)
    return t, cpu_each_ms, t - cpu_each_ms, util


def sig3(x):
    """Three significant figures without trailing zeros (the figure engine's number style)."""
    return f"{float(f'{x:.3g}'):,.10g}"


def main():
    print("== 1. Little's law")
    b, s, lim = little_examples()
    print(
        f"1000 req/s x 50 ms = {b:.0f}; x 200 ms = {s:.0f}; limit 1000 x 80 ms = {lim:.0f}"
    )
    print("threads vs CPU (W ms, offered threads, served req/s, CPU cores), pool 32:")
    rows = threads_vs_cpu()
    for w, off, served, cpu in rows:
        print(f"  W={w} ms threads={off:.0f} served={served:.0f} cpu={cpu:.2f}")
    print(
        f"  CPU drop at W={rows[-1][0]} ms: {(1 - rows[-1][3] / rows[0][3]) * 100:.0f}%"
    )

    print(
        f"  Vegas queue estimate L=80, minRTT 50 ms, sample 80 ms: {vegas_queue(80, 50, 80):.0f}"
    )

    print("\n== 2. M/M/1, S = 10 ms")
    for rho in (0.5, 0.7, 0.8, 0.9, 0.95, 0.99):
        r = mm1_sojourn(rho, 10)
        p99 = mm1_quantile(rho, 10, 0.99)
        g = mm1_gain(rho, 10) / 100  # ms per 1 percentage point
        print(
            f"  rho={rho:.2f} R={r:.1f} ms p99={p99:.1f} ms gain={sig3(g)} ms per 1% rho"
        )
    print(f"  gain ratio 0.95 vs 0.5: {mm1_gain(0.95, 10) / mm1_gain(0.5, 10):.0f}x")
    print(f"  p99/mean in M/M/1: {-math.log(0.01):.3f}")
    print(
        "proportional scaling on latency (rho_now, R/S, prop factor, needed, overshoot):"
    )
    for rho in (0.6, 0.8, 0.9, 0.95):
        r, prop, need, over = proportional_scaling(rho, 2.0)
        print(
            f"  rho={rho:.2f} R/S={r:.1f} prop x{prop:.2f} need x{need:.2f} overshoot {over:.2f}x"
        )

    print("\n== 3. M/M/c, rho = 0.9 (Adan & Resing table 5.1 check)")
    for c in (1, 2, 5, 10, 20):
        print(f"  c={c:2d} Pi_W={erlang_c(c, 0.9):.3f} E(W)={mmc_wait(c, 0.9):.3f}")
    print("fixed surplus (table 5.2 check): c, rho, E(W)")
    for c, rho in ((1, 0.90), (2, 0.95), (5, 0.98), (10, 0.99)):
        print(f"  c={c:2d} rho={rho:.2f} E(W)={mmc_wait(c, rho):.2f}")
    print("max rho with mean wait <= 0.5 S:")
    for c in (1, 2, 4, 8, 16, 32, 64):
        print(f"  c={c:2d} rho_max={max_rho_for_wait(c, 0.5) * 100:.1f}%")
    print("Kingman max rho for E(Wq) <= S, by ca^2+cs^2:")
    for v, label in ((1, "M/D/1"), (2, "M/M/1"), (4, "bursty"), (10, "very bursty")):
        print(f"  ca2+cs2={v:>2} ({label}) rho_max={kingman_rho(v) * 100:.1f}%")
    print("pooling at rho 0.8, S 100 ms (mean wait ms, p99 wait ms, Pi_W):")
    for name, (w, p99, pw) in pooling().items():
        print(f"  {name}: mean={w:.1f} p99={p99:.1f} Pi_W={pw:.3f}")

    print("\n== 4. Fan-out")
    print(f"  p=1/100, n=100: {fanout_slow(0.01, 100) * 100:.1f}%")
    print(f"  p=1/10000, n=2000: {fanout_slow(1e-4, 2000) * 100:.1f}%")
    for n in (1, 10, 100, 1000):
        print(f"  n={n:4d} leaf quantile needed {leaf_quantile_needed(n) * 100:.4f}%")
    print("root p99 (ms) by leaf rho, S = 10 ms:")
    for rho in (0.3, 0.4, 0.5, 0.6, 0.7, 0.8):
        vals = [round(root_p99(rho, 10, n)) for n in (1, 10, 100)]
        print(f"  rho={rho:.1f} n=1,10,100 -> {vals}")
    for n in (1, 10, 100):
        print(
            f"  max rho for root p99 <= 200 ms, n={n}: {max_rho_root(n, 10, 200) * 100:.1f}%"
        )

    print("\n== 5. Lagging signals")
    d1 = detection_delay(15, 60, 15, 60)
    d2 = detection_delay(60, 300, 60, 300)
    print(f"  delay 15s scrape, rate[1m], 15s eval, for 1m: {d1:.0f} s")
    print(f"  delay 1m scrape, rate[5m], 1m eval, for 5m: {d2:.0f} s")
    for d in (1, 10, 60, 120):
        q, w = backlog(1000, 0.2, d)
        print(
            f"  overload 20%, mu 1000, D={d:>3}s: backlog={q:,.0f} added wait={sig3(w)} s"
        )
    for n in (100, 1000, 10000):
        lo, hi, lq, hq, lms, hms, true = quantile_ci_ms(n, 100.0)
        if hi is None:
            print(
                f"  n={n:5d}: lower rank {lo} ({lms:.0f} ms); no 95% upper bound, "
                f"P(all {n} below p99) = {0.99**n:.1%} (true p99 {true:.1f} ms)"
            )
            continue
        print(
            f"  n={n:5d}: ranks {lo}-{hi} quantile {lq * 100:.2f}%-{hq * 100:.2f}% "
            f"-> {lms:.0f}-{hms:.0f} ms (true p99 {true:.1f} ms)"
        )
    t, base, added, util = cfs_throttle()
    print(
        f"  CFS: finish {t:.0f} ms vs {base:.0f} ms, +{added:.0f} ms, util {util * 100:.0f}%"
    )

    print("\n== 6. Illustrative proportional scaling on latency")
    for n, rho, r in proportional_loop():
        print(f"  n={n:3d} rho={rho:.3f} R={r:.1f} ms")
    print(f"  replicas needed for rho 0.5: {20 * 0.9 / 0.5:.0f}")
    for n, r in proportional_downstream():
        print(f"  downstream case n={n:3d} R={r:.1f} ms")


if __name__ == "__main__":
    main()
