# CTL-16｜变更控制｜功能开关与熔断开关：评估一致性、开关依赖、过期开关清理与开关系统自身故障

> **一句话**：功能开关是装在每个进程里的一个小控制器：开关服务给出设定，SDK 缓存决定它看到的设定有多旧，评估函数用规则、上下文和哈希算出取值，开关点切换代码路径。它坏的方式和别的控制器一样：各副本算出的值不一致，失联时停在一个没人检查过的默认值上，熔断开关自己的那段代码从没走过，过期开关留下随时可能被重新激活的旧路径。
>
> 🎯 **这篇文档解决什么问题**：线上有四个反直觉现象。两个服务的开关都设在 10%，却有 18% 的用户在两边看到不同的结果；开关服务故障的两个半小时里，有本地缓存的进程照常运行，恢复以后才发现一部分进程再也收不到开关更新，直到被重启；按下一个用过多次、有标准流程的熔断开关，带来了一次约 25 分钟、影响约 28% HTTP 流量的故障；一段停用 9 年的旧功能，因为新代码复用了它的标志位而重新运行。
>
> 使用方式：第 1 章把开关拆成回路，讲四类开关、评估位置和翻转时延；第 2 章算评估一致性；第 3 章讲默认值、本地缓存和开关服务不可用时进程停在哪里；第 4 章讲熔断开关的独立路径、开关依赖和过期开关清理；第 5 章读两起公开事故和一个示意场景。值班排障可直接翻到第 6 章。文中公开资料核对于 2026 年 12 月。

## 导读 · 先给结论

- **按轮询的默认间隔，一次翻转要约 15 到 60 秒才到达全部副本**：Facebook 的配置系统从提交到几十万台服务器的基线时延约 14.5 s，由提交 5 s、拉取 5 s、分发 4.5 s 组成[[1]](https://sigops.org/s/conferences/sosp/2015/current/2015-Monterey/printable/008-tang.pdf)；Unleash 后端 SDK 默认每 15 s 刷新一次，前端 SDK 是 15 s 到 60 s[[2]](https://docs.getunleash.io/reference/sdks)。这段时间里，同一个开关在机群上同时有新旧两个值。
- **评估一致性由哈希输入决定**：LaunchDarkly 用旗标键、盐和上下文属性拼接后的 SHA1 分桶，权重以 100,000 为满[[3]](https://launchdarkly.com/docs/sdk/concepts/flag-evaluation-rules)；Unleash 用 MurmurHash 把 groupId 与用户字段映射到 0 到 100[[4]](https://docs.getunleash.io/reference/stickiness)；flagd 用 murmur3[[5]](https://flagd.dev/reference/custom-operations/fractional-operation/)。两个服务各自用不同的哈希或分桶键做 10% 灰度，18.0% 的用户两边看到的值不同；调用链上有 5 个这样的服务，比例是 41.0%。
- **开关服务失联时，热进程没事，新进程落到代码默认值**：OpenFeature 规范要求评估调用在异常时一律返回调用方给的默认值[[6]](https://openfeature.dev/specification/sections/flag-evaluation)；Unleash SDK 没有任何旗标数据时，全部按关闭或默认值处理[[2]](https://docs.getunleash.io/reference/sdks)。按示意参数，151 分钟的失联期间，平均寿命 24 h 的进程约有 10.0% 会重启，平均寿命 6 h 时是 34.3%。
- **熔断开关最危险的是它自己那段代码**：Cloudflare 2025-12-05 的熔断开关有标准操作流程、用过多次，那天第一次作用在动作为 `execute` 的规则上，一段存在多年的 Lua 代码访问空值，约 28% 的 HTTP 流量返回 500，持续约 25 分钟[[7]](https://blog.cloudflare.com/5-december-2025-outage/)。AWS 的经验是很少触发的退路会带着潜伏缺陷，几个月甚至几年后才暴露[[8]](https://aws.amazon.com/builders-library/avoiding-fallback-in-distributed-systems/)。
- **过期开关是有持有成本的库存**：Uber 的 Piranha 在 2017-12 到 2019-05 间为 1,381 个过期开关生成清理改动，占全部开关的 17%，其中 65% 未经修改直接合入[[9]](https://doi.org/10.1145/3377813.3381350)。每周新增 20 个开关、平均活 180 天，按利特尔定律线上同时有 514 个。Knight Capital 2012 年的新代码复用了一个旧功能的标志位，那个旧功能 2003 年就停用了[[10]](https://www.sec.gov/files/litigation/admin/2013/34-70694.pdf)。

本篇在全书四个维度里的位置：护栏与回退是主线，默认值、最后已知值和熔断开关都是控制器失灵时的停靠点；信号与时延对应 SDK 缓存的年龄和翻转的传播时延；执行与爆炸半径对应灰度比例和分桶方式，它决定一次翻转影响哪些用户、影响是否一致；增益与稳定出现在开关服务恢复后的重连惊群上。配置的推送通道和最后已知良好版本见 [CTL-13](./13-config-push-poison-pill.md)，二进制的渐进发布见 [CTL-14](./14-progressive-delivery-controllers.md)，实验组与对照组的统计判定见 [CTL-15](./15-canary-sequential-testing.md)，自动熔断器见 [CTL-08](./08-circuit-breaker-outlier.md)。功能开关的基本用法和「部署与发布分离」的方法论在 SRE-RunBook 的 [SRE-09](https://zyaochen.github.io/sre-runbook/09-change-management/) 第 7 章，本篇不重讲。

![开关是每个进程里的控制器，缓存决定它看到多旧的设定](assets/16-feature-flags-kill-switch/fig-01.svg)

| 章节 | 回答的线上问题 | 核心机制 | 首选工具 |
|---|---|---|---|
| 第 1 章 · 开关是一个控制器 | 这个开关是哪一类、在哪里评估、翻转多久生效 | 四类开关、服务端与客户端评估、轮询与推送 | 开关清单与类型、SDK 刷新间隔 |
| 第 2 章 · 评估一致性 | 同一用户为什么在两个服务看到不同值 | 分桶哈希、分桶键、传播窗口 | 离线对比多个 SDK 的评估结果 |
| 第 3 章 · 默认值与失联 | 开关服务挂了，进程停在哪个值上 | 默认值、最后已知值、引导文件、不可恢复错误 | 评估原因（reason）分布、SDK 日志 |
| 第 4 章 · 熔断开关、依赖与清理 | 开关系统故障时能否关掉功能，开关怎么越积越多 | 独立关闭路径、开关路径演练、前置开关、库存 | 本地覆盖、开关演练记录、过期开关列表 |
| 第 5 章 · 公开事故 | 开关自己出事是什么样子 | 熔断开关首次作用于新类型、SDK 永久放弃重连 | 官方复盘与状态页原文 |
| 第 6 章 · Runbook | 值班时怎么查、怎么关、怎么恢复 | 12 条检查项 | 命令与阈值 |

## 第 1 章 · 开关是一个控制器：四类开关、评估位置与翻转时延

开关看上去只是一个 `if`，它的行为却由一条回路决定：谁来翻、翻到哪里、多久生效、失联时取什么值。这一章先把这条回路的要素和参数定下来。

### 1.1 四类开关的寿命和动态性不同

Pete Hodgson 在 martinfowler.com 的长文按两个维度给开关分类：寿命（存在多久）和动态性（取值多久变一次、是否按请求变化）[[11]](https://martinfowler.com/articles/feature-toggles.html)：

- **发布开关**：让未完成、未测试的代码作为潜伏代码随部署上线，可能永远不打开。它是过渡性的，一般不超过一两周；同一版本里的取值基本不变。
- **实验开关**：做 A/B 或多变量测试，每个用户被分到一个组，开关路由器稳定地让同一个用户走同一条路径。它要保持同一配置足够长，直到结果在统计上显著，可能是几小时到几周；它按请求取值，动态性最高。
- **运维开关**：控制系统的运维行为，比如一个性能影响不明的新功能上线时，留给值班人员快速关闭或降级的手段。多数运维开关在信心建立后就该撤掉，但系统里常留着少数长期存在的熔断开关，在异常高负载时降级非关键功能，例如关掉生成成本高的首页推荐栏。Hodgson 记录过一家零售商维护着一批运维开关，能在热门商品发售前主动关掉购买流程里许多非关键功能，并把这类长期运维开关称为手动管理的熔断器。运维开关要能在极短时间内重新配置，为翻一个开关还要发一次版，运维人员不会满意。
- **权限开关**：给特定用户开放功能，比如付费功能、只对内部员工开放的 alpha 功能。它可能长期存在，按请求取值。

Unleash 把熔断开关从运维开关里单列，并给每种类型一个预期寿命：发布 40 天、实验 40 天、运维 7 天、熔断开关和权限开关永久，另有计划下线功能用的 sunset 类型 90 天；超过预期寿命的开关会被自动标成「可能过期」[[12]](https://docs.getunleash.io/reference/feature-toggles)。Google 与北美防空司令部（NORAD）合作上线圣诞老人追踪网站时，内置了多个保护服务的熔断开关，团队戏称它们为「让孩子哭的开关」[[13]](https://sre.google/sre-book/reliable-product-launches/)。

![运维开关预期活 7 天，熔断开关却是永久的](assets/16-feature-flags-kill-switch/fig-02.svg)

分类的用处在于管理方式不同。Hodgson 举过一个首页推荐栏的例子：开发期间它在发布开关后面，验证收益时换成实验开关，最后变成高负载时可以关掉的运维开关；开关点的代码可以不变，但配置放在哪里、谁来改、走什么审批都随之改变[[11]](https://martinfowler.com/articles/feature-toggles.html)。一个开关从发布开关变成熔断开关而没有改登记的类型，到期提醒就会把它当成过期开关，有人可能顺手删掉一条值班人员依赖的退路。

熔断开关和 [CTL-08](./08-circuit-breaker-outlier.md) 讲的熔断器结构相同，差别在传感器和控制律：熔断器用错误率自动断开，熔断开关的传感器是值班人员，控制律写在 Runbook 里。人工回路慢，但能处理熔断器看不到的情况，比如「这个功能本身没报错，只是它拖垮了下游」。

### 1.2 回路要素

按 [CTL-01](./01-feedback-loop-anatomy.md) 的回路要素拆一遍：

| 回路要素 | 在开关系统里是什么 | 关键参数 |
|---|---|---|
| 设定点 | 开关服务里的规则：开或关、灰度百分比、定向名单、前置开关 | 规则版本号 |
| 执行器 | 开关点上的分支，切换新旧代码路径 | 分支覆盖的请求范围 |
| 控制器 | SDK 里的评估函数：规则 + 评估上下文 + 哈希分桶 | 哈希算法、分桶键、盐 |
| 传感器 | 业务指标、错误率，以及每次评估返回的原因 | 原因分布、评估次数 |
| 时延 | 分发通道加本地缓存的刷新 | 推送或轮询间隔 $`T`$ |
| 失灵时的停靠点 | 最后已知值或代码里的默认值 | 默认值、缓存是否持久 |

传感器一行值得多说一句。OpenFeature 规范建议 provider 在每次解析结果里填写原因，候选值包括 `STATIC`、`DEFAULT`、`TARGETING_MATCH`、`SPLIT`、`CACHED`、`DISABLED`、`UNKNOWN`、`STALE`、`ERROR`[[14]](https://openfeature.dev/specification/sections/providers)。这一列是开关系统自身健康的直接信号：`ERROR` 和 `DEFAULT` 的占比突然上升，说明大量评估没有用上开关服务的规则，而业务指标此时可能还正常，因为默认值碰巧等于线上值。

### 1.3 评估放在哪里：服务端 SDK、客户端 SDK 与远程评估

OpenFeature 把 SDK 分成两种范式[[15]](https://openfeature.dev/specification/glossary)。动态上下文范式用于服务端：应用启动时带一份静态上下文（地域、服务名、主机名），每个请求再提供用户、会话这类动态上下文，评估逐请求进行。静态上下文范式用于客户端：初始化时为一个用户批量取回已评估的结果并缓存，之后的评估直接查缓存；用户登录等上下文变化会让缓存失效，通常要再发一次网络请求重新评估。

两种范式背后是规则放在哪里。LaunchDarkly 的服务端 SDK 初始化时拿到该 SDK 密钥对应的完整规则集，通过一条持久连接持续更新，评估在进程内执行，可以看成以评估上下文和规则集为输入的纯函数；客户端 SDK 出于安全考虑不能下载完整规则集，因为规则里可能有用户标识等敏感信息，评估由 LaunchDarkly 的服务完成，结果经流式或轮询连接下发[[16]](https://launchdarkly.com/docs/sdk/concepts/client-side-server-side)。Unleash 的分工相同：后端 SDK 把全部旗标数据缓存在内存里本地评估，代价是配置变更传到应用有几秒的延迟，可以调；前端 SDK 只取回针对某个上下文已评估好的结果，评估发生在 Unleash Edge 或服务端[[17]](https://docs.getunleash.io/understanding-unleash/unleash-overview)。flagd 则把两种部署方式明确分开：远程调用方式由应用通过 HTTP 或 gRPC 向 flagd 请求评估，客户端最简单；进程内方式把评估引擎嵌进应用，通过同步协议拿规则，每次评估没有 I/O[[18]](https://flagd.dev/architecture/)。

| 评估位置 | 每次评估的依赖 | 规则暴露在哪 | 失联时 |
|---|---|---|---|
| 进程内（服务端 SDK） | 无，查本地规则 | 每个服务进程 | 继续用最后已知规则 |
| 远程调用 | 一次网络调用 | 只在评估服务 | 每次评估都可能失败，落到默认值 |
| 客户端缓存结果 | 无，查本地结果 | 只在开关服务 | 继续用最后已知结果，上下文变化后无法重算 |

进程内评估把开关服务移出了请求的关键路径，代价是评估逻辑要在每个进程里重复执行。Facebook 的 Gatekeeper 是一个规模上的参照：每个产品功能的门控逻辑是一组以「约束」为谓词的 if-then-else，满足条件后再按用户抽样决定是否放行，约束有几百种，组合出几万个 Gatekeeper 项目；全站的检查量达到每秒几十亿次，消耗了前端集群（几十万台服务器）总 CPU 中相当大的比例；2014 年创建或更新的 Gatekeeper 项目有几万个[[1]](https://sigops.org/s/conferences/sosp/2015/current/2015-Monterey/printable/008-tang.pdf)。评估代价随开关数量和请求量线性增长，这也是清理过期开关的一个理由。

### 1.4 一次翻转多久生效

翻一个开关的端到端时延由五段组成：决定翻转、登录控制台并通过鉴权、写入开关服务、分发到各节点、节点上的缓存刷新。前两段取决于人和访问路径，第 4.1 节再谈；后三段有公开数据。

Facebook 的 Configerator 论文把提交之后的时延拆成三段：提交到共享 git 仓库约 5 s，git tailer 拉取变更约 5 s，经 Zeus 的分发树到达分布在多个大洲的几十万台服务器约 4.5 s；生产中测得的基线约 14.5 s，负载高时更长[[1]](https://sigops.org/s/conferences/sosp/2015/current/2015-Monterey/printable/008-tang.pdf)。轮询型 SDK 的时延由刷新间隔决定：Unleash 各语言后端 SDK 默认 15 s，前端 SDK 里 iOS 15 s、JavaScript 30 s、Android 60 s[[2]](https://docs.getunleash.io/reference/sdks)。变更落在轮询周期内的时刻是随机的，单个副本的平均时延是 $`T/2`$，全部副本都拿到新值要 $`T`$：15 s 间隔时平均 7.5 s、最坏 15 s，60 s 间隔时平均 30 s、最坏 60 s。流式推送更快，Cloudflare 的 Quicksilver 能让一条新配置在几秒内到达网络上 90% 的服务器[[19]](https://blog.cloudflare.com/fail-small-resilience-plan/)，但从第 5.1 节看，快也意味着坏的变更同样几秒到全网。

![一次开关翻转要约 15 到 60 秒才到达全部副本](assets/16-feature-flags-kill-switch/fig-03.svg)

这个时延对两类操作有不同含义。对熔断开关，它是止血时间的下限：按 Unleash 默认值，Android 客户端最后一个拿到关闭指令要等满 60 s（iOS 是 15 s）。对灰度调整，它是一段新旧取值共存的窗口，第 2.3 节会算这段窗口里有多少请求同时经过新旧两个版本。还有一类副本永远不在这个时间里：连接已经断开、自己又不再重试的 SDK，第 3.4 节和第 5.2 节专门讨论。

## 第 2 章 · 评估一致性：同一用户在多个服务看到不同值

「这个用户在 10% 里」只在一个分桶函数下有意义。两个服务用了不同的哈希、不同的盐或不同的分桶键，它们各自的 10% 是两群互相独立的用户。

### 2.1 分桶由哈希输入决定

三种实现的分桶方式各不相同：

- **LaunchDarkly**：把旗标键、旗标的盐和上下文属性值用句点拼接，取 SHA1 的前 15 个十六进制字符转成整数，再除以 `0xFFFFFFFFFFFFFFF`，得到 0 到 1 之间的桶值；各变体的权重是 0 到 100,000 的整数，桶值落在累加权重除以 100,000 的哪一段，就取哪个变体[[3]](https://launchdarkly.com/docs/sdk/concepts/flag-evaluation-rules)。权重的最小单位是 0.001%。
- **Unleash**：用 MurmurHash 把上下文字段和策略的 groupId 一起映射到 0 到 100 之间的数，小于等于灰度百分比的用户看到功能。默认 groupId 就是旗标名，所以每个旗标的分布相互独立，同一用户可能在一个旗标的灰度里、在另一个旗标的灰度外；给多个旗标设同一个 groupId 可以让它们的灰度对齐，改 groupId 会让全部用户重新分配。分桶字段默认取 `userId`，没有就取 `sessionId`，两者都没有时返回随机数，不保证粘性[[4]](https://docs.getunleash.io/reference/stickiness)。
- **flagd**：用 murmur3 对「分桶值」做哈希，用纯整数算法按权重分配，权重总和上限是 `math.MaxInt32`（2,147,483,647）；分桶值默认是 `[flagKey, targetingKey]`，改旗标名或者在默认值和显式表达式之间切换都会重新分配用户；文档特别提示 v0.18.0 改了哈希方案，升级时要让 flagd 和全部 provider 一起升级，否则变体分配会不一致[[5]](https://flagd.dev/reference/custom-operations/fractional-operation/)。

Unleash 文档还写明了同一个分桶函数下的单调性：调高百分比时原来的用户仍在灰度里，只新增用户；调低时只移出数字高于新百分比的用户；从 25% 降到 0% 再回到 25%，回来的是同一批用户，前提是 groupId 和上下文不变[[4]](https://docs.getunleash.io/reference/stickiness)。这条性质让回退和再放量可以预测。Google 的功能开关框架用的是同一思路的最简形式：在前端服务器上按 cookie 哈希取模的范围决定谁看到新的界面[[13]](https://sre.google/sre-book/reliable-product-launches/)。

一致性因此有四个前提：同一个哈希算法与实现版本、同一个盐或 groupId、同一个分桶键、同一份规则版本。任何一个不同，两个服务的分桶就相互独立。

### 2.2 不一致的算术

设灰度比例为 $`p`$，两个服务各自独立分桶，一个用户在两边取值不同的概率是恰好一边开、一边关：

$$P_{\text{diff}} = 2p(1-p)$$

一个请求经过 $`k`$ 个各自分桶的服务，只有全部开或全部关才一致：

$$P_{\text{diff}}(k) = 1 - p^{k} - (1-p)^{k}$$

如果两个服务用同一个哈希和分桶键，但灰度比例不同，分别为 $`p_1 < p_2`$，不一致的用户正好是落在两者之间的那一段，比例为 $`p_2 - p_1`$。

![各自分桶时，10% 灰度让 18% 的用户两边看到不同值](assets/16-feature-flags-kill-switch/fig-04.svg)

10% 灰度下，两个服务各自分桶，18.0% 的用户两边不一致，比真正在灰度里的用户还多；5 个服务时是 41.0%；50% 灰度时，两个服务是 50.0%，5 个服务是 93.8%。按 1%、5%、25% 三档看，两个服务分别是 2.0%、9.5%、37.5%，5 个服务分别是 4.9%、22.6%、76.2%。同一哈希下一边 10%、一边 25%，不一致的是 15.0%。不一致的绝对值在小灰度时不大（1% 时两个服务约 2%），但它和灰度本身同量级，任何以灰度组为单位的对比都会被它污染：[CTL-15](./15-canary-sequential-testing.md) 的统计判定假设实验组里的用户都走了新路径，两边各自分桶、灰度都是 10% 时，实验组里九成的人只走了一半。

实际系统里，独立分桶最常见的来源有三种：迁移期间两个服务分别接了新旧两家开关平台；前端用匿名会话标识、后端用登录用户标识做分桶键；同一功能拆成两个旗标，各自用默认的 groupId。第三种在 Unleash 的默认设置下就会发生，文档把「同一用户在一个旗标的灰度里、在另一个旗标的灰度外」当作设计意图写出来[[4]](https://docs.getunleash.io/reference/stickiness)。

### 2.3 传播窗口里的混合版本

即使分桶完全一致，规则变更传到各服务也有先后。设 $`k`$ 个服务在一个轮询周期 $`T`$ 内各自在随机时刻拿到新规则，时刻 $`t`$ 时有比例 $`q = t/T`$ 的服务已经更新，一个请求经过的 $`k`$ 个服务版本一致的概率是 $`q^{k} + (1-q)^{k}`$。对 $`q`$ 在 0 到 1 上取平均：

$$\overline{P}_{\text{mixed}} = 1 - \int_0^1 \big(q^{k} + (1-q)^{k}\big)\,dq = 1 - \frac{2}{k+1}$$

![调用链越长，传播窗口里跨新旧两版的请求越多](assets/16-feature-flags-kill-switch/fig-05.svg)

$`k = 2`$ 时是 33.3%，$`k = 3`$ 时 50.0%，$`k = 5`$ 时 66.7%，$`k = 10`$ 时 81.8%。只有取值真正变化的用户才受影响：灰度从 10% 调到 25%，变化的是 15% 的用户，5 个服务的链路上，窗口内约 10.0% 的请求经过了新旧两个版本。熔断开关的翻转影响全部用户，窗口内 66.7% 的请求会在一条链上同时遇到已关和仍开的服务。窗口长度就是第 1.4 节的 $`T`$，15 s 到 60 s。窗口短，影响的请求量通常不大；麻烦在于这类请求的行为没有在任何测试配置里出现过。

### 2.4 让一个请求只看到一个值

几种做法按代价从低到高排：

1. **在边缘评估一次，把结果随请求传下去**。Hodgson 建议需要按请求上下文判断的开关（实验开关、权限开关）放在边缘服务，那里请求刚进入系统，掌握的用户上下文最多[[11]](https://martinfowler.com/articles/feature-toggles.html)。评估结果连同规则版本号写进请求头往下游传，W3C 的 Baggage 规范就是为在一次分布式请求中传播应用自定义的键值对而定义的[[20]](https://www.w3.org/TR/baggage/)。下游读到请求头就直接用，读不到才自己评估。这样 $`k`$ 降到 1，第 2.2 节和 2.3 节的两个不一致同时消失。
2. **共享同一个分桶函数**。同一平台、同一 SDK 版本、同一分桶键；跨多个旗标的功能用同一个 groupId，或者在 flagd 里显式指定同一个种子，让分配对齐[[4]](https://docs.getunleash.io/reference/stickiness)[[5]](https://flagd.dev/reference/custom-operations/fractional-operation/)。平台迁移期间，旧平台的分桶结果要导出成名单，不能指望新平台算出同一批人。
3. **有状态的改动按实体分桶**。Google 的经验是有状态服务把功能开关限定在一部分登录用户或具体的产品实体（文档、表格、存储对象）上，把请求转到不同的服务器，而不是按请求改写响应[[13]](https://sre.google/sre-book/reliable-product-launches/)。写入新格式数据的开关按实体分桶，同一个对象才不会被新旧两种代码交替写。
4. **让新旧路径可以混用**。接口向后兼容，前一跳走了新路径、后一跳仍是旧路径时不报错。这是 [CTL-14](./14-progressive-delivery-controllers.md) 第 4.4 节「先扩后缩」在开关上的对应做法，它不依赖各服务的开关状态是否同步，传播窗口和失联副本都能兜住。

## 第 3 章 · 默认值、本地缓存与开关服务不可用

开关服务失联时，每个进程停在哪个值上，取决于它手里有没有一份规则副本。热进程有，新进程往往没有，而新进程最多的时候恰好是扩容、发布和故障恢复的时候。

### 3.1 规范规定：失败时返回默认值

OpenFeature 规范对评估调用的要求很直接（第 1.4.10 条）：客户端上的方法不抛异常、不异常终止，评估调用在异常执行时一律返回默认值；默认值是每次评估的必填参数，与旗标键一起由调用方传入；provider 返回的值类型不符，也按异常处理，返回默认值[[6]](https://openfeature.dev/specification/sections/flag-evaluation)。规范给 provider 定义了状态 `NOT_READY`、`READY`、`STALE`、`ERROR`、`FATAL`，客户端范式还有 `RECONCILING`[[6]](https://openfeature.dev/specification/sections/flag-evaluation)；provider 缓存了规则或已评估的结果、而这些状态不能再视为最新时，可以发出 `PROVIDER_STALE` 事件[[21]](https://openfeature.dev/specification/sections/events)。规范还提到一个常见的噪声来源：应用先于旗标在管理系统里定义就部署上线，日志会被 `FLAG_NOT_FOUND` 和相关的调用栈淹没[[6]](https://openfeature.dev/specification/sections/flag-evaluation)。

LaunchDarkly 的服务端评估算法在开头做几项预备检查，其中 SDK 离线、找不到旗标定义、上下文没有合法的键这三项，任何一项不满足都返回调用方给的兜底值，原因记为 `ERROR` 并带上错误码[[3]](https://launchdarkly.com/docs/sdk/concepts/flag-evaluation-rules)。

所以代码里每一处评估调用都带着一个默认值，它就是这个控制器在失灵时的停靠点，作用和 [CTL-13](./13-config-push-poison-pill.md) 讲的最后已知良好版本一样，区别是它写在代码里，由写代码的人在功能开发时决定，之后很少有人再看。

### 3.2 五种进程状态

开关服务故障时，机群里的进程分成几种状态，拿到的值各不相同：

- **运行中、内存缓存在**：继续用最后已知值。Unleash 文档写明，SDK 和 Edge 都在本地缓存旗标状态，只按预定间隔与服务端通信，连接断开只意味着收不到新的更新[[2]](https://docs.getunleash.io/reference/sdks)；LaunchDarkly 服务端 SDK 内存里的缓存值没有过期时间[[22]](https://launchdarkly.com/docs/sdk/features/storing-data)。
- **新启动、有引导文件**：用文件里的值。多数 Unleash 后端 SDK 支持从文件、环境变量或其他本地资源引导，可以完全不联网工作[[2]](https://docs.getunleash.io/reference/sdks)。文件的值可能比线上旧。
- **新启动、无任何副本**：Unleash SDK 不支持引导时要在启动时连上服务端取初始数据，取不到时全部旗标按关闭或指定的默认值评估[[2]](https://docs.getunleash.io/reference/sdks)；LaunchDarkly 的内存存储在应用重启时要重新加载全部内容[[22]](https://launchdarkly.com/docs/sdk/features/storing-data)。
- **用持久存储、缓存过期且存储不可用**：LaunchDarkly 服务端 SDK 可以把旗标数据放在 Redis 或 DynamoDB 里，靠一个缓存 TTL 控制多久回读一次数据库；缓存新鲜时即使数据库不可用也照常评估，缓存过期后再读数据库，数据库不可用就返回兜底值[[22]](https://launchdarkly.com/docs/sdk/features/storing-data)。这一条把一次数据库故障变成了开关故障。
- **SDK 判定错误不可恢复**：进程停在最后已知值，直到重启，第 3.4 节展开。

![开关服务失联时，进程停在哪取决于它手里有没有副本](assets/16-feature-flags-kill-switch/fig-06.svg)

LaunchDarkly 在 2026-07-10 的状态页上对客户的说明对应其中的第一种和第三种：客户端和服务端 SDK 如果有本地缓存，会继续看到最后已知的旗标值，否则退回代码里的值；Relay Proxy 有本地缓存时继续提供最后已知值；Edge SDK 继续提供最后已知值[[23]](https://status.launchdarkly.com/incidents/chywwz01ptb0)。

### 3.3 默认值怎么选

默认值只在两种时刻生效：开关服务不可达时新启动的进程，以及评估出错的调用。前一种的规模可以估。按示意参数，进程寿命服从均值为 $`L`$ 的指数分布，失联 $`D`$ 分钟里重启过的进程比例为：

$$f = 1 - e^{-D/L}$$

$`D`$ 取 LaunchDarkly 2026-07-10 状态页给出的受影响窗口 151 分钟，$`L = 24`$ h 时 $`f = 10.0\%`$，$`L = 6`$ h 时 34.3%。这还没算失联期间的发布和扩容：自动扩缩在这段时间里加出来的每一个新实例都没有缓存。机群于是分成两群，一群用最后已知值，一群用默认值，第 2 章的一致性问题在这里换了一种来源重新出现。

选默认值有几条可操作的规则：

1. **默认值等于「安全的旧行为」**。Hodgson 建议的约定是开关关闭时启用现有或旧的行为，打开时启用新行为，测试矩阵也建立在这个约定上[[11]](https://martinfowler.com/articles/feature-toggles.html)。Google Cloud 2025-06-12 事故后的整改是关键二进制的所有变更都要有功能开关保护，并且默认关闭[[24]](https://status.cloud.google.com/incidents/ow5i3PPK96RduMcb1SsW)。
2. **熔断开关的默认值取「功能照常」，再给已按下的状态加持久化**。熔断开关平时处于未按下的状态，默认值取未按下，开关服务失联时功能照常，这是平时的正常状态。问题出在开关已经按下、开关服务又失联的时候：热进程记得「已按下」，新进程回到默认值「未按下」，被关掉的功能在新实例上重新打开，而这往往发生在事故处理中。第 4.1 节的本地覆盖路径就是为这种情况准备的。
3. **权限类开关失败时拒绝**。按付费等级、角色开放功能的开关，失败放行就是越权。Cloudflare 在 Code Orange 整改里逐个复审了各产品的失败方式：能用最后已知良好配置就用（fail stale），不能就根据降级服务和拒绝服务哪个更好，选择 fail open 或 fail close[[25]](https://blog.cloudflare.com/code-orange-fail-small-complete/)。
4. **代码默认值和平台上的「关闭值」保持一致**。LaunchDarkly 区分两个值：旗标的定向被关闭或前置条件不满足时返回旗标配置里的关闭变体，SDK 离线或找不到旗标时返回代码里的兜底值[[3]](https://launchdarkly.com/docs/sdk/concepts/flag-evaluation-rules)。两者不一致时，「平台上关掉旗标」和「平台不可达」会让同一段代码走两条路。这类不一致可以在 CI 里对照开关平台导出的配置做静态检查。

### 3.4 失联以后的重连：哪些错误算永久

SDK 断线后会重连，重连策略本身是一个控制器，它决定副本在开关服务恢复后多久跟上。Google SRE Book 讲客户端行为时给出的一般原则是：网络错误通常值得重试，4xx 这类表示客户端出错的 HTTP 错误通常不值得[[13]](https://sre.google/sre-book/reliable-product-launches/)。这条原则在开关 SDK 上有一个坑：开关服务自己出故障时，也可能对合法的客户端返回 401 或 403。

LaunchDarkly 的 Java 共享库里有一个判断 HTTP 错误是否可恢复的函数：4xx 里只有 400、408、429 视为可恢复，其他 4xx 都不可恢复，此时日志写「giving up permanently」[[26]](https://github.com/launchdarkly/java-core/blob/79766a1ea917a018ab4a0bb8baf19fb11b77d80a/lib/shared/internal/src/main/java/com/launchdarkly/sdk/internal/http/HttpErrors.java)；2026-08-25 合入的一个改动新增了失败分类器，把 401、403 这类错误归为「非预期」，让调用方选择更长的退避而不是停止，旧的布尔函数被标记为弃用，理由是「永久放弃」的约定不适合那些无论如何都要继续重试的调用方[[27]](https://github.com/launchdarkly/java-core/pull/204)。状态页记录显示，受影响的 SDK 会打出「giving up permanently」「Invalid SDK key」「401」这类日志，打出这些日志的服务在重启之前可能收不到旗标更新[[23]](https://status.launchdarkly.com/incidents/chywwz01ptb0)；受影响的是 07-10 09:11 到 11:42（太平洋时间）之间尝试建立连接的实例[[30]](https://status.launchdarkly.com/incidents/44vx9yyr4vgw)。这个改动和该次事件之间有没有关系，改动说明里没有写，本文不作推断。

对控制回路来说，「永久放弃」等于把这个副本从回路里摘掉：开关服务恢复了，熔断开关也可以照常翻转，这些副本却停在最后已知值上，没有任何信号告诉操作者它们没跟上。可操作的改法有三条：不可恢复的错误改成长退避而不是停止；SDK 状态暴露出来，OpenFeature 的 `STALE`、`ERROR` 正好用来表达这种状态；把「最后一次成功同步距今多久」做成指标，超过几个刷新周期就告警。重连本身要加抖动，否则开关服务恢复的那一刻，全部副本同时回来就是一次惊群，原理见 [CTL-07](./07-retry-budget-deadline.md)，恢复期的重启抖动见 [CTL-13](./13-config-push-poison-pill.md) 第 4.4 节。

## 第 4 章 · 熔断开关的设计：独立路径、开关自身的代码、依赖与过期清理

熔断开关要在最坏的时候工作，而最坏的时候往往开关系统自己也在故障里，或者它要关的那段代码从没被关过。

### 4.1 开关系统故障时，熔断开关还能生效吗

按下一个熔断开关要经过一条依赖链：值班人员、鉴权与控制台、开关服务、分发通道、SDK、评估函数。链上任何一环和故障同源，开关就按不下去或者传不到。Cloudflare 在 2025 年两起事故后的整改计划里写到，两次处理都太慢，部分原因是安全系统挡住了团队访问修复所需的工具，循环依赖也拖慢了处理，部分内部系统一起不可用；面向客户的例子是 11-18 那次 Turnstile 不可用，而控制台登录用了 Turnstile，没有活动会话或 API 令牌的客户在最需要改配置的时候登录不了[[19]](https://blog.cloudflare.com/fail-small-resilience-plan/)。整改后的备用授权通道和全工程演练，以及访问路径的问题，在 [CTL-13](./13-config-push-poison-pill.md) 第 4.3 节已经讲过，这里只讲开关服务本身不可用的情况。

开关服务不可用时，热进程手里有最后已知规则，但收不到新的翻转。要让熔断开关在这时仍能生效，需要一条不经过开关服务的关闭路径。AWS 在讲为什么避免退路逻辑时给过一个思路：主动把数据推到需要它的地方，不在关键时刻依赖一次远程拉取，例如 EC2 实例上的 IAM 角色凭证被提前推送到每台实例，有效期好几个小时，推送机制出问题时相关请求照常工作[[8]](https://aws.amazon.com/builders-library/avoiding-fallback-in-distributed-systems/)。

几条可选的关闭路径，生效时间和依赖各不相同（时间为示意参数）：

![熔断开关越不依赖开关服务，生效越慢](assets/16-feature-flags-kill-switch/fig-07.svg)

- 开关服务流式推送：最坏约 5 s，依赖开关服务，每次正常翻转都在走。
- 开关服务轮询：最坏 15 s（Unleash 后端默认刷新间隔），同样依赖开关服务。
- 本地覆盖文件：由另一条通道（例如配置管理或部署系统）把一个小文件写到每台机器，SDK 外层每 30 s 检查一次，覆盖优先于开关服务的值；最坏约 30 s，不依赖开关服务，但平时没人走，要定期演练。
- 环境变量加滚动重启：Hodgson 指出命令行参数或环境变量形式的开关配置在大量进程间难以协调，改一次至少要重启进程，通常还要服务器的特权访问[[11]](https://martinfowler.com/articles/feature-toggles.html)。100 个实例每批 10 个、每批 60 s，最坏 600 s；它的好处是每次发布都在走这条路，几乎不会有潜伏缺陷，前提是重启时进程不需要开关服务就能起来。

少数永久熔断开关值得配两条路径：开关服务作为日常路径，本地覆盖作为开关服务不可用时的路径，并写明优先级。第二条路径用得越少越需要演练，这正是下一节的主题。

### 4.2 关闭分支也是代码：开关自身的路径要走过

熔断开关打开的是一条平时不走的分支。AWS 的 Builders' Library 把这类代码统称为退路，列出了分布式退路的五个问题，其中两个和这里直接相关：难测试，生产里的失败条件很难在测试里复现，分布式系统里组合更多、需要的测试也更多；带着潜伏缺陷，可能在引入几个月甚至几年后，在一组不太可能的巧合下才暴露[[8]](https://aws.amazon.com/builders-library/avoiding-fallback-in-distributed-systems/)。AWS 的做法是尽量让代码路径在生产中持续被执行，如果退路确实必要，就在生产中尽可能频繁地执行它，让它和主路径一样可预测[[8]](https://aws.amazon.com/builders-library/avoiding-fallback-in-distributed-systems/)。

Cloudflare 2025-12-05 是熔断开关本身路径出问题的例子，第 5.1 节细读：开关有标准流程、用过多次，那天第一次作用于一种规则动作，跳过该动作之后的结果处理代码有缺陷[[7]](https://blog.cloudflare.com/5-december-2025-outage/)。Google Cloud 2025-06-12 是反方向的例子：新代码路径要一次策略变更才会触发，按区域发布期间从未执行过，它带着一个关闭该路径的红色按钮，但没有功能开关保护；红色按钮约 25 分钟时准备好推出，40 分钟内推完[[24]](https://status.cloud.google.com/incidents/ow5i3PPK96RduMcb1SsW)。这一起的完整经过见 [CTL-13](./13-config-push-poison-pill.md) 第 5.3 节。

测试矩阵可以按 Hodgson 给的最小集合来定：预期上线的配置，即当前生产配置加上本次要打开的开关；回退配置，即本次要打开的开关全部关闭；很多团队还会测一遍全部打开的配置，防止未来版本出现意外回归[[11]](https://martinfowler.com/articles/feature-toggles.html)。熔断开关要再加一个维度：开关能作用的每一种对象类型，都要实际执行过一次「按下」。一个能停用规则的开关，如果规则动作有 block、log、skip、execute 四种，就要有四个用例；演练记录里写清每种类型最近一次按下的日期。演练方法见 SRE-RunBook 的 [SRE-16](https://zyaochen.github.io/sre-runbook/16-chaos-drills/)。

### 4.3 开关依赖与组合爆炸

$`n`$ 个布尔开关有 $`2^{n}`$ 种组合：10 个是 1,024 种，20 个是 1,048,576 种。成对覆盖要求每两个开关的四种取值组合都至少出现一次，需要覆盖的取值对有 $`\binom{n}{2} \times 4`$ 个，10 个开关 180 个，20 个开关 760 个，这是一个成对测试集至少要命中的数量。Hodgson 的判断是不必测全部组合：多数开关之间没有交互，多数发布只改一个开关的配置[[11]](https://martinfowler.com/articles/feature-toggles.html)。Google 在讲客户端配置时也提到，如果每个功能都要维护「有它」和「没它」两个版本，一组独立功能会变成组合爆炸的版本数，把功能代码预先放进客户端、用配置启用，可以避免这个问题[[13]](https://sre.google/sre-book/reliable-product-launches/)。

难的是那些确实有交互的开关。代码里的 `if (a && b)` 是一个开关平台看不到的隐式依赖：平台上关掉 `a`，`b` 的灰度报表仍在增长，评估次数却不再反映真实曝光。显式依赖由平台管理：

- LaunchDarkly 的前置开关：一个旗标可以要求另一个旗标对当前上下文取某个变体，不满足时返回自己的关闭变体，原因是 `PREREQUISITE_FAILED`，检查在第一个失败处短路；前置开关可以再有前置开关，平台在创建和修改时阻止循环[[3]](https://launchdarkly.com/docs/sdk/concepts/flag-evaluation-rules)。
- Unleash 的旗标依赖：每个旗标只能有一个父旗标，层级只有一层，父子要在同一项目；子旗标只在父子都启用、且父旗标满足依赖条件时才评估；依赖条件可以选「父旗标关闭」，文档说这适合父旗标作为逻辑反转的熔断开关；有子旗标的父旗标不能单独归档[[12]](https://docs.getunleash.io/reference/feature-toggles)。

用依赖关系可以把一个熔断开关挂在它要保护的一组功能之上，按一次就关掉整个子树。Unleash 把层级限制在一层，这条限制在控制上是有利的：依赖越深，一个上游开关的翻转影响范围越难预估，前置开关失败时的返回值也越难推理。

### 4.4 过期开关：库存、复用与清理

Hodgson 把开关比作带持有成本的库存：开关引入新的抽象或条件逻辑，也带来明显的测试负担，精明的团队会把库存压到最低；具体做法有每加一个发布开关就在待办里加一项删除任务、给开关标到期日、加「定时炸弹」让过期开关导致测试失败甚至应用拒绝启动，以及限制开关总数，到了上限要先删一个才能加一个[[11]](https://martinfowler.com/articles/feature-toggles.html)。

库存有多大，可以用利特尔定律估。线上同时存在的开关数 $`L`$ 等于新增速率 $`\lambda`$ 乘以平均寿命 $`W`$：

$$L = \lambda W$$

按每周新增 20 个（示意），平均寿命 7 天时线上有 20 个，40 天时 114 个，90 天时 257 个，180 天时 514 个，365 天时 1,043 个。新增速率由开发节奏决定，压不下来；能压的只有寿命。

![每周新增 20 个开关，平均活 180 天就会存下 514 个](assets/16-feature-flags-kill-switch/fig-08.svg)

Uber 的 Piranha 论文给了一个规模参照。论文把造成技术债的开关分成三类：过期开关，所有客户端上的执行路径都已相同；孤儿开关，负责人已离职、最终状态不明；被遗忘的开关，各客户端行为仍不同，但已没人关心这种差异。认定过期并不简单：开关要先在实验组或对照组上推到 100%，推满了也不一定能删，有些开关被当作可以在紧急时修改的熔断开关在用[[9]](https://doi.org/10.1145/3377813.3381350)。Piranha 自动生成删除过期开关代码的改动并分派给开关作者，2017-12 到 2019-05 间为 1,381 个开关生成了清理改动，占全部开关的 17%（论文的表格列出已删除 1,381 个、剩余 6,601 个，合计约 7,982 个开关，删除比例 17.3%）；65% 的改动未经修改直接合入，超过 85% 的改动能编译并通过测试，75% 在一周内被处理[[9]](https://doi.org/10.1145/3377813.3381350)。

开关平台也在把清理做成默认流程。Unleash 在开关超过类型的预期寿命后把它标成「可能过期」，人工标记过期会产生 `feature-stale-on` 事件，可以接自动化去通知、让包含过期开关的构建失败，或者自动开删除开关的合并请求[[28]](https://docs.getunleash.io/reference/technical-debt)；清理阶段的开关如果 7 天没有被使用，会自动出现在建议归档的列表里；项目还可以设开关命名规则，文档给出的理由是防止复用旧名字，复用可能意外重新启用过时的功能[[12]](https://docs.getunleash.io/reference/feature-toggles)。

复用正是过期开关最坏的结局。美国证券交易委员会（SEC）的处罚令写道，Knight 在 2003 年停用了 Power Peg 功能，代码却一直留在服务器上且可被调用；2012 年的新代码复用了以前用来激活 Power Peg 的标志位，一台服务器漏部署了新代码，带新标志位的订单在那台服务器上触发了停用 9 年的旧代码[[10]](https://www.sec.gov/files/litigation/admin/2013/34-70694.pdf)。完整经过和回滚的部分见 [CTL-14](./14-progressive-delivery-controllers.md) 第 5.2 节与 SRE-RunBook 的 [SRE-01](https://zyaochen.github.io/sre-runbook/01-history/)。Piranha 论文在讲过期开关的危害时引的也是这一起，并补了一点：没用的控制流路径本身就是可靠性风险，后端下发给应用的配置载荷里坏一个比特，就可能改变应用的整体行为[[9]](https://doi.org/10.1145/3377813.3381350)。

## 第 5 章 · 典型故障与公开事故：熔断开关首次作用于新类型、开关服务失联与分桶不一致

下面两起公开事故分别对应第 4.2 节和第 3.4 节：一起是开关自身的代码路径从没走过，一起是开关服务故障后一部分副本掉出了回路。第三个场景是按机制构造的示意。Knight Capital 2012 和 Google Cloud 2025-06-12 两起已在 [CTL-14](./14-progressive-delivery-controllers.md) 与 [CTL-13](./13-config-push-poison-pill.md) 写成完整案例，本篇只在第 4 章引用。

### 5.1 【公开事故】Cloudflare 2025-12-05：熔断开关第一次作用在 execute 规则上

Cloudflare 的复盘[[7]](https://blog.cloudflare.com/5-december-2025-outage/)从一次防护工作讲起。当周公开了 React Server Components 的严重漏洞 CVE-2025-55182，为了让尽量多使用 React 的客户受到保护，团队开始把代理缓冲 HTTP 请求体的上限从 128KB 提高到 1MB，这是 Next.js 应用默认允许的上限。这第一个变更走的是逐步部署系统。部署过程中他们发现，内部的 WAF 测试工具不支持新的缓冲大小；这个工具当时用不上，也不影响客户流量，于是做了第二个变更把它关掉。第二个变更走的是全局配置系统，这个系统不做逐步推送，几秒内把变更传到网络上的全部服务器。

关掉这个测试工具用的就是熔断开关。Cloudflare 的规则集系统由一组组规则构成，每个请求都要过一遍；一条规则由选择流量的过滤器和作用于流量的动作组成，常见动作有 block、log、skip，还有一种 execute，用来触发另一个规则集的评估。内部日志系统用 execute 在规则对外发布前先评估新规则：顶层规则集 execute 一个装着测试规则的规则集，这次要停用的正是这些测试规则。规则集系统里有一个熔断开关子系统，用来快速停用行为异常的规则，它从全局配置系统接收指令；Cloudflare 过去多次用它缓解事故，有明确的标准操作流程，这次也照流程执行[[7]](https://blog.cloudflare.com/5-december-2025-outage/)。

但熔断开关此前从未作用在动作为 execute 的规则上。开关生效后，代码正确地跳过了这个 execute 动作，没有评估它指向的子规则集；接下来处理整个规则集评估结果时出了错。这段 Lua 代码在动作是 execute 时直接读取 `rule_result.execute` 对象，而规则被跳过了，这个对象并不存在，Lua 报出访问空值的错误：

```text
[lua] Failed to run module rulesets callback late_routing: /usr/local/nginx-fl/lua/modules/init.lua:314: attempt to index field 'execute' (a nil value)
```

使用旧版 FL1 代理、并部署了 Cloudflare 托管规则集的客户受到影响，这些网站的全部请求都返回 HTTP 500，只有 `/cdn-cgi/trace` 这类少数测试端点例外，约占 Cloudflare 全部 HTTP 流量的 28%；不满足这两个条件的客户、以及中国网络上的流量不受影响。复盘称这是一个直截了当的代码错误，在代码里存在了多年未被发现，强类型语言可以防止这类错误；用 Rust 重写的新代理 FL2 里，同样的情况没有出错[[7]](https://blog.cloudflare.com/5-december-2025-outage/)。

![开关 1 分钟传遍全网，回退要到第 24 分钟](assets/16-feature-flags-kill-switch/fig-09.svg)

时间线（UTC）：08:47 变更部署并开始传播，08:48 全部传播完成，08:50 自动告警宣布事故，09:11 回退变更并开始传播，09:12 回退传遍全网，全部流量恢复[[7]](https://blog.cloudflare.com/5-december-2025-outage/)。传播用了 1 分钟，告警在开始后 3 分钟，回退发生在开始后第 24 分钟，从宣布事故算起用了 21 分钟，回退本身的传播又是 1 分钟，影响共约 25 分钟。

用前四章的语言看这起事故：

- 熔断开关的执行器路径有一个分支从未执行过。按第 4.2 节的矩阵，「按下」要对每一种对象类型各执行一次，execute 这一格是空的。这和 AWS 描述的退路缺陷同一形态：在一组不太可能的巧合下，多年后才暴露[[8]](https://aws.amazon.com/builders-library/avoiding-fallback-in-distributed-systems/)。
- 判断「这次按下是安全的」所依据的经验，来自对其他类型对象的按下。标准流程被正确执行，流程本身没有覆盖这一格。
- 熔断开关的指令走的是无阶段的全局通道。开关一次作用在全网，没有一个只影响一小部分流量的阶段可以先暴露问题；回退也走同一条通道，所以恢复同样快，1 分钟传完。
- 复盘写到，这个内部测试工具当时用不上、也不影响客户流量，于是做了第二个变更把它关掉。实际的影响面由开关作用到的代码路径决定，与被关对象的重要性无关。

复盘列出的整改项有三项[[7]](https://blog.cloudflare.com/5-december-2025-outage/)：用于快速威胁响应的数据和一般配置也要有健康校验和快速回滚；精简应急访问（break glass）能力，让关键操作在更多类型的故障下仍能完成；把关键数据面组件里用错了地方的硬失败逻辑换成记录错误后回到已知良好状态或放行。2026-05-01 的完成总结写到，新组件 Snapstone 让团队可以把任意一个配置单元纳入健康校验的渐进发布，包括「像 12 月 5 日事故里那样的全局配置系统中的控制旗标」；总结还把 11-18 和 12-05 两次事故归为同一种失效模式，即代码假定输入总是有效、假定被打破时没有优雅降级，一边是 Rust 服务调用了 `.unwrap()`，一边是 Lua 代码访问了不存在的对象[[25]](https://blog.cloudflare.com/code-orange-fail-small-complete/)。

把控制旗标也放进渐进发布，意味着熔断开关的生效时间会变长，这和熔断开关「越快越好」的初衷相冲突。本文的建议是按方向区分：把功能关掉、回到平时状态的翻转走快通道，但只限于每种对象类型都演练过的开关；打开新行为、或者作用于从未演练过的对象类型的翻转，走带健康校验的阶段推送。这是本文的推断，Cloudflare 的总结没有写明他们如何处理这个取舍。

### 5.2 【公开事故】LaunchDarkly 2026-07-10：开关服务故障，一部分 SDK 停在最后已知值直到重启

这一起的资料来自 LaunchDarkly 状态页上的三条事件记录，没有公开的根因分析，下面只写状态页明确写了的内容。

太平洋时间 2026-07-10 09:16，状态页发布「LaunchDarkly UI 不可用、旗标评估出错」的事件，09:26 称已定位问题并实施修复，10:48 称界面已恢复[[29]](https://status.launchdarkly.com/incidents/bl2l2fx69w0x)。10:10 发布第二条事件：Web 应用不可用并在恢复中，旗标分发网络也受影响，获取旗标值的失败率升高；同时告诉客户，客户端和服务端 SDK 有本地缓存的会继续看到最后已知值，否则退回代码里的值，Relay Proxy 有本地缓存时继续提供最后已知值，Edge SDK 继续提供最后已知值。10:40 Web 应用恢复，旗标分发和事件接收仍在恢复；10:54 生产服务恢复，但客户可能要重启应用才能完全重连；11:19 宣布全部恢复[[23]](https://status.launchdarkly.com/incidents/chywwz01ptb0)。

恢复声明里附了一段处置说明：使用服务端 SDK 的客户可能要重启应用，SDK 才能重新连上；使用 Relay Proxy 的客户可能也要重启它，并且先重启 Relay Proxy，再重启连到它的应用；判断方法是查应用日志，受影响的 SDK 会打出包含「giving up permanently」「Invalid SDK key」「unauthorized」「not authorized」或「401」的日志，打过这些日志的服务在重启之前可能收不到旗标更新，也发不出事件[[23]](https://status.launchdarkly.com/incidents/chywwz01ptb0)。第三条事件专门跟踪这部分残留影响，07-13 的更新给出了范围：在 07-10 09:11 到 11:42 之间尝试与 LaunchDarkly 建立连接的 SDK 和 Relay Proxy 实例间歇性受影响，包括这段时间里重启或重新部署的应用，没有在这段时间建立连接的实例不受影响；这条事件在 07-29 关闭[[30]](https://status.launchdarkly.com/incidents/44vx9yyr4vgw)。

受影响窗口是 151 分钟；残留影响的事件从 07-10 开到 07-29，持续 19 天。状态页没有给出受影响客户或实例的数量，本文不作估计。按第 3.3 节的示意模型，平均寿命 24 h 的机群在这 151 分钟里约有 10.0% 的进程会重启并重新建连，还要加上同一时段里自然断开重连的长连接，这只是一个量级参考。

对照第 3 章，这一起把几种进程状态同时摆在了一起：

- 运行中、有缓存的进程按设计工作，继续用最后已知值，用户可能完全没有察觉。
- 窗口内新启动、又没有其他副本的进程退回代码默认值，和第 3.3 节描述的分裂机群一样。
- 窗口内建立连接、收到 401 的进程停止重连，掉出了回路。开关服务 11:19 已经恢复，之后任何一次翻转，包括熔断开关，都到不了这些进程，直到有人按日志关键字找到它们并重启。

第三种状态是这次事件对控制设计最有价值的部分。它没有报错、没有降级，业务指标通常正常，只有日志里一行错误；控制器在操作者看来是好的，执行器其实已经断开。第 3.4 节提到的 SDK 共享库改动在 08-25 合入，新增的分类器让调用方可以对这类错误改用长退避[[27]](https://github.com/launchdarkly/java-core/pull/204)，两者之间的关系状态页和改动说明都没有写。

### 5.3 【示意】前后端分桶键不同：10% 灰度里 18% 的用户只走了一半新路径

以下为按机制构造的示意场景，数字为算例。

一个电商团队给结算页做了新版本：前端展示新的优惠券入口，后端订单服务接受新的优惠券字段并按新规则计价。两边各接一个旗标，都设成 10% 灰度。前端用客户端 SDK，由开关服务按匿名会话标识评估；订单服务用服务端 SDK 在进程内评估，分桶键是登录后的用户标识。两个分桶键不同，两边的 10% 相互独立。

按第 2.2 节的式子，18.0% 的用户两边取值不同：约 9% 看到新入口，提交时后端仍是旧逻辑，优惠券字段被忽略或被拒绝；另约 9% 看到旧页面，后端却按新规则计价。真正两边都走新路径的只有 1%（$`0.1 \times 0.1`$）。如果计价还要经过库存、风控、支付三个各自分桶的服务，链路上有 5 个服务，不一致的比例升到 41.0%。

这个团队用 [CTL-15](./15-canary-sequential-testing.md) 的方法比较实验组和对照组的转化率与错误率，分组依据是前端的旗标。实验组 10% 的用户里只有十分之一真正走完了新路径，其余九成是「新入口、旧后端」的组合，错误率升高被稀释，判定结果可能是不显著；而线上客服收到的投诉集中在这些混合组合上，和实验报表对不上。灰度调回 0% 时，前端 30 s、后端 15 s 的刷新间隔又带来一段新旧混合的窗口。

整改按第 2.4 节的顺序：结算请求在网关按登录用户标识评估一次，把结果和规则版本号写进请求头随调用链传下去，下游读请求头，读不到才自己评估；两个旗标合并成一个，或者在平台上设同一个 groupId；后端接口先兼容新旧两种字段，再打开前端入口。上线后，Runbook 第 5 条的抽查把两边不一致的比例当作一个固定指标来看：同一分桶函数下它的预期值是 0，大于 0 就说明某个服务的分桶输入和其他服务不同。

## 第 6 章 · Runbook：判断开关是否在作怪、开关服务故障时怎么办、熔断开关怎么按

以下阈值是起点建议，按服务的基线调整。命令里的端点、指标名和日志路径是示例，以实际实现为准。

- [ ] **1. 对齐开关变更时间线**：导出开关平台的审计日志，取告警起点前 60 分钟内的所有变更，包括开关、灰度百分比、定向规则、用户分群和前置开关的修改。告警起点落在某次变更后 2 个刷新周期加检测时延之内，先按开关引起处理，回退这次变更再查根因。
- [ ] **2. 看评估原因分布**：按服务统计评估结果的原因字段（OpenFeature 的 `reason`），例如 PromQL `sum by (service, reason) (rate(feature_flag_evaluations_total[5m]))`（指标为自建埋点示例）。`ERROR` 加 `DEFAULT` 超过评估总量的 1%，或者出现 `STALE`，说明有进程没用上开关服务的规则，转第 3、7 条。
- [ ] **3. 找掉出回路的 SDK**：`grep -lE 'giving up permanently|Invalid SDK key|not authorized|unauthorized|401' /var/log/app/*.log`（日志关键字取自 LaunchDarkly 2026-07-10 状态页[[23]](https://status.launchdarkly.com/incidents/chywwz01ptb0)，其他平台换成对应的「停止重连」日志）。有命中的实例，经中继连接的先重启中继，再看应用日志判断是否还要重启应用（LaunchDarkly 07-13 的更新称通常不必再重启中继后面的应用[[30]](https://status.launchdarkly.com/incidents/44vx9yyr4vgw)），直连的重启实例本身；重启后确认最后一次同步时间在一个刷新周期以内。
- [ ] **4. 量同步年龄**：每个实例暴露当前开关配置的版本号和最后一次成功同步的时间，Hodgson 建议用类似 Spring Boot Actuator 的元数据端点暴露当前开关配置[[11]](https://martinfowler.com/articles/feature-toggles.html)，例如 `curl -s localhost:8080/actuator/flags | jq '.version, .lastSync'`。同步年龄超过 2 个刷新周期（后端 15 s 间隔即 30 s）的实例视为过期，列入第 3 条处理。
- [ ] **5. 抽查评估一致性**：取 1,000 个用户标识，在调用链上每个服务（或用各服务实际的 SDK 与版本离线）评估同一个旗标，统计两两不一致的比例。同一分桶函数下预期为 0，或者等于两边灰度比例之差；超过这个值，说明哈希、盐、groupId、分桶键或 SDK 版本不同，按第 2.4 节改成边缘评估一次。
- [ ] **6. 按熔断开关之前查演练记录**：确认要作用的对象类型最近 90 天内被按下过（建议值）。没有记录时，优先用作用范围更窄、走过的方式（停一条规则而不是一类规则，回退变更而不是按开关），并在按下后 1 分钟内盯住 5xx 和进程崩溃。
- [ ] **7. 开关服务不可用时冻结重启**：开关服务或其存储不可达期间，暂停发布、扩容和手动重启；新实例没有引导文件时会落到代码默认值。用第 3.3 节的式子估算失联期间已经重启的比例，超过 10% 时把这些实例单独列出，恢复后核对它们的开关取值。
- [ ] **8. 熔断开关已按下、开关服务又失联**：立即把已按下的状态写进本地覆盖文件或引导文件（第 4.1 节的第二条路径），防止新实例回到默认值重新打开被关掉的功能。确认覆盖生效的时间，超过 60 s（建议值）记入复盘。
- [ ] **9. 核对默认值**：用脚本对比代码里每个评估调用的默认值和开关平台上该旗标的关闭值，例如 `grep -rnoE 'boolVariation\("[a-z0-9.-]+",( *[A-Za-z_]+,)? *(true|false)' src/` 导出代码侧默认值（LaunchDarkly 服务端 SDK 的第二个参数是上下文、默认值在第三位；调用名和参数位置按所用 SDK 替换）。不一致的旗标逐个修正；权限类旗标的默认值一律为拒绝。
- [ ] **10. 盘点依赖**：导出带前置开关或父子依赖的旗标，依赖深度超过 1 层、或者代码里有两个以上旗标的组合判断而平台上没有声明依赖的，列为整改项；熔断开关挂在被保护功能的上层，一次按下关掉整个子树。
- [ ] **11. 清理过期开关**：列出超过类型预期寿命（Unleash 默认发布与实验 40 天、运维 7 天[[12]](https://docs.getunleash.io/reference/feature-toggles)）的旗标和 7 天无评估的旗标。可能过期的超过库存的 20% 时安排一次集中清理；负责人已离开的旗标先指定新负责人再删；删除后保留旗标名一段时间不复用。
- [ ] **12. 复盘记录六个量**：旗标键与规则版本、翻转到全部副本生效的时间、评估原因中 `ERROR` 与 `DEFAULT` 的峰值占比、跨服务不一致的比例、失联期间重启的实例比例、熔断开关从决定到生效的时间。行动项至少一条落在开关自身（关闭路径、默认值、SDK 重连），而不只是被开关包住的功能。

## 延伸阅读

- 📎 [CTL-08｜过载与准入｜熔断与异常摘除的动态行为：半开探测、恢复振荡、摘除上限与负载均衡联动](./08-circuit-breaker-outlier.md)：自动熔断器的控制律，熔断开关是它的人工版本。
- 📎 [CTL-13｜变更控制｜配置秒级推送与毒丸防护：分阶段推送、配置校验、最后已知良好版本与全局开关](./13-config-push-poison-pill.md)：开关规则走的推送通道、最后已知良好版本与全局开关的访问路径。
- 📎 [CTL-14｜变更控制｜渐进发布控制器：Argo Rollouts 与 Flagger 分析阶段、自动回滚判据与回滚本身的风险](./14-progressive-delivery-controllers.md)：Knight Capital 2012 复用标志位与回滚的完整案例。
- 📎 [CTL-15｜变更控制｜金丝雀的统计判定：样本量与功效、SPRT 与 mSPRT 序贯检验、多重比较与偷看问题](./15-canary-sequential-testing.md)：实验开关的分组判定，分桶不一致会稀释它的信号。
- 📎 [CTL-07｜过载与准入｜重试预算与截止时间传播：重试放大算术、客户端自适应限流与 deadline 透传](./07-retry-budget-deadline.md)：SDK 重连的退避与抖动。
- 📎 [SRE-09｜地基｜变更是头号故障源：发布、灰度、回滚与冻结](https://zyaochen.github.io/sre-runbook/09-change-management/)：第 7 章讲功能开关把部署和发布分开的方法论。
- 📎 [SRE-07｜地基｜事故管理：指挥体系、沟通与先止损](https://zyaochen.github.io/sre-runbook/07-incident-management/)：事故中先止损，关开关是最常用的止损动作。
- 📎 [SRE-16｜韧性｜演练与混沌工程：从 game day 到持续验证](https://zyaochen.github.io/sre-runbook/16-chaos-drills/)：熔断开关和第二条关闭路径的演练方法。
- 📎 [OBS-16｜持续剖析与关联｜变更感知与自动定界工程：发布/配置/开关事件接入、对照窗口统计检验与依赖拓扑上游根因收敛](https://zyaochen.github.io/sre-observability/16-change-aware-triage/)：把开关事件接进告警定界，对应 Runbook 第 1 条。
- 📎 [SEC-17｜云原生与供应链｜应用边界防护与规则安全变更：WAF 正则回溯（ReDoS）打满 CPU、令牌桶限流、机器人对抗与规则灰度熔断](https://zyaochen.github.io/sre-security/17-waf-bot-edge-guardrails/)：WAF 规则的灰度与熔断，与第 5.1 节的规则集系统相邻。

## 参考文献

[1] Chunqiang Tang, Thawan Kooburat, Pradeep Venkatachalam, Akshay Chander, Zhe Wen, Aravind Narayanan, Patrick Dowell, Robert Karl. Holistic Configuration Management at Facebook. ACM SOSP (2015) [https://sigops.org/s/conferences/sosp/2015/current/2015-Monterey/printable/008-tang.pdf](https://sigops.org/s/conferences/sosp/2015/current/2015-Monterey/printable/008-tang.pdf)

[2] Unleash. SDK overview: default refresh intervals, offline behavior and bootstrap. Unleash Docs (2026) [https://docs.getunleash.io/reference/sdks](https://docs.getunleash.io/reference/sdks)

[3] LaunchDarkly. Flag evaluation rules in server-side SDKs. LaunchDarkly Docs (2026) [https://launchdarkly.com/docs/sdk/concepts/flag-evaluation-rules](https://launchdarkly.com/docs/sdk/concepts/flag-evaluation-rules)

[4] Unleash. Stickiness. Unleash Docs (2026) [https://docs.getunleash.io/reference/stickiness](https://docs.getunleash.io/reference/stickiness)

[5] flagd. Fractional operation. flagd Documentation (2026) [https://flagd.dev/reference/custom-operations/fractional-operation/](https://flagd.dev/reference/custom-operations/fractional-operation/)

[6] OpenFeature. Specification, Section 1: Flag Evaluation API (2026) [https://openfeature.dev/specification/sections/flag-evaluation](https://openfeature.dev/specification/sections/flag-evaluation)

[7] Dane Knecht. Cloudflare outage on December 5, 2025. Cloudflare Blog (2025) [https://blog.cloudflare.com/5-december-2025-outage/](https://blog.cloudflare.com/5-december-2025-outage/)

[8] Jacob Gabrielson. Avoiding fallback in distributed systems. Amazon Builders' Library (2019) [https://aws.amazon.com/builders-library/avoiding-fallback-in-distributed-systems/](https://aws.amazon.com/builders-library/avoiding-fallback-in-distributed-systems/)

[9] Murali Krishna Ramanathan, Lazaro Clapp, Rajkishore Barik, Manu Sridharan. Piranha: Reducing Feature Flag Debt at Uber. ICSE-SEIP (2020) [https://doi.org/10.1145/3377813.3381350](https://doi.org/10.1145/3377813.3381350)

[10] U.S. Securities and Exchange Commission. In the Matter of Knight Capital Americas LLC, Release No. 34-70694 (2013) [https://www.sec.gov/files/litigation/admin/2013/34-70694.pdf](https://www.sec.gov/files/litigation/admin/2013/34-70694.pdf)

[11] Pete Hodgson. Feature Toggles (aka Feature Flags). martinfowler.com (2017) [https://martinfowler.com/articles/feature-toggles.html](https://martinfowler.com/articles/feature-toggles.html)

[12] Unleash. Feature flags: types, expected lifetime, dependencies and naming patterns. Unleash Docs (2026) [https://docs.getunleash.io/reference/feature-toggles](https://docs.getunleash.io/reference/feature-toggles)

[13] Google. Site Reliability Engineering, Chapter 27: Reliable Product Launches at Scale (online edition, 2017) [https://sre.google/sre-book/reliable-product-launches/](https://sre.google/sre-book/reliable-product-launches/)

[14] OpenFeature. Specification, Section 2: Providers (2026) [https://openfeature.dev/specification/sections/providers](https://openfeature.dev/specification/sections/providers)

[15] OpenFeature. Specification: Glossary, SDK Paradigms (2026) [https://openfeature.dev/specification/glossary](https://openfeature.dev/specification/glossary)

[16] LaunchDarkly. Choosing an SDK type. LaunchDarkly Docs (2026) [https://launchdarkly.com/docs/sdk/concepts/client-side-server-side](https://launchdarkly.com/docs/sdk/concepts/client-side-server-side)

[17] Unleash. Unleash architecture overview. Unleash Docs (2026) [https://docs.getunleash.io/understanding-unleash/unleash-overview](https://docs.getunleash.io/understanding-unleash/unleash-overview)

[18] flagd. Architecture: RPC vs In-Process Evaluation. flagd Documentation (2026) [https://flagd.dev/architecture/](https://flagd.dev/architecture/)

[19] Dane Knecht. Code Orange: Fail Small — our resilience plan following recent incidents. Cloudflare Blog (2025) [https://blog.cloudflare.com/fail-small-resilience-plan/](https://blog.cloudflare.com/fail-small-resilience-plan/)

[20] W3C. Propagation format for distributed context: Baggage. W3C Candidate Recommendation Snapshot (2024) [https://www.w3.org/TR/baggage/](https://www.w3.org/TR/baggage/)

[21] OpenFeature. Specification, Section 5: Events (2026) [https://openfeature.dev/specification/sections/events](https://openfeature.dev/specification/sections/events)

[22] LaunchDarkly. Storing data: persistent feature stores. LaunchDarkly Docs (2026) [https://launchdarkly.com/docs/sdk/features/storing-data](https://launchdarkly.com/docs/sdk/features/storing-data)

[23] LaunchDarkly Status. Web application unavailable and flag delivery evaluations have elevated failure rate (2026-07-10) [https://status.launchdarkly.com/incidents/chywwz01ptb0](https://status.launchdarkly.com/incidents/chywwz01ptb0)

[24] Google Cloud. Service Health incident report: Google Cloud, Google Workspace and Google Security Operations products experienced increased 503 errors (2025-06-12) [https://status.cloud.google.com/incidents/ow5i3PPK96RduMcb1SsW](https://status.cloud.google.com/incidents/ow5i3PPK96RduMcb1SsW)

[25] Jeremy Hartman. Code Orange: Fail Small is complete. The result is a stronger Cloudflare network. Cloudflare Blog (2026) [https://blog.cloudflare.com/code-orange-fail-small-complete/](https://blog.cloudflare.com/code-orange-fail-small-complete/)

[26] LaunchDarkly. java-core: HttpErrors.java, shared internal HTTP error helpers (source, commit 79766a1, 2026) [https://github.com/launchdarkly/java-core/blob/79766a1ea917a018ab4a0bb8baf19fb11b77d80a/lib/shared/internal/src/main/java/com/launchdarkly/sdk/internal/http/HttpErrors.java](https://github.com/launchdarkly/java-core/blob/79766a1ea917a018ab4a0bb8baf19fb11b77d80a/lib/shared/internal/src/main/java/com/launchdarkly/sdk/internal/http/HttpErrors.java)

[27] LaunchDarkly. java-core PR #204: add FailureClass enum and classifier helpers to HttpErrors (2026) [https://github.com/launchdarkly/java-core/pull/204](https://github.com/launchdarkly/java-core/pull/204)

[28] Unleash. Technical debt: stale and potentially stale flags. Unleash Docs (2026) [https://docs.getunleash.io/reference/technical-debt](https://docs.getunleash.io/reference/technical-debt)

[29] LaunchDarkly Status. Launchdarkly UI is down and flag evaluation errors are occuring (2026-07-10) [https://status.launchdarkly.com/incidents/bl2l2fx69w0x](https://status.launchdarkly.com/incidents/bl2l2fx69w0x)

[30] LaunchDarkly Status. LaunchDarkly is operational but customer action may be required (2026-07-10 to 2026-07-29) [https://status.launchdarkly.com/incidents/44vx9yyr4vgw](https://status.launchdarkly.com/incidents/44vx9yyr4vgw)

---

上一篇：[CTL-15｜变更控制｜金丝雀的统计判定：样本量与功效、SPRT 与 mSPRT 序贯检验、多重比较与偷看问题](./15-canary-sequential-testing.md) · [目录](./README.md) · 下一篇：[CTL-17｜算力与流量护栏｜功率封顶控制环：机柜与机房超额订阅、封顶时延与优先级降频](./17-power-capping-control.md)
