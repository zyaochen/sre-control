#!/usr/bin/env python3
"""Recompute the control-engineering arithmetic used in the book (CTL-22 lists every formula).

  python3 tools/arith.py little 200 0.05              # 200 req/s, 50 ms -> 10 in flight
  python3 tools/arith.py mm1 0.9 10                   # rho=0.9, S=10 ms -> mean & p99 sojourn
  python3 tools/arith.py mmc 8 0.8 10                 # 8 servers, rho=0.8, S=10 ms -> P(wait), E[W]
  python3 tools/arith.py fanout 0.01 100              # 1% slow leaves, fan-out 100
  python3 tools/arith.py kmax 2                       # loop delay 2 periods -> largest stable gain
  python3 tools/arith.py ewma 0.125 0.9               # alpha=1/8 -> samples to move 90%
  python3 tools/arith.py hpa 10 90 60                 # 10 pods at 90% vs target 60% -> desired
  python3 tools/arith.py retry 0.5 3 3                # p_fail=0.5, 3 retries/layer, 3 layers
  python3 tools/arith.py retry 0.5 3 3 0.1            # ... with a 10% retry budget per layer
  python3 tools/arith.py tokens 0.1                   # gRPC retry throttling token_ratio=0.1
  python3 tools/arith.py throttle 1000 300 2          # SRE client throttling: requests, accepts, K
  python3 tools/arith.py codel 10 100                 # CoDel: first 10 drops, interval 100 ms
  python3 tools/arith.py falsetrip 10 0.5 0.2 100     # window 10, trip at 50%, true 20%, 100 clients
  python3 tools/arith.py eject 0.6 0.25               # rho0=60%, eject 25% -> survivor load
  python3 tools/arith.py ejecttime 30 300 12          # Envoy ejection times, base 30 s, cap 300 s
  python3 tools/arith.py headroom 4000 10 240 0.1     # reactive scaler: L0, ramp/s, ready s, band
  python3 tools/arith.py forecast 4000 100 16 0.99    # mean, 1-step sd, horizon steps, quantile
  python3 tools/arith.py backoff 0.005 1000 20        # workqueue per-item backoff, 20 failures
  python3 tools/arith.py bucket 1000 10 100           # 1000 items via 10 qps / burst 100 bucket
  python3 tools/arith.py lease 15 10 2                # leader election: lease, renew, retry (s)
  python3 tools/arith.py catch 0.01 0.95              # poison on 1% of targets, 95% catch
  python3 tools/arith.py samplesize 0.001 0.002       # canary: baseline 0.1% vs 0.2% per arm
  python3 tools/arith.py sprt 0.05 0.2                # Wald SPRT thresholds for alpha, beta
  python3 tools/arith.py fwer 20 0.05                 # 20 independent metrics at alpha=0.05
  python3 tools/arith.py flagger 1 50 10 5            # interval, maxWeight, stepWeight, threshold
  python3 tools/arith.py powercap 0.1 0.5             # shed 10% server power, CPU dynamic share 50%
  python3 tools/arith.py straggler 1320 1980 0.8 512  # 1 GPU at 1320/1980 MHz, 80% comp, 512 GPUs
  python3 tools/arith.py daly 3 180 6                 # save 3m, MTBF 180m, restart 6m -> Young/Daly
  python3 tools/arith.py quarantine 124 4             # 124 needed + 4 spares, 1 unquarantined bad node
  python3 tools/arith.py flaps 0.1 3 2 10             # health checks: q_fail, down, up, interval s

Standard library only.
"""

import math
import sys
from statistics import NormalDist

N01 = NormalDist()


def little(lam, w):
    """Little's law L = lambda * W."""
    return lam * w


def mm1(rho, s, q=0.99):
    """M/M/1 mean sojourn S/(1-rho) and quantile -ln(1-q) * S/(1-rho)."""
    if not 0 <= rho < 1:
        raise ValueError("utilization must be in [0, 1)")
    mean = s / (1 - rho)
    return mean, -math.log(1 - q) * mean


def erlang_c(c, rho):
    """M/M/c probability of waiting (Erlang C) via the stable Erlang B recursion."""
    if not 0 <= rho < 1:
        raise ValueError("utilization must be in [0, 1)")
    a = c * rho
    b = 1.0
    for k in range(1, c + 1):
        b = a * b / (k + a * b)
    return b / (1 - rho * (1 - b))


def mmc_wait(c, rho, s):
    """M/M/c mean waiting time Pi_W / (1 - rho) * S / c."""
    return erlang_c(c, rho) / (1 - rho) * s / c


def fanout(p, n, q=0.99):
    """P(at least one of n leaves slow) and leaf quantile needed for the root to meet q."""
    return 1 - (1 - p) ** n, q ** (1.0 / n)


def k_max(d):
    """Largest stable gain of e[k+1] = e[k] - K e[k-d]: 2 sin(pi / (2 (2d + 1)))."""
    if d < 0:
        raise ValueError("delay must be >= 0")
    return 2 * math.sin(math.pi / (2 * (2 * d + 1)))


def ewma_samples(alpha, fraction=0.9):
    """Samples for an EWMA to move `fraction` of a step: (1-alpha)^n <= 1-fraction."""
    return math.log(1 - fraction) / math.log(1 - alpha)


def hpa_desired(current, metric, target, tolerance=0.1):
    """Kubernetes HPA: ceil(current * metric / target), no action within the tolerance band."""
    ratio = metric / target
    if abs(ratio - 1.0) <= tolerance:
        return current
    return math.ceil(current * ratio)


def layered_attempts(p_fail, retries, layers, budget=None):
    """Expected bottom-layer attempts per top-level call and the failure rate passed up.

    Per layer S(p) = 1 + p + ... + p^r, capped at 1 + budget when a retry budget applies.
    """
    mult, p = 1.0, p_fail
    for _ in range(layers):
        raw = sum(p**i for i in range(retries + 1))
        if budget is None or raw <= 1.0 + budget:
            tries, p_next = raw, p ** (retries + 1)
        else:
            tries = 1.0 + budget
            scale = budget / (raw - 1.0)
            p_next = p * ((1.0 - scale) + scale * p**retries)
        mult *= tries
        p = p_next
    return mult, p


def token_breakeven(token_ratio):
    """gRPC retry throttling: failure rate above which tokens drain, f = r / (1 + r)."""
    return token_ratio / (1 + token_ratio)


def throttle_drop(requests, accepts, k=2.0):
    """Google SRE client-side throttling: max(0, (requests - K*accepts) / (requests + 1))."""
    return max(0.0, (requests - k * accepts) / (requests + 1.0))


def codel_schedule(n_drops, interval_ms=100.0):
    """CoDel control law (RFC 8289): spacing INTERVAL/sqrt(count) and cumulative time."""
    t, out = 0.0, []
    for count in range(1, n_drops + 1):
        spacing = interval_ms / math.sqrt(count)
        t += spacing
        out.append((count, spacing, t))
    return out


def false_trip(n_calls, threshold, p, clients):
    """Count-based breaker: P(trip) for one client and P(any of `clients` trips) per window."""
    k_min = math.ceil(n_calls * threshold)
    single = sum(
        math.comb(n_calls, k) * p**k * (1 - p) ** (n_calls - k)
        for k in range(k_min, n_calls + 1)
    )
    return k_min, single, 1 - (1 - single) ** clients


def ejection(rho0, e, safe=0.85):
    """Survivor utilization rho0/(1-e), the ejection share that saturates, and the safe share."""
    if not 0 <= e < 1:
        raise ValueError("ejected share must be in [0, 1)")
    return rho0 / (1 - e), 1 - rho0, max(0.0, 1 - rho0 / safe)


def ejection_times(base_s, max_s, n):
    """Envoy outlier detection: k-th consecutive ejection lasts min(k*base, max(base, max))."""
    return [min(k * base_s, max(base_s, max_s)) for k in range(1, n + 1)]


def reactive_headroom(l0, ramp, t_ready, deadband=0.0):
    """Standing headroom h = deadband + ramp*t_ready/l0 and the highest safe utilization."""
    h = deadband + ramp * t_ready / l0
    return h, 1.0 / (1.0 + h)


def forecast_buffer(mean, sigma1, h, q=0.99):
    """Naive h-step forecast sd sigma1*sqrt(h), buffer z_q*sd, and buffer / mean."""
    sd = sigma1 * math.sqrt(h)
    b = N01.inv_cdf(q) * sd
    return sd, b, b / mean


def item_backoff(base_s, cap_s, failures):
    """client-go per-item backoff min(cap, base*2^k) after k failures; first k hitting the cap."""
    delay = min(cap_s, base_s * 2**failures)
    first_cap = math.ceil(math.log2(cap_s / base_s))
    return delay, first_cap


def bucket_tail(n_items, qps, burst):
    """Delay of the last of n items re-queued through a token bucket (qps, burst)."""
    return max(0, n_items - burst) / qps


def lease_margin(lease_s, renew_s, retry_s):
    """Leader election: old leader stops by D+R; margin L-(D+R); tolerated clock skew L/(D+R)."""
    stop = renew_s + retry_s
    return stop, lease_s - stop, lease_s / stop


def canary_catch(q, p):
    """Smallest canary n with 1 - (1-q)^n >= p."""
    return math.ceil(math.log(1 - p) / math.log(1 - q))


def sample_size(p0, p1, alpha=0.05, power=0.8):
    """Requests per arm for a two-sided pooled two-proportion z test."""
    za, zb = N01.inv_cdf(1 - alpha / 2), N01.inv_cdf(power)
    pbar = (p0 + p1) / 2
    num = za * math.sqrt(2 * pbar * (1 - pbar)) + zb * math.sqrt(
        p0 * (1 - p0) + p1 * (1 - p1)
    )
    return num**2 / (p1 - p0) ** 2


def sprt_bounds(alpha, beta):
    """Wald SPRT log-likelihood thresholds: accept H0 below log(b/(1-a)), H1 above log((1-b)/a)."""
    return math.log(beta / (1 - alpha)), math.log((1 - beta) / alpha)


def fwer(m, alpha):
    """Family-wise false alarm rate of m independent tests, and the Bonferroni alpha."""
    return 1 - (1 - alpha) ** m, alpha / m


def flagger_times(interval, max_weight, step_weight, threshold):
    """Flagger: minimum promotion time interval*max/step; rollback time interval*threshold."""
    return interval * (max_weight / step_weight), interval * threshold


def powercap(x, dyn, mem=0.0):
    """DVFS model: shed x of server power with dynamic share dyn; s^3 = 1 - x/dyn.

    Returns (relative clock s, throughput loss) or None when x exceeds the dynamic share.
    """
    s3 = 1 - x / dyn
    if s3 <= 0:
        return None
    s = s3 ** (1 / 3)
    t = (1 - mem) / s + mem
    return s, 1 - 1 / t


def bsp_straggler(f_slow, f_nom, comp_share, n_gpus=1):
    """BSP synchronous step multiplier c*(f_nom/f_slow) + (1-c), throughput share, wasted GPUs."""
    if f_slow <= 0 or f_nom <= 0 or not 0 <= comp_share <= 1 or n_gpus < 1:
        raise ValueError("frequencies > 0, comp_share in [0, 1], n_gpus >= 1")
    mult = comp_share * (f_nom / f_slow) + (1.0 - comp_share)
    tput = 1.0 / mult
    return mult, tput, n_gpus * (1.0 - tput)


def _lambert_w0(x, tol=1e-14):
    """Principal branch W_0(x) on [-1/e, +inf) via Halley's method."""
    if x < -1.0 / math.e - 1e-15:
        raise ValueError("x below -1/e")
    if abs(x + 1.0 / math.e) <= 1e-15:
        return -1.0
    if x == 0.0:
        return 0.0
    if x < -0.3:
        p = math.sqrt(max(0.0, 2.0 * (math.e * x + 1.0)))
        w = -1.0 + p - p * p / 3.0
    elif x < 1.0:
        w = x * (1.0 - x + 1.5 * x * x)
    else:
        l1 = math.log(x)
        w = l1 - math.log(l1)
    for _ in range(80):
        ew = math.exp(w)
        diff = w * ew - x
        if abs(diff) <= tol * (1.0 + abs(x)):
            break
        denom = ew * (w + 1.0) - ((w + 2.0) * diff) / (2.0 * w + 2.0)
        w -= diff / denom
    return w


def daly_checkpoint(delta, mtbf, restart=0.0):
    """Young sqrt(2*delta*M), Daly exact M*(1 + W_0(-exp(-delta/M - 1))), and exact ETTR."""
    if delta <= 0 or mtbf <= 0 or restart < 0:
        raise ValueError("delta > 0, mtbf > 0, restart >= 0")
    t_young = math.sqrt(2.0 * delta * mtbf)
    t_daly = mtbf * (1.0 + _lambert_w0(-math.exp(-delta / mtbf - 1.0)))
    mult = (
        (mtbf / t_daly)
        * math.exp(restart / mtbf)
        * (math.exp((t_daly + delta) / mtbf) - 1.0)
    )
    return t_young, t_daly, 1.0 / mult


def unquarantined_rehit(n_need, s_spare):
    """Pool N+S with 1 unquarantined bad node: P(hit)=N/(N+S), expected wasted draws=N/S."""
    if n_need < 1 or s_spare < 0:
        raise ValueError("n_need >= 1, s_spare >= 0")
    p_hit = n_need / (n_need + s_spare)
    wasted = float("inf") if s_spare == 0 else n_need / s_spare
    return p_hit, wasted


def runs_needed(p, k):
    """Expected trials until k consecutive events of probability p."""
    return (1 - p**k) / ((1 - p) * p**k)


def flaps_per_hour(q_fail, k_down, k_up, interval_s):
    """State changes per hour when each health check fails independently with probability q."""
    checks = runs_needed(q_fail, k_down) + runs_needed(1 - q_fail, k_up)
    return 2 * 3600.0 / interval_s / checks


def run(cmd, a):
    f = [float(x) for x in a]
    if cmd == "little":
        return f"L = {little(f[0], f[1]):.4g}"
    if cmd == "mm1":
        mean, p99 = mm1(f[0], f[1])
        return f"mean sojourn = {mean:.4g}, p99 = {p99:.4g} (same unit as S)"
    if cmd == "mmc":
        c = int(f[0])
        return (
            f"P(wait) = {erlang_c(c, f[1]):.4f}, E[W] = {mmc_wait(c, f[1], f[2]):.4g}"
        )
    if cmd == "fanout":
        slow, leaf = fanout(f[0], int(f[1]))
        return f"P(root slow) = {slow:.2%}; leaf quantile for root p99 = {leaf:.6f}"
    if cmd == "kmax":
        return f"K_max = {k_max(int(f[0])):.4f}"
    if cmd == "ewma":
        return f"{ewma_samples(f[0], f[1] if len(f) > 1 else 0.9):.2f} samples"
    if cmd == "hpa":
        return f"desired = {hpa_desired(int(f[0]), f[1], f[2])}"
    if cmd == "retry":
        mult, p_up = layered_attempts(
            f[0], int(f[1]), int(f[2]), f[3] if len(f) > 3 else None
        )
        worst = (int(f[1]) + 1) ** int(f[2])
        return f"expected bottom-layer attempts x{mult:.3f} (worst case x{worst}), failure passed up {p_up:.4g}"
    if cmd == "tokens":
        return f"retries stop above failure rate {token_breakeven(f[0]):.2%}"
    if cmd == "throttle":
        return f"client drop probability {throttle_drop(f[0], f[1], f[2] if len(f) > 2 else 2.0):.2%}"
    if cmd == "codel":
        rows = codel_schedule(int(f[0]), f[1] if len(f) > 1 else 100.0)
        return "\n".join(
            f"drop {c:2d}: +{s:6.2f} ms, t = {t:7.2f} ms" for c, s, t in rows
        )
    if cmd == "falsetrip":
        k, one, anyp = false_trip(int(f[0]), f[1], f[2], int(f[3]))
        return f"trip at >= {k} failures; one client {one:.2%}, any of {int(f[3])} {anyp:.1%}"
    if cmd == "eject":
        load, sat, safe = ejection(f[0], f[1])
        return f"survivor utilization {load:.1%}; saturates at {sat:.1%} ejected; 85% line at {safe:.1%}"
    if cmd == "ejecttime":
        return "ejection seconds: " + ", ".join(
            f"{t:g}" for t in ejection_times(f[0], f[1], int(f[2]))
        )
    if cmd == "headroom":
        h, u = reactive_headroom(f[0], f[1], f[2], f[3] if len(f) > 3 else 0.0)
        return f"headroom {h:.1%}, max steady utilization {u:.1%}"
    if cmd == "forecast":
        sd, b, frac = forecast_buffer(f[0], f[1], f[2], f[3] if len(f) > 3 else 0.99)
        return f"h-step sd {sd:.4g}, buffer {b:.4g} ({frac:.1%} of mean)"
    if cmd == "backoff":
        d, first = item_backoff(f[0], f[1], int(f[2]))
        return (
            f"delay after {int(f[2])} failures = {d:.4g} s; capped from failure {first}"
        )
    if cmd == "bucket":
        return f"last item waits {bucket_tail(int(f[0]), f[1], int(f[2])):.4g} s"
    if cmd == "lease":
        stop, margin, skew = lease_margin(f[0], f[1], f[2])
        return f"old leader stops by {stop:g} s; margin {margin:g} s; skew tolerance x{skew:.3f}"
    if cmd == "catch":
        return f"canary needs {canary_catch(f[0], f[1])} targets"
    if cmd == "samplesize":
        n = sample_size(f[0], f[1], *(f[2:4]))
        return f"{math.ceil(n):,} requests per arm ({n:,.1f})"
    if cmd == "sprt":
        lo, hi = sprt_bounds(f[0], f[1])
        return f"accept H0 below {lo:.4f}, accept H1 above {hi:.4f}"
    if cmd == "fwer":
        p, bonf = fwer(int(f[0]), f[1])
        return f"P(any false alarm) = {p:.1%}; Bonferroni alpha = {bonf:.4g}"
    if cmd == "flagger":
        promote, rollback = flagger_times(*f[:4])
        return f"minimum promotion {promote:g}, rollback after {rollback:g} (interval units)"
    if cmd == "powercap":
        r = powercap(f[0], f[1], f[2] if len(f) > 2 else 0.0)
        if r is None:
            return "cannot shed that much power by DVFS alone"
        return f"clock x{r[0]:.3f}, throughput loss {r[1]:.1%}"
    if cmd == "straggler":
        n = int(f[3]) if len(f) > 3 else 1
        mult, tput, wasted = bsp_straggler(f[0], f[1], f[2], n)
        extra = f", wasted {wasted:.1f} of {n} GPUs" if len(f) > 3 else ""
        return f"step x{mult:.3f} (+{mult - 1:.1%}), throughput {tput:.1%}{extra}"
    if cmd == "daly":
        ty, td, ettr = daly_checkpoint(f[0], f[1], f[2] if len(f) > 2 else 0.0)
        return f"Young = {ty:.2f}, Daly = {td:.2f} (same unit), ETTR = {ettr:.1%}"
    if cmd == "quarantine":
        p_hit, wasted = unquarantined_rehit(int(f[0]), int(f[1]))
        return f"re-hit probability {p_hit:.2%}, expected wasted restarts {wasted:.1f}"
    if cmd == "flaps":
        return f"{flaps_per_hour(f[0], int(f[1]), int(f[2]), f[3]):.3g} state changes per hour"
    raise ValueError(f"unknown command {cmd}")


def main(argv):
    if len(argv) < 2 or argv[0] in ("-h", "--help"):
        print(__doc__)
        return 0 if argv and argv[0] in ("-h", "--help") else 2
    try:
        print(run(argv[0], argv[1:]))
    except (ValueError, IndexError, ZeroDivisionError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
