#!/usr/bin/env python3
"""CTL-23 Probabilistic Agent Control Loop: Simplex Shell, Discrete CBF & Zero-LLM Takeover.

Pure Python standard library only.
Usage:
  python3 calc/23.py             # human-readable quantitative report
  python3 calc/23.py --selftest  # run mathematical & boundary assertions
  python3 calc/23.py --json      # machine-readable JSON dump

All parameters in the 5 illustrative control-theoretic models are explicitly documented
assumptions used to demonstrate stability, barrier invariance, chattering, drift budgets,
and circular-dependency availability. They are not telemetry from any specific deployment.
"""

import argparse
import json
import math
import random
import sys


# ---------------------------------------------------------------------------
# Model 1: Variable LLM Inference Delay & Phase Margin Collapse (FOPDT Plant)
# ---------------------------------------------------------------------------
def _phase_crossover_freq(tp, tau):
    """Solve arctan(w * tp) + w * tau = pi via bisection for tau > 0."""
    if tau <= 0.0:
        return float("inf")
    lo = 1e-9
    hi = math.pi / tau
    for _ in range(100):
        mid = 0.5 * (lo + hi)
        val = math.atan(mid * tp) + mid * tau
        if val < math.pi:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def _simulate_fopdt(tp, tau, k_gain, dt=0.1, horizon=400.0, impulse_step=None):
    """Discrete simulation of unit-step tracking on FOPDT plant G(s) = exp(-tau*s)/(tp*s + 1).

    Closed-loop proportional control: u(t) = k_gain * (r - y(t - tau)), r = 1.0.
    Optional impulse_step: (t_start, t_end, extra_u) injects a hallucinated actuator impulse.
    Returns peak overshoot, tail oscillation swing, and whether response diverged.
    """
    n_steps = int(round(horizon / dt))
    delay_steps = max(0, int(round(tau / dt)))
    y_hist = [0.0] * (n_steps + 1)
    r = 1.0
    peak_y = 0.0
    diverged = False
    for k in range(n_steps):
        y_delayed = y_hist[k - delay_steps] if k >= delay_steps else 0.0
        u = k_gain * (r - y_delayed)
        t_now = k * dt
        if impulse_step is not None:
            t0, t1, extra_u = impulse_step
            if t0 <= t_now < t1:
                u += extra_u
        alpha = math.exp(-dt / tp)
        y_next = alpha * y_hist[k] + (1.0 - alpha) * u
        y_hist[k + 1] = y_next
        if abs(y_next) > peak_y:
            peak_y = abs(y_next)
        if abs(y_next) > 20.0:
            diverged = True
            break
    steady_target = k_gain / (1.0 + k_gain)
    if not diverged:
        mid_window = y_hist[int(len(y_hist) * 0.4) : int(len(y_hist) * 0.6)]
        tail_window = y_hist[int(len(y_hist) * 0.8) :]
        mid_swing = max(mid_window) - min(mid_window)
        tail_swing = max(tail_window) - min(tail_window)
        if tail_swing > mid_swing * 1.25 and tail_swing > 1.0:
            diverged = True
    else:
        tail_swing = None
    return {
        "peak_abs_y": round(peak_y, 3),
        "steady_target": round(steady_target, 3),
        "tail_swing": round(tail_swing, 4) if tail_swing is not None else None,
        "diverged": diverged,
    }


def model1_llm_delay_phase_margin():
    """Compare classical deterministic loop (0.1 s - 2 s) vs LLM Agent loop (5 s - 45 s)."""
    tp = 10.0  # plant time constant (s): queue drain + telemetry aggregation
    kp = 1.0   # normalized plant DC gain
    k0 = 2.0   # nominal proportional controller gain (K = Kc * Kp = 2.0)

    w_gc = math.sqrt(k0 * k0 - 1.0) / tp
    phi_plant_gc = math.atan(w_gc * tp)
    tau_crit = (math.pi - phi_plant_gc) / w_gc

    delays = [
        ("Deterministic inline (100 ms)", 0.1, "deterministic"),
        ("Deterministic fast loop (1 s)", 1.0, "deterministic"),
        ("Deterministic control plane (2 s)", 2.0, "deterministic"),
        ("Fast single-turn Agent (5 s)", 5.0, "agent"),
        ("Tool-calling Agent p50 (10 s)", 10.0, "agent"),
        ("Critical stability boundary (12.09 s)", round(tau_crit, 2), "boundary"),
        ("Multi-step CoT Agent p90 (15 s)", 15.0, "agent"),
        ("Multi-Agent / congested p99 (30 s)", 30.0, "agent"),
        ("Retry-backlogged Agent (45 s)", 45.0, "agent"),
    ]

    rows = []
    for label, tau, regime in delays:
        pm_rad = math.pi - phi_plant_gc - w_gc * tau
        pm_deg = math.degrees(pm_rad)
        w_pc = _phase_crossover_freq(tp, tau)
        k_max = math.sqrt(1.0 + (w_pc * tp) ** 2)
        gm_ratio = k_max / k0
        gm_db = 20.0 * math.log10(gm_ratio)
        if abs(pm_deg) < 0.5:
            status = "marginal_boundary"
        elif pm_deg >= 45.0:
            status = "well_damped"
        elif pm_deg > 0.0:
            status = "underdamped_ringing"
        else:
            status = "unstable_divergent"
        rows.append(
            {
                "label": label,
                "tau_s": tau,
                "regime": regime,
                "phase_margin_deg": round(pm_deg, 1),
                "w_pc_rad_s": round(w_pc, 4),
                "k_max": round(k_max, 2),
                "gain_margin_ratio": round(gm_ratio, 2),
                "gain_margin_db": round(gm_db, 1),
                "status": status,
            }
        )

    time_domain = {
        "deterministic_1s": _simulate_fopdt(tp, 1.0, k0),
        "agent_10s_ringing": _simulate_fopdt(tp, 10.0, k0),
        "agent_15s_divergent": _simulate_fopdt(tp, 15.0, k0),
        "agent_conservative_k12_hallucinated_impulse": _simulate_fopdt(
            tp, 10.0, 1.2, impulse_step=(40.0, 50.0, -3.5)
        ),
    }

    return {
        "parameters": {
            "plant_time_constant_s": tp,
            "plant_dc_gain": kp,
            "nominal_loop_gain_k0": k0,
            "gain_crossover_rad_s": round(w_gc, 4),
            "critical_delay_s": round(tau_crit, 2),
        },
        "sweep": rows,
        "time_domain": time_domain,
    }


# ---------------------------------------------------------------------------
# Model 2: Discrete Control Barrier Function (DCBF) Safety Filter Projection
# ---------------------------------------------------------------------------
def _run_cbf_episode(alpha_cbf=0.35, use_filter=True):
    """Simulate 20 discrete control epochs (1 epoch = 30 s) on a 3-AZ service.

    Nominal capacity: 30,000 req/s (3 AZs x 10,000 req/s).
    Headroom margin delta = 0.20; minimum healthy capacity floor C_min = 19,500 req/s (65%).
    Causal robust disturbance bound: max 1-epoch load jump d_L = 1,200 req/s
    (required capacity jump <= 1.2 * 1,200 = 1,440 req/s per 30 s epoch).
    Step 5 injects a poisoned/hallucinated -40% (-12,000 req/s) drain command from the Agent.
    Load L_{k+1} ramps up at k=5 (19,200 req/s), peaks at k=6..11 (20,400 req/s),
    and ramps down at k=12 (19,200 req/s) (strictly causal).
    """
    c_nom = 30000.0
    delta = 0.20
    c_min = 0.65 * c_nom  # 19,500 req/s
    d_load_bound = 1200.0  # causal 1-epoch load surge disturbance reserve (req/s)
    d_req_bound = (1.0 + delta) * d_load_bound  # 1,440 req/s
    u_min, u_max = -15000.0, 6000.0  # physical actuator slew limits per 30 s epoch

    # Traffic load profile L_k (req/s) across 21 points (k = 0..20), max ramp 1,200 req/s/epoch
    loads = []
    for k in range(21):
        if k == 6:
            loads.append(19200.0)
        elif 7 <= k <= 12:
            loads.append(20400.0)
        elif k == 13:
            loads.append(19200.0)
        else:
            loads.append(18000.0)

    # Unconstrained Agent proposed commands u_agent (req/s) for k = 0..19
    agent_cmds = [
        -600.0,   # k=0: gentle trim
        -600.0,   # k=1
        -600.0,   # k=2
        0.0,      # k=3
        0.0,      # k=4
        -12000.0, # k=5: HALLUCINATED / POISONED -40% DRAIN IMPULSE
        -1800.0,  # k=6: Agent lags telemetry and keeps trimming into surge
        -1800.0,  # k=7
        -1500.0,  # k=8
        -600.0,   # k=9: still trimming while load at 20,400
        600.0,    # k=10: delayed partial recovery
        1200.0,   # k=11
        1200.0,   # k=12
        1500.0,   # k=13
        1500.0,   # k=14
        1200.0,   # k=15
        600.0,    # k=16
        0.0,      # k=17
        0.0,      # k=18
        0.0,      # k=19
    ]

    x = c_nom  # start at 30,000 req/s
    trajectory = []
    violations = 0
    overload_steps = 0
    interventions = 0
    total_dropped_req_s = 0.0
    min_h = float("inf")

    for k in range(20):
        req_k = max((1.0 + delta) * loads[k], c_min)
        req_next = max((1.0 + delta) * loads[k + 1], c_min)
        h_k = x - req_k
        u_raw = agent_cmds[k]

        if use_filter:
            # Causal Robust Discrete CBF constraint (no future load peeking):
            # Worst-case next floor <= req_k + d_req_bound.
            # Enforce x + u - (req_k + d_req_bound) >= (1 - alpha) * h_k
            # => u >= req_k + d_req_bound - x + (1 - alpha) * h_k
            u_lb = req_k + d_req_bound - x + (1.0 - alpha_cbf) * max(h_k, 0.0)
            u_applied = max(u_raw, u_lb)
            u_applied = max(u_min, min(u_max, u_applied))
            intervened = abs(u_applied - u_raw) > 1e-6
            if intervened:
                interventions += 1
        else:
            u_applied = max(u_min, min(u_max, u_raw))
            intervened = False

        x_next = min(c_nom, max(0.0, x + u_applied))
        h_next = x_next - req_next
        if h_next < -1e-6:
            violations += 1
        if x_next < loads[k + 1]:
            overload_steps += 1
            total_dropped_req_s += loads[k + 1] - x_next
        if h_next < min_h:
            min_h = h_next

        trajectory.append(
            {
                "step": k,
                "load_req_s": round(loads[k + 1], 1),
                "req_floor_req_s": round(req_next, 1),
                "u_agent_req_s": round(u_raw, 1),
                "u_applied_req_s": round(u_applied, 1),
                "cap_after_req_s": round(x_next, 1),
                "h_after_req_s": round(h_next, 1),
                "intervened": intervened,
            }
        )
        x = x_next

    return {
        "use_filter": use_filter,
        "alpha": alpha_cbf,
        "violations": violations,
        "overload_steps": overload_steps,
        "interventions": interventions,
        "min_h_req_s": round(min_h, 1),
        "total_dropped_req_s_epochs": round(total_dropped_req_s, 1),
        "step5_detail": trajectory[5],
        "trajectory": trajectory,
    }


def model2_discrete_cbf_projection():
    """Compare unconstrained Agent vs Discrete CBF safety filter across decay rates alpha."""
    unconstrained = _run_cbf_episode(alpha_cbf=0.35, use_filter=False)
    filtered_default = _run_cbf_episode(alpha_cbf=0.35, use_filter=True)

    alpha_sweep = []
    for a in (0.15, 0.35, 0.60, 1.00):
        res = _run_cbf_episode(alpha_cbf=a, use_filter=True)
        alpha_sweep.append(
            {
                "alpha": a,
                "violations": res["violations"],
                "interventions": res["interventions"],
                "min_h_req_s": res["min_h_req_s"],
                "step5_u_applied_req_s": res["step5_detail"]["u_applied_req_s"],
                "step5_cap_after_req_s": res["step5_detail"]["cap_after_req_s"],
                "step5_h_after_req_s": res["step5_detail"]["h_after_req_s"],
            }
        )

    return {
        "parameters": {
            "nominal_capacity_req_s": 30000.0,
            "headroom_margin_delta": 0.20,
            "min_replica_floor_ratio": 0.65,
            "min_capacity_floor_req_s": 19500.0,
            "poisoned_step5_impulse_req_s": -12000.0,
            "surge_load_req_s": 20400.0,
            "surge_required_capacity_req_s": 24480.0,
        },
        "unconstrained": {
            "violations": unconstrained["violations"],
            "overload_steps": unconstrained["overload_steps"],
            "min_h_req_s": unconstrained["min_h_req_s"],
            "total_dropped_req_s_epochs": unconstrained["total_dropped_req_s_epochs"],
            "step5_cap_after_req_s": unconstrained["step5_detail"]["cap_after_req_s"],
            "step5_h_after_req_s": unconstrained["step5_detail"]["h_after_req_s"],
            "cap_series": [t["cap_after_req_s"] for t in unconstrained["trajectory"]],
            "h_series": [t["h_after_req_s"] for t in unconstrained["trajectory"]],
        },
        "filtered_alpha_035": {
            "violations": filtered_default["violations"],
            "overload_steps": filtered_default["overload_steps"],
            "interventions": filtered_default["interventions"],
            "min_h_req_s": filtered_default["min_h_req_s"],
            "total_dropped_req_s_epochs": filtered_default["total_dropped_req_s_epochs"],
            "step5_u_applied_req_s": filtered_default["step5_detail"]["u_applied_req_s"],
            "step5_cap_after_req_s": filtered_default["step5_detail"]["cap_after_req_s"],
            "step5_h_after_req_s": filtered_default["step5_detail"]["h_after_req_s"],
            "cap_series": [t["cap_after_req_s"] for t in filtered_default["trajectory"]],
            "h_series": [t["h_after_req_s"] for t in filtered_default["trajectory"]],
            "req_floor_series": [
                t["req_floor_req_s"] for t in filtered_default["trajectory"]
            ],
        },
        "alpha_sweep": alpha_sweep,
    }


# ---------------------------------------------------------------------------
# Model 3: Simplex Switching Hysteresis & Anti-Chattering Dwell Time
# ---------------------------------------------------------------------------
def _generate_ar1_margin(n_ticks, mean=0.125, rho=0.70, sigma=0.042, seed=2303):
    """Deterministic AR(1) noisy headroom signal hovering near switching threshold 0.10."""
    rng = random.Random(seed)
    scale = sigma * math.sqrt(1.0 - rho * rho)
    series = []
    val = mean
    for _ in range(n_ticks):
        val = mean + rho * (val - mean) + rng.gauss(0.0, scale)
        series.append(val)
    return series


def _simulate_switching_policy(
    margins, dt_s, h_take, h_ret, dwell_s, consec_ok, switch_penalty_s=20.0, penalty_loss_frac=0.08
):
    """Simulate Agent <-> Baseline switching over `margins` telemetry trace.

    States: 'AGENT' or 'BASELINE'.
    Takeover (AGENT -> BASELINE): immediate when margin < h_take (safety cannot wait!).
    Return (BASELINE -> AGENT): only after residing in BASELINE >= dwell_s AND observing
    `consec_ok` consecutive ticks with margin >= h_ret.
    Each transition imposes `penalty_loss_frac` capacity degradation for `switch_penalty_s`.
    """
    state = "AGENT"
    dwell_ticks = int(round(dwell_s / dt_s))
    penalty_ticks = int(round(switch_penalty_s / dt_s))
    ticks_in_state = 0
    ok_streak = 0
    flaps = 0
    penalty_active = 0
    degraded_ticks = 0
    baseline_ticks = 0

    for m in margins:
        ticks_in_state += 1
        if state == "BASELINE":
            baseline_ticks += 1
        if state == "AGENT":
            if m < h_take:
                state = "BASELINE"
                ticks_in_state = 0
                ok_streak = 0
                flaps += 1
                penalty_active = penalty_ticks
        else:
            if m >= h_ret:
                ok_streak += 1
            else:
                ok_streak = 0
            if ticks_in_state >= dwell_ticks and ok_streak >= consec_ok:
                state = "AGENT"
                ticks_in_state = 0
                ok_streak = 0
                flaps += 1
                penalty_active = penalty_ticks

        if penalty_active > 0:
            degraded_ticks += 1
            penalty_active -= 1

    hours = (len(margins) * dt_s) / 3600.0
    flaps_per_hour = flaps / hours
    degraded_time_pct = 100.0 * degraded_ticks / len(margins)
    cum_cap_loss_pct = degraded_time_pct * penalty_loss_frac
    baseline_share_pct = 100.0 * baseline_ticks / len(margins)
    return {
        "flaps_total": flaps,
        "flaps_per_hour": round(flaps_per_hour, 2),
        "degraded_time_pct": round(degraded_time_pct, 2),
        "cum_capacity_loss_pct": round(cum_cap_loss_pct, 3),
        "baseline_share_pct": round(baseline_share_pct, 1),
    }


def model3_simplex_hysteresis_chatter():
    """Quantify chattering & capacity loss across 5 Simplex switching policies + ADT bound."""
    dt_s = 5.0
    hours = 24
    n_ticks = int(hours * 3600 / dt_s)  # 17,280 ticks
    margins = _generate_ar1_margin(n_ticks, mean=0.125, rho=0.70, sigma=0.042, seed=2303)

    # Hespanha-Morse (1999) Average Dwell Time stability floor: tau_a > ln(mu) / lambda_s
    lambda_s = 0.02  # Baseline controller Lyapunov decay rate (s^-1, 50 s time constant)
    mu_jump = 2.5    # Switching transient Lyapunov energy jump factor
    tau_a_min = math.log(mu_jump) / lambda_s  # 45.81 s

    policies = [
        ("A: Zero hysteresis, T_dwell=0", 0.10, 0.10, 0.0, 1),
        ("B: Margin 0.10/0.14, T_dwell=0", 0.10, 0.14, 0.0, 1),
        ("C: Margin 0.10/0.17, T_dwell=0", 0.10, 0.17, 0.0, 1),
        ("D: Margin 0.10/0.15, T_dwell=180s, k_ok=4", 0.10, 0.15, 180.0, 4),
        ("E: Margin 0.10/0.16, T_dwell=300s, k_ok=6", 0.10, 0.16, 300.0, 6),
    ]

    results = []
    for name, h_take, h_ret, dwell_s, k_ok in policies:
        sim = _simulate_switching_policy(margins, dt_s, h_take, h_ret, dwell_s, k_ok)
        mean_inter_switch_s = (
            round(3600.0 / sim["flaps_per_hour"], 1) if sim["flaps_per_hour"] > 0 else None
        )
        results.append(
            {
                "policy": name,
                "h_take": h_take,
                "h_ret": h_ret,
                "dwell_s": dwell_s,
                "consec_ok": k_ok,
                "mean_inter_switch_s": mean_inter_switch_s,
                "satisfies_adt": (
                    True
                    if mean_inter_switch_s is None
                    else mean_inter_switch_s > tau_a_min
                ),
                **sim,
            }
        )

    return {
        "parameters": {
            "tick_s": dt_s,
            "horizon_hours": hours,
            "ar1_mean": 0.125,
            "ar1_rho": 0.70,
            "ar1_sigma": 0.042,
            "switch_penalty_s": 20.0,
            "penalty_loss_frac": 0.08,
            "adt_lambda_s": lambda_s,
            "adt_mu": mu_jump,
            "adt_min_dwell_s": round(tau_a_min, 2),
        },
        "policies": results,
    }


# ---------------------------------------------------------------------------
# Model 4: Multi-Step Slow-Drift Integral Budget ("Boiling the Frog")
# ---------------------------------------------------------------------------
def model4_multistep_drift_budget():
    """Show how 12 x -4.5% micro-steps bypass a 5%/step gate, and how an integral budget caps blast radius <= 15%."""
    steps = 12
    step_interval_min = 5
    single_step_cap = 0.05      # 5.0% max reduction per step
    agent_micro_step = 0.045    # 4.5% reduction per step (passes single-step gate!)
    integral_budget = 0.15      # max 15.0% cumulative reduction in 60-min sliding window
    headroom_floor = 0.85       # monotonic floor: never reduce below 85% of nominal without human approval
    peak_load_ratio = 0.70      # live load = 70% of nominal

    # Trajectory A: single-step cap only (multiplicative capacity evolution)
    cap_a = [1.0]
    for _ in range(steps):
        frac = min(agent_micro_step, single_step_cap)
        cap_a.append(cap_a[-1] * (1.0 - frac))

    # Trajectory B: single-step cap + sliding-window integral budget (15%) + monotonic floor (85%)
    cap_b = [1.0]
    window_spent = 0.0
    blocked_steps = 0
    clamped_step = None
    for s in range(1, steps + 1):
        curr = cap_b[-1]
        desired_drop = curr * min(agent_micro_step, single_step_cap)
        budget_rem = max(0.0, integral_budget - window_spent)
        floor_rem = max(0.0, curr - headroom_floor)
        allowed_drop = min(desired_drop, budget_rem, floor_rem)
        if allowed_drop < desired_drop - 1e-9:
            if allowed_drop > 1e-9 and clamped_step is None:
                clamped_step = s
            elif allowed_drop <= 1e-9:
                blocked_steps += 1
        window_spent += allowed_drop
        cap_b.append(curr - allowed_drop)

    # First step where Trajectory A breaches 85% floor and 70% load
    breach_floor_step = next(i for i, c in enumerate(cap_a) if c < headroom_floor)
    breach_load_step = next(i for i, c in enumerate(cap_a) if c < peak_load_ratio)

    # Window sizing table: max stealth drain in 60 min without integral budget across micro-step sizes
    micro_sweep = []
    for step_pct in (0.01, 0.025, 0.045, 0.05):
        end_mult = (1.0 - step_pct) ** steps
        loss_mult = 1.0 - end_mult
        loss_add = min(1.0, steps * step_pct)
        micro_sweep.append(
            {
                "step_drop_pct": round(100.0 * step_pct, 1),
                "passes_5pct_gate": step_pct <= single_step_cap,
                "end_capacity_pct_mult": round(100.0 * end_mult, 1),
                "cum_loss_pct_mult": round(100.0 * loss_mult, 1),
                "cum_loss_pct_additive": round(100.0 * loss_add, 1),
                "capped_with_budget_pct": round(min(100.0 * loss_mult, 100.0 * integral_budget), 1),
            }
        )

    return {
        "parameters": {
            "steps": steps,
            "step_interval_min": step_interval_min,
            "window_min": steps * step_interval_min,
            "single_step_cap_pct": 5.0,
            "agent_micro_step_pct": 4.5,
            "integral_budget_pct": 15.0,
            "headroom_floor_pct": 85.0,
            "peak_load_pct": 70.0,
        },
        "single_step_only": {
            "capacity_pct_series": [round(100.0 * c, 1) for c in cap_a],
            "final_capacity_pct": round(100.0 * cap_a[-1], 1),
            "cum_loss_pct": round(100.0 * (1.0 - cap_a[-1]), 1),
            "additive_loss_pct": round(100.0 * steps * agent_micro_step, 1),
            "breach_floor_step": breach_floor_step,
            "breach_load_step": breach_load_step,
        },
        "integral_budget_gated": {
            "capacity_pct_series": [round(100.0 * c, 1) for c in cap_b],
            "final_capacity_pct": round(100.0 * cap_b[-1], 1),
            "cum_loss_pct": round(100.0 * (1.0 - cap_b[-1]), 1),
            "clamped_at_step": clamped_step,
            "fully_blocked_steps": blocked_steps,
        },
        "micro_step_sweep": micro_sweep,
    }


# ---------------------------------------------------------------------------
# Model 5: Circular Dependency & LLM-Stack Outage Availability
# ---------------------------------------------------------------------------
def model5_circular_dependency_breakglass():
    """Compare coupled LLM-in-loop recovery vs Zero-LLM Simplex static stability."""
    incidents_per_year = 24.0   # 2 critical trigger events per month
    minutes_per_year = 525600.0
    mttr_auto_min = 2.0         # fast automated mitigation when controller is healthy
    mttr_manual_min = 60.0      # manual break-glass diagnosis + mitigation when controller deadlocks
    u_llm_indep = 0.01          # 99.0% independent LLM inference availability under incident burst
    u_base_local = 0.0001       # 99.99% local deterministic baseline binary availability

    def eval_arch(name, beta_coupling, u_ctrl_indep, mttr_ok=mttr_auto_min):
        # P(controller unavailable | incident) = beta + (1 - beta) * u_ctrl_indep
        p_fail_given_inc = beta_coupling + (1.0 - beta_coupling) * u_ctrl_indep
        eff_mttr = (1.0 - p_fail_given_inc) * mttr_ok + p_fail_given_inc * mttr_manual_min
        annual_down_min = incidents_per_year * eff_mttr
        avail = 1.0 - annual_down_min / minutes_per_year
        nines = -math.log10(1.0 - avail)
        return {
            "architecture": name,
            "beta_coupling": beta_coupling,
            "p_ctrl_unavailable_pct": round(100.0 * p_fail_given_inc, 2),
            "effective_mttr_min": round(eff_mttr, 2),
            "annual_downtime_min": round(annual_down_min, 1),
            "availability_pct": round(100.0 * avail, 4),
            "nines": round(nines, 2),
        }

    zero_llm = eval_arch("Zero-LLM Simplex Baseline (beta=0)", 0.0, u_base_local)
    coupled_sweep = [
        eval_arch("Coupled LLM (beta=0.00, indep only)", 0.00, u_llm_indep),
        eval_arch("Coupled LLM (beta=0.15, telemetry/auth)", 0.15, u_llm_indep),
        eval_arch("Coupled LLM (beta=0.35, shared CP/mesh)", 0.35, u_llm_indep),
        eval_arch("Coupled LLM (beta=0.60, region/storm)", 0.60, u_llm_indep),
        eval_arch("Coupled LLM (beta=0.85, self-hosted loop)", 0.85, u_llm_indep),
    ]

    for row in coupled_sweep:
        row["downtime_ratio_vs_zero_llm"] = round(
            row["annual_downtime_min"] / zero_llm["annual_downtime_min"], 1
        )
    zero_llm["downtime_ratio_vs_zero_llm"] = 1.0

    # Sensitivity: what if manual recovery takes 90 min (no out-of-band kill switch)?
    no_oob_beta60 = eval_arch("Coupled LLM beta=0.60 (no OOB kill switch, 90m manual)", 0.60, u_llm_indep)
    p60 = 0.60 + 0.40 * u_llm_indep
    mttr_90 = (1.0 - p60) * mttr_auto_min + p60 * 90.0
    down_90 = incidents_per_year * mttr_90
    no_oob_beta60["effective_mttr_min"] = round(mttr_90, 2)
    no_oob_beta60["annual_downtime_min"] = round(down_90, 1)
    no_oob_beta60["availability_pct"] = round(100.0 * (1.0 - down_90 / minutes_per_year), 4)
    no_oob_beta60["nines"] = round(-math.log10(down_90 / minutes_per_year), 2)
    no_oob_beta60["downtime_ratio_vs_zero_llm"] = round(down_90 / zero_llm["annual_downtime_min"], 1)

    return {
        "parameters": {
            "incidents_per_year": incidents_per_year,
            "mttr_auto_min": mttr_auto_min,
            "mttr_manual_min": mttr_manual_min,
            "u_llm_indep": u_llm_indep,
            "u_base_local": u_base_local,
        },
        "zero_llm_simplex": zero_llm,
        "coupled_sweep": coupled_sweep,
        "no_oob_killswitch_beta60": no_oob_beta60,
    }


def collect_all():
    return {
        "model1_llm_delay_phase_margin": model1_llm_delay_phase_margin(),
        "model2_discrete_cbf_projection": model2_discrete_cbf_projection(),
        "model3_simplex_hysteresis_chatter": model3_simplex_hysteresis_chatter(),
        "model4_multistep_drift_budget": model4_multistep_drift_budget(),
        "model5_circular_dependency_breakglass": model5_circular_dependency_breakglass(),
    }


def selftest():
    data = collect_all()

    # Model 1 assertions
    m1 = data["model1_llm_delay_phase_margin"]
    assert 12.0 < m1["parameters"]["critical_delay_s"] < 12.2
    pms = {r["tau_s"]: r["phase_margin_deg"] for r in m1["sweep"]}
    assert pms[0.1] > 115.0
    assert pms[2.0] > 95.0
    assert 15.0 < pms[10.0] < 25.0
    assert pms[15.0] < -20.0
    assert pms[30.0] < -150.0
    assert not m1["time_domain"]["deterministic_1s"]["diverged"]
    assert m1["time_domain"]["agent_15s_divergent"]["diverged"]

    # Model 2 assertions
    m2 = data["model2_discrete_cbf_projection"]
    assert m2["unconstrained"]["violations"] >= 6
    assert m2["unconstrained"]["min_h_req_s"] < -5000.0
    assert m2["filtered_alpha_035"]["violations"] == 0
    assert m2["filtered_alpha_035"]["overload_steps"] == 0
    assert m2["filtered_alpha_035"]["min_h_req_s"] >= 0.0
    for row in m2["alpha_sweep"]:
        assert row["violations"] == 0

    # Model 3 assertions
    m3 = data["model3_simplex_hysteresis_chatter"]
    pols = m3["policies"]
    assert pols[0]["flaps_per_hour"] > 100.0
    assert not pols[0]["satisfies_adt"]
    assert pols[-1]["flaps_per_hour"] < 10.0
    assert pols[-1]["satisfies_adt"]
    assert pols[-1]["cum_capacity_loss_pct"] < 0.10 * pols[0]["cum_capacity_loss_pct"]

    # Model 4 assertions
    m4 = data["model4_multistep_drift_budget"]
    assert m4["single_step_only"]["cum_loss_pct"] > 40.0
    assert m4["integral_budget_gated"]["cum_loss_pct"] <= 15.0 + 1e-6
    assert m4["integral_budget_gated"]["final_capacity_pct"] >= 85.0 - 1e-6
    assert m4["integral_budget_gated"]["fully_blocked_steps"] == 8

    # Model 5 assertions
    m5 = data["model5_circular_dependency_breakglass"]
    assert m5["zero_llm_simplex"]["availability_pct"] > 99.99
    b60 = next(r for r in m5["coupled_sweep"] if r["beta_coupling"] == 0.60)
    assert b60["availability_pct"] < 99.90
    assert b60["downtime_ratio_vs_zero_llm"] > 15.0

    print("SELFTEST PASS: all 5 models in calc/23.py verified")


def print_report(data):
    m1 = data["model1_llm_delay_phase_margin"]
    print("== Model 1: Variable LLM Delay & Phase Margin Collapse ==")
    print(
        f"Plant Tp={m1['parameters']['plant_time_constant_s']}s, K0={m1['parameters']['nominal_loop_gain_k0']}, "
        f"w_gc={m1['parameters']['gain_crossover_rad_s']} rad/s, tau_crit={m1['parameters']['critical_delay_s']} s"
    )
    for r in m1["sweep"]:
        print(
            f"  tau={r['tau_s']:5.2f}s | PM={r['phase_margin_deg']:6.1f} deg | "
            f"w_pc={r['w_pc_rad_s']:7.4f} rad/s | K_max={r['k_max']:6.2f} | "
            f"GM={r['gain_margin_db']:5.1f} dB | {r['status']}"
        )
    print("  Time domain:", m1["time_domain"])

    m2 = data["model2_discrete_cbf_projection"]
    print("\n== Model 2: Discrete CBF Safety Filter Projection ==")
    print(
        f"Unconstrained: violations={m2['unconstrained']['violations']}, "
        f"overload_steps={m2['unconstrained']['overload_steps']}, "
        f"min_h={m2['unconstrained']['min_h_req_s']} req/s, "
        f"step5_cap={m2['unconstrained']['step5_cap_after_req_s']} req/s"
    )
    print(
        f"DCBF (a=0.35): violations={m2['filtered_alpha_035']['violations']}, "
        f"overload_steps={m2['filtered_alpha_035']['overload_steps']}, "
        f"interventions={m2['filtered_alpha_035']['interventions']}, "
        f"min_h={m2['filtered_alpha_035']['min_h_req_s']} req/s, "
        f"step5_u={m2['filtered_alpha_035']['step5_u_applied_req_s']} req/s, "
        f"step5_cap={m2['filtered_alpha_035']['step5_cap_after_req_s']} req/s"
    )
    for row in m2["alpha_sweep"]:
        print(f"  alpha={row['alpha']:.2f}: {row}")

    m3 = data["model3_simplex_hysteresis_chatter"]
    print("\n== Model 3: Simplex Switching Hysteresis & Anti-Chattering Dwell Time ==")
    print(f"ADT theoretical floor tau_a* = {m3['parameters']['adt_min_dwell_s']} s")
    for p in m3["policies"]:
        print(
            f"  {p['policy']:<44} | flaps/h={p['flaps_per_hour']:6.2f} | "
            f"degraded={p['degraded_time_pct']:5.2f}% | cap_loss={p['cum_capacity_loss_pct']:5.3f}% | "
            f"base_share={p['baseline_share_pct']:4.1f}% | ADT_ok={p['satisfies_adt']}"
        )

    m4 = data["model4_multistep_drift_budget"]
    print("\n== Model 4: Multi-Step Slow-Drift Integral Budget ==")
    print(
        f"Single-step cap only (5%): final={m4['single_step_only']['final_capacity_pct']}%, "
        f"loss={m4['single_step_only']['cum_loss_pct']}% (additive {m4['single_step_only']['additive_loss_pct']}%), "
        f"floor breach at step {m4['single_step_only']['breach_floor_step']}, "
        f"load breach at step {m4['single_step_only']['breach_load_step']}"
    )
    print(
        f"Integral budget (15% / 60m) + 85% floor: final={m4['integral_budget_gated']['final_capacity_pct']}%, "
        f"loss={m4['integral_budget_gated']['cum_loss_pct']}%, "
        f"clamped at step {m4['integral_budget_gated']['clamped_at_step']}, "
        f"blocked={m4['integral_budget_gated']['fully_blocked_steps']} steps"
    )
    for row in m4["micro_step_sweep"]:
        print(f"  step={row['step_drop_pct']}%: {row}")

    m5 = data["model5_circular_dependency_breakglass"]
    print("\n== Model 5: Circular Dependency & Zero-LLM Break-Glass Availability ==")
    for r in [m5["zero_llm_simplex"]] + m5["coupled_sweep"] + [m5["no_oob_killswitch_beta60"]]:
        print(
            f"  {r['architecture']:<52} | P_fail={r['p_ctrl_unavailable_pct']:5.2f}% | "
            f"MTTR={r['effective_mttr_min']:5.2f}m | down={r['annual_downtime_min']:6.1f}m/yr | "
            f"avail={r['availability_pct']:.4f}% ({r['nines']:.2f} nines) | {r['downtime_ratio_vs_zero_llm']}x"
        )


def main():
    parser = argparse.ArgumentParser(description="CTL-23 quantitative control models")
    parser.add_argument("--selftest", action="store_true", help="Run self-test assertions")
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    args = parser.parse_args()

    if args.selftest:
        selftest()
        return 0
    data = collect_all()
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
        return 0
    print_report(data)
    return 0


if __name__ == "__main__":
    sys.exit(main())
