#!/usr/bin/env python3
"""CTL-09 autoscaling control loops: every computed number used in the article and its figures.

Standard library only. Run: python3 calc/09.py
Parameters marked "illustrative" are example values chosen for the article, not measurements.
Documented defaults are cited in each docstring (Kubernetes HPA docs and release-1.37 source,
metrics-server FAQ / manifest, KEDA docs, Cluster Autoscaler FAQ).
"""

import math

TOL = 0.1  # HPA default tolerance (kube-controller-manager --horizontal-pod-autoscaler-tolerance)


# ---------------------------------------------------------------------------
# 1. HPA replica calculation (Resource / CPU), following release-1.37 replica_calculator.go
# ---------------------------------------------------------------------------
def hpa_cpu(ready_util, n_ready, n_unready=0, n_missing=0, target=60.0, tol=TOL):
    """Desired replicas for a CPU Utilization target.

    Source: pkg/controller/podautoscaler/replica_calculator.go (release-1.37), GetResourceReplicas:
      - usageRatio = mean(ready utilization) / target; Pending and not-yet-ready pods are set aside.
      - no unready-on-scale-up and no missing pods: within tolerance -> keep current,
        else ceil(usageRatio * readyPodCount).
      - missing pods: on scale-down counted at max(100, target)% of request; on scale-up at 0%.
      - unready pods on scale-up counted at 0%.
      - if the new ratio is within tolerance or flips direction -> keep current,
        else ceil(newRatio * len(metrics)).
    All pods here are assumed to have equal requests. Returns (usage_ratio, new_ratio, desired).
    """
    current = n_ready + n_unready + n_missing
    ratio = ready_util / target
    scale_up_with_unready = n_unready > 0 and ratio > 1.0
    if not scale_up_with_unready and n_missing == 0:
        if 1 - tol <= ratio <= 1 + tol:
            return ratio, ratio, current
        return ratio, ratio, math.ceil(ratio * n_ready)
    total = ready_util * n_ready
    counted = n_ready
    if n_missing:
        if ratio < 1.0:
            total += max(100.0, target) * n_missing
        counted += n_missing
    if scale_up_with_unready:
        counted += n_unready
    new_ratio = total / counted / target
    if (
        (1 - tol <= new_ratio <= 1 + tol)
        or (ratio < 1 < new_ratio)
        or (ratio > 1 > new_ratio)
    ):
        return ratio, new_ratio, current
    return ratio, new_ratio, math.ceil(new_ratio * counted)


def pending_freeze_threshold(n_ready=10, n_pending=10, target=60.0, tol=TOL):
    """Ready-pod utilization needed before HPA adds more pods while n_pending pods wait for a node.

    Pending pods are counted at 0% on scale-up, so the new ratio is
    u * n_ready / (n_ready + n_pending) / target; it must exceed 1 + tol.
    """
    return (1 + tol) * target * (n_ready + n_pending) / n_ready


def tolerance_band(target=60.0, tol=TOL, replicas=1000):
    """Dead band of the ratio controller and the replica error it can hide at large scale.

    Source: HPA docs, tolerance 0.1 by default; KEP-4951 motivation (10% can mean hundreds of pods).
    """
    return target * (1 - tol), target * (1 + tol), int(replicas * tol)


def scale_down_trace(start=80, floor=10, pods=4, pct=10, select="Max"):
    """HPA docs example: scaleDown policies Pods=4/60s and Percent=10/60s.

    Percent is rounded up (docs: 10% of 72 is 7.2, rounded up to 8). One step per 60 s period.
    """
    cur, trace = start, [start]
    while cur > floor:
        by_pct = math.ceil(cur * pct / 100)
        step = max(pods, by_pct) if select == "Max" else min(pods, by_pct)
        cur = max(floor, cur - step)
        trace.append(cur)
    return trace


def scale_up_trace(start=34, need=10_000, steps=3):
    """Default scaleUp behavior: max(+100%, +4 pods) per 15 s, no stabilization window."""
    cur, trace = start, [start]
    for _ in range(steps):
        cur = min(need, max(cur * 2, cur + 4))
        trace.append(cur)
    return trace


def sidecar_dilution(
    app_use=950, app_req=1000, side_use=250, side_req=1000, replicas=10, target=60.0
):
    """Pod-level Resource metric sums all containers; ContainerResource looks at one container.

    Source: HPA docs, "Container resource metrics" (stable since v1.30 per feature gate HPAContainerMetrics).
    Illustrative usage in millicores.
    """
    pod_util = (app_use + side_use) / (app_req + side_req) * 100
    app_util = app_use / app_req * 100

    def desired(u):
        r = u / target
        return replicas if abs(r - 1) <= TOL else math.ceil(r * replicas)

    return pod_util, desired(pod_util), app_util, desired(app_util)


# ---------------------------------------------------------------------------
# 2. Sensing lag of the metric pipeline (worst case and mean, illustrative configurations)
# ---------------------------------------------------------------------------
SENSING_PATHS = [
    # name, averaging window W (s), scrape/refresh interval S (s), HPA sync H (s)
    ("metrics-server 15 s", 15, 15, 15),
    ("metrics-server 60 s", 60, 60, 15),
    ("Prometheus rate[2m]", 120, 30, 15),
]


def sensing_lag(window, scrape, sync):
    """Time until HPA sees a load step fully.

    worst = W (window fully after the step) + S (sample age) + H (sync phase);
    mean  = W/2 + S/2 + H/2 (centroid of a moving average plus uniform phases).
    """
    return window + scrape + sync, (window + scrape + sync) / 2


# ---------------------------------------------------------------------------
# 3. KEDA scale from zero: queue consumer under a burst (illustrative)
# ---------------------------------------------------------------------------
def keda_from_zero(
    arrival=200.0,
    per_pod=25.0,
    lag_target=50.0,
    poll=30,
    sync=15,
    startup=45,
    max_rep=60,
    window=300,
    cooldown=300,
    horizon=1800,
    tol=TOL,
):
    """Second-by-second simulation of KEDA activation/deactivation plus HPA 1->N scaling.

    Sources for defaults: KEDA ScaledObject spec (pollingInterval 30 s, cooldownPeriod 300 s,
    minReplicaCount 0); KEDA docs (operator handles 0<->1, HPA handles 1<->N, HPA sync 15 s);
    HPA default scaleUp max(+100%, +4)/15 s and scaleDown window 300 s (max recommendation in window,
    recorded before the maxReplicas clamp); External AverageValue desired = ceil(metric / target),
    kept unchanged inside tolerance.
    Illustrative workload: steady 200 msg/s starting right after a poll; one pod consumes 25 msg/s
    once `startup` s have passed since it was created. Fluid model: when consumers outpace arrivals
    the queue reads exactly 0, so the trigger turns inactive.
    """
    backlog, desired, born, hist, recs = 0.0, 0, [], [], []
    t_hpa0, last_active = None, None
    for t in range(horizon + 1):
        if t > 0 and t % poll == 0:
            if backlog > 0:
                last_active = t
            if desired == 0 and backlog > 0:
                desired, born, t_hpa0 = 1, [t], t
            elif desired > 0 and backlog == 0 and t - last_active >= cooldown:
                desired, born, t_hpa0, recs = 0, [], None, []
        if t_hpa0 is not None and t > t_hpa0 and (t - t_hpa0) % sync == 0:
            want = max(1, math.ceil(backlog / lag_target))
            if abs(backlog / (lag_target * desired) - 1) <= tol:
                want = desired
            recs.append((t, want))
            if want > desired:
                new = min(max_rep, max(desired * 2, desired + 4), want)
                born += [t] * (new - desired)
                desired = new
            elif want < desired:
                keep = min(max_rep, max(w for tt, w in recs if tt > t - window))
                if keep < desired:
                    born, desired = born[:keep], keep
        ready = sum(1 for b in born if t - b >= startup)
        hist.append((t, backlog, desired, ready))
        backlog = max(0.0, backlog + arrival - ready * per_pod)
    return hist


def keda_summary(hist, arrival=200.0, per_pod=25.0):
    """First-cycle milestones and the limit cycle that follows (period, mean replicas, mean wait).

    Mean wait over one cycle uses Little's law: W = mean backlog / arrival rate.
    """
    steady = math.ceil(arrival / per_pod)
    first_ready = next(t for t, _, _, r in hist if r > 0)
    first = [h for h in hist if h[0] <= 300]
    peak = max(b for _, b, _, _ in first)
    peak_t = next(t for t, b, _, _ in first if b == peak)
    drained = next(t for t, b, _, _ in hist if t > peak_t and b == 0)
    peak_rep = max(d for _, _, d, _ in hist)
    zeros = [
        t
        for (t, _, d, _), (_, _, d0, _) in zip(hist[1:], hist[:-1])
        if d == 0 and d0 > 0
    ]
    period = zeros[1] - zeros[0]
    cyc = [h for h in hist if zeros[0] <= h[0] < zeros[1]]
    mean_rep = sum(d for _, _, d, _ in cyc) / len(cyc)
    mean_wait = sum(b for _, b, _, _ in cyc) / len(cyc) / arrival
    return (
        steady,
        first_ready,
        peak,
        peak_t,
        drained,
        peak_rep,
        zeros[0],
        period,
        mean_rep,
        mean_wait,
    )


def keda_fallback(target=50.0, fallback_replicas=12, ready=4):
    """KEDA fallback metric: AverageValue -> target*replicas; Value -> target*replicas/ready."""
    return target * fallback_replicas, target * fallback_replicas / ready


# ---------------------------------------------------------------------------
# 4. End-to-end scale-up latency and the buffer it implies (illustrative service)
# ---------------------------------------------------------------------------
PATHS = [
    # name, sense, schedule/provisioner reaction, node ready, image pull, start+warm-up, readiness probe
    ("热节点 + 镜像已缓存", 45, 0, 0, 0, 10, 10),
    ("热节点 + 冷镜像 + JVM", 45, 0, 0, 30, 60, 10),
    ("新节点 60 s + JVM", 45, 10, 60, 30, 60, 10),
    ("CA + GCE 3.5 min + JVM", 45, 10, 210, 30, 60, 10),
]


def buffer_table(
    base=2000.0, cap=100.0, target=0.60, safe=0.90, ramp=10.0, paths=PATHS
):
    """Standing replicas needed so that utilization stays <= `safe` until new pods take traffic.

    Load ramps linearly at `ramp` req/s per second from `base`. During the end-to-end lag T the
    existing fleet must carry base + ramp*T. N_need = ceil((base + ramp*T) / (cap*safe)).
    Equivalent HPA target = base / (N_need * cap). Baseline fleet at 60% target: ceil(base/(cap*target)).
    """
    n0 = math.ceil(base / (cap * target))
    rows = []
    for name, *parts in paths:
        t = sum(parts)
        load = base + ramp * t
        n_need = max(n0, math.ceil(load / (cap * safe)))
        u_eq = base / (n_need * cap) * 100
        peak_util_n0 = load / (n0 * cap) * 100
        rows.append((name, t, ramp * t, load, n_need, u_eq, peak_util_n0))
    return n0, rows


def serial_pulls(images=(8, 6, 10, 22)):
    """kubelet serializeImagePulls defaults to true: one pull at a time per node (illustrative sizes)."""
    return sum(images), max(images)


# ---------------------------------------------------------------------------
# 5. Failure modes (illustrative)
# ---------------------------------------------------------------------------
def jvm_warmup(
    gate_age,
    steps=28,
    sync=15,
    init=10,
    work=12.0,
    target=60.0,
    start_ticks=1,
    jit_ticks=3,
    jit_cores=1.4,
    down_window=300,
    max_rep=60,
):
    """HPA every 15 s while new JVM pods burn extra JIT CPU (illustrative).

    - 10 warm pods (request 1 core). At t=0 total traffic CPU becomes 12 cores -> steady need
      ceil(12/0.6) = 20 pods.
    - A new pod starts its process at age 15 s and burns +1.4 cores of JIT for ages 15-60 s.
    - Readiness passes at `gate_age` seconds; Ready pods take an equal share of traffic CPU.
    - HPA (release-1.37 groupPods) sets a pod aside while it is not Ready, or until one metric
      window (15 s) has been collected after it turned Ready; set-aside pods count as 0% on scale-up.
    - Scale-up default max(x2, +4) per 15 s; scale-down held to the max recommendation in window.
    """
    born = [-100] * init
    recs, trace = [], []
    for k in range(steps + 1):
        t = k * sync
        ages = [t - b * sync for b in born]
        n_ready = sum(1 for a in ages if a >= gate_age)
        share = work / n_ready
        counted, aside = [], 0
        for a in ages:
            if a >= gate_age + sync:
                jit = (
                    jit_cores
                    if start_ticks * sync <= a < (start_ticks + jit_ticks) * sync
                    else 0.0
                )
                counted.append((share + jit) * 100)
            else:
                aside += 1
        util = sum(counted) / len(counted)
        _, _, want = hpa_cpu(util, len(counted), n_unready=aside, target=target)
        raw = want
        want = min(max_rep, max(1, want))
        cur = len(born)
        recs.append(want)
        if want > cur:
            new = min(want, max(cur * 2, cur + 4))
            born += [k] * (new - cur)
        elif want < cur:
            keep = max(recs[-(down_window // sync + 1) :])
            if keep < cur:
                born = born[:keep]
        trace.append((t, len(born), n_ready, round(util, 1), raw))
    return trace


def drain_front(pod_rps=80.0, prop_p99=9.0, close_at=1.5):
    """Requests sent to a pod after it closed its listener, while proxies still route to it.

    Proxies learn of the removal uniformly over [0, prop_p99]; the fraction still routing at t is
    1 - t/prop_p99. Lost = integral from close_at to prop_p99 of pod_rps*(1 - t/prop_p99) dt.
    """
    if close_at >= prop_p99:
        return 0.0, 0.0
    w = prop_p99 - close_at
    return pod_rps * w * w / (2 * prop_p99), w


def drain_grace(prop_p99=9.0, prestop=12.0, max_req=20.0, grace=30.0):
    """Grace period counts from before preStop (lifecycle hooks docs).

    The listener stays open during preStop, so the last request arrives by min(prop_p99, prestop)
    and finishes by that time + max_req. Margin = grace - finish.
    """
    last_arrival = min(prop_p99, prestop)
    finish = last_arrival + max_req
    return finish, grace - finish


def conn_rebalance(
    conns=100_000, start=20, end=10, burst_s=30.0, paced_pods=2, paced_s=60.0
):
    """Long-lived connections reconnecting when HPA removes pods (illustrative)."""
    per_pod = conns // start
    burst_total = (start - end) * per_pod / burst_s
    burst_each = burst_total / end
    paced_total = paced_pods * per_pod / paced_s
    paced_each = paced_total / (start - paced_pods)
    return (
        per_pod,
        burst_total,
        burst_each,
        paced_total,
        paced_each,
        burst_each / paced_each,
    )


def main():
    print("== 1. HPA algorithm ==")
    lo, hi, hidden = tolerance_band()
    print(
        f"tolerance band at target 60%: {lo:.0f}%..{hi:.0f}%; on 1000 replicas up to {hidden} pods of error"
    )
    print(
        f"1000 replicas at 65.9% (target 60%): proportional answer {math.ceil(1000 * 65.9 / 60)}, HPA keeps 1000"
    )
    cases = [
        ("A 10 ready @90%", 90.0, 10, 0, 0),
        ("B 10 ready @90% + 10 pending", 90.0, 10, 10, 0),
        ("C 10 ready @100% + 10 pending", 100.0, 10, 10, 0),
        ("D 15 ready @30%", 30.0, 15, 0, 0),
        ("E 15 ready @30% + 5 missing", 30.0, 15, 0, 5),
    ]
    for name, u, r, un, mi in cases:
        ratio, nr, d = hpa_cpu(u, r, un, mi)
        print(
            f"{name}: ratio={ratio:.3f} new_ratio={nr:.3f} current={r + un + mi} -> desired={d}"
        )
    print(
        f"pending freeze: ready pods must exceed {pending_freeze_threshold():.0f}% before HPA adds more"
    )
    pu, pd, au, ad = sidecar_dilution()
    print(
        f"sidecar: pod-level {pu:.1f}% -> {pd} pods; ContainerResource app {au:.1f}% -> {ad} pods"
    )
    tmax = scale_down_trace(select="Max")
    tmin = scale_down_trace(select="Min")
    print(f"scaleDown Max(4 pods,10%)/60s: {len(tmax) - 1} min {tmax}")
    print(f"scaleDown Min(4 pods,10%)/60s: {len(tmin) - 1} min {tmin}")
    print(f"default scaleUp from 34 (x2 or +4 per 15 s): {scale_up_trace()}")

    print("\n== 2. Sensing lag ==")
    for name, w, s, h in SENSING_PATHS:
        worst, mean = sensing_lag(w, s, h)
        print(f"{name}: worst={worst} s mean={mean:.1f} s")

    print("\n== 3. KEDA from zero ==")
    hist = keda_from_zero()
    steady, first_ready, peak, peak_t, drained, peak_rep, z0, period, mrep, mwait = (
        keda_summary(hist)
    )
    print(
        f"steady pods={steady}; first pod consuming at t={first_ready}s; peak backlog={peak:.0f} at t={peak_t}s;"
        f" drained t={drained}s; peak desired={peak_rep}"
    )
    for t in (0, 30, 45, 60, 75, 90, 105, 120, 135, 150, 180, 300, 435, 450, 480, 555):
        _, b, d, r = hist[t]
        print(f"  t={t:>3}s backlog={b:>6.0f} desired={d:>2} ready={r:>2}")
    print(
        f"limit cycle: back to 0 replicas at t={z0}s, period {period}s, mean replicas {mrep:.1f}"
        f" (vs steady {steady}, {mrep / steady:.1f}x), mean wait {mwait:.1f}s per message"
    )
    s2 = keda_summary(keda_from_zero(startup=10))
    print(
        f"startup 10 s instead of 45 s: first consuming t={s2[1]}s peak backlog={s2[2]:.0f} drained t={s2[4]}s"
    )
    fa, fv = keda_fallback()
    print(
        f"fallback target=50 replicas=12 ready=4: AverageValue metric={fa:.0f}, Value metric={fv:.0f}"
    )

    print("\n== 4. End-to-end lag and buffer ==")
    n0, rows = buffer_table()
    print(
        f"baseline 2000 req/s, 100 req/s per pod, target 60% -> N0={n0}; ramp 10 req/s per s; safe 90%"
    )
    for name, t, dl, load, n_need, u_eq, pk in rows:
        print(
            f"  {name}: T={t}s +{dl:.0f} req/s -> {load:.0f} req/s; N_need={n_need} "
            f"(equiv target {u_eq:.1f}%); unbuffered peak on N0={pk:.1f}%"
        )
    s, p = serial_pulls()
    print(f"4 images on a fresh node: serial {s}s vs fully parallel lower bound {p}s")

    print("\n== 5. Failure modes ==")
    for label, gate in (
        ("TCP readiness at 15 s", 15),
        ("readiness after warm-up at 60 s", 60),
    ):
        tr = jvm_warmup(gate)
        peak = max(x[1] for x in tr)
        back = next((t for t, n, _, _, _ in tr if t > 60 and n == 20), None)
        print(
            f"{label}: peak replicas={peak} (need 20, overshoot {(peak - 20) / 20 * 100:.0f}%), back to 20 at t={back}s"
        )
        print(
            "   t:replicas/ready/util/raw_desired "
            + " ".join(f"{t}:{n}/{r}/{u}/{w}" for t, n, r, u, w in tr[:9])
        )
    lost, win = drain_front()
    print(
        f"no preStop: listener closed at 1.5 s, propagation p99 9 s -> {win:.1f} s window, {lost:.0f} requests lost"
    )
    for g in (30.0, 45.0):
        fin, margin = drain_grace(grace=g)
        print(
            f"preStop 12 s, max request 20 s, grace {g:.0f}s: last request done at {fin:.0f}s, margin {margin:.0f}s"
        )
    fin, margin = drain_grace(max_req=25.0)
    print(f"max request 25 s, grace 30 s: done at {fin:.0f}s, margin {margin:.0f}s")
    pp, bt, be, pt, pe, red = conn_rebalance()
    print(
        f"100k conns, 20->10: burst {bt:.1f} conn/s total ({be:.1f}/s per survivor); "
        f"paced 2 pods/60s {pt:.1f} conn/s ({pe:.1f}/s per survivor); ratio {red:.0f}x; per pod {pp}"
    )


if __name__ == "__main__":
    main()
