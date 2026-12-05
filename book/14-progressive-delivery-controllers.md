# CTL-14｜变更控制｜渐进发布控制器：Argo Rollouts 与 Flagger 分析阶段、自动回滚判据与回滚本身的风险

> **一句话**：Argo Rollouts 和 Flagger 把发布写成一条控制回路：按步骤调流量权重，按周期查一次指标，失败计数到上限就把权重归零。它拦住坏版本的速度由权重、判定间隔和失败上限共同决定；它会不会误判，取决于每个判定窗口里有多少样本、查询口径是否只看金丝雀；它的退路，也就是回滚，只有在新旧版本能读懂彼此写下的数据、配置随代码一起回退时才是安全的。
>
> 🎯 **这篇文档解决什么问题**：线上有四个反直觉现象。分析模板写着成功率低于 95% 就失败，一个返回 5% 错误的金丝雀却一路升到 80% 权重；低流量服务上同一个好版本，这次被自动回滚，下次又顺利发布；回滚已经完成，故障换了一种形式继续，持续时间比第一次还长；4 个副本的服务设了 10% 的金丝雀，第一步就有 20% 的 Pod 跑着新版本。
>
> 使用方式：第 1 章拆开两个控制器的回路和中止语义；第 2 章算判定窗口、步长与暂停决定的检测时延、暴露量和误报漏报；第 3 章讲流量切分方式怎样决定判定窗口里的样本；第 4 章讲回滚本身的风险和先扩后缩的兼容性前提；第 5 章读两起公开事故和两个示意场景。值班排障可直接翻到第 6 章。文中公开资料核对于 2026 年 12 月，默认值以 Argo Rollouts v1.10.2 与 Flagger v1.45.0 的源码为准。

## 导读 · 先给结论

- **拦截速度由权重、间隔和失败上限共同决定**：Flagger 文档给出两条公式，一次完整分析至少需要 `interval × (maxWeight / stepWeight)`，指标持续失败时回滚需要 `interval × threshold`；文档示例（间隔 1 分钟、步长 2%、上限 50%、threshold 10）分别是 25 分钟和 10 分钟[[1]](https://docs.flagger.app/usage/deployment-strategies)。Argo Rollouts 的指标在失败次数大于 `failureLimit` 时判失败，`failureLimit` 默认 0，第一次失败就中止[[2]](https://argo-rollouts.readthedocs.io/en/stable/features/analysis/)[[3]](https://github.com/argoproj/argo-rollouts/blob/v1.10.2/analysis/analysis.go)。本文的示意算例里，同一个返回 5% 错误的坏版本，四种配置在中止前发出的坏响应从 600 个到 27,000 个，相差 45 倍。
- **查询口径错了，阈值再严也拦不住**：Google SRE Workbook 的例子里，5% 的金丝雀返回 20% 的错误，整体只看到 1% 的错误率[[4]](https://sre.google/workbook/canarying-releases/)。Argo Rollouts 文档的分析示例按整个服务算成功率、阈值 95%[[2]](https://argo-rollouts.readthedocs.io/en/stable/features/analysis/)，照这个口径，设稳定版本错误率 0.1%，权重 20% 的金丝雀要错 24.6% 才会触发。
- **样本量同时决定误报和漏报**：总流量 50 req/s、权重 5%、1 分钟窗口时，一次检查只有 150 个请求，99% 的成功率阈值意味着出现第 2 个错误就判失败。示意计算里，threshold 不设（默认为 1[[5]](https://github.com/fluxcd/flagger/blob/v1.45.0/pkg/apis/flagger/v1beta1/canary.go)）时，错误率 0.5% 的好版本在 20 req/s 下有 39.9% 的概率被回滚；到 1,000 req/s，错误率升到 0.9% 的回归版本仍有 61.1% 的概率被放行。判定的统计学留给 CTL-15。
- **回滚也是一次发布，而且更少被测试**：AWS 的经验是，不能回滚最常见的原因是协议变更[[6]](https://aws.amazon.com/builders-library/ensuring-rollback-safety-during-deployments/)；GitLab.com 把删表、删列这类部署后迁移当作回滚不能越过的点[[7]](https://gitlab.com/gitlab-org/release/docs/-/blob/master/runbooks/rollback-a-deployment.md)。Stripe 2019-07-10 的第二次降级来自回滚本身：回到已知稳定版本后，它和新近上线的一项配置相互作用，持续 93 分钟，比第一次长 66 分钟[[8]](https://stripe.com/rcas/2019-07-10)。

本篇在全书四个维度里的位置：护栏与回退是主线，自动中止和回滚是发布回路的退路，第 4 章讲这条退路自己的风险；信号与时延对应判定窗口和查询口径；执行与爆炸半径对应权重和每一步停留的时间；增益与稳定对应失败上限，太低误杀好版本，太高放大坏版本。发布灰度的原则、金丝雀为什么要有对照组，见 SRE-RunBook 的 [SRE-09](https://zyaochen.github.io/sre-runbook/09-change-management/)；配置推送是另一类执行器，见 [CTL-13](./13-config-push-poison-pill.md)；判定的样本量、功效和序贯检验见 [CTL-15](./15-canary-sequential-testing.md)。

![发布控制器按周期查指标，失败够数就把权重归零](assets/14-progressive-delivery-controllers/fig-01.svg)

| 章节 | 回答的线上问题 | 核心机制 | 首选工具 |
|---|---|---|---|
| 第 1 章 · 两个控制器的回路 | 分析失败、出错、没数据时控制器各做什么 | 步骤表、AnalysisRun 三种结局、累计失败计数、中止后的期望状态 | `kubectl argo rollouts get rollout`、Canary 事件 |
| 第 2 章 · 窗口、步长与暂停 | 坏版本多久被拦下、拦下前伤了多少请求、为什么会误判 | 检测时延、暴露量、绝对阈值与对照比较 | `calc/14.py`、AnalysisRun 测量记录 |
| 第 3 章 · 流量切分与样本 | 金丝雀实际拿到多少流量、判定窗口里有多少样本 | 副本比例近似、长连接、网格权重、口径稀释 | 网格权重、按版本拆分的请求计数 |
| 第 4 章 · 回滚本身的风险 | 回滚为什么会失败或引发新故障 | 回滚重走步骤、数据格式、配置与代码错配、先扩后缩 | 回滚窗口、升降级测试、迁移边界 |
| 第 5 章 · 典型故障与公开事故 | 真实系统里回滚怎样出事、判定怎样失灵 | 回滚撞上新配置、回滚唤醒旧代码、小流量误判、配置共享 | Stripe 复盘、SEC 处罚令与两个示意场景 |
| 第 6 章 · Runbook | 发布卡住、误回滚、回滚后仍故障时怎么查 | 12 条检查项 | kubectl 插件、PromQL、迁移记录 |

## 第 1 章 · 两个控制器的回路：步骤、分析与中止

发布控制器的执行器是流量权重，传感器是一条指标查询，控制律是一个失败计数器。两个控制器的差别集中在三处：什么时候推进，什么样的结果算失败，中止以后集群停在什么状态。

### 1.1 Argo Rollouts：步骤表驱动，分析有三种结局

Argo Rollouts 用 `Rollout` 资源替代 Deployment。`.spec.template` 一变，控制器就按 `steps` 列表逐步执行，最基本的两步是 `setWeight` 和 `pause`：前者设定发给金丝雀的流量百分比，后者让发布停下，带 `duration` 时等满时长再走，不带时无限期暂停，直到有人执行 `promote`[[9]](https://argo-rollouts.readthedocs.io/en/stable/features/canary/)。

分析有两种挂法。内联分析是步骤表里的一步，到达这一步时创建 `AnalysisRun`，阻塞发布直到它结束，结果决定继续还是整体中止；后台分析与步骤并行，没有结束时间，一直跑到被停止或失败，可以用 `startingStep` 推迟到某一步再开始。一个 `AnalysisRun` 结束时有三种结局：Successful、Failed、Inconclusive，分别让发布继续、中止、暂停。Inconclusive 指测量值既不满足成功条件也不满足失败条件，或者指标没有定义任何条件，此时发布停在当前步骤，等人决定恢复还是中止[[2]](https://argo-rollouts.readthedocs.io/en/stable/features/analysis/)。

单个指标的判定由几个计数控制：

- **测量节奏**：没有 `initialDelay` 时，`AnalysisRun` 一启动就做第一次测量，之后每隔 `interval` 做一次，到 `count` 次为止[[3]](https://github.com/argoproj/argo-rollouts/blob/v1.10.2/analysis/analysis.go)。
- **失败上限**：`failureLimit` 是允许的失败次数，默认 0，即不容忍任何失败[[2]](https://argo-rollouts.readthedocs.io/en/stable/features/analysis/)。源码里的判定条件是失败次数大于 `failureLimit`[[3]](https://github.com/argoproj/argo-rollouts/blob/v1.10.2/analysis/analysis.go)，所以 `failureLimit: 3` 意味着第 4 次失败才中止；文档里一个示例把它描述成三次失败后判失败，两者以源码为准。失败次数是这一轮分析的累计值，不要求连续。
- **出错上限**：查询本身出错（例如 Prometheus 不可达）记为 Error，连续出错次数超过 `consecutiveErrorLimit` 时整个指标判为 Error，默认上限 4[[10]](https://github.com/argoproj/argo-rollouts/blob/v1.10.2/utils/defaults/defaults.go)，出错后每 10 秒重试一次[[3]](https://github.com/argoproj/argo-rollouts/blob/v1.10.2/analysis/analysis.go)。控制器对 Error 和 Failed 的处理相同，都会中止发布[[11]](https://github.com/argoproj/argo-rollouts/blob/v1.10.2/rollout/analysis.go)。

```yaml
apiVersion: argoproj.io/v1alpha1
kind: AnalysisTemplate
metadata:
  name: canary-success-rate
spec:
  args:
  - name: canary-hash          # Rollout 里用 valueFrom.podTemplateHashValue: Latest 传入
  metrics:
  - name: success-rate
    interval: 1m
    count: 10
    failureLimit: 2            # 第 3 次失败才中止
    consecutiveErrorLimit: 4   # 显式写出默认值
    # 只看新版本 Pod；假设抓取配置把 Pod 标签 rollouts-pod-template-hash 映射成指标标签
    successCondition: len(result) > 0 && result[0] >= 0.99
    failureCondition: len(result) > 0 && result[0] < 0.98
    provider:
      prometheus:
        address: http://prometheus.monitoring:9090
        query: |
          sum(rate(http_requests_total{app="checkout",code!~"5..",rollouts_pod_template_hash="{{args.canary-hash}}"}[1m]))
          /
          sum(rate(http_requests_total{app="checkout",rollouts_pod_template_hash="{{args.canary-hash}}"}[1m]))
```

这个模板里成功率在 98% 到 99% 之间的测量记为 Inconclusive；`inconclusiveLimit` 在源码里默认为 0[[3]](https://github.com/argoproj/argo-rollouts/blob/v1.10.2/analysis/analysis.go)，一次 Inconclusive 就让发布暂停等人看；查询返回空数组时两个条件都不成立，同样落到 Inconclusive。文档专门给了空结果和 NaN 的处理示例：`isNaN(result) || result >= 0.95` 会把 NaN 判为成功[[2]](https://argo-rollouts.readthedocs.io/en/stable/features/analysis/)。成功率的分母为 0 时结果就是 NaN，这样写等于让一个没收到流量的金丝雀通过分析，第 2.4 节会把它归入漏报。

### 1.2 Flagger：定时器驱动，只有一个累计失败计数器

Flagger 的组织方式不同。它为目标 Deployment 生成一个 `<name>-primary` 副本作为稳定版本，平时全部流量走 primary，目标 Deployment 缩到 0；目标 Deployment 的 PodSpec、挂载的 ConfigMap 或 Secret 一变，就触发一轮分析[[12]](https://docs.flagger.app/usage/how-it-works)。分析由一个全局 `interval` 驱动，默认 60 秒，设得再小也按 10 秒算[[5]](https://github.com/fluxcd/flagger/blob/v1.45.0/pkg/apis/flagger/v1beta1/canary.go)。每个周期它检查 Deployment 状态、调用 webhook、查内置或自定义指标；全部通过就把金丝雀权重加一个 `stepWeight`，任一项失败就停止推进并把失败计数加 1；失败计数达到 `threshold` 时把流量全部切回 primary、把金丝雀缩到 0 并标记失败[[1]](https://docs.flagger.app/usage/deployment-strategies)。

三处细节决定了它的行为：

- 失败计数是整轮分析的累计值。源码只在新一轮分析开始时清零，失败的周期不推进权重，也不抵消之前的失败；判定条件是累计失败数大于等于 `threshold`[[13]](https://github.com/fluxcd/flagger/blob/v1.45.0/pkg/controller/scheduler.go)。`threshold` 不设时按 1 处理[[5]](https://github.com/fluxcd/flagger/blob/v1.45.0/pkg/apis/flagger/v1beta1/canary.go)，一次失败就回滚。
- 内置的 `request-success-rate` 是对金丝雀自身算的绝对阈值，查询形如非 5xx 请求速率除以全部请求速率，窗口等于指标的 `interval`[[14]](https://docs.flagger.app/faq)，没有和 primary 做比较。
- 查不到数据和查询出错都会记为一次失败。源码在没有取到值时记录事件 `no values found ... probably ... is not receiving traffic`，查询失败时记录 `Prometheus query failed`，两种情况都返回失败[[15]](https://github.com/fluxcd/flagger/blob/v1.45.0/pkg/controller/scheduler_metrics.go)。

推进到 `maxWeight` 以后，Flagger 进入提升阶段：把 ConfigMap、Secret 和 Pod 模板从金丝雀复制到 primary，等 primary 滚动更新完成，再把流量切回 primary，金丝雀缩到 0[[1]](https://docs.flagger.app/usage/deployment-strategies)。这一步意味着，最终接全部流量的是一批新建的 primary Pod，它们走的是一次普通的滚动更新，提升阶段本身不在金丝雀分析的覆盖范围内。

![分析失败或出错都会中止，结论不明只会暂停](assets/14-progressive-delivery-controllers/fig-02.svg)

### 1.3 两种控制律放在一起看

![Argo 分三种结局，Flagger 只数累计失败](assets/14-progressive-delivery-controllers/fig-03.svg)

Argo Rollouts 把不确定的结果单独列出来，代价是发布可能长时间停在 Paused 等人处理；Flagger 没有这一状态，监控后端抖一下就累积失败次数。两者都把传感器故障当作失败处理：Argo 在连续 5 次查询出错后中止，按 10 秒的重试间隔，从第一次出错算起约 40 秒；Flagger 每个查询失败的周期都记一次失败，`threshold` 为 1 时一次就够。这种 fail-closed 设计对金丝雀是合理的，中止的代价只是新版本没上；但监控后端在发布高峰期整体不可用时，所有进行中的发布会同时回滚。

### 1.4 中止以后：权重归零，期望状态却还指向新版本

中止动作因流量切分方式而异。用了服务网格或 Ingress 做流量路由时，Argo Rollouts 默认让稳定版本的 ReplicaSet 在整个发布过程中保持满副本，中止时流量可以立刻切回[[16]](https://argo-rollouts.readthedocs.io/en/stable/features/traffic-management/)；新版本的 ReplicaSet 默认在中止 30 秒后缩容，由 `abortScaleDownDelaySeconds` 控制。没有流量路由的基础金丝雀，中止是一次滚回稳定版本的滚动更新[[17]](https://argo-rollouts.readthedocs.io/en/stable/features/scaledown-aborted-rs/)，稳定版本此前被缩小的那部分副本要重新拉起、通过就绪检查才能接流。打开 `dynamicStableScale` 以后，稳定版本随着金丝雀权重上升而缩小，可以省下一倍的 Pod，代价同样是中止时要把稳定版本扩回来[[9]](https://argo-rollouts.readthedocs.io/en/stable/features/canary/)。

中止只改集群里的实际状态，不改期望状态。`kubectl argo rollouts abort` 的说明写得很直接：中止后 `spec.template` 仍然是新版本，Rollout 一旦离开中止状态就会再次尝试新版本，要彻底回退需要把 `spec.template` 改回旧版本[[18]](https://argo-rollouts.readthedocs.io/en/stable/generated/kubectl-argo-rollouts/kubectl-argo-rollouts_abort/)。和 Argo CD 一起用时，Git 里是 N+1，集群跑的是 N，Rollout 被标为 Degraded，Argo CD 的同步不会再做什么，因为 Git 和集群里的 Rollout 对象一致，都写着 N+1[[19]](https://argo-rollouts.readthedocs.io/en/stable/FAQ/)。这个分叉本身是安全的，但它让线上到底跑什么版本有了两个答案。Spotify 2026-09-29 的事故里，向 Argo Rollouts 的迁移与发布系统的 diff 规则相互作用，让每次同步都把副本数改回最小值[[20]](https://engineering.atspotify.com/2026/11/september-29-outage-incident-report-what-we-learnt)，完整经过见 [CTL-09](./09-autoscaling-loops.md) 第 5.1 节。

## 第 2 章 · 判定窗口、步长与暂停：检测时延、暴露量与误判

发布控制器的三个参数（每一步的权重、每次判定的间隔、允许的失败次数）共同决定两件事：坏版本被拦下之前伤了多少请求，好版本被误杀的概率有多大。两件事朝相反方向拉。

### 2.1 检测时延：从坏版本上线到权重归零

把检测时延拆开，有四段：指标从产生到可查询的延迟（抓取周期加规则评估）、查询窗口填满新版本数据所需的时间、判定间隔乘以需要的失败次数、中止动作生效的时间。前两段属于传感器，第三段是控制律，第四段是执行器。

控制律这一段可以直接算。Flagger 的回滚时间是 `interval × threshold`[[1]](https://docs.flagger.app/usage/deployment-strategies)：间隔 1 分钟、threshold 5 时是 5 分钟，文档示例的 threshold 10 是 10 分钟。这是文档口径；按 Flagger v1.45.0 的 `scheduler.go`，第一个周期只设权重不做检查，失败数到达 threshold 后要到下一周期才真正回滚，实际停留约 `interval × (threshold + 1)`，本篇下面的算例沿用文档口径，实际暴露量会再多一个间隔。Argo Rollouts 在坏版本从分析一开始就失败时，第 `failureLimit + 1` 次失败落在 `failureLimit × interval` 之后；文档的后台分析示例用 5 分钟间隔、`failureLimit: 3`，是 15 分钟，坏版本恰好在一次测量之后才开始出错时还要多等一个间隔，最长 20 分钟。同一个示例用 `startingStep: 2` 让分析从 40% 那一步开始[[2]](https://argo-rollouts.readthedocs.io/en/stable/features/analysis/)，前 10 分钟 20% 权重的阶段完全没有判定，从发布开始算，中止要到第 25 分钟。

传感器这一段常被忽略。Workbook 建议指标的统计间隔不长于金丝雀的持续时间[[4]](https://sre.google/workbook/canarying-releases/)，查询窗口越长，新版本的坏数据被旧数据稀释得越久。Argo Rollouts 文档示例里的查询用 `irate(...[5m])`[[2]](https://argo-rollouts.readthedocs.io/en/stable/features/analysis/)，而 Prometheus 的 `irate` 只用窗口内最后两个样本，名义上是 5 分钟窗口，实际反映的是最近一个抓取间隔，噪声大、反应快；`rate` 用整个窗口并做外推[[21]](https://prometheus.io/docs/prometheus/latest/querying/functions/)，平滑、反应慢。同一个阈值配上两个函数，误判率和检测时延都不同。

### 2.2 暴露量：权重乘以时长

坏版本在中止前造成的伤害，近似等于金丝雀权重、总流量、错误率与停留时间四者之积在各步上的和。按示意参数（总流量 1,000 req/s，坏版本从第一秒起返回 5% 错误），四种配置的差别如下：

![权重乘判定时长决定暴露量，四种配置最多差 45 倍](assets/14-progressive-delivery-controllers/fig-04.svg)

- Flagger 文档示例的参数，坏版本停在 2% 权重，10 分钟后回滚，发出 600 个坏响应。
- Argo Rollouts 内联分析放在 `setWeight: 5` 之后的 5 分钟暂停后，`failureLimit` 用默认 0，5 分钟、750 个。
- Flagger 步长 10%、threshold 5，停在 10% 权重 5 分钟，1,500 个。
- 套用 Argo Rollouts 文档后台分析示例的节奏（20%、40%、60%、80% 各停 10 分钟，`startingStep: 2` 让分析从 40% 那一步开始、5 分钟一次、`failureLimit: 3`），查询改成只看金丝雀，中止时已经是第 25 分钟、权重 60%，27,000 个，是第一种的 45 倍、第三种的 18 倍。

由此可见三点：第一步的权重和判定时长最关键；后台分析的 `startingStep` 让前几步在没有传感器的情况下运行；threshold 越大暴露量线性增加，换来的是第 2.4 节的误杀率下降。

另一种限制暴露量的办法是让第一阶段足够小、足够久。AWS 的流水线里，one-box 阶段一般只服务一个区域或可用区不超过 10% 的请求，部署后至少等 1 小时，第一个区域波次之后至少等 12 小时，之后每个波次等 2 到 4 小时；等待时间还附带数据点要求，文中的例子是至少收到 100 个对 Create API 的请求。这种节奏下，一次变更大约四五个工作日才部署到全部区域[[22]](https://aws.amazon.com/builders-library/automating-safe-hands-off-deployments/)。Argo Rollouts 的最佳实践给出的是另一端的尺度：推荐的发布时长是 15 到 20 分钟、最多 1 到 2 小时，并希望指标能在 5 到 15 分钟内告诉你部署是否成功[[23]](https://argo-rollouts.readthedocs.io/en/stable/best-practices/)。

### 2.3 绝对阈值、对照比较与稀释

判据有两类写法。绝对阈值只看金丝雀自身，例如 Flagger 文档示例里内置成功率检查的下限 99%[[24]](https://docs.flagger.app/usage/metrics)；对照比较把金丝雀和同时运行的基线放在一起，看差异是否显著。Workbook 指出，时间是观测指标变化的最大来源之一，前后对比会把工作日和周末的差异当成版本差异，因此建议金丝雀和同时运行的对照组比较；同时也提醒，对照组可能被金丝雀的坏行为连带影响，所以还要用 SLO 这类绝对量兜底[[4]](https://sre.google/workbook/canarying-releases/)。

Spinnaker 的 Kayenta 是对照比较的代表。它的建议是，始终把金丝雀和同时部署、规模相同的基线比较，而不是和当前的生产部署比较[[26]](https://spinnaker.io/docs/guides/user/canary/best-practices/)。判定器对每个指标做 Mann-Whitney U 检验，98% 置信区间完全落在容差带之外才判 High 或 Low，再按通过的指标占比算分；分数低于 marginal 阈值立即失败，最终分数达到 pass 阈值才算通过[[25]](https://spinnaker.io/docs/guides/user/canary/judge/)，建议起点是 75 和 95[[26]](https://spinnaker.io/docs/guides/user/canary/best-practices/)。它对样本也有明确要求：每个指标至少 50 个时间序列数据点，建议的起步配置是金丝雀运行 3 小时、每 1 小时判一次[[26]](https://spinnaker.io/docs/guides/user/canary/best-practices/)，按 1 分钟分辨率，每次判定有 60 个点。Argo Rollouts 的 Experiment 资源也是为同一个目的设计的：同时启动基线和金丝雀，用同样的条件比较两者的指标[[2]](https://argo-rollouts.readthedocs.io/en/stable/features/analysis/)。

绝对阈值最常见的问题是口径。Workbook 的例子：让 20% 的请求出错，若金丝雀占 5% 的流量，整体错误率只有 1%，看整个系统的监控只能看到 1%，所以要能按金丝雀和对照组拆开看[[4]](https://sre.google/workbook/canarying-releases/)。Argo Rollouts 文档的分析示例查询的是 `destination_service` 上的全部请求，成功率阈值 95%[[2]](https://argo-rollouts.readthedocs.io/en/stable/features/analysis/)，这个口径同时包含新旧两个版本。设稳定版本错误率 0.1%，权重为 `w` 时，让这项检查失败所需的金丝雀错误率是：

$$p_{\text{canary}} \ge \frac{(1 - S) - (1 - w)\,p_0}{w}$$

其中 `S` 是成功率阈值，`p_0` 是稳定版本的错误率。

![全服务口径下，20% 权重的金丝雀要错 24.6% 才触发](assets/14-progressive-delivery-controllers/fig-07.svg)

权重 5% 时金丝雀要错 98.1%，权重 10% 时 49.1%，权重 40% 时 12.4%，权重 80% 时 6.2%。一个返回 5% 错误的坏版本，在 40% 权重下整体成功率 97.94%，在 80% 权重下 95.98%，每一步都通过，最后被提升为稳定版本。这就是开头第一个现象的来源：阈值写在了一个被稀释的信号上。

### 2.4 误报与漏报：每个窗口里有多少样本

误报是好版本被回滚，漏报是坏版本被放行。两者在发布控制器里的成本不对称：误报的代价是一次重新发布和一段排查时间，漏报的代价是一次全量故障。误判取舍的公开数据见 SRE-09 第 5 章，这里只算一个控制器层面的量：每个判定窗口里的样本数。

一次判定的样本数是 `n = 权重 × 总流量 × 窗口`。总流量 50 req/s、权重 5%、窗口 1 分钟，`n = 150`；99% 的成功率阈值意味着错误超过 1.5 个就失败，也就是出现第 2 个错误。好版本的错误率若是 0.5%，期望错误数 0.75 个，一次检查失败的概率是 17.3%；权重到 10% 时 `n = 300`，要 4 个错误才失败，概率降到 6.6%。总流量 2,000 req/s、权重 5% 时，`n = 6000`，要 61 个错误才失败，期望只有 30 个，误判概率可以忽略。Workbook 的说法是，只收到少量请求就结束金丝雀，对请求种类多的系统提供不了有用的信号；处理速率越高，拿到代表性样本需要的时间越短[[4]](https://sre.google/workbook/canarying-releases/)。

把单次检查放进 Flagger 的累计计数里，能算出一整轮分析的误报和漏报。示意配置：权重从 10% 起每步加 10% 到 50%，每步一次 1 分钟的检查，失败的检查不推进、累计到 threshold 就回滚。

![流量越小越容易误杀好版本，流量越大越放过回归](assets/14-progressive-delivery-controllers/fig-05.svg)

| 总流量 req/s | 20 | 50 | 100 | 200 | 500 | 1000 |
|---|---|---|---|---|---|---|
| 好版本，threshold 1 | 39.9% | 12.4% | 4.5% | 1.0% | 0.0% | 0.0% |
| 好版本，threshold 3 | 2.5% | 0.1% | 0.0% | 0.0% | 0.0% | 0.0% |
| 回归，threshold 1 | 89.4% | 82.0% | 79.8% | 73.9% | 57.9% | 38.9% |
| 回归，threshold 3 | 49.9% | 33.1% | 29.4% | 21.6% | 8.9% | 2.5% |

四条曲线说明了两件事：

- **小流量下 threshold 1 会误杀好版本**：错误率 0.5% 的好版本，总流量 20 req/s 时有 39.9% 的概率被回滚，50 req/s 时 12.4%，100 req/s 时 4.5%。把 threshold 提到 3，20 req/s 时降到 2.5%，代价是同样的坏版本要多停两个周期。这解释了开头第二个现象。
- **大流量下绝对阈值放过低于阈值的回归**：错误率从 0.5% 升到 0.9%（1.8 倍）的回归版本，在 1,000 req/s 时被回滚的概率只有 38.9%（threshold 1）和 2.5%（threshold 3）；流量越大，测量越接近真实值 0.9%，而 0.9% 低于 1% 的阈值，所以越来越稳定地通过。小流量下它被回滚的概率高，靠的是噪声，算不上检测能力。

漏报还有几类与样本无关的来源，它们在判定窗口里根本没有信号：

- **代码路径没被走到**：Google Cloud 2025-06-12 的事故里，新加的配额策略检查随二进制版本逐个区域发布，但出错的代码路径要一种策略变更才会触发，发布期间从未被执行；这段代码既没有足够的错误处理，也没有功能开关保护[[27]](https://status.cloud.google.com/incidents/ow5i3PPK96RduMcb1SsW)。配置变更触发潜伏缺陷的推送机制，见 [CTL-13](./13-config-push-poison-pill.md)。
- **只在特殊状态下才出现的缺陷**：Stripe 的数据库小版本升级经过分阶段上线，在生产里运行三个月、经历多次正常切主，缺陷只在多个节点同时卡住的状态下才出现[[8]](https://stripe.com/rcas/2019-07-10)，第 5.1 节细读。
- **没收到流量却通过**：第 1.1 节的 NaN 判为成功，或者自定义指标在无流量时返回 0 错误。Flagger 的内置检查把「没有数据」记为失败[[15]](https://github.com/fluxcd/flagger/blob/v1.45.0/pkg/controller/scheduler_metrics.go)，在这一点上更保守。
- **样本不代表全量**：Cloudflare 2022-06-21 的路由策略变更按分阶段流程推进，但错开顺序直到最后一步才包含新架构的 MCP 机房；这 19 个机房只占网络的 4%，这次故障却影响了 50% 的请求，变更到达它们时才出事[[28]](https://blog.cloudflare.com/cloudflare-outage-on-june-21-2022/)。

误报和漏报的取舍、需要多少样本才能以给定的功效发现 1.8 倍的回归、多次偷看结果为什么会放大误报，属于判定的统计学，见 [CTL-15](./15-canary-sequential-testing.md)。

## 第 3 章 · 流量切分的实现：判定看到的样本从哪来

权重是控制器的输出，样本是传感器的输入，两者之间隔着流量切分的实现。同一个 `setWeight: 10`，用副本比例实现和用网格权重实现，金丝雀实际拿到的请求量可以差一倍。

### 3.1 副本比例：用 Pod 数逼近权重

没有服务网格时，Kubernetes 的 Service 只能按选择器把流量分给后端 Pod，控制不同版本流量比例的唯一办法是调整两边的副本数[[16]](https://argo-rollouts.readthedocs.io/en/stable/features/traffic-management/)。Argo Rollouts 的基础金丝雀就是这样做的：10 个副本、`setWeight: 10` 时，新版本 1 个、旧版本 9 个；`setWeight: 41` 时找最接近的整数，新版本 4 个、旧版本 6 个[[9]](https://argo-rollouts.readthedocs.io/en/stable/features/canary/)。`maxSurge` 大于 0 时，源码在候选值里还会考虑多拉起 1 个副本（总数加 1），并且规定权重在 1 到 99 之间、副本不止 1 个时，两边都至少有 1 个 Pod[[29]](https://github.com/argoproj/argo-rollouts/blob/v1.10.2/utils/replicaset/canary.go)。

按同一算法复算几种常见规模（`maxSurge` 25%）：

![4 个副本时 setWeight 10 实际给了 20%](assets/14-progressive-delivery-controllers/fig-06.svg)

4 个副本时，`setWeight` 5、10、20 得到的都是 1 个金丝雀对 4 个稳定副本，Pod 占比 20%；3 个副本时都是 1:3，25%；5 个副本时 5% 和 10% 都是 1:5，16.7%，20% 是 1:4。10 个副本才接近写的值：5% 得到 1:10，即 9.1%；10% 得到 1:9；20% 得到 2:8；50% 时各 5 个。小服务上，步骤表里前几步写的权重几乎不起作用，第一步就把 20% 到 25% 的 Pod 换成了新版本，这是开头第四个现象。暴露量按实际占比算，是步骤表上写的 2 到 5 倍。

Pod 占比也不等于请求占比。kube-proxy 在连接层面选后端，对 HTTP/2 和 gRPC 这类在一条长连接上复用全部请求的协议，标准的连接级负载均衡会失效[[30]](https://kubernetes.io/blog/2018/11/07/grpc-load-balancing-on-kubernetes-without-tears/)：一个客户端连到哪个 Pod，它此后的请求就都去哪里。金丝雀 Pod 可能只接到几个连接，也可能碰巧接到一个大客户端，样本数和构成都随连接分布而变。

### 3.2 服务网格与 Ingress 权重：流量和副本解耦

接入服务网格或 Ingress 以后，流量比例由路由规则控制，和副本数解耦。Argo Rollouts 此时让稳定版本保持满副本，保证它随时能承接 100% 的流量；新版本的副本数默认等于最近一个 `setWeight` 乘以总副本数[[16]](https://argo-rollouts.readthedocs.io/en/stable/features/traffic-management/)，按向上取整计算[[29]](https://github.com/argoproj/argo-rollouts/blob/v1.10.2/utils/replicaset/canary.go)。Flagger 的金丝雀和 A/B 测试同样依赖七层流量管理，蓝绿部署则不需要网格[[1]](https://docs.flagger.app/usage/deployment-strategies)。

解耦带来精度，也带来两个新的失配方式：

- **流量和副本不匹配**：`setCanaryScale` 可以单独设定金丝雀的副本数。文档给了一个反例：先把金丝雀定为总副本数的 10%，再 `setWeight: 90`，结果 90% 的流量压在 10% 的 Pod 上[[9]](https://argo-rollouts.readthedocs.io/en/stable/features/canary/)。这时判定看到的延迟和错误是过载造成的，回滚的是一个其实没问题的版本。
- **稳定版本缩小后的回退速度**：`dynamicStableScale` 让稳定版本随权重上升而缩小；中止时，流量随稳定版本扩回而逐步切回，金丝雀随之缩容[[9]](https://argo-rollouts.readthedocs.io/en/stable/features/canary/)。控制器按稳定版本已可用的副本数决定能让出多少权重，不会先切流量再等扩容；代价是中止要等稳定版本重新拉起、通过就绪检查，坏版本在这段时间里继续接一部分流量（第 1.4 节）。

### 3.3 让样本更可比：基线、会话与流量构成

判定要回答的是新版本是否比旧版本差，所以样本需要可比。几条做法都来自上面的文档：

- **同时启动一组基线**：Kayenta 建议基线与金丝雀同时部署、规模相同、承接同类型同数量的流量[[26]](https://spinnaker.io/docs/guides/user/canary/best-practices/)；Argo Rollouts 的 Experiment 可以同时拉起基线和金丝雀两组 ReplicaSet[[2]](https://argo-rollouts.readthedocs.io/en/stable/features/analysis/)。新启动的基线和新启动的金丝雀一样经历冷启动，能把新进程和新版本两种效应分开。
- **按会话固定版本**：Flagger 文档建议，前端这类需要会话亲和的应用用 HTTP 头或 Cookie 匹配条件，让一组用户在整轮分析里停在同一个版本[[1]](https://docs.flagger.app/usage/deployment-strategies)，避免两个版本的指标互相污染。
- **注意请求间的耦合**：Workbook 指出，金丝雀的响应可能改变后续请求的内容，金丝雀的坏行为也会拖累对照组[[4]](https://sre.google/workbook/canarying-releases/)。Argo Rollouts 的最佳实践也提醒，使用共享资源的应用和从队列取数据的 worker 类应用，不改代码很难直接用渐进发布[[23]](https://argo-rollouts.readthedocs.io/en/stable/best-practices/)。

## 第 4 章 · 回滚本身的风险：回滚是一次更少被测试的发布

发布控制器的护栏最终落在回滚上。回滚是一次方向相反的发布，同样要替换进程、同样要和线上数据、配置、其他服务的版本共存，只是在测试和演练里出现得少得多。

### 4.1 回滚的路径：快速回退与重走步骤

Argo Rollouts 默认把重新应用的旧清单当作一次普通的规格变更，完整执行全部步骤，也会再跑一遍分析。例外有两个：回到一个仍在 `scaleDownDelay` 内、副本还在的蓝绿 ReplicaSet；或者在新版本尚未完成升级时回到金丝雀的稳定 ReplicaSet[[31]](https://argo-rollouts.readthedocs.io/en/stable/features/rollback/)。蓝绿的快速回退只在旧 ReplicaSet 缩容之前有效，默认是 30 秒[[19]](https://argo-rollouts.readthedocs.io/en/stable/FAQ/)。超出这些情况，回滚要从头走一遍金丝雀，按第 2.2 节的算例，可能是几十分钟。`rollbackWindow` 可以让最近几个版本的回滚跳过全部步骤[[31]](https://argo-rollouts.readthedocs.io/en/stable/features/rollback/)，它的前提是：被跳过的分析对旧版本没有新的信息可给。

Flagger 在分析期间回滚只需要把流量切回 primary，primary 没有动过，这是它的结构优势。提升完成以后再想回到旧版本，就只能把旧版本当作一次新的变更重新走一轮分析；紧急情况下可以设 `spec.skipAnalysis: true`，Flagger 只检查健康状况就直接提升[[1]](https://docs.flagger.app/usage/deployment-strategies)，代价是这次回滚完全没有判据保护。它还提供 `rollback` 类型的 webhook，在分析或等待确认阶段，webhook 返回成功就停止分析、把全部流量切回 primary[[32]](https://docs.flagger.app/usage/webhooks)，这是人工或外部系统介入的入口。

两个控制器都只管一个应用。Argo Rollouts 的 FAQ 明确说，它对应用之间的依赖一无所知，想在后端发布失败时自动回滚前端，需要自己写编排；更理想的是让服务前后兼容，前端能同时和新旧两个后端一起工作[[19]](https://argo-rollouts.readthedocs.io/en/stable/FAQ/)。

### 4.2 数据格式：新版本写下的数据，旧版本要能读

AWS 把能回滚定义为向后兼容：新版本可以回退到前一版本，而不产生错误、不破坏前一版本已有的功能；不能回滚最常见的原因是协议变更[[6]](https://aws.amazon.com/builders-library/ensuring-rollback-safety-during-deployments/)。文中的几个例子都指向同一个机制：

- 序列化格式从 XML 改成 JSON，一次部署完成的话，已升级的服务器写 JSON，未升级的读不懂。
- 新版本开始写压缩数据以后，回滚就不再是选项。
- 心跳间隔从 5 秒改成 10 秒，旧版本服务器会把新版本当作已经失联而断开连接，前滚和回滚都不安全。

分布式系统的特殊之处在于两个版本一定会同时运行，写入方和读取方可能是不同版本；单机测试环境和一次全量部署的测试环境排除了这种并存，所以发现不了问题[[6]](https://aws.amazon.com/builders-library/ensuring-rollback-safety-during-deployments/)。渐进发布让并存时间变长：Flagger 文档示例的分析至少 25 分钟，Argo Rollouts 文档示例的步骤表要 40 分钟才到全量。按第 2.2 节的示意参数，若这个服务每秒 200 次写入，Flagger 步长 10%、threshold 5 的配置在中止前已经由新版本写下 6,000 条记录，套用 Argo Rollouts 后台分析示例节奏的配置是 108,000 条。回滚把代码换回去，这些记录留在库里，旧版本读到它们时会发生什么，决定了回滚是止血还是第二次故障。

AWS 的对策是两阶段部署和升降级测试。两阶段部署先发一个能读新旧两种格式、仍只写旧格式的版本（准备），稳定几天后再发开始写新格式的版本（激活）；任何一个阶段单独回滚都安全，两个阶段一起回滚不安全。升降级测试在类生产环境里先把变更部署到大约一半机器，验证新旧版本共存，再部署到全部机器，然后发起回滚部署，按同样的步骤一直退回到全部运行旧版本[[6]](https://aws.amazon.com/builders-library/ensuring-rollback-safety-during-deployments/)。

### 4.3 配置与代码：要么一起回滚，要么互相兼容

代码回滚时，配置不一定跟着回滚，反之亦然。两个控制器对配置的处理不同：

- Flagger 默认跟踪目标 Deployment 引用的 ConfigMap 和 Secret，为每个对象生成一份带 `-primary` 后缀的副本[[12]](https://docs.flagger.app/usage/how-it-works)，提升时连同 Pod 模板一起复制到 primary[[1]](https://docs.flagger.app/usage/deployment-strategies)。这样配置和代码成对发布、成对回退。给 ConfigMap 加上 `flagger.app/config-tracking: disabled` 注解后，primary 和金丝雀共用同一个对象[[12]](https://docs.flagger.app/usage/how-it-works)，配置的改动绕过了金丝雀，也不会随回滚退回。
- Argo Rollouts 下，挂载进容器的 ConfigMap 内容变化默认不会触发新的发布。文档建议把内容哈希写进 ConfigMap 名字，让引用随内容变化；但旧的 ConfigMap 可能在新的创建后马上被删除，金丝雀失败时实验和回滚就无法正常工作，建议让部署工具在发布成功之后再删旧对象，例如 Argo CD 的 `PruneLast=true`[[23]](https://argo-rollouts.readthedocs.io/en/stable/best-practices/)。

配置和代码错配有两个方向。代码回滚、配置留在新值：旧代码读到一个它不认识或语义已经变了的配置项，Stripe 2019 的第二次降级就是回滚后的版本和新近上线的配置相互作用[[8]](https://stripe.com/rcas/2019-07-10)。配置回滚、代码留在新版：新代码依赖的配置项消失。Knight Capital 2012 是第一个方向更极端的情况，新代码复用了一个旧功能的开关位，回滚新代码时，开关位的新含义留在了线上订单里[[33]](https://www.sec.gov/files/litigation/admin/2013/34-70694.pdf)，第 5 章细读这两起。

### 4.4 先扩后缩：兼容性前提和回滚边界

先扩后缩（expand and contract，也叫 parallel change）把一次不向后兼容的接口变更拆成扩展、迁移、收缩三个阶段：扩展阶段让接口同时支持新旧两种用法，迁移阶段把所有使用方逐步改到新用法，全部迁完以后在收缩阶段删除旧用法。它的价值在于代码可以停在任何一个阶段发布[[34]](https://martinfowler.com/bliki/ParallelChange.html)，对发布控制器来说，就是每一次发布都有一个能读懂当前数据的回滚目标。

![先扩后缩让每次回滚都落在能读懂新数据的版本](assets/14-progressive-delivery-controllers/fig-08.svg)

这个模式成立有三个前提，每一个都对应一种回滚失败：

- **每一步都要单独发布、单独观察**。准备和激活合在一次发布里，就退化成第 4.2 节的单次格式切换。AWS 在两个阶段之间留几天的观察期[[6]](https://aws.amazon.com/builders-library/ensuring-rollback-safety-during-deployments/)。
- **回滚目标不能越过收缩**。收缩阶段删除的是旧版本依赖的东西，越过它的回滚注定失败。GitLab.com 的发布回滚手册把会改变现有版本所依赖状态的部署后迁移（数据迁移、删表、删列、在 Sidekiq 队列之间迁移任务）定义为回滚不能越过的点，回滚前先用命令检查目标包是否比最近一次部署后迁移更新[[7]](https://gitlab.com/gitlab-org/release/docs/-/blob/master/runbooks/rollback-a-deployment.md)。Argo Rollouts 的 `rollbackWindow` 要和这条边界对齐：窗口里的旧版本如果早于最近一次收缩，快速回滚会跳过所有检查直接退到一个读不懂当前数据的版本。
- **新旧版本要能同时运行**。Argo Rollouts 的最佳实践建议在采用之前先和开发者确认应用能多版本并存[[23]](https://argo-rollouts.readthedocs.io/en/stable/best-practices/)。数据库 schema 变更是最常见的场景，见 [DATA-11](https://zyaochen.github.io/sre-data/11-sharding-online-ddl/) 和 SRE-09 第 6 章的加列、切写、删列表。

## 第 5 章 · 典型故障与公开事故：回滚撞上新配置、回滚唤醒旧代码与小流量误判

前两起是公开事故，复盘里都没有出现金丝雀控制器这个词，但回滚本身的风险写得很清楚；后两起是按第 2、4 章的机制构造的示意场景。CTL-09 第 5.1 节的 Spotify 2026-09-29 事故与发布系统和 Argo Rollouts 有关，本篇不再重复。

### 5.1 【公开事故】Stripe 2019-07-10：回到已知稳定版本，和新配置撞在一起

Stripe 的复盘交代了两次降级[[8]](https://stripe.com/rcas/2019-07-10)。三个月前，他们把数据库升级到一个新的小版本，升级经过质量保证环境的测试，并从不太关键的集群开始分阶段上到越来越关键的集群；新版本在生产中正常运行了三个月，包括多次成功的故障切换。但它在故障切换系统里引入了一个缺陷，只有在多个节点卡住的情况下才会表现出来。事故前四天，两个节点停止上报复制延迟，主动健康检查却仍然显示健康。

UTC 16:35，一个集群的主节点故障，分片选不出新的主，无法写入；写这个分片的应用超时，耗尽了 API 的计算资源。团队一分钟内收到告警、两分钟内开始响应，16:50 确定选主失败，17:00 重启集群全部节点后选主成功，17:02 API 恢复，第一次降级持续 27 分钟[[8]](https://stripe.com/rcas/2019-07-10)。

事后调查找到了新版本选举协议里可能的代码路径，团队决定把受影响集群的全部分片回退到之前已知稳定的版本，20:42 回滚，4 分钟内部署完成，集群在 21:14 之前一直健康。21:14 告警再次触发，包括第一次出事的那个分片在内，多个分片不可用。团队起初认为是同样的问题在多个分片上复发，按第一次成功的预案处理；实际原因是回滚后的版本和新近对生产分片做的一项配置变更相互作用，造成所有受影响分片的 CPU 资源耗尽。21:26 找到原因，执行配置变更时又被 CPU 争用拖慢，22:34 新配置上线并重启节点，22:47 完全恢复[[8]](https://stripe.com/rcas/2019-07-10)。第二次降级持续 93 分钟，比第一次长 66 分钟，从 21:26 找到原因到 22:34 配置上线用了 68 分钟。

![Stripe 2019：回滚引发的第二次降级比第一次长 66 分钟](assets/14-progressive-delivery-controllers/fig-09.svg)

对照本篇的机制：

- **分阶段发布放过了它**：缺陷只在特定状态下触发，三个月的生产运行和多次切主都没有暴露。这是第 2.4 节里与样本量无关的漏报：三个月的生产运行都没碰上触发状态，加长金丝雀判定窗口也很难看到。
- **回滚目标的稳定只对旧环境成立**：复盘称那项配置变更是新近引入的。据此推断，回滚目标此前没有在这项配置下运行过；回滚把代码退回去，配置留在新值，组合出一个没有验证过的版本。
- **症状相同、原因不同**：第二次降级的症状和第一次一样，团队按第一次的预案处理。复盘没有说明这一步耽误了多少时间，本文不做推断。

Stripe 列出的整改包括：节点停止上报复制延迟时告警；对特定集群的失败操作加熔断、限制客户端反复重试的资源消耗；以及为事件响应期间的快速配置变更增加流程和工具，提高安全性[[8]](https://stripe.com/rcas/2019-07-10)。最后一项针对的是事件响应中的快速配置变更，第二次降级正是靠这样一次配置变更才止住的。

### 5.2 【公开事故】Knight Capital 2012-08-01：回滚新代码，让旧代码在全部 8 台服务器上运行

美国证券交易委员会（SEC）的行政处罚令记录了经过，Knight 的完整故事和事后的治理分析见 SRE-RunBook 的 [SRE-01](https://zyaochen.github.io/sre-runbook/01-history/) 第 10.1 节，这里只读与回滚有关的部分。Knight 为参加纽交所的零售流动性计划（RLP）开发了新代码，部署在订单路由系统 SMARS 上。新代码要替换一段多年前已停用的 Power Peg 功能，这段旧代码仍然留在服务器上且可以被调用；新代码复用了以前用来激活 Power Peg 的一个标志位，Knight 的本意是删掉旧代码，让这个标志位置为 yes 时启用新功能[[33]](https://www.sec.gov/files/litigation/admin/2013/34-70694.pdf)。

从 2012 年 7 月 27 日起，Knight 分几天、每天在有限几台服务器上部署，把新代码装到 8 台 SMARS 服务器上，一名技术人员漏掉了其中一台，没有第二个人复核。8 月 1 日开盘后，7 台服务器正确处理了带新标志位的订单，第 8 台把它们交给了仍然存在的 Power Peg 旧代码，在约 45 分钟里不断发出子订单，最终亏损 4.6 亿美元，成交规模见 SRE-01[[33]](https://www.sec.gov/files/litigation/admin/2013/34-70694.pdf)。

与本篇直接相关的是排障过程中的一次回滚。处罚令写道：在尝试解决问题的过程中，Knight 从 7 台正确部署了新代码的服务器上卸载了新代码，这一动作让问题更严重，更多进来的父订单在这些服务器上激活了 Power Peg 代码，和第 8 台已经发生的情况一样[[33]](https://www.sec.gov/files/litigation/admin/2013/34-70694.pdf)。

对照本篇的机制：

- **回滚扩大了爆炸半径**：回滚前出问题的是 8 台里的 1 台，占 12.5%；回滚后 8 台全部走上旧代码路径，100%。回滚的假设是旧版本安全，但旧版本是在旧的标志位语义下安全的。
- **配置与代码错配**：标志位是一种配置，它的含义随新代码改变，订单流里已经带着新含义的标志位。代码回滚、标志位的新含义留在线上，这是第 4.3 节代码回滚、配置留在新值的形态。复用旧标志位相当于跳过了先扩后缩的扩展阶段：新旧含义没有并存期。
- **部署状态不可观测**：没有人知道第 8 台没有更新。发布控制器的基本功能之一是确认每个副本运行的是哪个版本，第 6 章第 1 条检查就是它。

### 5.3 【示意】低流量服务：好版本被反复回滚，回归版本却上了线

以下为按机制构造的示意场景，数字为算例。

一个内部管理后台的接口总流量白天约 50 req/s，夜间约 20 req/s，平时错误率约 0.5%，主要来自客户端参数错误返回的 5xx。团队用 Flagger 的内置成功率检查，阈值 99%，间隔 1 分钟，权重从 10% 起每步加 10% 到 50%，threshold 没有设置。

夜间发布时，一个没有问题的版本被回滚。按第 2.4 节的算例，20 req/s 下这个配置误杀好版本的概率是 39.9%。值班人员在 Canary 事件里看到 `advancement success rate ... < 99%` 的记录，随后是 `Rolling back ... failed checks threshold reached 1`[[13]](https://github.com/fluxcd/flagger/blob/v1.45.0/pkg/controller/scheduler.go)，第二天白天重发，顺利通过。几次之后，团队把 threshold 提到 10，误杀基本消失。

两周后，一个版本把某个依赖的超时从 2 秒改成 500 毫秒，错误率升到 0.9%。在 50 req/s、threshold 3 的配置下，它被拦下的概率是 33.1%；threshold 10 时只有 0.13%，它通过了全部检查，被提升为 primary。0.9% 低于 1% 的阈值，提升以后也没有触发任何发布判据，直到两天后有人从错误预算的消耗速度上发现异常。

对照本篇的机制：threshold 调高解决了误报，同时放大了漏报和暴露量；绝对阈值对低于阈值的回归天然看不见。改法有三条：判据改成与同时运行的基线比较（第 2.3 节）；低流量时段不发布，或把每一步拉长到每个窗口都有足够样本（第 6 章第 6 条）；不把客户端参数错误混进服务端成功率。

### 5.4 【示意】共享 ConfigMap：代码回滚了，配置没有

以下为按机制构造的示意场景，数字为算例。

一个服务用 Argo Rollouts 发布，ConfigMap 名字固定，内容由另一条流水线直接更新。v2 把限流配置从「每用户每秒 100 次」改成按令牌桶的两个字段，开发者先改了 ConfigMap，再发 v2 的金丝雀。v1 进程只在启动时读配置，已经运行的 v1 Pod 不受影响，v2 在 10% 权重上表现正常。

第二步 30% 权重时，分析发现 v2 的 p99 时延超标，发布中止。这是 10 个副本的基础金丝雀，中止是一次滚回稳定版本的滚动更新（第 1.4 节），此前缩掉的 3 个 v1 Pod 被重新拉起；它们启动时读到的是新的 ConfigMap，找不到旧字段，按代码里的默认值把限流退化成每用户每秒 10 次。回滚完成后，接到这 3 个 Pod 的用户开始大量收到 429。

对照本篇的机制：配置和代码没有成对发布，回滚只回了代码（第 4.3 节）；稳定版本缩容后再扩回，让所谓的旧版本实际上是旧代码加新配置、从未运行过的组合（第 3.2 节、第 1.4 节）。改法是把 ConfigMap 名字带上内容哈希、发布成功后再删除旧对象[[23]](https://argo-rollouts.readthedocs.io/en/stable/best-practices/)，并让 v2 的配置以新增字段的方式进入，旧字段保留到收缩阶段（第 4.4 节）。

## 第 6 章 · Runbook：发布卡住、误回滚与回滚后仍故障

以下阈值是起点建议，按服务的基线调整。命令以 Argo Rollouts 的 kubectl 插件和 Flagger 的 Canary 资源为例，`<ns>`、`<name>` 换成实际值。

- [ ] **1. 确认每个副本跑的是哪个版本**：`kubectl argo rollouts get rollout <name> -n <ns>` 看各 Revision 下的 ReplicaSet 与 Pod；Flagger 看 `kubectl -n <ns> get deploy <name> <name>-primary -o wide` 的镜像列。版本分布和控制器声称的权重不一致，先停发布再排查。
- [ ] **2. 读中止原因**：`kubectl -n <ns> get analysisrun` 找到最近一个 Failed 或 Error 的 AnalysisRun，`kubectl -n <ns> describe analysisrun <run>` 看每次测量的值和阶段；Flagger 用 `kubectl -n <ns> describe canary <name>` 看事件。Error 占多数说明是传感器故障，按第 3 条处理；Failed 占多数再看指标本身。
- [ ] **3. 区分监控故障和版本问题**：事件里出现 `Prometheus query failed` 或 AnalysisRun 的 Error 连续 5 次以上，先在 Prometheus 上直接执行同一条查询。查询本身失败时，同一时段其他服务的发布也会中止，这时暂停所有发布，修复监控后用 `kubectl argo rollouts retry rollout <name>` 重试，不要放宽判据。
- [ ] **4. 检查查询口径**：查询里没有区分版本的标签（Pod 模板哈希、primary 与 canary 的工作负载名）时，按第 2.3 节的公式算稀释：权重 20%、阈值 95% 时金丝雀要错 24.6% 才触发。口径覆盖新旧两个版本时，按只看金丝雀重写查询。
- [ ] **5. 检查无数据的处理**：`successCondition` 里出现 `isNaN(result) ||` 或 `len(result) == 0 ||` 时，确认金丝雀在每个测量窗口都收到了请求；Flagger 事件里出现 `no values found ... not receiving traffic`，检查路由规则是否真的把流量发给了金丝雀。
- [ ] **6. 估每个窗口的样本数**：`python3 -c 'w=0.05; R=50; T=60; print(w*R*T)'`，输出就是一次判定的请求数 `n`。`n × 基线错误率` 小于 5 时，单次检查的结果主要由噪声决定：拉长窗口、提高第一步权重或改用对照比较，不要只靠调高 threshold。
- [ ] **7. 核对实际权重**：基础金丝雀按第 3.1 节换算 Pod 占比：副本数少于 10 时金丝雀最少 1 个 Pod（`maxSurge` 25% 时占比为 1/(副本数+1)），`setWeight` 低于这个下限的部分不起作用，4 个副本时下限是 20%，9 个副本时是 10%；网格路由下用 `kubectl -n <ns> get virtualservice <vs> -o yaml`（或对应 Ingress、HTTPRoute 资源）看实际下发的权重。gRPC 和 HTTP/2 服务另查金丝雀 Pod 上的活跃连接数。
- [ ] **8. 中止后确认期望状态**：Argo Rollouts 中止后 `spec.template` 仍是新版本[[18]](https://argo-rollouts.readthedocs.io/en/stable/generated/kubectl-argo-rollouts/kubectl-argo-rollouts_abort/)。若决定放弃这个版本，把 Git 里的镜像和配置改回旧值，或执行 `kubectl argo rollouts undo <name> -n <ns>`；没改回之前，任何恢复操作都会再次尝试新版本。
- [ ] **9. 回滚前查迁移边界**：列出当前版本以来执行过的数据迁移，有删表、删列、改类型或改序列化格式的，回滚目标不能早于这次迁移；检查 `rollbackWindow.revisions` 里最老的版本是否越过了它。
- [ ] **10. 回滚前查配置**：比较回滚目标发布时和当前的 ConfigMap、Secret、功能开关和外部配置中心的差异；有变化时，回滚代码前先确认旧代码对新配置的行为，或把配置一起回退。Flagger 下检查 ConfigMap 上有没有 `flagger.app/config-tracking: disabled` 注解。
- [ ] **11. 回滚后按新故障对待**：回滚完成 10 分钟后错误率仍高于基线 2 倍，或症状与回滚前不同，不要套用前一次的处置，重新判断是否为第 4 章的回滚风险（格式、配置、依赖版本）。
- [ ] **12. 复盘记录回路参数**：记录第一步权重、判定间隔、失败上限、查询窗口、每窗口样本数、权重归零用时和坏响应数；行动项至少一条落在判据（口径、对照、样本），一条落在回滚路径（升降级测试、迁移边界、配置成对发布）。

## 延伸阅读

- 📎 [CTL-01｜控制论底座｜反馈回路解剖：传感、控制器与执行器，时延、增益、死区与迟滞](./01-feedback-loop-anatomy.md)：回路要素的拆法。
- 📎 [CTL-09｜伸缩与编排｜自动扩缩控制环：HPA 算法与稳定窗口、KEDA 事件驱动、节点扩缩时延与冷启动](./09-autoscaling-loops.md)：Spotify 2026-09-29 发布系统覆写副本数的完整案例。
- 📎 [CTL-12｜伸缩与编排｜协调循环与自动化爆炸半径：选主、reconcile 风暴、级联驱逐与速率护栏](./12-reconcile-automation-blast-radius.md)：自动化动作的速率护栏。
- 📎 [CTL-13｜变更控制｜配置秒级推送与毒丸防护：分阶段推送、配置校验、最后已知良好版本与全局开关](./13-config-push-poison-pill.md)：配置推送与最后已知良好版本。
- 📎 [CTL-15｜变更控制｜金丝雀的统计判定：样本量与功效、SPRT 与 mSPRT 序贯检验、多重比较与偷看问题](./15-canary-sequential-testing.md)：第 2.4 节样本量问题的统计学展开。
- 📎 [CTL-16｜变更控制｜功能开关与熔断开关：评估一致性、开关依赖、过期开关清理与开关系统自身故障](./16-feature-flags-kill-switch.md)：部署与启用分开、开关复用的风险。
- 📎 [SRE-09｜地基｜变更是头号故障源：发布、灰度、回滚与冻结](https://zyaochen.github.io/sre-runbook/09-change-management/)：灰度与回滚的原则和两阶段部署示例。
- 📎 [SRE-01｜地基｜SRE 是怎么来的：运维、DevOps 到 SRE 的分工演进](https://zyaochen.github.io/sre-runbook/01-history/)：Knight Capital 2012 的完整经过。
- 📎 [OBS-16｜持续剖析与关联｜变更感知与自动定界工程：发布/配置/开关事件接入、对照窗口统计检验与依赖拓扑上游根因收敛](https://zyaochen.github.io/sre-observability/16-change-aware-triage/)：发布事件接入与对照窗口检验。
- 📎 [NET-16｜云原生｜南北网关与东西网格：Gateway API、Envoy、Sidecar 与 Ambient Mesh](https://zyaochen.github.io/sre-network/16-gateway-service-mesh/)：按权重切流的数据面实现。
- 📎 [DATA-11｜数据库与多活｜水平分片与无锁变更：一致性哈希与双写迁移、gh-ost 在线 DDL 与元数据锁（MDL）阻塞链](https://zyaochen.github.io/sre-data/11-sharding-online-ddl/)：schema 变更的先扩后缩。

## 参考文献

[1] Flux Project. Flagger: Deployment Strategies (docs, 2026) [https://docs.flagger.app/usage/deployment-strategies](https://docs.flagger.app/usage/deployment-strategies)

[2] Argo Project. Argo Rollouts: Analysis & Progressive Delivery (stable docs, 2026) [https://argo-rollouts.readthedocs.io/en/stable/features/analysis/](https://argo-rollouts.readthedocs.io/en/stable/features/analysis/)

[3] Argo Project. argo-rollouts v1.10.2 source: analysis/analysis.go (2026) [https://github.com/argoproj/argo-rollouts/blob/v1.10.2/analysis/analysis.go](https://github.com/argoproj/argo-rollouts/blob/v1.10.2/analysis/analysis.go)

[4] Google. The Site Reliability Workbook, Chapter 16: Canarying Releases (online edition, 2018) [https://sre.google/workbook/canarying-releases/](https://sre.google/workbook/canarying-releases/)

[5] Flux Project. flagger v1.45.0 source: pkg/apis/flagger/v1beta1/canary.go (2026) [https://github.com/fluxcd/flagger/blob/v1.45.0/pkg/apis/flagger/v1beta1/canary.go](https://github.com/fluxcd/flagger/blob/v1.45.0/pkg/apis/flagger/v1beta1/canary.go)

[6] Sandeep Pokkunuri. Ensuring rollback safety during deployments. Amazon Builders' Library (2019) [https://aws.amazon.com/builders-library/ensuring-rollback-safety-during-deployments/](https://aws.amazon.com/builders-library/ensuring-rollback-safety-during-deployments/)

[7] GitLab. Release docs runbook: Rollback a Deployment (2026) [https://gitlab.com/gitlab-org/release/docs/-/blob/master/runbooks/rollback-a-deployment.md](https://gitlab.com/gitlab-org/release/docs/-/blob/master/runbooks/rollback-a-deployment.md)

[8] David Singleton (Stripe). Root cause analysis: significantly elevated error rates on 2019-07-10 (2019) [https://stripe.com/rcas/2019-07-10](https://stripe.com/rcas/2019-07-10)

[9] Argo Project. Argo Rollouts: Canary Deployment Strategy (stable docs, 2026) [https://argo-rollouts.readthedocs.io/en/stable/features/canary/](https://argo-rollouts.readthedocs.io/en/stable/features/canary/)

[10] Argo Project. argo-rollouts v1.10.2 source: utils/defaults/defaults.go (2026) [https://github.com/argoproj/argo-rollouts/blob/v1.10.2/utils/defaults/defaults.go](https://github.com/argoproj/argo-rollouts/blob/v1.10.2/utils/defaults/defaults.go)

[11] Argo Project. argo-rollouts v1.10.2 source: rollout/analysis.go (2026) [https://github.com/argoproj/argo-rollouts/blob/v1.10.2/rollout/analysis.go](https://github.com/argoproj/argo-rollouts/blob/v1.10.2/rollout/analysis.go)

[12] Flux Project. Flagger: How it works (docs, 2026) [https://docs.flagger.app/usage/how-it-works](https://docs.flagger.app/usage/how-it-works)

[13] Flux Project. flagger v1.45.0 source: pkg/controller/scheduler.go (2026) [https://github.com/fluxcd/flagger/blob/v1.45.0/pkg/controller/scheduler.go](https://github.com/fluxcd/flagger/blob/v1.45.0/pkg/controller/scheduler.go)

[14] Flux Project. Flagger: Frequently asked questions (docs, 2026) [https://docs.flagger.app/faq](https://docs.flagger.app/faq)

[15] Flux Project. flagger v1.45.0 source: pkg/controller/scheduler_metrics.go (2026) [https://github.com/fluxcd/flagger/blob/v1.45.0/pkg/controller/scheduler_metrics.go](https://github.com/fluxcd/flagger/blob/v1.45.0/pkg/controller/scheduler_metrics.go)

[16] Argo Project. Argo Rollouts: Traffic Management (stable docs, 2026) [https://argo-rollouts.readthedocs.io/en/stable/features/traffic-management/](https://argo-rollouts.readthedocs.io/en/stable/features/traffic-management/)

[17] Argo Project. Argo Rollouts: Scaledown New Replicaset on Aborted Rollout (stable docs, 2026) [https://argo-rollouts.readthedocs.io/en/stable/features/scaledown-aborted-rs/](https://argo-rollouts.readthedocs.io/en/stable/features/scaledown-aborted-rs/)

[18] Argo Project. kubectl argo rollouts abort (stable docs, 2026) [https://argo-rollouts.readthedocs.io/en/stable/generated/kubectl-argo-rollouts/kubectl-argo-rollouts_abort/](https://argo-rollouts.readthedocs.io/en/stable/generated/kubectl-argo-rollouts/kubectl-argo-rollouts_abort/)

[19] Argo Project. Argo Rollouts: FAQ (stable docs, 2026) [https://argo-rollouts.readthedocs.io/en/stable/FAQ/](https://argo-rollouts.readthedocs.io/en/stable/FAQ/)

[20] Spotify Engineering. September 29 Outage Incident Report: What we learnt (2026) [https://engineering.atspotify.com/2026/11/september-29-outage-incident-report-what-we-learnt](https://engineering.atspotify.com/2026/11/september-29-outage-incident-report-what-we-learnt)

[21] Prometheus Authors. Query functions (docs, 2026) [https://prometheus.io/docs/prometheus/latest/querying/functions/](https://prometheus.io/docs/prometheus/latest/querying/functions/)

[22] Clare Liguori. Automating safe, hands-off deployments. Amazon Builders' Library (2020) [https://aws.amazon.com/builders-library/automating-safe-hands-off-deployments/](https://aws.amazon.com/builders-library/automating-safe-hands-off-deployments/)

[23] Argo Project. Argo Rollouts: Best Practices (stable docs, 2026) [https://argo-rollouts.readthedocs.io/en/stable/best-practices/](https://argo-rollouts.readthedocs.io/en/stable/best-practices/)

[24] Flux Project. Flagger: Metrics Analysis (docs, 2026) [https://docs.flagger.app/usage/metrics](https://docs.flagger.app/usage/metrics)

[25] Spinnaker Project. How canary judgment works (docs, 2026) [https://spinnaker.io/docs/guides/user/canary/judge/](https://spinnaker.io/docs/guides/user/canary/judge/)

[26] Spinnaker Project. Best practices for configuring canary (docs, 2026) [https://spinnaker.io/docs/guides/user/canary/best-practices/](https://spinnaker.io/docs/guides/user/canary/best-practices/)

[27] Google Cloud. Service Health incident report: Multiple GCP products are experiencing Service issues, 2025-06-12 (2025) [https://status.cloud.google.com/incidents/ow5i3PPK96RduMcb1SsW](https://status.cloud.google.com/incidents/ow5i3PPK96RduMcb1SsW)

[28] Cloudflare. Cloudflare outage on June 21, 2022 (2022) [https://blog.cloudflare.com/cloudflare-outage-on-june-21-2022/](https://blog.cloudflare.com/cloudflare-outage-on-june-21-2022/)

[29] Argo Project. argo-rollouts v1.10.2 source: utils/replicaset/canary.go (2026) [https://github.com/argoproj/argo-rollouts/blob/v1.10.2/utils/replicaset/canary.go](https://github.com/argoproj/argo-rollouts/blob/v1.10.2/utils/replicaset/canary.go)

[30] William Morgan. gRPC Load Balancing on Kubernetes without Tears. Kubernetes Blog (2018) [https://kubernetes.io/blog/2018/11/07/grpc-load-balancing-on-kubernetes-without-tears/](https://kubernetes.io/blog/2018/11/07/grpc-load-balancing-on-kubernetes-without-tears/)

[31] Argo Project. Argo Rollouts: Rollback Windows (stable docs, 2026) [https://argo-rollouts.readthedocs.io/en/stable/features/rollback/](https://argo-rollouts.readthedocs.io/en/stable/features/rollback/)

[32] Flux Project. Flagger: Webhooks (docs, 2026) [https://docs.flagger.app/usage/webhooks](https://docs.flagger.app/usage/webhooks)

[33] U.S. Securities and Exchange Commission. In the Matter of Knight Capital Americas LLC, Release No. 34-70694 (2013) [https://www.sec.gov/files/litigation/admin/2013/34-70694.pdf](https://www.sec.gov/files/litigation/admin/2013/34-70694.pdf)

[34] Danilo Sato. ParallelChange. martinfowler.com (2014) [https://martinfowler.com/bliki/ParallelChange.html](https://martinfowler.com/bliki/ParallelChange.html)

---

上一篇：[CTL-13｜变更控制｜配置秒级推送与毒丸防护：分阶段推送、配置校验、最后已知良好版本与全局开关](./13-config-push-poison-pill.md) · [目录](./README.md) · 下一篇：[CTL-15｜变更控制｜金丝雀的统计判定：样本量与功效、SPRT 与 mSPRT 序贯检验、多重比较与偷看问题](./15-canary-sequential-testing.md)
