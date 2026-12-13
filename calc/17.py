#!/usr/bin/env python3
"""CTL-17 power capping control loops: every number used in the text and figures.

Standard library only. Run: python3 calc/17.py
Parameters marked "illustrative" are assumptions of this chapter, not measured data.
Published numbers are quoted from: Fan et al. ISCA 2007 (Table 2), Wu et al. ISCA 2016
(Dynamo), Sakalkar et al. ASPLOS 2020, Li et al. OSDI 2020 (Thunderbolt), Zhang et al.
ISCA 2021 (Flex), Kumbhare et al. ATC 2021, Li et al. HPCA 2019 (CapMaestro).
"""

import math
import random
from collections import Counter


def pct(x, nd=1):
    return round(100.0 * x, nd)


def osr(u):
    """Oversubscription ratio from peak power utilization: OSR = 1/U - 1.

    Sakalkar et al. ASPLOS 2020, Eq. (1)-(3). U is the maximum power utilization
    (actual power / theoretical peak of all deployed equipment) of whatever load
    must never be shed: total load, cluster load, or production-only load.
    """
    return 1.0 / u - 1.0


def fan_interval_check():
    """Fan et al. ISCA 2007 Table 2: intervals per month x mean interval ~ capping time.

    1% of a 30-day month is 432 min, 2% is 864 min.
    Rows: (workload, capping share, intervals per month, mean interval min).
    """
    rows = [
        ("Mapreduce", 0.01, 21.0, 20.5),
        ("Mapreduce", 0.02, 38.8, 22.2),
        ("Mix", 0.01, 12.2, 35.3),
        ("Mix", 0.02, 23.1, 37.3),
        ("Real DC", 0.01, 9.0, 47.9),
        ("Real DC", 0.02, 12.5, 69.3),
    ]
    month_min = 30 * 24 * 60
    return [(w, s, n * m, s * month_min) for w, s, n, m in rows]


def norm_sf(z):
    """Upper tail of the standard normal."""
    return 0.5 * math.erfc(z / math.sqrt(2))


def capping_time(r, mu=0.70, sd=0.05, thr=0.98):
    """Share of time a capping controller is active at oversubscription ratio r (illustrative).

    Power utilization U (relative to theoretical peak of deployed equipment) ~ N(mu, sd).
    Protected limit in the same units is 1/(1+r); capping starts at thr x limit
    (98% as in Thunderbolt). Returns (limit, trigger, share of time).
    """
    limit = 1.0 / (1.0 + r)
    trig = thr * limit
    return limit, trig, norm_sf((trig - mu) / sd)


def threshold_by_level():
    """Highest safe capping threshold = 1 - worst-case (p99) power rise within the loop time.

    p99 power variation by window, Dynamo ISCA 2016 Fig. 5 (normalized to peak-hour
    average power; used here as an approximation of the margin below the limit).
    """
    var = {
        "Rack": {3: 0.128, 30: 0.266, 60: 0.316},
        "RPP": {3: 0.034, 30: 0.111, 60: 0.133},
        "SB": {3: 0.015, 30: 0.034, 60: 0.039},
        "MSB": {3: 0.014, 30: 0.029, 60: 0.033},
    }
    return {lv: {w: 1 - v for w, v in d.items()} for lv, d in var.items()}


def loop_budgets():
    """End-to-end controller latency vs. what the protected device tolerates (published).

    (system, end-to-end seconds, tolerance seconds, what is protected)
    Dynamo: 10 s design target vs MSB 5% overdraw tripping in as little as 120 s.
    Thunderbolt: 5 s budget (1-2 s typical); no tolerance used, threshold at 98%.
    Sakalkar MVPP: 4 s budget (< 2 s average).
    Flex: 1.5 s data + 2 s action = 3.5 s (p99.9) vs 10 s UPS tolerance at 133%.
    CapMaestro: 8 s control period + 6 s node manager = 14 s vs 30 s (UL 489, 160%).
    """
    return [
        ("Dynamo", 10.0, 120.0),
        ("Flex", 1.5 + 2.0, 10.0),
        ("CapMaestro", 8.0 + 6.0, 30.0),
    ]


def perf_under_cap(x, dyn=0.5, fmin=0.5, mem=0.0):
    """Slowdown when a server sheds a fraction x of its power by DVFS (illustrative).

    Model: server power = other + CPU static + CPU dynamic, dynamic share at full
    frequency = dyn. Dynamic power ~ C V^2 f (kernel Energy Model doc); assuming V
    scales with f in the DVFS range, dynamic power ~ s^3 with s = f/f0.
    Shedding x of server power needs s^3 = 1 - x/dyn.
    Run time = (1-mem)/s + mem (mem = share of time not scaling with core clock).
    Returns (s, slowdown) or None if s would fall below fmin.
    """
    s3 = 1 - x / dyn
    if s3 <= 0:
        return None
    s = s3 ** (1 / 3)
    if s < fmin:
        return None
    t = (1 - mem) / s + mem
    return s, 1 - 1 / t


def max_shed(dyn=0.5, fmin=0.5):
    """Largest server power reduction DVFS alone can give: dyn x (1 - fmin^3)."""
    return dyn * (1 - fmin**3)


def jailing_fraction(r, idle=0.5):
    """Thunderbolt Eq. (4): J = 1 - g(1/(1+r)), g maps power utilization to CPU utilization.

    Illustrative linear power model: P/Ppeak = idle + (1 - idle) x cpu.
    """
    p = 1 / (1 + r)
    u = (p - idle) / (1 - idle)
    return 1 - u


def dynamo_examples():
    """Dynamo worked examples (Section III): server cap and punish-offender-first."""
    server_cap = 250 - 30
    parent_usage = 190 + 130
    cut = parent_usage - 300
    contractual = 190 - cut
    return server_cap, parent_usage, cut, contractual


def capmaestro_feed():
    """CapMaestro: 2N feeds at 40% of 30 A carry 12 A; one feed lost -> 24 A (80%).

    Loading each feed to 80% under capping means 160% after a feed loss.
    """
    return 0.4 * 30, 2 * 0.4 * 30, 2 * 0.8


def simulate(strategy, seconds=600, n=100, seed=7, trace=False):
    """Discrete 1 s simulation of a domain-level capping loop (illustrative parameters).

    Normalized to the protected limit (1.00). Non-sheddable power 0.55; sheddable demand
    0.48 spread over n machines, so uncapped power is 1.03. Meter delay 1 s.
    Controller (Thunderbolt-like): high threshold 0.98 -> each machine's cap x 0.01;
    low threshold 0.96 (active once triggered) -> cap x 0.75. Simplification: the low
    threshold stays active for the whole run; Thunderbolt drops it after 5 min without
    throttling, which does not change results within these 600 s.
    Unthrottle when below thresholds:
      "oneshot": every machine back to full at once;
      "random":  each machine gets a random 1-20 s timeout, refreshed while throttling.
    Returns counts of seconds above the limit, high-threshold triggers, mean power and
    mean shed fraction.
    """
    rng = random.Random(seed)
    base, shed = 0.55, 0.48
    cap = [1.0] * n
    timeout = [0] * n
    hist = []
    over = trig = 0
    low_active = False
    total = 0.0
    prev_above = False
    for t in range(seconds):
        p = base + shed * sum(cap) / n
        hist.append(p)
        total += p
        if p > 1.0:
            over += 1
        reading = hist[t - 1] if t > 0 else p
        if reading > 0.98:
            if not prev_above:
                trig += 1
            prev_above = True
            cap = [max(0.01, c * 0.01) for c in cap]
            low_active = True
            timeout = [rng.randint(1, 20) for _ in range(n)]
            continue
        prev_above = False
        if low_active and reading > 0.96:
            cap = [max(0.01, c * 0.75) for c in cap]
            timeout = [rng.randint(1, 20) for _ in range(n)]
            continue
        if strategy == "oneshot":
            cap = [1.0] * n
        else:
            for i in range(n):
                if timeout[i] > 0:
                    timeout[i] -= 1
                    if timeout[i] == 0:
                        cap[i] = 1.0
                else:
                    cap[i] = 1.0
    mean_p = total / seconds
    if trace:
        return hist
    return over, trig, mean_p


def main():
    print("== 1. Oversubscription ratio OSR = 1/U - 1 (Sakalkar ASPLOS 2020)")
    for u in (0.85, 0.80, 0.60, 0.507):
        print(f"  U = {u:.3f}: OSR = {pct(osr(u))}%")

    print(
        "\n== 2. Fan 2007 Table 2: intervals x mean length vs capping share of a 30-day month"
    )
    for w, s, prod, target in fan_interval_check():
        print(f"  {w:9s} {pct(s, 0):.0f}%: {prod:.1f} min vs {target:.0f} min")

    print(
        "\n== 3. Capping time vs OSR (illustrative: U ~ N(0.70, 0.05), trigger 98% of limit)"
    )
    for r in (0.10, 0.15, 0.20, 0.25, 0.30):
        lim, trig, p = capping_time(r)
        print(
            f"  OSR {pct(r, 0):.0f}%: limit {lim:.3f}, trigger {trig:.3f}, "
            f"capping {pct(p, 3 if p < 0.001 else 2)}% of time = {p * 30 * 24 * 60:.0f} min/month"
        )

    print(
        "\n== 4. Highest capping threshold by level and loop time (1 - p99 variation, Dynamo Fig. 5)"
    )
    for lv, d in threshold_by_level().items():
        print("  " + lv + ": " + ", ".join(f"{w} s -> {pct(v)}%" for w, v in d.items()))

    print("\n== 5. Loop latency vs device tolerance")
    for name, e2e, tol in loop_budgets():
        print(f"  {name}: {e2e:.1f} s of {tol:.0f} s = {pct(e2e / tol)}%")
    a, b, c = capmaestro_feed()
    print(
        f"  CapMaestro 2N at 40%: {a:.0f} A per feed, {b:.0f} A after loss; 80% loading -> {pct(c, 0):.0f}%"
    )
    print("  Sakalkar meter: 1 s report + 1 s poll = 2 s of a 4 s budget")

    print(
        "\n== 6. Slowdown from DVFS capping (illustrative: CPU dynamic = 50% of server power)"
    )
    print(f"  max shed by DVFS alone (fmin = 0.5): {pct(max_shed())}%")
    for x in (0.05, 0.10, 0.20, 0.30, 0.40):
        row = [f"  shed {pct(x, 0):.0f}%:"]
        for mem in (0.0, 0.5):
            r = perf_under_cap(x, mem=mem)
            row.append(
                "n/a"
                if r is None
                else f"mem={mem}: f={pct(r[0])}%, slowdown {pct(r[1])}%"
            )
        print(" ".join(row))

    print("\n== 7. Dynamo worked examples")
    cap, use, cut, contract = dynamo_examples()
    print(
        f"  server 250 W - 30 W = {cap} W; parent {use} kW vs 300 kW -> cut {cut} kW; C1 contractual {contract} kW"
    )

    print(
        "\n== 8. CPU jailing fraction J = 1 - g(1/(1+r)) (illustrative: idle = 50% of peak)"
    )
    for r in (0.10, 0.25, 0.40):
        print(
            f"  OSR {pct(r, 0):.0f}%: safe power {1 / (1 + r):.3f}, J = {pct(jailing_fraction(r))}%"
        )

    print("\n== 9. Uncap strategy simulation (illustrative, 600 s)")
    for strat in ("oneshot", "random"):
        over, trig, mp = simulate(strat)
        runs, cur = [], 0
        for v in simulate(strat, trace=True):
            if v > 1.0:
                cur += 1
            elif cur:
                runs.append(cur)
                cur = 0
        if cur:
            runs.append(cur)
        print(
            f"  {strat}: over-limit runs {len(runs)}, length s -> count {dict(sorted(Counter(runs).items()))}"
        )
        print(
            f"  {strat:7s}: {over} s above limit, {trig} high-threshold triggers, mean power {pct(mp)}% of limit"
        )
    for strat in ("oneshot", "random"):
        h = simulate(strat, trace=True)
        print(
            f"  {strat} trace t=0..30 step 2: "
            + ", ".join(f"{pct(h[t], 0):.0f}" for t in range(0, 31, 2))
        )
    for seed in (1, 2, 3):
        over, trig, mp = simulate("random", seed=seed)
        print(
            f"  random seed={seed}: {over} s above limit, {trig} triggers, mean {pct(mp)}%"
        )


if __name__ == "__main__":
    main()
