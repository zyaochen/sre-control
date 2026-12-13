# CTL-08｜过载与准入｜熔断与异常摘除的动态行为：半开探测、恢复振荡、摘除上限与负载均衡联动

> **一句话**：服务级状态机熔断与主机级被动异常摘除（Outlier Detection）作用在两个不同粒度上，却受同一条反馈约束：隔离故障节点会压缩负载均衡分母，把存活实例利用率按 $`1/(1-e)`$ 放大；恢复阶段则用空载探针猜测满载容量，可能与自动缩容、冷缓存和多客户端同步探测锁成持续数小时的开合振荡。
>
> 🎯 **这篇文档解决什么问题**：线上有五个常见反常现象。单台下游磁盘卡死，客户端熔断器却把整个下游切到 `0%` 可用；上游扩到 `100` 个副本后，下游偶发 `20%` 错误率就会频繁误跳闸；把 Envoy `max_ejection_percent` 调到 `80%` 想摘净坏机器，摘过半数却触发 `50%` 恐慌阈值，坏机器重新接流；熔断打开期间后端缩到最小 `3` 个副本，半开探针 `2 ms` 通过，闭合后 `3 s` 内再次超时跳开；把健康检查超时从 `4 s` 拉长到 `59 s` 止住了级联摘除，随后却暴露出粘滞会话把老实例单机压垮。
>
> 使用方式：第 1 章区分状态机熔断、并发舱壁与异常摘除，给出滑窗与二项分布误跳闸算术；第 2 章拆解 Envoy 与 gRPC 的异常摘除算子、`21.69%` 离群失明边界与线性退避；第 3 章推导摘除上限、恐慌阈值与同区优先路由的联动；第 4 章分析半开探测惊群、慢启动盲区及熔断与 HPA 互锁；第 5 章复盘三起公开事故与一个示意场景。值班排障可直接翻到第 6 章。文中公开资料核对于 2026 年 12 月。

## 导读 · 先给结论

- **单实例退化用主机级异常摘除，全集群过载用并发舱壁与自适应预算，慎用服务级二元熔断**：三态熔断器把连续错误率变成 `0%` 与 `100%` 两档跳变开关[[1]](https://martinfowler.com/bliki/CircuitBreaker.html)[[8]](https://brooker.co.za/blog/2022/02/16/circuit-breakers.html)。局部 `20%` 分片故障时，把同样流量拆给 `100` 个窗口为 `10` 的客户端，每轮有 `96.4%` 的概率至少误跳闸 `1` 台，被误跳闸的客户端会连带切断自己那份流量里 `80%` 的正常请求。
- **标准差离群检测只抓少数派坏机，同步退化达到 `21.69%` 即失明**：Envoy 默认按 `1.9` 倍总体标准差计算成功率阈值[[11]](https://www.envoyproxy.io/docs/envoy/latest/api-v3/config/cluster/v3/outlier_detection.proto)[[12]](https://github.com/envoyproxy/envoy/blob/master/source/common/upstream/outlier_detection_impl.cc)。`5` 台上游坏 `1` 台（成功率 `50%`）时阈值为 `52.00%` 可摘除；坏 `2` 台时标准差扩至 `24.49%`、阈值跌到 `33.46%`（$`z = 1.22`$），两台坏机全部漏检。
- **摘除上限受存活容量余量与恐慌阈值双重夹击**：摘除比例为 $`e`$ 时存活实例负载按 $`1/(1-e)`$ 放大[[14]](https://sre.google/sre-book/addressing-cascading-failures/)。基线利用率 `60.0%` 下摘除 `40%` 即把存活节点推至 `100.0%` 满载；若继续摘除至 `55%`（可用 `45% < 50%`），Envoy 默认 `healthy_panic_threshold = 50%` 触发恐慌模式全量放行，`55.0%` 流量直接落回异常节点[[15]](https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/load_balancing/panic_threshold)。
- **开启异常摘除在 Istio 中会隐式激活同区优先路由**：Envoy 默认优先级过载因子为 `1.4`，同区健康度跌破 `71.4%` 才向跨区溢出[[18]](https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/load_balancing/priority)。跨区入口流量按 `70% / 20% / 10%` 偏斜时，开启 `OutlierDetection` 会让主可用区单副本负载升至全局轮询的 `2.1` 倍[[20]](https://istio.io/latest/docs/tasks/traffic-management/locality-load-balancing/)。
- **半开探针测的是空载延迟，放量慢于扩缩窗口才能解开互锁**：Zalando 2026 年事故中，熔断挡住约 `95%` 流量后 HPA 因后端仅剩约 `5 req/s/Pod` 缩至 `3` 副本；半开探针 `2 ms` 通过，闭合瞬间 `10` 倍流量涌入使排队逾 `100 ms` 并在 `3 s` 内重开，按分钟级窗口平均的 CPU 抹平了这 `3 s` 尖峰，HPA 一直停在 `3` 副本、循环反复[[22]](https://engineering.zalando.com/posts/2026/10/thundering-herd-of-circuit-breakers.html)。同时 Envoy 被动摘除到期恢复并不触发 `slow_start`，需主动健康检查或客户端慢放量配合[[23]](https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/load_balancing/slow_start)。

本篇在全书四个维度里的位置：增益与稳定对应二元开关的高增益跳变及熔断与 HPA 耦合出的极限环；信号与时延对应小窗口统计方差、空载探针观测失真与被动恢复滞后；执行与爆炸半径对应「整服务切断」与「单主机摘除」的粒度选择及 $`1/(1-e)`$ 负载转移；护栏与回退对应 `max_ejection_percent`、`healthy_panic_threshold`、退避抖动与保底副本。迟滞与死区定义见 [CTL-01](./01-feedback-loop-anatomy.md)，多控制器互扰见 [CTL-04](./04-oscillation-stability.md)，自适应并发与重试预算见 [CTL-05](./05-adaptive-concurrency.md) 与 [CTL-07](./07-retry-budget-deadline.md)。

![熔断与异常摘除改变路由分母，把负载反馈回存活节点](assets/08-circuit-breaker-outlier/fig-01.svg)

| 章节 | 回答的线上问题 | 核心机制 | 首选工具与指标 |
|---|---|---|---|
| 第 1 章 · 状态机熔断与并发舱壁 | 服务级熔断何时有用、何时放大局部故障 | 三态状态机、滑窗失真、二项分布误跳闸 | Resilience4j 指标、`upstream_rq_pending_overflow` |
| 第 2 章 · 被动异常摘除与退避 | 单机坏点怎么抓，为何多机同慢会漏检 | 连续 `5xx`、`1.9σ` 离群、`30s × k` 退避 | `ejections_active`、固定失败率算子 |
| 第 3 章 · 摘除上限与路由联动 | 摘掉坏机为何压垮好机或触发全量放行 | $`1/(1-e)`$ 放大、`50%` 恐慌阈值、`1.4` 溢出 | `lb_healthy_panic`、同区路由配置 |
| 第 4 章 · 半开探测与恢复振荡 | 根因已除，为何熔断仍每隔几十秒重开 | 探测惊群、`slow_start` 盲区、HPA 互锁 | `calc/08.py` 仿真、客户端慢放量 |
| 第 5 章 · 典型故障与公开事故 | 真实生产事故里这几条回路如何咬合 | 半开+HPA 死锁、健康检查阻塞、粘滞失衡 | Zalando、HubSpot、Miro 复盘 |
| 第 6 章 · Runbook | 线上大面积跳闸或批量摘除时怎么止血 | 12 条核查与处置清单 | 指标对照、算式与回退顺序 |

## 第 1 章 · 状态机熔断器与并发舱壁：粒度错配与小样本误跳闸

工程语境里「熔断」一词常混指三件事：客户端进程内的三态状态机、代理层的集群并发舱壁，以及负载均衡层的单主机被动摘除。先把三者的控制律拆开，才能看清各自的适用边界。

### 1.1 状态机熔断器的控制结构与典型参数

Michael Nygard 在《Release It!》中推广了软件熔断器模式，Martin Fowler 将其归纳为三态状态机[[1]](https://martinfowler.com/bliki/CircuitBreaker.html)：闭合态（Closed）放行请求并统计失败率；越过阈值后切入打开态（Open），冷却期内直接本地快速失败；冷却期满进入半开态（Half-Open），放行有限探测请求决定合闸或重开。

从控制论看，这是一台继电器式（Bang-Bang）开关控制器，控制量在 $`u(t) \in \{0, u_{\text{probe}}, 1\}`$ 间离散跳变。接替 Netflix Hystrix（项目已进入维护模式，最终版本为 `1.5.18`，见其 [README](https://github.com/Netflix/Hystrix)）的 Resilience4j 给出了标准默认参数[[2]](https://resilience4j.readme.io/docs/circuitbreaker)：

- **滑动窗口与最小样本**：默认采用计数环形缓冲区 `COUNT_BASED`（可选时间分桶 `TIME_BASED`），`slidingWindowSize = 100`，`minimumNumberOfCalls = 100`。未攒够最小调用数前即使全部失败也不评估跳闸。
- **失败与慢调用双阈值**：`failureRateThreshold = 50%`；同时统计慢调用，`slowCallDurationThreshold = 60000 ms`（`60 s`），`slowCallRateThreshold = 100%`。任一指标达标即转入 `OPEN`。
- **冷却与半开配额**：`waitDurationInOpenState = 60000 ms`（`60 s`），默认 `automaticTransitionFromOpenToHalfOpenEnabled = false`（期满后靠首个业务请求触发转换）。半开态分配容量为 `permittedNumberOfCallsInHalfOpenState = 10` 的独立缓冲区，凑齐 `10` 次后重新比对 `50%` 阈值；期间超额并发直接拒绝。注意 `maxWaitDurationInHalfOpenState` 默认为 `0 ms`（无限等待），若 `10` 个探测中有 `1` 个缺少底层 socket 超时而挂死，状态机将永久卡在 `HALF_OPEN`[[2]](https://resilience4j.readme.io/docs/circuitbreaker)。

早期 Hystrix 默认参数更激进：`requestVolumeThreshold = 20`、`errorThresholdPercentage = 50%`、`sleepWindowInMilliseconds = 5000 ms`，且半开态只放行 `1` 个试探请求（Single Probe），单次成功即全量合闸[[3]](https://github.com/Netflix/Hystrix/wiki/Configuration)[[4]](https://github.com/Netflix/Hystrix/wiki/How-it-Works)。在下游 `50%` 成功率的部分退化期，单探针每隔 `5 s` 就有 `50%` 概率误合闸冲击下游。

### 1.2 三种机制的边界：状态机、并发舱壁与异常摘除

Envoy 配置里名为 `circuit_breakers` 的模块并非三态状态机，而是各代理本地独立执行的静态并发水线（舱壁）；真正按错误表现隔离上游端点的机制是 `outlier_detection`[[5]](https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/circuit_breaking)[[7]](https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/outlier)。Envoy `circuit_breaker.proto` 的默认阈值为：`max_connections = 1024`、`max_pending_requests = 1024`、`max_requests = 1024`、`max_retries = 3`（若配置 `retry_budget`，默认允许活跃请求 `20%` 重试且保底 `min_retry_concurrency = 3`，覆盖 `max_retries`）[[6]](https://www.envoyproxy.io/docs/envoy/latest/api-v3/config/cluster/v3/circuit_breaker.proto)。超限请求立即标记 `UO` 并记入 `upstream_rq_pending_overflow`，槽位一释放即刻恢复放行，没有冷却关断期。

![单实例退化用主机级摘除，全量过载用并发舱壁与预算](assets/08-circuit-breaker-outlier/fig-02.svg)

三类机制对应的故障域互不替代：

1. **单实例故障**（单机坏盘、网卡丢包、Full GC）：`20` 台中坏 `1` 台仅拉出 `5%` 集群错误率，服务级状态机要么不动作，要么调低阈值错杀其余 `19` 台好机器；主机级被动异常摘除才能精准隔离单点。
2. **全集群过载或慢查询**：所有实例同慢，摘除只会缩小分母。此时靠并发舱壁截断排队长度，配合重试预算与自适应限流（[CTL-05](./05-adaptive-concurrency.md)、[CTL-07](./07-retry-budget-deadline.md)）连续削峰[[9]](https://sre.google/sre-book/handling-overload/)。
3. **可降级弱依赖整体瘫痪**（如推荐挂件、第三方接口断连，需立即返回本地默认值并保护调用方线程与连接池）：服务级状态机才真正适用。

### 1.3 窗口失真与客户端超时背后的无效工作

传感器窗口在高低流量切换时有两类失真[[2]](https://resilience4j.readme.io/docs/circuitbreaker)。其一，`COUNT_BASED`（窗口 `100`）在夜间 `0.1 req/s` 低流量下填满一轮需 `1,000 s`（`16.7 min`），而高峰 `50 req/s` 下仅需 `2.0 s`（`calc/08.py` 第 1 节）；`10 min` 前早已恢复的闪断失败仍留在缓冲区里，与新近偶发超时拼出 `50%` 误跳闸。其二，`TIME_BASED`（如 `10 s` 窗口）在流量跌至 `0.5 req/s` 时窗口内仅剩 `5` 个样本，若 `minimumNumberOfCalls` 设得过小，偶发 `3` 次错误便触发全断。

超时实现同样会扭曲反馈效果。客户端超时只让调用方提前报错并计入熔断计数，服务端并未收到取消信号；Zalando 的复盘就把「客户端超时丢弃请求后，服务端仍继续处理」列为加剧排队的原因之一[[22]](https://engineering.zalando.com/posts/2026/10/thundering-herd-of-circuit-breakers.html)。若服务端重查询实耗 `800 ms`、客户端 `100 ms` 超时，跳闸前放过的 `100` 个请求在客户端超时后仍占用服务端线程继续空跑 `700 ms`，白白消耗 `70.0` 个线程秒的作废工作（占服务端总工时的 `87.5%`，即 $`700 / 800`$），构成 [CTL-03](./03-metastable-failures.md) 中的典型维持效应。

### 1.4 独立客户端视角下的二项分布误跳闸算术

Marc Brooker 在 2022 年指出，分片与单元化系统本来设计为部分失效，而熔断器会把部分失效变成完全失效[[8]](https://brooker.co.za/blog/2022/02/16/circuit-breakers.html)。客户端数量会放大这个问题：当上游水平扩展为大量无协调客户端时，把同一份总流量拆进每个客户端的局部小窗口，会显著放大二元熔断的误跳闸率，下面用二项分布算一下。

设下游 `10` 个分片中有 `2` 个故障，真实平均错误率 $`p = 20\%`$，其余 `80%` 请求完全健康；客户端跳闸阈值设为 $`\theta = 50\%`$。窗口大小为 $`n`$ 的单个客户端误跳闸概率，以及 $`M`$ 个独立客户端至少跳闸 `1` 台的概率分别为：

$$P_{\text{trip}}(n, p) = \sum_{k = \lceil \theta n \rceil}^{n} \binom{n}{k} p^k (1 - p)^{n - k}, \qquad P_{\ge 1}(M, n, p) = 1 - \big(1 - P_{\text{trip}}(n, p)\big)^M$$

固定总流量 `1,000 req/s` 与 `1 s` 观测周期，对比两种客户端规模（`calc/08.py` 第 2 节）：

- **`10` 个客户端（单机 `100 req/s`，窗口 $`n = 100`$）**：在真实错误率 `10%`、`20%`、`25%` 下，至少 `1` 台误跳闸的概率均接近 `0.0%`；即便真实错误率升至 `30%`，集群误跳闸概率也仅 `0.02%`。
- **`100` 个客户端（单机 `10 req/s`，为维持 `1 s` 响应将窗口缩至 $`n = 10`$）**：真实错误率仅 `10%` 时，每轮已有 `15.1%` 概率至少误跳闸 `1` 台；真实错误率 `20%` 时，单客户端误跳闸率 `3.28%`，`100` 台至少跳闸 `1` 台的概率高达 `96.4%`；真实错误率 `25%` 或 `30%` 时，集群每轮误跳闸概率均超过 `99.9%`（`25%` 时为 `99.97%`），按一位小数取整显示为 `100.0%`。

![拆成 100 个小窗口后，20% 错误率下有 96.4% 概率误跳闸](assets/08-circuit-breaker-outlier/fig-03.svg)

换用 Google SRE Book 第 21 章的客户端自适应节流公式[[9]](https://sre.google/sre-book/handling-overload/)：

$$P_{\text{drop}} = \max\!\left(0,\; \frac{\text{requests} - K \cdot \text{accepts}}{\text{requests} + 1}\right)$$

取 $`K = 2`$ 时，只要下游真实成功率不低于 `50%`（如 `80%` 成功率），拒绝概率保持 `0%`；成功率跌至 `30%` 时，拒绝概率按比例平滑升至 `39.6%`，不会把剩余健康分片一刀切断。

## 第 2 章 · 被动异常摘除（Outlier Detection）：单机隔离、离群失明区与线性退避

Envoy 与 gRPC xDS（gRFC A50）在单个上游端点粒度执行被动异常摘除，通过真实业务调用结果隔离坏实例[[7]](https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/outlier)[[13]](https://github.com/grpc/proposal/blob/master/A50-xds-outlier-detection.md)。Envoy 的检测算子分为行内即时触发与周期扫描（默认 `interval = 10 s`）两类；gRPC 按 A50 只实现成功率与失败率两种周期扫描算子，不支持下文的连续 `5xx` 与连续网关失败检测[[13]](https://github.com/grpc/proposal/blob/master/A50-xds-outlier-detection.md)。

### 2.1 行内连续失败检测与本地起源错误拆分

每当某主机返回错误，连续计数器加 `1`；穿插任意 `1` 次成功即归零；触及阈值当次立即摘除。Envoy `outlier_detection.proto` 有三项关键默认配置[[11]](https://www.envoyproxy.io/docs/envoy/latest/api-v3/config/cluster/v3/outlier_detection.proto)：

- **`consecutive_5xx`**：默认阈值 `5`，`enforcing_consecutive_5xx = 100%`（默认生效）。
- **`consecutive_gateway_failure`**（`502`/`503`/`504`，默认非拆分模式下还计入超时、连接重置等本地起源错误）：默认阈值 `5`，但 `enforcing_consecutive_gateway_failure = 0%`（默认只统计不执行）。
- **`split_external_local_origin_errors`**：默认 `false`，即连接超时、TCP Reset 等本地传输错误全部混入 `consecutive_5xx`；设为 `true` 后拆出独立的 `consecutive_local_origin_failure`（默认阈值 `5`，`enforcing = 100%`），纯 TCP 或非 HTTP 协议集群依赖本地起源错误识别断连[[7]](https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/outlier)[[11]](https://www.envoyproxy.io/docs/envoy/latest/api-v3/config/cluster/v3/outlier_detection.proto)。

由吸收马尔可夫链可得，单机报错率为 $`p`$ 时凑齐连续 $`C`$ 次错误的期望请求数为 $`E[N] = (1 - p^C) / [p^C(1 - p)]`$（`calc/08.py` 第 4 节）。对 `100%` 必现报错的死机，`5` 个请求即可摘除；但对报错率 `50%` 的半坏实例，平均需放过 `62` 个请求才凑够五连败；报错率 `20%` 时平均需 `3,905` 个请求。部分退化节点需要靠周期百分比统计捕捉。

### 2.2 成功率标准差离群检测与 `21.69%` 共性退化失明边界

在每个 `10 s` 扫描周期末，Envoy 对集群主机数不少于 `success_rate_minimum_hosts = 5` 且周期请求量不少于 `success_rate_request_volume = 100` 的端点计算成功率离群阈值，默认 `success_rate_stdev_factor = 1900`（即 $`k_{\sigma} = 1.9`$），`enforcing_success_rate = 100%`[[11]](https://www.envoyproxy.io/docs/envoy/latest/api-v3/config/cluster/v3/outlier_detection.proto)。查阅 Envoy 源码 `outlier_detection_impl.cc` 可知，其标准差采用除以主机数 $`N`$ 的总体标准差[[12]](https://github.com/envoyproxy/envoy/blob/master/source/common/upstream/outlier_detection_impl.cc)：

$$\mu = \frac{1}{N}\sum_{i=1}^{N} s_i, \qquad \sigma = \sqrt{\frac{1}{N}\sum_{i=1}^{N}(s_i - \mu)^2}, \qquad T_{\text{sr}} = \mu - k_{\sigma}\sigma$$

设 $`N`$ 台主机中有 $`m`$ 台同步退化至成功率 $`s_{\text{bad}}`$，其余 $`N-m`$ 台保持 $`s_{\text{good}}`$，记退化占比 $`f = m / N`$。化简后，退化主机的离群 $`z`$ 值与具体成功率高低无关，仅由占比 $`f`$ 决定（`calc/08.py` 第 5 节）：

$$z = \frac{\mu - s_{\text{bad}}}{\sigma} = \sqrt{\frac{1 - f}{f}} = \sqrt{\frac{N - m}{m}}, \qquad z > k_{\sigma} \iff f < \frac{1}{1 + k_{\sigma}^2}$$

代入默认 $`k_{\sigma} = 1.9`$，得临界占比 $`1 / (1 + 1.9^2) \approx 21.69\%`$。一旦共宿主机故障、坏批次金丝雀或单可用区抖动使同步退化实例达到或超过 `21.69%`，坏机器自身就会撑宽总体标准差，令 `1.9` 倍标准差检测彻底失明。

![同步退化实例超过 21.69% 时，1.9 倍标准差离群检测失明](assets/08-circuit-breaker-outlier/fig-04.svg)

图 `04` 验证了正常实例 `100%`、退化实例 `50%` 下的精确数值：`5` 台坏 `1` 台（`20%`）时，均值 `90.0%`、标准差 `20.00%`、阈值 `52.00%`（$`z = 2.00`$），坏机因 `50% < 52.00%` 被摘除[[12]](https://github.com/envoyproxy/envoy/blob/master/source/common/upstream/outlier_detection_impl.cc)；`5` 台坏 `2` 台（`40%`）时，均值 `80.0%`、标准差 `24.49%`、阈值跌至 `33.46%`（$`z = 1.22`$），全部漏检；同理 `10` 台坏 `1` 台（均值 `95.0%`、标准差 `15.00%`、阈值 `66.50%`、$`z = 3.00`$）与坏 `2` 台（阈值 `52.00%`、$`z = 2.00`$）均可摘除，坏 `3` 台（`30% > 21.69%`）时均值 `85.0%`、标准差 `22.91%`、阈值 `41.47%`（$`z = 1.53`$），`3` 台均漏检。

为此需搭配绝对阈值的固定失败率算子：`failure_percentage_threshold` 默认 `85%`（`minimum_hosts = 5`、`request_volume = 50`）。注意 Envoy 默认 `enforcing_failure_percentage = 0`（需显式改为 `100`），gRPC 自身 `outlier_detection` LB 策略里 `failure_percentage_ejection.enforcement_percentage` 默认为 `100`，但经 xDS 下发时，`enforcing_failure_percentage` 未设或为 `0` 会让 gRPC 不启用失败率算子，与 Envoy 默认行为一致[[11]](https://www.envoyproxy.io/docs/envoy/latest/api-v3/config/cluster/v3/outlier_detection.proto)[[13]](https://github.com/grpc/proposal/blob/master/A50-xds-outlier-detection.md)。

### 2.3 摘除时长线性退避、惩罚衰减与主动健康检查覆写

每次端点被摘除时，其惩罚乘数 $`k`$ 加 `1`，单次摘除时长按线性退避封顶并叠加抖动[[7]](https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/outlier)[[11]](https://www.envoyproxy.io/docs/envoy/latest/api-v3/config/cluster/v3/outlier_detection.proto)：

$$T_{\text{eject}}(k) = \min\!\big(k \cdot T_{\text{base}},\; \max(T_{\text{base}}, T_{\text{max}})\big) + \text{Uniform}(0, T_{\text{jitter}})$$

按默认 `base_ejection_time = 30 s`、`max_ejection_time = 300 s`、`max_ejection_time_jitter = 0 s` 计算（`calc/08.py` 第 6 节），连续第 `1` 至 `12` 次被摘时长依次为 `30, 60, 90, 120, 150, 180, 210, 240, 270, 300, 300, 300` 秒，第 `10` 次封顶。主机恢复未摘除状态后，每过一个健康 `interval`（`10 s`）乘数 $`k`$ 减 `1`，从封顶值完全清零需 $`(300 / 30) \times 10\text{ s} = 100\text{ s}`$。多代理同时摘除同一坏机时，配置 `5 s–10 s` 抖动可避免到期同秒放回。

![连续摘除按 30 秒线性退避，第 10 次触及 300 秒封顶](assets/08-circuit-breaker-outlier/fig-05.svg)

还需警惕主动与被动健康检查的冲突：`successful_active_health_check_uneject_host` 默认为 `true`[[11]](https://www.envoyproxy.io/docs/envoy/latest/api-v3/config/cluster/v3/outlier_detection.proto)。若集群配有浅层 `/ping` 主动探针，刚因业务报 `500` 被罚下 `300 s` 的节点，只要 `/ping` 返回一次 `200` 就会被立刻捞回池中并清空计数，导致退避失效。浅层探针场景下应将其显式设为 `false`。

## 第 3 章 · 摘除上限、恐慌阈值与负载均衡联动：分母收缩引发的正反馈

单点隔离一旦遇上全局高负载或共性退化，就会通过缩小路由分母把剩余节点推过排队拐点[[14]](https://sre.google/sre-book/addressing-cascading-failures/)。

### 3.1 存活实例负载放大 $`1/(1-e)`$ 与最大安全摘除上限

设集群无摘除时的基线利用率为 $`\rho_0 \in (0, 1)`$。摘除比例 $`e`$ 的节点后，若外部流量不变，存活健康实例利用率为：

$$\rho(e) = \frac{\rho_0}{1 - e}, \qquad e_{\text{safe}} = 1 - \frac{\rho_0}{\rho_{\text{crit}}} \le 1 - \rho_0$$

一旦 $`\rho(e)`$ 越过饱和拐点 $`\rho_{\text{crit}}`$（理论极限 `100%`，尾延迟安全线约 `85%`，见 [CTL-02](./02-queueing-for-controllers.md)），存活节点排队超时，触发更多被动摘除，形成正反馈雪崩[[14]](https://sre.google/sre-book/addressing-cascading-failures/)。按 `calc/08.py` 第 7 节复算：基线 $`\rho_0 = 60.0\%`$ 时，理论极限摘除比例为 `40.0%`（按 `85%` 安全线算仅 `29.4%`）；基线 `75.0%` 时摘除 `25.0%` 即满载；基线 `85.0%` 时摘除 `20%` 已达 `106.3%`。Envoy 默认 `max_ejection_percent = 10%` 正是限制负载转移倍数的护栏（Envoy 按「(已摘除数 + 1) / 主机数 ≤ 上限」判断，小于 `10` 台的小集群摘第 `1` 台即超过 `10%`，一台也摘不掉，需配 `always_eject_one_host = true`）[[11]](https://www.envoyproxy.io/docs/envoy/latest/api-v3/config/cluster/v3/outlier_detection.proto)。

### 3.2 恐慌阈值（Panic Threshold / Fail-Open）的分段跳变

把 `max_ejection_percent` 盲目调到 `80%–100%` 会撞上负载均衡的第二道开关。Envoy `CommonLbConfig.healthy_panic_threshold` 默认 `50%`[[15]](https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/load_balancing/panic_threshold)[[16]](https://www.envoyproxy.io/docs/envoy/latest/api-v3/config/cluster/v3/cluster.proto)：当健康实例占比严格小于 `50%`（恰好剩 `50%` 时不触发，跌至 `45%` 即触发）时，Envoy 进入恐慌模式（记 `lb_healthy_panic`），忽略健康状态向全部主机均匀转发（除非设 `fail_traffic_on_panic = true` 改为直接拒流）。AWS ALB 目标组在健康目标跌破 `minimum_healthy_targets.count`（默认 `1`）或对应百分比（默认 `off`）时同样向全部目标转发（`fail open`）[[17]](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/target-group-health-checks.html)[[24]](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/load-balancer-target-groups.html)。

![摘除达 40% 压满存活节点，超过 50% 触发恐慌全量放行](assets/08-circuit-breaker-outlier/fig-06.svg)

图 `06` 给出了基线利用率 `60.0%`、恐慌阈值 `50%` 下的三段轨迹（`calc/08.py` 第 7 节）：

1. **`e` 为 `0%–30%`**：异常实例分流 `0.0%`，存活节点利用率从 `60.0%` 升至 `66.7%`（`10%`）、`75.0%`（`20%`）、`85.7%`（`30%`）。
2. **`e` 为 `40%–50%`**：`40%` 处存活节点达 `100.0%` 满载；`50%` 处尚未严格低于 `50%` 阈值，存活节点硬扛 `120.0%` 超载并加速超时摘除。
3. **`e > 50%`（`55%, 60%, 75%, 90%`）**：`55%` 摘除使可用率跌至 `45% < 50%`，恐慌模式合闸，存活节点负载跌回 `60.0%`，但 `55.0%`、`60.0%`、`75.0%`、`90.0%` 的请求直接落入已知坏节点；待部分节点退避期满使可用率回升过 `50%`，流量又瞬间压回好节点，在 `50%` 边界反复锯齿振荡。

工程上应令 `max_ejection_percent` 严格小于 $`100\% - \text{healthy\_panic\_threshold}`$ 且不超过 $`(1 - \rho_0 / 0.85) \times 100\%`$；超出此范围的大面积故障应交由上游弃载（[CTL-06](./06-load-shedding.md)）处置。

### 3.3 优先级溢出、同区路由偏斜与负载均衡算法协同

多可用区场景下，Envoy 按过载因子 `overprovisioning_factor = 140`（$`\gamma = 1.4`$）计算同区 $`P = 0`$ 向跨区 $`P = 1`$ 的溢出比例[[18]](https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/load_balancing/priority)：同区有效得分为 $`S_0 = \min(100\%, 1.4 \cdot h_0)`$，故同区健康度 $`h_0 \ge 71.4\%`$ 时 `100%` 流量留在本区（`h_0 = 72%` 留 `100%`，`h_0 = 71%` 留 `99%`、溢出 `1%`）；且只要各级得分之和 $`H_{\text{total}} = 100\%`$，即使 `h_0` 跌至 `25%` 也不会触发本区恐慌，只会留 `35%` 给本区、溢出 `65%` 给远端[[15]](https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/load_balancing/panic_threshold)[[18]](https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/load_balancing/priority)。同级 Zone-Aware Routing 则要求上游集群主机数不少于 `min_cluster_size`（默认 `6`），且主被调两侧集群均未处于恐慌模式[[19]](https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/load_balancing/zone_aware)。

Istio 默认开启 `localityLbSetting`，但在未配 `OutlierDetection` 时并不生效；一旦在 `DestinationRule` 中添加 `outlierDetection`，同区优先路由即被激活[[20]](https://istio.io/latest/docs/tasks/traffic-management/locality-load-balancing/)。若三可用区各部署 `5` 个 Pod，而入口流量按 `70% / 20% / 10%` 偏斜，开启异常摘除会把 `70%` 流量锁在主区 `5` 个 Pod 上，单 Pod 负载跳升至全局均衡基线的 `2.1` 倍（`calc/08.py` 第 8 节）。此外，在慢节点尚未凑够摘除次数的空窗内，使用 Least Request / `least_outstanding_requests` 替代盲目轮询，可按在途请求数把新请求导离积压节点；但要把近期错误计入在途数，否则快速返回错误的坏节点反而会吸走流量[[21]](https://sre.google/sre-book/load-balancing-datacenter/)。

## 第 4 章 · 半开探测、慢启动盲区与恢复振荡：时间常数倒挂下的闭环死锁

很多持续数小时的线上故障并非卡在故障发生期，而是卡在根因恢复后的半开试探期。快时间常数（秒级）的二元熔断开关与慢时间常数（分钟级）的自动扩缩容耦合后，会锁死在稳定的极限环振荡里（见 [CTL-04](./04-oscillation-stability.md)）。

### 4.1 探测惊群与空载延迟假象：为什么探针全过，合闸即崩

半开恢复在多客户端与弹性后端下存在两重失真：

第一是同步探测惊群（Thundering Probe）。设全站抖动使上游 `200` 个客户端同秒进入 `OPEN`，均采用无抖动的 `waitDurationInOpenState = 60 s` 与 `permittedNumberOfCallsInHalfOpenState = 10`[[2]](https://resilience4j.readme.io/docs/circuitbreaker)。`60 s` 期满瞬间，`200` 个客户端在 `1 s` 内同步放出 `2,000 req/s` 探测洪峰直接打穿初愈下游；若叠加 `0–30 s` 均匀随机抖动，探测速率即降至 `66.7 req/s`（`calc/08.py` 第 9 节）。同时，部分退化期的合闸判据过松也会造成误合闸：Shopify 以 Semian 为例指出，下游错误率 `90%` 时若 `success_threshold = 1`，熔断器每轮有 `10%` 概率在不该合闸时合闸，在打开与闭合之间频繁翻转；调到 `3` 可把这一概率降到 `0.1%`[[10]](https://shopify.engineering/circuit-breaker-misconfigured)。

第二是空载延迟假象。半开期极少量探针测得的是利用率 $`\rho \to 0`$ 时的空载服务时间 $`S_0`$，而合闸瞬间面对的是全量流量下的排队系统 $`W = S_0 / (1 - \rho)`$。用空载 $`S_0 = 2\text{ ms}`$ 无法观测合闸后 $`\rho > 1`$ 的容量缺口。

![半开轻载探针欺骗熔断器闭合，与自动缩容锁成振荡环](assets/08-circuit-breaker-outlier/fig-07.svg)

图 `07` 展示了 Zalando 2026 年公开事故中的五步互锁环[[22]](https://engineering.zalando.com/posts/2026/10/thundering-herd-of-circuit-breakers.html)：① 熔断打开挡住约 `95%` 请求，后端仅剩约 `5 req/s/Pod`；② 基于 CPU 的 HPA 看到空闲，将后端缩至最小值 `3` 个 Pod；③ 半开少量探针在空载下服务端仅耗时 `2 ms` 通过，触发全量闭合；④ 闭合瞬间单 Pod 承受 `10` 倍流量，服务端处理耗时虽仍为 `3 ms`，但排队逾 `100 ms`，请求纷纷超时；⑤ 熔断器在 `3 s` 内再次跳开，这 `3 s` 尖峰在按分钟级窗口平均的 CPU 里只是一个小波动，HPA 停在 `3` 个 Pod，循环反复。

### 4.2 被动摘除到期恢复为什么不触发 Envoy 慢启动（Slow Start）

主机级摘除归队时若遇冷缓存或空连接池，同样需要渐进加权。Envoy `SlowStartConfig` 在窗口 $`W_{\text{slow}}`$ 内按幂函数爬升主机权重[[16]](https://www.envoyproxy.io/docs/envoy/latest/api-v3/config/cluster/v3/cluster.proto)[[23]](https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/load_balancing/slow_start)：

$$w_{\text{eff}}(t) = w \cdot \max\!\left(w_{\min},\; \left(\frac{t}{W_{\text{slow}}}\right)^{1/\alpha}\right)$$

默认 $`w_{\min} = 10\%`$、$`\alpha = 1.0`$（线性爬坡；$`\alpha > 1`$ 前快后慢，$`\alpha < 1`$ 前慢后快）。`10` 台集群配 `60 s` 窗口时，归队节点在 `0–6 s` 仅分担 `1.10%` 流量，`30 s` 分担 `5.26%`，`60 s` 回到 `10.00%`（`calc/08.py` 第 9 节）。AWS ALB 目标组亦支持 `slow_start.duration_seconds`（默认 `0 s`，可配 `30–900 s`）[[24]](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/load-balancer-target-groups.html)；AWS 的目标组属性说明另写明，慢启动不能与 `least_outstanding_requests` 路由算法同时使用（见 [Edit target group attributes](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/edit-target-group-attributes.html)）。

关键盲区在于：Envoy 官方文档列出的 `slow_start` 进入条件只有两种：未配主动健康检查时端点刚加入集群，或配了主动健康检查时端点经主动检查从 `unhealthy` 转为 `healthy`；被动异常摘除到期恢复不在其中，因此主机到期后直接按原权重接流，不经过慢启动爬坡[[23]](https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/load_balancing/slow_start)。

### 4.3 闭环离散时间仿真：破除熔断与 HPA 互锁

`calc/08.py` 第 9 节对上述互锁做了 `360 s`（`6.0 min`，每 `30 s` 一档共 `12` 点）闭环仿真（示意参数：外部需求 `300 req/s`，单副本容量 `50 req/s`，初始 `3` 副本，熔断冷却 `30 s`，过载（发送量超过总容量）持续 `3 s` 重开，HPA `60 s` CPU 窗口、目标 `70%`、每 `15 s` 同步一次、扩容就绪 `15 s`）：

![放量速率慢于扩缩窗口或预先保底，才能跳出半开振荡](assets/08-circuit-breaker-outlier/fig-08.svg)

- **二元闭合 + `3` 副本底线**：`6` 分钟内反复重开 `10` 次，最高 `60 s` 平均 CPU 仅 `10.1%`，副本锁死在 `3` 个，每 `30 s` 统计块好吞吐在 `0.0` 与 `0.2 req/s` 间摆动，全程均值仅 `0.1 req/s`。
- **客户端慢速放量（斜率 `0.65 req/s²`）**：闭合后从安全水位按 `0.65 req/s²` 渐进爬坡，把负载托在扩容线之上而不触发秒级重开，撑过 `60 s` 窗口驱动 HPA 扩至 `7` 副本；全过程仅短暂重开 `1` 次，好吞吐沿 `111.1, 133.9, 49.0, 59.1, 125.5, 145.0, 164.5, 184.0, 203.5, 223.0, 242.5 req/s` 持续恢复。
- **预置保底 `8` 副本（或按上游请求率扩缩）**：第 `32 s` 首次闭合后利用率稳定在 `75.0%`，重开 `0` 次，好吞吐在 `290.2 req/s` 后稳居 `300.0 req/s`。

结论很明确：快关断器的恢复放量时间常数需要慢于下游扩容总滞后，或直接让扩缩控制器读取熔断器拦截前的真实需求。

## 第 5 章 · 典型故障与公开事故：熔断惊群、健康检查雪崩与粘滞失衡

### 5.1 【公开事故】Zalando（2026-10-08 披露）：半开探测与 HPA 缩容互锁数小时

2026 年 10 月，Zalando 披露了一起客户端熔断器与 Kubernetes HPA 互锁导致约 `95%` 流量持续数小时被拒的事故[[22]](https://engineering.zalando.com/posts/2026/10/thundering-herd-of-circuit-breakers.html)。早高峰批处理叠加自然流量引发短暂超时打开客户端熔断器后，下游流量掉到约 `5 req/s/Pod`，CPU HPA 将副本缩至最小值 `3` 个 Pod。每到半开期，少量探针在空载下跑出客户端 `15 ms`、反向代理 `10 ms`、服务端 `2 ms` 的低延迟令熔断器合闸；合闸瞬间单 Pod 流量跃升 `10` 倍，服务端纯执行虽仍为 `3 ms`，但队列等待超过 `100 ms` 且服务端继续处理已超时作废的请求，约 `3 s` 内熔断器重开；按分钟级窗口平均的 CPU 抓不到这种秒级尖峰，服务一直停在 `3` 个 Pod、循环反复。第一次发生时团队强行合闸，流量涌回后 Pod 迅速扩容，扩容期间出现短暂错误尖峰后趋于稳定；几周后再次发生，团队先手动扩容，准备强行合闸时发现熔断器已自行闭合。复盘列出的改进方向是按队列深度或并发而非 CPU 扩缩、加长或加重半开探测窗口、合闸前预扩容、在服务边界做背压或弃载，以及传播取消信号让服务端停止处理客户端已超时的请求，原文未说明这些改进是否已落地[[22]](https://engineering.zalando.com/posts/2026/10/thundering-herd-of-circuit-breakers.html)。

### 5.2 【公开事故】HubSpot 2024-08-27：健康检查阻塞引发 `11` 倍连接冲击

2024 年 8 月 27 日，HubSpot 因内部 Kubernetes 负载均衡器误摘除引发级联拥塞[[25]](https://hubspot.engineering/blog/hubspot-incident-aug27/)。

![HubSpot 2024-08-27：健康检查阻塞引发 11 倍连接冲击](assets/08-circuit-breaker-outlier/fig-09.svg)

`14:08 UTC` 常规配置更新拖慢了部分负载均衡实例的健康检查响应；`14:18 UTC` 自动检测将这批实例标为不健康并批量摘除；`14:19 UTC` 存活实例瞬间承受平时峰值 `11` 倍的连接洪峰（从数十万升至数百万连接）陷入拥塞，`14:20 UTC` 起外部报错；`14:23 UTC` 幸存节点防内存耗尽的连接上限开始拒连；`14:59` 启动扩容，`15:04 UTC` 新实例上线分流，`15:16 UTC` 完全恢复（从 `14:08 UTC` 起共 `68` 分钟，客户显性受损 `56` 分钟）[[25]](https://hubspot.engineering/blog/hubspot-incident-aug27/)。事后团队调整配置避免健康检查误超时，扩大了负载均衡器容量，并新增当前连接数占最大允许连接数比例的监控指标；让配置更新期间健康检查优先运行的健康检查系统重设计、按流量自动扩缩容，在复盘发布时仍在进行中[[25]](https://hubspot.engineering/blog/hubspot-incident-aug27/)。

### 5.3 【公开事故】Miro 2023–2024：拉长健康检查超时揭开的粘滞会话偏斜

Miro 在单区域最多 `150` 台实例的 API 集群上曾遭遇 AWS ALB `4 s` 健康检查超时引发的级联摘除，而集群平均 CPU 很低[[26]](https://miro.com/articles/engineering/a-sticky-post-mortem/)。团队把健康检查超时拉长到 `59 s` 后止住了摘除，当天却因请求超时与线程池耗尽被迫全量冷重启，此后连续 `6` 周每天午后仍有单机 CPU 冲上 `100%` 崩溃。2024 年 1 月 3 日把各实例 CPU 单独画在一张图上后发现，存活越久的实例 CPU 越高，部分实例承载的用户数达到其他实例的 `2–3` 倍：ALB `10 min` 持续时间粘滞 Cookie 被浏览器后台持续请求不断续期，只要标签页开着、实例不下线，长时间在线的用户就一直钉在同一台老实例上（粘滞可持续数小时甚至数天）；此前 `4 s` 超时摘除意外充当了打断粘滞、重平衡负载的泄压阀，改成 `59 s` 等于焊死了泄压阀。最终通过恢复 `4 s` 超时、将粘滞时长从 `10 min` 降至 `1 min` 再至 `10 s`、改 `round_robin` 为 `least_outstanding_requests`，并引入 CPU 负载与请求队列两项饱和度健康检查，负载分布明显收紧，但原文也写明部署期间仍不完美[[26]](https://miro.com/articles/engineering/a-sticky-post-mortem/)。

### 5.4 【示意】网格同区路由、异常摘除与无预算重试的叠加推演

以下为按机制构造的示意场景，数字为算例。

三可用区各部署 `5` 个 Pod（共 `15` 个，单机容量 `150 req/s`，总额 `2,250 req/s`），总流量 `1,200 req/s`（平均利用率 `53.3%`），但某批处理集中在 `AZ-a` 使入口呈 `720 / 300 / 180 req/s` 偏斜。在 Istio `DestinationRule` 新增 `outlierDetection` 后，同区优先路由被隐式激活[[20]](https://istio.io/latest/docs/tasks/traffic-management/locality-load-balancing/)，`AZ-a` 单机负载从 `80 req/s` 跳至 `144 req/s`（利用率 `96.0%`）。`1` 台 Pod 因 GC 超时被摘后，`AZ-a` 剩 `4` 台（健康度 `80% >= 71.4%`[[18]](https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/load_balancing/priority)），流量仍锁在本区使单机升至 `180 req/s`（`120%`），叠加无预算重试再摘 `1` 台（本例假设 `maxEjectionPercent` 已被调高；按 Istio 默认 `10%`，`15` 台里第二次摘除时 $`(1+1)/15 = 13.3\%`$ 超限，摘不下去）、`AZ-a` 健康度跌到 `60% < 71.4%` 后即触发跨区溢出（本区仍留 `84%` 流量）；`30 s` 后首台被摘节点无慢启动直接满权重回池[[23]](https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/load_balancing/slow_start)，再次被打穿，形成 `30 s` 周期的跨区振荡。关闭非对称流量下的同区锁死、将摘除上限压回 `30%` 并配齐 `20%` 重试预算即可阻断。

## 第 6 章 · Runbook：熔断跳闸、节点批量摘除与恢复振荡排障检查表

线上出现大面积快速失败（`CallNotPermittedException`、`UO`、`503`）或健康节点数剧烈波动时，按顺序核查：

- [ ] **1. 区分触发的是哪一类机制**：查 Envoy `upstream_rq_pending_overflow`（并发舱壁满）、`outlier_detection.ejections_active`（单机摘除）还是客户端状态机 `OPEN`。全集群变慢调并发限流与重试预算，不靠调低状态机阈值一刀切。
- [ ] **2. 核查是否已跌入恐慌模式（Panic Mode）**：查 Envoy `lb_healthy_panic` 是否增长、健康占比是否严格低于 `50%`[[15]](https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/load_balancing/panic_threshold)，或 ALB 是否触发 `fail open`[[17]](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/target-group-health-checks.html)。若已触发，优先排查共性变更并在入口弃载。
- [ ] **3. 核算存活负载放大余量 $`1/(1-e)`$**：执行 `python3 -c 'rho0=0.60; e=0.25; print(round(rho0/(1-e)*100,1), round((1-rho0/0.85)*100,1))'`。配置满足 `max_ejection_percent` 小于 $`100\% - \text{healthy\_panic\_threshold}`$ 且不超过 $`(1 - \rho_0/0.85)\times 100\%`$；少于 `10` 台实例开启 `always_eject_one_host: true`[[11]](https://www.envoyproxy.io/docs/envoy/latest/api-v3/config/cluster/v3/outlier_detection.proto)。
- [ ] **4. 解除半开探测与 HPA 缩容互锁**：若客户端拦截 `80%–95%` 流量且周期重开，而后端停在 `minReplicas` 且 CPU 极低[[22]](https://engineering.zalando.com/posts/2026/10/thundering-herd-of-circuit-breakers.html)，先手动将后端副本扩至高峰水位，待 Ready 后再让半开自然闭合。
- [ ] **5. 打散多客户端探测惊群与归队同步**：客户端副本数 $`M \ge 50`$ 时，为 `waitDurationInOpenState` 增加 `±20%–50%` 随机抖动，并将 Envoy 默认 `0s` 的 `max_ejection_time_jitter` 设为 `5s–10s`[[11]](https://www.envoyproxy.io/docs/envoy/latest/api-v3/config/cluster/v3/outlier_detection.proto)。
- [ ] **6. 消除小窗口二项分布误跳闸**：核查单客户端窗口样本数，将 `minimumNumberOfCalls` 调至 `50–100` 以上；低频或分片服务改用客户端自适应节流替代二元状态机[[8]](https://brooker.co.za/blog/2022/02/16/circuit-breakers.html)[[9]](https://sre.google/sre-book/handling-overload/)。
- [ ] **7. 防止 `HALF_OPEN` 无限期卡死**：确认下游调用配齐底层 socket 超时，并将 Resilience4j 默认 `0` 的 `maxWaitDurationInHalfOpenState` 设为有限值（如 `30s`）[[2]](https://resilience4j.readme.io/docs/circuitbreaker)。
- [ ] **8. 补齐 `21.69%` 共性退化兜底算子**：多台实例同时报错 `50%+` 却不被摘除时，启用 `failure_percentage_threshold: 85` 并将 Envoy 默认 `0` 的 `enforcing_failure_percentage` 显式设为 `100`[[11]](https://www.envoyproxy.io/docs/envoy/latest/api-v3/config/cluster/v3/outlier_detection.proto)[[12]](https://github.com/envoyproxy/envoy/blob/master/source/common/upstream/outlier_detection_impl.cc)。
- [ ] **9. 核对本地起源错误拆分开关**：对 TCP 或超时挂死场景检查 `split_external_local_origin_errors`，设为 `true` 时确保 `enforcing_consecutive_local_origin_failure` 处于启用状态[[11]](https://www.envoyproxy.io/docs/envoy/latest/api-v3/config/cluster/v3/outlier_detection.proto)。
- [ ] **10. 阻止浅层主动探针提前捞回坏节点**：若配置了浅层 `/ping` 主动健康检查，将默认 `true` 的 `successful_active_health_check_uneject_host` 设为 `false`[[11]](https://www.envoyproxy.io/docs/envoy/latest/api-v3/config/cluster/v3/outlier_detection.proto)。
- [ ] **11. 检查归队慢启动与网格同区偏斜**：记住被动摘除到期不触发 Envoy `SlowStartConfig`[[23]](https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/load_balancing/slow_start)；在 Istio 开启 `outlierDetection` 前核查跨可用区流量是否均衡，偏斜时调整 `localityLbSetting`[[20]](https://istio.io/latest/docs/tasks/traffic-management/locality-load-balancing/)。
- [ ] **12. 监控单机最忙分位数与连接水位**：面板同时看最忙单实例与中位数比值，隔离更新期间健康检查优先级，用 `least_outstanding_requests` 和短粘滞窗口替代拉长健康检查超时[[25]](https://hubspot.engineering/blog/hubspot-incident-aug27/)[[26]](https://miro.com/articles/engineering/a-sticky-post-mortem/)。

## 延伸阅读

- 📎 [CTL-01｜控制论底座｜反馈回路解剖：传感、控制器与执行器，时延、增益、死区与迟滞](./01-feedback-loop-anatomy.md)：开关控制器的死区、迟滞与窗口滞后定义。
- 📎 [CTL-02｜控制论底座｜排队论给控制器的约束：利特尔定律、利用率拐点、尾延迟放大与滞后信号](./02-queueing-for-controllers.md)：摘除节点推高利用率越过拐点后的排队延迟放大。
- 📎 [CTL-03｜控制论底座｜亚稳态故障：触发与维持效应、迟滞环、重试放大与恢复所需的降载深度](./03-metastable-failures.md)：超时作废工作与冷缓存回源如何锁住故障态。
- 📎 [CTL-04｜控制论底座｜控制器振荡与稳定性：采样周期、PID 与积分饱和、抖动抑制与多控制器互扰](./04-oscillation-stability.md)：快开关与慢扩缩时间常数冲突的稳定性分析。
- 📎 [CTL-05｜过载与准入｜自适应并发限制：AIMD、Vegas、Gradient 算法、最小 RTT 估计与并发上限漂移](./05-adaptive-concurrency.md)：用连续并发控制替代二元状态机熔断。
- 📎 [CTL-06｜过载与准入｜弃载：自适应 LIFO 与 CoDel、优先级与按成本弃载、弃载点选在哪一层](./06-load-shedding.md)：大面积故障超越安全摘除上限时的主动弃载。
- 📎 [CTL-07｜过载与准入｜重试预算与截止时间传播：重试放大算术、客户端自适应限流与 deadline 透传](./07-retry-budget-deadline.md)：自适应节流、重试预算与超时取消信号透传。
- 📎 [CTL-09｜伸缩与编排｜自动扩缩控制环：HPA 算法与稳定窗口、KEDA 事件驱动、节点扩缩时延与冷启动](./09-autoscaling-loops.md)：HPA 稳定窗口与外部指标源选择。
- 📎 [CTL-20｜算力与流量护栏｜全局切流作为控制器：切流速率、缓存冷启动、惊群与切回的迟滞](./20-global-traffic-shift-control.md)：跨区溢出与切回时的斜率控制。
- 📎 [SRE-15｜韧性｜依赖治理：超时、重试预算、熔断、降级与亚稳态故障](https://zyaochen.github.io/sre-runbook/15-dependency-governance/)：强弱依赖分级与业务降级兜底设计。
- 📎 [NET-16｜现代接入｜API 网关与服务网格数据面：Envoy 线程模型、xDS 下发、连接池与重试熔断](https://zyaochen.github.io/sre-network/16-gateway-service-mesh/)：Envoy 连接池、xDS 下发与统计指标详解。
- 📎 [DATA-04｜存储引擎｜连接池、执行计划与雪崩保护：Little 定律算池容量、统计失真、计划跳变与 SQL 熔断](https://zyaochen.github.io/sre-data/04-pool-slowquery-overload/)：数据库连接池舱壁与按 SQL 细粒度熔断。

## 参考文献

[1] Martin Fowler. CircuitBreaker. martinfowler.com (2014) [https://martinfowler.com/bliki/CircuitBreaker.html](https://martinfowler.com/bliki/CircuitBreaker.html)

[2] Resilience4j Contributors. CircuitBreaker Documentation (2026) [https://resilience4j.readme.io/docs/circuitbreaker](https://resilience4j.readme.io/docs/circuitbreaker)

[3] Netflix. Hystrix Wiki: Configuration (2018) [https://github.com/Netflix/Hystrix/wiki/Configuration](https://github.com/Netflix/Hystrix/wiki/Configuration)

[4] Netflix. Hystrix Wiki: How it Works (2018) [https://github.com/Netflix/Hystrix/wiki/How-it-Works](https://github.com/Netflix/Hystrix/wiki/How-it-Works)

[5] Envoy Project. Architecture Overview: Circuit Breaking (2026) [https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/circuit_breaking](https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/circuit_breaking)

[6] Envoy Project. API v3: config.cluster.v3.CircuitBreakers (2026) [https://www.envoyproxy.io/docs/envoy/latest/api-v3/config/cluster/v3/circuit_breaker.proto](https://www.envoyproxy.io/docs/envoy/latest/api-v3/config/cluster/v3/circuit_breaker.proto)

[7] Envoy Project. Architecture Overview: Outlier Detection (2026) [https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/outlier](https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/outlier)

[8] Marc Brooker. Will circuit breakers solve my problems? Marc's Blog (2022) [https://brooker.co.za/blog/2022/02/16/circuit-breakers.html](https://brooker.co.za/blog/2022/02/16/circuit-breakers.html)

[9] Google. Site Reliability Engineering, Chapter 21: Handling Overload (2016) [https://sre.google/sre-book/handling-overload/](https://sre.google/sre-book/handling-overload/)

[10] Damian Polan (Shopify Engineering). Your Circuit Breaker is Misconfigured (2020) [https://shopify.engineering/circuit-breaker-misconfigured](https://shopify.engineering/circuit-breaker-misconfigured)

[11] Envoy Project. API v3: config.cluster.v3.OutlierDetection (2026) [https://www.envoyproxy.io/docs/envoy/latest/api-v3/config/cluster/v3/outlier_detection.proto](https://www.envoyproxy.io/docs/envoy/latest/api-v3/config/cluster/v3/outlier_detection.proto)

[12] Envoy Project. outlier_detection_impl.cc: successRateEjectionThreshold (2026) [https://github.com/envoyproxy/envoy/blob/master/source/common/upstream/outlier_detection_impl.cc](https://github.com/envoyproxy/envoy/blob/master/source/common/upstream/outlier_detection_impl.cc)

[13] gRPC Authors. gRFC A50: xDS Outlier Detection Support (2022) [https://github.com/grpc/proposal/blob/master/A50-xds-outlier-detection.md](https://github.com/grpc/proposal/blob/master/A50-xds-outlier-detection.md)

[14] Google. Site Reliability Engineering, Chapter 22: Addressing Cascading Failures (2016) [https://sre.google/sre-book/addressing-cascading-failures/](https://sre.google/sre-book/addressing-cascading-failures/)

[15] Envoy Project. Architecture Overview: Panic Threshold (2026) [https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/load_balancing/panic_threshold](https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/load_balancing/panic_threshold)

[16] Envoy Project. API v3: config.cluster.v3.Cluster (2026) [https://www.envoyproxy.io/docs/envoy/latest/api-v3/config/cluster/v3/cluster.proto](https://www.envoyproxy.io/docs/envoy/latest/api-v3/config/cluster/v3/cluster.proto)

[17] AWS. Elastic Load Balancing: Health Checks for Target Groups (2026) [https://docs.aws.amazon.com/elasticloadbalancing/latest/application/target-group-health-checks.html](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/target-group-health-checks.html)

[18] Envoy Project. Architecture Overview: Priority Levels (2026) [https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/load_balancing/priority](https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/load_balancing/priority)

[19] Envoy Project. Architecture Overview: Zone Aware Routing (2026) [https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/load_balancing/zone_aware](https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/load_balancing/zone_aware)

[20] Istio Project. Locality Load Balancing (2026) [https://istio.io/latest/docs/tasks/traffic-management/locality-load-balancing/](https://istio.io/latest/docs/tasks/traffic-management/locality-load-balancing/)

[21] Google. Site Reliability Engineering, Chapter 20: Load Balancing in the Datacenter (2016) [https://sre.google/sre-book/load-balancing-datacenter/](https://sre.google/sre-book/load-balancing-datacenter/)

[22] Zalando Engineering. Thundering Herd of Circuit Breakers (2026-10-08) [https://engineering.zalando.com/posts/2026/10/thundering-herd-of-circuit-breakers.html](https://engineering.zalando.com/posts/2026/10/thundering-herd-of-circuit-breakers.html)

[23] Envoy Project. Architecture Overview: Slow Start Mode (2026) [https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/load_balancing/slow_start](https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/load_balancing/slow_start)

[24] AWS. Elastic Load Balancing: Target Groups Slow Start Duration (2026) [https://docs.aws.amazon.com/elasticloadbalancing/latest/application/load-balancer-target-groups.html](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/load-balancer-target-groups.html)

[25] HubSpot Engineering. HubSpot Incident Report: August 27, 2024 (2024-09) [https://hubspot.engineering/blog/hubspot-incident-aug27/](https://hubspot.engineering/blog/hubspot-incident-aug27/)

[26] Miro Engineering. A Sticky Post Mortem (2026-10-20) [https://miro.com/articles/engineering/a-sticky-post-mortem/](https://miro.com/articles/engineering/a-sticky-post-mortem/)

---

上一篇：[CTL-07｜过载与准入｜重试预算与截止时间传播：重试放大算术、客户端自适应限流与 deadline 透传](./07-retry-budget-deadline.md) · [目录](./README.md) · 下一篇：[CTL-09｜伸缩与编排｜自动扩缩控制环：HPA 算法与稳定窗口、KEDA 事件驱动、节点扩缩时延与冷启动](./09-autoscaling-loops.md)
