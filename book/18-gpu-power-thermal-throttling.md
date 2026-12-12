# CTL-18｜算力与流量护栏｜GPU 功耗墙与热降频：功率上限、时钟调节与同步训练中的慢节点放大

> **一句话**：单张 GPU 内部同时跑着毫秒级功率封顶与微秒级热/过流硬件保护两条闭环，落在无状态单机上只是局部吞吐微降，落在块同步并行（BSP）训练屏障上则会按最慢卡次序统计量放大成全集群空转；管好 GPU 功率与温度，核心是分清常态封顶与异常保护位图、守住最低能耗频率下界，并让机柜配电外环与作业内环在时间尺度与优先级上解耦。
>
> 🎯 **这篇文档解决什么问题**：线上有四个反直觉现象。第一，满载训练集群几乎每张卡的 `CLOCKS_EVENT_REASONS` 位图都非零（`0x04 SwPowerCap`），直接按“位图大于零”告警会被正常满载淹没，而单机温度与软件请求上限 `power.limit` 全正常时，平台边角异常激活 `HW Power Brake`（`0x88`，经升级 BIOS/CPLD/iDRAC 消除）却能把整机算力砍半以上。第二，主动下调功率上限或锁频在右端甜点区能以 `6.5%` 至 `11.8%` 的速度代价换取 `15.0%` 至 `23.9%` 的节电，但一旦压过最低能耗频率 $`f^*`$（如 Perlmutter A100 从 `200 W` 再压到 `150 W`），运行时间膨胀从 `7%` 跳到 `41%`，单步总焦耳数反而回升。第三，BigScience BLOOM 384 卡训练中单节点独立基准仅慢 `2.39%`，放到 3D 并行同步屏障里却把全集群吞吐拉低 `5.37%`；即便全无故障卡，`3%` 的组间耗时抖动在 `2048` 个同步组（`16,384` 卡）下也会常态吃掉 `8.26%` 算力。第四，温和的带外锁频生效要 `40 s`，而硬件电源刹车 `5 s` 就会把 A100 砸到 `288 MHz`，若机柜用无死区单阈值在 `89 kW` 切入切出，`180 s` 内会打出 `90` 次乒乓振荡。
>
> 使用方式：第 1 章拆解板级功率仲裁、温度裕度 `T.Limit` 与位图/计数器判读；第 2 章推导功耗—频率—吞吐凸曲线并核验公开超算实测；第 3 章计算同步训练慢卡爆炸半径、次序统计量税与外生能量膨胀；第 4 章给出机柜与板级多环协同的双阈值迟滞设计；第 5 章复盘三起公开案例与一则合成推演。值班排障可直接翻到第 6 章。文中公开资料核对于 2026 年 12 月。

## 导读 · 先给结论

- **位图判读先剥离 `0x04`，只对 `0xE8` 异常位与生效上限差值告警**：满载触顶功率墙触发 `0x04 SwPowerCap` 属于受控稳态 [[2]](https://docs.nvidia.com/deploy/archive/R550/nvml-api/group__nvmlClocksEventReasons.html)；真正代表散热退化或外部供电故障的是由 NVML 软硬件保护位组合的掩码 `0xE8`（`0x08 | 0x20 | 0x40 | 0x80`）[[2]](https://docs.nvidia.com/deploy/archive/R550/nvml-api/group__nvmlClocksEventReasons.html)（NVIDIA `gpu_sensor_throttle` 规范对其中的三项硬件保护位 `0x08`/`0x40`/`0x80` 置 `CRITICAL` [[6]](https://docs.nvidia.com/health-validation/reference/checks/gpu)），且需同时比对 `enforced.power.limit == power.limit` 以防带外残留限幅暗降算力 [[1]](https://docs.nvidia.com/deploy/nvidia-smi/index.html)。
- **能耗曲线严格呈凸形，适度封顶省电，越过最低能耗点 $`f^*`$ 反噬**：在 `700 W`（`220 W` 底噪 + `480 W` 三次方动态功耗）模型下，SM 频率从 `1980 MHz` 降至 `1680 MHz` 可降功耗 `26.7%`、省能 `16.9%` 而吞吐仅损 `11.8%`；但越过 $`f^* = 1115.5\text{ MHz}`$（步时 $`T^* = 1.581\text{ s}`$）继续压至 `300 MHz`，单步能耗反升至基线的 `164.7%` [[9]](https://arxiv.org/abs/2312.06902)。
- **同步屏障把单点降频改写为全局空转，协同降频可消除外生能量膨胀**：512 卡 H100 同步训练中，仅 1 张卡因软件热降频跌至 `1320 MHz`，集群步时即拉长 `40.0%`（等效浪费 `146.3` 张卡）；在慢卡恢复前将其余 511 张健康卡同步锁频至 `1320 MHz`，步时不变却能省下 `26.9%` 单步电能 [[9]](https://arxiv.org/abs/2312.06902)。
- **自然温差与昼夜波动在大规模集群中是一笔巨额算力税**：即便无硬件故障，`3%` 的组间耗时标准差在 `16,384` 卡下会产生 `8.26%` 均值与 `10.61%` `P99` 步时膨胀；Meta Llama 3 405B 风冷 `700 W` H100 万卡集群因正午高温触发 DVFS 产生 `1%` 至 `2%` 昼夜吞吐波动 [[13]](https://arxiv.org/abs/2407.21783)；按 `16,384` 卡正午 `8` 小时高温窗口折算，单日折损 `1,310.72` 至 `2,621.44` 个 GPU 小时（若按全天对称正弦均值 `0.5%`–`1%` 折算则为 `1,966.08` 至 `3,932.16` 卡时）。
- **外环配电超配靠前置双阈值、主动锁频与 `5%` 死区跑赢 `5 s` 硬刹车**：针对 `40 s` 慢速带外链路与 `10 s` UPS 过载红线，在 `80%` 与 `89%` 设双阈值优先锁频低优负载并配 `5%` 解封死区，可在 `0` 次触发 `288 MHz` 电源刹车的前提下多部署 `30%` 推理服务器 [[10]](https://arxiv.org/abs/2308.12908)。

按全书控制论四维框架定位本篇：信号与时延维度处理微秒级硬保护、`1 s` 平均功耗窗口、`2 s` PDU 遥测与 `40 s` 带外命令之间的采样混叠与相位滞后（单次 `15 s` 瞬时轮询对 `12.0%` 占空比脉冲漏检率达 `88.0%`）；增益与稳定维度处理三次方动态功耗带来的非线性增益及单阈值无死区封顶引发的极限环振荡（见 [CTL-04](./04-oscillation-stability.md)）；执行与爆炸半径维度刻画 `-pl`/`-lgc` 与硬件 `>= 2x` 分频在单机推理与万卡 BSP 集合通信中的数量级差异；护栏与回退维度落实 Prolog 准入校验、双阈值迟滞以及高温日调度层主动预留减载。本篇承接 [CTL-17](./17-power-capping-control.md) 的机柜功率封顶，并将慢节点检出后的作业级重调度与 Young/Daly Checkpoint 间隔交给下一篇 [CTL-19](./19-training-job-control.md)；单机 Xid/HBM 故障见 [SYS-20](https://zyaochen.github.io/sre-system/20-gpu-cluster-sre/)，毫秒级功率采样盲区见 [OBS-18](https://zyaochen.github.io/sre-observability/18-gpu-rdma-hardware-telemetry/)，液冷回路、高密机柜配电与机群失效率统计分别见 [FAC-07](https://zyaochen.github.io/sre-facility/07-liquid-cooling/)、[FAC-17](https://zyaochen.github.io/sre-facility/17-gpu-rack-power-density/) 与 [FAC-18](https://zyaochen.github.io/sre-facility/18-gpu-fleet-hardware-failures/)。

![GPU 功率与时钟跨五层控制环耦合，时间尺度跨越七个数量级](assets/18-gpu-power-thermal-throttling/fig-01.svg)

| 章节 | 回答的线上问题 | 核心机制 | 首选工具 |
| --- | --- | --- | --- |
| 第 1 章 · 板级控制环 | 实际上限听谁的，位图非零算不算故障 | `enforced` 最小值仲裁、`T.Limit`、`0xE8` 掩码与纳秒计数器 | `nvidia-smi -q`、DCGM 字段 `112`/`1420`–`1424` |
| 第 2 章 · 非线性曲线 | 主动封顶能省多少电，压多低会适得其反 | 三次方动态功耗 + 静态底噪凸优化、最低能耗点 $`f^*`$ | `calc/18.py`、`5 s` 在线功率探针 |
| 第 3 章 · 慢卡放大 | 1 张慢卡拖慢多少算力，等待期如何省电 | BSP 极值 $`\max T_i`$、正态次序统计量、外生能量膨胀 | 单步耗时分位数、NVML 异步锁频 |
| 第 4 章 · 多环协同 | `40 s` 带外控制怎样避开 `5 s` 硬刹车与振荡 | 训练/推理波动分流、双阈值分级锁频、`5%` 迟滞死区 | Redfish / SMBPBI、带租约功率策略 |
| 第 5 章 · 公开案例 | 固件误刹、热浪与微慢卡在现场长什么样 | `0x88` 硬刹车、调度预留削峰、`2.39%` 慢节点级联放大 | 固件基线核查、三步根因分流树 |
| 第 6 章 · Runbook | 上线前、告警时、高温日各自先查哪一步 | 12 条量化门限与闭环动作 | Slurm Prolog、`dcgmi health` |

---

## 第 1 章 · 板级功率与热降频控制环：执行器、温度裕度与位图判读

数据中心 GPU 并不工作在固定主频上。自 Kepler 至 Hopper、Blackwell 世代，片上微控制器以毫秒级周期运行 GPU Boost 闭环：实时采集板级功耗、供电电流、核心温度与 HBM 显存温度，在不超过任一物理包络的前提下，将流式多处理器（SM）推向离散电压—频率（V/F）表的最高可用档位（如 A100 SXM4 为 `210 MHz` 至 `1410 MHz`、H100 SXM5 最高 `1980 MHz`，步进粒度 `15 MHz`）[[9]](https://arxiv.org/abs/2312.06902)。所谓“降频”，本质上是多路限幅器对同一个时钟上限取最小值的仲裁结果。

### 1.1 请求上限、生效上限仲裁与持久模式陷阱

主机侧主要通过两类 NVML / `nvidia-smi` 执行器施加带内控制 [[1]](https://docs.nvidia.com/deploy/nvidia-smi/index.html)[[3]](https://docs.nvidia.com/deploy/nvml-api/latest/api/group__nvmlDeviceCommands.html)：

1. **功率上限（`-pl` / `nvmlDeviceSetPowerManagementLimit`）**：设定允许的功率天花板（NVML 单位为毫瓦，`-pl` 单位为瓦），取值位于 `Min Power Limit` 与 `Max Power Limit` 之间。在 Grace Hopper 与 Grace Blackwell 等模组架构上，配合 `-sc`（`--scope`）可区分 `0/GPU`（单 GPU 上限）、`1/TOTAL_MODULE`（CPU+GPU 整板上限，支持芯片间动态功率调配 Power Steering）与 `2/GPU_BASE`（保底功率）[[1]](https://docs.nvidia.com/deploy/nvidia-smi/index.html)。
2. **显式锁频（`-lgc` / `nvmlDeviceSetGpuLockedClocks`）**：将 SM 频率钳位在 `[minGpuClock, maxGpuClock]`（如 `nvidia-smi -lgc 1500,1500`；旧参数 `-ac` 已废弃，Hopper 锁显存时钟改用延迟生效的 `-lmcd`）[[1]](https://docs.nvidia.com/deploy/nvidia-smi/index.html)。NVML 锁频耗时约 `10 ms` [[9]](https://arxiv.org/abs/2312.06902)，`--mode=0` 提供最高频率精度，`--mode=1` 引入闭环微调优化每瓦性能。

现场排障的第一个高频盲区，是混淆软件请求上限（`Requested Power Limit` / `power_limit_w`）与硬件实际生效上限（`Enforced Power Limit` / `enforced_power_limit_w`）。按 `nvidia-smi` 规范，固件最终执行的生效上限取软件请求上限与其余各类限制的最小值 [[1]](https://docs.nvidia.com/deploy/nvidia-smi/index.html)（工程上涵盖带内请求、BMC 经 SMBPBI/Redfish 下发的带外平台策略 [[4]](https://docs.nvidia.com/datacenter/dcgm/latest/dcgm-api/dcgm-api-field-ids.html)[[10]](https://arxiv.org/abs/2308.12908) 与板级策略）：

$$
P_{\text{enforced}} = \min\left(P_{\text{requested, in-band}},\; P_{\text{cap, OOB}},\; P_{\text{board\_policy}}\right)
$$

若机柜控制器曾通过 BMC 下发过 `450 W` 临时限幅而未成功回滚，宿主机内查 `power.limit` 仍显示 `700 W`，实际 `enforced.power.limit` 却卡在 `450 W`。为此，NVIDIA 官方健康验证规范（Health Validation）的 `gpu_power_limit`（`PROLOG` 被动检查）同时校验 `power_limit_w` 与 `enforced_power_limit_w` 是否等于预期值（默认 H100 为 `700 W`，GB200 为 `1200 W`，GB300 为 `1400 W`），任一偏离即判 `CRITICAL` 并排空节点（`drain`）[[6]](https://docs.nvidia.com/health-validation/reference/checks/gpu)。

第二个盲区是配置丢失。NVML 文档注明 `nvmlDeviceSetPowerManagementLimit` 在系统重启或内核驱动卸载后不持久 [[3]](https://docs.nvidia.com/deploy/nvml-api/latest/api/group__nvmlDeviceCommands.html)。Linux 重启后持久模式（Persistence Mode）默认为 `Disabled` [[1]](https://docs.nvidia.com/deploy/nvidia-smi/index.html)；一旦前序容器退出、设备无活跃上下文，内核卸载驱动就会令 `-pl` 与 `-lgc` 静默回退至 `Default Power Limit`。生产节点需常驻 `nvidia-persistenced` 并在作业 Prolog 幂等重申上限。

![请求功率上限、带外仲裁与四路时钟限幅器共同决定实际 SM 频率](assets/18-gpu-power-thermal-throttling/fig-02.svg)

### 1.2 核心温度、HBM 显存温度与相对裕度 `T.Limit`

只盯住单一的 `temperature.gpu`（平均核心温度）会产生严重漏报。Qinghao Hu 等人对 Seren 与 Kalos 生产集群的剖析显示，大模型训练期间 HBM 显存温度普遍高于 GPU 核心温度；当高度优化的通信重叠压低了算子空闲率后，机房整体环温曾上升约 `5 °C`，诱发过热及伴随的 `NVLinkError` 与 `ECCError` [[15]](https://www.usenix.org/system/files/nsdi24-hu.pdf)。NVML 的软件热降频同时监控核心与显存两套上限，任一触顶即下调时钟 [[2]](https://docs.nvidia.com/deploy/archive/R550/nvml-api/group__nvmlClocksEventReasons.html)[[4]](https://docs.nvidia.com/datacenter/dcgm/latest/dcgm-api/dcgm-api-field-ids.html)。

同时，新一代数据中心 GPU 引入了带符号的相对温度裕度传感器 `T.Limit`，直接给出当前距最高工作温度的剩余摄氏度 [[1]](https://docs.nvidia.com/deploy/nvidia-smi/index.html)。随结温上升，热保护按三级递进：

- **软件热控线（`Max Operating Temp` / `T.Limit <= 0 °C`）**：`T.Limit` 倒数至 `0 °C` 或负值时，固件启动软件热控平滑下调时钟 [[1]](https://docs.nvidia.com/deploy/nvidia-smi/index.html)（现代数据中心 GPU 离散频率步进为 `15 MHz` [[9]](https://arxiv.org/abs/2312.06902)），守住核心与显存最高工作温度 [[4]](https://docs.nvidia.com/datacenter/dcgm/latest/dcgm-api/dcgm-api-field-ids.html)。
- **硬件慢速保护线（`GPU Slowdown Temp` / `Slowdown T.Limit`）**：结温突破软件调节范围，片上硬件分频器直接将核心时钟削减 `2` 倍（`2x`）及以上 [[1]](https://docs.nvidia.com/deploy/nvidia-smi/index.html)[[2]](https://docs.nvidia.com/deploy/archive/R550/nvml-api/group__nvmlClocksEventReasons.html)。
- **硬件关断线（`GPU Shutdown Temp` / `Shutdown T.Limit`）**：硅片自保关断，表现为整卡掉线（见 [SYS-20](https://zyaochen.github.io/sre-system/20-gpu-cluster-sre/)）。

### 1.3 `CLOCKS_EVENT_REASONS` 位图解码与纳秒计数器差分

NVML 通过 64 位位掩码 `nvmlClocksEventReasons`（旧称 `nvmlClocksThrottleReasons`，对应 DCGM 字段 `112` `DCGM_FI_DEV_CLOCKS_EVENT_REASONS`）给出实时限频原因 [[2]](https://docs.nvidia.com/deploy/archive/R550/nvml-api/group__nvmlClocksEventReasons.html)[[4]](https://docs.nvidia.com/datacenter/dcgm/latest/dcgm-api/dcgm-api-field-ids.html)。依据 NVML R550 定义与 `calc/18.py` 解码逻辑，各比特位分级整理如图 3 所示：

![NVML 时钟事件位图中 0x04 属受控稳态，0xE8 掩码才代表异常保护](assets/18-gpu-power-thermal-throttling/fig-03.svg)

工程告警需区分四条精确边界：

1. **`0x04 SwPowerCap` 是满载稳态而非故障**：稠密矩阵乘或预填充打满 `700 W` 包络时，固件常驻 `0x04` 以守住上限 [[2]](https://docs.nvidia.com/deploy/archive/R550/nvml-api/group__nvmlClocksEventReasons.html)。只要 `enforced.power.limit` 未被暗降且各卡频率齐整，无需告警。
2. **用 `0xE8` 掩码捕获四类异常保护**：异常位为 `0x08`（`HwSlowdown` 总指示位）、`0x20`（`SwThermalSlowdown`）、`0x40`（`HwThermalSlowdown`）与 `0x80`（`HwPowerBrakeSlowdown`），按位或即 `0xE8`。过温硬降频呈 `0x48`（`0x08 | 0x40`），外部电源或 CPLD 拉低 `PWRBRK#` 呈 `0x88`（`0x08 | 0x80`），而单独闪现 `0x08`（无 `0x40`/`0x80` 且温度正常）通常对应瞬态大电流触发片上 `Fast Trigger` 保护 [[2]](https://docs.nvidia.com/deploy/archive/R550/nvml-api/group__nvmlClocksEventReasons.html)。NVIDIA `gpu_sensor_throttle` 检查同样仅对这三类硬件保护置 `CRITICAL` [[6]](https://docs.nvidia.com/health-validation/reference/checks/gpu)。
3. **穿透 `0x10 SyncBoost` 找源头卡**：同步加速组内所有 GPU 会对齐到组内最慢卡的可用频率 [[1]](https://docs.nvidia.com/deploy/nvidia-smi/index.html)[[2]](https://docs.nvidia.com/deploy/archive/R550/nvml-api/group__nvmlClocksEventReasons.html)；看到 7 张卡报 `0x10` 时，病灶是同机唯一报 `0x20` 或 `0x88` 的第 8 张卡。
4. **用纳秒时长计数器消除轮询漏检**：字段 `112` 仅为瞬时快照，且 `power.draw.average` 平均窗口达 `1 s`（Ampere 除 GA100 外及更新架构支持）[[1]](https://docs.nvidia.com/deploy/nvidia-smi/index.html)。如 `calc/18.py` 所示，每 `1000 ms` 出现 `120 ms` 的周期性硬过温或外部电源刹车降频（`0x48` / `0x88`，真实占空比 `12.0%`），在 `15 s` 瞬时轮询下的单次随机相位漏检率高达 `88.0%`（采样混叠见 [OBS-18](https://zyaochen.github.io/sre-observability/18-gpu-rdma-hardware-telemetry/)）。改采 NVML/DCGM 降频纳秒计数器（DCGM 字段 `1420`–`1424` `SW_POWER_CAP_NS` 至 `HW_POWER_BRAKE_SLOWDOWN_NS` 记录采样区间纳秒时长，或累计违例字段 `240`/`241`；注意不含独立 `0x08` 通道）[[4]](https://docs.nvidia.com/datacenter/dcgm/latest/dcgm-api/dcgm-api-field-ids.html)，对单调累计值求窗口差分（或对区间计数除以采样周期）：

$$
D_{\text{throttle}} = \frac{C_{\text{ns}}(t_2) - C_{\text{ns}}(t_1)}{(t_2 - t_1) \times 10^9}
$$

即可消除单点采样混叠、准确给出窗口内亚秒级降频的平均占空比（但仍不含窗口内脉冲波形细节）；配合 `dcgmi health --set t` 还能在一分钟窗口内捕获 `DCGM_FR_CLOCKS_EVENT_THERMAL` 事件 [[5]](https://docs.nvidia.com/datacenter/dcgm/latest/learn/modules/health-monitoring.html)。

---

## 第 2 章 · 功耗—频率—吞吐的非线性曲线：甜点区与最低能耗边界

如果主动下调 `-pl` 或 `-lgc`，算力损失与节电收益是否线性成比例？物理定律给出的答案是一条非对称凸曲线：右端高频区存在显著的削峰甜点，左端低频区则横亘着一道越过即反噬的最低能耗边界。

### 2.1 三次方动态功耗与显存底噪：最低能耗点 $`f^*`$ 推导

CMOS 核心动态功耗满足 $`P_{\text{dyn}} = \alpha C_{\text{eff}} V^2 f`$。在接近峰值频率的加速区，提高频率 $`f`$ 需同步抬升供电电压 $`V`$（近似 $`V \propto f`$），令动态功耗随归一化频率比 $`s = f / f_{\max}`$ 呈三次方增长；而 HBM 刷新与 PHY、NVLink/PCIe SerDes、供电转换损耗与静态漏电构成不随 SM 频率缩放的底噪 $`P_{\text{bg}}`$。同时，单步基准耗时 $`T_0`$ 中包含占比为 $`m`$ 的访存带宽与通信非敏感阶段 [[9]](https://arxiv.org/abs/2312.06902)[[12]](https://www.osti.gov/servlets/purl/3403162)，以及占比为 $`1 - m`$ 的 SM 频率反比缩放阶段。由此得到板级功率 $`P(s)`$、单步耗时 $`T(s)`$ 与单步总能耗 $`E(s) = P(s)T(s)`$：

$$
P(s) = P_{\text{bg}} + P_{\text{dyn,max}} \, s^3, \qquad T(s) = T_0 \left(\frac{1 - m}{s} + m\right), \qquad E(s) = T_0 \left(P_{\text{bg}} + P_{\text{dyn,max}} \, s^3\right)\left(\frac{1 - m}{s} + m\right)
$$

对 $`s`$ 求导令 $`\mathrm{d}E / \mathrm{d}s = 0`$，得到唯一极小值驻点方程：

$$
P_{\text{dyn,max}} \, s^3 \left[2(1 - m) + 3 m s\right] = P_{\text{bg}} (1 - m)
$$

`calc/18.py` 代入 H100 SXM5 级参数：`700.0 W` 满载包络（`220.0 W` 底噪 $`P_{\text{bg}}`$ + `480.0 W` 动态功耗 $`P_{\text{dyn,max}}`$）、$`f_{\max} = 1980\text{ MHz}`$、$`m = 0.25`$、$`T_0 = 1.000\text{ s}`$（基线单步能耗 `700.0 J`），求得解析最低能耗频率 $`f^* = 1115.5\text{ MHz}`$（对应最低能耗步时 $`T^* = 1.581\text{ s}`$）。离散档位扫描曲线如图 4 所示：

![SM 频率从 1980 降至 1080 MHz 省能 30.8%，低于 1115.5 MHz 能耗反升](assets/18-gpu-power-thermal-throttling/fig-04.svg)

三条曲线将调节空间划分为三个控制区：

1. **高频削峰甜点区（`1980 MHz` → `1500 MHz`）**：在 `1830 MHz` 处功耗为 `599.0 W`（`85.6%`）、吞吐 `94.2%`、能耗 `90.8%`；降至 `1680 MHz` 时，板级功耗降至 `513.2 W`（`73.3%`，削峰 `26.7%`），吞吐仍保持 `88.2%`（仅损 `11.8%`），单步能耗降至 `581.9 J`（`83.1%`，省能 `16.9%`）；在 `1500 MHz` 处功耗降至 `428.7 W`（`61.2%`），吞吐 `80.6%`，能耗 `531.6 J`（`75.9%`）。
2. **最低能耗谷底区（`1320 MHz` → `1080 MHz`）**：`1320 MHz` 时功耗 `362.2 W`（`51.7%`）、吞吐 `72.7%`、能耗 `498.1 J`（`71.2%`）；在图 4 抽样档位中紧邻 $`f^*`$ 的 `1155 MHz`（功耗 `45.0%`、吞吐 `65.1%`）与 `1080 MHz`（功耗 `297.9 W` 即 `42.6%`、吞吐 `61.5%`）处，单步能耗触底于 `484.2 J` 与 `484.1 J`（`69.2%`，省电 `30.8%`；若取 `15 MHz` 步进网格精确邻点 `1110`/`1125 MHz`，则为 `483.6 J` 即 `69.1%`，省电 `30.9%`）。
3. **低频反噬区（`< 1115.5 MHz`）**：越过 $`f^*`$ 后功率逼近 `220.0 W` 地板，耗时却急剧膨胀：`900 MHz`（功耗 `37.9%`、吞吐 `52.6%`）能耗回升至 `71.9%`，`600 MHz`（功耗 `33.3%`、吞吐 `36.7%`）回升至 `90.8%`，到硬刹车级的 `300 MHz`（功耗 `221.7 W` 即 `31.7%`，步时 `5.200 s`，吞吐仅 `19.2%`），单步能耗攀升至 `1152.7 J`（`164.7%`）。这从物理上解释了 Perseus 为何规定健康节点的降频下界止步于 $`T^*`$ [[9]](https://arxiv.org/abs/2312.06902)。

### 2.2 公开超算与云集群实测对标

多组大规模实测在不同硬件与负载上复现了同一凸曲线（图 5）：

![公开实测中适度封顶可省能或降峰 12.5% 至 23.9%，过深封顶令减速陡增](assets/18-gpu-power-thermal-throttling/fig-05.svg)

- **MIT SuperCloud 12 万作业统计与推理封顶（SoCC 2023）** [[11]](https://arxiv.org/abs/2402.18593)：在 224 台双 V100 节点、总计 `123,204` 个 GPU 作业（`19,676` 个受封顶）的 `100 ms` 遥测分析中，功率封顶使高利用率（`> 70%`）作业平均单卡功耗降低 `13.30 W`、平均温度降低 `7.48 °C`（匹配后仍降 `2.73 °C` 至 `5.02 °C`）。该文实测 V100 训练 BERT 封顶 `200 W` 可省能约 `15%` 且速度损失 `< 5%`（压至 `100 W` 则省能 `40%`–`60%` 但减速 `30%`–`40%`），4 卡 A100 运行 LLaMA-65B 推理封顶 `175 W` 时 `512` token 输出仅损失 `6.5%` 速度却省能 `23.9%`（跨长度省能 `22%`–`24%`、减速 `5%`–`8%`），压到 `150 W` 时速度损失扩大至 `21.7%`（省能 `34.7%`）；文中 §II 同时转引前人结果：V100 预训练 BERT 封顶 `150 W`（`60%` 峰值）计算耗时增加 `8.5%`、省能 `12.5%`（McDonald et al., 2022），Flatiron Institute 将 `400 W` GPU 封顶 `225 W` 保留了 `90%` 性能 [[11]](https://arxiv.org/abs/2402.18593)。
- **NERSC Perlmutter 与 OLCF Frontier 超算实测（IEEE IPDPS / OSTI 3403162，2026）** [[12]](https://www.osti.gov/servlets/purl/3403162)：运行大气模型 SCREAM 时，Perlmutter A100（`400 W` TDP）封顶 `50%` TDP（`200 W`）仅损失 `7.0%` 性能即省电最高 `15.0%`；一旦再压 `50 W` 至 `150 W`，运行时间膨胀率就从 `7%` 恶化至 `41%`（Frontier `560 W` MI250X 从 `350 W` 压到 `250 W` 时减速同样从 `10%` 跳至 `59%`）。
- **Zeus 在线探针与联合寻优（NSDI 2023）** [[8]](https://www.usenix.org/system/files/nsdi23-you.pdf)：由于收敛轮数 `Epochs(b)` 与功率上限 `p` 无关，Zeus 在首轮迭代边界切片调用 NVML，每个功率上限仅探针运行 `5 s` 即可稳定测得吞吐与功耗（DeepSpeech2 探针时间与能耗开销仅 `0.03%` 与 `0.01%`）；单调功率上限可降总能耗 `3.0%`–`31.5%`，联合批大小寻优跨四代 GPU 降能耗 `15.3%`–`75.8%`。
- **POLCA 锁频（`-lgc`）对比功率上限（`-pl`）（ASPLOS 2024）** [[10]](https://arxiv.org/abs/2308.12908)：A100 训练锁频削减 `22.0%` 服务器峰值功耗对应 `10.0%` 吞吐损失，推理锁频削减 `20.0%` 峰值功耗最多损失 `7.0%` 性能。相比滞后反馈的 `-pl`（放过预填充瞬态尖峰且管不到解码阶段），主动锁频 `-lgc` 可同时前馈压降预填充与解码两阶段电压与功耗。

---

## 第 3 章 · 同步集合通信中的慢卡放大：次序统计量与外生能量膨胀

单卡降频 `18%` 在独立服务里只损一成算力，一旦进入几百至上万张卡耦合的 3D 并行训练，每次优化器更新步末尾的同步集合通信屏障就会让最慢的那张卡接管全集群步速。

### 3.1 BSP 同步屏障、单卡爆炸半径与外生能量膨胀

设 $`N`$ 张 GPU 参与块同步并行（BSP）步骤，第 $`i`$ 张卡的计算耗时为 $`T_{\text{comp}}(f_i) = T_{\text{comp},0} (f_{\text{nom}} / f_i)`$，非重叠集合通信耗时为 $`T_{\text{comm}}`$，则集群单步耗时与等效工作卡数分别为：

$$
T_{\text{step}} = \max_{1 \le i \le N} T_{\text{comp}}(f_i) + T_{\text{comm}}, \qquad N_{\text{eff}} = N \cdot \frac{T_{\text{base}}}{T_{\text{step}}}
$$

当 1 张卡跌至 $`f_{\text{slow}}`$，其余 $`N - 1`$ 张健康卡在 $`T_{\text{comp},0}`$ 算完后，只能在 NCCL 轮询中以阻塞功率 $`P_{\text{blocking}}`$ 空等 $`\Delta T_{\text{wait}} = T_{\text{comp}}(f_{\text{slow}}) - T_{\text{comp},0}`$。取 `calc/18.py` 中 `N = 512` 张 H100（`1980 MHz`、`700.0 W`，基准步时 `1.000 s` = `0.800 s` 计算 + `0.200 s` 通信，通信功率 `340.0 W`，阻塞轮询底噪 $`P_{\text{blocking}} = 150.0\text{ W}`$），单张异常卡的全局破坏力如表 1 所示：

| 场景（511 卡 @ 1980 MHz，仅 1 卡受限） | 掩码 | 慢卡频率 | 步时 $`T_{\text{step}}`$ | 步时膨胀 | 集群吞吐 | 等效工作卡 | 等效浪费卡 | 未协同能耗 | Perseus 协同能耗（协调频率） |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 全集群基线（无异常降频） | `0x04` | `1980 MHz` | `1.000 s` | `+0.0%` | `100.0%` | `512.0` | `0.0` | `321.5 kJ` | `321.5 kJ`（`1980 MHz`） |
| 单卡轻度软件热降频 | `0x20` | `1620 MHz` | `1.178 s` | `+17.8%` | `84.9%` | `434.7` | `77.3` | `335.1 kJ` | `276.6 kJ`（`1620 MHz`，`-17.5%`） |
| 单卡中度软件热降频（冷板微堵级） | `0x20` | `1320 MHz` | `1.400 s` | `+40.0%` | `71.4%` | `365.7` | `146.3` | `352.1 kJ` | `257.4 kJ`（`1320 MHz`，`-26.9%`） |
| 单卡硬件过温降频（`>= 2x`） | `0x48` | `900 MHz` | `1.960 s` | `+96.0%` | `51.0%` | `261.2` | `250.8` | `395.0 kJ` | `273.7 kJ`（`900 MHz`，`-30.7%`） |
| 单卡外部电源刹车 | `0x88` | `300 MHz` | `5.480 s` | `+448.0%` | `18.2%` | `93.4` | `418.6` | `665.5 kJ` | `543.4 kJ`（`825 MHz`，`-18.3%`） |

单张 `1320 MHz` 热降频卡就令 512 卡集群损失 `28.6%` 吞吐（浪费 `146.3` 张卡）；单张 `300 MHz` 电源刹车卡更使吞吐跌至 `18.2%`（废掉 `418.6` 张卡），立即摘除故障节点用 504 卡重拉远优于带病硬撑。而在慢卡尚未摘除或机柜临时限幅窗口内，Perseus（SOSP 2024）指出健康副本全速冲刺再空转属于“外生能量膨胀”[[9]](https://arxiv.org/abs/2312.06902)（图 6）：

![单张 1320 MHz 慢卡将 512 卡同步步时拉长 40%，迫使 511 卡空转等待](assets/18-gpu-power-thermal-throttling/fig-06.svg)

如图 6 所示，慢卡在 `1320 MHz` 下需 `1.20 s` 完成计算；未协同的 511 张卡以 `700 W` 跑 `0.80 s` 后在 `150 W` 空等 `0.40 s`，单步耗电 `352.1 kJ`。若通过异步 NVML 控制器将 511 张健康卡同步锁至 `1320 MHz`（`362.2 W`），它们在 `1.20 s` 准时抵达屏障，步时仍为 `1.400 s`，单步总能耗却降至 `257.4 kJ`（省能 `26.9%`，对齐 Perseus 实测最高 `28.5%`–`30%` 的节电幅度 [[9]](https://arxiv.org/abs/2312.06902)）。注意当慢卡跌至 `300 MHz` 时，健康卡协调频率停在 `825 MHz`（极值点 $`s_{\text{opt}} = [(220 - 150)/(2 \times 480)]^{1/3} = 0.4178`$）：再往下压会让芯片长时间维持 `220 W` 活跃底噪，反而比早算完进入 `150 W` 阻塞态更耗电，严格遵循 $`T_{\text{opt}} = \min(T^*, T')`$ [[9]](https://arxiv.org/abs/2312.06902)。

### 3.2 次序统计量规模税与万卡昼夜 DVFS 代价

即便全无故障卡，硅片 V/F 体质离散与进风/进液温差也会让 $`G`$ 个同步节点组（每组 8 卡）的计算耗时围绕均值波动。设单组计算耗时（占基线步时 $`c = 80\%`$）服从 $`T_i = \mu(1 + \sigma_r Z_i)`$，$`Z_i \sim \mathcal{N}(0, 1)`$，则同步极值 $`M_G = \max_{1 \le i \le G} Z_i`$ 满足精确积分与分位关系：

$$
\mathbb{E}[M_G] = \int_0^{\infty} \left[1 - \Phi(z)^G\right] \mathrm{d}z - \int_{-\infty}^0 \Phi(z)^G \, \mathrm{d}z, \qquad z_q = \Phi^{-1}\!\left(q^{1/G}\right)
$$

代入温和的组间相对标准差 $`\sigma_r = 3\%`$，`calc/18.py` 算出的步时膨胀曲线如图 7 所示：

![3% 组间耗时抖动在 2048 个同步组下产生 8.26% 均值与 10.61% P99 步时膨胀](assets/18-gpu-power-thermal-throttling/fig-07.svg)

从单组 `8` 卡（均值膨胀 `0.00%`，`P99` 为 `5.58%`）扩至 `8` 组（`64` 卡）与 `64` 组（`512` 卡），均值膨胀升至 `3.42%` 与 `5.62%`（`512` 卡均值吞吐 `94.67%`，`P99` 膨胀 `7.25%` 与 `8.65%`）；扩至 `256` 组（`2048` 卡）与 `1024` 组（`8192` 卡）时均值膨胀达 `6.78%` 与 `7.80%`（`P99` 为 `9.48%` 与 `10.25%`）；在 `2048` 组（`16,384` 卡）规模下，仅 `3%` 的自然离散就会在每一步常态造成 `8.26%` 均值与 `10.61%` `P99` 步时膨胀（均值吞吐降至 `92.37%`）。

Meta 训练 Llama 3 405B 的生产观测印证了这种环温放大效应：受工期约束，团队在既有风冷机房部署了 `700 W` H100 的 Grand Teton 服务器（单作业最高 `16,384` 卡）[[13]](https://arxiv.org/abs/2407.21783)[[14]](https://engineering.fb.com/2024/06/12/data-infrastructure/training-large-language-models-at-scale-meta/)，结果观测到每日正午高温压缩散热裕量、触发板级 DVFS 降频，造成 `1%` 至 `2%` 的昼夜吞吐波动 [[13]](https://arxiv.org/abs/2407.21783)。按正午 `8` 小时高温窗口（`131,072` 卡时）折算，`1%`–`2%` 吞吐回落相当于单日损失 `1,310.72` 至 `2,621.44` 个 H100 卡时；若按昼夜对称波动（全天均值降 `0.5%`–`1%`，基数 `393,216` 卡时）折算则为 `1,966.08` 至 `3,932.16` 卡时（仅在极端假设全天 `24` 小时均维持 `1%`–`2%` 降幅时才达 `3,932.16` 至 `7,864.32` 卡时，即 `163.84` 至 `327.68` 张 H100 全天停机）。

---

## 第 4 章 · 多层功率控制环的协同与防抖：时间尺度防撞与双阈值迟滞

当单机功耗迈过 `10 kW`、高密机柜迈过 `40 kW` 至 `100 kW`（见 [FAC-17](https://zyaochen.github.io/sre-facility/17-gpu-rack-power-density/)），上层机柜功率超额订阅控制环（见 [CTL-17](./17-power-capping-control.md)）开始与板级 GPU 时钟控制正面相遇。若外环忽视底层保护时延与负载同步特性，保护动作本身就会演变为故障放大器。

### 4.1 训练与推理的功率画像分野：谁才适合配电超配

POLCA（ASPLOS 2024）对比了生产大模型训练集群与交互式推理集群的行级实测功率特征 [[10]](https://arxiv.org/abs/2308.12908)：

- **生产大模型训练集群**：峰值功率利用率达 `97%`，且因全集群同步迭代每隔数秒产生协同功率摆动，`2 s` 内最大功率尖峰达配电容量的 `37.5%` [[10]](https://arxiv.org/abs/2308.12908)。
- **生产交互式推理集群**：随日间流量平滑起伏，峰值利用率为 `79%`；请求天然去同步化，`2 s`、`5 s` 与 `40 s` 窗口内的最大功率尖峰仅分别为 `9%`、`9.1%` 与 `11.8%` [[10]](https://arxiv.org/abs/2308.12908)。

按 `calc/18.py` 核算，`16,384` 张 `700 W` H100 的纯 GPU 铭牌功率为 `11.47 MW`；按 Seren 生产集群中 GPU 占整机平均功耗 `65.7%`（CPU `11.2%`、其余组件 `13.5%`、电源损耗 `9.6%`）折算 [[15]](https://www.usenix.org/system/files/nsdi24-hu.pdf)，整机 IT 负载达 `17.46 MW`。一旦在集合通信或 Checkpoint 边界出现 `37.5%` 的 `2 s` 同步跳变，GPU 侧瞬时摆动达 `4.30 MW`，整机 IT 侧达 `6.55 MW`；在 `24,576` 卡园区 [[14]](https://engineering.fb.com/2024/06/12/data-infrastructure/training-large-language-models-at-scale-meta/) 万卡级训练同步等待（如 Checkpoint、集合通信）或整作业启停时，即会形成 Meta Llama 3 报告记录的“数十兆瓦级瞬时电网冲击”[[13]](https://arxiv.org/abs/2407.21783)（Frontier 2048 节点运行 SCREAM 时的迭代低谷亦造成超 `2 MW` 波动 [[12]](https://www.osti.gov/servlets/purl/3403162)）。因此，交互式推理集群可凭 `21%` 裕量实施约 `30%` 的功率超配 [[10]](https://arxiv.org/abs/2308.12908)；而同步训练集群峰值已顶在 `97%`，重点应放在板级功率平滑（DCGM 字段 `1425` `DCGM_FI_DEV_PWR_SMOOTHING_ENABLED` [[4]](https://docs.nvidia.com/datacenter/dcgm/latest/dcgm-api/dcgm-api-field-ids.html)）、异步分层 Checkpoint 与作业分批启停以限制 `dP/dt` 斜率。

### 4.2 时间尺度倒挂：40 s 慢速带外链路与 5 s 硬件电源刹车

在云平台或多租户裸金属机柜中，平台常通过宿主机外的带外接口（SMBPBI / Redfish）实施封顶。三个硬件时延决定了竞速边界 [[10]](https://arxiv.org/abs/2308.12908)：

1. **UPS 过载耐受窗口（`10 s`）**：UPS 在 `133%` 负载下最多耐受约 `10 s`（见 [FAC-02](https://zyaochen.github.io/sre-facility/02-ups-generator/)）。
2. **PDU 检出加硬件电源刹车（`3 s—5 s` + `5 s` `<= 10 s`）**：PDU 遥测延迟约 `2 s`，检出越限需 `3 s` 至 `5 s`；硬件 `PowerBrake` 在 `5 s` 内生效，恰好守住 `10 s` 红线，但代价是将 `400 W` TDP 的 A100 [[7]](https://www.nvidia.com/content/dam/en-zz/Solutions/Data-Center/a100/pdf/nvidia-a100-datasheet-us-nvidia-1758950-r4-web.pdf) 一刀切压至 `288 MHz`（最高频 `1410 MHz` 的 `20.4%`），直接击穿线上推理尾延迟 SLO [[10]](https://arxiv.org/abs/2308.12908)。
3. **温和带外频率/功率封顶（`40 s`）**：下发精细锁频指令生效长达 `40 s` [[10]](https://arxiv.org/abs/2308.12908)，比 UPS 窗口慢 `4` 倍。若等到接近 `100%` 红线才发带外指令，期间一个 `11.8%` 的正常尖峰就会率先触发 `288 MHz` 硬刹车。

### 4.3 双阈值分级锁频、5% 迟滞死区与跨层协同护栏

`calc/18.py` 对 `100.0 kW` 配电预算承载 `130.0 kW` 铭牌推理服务器（超配 `30%`，高低优各半）进行了 `180 s` 双波峰（基准升至 `106.6 kW` 与 `105.3 kW`，叠加 `±2.2 kW` 纹波）仿真，对比三种策略如图 8 所示：

![双阈值分级锁频配 5% 死区可在零触发电源刹车下承载 30% 超配容量](assets/18-gpu-power-thermal-throttling/fig-08.svg)

- **策略 ①（纯慢速带外响应）**：超 `100.0 kW` 才发 `40 s` 带外指令，峰值冲至 `108.5 kW`（越限 `20 s`），触发 `4` 次 `288 MHz` 硬刹车（`2` 次带外 + `4` 次硬刹切换），高优平均/最低吞吐跌至 `73.4%` / `22.0%`。
- **策略 ②（带内秒级单阈值无死区封顶）**：改走秒级带内直控，在 `89.0 kW` 单线切入切出（死区 `0 kW`），硬刹车降为 `0` 次，但封顶后功率跌至 `88.5 kW` 立即诱发解封，峰值仍达 `108.5 kW`（越限 `39 s`），`180 s` 内爆发 `90` 次每秒跳变的极限环乒乓振荡，高优均/低吞吐为 `97.2%` / `92.0%`。
- **策略 ③（带内双阈值分级锁频 + `5%` 迟滞 + `20 s` 保持）**：复用 POLCA 的双阈值与 `5%` 解封迟滞缓冲 [[10]](https://arxiv.org/abs/2308.12908)——设 `T1 = 80.0 kW`（仅锁低优至 A100 基频 `1275 MHz`，回落至 `75.0 kW` 解封）与 `T2 = 89.0 kW`（POLCA 原文以此预留 `11%` 吸收 `40 s` 带外尖峰，且先锁低优至 `1110 MHz`、仍越限再锁高优至 `1305 MHz`；本算例在 `T2` 同步锁至 `1110`/`1305 MHz`，回落至 `84.0 kW` 解封）——并在带内秒级闭环上额外叠加 `20 s` 最小保持窗口。全程峰值停在 `97.7 kW`（越限 `0 s`），硬刹车 `0` 次，切换收敛为 `9` 次阶梯，高优均/低吞吐达 `98.7%` / `97.5%`。

当机房混部推理与跨柜同步训练时，还需补齐三条协同护栏：（1）`T1` 仅削减无跨机屏障的离线推理与批处理，并确保低优缓冲池占比充足 [[10]](https://arxiv.org/abs/2308.12908)；（2）若配电受限确需压降同步训练，禁止单柜独自降频制造慢卡，而由机柜控制器调用训练侧协调接口（如 Perseus `server.set_straggler` [[9]](https://arxiv.org/abs/2312.06902)）在 `10 ms` 带内通道将全作业副本同步降频至 $`\max(f^*, f_{\text{cap}})`$；（3）所有带外封顶指令携带租约超时并在 Prolog 对账 `enforced.power.limit`。

---

## 第 5 章 · 典型故障与公开案例：从误触发硬刹车到热浪准入护栏

本章通过三起公开一手案例与一则合成推演，验证前四章的控制模型（机房整体冷却失效见 [FAC-06](https://zyaochen.github.io/sre-facility/06-chillers-heatwave/) 与 [FAC-07](https://zyaochen.github.io/sre-facility/07-liquid-cooling/)，高密机柜电网耦合见 [FAC-17](https://zyaochen.github.io/sre-facility/17-gpu-rack-power-density/)，通用服务器封顶事件见 [CTL-17](./17-power-capping-control.md)，均不重复）。

### 5.1 【厂商公告】Dell PowerEdge XE8640（H100 SXM5，KB 000220508）：边角异常激活 `HW Power Brake Slowdown`（固件升级消除）

- **来源与配置**：Dell 官方知识库 `000220508`（2025 年 4 月 10 日更新）[[18]](https://www.dell.com/support/kbdoc/en-us/000220508/poweredge-xe8640)，涉及搭载 4 张 HGX H100 80GB `700 W` SXM5 GPU 的 PowerEdge XE8640。
- **现象与位图证据**：满载压测时算力大幅跌落，`nvidia-smi -q` 显示 `Idle`、`Applications Clocks Setting`、`SW Power Cap`、`HW Thermal Slowdown` 与 `SW Thermal Slowdown` 均为 `Not Active`，唯独 `HW Slowdown` 与 `HW Power Brake Slowdown` 同时为 `Active`（掩码 `0x88`）[[18]](https://www.dell.com/support/kbdoc/en-us/000220508/poweredge-xe8640)。
- **根因与处置**：KB 附图显示压测时 4 卡温度仅 `45`–`47 °C`、单卡功耗仅 `197`–`386 W`（远低于 `700 W` 上限，故 `0x04` 未激活），算力跌至约 `54k`–`58k Gflops`；Dell KB 原文未披露底层电路触发机理，推断结合 `0x80` 外部电源刹车定义与 CPLD/iDRAC 修复路径，系平台固件在边角条件下误触发外部 Power Brake 信号。此时带内执行 `nvidia-smi -pl` 无法解除硬件引脚否决权（Lenovo GB300-NVL72 手册对 `GPU-PWBRAKE-THROTTLE-EVENT` 同样规定需查 HMC 电源日志并做 AC 断电重启 [[19]](https://pubs.lenovo.com/gb300-nvl72/GPU-PWBRAKE-THROTTLE-EVENT)）。同步升级 BIOS、CPLD 至 `1.2.2` 及 iDRAC 至 `7.10.30` 后，`0x88` 清零，`gpu_burn` 恢复至约 `300k Gflops`，单卡 `100%` 利用率下稳定运行在约 `700 W` [[18]](https://www.dell.com/support/kbdoc/en-us/000220508/poweredge-xe8640)。

### 5.2 【公开事故】LUMI 超算 2025 年 7—8 月热浪减载：预留超 1,000 个节点与午间停机防过热

- **来源与时间线**：芬兰卡亚尼 LUMI 超算官方服务公告 [[16]](https://lumi-supercomputer.eu/lumi-service-status/lumi-service-notice-increased-queue-times/)。`2025-07-23 16:15 CEST`，因数据中心高温，运维团队临时预留（Reserve）超 `1,000` 个节点防过热，队列等待拉长；`2025-07-31 13:30 CEST` 通告当日 GPU 节点维持不可用直至晚间 `20:00 CEST`，`2025-08-01 07:15 CEST` 面对持续高温进一步通告当日 `11:00 CEST` 起将 GPU 节点置为不可用、待傍晚降温后即释放；`2025-08-03 09:00 CEST` 热浪结束，全部预留解除 [[16]](https://lumi-supercomputer.eu/lumi-service-status/lumi-service-notice-increased-queue-times/)。
- **控制论复盘**：若在排热能力见顶时任由全部节点在线硬撑，最热机柜率先触发软硬件热降频，跨百节点的同步作业将被慢卡拖垮吞吐，其余健康节点空烧底噪又反过来推高机房热负荷。在 L5 调度层主动预留减载，是用可预期的排队时延避免全量 `100%` 节点带病硬撑、尽量维持在役节点免受热降频拖累。

### 5.3 【公开事故】BigScience BLOOM-176B（Jean Zay 超算，2022-04-28）：单卡慢 2.39% 拖低 384 卡吞吐 5.37%

- **来源与对账**：BigScience 官方训练编年史 `chronicles.md` [[17]](https://raw.githubusercontent.com/bigscience-workshop/bigscience/master/train/tr11-176B-ml/chronicles.md)。2022 年 4 月 28 日，48 节点（`384` 张 A100，全局批大小 `2048`）运行至第 `42,780`–`42,784` 步时，无重启情况下步时突从 `105.16 s`（`149.10 TFLOPs`）退化至 `111.14 s`（`141.09 TFLOPs`，随后停在约 `140 TFLOPs`）。按 `calc/18.py` 核算，步时膨胀 `+5.69%`，吞吐下跌 `5.37%`（浪费 `20.66` 张 A100 等效算力）。
- **二分排查与超线性放大**：全节点网络基准测试完全一致；因周末缺乏逐卡算力探针且仅余 `3` 台备机，工程师只得靠 `sbatch --exclude=...` 每次剔除 3 节点加二分查找定位罪魁节点 [[17]](https://raw.githubusercontent.com/bigscience-workshop/bigscience/master/train/tr11-176B-ml/chronicles.md)。单机复测发现该节点独立基准耗时 `303.6 s`（正常节点约 `296.5 s`），单机仅慢 `2.39%`（原文记约 `2.5%`），但在 384 卡全局训练中吞吐跌幅达 `5.37%`（原文未解释跨倍放大机理，亦未披露该慢卡底层属热限幅还是硬件退化，可能与单机基准和 176B 流水线并行负载差异及同步等待放大有关）；更换该慢速 GPU 后恢复 `149 TFLOPs`。

### 5.4 【示意】机柜无死区封顶切入 512 卡训练与三步根因分流树

综合 `calc/18.py` 推演：8 个机柜承载的 512 卡 H100 训练作业（基线步时 `1.000 s`）运行期间，4 号机柜因同柜混部推理突发预填充触及私设的 `89 kW` 无死区阈值，通过 SMBPBI 将 1 台训练节点 `enforced.power.limit` 压至 `362 W`（`1320 MHz`）。结果 512 卡步时在 `1.000 s` 与 `1.400 s` 间高频乒乓跳变，而宿主机内查 `power.limit` 仍为 `700 W` 且位图仅亮 `0x04`。按图 9 三步分流树——先查 `0xE8` 异常位，再对账 `enforced < requested`，最后查 `0x10` 同伴卡与单机微慢卡——可在两分钟内锁定带外暗降根因。

![按时钟事件掩码、生效功率上限与温度裕度三步分流 GPU 降频根因](assets/18-gpu-power-thermal-throttling/fig-09.svg)

---

## 第 6 章 · Runbook：GPU 功耗封顶与热降频巡检、分诊与协同护栏清单

- [ ] **1. 持久模式常驻校验**：执行 `nvidia-smi --query-gpu=index,persistence_mode --format=csv,noheader`，确认 `100%` 为 `Enabled`（启用 `nvidia-persistenced`），防止容器退出驱动卸载令 `-pl` 与 `-lgc` 回退至出厂默认值 [[1]](https://docs.nvidia.com/deploy/nvidia-smi/index.html)[[3]](https://docs.nvidia.com/deploy/nvml-api/latest/api/group__nvmlDeviceCommands.html)。
- [ ] **2. Prolog 双重功率上限与 P0 态准入**：作业启动前执行 `nvidia-smi --query-gpu=index,pstate,power.limit,enforced.power.limit --format=csv,noheader,nounits`，核验两项上限均等于预期值（H100 `700 W`、GB200 `1200 W`、GB300 `1400 W`）且活跃态为 `P0`；若 `enforced < requested`，立即 `DRAIN` 节点并重置 BMC SMBPBI 残留限幅 [[6]](https://docs.nvidia.com/health-validation/reference/checks/gpu)。
- [ ] **3. 按 `0xE8` 异常掩码过滤位图告警**：避免配置 `DCGM_FI_DEV_CLOCKS_EVENT_REASONS > 0`；改用按位与 `(DCGM_FI_DEV_CLOCKS_EVENT_REASONS & 232) > 0`（`232 = 0xE8`），屏蔽 `0x01` 空闲与 `0x04` 常态功率封顶噪音 [[2]](https://docs.nvidia.com/deploy/archive/R550/nvml-api/group__nvmlClocksEventReasons.html)[[6]](https://docs.nvidia.com/health-validation/reference/checks/gpu)。
- [ ] **4. 纳秒时长计数器捕捉瞬态限幅**：采集 DCGM 采样区间时长字段 `1422`（`SW_THERM_SLOWDOWN_NS`）、`1423`（`HW_THERM_SLOWDOWN_NS`）与 `1424`（`HW_POWER_BRAKE_SLOWDOWN_NS`）[[4]](https://docs.nvidia.com/datacenter/dcgm/latest/dcgm-api/dcgm-api-field-ids.html)；当 `1 min` 滑动占空比在 `1423`/`1424` 上 `> 0.1%`（`> 60 ms/min`）或在 `1422` 上连续 `5 min > 2.0%` 时告警，堵住 `15 s` 瞬时轮询 `88.0%` 的单点漏检漏洞。
- [ ] **5. 核心、HBM 显存与 `T.Limit` 三路温度联控**：通过 `nvidia-smi -q -d TEMPERATURE` 同时监控核心温度、`Memory Current Temp` 与 `GPU Current T.Limit Temp` [[1]](https://docs.nvidia.com/deploy/nvidia-smi/index.html)[[15]](https://www.usenix.org/system/files/nsdi24-hu.pdf)；`T.Limit <= 5 °C` 触发风道/冷板压差排查，`T.Limit <= 0 °C` 持续 `3 min` 排空节点。
- [ ] **6. 启用 DCGM 被动热与电源守护**：执行 `dcgmi health --set pmitnd --group <gid> --update-interval 30 --max-keep-age 600`（启动后需约 `60 s` 采样窗口），并在作业 Epilog 运行 `dcgmi health --check --group <gid>`，检出 `DCGM_FR_CLOCKS_EVENT_THERMAL`、`DCGM_FR_THERMAL_VIOLATIONS` 或 `DCGM_FR_POWER_UNREADABLE` 即自动隔离 [[5]](https://docs.nvidia.com/datacenter/dcgm/latest/learn/modules/health-monitoring.html)。
- [ ] **7. `0x88` 外部电源刹车固件与供电核查**：出现 `HW Power Brake Slowdown : Active` 且温度正常时，先查 BMC/HMC 电源事件日志，再核对主板 CPLD、iDRAC/BMC 与 BIOS 版本（如 Dell XE8640 升级 CPLD 至 `1.2.2`、iDRAC 至 `7.10.30`），修复后执行 AC 断电冷重启并以满载 `700 W` 压测验收 [[18]](https://www.dell.com/support/kbdoc/en-us/000220508/poweredge-xe8640)[[19]](https://pubs.lenovo.com/gb300-nvl72/GPU-PWBRAKE-THROTTLE-EVENT)。
- [ ] **8. `0x10 SyncBoost` 源头卡定位**：看到多卡报 `0x10` 或字段 `1421` 增长时，遍历同机全部 GPU 找出唯一报 `0x20`/`0x48`/`0x88` 或低 `enforced` 上限的源头卡，不误拆受牵制的健康同伴卡 [[1]](https://docs.nvidia.com/deploy/nvidia-smi/index.html)。
- [ ] **9. 主动能效封顶守住最低能耗下界 $`f^*`$**：主动调低 `-pl` 或 `-lgc` 前，用 `5 s` 在线探针测绘工况 [[8]](https://www.usenix.org/system/files/nsdi23-you.pdf)，落在 `60%`–`75%` 功率甜点区（如 A100 推理 `175 W`–`225 W`、Perlmutter A100 `200 W`、H100 `1500`–`1680 MHz`），不压过最低能耗点 $`f^*`$（如 Perlmutter `150 W` 致减速 `41%` 或 H100 `< 1080 MHz`）[[9]](https://arxiv.org/abs/2312.06902)[[11]](https://arxiv.org/abs/2402.18593)[[12]](https://www.osti.gov/servlets/purl/3403162)。
- [ ] **10. Prolog 固定锁频算子微基准筛查隐性慢卡**：每次大作业启动前锁频（如 `-lgc 1680,1680`）并行跑 `10 s` BF16 GEMM + HBM 微基准，剔除单机耗时超全作业中位数 `+2.0%` 的隐性慢节点，防范 BLOOM 式 `2.39%` 单卡减速拖慢全集群 [[17]](https://raw.githubusercontent.com/bigscience-workshop/bigscience/master/train/tr11-176B-ml/chronicles.md)。
- [ ] **11. 超配推理机柜配置双阈值与 `>= 5%` 迟滞死区**：采用主动锁频，按 POLCA 设 `T1 = 80%`（回落 `75%` 解封）与 `T2 = 89%`（回落 `84%` 解封）确保 `PowerBrake` 次数为 `0` [[10]](https://arxiv.org/abs/2308.12908)，并叠加 `>= 20 s` 最小保持窗口将突发期切换限制在每分钟 `<= 3` 次（对应 `180 s` 仿真 `9` 次切换）。
- [ ] **12. 高温日准入预留与大作业斜坡控制**：多排机柜 `T.Limit < 3 °C` 时启用 LUMI 式午间节点预留（如 `11:00`–`20:00` 暂停新批处理任务上机）保在跑同步大作业 [[16]](https://lumi-supercomputer.eu/lumi-service-status/lumi-service-notice-increased-queue-times/)；万卡作业启停或全局 Checkpoint 前启用板级功率平滑或分批斜坡，抑制十兆瓦级电网冲击 [[13]](https://arxiv.org/abs/2407.21783)。

## 延伸阅读

- 📎 [CTL-04｜控制论底座｜控制器振荡与稳定性：采样周期、PID 与积分饱和、抖动抑制与多控制器互扰](./04-oscillation-stability.md)：单阈值无死区引发极限环振荡与多层控制器时间尺度解耦的一般判据。
- 📎 [CTL-17｜算力与流量护栏｜功率封顶控制环：机柜与机房超额订阅、封顶时延与优先级降频](./17-power-capping-control.md)：上层配电树超额订阅比例、断路器时延预算与无状态服务优先级降频。
- 📎 [CTL-19｜算力与流量护栏｜训练作业控制：慢节点检测、Checkpoint 间隔的 Young/Daly 公式与自动重启预算](./19-training-job-control.md)：慢节点检出后的自动隔离替换、最优 Checkpoint 周期与重启预算。
- 📎 [SYS-20｜AI 系统｜异构调度与万卡节点 SRE：DRA/MIG、DCGM 遥测、Xid/ECC 自愈、降频与静默损坏](https://zyaochen.github.io/sre-system/20-gpu-cluster-sre/)：单机 GPU 硬件故障分类、显存纠错与静默计算错误排查。
- 📎 [OBS-18｜AI 遥测与成本｜万卡硬件与通信遥测：DCGM SM 有效利用率、毫秒级功率/PFC 微突发高频采样与训练慢节点（Straggler）定位](https://zyaochen.github.io/sre-observability/18-gpu-rdma-hardware-telemetry/)：毫秒级功率尖峰的奈奎斯特混叠盲区与硬件剖析计数器。
- 📎 [FAC-07｜制冷｜液冷：冷板与浸没、CDU 与二次侧回路、漏液检测与流量故障](https://zyaochen.github.io/sre-facility/07-liquid-cooling/)：冷板微通道压差、二次侧供液温度与热交换器边界。
- 📎 [FAC-17｜AI 设施｜GPU 机柜功率密度：从十几 kW 到 100 kW 以上的供配电与制冷改造](https://zyaochen.github.io/sre-facility/17-gpu-rack-power-density/)：高密度 GPU 机柜母线配电与同步训练功率冲击的物理设施改造。
- 📎 [FAC-18｜AI 设施｜GPU 机群硬件故障统计：公开训练报告中的中断来源、故障率与备机比例](https://zyaochen.github.io/sre-facility/18-gpu-fleet-hardware-failures/)：大规模 GPU 机群年化失效率与热备节点容量规划。

## 参考文献

[1] NVIDIA. NVIDIA System Management Interface (nvidia-smi) Documentation (2026) [https://docs.nvidia.com/deploy/nvidia-smi/index.html](https://docs.nvidia.com/deploy/nvidia-smi/index.html)

[2] NVIDIA. NVML API Reference Guide (R550): NvmlClocksEventReasons (2024) [https://docs.nvidia.com/deploy/archive/R550/nvml-api/group__nvmlClocksEventReasons.html](https://docs.nvidia.com/deploy/archive/R550/nvml-api/group__nvmlClocksEventReasons.html)

[3] NVIDIA. NVML API Reference Guide: Device Commands (nvmlDeviceSetPowerManagementLimit / nvmlDeviceSetGpuLockedClocks) (2026) [https://docs.nvidia.com/deploy/nvml-api/latest/api/group__nvmlDeviceCommands.html](https://docs.nvidia.com/deploy/nvml-api/latest/api/group__nvmlDeviceCommands.html)

[4] NVIDIA. DCGM API Reference: Field Identifiers (DCGM_FI_DEV_CLOCKS_EVENT_REASONS & Slowdown Counters) (2026) [https://docs.nvidia.com/datacenter/dcgm/latest/dcgm-api/dcgm-api-field-ids.html](https://docs.nvidia.com/datacenter/dcgm/latest/dcgm-api/dcgm-api-field-ids.html)

[5] NVIDIA. NVIDIA DCGM Documentation: Health Monitoring (2026) [https://docs.nvidia.com/datacenter/dcgm/latest/learn/modules/health-monitoring.html](https://docs.nvidia.com/datacenter/dcgm/latest/learn/modules/health-monitoring.html)

[6] NVIDIA. NVIDIA Health Validation Reference: GPU Checks (gpu_power_limit, gpu_performance_state, gpu_sensor_throttle) (2026) [https://docs.nvidia.com/health-validation/reference/checks/gpu](https://docs.nvidia.com/health-validation/reference/checks/gpu)

[7] NVIDIA. NVIDIA A100 Tensor Core GPU Datasheet (2021) [https://www.nvidia.com/content/dam/en-zz/Solutions/Data-Center/a100/pdf/nvidia-a100-datasheet-us-nvidia-1758950-r4-web.pdf](https://www.nvidia.com/content/dam/en-zz/Solutions/Data-Center/a100/pdf/nvidia-a100-datasheet-us-nvidia-1758950-r4-web.pdf)

[8] Jie You, Jae-Won Chung, Mosharaf Chowdhury. Zeus: Understanding and Optimizing GPU Energy Consumption of DNN Training (USENIX NSDI, 2023) [https://www.usenix.org/system/files/nsdi23-you.pdf](https://www.usenix.org/system/files/nsdi23-you.pdf)

[9] Jae-Won Chung, Yile Gu, Insu Jang, Luoxi Meng, Nikhil Bansal, Mosharaf Chowdhury. Reducing Energy Bloat in Large Model Training (Perseus, ACM SOSP / arXiv:2312.06902, 2024) [https://arxiv.org/abs/2312.06902](https://arxiv.org/abs/2312.06902)

[10] Pratyush Patel, Esha Choukse, Chaojie Zhang, Íñigo Goiri, Brijesh Warrier, Nithish Mahalingam, Ricardo Bianchini. Characterizing Power Management Opportunities for LLMs in the Cloud (ACM ASPLOS 2024, doi:10.1145/3620666.3651329；arXiv:2308.12908 预印本原题 POLCA: Power Oversubscription in LLM Cloud Providers) [https://arxiv.org/abs/2308.12908](https://arxiv.org/abs/2308.12908)

[11] Dan Zhao, Siddharth Samsi, Joseph McDonald, Baolin Li, David Bestor, Michael Jones, Devesh Tiwari, Vijay Gadepally. Sustainable Supercomputing for AI: GPU Power Capping at HPC Scale (ACM SoCC / arXiv:2402.18593, 2023) [https://arxiv.org/abs/2402.18593](https://arxiv.org/abs/2402.18593)

[12] Zhengji Zhao, Noel Keen, Oscar Antepara, Samuel Williams, Luca Bertagna, Naser Mahfouz, James B. White III, Leonid Oliker, Brian Austin, Nicholas J. Wright. Toward Energy-Efficient HPC: Insights from Power Profiling a Cloud-Resolving Earth System Model (IEEE IPDPS / DOE OSTI 3403162, 2026) [https://www.osti.gov/servlets/purl/3403162](https://www.osti.gov/servlets/purl/3403162)

[13] Aaron Grattafiori, Abhimanyu Dubey, et al. (Llama Team, AI at Meta). The Llama 3 Herd of Models (arXiv:2407.21783, 2024) [https://arxiv.org/abs/2407.21783](https://arxiv.org/abs/2407.21783)

[14] Adi Gangidi, KR Kishore, Jenya Lee. How Meta Trains Large Language Models at Scale (Engineering at Meta, 2024) [https://engineering.fb.com/2024/06/12/data-infrastructure/training-large-language-models-at-scale-meta/](https://engineering.fb.com/2024/06/12/data-infrastructure/training-large-language-models-at-scale-meta/)

[15] Qinghao Hu, Zhisheng Ye, Zerui Wang, Guoteng Wang, Meng Zhang, Qiaoling Chen, Peng Sun, Dahua Lin, Xiaolin Wang, Yingwei Luo, Yonggang Wen, Tianwei Zhang. Characterization of Large Language Model Development in the Datacenter (USENIX NSDI, 2024) [https://www.usenix.org/system/files/nsdi24-hu.pdf](https://www.usenix.org/system/files/nsdi24-hu.pdf)

[16] LUMI Supercomputer Operations. LUMI Service Notice: Increased Queue Times (23 July – 3 August 2025 Heat Wave) (2025) [https://lumi-supercomputer.eu/lumi-service-status/lumi-service-notice-increased-queue-times/](https://lumi-supercomputer.eu/lumi-service-status/lumi-service-notice-increased-queue-times/)

[17] BigScience Workshop (Stas Bekman et al.). BLOOM-176B Training Chronicles (tr11-176B-ml/chronicles.md) (2022) [https://raw.githubusercontent.com/bigscience-workshop/bigscience/master/train/tr11-176B-ml/chronicles.md](https://raw.githubusercontent.com/bigscience-workshop/bigscience/master/train/tr11-176B-ml/chronicles.md)

[18] Dell Technologies. PowerEdge: XE8640 with H100 - GPU Performance Issue (KB 000220508) (2025) [https://www.dell.com/support/kbdoc/en-us/000220508/poweredge-xe8640](https://www.dell.com/support/kbdoc/en-us/000220508/poweredge-xe8640)

[19] Lenovo Press. GB300-NVL72 Event Reference: GPU-PWBRAKE-THROTTLE-EVENT (PowerBrakeSlowdown Throttled State) (2026) [https://pubs.lenovo.com/gb300-nvl72/GPU-PWBRAKE-THROTTLE-EVENT](https://pubs.lenovo.com/gb300-nvl72/GPU-PWBRAKE-THROTTLE-EVENT)

---

上一篇：[CTL-17｜算力与流量护栏｜功率封顶控制环：机柜与机房超额订阅、封顶时延与优先级降频](./17-power-capping-control.md) · [目录](./README.md) · 下一篇：[CTL-19｜算力与流量护栏｜训练作业控制：慢节点检测、Checkpoint 间隔的 Young/Daly 公式与自动重启预算](./19-training-job-control.md)
