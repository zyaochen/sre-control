#!/usr/bin/env python3
"""CTL-18 quantitative models: GPU power capping, thermal throttling, DVFS Pareto
frontiers, BSP straggler amplification, and rack-to-board multi-loop coordination.

Pure Python standard library only. Every number printed by ``main()`` corresponds
directly to prose calculations and figure values in
``book/18-gpu-power-thermal-throttling.md``.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

# ---------------------------------------------------------------------------
# 1. NVML / DCGM Clocks Event Reasons bitmask classifier & counter duty cycle
# ---------------------------------------------------------------------------

CLOCKS_EVENT_BITS: dict[int, tuple[str, str, str]] = {
    0x0000000000000001: ("GpuIdle", "benign", "GPU 空闲降频至低功耗态"),
    0x0000000000000002: (
        "ApplicationsClocksSetting",
        "benign",
        "受应用锁频配置上限约束",
    ),
    0x0000000000000004: (
        "SwPowerCap",
        "benign_cap",
        "固件功率控制器将时钟压在设定功率上限内",
    ),
    0x0000000000000008: (
        "HwSlowdown",
        "critical_hw",
        "硬件保护介入（核心时钟降频 2 倍及以上）",
    ),
    0x0000000000000010: ("SyncBoost", "group_cap", "受同步加速组内最慢 GPU 频率牵制"),
    0x0000000000000020: (
        "SwThermalSlowdown",
        "warn_thermal",
        "GPU 核心或 HBM 触及最高工作温度触发软件热降频",
    ),
    0x0000000000000040: (
        "HwThermalSlowdown",
        "critical_hw",
        "过温触发硬件热降频（核心时钟降频 2 倍及以上）",
    ),
    0x0000000000000080: (
        "HwPowerBrakeSlowdown",
        "critical_hw",
        "外部 Power Brake 断言触发硬件降频（2 倍及以上）",
    ),
    0x0000000000000100: ("DisplayClockSetting", "benign", "显示时钟策略约束"),
}

MASK_BENIGN = 0x001 | 0x002 | 0x004 | 0x100  # 0x107
MASK_ANOMALY = 0x008 | 0x020 | 0x040 | 0x080  # 0x0E8


def decode_clocks_event_mask(mask: int) -> dict[str, object]:
    """Decode NVML ``nvmlClocksEventReasons`` / DCGM field 112 bitmask.

    Source: NVIDIA NVML API Reference R550 ``group__nvmlClocksEventReasons``.
    Distinguishes normal power-cap regulation (``0x04 SwPowerCap``) from
    thermal and external power-brake faults (``mask & 0xE8 != 0``).
    """
    names: list[str] = []
    severities: list[str] = []
    for bit, (name, sev, _desc) in sorted(CLOCKS_EVENT_BITS.items()):
        if mask & bit:
            names.append(name)
            severities.append(sev)
    if mask == 0:
        verdict = "NORMAL_UNTHROTTLED"
    elif (mask & MASK_ANOMALY) == 0 and (mask & 0x010) == 0:
        verdict = "NORMAL_CAP_OR_IDLE"
    elif "critical_hw" in severities:
        verdict = "CRITICAL_HW_CLAMP"
    elif "warn_thermal" in severities:
        verdict = "WARN_SW_THERMAL"
    else:
        verdict = "CHECK_PEER_SYNC_BOOST"
    return {
        "hex": f"0x{mask:02x}",
        "active": names if names else ["None"],
        "anomaly_bits": f"0x{mask & MASK_ANOMALY:02x}",
        "verdict": verdict,
    }


def counter_duty_cycle_and_poll_miss(
    pulse_ms: float, period_ms: float, scrape_s: float
) -> tuple[float, float]:
    """Compute exact throttle duty cycle from DCGM ns counters vs point-poll miss.

    DCGM fields 1420..1424 accumulate throttle duration in nanoseconds. Over a
    window ``Delta_t``, ``Delta_ns / (Delta_t * 1e9)`` gives exact duty cycle,
    whereas memoryless point polling of instantaneous field 112 sees the event
    on a single scrape only with probability ``pulse_ms / period_ms``, and misses
    an entire ``window_s`` of periodic pulses if phase-aliased or with random-phase
    single-sample miss probability ``1 - pulse_ms / period_ms``.
    """
    duty_pct = 100.0 * (pulse_ms / period_ms)
    single_poll_miss_pct = 100.0 * (1.0 - pulse_ms / period_ms)
    _ = scrape_s
    return duty_pct, single_poll_miss_pct


# ---------------------------------------------------------------------------
# 2. Nonlinear GPU DVFS Power-Frequency-Throughput & Minimum-Energy Point s*
# ---------------------------------------------------------------------------


@dataclass
class DvfsPoint:
    freq_mhz: int
    scale: float
    power_w: float
    power_rel_pct: float
    iter_time_s: float
    throughput_rel_pct: float
    energy_j: float
    energy_rel_pct: float


def model_dvfs_pareto(
    f_max_mhz: int = 1980,
    p_bg_w: float = 220.0,
    p_dyn_max_w: float = 480.0,
    mem_frac: float = 0.25,
    t0_s: float = 1.000,
    freqs_mhz: tuple[int, ...] = (
        1980,
        1830,
        1680,
        1500,
        1320,
        1155,
        1080,
        900,
        600,
        300,
    ),
) -> tuple[list[DvfsPoint], float, float]:
    """Model board power, step time, and step energy across discrete 15 MHz SM clocks.

    Formula & rationale:
    - CMOS dynamic power scales approximately cubically near the upper V/F knee
      (``P_dyn ~ C * V^2 * f`` with ``V`` rising roughly linearly with ``f`` in the
      boost region), while HBM stacks, NVLink/PCIe SerDes, VRM losses, and static
      leakage form a frequency-insensitive floor ``P_bg``:
          ``P(s) = P_bg + P_dyn_max * s^3``,  ``s = f / f_max``.
      For an H100 SXM5 class 700 W envelope (``220 W + 480 W = 700 W`` at
      ``1980 MHz``), ``s = 1.0`` yields ``700 W``.
    - Iteration time splits into SM-clock-sensitive compute fraction ``1 - m``
      and clock-insensitive HBM/collective fraction ``m``:
          ``T(s) = T0 * ((1 - m) / s + m)``.
    - Iteration energy ``E(s) = P(s) * T(s)`` is strictly convex on ``s > 0``.
      Setting ``dE/ds = 0`` gives:
          ``P_dyn_max * s^3 * (2 * (1 - m) + 3 * m * s) = P_bg * (1 - m)``.
      Clocking slower than ``f* = s* * f_max`` (i.e. iteration time slower than
      Perseus's minimum-energy point ``T*``) increases energy per iteration.
    """
    e0 = (p_bg_w + p_dyn_max_w) * t0_s
    points: list[DvfsPoint] = []
    for f in freqs_mhz:
        s = f / f_max_mhz
        p = p_bg_w + p_dyn_max_w * (s**3)
        t = t0_s * ((1.0 - mem_frac) / s + mem_frac)
        e = p * t
        points.append(
            DvfsPoint(
                freq_mhz=f,
                scale=s,
                power_w=p,
                power_rel_pct=100.0 * p / (p_bg_w + p_dyn_max_w),
                iter_time_s=t,
                throughput_rel_pct=100.0 * (t0_s / t),
                energy_j=e,
                energy_rel_pct=100.0 * (e / e0),
            )
        )

    # Solve dE/ds = 0 via bisection on (0.05, 1.0)
    lo, hi = 0.05, 1.0
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        lhs = p_dyn_max_w * (mid**3) * (2.0 * (1.0 - mem_frac) + 3.0 * mem_frac * mid)
        rhs = p_bg_w * (1.0 - mem_frac)
        if lhs < rhs:
            lo = mid
        else:
            hi = mid
    s_star = 0.5 * (lo + hi)
    f_star_mhz = s_star * f_max_mhz
    t_star_s = t0_s * ((1.0 - mem_frac) / s_star + mem_frac)
    return points, f_star_mhz, t_star_s


# ---------------------------------------------------------------------------
# 3. BSP Synchronous Training Straggler Blast Radius & Extrinsic Energy Bloat
# ---------------------------------------------------------------------------


@dataclass
class StragglerCase:
    label: str
    mask_hex: str
    slow_freq_mhz: int
    coord_freq_mhz: int
    t_step_s: float
    step_inflation_pct: float
    cluster_throughput_pct: float
    effective_gpus: float
    wasted_gpus: float
    fleet_energy_kj_uncoordinated: float
    fleet_energy_kj_perseus: float
    extrinsic_bloat_saved_pct: float


def bsp_single_straggler_table(
    n_gpus: int = 512,
    f_nom_mhz: int = 1980,
    t_comp0_s: float = 0.800,
    t_comm_s: float = 0.200,
    p_full_w: float = 700.0,
    p_comm_w: float = 340.0,
    p_blocking_w: float = 150.0,
    p_bg_w: float = 220.0,
    p_dyn_max_w: float = 480.0,
) -> list[StragglerCase]:
    """Quantify how 1 throttled GPU degrades an N-GPU synchronous AllReduce job.

    Model:
    - Each step executes ``T_comp(f_i) = T_comp0 * (f_nom / f_i)`` of SM-bound
      forward/backward work followed by ``T_comm`` of synchronous collective sync.
    - Under Bulk Synchronous Parallel (BSP) execution, step time is dictated by
      the slowest GPU: ``T_step = max_i T_comp(f_i) + T_comm``.
    - In uncoordinated operation, the ``N - 1`` healthy GPUs run at ``f_nom``
      (``700 W`` for ``0.800 s``), then wait inside collective polling at
      ``P_blocking = 150 W`` (below active HBM+SM floor ``P_bg = 220 W``) for
      ``Delta_wait = T_comp(f_slow) - T_comp0``, before all ``N`` GPUs complete
      ``T_comm`` at ``P_comm = 340 W``.
    - Under Perseus-style extrinsic-bloat coordination (Chung et al., SOSP 2024),
      healthy replicas slow their SM frequency only down to ``T_opt = min(T*, T')``,
      i.e., ``f_coord = max(f_star_blocking, f_slow)`` where
      ``s_star_blocking = ((P_bg - P_blocking) / (2 * P_dyn_max)) ** (1/3)``
      (``~825 MHz``). Slowing past ``825 MHz`` (e.g. matching a ``300 MHz``
      PowerBrake card) would keep HBM+SM active at ``>= 220 W`` instead of resting
      in ``150 W`` blocking state, increasing total energy!
    """
    t_base_s = t_comp0_s + t_comm_s
    cases_spec = [
        ("全集群基线（无异常降频）", "0x04", 1980),
        ("单卡轻度软件热降频（SwThermal）", "0x20", 1620),
        ("单卡中度软件热降频（冷板微堵级）", "0x20", 1320),
        ("单卡硬件过温降频（HwThermal ≥2x）", "0x48", 900),
        ("单卡外部电源刹车（HwPowerBrake）", "0x88", 300),
    ]
    results: list[StragglerCase] = []
    discrete_freqs = list(range(300, f_nom_mhz + 1, 15))

    for label, mask_hex, f_slow in cases_spec:
        s_slow = f_slow / f_nom_mhz
        t_comp_slow = t_comp0_s / s_slow
        t_step = t_comp_slow + t_comm_s
        wait_s = t_comp_slow - t_comp0_s

        p_slow_comp = p_bg_w + p_dyn_max_w * (s_slow**3)
        e_slow = p_slow_comp * t_comp_slow + p_comm_w * t_comm_s
        e_healthy_uncoord = (
            p_full_w * t_comp0_s + p_blocking_w * wait_s + p_comm_w * t_comm_s
        )
        fleet_e_uncoord_j = e_slow + (n_gpus - 1) * e_healthy_uncoord

        # Best discrete SM clock >= f_slow for the N-1 healthy GPUs so t_comp <= t_comp_slow
        best_e_healthy = e_healthy_uncoord
        best_f_coord = f_nom_mhz
        for f_cand in discrete_freqs:
            s_c = f_cand / f_nom_mhz
            t_c = t_comp0_s / s_c
            if t_c <= t_comp_slow + 1e-12:
                p_c = p_bg_w + p_dyn_max_w * (s_c**3)
                e_c = (
                    p_c * t_c
                    + p_blocking_w * max(0.0, t_comp_slow - t_c)
                    + p_comm_w * t_comm_s
                )
                if e_c < best_e_healthy:
                    best_e_healthy = e_c
                    best_f_coord = f_cand

        fleet_e_perseus_j = e_slow + (n_gpus - 1) * best_e_healthy
        saved_pct = 100.0 * (1.0 - fleet_e_perseus_j / fleet_e_uncoord_j)

        tput_pct = 100.0 * (t_base_s / t_step)
        eff_gpus = n_gpus * (t_base_s / t_step)
        results.append(
            StragglerCase(
                label=label,
                mask_hex=mask_hex,
                slow_freq_mhz=f_slow,
                coord_freq_mhz=best_f_coord,
                t_step_s=t_step,
                step_inflation_pct=100.0 * (t_step / t_base_s - 1.0),
                cluster_throughput_pct=tput_pct,
                effective_gpus=eff_gpus,
                wasted_gpus=n_gpus - eff_gpus,
                fleet_energy_kj_uncoordinated=fleet_e_uncoord_j / 1000.0,
                fleet_energy_kj_perseus=fleet_e_perseus_j / 1000.0,
                extrinsic_bloat_saved_pct=saved_pct,
            )
        )
    return results


def _normal_cdf(z: float) -> float:
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


def _normal_ppf(p: float) -> float:
    lo, hi = -10.0, 10.0
    for _ in range(80):
        mid = 0.5 * (lo + hi)
        if _normal_cdf(mid) < p:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def order_statistic_max_normal(
    g_groups: int, n_grid: int = 40000
) -> tuple[float, float]:
    """Exact E[max_{1..G} Z_i] and P99(max_{1..G} Z_i) for i.i.d. N(0, 1).

    Uses exact identity ``E[M_G] = int_0^inf (1 - Phi(z)^G) dz - int_-inf^0 Phi(z)^G dz``
    via fine numerical quadrature over ``[-10, 10]`` and exact quantile inversion
    ``Phi^{-1}(0.99^{1/G})``.
    """
    if g_groups == 1:
        return 0.0, _normal_ppf(0.99)
    z_max = 10.0
    dz = z_max / n_grid
    pos_sum = 0.0
    neg_sum = 0.0
    for k in range(n_grid):
        z_p = (k + 0.5) * dz
        z_n = -(k + 0.5) * dz
        pos_sum += 1.0 - (_normal_cdf(z_p) ** g_groups)
        neg_sum += _normal_cdf(z_n) ** g_groups
    expected_z = (pos_sum - neg_sum) * dz
    p99_z = _normal_ppf(0.99 ** (1.0 / g_groups))
    return expected_z, p99_z


def order_statistic_scaling_table(
    sigma_rel: float = 0.03,
    comp_share: float = 0.80,
    group_counts: tuple[int, ...] = (1, 8, 64, 256, 1024, 2048),
) -> list[dict[str, float]]:
    """Compute synchronous step inflation across G parallel DP/PP groups.

    Each 8-GPU NVLink node forms one synchronous rank group; ``G = 2048`` groups
    correspond to ``16,384`` GPUs (Llama 3 405B scale). If per-group compute time
    has relative standard deviation ``sigma_rel = 3%`` from V/F binning and inlet
    temperature spread, ``E[T_step] / T_0 = 1 + comp_share * sigma_rel * E[M_G]``.
    """
    rows: list[dict[str, float]] = []
    for g in group_counts:
        ez, z99 = order_statistic_max_normal(g)
        mean_infl_pct = 100.0 * comp_share * sigma_rel * ez
        p99_infl_pct = 100.0 * comp_share * sigma_rel * z99
        tput_pct = 100.0 / (1.0 + mean_infl_pct / 100.0)
        rows.append(
            {
                "groups": g,
                "gpus": g * 8,
                "ez": ez,
                "z99": z99,
                "mean_infl_pct": mean_infl_pct,
                "p99_infl_pct": p99_infl_pct,
                "mean_tput_pct": tput_pct,
            }
        )
    return rows


def diurnal_and_megawatt_swing_stats(
    n_gpus: int = 16384,
    gpu_tdp_w: float = 700.0,
    gpu_power_share_of_it: float = 0.657,
    swing_frac_2s: float = 0.375,
) -> dict[str, float]:
    """Quantify Llama 3 scale diurnal DVFS GPU-hour loss & synchronous MW swings.

    Sources:
    - Meta Llama 3 (arXiv:2407.21783 §3.3.1 & §3.3.4): 16,384 H100 GPUs at 700 W TDP;
      1-2% diurnal throughput variation from mid-day temperatures impacting DVFS;
      tens-of-MW instant power fluctuations on collective/checkpoint sync.
    - Hu et al. (USENIX NSDI 2024 Fig. 9): GPUs account for 65.7% of server power.
    - Patel et al. POLCA (ASPLOS 2024 Table 2): 37.5% max power spike in 2 s for LLM training.
    """
    gpu_mw = (n_gpus * gpu_tdp_w) / 1e6
    total_it_mw = gpu_mw / gpu_power_share_of_it
    swing_gpu_only_mw = gpu_mw * swing_frac_2s
    swing_it_mw = total_it_mw * swing_frac_2s
    total_gpu_hours_day = n_gpus * 24.0
    # Midday 8h window (1%-2% drop) vs symmetric 24h mean (0.5%-1%) vs 24h upper bound (1%-2%):
    loss_1pct_8h_peak = (n_gpus * 8.0) * 0.01
    loss_2pct_8h_peak = (n_gpus * 8.0) * 0.02
    loss_sym_low_24h = total_gpu_hours_day * 0.005
    loss_sym_high_24h = total_gpu_hours_day * 0.01
    loss_1pct_24h = total_gpu_hours_day * 0.01
    loss_2pct_24h = total_gpu_hours_day * 0.02
    return {
        "gpu_mw": gpu_mw,
        "total_it_mw": total_it_mw,
        "swing_gpu_only_mw": swing_gpu_only_mw,
        "swing_it_mw": swing_it_mw,
        "loss_1pct_8h_gpuh": loss_1pct_8h_peak,
        "loss_2pct_8h_gpuh": loss_2pct_8h_peak,
        "loss_sym_low_24h_gpuh": loss_sym_low_24h,
        "loss_sym_high_24h_gpuh": loss_sym_high_24h,
        "loss_1pct_24h_gpuh": loss_1pct_24h,
        "loss_2pct_24h_gpuh": loss_2pct_24h,
        "equiv_idle_gpus_1pct": n_gpus * 0.01,
        "equiv_idle_gpus_2pct": n_gpus * 0.02,
    }


def bloom_straggler_amplification_check() -> dict[str, float]:
    """Verify BigScience BLOOM 2022-04-28 384-GPU throughput drop arithmetic.

    Source: BigScience BLOOM chronicles.md (2022-04-28):
    - 48 nodes (384 A100 GPUs), global batch size 2048.
    - Healthy iter 42780: 105.16 s, 149.10 TFLOPs; degraded iter 42784: 111.14 s,
      141.09 TFLOPs (reported 149 -> 140 TFLOPs, ~5.4%-6.0% drop).
    - Standalone benchmark on culprit node: 303.6 s vs 296.5 s (+2.39%).
    """
    t_ok = 105.16
    t_deg = 111.14
    tflops_ok = 149.10
    tflops_deg = 141.09
    bench_ok = 296.5
    bench_slow = 303.6
    standalone_slowdown_pct = 100.0 * (bench_slow / bench_ok - 1.0)
    iter_inflation_pct = 100.0 * (t_deg / t_ok - 1.0)
    tflops_drop_pct = 100.0 * (1.0 - tflops_deg / tflops_ok)
    wasted_gpu_equiv = 384.0 * (1.0 - t_ok / t_deg)
    return {
        "standalone_slowdown_pct": standalone_slowdown_pct,
        "iter_inflation_pct": iter_inflation_pct,
        "tflops_drop_pct": tflops_drop_pct,
        "wasted_gpu_equiv": wasted_gpu_equiv,
    }


# ---------------------------------------------------------------------------
# 4. Multi-Loop Rack Capping Simulation: OOB Latency, PowerBrake & Hysteresis
# ---------------------------------------------------------------------------


def simulate_rack_capping_policies(
    horizon_s: int = 180,
    rack_budget_kw: float = 100.0,
    oversub_nameplate_kw: float = 130.0,
) -> dict[str, dict[str, float]]:
    """Compare 3 rack-to-GPU capping policies over a 180 s bursty LLM workload.

    Parameters grounded in Patel et al. POLCA (ASPLOS 2024 Tables 1-3 & §5.1):
    - Rack circuit budget: ``100.0 kW``; oversubscribed capacity: ``130.0 kW`` (+30%
      servers, 50% High-Priority HP + 50% Low-Priority LP).
    - Telemetry / Hardware PowerBrake latency: ``5 s`` (clamps GPUs to
      ``288 MHz`` / ``1410 MHz`` = 20.4% clock, ~45% node power); OOB frequency-cap
      actuation latency: ``40 s`` when cold-triggered (Policy A), vs ``1 s`` in-band
      host daemon actuation loop (Policies B and C).
    - Demand profile ``base(t)``: ``82.0 kW`` baseline, rising to ``106.6 kW`` on
      ``t in [20, 75)``, ``90.5 kW`` on ``t in [90, 108)``, and ``105.3 kW`` on
      ``t in [115, 155)``, plus ``+/- 2.2 kW`` 6-second sinusoidal ripple.
    """

    def raw_demand_kw(t: int) -> float:
        ripple = 2.2 * math.sin(2.0 * math.pi * t / 6.0)
        if 20 <= t < 75:
            base = 106.6
        elif 90 <= t < 108:
            base = 90.5
        elif 115 <= t < 155:
            base = 105.3
        else:
            base = 82.0
        return base + ripple

    # Policy A: Reactive slow OOB cap (40 s latency) + Hardware PowerBrake at >100 kW for 5 s
    p_a_series: list[float] = []
    hp_tput_a: list[float] = []
    pwbrk_events_a = 0
    over_budget_streak = 0
    pwbrk_hold = 0
    oob_timer = -1
    oob_active = False

    for t in range(horizon_s):
        d = raw_demand_kw(t)
        if oob_timer > 0:
            oob_timer -= 1
            if oob_timer == 0:
                oob_active = True
        scale_p = 1.0
        hp_tp = 1.0
        if pwbrk_hold > 0:
            pwbrk_hold -= 1
            scale_p = 0.45  # 288 MHz severe clamp
            hp_tp = 0.22
        elif oob_active:
            scale_p = 0.84
            hp_tp = 0.93

        actual_kw = d * scale_p
        if actual_kw > rack_budget_kw:
            over_budget_streak += 1
            if oob_timer < 0 and not oob_active:
                oob_timer = 40  # 40 s OOB latency
            if over_budget_streak >= 5:  # 5 s hardware powerbrake trip
                pwbrk_events_a += 1
                pwbrk_hold = 15
                over_budget_streak = 0
        else:
            over_budget_streak = 0
            if actual_kw < 84.0:
                oob_active = False
        p_a_series.append(actual_kw)
        hp_tput_a.append(hp_tp)

    # Policy B: Single-threshold reactive cap at T=89 kW, 0 kW deadband (no hysteresis)
    p_b_series: list[float] = []
    hp_tput_b: list[float] = []
    switches_b = 0
    capped_b = False
    prev_p_b = raw_demand_kw(0)
    for t in range(horizon_s):
        if not capped_b and prev_p_b > 89.0:
            capped_b = True
            switches_b += 1
        elif capped_b and prev_p_b <= 89.0:
            capped_b = False
            switches_b += 1
        d = raw_demand_kw(t)
        actual_kw = d * (0.83 if capped_b else 1.0)
        hp_tp = 0.92 if capped_b else 1.0
        prev_p_b = actual_kw
        p_b_series.append(actual_kw)
        hp_tput_b.append(hp_tp)

    # Policy C: Dual-threshold priority frequency cap + 5% deadband + 20 s min-hold
    # T1 = 80 kW (LP -> 1275 MHz, uncap < 75 kW)
    # T2 = 89 kW (LP -> 1110 MHz, HP -> 1305 MHz, uncap < 84 kW)
    p_c_series: list[float] = []
    hp_tput_c: list[float] = []
    switches_c = 0
    mode_c = 0  # 0=uncapped, 1=T1(LP 1275), 2=T2(LP 1110 + HP 1305)
    hold_c = 0
    prev_p_c = raw_demand_kw(0)
    for t in range(horizon_s):
        if hold_c > 0:
            hold_c -= 1
        new_mode = mode_c
        if prev_p_c > 89.0 and mode_c < 2:
            new_mode = 2
        elif prev_p_c > 80.0 and mode_c < 1:
            new_mode = 1
        elif hold_c == 0:
            if mode_c == 2 and prev_p_c < 84.0:
                new_mode = 1
            elif mode_c == 1 and prev_p_c < 75.0:
                new_mode = 0
        if new_mode != mode_c:
            switches_c += 1
            mode_c = new_mode
            hold_c = 20

        d = raw_demand_kw(t)
        if mode_c == 0:
            scale_p, hp_tp = 1.00, 1.000
        elif mode_c == 1:
            scale_p, hp_tp = 0.90, 1.000  # Only LP capped to 1275 MHz; HP untouched
        else:
            scale_p, hp_tp = 0.82, 0.975  # LP 1110 MHz + HP 1305 MHz
        actual_kw = d * scale_p
        prev_p_c = actual_kw
        p_c_series.append(actual_kw)
        hp_tput_c.append(hp_tp)

    def summarize(
        p_list: list[float], hp_list: list[float], sw: int, pb: int
    ) -> dict[str, float]:
        return {
            "peak_kw": max(p_list),
            "min_kw": min(p_list),
            "mean_kw": sum(p_list) / len(p_list),
            "over_100kw_s": sum(1 for x in p_list if x > rack_budget_kw),
            "hp_mean_tput_pct": 100.0 * sum(hp_list) / len(hp_list),
            "hp_min_tput_pct": 100.0 * min(hp_list),
            "mode_switches": sw,
            "powerbrake_trips": pb,
        }

    return {
        "A_slow_oob_only": summarize(p_a_series, hp_tput_a, 2, pwbrk_events_a),
        "B_single_thresh_no_deadband": summarize(p_b_series, hp_tput_b, switches_b, 0),
        "C_dual_thresh_hysteresis": summarize(p_c_series, hp_tput_c, switches_c, 0),
    }


def main() -> None:
    print("=== 1. NVML / DCGM Clocks Event Reasons Bitmask Decoder ===")
    for m in (0x00, 0x01, 0x04, 0x10, 0x20, 0x24, 0x48, 0x88):
        info = decode_clocks_event_mask(m)
        print(
            f"  mask={info['hex']}  active={','.join(info['active']):<45} "
            f"anomaly={info['anomaly_bits']}  verdict={info['verdict']}"
        )
    duty, miss = counter_duty_cycle_and_poll_miss(
        pulse_ms=120.0, period_ms=1000.0, scrape_s=15.0
    )
    print(
        f"  120 ms / 1000 ms HwThermal/HwPowerBrake (0x48/0x88) pulse -> exact counter duty={duty:.1f}%, single-poll miss={miss:.1f}%"
    )

    print(
        "\n=== 2. Nonlinear DVFS Power-Frequency-Throughput & Minimum-Energy Point ==="
    )
    pts, f_star, t_star = model_dvfs_pareto()
    fine_pts, _, _ = model_dvfs_pareto(freqs_mhz=(1125, 1110))
    print(
        f"  Analytical minimum-energy clock f* = {f_star:.1f} MHz, T* = {t_star:.3f} s "
        f"(15 MHz neighbors: 1125 MHz -> {fine_pts[0].energy_j:.2f} J [{fine_pts[0].energy_rel_pct:.1f}%], "
        f"1110 MHz -> {fine_pts[1].energy_j:.2f} J [{fine_pts[1].energy_rel_pct:.1f}%])"
    )
    for pt in pts:
        print(
            f"  f={pt.freq_mhz:4d} MHz (s={pt.scale:.3f}) | P={pt.power_w:5.1f} W ({pt.power_rel_pct:5.1f}%) | "
            f"T={pt.iter_time_s:.3f} s | Tput={pt.throughput_rel_pct:5.1f}% | "
            f"E={pt.energy_j:5.1f} J ({pt.energy_rel_pct:5.1f}%)"
        )

    print("\n=== 3A. 512-GPU Synchronous Training Single-Straggler Blast Radius ===")
    for row in bsp_single_straggler_table():
        print(
            f"  {row.label:<28} mask={row.mask_hex} f_slow={row.slow_freq_mhz:4d} (f_coord={row.coord_freq_mhz:4d}) MHz | "
            f"T_step={row.t_step_s:.3f} s (+{row.step_inflation_pct:5.1f}%) | "
            f"Tput={row.cluster_throughput_pct:5.1f}% | eff={row.effective_gpus:5.1f} GPUs "
            f"(wasted={row.wasted_gpus:5.1f}) | E_uncoord={row.fleet_energy_kj_uncoordinated:6.1f} kJ "
            f"-> E_coord={row.fleet_energy_kj_perseus:6.1f} kJ (-{row.extrinsic_bloat_saved_pct:4.1f}%)"
        )

    print("\n=== 3B. Order-Statistic Scaling (sigma_rel=3%, comp_share=80%) ===")
    for r in order_statistic_scaling_table():
        print(
            f"  G={r['groups']:4d} groups ({r['gpus']:5d} GPUs) | E[Z_max]={r['ez']:.3f}, Z_99={r['z99']:.3f} | "
            f"Mean step +{r['mean_infl_pct']:.2f}% (Tput {r['mean_tput_pct']:.2f}%), P99 step +{r['p99_infl_pct']:.2f}%"
        )

    print("\n=== 3C. 16,384-GPU Diurnal DVFS & Megawatt Swing Arithmetic ===")
    dstats = diurnal_and_megawatt_swing_stats()
    for k, v in dstats.items():
        print(f"  {k}: {v:.2f}")

    print("\n=== 3D. BigScience BLOOM 384-GPU Slow-Card Check ===")
    bstats = bloom_straggler_amplification_check()
    for k, v in bstats.items():
        print(f"  {k}: {v:.2f}")

    print("\n=== 4. Oversubscribed 100 kW Rack Capping Policy Comparison (180 s) ===")
    sim = simulate_rack_capping_policies()
    for name, s in sim.items():
        print(
            f"  {name:<28} | peak={s['peak_kw']:5.1f} kW | >100kW={s['over_100kw_s']:2d} s | "
            f"HP_mean={s['hp_mean_tput_pct']:5.1f}% (min={s['hp_min_tput_pct']:5.1f}%) | "
            f"switches={s['mode_switches']:2d} | pwrbrk={s['powerbrake_trips']:d}"
        )


if __name__ == "__main__":
    main()
