#!/usr/bin/env python3
"""CTL-07 retry budgets, client adaptive throttling, and deadline propagation.

Standard library only. Run: python3 calc/07.py
Every computed number cited in book/07-retry-budget-deadline.md and figures/07-*
is printed by main(). Parameters marked "illustrative" are example values chosen
to demonstrate the formulas from cited primary sources.
"""

import heapq
import math
import random


# ---------------------------------------------------------------------------
# 1. Multi-layer retry amplification vs retry budgets
# ---------------------------------------------------------------------------
def worst_case_layered_attempts(attempts_per_layer, layers):
    """Worst-case attempts at the bottom layer when k layers retry independently.

    Source: Google SRE Book Ch. 22 (4 attempts x 3 layers = 4^3 = 64) and
    AWS Builders' Library 'Timeouts, retries, and backoff with jitter'
    (3 tries x 5 layers = 3^5 = 243).
    """
    return attempts_per_layer**layers


def expected_layered_attempts(p_fail, retries_per_layer, layers, budget_per_layer=None):
    """Expected attempts at bottom layer when each bottom attempt fails with p_fail.

    For a single layer with r retries, expected attempts per incoming call is
    S(p) = 1 + p + ... + p^r (capped at 1 + b if a per-layer retry budget b applies),
    and effective failure probability passed up to the caller is p_up.
    """
    mult = 1.0
    p_cur = p_fail
    for _ in range(layers):
        raw_tries = sum(p_cur**i for i in range(retries_per_layer + 1))
        if budget_per_layer is None:
            tries = raw_tries
            p_next = p_cur ** (retries_per_layer + 1)
        else:
            max_tries = 1.0 + budget_per_layer
            if raw_tries <= max_tries:
                tries = raw_tries
                p_next = p_cur ** (retries_per_layer + 1)
            else:
                tries = max_tries
                extra_allowed = budget_per_layer
                extra_needed = raw_tries - 1.0
                scale = extra_allowed / extra_needed
                p_next = p_cur * ((1.0 - scale) + scale * (p_cur**retries_per_layer))
        mult *= tries
        p_cur = p_next
    return mult, p_cur


def open_loop_backoff_wave(lam=1000.0, delays=(1, 2, 4), horizon=10):
    """Open-loop server load (req/s) under 100% errors with exponential backoff.

    New requests arrive continuously at `lam` req/s starting at t = 0; every attempt
    fails immediately and schedules retries after incremental `delays` (1s, 2s, 4s ->
    cumulative offsets 1s, 3s, 7s). Backoff delays amplification in time but still
    reaches (r + 1) * lam steady-state load once t >= sum(delays).
    """
    offsets = [0]
    acc = 0
    for d in delays:
        acc += d
        offsets.append(acc)
    series = []
    for t in range(horizon):
        active_streams = sum(1 for off in offsets if t >= off)
        series.append((t, lam * active_streams))
    return offsets, series


# ---------------------------------------------------------------------------
# 2. Token bucket retry budgets (gRPC A6, AWS SDK v2.1, small-client lag)
# ---------------------------------------------------------------------------
def grpc_a6_breakeven(token_ratio=0.1, max_tokens=10.0):
    """gRFC A6 retryThrottling breakeven failure rate and drain count.

    Source: gRFC A6 (Eisen & Gribkoff). Each failed RPC decrements token_count by 1,
    each successful RPC increments by tokenRatio; retries/hedges stop when
    token_count <= maxTokens / 2.
    Drift = (1 - f) * tokenRatio - f * 1 = 0  =>  f* = tokenRatio / (1 + tokenRatio).
    """
    f_star = token_ratio / (1.0 + token_ratio)
    failures_to_trip = math.ceil(max_tokens / 2.0)
    return f_star, failures_to_trip


def aws_sdk_quota_breakeven(retry_cost, max_attempts=3, capacity=500):
    """AWS SDK v2.1 (Nov 2026 default) retry quota breakeven per-attempt failure rate.

    Source: AWS SDKs and Tools Reference Guide 'Retry behavior' (2026):
      - capacity = 500 tokens
      - transient retry deducts 14 tokens; throttling retry deducts 5 tokens
      - success on 1st try restores +1 token
      - success on a retry restores ONLY the last retry's cost (earlier failed retries
        in the same logical request are NOT refunded).
    For max_attempts = 3 and per-attempt failure rate p:
      E[delta] = (1 - p) - c * p^2 * (1 - p) - 2 * c * p^3
               = (1 - p) - c * p^2 * (1 + p) = 0.
    """
    lo, hi = 0.0, 1.0
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        drift = (1.0 - mid) - retry_cost * (mid**2) * (1.0 + mid)
        if drift > 0:
            lo = mid
        else:
            hi = mid
    p_attempt = 0.5 * (lo + hi)
    loss_per_full_fail = retry_cost * (max_attempts - 1)
    retries_before_empty = capacity // retry_cost
    reqs_to_deplete_100pct = math.ceil(capacity / loss_per_full_fail)
    return p_attempt, retries_before_empty, reqs_to_deplete_100pct


def small_client_fleet_drain(
    total_rps=1000.0,
    client_counts=(10, 100, 1000),
    bucket_capacity=500,
    retry_cost=14,
    retries=2,
):
    """Time to drain per-client token buckets under 100% failure as fleet splits.

    Source: Mechanism from Marc Brooker 'Fixing retries with token buckets and
    circuit breakers' (2022), instantiated with AWS SDK v2.1 quota parameters
    (illustrative total fleet traffic 1,000 req/s).
    """
    rows = []
    loss_per_req = retry_cost * retries
    retries_per_client = bucket_capacity // retry_cost
    for m in client_counts:
        rps_per_client = total_rps / m
        drain_sec = bucket_capacity / (rps_per_client * loss_per_req)
        fleet_retries = m * retries_per_client
        rows.append((m, rps_per_client, drain_sec, fleet_retries))
    return rows


# ---------------------------------------------------------------------------
# 3. Backoff & jitter: Brooker OCC simulator + synchronized burst density
# ---------------------------------------------------------------------------
def brooker_occ_simulation(
    client_counts=(10, 20, 50, 100),
    trials=100,
    seed=42,
    base=5.0,
    cap=2000.0,
    net_mean=10.0,
    net_sd=2.0,
):
    """Port of AWS Architecture Blog OCC backoff simulator (Brooker 2015).

    Source: github.com/aws-samples/aws-arch-backoff-simulator/blob/master/src/backoff_simulator.py
    Parameters match setup_sim(): Net(10, 2), base=5 ms, cap=2000 ms, 100 trials.
    """
    rng = random.Random(seed)

    def net_delay():
        return abs(rng.normalvariate(net_mean, net_sd))

    def make_backoff(kind):
        state = {"sleep": base}

        def fn(attempt):
            v = min(cap, (2**attempt) * base)
            if kind == "None":
                return 0.0
            if kind == "Exponential":
                return v
            if kind == "EqualJitter":
                return 0.5 * v + rng.uniform(0.0, 0.5 * v)
            if kind == "FullJitter":
                return rng.uniform(0.0, v)
            if kind == "Decorr":
                state["sleep"] = min(cap, rng.uniform(base, state["sleep"] * 3.0))
                return state["sleep"]
            raise ValueError(kind)

        return fn

    kinds = ("None", "Exponential", "EqualJitter", "FullJitter", "Decorr")
    results = {k: [] for k in kinds}
    for n_clients in client_counts:
        for kind in kinds:
            total_calls = 0
            total_time = 0.0
            for _ in range(trials):
                version = 0
                calls = 0
                q = []
                seq = 0
                clients = [
                    {"attempt": 0, "bo": make_backoff(kind)} for _ in range(n_clients)
                ]
                for cid in range(n_clients):
                    seq += 1
                    heapq.heappush(q, (net_delay(), seq, "read", cid, None))
                tm = 0.0
                while q:
                    tm, _, ev, cid, payload = heapq.heappop(q)
                    if ev == "read":
                        seq += 1
                        heapq.heappush(
                            q, (tm + net_delay(), seq, "read_rsp", cid, version)
                        )
                    elif ev == "read_rsp":
                        seq += 1
                        heapq.heappush(
                            q, (tm + net_delay(), seq, "write", cid, payload)
                        )
                    elif ev == "write":
                        calls += 1
                        ok = payload == version
                        if ok:
                            version += 1
                        seq += 1
                        heapq.heappush(q, (tm + net_delay(), seq, "write_rsp", cid, ok))
                    elif ev == "write_rsp":
                        if not payload:
                            c = clients[cid]
                            c["attempt"] += 1
                            wait = c["bo"](c["attempt"])
                            seq += 1
                            heapq.heappush(
                                q, (tm + net_delay() + wait, seq, "read", cid, None)
                            )
                total_calls += calls
                total_time += tm
            results[kind].append(
                (n_clients, round(total_calls / trials), round(total_time / trials))
            )
    return results


def synchronized_burst_bins(
    n_clients=1000, base_ms=50.0, cap_ms=20000.0, bin_ms=10.0, n_bins=6, seed=7
):
    """10 ms arrival histogram when 1,000 clients fail simultaneously at t = 0.

    Compares first-retry arrival spikes across Exponential (no jitter), gRPC +-20%
    jitter ([40, 60] ms), Equal Jitter ([25, 50] ms), and Full Jitter ([0, 50] ms).
    Source scenario: AWS SDK Retry behavior guide ('1,000 clients all receive a 503
    at the same moment; Full jitter distributes their first retries uniformly across
    a 50 ms window').
    """
    rng = random.Random(seed)
    v = min(cap_ms, base_ms)
    modes = ("Exponential", "gRPC_pm20", "EqualJitter", "FullJitter")
    out = {}
    for mode in modes:
        hist = [0] * n_bins
        for _ in range(n_clients):
            if mode == "Exponential":
                d = v  # exactly 50 ms -> falls in bin 5 ([50, 60) ms)
            elif mode == "gRPC_pm20":
                d = v * rng.uniform(0.8, 1.2)
            elif mode == "EqualJitter":
                d = 0.5 * v + rng.uniform(0.0, 0.5 * v)
            elif mode == "FullJitter":
                d = rng.uniform(0.0, v)
            b = min(n_bins - 1, int(d // bin_ms))
            hist[b] += 1
        peak_bin = max(hist)
        peak_rps = peak_bin / (bin_ms / 1000.0)
        out[mode] = (peak_bin, peak_rps, hist)
    return out


# ---------------------------------------------------------------------------
# 4. Google SRE client-side adaptive throttling & AWS CUBIC rate limiter
# ---------------------------------------------------------------------------
def sre_adaptive_drop_prob(requests, accepts, k=2.0):
    """Google SRE Book Ch. 21 client request rejection probability.

    Source: Google SRE Book Ch. 21 'Client-Side Throttling':
      p_drop = max(0, (requests - K * accepts) / (requests + 1))
    """
    return max(0.0, (requests - k * accepts) / (requests + 1.0))


def sre_adaptive_steady_state(
    app_rps_values, backend_accept_rps=300.0, window_sec=120.0, k=2.0
):
    """Steady-state local drop %, network RPS sent, and backend reject RPS."""
    rows = []
    for rps in app_rps_values:
        reqs = rps * window_sec
        accs = min(reqs, backend_accept_rps * window_sec)
        p_drop = sre_adaptive_drop_prob(reqs, accs, k=k)
        sent_rps = rps * (1.0 - p_drop)
        accepted_rps = min(sent_rps, backend_accept_rps)
        backend_rej_rps = max(0.0, sent_rps - accepted_rps)
        rows.append((rps, p_drop, sent_rps, accepted_rps, backend_rej_rps))
    return rows


def botocore_cubic_trajectory(
    w_max=100.0, dts=(0.0, 1.0, 2.0, 3.0, 4.22, 5.0), scale_constant=0.4, beta=0.7
):
    """AWS SDK adaptive mode CubicCalculator trajectory after a throttle event.

    Source: github.com/boto/botocore/blob/develop/botocore/retries/throttling.py
    """
    throttled_rate = w_max * beta
    k_zero = ((w_max * (1.0 - beta)) / scale_constant) ** (1.0 / 3.0)
    pts = [(dt, scale_constant * ((dt - k_zero) ** 3) + w_max) for dt in dts]
    return throttled_rate, k_zero, pts


# ---------------------------------------------------------------------------
# 5. Deadline mismatch, bimodal thread starvation, and 3-hop wasted CPU
# ---------------------------------------------------------------------------
def sre_bimodal_threads(
    total_qps=1000.0, threads=1000, normal_ms=100.0, bad_frac=0.05, deadline_s=100.0
):
    """Google SRE Book Ch. 22 'Bimodal latency' thread-pool exhaustion calculation."""
    good_threads = total_qps * (1.0 - bad_frac) * (normal_ms / 1000.0)
    bad_threads = total_qps * bad_frac * deadline_s
    demanded = good_threads + bad_threads
    if demanded <= threads:
        handled_frac = 1.0 - bad_frac
        err_rate = bad_frac
    else:
        handled_frac = threads / demanded
        err_rate = 1.0 - handled_frac
    return good_threads, bad_threads, demanded, handled_frac, err_rate


def sre_deadline_chain_example():
    """Google SRE Book Ch. 22 'Deadline propagation' numerical examples."""
    b_rem = 30 - 7
    c_rem = b_rem - 4
    prop_c = 10 - 8
    arrival_at_c_worker = 8 + 5
    hardcoded_spare = 20 - 5
    hardcoded_end = 8 + 20
    return b_rem, c_rem, prop_c, arrival_at_c_worker, hardcoded_spare, hardcoded_end


def wasted_work_mismatch_sim(
    n_reqs=50000,
    t_edge_ms=1000.0,
    t_hop_static_ms=1000.0,
    b_elapsed_mean_ms=550.0,
    c_queue_mean_ms=320.0,
    c_exec_mean_ms=240.0,
    transit_margin_ms=20.0,
    seed=11,
):
    """3-hop chain A -> B -> C under contention: static 1s timeouts vs deadline propagation.

    Illustrative scenario combining Google SRE Book Ch. 22 (C dequeues after upstream
    deadline expired), AWS Builders' Library (dequeue TTL check), and Grab Engineering
    (naive uniform 1,000 ms timeout per hop):
      - Edge A sets overall deadline T_A = 1,000 ms.
      - B spends t_B ~ Gamma(k=4, mean=550 ms) before calling C; hop transit margin = 20 ms.
      - At C, requests wait w_C ~ Exp(mean=320 ms) in C's worker queue, then need
        s_C ~ Gamma(k=3, mean=240 ms) of execution CPU.
    Four policies at B -> C:
      1) static_1s: B calls C with hardcoded 1,000 ms timeout (no propagation). C drops on
         dequeue only if w_C >= 1,000 ms; otherwise C executes min(s_C, 1,000 - w_C).
      2) prop_dequeue: B propagates rem = 1,000 - t_B - 20. When C dequeues after w_C, if
         rem - w_C <= 0, C drops the expired request before spending execution CPU!
         (Matches Google SRE Ch. 22 & Yanacek dequeue TTL check.)
      3) prop_cooperative: prop_dequeue + C periodically checks ctx.Done() during execution,
         aborting execution as soon as elapsed hits `rem - w_C`.
      4) prop_budget_floor: prop_cooperative + C fast-fails on dequeue if remaining budget
         `rem - w_C < 100 ms` (known minimum viable execution floor, e.g. 5th-percentile s_C).
    A request contributes to goodput iff t_B + 20 + w_C + s_C <= 1,000 ms (and is not dropped).
    """
    rng = random.Random(seed)
    samples = []
    for _ in range(n_reqs):
        tb = rng.gammavariate(4.0, b_elapsed_mean_ms / 4.0)
        wc = rng.expovariate(1.0 / c_queue_mean_ms)
        sc = rng.gammavariate(3.0, c_exec_mean_ms / 3.0)
        samples.append((tb, wc, sc))

    modes = ("static_1s", "prop_dequeue", "prop_cooperative", "prop_budget_floor")
    out = {}
    for mode in modes:
        c_cpu_total = 0.0
        c_cpu_wasted = 0.0
        good_count = 0
        c_exec_started = 0
        for tb, wc, sc in samples:
            rem = t_edge_ms - tb - transit_margin_ms
            if mode == "static_1s":
                if tb >= t_hop_static_ms:
                    continue
                if wc >= t_hop_static_ms:
                    continue
                c_exec_started += 1
                ran = min(sc, t_hop_static_ms - wc)
                ok = (tb + transit_margin_ms + wc + sc) <= t_edge_ms
            elif mode == "prop_dequeue":
                if rem <= 0 or wc >= rem:
                    continue
                c_exec_started += 1
                ran = sc  # starts work without mid-execution ctx.Done() check
                ok = (wc + sc) <= rem
            elif mode == "prop_cooperative":
                if rem <= 0 or wc >= rem:
                    continue
                c_exec_started += 1
                ran = min(sc, rem - wc)
                ok = (wc + sc) <= rem
            elif mode == "prop_budget_floor":
                if rem <= 0 or (rem - wc) < 100.0:
                    continue
                c_exec_started += 1
                ran = min(sc, rem - wc)
                ok = (wc + sc) <= rem
            c_cpu_total += ran
            if ok:
                good_count += 1
            else:
                c_cpu_wasted += ran
        wasted_pct = (c_cpu_wasted / c_cpu_total * 100.0) if c_cpu_total else 0.0
        out[mode] = {
            "good_pct": good_count / n_reqs * 100.0,
            "c_started_pct": c_exec_started / n_reqs * 100.0,
            "c_cpu_mean_ms": c_cpu_total / n_reqs,
            "c_wasted_mean_ms": c_cpu_wasted / n_reqs,
            "c_wasted_pct": wasted_pct,
        }
    return out


# ---------------------------------------------------------------------------
# 6. Hedged requests: tail-latency quantiles, fan-out math, and M/M/1 crossover
# ---------------------------------------------------------------------------
def fanout_slow_prob(p_leaf_slow, num_leaves):
    """P(max of m independent leaves exceeds threshold) = 1 - (1 - p)^m.

    Source: Dean & Barroso 'The Tail at Scale' (CACM 2013).
    """
    return 1.0 - ((1.0 - p_leaf_slow) ** num_leaves)


def pareto_latency_quantiles(xm_ms=5.0, alpha=1.5):
    """Shifted-minimum Pareto latency T >= xm_ms with survival S(t) = (xm / t)^alpha."""

    def q(prob):
        return xm_ms / ((1.0 - prob) ** (1.0 / alpha))

    def s(t_ms):
        if t_ms <= xm_ms:
            return 1.0
        return (xm_ms / t_ms) ** alpha

    return q, s


def hedged_quantile(target_prob, delay_ms, xm_ms=5.0, alpha=1.5):
    """Exact quantile of min(T_1, delay_ms + T_2) for two independent Pareto replicas."""
    _, s = pareto_latency_quantiles(xm_ms, alpha)
    target_surv = 1.0 - target_prob
    extra_load = s(delay_ms)

    def s_hedged(t_ms):
        if t_ms <= delay_ms:
            return s(t_ms)
        return s(t_ms) * s(t_ms - delay_ms)

    lo, hi = xm_ms, 100000.0
    for _ in range(100):
        mid = 0.5 * (lo + hi)
        if s_hedged(mid) > target_surv:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi), extra_load


def mm1_hedging_crossover(extra_budget=0.05, target_q=0.99):
    """Exact utilization rho* above which M/M/1 rolling-quantile hedging worsens latency.

    In M/M/1 (service rate mu), unhedged quantile q is:
      t_unhedged = -ln(1 - q) / (mu * (1 - rho))
    When hedging after rolling quantile (1 - b) adds fraction b of extra work without
    aborting in-flight service (rho_eff = (1 + b) * rho, delay d = -ln(b) / rate_eff):
      For 1 - q < b, S_hedged(t) = exp(-rate_eff * t) * exp(-rate_eff * (t - d)) = 1 - q
      => t_hedged = (-ln(1 - q) + -ln(b)) / (2 * mu * (1 - (1 + b) * rho)).
    Setting t_hedged = t_unhedged yields a closed-form utilization threshold rho* independent of mu!
    """
    a = -math.log(1.0 - target_q)
    c = 0.5 * (a - math.log(extra_budget))
    # a / (1 - rho) = c / (1 - (1 + b)*rho) => a - a*(1+b)*rho = c - c*rho
    rho_star = (a - c) / (a * (1.0 + extra_budget) - c)
    return rho_star


def mm1_hedging_table(rhos=(0.50, 0.70, 0.78, 0.85, 0.90, 0.96), mu=1000.0, b=0.05):
    """Compare M/M/1 unhedged vs rolling-p95 hedged (+5% load) vs static-delay unbudgeted."""
    d_static_sec = -math.log(b) / (mu * (1.0 - 0.50))  # 5.99 ms calibrated at rho=0.50
    rows = []
    for rho0 in rhos:
        p99_u = -math.log(0.01) / (mu * (1.0 - rho0)) * 1000.0
        p999_u = -math.log(0.001) / (mu * (1.0 - rho0)) * 1000.0
        rho_roll = rho0 * (1.0 + b)
        if rho_roll >= 1.0:
            p99_roll, p999_roll = None, None
        else:
            rate_r = mu * (1.0 - rho_roll)
            p99_roll = (-math.log(0.01) - math.log(b)) / (2.0 * rate_r) * 1000.0
            p999_roll = (-math.log(0.001) - math.log(b)) / (2.0 * rate_r) * 1000.0

        # Static delay without budget: fixed point rho_s = rho0 * (1 + exp(-mu*(1-rho_s)*d_static))
        rs = rho0
        ok_s = True
        for _ in range(5000):
            if rs >= 1.0:
                ok_s = False
                break
            nxt = rho0 * (1.0 + math.exp(-mu * (1.0 - rs) * d_static_sec))
            if abs(nxt - rs) < 1e-10:
                rs = nxt
                break
            rs = nxt
        if rs >= 1.0:
            ok_s = False
        if not ok_s:
            static_res = None
        else:
            rate_s = mu * (1.0 - rs)
            p99_s = (-math.log(0.01) + rate_s * d_static_sec) / (2.0 * rate_s) * 1000.0
            static_res = (rs, (rs / rho0 - 1.0) * 100.0, p99_s)
        rows.append((rho0, p99_u, p999_u, rho_roll, p99_roll, p999_roll, static_res))
    return d_static_sec * 1000.0, rows


def minutes_between(t0, t1):
    """Minutes between two HH:MM timestamps on the same day."""
    h0, m0 = map(int, t0.split(":"))
    h1, m1 = map(int, t1.split(":"))
    return (h1 * 60 + m1) - (h0 * 60 + m0)


def main():
    print("== 1. Multi-layer retry amplification vs budgets")
    for k in range(1, 6):
        w4 = worst_case_layered_attempts(4, k)
        w3 = worst_case_layered_attempts(3, k)
        b_each, _ = expected_layered_attempts(1.0, 3, k, budget_per_layer=0.10)
        print(
            f"layers={k}: (3 retries -> 4^k)={w4:4d}x, (3 tries -> 3^k)={w3:3d}x, "
            f"10% budget each layer={b_each:.3f}x, single-layer 10% budget=1.10x"
        )
    for p in (0.01, 0.05, 0.20, 0.50, 1.00):
        m_unb, p_top = expected_layered_attempts(p, 3, 3, budget_per_layer=None)
        m_bud, _ = expected_layered_attempts(p, 3, 3, budget_per_layer=0.10)
        print(
            f"3 layers, r=3, bottom p_fail={p * 100:5.1f}%: "
            f"unbudgeted={m_unb:6.2f}x (top fail {p_top * 100:.3f}%), "
            f"10%-per-layer={m_bud:.3f}x"
        )
    offsets, wave = open_loop_backoff_wave(lam=1000.0, delays=(1, 2, 4), horizon=10)
    print("Open-loop 100% failure with 1s->2s->4s backoff offsets:", offsets)
    print("  t -> req/s:", [(t, int(r)) for t, r in wave])

    print(
        "\n== 2. Token bucket retry budgets (gRPC A6, AWS SDK v2.1, small-client fleet)"
    )
    f_grpc, n_grpc = grpc_a6_breakeven(0.1, 10.0)
    print(
        f"gRPC A6 (maxTokens=10, tokenRatio=0.1): breakeven={f_grpc * 100:.1f}%, trips after {n_grpc} consecutive failures"
    )
    for label, cost in (("transient (cost=14)", 14), ("throttling (cost=5)", 5)):
        p_att, r_emp, req_dep = aws_sdk_quota_breakeven(
            cost, max_attempts=3, capacity=500
        )
        print(
            f"AWS SDK v2.1 {label}: per-attempt fail breakeven={p_att * 100:.1f}%, "
            f"max retries in full bucket={r_emp}, 100%-fail logical requests to deplete={req_dep}"
        )
    for m, rps_c, dt, tot_ret in small_client_fleet_drain():
        print(
            f"Fleet 1,000 req/s across {m:4d} clients ({rps_c:5.1f} req/s each): "
            f"bucket drains in {dt:5.2f} s, burst retries before empty={tot_ret:,d}"
        )

    print("\n== 3. Backoff & jitter: Brooker OCC simulator + 1,000-client spike")
    occ = brooker_occ_simulation()
    for kind, rows in occ.items():
        summary = ", ".join(f"N={n}: {calls} calls/{tm} ms" for n, calls, tm in rows)
        print(f"  {kind:12s} -> {summary}")
    c100_exp = occ["Exponential"][-1][1]
    c100_full = occ["FullJitter"][-1][1]
    print(
        f"  N=100 FullJitter vs Exponential call reduction: "
        f"{c100_exp} -> {c100_full} ({(1 - c100_full / c100_exp) * 100:.1f}% fewer calls)"
    )
    burst = synchronized_burst_bins()
    for mode, (pk, pk_rps, hist) in burst.items():
        print(
            f"  1,000-client 50ms spike [{mode:12s}]: peak 10ms bin={pk:4d} calls "
            f"({pk_rps:8.0f} req/s), 10ms bins [0..60ms]={hist}"
        )

    print("\n== 4. Google SRE client-side adaptive throttling & AWS CUBIC")
    for k in (2.0, 1.1):
        print(f"  Multiplier K={k} (backend accepts 300 req/s, 120s window):")
        for rps, p_d, sent, acc, rej in sre_adaptive_steady_state(
            (200, 300, 600, 1000, 3000), backend_accept_rps=300.0, k=k
        ):
            print(
                f"    app={rps:4d} req/s -> p_drop={p_d * 100:5.1f}%, "
                f"sent={sent:5.1f} req/s, accepted={acc:5.1f}, backend_rejected={rej:5.1f}"
            )
    th_rate, k_zero, cubic_pts = botocore_cubic_trajectory()
    print(
        f"  AWS CUBIC (w_max=100 req/s, beta=0.7, C=0.4): immediate drop={th_rate:.1f} req/s, "
        f"inflection k={k_zero:.2f} s"
    )
    print("    trajectory:", [(dt, round(r, 1)) for dt, r in cubic_pts])

    print("\n== 5. Deadline mismatch, bimodal thread starvation, and 3-hop wasted CPU")
    b_rem, c_rem, prop_c, arr_c, spare_c, end_c = sre_deadline_chain_example()
    print(
        f"  SRE Ch.22 chain 1 (30s): B gets {b_rem}s, C gets {c_rem}s; "
        f"chain 2 (10s): prop C={prop_c}s, hardcoded C starts at {arr_c}s "
        f"(thinks {spare_c}s left, ends up to {end_c}s = {end_c - 10}s late)"
    )
    for dl in (100.0, 1.0):
        gt, bt, dem, hf, er = sre_bimodal_threads(deadline_s=dl)
        print(
            f"  SRE Ch.22 bimodal (deadline={dl:5.1f}s): good_threads={gt:.0f}, "
            f"bad_threads={bt:.0f}, demanded={dem:.0f}, handled={hf * 100:.1f}%, error={er * 100:.1f}%"
        )
    mismatch = wasted_work_mismatch_sim()
    for mode, st in mismatch.items():
        print(
            f"  3-hop [{mode:17s}]: goodput={st['good_pct']:5.1f}%, "
            f"C started={st['c_started_pct']:5.1f}%, "
            f"C total CPU={st['c_cpu_mean_ms']:5.1f} ms/req, "
            f"C wasted CPU={st['c_wasted_mean_ms']:5.1f} ms/req ({st['c_wasted_pct']:5.1f}%)"
        )

    print("\n== 6. Hedged requests: fan-out, Pareto tail reduction, M/M/1 crossover")
    print(
        f"  Dean & Barroso fan-out: p=1%, m=100 -> {fanout_slow_prob(0.01, 100) * 100:.1f}%"
    )
    print(
        f"  Dean & Barroso fan-out: p=0.01%, m=2000 -> {fanout_slow_prob(0.0001, 2000) * 100:.1f}%"
    )
    print(
        f"  BigTable 1,000 keys: 1,800 ms -> 74 ms ({1800 / 74:.1f}x faster, {(1 - 74 / 1800) * 100:.1f}% cut) at +2% load"
    )
    q_fn, _ = pareto_latency_quantiles()
    p50_0, p95_0, p99_0, p999_0 = q_fn(0.50), q_fn(0.95), q_fn(0.99), q_fn(0.999)
    print(
        f"  Unhedged Pareto (xm=5 ms, alpha=1.5): "
        f"p50={p50_0:.1f} ms, p95={p95_0:.1f} ms, p99={p99_0:.1f} ms, p99.9={p999_0:.1f} ms"
    )
    for label, d_ms in (
        ("hedge at p99 (107.7 ms)", p99_0),
        ("hedge at p95 (36.8 ms)", p95_0),
        ("hedge at p50 (7.9 ms)", p50_0),
        ("immediate clone (0 ms)", 0.0),
    ):
        hp95, extra = hedged_quantile(0.95, d_ms)
        hp99, _ = hedged_quantile(0.99, d_ms)
        hp999, _ = hedged_quantile(0.999, d_ms)
        print(
            f"    {label:25s}: extra_load=+{extra * 100:5.1f}%, "
            f"p95={hp95:5.1f} ms, p99={hp99:5.1f} ms, p99.9={hp999:5.1f} ms"
        )
    rho_p99 = mm1_hedging_crossover(0.05, 0.99)
    rho_p999 = mm1_hedging_crossover(0.05, 0.999)
    print(
        f"  M/M/1 +5% rolling-p95 hedging crossover (no in-flight abort): "
        f"p99 worsens above rho*={rho_p99 * 100:.1f}%, p99.9 worsens above rho*={rho_p999 * 100:.1f}%"
    )
    d_stat, h_rows = mm1_hedging_table()
    print(f"  M/M/1 table (mu=1,000 req/s, static delay d={d_stat:.2f} ms):")
    for rho0, p99_u, p999_u, rho_r, p99_r, p999_r, st_res in h_rows:
        r_str = (
            "RUNAWAY (rho>=1)"
            if p99_r is None
            else f"rho={rho_r:.3f}, p99={p99_r:5.1f} ms, p99.9={p999_r:5.1f} ms"
        )
        s_str = (
            "RUNAWAY (rho>=1)"
            if st_res is None
            else f"rho={st_res[0]:.3f} (+{st_res[1]:.1f}%), p99={st_res[2]:5.1f} ms"
        )
        print(
            f"    rho0={rho0:.2f}: unhedged p99={p99_u:5.1f} / p99.9={p999_u:5.1f} ms | rolling-p95: {r_str} | static-unbudgeted: {s_str}"
        )

    print("\n== 7. Public incident timeline checks")
    print(
        f"  Cloudflare 2025-09-12 impact 17:57 -> 19:12 UTC = "
        f"{minutes_between('17:57', '19:12')} min (1 h 15 min); "
        f"deploy 16:32 -> impact 17:57 = {minutes_between('16:32', '17:57')} min"
    )
    print(
        f"  DoorDash 2022-05-12 alert 15:57 -> resolved 19:30 = "
        f"{minutes_between('15:57', '19:30')} min (3 h 33 min; postmortem summary 'three and a half hours')"
    )


if __name__ == "__main__":
    main()
