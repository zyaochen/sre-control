# CTL-04｜控制论底座｜控制器振荡与稳定性：采样周期、PID 与积分饱和、抖动抑制与多控制器互扰

> **一句话**：控制器来回摆，常见的原因有四个：增益配不上回路时延，执行器卡在限幅时积分项还在累加，开关式控制器没有记忆，几个各自稳定的控制器叠在同一个量上。时延决定振荡周期和增益上限，采样再快也越不过它；积分项要在执行器饱和时停下来；抑制抖动靠迟滞、退避和会衰减的惩罚值；多个控制器之间按时间尺度分开、按字段分属主，或者干脆互斥。
>
> 🎯 **这篇文档解决什么问题**：线上有四个反直觉现象。回路里有 30 s 时延时，把采样周期从 15 s 缩到 1 s，采样次数涨 15 倍，收敛只快了约 17%（示意算例）；下游依赖已经恢复，限流器还把流量压在下限 160 s，加了抗饱和的同一个控制器 22 s 就回到目标的 90%（示意算例）；一条 BGP 路由只撤销一次再重新通告，就可能被抑制长达一个小时；HPA 和 VPA 单独看都工作正常，放在一起却把副本数推到上限，两个各自稳定的控制器叠加以后没有平衡点。
>
> 使用方式：第 1 章从 CTL-01 的稳定界出发，讲振荡周期、过冲和采样周期；第 2 章讲 PID 三项各自的作用，重点是积分饱和与微分噪声；第 3 章讲开关式控制器的抖动和四类抑制手段；第 4 章讲多个控制器作用在同一对象上时怎样互扰、怎样分开；第 5 章读两起公开事故和一个示意场景。值班排障可直接翻到第 6 章。文中公开资料核对于 2026 年 12 月。

## 导读 · 先给结论

- **时延同时决定振荡周期和增益上限**：[CTL-01](./01-feedback-loop-anatomy.md) 的离散模型里，时延 2 拍时增益上限是 0.618。增益恰好落在上限时，系统以 $`2(2d+1)`$ 拍为周期等幅振荡，时延 2 拍就是 10 拍；增益低于上限时周期略长，0.4 时约 11.7 拍。增益从 0.2 加到 0.6，阶跃响应的过冲从 4% 升到 104%。Åström 和 Murray 给出的经验同样是增益越大稳态误差越小、系统也越容易振荡[[1]](https://www.cds.caltech.edu/~murray/books/AM08/pdf/am08-pid_28Sep12.pdf)。
- **采样周期缩短，越不过以秒计的时延**：回路里有 30 s 固定时延时，采样周期从 15 s 缩到 1 s，每小时采样从 240 次涨到 3,600 次，收敛时间常数只从 75.4 s 降到 62.8 s，下限约 61.8 s。要让回路更快，先缩短时延。
- **积分饱和让控制器在恢复后继续错下去**：执行器到了限幅，反馈回路就断开了，积分项却还在累加[[1]](https://www.cds.caltech.edu/~murray/books/AM08/pdf/am08-pid_28Sep12.pdf)。示意算例里下游中断 10 分钟，没有抗饱和的限流器在恢复后又在下限停了 160 s，加条件积分后 22 s 就回到目标的 90%。两个生产中的 PID 实现，Spark Streaming 的反压估计器和 Linux 的 power allocator 温控，微分项默认都是 0[[2]](https://github.com/apache/spark/blob/master/streaming/src/main/scala/org/apache/spark/streaming/StreamingConf.scala)[[3]](https://docs.kernel.org/driver-api/thermal/power_allocator.html)。
- **抑制抖动靠记忆**：Envoy 每次摘除的时长按连续被摘次数线性增长，30 s 起、300 s 封顶[[4]](https://www.envoyproxy.io/docs/envoy/latest/api-v3/config/cluster/v3/outlier_detection.proto)；示意算例里，一台只在接流量时出错的实例，固定间隔接回时每小时被摘除 360 次，线性退避后降到 17 次。记忆也会伤人：BGP 路由抖动抑制配合路径探索，可能让只撤销过一次的路由被抑制长达一个小时[[5]](https://conferences.sigcomm.org/sigcomm/2002/papers/routedampening.pdf)；RFC 7196 建议希望抑制仍较积极的运营商把抑制阈值从 Cisco 默认的 2,000 提高到不低于 6,000、保守的运营商不低于 12,000，测量中阈值 6,000 比 2,000 被抑制的前缀少 90%[[6]](https://www.rfc-editor.org/rfc/rfc7196)。
- **多个控制器作用在同一个量上，增益相加、目标打架**：VPA 文档写明，目前不要和基于同一个 CPU 或内存指标的 HPA 一起用[[7]](https://github.com/kubernetes/autoscaler/blob/master/vertical-pod-autoscaler/docs/known-limitations.md)；KEDA 拒绝让第二个自动扩缩器接管已被扩缩的工作负载[[8]](https://keda.sh/docs/latest/concepts/admission-webhooks/)。Grafana Labs 2019 年的一次 26 分钟故障里，副本补齐和优先级抢占首尾相接，逐个挤掉了生产集群的全部 Ingester[[9]](https://grafana.com/blog/2019/07/24/how-a-production-outage-was-caused-using-kubernetes-pod-priorities/)。

本篇在全书四个维度里的位置：增益与稳定是主线，第 1、2 章讲增益和积分项怎样让回路过冲、振荡或卡住；信号与时延决定振荡周期和采样周期的上限，第 1 章展开；执行与爆炸半径对应限幅与饱和，第 2 章讲执行器卡在限幅时控制器内部发生了什么；护栏与回退对应第 3 章的退避、冷却和惩罚衰减，以及第 4 章的单一属主和互斥。回路要素、死区与迟滞的定义见 [CTL-01](./01-feedback-loop-anatomy.md)，非线性被控对象的增益随利用率变化见 [CTL-02](./02-queueing-for-controllers.md)，亚稳态里的正反馈回路见 [CTL-03](./03-metastable-failures.md)。

![振荡有四个来源，各有一组对应的抑制手段](assets/04-oscillation-stability/fig-01.svg)

| 章节 | 回答的线上问题 | 核心机制 | 首选工具 |
|---|---|---|---|
| 第 1 章 · 时延、增益与采样周期 | 为什么副本数按固定周期来回摆，采样加快为什么没用 | 临界周期 $`2(2d+1)`$、过冲与稳定时间、采样周期与时延 | `calc/04.py`、HPA 事件与期望副本数曲线 |
| 第 2 章 · PID 与积分饱和 | 依赖恢复后控制器为什么还卡在下限，微分项该不该开 | 比例、积分、微分三项；执行器饱和；条件积分与反算跟踪 | 控制器内部变量、HPA `ScalingLimited` 条件 |
| 第 3 章 · 抖动抑制 | 健康检查、路由、重启为什么来回翻，怎样让它慢下来 | 开关控制的极限环；退避、惩罚衰减、冷却、抖动检测 | Envoy 摘除统计、FRR `dampening` 命令、Pod 重启次数 |
| 第 4 章 · 多控制器互扰 | 两个正常的控制器放在一起为什么出事 | 增益相加、目标冲突；时间尺度分离、单一属主、互斥 | `managedFields`、VPA `updateMode`、KEDA 准入校验 |
| 第 5 章 · 公开事故 | 真实事故里控制器是怎样互相放大的 | 副本补齐与抢占、选举平票与自动切主 | 官方复盘原文 |
| 第 6 章 · Runbook | 值班时怎么判断是哪一种振荡 | 12 条检查项 | 命令与阈值 |

## 第 1 章 · 时延定周期，增益定过冲，采样周期越不过时延

回路振荡时，周期本身就是线索：它主要由回路时延决定。这一章在 CTL-01 的离散模型上补三件事：振荡周期、增益与过冲、采样周期能否弥补时延。

### 1.1 临界周期：振荡周期是 $`2(2d+1)`$ 拍

[CTL-01](./01-feedback-loop-anatomy.md) 用一行差分方程描述带时延的比例控制：

$$e_{k+1} = e_k - K\, e_{k-d}$$

并给出稳定条件 $`K < 2\sin\frac{\pi}{2(2d+1)}`$。这里不重推这个界，只看边界上发生了什么。增益恰好等于上限时，特征方程 $`z^{d+1} - z^{d} + K = 0`$ 有一对根落在单位圆上，写成 $`z = e^{i\omega}`$。模长条件 $`|z-1| = K`$ 给出 $`2\sin(\omega/2) = K`$；相位条件 $`d\omega + \pi/2 + \omega/2 = \pi`$ 给出

$$\omega = \frac{\pi}{2d+1}, \qquad T_c = \frac{2\pi}{\omega} = 2(2d+1)$$

$`T_c`$ 是以控制周期计的临界振荡周期。`calc/04.py` 把增益设在上限、用差分方程直接仿真，数过零点的间隔，时延 1 拍和 2 拍分别得到 6.00 拍和 10.00 拍，与公式一致：

| 时延 $`d`$（拍） | 0 | 1 | 2 | 4 |
|---|---|---|---|---|
| 增益上限 | 2.000 | 1.000 | 0.618 | 0.347 |
| 临界周期（拍） | 2 | 6 | 10 | 18 |

CTL-01 第 2.3 节那个比值规则，副本数按 10、20、40、40、20、10 循环、周期 6 拍，正好是 $`d = 1`$、增益落在上限 1.000 上的情形。增益低于上限时振荡会衰减，周期略长一些。时延 2 拍时求主导根：增益 0.6 时周期 10.1 拍，0.5 时 10.7 拍，0.4 时 11.7 拍，0.3 时 13.6 拍。

这给了值班一个反推时延的办法。HPA 默认每 15 s 同步一次[[10]](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/)，期望副本数若以约 150 s 为周期来回摆，就是 10 个同步周期，对应 $`d \approx 2`$，回路里约有 30 s 时延没被控制器考虑进去。增益低于上限时周期更长，这样估出的时延偏大；增益高于上限、靠限幅维持振荡时周期反而略短（时延 2 拍、增益 1 时约 8.9 拍），估出的时延偏小。所以这只是量级估计，要去和指标采集、Pod 启动、就绪探针的实测时延对照。

经典整定方法也建立在这两个量上。Ziegler–Nichols 频率响应法先把比例增益加到等幅振荡，记下临界增益 $`k_c`$ 和临界周期 $`T_c`$：P 控制取 $`0.5k_c`$，PI 控制取 $`0.4k_c`$、积分时间 $`0.8T_c`$[[1]](https://www.cds.caltech.edu/~murray/books/AM08/pdf/am08-pid_28Sep12.pdf)。代入时延 2 拍的模型，P 控制取 0.309，PI 取 0.247、积分时间 8 拍。书中按这个规则整定的一个 PI 例子，稳定裕度只有 0.31，作者的评价是相当小。生产系统上把增益加到等幅振荡代价太大，用 $`2(2d+1)`$ 从已知时延反算更实际。

### 1.2 增益与过冲：最快的不是最大的

把扰动换成设定值的阶跃，看被控量怎样追上去：$`y_{k+1} = y_k + K(r - y_{k-d})`$，$`r`$ 在第 0 拍从 0 变成 1。以下为示意模型，数字为算例。

![时延 2 拍时增益从 0.2 加到 0.6，过冲从 4% 升到 104%](assets/04-oscillation-stability/fig-02.svg)

时延 2 拍时，不同增益的过冲和进入 ±5% 带所需的拍数：

| 增益 $`K`$ | 0.1 | 0.2 | 0.3 | 0.4 | 0.5 | 0.6 |
|---|---|---|---|---|---|---|
| 过冲 | 0.0% | 4.0% | 26.0% | 52.0% | 75.0% | 104.0% |
| 稳定时间（拍） | 22 | 6 | 15 | 24 | 49 | 358 |

增益 0.1 时没有过冲，但要 22 拍才进入 ±5%；0.2 时只过冲 4.0%，6 拍就稳定，是这组里最快的；再往上，每一步都冲得更高、稳定得更慢，0.6 已经贴着 0.618 的上限，过冲 104.0%，图里峰值 2.04，要 358 拍才稳定。0.4 时峰值 1.52，按 1.1 节的主导根，振荡周期约 11.7 拍。

对扩缩控制器，过冲 52% 意味着需要 20 个副本时先扩到约 30 个，再缩回 15 个左右，来回几轮。在这个模型里，增益取上限的三分之一左右收敛最快，越接近上限越慢。Åström 和 Murray 用纯比例控制的例子说明了另一面：增益 1、2、5 时稳态误差分别是 0.5、0.33、0.17，误差随增益减小，系统也变得更容易振荡[[1]](https://www.cds.caltech.edu/~murray/books/AM08/pdf/am08-pid_28Sep12.pdf)。比例增益要在稳态误差和过冲之间取舍，消除稳态误差的工作交给积分项，见第 2 章。

还有一层要注意：被控对象自己的增益也会变。[CTL-02](./02-queueing-for-controllers.md) 第 2 章算过，排队系统在利用率拐点附近，同样一步动作的效果相差约 100 倍。增益上限是对回路总增益而言的，控制器增益乘上被控对象在最坏工作点的增益，才是要和 0.618 这类上限比较的数。

### 1.3 采样周期：时延以秒计，采样再快也追不回

直觉上，控制器采样越勤、反应越快。时延以秒计、而且固定时，结论不同。设回路里有 30 s 固定时延（示意），采样周期为 $`T`$，以拍计的时延就是 $`d = \lceil 30/T \rceil`$。每个采样周期取稳定上限一半的增益（留 2 倍裕度），时间常数按特征方程主导根的模长换算成秒：$`\tau = -T/\ln|z|`$。

![采样周期从 15 秒缩到 1 秒，收敛只快了约 17%](assets/04-oscillation-stability/fig-03.svg)

| 采样周期 | 时延（拍） | 增益上限 | 时间常数 | 每小时采样 |
|---|---|---|---|---|
| 60 s | 1 | 1.0000 | 173.1 s | 60 |
| 30 s | 1 | 1.0000 | 86.6 s | 120 |
| 15 s | 2 | 0.6180 | 75.4 s | 240 |
| 5 s | 6 | 0.2411 | 66.7 s | 720 |
| 1 s | 30 | 0.0515 | 62.8 s | 3,600 |

采样周期从 60 s 缩到 30 s，时间常数减半，这时采样周期是主要矛盾。从 15 s 缩到 1 s，采样次数翻了 15 倍，时间常数只从 75.4 s 降到 62.8 s，快了约 17%。原因在增益上限：$`K_{\max} \approx \pi/(2d+1)`$，采样越快，$`d`$ 越大，每拍允许的增益越小，两者相乘以后，每秒能纠正的偏差趋近一个由时延决定的常数。$`T \to 0`$ 时，回路趋近连续时间模型 $`\dot e(t) = -k\,e(t-D)`$、$`kD = \pi/4`$，数值求主导根，30 s 时延对应的时间常数约 61.8 s。

可以直接用的规则是：采样周期缩到时延的一半左右以后，再缩短几乎不再提速，只增加采样成本和测量噪声。CTL-01 估算的 HPA 扩容链路最坏约 115 s，大头在 Pod 调度、启动和就绪，压缩这些时延比加快 15 s 的同步有效得多。窗口越短读数越吵，死区要相应放宽，对微分项的影响见 2.4 节。

## 第 2 章 · PID：比例给速度，积分消稳态误差，饱和时积分会把回路带偏

运维里的控制器大多不叫 PID，拆开看多是比例项和积分项的组合。这一章的重点是积分项在执行器饱和时的行为。

### 2.1 三项各管什么，生产实现怎么取舍

理想 PID 控制器的输出是三项之和：$`u = k_p e + k_i \int e\,dt + k_d\,\frac{de}{dt}`$。比例项按当前偏差动作，给出响应速度；积分项按偏差的累积动作，只要偏差不为零它就一直增长，所以能把稳态误差压到零；微分项按偏差的变化率动作，相当于根据趋势提前纠正。Åström 和 Murray 引用的一项调查覆盖了炼化、化工和造纸行业一万一千多个控制器，97% 的调节回路用的是 PID；书里同时指出，大多数 PID 控制器并不用微分项，严格说只能算 PI 控制器[[1]](https://www.cds.caltech.edu/~murray/books/AM08/pdf/am08-pid_28Sep12.pdf)。

运维软件里能找到写明是 PID 的实现，看它们的默认值很有启发：

| 实现 | 被控量与执行器 | 默认参数与取舍 | 来源 |
|---|---|---|---|
| Spark Streaming 反压 `PIDRateEstimator` | 按处理速率估计下一批的接收速率 | 1.5.0 引入，反压默认关闭；比例 1.0、积分 0.2、微分 0.0，速率下限 `minRate` 100 | [[2]](https://github.com/apache/spark/blob/master/streaming/src/main/scala/org/apache/spark/streaming/StreamingConf.scala) |
| Linux 温控 power allocator | 按温度偏差分配功率预算 | 过温和欠温用两个比例系数 `k_po`、`k_pu`；`k_i` 通常取 1 或 2；`k_d` 建议保持默认 0 | [[3]](https://docs.kernel.org/driver-api/thermal/power_allocator.html) |
| Kubernetes HPA | 按指标比值算副本数 | 接近一步到位的比例规则，加死区 0.1 和缩容 300 s 稳定窗口，没有积分项 | [[10]](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/) |

Spark 源码注释对三个参数的说明可以直接当作经验：比例项给出大部分纠正，过大会冲过设定值，过小则反应迟钝；积分项加快向目标移动，但过大也会过冲；微分项不常用，因为它影响系统的稳定性[[11]](https://github.com/apache/spark/blob/master/streaming/src/main/scala/org/apache/spark/streaming/scheduler/rate/PIDRateEstimator.scala)。Linux power allocator 把比例系数按方向拆开，温度高于目标时用 `k_po`，低于目标时用 `k_pu`[[3]](https://docs.kernel.org/driver-api/thermal/power_allocator.html)，这和 CTL-01 第 3.2 节讲的加减用不同增益是同一个思路。

### 2.2 积分饱和：执行器到了限幅，积分还在累加

每个执行器都有限幅：副本数有 `minReplicas` 和 `maxReplicas`，限流值有下限，并发上限有上下界，功率封顶有最低频率。Åström 和 Murray 在《Feedback Systems》第 10.4 节对积分饱和（integrator windup）的描述是：控制量达到执行器的极限时，反馈回路就断了，系统以开环方式运行，只要执行器停在极限上，它就和被控量的变化无关；偏差通常不为零，积分项于是持续累积，偏差反向以后，积分项和控制器输出要很久才能回到不饱和的范围，结果是很大的瞬态[[1]](https://www.cds.caltech.edu/~murray/books/AM08/pdf/am08-pid_28Sep12.pdf)。

以下为按机制构造的示意场景，数字为算例。一个 PI 限流器调节放行速率，把下游的利用率控制在 80%：$`k_p = 200`$、$`k_i = 100`$（单位 req/s），每秒更新一次，放行速率下限 100 req/s。下游平时的处理能力是 1,000 req/s，稳态放行 800 req/s。第 60 s 起，下游因为一次依赖故障，处理能力降到 50 req/s，持续 10 分钟，到第 660 s 恢复。

![没有抗饱和，依赖恢复后限流器在下限多停 160 秒](assets/04-oscillation-stability/fig-04.svg)

故障开始后，利用率读数顶到 100%，偏差是 −0.2，放行速率在 33 s 后降到下限 100 req/s。此后执行器停在下限，回路断开。没有抗饱和的版本仍然每秒把 −0.2 乘以 $`k_i`$ 加进积分项，故障结束时积分项累积到 −11,200。依赖恢复后，利用率读数只有 0.1，偏差变成 +0.7，积分项要一点点爬回来：放行速率在下限又停了 160 s，184 s 后利用率才回到目标的 90%，即 72%。这 160 s 里下游空着，客户端的请求被限流器拒掉。

加了抗饱和的两个版本，恢复后 22 s 就回到 72%。差别全在饱和期间积分项有没有继续累积。一个粗略的估计：饱和期间积了多少，恢复后就要按反方向的偏差速率还回去，

$$t_{\text{unwind}} \approx T_{\text{sat}} \cdot \frac{|e_{\text{sat}}|}{e_{\text{after}}}$$

这里饱和了 567 s，饱和期间偏差 0.2，恢复后偏差 0.7，估计值 162 s，与仿真的 160 s 接近。式子说明两件事：饱和时间越长，恢复后卡得越久；饱和期间的偏差越大，卡得也越久。按这个式子，下游中断一小时，同样的控制器在恢复后要卡约 17 分钟。

### 2.3 三种抗饱和做法

- **条件积分（clamping）**：执行器已经饱和、且偏差还在把它往外推时，暂停积分。示意算例里的条件积分版本就是这样，积分项在故障期间停在 120 附近。Linux power allocator 的 `integral_cutoff` 是条件积分的一个变体：只有温度偏差低于这个值时才把偏差累加进积分项，文档说通常设为 0[[3]](https://docs.kernel.org/driver-api/thermal/power_allocator.html)。
- **反算跟踪（back-calculation）**：用执行器实际输出与控制器计算输出之差，通过一个增益 $`k_t`$ 反馈到积分器，执行器饱和时把积分项快速拉回到让输出正好等于限幅的位置。Åström 和 Murray 的建议是把 $`k_t`$ 取为 $`1/T_i`$ 的一个比例，$`k_t`$ 太大时测量噪声会造成不必要的重置[[1]](https://www.cds.caltech.edu/~murray/books/AM08/pdf/am08-pid_28Sep12.pdf)。示意算例的跟踪版本用 $`k_t = 0.5`$，恢复用时与条件积分相同。
- **让积分量自带上界**：Spark 的估计器不在控制器里累加偏差，它用调度延迟乘以处理速率、再除以批间隔，当作历史误差，也就是积分项；算出的新速率再经 `minRate` 下限截断[[11]](https://github.com/apache/spark/blob/master/streaming/src/main/scala/org/apache/spark/streaming/scheduler/rate/PIDRateEstimator.scala)。按本文的理解，积压本身就是被控对象对过去偏差的积分，积压清空，积分项随之归零，不会在控制器内部饱和。

在 Kubernetes 上看不到 HPA 的内部变量，但能看到它是否卡在限幅上。HPA 的 `ScalingLimited` 条件表示期望副本数被最大值或最小值截断了，文档提示这时可能需要调整上下限[[12]](https://kubernetes.io/docs/tasks/run-application/horizontal-pod-autoscale-walkthrough/)。自研控制器建议把积分项本身作为指标导出，饱和超过几个控制周期就告警，因为这段时间里控制器在开环运行。

### 2.4 微分项：放大噪声，生产里多数关掉

微分项对高频信号的增益很高，高频测量噪声会让控制量大幅波动[[1]](https://www.cds.caltech.edu/~murray/books/AM08/pdf/am08-pid_28Sep12.pdf)。在离散实现里很容易算出放大了多少：用 $`(e_k - e_{k-1})/T`$ 近似导数，若每次测量带独立噪声、标准差 $`\sigma`$，差分的标准差是 $`\sqrt{2}\,\sigma/T`$。把微分增益写成 $`k_d = k_p T_d`$，微分项噪声与比例项噪声之比就是

$$\frac{\sqrt{2}\, T_d}{T}$$

以下为示意参数：$`T_d = 60`$ s，采样周期 15 s 时，微分项的噪声是比例项的 5.66 倍；采样周期缩到 5 s，变成 16.97 倍。1.3 节说采样加快对时延无效，这里又多了一个代价：采样越快，微分项越吵。

Åström 和 Murray 的处理办法是给微分项加一阶低通滤波，滤波时间取 $`T_f = (k_d/k_p)/N`$，$`N`$ 在 2 到 20 之间，这样高频增益被限制在 $`k_p N`$[[1]](https://www.cds.caltech.edu/~murray/books/AM08/pdf/am08-pid_28Sep12.pdf)。生产实现的选择更直接：Spark 默认微分系数 0.0，Linux power allocator 建议 `k_d` 保持默认 0[[2]](https://github.com/apache/spark/blob/master/streaming/src/main/scala/org/apache/spark/streaming/StreamingConf.scala)[[3]](https://docs.kernel.org/driver-api/thermal/power_allocator.html)。运维信号（请求速率、利用率）的噪声通常比工业传感器大，想利用趋势时，按预测去做提前量更稳妥，见 [CTL-10](./10-predictive-scaling-headroom.md)。

## 第 3 章 · 抖动：开关式控制器的极限环，以及怎样让它慢下来

flapping 是开关式控制器的振荡。健康检查、异常摘除、路由通告、重启策略都只有两三个状态，没有比例可调，它们在门槛附近来回翻的样子，就是控制理论里的极限环。

### 3.1 开关控制加时延，通常形成极限环

开关控制总是用最大的纠正动作，[CTL-01](./01-feedback-loop-anatomy.md) 第 3.1 节引过 Åström 和 Murray 的判断：它通常会让被控变量振荡。同一本书讲继电器反馈整定时，正是利用了这个性质：把继电器接进回路，过程输出会以临界周期稳定振荡，再自动调小继电器幅度，让振荡保持在足够小的范围里[[1]](https://www.cds.caltech.edu/~murray/books/AM08/pdf/am08-pid_28Sep12.pdf)。在运维里，这种振荡没人想要。

最常见的形态是负载相关的健康判定。以下为按机制构造的示意场景，数字为算例。一台实例磁盘性能退化，单独看它能通过健康检查；一旦按正常份额接流量，它就开始出错。于是它被摘除，摘除后恢复正常，又被接回，接回后再出错。设接回后 6 s 内就会累积到被摘除的条件：

![固定间隔接回每小时摘除 360 次，线性退避压到 17 次](assets/04-oscillation-stability/fig-05.svg)

- 固定间隔接回：摘除后连续 2 次检查成功、即 4 s 后接回（HAProxy 默认 `rise` 2 次、检查间隔 2000 ms，见 CTL-01），一个循环 10 s，一小时摘除 360 次，这台实例有 2,160 s 带病接流量，占 60.0%。
- Envoy 的线性退避：被摘除的时长等于 `base_ejection_time`（默认 30 s）乘以连续被摘的次数，封顶 `max_ejection_time`（默认 300 s）[[4]](https://www.envoyproxy.io/docs/envoy/latest/api-v3/config/cluster/v3/outlier_detection.proto)。前 10 次摘除分别是 30、60……300 s，合计 1,650 s，一小时只摘除 17 次，带病接流量 102 s，占 2.8%。
- 翻倍退避（30 s 起、300 s 封顶，作对比）：一小时 15 次，占 2.5%。

这个算例假设实例每次接回后都在一个检查间隔内再次被摘，Envoy 的乘数没有机会递减；实际上主机恢复健康后，乘数会随时间递减[[13]](https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/outlier)，偶发出错的实例很快就能以短时长重新参与。退避的代价是容量：被摘除期间这台实例不接流量，所以退避要和最大摘除比例配合，Envoy 的 `max_ejection_percent` 默认 10%[[4]](https://www.envoyproxy.io/docs/envoy/latest/api-v3/config/cluster/v3/outlier_detection.proto)，摘除动态的完整讨论见 [CTL-08](./08-circuit-breaker-outlier.md)。

### 3.2 会衰减的记忆：BGP 路由抖动抑制

退避记住的是连续失败的次数。RFC 2439 定义的路由抖动抑制换了一种记忆方式：每条路由维护一个表示不稳定程度的惩罚值，每次撤销都增加，路由稳定时按半衰期指数衰减；惩罚值超过抑制阈值时路由被抑制，衰减到重用阈值以下才重新使用；另有一个最长抑制时间，不论此前多不稳定，抑制都不会超过它[[14]](https://www.rfc-editor.org/rfc/rfc2439)。两个阈值构成迟滞带，半衰期让记忆逐渐淡去。

RFC 7196 列出了两家厂商的默认参数：每次撤销加 1,000，抑制阈值 Cisco 2,000、Juniper 3,000，半衰期 15 min，重用阈值 750，最长抑制 60 min[[6]](https://www.rfc-editor.org/rfc/rfc7196)。按 Cisco 的值算一个例子，一条路由每分钟撤销一次：

![1 分钟一次撤销，第 3 次越过 2,000，第 31 分钟才恢复](assets/04-oscillation-stability/fig-06.svg)

第 2 次撤销后惩罚值是 1,955，因为第一次的 1,000 已经衰减了一分钟，还没有越过 2,000；第 3 次撤销后到 2,867，路由被抑制。之后惩罚值按半衰期下降，第 10 分钟已经低于 2,000，第 30 分钟还有 786，路由一直处于抑制状态，要等到衰减至 750 以下，即第 3 次撤销后 29.0 min、第 31 分钟才恢复。这就是迟滞：进入抑制看 2,000，退出看 750。从 2,000 衰减到 750 要 21.2 min，从 6,000 要 45.0 min。最长抑制时间也是由惩罚值的上限保证的：750 乘以 $`2^{60/15}`$ 等于 12,000，惩罚值封顶在这里，衰减到 750 正好 60 min。

这套设计的问题出在它记录的事件并不独立。Mao 等人在 SIGCOMM 2002 上指出，一条只撤销一次再重新通告的路由，在当时 RIPE 推荐的抑制参数下可能被抑制长达一个小时[[5]](https://conferences.sigcomm.org/sigcomm/2002/papers/routedampening.pdf)。原因是 BGP 的路径探索：一次撤销会让其他路由器依次尝试一串备选路径，才最终判定目的地不可达，这些探索产生的二次抖动累加起来越过了抑制阈值；仿真里，单次撤销加重新通告在足够大的全连接拓扑上让收敛时间达到 60 分钟，而关闭抑制时不到 30 s[[5]](https://conferences.sigcomm.org/sigcomm/2002/papers/routedampening.pdf)。用本书的语言说，抑制控制器的传感器把另一个控制器（BGP 路径选择）的过渡过程当成了被控对象的不稳定。

后果是很多运营商关掉了路由抖动抑制。RFC 7196 基于测量重新给出建议：测量中 3% 的前缀产生了 36% 的 BGP 消息，只有这些频繁抖动的前缀值得抑制；抑制阈值取 6,000 时，BGP 更新量比不开抑制少 19%，被抑制的前缀比阈值 2,000 时少 90%；RFC 建议希望抑制仍较积极的运营商把抑制阈值设为不低于 6,000、保守的运营商不低于 12,000，路由器内部的惩罚值上限至少提高到 50,000[[6]](https://www.rfc-editor.org/rfc/rfc7196)。按每分钟一次撤销算，越过 2,000 要 3 次，越过 6,000 要 7 次，正常收敛过程产生的几次抖动就不会触发抑制。数据中心内部的 BGP 一般直接关闭抖动抑制，见 [NET-07](https://zyaochen.github.io/sre-network/07-dc-bgp-bfd/)。

### 3.3 冷却、稳定窗口、退避与抖动检测

不同系统抑制抖动的手段，可以按它记住什么、多久忘掉来对照：

| 机制 | 抑制什么 | 默认值 | 何时忘掉 | 来源 |
|---|---|---|---|---|
| HPA 缩容稳定窗口 | 副本数来回缩扩 | 缩容 300 s，扩容 0 s | 窗口滑过 | [[10]](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/) |
| EC2 Auto Scaling 冷却 | 上一次扩缩的效果显现之前再次扩缩 | 300 s | 冷却结束 | [[15]](https://docs.aws.amazon.com/autoscaling/ec2/userguide/ec2-auto-scaling-scaling-cooldowns.html) |
| Cluster Autoscaler | 刚扩出的节点被缩掉 | 扩容后 10 min 内不评估缩容；节点闲置满 10 min 才可缩 | 计时满 | [[16]](https://github.com/kubernetes/autoscaler/blob/master/cluster-autoscaler/FAQ.md) |
| kubelet 重启退避 | 崩溃容器反复重启 | 10 s 起翻倍，300 s 封顶 | 连续运行 10 min 后重置 | [[17]](https://kubernetes.io/docs/concepts/workloads/pods/pod-lifecycle/) |
| Envoy 异常摘除 | 坏主机反复接回 | 30 s 乘以连续被摘次数，300 s 封顶 | 主机恢复后乘数递减 | [[4]](https://www.envoyproxy.io/docs/envoy/latest/api-v3/config/cluster/v3/outlier_detection.proto) |
| BGP 路由抖动抑制 | 路由反复撤销与通告 | 撤销加 1,000，阈值 2,000/750，半衰期 15 min | 指数衰减 | [[6]](https://www.rfc-editor.org/rfc/rfc7196) |
| Icinga 2 抖动检测 | 告警通知反复发送 | 最近 20 次结果加权，进入 30%，退出 25% | 新结果挤出旧结果 | [[18]](https://icinga.com/docs/icinga-2/latest/doc/08-advanced-topics/) |

几条值得展开的细节：

- EC2 Auto Scaling 文档写明冷却期的用意，是避免在上一次扩缩的效果显现之前再启动或终止实例；同一页也建议改用目标跟踪或步进伸缩，它们在扩容期间用实例预热代替冷却，预热完成前阻止缩容[[15]](https://docs.aws.amazon.com/autoscaling/ec2/userguide/ec2-auto-scaling-scaling-cooldowns.html)。冷却只看时间、不看指标，适合效果显现时间稳定的执行器。
- kubelet 的重启退避是 10 s、20 s、40 s……封顶 300 s，容器无故障运行 10 min 后重置[[17]](https://kubernetes.io/docs/concepts/workloads/pods/pod-lifecycle/)。对一个启动即崩溃的容器，第一个小时重启 15 次。Kubernetes v1.33 起有 alpha 特性门控 `ReduceDefaultCrashLoopBackOffDecay`，开启后从 1 s 起、封顶 60 s[[17]](https://kubernetes.io/docs/concepts/workloads/pods/pod-lifecycle/)，第一个小时重启 64 次。退避越短，恢复越快，对节点和镜像仓库的压力也越大。
- Icinga 2 的抖动检测是一个元控制器：保存最近 20 次检查的状态变化，最近的一次权重 1.15、最早的 0.8，加权后除以 20 得到抖动百分比；超过 30% 判为抖动，低于 25% 才解除，期间只发一条抖动通知，压住其他通知[[18]](https://icinga.com/docs/icinga-2/latest/doc/08-advanced-topics/)。它不改变被监控对象，只改变告警系统的行为。

### 3.4 抑制时长的上下界，以及去同步

抑制时长有上下两个界。下界是抖动本身的周期，短于一个振荡周期的抑制只是把相位挪了一下，1.1 节的临界周期和 CTL-01 第 4.3 节的驻留时间都可以用来定它。上界是能接受的反应迟钝：路由抑制 60 min、重启退避 300 s，意味着真恢复了也要等这么久。在两者之间，衰减式的记忆（半衰期、递减乘数、运行满 10 min 重置）比固定冷却更好，偶发事件很快被原谅，持续抖动越罚越重。

抖动还有一个来源：许多相同的控制器同时动作。所有代理在同一时刻把一台主机接回，所有客户端在同一时刻重连，都会把一次小扰动放大成同步的冲击。Envoy 为此提供了 `max_ejection_time_jitter`，文档的说法是给摘除时长加上随机量，避免所有代理同时重连到一台主机造成惊群，默认 0 s[[4]](https://www.envoyproxy.io/docs/envoy/latest/api-v3/config/cluster/v3/outlier_detection.proto)。Raft 的选举是更典型的例子：选举超时从一个固定区间里随机取值（例如 150–300 ms），让多数情况下只有一台服务器先超时；论文的测试里，完全不加随机时，因为反复平票，选出领导者总是要 10 s 以上，只加 5 ms 随机量，停机时间中位数就降到 287 ms[[19]](https://www.usenix.org/system/files/conference/atc14/atc14-paper-ongaro.pdf)。etcd 3.5 默认开启 Pre-Vote，用来防止被分区出去的节点重新加入时扰乱集群[[20]](https://etcd.io/docs/v3.5/op-guide/configuration/)，这同样是给选举这个控制器加的抑制手段。

## 第 4 章 · 多控制器互扰：增益相加、目标打架，以及三种分开的办法

单个控制器各自整定得再好，放在同一个对象上也可能出事。互扰有两种基本形态：两个控制器追同一个目标，增益相加；两个控制器追不同的目标，谁也停不下来。

### 4.1 同一个量上，两个控制器的增益相加

以下为示意模型，数字为算例。回到 CTL-01 的差分方程，时延 2 拍，增益上限 0.618。一个控制器用增益 0.4，稳定，振荡衰减；第二个控制器盯同一个偏差、也用 0.4，单独看同样稳定。两者同时动作时，回路看到的总增益是 0.8，超过上限：

![两个控制器各用增益 0.4，叠加后越过 0.618 的上限](assets/04-oscillation-stability/fig-07.svg)

两个同频控制器叠加后，偏差越摆越大，第 30 拍到了 7.88。把第二个控制器改成每 10 拍才动作一次，单次增益仍是 0.4，平均到每拍只有 0.04，回路又回到稳定，偏差和单个控制器时几乎重合。时间尺度拉开 10 倍以后，快的控制器在慢的控制器两次动作之间已经把偏差处理完，慢的控制器每次看到的都是接近稳态的读数。

第二种形态更隐蔽。两个积分控制器作用在同一个量上，设定值不同，例如一个想把它压到 0，另一个想抬到 0.2。被控量会停在两者之间的 0.1，看上去一切平稳；两个执行器却以每拍 0.02 的速度朝相反方向漂移，50 拍后一个到了 −0.95，一个到了 1.05，直到其中一个撞上限幅。只看被控量发现不了这个问题，要看执行器的输出。第 5.3 节的 HPA 与 VPA 就是这种形态。

计算系统里这种耦合很常见。Diao、Hellerstein 等人在 NOMS 2002 上以 Apache 为例指出，管理员关心 CPU 和内存利用率，能调的却是 `MaxClients` 和 `KeepAlive`，两个参数同时影响两个指标；单指标配单旋钮的反馈控制没有考虑这种相互作用，他们改用多输入多输出模型刻画它，并据此识别无法同时满足的策略[[21]](https://research.ibm.com/publications/using-mimo-feedback-control-to-enforce-policies-for-interrelated-metrics-with-application-to-the-apache-web-server)。

### 4.2 Kubernetes 和常见基础设施里的控制器对

| 控制器组合 | 共同作用的量 | 文档的说法 | 常见处理 |
|---|---|---|---|
| HPA 与 VPA，同用 CPU 或内存 | 利用率 = 用量 ÷ request | VPA 目前不要和基于同一 CPU 或内存指标的 HPA 一起用[[7]](https://github.com/kubernetes/autoscaler/blob/master/vertical-pod-autoscaler/docs/known-limitations.md) | HPA 改用自定义或外部指标，或 VPA 只给建议 |
| HPA 与 `kubectl apply` 里的 `spec.replicas` | `replicas` 字段 | 每次应用清单都会把副本数改回清单里的值，HPA 活跃时会造成抖动[[10]](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/) | 清单里去掉 `spec.replicas`，按服务端应用转移字段属主 |
| 两个 HPA 或 ScaledObject 管同一工作负载 | `replicas` 字段 | 一个工作负载不能被两个以上 HPA 扩缩，会产生冲突和意外行为[[8]](https://keda.sh/docs/latest/concepts/admission-webhooks/) | KEDA 准入校验拒绝第二个 |
| Cluster Autoscaler 与按 CPU 的节点组扩缩 | 节点数 | 两者不兼容[[16]](https://github.com/kubernetes/autoscaler/blob/master/cluster-autoscaler/FAQ.md) | 只留一个 |
| HPA 与 Cluster Autoscaler | Pod 数，进而是节点数 | HPA 加 Pod，资源不够时 CA 加节点；负载下降后 CA 回收空出的节点[[16]](https://github.com/kubernetes/autoscaler/blob/master/cluster-autoscaler/FAQ.md) | 级联设计，缩容方向用 10 min 量级的等待拉开时间尺度 |
| 自动扩缩与就近路由的负载均衡 | 各地容量与流量 | 两者合起来形成正反馈，需求集中在一地时，全部容量会长到一个地方[[22]](https://sre.google/workbook/managing-load/) | 每地保留最小实例数 |
| 自动扩缩与弃载 | 利用率阈值 | 阈值要让系统先扩容、再弃载[[22]](https://sre.google/workbook/managing-load/) | 按阈值排序分工 |

HPA 与 VPA 的冲突机制可以直接从 HPA 的算法看出来：HPA 计算利用率时，用的是各 Pod 用量占对应资源 request 的百分比[[10]](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/)。VPA 改 request，就是在改 HPA 的传感器读数；HPA 改副本数，又改了每个 Pod 的用量，也就是 VPA 的输入。两个控制器都在调同一个比值，目标却不同。

### 4.3 三种分开的办法

- **时间尺度分离**：让一个控制器明显快于另一个，慢的那个看到的始终是快的那个处理过后的稳态。HPA 与 Cluster Autoscaler 就是这样搭配的：HPA 每 15 s 同步一次，扩容方向不设稳定窗口[[10]](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/)；CA 的缩容在扩容后 10 min 内不评估，节点要连续 10 min 不被需要才有资格缩掉[[16]](https://github.com/kubernetes/autoscaler/blob/master/cluster-autoscaler/FAQ.md)。4.1 节的算例里，拉开 10 倍就足以让两个原本叠加发散的控制器稳定下来；多大的间隔够用取决于各自的时延和增益，可以按第 1 章的模型核算。
- **单一属主**：一个字段只由一个控制器写。Kubernetes 的服务端应用（Server-Side Apply）为每个字段记录属主，当一次应用试图修改另一个管理者也声明管理的字段时，会返回冲突错误，防止无意中覆盖别人设的值[[23]](https://kubernetes.io/docs/reference/using-api/server-side-apply/)；文档专门用 HPA 举例，说明怎样把 `replicas` 字段的属主从用户安全地转给控制器[[23]](https://kubernetes.io/docs/reference/using-api/server-side-apply/)。KEDA 的准入校验拒绝目标已被其他 ScaledObject 或 HPA 扩缩的 ScaledObject[[8]](https://keda.sh/docs/latest/concepts/admission-webhooks/)，也是在执行单一属主。
- **互斥与分工**：同一个资源上只让一个控制器真正执行，另一个只给建议或只在特定时刻动作。VPA 的 `Off` 模式只计算建议、写进状态字段，不改 Pod；`Initial` 模式只在 Pod 创建时设置 request，不动运行中的 Pod[[24]](https://kubernetes.io/docs/concepts/workloads/autoscaling/vertical-pod-autoscale/)。自动扩缩与弃载按阈值先后分工，也是一种互斥：利用率先触发扩容，再高才触发弃载[[22]](https://sre.google/workbook/managing-load/)。

三种办法都做不到时，就要把几个控制器当成一个多输入多输出系统联合设计[[21]](https://research.ibm.com/publications/using-mimo-feedback-control-to-enforce-policies-for-interrelated-metrics-with-application-to-the-apache-web-server)，或者至少按 SRE Workbook 的建议，为它们的交叉点加监控、检测反馈回路，并让各个负载管理系统的紧急停止开关可以协同触发[[22]](https://sre.google/workbook/managing-load/)。

## 第 5 章 · 典型故障与公开事故：副本补齐撞上优先级抢占，选举平票触发自动切主

两起公开事故的复盘都没有用控制论的术语，下面按原文描述机制，再对照前四章。第三个案例是按机制构造的示意。

### 5.1 【公开事故】Grafana Labs 2019-07-19：副本补齐与优先级抢占首尾相接

Grafana Labs 的复盘由 Tom Wilkie 发布。Cortex 的 Ingester 每个 Pod 请求 4 核 CPU 和 15GB 内存，占他们集群单台机器的 25%；无停机升级时要多起一个 Ingester，平时却很少有机器空出 25%。他们于是用 Pod 优先级让 Ingester 高于其他无状态服务，需要时抢占较小的 Pod 腾位置。7 月 18 日，他们在集群里部署了 critical、high、medium、low 四个优先级类，此前在没有客户流量的内部集群上运行了约一周；medium 被设为未声明优先级的 Pod 的默认值，Ingester 设为 high。

7 月 19 日，一位工程师为一个大客户新建了一个专属 Cortex 集群。新集群的配置没有带上新的优先级，所有新 Pod 都得到默认的 medium；集群资源不够放下新集群，而现有生产 Cortex 集群的 Ingester 还没有加上 high 优先级。于是新集群的 Ingester（medium）抢占了生产集群的一个 Ingester（没有优先级）[[9]](https://grafana.com/blog/2019/07/24/how-a-production-outage-was-caused-using-kubernetes-pod-priorities/)。生产集群的 ReplicaSet 发现少了一个 Pod，创建了一个新的 Ingester Pod 来维持副本数；这个新 Pod 得到默认的 medium 优先级，又抢占了另一个生产 Ingester。这个级联最终导致生产 Cortex 集群的全部 Ingester 被抢占。

![副本补齐与优先级抢占首尾相接，挤掉全部 Ingester](assets/04-oscillation-stability/fig-08.svg)

Cortex 把每个序列复制到三个 Ingester 上，不向正在关闭的 Ingester 写数据，大量 Ingester 同时离开时写入达不到足够的副本数，于是失败。基于错误预算的告警在故障开始 4 分钟内呼叫了值班；又过了约 5 分钟，他们诊断出原因并扩容了底层 Kubernetes 集群，让新集群和生产集群都放得下；再过约 5 分钟，旧 Ingester 写出数据、新 Ingester 调度成功，集群恢复可用。之后又花了约 10 分钟处理前端认证反向代理的内存溢出，原因是请求量上涨超过 10 倍，复盘认为来自客户 Prometheus 过于激进的重试。整个故障持续 26 分钟，没有丢数据[[9]](https://grafana.com/blog/2019/07/24/how-a-production-outage-was-caused-using-kubernetes-pod-priorities/)。

对照第 4 章：ReplicaSet 控制器的目标是副本数，调度器的抢占逻辑按优先级分配资源，两者各自按规则正确动作。问题在于 ReplicaSet 补出来的 Pod 会成为抢占者，抢占又制造出新的缺口，两个控制器首尾相接成了一条正反馈回路，按本文的读法，回路增益是 1：每补一个，就挤掉一个。两者作用在同一个对象上（生产 Ingester 的副本与资源），中间没有任何等待或速率限制把它们的时间尺度拉开。恢复动作是扩容集群，相当于抬高了抢占的触发条件，回路随之断开；复盘明确说，有了足够容量后 Cortex 无需额外干预就自动恢复了。

复盘列出的改进项落在配置的顺序和审查上：在生产 Ingester 加上 high 优先级之前，不该把 medium 设为默认；命名空间之外的配置变更今后都要写设计文档、由更多人评审；自动调整认证代理的规模，并研究 Prometheus 默认的退避与扩缩行为，避免再次出现惊群[[9]](https://grafana.com/blog/2019/07/24/how-a-production-outage-was-caused-using-kubernetes-pod-priorities/)。默认优先级这种全局配置决定了两个控制器之间怎样耦合，它的发布本身需要护栏，见 [CTL-14](./14-progressive-delivery-controllers.md)。

### 5.2 【公开事故】Cloudflare 2020-11-02：选举反复平票，自动切主的代价比故障更大

Cloudflare 的复盘由 Tom Lianza 和 Chris Snook 发布，事件影响 API 和控制台的可用性 6 小时 33 分钟，API 请求成功率一度低至 75%，控制台最慢时比平时慢 80 倍[[25]](https://blog.cloudflare.com/a-byzantine-failure-in-the-real-world/)。

![交换机 6 分钟自愈，事件影响却持续 6 小时 33 分钟](assets/04-oscillation-stability/fig-09.svg)

时间线按原文是这样的：UTC 14:43，一台交换机进入部分工作状态，LACP 和 BGP 等控制面协议正常，vPC 等协议不正常，数据面也没有转发全部报文；连在它上面的服务器只看到部分流量出问题。6 分钟后（约 14:49），交换机在无人干预的情况下恢复。14:44，etcd 开始报错：故障机架里有一个 etcd 节点，节点 1 到领导者节点 3 的流量经过故障交换机，节点 1 到节点 2、节点 2 到节点 3 的流量正常，成员之间对现状的看法互相矛盾；节点 1 反复发起选举、投自己，节点 2 反复投给它还能连上的节点 3，选举一再平票，选不出节点 1 能连上的领导者。Raft 选举期间阻塞全部写入，集群在交换机恢复之前一直只读[[25]](https://blog.cloudflare.com/a-byzantine-failure-in-the-real-world/)。

14:45，数据库集群管理系统依赖 etcd 做成员发现和协调，etcd 只读后，两个数据库集群无法声明自己有健康的主库，于是自动把同步副本提升为新主库，过程本身没有出错，也没有丢数据。但集群管理系统有一个缺陷：提升新主库后要重建全部副本。其中一个集群很快恢复；另一个集群承载 API 和控制台的认证，读量很大，平时靠一个副本分担，切主后没有可用副本，主库被压垮，主要影响从这时开始。团队先给它降载，调低向边缘推送 SSL 证书、发送邮件等功能的速率；副本数据量大，要几个小时才能重建完，他们把能用只读副本的 API 流量手工引到第二个数据中心，API 可用性明显改善，但控制台的用户会话不能跨洋迁移，最终把认证调用全部切回了主数据中心。21:20，第一个副本重建完成并自动投入服务，性能恢复正常[[25]](https://blog.cloudflare.com/a-byzantine-failure-in-the-real-world/)。

对照第 3、4 章，这里有两个控制器在不同时间尺度上动作。etcd 的选举是一个开关式控制器，在部分连通的网络里反复平票，相当于 3.1 节的极限环；数据库的自动切主是另一个控制器，它把 etcd 的只读当成主库不健康的信号，在一分钟量级内做出了一个后果要几个小时才能消除的动作。复盘写道，过去提升副本为主库耗时太长，把它自动化、做到一分钟内就能触发，曾是团队引以为豪的事；同时，至少对其中一个数据库，这个治疗可能比疾病更糟，或许不该这么快触发，事后他们立即调整了相应配置[[25]](https://blog.cloudflare.com/a-byzantine-failure-in-the-real-world/)。触发它的扰动持续 6 分钟，整起事件对 API 和控制台的影响持续 6 小时 33 分钟，主要影响从切主后主库过载开始。这和 CTL-01 第 5.2 节 GitHub 2018 年的跨区域切主是同一类问题：动作越难撤销，驻留时间越要长，或者动作范围越要窄。

复盘发布后有一段附记：分布式系统社区指出，这次的故障更适合归为遗漏故障而非拜占庭故障，遗漏故障可以在不使用拜占庭容错协议的情况下容忍[[25]](https://blog.cloudflare.com/a-byzantine-failure-in-the-real-world/)。复盘没有说明当时 etcd 的版本和 Pre-Vote 等配置，本文不据此推断某项配置能否避免平票；Raft 选主与分区行为的细节见 [DATA-06](https://zyaochen.github.io/sre-data/06-raft-paxos-quorum/)。

### 5.3 【示意】HPA 与 VPA 同时盯 CPU：副本数被推到上限，request 被压到最小

以下为按机制构造的示意场景，数字为算例。

一个无状态服务总 CPU 用量 12 核，HPA 目标利用率 60%、`maxReplicas` 60，起始 20 个副本、每个 request 1 核，利用率正好 60%。团队为了提高资源利用率，又给它加了 VPA，VPA 按每个 Pod 用量的 1.15 倍设置 request（示意值），以 `Recreate` 模式生效。

第一轮，VPA 看到每个 Pod 用 0.6 核，把 request 调到 0.690 核，并重建 Pod。HPA 按用量占 request 的比例计算利用率，读数变成 1/1.15，约 87%，比值 1.449，超出 0.1 的容忍度，HPA 扩到 29 个副本，利用率回到 60%。第二轮，每个 Pod 的用量降到约 0.41 核，VPA 把 request 降到 0.476 核，利用率又回到 87%，HPA 扩到 43 个。第三轮 request 降到 0.321 核，HPA 想扩到 63 个，被 `maxReplicas` 截在 60。第四轮 request 降到 0.230 核，利用率 87%，HPA 已经到上限，`ScalingLimited` 为真，再也动不了。四轮下来，VPA 重建了 152 个 Pod。

| 轮次 | 副本数 | 每 Pod request | 利用率 | request 总量 |
|---|---|---|---|---|
| 0 | 20 | 1.000 核 | 60% | 20.0 核 |
| 1 | 29 | 0.690 核 | 60% | 20.0 核 |
| 2 | 43 | 0.476 核 | 59% | 20.5 核 |
| 3 | 60 | 0.321 核 | 62% | 19.3 核 |
| 4 | 60 | 0.230 核 | 87% | 13.8 核 |

这正是 4.1 节的第二种形态：HPA 想把利用率拉到 60%，VPA 想把它推到 87%，两个控制器追不同的目标，没有平衡点，只能停在一个执行器的限幅上。最终状态比两者单独运行都差：副本数顶在上限，HPA 失去了应对突增的余地，每个 Pod 的 request 又很小。只看利用率曲线会觉得一切正常，前三轮它一直在 60% 附近，异常在副本数和 request 这两个执行器上。

处理方式对应 4.3 节：把 VPA 切到 `Off`，让它只给建议（`Initial` 只在创建时设值，HPA 新建的 Pod 仍会拿到压低的 request，只能减缓这种耦合）[[24]](https://kubernetes.io/docs/concepts/workloads/autoscaling/vertical-pod-autoscale/)；或者让 HPA 改用请求速率、队列长度这类与 request 无关的指标，这正是 VPA 文档限制条件的反面：只要两者不基于同一个 CPU 或内存指标[[7]](https://github.com/kubernetes/autoscaler/blob/master/vertical-pod-autoscaler/docs/known-limitations.md)。

## 第 6 章 · Runbook：先认出是哪一种振荡，再选抑制手段

以下阈值是起点建议，按服务的基线调整。命令里的名字、命名空间和管理端口都是示例，以实际配置为准。

- [ ] **1. 量振荡周期**：PromQL `kube_horizontalpodautoscaler_status_desired_replicas{namespace="<ns>",horizontalpodautoscaler="<name>"}` 画 6 小时曲线，数相邻两个峰之间的时间。周期除以 HPA 同步周期得到 $`P`$ 拍，回路时延约为 $`(P/2-1)/2`$ 拍（增益低于上限时偏大，高于上限时偏小）。估出的时延比各段实测时延之和大 1 倍以上时，先找没算进去的那一段（指标聚合窗口、Pod 启动、就绪探针）。
- [ ] **2. 判断增益是否过大**：比较一次动作的幅度和随后的过冲。扩缩后的峰值超过稳态所需的 1.25 倍（过冲 25%），或者连续两次方向相反的动作幅度不衰减，按增益过大处理：收窄 `behavior` 里的速率策略，或者把单次动作限制在偏差的一部分。
- [ ] **3. 不要只靠加快采样**：采样周期已经短于回路时延的一半时，继续缩短它不会让回路明显变快（30 s 时延下，15 s 到 1 s 只快约 17%）。处置：先缩短最长的那一段时延。
- [ ] **4. 查执行器是否卡在限幅**：`kubectl describe hpa <name>`，看 `ScalingLimited` 条件[[12]](https://kubernetes.io/docs/tasks/run-application/horizontal-pod-autoscale-walkthrough/)。为 True 持续超过 10 分钟，说明期望值被 `minReplicas` 或 `maxReplicas` 截断，控制器处于开环状态；同时检查是否有另一个控制器在推它（第 9 条）。
- [ ] **5. 查自研控制器的积分项**：导出积分项和执行器饱和标志。饱和期间积分项仍在增长，就是没有抗饱和；估算恢复后会卡多久：饱和时长 × 饱和期偏差 ÷ 恢复后偏差。处置：加条件积分或反算跟踪；止血时把积分项重置为当前输出对应的值。
- [ ] **6. 查微分项**：控制器开了微分项时，算 $`\sqrt{2}\,T_d/T`$。超过 3 倍，说明微分项的噪声已经压过比例项，加低通滤波（$`N`$ 取 2 到 20）或把微分系数置 0[[1]](https://www.cds.caltech.edu/~murray/books/AM08/pdf/am08-pid_28Sep12.pdf)。
- [ ] **7. 数异常摘除的抖动**：`curl -s http://127.0.0.1:9901/stats | grep -E 'outlier_detection\.(ejections_enforced_total|ejections_active)'`，前者是累计摘除次数，后者是当前被摘主机数[[26]](https://www.envoyproxy.io/docs/envoy/latest/configuration/upstream/cluster_manager/cluster_stats)。前者一小时的增量除以后者的平均值超过 6，说明少数主机在被反复摘除、接回，按负载相关的健康问题处理；同时确认 `base_ejection_time` 与 `max_ejection_time` 没有被调成相同的值，那样就失去了退避[[4]](https://www.envoyproxy.io/docs/envoy/latest/api-v3/config/cluster/v3/outlier_detection.proto)。
- [ ] **8. 查路由抖动抑制**：FRR 用 `vtysh -c "show bgp ipv4 unicast dampening dampened-paths"` 和 `vtysh -c "show bgp ipv4 unicast dampening flap-statistics"`[[27]](https://docs.frrouting.org/en/latest/bgp.html)。有前缀因单次维护或单次撤销被抑制，按路径探索误触发处理：抑制阈值低于 6,000 时按 RFC 7196 调高[[6]](https://www.rfc-editor.org/rfc/rfc7196)，数据中心内部考虑关闭。
- [ ] **9. 列出作用在同一对象上的控制器**：`kubectl get hpa,vpa,scaledobject -n <ns>`，再用 `kubectl get deploy <name> -o yaml --show-managed-fields` 看 `replicas` 和 `resources` 字段的属主[[23]](https://kubernetes.io/docs/reference/using-api/server-side-apply/)。同一字段出现两个以上会写入它的管理者，按单一属主处理：去掉清单里的 `spec.replicas`，或转移字段属主。
- [ ] **10. 核对 HPA 与 VPA 的指标**：HPA 的指标里有 `cpu` 或 `memory`，同时有 VPA 作用在同一工作负载的同一资源上，就是文档列明的限制情形（文档没有按 `updateMode` 区分；`Off` 只给建议、不改 Pod，`Initial` 仍会给新建的 Pod 设 request）[[7]](https://github.com/kubernetes/autoscaler/blob/master/vertical-pod-autoscaler/docs/known-limitations.md)。止血：`kubectl patch vpa <name> --type merge -p '{"spec":{"updatePolicy":{"updateMode":"Off"}}}'`，再决定改 HPA 指标还是保留 VPA 只给建议。
- [ ] **11. 排时间尺度**：把同一条链路上每个控制器的控制周期、稳定窗口、冷却时间列成一行。相邻两个控制器的时间尺度相差不到 5 倍（建议值），而它们作用在同一个量上，按第 1 章的模型核算总增益，或者把慢的那个的窗口拉长。
- [ ] **12. 核对自动修复的触发速度与撤销代价**：对每个自动切主、自动摘除、自动重建类的动作，写下触发所需时间和撤销所需时间。撤销时间是触发时间的 10 倍以上（例如一分钟触发、数小时重建），触发前的驻留时间不短于常见瞬态的持续时间，或者改为人工确认，参考 5.2 节的事后调整[[25]](https://blog.cloudflare.com/a-byzantine-failure-in-the-real-world/)。

## 延伸阅读

- 📎 [CTL-01｜控制论底座｜反馈回路解剖：传感、控制器与执行器，时延、增益、死区与迟滞](./01-feedback-loop-anatomy.md)：本篇引用的离散模型、稳定界、死区与迟滞的定义。
- 📎 [CTL-02｜控制论底座｜排队论给控制器的约束：利特尔定律、利用率拐点、尾延迟放大与滞后信号](./02-queueing-for-controllers.md)：被控对象的增益怎样随利用率变化，信号滞后从哪里来。
- 📎 [CTL-03｜控制论底座｜亚稳态故障：触发与维持效应、迟滞环、重试放大与恢复所需的降载深度](./03-metastable-failures.md)：正反馈回路把系统锁在坏状态里，与本篇的振荡是两种不同的失稳。
- 📎 [CTL-05｜过载与准入｜自适应并发限制：AIMD、Vegas、Gradient 算法、最小 RTT 估计与并发上限漂移](./05-adaptive-concurrency.md)：并发上限控制器的增益与稳定性。
- 📎 [CTL-08｜过载与准入｜熔断与异常摘除的动态行为：半开探测、恢复振荡、摘除上限与负载均衡联动](./08-circuit-breaker-outlier.md)：异常摘除与熔断的恢复振荡。
- 📎 [CTL-09｜伸缩与编排｜自动扩缩控制环：HPA 算法与稳定窗口、KEDA 事件驱动、节点扩缩时延与冷启动](./09-autoscaling-loops.md)：HPA、KEDA 与节点扩缩的参数细节。
- 📎 [CTL-12｜伸缩与编排｜协调循环与自动化爆炸半径：选主、reconcile 风暴、级联驱逐与速率护栏](./12-reconcile-automation-blast-radius.md)：多个协调循环之间的级联与速率护栏。
- 📎 [SRE-18｜云原生｜Kubernetes 时代的 SRE：控制循环、声明式与工作负载生命周期](https://zyaochen.github.io/sre-runbook/18-kubernetes-sre/)：声明式控制循环的思想。
- 📎 [DATA-06｜共识与协调｜多数派共识算术：Raft 选主与日志提交、ReadIndex 线性一致读、Pre-Vote 与网络分区行为](https://zyaochen.github.io/sre-data/06-raft-paxos-quorum/)：Raft 选主、Pre-Vote 与部分分区。
- 📎 [NET-07｜数据中心｜数据中心路由：BGP to the Host、eBGP 设计、ECMP 极化与 BFD 收敛](https://zyaochen.github.io/sre-network/07-dc-bgp-bfd/)：数据中心内部 BGP 的抖动处理与收敛。

## 参考文献

[1] Karl Johan Åström, Richard M. Murray. Feedback Systems: An Introduction for Scientists and Engineers, Chapter 10: PID Control (v2.11b, 2012) [https://www.cds.caltech.edu/~murray/books/AM08/pdf/am08-pid_28Sep12.pdf](https://www.cds.caltech.edu/~murray/books/AM08/pdf/am08-pid_28Sep12.pdf)

[2] Apache Spark. StreamingConf.scala: spark.streaming.backpressure.* configuration (source, 2026) [https://github.com/apache/spark/blob/master/streaming/src/main/scala/org/apache/spark/streaming/StreamingConf.scala](https://github.com/apache/spark/blob/master/streaming/src/main/scala/org/apache/spark/streaming/StreamingConf.scala)

[3] The Linux Kernel Documentation. Power allocator governor tunables (2026) [https://docs.kernel.org/driver-api/thermal/power_allocator.html](https://docs.kernel.org/driver-api/thermal/power_allocator.html)

[4] Envoy Project. config.cluster.v3.OutlierDetection (latest docs, 2026) [https://www.envoyproxy.io/docs/envoy/latest/api-v3/config/cluster/v3/outlier_detection.proto](https://www.envoyproxy.io/docs/envoy/latest/api-v3/config/cluster/v3/outlier_detection.proto)

[5] Zhuoqing Morley Mao, Ramesh Govindan, George Varghese, Randy H. Katz. Route Flap Damping Exacerbates Internet Routing Convergence. ACM SIGCOMM (2002) [https://conferences.sigcomm.org/sigcomm/2002/papers/routedampening.pdf](https://conferences.sigcomm.org/sigcomm/2002/papers/routedampening.pdf)

[6] C. Pelsser, R. Bush, K. Patel, P. Mohapatra, O. Maennel. RFC 7196: Making Route Flap Damping Usable (2014) [https://www.rfc-editor.org/rfc/rfc7196](https://www.rfc-editor.org/rfc/rfc7196)

[7] Kubernetes Autoscaler Project. Vertical Pod Autoscaler: Known limitations (2026) [https://github.com/kubernetes/autoscaler/blob/master/vertical-pod-autoscaler/docs/known-limitations.md](https://github.com/kubernetes/autoscaler/blob/master/vertical-pod-autoscaler/docs/known-limitations.md)

[8] KEDA Documentation. Admission Webhooks (2026) [https://keda.sh/docs/latest/concepts/admission-webhooks/](https://keda.sh/docs/latest/concepts/admission-webhooks/)

[9] Tom Wilkie. How a Production Outage Was Caused Using Kubernetes Pod Priorities. Grafana Labs Blog (2019) [https://grafana.com/blog/2019/07/24/how-a-production-outage-was-caused-using-kubernetes-pod-priorities/](https://grafana.com/blog/2019/07/24/how-a-production-outage-was-caused-using-kubernetes-pod-priorities/)

[10] Kubernetes Documentation. Horizontal Pod Autoscaling (2026) [https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/)

[11] Apache Spark. PIDRateEstimator.scala (source, 2026) [https://github.com/apache/spark/blob/master/streaming/src/main/scala/org/apache/spark/streaming/scheduler/rate/PIDRateEstimator.scala](https://github.com/apache/spark/blob/master/streaming/src/main/scala/org/apache/spark/streaming/scheduler/rate/PIDRateEstimator.scala)

[12] Kubernetes Documentation. HorizontalPodAutoscaler Walkthrough (2026) [https://kubernetes.io/docs/tasks/run-application/horizontal-pod-autoscale-walkthrough/](https://kubernetes.io/docs/tasks/run-application/horizontal-pod-autoscale-walkthrough/)

[13] Envoy Project. Outlier detection, architecture overview (latest docs, 2026) [https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/outlier](https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/outlier)

[14] C. Villamizar, R. Chandra, R. Govindan. RFC 2439: BGP Route Flap Damping (1998) [https://www.rfc-editor.org/rfc/rfc2439](https://www.rfc-editor.org/rfc/rfc2439)

[15] AWS. Amazon EC2 Auto Scaling User Guide: Scaling cooldowns for Amazon EC2 Auto Scaling (2026) [https://docs.aws.amazon.com/autoscaling/ec2/userguide/ec2-auto-scaling-scaling-cooldowns.html](https://docs.aws.amazon.com/autoscaling/ec2/userguide/ec2-auto-scaling-scaling-cooldowns.html)

[16] Kubernetes Autoscaler Project. Cluster Autoscaler FAQ (2026) [https://github.com/kubernetes/autoscaler/blob/master/cluster-autoscaler/FAQ.md](https://github.com/kubernetes/autoscaler/blob/master/cluster-autoscaler/FAQ.md)

[17] Kubernetes Documentation. Pod Lifecycle (2026) [https://kubernetes.io/docs/concepts/workloads/pods/pod-lifecycle/](https://kubernetes.io/docs/concepts/workloads/pods/pod-lifecycle/)

[18] Icinga 2 Documentation. Advanced Topics: Check Flapping (2026) [https://icinga.com/docs/icinga-2/latest/doc/08-advanced-topics/](https://icinga.com/docs/icinga-2/latest/doc/08-advanced-topics/)

[19] Diego Ongaro, John Ousterhout. In Search of an Understandable Consensus Algorithm. USENIX ATC (2014) [https://www.usenix.org/system/files/conference/atc14/atc14-paper-ongaro.pdf](https://www.usenix.org/system/files/conference/atc14/atc14-paper-ongaro.pdf)

[20] etcd Documentation v3.5. Configuration options (2026) [https://etcd.io/docs/v3.5/op-guide/configuration/](https://etcd.io/docs/v3.5/op-guide/configuration/)

[21] Yixin Diao, Neha Gandhi, Joseph L. Hellerstein, Sujay Parekh, Dawn M. Tilbury. Using MIMO Feedback Control to Enforce Policies for Interrelated Metrics with Application to the Apache Web Server. NOMS (2002) [https://research.ibm.com/publications/using-mimo-feedback-control-to-enforce-policies-for-interrelated-metrics-with-application-to-the-apache-web-server](https://research.ibm.com/publications/using-mimo-feedback-control-to-enforce-policies-for-interrelated-metrics-with-application-to-the-apache-web-server)

[22] Google. The Site Reliability Workbook, Chapter 11: Managing Load (online edition, 2018) [https://sre.google/workbook/managing-load/](https://sre.google/workbook/managing-load/)

[23] Kubernetes Documentation. Server-Side Apply (2026) [https://kubernetes.io/docs/reference/using-api/server-side-apply/](https://kubernetes.io/docs/reference/using-api/server-side-apply/)

[24] Kubernetes Documentation. Vertical Pod Autoscaling (2026) [https://kubernetes.io/docs/concepts/workloads/autoscaling/vertical-pod-autoscale/](https://kubernetes.io/docs/concepts/workloads/autoscaling/vertical-pod-autoscale/)

[25] Tom Lianza, Chris Snook. A Byzantine failure in the real world. Cloudflare Blog (2020) [https://blog.cloudflare.com/a-byzantine-failure-in-the-real-world/](https://blog.cloudflare.com/a-byzantine-failure-in-the-real-world/)

[26] Envoy Project. Cluster manager statistics (latest docs, 2026) [https://www.envoyproxy.io/docs/envoy/latest/configuration/upstream/cluster_manager/cluster_stats](https://www.envoyproxy.io/docs/envoy/latest/configuration/upstream/cluster_manager/cluster_stats)

[27] FRRouting Documentation. BGP (latest, 2026) [https://docs.frrouting.org/en/latest/bgp.html](https://docs.frrouting.org/en/latest/bgp.html)

---

上一篇：[CTL-03｜控制论底座｜亚稳态故障：触发与维持效应、迟滞环、重试放大与恢复所需的降载深度](./03-metastable-failures.md) · [目录](./README.md) · 下一篇：[CTL-05｜过载与准入｜自适应并发限制：AIMD、Vegas、Gradient 算法、最小 RTT 估计与并发上限漂移](./05-adaptive-concurrency.md)
