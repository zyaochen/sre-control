# CTL-22｜索引｜控制工程算术速查：七组公式、适用条件与复算脚本

> 前 20 篇正文用到的控制工程算式收成七组、29 个子命令，全部封装在 `tools/arith.py` 中，涵盖排队拐点、时延增益上限、重试放大、摘除负载、慢卡与检查点以及发布样本量。每条公式标明出处、成立前提、正文里使其失效的案例，以及可直接复跑的校验命令；概率型 Agent 控制环的 5 个专项模型（相位裕度塌陷、因果鲁棒 DCBF、ADT 迟滞切换、滑动窗口积分预算与共模耦合可用性）独立收在 `calc/23.py`（见 [CTL-23](./23-probabilistic-agent-simplex-control.md)）。

## 核心结论

- **排队把利用率变成非线性增益**：M/M/1 的 p99 恒为均值的 4.605 倍，服务时间 10 ms、利用率 90% 时 p99 是 460.5 ms[[1]](https://www.win.tue.nl/~iadan/queueing.pdf)；等待时间还取决于共用一个队列的服务台数，单服务台和 50 个服务台在同一利用率下差两个数量级以上。
- **时延定增益上限，平滑定信号年龄**：带 $`d`$ 拍时延的比例回路，增益上限是 $`2\sin\frac{\pi}{2(2d+1)}`$，2 拍时 0.618；RFC 6298 的 $`\alpha = 1/8`$ 平滑[[2]](https://www.rfc-editor.org/rfc/rfc6298)要 17.24 个样本才走完阶跃的 90%；HPA 的比值公式只在指标与副本数成反比时一步到位[[3]](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/)。
- **故障态的放大按最坏值评审**：三层各重试 3 次，底层全败时 64 倍[[4]](https://sre.google/sre-book/addressing-cascading-failures/)，每层 10% 预算压到 1.331 倍；gRPC 示例参数 `tokenRatio = 0.1` 在失败率超过 9.09% 后停掉重试[[5]](https://github.com/grpc/proposal/blob/master/A6-client-retries.md)。期望值算出的 2.000 倍只说明健康期为什么察觉不到。
- **二元动作的误动作率取决于每次判定看到的样本**：同样 20% 的真实错误率，100 个窗口为 10 的客户端每轮有 96.4% 的概率至少误跳闸一台；健康检查一半失败时，1/1 门槛每小时翻转 180 次，ALB 默认的 2/5 门槛加 30 s 间隔是 3.53 次[[6]](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/target-group-health-checks.html)。
- **发布判定先算样本**：错误率从 0.1% 翻倍到 0.2%，双侧 α = 0.05、功效 0.8 时每臂 23,511 个请求[[7]](https://www.itl.nist.gov/div898/handbook/prc/section3/prc33.htm)；异常载荷只命中 1% 的实例时，299 台金丝雀才有 95% 的把握看到它。

对应全书四个维度：信号与时延是利特尔定律、扇出、EWMA 和预测误差；增益与稳定是增益上限、HPA 比值和 CoDel；执行与爆炸半径是重试放大、摘除负载、同步训练慢卡放大与金丝雀覆盖；安全边界与回退是重试预算、限流、Daly 检查点周期、坏节点隔离重抽率、退避和选主余量。文中公开资料核对于 2026 年 12 月。

![七组 29 个子命令，每组回答一类控制器参数问题](assets/22-control-arithmetic/fig-01.svg)

| 章 | 公式组 | 子命令 | 回答的线上问题 | 对应正文篇 |
|---|---|---|---|---|
| 1 | 排队与信号 | `little` `mm1` `mmc` `fanout` | 在途多少、拐点在哪、扇出放大多少 | [CTL-02](./02-queueing-for-controllers.md)、[CTL-05](./05-adaptive-concurrency.md) |
| 2 | 回路增益与稳定 | `kmax` `ewma` `hpa` | 每步能动多大、信号多旧 | [CTL-01](./01-feedback-loop-anatomy.md)、[CTL-04](./04-oscillation-stability.md)、[CTL-09](./09-autoscaling-loops.md) |
| 3 | 过载、重试与弃载 | `retry` `tokens` `throttle` `codel` | 故障时负载放大几倍、何时停手 | [CTL-03](./03-metastable-failures.md)、[CTL-06](./06-load-shedding.md)、[CTL-07](./07-retry-budget-deadline.md) |
| 4 | 熔断、摘除与健康检查 | `falsetrip` `eject` `ejecttime` `flaps` | 误动作多频繁、摘除压给谁 | [CTL-01](./01-feedback-loop-anatomy.md)、[CTL-08](./08-circuit-breaker-outlier.md)、[CTL-20](./20-global-traffic-shift-control.md) |
| 5 | 容量缓冲、功率与算力 | `headroom` `forecast` `powercap` `straggler` `daly` `quarantine` | 常驻余量留多少、慢卡与检查点怎么算 | [CTL-10](./10-predictive-scaling-headroom.md)、[CTL-17](./17-power-capping-control.md)、[CTL-18](./18-gpu-power-thermal-throttling.md)、[CTL-19](./19-training-job-control.md) |
| 6 | 控制面与自动化 | `backoff` `bucket` `lease` | 恢复要等多久、旧主写入会不会越界 | [CTL-11](./11-k8s-control-plane-overload.md)、[CTL-12](./12-reconcile-automation-blast-radius.md) |
| 7 | 变更判定 | `catch` `samplesize` `sprt` `fwer` `flagger` | 多少样本才能下结论、误回滚多常见 | [CTL-13](./13-config-push-poison-pill.md)、[CTL-14](./14-progressive-delivery-controllers.md)、[CTL-15](./15-canary-sequential-testing.md) |

## 第 1 章 · 排队与信号：在途数先变，增益在拐点处突变

排队论回答两件事：负载变化最先出现在哪个信号上，同样一步动作在不同工作点效果差多少。

### 1.1 利特尔定律（`little`）

$$L = \lambda W$$

出处：Little 在定律 50 周年的回顾[[8]](https://people.cs.umass.edu/~emery/classes/cmpsci691st/readings/OS/Littles-Law-50-Years-Later.pdf)；正文见 [CTL-02](./02-queueing-for-controllers.md) 第 1.1–1.4 节。[CTL-05](./05-adaptive-concurrency.md) 第 1 章用它把 RPS 阈值换成并发上限。

适用条件：对一条样本路径在有限区间上精确成立，不要求到达平稳或泊松，与排队纪律无关。容易错的是口径：$`W`$ 是含长尾的算术均值，代入 p50 会低估在途数，例如 CTL-05 第 1.2 节的 Envoy issue 用 35 req/s × 20 ms 得出 0.7。定律本身在 Slack 2021-01-04 里没有失效，失效的是信号选择：网络丢包让时延上升，忙线程按 $`\lambda W`$ 上涨，CPU 利用率却下降，自动扩缩先做了一轮缩容（CTL-02 第 5.1 节）。

```text
$ python3 tools/arith.py little 200 0.05
L = 10
$ python3 tools/arith.py little 200 0.2
L = 40
$ python3 tools/arith.py little 1000 0.08
L = 80
```

$`\lambda`$ 用 req/s 时 $`W`$ 写秒。前两行是 CTL-02 第 1.2 节的示意：每实例 200 req/s，时延从 50 ms 升到 200 ms，忙线程从 10 个升到 40 个，越过 32 的线程池；第三行是第 1.3 节的目标换算，承载 1,000 req/s、平均时延 80 ms，并发上限 80。

### 1.2 M/M/1 平均时延与分位数（`mm1`）

$$R = \frac{S}{1-\rho}, \qquad t_q = -\ln(1-q)\cdot\frac{S}{1-\rho}$$

出处：Adan 与 Resing 的讲义推导了 M/M/1 逗留时间服从参数为 $`\mu(1-\rho)`$ 的指数分布[[1]](https://www.win.tue.nl/~iadan/queueing.pdf)；正文见 CTL-02 第 2.1–2.3 节。

适用条件：泊松到达、指数服务时间、单服务台、稳态（$`\rho < 1`$，脚本对 $`\rho \ge 1`$ 报错退出）。突发到达或长尾服务把拐点往左推：按 Kingman 近似，要求平均排队不超过一个服务时间时，$`c_a^2 + c_s^2 = 4`$ 的系统最高只能跑到 33.3%（CTL-02 第 2.5 节）。CTL-02 第 5.3 节示意了误用的后果：按平均时延做比例扩缩，时延比 5 被当成负载比，第一步扩到所需 36 个实例的 2.8 倍。

```text
$ python3 tools/arith.py mm1 0.5 10
mean sojourn = 20, p99 = 92.1 (same unit as S)
$ python3 tools/arith.py mm1 0.9 10
mean sojourn = 100, p99 = 460.5 (same unit as S)
$ python3 tools/arith.py mm1 0.95 10
mean sojourn = 200, p99 = 921 (same unit as S)
```

p99 恒为均值的 $`\ln 100 = 4.605`$ 倍。导数 $`S/(1-\rho)^2`$ 在 95% 处是 50% 处的 100 倍，被控对象的增益随工作点变化这么多（CTL-02 第 2.2 节）。

### 1.3 M/M/c 等待概率与平均等待（`mmc`）

$$\Pi_W = \text{ErlangC}(c,\, c\rho), \qquad E(W) = \frac{\Pi_W}{1-\rho}\cdot\frac{S}{c}$$

出处：同一份讲义的 Erlang C 公式与表 5.1、5.2[[1]](https://www.win.tue.nl/~iadan/queueing.pdf)；正文见 CTL-02 第 2.4 节与第 5.2 节。脚本用 Erlang B 递推求 $`\Pi_W`$，服务台多时也不会溢出。

适用条件：$`c`$ 个服务台共用一个 FIFO 队列。请求被随机分到各自排队的实例时，$`c`$ 是单实例内的 worker 数，与实例总数无关。Heroku 2011–2013 年的路由层正是这样退化的：路由节点各自维护每个应用的队列，节点越加越多，Bamboo 实际上变成了随机负载均衡，客户依据的排队指标也不再反映应用时延[[9]](https://www.heroku.com/blog/routing_performance_update/)（CTL-02 第 5.2 节）。

```text
$ python3 tools/arith.py mmc 1 0.8 100
P(wait) = 0.8000, E[W] = 400
$ python3 tools/arith.py mmc 4 0.8 100
P(wait) = 0.5964, E[W] = 74.55
$ python3 tools/arith.py mmc 50 0.8 100
P(wait) = 0.0870, E[W] = 0.8695
$ python3 tools/arith.py mmc 8 0.854 10
P(wait) = 0.5824, E[W] = 4.986
```

前三行是 CTL-02 第 5.2 节的示意参数（服务时间 100 ms、利用率 80%）：单线程随机路由 400 ms，每实例 4 个 worker 74.55 ms，50 个 worker 共用全局队列 0.8695 ms（约 0.87 ms）。第四行反查目标利用率：平均等待不超过服务时间的一半（5 ms）时，8 个服务台能跑到约 85.4%，单服务台只有 33.3%。

![同是 80% 利用率，平均等待从 400 ms 到 0.87 ms](assets/22-control-arithmetic/fig-02.svg)

### 1.4 扇出尾延迟（`fanout`）

$$P_{\text{root}} = 1-(1-p)^N, \qquad q_{\text{leaf}} = 0.99^{1/N}$$

出处：Dean 与 Barroso 的《The Tail at Scale》[[10]](https://www.barroso.org/publications/TheTailAtScale.pdf)；正文见 CTL-02 第 3.2–3.3 节，对冲请求见 [CTL-07](./07-retry-budget-deadline.md) 第 4.1 节。

适用条件：根节点等全部叶子返回，叶子之间独立。叶子变慢的原因是共享的（同一个下游、同一次全局暂停）时，慢事件会同时发生；根节点只等一部分叶子时也不适用，论文表 1 里等 95% 叶子的 p99 是 70 ms，等全部叶子是 140 ms。

```text
$ python3 tools/arith.py fanout 0.01 100
P(root slow) = 63.40%; leaf quantile for root p99 = 0.999900
$ python3 tools/arith.py fanout 0.0001 2000
P(root slow) = 18.13%; leaf quantile for root p99 = 0.999995
$ python3 tools/arith.py fanout 0.01 10
P(root slow) = 9.56%; leaf quantile for root p99 = 0.998995
```

前两行复算论文的 63% 和「将近五分之一」。分号后是根节点守 p99 时叶子要守的分位数，扇出 10 路 99.8995%，100 路 99.99%。CTL-02 第 3.3 节据此算出，根节点 p99 守 200 ms 时，叶子利用率上限从 77.0%（1 路）降到 54.0%（100 路）。

## 第 2 章 · 回路增益与稳定：时延吃掉裕度，平滑吃掉新鲜度

增益、时延和平滑窗口互相牵制，只调其中一个，效果会被另外两个抵消。

### 2.1 时延下的增益上限（`kmax`）

$$e_{k+1} = e_k - K\,e_{k-d}, \qquad 0 < K < 2\sin\frac{\pi}{2(2d+1)} \approx \frac{\pi}{2d+1}$$

出处：[CTL-01](./01-feedback-loop-anatomy.md) 第 2.2 节由特征方程 $`z^{d+1} - z^{d} + K = 0`$ 推出，并在边界两侧做了数值验证；[CTL-04](./04-oscillation-stability.md) 第 1.1 节给出增益落在边界上时的振荡周期 $`2(2d+1)`$ 拍。这条界是本书的推导，没有外部出处。

适用条件：线性、时延固定为整数拍、纯比例控制、被控对象增益为 1。对象增益随工作点变化时（排队拐点附近差 100 倍），拿控制器增益乘最坏工作点的对象增益再比较（CTL-04 第 1.2 节）。时延以秒计时加快采样收效甚微：30 s 时延下采样周期从 15 s 缩到 1 s，时间常数只从 75.4 s 降到 62.8 s（CTL-04 第 1.3 节）。CTL-01 第 2.3 节的示意正好落在边界上：指标晚一个周期，副本数在 10 和 40 之间以 6 拍为周期循环，即 $`d = 1`$、$`K = 1`$。

```text
$ python3 tools/arith.py kmax 0
K_max = 2.0000
$ python3 tools/arith.py kmax 1
K_max = 1.0000
$ python3 tools/arith.py kmax 2
K_max = 0.6180
$ python3 tools/arith.py kmax 3
K_max = 0.4450
$ python3 tools/arith.py kmax 4
K_max = 0.3473
$ python3 tools/arith.py kmax 7
K_max = 0.2091
```

CTL-01 把 HPA 最坏约 115 s 的扩容链路折成约 7 个同步周期，单拍纠正全部偏差（$`K = 1`$）远超 0.209 的上限；HPA 靠未就绪 Pod 按 0% 计入和 5 分钟缩容窗口压住过冲（CTL-01 第 2.3 节）。

![时延 2 拍时，比例增益的稳定上限只剩 0.618](assets/22-control-arithmetic/fig-03.svg)

### 2.2 指数平滑的滞后（`ewma`）

$$\hat{x}_k = (1-\alpha)\,\hat{x}_{k-1} + \alpha\,x_k, \qquad n = \frac{\ln(1-f)}{\ln(1-\alpha)}$$

出处：RFC 6298 用 $`\alpha = 1/8`$ 平滑 RTT[[2]](https://www.rfc-editor.org/rfc/rfc6298)；正文见 CTL-01 第 2.1 节。

适用条件：输入是一次阶跃，之后不变。$`n`$ 不是整数时向上取整，才是「第几个新样本后走完 $`f`$」。样本按请求到达而不是按固定周期产生时，$`n`$ 个样本折成时间要乘平均到达间隔，流量越低，按秒计的滞后越长。

```text
$ python3 tools/arith.py ewma 0.125 0.9
17.24 samples
$ python3 tools/arith.py ewma 0.125 0.5
5.19 samples
$ python3 tools/arith.py ewma 0.2 0.9
10.32 samples
```

$`\alpha = 1/8`$ 时第 18 个新样本才走完 90%，CTL-01 写的就是 18 个；走完一半要 6 个。

### 2.3 HPA 比值公式（`hpa`）

$$\text{desired} = \left\lceil \text{current} \times \frac{\text{metric}}{\text{target}} \right\rceil, \qquad \left|\frac{\text{metric}}{\text{target}} - 1\right| \le 0.1 \text{ 时不动作}$$

出处：Kubernetes HPA 文档[[3]](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/)；按 release-1.37 源码，乘的是参与计算的就绪 Pod 数（CTL-09 第 1.1 节）。正文见 CTL-01 第 4.1 节、[CTL-09](./09-autoscaling-loops.md) 第 1.1 节。脚本只实现基本式和对称的 10% 容忍度，不含未就绪 Pod、缺指标折算、稳定窗口与速率策略。

适用条件：每副本的指标与副本数成反比，CPU 在负载不变时近似满足；时延、队列长度不满足，按 CTL-02 第 2.3 节的表，当前利用率 95% 时按时延比例扩缩会多扩 5.26 倍。死区按比例计算，副本越多藏下的绝对偏差越大。两起公开事故从不同方向绕过了这个公式：Slack 2021-01-04 里 CPU 下降先触发缩容，线程占满后又尝试加 1,200 台服务器（CTL-02 第 5.1 节）；Spotify 2026-09-29 里发布系统每次同步都把副本数改回 minReplicas（CTL-09 第 5.1 节）。

```text
$ python3 tools/arith.py hpa 10 90 60
desired = 15
$ python3 tools/arith.py hpa 10 70 60
desired = 12
$ python3 tools/arith.py hpa 10 65 60
desired = 10
$ python3 tools/arith.py hpa 1000 65.9 60
desired = 1000
```

第二行说明向上取整让死区外的任何比值至少加 1 个副本；第四行是 CTL-09 第 1.1 节的例子：1,000 个副本停在 65.9%，按比例本应扩到 1,099 个，HPA 不动。

## 第 3 章 · 过载、重试与弃载：故障态的放大按最坏值算

失败率会随负载上升，健康期估出的期望放大在故障时不成立，这一组都要同时看期望值和最坏值。

### 3.1 多层重试放大（`retry`）

$$A_{\max} = (r+1)^k, \qquad E_1(p, r) = \sum_{i=0}^{r} p^i, \qquad p_{\text{up}} = p^{\,r+1}$$

出处：SRE Book 第 22 章三层各重试 3 次在数据库上放大到 64 次尝试[[4]](https://sre.google/sre-book/addressing-cascading-failures/)；AWS Builders' Library 记录了五层调用栈逐层乘 3 到 243 倍，并只在调用栈的一个点重试[[11]](https://aws.amazon.com/builders-library/timeouts-retries-and-backoff-with-jitter/)；Google 每客户端 10% 重试占比把放大压到约 1.1 倍[[12]](https://sre.google/sre-book/handling-overload/)。正文见 CTL-03 第 3.1 节、CTL-07 第 1.1 节。

适用条件：期望值式假设各次尝试独立失败、失败率不随负载变化。过载时两条都不成立，失败率朝 100% 走，所以评审看 $`(r+1)^k`$。带预算时脚本在原始期望超过 $`1+b`$ 后按比例缩减各次重试，是一种近似，各预算器的真实计量见 CTL-07 第 2.1 节。GitHub 2026-08-17（CTL-07 第 5.2 节）和 AWS us-east-1 2021-12-07（CTL-03 第 5.3 节）都发生在失败率接近 1 的这一端。

```text
$ python3 tools/arith.py retry 0.01 3 3
expected bottom-layer attempts x1.010 (worst case x64), failure passed up 1e-128
$ python3 tools/arith.py retry 0.2 3 3
expected bottom-layer attempts x1.250 (worst case x64), failure passed up 1.845e-45
$ python3 tools/arith.py retry 0.5 3 3
expected bottom-layer attempts x2.000 (worst case x64), failure passed up 5.421e-20
$ python3 tools/arith.py retry 1 3 3
expected bottom-layer attempts x64.000 (worst case x64), failure passed up 1
$ python3 tools/arith.py retry 1 3 3 0.1
expected bottom-layer attempts x1.331 (worst case x64), failure passed up 1
$ python3 tools/arith.py retry 1 3 5 0.1
expected bottom-layer attempts x1.611 (worst case x1024), failure passed up 1
```

底层失败率 50% 时期望只放大 2.000 倍，往上传的失败率小到可以忽略，所以健康期看不到隐患；全败时跳到 64 倍。每层 10% 预算在三层、五层时分别是 1.331 和 1.611 倍，要锁在 1.1 倍只能单点重试。

![三层重试在底层全败时放大 64 倍，10% 预算压到 1.331 倍](assets/22-control-arithmetic/fig-04.svg)

### 3.2 gRPC 重试令牌的盈亏点（`tokens`）

$$(1-f)\cdot\text{tokenRatio} - f = 0 \;\Rightarrow\; f^{*} = \frac{\text{tokenRatio}}{1+\text{tokenRatio}}$$

出处：gRFC A6 规定失败扣 1、成功加 `tokenRatio`，令牌不高于 `maxTokens` 的一半时停止重试[[5]](https://github.com/grpc/proposal/blob/master/A6-client-retries.md)；正文见 CTL-03 第 3.1 节、CTL-07 第 2.1 节。

适用条件：长期平均意义上的盈亏点，$`f`$ 是对同一 `server_name` 的可重试失败比例。桶按客户端进程维护，客户端越碎，抽干越慢：CTL-07 第 2.1 节算过，同样 1,000 req/s 打向全败的下游，集中在 10 个实例上 0.18 s 抽干满桶，拆成 1,000 个实例要 17.86 s。正文没有记录令牌桶本身失效的公开事故。

```text
$ python3 tools/arith.py tokens 0.1
retries stop above failure rate 9.09%
$ python3 tools/arith.py tokens 0.2
retries stop above failure rate 16.67%
```

CTL-03 和 CTL-07 把第一行写作约 9.1%。

### 3.3 客户端自适应限流（`throttle`）

$$p_{\text{drop}} = \max\!\left(0,\; \frac{\text{requests} - K\cdot\text{accepts}}{\text{requests}+1}\right)$$

出处：SRE Book 第 21 章[[12]](https://sre.google/sre-book/handling-overload/)；正文见 [CTL-06](./06-load-shedding.md) 第 3.3 节、CTL-07 第 2.2 节、CTL-08 第 1.4 节。

适用条件：两个参数是同一统计窗口（SRE Book 写的是 2 分钟）里的计数，不是速率。稳态下发往网络的速率被钳在 $`K`$ 倍后端容量；后端成功率不低于 $`1/K`$ 时不触发。请求很稀疏的客户端对后端状态感知差，效果不佳。

```text
$ python3 tools/arith.py throttle 120000 36000 2
client drop probability 40.00%
$ python3 tools/arith.py throttle 120000 36000 1.1
client drop probability 67.00%
$ python3 tools/arith.py throttle 72000 36000 2
client drop probability 0.00%
```

前三行是 CTL-07 第 2.2 节的算例：后端容量 300 req/s、窗口 120 s，应用层发 1,000 req/s 时 $`K = 2`$ 本地拒 40.00%，$`K = 1.1`$ 拒 67.00%；发 600 req/s 时 $`K = 2`$ 刚到起控点。

### 3.4 CoDel 丢包节奏（`codel`）

$$\text{drop\_next} = t + \frac{\text{INTERVAL}}{\sqrt{\text{count}}}$$

出处：RFC 8289 的控制律与参考伪代码[[13]](https://www.rfc-editor.org/rfc/rfc8289)；正文见 CTL-06 第 1.3–1.4 节。

适用条件：控制律面向完整链路 TCP，丢一个包能让发送端一个 RTT 后减窗；开环 RPC 丢一个请求不会让其他客户端减速，服务侧实现保留「一个 INTERVAL 内最小逗留超过 TARGET」的判据，把控制律换成出队超时剥离（CTL-06 第 1.4 节）。RFC 伪代码进入丢包态时立即丢一个包，`count` 从 1 起；上一轮结束不到 16 个 INTERVAL 又进入时 `count` 从差值续上，脚本不模拟续接。表中 $`t`$ 从进入时那次丢弃算起。

```text
$ python3 tools/arith.py codel 10 100
drop  1: +100.00 ms, t =  100.00 ms
drop  2: + 70.71 ms, t =  170.71 ms
drop  3: + 57.74 ms, t =  228.45 ms
drop  4: + 50.00 ms, t =  278.45 ms
drop  5: + 44.72 ms, t =  323.17 ms
drop  6: + 40.82 ms, t =  363.99 ms
drop  7: + 37.80 ms, t =  401.79 ms
drop  8: + 35.36 ms, t =  437.14 ms
drop  9: + 33.33 ms, t =  470.48 ms
drop 10: + 31.62 ms, t =  502.10 ms
$ python3 tools/arith.py codel 33 100 | tail -2
drop 32: + 17.68 ms, t =  994.15 ms
drop 33: + 17.41 ms, t = 1011.56 ms
$ python3 tools/arith.py codel 10000 100 | tail -1
drop 10000: +  1.00 ms, t = 19854.46 ms
```

首个 1,000 ms 内连同入口那一次共丢 33 个；间隔压到 1.00 ms 要 10,000 次、19.9 s，与 CTL-06 一致。

## 第 4 章 · 熔断、摘除与健康检查：样本少时误动作多，摘除的代价由存活者承担

这一组的执行动作都是二元的。误动作频率由每次判定的样本量决定，动作的代价落在剩下的实例上。

### 4.1 小窗口误跳闸（`falsetrip`）

$$P_{\text{trip}} = \sum_{k=\lceil\theta n\rceil}^{n}\binom{n}{k}p^k(1-p)^{n-k}, \qquad P_{\ge 1} = 1-(1-P_{\text{trip}})^M$$

出处：CTL-08 第 1.4 节的推导；Brooker 指出分片系统设计为部分失效，熔断器会把部分失效变成完全失效[[14]](https://brooker.co.za/blog/2022/02/16/circuit-breakers.html)。

适用条件：窗口按请求计数，请求独立以 $`p`$ 失败，客户端互相独立。客户端固定落在同一组分片上（会话亲和、按键路由）时，要按每个客户端自己的 $`p`$ 算。公式只回答误跳闸多频繁，回答不了合闸后会不会再跳：Zalando（2026-10-08 披露）的半开探测在空载下通过，合闸后单 Pod 流量跃升 10 倍、约 3 s 内重开（CTL-08 第 5.1 节）。

```text
$ python3 tools/arith.py falsetrip 10 0.5 0.2 100
trip at >= 5 failures; one client 3.28%, any of 100 96.4%
$ python3 tools/arith.py falsetrip 10 0.5 0.1 100
trip at >= 5 failures; one client 0.16%, any of 100 15.1%
$ python3 tools/arith.py falsetrip 100 0.5 0.2 1
trip at >= 50 failures; one client 0.00%, any of 1 0.0%
```

10 个分片坏 2 个、真实错误率 20%：同样的总流量拆给 100 个窗口为 10 的客户端，每轮有 96.4% 的概率至少一台误跳闸；真实错误率 10% 时也有 15.1%；窗口放大到 100 时可以忽略。

### 4.2 摘除后的存活者负载（`eject`）

$$\rho(e) = \frac{\rho_0}{1-e}, \qquad e_{\text{sat}} = 1-\rho_0, \qquad e_{\text{safe}} = 1-\frac{\rho_0}{0.85}$$

出处：SRE Book 第 22 章描述的负载转移与级联[[4]](https://sre.google/sre-book/addressing-cascading-failures/)；Envoy 的 `max_ejection_percent` 默认 10%[[15]](https://www.envoyproxy.io/docs/envoy/latest/api-v3/config/cluster/v3/outlier_detection.proto)，实现源码 `outlier_detection_impl.cc` 按「(已摘除数 + 1) / 主机数」判断上限。正文见 CTL-08 第 3.1 节。

适用条件：外部流量不变，被摘实例的流量均匀摊给容量相同的存活者；0.85 是 CTL-08 取的尾延迟安全线，脚本里写死。HubSpot 2024-08-27 批量摘除后，存活实例承受平时峰值 11 倍的连接，重连让冲击远大于按利用率均摊的估计（CTL-08 第 5.2 节）；Miro 的粘滞 Cookie 让部分实例承载其他实例 2–3 倍的用户，均匀这一条从来不成立（CTL-08 第 5.3 节）。

```text
$ python3 tools/arith.py eject 0.6 0.25
survivor utilization 80.0%; saturates at 40.0% ejected; 85% line at 29.4%
$ python3 tools/arith.py eject 0.6 0.4
survivor utilization 100.0%; saturates at 40.0% ejected; 85% line at 29.4%
$ python3 tools/arith.py eject 0.6 0.55
survivor utilization 133.3%; saturates at 40.0% ejected; 85% line at 29.4%
```

基线 60% 时，摘 40% 存活者满载，按 85% 安全线最多摘 29.4%；摘到 55% 时是 133.3%，恐慌阈值的联动见 CTL-08 第 3.2 节。

### 4.3 摘除时长线性退避（`ejecttime`）

$$T(k) = \min\big(k\cdot T_{\text{base}},\; \max(T_{\text{base}}, T_{\max})\big)$$

出处：Envoy 异常摘除文档，`base_ejection_time` 默认 30 s，`max_ejection_time` 默认 300 s[[15]](https://www.envoyproxy.io/docs/envoy/latest/api-v3/config/cluster/v3/outlier_detection.proto)；正文见 CTL-04 第 3.3 节、CTL-08 第 2.3 节。

适用条件：不含抖动项 `max_ejection_time_jitter`（默认 0）。`successful_active_health_check_uneject_host` 默认为 true，浅层主动探针一次成功就把主机捞回并清零计数，退避随之失效；被动摘除到期回池不触发慢启动（CTL-08 第 2.3、4.2 节）。

```text
$ python3 tools/arith.py ejecttime 30 300 12
ejection seconds: 30, 60, 90, 120, 150, 180, 210, 240, 270, 300, 300, 300
```

第 10 次封顶，前 10 次合计 1,650 s。CTL-04 第 3.3 节的示意里，一台只在接流量时出错的实例，固定间隔接回时每小时被摘 360 次，线性退避后降到 17 次。

### 4.4 健康检查翻转频率（`flaps`）

$$N(p,k) = \frac{1-p^k}{(1-p)\,p^k}, \qquad \text{每小时状态变化} = \frac{2 \times 3600/T}{N(q, k_{\text{down}}) + N(1-q, k_{\text{up}})}$$

出处：连续 $`k`$ 次事件的平均等待次数见 CTL-20 第 4.1 节；ALB 目标组默认连续 2 次失败摘除、5 次成功加回、间隔 30 s[[6]](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/target-group-health-checks.html)；正文见 CTL-01 第 4.3 节。脚本把摘除与加回各算一次状态变化，CTL-01 统计的「误摘次数」是它的一半。

适用条件：每次检查独立失败、概率不随状态变化，不含加回前的驻留（CTL-20 第 4.1 节加驻留后是 12.4 次和 2.7 次）。灰色故障里失败常成串出现。AWS us-east-1 2025-10-20 的 NLB 健康检查好坏交替，节点被移出 DNS 又加回，翻转抬高了检查子系统的负载，进而触发可用区级故障转移（CTL-20 第 5.2 节）；复盘没有给出间隔和门槛，不能套本式估次数。

```text
$ python3 tools/arith.py flaps 0.1 1 2 2
292 state changes per hour
$ python3 tools/arith.py flaps 0.1 3 2 2
3.24 state changes per hour
$ python3 tools/arith.py flaps 0.5 1 1 10
180 state changes per hour
$ python3 tools/arith.py flaps 0.5 3 3 10
25.7 state changes per hour
$ python3 tools/arith.py flaps 0.5 2 5 30
3.53 state changes per hour
```

前两行除以 2，就是 CTL-01 第 4.3 节的误摘 146 次与 1.6 次；后三行对应 CTL-20 第 4.1 节的 180.0、25.7、3.5 次。

![连续次数门槛把噪声引起的状态翻转压低两个数量级](assets/22-control-arithmetic/fig-05.svg)

## 第 5 章 · 容量缓冲、功率与算力作业：缓冲盖时延，慢卡与回退按短板算

缓冲覆盖执行器来不及的那段时间和预测器看不准的那部分误差；在同步训练作业里，单卡降频、检查点间隔和未隔离坏机都由最慢或最脆的一环决定全局效率。

### 5.1 反应式缓冲下限（`headroom`）

$$h = \delta + \frac{r\,T_{\text{ready}}}{L_0}, \qquad u_{\max} = \frac{1}{1+h}$$

出处：[CTL-10](./10-predictive-scaling-headroom.md) 第 1.2 节的推导；36 s 与 240 s 两档就绪时延取自 AWS 温池博客的实测（博客示例为温池 36 s、冷启动 243 s）[[16]](https://aws.amazon.com/blogs/compute/scaling-your-applications-faster-with-ec2-auto-scaling-warm-pools/)。

适用条件：负载线性爬坡，容忍度之内不动作，新副本就绪前容量不变。供给侧的容量损失不在式子里：GitHub Actions 2026-08-06 的一次常规部署在滚动替换 Pod 时让一个站点容量短暂下降，流量转向其余站点，把长期运行在接近容量上限的服务推过了线（CTL-10 第 5.2 节）。

```text
$ python3 tools/arith.py headroom 4000 10 10 0.1
headroom 12.5%, max steady utilization 88.9%
$ python3 tools/arith.py headroom 4000 10 36 0.1
headroom 19.0%, max steady utilization 84.0%
$ python3 tools/arith.py headroom 4000 10 240 0.1
headroom 70.0%, max steady utilization 58.8%
$ python3 tools/arith.py headroom 4000 10 600 0.1
headroom 160.0%, max steady utilization 38.5%
```

基线 4,000 req/s，每秒爬坡 10 req/s。调大扩容步长改变不了这几行。

![就绪时延从 36 秒到 240 秒，反应式缓冲从 19.0% 涨到 70.0%](assets/22-control-arithmetic/fig-06.svg)

### 5.2 预测误差缓冲（`forecast`）

$$\sigma_h = \sigma_1\sqrt{h}, \qquad B = z_q\,\sigma_h$$

出处：FPP3 给出朴素（随机游走）方法的 $`h`$ 步预测标准差为 $`\hat\sigma\sqrt{h}`$[[17]](https://otexts.com/fpp3/toolbox.html)；正文见 CTL-10 第 2.3 节与第 3.1–3.3 节。

适用条件：朴素外推，误差正态、独立同分布。季节朴素方法在一个周期内误差不随 $`h`$ 增长，按 $`h = 1`$ 传入。正态会低估尾部：CTL-10 第 3.3 节的两态混合里，按正态配 q0.99，真实越限概率是 1.90%。系统性偏差在分位数缓冲之外：Pokémon GO 上线时前端代理拒掉的连接没有进入入站监控，真实需求比观测高 200%（CTL-10 第 5.1 节）。

```text
$ python3 tools/arith.py forecast 4000 80 1 0.99
h-step sd 80, buffer 186.1 (4.7% of mean)
$ python3 tools/arith.py forecast 4000 80 12 0.99
h-step sd 277.1, buffer 644.7 (16.1% of mean)
$ python3 tools/arith.py forecast 4000 150 1 0.99
h-step sd 150, buffer 349 (8.7% of mean)
$ python3 tools/arith.py forecast 4000 100 16 0.99
h-step sd 400, buffer 930.5 (23.3% of mean)
```

每步 5 分钟、单步标准差 80 req/s 的短期外推，提前 5 分钟多留 186 req/s，60 分钟（12 步）多留 645 req/s；季节朴素恒为 349 req/s；两者在 $`(150/80)^2 = 3.52`$ 步相交。第四行的 $`\sigma_h = 400`$ 对应 CTL-10 第 3.2 节的 N(4,000, 400²)，q0.99 多留 930.5 req/s，即 +23.3%。

### 5.3 DVFS 降功率的性能代价（`powercap`）

$$s^3 = 1 - \frac{x}{d}, \qquad \text{性能损失} = 1 - \frac{1}{(1-m)/s + m}$$

出处：Linux 能耗模型文档的「简单」模型 $`P = CV^2f`$，并提醒静态功耗占比大时不准[[18]](https://docs.kernel.org/power/energy-model.html)；正文见 [CTL-17](./17-power-capping-control.md) 第 3.2 节。$`d`$ 是整机功率里 CPU 动态功耗的占比，$`m`$ 是运行时间里不随核心频率变化的比例。

适用条件：电压随频率线性变化，非 CPU 功耗不随频率变。$`x \ge d`$ 时脚本报告做不到；频率下限 50% 时 DVFS 最多降 43.8%。实测曲线形状一致但拐点不同：Dynamo 在 6 台 Web 服务器上的实验里，功率降幅 20% 以内时延变差得很慢，超过 20% 以后快得多[[19]](https://research.facebook.com/publications/dynamo-facebooks-data-center-wide-power-management-system/)。执行器本身卡住时前提就不在了，CTL-17 第 5.2 节 Dell R320 的公开工单里 CPU 频率停在约 175 MHz。

```text
$ python3 tools/arith.py powercap 0.1 0.5
clock x0.928, throughput loss 7.2%
$ python3 tools/arith.py powercap 0.2 0.5
clock x0.843, throughput loss 15.7%
$ python3 tools/arith.py powercap 0.1 0.5 0.5
clock x0.928, throughput loss 3.7%
$ python3 tools/arith.py powercap 0.438 0.5
clock x0.499, throughput loss 50.1%
$ python3 tools/arith.py powercap 0.5 0.5
cannot shed that much power by DVFS alone
```

整机降 10% 功率，频率到 92.8%，CPU 密集负载慢 7.2%，一半时间等内存的负载慢 3.7%。轻度封顶便宜、深度封顶贵，这是优先级降频的依据。

### 5.4 同步训练单慢卡的步时放大（`straggler`）

$$\frac{T_{\text{step}}}{T_0} = c\cdot\frac{f_{\text{nom}}}{f_{\text{slow}}} + (1-c), \qquad \text{吞吐保留率} = \frac{T_0}{T_{\text{step}}}, \qquad N_{\text{wasted}} = N\left(1 - \frac{T_0}{T_{\text{step}}}\right)$$

出处：Perseus 给出了同步流水线/数据并行屏障下慢节点拖长全局迭代并制造外源能耗膨胀的模型[[20]](https://arxiv.org/abs/2312.06902)；正文见 [CTL-18](./18-gpu-power-thermal-throttling.md) 第 3.1 节。$`c`$ 是单步中受核心频率支配的计算占比，$`1-c`$ 是通信与显存占比。

适用条件：纯计算与集合通信串行分段（BSP 屏障）。实际分布式训练中的放大可能超过该线性估计：BigScience BLOOM-176B 在 384 张 A100 上遇到一张单机基准慢约 2.39%（原文记 2.5%）的慢卡，迭代吞吐由 149.10 TFLOPs 降至 141.09 TFLOPs（跌 5.37%，后停在约 140 TFLOPs），原文未解释具体放大机理[[21]](https://raw.githubusercontent.com/bigscience-workshop/bigscience/master/train/tr11-176B-ml/chronicles.md)（CTL-18 第 5.3 节）。

```text
$ python3 tools/arith.py straggler 1620 1980 0.8 512
step x1.178 (+17.8%), throughput 84.9%, wasted 77.3 of 512 GPUs
$ python3 tools/arith.py straggler 1320 1980 0.8 512
step x1.400 (+40.0%), throughput 71.4%, wasted 146.3 of 512 GPUs
$ python3 tools/arith.py straggler 900 1980 0.8 512
step x1.960 (+96.0%), throughput 51.0%, wasted 250.8 of 512 GPUs
$ python3 tools/arith.py straggler 300 1980 0.8 512
step x5.480 (+448.0%), throughput 18.2%, wasted 418.6 of 512 GPUs
```

四行对应 CTL-18 第 3.1 节的 512 卡 H100 算例（满频 1980 MHz，计算占比 80%）：仅 1 张卡触发冷板微堵级软件热降频（1320 MHz）就浪费 146.3 张卡的等效算力；触发外部电源刹车（300 MHz）时全作业吞吐只剩 18.2%。

### 5.5 检查点间隔的 Young 与 Daly 公式（`daly`）

$$\tau_{\text{Young}} = \sqrt{2\delta M}, \qquad \tau_{\text{Daly}}^* = M\left[1 + W_0\!\left(-e^{-\delta/M - 1}\right)\right], \qquad \text{ETTR} = \frac{\tau^*}{M\,e^{R/M}\!\left(e^{(\tau^*+\delta)/M}-1\right)}$$

出处：Daly 用主支 Lambert $`W_0`$ 导出最小化期望总墙钟时间的精确闭式解，允许泊松故障落在计算段 $`\tau`$、写盘阻塞段 $`\delta`$ 与重启恢复段 $`R`$ 之内[[22]](https://doi.org/10.1016/j.future.2004.11.016)；正文见 [CTL-19](./19-training-job-control.md) 第 2.1–2.3 节。输入输出同时间单位。

适用条件：故障间隔服从均值 $`M`$ 的指数分布，$`\delta`$ 是阻塞训练主循环的时间。异步两阶段快照下 $`\delta`$ 取显存拷贝到宿主机锁页内存的秒级停顿，但真实间隔还不能短于后台刷盘耗时（背压下限，见 CTL-19 第 2.3 节）。BLOOM-176B 早期设 250 步（7.29 h）保存一次，在 2022-03-21 距存盘差 2 步崩溃丢掉 7.3 h（CTL-19 第 5.2 节）。

```text
$ python3 tools/arith.py daly 3 1440 6
Young = 92.95, Daly = 90.96 (same unit), ETTR = 93.3%
$ python3 tools/arith.py daly 3 180 6
Young = 32.86, Daly = 30.89 (same unit), ETTR = 80.1%
$ python3 tools/arith.py daly 5 15 10
Young = 12.25, Daly = 9.17 (same unit), ETTR = 20.0%
$ python3 tools/arith.py daly 0.6667 1440
Young = 43.82, Daly = 43.38 (same unit), ETTR = 97.0%
```

第二行对应万卡作业级 $`M = 180\text{ min}`$（3 h）、同步写盘 3 min、恢复 6 min：Daly 最优间隔 30.89 min，Young 一阶近似偏高 6.4%。第三行在 $`\delta/M = 1/3`$ 时 Young 偏高 33.6%。第四行把 BLOOM 的 40 s 存盘与假设的 24 h MTBF（CTL-19 第 5.2 节）代入，最优间隔约 43.4 min（约 25 步）。

### 5.6 未隔离坏节点的重抽概率（`quarantine`）

$$p_{\text{hit}} = \frac{N}{N+S}, \qquad \mathbb{E}[\text{脱困前白重排次数}] = \frac{p_{\text{hit}}}{1-p_{\text{hit}}} = \frac{N}{S}$$

出处：[CTL-19](./19-training-job-control.md) 第 4.2 节对容量 $`N+S`$ 资源池（作业需 $`N`$ 台、热备 $`S`$ 台）留有 1 台未隔离坏机的超几何重抽算式。对照案例为 Meta OPT-175B，使用 992 张 80GB A100（折合 124 台八卡机[[23]](https://arxiv.org/abs/2205.01068)），早期仅配 4 台缓冲主机[[24]](https://github.com/facebookresearch/metaseq/blob/main/projects/OPT/chronicles/56_percent_update.md)。

适用条件：调度器从空闲池无偏抽取节点；若按拓扑亲和优先复用原机柜节点，重抽中率比 $`N/(N+S)`$ 更高。式子说明备机池只能提供替补容量，不能替代先 `cordon`/`DRAIN` 再补位的单向隔离校验机制。

```text
$ python3 tools/arith.py quarantine 124 4
re-hit probability 96.88%, expected wasted restarts 31.0
$ python3 tools/arith.py quarantine 124 18
re-hit probability 87.32%, expected wasted restarts 6.9
$ python3 tools/arith.py quarantine 124 32
re-hit probability 79.49%, expected wasted restarts 3.9
```

第一行复现 OPT-175B 早期“换机多半又拿回同一台坏机器”[[25]](https://github.com/facebookresearch/metaseq/blob/main/projects/OPT/chronicles/27_percent_update.md)（CTL-19 第 5.1 节）；即使备机扩到 32 台（25.8% 冗余），不隔离坏机仍有 79.49% 概率重抽中它。

## 第 6 章 · 控制面与自动化：恢复时间由最慢的一层限速决定

控制面的每一层限速单独看都合理，叠在一起决定了故障消失以后还要等多久。

### 6.1 工作队列每键退避（`backoff`）

$$d_k = \min\left(\text{cap},\; \text{base}\times 2^{k}\right)$$

出处：client-go 默认控制器限速器取每键指数退避（基数 5 ms、上限 1000 s）与全局令牌桶（10 QPS、桶深 100）的较大值[[26]](https://github.com/kubernetes/client-go/blob/v0.37.0/util/workqueue/default_rate_limiters.go)；正文见 [CTL-11](./11-k8s-control-plane-overload.md) 第 4.3 节、[CTL-12](./12-reconcile-automation-blast-radius.md) 第 1.2 节。

适用条件：$`k`$ 是连续失败次数，从 0 起，协调成功后 `Forget` 清零。退避只在报错时生效，持续成功、持续写状态的控制器在工作队列这一层没有任何减速（CTL-12 第 1.2–1.3 节）。连续失败 18 次的键下次要等 1000 s，故障早已消失它还在等（CTL-11 第 4.3 节）。

```text
$ python3 tools/arith.py backoff 0.005 1000 10
delay after 10 failures = 5.12 s; capped from failure 18
$ python3 tools/arith.py backoff 0.005 1000 17
delay after 17 failures = 655.4 s; capped from failure 18
$ python3 tools/arith.py backoff 0.005 1000 20
delay after 20 failures = 1000 s; capped from failure 18
```

CTL-11 与 CTL-12 写的 655.36 s 是第二行的未取整值；封顶之前累计等待约 1310.715 s（21.8 分钟），脚本不打印累计值。

### 6.2 令牌桶排空的尾时延（`bucket`）

$$T_{\text{last}} = \frac{\max(0,\, N-B)}{\text{QPS}}$$

出处：同一个限速器里的全局令牌桶[[26]](https://github.com/kubernetes/client-go/blob/v0.37.0/util/workqueue/default_rate_limiters.go)；kube-controller-manager 的 REST 客户端默认 20 QPS、Burst 30[[27]](https://kubernetes.io/docs/reference/command-line-tools-reference/kube-controller-manager/)。正文见 CTL-11 第 4.1–4.2 节。

适用条件：只算令牌桶这一层，worker 处理时间 $`Nt/W`$ 是另一项，排空时间取较大值（CTL-11 第 4.2 节）。令牌桶按进程计，1,000 个各限 5 QPS 的 Pod 合计 5,000 QPS，约束总量的只有服务端 APF。OpenAI 2024-12-11 的新遥测服务让每个节点执行开销很大的 API 操作，数千个节点同时执行压垮了 API Server（CTL-11 第 5.1 节）；复盘没有提到客户端限速配置，这里只取总负载随客户端数增长这一结构。

```text
$ python3 tools/arith.py bucket 1000 10 100
last item waits 90 s
$ python3 tools/arith.py bucket 5000 10 100
last item waits 490 s
$ python3 tools/arith.py bucket 20000 20 30
last item waits 998.5 s
$ python3 tools/arith.py bucket 20000 5 10
last item waits 3998 s
```

前两行是工作队列全局桶：1,000 个键同时失败，重试摊到 90 s 里，5,000 个摊到 490 s。后两行是 CTL-11 第 4.2 节控制器重启的 REST 令牌桶项（10,000 个键、每键 2 次调用），加 worker 没用。

### 6.3 选主最坏余量（`lease`）

$$M = L - (D + R), \qquad \text{时钟速率容忍} \approx \frac{L}{D+R}$$

出处：client-go 选主实现与源码注释[[28]](https://github.com/kubernetes/client-go/blob/master/tools/leaderelection/leaderelection.go)；kube-controller-manager 的默认值租约 15 s、续约期限 10 s、重试间隔 2 s[[27]](https://kubernetes.io/docs/reference/command-line-tools-reference/kube-controller-manager/)。正文见 CTL-12 第 2.1–2.2 节。

适用条件：以最后一次成功续约为 0，旧主最晚在 $`D+R`$ 放弃，候选者最早在 $`L`$ 接管，并假设旧主放弃后不再有写入落地。GC 停顿、CPU 限流、虚拟机冻结会让已经决定的写入延迟落地，停顿超过 $`M`$ 的写入进入新任期。源码注释给的时钟容忍近似是 $`L/D`$，脚本把 $`R`$ 也算进分母，所以更紧。

```text
$ python3 tools/arith.py lease 15 10 2
old leader stops by 12 s; margin 3 s; skew tolerance x1.250
$ python3 tools/arith.py lease 30 20 4
old leader stops by 24 s; margin 6 s; skew tolerance x1.250
$ python3 tools/arith.py lease 60 30 2
old leader stops by 32 s; margin 28 s; skew tolerance x1.875
```

参数一起翻倍，余量只到 6 s；拉开 $`L`$ 与 $`D`$ 的比例才到 28 s，代价是主崩溃后接管要等 60 s 以上。

![默认参数下，旧主停手到新主接管只有 3 秒](assets/22-control-arithmetic/fig-07.svg)

## 第 7 章 · 变更判定：误报和漏报都由样本量决定

发布判定的两类错误在样本不足时同时偏大；多看几次、多加几个指标，误报都会累加。

### 7.1 金丝雀覆盖概率（`catch`）

$$P_{\text{catch}} = 1-(1-q)^n, \qquad n_{\min} = \left\lceil \frac{\ln(1-P)}{\ln(1-q)} \right\rceil$$

出处：[CTL-13](./13-config-push-poison-pill.md) 第 2.3 节的推导；Facebook 配置管理论文记录了自动金丝雀第一阶段只用 20 台服务器[[29]](https://sigops.org/s/conferences/sosp/2015/current/2015-Monterey/printable/008-tang.pdf)。

适用条件：异常载荷只在比例为 $`q`$ 的实例上触发，各实例独立。金丝雀集中在一个站点时同质实例一起触发或都不触发，有效 $`n`$ 小于实例数。覆盖概率回答看不看得见，回答不了压不压得出：同一篇论文记录过一次配置错误，金丝雀规模太小压不出负载问题，全站推开后时延才上升，此后加了整个集群几千台服务器的测试阶段。

```text
$ python3 tools/arith.py catch 0.1 0.95
canary needs 29 targets
$ python3 tools/arith.py catch 0.01 0.95
canary needs 299 targets
$ python3 tools/arith.py catch 0.01 0.99
canary needs 459 targets
$ python3 tools/arith.py catch 0.001 0.95
canary needs 2995 targets
```

### 7.2 两比例检验的样本量（`samplesize`）

$$n = \frac{\left(z_{1-\alpha/2}\sqrt{2\bar{p}\bar{q}} + z_{1-\beta}\sqrt{p_0q_0+p_1q_1}\right)^2}{(p_1-p_0)^2}$$

出处：NIST 手册的合并比例 z 检验[[7]](https://www.itl.nist.gov/div898/handbook/prc/section3/prc33.htm)；正文见 [CTL-15](./15-canary-sequential-testing.md) 第 2.1–2.2 节。

适用条件：两臂等量、请求相互独立，默认双侧 α = 0.05、功效 0.8，可用第 3、4 个参数改。按分钟聚合的点彼此相关时独立假设失效：CTL-15 第 1.2 节的模拟里，相邻点相关系数 0.5 时名义 2% 的误判变成 17.2%。错误率低于 1% 以后，所需请求约与 $`1/p_0`$ 成正比，基线一侧要攒到约 23 个错误。

```text
$ python3 tools/arith.py samplesize 0.001 0.002
23,511 requests per arm (23,510.1)
$ python3 tools/arith.py samplesize 0.0001 0.0002
235,430 requests per arm (235,429.9)
$ python3 tools/arith.py samplesize 0.01 0.02
2,319 requests per arm (2,318.2)
$ python3 tools/arith.py samplesize 0.001 0.0015
78,390 requests per arm (78,389.5)
```

第四行是补算：只查 1.5 倍时每臂要 78,390 个请求，是查翻倍的 3.3 倍。

### 7.3 Wald SPRT 的边界（`sprt`）

$$a \approx \ln\frac{\beta}{1-\alpha}, \qquad b \approx \ln\frac{1-\beta}{\alpha}$$

出处：Wald 1945[[30]](https://doi.org/10.1214/aoms/1177731118)；正文见 CTL-15 第 3.2 节。两臂流量相同时，下一个错误来自金丝雀的概率是 $`\theta = r/(1+r)`$（CTL-15 第 3.2 节）。当备择假设取错误率翻倍（$`r = 2`$，即 $`\theta = 2/3`$ 对照 $`H_0`$ 的 $`1/2`$）时，每个错误给对数似然比加 $`\ln(4/3) = 0.2877`$ 或减 $`0.4055`$。

适用条件：误差保证只对设计时写下的两个点成立，CTL-15 的模拟里真实回归是 1.5 倍时判回滚的概率约 47%；停止时间没有上限，部署时要加截断；离散观测会越界一小段，边界是近似值。

```text
$ python3 tools/arith.py sprt 0.05 0.2
accept H0 below -1.5581, accept H1 above 2.7726
$ python3 tools/arith.py sprt 0.01 0.1
accept H0 below -2.2925, accept H1 above 4.4998
```

### 7.4 多指标的总体误报（`fwer`）

$$\text{FWER} = 1-(1-\alpha)^m, \qquad \alpha_{\text{Bonf}} = \frac{\alpha}{m}$$

出处：NIST 手册的 Bonferroni 方法[[31]](https://www.itl.nist.gov/div898/handbook/prc/section4/prc473.htm)；正文见 CTL-15 第 4.1 节。

适用条件：指标相互独立时是精确值；正相关时（p50 与 p99）实际误报低于本式，Bonferroni 偏保守。放行规则要求每个指标都证明不劣时方向相反，要校正的是功效，按 $`\beta/m`$ 设计（CTL-15 第 4.1 节）。Kayenta 的计分规则让误判率随指标个数呈锯齿形（CTL-15 第 4.2 节），不能直接套本式。

```text
$ python3 tools/arith.py fwer 1 0.05
P(any false alarm) = 5.0%; Bonferroni alpha = 0.05
$ python3 tools/arith.py fwer 5 0.05
P(any false alarm) = 22.6%; Bonferroni alpha = 0.01
$ python3 tools/arith.py fwer 10 0.05
P(any false alarm) = 40.1%; Bonferroni alpha = 0.005
$ python3 tools/arith.py fwer 20 0.05
P(any false alarm) = 64.2%; Bonferroni alpha = 0.0025
$ python3 tools/arith.py fwer 40 0.05
P(any false alarm) = 87.1%; Bonferroni alpha = 0.00125
```

1 个指标时是名义的 5.0%。指标从 5 个加到 20 个，不校正的误回滚率从 22.6% 升到 64.2%。

![20 个指标各按 5% 判定，好版本被误回滚的概率是 64.2%](assets/22-control-arithmetic/fig-08.svg)

### 7.5 Flagger 的推进与回滚时长（`flagger`）

$$T_{\text{promote}} \ge \text{interval}\times\frac{\text{maxWeight}}{\text{stepWeight}}, \qquad T_{\text{rollback}} = \text{interval}\times\text{threshold}$$

出处：Flagger 文档[[32]](https://docs.flagger.app/usage/deployment-strategies)；正文见 [CTL-14](./14-progressive-delivery-controllers.md) 第 1.2 节与第 2.1–2.2 节。输出与 `interval` 同单位。

适用条件：只算控制律这一段，检测时延还要加上指标可查询的延迟、查询窗口填满和中止生效三段（CTL-14 第 2.1 节）。查不到数据和查询出错都记一次失败，`threshold` 为 1 时监控后端抖一下就回滚；提升阶段是一次普通滚动更新，不在分析覆盖范围内（CTL-14 第 1.2 节）。

```text
$ python3 tools/arith.py flagger 1 50 2 10
minimum promotion 25, rollback after 10 (interval units)
$ python3 tools/arith.py flagger 1 50 10 5
minimum promotion 5, rollback after 5 (interval units)
```

第一行是文档示例的 25 分钟和 10 分钟。第二行步长 10%、threshold 5，坏版本停在 10% 权重 5 分钟，按 1,000 req/s、5% 错误率暴露 1,500 个坏响应（CTL-14 第 2.2 节）。

## 第 8 章 · 复算脚本 `tools/arith.py`：约定与常见误用

### 8.1 约定与参数签名

脚本只用标准库。参数按浮点读入，个数类参数取整，单位跟着输入走；参数不合法时向标准错误打印 `error: ...` 并以退出码 2 结束。

| 章 | 子命令与参数（方括号内为默认值） |
|---|---|
| 1 | `little <λ> <W>`、`mm1 <ρ> <S>`、`mmc <c> <ρ> <S>`、`fanout <p> <N>` |
| 2 | `kmax <d>`、`ewma <α> [f=0.9]`、`hpa <副本> <当前值> <目标值>` |
| 3 | `retry <p> <r> <层数> [预算]`、`tokens <ratio>`、`throttle <requests> <accepts> [K=2]`、`codel <次数> [INTERVAL=100]` |
| 4 | `falsetrip <n> <θ> <p> <客户端数>`、`eject <ρ0> <e>`、`ejecttime <base> <max> <次数>`、`flaps <q> <down> <up> <间隔>` |
| 5 | `headroom <L0> <r> <T_ready> [δ=0]`、`forecast <均值> <σ1> <h> [q=0.99]`、`powercap <x> <d> [m=0]`、`straggler <f_slow> <f_nom> <c> [N]`、`daly <δ> <M> [R=0]`、`quarantine <N> <S>` |
| 6 | `backoff <base> <cap> <k>`、`bucket <N> <QPS> <B>`、`lease <L> <D> <R>` |
| 7 | `catch <q> <P>`、`samplesize <p0> <p1> [α=0.05] [功效=0.8]`、`sprt <α> <β>`、`fwer <m> <α>`、`flagger <interval> <maxWeight> <stepWeight> <threshold>` |

在仓库根目录跑单测和一个错误输入：

```text
$ python3 -m unittest discover -s tools -p 'test_arith.py'
.........
----------------------------------------------------------------------
Ran 9 tests in 0.000s

OK
$ python3 tools/arith.py mm1 1.2 10
error: utilization must be in [0, 1)
```

单测把各组代表算例钉在正文数字上，改脚本后先跑单测，再对照本篇的终端输出。此外，各正文篇配有独立的 `calc/NN.py` 复算脚本；新增 [CTL-23](./23-probabilistic-agent-simplex-control.md) 的五个概率型 Agent 控制模型收在 `calc/23.py` 中，可运行 `python3 calc/23.py --selftest` 或 `--json` 复算 FOPDT 推理时延相位裕度、因果鲁棒 DCBF 投影、ADT 迟滞切换、滑动窗口积分预算与循环依赖可用性。

### 8.2 评审中的六种误用

![算式和线上对不上时，先找哪条前提在线上不成立](assets/22-control-arithmetic/fig-09.svg)

六条误用分别破坏了均值口径、线性、独立、均匀分摊、正态和独立这几条前提，独立性出现了两次。算式给出的数和线上对不上时，先问哪条前提在线上不成立，再决定换模型还是换信号。

## 第 9 章 · Runbook：容量与控制器参数评审核对清单

- [ ] **目标利用率按服务台数核对**：数清单个队列背后的服务台数 $`c`$，跑 `python3 tools/arith.py mmc <c> <ρ> <S>`。输出的 $`E[W]`$ 超过 $`S/2`$ 时下调目标利用率（1.3 节）。
- [ ] **并发上限用均值时延换算**：用同一窗口的到达率与平均时延跑 `python3 tools/arith.py little <λ> <W>`。与监控里的在途数相差超过 20% 时，先查哪个信号量错了（1.1 节）。
- [ ] **增益与时延配对**：把回路时延折成控制周期数 $`d`$，跑 `python3 tools/arith.py kmax <d>`。单步纠正比例超过输出的一半（2 倍裕度）时，延长周期、加阻尼或把在途动作计入（2.1 节）。
- [ ] **HPA 指标是否与副本数成反比**：对时延、队列类指标，拿 `python3 tools/arith.py hpa <副本> <当前值> <目标值>` 与压测实测的所需副本比。实测不到输出的一半时，换 CPU 或本地排队量做输入（2.3 节）。
- [ ] **重试按最坏值签字**：跑 `python3 tools/arith.py retry 1 <r> <层数>` 与带预算的版本。全败放大超过 10 倍且没有预算或单点重试时，不放行（3.1 节）。
- [ ] **熔断窗口与客户端数**：跑 `python3 tools/arith.py falsetrip <n> <θ> <p> <客户端数>`，$`p`$ 取局部故障下的错误率。至少一台误跳闸的概率超过 10% 时，加大窗口或改用主机级摘除（4.1 节）。
- [ ] **摘除上限与基线利用率**：跑 `python3 tools/arith.py eject <ρ0> <max_ejection_percent>`。存活者利用率超过 85% 时下调摘除上限或先扩容（4.2 节）。
- [ ] **健康检查门槛**：按观测到的单次失败率跑 `python3 tools/arith.py flaps <q> <down> <up> <间隔>`。每小时状态变化超过 6 次（每 10 分钟一次）时，加大加回门槛或加驻留（4.4 节）。
- [ ] **反应式缓冲**：用实测就绪时延跑 `python3 tools/arith.py headroom <L0> <r> <T_ready> <δ>`。目标利用率高于输出的最高稳态利用率时，缩短就绪时延、加常驻余量或上预测扩缩（5.1 节）。
- [ ] **选主余量**：跑 `python3 tools/arith.py lease <L> <D> <R>`。余量小于实测最长 GC 或冻结停顿时，拉开 $`L`$ 与 $`D`$ 的比例，或在写路径上加任期校验（6.3 节）。
- [ ] **金丝雀规模与判定样本**：跑 `python3 tools/arith.py catch <q> 0.95` 与 `samplesize <p0> <p1>`。金丝雀台数或判定窗口里的请求数少于输出时，延长窗口或扩大第一批（7.1、7.2 节）。
- [ ] **回滚规则的指标数**：跑 `python3 tools/arith.py fwer <m> <α>`。误回滚率超过 10% 时按 Bonferroni 水平重设阈值或减少指标（7.4 节）。

## 延伸阅读

- [CTL-02｜控制论基础｜排队论给控制器的约束：利特尔定律、利用率拐点、尾延迟放大与滞后信号](./02-queueing-for-controllers.md)：第 1 章公式的完整推导与 Heroku 案例
- [CTL-15｜变更控制｜金丝雀的统计判定：样本量与功效、SPRT 与 mSPRT 序贯检验、多重比较与偷看问题](./15-canary-sequential-testing.md)：偷看、mSPRT 与 Kayenta 计分
- [CTL-23｜算力与流量保护｜概率型 Agent 接入控制环：Simplex 安全壳、控制障碍函数与零 LLM 确定性接管](./23-probabilistic-agent-simplex-control.md)：`calc/23.py` 中的五个概率型 Agent 安全控制模型与零 LLM 接管算例
- [SRE-28｜索引｜可靠性算术速查：七组公式、适用条件与复算脚本](https://zyaochen.github.io/sre-runbook/28-reliability-arithmetic/)：错误预算、串并联与尾延迟算术
- [NET-22｜索引｜网络工程算术速查：七组公式、适用条件与复算脚本](https://zyaochen.github.io/sre-network/22-network-arithmetic/)：传播时延、BDP 与 ECMP 碰撞

## 参考文献

[1] Ivo Adan, Jacques Resing. Queueing Systems, lecture notes, Eindhoven University of Technology (2015) [https://www.win.tue.nl/~iadan/queueing.pdf](https://www.win.tue.nl/~iadan/queueing.pdf)

[2] V. Paxson, M. Allman, J. Chu, M. Sargent. RFC 6298: Computing TCP's Retransmission Timer (2011) [https://www.rfc-editor.org/rfc/rfc6298](https://www.rfc-editor.org/rfc/rfc6298)

[3] Kubernetes Documentation. Horizontal Pod Autoscaling (2026) [https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/)

[4] Google. Site Reliability Engineering, Chapter 22: Addressing Cascading Failures (2016) [https://sre.google/sre-book/addressing-cascading-failures/](https://sre.google/sre-book/addressing-cascading-failures/)

[5] Noah Eisen, Eric Gribkoff. gRFC A6: gRPC Retry Design (last updated 2024) [https://github.com/grpc/proposal/blob/master/A6-client-retries.md](https://github.com/grpc/proposal/blob/master/A6-client-retries.md)

[6] AWS. Elastic Load Balancing: Health checks for Application Load Balancer target groups (2026) [https://docs.aws.amazon.com/elasticloadbalancing/latest/application/target-group-health-checks.html](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/target-group-health-checks.html)

[7] NIST/SEMATECH. e-Handbook of Statistical Methods, 7.3.3 How can we determine whether two processes produce the same proportion of defectives? (2012) [https://www.itl.nist.gov/div898/handbook/prc/section3/prc33.htm](https://www.itl.nist.gov/div898/handbook/prc/section3/prc33.htm)

[8] John D. C. Little. Little's Law as Viewed on Its 50th Anniversary. Operations Research 59(3) (2011) [https://people.cs.umass.edu/~emery/classes/cmpsci691st/readings/OS/Littles-Law-50-Years-Later.pdf](https://people.cs.umass.edu/~emery/classes/cmpsci691st/readings/OS/Littles-Law-50-Years-Later.pdf)

[9] Heroku. Routing Performance Update (2013) [https://www.heroku.com/blog/routing_performance_update/](https://www.heroku.com/blog/routing_performance_update/)

[10] Jeffrey Dean, Luiz André Barroso. The Tail at Scale. Communications of the ACM 56(2), DOI 10.1145/2408776.2408794 (2013) [https://www.barroso.org/publications/TheTailAtScale.pdf](https://www.barroso.org/publications/TheTailAtScale.pdf)

[11] Marc Brooker. Timeouts, retries, and backoff with jitter. Amazon Builders' Library (2019) [https://aws.amazon.com/builders-library/timeouts-retries-and-backoff-with-jitter/](https://aws.amazon.com/builders-library/timeouts-retries-and-backoff-with-jitter/)

[12] Google. Site Reliability Engineering, Chapter 21: Handling Overload (2016) [https://sre.google/sre-book/handling-overload/](https://sre.google/sre-book/handling-overload/)

[13] Kathleen Nichols, Van Jacobson, Andrew McGregor, Jana Iyengar. RFC 8289: Controlled Delay Active Queue Management (2018) [https://www.rfc-editor.org/rfc/rfc8289](https://www.rfc-editor.org/rfc/rfc8289)

[14] Marc Brooker. Will circuit breakers solve my problems? Marc's Blog (2022) [https://brooker.co.za/blog/2022/02/16/circuit-breakers.html](https://brooker.co.za/blog/2022/02/16/circuit-breakers.html)

[15] Envoy Project. API v3: config.cluster.v3.OutlierDetection (2026) [https://www.envoyproxy.io/docs/envoy/latest/api-v3/config/cluster/v3/outlier_detection.proto](https://www.envoyproxy.io/docs/envoy/latest/api-v3/config/cluster/v3/outlier_detection.proto)

[16] Amazon Web Services. Scaling your applications faster with EC2 Auto Scaling Warm Pools, AWS Compute Blog (2021) [https://aws.amazon.com/blogs/compute/scaling-your-applications-faster-with-ec2-auto-scaling-warm-pools/](https://aws.amazon.com/blogs/compute/scaling-your-applications-faster-with-ec2-auto-scaling-warm-pools/)

[17] R. J. Hyndman, G. Athanasopoulos. Forecasting: Principles and Practice, 3rd ed., Chapter 5: The forecaster's toolbox (2021) [https://otexts.com/fpp3/toolbox.html](https://otexts.com/fpp3/toolbox.html)

[18] The Linux Kernel Documentation. Energy Model of devices (2026) [https://docs.kernel.org/power/energy-model.html](https://docs.kernel.org/power/energy-model.html)

[19] Qiang Wu, Qingyuan Deng, Lakshmi Ganesh, et al. Dynamo: Facebook's Data Center-Wide Power Management System. ISCA (2016) [https://research.facebook.com/publications/dynamo-facebooks-data-center-wide-power-management-system/](https://research.facebook.com/publications/dynamo-facebooks-data-center-wide-power-management-system/)

[20] Jae-Won Chung, Yile Gu, Insu Jang, Luoxi Meng, Nikhil Bansal, Mosharaf Chowdhury. Reducing Energy Bloat in Large Model Training (Perseus, ACM SOSP / arXiv:2312.06902, 2024) [https://arxiv.org/abs/2312.06902](https://arxiv.org/abs/2312.06902)

[21] BigScience Workshop (Stas Bekman et al.). BLOOM-176B Training Chronicles (`tr11-176B-ml/chronicles.md`) (2022) [https://raw.githubusercontent.com/bigscience-workshop/bigscience/master/train/tr11-176B-ml/chronicles.md](https://raw.githubusercontent.com/bigscience-workshop/bigscience/master/train/tr11-176B-ml/chronicles.md)

[22] John T. Daly. A Higher Order Estimate of the Optimum Checkpoint Interval for Restart Dumps. Future Generation Computer Systems 22(3), 303–312 (2006) [https://doi.org/10.1016/j.future.2004.11.016](https://doi.org/10.1016/j.future.2004.11.016)

[23] Susan Zhang, Stephen Roller, Naman Goyal, et al. OPT: Open Pre-trained Transformer Language Models (arXiv:2205.01068, 2022) [https://arxiv.org/abs/2205.01068](https://arxiv.org/abs/2205.01068)

[24] Susan Zhang, Stephen Roller, Anjali Sridhar, Naman Goyal, Sam Shleifer, Myle Ott. Update on 175B Training Run: 56% through (`metaseq`) (2021) [https://github.com/facebookresearch/metaseq/blob/main/projects/OPT/chronicles/56_percent_update.md](https://github.com/facebookresearch/metaseq/blob/main/projects/OPT/chronicles/56_percent_update.md)

[25] Susan Zhang, Stephen Roller, Naman Goyal, Sam Shleifer, Myle Ott. Update on 175B Training Run: 27% through (`metaseq`) (2021) [https://github.com/facebookresearch/metaseq/blob/main/projects/OPT/chronicles/27_percent_update.md](https://github.com/facebookresearch/metaseq/blob/main/projects/OPT/chronicles/27_percent_update.md)

[26] Kubernetes. client-go util/workqueue/default_rate_limiters.go, v0.37.0 (2026) [https://github.com/kubernetes/client-go/blob/v0.37.0/util/workqueue/default_rate_limiters.go](https://github.com/kubernetes/client-go/blob/v0.37.0/util/workqueue/default_rate_limiters.go)

[27] Kubernetes Documentation. kube-controller-manager command-line reference (2026) [https://kubernetes.io/docs/reference/command-line-tools-reference/kube-controller-manager/](https://kubernetes.io/docs/reference/command-line-tools-reference/kube-controller-manager/)

[28] Kubernetes Authors. client-go tools/leaderelection/leaderelection.go, master (2026) [https://github.com/kubernetes/client-go/blob/master/tools/leaderelection/leaderelection.go](https://github.com/kubernetes/client-go/blob/master/tools/leaderelection/leaderelection.go)

[29] Chunqiang Tang, Thawan Kooburat, Pradeep Venkatachalam, et al. Holistic Configuration Management at Facebook. SOSP (2015) [https://sigops.org/s/conferences/sosp/2015/current/2015-Monterey/printable/008-tang.pdf](https://sigops.org/s/conferences/sosp/2015/current/2015-Monterey/printable/008-tang.pdf)

[30] Abraham Wald. Sequential Tests of Statistical Hypotheses. The Annals of Mathematical Statistics 16(2):117-186 (1945) [https://doi.org/10.1214/aoms/1177731118](https://doi.org/10.1214/aoms/1177731118)

[31] NIST/SEMATECH. e-Handbook of Statistical Methods, 7.4.7.3 Bonferroni's method (2012) [https://www.itl.nist.gov/div898/handbook/prc/section4/prc473.htm](https://www.itl.nist.gov/div898/handbook/prc/section4/prc473.htm)

[32] Flux Project. Flagger: Deployment Strategies (docs, 2026) [https://docs.flagger.app/usage/deployment-strategies](https://docs.flagger.app/usage/deployment-strategies)

---

上一篇：[CTL-21｜索引｜控制面排障 Runbook 总表与控制器失效案例库](./21-control-runbook-index.md) · [目录](./README.md)
