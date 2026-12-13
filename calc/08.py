#!/usr/bin/env python3
"""CTL-08 circuit breakers and outlier detection: every number used in the article and its figures.

Standard library only. Run: python3 calc/08.py
Parameters marked "illustrative" are example values chosen for the article, not measurements.
"""

import math


# ---------------------------------------------------------------------------
# 1. State-machine circuit breaker window & distributed binomial variance
# ---------------------------------------------------------------------------
def resilience4j_window_dynamics(rps, window_size=100, open_wait_s=60.0):
    """Fill time for a count-based window and calls blocked while OPEN.

    Source: Resilience4j CircuitBreaker defaults (slidingWindowSize=100,
    minimumNumberOfCalls=100, waitDurationInOpenState=60000 ms).
    """
    fill_time_s = window_size / rps
    blocked_calls = rps * open_wait_s
    return fill_time_s, blocked_calls


def binomial_false_trip(n_calls, threshold_ratio, true_fail_rate, n_clients=100):
    """Exact binomial probability that a local count-based breaker trips when p < threshold.

    For X ~ Binomial(n_calls, true_fail_rate), breaker trips when X >= ceil(n_calls * threshold_ratio).
    Across n_clients independent uncoordinated clients (as in Marc Brooker's 2022 model):
    - single_prob: P(X >= k_min) for one client in one window
    - expected_tripped: n_clients * single_prob
    - any_trip_prob: 1 - (1 - single_prob) ** n_clients
    """
    k_min = math.ceil(n_calls * threshold_ratio)
    p = true_fail_rate
    single_prob = sum(
        math.comb(n_calls, k) * (p**k) * ((1.0 - p) ** (n_calls - k))
        for k in range(k_min, n_calls + 1)
    )
    expected_tripped = n_clients * single_prob
    any_trip_prob = 1.0 - ((1.0 - single_prob) ** n_clients)
    return k_min, single_prob, expected_tripped, any_trip_prob


def shard_partial_failure_rate(total_shards=3, failed_shards=1):
    """Aggregate failure rate seen by a shard-unaware client-side circuit breaker.

    Source: Marc Brooker (2022), three-shard (A-H, I-R, S-Z) example.
    """
    return failed_shards / total_shards


def semian_wasted_utilization(
    failing_instances, threads, error_timeout_s, half_open_timeout_s
):
    """Steady-state worker thread capacity consumed by half-open probes during an outage.

    Source: Damian Polan, Shopify Engineering (2020), 'Your Circuit Breaker is Misconfigured'.
    Each of `failing_instances` circuits enters half-open once per `error_timeout_s` and blocks
    one worker thread for `half_open_timeout_s` before re-opening on the first timeout:
    wasted_ratio = (failing_instances * half_open_timeout_s) / (threads * error_timeout_s).
    """
    return (failing_instances * half_open_timeout_s) / (threads * error_timeout_s)


def half_open_false_close_prob(error_rate, success_threshold):
    """Probability that `success_threshold` consecutive probe calls all succeed at `error_rate`.

    Source: Shopify Engineering (2020): at 90% error rate, s=1 -> 10%, s=3 -> 0.1%.
    """
    return (1.0 - error_rate) ** success_threshold


# ---------------------------------------------------------------------------
# 2. Envoy outlier detection: consecutive_5xx, success_rate z-score, backoff
# ---------------------------------------------------------------------------
def consecutive_5xx_stats(error_rate, k=5):
    """Block false-positive probability p^k and expected requests to hit k consecutive errors.

    Source: Envoy outlier_detection.proto (consecutive_5xx defaults to 5).
    For independent Bernoulli(p) trials, expected trials until k consecutive failures is:
    E[N_k] = (1 - p^k) / (p^k * (1 - p)) for 0 < p < 1, and k for p = 1.
    """
    block_prob = error_rate**k
    if error_rate >= 1.0:
        mean_requests = float(k)
    elif error_rate <= 0.0:
        mean_requests = float("inf")
    else:
        mean_requests = (1.0 - block_prob) / (block_prob * (1.0 - error_rate))
    return block_prob, mean_requests


def envoy_success_rate_threshold(rates, stdev_factor=1.9):
    """Exact Envoy DetectorImpl::successRateEjectionThreshold calculation.

    Source: Envoy source/common/upstream/outlier_detection_impl.cc and gRFC A50.
    Uses population variance (dividing by N = len(rates)), then threshold = mean - stdev_factor * stdev.
    A host is ejected if host_rate < threshold (strict inequality in Envoy C++).
    """
    n = len(rates)
    mean = sum(rates) / n
    variance = sum((r - mean) ** 2 for r in rates) / n
    stdev = math.sqrt(variance)
    threshold = mean - stdev_factor * stdev
    return mean, stdev, threshold


def cofailing_zscore_bound(n_hosts, m_bad):
    """Exact z-score (mean - s_bad) / stdev when m_bad of n_hosts share s_bad < s_good.

    For (n - m) hosts at s_good and m hosts at s_bad (with s_good > s_bad):
    mean = s_good - (m/n) * delta, population stdev = delta * sqrt(m*(n-m)) / n,
    so (mean - s_bad) / stdev = ((n-m)/n * delta) / (delta * sqrt(m*(n-m)) / n) = sqrt((n-m)/m).
    Independent of delta = s_good - s_bad!
    """
    return math.sqrt((n_hosts - m_bad) / m_bad)


def max_cofailing_fraction_for_sr(stdev_factor=1.9):
    """Maximum fraction m/N of identically degraded hosts detectable by stdev_factor.

    Requires sqrt((N - m) / m) > k  <=>  m / N < 1 / (1 + k^2).
    """
    return 1.0 / (1.0 + stdev_factor**2)


def envoy_ejection_duration(k, base_s=30.0, max_s=300.0):
    """Envoy ejection time on the k-th consecutive ejection: min(k * base_s, max(base_s, max_s)).

    Source: Envoy outlier_detection.proto (base_ejection_time=30s, max_ejection_time=300s).
    """
    return min(k * base_s, max(base_s, max_s))


def envoy_multiplier_decay_time(base_s=30.0, max_s=300.0, interval_s=10.0):
    """Approximate healthy time for the ejection multiplier to decay from cap back to base.

    Source: Envoy outlier detection arch overview: (max_ejection_time / base_ejection_time) * interval.
    """
    steps = int(round(max_s / base_s))
    return steps, steps * interval_s


# ---------------------------------------------------------------------------
# 3. Survivor load amplification, cascade boundary, panic threshold & priority
# ---------------------------------------------------------------------------
def survivor_load_multiplier(ejected_frac):
    """Per-host load multiplier 1 / (1 - e) on remaining healthy hosts when fraction e is ejected."""
    if ejected_frac >= 1.0:
        return float("inf")
    return 1.0 / (1.0 - ejected_frac)


def cascade_ejection_boundary(util_init):
    """Critical ejection fraction e* = 1 - util_init at which surviving hosts hit 100% capacity."""
    return 1.0 - util_init


def effective_cluster_routing(
    ejected_frac, util_init=0.60, panic_threshold=0.50, fail_on_panic=False
):
    """Piecewise routing behavior across normal ejection and Envoy panic mode.

    Source: Envoy panic_threshold docs & cluster.proto (healthy_panic_threshold defaults to 50%;
    panic triggers when available_pct < healthy_panic_threshold).
    Note: Envoy compares integer percentage of available hosts strictly below panic_threshold
    (e.g. 50% available is NOT in panic; 49% or 45% available IS in panic).
    Returns (in_panic, healthy_host_util, traffic_share_to_ejected, rejected_share).
    """
    avail_pct = round((1.0 - ejected_frac) * 100.0, 6)
    thresh_pct = panic_threshold * 100.0
    in_panic = avail_pct < thresh_pct
    if not in_panic:
        mult = survivor_load_multiplier(ejected_frac)
        return False, util_init * mult, 0.0, 0.0
    if fail_on_panic:
        return True, 0.0, 0.0, 1.0
    # Fail-open panic: load balances evenly across all hosts (healthy + ejected)
    return True, util_init, ejected_frac, 0.0


def envoy_priority_distribution(
    p0_healthy_pct, p1_healthy_pct=100, overprov=1.4, panic_pct=50
):
    """Envoy two-priority load distribution and panic evaluation.

    Source: Envoy Priority levels & Panic threshold docs (overprovisioning_factor defaults to 1.4).
    """
    h0 = min(100, int(overprov * p0_healthy_pct))
    h1 = min(100, int(overprov * p1_healthy_pct))
    norm_total = min(100, h0 + h1)
    if norm_total == 100:
        # Sufficient total health: panic threshold is disregarded
        t0 = h0
        t1 = 100 - t0
        p0_panic = False
        p1_panic = False
    else:
        raw_sum = h0 + h1
        p0_panic = p0_healthy_pct < panic_pct
        p1_panic = p1_healthy_pct < panic_pct
        if p0_panic and p1_panic:
            # Both priorities in panic: proportional to total host counts (assuming equal size here -> 50/50)
            t0, t1 = 50, 50
        else:
            t0 = int(round(h0 * 100.0 / raw_sum)) if raw_sum > 0 else 0
            t1 = 100 - t0
    return h0, h1, norm_total, t0, t1, p0_panic, p1_panic


def locality_skew_amplification(caller_zone_share, backend_zone_share):
    """Per-pod load multiplier in a zone when locality-first routing locks skewed callers to local zone."""
    return caller_zone_share / backend_zone_share


# ---------------------------------------------------------------------------
# 4. Thundering probe, slow-start ramp, and Half-Open + HPA oscillation sim
# ---------------------------------------------------------------------------
def thundering_probe_spike(
    n_clients, probes_per_client, jitter_window_s=0.0, probe_window_s=1.0
):
    """Peak probe arrival rate when n_clients transition OPEN -> HALF_OPEN together vs jittered."""
    total_probes = n_clients * probes_per_client
    span_s = max(probe_window_s, jitter_window_s)
    return total_probes, total_probes / span_s


def envoy_slow_start_share(
    t_s, window_s=60.0, n_hosts=10, aggression=1.0, min_weight_pct=0.10
):
    """Traffic share received by 1 slow-starting host alongside (n_hosts - 1) full-weight hosts.

    Source: Envoy SlowStartConfig (cluster.proto & slow_start arch overview):
    time_factor = max(t_s, 1) / window_s  (for 0 <= t_s < window_s)
    new_weight = max(min_weight_pct, time_factor ** (1 / aggression)), and 1.0 once t_s >= window_s.
    """
    if t_s >= window_s:
        w = 1.0
    else:
        tf = max(t_s, 1.0) / window_s
        w = max(min_weight_pct, tf ** (1.0 / aggression))
    share = w / ((n_hosts - 1) * 1.0 + w)
    return w, share


def simulate_cb_hpa_oscillation(
    total_seconds=180,
    offered_rps=300.0,
    probe_rps=5.0,
    pod_capacity_rps=50.0,
    min_pods=3,
    init_pods=3,
    open_wait_s=30,
    avalanche_trip_s=3,
    hpa_window_s=60,
    hpa_period_s=15,
    hpa_target_util=0.70,
    ramp_rate_per_s=None,
):
    """Discrete-time (1 s step) model of a client circuit breaker coupled with a CPU HPA.

    Inspired by the Zalando Engineering incident (Oct 2026) with explicit illustrative parameters:
    - Service already scaled down to `init_pods = 3` (total capacity 150 req/s) while breaker was OPEN.
    - Offered demand is 300 req/s (needs >= 7 pods at 50 req/s/pod to stay <= 86% util; 9 pods for 67% util).
    - Every `open_wait_s` (30 s), breaker enters HALF_OPEN for 1 s at `probe_rps` (5 req/s total).
      If probe_rps <= capacity, probes pass and breaker closes.
    - Once CLOSED, traffic follows `offered_rps` (or ramps linearly by `ramp_rate_per_s` if configured).
      Whenever sent_rps > total_capacity, queues build and requests time out; after `avalanche_trip_s` (3 s)
      of overload, breaker re-opens.
    - Every `hpa_period_s` (15 s), HPA computes desired = ceil(pods * avg_util_60s / hpa_target_util),
      where pod_util in each second is min(1.0, sent_rps / total_capacity) (capped at 100% CPU!).
      New pods become ready after `startup_s = 15` s.
    Returns per-second trace of (state, pods, sent_rps, good_rps, avg_cpu_60s).
    """
    state = "OPEN"
    timer = open_wait_s
    overload_streak = 0
    pods = init_pods
    pending_scale = []  # list of (ready_t, target_pods)
    cpu_hist = [0.0] * hpa_window_s
    ramp_cur = 0.0
    startup_s = 15
    trace = []

    for t in range(total_seconds):
        # Apply ready scale-outs
        ready = [p for rt, p in pending_scale if rt <= t]
        if ready:
            pods = max(pods, max(ready))
            pending_scale = [(rt, p) for rt, p in pending_scale if rt > t]

        cap = pods * pod_capacity_rps

        if state == "OPEN":
            sent = 0.0
            good = 0.0
            timer -= 1
            if timer <= 0:
                state = "HALF_OPEN"
        elif state == "HALF_OPEN":
            sent = probe_rps
            if sent <= cap:
                good = sent
                state = "CLOSED"
                overload_streak = 0
                ramp_cur = (
                    max(probe_rps, offered_rps * 0.35)
                    if ramp_rate_per_s
                    else offered_rps
                )
            else:
                good = 0.0
                state = "OPEN"
                timer = open_wait_s
        else:  # CLOSED
            if ramp_rate_per_s is not None:
                ramp_cur = min(offered_rps, ramp_cur + ramp_rate_per_s)
                sent = ramp_cur
            else:
                sent = offered_rps

            if sent > cap:
                # Queue overflows timeout -> goodput collapses during the avalanche
                good = 0.0
                overload_streak += 1
                if overload_streak >= avalanche_trip_s:
                    state = "OPEN"
                    timer = open_wait_s
                    overload_streak = 0
            else:
                good = sent
                overload_streak = 0

        cpu_now = min(1.0, sent / cap) if cap > 0 else 0.0
        cpu_hist.append(cpu_now)
        cpu_hist.pop(0)
        avg_cpu = sum(cpu_hist) / len(cpu_hist)

        # HPA sync every hpa_period_s
        if (t + 1) % hpa_period_s == 0:
            ratio = avg_cpu / hpa_target_util
            if abs(ratio - 1.0) > 0.10:  # K8s HPA 10% tolerance
                desired = max(min_pods, math.ceil(pods * ratio))
                if desired > pods:
                    pending_scale.append((t + 1 + startup_s, desired))

        trace.append((state, pods, sent, good, avg_cpu))

    return trace


def main():
    print("== 1. Resilience4j count-based window dynamics (window=100, open=60s)")
    for rps in (5, 50, 500):
        ft, blk = resilience4j_window_dynamics(rps)
        print(f"  rps={rps:3d}: fill_time={ft:5.1f} s, blocked_in_60s={blk:6.0f} calls")

    print(
        "\n== 2. Distributed small-sample circuit breaker false trips (threshold=50%)"
    )
    print(
        f"  3-shard storage, 1 shard failing: aggregate error rate = "
        f"{shard_partial_failure_rate(3, 1) * 100:.1f}%"
    )
    for p in (0.10, 0.20, 0.25, 0.30):
        _, sp10, exp10, any10 = binomial_false_trip(10, 0.50, p, n_clients=100)
        _, sp100, exp100, any100 = binomial_false_trip(100, 0.50, p, n_clients=10)
        print(
            f"  true_fail={p * 100:4.0f}% | 100 clients x n=10: single={sp10 * 100:5.2f}%, "
            f"E[open]={exp10:5.2f}, P(>=1 open)={any10 * 100:5.1f}% | "
            f"10 clients x n=100: single={sp100 * 100:6.3f}%, P(>=1 open)={any100 * 100:5.2f}%"
        )

    print("\n== 3. Shopify Semian worker wasted utilization & partial-outage flip-flop")
    u_bad = semian_wasted_utilization(42, 2, 2.0, 0.25)
    u_good = semian_wasted_utilization(42, 2, 30.0, 0.05)
    print(
        f"  42 Redis, 2 threads | untuned (err_to=2s, ho_to=0.25s): {u_bad * 100:.1f}% (reported 263%)"
    )
    print(
        f"  42 Redis, 2 threads | tuned   (err_to=30s, ho_to=0.05s): {u_good * 100:.1f}% (reported 4%)"
    )
    print(
        f"  3 Redis, 1 thread   | err_to=5s, ho_to=1s: cycle=8s, wasted=3/8={3 / 8 * 100:.1f}% (reported 37%)"
    )
    for s in (1, 2, 3, 5):
        print(
            f"  90% error rate, success_threshold={s}: false-close prob = "
            f"{half_open_false_close_prob(0.90, s) * 100:.3f}%"
        )

    print("\n== 4. Envoy consecutive_5xx probabilities & mean requests to eject")
    for k in (1, 2, 3, 5):
        fp1, _ = consecutive_5xx_stats(0.01, k)
        _, mr50 = consecutive_5xx_stats(0.50, k)
        _, mr20 = consecutive_5xx_stats(0.20, k)
        print(
            f"  k={k}: p=1% block_false_eject={fp1:.1e} | "
            f"mean_reqs(p=50%)={mr50:6.1f} | mean_reqs(p=20%)={mr20:7.1f}"
        )

    print("\n== 5. Envoy success_rate outlier detection (stdev_factor=1.9)")
    cases = [
        ("5 hosts, 1 at 50%", [50.0, 100.0, 100.0, 100.0, 100.0]),
        ("5 hosts, 2 at 50%", [50.0, 50.0, 100.0, 100.0, 100.0]),
        ("10 hosts, 1 at 50%", [50.0] + [100.0] * 9),
        ("10 hosts, 2 at 50%", [50.0] * 2 + [100.0] * 8),
        ("10 hosts, 3 at 50%", [50.0] * 3 + [100.0] * 7),
    ]
    for label, rates in cases:
        mean, stdev, thresh = envoy_success_rate_threshold(rates, 1.9)
        min_r = min(rates)
        ejected = min_r < thresh
        m_bad = sum(1 for r in rates if r < 100.0)
        z = cofailing_zscore_bound(len(rates), m_bad)
        print(
            f"  {label:20s}: mean={mean:5.1f}%, stdev={stdev:5.2f}%, "
            f"thresh={thresh:5.2f}%, z={z:4.2f}, ejected={ejected}"
        )
    print(
        f"  max co-failing fraction for k=1.9: 1/(1+1.9^2) = {max_cofailing_fraction_for_sr(1.9) * 100:.2f}%"
    )

    print("\n== 6. Envoy ejection duration backoff & multiplier decay")
    durs = [int(envoy_ejection_duration(k)) for k in range(1, 13)]
    steps, decay_s = envoy_multiplier_decay_time(30.0, 300.0, 10.0)
    print(f"  k=1..12 ejection durations (s): {durs}")
    print(
        f"  decay from cap (300s) to base (30s) at interval=10s: {steps} intervals = {decay_s:.0f} s"
    )

    print("\n== 7. Survivor load amplification, cascade boundary & panic threshold")
    for e_pct in (0, 10, 20, 30, 40, 50, 55, 60, 75, 90):
        e = e_pct / 100.0
        mult = survivor_load_multiplier(e)
        in_p, h_util, bad_share, _ = effective_cluster_routing(
            e, util_init=0.60, panic_threshold=0.50
        )
        print(
            f"  ejected={e_pct:2d}% (avail={100 - e_pct:3d}%): raw_mult={mult:5.2f}x | "
            f"panic={in_p!s:5s}, healthy_util={h_util * 100:5.1f}%, bad_traffic={bad_share * 100:4.1f}%"
        )
    for u0 in (0.50, 0.60, 0.70, 0.80, 0.85):
        print(
            f"  init_util={u0 * 100:4.0f}% -> cascade boundary e* = {cascade_ejection_boundary(u0) * 100:4.1f}%"
        )

    print(
        "\n== 8. Envoy priority spillover (overprovisioning=1.4) & Istio locality skew"
    )
    for p0, p1 in [
        (100, 100),
        (72, 100),
        (71, 100),
        (50, 100),
        (25, 100),
        (50, 60),
        (25, 25),
    ]:
        h0, h1, nt, t0, t1, pan0, pan1 = envoy_priority_distribution(p0, p1)
        print(
            f"  P0_ok={p0:3d}%, P1_ok={p1:3d}% -> h0={h0:3d}, h1={h1:3d}, norm={nt:3d} | "
            f"traffic P0={t0:3d}%, P1={t1:3d}% | panic=({pan0}, {pan1})"
        )
    print(
        f"  3-AZ backend (33.3%/AZ), 70% callers in AZ-a -> AZ-a load multiplier = "
        f"{locality_skew_amplification(0.70, 1 / 3):.1f}x"
    )
    print(
        "  Illustrative 5.4 case: 20 pods, 1200 req/s (60 req/s/pod, cap 100, util 60%):"
    )
    print(f"    8 ejected (40%) -> 12 survivors get {1200 / 12:.0f} req/s (100% cap)")
    print(
        f"    11 ejected (55%, avail 45% < 50%) -> panic! 20 pods get {1200 / 20:.0f} req/s each, "
        f"1 wedged pod drops {1200 / 20:.0f} req/s (5.0%)"
    )

    print("\n== 9. Thundering probe, slow-start ramp & CB+HPA oscillation simulation")
    tot_p, peak_no_jit = thundering_probe_spike(
        200, 10, jitter_window_s=0.0, probe_window_s=1.0
    )
    _, peak_jit30 = thundering_probe_spike(
        200, 10, jitter_window_s=30.0, probe_window_s=1.0
    )
    print(
        f"  200 clients x 10 half-open probes = {tot_p} probes: "
        f"un-jittered (1s)={peak_no_jit:.0f} req/s vs 30s jitter={peak_jit30:.1f} req/s"
    )

    print(
        "  Envoy SlowStartConfig (window=60s, N=10 hosts, aggression=1.0, min_weight=10%):"
    )
    ss_pts = []
    for t_s in (0, 6, 15, 30, 45, 60):
        w, sh = envoy_slow_start_share(t_s, window_s=60.0, n_hosts=10)
        ss_pts.append((t_s, round(w * 100, 1), round(sh * 100, 2)))
        print(
            f"    t={t_s:2d}s: weight={w * 100:5.1f}%, traffic_share={sh * 100:5.2f}%"
        )

    tr_trap = simulate_cb_hpa_oscillation(total_seconds=360)
    tr_prescale = simulate_cb_hpa_oscillation(
        total_seconds=360, init_pods=8, min_pods=8
    )
    tr_ramp = simulate_cb_hpa_oscillation(total_seconds=360, ramp_rate_per_s=0.65)

    for label, tr in [
        ("Trap (min_pods=3, binary close)", tr_trap),
        ("Pre-scaled floor (min_pods=8)", tr_prescale),
        ("Slow ramp (0.65 req/s^2, >HPA lag)", tr_ramp),
    ]:
        avg_good = sum(x[3] for x in tr) / len(tr)
        last60_good = sum(x[3] for x in tr[-60:]) / 60.0
        max_cpu_avg = max(x[4] for x in tr)
        end_pods = tr[-1][1]
        opens = sum(
            1
            for i in range(1, len(tr))
            if tr[i][0] == "OPEN" and tr[i - 1][0] != "OPEN"
        )
        print(
            f"  {label:34s}: re-opens={opens}, end_pods={end_pods}, "
            f"max_60s_cpu={max_cpu_avg * 100:4.1f}%, avg_goodput={avg_good:5.1f} req/s, "
            f"last_60s_goodput={last60_good:5.1f} req/s"
        )

    # Sample 30-second block averages (12 points over 360s = 6 min) for plotting CB+HPA figure
    blocks_trap = [
        round(sum(tr_trap[i : i + 30][j][3] for j in range(30)) / 30.0, 1)
        for i in range(0, 360, 30)
    ]
    blocks_ramp = [
        round(sum(tr_ramp[i : i + 30][j][3] for j in range(30)) / 30.0, 1)
        for i in range(0, 360, 30)
    ]
    blocks_pre = [
        round(sum(tr_prescale[i : i + 30][j][3] for j in range(30)) / 30.0, 1)
        for i in range(0, 360, 30)
    ]
    print("  30s block goodput (ends at 30..360s):")
    print("    trap     :", blocks_trap)
    print("    ramp     :", blocks_ramp)
    print("    prescale :", blocks_pre)


if __name__ == "__main__":
    main()
