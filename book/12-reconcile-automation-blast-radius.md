# CTL-12｜伸缩与编排｜协调循环与自动化爆炸半径：选主、reconcile 风暴、级联驱逐与速率护栏

> **一句话**：协调循环每一轮都把期望状态和观测状态求差，再把差集交给执行器；它不记得上一轮做过什么，所以能从任意故障里恢复，也会把一次错误输入算出的差集忠实执行到底。自动化的爆炸半径由差集有多大、执行器多快、谁能在中途叫停三件事决定，选主、驱逐速率、比例上限和人工确认点都是在给这三件事设边界。
>
> 🎯 **这篇文档解决什么问题**：线上常见几个反直觉现象。控制器每轮都返回成功，API Server 上却多出每秒几百次写入，工作队列的指数退避一次也没触发；控制器开了 Lease 选主，切主时仍有一笔删除在新主上任后才落地；按第 3.3 节的示意算例，一个 200 台节点的可用区失联 109 台时，15 分钟内会驱逐 1,680 个 Pod，失联 110 台时反而只驱逐 180 个；自动同步打开了防空集保护，上游清单被截成 1 条时，近 2,000 个对象照样被删。
>
> 使用方式：第 1 章讲协调循环的结构、退避只管失败路径，以及成功路径上的自触发风暴；第 2 章算 Lease 选主的最坏余量和旧主写入怎么挡；第 3 章拆节点生命周期控制器的驱逐速率档位和中断预算；第 4 章给比例上限、限速、单元分批、原地停住和人工确认的算术；第 5 章是三起公开事故和一个示意场景。值班排障可直接翻到第 6 章。文中公开资料核对于 2026 年 12 月，Kubernetes 行为以当时的官方文档和主干源码为准。

## 导读 · 先给结论

- **退避只保护失败路径**：client-go 默认控制器限速器对单个对象做 5 ms 起翻倍、封顶 1000 s 的退避[[6]](https://github.com/kubernetes/client-go/blob/master/util/workqueue/default_rate_limiters.go)，但 controller-runtime 在 Reconcile 成功返回时调用 Forget 清零计数[[4]](https://github.com/kubernetes-sigs/controller-runtime/blob/main/pkg/internal/controller/controller.go)。控制器每轮都往对象上写一个会变的值时，写入经 Watch 回到自己，形成没有任何退避的循环；示意算例里 8 个 worker、每轮 25 ms，就是 320 次写/s。
- **Lease 选主不提供围栏，默认参数的最坏余量是 3 s**：client-go 选主库在源码注释里写明不保证只有一个客户端以主的身份行事[[12]](https://github.com/kubernetes/client-go/blob/master/tools/leaderelection/leaderelection.go)。按核心组件默认的 15 s、10 s、2 s 推算，旧主最晚在第 12 s 放弃，候选者最早第 15 s 接管；旧主在放弃前决定的写入只要被耽搁超过 3 s，就会落进新主的任期。
- **驱逐速率在失联比例 55% 处反向切档**：节点控制器平时每秒最多驱逐 0.1 台节点，可用区内失联比例达到 0.55 时，大于 50 台的区降到 0.01 台/s，小区直接停止[[16]](https://kubernetes.io/docs/concepts/architecture/nodes/)[[14]](https://kubernetes.io/docs/reference/command-line-tools-reference/kube-controller-manager/)。示意算例里 200 台的区失联 109 台和 110 台只差 1 台，15 分钟内被驱逐的 Pod 分别是 1,680 个和 180 个。
- **限速限的是速度，比例上限限的是范围**：2,000 个对象、上游输入被截成 1 条的示意场景里，1 个/s 的令牌桶到第 240 s 人工介入时已删掉 250 个，只是把删光的时间拉到 33 min 9 s；单轮删除超过 5% 就拒绝执行并停在原地，删除数是 0。Argo CD 的空集保护只拦完全为空的目标集[[24]](https://argo-cd.readthedocs.io/en/stable/user-guide/auto_sync/)，挡不住截断。
- **公开事故里，空输入被当成全部或默认值是反复出现的触发器**：Google SRE 书记录的退役自动化把空集解释为所有机器，几分钟内擦掉了 CDN 全部机器的磁盘[[28]](https://sre.google/sre-book/automation-at-google/)；Cloudflare 2026-02-20 的清理子任务把不带值的查询参数读成全部 BYOIP 前缀，50 分钟里撤回 1,100 个前缀后才被人工终止[[29]](https://blog.cloudflare.com/cloudflare-outage-february-20-2026/)；Google Cloud 2024 年披露的 GCVE 事故中，留空的参数落入 1 年默认期限，到期后私有云被自动删除[[30]](https://cloud.google.com/blog/products/infrastructure/details-of-google-cloud-gcve-incident)。

本篇落在全书的执行与爆炸半径维度，同时用到另外三个：缓存视图的陈旧与选主依赖本地计时，属于信号与时延；自触发循环和多个控制器抢同一批对象，属于增益与稳定；比例上限、原地停住和人工确认点属于护栏与回退。回路五要素见 [CTL-01](./01-feedback-loop-anatomy.md)，多控制器互扰见 [CTL-04](./04-oscillation-stability.md)，API Server 一侧的 List 风暴、优先级与公平性和工作队列限速见 [CTL-11](./11-k8s-control-plane-overload.md)，配置推送的分阶段与最后已知良好版本见 [CTL-13](./13-config-push-poison-pill.md)。控制循环的方法论见 [SRE-18](https://zyaochen.github.io/sre-runbook/18-kubernetes-sre/)。

![错误输入经差集放大成全量动作，护栏要卡在执行之前](assets/12-reconcile-automation-blast-radius/fig-01.svg)

| 章节 | 回答的线上问题 | 核心机制 | 首选工具 |
|---|---|---|---|
| 第 1 章 · 协调循环与自触发 | 没有报错，API 写入量为什么一直很高；缓存旧了会出什么事 | 水平触发、退避只管失败、Forget、generation 过滤、三种视图失真 | `controller_runtime_reconcile_total`、`workqueue_*` 指标 |
| 第 2 章 · 选主与旧主写入 | 开了选主为什么还会有两个实例同时动手 | Lease 三参数、最坏余量、乐观并发、代际号 | `kubectl get lease -o yaml` |
| 第 3 章 · 级联驱逐与中断预算 | 大面积失联时驱逐多快，什么时候停 | 0.1 与 0.01 台/s、0.55 阈值、PDB 取整与 429 | `node_collector_*` 指标、`kubectl get pdb` |
| 第 4 章 · 自动化的安全设计 | 上游给了空集或截断的清单，怎样让控制器不动手 | 比例上限、限速、单元分批、fail-static、干跑与确认 | `dryRun=All`、Argo CD 同步选项、`calc/12.py` |
| 第 5 章 · 典型故障与公开事故 | 真实系统里这些边界怎么被突破 | 空参数、空集、留空的默认值、阈值下方的级联 | Cloudflare、Google 复盘与一个示意场景 |
| 第 6 章 · Runbook | 风暴、误删、驱逐失控时先做什么 | 12 条检查项 | kubectl、PromQL、GitOps 工具 |

## 第 1 章 · 协调循环：水平触发、差集与成功路径上的盲区

协调循环的可靠来自它不依赖历史，它的危险也来自这里：控制器只相信眼前的期望和观测，两者之一错了，差集就错了，执行器照做。

### 1.1 期望、观测与差集

Burns、Grant、Oppenheimer、Brewer 和 Wilkes 回顾 Borg、Omega 到 Kubernetes 的演进时，把协调循环描述为：控制器比较期望状态（例如有多少个 Pod 应当匹配某个标签选择器）和观测状态（实际找得到多少个），然后采取动作让两者收敛；因为所有动作都基于观测而非状态图，控制器失败或重启后只需从停下的地方接着做[[1]](https://static.googleusercontent.com/media/research.google.com/en//pubs/archive/44843.pdf)。Kubernetes 文档用恒温器打比方：设定温度是期望状态，室温是当前状态，控制器开关设备让当前状态靠近期望状态[[2]](https://kubernetes.io/docs/concepts/architecture/controller/)。

社区的控制器编写指南把这条原则写成一句话：水平驱动，而不是边沿驱动[[3]](https://github.com/kubernetes/community/blob/master/contributors/devel/sig-api-machinery/controllers.md)。控制器可能停了不确定的一段时间才重新运行，看到某个标记为 `true` 时，不能假定自己看到了它从 `false` 变成 `true` 的那一刻，Watch 同样有这个问题。把一轮协调写成集合运算：

$$
\Delta_{+} = D \setminus O, \qquad \Delta_{-} = O \setminus D
$$

$`D`$ 是期望集合，$`O`$ 是观测集合，$`\Delta_{+}`$ 要创建，$`\Delta_{-}`$ 要删除或驱逐。这个式子说明了两件事。第一，单轮动作量的上限是 $`|O|`$：只要 $`D`$ 变成空集，$`\Delta_{-}`$ 就是全部现存对象。第二，$`O`$ 来自本地缓存，缓存还没填满时 $`O`$ 偏小，若控制器用“期望里没有”来推出“现实里该删”，同样会算错。指南对后者有专门提醒：用期望状态中对象的缺席表示当前状态里的东西该删时，确认观测代码没有缺陷，例如在缓存填满之前就动手[[3]](https://github.com/kubernetes/community/blob/master/contributors/devel/sig-api-machinery/controllers.md)。

### 1.2 失败重试与退避：只在报错时生效

client-go 默认的控制器限速器由两部分取最大值[[6]](https://github.com/kubernetes/client-go/blob/master/util/workqueue/default_rate_limiters.go)：按对象计数的指数退避，基数 5 ms、上限 1000 s；全队列共享的令牌桶，每秒 10 个、突发 100 个。第 $`k`$ 次连续失败（$`k`$ 从 0 起）后的等待是：

$$
d_k = \min\left(1000\ \text{s},\ 0.005 \times 2^{k}\ \text{s}\right)
$$

按 `calc/12.py` 复算，前 8 次依次是 5、10、20、40、80、160、320、640 ms；$`k = 17`$ 时 655.36 s，$`k = 18`$ 起封顶 1000 s。前 18 次退避累计 1310.715 s，约 21.8 min，之后每 1000 s 重试一次。共享令牌桶管的是另一种情形：1,000 个对象同时失败重新入队，前 100 个立即放行，其余按每秒 10 个放，最后一个要等 90 s。controller-runtime 主干默认启用自带的优先级队列，这时默认限速器只有按对象的指数退避（同样是 5 ms 到 1000 s），没有这个共享令牌桶[[5]](https://github.com/kubernetes-sigs/controller-runtime/blob/main/pkg/controller/controller.go)。

controller-runtime 对 Reconcile 的三种返回分别处理[[4]](https://github.com/kubernetes-sigs/controller-runtime/blob/main/pkg/internal/controller/controller.go)：返回错误时按限速器重新入队（`TerminalError` 除外，只计数不重试）；返回 `RequeueAfter` 时先 Forget 再按指定延迟入队；无错误返回时调用 Forget，源码注释写的是“这样它在下一次变化之前不会再被入队”。每个控制器默认只有 1 个并发 worker（`MaxConcurrentReconciles` 默认 1）[[5]](https://github.com/kubernetes-sigs/controller-runtime/blob/main/pkg/controller/controller.go)，工作队列保证同一个对象不会同时被两个 worker 处理[[3]](https://github.com/kubernetes/community/blob/master/contributors/devel/sig-api-machinery/controllers.md)。

由此得出一条容易被忽略的结论：退避的输入是错误，不是“动作多”。一个持续成功、持续做事的控制器，在工作队列这一层没有任何减速机制。工作队列各项指标与 API Server 侧的限流在 [CTL-11](./11-k8s-control-plane-overload.md) 展开。

### 1.3 自触发：成功路径上的风暴

最常见的成功路径风暴是控制器自己触发自己。控制器在每轮末尾把“上次检查时间”、心跳计数或一段会变化的摘要写回对象的 status 或注解；这次写入让 API Server 递增 `resourceVersion`，Watch 把 Update 事件送回同一个控制器，对象重新入队；因为上一轮是成功返回，计数已被 Forget 清零，下一轮立即开始。

![每轮都写回一个会变的值，协调器会自己触发自己](assets/12-reconcile-automation-blast-radius/fig-02.svg)

设一次写回加事件回传耗时 $`T_{rt}`$，worker 数为 $`W`$，受管对象数 $`M \ge W`$。每个 worker 一直有活干，写入速率和每个对象被重复处理的周期是：

$$
Q = \frac{W}{T_{rt}}, \qquad T_{\text{obj}} = \frac{M \cdot T_{rt}}{W}
$$

示意参数 $`T_{rt} = 25`$ ms、$`M = 500`$：默认 1 个 worker 时 40 次写/s（每分钟 2,400 次），每个对象每 12.5 s 被处理一遍；把并发调到 8，变成 320 次写/s（每分钟 19,200 次），每个对象每 1.5625 s（约 1.56 s）一遍。这些写入都没有业务意义，却和正常写入共享 API Server 的配额和 etcd 的写带宽。

切断它有两层手段，controller-runtime 的谓词文档写清了前提[[7]](https://github.com/kubernetes-sigs/controller-runtime/blob/main/pkg/predicate/predicate.go)：

1. `GenerationChangedPredicate` 丢弃 `metadata.generation` 没变的 Update 事件。对自定义资源，generation 在 spec 变化时递增；status 没有建模为子资源时，改 status 也会递增；作为子资源更新的 status 不递增。所以这个谓词要和 CRD 的 status 子资源一起用才有效。
2. 谓词有例外：并非所有 API 都只在改 spec 时递增 generation，例如 Deployment 改注解也会递增。依赖谓词的同时，从源头上只在状态真正变化时才写 status，不写时间戳类的易变字段；需要周期性复查时用 `RequeueAfter` 显式排期。

线上判别很直接：`controller_runtime_reconcile_total{result="success"}` 的速率[[13]](https://github.com/kubernetes-sigs/controller-runtime/blob/main/pkg/internal/controller/metrics/metrics.go)除以受管对象数，若每个对象被成功协调的频率远高于它的 spec 变化频率，而这些对象的 spec 并没有在变，基本就是自触发。上面的示意算例里，8 个 worker 时每个对象每 1.5625 s 被处理一遍，即每秒 0.64 次，1 个 worker 时每 12.5 s 一遍，都低于每秒 1 次，所以判别阈值不能定在 1。

### 1.4 缓存视图的三种失真

即使没有自触发，控制器看到的 $`O`$ 也只是 API Server 历史的一个异步投影。Sun 等人在 OSDI 2022 发表的 Sieve 对控制器施加三类扰动：中间态（两步操作之间崩溃）、陈旧态（看到过去的集群状态）、未观测态（错过某些状态转换），在 10 个常用控制器里找到 46 个严重的安全与活性缺陷，其中 35 个得到确认、22 个已修复，误报率 3.5%[[8]](https://www.usenix.org/system/files/osdi22-sun.pdf)。

论文里陈旧态的例子直接对应爆炸半径：用户先关掉一个 MongoDB 集群，再创建同名新集群；控制器经历一次“时间旅行”，看到删除时间戳打在已被删掉的旧集群上，于是把新建的集群也关掉了。论文的结论是控制器应当检查集群的 UID，不能只看名字[[8]](https://www.usenix.org/system/files/osdi22-sun.pdf)。同一篇论文也重申，控制器被期望设计成水平触发系统，因为它们按设计不会观测到每一次状态变化。

![控制器从缓存看到的状态有三种失真](assets/12-reconcile-automation-blast-radius/fig-03.svg)

三种失真各对应一类防护：中间态靠每一步幂等、可重入；陈旧态靠 UID 与 `resourceVersion` 前置条件，让 API Server 在对象已不是你看到的那个时拒绝请求（第 2.3 节）；未观测态靠只按当前状态决策，需要“看见过某个状态”的逻辑，把这个事实写进 status 里，指南给的做法是记录本次决策所依据的信息[[3]](https://github.com/kubernetes/community/blob/master/contributors/devel/sig-api-machinery/controllers.md)。

## 第 2 章 · 多副本选主：Lease、续约时序与旧主的最后一次写

选主把“同一时刻只有一个实例在动手”从大概率事件变成了更大概率的事件，但在默认参数下，安全余量只有几秒。

### 2.1 Lease 与三个参数

Kubernetes 用 `coordination.k8s.io` 组的 Lease 对象做节点心跳和组件选主，kube-controller-manager 和 kube-scheduler 的高可用部署里，只有一个实例处于活动状态，其他实例待命[[10]](https://kubernetes.io/docs/concepts/architecture/leases/)。Lease 的 spec 里有持有者 `holderIdentity`、获得时间 `acquireTime`、续约时间 `renewTime`，以及 `leaseTransitions`，即租约在持有者之间转手的次数[[11]](https://kubernetes.io/docs/reference/kubernetes-api/cluster-resources/lease-v1/)。

kube-controller-manager 的三个选主参数及默认值[[14]](https://kubernetes.io/docs/reference/command-line-tools-reference/kube-controller-manager/)：

- `--leader-elect-lease-duration`，默认 15 s：非主候选者在观察到一次续约后要等这么久才尝试接管，文档称这实际上是主被停住后多久会被替换的上限；
- `--leader-elect-renew-deadline`，默认 10 s：主在放弃之前尝试续约的时长，要小于租约时长；
- `--leader-elect-retry-period`，默认 2 s：两次尝试获取或续约之间的间隔。

controller-runtime 的 Manager 用同样的默认值[[15]](https://github.com/kubernetes-sigs/controller-runtime/blob/main/pkg/manager/internal.go)。client-go 在构造选主器时校验 $`L > D`$ 和 $`D > 1.2 R`$，1.2 是重试间隔的抖动系数[[12]](https://github.com/kubernetes/client-go/blob/master/tools/leaderelection/leaderelection.go)。

### 2.2 最坏余量：3 秒

client-go 的续约循环这样工作[[12]](https://github.com/kubernetes/client-go/blob/master/tools/leaderelection/leaderelection.go)：一次续约成功后，隔一个 $`R`$ 开始下一轮；这一轮每隔 $`R`$ 重试，持续 $`D`$ 仍未成功就放弃领导权。候选者一方只看本地时钟：自从观察到记录发生变化起，等满 $`L`$ 才能接管。以最后一次成功续约为 $`t = 0`$，旧主最晚在 $`D + R`$ 放弃，候选者最早在 $`L`$ 接管：

$$
M = L - (D + R)
$$

默认值代入，$`M = 15 - 12 = 3`$ s。源码注释从时钟速率的角度给了近似：能容忍的最快与最慢节点的时间流逝比约等于 $`L/D`$，例如想容忍某些节点的时钟走得快一倍，可以设 60 s 和 30 s[[12]](https://github.com/kubernetes/client-go/blob/master/tools/leaderelection/leaderelection.go)。把 $`R`$ 也算进去，默认值能容忍的速率比是 $`15 / 12 = 1.25`$，比按注释的近似 $`L/D = 15 / 10 = 1.50`$ 更紧。

3 s 余量要覆盖的不只是时钟。旧主在第 12 s 之前已经决定的写入，可能被一次垃圾回收停顿、容器 CPU 限流、虚拟机冻结或 API Server 排队耽搁。按“在最后一刻做出决定”的最坏情形，停顿 2 s 的写入在第 14 s 落地，仍在旧任期；停顿 5 s 落在第 17 s，进入新任期 2 s；停顿 10 s 和 20 s 分别进入 7 s 和 17 s。

![默认参数最坏只有 3 秒余量，停顿 5 秒的写入落进新任期](assets/12-reconcile-automation-blast-radius/fig-04.svg)

放长租约能扩大余量，代价是主真的崩溃时，候选者至少要等一个 $`L`$ 才能接管：

![租约放长换来余量，代价是主节点崩溃后接管变慢](assets/12-reconcile-automation-blast-radius/fig-05.svg)

30 s、20 s、4 s 这组把每个参数都翻倍，旧主最晚在第 24 s 放弃，余量只从 3 s 到 6 s，因为 $`D + R`$ 跟着变大，停顿 10 s 的写入仍会进入新任期 4 s；60 s、30 s、2 s 拉开 $`L`$ 与 $`D`$ 的比例，旧主最晚在第 32 s 放弃，余量到 28 s，停顿 10 s 的写入落在第 42 s，不再重叠，崩溃后的接管时间变成 60 s 以上。源码注释也提醒，对时钟速率差的容忍度与主的可用性成反比[[12]](https://github.com/kubernetes/client-go/blob/master/tools/leaderelection/leaderelection.go)。

放弃之后进程怎么办，也影响旧写入的窗口。kube-controller-manager 默认在失去领导权时记录日志并退出进程，主干源码里另有默认关闭的 alpha 恢复逻辑，开启后不退出、改由写入闸门拦住写请求[[25]](https://github.com/kubernetes/kubernetes/blob/master/cmd/kube-controller-manager/app/controllermanager.go)；controller-runtime 的 Manager 在失去领导权时向启动流程返回错误，让程序退出[[15]](https://github.com/kubernetes-sigs/controller-runtime/blob/main/pkg/manager/internal.go)。退出能停住后续动作，停不住已经发出、还没落地的那一笔。

### 2.3 旧主的写入怎么挡

client-go 选主库的包注释写明，它不保证只有一个客户端以主的身份行事，也就是不提供围栏[[12]](https://github.com/kubernetes/client-go/blob/master/tools/leaderelection/leaderelection.go)；社区编写指南也说，用了选主仍有可能（尽管概率很低）有多个副本同时活动[[3]](https://github.com/kubernetes/community/blob/master/contributors/devel/sig-api-machinery/controllers.md)。AWS Builders' Library 的说法更直接：分布式系统里无法保证恰好只有一个主，故障期间可能有零个或两个；检查锁与执行工作之间的垃圾回收停顿会导致错误行为；一个做错事又没人检查的主，爆炸半径很大[[17]](https://aws.amazon.com/builders-library/leader-election-in-distributed-systems/)。

所以防护放在写入的落点上，按落点分两类：

1. **写 Kubernetes 对象**：用乐观并发。更新时带上读到的 `resourceVersion`，对象在此期间被改过，API Server 返回 409 Conflict[[9]](https://kubernetes.io/docs/reference/using-api/api-concepts/)；删除时带 UID 和 `resourceVersion` 前置条件。新主已经动过的对象，旧主的陈旧写入会被拒绝。新主还没动过的对象，陈旧写入会成功，但下一轮协调会按当前状态纠正它，前提是这个动作可以被纠正。
2. **写外部系统**（云 API、负载均衡、DNS、数据库管理面）：外部系统不认识 `resourceVersion`。可行的做法有三种，按强度排列：外部系统支持条件写入时，把 Lease 的 `leaseTransitions` 当作代际号随请求带上，下游只接受不小于已见代际号的请求，这就是 [DATA-07](https://zyaochen.github.io/sre-data/07-clock-lease-fencing/) 讲的围栏令牌；不支持时，所有外部动作做成幂等（先查后建、带客户端幂等键）；对删除这类不可逆动作，执行前再确认一次距上次成功续约的剩余时间大于这次调用的超时。

client-go 主干源码里出现了 alpha 的写入闸门：选主器不在任期内时，经它包装的客户端发出的非安全方法请求会被拒绝，进行中的写入会被取消[[12]](https://github.com/kubernetes/client-go/blob/master/tools/leaderelection/leaderelection.go)。它在进程内工作，挡得住“放弃之后还在发”的请求，挡不住进程整体被冻结期间已经离开本机的请求，所以第 1、2 条仍然需要。

两个执行器竞争同一份外部状态的公开案例是 AWS 2025 年 10 月的 DynamoDB 事故：DNS Enactor 在三个可用区冗余且完全独立地运行，其中一个遇到异常延迟，它在开始应用时做的“本计划比已应用的更新”检查到写入时已经过时，一份旧得多的计划覆盖了区域端点上的新计划；另一个 Enactor 的清理流程随即删掉这份旧计划，区域端点的 IP 地址全部被移除[[36]](https://aws.amazon.com/message/101925/)。这里没有选主，但结构相同：检查与动作之间隔着一段不受控的延迟。完整分析见 [SRE-14](https://zyaochen.github.io/sre-runbook/14-data-plane-ha/)。

## 第 3 章 · 级联驱逐：节点生命周期控制器的速率档位与中断预算

节点驱逐是 Kubernetes 自带的最大执行器之一，一次动作搬走一整台机器上的 Pod。它的速率护栏设计得很细，细到差 1 台节点结果就差一个数量级。kubelet 按本机资源水线做的驱逐是另一套机制，见 [SYS-15](https://zyaochen.github.io/sre-system/15-kubelet-qos-eviction/)。

### 3.1 从失联到驱逐的时间链

节点控制器默认每 5 s 检查一次各节点状态[[16]](https://kubernetes.io/docs/concepts/architecture/nodes/)；节点失去响应超过 `--node-monitor-grace-period`（默认 50 s）后被标为不健康[[14]](https://kubernetes.io/docs/reference/command-line-tools-reference/kube-controller-manager/)，Ready 条件变为 Unknown，节点被打上 `node.kubernetes.io/unreachable` 一类的 NoExecute 污点。污点文档说明，控制面限制给节点添加新污点的速率，用来控制大量节点同时失联（例如网络中断）时触发的驱逐数量[[18]](https://kubernetes.io/docs/concepts/scheduling-eviction/taint-and-toleration/)。

Pod 这一侧，Kubernetes 自动为 `not-ready` 和 `unreachable` 两个污点加上 `tolerationSeconds=300` 的容忍，Pod 在问题被检测到后还会在节点上绑定 5 分钟；DaemonSet 的 Pod 对这两个污点的容忍不带时限，永远不会因此被驱逐。1.29 之后，基于污点的驱逐从节点控制器拆到独立的 taint-eviction-controller，可以用 `--controllers=-taint-eviction-controller` 单独关闭[[18]](https://kubernetes.io/docs/concepts/scheduling-eviction/taint-and-toleration/)。节点文档对应的说法是，节点控制器默认在把节点标为 Unknown 和提交第一个驱逐请求之间等 5 分钟[[16]](https://kubernetes.io/docs/concepts/architecture/nodes/)。

把这几段串起来（示意时间线，假定第一台节点在第 50 s 打上污点，之后每台按速率间隔排队）：第一批 Pod 在第 350 s 被驱逐，第 $`k`$ 台节点上的 Pod 在 $`350 + (k-1)/r`$ s 被驱逐，$`r`$ 是驱逐速率（台/s）。

### 3.2 速率档位与 55% 处的反向切档

节点文档的规则[[16]](https://kubernetes.io/docs/concepts/architecture/nodes/)：大多数情况下速率上限是 `--node-eviction-rate`，默认 0.1，即每 10 s 最多驱逐 1 台节点上的 Pod。控制器按可用区统计同一时刻不健康（Ready 为 Unknown 或 False）的节点比例，达到 `--unhealthy-zone-threshold`（默认 0.55）时降低速率：区内节点数不超过 `--large-cluster-size-threshold`（默认 50）时停止驱逐，否则降到 `--secondary-node-eviction-rate`（默认 0.01），即每 100 s 一台。参数说明补充了两点：阈值判定要求至少 3 个节点不 Ready；不分区的集群把整个集群当作一个区[[14]](https://kubernetes.io/docs/reference/command-line-tools-reference/kube-controller-manager/)。

另有两个边界[[16]](https://kubernetes.io/docs/concepts/architecture/nodes/)：多可用区集群里某个区的节点全部不健康时，按正常速率驱逐，因为分区部署的目的就是让负载在一个区整体失效时移到健康区；所有区都完全不健康时，控制器认为是控制面与节点之间的连接出了问题，不做任何驱逐。

![驱逐速率按区内失联比例分档，越过阈值反而放慢](assets/12-reconcile-automation-blast-radius/fig-06.svg)

这套设计的控制含义是：控制器用失联比例当作“是我看错了，还是机器真坏了”的判据。少量节点失联多半是机器问题，按正常速率迁走；半数以上同时失联，更可能是网络分区或控制面自己的问题，迁移不但救不了，还会把负载压到剩下的节点上，于是放慢或停住。

### 3.3 算例：差 1 台，驱逐量差 9 倍

示意参数：一个可用区 200 台节点，每台 30 个 Pod，网络分区持续 900 s（15 min），驱逐出去的 Pod 都调度到区内健康节点上。用 `calc/12.py` 复算：

- **失联 100 台（50.0%）与 109 台（54.5%）**：都低于 0.55，按 0.1 台/s。到第 900 s 已有 56 台节点上的 1,680 个 Pod 被驱逐；109 台的最后一批在第 1,430 s（23 min 50 s）驱逐完。这 1,680 个 Pod 落在剩下的 91 台上，每台从 30 个变成 48.46 个，是原来的 1.62 倍；109 台的 3,270 个 Pod 全部搬完时，每台 65.93 个，是 2.20 倍。
- **失联 110 台（55.0%）**：越过阈值，区内 200 台大于 50，降到 0.01 台/s。到第 900 s 只有 6 台节点上的 180 个 Pod 被驱逐，最后一批要到第 11,250 s（3 h 7 min 30 s）。两条曲线在第 350 s 都是 30 个；到第 450 s、600 s、750 s，失联 109 台时累计 330、780、1,230 个，失联 110 台时累计 60、90、150 个。
- **小区**：40 台的区失联 20 台（50.0%）时按正常速率，第 540 s 全部驱逐完；失联 22 台（55.0%）时停止驱逐。
- **多区**：三个区各 200 台，一个区整区失联时按 0.1 台/s，最后一批在第 2,340 s（39 min）；6,000 个 Pod 落到另外两个区的 400 台上，每台 45 个，是 1.50 倍，所以平时每台的负载要不高于 66.7% 才接得住。三个区全部失联时不驱逐。

![多失联 1 台，15 分钟内被驱逐的 Pod 从 1,680 个降到 180 个](assets/12-reconcile-automation-blast-radius/fig-07.svg)

109 台这一档最危险。分区内的 109 台机器多半还活着，只是控制面看不到；驱逐把它们的工作负载在 15 分钟内往 91 台健康节点上压了 62%。若健康节点因此出现内存压力、kubelet 心跳超时，被标为不健康，失联比例越过 55%，驱逐才降速，这时护栏是在损害发生之后才起作用。第 5.4 节把这个过程写成完整的示意场景。

对策按作用点分三类。一是容量：多区部署按“失去一个区后其余区每台承担 1.50 倍”预留，与 [CTL-10](./10-predictive-scaling-headroom.md) 的缓冲算术一致。二是延迟：有大量本地状态的工作负载可以显式设置更长的 `tolerationSeconds`，文档举的例子是 6000 s，用来赌分区会恢复、从而避免驱逐[[18]](https://kubernetes.io/docs/concepts/scheduling-eviction/taint-and-toleration/)。三是观测：节点生命周期控制器导出 `node_collector_zone_health`（各区健康节点百分比）、`node_collector_unhealthy_nodes_in_zone` 和 `node_collector_evictions_total`[[19]](https://github.com/kubernetes/kubernetes/blob/master/pkg/controller/nodelifecycle/metrics.go)，告警阈值放在 55% 之下，比如区健康度低于 70%，留出人工判断的时间。

### 3.4 自愿中断的预算：PDB、滚动更新与节点预算

节点失联属于非自愿中断，PodDisruptionBudget 挡不住，但这类中断会计入预算；直接删除 Deployment 或 Pod 也会绕过 PDB[[20]](https://kubernetes.io/docs/concepts/workloads/pods/disruptions/)。PDB 管的是走 Eviction API 的自愿中断：排空节点、自动缩容、合并节点。API Server 对驱逐请求的回应有三种[[21]](https://kubernetes.io/docs/concepts/scheduling-eviction/api-eviction/)：200 允许并删除 Pod；429 表示当前 PDB 不允许，稍后可以重试，也可能是 API 限流；500 表示配置错误，例如多个 PDB 选中同一个 Pod。文档还提醒，应用的新 Pod 一直进不了 Ready 时，驱逐 API 会一直只返回 429 或 500，直到有人介入。

三个和爆炸半径直接相关的细节：

- **百分比的取整方向不一致**：PDB 的 `minAvailable` 和 `maxUnavailable` 用百分比时都向上取整，7 个副本配 `minAvailable: 50%`，要求 4 个可用；文档特别指出，`maxUnavailable` 向上取整意味着实际中断数可以超过你写的百分比[[22]](https://kubernetes.io/docs/tasks/run-application/configure-pdb/)。Deployment 滚动更新的 `maxUnavailable` 由百分比换算时向下取整，默认 25%[[23]](https://kubernetes.io/docs/concepts/workloads/controllers/deployment/)。同样 7 个副本、同样写 25%，Deployment 一次最多停 1 个，PDB 却允许中断 2 个。
- **不健康 Pod 的驱逐策略**：`unhealthyPodEvictionPolicy` 自 1.31 起稳定，默认 `IfHealthyBudget`：Running 但未就绪的 Pod，只有在应用整体未受损（`currentHealthy` 不小于 `desiredHealthy`）时才能被驱逐。文档承认这对排空节点有负面影响，处于 CrashLoopBackOff 或报不出 Ready 的应用会挡住排空；`AlwaysAllow` 允许驱逐这类 Pod[[22]](https://kubernetes.io/docs/tasks/run-application/configure-pdb/)。PDB 设错的两个方向和节点预算的叠加，[SRE-18](https://zyaochen.github.io/sre-runbook/18-kubernetes-sre/) 第 7 章有展开。
- **执行器自己的速率**：Karpenter 的 NodePool 没有定义中断预算时，默认 `nodes: 10%`[[26]](https://karpenter.sh/docs/concepts/disruption/)，200 台的节点池一次最多自愿中断 20 台。Monzo 在 2020 年的文章里记录了没有速率上限的后果：VPA 打开 Auto 模式后，更新器开始驱逐需要调整的 Pod，数千个 Pod 被快速连续驱逐，没有任何速度限制；他们随后向上游贡献了可配置的驱逐速率限制。文章还指出 VPA 用的驱逐不遵守 Deployment 的滚动策略，可能同时驱逐某个服务的全部副本[[27]](https://monzo.com/blog/2020/10/19/autoscaling-monzo)。

PDB 是“每个应用最多少几个”，节点预算是“每次最多动几台”，驱逐速率是“每秒最多动几台”。三者各管一层，缺一层，那一层的范围就只受执行器自身吞吐限制。

## 第 4 章 · 自动化的安全设计：干跑、比例上限、原地停住与人工确认

前三章的护栏都由平台自带，参数已经替你选好。自己写的控制器、清理任务和运维脚本，执行器的速度通常只受 worker 数和下游吞吐限制，护栏要自己加。

### 4.1 空集与截断：差集最大的两种输入

由第 1.1 节的集合式，$`D`$ 为空时要删的是全部，$`D`$ 被截断时要删的是几乎全部。Argo CD 对前一种有默认保护：开启自动同步和自动清理（prune）时，没有任何目标资源的情况会被拦下，防止自动化或人为错误把应用清空，要允许空应用得显式设置 `allowEmpty`[[24]](https://argo-cd.readthedocs.io/en/stable/user-guide/auto_sync/)。自动同步默认也不删除 Git 里已经没有的资源，自动清理要单独打开[[24]](https://argo-cd.readthedocs.io/en/stable/user-guide/auto_sync/)。

这个保护只认“完全为空”。上游清单生成器出错只输出了 1 个资源、配置源只返回了第一页、过滤条件写错只命中一个命名空间，都是截断，空集保护一概放行。第 5 章的三起事故里，Cloudflare 的输入是“参数不带值”，Google 退役自动化的输入是空集，GCVE 的输入是一个留空的参数，它们的共同点是：输入在语法上合法，在语义上表示“全部”或“默认”。

### 4.2 四种护栏的算术

示意场景：控制器管理 2,000 个对象，上游输入被截成 1 条，控制器算出 1,999 个删除；无护栏时 16 个 worker、每次删除 50 ms，即 320 个/s；人从告警到暂停控制器需要 240 s。

- **无护栏**：6.25 s 删完，人到场时 1,999 个已经没了。
- **令牌桶，突发 10、每秒 1 个**：第 240 s 删了 250 个，占 12.50%；删光要 1,989 s（33 min 9 s）。限速把“几秒内全没”变成“半小时内全没”，给人留了窗口，范围没变。
- **单元分批**：2,000 个对象分成 10 个单元，每单元 200 个，第一波只动 1 个单元，观察一段时间再推进。最坏情况是第一波单元整单元删光，200 个，占 10.00%，与速率无关。
- **单轮比例上限 5%**：执行前比较计划删除数与现存对象数，超过 5%（这里是 100 个）就拒绝整轮、保持现状并告警。计划删除占 99.95%，删除数为 0。

令牌桶和单元分批在前 120 s 走同一条曲线：第 10 s、60 s、120 s 分别累计 20、70、130 个；单元分批在第 190 s 到 200 个后停住，令牌桶继续上升，第 600 s 为 610 个、第 1200 s 为 1,210 个，第 2000 s 时 1,999 个全部删完。

![限速只决定删光要多久，比例上限才把误删挡在 0](assets/12-reconcile-automation-blast-radius/fig-08.svg)

比例上限的阈值取多少，看正常变更的分布：日常一轮最多删 1% 的对象，就把上限放在 5%，让正常变更永远碰不到它，碰到它的几乎只有错误输入。确实需要大规模删除时（下线一个区、迁移整批资源），走带人工确认的单独路径，第 4.4 节再说。四种护栏不互斥：比例上限挡住明显的错误输入，单元分批挡住比例上限之下、但语义错误的变更，令牌桶给前两者漏过去的情况留出人工反应时间。

### 4.3 停在原地：输入异常时保持最后一次的结果

比例上限触发后，控制器的正确动作是什么都不做：不删、不建、保留最后一次成功应用的状态，并把“拒绝执行”作为可观测事件上报。AWS 把这种设计称为静态稳定：数据面保持现有状态，在控制面受损时继续工作，收不到更新，但之前在工作的一切继续工作[[31]](https://aws.amazon.com/builders-library/static-stability-using-availability-zones/)。放到协调循环里，就是把“输入看起来不对”当作控制面受损处理，执行器停在原地。

停在原地的那条代码路径本身也要测试。Google Cloud 2016-04-11 的 GCE 网络事故里，配置管理软件检测到新配置不一致后，按设计应当回退到当前配置，一个从未触发过的缺陷却让它从新配置中移除了全部 GCE IP 地址块并开始推送；金丝雀站点正确判定新配置不安全，另一个缺陷让这个结论没有传回推送流程[[32]](https://status.cloud.google.com/incident/compute/16007)。这起事故的推送与回退机制属于 [CTL-13](./13-config-push-poison-pill.md) 的主题，这里只取一点：保护路径平时从不执行，最容易带着缺陷上线。

### 4.4 干跑、分批与人工确认点

- **干跑**：Kubernetes API 的 `dryRun=All` 让请求经过准入控制、默认值填充和模式校验，只在最后的存储阶段不产生副作用，返回本应持久化的对象[[9]](https://kubernetes.io/docs/reference/using-api/api-concepts/)。`kubectl apply --dry-run=server` 和 `kubectl diff` 用的就是这条路径。自己写的控制器可以照这个思路加一个只计算差集、不执行的模式，把差集大小和样本打到日志或指标里，上线前先跑一段时间。
- **分批**：AWS 的部署流水线把区域内的部署拆到单个可用区，或拆到服务内部称为单元（cell）的分片上，以进一步限制一次失败部署的影响范围，并把区域分成规模逐步增大的波次推进[[33]](https://aws.amazon.com/builders-library/automating-safe-hands-off-deployments/)。控制器的批量动作同理，第一波的范围就是单次错误的最大损失。
- **人工确认**：Argo CD 支持给命名空间这类关键资源加 `Prune=confirm` 或 `Delete=confirm`，清理或删除前需要在界面、命令行确认，或给 Application 打上 `argocd.argoproj.io/deletion-approved` 注解[[34]](https://argo-cd.readthedocs.io/en/stable/user-guide/sync-options/)。确认点只放在超出比例上限或涉及关键资源的动作上，每天都弹的确认框会被习惯性点掉。
- **可撤销的删除**：Google Cloud 在 GCVE 事故的说明里写到，其服务按情况组合使用软删除、提前通知和人工介入作为保护[[30]](https://cloud.google.com/blog/products/infrastructure/details-of-google-cloud-gcve-incident)。控制器先打删除标记、过一段保留期再真正回收，等于把令牌桶的“人工反应窗口”延长到保留期那么长。

## 第 5 章 · 典型故障与公开事故：空输入、空参数与阈值下方的级联

几起相关事故已在别处展开：AWS S3 2017-02-28 的命令参数输错导致移除的服务器多于预期，AWS 的结论是工具允许过快地移除过多容量，整改是放慢移除速度并在低于子系统最低容量时拒绝执行[[35]](https://aws.amazon.com/message/41926/)，行动项分析见 [SRE-08](https://zyaochen.github.io/sre-runbook/08-postmortem/)；Atlassian 2022 年 4 月的站点误删与恢复见 [DATA-05](https://zyaochen.github.io/sre-data/05-corruption-backup-pitr/)；Datadog 2023-03-08 集群自动扩缩器加节点到上限见 [CTL-09](./09-autoscaling-loops.md)；Spotify 2026-09-29 发布系统反复覆写副本数也在 [CTL-09](./09-autoscaling-loops.md)。下面三起公开事故的触发都是一个语义上表示“全部”或“默认”的输入。

### 5.1 【公开事故】Cloudflare 2026-02-20：清理子任务把不带值的参数读成全部前缀

Cloudflare 的复盘（2026-02-21 发布）交代的经过如下[[29]](https://blog.cloudflare.com/cloudflare-outage-february-20-2026/)。删除客户 BYOIP（自带 IP）前缀原本是人工处理的请求，作为“Code Orange: Fail Small”工作的一部分，他们把它自动化成一个定期运行的子任务：查询应当删除的前缀，然后删除前缀及其关联对象。子任务调用 Addressing API 时写的是 `/v1/prefixes?pending_delete`，参数没有带值；服务端用 `Query().Get("pending_delete")` 取值，得到空字符串，于是把这个请求当成查询全部 BYOIP 前缀。子任务把返回的每个前缀都当作待删除，开始系统性地删除全部 BYOIP 前缀和所有依赖对象，包括服务绑定。

时间线（UTC）：2 月 5 日 21:53 有缺陷的代码合入；2 月 20 日 17:46 包含它的 Addressing API 发布完成；17:56 影响开始；18:13 因 one.one.one.one 网站报错介入；18:18 宣布内部事故；18:21 呼叫 Addressing API 团队；18:46 一名工程师终止子任务并停用其定期执行；19:19 发布指引让客户在控制台自行重新宣告前缀；23:03 最后约 300 个前缀由工程师手工恢复，这些前缀的服务配置被另一个缺陷从边缘删掉了，无法自助恢复。复盘称事故总时长 6 小时 7 分钟；按复盘自己的时间线，17:56 到 23:03 是 5 小时 7 分钟，从文首写的 17:48 算起是 5 小时 15 分钟，复盘没有解释这个差异。

![清理子任务撤回前缀 50 分钟，最后靠人工终止](assets/12-reconcile-automation-blast-radius/fig-09.svg)

范围：17:56 到 18:46 之间，某个 BGP 邻居看到的 6,500 个前缀里有 1,100 个被撤回；在 4,306 个 BYOIP 前缀中，25% 被意外撤回。复盘解释了为什么不是全部客户受影响：变更是逐个应用的，不是一次性作用于所有 BYOIP 客户，发现问题后在影响全部客户之前停了下来。

对到本篇的框架：

- **输入**：空值参数在服务端退化成“不过滤”，期望集合变成全部前缀，差集等于全集。这正是第 4.1 节的“语法合法、语义为全部”。
- **执行器**：子任务逐个删除，速率由它自身的循环决定。按复盘给的 50 min 和 1,100 个粗算，平均每分钟约 22 个（复盘没有给出撤回速度曲线，这是平均值）。逐个执行起到了令牌桶的作用，让人工有机会在影响全部之前停下。
- **叫停**：从影响开始到终止用了 50 min，其中 25 min 才呼叫到负责团队。停下它的是人。
- **假如有比例上限（推算）**：若在 4,306 个 BYOIP 前缀上设 5% 的熔断，即 215 个，按平均速度约 9.8 min 触发。这是本文的推算，不是复盘的结论。
- **整改**：复盘列出的改进包括让 API 模式能校验这类参数；把运行态快照经健康检查的渐进部署推送，可以快速回滚到已知良好状态（复盘写明这套系统当时尚未上线生产）；以及监控变化是否“过快或过广”，例如快速撤回或删除 BGP 前缀，一旦发生就停止快照部署，复盘称之为一种用来停住失控进程的熔断器。

### 5.2 【公开事故】Google 退役自动化：空集被解释为全部机器（Google SRE 书记录，未注明日期）

《Site Reliability Engineering》第 7 章的边栏“Automation: Enabling Failure at Scale”记录了这起事故[[28]](https://sre.google/sre-book/automation-at-google/)，完整经过见 [SRE-24](https://zyaochen.github.io/sre-runbook/24-aiops-to-agents/) 的 5.3 节。机架退役的自动化在磁盘覆写（Diskerase）成功之后失败，调试时整个流程被从头重启；这一次算出的待擦除机器集合是空集，判断本身没错，但空集被当成特殊值解释为“全部”，几分钟内所有托管机房（colo）里的几乎全部 CDN 机器都被擦了盘。数据中心继续服务用户，外部只看到延迟略升；团队用将近两天重装机器，之后加了合理性检查、速率限制，并让退役工作流可以幂等重入[[28]](https://sre.google/sre-book/automation-at-google/)。

这起事故的三个要素在本篇都有对应：空集作为特殊值（第 4.1 节）；执行器高效到几分钟内覆盖全部机器，没有速率护栏（第 4.2 节）；从头重跑一个已经执行了一半的流程，是 Sieve 说的中间态问题（第 1.4 节），整改里的“幂等”正是针对它。复盘没有写机器数量和日期，这里不补。

### 5.3 【公开事故】Google Cloud GCVE（2024 年 5 月披露）：留空的参数变成一年后的自动删除

Google Cloud 2024-05-24 发布的说明交代了这起影响澳大利亚客户 UniSuper 的事故[[30]](https://cloud.google.com/blog/products/infrastructure/details-of-google-cloud-gcve-incident)，完整经过见 [SRE-20](https://zyaochen.github.io/sre-runbook/20-everything-as-code/) 第 10 章。2023 年初，运维人员用一个内部工具为该客户部署 GCVE 私有云，一个输入参数留空，系统填入了当时无人知晓的默认值：固定 1 年期限，期满自动删除。一年后私有云被删除；删除不是客户发起的，所以没有通知。同区域 Cloud Storage 里的备份未受影响，与第三方备份软件一起协助了快速恢复。说明列出的整改包括弃用那个内部工具（说明另写到，这个容量管理工具在 2023 年第四季度已弃用并完全自动化）、清理系统数据库并人工复查所有 GCVE 私有云、修正这类部署流程把私有云设为待删除的系统行为[[30]](https://cloud.google.com/blog/products/infrastructure/details-of-google-cloud-gcve-incident)。

这起事故补上了前两起没有的维度：时间。错误输入在 2023 年初进入系统，执行器在一年后才动作，这个默认期限在那之前无人知晓。到期删除是一个以时间为触发的控制器，它的差集在一年前就已经算好。对这类延迟执行的自动化，第 4 章的护栏要加一条：不可逆动作执行前，重新确认触发它的参数来自明确的输入，而不是缺省值；无人显式设置的到期时间，到期前通知并进入人工确认。复盘也写明，客户发起的删除会先通知，这条路径恰好是默认值路径没有的。

### 5.4 【示意】网络分区卡在 54.5%：驱逐把健康节点压过线

以下为按机制构造的示意场景，数字为算例。一个可用区 200 台节点，每台 30 个 Pod，CPU 平均利用率 50%。一次接入层交换机故障让 109 台节点与控制面失联，这些节点上的 Pod 仍在运行、仍在服务来自同机柜的流量。

- **第 0–50 s**：节点控制器每 5 s 检查一次，第 50 s 起把失联节点标为 Unknown、按 0.1 台/s 排队打污点。失联比例 54.5%，低于 0.55，速率不降（第 3.2 节）。
- **第 350 s 起**：第一台节点的默认 300 s 容忍到期，Pod 被驱逐；此后每 10 s 一台。被驱逐的 Pod 在 91 台健康节点上重建；污点文档说明，节点不可达时删除决定传达不到 kubelet，计划删除的 Pod 可能继续在分区的节点上运行[[18]](https://kubernetes.io/docs/concepts/scheduling-eviction/taint-and-toleration/)，同一份工作在两处同时运行。
- **第 900 s**：56 台节点上的 1,680 个 Pod 已被驱逐，健康节点平均每台 48.46 个 Pod，是原来的 1.62 倍，CPU 利用率按比例估算约 81%。若驱逐持续到 109 台全部完成（第 1,430 s），每台 65.93 个，是原来的 2.20 倍，按比例估算需要约 110% 的 CPU，超出容量。
- **越线**：健康节点中只要再有 1 台因压力报 NotReady，失联比例变成 110 / 200 = 55%，速率降到 0.01 台/s。此时 1,680 个 Pod 已经搬完，降速保护的是剩下的 53 台。

这个场景里，每个组件都按设计工作，问题出在 55% 这个判据刚好落在故障规模的上方一点。对应的处置顺序：第一，监控 `node_collector_zone_health`，低于 70% 时由值班判断是否为分区；第二，确认是分区后，临时把 `--node-eviction-rate` 调低或关闭 taint-eviction-controller，阻止继续搬迁；第三，分区恢复后核对两处同时运行的工作负载，尤其是有本地状态和外部写入的那些。按第 3.3 节，平时把每个区的负载控制在失去一部分节点后剩余节点能接住的水平，比事后调参更可靠。

## 第 6 章 · Runbook：风暴、旧主写入、驱逐失控与误删

- [ ] **判断是否自触发**：`sum by (controller) (rate(controller_runtime_reconcile_total{result="success"}[5m]))` 除以该控制器管理的对象数，远高于这些对象 spec 的变化频率（第 1.3 节示意算例约为每秒 0.64 次，低于 1 也可能是自触发）且 spec 没有在变，按第 1.3 节检查是否每轮写回时间戳类字段、CRD 是否启用 status 子资源、Watch 是否挂了 `GenerationChangedPredicate`。
- [ ] **看退避是否在工作**：`rate(workqueue_retries_total{name="<controller>"}[5m])` 很高而 `workqueue_depth` 持续增长，说明失败路径在退避；成功率高、深度高、重试低，说明问题在成功路径（第 1.2 节）。退避已到 1000 s 封顶的对象，看日志里的首个错误，不要只看最近一次。
- [ ] **核对缓存是否就绪**：控制器重启后的头几分钟出现成批删除，检查删除逻辑是否在 `WaitForCacheSync` 之前运行、是否用“期望里没有”推出“该删”（第 1.1 节）。
- [ ] **看选主状态**：`kubectl -n kube-system get lease kube-controller-manager -o yaml`，记下 `holderIdentity`、`renewTime` 和 `leaseTransitions`。一小时内 `leaseTransitions` 增加 2 次以上，查 API Server 延迟和组件 CPU 限流；切主前后 20 s 内有外部系统的写入，按第 2.3 节核对是否被旧主重复执行。
- [ ] **算选主余量**：用实际的 $`L`$、$`D`$、$`R`$ 算 $`L - D - R`$，小于该组件观测到的 p99 GC 停顿加 API 写请求 p99 时延之和时，放长 $`L`$，或者给外部写入加代际号与幂等键（第 2.2 节）。
- [ ] **看各区健康度**：`node_collector_zone_health` 低于 70% 或 `node_collector_unhealthy_nodes_in_zone` 一分钟内增加 10% 以上，先确认是不是分区：从失联节点所在网段之外的跳板机直接访问节点，节点活着就按分区处理。
- [ ] **判断驱逐档位**：`kubectl get nodes -L topology.kubernetes.io/zone` 按区统计 NotReady 比例，对照第 3.2 节的表算当前速率，再用第 3.3 节的公式估算 15 分钟内会被驱逐的 Pod 数和健康节点的负载倍数；倍数超过 1.5，考虑临时调低 `--node-eviction-rate` 或关闭 taint-eviction-controller。
- [ ] **排空卡住**：`kubectl get pdb -A` 看 ALLOWED DISRUPTIONS 为 0 的 PDB；驱逐反复返回 429 时，确认是否有 CrashLoopBackOff 或不 Ready 的 Pod 在默认的 `IfHealthyBudget` 下挡住排空，评估改为 `AlwaysAllow`；返回 500 时找选中同一 Pod 的多个 PDB（第 3.4 节）。
- [ ] **核对百分比取整**：副本数少于 10 的服务，把 PDB 和 Deployment 里的百分比换算成整数，PDB 向上、Deployment 向下；单副本服务配了 `minAvailable: 1` 会让排空永远卡住。
- [ ] **发现批量误删时先停执行器**：GitOps 应用把 `spec.syncPolicy.automated.enabled` 设为 `false`[[24]](https://argo-cd.readthedocs.io/en/stable/user-guide/auto_sync/)；自研控制器把副本数缩到 0 或打开自己的暂停开关；之后再查输入。先查输入再停，损失按第 4.2 节的速率继续累积。
- [ ] **量差集大小**：在下一次同步之前用 `kubectl diff` 或 `kubectl apply --dry-run=server` 看计划变更；计划删除数超过现存对象的 5%，或期望集合比上一次成功应用时缩小 50% 以上，按错误输入处理，保持现状并通知负责人。
- [ ] **复查默认值与到期时间**：列出所有带 TTL、到期删除或定时清理的自动化，检查触发删除的参数是显式设置还是缺省值；缺省值触发的不可逆删除，改为到期前通知加人工确认（第 5.3 节）。

## 延伸阅读

- 📎 [CTL-01｜控制论底座｜反馈回路解剖：传感、控制器与执行器，时延、增益、死区与迟滞](./01-feedback-loop-anatomy.md)
- 📎 [CTL-04｜控制论底座｜控制器振荡与稳定性：采样周期、PID 与积分饱和、抖动抑制与多控制器互扰](./04-oscillation-stability.md)
- 📎 [CTL-09｜伸缩与编排｜自动扩缩控制环：HPA 算法与稳定窗口、KEDA 事件驱动、节点扩缩时延与冷启动](./09-autoscaling-loops.md)
- 📎 [CTL-11｜伸缩与编排｜Kubernetes 控制面过载：Informer 重新 List 风暴、API 优先级与公平性、工作队列限速](./11-k8s-control-plane-overload.md)
- 📎 [CTL-13｜变更控制｜配置秒级推送与毒丸防护：分阶段推送、配置校验、最后已知良好版本与全局开关](./13-config-push-poison-pill.md)
- 📎 [CTL-16｜变更控制｜功能开关与熔断开关：评估一致性、开关依赖、过期开关清理与开关系统自身故障](./16-feature-flags-kill-switch.md)
- 📎 [SRE-18｜云原生｜Kubernetes 时代的 SRE：控制循环、声明式与工作负载生命周期](https://zyaochen.github.io/sre-runbook/18-kubernetes-sre/)
- 📎 [SRE-08｜地基｜复盘与组织学习：无责复盘、行动项闭环、怎么读公开事故](https://zyaochen.github.io/sre-runbook/08-postmortem/)
- 📎 [SRE-14｜韧性｜数据面高可用：数据库、缓存、KV 的副本、一致性与故障域](https://zyaochen.github.io/sre-runbook/14-data-plane-ha/)
- 📎 [DATA-07｜共识与协调｜物理时钟、租约与脑裂防护：NTP/PTP 跃变、GC 停顿越界、Fencing Token 与 TrueTime 误差界](https://zyaochen.github.io/sre-data/07-clock-lease-fencing/)
- 📎 [SYS-15｜集群与混部｜Kubelet 资源治理：QoS 分级、WorkingSet 口径、驱逐水线与容器 OOM 归因](https://zyaochen.github.io/sre-system/15-kubelet-qos-eviction/)

## 参考文献

[1] Brendan Burns, Brian Grant, David Oppenheimer, Eric Brewer, John Wilkes. Borg, Omega, and Kubernetes. ACM Queue 14(1) (2016) [https://static.googleusercontent.com/media/research.google.com/en//pubs/archive/44843.pdf](https://static.googleusercontent.com/media/research.google.com/en//pubs/archive/44843.pdf)

[2] Kubernetes Documentation. Controllers (2026) [https://kubernetes.io/docs/concepts/architecture/controller/](https://kubernetes.io/docs/concepts/architecture/controller/)

[3] Kubernetes SIG API Machinery. Writing Controllers (2026) [https://github.com/kubernetes/community/blob/master/contributors/devel/sig-api-machinery/controllers.md](https://github.com/kubernetes/community/blob/master/contributors/devel/sig-api-machinery/controllers.md)

[4] Kubernetes SIGs. controller-runtime pkg/internal/controller/controller.go, main (2026) [https://github.com/kubernetes-sigs/controller-runtime/blob/main/pkg/internal/controller/controller.go](https://github.com/kubernetes-sigs/controller-runtime/blob/main/pkg/internal/controller/controller.go)

[5] Kubernetes SIGs. controller-runtime pkg/controller/controller.go, main (2026) [https://github.com/kubernetes-sigs/controller-runtime/blob/main/pkg/controller/controller.go](https://github.com/kubernetes-sigs/controller-runtime/blob/main/pkg/controller/controller.go)

[6] Kubernetes Authors. client-go util/workqueue/default_rate_limiters.go, master (2026) [https://github.com/kubernetes/client-go/blob/master/util/workqueue/default_rate_limiters.go](https://github.com/kubernetes/client-go/blob/master/util/workqueue/default_rate_limiters.go)

[7] Kubernetes SIGs. controller-runtime pkg/predicate/predicate.go, main (2026) [https://github.com/kubernetes-sigs/controller-runtime/blob/main/pkg/predicate/predicate.go](https://github.com/kubernetes-sigs/controller-runtime/blob/main/pkg/predicate/predicate.go)

[8] Xudong Sun, Wenqing Luo, Jiawei Tyler Gu, Aishwarya Ganesan, Ramnatthan Alagappan, Michael Gasch, Lalith Suresh, Tianyin Xu. Automatic Reliability Testing for Cluster Management Controllers. OSDI (2022) [https://www.usenix.org/system/files/osdi22-sun.pdf](https://www.usenix.org/system/files/osdi22-sun.pdf)

[9] Kubernetes Documentation. Kubernetes API Concepts (2026) [https://kubernetes.io/docs/reference/using-api/api-concepts/](https://kubernetes.io/docs/reference/using-api/api-concepts/)

[10] Kubernetes Documentation. Leases (2026) [https://kubernetes.io/docs/concepts/architecture/leases/](https://kubernetes.io/docs/concepts/architecture/leases/)

[11] Kubernetes Documentation. Lease v1 API reference (2026) [https://kubernetes.io/docs/reference/kubernetes-api/cluster-resources/lease-v1/](https://kubernetes.io/docs/reference/kubernetes-api/cluster-resources/lease-v1/)

[12] Kubernetes Authors. client-go tools/leaderelection/leaderelection.go, master (2026) [https://github.com/kubernetes/client-go/blob/master/tools/leaderelection/leaderelection.go](https://github.com/kubernetes/client-go/blob/master/tools/leaderelection/leaderelection.go)

[13] Kubernetes SIGs. controller-runtime pkg/internal/controller/metrics/metrics.go, main (2026) [https://github.com/kubernetes-sigs/controller-runtime/blob/main/pkg/internal/controller/metrics/metrics.go](https://github.com/kubernetes-sigs/controller-runtime/blob/main/pkg/internal/controller/metrics/metrics.go)

[14] Kubernetes Documentation. kube-controller-manager command-line reference (2026) [https://kubernetes.io/docs/reference/command-line-tools-reference/kube-controller-manager/](https://kubernetes.io/docs/reference/command-line-tools-reference/kube-controller-manager/)

[15] Kubernetes SIGs. controller-runtime pkg/manager/internal.go, main (2026) [https://github.com/kubernetes-sigs/controller-runtime/blob/main/pkg/manager/internal.go](https://github.com/kubernetes-sigs/controller-runtime/blob/main/pkg/manager/internal.go)

[16] Kubernetes Documentation. Nodes (2026) [https://kubernetes.io/docs/concepts/architecture/nodes/](https://kubernetes.io/docs/concepts/architecture/nodes/)

[17] AWS Builders' Library. Leader Election in Distributed Systems (2019) [https://aws.amazon.com/builders-library/leader-election-in-distributed-systems/](https://aws.amazon.com/builders-library/leader-election-in-distributed-systems/)

[18] Kubernetes Documentation. Taints and Tolerations (2026) [https://kubernetes.io/docs/concepts/scheduling-eviction/taint-and-toleration/](https://kubernetes.io/docs/concepts/scheduling-eviction/taint-and-toleration/)

[19] Kubernetes Authors. pkg/controller/nodelifecycle/metrics.go, master (2026) [https://github.com/kubernetes/kubernetes/blob/master/pkg/controller/nodelifecycle/metrics.go](https://github.com/kubernetes/kubernetes/blob/master/pkg/controller/nodelifecycle/metrics.go)

[20] Kubernetes Documentation. Disruptions (2026) [https://kubernetes.io/docs/concepts/workloads/pods/disruptions/](https://kubernetes.io/docs/concepts/workloads/pods/disruptions/)

[21] Kubernetes Documentation. API-initiated Eviction (2026) [https://kubernetes.io/docs/concepts/scheduling-eviction/api-eviction/](https://kubernetes.io/docs/concepts/scheduling-eviction/api-eviction/)

[22] Kubernetes Documentation. Specifying a Disruption Budget for your Application (2026) [https://kubernetes.io/docs/tasks/run-application/configure-pdb/](https://kubernetes.io/docs/tasks/run-application/configure-pdb/)

[23] Kubernetes Documentation. Deployments (2026) [https://kubernetes.io/docs/concepts/workloads/controllers/deployment/](https://kubernetes.io/docs/concepts/workloads/controllers/deployment/)

[24] Argo CD Project. Automated Sync Policy (2026) [https://argo-cd.readthedocs.io/en/stable/user-guide/auto_sync/](https://argo-cd.readthedocs.io/en/stable/user-guide/auto_sync/)

[25] Kubernetes Authors. cmd/kube-controller-manager/app/controllermanager.go, master (2026) [https://github.com/kubernetes/kubernetes/blob/master/cmd/kube-controller-manager/app/controllermanager.go](https://github.com/kubernetes/kubernetes/blob/master/cmd/kube-controller-manager/app/controllermanager.go)

[26] Karpenter Authors. Disruption (2026) [https://karpenter.sh/docs/concepts/disruption/](https://karpenter.sh/docs/concepts/disruption/)

[27] Monzo. Autoscaling Monzo (2020) [https://monzo.com/blog/2020/10/19/autoscaling-monzo](https://monzo.com/blog/2020/10/19/autoscaling-monzo)

[28] Google. Site Reliability Engineering, Chapter 7: The Evolution of Automation at Google (2016) [https://sre.google/sre-book/automation-at-google/](https://sre.google/sre-book/automation-at-google/)

[29] David Tuber, Dzevad Trumic, Cloudflare. Cloudflare outage on February 20, 2026 (2026-02-21) [https://blog.cloudflare.com/cloudflare-outage-february-20-2026/](https://blog.cloudflare.com/cloudflare-outage-february-20-2026/)

[30] Google Cloud Customer Support. Sharing details on a recent incident impacting one of our customers (2024-05-24) [https://cloud.google.com/blog/products/infrastructure/details-of-google-cloud-gcve-incident](https://cloud.google.com/blog/products/infrastructure/details-of-google-cloud-gcve-incident)

[31] AWS Builders' Library. Static stability using Availability Zones (2019) [https://aws.amazon.com/builders-library/static-stability-using-availability-zones/](https://aws.amazon.com/builders-library/static-stability-using-availability-zones/)

[32] Google Cloud. Google Compute Engine Incident #16007 (2016) [https://status.cloud.google.com/incident/compute/16007](https://status.cloud.google.com/incident/compute/16007)

[33] Clare Liguori, AWS Builders' Library. Automating safe, hands-off deployments (2020) [https://aws.amazon.com/builders-library/automating-safe-hands-off-deployments/](https://aws.amazon.com/builders-library/automating-safe-hands-off-deployments/)

[34] Argo CD Project. Sync Options (2026) [https://argo-cd.readthedocs.io/en/stable/user-guide/sync-options/](https://argo-cd.readthedocs.io/en/stable/user-guide/sync-options/)

[35] Amazon Web Services. Summary of the Amazon S3 Service Disruption in the Northern Virginia (US-EAST-1) Region (2017) [https://aws.amazon.com/message/41926/](https://aws.amazon.com/message/41926/)

[36] Amazon Web Services. Summary of the Amazon DynamoDB Service Disruption in the Northern Virginia (US-EAST-1) Region (2025) [https://aws.amazon.com/message/101925/](https://aws.amazon.com/message/101925/)

---

上一篇：[CTL-11｜伸缩与编排｜Kubernetes 控制面过载：Informer 重新 List 风暴、API 优先级与公平性、工作队列限速](./11-k8s-control-plane-overload.md) · [目录](./README.md) · 下一篇：[CTL-13｜变更控制｜配置秒级推送与毒丸防护：分阶段推送、配置校验、最后已知良好版本与全局开关](./13-config-push-poison-pill.md)
