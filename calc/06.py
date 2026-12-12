#!/usr/bin/env python3
"""CTL-06 load shedding: every calculated number used in the article and its figures.

Standard library only. Run: python3 calc/06.py
Parameters marked "illustrative" are example values chosen for the article, not measurements.
"""

import heapq
import math
import random
from collections import deque


# ---------------------------------------------------------------------------
# 1. CoDel control law (RFC 8289 section 5.6) vs open-loop RPC surge
# ---------------------------------------------------------------------------
def codel_drop_schedule(n_drops, interval_ms=100.0):
    """Drop spacing INTERVAL / sqrt(count) and cumulative time from entering drop state.

    Source: Nichols et al., RFC 8289 section 5.6:
      control_law(t, count) = t + INTERVAL / sqrt(count)
    """
    t = 0.0
    schedule = []
    for count in range(1, n_drops + 1):
        spacing = interval_ms / math.sqrt(count)
        t += spacing
        schedule.append((count, spacing, t))
    return schedule


def codel_drops_within(window_ms=1000.0, interval_ms=100.0):
    """Number of drops CoDel executes within window_ms after entering drop state.

    At t = 0 (upon entering drop state after INTERVAL above TARGET), drop #1 happens
    immediately and drop #(k+1) happens at sum_{i=1..k} INTERVAL / sqrt(i).
    """
    t = 0.0
    drops = 1  # initial drop on entering drop state (RFC 8289 section 5.5)
    count = 1
    while True:
        t += interval_ms / math.sqrt(count)
        if t > window_ms:
            break
        drops += 1
        count += 1
    return drops, t


def codel_time_to_reach_spacing(target_spacing_ms=1.0, interval_ms=100.0):
    """Count and elapsed seconds needed for INTERVAL / sqrt(count) <= target_spacing_ms."""
    needed_count = math.ceil((interval_ms / target_spacing_ms) ** 2)
    elapsed_ms = sum(interval_ms / math.sqrt(c) for c in range(1, needed_count))
    return needed_count, elapsed_ms / 1000.0


# ---------------------------------------------------------------------------
# 2. DES: FIFO vs LIFO vs FIFO+CoDel vs Adaptive LIFO+CoDel under 2x surge
# ---------------------------------------------------------------------------
def simulate_queue_discipline(
    mode="fifo",
    seed=42,
    workers=10,
    mean_service_ms=10.0,
    client_timeout_ms=100.0,
    qbound=500,
    codel_m_ms=5.0,
    codel_n_ms=100.0,
    base_rps=800.0,
    surge_rps=2000.0,
    t_surge_start=5.0,
    t_surge_end=15.0,
    t_total=20.0,
):
    """Discrete-event simulation of c workers (total capacity c / mean_service = 1,000 req/s).

    Illustrative workload based on Maurer (ACM Queue 2015, M=5 ms, N=100 ms) and Yanacek
    (AWS Builders' Library 2019, goodput = responses finished before client_timeout_ms).
    Modes:
      - "fifo": bounded FIFO queue (B=500), no queue expiry; server still executes timed-out items.
      - "lifo": bounded LIFO queue (B=500), no queue expiry; oldest dropped on overflow.
      - "fifo_codel": FIFO dequeue order + Maurer CoDel queue timeout (M=5 ms if queue has not
        emptied within N=100 ms, else N=100 ms); expired items discarded on dequeue at 0.05 ms cost.
      - "adaptive_lifo_codel": FIFO when queue is empty/normal, switches to LIFO when queue forms
        + Maurer CoDel queue timeout (M=5 ms after N=100 ms non-empty); expired items discarded.
    """
    rng = random.Random(seed)
    mu_one = 1000.0 / mean_service_ms  # per-worker rate in req/s
    discard_cost_s = 0.00005  # 50 us to discard an expired queued request

    ev = []
    seq = 0

    def push(t, kind, payload=None):
        nonlocal seq
        seq += 1
        heapq.heappush(ev, (t, seq, kind, payload))

    queue = deque()  # items: (req_id, arrive_t, q_timeout_s)
    busy_workers = 0
    last_empty_t = 0.0

    # Metrics during the surge window [t_surge_start, t_surge_end)
    surge_arrivals = 0
    surge_good = 0
    surge_wasted_work = 0
    surge_shed_fast = 0
    good_waits_ms = []
    per_sec_good = [0] * int(t_total)

    def arrival_rate(t):
        return surge_rps if t_surge_start <= t < t_surge_end else base_rps

    def current_q_timeout_s(t):
        if "codel" not in mode:
            return 1e9
        if len(queue) == 0 and busy_workers < workers:
            return codel_n_ms / 1000.0
        if (t - last_empty_t) * 1000.0 > codel_n_ms:
            return codel_m_ms / 1000.0
        return codel_n_ms / 1000.0

    def try_dispatch(t):
        nonlocal busy_workers, last_empty_t, surge_shed_fast
        while busy_workers < workers and queue:
            if mode == "lifo":
                item = queue.pop()
            elif mode == "adaptive_lifo_codel":
                # Maurer: normal FIFO, switch to LIFO when a standing/forming queue is present
                item = queue.pop() if len(queue) > 1 else queue.popleft()
            else:
                item = queue.popleft()
            if not queue:
                last_empty_t = t
            _, arr_t, q_to = item
            wait_s = t - arr_t
            if "codel" in mode and wait_s > q_to:
                if t_surge_start <= arr_t < t_surge_end:
                    surge_shed_fast += 1
                busy_workers += 1
                push(t + discard_cost_s, "discard_done", None)
                continue
            busy_workers += 1
            svc_s = rng.expovariate(mu_one)
            push(t + svc_s, "svc_done", (arr_t, wait_s))

    push(rng.expovariate(arrival_rate(0.0)), "arrive")
    req_id = 0

    while ev:
        t, _, kind, payload = heapq.heappop(ev)
        if t >= t_total:
            break
        if kind == "arrive":
            req_id += 1
            in_surge = t_surge_start <= t < t_surge_end
            if in_surge:
                surge_arrivals += 1
            if not queue and busy_workers < workers:
                last_empty_t = t
            q_to = current_q_timeout_s(t)
            if len(queue) < qbound:
                queue.append((req_id, t, q_to))
            else:
                if mode in ("lifo", "adaptive_lifo_codel"):
                    # Drop oldest from head, keep freshest arrival
                    queue.popleft()
                    queue.append((req_id, t, q_to))
                if in_surge:
                    surge_shed_fast += 1
            try_dispatch(t)
            push(t + rng.expovariate(arrival_rate(t)), "arrive")
        elif kind == "discard_done":
            busy_workers -= 1
            if not queue:
                last_empty_t = t
            try_dispatch(t)
        elif kind == "svc_done":
            arr_t, wait_s = payload
            busy_workers -= 1
            if not queue:
                last_empty_t = t
            total_s = t - arr_t
            sec_idx = int(t)
            if total_s * 1000.0 <= client_timeout_ms:
                if sec_idx < len(per_sec_good):
                    per_sec_good[sec_idx] += 1
                if t_surge_start <= arr_t < t_surge_end:
                    surge_good += 1
                    good_waits_ms.append(wait_s * 1000.0)
            else:
                if t_surge_start <= arr_t < t_surge_end:
                    surge_wasted_work += 1
            try_dispatch(t)

    surge_dur = t_surge_end - t_surge_start
    good_waits_ms.sort()
    p50_w = good_waits_ms[len(good_waits_ms) // 2] if good_waits_ms else 0.0
    p99_w = good_waits_ms[int(len(good_waits_ms) * 0.99)] if good_waits_ms else 0.0
    return {
        "mode": mode,
        "surge_goodput_rps": surge_good / surge_dur,
        "surge_wasted_rps": surge_wasted_work / surge_dur,
        "surge_shed_rps": surge_shed_fast / surge_dur,
        "wait_p50_ms": p50_w,
        "wait_p99_ms": p99_w,
        "per_sec_good": per_sec_good,
    }


# ---------------------------------------------------------------------------
# 3. Priority & cost-aware shedding vs blind shedding
# ---------------------------------------------------------------------------
def cost_vs_blind_shedding(
    cpu_budget_ms_per_s=8500.0,
    cheap_rps=900.0,
    cheap_cost_ms=2.0,
    expensive_rps=400.0,
    expensive_cost_ms=40.0,
):
    """Compare priority/cost-blind random shedding vs shedding expensive low-priority work first.

    Illustrative 10-core service (10,000 CPU-ms/s nominal, 85% target = 8,500 CPU-ms/s):
      - Core point-lookup traffic (CRITICAL): 900 req/s x 2 ms = 1,800 CPU-ms/s
      - Batch/scan traffic (SHEDDABLE): spikes from 200 to 400 req/s x 40 ms = 16,000 CPU-ms/s
      - Total offered CPU demand = 17,800 CPU-ms/s (1.78x of 10-core capacity, 1,300 req/s).
    """
    total_rps = cheap_rps + expensive_rps
    offered_cpu = cheap_rps * cheap_cost_ms + expensive_rps * expensive_cost_ms

    # Blind random shedding drops fraction s_blind of every class equally
    s_blind = max(0.0, 1.0 - cpu_budget_ms_per_s / offered_cpu)
    blind_cheap_ok = cheap_rps * (1.0 - s_blind)
    blind_exp_ok = expensive_rps * (1.0 - s_blind)
    blind_total_ok = blind_cheap_ok + blind_exp_ok

    # Cost/priority-aware shedding drops SHEDDABLE expensive requests first
    excess_cpu = max(0.0, offered_cpu - cpu_budget_ms_per_s)
    exp_shed = min(expensive_rps, math.ceil(excess_cpu / expensive_cost_ms))
    prio_exp_ok = expensive_rps - exp_shed
    rem_excess = max(0.0, excess_cpu - exp_shed * expensive_cost_ms)
    cheap_shed = min(cheap_rps, math.ceil(rem_excess / cheap_cost_ms))
    prio_cheap_ok = cheap_rps - cheap_shed
    prio_total_ok = prio_cheap_ok + prio_exp_ok

    return {
        "total_rps": total_rps,
        "offered_cpu": offered_cpu,
        "s_blind_pct": s_blind * 100.0,
        "blind_cheap_ok": blind_cheap_ok,
        "blind_exp_ok": blind_exp_ok,
        "blind_total_ok": blind_total_ok,
        "blind_ok_pct": blind_total_ok / total_rps * 100.0,
        "exp_shed": exp_shed,
        "prio_cheap_ok": prio_cheap_ok,
        "prio_exp_ok": prio_exp_ok,
        "prio_total_ok": prio_total_ok,
        "prio_ok_pct": prio_total_ok / total_rps * 100.0,
    }


def priority_cohort_threshold(tiers_rps, target_accept_rps, n_cohorts=128):
    """Map target_accept_rps onto (tier, cohort) cutoff as in Uber Cinnamon / WeChat DAGOR.

    tiers_rps: list of (tier_name, rps) ordered from highest priority (t0) to lowest (t5).
    Within the boundary tier, requests are hashed uniformly across cohorts 0..n_cohorts-1.
    """
    rem = target_accept_rps
    admitted = []
    cutoff = None
    for tier_name, rps in tiers_rps:
        if rem >= rps:
            admitted.append((tier_name, rps, 100.0))
            rem -= rps
        elif rem > 0:
            cohorts_kept = int(math.floor(rem / rps * n_cohorts))
            actual_rps = rps * (cohorts_kept / n_cohorts)
            admitted.append((tier_name, actual_rps, cohorts_kept / n_cohorts * 100.0))
            cutoff = (tier_name, cohorts_kept - 1, cohorts_kept)
            rem = 0.0
        else:
            admitted.append((tier_name, 0.0, 0.0))
    return admitted, cutoff


def multihop_survival(shed_prob, hops):
    """End-to-end survival: independent random (1 - s)^K vs consistent cohort 1 - s.

    Source: Zhou et al. (WeChat DAGOR), ACM SoCC 2018, section 1 & section 3.1.
    """
    indep = (1.0 - shed_prob) ** hops
    cohort = 1.0 - shed_prob
    return indep, cohort


def netflix_cubic_threshold(overload_frac):
    """Cubic priority threshold curve: 100 * (1 - x^3), matching Netflix TechBlog (2020) shape.

    Netflix reports that a cubic function keeps shedding gradual initially and sharp near capacity:
    at 35% overload threshold is in the mid-90s (100*(1-0.35^3)=95.7); at 80% around 50 (48.8).
    """
    return 100.0 * (1.0 - overload_frac**3)


# ---------------------------------------------------------------------------
# 4. Envoy Overload Manager & Stripe Worker Utilization Load Shedder formulas
# ---------------------------------------------------------------------------
def envoy_scaled_trigger(pressure, scaling_threshold, saturation_threshold):
    """Envoy scaled trigger state in [0, 1].

    Source: Envoy Overload Manager docs:
      0 if p <= scaling, (p - scaling)/(sat - scaling) if scaling < p < sat, 1 if p >= sat.
    """
    if pressure <= scaling_threshold:
        return 0.0
    if pressure >= saturation_threshold:
        return 1.0
    return (pressure - scaling_threshold) / (saturation_threshold - scaling_threshold)


def envoy_scaled_timer(max_timeout_s, min_timeout_s, pressure, scaling, saturation):
    """Effective timer value under Envoy ScaleTimersOverloadActionConfig."""
    scale = envoy_scaled_trigger(pressure, scaling, saturation)
    return min_timeout_s + (max_timeout_s - min_timeout_s) * (1.0 - scale)


def envoy_reset_stream_buckets(scaling=0.85, saturation=0.95, min_pow2=20, n_buckets=8):
    """Heap pressure threshold for each of the 8 power-of-two memory buckets in Envoy."""
    gradation = (saturation - scaling) / n_buckets
    base_mib = (2**min_pow2) / (1024 * 1024)
    rows = []
    for step in range(n_buckets):
        b_idx = n_buckets - 1 - step
        p_thresh = scaling + step * gradation
        low_mib = int(base_mib * (2**b_idx))
        label = f">={low_mib} MiB" if b_idx == n_buckets - 1 else f">={low_mib} MiB"
        rows.append((step, p_thresh, b_idx, label))
    return gradation, rows


def stripe_shed_ramp(end_good=0.70, start_bad=0.80, delay_s=28.0, full_ramp_s=120.0):
    """Stripe WorkerUtilizationLoadShedder resting offset and time to 50%/100% shed at util=1.0.

    Source: Paul Tarjan, Stripe gist 3-check_worker_utilization_load_shedder.rb (2017).
    """
    resting = -delay_s / full_ramp_s
    # At utilization = 1.0, derivative = 1.0 / full_ramp_s per second.
    t_first_drop = delay_s
    t_half = delay_s + 0.5 * full_ramp_s
    t_full = delay_s + full_ramp_s
    return resting, t_first_drop, t_half, t_full


# ---------------------------------------------------------------------------
# 5. CPU cost of shedding itself & layer selection + metric pollution
# ---------------------------------------------------------------------------
def goodput_with_shed_cost(load_multiple, alpha):
    """Normalized goodput g(M) when rejecting a request costs alpha * c_proc.

    Budget equation: g * c_proc + (M - g) * (alpha * c_proc) = 1 * c_proc
      => g(M) = max(0, (1 - M * alpha) / (1 - alpha)), collapse at M_max = 1 / alpha.
    Sources: Yanacek (AWS Builders' Library 2019), Google SRE Book Ch. 21, Breakwater OSDI 2020.
    """
    if load_multiple <= 1.0:
        return load_multiple
    if alpha >= 1.0:
        return 0.0
    return max(0.0, (1.0 - load_multiple * alpha) / (1.0 - alpha))


def max_inbound_multiple(alpha):
    """Inbound multiple M_max = 1 / alpha at which 100% of CPU is spent rejecting requests."""
    return 1.0 / alpha


def client_throttled_goodput_floor(alpha, k_multiplier=2.0):
    """Asymptotic backend goodput fraction with Google SRE client-side adaptive throttling.

    When client caps outbound requests at K * accepts, at most (K - 1) rejected requests reach
    the backend per accepted request, so CPU per accepted request is (1 + (K - 1)*alpha)*c_proc:
      g_floor = 1 / (1 + (K - 1) * alpha).
    Source: Google SRE Book Ch. 21 (K = 2 default vs K = 1.1 for cheap RAM lookups).
    """
    return 1.0 / (1.0 + (k_multiplier - 1.0) * alpha)


def polluted_percentile(shed_ratio, shed_lat_ms, ok_latencies_ms, q=0.50):
    """Combined latency quantile when fast-failed shed responses are mixed with ok responses.

    Source: Yanacek (AWS Builders' Library 2019): 60% load shedding makes overall median latency
    reflect fast-failing rejections rather than successful request latency.
    """
    n_total = 1000
    n_shed = int(round(n_total * shed_ratio))
    n_ok = n_total - n_shed
    ok_sorted = sorted(ok_latencies_ms)
    sampled_ok = [
        ok_sorted[min(len(ok_sorted) - 1, int(i * len(ok_sorted) / n_ok))]
        for i in range(n_ok)
    ]
    combined = sorted([shed_lat_ms] * n_shed + sampled_ok)
    idx = min(len(combined) - 1, int(q * len(combined)))
    return combined[idx]


def main():
    print("== 1. CoDel control law (RFC 8289: INTERVAL=100 ms, TARGET=5 ms)")
    sched = codel_drop_schedule(25, interval_ms=100.0)
    for cnt in (1, 2, 4, 9, 16, 25):
        _, sp, cum = sched[cnt - 1]
        print(
            f"  count={cnt:2d}: next spacing = {sp:5.1f} ms, cumulative = {cum:6.1f} ms"
        )
    d1s, _ = codel_drops_within(1000.0, 100.0)
    need_cnt, need_s = codel_time_to_reach_spacing(1.0, 100.0)
    print(f"  drops in first 1,000 ms after entering drop state = {d1s}")
    print(
        f"  to reach 1.0 ms spacing (1,000 drops/s): count = {need_cnt}, elapsed = {need_s:.1f} s"
    )
    print(f"  Folly Codel.cpp sloughTimeout = 2 * target_delay = {2 * 5} ms")

    print(
        "\n== 2. DES: 10 workers, 10 ms mean service (1,000 req/s), 100 ms timeout, 2x surge (2,000 req/s)"
    )
    modes = ["fifo", "lifo", "fifo_codel", "adaptive_lifo_codel"]
    for m in modes:
        res = simulate_queue_discipline(m)
        print(
            f"  {m:20s}: goodput={res['surge_goodput_rps']:6.1f} req/s, "
            f"wasted={res['surge_wasted_rps']:6.1f} req/s, "
            f"shed={res['surge_shed_rps']:6.1f} req/s, "
            f"wait p50={res['wait_p50_ms']:5.1f} ms, p99={res['wait_p99_ms']:5.1f} ms"
        )
        blocks = [round(res["per_sec_good"][i]) for i in range(0, 20, 2)]
        print(f"    even-sec goodput samples (t=0..18s): {blocks}")

    print("\n== 3. Cost & priority-aware shedding vs blind shedding")
    cb = cost_vs_blind_shedding()
    print(
        f"  offered: {cb['total_rps']:.0f} req/s, {cb['offered_cpu']:.0f} CPU-ms/s "
        f"(budget 8,500 CPU-ms/s)"
    )
    print(
        f"  blind random ({cb['s_blind_pct']:.1f}% shed): core ok={cb['blind_cheap_ok']:.0f}/900, "
        f"scan ok={cb['blind_exp_ok']:.0f}/400, total goodput={cb['blind_total_ok']:.0f} req/s "
        f"({cb['blind_ok_pct']:.1f}%)"
    )
    print(
        f"  cost+priority shed (drop {cb['exp_shed']} scan req/s): core ok={cb['prio_cheap_ok']:.0f}/900, "
        f"scan ok={cb['prio_exp_ok']:.0f}/400, total goodput={cb['prio_total_ok']:.0f} req/s "
        f"({cb['prio_ok_pct']:.1f}%)"
    )

    tiers = [
        ("t0_infra", 100.0),
        ("t1_checkout", 500.0),
        ("t2_browse", 400.0),
        ("t3_recommend", 300.0),
        ("t4_sync", 300.0),
        ("t5_batch", 400.0),
    ]
    admitted, cutoff = priority_cohort_threshold(
        tiers, target_accept_rps=1200.0, n_cohorts=128
    )
    print("  6-tier x 128-cohort mapping (offered 2,000 req/s -> admit 1,200 req/s):")
    for tname, arps, pct in admitted:
        print(f"    {tname:14s}: admit {arps:6.1f} req/s ({pct:5.1f}%)")
    print(
        f"    cutoff: tier={cutoff[0]}, max_cohort={cutoff[1]} ({cutoff[2]}/128 cohorts kept)"
    )

    print("  Multi-hop survival at 50% shed probability (DAGOR):")
    for k in (1, 2, 3, 5):
        indep, coh = multihop_survival(0.5, k)
        print(
            f"    K={k} hops: independent={indep * 100:5.1f}%, cohort-consistent={coh * 100:5.1f}%"
        )

    for ov in (0.35, 0.50, 0.80, 0.95):
        print(
            f"  Netflix cubic curve 100*(1-x^3) at x={ov:.0%}: score threshold = {netflix_cubic_threshold(ov):.1f}"
        )

    print("\n== 4. Envoy Overload Manager & Stripe WorkerUtilizationLoadShedder")
    t_idle = envoy_scaled_timer(600.0, 2.0, 0.92, 0.85, 0.95)
    print(f"  Envoy reduce_timeouts (600s->2s, 85%..95%) at 92% heap = {t_idle:.1f} s")
    grad, buckets = envoy_reset_stream_buckets(0.85, 0.95, 20, 8)
    print(f"  Envoy reset_high_memory_stream gradation = {grad * 100:.2f}% per bucket:")
    for step, p_th, b_idx, lbl in buckets[:4]:
        print(f"    step {step}: heap >= {p_th * 100:.2f}% -> bucket {b_idx} ({lbl})")
    resting, t0, t50, t100 = stripe_shed_ramp()
    print(
        f"  Stripe WorkerUtilizationLoadShedder: resting={resting:.3f}, "
        f"first drop at {t0:.0f}s, 50% at {t50:.0f}s, 100% at {t100:.0f}s"
    )

    print(
        "\n== 5. CPU cost of shedding itself across layers (c_proc = 2.0 ms nominal = 1,000 req/s)"
    )
    layers = [
        ("App middleware (alpha=0.20, 400 us)", 0.20),
        ("Proxy HTTP header/RST (alpha=0.025, 50 us)", 0.025),
        ("Kernel/TCP/eBPF drop (alpha=0.0025, 5 us)", 0.0025),
        ("us-scale RAM RPC (alpha=0.50, 10 us / 20 us)", 0.50),
    ]
    mults = [1, 2, 3, 5, 10, 20, 40]
    for name, alpha in layers:
        vals = [round(goodput_with_shed_cost(m, alpha) * 1000) for m in mults]
        print(
            f"  {name:46s}: M_max={max_inbound_multiple(alpha):5.1f}x, goodput@{mults}={vals}"
        )
    print(
        f"  Proxy HTTP header/RST at M=6x: goodput={round(goodput_with_shed_cost(6, 0.025) * 1000)} req/s"
    )
    print(
        f"  Client adaptive throttling floor for alpha=0.50: "
        f"K=2.0 -> {client_throttled_goodput_floor(0.50, 2.0) * 100:.1f}%, "
        f"K=1.1 -> {client_throttled_goodput_floor(0.50, 1.1) * 100:.1f}%"
    )

    ok_dist = [120 + i * 2 for i in range(60)] + [240 + i * 18 for i in range(40)]
    ok_p50 = ok_dist[len(ok_dist) // 2]
    mix_p50 = polluted_percentile(0.60, 1.0, ok_dist, q=0.50)
    print(
        f"  Latency metric pollution at 60% shed (1 ms 503): real ok p50={ok_p50} ms, mixed p50={mix_p50:.0f} ms"
    )


if __name__ == "__main__":
    main()
