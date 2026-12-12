# CTL-05｜过载与准入｜自适应并发限制：AIMD、Vegas、Gradient 算法、最小 RTT 估计与并发上限漂移

> **一句话**：静态请求速率（req/s）阈值在单请求耗时变长时立刻失配，自适应并发限制把 TCP 拥塞窗口搬到 RPC 准入层，用当前往返时延（RTT）与无载最小 RTT 的比值动态收放信号量，把在途请求数卡在容量拐点附近；这条回路能否站稳，取决于能否防住快路径把基准 RTT 向下压穿，以及长过载重置或空闲探顶把并发上限向上推飞。
>
> 🎯 **这篇文档解决什么问题**：线上有四个反直觉现象。配了 1,200 req/s 静态令牌桶，一次慢查询把平均耗时从 20 ms 拉到 40 ms 后服务照样雪崩；开了 Envoy 自适应并发过滤器，CPU 利用率不到 30%、`gradient` 稳定在 1.0，每分钟却规律性冒出一批 HTTP 503；服务经历十分钟持续过载，并发上限反而一轮比一轮高，时延跟着涨到 200 ms；容器远未 OOM，Gitaly 的 AIMD 并发上限却在 60 与 20 之间每小时来回对折，拉代码请求排满 60 s 超时失败。
>
> 使用方式：第 1 章用利特尔定律算清为什么管在途并发比管静态 RPS 更稳，以及 RPC 与 TCP 拥塞窗口的四处差异；第 2 章拆解 AIMD、Vegas、Gradient 与 Gradient2 的控制律与不动点；第 3 章分析最小 RTT 测不准原理与向下锁死、向上漂移机制；第 4 章解剖 Envoy 双定时器状态机、探测丢包代价及四层护栏；第 5 章读三起公开事故与一个示意场景。值班排障可直接翻到第 6 章。文中公开资料核对于 2026 年 12 月。

## 导读 · 先给结论

- **静态 RPS 守不住单请求成本变化，并发上限靠利特尔定律自动折算容量**：按利特尔定律 $`L = \lambda W`$[[1]](https://people.cs.umass.edu/~emery/classes/cmpsci691st/readings/OS/Littles-Law-50-Years-Later.pdf)，32 核服务在 20 ms 耗时下容量为 1,600 req/s；耗时翻倍到 40 ms 时容量降为 800 req/s，1,200 req/s 的静态令牌桶仍按原速率放行（真实容量的 1.5 倍，每秒积压 400 个请求），而 `L = 40` 的并发上限会自动把放行压回 800 req/s。压测写死的静态并发上限同样会随拓扑变更、扩缩容与新代码发布而过期[[3]](https://netflixtechblog.com/performance-under-load-3e6fa9a60581)。
- **四类算法是在稳态锯齿、降容速度与基线漂移之间做交换**：AIMD 靠超时或拒绝退避，多调用方下保证公平收敛[[5]](https://web.stanford.edu/class/cs244/papers/cong_av.pdf)，但以 30 s 为周期减半后从 20 爬回 60 要花 1,200 s（20 min）[[19]](https://docs.gitlab.com/administration/gitaly/concurrency_limiting/)；TCP Vegas 用死区 $`[\alpha, \beta]`$ 消除了稳态锯齿[[7]](https://web.stanford.edu/class/cs244/papers/tcp_vegas.pdf)，但突发降容时线性减窗太慢；Gradient 按时延比值乘性缩放并加 $`\sqrt{L}`$ 余量，兼顾快降与冷启动[[10]](https://github.com/Netflix/concurrency-limits/blob/main/concurrency-limits-core/src/main/java/com/netflix/concurrency/limits/limit/GradientLimit.java)；Gradient2 用 600 窗长均线替代 `minRTT` 躲开快请求毛刺，代价是数分钟长过载下长均线会被拉高[[11]](https://github.com/Netflix/concurrency-limits/blob/main/concurrency-limits-core/src/main/java/com/netflix/concurrency/limits/limit/Gradient2Limit.java)。
- **最小 RTT 与最大吞吐无法同时测准**：无排队时延只在拐点左侧可见，瓶颈吞吐只在拐点右侧可见[[13]](https://queue.acm.org/detail.cfm?id=3022184)。不排空队列就周期性重置基准，本文算例里 6 轮带载重置会把并发上限从 30 推高到 305、RTT 拉到 200 ms[[18]](https://www.uber.com/us/en/blog/cinnamon-auto-tuner-adaptive-concurrency-in-the-wild/)；反之，2 ms 的健康检查混入采样压穿 `minRTT` 后，正常 28 ms 请求会在 8 个采样窗内把上限从 100 砸到 3[[14]](https://www.envoyproxy.io/docs/envoy/latest/configuration/http/http_filters/adaptive_concurrency_filter)。
- **主动排空测 `minRTT` 有明确的 503 代价，零抖动会让全集群同步掉坑**：Envoy 默认把探测期并发钉在 `min_concurrency = 3` 采满 50 个请求[[15]](https://www.envoyproxy.io/docs/envoy/latest/api-v3/extensions/filters/http/adaptive_concurrency/v3/adaptive_concurrency.proto)；单实例 500 req/s、无载 RTT 20 ms 时，探测窗持续 333 ms、窗内拒绝率 70%（60 s 周期均摊 0.39%）。开启 15% 抖动配单次跨节点重试可将重叠率压至 3.7%；调高 `min_concurrency` 至 25 并用 `min_concurrency_limit` 拆开过载底线可把探测丢包降为 0%。
- **信号口径与许可守恒决定上线成败**：拿 `p50` 代入利特尔定律会漏掉长尾积压[[17]](https://github.com/envoyproxy/envoy/issues/18152)；把大部分可回收的活跃文件页缓存算进 cgroup 内存压力会让 AIMD 反复误砍[[20]](https://gitlab.com/gitlab-com/gl-infra/production/-/work_items/20875)；异步队列丢任务吞掉完成回调则会泄漏信号量许可，直至把有效并发锁死为 0[[22]](https://github.com/Netflix/concurrency-limits/issues/190)。

本篇在全书四个维度里的位置：信号与时延是主轴，控制器用当前时延与无载基准之比推算排队深度，分位数选择与快路径隔离决定传感器是否失真；增益与稳定对应 AIMD 退避率、Vegas 对数死区与 Gradient 的 $`[0.5, 2.0]`$ 截断及平方根余量；执行与爆炸半径体现在客户端阻塞与服务端快速返回 503 的分工，以及探测窗全集群同步限流的半径抑制；护栏与回退对应空闲防上漂、50 窗协方差校验、关键度分池与运行时旁路开关。回路一般定义见 [CTL-01](./01-feedback-loop-anatomy.md)，利特尔定律与拐点见 [CTL-02](./02-queueing-for-controllers.md)，重试维持效应见 [CTL-03](./03-metastable-failures.md)，多控制器振荡见 [CTL-04](./04-oscillation-stability.md)。

![自适应并发回路以最小 RTT 为基准动态收放信号量](assets/05-adaptive-concurrency/fig-01.svg)

| 章节 | 回答的线上问题 | 核心机制 | 首选工具 |
|---|---|---|---|
| 第 1 章 · 并发上限与利特尔定律 | 为什么配了静态 RPS 限流还会被慢查询打崩 | $`L = \lambda W`$ 成本折算、RPC 与 TCP 四处差异 | 活跃并发监控、均值与 `p50` 对照 |
| 第 2 章 · 四类自适应算法 | AIMD、Vegas、Gradient、Gradient2 差在哪 | 加增乘减、队列死区、梯度缩放、长短双均线 | `Netflix/concurrency-limits`、`calc/05.py` |
| 第 3 章 · 最小 RTT 与上限漂移 | 为什么上限会锁死在底线或一路涨破天际 | 测不准原理、快路径污染、带载重置正反馈 | 50 窗协方差、`inflight` 动态上界 |
| 第 4 章 · Envoy 实现与四层护栏 | 为什么健康集群开启自适应并发后周期性冒 503 | 双定时器、`min_concurrency` 代价、许可防漏 | Envoy `gradient_controller.*` 指标 |
| 第 5 章 · 典型故障与公开事故 | 真实生产环境里自适应限流踩过哪些坑 | 带载重置上漂、页缓存误判、单机静态限流失配 | Uber、GitLab、Discord 公开复盘 |
| 第 6 章 · Runbook | 值班遇到限流误杀或上限失控怎么快速定位 | 12 条量化检查项与应急旁路 | Envoy 管理接口、PromQL、复算脚本 |

## 第 1 章 · 为什么管在途并发而不是静态 RPS：利特尔定律把成本变化吸收进窗口

许多过载事故爆发前，网关的静态 RPS 阈值根本没有触发：入站请求数没变，只是单次请求变慢了。把准入控制变量从每秒请求数换成在途请求数（in-flight），是让限流器跟上容量变化的第一步。

### 1.1 静态 RPS 阈值与静态并发上限各坏在哪一边

Google SRE 第 21 章指出，把服务容量建模成固定的每秒查询数，或用请求表面静态特征充当资源消耗代理，往往是个糟糕的指标，因为不同查询的资源开销差异很大，且会随发起请求的客户端代码、时段乃至软件新版本而变化[[2]](https://sre.google/sre-book/handling-overload/)。

用 `calc/05.py` 的示意算例对比两者。设某实例有 32 个工作线程，正常查询每请求占用线程 20 ms，真实容量为 $`32 / 0.020 = 1,600\text{ req/s}`$。运维按 75% 利用率设了 `1,200 req/s` 静态令牌桶，平时平均在途数仅 $`1,200 \times 0.020 = 24`$。当慢查询或下游抖动使单次耗时翻倍到 40 ms，真实容量降为 $`32 / 0.040 = 800\text{ req/s}`$：

- **静态令牌桶（1,200 req/s）**：只数请求个数，继续每秒放进 1,200 个请求，达到当前容量的 1.5 倍，等待队列以每秒 400 个请求的速度膨胀，几秒内拖超时客户端并诱发重试放大。
- **并发信号量（`L = 40`）**：限制同一时刻最多 40 个请求在途（32 个执行 + 8 个短缓冲），超限立即返回 HTTP 503。耗时翻倍至 40 ms 后，槽位周转放慢，信号量按 $`\lambda = L / W`$ 自动把放行速率压回 800 req/s，平均时延封顶在 $`40 / 800 = 50\text{ ms}`$[[1]](https://people.cs.umass.edu/~emery/classes/cmpsci691st/readings/OS/Littles-Law-50-Years-Later.pdf)[[4]](https://github.com/Netflix/concurrency-limits)。

![耗时翻倍至 40 ms 时，并发上限自动压回真实容量](assets/05-adaptive-concurrency/fig-02.svg)

既然并发信号量能吸收耗时变化，只配静态 `L = 40` 够不够？Netflix 的实践结论是否定的：压测测出的并发上限只在那一刻有效，局部故障、自动扩缩与影响延迟的代码上线都会让它很快过期[[3]](https://netflixtechblog.com/performance-under-load-3e6fa9a60581)。例如原本 20 ms 耗时里只有 2 ms 本地 CPU、18 ms 远程 I/O，当远程服务扩容但网络时延升至 80 ms 时，写死的 `L = 40` 会把吞吐硬卡在 $`40 / 0.080 = 500\text{ req/s}`$ 造成误拒；若平时迁就 I/O 设成 `L = 300`，一旦流量切回 CPU 密集路径，300 并发抢 32 核又会引发严重锁争用。容量拐点对应的最优并发度 $`L^*`$ 本身需要随工况实时跟踪。

### 1.2 把 TCP 拥塞窗口搬到 RPC：四处不一样的地方

发送端靠丢包与 RTT 动态调节拥塞窗口 `cwnd` 的最佳工作点是带宽时延积（BDP），即瓶颈速率 $`\mu`$ 与无排队时延 $`\text{RTT}_{\text{noLoad}}`$ 之积[[13]](https://queue.acm.org/detail.cfm?id=3022184)：

$$L^* = \mu \cdot \text{RTT}_{\text{noLoad}}$$

$`L < L^*`$ 时吞吐随 $`L`$ 线性上升、RTT 平直贴近 $`\text{RTT}_{\text{noLoad}}`$；$`L > L^*`$ 时吞吐饱和在 $`\mu`$，多出的 $`L - L^*`$ 全部变成常驻队列，RTT 按 $`L / \mu`$ 线性抬高[[4]](https://github.com/Netflix/concurrency-limits)。自适应并发把 `cwnd` 搬到了 RPC 准入层，但面对四处结构差异：

1. **单请求成本跨三个数量级**：TCP 报文大多贴近 1.5 KB MTU，而同一 RPC 端口既走 0.2 ms 的健康检查、1 ms 的缓存命中，也走 25 ms 的常规读写与 1,000 ms 的重查询（示意数字），处理复杂度与数据量差异很大[[11]](https://github.com/Netflix/concurrency-limits/blob/main/concurrency-limits-core/src/main/java/com/netflix/concurrency/limits/limit/Gradient2Limit.java)。
2. **利特尔定律只认算术均值，不认 `p50`**：Envoy Issue #18152 中，用户见流量 35 req/s、`p50` 时延 20 ms，算出 $`35 \times 0.020 = 0.7`$，以为 `min_concurrency = 5` 足够，线上仍偶发 503[[17]](https://github.com/envoyproxy/envoy/issues/18152)。利特尔定律里的 $`W`$ 是含长尾的算术均值[[1]](https://people.cs.umass.edu/~emery/classes/cmpsci691st/readings/OS/Littles-Law-50-Years-Later.pdf)：按 `calc/05.py` 复算，95% 请求 20 ms、5% 请求 1,000 ms 时，`p50` 仍是 20 ms，真实均值却是 69.0 ms，平均在途达 2.42（那 5% 慢查询独占 1.75），几条慢请求叠在一起就会越过 5。
3. **长期处于应用受限（app-limited）状态**：低谷期 `inflight` 远小于 `limit`，此时无排队、RTT 紧贴 `minRTT`。若不校验 `inflight` 利用率就盲目加窗，空闲几小时后 `limit` 会涨到硬顶（如 1,000），洪峰到来时瞬间洞穿后端[[6]](https://github.com/Netflix/concurrency-limits/blob/main/concurrency-limits-core/src/main/java/com/netflix/concurrency/limits/limit/AIMDLimit.java)[[18]](https://www.uber.com/us/en/blog/cinnamon-auto-tuner-adaptive-concurrency-in-the-wild/)。
4. **超限执行快速拒绝而非深缓冲**：服务端排队本身消耗内存与连接，超限通常毫秒级返回 HTTP 503 / 429 或 gRPC `UNAVAILABLE`，仅留极短缓冲[[4]](https://github.com/Netflix/concurrency-limits)。

### 1.3 客户端与服务端的分工

Netflix `concurrency-limits` 推荐服务端采用基于时延的算法（Vegas、Gradient2）守住自身与下游容量，在队列刚抬头时快速拒绝；无中心协调下，单慢节点拒掉请求后，上游负载均衡做 1 次跨实例重试几乎 100% 落到健康副本，不会引发重试风暴[[3]](https://netflixtechblog.com/performance-under-load-3e6fa9a60581)[[4]](https://github.com/Netflix/concurrency-limits)。客户端侧则用阻塞等待或基于丢包错误率的 AIMD 节流批处理与重试：Cloudflare 在 Thanos 前放置参照 Netflix 思路的 AIMD 自适应代理，探针错误率越过阈值时按失败率比例收紧批处理并发窗口，让低优先级的回溯批处理不挤占值班排障查询[[23]](https://blog.cloudflare.com/safe-change-at-any-scale/)；混合调用方还可按关键度切分配额（如 `live` 占 90%、`batch` 占 10%），过载时优先保实时链路[[2]](https://sre.google/sre-book/handling-overload/)[[4]](https://github.com/Netflix/concurrency-limits)。

## 第 2 章 · 四种自适应算法：AIMD、Vegas、Gradient 与 Gradient2 的控制律

拿到每个采样窗口的丢包或时延样本后，下一拍并发上限 $`L_{k+1}`$ 怎么更新？工程界主流方案归结为 AIMD、TCP Vegas、Gradient 与 Gradient2 四条控制律。

![四类自适应并发算法的信号、控制律与漂移边界](assets/05-adaptive-concurrency/fig-03.svg)

### 2.1 AIMD：靠超时和拒绝探顶，公平收敛但带锯齿与慢爬坡

AIMD 只看二值过载信号（丢包拒绝或超时）[[5]](https://web.stanford.edu/class/cs244/papers/cong_av.pdf)[[6]](https://github.com/Netflix/concurrency-limits/blob/main/concurrency-limits-core/src/main/java/com/netflix/concurrency/limits/limit/AIMDLimit.java)：

$$L_{k+1} = \begin{cases} \max\!\left(L_{\min},\, \lfloor b_D \cdot L_k \rfloor\right), & \text{若发生拒绝或 } \text{RTT} > \tau_{\text{timeout}} \\ \min(L_{\max},\, L_k + a_I), & \text{若无错且 } 2 \cdot \text{inflight} \ge L_k \\ L_k, & \text{其余情况（应用受限冻结）} \end{cases}$$

Chiu 与 Jain 在 1989 年证明，四类线性增减组合（AIAD、AIMD、MIAD、MIMD）里，只有 AIMD（$`a_I > 0, 0 < b_D < 1`$）能从任意初值同时收敛到高效率与多方公平[[5]](https://web.stanford.edu/class/cs244/papers/cong_av.pdf)：加性增长沿 45° 线推进保持差值不变，乘性退避沿径向回缩把差值按 $`b_D`$ 等比压缩。按 `calc/05.py` 复算，共享容量 80 的两个调用方从 $`x_1 = 10, x_2 = 70`$（Jain 公平指数 0.6400）出发，在 $`a_I = 2, b_D = 0.75`$ 下迭代 14 拍升至 0.8559，第 28 拍达 0.9591。

Netflix `AIMDLimit.java` 默认取 `minLimit = 20`、`maxLimit = 200`、`backoffRatio = 0.9`、超时 5 s，并用 `inflight * 2 >= currentLimit` 防空闲上漂[[6]](https://github.com/Netflix/concurrency-limits/blob/main/concurrency-limits-core/src/main/java/com/netflix/concurrency/limits/limit/AIMDLimit.java)。纯 AIMD 做服务端限流有两处短板：一是只能等请求超时或报错才退避，稳态不停锯齿探顶；二是快砍慢爬的时间常数极度不对称。GitLab Gitaly 每 30 s 校准一次：正常 `+1`，cgroup 内存超 90% 或 CPU 节流达 50% 时 `×0.5`[[19]](https://docs.gitlab.com/administration/gitaly/concurrency_limiting/)。从 `max_limit = 60` 连续两次砍半到 `min_limit = 20` 只需 60 s，而按每 30 s 加 1 爬回 60 要花 40 个周期即 1,200 s（20 min）。CockroachDB 的弹性准入控制器同样采用快降慢升，但调的是弹性任务令牌桶的 CPU 利用率上限而非并发数，降升步长比为 2 倍（2.5 s 窗口追踪 `p99` 调度延迟 1 ms 目标，超标减 $`2\Delta`$、达标且有请求在等时加 $`1\Delta`$），并用约 0.1%/s 的小步长与 2.5 s 长窗口减少振荡[[24]](https://www.cockroachlabs.com/blog/goroutine-scheduling-elastic-admission-control-cockroachdb/)。

### 2.2 TCP Vegas：用吞吐差估算排队长度，靠死区消除稳态锯齿

Brakmo 与 Peterson 在 1995 年提出的 TCP Vegas 用历史最小 RTT 作无排队标尺[[7]](https://web.stanford.edu/class/cs244/papers/tcp_vegas.pdf)：期望吞吐 $`L / \text{RTT}_{\text{noLoad}}`$ 减去实际吞吐 $`L / \text{RTT}_{\text{actual}}`$，再乘回 $`\text{RTT}_{\text{noLoad}}`$，得到滞留在队列里的额外请求数估计值 $`Q_{\text{est}}`$[[9]](https://github.com/Netflix/concurrency-limits/blob/main/concurrency-limits-core/src/main/java/com/netflix/concurrency/limits/limit/VegasLimit.java)：

$$Q_{\text{est}} = L \cdot \left(1 - \frac{\text{RTT}_{\text{noLoad}}}{\text{RTT}_{\text{actual}}}\right)$$

当 $`Q_{\text{est}} < \alpha`$ 时加窗，$`Q_{\text{est}} > \beta`$ 时减窗，落在死区 $`[\alpha, \beta]`$ 内保持不变。原版 TCP Vegas 取 $`\alpha = 1, \beta = 3`$，吞吐比 Reno 提升 37%–71%，丢包重传降至五分之一到二分之一[[7]](https://web.stanford.edu/class/cs244/papers/tcp_vegas.pdf)。高并发下固定常数 $`[3, 6]`$ 太窄（$`L = 500`$ 时约 0.6% 的时延上涨就停止加窗、约 1.2% 就触发减窗），Netflix `VegasLimit.java` 定义对数步长 $`\text{LOG10}(L) = \max(1, \lfloor \log_{10} L \rfloor)`$，令 `threshold = LOG10(L)`、`alpha = 3 · LOG10(L)`、`beta = 6 · LOG10(L)`（无排队 $`Q_{\text{est}} \le \text{threshold}`$ 时快增 `+beta`，其余每次加减 `LOG10(L)`）[[9]](https://github.com/Netflix/concurrency-limits/blob/main/concurrency-limits-core/src/main/java/com/netflix/concurrency/limits/limit/VegasLimit.java)：`L = 20` 时死区为 `[3, 6]`，`L = 100` 时扩为 `[6, 12]`，`L = 1,000` 时为 `[9, 18]`。Vegas 消除了稳态锯齿，但减窗仍是线性的，遇到下游容量突降时退避过慢。

### 2.3 Gradient：按时延比值乘性缩放，用平方根余量兼顾快探与稳态

Netflix 的 `GradientLimit` 与 Envoy 的 `GradientController` 直接用带缓冲的基准时延除以采样时延算出比例梯度 $`g`$，乘性缩放窗口后再加平方根探顶余量[[3]](https://netflixtechblog.com/performance-under-load-3e6fa9a60581)[[10]](https://github.com/Netflix/concurrency-limits/blob/main/concurrency-limits-core/src/main/java/com/netflix/concurrency/limits/limit/GradientLimit.java)[[16]](https://github.com/envoyproxy/envoy/blob/main/source/extensions/filters/http/adaptive_concurrency/controller/gradient_controller.cc)。两套源码在截断上界与平滑上略有不同：

- **Netflix `GradientLimit`**：默认 `rttTolerance = 2.0`，梯度截断在 $`[0.5, 1.0]`$，$`L_{\text{raw}} = L \cdot g + \max(4, \lfloor\sqrt{L}\rfloor)`$，仅在减窗（$`L_{\text{raw}} < L`$）时做 `smoothing = 0.2` 的指数平滑[[10]](https://github.com/Netflix/concurrency-limits/blob/main/concurrency-limits-core/src/main/java/com/netflix/concurrency/limits/limit/GradientLimit.java)。
- **Envoy `GradientController`**：默认 `buffer = 25%`，梯度截断在 $`[0.5, 2.0]`$，无额外平滑[[15]](https://www.envoyproxy.io/docs/envoy/latest/api-v3/extensions/filters/http/adaptive_concurrency/v3/adaptive_concurrency.proto)[[16]](https://github.com/envoyproxy/envoy/blob/main/source/extensions/filters/http/adaptive_concurrency/controller/gradient_controller.cc)：

$$g = \text{clamp}\!\left(\frac{\text{minRTT} \cdot (1 + B)}{\text{sampleRTT}},\, 0.5,\, 2.0\right), \qquad L_{\text{new}} = \left\lfloor L_{\text{old}} \cdot g + \sqrt{L_{\text{old}} \cdot g} \right\rfloor$$

平方根余量在低位（$`L = 16`$ 加 4，+25%）快速起步，在高位（$`L = 400`$ 加 20，+5%）温和探顶。在持续过载（$`0.5 \le g < 1.0`$）下，不动点方程 $`L^* = g L^* + \text{headroom}`$ 有封闭解：固定余量 $`q = 4`$ 解得 $`L^* = 4 / (1 - g)`$，Netflix $`\max(4, \sqrt{L})`$ 余量在 $`\sqrt{L} \ge 4`$ 时解得 $`L^* = 1 / (1 - g)^2`$，Envoy $`\sqrt{g L}`$ 余量解得 $`L^* = g / (1 - g)^2`$。当 $`g = 0.8`$ 时三者平衡点分别为 20.0、25.0 和 20.0；即便打到底线 $`g = 0.5`$，平衡点仍停在 8.0、8.0（$`\sqrt{L}`$ 低于 4，余量取 4）和 2.0（Envoy 另有 `min_concurrency_limit` 托底），不会归零饿死。

图 4 给出 36 拍同场仿真（`calc/05.py`，无载 RTT 20 ms，第 0–12 拍真实 BDP 为 50，第 13–24 拍跌至 20，第 25–36 拍恢复 50）：起跑期 Gradient 在第 4、8、12 拍升至 38、64、71，Vegas 停在 55 无抖动，AIMD 冲到 68 后锯齿回落至 38、32、28、76；第 13 拍降容后，Gradient 在第 14、16、19、22、24 拍迅速压至 61、52、42、37、35，而 Vegas 每拍仅退 1，第 24 拍仍停在 43；恢复期 Gradient 在第 28 拍回到 59、第 32 拍回到 71。

![下游容量跌至 20 时 Gradient 快降而 Vegas 慢退](assets/05-adaptive-concurrency/fig-04.svg)

### 2.4 Gradient2：长短双均线替代最小 RTT，躲开快路径偏置

历史最小值只要混入几次缓存命中或参数校验拒绝，就会把 `minRTT` 钉死在正常请求达不到的低位[[11]](https://github.com/Netflix/concurrency-limits/blob/main/concurrency-limits-core/src/main/java/com/netflix/concurrency/limits/limit/Gradient2Limit.java)。Netflix `Gradient2Limit.java` 改用双均线比值：外层 `WindowedLimit` 每 1 s（攒够至少 10 个样本，忽略 `< 100 μs` 样本）算当前均值 `shortRtt`[[12]](https://github.com/Netflix/concurrency-limits/blob/main/concurrency-limits-core/src/main/java/com/netflix/concurrency/limits/limit/WindowedLimit.java)，内层 `ExpAvgMeasurement` 维护默认 `longWindow = 600` 的长指数均线 `longRtt`（前 10 窗预热，衰减率 $`2 / 601 \approx 0.00333`$），默认 `tolerance = 1.5`、固定余量 `queueSize = 4`、双向平滑 `0.2`[[11]](https://github.com/Netflix/concurrency-limits/blob/main/concurrency-limits-core/src/main/java/com/netflix/concurrency/limits/limit/Gradient2Limit.java)：

$$g = \text{clamp}\!\left(1.5 \cdot \frac{\text{longRtt}}{\text{shortRtt}},\, 0.5,\, 1.0\right), \qquad L_{k+1} = 0.8 \cdot L_k + 0.2 \cdot (L_k \cdot g + 4)$$

过载解除后若 `longRtt / shortRtt > 2.0`，每拍额外执行 `longRtt *= 0.95` 加速基线回落。双均线抗毛刺且能自然消化慢发布，但在长时持续过载下，`longRtt` 会被慢慢拉高：按 `calc/05.py` 仿真（BDP 为 20、无载 20 ms、外部压入 200 并发），第 0 s 上限为 25，持续过载 180 s 后 `longRtt` 漂至 29.3 ms、上限升到 48，满 600 s（10 min）时 `longRtt` 升至 66.0 ms、上限放宽至 102，需把 `Gradient2Limit` 自身的 `maxConcurrency`（默认 200）收紧到拐点附近才能封顶[[11]](https://github.com/Netflix/concurrency-limits/blob/main/concurrency-limits-core/src/main/java/com/netflix/concurrency/limits/limit/Gradient2Limit.java)。

## 第 3 章 · 最小 RTT 估计与并发上限漂移：测不准原理与两条失控路径

线上自适应并发失灵，大多出在基准时延（`minRTT` 或 `targetLatency`）偏离了真实无载耗时——偏低把流量掐死，偏高让限流失效。

### 3.1 容量与最小 RTT 的测不准原理

Cardwell 等人在 TCP BBR 论文中指出：无排队时延只在拐点左侧（$`L \le L^*`$，队列排空）可见，瓶颈最大吞吐只在拐点右侧（$`L \ge L^*`$，队列非空）可见，同一时刻测准其一就测不准其二[[13]](https://queue.acm.org/detail.cfm?id=3022184)。Low、Peterson 与 Wang 对 TCP Vegas 的对偶分析证明，基准时延一旦失准，就会出现两类问题：路由变长时把新增的传播时延当成拥塞而误减窗，以及在已有排队时启动的连接高估传播时延、造成持久拥塞[[8]](https://www.cs.princeton.edu/techreports/2000/628.pdf)。

### 3.2 向下锁死：快路径污染、代码变慢与分位数阶跃共振

基准被压低或过期会让梯度长期小于 1，常见三类诱因：

1. **快路径污染**：监听器混入 0.2–2 ms 的 `/healthz` 探针或 `401` 快拒绝。按 `calc/05.py` 复算：正常无载 `minRTT = 25 ms`、当前 `sampleRTT = 28 ms`、缓冲 25% 时，$`g = 31.25 / 28 = 1.116`$，上限从 100 升至 122；一旦 `minRTT` 被探针污染为 2.0 ms（缓冲后 2.5 ms），$`2.5 / 28 = 0.089`$ 截断为 `0.5`，上限在 8 个窗口内沿 `100 → 57 → 33 → 20 → 13 → 9 → 6 → 4 → 3` 砸穿到底线。因此 `adaptive_concurrency` 需置于 `healthcheck` 过滤器之后[[14]](https://www.envoyproxy.io/docs/envoy/latest/configuration/http/http_filters/adaptive_concurrency_filter)。
2. **发布或切流使真实无载耗时变长**：如新版本跨可用区调用使无载 RTT 从 20 ms 升至 32 ms（+60%），旧 `minRTT = 20 ms` 若不更新会把多出的 12 ms 永远当排队[[8]](https://www.cs.princeton.edu/techreports/2000/628.pdf)。Envoy 为此规定：当计算出的上限连续 5 个采样窗口贴死最小底线时，立即提前重测 `minRTT`[[16]](https://github.com/envoyproxy/envoy/blob/main/source/extensions/filters/http/adaptive_concurrency/controller/gradient_controller.cc)。
3. **缓存命中率卡在采样分位数上**：Uber Cinnamon 默认取窗口 `p90` 时延；当某服务缓存命中率约为 90% 时，命中多的窗口 `p90` 很低、命中少的窗口 `p90` 很高，Uber 的做法是把分位数改为 `p95` 或 `p80`[[18]](https://www.uber.com/us/en/blog/cinnamon-auto-tuner-adaptive-concurrency-in-the-wild/)（示意：若命中 1 ms、回源 40 ms，`p90` 会在两者间跳变 40 倍）。

### 3.3 向上漂移：带载重置正反馈与空闲无限探顶

第一条向上漂移路径是在持续过载期内不排空队列就直接把基准重置为当前 RTT（如 Netflix `VegasLimit` 的随机计数重置或早期 Uber Cinnamon）[[9]](https://github.com/Netflix/concurrency-limits/blob/main/concurrency-limits-core/src/main/java/com/netflix/concurrency/limits/limit/VegasLimit.java)[[18]](https://www.uber.com/us/en/blog/cinnamon-auto-tuner-adaptive-concurrency-in-the-wild/)。按 `calc/05.py` 复算（真实 BDP 为 20、无载 RTT 20 ms、持续压入 200 并发、缓冲 25%）：初始轮基准 20 ms，上限稳在 30、RTT 30.0 ms；第 1 次带载重置把 30.0 ms 当成新无载基线，上限随即扩至 43、RTT 升至 43.0 ms；经 6 轮带载重置，上限沿 `30 → 43 → 61 → 84 → 115 → 155 → 305` 失控上漂（纵轴刻度跨过 100、300 直逼 400 量级），RTT 涨到 200.0 ms，而排空或协方差保护组全程稳在 30。

![过载期直接重置基线会让并发上限在 6 轮内漂到 305](assets/05-adaptive-concurrency/fig-05.svg)

破除带载上漂有两种工程手段：一是主动降窗排空（Netflix `GradientLimit` 重探前把上限压回 `max(minLimit, queueSize)`[[10]](https://github.com/Netflix/concurrency-limits/blob/main/concurrency-limits-core/src/main/java/com/netflix/concurrency/limits/limit/GradientLimit.java)，Envoy 压回 `min_concurrency`）；二是 Uber Cinnamon 的统计判据——取最近 50 个窗口的最大并发与折算吞吐计算协方差，过载区加并发不涨吞吐（协方差为负），重置时直接压低上限[[18]](https://www.uber.com/us/en/blog/cinnamon-auto-tuner-adaptive-concurrency-in-the-wild/)。

第二条上漂路径是低负载空闲探顶。Envoy `gradient_controller.cc` 未校验活跃在途数是否接近上限[[16]](https://github.com/envoyproxy/envoy/blob/main/source/extensions/filters/http/adaptive_concurrency/controller/gradient_controller.cc)，闲时 `sampleRTT` 小于缓冲基线，十几拍就会把上限推到默认 `max_concurrency_limit = 1000`；突发洪峰来临时，即便梯度每拍打到底线 `0.5`，上限从 1,000 退回 28 也要走完 `1000 → 522 → 277 → 150 → 83 → 47 → 28` 共 6 个窗口。因此 Envoy 需按实例真实承载力收紧 `max_concurrency_limit`，自研或库级限流需保留 `inflight * 2 >= limit` 或「不超过活跃并发 10 倍」上界[[6]](https://github.com/Netflix/concurrency-limits/blob/main/concurrency-limits-core/src/main/java/com/netflix/concurrency/limits/limit/AIMDLimit.java)[[18]](https://www.uber.com/us/en/blog/cinnamon-auto-tuner-adaptive-concurrency-in-the-wild/)。

## 第 4 章 · 生产实现解剖：Envoy 双定时器状态机、采样期代价与四层护栏

把算法装进反向代理或 RPC 框架，还要算清主动探测 `minRTT` 的 503 预算，并配齐采样、基线、上下界与许可生命周期四层护栏。

### 4.1 Envoy Gradient 控制器：配置字段与源码状态机

Envoy `adaptive_concurrency` 在单进程内用原子计数器独立运行，核心配置与源码默认值如下[[14]](https://www.envoyproxy.io/docs/envoy/latest/configuration/http/http_filters/adaptive_concurrency_filter)[[15]](https://www.envoyproxy.io/docs/envoy/latest/api-v3/extensions/filters/http/adaptive_concurrency/v3/adaptive_concurrency.proto)[[16]](https://github.com/envoyproxy/envoy/blob/main/source/extensions/filters/http/adaptive_concurrency/controller/gradient_controller.cc)：

```yaml
name: envoy.filters.http.adaptive_concurrency
typed_config:
  "@type": type.googleapis.com/envoy.extensions.filters.http.adaptive_concurrency.v3.AdaptiveConcurrency
  gradient_controller_config:
    sample_aggregate_percentile: { value: 90.0 } # 未配时默认为 p50 (50%)
    concurrency_limit_params:
      concurrency_update_interval: 0.1s          # 常规梯度更新周期 100 ms
      max_concurrency_limit: 200                 # 默认 1000
      min_concurrency_limit: 5                   # 过载允许压到的底线
    min_rtt_calc_params:
      interval: 60s                              # 重测基础周期（设 0s 可配 fixed_value）
      jitter: { value: 15.0 }                    # 默认 15% 随机延后（0–9 s）
      request_count: 50                          # 默认收满 50 个请求结束探测
      min_concurrency: 25                        # 默认 3；探测期内钉死该上限
      buffer: { value: 25.0 }                    # 默认叠加 25% 排队容差
  concurrency_limit_exceeded_status: { code: ServiceUnavailable } # 默认 503
  enabled:
    default_value: true
    runtime_key: "adaptive_concurrency.enabled"
```

`gradient_controller.cc` 在两个互斥状态间切换：启动或周期定时器触发时进入探测窗（`min_rtt_calculation_active = 1`），把旧上限存入 `deferred_limit_value_`，将生效上限压至 `min_concurrency`（若过载期当前上限已低于 `min_concurrency`，则保持原低值不反向放大[[14]](https://www.envoyproxy.io/docs/envoy/latest/configuration/http/http_filters/adaptive_concurrency_filter)），刷新纪元时间戳 `min_rtt_epoch_` 丢弃跨窗旧样本，收满 50 个响应后更新 `min_rtt_` 并恢复 `deferred_limit_value_`；常规期每 100 ms 算一次梯度，转发路径靠 `num_rq_outstanding_` 的 CAS 循环拦截超限请求并记 `rq_blocked`，一旦上限连续 5 窗触底便立即重测[[16]](https://github.com/envoyproxy/envoy/blob/main/source/extensions/filters/http/adaptive_concurrency/controller/gradient_controller.cc)。

![Envoy 双定时器：高频梯度调窗与低频压窗重测基线](assets/05-adaptive-concurrency/fig-06.svg)

### 4.2 主动排空测 `minRTT` 的吞吐代价与集群同步风险

TCP BBR 的 `ProbeRTT` 在 10 s 内未测到更低 RTT 时才压窗至少 200 ms，代价上限约 2.0%（200 ms / 10 s）[[13]](https://queue.acm.org/detail.cfm?id=3022184)；Envoy 探测窗要等收齐 $`N_{\text{req}} = 50`$ 个响应才结束，探测期最大吞吐为 $`\mu_{\text{probe}} = \text{min\_concurrency} / \text{RTT}_0`$。当单实例流量 $`\lambda = 500\text{ req/s}`$ 时，用 `calc/05.py` 对比三组参数：

1. **默认带抖动（`min_concurrency = 3`，`RTT_0 = 20 ms`，`interval = 60 s`（示例值，该字段无默认），`jitter = 15%`）**：$`\mu_{\text{probe}} = 150\text{ req/s}`$，探测窗持续 333 ms，窗内到达 167 个请求、拒掉 117 个，窗内拒绝率 70%，60 s 全周期均摊 503 率为 0.39%。15% 抖动（0–9 s）使另一随机副本同时处于探测窗的重叠概率仅为 3.7%，配 `previous_hosts` 单次跨机重试成功率达 96.3%[[14]](https://www.envoyproxy.io/docs/envoy/latest/configuration/http/http_filters/adaptive_concurrency_filter)。
2. **激进零抖动（`min_concurrency = 3`，`RTT_0 = 50 ms`，`interval = 10 s`，`jitter = 0%`）**：$`\mu_{\text{probe}} = 60\text{ req/s}`$，探测窗拉长至 833 ms，窗内 417 个请求拒掉 367 个，窗内拒绝率 88%，全周期均摊 503 率达 7.33%。因 `jitter = 0%`，同时启动的副本双实例重叠概率为 100%，跨机重试全部撞墙。
3. **分离下限调优（`min_concurrency = 25`，`min_concurrency_limit = 5`，`RTT_0 = 20 ms`，`interval = 60 s`，`jitter = 15%`）**：拐点在 60 时设探测并发 25 仍能排空队列，$`\mu_{\text{probe}} = 1,250\text{ req/s} > 500\text{ req/s}`$，100 ms 收齐样本，窗内拒绝率与全周期 503 率均降为 0%（重叠概率仅 1.1%），过载时照样可下压到 5[[14]](https://www.envoyproxy.io/docs/envoy/latest/configuration/http/http_filters/adaptive_concurrency_filter)。

![调高探测并发并加 15% 抖动可消除采样窗 503 尖峰](assets/05-adaptive-concurrency/fig-07.svg)

### 4.3 四层工程护栏：从非时延信号到信号量防泄漏

综合 Netflix、Envoy、Uber Cinnamon 与 GitLab Gitaly 的生产实践，防住各类边界失效需要四层护栏：

![自适应并发的四层失效模式与工程护栏](assets/05-adaptive-concurrency/fig-08.svg)

- **采样过滤层**：置于 `healthcheck` 之后，忽略 `< 100 μs` 样本，单窗至少攒够 10 个（Netflix）或 250 个（Uber Cinnamon 在 2–30 s 窗口内的门限）成功业务样本才更新上限，且样本只计业务执行时间、不含限流队列自身等待[[12]](https://github.com/Netflix/concurrency-limits/blob/main/concurrency-limits-core/src/main/java/com/netflix/concurrency/limits/limit/WindowedLimit.java)[[18]](https://www.uber.com/us/en/blog/cinnamon-auto-tuner-adaptive-concurrency-in-the-wild/)；90% 缓存命中率服务避开 `p90` 分位数。
- **基线防漂层**：用排空探测、先减半再探测或 50 窗并发—吞吐协方差校验阻止带载上漂，配连续 5 窗触底提前重测防止慢发布锁死[[14]](https://www.envoyproxy.io/docs/envoy/latest/configuration/http/http_filters/adaptive_concurrency_filter)[[18]](https://www.uber.com/us/en/blog/cinnamon-auto-tuner-adaptive-concurrency-in-the-wild/)。
- **上下界护栏层**：对耗时天然跨度极大的服务（如大仓克隆），改用宿主机 cgroup 资源或运行时调度延迟信号，并按关键度拆池——如实时流量保底 90%，GitLab 18.7 引入、19.2 正式可用（需显式配置 `unauthenticated` 字段）的认证与未认证流量分池[[4]](https://github.com/Netflix/concurrency-limits)[[19]](https://docs.gitlab.com/administration/gitaly/concurrency_limiting/)；上下界配齐空闲冻结与 CPU 核数保底。
- **执行器防漏层**：Netflix Issue #190 记录，当 `grpc-java` 业务线程池满载丢弃任务时未触发拦截器结束回调，信号量许可只进不出，运行一段时间后 QPS 跌到零；报告者最后靠调大执行器队列、避免丢任务解决[[22]](https://github.com/Netflix/concurrency-limits/issues/190)。每个许可需绑定租约超时强制回收，并保留 `adaptive_concurrency.enabled` 运行时旁路开关退回静态 `max_requests`[[14]](https://www.envoyproxy.io/docs/envoy/latest/configuration/http/http_filters/adaptive_concurrency_filter)。

## 第 5 章 · 典型故障与公开事故：基线漂移、信号误判与静态限流失配

前四章推导的带载重置上漂、资源信号口径失真与静态单机限流失配，在公开复盘里均有完整记录。

### 5.1 【公开事故】Uber Cinnamon 早期版本（2023 披露）：长过载下周期重置参考时延，参考时延与并发上限同步上漂

Uber 在 2023 年 12 月的工程博客中，用早期版本 Cinnamon 的一张监控图说明了长过载下周期重置参考时延的失控[[18]](https://www.uber.com/us/en/blog/cinnamon-auto-tuner-adaptive-concurrency-in-the-wild/)。早期 Cinnamon 基于 TCP Vegas，取观测到的最低样本做 `targetLatency`，并周期性地把它重置为最新样本。长过载期间，重置取到的是带排队的高时延；`targetLatency` 变高后，更高的时延不再让上限下降，反而让上限上升，下一轮重置又在更高的上限与时延下取样，图中 `targetLatency` 与并发上限一起阶梯式上漂，约 `14:10` 过载结束。博客没有给出这次过载的起因、持续时长与业务影响。

修复后，Uber 加上了 50 窗并发—吞吐协方差校验、10 倍活跃并发上界与 CPU 核数下界。博客另举了一次生产故障：在某单机房 9 节点服务 `foo` 遭遇下游 `bar` 变慢时，尽管入站流量未增、`foo` CPU 未满，Auto-Tuner 仍及时收紧并发（窗口利用率从日常约 10% 升至 100%），稳住了 `foo` 的 `p50` 延迟并保护了慢下游 `bar`[[18]](https://www.uber.com/us/en/blog/cinnamon-auto-tuner-adaptive-concurrency-in-the-wild/)。

### 5.2 【公开事故】GitLab.com Gitaly 2025-11-20（#20875 / INC-5893）：页缓存误触发内存退避致限流在 60 与 20 间反复震荡

GitLab 基础设施公开工单 `#20875`（`INC-5893`）记录了一起由内核内存统计口径引起的 AIMD 震荡事故[[19]](https://docs.gitlab.com/administration/gitaly/concurrency_limiting/)[[20]](https://gitlab.com/gitlab-com/gl-infra/production/-/work_items/20875)。

![GitLab #20875：页缓存误触发内存退避致限流在 60 与 20 间反复震荡](assets/05-adaptive-concurrency/fig-09.svg)

2025 年 11 月 20 日，`gitlab-org/gitlab` 仓库间歇性拉取 / 克隆失败，导致 CI 作业失败；工单以当日 `12:30` 至 `18:30 UTC` 的 6 小时为分析窗口。Gitaly 的 `PostUploadPackWithSidechannel` 自适应并发上限每小时摆动几次，常触到 `max_limit = 60`，退避时有时一路降到 `min_limit = 20`；`18:19 UTC` 时上限被压在 20 并按每 30 s 加 1 爬升，门前等待队列超 80（6 小时分析窗内多次逼近 200），排满 60 s 的请求超时报错。

根因出在 `CgroupMemory` 观察器：它用「cgroup 总内存减去 `inactive_file`」计算占用，超 90% 即把上限减半。Git 高频读磁盘 `packfile` 时，Linux 内核会把热文件页提升到 `active_file` 链表（缺内存时内核会把部分活跃页降级回 inactive 再回收，代价只是可能多一些磁盘重读），观察器却将其当成不可回收压力，2 个周期（60 s）就把上限 `60 → 30 → 20` 砍到底，再花 40 个周期（1,200 s，20 min）爬回 60。排障还发现 `CgroupCpu` 观察器直接把多线程累加的 `throttled_time` 除以 30 s 挂钟时间与 0.5 比较，多线程下分子增速可能超过 1 s/s（见 [SYS-11](https://zyaochen.github.io/sre-system/11-cgroups-v2-psi/)）。事后团队开了 Gitaly 工单 [#6988](https://gitlab.com/gitlab-org/gitaly/-/issues/6988) 修改内存观察器口径（2026 年 2 月合入改用匿名内存判据的 MR），同期另有让每条流水线只克隆一次浅克隆仓库、以保留 12 小时的作业制品分发的 CI 减负工作（制品 zip 468 MB、解压 1.1 GB；其中一个 MR 在事发前的 11 月 13 日已合入，另一个结案时仍在评审）[[20]](https://gitlab.com/gitlab-com/gl-infra/production/-/work_items/20875)。

### 5.3 【公开事故】Discord 2026-03-25 语音故障：静态单机限额在拓扑变更后未重调

Discord 2026 年 3 月 25 日的语音中断里，网关的会话启动限流按单台宿主机静态配置，迁到 Kubernetes 后 Pod 数多于原来的虚拟机，限额没有随之重调，总放行量随实例数一起放大[[21]](https://discord.com/blog/behind-the-scenes-of-the-3-25-26-voice-outage)。这起事故后半段的邮箱积压、etcd 续约被饿死与恢复过程，完整经过见 [CTL-06](./06-load-shedding.md) 第 5.3 节；放在本篇的意义是：静态并发或速率上限是按某个拓扑算出来的，拓扑一变就要重算，自适应限流省掉的正是这一步。

### 5.4 【示意】Envoy 默认 `min_concurrency=3` 叠加零抖动发布：健康集群每 10 秒同步冒出 88% 的 503

以下为按机制构造的示意场景，数字为算例（复算见 `calc/05.py`）。

某查询服务部署 10 个 Pod，总流量 5,000 req/s（单 Pod 500 req/s），无载耗时 `RTT_0 = 50 ms`（单 Pod 平均并发 25，CPU 28%）。上线 Envoy 自适应并发时，工程师将 `interval` 设为 `10s`、`jitter` 设为 `0%`，其余用默认值（`min_concurrency = 3`，`request_count = 50`），未配跨节点重试。上线后服务 CPU 仅 28%、`gradient` 稳在 `1000`，却每隔 10 s 准时爆出近 1 s 的 HTTP 503 尖峰，全周期平均错误率达 7.33%。

原因是 10 个零抖动边车每 10 s 同步将并发上限压回 3，单 Pod 探测吞吐跌至 $`3 / 0.050 = 60\text{ req/s}`$，收满 50 个样本耗时 833 ms，窗内 417 个请求拒掉 367 个（窗内拒绝率 88%），且 10 台 100% 重叠导致重试也无处可逃。将 `interval` 改回 `60s`、开启 `jitter: 15%`、设 `min_concurrency: 30`（探测吞吐 600 req/s > 500 req/s）并拆出 `min_concurrency_limit: 5` 后，探测期 503 立即归 0%。

## 第 6 章 · Runbook：自适应并发控制器的上线整定与线上排障

命令以 Envoy 管理端口 `9901` 与 Prometheus 指标为例，按实际部署替换端口与前缀。

- [ ] **1. 区分真实过载与探测窗丢包**：执行 `curl -s 'http://127.0.0.1:9901/stats?filter=adaptive_concurrency'`，比对 `rq_blocked` 增长是否总伴随 `min_rtt_calculation_active == 1`。若平时 `sample_rtt_msecs` 贴近 `min_rtt_msecs` 仅探测期报 503，按第 5 条调高 `min_concurrency` 与 `jitter`。
- [ ] **2. 排查快路径向下污染 `minRTT`**：若业务正常耗时 20 ms 而 `min_rtt_msecs` 掉到 `1`–`2`、`gradient` 卡在 `500`（0.5）、上限贴底，把 `healthcheck` 与本地鉴权挪到 `adaptive_concurrency` 之前，并过滤 `< 100 μs` 样本。
- [ ] **3. 排查长过载基准向上漂移**：持续高延迟告警期间，若 `min_rtt_msecs`、`targetLatency` 或 `longRtt` 一轮轮跟涨且并发上限不降反升，先临时收紧 `max_concurrency_limit` 至拐点的 1.2 倍，再补排空探测或 50 窗并发—吞吐协方差判据。
- [ ] **4. 用算术均值而非 `p50` 算日常并发**：禁用 `RPS × p50`，用 `sum(rate(http_request_duration_seconds_sum[1m])) / sum(rate(http_request_duration_seconds_count[1m]))` 取真实平均耗时，执行 `python3 -c 'rps=500; mean_ms=35; print(round(rps*mean_ms/1000, 2))'` 核算基准活跃并发。
- [ ] **5. 核算探测丢包预算并拆开两个下限**：运行 `python3 -c 'rps=500; rtt=20; mc=3; rc=50; iv=60; mu=mc/(rtt/1000); w=rc/min(rps,mu); d=max(0,rps*w-rc); print(round(w*1000), round(d/(rps*iv)*100,2))'`；确保全周期探测丢包率 `< 0.1%`、`jitter >= 15%`，显式拆开探测 `min_concurrency` 与过载保底 `min_concurrency_limit`。
- [ ] **6. 封堵空闲期上限上漂**：低谷期检查 `concurrency_limit` 是否涨到默认 `1000`；将 `max_concurrency_limit` 收紧至实例拐点并发的 2–3 倍，库级限流开启 `inflight * 2 >= limit` 或 10 倍活跃并发上界。
- [ ] **7. 检测信号量许可泄漏**：若流量已回落而 `inflight` 长期卡满 `limit` 并持续拒单，说明异步拒绝分支漏调完成回调；立即切运行时开关旁路恢复，排查线程池丢任务路径并加装许可租约超时回收。
- [ ] **8. 错开缓存命中率与采样分位数**：若流量平稳但 `sample_rtt_msecs` 在相邻窗口间十倍跳变，核查缓存命中率是否贴近采样分位数（如 90% 命中率配 `p90`），改用 `p80` 或 `p95` 并保证单窗样本数不少于 10–50 个。
- [ ] **9. 校验 cgroup 观察器口径与 AIMD 爬升耗时**：查 `rate(gitaly_concurrency_limiting_backoff_events_total[5m])` 触发源；内存压力剔除可回收文件页缓存，CPU 节流考虑多线程分子累加，并将 $`(L_{\max} - L_{\min}) \cdot T_{\text{cal}}`$ 全程爬升时间控制在 1–3 分钟内。
- [ ] **10. 配齐跨节点单次重试与重试预算**：在上游集群开启 503 单次重试，挂载 `previous_hosts` 避开刚限流的副本，并配 `retry_budget`（10%–20%）防重试风暴，详见 [CTL-07](./07-retry-budget-deadline.md)。
- [ ] **11. 拆分实时核心池与批处理 / 匿名池**：按请求身份或优先级隔离慢批处理与未认证爬虫（如实时保底 90%、批处理 10%，或认证/匿名独立池），防慢请求污染共享 RTT。
- [ ] **12. 演练运行时一键旁路与静态硬顶兜底**：上线前验证 `adaptive_concurrency.enabled` 置 `false` 可秒级旁路，同时保留集群静态 `circuit_breakers.thresholds.max_requests` 与连接池上限托底。

## 延伸阅读

- 📎 [CTL-01｜控制论底座｜反馈回路解剖：传感、控制器与执行器，时延、增益、死区与迟滞](./01-feedback-loop-anatomy.md)：Vegas 的队列死区与传感器基准偏置的一般定义。
- 📎 [CTL-02｜控制论底座｜排队论给控制器的约束：利特尔定律、利用率拐点、尾延迟放大与滞后信号](./02-queueing-for-controllers.md)：$`L = \lambda W`$ 算术均值约束与容量拐点的排队论底座。
- 📎 [CTL-03｜控制论底座｜亚稳态故障：触发与维持效应、迟滞环、重试放大与恢复所需的降载深度](./03-metastable-failures.md)：快速返回 503 如何与重试预算配合避免维持效应。
- 📎 [CTL-04｜控制论底座｜控制器振荡与稳定性：采样周期、PID 与积分饱和、抖动抑制与多控制器互扰](./04-oscillation-stability.md)：窗口长度、平滑系数与上下游多级限流串联互扰。
- 📎 [CTL-06｜过载与准入｜弃载：自适应 LIFO 与 CoDel、优先级与按成本弃载、弃载点选在哪一层](./06-load-shedding.md)：信号量门前短队列的驻留时间控制与按优先级弃载。
- 📎 [CTL-07｜过载与准入｜重试预算与截止时间传播：重试放大算术、客户端自适应限流与 deadline 透传](./07-retry-budget-deadline.md)：客户端自适应节流、重试预算与剩余超时传播。
- 📎 [CTL-08｜过载与准入｜熔断与异常实例摘除：滑动窗口统计、半开探测、最小请求阈值与最大摘除比例](./08-circuit-breaker-outlier.md)：单慢副本持续返回 503 时的异常摘除协同。
- 📎 [NET-03｜基础｜TCP 传输与拥塞控制：握手挥手、BDP、重传、CUBIC 与 BBR](https://zyaochen.github.io/sre-network/03-tcp-congestion/)：TCP 层的 BDP 与 BBR `ProbeRTT` 原型。
- 📎 [SRE-10｜地基｜容量与过载：排队论、利用率与压测](https://zyaochen.github.io/sre-runbook/10-capacity-overload/)：压测寻找真实容量拐点与过载保护原则。
- 📎 [DATA-04｜存储引擎｜连接池、执行计划与雪崩保护：Little 定律算池容量、统计失真、计划跳变与 SQL 熔断](https://zyaochen.github.io/sre-data/04-pool-slowquery-overload/)：利特尔定律在数据库连接池整定上的应用。
- 📎 [SYS-11｜容器运行时｜cgroups v2 与资源配额：CPU 节流真相、Memory 水线、I/O 权重与 PSI](https://zyaochen.github.io/sre-system/11-cgroups-v2-psi/)：Linux 页缓存链表与多线程 `throttled_usec` 核算细节。

## 参考文献

[1] John D. C. Little. Little's Law as Viewed on Its 50th Anniversary. Operations Research 59(3) (2011) [https://people.cs.umass.edu/~emery/classes/cmpsci691st/readings/OS/Littles-Law-50-Years-Later.pdf](https://people.cs.umass.edu/~emery/classes/cmpsci691st/readings/OS/Littles-Law-50-Years-Later.pdf)

[2] Google. Site Reliability Engineering, Chapter 21: Handling Overload (2016) [https://sre.google/sre-book/handling-overload/](https://sre.google/sre-book/handling-overload/)

[3] Eran Landau, William Thurston, Tim Bozarth. Performance Under Load: Adaptive Concurrency Limits @ Netflix. Netflix TechBlog (2018) [https://netflixtechblog.com/performance-under-load-3e6fa9a60581](https://netflixtechblog.com/performance-under-load-3e6fa9a60581)

[4] Netflix. concurrency-limits (GitHub) [https://github.com/Netflix/concurrency-limits](https://github.com/Netflix/concurrency-limits)

[5] Dah-Ming Chiu, Raj Jain. Analysis of the Increase and Decrease Algorithms for Congestion Avoidance in Computer Networks. Computer Networks and ISDN Systems 17(1), DOI 10.1016/0169-7552(89)90019-6 (1989) [https://web.stanford.edu/class/cs244/papers/cong_av.pdf](https://web.stanford.edu/class/cs244/papers/cong_av.pdf)

[6] Netflix. AIMDLimit.java in Netflix/concurrency-limits (GitHub) [https://github.com/Netflix/concurrency-limits/blob/main/concurrency-limits-core/src/main/java/com/netflix/concurrency/limits/limit/AIMDLimit.java](https://github.com/Netflix/concurrency-limits/blob/main/concurrency-limits-core/src/main/java/com/netflix/concurrency/limits/limit/AIMDLimit.java)

[7] Lawrence S. Brakmo, Larry L. Peterson. TCP Vegas: End to End Congestion Avoidance on a Global Internet. IEEE JSAC 13(8), DOI 10.1109/49.464716 (1995) [https://web.stanford.edu/class/cs244/papers/tcp_vegas.pdf](https://web.stanford.edu/class/cs244/papers/tcp_vegas.pdf)

[8] Steven H. Low, Larry L. Peterson, Limin Wang. Understanding TCP Vegas: A Duality Model. Princeton TR-616-00 (updated 2000-11-17); Journal of the ACM 49(2):207–235, DOI 10.1145/506147.506152 (2002) [https://www.cs.princeton.edu/techreports/2000/628.pdf](https://www.cs.princeton.edu/techreports/2000/628.pdf)

[9] Netflix. VegasLimit.java in Netflix/concurrency-limits (GitHub) [https://github.com/Netflix/concurrency-limits/blob/main/concurrency-limits-core/src/main/java/com/netflix/concurrency/limits/limit/VegasLimit.java](https://github.com/Netflix/concurrency-limits/blob/main/concurrency-limits-core/src/main/java/com/netflix/concurrency/limits/limit/VegasLimit.java)

[10] Netflix. GradientLimit.java in Netflix/concurrency-limits (GitHub) [https://github.com/Netflix/concurrency-limits/blob/main/concurrency-limits-core/src/main/java/com/netflix/concurrency/limits/limit/GradientLimit.java](https://github.com/Netflix/concurrency-limits/blob/main/concurrency-limits-core/src/main/java/com/netflix/concurrency/limits/limit/GradientLimit.java)

[11] Netflix. Gradient2Limit.java in Netflix/concurrency-limits (GitHub) [https://github.com/Netflix/concurrency-limits/blob/main/concurrency-limits-core/src/main/java/com/netflix/concurrency/limits/limit/Gradient2Limit.java](https://github.com/Netflix/concurrency-limits/blob/main/concurrency-limits-core/src/main/java/com/netflix/concurrency/limits/limit/Gradient2Limit.java)

[12] Netflix. WindowedLimit.java in Netflix/concurrency-limits (GitHub) [https://github.com/Netflix/concurrency-limits/blob/main/concurrency-limits-core/src/main/java/com/netflix/concurrency/limits/limit/WindowedLimit.java](https://github.com/Netflix/concurrency-limits/blob/main/concurrency-limits-core/src/main/java/com/netflix/concurrency/limits/limit/WindowedLimit.java)

[13] Neal Cardwell, Yuchung Cheng, C. Stephen Gunn, Soheil Hassas Yeganeh, Van Jacobson. BBR: Congestion-Based Congestion Control. ACM Queue 14(5), DOI 10.1145/3012426.3022184 (2016) [https://queue.acm.org/detail.cfm?id=3022184](https://queue.acm.org/detail.cfm?id=3022184)

[14] Envoy Project. Adaptive Concurrency filter documentation (2026) [https://www.envoyproxy.io/docs/envoy/latest/configuration/http/http_filters/adaptive_concurrency_filter](https://www.envoyproxy.io/docs/envoy/latest/configuration/http/http_filters/adaptive_concurrency_filter)

[15] Envoy Project. AdaptiveConcurrency v3 proto reference (2026) [https://www.envoyproxy.io/docs/envoy/latest/api-v3/extensions/filters/http/adaptive_concurrency/v3/adaptive_concurrency.proto](https://www.envoyproxy.io/docs/envoy/latest/api-v3/extensions/filters/http/adaptive_concurrency/v3/adaptive_concurrency.proto)

[16] Envoy Project. gradient_controller.cc in envoyproxy/envoy (GitHub) [https://github.com/envoyproxy/envoy/blob/main/source/extensions/filters/http/adaptive_concurrency/controller/gradient_controller.cc](https://github.com/envoyproxy/envoy/blob/main/source/extensions/filters/http/adaptive_concurrency/controller/gradient_controller.cc)

[17] Envoy Project. Issue #18152: Occasional 503s while gradient is 1 and minRTT calculation is inactive (2021) [https://github.com/envoyproxy/envoy/issues/18152](https://github.com/envoyproxy/envoy/issues/18152)

[18] Timothy Smyth, Jakob Holdgaard Thomsen, Vladimir Gavrilenko, Jesper Lindstrom Nielsen. Cinnamon Auto-Tuner: Adaptive Concurrency in the Wild. Uber Engineering Blog (2023) [https://www.uber.com/us/en/blog/cinnamon-auto-tuner-adaptive-concurrency-in-the-wild/](https://www.uber.com/us/en/blog/cinnamon-auto-tuner-adaptive-concurrency-in-the-wild/)

[19] GitLab. Gitaly concurrency limiting documentation (2026) [https://docs.gitlab.com/administration/gitaly/concurrency_limiting/](https://docs.gitlab.com/administration/gitaly/concurrency_limiting/)

[20] GitLab Infrastructure Team. Production Issue #20875 / INC-5893: Intermittent pull/clone failure due to gitaly rate limiting (2025) [https://gitlab.com/gitlab-com/gl-infra/production/-/work_items/20875](https://gitlab.com/gitlab-com/gl-infra/production/-/work_items/20875)

[21] Bo Ingram, Stephen Birarda. You've Got (Too Much) Mail: Behind the Scenes of the 3/25/26 Voice Outage. Discord Blog (2026) [https://discord.com/blog/behind-the-scenes-of-the-3-25-26-voice-outage](https://discord.com/blog/behind-the-scenes-of-the-3-25-26-voice-outage)

[22] Netflix. Issue #190: Inflight requests leak when gRPC executor rejects tasks (2023) [https://github.com/Netflix/concurrency-limits/issues/190](https://github.com/Netflix/concurrency-limits/issues/190)

[23] Harshal Brahmbhatt, Kevin Deems, Nina Giunta, Michael Hoffmann. Scaling with safety: Cloudflare's approach to global service health metrics and software releases. Cloudflare Blog (2025) [https://blog.cloudflare.com/safe-change-at-any-scale/](https://blog.cloudflare.com/safe-change-at-any-scale/)

[24] David Taylor. Yields are Up, Latencies are Down: Goroutine Scheduling in CockroachDB. Cockroach Labs Blog (2026) [https://www.cockroachlabs.com/blog/goroutine-scheduling-elastic-admission-control-cockroachdb/](https://www.cockroachlabs.com/blog/goroutine-scheduling-elastic-admission-control-cockroachdb/)

---

上一篇：[CTL-04｜控制论底座｜控制器振荡与稳定性：采样周期、PID 与积分饱和、抖动抑制与多控制器互扰](./04-oscillation-stability.md) · [目录](./README.md) · 下一篇：[CTL-06｜过载与准入｜弃载：自适应 LIFO 与 CoDel、优先级与按成本弃载、弃载点选在哪一层](./06-load-shedding.md)
