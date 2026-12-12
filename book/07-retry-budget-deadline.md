# CTL-07｜过载与准入｜重试预算与截止时间传播：重试放大算术、客户端自适应限流与 deadline 透传

> **一句话**：重试与对冲把单节点瞬时毛刺转换成调用方额外流量；一旦缺少层间协调、配额上限与截止时间约束，底层负载会按调用层数指数连乘，下游还会把线程与 CPU 消耗在调用方早已放弃的过期请求上。工程解法由四道护栏组成：调用栈单点重试加全抖动退避打散同步碰撞，按请求比例或并发占比设 10%–20% 重试预算，叠加客户端自适应限流在本地拒单，并沿全链路扣减透传剩余 deadline 与取消信号。
>
> 🎯 **这篇文档解决什么问题**：线上常见四类调用侧级联故障。五层服务各自重试 3 次，日常掩盖偶发毛刺，数据库过载时却承受上千倍尝试；客户端配了指数退避，后端重启时仍被同一毫秒涌入的重连惊群再次打满；入口网关 1 s 已超时断开，下游第三跳还在队列里取出请求白跑十几秒；为压低 `p99` 打开对冲请求（hedging），集群利用率刚过八成，`p99` 反而高于不发对冲。
>
> 使用方式：第 1 章算多层重试连乘、开放回路退避波峰与四种抖动的碰撞密度；第 2 章拆解五种生产重试预算器、Google SRE 客户端自适应拒单与 AWS CUBIC 限速器；第 3 章讲剩余时间（deadline）扣减透传、双峰延迟线程耗尽与熔断器统计解耦；第 4 章推导对冲请求的尾延迟收益、高利用率反转阈值与共享预算；第 5 章复盘三起公开事故与一个示意场景。值班排障可直接翻到第 6 章。文中公开资料核对于 2026 年 12 月。

## 导读 · 先给结论

- **多层独立重试呈指数放大，单点重试加预算才能锁住常数增益**：每层最多重试 $`r`$ 次时，$`k`$ 层调用栈在底层全败时的最坏尝试倍数为 $`(r+1)^k`$。三层各重试 3 次（4 次尝试）在数据库层产生 $`4^3 = 64`$ 倍尝试[[2]](https://sre.google/sre-book/addressing-cascading-failures/)，五层升至 $`4^5 = 1,024`$ 倍；五层各做 3 次尝试也达 $`3^5 = 243`$ 倍[[1]](https://aws.amazon.com/builders-library/timeouts-retries-and-backoff-with-jitter/)。即便每层各配 10% 预算，五层连乘仍有 $`1.1^5 \approx 1.61`$ 倍；全链路只在单点重试并配 10% 预算，稳态放大一般可压到约 `1.1` 倍[[3]](https://sre.google/sre-book/handling-overload/)。
- **指数退避只推迟波峰，打散同步碰撞靠全抖动（Full Jitter）**：外部以 `1,000 req/s` 持续到达的开放回路中，三次重试按 `1 s -> 2 s -> 4 s` 退避，下游全挂 `7 s` 后承受的总速率仍爬满 `4,000 req/s`。按 Brooker 开源仿真器同参数复算 `100` 客户端乐观并发争用，纯指数退避平均需 `1,855` 次调用、耗时 `63,391 ms`，全抖动降至 `796` 次（削减 `57.1%`）、耗时 `4,916 ms`[[4]](https://aws.amazon.com/blogs/architecture/exponential-backoff-and-jitter/)[[5]](https://github.com/aws-samples/aws-arch-backoff-simulator/blob/master/src/backoff_simulator.py)。
- **重试预算限制额外尝试，客户端自适应限流封顶全量出站流量**：令牌桶预算（如 gRPC `retryThrottling` 取示例 `tokenRatio = 0.1` 时在单次失败率超 `9.1%` 时净消耗，AWS SDK 2026 版重试在瞬时失败率超 `21.5%` 时净消耗）只能把重试压到 0，拦不住首次请求本身超载[[6]](https://docs.aws.amazon.com/sdkref/latest/guide/feature-retry-behavior.html)[[10]](https://github.com/grpc/proposal/blob/master/A6-client-retries.md)。Google SRE 自适应限流按 $`\max(0, (\text{requests} - K \cdot \text{accepts})/(\text{requests} + 1))`$ 本地拒单：后端接受能力 `300 req/s`、应用层发起 `3,000 req/s` 时，$`K=2.0`$ 本地拦掉 `80.0%`，把发往后端的网络流量钳在 `600 req/s`；$`K=1.1`$ 钳在 `330 req/s`，后端每秒仅拒 `30` 个请求[[3]](https://sre.google/sre-book/handling-overload/)。
- **透传扣减后的剩余截止时间，避免下游白跑过期请求**：各跳写死静态超时会让排队吃光上游时间窗，下游出队时调用方早已离开[[20]](https://aws.amazon.com/builders-library/using-load-shedding-to-avoid-overload/)。本文第 3 章三跳 `1,000 ms` 算例中，静态 `1 s` 超时让下游 C 服务 `57.8%` 的 CPU 花在超时请求上；开启剩余时间透传并在出队与执行中途响应取消后，好吞吐保持 `44.0%`，C 平均总 CPU 从 `205.7 ms/req` 降到 `125.0 ms/req`。此外，下游熔断器不能因上游透传的短 `ctx.Done()` 跳闸[[21]](https://engineering.grab.com/context-deadlines-and-how-to-set-them)。
- **对冲削尾受集群利用率硬约束，需与重试共享同一预算**：BigTable 跨 `100` 台机器读 `1,000` 键的基准中，`10 ms` 延迟对冲仅增 `2%` 请求就把 `p99.9` 从 `1,800 ms` 压到 `74 ms`[[22]](https://doi.org/10.1145/2408776.2408794)。但在 `M/M/1` 队列且不中断在途执行时，基础利用率超过 `77.8%` 后，`5%` 滚动 `p95` 对冲反而推高 `p99`（`90%` 利用率下从 `46.1 ms` 升至 `69.1 ms`），因此对冲与重试要共用同一配额桶[[15]](https://twitter.github.io/finagle/guide/MethodBuilder.html)。

本篇在全书四个维度里的位置：护栏与回退是主轴，重试预算、客户端本地拒单、Envoy `upstream.use_retry` 紧急开关与剩余截止时间下限，规定了下游异常时调用方最多追加多少功；增益与稳定对应多层连乘系数与高利用率对冲的反转边界；信号与时延对应 `grpc-timeout` 单调时钟扣减、内核接收队列盲区及重试中间状态码分离；执行与爆炸半径对应小实例集群的令牌耗尽滞后与共享代理池饱和传染。回路基础与亚稳态见 [CTL-01](./01-feedback-loop-anatomy.md) 与 [CTL-03](./03-metastable-failures.md)，自适应并发与服务端弃载见 [CTL-05](./05-adaptive-concurrency.md) 与 [CTL-06](./06-load-shedding.md)，熔断与异常摘除见 [CTL-08](./08-circuit-breaker-outlier.md)。

![四层调用方护栏依次截断时间、预算与容量放大](assets/07-retry-budget-deadline/fig-01.svg)

| 章节 | 回答的线上问题 | 核心机制 | 首选工具 / 配置 |
|---|---|---|---|
| 第 1 章 · 重试放大与退避抖动 | 为何配了指数退避仍有上千倍放大或重连惊群 | 多层 $`(r+1)^k`$ 连乘、开放回路叠加、Full / Equal / Decorrelated Jitter | 单点重试、Full Jitter、`grpc-previous-rpc-attempts` |
| 第 2 章 · 重试预算与客户端限流 | 怎样在调用方把额外重试与总出站流量双封顶 | 令牌桶平衡点、Google SRE 滑窗拒单、AWS CUBIC 限速器、服务端推回 | gRPC `retryThrottling`、Envoy `retry_budget`、AWS SDK 2026 版重试 |
| 第 3 章 · 截止时间与取消传播 | 为何上游早就断开，下游还在队列和库里空转 | 相对剩余时间透传、双峰延迟占满线程、出队丢弃、熔断解耦 | `grpc-timeout`、Envoy `per_try_timeout`、`ctx.Err()` |
| 第 4 章 · 对冲请求与共享预算 | 何时发 hedging 削长尾，何时反而推垮集群 | 生存函数平方削尾、`M/M/1` 反转点 `77.8%`、绑定请求与提交态取消 | Finagle `maxExtraLoad`、gRPC `hedgingPolicy` |
| 第 5 章 · 公开事故与示意算例 | 生产环境里惊群重连、认证放大与超时级联如何演化 | 重启后集中重新认证的惊群、边车饱和唤醒重试缺陷、慢查询打满共享 Envoy 池 | Cloudflare / GitHub / DoorDash 官方复盘 |
| 第 6 章 · Runbook | 值班遇到重试风暴或下游白跑时怎么止血 | 12 条量化检查项与开关 | Envoy 管理接口、SDK 配额指标、边缘限流 |

## 第 1 章 · 重试放大算术与退避抖动：指数乘积、时间推迟与去同步

重试适用的是单次、独立、短暂的局部异常。一旦下游因 CPU 饱和、锁争用或连接池耗尽进入全局变慢，重试就从掩错手段变成向瓶颈追加同质负载的放大器。本章先算清多层连乘倍数、开放回路波峰叠加和抖动碰撞密度三组基本关系。

### 1.1 多层调用栈的连乘放大与单点重试边界

一条深度为 $`k`$ 的同步调用链（前端 SDK → API 网关 → 聚合层 → 领域服务 → 存储层），若每层都在本层失败时独立执行最多 $`r`$ 次重试（即最多发出 $`r + 1`$ 次下游尝试），当最底层全面超时或报错时，顶层每进入 1 个外部请求，最底层承受的最坏尝试数为：

$$A_{\max}(r, k) = (r + 1)^k$$

Google SRE 第 22 章给出的三层（JavaScript、前端、后端）各重试 3 次（4 次尝试），会在数据库上放大出 $`4^3 = 64`$ 次尝试[[2]](https://sre.google/sre-book/addressing-cascading-failures/)；调用链增至 4 层、5 层时，放大倍数升至 `256` 倍与 `1,024` 倍。Amazon Builders' Library 同样记录了 5 层调用栈每层做 3 次尝试（1 次首试加 2 次重试）的级联过程，尝试数按 $`3 \to 9 \to 27 \to 81 \to 243`$ 逐层乘 3[[1]](https://aws.amazon.com/builders-library/timeouts-retries-and-backoff-with-jitter/)。

日常健康期很难察觉多层重试的隐患。设底层单次尝试独立失败率为 $`p`$，单层最多重试 $`r`$ 次且无预算约束时，单层期望尝试数为 $`E_1(p, r) = \sum_{i=0}^{r} p^i = (1 - p^{r+1})/(1 - p)`$，向上一层暴露的残余失败率降为 $`p^{r+1}`$。取 $`k=3, r=3`$ 递推：底层偶发错误率 $`p = 1.0\%`$ 时，底层期望尝试仅 `1.01` 倍，顶层失败率近乎 `0.000%`；底层错误率升到 `20.0%` 时，第一层把残余失败率压到 $`0.2^4 = 0.16\%`$，上两层几乎不动，底层总期望放大仅 `1.25` 倍；可一旦底层错误率越过 `50.0%`（放大 `2.00` 倍）滑向 `100.0%`，三层重试全部唤醒，放大倍数直接跳到 `64.00` 倍。

若每层各自配置 10% 重试预算，指数爆炸虽被遏制，多层串联仍有 $`1.1^k`$ 的复利：1 至 5 层依次放大 `1.1`、`1.21`、`1.33`（`1.331`）、`1.46`（`1.464`）与 `1.61`（`1.611`）倍。把全链路稳态放大真正锁在 `1.1` 倍的准则是「单点重试」：整条调用栈只由紧邻下游的那一层重试，其余上游收到错误直接向上透传[[1]](https://aws.amazon.com/builders-library/timeouts-retries-and-backoff-with-jitter/)[[3]](https://sre.google/sre-book/handling-overload/)。

![五层重试放大 1,024 倍，单点预算锁在 1.1 倍](assets/07-retry-budget-deadline/fig-02.svg)

落地单点重试依赖两项协议约定：

1. **透传已尝试计数与回传禁试指令**：Google 内部 RPC 在请求元数据中携带尝试计数（`0 -> 1 -> 2`），后端据此统计重试分布，并在全局过载时返回不可重试的 `"overloaded; don't retry"` 错误码，让紧邻调用层立即停手并向上报错[[3]](https://sre.google/sre-book/handling-overload/)。gRPC（gRFC A6）定义了同构字段：客户端自动附带 `grpc-previous-rpc-attempts` 请求头，服务端可通过响应尾部 `grpc-retry-pushback-ms` 返回负整数禁止后续重试[[10]](https://github.com/grpc/proposal/blob/master/A6-client-retries.md)。
2. **幂等性前置约束**：仅只读查询、天然幂等覆盖写，或携带客户端幂等令牌（如 EC2 `RunInstances` 的 `ClientToken`）的变更请求可开启自动重试[[1]](https://aws.amazon.com/builders-library/timeouts-retries-and-backoff-with-jitter/)，防止读超时场景把单次慢写放大为重复扣减。

### 1.2 开放回路下的指数退避：只推迟波峰，不降低稳态增益

「客户端已经配了指数退避，不会打出重试风暴」是排障中常见的误区，根源在于混淆了封闭线程组与开放到达流。封闭系统只有固定 $`N`$ 个同步线程，拉长 `sleep` 会按 Little 定律直接压低吞吐；而公网网关与队列消费者属于开放到达系统，新请求按外部速率 $`\lambda`$ 持续涌入，不受在途 `sleep` 制约。

设新请求从 $`t = 0`$ 起按 $`\lambda = 1,000\text{ req/s}`$ 到达，下游对所有尝试立即报错，客户端最多重试 3 次，退避间隔依次为 `1 s`、`2 s`、`4 s`（单请求四次尝试分别落在到达后 `0 s`、`1 s`、`3 s`、`7 s`）：$`t = 0\text{ s}`$ 下游承受首试流 `1,000 req/s`；$`t = 1\text{–}2\text{ s}`$ 叠加 `1 s` 前请求的首轮重试升至 `2,000 req/s`；$`t = 3\text{–}6\text{ s}`$ 叠加二轮重试升至 `3,000 req/s`；$`t \ge 7\text{ s}`$ 四股流量汇齐，稳态速率恒定在 `4,000 req/s`。纯指数退避只争取了 `7 s` 的喘息窗口，故障一旦长于退避总和，稳态放大仍是完整的 $`r + 1`$ 倍。Google SRE 第 22 章给出了临界过载算例：后端上限 `10,000 req/s`、前端发来 `10,100 req/s`，每秒失败的 `100 req/s` 在 `1,000 ms` 后重试，使下一秒总负载变为 `10,200 req/s`、失败 `200 req/s`，重试流按 `100 -> 200 -> 300 req/s` 逐秒累加[[2]](https://sre.google/sre-book/addressing-cascading-failures/)，同时挂起等待的协程与内存随退避时长线性堆积。

### 1.3 退避抖动算法与脉冲碰撞密度

退避真正的职责是时域去同步。网络闪断或容器重启让大批客户端同时报错时，确定性退避 $`v_n = \min(\text{cap}, \text{base} \cdot 2^n)`$ 只是让客户端在 $`\text{base}`$、$`3\,\text{base}`$、$`7\,\text{base}`$ 再次齐步碰撞[[4]](https://aws.amazon.com/blogs/architecture/exponential-backoff-and-jitter/)。Marc Brooker 在 AWS 博客与开源仿真器 `backoff_simulator.py` 中对比了三种随机抖动公式[[5]](https://github.com/aws-samples/aws-arch-backoff-simulator/blob/master/src/backoff_simulator.py)：

$$\begin{aligned}
\text{Full Jitter:} \quad & s_n = \mathcal{U}(0, v_n) \\
\text{Equal Jitter:} \quad & s_n = \frac{v_n}{2} + \mathcal{U}\!\left(0, \frac{v_n}{2}\right) \\
\text{Decorrelated Jitter:} \quad & s_n = \min\!\big(\text{cap},\; \mathcal{U}(\text{base},\; 3 \cdot s_{n-1})\big), \quad s_0 = \text{base}
\end{aligned}$$

此外，gRPC 默认采用围绕指数值的窄幅对称抖动 $`v_n \cdot \mathcal{U}(0.8, 1.2)`$（`±20%`）[[10]](https://github.com/grpc/proposal/blob/master/A6-client-retries.md)；Envoy 路由层默认采用基准 `B = 25 ms` 的全抖动区间 $`[0, (2^N - 1)B)`$（前三次为 `0–24 ms`、`0–74 ms`、`0–174 ms`，默认上限 `10 * B = 250 ms`）[[12]](https://www.envoyproxy.io/docs/envoy/latest/configuration/http/http_filters/router_filter)。

在乐观并发控制（OCC，$`N`$ 个客户端争抢同一版本记录，每轮仅 1 个写成功）下，无退避总调用数按 $`O(N^2)`$ 增长[[4]](https://aws.amazon.com/blogs/architecture/exponential-backoff-and-jitter/)。按 Brooker 仿真器同参数（单程网络时延均值 `10 ms`、标准差 `2 ms`，`base = 5 ms`，`cap = 2,000 ms`，`100` 次试验均值）复算：$`N = 10`$ 时无退避需 `52` 次调用，纯指数退避 `51` 次（耗时 `3,534 ms`），全抖动降至 `39` 次（耗时 `468 ms`）；扩至 $`N = 100`$ 时，无退避达 `2,420` 次（耗时 `2,026 ms`），纯指数退避仍高达 `1,855` 次且因频繁触顶拖至 `63,391 ms`，去相关抖动为 `1,002` 次（`4,620 ms`），等分抖动为 `812` 次（`6,621 ms`），全抖动压至最低的 `796` 次（`4,916 ms`），比纯指数退避削减了 `57.1%` 的调用量。

![全抖动把 100 客户端争用总调用数削减 57.1%](assets/07-retry-budget-deadline/fig-03.svg)

再看瞬时脉冲密度：假设 `1,000` 个客户端在 $`t = 0`$ 同一毫秒收到 `503`[[6]](https://docs.aws.amazon.com/sdkref/latest/guide/feature-retry-behavior.html)，首试基准 `base = 50 ms`，按 `10 ms` 分桶统计 `[0, 60) ms` 内的落点：

| 退避抖动策略 | 首试分布区间 | 6 个 `10 ms` 分桶计数（`0–10` 至 `50–60 ms`） | 最密 `10 ms` 请求数 | 等效瞬时峰值速率 |
|---|---|---|---|---|
| 纯指数退避（无抖动） | 固定 `50 ms` | `[0, 0, 0, 0, 0, 1000]` | `1,000` 次 | `100,000 req/s` |
| gRPC 对称抖动（`±20%`） | `[40, 60] ms` | `[0, 0, 0, 0, 537, 463]` | `537` 次 | `53,700 req/s` |
| 等分抖动（Equal Jitter） | `[25, 50] ms` | `[0, 0, 210, 371, 419, 0]` | `419` 次 | `41,900 req/s` |
| 全抖动（Full Jitter） | `[0, 50] ms` | `[208, 221, 202, 182, 187, 0]` | `221` 次 | `22,100 req/s` |

等分抖动与 `±20%` 抖动都把请求挤在局部窄窗内，峰值速率仍是全抖动的 `1.9`–`2.4` 倍；全抖动铺满整个 `[0, 50] ms` 区间，把最密窗口压到 `221` 次。至于整分整点触发的后台定时轮询，宜叠加基于主机标识哈希的固定随机偏移，既摊平集群峰值，又保留单机触发时刻的可复现性[[1]](https://aws.amazon.com/builders-library/timeouts-retries-and-backoff-with-jitter/)。

## 第 2 章 · 重试预算与客户端自适应限流：把故障态增益锁在常数以内

要在下游持续故障时切断开放回路的重试增益，调用方需要两道定量节流阀：内层是「重试预算」，限制重试占正常流量的比例；外层是「客户端自适应限流」，在下游连首次请求都接不住时直接在本地拒单。

### 2.1 五种生产重试预算器的计量模型与耗尽平衡点

重试预算把决策粒度从「单请求能否试 $`r`$ 次」改为「客户端按近期成功量赚取重试配额」：健康期配额充盈，偶发抖动可重试 2–3 次；下游大面积报错时配额迅速归零，所有请求退化为只发 1 次首试。主流 SDK 与服务网格分为「令牌桶充扣」和「在途并发占比」两类实现：

![令牌桶与并发占比预算把重试放大钉在固定阈值内](assets/07-retry-budget-deadline/fig-04.svg)

五种方案的计量规则与边界条件如下：

- **Google SRE 双层预算**：同时约束单请求最多 3 次尝试与每客户端 10% 重试占比，将故障期稳态放大从接近 3 倍压到 `1.1x`[[3]](https://sre.google/sre-book/handling-overload/)；也可按单进程每分钟 `60` 次设速率上限[[2]](https://sre.google/sre-book/addressing-cascading-failures/)。
- **gRPC A6 `retryThrottling`**：按目标 `server_name` 维护容量 `maxTokens`（`(0, 1000]`）的初始满桶，可重试失败扣 `1`，成功加 `tokenRatio`；令牌跌至 `maxTokens / 2` 及以下时停掉全部重试与对冲[[10]](https://github.com/grpc/proposal/blob/master/A6-client-retries.md)。令单次尝试期望净变化 $`(1 - f)\cdot \text{tokenRatio} - f = 0`$，配额净消耗起点为：

$$f^* = \frac{\text{tokenRatio}}{1 + \text{tokenRatio}}$$

取示例参数 `maxTokens = 10, ratio = 0.1`，单次失败率超过 $`0.1 / 1.1 \approx 9.1\%`$ 即开始净消耗，100% 故障下连续 `5` 次失败即触线断路。另外，未被对端应用层处理的 `REFUSED_STREAM` 或 `GOAWAY` 走透明重试（立即重试一次），不计入节流失败[[10]](https://github.com/grpc/proposal/blob/master/A6-client-retries.md)[[18]](https://github.com/grpc/grpc/blob/master/doc/PROTOCOL-HTTP2.md)；一旦收到 `Response-Headers` 或请求体超出缓冲上限，RPC 进入已提交态（`committed`），禁止后续重试[[10]](https://github.com/grpc/proposal/blob/master/A6-client-retries.md)。
- **AWS SDK 2026 版重试行为（2026-11-10 起除 Kotlin 外默认启用）与小实例耗尽滞后**：自 `botocore 1.44.0`、Java `2.58.0`、Go v2 `1.48.0` 等版本起，单 `Client` 实例初始桶容量为 `500` 令牌，瞬时错误重试扣 `14`、限流错误重试扣 `5`；首试成功加 `1`，重试后成功只退还最后一次成功重试所扣的 `14` 或 `5`（此前失败重试所扣不退）[[6]](https://docs.aws.amazon.com/sdkref/latest/guide/feature-retry-behavior.html)[[7]](https://aws.amazon.com/blogs/developer/updated-default-retry-behavior-for-aws-sdks-and-tools/)。在默认 `max_attempts = 3` 下，每逻辑请求期望令牌增量为 $`(1 - p) - c \cdot p^2(1 + p)`$：瞬时错误（$`c = 14`$）在单次失败率超 `21.5%` 时净消耗，满桶最多发 `35` 次瞬时重试（`18` 个全败请求抽干）；限流错误（$`c = 5`$）在超 `32.1%` 时净消耗，满桶最多 `100` 次（`50` 个全败请求抽干）。对 `SQS.ReceiveMessage` 等长轮询接口，配额耗尽后仍强制睡眠退避再返回错误，防止外层紧循环打满 CPU[[6]](https://docs.aws.amazon.com/sdkref/latest/guide/feature-retry-behavior.html)。

Marc Brooker 指出，实例级本地令牌桶在碎片化计算形态下存在显著耗尽滞后[[9]](https://brooker.co.za/blog/2022/02/28/retries.html)。同样全集群 `1,000 req/s` 打向 100% 故障下游（每请求净扣 `28` 令牌）：集中在 `10` 台实例（每台 `100.0 req/s`）时，`0.18 s` 即抽干满桶，突发重试仅 `350` 次；拆成 `100` 台（每台 `10.0 req/s`）需 `1.79 s`、放出 `3,500` 次；拆成 `1,000` 个 `1.0 req/s` 的 Serverless 实例则要 `17.86 s` 才抽干，期间已倾泻 `35,000` 次无效重试（若改用本地滑窗熔断器，小样本高方差又会在一半阈值处频繁误跳）。高碎片化场景宜调小初始桶容量或下沉到节点共享网格代理计量。
- **Envoy `retry_budget` 与监控口径陷阱**：在 Cluster `circuit_breakers.thresholds` 下配置 `retry_budget` 后，Envoy 忽略静态 `max_retries`（默认 `3`），实时按「活跃请求 + 排队请求」的 `budget_percent`（默认 `20%`）限制在途重试并发，并以 `min_retry_concurrency`（默认 `3`）兜底低流量[[11]](https://www.envoyproxy.io/docs/envoy/latest/api-v3/config/cluster/v3/circuit_breaker.proto)；Linkerd `ServiceProfile` 则用 `10 s` 滑窗的 `retryRatio: 0.2` 加保底 `10 req/s` 实现同类效果[[14]](https://linkerd.io/2019/02/22/how-we-designed-retries-in-linkerd-2-2/)。

```yaml
clusters:
  - name: order_backend
    circuit_breakers:
      thresholds:
        - priority: DEFAULT
          max_connections: 1024
          max_pending_requests: 1024
          max_requests: 1024
          retry_budget:
            budget_percent: { value: 20.0 }
            min_retry_concurrency: 3
```

监控 Envoy 时需区分两组指标：`upstream_rq_503` 只统计最终交付给下游调用方的响应，而触发了重试的中间失败记在 `retry.upstream_rq_503`[[13]](https://www.envoyproxy.io/docs/envoy/latest/configuration/upstream/cluster_manager/cluster_stats)。一次 `503 -> 503 -> 200` 调用在 `upstream_rq_503` 上显示为 `0`，只看最终指标会漏掉早期雪崩信号；需同时看 `retry.upstream_rq_5xx`、`upstream_rq_retry` 与预算拦截计数 `upstream_rq_retry_overflow`。紧急止血时，把运行时开关 `upstream.use_retry` 置 `0` 可秒级关停全局重试[[12]](https://www.envoyproxy.io/docs/envoy/latest/configuration/http/http_filters/router_filter)。

### 2.2 Google SRE 客户端自适应限流与 AWS CUBIC 限速器

当外部首试流量本身远超下游容量时，服务端弃载仍要消耗网卡、TLS 与反序列化算力。Google SRE 第 21 章的「客户端自适应限流」把弃载前移到调用方进程内[[3]](https://sre.google/sre-book/handling-overload/)：客户端统计过去 `120 s` 滑窗内的应用层尝试数 $`\text{requests}`$ 与后端接受数 $`\text{accepts}`$，发包前按以下概率本地直接拒单：

$$p_{\text{drop}} = \max\!\left(0,\; \frac{\text{requests} - K \cdot \text{accepts}}{\text{requests} + 1}\right)$$

当后端容量恒为 $`C`$（$`\text{accepts} = 120 C`$）且应用层尝试速率 $`R > K \cdot C`$ 时，本地放行率收敛至 $`K \cdot C / R`$，真正发往网络的速率恒定为 $`R_{\text{sent}} \approx K \cdot C`$。取 $`C = 300\text{ req/s}`$ 对比 $`K = 2.0`$ 与 $`K = 1.1`$：应用层发 `200`、`300 req/s` 时本地零拒单；发 `600 req/s` 时 $`K = 2.0`$ 刚到起控点（`0.0%` 本地拒单），$`K = 1.1`$ 已本地拦掉 `45.0%`、仅放 `330.0 req/s` 上网；升至 `1,000` 与 `3,000 req/s` 时，$`K = 2.0`$ 本地拒掉 `40.0%` 与 `80.0%`，网络流量钳在 `600.0 req/s`；$`K = 1.1`$ 本地拒掉 `67.0%` 与 `89.0%`，网络流量钳在 `330.0 req/s`（后端仅拒 `30.0 req/s`）。

![客户端自适应限流把发往过载后端的流量钳在 K 倍容量](assets/07-retry-budget-deadline/fig-05.svg)

默认取 $`K = 2.0`$ 而非逼近 `1.0`，是为了保留一倍探测余量，让后端恢复时 `accepts` 能快速回升解除自限流；仅当后端拒绝成本接近正常执行成本时才收紧到 $`K = 1.1`$[[3]](https://sre.google/sre-book/handling-overload/)。Google 同时按四档重要性（`CRITICAL_PLUS`、`CRITICAL`、`SHEDDABLE_PLUS`、`SHEDDABLE`）分桶独立限流，并提示请求极其稀疏的客户端对后端状态的感知会大幅变差，自适应限流效果不佳。

AWS SDK 的 `adaptive` 模式则在令牌桶前加装了 `CubicCalculator` 连续限速器，在首次请求发出前延迟或阻塞流量[[8]](https://github.com/boto/botocore/blob/develop/botocore/retries/throttling.py)：缩放常数 $`C = 0.4`$、降速因子 $`\beta = 0.7`$。收到限流时记当前速率为 $`w_{\max}`$，立即乘 `0.7` 下调，拐点时间 $`k = (w_{\max}(1 - \beta)/C)^{1/3}`$，随后成功响应按 $`r(\Delta t) = C(\Delta t - k)^3 + w_{\max}`$ 恢复。以 $`w_{\max} = 100.0\text{ req/s}`$ 为例，限流瞬间降至 `70.0 req/s`，$`k \approx 4.22\text{ s}`$，第 `1.0`、`2.0`、`3.0 s` 依次升至 `86.7`、`95.6`、`99.3 req/s`，在 `4.22 s` 贴近 `100.0 req/s` 平稳试探，到 `5.0 s` 温和升至 `100.2 req/s`。由于该限速器按单 `Client` 实例共享而不区分表或桶前缀，多资源混用同一客户端时热点分区的限流会拖慢其余正常资源，AWS 建议此类场景维持 `standard` 模式[[6]](https://docs.aws.amazon.com/sdkref/latest/guide/feature-retry-behavior.html)。

若服务端明确知道恢复时刻，显式推回响应头比客户端盲猜更准：HTTP `503`/`429` 用 RFC 9110 `Retry-After`[[16]](https://www.rfc-editor.org/rfc/rfc9110.html)（Envoy 支持直接解析 `Retry-After` 与 `X-RateLimit-Reset`[[12]](https://www.envoyproxy.io/docs/envoy/latest/configuration/http/http_filters/router_filter)），gRPC 用 `grpc-retry-pushback-ms`[[10]](https://github.com/grpc/proposal/blob/master/A6-client-retries.md)，AWS SDK 则把服务端 `x-amz-retry-after` 夹逼在 `[computed, computed + 5,000 ms]`（最高 `25 s`）内且不再二次加抖动[[6]](https://docs.aws.amazon.com/sdkref/latest/guide/feature-retry-behavior.html)。

## 第 3 章 · 截止时间传播与取消链路：消灭无人认领的僵尸工作

管住客户端多发流量之后，服务端过载期的另一大损耗来自时间错配：上游早已超时断开，下游却继续从积压队列里取出作废请求耗尽线程与 CPU。截止时间（Deadline）传播让整棵调用树对齐同一个失效时刻。

### 3.1 相对剩余时长透传、跨机时钟偏斜与内核排队盲区

单跳超时（Timeout）是持续时长，截止时间（Deadline）是整笔请求允许存活的终点时刻[[17]](https://grpc.io/docs/guides/deadlines/)。直接跨机传输绝对时间戳会受数十毫秒 NTP 时钟偏斜干扰，gRPC over HTTP/2 因此采用「进程内单调时钟记绝对终点、线上报文传相对剩余时长」[[18]](https://github.com/grpc/grpc/blob/master/doc/PROTOCOL-HTTP2.md)：入口在本机单调时钟钉下 $`D = t_{\text{now}} + T_{\text{total}}`$；经历本地前置耗时后，出站框架把剩余时间 $`D - t_{\text{now}}`$（可再扣减几百毫秒传输与后处理余量[[2]](https://sre.google/sre-book/addressing-cascading-failures/)）编码为 `grpc-timeout`（最多 `8` 位正整数加单位 `H/M/S/m/u/n`；缺省该头时服务端视为无限超时）。Go 与 Java 默认自动透传上下文 deadline，C++ 需显式调用 `ClientContext::FromServerContext`[[17]](https://grpc.io/docs/guides/deadlines/)。

Amazon Builders' Library 指出了相对时长透传在极端过载下的盲区：当服务端线程卡满、来不及从内核 TCP 接收缓冲区 `read` 字节时，请求在内核队列里白等了数秒，等应用层读出 `grpc-timeout` 开始本地计时时客户端早已超时[[20]](https://aws.amazon.com/builders-library/using-load-shedding-to-avoid-overload/)。这需要配合连接级流控上限，或在硬件时钟同步机房内辅以带误差界的发送时间戳校验。单跳初值标定则按可接受误杀率对齐健康分位点（如容忍 `0.1%` 误杀对齐下游 `p99.9`），并分别设置建连超时与请求超时。Brooker 记录过一个约 `20 ms` 的请求超时把建立新安全连接的耗时也算了进去，每次发布后新实例上线时都会出现少量超时，最终改为在进程启动、接流量之前预先建好连接[[1]](https://aws.amazon.com/builders-library/timeouts-retries-and-backoff-with-jitter/)。

### 3.2 静态超时错配、双峰延迟线程耗尽与三跳无效 CPU 算例

Google SRE 第 22 章对比了有无透传的巨大差异[[2]](https://sre.google/sre-book/addressing-cascading-failures/)：有透传时，入口 A 设 `30 s`，A 用掉 `7 s` 后给 B 传 `23 s`，B 用掉 `4 s` 后给 C 传 `19 s`。无透传反例中（见下图），入口 A 设 `10 s` 调 B；B 花 `8 s` 才调 C，本只剩 `2 s`，却硬编码 `20 s` 超时；请求在 C 队列积压 `5 s`，于 $`t = 13\text{ s}`$ 出队时 A 早已在 $`t = 10\text{ s}`$ 断开，C 却以为还剩 `15 s` 照常执行，最晚跑到 $`t = 28\text{ s}`$（晚于入口 `18 s`）。若 C 刚巧在超时后一点点算完，还会出现服务端记 `OK`、客户端记 `DEADLINE_EXCEEDED` 的监控分裂[[19]](https://grpc.io/blog/deadlines/)。改为透传剩余 `2 s` 后，C 在 $`t = 13\text{ s}`$ 出队见已超期 `3 s`，零执行直接丢弃。

![透传剩余截止时间让下游出队即弃，省掉过期白跑](assets/07-retry-budget-deadline/fig-06.svg)

截止时间过宽还会在双峰延迟（Bimodal Latency）故障下抽干线程池[[2]](https://sre.google/sre-book/addressing-cascading-failures/)：`10` 台前端共 `1,000` 个线程承接 `1,000 req/s`，正常请求 `100 ms` 仅占 `95`–`100` 个线程；若下游某分片卡死导致 `5%` 请求（`50 req/s`）挂满 `100.0 s` 截止时间，仅这 `5%` 就要占 $`50 \times 100 = 5,000`$ 个线程（总需求 `5,095`），系统只能服务 $`1,000 / 5,095 \approx 19.6\%`$ 的流量，错误率达 `80.4%`。把截止时间收紧到 `1.0 s` 后，卡死请求仅占 `50` 个线程（总需求 `145`），`95.0%` 正常请求全部成功，错误率锁在坏分片自身的 `5.0%`。

用三跳链路 `A -> B -> C`（`50,000` 请求蒙特卡洛复算：入口总预算 `1,000 ms`，B 前置耗时均值 `550 ms`，传输余量 `20 ms`，C 队列等待均值 `320 ms`、执行 CPU 均值 `240 ms`）对比四种下游策略：

| 下游超时与取消策略 | 有效好吞吐占比 | C 启动执行占比 | C 平均总 CPU | C 花在超时请求上的无效 CPU（占 C 总 CPU） |
|---|---|---|---|---|
| 1. 每跳静态 `1 s` 超时（无透传） | `44.0%` | `89.1%` | `205.7 ms/req` | `118.8 ms/req`（`57.8%`） |
| 2. 透传剩余时间 + C 出队校验 | `44.0%` | `66.9%` | `161.1 ms/req` | `74.3 ms/req`（`46.1%`） |
| 3. 出队校验 + 执行中途响应 `ctx.Done()` | `44.0%` | `66.9%` | `125.0 ms/req` | `38.2 ms/req`（`30.5%`） |
| 4. 叠加最低存活门槛（剩 `< 100 ms` 拒跑） | `43.7%` | `58.2%` | `120.6 ms/req` | `34.0 ms/req`（`28.2%`） |

仅在出队干活前校验 `ctx.Err()`（策略 2），好吞吐不变（`44.0%`）就拦掉了 `22.2` 个百分点的过期请求；配合执行中途响应 HTTP/2 `RST_STREAM(CANCEL)` 取消（策略 3），C 的平均总 CPU 从 `205.7 ms/req` 降到 `125.0 ms/req`；再对剩余时间不足本服务最小物理耗时 `100 ms` 的请求提前拒跑（策略 4），无效 CPU 进一步压到 `34.0 ms/req`。

### 3.3 级联超时嵌套算术与下游熔断器解耦

同时开启重试与 deadline 时，外层总预算需包住内层重试周期。Envoy 路由 `timeout`（`x-envoy-upstream-rq-timeout-ms`）涵盖全部重试与退避睡眠：例如总 `timeout` 为 `3 s`、首试耗去 `2.7 s`，重试连同退避仅剩 `0.3 s`；若只配 `timeout` 未配 `per_try_timeout`（`x-envoy-upstream-rq-per-try-timeout-ms`），首试超时即耗光全部预算，一次重试也不会触发[[12]](https://www.envoyproxy.io/docs/envoy/latest/configuration/http/http_filters/router_filter)。Envoy 还通过 `x-envoy-expected-rq-timeout-ms`（需入向开启 `respect_expected_rq_timeout`）传递预期时长，并用 `upstream_rq_timeout_budget_percent_used` 统计预算消耗比例[[13]](https://www.envoyproxy.io/docs/envoy/latest/configuration/upstream/cluster_manager/cluster_stats)。

按 Grab 工程团队给出的级联不等式[[21]](https://engineering.grab.com/context-deadlines-and-how-to-set-them)，上游赋给 B 的截止时间需满足 $`T(A \to B) > L(B) + M \cdot T_{\text{try}}(C) + B_{\max}(C)`$：若 C 单次超时 `1,000 ms`、重试 `1` 次（`2` 次尝试）、退避 `500 ms`，仅 C 一跳就需 `2,500 ms` 窗口，A 若仍配 `1,000 ms` 则每次重试返回前 A 必已断开。

Grab 同时指出了一条关键反直觉边界：下游本地熔断器不能因上游透传进来的短 `ctx.Done()` 跳闸[[21]](https://engineering.grab.com/context-deadlines-and-how-to-set-them)。否则某个非核心调用方误传 `15 ms` 的 `grpc-timeout`，就会把共享服务 C 对健康存储（本跳契约 `200 ms`）的熔断器踢开，误伤全站正常调用方：

```go
func callStorageWithBreaker(parentCtx context.Context, cb CircuitBreaker, req Query) (Resp, error) {
    const hopHealthTimeout = 200 * time.Millisecond
    start := time.Now()
    callCtx, cancel := context.WithTimeout(parentCtx, hopHealthTimeout)
    defer cancel()

    return cb.Execute(func() (Resp, error) {
        r, err := storageClient.Query(callCtx, req)
        // 因上游极短 parentCtx 提前取消且未达本跳 200 ms 阈值时，不计入熔断器故障
        if err != nil && parentCtx.Err() != nil && time.Since(start) < hopHealthTimeout {
            return r, MarkNonTripError(err)
        }
        return r, err
    })
}
```

## 第 4 章 · 对冲请求与共享预算：用可控的额外负载削平长尾

失败重试要等报错或超时才启动，来不及拯救偶发 GC 或后台刷盘带来的几十毫秒尾延迟。对冲请求（Hedged Requests / Backup Requests）在首请求超过预期高分位延迟（如 `p95`）时，并发向另一副本发出第二份相同请求，取先返回者并取消慢分支[[22]](https://doi.org/10.1145/2408776.2408794)。对冲本质上是用受控冗余流量置换尾延迟，失去利用率边界与共享配额时同样会演变为过载放大器。

### 4.1 扇出尾延迟放大与延迟对冲的生存函数算术

Dean 与 Barroso 在《The Tail at Scale》中给出了并行扇出对尾延迟的放大公式[[22]](https://doi.org/10.1145/2408776.2408794)：一次根请求并行查 $`m`$ 个独立分片，单分片慢于阈值 $`T`$ 的概率为 $`p`$，则根请求慢于 $`T`$ 的概率为 $`1 - (1 - p)^m`$。单节点 `p99 = 1 s`（$`p = 1\%`$）在扇出 `m = 100` 时会让 `63.4%` 的用户请求超 `1 s`；单节点万分之一超 `1 s`（$`p = 0.01\%`$）在扇出 `m = 2,000` 时仍有 `18.1%` 超 `1 s`；生产根服务单叶 `p99 = 10 ms`，等全部分支集齐时 `p99` 达 `140 ms`（等前 `95%` 完成为 `70 ms`）。

设两副本尾延迟相互独立，单副本生存函数为 $`S(t) = \mathbb{P}(T > t)`$。首请求发出满阈值 $`d`$ 未返回时发对冲副本，额外请求比例恰为 $`S(d)`$，且 $`t > d`$ 时的合成生存函数降为二次乘积：

$$S_{\text{hedge}}(t) = \mathbb{P}(T_1 > t \;\wedge\; d + T_2 > t) = S(t) \cdot S(t - d) \quad (t > d)$$

以 Pareto 分布（$`x_m = 5.0\text{ ms}, \alpha = 1.5`$）复算不同对冲阈值的负载与延迟权衡：

| 对冲触发策略 | 等待阈值 $`d`$ | 额外请求负载 | 合成 `p95` | 合成 `p99` | 合成 `p99.9` |
|---|---|---|---|---|---|
| 不发对冲（基线） | $`\infty`$ | `+0.0%` | `36.8 ms` | `107.7 ms` | `500.0 ms` |
| 按 `p99` 延迟对冲 | `107.7 ms` | `+1.0%` | `36.8 ms` | `107.7 ms` | `127.4 ms` |
| 按 `p95` 延迟对冲 | `36.8 ms` | `+5.0%` | `36.8 ms` | `48.0 ms` | `71.7 ms` |
| 按 `p50` 延迟对冲 | `7.9 ms` | `+50.0%` | `18.1 ms` | `27.5 ms` | `54.1 ms` |
| 零延迟双发克隆（`0 ms`） | `0.0 ms` | `+100.0%` | `13.6 ms` | `23.2 ms` | `50.0 ms` |

按 `p95`（`36.8 ms`）延迟对冲仅增加 `+5.0%` 负载，就把 `p99` 从 `107.7 ms` 压到 `48.0 ms`、把 `p99.9` 从 `500.0 ms` 压到 `71.7 ms`。Google BigTable 跨 `100` 台服务器读 `1,000` 键的基准测试中，`10 ms` 延迟对冲以 `2%` 额外请求将 `p99.9` 从 `1,800 ms` 压到 `74 ms`（提速 `24.3` 倍，削减 `95.9%`）；若在副本队列层引入间隔 `1 ms`（两倍网络单程时延）互发取消的「绑定请求（Tied Requests）」，还能把 `p50` 降 `16%`、`p99.9` 降近 `40%`，且额外磁盘开销不足 `1%`[[22]](https://doi.org/10.1145/2408776.2408794)。

### 4.2 高利用率下的增益反转与重试-对冲共享预算

当集群进入高利用率区间且无法退回在途执行时，对冲多塞入的 `5%` 请求会显著推陡排队曲线。在服务率为 $`\mu`$、基础利用率为 $`\rho_0`$ 的 `M/M/1` 队列中，无对冲分位延迟为 $`t_{q,\text{unhedged}} = -\ln(1 - q) / [\mu(1 - \rho_0)]`$；开启按滚动 $`1 - b`$ 分位点触发的延迟对冲后，有效利用率升至 $`\rho_{\text{eff}} = (1 + b)\rho_0`$，对 $`1 - q < b`$ 的合成延迟闭式解为：

$$t_{q,\text{hedge}}(\rho_0) = \frac{-\ln(1 - q) - \ln b}{2\mu\big(1 - (1 + b)\rho_0\big)}$$

令 $`t_{q,\text{hedge}}(\rho^*) = t_{q,\text{unhedged}}(\rho^*)`$，消去 $`\mu`$ 即得对冲收益由正转负的临界利用率：

$$\rho^*(q, b) = \frac{-\ln(1 - q) + \ln b}{-\ln(1 - q)\cdot(1 + 2b) + \ln b}$$

取 $`b = 5\%`$（滚动 `p95` 对冲），`p99` 的反转点为 $`\rho^* = 77.8\%`$，`p99.9` 的反转点为 $`\rho^* = 85.0\%`$。在 $`\mu = 1,000\text{ req/s}`$ 下，基础利用率 `50%`、`70%` 时对冲把 `p99` 从 `9.2`、`15.4 ms` 压低到 `8.0`、`14.3 ms`；越过 `77.8%` 到 `78%` 时，对冲 `p99`（`21.0 ms`）反超无对冲（`20.9 ms`）；`85%` 时恶化至 `35.4 ms`（无对冲 `30.7 ms`，`p99.9` 同为 `46.1 ms`）；`90%` 时从 `46.1 ms` 恶化至 `69.1 ms`；到 `96%` 时有效利用率突破 `100%`，队列发散。若把 `hedgingDelay` 静态写死在 `50%` 利用率标定的 `5.99 ms` 且不设预算，基础利用率超过约 `61.5%` 就失去不动点，对冲比例自激发散（`70%` 时初始对冲比例已达 `16.6%`）。

![队列利用率超 77.8% 后，5% 对冲反而推高 p99 延迟](assets/07-retry-budget-deadline/fig-07.svg)

因此生产对冲需配齐四条硬约束：一是如 Finagle `MethodBuilder.idempotent(maxExtraLoad = 1.percent)` 那样基于滑动延迟历史触发，并将对冲与失败重试并入同一个 `RetryBudget` 扣减，持续监控 `backups_sent`、`backups_won`、`budget_exhausted`[[15]](https://twitter.github.io/finagle/guide/MethodBuilder.html)；二是遵循 gRPC A6 规范，单方法在 `retryPolicy` 与 `hedgingPolicy` 间二选一，共用 `retryThrottling` 令牌桶（跌至半桶或收到负 `grpc-retry-pushback-ms` 立即停发对冲）[[10]](https://github.com/grpc/proposal/blob/master/A6-client-retries.md)；三是任一分支收到 `Response-Headers` 进入 `committed` 态后立即向其余分支发 `RST_STREAM(CANCEL)`（Envoy 对应 `x-envoy-hedge-on-per-try-timeout`[[12]](https://www.envoyproxy.io/docs/envoy/latest/configuration/http/http_filters/router_filter)）；四是仅限幂等请求开启。

## 第 5 章 · 典型故障与公开事故：惊群重连、认证重试放大与超时级联

DynamoDB 2015-09-20 与 AWS `us-east-1` 2021-12-07 两起重试维持案例已在 [CTL-03](./03-metastable-failures.md) 详述。本章选取另外三起聚焦于调用侧机制缺陷的公开事故——重启后集中重新认证的惊群、认证端点重试放大、数据库延迟升高叠加重试打满共享 Envoy 池——及一个串联超时与对冲的示意算例。

### 5.1 【公开事故】Cloudflare 2025-09-12：前端循环调用叠加重启后集中重新认证的惊群打垮租户授权服务

2025 年 9 月 12 日，Cloudflare 控制台与多项公共 API 发生历时 `75` 分钟（`17:57`–`19:12 UTC`）的服务降级[[23]](https://blog.cloudflare.com/deep-dive-into-cloudflares-sept-12-dashboard-and-api-outage/)。当日 `16:32 UTC` 上线的新版 Dashboard 在一段 React `useEffect` 依赖数组里混入了每次重渲染都会重建的对象引用，导致客户端在后台循环高频请求 Tenant Service 的 `/organizations` 接口并在报错时重试。`78` 分钟后（`17:50 UTC`）后端部署新版 Tenant API Service，仅过 `7` 分钟（`17:57 UTC`）服务容量即被打满；因该服务负责 API 授权校验，大量外部 API 连带返回 `5xx`，控制台不可用。

扩容 Pod 后，外部 API 可用性在 `18:17 UTC` 回升至 `98%`，但控制台没有恢复：复盘指出，重启 Tenant Service 时所有人的控制台同时重新向 API 认证，形成惊群（Thundering Herd）使 API 再次失稳，控制台的循环调用缺陷又放大了这一惊群；同时遥测指标未区分重试尝试与新请求，干扰了根因定位。`18:58 UTC` 为恢复控制台而移除部分报错代码路径、发布新版 Tenant Service，这次修补反而让 API 再次受损；`19:01 UTC` 发布临时限流规则以减轻打向 Tenant API Service 的流量，`19:12 UTC` 回滚有问题的 Tenant API Service 变更，控制台可用性恢复到 100%[[23]](https://blog.cloudflare.com/deep-dive-into-cloudflares-sept-12-dashboard-and-api-outage/)。事后改进除热修复控制台循环调用缺陷、给 Tenant Service 补容量并迁到 Argo Rollouts 自动回滚外，也包括在控制台重试中加入随机延迟，以及在 API 调用中标注请求是重试还是新请求。

![前端循环调用叠重启后集中重新认证，令授权服务持续过载](assets/07-retry-budget-deadline/fig-08.svg)

### 5.2 【公开事故】GitHub 2026-08-17：边车并发饱和叠加客户端重试放大，拖住认证与令牌恢复

2026 年 8 月 17 日 `13:40 UTC`，GitHub 发生历时 `7` 小时 `35` 分钟（客户侧影响约 `6` 小时 `44` 分钟）的可用性退化，峰值时受影响服务边缘入口有 `56.07%` 的请求失败或变慢，波及约 `29,000` 个组织、产生约 `480` 万次失败或慢请求[[24]](https://github.blog/news-insights/company-news/github-availability-report-august-2026/)。起因是破纪录的入站流量涌入单一数据中心，打满负载均衡器：某服务网格边车触及并发上限且未自动扩缩，多台负载均衡节点耗尽网络流表上限，拖慢共享网关认证路径。

复盘还指出，一个潜伏的客户端重试缺陷让打向某个内部认证端点的流量急剧放大，拖慢了 Copilot Token Service 的恢复；复盘把边车未扩容、重试行为和客户端约束不足一并列为核心弱点。工程团队通过将部分流量切到另一数据中心、调低网关重试、停掉流表耗尽节点的负载均衡进程，并直接封禁触发重试风暴的内部端点请求立即止血，待底座恢复后再分阶段缓慢放回剩余带重试放大的客户端流量[[24]](https://github.blog/news-insights/company-news/github-availability-report-august-2026/)。

### 5.3 【公开事故】DoorDash 2022-05-12：数据库缩容推高查询延迟引发超时重试，打满共享 Envoy 并发上限

2022 年 5 月 12 日，DoorDash 遭遇持续约三个半小时的全局故障（复盘时间线：`15:57` 再次收到一批延迟告警，`16:04` 值班被呼叫排查错误，`19:30` 服务恢复健康稳定）[[25]](https://careersatdoordash.com/blog/doordashs-may-12th-outage/)。上午 `09:40` 例行缩容配送数据库集群后，查询延迟的上升超出以往同类操作的预期（`10:29` 起陆续有 p99 延迟告警），配送服务响应变慢。依赖它的服务出现超时并返回错误；延迟升高的请求占住连接，叠加重试带来的额外流量，迅速推高东西向共享 Envoy 网格集群的活跃连接与在途请求数。

`16:12` 共享 Envoy 集群撞上默认熔断并发上限（默认 `1,024`[[11]](https://www.envoyproxy.io/docs/envoy/latest/api-v3/config/cluster/v3/circuit_breaker.proto)）开始直接返回 `503`，连与配送库无明显依赖的主站 `www.doordash.com` 也一并中断。期间在线调整数据库超时并重启节点反而恶化尾延迟；`17:30` 在边缘关掉消费者流量、阻止下单，期望系统恢复并清空请求队列，随后用 `30` 分钟逐步放量，`18:00`–`18:22` 部分恢复到正常订单量的 `80%`；此后团队把焦点拉回配送库延迟，扩容服务实例与数据库代理实例、重启部分数据库实例以撤销事中改动，`19:30` 服务恢复健康稳定[[25]](https://careersatdoordash.com/blog/doordashs-may-12th-outage/)。

![局部慢响应经超时重试放大，打满共享代理并发上限](assets/07-retry-budget-deadline/fig-09.svg)

### 5.4 【示意】三跳静态 1 s 超时叠加静态对冲，把下游锁进无效工作

以下为按机制构造的示意场景，数字为算例。

商品聚合链路 `网关 A -> 聚合 B -> 库存 C` 容量 $`\mu = 1,000\text{ req/s}`$，日常负载 `500 req/s`（利用率 `50%`）。链路存在三处配置缺陷：三跳各自写死静态 `1,000 ms` 超时且 C++ 服务 B 未调 `ClientContext::FromServerContext` 透传 `grpc-timeout`；B 对 C 配了静态 `5.99 ms` 对冲延迟且未开 `retryThrottling`；A 与 B 各留了 `3` 次超时重试。

大促预热流量升至 `700 req/s`（基础利用率 `70%`）时，静态 `5.99 ms` 对冲比例从 `5%` 跳到 `16.6%` 并发生正反馈自激，几秒内把 C 有效到达率推过 `1,000 req/s`。队列均值升至 `320 ms`、B 前置耗时升至 `550 ms` 后，按 3.2 节复算，C 把 `57.8%` 的执行 CPU（`118.8 ms/req`）花在入口 A 已满 `1,000 ms` 断开的作废请求上，A 与 B 的超时重试还会把这些作废请求再次送进 C 的队列。值班处置分三步：先把 `upstream.use_retry` 置 `0` 并关停静态对冲，负载立刻退回 `700 req/s`，`p99` 回落至 `15.4 ms`；接着补齐 `grpc-timeout` 透传与 C 出队及查库中途取消，把高压无效 CPU 占比压到 `30.5%`；最后收口为 B 单点重试，并将对冲绑定到 `maxTokens = 10, ratio = 0.1` 的共享预算桶。

## 第 6 章 · Runbook：重试风暴、预算耗尽与截止时间错配排障清单

以下检查项以 Envoy（管理端口示例 `9901`）与 gRPC 为例，使用其他代理或 SDK 时替换为对应指标。

- [ ] **1. 分离首次请求与重试流量**：执行 `curl -s 'http://127.0.0.1:9901/stats?filter=upstream_rq_(total|retry)$'`，算 `rate(upstream_rq_retry[1m]) / (rate(upstream_rq_total[1m]) - rate(upstream_rq_retry[1m]))`。正常期低于 `2%`，超过 `10%` 判定重试正在放大过载。
- [ ] **2. 排查被重试掩盖的中间 5xx**：查询 `curl -s 'http://127.0.0.1:9901/stats?filter=retry\.upstream_rq_5'`。若最终 `upstream_rq_503` 近乎 `0` 而 `retry.upstream_rq_503` 持续增长，说明上游已在报错、正靠消耗重试预算硬扛。
- [ ] **3. 检查预算拦截与并发池溢出**：看 `upstream_rq_retry_overflow` 与 `upstream_rq_pending_overflow`。重试占比超 `20%` 而 `retry_overflow == 0`，说明漏配 `retry_budget` 或应用层绕过边车做了额外重试。
- [ ] **4. 核查多层重复重试**：检查入站 `grpc-previous-rpc-attempts` 分布及单 `trace_id` 叶子 Span 数。单笔外部请求触发超过单层 `maxAttempts`（如 `> 4` 次）叶子调用时，立即收口为单点重试。
- [ ] **5. 一键切断重试与对冲（紧急止血）**：执行 `curl -X POST 'http://127.0.0.1:9901/runtime_modify?upstream.use_retry=0'` 秒级关停代理重试；gRPC 服务端过载时回传 `grpc-retry-pushback-ms: -1` 或不可重试状态码叫停客户端重试与对冲。
- [ ] **6. 对照上下游超时状态码找僵尸工作**：若调用方大量报 `DEADLINE_EXCEEDED`（或 `upstream_rq_timeout`），而下游服务端自身 `OK` 率仍超 `99%` 且 CPU 满载，说明下游正在白跑已过期请求。
- [ ] **7. 验证 `grpc-timeout` 传播是否断链**：抽样抓包核实入站是否携带 `grpc-timeout` 或 `x-envoy-expected-rq-timeout-ms`，排查 C++ 漏写 `ClientContext::FromServerContext` 或跨线程异步任务误传 `context.Background()`。
- [ ] **8. 核对总超时与单次尝试超时嵌套关系**：确认开启重试的路由均显式配有 `per_try_timeout < timeout`，且满足 $`T_{\text{upstream}} > L_{\text{local}} + M \cdot T_{\text{per\_try}} + B_{\max}`$。
- [ ] **9. 检查对冲胜出率与利用率水位**：若后端 CPU 或线程池利用率超过 `75%`（逼近 `77.8%` 反转阈值），或 `backups_sent` 超 `5%` 且 `backups_won / backups_sent < 20%`，立即关闭 hedging。
- [ ] **10. 排查碎片化实例桶滞后与共享客户端连坐**：千级副本细粒度服务调小单实例初始 `maxTokens`（防 `500` 令牌桶拖 `17.86 s` 才耗尽）；开启 AWS SDK `adaptive` 模式时隔离热点资源与核心资源的 `Client` 实例。
- [ ] **11. 隔离上游短 deadline 对本地熔断器的污染**：共享服务熔断器异常跳闸而下游存储延迟正常时，拆分各调用方传入的剩余 `grpc-timeout`，将未达本跳健康阈值的上游 `parentCtx.Err()` 排除在熔断计数之外。
- [ ] **12. 带全抖动与预算阶梯放量**：队列与连接池排空后，先确认 `retry_budget`（`20%`）或 `tokenRatio`（`0.1`）及 Full Jitter 已生效，再按每档不超过 2 倍步长恢复边缘流量，观察重试占比稳在 `2%` 以内再进下一档。

## 延伸阅读

- 📎 [CTL-03｜控制论底座｜亚稳态故障：触发与维持效应、迟滞环、重试放大与恢复所需的降载深度](./03-metastable-failures.md)：重试放大与超时作废构成的迟滞环及降载深度计算。
- 📎 [CTL-05｜过载与准入｜自适应并发限制：AIMD、Vegas、Gradient 算法、最小 RTT 估计与并发上限漂移](./05-adaptive-concurrency.md)：用排队延迟梯度动态调整并发上限。
- 📎 [CTL-06｜过载与准入｜弃载：自适应 LIFO 与 CoDel、优先级与按成本弃载、弃载点选在哪一层](./06-load-shedding.md)：服务端队列过期丢弃、LIFO 与按优先级弃载。
- 📎 [CTL-08｜过载与准入｜熔断与异常摘除的动态行为：半开探测、恢复振荡、摘除上限与负载均衡联动](./08-circuit-breaker-outlier.md)：熔断半开探测与慢实例摘除，承接本篇 3.3 节熔断解耦。
- 📎 [SRE-15｜韧性｜依赖治理：超时、重试预算、熔断、降级与亚稳态故障](https://zyaochen.github.io/sre-runbook/15-dependency-governance/)：强弱依赖分级与 Slack、Roblox 重试事故分析。
- 📎 [DATA-04｜存储引擎｜连接池、执行计划与雪崩保护：Little 定律算池容量、统计失真、计划跳变与 SQL 熔断](https://zyaochen.github.io/sre-data/04-pool-slowquery-overload/)：应用侧上下文超时如何透传为数据库查询超时与连接池保护。
- 📎 [OBS-02｜信号与采集｜OpenTelemetry 埋点与上下文传播：W3C TraceContext、异步跨线程断链、有界队列与零侵入自动注入](https://zyaochen.github.io/sre-observability/02-otel-sdk-context/)：跨线程与跨 RPC 上下文传播底层机制。
- 📎 [NET-16｜云原生｜南北网关与东西网格：Gateway API、Envoy、Sidecar 与 Ambient Mesh](https://zyaochen.github.io/sre-network/16-gateway-service-mesh/)：Envoy 边车连接池、路由过滤器与网格数据面配置。

## 参考文献

[1] Marc Brooker. Timeouts, retries, and backoff with jitter. Amazon Builders' Library (2019) [https://aws.amazon.com/builders-library/timeouts-retries-and-backoff-with-jitter/](https://aws.amazon.com/builders-library/timeouts-retries-and-backoff-with-jitter/)

[2] Google. Site Reliability Engineering, Chapter 22: Addressing Cascading Failures (online edition, 2016) [https://sre.google/sre-book/addressing-cascading-failures/](https://sre.google/sre-book/addressing-cascading-failures/)

[3] Google. Site Reliability Engineering, Chapter 21: Handling Overload (online edition, 2016) [https://sre.google/sre-book/handling-overload/](https://sre.google/sre-book/handling-overload/)

[4] Marc Brooker. Exponential Backoff And Jitter. AWS Architecture Blog (2015) [https://aws.amazon.com/blogs/architecture/exponential-backoff-and-jitter/](https://aws.amazon.com/blogs/architecture/exponential-backoff-and-jitter/)

[5] AWS Samples. aws-arch-backoff-simulator: src/backoff_simulator.py (2015) [https://github.com/aws-samples/aws-arch-backoff-simulator/blob/master/src/backoff_simulator.py](https://github.com/aws-samples/aws-arch-backoff-simulator/blob/master/src/backoff_simulator.py)

[6] AWS. AWS SDKs and Tools Reference Guide: Retry behavior (2026) [https://docs.aws.amazon.com/sdkref/latest/guide/feature-retry-behavior.html](https://docs.aws.amazon.com/sdkref/latest/guide/feature-retry-behavior.html)

[7] Matthew Miller. Updated default retry behavior for AWS SDKs and tools. AWS Developer Tools Blog (2026) [https://aws.amazon.com/blogs/developer/updated-default-retry-behavior-for-aws-sdks-and-tools/](https://aws.amazon.com/blogs/developer/updated-default-retry-behavior-for-aws-sdks-and-tools/)

[8] AWS Boto. botocore/retries/throttling.py: CubicCalculator (2026) [https://github.com/boto/botocore/blob/develop/botocore/retries/throttling.py](https://github.com/boto/botocore/blob/develop/botocore/retries/throttling.py)

[9] Marc Brooker. Fixing retries with token buckets and circuit breakers. Marc's Blog (2022) [https://brooker.co.za/blog/2022/02/28/retries.html](https://brooker.co.za/blog/2022/02/28/retries.html)

[10] Noah Eisen, Eric Gribkoff. gRFC A6: gRPC Retry Design (last updated 2024) [https://github.com/grpc/proposal/blob/master/A6-client-retries.md](https://github.com/grpc/proposal/blob/master/A6-client-retries.md)

[11] Envoy Project. config.cluster.v3.CircuitBreakers: Thresholds and RetryBudget (latest docs, 2026) [https://www.envoyproxy.io/docs/envoy/latest/api-v3/config/cluster/v3/circuit_breaker.proto](https://www.envoyproxy.io/docs/envoy/latest/api-v3/config/cluster/v3/circuit_breaker.proto)

[12] Envoy Project. HTTP Router filter configuration (latest docs, 2026) [https://www.envoyproxy.io/docs/envoy/latest/configuration/http/http_filters/router_filter](https://www.envoyproxy.io/docs/envoy/latest/configuration/http/http_filters/router_filter)

[13] Envoy Project. Cluster manager statistics (latest docs, 2026) [https://www.envoyproxy.io/docs/envoy/latest/configuration/upstream/cluster_manager/cluster_stats](https://www.envoyproxy.io/docs/envoy/latest/configuration/upstream/cluster_manager/cluster_stats)

[14] Alex Leong. How we designed retries in Linkerd 2.2. Linkerd Blog (2019) [https://linkerd.io/2019/02/22/how-we-designed-retries-in-linkerd-2-2/](https://linkerd.io/2019/02/22/how-we-designed-retries-in-linkerd-2-2/)

[15] Twitter Finagle Project. MethodBuilder User Guide (2024) [https://twitter.github.io/finagle/guide/MethodBuilder.html](https://twitter.github.io/finagle/guide/MethodBuilder.html)

[16] Roy Fielding, Mark Nottingham, Julian Reschke. RFC 9110: HTTP Semantics (2022) [https://www.rfc-editor.org/rfc/rfc9110.html](https://www.rfc-editor.org/rfc/rfc9110.html)

[17] gRPC Authors. Deadlines Guide (2026) [https://grpc.io/docs/guides/deadlines/](https://grpc.io/docs/guides/deadlines/)

[18] gRPC Authors. gRPC over HTTP2 Specification (2026) [https://github.com/grpc/grpc/blob/master/doc/PROTOCOL-HTTP2.md](https://github.com/grpc/grpc/blob/master/doc/PROTOCOL-HTTP2.md)

[19] Gráinne Sheerin. gRPC and Deadlines. gRPC Blog (2018) [https://grpc.io/blog/deadlines/](https://grpc.io/blog/deadlines/)

[20] David Yanacek. Using load shedding to avoid overload. Amazon Builders' Library (2019) [https://aws.amazon.com/builders-library/using-load-shedding-to-avoid-overload/](https://aws.amazon.com/builders-library/using-load-shedding-to-avoid-overload/)

[21] Michael Cartmell. Context Deadlines and How to Set Them. Grab Tech Blog (2019) [https://engineering.grab.com/context-deadlines-and-how-to-set-them](https://engineering.grab.com/context-deadlines-and-how-to-set-them)

[22] Jeffrey Dean, Luiz André Barroso. The Tail at Scale. Communications of the ACM, 56(2), 74–80 (2013) [https://doi.org/10.1145/2408776.2408794](https://doi.org/10.1145/2408776.2408794)

[23] Tom Lianza, Joaquin Madruga. A deep dive into Cloudflare’s September 12, 2025 dashboard and API outage. Cloudflare Blog (2025) [https://blog.cloudflare.com/deep-dive-into-cloudflares-sept-12-dashboard-and-api-outage/](https://blog.cloudflare.com/deep-dive-into-cloudflares-sept-12-dashboard-and-api-outage/)

[24] Jakub Oleksy. GitHub availability report: August 2026. The GitHub Blog (2026) [https://github.blog/news-insights/company-news/github-availability-report-august-2026/](https://github.blog/news-insights/company-news/github-availability-report-august-2026/)

[25] Ryan Sokol. DoorDash's May 12th Outage. DoorDash Engineering Blog (2022) [https://careersatdoordash.com/blog/doordashs-may-12th-outage/](https://careersatdoordash.com/blog/doordashs-may-12th-outage/)

---

上一篇：[CTL-06｜过载与准入｜弃载：自适应 LIFO 与 CoDel、优先级与按成本弃载、弃载点选在哪一层](./06-load-shedding.md) · [目录](./README.md) · 下一篇：[CTL-08｜过载与准入｜熔断与异常摘除的动态行为：半开探测、恢复振荡、摘除上限与负载均衡联动](./08-circuit-breaker-outlier.md)
