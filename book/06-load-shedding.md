# CTL-06｜过载与准入｜弃载：自适应 LIFO 与 CoDel、优先级与按成本弃载、弃载点选在哪一层

> **一句话**：弃载是在入站需求超过当前处理能力时主动拒绝超额或低价值请求，把已接受请求的排队逗留时间压在客户端截止时间以内，保住好吞吐。工程落地要同时回答四件事：队列内靠最小逗留时间（CoDel）与自适应 LIFO 淘汰陈旧积压，准入侧按关键性、真实资源成本与一致性用户分群决定先丢谁，架构上按单次拒绝的 CPU 开销把防线分层推向上游与调用方本地，动态上用死区、斜率限制与明确过载语义避开振荡、重试放大与监控失真。
>
> 🎯 **这篇文档解决什么问题**：线上常见四个反直觉现象。第一，服务端吞吐跑满 1,000 req/s，客户端成功率却跌向 0，线程全在执行已超时的作废请求。第二，随机弃载挡住 50% 过载后，跨 5 跳调用的请求端到端成功率掉到 3.1%，或者重扫描依然挤死核心点查。第三，业务中间件加了过载回 503，遇 5 倍以上洪峰时进程仍 CPU 100% 假死、好吞吐归零。第四，60% 请求被 1 ms 快速拒绝时，混合 `p50` 时延反而降到 1 ms，反应式自动扩缩容也停止触发。
>
> 使用方式：第 1 章讲队列内弃载（好吞吐、自适应 LIFO、网络与服务侧 CoDel 控制律差异）；第 2 章讲优先级、资源成本与 128 用户分群；第 3 章算单次拒绝 CPU 成本与五层弃载点分工；第 4 章讲防振荡、错误码语义与监控/扩缩容耦合；第 5 章复盘三起 2026 年公开事故与一个算例。值班排障可直接翻到第 6 章。公开资料核对于 2026 年 12 月。

## 导读 · 先给结论

- **过载下有界 FIFO 会把好吞吐压向 0，自适应 LIFO 配服务侧 CoDel 能把有效等待 `p99` 压到 4.5 ms**：按本文仿真（10 线程容量 1,000 req/s、超时 100 ms、队列上限 500），2 倍突增（2,000 req/s 持续 10 s）下普通 FIFO 好吞吐仅 14.9 req/s，每秒白做 1,048.0 个超时请求；换用自适应 LIFO 加队列受控时延（`N` = 100 ms、`M` = 5 ms）后，好吞吐保持 1,014.7 req/s，无效工作降为 0.0 req/s，等待 `p99` 从 88.0 ms 降到 4.5 ms[[1]](https://queue.acm.org/detail.cfm?id=2839461)[[5]](https://aws.amazon.com/builders-library/using-load-shedding-to-avoid-overload/)。
- **网络 CoDel 的 $`1/\sqrt{\text{count}}`$ 丢包律面向闭环 TCP，服务侧开环 RPC 要改成出队超时剥离**：RFC 8289 默认 `TARGET` = 5 ms、`INTERVAL` = 100 ms，进入丢包态首秒仅丢 33 个包，压到 1.0 ms 间隔需累计 10,000 次丢弃、耗时 19.9 s[[2]](https://queue.acm.org/detail.cfm?id=2209336)[[3]](https://www.rfc-editor.org/rfc/rfc8289)。开环客户端不会因单次丢包把发送窗口减半，Meta `folly/executors/Codel.cpp` 因此改为过载态直接剥离排队超过 `2 * target_delay`（10 ms）的请求[[4]](https://github.com/facebook/folly/blob/main/folly/executors/Codel.cpp)。
- **随机盲丢既误伤核心轻请求，又会在多跳调用链上引发指数级半途作废**：10 核服务（准入预算 8,500 CPU-ms/s）混跑 900 req/s 核心点查（2 ms）与 400 req/s 慢扫描（40 ms）时，随机盲丢 52.2% 只剩 621 req/s 好吞吐；按成本与优先级先丢 233 req/s 慢扫描，核心点查 900 req/s 保住 100%，总好吞吐达 1,067 req/s[[6]](https://sre.google/sre-book/handling-overload/)[[15]](https://www.uber.com/us/en/blog/from-static-rate-limiting-to-intelligent-load-management/)。5 跳各自随机丢 50% 时端到端存活仅 3.1%，按 128 用户分群一致性弃载则维持 50.0%[[14]](https://www.uber.com/us/en/blog/cinnamon-using-century-old-tech-to-build-a-mean-load-shedder/)[[16]](https://arxiv.org/abs/1806.04075)。
- **单次拒绝的相对 CPU 成本 $`\alpha`$ 决定了该层弃载的崩溃上限 $`M_{\max} = 1/\alpha`$**：成功处理耗时 2.0 ms 时，若走完鉴权与解析在应用中间件回 503 仍需 400 μs（$`\alpha = 0.20`$），5 倍入站就会把 CPU 全部耗尽在拒单上；前移到代理编解码层（50 μs，$`\alpha = 0.025`$）上限升至 40 倍，前移到内核或监听层（5 μs，$`\alpha = 0.0025`$）升至 400 倍；对 $`\alpha = 0.50`$ 的微秒级 RPC，叠加客户端自适应限流（$`K = 1.1`$）可把稳态好吞吐保底在 95.2%[[5]](https://aws.amazon.com/builders-library/using-load-shedding-to-avoid-overload/)[[6]](https://sre.google/sre-book/handling-overload/)[[8]](https://www.envoyproxy.io/docs/envoy/latest/configuration/operations/overload_manager/overload_manager)[[17]](https://www.usenix.org/conference/osdi20/presentation/cho)。
- **防拍振与拆指标和算法本身同样关键**：Stripe 用 0.7–0.8 死区、28 s 观察延迟与 120 s 满量程斜率抑制抖动[[12]](https://gist.github.com/ptarjan/e38f45f2dfe601419ca3af937fff574d)；Uber 用 PID 加 Vegas 双环的 Cinnamon 替换此前的令牌桶限流器，把数据库过载吞吐提升 80%（3,000→5,400 req/s）、`p99` 降低约 70%（3.1 s→1.0 s）[[15]](https://www.uber.com/us/en/blog/from-static-rate-limiting-to-intelligent-load-management/)；同时要把快速失败的 429/503 从成功时延直方图中拆开，并拉开弃载与自动扩缩容的触发水线[[5]](https://aws.amazon.com/builders-library/using-load-shedding-to-avoid-overload/)。

本篇在全书四维框架中的坐标：执行与爆炸半径是主线，丢在哪一层、按全局比例还是按业务等级、128 分群或高内存单流拦截，决定了受损面宽度；信号与时延依赖 100 ms 窗口内的最小排队逗留时间区分健康突发与驻留坏队列；增益与稳定靠死区、积分限幅与 `scaled` 渐进区间消除全丢与全放之间的锯齿振荡；护栏与回退对应健康检查探针最高优先级豁免、客户端本地自适应限流以及旁路开关。排队信号滞后见 [CTL-02](./02-queueing-for-controllers.md)，亚稳态降载深度见 [CTL-03](./03-metastable-failures.md)，动态并发上限见 [CTL-05](./05-adaptive-concurrency.md)，重试预算与截止时间见 [CTL-07](./07-retry-budget-deadline.md)。

![弃载回路靠早拒绝保住队列内的好吞吐](assets/06-load-shedding/fig-01.svg)

| 章节 | 回答的线上问题 | 核心机制 | 首选工具 |
|---|---|---|---|
| 第 1 章 · 队列内弃载 | 为什么线程跑满好吞吐却归零，服务侧怎么改 CoDel | 好吞吐、自适应 LIFO、最小逗留时间与超时剥离 | `folly::Codel`、`calc/06.py` |
| 第 2 章 · 优先级与成本 | 过载先丢谁，怎样防止多跳调用半途白费算力 | 四档关键性、真实 CPU 成本、三次曲线、128 用户分群 | Envoy `priority_load_shed`、Cinnamon、DAGOR |
| 第 3 章 · 弃载点选层 | 为什么应用层回 503 仍会被打死，各层怎么配合 | 相对拒绝成本 $`\alpha`$、崩溃上限 $`1/\alpha`$、水位捎带 | Envoy `load_shed_points`、`iptables`、自适应限流 |
| 第 4 章 · 动态与副作用 | 怎样避开振荡、重试风暴、扩缩容锁死与指标失真 | 死区与斜率限幅、PID、`429`/`503` + `Retry-After`、分表统计 | Envoy `overload_manager`、Stripe 斜率限幅器 |
| 第 5 章 · 公开事故复盘 | 真实生产中弃载缺位或放错层如何演进与止血 | 上层缺细粒度开关、早期压力信号无自动节流、无界邮箱堵死续约 | GitHub 与 Discord 2026 官方复盘 |
| 第 6 章 · Runbook | 值班遇到过载棕断按什么顺序排查与止血 | 10 条量化检查项与应急命令 | Envoy 管理接口、PromQL、限流开关 |

## 第 1 章 · 队列内弃载：为什么先丢请求能保住好吞吐，自适应 LIFO 与 CoDel

过载时不丢弃请求并不会多服务一个用户，只会把原本来得及完成的请求一起拖过截止时间。本章算清队列调度顺序与逗留时间判据如何把好吞吐从接近 0 拉回满载。

### 1.1 吞吐与好吞吐的分岔：排队超时把算力变成废品

AWS 的 David Yanacek 区分了吞吐（发往服务端的总请求速率）与好吞吐（goodput，未出错且在客户端截止时间前返回的响应速率）[[5]](https://aws.amazon.com/builders-library/using-load-shedding-to-avoid-overload/)。并发越过拐点后，锁竞争、上下文切换与 GC 会压平吞吐，而排队时延急剧膨胀：当服务端响应时延中位数涨到等于客户端超时，客户端感知的可用性只剩 50%；继续积压下去，服务端每算完一个请求，等待它的客户端早已超时断开或发起重试，吞吐看着饱满，好吞吐却归零[[5]](https://aws.amazon.com/builders-library/using-load-shedding-to-avoid-overload/)。Google SRE Book 第 22 章给过同构算例：单请求处理 100 ms，若线程池前挂一个 10 倍线程数的有界 FIFO 队列，排满时新请求要等 1.0 s 才能上核、总耗时 1.1 s；若排队耗时已超过上游 RPC 截止时间，后续投入的全部 CPU 与下游查询都是纯废品[[7]](https://sre.google/sre-book/addressing-cascading-failures/)。

弃载的第一层目标是在饱和前拒绝多余请求，把已接受请求的排队压在截止时间之内[[5]](https://aws.amazon.com/builders-library/using-load-shedding-to-avoid-overload/)。容量 1,000 req/s 的服务面对 2,000 req/s 入站，入口直接回绝 1,000 req/s 能让放行的 1,000 req/s 全部按时返回（可用性 50%）；放任排队则会把可用性从 50% 拖向 0%。

### 1.2 自适应 LIFO：平时保序，积压时先救最新到达的请求

即便队列有长度上限，只要按 FIFO 出队，过载时队头就永远是等得最久、最可能已超时的老请求。Ben Maurer 总结 Facebook 实践时指出，高积压下按 FIFO 先做队头，等于把紧缺算力花在用户多半已放弃的操作上，而刚进门、最有希望按时完成的新请求却堵在队尾[[1]](https://queue.acm.org/detail.cfm?id=2839461)。

Facebook 在 HHVM 与 RPC 框架中采用自适应后进先出（Adaptive LIFO）：空载或短队时走 FIFO 保序，一旦积压立即切为 LIFO 从队尾取最新请求[[1]](https://queue.acm.org/detail.cfm?id=2839461)。AWS 与 Google SRE 同样推荐过载切 LIFO，但需注意协议约束：单连接 HTTP/1.1 管线化要求按序回包而无法乱序，HTTP/2 与现代多路复用 RPC 则天然支持按流 LIFO[[5]](https://aws.amazon.com/builders-library/using-load-shedding-to-avoid-overload/)[[7]](https://sre.google/sre-book/addressing-cascading-failures/)。不过纯 LIFO 仍会把突增初期的老请求压在栈底占住内存，等流量回落后线程往下掏栈底时还会白做一轮过期请求，因此需要配合 CoDel 按逗留时间剪除栈底陈旧项。

用 `calc/06.py` 做离散事件仿真对比四种策略（10 线程，单次服务时间均值 10 ms 指数分布即容量 1,000 req/s，客户端超时 100 ms，队列上限 500，出队丢弃开销 50 μs；前 5 s 800 req/s，第 5–15 s 突增至 2,000 req/s，末 5 s 回落 800 req/s；CoDel 取 Maurer 参数 `N` = 100 ms、`M` = 5 ms[[1]](https://queue.acm.org/detail.cfm?id=2839461)），10 s 突增窗口内到达的请求按最终结局分类、再除以 10 s 折算成 req/s（窗口末尾的积压在 15 s 后才执行完，所以个别数字可略高于 1,000 req/s 的名义容量）：

![自适应 LIFO 配 CoDel 把等待 p99 压到 4.5 ms](assets/06-load-shedding/fig-02.svg)

- **有界 FIFO（上限 500）**：不到 0.5 s 队列塞满，平均等待涨到 0.5 s（远超 100 ms 超时）。好吞吐跌到 14.9 req/s，无效工作高达 1,048.0 req/s，满队快速丢弃 935.7 req/s，完成请求的等待 `p50` 为 44.6 ms、`p99` 为 88.0 ms。
- **纯 LIFO（上限 500）**：新请求从栈顶插队先走，好吞吐恢复至 1,015.7 req/s，满队丢弃 935.7 req/s，有效等待 `p50` 0.4 ms、`p99` 9.4 ms；但早期压栈请求仍带来 47.1 req/s 无效工作，且 500 个槽位长期占满。
- **FIFO + CoDel（`M` = 5 ms，`N` = 100 ms）**：100 ms 未排空后收紧超时，快速丢弃 1,008.5 req/s，好吞吐达 948.3 req/s；但首 100 ms 宽限期内的 FIFO 排队使有效等待 `p50` 为 4.8 ms、`p99` 仍达 92.4 ms，无效工作 51.6 req/s。
- **自适应 LIFO + CoDel**：CoDel 剥离超 5 ms 的老请求（快速丢弃 978.9 req/s），自适应 LIFO 让最新请求优先使用这 5 ms 预算，好吞吐保持 1,014.7 req/s，无效工作降为 0.0 req/s，有效等待 `p50` 0.4 ms、`p99` 压到 4.5 ms。

### 1.3 CoDel 的三个支点：逗留时间、局部最小值与出队无锁判据

Nichols 与 Jacobson 提出 CoDel（RFC 8289）的出发点是区分两类队列：好队列是吸收突发、在一个 RTT（或突发周期）内排空的缓冲；坏队列是长期排不空的驻留队列（standing queue），只平白增加固定延迟而不贡献吞吐[[2]](https://queue.acm.org/detail.cfm?id=2209336)[[3]](https://www.rfc-editor.org/rfc/rfc8289)。按均值设阈值会把周期排空的健康突发误判为拥塞；按队列长度设阈值又受处理速率绑架——GC 或锁争用让线程慢一半时，同样 50 个排队项的等待时间立刻翻倍[[3]](https://www.rfc-editor.org/rfc/rfc8289)。CoDel 用三个支点解决：

1. **量逗留时间（sojourn time）而非长度**：入队打单调时钟戳 `tstamp`，出队算 `now - tstamp`，与线程数、单请求快慢及高优队列抢占速率自动解耦[[3]](https://www.rfc-editor.org/rfc/rfc8289)。
2. **追踪滑窗局部最小值而非均值**：只要过去 `INTERVAL` 内有任意一次逗留时间低于 `TARGET`，说明队列曾排空或接近排空，属于好队列；仅当整个 `INTERVAL` 内最小逗留时间始终高于 `TARGET`（实现上只需一个 `first_above_time_` 变量），才判定驻留坏队列成立[[3]](https://www.rfc-editor.org/rfc/rfc8289)。
3. **出队侧无锁执行**：入队只写时间戳，最小值刷新与丢弃判定全在消费者出队时完成，不增加跨线程同步锁[[2]](https://queue.acm.org/detail.cfm?id=2209336)。

RFC 8289 的分析给出的理想驻留排队目标是连接 RTT 的 5%–10%（设置上取 `INTERVAL` 的 5%–10%），默认 `INTERVAL` = 100 ms、`TARGET` = 5 ms；Facebook 的 Wangle 与 Folly 线程池直接复用了这组常数[[1]](https://queue.acm.org/detail.cfm?id=2839461)[[4]](https://github.com/facebook/folly/blob/main/folly/executors/Codel.cpp)。

### 1.4 从闭环 TCP 到开环 RPC：为什么服务侧要改掉 $`1/\sqrt{\text{count}}`$ 控制律

CoDel 的「最小逗留估算器」可直接搬进微服务，但 RFC 8289 第 5.6 节的「丢包间隔控制律」不能照搬[[3]](https://www.rfc-editor.org/rfc/rfc8289)：

$$\text{drop\_next} = t + \frac{\text{INTERVAL}}{\sqrt{\text{count}}}$$

网络路由器面对的是闭环 TCP 流（稳态吞吐 $`\propto 1/\sqrt{p}`$），丢 1 个包就能让发送端在一个 RTT 后把拥塞窗口减半，按 $`1/\sqrt{\text{count}}`$ 缩短间隔可让吞吐线性变化、平稳收敛[[2]](https://queue.acm.org/detail.cfm?id=2209336)。但微服务面对的多是开环 RPC 流量，丢掉 1 个请求不会让其他上万个客户端自动减速。按 `calc/06.py` 计算 `INTERVAL` = 100 ms 下的真实节奏：`count` = 1、2、4、9、16、25 时丢弃间隔分别为 100.0、70.7、50.0、33.3、25.0、20.0 ms，进入丢包态的首个 1,000 ms 总共只丢 33 个请求；要把间隔压到 1.0 ms（对应每秒淘汰 1,000 个超额请求），`count` 需累加到 10,000 次，耗时 19.9 s，期间队列早已溢出上万次。

因此服务侧实现都保留了「100 ms 最小逗留超 5 ms」判据，而把控制律改成了面向开环流量的硬超时剥离：

![服务侧开环流量要把递减丢包改成出队超时淘汰](assets/06-load-shedding/fig-03.svg)

- **Maurer 入队超时变体**：若 `queue.lastEmptyTime()` 在过去 `N` = 100 ms 内排空过，排队超时给宽限值 100 ms；连续 100 ms 未排空则立即收紧为 `M` = 5 ms，只留约 5 ms 缓冲余量[[1]](https://queue.acm.org/detail.cfm?id=2839461)。
- **Meta Folly 出队剥离变体**（`folly/executors/Codel.cpp`）：100 ms 窗口内观测到的 `minDelay > codel_target_delay`（5 ms）时置 `overloaded_ = true`，过载期出队凡排队超 `sloughTimeout = 2 * target_delay`（10 ms）一律淘汰，无需漫长爬坡就能切掉全部超额积压[[4]](https://github.com/facebook/folly/blob/main/folly/executors/Codel.cpp)。

## 第 2 章 · 丢谁不丢谁：优先级分类、用户分群与按请求成本弃载

LIFO 与 CoDel 解决了「不做超时废品」，但它们对业务价值和请求轻重一视同仁。把支付下单与后台报表混进同一无差别队列丢弃，等于拿核心可用性替批处理买单。

### 2.1 关键性分级与真实资源成本

Uber 早期在数据库层按读、写、慢查询分建独立 CoDel 队列，但 CoDel 对所有请求一视同仁，过载时低优请求与面向用户的请求一起被丢，用户体验变差、值班负担加重[[15]](https://www.uber.com/us/en/blog/from-static-rate-limiting-to-intelligent-load-management/)。Google SRE Book 第 21 章的做法是在全公司 RPC 层锁死四档关键性（拒绝拆更多档以免运维失控）：`CRITICAL_PLUS`（失败即严重事故）、`CRITICAL`（生产默认，容量规划须全额保障前两档）、`SHEDDABLE_PLUS`（批处理默认，允许分钟至小时级退避重试）、`SHEDDABLE`（可随时丢弃）[[6]](https://sre.google/sre-book/handling-overload/)。关键性与时延敏感度正交——例如搜索框实时打字联想要求极低延迟，但过载时完全属于可丢弃流量[[6]](https://sre.google/sre-book/handling-overload/)。AWS 还补充了三条 API 语义优先序：负载均衡健康检查（ping）排最高优先以防缩减机群规模；结清在途工作的 `end()` 优先于开启新工作的 `start()`；分页查询的后续页优先于第 1 页以免前序翻页白费[[5]](https://aws.amazon.com/builders-library/using-load-shedding-to-avoid-overload/)。

另一条轴是单请求真实成本。Google 不用脆弱的 QPS 设配额，而是直接按归一化 CPU 秒与内存分配（如 10,000 核后端分给 Gmail 4,000、Calendar 4,000、Android 3,000、Google+ 2,000、其他 500 CPU-s/s）[[6]](https://sre.google/sre-book/handling-overload/)。Uber 在 Docstore 无状态层曾按处理字节数估算查询成本，结果全表扫描后只返回 1 行的重查询被算成与单行读取同价，轻重操作被一视同仁，配额执行因此不可靠[[15]](https://www.uber.com/us/en/blog/from-static-rate-limiting-to-intelligent-load-management/)。

用 `calc/06.py` 算清两者的差距：10 核服务留 15% 余量后准入预算为 8,500 CPU-ms/s，混跑 900 req/s 核心点查（2 ms，共 1,800 CPU-ms/s）与翻倍后的 400 req/s 后台慢扫描（40 ms，共 16,000 CPU-ms/s），总入站 1,300 req/s 需求达 17,800 CPU-ms/s：

![按成本与优先级先丢慢查询，核心流量保住 100%](assets/06-load-shedding/fig-04.svg)

- **随机盲丢 52.2%**：为压回 8,500 CPU-ms/s 无差别丢弃 52.2%，核心点查只剩 430 req/s，慢扫描 191 req/s，总好吞吐仅 621 req/s（47.8%）。
- **按优先级与成本先丢慢扫描**：超支 9,300 CPU-ms/s 只需丢掉 $`\lceil 9300 / 40 \rceil = 233`$ req/s 慢扫描即可抹平；核心点查 900 req/s 保住 100%，慢扫描完成 167 req/s，总好吞吐达 1,067 req/s（82.1%）。

### 2.2 平滑移动准入水线：三次曲线、在线直方图与代理分桶

有了优先级，控制器如何平滑推进准入水线？业界有三套代表性做法：

1. **Netflix Zuul 三次曲线与线上回归验证**：网关先将请求归入 `NON_CRITICAL`、`DEGRADED_EXPERIENCE`、`CRITICAL` 三桶并打出 1（最高）至 100（最低）分，过载进度 $`x \in [0,1]`$ 按三次函数下压分数线（Netflix 未公开具体系数）——35% 过载时仍停在 90 多分，80% 时降到 50，95% 时降到 10[[13]](https://netflixtechblog.com/keeping-netflix-reliable-using-prioritized-load-shedding-6cc827b02f94)。为防客户端把低优接口写成强依赖，Netflix 通过 ChAP 定期抽小流量做 45 分钟定向丢弃实验对比起播成功率，首次实验就抓出了 Android 与 iOS 上一个低优请求引发偶发播放错误的竞态缺陷[[13]](https://netflixtechblog.com/keeping-netflix-reliable-using-prioritized-load-shedding-6cc827b02f94)。
2. **Uber Cinnamon 与 WeChat DAGOR 在线直方图反查**：流量分布随时间变化时，固定分数线切掉的比例不稳定。Cinnamon 的离线部分通常每 500 ms 由 PID 算出目标丢弃比例，再按最近约 1,000 个请求的优先级累计分布反查阈值，写入一个原子整数；在线部分只需把请求优先级与该阈值比较，整套库每请求开销约 1 μs[[14]](https://www.uber.com/us/en/blog/cinnamon-using-century-old-tech-to-build-a-mean-load-shedder/)[[23]](https://www.uber.com/blog/pid-controller-for-cinnamon/)。DAGOR 每 1 s（或满 2,000 请求）维护二维优先级直方图，平均排队超 20 ms 时收紧 5%、未超标时放宽 1%，一步反查准入游标[[16]](https://arxiv.org/abs/1806.04075)。
3. **Envoy 优先级分桶与高内存流精准重置**：`priority_load_shed` 过滤器按请求头整数区间 `[start, end)` 将不同优先级绑到不同压力水线的弃载点；边界代理须剥离外部不可信头，且遇重复同名头一律回 `400 Bad Request` 失败关闭[[9]](https://www.envoyproxy.io/docs/envoy/latest/configuration/http/http_filters/priority_load_shed_filter)。对已放行的大内存 HTTP/2 流，`reset_high_memory_stream`（设 `minimum_account_to_track_power_of_two: 20` 追踪 `>= 1` MiB 流）在 `[0.85, 0.95]` 堆区间按 8 桶、每 1.25% 一档从 `>= 128` MiB 逐级往下重置（每线程单次最多 50 条）[[8]](https://www.envoyproxy.io/docs/envoy/latest/configuration/operations/overload_manager/overload_manager)。

### 2.3 多跳调用链的一致性：128 用户分群消除指数级作废

微服务 DAG 中还有两个「后续过载」陷阱[[16]](https://arxiv.org/abs/1806.04075)。第一是多跳乘积坍塌：一个外部请求串行依赖 $`K`$ 个各自随机丢弃 $`s = 50\%`$ 的下游，任意一跳被拒前功尽弃，端到端存活率按 $`(1-s)^K`$ 跌落——1、2、3、5 跳分别为 50.0%、25.0%、12.5%、3.1%，5 跳时高达 96.9% 的请求在半途作废。第二是同档部分弃载：当过载恰好落在 `t3` 档内部需砍掉一部分流量时，单靠粗粒度业务档位又会退化成跨跳不一致的随机丢弃[[16]](https://arxiv.org/abs/1806.04075)。

DAGOR 与 Uber Cinnamon 的共同解法是在业务等级之下按用户 ID 哈希切分 0–127 共 128 个用户分群（cohort），从入口沿调用链只读透传[[14]](https://www.uber.com/us/en/blog/cinnamon-using-century-old-tech-to-build-a-mean-load-shedder/)[[16]](https://arxiv.org/abs/1806.04075)：

![五跳各自随机丢一半只剩 3.1%，分群一致保持 50%](assets/06-load-shedding/fig-05.svg)

- **定长分桶与跨跳对齐**：Cinnamon 用 6 档业务级 × 128 分群组成 768 桶定长数组优先队列；当各跳都切掉后 64 个分群时，淘汰的是完全同一批请求，5 跳端到端成功率保持在单跳的 50.0%[[14]](https://www.uber.com/us/en/blog/cinnamon-using-century-old-tech-to-build-a-mean-load-shedder/)。
- **按小时轮换哈希盐**：每 1 小时更换一次分群哈希函数（DAGOR 的做法；Cinnamon 也按哈希加时间信息定期挪动用户，但未公开周期），小时内跨跳一致、体验连续，跨小时避免固定尾号用户长期饥饿[[14]](https://www.uber.com/us/en/blog/cinnamon-using-century-old-tech-to-build-a-mean-load-shedder/)[[16]](https://arxiv.org/abs/1806.04075)。
- **哈希绑定用户 ID 而非会话 ID，且仅在入口打标**：DAGOR 论文比较过按 `session ID` 分群：用户会发现退出重登能刷出新会话优先级，重登本身又带来额外请求、加重过载，运营中会拉低多数用户体验，因此选用登录前后不变的用户 ID；业务优先级只在入口服务按动作查表打标，随调用链原样复制给下游请求[[14]](https://www.uber.com/us/en/blog/cinnamon-using-century-old-tech-to-build-a-mean-load-shedder/)[[16]](https://arxiv.org/abs/1806.04075)。

## 第 3 章 · 弃载点选在哪一层：单次拒绝的 CPU 开销与跨层协同

拒绝动作放在存储或业务层，状态看得最准但前置开销已全额付出；放在代理或内核层，拒绝极便宜却看不见业务上下文。两头单押一头都会翻车。

### 3.1 五层弃载栈：信息完整度与拒绝成本的权衡

顺着请求路径从外到内，五个弃载层级的分工如下：

![越往上层信息越全，越往下层单次拒绝越便宜](assets/06-load-shedding/fig-06.svg)

1. **调用方本地与上游进程内（0 网络开销）**：发包前按近期拒单率或下游捎带水位本地短路，零下游 CPU 消耗，但依赖略滞后的反馈信号[[6]](https://sre.google/sre-book/handling-overload/)[[16]](https://arxiv.org/abs/1806.04075)。
2. **内核网络栈与套接字监听点（约 5 μs，图中标 `5 us`）**：`iptables` / eBPF 限连，或 Envoy `tcp_listener_accept` 在建过滤器链前直接关新连接[[5]](https://aws.amazon.com/builders-library/using-load-shedding-to-avoid-overload/)[[8]](https://www.envoyproxy.io/docs/envoy/latest/configuration/operations/overload_manager/overload_manager)。极省 CPU，但尚未解密头部，须为健康检查探针单独开豁免。
3. **反向代理编解码层（约 50 μs，图中标 `50 us`）**：Envoy Load Shed Points 在流生命周期关键节点同步拦截，包括 `hcm_ondata_creating_codec`、`http2_server_reset_stream_on_begin_headers`（收初始帧头即发 `RST_STREAM`，省去流对象分配）与 `http_connection_manager_decode_headers`（解完头未建 HTTP 过滤器链前直接回 503），突发下比异步轮询动作响应更快[[8]](https://www.envoyproxy.io/docs/envoy/latest/configuration/operations/overload_manager/overload_manager)。
4. **API 网关与鉴权中间件（约 400 μs，图中标 `400 us`）**：已拿到租户身份与 API 路径。Netflix Zuul 在此区分针对单个异常后端的「服务级限流」与保护网关自身的「全局限流」[[13]](https://netflixtechblog.com/keeping-netflix-reliable-using-prioritized-load-shedding-6cc827b02f94)；Stripe 用机群用量弃载器始终为关键请求预留一部分机群配额（原文举例：预留 20% 时，非关键请求超过 80% 配额即被 503 拒绝）[[11]](https://stripe.com/blog/rate-limiters)。
5. **业务工作队列与存储引擎本地（正常处理基准 `2.0 ms`）**：AWS 多次尝试给前置代理定统一 `max_conns` 后放弃，改为代理连接上限放宽、精细弃载沉入业务进程[[5]](https://aws.amazon.com/builders-library/using-load-shedding-to-avoid-overload/)；Uber Docstore 同样将主防线沉到有状态存储节点，综合写字节、热分区键、内存、goroutine 数四路本地信号，以及跟随者 Raft 提交滞后这一外部信号决策[[15]](https://www.uber.com/us/en/blog/from-static-rate-limiting-to-intelligent-load-management/)。

### 3.2 拒绝本身的 CPU 算术：什么时候光说「不」就会死机

拒绝请求绝非免费：内核收包、TLS 解密、头部解析、拼回 429/503 乃至一行同步拒单日志都在烧 CPU[[5]](https://aws.amazon.com/builders-library/using-load-shedding-to-avoid-overload/)[[18]](https://www.rfc-editor.org/rfc/rfc6585)。设零过载额定容量为 $`\mu_0`$ req/s，正常处理单请求耗 CPU $`c_{\text{proc}}`$，在某层拒绝单请求耗 $`c_{\text{shed}} = \alpha c_{\text{proc}}`$。入站达 $`M`$ 倍容量（$`\lambda = M\mu_0`$）时，设归一化好吞吐为 $`g`$，CPU 预算守恒 $`g + (M - g)\alpha = 1`$ 给出：

$$g(M) = \max\!\left(0,\; \frac{1 - M\alpha}{1 - \alpha}\right), \qquad M_{\max} = \frac{1}{\alpha} = \frac{c_{\text{proc}}}{c_{\text{shed}}}$$

只要 $`\alpha > 0`$，好吞吐在过载后就不是一条水平直线，而是一条斜率为 $`-\alpha/(1-\alpha)`$ 的下坠斜线；一旦入站触及 $`M_{\max} = 1/\alpha`$，100% CPU 都耗在拒单上，好吞吐彻底归零[[6]](https://sre.google/sre-book/handling-overload/)。代入基准 `1,000 req/s`（$`c_{\text{proc}} = 2.0`$ ms）复算四层曲线：

![应用层拒单占两成成本时，5 倍入站就把好吞吐归零](assets/06-load-shedding/fig-07.svg)

- **微秒级内存 RPC（$`\alpha = 0.50`$）**：收发序列化占大头，$`M_{\max} = 2.0\text{x}`$，2 倍流量即归零[[6]](https://sre.google/sre-book/handling-overload/)[[17]](https://www.usenix.org/conference/osdi20/presentation/cho)。
- **应用鉴权中间件（$`\alpha = 0.20`$，400 μs）**：`1x`、`2x`、`3x`、`5x` 下好吞吐依次为 1,000、750、500、0 req/s（`M_max = 5.0x`），达不到 Google SRE 所说“2 倍甚至 10 倍”过载下仍稳定服务的目标[[6]](https://sre.google/sre-book/handling-overload/)。
- **反向代理编解码层（$`\alpha = 0.025`$，50 μs）**：`2x`、`3x`、`5x`、`10x`、`20x`、`40x` 下依次保住 974、949、897、769、513、0 req/s（`M_max = 40.0x`）。
- **内核/TCP 监听层（$`\alpha = 0.0025`$，5 μs）**：`2x`、`3x`、`5x`、`10x`、`20x`、`40x` 下依次保住 997、995、990、977、952、902 req/s，崩溃点推远至 `400.0x`[[18]](https://www.rfc-editor.org/rfc/rfc6585)。

### 3.3 把拒绝推回源头：客户端自适应限流、水位捎带与信用授权

要突破服务端各层 $`1/\alpha`$ 天花板，最直接的办法是让调用方在发包前本地自拒。三套机制覆盖不同粒度与延迟量级：

1. **Google SRE 客户端自适应限流**：客户端统计过去 2 分钟的发起数 `requests` 与后端接受数 `accepts`，按下列概率本地拒单[[6]](https://sre.google/sre-book/handling-overload/)（与重试预算的交互见 [CTL-07](./07-retry-budget-deadline.md)）：

$$P_{\text{reject}} = \max\!\left(0,\; \frac{\text{requests} - K \cdot \text{accepts}}{\text{requests} + 1}\right), \qquad g_{\text{floor}}(K) = \frac{1}{1 + (K - 1)\alpha}$$

倍乘系数 $`K`$ 把发往网络的总流量锁死在接受量的 $`K`$ 倍以内：对 $`\alpha = 0.50`$ 的内存 RPC，Google 通常取的 $`K = 2.0`$ 可将稳态好吞吐保底在 66.7%，收紧至 $`K = 1.1`$ 则升至 95.2%[[6]](https://sre.google/sre-book/handling-overload/)。Envoy `admission_control` 过滤器实现了同一思路的公式（默认滑窗 30 s、成功率门槛 95%、最大拒绝概率 80% 留探测流量，健康检查流量不计入成功率统计）[[10]](https://www.envoyproxy.io/docs/envoy/latest/configuration/http/http_filters/admission_control_filter)。
2. **WeChat DAGOR 响应捎带水位**：下游在每次响应包头捎带当前复合准入水线，紧邻上游缓存该水线并在发包前本地淘汰低优请求——下游拍板，上游零成本执勤[[16]](https://arxiv.org/abs/1806.04075)。
3. **Breakwater 服务端信用授权**：面向几十微秒的极短 RPC，被动滑窗太慢（1.4x 突发下 SEDA 恢复需 1.58 s、DAGOR 需 500 ms）；Breakwater 由服务端按排队时延主动签发并超发信用（credit）捎带在 RPC 包头中，辅以服务端 AQM 兜底，20 ms 内无崩溃收敛[[17]](https://www.usenix.org/conference/osdi20/presentation/cho)。

## 第 4 章 · 控制器动态、过载语义与连带副作用：防振荡、错误码与监控失真

弃载器一旦闭环上线就是高增益执行器：调太急会自激拍振，错误码含糊会招来三倍重试，与扩缩容和监控耦合不当还会掩盖容量缺口与真实延迟。

### 4.1 抑制弃载振荡：死区、斜率限幅、渐进缩放与 PID 双环

刚丢掉低优流量机器瞬间空闲、控制器随即全放回来又被打爆，是单阈值弃载器的经典拍振[[11]](https://stripe.com/blog/rate-limiters)。Uber 压测对比过两代方案（两台实例总容量约 1,300 req/s、空载时延 120 ms、超时 1 s，`t1` 与 `t5` 各占一半）：基于 CoDel 的前代 QALM 在 3,000 req/s 入站下连高优 `t1` 请求也大量超时，好吞吐跌至 552 req/s（容量的 40%），4,000 req/s 下每秒成功数在 0 与 500 间跳变；新一代 Cinnamon 拆成类 TCP Vegas 动态调并发上限与 PID 平稳调优先队列拒绝率两个闭环（配 33% 超时兜底），2,000 req/s 下稳拿 1,302 req/s 好吞吐，推广到 Docstore、替换此前的令牌桶限流器后，过载吞吐从 3,000 升至 5,400 req/s（+80%），写 `p99` 从 3.1 s 降至 1.0 s（-70%），峰值 goroutine 从 150,000 降至 10,000（-93%），堆峰值从 5–6 GB 降至 1 GB[[14]](https://www.uber.com/us/en/blog/cinnamon-using-century-old-tech-to-build-a-mean-load-shedder/)[[15]](https://www.uber.com/us/en/blog/from-static-rate-limiting-to-intelligent-load-management/)。

除完整 PID 外（振荡理论见 [CTL-04](./04-oscillation-stability.md)），还有两套轻量防抖模式：

- **Stripe 死区加负向缓冲积分器**：`WorkerUtilizationLoadShedder` 设好利用率上限 `0.7` 与坏起点 `0.8` 构成死区，健康静息值停在 `-28 / 120 = -0.233`，满量程斜率 `120 s`[[12]](https://gist.github.com/ptarjan/e38f45f2dfe601419ca3af937fff574d)。利用率打满 1.0 时，前 28 s 从负值爬向 0 不丢包（滤除毛刺），第 28 s 起丢，第 88 s 达 50%，第 148 s 达 100%，按测试流量、GET、POST、关键方法逐级剥离；Redis 异常（约 0.01%）时一律失败放行（fail open）并配特性开关[[11]](https://stripe.com/blog/rate-limiters)[[12]](https://gist.github.com/ptarjan/e38f45f2dfe601419ca3af937fff574d)。Google SRE 同样强调要定期拿小流量演练冷降级分支，并保留一键旁路开关[[7]](https://sre.google/sre-book/addressing-cascading-failures/)。
- **Envoy `scaled` 线性区间触发器**：在 `scaling_threshold` 与 `saturation_threshold` 间输出连续比例。例如 `reduce_timeouts` 绑在堆 `[0.85, 0.95]` 将空闲超时从 600 s 缩向 2 s，92% 堆压时平滑落在 $`2 + 598 \times 0.3 = 181.4`$ s 而非猛砍断连；容器环境配 `cpu_utilization` 时须显式设 `mode: CONTAINER`[[8]](https://www.envoyproxy.io/docs/envoy/latest/configuration/operations/overload_manager/overload_manager)。

### 4.2 过载错误语义与重试交互：`429`、`503`、`Retry-After` 与「过载勿重试」

被拒请求若在 1 ms 后立刻重试，省下的算力会被重试风暴吞没：

![明确返回过载信号与准入水位，才能把拒绝推回上游](assets/06-load-shedding/fig-08.svg)

HTTP 语义上，单调用方超配额回 `429 Too Many Requests`（禁缓存）[[18]](https://www.rfc-editor.org/rfc/rfc6585)，服务端自身过载回 `503 Service Unavailable`，两者均可附 `Retry-After` 头指定退避秒数[[18]](https://www.rfc-editor.org/rfc/rfc6585)[[19]](https://www.rfc-editor.org/rfc/rfc9110)；Netflix Zuul 还在响应体按优先级下发动态的 `maxRetries` 与 `retryAfterSeconds`[[13]](https://netflixtechblog.com/keeping-netflix-reliable-using-prioritized-load-shedding-6cc827b02f94)。

在内部 RPC 中，Google SRE 第 21 章严格切分两个阶段：阶段 1 仅个别后端偶发繁忙，快失败加立即换节点重试是高效的有机负载均衡；阶段 2 大批后端同时过载，后端通过统计请求元数据中的「已尝试次数」直方图识别出重试洪峰，改回明确的「过载，不要重试」（`overloaded; don't retry`）错误，配合每客户端 10% 重试预算、最多尝试 3 次以及「仅紧邻下游的单层重试」纪律切断级联放大[[6]](https://sre.google/sre-book/handling-overload/)。在少数“快速拒绝反而比持有请求更贵”的场景里，AWS 会把被拒请求放慢到至少与成功响应相当的耗时再返回，前提是持有请求的代价足够低（例如不占用应用线程）[[5]](https://aws.amazon.com/builders-library/using-load-shedding-to-avoid-overload/)。

### 4.3 两个隐蔽副作用：锁死自动扩缩容，以及快失败污染时延指标

AWS 的 Yanacek 指出两处运维盲区[[5]](https://aws.amazon.com/builders-library/using-load-shedding-to-avoid-overload/)。第一是锁死扩缩容与掩盖可用区余量：若反应式扩容与弃载按相近的 CPU 目标触发，弃载会把 CPU 压在阈值附近，扩容收不到或很晚才收到信号（详见 [CTL-09](./09-autoscaling-loops.md)）；有了弃载，机群离开始拒单的点可能比 CPU 指标显示的近得多，未必留够承接单可用区故障的余量，AWS 因此要求把服务压测到崩溃点、弄清任意时刻的容量与余量。示意：HPA 按 CPU 70% 扩容而弃载也在 70% 附近，HPA 就不会扩容；平时 CPU 55%，而队列时延弃载线等效于 60% CPU，一切流即大面积丢包。本文建议把扩容水线设在弃载线以下，并对非零弃载计数单独告警。

第二是快失败涂抹时延分位数[[5]](https://aws.amazon.com/builders-library/using-load-shedding-to-avoid-overload/)。在 `calc/06.py` 构造的示意分布里：40% 成功请求真实耗时恶化至 120–942 ms（真实 `p50` = 220 ms），而 60% 请求在入口 1 ms 回了 503；若混进同一服务端直方图，整体 `p50` 直接变成 1 ms。成功响应时延与拒单时延一定要分表采集展示。

## 第 5 章 · 典型故障与公开事故：上层缺精细开关、缺自动节流与无界邮箱

### 5.1 【公开事故】GitHub 2026-02-09：核心数据库过载后，上层缺少定向弃载开关

GitHub 在 2026 年 3 月发布的可用性总结披露了 2026-02-09 核心认证与用户管理数据库过载事故[[20]](https://github.blog/news-insights/company-news/addressing-githubs-recent-availability-issues-2/)。2 月初两款高调用客户端发版引入非预期改动，使读请求增长 10 倍以上并随用户升级缓慢铺开；2 月 7 日周六团队为加速向受限容量客户推新模型，将膨胀至数千字节的用户设置缓存 TTL 从 12 小时改短为 2 小时，因周末低负载未触发告警；2 月 9 日周一，常规峰值负载、大量用户在周初升级到新版客户端（读量增长 10 倍以上）与又一次新模型发布三者叠加，TTL 缩短带来的写量与客户端的读量一起压垮了这套数据库集群，依赖认证与用户管理数据的服务都受到影响[[20]](https://github.blog/news-insights/company-news/addressing-githubs-recent-availability-issues-2/)。复盘指出，数据库饱和后亟需在调用栈更上层拦截超额负载，但当时缺乏足够细粒度的开关去识别并封堵特定异常客户端流量，事后的近期改进包括：把承载模型策略等数据的用户缓存系统重做到独立分段的数据库集群、进一步隔离关键依赖，以及在突发期保护下游组件并优先保障关键流量[[20]](https://github.blog/news-insights/company-news/addressing-githubs-recent-availability-issues-2/)。

### 5.2 【公开事故】GitHub 2026-08-26：数据库出现早期压力信号时没有自动节流

《GitHub 2026 年 8 月可用性报告》记录了同月两起过载故障[[22]](https://github.blog/news-insights/company-news/github-availability-report-august-2026/)。8 月 17 日那一起是边车并发触顶叠加内部认证端点的客户端重试放大，完整经过见 [CTL-07](./07-retry-budget-deadline.md) 第 5.2 节。8 月 26 日 15:11 UTC（约 2 小时 53 分钟，波及 386 个组织），事件突发打满 Actions 共享主库，复盘点出缺少在数据库出现早期压力信号时自动节流入站流量的断路机制，人工首轮设的限流阈值又略偏高，只能看着遥测手工微调限流并逐级放量[[22]](https://github.blog/news-insights/company-news/github-availability-report-august-2026/)。

### 5.3 【公开事故】Discord 2026-03-25：连接池监管进程无界邮箱堵死 `etcd` 续约

Discord 在 2026-03-25 12:13 至 15:30 PDT 遭遇持续 3 小时 17 分钟的语音故障，集中暴露了无界 FIFO 邮箱、高开销扫描与控制面心跳未隔离的连锁反应[[21]](https://discord.com/blog/behind-the-scenes-of-the-3-25-26-voice-outage)：

![Discord 2026：连接池无界邮箱堵死 etcd 续约，限流后才恢复](assets/06-load-shedding/fig-09.svg)

- **12:13 PDT 断连冲击**：会话服务在 Kubernetes 做垂直扩缩容时终止了首可用区 50% 的 Pod，因安全检查卡住优雅交接，全网 17% 会话非优雅断开；网关的会话启动限流是按单台宿主机配置的，迁到 Kubernetes 后 Pod 数多于原来的虚拟机，限额尚未重调，放进了过多并发会话启动，us-east1-b 的网关节点内存打满后重启；与此同时，大批会话重连并重新加入语音通话，使 15 台语音同步器（`voice syncers`）向超 25,000 台媒体服务器（SFU）发起海量外呼连接[[21]](https://discord.com/blog/behind-the-scenes-of-the-3-25-26-voice-outage)。
- **12:13 PDT 起无界邮箱拖死 `etcd` 心跳**：底层连接池 `Holster` 与 `gun` 的两个单线程 `GenServer` 监管进程采用线性扫描邮箱的「选择性接收」（积压 100,000 条单次派生慢约 1 ms，涨到 1,000,000 条配 100/s 新请求即无法追平）；连往 `etcd` 上报健康租约的 HTTP 请求共用了同一监管进程，阻塞超 60 s TTL 后同步器成批退环，15 台实例全部掉出哈希环，只有 `2-8` 这 1 台自行追平邮箱、重新在 `etcd` 注册，按哈希环配置它最多只能承接 `3/15` 的全网同步器流量[[21]](https://discord.com/blog/behind-the-scenes-of-the-3-25-26-voice-outage)。
- **12:43–13:09 PDT 纯重启连败**：12:43 重启 2-13 上的语音同步器应用、12:47 单独重启 2-1 上的 `Holster.Pool` 监管进程，以及 13:05 全集群重启，均在 13:09 前被故障转移流量与冷启动惊群重新打爆（上游 `guilds` 限流器只限父协调进程而未限子频道同步器）[[21]](https://discord.com/blog/behind-the-scenes-of-the-3-25-26-voice-outage)。
- **13:43–15:30 PDT 上游限流配扩容恢复**：13:43 先在上游收紧创建限流并重启，邮箱仍在增长，但堵住的换成了 `gun` 监管进程，实例得以继续借用已建好的 `Holster.Pool` 池化连接、保持在 `etcd` 注册，只恢复了部分同步器；14:03 起逐台定向重启开始奏效；14:15 新增 15 台机器将集群扩至 30 台使单机负载减半；14:26 末台积压实例重启恢复，15:30 影响结束。事后改为 `PartitionSupervisor` 分片并补齐上游强制弃载与邮箱监控[[21]](https://discord.com/blog/behind-the-scenes-of-the-3-25-26-voice-outage)。

### 5.4 【示意】鉴权与反序列化后才做应用层弃载，6 倍洪峰把 CPU 烧光在拒单路径上

以下为按机制构造的示意场景，数字为算例。

某 2 核订单服务正常处理耗时 $`c_{\text{proc}} = 2.0`$ ms（容量 1,000 req/s），在业务控制器入口写了超限回 `503` 的弃载逻辑，1.5x 压测平稳上线。但请求到达该逻辑前已完成 TLS、JSON 反序列化与 JWT 验签，拒单还打一行同步警告日志，单次拒单耗 $`c_{\text{shed}} = 400`$ μs（$`\alpha = 0.20`$，$`M_{\max} = 5.0`$ 倍）。某日外部脚本失控叠加重试冲到 6,000 req/s（6x），拒掉 5,000 req/s 光说「不」就耗尽 2,000 CPU-ms/s：实例 CPU 100%，好吞吐跌为 0；混合直方图被快失败污染，`p50` 反而从 15 ms 降到 1 ms；探针排队超时触发摘除，把剩余节点推向 9x 负载。值班人员启用本机边车 Envoy `http_connection_manager_decode_headers`（50 μs，$`\alpha = 0.025`$）并给探针端口开 `ignore_global_conn_limit: true`，在同样 6x 冲击下好吞吐立即从 0 恢复至 $`1000 \times (1 - 6 \times 0.025) / (1 - 0.025) = 872`$ req/s，随后在网关对异常租户回 `429` + `Retry-After: 60` 收官。

## 第 6 章 · Runbook：过载与弃载排障、参数整定与应急止血清单

以下命令以 Envoy 管理端口 `127.0.0.1:9901` 为例，按值班止血先后顺序执行：

- [ ] **1. 拆开成功与拒单指标，防快失败假绿**：执行 `curl -s 'http://127.0.0.1:9901/stats?filter=(downstream_rq_(2xx|4xx|5xx)|overload)'`。若混合 `p50` 降到 1–2 ms 而 `2xx` 速率下跌或 `2xx` 的 `p50` 超基线 3 倍，判定为快失败污染，后续只盯 `2xx` 好吞吐与 `2xx` 时延。
- [ ] **2. 核查 100 ms 窗口最小排队逗留时间**：检查执行器 `minDelay`（如 Folly `Codel::getMinDelay()`）。若连续 100 ms 最小排队超 5 ms，立即开启自适应 LIFO 与过载出队剥离（排队超 10 ms 或客户端超时 33% 直接淘汰）。
- [ ] **3. 豁免健康检查与隔离控制面心跳**：检查后端健康主机数与 `etcd`/Consul 租约过期计数。若过载期实例被探针摘除，立即对探针监听器设 `ignore_global_conn_limit: true`，并将服务发现心跳移出业务共享连接池。
- [ ] **4. 核对 Overload Manager 压力与容器模式**：执行 `curl -s 'http://127.0.0.1:9901/stats?filter=^overload\.'` 查看 `pressure`、`scale_percent` 与 `shed_load_count`。容器 CPU 打满而 `cpu_utilization` 压力偏低时，检查是否漏设 `mode: CONTAINER`。
- [ ] **5. 核算拒绝成本系数并前移弃载点**：运行 `python3 -c 'm=6.0; a=0.20; print("M_max=", round(1/a,1), "goodput=", round(max(0,(1-m*a)/(1-a)),3))'`。若入站倍数 `m > 0.5 / a`，立即把拦截点从应用层前移至 Envoy `http_connection_manager_decode_headers`、`http2_server_reset_stream_on_begin_headers` 或宿主机 `iptables`（白名单放行探针网段；Envoy 的全局下游连接上限按文档设在文件描述符上限的一半以下）。
- [ ] **6. 先砍低优批处理与高内存单流**：检查 `priority_load_shed` 过滤器的 `shed`、`bucket_unmatched` 与 `header_invalid` 计数，确认边界已剥离外部伪造优先级头；内存告急时启用 `reset_high_memory_stream`（`minimum_account_to_track_power_of_two: 20`，在 85%–95% 堆区间从 `>= 128` MiB 流起逐桶重置）。
- [ ] **7. 多跳链路开启 128 用户分群透传**：若单跳弃载 30%–50% 而端到端成功率跌破 10%，改为在入口按用户 ID（禁用会话 ID）哈希打 0–127 分群号并每小时轮换盐值，全链路对齐淘汰同一批低分群请求。
- [ ] **8. 切断弃载触发的立即重试**：确认单租户超限回 `429`、系统过载回 `503` + `Retry-After`；内部全局过载回「过载勿重试」标志，并在上游开启客户端自适应限流（`K` 取 `1.1–2.0` 或开 Envoy `admission_control`）。
- [ ] **9. 加死区与区间缩放消除拍振**：若弃载率呈几十秒周期锯齿跳变，将单点 `threshold` 改为 `[0.80, 0.95]` 的 `scaled` 触发器，或引入 0.70–0.80 利用率死区与 120 s 满量程斜率限制。
- [ ] **10. 解除 HPA 屏蔽并做超崩溃点回归压测**：若 `shed_load_count` 增长而副本数未动，确认已压住重试与冷启动惊群后手动扩容，事后将扩容水线调至弃载线至少 15 个百分点以下；大版本上线前用 3x–5x 流量压测验证好吞吐平直且撤流后能自动恢复。

## 延伸阅读

- 📎 [CTL-02｜控制论底座｜排队论给控制器的约束：利特尔定律、利用率拐点、尾延迟放大与滞后信号](./02-queueing-for-controllers.md)：为什么均值队列长度滞后，最小排队逗留时间更早反映饱和。
- 📎 [CTL-03｜控制论底座｜亚稳态故障：触发与维持效应、迟滞环、重试放大与恢复所需的降载深度](./03-metastable-failures.md)：超时废品与重试放大如何锁死亚稳态，以及恢复期降载深度计算。
- 📎 [CTL-04｜控制论底座｜控制器振荡与稳定性：采样周期、PID 与积分饱和、抖动抑制与多控制器互扰](./04-oscillation-stability.md)：死区、PID 积分限幅与多环互扰的稳定性判据。
- 📎 [CTL-05｜过载与准入｜自适应并发限制：AIMD、Vegas、Gradient 算法、最小 RTT 估计与并发上限漂移](./05-adaptive-concurrency.md)：与弃载器配对运行的动态并发上限控制器。
- 📎 [CTL-07｜过载与准入｜重试预算与截止时间传播：重试放大算术、客户端自适应限流与 deadline 透传](./07-retry-budget-deadline.md)：客户端自适应限流、重试令牌桶与跨跳剩余截止时间透传。
- 📎 [CTL-08｜过载与准入｜熔断与异常摘除的动态行为：半开探测、恢复振荡、摘除上限与负载均衡联动](./08-circuit-breaker-outlier.md)：实例拒单与上游异常摘除、恐慌阈值的耦合。
- 📎 [CTL-09｜伸缩与编排｜自动扩缩控制环：HPA 算法与稳定窗口、KEDA 事件驱动、节点扩缩时延与冷启动](./09-autoscaling-loops.md)：弃载如何填补分钟级扩容空窗并避免屏蔽扩容信号。
- 📎 [SRE-10｜地基｜容量与过载：排队论、利用率与压测](https://zyaochen.github.io/sre-runbook/10-capacity-overload/)、[NET-13｜边缘接入与 DDoS 防护](https://zyaochen.github.io/sre-network/13-edge-ddos-outages/) 与 [DATA-04｜连接池、执行计划与雪崩保护](https://zyaochen.github.io/sre-data/04-pool-slowquery-overload/)：容量压测、网络边缘清洗与存储侧 SQL 熔断。

## 参考文献

[1] Ben Maurer. Fail at Scale: Reliability in the face of rapid change. ACM Queue, Vol. 13, No. 8 (2015) [https://queue.acm.org/detail.cfm?id=2839461](https://queue.acm.org/detail.cfm?id=2839461)

[2] Kathleen Nichols, Van Jacobson. Controlling Queue Delay. ACM Queue, Vol. 10, No. 5 (2012) [https://queue.acm.org/detail.cfm?id=2209336](https://queue.acm.org/detail.cfm?id=2209336)

[3] Kathleen Nichols, Van Jacobson, Andrew McGregor, Jana Iyengar. RFC 8289: Controlled Delay Active Queue Management. IETF (2018) [https://www.rfc-editor.org/rfc/rfc8289](https://www.rfc-editor.org/rfc/rfc8289)

[4] Meta Platforms. folly/executors/Codel.cpp and Codel.h (main branch, 2026) [https://github.com/facebook/folly/blob/main/folly/executors/Codel.cpp](https://github.com/facebook/folly/blob/main/folly/executors/Codel.cpp)

[5] David Yanacek. Using load shedding to avoid overload. Amazon Builders' Library (2019) [https://aws.amazon.com/builders-library/using-load-shedding-to-avoid-overload/](https://aws.amazon.com/builders-library/using-load-shedding-to-avoid-overload/)

[6] Alejandro Forero Cuervo. Site Reliability Engineering, Chapter 21: Handling Overload. Google (2016) [https://sre.google/sre-book/handling-overload/](https://sre.google/sre-book/handling-overload/)

[7] Mike Ulrich. Site Reliability Engineering, Chapter 22: Addressing Cascading Failures. Google (2016) [https://sre.google/sre-book/addressing-cascading-failures/](https://sre.google/sre-book/addressing-cascading-failures/)

[8] Envoy Project. Overload manager (latest documentation, 2026) [https://www.envoyproxy.io/docs/envoy/latest/configuration/operations/overload_manager/overload_manager](https://www.envoyproxy.io/docs/envoy/latest/configuration/operations/overload_manager/overload_manager)

[9] Envoy Project. Priority Load Shed filter (latest documentation, 2026) [https://www.envoyproxy.io/docs/envoy/latest/configuration/http/http_filters/priority_load_shed_filter](https://www.envoyproxy.io/docs/envoy/latest/configuration/http/http_filters/priority_load_shed_filter)

[10] Envoy Project. Admission Control filter (latest documentation, 2026) [https://www.envoyproxy.io/docs/envoy/latest/configuration/http/http_filters/admission_control_filter](https://www.envoyproxy.io/docs/envoy/latest/configuration/http/http_filters/admission_control_filter)

[11] Paul Tarjan. Scaling your API with rate limiters. Stripe Engineering Blog (2017) [https://stripe.com/blog/rate-limiters](https://stripe.com/blog/rate-limiters)

[12] Paul Tarjan. Scaling your API with rate limiters (GitHub Gist, 0-rate-limiters.md) (2017) [https://gist.github.com/ptarjan/e38f45f2dfe601419ca3af937fff574d](https://gist.github.com/ptarjan/e38f45f2dfe601419ca3af937fff574d)

[13] Manuel Correa, Arthur Gonigberg, Daniel West. Keeping Netflix Reliable Using Prioritized Load Shedding. Netflix TechBlog (2020) [https://netflixtechblog.com/keeping-netflix-reliable-using-prioritized-load-shedding-6cc827b02f94](https://netflixtechblog.com/keeping-netflix-reliable-using-prioritized-load-shedding-6cc827b02f94)

[14] Jakob Holdgaard Thomsen, Vladimir Gavrilenko, Jesper Lindstrom Nielsen. Cinnamon: Using Century Old Tech to Build a Mean Load Shedder. Uber Engineering Blog (2023) [https://www.uber.com/us/en/blog/cinnamon-using-century-old-tech-to-build-a-mean-load-shedder/](https://www.uber.com/us/en/blog/cinnamon-using-century-old-tech-to-build-a-mean-load-shedder/)

[15] Dhyanam Vaidya, Prathamesh Deshpande, Mike Ma. How Uber Conquered Database Overload: The Journey from Static Rate-Limiting to Intelligent Load Management. Uber Engineering Blog (2026) [https://www.uber.com/us/en/blog/from-static-rate-limiting-to-intelligent-load-management/](https://www.uber.com/us/en/blog/from-static-rate-limiting-to-intelligent-load-management/)

[16] Hao Zhou, Ming Chen, Qian Lin, Yong Wang, Xiaobin She, Sifan Liu, Rui Gu, Beng Chin Ooi, Junfeng Yang. Overload Control for Scaling WeChat Microservices. ACM SoCC (2018) [https://arxiv.org/abs/1806.04075](https://arxiv.org/abs/1806.04075)

[17] Inho Cho, Ahmed Saeed, Joshua Fried, Seo Jin Park, Mohammad Alizadeh, Adam Belay. Overload Control for µs-scale RPCs with Breakwater. USENIX OSDI (2020) [https://www.usenix.org/conference/osdi20/presentation/cho](https://www.usenix.org/conference/osdi20/presentation/cho)

[18] Mark Nottingham, Roy T. Fielding. RFC 6585: Additional HTTP Status Codes. IETF (2012) [https://www.rfc-editor.org/rfc/rfc6585](https://www.rfc-editor.org/rfc/rfc6585)

[19] Roy T. Fielding, Mark Nottingham, Julian Reschke. RFC 9110: HTTP Semantics. IETF (2022) [https://www.rfc-editor.org/rfc/rfc9110](https://www.rfc-editor.org/rfc/rfc9110)

[20] Vlad Fedorov. Addressing GitHub's recent availability issues. The GitHub Blog (2026) [https://github.blog/news-insights/company-news/addressing-githubs-recent-availability-issues-2/](https://github.blog/news-insights/company-news/addressing-githubs-recent-availability-issues-2/)

[21] Bo Ingram, Stephen Birarda. You've Got (Too Much) Mail: Behind the Scenes of the 3/25/26 Voice Outage. Discord Engineering Blog (2026) [https://discord.com/blog/behind-the-scenes-of-the-3-25-26-voice-outage](https://discord.com/blog/behind-the-scenes-of-the-3-25-26-voice-outage)

[22] Jakub Oleksy. GitHub availability report: August 2026. The GitHub Blog (2026) [https://github.blog/news-insights/company-news/github-availability-report-august-2026/](https://github.blog/news-insights/company-news/github-availability-report-august-2026/)

[23] Jakob Holdgaard Thomsen, Vladimir Gavrilenko, Jesper Lindstrom Nielsen, Timothy Smyth. PID Controller for Cinnamon. Uber Engineering Blog (2023) [https://www.uber.com/blog/pid-controller-for-cinnamon/](https://www.uber.com/blog/pid-controller-for-cinnamon/)

---

上一篇：[CTL-05｜过载与准入｜自适应并发限制：AIMD、Vegas、Gradient 算法、最小 RTT 估计与并发上限漂移](./05-adaptive-concurrency.md) · [目录](./README.md) · 下一篇：[CTL-07｜过载与准入｜重试预算与截止时间传播：重试放大算术、客户端自适应限流与 deadline 透传](./07-retry-budget-deadline.md)
