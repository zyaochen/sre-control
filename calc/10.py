#!/usr/bin/env python3
"""CTL-10 predictive scaling and capacity headroom: every number used in the article and figures.

Standard library only. Run: python3 calc/10.py
All load, ramp, cost and latency parameters are illustrative ("示意") unless the docstring
names a public source. Rounding in the article follows the format strings printed here.
"""

import math

# Shared illustrative parameters (示意)
L0 = 4000.0  # steady load before the ramp, req/s
RAMP = 10.0  # maximum ramp rate, req/s per second (= 600 req/s per minute)
DEADBAND = 0.10  # HPA default tolerance 0.1 (Kubernetes HPA docs)
POD_CAP = 100.0  # saturation throughput of one replica, req/s
T_READY = [
    10,
    36,
    240,
    600,
]  # placeholder pod / warm pool / cold node / heavy-state start, s


# ---------------------------------------------------------------------------
# Chapter 1: reactive blind window
# ---------------------------------------------------------------------------
def reactive_headroom(l0, ramp, t_ready, deadband=0.0):
    """Standing headroom a purely reactive scaler needs under a linear ramp.

    Load L(t) = l0 + ramp * t. The controller acts only once load has risen by deadband * l0
    (time deadband * l0 / ramp); the first new replica serves traffic t_ready later.
    Capacity must already cover L at that moment:
        C0 >= l0 * (1 + deadband) + ramp * t_ready
        h = (C0 - l0) / l0 = deadband + ramp * t_ready / l0
    Highest steady utilization that still survives the ramp: u = 1 / (1 + h).
    """
    extra = deadband * l0 + ramp * t_ready
    h = extra / l0
    return {"extra": extra, "h": h, "u_max": 1.0 / (1.0 + h)}


def overload_window(l0, ramp, target_util, t_ready, deadband):
    """When a cluster sized at target_util runs out of headroom vs when new capacity lands.

    Capacity = l0 / target_util. Saturation when l0 + ramp * t = capacity.
    Scale-out decision at t_dead = deadband * l0 / ramp; first replica ready at t_dead + t_ready.
    """
    cap = l0 / target_util
    t_sat = (cap - l0) / ramp
    t_dead = deadband * l0 / ramp
    t_new = t_dead + t_ready
    return {
        "cap": cap,
        "headroom_pct": (cap - l0) / l0,
        "t_sat": t_sat,
        "t_dead": t_dead,
        "t_new": t_new,
        "gap": t_new - t_sat,
        "load_at_new": l0 + ramp * t_new,
        # The first scale-out is sized on the load seen at t_dead, so it lands short if the ramp goes on.
        "first_batch_cap": (l0 + ramp * t_dead) / target_util,
        "t_short_end": t_dead + t_ready,
        "t_first_exhausted": ((l0 + ramp * t_dead) / target_util - l0) / ramp,
    }


# ---------------------------------------------------------------------------
# Chapter 2: forecast error growth with horizon
# ---------------------------------------------------------------------------
def norm_cdf(z):
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


def norm_pdf(z):
    return math.exp(-0.5 * z * z) / math.sqrt(2.0 * math.pi)


def norm_ppf(p):
    """Inverse standard normal CDF by bisection on norm_cdf (stdlib only, |err| < 1e-12)."""
    lo, hi = -12.0, 12.0
    for _ in range(200):
        mid = 0.5 * (lo + hi)
        if norm_cdf(mid) < p:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def horizon_buffer(mean, sigma1, h, q=0.99):
    """Random-walk (naive) h-step forecast sd: sigma_h = sigma1 * sqrt(h).

    Source: Hyndman & Athanasopoulos, FPP3, Section 5.5, Table 5.2 (naive method).
    Upper q buffer = z_q * sigma_h; returned also as a fraction of the mean forecast.
    """
    s = sigma1 * math.sqrt(h)
    b = norm_ppf(q) * s
    return s, b, b / mean


def seasonal_naive_buffer(mean, sigma_s, q=0.99):
    """Seasonal naive h-step sd = sigma * sqrt(k + 1); k = 0 for horizons within one season.

    Source: FPP3 Table 5.2. Within the first season the sd does not grow with h.
    """
    b = norm_ppf(q) * sigma_s
    return b, b / mean


def crossover_steps(sigma1, sigma_s):
    """Horizon (in steps) where sigma1 * sqrt(h) equals sigma_s."""
    return (sigma_s / sigma1) ** 2


# ---------------------------------------------------------------------------
# Chapter 3: quantile choice, cost, heavy tails, combined buffer
# ---------------------------------------------------------------------------
def newsvendor_row(mean, sigma, alpha, c_over, c_under, unit=POD_CAP):
    """Expected hourly cost of provisioning at the alpha quantile of N(mean, sigma^2).

    Newsvendor optimum alpha* = c_under / (c_under + c_over); the pinball (quantile) loss is
    strictly consistent for the alpha-quantile (Gneiting 2011; FPP3 Section 5.9).
    For C = mean + z * sigma:
        E[(Y - C)+] = sigma * (phi(z) - z * (1 - Phi(z)))
        E[(C - Y)+] = sigma * (phi(z) + z * Phi(z))
    Costs are per `unit` req/s per hour (one replica-hour).
    """
    z = norm_ppf(alpha)
    cap = mean + z * sigma
    short = sigma * (norm_pdf(z) - z * (1.0 - norm_cdf(z)))
    surplus = sigma * (norm_pdf(z) + z * norm_cdf(z))
    co = surplus / unit * c_over
    cu = short / unit * c_under
    return {
        "alpha": alpha,
        "cap": cap,
        "replicas": math.ceil(cap / unit),
        "buffer_pct": z * sigma / mean,
        "short": short,
        "cost_over": co,
        "cost_under": cu,
        "total": co + cu,
    }


def newsvendor_at_replicas(mean, sigma, replicas, c_over, c_under, unit=POD_CAP):
    """Same expected cost as newsvendor_row, but for an integer replica count (cap = replicas * unit)."""
    z = (replicas * unit - mean) / sigma
    short = sigma * (norm_pdf(z) - z * (1.0 - norm_cdf(z)))
    surplus = sigma * (norm_pdf(z) + z * norm_cdf(z))
    return surplus / unit * c_over + short / unit * c_under


def mixture_tail(mean, sigma_total, w_burst, sigma_base, cap):
    """Two-regime zero-mean Gaussian mixture with the same total variance as N(0, sigma_total^2).

    Returns burst sd, P(Y > cap) and the true 0.99 quantile of the mixture (bisection).
    """
    s_b = math.sqrt((sigma_total**2 - (1 - w_burst) * sigma_base**2) / w_burst)

    def cdf(x):
        return (1 - w_burst) * norm_cdf((x - mean) / sigma_base) + w_burst * norm_cdf(
            (x - mean) / s_b
        )

    lo, hi = mean, mean + 20 * sigma_total
    for _ in range(200):
        mid = 0.5 * (lo + hi)
        if cdf(mid) < 0.99:
            lo = mid
        else:
            hi = mid
    return s_b, 1.0 - cdf(cap), 0.5 * (lo + hi)


def combined_buffer(
    load, t_ready, ramp_total, ramp_unpred, deadband, sigma1, step_s, q=0.99
):
    """Buffer for pure reactive vs predictive + reactive at a given readiness latency.

    Pure reactive: deadband * load + ramp_total * t_ready.
    Predictive + reactive (conservative sum): forecast-error term z_q * sigma1 * sqrt(h)
    with h = max(1, ceil(t_ready / step_s)) steps of lead, plus the reactive term for the
    part of the ramp the forecast does not know about: deadband * load + ramp_unpred * t_ready.
    """
    reactive = deadband * load + ramp_total * t_ready
    h = max(1, math.ceil(t_ready / step_s))
    err = norm_ppf(q) * sigma1 * math.sqrt(h)
    pred = err + deadband * load + ramp_unpred * t_ready
    return {
        "reactive": reactive,
        "reactive_pct": reactive / load,
        "pred": pred,
        "pred_pct": pred / load,
        "err": err,
        "h": h,
    }


def break_even_t(sigma1, ramp_total, ramp_unpred, q=0.99):
    """t_ready below which the forecast-error term costs more than the ramp it removes (h = 1)."""
    return norm_ppf(q) * sigma1 / (ramp_total - ramp_unpred)


# ---------------------------------------------------------------------------
# Chapter 4: composing predictive and reactive controllers; detecting forecast failure
# ---------------------------------------------------------------------------
def demand(t):
    """Illustrative 120-min demand (req/s): forecastable morning wave + unforecast flash event."""
    m = t / 60.0
    if m < 20:
        return 2100.0
    if m < 26:
        return 2100.0 + 4200.0 * (m - 20.0) / 6.0
    if m < 50:
        return 6300.0
    if m < 60:
        return 6300.0 - 3500.0 * (m - 50.0) / 10.0
    if m < 75:
        return 2800.0
    if m < 80:
        return 2800.0 + 4200.0 * (m - 75.0) / 5.0
    if m < 95:
        return 7000.0
    if m < 105:
        return 7000.0 - 4200.0 * (m - 95.0) / 10.0
    return 2800.0


def forecast(t):
    """Predictor knows the morning wave exactly, misses the flash event (flat 2,800 req/s)."""
    m = t / 60.0
    if m < 60:
        return demand(t)
    return 2800.0


def simulate(
    mode,
    dt=15,
    t_end=7200,
    target=70.0,
    t_ready=240,
    t_lead=300,
    window=300,
    tol=DEADBAND,
    n_min=30,
):
    """Discrete-time loop (dt = 15 s, the HPA default sync period).

    Reactive proposal: HPA rule ceil(current * metric / target) using ready replicas, with
    tolerance 0.1 and a 300 s scale-down stabilization window (both HPA defaults).
    Predictive proposal: ceil(forecast(t + t_lead) / target) (AWS SchedulingBufferTime default
    300 s). Modes: reactive, predictive, average (mean of the two), max (larger of the two).
    New replicas serve traffic t_ready after the decision. Returns overload stats and a
    5-minute sampled series of ready capacity (ready replicas * 100 req/s).
    """
    ready = math.ceil(demand(0) / target)
    booting = []
    hist = []
    over_s = {"wave": 0, "flash": 0}
    dropped = total = 0.0
    replica_s = 0.0
    series = []
    for t in range(0, t_end + dt, dt):
        booting2 = []
        for rt, n in booting:
            if rt <= t:
                ready += n
            else:
                booting2.append((rt, n))
        booting = booting2
        scheduled = ready + sum(n for _, n in booting)
        load = demand(t)
        cap = ready * POD_CAP
        if t < t_end:
            total += load * dt
            if load > cap:
                dropped += (load - cap) * dt
                over_s["wave" if t < 3600 else "flash"] += dt
            replica_s += ready * dt
        ratio = load / (ready * target)
        if abs(ratio - 1.0) <= tol:
            n_react = scheduled
        else:
            n_react = math.ceil(ready * ratio)
        n_pred = math.ceil(forecast(t + t_lead) / target)
        if mode == "reactive":
            raw = n_react
        elif mode == "predictive":
            raw = n_pred
        elif mode == "average":
            raw = math.ceil((n_react + n_pred) / 2)
        elif mode == "max":
            raw = max(n_react, n_pred)
        else:
            raise ValueError(mode)
        raw = max(n_min, raw)
        hist = [(ht, hv) for ht, hv in hist if t - ht < window] + [(t, raw)]
        desired = max(hv for _, hv in hist) if raw < scheduled else raw
        if desired > scheduled:
            booting.append((t + t_ready, desired - scheduled))
        elif desired < ready and not booting:
            ready = desired
        if t % 300 == 0:
            series.append(round(ready * POD_CAP))
    return {
        "wave_min": over_s["wave"] / 60.0,
        "flash_min": over_s["flash"] / 60.0,
        "drop_pct": dropped / total,
        "replica_h": replica_s / 3600.0,
        "series": series,
    }


def binom_tail(n, p, k):
    """P(X >= k) for X ~ Binomial(n, p)."""
    return 1.0 - sum(math.comb(n, i) * p**i * (1 - p) ** (n - i) for i in range(k))


# ---------------------------------------------------------------------------
# Chapter 5: case arithmetic
# ---------------------------------------------------------------------------
def truncation_share(higher_pct):
    """'True demand was X% higher than observed' -> share of true demand that was observed."""
    return 1.0 / (1.0 + higher_pct / 100.0)


def rollout_supply_loss(sites=3, lost_fraction=0.25):
    """Capacity lost in one site during a rolling deploy shifts to the other sites (示意).

    Lost share of total = lost_fraction / sites; it lands on the remaining (sites - 1) / sites,
    whose load rises by (lost_fraction / sites) / ((sites - 1) / sites).
    """
    lost = lost_fraction / sites
    return lost, lost / ((sites - 1) / sites)


def outage_dip_case(load=4000.0, dip=0.60, target=0.70):
    """Seasonal-naive forecast copies last week's outage dip (示意).

    Forecast = (1 - dip) * load. Average composition halves the gap; max keeps reactive.
    """
    f = (1 - dip) * load
    avg = 0.5 * (f + load)
    return {
        "forecast": f,
        "avg": avg,
        "avg_replicas": math.ceil(avg / (POD_CAP * target)),
        "need_replicas": math.ceil(load / (POD_CAP * target)),
        "residual": (load - f) / f,
    }


def main():
    print(
        "== Ch1 reactive headroom (L0=4000 req/s, ramp=10 req/s^2 = 600 req/s/min) =="
    )
    for t in T_READY:
        a = reactive_headroom(L0, RAMP, t, 0.0)
        b = reactive_headroom(L0, RAMP, t, DEADBAND)
        print(
            f"T_ready={t:>3d}s  no-deadband +{a['extra']:.0f} req/s h={a['h'] * 100:.1f}% "
            f"u_max={a['u_max'] * 100:.1f}% | deadband 10% +{b['extra']:.0f} req/s "
            f"h={b['h'] * 100:.1f}% u_max={b['u_max'] * 100:.1f}%"
        )
    w = overload_window(L0, RAMP, 0.70, 240, DEADBAND)
    print(
        f"70% target: capacity {w['cap']:.0f} req/s headroom {w['headroom_pct'] * 100:.1f}%, "
        f"saturates at {w['t_sat']:.0f}s, deadband crossed at {w['t_dead']:.0f}s, first new "
        f"replica at {w['t_new']:.0f}s, overload gap {w['gap']:.0f}s, load then "
        f"{w['load_at_new']:.0f} req/s; first batch sized for {w['first_batch_cap']:.0f} req/s, "
        f"exhausted again at {w['t_first_exhausted']:.0f}s on a continuing ramp"
    )
    print(
        f"Scryer 10-45 min start: 600s -> {RAMP * 600:.0f} req/s, 2700s -> {RAMP * 2700:.0f} req/s"
    )

    print(
        "\n== Ch2 horizon buffer (mean 4000, sigma1 80 req/s per 5-min step, q0.99) =="
    )
    print(f"z0.99 = {norm_ppf(0.99):.3f}")
    for mins in [5, 10, 15, 20, 30, 45, 60]:
        h = mins // 5
        s, b, pct = horizon_buffer(L0, 80.0, h)
        print(
            f"lead {mins:>2d} min h={h:>2d} sigma_h={s:.1f} buffer={b:.0f} req/s ({pct * 100:.1f}%)"
        )
    b, pct = seasonal_naive_buffer(L0, 150.0)
    print(f"seasonal naive sigma=150: buffer={b:.0f} req/s ({pct * 100:.1f}%)")
    hx = crossover_steps(80.0, 150.0)
    print(f"crossover h={hx:.2f} steps = {hx * 5:.1f} min")

    print(
        "\n== Ch3 newsvendor (mean 4000, sigma 400, c_over 0.10, c_under 9.90 per replica-h) =="
    )
    print(f"alpha* = {9.90 / (9.90 + 0.10):.2f}")
    for a in [0.5, 0.8, 0.9, 0.95, 0.99, 0.999]:
        r = newsvendor_row(L0, 400.0, a, 0.10, 9.90)
        print(
            f"q{a:<5} cap={r['cap']:.0f} replicas={r['replicas']} buffer=+{max(0.0, r['buffer_pct']) * 100:.1f}% "
            f"P(short)={(1 - a) * 100:.1f}% E[short]={r['short']:.1f} over=${r['cost_over']:.2f} "
            f"under=${r['cost_under']:.2f} total=${r['total']:.2f}/h"
        )
    print("losses above use continuous quantile capacity; integer replicas:")
    for n in range(40, 53):
        print(
            f"  n={n} total=${newsvendor_at_replicas(L0, 400.0, n, 0.10, 9.90):.2f}/h"
        )
    r95 = newsvendor_row(L0, 400.0, 0.95, 0.10, 9.90)
    r99 = newsvendor_row(L0, 400.0, 0.99, 0.10, 9.90)
    r50 = newsvendor_row(L0, 400.0, 0.5, 0.10, 9.90)
    print(
        f"q0.99 vs q0.95: +{r99['replicas'] - r95['replicas']} replicas; vs mean: "
        f"+{r99['replicas'] - r50['replicas']} replicas "
        f"(+{(r99['replicas'] - r50['replicas']) / r50['replicas'] * 100:.0f}%)"
    )
    for ratio in [9, 19, 99]:
        print(f"c_under/c_over={ratio}: alpha*={ratio / (ratio + 1):.3f}")
    s_b, p_ex, q99 = mixture_tail(L0, 400.0, 0.08, 160.0, r99["cap"])
    print(
        f"mixture 92% sd160 / 8% sd{s_b:.0f}: normal q0.99 cap {r99['cap']:.0f} exceeded "
        f"{p_ex * 100:.2f}%; true q0.99 {q99:.0f} (+{(q99 - L0) / L0 * 100:.1f}%)"
    )

    print(
        "\n== Ch3 combined buffer (load 4000, ramp 10, unpredicted ramp 5, deadband 10%, "
        "sigma1 80 per 5 min) =="
    )
    for t in T_READY:
        c = combined_buffer(L0, t, RAMP, 5.0, DEADBAND, 80.0, 300)
        print(
            f"T_ready={t:>3d}s reactive={c['reactive']:.0f} ({c['reactive_pct'] * 100:.1f}%) "
            f"pred+react={c['pred']:.0f} ({c['pred_pct'] * 100:.1f}%) err={c['err']:.0f} h={c['h']} "
            f"saved={(c['reactive_pct'] - c['pred_pct']) * 100:.1f} pts"
        )
    print(f"break-even T_ready = {break_even_t(80.0, RAMP, 5.0):.0f} s")

    print(
        "\n== Ch4 composition simulation (T_ready 240 s, lead 300 s, target 70 req/s/replica) =="
    )
    res = {}
    for mode in ["reactive", "predictive", "average", "max"]:
        r = simulate(mode)
        res[mode] = r
        print(
            f"{mode:<10} wave overload {r['wave_min']:.2f} min, flash overload {r['flash_min']:.2f} "
            f"min, dropped {r['drop_pct'] * 100:.2f}%, replica-hours {r['replica_h']:.1f}"
        )
    print("demand  :", [round(demand(t)) for t in range(0, 7201, 300)])
    for mode in ["reactive", "predictive", "max"]:
        print(f"{mode:<8}:", res[mode]["series"])
    print("fig-07 window 15..90 min, step 5 min (indices 3..18):")
    print("  demand    ", [round(demand(t)) for t in range(900, 5401, 300)])
    for mode in ["reactive", "predictive", "max"]:
        print(f"  {mode:<10}", res[mode]["series"][3:19])
    r, m = res["reactive"], res["max"]
    print(
        f"max vs reactive replica-hours: +{(m['replica_h'] / r['replica_h'] - 1) * 100:.1f}%"
    )

    print("\n== Ch4 forecast-failure detection (hourly q0.99 exceedances) ==")
    for n, k in [(48, 3), (168, 5)]:
        print(
            f"n={n} k>={k}: calibrated p=0.01 -> {binom_tail(n, 0.01, k) * 100:.1f}%; "
            f"broken p=0.05 -> {binom_tail(n, 0.05, k) * 100:.1f}%; "
            f"p=0.10 -> {binom_tail(n, 0.10, k) * 100:.1f}%"
        )

    print("\n== Ch5 cases ==")
    print(
        f"Pokemon GO: demand 200% higher than observed -> observed share {truncation_share(200) * 100:.1f}%"
    )
    print(f"Pokemon GO: 50X actual vs 5X worst case -> {50 / 5:.0f}x beyond worst case")
    print(f"bias in sigma units if sigma = 10% of mean: {200 / 10:.0f} sigma")
    lost, rise = rollout_supply_loss()
    print(
        f"rollout: one of 3 sites loses 25% pods -> {lost * 100:.2f}% of total, other sites +{rise * 100:.1f}%"
    )
    d = outage_dip_case()
    print(
        f"outage dip: forecast {d['forecast']:.0f} req/s, residual {d['residual'] * 100:.0f}%, "
        f"average composition {d['avg']:.0f} req/s -> {d['avg_replicas']} replicas vs needed "
        f"{d['need_replicas']}"
    )


if __name__ == "__main__":
    main()
