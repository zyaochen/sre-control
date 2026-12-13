# CTL-10｜伸缩与编排｜预测式扩缩与容量缓冲：预测误差、提前量、缓冲量算术与预测失效时的回退

> **一句话**：扩容要等实例拉起，流量不等；当就绪时延长过流量爬坡的时间，反应式控制器只能靠常驻缓冲撑过盲窗。预测式扩缩把可预测的那部分爬坡提前买下，代价是按预测误差的分位数多留一份余量，并且要有一条预测失效时退回反应式的路。
>
> 🎯 **这篇文档解决什么问题**：线上常见四个反直觉现象。HPA 开着，目标利用率也只设了 70%，每天早高峰前几分钟延迟照样变差；上了预测模型、按预测均值扩容，高峰期仍有一半时段欠配；预测器把上周一次故障的流量凹坑当成规律，本周同一时刻少配机器；给预测和反应式两个控制器取平均，结果两头都慢。
>
> 使用方式：第 1 章算反应式扩缩需要的缓冲下限；第 2 章讲预测什么、看多远、哪些变化预测不到；第 3 章按误差分位数算缓冲量和它的成本；第 4 章讲两个控制器怎样合成、预测失效时怎样回退；第 5 章是三起公开事故和一个示意场景。值班排障可直接翻到第 6 章。文中公开资料核对于 2026 年 12 月。

## 导读 · 先给结论

- **反应式扩缩的缓冲下限由就绪时延和爬坡速率决定**：负载从 4,000 req/s 起以每分钟 600 req/s 爬升、HPA 容忍度 10% 时，冷节点就绪 240 s 需要常驻 70.0% 的缓冲，换成 36 s 就绪的温池只要 19.0%。Netflix 的 Scryer 博客列出的反应式扩缩第一个短板就是实例启动要 10 到 45 分钟，期间现有服务器很脆弱 [[1]](https://netflixtechblog.com/scryer-netflixs-predictive-auto-scaling-engine-a3f8fc922270)。
- **预测对象选入口到达率**：利用率是扩缩的结果，扩完就被压低，发版还会改变单请求开销 [[2]](https://netflixtechblog.com/scryer-netflixs-predictive-auto-scaling-engine-part-2-bb9c4f9b9385)。后端完成量在过载时被截断，Pokémon GO 迁到 GCLB 后才发现真实需求比此前观测高 200% [[3]](https://sre.google/workbook/managing-load/)，旧监控只看到了 33.3%。
- **缓冲按分位数留，欠配和冗余的代价比决定取哪个分位数**：欠配损失是冗余成本的 99 倍时，最优配置点是需求分布的 q0.99，评估它用的分段线性（pinball）损失正是对分位数一致的评分函数 [[4]](https://arxiv.org/abs/0912.0902)。在需求 N(4,000, 400²) 的示意里，这比按均值多 10 个副本（+25%），期望总损失从每小时 15.96 美元降到 1.07 美元；误差分布带重尾时，按正态算的 q0.99 实际越限 1.90%。
- **提前量只需盖住就绪时延，看得越远误差越宽**：AWS 预测扩缩的提前启动参数 `SchedulingBufferTime` 未指定时默认 300 s [[5]](https://docs.aws.amazon.com/autoscaling/ec2/APIReference/API_PredictiveScalingConfiguration.html)。按随机游走式外推，q0.99 缓冲从提前 5 分钟的 4.7% 涨到 60 分钟的 16.1% [[6]](https://otexts.com/fpp3/toolbox.html)。示意参数下，就绪时延短于约 37 s 时，预测多留的误差缓冲比它省下的爬坡缓冲还多。
- **两个控制器取较大值，缩容只听反应式，预测器默认只出数不执行**：AWS 在多条策略同时生效时取各策略期望容量的最大值，预测策略本身不缩容 [[7]](https://docs.aws.amazon.com/autoscaling/ec2/userguide/predictive-scaling-policy-overview.html)，新建策略默认是 ForecastOnly [[5]](https://docs.aws.amazon.com/autoscaling/ec2/APIReference/API_PredictiveScalingConfiguration.html)。示意仿真里取较大值把丢弃请求比例压到 0.97%，取平均是 1.80%，纯预测因漏掉一次突发而达到 11.61%。

本篇在全书四个维度上的落点：信号与时延，是就绪时延、提前量和预测误差随提前量的增长；增益与稳定，是两个控制器的合成规则和缩容稳定窗口；执行与爆炸半径，是缓冲分几层、每层多快能顶上；护栏与回退，是 ForecastOnly、残差越限判据、最大容量上限和静态下限。反馈回路与死区的定义见 [CTL-01](./01-feedback-loop-anatomy.md)，利用率拐点见 [CTL-02](./02-queueing-for-controllers.md)，HPA 本身的算法与稳定窗口见 [CTL-09](./09-autoscaling-loops.md)。容量规划（按季度、按采购周期的需求预测与水位线）属于 [SRE-10](https://zyaochen.github.io/sre-runbook/10-capacity-overload/)，本篇只讲分钟到小时尺度上的预测控制器。

![预测器提前下单、反应式兜底，两路取大后交给分层缓冲执行](assets/10-predictive-scaling-headroom/fig-01.svg)

| 章节 | 回答的线上问题 | 核心机制 | 首选工具 |
|---|---|---|---|
| 第 1 章 · 反应式盲窗 | 开着 HPA 为何高峰前几分钟仍过载 | 缓冲下限 $`h = \delta + rT_{\text{ready}}/L_0`$ | Pod 就绪时间、入口 req/s 斜率 |
| 第 2 章 · 预测器 | 预测哪个指标、看多远、哪些预测不到 | 外生到达率、多重季节性、$`\sigma_h`$ 随提前量增长 | ForecastOnly、`get-predictive-scaling-forecast` |
| 第 3 章 · 缓冲量算术 | 留多少余量、p99 的代价是多少 | 临界分位数 $`c_u/(c_u+c_o)`$、经验分位数、组合缓冲 | 残差分位数、温池、占位 Pod |
| 第 4 章 · 合成与回退 | 两个控制器怎样合成，预测失效怎样退 | 取较大值、缩容只听反应式、越限次数判据 | `max` 合成、默认预热、计划操作 |
| 第 5 章 · 典型故障与公开事故 | 真实事故坏在回路哪一段 | 输入截断、发布吃掉缓冲、启动路径失效 | Pokémon GO、GitHub、Neon 复盘 |
| 第 6 章 · Runbook | 上线、大促前和值班时逐项查什么 | 12 条检查项 | CLI、PromQL 与阈值 |

## 第 1 章 · 反应式扩缩的盲窗：缓冲下限由就绪时延和爬坡速率决定

反应式控制器再快，也要等负载真的涨起来才下单，新实例还要再过一段就绪时延才能接流量。这段时间里的全部增量只能由已经在线的实例吸收，所以缓冲量有一个由物理时延决定的下限，调控制器参数改变不了它。

### 1.1 盲窗由哪几段组成

从流量开始爬升到新副本真正分担请求，中间要依次经过四段时间：

1. **采样与聚合**：HPA 每个同步周期查询一次指标，默认 15 s [[8]](https://kubernetes.io/docs/tasks/run-application/horizontal-pod-autoscale/)；指标本身还带着采集和聚合窗口的滞后（[CTL-09](./09-autoscaling-loops.md) 有逐段拆解）。
2. **死区穿越**：HPA 在当前指标值与目标值之比落在 1.0 附近的容忍度内时不动作，容忍度默认 0.1 [[8]](https://kubernetes.io/docs/tasks/run-application/horizontal-pod-autoscale/)。线性爬坡下，负载要先多涨 10% 才会触发第一次扩容。
3. **供给**：调度、拉节点、拉镜像。节点要现开时这一段是分钟级；镜像不在本地时同样慢，Cloudflare 的构建容器不预热时拉取并解压镜像约 75 s，预热镜像后新容器 10 s 内起来 [[9]](https://blog.cloudflare.com/container-platform-preview/)。
4. **应用初始化**：装包、加载配置、建连接池、预热缓存。AWS 博客里的示例实例从启动到完成初始化用了 243 s [[10]](https://aws.amazon.com/blogs/compute/scaling-your-applications-faster-with-ec2-auto-scaling-warm-pools/)；Scryer 的作者给出的 Netflix 实例启动时间是 10 到 45 分钟 [[1]](https://netflixtechblog.com/scryer-netflixs-predictive-auto-scaling-engine-a3f8fc922270)。AWS 对实例预热时间的建议是拿不准就从 300 s 开始调 [[11]](https://docs.aws.amazon.com/autoscaling/ec2/userguide/ec2-auto-scaling-default-instance-warmup.html)。

下文把第 3、4 段合称就绪时延 $`T_{\text{ready}}`$，死区穿越单独计算。

### 1.2 缓冲量下限的算术

设爬坡前负载为 $`L_0`$，此后以速率 $`r`$ 线性上升，控制器容忍度为 $`\delta`$。负载涨过 $`\delta L_0`$ 时触发扩容，再过 $`T_{\text{ready}}`$ 第一批新副本就绪。在此之前，现有容量 $`C_0`$ 要盖住那一刻的负载：

$$C_0 \ge L_0(1+\delta) + r\,T_{\text{ready}}, \qquad h = \frac{C_0 - L_0}{L_0} = \delta + \frac{r\,T_{\text{ready}}}{L_0}, \qquad u_{\max} = \frac{1}{1+h}$$

$`h`$ 是相对基线的缓冲比例，$`u_{\max}`$ 是还能撑过这次爬坡的最高稳态利用率。下面取 $`L_0 = 4{,}000`$ req/s、$`r = 10`$ req/s²（每分钟 600 req/s），对四档就绪时延计算（`calc/10.py` 第 1 章，示意参数）：

| 就绪方式（示意时延） | 不计死区：增量 / 缓冲 | 计 10% 死区：增量 / 缓冲 | 最高稳态利用率（计死区） |
|---|---|---|---|
| 占位 Pod，镜像已在本地（10 s） | 100 req/s / 2.5% | 500 req/s / 12.5% | 88.9% |
| 温池实例（36 s） | 360 req/s / 9.0% | 760 req/s / 19.0% | 84.0% |
| 冷节点加初始化（240 s） | 2,400 req/s / 60.0% | 2,800 req/s / 70.0% | 58.8% |
| 重状态服务（600 s） | 6,000 req/s / 150.0% | 6,400 req/s / 160.0% | 38.5% |

10 s 对应第 1.1 节节点和镜像都已就位的情形，36 s 取自 AWS 温池博客的实测，240 s 是同一博客冷启动实测 243 s 的取整 [[10]](https://aws.amazon.com/blogs/compute/scaling-your-applications-faster-with-ec2-auto-scaling-warm-pools/)，600 s 是 Scryer 给出的启动时间下限 [[1]](https://netflixtechblog.com/scryer-netflixs-predictive-auto-scaling-engine-a3f8fc922270)。就绪时延从 36 s 变成 240 s，缓冲比例从 19.0% 变成 70.0%；到 600 s 时，稳态利用率只能压在 38.5% 以下，六成以上的机器常年陪跑。

把同一组参数换成常见配法看得更具体：目标利用率 70%，即容量 5,714 req/s，余量 1,714 req/s（42.9%）。负载在第 40 s 越过 4,400 req/s 触发扩容，第 171 s 达到 5,714 req/s 把余量吃完，第一批新副本要到第 280 s 才就绪，那时负载已是 6,800 req/s。中间 109 s 没有任何新容量到位；而且第 40 s 那次扩容是按 4,400 req/s 和 70% 目标下的单，只够 6,286 req/s，盖不住第 280 s 的 6,800 req/s，爬坡若持续，过载在第 280 s 之后还会延续。这段过载足以让队列堆满、超时和重试开始放大负载，这是 [CTL-03](./03-metastable-failures.md) 讲的亚稳态的常见入口。

![按 70% 目标利用率留的余量在第 171 秒用完，新副本第 280 秒才到](assets/10-predictive-scaling-headroom/fig-02.svg)

调大 HPA 的扩容步长救不了这个窗口：步长决定一次要多少副本，决定不了副本多久能接流量。能动的只有三样东西：降低 $`T_{\text{ready}}`$（温池、占位 Pod、镜像预热），提高 $`C_0`$（常驻缓冲），或者在爬坡开始之前就下单，也就是预测。

### 1.3 反应式还有两处结构性弱点

Scryer 第一篇博客列了反应式扩缩在 Netflix 场景下的另外两个问题 [[1]](https://netflixtechblog.com/scryer-netflixs-predictive-auto-scaling-engine-a3f8fc922270)。一是故障后的反弹：一次故障让进入流量突然下降，反应式控制器据此缩容，故障恢复后有时紧跟着一轮重试风暴，集群却已经缩小。二是同一个集群在一天里规模差别很大，有的时段在只有最大规模 20% 的机群上快速爬升，有的时段在 80% 规模上缓慢增长，一套固定的扩容规则很难同时适配两者。

这两点都指向同一个结论：反应式控制器只看现在，它无法区分一次故障造成的下跌和一次真实的需求下降。要区分，需要知道这个时刻通常有多少流量，也就是需要一个预测器。重试风暴的放大算术见 [CTL-07](./07-retry-budget-deadline.md)。

## 第 2 章 · 预测器：预测什么、看多远、哪些变化预测不到

预测器在控制回路里是一条前馈支路：在时刻 $`t`$ 估计 $`t + T_{\text{lead}}`$ 的负载，提前下单。它能提前多少、准到什么程度，取决于选了哪个信号、数据里有哪些周期，以及看得多远。

### 2.1 预测外部到达率，再换算副本数

Scryer 第二篇博客解释了为什么不预测 load average：它是扩缩的结果，去预测一个会被预测本身改变的量太复杂 [[2]](https://netflixtechblog.com/scryer-netflixs-predictive-auto-scaling-engine-part-2-bb9c4f9b9385)。他们给可预测指标定了两个条件：有清晰、相对稳定、最好重复出现的模式；与集群性能无关，因为代码部署频繁，每次部署的性能都可能不同。据此 Scryer 默认预测每秒请求数，再用单机平均吞吐把它换算成集群规模，单机吞吐来自监控或压测，也可以手工覆盖 [[2]](https://netflixtechblog.com/scryer-netflixs-predictive-auto-scaling-engine-part-2-bb9c4f9b9385)。

把预测拆成两步还有一个工程上的好处：新版本让单请求变重时，只需更新除数，流量模型不受影响。云厂商的托管预测在这一点上有各自的约束。AWS 的预测扩缩假设伸缩组同构、每台实例容量相同，混用 vCPU 数或网络带宽不同的机型时预测容量会不准 [[7]](https://docs.aws.amazon.com/autoscaling/ec2/userguide/predictive-scaling-policy-overview.html)；Google Compute Engine 的预测扩缩只支持 CPU 利用率作为扩缩指标 [[12]](https://docs.cloud.google.com/compute/docs/autoscaler/predictive-autoscaling)，这意味着发版改变了单请求 CPU 开销后，历史曲线的含义也跟着变了。

后端完成量看上去是外部需求，但它在过载时会被截断。Pokémon GO 迁移到 GCLB 时，团队才发现真实客户端需求比此前观测高 200%：此前前端代理来不及接受的连接被拒绝，而这些拒绝没有出现在入站请求的监控里 [[3]](https://sre.google/workbook/managing-load/)。按 200% 换算，旧监控只看到了真实需求的 33.3%。拿截断后的数据训练预测器，得到的是上一次过载时的天花板。SRE Workbook 在这个案例后的结论是尽量在离客户端最近的地方测量负载 [[3]](https://sre.google/workbook/managing-load/)。

![预测外部到达率，不预测被扩缩改写过的利用率](assets/10-predictive-scaling-headroom/fig-03.svg)

### 2.2 季节性、节假日和一次性事件

在线流量通常同时有几重周期。FPP3 指出小时级数据一般有日、周、年三种季节性，并用银行呼叫中心每 5 分钟的来电量演示：日周期 169 个点、周周期 845 个点，STL 可以一次分解出多个季节分量 [[13]](https://otexts.com/fpp3/advanced.html)。节假日的常规做法是加虚拟变量；复活节这种日期每年变化、影响持续数天的节日，同样用虚拟变量标出所在时段。只持续一个周期的干扰（比如一次故障）用 spike 变量处理，它等价于把那个点当离群值剔除 [[14]](https://otexts.com/fpp3/regression.html)。

Scryer 用两种算法覆盖这几件事 [[2]](https://netflixtechblog.com/scryer-netflixs-predictive-auto-scaling-engine-part-2-bb9c4f9b9385)：一种基于 FFT，把流量看成多个正弦曲线的叠加，过滤高频低幅的噪声，并用统计方法识别故障造成的跌落，迭代修正数据后重新平滑；另一种对过去若干天同一时刻附近的数据点做线性回归，越近的日子取的点越多。两者的结果由一个可插拔的组合器合成。节假日则在生成扩缩计划时用前后置钩子额外加实例。

托管服务把这些简化成了固定的节拍和边界：

| 项 | AWS EC2 Auto Scaling 预测扩缩 | Google Compute Engine 预测扩缩 |
|---|---|---|
| 最少历史 | 24 小时，两周更有效 [[7]](https://docs.aws.amazon.com/autoscaling/ec2/userguide/predictive-scaling-policy-overview.html) | 3 天 [[12]](https://docs.cloud.google.com/compute/docs/autoscaler/predictive-autoscaling) |
| 使用历史 | 最多过去 14 天 [[7]](https://docs.aws.amazon.com/autoscaling/ec2/userguide/predictive-scaling-policy-overview.html) | 最多 3 周 [[12]](https://docs.cloud.google.com/compute/docs/autoscaler/predictive-autoscaling) |
| 预测形态 | 未来 48 小时、逐小时，每 6 小时更新 [[7]](https://docs.aws.amazon.com/autoscaling/ec2/userguide/predictive-scaling-policy-overview.html) | 基于日、周模式 [[12]](https://docs.cloud.google.com/compute/docs/autoscaler/predictive-autoscaling) |
| 明确不做 | 预测下降时不缩容 [[7]](https://docs.aws.amazon.com/autoscaling/ec2/userguide/predictive-scaling-policy-overview.html) | 不预测月度、年度、一次性事件和短于 10 分钟的模式 [[12]](https://docs.cloud.google.com/compute/docs/autoscaler/predictive-autoscaling) |
| 一次性事件 | 用计划操作临时抬高最小容量覆盖预测 [[15]](https://docs.aws.amazon.com/autoscaling/ec2/userguide/predictive-scaling-overriding-forecast-capacity.html) | 用基于计划的自动扩缩 [[12]](https://docs.cloud.google.com/compute/docs/autoscaler/predictive-autoscaling) |

AWS 文档举的覆盖场景正是营销活动：预测计算可能低估即将到来的营销活动所需容量，这时建一个最小容量高于预测值的计划操作，再用第二个计划操作把最小容量改回去 [[15]](https://docs.aws.amazon.com/autoscaling/ec2/userguide/predictive-scaling-overriding-forecast-capacity.html)。Kubernetes 侧的对应物是 KEDA 的 cron 触发器：它与其他指标一起交给 HPA 取最大值，所以在 cron 时段内设定的 `desiredReplicas` 实际上成了一个动态的最小副本数 [[16]](https://keda.sh/docs/2.21/scalers/cron/)。

由此可以把需求变化分成三类，各交给不同的机制：重复出现的日、周模式交给预测器；日历上已知的一次性事件（发布会、大促、赛事）交给计划操作或 cron；谁也没预料到的突发只能交给反应式控制器和它的缓冲。预测器做得再好，也只覆盖第一类。

### 2.3 提前量和误差随提前量增长

提前量至少要盖住就绪时延：$`T_{\text{lead}} \ge T_{\text{ready}} + T_{\text{sched}}`$，后一项是调度和批量下单的抖动。AWS 用户指南的描述是在每个小时开始时按该小时的预测扩缩，可以用 `SchedulingBufferTime` 把实例启动时间提前 [[7]](https://docs.aws.amazon.com/autoscaling/ec2/userguide/predictive-scaling-policy-overview.html)；API 参考给出该参数未指定时默认 300 s，取值要小于 3,600 s 的预测间隔 [[5]](https://docs.aws.amazon.com/autoscaling/ec2/APIReference/API_PredictiveScalingConfiguration.html)。Google 用实例组的初始化时间决定提前多少，文档示例设为 5 分钟，即在预期负载到来前 5 分钟扩容 [[12]](https://docs.cloud.google.com/compute/docs/autoscaler/predictive-autoscaling)。

提前量也不宜拉得太长。FPP3 指出预测区间通常随预测步长变宽，并给出四种基准方法的 $`h`$ 步预测标准差：朴素（随机游走）方法为 $`\hat\sigma\sqrt{h}`$，季节朴素方法为 $`\hat\sigma\sqrt{k+1}`$，其中 $`k`$ 是预测期内完整季节周期的个数 [[6]](https://otexts.com/fpp3/toolbox.html)。前者每多看一步误差都在长，后者在一个周期内不长。

取示意参数：均值 4,000 req/s，每步 5 分钟，短期外推的单步标准差 80 req/s，季节朴素（拿上周同一时刻当预测）的标准差 150 req/s，按 $`z_{0.99} = 2.326`$ 计算 q0.99 缓冲：

- 短期外推：提前 5 分钟需多留 186 req/s（4.7%），10 分钟 263 req/s（6.6%），15 分钟 322 req/s（8.1%），20 分钟 372 req/s（9.3%），30 分钟 456 req/s（11.4%），45 分钟 558 req/s（14.0%），60 分钟 645 req/s（16.1%）。
- 季节朴素：一周内恒为 349 req/s（8.7%）。
- 两者在 $`h = (150/80)^2 = 3.52`$ 步、约 17.6 分钟处相交。

![提前量超过约 18 分钟，短期外推的 p99 缓冲就宽过季节模型](assets/10-predictive-scaling-headroom/fig-04.svg)

这组数字有两层含义。第一，提前量短时，用最近的实测值外推比照抄上周更准；提前量长时，季节信息更可靠。Scryer 的两种算法都建立在日周周期上，它用可插拔的组合器把两者的结果合成，让两种算法互相弥补 [[2]](https://netflixtechblog.com/scryer-netflixs-predictive-auto-scaling-engine-part-2-bb9c4f9b9385)。第二，缩短就绪时延的收益是双份的：反应式需要的缓冲按 $`rT_{\text{ready}}`$ 线性下降，预测器需要的误差缓冲也随提前量一起收窄。

## 第 3 章 · 缓冲量算术：按误差分位数留余量，以及 p99 的代价

点预测只给一个数，扩容需要的是一个分位数。按均值配，误差对称时一半时段欠配；按多高的分位数配，取决于欠配和冗余各自值多少钱。

### 3.1 临界分位数

设下一时段需求 $`Y`$ 的分布为 $`F`$，配置容量 $`C`$，单位冗余成本 $`c_o`$，单位欠配损失 $`c_u`$。期望损失和它的最优解是：

$$\mathcal{L}(C) = c_o\,\mathbb{E}[(C-Y)^+] + c_u\,\mathbb{E}[(Y-C)^+], \qquad F(C^*) = \frac{c_u}{c_u + c_o}$$

这是报童模型的临界分位数。从预测评估的角度看是同一件事：Gneiting 证明一个评分函数对分位数一致，当且仅当它是广义分段线性的 [[4]](https://arxiv.org/abs/0912.0902)，FPP3 里叫 pinball 损失，即 $`p > 0.5`$ 时观测值高于预测分位数的惩罚更重 [[6]](https://otexts.com/fpp3/toolbox.html)。所以用 pinball 损失训练和评估预测器，等于直接对准了扩容要用的那个分位数。

代价比 9 对应 q0.90，19 对应 q0.95，99 对应 q0.99。这个比值很难精确估计，按数量级取一个值即可；更需要持续核对的是预测出的分位数是否名副其实：实际越限频率持续高于 $`1-\alpha`$，说明误差分布估窄了，判据见第 4.3 节。

### 3.2 p99 的代价

示意算例：下一小时需求服从 N(4,000, 400²) req/s，单副本 100 req/s，冗余成本 0.10 美元/副本·时，欠配损失 9.90 美元/副本·时，$`c_u/c_o = 99`$，临界分位数 0.99。

![欠配损失是冗余成本的 99 倍时，按 q0.99 配置的期望总损失最低](assets/10-predictive-scaling-headroom/fig-05.svg)

按均值配 4,000 req/s、40 个副本，欠配概率 50.0%，期望短缺 159.6 req/s，期望总损失 15.96 美元/h，几乎全部来自欠配。往上依次是 q0.8 配 4,337 req/s、44 个副本（缓冲 +8.4%，欠配概率 20.0%，4.80 美元/h），q0.9 配 4,513 req/s、46 个（+12.8%，10.0%，2.41 美元/h），q0.95 配 4,658 req/s、47 个（+16.4%，5.0%，1.49 美元/h）。q0.99 配 4,931 req/s（向上取整为 50 个副本），缓冲 +23.3%，欠配概率 1.0%，期望短缺降到 1.4 req/s，总损失 1.07 美元/h，是这一列的最低点。这一列的损失都按分位数容量连续计算；按整副本算，50 个副本是 1.08 美元/h，整数最优是 49 个（1.07 美元/h）。再往上到 q0.999 的 5,236 req/s、53 个副本（+30.9%，0.1%），冗余成本涨到 1.24 美元/h，总损失回升到 1.25 美元/h。

所以 p99 的代价可以写成具体的数：相对按均值配多 10 个副本（+25%），相对 q0.95 多 3 个。这个代价的大小与 $`\sigma`$ 成正比，压低预测误差直接压低缓冲成本，第 2.3 节缩短提前量就是一种办法。

### 3.3 正态假设会低估尾部

上面的分位数都按正态误差计算，线上残差往往不是。构造一个总方差相同的两态混合：92% 的时段标准差 160 req/s，8% 的活动时段标准差 1,306 req/s，总标准差仍是 400 req/s。按正态公式配到 4,931 req/s，真实越限概率是 1.90%，接近目标的两倍；这个混合分布真正的 q0.99 在 5,502 req/s（+37.6%）。

工程上的对策是直接用预测残差的经验分位数，按时段分桶统计，并定期复核窗口是否还代表现在。AWS 评估预测策略时可选 2 天到 8 周的评估期，默认两周，并提醒负载模式变化后加入更多历史数据未必改善结果 [[17]](https://docs.aws.amazon.com/autoscaling/ec2/userguide/predictive-scaling-graphs.html)。

大规模系统在资源分配上也是这样做的。Azure 的 Resource Central 用历史数据预测虚拟机 CPU 利用率的第 95 百分位，论文把它接进 Azure 虚拟机调度器的超卖规则，用真实虚拟机 trace 评估；论文报告六个指标的预测准确率在 79% 到 90% 之间，并说明选 p95 而不是最大值是在装箱紧密度和资源耗尽风险之间的取舍，多个虚拟机的高分位同时出现时仍可能耗尽 [[18]](https://doi.org/10.1145/3132747.3132772)。Google 的 Autopilot 用历史用量加机器学习和启发式规则自动设定任务数和资源上限，论文报告其管理的作业松弛度为 23%，人工管理的为 46%，严重受 OOM 影响的作业数减少到十分之一 [[19]](https://doi.org/10.1145/3342195.3387524)。

### 3.4 组合缓冲：预测器只省掉可预测的那部分爬坡

预测器在线时，缓冲由两项组成：盖住预测误差的一项，和留给反应式控制器去追未预测爬坡的一项。设总爬坡速率为 $`r`$，其中预测不到的部分为 $`r_u`$，保守地把两项相加：

$$B_{\text{pred}} = z_q\,\sigma_1\sqrt{h} + \delta L + r_u\,T_{\text{ready}}, \qquad B_{\text{react}} = \delta L + r\,T_{\text{ready}}$$

取 $`L = 4{,}000`$ req/s、$`r = 10`$、$`r_u = 5`$ req/s²、容忍度 10%，误差项沿用第 2.3 节（就绪时延不超过 5 分钟时按 1 步计，600 s 按 2 步计）：

![就绪时延 240 秒以上，预测器省下 25 到 68 个百分点的缓冲；36 秒以内几乎不省](assets/10-predictive-scaling-headroom/fig-06.svg)

就绪时延 240 s 时，纯反应式要 2,800 req/s（70.0%），预测加反应式要 1,786 req/s（44.7%），省下 25.3 个百分点；600 s 时分别是 160.0% 和 91.6%，省下 68.4 个百分点。反过来，就绪时延 36 s 时两者几乎相等（19.0% 对 19.2%），10 s 时预测加反应式反而多留 3.4 个百分点（15.9% 对 12.5%）。临界点是 $`z_{0.99}\sigma_1/(r - r_u) \approx 37`$ s。Google 的文档也把初始化时间超过 2 分钟、负载有日周周期列为最适合预测扩缩的工作负载 [[12]](https://docs.cloud.google.com/compute/docs/autoscaler/predictive-autoscaling)。

这给出一个朴素的顺序：先把就绪时延压短，压不动的部分再交给预测器。压短就绪时延的几层缓冲，按唤醒速度从快到慢是：

- **运行中的余量**：零延迟，按全价付费，就是目标利用率留出的那部分。
- **占位 Pod**：Cluster Autoscaler 文档给出的做法是用优先级很低的 pause Pod 占住资源；资源不够时它们被抢占，业务 Pod 立刻顶上，被挤出的占位 Pod 变得不可调度，进而触发节点扩容。优先级 -10 留给占位 Pod，因为它是还能触发扩容的最低优先级；占位规模还可以由 cluster-proportional-autoscaler 按集群大小比例调整，例如保持集群资源的 20% [[20]](https://github.com/kubernetes/autoscaler/blob/master/cluster-autoscaler/FAQ.md)。
- **温池**：EC2 Auto Scaling 的温池是一组已完成初始化的实例，可处于 Stopped、Running 或 Hibernated 状态；Stopped 状态下只为卷和绑定的弹性 IP 付费 [[21]](https://docs.aws.amazon.com/autoscaling/ec2/userguide/ec2-auto-scaling-warm-pools.html)。AWS 博客的示例里，从温池拉起实例用 36 s，冷启动用 243 s；温池中的实例不计入伸缩组的扩缩指标 [[10]](https://aws.amazon.com/blogs/compute/scaling-your-applications-faster-with-ec2-auto-scaling-warm-pools/)。
- **冷节点**：按需申请新机器，不付闲置成本，就绪时延最长，负责承接持续时间长的高峰，并回填上面几层被消耗的库存。

占位 Pod 的优先级类直接照 Cluster Autoscaler FAQ 写 [[20]](https://github.com/kubernetes/autoscaler/blob/master/cluster-autoscaler/FAQ.md)：

```yaml
apiVersion: scheduling.k8s.io/v1
kind: PriorityClass
metadata:
  name: overprovisioning
value: -10
globalDefault: false
description: "Priority class used by overprovisioning."
```

## 第 4 章 · 合成与回退：两个控制器取较大值，预测失效时退回反应式

前馈和反馈并联以后，回路里多了两个新问题：两个控制器给出的副本数不同时听谁的，以及预测器自己坏了时系统停在哪里。

### 4.1 取较大值，不取平均

主流实现给出的答案一致。AWS 在多条扩缩策略同时生效时让每条策略独立计算期望容量，然后取最大值，文档的例子是目标跟踪要 10 台、预测要 8 台，伸缩组取 10 台 [[7]](https://docs.aws.amazon.com/autoscaling/ec2/userguide/predictive-scaling-policy-overview.html)。HPA 配置多个指标时对每个指标分别算副本数，取最大的那个 [[8]](https://kubernetes.io/docs/tasks/run-application/horizontal-pod-autoscale/)，KEDA 的 cron 触发器正是借这条规则当动态下限用 [[16]](https://keda.sh/docs/2.21/scalers/cron/)。Google 的预测扩缩在实时信号高于预测时以实时值为准，因此开启预测的实例组可用性只会更高 [[12]](https://docs.cloud.google.com/compute/docs/autoscaler/predictive-autoscaling)。Scryer 的说法是，预测不到的突发由亚马逊的反应式扩缩兜底，两者互补 [[1]](https://netflixtechblog.com/scryer-netflixs-predictive-auto-scaling-engine-a3f8fc922270)。

取较大值的理由可以用仿真看清楚。示意场景（`calc/10.py` 第 4 章）：120 分钟内先来一波预测器完全掌握的早高峰（第 20 到 26 分钟从 2,100 爬到 6,300 req/s），再来一波它完全不知道的突发（第 75 到 80 分钟从 2,800 爬到 7,000 req/s）；冷启动 240 s，提前量 300 s，HPA 每 15 s 同步、容忍度 10%、缩容稳定窗口 300 s，每副本按 70 req/s 规划、100 req/s 饱和。

| 合成方式 | 早高峰过载 | 突发过载 | 丢弃请求比例 | 副本·时 |
|---|---|---|---|---|
| 纯反应式 | 5.75 min | 4.50 min | 2.23% | 128.6 |
| 纯预测 | 0.00 min | 25.75 min | 11.61% | 103.9 |
| 取平均 | 0.00 min | 7.25 min | 1.80% | 117.4 |
| 取较大值 | 0.00 min | 4.50 min | 0.97% | 133.6 |

![取较大值合成：早高峰靠预测提前到位，预测漏掉的突发由反应式追上](assets/10-predictive-scaling-headroom/fig-07.svg)

第 25 分钟是早高峰爬坡的中段，需求已到 5,600 req/s，纯反应式的就绪容量还停在 4,000 req/s，预测和取较大值都已在 9,000 req/s；第 80 分钟突发到 7,000 req/s，取较大值和纯反应式一样只有 5,200 req/s，到第 85 分钟才升到 10,000 req/s。取较大值在早高峰拿到了预测的提前量，在突发时保留了反应式的全部响应，代价是比纯反应式多 3.9% 的副本·时。取平均在突发时把反应式的扩容量砍掉一半，过载从 4.50 分钟拉长到 7.25 分钟。纯预测在突发期间一直停在 4,000 req/s 的容量上。突发过载里剩下的 4.50 分钟是反应式盲窗本身，取较大值消除不了它，只能靠第 3.4 节的温池和占位 Pod 去缩短。

### 4.2 缩容只听反应式，新实例要有预热期

取较大值只管扩容方向。缩容如果也听预测器，一次预测偏低就会把正在服务的容量拿走，所以 AWS 的预测策略在预测下降时不缩容，需要缩容就另配动态扩缩策略 [[7]](https://docs.aws.amazon.com/autoscaling/ec2/userguide/predictive-scaling-policy-overview.html)；HPA 缩容默认还有 300 s 的稳定窗口，在窗口内取最高的推荐值 [[8]](https://kubernetes.io/docs/tasks/run-application/horizontal-pod-autoscale/)。

两个控制器并联时还有一处容易互相干扰。预测策略没有默认的实例预热时间，新实例一启动就计入聚合指标；如果实例启动时资源占用偏高，聚合指标会被拉高，动态策略可能据此再扩一轮 [[11]](https://docs.aws.amazon.com/autoscaling/ec2/userguide/ec2-auto-scaling-default-instance-warmup.html)。AWS 因此强烈建议给伸缩组开启默认实例预热，预热期内即使动态策略要求缩容也不会缩 [[7]](https://docs.aws.amazon.com/autoscaling/ec2/userguide/predictive-scaling-policy-overview.html)。这是 [CTL-04](./04-oscillation-stability.md) 讲的多控制器互扰的一个具体形态：一个控制器的动作在另一个控制器的传感器上制造了假信号。

最大容量也是合成的一部分。`MaxCapacityBreachBehavior` 默认 `HonorMaxCapacity`，预测再高也不突破伸缩组上限；改成 `IncreaseMaxCapacity` 后，上限按预测容量加 `MaxCapacityBuffer` 抬高，例如预测 50、上限 40、缓冲 10% 时有效上限是 55 [[5]](https://docs.aws.amazon.com/autoscaling/ec2/APIReference/API_PredictiveScalingConfiguration.html)。文档的警告值得照原意转述：被抬高的上限会成为新的常态上限，不会自动降回原值 [[7]](https://docs.aws.amazon.com/autoscaling/ec2/userguide/predictive-scaling-policy-overview.html)。预测器一次因脏数据给出的高估，可能永久改变护栏。

### 4.3 识别预测失效并回退

预测器失效的方式大致有五种，每种都有可观察的征兆：

- **历史不够**：AWS 至少要 24 小时数据，用新建伸缩组替换旧组的发布方式会让历史清零，需要用自定义指标跨新旧伸缩组聚合，否则要等几天才有准确预测 [[7]](https://docs.aws.amazon.com/autoscaling/ec2/userguide/predictive-scaling-policy-overview.html)；Google 至少要 3 天 [[12]](https://docs.cloud.google.com/compute/docs/autoscaler/predictive-autoscaling)。
- **模式变了**：AWS 文档举的例子是一段异常需求之后，加入更多历史数据反而未必改善评估 [[17]](https://docs.aws.amazon.com/autoscaling/ec2/userguide/predictive-scaling-graphs.html)；换成容量不同的机型会打破同构假设，预测容量随之失准 [[7]](https://docs.aws.amazon.com/autoscaling/ec2/userguide/predictive-scaling-policy-overview.html)。
- **一次性事件**：托管预测明确不覆盖（第 2.2 节），漏建计划操作就是漏配。
- **历史被污染**：故障造成的凹坑或活动造成的尖峰被学进季节分量，需要像 Scryer 那样识别并修正，或用 spike 变量剔除 [[2]](https://netflixtechblog.com/scryer-netflixs-predictive-auto-scaling-engine-part-2-bb9c4f9b9385) [[14]](https://otexts.com/fpp3/regression.html)。
- **输入被截断**：第 2.1 节的情形，预测器看不到真实需求。

判定可以量化。若 q0.99 预测是校准的，每小时被实际需求越过的概率是 1%。以 48 小时为窗口、越限不少于 3 次为判据，校准良好时误报概率是 1.2%；若越限概率实际已变成 5%，48 小时内报出的概率只有 43.3%，变成 10% 时是 87.1%。窗口拉长到 168 小时、判据改为不少于 5 次，误报升到 2.8%，越限概率为 5% 时报出概率升到 92.6%。检测有自己的时延，越可靠越慢，所以还需要一个快判据：单个小时的残差超过 50% 立即降级，专门抓凹坑和截断这类大偏差。

降级的去处已经现成。AWS 的预测策略默认处于 ForecastOnly 模式 [[5]](https://docs.aws.amazon.com/autoscaling/ec2/APIReference/API_PredictiveScalingConfiguration.html)，只生成预测而不扩缩，AWS 的评估建议也只对这一模式下的策略生成；先在预测加执行模式下跑过、再切回只预测的策略，评估结果会有偏差，因为它已经影响过实际容量 [[17]](https://docs.aws.amazon.com/autoscaling/ec2/userguide/predictive-scaling-graphs.html)。回退以后预测器继续出数，可以用来判断何时恢复；本篇示意的恢复条件是影子评估连续 7 天覆盖率回到 99% 附近，再切回预测加执行。Resource Central 的调度规则给了另一种退法：对预测置信度低的虚拟机，保守地假定它会用满分配的全部核 [[18]](https://doi.org/10.1145/3132747.3132772)，也就是回到不依赖预测的最坏情况。

![预测失效时先退回只预测不执行，由反应式加静态下限接管](assets/10-predictive-scaling-headroom/fig-08.svg)

回退不是免费的。预测器退出后，缓冲需求回到第 1 章的反应式水平：冷节点就绪 240 s 时从 44.7% 回到 70.0%，多出的 25.3 个百分点要从静态最小容量或温池里来。所以回退预案里要预先写好降级时把最小容量抬到多少、温池留多大，而不是降级时再临时计算。查看预测与实际的对照，可以用 AWS CLI 拉取预测，一次最多查 30 天，预测数据最远到两天后 [[22]](https://docs.aws.amazon.com/cli/latest/reference/autoscaling/get-predictive-scaling-forecast.html)：

```bash
aws autoscaling get-predictive-scaling-forecast \
  --auto-scaling-group-name web-asg --policy-name cpu-predictive \
  --start-time 2026-12-01T00:00:00Z --end-time 2026-12-03T00:00:00Z \
  --query 'CapacityForecast.[Timestamps,Values]'
```

## 第 5 章 · 典型故障与公开事故：输入截断、缓冲被吃掉与启动路径失效

下面三起是公开复盘，最后一个是按机制构造的示意场景。四个案例各坏在回路的不同一段。

![四个案例各坏一段：输入截断、发布吃掉缓冲、启动路径失效、历史被污染](assets/10-predictive-scaling-headroom/fig-09.svg)

### 5.1 【公开事故】Pokémon GO 2016：预测输入被过载截断

Google Cloud 的博客记录了 2016 年 Pokémon GO 上线时的容量预估：团队按 1 倍目标流量准备，最坏估计约 5 倍，实际流量很快到了目标的 50 倍，是最坏估计的 10 倍 [[23]](https://cloud.google.com/blog/products/containers-kubernetes/bringing-pokemon-go-to-life-on-google-cloud)。SRE Workbook 第 11 章写的是同一件事的另一面：上线前按最乐观估计的 5 倍做了压测，实际请求速率接近该估计的 50 倍 [[3]](https://sre.google/workbook/managing-load/)。

预测失败之外，传感器也坏了。迁到 GCLB 的初次切换发生在流量低谷，没有异常；流量爬向峰值时，Google 和 Niantic 发现真实客户端需求比此前观测高 200%。原因是 Niantic 的前端代理接不过来，被拒绝的连接没有出现在入站请求监控里。随后过载演变成级联故障：后端变慢而不是拒绝请求，负载均衡层重试 GET 请求，极高的请求量叠加这些重试让 GFE 出现严重的性能回退，GCLB 全球容量实际减少了 50%；后端失败后，客户端也在重试失败请求 [[3]](https://sre.google/workbook/managing-load/)。重试放大的部分见 [CTL-07](./07-retry-budget-deadline.md)。

复盘的结论之一是：如果能准确预测客户端请求需求，切换到 GCLB 之前就会把资源扩得比实际做的更多；另一条是尽量在离客户端最近处测量负载 [[3]](https://sre.google/workbook/managing-load/)。放到本篇的框架里，被截断的输入让观测值只有真实需求的 33.3%，这不是缓冲能盖住的误差：若预测误差标准差是观测均值的 10%，真实需求高出观测值 200% 的偏差相当于 20 个标准差。分位数缓冲只对付随机误差，对付系统性偏差要修传感器。

### 5.2 【公开事故】GitHub Actions 2026-08-06：常规发布吃掉了缓冲

GitHub 2026 年 8 月的可用性报告记录了 8 月 6 日 15:22 UTC 开始的 Actions 事故，报告标题记为持续 10 小时 42 分，影响摘要写约 9 小时，至少 74 个组织的工作流无法启动、中途失败或长时间排队 [[24]](https://github.blog/news-insights/company-news/github-availability-report-august-2026/)。起因是一个处理入站事件的内部服务做了一次常规部署，部署内容本身没有问题（回滚后确认），但滚动替换 Pod 时一个站点的容量短暂下降，流量转向其余站点，把它们推过了上限。

报告对原因的描述是：受影响的服务运行在接近容量和并发上限的位置，一次短暂减少运行 Pod 数的常规部署就足以耗尽可用余量；服务网格边车随之出现 CPU 节流和 OOM 重启，进而在多个集群引发缓存、DNS 和 API 错误；入口服务网格的余量也很有限，吸收不了部署期间的临时容量损失 [[24]](https://github.blog/news-insights/company-news/github-availability-report-august-2026/)。恢复阶段又被任务分配路径的一个潜在缺陷拖慢。改进项的第一条是给服务网格入口和受影响服务增加余量并开启自动扩缩，第二条是部署时避免容量下降。

这起事故说明缓冲的需求侧之外还有供给侧。第 1 章和第 3 章的缓冲只盖住了需求的爬坡和预测误差，发布、节点排空、站点维护也会在需求不变时减少容量。示意：三个站点各承担三分之一流量，其中一个站点在滚动发布中少了 25% 的 Pod，相当于总容量的 8.33%；这部分流量若转到另外两个站点，它们的负载各上升 12.5%。缓冲量要在需求项之外再加上这一项，或者让发布本身不减容量（先扩后缩）。

### 5.3 【公开事故】Neon 2025-05：冷启动路径失效时，预热池接住了新请求

Neon 在 2025 年 5 月 16 日和 19 日两次发生 AWS us-east-1 的数据库无法创建或唤醒的事故，合计 5.5 小时，已在运行的数据库不受影响 [[25]](https://neon.com/blog/postmortem-delayed-start-compute-operations)。第一次的起点是控制面数据库里一条高成本查询的执行计划变了，查询时间变长 10 到 100 倍，控制面因此无法挂起空闲数据库（正常速率约每秒 10 个），集群中运行的 Pod 涨到约 8,000 个，超过规划容量 6,000；他们测过 10,000 个 Pod，但没有测过生产中这种动态程度。Pod 过多耗尽了该区域 3 个子网中 2 个的 IP 地址，新数据库无法启动。第二次是事后把 AWS CNI 的 `WARM_IP_TARGET` 恢复为 1 时，在子网仍有空闲 IP 的情况下再次分配失败。

缓解手段里与本篇直接相关的一条是：他们把预热好的计算（数据库）池扩大了一倍，客户侧的影响随即消失；几小时后 IP 分配错误率自行回落到接近零 [[25]](https://neon.com/blog/postmortem-delayed-start-compute-operations)。后续措施包括把该区域的 VPC 子网扩大一倍以留出余量。

复盘没有解释扩大预热池为什么奏效，以下是按机制的推断：预热池把从池中取用实例和冷启动新实例两条路径分开，冷启动路径在 IP 分配上卡住时，池里已在运行的实例不必再分配 IP。反过来看，池的容量本身依赖 IP、子网这些不常被算进容量的资源；Pod 数超出规划、子网 IP 耗尽时，补充预热池同样拿不到 IP。缓冲层的规模要和它所依赖的配额一起核算。

### 5.4 【示意】预测器学进了上周的故障凹坑

以下为按机制构造的示意场景，数字为算例。某服务周二 10:00 的正常负载是 4,000 req/s。上周二 10:00 到 10:30 一次上游故障让进入流量下降了 60%，预测器用季节朴素方法，拿上周同一时刻当本周的预测，给出 1,600 req/s，残差达到 150%。

若两个控制器按负载取平均，合成值是 2,800 req/s，按 70 req/s 每副本规划只要 40 个副本（像第 4 章仿真那样先各自取整再平均是 41 个），而实际需要 58 个，合成器会在高峰前主动缩容。若取较大值，反应式控制器守住现有容量，不会缩容，但预测器在这一小时失去了提前量，早高峰的爬坡完全落在反应式盲窗里，冷启动 240 s 时需要第 1 章算出的 70% 缓冲，平时按预测器在线配置的 44.7% 不够。

处置分三层。数据层面，把故障时段标为 spike 或直接剔除，Scryer 用的是识别故障后迭代修正再平滑 [[2]](https://netflixtechblog.com/scryer-netflixs-predictive-auto-scaling-engine-part-2-bb9c4f9b9385) [[14]](https://otexts.com/fpp3/regression.html)。合成层面，只取较大值。护栏层面，单小时残差超过 50% 的快判据会在这一小时内触发降级，把静态下限抬到反应式所需水平。

## 第 6 章 · Runbook：上线预测扩缩前与值班时逐项检查

- [ ] **量就绪时延**：`kubectl get pod <pod> -o jsonpath='{.metadata.creationTimestamp} {.status.conditions[?(@.type=="Ready")].lastTransitionTime}'`，取扩容批次的 p95。超过 120 s 才值得上预测器；低于约 40 s 时优先把钱花在温池和占位 Pod 上。
- [ ] **量爬坡速率**：对入口请求率的记录规则做 `deriv()`，取过去 14 天每日最大值。用 $`h = \delta + rT_{\text{ready}}/L_0`$ 算出反应式缓冲下限，大于当前目标利用率留出的余量则当前配置撑不过爬坡。
- [ ] **核对预测输入**：确认预测用的是离用户最近处的到达率，并且计入了 429、503 和连接拒绝。入口计数与后端完成量之比在高峰时段明显高于平峰，说明后端指标已被截断。
- [ ] **核对历史长度**：AWS 少于 24 小时不出预测，少于两周效果打折；Google 少于 3 天不出预测。蓝绿替换伸缩组后，确认负载指标跨新旧组聚合。
- [ ] **先影子运行**：新策略保持 `Mode=ForecastOnly`，用 `aws autoscaling get-predictive-scaling-forecast` 拉出预测，与实际负载逐小时对照至少两周，再切到 `ForecastAndScale`。
- [ ] **按越限次数判定失效**：统计每小时实际需求越过 q0.99 预测的次数，48 小时内不少于 3 次，或单小时残差超过 50%，切回 ForecastOnly 并执行降级预案。
- [ ] **确认合成方式**：`aws autoscaling describe-policies --auto-scaling-group-name <asg>` 应同时有预测策略和动态策略；Kubernetes 侧预测值以 KEDA 触发器或外部指标形式进入同一个 HPA，由 HPA 取最大值，不在自研合成器里取平均。
- [ ] **开启实例预热**：`aws autoscaling describe-auto-scaling-groups --auto-scaling-group-names <asg> --query 'AutoScalingGroups[].DefaultInstanceWarmup'` 为空时设置，初值 300 s，再按实测就绪时间调整。
- [ ] **提前量对齐就绪时延**：`SchedulingBufferTime` 不小于实测就绪时延 p95 加 60 s，且小于 3,600 s；Google 侧初始化时间按同样口径设置。
- [ ] **检查上限护栏**：`MaxCapacityBreachBehavior` 保持 `HonorMaxCapacity`；若用了 `IncreaseMaxCapacity`，每周比对伸缩组 `MaxSize` 与变更前的值，抬高后的上限不会自动降回。
- [ ] **核对缓冲层库存**：`aws autoscaling describe-warm-pool --auto-scaling-group-name <asg>` 与 `kubectl get deploy overprovisioning` 的可用量，应不少于 $`r_u \cdot T_{\text{cold}}`$ 对应的副本数；同时核对子网剩余 IP 和配额能容纳缓冲层全部转正。
- [ ] **已知活动提前建计划操作**：发布会、大促、赛事前至少一天用 `aws autoscaling describe-scheduled-actions` 或 KEDA cron 确认最小容量覆盖已建好，并有对应的恢复动作；发布窗口内确认滚动发布不减少可服务容量。

## 延伸阅读

- 📎 [CTL-01｜控制论底座｜反馈回路解剖：传感、控制器与执行器，时延、增益、死区与迟滞](./01-feedback-loop-anatomy.md)：前馈与反馈、死区与纯滞后的定义。
- 📎 [CTL-02｜控制论底座｜排队论给控制器的约束：利特尔定律、利用率拐点、尾延迟放大与滞后信号](./02-queueing-for-controllers.md)：目标利用率为什么不能贴着 100% 设。
- 📎 [CTL-03｜控制论底座｜亚稳态故障：触发与维持效应、迟滞环、重试放大与恢复所需的降载深度](./03-metastable-failures.md)：盲窗内的过载如何被重试锁住。
- 📎 [CTL-04｜控制论底座｜控制器振荡与稳定性：采样周期、PID 与积分饱和、抖动抑制与多控制器互扰](./04-oscillation-stability.md)：预测与反应式并联时的互扰。
- 📎 [CTL-07｜过载与准入｜重试预算与截止时间传播：重试放大算术、客户端自适应限流与 deadline 透传](./07-retry-budget-deadline.md)：重试放大算术，可用来理解 Pokémon GO 案例里负载均衡层与客户端的重试。
- 📎 [CTL-09｜伸缩与编排｜自动扩缩控制环：HPA 算法与稳定窗口、KEDA 事件驱动、节点扩缩时延与冷启动](./09-autoscaling-loops.md)：反应式控制器本身的算法与时延拆解。
- 📎 [CTL-11｜伸缩与编排｜Kubernetes 控制面过载：Informer 重新 List 风暴、API 优先级与公平性、工作队列限速](./11-k8s-control-plane-overload.md)：大批量扩容对控制面的冲击。
- 📎 [SRE-10｜地基｜容量与过载：排队论、利用率与压测](https://zyaochen.github.io/sre-runbook/10-capacity-overload/)：季度尺度的容量规划、N+2 冗余与水位线。
- 📎 [SRE-18｜云原生｜Kubernetes 时代的 SRE：控制循环、声明式与工作负载生命周期](https://zyaochen.github.io/sre-runbook/18-kubernetes-sre/)：控制循环与工作负载生命周期。
- 📎 [OBS-09｜时序与高基数｜时序查询算术与慢查询治理：rate/increase 窗口盲区、子查询扫描放大、Recording Rule 分层与规则评估延迟](https://zyaochen.github.io/sre-observability/09-promql-recording-burnrate/)：爬坡速率和残差统计用到的记录规则与窗口盲区。

## 参考文献

[1] Netflix Technology Blog (D. Jacobson, D. Yuan, N. Joshi). Scryer: Netflix's Predictive Auto Scaling Engine (2013) [https://netflixtechblog.com/scryer-netflixs-predictive-auto-scaling-engine-a3f8fc922270](https://netflixtechblog.com/scryer-netflixs-predictive-auto-scaling-engine-a3f8fc922270)

[2] Netflix Technology Blog (D. Yuan, N. Joshi, D. Jacobson, P. Oberai). Scryer: Netflix's Predictive Auto Scaling Engine — Part 2 (2013) [https://netflixtechblog.com/scryer-netflixs-predictive-auto-scaling-engine-part-2-bb9c4f9b9385](https://netflixtechblog.com/scryer-netflixs-predictive-auto-scaling-engine-part-2-bb9c4f9b9385)

[3] Google. The Site Reliability Workbook, Chapter 11: Managing Load (2018) [https://sre.google/workbook/managing-load/](https://sre.google/workbook/managing-load/)

[4] T. Gneiting. Making and Evaluating Point Forecasts. Journal of the American Statistical Association (2011) [https://arxiv.org/abs/0912.0902](https://arxiv.org/abs/0912.0902)

[5] Amazon Web Services. PredictiveScalingConfiguration, Amazon EC2 Auto Scaling API Reference (2026) [https://docs.aws.amazon.com/autoscaling/ec2/APIReference/API_PredictiveScalingConfiguration.html](https://docs.aws.amazon.com/autoscaling/ec2/APIReference/API_PredictiveScalingConfiguration.html)

[6] R. J. Hyndman, G. Athanasopoulos. Forecasting: Principles and Practice, 3rd ed., Chapter 5: The forecaster's toolbox (2021) [https://otexts.com/fpp3/toolbox.html](https://otexts.com/fpp3/toolbox.html)

[7] Amazon Web Services. How predictive scaling works, Amazon EC2 Auto Scaling User Guide (2026) [https://docs.aws.amazon.com/autoscaling/ec2/userguide/predictive-scaling-policy-overview.html](https://docs.aws.amazon.com/autoscaling/ec2/userguide/predictive-scaling-policy-overview.html)

[8] Kubernetes. Horizontal Pod Autoscaling (2026) [https://kubernetes.io/docs/tasks/run-application/horizontal-pod-autoscale/](https://kubernetes.io/docs/tasks/run-application/horizontal-pod-autoscale/)

[9] Cloudflare. Our container platform is in production. It has GPUs. Here's an early look (2024) [https://blog.cloudflare.com/container-platform-preview/](https://blog.cloudflare.com/container-platform-preview/)

[10] Amazon Web Services. Scaling your applications faster with EC2 Auto Scaling Warm Pools, AWS Compute Blog (2021) [https://aws.amazon.com/blogs/compute/scaling-your-applications-faster-with-ec2-auto-scaling-warm-pools/](https://aws.amazon.com/blogs/compute/scaling-your-applications-faster-with-ec2-auto-scaling-warm-pools/)

[11] Amazon Web Services. Set the default instance warmup for an Auto Scaling group, Amazon EC2 Auto Scaling User Guide (2026) [https://docs.aws.amazon.com/autoscaling/ec2/userguide/ec2-auto-scaling-default-instance-warmup.html](https://docs.aws.amazon.com/autoscaling/ec2/userguide/ec2-auto-scaling-default-instance-warmup.html)

[12] Google Cloud. Scaling based on predictions, Compute Engine documentation (2026) [https://docs.cloud.google.com/compute/docs/autoscaler/predictive-autoscaling](https://docs.cloud.google.com/compute/docs/autoscaler/predictive-autoscaling)

[13] R. J. Hyndman, G. Athanasopoulos. Forecasting: Principles and Practice, 3rd ed., Chapter 12: Advanced forecasting methods (2021) [https://otexts.com/fpp3/advanced.html](https://otexts.com/fpp3/advanced.html)

[14] R. J. Hyndman, G. Athanasopoulos. Forecasting: Principles and Practice, 3rd ed., Chapter 7: Time series regression models (2021) [https://otexts.com/fpp3/regression.html](https://otexts.com/fpp3/regression.html)

[15] Amazon Web Services. Override forecast values using scheduled actions, Amazon EC2 Auto Scaling User Guide (2026) [https://docs.aws.amazon.com/autoscaling/ec2/userguide/predictive-scaling-overriding-forecast-capacity.html](https://docs.aws.amazon.com/autoscaling/ec2/userguide/predictive-scaling-overriding-forecast-capacity.html)

[16] KEDA. Cron scaler, KEDA documentation v2.21 (2026) [https://keda.sh/docs/2.21/scalers/cron/](https://keda.sh/docs/2.21/scalers/cron/)

[17] Amazon Web Services. Evaluate your predictive scaling policies, Amazon EC2 Auto Scaling User Guide (2026) [https://docs.aws.amazon.com/autoscaling/ec2/userguide/predictive-scaling-graphs.html](https://docs.aws.amazon.com/autoscaling/ec2/userguide/predictive-scaling-graphs.html)

[18] E. Cortez, A. Bonde, A. Muzio, M. Russinovich, M. Fontoura, R. Bianchini. Resource Central: Understanding and Predicting Workloads for Improved Resource Management in Large Cloud Platforms. SOSP (2017) [https://doi.org/10.1145/3132747.3132772](https://doi.org/10.1145/3132747.3132772)

[19] K. Rzadca, P. Findeisen, J. Swiderski, et al. Autopilot: Workload Autoscaling at Google Scale. EuroSys (2020) [https://doi.org/10.1145/3342195.3387524](https://doi.org/10.1145/3342195.3387524)

[20] Kubernetes Autoscaler. Cluster Autoscaler FAQ: How can I configure overprovisioning with Cluster Autoscaler? (2026) [https://github.com/kubernetes/autoscaler/blob/master/cluster-autoscaler/FAQ.md](https://github.com/kubernetes/autoscaler/blob/master/cluster-autoscaler/FAQ.md)

[21] Amazon Web Services. Decrease latency for applications with long boot times using warm pools, Amazon EC2 Auto Scaling User Guide (2026) [https://docs.aws.amazon.com/autoscaling/ec2/userguide/ec2-auto-scaling-warm-pools.html](https://docs.aws.amazon.com/autoscaling/ec2/userguide/ec2-auto-scaling-warm-pools.html)

[22] Amazon Web Services. get-predictive-scaling-forecast, AWS CLI Command Reference (2026) [https://docs.aws.amazon.com/cli/latest/reference/autoscaling/get-predictive-scaling-forecast.html](https://docs.aws.amazon.com/cli/latest/reference/autoscaling/get-predictive-scaling-forecast.html)

[23] L. Stone. Bringing Pokémon GO to life on Google Cloud, Google Cloud Blog (2016) [https://cloud.google.com/blog/products/containers-kubernetes/bringing-pokemon-go-to-life-on-google-cloud](https://cloud.google.com/blog/products/containers-kubernetes/bringing-pokemon-go-to-life-on-google-cloud)

[24] Jakub Oleksy. GitHub availability report: August 2026. The GitHub Blog (2026) [https://github.blog/news-insights/company-news/github-availability-report-august-2026/](https://github.blog/news-insights/company-news/github-availability-report-august-2026/)

[25] E. Sharnoff, M. Bojin. Postmortem: Delayed Start Compute Operations, Neon Blog (2025) [https://neon.com/blog/postmortem-delayed-start-compute-operations](https://neon.com/blog/postmortem-delayed-start-compute-operations)

---

上一篇：[CTL-09｜伸缩与编排｜自动扩缩控制环：HPA 算法与稳定窗口、KEDA 事件驱动、节点扩缩时延与冷启动](./09-autoscaling-loops.md) · [目录](./README.md) · 下一篇：[CTL-11｜伸缩与编排｜Kubernetes 控制面过载：Informer 重新 List 风暴、API 优先级与公平性、工作队列限速](./11-k8s-control-plane-overload.md)
