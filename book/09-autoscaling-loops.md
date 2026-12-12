# CTL-09｜伸缩与编排｜自动扩缩控制环：HPA 算法与稳定窗口、KEDA 事件驱动、节点扩缩时延与冷启动

> **一句话**：自动扩缩是三层嵌套的反馈回路，指标管线是传感器，HPA 与 KEDA 是控制器，Pod、节点和镜像是执行器。稳态下它很少出错，出事集中在三处：信号在冷启动、弃载和边车干扰下失真；执行器的生效时间比流量爬坡慢；扩缩控制器之外还有别的控制器在改同一个副本数。
>
> 🎯 **这篇文档解决什么问题**：线上常见的几个反直觉现象。10 个副本跑在 100% CPU，HPA 一个副本都不加，原因是另外 10 个 Pod 还在等节点；新副本一上线 CPU 反而更高，HPA 把副本推到上限；队列消费者在稳定流量下副本数在 0 和 60 之间来回摆，而稳态只需要 8 个；每次缩容都会报一小撮 502；发布系统每次同步都把副本数改回 minReplicas，扩容一直扩不上去。
>
> 使用方式：第 1 章拆 HPA 的比例算法、容忍度、折算与稳定窗口；第 2 章量化指标链路的时延与失真；第 3 章讲 KEDA 的两段式控制与从零扩起；第 4 章拆节点扩缩与冷启动的时延，算出从流量上涨到新副本接流的总时延和所需缓冲；第 5 章是两起公开事故和两个示意场景。值班排障可直接翻到第 6 章。文中公开资料核对于 2026 年 12 月，Kubernetes 行为以 v1.37 文档和 release-1.37 源码为准。

## 导读 · 先给结论

- **HPA 是带死区的比例控制器**：期望副本数等于当前副本数乘以指标与目标之比再向上取整，比值落在 1 ± 0.1 之内不动作[[1]](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/)。1,000 个副本时这个死区能藏下 100 个副本的偏差，这是 KEP-4951 把容忍度做成每个 HPA 可配的动机之一[[2]](https://github.com/kubernetes/enhancements/blob/master/keps/sig-autoscaling/4951-configurable-hpa-tolerance/README.md)，该字段在 v1.37 进入 Stable[[3]](https://kubernetes.io/docs/reference/command-line-tools-reference/feature-gates/)。
- **还没就绪的副本在扩容时按 0% 计，会冻结扩容**：Pending 和未就绪 Pod 在扩容方向按 0% 折算[[1]](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/)[[4]](https://github.com/kubernetes/kubernetes/blob/release-1.37/pkg/controller/podautoscaler/replica_calculator.go)。10 个就绪副本跑在 90%、另有 10 个在等节点时，折算后比值 0.750，HPA 不动作；就绪副本要超过 132% 才会继续加。CPU request 等于 limit 时利用率到不了 132%，扩容只能等这批 Pod 就绪。
- **从负载阶跃到 HPA 看清，最坏 45 s**：metrics-server 部署清单把抓取周期设为 15 s[[5]](https://github.com/kubernetes-sigs/metrics-server/blob/master/manifests/base/deployment.yaml)，HPA 每 15 s 同步一次[[1]](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/)。换成 metrics-server 程序默认的 60 s 分辨率[[6]](https://github.com/kubernetes-sigs/metrics-server/blob/master/FAQ.md)，或者经 Prometheus 的 `rate[2m]` 取外部指标，最坏时延分别到 135 s 和 165 s。
- **KEDA 从零扩起的时延是轮询周期加启动时间，积压信号还会振荡**：KEDA 管 0↔1、HPA 管 1↔N，pollingInterval 默认 30 s[[7]](https://keda.sh/docs/latest/concepts/scaling-deployments/)[[8]](https://keda.sh/docs/latest/reference/scaledobject-spec/)。示意算例里首个副本 75 s 后才开始消费，积压峰值 18,750 条；清空后积压读数为 0，副本先被 HPA 缩、再被 KEDA 归零，形成周期 450 s 的振荡，平均副本 47.5 个，而稳态只要 8 个。
- **扩节点让端到端时延进入分钟级，缓冲按时延乘斜率准备**：Cluster Autoscaler FAQ 给的 GCE 经验是从发出扩容请求到新节点可调度通常 3–4 min[[9]](https://github.com/kubernetes/autoscaler/blob/master/cluster-autoscaler/FAQ.md)。示意服务在负载每秒涨 10 req/s 时，端到端时延从 65 s 拉长到 365 s，守住 90% 利用率所需的常备副本从 34 个变成 63 个；低优先级占位 Pod 能把扩节点移出请求路径。

本篇在全书四个维度里的位置：信号与时延是主线（第 2、4 章）；容忍度和稳定窗口属于增益与稳定，是 [CTL-01](./01-feedback-loop-anatomy.md) 死区与迟滞、[CTL-04](./04-oscillation-stability.md) 采样周期在扩缩上的具体形态；扩缩步长、缩容策略和节点合并属于执行与爆炸半径；minReplicas、maxReplicas、KEDA fallback 和占位容量属于护栏与回退。预测式扩缩和缓冲量的完整推导在 [CTL-10](./10-predictive-scaling-headroom.md)，Kubernetes 声明式控制循环的方法论见 [SRE-18](https://zyaochen.github.io/sre-runbook/18-kubernetes-sre/)，调度器本身见 [SYS-14](https://zyaochen.github.io/sre-system/14-k8s-scheduler-numa/)。

![自动扩缩是三层嵌套回路，越往下越慢](assets/09-autoscaling-loops/fig-01.svg)

| 章节 | 回答的线上问题 | 核心机制 | 首选工具 |
|---|---|---|---|
| 第 1 章 · HPA 控制律 | 负载明明高了，为什么 HPA 不动或动得不对 | 比例算法、容忍度、未就绪折算、稳定窗口 | `kubectl describe hpa` 的 Conditions |
| 第 2 章 · 信号与时延 | HPA 看到的是多久以前、多准的负载 | 求速率窗口、抓取周期、同步周期、信号失真 | metrics API、Prometheus 查询 |
| 第 3 章 · KEDA 与从零扩起 | 队列消费者为什么起得慢、为什么来回摆 | 0↔1 激活、1↔N 交接、积压是积分信号 | `ScaledObject` 状态与生成的 HPA |
| 第 4 章 · 节点扩缩与冷启动 | 从流量上涨到新副本接流要多久、要多少缓冲 | CA 与 Karpenter 时延、镜像拉取、探针、缓冲算术 | CA 状态 ConfigMap、Pod 事件、`calc/09.py` |
| 第 5 章 · 典型故障与公开事故 | 扩缩回路在真实系统里怎样失灵 | 字段抢写、执行器卡死、预热过冲、缩容断连 | Spotify、Datadog 复盘与两个示意场景 |
| 第 6 章 · Runbook | 扩不出、过冲、误缩、缩容报错时怎么查 | 12 条检查项 | kubectl、CA 事件、仿真脚本 |

## 第 1 章 · HPA 的控制律：比例算法、死区、折算与稳定窗口

HPA 的核心只有一行比例式，线上的意外几乎都出在比例式前后那几十行折算和限速逻辑里。

### 1.1 比例算法与容忍度：一个带死区的比例控制器

Kubernetes 文档给出的基本算法是[[1]](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/)：

$$
\text{desiredReplicas} = \left\lceil \text{currentReplicas} \times \frac{\text{currentMetricValue}}{\text{desiredMetricValue}} \right\rceil
$$

比值足够接近 1.0（默认容忍度 0.1）时不做任何动作；指定 `averageUtilization` 或 `averageValue` 时，当前值取所有 Pod 的平均。release-1.37 源码里，没有未就绪和缺指标 Pod 时的返回值是 $`\lceil \text{usageRatio} \times \text{readyPodCount} \rceil`$，乘的是参与计算的就绪 Pod 数；容忍度判断写作 $`1 - \text{down} \le \text{ratio} \le 1 + \text{up}`$，扩、缩两个方向各有一个容忍度[[4]](https://github.com/kubernetes/kubernetes/blob/release-1.37/pkg/controller/podautoscaler/replica_calculator.go)。

从控制角度看，这是一个每步直接跳到估计终值的比例控制器，隐含的假设是每个副本的指标与副本数成反比。假设成立时一步到位，例如 10 个就绪副本跑在 90%、目标 60%，比值 1.500，期望副本 $`\lceil 10 \times 1.5 \rceil = 15`$。假设不成立时（固定的边车开销、缓存预热、连接数不均），一步落不准，HPA 靠下一个 15 s 周期继续修正。

容忍度就是死区。目标 60% 时，利用率在 54% 到 66% 之间都不会触发动作。死区的宽度按比例计算，副本越多，死区对应的绝对量越大：1,000 个副本、利用率停在 65.9% 时，按比例本应扩到 1,099 个，HPA 却不动，死区最多能藏下 100 个副本的偏差。KEP-4951 的动机写得很直接：大规模部署下 10% 的容忍度对应几百个 Pod，还会拖慢应对突增，而扩容比缩容更要紧，因为 Pod 启动通常比关闭慢[[2]](https://github.com/kubernetes/enhancements/blob/master/keps/sig-autoscaling/4951-configurable-hpa-tolerance/README.md)。于是 `behavior.scaleUp.tolerance` 与 `behavior.scaleDown.tolerance` 成了每个 HPA 可配的字段[[1]](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/)，特性门控 `HPAConfigurableTolerance` 在 v1.33 为 Alpha，v1.37 进入 Stable[[3]](https://kubernetes.io/docs/reference/command-line-tools-reference/feature-gates/)；不配置时仍用 kube-controller-manager 的 `--horizontal-pod-autoscaler-tolerance`，默认 10%。

一个 HPA 配多个指标时，每个指标各算一个期望副本数，取最大值。如果某个指标取不到，而能取到的指标都建议缩容，这一轮跳过缩容；只要有一个指标要求扩容，扩容照常进行[[1]](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/)。代价是任何一个指标源长期失效，HPA 就缩不下来。

### 1.2 未就绪、Pending 与缺指标：控制器内部的保守折算

在算比值之前，HPA 先把 Pod 分组[[1]](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/)[[4]](https://github.com/kubernetes/kubernetes/blob/release-1.37/pkg/controller/podautoscaler/replica_calculator.go)：

- 带删除时间戳的 Pod 和已失败的 Pod 直接剔除，`Pending` 的 Pod 归入未就绪组，取不到指标的归入缺指标组；
- 按 CPU 扩缩时，Pod 还在 `--horizontal-pod-autoscaler-cpu-initialization-period`（默认 5 min）之内，且当前未就绪，或最近一个指标样本的窗口没有完全落在就绪之后，也归入未就绪组；过了这段时间，当前未就绪、且最后一次就绪状态变化发生在启动后 `--horizontal-pod-autoscaler-initial-readiness-delay`（默认 30 s）之内的 Pod，同样被搁置。

基础比值只用剩下的就绪 Pod 计算。随后做保守折算：扩容方向上，缺指标 Pod 按 0% 计，未就绪 Pod 也按 0% 计；缩容方向上，缺指标 Pod 按满载计。文档的写法是按目标值的 100% 计[[1]](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/)，release-1.37 源码对资源指标实际按 request 的 $`\max(100\%, \text{目标})`$ 计，对自定义的每 Pod 指标才按目标值计[[4]](https://github.com/kubernetes/kubernetes/blob/release-1.37/pkg/controller/podautoscaler/replica_calculator.go)。折算后的比值如果落进容忍度，或者与折算前方向相反，HPA 不动作。HPA status 里显示的是折算前的原始均值，所以面板上会出现 90% 的利用率配一个纹丝不动的副本数。

![未就绪与缺指标的折算会改写 HPA 的扩缩结果](assets/09-autoscaling-loops/fig-02.svg)

图中第二、三行是与节点扩缩交互最紧的情形。10 个就绪副本跑在 90%，另有 10 个 Pod 因为没有节点处于 Pending：基础比值 1.500，折算后为 $`10 \times 90\% / 20 / 60\% = 0.750`$，方向反转，期望副本保持 20。就绪副本的利用率要满足 $`u \times 10 / 20 / 60\% > 1.1`$，即超过 132%，HPA 才会继续加副本。CPU request 等于 limit 的 Guaranteed Pod 利用率最高 100%，折算后比值最多 0.833，这时扩容会一直冻结到 Pending 的 Pod 就绪为止。

这条折算的意图是防止积分饱和：节点还没来，继续加副本只会堆更多 Pending。副作用是持续上升的流量里扩容变成一波一波串行，第一波就绪前不会请求第二波，节点供给时延在陡坡上被支付多次。

缺指标折算作用在另一个方向。15 个就绪副本跑在 30%，原本期望 $`\lceil 0.5 \times 15 \rceil = 8`$；再有 5 个 Pod 取不到指标时，它们按 100% 计入，折算后比值 0.792，期望副本 16。指标管线抖动时缩容变慢，是有意为之的阻尼。

### 1.3 稳定窗口与 behavior：用记忆实现迟滞，用策略限制速率

`autoscaling/v2` 的 `behavior` 字段来自 KEP-853。在它之前，缩容只有一个集群级的 5 分钟稳定窗口，扩容速度由两个写死的常量决定：`scaleUpLimitFactor = 2.0` 与 `scaleUpLimitMinimum = 4.0`[[10]](https://github.com/kubernetes/enhancements/blob/master/keps/sig-autoscaling/853-configurable-hpa-scale-velocity/README.md)。现在的默认值与原有行为一致[[1]](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/)：缩容稳定窗口 300 s、策略为每 15 s 最多删 100%；扩容稳定窗口 0、策略为每 15 s 最多加 100% 或 4 个取大者（`selectPolicy: Max`）。

稳定窗口和策略是两种不同的东西。稳定窗口是一个记忆：源码在每次计算后记录未经限幅的推荐值，缩容时取窗口内所有推荐值的最大值，扩容时取窗口内的最小值[[11]](https://github.com/kubernetes/kubernetes/blob/release-1.37/pkg/controller/podautoscaler/horizontal.go)。缩容窗口 300 s 相当于一个 5 分钟的峰值保持滤波器，它推迟缩容，并不放慢缩容。窗口一过，默认策略允许每 15 s 删掉 100% 的副本，一步缩到 minReplicas。策略才是速率限制：源码按策略周期开始时的副本数计算上限，`Pods` 策略是起点加固定值，`Percent` 策略是起点乘以 $`1 + p`$ 再向上取整，`selectPolicy: Max` 取允许变化最大的那条。扩容默认每 15 s 最多翻倍或加 4 个，从 34 个副本出发，15 s 后最多 68 个，30 s 后最多 136 个。

文档的缩容策略例子是 `Pods 4 / 60 s` 加 `Percent 10 / 60 s`[[1]](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/)：默认取变化最大的一条，副本超过 40 个时 10% 那条生效，80 个副本第一分钟减 8 个，72 个时 10% 是 7.2，向上取整为 8 个。按这个规则从 80 缩到 10 要走 14 步，第一步立即执行、之后每 60 s 一步，约 13 min；改成 `selectPolicy: Min` 后要 21 步，约 20 min。`periodSeconds` 最大 1800 s，`selectPolicy: Disabled` 关闭某个方向的扩缩。

默认值的不对称（扩容无窗口、缩容 300 s）表达了一个代价判断：容量不足的代价是错误与排队，容量过剩的代价只是钱。KEP-853 举的第一类应用就是承接关键 Web 流量、要尽快扩、慢慢缩的服务[[10]](https://github.com/kubernetes/enhancements/blob/master/keps/sig-autoscaling/853-configurable-hpa-scale-velocity/README.md)。

### 1.4 指标口径：Pod 级求和、单容器指标与外部指标

按 `Resource` 类型扩缩时，Pod 的利用率是所有容器用量之和除以所有容器 request 之和。文档专门提醒，求和后的 Pod 利用率可能掩盖单个容器的高负载，出现某个容器已经很忙、HPA 却不扩的情形[[1]](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/)。示意：主容器 request 1,000m、用量 950m，边车 request 1,000m、用量 250m，Pod 级利用率 $`1200 / 2000 = 60\%`$，比值 1.000，10 个副本不动；换成只看主容器的 `ContainerResource`，利用率 95%，比值 1.583，期望 16 个副本。`ContainerResource` 对应的特性门控 `HPAContainerMetrics` 在 v1.30 进入 Stable，之后门控已从代码中移除，功能常开[[12]](https://kubernetes.io/docs/reference/command-line-tools-reference/feature-gates-removed/)。

反方向的情形也有公开记录。Monzo 在 2020 年的文章里写到，他们最初给 HPA 配 70% 的 CPU 目标，没意识到它按整个 Pod 计算；对 request 很小的 Pod，单是 Envoy 边车处理下游更新的工作就足以触发扩容。他们的修正是通过自定义指标适配器只暴露业务容器的利用率[[13]](https://monzo.com/blog/2020/10/19/autoscaling-monzo)。

`Object` 和 `External` 指标的分母不同：副本数按 Running 且 Ready 的 Pod 计，仍处于 Ready 的终止中 Pod 也算在内[[1]](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/)。滚动发布或缩容期间，`AverageValue` 会被即将退出的 Pod 摊薄。另外，v1.37 中 `HPAScaleToZero` 进入 Beta 并默认开启，`minReplicas: 0` 只允许用于 Object 和 External 指标，因为 CPU 这类资源指标只能从运行中的 Pod 测得[[1]](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/)[[3]](https://kubernetes.io/docs/reference/command-line-tools-reference/feature-gates/)。

## 第 2 章 · 信号与时延：HPA 看到的是多久以前的负载

HPA 每次决策用的都是一个被平均过、又放了一阵的样本，链路上每段的窗口和周期加起来，才是控制器视野落后现实的时长。

### 2.1 资源指标管线：三段采样串联

CPU 用量由 kubelet 对内核提供的累计 CPU 计数器求速率得到，所用时间窗写在 Metrics API 返回的 `window` 字段里[[14]](https://kubernetes.io/docs/tasks/debug/debug-cluster/resource-metrics-pipeline/)。metrics-server 定期从各节点抓取这些值。它的 FAQ 写明 `metric-resolution` 默认 60 s，并且不建议低于 15 s，因为 15 s 是 kubelet 计算指标的分辨率[[6]](https://github.com/kubernetes-sigs/metrics-server/blob/master/FAQ.md)；仓库自带的部署清单则显式传了 `--metric-resolution=15s`[[5]](https://github.com/kubernetes-sigs/metrics-server/blob/master/manifests/base/deployment.yaml)。HPA 控制器默认每 15 s 同步一次，由 `--horizontal-pod-autoscaler-sync-period` 控制[[1]](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/)。

假设负载在某一刻阶跃。HPA 要看到完整的阶跃，需要三件事依次发生：求速率的窗口 $`W`$ 完全落在阶跃之后；抓取到这个样本，样本年龄最多一个抓取周期 $`S`$；HPA 的下一次同步，最多再等一个同步周期 $`H`$。于是：

$$
T_{\text{worst}} = W + S + H, \qquad T_{\text{mean}} \approx \frac{W}{2} + \frac{S}{2} + \frac{H}{2}
$$

均值一项用了两个近似：宽度为 $`W`$ 的滑动平均对阶跃的平均滞后是 $`W/2`$，抓取和同步的相位在各自周期内均匀分布。按清单的 15 s 配置，最坏 45 s、均值 22.5 s；如果用的是程序默认的 60 s 分辨率，最坏 135 s、均值 67.5 s。

![指标链路越长，HPA 看清一次阶跃越晚](assets/09-autoscaling-loops/fig-03.svg)

读旧资料时留意版本。Cluster Autoscaler FAQ 里“HPA 与 CA 合用有多快”一节写的是 HPA 每 30 s 检查、扩缩后退避 3 分钟[[9]](https://github.com/kubernetes/autoscaler/blob/master/cluster-autoscaler/FAQ.md)，与当前 HPA 文档的 15 s 同步、扩容无稳定窗口不一致[[1]](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/)。

### 2.2 外部指标：窗口函数是最大的滞后源

请求率、队列长度这类外部指标通常经 Prometheus 适配器或 KEDA 进入 HPA。这条链上最长的一段往往是查询里的窗口函数：`rate(x[2m])` 是 120 s 的滑动平均，一次阶跃要 120 s 才能完整体现，平均滞后 60 s。以抓取间隔 30 s、`rate[2m]` 为例，最坏时延 $`120 + 30 + 15 = 165`$ s，均值 82.5 s。窗口函数的盲区和取值方法见 [OBS-09](https://zyaochen.github.io/sre-observability/09-promql-recording-burnrate/)。

阶跃在窗口里表现为一段斜坡，HPA 前几个周期只看到部分阶跃，算出的副本偏少，同一次扩容被拆成好几步。

对比一下为请求驱动设计的控制器。Knative 的 KPA 默认稳定窗口 60 s；当流量达到当前副本能承受的 200%（`panic-threshold-percentage` 默认 200.0）时进入恐慌模式，窗口缩到稳定窗口的 10%，即 6 s，并且恐慌期间不缩容[[15]](https://knative.dev/docs/serving/autoscaling/kpa-specific/)。这是一个按误差大小切换增益的双模控制器：小误差用长窗口求稳，大误差用短窗口求快。HPA 目前只有一个全局同步周期，KEP-6003 提议为每个 HPA 单独设置同步周期，动机正是 KEDA HTTP 插件这类能实时返回请求数的指标源，以及 Knative 每 2 s 计算一次期望副本的做法；该 KEP 目标在 v1.38 达到 Alpha[[16]](https://github.com/kubernetes/enhancements/blob/master/keps/sig-autoscaling/6003-configurable-hpa-sync-period/README.md)。

### 2.3 信号失真：CPU 不等于需求

时延之外，信号本身也会偏。四种常见失真：

1. **等待不耗 CPU**：请求卡在下游、锁或连接池上时，CPU 不升反降。Slack 2021-01-04 的事故即是如此，见 [CTL-02 第 5.1 节](./02-queueing-for-controllers.md)。
2. **冷启动 CPU**：JIT、类加载、缓存预热让新副本头几十秒 CPU 偏高。`cpu-initialization-period` 只忽略未就绪或样本早于就绪时刻的 Pod；Pod 一旦 Ready 且样本完全落在 Ready 之后，高 CPU 照常计入。文档建议用 `startupProbe` 或推迟 `readinessProbe`，让 Pod 在尖峰过去后才报 Ready[[1]](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/)，示意仿真见第 5.3 节。
3. **弃载让请求量少报**：Spotify 在 2026 年 9 月 29 日事故的复盘里列出一条贡献因素：过载的服务在弃载中提前丢弃请求时，会少报请求流量，复盘把这条归在可观测性与运维摩擦之下[[17]](https://engineering.atspotify.com/2026/11/september-29-outage-incident-report-what-we-learnt)。复盘没有说登录服务的 HPA 按什么指标扩缩；如果按请求率扩缩，弃载这个执行器的动作就会回灌到扩缩的传感器上，越过载，HPA 看到的请求率越低（推论）。
4. **边车与求和**：第 1.4 节的 Pod 级求和，以及崩溃重启中取不到指标、扩容时按 0% 计的 Pod。

缓解的方向是让信号靠近需求本身：在弃载之前的入口处计到达率，配多个指标取最大值，CPU 只作为其中之一。

## 第 3 章 · KEDA：事件驱动扩缩与从零扩起

KEDA 把扩缩拆成两个控制器：自己负责 0 与 1 之间的开关，1 到 N 交给它生成的 HPA。两个控制器的采样周期和判据都不同，交接处是冷启动时延和振荡的来源。

### 3.1 两段式控制：激活阶段与扩缩阶段

KEDA 文档把扩缩过程分成两个阶段[[7]](https://keda.sh/docs/latest/concepts/scaling-deployments/)。激活阶段由 KEDA Operator 根据 scaler 的 `IsActive` 结果决定是否从 0 扩到 1 或从 1 缩到 0，只作用于 0↔1；扩缩阶段由 HPA 控制器根据生成的 HPA 配置和 KEDA 指标服务暴露的指标决定 1↔N。两个阶段的阈值分开配置：`activationThreshold` 决定何时激活，`threshold` 是交给 HPA 的目标值。

ScaledObject 规范给出的默认值[[8]](https://keda.sh/docs/latest/reference/scaledobject-spec/)：`pollingInterval` 30 s，`cooldownPeriod` 300 s，`minReplicaCount` 0，`maxReplicaCount` 100。副本为 0 时，轮询周期由 KEDA 控制，每 30 s 检查一次事件源；副本在 1 到 N 之间时，HPA 按 kube-controller-manager 的同步周期（默认 15 s）拉取指标。`cooldownPeriod` 只作用于最后一次活跃之后缩回 0 的那一步，1 到 N 之间的缩容由 HPA 的稳定窗口管。

![KEDA 只管 0 与 1 的切换，1 到 N 交给 HPA](assets/09-autoscaling-loops/fig-04.svg)

### 3.2 从零扩起的冷启动算术

从零扩起时，第一条消息到第一次被消费的时延是：

$$
T_{\text{first}} = T_{\text{poll}} + T_{\text{startup}}, \qquad Q(T_{\text{first}}) \approx \lambda \times T_{\text{first}}
$$

$`T_{\text{poll}}`$ 在 0 到 `pollingInterval` 之间，$`T_{\text{startup}}`$ 包括调度、拉镜像、进程启动和就绪。示意参数：200 msg/s 的稳定流量恰好在一次轮询之后到达，单副本消费 25 msg/s，`AverageValue` 目标为每副本积压 50 条，Pod 从创建到能消费需要 45 s，`maxReplicaCount` 设为 60。逐秒仿真（`calc/09.py`）的结果：

- t = 30 s，KEDA 第一次轮询看到 6,000 条积压，副本 0 → 1；
- 此后 HPA 每 15 s 计算一次，期望副本 $`\lceil 积压 / 50 \rceil`$ 远超上限，实际增长受默认扩容策略约束，依次为 5、10、20、40、60；
- t = 75 s，第一个副本开始消费；t = 105 s，积压达到峰值 18,750 条；t = 152 s 积压清空。

把启动时间从 45 s 压到 10 s，第一个副本在 40 s 开始消费，积压峰值降到 11,750 条，109 s 清空。轮询周期和启动时间是从零扩起的两个主要旋钮。对延迟敏感的场景，把 `minReplicaCount` 设为 1 可以去掉整段冷启动，代价是一个常驻副本。

### 3.3 积压是积分信号：稳态附近的振荡

第一轮扩容之后的行为更值得注意。积压是到达与消费之差的积分，60 个副本的消费能力是 1,500 msg/s，远高于 200 msg/s 的到达率，队列很快清空并一直读 0。在这个流体模型里，读数为 0 时 HPA 的期望副本是 1，副本先在 300 s 缩容窗口到期后被缩减；KEDA 在最后一次活跃轮询之后再等 300 s 的 `cooldownPeriod`，于 450 s 把副本归零。随后积压重新累积，整个过程重演。

![用积压做信号，副本在 0 与 60 之间以 450 s 为周期振荡](assets/09-autoscaling-loops/fig-05.svg)

仿真得到的极限环周期 450 s，一个周期内平均副本 47.5 个，而稳态只需 $`\lceil 200 / 25 \rceil = 8`$ 个；按利特尔定律，消息的平均等待时间是平均积压除以到达率，为 18.9 s，而在同一个流体模型里 8 个常驻副本时为 0（这时利用率正好 100%，真实到达有波动时还要再留余量，见 [CTL-02](./02-queueing-for-controllers.md)）。用了 5.9 倍的副本，换来更长的等待。

这是比例控制器接上积分型信号的典型结果：误差信号在平衡点附近为 0，控制器没有办法区分“负载很小”和“消费刚好跟上”。真实队列的读数未必恰好为 0，振荡的幅度和周期会不同，结构相同。修正办法是换一个在稳态下不为 0 的信号：按到达速率（msg/s）除以单副本处理能力扩缩，积压只作为补充指标；或者把 `minReplicaCount` 设到稳态附近，让积压只负责应对突发。

### 3.4 指标源故障时的 fallback，与 HTTP 冷启动缓冲

KEDA 会记录每个 scaler 连续取指标失败的次数，超过 `failureThreshold` 后不再让 HPA 拿不到指标，而是返回一个归一化的指标值[[8]](https://keda.sh/docs/latest/reference/scaledobject-spec/)：`AverageValue` 类型返回目标值乘以 fallback 副本数，`Value` 类型返回目标值乘以 fallback 副本数再除以当前就绪副本数。以目标 50、fallback 副本 12、当前就绪 4 为例，两种类型分别返回 600 和 150，HPA 据此算出 12 个副本。fallback 不支持 CPU 和内存触发器。它是一个典型的护栏：指标源失效时，控制器停在预设的安全输出上，不随失效的读数漂移。

HTTP 流量没有队列可读。KEDA HTTP 插件在请求路径上放一个拦截器做反向代理，统计并发与请求率；后端缩到 0 时，拦截器把请求挂住，等后端扩起并就绪后再转发，超过就绪超时则返回错误或转给配置的备用服务[[18]](https://keda.sh/http-add-on/0.16/concepts/architecture/)。请求率指标默认用 1 分钟的滑动窗口、1 s 粒度[[19]](https://keda.sh/http-add-on/0.16/concepts/scaling/)，对突发的反应同样受这个窗口拖累。拦截器把冷启动期间的请求暂存起来，等待时长计入请求延迟。

## 第 4 章 · 节点扩缩与冷启动：执行器为什么是分钟级

Pod 层的回路是秒级的，节点层的回路是分钟级的。HPA 和 KEDA 算得再快，新副本要等节点、镜像和进程都就绪才接流。

### 4.1 Cluster Autoscaler：由 Pending 触发的第二层回路

Cluster Autoscaler（CA）每 10 s（`--scan-interval`）检查一次不可调度的 Pod，判断扩哪个节点组能让它们放下[[9]](https://github.com/kubernetes/autoscaler/blob/master/cluster-autoscaler/FAQ.md)。CA 的 SLO 只覆盖从 Pod 被标记为不可调度到 CA 向云厂商发出扩容请求这一段：小集群（少于 100 个节点、每节点最多 30 个 Pod）不超过 30 s、平均约 5 s；100 到 1,000 个节点的集群不超过 60 s、平均约 15 s，并且前提是没有使用 Pod 亲和性。之后的节点开机几乎完全取决于云厂商；FAQ 给出的经验是，在 GCE 上从 CA 发出请求到新节点可调度通常 3 到 4 min，HPA 与 CA 合用时总时延通常约 5 min。CA 等待新节点注册的上限是 15 min（`--max-node-provision-time`），超时后会尝试别的节点组。

缩容方向更慢：节点 request 总和低于可分配资源的 50% 时才算闲置，闲置 10 min（`--scale-down-unneeded-time`）后才会被移除，扩容后 10 min（`--scale-down-delay-after-add`）内不评估缩容[[9]](https://github.com/kubernetes/autoscaler/blob/master/cluster-autoscaler/FAQ.md)。

“节点就绪”本身也是一串依赖其他控制面的步骤。Datadog 的复盘描述了他们的流程：新实例向 Vault 认证并签发证书后注册到集群，再等 Cilium Operator 调用云 API 挂网卡、分配 IP，进入 `NetworkReady` 才完全就绪，之后才轮到调度、拉镜像和启动容器[[20]](https://www.datadoghq.com/blog/engineering/2023-03-08-deep-dive-into-platform-level-recovery/)。任何一步依赖的 API 被限流，节点就停在注册了但未就绪的状态（第 5.2 节）。

### 4.2 Karpenter：攒批选型与合并驱逐

Karpenter 直接观察 Pending Pod 并按约束选择实例类型。它把短时间内到达的 Pending Pod 攒成一批：`BATCH_IDLE_DURATION` 默认 1 s，即 1 s 内没有新的 Pending Pod 就结束本批；`BATCH_MAX_DURATION` 默认 10 s，是一批的最长时间[[21]](https://karpenter.sh/docs/reference/settings/)。实例开机时间仍取决于云厂商。

缩容方向是它和 HPA 交互最多的地方。未显式配置时，NodePool 的中断策略默认是 `consolidationPolicy: WhenEmptyOrUnderutilized`、`consolidateAfter: 0s`，中断预算默认是一条 `nodes: 10%`[[22]](https://karpenter.sh/docs/concepts/disruption/)。HPA 缩容后节点利用率下降，Karpenter 随即合并节点、驱逐 Pod，这又是一次缩容断连（第 5.4 节）；启动慢、缓存热的 Pod 可以用 `karpenter.sh/disruption-cost` 注解让合并优先挑别的节点，或用 `karpenter.sh/do-not-disrupt` 注解把所在节点排除出合并。

![占位 Pod 把分钟级的扩节点移出请求路径](assets/09-autoscaling-loops/fig-07.svg)

占位容量是 CA FAQ 给出的做法[[9]](https://github.com/kubernetes/autoscaler/blob/master/cluster-autoscaler/FAQ.md)：部署一批优先级很低的 pause Pod 占住资源。业务 Pod 需要资源时，调度器抢占这些 pause Pod，业务 Pod 立即落到现有节点上；被逐出的 pause Pod 变成 Pending，触发 CA 在后台扩节点。FAQ 建议给占位 Pod 的 PriorityClass 用 -10，这是能触发集群扩容的最低优先级；CA 默认的优先级截断值是 -10，低于它的 Pod 不触发扩容。这样做把节点供给时延从业务 Pod 的关键路径上挪开，代价是常备的空闲容量。

### 4.3 容器冷启动：镜像拉取、进程启动与就绪探针

节点就绪之后还有三段。

镜像拉取：kubelet 的 `serializeImagePulls` 默认为 true，同一节点上同一时刻只发一个拉取请求[[23]](https://kubernetes.io/docs/reference/config-api/kubelet-config.v1beta1/)[[24]](https://kubernetes.io/blog/2023/05/15/speed-up-pod-startup/)。新节点上往往要先拉 CNI、日志等 DaemonSet 镜像和边车镜像，再拉业务镜像。示意：4 个镜像各需 8、6、10、22 s，串行合计 46 s；设为 false 并用 `maxParallelImagePulls` 限制并发后，理想情况下接近最长的 22 s，实际取决于带宽和运行时。

进程启动与预热：JVM 类加载与 JIT、模型权重加载、缓存预热。这一段的长度差异最大，从几秒到几分钟。

就绪：`startupProbe` 用 `failureThreshold × periodSeconds` 覆盖最坏的启动时间，文档的例子是 30 × 10 s，即最多 300 s；启动探针成功之后存活探针才接管[[25]](https://kubernetes.io/docs/tasks/configure-pod-container/configure-liveness-readiness-startup-probes/)。就绪探针通过后，Pod 才会被加入 Service 的 EndpointSlice。就绪探针放行得太早，第 5.3 节的过冲就会发生；放行得太晚，新副本空转，扩容时延白白变长。

### 4.4 算例：从流量上涨到新副本接流要多久、要多少缓冲

把各段加起来。示意服务：基线 2,000 req/s，单副本满载 100 req/s，HPA 目标 60%，基线副本 $`\lceil 2000 / 60 \rceil = 34`$ 个；负载以每秒 10 req/s 的斜率上涨，相当于每分钟加 600 req/s；新副本接流之前，存量副本的利用率希望不超过 90%。

| 路径 | 传感决策 | 供给器反应 | 节点就绪 | 拉镜像 | 启动预热 | 就绪探针 | 合计 |
|---|---|---|---|---|---|---|---|
| 热节点 + 镜像已缓存 | 45 s | 0 | 0 | 0 | 10 s | 10 s | 65 s |
| 热节点 + 冷镜像 + JVM | 45 s | 0 | 0 | 30 s | 60 s | 10 s | 145 s |
| 新节点 60 s + JVM | 45 s | 10 s | 60 s | 30 s | 60 s | 10 s | 215 s |
| CA + GCE 3.5 min + JVM | 45 s | 10 s | 210 s | 30 s | 60 s | 10 s | 365 s |

传感决策取第 2 章 15 s 配置的最坏值 45 s；供给器反应取 CA 扫描周期 10 s；GCE 的 3.5 min 取 CA FAQ 中 3 到 4 min 的中点[[9]](https://github.com/kubernetes/autoscaler/blob/master/cluster-autoscaler/FAQ.md)；“新节点 60 s”、镜像、启动和探针时长都是示意参数，实际值以自己环境的测量为准。

在总时延 $`T`$ 内，负载涨了 $`rT`$，全部压在现有副本上。要让利用率不超过 $`u_{\text{safe}}`$，常备副本数需要满足：

$$
N_{\text{need}} = \left\lceil \frac{\lambda_0 + rT}{c \cdot u_{\text{safe}}} \right\rceil, \qquad u_{\text{target}} = \frac{\lambda_0}{N_{\text{need}} \cdot c}
$$

![端到端时延从 65 s 拉到 365 s，常备副本要从 34 加到 63](assets/09-autoscaling-loops/fig-06.svg)

四条路径的结果：65 s 路径期间负载涨 650 req/s，34 个副本的利用率升到 77.9%，60% 的目标够用（等效目标 58.8%）；145 s 路径涨 1,450 req/s，不加缓冲时利用率到 101.5%，需要 39 个副本，等效目标 51.3%；215 s 路径需要 47 个，等效目标 42.6%，不加缓冲时 122.1%；365 s 路径涨 3,650 req/s，不加缓冲时 166.2%，需要 63 个副本，等效目标 31.7%。

这组数没有计入死区：负载要先涨过 HPA 10% 的容忍度才会触发扩容，这段增量还要另加进缓冲，计死区后的算法见 [CTL-10](./10-predictive-scaling-headroom.md) 的 1.2 节。

两点结论。第一，目标利用率是端到端时延和流量斜率的函数，60% 这类通用值只在热节点路径上成立。第二，节点时延是最大也最容易移走的一项：占位容量够放下一波扩容的副本时，365 s 路径退化成 145 s 路径，常备副本从 63 个降到 39 个，代价是节点层的空闲占位。缓冲放在副本层还是节点层、按预测提前多少扩，是 [CTL-10](./10-predictive-scaling-headroom.md) 的主题。

大规模系统倾向于把基线交给基于历史的推荐器、把残差交给反应式回路。Google 的 Autopilot 同时调整作业的任务数（水平）和单任务的 CPU、内存上限（垂直），基线来自历史执行数据，再叠加启发式规则[[26]](https://doi.org/10.1145/3342195.3387524)；论文报告的效果数字和它对预测式扩缩的意义见 [CTL-10](./10-predictive-scaling-headroom.md)。

## 第 5 章 · 典型故障与公开事故：字段抢写、执行器卡死、预热过冲与缩容断连

四个场景对应回路的四个部位：执行器被另一个控制器覆盖、执行器在扩容路径上卡住、传感器在冷启动期失真、执行器在缩容时伤到流量。相关的另外三起：Slack 2021-01-04 的 CPU 信号失真见 [CTL-02 第 5.1 节](./02-queueing-for-controllers.md)；Zalando 2026-10 熔断半开与 HPA 缩容互锁见 [CTL-08 第 5.1 节](./08-circuit-breaker-outlier.md)；GitLab.com 2021-06-21 因 SSD 库存不足 GKE 扩不出节点，API 服务受影响，靠新增 `pd-standard` 磁盘节点池并手工扩容缓解[[27]](https://gitlab.com/gitlab-com/gl-infra/production/-/issues/4940)，说明节点供给器的执行范围受云厂商库存约束。

### 5.1 【公开事故】Spotify 2026-09-29：发布系统每次同步都把副本数改回 minReplicas

Spotify 的复盘（2026 年 11 月发布）交代的经过如下[[17]](https://engineering.atspotify.com/2026/11/september-29-outage-incident-report-what-we-learnt)。他们的发布系统通过 ArgoCD 部署两类工作负载：普通 Deployment 和 Argo Rollouts。两项分别测试过的变更合在一起出了冲突：一项把工作负载类型从 Deployment 改成 Argo Rollout，另一项改变了自动 diff 时排除哪些字段。结果设置副本数的字段被纳入了 diff，发布系统在每次同步时把副本数设成最小副本数。正确的行为是由 Kubernetes 的自动扩缩器管理副本数，发布系统不碰这个字段。只有同时使用 Argo Rollouts 并且有测试环境的服务受影响，其中包括维持用户登录状态的关键服务。

时间线（UTC）：13:45 错误开始上升；14:50 起基础设施团队准备额外集群容量，14:50 到 16:30 之间扩容尝试持续失败；16:30 登录开始恢复，大部分区域恢复；17:25 为防止惊群，把登录服务的 CPU 和内存设为平时的 3 倍；19:31 定位到错误缩容的疑似缺陷；19:34 宣布全部恢复，距错误开始 5 小时 49 分钟。恢复开始时登录系统承接的流量是事故前的 200 倍，因为大量客户端缺少访问令牌需要重新签发；一个欧洲区域里，回流的客户端又压垮了认证后面的服务，那些服务在事故期间已经缩了容。

复盘列出的贡献因素可以对到控制回路上：

- **执行器被覆盖**：Argo CD 反复覆盖自动扩缩器管理的副本数，两个控制器在抢同一个字段，后写的赢。HPA 文档专门提醒，启用 HPA 后从清单里删掉 `spec.replicas`，否则每次 apply 都会把副本数改回清单里的值，造成抖动[[1]](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/)。
- **护栏太低**：登录服务的最小副本数太低，挡不住错误缩容。minReplicas 在这里是最后一道护栏，它的取值要按“扩缩器失灵时仍能扛住的流量”来定，按闲时流量定就起不到作用。
- **自动化在错误的时间介入**：自动化重新应用错误配置，拖慢了手工恢复。
- **传感器失真**：过载的服务在弃载时提前丢弃请求，会少报请求流量（第 2.3 节）。
- **恢复本身是一次阶跃**：下游服务在事故期间缩了容，回流流量形成惊群，需要比预想更激进的扩容。

整改项包括阻止发布自动化覆盖自动扩缩器管理的副本数、简化暂停自动化和手工扩容的应急控制、改进从惊群中逐步恢复流量、并把服务与其依赖一起扩容的指引和工具，以及改进过载时的弃载和用量指标[[17]](https://engineering.atspotify.com/2026/11/september-29-outage-incident-report-what-we-learnt)。多个控制器写同一对象时的选主与速率护栏，见 [CTL-12](./12-reconcile-automation-blast-radius.md)。

### 5.2 【公开事故】Datadog 2023-03-08：节点卡在未就绪时，CA 一直加节点到上限

Datadog 的平台恢复复盘写到，这次事故里大量运行 Ubuntu 22.04 的节点在一次 systemd 安全补丁后失去网络并被替换，云上的自动伸缩组在很短时间内重建了数万台实例[[20]](https://www.datadoghq.com/blog/engineering/2023-03-08-deep-dive-into-platform-level-recovery/)。与扩缩回路有关的是 US1（AWS）里三个专门处理指标的大集群，每个超过 4,000 个节点：节点迟迟不能 Ready，数千个 Pod 停在 Pending，CA 从 09:00 UTC 开始加节点，一直加到三个集群各自的上限 6,000 个节点。这些新节点都注册上了，但没有进入 `NetworkReady`：Cilium Operator 给节点挂网卡的 `ec2:CreateNetworkInterface` 调用被限流，06:00 到 15:00 UTC 之间超过 99% 的这类调用被限流。

处置时间线（UTC）：11:20 确认节点因 Cilium Operator 被限流而无法 Ready；12:00 向 AWS 提单申请提高该 API 限额；12:20 在这些集群里停掉 CA，避免继续创建节点；12:30 开始删除未就绪节点，减轻对云 API 的压力；14:55 AWS 确认大幅提高限额；15:15 网卡能正常创建、节点开始 Ready，重新启用 CA[[20]](https://www.datadoghq.com/blog/engineering/2023-03-08-deep-dive-into-platform-level-recovery/)。

从控制回路看，CA 的传感器是 Pending Pod 的数量，它区分不了“没有节点”和“节点有了但没就绪”。每加一个节点，就多一份对同一个被限流 API 的调用，就绪更慢，Pending 一直不减，CA 就继续加，这是一个正反馈环，直到碰上节点数上限这个硬护栏才停。有效的处置恰好是两个反向动作：停掉控制器，减少执行器对共享依赖的压力。

同一篇复盘还记录了恢复后期的两个执行器上限。为处理积压，Pod 自动扩缩器很快调高了期望副本数，先是在 EU1 碰到一个网格内 15,500 个实例的上限（14:18 UTC 达到），解除后，EU1 里三个处理日志和链路追踪的集群又碰到子网 IP 用尽（与上文 US1 的三个指标集群不是同一批）：这三个集群平时用掉约 40% 的 IP（日常在 35% 到 45% 之间），事故中试图扩到平时两倍以上的副本，子网从 3 月 8 日 18:45 UTC 到 3 月 9 日 00:45 UTC 一直是满的，这 6 个小时里积压处理比本可以的速度慢[[20]](https://www.datadoghq.com/blog/engineering/2023-03-08-deep-dive-into-platform-level-recovery/)。IP 地址、实例配额和云 API 限流都是 maxReplicas 之外的隐性执行器上限。

### 5.3 【示意】JVM 预热 CPU 与过早就绪：副本冲到 3 倍

以下为按机制构造的示意场景，数字为算例。10 个已预热的副本，每个 CPU request 1 核；t = 0 时总负载升到 12 核，按 60% 目标稳态需要 $`\lceil 12 / 0.6 \rceil = 20`$ 个副本。新副本在 15 s 时进程起来，在 15 到 60 s 之间做 JIT 编译，额外消耗 1.4 核。HPA 每 15 s 同步一次，按 release-1.37 的分组逻辑，Pod 在 Ready 之后要等一个完整的指标窗口（15 s）才计入，未就绪的 Pod 在扩容方向按 0% 计[[4]](https://github.com/kubernetes/kubernetes/blob/release-1.37/pkg/controller/podautoscaler/replica_calculator.go)。

两种就绪配置：

- **TCP 探针，15 s 就绪**：端口一开就报 Ready。t = 0 时 HPA 按 120% 的利用率一步要到 20 个；t = 30 s 新副本的样本开始计入，它们正处在 JIT 阶段，每个约 200%，平均利用率 130%，HPA 要 44 个，受翻倍限制到 40 个；t = 60 s 第二批副本也在 JIT 中被计入，平均利用率 100%，HPA 算出 67 个，被 `maxReplicas: 60` 截住。60 s 时副本数是 60 个，是需求的 3 倍，过冲 200%。120 s 起利用率降到 20%，但 105 s 之前的高推荐值还在 300 s 的缩容窗口里，这 60 个副本一直保持到 420 s 才缩回 20 个。
- **预热完才就绪，60 s 就绪**：`startupProbe` 或带预热检查的就绪探针在 JIT 结束后才放行。新副本在 60 s 前一直被当作未就绪，扩容方向按 0% 计，折算后比值为 $`10 \times 120\% / 20 / 60\% = 1.0`$，落在容忍度内，HPA 停在 20 个，不再追加。

![就绪探针过早放行，JVM 预热 CPU 把副本推到 3 倍](assets/09-autoscaling-loops/fig-08.svg)

过早就绪还让新副本在 JIT 期间就接流量，请求延迟变差；过冲之后的缩容又带来第 5.4 节的断连。修正手段按优先级排：让就绪信号反映真实的可服务状态；在此基础上把 `--horizontal-pod-autoscaler-cpu-initialization-period` 设得覆盖启动时长（这是集群级参数；单独调大它，对已经 Ready 且样本完全落在 Ready 之后的 Pod 不起作用）[[1]](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/)；对启动开销大的服务改用请求率等不受预热影响的指标；或者用 `behavior.scaleUp` 的策略限制单步扩容幅度，让控制器在新副本的样本稳定前不要连跳几步。

### 5.4 【示意】缩容断连：路由收敛、preStop 与宽限期

以下为按机制构造的示意场景，数字为算例。Kubernetes 文档写明，Pod 开始优雅终止的同时，控制面开始评估把它从 EndpointSlice 中移除；终止中的端点 `ready` 恒为 false，负载均衡器不再给它常规流量[[28]](https://kubernetes.io/docs/concepts/workloads/pods/pod-termination/)。两件事并行发生，各个代理什么时候收到更新，取决于 EndpointSlice 传播和代理自身的配置下发。另一条规则是，宽限期在 `preStop` 钩子执行之前就开始倒计时[[29]](https://kubernetes.io/docs/concepts/containers/container-lifecycle-hooks/)，默认 `terminationGracePeriodSeconds` 为 30 s；`preStop` 到期仍未结束时，kubelet 只会再给一次 2 s 的延长。

示意参数：被缩掉的副本承接 80 req/s；端点删除在 0 到 9 s 之间均匀地传播到各个调用方代理（p99 为 9 s）；最长请求 20 s。

- **没有 preStop**：进程收到 SIGTERM 后 1.5 s 关闭监听端口。1.5 s 到 9 s 这 7.5 s 里，还没收到更新的代理继续把请求发过来，丢失的请求数是 $`\int_{1.5}^{9} 80 \times (1 - t/9)\,dt = 250`$ 个，表现为每次缩容都有一小撮 502 或连接重置。
- **preStop 12 s，宽限 30 s**：`preStop` 里保持接流 12 s，覆盖 9 s 的传播。最后一个请求最晚在 9 s 到达，20 s 后在 29 s 完成，距 30 s 的宽限期只剩 1 s 余量；如果最长请求是 25 s，就会在 34 s 才完成，超出宽限期 4 s，被 SIGKILL 截断。
- **preStop 12 s，宽限 45 s**：同样在 29 s 排空，余量 16 s。

![preStop 要盖住路由收敛，宽限期要盖住排空](assets/09-autoscaling-loops/fig-09.svg)

规则可以写成两条不等式：$`T_{\text{preStop}} \ge T_{\text{prop,p99}}`$，$`T_{\text{grace}} \ge \min(T_{\text{prop,p99}}, T_{\text{preStop}}) + T_{\text{req,max}} + \text{余量}`$。前一条防前端竞态，后一条防后端截断。

长连接服务还有一层。示意：100,000 条长连接分布在 20 个副本上，每个 5,000 条。默认策略一步从 20 缩到 10，50,000 条连接若在 30 s 内重连，每个存活副本承受 166.7 次/s；改成每 60 s 最多缩 2 个，每步 10,000 条连接在 60 s 内迁到 18 个副本，每个 9.3 次/s，降为 1/18。TLS 握手和认证都耗 CPU，重连速率决定了缩容会不会引发新一轮扩容。节点合并驱逐同样适用这两条规则，Karpenter 的中断预算和 PodDisruptionBudget 共同限制一次驱逐的范围[[22]](https://karpenter.sh/docs/concepts/disruption/)。

## 第 6 章 · Runbook：扩不出、过冲、误缩与缩容报错

- [ ] **看 HPA 自己怎么说**：`kubectl describe hpa <name>` 读 Conditions。原因 `TooManyReplicas` 表示顶到 maxReplicas，`ScaleUpLimit` 表示被扩容策略限速，`ScaleDownStabilized` 表示稳定窗口在保持高位[[11]](https://github.com/kubernetes/kubernetes/blob/release-1.37/pkg/controller/podautoscaler/horizontal.go)；`ScalingActive` 为 False 说明指标取不到，先修指标。
- [ ] **核对显示值和折算值**：status 里的利用率是折算前的就绪 Pod 均值[[1]](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/)。若显示超过目标 1.1 倍而副本不动，数一下 `kubectl get pods -l <selector> --field-selector=status.phase=Pending` 与未就绪 Pod；就绪副本数与未就绪数相当时，按第 1.2 节估算就绪副本需要的利用率（10 + 10 时为 132%）。
- [ ] **查 Pending 是否在等节点**：`kubectl describe pod <pending-pod>`，看 `TriggeredScaleUp` 或 `NotTriggerScaleUp` 事件；`kubectl -n kube-system get configmap cluster-autoscaler-status -o yaml`，最后更新时间超过 3 min 说明 CA 本身有问题（正常约 10 s）[[9]](https://github.com/kubernetes/autoscaler/blob/master/cluster-autoscaler/FAQ.md)。
- [ ] **查节点是否注册了但不 Ready**：`kubectl get nodes | grep -c NotReady`。未就绪节点持续增加而 Pending 不减时，先暂停节点扩缩（把 CA 副本数设为 0 或调低节点组上限），再查 CNI、证书、云 API 限流，参照第 5.2 节。
- [ ] **查谁在写 spec.replicas**：`kubectl get deploy <name> -o yaml --show-managed-fields`，看 `spec.replicas` 的 manager。除 HPA 所用的 scale 子资源外还有发布系统、GitOps 或脚本在写，就是第 5.1 节的字段抢写；从清单里删掉 `spec.replicas`，或在 GitOps 工具里把该字段排除出 diff[[1]](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/)。
- [ ] **量信号时延**：`kubectl get --raw /apis/metrics.k8s.io/v1beta1/namespaces/<ns>/pods | jq '.items[0] | {timestamp, window}'`，用当前时间减 `timestamp` 得到样本年龄；样本年龄加窗口加 15 s 超过 60 s 时，按第 2 章检查 metrics-server 的 `--metric-resolution` 与查询窗口。
- [ ] **查边车稀释**：用 `kubectl top pod <pod> --containers` 对比业务容器与边车的用量。业务容器利用率高出 Pod 级利用率 20 个百分点以上时，改用 `ContainerResource` 指标[[1]](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/)。
- [ ] **查预热过冲**：新副本创建后 60 s 内的 CPU 高于老副本 1.5 倍以上，并且 HPA 在两三个周期内连续翻倍，按第 5.3 节检查就绪探针是否早于预热结束；在 `behavior.scaleUp` 里加 `Pods` 策略限速作为临时处置。
- [ ] **查 KEDA 两段**：`kubectl get scaledobject <name> -o yaml` 看 Ready、Active 条件与生成的 HPA 名称，再 `kubectl describe hpa keda-hpa-<name>`。副本在 0 与高位之间周期性往返、周期接近 `cooldownPeriod` 加缩容窗口时，按第 3.3 节改用速率型指标或抬高 `minReplicaCount`。
- [ ] **查 fallback 是否生效**：scaler 连续失败超过 `failureThreshold` 时 HPA 拿到的是 fallback 值[[8]](https://keda.sh/docs/latest/reference/scaledobject-spec/)。副本数恰好停在 `fallback.replicas` 时，先查事件源的连通性和凭据。
- [ ] **查缩容断连**：缩容或节点合并时 5xx、连接重置上升，比较 `preStop` 时长与端点传播 p99、`terminationGracePeriodSeconds` 与 `preStop` 加最长请求时长。前者不足补 `preStop`，后者不足加宽限期；长连接服务把 `behavior.scaleDown` 改成按 `Pods` 每 60 s 小步缩。
- [ ] **算一次缓冲**：把基线流量、单副本容量、最大斜率和实测端到端时延代入第 4.4 节公式；算出的等效目标低于当前目标 10 个百分点以上时，考虑占位容量或预测式扩缩（[CTL-10](./10-predictive-scaling-headroom.md)）。

## 延伸阅读

- 📎 [CTL-01｜控制论底座｜反馈回路解剖：传感、控制器与执行器，时延、增益、死区与迟滞](./01-feedback-loop-anatomy.md)
- 📎 [CTL-02｜控制论底座｜排队论给控制器的约束：利特尔定律、利用率拐点、尾延迟放大与滞后信号](./02-queueing-for-controllers.md)
- 📎 [CTL-08｜过载与准入｜熔断与异常摘除的动态行为：半开探测、恢复振荡、摘除上限与负载均衡联动](./08-circuit-breaker-outlier.md)
- 📎 [CTL-10｜伸缩与编排｜预测式扩缩与容量缓冲：预测误差、提前量、缓冲量算术与预测失效时的回退](./10-predictive-scaling-headroom.md)
- 📎 [CTL-12｜伸缩与编排｜协调循环与自动化爆炸半径：选主、reconcile 风暴、级联驱逐与速率护栏](./12-reconcile-automation-blast-radius.md)
- 📎 [SRE-18｜云原生｜Kubernetes 时代的 SRE：控制循环、声明式与工作负载生命周期](https://zyaochen.github.io/sre-runbook/18-kubernetes-sre/)
- 📎 [SYS-14｜集群与混部｜Kubernetes 调度与拓扑对齐：打分流水线、CPU/Topology Manager 与调度吞吐](https://zyaochen.github.io/sre-system/14-k8s-scheduler-numa/)
- 📎 [SYS-12｜容器运行时｜镜像存储与运行时链路：OverlayFS、按需拉取、containerd、runc 与 PLEG](https://zyaochen.github.io/sre-system/12-overlayfs-oci-cri/)
- 📎 [OBS-09｜时序与高基数｜时序查询算术与慢查询治理：rate/increase 窗口盲区、子查询扫描放大、Recording Rule 分层与规则评估延迟](https://zyaochen.github.io/sre-observability/09-promql-recording-burnrate/)

## 参考文献

[1] Kubernetes Documentation. Horizontal Pod Autoscaling (2026) [https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/)

[2] Kubernetes SIG Autoscaling. KEP-4951: Configurable tolerance for HPA (2024) [https://github.com/kubernetes/enhancements/blob/master/keps/sig-autoscaling/4951-configurable-hpa-tolerance/README.md](https://github.com/kubernetes/enhancements/blob/master/keps/sig-autoscaling/4951-configurable-hpa-tolerance/README.md)

[3] Kubernetes Documentation. Feature Gates (2026) [https://kubernetes.io/docs/reference/command-line-tools-reference/feature-gates/](https://kubernetes.io/docs/reference/command-line-tools-reference/feature-gates/)

[4] Kubernetes Authors. pkg/controller/podautoscaler/replica_calculator.go, release-1.37 (2026) [https://github.com/kubernetes/kubernetes/blob/release-1.37/pkg/controller/podautoscaler/replica_calculator.go](https://github.com/kubernetes/kubernetes/blob/release-1.37/pkg/controller/podautoscaler/replica_calculator.go)

[5] Kubernetes SIGs. metrics-server manifests/base/deployment.yaml (2026) [https://github.com/kubernetes-sigs/metrics-server/blob/master/manifests/base/deployment.yaml](https://github.com/kubernetes-sigs/metrics-server/blob/master/manifests/base/deployment.yaml)

[6] Kubernetes SIGs. metrics-server FAQ (2026) [https://github.com/kubernetes-sigs/metrics-server/blob/master/FAQ.md](https://github.com/kubernetes-sigs/metrics-server/blob/master/FAQ.md)

[7] KEDA Authors. Scaling Deployments, StatefulSets & Custom Resources, KEDA v2.21 (2026) [https://keda.sh/docs/latest/concepts/scaling-deployments/](https://keda.sh/docs/latest/concepts/scaling-deployments/)

[8] KEDA Authors. ScaledObject specification, KEDA v2.21 (2026) [https://keda.sh/docs/latest/reference/scaledobject-spec/](https://keda.sh/docs/latest/reference/scaledobject-spec/)

[9] Kubernetes SIG Autoscaling. Cluster Autoscaler FAQ (2026) [https://github.com/kubernetes/autoscaler/blob/master/cluster-autoscaler/FAQ.md](https://github.com/kubernetes/autoscaler/blob/master/cluster-autoscaler/FAQ.md)

[10] Kubernetes SIG Autoscaling. KEP-853: Configurable scale up/down velocity for HPA (2019) [https://github.com/kubernetes/enhancements/blob/master/keps/sig-autoscaling/853-configurable-hpa-scale-velocity/README.md](https://github.com/kubernetes/enhancements/blob/master/keps/sig-autoscaling/853-configurable-hpa-scale-velocity/README.md)

[11] Kubernetes Authors. pkg/controller/podautoscaler/horizontal.go, release-1.37 (2026) [https://github.com/kubernetes/kubernetes/blob/release-1.37/pkg/controller/podautoscaler/horizontal.go](https://github.com/kubernetes/kubernetes/blob/release-1.37/pkg/controller/podautoscaler/horizontal.go)

[12] Kubernetes Documentation. Feature Gates (removed) (2026) [https://kubernetes.io/docs/reference/command-line-tools-reference/feature-gates-removed/](https://kubernetes.io/docs/reference/command-line-tools-reference/feature-gates-removed/)

[13] Monzo. Autoscaling Monzo (2020) [https://monzo.com/blog/2020/10/19/autoscaling-monzo](https://monzo.com/blog/2020/10/19/autoscaling-monzo)

[14] Kubernetes Documentation. Resource metrics pipeline (2026) [https://kubernetes.io/docs/tasks/debug/debug-cluster/resource-metrics-pipeline/](https://kubernetes.io/docs/tasks/debug/debug-cluster/resource-metrics-pipeline/)

[15] Knative Authors. Additional autoscaling configuration for Knative Pod Autoscaler (2026) [https://knative.dev/docs/serving/autoscaling/kpa-specific/](https://knative.dev/docs/serving/autoscaling/kpa-specific/)

[16] Kubernetes SIG Autoscaling. KEP-6003: Configurable sync period for HPA (2026) [https://github.com/kubernetes/enhancements/blob/master/keps/sig-autoscaling/6003-configurable-hpa-sync-period/README.md](https://github.com/kubernetes/enhancements/blob/master/keps/sig-autoscaling/6003-configurable-hpa-sync-period/README.md)

[17] Spotify Engineering. September 29 Outage Incident Report: What we learnt (2026-11-27) [https://engineering.atspotify.com/2026/11/september-29-outage-incident-report-what-we-learnt](https://engineering.atspotify.com/2026/11/september-29-outage-incident-report-what-we-learnt)

[18] KEDA Authors. HTTP Add-on v0.16: Architecture (2026) [https://keda.sh/http-add-on/0.16/concepts/architecture/](https://keda.sh/http-add-on/0.16/concepts/architecture/)

[19] KEDA Authors. HTTP Add-on v0.16: Scaling (2026) [https://keda.sh/http-add-on/0.16/concepts/scaling/](https://keda.sh/http-add-on/0.16/concepts/scaling/)

[20] Laurent Bernaille, Datadog. 2023-03-08 incident: A deep dive into the platform-level recovery (2023) [https://www.datadoghq.com/blog/engineering/2023-03-08-deep-dive-into-platform-level-recovery/](https://www.datadoghq.com/blog/engineering/2023-03-08-deep-dive-into-platform-level-recovery/)

[21] Karpenter Authors. Settings (2026) [https://karpenter.sh/docs/reference/settings/](https://karpenter.sh/docs/reference/settings/)

[22] Karpenter Authors. Disruption (2026) [https://karpenter.sh/docs/concepts/disruption/](https://karpenter.sh/docs/concepts/disruption/)

[23] Kubernetes Documentation. Kubelet Configuration (v1beta1) (2026) [https://kubernetes.io/docs/reference/config-api/kubelet-config.v1beta1/](https://kubernetes.io/docs/reference/config-api/kubelet-config.v1beta1/)

[24] Kubernetes Blog. Kubernetes 1.27: updates on speeding up Pod startup (2023) [https://kubernetes.io/blog/2023/05/15/speed-up-pod-startup/](https://kubernetes.io/blog/2023/05/15/speed-up-pod-startup/)

[25] Kubernetes Documentation. Configure Liveness, Readiness and Startup Probes (2026) [https://kubernetes.io/docs/tasks/configure-pod-container/configure-liveness-readiness-startup-probes/](https://kubernetes.io/docs/tasks/configure-pod-container/configure-liveness-readiness-startup-probes/)

[26] K. Rzadca, P. Findeisen, J. Swiderski et al. Autopilot: Workload Autoscaling at Google Scale. EuroSys (2020) [https://doi.org/10.1145/3342195.3387524](https://doi.org/10.1145/3342195.3387524)

[27] GitLab. Production incident #4940: GKE unable to scale due to lack of SSD availability (2021-06-21) [https://gitlab.com/gitlab-com/gl-infra/production/-/issues/4940](https://gitlab.com/gitlab-com/gl-infra/production/-/issues/4940)

[28] Kubernetes Documentation. Termination of Pods (2026) [https://kubernetes.io/docs/concepts/workloads/pods/pod-termination/](https://kubernetes.io/docs/concepts/workloads/pods/pod-termination/)

[29] Kubernetes Documentation. Container Lifecycle Hooks (2026) [https://kubernetes.io/docs/concepts/containers/container-lifecycle-hooks/](https://kubernetes.io/docs/concepts/containers/container-lifecycle-hooks/)

---

上一篇：[CTL-08｜过载与准入｜熔断与异常摘除的动态行为：半开探测、恢复振荡、摘除上限与负载均衡联动](./08-circuit-breaker-outlier.md) · [目录](./README.md) · 下一篇：[CTL-10｜伸缩与编排｜预测式扩缩与容量缓冲：预测误差、提前量、缓冲量算术与预测失效时的回退](./10-predictive-scaling-headroom.md)
