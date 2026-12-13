# CTL-02｜控制论底座｜排队论给控制器的约束：利特尔定律、利用率拐点、尾延迟放大与滞后信号

> **一句话**：限流、弃载、扩缩这些控制器管的几乎都是排队系统，排队论给它们定了三条约束：在途请求数等于到达率乘时延，所以并发数是比 CPU 更早露头的过载信号；时延对利用率的增益随工作点变化上百倍，目标利用率要按服务台数、突发度和扇出宽度倒推；控制器读到的分位数和利用率都是窗口里的旧数据，信号滞后的这段时间里，队列按到达率与处理能力之差线性增长。
>
> 🎯 **这篇文档解决什么问题**：线上有四个反直觉现象。后端变慢时 CPU 利用率反而下降，按 CPU 扩缩的控制器先做了缩容；同一个按时延扩容、不设扩容速率上限的控制器，低负载时动作温和，高负载时一步扩到所需实例数的近 3 倍；每个叶子服务的 p99 都达标，扇出 100 路的聚合层 p99 却超标；5 分钟平均 CPU 从未超过 80%，请求却在排队。
>
> 使用方式：第 1 章讲利特尔定律和在途并发；第 2 章讲利用率拐点和目标利用率怎么定；第 3 章讲尾延迟和扇出；第 4 章讲控制器看到的信号有多旧、多不准，以及可以换成哪些信号；第 5 章读两起公开事故和一个示意场景。值班排障可直接翻到第 6 章。文中公开资料核对于 2026 年 12 月。

## 导读 · 先给结论

- **在途并发是积分出来的信号，最先变化**：利特尔定律 $`L = \lambda W`$ 不依赖排队纪律，也不要求到达过程平稳[[1]](https://people.cs.umass.edu/~emery/classes/cmpsci691st/readings/OS/Littles-Law-50-Years-Later.pdf)。到达率不变、时延从 50 ms 升到 200 ms，在途请求就从 50 涨到 200。Slack 2021 年 1 月 4 日的事故里，Web 层线程在等网络，CPU 利用率下降先触发了自动缩容，随后线程利用率升高又触发扩容，7:01 到 7:15（PST）之间尝试加 1,200 台服务器[[2]](https://slack.engineering/slacks-outage-on-january-4th-2021/)。
- **时延对利用率的增益随工作点变 100 倍**：M/M/1 的逗留时间服从参数为 $`\mu(1-\rho)`$ 的指数分布[[3]](https://www.win.tue.nl/~iadan/queueing.pdf)。服务时间 10 ms 时，利用率每升 1 个百分点，按导数近似，平均时延在 50% 处增加 0.4 ms，在 95% 处增加 40 ms。按时延做比例扩缩，在 90% 利用率处给出的副本倍数是实际需要的 2.78 倍。同样要求平均排队等待不超过半个服务时间，单服务台只能跑到 33.3%，64 个服务台能跑到 97.6%。
- **扇出把叶子的尾部乘到根上**：单台服务器 1% 的请求慢到 1 s，扇出 100 路后 63% 的用户请求超过 1 s；Google 一个真实服务里，单个叶子请求的 p99 是 10 ms，等全部叶子返回的 p99 是 140 ms[[4]](https://www.barroso.org/publications/TheTailAtScale.pdf)。示意模型里，根节点 p99 守 200 ms，扇出 1 路时叶子利用率可到 77.0%，扇出 100 路只能到 54.0%。
- **控制器看到的是旧数据**：Prometheus 的抓取间隔和规则评估间隔默认都是 1 分钟[[5]](https://prometheus.io/docs/prometheus/latest/configuration/configuration/)。按 15 s 抓取、`rate[1m]`、15 s 评估、`for: 1m` 粗估，从过载开始到告警触发约 120 s；过载 20% 时信号每晚 60 s，新到请求就多排队 12 s。分位数本身也有误差：Prometheus 文档的例子里，经典直方图把实际约 220 ms 的 p95 估成 295 ms[[6]](https://prometheus.io/docs/practices/histograms/)。
- **排队时延与在途并发比 CPU 均值更早看到过载**：CoDel 用一个窗口内的最小排队时延区分好队列和坏队列，目标 5 ms、窗口 100 ms[[7]](https://www.rfc-editor.org/rfc/rfc8289)；USE 方法记录过一个案例，5 分钟平均 CPU 从未超过 80%，实际上 CPU 每次几秒地打满[[8]](https://www.brendangregg.com/usemethod.html)。CPU 消耗适合做容量规划这类慢环的信号[[9]](https://sre.google/sre-book/handling-overload/)，过载保护这类快环换成排队时延或在途并发更合适。

本篇在全书四个维度里的位置：信号与时延是主线，排队论回答控制器该读哪个量、这个量比真实状态晚多少；增益与稳定对应利用率拐点，被控对象的增益随工作点变化，按低负载整定的控制器到了高负载就会过冲，振荡本身放在 [CTL-04](./04-oscillation-stability.md)；执行与爆炸半径对应扩缩和弃载的幅度怎么从排队模型反推；护栏与回退对应有界队列和并发上限。回路要素的一般定义见 [CTL-01](./01-feedback-loop-anatomy.md)，排队失控后被维持效应锁住的情形见 [CTL-03](./03-metastable-failures.md)。容量目标和压测方法论已在 SRE-RunBook 的 [SRE-10](https://zyaochen.github.io/sre-runbook/10-capacity-overload/) 讲过，这里只讲排队论怎样约束控制器的信号选择和目标设定。

![控制器隔着几种滞后不同的信号看同一个队列](assets/02-queueing-for-controllers/fig-01.svg)

| 章节 | 回答的线上问题 | 核心机制 | 首选工具 |
|---|---|---|---|
| 第 1 章 · 利特尔定律 | 为什么后端一慢，线程和连接就先满 | $`L = \lambda W`$，在途并发是积分器 | 在途请求 gauge、PromQL 三量对一次 |
| 第 2 章 · 利用率拐点 | 目标利用率定多少，为什么比例扩缩会过冲 | M/M/1 增益、M/M/c 池化、突发度 | `calc/02.py` 的 Erlang C 与 Kingman 算例 |
| 第 3 章 · 尾延迟与扇出 | 叶子都达标，聚合层为什么超标 | 分位数领先、$`1-(1-p)^N`$、对冲请求 | 根节点与叶子的分位数对照 |
| 第 4 章 · 滞后信号 | 控制器看到的数据有多旧、多不准 | 窗口滞后、样本数与分桶误差、CPU 盲区 | 排队时延、PSI、`cpu.stat` |
| 第 5 章 · 公开事故 | 信号选错在真实系统里长什么样 | 反向的扩缩信号、被路由拆散的队列 | 官方复盘原文 |
| 第 6 章 · Runbook | 值班时怎么判断信号是否可信 | 12 条检查项 | 命令与阈值 |

## 第 1 章 · 利特尔定律：在途请求数是过载最早露头的地方

到达率不变时，时延每涨一倍，系统里的请求就多一倍。这个关系不依赖分布，也不依赖排队纪律，是控制器能直接用的最可靠的一条排队论结论。

### 1.1 L = λW 成立的条件比通常以为的宽

Little 在 1961 年给出了 $`L = \lambda W`$ 的证明，50 年后他在 Operations Research 上的回顾把三个量讲得很清楚[[1]](https://people.cs.umass.edu/~emery/classes/cmpsci691st/readings/OS/Littles-Law-50-Years-Later.pdf)：$`L`$ 是系统中平均项目数，按时间平均；$`\lambda`$ 是平均到达率；$`W`$ 是每个项目在系统中的平均停留时间，按项目平均。对一条已经发生的样本路径，在有限区间 $`[0, T]`$ 上这个等式是确定且精确的，区间两端系统非空也成立；它不要求到达过程平稳，超市一天里客流先低后高再回落也没关系；它与排队纪律无关，FIFO、LIFO、随机、按优先级都一样。

Little 的说法是，这让我们处在测量的位置上，而不是预测的位置上[[1]](https://people.cs.umass.edu/~emery/classes/cmpsci691st/readings/OS/Littles-Law-50-Years-Later.pdf)。对控制器设计，这一点正好够用：三个量里量到任意两个，第三个就确定了；三个都量到时，它们之间对不上，说明至少有一个信号量错了（1.4 节）。

有一处口径要留意。回顾论文里有限区间版本的 $`W`$ 是项目在区间内停留时间的平均，监控系统里的时延直方图记录的却是已完成请求的完整时延。$`W`$ 远小于统计窗口时，两者的差别可以忽略；长轮询、流式响应、几十秒的慢查询这类 $`W`$ 接近窗口长度的请求，按直方图算出的 $`\lambda W`$ 和实测在途数会有边界误差。

### 1.2 并发是积分器：同样的流量，时延翻 4 倍，在途翻 4 倍

一组示意数字：一个服务组以 1,000 req/s 接收请求，平均时延 50 ms 时在途请求是 50 个；下游变慢、时延升到 200 ms，到达率不变，在途请求就是 200 个。从控制的角度看，在途数是到达与离开之差的积分，下游一变慢，离开速率先降，在途数立刻开始累积，不需要等任何聚合窗口。

SRE Book 把这一点列在 CPU 资源耗尽的连锁反应里：请求处理得更慢，同时处理的请求就更多，几乎所有资源都受影响，包括内存、活跃线程数（每请求一线程的模型）、文件描述符和后端资源[[10]](https://sre.google/sre-book/addressing-cascading-failures/)。Google 任务级过载保护里最通用的信号也是这一类：统计进程里正在运行或就绪等待处理器的线程数，按指数衰减平滑，超过任务可用的处理器数就开始拒绝请求，他们称为 executor load average[[9]](https://sre.google/sre-book/handling-overload/)。

在途数与 CPU 利用率可能朝相反方向走。设每实例 200 req/s，每个请求消耗 5 ms CPU，其余时间都在等后端，线程池 32：

![请求时延翻 4 倍，忙线程需求从 10 涨到 40，越过 32 的线程池](assets/02-queueing-for-controllers/fig-02.svg)

时延 50、100、150、200 ms 时，按 $`L = \lambda W`$ 需要的忙线程数是 10、20、30、40；前三档 CPU 用量都是 $`200 \times 5\text{ ms} = 1.00`$ 核。到 200 ms 时线程需求超过 32，吞吐被压到 $`32 / 0.2 = 160`$ req/s，CPU 用量随之降到 0.80 核，下降 20%。这时 CPU 告诉控制器负载变轻了，线程池告诉控制器已经饱和，两个信号给出相反的方向。第 5.1 节的 Slack 事故就是这个结构。

反方向的盲区同样存在。SRE Book 在负载均衡一章里指出，活跃请求数未必是后端处理能力的好代理，因为很多请求的时间花在等网络响应上，并不消耗本地资源；按最少活跃请求分发的策略在实践中让最忙的任务比最闲的任务多用一倍 CPU，改为由后端在响应里回报 CPU 利用率、按加权轮询分发之后，负载差距大幅缩小[[11]](https://sre.google/sre-book/load-balancing-datacenter/)。在途数的含义是某处在变慢，它说不清是本实例算不过来，还是下游在拖。分工上，在途数适合驱动保护动作（拒绝、限并发），CPU 适合驱动容量动作（扩缩、分发权重）。

开放系统与封闭系统的区别也落在这里。互联网流量是开放系统，客户端不会因为服务端变慢就少发，$`\lambda`$ 不变，$`L`$ 随 $`W`$ 上涨；固定连接数的压测工具是封闭系统，每个连接收到响应才发下一个，$`L`$ 被连接数钉住，变慢的是 $`\lambda`$。Harchol-Balter 教材第 1 章的例子是：一个固定 6 个作业循环的封闭系统里，把两台服务器中的一台换成两倍速，平均响应时间和吞吐几乎不变；同样的改动放进开放系统，效果显著[[12]](https://www.cs.cmu.edu/~harchol/PerformanceModeling/chpt1.pdf)。用封闭式压测整定的控制器，上线后面对的是开放式负载，它在压测里从没见过在途数无界增长的样子。

### 1.3 用利特尔定律换算控制目标

传统做法是压测出服务倒下时的 RPS，取一个比例（比如 75%）作为限流阈值，用令牌桶执行。Netflix concurrency-limits 的说明指出，在自动扩缩的大型分布式系统里，这个值很快过时，服务在无法优雅弃载时会直接失去响应；他们改为按并发数思考，用排队论确定在队列开始积累、时延上升之前服务能处理多少并发请求，关系就是 Limit = Average RPS × Average Latency[[13]](https://github.com/Netflix/concurrency-limits)。

按目标换算：希望一个实例组承载 1,000 req/s、平均时延 80 ms，并发上限就是 80。并发上限比 RPS 上限稳健的原因在利特尔定律本身：请求变贵（时延变长）时，同样的并发上限自动对应更低的吞吐，限流阈值不需要随请求组合变化而重新压测。SRE Book 也提醒，QPS 和请求的静态特征往往是资源消耗的糟糕代理，不同请求的成本可以差很多[[9]](https://sre.google/sre-book/handling-overload/)。

并发上限本身怎么自适应是 [CTL-05](./05-adaptive-concurrency.md) 的内容，这里只看它依赖的排队论估计。Netflix 的 Vegas 实现把瓶颈队列长度估为 $`L \cdot (1 - \text{minRTT}/\text{sampleRTT})`$[[13]](https://github.com/Netflix/concurrency-limits)：并发上限 80、最小 RTT 50 ms、当前采样 RTT 80 ms 时，估计有 30 个请求在排队。这是利特尔定律的变形，排队部分的时延乘以吞吐等于排队部分的请求数。

队列上限也可以用同一条定律核对。处理速率 $`\mu`$、队列上限 $`B`$ 时，排满的队列最多让新请求等 $`B/\mu`$；[CTL-03](./03-metastable-failures.md) 的设计约束 $`B \le \mu \tau`$ 就是让这个等待不超过客户端超时。SRE Book 的经验值是流量平稳的系统队列长度不超过线程池的 50%[[10]](https://sre.google/sre-book/addressing-cascading-failures/)。

### 1.4 用利特尔定律给监控对一次数

三个量通常来自三个独立的埋点：在途请求 gauge 给 $`L`$，请求计数器的速率给 $`\lambda`$，时延直方图的 `sum / count` 给 $`W`$。把它们代进等式：

$$\text{偏差} = \frac{L_{\text{gauge}}}{\lambda \cdot W} - 1$$

偏差持续超过 20%（阈值为建议值），至少有一个信号的口径和另外两个不一致。常见原因有：在途 gauge 在客户端埋点、计数器在服务端埋点，重试被计了两次；超时和取消的请求没有进时延直方图，$`W`$ 被低估；直方图只记录处理时间，不含进入工作线程之前的排队；1.1 节的长请求边界误差。第 5.2 节 Heroku 的事故里，客户用来决定扩容的排队深度和排队时间指标在两年里逐渐失去意义，就是这类口径漂移，只是当时没人做这次核对。

## 第 2 章 · 利用率拐点：被控对象的增益随工作点变化 100 倍

同一个控制动作，在利用率 50% 时几乎看不出效果，在 95% 时会让时延剧烈变化。控制器面对的是一个增益随工作点变化的非线性对象，这一章给出它的形状，并从它倒推目标利用率。

### 2.1 M/M/1 的平均时延与分位数

Adan 和 Resing 的排队论讲义推导了 M/M/1 的逗留时间分布：它是参数为 $`\mu(1-\rho)`$ 的指数分布[[3]](https://www.win.tue.nl/~iadan/queueing.pdf)。于是平均逗留时间和任意分位数都有闭式：

$$R = \frac{S}{1-\rho}, \qquad t_q = -\ln(1-q)\cdot\frac{S}{1-\rho}$$

$`S = 1/\mu`$ 是服务时间。p99 恰好是均值的 $`\ln 100 = 4.605`$ 倍。取 $`S = 10`$ ms：

| 利用率 ρ | 平均时延 R | p99 时延 | ρ 每升 1 个百分点 R 增加（导数近似 dR/dρ × 1%） |
|---|---|---|---|
| 50% | 20.0 ms | 92.1 ms | 0.4 ms |
| 70% | 33.3 ms | 153.5 ms | 1.11 ms |
| 80% | 50.0 ms | 230.3 ms | 2.5 ms |
| 90% | 100.0 ms | 460.5 ms | 10 ms |
| 95% | 200.0 ms | 921.0 ms | 40 ms |
| 99% | 1,000.0 ms | 4,605.2 ms | 1,000 ms |

讲义里的表 4.1 用服务时间为 1 的单位给出同一组关系：利用率 0.9 时平均等待 9，等待超过 10 的概率 0.33；利用率 0.95 时平均等待 19[[3]](https://www.win.tue.nl/~iadan/queueing.pdf)。Brooker 用系统中平均项目数 $`\rho/(1-\rho)`$ 说明同一件事：利用率 0.5 时是 1，0.99 时是 99[[14]](https://brooker.co.za/blog/2021/08/05/utilization.html)。

### 2.2 增益：同样一步动作，效果差 100 倍

控制器关心的是导数。平均时延对利用率的导数是

$$\frac{dR}{d\rho} = \frac{S}{(1-\rho)^2}$$

它就是被控对象在当前工作点的增益：

![利用率每升 1 个百分点，95% 处的时延增量是 50% 处的 100 倍](assets/02-queueing-for-controllers/fig-03.svg)

50% 处每个百分点 0.4 ms，95% 处 40 ms，相差 100 倍。一个以时延为输入、按固定比例调整副本数或并发上限的控制器，如果在 50% 附近整定得平稳，到 95% 附近回路增益就放大了 100 倍，容易过冲甚至振荡；反过来在 95% 附近整定得平稳，到低负载时就迟钝。[CTL-04](./04-oscillation-stability.md) 讲增益与振荡的一般关系，这里只给出增益随工作点变化的幅度。

两种常见的处理办法。一是换一个与控制量近似线性的信号：利用率与副本数成反比，比时延更适合做比例控制的输入；在途并发 $`L = \lambda R`$ 只在时延基本不随负载变化的低利用率区间才与到达率近似成正比，M/M/1 里它等于 $`\rho/(1-\rho)`$，接近饱和时和时延一样陡。二是把时延先换算成利用率估计再控制，M/M/1 下 $`\hat\rho = 1 - S/R`$，$`S`$ 取低负载时的时延基线；换算依赖模型，偏离指数分布越远，估计越粗，但它至少把非线性从回路里拿掉了一大半。

### 2.3 比例扩缩器碰上非线性对象

Kubernetes HPA 的核心公式是 $`\text{desiredReplicas} = \lceil \text{currentReplicas} \times \text{currentMetricValue} / \text{desiredMetricValue} \rceil`$，比值在 1.0 附近 0.1 的容差内就跳过动作，控制循环默认每 15 s 运行一次；CPU 这类资源指标的利用率按容器 request 的百分比计算[[15]](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/)。这个公式隐含一个假设：指标与副本数成反比。负载不变时，每实例 CPU 利用率与副本数确实近似成反比，所以按 CPU 扩缩一步就能到位。时延不满足这个假设。

用 M/M/1 算一组：目标是平均时延等于 $`2S`$（对应 $`\rho = 50\%`$），当前利用率不同：

| 当前 ρ | 当前 R/S | 比例公式给出的副本倍数 | 实际需要的倍数 | 比例倍数 ÷ 实际倍数 |
|---|---|---|---|---|
| 60% | 2.5 | 1.25 | 1.20 | 1.04 倍 |
| 80% | 5.0 | 2.50 | 1.60 | 1.56 倍 |
| 90% | 10.0 | 5.00 | 1.80 | 2.78 倍 |
| 95% | 20.0 | 10.00 | 1.90 | 5.26 倍 |

越接近饱和，比例公式多扩得越多。原因是时延在拐点附近对利用率的增益远大于 1，公式把时延的倍数当成了负载的倍数。第 5.3 节把这一步之后的几轮迭代算完。

还有一点常被忽略：利用率目标不等于时延目标。Harchol-Balter 教材的第一个设计例子是，到达率翻倍时，把 CPU 速度也翻倍，平均响应时间一般会减半[[12]](https://www.cs.cmu.edu/~harchol/PerformanceModeling/chpt1.pdf)；按 $`R = S/(1-\rho)`$，$`\rho`$ 不变、$`S`$ 减半，$`R`$ 也减半。换了更快的机型或者做了性能优化，同样的利用率目标对应更低的时延；反过来，请求组合变重时 $`S`$ 变大，同一个利用率目标就守不住原来的时延。目标利用率是时延目标经由 $`S`$ 换算出来的，$`S`$ 变了要重新换算。

### 2.4 目标利用率按服务台数倒推

很多控制器的目标利用率是一个经验数，例如 70%。排队论给出的答案是：这个数随服务台数变化。M/M/c 里，一个请求需要等待的概率（延迟概率，Erlang C）和平均等待时间是[[3]](https://www.win.tue.nl/~iadan/queueing.pdf)：

$$\Pi_W = \frac{(c\rho)^c}{c!}\left[(1-\rho)\sum_{n=0}^{c-1}\frac{(c\rho)^n}{n!} + \frac{(c\rho)^c}{c!}\right]^{-1}, \qquad E(W) = \Pi_W \cdot \frac{1}{1-\rho}\cdot\frac{S}{c}$$

讲义的表 5.1 固定 $`\rho = 0.9`$、服务时间为 1：$`c = 1`$ 时延迟概率 0.90、平均等待 9.00；$`c = 2`$ 时 0.85 和 4.26；$`c = 5`$ 时 0.76 和 1.53；$`c = 10`$ 时 0.67 和 0.67；$`c = 20`$ 时 0.55 和 0.28。延迟概率下降得慢，平均等待下降得比 $`1/c`$ 还快一点。表 5.2 换一个角度：让平均空闲服务台数固定为 0.1 个，$`c = 1, 2, 5, 10`$ 对应的利用率是 0.90、0.95、0.98、0.99，平均等待都在 9 左右（9.00、9.26、9.50、9.64）[[3]](https://www.win.tue.nl/~iadan/queueing.pdf)。等待主要由空闲服务台的绝对数量决定，服务台越多，同样的空闲数在比例上越小。`calc/02.py` 复算了这两张表。

反过来求目标利用率。要求平均等待不超过服务时间的一半：

![同样的等待目标，64 个服务台能跑到 97.6%，单服务台只到 33.3%](assets/02-queueing-for-controllers/fig-04.svg)

$`c = 1`$ 时最高 33.3%，$`c = 8`$ 时 85.4%，$`c = 64`$ 时 97.6%。这里的服务台是共享同一个队列的处理单元，可以是一个进程里的工作线程、一个连接池的连接，也可以是一组共享全局队列的实例。负载均衡器随机分发到各实例、每个实例自己排队时，$`c`$ 是单实例内的 worker 数，和实例总数无关。第 5.2 节 Heroku 的事故就是 $`c`$ 在不知不觉中从全部 dyno 退化成了 1。

对控制器的含义：扩缩目标、并发上限、弃载阈值里的利用率目标，要按「单个队列背后有几个服务台」来定。单线程事件循环、单分区消费者、带全局锁的服务，都更接近 $`c = 1`$，70% 的目标对它们来说已经在拐点右侧。

### 2.5 突发度把拐点往左推

M/M/1 假设到达是泊松过程、服务时间是指数分布。真实系统的到达更突发，服务时间的方差也更大。M/G/1 的 Pollaczek-Khinchin 平均值公式给出服务时间方差的影响[[3]](https://www.win.tue.nl/~iadan/queueing.pdf)：

$$E(W) = \frac{\rho\,E(R_{\text{res}})}{1-\rho}, \qquad E(R_{\text{res}}) = \frac{1}{2}(c_B^2 + 1)\,E(B)$$

$`c_B^2`$ 是服务时间的平方变异系数，$`E(B)`$ 是平均服务时间，$`E(R_{\text{res}})`$ 是剩余服务时间的均值。平均等待只依赖服务时间的前两阶矩。到达也不是泊松时，Kingman 1961 年给出的 G/G/1 近似把到达的变异系数 $`c_a`$ 也放进来[[16]](https://en.wikipedia.org/wiki/Kingman%27s_formula)：

$$E(W_q) \approx \frac{\rho}{1-\rho}\cdot\frac{c_a^2 + c_s^2}{2}\cdot S$$

这个近似在接近饱和时相当准确，$`c_a = 1`$ 时与上面的 P-K 公式一致。要求平均排队等待不超过一个服务时间，可以直接解出 $`\rho \le 2/(2 + c_a^2 + c_s^2)`$：

| 到达与服务的变异 | $`c_a^2 + c_s^2`$ | 最高利用率 |
|---|---|---|
| 泊松到达、固定服务时间（M/D/1） | 1 | 66.7% |
| 泊松到达、指数服务时间（M/M/1） | 2 | 50.0% |
| 突发到达或长尾服务 | 4 | 33.3% |
| 更强的突发 | 10 | 16.7% |

《The Tail at Scale》列举的时延波动来源里有共享资源争用、后台守护进程、维护任务、垃圾回收，以及中间服务器和交换机里的多层排队，后者会把波动进一步放大[[4]](https://www.barroso.org/publications/TheTailAtScale.pdf)。这些都在抬高 $`c_a^2 + c_s^2`$。用平滑的合成负载压测得到的拐点，比生产环境的拐点偏右。

## 第 3 章 · 尾延迟放大：分位数先拐弯，扇出再乘一次

高分位数比均值更早越过目标，扇出又把单个叶子的尾部放大到用户请求上。按叶子的 p99 定目标、在叶子上做闭环，守不住根节点的 p99。

### 3.1 分位数是领先指标，也更陡

Brooker 观察到一个常见现象：做完性能优化，p50 和高分位数都明显改善，过一段时间高分位数又爬回去，代码并没有变慢。原因是优化提高了 $`\mu`$、压低了 $`\rho`$，随后业务增长（$`\lambda`$ 变大）或者缩容兑现节省（$`\mu`$ 变小）又把 $`\rho`$ 推回原处。他的结论是：高分位数时延不适合衡量效率，却是即将过载的好的领先指标[[14]](https://brooker.co.za/blog/2021/08/05/utilization.html)。

M/M/1 里 p99 是均值的 4.605 倍，所以 p99 对利用率的增益也是均值的 4.605 倍：90% 处按导数近似，利用率每升 1 个百分点，p99 增加约 46 ms。拿同一个 200 ms 目标去比，均值要到 $`\rho = 95\%`$ 才越线，p99 在 $`\rho = 77.0\%`$ 就越线了。以 p99 为输入的控制器动作更早，代价是它的输入更陡、噪声更大（4.3 节）。

### 3.2 扇出：1 − (1 − p)^N

一个请求扇出到 $`N`$ 个叶子、等所有叶子返回，只要有一个叶子慢，整个请求就慢。Dean 和 Barroso 的例子：每台服务器通常 10 ms 响应，但 p99 是 1 s；一个用户请求只打到一台时，100 个里有 1 个慢；需要并行收集 100 台的响应时，63% 的用户请求超过 1 s。即使单台只有万分之一的请求超过 1 s，2,000 台的扇出也会让将近五分之一的用户请求超过 1 s[[4]](https://www.barroso.org/publications/TheTailAtScale.pdf)。按 $`1-(1-p)^N`$ 复算分别是 63.4% 和 18.1%。

他们给出了一个 Google 真实服务的测量（表 1），根节点经中间层把请求分发到大量叶子[[4]](https://www.barroso.org/publications/TheTailAtScale.pdf)：

| 在根节点测量 | p50 | p95 | p99 |
|---|---|---|---|
| 任意一个叶子请求完成 | 1 ms | 5 ms | 10 ms |
| 95% 的叶子请求完成 | 12 ms | 32 ms | 70 ms |
| 全部叶子请求完成 | 40 ms | 87 ms | 140 ms |

单个叶子的 p99 是 10 ms，全部完成的 p99 是 140 ms；等最慢的 5% 叶子占了总 p99 的一半。

### 3.3 扇出给叶子控制器定的目标

根节点要守 p99，叶子需要守的分位数是 $`0.99^{1/N}`$（假设各叶子独立）：扇出 10 路要守 99.8995%，100 路要守 99.99%，1,000 路要守 99.999%。把每个叶子建模为 $`S = 10`$ ms 的 M/M/1，根节点 p99 就是 $`N`$ 个独立指数变量最大值的 p99：

$$t_{99}^{\text{root}} = -\ln\!\left(1 - 0.99^{1/N}\right)\cdot\frac{S}{1-\rho}$$

![扇出 100 路时，p99 守 200 ms 要把利用率从 77.0% 降到 54.0%](assets/02-queueing-for-controllers/fig-05.svg)

叶子利用率 50% 时，扇出 1、10、100 路的根节点 p99 分别是 92、138、184 ms；60% 时是 115、173、230 ms。叶子利用率从 30% 升到 80%，扇出 1 路的根节点 p99 从 66 ms 升到 230 ms，扇出 100 路从 132 ms 升到 460 ms。根节点 p99 守 200 ms，叶子利用率的上限从 77.0%（1 路）降到 65.5%（10 路）、54.0%（100 路）。

这个模型假设各叶子的时延相互独立。实际上叶子之间可能相关：共享交换机的排队让它们一起变慢，模型就低估了根节点的尾部；后台任务的慢窗口如果互相重叠，情况也可能比随机分布好。《The Tail at Scale》提到，对大扇出服务，有时把后台活动在多台机器上同步到一个短时间窗口里做，慢叶子就只影响这一小段时间里的请求[[4]](https://www.barroso.org/publications/TheTailAtScale.pdf)。

对控制器的含义有两条。叶子上的扩缩或限流控制器，如果用根节点的 p99 目标去约束叶子自己的 p99，几乎一定守不住；它的设定点要么换成更高的分位数，要么换成按扇出宽度倒推的更低利用率。更直接的做法是让控制器读根节点的分位数，叶子只负责上报。

### 3.4 控制动作也能削尾：对冲请求与浅队列

《The Tail at Scale》里的对冲请求（hedged request）是一种削尾的控制动作：同一个请求先发给一个副本，等一段时间没返回再发给另一个，取先到的结果。在一个从 100 台 BigTable 服务器读 1,000 个键的基准里，10 ms 后发对冲请求，把读完全部值的 p99.9 从 1,800 ms 降到 74 ms，只多发了 2% 的请求[[4]](https://www.barroso.org/publications/TheTailAtScale.pdf)。等到 95 分位的预期时延再发对冲，可以给额外工作设上限，代价是收益也只覆盖一小部分请求。

对冲请求是一个会增加负载的执行器。它在叶子偶发变慢时有效，在整体过载时只会把负载放大，作用和重试相同；原文建议把对冲请求标为比主请求更低的优先级[[4]](https://www.barroso.org/publications/TheTailAtScale.pdf)，过载信号出现时也可以直接关掉对冲。重试放大的算术见 [CTL-07](./07-retry-budget-deadline.md)。

同一篇文章还有一条对控制器很有用的建议：保持低层队列短，这样高层策略能更快生效。Google 集群文件系统的存储服务器只在操作系统的磁盘队列里保留很少的未完成操作，自己维护待处理磁盘请求的优先级队列，交互请求可以排到批处理请求前面[[4]](https://www.barroso.org/publications/TheTailAtScale.pdf)。用控制的话说，低层深队列是执行器上的一段纯时延：控制器调整的优先级，要等前面积压的请求排完才能体现出来。文中还引用了 Mitzenmacher 的结论，让客户端在入队时按队列长度从两台服务器里选一台，负载均衡效果比均匀随机好得多[[4]](https://www.barroso.org/publications/TheTailAtScale.pdf)。

## 第 4 章 · 滞后信号：控制器看到的是几十秒前、带误差的系统

控制器读到的每个数都是某个窗口里的统计量，窗口带来时延，统计带来误差。滞后期间，被控对象并不等控制器。

### 4.1 一条指标从发生到被读到

以 Prometheus 体系为例，一条时延或利用率信号要经过几段时延：

- 抓取：默认 `scrape_interval` 是 1 分钟[[5]](https://prometheus.io/docs/prometheus/latest/configuration/configuration/)，很多环境调到 15 s。
- 窗口：`rate()` 计算区间内的每秒平均增长率，并外推到区间两端[[17]](https://prometheus.io/docs/prometheus/latest/querying/functions/)。滑动平均跟随线性上升的信号时滞后半个窗口，`rate[1m]` 约 30 s。
- 规则评估：默认 `evaluation_interval` 也是 1 分钟[[5]](https://prometheus.io/docs/prometheus/latest/configuration/configuration/)。
- 持续条件：告警规则的 `for` 让 Prometheus 在第一次满足条件之后再等一段时间才算触发，期间告警处于 pending 状态[[18]](https://prometheus.io/docs/prometheus/latest/configuration/alerting_rules/)。
- 控制器周期：HPA 默认每 15 s 运行一次[[15]](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/)，加上它自己的稳定窗口。

粗略加总（一个抓取间隔 + 半个窗口 + 一个评估间隔 + `for`）：15 s 抓取、`rate[1m]`、15 s 评估、`for: 1m` 约 120 s；1 分钟抓取、`rate[5m]`、1 分钟评估、`for: 5m` 约 570 s。这是从过载开始到告警触发的时间，人工或自动处置还要再加。窗口和抓取的更多细节见 SRE-Observability 的 [OBS-09](https://zyaochen.github.io/sre-observability/09-promql-recording-burnrate/)。

### 4.2 滞后期间队列线性增长

到达率超过处理能力时，队列以 $`\lambda - \mu`$ 的速度增长。控制器在 $`D`$ 秒后才动作，这段时间积压 $`(\lambda-\mu)D`$ 个请求，新到的请求要多等积压除以 $`\mu`$：

$$\Delta W = \left(\frac{\lambda}{\mu} - 1\right) D$$

![过载 20% 时，信号每晚 60 秒，排队就多 12 秒](assets/02-queueing-for-controllers/fig-06.svg)

处理能力 1,000 req/s、到达 1,200 req/s 时：$`D = 1`$ s 积压 200 个、多等 0.2 s；$`D = 10`$ s 积压 2,000 个、多等 2 s；$`D = 60`$ s 积压 12,000 个、多等 12 s；$`D = 120`$ s 积压 24,000 个、多等 24 s。客户端超时只要短于 $`\Delta W`$，队列里的请求在被处理时就已经没人要了，系统进入 [CTL-03](./03-metastable-failures.md) 讲的无效工作状态，此时再降载也要按亚稳态的深度去降。

这给信号选择定了一个可算的上限：快环的检测时延 $`D`$ 要让 $`(\lambda/\mu - 1) D`$ 小于客户端超时，并留出余量。过载 20%、超时 1 s 时 $`D`$ 不能超过 5 s，抓取加窗口加评估的告警链路做不到，需要进程内直接读的信号（4.5 节）。

滞后还影响控制器的动作幅度。控制器按 $`D`$ 秒前的信号算出的动作，作用在已经积压了 $`D`$ 秒的系统上，按旧信号算的幅度偏小，于是追加动作；追加动作也要 $`D`$ 秒后才能看到效果，等看到时又已经过头。时延加增益就是振荡的来源，[CTL-04](./04-oscillation-stability.md) 讲怎样按时延选采样周期和增益。

### 4.3 分位数估计：样本数、分桶与协同遗漏

分位数信号有三类误差，都和排队无关，却直接决定控制器的输入质量。

第一类是样本数。估计 p99 时，窗口里只有 1% 的样本落在尾部。用不依赖分布的二项式置信区间算，95% 置信度下：100 个样本时只有下界，是排序后的第 97 个样本，上界超出了样本最大值（100 个样本全部低于真实 p99 的概率是 $`0.99^{100} = 36.6\%`$），最大的样本也可能低于真实 p99；1,000 个样本时真实 p99 落在第 983 到第 997 个样本之间；10,000 个样本时落在第 9,880 到第 9,920 个之间。按均值 100 ms 的指数分布（M/M/1，$`S = 10`$ ms，$`\rho = 90\%`$，真实 p99 为 460.5 ms）把秩换成时延，100 个样本时下界近似 323 ms、没有上界，1,000 和 10,000 个样本时近似对应 402–552 ms 和 441–482 ms。一个每秒 100 个请求的实例，用 10 s 窗口估 p99，区间约为真实值的 −13% 到 +20%；用 1 s 窗口，估计值基本由最大的几个样本决定。

第二类是分桶。Prometheus 文档的例子：SLO 是 95% 的请求在 300 ms 内完成，直方图分桶 `le` 为 0.1、0.2、0.3、0.45 s。请求时延集中在 220 ms 附近时，所有观测值和 p95 都落在 200–300 ms 这个桶里，线性插值估出 295 ms；一次路由变更给所有请求加 100 ms，时延尖峰移到 320 ms，经典直方图看到几乎所有观测都在 300–450 ms 的桶里，p95 估为 443 ms，而原生直方图在 297–324 ms 的桶里估出 323 ms[[6]](https://prometheus.io/docs/practices/histograms/)。`histogram_quantile` 在经典直方图的桶内假设均匀分布[[17]](https://prometheus.io/docs/prometheus/latest/querying/functions/)，误差上限是分位数所在桶的宽度[[6]](https://prometheus.io/docs/practices/histograms/)。对控制器，第一种情况下它以为距 300 ms 的设定点只差 5 ms，实际还有 80 ms 余量；第二种情况下它以为超了 143 ms，实际只超 20 ms，按误差算出的动作幅度会被放大数倍。同一页还说明，客户端预先算好的 summary 分位数不能跨实例聚合，取平均在统计上没有意义[[6]](https://prometheus.io/docs/practices/histograms/)。分桶误差的系统讲法见 [OBS-01](https://zyaochen.github.io/sre-observability/01-telemetry-math-histograms/)。

第三类是协同遗漏（coordinated omission），它影响的是整定控制器参数所用的压测数据。wrk2 的说明指出，很多压测工具从请求实际发出的时刻开始计时，每个连接收到响应后才发下一个，服务端变慢时压测工具也跟着少发，高时延时段几乎不被测量；wrk2 改为按恒定吞吐的计划发送时刻计时。它的示例里，一次约 1.4 s 的停顿让两种测法给出的 p99 相差 200 倍[[19]](https://github.com/giltene/wrk2)。这和 1.2 节的封闭系统是同一个问题：用封闭式压测量出的分位数整定出来的阈值，在开放式负载下偏松。

### 4.4 CPU 利用率作为控制信号的四个问题

CPU 利用率是最常用的扩缩信号，SRE Book 也说在多数情况下用 CPU 消耗做容量规划的信号效果不错，带垃圾回收的平台上内存压力会自然转化为 CPU 消耗[[9]](https://sre.google/sre-book/handling-overload/)。它的问题出在被拿去做快环。

一是均值掩盖突发。USE 方法把利用率定义为资源忙于服务的平均时间，把饱和定义为资源有排队、做不过来的程度。Gregg 记录的案例里，监控工具报告 5 分钟平均值，CPU 利用率从未超过 80%，实际上每次有几秒是 100%，造成了饱和和性能问题[[8]](https://www.brendangregg.com/usemethod.html)。

二是等待不耗 CPU。请求在等下游、等锁、等连接池时，在途数上升，CPU 不动甚至下降（1.2 节的示意与 5.1 节的 Slack 事故）。

三是配额节流。CFS 带宽控制按周期给 cgroup 分配配额，配额用完后线程被节流，直到下一个周期补充配额才能再运行，`cpu.cfs_period_us` 默认 100 ms[[20]](https://docs.kernel.org/scheduler/sched-bwc.html)。一个示意：配额 2 个 CPU（每 100 ms 周期 200 ms CPU 时间），一批突发到来时 8 个线程各要 50 ms CPU。8 个线程并行跑 25 ms 就用完了本周期配额，等 75 ms 到下一个周期再跑 25 ms，这批请求在 125 ms 时完成，比不节流多了 75 ms；按 1 s 窗口算，CPU 用量只是配额的 20%。cgroup v2 的 `cpu.stat` 在启用 CPU 控制器后报告 `nr_periods`、`nr_throttled`、`throttled_usec`[[21]](https://docs.kernel.org/admin-guide/cgroup-v2.html)，节流比例要从这里读，利用率曲线上看不到。机制细节见 SRE-System 的 [SYS-11](https://zyaochen.github.io/sre-system/11-cgroups-v2-psi/)。

四是分母不是物理资源。HPA 的 CPU 利用率是相对容器 request 的百分比[[15]](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/)，request 设得低时利用率可以远超 100%，设得高时 70% 的目标离物理饱和还很远；同一个目标值在不同服务上对应完全不同的排队状态。

### 4.5 更早的信号：排队时延、在途并发、PSI

CoDel 的设计把一个队列控制器拆成三部分：估计器（弄清现状）、设定点（想要什么）、控制回路（不一致时怎么调回去）[[7]](https://www.rfc-editor.org/rfc/rfc8289)。它对估计器的两个选择可以直接搬到服务端：

- 观测量用排队时延（sojourn time），不用队列长度。队列长度对何时观测很敏感，处理速率变化时同样的长度意味着不同的等待；排队时延直接对应用户感受到的时延，与处理速率无关。
- 统计量用窗口内的最小值，不用平均值。RFC 的例子是每个 RTT 内散开的突发：平均队列是突发大小的一半，平均排队时延是清空突发所需时间的一半，均值会显示一个其实不存在的持续队列；窗口内只要有一个请求排队时延为 0，就说明没有持续队列[[7]](https://www.rfc-editor.org/rfc/rfc8289)。

RFC 8289 对普通互联网流量的 TARGET 取 5 ms、INTERVAL 取 100 ms，TARGET 是 INTERVAL 的 5%–10%[[7]](https://www.rfc-editor.org/rfc/rfc8289)。服务端的 RPC 队列可以借用这个结构，参数按自己的超时和时延基线重定：在请求入队时打时间戳，工作线程取出时记录排队时延，按窗口取最小值。CoDel 和自适应 LIFO 怎样用于弃载见 [CTL-06](./06-load-shedding.md)。

在途并发在 1.2 节已经讲过，它的检测时延就是一个计数器的读取时延。

PSI（Pressure Stall Information）是内核给出的饱和信号。`/proc/pressure/` 下的 cpu、memory、io 文件里，some 行是至少有部分任务因该资源停顿的时间占比，full 行是所有非空闲任务同时停顿的时间占比，按 10 s、60 s、300 s 三个窗口给出（avg10、avg60、avg300），另有累计停顿时间 total 用于发现均值里看不出的尖峰。用户可以注册触发器，例如向 `/proc/pressure/memory` 写入 `some 150000 1000000`，表示 1 s 窗口内部分停顿累计超过 150 ms 时唤醒；窗口范围是 500 ms 到 10 s。文档明确把它列为可以驱动弃载、迁移作业、暂停低优先级批处理的实时信号[[22]](https://docs.kernel.org/accounting/psi.html)。PSI 看得到 CPU、内存、IO 上的等待，看不到进程外的排队（例如等下游 RPC）。

![排队时延和在途并发比 CPU 均值更早看到过载](assets/02-queueing-for-controllers/fig-07.svg)

一个实用的分工：快环（准入、弃载、并发上限）读排队时延和在途并发，检测时延在秒级以内；中环（自动扩缩）读 CPU 和在途并发两个信号，两者方向相反时冻结缩容；慢环（容量规划）读 CPU 和按成本折算的资源量。

## 第 5 章 · 典型故障与公开事故：反向的扩缩信号与被路由拆散的队列

两起公开事故的复盘都没有用排队论的术语，下面先按原文叙述，再对照前四章。

### 5.1 【公开事故】Slack 2021-01-04：CPU 下降先触发缩容，线程占满再触发扩容

Slack 的复盘交代了背景[[2]](https://slack.engineering/slacks-outage-on-january-4th-2021/)：假期里流量低，假期后第一个周一客户端缓存是冷的，首次连接拉取的数据比平时多，流量一夜之间从全年最低变成全年最高之一。当天他们的一个 AWS Transit Gateway（TGW）过载了，TGW 本应透明扩容，这次没有扩得足够快，开始丢包。6:57（PST）时 99% 的消息发送成功，而平时成功率高于 99.999%。7 点整是一个小高峰（每小时和每半小时都有提醒和自动化触发的消息），叠加网络问题，Web 层饱和：丢包让 Web 层调用后端的时延大幅上升，Web 层的系统资源被占满，Slack 不可用。调查期间，仪表盘和告警服务也不可用了。

接下来是两个控制器同时动作。一是健康检查：一些实例因为连不上依赖的后端被标为不健康，系统开始用新实例替换它们。二是自动扩缩：Web 层按两个信号扩缩，CPU 利用率和可用 Apache worker 线程的利用率。原文写道，7 点之前的网络问题让线程花更多时间等待，CPU 利用率因此下降，最初触发了一些自动缩容；紧接着，随着网络变差、Web 层等后端响应的时间更长，线程利用率上升，触发了大规模自动扩容，7:01 到 7:15 之间尝试给 Web 层加 1,200 台服务器[[2]](https://slack.engineering/slacks-outage-on-january-4th-2021/)。缩容还切断了正在实例上排查问题的工程师的 SSH 会话，他们随后关闭了缩容。

![Slack 2021-01-04：CPU 下降先触发缩容，线程占满再触发扩容](assets/02-queueing-for-controllers/fig-08.svg)

扩容没有按预期工作。负责配置和测试新实例的 provision-service 也通过同一张退化的网络访问内部系统和 AWS API，连接和响应时间变长、资源消耗比平时多；同时配置大量实例的负载让它撞上了两个瓶颈，最主要的是 Linux 打开文件数上限，另一个是 AWS 配额。大量实例创建了却没有完成配置、没有在服务，还让 Web 层撞上了预先配置的自动扩缩组大小上限。约 8:15 provision-service 恢复，健康实例开始进入服务；约 9:15 Web 层有足够的可用主机，借助负载均衡器的 panic 模式、重试和熔断，Slack 进入降级但可用的状态。AWS 工程师根据他们自己的监控发现丢包，手动提高了 TGW 容量，10:40 变更在所有可用区生效，网络、错误率和时延恢复正常[[2]](https://slack.engineering/slacks-outage-on-january-4th-2021/)。

对照前四章：

- 两个扩缩信号的方向相反，正是 1.2 节的结构。线程占用等于吞吐乘时延，时延上升时它上升；CPU 用量等于吞吐乘单请求 CPU 时间，线程在等网络时它不升反降。复盘原文没有给出 CPU 和线程利用率的具体数值，图 2 的数字是按机制构造的示意。
- 执行器本身是一个排队系统。扩容请求变成了 provision-service 的负载，它和 Web 层走同一张退化的网络，同样被时延拉高了资源占用；一次加 1,200 台把这个执行器推到了文件数上限。执行动作的速率上限（每轮扩多少、并发配置多少台）就是给执行器的排队设的护栏，扩缩控制环的这部分见 [CTL-09](./09-autoscaling-loops.md)。
- 传感器失效。仪表盘和告警服务部署在与数据库不同的 VPC，依赖 TGW，在最需要的时候不可用；工程师只能直接查询指标后端、看日志和命令行。
- 两个控制器（健康检查替换、自动扩缩）作用在同一组实例上，彼此不知道对方在做什么。多控制器互扰见 [CTL-04](./04-oscillation-stability.md)。

Slack 列出的改进项与此对应：定期压测 provision-service；重新评估健康检查和自动扩缩配置，避免在极端情况下再次压垮 provision-service；把仪表盘服务部署到与数据库相同的 VPC，去掉对 TGW 的依赖；在下一个假期结束前预先请求 TGW 扩容[[2]](https://slack.engineering/slacks-outage-on-january-4th-2021/)。

### 5.2 【公开事故】Heroku 2011–2013：路由集群扩容把全局队列拆散，排队指标随之失真

Heroku 在 2013 年 2 月的说明里承认了三类问题：部分请求出现无法解释的高时延，路由层报告的排队和服务时间指标与实际不符，文档描述的行为与观察到的行为不一致[[23]](https://www.heroku.com/blog/routing_performance_update/)。

机制按原文是这样的。Bamboo 栈不支持并发，一个进程同时只能处理一个请求，所以 HTTP 路由器在路由层排队，把请求高效地分给所有可用的 dyno（Heroku 的应用实例）。但 Bamboo 路由器从来没有用过每个应用一个的全局请求队列：路由器是一个集群，每个节点各自维护每个应用的请求队列；集群小时这是合理的折中。原文的例子是 3 个路由节点、2 个 dyno，大多数请求 50 ms，偶尔有一个 5,000 ms 的慢请求：路由节点 1 把慢请求交给 dyno 1 以后不再往它那里发，但节点 2 和节点 3 不知道 dyno 1 正忙，仍可能各排一个请求过去，这些请求要等慢请求处理完。路由节点越多，这种低效越严重。随着平台流量增长，Heroku 往路由集群里加节点，每节点的队列越来越低效，直到 Bamboo 实际上在做随机负载均衡；这不是路由代码的改动造成的，纯粹是路由集群扩容的副作用[[23]](https://www.heroku.com/blog/routing_performance_update/)。

指标随之失真。路由日志记录的是服务时间和每个应用请求队列的深度，客户依靠这些指标决定扩多少 dyno；集群变大以后，单个路由节点的时间和深度已经不能反映应用的时延[[23]](https://www.heroku.com/blog/routing_performance_update/)。新栈 Cedar 为了扩展性去掉了路由层的排队，改为随机分配；在 Cedar 上用单线程的 Thin 跑 Rails 的应用，请求在 dyno 上排队，要等单个 Rails 进程逐个处理完。

4 月发布的 FAQ 补充了范围和处置：从 2011 年初开始，使用单线程 Web 服务器的高流量 Rails 应用有时出现严重的尾延迟和 dyno 利用率低下；最可能受影响的是跑 Thin、6 个以上 dyno、每分钟 1,000 个以上请求的应用；New Relic 里的排队时间指标在 2011 到 2013 年间也是错的，原因同样是路由节点扩容让数据越来越不准，2013 年 2 月改用另一种方法计算后修复；判断是否受影响的经验阈值是平均排队时间超过 40 ms；修复方法是换用 Unicorn、Puma 这类并发 Web 后端，让 dyno 管理自己的请求队列[[24]](https://www.heroku.com/blog/routing_and_web_performance_on_heroku_a_faq/)。FAQ 也承认全局请求队列可能更高效地使用 dyno，但它在可用性和性能上有取舍，Heroku 的路由器偏向可用性、无状态水平扩展和单个路由节点的低时延。

对照 2.4 节：一个全局队列后面挂 $`c`$ 个单线程 worker 是 M/M/c；随机分发到 $`c`$ 个各自排队的单线程 worker，近似是 $`c`$ 个独立的 M/M/1。以下数字为示意，用来说明量级，不是 Heroku 的实测：

![同样 80% 利用率，单线程随机路由的 p99 等待 2,191 ms，全局队列 21.6 ms](assets/02-queueing-for-controllers/fig-09.svg)

服务时间 100 ms、每个 worker 利用率 80% 时，50 个 worker 共用一个全局队列（M/M/50），平均等待 0.9 ms、p99 等待 21.6 ms，只有 8.7% 的请求需要等待；随机路由到单线程实例（M/M/1），平均等待 400 ms、p99 等待 2,191 ms，80% 的请求需要等待；每个实例 4 个 worker（M/M/4），平均等待 74.6 ms、p99 等待 511 ms。利用率一个百分点都没变，排队时间差了两个数量级。FAQ 给出的修复（并发后端）对应的就是把每个实例的 $`c`$ 从 1 提高到 worker 数。

从控制器的角度，这起事故有两层教训。被控对象的结构在两年里悄悄变了：服务台数从路由集群小时的「全部 dyno」退化为「每个 dyno 一个」，同样的利用率对应的排队完全不同，2.4 节的目标利用率表整个换了一行。传感器也跟着失效：客户（作为扩容决策的控制器）读的是单个路由节点上的队列深度，这个队列已经不是请求真正等待的那个队列。1.4 节的利特尔定律核对能发现这类问题：路由层报告的排队时间乘到达率，和应用侧观察到的在途请求数对不上。

### 5.3 【示意】按平均时延做比例扩缩：第一步扩到所需的 2.8 倍，下游变慢时直冲上限

以下为按机制构造的示意场景，数字为算例。

一个服务有 20 个实例，每个实例近似 M/M/1，服务时间 10 ms，当前利用率 90%，平均时延 100 ms。运维给它配了一个按平均时延扩缩的 HPA 式控制器，目标 20 ms，即 $`2S`$，对应利用率 50%，需要 36 个实例。控制器按比例公式迭代（每轮之间负载不变，不计扩缩速率策略和稳定窗口）：

| 轮次 | 实例数 | 每实例利用率 | 平均时延 |
|---|---|---|---|
| 0 | 20 | 90.0% | 100.0 ms |
| 1 | 100 | 18.0% | 12.2 ms |
| 2 | 61 | 29.5% | 14.2 ms |
| 3 | 44 | 40.9% | 16.9 ms |
| 4 | 38 | 47.4% | 19.0 ms |

第一轮把时延比 5 当成了负载比，扩到 100 个，是所需 36 个的 2.8 倍；之后几轮逐步回缩，在第 4 轮落入 0.1 的容差，停在 38 个。HPA 默认的扩容速率策略是每 15 s 最多增加当前副本数的 100% 或 4 个 Pod、取两者中较大的[[15]](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/)，在这个算例里会把第一步截在 40 个（每实例利用率 45%、平均时延 18.2 ms，比值 0.91 落入容差后停下）；上表一步扩到 100 个，是没有扩容速率上限的比例控制器的行为。缩容稳定窗口（[CTL-09](./09-autoscaling-loops.md)）会让回缩变慢。

更糟的情形是时延里有副本数改变不了的部分。同一个服务利用率 50%，本地时延 20 ms，下游调用 80 ms，总时延 100 ms，正好等于目标。某天下游变慢到 200 ms：控制器看到 220 ms，扩到 44 个；本地时延降到 12.9 ms，总时延仍有 212.9 ms，再扩到 94 个；下一轮 211.2 ms，扩到 199 个；再下一轮到达上限 200。按每 15 s 一轮，一分钟内实例数翻了 10 倍，时延几乎不动，多出来的 180 个实例还在给已经变慢的下游增加连接和请求。这和 Slack 的扩容压垮 provision-service 是同一类结构：控制器的输入里混入了执行器管不到的分量，回路对这个分量的增益是 0，比例控制会一直推到饱和。

处置上，扩缩的输入换成每实例 CPU 或者 $`\hat\rho = 1 - S/R_{\text{local}}`$ 这类只反映本地排队的量；时延作为告警和保护信号保留，不进比例扩缩；给扩容设单轮上限和总量上限，上限要小于下游和配置服务能承受的增量。

## 第 6 章 · Runbook：核对信号、核对目标、按排队论定阈值

以下阈值是起点建议，按服务的基线调整。指标名是示意，换成各自的埋点名。

- [ ] **1. 用利特尔定律核对三个信号**：PromQL `sum(inflight_requests) / (sum(rate(requests_total[1m])) * sum(rate(request_duration_seconds_sum[1m])) / sum(rate(request_duration_seconds_count[1m])))`。结果偏离 1 超过 20% 时，先查埋点位置（客户端还是服务端）、重试是否重复计数、超时请求是否进了直方图、时延是否包含入队前的排队，信号口径对齐之前不拿它们驱动控制器。
- [ ] **2. 看在途并发与到达率的比例**：到达率变化不超过 10%，在途并发却超过基线的 2 倍，说明 $`W`$ 翻倍了，下游或锁在变慢。处置：按依赖拆分时延，找到变慢的那一段；对该依赖启用并发上限，按「目标吞吐 × 目标时延」设初值（第 1.3 节）。
- [ ] **3. CPU 与在途并发方向相反时冻结缩容**：CPU 利用率比基线下降超过 10%，同时在途并发或线程利用率上升超过 50%，则暂停基于 CPU 的缩容，并检查健康检查替换和扩缩是否在同时动作（第 5.1 节）。
- [ ] **4. 读排队时延的窗口最小值**：在入队和出队处打时间戳，按 100 ms 窗口取最小排队时延。最小值持续高于 5 ms（或高于客户端超时的 5%）超过 1 s，按持续排队处理，触发弃载或收紧并发上限（[CTL-06](./06-load-shedding.md)）。
- [ ] **5. 查 PSI**：`cat /proc/pressure/cpu /proc/pressure/memory /proc/pressure/io`。some avg10 超过 10% 而 CPU 利用率低于 80%，说明有资源在等待，平均利用率看不到；需要秒级响应时注册触发器，例如向 `/proc/pressure/memory` 写入 `some 150000 1000000`。
- [ ] **6. 查 CFS 节流**：cgroup v2 下 `cat /sys/fs/cgroup/<path>/cpu.stat`，看 `nr_throttled / nr_periods`。超过 5% 的周期被节流、而利用率低于配额的 50%，说明是突发撞配额，时延里有节流等待；处置是提高配额或调整并发，暂停按利用率缩容。
- [ ] **7. 按服务台数核对目标利用率**：先数清单个队列背后有几个服务台（worker 线程、连接、共享队列的实例），再算 `python3 -c 'from math import factorial as f;c=8;r=0.7;a=c*r;pw=a**c/f(c)/((1-r)*sum(a**n/f(n) for n in range(c))+a**c/f(c));print(round(pw,3),round(pw/(1-r)/c,3))'`，输出延迟概率和以服务时间为单位的平均等待（$`c = 8`$、$`\rho = 0.7`$ 时为 0.271 和 0.113）。$`c = 1`$ 的服务目标利用率高于 50%，或者平均等待超过 0.5 个服务时间，就下调目标。
- [ ] **8. 用 Kingman 近似修正突发度**：从生产时延数据估服务时间的变异系数，从到达间隔估到达的变异系数，$`c_a^2 + c_s^2`$ 超过 4 时，要求平均等待不超过一个服务时间的目标利用率在 33.3% 以下（第 2.5 节），压测得到的拐点不能直接用。
- [ ] **9. 扇出服务按根节点定目标**：根节点 p99 与单叶子 p99 之比超过 3，说明扇出在放大尾部；叶子的设定点改为 $`0.99^{1/N}`$ 分位数，或者按第 3.3 节的式子把叶子利用率上限下调；对冲请求在过载信号出现时关闭。
- [ ] **10. 估算检测时延是否够用**：把抓取间隔、半个 `rate` 窗口、评估间隔、`for`、控制器周期相加得到 $`D`$。按预期最大过载算出的 $`(\lambda/\mu - 1)\cdot D`$ 超过客户端超时的一半，快环就不能挂在这条链路上，改用进程内的在途并发或排队时延。
- [ ] **11. 检查分位数的样本数和分桶**：窗口内样本数乘以 $`1-q`$ 小于 10（例如 p99 时窗口内不足 1,000 个样本），控制器改读更低的分位数或拉长窗口；设定点附近的直方图桶宽超过设定点的 10%，加细分桶或改用原生直方图。
- [ ] **12. 用开环压测整定阈值**：用恒定吞吐的压测工具，例如 wrk2 的 `wrk -t2 -c100 -d30s -R2000 --latency <url>`，同时打开 `--u_latency` 对比未校正的分布；两种 p99 相差明显超过 2 倍时（wrk2 说明里没有大停顿的安静运行，两种 p99 也有约 2 倍差距），说明原有阈值来自受协同遗漏影响的数据，按校正后的分布重新整定。

## 延伸阅读

- 📎 [CTL-01｜控制论底座｜反馈回路解剖：传感、控制器与执行器，时延、增益、死区与迟滞](./01-feedback-loop-anatomy.md)：回路要素与时延、增益的一般定义，本篇是传感器一侧的排队论细节。
- 📎 [CTL-03｜控制论底座｜亚稳态故障：触发与维持效应、迟滞环、重试放大与恢复所需的降载深度](./03-metastable-failures.md)：排队时延超过客户端超时以后，维持效应怎样把系统锁在坏状态里。
- 📎 [CTL-04｜控制论底座｜控制器振荡与稳定性：采样周期、PID 与积分饱和、抖动抑制与多控制器互扰](./04-oscillation-stability.md)：第 2 章的增益变化和第 4 章的信号滞后怎样引起振荡。
- 📎 [CTL-05｜过载与准入｜自适应并发限制：AIMD、Vegas、Gradient 算法、最小 RTT 估计与并发上限漂移](./05-adaptive-concurrency.md)：按利特尔定律定的并发上限怎样自适应。
- 📎 [CTL-06｜过载与准入｜弃载：自适应 LIFO 与 CoDel、优先级与按成本弃载、弃载点选在哪一层](./06-load-shedding.md)：排队时延信号接上弃载执行器。
- 📎 [CTL-09｜伸缩与编排｜自动扩缩控制环：HPA 算法与稳定窗口、KEDA 事件驱动、节点扩缩时延与冷启动](./09-autoscaling-loops.md)：第 5.3 节比例扩缩的速率策略与稳定窗口。
- 📎 [SRE-10｜地基｜容量与过载：排队论、利用率与压测](https://zyaochen.github.io/sre-runbook/10-capacity-overload/)：容量目标、冗余水位和压测方法。
- 📎 [DATA-04｜存储引擎｜连接池、执行计划与雪崩保护：Little 定律算池容量、统计失真、计划跳变与 SQL 熔断](https://zyaochen.github.io/sre-data/04-pool-slowquery-overload/)：利特尔定律在连接池上的用法。
- 📎 [OBS-01｜信号与采集｜遥测数学底座：Counter 外推陷阱、均值失真、线性分桶误差与 Native Histogram / DDSketch 算术](https://zyaochen.github.io/sre-observability/01-telemetry-math-histograms/)：分位数估计误差的系统讲法。
- 📎 [OBS-09｜时序与高基数｜时序查询算术与慢查询治理：rate/increase 窗口盲区、子查询扫描放大、Recording Rule 分层与规则评估延迟](https://zyaochen.github.io/sre-observability/09-promql-recording-burnrate/)：`rate` 窗口与规则评估带来的延迟。
- 📎 [SYS-11｜容器运行时｜cgroups v2 与资源配额：CPU 节流真相、Memory 水线、I/O 权重与 PSI](https://zyaochen.github.io/sre-system/11-cgroups-v2-psi/)：CFS 节流与 PSI 的内核机制。

## 参考文献

[1] John D. C. Little. Little's Law as Viewed on Its 50th Anniversary. Operations Research 59(3) (2011) [https://people.cs.umass.edu/~emery/classes/cmpsci691st/readings/OS/Littles-Law-50-Years-Later.pdf](https://people.cs.umass.edu/~emery/classes/cmpsci691st/readings/OS/Littles-Law-50-Years-Later.pdf)

[2] Laura Nolan. Slack's Outage on January 4th 2021. Slack Engineering (2021) [https://slack.engineering/slacks-outage-on-january-4th-2021/](https://slack.engineering/slacks-outage-on-january-4th-2021/)

[3] Ivo Adan, Jacques Resing. Queueing Systems, lecture notes, Eindhoven University of Technology (2015) [https://www.win.tue.nl/~iadan/queueing.pdf](https://www.win.tue.nl/~iadan/queueing.pdf)

[4] Jeffrey Dean, Luiz André Barroso. The Tail at Scale. Communications of the ACM 56(2), DOI 10.1145/2408776.2408794 (2013) [https://www.barroso.org/publications/TheTailAtScale.pdf](https://www.barroso.org/publications/TheTailAtScale.pdf)

[5] Prometheus Authors. Configuration: global configuration defaults (latest docs, 2026) [https://prometheus.io/docs/prometheus/latest/configuration/configuration/](https://prometheus.io/docs/prometheus/latest/configuration/configuration/)

[6] Prometheus Authors. Histograms and summaries (latest docs, 2026) [https://prometheus.io/docs/practices/histograms/](https://prometheus.io/docs/practices/histograms/)

[7] Kathleen Nichols, Van Jacobson, Andrew McGregor, Jana Iyengar. RFC 8289: Controlled Delay Active Queue Management (2018) [https://www.rfc-editor.org/rfc/rfc8289](https://www.rfc-editor.org/rfc/rfc8289)

[8] Brendan Gregg. The USE Method (online article) [https://www.brendangregg.com/usemethod.html](https://www.brendangregg.com/usemethod.html)

[9] Google. Site Reliability Engineering, Chapter 21: Handling Overload (online edition, 2016) [https://sre.google/sre-book/handling-overload/](https://sre.google/sre-book/handling-overload/)

[10] Google. Site Reliability Engineering, Chapter 22: Addressing Cascading Failures (online edition, 2016) [https://sre.google/sre-book/addressing-cascading-failures/](https://sre.google/sre-book/addressing-cascading-failures/)

[11] Google. Site Reliability Engineering, Chapter 20: Load Balancing in the Datacenter (online edition, 2016) [https://sre.google/sre-book/load-balancing-datacenter/](https://sre.google/sre-book/load-balancing-datacenter/)

[12] Mor Harchol-Balter. Performance Modeling and Design of Computer Systems: Queueing Theory in Action, Chapter 1 sample. Cambridge University Press (2013) [https://www.cs.cmu.edu/~harchol/PerformanceModeling/chpt1.pdf](https://www.cs.cmu.edu/~harchol/PerformanceModeling/chpt1.pdf)

[13] Netflix. concurrency-limits README (GitHub repository) [https://github.com/Netflix/concurrency-limits](https://github.com/Netflix/concurrency-limits)

[14] Marc Brooker. Latency Sneaks Up On You. Marc's Blog (2021) [https://brooker.co.za/blog/2021/08/05/utilization.html](https://brooker.co.za/blog/2021/08/05/utilization.html)

[15] Kubernetes Authors. Horizontal Pod Autoscaling (Kubernetes documentation, 2026) [https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/)

[16] Wikipedia. Kingman's formula, citing J. F. C. Kingman, The single server queue in heavy traffic, Proc. Cambridge Philosophical Society 57(4), DOI 10.1017/S0305004100036094 (1961) [https://en.wikipedia.org/wiki/Kingman%27s_formula](https://en.wikipedia.org/wiki/Kingman%27s_formula)

[17] Prometheus Authors. Query functions: rate() and histogram_quantile() (latest docs, 2026) [https://prometheus.io/docs/prometheus/latest/querying/functions/](https://prometheus.io/docs/prometheus/latest/querying/functions/)

[18] Prometheus Authors. Alerting rules (latest docs, 2026) [https://prometheus.io/docs/prometheus/latest/configuration/alerting_rules/](https://prometheus.io/docs/prometheus/latest/configuration/alerting_rules/)

[19] Gil Tene. wrk2: a constant throughput, correct latency recording variant of wrk, README (GitHub repository) [https://github.com/giltene/wrk2](https://github.com/giltene/wrk2)

[20] Linux Kernel Documentation. CFS Bandwidth Control (2026) [https://docs.kernel.org/scheduler/sched-bwc.html](https://docs.kernel.org/scheduler/sched-bwc.html)

[21] Linux Kernel Documentation. Control Group v2: CPU interface files (2026) [https://docs.kernel.org/admin-guide/cgroup-v2.html](https://docs.kernel.org/admin-guide/cgroup-v2.html)

[22] Linux Kernel Documentation. PSI - Pressure Stall Information (2026) [https://docs.kernel.org/accounting/psi.html](https://docs.kernel.org/accounting/psi.html)

[23] Jesper Joergensen, Heroku. Routing Performance Update (2013; current page heading: Updated Network Routing for Improved Performance) [https://www.heroku.com/blog/routing_performance_update/](https://www.heroku.com/blog/routing_performance_update/)

[24] Adam Wiggins, Heroku. Routing and Web Performance on Heroku: a FAQ (2013) [https://www.heroku.com/blog/routing_and_web_performance_on_heroku_a_faq/](https://www.heroku.com/blog/routing_and_web_performance_on_heroku_a_faq/)

---

上一篇：[CTL-01｜控制论底座｜反馈回路解剖：传感、控制器与执行器，时延、增益、死区与迟滞](./01-feedback-loop-anatomy.md) · [目录](./README.md) · 下一篇：[CTL-03｜控制论底座｜亚稳态故障：触发与维持效应、迟滞环、重试放大与恢复所需的降载深度](./03-metastable-failures.md)
