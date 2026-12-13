#!/usr/bin/env python3
"""CTL-14 progressive delivery controllers: every computed number used in the article and its figures.

Standard library only. Run: python3 calc/14.py
Parameters marked "illustrative" are example values chosen for the article, not measurements.
Documented behaviour is cited in each docstring:
  - Flagger docs (usage/deployment-strategies, usage/metrics) and source v1.45.0
    (pkg/controller/scheduler.go, pkg/apis/flagger/v1beta1/canary.go);
  - Argo Rollouts docs (features/canary, features/analysis) and source v1.10.2
    (utils/replicaset/canary.go, analysis/analysis.go, utils/defaults/defaults.go);
  - Google SRE Workbook "Canarying Releases"; Stripe RCA 2019-07-10; SEC order 34-70694 (Knight).
"""

import math
from fractions import Fraction

R_TOTAL = 1000.0  # total service traffic, req/s (illustrative)
P_STABLE = 0.001  # stable version error rate, 0.1% (illustrative)
P_BAD = 0.05  # bad canary error rate, 5% (illustrative)
W_RATE = 200.0  # writes per second for the mixed-version data example (illustrative)


# ---------------------------------------------------------------------------
# 1. Loop timing: how long a controller needs to promote or to roll back
# ---------------------------------------------------------------------------
def flagger_times(interval_min, max_weight, step_weight, threshold):
    """Flagger: minimum analysis time = interval * (maxWeight / stepWeight);
    time to roll back when every check fails = interval * threshold.

    Source: Flagger docs, usage/deployment-strategies ("You can determine the minimum time ...").
    The failed-check counter is cumulative over one analysis (scheduler.go only resets it when a
    new analysis starts), and the rollback fires when FailedChecks >= threshold.
    """
    return interval_min * (max_weight / step_weight), interval_min * threshold


def argo_abort_time(interval_min, failure_limit, start_min=0.0):
    """Argo Rollouts: the first measurement runs as soon as the AnalysisRun starts (no initialDelay),
    then one every `interval`. The metric fails when failed > failureLimit (analysis.go), so the
    (failureLimit+1)-th failed measurement aborts. If the canary is bad from the start of the run:
    abort at start + failureLimit * interval. If the regression begins just after a measurement,
    one more interval is added (worst case).
    """
    best = start_min + failure_limit * interval_min
    return best, best + interval_min


def argo_error_abort_seconds(limit=4, retry_s=10):
    """Metric provider unreachable: errors are retried every DefaultErrorRetryInterval = 10 s
    (analysis.go) and the metric becomes Error when consecutive errors > consecutiveErrorLimit
    (default 4, defaults.go). Error aborts the rollout like Failed (rollout/analysis.go).
    The (limit+1)-th error lands limit * retry_s seconds after the first one.
    """
    return limit * retry_s


# ---------------------------------------------------------------------------
# 2. Exposure: bad requests served before the controller aborts
# ---------------------------------------------------------------------------
def exposure(segments, rate=R_TOTAL, p_bad=P_BAD):
    """Bad responses served by the canary = sum(weight * rate * p_bad * seconds) over the
    segments [(weight, minutes), ...] before the abort. Illustrative R = 1000 req/s, p = 5%."""
    return sum(w * rate * p_bad * m * 60 for w, m in segments)


def exposure_table():
    """Four illustrative configurations, the canary returns 5% errors from its first second.

    A  Flagger interval 1m, stepWeight 10, threshold 5: halted at 10% for 1m * 5.
    B  Flagger docs example interval 1m, stepWeight 2, threshold 10: halted at 2% for 10 min.
    C  Argo docs background-analysis example (20/40/60/80% with 10 min pauses, startingStep 2,
       interval 5m) with a canary-only query and failureLimit 3: analysis starts at 10 min,
       measurements at 10/15/20/25 min, the 4th failure aborts at 25 min.
       Weight 20% for 0-10, 40% for 10-20, 60% for 20-25.
    D  Argo inline analysis at setWeight 5 after a 5 min pause, failureLimit 0: one failed
       measurement aborts; 5% for 5 min.
    """
    rows = {
        "A": [(0.10, flagger_times(1, 50, 10, 5)[1])],
        "B": [(0.02, flagger_times(1, 50, 2, 10)[1])],
        "C": [(0.20, 10), (0.40, 10), (0.60, 5)],
        "D": [(0.05, 5)],
    }
    out = {}
    for k, seg in rows.items():
        minutes = sum(m for _, m in seg)
        out[k] = (minutes, exposure(seg), exposure(seg, rate=W_RATE, p_bad=1.0))
    return out


# ---------------------------------------------------------------------------
# 3. Dilution: a service-wide success-rate query hides the canary
# ---------------------------------------------------------------------------
def overall_error(w, p_canary, p_stable=P_STABLE):
    """Service-wide error rate = w * p_canary + (1 - w) * p_stable."""
    return w * p_canary + (1 - w) * p_stable


def canary_error_to_trip(w, success_threshold=0.95, p_stable=P_STABLE):
    """Canary error rate needed before a service-wide success-rate check (>= 95%, the Argo
    Rollouts docs example) fails: (1 - S - (1 - w) p0) / w. Values above 100% mean never."""
    return (1 - success_threshold - (1 - w) * p_stable) / w


# ---------------------------------------------------------------------------
# 4. Sample size per check and false / missed aborts (Flagger absolute threshold)
# ---------------------------------------------------------------------------
def poisson_sf(k, lam):
    """P(X >= k) for X ~ Poisson(lam)."""
    if k <= 0:
        return 1.0
    term, cdf = math.exp(-lam), 0.0
    for i in range(k):
        if i > 0:
            term *= lam / i
        cdf += term
    return max(0.0, 1.0 - cdf)


def check_fail_prob(rate, weight, p_err, min_success=0.99, window_s=60):
    """One Flagger request-success-rate check over a 1 min window fails when the canary's
    success rate < 99% (docs example thresholdRange.min 99), i.e. errors > 1% of n.
    n = weight * rate * window; errors ~ Poisson(n * p_err)."""
    n = weight * rate * window_s
    # smallest error count that breaks the threshold; exact rational arithmetic avoids
    # 0.01 * 300 = 3.0000000000000027 style drift
    k = math.floor((1 - Fraction(str(min_success))) * Fraction(str(n))) + 1
    return n, poisson_sf(k, n * p_err)


def p_abort(rate, p_err, threshold, weights=(0.1, 0.2, 0.3, 0.4, 0.5)):
    """Probability that Flagger rolls back before passing all steps.

    Model (illustrative): stepWeight 10, maxWeight 50, one check per step; a failed check halts
    advancement (weight stays) and adds 1 to the cumulative counter; rollback when the counter
    reaches `threshold` (scheduler.go). DP over (step, failures).
    """
    probs = [check_fail_prob(rate, w, p_err)[1] for w in weights]
    state = {0: 1.0}  # failures so far -> probability of being at the current step
    aborted = 0.0
    for f in probs:
        nxt = {}
        for j, pj in state.items():
            # number of failures at this step before the success: geometric, capped by threshold
            stay = 1.0
            for extra in range(threshold - j):
                prob_pass_here = stay * (1 - f)
                nxt[j + extra] = nxt.get(j + extra, 0.0) + pj * prob_pass_here
                stay *= f
            aborted += pj * stay
        state = nxt
    return aborted


RATES = (20, 50, 100, 200, 500, 1000)


P_GOOD_NOISY = 0.005  # good canary on a noisy service: 0.5% errors (illustrative)
P_REGRESS = 0.009  # regressed canary: 0.9% errors, 1.8x, still under the 1% threshold (illustrative)


def abort_curves():
    """Rollback probability vs total traffic for threshold k = 1 (Flagger default when unset,
    GetAnalysisThreshold) and k = 3, for a good canary and a 1.8x regression."""
    return {
        (name, k): [p_abort(r, p, k) for r in RATES]
        for name, p in (("good", P_GOOD_NOISY), ("bad", P_REGRESS))
        for k in (1, 3)
    }


# ---------------------------------------------------------------------------
# 5. Replica-ratio canary weights (Argo Rollouts basic canary, no traffic router)
# ---------------------------------------------------------------------------
def basic_canary_counts(spec_replicas, weight, max_surge, max_weight=100):
    """Re-implementation of approximateWeightedCanaryStableReplicaCounts (canary.go, v1.10.2):
    candidates ceil/floor of replicas*weight with total = replicas or replicas+1 (if maxSurge>0);
    zero canary not allowed for weight 1-99 with 2+ pods; pick the smallest |actual - desired|,
    ceiling on ties. Returns (canary, stable, actual weight %)."""
    if spec_replicas == 0:
        return 0, 0, 0.0
    ceil_c = math.ceil(spec_replicas * weight / max_weight)
    floor_c = math.floor(spec_replicas * weight / max_weight)

    def tied(total):
        return math.modf(total * weight / max_weight)[0] == 0.5

    zero_ok = weight in (0, max_weight) or (spec_replicas == 1 and max_surge == 0)
    opts = []
    if ceil_c < spec_replicas or zero_ok:
        opts.append((ceil_c, spec_replicas))
    if not tied(spec_replicas) and (floor_c != 0 or zero_ok):
        opts.append((floor_c, spec_replicas))
    if max_surge > 0:
        opts.append((ceil_c, spec_replicas + 1))
        if not tied(spec_replicas + 1) and (floor_c != 0 or zero_ok):
            opts.append((floor_c, spec_replicas + 1))

    def delta(o):
        return abs(o[0] * max_weight / o[1] - weight)

    best = opts[0]
    for o in opts[1:]:
        if delta(o) < delta(best):
            best = o
    c, total = best
    return c, total - c, 100.0 * c / total


def surge_25(replicas):
    """maxSurge '25%' rounds up (resolveFenceposts, like a Deployment)."""
    return math.ceil(replicas * 0.25)


# ---------------------------------------------------------------------------
# 6. Public incidents: durations and fractions from the official documents
# ---------------------------------------------------------------------------
def minutes(a, b):
    ha, ma = map(int, a.split(":"))
    hb, mb = map(int, b.split(":"))
    return (hb * 60 + mb) - (ha * 60 + ma)


def stripe():
    """Stripe RCA 2019-07-10 (UTC): first degradation 16:35-17:02, rollback of the election
    protocol 20:42, second degradation 21:14-22:47, configuration fix rolled out 22:34."""
    first = minutes("16:35", "17:02")
    second = minutes("21:14", "22:47")
    latent = minutes("20:42", "21:14")
    fix = minutes("21:26", "22:34")
    return first, second, second - first, latent, fix


def knight():
    """SEC order 34-70694: 1 of 8 SMARS servers missed the new code; the rollback removed the
    new code from the other 7, so all 8 ran the old Power Peg path."""
    return 1 / 8 * 100, 8 / 8 * 100


def main():
    print("== 1. Loop timing ==")
    p, r = flagger_times(1, 50, 2, 10)
    print(
        f"Flagger docs example interval 1m, maxWeight 50, stepWeight 2, threshold 10: promote >= {p:.0f} min, rollback {r:.0f} min"
    )
    p, r = flagger_times(1, 50, 10, 5)
    print(
        f"Flagger illustrative interval 1m, stepWeight 10, threshold 5: promote >= {p:.0f} min, rollback {r:.0f} min"
    )
    b, w = argo_abort_time(5, 3)
    print(
        f"Argo interval 5m, failureLimit 3: abort after {b:.0f} min (bad from start) to {w:.0f} min (worst)"
    )
    b, w = argo_abort_time(5, 3, start_min=10)
    print(
        f"  same with startingStep at 10 min: abort at {b:.0f} min after rollout start"
    )
    print(
        f"Argo provider errors: 5th consecutive error {argo_error_abort_seconds()} s after the first"
    )
    steps = 4 * 10
    print(
        f"Argo docs example steps 20/40/60/80 with 10 min pauses: {steps} min before full promotion"
    )

    print(
        "\n== 2. Exposure before abort (R=1000 req/s, canary 5% errors; writes 200/s) =="
    )
    tab = exposure_table()
    for k, (m, bad, writes) in tab.items():
        print(
            f"  {k}: {m:.0f} min, bad responses {bad:,.0f}, new-version writes {writes:,.0f}"
        )
    print(
        f"  ratio C/B = {tab['C'][1] / tab['B'][1]:.0f}x, C/A = {tab['C'][1] / tab['A'][1]:.0f}x"
    )

    print("\n== 3. Dilution (stable 0.1% errors, service-wide success >= 95%) ==")
    print(
        f"Workbook: 5% canary at 20% errors -> overall {overall_error(0.05, 0.20, 0) * 100:.0f}%"
    )
    for w in (0.05, 0.10, 0.20, 0.40, 0.80):
        print(
            f"  weight {w * 100:.0f}%: canary error to trip = {canary_error_to_trip(w) * 100:.1f}%"
        )
    for w in (0.40, 0.80):
        print(
            f"  5% canary at weight {w * 100:.0f}%: service success {(1 - overall_error(w, P_BAD)) * 100:.2f}%"
        )

    print(
        "\n== 4. Sample size and abort probability (Flagger, success >= 99%, 1 min checks) =="
    )
    for rate, w in ((50, 0.05), (50, 0.10), (2000, 0.05)):
        n, f = check_fail_prob(rate, w, P_GOOD_NOISY)
        kmin = math.floor(0.01 * n) + 1
        print(
            f"  R={rate} req/s weight {w * 100:.0f}%: n={n:.0f}, fails at >= {kmin} errors, "
            f"expected {n * P_GOOD_NOISY:.2f} at 0.5% -> P(check fails)={f * 100:.1f}%"
        )
    curves = abort_curves()
    print("  R:              " + " ".join(f"{x:>6}" for x in RATES))
    for (name, k), ys in curves.items():
        print(f"  {name} k={k} %:     " + " ".join(f"{y * 100:6.1f}" for y in ys))
    print(
        f"  case 5.3: regression at 50 req/s, k=10: caught {p_abort(50, P_REGRESS, 10) * 100:.2f}%"
    )
    print(
        f"  regression at 1000 req/s, k=1: released with probability {(1 - curves[('bad', 1)][-1]) * 100:.1f}%"
    )
    print("\n== 5. Replica-ratio weights (basic canary, maxSurge 25%) ==")
    print("  doc check 10 replicas setWeight 41:", basic_canary_counts(10, 41, 3)[:2])
    print("  doc check 10 replicas setWeight 10:", basic_canary_counts(10, 10, 3)[:2])
    for n in (3, 4, 5, 10):
        cells = []
        for w in (5, 10, 20, 50):
            c, s, a = basic_canary_counts(n, w, surge_25(n))
            cells.append(f"{w}%->{c}/{s}={a:.1f}%")
        print(f"  replicas {n}: " + "  ".join(cells))
    ratios = [
        basic_canary_counts(n, w, surge_25(n))[2] / w for n in (3, 4) for w in (5, 10)
    ]
    print(
        f"  actual / written weight for 3-4 replicas at setWeight 5-10: {min(ratios):.0f}x to {max(ratios):.0f}x"
    )

    print("\n== 6. Incidents ==")
    f1, f2, d, lat, fix = stripe()
    print(
        f"Stripe: first {f1} min, second {f2} min, second longer by {d} min; rollback->second outage {lat} min; config fix took {fix} min"
    )
    a, b = knight()
    print(
        f"Knight: share of servers on the bad path {a:.1f}% before rollback, {b:.0f}% after"
    )
    print(
        f"Kayenta: 1 h interval at 1 min resolution gives {60} points (>= 50 required); lifetime 3 h = {3} intervals"
    )


if __name__ == "__main__":
    main()
