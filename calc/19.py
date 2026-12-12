#!/usr/bin/env python3
"""CTL-19 训练作业控制：全篇算例与配图数据复算脚本（纯 Python 标准库）。

涵盖五个可复算模块：
1. 串联规模下作业级 MTBF 坍缩、24 小时无中断存活率与慢节点/柠檬节点抽中概率
2. Young (1974) 一阶近似 vs Daly (2006) Lambert W_0 精确解与三项摄动解对比
3. 有效训练时间占比（ETTR / Goodput）四项损耗全拆解与同步/异步两阶段快照对比
4. 慢节点（Straggler）在线检测控制环：高斯极值噪声底、滑窗迟滞误摘除率与摘除盈亏平衡
5. 自动重启预算与坏节点隔离联动：原地盲目重启乘法放大、小备机池重抽坏机概率与分层预算护栏
"""

from __future__ import annotations

import math


def lambert_w0(x: float, tol: float = 1e-15, max_iter: int = 100) -> float:
    """用 Halley 迭代求解主支 Lambert W_0(x)，定义域 x >= -1/e。

    满足 w * exp(w) = x，且 w >= -1。用于求解 Daly (2006) 精确闭式最优间隔 Eq. (25)。
    """
    min_x = -1.0 / math.e
    if x < min_x - 1e-15:
        raise ValueError(f"x={x} out of domain [-1/e, +inf)")
    if abs(x - min_x) <= 1e-15:
        return -1.0
    if x == 0.0:
        return 0.0
    if x < -0.3:
        p = math.sqrt(max(0.0, 2.0 * (math.e * x + 1.0)))
        w = -1.0 + p - (p * p) / 3.0 + (11.0 / 72.0) * (p**3)
    elif x < 1.0:
        w = x * (1.0 - x + 1.5 * x * x)
    else:
        l1 = math.log(x)
        l2 = math.log(l1)
        w = l1 - l2 + l2 / l1

    for _ in range(max_iter):
        ew = math.exp(w)
        wew = w * ew
        f = wew - x
        if abs(f) <= tol * (1.0 + abs(x)):
            break
        denom = ew * (w + 1.0) - ((w + 2.0) * f) / (2.0 * w + 2.0)
        dw = f / denom
        w -= dw
        if abs(dw) <= tol * (1.0 + abs(w)):
            break
    return w


def daly_exact_tau(delta: float, m: float) -> float:
    """Daly (2006) Eq. (25) 精确最优计算间隔（同单位）。

    tau_opt = M * [1 + W_0(-exp(-delta / M - 1))]
    """
    arg = -math.exp(-delta / m - 1.0)
    return m * (1.0 + lambert_w0(arg))


def daly_perturbation_tau(delta: float, m: float) -> float:
    """Daly (2006) Eq. (37) 三项摄动近似（总墙钟时间误差 < 0.2%）。"""
    if delta >= 2.0 * m:
        return m
    xi = math.sqrt(delta / (2.0 * m))
    return math.sqrt(2.0 * delta * m) * (1.0 + xi / 3.0 + (xi * xi) / 9.0) - delta


def daly_shifted_tau(delta: float, m: float) -> float:
    """Daly (2006) Eq. (38) 一阶移位修正（delta < M/2 时误差 < 5%）。"""
    if delta >= 0.5 * m:
        return m
    return math.sqrt(2.0 * delta * m) - delta


def young_tau(delta: float, m: float) -> float:
    """Young (1974) 一阶近似最优计算间隔 sqrt(2 * delta * M)。"""
    return math.sqrt(2.0 * delta * m)


def daly_wallclock_multiplier(tau: float, delta: float, r: float, m: float) -> float:
    """Daly (2006) Eq. (20) 期望墙钟膨胀倍数 E[T_w] / T_s。

    允许泊松故障发生在计算段 tau、保存段 delta 与重启恢复段 R 之内，且同一段可多次重启：
    T_w / T_s = (M / tau) * exp(R / M) * (exp((tau + delta) / M) - 1)
    有效训练时间占比 ETTR = T_s / T_w = 1 / multiplier。
    """
    return (m / tau) * math.exp(r / m) * (math.exp((tau + delta) / m) - 1.0)


def calc_1_series_mtbf_collapse() -> None:
    """算例 1：串联规模下作业级 MTBF 坍缩、24 小时无中断概率与慢节点命中率。

    出处：
    - Kokolis et al. (HPCA 2025, arXiv:2410.21680) §II-C: MTTF = (N_nodes * r_f)^(-1)，
      RSC-1 r_f = 6.50 / 千节点天，RSC-2 r_f = 2.34 / 千节点天，RSC-1 柠檬节点占比 24/2000 = 1.2%。
    - Llama 3 405B (arXiv:2407.21783) §3.3.4: 16,384 H100 (2,048 节点) 54 天共 466 次中断，
      其中 419 次意外中断（MTBF = 1296 / 419 = 3.093 h，折合 r_f = 3.784 / 千节点天）。
    - MegaScale (NSDI 2024) §5.1: 生产集群约 0.5% 机器表现出明显计算偏慢。
    """
    print("=== 1. 串联规模下作业级 MTBF 坍缩与慢节点命中率 ===")
    llama_hours = 54.0 * 24.0
    llama_unexp_mtbf = llama_hours / 419.0
    llama_all_mtbf = llama_hours / 466.0
    rf_llama_unexp = 419.0 / (2048.0 * 54.0) * 1000.0  # per 1000 node-days
    rf_rsc1 = 6.50
    rf_rsc2 = 2.34

    print(
        f"Llama 3 405B (2,048 节点, 54 d = {llama_hours:.0f} h): "
        f"意外中断 419 次 -> MTBF = {llama_unexp_mtbf:.2f} h (r_f = {rf_llama_unexp:.2f}/千节点天); "
        f"全中断 466 次 -> MTBF = {llama_all_mtbf:.2f} h"
    )
    print(
        "规模 (GPUs / 8卡节点) | RSC-1 MTBF(h) | Llama3口径 MTBF(h) | RSC-2 MTBF(h) | Llama3口径24h无中断率 | 混入>=1慢节点(p=0.5%) | 混入>=1柠檬节点(p=1.2%)"
    )
    for nodes in [8, 64, 128, 256, 512, 1024, 2048, 4096, 16384]:
        gpus = nodes * 8
        m_rsc1 = 24000.0 / (nodes * rf_rsc1)
        m_llama = 24000.0 / (nodes * rf_llama_unexp)
        m_rsc2 = 24000.0 / (nodes * rf_rsc2)
        surv_24h = math.exp(-24.0 / m_llama) * 100.0
        p_strag = (1.0 - (1.0 - 0.005) ** nodes) * 100.0
        p_lemon = (1.0 - (1.0 - 0.012) ** nodes) * 100.0
        print(
            f"{gpus:6d} 卡 ({nodes:5d} 节点) | {m_rsc1:13.2f} | {m_llama:18.2f} | "
            f"{m_rsc2:13.2f} | {surv_24h:20.2f}% | {p_strag:20.1f}% | {p_lemon:22.1f}%"
        )
    print()


def calc_2_young_vs_daly() -> None:
    """算例 2：Young (1974) 一阶公式 vs Daly (2006) 高阶精确解与摄动解。

    出处：
    - Young (CACM 1974): tau = sqrt(2 * delta * M)
    - Daly (FGCS 2006) Eq. (20), (25), (37), (38) 及论文 Fig. 3-5 基准点 (delta=5 min, R=10 min)
    - BigScience BLOOM-176B (chronicles.md): delta=40 s, 单步 105 s, 250 步 vs 100 步保存间隔
    """
    print("=== 2A. 复核 Daly (2006) 论文基准点 (delta = 5.0 min, R = 10.0 min) ===")
    for m_min in [1440.0, 360.0, 120.0, 60.0, 30.0, 15.0]:
        t_y = young_tau(5.0, m_min)
        t_s1 = daly_shifted_tau(5.0, m_min)
        t_p3 = daly_perturbation_tau(5.0, m_min)
        t_ex = daly_exact_tau(5.0, m_min)
        err_y_pct = (t_y - t_ex) / t_ex * 100.0
        ettr_y = 100.0 / daly_wallclock_multiplier(t_y, 5.0, 10.0, m_min)
        ettr_ex = 100.0 / daly_wallclock_multiplier(t_ex, 5.0, 10.0, m_min)
        print(
            f"M = {m_min:6.1f} min ({m_min / 60:5.2f} h) | Young={t_y:6.2f}m | "
            f"Shifted={t_s1:6.2f}m | Daly3={t_p3:6.2f}m | Exact={t_ex:6.2f}m | "
            f"Young偏高=+{err_y_pct:5.1f}% | ETTR(Young)={ettr_y:5.2f}% vs ETTR(Exact)={ettr_ex:5.2f}%"
        )

    print(
        "\n=== 2B. 同步落盘 delta = 3.0 min, 恢复开销 R = 6.0 min 在不同 MTBF 下的最优间隔 ==="
    )
    for m_min in [1440.0, 480.0, 180.0, 60.0, 30.0, 15.0, 10.0]:
        t_y = young_tau(3.0, m_min)
        t_s1 = daly_shifted_tau(3.0, m_min)
        t_p3 = daly_perturbation_tau(3.0, m_min)
        t_ex = daly_exact_tau(3.0, m_min)
        over_pct = (t_y - t_ex) / t_ex * 100.0
        ettr_ex = 100.0 / daly_wallclock_multiplier(t_ex, 3.0, 6.0, m_min)
        print(
            f"M = {m_min:6.1f} min | delta/M = {3.0 / m_min:5.3f} | "
            f"Young={t_y:6.2f}m | Shifted={t_s1:6.2f}m | Daly3={t_p3:6.2f}m | "
            f"Exact={t_ex:6.2f}m | Young高估=+{over_pct:5.1f}% | ETTR*={ettr_ex:5.1f}%"
        )

    print(
        "\n=== 2C. M = 180 min (3.0 h), delta = 3.0 min, R = 6.0 min 扫描保存间隔 tau 的 ETTR 曲线 ==="
    )
    for tau_min in [5, 10, 15, 20, 30.9, 45, 60, 90, 120, 180]:
        mult = daly_wallclock_multiplier(tau_min, 3.0, 6.0, 180.0)
        ettr = 100.0 / mult
        save_share = (tau_min > 0) and (3.0 / (tau_min + 3.0) * 100.0) or 0.0
        print(
            f"tau = {tau_min:5.1f} min | ETTR = {ettr:5.2f}% | "
            f"无故障写盘占比 delta/(tau+delta) = {save_share:5.2f}%"
        )

    print("\n=== 2D. BLOOM-176B 参数复核 (delta = 40 s, 单步 105 s) ===")
    for m_h in [12.0, 24.0, 48.0]:
        t_ex_s = daly_exact_tau(40.0, m_h * 3600.0)
        steps = t_ex_s / 105.0
        print(
            f"假设作业 MTBF = {m_h:4.0f} h -> Daly 最优间隔 = {t_ex_s / 60.0:5.1f} min "
            f"(约 {steps:4.1f} 步); 对比早期 250 步 = {250 * 105 / 3600:.2f} h、调整后 100 步 = {100 * 105 / 3600:.2f} h"
        )
    print()


def ettr_four_way_decomposition(
    tau_s: float,
    delta_stage_s: float,
    d_detect_s: float,
    r_init_s: float,
    m_s: float,
    delta_persist_s: float = 0.0,
) -> dict[str, float]:
    """拆解每单位有效计算时间的四项墙钟开销并求精确 ETTR。

    基于 Daly (2006) Eq. (20) 的精确周期结构：
    - 无故障完整推进 tau_s 所需周期 T_seg = tau_s + delta_stage_s
    - 算入故障检测 D 与重启初始化 R_0 后，总恢复停顿 R_total = d_detect_s + r_init_s
    - 若采用异步单副本后台落盘（delta_persist_s > 0），当故障落在最近一次快照尚未完成远端持久化
      的窗口 min(tau_s, delta_persist_s) 内时，恢复点额外回退一个周期 tau_s，等效增加回退期望
      E[extra_rework] = p_vuln * tau_s，其中 p_vuln = (1 - exp(-w_vuln / M)) / (1 - exp(-T_seg / M))
      近似为 min(1.0, delta_persist_s / T_seg)（按指数到达精确积分）。

    将总墙钟倍数拆分为：
    1. 有效训练推进：1.0
    2. 正常检查点停顿损耗：delta_stage_s / tau_s
    3. 故障重算与废存盘损耗：exp(0)*( (M/tau_s)*(exp(T_seg/M) - 1) - 1 - delta_stage_s/tau_s ) + 异步未落盘附加回退
    4. 故障检测超时损耗：(R_total > 0 时按 d_detect_s / R_total 分摊外层指数停机因子)
    5. 重启编排与加载损耗：(按 r_init_s / R_total 分摊外层指数停机因子)
    """
    t_seg = tau_s + delta_stage_s
    r_tot = d_detect_s + r_init_s
    base_mult = (m_s / tau_s) * (math.exp(t_seg / m_s) - 1.0)

    # 异步后台刷盘脆弱窗附加回退（若节点故障毁掉本地未上传完的 staged 快照，需多回退一轮 tau_s）
    extra_rework_mult = 0.0
    if delta_persist_s > 0.0:
        w_vuln = min(t_seg, delta_persist_s)
        # 每个有效进展段之前发生故障的期望次数为 exp(t_seg/M) - 1；
        # 单次段内故障落在前 w_vuln 秒的条件概率为 (1 - exp(-w_vuln/M)) / (1 - exp(-t_seg/M))
        n_fail_per_seg = math.exp(t_seg / m_s) - 1.0
        p_cond = (1.0 - math.exp(-w_vuln / m_s)) / (1.0 - math.exp(-t_seg / m_s))
        # 多回退一轮意味着额外重跑一个完整进展段（期望墙钟代价 base_mult * tau_s）
        extra_rework_mult = n_fail_per_seg * p_cond * base_mult

    inner_mult = base_mult + extra_rework_mult
    total_mult = inner_mult * math.exp(r_tot / m_s)

    save_overhead = delta_stage_s / tau_s
    rework_overhead = inner_mult - 1.0 - save_overhead
    downtime_overhead = total_mult - inner_mult
    if r_tot > 0:
        detect_overhead = downtime_overhead * (d_detect_s / r_tot)
        init_overhead = downtime_overhead * (r_init_s / r_tot)
    else:
        detect_overhead = 0.0
        init_overhead = 0.0

    # 换算为占总墙钟时间 T_w 的百分比（之和严格等于 100%）
    ettr_pct = 100.0 / total_mult
    save_pct = save_overhead / total_mult * 100.0
    rework_pct = rework_overhead / total_mult * 100.0
    detect_pct = detect_overhead / total_mult * 100.0
    init_pct = init_overhead / total_mult * 100.0
    return {
        "ettr": ettr_pct,
        "save": save_pct,
        "rework": rework_pct,
        "detect": detect_pct,
        "init": init_pct,
        "badput": 100.0 - ettr_pct,
    }


def calc_3_ettr_stages() -> None:
    """算例 3：万卡作业 (M = 3.0 h = 10,800 s) 五种控制配置的 ETTR 四项损耗拆解。

    参数锚点：
    - M = 3.0 h (10,800 s)，对齐 Llama 3 405B 16K H100 实测意外中断间隔 3.09 h。
    - 默认 NCCL 超时 D = 600 s (PyTorch init_process_group NCCL 默认 10 min)。
    - 未优化大集群初始化+加载 R_0 = 1,200 s (参考 MegaScale TCPStore 2048 卡 1,047 s + 读盘)。
    - 异步两阶段快照 (CheckFreq / PyTorch DCP.async_save): GPU->Pinned RAM 暂存阻塞 4 s，后台远端落盘 90 s。
    - 内存远端冗余快照 (Gemini SOSP 2023): 跨机 CPU 内存冗余拷贝，阻塞 1.5 s，无远端盘脆弱窗。
    """
    print("=== 3. 万卡作业 (MTBF M = 3.0 h = 10,800 s) ETTR / Badput 四项损耗拆解 ===")
    m_s = 10800.0
    t_daly_sync = daly_exact_tau(180.0, m_s)
    t_daly_async = daly_exact_tau(4.0, m_s)
    print(
        f"M = 10,800 s 下：同步写盘(180s) Daly 最优间隔 = {t_daly_sync:.1f} s ({t_daly_sync / 60:.2f} min); "
        f"纯暂存(4s) Daly 理论间隔 = {t_daly_async:.1f} s ({t_daly_async / 60:.2f} min, 受后台刷盘 90s 背压约束)"
    )

    configs = [
        ("A. 同步落盘+默认超时(tau=60m)", 3600.0, 180.0, 600.0, 1200.0, 0.0),
        ("B. 同步落盘+Daly最优(tau=30.9m)", t_daly_sync, 180.0, 600.0, 1200.0, 0.0),
        ("C. 异步两阶段+默认超时(tau=5m)", 300.0, 4.0, 600.0, 1200.0, 90.0),
        ("D. 异步两阶段+快检快启(tau=5m)", 300.0, 4.0, 45.0, 135.0, 90.0),
        ("E. 跨机内存快照+快检快启(tau=1m)", 60.0, 1.5, 30.0, 60.0, 0.0),
    ]
    print(
        "方案 | ETTR(%) | 写盘停顿(%) | 故障重算(%) | 故障检测(%) | 重启加载(%) | 总损耗Badput(%)"
    )
    for name, tau, ds, dd, ri, dp in configs:
        res = ettr_four_way_decomposition(tau, ds, dd, ri, m_s, dp)
        print(
            f"{name:32s} | {res['ettr']:7.2f} | {res['save']:11.2f} | "
            f"{res['rework']:11.2f} | {res['detect']:11.2f} | {res['init']:11.2f} | {res['badput']:15.2f}"
        )
    print()


def normal_cdf(z: float) -> float:
    """标准正态分布累积分布函数 Phi(z)。"""
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


def expected_max_standard_normal(n: int, steps: int = 4000) -> float:
    """数值积分精确计算 N 个独立标准正态随机变量最大值的数学期望 E[max_{1..N} Z_i]。

    利用恒等式：E[M_n] = integral_0^inf (1 - Phi(z)^n) dz - integral_{-inf}^0 Phi(z)^n dz
    在 z=0 处将区间拆分为 [-10, 0] 与 [0, 10] 分别做复合 Simpson 积分（避免跨间断点），
    纯标准库确定性精确到小数点后 6 位。
    """
    if n == 1:
        return 0.0
    half_steps = steps // 2
    if half_steps % 2 == 1:
        half_steps += 1
    h = 10.0 / half_steps
    neg_total = 0.0
    pos_total = 0.0
    for i in range(half_steps + 1):
        w = 1.0 if (i == 0 or i == half_steps) else (4.0 if i % 2 == 1 else 2.0)
        z_neg = -10.0 + i * h
        z_pos = i * h
        neg_total += w * (-(normal_cdf(z_neg) ** n))
        pos_total += w * (1.0 - (normal_cdf(z_pos) ** n))
    return (neg_total + pos_total) * h / 3.0


def calc_4_straggler_control_loop() -> None:
    """算例 4：慢节点（Straggler）在线检测控制环：极值噪声底、迟滞窗口与摘除盈亏线。

    出处：
    - MegaScale (NSDI 2024) §5.1 & §6.3: CUDA Event 耗时监测发现约 0.5% 慢机，某机前向慢 10%，摘除后 MFU +0.7%。
    - NVIDIA Resiliency Extension (NVRx): Relative = min_median / rank_median，Individual = best_median / curr_median，默认阈值 0.75（对应耗时偏慢 1/0.75 - 1 = 33.3%）。
    - BigScience BLOOM-176B (chronicles.md): 单张慢卡单机仅慢 2.5%，导致 384 卡流水线吞吐从 149.1 降至 141.1 TFLOPs (-5.4%)。
    """
    print(
        "=== 4A. 同步屏障下健康节点常态抖动的极值放大 (单步均值 mu=2.000 s, 标准差 sigma=0.040 s, CV=2.0%) ==="
    )
    mu = 2.000
    sigma = 0.040
    for n in [1, 8, 64, 512, 2048, 16384]:
        ez = expected_max_standard_normal(n)
        t_max = mu + sigma * ez
        inflation_pct = (t_max - mu) / mu * 100.0
        print(
            f"Rank 数 N = {n:5d} | E[max Z] = {ez:5.3f} sigma | "
            f"单步期望最慢健康 Rank = {t_max:.3f} s (+{inflation_pct:4.2f}%)"
        )

    print(
        "\n=== 4B. 滑窗迟滞（连续 W 个 2 min 窗口越界才判定慢节点）对 2,048 节点 24h 误摘除率的抑制 ==="
    )
    # 设单节点在单个 2 min 聚合窗口因 GC/存储瞬态毛刺偶发越界的概率 alpha_1 = 0.001 (0.1%)
    # 24 小时共 720 个 2 min 窗口；以互不重叠的 W 窗口块保守计算或按状态转移精确计算 24h 内出现连续 W 次越界的概率
    n_nodes = 2048
    t_win_min = 2.0
    total_windows = int(24 * 60 / t_win_min)  # 720 windows in 24h
    alpha_1 = 0.001

    for w in [1, 2, 3, 4, 5]:
        # 马尔可夫链精确计算单节点在 720 个窗口内从未出现连续 w 次越界的概率
        # 状态 s in {0, 1, ..., w-1} 表示当前末尾连续越界次数；状态 w 为吸收态（触发摘除）
        dp = [0.0] * w
        dp[0] = 1.0
        for _ in range(total_windows):
            nxt = [0.0] * w
            for s in range(w):
                # 本窗口正常 (1 - alpha_1) -> 回到状态 0
                nxt[0] += dp[s] * (1.0 - alpha_1)
                # 本窗口越界 (alpha_1) -> 进入 s+1（若 s+1 == w 则被吸收，不计入存活）
                if s + 1 < w:
                    nxt[s + 1] += dp[s] * alpha_1
            dp = nxt
        p_node_survive_24h = sum(dp)
        p_node_false_24h = 1.0 - p_node_survive_24h
        p_job_false_one_check = (1.0 - (1.0 - alpha_1**w) ** n_nodes) * 100.0
        p_job_false_24h = (1.0 - (p_node_survive_24h**n_nodes)) * 100.0
        detect_delay_min = w * t_win_min
        print(
            f"连续窗口 W = {w} (检出时延 {detect_delay_min:4.1f} min) | "
            f"单轮并发误报率 = {p_job_false_one_check:8.4f}% | "
            f"单节点24h误判 = {p_node_false_24h * 100:9.6f}% | "
            f"2,048节点24h至少1次误摘除 = {p_job_false_24h:8.4f}%"
        )

    print("\n=== 4C. 慢节点摘除替换的盈亏平衡阈值 s_min = C_swap / E[T_rem] ===")
    # 若慢节点把作业吞吐拉低比例 s，在剩余无中断期望运行窗口 T_rem 内损失 s * T_rem；
    # 执行一次主动保存+隔离换机+重建通信组耗时 C_swap，仅当 s > C_swap / T_rem 时净收益为正。
    t_rem_s = 10800.0  # M = 3.0 h = 10,800 s
    for label, c_swap_s in [
        ("热备池弹性快换 (C_swap = 180 s = 3 min)", 180.0),
        ("常规换机重初始化 (C_swap = 540 s = 9 min)", 540.0),
        ("冷排队重调度加载 (C_swap = 1,800 s = 30 min)", 1800.0),
    ]:
        s_min_pct = c_swap_s / t_rem_s * 100.0
        # 对应 NVRx Relative 分数阈值 = 1 - s_min
        rel_score = 1.0 - c_swap_s / t_rem_s
        # 若真实慢节点拉低吞吐 5.0% (如 BLOOM 149->141 TFLOPs)，单轮 3h 净赚/净亏分钟数
        net_gain_5pct_min = (0.05 * t_rem_s - c_swap_s) / 60.0
        net_gain_10pct_min = (0.10 * t_rem_s - c_swap_s) / 60.0
        print(
            f"{label} -> 盈亏平衡降速阈值 s_min = {s_min_pct:5.2f}% (Relative <= {rel_score:.3f}) | "
            f"对 5% 慢卡净收益 = {net_gain_5pct_min:+6.1f} min | 对 10% 慢卡净收益 = {net_gain_10pct_min:+6.1f} min"
        )
    print()


def calc_5_restart_budget_and_quarantine() -> None:
    """算例 5：自动重启预算乘法放大、不隔离重抽坏机概率与分层护栏止损。

    出处：
    - PyTorch torchrun CLI (--max-restarts 默认 0，容错示例常设 3) + init_process_group NCCL 默认 10 min 超时
    - Kubernetes Indexed Job backoffLimitPerIndex=6，指数退避 10s, 20s, 40s, 80s, 160s, 320s (封顶 10 min)
    - OPT-175B (992 GPUs = 124 台 8 卡节点，12 月初仅 4 台缓冲机，坏机未隔离反复重分回同一机器)
    - Kokolis et al. (HPCA 2025): 1,024 卡作业连续重排 35 次触发 548 次抢占
    """
    print(
        "=== 5A. 双层重启叠加（K8s Indexed Job backoffLimitPerIndex=6 × torchrun --max-restarts=3）遭遇单节点持久卡死的算力空转 ==="
    )
    gpus = 1024
    nccl_timeout_min = 10.0
    init_load_min = 2.0
    attempt_min = nccl_timeout_min + init_load_min  # 12 min per worker-group attempt
    torchrun_attempts = 1 + 3  # 4 attempts per Pod
    pod_generations = 1 + 6  # 7 Pod creations (initial + backoffLimitPerIndex=6)
    k8s_backoff_s = sum(
        min(600, 10 * (2**i)) for i in range(6)
    )  # 10+20+40+80+160+320 = 630 s = 10.5 min
    total_attempts = torchrun_attempts * pod_generations  # 28 attempts
    total_wall_min = total_attempts * attempt_min + k8s_backoff_s / 60.0
    wasted_gpu_h = (total_wall_min / 60.0) * gpus

    # 对比分层护栏：快检 D=1.0 min + 快启 2.0 min = 3.0 min/次；原地瞬态重试最多 1 次（共 2 次 = 6.0 min），
    # 先 Cordon 坏节点再换热备重建 1 次即可恢复；即便遇到全局确定性 Bug/存储故障，滑窗预算最多允许 3 次无进展尝试
    # (共 3 * 3.0 = 9.0 min) 即触发 Fail-Static 停机告警。
    guarded_bug_wall_min = 3 * 3.0
    guarded_bug_gpu_h = (guarded_bug_wall_min / 60.0) * gpus
    saved_pct = (1.0 - guarded_bug_gpu_h / wasted_gpu_h) * 100.0
    print(
        f"无隔离双层盲目重启：{torchrun_attempts} × {pod_generations} = {total_attempts} 次超时尝试 + "
        f"K8s 退避 {k8s_backoff_s / 60.0:.1f} min = {total_wall_min:.1f} min ({total_wall_min / 60.0:.2f} h)，"
        f"在 {gpus} 卡上空烧 {wasted_gpu_h:.1f} GPU·h 且推进 0 步"
    )
    print(
        f"分层护栏（确定性退出码立即 FailJob / 无进展滑窗上限 3 次 × 3.0 min）："
        f"最坏耗时 {guarded_bug_wall_min:.1f} min，消耗 {guarded_bug_gpu_h:.1f} GPU·h，止损削减 {saved_pct:.1f}%"
    )

    print(
        "\n=== 5B. 不隔离坏节点直接放回资源池重抽的命中概率（对照 OPT-175B N=124 节点 + S 台备机） ==="
    )
    n_need = 124
    for s_spare in [4, 12, 18, 32]:
        pool = n_need + s_spare
        # 池中有 k=1 台未隔离坏机时，随机抽取 n_need 台再次抽中坏机的概率 = n_need / pool
        p_hit_1 = n_need / pool
        expected_retries_1 = p_hit_1 / (1.0 - p_hit_1)  # = n_need / s_spare
        # 池中有 k=2 台未隔离坏机时，完全避开两台坏机的概率 = C(s_spare, 2) / C(pool, 2)
        p_dodge_2 = (
            (s_spare * (s_spare - 1)) / (pool * (pool - 1)) if s_spare >= 2 else 0.0
        )
        p_hit_2 = 1.0 - p_dodge_2
        expected_retries_2 = (p_hit_2 / p_dodge_2) if p_dodge_2 > 0 else float("inf")
        print(
            f"备机 S = {s_spare:2d} (总池 {pool:3d} 台) | "
            f"1台未隔离坏机重抽命中率 = {p_hit_1 * 100:5.2f}% (期望白重排 {expected_retries_1:5.1f} 次) | "
            f"2台未隔离坏机命中率 = {p_hit_2 * 100:6.2f}% (期望白重排 {expected_retries_2:7.1f} 次)"
        )
    print()


if __name__ == "__main__":
    calc_1_series_mtbf_collapse()
    calc_2_young_vs_daly()
    calc_3_ettr_stages()
    calc_4_straggler_control_loop()
    calc_5_restart_budget_and_quarantine()
