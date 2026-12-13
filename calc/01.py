#!/usr/bin/env python3
"""CTL-01 feedback loop anatomy: every number used in the article and its figures.

Standard library only. Run: python3 calc/01.py
Parameters marked "illustrative" are example values chosen for the article, not measurements.
Defaults quoted from documentation are cited in each docstring.
"""

import math
import random


# ---------------------------------------------------------------------------
# 1. HPA proportional rule, tolerance (dead band) and scale-up rate limit
# ---------------------------------------------------------------------------
def hpa_desired(current, metric, target, tolerance=0.1):
    """desiredReplicas = ceil(currentReplicas * currentMetric / desiredMetric).

    Source: Kubernetes docs, Horizontal Pod Autoscaling, "Algorithm details". The control plane
    skips scaling when the ratio is within the tolerance (0.1 by default).
    """
    ratio = metric / target
    if abs(ratio - 1.0) <= tolerance:
        return current
    return math.ceil(current * ratio)


def hpa_dead_band(target=60.0, tolerance=0.1):
    """Band of the observed metric in which HPA takes no action: target * (1 -/+ tolerance)."""
    return target * (1 - tolerance), target * (1 + tolerance)


def hpa_scale_up_limit(start, periods, pods=4, percent=100):
    """Default scaleUp policies: add at most max(4 pods, 100% of current) per 15 s period.

    Source: Kubernetes docs, HPA "Default behavior" (selectPolicy: Max, periodSeconds: 15).
    Returns the replica count after each period, starting from `start`.
    """
    out = [start]
    n = start
    for _ in range(periods):
        n = n + max(pods, math.ceil(n * percent / 100))
        out.append(n)
    return out


# ---------------------------------------------------------------------------
# 2. Delay budget of an HPA scale-up (illustrative segments marked as such)
# ---------------------------------------------------------------------------
DELAY_SEGMENTS = [
    # (name, seconds, source)
    (
        "metrics-server collection",
        15,
        "metrics-server README: collecting metrics every 15 seconds",
    ),
    ("HPA sync period", 15, "HPA docs: default interval is 15 seconds"),
    ("schedule + image pull", 30, "illustrative"),
    ("application start", 45, "illustrative"),
    ("readiness probe period", 10, "Pod API: periodSeconds defaults to 10 seconds"),
]


def delay_budget(segments=DELAY_SEGMENTS):
    """Worst-case time from a load step to new pods receiving traffic: the sum of the segments."""
    return sum(s for _, s, _ in segments)


def window_mean_lag(window_s):
    """A moving average over a window W responds to a step with a ramp; its mean lag is W / 2."""
    return window_s / 2


def ewma_samples(alpha=1 / 8, fraction=0.9):
    """Samples an EWMA needs to move `fraction` of the way after a step: (1-alpha)^n <= 1-fraction.

    Source: RFC 6298 uses SRTT <- (1 - alpha) * SRTT + alpha * R' with alpha = 1/8.
    """
    return math.log(1 - fraction) / math.log(1 - alpha)


# ---------------------------------------------------------------------------
# 3. Discrete-time loop with a pure delay: e[k+1] = e[k] - K * e[k-d]
# ---------------------------------------------------------------------------
def k_max(d):
    """Largest stable gain of e[k+1] = e[k] - K e[k-d]: K < 2 sin(pi / (2 (2d + 1))).

    Classic result for the delayed difference equation; verified numerically below by
    simulate_error() (decays just below the bound, grows just above it).
    """
    return 2 * math.sin(math.pi / (2 * (2 * d + 1)))


def simulate_error(gain, delay, steps=200):
    """Error after a unit step disturbance at k = 0 seen through a `delay`-step-old measurement.

    e[j] = 0 for j < 0, e[0] = 1; the controller applies u[k] = -gain * e[k - delay].
    """
    e = {j: 0.0 for j in range(-delay - 1, 0)}
    e[0] = 1.0
    for k in range(steps):
        e[k + 1] = e[k] - gain * e[k - delay]
    return [e[k] for k in range(steps + 1)]


def peak_tail(values, tail=40):
    """Largest absolute error over the last `tail` steps (decaying -> small, unstable -> large)."""
    return max(abs(v) for v in values[-tail:])


# ---------------------------------------------------------------------------
# 4. A ratio controller with one period of measurement delay (illustrative)
# ---------------------------------------------------------------------------
def ratio_controller(need=20, start=10, periods=15, mode="naive", window=0):
    """Replica count of a ratio rule when the metric lags one sync period.

    Utilisation at sync k reflects the load spread over the pods that were serving during the
    previous period (n[k-1]); new pods take one period to become ready (illustrative).
      naive:      desired = ceil(n[k] * need / n[k-1])   (new pods ignored in the average)
      not_ready0: new pods counted at 0% for scale-up, as the HPA docs describe:
                  average over n[k] pods = need / n[k]  -> desired = need
    window > 0 applies a downscale stabilisation window: use the highest recommendation of
    the last `window` periods (HPA default 300 s = 20 periods of 15 s).
    """
    n_prev, n = start, start
    out = [n]
    recs = []
    for _ in range(periods):
        if mode == "naive":
            rec = math.ceil(n * need / n_prev)
        else:
            rec = need if n > n_prev else math.ceil(n * need / n_prev)
        recs.append(rec)
        if window and rec < n:
            rec = max(recs[-window:])
        n_prev, n = n, rec
        out.append(n)
    return out


def first_period_at(series, value, after=0):
    """Index of the first period at or after `after` where the series equals `value`."""
    for i, v in enumerate(series):
        if i >= after and v == value:
            return i
    return None


# ---------------------------------------------------------------------------
# 5. Dead band vs noise (illustrative noise level)
# ---------------------------------------------------------------------------
def normal_two_sided(z):
    """P(|N(0,1)| > z)."""
    return math.erfc(z / math.sqrt(2))


def out_of_band(target=60.0, sd=3.0, tolerance=0.1, syncs_per_hour=240):
    """Probability that pure noise pushes the ratio outside the dead band, and events per hour.

    Illustrative: observed utilisation = target + N(0, sd) percentage points, independent per sync.
    HPA syncs every 15 s -> 240 per hour.
    """
    if tolerance == 0:
        p = 1.0
    else:
        p = normal_two_sided(target * tolerance / sd)
    return p, p * syncs_per_hour


# ---------------------------------------------------------------------------
# 6. Hysteresis in health checks: consecutive-failure thresholds (illustrative flake rate)
# ---------------------------------------------------------------------------
def false_downs_per_hour(p_fail=0.1, fall=3, inter_s=2.0):
    """Rate of runs of `fall` consecutive spurious failures: checks/h * (1-p) * p^fall.

    Source for defaults: HAProxy fall 3, rise 2, inter 2000 ms. p_fail is illustrative.
    """
    checks = 3600 / inter_s
    return checks * (1 - p_fail) * p_fail**fall


def simulate_flaps(p_fail=0.1, fall=3, rise=2, checks=3_600_000, seed=1):
    """Monte Carlo of the fall/rise state machine; returns DOWN transitions per hour (inter 2 s)."""
    rng = random.Random(seed)
    up, fails, oks, downs = True, 0, 0, 0
    for _ in range(checks):
        bad = rng.random() < p_fail
        if up:
            fails = fails + 1 if bad else 0
            if fails >= fall:
                up, fails, oks = False, 0, 0
                downs += 1
        else:
            oks = 0 if bad else oks + 1
            if oks >= rise:
                up, oks, fails = True, 0, 0
    hours = checks * 2.0 / 3600
    return downs / hours


def detection_delay(fall, inter_s):
    """Time to mark a really dead server down: fall consecutive failed checks."""
    return fall * inter_s


# ---------------------------------------------------------------------------
# 7. Envoy outlier ejection time growth
# ---------------------------------------------------------------------------
def ejection_times(base=30, cap=300, n=10):
    """Ejection time = base_ejection_time * times ejected, capped at max_ejection_time.

    Source: Envoy outlier_detection.proto (base 30 s, max 300 s defaults).
    """
    return [min(base * i, cap) for i in range(1, n + 1)]


def envoy_recovery(base=30, cap=300, interval=10):
    """Envoy docs: about (max_ejection_time / base_ejection_time) * interval to reset the multiplier."""
    return cap / base * interval


# ---------------------------------------------------------------------------
# 8. AIMD sawtooth (Jacobson 1988: d = 0.5, u = 1)
# ---------------------------------------------------------------------------
def aimd_cycle(w_max=20):
    """Window halves to w_max/2 on loss, then grows 1 per RTT: cycle length and mean window."""
    low = w_max // 2
    rtts = w_max - low
    mean = sum(range(low, w_max + 1)) / (rtts + 1)
    return low, rtts, mean, mean / w_max


# ---------------------------------------------------------------------------
# 9. Public incident arithmetic
# ---------------------------------------------------------------------------
def slack_rate(servers=1200, minutes=14):
    """Slack 2021-01-04: tried to add 1,200 servers between 7:01 and 7:15 PST."""
    return servers / minutes


def github_ratio(disturbance_s=43, hours=24, minutes=11):
    """GitHub 2018-10-21: 43 s of lost connectivity, 24 h 11 min of degradation."""
    total = hours * 3600 + minutes * 60
    return total, total / disturbance_s


def main():
    print("== 1. HPA rule")
    print("doc example 200m/100m, 10 replicas ->", hpa_desired(10, 200, 100))
    print("doc example 50m/100m, 10 replicas ->", hpa_desired(10, 50, 100))
    lo, hi = hpa_dead_band(60, 0.1)
    print(f"dead band at target 60%, tolerance 0.1: {lo:.0f}% .. {hi:.0f}%")
    print(
        "65% observed, 10 replicas ->",
        hpa_desired(10, 65, 60),
        "(inside band, no action)",
    )
    print("70% observed, 10 replicas ->", hpa_desired(10, 70, 60))
    print("scale-up limit from 2 (per 15 s):", hpa_scale_up_limit(2, 4))
    print("scale-up limit from 10 (per 15 s):", hpa_scale_up_limit(10, 4))

    print("\n== 2. Delay budget (s)")
    for name, s, src in DELAY_SEGMENTS:
        print(f"  {name:28s} {s:4d}  [{src}]")
    total = delay_budget()
    print("  total:", total, "s; sensing part:", 15 + 15, "s")
    print("  delay in 15 s sync periods:", round(total / 15, 1))
    print(
        "  5 min window mean lag:",
        window_mean_lag(300),
        "s; 1 min:",
        window_mean_lag(60),
        "s",
    )
    n90 = ewma_samples(1 / 8, 0.9)
    n63 = ewma_samples(1 / 8, 1 - math.exp(-1))
    print(
        f"  EWMA alpha=1/8: 90% after {n90:.2f} -> {math.ceil(n90)} samples; 63.2% after {n63:.2f}"
    )

    print("\n== 3. Delayed loop stability bound K < 2 sin(pi/(2(2d+1)))")
    for d in range(8):
        km = k_max(d)
        below = peak_tail(simulate_error(km * 0.97, d, 600))
        above = peak_tail(simulate_error(km * 1.03, d, 600))
        print(
            f"  d={d}: K_max={km:.3f}  approx pi/(2d+1)={math.pi / (2 * d + 1):.3f}"
            f"  tail|e| at 0.97K={below:.2e} at 1.03K={above:.2e}"
        )
    print("  fig-04 trajectories (k = 0..15):")
    for gain, d in ((0.5, 0), (0.5, 2), (0.8, 2), (0.8, 0)):
        traj = simulate_error(gain, d, 15)
        print(f"   K={gain}, d={d}:", [round(v, 2) for v in traj])

    print("\n== 4. Ratio controller with one period of delay (need 20, start 10)")
    naive = ratio_controller(mode="naive")
    zero = ratio_controller(mode="not_ready0")
    win = ratio_controller(mode="naive", window=20, periods=40)
    print("  naive:        ", naive)
    print("  not-ready=0%: ", zero)
    print("  naive + 20-period window (first 16):", win[:16])
    back = first_period_at(win, 20, after=4)
    print(
        "  naive + window returns to 20 at period",
        back,
        "=",
        back * 15,
        "s; full:",
        win,
    )
    print("  oscillation period:", 6, "syncs =", 6 * 15, "s")

    print("\n== 5. Dead band vs noise (target 60%, noise sd 3 points, 240 syncs/h)")
    for tol in (0.0, 0.05, 0.10, 0.15):
        p, per_h = out_of_band(60, 3, tol)
        print(
            f"  tolerance {tol:.2f}: band +-{60 * tol:.0f} points, P={p * 100:.2f}%  -> {per_h:.1f} per hour"
        )

    print("\n== 6. Health-check hysteresis (p_fail 10%, inter 2 s, rise 2)")
    for fall in (1, 2, 3, 5):
        a = false_downs_per_hour(0.1, fall, 2.0)
        s = simulate_flaps(0.1, fall, 2)
        print(
            f"  fall={fall}: analytic {a:.4g}/h  simulated {s:.4g}/h  detection {detection_delay(fall, 2):.0f} s"
        )
        if fall == 5:
            print(f"    fall=5: one false ejection every {1 / s:.0f} hours")
    print(
        "  HAProxy defaults: down after 3 x 2 s =",
        detection_delay(3, 2),
        "s; up after 2 x 2 s =",
        2 * 2,
        "s",
    )
    print(
        "  K8s readiness defaults: out after 3 x 10 s =",
        3 * 10,
        "s; back after 1 x 10 s =",
        10,
        "s",
    )

    print("\n== 7. Envoy ejection times (s):", ejection_times())
    print("   multiplier reset estimate:", envoy_recovery(), "s")

    low, rtts, mean, frac = aimd_cycle(20)
    print(
        f"\n== 8. AIMD w_max 20: back to {low}, {rtts} RTTs to regrow, mean {mean:.1f} = {frac * 100:.0f}% of peak"
    )

    print("\n== 9. Incidents")
    print(f"  Slack: {slack_rate():.1f} servers per minute requested")
    total, ratio = github_ratio()
    print(f"  GitHub: {total} s of degradation = {ratio:.0f} x the 43 s disturbance")


if __name__ == "__main__":
    main()
