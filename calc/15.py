#!/usr/bin/env python3
"""CTL-15 canary statistics: every computed number used in the article and its figures.

Standard library only. Run: python3 calc/15.py
Parameters marked "illustrative" are example values chosen for the article, not measurements.
Sources for the formulas are named in each docstring:
  - NIST/SEMATECH e-Handbook 7.3.3 (two-proportion z test) and 7.2.4.2 (sample size by the
    normal approximation), Evan Miller "How Not To Run an A/B Test" (n = 16 sigma^2 / delta^2);
  - Wald (1945) SPRT thresholds a = log(beta/(1-alpha)), b = log((1-beta)/alpha);
  - Lindon & Malek, "Anytime-Valid Inference for Multinomial Count Data" (Beta/Dirichlet mixture
    posterior odds, p_n = min(p_{n-1}, 1/O_n); Theorem 4.1: the arm label of the next event of
    two Poisson processes is Bernoulli with theta proportional to traffic share x rate);
  - Spinnaker canary judge docs and Kayenta source (98% Mann-Whitney CI, tolerance 0.25,
    score = pass count / total x 100, pass threshold inclusive);
  - Spotify "Risk-aware product decisions in A/B tests with multiple metrics" (guardrail power).
Monte Carlo parts use fixed seeds, so the printed numbers are reproducible.
"""

import math
import random
from statistics import NormalDist

N01 = NormalDist()
P0 = 0.001  # baseline error rate 0.1% (illustrative, the editor's worked example)
ALPHA = 0.05
POWER = 0.80


def z(q):
    """Standard normal quantile."""
    return N01.inv_cdf(q)


# ---------------------------------------------------------------------------
# 1. Sample size and power for two proportions
# ---------------------------------------------------------------------------
def n_two_prop(p0, p1, alpha=ALPHA, power=POWER, two_sided=True):
    """Requests per arm (equal allocation) for the pooled two-proportion z test.

    Test statistic: NIST e-Handbook 7.3.3. Sample size: the same normal-approximation
    argument as NIST 7.2.4.2, carried to two samples: the variance of p1_hat - p0_hat is
    2*pbar*qbar/n under H0 and (p0*q0 + p1*q1)/n under H1, so
        n = (z_a * sqrt(2 pbar qbar) + z_b * sqrt(p0 q0 + p1 q1))^2 / (p1 - p0)^2.
    """
    za = z(1 - alpha / 2) if two_sided else z(1 - alpha)
    zb = z(power)
    pbar = (p0 + p1) / 2
    num = za * math.sqrt(2 * pbar * (1 - pbar)) + zb * math.sqrt(
        p0 * (1 - p0) + p1 * (1 - p1)
    )
    return num**2 / (p1 - p0) ** 2


def n_lehr(p0, p1):
    """Evan Miller's rule of thumb n = 16 sigma^2 / delta^2, with sigma^2 taken as the average
    Bernoulli variance of the two arms. The article does not state the design point; 16 is
    close to 2 (z_0.975 + z_0.8)^2 = 15.7, i.e. alpha 0.05 two-sided and power 0.8."""
    s2 = (p0 * (1 - p0) + p1 * (1 - p1)) / 2
    return round(16 * s2 / (p1 - p0) ** 2, 6)  # drop float noise before callers ceil()


def n_known_baseline(p0, p1, alpha=ALPHA, power=POWER):
    """Canary requests needed when the control is so large that p0 is effectively known
    (one-sample normal approximation, NIST 7.2.4.2, two-sided alpha)."""
    num = z(1 - alpha / 2) * math.sqrt(p0 * (1 - p0)) + z(power) * math.sqrt(
        p1 * (1 - p1)
    )
    return num**2 / (p1 - p0) ** 2


def mde_ratio(p0, n, alpha=ALPHA, power=POWER):
    """Smallest p1/p0 detectable with n requests per arm (bisection on n_two_prop)."""
    lo, hi = p0 * 1.0001, p0 * 1000
    for _ in range(200):
        mid = (lo + hi) / 2
        if n_two_prop(p0, mid, alpha, power) > n:
            lo = mid
        else:
            hi = mid
    return hi / p0


def minutes(n, total_rps, weight):
    """Time for one arm carrying `weight` of total traffic to collect n requests."""
    return n / (total_rps * weight) / 60


# ---------------------------------------------------------------------------
# 2. Peeking: repeated fixed-sample tests on accumulating data
# ---------------------------------------------------------------------------
def peeking_fpr(k_max, alpha=ALPHA, two_sided=True, h=0.04, width=6.0):
    """P(any of K equally spaced looks rejects | H0), K = 1..k_max.

    The cumulative z statistic at look k is S_k / sqrt(k) with S_k a sum of k iid N(0,1)
    increments (the information grows by the same amount between looks). The sub-density of
    S_k on the continuation region is propagated by numerical convolution on a grid
    (the Armitage-McPherson-Rowe recursion); grid cells cut by the boundary are weighted by
    the fraction inside, so the result is deterministic and accurate to about 0.01 point.
    """
    c = z(1 - alpha / 2) if two_sided else z(1 - alpha)
    taps = int(width / h)
    kern = [N01.pdf(i * h) * h for i in range(-taps, taps + 1)]

    def cells(k):
        hi = c * math.sqrt(k)
        lo = -hi if two_sided else -width * math.sqrt(k) - width
        weights = {}
        for i in range(math.floor(lo / h + 0.5), math.ceil(hi / h - 0.5) + 1):
            left, right = max(lo, (i - 0.5) * h), min(hi, (i + 0.5) * h)
            if right > left:
                weights[i] = (right - left) / h
        return weights

    w = cells(1)
    dens = {i: N01.pdf(i * h) * wi for i, wi in w.items()}
    out = [1 - sum(dens.values()) * h]
    for k in range(2, k_max + 1):
        new = {}
        for j, wj in cells(k).items():
            s = 0.0
            for t in range(-taps, taps + 1):
                v = dens.get(j - t)
                if v is not None:
                    s += v * kern[t + taps]
            new[j] = s * wj
        dens = new
        out.append(1 - sum(dens.values()) * h)
    return out


# ---------------------------------------------------------------------------
# 3. Wald SPRT on the sequence of error labels
# ---------------------------------------------------------------------------
def theta(ratio, share_canary=0.5):
    """Probability that the next error comes from the canary arm (Lindon & Malek Thm 4.1):
    theta = w*r / (w*r + (1-w)) with traffic share w and error-rate ratio r."""
    w = share_canary
    return w * ratio / (w * ratio + (1 - w))


def sprt_bounds(alpha=ALPHA, beta=1 - POWER):
    """Wald thresholds on the log-likelihood ratio: a = log(beta/(1-alpha)) (accept H0),
    b = log((1-beta)/alpha) (accept H1)."""
    return math.log(beta / (1 - alpha)), math.log((1 - beta) / alpha)


def sprt_increments(th0, th1):
    """Log-LR step for a canary error and for a baseline error."""
    return math.log(th1 / th0), math.log((1 - th1) / (1 - th0))


def sprt_wald_asn(th0, th1, alpha=ALPHA, beta=1 - POWER):
    """Wald's approximations to the expected number of observations (errors here),
    ignoring overshoot: E[N] = (P(accept H1) * b + P(accept H0) * a) / E[step]."""
    a, b = sprt_bounds(alpha, beta)
    up, dn = sprt_increments(th0, th1)
    e0 = th0 * up + (1 - th0) * dn
    e1 = th1 * up + (1 - th1) * dn
    asn0 = (alpha * b + (1 - alpha) * a) / e0
    asn1 = ((1 - beta) * b + beta * a) / e1
    return asn0, asn1


def sprt_sim(th_true, th0, th1, runs=100000, seed=15, alpha=ALPHA, beta=1 - POWER):
    """Simulate the SPRT on error labels. Returns (P(reject H0), mean N, 95th pct N)."""
    rng = random.Random(seed)
    a, b = sprt_bounds(alpha, beta)
    up, dn = sprt_increments(th0, th1)
    rej, ns = 0, []
    for _ in range(runs):
        s, n = 0.0, 0
        while a < s < b:
            n += 1
            s += up if rng.random() < th_true else dn
        rej += s >= b
        ns.append(n)
    ns.sort()
    return rej / runs, sum(ns) / runs, ns[int(0.95 * runs)]


def sprt_path(ratio, seed, th0=0.5, th1=2 / 3):
    """One illustrative SPRT path (log-LR after each error); holds the last value after a
    boundary is crossed. Returns (errors at stop, accepted H1?, path)."""
    rng = random.Random(seed)
    a, b = sprt_bounds()
    up, dn = sprt_increments(th0, th1)
    s, path = 0.0, [0.0]
    while a < s < b:
        s += up if rng.random() < theta(ratio) else dn
        path.append(s)
    return len(path) - 1, s >= b, path


# ---------------------------------------------------------------------------
# 4. mSPRT / always-valid p-value on the same labels (Beta mixture)
# ---------------------------------------------------------------------------
def log_beta(a, b):
    return math.lgamma(a) + math.lgamma(b) - math.lgamma(a + b)


def msprt_log_odds(x, n, th0=0.5, k=10.0):
    """Lindon & Malek eq. (4), two arms: posterior odds of a Beta(k th0, k(1-th0)) mixture
    against the point null th0 after x canary errors out of n errors."""
    a0, b0 = k * th0, k * (1 - th0)
    return (
        log_beta(a0 + x, b0 + n - x)
        - log_beta(a0, b0)
        - (x * math.log(th0) + (n - x) * math.log(1 - th0))
    )


MC_RUNS = 40000  # Monte Carlo runs for the mSPRT and naive-peek rows (4,000 left ~0.5-pt noise)


def msprt_sim(th_true, horizon, runs, seed, alpha=ALPHA, k=10.0, th0=0.5):
    """Reject when the odds reach 1/alpha with the canary share above th0 (one-sided use of a
    two-sided mixture keeps the alpha bound). Returns (P(reject within horizon), mean N of
    rejecting runs, median N of rejecting runs)."""
    rng = random.Random(seed)
    lim = math.log(1 / alpha)
    hits = []
    for _ in range(runs):
        x = 0
        for n in range(1, horizon + 1):
            x += rng.random() < th_true
            if x / n > th0 and msprt_log_odds(x, n, th0, k) >= lim:
                hits.append(n)
                break
    hits.sort()
    mean = sum(hits) / len(hits) if hits else float("nan")
    med = hits[len(hits) // 2] if hits else float("nan")
    return len(hits) / runs, mean, med


def naive_peek_sim(horizon, runs, seed, alpha=ALPHA, th0=0.5, min_n=10):
    """Repeated one-sided binomial z test after every error from the 10th on, under H0."""
    rng = random.Random(seed)
    c = z(1 - alpha)
    hit = 0
    for _ in range(runs):
        x = 0
        for n in range(1, horizon + 1):
            x += rng.random() < th0
            if n >= min_n and (x - n * th0) / math.sqrt(n * th0 * (1 - th0)) > c:
                hit += 1
                break
    return hit / runs


# ---------------------------------------------------------------------------
# 5. Many metrics
# ---------------------------------------------------------------------------
def fwer(m, alpha=ALPHA):
    """Probability that at least one of m independent null metrics is flagged."""
    return 1 - (1 - alpha) ** m


def binom_tail(m, q, kmin):
    """P(X >= kmin), X ~ Binomial(m, q)."""
    return sum(math.comb(m, i) * q**i * (1 - q) ** (m - i) for i in range(kmin, m + 1))


def kayenta_false_fail(m, q, pass_threshold=95.0):
    """One metric group, no critical metric: score = (pass count / m) * 100 and the final run
    passes when score >= pass threshold (Spinnaker judge docs). With k false flags the
    score is 100 (m-k)/m, so the run fails once k > m (1 - pass/100)."""
    allowed = math.floor(m * (1 - pass_threshold / 100) + 1e-9)
    return binom_tail(m, q, allowed + 1), allowed


def guardrail_power(m, power=POWER):
    """All m independent guardrails must be significant: joint power = power^m (Spotify)."""
    return power**m


# ---------------------------------------------------------------------------
# 6. Mann-Whitney U
# ---------------------------------------------------------------------------
def mw_n_per_arm(delta_auc, conf=0.98, power=POWER):
    """Per-arm sample size for the Mann-Whitney test to detect AUC = 0.5 + delta.
    Under H0 Var(U) = n1 n2 (n1 + n2 + 1) / 12, so with n1 = n2 = n the SD of
    AUC = U / n^2 is about sqrt(1 / (6 n)); solve delta = (z_a + z_b) * SD."""
    za = z(1 - (1 - conf) / 2)
    return (za + z(power)) ** 2 / (6 * delta_auc**2)


def mw_mde_auc(n, conf=0.98, power=POWER):
    """Smallest detectable AUC shift with n points per arm (inverse of mw_n_per_arm)."""
    za = z(1 - (1 - conf) / 2)
    return (za + z(power)) * math.sqrt(1 / (6 * n))


def tail_auc(f):
    """A fraction f of canary requests move above every baseline value: AUC = 0.5 + f/2."""
    return 0.5 + f / 2


def kayenta_band_threshold(conf=0.98, tol=0.25):
    """Kayenta flags High when the CI lower bound > tol * |estimate|. With a symmetric CI
    (estimate - z SE), that needs estimate > z SE / (1 - tol). Normal approximation."""
    zc = z(1 - (1 - conf) / 2)
    return zc / (1 - tol), zc


def mw_ar1_fpr(rho, n=60, runs=4000, seed=15, conf=0.98):
    """Monte Carlo (illustrative): both arms are AR(1) series of n per-interval points with
    lag-1 correlation rho and no real difference; Mann-Whitney with the normal approximation
    at the 98% level. Returns the false flag rate (either direction)."""
    rng = random.Random(seed)
    zc = z(1 - (1 - conf) / 2)
    mu = n * n / 2
    sd = math.sqrt(n * n * (2 * n + 1) / 12)
    s = math.sqrt(1 - rho * rho)

    def series():
        x, out = rng.gauss(0, 1), []
        for _ in range(n):
            out.append(x)
            x = rho * x + s * rng.gauss(0, 1)
        return out

    hit = 0
    for _ in range(runs):
        a, b = series(), series()
        pooled = sorted([(v, 0) for v in a] + [(v, 1) for v in b])
        r_a = sum(i + 1 for i, (_, g) in enumerate(pooled) if g == 0)
        u = r_a - n * (n + 1) / 2
        hit += abs((u - mu) / sd) > zc
    return hit / runs


# ---------------------------------------------------------------------------
def main():
    p1 = 2 * P0
    print("== 1. sample size, p0 = 0.1% -> p1 = 0.2%, alpha 0.05, power 0.8")
    n2 = n_two_prop(P0, p1)
    n1s = n_two_prop(P0, p1, two_sided=False)
    print(f"z(0.975) {z(0.975):.4f}  z(0.95) {z(0.95):.4f}  z(0.8) {z(0.8):.4f}")
    print(f"two-sided n per arm {math.ceil(n2):,}  total {2 * math.ceil(n2):,}")
    print(f"one-sided n per arm {math.ceil(n1s):,}")
    print(
        f"expected baseline errors {math.ceil(n2) * P0:.1f}, canary errors {math.ceil(n2) * p1:.1f}"
    )
    print(
        f"Lehr 16 s^2/d^2 per arm {math.ceil(n_lehr(P0, p1)):,}"
        f"  diff vs exact {(math.ceil(n_lehr(P0, p1)) / math.ceil(n2) - 1) * 100:.1f}%"
        f"  coefficient 2(z0.975+z0.8)^2 = {2 * (z(0.975) + z(0.8)) ** 2:.1f}"
    )
    nk = n_known_baseline(P0, p1)
    print(f"known-baseline canary n {math.ceil(nk):,}  ratio {n2 / nk:.2f}")

    print("\n== 1b. doubling vs baseline error rate (two-sided)")
    for p in (0.0001, 0.001, 0.01, 0.05):
        n = n_two_prop(p, 2 * p)
        print(
            f"p0 {p * 100:g}%  n per arm {math.ceil(n):,}  expected baseline errors {n * p:.1f}"
        )

    print(
        "\n== 1c. lift vs n per arm at p0 = 0.1%, and minutes at canary 5% + baseline 5%"
    )
    for r in (1.2, 1.5, 2, 5):
        n = math.ceil(n_two_prop(P0, r * P0))
        t = [minutes(n, R, 0.05) for R in (100, 1000, 10000)]
        print(
            f"x{r:g}  n {n:,}  min @100 {t[0]:.1f}  @1000 {t[1]:.1f}  @10000 {t[2]:.1f}"
        )

    print("\n== 1d. minimum detectable ratio (p0 0.1%, 1,000 req/s, 5% per arm)")
    for mins in (1, 10, 30, 60):
        n = 1000 * 0.05 * 60 * mins
        print(f"{mins} min  n {n:,.0f}  MDE x{mde_ratio(P0, n):.2f}")

    print(
        f"n 10,000 per arm (about 20 errors in both arms): MDE x{mde_ratio(P0, 10000):.2f}"
    )

    print("\n== 2. peeking: K equally spaced looks, nominal two-sided 5%")
    fpr = peeking_fpr(100)
    for k in (1, 2, 3, 5, 10, 18, 20, 50, 100):
        print(f"K {k:3d}  FPR {fpr[k - 1] * 100:.1f}%")
    f1 = peeking_fpr(10, alpha=0.01)
    print(f"nominal 1%, 10 looks: {f1[9] * 100:.1f}%")
    f18 = peeking_fpr(18, alpha=0.01, two_sided=False)
    print(
        f"one-sided 1%, 3 looks: {f18[2] * 100:.2f}%  18 looks (growing lookback): {f18[17] * 100:.1f}%"
    )
    print(
        f"one-sided 1%, 18 independent windows (sliding): {(1 - 0.99**18) * 100:.1f}%"
    )

    print("\n== 3. Wald SPRT on error labels, equal traffic, H0 ratio 1, H1 ratio 2")
    th0, th1 = theta(1), theta(2)
    a, b = sprt_bounds()
    up, dn = sprt_increments(th0, th1)
    print(
        f"theta0 {th0:.4f} theta1 {th1:.4f}  a {a:.4f} b {b:.4f}  step +{up:.4f} / {dn:.4f}"
    )
    asn0, asn1 = sprt_wald_asn(th0, th1)
    print(f"Wald ASN errors: H0 {asn0:.1f}  H1 {asn1:.1f}")
    print(
        f"  -> requests per arm: H0 {asn0 / (2 * P0):,.0f}  H1 {asn1 / (P0 + p1):,.0f}"
    )
    for r in (1, 1.5, 2, 3):
        pw, mean_n, p95 = sprt_sim(theta(r), th0, th1, seed=15 + int(r * 10))
        lam = P0 * (1 + r)
        print(
            f"sim ratio {r:g}: P(fail canary) {pw * 100:.1f}%  mean errors {mean_n:.1f}"
            f"  p95 {p95}  mean requests/arm {mean_n / lam:,.0f}"
        )
    for r, seed in ((2, 10), (1, 110)):
        n, h1, path = sprt_path(r, seed)
        pts = [round(path[min(i, n)], 2) for i in range(0, 45, 5)]
        print(
            f"path ratio {r:g} seed {seed}: stops at error {n} ({'H1' if h1 else 'H0'}) x=0..40 step 5: {pts}"
        )
    nfix_err = math.ceil(n1s) * (P0 + p1)
    print(
        f"one-sided fixed n per arm {math.ceil(n1s):,} -> expected errors under H1 {nfix_err:.1f}"
    )

    print("\n== 4. mSPRT (Beta(5,5) mixture, k = 10) on the same labels")
    for k in (4, 10, 20, 100):
        pw, mean_n, med = msprt_sim(theta(2), 2000, MC_RUNS, 151, k=k)
        print(
            f"k {k:4d}: ratio 2 detect {pw * 100:.1f}%  mean errors {mean_n:.1f}  median {med}"
        )
    for r, seed in ((1.5, 152), (2, 151), (3, 156), (5, 157)):
        pw, mean_n, med = msprt_sim(theta(r), 2000, MC_RUNS, seed)
        lam = P0 * (1 + r)
        print(
            f"k 10 ratio {r:g}: detect {pw * 100:.1f}%  mean errors {mean_n:.1f}  median {med}"
            f"  mean requests/arm {mean_n / lam:,.0f}"
        )
    fp, _, _ = msprt_sim(theta(1), 2000, MC_RUNS, 153)
    print(f"H0 false rejection within 2000 errors: {fp * 100:.2f}%")
    nv = naive_peek_sim(2000, MC_RUNS, 154)
    print(
        f"naive one-sided 5% z test after every error (n>=10), 2000 errors: {nv * 100:.1f}%"
    )
    nv300 = naive_peek_sim(300, MC_RUNS, 155)
    print(f"naive, 300 errors: {nv300 * 100:.1f}%")

    print("\n== 5. many metrics")
    for m in (1, 5, 10, 20, 40):
        bon = 1 - (1 - ALPHA / m) ** m
        print(
            f"m {m:2d}  FWER {fwer(m) * 100:.1f}%  Bonferroni {bon * 100:.1f}%  alpha/m {ALPHA / m:.4f}"
        )
    for m in (5, 10, 12, 19, 20, 21, 40):
        pf, allowed = kayenta_false_fail(m, 0.02)
        print(
            f"Kayenta pass 95, m {m:2d}: tolerated flags {allowed}  false fail {pf * 100:.1f}%"
        )
    q_band = 2 * (
        1 - N01.cdf(z(0.99) / 0.75)
    )  # two-sided flag rate with the 0.25 band, see section 4.3
    pf, allowed = kayenta_false_fail(19, q_band)
    print(
        f"with the 4.3 tolerance band (per-metric q {q_band * 100:.3f}%), m 19: false fail {pf * 100:.1f}%"
    )
    for m in (5, 10):
        adj = (1 - (1 - POWER) / m) ** m
        print(
            f"guardrails {m}: joint power {guardrail_power(m) * 100:.1f}%  with beta/m {adj * 100:.1f}%"
        )

    print("\n== 6. Mann-Whitney")
    print(
        f"tail 1% moved up: AUC {tail_auc(0.01):.3f}  n per arm {math.ceil(mw_n_per_arm(0.005)):,}"
    )
    print(
        f"tail 10% moved up: AUC {tail_auc(0.10):.3f}  n per arm {math.ceil(mw_n_per_arm(0.05)):,}"
    )
    print(f"60 points per arm: MDE AUC 0.5 + {mw_mde_auc(60):.3f}")
    print(f"50 points per arm: MDE AUC 0.5 + {mw_mde_auc(50):.3f}")
    thr, zc = kayenta_band_threshold()
    tail = 1 - N01.cdf(thr)
    ratio = ((thr + z(POWER)) / (zc + z(POWER))) ** 2
    x, n, k = 60, 90, 10
    lo = log_beta(k / 2 + x, k / 2 + n - x) - log_beta(k / 2, k / 2) - n * math.log(0.5)
    print(
        f"runbook example: 60 of 90 errors from canary -> always-valid p {min(1, math.exp(-lo)):.4f}"
    )
    print(
        f"98% CI z {zc:.4f}; with 0.25 band need estimate > {thr:.2f} SE;"
        f" one-sided null flag {tail * 100:.2f}% (vs 1%); sample cost x{ratio:.2f}"
    )
    for rho in (0.0, 0.5, 0.8):
        print(
            f"AR(1) rho {rho}: MW false flag {mw_ar1_fpr(rho) * 100:.1f}% (nominal 2%)"
        )


if __name__ == "__main__":
    main()
