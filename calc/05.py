#!/usr/bin/env python3
"""CTL-05 adaptive concurrency limits: every number used in the article and its figures.

Standard library only. Run: python3 calc/05.py
Parameters marked "illustrative" are example values chosen for the article, not measurements.
"""

import math


# ---------------------------------------------------------------------------
# 1. Static RPS limit vs static concurrency limit vs Little's Law (Chapter 1)
# ---------------------------------------------------------------------------
def static_rps_vs_concurrency(
    cores=32, s_normal_ms=20.0, s_heavy_ms=40.0, rps_limit=1200.0, conc_limit=40
):
    """Compare static RPS token bucket and concurrency limit when service time doubles.

    Illustrative model: a server has `cores` worker threads. Under normal queries each request
    takes `s_normal_ms` ms of worker time, so nominal capacity is cores / (s_normal_ms / 1000).
    When query cost doubles to `s_heavy_ms`, capacity halves.
    """
    cap_normal = cores / (s_normal_ms / 1000.0)
    cap_heavy = cores / (s_heavy_ms / 1000.0)
    util_normal = rps_limit / cap_normal
    overload_ratio_rps = rps_limit / cap_heavy
    queue_growth_rps = max(0.0, rps_limit - cap_heavy)

    # With concurrency limit `conc_limit` (32 active + 8 queued):
    # throughput = min(offered, cores / S), latency = conc_limit / throughput when saturated.
    admitted_heavy = cap_heavy
    lat_conc_normal_ms = s_normal_ms  # unsaturated at 1,200 req/s (needs 24 < 32 cores)
    lat_conc_heavy_ms = (conc_limit / cap_heavy) * 1000.0
    return {
        "cap_normal": cap_normal,
        "cap_heavy": cap_heavy,
        "util_normal": util_normal,
        "overload_ratio_rps": overload_ratio_rps,
        "queue_growth_rps": queue_growth_rps,
        "admitted_heavy": admitted_heavy,
        "lat_conc_normal_ms": lat_conc_normal_ms,
        "lat_conc_heavy_ms": lat_conc_heavy_ms,
    }


def p50_vs_mean_littles_law(rps=35.0, fast_ms=20.0, slow_ms=1000.0, slow_frac=0.05):
    """Show why Little's Law requires mean latency, not p50 (Envoy issue #18152).

    Bimodal illustrative distribution inspired by Envoy #18152 (35 RPS, p50 = 20 ms):
    (1 - slow_frac) of requests take fast_ms, slow_frac take slow_ms.
    """
    p50_conc = rps * (fast_ms / 1000.0)
    mean_ms = (1.0 - slow_frac) * fast_ms + slow_frac * slow_ms
    mean_conc = rps * (mean_ms / 1000.0)
    slow_conc = (rps * slow_frac) * (slow_ms / 1000.0)
    return p50_conc, mean_ms, mean_conc, slow_conc


# ---------------------------------------------------------------------------
# 2. AIMD fairness (Chiu & Jain 1989) and recovery time (Netflix / GitLab Gitaly)
# ---------------------------------------------------------------------------
def jain_fairness(xs):
    """Jain's fairness index: (sum x_i)^2 / (n * sum x_i^2). Source: Chiu & Jain 1989."""
    n = len(xs)
    s = sum(xs)
    sq = sum(x * x for x in xs)
    return (s * s) / (n * sq)


def aimd_two_callers(x1=10.0, x2=70.0, cap=80.0, ai=2.0, md=0.75, steps=28):
    """Simulate two AIMD concurrency controllers sharing a bottleneck of capacity `cap`.

    Source: Chiu & Jain (1989), Computer Networks and ISDN Systems 17(1).
    When x1 + x2 <= cap, both add `ai`; when x1 + x2 > cap, both multiply by `md`.
    """
    traj = [(0, x1, x2, jain_fairness([x1, x2]))]
    for k in range(1, steps + 1):
        if x1 + x2 <= cap:
            x1, x2 = x1 + ai, x2 + ai
        else:
            x1, x2 = x1 * md, x2 * md
        traj.append((k, x1, x2, jain_fairness([x1, x2])))
    return traj


def gitaly_aimd_recovery(min_limit=20, max_limit=60, interval_s=30):
    """GitLab Gitaly AIMD limiter: +1 per 30 s on normal, *0.5 on cgroup pressure.

    Source: GitLab Gitaly concurrency limiting docs & production incident #20875.
    """
    # Halving sequence from max_limit down to min_limit
    halvings = [max_limit]
    cur = max_limit
    while cur > min_limit:
        cur = max(min_limit, cur // 2)
        halvings.append(cur)
    steps_up = max_limit - min_limit
    seconds_up = steps_up * interval_s
    return halvings, steps_up, seconds_up


# ---------------------------------------------------------------------------
# 3. Vegas, Gradient, Envoy Gradient, and Gradient2 control laws (Chapter 2)
# ---------------------------------------------------------------------------
def log10_root_int(limit):
    """Exact port of Netflix Log10RootIntFunction: max(1, int(log10(limit)))."""
    if limit <= 0:
        return 1
    return max(1, int(math.log10(limit)))


def vegas_thresholds_netflix(limit):
    """Netflix VegasLimit default thresholds: threshold=LOG10, alpha=3*LOG10, beta=6*LOG10."""
    k = log10_root_int(limit)
    return k, 3 * k, 6 * k


def gradient_equilibrium(g, fixed_queue=None):
    """Closed-form fixed point of newLimit = g * L + headroom for 0.5 <= g < 1.0.

    - Fixed queueSize q (Netflix Gradient2 default q=4): L* = q / (1 - g)
    - Square-root headroom max(4, sqrt(L)) (Netflix Gradient): L* = (1 / (1 - g))^2 while
      sqrt(L*) >= 4, otherwise the floor of 4 binds and L* = 4 / (1 - g)
    - Envoy Gradient (headroom = sqrt(g * L)): L = g*L + sqrt(g*L) -> L* = g / (1 - g)^2
    """
    if fixed_queue is not None:
        return fixed_queue / (1.0 - g)
    sqrt_root = (1.0 / (1.0 - g)) ** 2
    return sqrt_root if math.sqrt(sqrt_root) >= 4 else 4 / (1.0 - g)


def envoy_gradient_equilibrium(g):
    """Fixed point of Envoy's L_new = g * L + sqrt(g * L) for 0.5 <= g < 1.0."""
    return g / ((1.0 - g) ** 2)


def plant_rtt_ms(inflight, bdp, rtt_noload_ms=20.0):
    """Deterministic fluid bottleneck model (Cardwell et al. BBR Figure 1).

    Below BDP (`bdp` concurrent requests), RTT = rtt_noload_ms.
    Above BDP, throughput saturates at mu = bdp / rtt_noload_ms, so RTT = inflight / mu
    = rtt_noload_ms * (inflight / bdp).
    """
    if inflight <= bdp:
        return rtt_noload_ms
    return rtt_noload_ms * (inflight / bdp)


def simulate_algorithms():
    """Compare AIMD, Netflix Vegas, Netflix Gradient, and Gradient2 over 36 windows.

    Illustrative scenario (always busy, offered concurrency = 150, unloaded RTT = 20 ms):
    - Windows 1..12:  true BDP = 50 (capacity = 2,500 req/s)
    - Windows 13..24: downstream degrades, true BDP = 20 (capacity = 1,000 req/s)
    - Windows 25..36: downstream recovers, true BDP = 50

    Controllers start at limit = 20 (Gradient2 starts warmed up at limit = 50, longRtt = 20 ms
    after 12 steps, or starts at 20 with tolerance=1.35 and smoothing=0.35 for illustration;
    here we use exact Netflix formulas:
    - AIMD: +4 per window until RTT > 30 ms (queue > 50% of BDP), then *0.75.
    - Vegas (Netflix VegasLimit): rtt_noload=20 ms, threshold=LOG10(L), alpha=3*LOG10(L),
      beta=6*LOG10(L), step=LOG10(L).
    - Gradient (Netflix GradientLimit): rttNoLoad=20 ms, rttTolerance=1.25, smoothing=0.2
      on decrease only, queueSize=max(4, int(sqrt(L))).
    - Gradient2 (Netflix Gradient2Limit): rttTolerance=1.25, queueSize=4, smoothing=0.2,
      longWindow=600 (pre-warmed at 20.0 ms baseline).
    """
    offered = 150
    rtt0 = 20.0

    aimd_lim = 20
    vegas_lim = 20.0
    vegas_min_rtt = rtt0
    grad_lim = 20.0
    g2_lim = 20.0
    g2_long = rtt0
    factor_600 = 2.0 / (600.0 + 1.0)

    hist = {"aimd": [20], "vegas": [20], "grad": [20], "g2": [20]}

    for w in range(1, 37):
        bdp = 20.0 if 13 <= w <= 24 else 50.0

        # 1) AIMD (+4 / *0.75 when RTT > 30 ms)
        inf_a = min(offered, aimd_lim)
        rtt_a = plant_rtt_ms(inf_a, bdp, rtt0)
        if rtt_a > 30.0:
            aimd_lim = max(10, int(aimd_lim * 0.75))
        elif inf_a * 2 >= aimd_lim:
            aimd_lim = min(200, aimd_lim + 4)
        hist["aimd"].append(aimd_lim)

        # 2) Netflix VegasLimit
        inf_v = min(offered, int(vegas_lim))
        rtt_v = plant_rtt_ms(inf_v, bdp, rtt0)
        if rtt_v < vegas_min_rtt:
            vegas_min_rtt = rtt_v
        else:
            q_est = math.ceil(vegas_lim * (1.0 - vegas_min_rtt / rtt_v))
            th, al, be = vegas_thresholds_netflix(int(vegas_lim))
            if q_est <= th:
                vegas_lim = vegas_lim + be
            elif q_est < al:
                vegas_lim = vegas_lim + th
            elif q_est > be:
                vegas_lim = vegas_lim - th
            vegas_lim = max(10.0, min(200.0, vegas_lim))
        hist["vegas"].append(int(vegas_lim))

        # 3) Netflix GradientLimit (smoothing only when newLimit < estimatedLimit)
        inf_gr = min(offered, int(grad_lim))
        rtt_gr = plant_rtt_ms(inf_gr, bdp, rtt0)
        g_val = max(0.5, min(1.0, 1.25 * rtt0 / rtt_gr))
        q_sz = max(4, int(math.sqrt(grad_lim)))
        new_gr = grad_lim * g_val + q_sz
        if new_gr < grad_lim:
            grad_lim = grad_lim * 0.8 + 0.2 * new_gr
        else:
            grad_lim = new_gr
        grad_lim = max(10.0, min(200.0, grad_lim))
        hist["grad"].append(int(round(grad_lim)))

        # 4) Netflix Gradient2Limit
        inf_g2 = min(offered, int(round(g2_lim)))
        rtt_g2 = plant_rtt_ms(inf_g2, bdp, rtt0)
        g2_long = g2_long * (1.0 - factor_600) + rtt_g2 * factor_600
        if g2_long / rtt_g2 > 2.0:
            g2_long *= 0.95
        g2_val = max(0.5, min(1.0, 1.25 * g2_long / rtt_g2))
        raw_g2 = g2_lim * g2_val + 4.0
        g2_lim = max(10.0, min(200.0, g2_lim * 0.8 + raw_g2 * 0.2))
        hist["g2"].append(int(round(g2_lim)))

    return hist


# ---------------------------------------------------------------------------
# 4. minRTT pollution (downward collapse) and naive reset under load (upward drift)
# ---------------------------------------------------------------------------
def envoy_step(
    limit_old, min_rtt_ms, sample_rtt_ms, buffer_pct=0.25, min_limit=3, max_limit=1000
):
    """Exact port of Envoy GradientController::calculateNewLimit() (gradient_controller.cc)."""
    buffered = min_rtt_ms * (1.0 + buffer_pct)
    raw_g = buffered / sample_rtt_ms
    g = max(0.5, min(2.0, raw_g))
    scaled = limit_old * g
    headroom = math.sqrt(scaled)
    new_lim = int(scaled + headroom)
    return max(min_limit, min(max_limit, new_lim)), g


def simulate_minrtt_pollution(
    init_limit=100, true_min_ms=25.0, polluted_min_ms=2.0, sample_ms=28.0, steps=8
):
    """Envoy GradientController when healthcheck / cache-hit pollutes minRTT from 25 ms to 2 ms."""
    normal_lim, normal_g = envoy_step(init_limit, true_min_ms, sample_ms)
    seq = [init_limit]
    cur = init_limit
    for _ in range(steps):
        cur, g = envoy_step(cur, polluted_min_ms, sample_ms)
        seq.append(cur)
    return (normal_lim, normal_g), seq


def simulate_upward_drift(bdp=20.0, rtt0_ms=20.0, buffer_pct=0.25, resets=6):
    """Compare naive periodic minRTT reset under persistent overload vs drain/covariance reset.

    Illustrative model of Uber Cinnamon Figure 6 / Netflix GradientLimit comment:
    - Bottleneck BDP = 20 requests at unloaded RTT = 20 ms (capacity = 1,000 req/s),
      sustained offered concurrency = 200.
    - Controller holds RTT near (1 + buffer_pct) * target_rtt + small headroom; specifically,
      within each epoch between resets, Envoy/Gradient-like equilibrium settles where
      buffered_target / sample_rtt = g_eq (or simply sample_rtt = (1 + buffer_pct) * target_rtt * 1.05,
      corresponding to L = bdp * sample_rtt / rtt0_ms).
    - More directly, run 15 Envoy-style update steps per reset epoch against `plant_rtt_ms`!
    """
    offered = 200
    # Path A: Naive reset — at the end of each epoch, target_rtt is overwritten with current sample_rtt
    # without draining the queue.
    naive_limits = []
    naive_rtts = []
    lim = 25
    target_rtt = rtt0_ms
    for r in range(resets + 1):
        for _ in range(15):
            rtt = plant_rtt_ms(min(offered, lim), bdp, rtt0_ms)
            lim, _ = envoy_step(
                lim, target_rtt, rtt, buffer_pct=buffer_pct, min_limit=3, max_limit=500
            )
        rtt = plant_rtt_ms(min(offered, lim), bdp, rtt0_ms)
        naive_limits.append(lim)
        naive_rtts.append(round(rtt, 1))
        # Naive periodic reset captures loaded RTT!
        target_rtt = rtt

    # Path B: Protected reset (Envoy active drain to min_concurrency=3 or Uber covariance check)
    # Re-measures true unloaded rtt0_ms = 20 ms at each reset!
    safe_limits = []
    safe_rtts = []
    lim_s = 25
    target_s = rtt0_ms
    for r in range(resets + 1):
        for _ in range(15):
            rtt_s = plant_rtt_ms(min(offered, lim_s), bdp, rtt0_ms)
            lim_s, _ = envoy_step(
                lim_s,
                target_s,
                rtt_s,
                buffer_pct=buffer_pct,
                min_limit=3,
                max_limit=500,
            )
        rtt_s = plant_rtt_ms(min(offered, lim_s), bdp, rtt0_ms)
        safe_limits.append(lim_s)
        safe_rtts.append(round(rtt_s, 1))
        target_s = rtt0_ms  # queue drained during probe -> true minRTT recovered

    return naive_limits, naive_rtts, safe_limits, safe_rtts


def gradient2_long_overload_drift(
    bdp=20.0, rtt0_ms=20.0, offered=200, tolerance=1.5, long_window=600, minutes=10
):
    """Simulate Netflix Gradient2Limit under 10 minutes (600 x 1 s windows) of sustained overload.

    Shows how `longRtt` exponentially drifts up toward `shortRtt`, causing `limit` to creep up
    even without explicit resets.
    """
    lim = 25.0
    long_rtt = rtt0_ms  # already warmed up at healthy 20 ms
    factor = 2.0 / (long_window + 1.0)
    checkpoints = {}
    for sec in range(minutes * 60 + 1):
        rtt = plant_rtt_ms(min(offered, int(round(lim))), bdp, rtt0_ms)
        if sec in (0, 30, 60, 120, 180, 300, 420, 600):
            checkpoints[sec] = (int(round(lim)), round(rtt, 1), round(long_rtt, 1))
        if sec == minutes * 60:
            break
        long_rtt = long_rtt * (1.0 - factor) + rtt * factor
        if long_rtt / rtt > 2.0:
            long_rtt *= 0.95
        grad = max(0.5, min(1.0, tolerance * long_rtt / rtt))
        new_lim = lim * grad + 4.0
        lim = max(20.0, min(200.0, lim * 0.8 + new_lim * 0.2))
    return checkpoints


# ---------------------------------------------------------------------------
# 5. Envoy minRTT probing window cost and jitter synchronization (Chapter 4 & 5.4)
# ---------------------------------------------------------------------------
def envoy_probe_cost(
    rps_per_host=500.0,
    rtt0_ms=20.0,
    min_concurrency=3,
    request_count=50,
    interval_s=60.0,
    jitter_pct=0.15,
):
    """Calculate duration, 503 rejection count, and retry collision probability of Envoy minRTT probe.

    During the minRTT window, concurrency is pinned to `min_concurrency`.
    Maximum service rate during probe (assuming unloaded RTT = rtt0_ms) is:
      mu_probe = min_concurrency / (rtt0_ms / 1000)
    If rps_per_host > mu_probe, the probe window takes `request_count / mu_probe` seconds;
    otherwise all arrivals are admitted and it takes `request_count / rps_per_host` seconds.
    """
    mu_probe = min_concurrency / (rtt0_ms / 1000.0)
    effective_rate = min(rps_per_host, mu_probe)
    window_s = request_count / effective_rate
    arrivals = rps_per_host * window_s
    admitted = request_count
    rejected = max(0.0, arrivals - admitted)
    window_drop_pct = (rejected / arrivals) * 100.0 if arrivals > 0 else 0.0
    duty_cycle_pct = (window_s / interval_s) * 100.0
    overall_drop_pct = (rejected / (rps_per_host * interval_s)) * 100.0

    jitter_span_s = interval_s * jitter_pct
    overlap_prob_pct = (
        min(100.0, (window_s / jitter_span_s) * 100.0) if jitter_span_s > 0 else 100.0
    )
    retry_success_pct = 100.0 - overlap_prob_pct
    return {
        "mu_probe": mu_probe,
        "window_ms": window_s * 1000.0,
        "arrivals": arrivals,
        "rejected": rejected,
        "window_drop_pct": window_drop_pct,
        "duty_cycle_pct": duty_cycle_pct,
        "overall_drop_pct": overall_drop_pct,
        "overlap_prob_pct": overlap_prob_pct,
        "retry_success_pct": retry_success_pct,
    }


def app_limited_decay_steps(
    start_limit=1000, target_limit=30, rtt_ratio=4.0, buffer_pct=0.25
):
    """How many update windows Envoy needs to shrink an inflated limit from 1,000 down to <= 30."""
    cur = start_limit
    steps = 0
    seq = [cur]
    while cur > target_limit and steps < 50:
        # Under heavy spike sample_rtt = rtt_ratio * min_rtt -> gradient hits floor 0.5
        cur, _ = envoy_step(cur, 20.0, 20.0 * rtt_ratio, buffer_pct=buffer_pct)
        steps += 1
        seq.append(cur)
    return steps, seq


def main():
    print("== 1. Static RPS vs Concurrency Limit (cores=32, S=20ms -> 40ms)")
    r1 = static_rps_vs_concurrency()
    for k, v in r1.items():
        print(f"  {k:24s} = {v:.2f}")

    p50_c, mean_ms, mean_c, slow_c = p50_vs_mean_littles_law()
    print("\n== 1b. Little's Law p50 vs mean (35 req/s, 95% 20ms + 5% 1000ms)")
    print(f"  RPS * p50                = {p50_c:.2f}")
    print(f"  true mean latency        = {mean_ms:.1f} ms")
    print(
        f"  RPS * mean (true L)      = {mean_c:.2f} (slow queries alone hold {slow_c:.2f})"
    )

    print(
        "\n== 2. Chiu & Jain AIMD two-caller convergence (init 10 & 70, cap 80, +2 / *0.75)"
    )
    for step, x1, x2, jf in aimd_two_callers():
        if step in (0, 1, 2, 7, 8, 13, 14, 20, 27, 28):
            print(
                f"  step {step:2d}: x1={x1:5.1f}, x2={x2:5.1f}, sum={x1 + x2:5.1f}, Jain={jf:.4f}"
            )

    halvings, steps_up, sec_up = gitaly_aimd_recovery()
    print("\n== 2b. GitLab Gitaly AIMD (max=60, min=20, period=30s)")
    print(
        f"  halvings from 60         = {halvings} ({len(halvings) - 1} intervals = {(len(halvings) - 1) * 30} s)"
    )
    print(
        f"  climb 20 -> 60           = {steps_up} steps = {sec_up} s ({sec_up / 60:.0f} min)"
    )

    print("\n== 2c. Netflix VegasLimit logarithmic thresholds")
    for lim in (20, 100, 500, 1000):
        th, al, be = vegas_thresholds_netflix(lim)
        print(
            f"  limit={lim:4d}: LOG10={th}, alpha={al:2d} ({al / lim * 100:.1f}%), beta={be:2d} ({be / lim * 100:.1f}%)"
        )

    print("\n== 2d. Gradient equilibrium limits under overload")
    for g in (0.9, 0.8, 0.7, 0.5):
        print(
            f"  g={g:.1f}: fixed_q4={gradient_equilibrium(g, 4):.1f}, "
            f"sqrt_L={gradient_equilibrium(g):.1f}, envoy_sqrt_gL={envoy_gradient_equilibrium(g):.1f}"
        )

    print(
        "\n== 2e. 36-window simulation: AIMD vs Vegas vs Gradient vs Gradient2 (BDP 50 -> 20 -> 50)"
    )
    sim = simulate_algorithms()
    idx = [0, 4, 8, 12, 14, 16, 19, 22, 24, 28, 32, 36]
    print("  win  :", idx)
    print("  AIMD :", [sim["aimd"][i] for i in idx])
    print("  Vegas:", [sim["vegas"][i] for i in idx])
    print("  Grad :", [sim["grad"][i] for i in idx])
    print("  Grad2:", [sim["g2"][i] for i in idx])

    print(
        "\n== 3a. Envoy minRTT fast-path pollution (true 25ms, polluted 2ms, sample 28ms)"
    )
    (n_lim, n_g), poll_seq = simulate_minrtt_pollution()
    print(f"  healthy step from 100    = {n_lim} (gradient={n_g:.3f})")
    print(f"  polluted sequence        = {poll_seq}")

    print(
        "\n== 3b. Upward drift under naive periodic reset vs active-drain reset (BDP=20, RTT0=20ms)"
    )
    nl, nr, sl, sr = simulate_upward_drift()
    print("  reset #     :", list(range(len(nl))))
    print("  naive limit :", nl)
    print("  naive RTT ms:", nr)
    print("  safe limit  :", sl)
    print("  safe RTT ms :", sr)

    print(
        "\n== 3c. Gradient2 baseline drift over 10 min sustained overload (longWindow=600)"
    )
    g2_cp = gradient2_long_overload_drift()
    for sec, (l_val, s_rtt, l_rtt) in g2_cp.items():
        print(
            f"  t={sec:3d}s: limit={l_val:3d}, shortRtt={s_rtt:5.1f} ms, longRtt={l_rtt:5.1f} ms"
        )

    print(
        "\n== 4. Envoy minRTT probing cost across configurations (500 req/s per host)"
    )
    configs = [
        ("default (min_c=3, 20ms, 60s, jitter 15%)", 500.0, 20.0, 3, 50, 60.0, 0.15),
        ("aggr (min_c=3, 50ms, 10s, jitter 0%)", 500.0, 50.0, 3, 50, 10.0, 0.0),
        (
            "aggr+jitter (min_c=3, 50ms, 10s, jitter 15%)",
            500.0,
            50.0,
            3,
            50,
            10.0,
            0.15,
        ),
        ("tuned (min_c=25, 20ms, 60s, jitter 15%)", 500.0, 20.0, 25, 50, 60.0, 0.15),
        (
            "tuned-50ms (min_c=30, 50ms, 60s, jitter 15%)",
            500.0,
            50.0,
            30,
            50,
            60.0,
            0.15,
        ),
    ]
    for name, rps, rtt, mc, rc, iv, jt in configs:
        c = envoy_probe_cost(rps, rtt, mc, rc, iv, jt)
        print(f"  {name}:")
        print(
            f"    mu_probe={c['mu_probe']:.0f} req/s, window={c['window_ms']:.0f} ms "
            f"({c['duty_cycle_pct']:.2f}% of cycle), window_drop={c['rejected']:.0f}/{c['arrivals']:.0f} "
            f"({c['window_drop_pct']:.1f}%), overall_503={c['overall_drop_pct']:.2f}%, "
            f"2nd-host overlap={c['overlap_prob_pct']:.1f}% (1-retry ok={c['retry_success_pct']:.1f}%)"
        )

    steps_d, seq_d = app_limited_decay_steps()
    print(
        f"\n== 4b. Unbounded limit decay from 1000 to <=30 (gradient=0.5): {steps_d} windows -> {seq_d}"
    )

    print("\n== 5. Discord 2026-03-25 timeline durations")
    # 12:13 -> 15:30 total, 12:13 -> 13:43 rate limit deployed, 12:13 -> 14:26 syncers healthy
    print(
        f"  12:13 -> 15:30 total degradation = {(15 * 60 + 30) - (12 * 60 + 13)} min (3 h 17 min)"
    )
    print(
        f"  12:13 -> 13:43 spawn limits live = {(13 * 60 + 43) - (12 * 60 + 13)} min (1 h 30 min)"
    )
    print(
        f"  12:13 -> 14:26 syncers healthy   = {(14 * 60 + 26) - (12 * 60 + 13)} min (2 h 13 min)"
    )
    print(f"  BBR ProbeRTT duty cycle: 200 ms / 10,000 ms = {200 / 10000 * 100:.1f}%")


if __name__ == "__main__":
    main()
