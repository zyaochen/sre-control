#!/usr/bin/env python3
"""CTL-16 feature flags and kill switches: every number used in the text and figures.

Standard library only. Run: python3 calc/16.py
Parameters marked "illustrative" are assumptions of this chapter, not measured data.
"""

import math
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal


def pct(x, nd=1):
    """Percent, rounded half up (0.4095 -> 41.0, not float round's 40.9)."""
    q = Decimal(1).scaleb(-nd)
    return float(
        Decimal(repr(round(100.0 * x, 10))).quantize(q, rounding=ROUND_HALF_UP)
    )


def independent_bucketing(p):
    """Two services bucket the same user with independent hashes at the same rollout p.

    A user is inconsistent when exactly one of the two says "on": 2 p (1 - p).
    Source of the mechanism: LaunchDarkly hashes SHA1(flagKey.salt.value), Unleash hashes
    groupId:value with MurmurHash, flagd hashes with murmur3 (their docs); different inputs or
    algorithms give statistically independent buckets.
    """
    return 2 * p * (1 - p)


def chain_bucketing(p, k):
    """k services on a request path, each bucketing independently at rollout p.

    The request sees one consistent value only if all k agree: p^k + (1-p)^k.
    Inconsistent fraction = 1 - p^k - (1-p)^k.
    """
    return 1 - p**k - (1 - p) ** k


def same_hash_different_pct(p1, p2):
    """Same hash and bucketing key, different rollout percentages: |p1 - p2| inconsistent."""
    return abs(p1 - p2)


def propagation_mixed(k):
    """Fraction of requests that cross both old and new flag versions during a polling window.

    Each of k services picks up the change at an independent uniform time in [0, T].
    At time t a fraction q = t/T has the new value; all k agree with prob q^k + (1-q)^k.
    Averaging 1 - q^k - (1-q)^k over q in [0, 1] gives 1 - 2/(k+1).
    """
    return 1 - 2 / (k + 1)


def poll_delay(T):
    """Polling interval T seconds, change lands at a uniform phase: mean T/2, worst T."""
    return T / 2, T


def facebook_propagation():
    """Tang et al. SOSP 2015: ~5 s git commit + ~5 s tailer fetch + ~4.5 s Zeus fan-out."""
    return 5 + 5 + 4.5


def minutes_between(a, b):
    fmt = "%H:%M"
    return int(
        (datetime.strptime(b, fmt) - datetime.strptime(a, fmt)).total_seconds() // 60
    )


def cloudflare_20251205():
    """Cloudflare blog timeline (UTC): 08:47 deployed, 08:48 full, 08:50 declared,
    09:11 reverted, 09:12 end."""
    t = ["08:47", "08:48", "08:50", "09:11", "09:12"]
    return {
        "full_propagation_min": minutes_between(t[0], t[1]),
        "declared_after_min": minutes_between(t[0], t[2]),
        "revert_after_start_min": minutes_between(t[0], t[3]),
        "revert_after_declared_min": minutes_between(t[2], t[3]),
        "revert_propagation_min": minutes_between(t[3], t[4]),
        "total_min": minutes_between(t[0], t[4]),
    }


def launchdarkly_20260710():
    """LaunchDarkly status page: connections attempted 09:11-11:42 PT affected; follow-up
    incident opened Jul 10 and resolved Jul 29; UI incident 09:16-10:48 PT."""
    window = minutes_between("09:11", "11:42")
    ui = minutes_between("09:16", "10:48")
    followup_days = (datetime(2026, 7, 29) - datetime(2026, 7, 10)).days
    return window, ui, followup_days


def restarted_fraction(outage_min, mean_life_h):
    """Illustrative: process lifetimes exponential with mean L; fraction of the fleet that
    restarts (and so loses its in-memory flag cache) during an outage of D minutes:
    1 - exp(-D / L)."""
    return 1 - math.exp(-outage_min / (mean_life_h * 60))


def combos(n):
    """n boolean flags: 2^n configurations; pairwise covering needs every value pair of every
    flag pair: C(n,2) * 4 pairs (lower bound on what a pairwise suite must hit)."""
    return 2**n, math.comb(n, 2) * 4


def inventory(per_week, life_days):
    """Little's law L = lambda * W for the number of live flags (illustrative inputs)."""
    return per_week * life_days / 7


def piranha():
    """Ramanathan et al. ICSE-SEIP 2020 table: 1,381 flags removed, 6,601 remaining."""
    removed, remaining = 1381, 6601
    return removed + remaining, removed / (removed + remaining)


def knight_dormant_years():
    """SEC order: Power Peg ceased in 2003; RLP deployment 2012."""
    return 2012 - 2003


def kill_switch_paths():
    """Illustrative time-to-effect (seconds) for four switch paths, worst case:
    flag service streaming push ~ seconds (use 5 s), SDK polling 15 s (Unleash backend default),
    local override file watched every 30 s, env var + rolling restart of 100 pods 10 at a time,
    60 s each batch -> 600 s."""
    return {"stream": 5, "poll": 15, "file": 30, "restart": 10 * 60}


if __name__ == "__main__":
    print("== 2.2 independent bucketing 2p(1-p)")
    for p in (0.01, 0.05, 0.10, 0.25, 0.50):
        print(f"p={p:.2f}: {pct(independent_bucketing(p))}%")
    print("== 2.2 chain of k services, p=0.10 and p=0.50")
    for k in (1, 2, 3, 5, 10):
        print(
            f"k={k}: p=0.1 -> {pct(chain_bucketing(0.10, k), 2)}%, "
            f"p=0.5 -> {pct(chain_bucketing(0.50, k), 2)}%"
        )
    print("== 2.2 k=5 across rollout levels")
    for p in (0.01, 0.05, 0.10, 0.25, 0.50):
        print(f"p={p:.2f}: {pct(chain_bucketing(p, 5))}%")
    print(
        "== 2.2 same hash, 10% vs 25%:", f"{pct(same_hash_different_pct(0.10, 0.25))}%"
    )
    print("== 2.3 propagation window mixed-version share 1-2/(k+1)")
    for k in (1, 2, 3, 5, 10):
        print(f"k={k}: {pct(propagation_mixed(k))}%")
    step = 0.25 - 0.10
    print(
        "   rollout 10%->25%, k=5, affected requests during window:",
        f"{pct(step * propagation_mixed(5))}%",
    )
    print("== 1.4 polling delays (mean, worst) s")
    for T in (15, 30, 60):
        print(f"T={T}: {poll_delay(T)}")
    print("   Facebook Configerator baseline:", facebook_propagation(), "s")
    print("== 5.1 Cloudflare 2025-12-05", cloudflare_20251205())
    w, ui, days = launchdarkly_20260710()
    print(
        "== 5.2 LaunchDarkly 2026-07-10 window",
        w,
        "min; UI incident",
        ui,
        "min; follow-up",
        days,
        "days",
    )
    print("== 3.3 restarted fraction during outage D=151 min")
    for L in (24, 6):
        print(f"mean life {L} h: {pct(restarted_fraction(w, L), 1)}%")
    print("== 4.3 combinations")
    for n in (5, 10, 20):
        c, pairs = combos(n)
        print(f"n={n}: 2^n={c}, pairs={pairs}")
    print("== 4.4 inventory, 20 new flags/week")
    for W in (7, 40, 90, 180, 365):
        print(f"W={W} d: L={round(inventory(20, W))}")
    total, share = piranha()
    print(
        f"== 4.4 Piranha flags removed + remaining = {total:,}, removed share {pct(share)}%"
    )
    print("== 4.4 Knight Power Peg dormant years", knight_dormant_years())
    print("== 4.1 kill switch paths worst-case s", kill_switch_paths())
    print("== LaunchDarkly bucket weight resolution 1/100000 =", 100 / 100000, "%")
