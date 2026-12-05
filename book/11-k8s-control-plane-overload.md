# CTL-11｜伸缩与编排｜Kubernetes 控制面过载：Informer 重新 List 风暴、API 优先级与公平性、工作队列限速

> **一句话**：Kubernetes 控制面是一组反馈回路的公共执行器，成千上万个 Informer 和控制器通过同一组 API Server 读写状态。它过载时，最先坏掉的往往是客户端与服务端之间的流控：断线后的重新 LIST 把内存放大约 5 倍，同时失败的客户端在同一个抖动窗口里重试，APF 按席位排队却拦不住内存，客户端令牌桶又把恢复拖成几十分钟。
>
> 🎯 **这篇文档解决什么问题**：线上常见四个反直觉现象。一台 API Server 重启后，另外两台跟着 OOM，CPU 却并不高；APF 开着，`workload-low` 还剩一半席位，内存已经见底；集群恢复后，自研控制器要半小时以上才追平积压，加 worker 没有用；运维想删掉肇事的 DaemonSet，`kubectl` 自己也拿不到席位。
>
> 使用方式：第 1 章讲 List-Watch 怎样续接、何时退回全量 LIST；第 2 章算重新 LIST 的内存和同步重试；第 3 章拆 APF 的席位、队列和拒绝；第 4 章讲客户端 QPS、工作队列和并发度；第 5 章是三起公开事故和一个示意场景。值班排障可直接翻到第 6 章。文中公开资料核对于 2026 年 12 月，源码行为以 Kubernetes v1.37.0 与 client-go v0.37.0 为准。

## 导读 · 先给结论

- **Watch 断开后先原地续接，历史过期才退回 LIST**：API Server 默认保留约 5 分钟的变更历史，更早的 `resourceVersion` 返回 `410 Gone` [[1]](https://kubernetes.io/docs/reference/using-api/api-concepts/)，Reflector 这时才重新 LIST [[2]](https://github.com/kubernetes/client-go/blob/v0.37.0/tools/cache/reflector.go)。退避从 0.8 s 起翻倍、抖动系数 1.0，同时失败的 5,000 个客户端第一轮挤在 [0.8, 1.6) s 里，到达率 6,250 req/s；退到 30 s 上限后才降到 166.7 req/s。
- **重新 LIST 先打穿的是内存**：一次 LIST 的临时内存约为响应体积的 5 倍，APF 和 Go 的垃圾回收都挡不住 [[3]](https://github.com/kubernetes/enhancements/blob/master/keps/sig-api-machinery/3157-watch-list/README.md)。400 MiB 的集合有 100 个客户端同时全量重列，需要 195.31 GiB；流式 WatchList 每路约 2 MiB。官方测试里开启流式后 API Server 内存约 2 GB，关闭时约 20 GB [[4]](https://kubernetes.io/blog/2024/12/17/kube-apiserver-api-streaming/)。
- **APF 分的是并发席位，内存只能间接限住**：默认 400 + 200 = 600 席按份额向上取整分给 7 个受限优先级，合计 602 席；`workload-low` 名义 245 席，借出后下限 24 席 [[5]](https://github.com/kubernetes/kubernetes/blob/v1.37.0/staging/src/k8s.io/apiserver/pkg/apis/flowcontrol/bootstrap/default.go) [[6]](https://github.com/kubernetes/kubernetes/blob/v1.37.0/staging/src/k8s.io/apiserver/pkg/util/flowcontrol/apf_controller.go)。1.34 起 LIST 按字节估席 [[7]](https://github.com/kubernetes/kubernetes/blob/v1.37.0/staging/src/k8s.io/apiserver/pkg/util/flowcontrol/request/list_work_estimator.go)，`workload-low` 里一个大 LIST 最多占 37 席，走 etcd 的 400 MiB 大 LIST 并发从 24 个降到 6 个（走 watch cache 时两种算法都是 10 席），内存上限从 46.88 GiB 降到 11.72 GiB，5,000 次重列的排空时间则从 416.7 s 拉长到 1666.7 s。
- **洗牌分片隔离少数吵闹流，挡不住一群**：128 个队列、每流抽 6 个时，1 个吵闹流占满一个小流全部队列的概率是 1/5,423,611,200，16 个时是 2.21%，64 个时是 75.18%。同一个 ServiceAccount 的所有 Pod 默认算一个流 [[5]](https://github.com/kubernetes/kubernetes/blob/v1.37.0/staging/src/k8s.io/apiserver/pkg/apis/flowcontrol/bootstrap/default.go)。
- **客户端限速按进程计，恢复时间由最慢的一层决定**：client-go 默认 5 QPS、Burst 10 [[8]](https://github.com/kubernetes/client-go/blob/v0.37.0/rest/config.go)，kube-controller-manager 是 20 / 30 [[9]](https://kubernetes.io/docs/reference/command-line-tools-reference/kube-controller-manager/)，controller-runtime 从 v0.21.0 起默认不限 [[10]](https://github.com/kubernetes-sigs/controller-runtime/releases/tag/v0.21.0)。排空 10,000 个键（每键 2 次 API 调用）三种配置分别要 3998.0 s、998.5 s 和 100.0 s；工作队列的全局重试桶把 5,000 个同时失败的键摊到 490.0 s 里 [[11]](https://github.com/kubernetes/client-go/blob/v0.37.0/util/workqueue/default_rate_limiters.go)。

本篇在全书四个维度上的落点：信号与时延，是 Informer 缓存的滞后、5 分钟历史窗口和 5 到 10 分钟的 watch 超时；增益与稳定，是 Reflector 退避、`Retry-After` 翻倍和客户端 429 重试叠加后会不会自激；执行与爆炸半径，是一次 LIST 占多少席位和内存；护栏与回退，是豁免级、watch cache 初始化期间的 429，以及控制面锁死时谁还能进来。排队与利特尔定律见 [CTL-02](./02-queueing-for-controllers.md)，重试放大见 [CTL-07](./07-retry-budget-deadline.md)，控制器自触发的热循环和级联驱逐见 [CTL-12](./12-reconcile-automation-blast-radius.md)。etcd 本身见 [DATA-08](https://zyaochen.github.io/sre-data/08-etcd-zk-controlplane/)，本篇只讲 API Server 与客户端这一层的流控。

![客户端三道闸与服务端 APF 串成一条反馈回路](assets/11-k8s-control-plane-overload/fig-01.svg)

| 章节 | 回答的线上问题 | 核心机制 | 首选工具 |
|---|---|---|---|
| 第 1 章 · List-Watch | Informer 的数据有多旧，断线后何时重新 LIST | `resourceVersion` 语义、5 min 历史、BOOKMARK | Reflector 日志、`apiserver_storage_list_total` |
| 第 2 章 · 重新 LIST 风暴 | 一台 API Server 重启为何拖垮另外几台 | 约 5 倍内存放大、退避窗口、流式 WatchList | `apiserver_longrunning_requests`、特性开关 |
| 第 3 章 · APF | 席位怎么分、大 LIST 占几席、谁被挤掉 | 份额、席位宽度、洗牌分片、`Retry-After` | `/debug/api_priority_and_fairness/*` |
| 第 4 章 · 客户端限速 | 控制器为何恢复慢，QPS 该开多大 | 令牌桶、工作队列双层限速、worker 数 | `rest_client_rate_limiter_duration_seconds` |
| 第 5 章 · 典型故障与公开事故 | 真实事故坏在回路哪一段 | 锁在控制面外、无界重试、单一组件批量 LIST | OpenAI、Pinterest、Palark 复盘 |
| 第 6 章 · Runbook | 值班时逐项查什么 | 12 条检查项 | kubectl、PromQL 与阈值 |

## 第 1 章 · List-Watch：Informer 的信号从哪来，断线后什么时候退回全量 LIST

控制器从不直接轮询 API Server，它读的是本地 Informer 缓存。这个缓存由 Reflector 维护：先 LIST 一次拿到全量和一个 `resourceVersion`，再从这个版本开始 WATCH 增量。只要 watch 能续上，客户端每次断线只需要补几秒的事件；续不上时，代价是把整个集合重新拉一遍。

### 1.1 三种读法和 Reflector 的选择

LIST 的 `resourceVersion` 参数决定数据从哪里来 [[1]](https://kubernetes.io/docs/reference/using-api/api-concepts/)：

- **不设置**：最新数据，语义上是 etcd 法定人数读。etcd 为 v3.4.31+ 或 v3.5.13+ 时改由 watch cache 提供，先向 etcd 确认缓存已追上 [[1]](https://kubernetes.io/docs/reference/using-api/api-concepts/)。这个特性（`ConsistentListFromCache`）1.31 Beta 默认开启，1.34 GA [[12]](https://kubernetes.io/docs/reference/command-line-tools-reference/feature-gates/)；5,000 节点测试里 API Server CPU 降 30%、etcd CPU 降 25%，Pod LIST 的 p99 从 5 s 降到 1.5 s [[13]](https://kubernetes.io/blog/2024/08/15/consistent-read-from-cache-beta/)。
- **`"0"`**：任意版本，总是由 watch cache 提供，可能比客户端见过的还旧。
- **具体版本号**：不早于该版本，由 watch cache 提供；带 `limit` 分页时变成精确版本，以前只能去 etcd 取。1.34 的快照缓存为每次更新保留轻量快照，分页和历史版本的 LIST 也能从内存返回 [[14]](https://kubernetes.io/blog/2025/09/09/kubernetes-v1-34-snapshottable-api-server-cache/)（`ListFromCacheSnapshot`，1.34 Beta 默认开启 [[12]](https://kubernetes.io/docs/reference/command-line-tools-reference/feature-gates/)）。

client-go v0.37.0 默认开启 `WatchListClient`，Reflector 先发流式 WatchList（见 2.4 节），服务端不支持或出错时才回退到 LIST [[2]](https://github.com/kubernetes/client-go/blob/v0.37.0/tools/cache/reflector.go)。走 LIST 时按情况切换：首次同步用 `"0"`，watch cache 整包返回（对 `"0"` 忽略分页）；断线后重新 LIST 用最后见过的版本号并主动关闭分页，源码注释说是为了在控制面升级时避免 etcd 上的惊群；这个版本号不可用（过期或超前）时，才退到 `""` 做一致读。分页 LIST 的默认页大小是 500 [[15]](https://github.com/kubernetes/client-go/blob/v0.37.0/tools/pager/pager.go)。

![Watch 断开先原地续接，历史过期才退回 LIST](assets/11-k8s-control-plane-overload/fig-02.svg)

### 1.2 续接、超时与过期

Reflector 给每个 watch 设一个 5 到 10 分钟之间均匀随机的超时 [[2]](https://github.com/kubernetes/client-go/blob/v0.37.0/tools/cache/reflector.go)，API Server 的 `--min-request-timeout` 默认 1800 s、也在其上随机取值，都是为了把重连摊开 [[16]](https://kubernetes.io/docs/reference/command-line-tools-reference/kube-apiserver/)。稳态重建速率是 $`N / \bar{T}`$：30,000 个 watch、平均 450 s，每秒重建 66.7 个，都带着最后的版本号由 watch cache 补发增量，开销很小。

续接失败分两类，处理方式不同：

- **连接被拒、429**：Reflector 认为 API Server 只是暂时不可用，按退避间隔原地重试 watch，不重新 LIST。
- **版本过期（410）及其他错误**：本轮 ListAndWatch 结束，退避后重新 LIST。

续接能否成功取决于历史窗口，API Server 默认保留最近 5 分钟的变更。带标签选择器的 watcher 可能几分钟收不到事件，版本号停在很久以前，重连时要从旧版本重放、过滤所有事件，落出窗口就只能 410。BOOKMARK 事件只带一个 `resourceVersion`，告诉 watcher 到这个版本为止没有漏掉任何东西 [[1]](https://kubernetes.io/docs/reference/using-api/api-concepts/)。KEP-956 的原型让重启 watch 后要处理的初始事件减少了约 40 倍 [[17]](https://github.com/kubernetes/enhancements/blob/master/keps/sig-api-machinery/956-watch-bookmark/README.md)，Reflector 每次建 watch 都带 `allowWatchBookmarks=true` [[2]](https://github.com/kubernetes/client-go/blob/v0.37.0/tools/cache/reflector.go)。

### 1.3 Informer 缓存是一个滞后信号

对控制器来说，Informer 缓存就是传感器读数，时延来自 etcd 到 watch cache、watch cache 分发、客户端反序列化三段，平时是毫秒到秒级；重新 LIST 期间传感器整段失明，控制器拿着断线前的快照做决定。

Reflector 的 `resyncPeriod` 常被误当成「定期重新拉取」。它只是把本地缓存里的对象重新投递给事件处理函数，不访问 API Server [[2]](https://github.com/kubernetes/client-go/blob/v0.37.0/tools/cache/reflector.go)。让客户端回去拉全量的只有上一节的过期和错误路径，所以读负载有两种形态：稳态是大量便宜的 watch 续接，故障时是少量极贵的重新 LIST，后者恰好集中在控制面已经不健康的时候。缓存视图失真引起的控制器误判（陈旧读、漏看中间态）见 [CTL-12](./12-reconcile-automation-blast-radius.md)。

## 第 2 章 · 重新 LIST 风暴：内存放大、同步重试与自激

重新 LIST 风暴可以写成一条正反馈：一台 API Server 失效，它上面的 watch 全部断开，客户端连到其他实例；部分客户端版本过期而重新 LIST；LIST 的临时内存把下一台实例推向 OOM；它的 watch 又全部断开。这一章先算单次 LIST 的内存，再算同步重试的到达率，最后列出服务端这几年补上的几道护栏。

### 2.1 为什么先坏的是内存

API Server 发出第一个字节之前，要从存储取数据、反序列化、转换并序列化，整个响应先在内存里拼好 [[4]](https://kubernetes.io/blog/2024/12/17/kube-apiserver-api-streaming/)。KEP-3157 的结论是一次 LIST 的临时内存约为 etcd 响应的 5 倍，APF 和 Go 的垃圾回收都防不住 [[3]](https://github.com/kubernetes/enhancements/blob/master/keps/sig-api-machinery/3157-watch-list/README.md)。原因是单个请求的 CPU 占用有上限，内存却随处理的对象数增长且不可压缩，APF 对 CPU 的保护明显强于对内存。

高可用部署会放大这一点：第一台 API Server 因 OOM 退出后，同样的请求打到另一台，大概率重演 [[4]](https://kubernetes.io/blog/2024/12/17/kube-apiserver-api-streaming/)；内存突增还会挤压同节点上的 kubelet 等进程 [[3]](https://github.com/kubernetes/enhancements/blob/master/keps/sig-api-machinery/3157-watch-list/README.md)。

### 2.2 内存算例

设一个集合有 51,200 个对象，每个 8 KiB，整包 400 MiB（示意参数），仍在 SIG Scalability 给单个资源类型定的阈值之内：非 Event 对象 150,000 个、单对象 1.5 MB、总量 3 GB [[18]](https://github.com/kubernetes/community/blob/master/sig-scalability/configs-and-limits/thresholds.md)。$`M`$ 个客户端同时重新 LIST 时，按 KEP-3157 的系数估算三种方式的瞬时内存：

$$
\text{全量} = 5 M S,\qquad \text{分页} = 5 M \cdot \min(n, 500) \cdot s,\qquad \text{流式} = M \times 2\ \text{MiB}
$$

| 并发客户端 $`M`$ | 全量 LIST | 分页（limit=500） | WatchList 流式 |
|---|---|---|---|
| 16 | 31.25 GiB | 0.31 GiB | 0.03 GiB |
| 50 | 97.66 GiB | 0.95 GiB | 0.10 GiB |
| 100 | 195.31 GiB | 1.91 GiB | 0.20 GiB |
| 500 | 976.56 GiB | 9.54 GiB | 0.98 GiB |

![100 路全量重列需要 195.31 GiB 瞬时内存](assets/11-k8s-control-plane-overload/fig-03.svg)

16 路这一行有公开对照：KEP-3157 的复现实验建了 400 个各 1 MB 的 Secret，16 个 Informer 就让测试集群崩溃 [[3]](https://github.com/kubernetes/enhancements/blob/master/keps/sig-api-machinery/3157-watch-list/README.md)。400 个对象不到一页，分页不起作用，把 1 MB 近似成 1 MiB 按上式约 31.25 GiB。这只是量级估计，实际值还取决于选择器、编码格式和对象大小 [[4]](https://kubernetes.io/blog/2024/12/17/kube-apiserver-api-streaming/)。

分页把单次占用压到一页，代价是要发 103 次请求（51,200 / 500 向上取整），1.34 之前还都走 etcd，重新 LIST 变慢，Informer 失明更久。流式集合编码（1.33 引入，1.34 GA）逐个对象写出 `Items`，不再把整个响应序列化进一块连续内存 [[19]](https://kubernetes.io/blog/2025/05/09/kubernetes-v1-33-streaming-list-responses/) [[12]](https://kubernetes.io/docs/reference/command-line-tools-reference/feature-gates/)；官方基准是 10 个并发 LIST、每个 1 GB，内存从 70 至 80 GB 降到 3 GB。

### 2.3 同步重试：抖动窗口只有一个基准间隔宽

一台 API Server 重启或 OOM 时，它上面的 watch 同时断开，客户端的退避计时器从同一时刻起跑。Reflector 的退避初值 0.8 s，每次翻倍，上限 30 s，抖动系数 1.0，连续 2 分钟没退避就重置 [[2]](https://github.com/kubernetes/client-go/blob/v0.37.0/tools/cache/reflector.go)。抖动系数 1.0 意味着第 $`k`$ 次等待在 $`[d_k, 2d_k)`$ 里均匀分布，窗口宽度等于基准间隔。$`M`$ 个同时失败的客户端，第 $`k`$ 轮的到达率约为 $`M / d_k`$。取 $`M = 5{,}000`$：

| 第几次重试 | 等待区间 | 到达率 |
|---|---|---|
| 1 | [0.8, 1.6) s | 6,250 req/s |
| 2 | [1.6, 3.2) s | 3,125 req/s |
| 3 | [3.2, 6.4) s | 1,562.5 req/s |
| 4 | [6.4, 12.8) s | 781.3 req/s |
| 5 | [12.8, 25.6) s | 390.6 req/s |
| 6 | [25.6, 51.2) s | 195.3 req/s |
| 7 及以后 | [30, 60) s | 166.7 req/s |

源码注释说明了设计目标：以前失败后每秒重试一次，现在希望在 API Server 不健康时减少约 98% 的流量。到了上限这个目标能达到，前几轮却恰好是最集中的时候。

这套退避本身是事故推动的，Pinterest 向社区提交过给 ListWatch 重试加指数退避和抖动的补丁 [[20]](https://medium.com/pinterest-engineering/scaling-kubernetes-with-assurance-at-pinterest-a23f821168da)（见 5.2）。

对照服务端能力：按第 3 章的席位算法，`workload-low` 的 245 席里，占 10 席、耗时 2 s 的 LIST 同时最多跑 24 个、每秒最多完成 12 个，首轮到达率是它的 500 多倍，多出的请求排队或被拒，被拒的退避加一档再来。

![重新 LIST 的内存峰值能把自己再触发一次](assets/11-k8s-control-plane-overload/fig-04.svg)

### 2.4 服务端这几年补上的护栏

打断这条环有三个位置：减少重新 LIST 的客户端，降低每次 LIST 的内存，在 API Server 没准备好时拒绝昂贵请求。下表按官方特性开关页整理 [[12]](https://kubernetes.io/docs/reference/command-line-tools-reference/feature-gates/) [[21]](https://kubernetes.io/docs/reference/command-line-tools-reference/feature-gates-removed/)：

| 特性 | 作用 | 版本 |
|---|---|---|
| `WatchBookmark` | 推进 watcher 的版本号，减少 410 | 1.17 GA |
| `ConsistentListFromCache` | 一致读由 watch cache 提供 | 1.31 Beta 默认开，1.34 GA |
| `WatchList` | 服务端支持用 watch 流式下发初始状态 | 1.32 Beta 默认开，1.33 默认关，1.34 起 Beta 默认开 |
| `WatchListClient`（client-go） | 客户端用流式代替 LIST，服务端不支持时自动回退 | 1.35 起 Beta 默认开 |
| `StreamingCollectionEncodingToJSON` / `ToProtobuf` | 逐个对象编码 LIST 响应 | 1.33 引入，1.34 GA |
| `ListFromCacheSnapshot` | 分页与历史版本 LIST 走缓存快照 | 1.33 Alpha，1.34 Beta 默认开 |
| `ResilientWatchCacheInitialization` | watch cache 初始化期间保护控制面 | 1.31 Beta，1.34 GA |
| `WatchCacheInitializationPostStartHook` | watch cache 同步完成前 `/readyz` 不报就绪 | 1.36 默认开，1.37 GA |
| `SizeBasedListCostEstimate` | APF 按对象大小给 LIST 估席 | 1.34 Beta 默认开 |

流式 WatchList 把 LIST 改成一种特殊的 watch：请求带 `sendInitialEvents=true`，API Server 从 watch cache 逐个下发 `ADDED` 事件，再发一个标明同步版本的 BOOKMARK，之后照常推送增量 [[1]](https://kubernetes.io/docs/reference/using-api/api-concepts/)，单路内存约 2 MB [[3]](https://github.com/kubernetes/enhancements/blob/master/keps/sig-api-machinery/3157-watch-list/README.md)。1.32 时 kube-controller-manager 已默认使用 [[4]](https://kubernetes.io/blog/2024/12/17/kube-apiserver-api-streaming/)；第三方组件要看它的 client-go 版本，服务端未开启时 client-go 会回退到普通 LIST [[12]](https://kubernetes.io/docs/reference/command-line-tools-reference/feature-gates/)。

初始化相关的两行针对「API Server 刚起来」这一刻：watch cache 未初始化完成时，WATCH 和不分页或带选择器的 LIST 立即收到 429 和动态的 `Retry-After`，只有 GET 和分页不带选择器的 LIST 转给 etcd；`/readyz` 等所有 watch cache 完成首次同步才报就绪 [[1]](https://kubernetes.io/docs/reference/using-api/api-concepts/)。重启即惊群的入口因此收窄，前提是客户端认真处理 429。

## 第 3 章 · API 优先级与公平性：席位、队列与拒绝

APF 是 API Server 入口处的准入控制器。它的执行器有三档：立即执行、排队、返回 429。它不知道内存还剩多少，只知道每个优先级还有几个空席位、每个队列里排了多少工作量。所以 APF 能保证选主、节点心跳这类请求在过载时还能进来，却不能保证进来的请求不把内存吃光。

### 3.1 600 个席位怎样分

不启用 APF 时，`--max-requests-inflight`（默认 400）和 `--max-mutating-requests-inflight`（默认 200）分别限制只读和写请求的并发 [[16]](https://kubernetes.io/docs/reference/command-line-tools-reference/kube-apiserver/)；启用后两者相加作为全服务器上限，分给各优先级，不再区分读写 [[22]](https://kubernetes.io/docs/concepts/cluster-administration/flow-control/)。APF 在 1.29 进入 GA [[21]](https://kubernetes.io/docs/reference/command-line-tools-reference/feature-gates-removed/)，由 `--enable-priority-and-fairness`（默认 `true`）开关。

每个 PriorityLevelConfiguration 写的是份额，不是席位数。名义席位按 $`\lceil 600 \times s_i / \sum s \rceil`$ 计算，源码注释承认向上取整会让总和略超 600 [[6]](https://github.com/kubernetes/kubernetes/blob/v1.37.0/staging/src/k8s.io/apiserver/pkg/util/flowcontrol/apf_controller.go)。默认七个受限级的份额合计 245（豁免级份额为 0）[[5]](https://github.com/kubernetes/kubernetes/blob/v1.37.0/staging/src/k8s.io/apiserver/pkg/apis/flowcontrol/bootstrap/default.go)，算下来合计 602 席：

![默认 600 席按份额向上取整，合计 602 席](assets/11-k8s-control-plane-overload/fig-05.svg)

各优先级可以把一部分席位借给忙的优先级，名义席位减去可借出部分是动态上限的下限 [[22]](https://kubernetes.io/docs/concepts/cluster-administration/flow-control/)：`workload-low` 可借出 90%，下限 24 席；`leader-election` 可借出 0%，25 席始终保底；`node-high` 和 `system` 的名义席位是 98 和 74，下限是 73 和 50。默认配置没设借入上限，源码这时把可借入数设为服务器总并发 [[6]](https://github.com/kubernetes/kubernetes/blob/v1.37.0/staging/src/k8s.io/apiserver/pkg/util/flowcontrol/apf_controller.go)。这是一个按近期需求周期调整的控制器，1.25 及以前没有。

默认 FlowSchema 的分法 [[5]](https://github.com/kubernetes/kubernetes/blob/v1.37.0/staging/src/k8s.io/apiserver/pkg/apis/flowcontrol/bootstrap/default.go) [[22]](https://kubernetes.io/docs/concepts/cluster-administration/flow-control/)：`system:masters` 进豁免级；节点心跳进 `node-high`，kubelet 其他请求进 `system`；内置控制器的选主进 `leader-election`；kube-controller-manager、kube-scheduler 和 kube-system 的 ServiceAccount 进 `workload-high`；其余 ServiceAccount 进 `workload-low`；剩下的进 `global-default`；兜底的 `catch-all` 13 席、不排队。选主单独隔离的理由是：选主失败会让控制器重启，新控制器同步 Informer 又带来更贵的流量。

### 3.2 一个请求占几个席位、占多久

席位是并发单位，一个请求通常占 1 席，但大 LIST 会按估计的工作量占多席 [[22]](https://kubernetes.io/docs/concepts/cluster-administration/flow-control/)。估算规则在 `list_work_estimator.go` 里 [[7]](https://github.com/kubernetes/kubernetes/blob/v1.37.0/staging/src/k8s.io/apiserver/pkg/util/flowcontrol/request/list_work_estimator.go) [[23]](https://github.com/kubernetes/kubernetes/blob/v1.37.0/staging/src/k8s.io/apiserver/pkg/util/flowcontrol/request/config.go)：

- **按对象数**（`SizeBasedListCostEstimate` 关闭时）：每 100 个对象 1 席。走 etcd 且不带选择器时按 2 倍 `limit` 估，走缓存时按集合总数估；单请求上限 10 席。
- **按大小**（1.34 起 Beta 默认开 [[12]](https://kubernetes.io/docs/reference/command-line-tools-reference/feature-gates/)）：按「一次装进内存的对象数 × 平均对象大小」估，每 100,000 字节 1 席；走缓存时按流式编码最多 1,000,000 字节计，即最多 10 席；单请求上限 100 席。

两种算法之外还有一道按优先级的上限：$`\max(1, \min(\lceil 0.15 \times \text{名义席位} \rceil, \lfloor \text{名义席位} / H \rfloor))`$，源码注释说 15% 这个比例是为了在默认 600 席时保持原来的 10 席上限 [[6]](https://github.com/kubernetes/kubernetes/blob/v1.37.0/staging/src/k8s.io/apiserver/pkg/util/flowcontrol/apf_controller.go)。`workload-low` 的这个上限是 $`\min(37, 40) = 37`$ 席。

拿一个 400 MiB（419,430,400 字节）的 Pod 集合算：按对象数，走 etcd 的 LIST 算出 1,024 席，被 10 席上限截断；按大小，算出 4,195 席，被 37 席截断；走缓存时两种算法都是 10 席。席位宽度直接决定同一个优先级里能并发跑几个大 LIST：

![按大小计席后，大 LIST 并发从 24 个降到 6 个](assets/11-k8s-control-plane-overload/fig-07.svg)

10 席时 245 席里能并发 24 个，每个都是整包 LIST 的话瞬时内存约 46.88 GiB；37 席时只能并发 6 个，约 11.72 GiB。代价同样落在恢复时间上：每个 LIST 耗时 2 s（示意）时，前者每秒完成 12 个、后者 3 个，5,000 次重列分别排空 416.7 s 和 1666.7 s。按大小估席把内存保护放在了恢复速度前面。官方博客在 2024 年就说过，只有生态大多切到流式 WatchList 之后，LIST 的估价才能调高而不拖慢平均情况 [[4]](https://kubernetes.io/blog/2024/12/17/kube-apiserver-api-streaming/)。借入席位会让实际并发高于这组名义值。

占多久同样重要。watch 只在初始事件下发期间占席；写请求写完后还要按需通知的 watcher 数多占一段时间 [[22]](https://kubernetes.io/docs/concepts/cluster-administration/flow-control/)。官方最佳实践里有一段值得值班时记住：平时 1 s 完成的请求变成 60 s，请求量不变 APF 也会开始拒绝；多个优先级同时拒绝而负载没有明显变化，问题多半在控制面本身的性能。这就是利特尔定律，在席数等于到达率乘以服务时间（见 [CTL-02](./02-queueing-for-controllers.md)）。

### 3.3 公平：流、队列与洗牌分片

同一优先级里，请求按 FlowSchema 名加区分器（用户、命名空间或不区分）分成流 [[22]](https://kubernetes.io/docs/concepts/cluster-administration/flow-control/)。每个流用哈希从 $`Q`$ 个队列里抽 $`H`$ 个（一手牌），请求进其中工作量最小的队列，队列之间公平轮转出队 [[24]](https://github.com/kubernetes/enhancements/blob/master/keps/sig-api-machinery/1040-priority-and-fairness/README.md)。一个流最多能排队的请求数是 $`H \times \text{queueLengthLimit}`$，默认配置下大多数优先级是 6 × 50 = 300 个。

隔离来自组合数：8 个 worker 每客户分 2 个有 28 种组合，一个客户出问题只波及 1/28 [[25]](https://builder.aws.com/content/3F06NpJ8YeoIGP8VHTw4n81pFn8/workload-isolation-using-shuffle-sharding)；128 个队列抽 6 个有 5,423,611,200 种，KEP-1040 写的约 54 亿分之一就是重流与某个轻流抽到同一手牌的概率 [[24]](https://github.com/kubernetes/enhancements/blob/master/keps/sig-api-machinery/1040-priority-and-fairness/README.md)。

多个吵闹流时，轻流被完全挤占的概率是它的 $`H`$ 个队列都至少被一个吵闹流占用。按容斥原理：

$$
P(Q, H, E) = \sum_{k=0}^{H} (-1)^k \binom{H}{k} \left( \frac{\binom{Q-k}{H}}{\binom{Q}{H}} \right)^{E}
$$

这个式子复现了官方文档的洗牌分片表，例如 $`H=8, Q=64`$、16 个吵闹流时为 0.359351 [[22]](https://kubernetes.io/docs/concepts/cluster-administration/flow-control/)。代入三种默认配置：

| 配置 | E=1 | E=4 | E=16 | E=64 |
|---|---|---|---|---|
| Q=16, H=4（`leader-election`） | 0.05% | 19.36% | 96.03% | 100% |
| Q=64, H=6（`node-high`、`system`） | 约 0 | 0.07% | 24.2% | 98.9% |
| Q=128, H=6（`workload-*`、`global-default`） | 约 0 | 约 0 | 2.21% | 75.18% |

![同级吵闹流到 64 个时，128×6 的隔离也会失守](assets/11-k8s-control-plane-overload/fig-06.svg)

两点推论。第一，洗牌分片面向少数坏客户端，同一优先级里有几十个流同时重新 LIST，就超出了它的设计假设。第二，流怎么划分决定谁是一个流。`workload-low` 按用户区分，一个 DaemonSet 的 1,000 个 Pod 共用一个 ServiceAccount 就是一个流：最多排 300 个请求，每 Pod 5 QPS 合计潜在的 5,000 QPS 被压进 6 个队列，其他组件安全了，这个 DaemonSet 自己的请求在互相挤。官方文档建议多实例的控制器用不同用户名认证，让它们成为不同的流 [[22]](https://kubernetes.io/docs/concepts/cluster-administration/flow-control/)。

### 3.4 拒绝之后：`Retry-After` 与客户端重试

APF 拒绝时返回 429 和 `Retry-After` 头 [[26]](https://github.com/kubernetes/kubernetes/blob/v1.37.0/staging/src/k8s.io/apiserver/pkg/util/flowcontrol/dropped_requests_tracker.go)。这个值是一个按优先级运行的小控制器：初值 1 s；最近 `Retry-After` 秒内被拒的请求不少于它的 3 倍就翻倍，上限 32 s，两次翻倍至少间隔当前值；被拒的少于它时减 1。源码注释说这是模仿 TCP。从第一次翻倍到 32 s 至少还要 30 s。

client-go 的 REST 客户端收到带 `Retry-After` 的 429 时，默认最多重试 10 次 [[27]](https://github.com/kubernetes/client-go/blob/v0.37.0/rest/request.go)，一次调用最多变成 11 次请求。被拒请求的重试会再次进入 APF，重试放大的算术与重试预算见 [CTL-07](./07-retry-budget-deadline.md)。过载刚开始时 `Retry-After` 还短、客户端退避也在前几档，两者都要几十秒才拉开。

## 第 4 章 · 客户端限速：令牌桶、工作队列与并发度

APF 是全局的，客户端限速是每个进程各自的。控制器恢复要多久，由 REST 令牌桶、工作队列限速器、worker 数量三层中最慢的一层决定。

### 4.1 REST 客户端的令牌桶

client-go 的 `rest.Config` 未设置时用 5 QPS、Burst 10 [[8]](https://github.com/kubernetes/client-go/blob/v0.37.0/rest/config.go)。kube-controller-manager 的默认值是 20 QPS、Burst 30 [[9]](https://kubernetes.io/docs/reference/command-line-tools-reference/kube-controller-manager/)。controller-runtime 在 v0.21.0 停止默认启用客户端限速，需要原行为时把 QPS 设为 20、Burst 设为 30 [[10]](https://github.com/kubernetes-sigs/controller-runtime/releases/tag/v0.21.0)；对应 PR 给的理由是 SIG API Machinery 建议在 1.22 及以上版本关掉客户端限速、依赖 APF [[33]](https://github.com/kubernetes-sigs/controller-runtime/pull/3119)。

令牌桶只管单个进程：1,000 个各 5 QPS 的 DaemonSet Pod 合计 5,000 QPS，能约束总数的只有 APF。对单副本控制器，令牌桶反而常是恢复瓶颈，卡住的时间见 `rest_client_rate_limiter_duration_seconds` [[28]](https://kubernetes.io/docs/reference/instrumentation/metrics/)。

### 4.2 排空积压需要多久

控制器重启时，Informer 首次同步会把所有对象作为新增事件放进工作队列。设有 $`N`$ 个键，每次协调调用 $`c`$ 次 API、耗时 $`t`$，有 $`W`$ 个 worker，令牌桶参数为 $`(\text{QPS}, B)`$，排空时间约为：

$$
T \approx \max\left( \frac{N c - B}{\text{QPS}},\ \frac{N t}{W} \right)
$$

取 $`N = 10{,}000`$、$`c = 2`$、$`W = 5`$、$`t = 50`$ ms（示意参数）。worker 项是 100.0 s；令牌桶项在 5 QPS 时是 3998.0 s，20 QPS 时是 998.5 s，加 worker 没用。关闭客户端限速后排空降到 100.0 s，200 req/s（10,000 × 2 / 100）直接到达 APF。

![控制器重启后排空 10,000 个键，瓶颈在客户端令牌桶](assets/11-k8s-control-plane-overload/fig-08.svg)

### 4.3 工作队列的两层限速

协调失败时，控制器调用 `AddRateLimited` 把键放回队列。client-go 默认的控制器限速器取两者的较大值 [[11]](https://github.com/kubernetes/client-go/blob/v0.37.0/util/workqueue/default_rate_limiters.go)：

- **每个键的指数退避**：第 $`k+1`$ 次失败（$`k`$ 从 0 计）等待 $`\min(1000\ \text{s},\ 5\ \text{ms} \times 2^k)`$。$`k = 10`$ 时 5.12 s，$`k = 17`$ 时 655.36 s，$`k = 18`$ 起封顶 1000 s；封顶之前累计等待 1310.715 s，约 21.8 分钟。
- **全局令牌桶**：10 QPS、桶深 100，源码注释写明它只管重试速度，而且是整体的，不按键区分。

全局桶相当于每个工作队列（通常一个控制器一个）一份重试预算：1,000 个键同时失败，重试摊到 90.0 s 里；5,000 个摊到 490.0 s。这对 API Server 是保护，对恢复是延迟。每键退避的副作用是另一面：连续失败 18 次的键下次要等 1000 s，故障早已消失它还在等。控制器在协调成功后调用 `Forget` 清零该键的失败计数，状态回写借此绕过退避形成的热循环见 [CTL-12](./12-reconcile-automation-blast-radius.md)。可以用 `workqueue_depth` 和 `workqueue_retries_total` 区分「积压在等 worker」和「积压在等重试」[[28]](https://kubernetes.io/docs/reference/instrumentation/metrics/)。

### 4.4 三层限速怎样配合

各层时间常数差别很大：REST 令牌桶是秒级，工作队列全局桶在几百个失败键时是分钟级，每键退避封顶 1000 s，服务端 `Retry-After` 在 1 到 32 s，Reflector 退避在 0.8 到 60 s。配置上的取舍：

1. **客户端 QPS 按所属优先级的席位定**。所有副本的 QPS × 每请求席位 × 平均耗时就是稳态占席数；它接近该级名义席位后，再调高 QPS 只是把排队从客户端挪到 APF。
2. **worker 数只在令牌桶不是瓶颈时有用**，即 $`W > t \times \text{QPS} / c`$ 之后再加 worker 没有收益。上面的例子里这个界是 $`0.05 \times 20 / 2 = 0.5`$，5 个 worker 已经过量。
3. **关闭客户端限速等于把整形交给 APF**。这对大多数控制器是合理的默认，前提是该组件有专门划分的 FlowSchema 和优先级，没有和其他第三方组件挤在 `workload-low` 里。

## 第 5 章 · 典型故障与公开事故：锁在控制面外、无界重试与批量 LIST

三起公开事故对应回路的三个位置：OpenAI 是修复动作本身要经过过载的控制面；Pinterest 是客户端重试没有上界；Palark 描述的是单一组件批量 LIST 且未在 APF 里隔离。最后一节是示意场景。

### 5.1 【公开事故】OpenAI 2024-12-11：控制面被压垮，删除肇事服务也要经过它

OpenAI 在 2024 年 12 月 11 日部署了一个采集 Kubernetes 控制面指标的新遥测服务（复盘正文写部署于太平洋时间 15:12，时间线写变更在 14:51 到 15:20 推到所有集群）。它的配置让每个集群的每个节点都执行开销很大的 Kubernetes API 操作，开销随集群规模增长；数千个节点同时执行，压垮了 API Server，大多数大集群的控制面宕机 [[29]](https://status.openai.com/incidents/ctrsv3lwd797)。变更在预发集群测过，没有发现问题，影响只出现在超过一定规模的集群上；部署前评估了各集群的资源用量，没有评估 API Server 的负载。复盘没有说明是哪一类 API 操作，也没有提到 LIST、watch 或 APF，以下分析不对此做推断。

从 15:16 客户影响开始到 19:38 全部恢复共 262 分钟，时间线和 DNS 缓存怎样推迟了故障显现，见 [SRE-23](https://zyaochen.github.io/sre-runbook/23-ai-infra-reliability/) 的复盘 [[29]](https://status.openai.com/incidents/ctrsv3lwd797)。

和本篇最相关的是止血。修复要删除这个服务，删除要访问 Kubernetes API，而 API 正被它压垮，复盘称之为被锁在外面 [[29]](https://status.openai.com/incidents/ctrsv3lwd797)。工程师并行推进三条线：缩小集群规模，降低总 API 负载；封锁到 Kubernetes 管理 API 的网络访问，挡住新的高开销请求；扩容 API Server 处理积压，好把修复推下去。用本篇的语言说，分别是减少客户端数 $`M`$、在 APF 之外的网络层弃载、增加服务容量。

改进项里有两条在流控层面：break-glass 机制，保证工程师任何情况下都能访问 API Server；为集群启动必需的资源改进缓存并加入动态限速 [[29]](https://status.openai.com/incidents/ctrsv3lwd797)。APF 豁免级只保证管理员请求不排队，保护不了内存，实例在 OOM 边缘反复重启时，被豁免的请求也可能无处可去；这是推断，复盘没有说明其 APF 配置。

### 5.2 【公开事故】Pinterest 2020：kubelet 的无界重试把 API Server 负载推高 7 倍

Pinterest 在 2021 年的工程博客里回顾了 2020 年的两次控制面故障 [[20]](https://medium.com/pinterest-engineering/scaling-kubernetes-with-assurance-at-pinterest-a23f821168da)。2020 年初，一个集群的 Pod 创建突然达到规划容量的约 3 倍，自动扩缩拉起 900 个节点；API Server 先是延迟尖峰和错误率上升，随后被 OOM 杀掉。kubelet 的无界重试让 API Server 负载跳升 7 倍，突发写入让 etcd 达到总数据量上限、拒绝所有写请求。恢复靠 etcd 压缩、碎片整理、解除告警，并临时扩容主节点（etcd 配额锁死见 [DATA-08](https://zyaochen.github.io/sre-data/08-etcd-zk-controlplane/)）。同年晚些时候，一个组件的 bug 产生大量列出所有 Pod 和节点的昂贵查询，API Server 再次被 OOM 杀掉，该组件随后被回滚。

复盘给出的关键原因正是 2.3 节的机制：旧版 Reflector 处理错误时重试没有上界，API Server 被 OOM 杀掉时，全集群的 Reflector 很容易同步起来 [[20]](https://medium.com/pinterest-engineering/scaling-kubernetes-with-assurance-at-pinterest-a23f821168da)。改进分三层：向社区提交补丁，给 Reflector 的 ListWatch 重试加指数退避和抖动，复盘指出这在 kubelet 侧尤其关键；按估算负载调大 API Server 的读写并发上限，超出时返回 429；调大 watch cache，让断线的客户端更可能续上事件流。

### 5.3 【公开事故】Palark 2023：Cilium 代理批量 LIST，内存到 50 GB

Palark 在 2023 年 6 月的博客里描述了它运维的一个客户集群（超过 200 个节点）的故障 [[30]](https://palark.com/blog/kubernetes-api-flow-control-management/)：Cilium 的 Pod 大量发 LIST 请求，API Server 内存最高到 50 GB，一台耗尽崩溃后请求转到另一台，再崩一次，生产环境实际不可用。临时止血是把控制面节点从 8 核 16 GB 扩到 16 核 64 GB，第一次扩容不够，又扩了一次才稳定。

根治手段是 APF。他们为 Cilium 的 ServiceAccount 组建了一个 FlowSchema，只匹配 `cilium.io` API 组的 `list` 动词、按用户区分，指向一个新的 PriorityLevelConfiguration：份额 5，16 个队列，手牌 4，队列长度 50，超限排队 [[30]](https://palark.com/blog/kubernetes-api-flow-control-management/)。之后重启 Cilium 代理不再引起明显的内存变化，控制面节点恢复了原来的规格。用 3.1 节的算法复算：默认 245 份加上 5 份是 250 份，新优先级的名义席位是 $`\lceil 600 \times 5 / 250 \rceil = 12`$；单个流最多排 4 × 50 = 200 个请求。其他优先级都忙时，Cilium 的 LIST 只能在这 12 席里排队，同时跑的大 LIST 有了上限，内存峰值随之受限，排不上队的变成 429 交给客户端退避；按 1.26 起的借用机制，其他级空闲时它还能借到席位；Palark 的清单用的是 `flowcontrol.apiserver.k8s.io/v1beta1`（1.26 起不再提供），当时的集群还没有借用。代价是 Cilium 同步变慢，网络策略随之滞后，这一点要另行监控。

### 5.4 【示意】API Server 滚动升级后的重新 LIST 风暴

以下为按机制构造的示意场景，数字为算例。

一个集群有 3 台 API Server，5,000 个节点代理共用一个 ServiceAccount，各开一个 Informer 监听一个 400 MiB 的集合（51,200 个 8 KiB 对象）。etcd 版本低于 v3.4.31，一致读仍走 etcd。滚动升级第一台 API Server 时，它上面约 1,667 个 watch 断开，大部分在另外两台的历史窗口内续上，少数版本号过期，按 1.1 节的逻辑用最后见过的版本号、不分页做全量 LIST，由 watch cache 整包返回；这个版本号再不可用时才退到一致读。

16 个客户端同时进入全量 LIST，按 2.2 节的系数需要 31.25 GiB 临时内存，超过了某一台 API Server 的上限，它 OOM 重启，上面的 watch 又全部断开，这次退避计时器同时起跑，第一轮重试集中在 0.8 s 里。所有代理在 `workload-low` 里是同一个流，最多排 300 个请求，其余收到 429；`Retry-After` 与 Reflector 退避一起翻倍，重试要到 30 到 60 s 的区间才稳定。如果 5,000 个代理都要重新 LIST，按 10 席一个、每个 2 s，这一级同时只能跑 24 个、每秒完成 12 个，全部重新同步要 416.7 s 以上，这期间代理看到的都是断线前的数据。

打断这条环的办法：升级 etcd 让一致读走缓存；在 1.34 及以上版本保持 `WatchList` 与流式编码开启，代理改用支持 `WatchListClient` 的 client-go，单路内存降到约 2 MiB；给代理单独的 FlowSchema 和优先级，席位按内存预算倒推；升级时等新实例 `/readyz` 就绪后再摘下一台；能用字段选择器只取本节点对象的，就不整包拉取。

## 第 6 章 · Runbook：控制面过载时逐项检查

- [ ] **确认是不是 APF 在拒绝**：`kubectl get --raw /metrics | grep apiserver_flowcontrol_rejected_requests_total`，按 `priority_level` 和 `reason` 看增量 [[28]](https://kubernetes.io/docs/reference/instrumentation/metrics/)。只有一个优先级在拒绝，查该级的客户端；多个优先级同时拒绝而请求量没有明显变化，按 3.2 节转查 API Server 和 etcd 的耗时 [[22]](https://kubernetes.io/docs/concepts/cluster-administration/flow-control/)。
- [ ] **看排队和等待**：`apiserver_flowcontrol_current_inqueue_requests` 与 `apiserver_flowcontrol_request_wait_duration_seconds` 的 p99 [[22]](https://kubernetes.io/docs/concepts/cluster-administration/flow-control/)。等待超过 1 s 且持续上升，该级席位已长期满载；`apiserver_request_duration_seconds` 对照官方 SLO：单对象调用 p99 ≤ 1 s，命名空间或集群范围的只读调用 p99 ≤ 30 s（按集群·天）[[31]](https://github.com/kubernetes/community/blob/master/sig-scalability/slos/api_call_latency.md)。
- [ ] **定位占席的流**：`kubectl get --raw /debug/api_priority_and_fairness/dump_priority_levels`，再用 `dump_queues` 和 `dump_requests?includeRequestDetails=1` 找到排队最多的流和用户 [[32]](https://kubernetes.io/docs/reference/debug-cluster/flow-control/)。
- [ ] **确认某个请求落在哪一级**：`kubectl get pods -v=8` 看响应头 `X-Kubernetes-PF-FlowSchema-UID` 和 `X-Kubernetes-PF-PriorityLevel-UID`，再用 `kubectl get flowschemas -o custom-columns=uid:{metadata.uid},name:{metadata.name}` 对照名称 [[32]](https://kubernetes.io/docs/reference/debug-cluster/flow-control/)。
- [ ] **识别重新 LIST 风暴**：`rate(apiserver_request_total{verb="LIST"}[1m])` 相对平时超过 10 倍，同时 `apiserver_longrunning_requests{verb="WATCH"}` 下跌，即有大批 watch 断开后在重新 LIST。`apiserver_storage_list_total{storage="etcd"}` 上升说明 LIST 穿透到了 etcd（1.37 起这个指标同时统计 watch cache 提供的 LIST，用 `storage` 标签区分）。
- [ ] **看内存而不只看 CPU**：API Server 内存几十秒内涨幅超过上限的 30% 而 CPU 不高，按内存问题处理，扩容优先加内存，APF 对内存的保护有限 [[4]](https://kubernetes.io/blog/2024/12/17/kube-apiserver-api-streaming/)。
- [ ] **核对特性开关**：按 2.4 节表格确认 API Server 版本与各开关状态 [[12]](https://kubernetes.io/docs/reference/command-line-tools-reference/feature-gates/)；etcd 低于 v3.4.31 / v3.5.13 时一致读会退回 etcd [[13]](https://kubernetes.io/blog/2024/08/15/consistent-read-from-cache-beta/)。
- [ ] **检查 watch cache 初始化**：`apiserver_watch_cache_initializations_total` 在故障窗口内增加，说明有实例重建了缓存，这段时间内的 WATCH 与不分页 LIST 会收到 429 [[1]](https://kubernetes.io/docs/reference/using-api/api-concepts/)。
- [ ] **找出大 LIST 的来源**：对 `apiserver_request_total{verb="LIST"}` 按 `resource` 排序，审计日志按 `user.username` 聚合；单个 ServiceAccount 占 LIST 总量一半以上，为它单独建 FlowSchema 和优先级（参考 5.3 节）[[30]](https://palark.com/blog/kubernetes-api-flow-control-management/)。
- [ ] **检查客户端限速**：`rest_client_rate_limiter_duration_seconds` 的 p99 超过 1 s，说明客户端令牌桶是瓶颈；按 4.2 节公式核对 QPS、Burst 与积压键数，并确认组件是否用 controller-runtime v0.21.0 以上的默认值。
- [ ] **检查工作队列**：`workqueue_depth` 高而 `workqueue_retries_total` 增速低，是 worker 或 QPS 不够；重试增速接近每控制器 10 次/秒，是全局重试桶在限速 [[11]](https://github.com/kubernetes/client-go/blob/v0.37.0/util/workqueue/default_rate_limiters.go)。
- [ ] **准备进入控制面的后路**：确认管理员凭据属于 `system:masters` 或有专门的高优先级 FlowSchema [[22]](https://kubernetes.io/docs/concepts/cluster-administration/flow-control/)；API Server 已在反复 OOM 时，参考 5.1 节先在网络层封住高开销客户端、减少客户端数，再删除或回滚 [[29]](https://status.openai.com/incidents/ctrsv3lwd797)。

## 延伸阅读

- 📎 [CTL-02｜控制论底座｜排队论给控制器的约束：利特尔定律、利用率拐点、尾延迟放大与滞后信号](./02-queueing-for-controllers.md)：席位数、到达率与服务时间的关系。
- 📎 [CTL-03｜控制论底座｜亚稳态故障：触发与维持效应、迟滞环、重试放大与恢复所需的降载深度](./03-metastable-failures.md)：重新 LIST 风暴为何在触发消失后还能自我维持。
- 📎 [CTL-07｜过载与准入｜重试预算与截止时间传播：重试放大算术、客户端自适应限流与 deadline 透传](./07-retry-budget-deadline.md)：429 重试与 `Retry-After` 的放大算术。
- 📎 [CTL-12｜伸缩与编排｜协调循环与自动化爆炸半径：选主、reconcile 风暴、级联驱逐与速率护栏](./12-reconcile-automation-blast-radius.md)：协调循环的热循环、选主与级联驱逐。
- 📎 [DATA-08｜共识与协调｜元数据控制面高可用：etcd BoltDB 配额锁死、碎片压缩、Watch 内存风暴与 ZooKeeper 会话闪断](https://zyaochen.github.io/sre-data/08-etcd-zk-controlplane/)：etcd 一侧的配额、压缩与 watch 实现。
- 📎 [SRE-18｜云原生｜Kubernetes 时代的 SRE：控制循环、声明式与工作负载生命周期](https://zyaochen.github.io/sre-runbook/18-kubernetes-sre/)：控制循环与声明式的运维方法论。
- 📎 [SRE-23｜AI 时代｜AI 基础设施的可靠性：GPU 集群、训练作业、推理服务](https://zyaochen.github.io/sre-runbook/23-ai-infra-reliability/)：OpenAI 2024-12-11 事故的完整经过。

## 参考文献

[1] Kubernetes. Kubernetes API Concepts (2026) [https://kubernetes.io/docs/reference/using-api/api-concepts/](https://kubernetes.io/docs/reference/using-api/api-concepts/)

[2] Kubernetes. client-go tools/cache/reflector.go, v0.37.0 (2026) [https://github.com/kubernetes/client-go/blob/v0.37.0/tools/cache/reflector.go](https://github.com/kubernetes/client-go/blob/v0.37.0/tools/cache/reflector.go)

[3] Kubernetes Enhancements. KEP-3157: Allow informers for getting a stream of data instead of chunking (2022) [https://github.com/kubernetes/enhancements/blob/master/keps/sig-api-machinery/3157-watch-list/README.md](https://github.com/kubernetes/enhancements/blob/master/keps/sig-api-machinery/3157-watch-list/README.md)

[4] S. Schimanski, W. Tyczynski, L. Szaszkiewicz. Enhancing Kubernetes API Server Efficiency with API Streaming, Kubernetes Blog (2024) [https://kubernetes.io/blog/2024/12/17/kube-apiserver-api-streaming/](https://kubernetes.io/blog/2024/12/17/kube-apiserver-api-streaming/)

[5] Kubernetes. apiserver/pkg/apis/flowcontrol/bootstrap/default.go, v1.37.0 (2026) [https://github.com/kubernetes/kubernetes/blob/v1.37.0/staging/src/k8s.io/apiserver/pkg/apis/flowcontrol/bootstrap/default.go](https://github.com/kubernetes/kubernetes/blob/v1.37.0/staging/src/k8s.io/apiserver/pkg/apis/flowcontrol/bootstrap/default.go)

[6] Kubernetes. apiserver/pkg/util/flowcontrol/apf_controller.go, v1.37.0 (2026) [https://github.com/kubernetes/kubernetes/blob/v1.37.0/staging/src/k8s.io/apiserver/pkg/util/flowcontrol/apf_controller.go](https://github.com/kubernetes/kubernetes/blob/v1.37.0/staging/src/k8s.io/apiserver/pkg/util/flowcontrol/apf_controller.go)

[7] Kubernetes. apiserver/pkg/util/flowcontrol/request/list_work_estimator.go, v1.37.0 (2026) [https://github.com/kubernetes/kubernetes/blob/v1.37.0/staging/src/k8s.io/apiserver/pkg/util/flowcontrol/request/list_work_estimator.go](https://github.com/kubernetes/kubernetes/blob/v1.37.0/staging/src/k8s.io/apiserver/pkg/util/flowcontrol/request/list_work_estimator.go)

[8] Kubernetes. client-go rest/config.go, v0.37.0 (2026) [https://github.com/kubernetes/client-go/blob/v0.37.0/rest/config.go](https://github.com/kubernetes/client-go/blob/v0.37.0/rest/config.go)

[9] Kubernetes. kube-controller-manager command line reference (2026) [https://kubernetes.io/docs/reference/command-line-tools-reference/kube-controller-manager/](https://kubernetes.io/docs/reference/command-line-tools-reference/kube-controller-manager/)

[10] Kubernetes SIGs. controller-runtime v0.21.0 release notes (2025) [https://github.com/kubernetes-sigs/controller-runtime/releases/tag/v0.21.0](https://github.com/kubernetes-sigs/controller-runtime/releases/tag/v0.21.0)

[11] Kubernetes. client-go util/workqueue/default_rate_limiters.go, v0.37.0 (2026) [https://github.com/kubernetes/client-go/blob/v0.37.0/util/workqueue/default_rate_limiters.go](https://github.com/kubernetes/client-go/blob/v0.37.0/util/workqueue/default_rate_limiters.go)

[12] Kubernetes. Feature Gates (2026) [https://kubernetes.io/docs/reference/command-line-tools-reference/feature-gates/](https://kubernetes.io/docs/reference/command-line-tools-reference/feature-gates/)

[13] M. Siarkowicz. Kubernetes v1.31: Accelerating Cluster Performance with Consistent Reads from Cache, Kubernetes Blog (2024) [https://kubernetes.io/blog/2024/08/15/consistent-read-from-cache-beta/](https://kubernetes.io/blog/2024/08/15/consistent-read-from-cache-beta/)

[14] M. Siarkowicz. Kubernetes v1.34: Snapshottable API server cache, Kubernetes Blog (2025) [https://kubernetes.io/blog/2025/09/09/kubernetes-v1-34-snapshottable-api-server-cache/](https://kubernetes.io/blog/2025/09/09/kubernetes-v1-34-snapshottable-api-server-cache/)

[15] Kubernetes. client-go tools/pager/pager.go, v0.37.0 (2026) [https://github.com/kubernetes/client-go/blob/v0.37.0/tools/pager/pager.go](https://github.com/kubernetes/client-go/blob/v0.37.0/tools/pager/pager.go)

[16] Kubernetes. kube-apiserver command line reference (2026) [https://kubernetes.io/docs/reference/command-line-tools-reference/kube-apiserver/](https://kubernetes.io/docs/reference/command-line-tools-reference/kube-apiserver/)

[17] Kubernetes Enhancements. KEP-956: Watch Bookmark (2019) [https://github.com/kubernetes/enhancements/blob/master/keps/sig-api-machinery/956-watch-bookmark/README.md](https://github.com/kubernetes/enhancements/blob/master/keps/sig-api-machinery/956-watch-bookmark/README.md)

[18] Kubernetes SIG Scalability. Kubernetes Scalability thresholds (2026) [https://github.com/kubernetes/community/blob/master/sig-scalability/configs-and-limits/thresholds.md](https://github.com/kubernetes/community/blob/master/sig-scalability/configs-and-limits/thresholds.md)

[19] M. Siarkowicz, W. Fu. Kubernetes v1.33: Streaming List responses, Kubernetes Blog (2025) [https://kubernetes.io/blog/2025/05/09/kubernetes-v1-33-streaming-list-responses/](https://kubernetes.io/blog/2025/05/09/kubernetes-v1-33-streaming-list-responses/)

[20] A. Qian. Scaling Kubernetes with Assurance at Pinterest, Pinterest Engineering Blog (2021) [https://medium.com/pinterest-engineering/scaling-kubernetes-with-assurance-at-pinterest-a23f821168da](https://medium.com/pinterest-engineering/scaling-kubernetes-with-assurance-at-pinterest-a23f821168da)

[21] Kubernetes. Feature Gates (removed) (2026) [https://kubernetes.io/docs/reference/command-line-tools-reference/feature-gates-removed/](https://kubernetes.io/docs/reference/command-line-tools-reference/feature-gates-removed/)

[22] Kubernetes. API Priority and Fairness (2026) [https://kubernetes.io/docs/concepts/cluster-administration/flow-control/](https://kubernetes.io/docs/concepts/cluster-administration/flow-control/)

[23] Kubernetes. apiserver/pkg/util/flowcontrol/request/config.go, v1.37.0 (2026) [https://github.com/kubernetes/kubernetes/blob/v1.37.0/staging/src/k8s.io/apiserver/pkg/util/flowcontrol/request/config.go](https://github.com/kubernetes/kubernetes/blob/v1.37.0/staging/src/k8s.io/apiserver/pkg/util/flowcontrol/request/config.go)

[24] Kubernetes Enhancements. KEP-1040: Priority and Fairness for API Server Requests (2019) [https://github.com/kubernetes/enhancements/blob/master/keps/sig-api-machinery/1040-priority-and-fairness/README.md](https://github.com/kubernetes/enhancements/blob/master/keps/sig-api-machinery/1040-priority-and-fairness/README.md)

[25] C. MacCarthaigh. Workload isolation using shuffle-sharding, Amazon Builders' Library (2019) [https://builder.aws.com/content/3F06NpJ8YeoIGP8VHTw4n81pFn8/workload-isolation-using-shuffle-sharding](https://builder.aws.com/content/3F06NpJ8YeoIGP8VHTw4n81pFn8/workload-isolation-using-shuffle-sharding)

[26] Kubernetes. apiserver/pkg/util/flowcontrol/dropped_requests_tracker.go, v1.37.0 (2026) [https://github.com/kubernetes/kubernetes/blob/v1.37.0/staging/src/k8s.io/apiserver/pkg/util/flowcontrol/dropped_requests_tracker.go](https://github.com/kubernetes/kubernetes/blob/v1.37.0/staging/src/k8s.io/apiserver/pkg/util/flowcontrol/dropped_requests_tracker.go)

[27] Kubernetes. client-go rest/request.go, v0.37.0 (2026) [https://github.com/kubernetes/client-go/blob/v0.37.0/rest/request.go](https://github.com/kubernetes/client-go/blob/v0.37.0/rest/request.go)

[28] Kubernetes. Kubernetes Metrics Reference (2026) [https://kubernetes.io/docs/reference/instrumentation/metrics/](https://kubernetes.io/docs/reference/instrumentation/metrics/)

[29] OpenAI. API, ChatGPT & Sora Facing Issues, OpenAI Status incident report (2024) [https://status.openai.com/incidents/ctrsv3lwd797](https://status.openai.com/incidents/ctrsv3lwd797)

[30] D. Romanenko. Kubernetes API and flow control: Managing request quantity and queuing procedure, Palark Blog (2023) [https://palark.com/blog/kubernetes-api-flow-control-management/](https://palark.com/blog/kubernetes-api-flow-control-management/)

[31] Kubernetes SIG Scalability. API call latency SLIs/SLOs details (2026) [https://github.com/kubernetes/community/blob/master/sig-scalability/slos/api_call_latency.md](https://github.com/kubernetes/community/blob/master/sig-scalability/slos/api_call_latency.md)

[32] Kubernetes. Flow control, Debug cluster reference (2026) [https://kubernetes.io/docs/reference/debug-cluster/flow-control/](https://kubernetes.io/docs/reference/debug-cluster/flow-control/)

[33] Kubernetes SIGs. controller-runtime PR #3119: Config: Disable client-side ratelimiter by default (2025) [https://github.com/kubernetes-sigs/controller-runtime/pull/3119](https://github.com/kubernetes-sigs/controller-runtime/pull/3119)

---

上一篇：[CTL-10｜伸缩与编排｜预测式扩缩与容量缓冲：预测误差、提前量、缓冲量算术与预测失效时的回退](./10-predictive-scaling-headroom.md) · [目录](./README.md) · 下一篇：[CTL-12｜伸缩与编排｜协调循环与自动化爆炸半径：选主、reconcile 风暴、级联驱逐与速率护栏](./12-reconcile-automation-blast-radius.md)
