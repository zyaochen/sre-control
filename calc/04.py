#!/usr/bin/env python3
"""CTL-04 oscillation and stability: every number used in the article and its figures.

Standard library only. Run: python3 calc/04.py
Parameters marked "illustrative" are example values chosen for the article, not measurements.
Defaults quoted from documentation are cited in each docstring.
"""

import cmath
import math


# ---------------------------------------------------------------------------
# 1. The delayed proportional loop from CTL-01: e[k+1] = e[k] - K e[k-d]
# ---------------------------------------------------------------------------
def k_max(d):
    """Largest stable gain: K < 2 sin(pi / (2 (2d + 1))). Derived and verified in CTL-01 (calc/01.py)."""
    return 2 * math.sin(math.pi / (2 * (2 * d + 1)))


def critical_period(d):
    """Oscillation period (in control periods) when K sits exactly on the stability bound.

    On the bound a root of z^(d+1) - z^d + K = 0 lies on the unit circle, z = exp(i w).
    |z - 1| = K gives 2 sin(w/2) = K; the phase condition d w + (pi/2 + w/2) = pi gives
    w = pi / (2d + 1), hence period 2 pi / w = 2 (2d + 1). simulate_error() confirms it.
    """
    return 2 * (2 * d + 1)


def roots(d, gain, iters=500):
    """All roots of z^(d+1) - z^d + gain = 0 by Durand-Kerner iteration (standard library only)."""
    n = d + 1
    coef = [1.0, -1.0] + [0.0] * (d - 1) + [gain] if d >= 1 else [1.0, gain - 1.0]

    def poly(z):
        v = 0j
        for c in coef:
            v = v * z + c
        return v

    zs = [(0.4 + 0.9j) ** i for i in range(n)]
    for _ in range(iters):
        new = []
        for i, zi in enumerate(zs):
            den = 1 + 0j
            for j, zj in enumerate(zs):
                if i != j:
                    den *= zi - zj
            new.append(zi - poly(zi) / den)
        zs = new
    return zs


def dominant_period(d, gain):
    """Period (control periods) and modulus of the dominant (largest-modulus) root pair."""
    z = max(roots(d, gain), key=abs)
    w = abs(cmath.phase(z))
    period = 2 * math.pi / w if w > 1e-9 else float("inf")
    return period, abs(z)


def simulate_error(gain, delay, steps=200):
    """Unit disturbance at k = 0, controller uses the measurement `delay` periods old."""
    e = {j: 0.0 for j in range(-delay - 1, 0)}
    e[0] = 1.0
    for k in range(steps):
        e[k + 1] = e[k] - gain * e[k - delay]
    return [e[k] for k in range(steps + 1)]


def zero_cross_period(values, skip=20):
    """Mean distance between sign changes, times 2: the oscillation period seen in a simulation."""
    idx = [k for k in range(skip, len(values) - 1) if values[k] * values[k + 1] < 0]
    if len(idx) < 3:
        return None
    gaps = [b - a for a, b in zip(idx, idx[1:])]
    return 2 * sum(gaps) / len(gaps)


def step_response(gain, delay, steps=3000, ref=1.0):
    """Setpoint tracking: y[k+1] = y[k] + K (ref - y[k-d]), y starts at 0 (illustrative)."""
    y = {j: 0.0 for j in range(-delay - 1, 1)}
    for k in range(steps):
        y[k + 1] = y[k] + gain * (ref - y[k - delay])
    return [y[k] for k in range(steps + 1)]


def overshoot_and_settling(gain, delay, band=0.05):
    """Peak overshoot (percent of the step) and the first period after which |y - 1| <= band."""
    y = step_response(gain, delay)
    over = max(0.0, max(y) - 1.0) * 100
    if abs(y[-1] - 1.0) > band:
        return over, None  # not settled within the simulated horizon
    settle = 0
    for k in range(len(y) - 1, -1, -1):
        if abs(y[k] - 1.0) > band:
            settle = k + 1
            break
    return over, settle


# ---------------------------------------------------------------------------
# 2. Sampling period vs a fixed delay in seconds (illustrative delay 30 s)
# ---------------------------------------------------------------------------
def sampling_tradeoff(delay_s=30.0, periods=(60, 30, 15, 5, 1), margin=2.0):
    """For each sampling period T: d = ceil(D / T) periods, gain bound K_max(d), and the time
    constant at gain K_max / margin from the dominant root: tau = -T / ln|z|.

    The "error shrinks by K per period, tau = T / K" shortcut only holds without delay; with
    d >= 1 the dominant root is much closer to the unit circle (d = 2, K = 0.309: |z| = 0.82).
    As T -> 0 the loop becomes e'(t) = -k e(t - D) with k D = pi / (2 margin); the limit is the
    dominant root of s + k e^{-sD} = 0, found by Newton iteration (61.8 s for D = 30 s).
    """
    rows = []
    for t in periods:
        d = max(1, math.ceil(delay_s / t))
        km = k_max(d)
        z = max(roots(d, km / margin), key=abs)
        tau = -t / math.log(abs(z))
        rows.append((t, d, km, tau, 3600 / t))
    k = math.pi / (2 * margin) / delay_s
    s_ = complex(-0.01, 0.04)
    for _ in range(200):
        f = s_ + k * cmath.exp(-s_ * delay_s)
        df = 1 - k * delay_s * cmath.exp(-s_ * delay_s)
        s_ -= f / df
    limit = -1 / s_.real
    return rows, limit


# ---------------------------------------------------------------------------
# 3. PI admission controller with a saturated actuator (illustrative)
# ---------------------------------------------------------------------------
PI = dict(
    kp=200.0,
    ki=100.0,
    target=0.8,
    umin=100.0,
    umax=2000.0,
    c_norm=1000.0,
    c_out=50.0,
    out_start=60,
    out_end=660,
    demand=1500.0,
)


def pi_admission(mode, steps=3000, p=PI):
    """Admission rate u (req/s) keeps downstream utilisation y at 80%; one step = 1 s.

    Plant (illustrative): y[k] = min(1, min(u[k-1], demand) / capacity); capacity drops from
    1,000 to 50 req/s between t = 60 s and t = 660 s (a 10-minute dependency outage).
    Controller: v = kp e + I, u = clamp(v, umin, umax), e = target - y.
      none:  I += ki e every step (no anti-windup)
      clamp: conditional integration: skip the update when saturated and e pushes further out
      track: back-calculation, I += ki e + kt (u - v) with kt = 0.5 (Astrom & Murray sec 10.4)
    """
    integ = 800.0
    u_prev = 800.0
    us, ys, ints = [], [], []
    for k in range(steps):
        cap = p["c_out"] if p["out_start"] <= k < p["out_end"] else p["c_norm"]
        y = min(1.0, min(u_prev, p["demand"]) / cap)
        e = p["target"] - y
        v = p["kp"] * e + integ
        u = max(p["umin"], min(p["umax"], v))
        if mode == "none":
            integ += p["ki"] * e
        elif mode == "clamp":
            if not ((v > p["umax"] and e > 0) or (v < p["umin"] and e < 0)):
                integ += p["ki"] * e
        elif mode == "track":
            integ += p["ki"] * e + 0.5 * (u - v)
        u_prev = u
        us.append(u)
        ys.append(y)
        ints.append(integ)
    return us, ys, ints


def windup_summary(mode, p=PI):
    """Seconds at the lower limit after recovery, and seconds until y >= 90% of target."""
    us, ys, ints = pi_admission(mode, p=p)
    t0 = p["out_end"]
    leave = next(k - t0 for k in range(t0, len(us)) if us[k] > p["umin"])
    reach = next(k - t0 for k in range(t0, len(ys)) if ys[k] >= 0.9 * p["target"])
    hit_min = next(
        k - p["out_start"] for k in range(p["out_start"], t0) if us[k] <= p["umin"]
    )
    return leave, reach, hit_min, ints[t0 - 1]


def unwind_estimate(p=PI):
    """Rule of thumb: integral piled up while saturated must be paid back at the opposite error.

    t_unwind ~ T_sat * |e_sat| / e_after, with e_sat = 0.8 - 1.0 during the outage and
    e_after = 0.8 - umin / c_norm right after recovery (P term ignored).
    """
    _, _, hit_min, _ = windup_summary("none", p)
    t_sat = (p["out_end"] - p["out_start"]) - hit_min
    e_sat = abs(p["target"] - 1.0)
    e_after = p["target"] - p["umin"] / p["c_norm"]
    return t_sat, t_sat * e_sat / e_after


def derivative_noise(td=60.0, periods=(15.0, 5.0)):
    """Std of the D term relative to the P term for white measurement noise sigma:
    D = kp Td (e[k] - e[k-1]) / T has std kp Td sqrt(2) sigma / T; P has std kp sigma.
    Ratio = sqrt(2) Td / T (Td = 60 s illustrative).
    """
    return [(t, math.sqrt(2) * td / t) for t in periods]


# ---------------------------------------------------------------------------
# 4. Flapping: a host that fails only while it serves traffic (illustrative)
# ---------------------------------------------------------------------------
def flapping_hour(policy, in_pool=6.0, readd=4.0, base=30.0, cap=300.0, horizon=3600.0):
    """Count ejections in one hour and the seconds spent in the pool while failing.

    fixed:  out of the pool for `readd` seconds each time (HAProxy-style rise 2 x inter 2 s).
    linear: Envoy outlier detection: ejection time = base_ejection_time (30 s default) x number
            of consecutive ejections, capped by max_ejection_time (300 s default). Assumes the
            multiplier is not decremented because the host never stays healthy for an interval.
    exp:    doubling backoff from `base`, capped at `cap` (for comparison).
    `in_pool` = 6 s: time from re-admission to the next ejection (illustrative).
    """
    t, n, bad = 0.0, 0, 0.0
    while True:
        if t + in_pool > horizon:
            bad += horizon - t
            break
        t += in_pool
        bad += in_pool
        n += 1
        if policy == "fixed":
            out = readd
        elif policy == "linear":
            out = min(base * n, cap)
        else:
            out = min(base * 2 ** (n - 1), cap)
        t += out
        if t >= horizon:
            break
    return n, bad, bad / horizon * 100


# ---------------------------------------------------------------------------
# 5. BGP route flap damping (RFC 2439 algorithm, Cisco defaults listed in RFC 7196 Table 1)
# ---------------------------------------------------------------------------
RFD = dict(
    withdrawal=1000.0, suppress=2000.0, reuse=750.0, half_life=15.0, max_suppress=60.0
)


def rfd_penalty_series(withdrawals=(0, 1, 2), minutes=36, r=RFD):
    """Penalty sampled each minute just after any withdrawal at that minute (exponential decay)."""
    q = 2 ** (-1 / r["half_life"])
    p, series, suppressed_at = 0.0, [], None
    for m in range(minutes + 1):
        if m > 0:
            p *= q
        if m in withdrawals:
            p += r["withdrawal"]
            if p > r["suppress"] and suppressed_at is None:
                suppressed_at = m
        series.append(p)
    return series, suppressed_at


def rfd_reuse_after(penalty, r=RFD):
    """Minutes until the penalty decays to the reuse threshold: H log2(P / reuse)."""
    return r["half_life"] * math.log2(penalty / r["reuse"])


def rfd_ceiling(r=RFD):
    """Computed maximum penalty so that suppression never exceeds max_suppress: reuse 2^(Tmax/H)."""
    return r["reuse"] * 2 ** (r["max_suppress"] / r["half_life"])


def rfd_withdrawals_needed(threshold, spacing_min=1.0, r=RFD):
    """Withdrawals at a fixed spacing needed to push the penalty above `threshold`."""
    q = 2 ** (-spacing_min / r["half_life"])
    p, n = 0.0, 0
    while p <= threshold:
        p = p * q + r["withdrawal"]
        n += 1
        if n > 1000:
            return None
    return n


# ---------------------------------------------------------------------------
# 6. Restart back-off (Kubernetes pod lifecycle docs)
# ---------------------------------------------------------------------------
def crashloop_restarts(first=10.0, cap=300.0, horizon=3600.0):
    """Restarts within an hour for a container that crashes immediately.

    Default kubelet back-off 10 s, 20 s, 40 s ... capped at 300 s; the alpha gate
    ReduceDefaultCrashLoopBackOffDecay (v1.33) starts at 1 s and caps at 60 s.
    """
    t, n, delay = 0.0, 0, first
    while True:
        t += delay
        if t > horizon:
            break
        n += 1
        delay = min(delay * 2, cap)
    return n


# ---------------------------------------------------------------------------
# 7. Two controllers on one plant (illustrative)
# ---------------------------------------------------------------------------
def two_controllers(k1, k2, delay=2, every2=1, steps=120):
    """e[k+1] = e[k] - k1 e[k-d] - (k2 e[k-d] if k % every2 == 0 else 0); unit disturbance."""
    e = {j: 0.0 for j in range(-delay - 1, 0)}
    e[0] = 1.0
    for k in range(steps):
        a2 = k2 if k % every2 == 0 else 0.0
        e[k + 1] = e[k] - (k1 + a2) * e[k - delay]
    return [e[k] for k in range(steps + 1)]


def opposed_integrators(k=0.2, target1=0.0, target2=0.2, steps=50):
    """Two integral controllers act on y = u1 + u2 with different setpoints (illustrative).

    y settles where k (t1 - y) + k (t2 - y) = 0, i.e. halfway; u1 and u2 drift apart forever at
    k (t2 - t1) / 2 per period each, until one of them hits its limit.
    """
    u1 = u2 = 0.0
    for _ in range(steps):
        y = u1 + u2
        u1 += k * (target1 - y)
        u2 += k * (target2 - y)
    return u1 + u2, u1, u2, k * (target2 - target1) / 2


# ---------------------------------------------------------------------------
# 8. HPA and VPA both acting on CPU (illustrative)
# ---------------------------------------------------------------------------
def hpa_vpa(
    load=12.0,
    n0=20,
    req0=1.0,
    target=0.6,
    margin=0.15,
    max_rep=60,
    rounds=6,
    tolerance=0.1,
):
    """Each round: VPA sets request = usage per pod x (1 + margin); then HPA runs to steady state
    with desired = ceil(n x utilisation / target) (HPA docs), bounded by maxReplicas.
    Utilisation = (load / n) / request. Margin 15% and maxReplicas 60 are illustrative.
    """
    n, req = n0, req0
    hist = [(0, n, req, load / n / req)]
    recreated = 0
    for r in range(1, rounds + 1):
        new_req = load / n * (1 + margin)
        if abs(new_req - req) / req > 0.01:
            recreated += n  # VPA evicts and recreates every pod whose request changes
        req = new_req
        for _ in range(50):
            util = load / n / req
            if abs(util / target - 1) <= tolerance:
                break
            want = min(max_rep, math.ceil(n * util / target))
            if want == n:
                break
            n = want
        hist.append((r, n, req, load / n / req))
    return hist, recreated


def main():
    print("== 1. delayed loop: bound, critical period, dominant period ==")
    for d in (0, 1, 2, 4):
        print(
            f"d={d}: K_max={k_max(d):.3f} critical period={critical_period(d)} periods"
        )
    for d in (1, 2):
        km = k_max(d)
        sim = zero_cross_period(simulate_error(km, d, steps=400))
        print(f"d={d}: simulated period at K_max = {sim:.2f}")
    for g in (0.3, 0.4, 0.5, 0.6):
        per, mod = dominant_period(2, g)
        print(f"d=2 K={g}: dominant period {per:.1f} periods, |z|={mod:.3f}")
    km2 = k_max(2)
    print(
        f"Ziegler-Nichols (Astrom & Murray Table 10.1b) at d=2: kc={km2:.3f} Tc={critical_period(2)};"
        f" P 0.5kc={0.5 * km2:.3f}; PI 0.4kc={0.4 * km2:.3f}, Ti=0.8Tc={0.8 * critical_period(2):.0f}"
    )
    print("-- step response, d=2 --")
    for g in (0.1, 0.2, 0.3, 0.4, 0.5, 0.6):
        over, settle = overshoot_and_settling(g, 2)
        print(f"K={g}: overshoot {over:.1f}%  settle(5%) {settle} periods")
    for g in (0.2, 0.4, 0.6):
        y = step_response(g, 2, steps=30)
        print(f"step K={g}:", [round(v, 2) for v in y[:31]])

    print("== 2. sampling period with a fixed 30 s delay ==")
    rows, limit = sampling_tradeoff()
    for t, d, km, tau, calls in rows:
        print(f"T={t:>2}s d={d:>2} K_max={km:.4f} tau={tau:.1f}s samples/h={calls:.0f}")
    print(f"limit tau (continuous delay, k D = pi/4) = {limit:.1f}s")
    t15 = [r for r in rows if r[0] == 15][0][3]
    t1 = [r for r in rows if r[0] == 1][0][3]
    print(
        f"15 s -> 1 s: tau {t15:.1f} -> {t1:.1f} s, faster by {(1 - t1 / t15) * 100:.0f}%"
    )

    print("== 3. PI admission controller, 10-minute outage ==")
    for mode in ("none", "clamp", "track"):
        leave, reach, hit_min, integ = windup_summary(mode)
        print(
            f"{mode}: hits umin {hit_min}s after outage start; integral at end {integ:.0f};"
            f" stays at umin {leave}s after recovery; y>=72% after {reach}s"
        )
    t_sat, est = unwind_estimate()
    print(f"unwind estimate: saturated {t_sat}s x 0.2 / 0.7 = {est:.0f}s")
    t1h = 3600 - 33
    print(
        f"one-hour outage: ({t1h}s) x 0.2 / 0.7 = {t1h * 0.2 / 0.7:.0f}s = {t1h * 0.2 / 0.7 / 60:.0f} min"
    )
    us, ys, _ = pi_admission("none")
    uc, yc, _ = pi_admission("clamp")
    marks = list(range(0, 1081, 60))
    print("t(s):", marks)
    print("u none :", [round(us[t]) for t in marks])
    print("u clamp:", [round(uc[t]) for t in marks])
    print("y none :", [round(ys[t], 2) for t in marks])
    for t, ratio in derivative_noise():
        print(f"D-term noise / P-term noise with Td=60s, T={t:.0f}s: {ratio:.2f}x")

    print("== 4. flapping host, one hour ==")
    for pol in ("fixed", "linear", "exp"):
        n, bad, pct = flapping_hour(pol)
        print(f"{pol}: ejections {n}, failing in pool {bad:.0f}s = {pct:.1f}%")
    seq = [min(30 * n, 300) for n in range(1, 11)]
    print("linear ejection times:", seq, "sum", sum(seq))

    print("== 5. route flap damping (Cisco defaults) ==")
    series, sup = rfd_penalty_series()
    print("penalty per minute:", [round(v) for v in series])
    print(f"suppressed at minute {sup}; penalty {series[2]:.1f}")
    print(f"after 2 withdrawals 1 min apart: {series[1]:.1f}")
    print(
        f"reuse after {rfd_reuse_after(series[2]):.1f} min (from minute 2) -> minute "
        f"{2 + rfd_reuse_after(series[2]):.1f}"
    )
    print(
        f"reuse from 2000: {rfd_reuse_after(2000):.1f} min; from 6000: {rfd_reuse_after(6000):.1f} min"
    )
    print(f"ceiling penalty: {rfd_ceiling():.0f}")
    for thr in (2000, 3000, 6000):
        print(f"withdrawals 1 min apart to exceed {thr}: {rfd_withdrawals_needed(thr)}")

    print("== 6. CrashLoopBackOff restarts in the first hour ==")
    print("default 10s..300s:", crashloop_restarts())
    print("alpha 1s..60s:", crashloop_restarts(first=1.0, cap=60.0))

    print("== 7. two controllers ==")
    for name, k1, k2, ev in (
        ("one K=0.4", 0.4, 0.0, 1),
        ("two K=0.4+0.4", 0.4, 0.4, 1),
        ("K=0.4 + 0.4 every 10", 0.4, 0.4, 10),
    ):
        e = two_controllers(k1, k2, every2=ev)
        print(
            f"{name}: tail peak {max(abs(v) for v in e[-40:]):.3g}; e[0..24]",
            [round(v, 2) for v in e[:25]],
        )
    print(f"bound d=2: {k_max(2):.3f}; combined 0.8")
    y, u1, u2, drift = opposed_integrators()
    print(
        f"opposed integrators after 50 periods: y={y:.3f} u1={u1:.2f} u2={u2:.2f} drift/period={drift}"
    )

    print("== 8. HPA + VPA on CPU ==")
    util_after = 1 / 1.15
    print(
        f"util right after VPA = 1/1.15 = {util_after * 100:.0f}%, HPA ratio {util_after / 0.6:.3f}"
    )
    hist, recreated = hpa_vpa()
    for r, n, req, util in hist:
        print(
            f"round {r}: replicas {n}, request {req:.3f} core, util {util * 100:.0f}%,"
            f" requested total {n * req:.1f} core"
        )
    print("pods recreated by VPA:", recreated)
    want3 = math.ceil(43 * (load_pp := 12 / 43) / (12 / 43 * 1.15) / 0.6)
    print(
        f"round 3: usage/pod {load_pp:.3f}, HPA wants ceil(43 x 0.870 / 0.6) = {want3}, capped at 60;"
        f" round 2 usage/pod {12 / 29:.3f}"
    )


if __name__ == "__main__":
    main()
