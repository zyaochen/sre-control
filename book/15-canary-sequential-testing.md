# CTL-15｜变更控制｜金丝雀的统计判定：样本量与功效、SPRT 与 mSPRT 序贯检验、多重比较与偷看问题

> **一句话**：金丝雀判定是一次假设检验，它能看清多小的回归，由样本量决定；它会误杀多少好版本，由查看次数和指标个数决定。基线错误率 0.1% 时，想以 0.8 的功效查出错误率翻倍，每臂要约 2.35 万个请求，也就是两边合计看到约 70 个错误；在累积数据上反复套用固定样本检验，看 10 次误报率就从 5% 变成 19.3%；20 个指标各按 5% 判定，好版本有 64.2% 的概率至少被一个指标判坏。序贯检验和多重比较校正把这两类误差压回名义水平，代价是更多样本或更窄的适用条件。
>
> 🎯 **这篇文档解决什么问题**：线上有四个反直觉现象。一个 100 req/s 的服务，金丝雀跑满 1 小时判通过，全量后才发现错误率翻了一倍；把金丝雀分析从「跑完 3 小时再判」改成「每 10 分钟判一次」，坏版本拦得更快，误杀的好版本也变多了；金丝雀配置里的指标从 19 个加到 20 个，误回滚率反而从 31.9% 降到 6.0%，同时一个只影响错误率的回归开始能通过；延迟的 p99 明显变差，Mann-Whitney 检验却判通过。
>
> 使用方式：第 1 章把判定写成假设检验，讲两类错误和分析单位；第 2 章算两比例检验的样本量与功效，以及低错误率下要多久；第 3 章讲偷看问题、Wald SPRT 和 mSPRT；第 4 章讲多指标的多重比较和 Kayenta 的 Mann-Whitney 判定；第 5 章读两起公开事故和两个示意场景。值班排障可直接翻到第 6 章。文中公开资料核对于 2026 年 12 月。

## 导读 · 先给结论

- **功效决定能看清多小的回归，低错误率下样本按错误数计**：两比例 z 检验的样本量公式[[1]](https://www.itl.nist.gov/div898/handbook/prc/section3/prc33.htm)[[2]](https://www.itl.nist.gov/div898/handbook/prc/section2/prc242.htm)给出，基线错误率 0.1%、要以 α = 0.05（双侧）和 0.8 的功效查出翻倍，每臂需要 23,511 个请求；基线是 0.01% 时要 235,430 个。四种基线下期望基线错误数都在 21.7 到 23.5 个之间，能不能下结论取决于看到了多少个错误。Google SRE Workbook 的说法是，对查询多样的系统，只收到少量请求就结束金丝雀，提供不了有用的信号[[3]](https://sre.google/workbook/canarying-releases/)。
- **偷看会抬高误报，次数越多越高**：每次都按 5% 判定，看 2 次误报率 8.3%，看 10 次 19.3%，看 100 次 37.4%。Netflix 的工程师发现开发者会在一次金丝雀里多次运行 Kayenta 的固定样本检验，他们的模拟里每来一对数据就判一次，100 次运行中 Mann-Whitney 有 57 次误报，序贯检验 0 次[[4]](https://arxiv.org/abs/2205.14762)。
- **SPRT 和 mSPRT 允许边看边停**：Wald 的 SPRT 把每个观测记成对数似然比的一步，碰到边界就停[[5]](https://doi.org/10.1214/aoms/1177731118)；在本文算例里，查出错误率翻倍平均每臂 12,428 个请求，约为固定样本的 53%。mSPRT 对备择假设取混合，得到任何时刻停下都有效的 p 值[[6]](https://www.kdd.org/kdd2017/papers/view/peeking-at-ab-tests-why-it-matters-and-what-to-do-about-it)[[7]](https://arxiv.org/abs/1512.04922)；Netflix 用另一种任何时刻停下都有效的序贯检验（基于分位数的置信序列）在 11.08 秒内检出一个让多种设备播放失败的缺陷，原有的固定样本方法要 30 分钟以上[[4]](https://arxiv.org/abs/2205.14762)。
- **多个指标要校正，而且回滚规则和放行规则校正的方向不同**：m 个相互独立的指标各按 5% 判定，好版本至少被判坏一次的概率是 $`1-(1-\alpha)^m`$，20 个指标时 64.2%；Bonferroni 把每个指标的水平降到 α/m[[8]](https://www.itl.nist.gov/div898/handbook/prc/section4/prc473.htm)。Spotify 的分析指出，「所有护栏指标都不变差才放行」这类规则不用校正误报率，要校正的是功效，5 个各有 80% 功效的护栏同时通过的概率远低于 40%[[9]](https://engineering.atspotify.com/2024/03/risk-aware-product-decisions-in-a-b-tests-with-multiple-metrics)。
- **Mann-Whitney 比的是整体分布的秩，尾部回归要靠指标口径**：Kayenta 的默认判定器对每个指标做 Mann-Whitney U 检验，98% 置信区间完全落在 ±0.25 倍 Hodges-Lehmann 估计的容忍带之外才判 High 或 Low[[10]](https://spinnaker.io/docs/guides/user/canary/judge/)[[11]](https://github.com/spinnaker/kayenta/blob/5310ab7da1fe42d96b5597f79d0bcd93e21c8f24/kayenta-judge/src/main/scala/com/netflix/kayenta/judge/NetflixACAJudge.scala)。如果 1% 的请求变慢、其余不变，按请求算的 U 统计量只从 0.5 移到 0.505，每臂要 66,907 个请求才有 0.8 的功效；改成每分钟一个 p99 点，同样的回归几乎每个点都能看到。

本篇在全书四个维度里的位置：信号与时延是主线，判定器就是渐进发布回路里的传感器，样本量决定它要多久才能给出可信的读数，查看次数和指标个数决定它的误报率；增益与稳定对应误报和漏报的取舍，误报太多会让人绕过判定器；执行与爆炸半径对应每臂流量占比和金丝雀时长；护栏与回退对应「样本不够就延长、不下结论」这一档。控制器怎样按判定结果调权重、怎样回滚，见 [CTL-14](./14-progressive-delivery-controllers.md)；变更事件接入和对照窗口的工程实现见 SRE-Observability 的 [OBS-16](https://zyaochen.github.io/sre-observability/16-change-aware-triage/)。

![判定的误差来自样本量、偷看次数和指标个数](assets/15-canary-sequential-testing/fig-01.svg)

| 章节 | 回答的线上问题 | 核心机制 | 首选工具 |
|---|---|---|---|
| 第 1 章 · 判定是一次假设检验 | 误回滚和放行坏版本各是什么错误，样本单位怎么选 | 两类错误、单侧与双侧、分析单位与相关性 | 判定配置、按版本拆分的指标 |
| 第 2 章 · 样本量与功效 | 要多少请求、跑多久才能看清翻倍 | 两比例 z 检验、最小可检测效应、对照组大小 | `calc/15.py`、PromQL 计数 |
| 第 3 章 · 偷看与序贯检验 | 为什么每 10 分钟判一次会误杀，怎样边看边停 | 重复检验、Wald SPRT、mSPRT 与 always-valid p 值 | 错误计数序列、序贯 p 值 |
| 第 4 章 · 多指标与 Mann-Whitney | 指标多了误判怎么变，延迟分布怎么比 | FWER、Bonferroni、护栏功效、Kayenta 计分、U 检验 | Kayenta 判定配置 |
| 第 5 章 · 典型故障与公开事故 | 判定在真实系统里怎样失灵 | 误报侵蚀信任、规模不足、判定没有信号 | Facebook 论文、GitHub 可用性报告 |
| 第 6 章 · Runbook | 金丝雀判失败或判通过时怎么复核 | 12 条检查项 | PromQL、python3 单行命令 |

## 第 1 章 · 判定是一次假设检验：两类错误、单侧检验与分析单位

金丝雀判定回答的问题是「新版本是否比同时运行的基线差」，它在统计上是一次假设检验。把它写成检验以后，误回滚和放行坏版本就有了各自的概率，样本量、查看次数和指标个数对这两个概率的影响也就能算出来。

### 1.1 两类错误各有代价

原假设 $`H_0`$ 是「金丝雀不比基线差」，备择假设 $`H_1`$ 是「金丝雀比基线差，差到一个值得回滚的程度」。两类错误对应两种结局：

- 第一类错误：版本其实没问题，判定说它变差了，控制器回滚。它的概率上限是显著性水平 α。
- 第二类错误：版本其实变差了，判定说没有证据，控制器放行。它的概率是 β，$`1-\beta`$ 是功效。

Workbook 把金丝雀的价值写成两句话：以高置信度发现坏的候选版本，同时不对好版本报误报[[3]](https://sre.google/workbook/canarying-releases/)。两类错误的成本不对称，这在 [CTL-14](./14-progressive-delivery-controllers.md) 第 2.4 节讲过：误报的代价是一次重新发布和一段排查，漏报的代价是一次全量故障。误报还有一个间接成本，Netflix 的论文写道，没有严格第一类错误保证的金丝雀会产生大量假警报，增加人工干预、拖慢交付节奏[[4]](https://arxiv.org/abs/2205.14762)；第 5.1 节会看到，人一旦认为判定器常常误报，就会在它说对的时候也绕过它。

两条设计选择决定了后面所有的算术。第一，功效只对一个具体的效应有定义，「能查出回归」这句话要补全成「能以 0.8 的功效查出错误率翻倍」，没有写出效应大小的金丝雀配置，功效是未定义的。第二，金丝雀只关心变差，检验可以是单侧的。Kayenta 的每个指标有 `direction` 配置，只关心上升的指标只会被判成 High[[10]](https://spinnaker.io/docs/guides/user/canary/judge/)[[12]](https://github.com/spinnaker/kayenta/blob/5310ab7da1fe42d96b5597f79d0bcd93e21c8f24/kayenta-judge/src/main/scala/com/netflix/kayenta/judge/classifiers/metric/MannWhitneyClassifier.scala)；同样的 α 下，单侧检验需要的样本比双侧少，基线 0.1%、查翻倍的算例里是 18,519 对 23,511。本文的主算例用双侧，是为了和多数公开计算器的口径一致。

### 1.2 分析单位：请求、时间点还是实例

检验假设观测相互独立。金丝雀里能当作观测的东西有三种，独立性差别很大。

按请求计数最接近独立：每个请求成功或失败，错误率的比较就是两个二项比例的比较，NIST 手册给出的合并比例 z 统计量是标准做法[[1]](https://www.itl.nist.gov/div898/handbook/prc/section3/prc33.htm)。它的局限是只适用于能按请求计数的指标，例如错误数、超时数。

按时间点比较是 Kayenta 的做法。Kayenta 从监控系统取回基线和金丝雀各自的时间序列，判定器只接收这些序列来分析[[10]](https://spinnaker.io/docs/guides/user/canary/judge/)；序列的步长由金丝雀阶段的 Step 参数决定[[13]](https://spinnaker.io/docs/guides/user/canary/stage/)。Spinnaker 的最佳实践要求每个指标每次运行至少 50 个时间序列点，建议的起步配置是金丝雀运行 3 小时、每 1 小时判一次[[14]](https://spinnaker.io/docs/guides/user/canary/best-practices/)。这样每个点是一段时间内的聚合值，相邻的点受同一次 GC、同一批缓存失效、同一段调用方流量构成的影响，往往正相关。

相关的点比独立的点携带的信息少，检验却按独立计算方差，于是置信区间偏窄、误报偏多。按示意参数做一个模拟：两臂各 60 个点，版本之间没有差异，相邻点的相关系数为 ρ，用 Mann-Whitney 检验按 98% 的置信水平判定：

![时间点相关时，名义 2% 的误判变成 17.2%](assets/15-canary-sequential-testing/fig-02.svg)

点相互独立时误判率是 2.1%，和名义的 2% 一致；ρ = 0.5 时是 17.2%，ρ = 0.8 时是 44.1%。这个数字是示意，真实序列的相关结构各不相同，它说明的是方向：按分钟聚合的点越平滑，判定器越容易把一段共同的波动当成版本差异。可以做的调整有三种：能按请求计数的指标直接比较计数；把步长拉长到相邻点基本不相关；或者先估一下序列的一阶自相关，第 6 章第 8 条给了命令。

按实例比较是第三种单位，也最容易被忽略。Google 介绍 Kayenta 时写到，基线和金丝雀通常各创建三个实例[[15]](https://cloud.google.com/blog/products/gcp/introducing-kayenta-an-open-automated-canary-analysis-tool-from-google-and-netflix)；Workbook 提醒，大规模集群里很可能有超卖的机器、内核不同的机器、网络段过载的机器，金丝雀和对照组的差异既来自变更，也来自两组所在的基础设施[[3]](https://sre.google/workbook/canarying-releases/)。实例级的差异不会因为请求多而平均掉，三对三的实例里一台慢机器，就可能让按请求或按时间点的检验显著。

### 1.3 对照组从哪来

判定的另一半是对照组。Workbook 指出，时间是观测指标变化的最大来源之一，前后对比会把工作日和周末的差异算在版本头上[[3]](https://sre.google/workbook/canarying-releases/)。Spinnaker 的建议是始终和同时部署、规模相同、流量类型相同的基线比较，而不是和已经运行很久的生产集群比较，这样控制的变量只有版本和配置，缓存预热时间、堆大小这类因素的影响被减小了[[14]](https://spinnaker.io/docs/guides/user/canary/best-practices/)。

这个选择在样本量上有代价，第 2.4 节会算：和规模相同的新基线比，基线自身的噪声要算进方差，同样的功效需要更多金丝雀请求。对照组的设计和「对照窗口」的工程实现，SRE-RunBook 的 [SRE-09](https://zyaochen.github.io/sre-runbook/09-change-management/) 第 3.6 节和 [OBS-16](https://zyaochen.github.io/sre-observability/16-change-aware-triage/) 第 3 章已经展开，本篇只用它们的结论。

## 第 2 章 · 样本量与功效：两比例检验的算术

要以给定的功效看清一个给定的回归，需要多少请求，有一个闭式的答案。这一章先给公式和主算例，再看低错误率、流量和对照组大小怎样改变它。

### 2.1 公式与算例：0.1% 翻倍要多少请求

设基线错误率为 $`p_0`$，要检测的金丝雀错误率为 $`p_1`$，两臂各 $`n`$ 个请求。NIST 手册给出的检验统计量是合并比例的 z 检验[[1]](https://www.itl.nist.gov/div898/handbook/prc/section3/prc33.htm)：

$$z = \frac{\hat{p}_1 - \hat{p}_0}{\sqrt{\hat{p}(1-\hat{p})\left(\frac{1}{n}+\frac{1}{n}\right)}}$$

NIST 推导单样本比例的样本量时用的是正态近似：在 $`H_0`$ 下检验统计量的分布给出拒绝域，在 $`H_1`$ 下它越过拒绝域的概率就是功效[[2]](https://www.itl.nist.gov/div898/handbook/prc/section2/prc242.htm)。把同样的推导用到两样本上，$`\hat{p}_1-\hat{p}_0`$ 的方差在 $`H_0`$ 下是 $`2\bar{p}\bar{q}/n`$，在 $`H_1`$ 下是 $`(p_0q_0+p_1q_1)/n`$，得到每臂所需请求数：

$$n = \frac{\left(z_{1-\alpha/2}\sqrt{2\bar{p}\bar{q}} + z_{1-\beta}\sqrt{p_0q_0+p_1q_1}\right)^2}{(p_1-p_0)^2}, \qquad \bar{p} = \frac{p_0+p_1}{2}$$

代入 $`p_0 = 0.1\%`$、$`p_1 = 0.2\%`$、α = 0.05（双侧，$`z_{0.975} = 1.96`$）、功效 0.8（$`z_{0.8} = 0.8416`$）：每臂 23,511 个请求，两臂合计 47,022 个。按期望值算，基线一侧会出现 23.5 个错误，金丝雀一侧 47.0 个。

Evan Miller 给过一个经验公式 $`n = 16\sigma^2/\delta^2`$，δ 是想检测的最小效应，二项比例的方差取 $`p(1-p)`$[[16]](https://www.evanmiller.org/how-not-to-run-an-ab-test.html)。原文没有写系数 16 对应的口径，按正态近似它约等于 $`2(z_{0.975}+z_{0.8})^2 = 15.7`$，即 α = 0.05（双侧）、功效 0.8 时的每组样本量。把方差取两臂的平均值，得到 23,960，和精确公式差 1.9%，可以当作心算的校验。

SRE-09 第 3.6 节给过一张相近的表，「错误率翻倍」需要 23,127 个请求。那张表的前提是基线错误率已知（对照组很大）、单侧、判定阈值 $`z = 3`$、功效 0.9，和这里的口径不同，两个数字接近是巧合。比较不同来源的样本量时，先对齐 α、功效、单侧还是双侧、对照组是否计入方差这四项。

### 2.2 低错误率：要数的是错误，不是请求

把基线错误率换成不同的量级，同样查翻倍：

![基线错误率每低 10 倍，所需请求多 10 倍](assets/15-canary-sequential-testing/fig-03.svg)

基线 0.01% 时每臂 235,430 个请求，0.1% 时 23,511 个，1% 时 2,319 个，5% 时 435 个。错误率低于 1% 以后，所需请求数几乎与 $`1/p_0`$ 成正比，期望基线错误数稳定在 23 个左右（四种基线分别是 23.5、23.5、23.2、21.7）。原因是错误稀少时，二项分布接近泊松分布，信息量只取决于观察到了多少个错误，正确的请求几乎不提供信息。

这条结论有两个直接的用法。其一，估算金丝雀能不能下结论，看两臂合计的错误数比看请求数直观：查翻倍需要基线一侧约 24 个错误，查 1.5 倍和 1.2 倍需要的错误数更多，见下一节。其二，既然信息在错误里，判定就可以只看错误事件本身。Lindon 和 Malek 证明，两臂的事件都是泊松过程、强度之比固定时，下一个事件来自哪一臂服从一个参数固定的伯努利分布，各臂的事件计数对随时间变化的流量强度是辅助统计量[[17]](https://arxiv.org/abs/2011.03567)。也就是说，只记录每个错误属于金丝雀还是基线，就能做检验，而且不受昼夜流量起伏的影响。第 3 章的 SPRT 和 mSPRT 都建立在这个序列上。

### 2.3 换算成时长与最小可检测效应

所需请求数除以每臂的流量就是时长。设金丝雀和基线各分 5% 的流量：

![1,000 req/s 的服务，查出翻倍要 7.8 分钟](assets/15-canary-sequential-testing/fig-04.svg)

总流量 1,000 req/s 的服务，查翻倍要 7.8 分钟，查 1.5 倍要 26.1 分钟，查 1.2 倍要 143.7 分钟（约 2.4 小时），需要的请求数分别是 23,511、78,390 和 431,213。同样查翻倍，100 req/s 的服务要 78.4 分钟，10,000 req/s 的服务不到 1 分钟（0.8 分钟）。查 5 倍每臂只要 2,934 个请求，1,000 req/s 下约 1.0 分钟。效应越小，样本量按 $`1/\delta^2`$ 增长，从 2 倍降到 1.2 倍，请求数增加了约 18 倍。

反过来，给定时长就能算出能看清的最小效应。仍是 1,000 req/s、每臂 5%、基线 0.1%：

| 金丝雀时长 | 每臂请求 | 最小可检测倍数（功效 0.8） |
|---|---|---|
| 1 分钟 | 3,000 | 4.93 倍 |
| 10 分钟 | 30,000 | 1.87 倍 |
| 30 分钟 | 90,000 | 1.46 倍 |
| 60 分钟 | 180,000 | 1.32 倍 |

这张表适合写进金丝雀配置的注释里。以 1 分钟为判定窗口时（Flagger 文档示例的分析间隔，见 [CTL-14](./14-progressive-delivery-controllers.md) 导读），在这个流量下，单个 1 分钟窗口只能以 0.8 的功效看清约 4.93 倍的回归；错误率从 0.1% 升到 0.3% 这样的问题，在单个窗口里大概率看不出来，要靠累计多个窗口，而累计又引出第 3 章的偷看问题。Evan Miller 的建议是，实验进行中不报告显著性，改为报告当前样本量下能检测到多大的效应[[16]](https://www.evanmiller.org/how-not-to-run-an-ab-test.html)，放到金丝雀上，就是把「判定通过」改写成「在当前样本下没有发现大于 X 倍的回归」。

### 2.4 对照组的大小

如果把金丝雀和其余全部生产流量比较，对照组的错误率几乎就是已知常数，方差只剩金丝雀一侧。同样查 0.1% 翻倍，金丝雀只需 9,911 个请求，比等规模基线的 23,511 少，后者是前者的 2.37 倍。

这个节省的前提是生产集群和金丝雀可比，而 1.3 节的论据正好相反：长期运行的生产实例缓存是热的、堆是稳定的，新起的金丝雀实例天然吃亏，对比的差异里混进了启动效应[[14]](https://spinnaker.io/docs/guides/user/canary/best-practices/)。Google 和 Netflix 设计 Kayenta 时选择新建一组规模相同的基线，理由就是减小启动效应和系统差异[[15]](https://cloud.google.com/blog/products/gcp/introducing-kayenta-an-open-automated-canary-analysis-tool-from-google-and-netflix)。用 2.37 倍的样本换掉一类系统性偏差，多数情况下是合算的；只有在启动效应可以忽略、或者已经单独预热过的服务上，和生产大盘比较才值得考虑。

## 第 3 章 · 偷看问题与序贯检验：边看边停的代价和办法

固定样本检验的 α 只在「样本量事先定好、只看一次」时成立。金丝雀天然是边跑边看的，这一章先量化偷看的代价，再讲两类允许边看边停的检验。

### 3.1 偷看：同一份数据看 10 次

在累积数据上反复做同一个固定样本检验，每一次都有误报的机会，而且这些机会不会相互抵消。版本没有差异时，K 次等间隔查看中至少一次判失败的概率可以用数值积分逐次递推出来：

![同一份数据看 10 次，5% 的误报率变成 19.3%](assets/15-canary-sequential-testing/fig-05.svg)

每次都按 5% 判定，看 1 次是 5.0%，2 次 8.3%，3 次 10.7%，5 次 14.2%，10 次 19.3%，20 次 24.8%，50 次 32.0%，100 次 37.4%。从 10 次到 100 次，误报率从 19.3% 增加到 37.4%，增长变慢，但在这个范围里一直在增加。

公开资料里的数字方向一致。Evan Miller 的例子是转化率 50%、每来一个观测就检验一次、最多 150 个观测，版本完全相同时误判显著的概率是 26.1%，五倍于名义水平；他还给了反向的换算，偷看 10 次，要把每次的显著性水平定在 1%，实际误报率才是 5%[[16]](https://www.evanmiller.org/how-not-to-run-an-ab-test.html)。本文的数值积分在同样条件下（每次 1%、看 10 次）得到 4.7%。Johari 等人写道，A/B 测试的用户普遍持续盯着 p 值，即使样本有 10,000 个，第一类错误也很容易增加到五倍[[7]](https://arxiv.org/abs/1512.04922)。Spotify 工程博客的一篇文章用一个 z 检验的例子说明，每收集一对新观测就检验一次，两次检验后实际误报率已接近 10%[[18]](https://engineering.atspotify.com/2023/03/choosing-sequential-testing-framework-comparisons-and-discussions)。

金丝雀工具里，偷看常常是配置出来的。Spinnaker 的金丝雀阶段有两种回看方式：Growing 模式每隔一个间隔判一次，每次判定都回到金丝雀生命周期的起点；Sliding 模式每次只看最近一段[[13]](https://spinnaker.io/docs/guides/user/canary/stage/)。Growing 就是在累积数据上反复检验。Netflix 的论文写道，Kayenta 用的是 Mann-Whitney U 这类固定样本检验，本该只用一次，但开发者会在一次实验里多次运行检验以求早发现回归，这正是他们投入序贯检验的动机；论文附录的模拟在每一对新数据到达后就检验一次，100 次模拟里 Kolmogorov-Smirnov 检验有 64 次误报，Mann-Whitney 有 57 次，序贯检验没有误报[[4]](https://arxiv.org/abs/2205.14762)。

按 Kayenta 的口径算一个具体配置：金丝雀运行 3 小时、Growing 模式每 10 分钟判一次，共 18 次判定。Kayenta 的置信水平固定为 98%[[11]](https://github.com/spinnaker/kayenta/blob/5310ab7da1fe42d96b5597f79d0bcd93e21c8f24/kayenta-judge/src/main/scala/com/netflix/kayenta/judge/NetflixACAJudge.scala)，只关心上升的指标相当于每次单侧 1%（先不计 4.3 节的容忍带），18 次累积判定的误报率是 5.6%；换成 Sliding、每次只看最近 10 分钟，18 个窗口互不重叠，误报率是 $`1-0.99^{18} = 16.5\%`$。如果用的是每次双侧 5% 的检验，18 次累积判定的误报率是 24.0%。Spinnaker 给出的起步配置里「use lookback」为 no，每 60 分钟判一次、共 3 次[[14]](https://spinnaker.io/docs/guides/user/canary/best-practices/)，查看次数少，偷看的代价也小。

### 3.2 Wald SPRT：把每个错误记成一步证据

序贯概率比检验（SPRT）由 Wald 在 1945 年提出[[5]](https://doi.org/10.1214/aoms/1177731118)[[19]](https://en.wikipedia.org/wiki/Sequential_probability_ratio_test)。它在每个观测到达后更新对数似然比 $`S_n = \sum \log \frac{f_1(x_i)}{f_0(x_i)}`$，设两条边界：$`S_n \ge b`$ 时接受 $`H_1`$，$`S_n \le a`$ 时接受 $`H_0`$，介于两者之间就继续观察。边界取[[19]](https://en.wikipedia.org/wiki/Sequential_probability_ratio_test)：

$$a \approx \log\frac{\beta}{1-\alpha}, \qquad b \approx \log\frac{1-\beta}{\alpha}$$

近似来自离散观测会越过边界一小段，连续情形下是精确的[[19]](https://en.wikipedia.org/wiki/Sequential_probability_ratio_test)。

把它用在 2.2 节的错误序列上。两臂流量相同时，下一个错误来自金丝雀的概率是 $`\theta = r/(1+r)`$，$`r`$ 是两臂错误率之比[[17]](https://arxiv.org/abs/2011.03567)。$`H_0`$ 取 $`r = 1`$（θ = 0.5），$`H_1`$ 取 $`r = 2`$（θ = 2/3）。每个错误对 $`S_n`$ 的贡献只有两种：来自金丝雀加 $`\log(4/3) = 0.2877`$，来自基线加 $`\log(2/3) = -0.4055`$。α = 0.05、功效 0.8 时，两条边界是 $`a = -1.5581`$、$`b = 2.7726`$，即约 −1.56 和 2.77。

![每个错误给证据加减一步，碰到边界就停](assets/15-canary-sequential-testing/fig-06.svg)

图中两条路径是固定随机种子的示意：坏版本那条在第 39 个错误越过 2.77，判回滚；好版本那条在第 25 个错误跌破 −1.56，判放行。每一步只加 0.29 或减 0.41，判定器不需要知道当前流量是多少，也不需要按分钟聚合。

平均要多少个错误？Wald 的近似（忽略越界的那一小段）给出：$`H_0`$ 下平均 22.8 个，$`H_1`$ 下平均 33.7 个。模拟 100,000 次的结果略多，因为最后一步会越过边界（百分比和分位数是模拟值，换随机种子会差几个十分位）：

| 真实错误率之比 | 判回滚的概率 | 平均错误数 | 第 95 百分位错误数 | 平均每臂请求 |
|---|---|---|---|---|
| 1（好版本） | 4.5% | 25.6 | 71 | 12,822 |
| 1.5 | 46.7% | 43.8 | 116 | 17,528 |
| 2（设计的备择） | 82.7% | 37.3 | 87 | 12,428 |
| 3 | 97.4% | 24.4 | 49 | 6,099 |

和固定样本比：查翻倍时 SPRT 平均每臂 12,428 个请求，是双侧固定样本 23,511 的 53%，是单侧固定样本 18,519 的 67%；单侧固定样本在 $`H_1`$ 下要等到约 55.6 个错误才判定。省下的样本来自两端：坏版本证据积累得快，就早停；好版本的证据积累得也快，同样早停。

SPRT 的局限也在这张表里。第一，它的误差保证只对设计时写下的两个点成立，真实回归是 1.5 倍时，判回滚的概率约 47%，平均要 43.8 个错误，比设计点还多。第二，停止时间没有上限，好版本有 5% 的运行要等到 71 个错误以上才放行，实际部署要加一个截断（到某个时长仍未越界就按固定样本检验判定），截断会让 α 和 β 略有变化。第三，它要求事先选定一个具体的备择值，金丝雀的回归大小事先往往不知道。

### 3.3 mSPRT 与 always-valid p 值：任何时刻停下都有效

mSPRT 解决第三个问题：对备择假设的效应取一个混合分布，用混合后的似然比 $`\Lambda_n = \int (f_\theta / f_{\theta_0})^n \, dH(\theta)`$ 代替单点的似然比，第一次 $`\Lambda_n \ge 1/\alpha`$ 时拒绝 $`H_0`$[[7]](https://arxiv.org/abs/1512.04922)。在原假设下混合似然比是非负鞅，它在整个无限时间里越过 $`1/\alpha`$ 的概率不超过 α，所以无论什么时候看、什么时候停，误报率都有保证。Johari 等人称这类 p 值为 always-valid p 值，把 mSPRT 追溯到 Robbins 1970 年的工作，并报告这套两组比较的 p 值和置信区间从 2015 年 1 月起在一个服务数千客户的大规模平台上运行[[7]](https://arxiv.org/abs/1512.04922)；KDD 2017 的论文写明部署方是商用 A/B 测试平台 Optimizely[[6]](https://www.kdd.org/kdd2017/papers/view/peeking-at-ab-tests-why-it-matters-and-what-to-do-about-it)。

二项数据要小心。Johari 等人对转化率这类二值数据用中心极限定理做近似，他们写明，α 不太小时，mSPRT 很可能在渐近分布变准之前就停下，此时第一类错误不受控制[[7]](https://arxiv.org/abs/1512.04922)。金丝雀的错误率常在 0.1% 量级，正态近似更不可靠。Lindon 和 Malek 给出的做法避开了这个问题：对多项分布参数取 Dirichlet 混合（两臂时是 Beta 混合），后验几率 $`O_n`$ 在原假设下是非负鞅，有 $`P(\exists n: O_n \ge 1/u) \le u`$，序贯 p 值取 $`p_n = \min(p_{n-1}, 1/O_n)`$；配合 2.2 节的事件标签序列，它对随时间变化的流量强度不敏感[[17]](https://arxiv.org/abs/2011.03567)。

在同一个错误序列上模拟这种检验（Beta(5, 5) 混合，即 $`k = 10`$；只在金丝雀一侧占比偏高时判失败，最多观察 2,000 个错误，每行模拟 40,000 次）：

- 好版本：2,000 个错误以内被判失败的概率约 2%，低于 5%。同样条件下，从第 10 个错误起每来一个错误就做一次单侧 5% 的 z 检验，误报率是 41.1%；只看到第 300 个错误为止，也有 31.0%。
- 错误率翻倍：全部检出，平均 77.6 个错误（中位数 67），折合每臂 25,862 个请求。
- 错误率 3 倍和 5 倍：平均 36.6 个和 22.5 个错误，每臂 9,156 和 3,750 个请求。固定样本设计按翻倍定好了 23,511，5 倍的回归也要等满。
- 错误率 1.5 倍：平均 215.4 个错误，每臂 86,160 个请求。

混合分布的宽度要和关心的效应匹配。Johari 等人证明，使期望运行时间最短的混合分布与效应的先验分布相匹配[[7]](https://arxiv.org/abs/1512.04922)；本例中 $`k = 4`$、10、20、100 时查翻倍分别平均要 77.2、77.6、82.2、114.3 个错误，$`k = 100`$ 的混合集中在 θ = 0.5 附近，对 θ = 2/3 这样的效应反应慢。

Netflix 的论文报告了随时有效的序贯检验在两个客户端金丝雀案例上的效果（方法基于 Howard 等人的置信序列，不是 mSPRT）。播放启动时延（PlayDelay）的案例里，序贯 p 值在约 65 秒后降到 0.01 以下，多个分位数显著变大，中位数增加了 11 到 255 毫秒（99% 置信区间）；成功播放启动（SPS）事件计数的案例里，一个让多种设备播放失败的缺陷在 11.08 秒内被检出；论文的结论是两例都在几秒内告警，原有的固定样本方法要 30 分钟以上[[4]](https://arxiv.org/abs/2205.14762)。Lindon 和 Malek 的论文引用了一家流媒体公司的金丝雀数据，一个影响约 60% 设备的缺陷在不到 1 秒内被检出[[17]](https://arxiv.org/abs/2011.03567)。这些是大效应、大流量的情形，第 2 章的算术同样适用：效应越小，任何检验需要的错误数都越多。

### 3.4 怎么选

三种方案和偷看后的固定样本放在一起：

![SPRT 平均省近一半请求，mSPRT 换来随时可看](assets/15-canary-sequential-testing/fig-07.svg)

固定样本只看一次，在样本量处功效最高，但中途不能下结论；看 18 次以后，好版本被判失败的概率是 24.0%。Wald SPRT 在设计点上最省（每臂 12,428 个请求，误报约 5%），但只对写下的备择值最优。mSPRT 在设计点上比固定样本多用约 10%（25,862 对 23,511），换来任何时刻停下都有效（模拟误报约 2%），对大效应停得很早。

Spotify 的实验平台选择了第四种：序贯组检验（GST）配合 α 消耗函数。他们的结论是，能估出最大样本量时，无论数据是批量到达还是流式到达，GST 的功效最高；它的限制是要事先估出最大样本量，超出就会抬高误报，而且查看次数超过几百次后，所需的数值积分不再可行；always-valid 检验支持流式和批量数据，但在批量数据上分析时天然偏保守；对 K 次查看直接用 Bonferroni 也能控制误报，但检验统计量在各次查看之间高度相关，这种做法本来就保守[[18]](https://engineering.atspotify.com/2023/03/choosing-sequential-testing-framework-comparisons-and-discussions)。

放到金丝雀上，可以按数据到达方式来选：

- 错误、失败这类事件流能实时拿到，用 2.2 节的事件标签序列做 mSPRT，随时可看，好版本也能在样本足够时放行。
- 只在几个固定时刻判定（例如 Spinnaker 起步配置的每小时一次、共 3 次），用 GST 或 Bonferroni，每次的水平取 α/3。
- 回归大小有明确的阈值（例如「错误率翻倍就回滚」），SPRT 最省样本，记得加截断。

## 第 4 章 · 多个指标与 Mann-Whitney：校正谁、比较什么

金丝雀很少只看一个指标。指标一多，误判的机会也多；每个指标用什么检验、比的是分布的哪一部分，又决定了哪些回归看得见。

### 4.1 多重比较：回滚规则校正 α，放行规则校正功效

「任一指标变差就回滚」是最常见的规则。设 m 个指标在好版本上相互独立，各自按 α = 5% 判定，至少一个被判坏的概率是：

| 指标数 m | 不校正的误回滚率 | Bonferroni 后每个指标的水平 | 校正后的误回滚率 |
|---|---|---|---|
| 1 | 5.0% | 0.05 | 5.0% |
| 5 | 22.6% | 0.01 | 4.9% |
| 10 | 40.1% | 0.005 | 4.9% |
| 20 | 64.2% | 0.0025 | 4.9% |
| 40 | 87.1% | 0.0013 | 4.9% |

Bonferroni 的做法是把每个比较的置信系数取为 $`1-\alpha/g`$，由 Bonferroni 不等式保证总体置信系数至少是 $`1-\alpha`$[[8]](https://www.itl.nist.gov/div898/handbook/prc/section4/prc473.htm)。指标之间正相关时（例如 p50 和 p99 延迟），它偏保守。Benjamini 和 Hochberg 提出的另一种准则是控制错误发现率，也就是被拒绝的假设里错误拒绝的期望比例，在所有原假设都为真时它与总体错误率相同，其余情况下更小，控制它有可能换来更高的功效[[20]](https://academic.oup.com/jrsssb/article/57/1/289/7035855)。回滚决策关心的是「好版本有没有被回滚」，任何一个误判都会导致回滚，所以这里要控制的是总体错误率，FDR 更适合「从很多指标里挑出哪些真的变了」这一步排查。Johari 等人证明 Bonferroni 和不假设独立的 BH 版本都可以直接用在 always-valid p 值上，在任意停止时刻仍分别控制总体错误率和 FDR；假设独立的 BH 版本要对停止时刻加条件[[7]](https://arxiv.org/abs/1512.04922)，第 3 章的序贯检验和本节的校正可以叠加使用。

放行规则的方向相反。Spotify 的决策规则要求护栏指标全部「显著不劣于对照」才发布，他们指出，这类规则不需要对误报率做多重比较校正，因为要同时满足所有护栏，并没有多出来的误报机会；需要校正的是功效：5 个护栏各有 80% 的功效，同时通过的概率远低于 40%，10 个时约 11%，把每个护栏的功效按 $`1-\beta/m`$ 设计，整体功效才能回到目标值[[9]](https://engineering.atspotify.com/2024/03/risk-aware-product-decisions-in-a-b-tests-with-multiple-metrics)。本文按独立假设复算，5 个和 10 个护栏的联合功效分别是 32.8% 和 10.7%，按 $`\beta/m`$ 校正后是 81.5% 和 81.7%。这对金丝雀的启示是：如果放行要求「每个指标都证明不变差」，好版本会因为样本不够、证明不了而被大量卡住，样本量要按 $`\beta/m`$ 重新算。

Workbook 建议按指标与用户可感知问题的相关程度排序，只选排在前面的少数几个，也许不超过一打（12 个）；指标太多收益递减，维护成本和对发布流程信任的损害会超过收益[[3]](https://sre.google/workbook/canarying-releases/)。多重比较是这条建议的统计面：指标从 5 个加到 20 个，不校正的误回滚率从 22.6% 升到 64.2%。

### 4.2 Kayenta 的计分规则：误判率随指标个数呈锯齿形

Kayenta 没有用 Bonferroni，它用计分。判定文档写明：每个指标组的分数是「通过的指标数 ÷ 参与计分的指标数 × 100」，总分是各组分数的加权平均，与阈值比较时含等于；标记为 `critical: true` 的指标若被判 High 或 Low 且超过关键效应阈值，总分直接置 0[[10]](https://spinnaker.io/docs/guides/user/canary/judge/)。最佳实践写明，任何一次运行低于 marginal 阈值，整个金丝雀立即失败，最后一次运行达到 pass 阈值才算通过；给出的起点是 marginal 75、pass 95，并提醒一个组里指标多、其中一个失败而其余通过时，这个组整体仍可能通过[[14]](https://spinnaker.io/docs/guides/user/canary/best-practices/)。

pass 95 意味着一个组能容忍的失败指标数是 $`\lfloor m \times 5\% \rfloor`$：19 个以内一个都不能失败，20 到 39 个能容忍 1 个，40 个能容忍 2 个。假设好版本上每个指标被误判的概率是 2%（98% 置信区间、双向判定的名义值，先不计 4.3 节的容忍带），相互独立：

![通过线 95 分时，19 个指标误判 31.9%，20 个只有 6.0%](assets/15-canary-sequential-testing/fig-08.svg)

5 个指标 9.6%，10 个 18.3%，12 个 21.5%，19 个 31.9%；加到 20 个，因为开始容忍 1 个失败，降到 6.0%；21 个 6.5%，40 个 4.6%。误回滚率随指标个数呈锯齿形，在容忍数跳变的位置突然下降。

锯齿的另一面是漏报。20 个指标、容忍 1 个失败的配置里，如果真正的回归只体现在错误率这一个指标上，它被判 High 以后分数是 95，照样通过。这就是 Spinnaker 推荐把错误率这类关键指标标成 `critical: true`，或者单独放进一个组的原因[[14]](https://spinnaker.io/docs/guides/user/canary/best-practices/)。实际的每指标误判率也未必是 2%：按 4.3 节的正态近似，计入容忍带、点相互独立时它约 0.2%，19 个指标的组误判约 3.6%；反过来，1.2 节的模拟里（未计容忍带）相邻点相关系数为 0.5 时它是 17.2%，这时 19 个指标的组几乎每次都会失败。

### 4.3 Mann-Whitney U 检验：比的是秩，看得见什么

Mann-Whitney U 检验（Mann 与 Whitney 1947 年提出[[21]](https://doi.org/10.1214/aoms/1177730491)）把两组样本合在一起排秩，检验一组是否系统性地大于另一组。U 统计量除以 $`n_1 n_2`$ 就是 ROC 曲线下面积（AUC），即从金丝雀和基线各随机抽一个值、金丝雀更大的概率[[22]](https://en.wikipedia.org/wiki/Mann%E2%80%93Whitney_U_test)；两组没有差异时 AUC = 0.5，原假设下 U 的标准差是 $`\sqrt{n_1 n_2 (n_1+n_2+1)/12}`$[[22]](https://en.wikipedia.org/wiki/Mann%E2%80%93Whitney_U_test)。Kayenta 的判定文档对它的说明是：不假设数据服从钟形曲线之类的特定分布，小到可能是随机噪声的差异会被忽略[[10]](https://spinnaker.io/docs/guides/user/canary/judge/)。

Kayenta 的判定细节在源码里写得很清楚。`NetflixACAJudge` 构造分类器时传入 `tolerance = 0.25, confLevel = 0.98`[[11]](https://github.com/spinnaker/kayenta/blob/5310ab7da1fe42d96b5597f79d0bcd93e21c8f24/kayenta-judge/src/main/scala/com/netflix/kayenta/judge/NetflixACAJudge.scala)；分类器计算 Mann-Whitney 检验给出的置信区间和 Hodges-Lehmann 估计，把容忍带设为估计值绝对值的 ±0.25 倍，置信区间下界高于容忍带上沿、且效应量达到 `allowedIncrease` 才判 High[[12]](https://github.com/spinnaker/kayenta/blob/5310ab7da1fe42d96b5597f79d0bcd93e21c8f24/kayenta-judge/src/main/scala/com/netflix/kayenta/judge/classifiers/metric/MannWhitneyClassifier.scala)。`allowedIncrease` 默认是 1.0，相当于不设效应量门槛[[10]](https://spinnaker.io/docs/guides/user/canary/judge/)。

容忍带让判定比单纯的 98% 置信区间更严。按正态近似，置信区间是「估计值 ± 2.3263 倍标准误」，下界高于 0.25 倍估计值，等价于估计值超过 $`2.3263/0.75 = 3.10`$ 倍标准误。版本无差异时，单侧误判概率从 1% 降到约 0.10%；代价是同样的功效要多约 1.55 倍样本。这层设计压低了单指标的误判率，部分抵消了 4.2 节的多指标问题，但它是按估计值的比例定的，不对应一个固定的业务阈值。

Mann-Whitney 看不见什么，取决于喂给它的数据。设金丝雀有 1% 的请求变得比所有基线请求都慢，其余 99% 不变，AUC 只从 0.5 移到 $`0.5 + 0.01/2 = 0.505`$。按请求做检验，98% 置信水平、0.8 功效下每臂要 66,907 个请求；若 10% 的请求变慢，AUC 是 0.550，每臂 670 个就够。反过来，Kayenta 的典型输入是每分钟一个点，两臂各 60 个点时，能以 0.8 功效看清的最小 AUC 偏移是 0.167，也就是 AUC 要到约 0.667；按最佳实践的下限 50 个点算，要到 0.683。

所以同一个「1% 请求变慢」的回归，在不同的指标口径下结论完全不同：如果每分钟的点是平均延迟，1% 的慢请求被平均掉，60 个点很可能看不出来；如果每分钟的点是 p99，慢请求的比例到 1% 左右时，金丝雀每分钟的 p99 要么落在变慢的区间里，要么被推到快请求分布的最顶端，都高于基线的 p99，AUC 接近 1，几分钟就能检出。Netflix 的论文强调同一点：PlayDelay 的均值可以不变而尾部变重，大的 PlayDelay 即使不频繁也被视为严重的性能回归，只比较均值的范围太窄[[4]](https://arxiv.org/abs/2205.14762)。延迟指标要按回归最可能出现的位置选口径，至少同时放进中位数和 p99 两条序列。

## 第 5 章 · 典型故障与公开事故：被当成误报的拒绝、规模不足与没有接入判定的信号

找到的公开复盘里，没有一起把根因写成「金丝雀的统计检验算错了」。下面两起公开事故讲的是判定的输入和判定结果的使用，两个示意场景讲偷看和多指标。Google Compute Engine 2016-04-11 的事故里，金丝雀正确判定新配置不安全，但结论没有回传给推送流程[[23]](https://status.cloud.google.com/incident/compute/16007)，完整经过见 [CTL-13](./13-config-push-poison-pill.md) 第 5.1 节，本篇不再展开。

判定失败时，先排除统计原因，再定性：

![金丝雀判失败，先排除四个统计原因再定性](assets/15-canary-sequential-testing/fig-09.svg)

### 5.1 【公开事故】Facebook 配置金丝雀：被当成误报的拒绝，和规模不够的通过

Facebook 在 SOSP 2015 发表的配置管理论文里记录了自动金丝雀的三件事，论文没有给出日期[[24]](https://sigops.org/s/conferences/sosp/2015/current/2015-Monterey/printable/008-tang.pdf)。

金丝雀服务按配置附带的规格分阶段测试，例如第一阶段在 20 台服务器上，第二阶段在一个有数千台服务器的完整集群上；每个阶段规定目标服务器、健康检查指标和通过条件，例如用新配置的服务器的点击率不能比仍用旧配置的服务器低 x% 以上[[24]](https://sigops.org/s/conferences/sosp/2015/current/2015-Monterey/printable/008-tang.pdf)。这是一个与同时运行的对照组比较的判定，和 1.3 节的设计一致。

第一件是成功拦截。一名工程师同时改了客户端代码和配置模式，代码没赶上当天的发布分支；五天后她提交了使用新模式的配置。金丝雀先把新配置部署到生产中的 20 台服务器，把它们的错误日志和其余生产服务器比较，发现错误日志快速增长，中止了发布，避免了一次故障[[24]](https://sigops.org/s/conferences/sosp/2015/current/2015-Monterey/printable/008-tang.pdf)。

第二件是判定被绕过。另一名工程师的配置变更被金丝雀拒绝，原因是它导致应用的部分实例崩溃。她看了改动，认为改动小到不可能出错，判断是金丝雀工具的误报，于是越过拒绝发布了配置，结果引起更多崩溃，立即回退后缓解。事后发现配置本身没有错，它让应用走进一条新的代码路径，触发了一个隐蔽的竞态缺陷[[24]](https://sigops.org/s/conferences/sosp/2015/current/2015-Monterey/printable/008-tang.pdf)。[CTL-13](./13-config-push-poison-pill.md) 第 2.4 节把这一件当作「人把判定挡在回路外」的例子提过。

第三件是规模不够。一个配置错误把移动端请求导向一条少见的代码路径，去后端存储取数据，给存储带来过大负载、时延大幅上升。当时金丝雀只在少量服务器上测试，规模不足以引发负载问题，时延上升在全站部署后才显现。此后他们增加了一个在数千台服务器的集群上测试新配置的阶段[[24]](https://sigops.org/s/conferences/sosp/2015/current/2015-Monterey/printable/008-tang.pdf)。

对照本篇的机制：第二件说明误报率的成本不只是一次重新发布。如果一条流水线的误回滚率是 4.2 节 10 个指标时的 18.3%，工程师大约每五六次正常发布就会见到一次「判失败、重跑又通过」，把拒绝当成误报就成了合理的经验判断；判定器说对的那一次，也就被一起绕过了。可做的改进是让每一次拒绝都附带可核对的证据：效应估计、置信区间、样本量，以及这条流水线历史上的误回滚率。第三件是功效问题的另一种形态：负载类的回归只在规模足够时才发生，少量服务器上效应为零，任何检验都没有功效，要靠更大规模的阶段；金丝雀台数与触发概率的算术见 [CTL-13](./13-config-push-poison-pill.md) 导读。

### 5.2 【公开事故】GitHub 2025-08-05：分阶段的迁移没有接上监控信号

GitHub 2025 年 8 月的可用性报告记录了这次事故[[25]](https://github.blog/news-insights/company-news/github-availability-report-august-2025/)。UTC 15:33，GitHub 开始一次生产数据库迁移，删除一张支撑拉取请求功能的表里的一列。这一列已经不被直接使用，但 ORM 在一部分拉取请求查询里仍然引用它，于是推送、webhook、通知和拉取请求的错误率升高，影响峰值约为全部网页和 REST API 流量的 4%。报告给这次事故的标注是从 15:42 起持续 32 分钟。

缓解手段是部署一个让 ORM 忽略已删除列的改动，大部分受影响的服务在 16:13 恢复。但这个修复只应用到了最大的生产环境，一些定制环境和金丝雀环境的更新没有带上它，引发了第二次事故，影响约 0.1% 的拉取请求流量，到 19:45 才完全解决[[25]](https://github.blog/news-insights/company-news/github-availability-report-august-2025/)。

报告写明，迁移本来有保护措施，包括先在验证环境渐进推出和确认关卡（acknowledge gates）；这次事故暴露的是一个应用监控缺口，补上它就能在观察到影响时阻止继续推出[[25]](https://github.blog/news-insights/company-news/github-availability-report-august-2025/)。整改有两项：增加自动化和保护措施，不依赖人工介入也能防止此类事故；简化部分变更在各环境间的同步，这本可以避免第二次事故。同一份报告还记录了 8 月 27 日的一次删列迁移，ORM 仍引用被删的列，Copilot 请求平均 36% 失败、峰值 77%，报告称它与 8 月 5 日的事故类似，预防这类情况的修复还在进行，没能及时完成；此后临时禁止了所有删列操作[[25]](https://github.blog/news-insights/company-news/github-availability-report-august-2025/)。

对照本篇的机制（以下为推断，报告没有写判定器的内部细节）：错误率升高到全部流量的 4% 这一级的回归，按第 2 章的算术，在这样的流量下几乎一出现就能判定，统计方法在这里不是瓶颈；瓶颈是判定没有拿到这个信号，分阶段的推出流程里，没有一个关卡读取应用的错误率。这和 GCE 2016 的结论未回传是同一类问题的两端：一个是有判定没有回传，一个是有关卡没有信号。第 6 章第 1 条把「判定读的是哪几条序列」放在最前面检查。

### 5.3 【示意】每 10 分钟判一次：坏版本拦得更快，好版本也被误杀

以下为按机制构造的示意场景，数字为算例。

一个服务的金丝雀用 Kayenta 判定，运行 3 小时，起初按起步配置每 60 分钟判一次、共 3 次。团队希望坏版本被更早拦下，把间隔改成 10 分钟、回看方式选 Growing，每次判定都用从开始到当前的全部数据，共 18 次判定。错误率指标标为关键指标，只关心上升。

改动后，明显的坏版本确实在第一个或第二个 10 分钟就被拦下。同时，好版本被判失败的次数变多了：按 3.1 节的计算，错误率这一个关键指标在 18 次累积判定中的误报率是 5.6%，原来 3 次判定时是 2.28%，名义上的 1% 在两种配置下都不成立，次数越多偏得越远。团队看到的现象是「同一个版本，第一次判失败，重跑一次通过」，和第 5.1 节第二件事的前因相同。

处置有三个方向：查看次数恢复到少数几次，每次的水平按次数用 Bonferroni 分摊；关键的错误计数改用 3.3 节的事件序列 mSPRT，随时可看而误报率有上限；或者保留每 10 分钟一次的早停，但只对极端效应（例如错误率超过 5 倍）早停，常规判定仍放在最后一次。

### 5.4 【示意】从 19 个指标加到 20 个：误回滚少了，回归也放过去了

以下为按机制构造的示意场景，数字为算例。

一个团队的金丝雀配置有 19 个指标，全部在一个组里，pass 阈值 95，没有关键指标。好版本经常被判失败，按 4.2 节的计算误回滚率约 31.9%。一次例行调整加了一个磁盘 I/O 指标，误回滚率降到约 6.0%，团队认为判定「变稳了」。

两周后，一个版本让错误率从 0.1% 升到 0.3%。错误率指标被判 High，其余 19 个指标通过，分数 95，金丝雀通过，版本全量发布。分数达到 95 是因为 20 个指标的组允许 1 个失败，这条规则对每个指标一视同仁。

对照本篇的机制：误判率的下降来自容忍数从 0 跳到 1，判定的灵敏度也一起下降了。改法是把错误率和延迟这类直接影响用户的指标标为 `critical: true` 或单独成组，其余诊断类指标保留在计分组里；把指标数控制在 Workbook 建议的一打（12 个）左右以内[[3]](https://sre.google/workbook/canarying-releases/)；对计分组的误回滚率按 4.2 节的方法估一下，作为调参的依据。

## 第 6 章 · Runbook：金丝雀判失败或判通过后的复核

以下阈值是起点建议，按服务的基线调整。PromQL 中的指标名 `http_requests_total`、标签 `version` 和 `code` 为示例，换成实际的名称；python3 命令只用标准库。

- [ ] **1. 判定读的是哪几条序列**：列出判定配置里每个指标的查询，确认每条都按金丝雀和基线分开（标签里有版本或 Pod 模板哈希），并且错误率、核心延迟在内。缺少任一条，先补信号再谈统计（第 5.2 节）。查询覆盖了整个服务而不只金丝雀的，按 [CTL-14](./14-progressive-delivery-controllers.md) 第 2.3 节处理。
- [ ] **2. 数两臂的样本**：`sum by (version) (increase(http_requests_total{service="svc"}[30m]))` 和 `sum by (version) (increase(http_requests_total{service="svc",code=~"5.."}[30m]))`。两臂合计错误数少于 20 个时（基线 0.1% 时约每臂 1 万个请求），只能以 0.8 功效看清约 2.70 倍以上的回归，按「样本不足」处理，延长而不判定。
- [ ] **3. 算所需样本**：`python3 -c 'from statistics import NormalDist as N;import math;p0,p1,a,pw=0.001,0.002,0.05,0.8;z=N().inv_cdf;pb=(p0+p1)/2;print(math.ceil((z(1-a/2)*math.sqrt(2*pb*(1-pb))+z(pw)*math.sqrt(p0*(1-p0)+p1*(1-p1)))**2/(p1-p0)**2))'`，输出 23511，即每臂请求数。除以每臂流量得到所需时长，长于金丝雀时长的，在配置里写明「本金丝雀只能检出 X 倍以上的回归」。
- [ ] **4. 判通过时报最小可检测效应**：用第 3 条的公式反解，或查第 2.3 节的表。1,000 req/s、每臂 5%、基线 0.1% 时，10 分钟只能以 0.8 功效看清 1.87 倍；判通过的结论写成「未发现大于 1.87 倍的回归」。
- [ ] **5. 数查看次数**：Spinnaker 金丝雀阶段看 Lookback Type 与 Interval，Argo Rollouts 看 AnalysisRun 的测量次数（`kubectl argo rollouts get rollout <name>`）。在累积数据上判定超过 1 次，且用的是固定样本检验，按第 3.1 节查表：每次 5%、10 次约 19.3%，每次单侧 1%、18 次约 5.6%。
- [ ] **6. 数指标与容忍数**：同一组内的指标数 m 和 pass 阈值 P，容忍的失败数是 `python3 -c 'm,P=20,95;print(int(m*(1-P/100)+1e-9))'`。容忍数大于 0 的组里不放错误率这类关键指标；m 超过 12 时，按第 4.2 节估算误回滚率。
- [ ] **7. 关键指标单独处理**：错误率和面向用户的延迟标 `critical: true` 或单独成组[[14]](https://spinnaker.io/docs/guides/user/canary/best-practices/)；回滚规则「任一关键指标变差」按 Bonferroni 分摊，每个指标水平取 α/m[[8]](https://www.itl.nist.gov/div898/handbook/prc/section4/prc473.htm)。
- [ ] **8. 查时间点的自相关**：把基线一侧每分钟的值导出成一行一个数，`python3 -c 'import sys,statistics as s;x=[float(l) for l in sys.stdin];m=s.mean(x);print(round(sum((a-m)*(b-m) for a,b in zip(x,x[1:]))/sum((a-m)**2 for a in x),2))' < baseline.txt`。一阶自相关超过 0.3 时，误判率会明显高于名义值（第 1.2 节的模拟里 0.5 对应 17.2%），把步长拉长到自相关低于 0.3，或改用按请求计数的指标。
- [ ] **9. 延迟指标看口径**：同一个延迟同时放 p50 和 p99 两条序列；只有平均延迟的，1% 量级的尾部回归基本看不见（第 4.3 节）。`allowedIncrease` 仍为默认 1.0 的，确认这是有意的选择。
- [ ] **10. 错误计数做序贯复核**：从第 2 条拿到金丝雀错误数 x 和两臂合计错误数 n（两臂流量相同），`python3 -c 'from math import lgamma,log,exp;x,n,k=60,90,10;B=lambda a,b:lgamma(a)+lgamma(b)-lgamma(a+b);o=B(k/2+x,k/2+n-x)-B(k/2,k/2)-n*log(0.5);print(round(min(1,exp(-o)),4))'`，示例输入输出 0.0319。输出是这一刻的 always-valid p 值[[17]](https://arxiv.org/abs/2011.03567)，持续计算时取历史最小值；低于 0.05 且金丝雀占比 x/n 大于 0.5 时判回滚，这个结论不受查看次数影响。两臂流量不等时（金丝雀流量占比为 w），把 `k/2` 换成 `k*w` 与 `k*(1-w)`，把 `n*log(0.5)` 换成 `x*log(w)+(n-x)*log(1-w)`，判回滚的条件改为 x/n 大于 w。
- [ ] **11. 绕过拒绝前留证据**：人工越过判定前，记下效应估计、置信区间、样本量和本流水线近 30 次发布的误回滚率（判失败后重跑通过且未发现问题的比例）。误回滚率超过 10% 时，先按第 5–8 条调判定，而不是逐次人工放行（第 5.1 节）。
- [ ] **12. 低流量服务换手段**：第 3 条算出的时长超过 2 小时、又不能加大金丝雀权重的，不再依赖统计判定拦截小回归：把金丝雀判定限定在 5 倍以上的大效应，小回归交给发布后的燃烧率告警（见 [SRE-06](https://zyaochen.github.io/sre-runbook/06-alerting-oncall/) 第 5 章的低流量处理）。

## 延伸阅读

- 📎 [CTL-14｜变更控制｜渐进发布控制器：Argo Rollouts 与 Flagger 分析阶段、自动回滚判据与回滚本身的风险](./14-progressive-delivery-controllers.md)：判定结果怎样驱动权重和回滚，以及控制器层面的误报与漏报。
- 📎 [CTL-13｜变更控制｜配置秒级推送与毒丸防护：分阶段推送、配置校验、最后已知良好版本与全局开关](./13-config-push-poison-pill.md)：判定结论怎样回传推送器，GCE 2016 的完整经过。
- 📎 [CTL-16｜变更控制｜功能开关与熔断开关：评估一致性、开关依赖、过期开关清理与开关系统自身故障](./16-feature-flags-kill-switch.md)：按开关放量时，对照组和样本单位换成了用户。
- 📎 [CTL-01｜控制论底座｜反馈回路解剖：传感、控制器与执行器，时延、增益、死区与迟滞](./01-feedback-loop-anatomy.md)：判定器作为传感器的时延与噪声。
- 📎 [SRE-09｜地基｜变更是头号故障源：发布、灰度、回滚与冻结](https://zyaochen.github.io/sre-runbook/09-change-management/)：金丝雀的原则、泊松近似的样本量和对照组比较。
- 📎 [SRE-06｜地基｜告警与值班：燃烧率告警、降噪与可持续 on-call](https://zyaochen.github.io/sre-runbook/06-alerting-oncall/)：低流量下燃烧率失真的四个办法，与金丝雀样本不足是同一个问题。
- 📎 [SRE-28｜索引｜可靠性算术速查：七组公式、适用条件与复算脚本](https://zyaochen.github.io/sre-runbook/28-reliability-arithmetic/)：多指标误报换算等公式。
- 📎 [OBS-16｜持续剖析与关联｜变更感知与自动定界工程：发布/配置/开关事件接入、对照窗口统计检验与依赖拓扑上游根因收敛](https://zyaochen.github.io/sre-observability/16-change-aware-triage/)：变更事件接入、同步基线与效应量门禁的工程实现。

## 参考文献

[1] NIST/SEMATECH. e-Handbook of Statistical Methods, 7.3.3 How can we determine whether two processes produce the same proportion of defectives? (2012) [https://www.itl.nist.gov/div898/handbook/prc/section3/prc33.htm](https://www.itl.nist.gov/div898/handbook/prc/section3/prc33.htm)

[2] NIST/SEMATECH. e-Handbook of Statistical Methods, 7.2.4.2 Sample sizes required (2012) [https://www.itl.nist.gov/div898/handbook/prc/section2/prc242.htm](https://www.itl.nist.gov/div898/handbook/prc/section2/prc242.htm)

[3] Google. The Site Reliability Workbook, Chapter 16: Canarying Releases (online edition, 2018) [https://sre.google/workbook/canarying-releases/](https://sre.google/workbook/canarying-releases/)

[4] Michael Lindon, Chris Sanden, Vaché Shirikian. Rapid Regression Detection in Software Deployments through Sequential Testing. KDD (2022) [https://arxiv.org/abs/2205.14762](https://arxiv.org/abs/2205.14762)

[5] Abraham Wald. Sequential Tests of Statistical Hypotheses. The Annals of Mathematical Statistics 16(2):117-186 (1945) [https://doi.org/10.1214/aoms/1177731118](https://doi.org/10.1214/aoms/1177731118)

[6] Ramesh Johari, Pete Koomen, Leonid Pekelis, David Walsh. Peeking at A/B Tests: Why it matters, and what to do about it. KDD (2017) [https://www.kdd.org/kdd2017/papers/view/peeking-at-ab-tests-why-it-matters-and-what-to-do-about-it](https://www.kdd.org/kdd2017/papers/view/peeking-at-ab-tests-why-it-matters-and-what-to-do-about-it)

[7] Ramesh Johari, Leonid Pekelis, David Walsh. Always Valid Inference: Bringing Sequential Analysis to A/B Testing. arXiv:1512.04922 (2015) [https://arxiv.org/abs/1512.04922](https://arxiv.org/abs/1512.04922)

[8] NIST/SEMATECH. e-Handbook of Statistical Methods, 7.4.7.3 Bonferroni's method (2012) [https://www.itl.nist.gov/div898/handbook/prc/section4/prc473.htm](https://www.itl.nist.gov/div898/handbook/prc/section4/prc473.htm)

[9] Mårten Schultzberg, Sebastian Ankargren, Mattias Frånberg. Risk-Aware Product Decisions in A/B Tests with Multiple Metrics. Spotify Engineering (2024) [https://engineering.atspotify.com/2024/03/risk-aware-product-decisions-in-a-b-tests-with-multiple-metrics](https://engineering.atspotify.com/2024/03/risk-aware-product-decisions-in-a-b-tests-with-multiple-metrics)

[10] Spinnaker. How canary judgment works (documentation, accessed 2026) [https://spinnaker.io/docs/guides/user/canary/judge/](https://spinnaker.io/docs/guides/user/canary/judge/)

[11] Spinnaker Kayenta. NetflixACAJudge.scala (source code, commit 5310ab7) [https://github.com/spinnaker/kayenta/blob/5310ab7da1fe42d96b5597f79d0bcd93e21c8f24/kayenta-judge/src/main/scala/com/netflix/kayenta/judge/NetflixACAJudge.scala](https://github.com/spinnaker/kayenta/blob/5310ab7da1fe42d96b5597f79d0bcd93e21c8f24/kayenta-judge/src/main/scala/com/netflix/kayenta/judge/NetflixACAJudge.scala)

[12] Spinnaker Kayenta. MannWhitneyClassifier.scala (source code, commit 5310ab7) [https://github.com/spinnaker/kayenta/blob/5310ab7da1fe42d96b5597f79d0bcd93e21c8f24/kayenta-judge/src/main/scala/com/netflix/kayenta/judge/classifiers/metric/MannWhitneyClassifier.scala](https://github.com/spinnaker/kayenta/blob/5310ab7da1fe42d96b5597f79d0bcd93e21c8f24/kayenta-judge/src/main/scala/com/netflix/kayenta/judge/classifiers/metric/MannWhitneyClassifier.scala)

[13] Spinnaker. Add a canary stage to a pipeline (documentation, accessed 2026) [https://spinnaker.io/docs/guides/user/canary/stage/](https://spinnaker.io/docs/guides/user/canary/stage/)

[14] Spinnaker. Best practices for configuring canary (documentation, accessed 2026) [https://spinnaker.io/docs/guides/user/canary/best-practices/](https://spinnaker.io/docs/guides/user/canary/best-practices/)

[15] Google Cloud. Introducing Kayenta: An open automated canary analysis tool from Google and Netflix (2018) [https://cloud.google.com/blog/products/gcp/introducing-kayenta-an-open-automated-canary-analysis-tool-from-google-and-netflix](https://cloud.google.com/blog/products/gcp/introducing-kayenta-an-open-automated-canary-analysis-tool-from-google-and-netflix)

[16] Evan Miller. How Not To Run an A/B Test (2010) [https://www.evanmiller.org/how-not-to-run-an-ab-test.html](https://www.evanmiller.org/how-not-to-run-an-ab-test.html)

[17] Michael Lindon, Alan Malek. Anytime-Valid Inference for Multinomial Count Data. arXiv:2011.03567 (2020) [https://arxiv.org/abs/2011.03567](https://arxiv.org/abs/2011.03567)

[18] Mårten Schultzberg, Sebastian Ankargren. Choosing a Sequential Testing Framework: Comparisons and Discussions. Spotify Engineering (2023) [https://engineering.atspotify.com/2023/03/choosing-sequential-testing-framework-comparisons-and-discussions](https://engineering.atspotify.com/2023/03/choosing-sequential-testing-framework-comparisons-and-discussions)

[19] Wikipedia. Sequential probability ratio test (accessed 2026) [https://en.wikipedia.org/wiki/Sequential_probability_ratio_test](https://en.wikipedia.org/wiki/Sequential_probability_ratio_test)

[20] Yoav Benjamini, Yosef Hochberg. Controlling the False Discovery Rate: A Practical and Powerful Approach to Multiple Testing. JRSS Series B 57(1):289-300 (1995) [https://academic.oup.com/jrsssb/article/57/1/289/7035855](https://academic.oup.com/jrsssb/article/57/1/289/7035855)

[21] H. B. Mann, D. R. Whitney. On a Test of Whether one of Two Random Variables is Stochastically Larger than the Other. The Annals of Mathematical Statistics 18(1):50-60 (1947) [https://doi.org/10.1214/aoms/1177730491](https://doi.org/10.1214/aoms/1177730491)

[22] Wikipedia. Mann-Whitney U test (accessed 2026) [https://en.wikipedia.org/wiki/Mann%E2%80%93Whitney_U_test](https://en.wikipedia.org/wiki/Mann%E2%80%93Whitney_U_test)

[23] Google Cloud. Google Compute Engine Incident #16007 (2016) [https://status.cloud.google.com/incident/compute/16007](https://status.cloud.google.com/incident/compute/16007)

[24] Chunqiang Tang, Thawan Kooburat, Pradeep Venkatachalam, Akshay Chander, Zhe Wen, Aravind Narayanan, Patrick Dowell, Robert Karl. Holistic Configuration Management at Facebook. SOSP (2015) [https://sigops.org/s/conferences/sosp/2015/current/2015-Monterey/printable/008-tang.pdf](https://sigops.org/s/conferences/sosp/2015/current/2015-Monterey/printable/008-tang.pdf)

[25] GitHub. GitHub Availability Report: August 2025 (2025) [https://github.blog/news-insights/company-news/github-availability-report-august-2025/](https://github.blog/news-insights/company-news/github-availability-report-august-2025/)

---

上一篇：[CTL-14｜变更控制｜渐进发布控制器：Argo Rollouts 与 Flagger 分析阶段、自动回滚判据与回滚本身的风险](./14-progressive-delivery-controllers.md) · [目录](./README.md) · 下一篇：[CTL-16｜变更控制｜功能开关与熔断开关：评估一致性、开关依赖、过期开关清理与开关系统自身故障](./16-feature-flags-kill-switch.md)
