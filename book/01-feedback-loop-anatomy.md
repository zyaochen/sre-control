# CTL-01｜控制论底座｜反馈回路解剖：传感、控制器与执行器，时延、增益、死区与迟滞

> **一句话**：自动扩缩、异常摘除、拥塞控制、健康检查都是同一种回路：传感器量出信号，控制器算出动作，执行器改变系统，系统再改变信号。回路出事时部件往往都在按设计工作，坏的是它们之间的配合：信号过时或失真，增益配不上时延，动作比扰动大，或者没有死区和迟滞去吸收噪声。设计或排查一个控制器，先写下五个数：回路总时延、每次动作的幅度、不予理会的偏差范围、开和关的两个门槛、单次动作的上限。
>
> 🎯 **这篇文档解决什么问题**：线上有四个反直觉现象。网络丢包时 web 层的 CPU 反而下降，按 CPU 扩缩的控制器先做了一轮缩容；扩缩规则在压测里一步到位，指标晚一个周期以后副本数却在 10 和 40 之间来回摆；一次 43 秒的网络中断触发了跨区域主库切换，换来 24 小时 11 分钟的服务降级；健康检查从连续 3 次失败才摘除改成 1 次就摘除，在同样的网络抖动下误摘从每小时 1.6 次变成 146 次（示意算例）。
>
> 使用方式：第 1 章定义回路要素，并把四个现成控制器逐格对照；第 2 章拆时延，给一个可复算的离散时间模型；第 3 章讲增益、限幅和速率限制；第 4 章讲死区和迟滞的宽度怎么按噪声来定；第 5 章读两起公开事故和一个示意场景。值班排障可直接翻到第 6 章。文中公开资料核对于 2026 年 12 月。

## 导读 · 先给结论

- **每个自动化机制都能拆成同一组要素**：Kubernetes 文档用恒温器解释控制器，设定温度是期望状态，室温是当前状态，恒温器靠开关设备把两者拉近[[1]](https://kubernetes.io/docs/concepts/architecture/controller/)。HPA、Envoy 异常摘除、TCP 拥塞控制都能按传感器、控制器、执行器、时延、死区与迟滞、限幅逐格对上。Jacobson 在 1988 年把拥塞避免拆成两部分：网络发出拥塞信号，端点按有无信号减少或增加负载[[2]](https://doi.org/10.1145/52324.52356)。
- **时延决定增益的上限**：在离散模型 $`e_{k+1} = e_k - K e_{k-d}`$ 里，没有时延时增益上限是 2，时延 1 拍时是 1，2 拍时是 0.618，4 拍时是 0.347；时延 1 拍以上时大致等于 $`\pi/(2d+1)`$。HPA 扩容链路按最坏情况相加约 115 s（其中调度与拉镜像 30 s、应用启动 45 s 是示意值），HPA 同步周期 15 s 是默认值[[4]](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/)，指标采集周期 15 s 是 metrics-server 官方部署清单里的设置（程序自身的 `--metric-resolution` 默认 60 s）[[3]](https://github.com/kubernetes-sigs/metrics-server)[[24]](https://github.com/kubernetes-sigs/metrics-server/blob/v0.9.1/cmd/metrics-server/app/options/options.go)[[25]](https://github.com/kubernetes-sigs/metrics-server/blob/v0.9.1/manifests/base/deployment.yaml)，折合约 7.7 个同步周期。
- **控制器要把在途的动作算进去**：一个比值规则如果用晚一个周期的指标，副本数会按 10、20、40、40、20、10 循环，周期 6 拍即 90 s。HPA 在扩容时把未就绪 Pod 按 0% 用量计算，缩容时取过去 300 s 内的最高建议[[4]](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/)，这两条规则正好补偿了这种时延。
- **死区和迟滞的宽度按噪声来定**：HPA 默认容忍度 0.1，比值落在 0.9 到 1.1 之间不动作[[4]](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/)。示意噪声下，死区从 0 放到 0.1，噪声触发的动作从每小时 240 次降到 10.9 次。HAProxy 默认连续 3 次失败判死、2 次成功判活、检查间隔 2000 ms[[5]](https://docs.haproxy.org/3.2/configuration.html)，在 10% 的误报率下误摘约每小时 1.6 次，代价是真故障要 6 s 才被摘除。
- **公开事故里坏的是回路**：Slack 2021-01-04 的网络丢包让线程等待、CPU 下降，自动扩缩先缩容，又在太平洋时间 7:01 到 7:15 之间尝试加 1,200 台服务器，结果把负责装机的 provision-service 压垮[[6]](https://slack.engineering/slacks-outage-on-january-4th-2021/)。GitHub 2018-10-21 一次 43 秒的连接中断让 Orchestrator 把主库切到美国西海岸，服务降级 24 小时 11 分钟[[7]](https://github.blog/news-insights/company-news/oct21-post-incident-analysis/)。

本篇是全书的词汇表。四个维度在这里第一次出现：信号与时延对应第 2 章，增益与稳定对应第 2 章的离散模型和第 3 章的增益，执行与爆炸半径对应第 3 章的限幅与速率限制，护栏与回退对应第 3 章的人工开关和第 4 章的死区与迟滞。后续各篇直接使用这里的七个词：传感器、控制器、执行器、时延、增益、死区、迟滞。

![五个要素首尾相接，扰动从被控对象进入回路](assets/01-feedback-loop-anatomy/fig-01.svg)

| 章节 | 回答的线上问题 | 核心机制 | 首选工具 |
|---|---|---|---|
| 第 1 章 · 回路要素 | 一个自动化机制由哪几段组成，各段归谁管 | 传感器、控制器、执行器、被控对象、扰动；开环与闭环；正负反馈 | 回路要素表 |
| 第 2 章 · 时延 | 控制器看到的信号有多旧，旧信号为什么会引起振荡 | 感知、决策、生效三段时延；离散时间模型；在途动作 | `calc/01.py`、`kubectl get --raw` 查指标时间戳 |
| 第 3 章 · 增益与限幅 | 每次动多大、最多动多少、什么时候该停手 | 开关控制与比例控制；AIMD；限幅、速率限制、人工开关 | HPA `behavior`、Envoy `max_ejection_percent` |
| 第 4 章 · 死区与迟滞 | 怎样让控制器不追着噪声跑 | 容忍度、连续计数、两个门槛、驻留时间 | HPA `tolerance`、HAProxy `rise`/`fall`、Prometheus `for` |
| 第 5 章 · 公开事故 | 真实事故里回路是怎么坏的 | 传感器失真、执行链路过载、不可逆动作太快 | 官方复盘原文 |
| 第 6 章 · Runbook | 值班时怎么定位是哪一段坏了 | 12 条检查项 | 命令与阈值 |

## 第 1 章 · 回路要素：把一个自动化机制拆成五个部件

排查一次由自动化引起的故障，第一步是把回路画出来：谁在量信号，谁在做决定，谁在动手，动手之后要多久信号才会变。这一章给出定义，后面各篇都沿用。

### 1.1 五个要素和一个设定值

Åström 和 Murray 的教材把反馈定义为两个或多个动态系统互相连接、彼此影响的情形，并指出这种循环使得简单的因果推理变得困难：第一个系统影响第二个，第二个又影响第一个[[8]](https://www.cds.caltech.edu/~murray/books/AM08/pdf/am08-intro_28Sep12.pdf)。Kubernetes 文档的说法更接近运维：控制回路是一个不终止的循环，用来调节系统的状态[[1]](https://kubernetes.io/docs/concepts/architecture/controller/)。把计算系统当作控制对象来设计，早在 2004 年就有专门的教材[[9]](https://www.wiley.com/en-us/Feedback+Control+of+Computing+Systems-p-9780471266372)。

拆开来看，一条回路有五个要素，外加一个设定值：

- **被控对象**：被调节的那部分系统，例如一组实例、一个队列、一条 TCP 连接、一个集群里的连接池。
- **传感器**：把被控对象的状态变成数字的那条链路。运维里的传感器很少是一个点，通常是一条管道：kubelet 采集容器用量，metrics-server 聚合，再通过资源指标 API 交给 HPA。管道的每一段都有采样周期、聚合窗口和传输时延。
- **控制器**：根据设定值和测量值算出动作的那段逻辑，例如 HPA 的比值公式、Envoy 的连续错误计数、TCP 的拥塞窗口更新规则。
- **执行器**：真正改变系统的动作，例如改副本数、把主机移出负载均衡、调整拥塞窗口、改 DNS 权重、推送配置。全书用「控制器」指做决定的逻辑，用「执行器」指动作本身。
- **扰动**：不受控制器支配、却会改变被控对象的输入，例如流量突增、网络丢包、邻居争抢资源。
- **设定值**：控制器努力维持的目标，例如目标 CPU 利用率 60%、目标并发数、期望副本数。

Kubernetes 文档还写了一句容易被忽略的话：集群在不断变化，控制回路在自动修复故障，所以集群可能永远达不到稳定状态；只要控制器还在运行、还能做出有用的改变，整体是否稳定并不要紧[[1]](https://kubernetes.io/docs/concepts/architecture/controller/)。对运维来说，这句话的推论是：回路的健康状况要靠回路自己的指标来看，例如动作频率、动作方向是否反复、执行是否成功，而不是看系统某一刻是否静止。

### 1.2 开环与闭环：哪一段让工作量随信号变化

Åström 和 Murray 的定义是：系统按环路互相连接，叫闭环；把连接断开，叫开环[[8]](https://www.cds.caltech.edu/~murray/books/AM08/pdf/am08-intro_28Sep12.pdf)。运维里的开环控制是那些不看结果就执行的动作，例如按日历在大促前扩容、固定的重试次数、定时推送全量配置。闭环控制则根据测量结果调整动作，例如 HPA、自适应并发、异常摘除。

闭环能纠正没有预料到的扰动，代价是引入了两个新问题。教材列出的反馈的缺点是：反馈可能造成动态不稳定，引起振荡甚至失控；反馈还会把传感器噪声引入系统，需要仔细滤波[[8]](https://www.cds.caltech.edu/~murray/books/AM08/pdf/am08-intro_28Sep12.pdf)。第 2 章和第 4 章分别处理这两个问题。

开环设计在一些场合反而更可靠。AWS 的 Route 53 健康检查系统里，健康检查器每隔几秒把结果发给聚合器，聚合器每隔几秒把一张固定大小的状态表推给 DNS 服务器；即使只配置了 10 个健康检查，健康检查器也照样发送按上限（例如 10,000 条）填充的结果集，其余是占位数据。这样一来，哪怕一个可用区断电、大量目标同时失败，健康检查器和聚合器的工作量也不变[[10]](https://aws.amazon.com/builders-library/reliability-and-constant-work/)。作者 MacCárthaigh 的总结是，代码执行的是完全相同的动作，没有新的运行模式[[10]](https://aws.amazon.com/builders-library/reliability-and-constant-work/)。这条设计没有取消反馈，DNS 应答仍然随健康状态变化；它取消的是传输链路随信号变化的那部分工作量，让执行器的负载与扰动脱钩。

实践中常见的组合是前馈加反馈：已知的、可预测的扰动用开环提前处理，剩下的偏差交给闭环。Slack 的流量在每个整点和半点有小高峰，来源是提醒和各类自动化，其中很多是来自全球的定时任务，他们管理 web 层和后端的扩缩时专门照顾这些小高峰[[6]](https://slack.engineering/slacks-outage-on-january-4th-2021/)。这类有规律的扰动适合前馈，突发的偏差才交给自动扩缩。

### 1.3 负反馈与正反馈：传感器失真会改变符号

负反馈的动作方向与偏差相反，偏差越大，纠正越大，系统被拉回设定值。正反馈的动作方向与偏差相同，偏差被放大。Jacobson 1988 年的论文用一阶模型描述拥塞：第 $`i`$ 个区间的平均队长 $`L_i = N + \gamma L_{i-1}`$，$`N`$ 是新到达的流量，$`\gamma`$ 是上一个区间遗留下来的部分（包括诱发的重传）；网络拥塞时 $`\gamma`$ 很大，队长按 $`\gamma^n`$ 指数增长，只有流量源的退让至少和队列增长一样快，系统才能稳定[[2]](https://doi.org/10.1145/52324.52356)。论文的脚注把拥塞崩溃定义为由糟糕的重传定时器引起的正反馈失稳[[2]](https://doi.org/10.1145/52324.52356)。重试作为维持效应的正反馈回路，在 [CTL-03](./03-metastable-failures.md) 展开。

运维里更隐蔽的正反馈来自传感器失真：被控对象越过载，传感器读数反而越好看，负反馈回路的符号就翻了过来。一个公开事故和一个公开资料里的示意案例：

- Slack 的 web 层按 CPU 利用率和 Apache 工作线程利用率两个信号扩缩；网络问题让线程花更多时间等待，CPU 利用率下降，最先触发的是缩容[[6]](https://slack.engineering/slacks-outage-on-january-4th-2021/)。
- Google SRE Workbook 的示意案例里，利用率感知的负载均衡读取容器的 CPU 估算每个区域的负载；一个区域开始弃载以后，被拒绝的请求几乎不耗 CPU，在负载均衡看来这个区域处理每个请求的成本低了很多，于是把更多流量送过去[[11]](https://sre.google/workbook/managing-load/)。第 5.3 节会完整读这个案例。

同一份 Workbook 还记录了另一种正反馈：负载均衡把用户路由到最近的地点，自动扩缩在那里加容量，负载均衡又因此送去更多流量，最终全部容量都集中到一个地点，一旦它故障，剩余地点承接不住[[11]](https://sre.google/workbook/managing-load/)。两个各自正确的负反馈控制器，耦合以后形成了一条正反馈回路。多控制器互扰放在 [CTL-04](./04-oscillation-stability.md) 讨论。

### 1.4 四个现成控制器的对照

![四个控制器拆开都是同一套回路要素](assets/01-feedback-loop-anatomy/fig-02.svg)

表中每一格都对应一条文档里的规则：

- **HPA**：传感器是目标 Pod 的平均资源用量相对请求量的比例；控制器按 $`\lceil \text{当前副本} \times \text{当前值}/\text{目标值} \rceil`$ 算期望副本数，文档的例子是当前 200m、目标 100m 时副本数翻倍；比值与 1.0 的差在容忍度 0.1 以内时跳过；控制循环按 `--horizontal-pod-autoscaler-sync-period` 间歇运行，默认 15 s[[4]](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/)。
- **Envoy 异常摘除**：传感器是对每台上游主机的连续 5xx 计数，默认连续 5 次触发；连续 5xx 这类检测是逐请求内联执行的，成功率这类检测按 `interval`（默认 10 s）周期扫描；执行器把主机标为不健康、移出负载均衡，摘除时长是 `base_ejection_time`（默认 30 s）乘以连续被摘次数，上限 `max_ejection_time`（默认 300 s）；被摘主机占集群的比例默认不超过 10%[[12]](https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/outlier)[[13]](https://www.envoyproxy.io/docs/envoy/latest/api-v3/config/cluster/v3/outlier_detection.proto)。
- **TCP 拥塞控制**：传感器是丢包信号，包括重传定时器超时和 3 个重复 ACK；控制器在拥塞避免阶段大约每个 RTT 把拥塞窗口加 1 个满尺寸报文段，检测到丢包时把慢启动阈值设为 $`\max(\text{FlightSize}/2, 2\cdot\text{SMSS})`$[[14]](https://www.rfc-editor.org/rfc/rfc5681)。Jacobson 的原始实现取乘性减系数 0.5、加性增 1[[2]](https://doi.org/10.1145/52324.52356)。
- **恒温器**：这一列是类比。Åström 和 Murray 用恒温器说明最简单的开关控制：误差为正时输出最大，为负时输出最小，房间温度会在设定值附近振荡，振荡足够小时这是可以接受的[[8]](https://www.cds.caltech.edu/~murray/books/AM08/pdf/am08-intro_28Sep12.pdf)。

对照之后有两个观察。第一，四个控制器的采样方式差别很大：HPA 每 15 s 看一次平均值，Envoy 逐请求计数，TCP 逐个 ACK 更新，采样越密，对时延和噪声的处理方式就越不同。第二，每个控制器都有某种形式的死区或迟滞和某种形式的限幅，第 3、4 章会解释为什么生产控制器几乎都带这两样东西。

## 第 2 章 · 时延：控制器看到的永远是过去

控制器做决定时用的信号，描述的是几秒到几分钟以前的系统；它的动作生效时，系统又已经变了。时延本身不会让系统出错，问题出在时延配上过大的增益。

### 2.1 三段时延：感知、决策、生效

把一条回路的时延拆成三段，每一段都有不同的来源：

- **感知时延**：采样周期、聚合窗口与传输。metrics-server 按官方部署清单每 15 s 采集一次指标（`--metric-resolution=15s`，不带该参数时程序默认 60 s）[[3]](https://github.com/kubernetes-sigs/metrics-server)[[24]](https://github.com/kubernetes-sigs/metrics-server/blob/v0.9.1/cmd/metrics-server/app/options/options.go)[[25]](https://github.com/kubernetes-sigs/metrics-server/blob/v0.9.1/manifests/base/deployment.yaml)；滑动窗口均值对阶跃变化的平均滞后是半个窗口，5 分钟窗口平均滞后 150 s。指数加权平均也有滞后：RFC 6298 用 $`\text{SRTT} \leftarrow (1-\alpha)\,\text{SRTT} + \alpha R'`$ 平滑 RTT，$`\alpha = 1/8`$[[15]](https://www.rfc-editor.org/rfc/rfc6298)，一次 RTT 阶跃变化要经过 18 个新样本，SRTT 才能走完变化量的 90%。
- **决策时延**：控制循环的周期，加上为了防误判而设的等待。HPA 同步周期默认 15 s[[4]](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/)；Prometheus 告警规则的 `for` 子句让告警在每次评估都保持活跃、持续指定时长后才进入 firing，在此之前处于 pending[[16]](https://prometheus.io/docs/prometheus/latest/configuration/alerting_rules/)；Cluster Autoscaler 每 10 s 检查一次，一个节点要连续 10 分钟被判定为不需要，才有资格被缩掉[[17]](https://github.com/kubernetes/autoscaler/blob/master/cluster-autoscaler/FAQ.md)。人工确认也是决策时延的一部分。
- **生效时延**：执行器动手到被控对象真正改变之间的时间。新 Pod 要调度、拉镜像、启动、通过就绪探针，探针默认每 10 s 执行一次[[18]](https://kubernetes.io/docs/reference/kubernetes-api/workload-resources/pod-v1/)；需要新节点时还要叠加节点开机时间，构成见 [CTL-09](./09-autoscaling-loops.md)。

![从负载上升到新副本接流量，最坏约 115 秒](assets/01-feedback-loop-anatomy/fig-03.svg)

图里五段按最坏情况相加：采集 15 s、同步 15 s、调度与拉镜像 30 s、应用启动 45 s、就绪探针 10 s，共 115 s。中间两段是示意值，实际取决于镜像大小和应用启动方式。以 HPA 的同步周期为单位，115 s 约等于 7.7 个周期。也就是说，HPA 在某次同步里做出的扩容决定，要到 7 到 8 次同步以后才会完整地反映在它自己的输入上。

HPA 文档里有两个参数专门处理感知与生效重叠的这段时间：Pod 启动后的 `--horizontal-pod-autoscaler-cpu-initialization-period`（默认 5 分钟）内，CPU 样本只有在 Pod 已就绪、且样本完全落在就绪期间时才计入，用来排除 Java 应用预热这类启动期的高 CPU；`--horizontal-pod-autoscaler-initial-readiness-delay`（默认 30 s）内，未就绪的 Pod 一律视为仍在初始化[[4]](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/)。这两个参数都在修正传感器：启动期的读数不代表稳态负载。

### 2.2 一个离散时间小模型：时延吃掉稳定裕度

不需要传递函数，一行差分方程就能看到时延的作用。设偏差为 $`e_k`$，控制器每拍用 $`d`$ 拍之前的测量值做比例纠正：

$$e_{k+1} = e_k - K\, e_{k-d}$$

$`K`$ 是增益，表示每拍纠正测量到的偏差的多大比例；$`d`$ 是以控制周期计的时延。这个方程稳定的条件是：

$$0 < K < 2\sin\frac{\pi}{2(2d+1)} \approx \frac{\pi}{2d+1}$$

这个界来自特征方程 $`z^{d+1} - z^{d} + K = 0`$ 的根全部落在单位圆内的条件，`calc/01.py` 在边界两侧各取 ±3% 的增益做了数值验证，边界以下误差衰减，边界以上误差增长。按这个式子：

| 时延 $`d`$（拍） | 0 | 1 | 2 | 3 | 4 | 7 |
|---|---|---|---|---|---|---|
| 增益上限 | 2.000 | 1.000 | 0.618 | 0.445 | 0.347 | 0.209 |

![时延 2 拍时，增益 0.8 让误差越摆越大](assets/01-feedback-loop-anatomy/fig-04.svg)

图里 $`k = 0`$ 时出现幅度为 1 的扰动。增益 0.5、没有时延时，误差每拍减半，单调收敛。同样的增益、时延 2 拍时，前三拍控制器还没看到扰动，看到以后它纠正的是两拍前的偏差，而在途的纠正已经开始起作用，于是误差冲过零点，以衰减的振荡收敛。增益提到 0.8、时延仍是 2 拍时，超过了 0.618 的上限，误差越摆越大，第 15 拍到了 −3.2。同一个增益 0.8 在没有时延时完全稳定，上限是 2。

直观的读法是：时延越长，控制器每拍越要谨慎；时延 1 拍以上时，增益与 $`2d+1`$ 的乘积大约不能超过 $`\pi`$。若把 HPA 链路的 7.7 个周期当作 $`d \approx 7`$，一个把测量偏差在单拍内全部纠正的控制器（$`K = 1`$）远超 0.209 的上限。HPA 的算法里有专门对付这件事的规则，见下一节。

### 2.3 把在途的动作算进去

HPA 的比值公式在没有时延时是一步到位的：需要 20 个副本时，从 10 个出发，一次就算出 20。设想一个朴素的实现：新副本要一个同步周期后才接流量，而控制器用的利用率来自上一个周期的实例数，期望副本数等于 $`\lceil n_k \times 20 / n_{k-1} \rceil`$。

![指标晚一个周期，比值控制器在 10 到 40 之间来回摆](assets/01-feedback-loop-anatomy/fig-05.svg)

以下为按机制构造的示意，数字为算例。第 1 拍算出 20，没问题；第 2 拍时 20 个副本已经下发，但指标还是 10 个副本承担全部流量时的读数，比值仍是 2，控制器把 20 翻倍成 40；第 3 拍指标反映 20 个副本，比值为 1，保持 40；第 4 拍指标反映 40 个副本，比值 0.5，砍到 20；随后是 10、10、20、40……副本数以 6 拍为周期循环，每个同步周期 15 s，一个循环 90 s。取对数后这个规则正好是 $`d = 1`$、$`K = 1`$ 的离散模型，落在增益上限 1.000 上，所以振荡既不放大也不衰减。

HPA 的算法里有两条规则对付这种情况[[4]](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/)：

- 扩容方向上，若存在未就绪的 Pod，且不计它们时会扩容，控制器就把这些 Pod 的用量按目标值的 0% 计入平均值，进一步抑制扩容幅度。在示意模型里，这条规则让第 2 拍的平均值按 20 个副本计算，比值变成 1，副本数停在 20，图中绿线。
- 缩容方向上，控制器在缩容前取过去一段窗口内的最高建议值，默认 5 分钟，文档的说法是这近似于滚动最大值，避免刚删掉 Pod 又重新创建。示意模型里，这条规则把副本数停在 40，直到第 23 拍、即 345 s 时窗口内的建议都变成 20，才缩回 20，图中橙线。代价是多占了 5 分钟的容量，换来不振荡。

第一条规则的思路值得单独记下：控制器把自己已经下发、但还没反映到传感器上的动作算进当前状态，等于从回路里扣掉了时延。第二条规则是在时间上加迟滞，第 4 章会再遇到它。

## 第 3 章 · 增益、限幅与速率限制：每次动多大，最多动多少

增益决定一次动作相对偏差有多大，限幅决定一次动作最多多大，速率限制决定单位时间里最多动多少。后两者在控制器算错时决定了它最多能造成多大伤害。

### 3.1 开关控制与比例控制

Åström 和 Murray 用两种最简单的控制律说明增益[[8]](https://www.cds.caltech.edu/~murray/books/AM08/pdf/am08-intro_28Sep12.pdf)：

- 开关控制：误差为正时输出最大值，为负时输出最小值，总是使用最大的纠正动作。它简单，没有参数要调，但通常会让被控变量振荡，原因是误差的一点变化就让执行器在整个范围里翻转，系统反应过度。教材指出，常见的改进是加入死区或迟滞。
- 比例控制：误差较小时，输出与误差成正比，比例系数就是增益；超出比例带时才饱和到最大或最小值。它的缺点是被控变量往往偏离设定值，如果维持设定值本身就需要一定的控制量，误差就不能为零。

运维里的开关控制比比例控制多。健康检查和异常摘除只有在池和不在池两个状态，功能开关只有开和关，切流常常是全切或不切。这类执行器对噪声格外敏感，所以几乎都带连续计数和恢复门槛，第 4 章详述。HPA 是少数真正的比例控制器，它的增益接近 1：只要偏差超出死区，一次就把副本数调到比值算出的位置。

### 3.2 加和减用不同的增益

Jacobson 讨论过拥塞窗口该怎么增长[[2]](https://doi.org/10.1145/52324.52356)。第一反应是对称的乘性增长，他认为这是错的：结果会剧烈振荡，平均吞吐很差，原因是把网络推进饱和很容易，网络从饱和中恢复却很难，高估可用带宽的代价很高。他的选择是检测到拥塞时乘以 0.5，没有拥塞时每个 RTT 加 1，即加性增、乘性减，并说明这与 DEC 的方案一致，区别只在常数的选择[[2]](https://doi.org/10.1145/52324.52356)。按这组常数，管道能容纳 20 个报文时，窗口在 10 到 20 之间呈锯齿形，降到 10 以后要 10 个 RTT 才长回 20，平均窗口 15，是峰值的 75%。

自动扩缩用的是相反方向的不对称。SRE Workbook 的判断是，扩容比缩容更重要、风险更低，扩容失败会导致过载和丢流量；多数实现有意对流量上涨比对流量下降更敏感，扩容时倾向于快速加容量，缩容时更谨慎，等待更久才慢慢减少资源[[11]](https://sre.google/workbook/managing-load/)。HPA 的默认值体现了这一点：扩容没有稳定窗口，缩容的稳定窗口是 300 s[[4]](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/)。

两种不对称的共同点是：朝着代价更高的方向，动作要慢，要确认。拥塞控制里代价高的是过量发送，所以增长慢、退让快；扩缩容里代价高的是容量不足，所以扩得快、缩得慢。

### 3.3 限幅：单次动作的上限

限幅给每次动作设一个上界，控制器算出再大的值也不执行超出的部分：

- HPA 的默认扩容策略是每 15 s 最多增加 4 个 Pod 或当前数量的 100%，取较大者；缩容默认每 15 s 最多减少 100%，但先受 300 s 稳定窗口约束[[4]](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/)。从 2 个副本出发，15 s、30 s、45 s、60 s 后最多分别到 6、12、24、48 个。策略里的 `periodSeconds` 是回看窗口，最长 1800 s；`selectPolicy` 设为 `Disabled` 可以完全关闭某个方向的扩缩[[4]](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/)。
- Envoy 的 `max_ejection_percent` 默认 10%，被摘主机达到这个比例后，新判定的异常主机不再被摘除[[13]](https://www.envoyproxy.io/docs/envoy/latest/api-v3/config/cluster/v3/outlier_detection.proto)[[12]](https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/outlier)。负载均衡层还有一个更粗的护栏：可用主机比例低于 panic 阈值（默认 50%）时，Envoy 不再理会健康状态，在全部主机之间均衡，或者不路由到任何主机，目的是避免主机故障随负载上升在整个集群里级联[[19]](https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/load_balancing/panic_threshold)。Slack 那次事故里，到太平洋时间 9:15 web 层已有足够可用的主机，但负载均衡层的健康检查失败率仍然极高，负载均衡器的 panic 模式让请求分散到所有实例上，加上重试和熔断，服务恢复到降级但可用[[6]](https://slack.engineering/slacks-outage-on-january-4th-2021/)。
- TCP 的慢启动阈值有下限 2 个 SMSS[[14]](https://www.rfc-editor.org/rfc/rfc5681)，窗口不会因为连续丢包被压到零。

![默认扩容策略下，2 个副本 60 秒最多到 48 个](assets/01-feedback-loop-anatomy/fig-06.svg)

限幅的设定要同时看两头：上限太低，真实的流量突增来时控制器跟不上；上限太高，控制器算错时一次动作就足以造成事故。SRE Workbook 举了两个算错的情形：新版本有缺陷，服务器空耗 CPU 却不做事，按 CPU 扩缩的控制器一轮接一轮地扩容，直到耗尽全部配额；依赖故障让请求卡在服务器上，控制器扩容，卡住的请求更多，依赖承受的负载更大，恢复更难[[11]](https://sre.google/workbook/managing-load/)。Workbook 的建议是给扩缩设最小和最大边界，并确认配额足以扩到上限[[11]](https://sre.google/workbook/managing-load/)。

### 3.4 速率限制与人工开关

速率限制约束单位时间里的动作总量，它和限幅的区别在于是否累计。HPA 的策略按回看窗口累计，Envoy 的摘除时长随连续被摘次数线性增长（30 s、60 s、90 s……到第 10 次达到 300 s 上限），主机恢复健康后，乘数在每个 `interval` 检查时减 1，大约 $`300/30 \times 10 = 100`$ s 后回到初始值[[12]](https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/outlier)。这让反复出错的主机被摘得越来越久，偶发出错的主机很快回来。

最后一道护栏是人工开关。Workbook 建议准备一个自动扩缩的熔断开关，让值班工程师知道怎样关掉自动扩缩、怎样手动扩缩，开关要简单、明显、快速、有文档[[11]](https://sre.google/workbook/managing-load/)。Slack 的事故里，自动扩缩缩掉的实例中有工程师正在登录排查，SSH 会话被突然切断，团队随即关掉了缩容，既为了排查，也为了保住服务容量[[6]](https://slack.engineering/slacks-outage-on-january-4th-2021/)。在 Kubernetes 上，对应的动作是把 HPA 的 `behavior.scaleDown.selectPolicy` 设为 `Disabled`[[4]](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/)。

## 第 4 章 · 死区与迟滞：给噪声留出不动作的空间

生产控制器几乎都带死区和迟滞，原因很朴素：传感器有噪声，执行器有成本。没有死区，控制器会追着噪声动作；没有迟滞，状态会在门槛附近来回翻转。

### 4.1 死区：偏差小于多少就不动

HPA 的容忍度就是死区：比值与 1.0 的差在 0.1 以内时不动作[[4]](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/)。目标 CPU 60% 时，观测值在 54% 到 66% 之间都不触发扩缩。死区之外，公式里的向上取整让任何大于 1 的比值至少增加 1 个副本：10 个副本、观测值 70% 时，期望副本数是 $`\lceil 10 \times 70/60 \rceil = 12`$。从 v1.33 起可以按扩容和缩容方向分别设置 `tolerance`，对应特性门控 `HPAConfigurableTolerance` 在 v1.33 为 alpha、v1.35 为 beta 并默认开启、v1.37 GA 并锁定开启（v1.37 起不能再关）；不设时使用集群级默认值 10%，由 `--horizontal-pod-autoscaler-tolerance` 修改，不能通过 Kubernetes API 设置这个默认值[[4]](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/)。

死区宽度怎么选，可以用噪声来算。以下为按机制构造的示意，数字为算例：目标 60%，观测值带标准差 3 个百分点的噪声，各次同步之间独立，每 15 s 同步一次，每小时 240 次。

![死区 0.1 把噪声触发的动作压到每小时 10.9 次](assets/01-feedback-loop-anatomy/fig-07.svg)

容忍度为 0 时每次同步都会落在死区外，每小时 240 次。容忍度 0.05 对应 ±3 个百分点，即 1 个标准差，落在外面的概率 31.73%，每小时 76.2 次。默认的 0.1 对应 ±6 个百分点、2 个标准差，概率 4.55%，每小时 10.9 次。0.15 对应 3 个标准差，概率 0.27%，每小时 0.6 次。这些是比值越界的次数，实际扩缩还要经过稳定窗口和速率策略，次数会更少。

死区的代价是稳态误差：真实负载变化不到 10% 时控制器不动作，这部分偏差要靠容量余量吸收。按上面的算例，死区半宽取到测量噪声的 2 到 3 个标准差时，噪声越界的概率在 4.55% 到 0.27% 之间，真实变化也还不至于被长期忽略；测量噪声大的指标（例如单个 Pod 的瞬时 CPU）配宽死区，平滑过的指标配窄死区。

### 4.2 迟滞：开和关用两个门槛

Åström 和 Murray 给开关控制画了三种输入输出特性：理想开关、带死区、带迟滞，并特别说明带迟滞时输出取决于过去的输入；迟滞常用来让门槛附近的噪声输入不至于让系统来回抖动[[8]](https://www.cds.caltech.edu/~murray/books/AM08/pdf/am08-intro_28Sep12.pdf)。HPA 文档在解释副本数频繁波动（thrashing 或 flapping）时也说，它类似控制论里的迟滞概念[[4]](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/)。

迟滞在运维里有两种形态。一种是电平迟滞，进入和退出用两个不同的阈值；另一种是时间迟滞，状态要保持一段时间才算数。常见实现：

| 机制 | 进入条件 | 退出条件 | 来源 |
|---|---|---|---|
| HAProxy 健康检查 | 连续 3 次失败判为 DOWN | 连续 2 次成功判为 UP；检查间隔默认 2000 ms | [[5]](https://docs.haproxy.org/3.2/configuration.html) |
| Kubernetes 探针 | 连续 3 次失败判为失败 | 1 次成功即恢复；探测周期默认 10 s | [[18]](https://kubernetes.io/docs/reference/kubernetes-api/workload-resources/pod-v1/) |
| Envoy 主动健康检查 | `unhealthy_threshold` 次失败 | `healthy_threshold` 次成功 | [[20]](https://www.envoyproxy.io/docs/envoy/latest/api-v3/config/core/v3/health_check.proto) |
| Route 53 健康检查聚合 | 例如至少 3 次单独的检查失败才判为不健康 | 原文未写恢复条件；聚合逻辑客户可配置 | [[10]](https://aws.amazon.com/builders-library/reliability-and-constant-work/) |
| BGP 路由抖动抑制 | 惩罚值超过 cutoff 阈值即抑制 | 衰减到 reuse 阈值以下才恢复 | [[21]](https://www.rfc-editor.org/rfc/rfc2439) |
| Prometheus 告警 | `for` 期间持续满足才 firing | `keep_firing_for` 期间不满足仍保持 | [[16]](https://prometheus.io/docs/prometheus/latest/configuration/alerting_rules/) |
| HPA 缩容 | 建议值下降 | 取 300 s 窗口内最高建议 | [[4]](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/) |

RFC 2439 是电平迟滞的教科书例子：每条路由维护一个不稳定程度的惩罚值，每次撤销都增加，路由稳定时按半衰期指数衰减；惩罚值超过 cutoff 阈值时路由被抑制，衰减到 reuse 阈值以下才重新使用，另有一个最长抑制时间[[21]](https://www.rfc-editor.org/rfc/rfc2439)。两个阈值之差就是迟滞带，半衰期决定了退出要等多久。Prometheus 的 `keep_firing_for` 是退出方向的时间迟滞，文档写明它用于防止告警抖动和因数据缺失造成的误恢复[[16]](https://prometheus.io/docs/prometheus/latest/configuration/alerting_rules/)。

Kubernetes 探针的默认值是不对称的：连续失败 3 次、周期 10 s，约 30 s 才判定失败；成功 1 次即恢复，约 10 s。HAProxy 的默认值是 3 × 2 s = 6 s 判死、2 × 2 s = 4 s 判活。不对称的方向取决于哪种误判更贵：误摘一个健康实例让剩余实例多分摊负载，误留一个坏实例让一部分请求失败。

### 4.3 迟滞的宽度：误动作与发现时延之间的取舍

连续失败门槛越高，噪声越难触发摘除，真故障也越晚被摘除。以下为按机制构造的示意，数字为算例：每次健康检查有 10% 的概率因网络抖动误报失败，检查间隔 2 s（每小时 1,800 次），恢复门槛 2 次。误摘的近似速率是每小时检查次数乘以 $`(1-p)\,p^{\text{fall}}`$，`calc/01.py` 用蒙特卡洛仿真完整的状态机做了核对。

![失败门槛从 1 次提到 3 次，误摘从每小时 146 次降到 1.6 次](assets/01-feedback-loop-anatomy/fig-08.svg)

门槛为 1 时，每小时误摘约 146 次，近似公式给出 162 次，差别来自实例被摘期间不再累计误报。门槛 2 时约 16 次，门槛 3（HAProxy 默认）约 1.6 次，门槛 5 时约 0.016 次，平均约 62 小时一次。对应地，一台真正死掉的服务器被摘除所需的时间从 2 s 增加到 4 s、6 s、10 s。每多一次门槛，误摘降一个数量级（因为 $`p = 0.1`$），发现时延只增加一个检查间隔。

这类取舍可以写成一条规则：迟滞的驻留时间要长于常见瞬态的持续时间，短于故障造成显著损失所需的时间。检查间隔、失败门槛、恢复门槛三个数，在系统里通常是三处不同的配置，排查抖动时要一起看。动作越难撤销，驻留时间越要长，第 5.2 节的 GitHub 事故是反例：一个 43 秒的瞬态触发了一个几乎无法回退的动作。

## 第 5 章 · 典型故障与公开事故：失真的传感器、过载的执行链路与过快的切换

下面两起公开事故的复盘都没有用控制论的术语，按原文描述机制后，再对照回路要素。第三个案例是 SRE Workbook 用虚构公司构造的示意。

### 5.1 【公开事故】Slack 2021-01-04：CPU 下降触发缩容，扩容又压垮执行链路（简述）

网络丢包让 web 层线程等待、CPU 利用率下降，按 CPU 扩缩的控制器先缩容；线程利用率随后上升，太平洋时间 7:01 到 7:15 之间系统尝试给 web 层加 1,200 台服务器，负责配置新实例的 provision-service 在同一张退化的网络上撞到 Linux 打开文件数上限和一项 AWS 配额，大量未完成配置的实例把自动扩缩组占到上限[[6]](https://slack.engineering/slacks-outage-on-january-4th-2021/)。按回路要素读，扰动是网络丢包，CPU 这个传感器的读数方向与负载压力相反，执行链路的容量接不住控制器下发的动作；完整经过、时间线与整改项见 [CTL-02](./02-queueing-for-controllers.md) 第 5.1 节。

### 5.2 【公开事故】GitHub 2018-10-21：43 秒的分区触发跨区域切主

GitHub 的复盘由 Jason Warner 发布[[7]](https://github.blog/news-insights/company-news/oct21-post-incident-analysis/)。UTC 22:52，更换故障的 100G 光设备的例行维护，使美国东海岸网络枢纽与东海岸主数据中心之间失去连接；连接在 43 秒后恢复，但这次短暂中断引发了一连串事件，导致 24 小时 11 分钟的服务降级。

GitHub 用 Orchestrator 管理 MySQL 集群拓扑和自动故障转移，它基于 Raft 达成共识。网络分区期间，原本在主数据中心活跃的 Orchestrator 按 Raft 进入领导者退选；美国西海岸数据中心与美国东海岸公有云中的 Orchestrator 节点组成了多数派，开始把集群的写入切到西海岸。连接恢复后，应用层立即把写流量导向西海岸的新主库[[7]](https://github.blog/news-insights/company-news/oct21-post-incident-analysis/)。东海岸的数据库里有一小段写入没有复制到西海岸，两边都有对方没有的写入，主库无法安全地切回东海岸。到 23:02，工程师确认大量数据库集群的拓扑处于意外状态。之后的恢复包括从备份恢复、同步两地副本、回到原拓扑、处理积压任务；恢复阶段积压了超过 500 万个 webhook 事件和 8 万个 Pages 构建[[7]](https://github.blog/news-insights/company-news/oct21-post-incident-analysis/)。

对照回路要素：传感器是 Orchestrator 节点之间以及与数据库之间的连通性，扰动是 43 秒的网络分区；控制器按配置正确地做了决定，复盘原文写的是 Orchestrator 的动作符合配置，尽管应用层无法支持这种拓扑变化[[7]](https://github.blog/news-insights/company-news/oct21-post-incident-analysis/)；执行器是跨区域提升主库，这个动作一旦让新写入落地就难以撤销。复盘没有给出 Orchestrator 的检测阈值和用时，所以无法判断驻留时间设了多长；能确定的是，切主在 43 秒的中断期间就已开始，连接一恢复，应用层立即把写流量导向西海岸的新主库，一个几乎不可逆的动作就此落地。降级时长是扰动时长的约 2,025 倍。

GitHub 的第一条改进项是调整 Orchestrator 配置，禁止跨区域边界提升主库；复盘的说法是区域内的领导者选举通常是安全的，突然引入的跨国时延是这次事故的一个主要促成因素，这是此前没有见过这种规模内部网络分区时的涌现行为[[7]](https://github.blog/news-insights/company-news/oct21-post-incident-analysis/)。这条改进没有改传感器，也没有改阈值，它缩小了执行器的动作范围。用第 4 章的语言说，动作越难撤销，越需要更长的驻留时间或更窄的动作范围；这里选择的是后者。

### 5.3 【示意】利用率感知的负载均衡把流量吸进弃载区

以下场景取自 SRE Workbook 用虚构公司 Dressy 构造的案例，数字为原书算例[[11]](https://sre.google/workbook/managing-load/)。

Dressy 的应用部署在三个区域，一天开始时三个集群都稳定在 90 RPS。10:46 三个区域的流量开始上涨，11:00 区域 A 先于 B、C 达到 120 RPS，11:10 区域 A 涨到 400 RPS，B 和 C 跌到 40 RPS，负载均衡停在这个状态，打到 A 的请求大多返回 503。

原因是两个控制器互相改变了对方的信号。负载均衡是利用率感知的，它读取容器的 CPU 利用率估算每个区域的满载程度。当周早些时候团队打开了弃载：CPU 达到某个阈值时，服务器对新请求直接返回错误。区域 A 先到达阈值，开始拒绝 10%、20%、50% 的请求，这期间 CPU 保持不变。在负载均衡看来，每多拒绝一个请求，每个请求的 CPU 成本就低一点；区域 A 在 80% CPU（弃载上限）下服务 240 RPS，而 B 和 C 只服务 120 RPS，A 看起来效率高得多，负载均衡便把更多请求送过去。负载均衡并不知道那些高效的请求其实是错误[[11]](https://sre.google/workbook/managing-load/)。

Workbook 给出的修正是让负载均衡把错误请求计为 120% 的 CPU 利用率（任何超过 100 的数都可以），区域 A 立刻显得过载，请求会分散到 B 和 C[[11]](https://sre.google/workbook/managing-load/)。按回路要素读，这是给传感器补上它漏掉的那一维；Workbook 的其他建议包括检测反馈回路、让各个负载管理系统的紧急停止开关可以协同触发[[11]](https://sre.google/workbook/managing-load/)。负载均衡、弃载、自动扩缩各自都是负反馈控制器，叠在一起时，只要其中一个的执行器改变了另一个的传感器读数，整体就可能变成正反馈。

## 第 6 章 · Runbook：把出问题的回路画出来，再逐段量

以下阈值是起点建议，按服务的基线调整。命令里的名字、命名空间和管理端口都是示例，以实际配置为准。

- [ ] **1. 画回路**：对出问题的自动化写下五个要素和设定值，例如 `kubectl get hpa <name> -o yaml` 读出目标指标、`minReplicas`、`maxReplicas` 和 `behavior`。写不出传感器的完整链路（谁采集、多久一次、窗口多长）时，先补这一段，后面各条都依赖它。
- [ ] **2. 量感知时延**：`kubectl get --raw "/apis/metrics.k8s.io/v1beta1/namespaces/<ns>/pods" | jq '.items[] | {name: .metadata.name, timestamp, window}'`，资源指标 API 的样本覆盖区间是 `[timestamp-window, timestamp]`。当前时间与 `timestamp` 之差超过 2 个 HPA 同步周期（默认 30 s），按传感器滞后处理，先修采集链路。
- [ ] **3. 算回路总时延**：把采集周期、同步周期、调度与镜像拉取、应用启动、就绪探针 `periodSeconds × successThreshold` 相加，再除以控制周期得到 $`d`$。$`d \ge 2`$ 而控制器每拍纠正全部偏差时，检查它有没有把在途动作（未就绪副本、已下发未生效的配置）算进当前状态。
- [ ] **4. 看动作历史**：`kubectl describe hpa <name>` 的事件，或 PromQL `changes(kube_horizontalpodautoscaler_status_desired_replicas{namespace="<ns>",horizontalpodautoscaler="<name>"}[1h])`。一小时内变化超过 8 次、且方向交替，按振荡处理：先延长稳定窗口或收窄速率策略，再查时延和增益。
- [ ] **5. 核对传感器方向**：把扩缩所用的指标与一个饱和度指标（线程池占用、在途请求数、排队时延）画在同一张图上。前者下降而后者上升，说明传感器读数与负载压力反向，立即冻结缩容（第 8 条），再换信号或增加信号。
- [ ] **6. 核对死区与噪声**：取扩缩指标最近 1 小时的标准差 $`\sigma`$。目标值乘以容忍度小于 $`2\sigma`$ 时，噪声会频繁越过死区，调宽容忍度或改用平滑过的指标；大于 $`3\sigma`$ 且业务有余量问题时，再考虑收窄。
- [ ] **7. 核对限幅与配额**：确认 `maxReplicas` 乘以单副本资源不超过命名空间配额和节点池上限，确认扩容策略在 60 s 内能达到的副本数覆盖最大突增。自动扩缩组或 `maxReplicas` 被未就绪实例占满时，先清理坏实例，再看执行链路（第 11 条）。
- [ ] **8. 人工接管**：自动扩缩自身在加重故障时，冻结缩容：`kubectl patch hpa <name> --type merge -p '{"spec":{"behavior":{"scaleDown":{"selectPolicy":"Disabled"}}}}'`，必要时手动设置副本数。记录接管时间和恢复条件，故障解除后恢复原策略。
- [ ] **9. 查异常摘除**：`curl -s http://127.0.0.1:9901/stats | grep outlier_detection`。`ejections_active` 接近集群规模的 10%，或 `ejections_overflow` 在增长，说明摘除已触到 `max_ejection_percent` 上限，问题更可能是系统性的，按依赖或容量故障处理；同时看 `lb_healthy_panic` 是否在增长，增长说明负载均衡已进入 panic 模式[[22]](https://www.envoyproxy.io/docs/envoy/latest/configuration/upstream/cluster_manager/cluster_stats)。
- [ ] **10. 查健康检查抖动**：HAProxy 用 `echo "show stat" | socat stdio <stats socket>`，看 `chkfail`（失败检查数）和 `chkdown`（UP 到 DOWN 的次数）[[23]](https://docs.haproxy.org/3.2/management.html)。单台服务器一小时内 `chkdown` 超过 3 次而它承载的请求错误率不高，按健康检查误报处理，先调高 `fall` 或拉长 `inter`，再查网络。
- [ ] **11. 查执行链路**：扩容、摘除、推送这类动作背后的服务（装机、调度、配置分发）也是被控对象。控制器一次下发的动作量超过执行链路压测过的最大值时，这是 Slack 事故里扩容压垮 provision-service 的模式；先给执行器限速，再继续扩容。
- [ ] **12. 列出不可逆动作**：跨区域切主、删除数据、全局配置推送这类难以撤销的动作，驻留时间至少长于常见瞬态（参考网络抖动、GC 停顿、部署窗口的持续时间），或者收窄动作范围、加人工确认点。复盘时把这条写进行动项。

## 延伸阅读

- 📎 [CTL-02｜控制论底座｜排队论给控制器的约束：利特尔定律、利用率拐点、尾延迟放大与滞后信号](./02-queueing-for-controllers.md)：传感器该量什么，排队时延为什么比 CPU 利用率更早反映过载。
- 📎 [CTL-03｜控制论底座｜亚稳态故障：触发与维持效应、迟滞环、重试放大与恢复所需的降载深度](./03-metastable-failures.md)：正反馈回路的完整模型，迟滞在故障态里的样子。
- 📎 [CTL-04｜控制论底座｜控制器振荡与稳定性：采样周期、PID 与积分饱和、抖动抑制与多控制器互扰](./04-oscillation-stability.md)：本篇离散模型的展开，以及多个控制器耦合时怎么分离时间尺度。
- 📎 [CTL-08｜过载与准入｜熔断与异常摘除的动态行为：半开探测、恢复振荡、摘除上限与负载均衡联动](./08-circuit-breaker-outlier.md)：Envoy 异常摘除和 panic 阈值的动态行为。
- 📎 [CTL-09｜伸缩与编排｜自动扩缩控制环：HPA 算法与稳定窗口、KEDA 事件驱动、节点扩缩时延与冷启动](./09-autoscaling-loops.md)：HPA 时延链路的完整构成和节点扩缩时延。
- 📎 [CTL-12｜伸缩与编排｜协调循环与自动化爆炸半径：选主、reconcile 风暴、级联驱逐与速率护栏](./12-reconcile-automation-blast-radius.md)：限幅和速率护栏在自动化爆炸半径上的应用。
- 📎 [SRE-18｜云原生｜Kubernetes 时代的 SRE：控制循环、声明式与工作负载生命周期](https://zyaochen.github.io/sre-runbook/18-kubernetes-sre/)：声明式与控制循环的思想，本篇讲回路要素与时延增益。
- 📎 [SRE-10｜地基｜容量与过载：排队论、利用率与压测](https://zyaochen.github.io/sre-runbook/10-capacity-overload/)：容量目标与压测方法，死区与限幅依赖这里的余量。
- 📎 [NET-03｜基础｜TCP 传输与拥塞控制：握手挥手、BDP、重传、CUBIC 与 BBR](https://zyaochen.github.io/sre-network/03-tcp-congestion/)：TCP 拥塞控制的协议细节。
- 📎 [OBS-09｜时序与高基数｜时序查询算术与慢查询治理：rate/increase 窗口盲区、子查询扫描放大、Recording Rule 分层与规则评估延迟](https://zyaochen.github.io/sre-observability/09-promql-recording-burnrate/)：聚合窗口与规则评估延迟，即传感器一侧的时延。

## 参考文献

[1] Kubernetes Documentation. Controllers (2026) [https://kubernetes.io/docs/concepts/architecture/controller/](https://kubernetes.io/docs/concepts/architecture/controller/)

[2] Van Jacobson. Congestion Avoidance and Control. ACM SIGCOMM (1988) [https://doi.org/10.1145/52324.52356](https://doi.org/10.1145/52324.52356)

[3] Kubernetes SIGs. metrics-server README (2026) [https://github.com/kubernetes-sigs/metrics-server](https://github.com/kubernetes-sigs/metrics-server)

[4] Kubernetes Documentation. Horizontal Pod Autoscaling (2026) [https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/](https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/)

[5] HAProxy Technologies. HAProxy Configuration Manual, version 3.2 (2026) [https://docs.haproxy.org/3.2/configuration.html](https://docs.haproxy.org/3.2/configuration.html)

[6] Laura Nolan. Slack's Outage on January 4th 2021. Slack Engineering (2021) [https://slack.engineering/slacks-outage-on-january-4th-2021/](https://slack.engineering/slacks-outage-on-january-4th-2021/)

[7] Jason Warner. October 21 post-incident analysis. The GitHub Blog (2018) [https://github.blog/news-insights/company-news/oct21-post-incident-analysis/](https://github.blog/news-insights/company-news/oct21-post-incident-analysis/)

[8] Karl Johan Åström, Richard M. Murray. Feedback Systems: An Introduction for Scientists and Engineers, Chapter 1: Introduction. Princeton University Press (2008; online v2.11b, 2012) [https://www.cds.caltech.edu/~murray/books/AM08/pdf/am08-intro_28Sep12.pdf](https://www.cds.caltech.edu/~murray/books/AM08/pdf/am08-intro_28Sep12.pdf)

[9] Joseph L. Hellerstein, Yixin Diao, Sujay Parekh, Dawn M. Tilbury. Feedback Control of Computing Systems. Wiley-IEEE Press (2004) [https://www.wiley.com/en-us/Feedback+Control+of+Computing+Systems-p-9780471266372](https://www.wiley.com/en-us/Feedback+Control+of+Computing+Systems-p-9780471266372)

[10] Colm MacCárthaigh. Reliability, constant work, and a good cup of coffee. Amazon Builders' Library (2021) [https://aws.amazon.com/builders-library/reliability-and-constant-work/](https://aws.amazon.com/builders-library/reliability-and-constant-work/)

[11] Google. The Site Reliability Workbook, Chapter 11: Managing Load (online edition, 2018) [https://sre.google/workbook/managing-load/](https://sre.google/workbook/managing-load/)

[12] Envoy Project. Outlier detection (latest docs, 2026) [https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/outlier](https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/outlier)

[13] Envoy Project. config.cluster.v3.OutlierDetection (latest docs, 2026) [https://www.envoyproxy.io/docs/envoy/latest/api-v3/config/cluster/v3/outlier_detection.proto](https://www.envoyproxy.io/docs/envoy/latest/api-v3/config/cluster/v3/outlier_detection.proto)

[14] M. Allman, V. Paxson, E. Blanton. RFC 5681: TCP Congestion Control (2009) [https://www.rfc-editor.org/rfc/rfc5681](https://www.rfc-editor.org/rfc/rfc5681)

[15] V. Paxson, M. Allman, J. Chu, M. Sargent. RFC 6298: Computing TCP's Retransmission Timer (2011) [https://www.rfc-editor.org/rfc/rfc6298](https://www.rfc-editor.org/rfc/rfc6298)

[16] Prometheus Authors. Alerting rules (latest docs, 2026) [https://prometheus.io/docs/prometheus/latest/configuration/alerting_rules/](https://prometheus.io/docs/prometheus/latest/configuration/alerting_rules/)

[17] Kubernetes Autoscaler. Cluster Autoscaler FAQ (2026) [https://github.com/kubernetes/autoscaler/blob/master/cluster-autoscaler/FAQ.md](https://github.com/kubernetes/autoscaler/blob/master/cluster-autoscaler/FAQ.md)

[18] Kubernetes Documentation. Pod v1 API reference: Probe (2026) [https://kubernetes.io/docs/reference/kubernetes-api/workload-resources/pod-v1/](https://kubernetes.io/docs/reference/kubernetes-api/workload-resources/pod-v1/)

[19] Envoy Project. Panic threshold (latest docs, 2026) [https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/load_balancing/panic_threshold](https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/load_balancing/panic_threshold)

[20] Envoy Project. config.core.v3.HealthCheck (latest docs, 2026) [https://www.envoyproxy.io/docs/envoy/latest/api-v3/config/core/v3/health_check.proto](https://www.envoyproxy.io/docs/envoy/latest/api-v3/config/core/v3/health_check.proto)

[21] C. Villamizar, R. Chandra, R. Govindan. RFC 2439: BGP Route Flap Damping (1998) [https://www.rfc-editor.org/rfc/rfc2439](https://www.rfc-editor.org/rfc/rfc2439)

[22] Envoy Project. Cluster manager statistics (latest docs, 2026) [https://www.envoyproxy.io/docs/envoy/latest/configuration/upstream/cluster_manager/cluster_stats](https://www.envoyproxy.io/docs/envoy/latest/configuration/upstream/cluster_manager/cluster_stats)

[23] HAProxy Technologies. HAProxy Management Guide, version 3.2 (2026) [https://docs.haproxy.org/3.2/management.html](https://docs.haproxy.org/3.2/management.html)

[24] Kubernetes SIGs. metrics-server v0.9.1 source: cmd/metrics-server/app/options/options.go (2026) [https://github.com/kubernetes-sigs/metrics-server/blob/v0.9.1/cmd/metrics-server/app/options/options.go](https://github.com/kubernetes-sigs/metrics-server/blob/v0.9.1/cmd/metrics-server/app/options/options.go)

[25] Kubernetes SIGs. metrics-server v0.9.1 manifests: manifests/base/deployment.yaml (2026) [https://github.com/kubernetes-sigs/metrics-server/blob/v0.9.1/manifests/base/deployment.yaml](https://github.com/kubernetes-sigs/metrics-server/blob/v0.9.1/manifests/base/deployment.yaml)

---

[目录](./README.md) · 下一篇：[CTL-02｜控制论底座｜排队论给控制器的约束：利特尔定律、利用率拐点、尾延迟放大与滞后信号](./02-queueing-for-controllers.md)
