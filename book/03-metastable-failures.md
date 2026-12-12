# CTL-03｜控制论底座｜亚稳态故障：触发与维持效应、迟滞环、重试放大与恢复所需的降载深度

> **一句话**：亚稳态故障坏在一条正反馈回路上：触发把系统推过界，重试、回源、超时作废和 GC 这类维持效应把过载喂回系统自身，诱因撤掉以后好吞吐仍接近 0。恢复要先断开反馈，再把负载降到「当前容量 ÷ 放大系数」以下，排空后按特征指标逐级放量；预防要给放大系数设上限，让迟滞环收窄到可以忽略。
>
> 🎯 **这篇文档解决什么问题**：线上有四个反直觉现象。坏部署已经回滚、外部流量也回到平时水平，错误率却停在高位；负载从 11,000 req/s 降到 9,000 req/s 毫无作用，要降到 1,000 req/s 左右才起得来；加了一倍机器，新机器上线就被一起打满；把重试从 1 次改成 3 次，日常错误率下降了，一次几秒的抖动却拖成几个小时的故障。
>
> 使用方式：第 1 章给定义和四种形态；第 2 章把维持效应写成不动点模型和迟滞环；第 3 章逐个算常见维持效应的放大系数；第 4 章讲降载深度怎么估、恢复控制器怎么设计、怎样提前找到易损区；第 5 章读三起公开事故和一个示意场景。值班排障可直接翻到第 6 章。文中公开资料核对于 2026 年 12 月。

## 导读 · 先给结论

- **诱因消失后仍起不来，问题出在维持效应**：亚稳态发生在负载来源不受控的开放系统里，触发让系统进入坏状态，触发撤掉后坏状态仍然持续，直到有一个足够大的纠正动作[[1]](https://sigops.org/s/conferences/hotos/2021/papers/hotos21-s11-bronson.pdf)。OSDI 2022 研究了 11 个组织的 22 起公开事故（摘要口径，正文表 1 列出 21 起），重试是最常见的维持效应，影响超过一半的事件；降载是最常用的缓解手段，同样用在一半以上的事件里[[2]](https://www.usenix.org/system/files/osdi22-huang-lexiang.pdf)。
- **崩溃点和恢复点是两个负载**：HotOS 2021 的例子里，数据库容量 300 req/s、每个请求最多重试 1 次，系统在 280 req/s 被触发后，外部负载要降到 150 req/s 以下才能恢复，即砍掉 46.4%[[1]](https://sigops.org/s/conferences/hotos/2021/papers/hotos21-s11-bronson.pdf)。本文的示意模型（容量 1,000 req/s、超时 50 ms、重试 3 次）在 903 req/s 崩溃，却要降到 250 req/s 以下才恢复。
- **重试次数几乎不动崩溃点，却决定恢复点**：同一模型里，重试 1 次和 3 次的崩溃点相差不到 1 req/s（903.7 对 903.3），恢复点却从 500 降到 250；加上 10% 的重试预算，恢复点回到 909，迟滞环基本消失。Google 的数据是同一方向：每请求最多 3 次尝试时最坏放大接近 3 倍，再叠加每客户端 10% 的重试预算，一般情况下只放大 1.1 倍[[3]](https://sre.google/sre-book/handling-overload/)。
- **降载深度按当前容量算，扩容常常来不及**：SRE Book 的例子里，服务在 10,000 req/s 健康、11,000 req/s 开始级联，降到 9,000 不会止住崩溃；若只有 10% 的实例健康，要降到约 1,000 req/s[[4]](https://sre.google/sre-book/addressing-cascading-failures/)。DynamoDB 2015 年的事件里，元数据服务负载太高，连扩容的管理请求都执行不了，直到暂停请求以后才加上容量[[5]](https://aws.amazon.com/message/5467D2/)。
- **易损区可以提前找到**：压测要推到远超拐点的位置看好吞吐是否持平[[6]](https://aws.amazon.com/builders-library/using-load-shedding-to-avoid-overload/)，再在不同负载下注入触发、看系统能否不靠人工自愈[[1]](https://sigops.org/s/conferences/hotos/2021/papers/hotos21-s11-bronson.pdf)。一条可直接用的设计约束：队列上限不超过「处理速率 × 客户端超时」。按 HotOS 2025 示例参数做的仿真里，队列上限 150 时诱因消失后好吞吐归零，上限 35 时自行恢复[[7]](https://sigops.org/s/conferences/hotos/2025/papers/hotos25-106.pdf)。

本篇在全书四个维度里的位置：增益与稳定是主线，维持效应就是一条增益大于 1 的正反馈回路，迟滞环是它的稳态结构；信号与时延决定能不能在放大延迟内发现它，特征指标（排队时延、超时率、重试占比）是这条回路的状态变量；执行与爆炸半径对应降载深度和放量步长；护栏与回退对应重试预算、「过载勿重试」错误和有界队列。回路要素和迟滞的一般定义见 [CTL-01](./01-feedback-loop-anatomy.md)，排队时延为什么是更早的信号见 [CTL-02](./02-queueing-for-controllers.md)。

![维持效应把过载喂回自己，诱因消失也停不下来](assets/03-metastable-failures/fig-01.svg)

| 章节 | 回答的线上问题 | 核心机制 | 首选工具 |
|---|---|---|---|
| 第 1 章 · 三种状态与四种形态 | 什么样的故障算亚稳态，和普通过载有什么区别 | 稳态、易损态、亚稳态；隐藏容量与宣称容量 | 事故时间线：触发撤销时间与指标恢复时间对照 |
| 第 2 章 · 正反馈回路与迟滞环 | 为什么流量回到平时水平，系统还起不来 | 不动点、双稳态、恢复负载 = 容量 ÷ 放大系数 | `calc/03.py` 不动点模型 |
| 第 3 章 · 常见维持效应 | 重试、缓存、超时、GC 各放大多少 | 分层重试的乘积、回源放大、无效工作 | Envoy `upstream_rq_retry*`、缓存命中率、队列时延 |
| 第 4 章 · 降载深度与恢复控制器 | 降多少、先做什么、怎么放回流量 | 降载深度公式、断开反馈、排空、逐级放量 | 降载开关、重试预算、放量计划 |
| 第 5 章 · 公开事故 | 真实事故里维持效应长什么样 | 配置自修复回路、元数据重试、连接风暴 | 官方复盘原文 |
| 第 6 章 · Runbook | 值班时怎么判断、怎么止血 | 12 条检查项 | 命令与阈值 |

## 第 1 章 · 稳态、易损态、亚稳态：触发把系统推进去，维持效应把它留住

同一个负载水平上，系统可以健康，也可以停在故障里，取决于它刚刚经历了什么。这一章先把术语定下来，后面三章都建立在这几个定义上。

### 1.1 定义：开放系统、好吞吐与撤不掉的坏状态

Bronson 等人在 HotOS 2021 上给出的定义有四个要件[[1]](https://sigops.org/s/conferences/hotos/2021/papers/hotos21-s11-bronson.pdf)：

1. **开放系统**：负载来源不受系统控制，客户端不会因为服务端变慢就少发请求。
2. **触发**：某个事件让系统进入坏状态，比如部署、负载突增、网络抖动。
3. **好吞吐极低**：坏状态下有用工作的吞吐（goodput）低到不可用。
4. **维持效应**：通常表现为工作放大或整体效率下降，它阻止系统离开坏状态；触发撤掉以后，坏状态仍然持续。

论文同时划清了边界：拒绝服务攻击、limplock、livelock 这类故障在触发消失后就会恢复，不算亚稳态。离开亚稳态需要一次强力的纠正，例如重启系统或大幅降低负载[[1]](https://sigops.org/s/conferences/hotos/2021/papers/hotos21-s11-bronson.pdf)。本书遵循同一口径：亚稳态只指触发消失后被维持效应锁住的坏状态，不泛指一切过载。

三种状态的划分是：负载低于某个隐含、看不见的阈值时，系统处于稳态，任何触发结束后都会自愈；负载超过这个阈值，系统进入易损态，它此刻完全健康，但一次触发就可能把它推进亚稳态；亚稳态则是触发撤掉后仍然停留的故障状态。易损态不是过载态，系统可以在易损态里运行几个月甚至几年，不增加负载也会在某次触发后掉进去。论文特别指出，很多生产系统选择一直运行在易损态，因为那里的效率比稳态高得多[[1]](https://sigops.org/s/conferences/hotos/2021/papers/hotos21-s11-bronson.pdf)。

Brooker 用排队描述了最典型的样子：一次短暂故障让队列积压，客户端在服务端回应之前就超时；客户端继续发，服务端继续做，吞吐很好看，但没有一个结果有人在等，好吞吐为 0，没有外力的话这个状态可以一直持续[[8]](https://brooker.co.za/blog/2021/05/24/metastable.html)。

Huang 等人在 OSDI 2022 里补了一句关键的区分：过载态本身还不是亚稳态。修掉触发、让负载回到容量以下，过载就会消失；只有当放大效应把负载推到「撤掉触发后仍然超过容量」的程度，系统才进入亚稳态[[2]](https://www.usenix.org/system/files/osdi22-huang-lexiang.pdf)。值班时判断两者的方法也由此而来：触发撤销之后，特征指标是否开始回落。

### 1.2 两类触发乘两类放大

Bronson 的原始框架假设触发多是负载上升、维持效应多是工作放大。Huang 等人对照公开事故后把它扩展成两个维度[[2]](https://www.usenix.org/system/files/osdi22-huang-lexiang.pdf)：

- 触发分两类：负载突增型，让外部负载在短时间内升高；容量下降型，让系统处理能力下降，例如机架故障、部署了低效代码。
- 放大也分两类：负载放大，让系统看到的负载超过外部负载，手段是增加请求数（重试）或抬高单个请求的成本（例如失败路径上的额外日志）；容量退化放大，让系统容量低于触发造成的水平并维持下去，典型是 GC。

研究样本里约 45% 的触发来自工程师失误，例如有缺陷的配置或代码部署以及潜伏缺陷；约 35% 的事件报告了负载突增；45% 的事件有不止一个触发[[2]](https://www.usenix.org/system/files/osdi22-huang-lexiang.pdf)。四种组合在论文里都有对应的案例或复现：

![两类触发乘两类放大，组合出亚稳态的四种形态](assets/03-metastable-failures/fig-02.svg)

左上角是最直观的一类，突增导致超时，超时导致重试。右上角对应论文在 MongoDB 三副本集群上的复现：把主节点可用 CPU 临时减少 80%，重试让系统停在故障里。左下角是 Twitter 的峰值压测案例，队列变长导致 GC 变重，GC 吃掉处理能力，队列更长。右下角是旁路缓存：删掉热点键后回源请求超时，超时的结果填不回缓存，命中率一直起不来。第 3 章会逐个给出这些机制的放大系数。

### 1.3 隐藏容量与宣称容量

Bronson 等人提出了一对对运维很有用的概念[[1]](https://sigops.org/s/conferences/hotos/2021/papers/hotos21-s11-bronson.pdf)。隐藏容量是稳态与易损态的分界，系统在这个负载以下遇到任何触发都能自愈；宣称容量是系统在日常条件下能处理的上限，超过隐藏容量、低于宣称容量的区间就是易损态。论文的旁路缓存例子把两者的差距算得很清楚：数据库能处理 300 req/s，缓存命中率 90% 时只有十分之一的请求落到数据库，应用的宣称容量是 3,000 req/s；但缓存一旦清空，数据库只能承受 300 req/s，所以隐藏容量就是 300 req/s。

触发强度也和所在位置有关。同一个重试系统，在 151 req/s（靠近隐藏容量）运行时能扛住比在 299 req/s（靠近宣称容量）大得多的突增[[1]](https://sigops.org/s/conferences/hotos/2021/papers/hotos21-s11-bronson.pdf)。越靠近宣称容量，越弱的触发就能把系统推下去。

这解释了一个组织层面的现象。只针对常见情况的优化会让系统以更大的倍数运行在分界之上：缓存淘汰算法改进后数据库平均负载下降，看起来可以回收数据库资源，但如果系统从此无法从缓存丢失中恢复，节省就是虚的[[1]](https://sigops.org/s/conferences/hotos/2021/papers/hotos21-s11-bronson.pdf)。Brooker 补了一个更日常的例子：只看日常错误率时，多加几次重试会让错误率下降，同一个改动却把短暂故障变成了突发的、亚稳态的内部重试风暴，每周看指标、找改进点的循环本身可能在让系统变脆[[8]](https://brooker.co.za/blog/2021/05/24/metastable.html)。SRE Book 把缓存分成两类：时延缓存，空缓存下服务仍能扛住预期负载；容量缓存，空缓存下扛不住[[4]](https://sre.google/sre-book/addressing-cascading-failures/)。容量缓存就是把宣称容量建立在缓存命中率上，隐藏容量另算。

### 1.4 复盘该问哪一句

Bronson 等人把维持效应视为亚稳态的根因：能引向同一个坏状态的触发很多，处理维持效应更可能防住以后的事故[[1]](https://sigops.org/s/conferences/hotos/2021/papers/hotos21-s11-bronson.pdf)。复盘只回答「触发是什么」，行动项会落在避免同一个触发上，下一次换一个触发，故障照旧。SRE-RunBook 的 [SRE-15](https://zyaochen.github.io/sre-runbook/15-dependency-governance/) 已经讲了复盘的问法，这里只补一个反例。

Huang 等人记录了一个「修复反而加固了回路」的例子：SimpleDB 2014 年的事件里，存储节点定期向锁服务确认成员身份，锁服务过载后节点超时重试，重试几次后节点降级退出服务，锁服务一直被仍然存活的节点压着；事后工程师认为没有持续重试是恢复失败的原因，于是要求节点持续重试锁服务而不是放弃。论文指出，无上限的重试会给系统加上大得多的负载放大，让维持效应更强；大约一年后 DynamoDB 发生了类似事件，存储节点没有停止重试获取成员数据，造成大规模的负载放大和亚稳态故障[[2]](https://www.usenix.org/system/files/osdi22-huang-lexiang.pdf)。第 5.2 节会按 AWS 的复盘原文读这一起。

## 第 2 章 · 维持效应是一条正反馈回路：不动点、迟滞环与放大延迟

把维持效应写成控制回路以后，「诱因消失后仍起不来」就不再神秘：系统在同一个外部负载下有两个自洽的平衡点，它停在哪一个取决于来路。

### 2.1 把回路要素对上号

按 [CTL-01](./01-feedback-loop-anatomy.md) 的回路要素拆一遍重试回路：

| 回路要素 | 在重试回路里是什么 | 关键参数 |
|---|---|---|
| 被控对象 | 服务端的请求队列与工作线程 | 处理速率 $`\mu`$、队列上限 $`B`$ |
| 传感器 | 客户端的计时器，判断一次尝试是否超时 | 超时 $`\tau`$ |
| 控制器 | 重试策略：超时或失败后是否、何时再发 | 最大重试次数 $`r`$、退避、预算 |
| 执行器 | 客户端重新发出的请求 | 每次超时新增 1 次尝试 |
| 扰动 | 触发：突增、降速、缓存清空 | 幅度与持续时间 |

回路的方向决定了它的性质：排队变长使超时变多，超时变多使重试变多，重试变多使到达率升高，到达率升高使排队更长。四个环节的符号都为正，这是一条正反馈回路。只要每多出一份排队带来的额外尝试足以产生更多排队，回路增益就大于 1，扰动会被放大而不是被吸收。

Bronson 等人提到的特征指标在这里就是回路的状态变量：它被触发推离正常值，只有在亚稳态解除后才回到正常值，排队时延、请求时延、超时率、连接数、缓存命中率、工作集大小都可能扮演这个角色[[1]](https://sigops.org/s/conferences/hotos/2021/papers/hotos21-s11-bronson.pdf)。Brooker 认为这是把大规模分布式系统当作控制系统来分析的起点[[8]](https://brooker.co.za/blog/2021/05/24/metastable.html)。

### 2.2 一个可复算的不动点模型

用最简单的排队模型就能复现双稳态。设服务端是一个先来先服务的单队列，处理速率 $`\mu`$，看到的尝试到达率为 $`x`$。M/M/1 队列的逗留时间服从速率为 $`\mu - x`$ 的指数分布，一次尝试超时的概率是：

$$p(x) = P(T > \tau) = e^{-(\mu - x)\tau}, \quad x < \mu$$

当 $`x \ge \mu`$ 时队列无界增长，所有尝试都超时，$`p = 1`$。每个外部请求最多重试 $`r`$ 次，期望尝试次数是 $`S(p) = 1 + p + \dots + p^{r}`$。服务端看到的到达率要和它造成的超时率自洽：

$$x = \lambda \cdot S\big(p(x)\big)$$

这个方程的解就是系统的平衡点。它有两类：

- 健康分支：$`x < \mu`$ 的最小解。超时概率很小，$`x`$ 只比 $`\lambda`$ 略大，好吞吐为 $`\lambda\,(1 - p^{r+1})`$。
- 故障分支：$`x \ge \mu`$，所有尝试都超时，$`x = \lambda (r+1)`$。它自洽的条件是 $`\lambda (r+1) \ge \mu`$，此时服务端满负荷运转，好吞吐为 0。

示意参数取 $`\mu = 1000`$ req/s、$`\tau = 50`$ ms、$`r = 3`$。在 $`\lambda = 900`$ req/s 时，健康分支上服务端看到 910.2 req/s，单次尝试超时概率 1.12%，好吞吐 900.0 req/s；把 $`\lambda`$ 一点点往上加，健康解在 903 req/s 附近消失（`calc/03.py` 以 0.1 req/s 步长搜索，得到 903.3），系统只能跳到故障分支。

这个模型做了三处简化：把多实例服务看成一个队列，假设各次尝试是否超时相互独立，假设服务端处理的请求即使已经超时也照样做完。Isaacs 等人在 HotOS 2025 里也指出，这类马尔可夫模型把重试计数和计时器都抽象成分布，放大越强，定量预测偏差越大，需要用仿真和仿真器校准[[7]](https://sigops.org/s/conferences/hotos/2025/papers/hotos25-106.pdf)。它的用处是给出结构：两个分支、两个阈值、一个迟滞环。

### 2.3 迟滞环：903 崩溃，250 恢复

故障分支在 $`\lambda \ge \mu/(r+1) = 250`$ req/s 时就能自洽，健康分支在 903 req/s 以下才存在。于是在 250 到 903 req/s 之间，两个平衡点同时存在，系统处于双稳态：

![负载升到 903 才崩溃，却要降到 250 以下才恢复](assets/03-metastable-failures/fig-03.svg)

蓝线是从健康态往上加压的路径，好吞吐随负载线性上升，到 903 req/s 附近突然掉到 0。红线是从亚稳态往下减压的路径，负载降到 900、700、500、300 都没有用，要降到 250 以下故障分支才失去自洽，队列开始排空。两条路径围出的区域就是迟滞环，宽度 653 req/s。

恢复负载的表达式值得单独写出来：

$$\lambda_{\text{recover}} = \frac{C}{w_L \cdot w_C}$$

其中 $`C`$ 是容量，$`w_L`$ 是故障状态下的负载放大倍数（重试 $`r`$ 次时为 $`r+1`$），$`w_C`$ 是容量退化倍数（没有退化时为 1）。这正是 Huang 等人的定理 2：正常负载低于 $`C_{\text{stable}} = C_{\text{norm}}/(w_L^{*} w_C^{*})`$ 时，系统永远不会进入亚稳态[[2]](https://www.usenix.org/system/files/osdi22-huang-lexiang.pdf)。用 Bronson 的重试例子验算：数据库容量 300 req/s，每个请求最多 2 次尝试，故障状态下 280 req/s 的外部负载变成 560 req/s 的数据库负载，恢复负载为 $`300/2 = 150`$ req/s；论文给出的恢复条件正是负载降到 150 req/s 以下，或者把重试压到 20 req/s 以下，也就是 $`300 - 280`$[[1]](https://sigops.org/s/conferences/hotos/2021/papers/hotos21-s11-bronson.pdf)。

同一个模型换四种重试策略：

![重试次数几乎不动崩溃点，却把恢复点压到 250](assets/03-metastable-failures/fig-04.svg)

不重试时崩溃点和恢复点都在 1,000 req/s，这只是普通过载，没有迟滞。重试 1 次，崩溃点 904，恢复点 500；重试 3 次，崩溃点 903，恢复点 250，恢复负载只有崩溃负载的 28%。加上「重试量不超过请求量 10%」的预算，崩溃点 909，恢复点 909，迟滞环收窄到可以忽略。

原因在于重试只在故障时才大量发生。健康分支上超时概率只有百分之一量级，重试几乎不增加负载，所以不改变崩溃点；故障分支上每次尝试都失败，重试次数原样乘到负载上，所以决定恢复点。日常监控只看得到健康分支，重试的代价藏在故障分支里，这就是 1.3 节「多加重试让日常错误率下降、同时让系统变脆」在模型里的样子。

### 2.4 放大需要时间：放大延迟、触发幅度与持续时间

易损态不是一个开关。Huang 等人的实验表明，系统会不会掉进亚稳态取决于易损程度、触发幅度和触发持续时间三者的组合[[2]](https://www.usenix.org/system/files/osdi22-huang-lexiang.pdf)。

他们在 MongoDB 三副本集群上让客户端维持约 6,200 req/s 的成功请求，超时 3 s，超时后最多重试 4 次，再临时限制主节点的 CPU[[2]](https://www.usenix.org/system/files/osdi22-huang-lexiang.pdf)：

- CPU 减少 78%、持续 10 s：吞吐短暂下降，触发撤掉后很快恢复。
- CPU 减少 80%、持续 10 s：系统再也没有恢复，时延停在 3 s 的超时附近，尝试请求峰值约 20,000 req/s（约为基线的 3 倍），好吞吐下降约 90%，只剩 600 req/s。
- CPU 减少 80%、持续 9 s：恢复。
- 基线负载降到约 4,200 req/s（低约 30%），同样的 80%、10 s 触发：恢复。

2% 的 CPU 差异或 1 s 的持续时间差异，就分开了自愈和亚稳态。论文的解释是重试型放大有一段放大延迟：请求要先等满超时才会重试，放大是在超时之后才开始累积的，延迟长短取决于过载程度和超时设置；超时短有利于掩盖小的瞬时问题，却会让放大更早开始。论文的定理 3 把这一点写成条件：触发期间的放大满足 $`w_L(\Delta t) \cdot w_C(\Delta t) < C_{\text{norm}}/L_{\text{norm}}`$ 时，系统不会进入亚稳态[[2]](https://www.usenix.org/system/files/osdi22-huang-lexiang.pdf)。日常利用率 90% 时，右边只有 1.11，触发期间负载放大和容量退化的乘积只要超过 1.11 就有风险。

对控制器设计来说，这意味着检测和动作要在放大延迟内完成。指标聚合窗口、告警持续时间、人工确认，加起来要短于从过载到「撤掉触发也回不去」的那段时间，[CTL-01](./01-feedback-loop-anatomy.md) 讲的时延预算在这里有了具体的上限。

## 第 3 章 · 常见维持效应：每一种都能写成一个放大系数

维持效应种类很多，估算降载深度时只需要两个数：故障状态下负载被放大了多少（$`w_L`$），容量被压低了多少（$`w_C`$）。下表把常见机制的放大倍数放在一起：

![缓存失效放大 100 倍，五层各试 3 次放大 243 倍](assets/03-metastable-failures/fig-05.svg)

### 3.1 重试放大：层数是指数

单层重试 3 次，最坏情况下每个请求变成 4 次尝试。多层各自重试时，放大是乘积。SRE Book 的例子：后端、前端、JavaScript 三层各重试 3 次（4 次尝试），一个用户动作在数据库上最多变成 $`4^3 = 64`$ 次尝试[[4]](https://sre.google/sre-book/addressing-cascading-failures/)。AWS Builders' Library 的例子是一个五层深的调用栈，原文写作每层三次重试，按 3、9……逐层相乘，数据库在负载下开始失败时负载增加 243 倍，几乎不可能恢复；AWS 的做法是对低成本的控制面和数据面操作只在调用栈的一个点重试[[9]](https://aws.amazon.com/builders-library/timeouts-retries-and-backoff-with-jitter/)。

SRE Book 还逐秒展开过这个过程：后端每个任务上限 10,000 req/s，前端以 10,100 req/s 调用，被拒的 100 req/s 每 1,000 ms 重试一次，后端于是收到 10,200 req/s，重试量从 100 增到 200、300，一次成功的请求越来越少[[4]](https://sre.google/sre-book/addressing-cascading-failures/)。Bronson 等人记录过更极端的情况：一个地理分布式系统为提高日常可靠性加了更多重试和故障转移目标，最坏工作放大超过 100 倍，尽管有覆盖内存、CPU、线程和网络的端到端优先级系统，最终仍在一个只服务百分之几请求的后端上发生了亚稳态故障[[1]](https://sigops.org/s/conferences/hotos/2021/papers/hotos21-s11-bronson.pdf)。

限制 $`w_L`$ 的标准做法是重试预算，几种实现的默认行为各不相同：

- Google 的做法是两层预算：每个请求最多 3 次尝试，每个客户端的重试占比不超过 10%；只有前者时，最坏情况下请求量接近 3 倍，叠加后者一般情况下只有 1.1 倍。后端还会根据请求里携带的已尝试次数直方图判断其他任务是否也过载，必要时返回「过载，不要重试」的错误，只让紧邻被拒绝层的那一层重试[[3]](https://sre.google/sre-book/handling-overload/)。
- gRPC 的重试设计（gRFC A6）用令牌桶限流：每次失败的 RPC 令牌减 1，每次成功加 `tokenRatio`，令牌数不高于 `maxTokens` 的一半时停止重试，提案的配置示例是 `maxTokens` 10、`tokenRatio` 0.1[[10]](https://github.com/grpc/proposal/blob/master/A6-client-retries.md)。按这组示例值推算，长期失败率超过约 9.1% 时令牌持续流失，重试会停下来。
- Envoy 的集群级重试预算按「活跃请求与排队请求之和」的百分比限制并发重试数，`budget_percent` 默认 20%，`min_retry_concurrency` 默认 3[[11]](https://www.envoyproxy.io/docs/envoy/latest/api-v3/config/cluster/v3/circuit_breaker.proto)。因预算或熔断没能重试的请求计入 `upstream_rq_retry_overflow`[[12]](https://www.envoyproxy.io/docs/envoy/latest/configuration/upstream/cluster_manager/cluster_stats)。
- AWS SDK 的 standard 模式带一个重试配额令牌桶，默认最多 3 次尝试（1 次初始请求加最多 2 次重试）；该页说明，按其描述的 2026 版行为，持续的瞬时错误超过约 22% 时配额开始消耗，这套行为在成为默认之前需要设置 `AWS_NEW_RETRIES_2026=true` 显式开启[[13]](https://docs.aws.amazon.com/sdkref/latest/guide/feature-retry-behavior.html)。

预算只看本地信息，也有局限。Brooker 的仿真里，客户端多、每个客户端流量小的时候，熔断式重试会过早跳闸，接近不重试；令牌桶则消耗得不够快，接近固定次数重试[[14]](https://brooker.co.za/blog/2022/02/28/retries.html)。重试预算的参数设计放在 [CTL-07](./07-retry-budget-deadline.md)，本篇只需要它的一个结论：预算把故障分支上的 $`w_L`$ 从 $`r+1`$ 压到 $`1+b`$。

### 3.2 缓存失效与冷缓存：命中率决定放大倍数

旁路缓存（look-aside）的放大倍数是 $`1/(1-h)`$，$`h`$ 是命中率。命中率 90% 时缓存清空，回源量放大 10 倍[[1]](https://sigops.org/s/conferences/hotos/2021/papers/hotos21-s11-bronson.pdf)；命中率 99% 时放大 100 倍[[2]](https://www.usenix.org/system/files/osdi22-huang-lexiang.pdf)。命中率越高，宣称容量与隐藏容量的差距越大。

旁路缓存的维持效应来自填充由应用负责。数据库过载后应用请求超时，超时的查询被当作失败，结果不会写回缓存，命中率于是一直上不来：低命中率导致数据库变慢，数据库变慢又阻止缓存被填满。Bronson 等人给出的对比是：在亚稳态里，填充缓存比服务客户端更要紧，旁路缓存无法实现这个优先级，读穿缓存却很容易，它可以给数据库查询一个宽松的超时，应用放弃了请求，缓存仍然被填上，命中率逐步回升直到系统恢复[[1]](https://sigops.org/s/conferences/hotos/2021/papers/hotos21-s11-bronson.pdf)。

Huang 等人的缓存复现量化了两个参数的影响：请求超时从 1 s 提高到 2 s，同样负载下需要更大的命中率下降才会触发亚稳态；稳态命中率约 95% 的负载比约 80% 的负载更不容易出事，但更高的命中率让系统可以跑在更高的负载上，而那里易损的范围更宽[[2]](https://www.usenix.org/system/files/osdi22-huang-lexiang.pdf)。

冷缓存的来源不只是缓存集群故障。SRE Book 列了新建集群、维护后集群回到服务、任务重启三种情况，并提醒缓存对服务影响很大时，可以超额配置服务，同时确保新加的缓存要么是时延缓存，要么在工程上足够可靠、能安全地充当容量缓存[[4]](https://sre.google/sre-book/addressing-cascading-failures/)。AWS 的经验补了三点：进程内缓存的回源负载与机群规模成正比，部署时整个机群缓存一起清空会造成冷启动突发；外部缓存长时间故障时退回直接调用下游，会给下游带来流量尖峰，AWS 更倾向于用进程内缓存兜底或用降载给发往下游的请求设上限；下游返回错误时也要缓存点东西（负缓存），否则上游会对同一个资源持续请求[[15]](https://aws.amazon.com/builders-library/caching-challenges-and-strategies/)。

### 3.3 超时短于排队时延：服务端在做没人要的工作

第三类维持效应不增加请求数，它让已经接受的工作作废。SRE Book 的例子：客户端给 RPC 设了 10 s 的截止时间，服务端过载到请求在队列里等 11 s 才被线程取走，此时客户端已经放弃，服务端再做就是没人认领的工作。同一章里还有一个队列算例：队列长度是线程数的 10 倍、每个请求处理 100 ms 时，队列满时一个请求要 1.1 s 才处理完，大部分时间花在排队上[[4]](https://sre.google/sre-book/addressing-cascading-failures/)。

AWS 的 David Yanacek 用好吞吐和吞吐的区别讲这件事：吞吐是发给服务端的全部请求，好吞吐是其中没出错、且时延低到客户端还用得上的部分；客户端超时后，服务端在这个请求上做的工作全部浪费，客户端还会重试，过载于是自己形成反馈回路，成为一种稳定状态[[6]](https://aws.amazon.com/builders-library/using-load-shedding-to-avoid-overload/)。对策是从队列取出请求时检查它等了多久，太老的直接丢弃；协议支持时改用后进先出；客户端在请求里带上超时提示，服务端据此低成本地丢掉注定失败的请求[[6]](https://aws.amazon.com/builders-library/using-load-shedding-to-avoid-overload/)。

把这条经验写成不等式：如果队列上限 $`B`$ 满足

$$B \le \mu \cdot \tau$$

那么队列排满时，新接受的请求平均要等约 $`B/\mu`$，不超过客户端超时，服务端处理的请求大多还有人要。超出队列上限的请求被快速拒绝，拒绝的成本远低于处理。

Isaacs 等人在 HotOS 2025 用一个运行示例展示了队列上限的作用：服务端单线程、处理能力 10 req/s，客户端基线 5 req/s、超时 5 s、最多重试 5 次；先以 5 req/s 跑 5 分钟，再以 15 req/s 突增 10 分钟，然后回到 5 req/s 跑 30 分钟。他们的模拟里，队列上限 150 时系统停在故障里，上限 35 时恢复；在生产 RPC 框架上搭的仿真器复现了上限 150 的故障[[7]](https://sigops.org/s/conferences/hotos/2025/papers/hotos25-106.pdf)。按同样的参数用标准库写一个简化的离散事件仿真（超时的请求仍留在队列里被处理，客户端在超时或被拒后立即重试），结果一致：

![队列上限 150 时好吞吐归零，上限 35 时自行恢复](assets/03-metastable-failures/fig-06.svg)

上限 150 时，排满的队列平均要等 15 s，远超 5 s 的超时：突增开始后的 5–10 分钟区间好吞吐只剩 0.3 req/s，突增结束后的 30 分钟里为 0.00 req/s，外部负载已经回到处理能力的一半，系统仍然起不来。上限 35 时，排满也只等约 3.5 s：突增期间两个 5 分钟区间的好吞吐是 9.8 和 10.0 req/s（平均 9.88），接近处理能力，多出的请求被快速拒绝；突增结束后好吞吐 5.08 req/s，各区间在 4.9 到 5.2 之间，最后 10 分钟 5.00 req/s，与外部负载持平。这里 $`\mu\tau = 10 \times 5 = 50`$；10 个随机种子下结论相同，上限取 50 时 10 次都恢复，取 80 时 10 次都没有恢复。Bronson 等人在过载时的策略调整里也列了缩小内部队列这一项[[1]](https://sigops.org/s/conferences/hotos/2021/papers/hotos21-s11-bronson.pdf)。

### 3.4 连接风暴、慢错误路径、GC 与链路失衡

其余几类维持效应各有特点，放在一起看：

- **连接风暴**：大量客户端同时重建连接或重试，第 5.3 节的 AWS 2021 事件就是从连接活动激增开始的[[16]](https://aws.amazon.com/message/12721/)。同步是风暴的放大器：所有失败的调用退避到同一时刻，重试时又制造一次过载，加抖动可以把重试分散开[[9]](https://aws.amazon.com/builders-library/timeouts-retries-and-backoff-with-jitter/)。Brooker 在一个 100 个客户端争用同一行数据的模拟里，给指数退避加上抖动后，调用次数减少了一半以上[[17]](https://aws.amazon.com/blogs/architecture/exponential-backoff-and-jitter/)。AWS 的做法是在构建系统时考虑给所有定时器、周期任务和其他延迟工作加一些抖动[[9]](https://aws.amazon.com/builders-library/timeouts-retries-and-backoff-with-jitter/)。
- **慢错误路径**：成功路径通常被优化到极致，失败路径却为调试方便而写：抓调用栈、反查客户端 DNS、写本地磁盘、发到集中日志。触发让系统缺少错误处理用到的任何一种资源时，错误处理会让短缺更严重。对策是快速错误路径：错误交给专门的日志线程，经由有界无锁队列，队列满了只计数；调用栈这类昂贵信息按采样记录[[1]](https://sigops.org/s/conferences/hotos/2021/papers/hotos21-s11-bronson.pdf)。Huang 等人表中的 SPF2 事件正是反例：上一次事件（SPF1）之后加在错误路径上的大量日志，在 SPF2 中抬高了每次重试的成本[[2]](https://www.usenix.org/system/files/osdi22-huang-lexiang.pdf)。
- **GC 与内存压力**：这是容量退化放大的典型。Twitter 的峰值压测里，高队列长度带来内存压力和更多 GC，GC 拖慢请求处理，处理变慢又让队列更长；第二轮降载期间（第 106–118 分钟），负载比第 40 分钟时低 20% 以上，GC 却更忙，队列长度高出 50% 以上，成功率仍在下降，直到运维重启服务。复现实验里，JVM 最大堆从 256MB 提高到 384MB 能降低易损程度，但不能消除亚稳态[[2]](https://www.usenix.org/system/files/osdi22-huang-lexiang.pdf)。SRE Book 把同一现象称为 GC 死亡螺旋：CPU 少了，请求变慢，内存占用增加，GC 更多，CPU 更少[[4]](https://sre.google/sre-book/addressing-cascading-failures/)。
- **链路失衡**：Bronson 等人记录的一例难以诊断的故障，聚合链路中一条拥塞后，连接池「最近使用优先」的策略让高时延链路上的连接排到最前面，后续查询大多走这条链路；问题困扰了两年多，多次被提前宣布修复，最后的修复是改连接池策略的一行代码[[1]](https://sigops.org/s/conferences/hotos/2021/papers/hotos21-s11-bronson.pdf)。
- **健康检查**：一半任务在启动、另一半因过载即将被健康检查杀掉时，健康检查本身就在维持故障；SRE Book 的建议是区分进程健康检查和服务健康检查，必要时临时关掉健康检查让系统稳定下来[[4]](https://sre.google/sre-book/addressing-cascading-failures/)。

## 第 4 章 · 恢复：降载深度、断开反馈与逐级放量

从亚稳态里出来需要的降载幅度，往往比直觉大一个量级，而且要按当前还能用的容量去算。这一章给出估算方法和一个恢复控制器的设计。

### 4.1 降载深度怎么估

把 2.3 节的恢复负载换成值班时能拿到的量：

$$L_{\text{recover}} = \frac{C_{\text{now}}}{w_L \cdot w_C}, \qquad s^{*} = 1 - \frac{L_{\text{recover}}}{L_{\text{now}}}$$

$`C_{\text{now}}`$ 是此刻真正能工作的容量，即健康实例数乘以单实例在当前条件下的处理能力；$`w_L`$ 是故障状态下每个外部请求变成多少次尝试，可以直接用「尝试数 ÷ 外部请求数」的实测值；$`w_C`$ 是容量退化倍数，冷缓存时可以用回源放大 $`1/(1-h)`$ 折算。$`s^{*}`$ 是最小降载深度。

这个式子把 Huang 等人的定理 2 从「正常容量」换成了「当前容量」[[2]](https://www.usenix.org/system/files/osdi22-huang-lexiang.pdf)。区别在 SRE Book 的例子里最明显：服务在 10,000 req/s 健康，在 11,000 req/s 因崩溃进入级联；把负载降到 9,000 几乎肯定止不住崩溃，因为此时只有一小部分服务器健康到能处理请求，若只有 10% 健康，请求量要降到约 1,000 req/s 系统才能稳定下来[[4]](https://sre.google/sre-book/addressing-cascading-failures/)。降到 9,000 只砍了 18.2%，需要的是 90.9%。

![从亚稳态出来，要砍掉 46% 到 91% 的负载](assets/03-metastable-failures/fig-07.svg)

几个场景按同一个式子算：

| 场景 | 当前负载 | $`C_{\text{now}}`$ | $`w_L \cdot w_C`$ | 恢复负载 | 降载深度 |
|---|---|---|---|---|---|
| HotOS 重试例 | 280 req/s | 300 req/s | 2 | 150 req/s | 46.4% |
| 示意模型，重试 3 次 | 900 req/s | 1,000 req/s | 4 | 250 req/s | 72.2% |
| 同上，再留 20% 余量 | 900 req/s | 1,000 req/s | 4 | 200 req/s | 77.8% |
| 同上，半数实例已失效 | 900 req/s | 500 req/s | 4 | 125 req/s | 86.1% |
| 冷缓存（数据库 300 req/s） | 2,800 req/s | 300 req/s | 1 | 300 req/s | 89.3% |
| SRE Book，10% 实例健康 | 11,000 req/s | 1,000 req/s | 1 | 1,000 req/s | 90.9% |

冷缓存一行把数据库当作瓶颈，命中率为 0 时每个请求都回源，所以直接用数据库容量作 $`C_{\text{now}}`$。SRE Book 一行里，崩溃状态的容量退化已经体现在 10% 的健康比例中。20% 余量是建议值，用来吸收 $`C_{\text{now}}`$ 和 $`w_L`$ 的估计误差。

SRE Book 对整个服务都在崩溃重启循环的情况给出的建议更激进：只放行大约 1% 的流量[[4]](https://sre.google/sre-book/addressing-cascading-failures/)。Huang 等人观察到，不理解维持效应时很难知道负载要降多少，结果是缓解时间拉长，还要追加重启服务器之类的破坏性步骤[[2]](https://www.usenix.org/system/files/osdi22-huang-lexiang.pdf)。先算一个数，再执行降载，比一轮一轮试探快。

### 4.2 为什么扩容常常没用

Huang 等人总结了两条恢复路线：降载，把负载降到 $`C_{\text{stable}}`$ 以下；或者抬高 $`C_{\text{stable}}`$，方法是改策略压低放大倍数，或者加容量[[2]](https://www.usenix.org/system/files/osdi22-huang-lexiang.pdf)。加容量在亚稳态里常常行不通，有五个原因。

第一，需要的倍数太大。只靠扩容逃离故障分支，容量要超过 $`\lambda \cdot w_L`$。示意模型在 900 req/s、重试 3 次时需要 3.6 倍容量；同样的负载，如果有 10% 的重试预算，0.99 倍就够了，也就是现有容量已经足够自愈。Huang 等人也指出，对大系统和大放大倍数，自动扩缩成本极高，99% 命中率的缓存丢失意味着 100 倍放大[[2]](https://www.usenix.org/system/files/osdi22-huang-lexiang.pdf)。

第二，重新配置本身要消耗容量。除非有状态系统专门设计成零影响扩缩，否则扩容会在短期内降低容量，现有成员要在正常负载之外做状态迁移和元数据更新[[1]](https://sigops.org/s/conferences/hotos/2021/papers/hotos21-s11-bronson.pdf)。

第三，控制面也在故障里。DynamoDB 2015 年的事件中，元数据服务负载太高，扩容所需的管理请求无法成功，几次尝试失败后才决定暂停对元数据服务的请求[[5]](https://aws.amazon.com/message/5467D2/)。

第四，新实例是冷的。进程刚启动时要初始化、建连接，Java 还有 JIT 和类加载，带缓存的服务在缓存填满前每个请求都更贵[[4]](https://sre.google/sre-book/addressing-cascading-failures/)；进程内缓存的回源负载随机群规模增长，扩容反而带来更多回源[[15]](https://aws.amazon.com/builders-library/caching-challenges-and-strategies/)。

第五，新实例可能被健康检查杀掉，或者刚就绪就被打满。SRE Book 的判断是，服务进入死亡螺旋后增加资源可能不足以恢复[[4]](https://sre.google/sre-book/addressing-cascading-failures/)。AWS 的经验是降级期间最不该做的事就是缩小机群，负载均衡器的健康检查请求要排在最高优先级[[6]](https://aws.amazon.com/builders-library/using-load-shedding-to-avoid-overload/)。

扩容什么时候有用：先把负载降到恢复负载以下、控制面恢复响应之后，扩容可以抬高隐藏容量，让放量走得更快。DynamoDB 2015 的顺序正是这样：先暂停请求，再加容量，再放回负载[[5]](https://aws.amazon.com/message/5467D2/)。扩缩控制环本身的时延构成见 [CTL-09](./09-autoscaling-loops.md)。

### 4.3 断开反馈：先让回路增益降到 1 以下

降载压低的是输入，断开反馈压低的是回路增益。两者配合时，需要的降载深度会小很多：在 4.1 节的式子里，把 $`w_L`$ 从 4 压到 1.1，示意模型的恢复负载就从 250 升到 909 req/s。常见的断开手段：

- **关掉或收紧重试**：开启每客户端重试预算，被拒绝时返回「过载，不要重试」，只在紧邻被拒绝层的那一层重试[[3]](https://sre.google/sre-book/handling-overload/)，或者只在调用栈的一个点重试[[9]](https://aws.amazon.com/builders-library/timeouts-retries-and-backoff-with-jitter/)。
- **给重试更低的优先级**：Bronson 等人指出，在重试例子里给重试查询更低的优先级，新的用户请求会优先成功，重试随之消失，回路就断了[[1]](https://sigops.org/s/conferences/hotos/2021/papers/hotos21-s11-bronson.pdf)。
- **过载时切换排队策略**：改用后进先出让一部分请求赶上截止时间，缩小内部队列，必要时关掉故障转移[[1]](https://sigops.org/s/conferences/hotos/2021/papers/hotos21-s11-bronson.pdf)；丢弃排队超时的请求、按截止时间提示提前放弃[[6]](https://aws.amazon.com/builders-library/using-load-shedding-to-avoid-overload/)；沿调用链传播截止时间，下游可以在上游已经放弃时立即停止[[4]](https://sre.google/sre-book/addressing-cascading-failures/)。
- **区分持续过载和瞬时尖峰**：Bronson 等人推荐的判据是滑动窗口内的最小排队时延，类似 CoDel；窗口内最小值很小，说明队列曾经排空，只是一次可控的尖峰；整个窗口内最小值都很大，才切换到最大化好吞吐的策略[[1]](https://sigops.org/s/conferences/hotos/2021/papers/hotos21-s11-bronson.pdf)。

这些手段多数会引入模式切换。Brooker 的提醒是，过载时切换策略会带来难以推理的模式行为[[8]](https://brooker.co.za/blog/2021/05/24/metastable.html)；SRE Book 也提醒，复杂的降级逻辑可能在不该触发时触发，或者在错误的时刻进入反馈循环，要有办法快速关掉或调参[[4]](https://sre.google/sre-book/addressing-cascading-failures/)。实践中更稳的做法是让断开动作本身简单：一个全局开关把重试次数置 0，一个开关打开降载，二者都有明确的退出条件。弃载控制器的参数设计见 [CTL-06](./06-load-shedding.md)。

### 4.4 排空与逐级放量

降到恢复负载以下以后，还有两件事：把积压排空，把流量放回来。

FIFO 积压的排空时间是 $`T = Q/(\mu - \lambda')`$，$`\lambda'`$ 是降载后的到达率。仿真里 150 个积压请求在 $`\mu = 10`$、$`\lambda' = 5`$ 时约 30 s 排空；示意模型里 20,000 个积压请求在 $`\mu = 1000`$、$`\lambda' = 200`$ req/s 时约 25 s 排空。问题在于这些积压请求大多已经超时，排空它们本身就是无效工作，更好的做法是按排队时间直接丢弃。异步系统的积压更难处理：AWS 的例子里，一小时的处理中断在恢复后需要两倍容量再跑一小时才能追上；30 分钟里积压的消息若是消费端容量的 10 倍，要 300 分钟才能处理完，所以 AWS 关注消息在队列里的年龄，并单独度量首次投递的消息年龄[[18]](https://aws.amazon.com/builders-library/avoiding-insurmountable-queue-backlogs/)。

放量是恢复控制器里最容易做错的一步。SRE Book 给出的顺序是：处理触发条件；把负载降到崩溃停止为止；让大部分服务器恢复健康；逐步加回负载，让缓存预热、连接建立[[4]](https://sre.google/sre-book/addressing-cascading-failures/)。Facebook 2010 年的事件也是在数据库恢复、根因修复之后「慢慢地」把用户放回网站[[19]](https://engineering.fb.com/2010/09/23/uncategorized/more-details-on-today-s-outage/)。

每一档放多少，可以用恢复负载的式子倒推。以冷缓存为例，数据库容量 300 req/s，按 80% 利用率给数据库留余量（建议值），每一档允许的负载是 $`0.8 \times 300/(1-h)`$：

| 缓存命中率 | 允许负载 |
|---|---|
| 0% | 240 req/s |
| 50% | 480 req/s |
| 80% | 1,200 req/s |
| 90% | 2,400 req/s |

要把 2,800 req/s 全部放回来，命中率需要回到 91.4%。这张表把放量的步长和特征指标绑在一起：命中率回到上一档，才放下一档。重试类故障的特征指标换成排队时延和重试占比。每一档的观察时间不短于放大延迟加上指标聚合窗口，否则控制器看到的是上一档的状态。放回流量时同样要加抖动，避免所有客户端同时重连[[17]](https://aws.amazon.com/blogs/architecture/exponential-backoff-and-jitter/)。

![先断反馈再降载，排空之后按特征指标逐级放量](assets/03-metastable-failures/fig-08.svg)

### 4.5 提前找到易损区

隐藏容量在正常运行时很难测，因为它由系统在故障状态下的行为决定[[1]](https://sigops.org/s/conferences/hotos/2021/papers/hotos21-s11-bronson.pdf)。有四种可操作的方法。

第一，压测推到远超拐点。AWS 的经验是，没把服务压到崩溃点并远远超过它，就假定服务会以最糟糕的方式失效；理想结果是好吞吐在接近满载时进入平台，继续加压也保持平稳；也可以保持负载不变、逐步摘掉测试环境里的服务器来抬高单实例负载[[6]](https://aws.amazon.com/builders-library/using-load-shedding-to-avoid-overload/)。SRE Book 还加了一个问题：组件进入降级模式后，能否在没有人工干预的情况下退出[[4]](https://sre.google/sre-book/addressing-cascading-failures/)。

第二，注入触发测维持效应。Bronson 等人给出的测量方法：在某个负载水平下施加一个让特征指标尖峰的触发，如果系统不经干预就平静下来，这个负载就在隐藏容量以下[[1]](https://sigops.org/s/conferences/hotos/2021/papers/hotos21-s11-bronson.pdf)。Huang 等人的复现把触发幅度和持续时间做成网格，画出稳态、易损态、亚稳态三个区域[[2]](https://www.usenix.org/system/files/osdi22-huang-lexiang.pdf)。缓存系统要在禁用缓存的条件下压测[[15]](https://aws.amazon.com/builders-library/caching-challenges-and-strategies/)。

第三，先建模再压测。Isaacs 等人的工具链依次是连续时间马尔可夫链（秒级）、离散事件仿真（分钟级）、生产 RPC 框架上的仿真器（小时级），最后才是真实系统压测；运维人员反馈，能按需诱发一次亚稳态故障本身就有价值，所以工具输出单独一组预测会失败的配置和负载设置，交给已有的压测脚本[[7]](https://sigops.org/s/conferences/hotos/2025/papers/hotos25-106.pdf)。本篇 `calc/03.py` 里的不动点模型和仿真是这条链路上最便宜的两级。

第四，承认小规模测试的局限。回路强度受随规模变化的常数影响，小规模压测不能证明全规模不会出问题；Bronson 等人提到的替代方案是在生产中把流量重新平衡到一部分基础设施上做压测，同一套工具在真出事时也能用来把目标集群排空[[1]](https://sigops.org/s/conferences/hotos/2021/papers/hotos21-s11-bronson.pdf)。

## 第 5 章 · 典型故障与公开事故：配置自修复回路、元数据重试与内部网络连接风暴

三起公开事故的复盘都没有用「亚稳态」这个词，下面按原文描述机制，再对照第 1–4 章的模型。

### 5.1 【公开事故】Facebook 2010-09-23：自动修复配置的系统把数据库锁在反馈环里

Facebook 工程博客的说明里，这次事故让网站约 2.5 小时无法访问，是此前四年多里最严重的一次。机制按原文是这样的：有一个自动系统检查缓存中的配置值，发现无效就从持久存储取新值替换。当天持久存储里的一个配置值被改成了一个会被判为无效的值，于是每个客户端都看到了无效值并尝试修复，修复要查询一个数据库集群，这个集群很快被每秒几十万次查询压垮。更糟的是，客户端查询数据库出错时会把错误当作无效值，删掉对应的缓存键，所以原始问题修好以后查询流仍在继续，数据库处理不了一部分请求，就会给自己招来更多请求[[19]](https://engineering.fb.com/2010/09/23/uncategorized/more-details-on-today-s-outage/)。

停止反馈的办法代价很大：停掉发往这个数据库集群的全部流量，也就是关掉网站；数据库恢复、根因修复之后，再慢慢放用户回来。事后他们暂时关掉了自动修正配置值的系统，并在探索能更从容处理反馈回路和瞬时尖峰的新设计[[19]](https://engineering.fb.com/2010/09/23/uncategorized/more-details-on-today-s-outage/)。

对照模型：触发是一个被判为无效的配置值；维持效应是「出错 → 删缓存键 → 更多查询」，它同时放大了请求数，又让缓存命中率回不来；复盘原文明确写了原始问题修好以后查询流仍在继续，符合第 1 章的定义。恢复所用的降载深度是 100%，再加逐级放量。Bronson 等人观察到，亚稳态的根因常常是那些提高效率或可靠性的功能[[1]](https://sigops.org/s/conferences/hotos/2021/papers/hotos21-s11-bronson.pdf)，这起事故是一个例子：自动修复本意是处理瞬时的缓存问题，复盘原文说它在持久存储本身无效时就不再成立[[19]](https://engineering.fb.com/2010/09/23/uncategorized/more-details-on-today-s-outage/)。

### 5.2 【公开事故】DynamoDB 2015-09-20：元数据服务被重试压住，扩容要先暂停请求

AWS 的事件总结写明了机制[[5]](https://aws.amazon.com/message/5467D2/)：DynamoDB 的存储服务器要定期向内部元数据服务确认自己负责哪些分区（成员关系），取不到就重试，并暂时不接受请求。此前几个月，客户大量使用全局二级索引，一些存储服务器的成员列表显著变大，元数据服务处理部分请求的时间已经接近存储服务器允许的时限，而这个维度没有足够细的监控，元数据服务也没有为这些更重的请求分配足够容量。

当天凌晨 2:19（PDT）发生了一次短暂的网络中断，一批存储服务器同时请求成员数据，同时到来的大请求让处理更慢，超过了时限；这些服务器续约失败，下线并重试；元数据服务负载升高后，没有受网络中断影响、只是按正常节奏续约的服务器也开始失败、下线；下线的服务器继续重试，让元数据服务的负载保持在高位。到 2:37，客户请求的错误率超过此前 3 年的任何水平，最终稳定在约 55%[[5]](https://aws.amazon.com/message/5467D2/)。

![DynamoDB 2015：暂停请求之后才扩得了容量](assets/03-metastable-failures/fig-09.svg)

恢复过程正好对应第 4 章的顺序。一开始无法给元数据服务加容量，因为负载太高，管理请求无法成功；几次失败后，5:06 决定暂停对元数据服务的请求，重试活动下降，负载大部分解除，随后加上了可观的容量，再重新启用请求、把存储服务器放回客户请求路径、恢复正常负载；7:10 错误率降到大多数客户和依赖 DynamoDB 的 AWS 服务可以恢复正常的水平[[5]](https://aws.amazon.com/message/5467D2/)。从网络中断到恢复共 4 小时 51 分钟，其中暂停请求之前用了 2 小时 47 分钟。下游的 EC2 Auto Scaling 在 7:10 之后还在处理事件期间积压的扩缩任务，到 10:52 才全部完成，又过了 3 小时 42 分钟[[5]](https://aws.amazon.com/message/5467D2/)。Huang 等人把这起事件列为负载突增与网络中断触发、重试与级联下线维持、靠暂停元数据操作和扩容缓解的亚稳态故障[[2]](https://www.usenix.org/system/files/osdi22-huang-lexiang.pdf)。

AWS 列出的改进项可以逐条翻译成控制设计：提高元数据服务容量（抬高隐藏容量）；监控成员列表大小这类性能维度（补上特征指标）；降低存储节点请求成员数据的频率、延长允许的处理时间（降低 $`w_L`$、推迟放大开始）；把元数据服务分成多个实例，各自只服务一部分存储机群（缩小爆炸半径）。另一个细节和 3.3 节呼应：控制台登录依赖一个调用 DynamoDB 的 API，这个调用超时设得很长，它其实不需要成功，登录却被阻塞几十秒；AWS 的结论是这个调用本该快速失败、让登录继续[[5]](https://aws.amazon.com/message/5467D2/)。

### 5.3 【公开事故】AWS us-east-1 2021-12-07：内部网络连接风暴与没能退避的客户端

AWS 的总结[[16]](https://aws.amazon.com/message/12721/)先交代了背景：大部分 AWS 服务和全部客户应用运行在主网络上，监控、内部 DNS、授权服务和部分 EC2 控制面运行在一个内部网络上，两者通过多组网络设备互联。太平洋时间 7:30，一个为主网络上某项 AWS 服务扩容的自动化活动，触发了内部网络里大量客户端的意外行为，连接活动激增，压垮了两张网络之间的设备，通信出现延迟；延迟让这些服务的时延和错误增加，又带来更多的连接尝试和重试，最终形成持续的拥塞。

恢复的难点在信号和执行器两侧。拥塞立刻影响了运维团队的实时监控数据，团队只能靠日志判断；他们先把内部 DNS 流量移出拥塞路径，9:28 完成，DNS 错误恢复，但拥塞没有消除。随后的动作包括把最大的流量来源隔离到专用设备、停掉一些网络流量大的服务、上线额外的网络容量；推进缓慢的原因是监控受损、内部部署系统也受影响，以及团队不想影响仍在正常运行的负载。拥塞在 13:34 明显好转，网络设备在 14:22 全部恢复[[16]](https://aws.amazon.com/message/12721/)，距触发 6 小时 52 分钟。

在根因说明里，AWS 写到这些网络客户端有经过充分测试的退避行为，本来就是为了让系统从这类拥塞中恢复，但一个潜伏问题让它们在这次事件中没有充分退避；这段代码在生产中运行了很多年，是自动扩容活动触发了以前没有观察到的行为[[16]](https://aws.amazon.com/message/12721/)。改进项是立即停用触发事件的扩容活动、预计在之后两周内部署修复，并已部署保护网络设备的额外配置。下游恢复同样带着积压：为降低网络设备负载，运维在 12:35 停掉 EventBridge 的事件投递，14:35 重新启用，投递时延到 18:40 才回落[[16]](https://aws.amazon.com/message/12721/)。

对照模型：复盘原文写出了「延迟 → 更多连接尝试和重试 → 持续拥塞」这条回路，护栏（退避）在设计上存在、在这次事件中失效；恢复动作是隔离最大流量来源和停掉部分服务（定向降载）、加网络容量（抬高容量）。OSDI 2022 把这起事件列入亚稳态故障表，维持效应记为重试，并在定义维持效应时用它作例子[[2]](https://www.usenix.org/system/files/osdi22-huang-lexiang.pdf)。复盘原文没有说明触发撤销（停用扩容活动）与拥塞消退之间的先后，本文不据此推断它在哪个时刻进入了维持状态。

### 5.4 【示意】发布清空进程内缓存，回源把数据库压在原地

以下为按机制构造的示意场景，数字为算例。

一个读服务用进程内旁路缓存，稳态命中率 90%，后端数据库能承受 300 req/s，外部负载 2,800 req/s，宣称容量 3,000 req/s，日常利用率 93%。一次发布把全部实例在几分钟内重启完，进程内缓存一起清空。命中率掉到 0，2,800 req/s 全部回源，数据库时延升到超过应用 1 s 的查询超时，查询结果写不回缓存，命中率一直起不来。发布本身没有问题，回滚也不会改变什么，因为回滚同样是一次重启。

值班人员先尝试扩容应用实例，数据库负载反而更高：新实例同样是空缓存，进程内缓存的回源负载与实例数成正比（4.2 节第四条）。按 4.1 节的式子，恢复负载是数据库容量 300 req/s，降载深度 89.3%；按 80% 留余量，先只放行 240 req/s，按 4.4 节的表在命中率回到 50%、80%、90% 时分别放到 480、1,200、2,400 req/s，命中率到 91.4% 再放回全部负载。

事后的改进项落在维持效应上：发布改为分批重启并在每批之间等待命中率恢复；缓存填充改成读穿方式，并给回源查询一个比应用超时更宽松的时限，即使应用放弃了请求，缓存也会被填上[[1]](https://sigops.org/s/conferences/hotos/2021/papers/hotos21-s11-bronson.pdf)；同一个键的并发回源合并成一个请求[[15]](https://aws.amazon.com/builders-library/caching-challenges-and-strategies/)；压测加上禁用缓存的场景。

## 第 6 章 · Runbook：判断是否进入亚稳态、算降载深度、断开反馈与放量

以下阈值是起点建议，按服务的基线调整。指标名以 Envoy 为例，其他代理换成对应指标；`9901` 是常见的 Envoy 管理端口示例，以实际配置为准。

- [ ] **1. 判定是否亚稳态**：对照两个时间点，触发撤销（回滚完成、突增结束、网络恢复）的时间和特征指标开始回落的时间。触发撤销后 10 分钟，错误率仍高于基线 5 倍、排队时延或超时率没有下降趋势，则按亚稳态处理，停止继续寻找新的触发。
- [ ] **2. 量重试占比**：`curl -s 'http://127.0.0.1:9901/stats?filter=upstream_rq_(retry|total)$'`，或 PromQL `sum(rate(envoy_cluster_upstream_rq_retry[1m])) / sum(rate(envoy_cluster_upstream_rq_total[1m]))`。重试占比超过 10% 视为重试正在放大负载，记下尝试数与外部请求数之比作为 $`w_L`$。
- [ ] **3. 看重试预算是否在起作用**：`upstream_rq_retry_overflow` 在增长说明预算或重试熔断已经在拦截重试[[12]](https://www.envoyproxy.io/docs/envoy/latest/configuration/upstream/cluster_manager/cluster_stats)；它为 0 而重试占比超过 20%，说明两者都没有限住重试。Envoy 未配置 `retry_budget` 时只有 `max_retries` 熔断（默认 3 个并发重试），配置后 `budget_percent` 默认 20%[[11]](https://www.envoyproxy.io/docs/envoy/latest/api-v3/config/cluster/v3/circuit_breaker.proto)。处置：进入第 7 条。
- [ ] **4. 比较排队时延与超时**：服务端排队时延的 p50 超过客户端超时，说明服务端处理的请求大多已经没人要。处置：打开「排队超过超时即丢弃」，或临时把队列上限降到 $`\mu \cdot \tau`$ 以下。
- [ ] **5. 比较好吞吐与吞吐**：好吞吐（未超时、未出错的完成数）低于吞吐的 50%，说明服务端在做无效工作。处置：优先执行第 4、7 条，再考虑降载。
- [ ] **6. 查缓存命中率与回源量**：命中率比基线低 10 个百分点以上，且回源速率（req/s）超过数据库容量，按冷缓存处理，$`w_C`$ 取 $`1/(1-h)`$ 相对基线的倍数。处置：用第 11 条的命中率阶梯放量。
- [ ] **7. 断开反馈**：先把重试次数置 0 或打开预算（Envoy 集群 `circuit_breakers.thresholds.retry_budget`，gRPC 服务配置 `retryThrottling`），被拒绝时返回不可重试的过载错误。预期效果：几分钟内重试占比降到 10% 以下，$`w_L`$ 接近 1.1。
- [ ] **8. 算降载深度**：`python3 -c 'L=900; C=1000*0.5; w=4; t=C/w*0.8; print(round(t), round((1-t/L)*100,1))'`，其中 `C` 用健康实例数乘单实例实测好吞吐，`w` 用第 2、6 条实测的 $`w_L \cdot w_C`$，0.8 是 20% 余量。输出就是目标负载和降载百分比。
- [ ] **9. 执行降载**：按目标负载一次降到位，不分多轮试探。先丢低优先级流量（爬虫、预取、批处理），不够再按比例拒绝。服务整体在崩溃重启循环时，只放行约 1% 的流量[[4]](https://sre.google/sre-book/addressing-cascading-failures/)。
- [ ] **10. 修触发、再扩容**：负载降到目标以下、控制面恢复响应以后，再回滚或扩容；扩容前确认新实例的缓存预热方式，避免回源随实例数增长。降载 15 分钟后特征指标仍未回落，重新检查第 2、6 条的 $`w_L \cdot w_C`$ 是否估低了。
- [ ] **11. 逐级放量**：每档负载不超过上一档的 2 倍，每档至少观察「放大延迟 + 2 个指标窗口」；进入下一档的条件是特征指标（排队时延、超时率、重试占比、命中率）回到基线的 1.2 倍以内。客户端重连和重试都要带抖动。
- [ ] **12. 复盘落到维持效应**：记录触发、维持效应、$`w_L`$、$`w_C`$、恢复负载和实际降载深度；行动项至少一条是降低放大倍数（重试预算、单点重试、有界队列、读穿缓存、快速错误路径），并补一个能在压测中诱发同类故障的触发注入用例。

## 延伸阅读

- 📎 [CTL-01｜控制论底座｜反馈回路解剖：传感、控制器与执行器，时延、增益、死区与迟滞](./01-feedback-loop-anatomy.md)：回路要素、增益和迟滞的一般定义，本篇的维持效应是其中的正反馈特例。
- 📎 [CTL-02｜控制论底座｜排队论给控制器的约束：利特尔定律、利用率拐点、尾延迟放大与滞后信号](./02-queueing-for-controllers.md)：为什么排队时延比 CPU 利用率更早反映过载，它是本篇特征指标的来源。
- 📎 [CTL-04｜控制论底座｜控制器振荡与稳定性：采样周期、PID 与积分饱和、抖动抑制与多控制器互扰](./04-oscillation-stability.md)：放量控制器的步长和观察窗口选得不好，会在恢复期来回振荡。
- 📎 [CTL-06｜过载与准入｜弃载：自适应 LIFO 与 CoDel、优先级与按成本弃载、弃载点选在哪一层](./06-load-shedding.md)：第 4 章降载动作的控制器设计。
- 📎 [CTL-07｜过载与准入｜重试预算与截止时间传播：重试放大算术、客户端自适应限流与 deadline 透传](./07-retry-budget-deadline.md)：重试预算和 deadline 透传的参数设计。
- 📎 [CTL-09｜伸缩与编排｜自动扩缩控制环：HPA 算法与稳定窗口、KEDA 事件驱动、节点扩缩时延与冷启动](./09-autoscaling-loops.md)：扩容为什么常常来不及，时延由哪几段组成。
- 📎 [CTL-20｜算力与流量护栏｜全局切流作为控制器：切流速率、缓存冷启动、惊群与切回的迟滞](./20-global-traffic-shift-control.md)：切流把冷缓存和连接风暴带到目标区域。
- 📎 [SRE-15｜韧性｜依赖治理：超时、重试预算、熔断、降级与亚稳态故障](https://zyaochen.github.io/sre-runbook/15-dependency-governance/)：亚稳态的原则、OSDI 2022 的统计和 Slack、Roblox 两起事故。
- 📎 [SRE-10｜地基｜容量与过载：排队论、利用率与压测](https://zyaochen.github.io/sre-runbook/10-capacity-overload/)：压测方法与容量目标。
- 📎 [DATA-04｜存储引擎｜连接池、执行计划与雪崩保护：Little 定律算池容量、统计失真、计划跳变与 SQL 熔断](https://zyaochen.github.io/sre-data/04-pool-slowquery-overload/)：第 4 章讲数据库连接池上的亚稳态循环与双端超时。
- 📎 [DATA-14｜缓存与流存储｜内存缓存高可用：Redis 单线程阻塞、大 Key/热 Key、穿透击穿雪崩、fork 写时拷贝与槽迁移](https://zyaochen.github.io/sre-data/14-redis-cache-anomalies/)：缓存击穿、雪崩与回源保护的工程细节。

## 参考文献

[1] Nathan Bronson, Abutalib Aghayev, Aleksey Charapko, Timothy Zhu. Metastable Failures in Distributed Systems. HotOS (2021) [https://sigops.org/s/conferences/hotos/2021/papers/hotos21-s11-bronson.pdf](https://sigops.org/s/conferences/hotos/2021/papers/hotos21-s11-bronson.pdf)

[2] Lexiang Huang, Matthew Magnusson, Abishek Bangalore Muralikrishna, Salman Estyak, Rebecca Isaacs, Abutalib Aghayev, Timothy Zhu, Aleksey Charapko. Metastable Failures in the Wild. USENIX OSDI (2022) [https://www.usenix.org/system/files/osdi22-huang-lexiang.pdf](https://www.usenix.org/system/files/osdi22-huang-lexiang.pdf)

[3] Google. Site Reliability Engineering, Chapter 21: Handling Overload (online edition, 2016) [https://sre.google/sre-book/handling-overload/](https://sre.google/sre-book/handling-overload/)

[4] Google. Site Reliability Engineering, Chapter 22: Addressing Cascading Failures (online edition, 2016) [https://sre.google/sre-book/addressing-cascading-failures/](https://sre.google/sre-book/addressing-cascading-failures/)

[5] AWS. Summary of the Amazon DynamoDB Service Disruption and Related Impacts in the US-East Region (2015) [https://aws.amazon.com/message/5467D2/](https://aws.amazon.com/message/5467D2/)

[6] David Yanacek. Using load shedding to avoid overload. Amazon Builders' Library (2019) [https://aws.amazon.com/builders-library/using-load-shedding-to-avoid-overload/](https://aws.amazon.com/builders-library/using-load-shedding-to-avoid-overload/)

[7] Rebecca Isaacs, Peter Alvaro, Rupak Majumdar, Kiran-Kumar Muniswamy-Reddy, Mahmoud Salamati, Sadegh Soudjani. Analyzing Metastable Failures. HotOS (2025) [https://sigops.org/s/conferences/hotos/2025/papers/hotos25-106.pdf](https://sigops.org/s/conferences/hotos/2025/papers/hotos25-106.pdf)

[8] Marc Brooker. Metastability and Distributed Systems. Marc's Blog (2021) [https://brooker.co.za/blog/2021/05/24/metastable.html](https://brooker.co.za/blog/2021/05/24/metastable.html)

[9] Marc Brooker. Timeouts, retries, and backoff with jitter. Amazon Builders' Library (2019) [https://aws.amazon.com/builders-library/timeouts-retries-and-backoff-with-jitter/](https://aws.amazon.com/builders-library/timeouts-retries-and-backoff-with-jitter/)

[10] Noah Eisen, Eric Gribkoff. gRFC A6: gRPC Retry Design (last updated 2024) [https://github.com/grpc/proposal/blob/master/A6-client-retries.md](https://github.com/grpc/proposal/blob/master/A6-client-retries.md)

[11] Envoy Project. config.cluster.v3.CircuitBreakers: Thresholds and RetryBudget (latest docs, 2026) [https://www.envoyproxy.io/docs/envoy/latest/api-v3/config/cluster/v3/circuit_breaker.proto](https://www.envoyproxy.io/docs/envoy/latest/api-v3/config/cluster/v3/circuit_breaker.proto)

[12] Envoy Project. Cluster manager statistics (latest docs, 2026) [https://www.envoyproxy.io/docs/envoy/latest/configuration/upstream/cluster_manager/cluster_stats](https://www.envoyproxy.io/docs/envoy/latest/configuration/upstream/cluster_manager/cluster_stats)

[13] AWS. AWS SDKs and Tools Reference Guide: Retry behavior (2026) [https://docs.aws.amazon.com/sdkref/latest/guide/feature-retry-behavior.html](https://docs.aws.amazon.com/sdkref/latest/guide/feature-retry-behavior.html)

[14] Marc Brooker. Fixing retries with token buckets and circuit breakers. Marc's Blog (2022) [https://brooker.co.za/blog/2022/02/28/retries.html](https://brooker.co.za/blog/2022/02/28/retries.html)

[15] Jas Chhabra. Caching challenges and strategies. Amazon Builders' Library (2019) [https://aws.amazon.com/builders-library/caching-challenges-and-strategies/](https://aws.amazon.com/builders-library/caching-challenges-and-strategies/)

[16] AWS. Summary of the AWS Service Event in the Northern Virginia (US-EAST-1) Region (2021) [https://aws.amazon.com/message/12721/](https://aws.amazon.com/message/12721/)

[17] Marc Brooker. Exponential Backoff And Jitter. AWS Architecture Blog (2015) [https://aws.amazon.com/blogs/architecture/exponential-backoff-and-jitter/](https://aws.amazon.com/blogs/architecture/exponential-backoff-and-jitter/)

[18] David Yanacek. Avoiding insurmountable queue backlogs. Amazon Builders' Library (2019) [https://aws.amazon.com/builders-library/avoiding-insurmountable-queue-backlogs/](https://aws.amazon.com/builders-library/avoiding-insurmountable-queue-backlogs/)

[19] Robert Johnson. More Details on Today's Outage. Engineering at Meta (2010) [https://engineering.fb.com/2010/09/23/uncategorized/more-details-on-today-s-outage/](https://engineering.fb.com/2010/09/23/uncategorized/more-details-on-today-s-outage/)

---

上一篇：[CTL-02｜控制论底座｜排队论给控制器的约束：利特尔定律、利用率拐点、尾延迟放大与滞后信号](./02-queueing-for-controllers.md) · [目录](./README.md) · 下一篇：[CTL-04｜控制论底座｜控制器振荡与稳定性：采样周期、PID 与积分饱和、抖动抑制与多控制器互扰](./04-oscillation-stability.md)
