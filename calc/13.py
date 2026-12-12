#!/usr/bin/env python3
"""CTL-13 config push and poison-pill protection: every number used in the article and figures.

Standard library only. Run: python3 calc/13.py
Parameters marked "illustrative" are example values chosen for the article, not measurements.
Times quoted from incident reports are copied as published; this script only does the arithmetic.
"""

import math


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def minutes_between(t0, t1):
    """Minutes from clock time t0 to t1, both "HH:MM" on the same day."""
    h0, m0 = map(int, t0.split(":"))
    h1, m1 = map(int, t1.split(":"))
    return (h1 * 60 + m1) - (h0 * 60 + m0)


def hm(minutes):
    """Format minutes as "XhYYm"."""
    return f"{minutes // 60}h{minutes % 60:02d}m"


# ---------------------------------------------------------------------------
# Chapter 1: propagation delay against detection delay
# ---------------------------------------------------------------------------
def detect_over_propagate(detect_s, propagate_s):
    """How many times slower detection is than propagation.

    Cloudflare 2019 post-mortem: Quicksilver p99 2.29 s to every machine; the first page
    went out three minutes after the 13:42 deploy.
    """
    return detect_s / propagate_s


def configerator_latency():
    """Configerator commit-to-server latency (Tang et al., SOSP 2015, Sec. 6.3).

    About 5 s to commit to git + about 5 s for the git tailer + about 4.5 s for Zeus to reach
    hundreds of thousands of servers; the paper reports a 14.5 s baseline. The automated canary
    takes about ten minutes (600 s).
    """
    total = 5 + 5 + 4.5
    return total, 600 / total


def cloudflare_2019_change_rate(changes=476, days=60):
    """476 WAF Managed Rules change requests in 60 days -> hours between changes."""
    per_day = changes / days
    return per_day, 24 / per_day


def canary_budget(canary_share=0.05, error_rate=0.20):
    """SRE Workbook ch.16: 5% canary serving 20% errors -> 1% overall error rate."""
    return canary_share * error_rate


# ---------------------------------------------------------------------------
# Chapter 2: staged rollout arithmetic
# ---------------------------------------------------------------------------
def linear_progress(t_min, step=20, interval=6):
    """AWS AppConfig linear type: progress after t minutes, following the doc's own table
    (0 h -> 0%, 2 h -> 20% for a 10 h, 20% plan), i.e. step * floor(t / interval), capped at 100.
    AppConfig.Linear20PercentEvery6Minutes: 20% every 6 minutes, 30 minute deployment.
    """
    return min(100, step * (t_min // interval))


def doubling_progress(t_min, start=1, stage_min=10):
    """Illustrative doubling plan: start% at t=0, double every stage_min minutes, cap 100."""
    k = t_min // stage_min
    return min(100, start * 2**k)


def doubling_stages(start=1):
    """Stage percentages of the doubling plan: 1, 2, 4, ... , 64, 100."""
    out, p = [], start
    while p < 100:
        out.append(p)
        p *= 2
    out.append(100)
    return out


def exposure_at_detection(plan, detect_min):
    """Share of the fleet already running the poison when the first alarm fires.

    detect_min is measured from the first moment any target runs the new config.
    plan: "global" | "linear" | "double10" | "double2" | "two20"
    "two20" is an illustrative fast lane: 1% first, everything else after a 20 minute bake.
    """
    if plan == "global":
        return 100
    if plan == "linear":
        first = 6  # assumed: AppConfig docs only give the 10 h / 20%-step table; actual first-batch time unverified
        return linear_progress(first + detect_min)
    if plan == "double10":
        return doubling_progress(detect_min, 1, 10)
    if plan == "double2":
        return doubling_progress(detect_min, 1, 2)
    if plan == "two20":
        return 1 if detect_min < 20 else 100
    raise ValueError(plan)


def time_to_full(plan):
    """Minutes until 100% of targets run the new config (no failure)."""
    if plan == "global":
        return 2.29 / 60
    if plan == "linear":
        return 30
    if plan == "double10":
        return (len(doubling_stages()) - 1) * 10
    if plan == "double2":
        return (len(doubling_stages()) - 1) * 2
    if plan == "two20":
        return 20
    raise ValueError(plan)


def catch_probability(q, n):
    """Probability that a canary of n independent targets contains at least one target that
    hits a poison which only fires on a share q of targets: 1 - (1 - q)^n.
    """
    return 1 - (1 - q) ** n


def canary_size_for(q, p):
    """Smallest n with catch_probability(q, n) >= p."""
    return math.ceil(math.log(1 - p) / math.log(1 - q))


# ---------------------------------------------------------------------------
# Chapter 3: validation
# ---------------------------------------------------------------------------
def feature_growth(normal=60, limit=200):
    """Cloudflare 2025-11-18: ~60 features in normal use, limit 200, bad file had more than 200.
    The bad file was at least limit/normal times the usual feature count.
    """
    return limit / normal


def hcm_config_incidents():
    """Tang et al. 2015, Sec. 6.4: 16% of high-impact incidents in three months were config
    related; of those Type I 42%, Type II 36%, Type III 22%. Share of all high-impact incidents.
    """
    share = 0.16
    return {k: share * v for k, v in {"I": 0.42, "II": 0.36, "III": 0.22}.items()}


# ---------------------------------------------------------------------------
# Chapter 4: kill switch and restart
# ---------------------------------------------------------------------------
def restart_peak(tasks, window_s):
    """Illustrative: tasks restarting uniformly over window_s seconds -> peak arrival per second."""
    return tasks / window_s


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    print("== Chapter 1: propagation vs detection")
    r = detect_over_propagate(180, 2.29)
    print(f"Cloudflare 2019: first page 180 s / p99 propagation 2.29 s = {r:.1f}x")
    total, ratio = configerator_latency()
    print(
        f"Configerator commit-to-server = {total} s; canary 600 s / {total} s = {ratio:.1f}x"
    )
    per_day, hours = cloudflare_2019_change_rate()
    print(f"Cloudflare 2019 WAF changes: {per_day:.2f}/day, one every {hours:.2f} h")
    print(f"SRE Workbook canary: 5% x 20% = {canary_budget():.0%} overall errors")
    print(
        f"Cloudflare 2019 deploy 13:42 -> first page: 3 min; "
        f"13:42 -> 14:09 recovered = {minutes_between('13:42', '14:09')} min"
    )
    print(
        f"Cloudflare 2019 decision 14:02 -> global terminate 14:07 = "
        f"{minutes_between('14:02', '14:07')} min; 13:45 -> 14:00 identified = "
        f"{minutes_between('13:45', '14:00')} min; 14:09 -> 14:52 WAF re-enabled = "
        f"{minutes_between('14:09', '14:52')} min"
    )
    print(
        f"Cloudflare 2025-12-05: 08:47 -> 08:48 full propagation = "
        f"{minutes_between('08:47', '08:48')} min; alert 08:50 = "
        f"{minutes_between('08:47', '08:50')} min; end 09:12 = "
        f"{minutes_between('08:47', '09:12')} min; revert 09:11 -> 09:12 = "
        f"{minutes_between('09:11', '09:12')} min"
    )

    print("\n== Chapter 2: staged rollout")
    print("doubling stages:", doubling_stages())
    plans = ["global", "linear", "double10", "double2", "two20"]
    for p in plans:
        e3 = exposure_at_detection(p, 3)
        e15 = exposure_at_detection(p, 15)
        ttf = time_to_full(p)
        print(
            f"{p:9s} exposure@3min={e3:>3}%  exposure@15min={e15:>3}%  time-to-full={ttf:.2f} min"
        )
    print(
        f"two-stage fast lane vs doubling every 2 min: {time_to_full('two20')} - "
        f"{time_to_full('double2'):.0f} = {time_to_full('two20') - time_to_full('double2'):.0f} min slower"
    )
    print(
        "AppConfig Linear20PercentEvery6Minutes: 30 min deploy + 30 min bake = 60 min"
    )
    print("AppConfig Canary10Percent20Minutes: 20 min deploy + 10 min bake = 30 min")
    print("line figure (minutes 0..80 step 10 plus 3, 6):")
    xs = [0, 3, 6, 10, 15, 20, 30, 40, 50, 60, 70]
    for p in ["linear", "double10", "double2"]:
        if p == "linear":
            vals = [linear_progress(x) for x in xs]
        elif p == "double10":
            vals = [doubling_progress(x, 1, 10) for x in xs]
        else:
            vals = [doubling_progress(x, 1, 2) for x in xs]
        print(f"  {p:9s}", dict(zip(xs, vals)))
    print("canary catch probability 1-(1-q)^n:")
    for q in (0.001, 0.01, 0.1):
        row = {
            n: round(catch_probability(q, n) * 100, 1)
            for n in (1, 5, 20, 100, 300, 1000, 3000)
        }
        print(f"  q={q:<6} {row}")
    for q in (0.01, 0.001):
        print(
            f"  n for 95% at q={q}: {canary_size_for(q, 0.95)}; n for 99%: {canary_size_for(q, 0.99)}"
        )
    print(
        f"  q=1%, n=20 -> {catch_probability(0.01, 20):.1%}; q=0.1%, n=20 -> "
        f"{catch_probability(0.001, 20):.1%}; q=0.1%, n=1000 -> {catch_probability(0.001, 1000):.1%}"
    )

    print("\n== Chapter 3: validation")
    print(
        f"Cloudflare bad feature file >= {feature_growth():.2f}x normal feature count"
    )
    shares = hcm_config_incidents()
    print(
        "HCM share of all high-impact incidents: "
        + ", ".join(f"Type {k} {v:.2%}" for k, v in shares.items())
    )

    print("\n== Chapter 4: kill switch and restart")
    for w in (1, 60, 300):
        print(f"  5,000 tasks over {w:>3} s -> peak {restart_peak(5000, w):,.1f}/s")
    print(
        f"GCP 2025 red-button: ready ~25 min, rollout complete within 40 min; "
        f"10:49 -> 12:48 all but us-central1 = {hm(minutes_between('10:49', '12:48'))}; "
        f"10:49 -> 13:49 = {hm(minutes_between('10:49', '13:49'))}"
    )

    print("\n== Chapter 5: incidents")
    print(
        f"GCE 2016: 14:50 change -> 19:07 last site = {hm(minutes_between('14:50', '19:07'))} "
        f"({minutes_between('14:50', '19:07')} min); 18:14 VPN -> 19:07 = "
        f"{minutes_between('18:14', '19:07')} min; 14:50 -> 18:14 = "
        f"{hm(minutes_between('14:50', '18:14'))}; outage 19:09 -> 19:27 = "
        f"{minutes_between('19:09', '19:27')} min"
    )
    cf_push = minutes_between("11:28", "14:24")
    print(
        f"Cloudflare 2025-11-18: change 11:05 -> impact 11:28 = {minutes_between('11:05', '11:28')} min; "
        f"11:28 -> 14:24 stop = {cf_push} min = {cf_push / 5:.1f} five-minute cycles; "
        f"13:37 LKG focus -> 14:24 = {minutes_between('13:37', '14:24')} min; "
        f"11:20 -> 14:30 = {hm(minutes_between('11:20', '14:30'))}; "
        f"11:20 -> 17:06 = {minutes_between('11:20', '17:06')} min ({hm(minutes_between('11:20', '17:06'))}); "
        f"first test 11:31 -> incident call 11:35 = {minutes_between('11:31', '11:35')} min"
    )
    print(
        f"CrowdStrike 2024: 04:09 -> 05:27 = {minutes_between('04:09', '05:27')} min; "
        f"revert Jul 19 -> RCA snapshot (~99% online as of Jul 29) = {29 - 19} days apart"
    )
