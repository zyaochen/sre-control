# CTL-13｜变更控制｜配置秒级推送与毒丸防护：分阶段推送、配置校验、最后已知良好版本与全局开关

> **一句话**：配置推送是一个控制器：分发系统是执行器，数据面的健康信号是传感器，推送编排按阶段决定继续、停止还是回退。配置几秒传遍全网、发现问题却要几分钟时，这个控制器等于开环，一份格式合法却让数据面崩溃的配置（本篇称为毒丸）会在第一个告警响起前到达每一台机器。防护分四层：提交前做格式与语义校验，在真实数据面的一小部分上预加载，数据面拒收坏配置并停在最后已知良好版本（LKG），再加一个不依赖故障路径的全局开关。
>
> 🎯 **这篇文档解决什么问题**：线上有四个反直觉现象。一个新功能的二进制按区域走完了分阶段发布，两周后一条策略数据几秒内复制到全球，同一个二进制在所有区域一起崩溃；金丝雀正确判定新配置不安全，推送仍然一个站点接一个站点地推完了；5xx 每隔几分钟好一阵、坏一阵，值班人员先怀疑是攻击；为关掉一个内部测试工具按下的熔断开关本身是一次秒级配置推送，按下它带来了一次 25 分钟的故障。
>
> 使用方式：第 1 章把配置推送拆成回路，比较传播时延和检测时延；第 2 章算阶段计划、烘焙时间与金丝雀规模；第 3 章讲格式校验、语义校验和真实数据面预加载各挡住哪类错误；第 4 章讲数据面的最后已知良好版本、放行与拒绝的取舍、全局开关和恢复放量；第 5 章读四起公开事故。值班排障可直接翻到第 6 章。文中公开资料核对于 2026 年 12 月。

## 导读 · 先给结论

- **配置推送是第二大故障触发**：Google 对 2010–2017 年数千份复盘的统计里，配置推送占故障触发的 31%，仅次于二进制推送的 37%[[1]](https://sre.google/workbook/postmortem-analysis/)。Facebook 人工分析三个月的高影响事故，16% 与配置管理有关[[2]](https://sigops.org/s/conferences/sosp/2015/current/2015-Monterey/printable/008-tang.pdf)。
- **传播比发现快近两个数量级**：Cloudflare 的 Quicksilver 把一次变更推到全球每台机器的 p99 是 2.29 s，2019-07-02 那条 WAF 规则推出 3 分钟后才响第一个告警，发现比传播慢 78.6 倍[[3]](https://blog.cloudflare.com/details-of-the-cloudflare-outage-on-july-2-2019/)。阶段计划的烘焙时间短于检测时延就会失效：本文示意算例里，检测要 15 分钟时，每 2 分钟翻倍一次的计划已推到 100%，每 10 分钟翻倍一次的计划停在 2%。
- **金丝雀的规模决定它能看见什么**：毒丸只在 1% 的实例上触发时，20 台金丝雀里至少一台触发的概率是 18.2%，要 299 台才有 95%。Facebook 的自动金丝雀先上 20 台，再上一个几千台的集群，后一阶段是为了抓小规模测不出的负载问题加的[[2]](https://sigops.org/s/conferences/sosp/2015/current/2015-Monterey/printable/008-tang.pdf)。
- **合法配置暴露代码缺陷，格式校验拦不住，要靠与数据面同一份契约的校验和真实数据面预加载**：Facebook 统计的配置相关事故里，这一类占 22%[[2]](https://sigops.org/s/conferences/sosp/2015/current/2015-Monterey/printable/008-tang.pdf)。CrowdStrike 的内容校验器按 21 个输入字段检查新内容，传感器代码只提供 20 个，通过校验的文件让 Windows 主机越界读取后崩溃[[4]](https://www.crowdstrike.com/wp-content/uploads/2024/08/Channel-File-291-Incident-Root-Cause-Analysis-08.06.2024.pdf)。
- **退路要放在数据面本地，开关要绕开故障路径**：Envoy 拒收一次配置更新时在 NACK 里带上自己仍在使用的旧版本，文件订阅的文档写明上一份有效配置继续生效[[5]](https://www.envoyproxy.io/docs/envoy/latest/api-docs/xds_protocol)；Cloudflare 2025-11-18 的代理遇到超出上限的特征文件直接 panic[[6]](https://blog.cloudflare.com/18-november-2025-outage/)，整改后先用旧配置，旧配置也没有时放行流量[[7]](https://blog.cloudflare.com/code-orange-fail-small-complete/)。2019 年 Cloudflare 从提议使用全局开关到真正执行用了 5 分钟，因为登录内部控制台的认证服务也在故障里[[3]](https://blog.cloudflare.com/details-of-the-cloudflare-outage-on-july-2-2019/)。

本篇在全书四个维度里的位置：执行与爆炸半径是主线，推送批次、每批暴露比例和推到全量的时间都是执行器参数；信号与时延决定烘焙时间的下限，传播时延与检测时延的比值说明控制器是开环还是闭环；护栏与回退对应最后已知良好版本、放行或拒绝的默认行为和全局开关；增益与稳定出现在两处，一是生成器周期性地交替推出好坏两版文件让错误率来回摆动，二是回退以后大批任务同时重启形成的惊群。回路要素见 [CTL-01](./01-feedback-loop-anatomy.md)，自动化执行动作的范围护栏见 [CTL-12](./12-reconcile-automation-blast-radius.md)，二进制的渐进发布控制器见 [CTL-14](./14-progressive-delivery-controllers.md)，金丝雀的统计判定见 [CTL-15](./15-canary-sequential-testing.md)，开关系统本身的设计见 [CTL-16](./16-feature-flags-kill-switch.md)。WAF 规则的灰度与熔断在 [SEC-17](https://zyaochen.github.io/sre-security/17-waf-bot-edge-guardrails/)，网络变更护栏在 [NET-13](https://zyaochen.github.io/sre-network/13-edge-ddos-outages/)，本篇只讲推送控制器。

![配置推送是一条回路，判定要回到推送器](assets/13-config-push-poison-pill/fig-01.svg)

| 章节 | 回答的线上问题 | 核心机制 | 首选工具 |
|---|---|---|---|
| 第 1 章 · 配置推送是一个控制器 | 为什么配置比代码更容易一次打穿全网 | 传播时延与检测时延之比、开环与闭环 | 分发系统的传播时延、首个告警时间 |
| 第 2 章 · 分阶段推送的算术 | 每批推多少、等多久、金丝雀要多大 | 线性与指数计划、烘焙时间、覆盖概率 | 部署策略配置、`calc/13.py` |
| 第 3 章 · 校验 | 哪一层能挡住哪一类坏配置 | 格式与语义校验、契约一致、真实数据面预加载 | schema、差异检查、`envoy --mode validate` |
| 第 4 章 · 数据面的退路 | 坏配置到了以后数据面停在哪里，谁来止血 | 拒收与 LKG、fail-open 与 fail-closed、全局开关、重启抖动 | xDS 拒收计数、本地缓存、开关演练 |
| 第 5 章 · 公开事故 | 真实事故里回路断在哪一段 | 判定不回传、生成器周期推送、数据全局复制、契约不一致 | 官方复盘原文 |
| 第 6 章 · Runbook | 值班时怎么判断、怎么止血 | 12 条检查项 | 命令与阈值 |

## 第 1 章 · 配置推送是一个控制器：传播快过检测时，它等于开环

配置系统最受欢迎的特性是快，这个特性也让它成为全网动作范围最大的执行器。这一章先把推送拆成回路要素，再用两个时延的比值判断回路是否闭合。

### 1.1 回路要素：执行器是分发系统，传感器是数据面健康

按 [CTL-01](./01-feedback-loop-anatomy.md) 的回路要素拆一次配置推送：

| 回路要素 | 在配置推送里是什么 | 关键参数 |
|---|---|---|
| 被控对象 | 读取配置的数据面：代理、传感器、服务实例 | 实例数、读取配置的代码路径 |
| 执行器 | 分发系统：把新版本送到每个实例 | 传播时延 $`T_{\text{prop}}`$ |
| 控制器 | 推送编排：阶段计划、烘焙时间、通过判据 | 每批比例 $`f_k`$、烘焙时间 $`b`$ |
| 传感器 | 数据面健康：崩溃数、5xx、拒收计数、合成测试 | 检测时延 $`T_{\text{det}}`$ |
| 扰动 | 新配置本身，人工提交或生成器产出 | 触发比例 $`q`$ |

执行器一侧，两个公开描述过的分发系统都以秒计。Facebook 的 Configerator 以 git 仓库为准，Git Tailer 把变更写进 Zeus（ZooKeeper 的分支），再经过 leader、observer、proxy 三级扇出树推到每台服务器；提交约 5 s、Git Tailer 取变更约 5 s、Zeus 推到分布在多个大洲的几十万台服务器约 4.5 s，生产中测得的基线端到端时延约 14.5 s[[2]](https://sigops.org/s/conferences/sosp/2015/current/2015-Monterey/printable/008-tang.pdf)。Cloudflare 的 Quicksilver 是自研的键值存储，2019 年时复制到 180 多个城市，平均每秒分发约 350 次变更，一次变更到达全球每台机器的 p99 是 2.29 s；客户在控制台改设置、WAF 规则更新、Workers 代码分发都走它[[3]](https://blog.cloudflare.com/details-of-the-cloudflare-outage-on-july-2-2019/)。到 2025 年，Cloudflare 的描述是新建一条 DNS 记录或安全规则，几秒内到达网络上 90% 的服务器[[9]](https://blog.cloudflare.com/fail-small-resilience-plan/)。

传感器一侧要慢得多。崩溃要先被计数、聚合、越过阈值，告警才响；值班人员还要判断是哪一次变更。Configerator 的自动金丝雀测一次新配置约需 10 分钟，论文的解释是需要这么长时间才能可靠判断应用在新配置下是否健康[[2]](https://sigops.org/s/conferences/sosp/2015/current/2015-Monterey/printable/008-tang.pdf)。

### 1.2 两个时延之比：回路是开是闭

把检测时延 $`T_{\text{det}}`$ 定义为从第一批实例拿到新配置，到第一个可行动的信号出现之间的时间。告警响起时已经拿到新配置的实例比例，叫告警时暴露比例，记为 $`E`$。若整个推送在一次 $`T_{\text{prop}}`$ 内完成，且 $`T_{\text{prop}} \ll T_{\text{det}}`$，就有 $`E = 100\%`$：控制器在看到任何信号之前已经把动作做完了，回路在这次推送里是开环的。

Cloudflare 2019-07-02 的数字是这种情况。13:42 规则自动部署，3 分钟后（13:45）发出第一个寻呼，来自一个从外部检查 WAF 功能的合成测试[[3]](https://blog.cloudflare.com/details-of-the-cloudflare-outage-on-july-2-2019/)。检测 180 s、传播 p99 2.29 s，检测比传播慢 78.6 倍。2025-12-05 的时间线也一样：08:47 变更部署并开始传播，08:48 完全传播，08:50 自动告警宣布事故[[8]](https://blog.cloudflare.com/5-december-2025-outage/)。时间线按分钟记录，这里把完全传播记作约 1 分钟（60 s）。

Configerator 的设计把慢的那一步放在快的那一步前面：金丝雀约 600 s，通过以后才提交、分发，提交到服务器 14.5 s，两者相差 41.4 倍。论文直接写道，正因为自动金丝雀本来就要约 10 分钟，传播时延对 Configerator 不那么要紧[[2]](https://sigops.org/s/conferences/sosp/2015/current/2015-Monterey/printable/008-tang.pdf)。

![配置传播以秒计，发现问题以分钟计](assets/13-config-push-poison-pill/fig-02.svg)

由此得到本篇的第一个设计约束：分阶段推送里每一步的等待时间要长于这一步的检测时延，否则控制器的每一次推进都是在看到信号之前做出的。Google SRE Workbook 对安全的配置变更列了三个性质：能逐步部署、避免全有或全无；出问题能回滚；变更导致运维失去控制时能自动回滚，至少能停止推进[[12]](https://sre.google/workbook/configuration-design/)。三个性质都以闭环为前提。

### 1.3 为什么配置走了快车道

代码发布普遍有分阶段流程，配置推送却常常直达全网，原因有四个。

第一是对抗速度。Cloudflare 2019 年的复盘写到，WAF 托管规则团队 60 天处理了 476 个变更请求，平均约 3 小时一个；规则变更的标准操作流程明确允许全局推送，软件发布则要先经过员工流量的 DOG 站点、免费用户流量的 PIG 站点、三个金丝雀站点，再到全球，整个过程可能要几小时到几天，而 WAF 按设计不走这个流程，因为要快速响应威胁[[3]](https://blog.cloudflare.com/details-of-the-cloudflare-outage-on-july-2-2019/)。Bot 管理的特征文件每隔几分钟刷新一次并发布到全网，Cloudflare 认为频繁快速发布它很关键，攻击者的手法变得很快[[6]](https://blog.cloudflare.com/18-november-2025-outage/)。

第二是习惯。配置被看成软件的参数值，改值可以立即生效，Cloudflare 把同样的能力交给了客户：客户改一个设置，几秒内全球生效[[9]](https://blog.cloudflare.com/fail-small-resilience-plan/)。

第三是数据由机器产生。Google Cloud 的配额策略元数据由于配额管理的全局性，几秒内复制到全球[[11]](https://status.cloud.google.com/incidents/ow5i3PPK96RduMcb1SsW)；Cloudflare 的特征文件由一条每 5 分钟运行一次的数据库查询生成[[6]](https://blog.cloudflare.com/18-november-2025-outage/)。这类配置没有提交、评审这一步，推送控制器之前只有生成器。

第四是量大。Facebook 2015 年时每天有数千次在线配置变更，2014 年做过在线配置变更的工程师比改过前端产品代码的工程师还多[[2]](https://sigops.org/s/conferences/sosp/2015/current/2015-Monterey/printable/008-tang.pdf)。

快车道的风险在 2025 年两起事故后被 Cloudflare 自己总结为：两次事故的共同点是能在几秒内把配置推到全网，这种近乎即时的部署在很多场景有用，但很少是必需的[[9]](https://blog.cloudflare.com/fail-small-resilience-plan/)。AWS 的做法是给配置和功能开关单独建流水线，并让它与应用代码流水线使用同样的安全部署技术，理由是一次错误的功能开关变更对生产的影响可以和一次错误的代码变更一样大[[13]](https://aws.amazon.com/builders-library/automating-safe-hands-off-deployments/)。保留快车道的办法是把它变成显式的例外：Cloudflare 2019 年整改时改为规则也分阶段发布，同时保留针对正在发生的攻击做紧急全局部署的能力[[3]](https://blog.cloudflare.com/details-of-the-cloudflare-outage-on-july-2-2019/)；AWS 也写到安全修复或大规模事件的缓解可能需要比流水线常规烘焙更快地交付[[13]](https://aws.amazon.com/builders-library/automating-safe-hands-off-deployments/)。

## 第 2 章 · 分阶段推送的算术：烘焙时间要长于检测时延

阶段计划有三个参数：每一批推多少，每一批之后等多久，第一批有多大。前两个决定告警响起时已经推到哪里，第三个决定金丝雀能不能看见毒丸。

### 2.1 线性与指数：两种增长方式

AWS AppConfig 的部署策略是一份公开的、参数化的阶段计划，适合用来做算例。它支持两种增长方式：线性按固定步长推进，文档示例是 10 小时、每步 20% 的部署，第 0 小时 0%，第 2 小时 20%，依此类推到第 10 小时 100%；指数按 $`G \cdot 2^N`$ 推进，步长 2% 时依次是 2%、4%、8%，直到全部目标。烘焙时间指推到 100% 以后继续监控 CloudWatch 告警的时间，期间告警触发就回滚[[14]](https://docs.aws.amazon.com/appconfig/latest/userguide/appconfig-creating-deployment-strategy.html)。

预置策略给了四组参数[[15]](https://docs.aws.amazon.com/appconfig/latest/userguide/appconfig-creating-deployment-strategy-predefined.html)：

| 预置策略 | 推进方式 | 部署时长 | 烘焙时间 | 文档定位 |
|---|---|---|---|---|
| `AppConfig.Linear20PercentEvery6Minutes` | 每 6 分钟 20% | 30 分钟 | 30 分钟 | 推荐用于生产 |
| `AppConfig.Canary10Percent20Minutes` | 指数，增长因子 10% | 20 分钟 | 10 分钟 | 推荐用于生产 |
| `AppConfig.AllAtOnce` | 一次推到全部目标 | 立即 | 10 分钟 | 快速 |
| `AppConfig.Linear50PercentEvery30Seconds` | 每 30 秒 50% | 1 分钟 | 1 分钟 | 仅测试或演示 |

第一组从开始到确认完成共 60 分钟，第二组共 30 分钟。AWS 文中描述的典型代码流水线更慢：每个生产波次先部署一台主机（one-box），之后至少等 1 小时，第一个区域波次后至少等 12 小时，其余区域波次各等 2 到 4 小时；默认烘焙时间偏保守，一次变更推到全部区域约需 4 到 5 个工作日。烘焙还要求等到足够的数据点，例如对 Create API 至少 100 次请求，确保新代码被充分执行过[[13]](https://aws.amazon.com/builders-library/automating-safe-hands-off-deployments/)。Facebook 的金丝雀按阶段写明目标服务器、健康指标和判定谓词，例如使用新配置的服务器的点击率不比仍用旧配置的服务器低超过 x%[[2]](https://sigops.org/s/conferences/sosp/2015/current/2015-Monterey/printable/008-tang.pdf)。

### 2.2 告警响起时推到了哪里

设推送从 $`t_0`$ 开始有实例拿到新配置，进度函数为 $`P(t)`$，检测时延为 $`T_{\text{det}}`$，则告警时暴露比例是：

$$E = P(t_0 + T_{\text{det}})$$

对带闸门的阶段计划，第 $`k`$ 批的比例为 $`f_k`$、每批烘焙 $`b`$ 分钟，告警响起时控制器已推进了 $`\lfloor T_{\text{det}}/b \rfloor`$ 次，$`E = f_{\lfloor T_{\text{det}}/b \rfloor}`$。$`b \ge T_{\text{det}}`$ 时 $`E = f_0`$，暴露面停在第一批；$`b`$ 远小于 $`T_{\text{det}}`$ 时，阶段计划和全局推送没有区别。

用四个计划算一遍。检测时延取 3 分钟（Cloudflare 2019 的首个告警）和 15 分钟（一个需要人工确认的告警，示意值）。线性计划按 AppConfig 文档口径，第 6 分钟才有第一批 20%；两个示意翻倍计划从 1% 起，依次是 1%、2%、4%、8%、16%、32%、64%、100%，共 8 批，区别只在每批等 2 分钟还是 10 分钟：

![烘焙短于检测时延，翻倍计划约等于全量推送](assets/13-config-push-poison-pill/fig-03.svg)

![检测要 15 分钟时，只有烘焙够长的计划停在 2%](assets/13-config-push-poison-pill/fig-04.svg)

折线图的横轴从推送开始计时，线性计划第 6 分钟才有第一批，检测时延 15 分钟对应图上约第 21 分钟，进度 60%。每 2 分钟翻倍的计划看起来有 8 个阶段，推到全量只要 14 分钟；检测要 15 分钟时它已经推完，暴露比例 100%，和全局秒推一样。线性计划在检测 3 分钟时暴露 20%，15 分钟时暴露 60%，它在部署期间没有逐批闸门，只靠告警触发回滚。每 10 分钟翻倍的计划在 15 分钟时只推到 2%，代价是推到全量要 70 分钟。

需要快车道时，阶段数可以少，烘焙不能短。示意的两阶段计划先推 1%、烘焙 20 分钟再推其余 99%，推到全量用 20 分钟，比每 2 分钟翻倍只慢 6 分钟，检测 3 分钟或 15 分钟时暴露比例都停在 1%。按 Google SRE Workbook 的简单模型，暴露比例直接乘到错误率上：5% 的金丝雀返回 20% 错误，整体错误率是 1%，错误预算的消耗与暴露在缺陷下的流量成正比[[16]](https://sre.google/workbook/canarying-releases/)。

### 2.3 金丝雀要多大：触发比例与覆盖概率

第一批小，暴露面才小，导读配图里金丝雀单元示意为 0.1%–1% 的实例；第一批太小，又可能看不见毒丸。很多毒丸只在一部分实例上触发：只有某种硬件、某个内核版本、某类请求或某个配置组合会走到出错的代码路径。设会触发的实例比例为 $`q`$，金丝雀有 $`n`$ 个相互独立的实例，至少一个触发的概率是：

$$P_{\text{catch}} = 1 - (1 - q)^n$$

![毒丸只命中 1% 的实例时，20 台金丝雀只有 18.2% 的把握](assets/13-config-push-poison-pill/fig-05.svg)

$`q = 10\%`$ 时，1、5、20 个实例的把握分别是 10.0%、41.0%、87.8%。$`q = 1\%`$ 时，1、5、20、100、300 个实例分别是 1.0%、4.9%、18.2%、63.4%、95.1%，精确地说 299 个才到 95%、459 个才到 99%。$`q = 0.1\%`$ 时，5 个 0.5%，20 个 2.0%，100 个 9.5%，300 个 25.9%，1,000 个 63.2%，3,000 个 95.0%，到 95% 至少要 2,995 个。这里的独立性假设偏乐观：金丝雀常集中在一个站点或一个集群，同质的实例要么一起触发要么都不触发，有效的 $`n`$ 比实例数小。

Facebook 的经验从两个方向印证这一点。自动金丝雀第一阶段只部署 20 台生产服务器，把这 20 台的错误日志与其余生产服务器对比，曾因此发现一次日志激增并中止推送；另一次，一个配置错误把移动端请求导向一条少见的代码路径去后端存储取数，金丝雀只在少量服务器上测试，规模太小，压不出负载问题，推到全站以后时延才明显上升，此后他们加了在几千台服务器的整个集群上测试的阶段[[2]](https://sigops.org/s/conferences/sosp/2015/current/2015-Monterey/printable/008-tang.pdf)。一个看触发的覆盖面，一个看负载的规模，两者都需要。Google SRE Workbook 在选择金丝雀规模和时长时也列了同样的维度：样本量要能代表整体部署，请求越同质，需要的流量越少，还要考虑一天中的时段[[16]](https://sre.google/workbook/canarying-releases/)。判定用的统计方法见 [CTL-15](./15-canary-sequential-testing.md)。

### 2.4 阶段闸门的两个盲区

第一个盲区是判定没有进回路。阶段推送的闸门要把每个阶段的结论交回给推送控制器，而且要按失败关闭处理：拿不到通过结论，就等同于不通过。Google Compute Engine 2016-04-11 的事故里，金丝雀步骤正确判定新配置不安全，管理软件的第二个缺陷却没有把这个结论传回推送流程，推送系统认为新配置有效，开始逐步推送[[10]](https://status.cloud.google.com/incident/compute/16007)，第 5.1 节会完整读这一起。人也可能把判定挡在回路外：Facebook 记录过一次，自动金丝雀因为部分实例崩溃拒绝了一个配置变更，工程师认为改动太小不可能出错，判断是金丝雀误报，强行推送，结果更多实例崩溃；配置本身没有错，它让应用走进一条新代码路径，触发了一个隐蔽的竞态缺陷[[2]](https://sigops.org/s/conferences/sosp/2015/current/2015-Monterey/printable/008-tang.pdf)。

第二个盲区是信号被冗余掩盖。阶段推送假设坏配置会在早期阶段表现为可见的错误，但系统的容错设计会把局部故障藏起来。GCE 2016 的复盘总结了一条教训：分阶段推送这道保护，可能被一个专门掩盖局部故障的系统抵消，所以要直接监控容量或冗余的下降，哪怕系统此刻还在正常工作[[10]](https://status.cloud.google.com/incident/compute/16007)。AWS 的流水线在 one-box 阶段也处理了类似问题：一台主机只承担很小比例的流量，它引入的问题未必能触发服务整体的高严重度告警，所以 one-box 阶段额外按只覆盖这一台主机的指标回滚[[13]](https://aws.amazon.com/builders-library/automating-safe-hands-off-deployments/)。阶段闸门读的信号，要按阶段内的实例单独计算。

自动化在执行动作之前怎样限制比例和速率，[CTL-12](./12-reconcile-automation-blast-radius.md) 第 4 章已经展开；它的第 5.1 节写了 Cloudflare 2026-02-20 的 BYOIP 清理子任务，本篇不重讲。

## 第 3 章 · 校验：格式、语义与真实数据面预加载各挡一类错误

格式正确只说明配置能被解析，它会不会让数据面崩溃，取决于读它的代码。校验要分层，每一层挡住的错误不同。

### 3.1 三类配置错误

Tang 等人人工分析了 Facebook 三个月的高影响事故，16% 与配置管理有关，其余主要是软件缺陷。配置相关的事故分三类[[2]](https://sigops.org/s/conferences/sosp/2015/current/2015-Monterey/printable/008-tang.pdf)：

- 常见错误，占 42%：拼写错误、越界值、引用了错误的集群，一眼能看出来，更仔细的评审能帮上忙。
- 隐蔽错误，占 36%：负载相关、故障诱发或蝴蝶效应，事前难以预料。
- 合法配置暴露代码缺陷，占 22%：根因在代码里，配置只是让代码走到了有缺陷的路径。论文说这一类的高比例起初让他们感到意外。

折算到全部高影响事故，三类分别占 6.72%、5.76%、3.52%。论文的结论是三类都能从更好的金丝雀测试中受益[[2]](https://sigops.org/s/conferences/sosp/2015/current/2015-Monterey/printable/008-tang.pdf)。下表把三类错误和三层防护对起来：

![格式校验挡得住笔误，挡不住合法配置触发的代码缺陷](assets/13-config-push-poison-pill/fig-06.svg)

本篇讨论的毒丸大多属于第三类。CrowdStrike 在第 21 个输入字段上的非通配符条件、Cloudflare 2025-12-05 对 `execute` 规则按下的开关（第 4.3 节），单独看都是合法的配置值；Google Cloud 2025 的空白字段被 Google 自己称为无效数据，但出事的原因同样落在读它的代码没有错误处理上（第 5.3 节）。

### 3.2 格式与语义校验：在提交和发布时拦住第一类

Google SRE Workbook 的建议很具体：只做语法校验（例如 JSON 能否解析）找不出多少问题；通用 schema 校验之后，再检查应用领域的性质，例如必填字段是否存在、引用的文件是否存在、取值是否在允许范围内；不要忽略不认识的字段名，它可能是配置语言层面的拼写错误；同一套校验最好也放进提交前的钩子[[17]](https://sre.google/workbook/configuration-specifics/)。另一章补充了语义校验的含义：配置语法正确，它是否可能做有用的事，比如引用了不存在的目录，或者因为单位理解错要了一千倍的内存[[12]](https://sre.google/workbook/configuration-design/)。

Configerator 把校验器做成配置类型的一部分：配置由 Python 程序生成为 JSON，每种配置类型可以带一个校验器，编译器自动对该类型的每份配置运行它；拥有被配置系统的团队编写校验器，用来保证其他团队提供的配置不会意外弄坏他们的系统[[2]](https://sigops.org/s/conferences/sosp/2015/current/2015-Monterey/printable/008-tang.pdf)。AWS AppConfig 允许每个配置档案挂最多两个校验器，类型是 JSON Schema 或 Lambda 函数，文档对校验器的定义是确保配置在语法和语义上都正确[[18]](https://docs.aws.amazon.com/appconfig/latest/userguide/appconfig-creating-configuration-and-profile-validators.html)。

还有一类语义检查针对变化量。GCE 2016 事故后的整改项里有两条：比较网络配置变更前后的 IP 段通告，确保两者大小和覆盖范围相同；对网络配置做语义检查，确保其中包含特定的云 IP 段[[10]](https://status.cloud.google.com/incident/compute/16007)。Cloudflare 2025-11-18 的特征文件平时约 60 个特征，上限 200，出问题的文件超过 200 个[[6]](https://blog.cloudflare.com/18-november-2025-outage/)，至少是平时的 3.33 倍。一条「特征数相对上一版变化超过 50% 就停止发布」的检查（阈值为建议值）在发布端就能拦住它。机器生成的配置尤其需要这一层，Cloudflare 的第一条整改项就是像对待用户输入一样处理自己生成的配置文件[[6]](https://blog.cloudflare.com/18-november-2025-outage/)。

### 3.3 校验器和数据面要用同一份契约

CrowdStrike 2024-07-19 的 RCA 给了一个校验器与数据面不一致的完整例子[[4]](https://www.crowdstrike.com/wp-content/uploads/2024/08/Channel-File-291-Incident-Root-Cause-Analysis-08.06.2024.pdf)。IPC 模板类型的定义文件声明 21 个输入字段，传感器代码实际只向内容解释器提供 20 个输入值。开发和发布测试用的 12 个静态测试用例，第 21 个字段全部使用通配符匹配，此前几次上线的模板实例也是如此，所以没有暴露问题。7 月 19 日的新模板实例第一次在第 21 个字段使用非通配符条件；内容校验器按「模板类型有 21 个输入」的预期检查它，判定通过；传感器在下一次命名管道通知时读取第 21 个值，越过 20 个元素的输入数组末尾，系统崩溃。

整改项几乎对应了每一层：传感器内容编译器在编译时校验模板类型提供的输入个数；内容解释器加运行时边界检查，并检查输入数组大小与内容期望的个数一致；每个字段都要有非通配符条件的自动化测试；校验器增加检查，确保匹配条件不超过实际提供的字段数，并临时只允许第 21 个字段使用通配符[[4]](https://www.crowdstrike.com/wp-content/uploads/2024/08/Channel-File-291-Incident-Root-Cause-Analysis-08.06.2024.pdf)。

结论是校验器最好直接调用数据面自己的解析和加载代码。校验器另写一份对格式的理解，等于引入第二个模型，两个模型不一致时，校验通过只证明配置符合校验器的模型。Envoy 提供了这种用法：`--mode validate` 用正式的加载逻辑校验配置后退出，正常时打印 OK、退出码 0，有错误时打印错误、退出码 1；这个模式不产生网络流量，也不执行热重启，不会干扰机器上其他 Envoy 进程[[19]](https://www.envoyproxy.io/docs/envoy/latest/operations/cli)。

### 3.4 预加载：在真实数据面上跑过再发

能加载不等于能运行。Cloudflare 2019 年那条规则通过了持续集成测试，测试集用大量 HTTP 请求检查规则该拦的拦住、该放的放过，却没有检测 CPU 失控；规则以「模拟」模式部署，只记录不拦截，但模拟模式下规则同样要执行，正则回溯就在执行中耗尽了 CPU[[3]](https://blog.cloudflare.com/details-of-the-cloudflare-outage-on-july-2-2019/)。只记录的模式降低的是误拦的风险，不降低执行风险。

毒丸按它伤害数据面的方式可以分三种，预加载要盯的信号也不同：

| 毒丸类型 | 例子 | 预加载要看的信号 |
|---|---|---|
| 崩溃型 | 空指针、越界读、`unwrap()` 遇到错误 | 加载后进程是否存活、重启次数 |
| 资源型 | 正则回溯、特征数超过预分配上限 | 处理样本流量时的 CPU、内存、时延 |
| 语义型 | 从配置里删掉了全部 IP 段 | 外部探测的可达性、通告前后对比 |

Facebook 的流程覆盖了前两种：工程师可以用一条命令把新配置临时部署到部分生产或测试服务器手工验证；涉及前端产品的配置变更自动在沙箱里跑持续集成测试；之后由金丝雀服务通过各服务器上的 Proxy 临时部署新配置，在服务真实流量的生产机器上测试[[2]](https://sigops.org/s/conferences/sosp/2015/current/2015-Monterey/printable/008-tang.pdf)。Cloudflare 2019 年的整改项里有给所有规则加性能剖析，以及换用有运行时间保证的 RE2 或 Rust 正则引擎[[3]](https://blog.cloudflare.com/details-of-the-cloudflare-outage-on-july-2-2019/)。语义型毒丸加载正常、进程健康，只有从外部看才发现服务不见了，这正是 GCE 2016 整改项里「监控指定的 GCE 网络路径」那一条要补的信号[[10]](https://status.cloud.google.com/incident/compute/16007)。

生成器类配置要在发布点做这一切。Google Cloud 2025 年的整改项写得很直接：审计所有消费全局复制数据的系统，不管业务上多需要数据全局即时一致，数据复制都要增量传播，留出足够时间校验和发现问题[[11]](https://status.cloud.google.com/incidents/ow5i3PPK96RduMcb1SsW)。

## 第 4 章 · 数据面的退路：最后已知良好版本、放行或拒绝与全局开关

校验和分阶段推送都可能漏。漏过去以后，数据面自己要有一条不依赖控制面的退路，控制面也要有一个比故障路径更快的止血动作。

### 4.1 拒收坏配置，停在最后已知良好版本

最后已知良好版本（last known good，LKG）指数据面上一份经过验证、正在或曾经健康运行的配置。数据面拿到新版本时，任何一关不过都留在 LKG 上，而不是崩溃或清空配置：

![新配置过不了任何一关，数据面都停在最后已知良好版本](assets/13-config-push-poison-pill/fig-07.svg)

Envoy 的 xDS 协议把这一点写进了语义。客户端对每次下发回复 ACK 或 NACK：NACK 表示响应里至少有一个资源被认为无效，用 `error_detail` 字段标明，并带上客户端当前仍在使用的版本；ACK 只表示各资源单独看有效、客户端打算应用，并不代表已经成功应用；文件系统订阅没有 ACK/NACK 机制，配置更新被拒收时，上一份有效配置继续生效[[5]](https://www.envoyproxy.io/docs/envoy/latest/api-docs/xds_protocol)。与管理服务器失联时，Envoy 也锁定在之前的配置上，同时在后台重试连接[[20]](https://www.envoyproxy.io/docs/envoy/latest/configuration/overview/mgmt_server)。每个订阅都有计数器：`update_rejected` 记录因 schema 或校验错误失败的更新，`update_success` 记录成功的更新，`version_text` 是最后一次成功更新的版本文本[[20]](https://www.envoyproxy.io/docs/envoy/latest/configuration/overview/mgmt_server)。

Configerator 在每台服务器上做了本地退路：Proxy 把配置存进磁盘缓存，Proxy 挂了，应用直接读磁盘缓存；只要磁盘缓存里有这份配置，哪怕 git 仓库、Zeus 的 leader 和 follower、observer、Proxy 全部故障，应用仍能读到它，只是可能过时[[2]](https://sigops.org/s/conferences/sosp/2015/current/2015-Monterey/printable/008-tang.pdf)。

Cloudflare 在 2025 年两起事故后把这件事做成了全网规则，并给它起了名字：能用最后已知良好配置就用它（fail stale）；不能的话，逐个审查失败场景，按「降级服务好于不服务」还是相反，选择放行（fail open）或拒绝（fail close）。以 Bot 管理为例，若再次生成系统读不了的数据，系统拒绝使用新配置、继续用旧配置；旧配置也没有时放行，保证客户的生产流量继续被服务[[7]](https://blog.cloudflare.com/code-orange-fail-small-complete/)。

### 4.2 LKG 的四个细节

第一，良好要按运行结果认定。ACK 只说明客户端认为每个资源单独看是有效的，Envoy 文档明确写了发出 ACK 之后仍可能应用失败[[5]](https://www.envoyproxy.io/docs/envoy/latest/api-docs/xds_protocol)。一份配置在烘焙期里没有引发崩溃、错误率和时延回到基线，才把它记为 LKG。

第二，LKG 要能跨重启保留。Configerator 的磁盘缓存是一个例子[[2]](https://sigops.org/s/conferences/sosp/2015/current/2015-Monterey/printable/008-tang.pdf)。反过来，坏配置一旦写进磁盘并在启动早期被读取，重启就不再是恢复手段：CrowdStrike 的通道文件写在主机磁盘上，内核驱动在系统启动的早期阶段加载[[21]](https://www.crowdstrike.com/en-us/blog/falcon-content-update-preliminary-post-incident-report/)[[4]](https://www.crowdstrike.com/wp-content/uploads/2024/08/Channel-File-291-Incident-Root-Cause-Analysis-08.06.2024.pdf)（推断：重启后会再次读到同一份文件，RCA 没有展开主机恢复过程）。CrowdStrike 在 05:27 撤回了有缺陷的内容[[21]](https://www.crowdstrike.com/en-us/blog/falcon-content-update-preliminary-post-incident-report/)，RCA 开头给出的是一个时点状态：截至 7 月 29 日下午 5 点（太平洋时间），按周同比约 99% 的 Windows 传感器已重新在线[[4]](https://www.crowdstrike.com/wp-content/uploads/2024/08/Channel-File-291-Incident-Root-Cause-Analysis-08.06.2024.pdf)，这时距撤回已 10 天；RCA 没有写恢复到 99% 实际用了多久。

第三，退路这条代码路径平时几乎不执行，最容易带着缺陷。GCE 2016 年的网络配置管理软件按设计在发现不一致时失败保护、回到当前配置，一个此前从未出现过的缺陷却让它从新配置中删掉了全部 GCE IP 段，并开始推送这份不完整的配置[[10]](https://status.cloud.google.com/incident/compute/16007)。[CTL-12](./12-reconcile-automation-blast-radius.md) 第 4.3 节从「停在原地」的角度讲过同一点。Facebook 2010 年那次事故是退路设计成主动修复的反例：自动系统发现缓存里的配置值无效就去持久存储取新值，持久存储里的值本身无效时，修复动作变成了压垮数据库的查询风暴，完整经过见 [CTL-03](./03-metastable-failures.md) 第 5.1 节。LKG 的逻辑最好只读本地，不在失败时向远端发请求。

第四，放行还是拒绝要逐个模块定。Google Cloud 2025 年的整改是把 Service Control 模块化，让各功能相互隔离并失败放行，某项检查失败时仍能服务 API 请求[[11]](https://status.cloud.google.com/incidents/ow5i3PPK96RduMcb1SsW)。Cloudflare 的计划写到，Bot 管理模块失败时不应默认丢弃流量，而应给出一个过得去的分类并放行，部分服务会让客户自己选择放行还是拒绝[[9]](https://blog.cloudflare.com/fail-small-resilience-plan/)[[8]](https://blog.cloudflare.com/5-december-2025-outage/)。认证、访问控制这类模块失败放行就是安全事故，这时拒绝是正确的默认值，但要在设计时写下来，并配好告警。

### 4.3 全局开关：最快的执行器，也是一次推送

全局开关是阶段计划最典型的例外：它要快，要全局，要在其他一切都不工作时也能用。

Cloudflare 2019 年有一个现成的全局终止机制，可以在全球范围内停用单个组件。14:00 确认 WAF 是原因，14:02 提议使用全局终止，但团队用的是自家产品，Access 服务宕机后无法登录内部控制台，Jira 和构建系统也进不去，只能走一条很少用的绕行通道（恢复以后还发现部分成员的凭据因为长期未使用被安全策略禁用）；14:07 执行全局 WAF 终止，14:09（规则部署后 27 分钟）全球流量和 CPU 回到正常水平。之后在一个城市移走付费客户流量后做正反两向验证，14:52 全局重新启用 WAF[[3]](https://blog.cloudflare.com/details-of-the-cloudflare-outage-on-july-2-2019/)。

![决定用全局开关之后，又过了 5 分钟才按下](assets/13-config-push-poison-pill/fig-08.svg)

从提议到执行的 5 分钟里，开关本身没有问题，问题在开关的访问路径依赖故障组件。Cloudflare 后来为 18 个关键服务开发了备用授权通道，2026-04-07 组织了一次 200 多人参加的全工程演练[[7]](https://blog.cloudflare.com/code-orange-fail-small-complete/)。

Google Cloud 2025-06-12 的新功能代码随附了一个关闭该策略服务路径的红色按钮。事故开始后 10 分钟内定位根因并着手启用它，约 25 分钟时准备好推出，40 分钟内推出完成，各区域开始恢复[[11]](https://status.cloud.google.com/incidents/ow5i3PPK96RduMcb1SsW)。红色按钮缩短了故障，没有阻止故障；复盘指出这段代码既没有恰当的错误处理，也没有功能开关保护，并解释了功能开关的作用：功能开关会按区域、按项目逐步启用新功能，从内部项目开始，若有它，问题会在预发环境被发现[[11]](https://status.cloud.google.com/incidents/ow5i3PPK96RduMcb1SsW)。全局开关负责止血，渐进启用负责预防，两者的分工可以在 [CTL-16](./16-feature-flags-kill-switch.md) 里看到更多。

开关本身出错的例子是 Cloudflare 2025-12-05：为关掉一个内部 WAF 测试工具，团队照成熟的操作流程使用了规则集系统里的熔断开关，指令走的是不做逐步推送、几秒传遍全网的全局配置系统；开关第一次作用在动作为 `execute` 的规则上，后续处理结果的 Lua 代码访问空值报错，约占 Cloudflare 全部 HTTP 流量 28% 的请求返回 500，持续约 25 分钟[[8]](https://blog.cloudflare.com/5-december-2025-outage/)。完整经过见 [CTL-16](./16-feature-flags-kill-switch.md) 第 5.1 节。从推送控制器看，按下开关本身就是一次没有阶段闸门的全局推送，开关代码里从未执行过的分支和毒丸一样，一次就打到全网。

三起合起来，全局开关有四个要求：作用范围窄，只停一个模块或一条规则；访问路径独立于它要保护的系统，认证、控制台、构建系统都不能在故障路径上；对每一种被关闭对象的类型都实际执行过，包括平时很少出现的类型；定期演练，记录从决定到生效的时间。

### 4.4 回退以后：重启要抖动，放量要分档

止血之后，大批进程同时重启、积压的请求同时涌回，是配置事故恢复期的第二个波峰。Google Cloud 2025 年，us-central1 这样的大区域里，Service Control 任务重启时对它依赖的 Spanner 表形成惊群效应，把底层设施压垮；Service Control 没有实现随机指数退避，团队靠限制任务创建速度、把流量转到多区域数据库才控制住，该区域完全恢复用了约 2 小时 40 分钟[[11]](https://status.cloud.google.com/incidents/ow5i3PPK96RduMcb1SsW)。事故简报的时间是 10:49 开始，12:48 除 us-central1 外的区域都已缓解，13:49 结束，共 3 小时[[11]](https://status.cloud.google.com/incidents/ow5i3PPK96RduMcb1SsW)。Cloudflare 2025-11-18 恢复特征文件之后，控制台的登录积压加上重试让时延升高，到约 15:30 扩大控制面并发后才恢复[[6]](https://blog.cloudflare.com/18-november-2025-outage/)。

重启的峰值到达率可以直接估：$`N`$ 个任务在 $`W`$ 秒内均匀重启，峰值约 $`N/W`$。示意的 5,000 个任务在 1 秒内一起重启是每秒 5,000 个，抖动窗口 60 秒时每秒 83.3 个，300 秒时每秒 16.7 个。窗口取多大，看依赖方能承受的连接或查询速率。放量与降载深度的计算方法见 [CTL-03](./03-metastable-failures.md) 第 4 章，退避和重试预算见 [CTL-07](./07-retry-budget-deadline.md)。

## 第 5 章 · 典型故障与公开事故：判定不回传、周期生成、全局复制与契约不一致

下面四起事故中，后三起在 [SRE-09](https://zyaochen.github.io/sre-runbook/09-change-management/)、[SRE-22](https://zyaochen.github.io/sre-runbook/22-cloud-also-fails/) 里从变更管理和云故障的角度讲过，Cloudflare 2025-11-18 与 CrowdStrike 2024 在 [SEC-17](https://zyaochen.github.io/sre-security/17-waf-bot-edge-guardrails/) 里从安全规则的角度讲过；Google Compute Engine 2016 只在 [CTL-12](./12-reconcile-automation-blast-radius.md) 第 4.3 节简述过。这里只看推送控制器：传感器在哪，闸门在哪，退路在哪，回路断在哪一段。时间与数字都取自官方复盘。

### 5.1 【公开事故】Google Compute Engine 2016-04-11：金丝雀判对了，结论没有回到推送器

Google 用多个地点通告同一个 IP 段，用户走最近的路径；某个地点不可达时，流量自动去下一个最近的地点。太平洋时间 14:50，工程师从网络配置里移除了一个闲置的 GCE IP 段，并让自动化系统把新配置推到全网，这类变更本身无害，此前做过，没有出过事。这一次，网络配置管理软件检测到新配置不一致：IP 段已从一个配置文件中移除，这个变更还没传到网络配置管理同时使用的第二个文件。软件按设计应失败保护，回到当前配置，一个从未出现过的缺陷却让它从新配置里删掉了全部 GCE IP 段，并开始推送[[10]](https://status.cloud.google.com/incident/compute/16007)。

推送前有两道保护：先在单个站点部署并验证站点仍正常工作的金丝雀步骤，以及每次只改一部分站点的逐步推送。金丝雀步骤正确判定新配置不安全；第二个缺陷没有把这个结论传回推送流程，推送系统认为新配置有效，开始逐步推送[[10]](https://status.cloud.google.com/incident/compute/16007)。

![金丝雀判对了，结论没有传回推送器](assets/13-config-push-poison-pill/fig-09.svg)

每个站点收到新配置后停止通告 GCE IP 段，网络的容错设计照常工作，把流量送到仍在通告的站点。站点越来越少，监控看到两个异常：18:14 asia-east1 的 Cloud VPN 停止工作，因为它的通告站点比 GCE 整体少；用户到 GCE 的时延异常上升，越来越多的用户被送到离他们不近的站点。SRE 收到告警就开始排查，53 分钟后的 19:07，最后一个通告 GCE IP 段的站点收到了配置，此时仍在找根因。19:08 流量损失变得可见，内部监控在几秒内发出几十个告警；19:09 入站流量损失超过 95%。值班人员在确认原因之前就决定回退最近的网络配置变更，19:27 恢复，全部区域的 GCE 实例失去外部连接共 18 分钟。第二天 07:00，团队确认根因是网络配置管理软件的缺陷[[10]](https://status.cloud.google.com/incident/compute/16007)。

用本篇的回路语言读：

- 闸门判对了，判定没进回路。推送器把拿不到否决当成通过，相当于失败放行的闸门。
- 传感器被冗余掩盖。从 14:50 发起变更到 19:07 最后一个站点收到配置，经过 4 小时 17 分钟（复盘没有写错误配置开始推送的确切时刻）；复盘写出的第一个异常是 18:14 的 VPN 故障，距发起变更 3 小时 24 分钟，之后 53 分钟里只有 VPN 和时延两个间接信号。直接受影响的量是仍在通告的站点数，它当时没有被直接监控（推断，依据是整改项要求直接监控容量或冗余的下降）。复盘的原话是，分阶段推送这道保护可以被一个专门掩盖局部故障的系统抵消[[10]](https://status.cloud.google.com/incident/compute/16007)。
- 失败保护路径本身有缺陷，退路变成了动作源。
- 回退快而果断，从发现、决定回退到故障结束只用了 18 分钟[[10]](https://status.cloud.google.com/incident/compute/16007)。

整改项对应了三个缺口：监控指定的 GCE 网络路径是否改变或失效（补传感器）；比较变更前后的 IP 段通告，确保大小和覆盖范围相同（差异检查）；对网络配置做语义检查，确保包含特定的云 IP 段（语义校验）。复盘写作时已计划 14 项工程改动，覆盖预防、发现和缓解[[10]](https://status.cloud.google.com/incident/compute/16007)。

### 5.2 【公开事故】Cloudflare 2025-11-18：每 5 分钟生成一次的毒丸与没有退路的代理

11:05，Cloudflare 部署了一个 ClickHouse 数据库的权限变更，让用户能看到底层 `r0` 库中表的元数据。Bot 管理的特征文件由一条查询 `system.columns` 的语句生成，这条语句没有按库名过滤，变更后返回了重复的列，特征文件因此变大。代理里的 Bot 管理模块为性能预分配内存，特征数上限 200，平时约 60 个；超过 200 个特征的文件推到服务器上，新代理 FL2 的 Rust 代码在 `unwrap()` 一个错误值时 panic，返回 5xx；旧代理 FL 不报错，但所有流量的 Bot 分数都变成 0，按 Bot 分数拦截的客户会遇到大量误拦[[6]](https://blog.cloudflare.com/18-november-2025-outage/)。

这一起的推送器是生成器本身。特征文件每 5 分钟由 ClickHouse 集群上的一条查询生成一次，而集群正在逐步更新权限：查询落在已更新的节点上就生成坏文件，落在未更新的节点上就生成好文件。于是每 5 分钟要么推出一份好文件、要么推出一份坏文件，并迅速传到全网，整个系统恢复一阵、再坏一阵。复盘写到这种波动在内部错误里非常少见，起初让团队以为是攻击；恰好同时托管在外部的状态页也打不开，加深了这个误判。最终所有 ClickHouse 节点都生成坏文件，波动稳定在失败状态[[6]](https://blog.cloudflare.com/18-november-2025-outage/)。

从控制回路看，这是一个由生成器驱动的周期性执行器，执行结果随一个对值班人员不可见的变量（已更新节点的比例）随机切换。错误率来回摆动，不是因为系统在自愈，而是因为执行器在交替推送两个版本。值班时看到错误率以固定周期起伏，先查有没有按同一周期运行的生成或推送任务。

时间线[[6]](https://blog.cloudflare.com/18-november-2025-outage/)：

| 时间（UTC） | 事件 |
|---|---|
| 11:05 | 数据库权限变更部署 |
| 11:28 | 影响开始，客户流量出现首批错误 |
| 11:31 | 第一个自动测试发现问题，11:32 开始人工排查，11:35 建立事故会议 |
| 13:05 | Workers KV 与 Access 绕过核心代理，影响减小 |
| 13:37 | 确认特征文件是触发点，集中做回滚到最后已知良好版本 |
| 14:24 | 停止生成和传播新的特征文件；用旧版本文件测试恢复成功 |
| 14:30 | 正确的特征文件推到全网，主要影响结束 |
| 17:06 | 所有下游服务重启完毕，全部恢复 |

止血的顺序值得记住：先停推送器（停止生成和传播），再把一份已知良好的文件手工放进分发队列，最后强制重启核心代理[[6]](https://blog.cloudflare.com/18-november-2025-outage/)。从影响开始的 11:28 到停止生成的 14:24 有 176 分钟，按 5 分钟一轮，生成器在这期间约运行了 35 轮。从确认触发点并集中回滚的 13:37 到停止生成的 14:24 还有 47 分钟。代理本身没有任何退路：它遇到超限的文件就 panic，没有退回上一份文件。

Cloudflare 当天列出的整改项包括：像对待用户输入一样加固对自己生成的配置文件的摄入；为更多功能启用全局开关；不让核心转储或其他错误报告耗尽系统资源；复审所有核心代理模块在错误条件下的失败模式[[6]](https://blog.cloudflare.com/18-november-2025-outage/)。2026-05-01 发布的整改总结里，多数情况下内部配置变更改为带实时健康监控的渐进发布，由一个名为 Snapstone 的新组件把配置变更打包后按健康状态逐步放量；Bot 管理遇到读不了的数据时继续用旧配置，旧配置也没有时放行；Cloudflare 认为同样的变更今天会在只影响一小部分流量时就被发现[[7]](https://blog.cloudflare.com/code-orange-fail-small-complete/)。

### 5.3 【公开事故】Google Cloud 2025-06-12：代码按区域发布，策略数据几秒到全球

Service Control 是 Google API 管理与控制面中负责策略检查的核心二进制，按区域部署，从区域数据存储里读取配额和策略信息，这些元数据几乎即时地复制到全球。2025-05-29，Service Control 加了一个做额外配额策略检查的新功能，代码按区域逐个发布，但出错的代码路径要一次策略变更才会触发，发布期间从未执行过；这段代码没有恰当的错误处理，也没有功能开关保护[[11]](https://status.cloud.google.com/incidents/ow5i3PPK96RduMcb1SsW)。

06-12 约 10:45（太平洋时间），一条策略变更写入 Service Control 使用的区域 Spanner 表，由于配额管理的全局性，这份元数据几秒内复制到全球。策略数据里有意外的空白字段，各区域的 Service Control 读到它，走进那条代码路径，空指针让二进制进入崩溃循环；每个区域都有部署，所以全球同时发生[[11]](https://status.cloud.google.com/incidents/ow5i3PPK96RduMcb1SsW)。SRE 2 分钟内开始分诊，10 分钟内定位根因，40 分钟内红色按钮推出完成，较小的区域先恢复，us-central1 因重启惊群用了约 2 小时 40 分钟[[11]](https://status.cloud.google.com/incidents/ow5i3PPK96RduMcb1SsW)。

这一起的关键是两条路径速度不同。代码走了区域隔离的发布，执行器慢、有闸门；数据走全局复制，执行器快、无闸门。同一个缺陷从慢路径进入、从快路径触发，代码发布的阶段闸门因为那条路径没被执行而没有任何信号可读。整改项正对着这两条路径：所有关键二进制的变更都要有功能开关保护且默认关闭；审计所有消费全局复制数据的系统，数据复制要增量传播，留出校验和发现问题的时间；模块化并失败放行；系统都要有随机指数退避[[11]](https://status.cloud.google.com/incidents/ow5i3PPK96RduMcb1SsW)。用第 2.2 节的式子看，全局复制的 $`T_{\text{prop}}`$ 是秒级，2 分钟的分诊、10 分钟的定位对暴露比例已经没有影响，暴露面在复制完成时就是 100%。

### 5.4 【公开事故】CrowdStrike 2024-07-19：内容更新没有分阶段，校验器与解释器各有一份契约

UTC 04:09，CrowdStrike 作为日常操作给 Windows 传感器推送了一次快速响应内容（Rapid Response Content）更新，用来采集可能的新型威胁技术的遥测；05:27 撤回。这段时间在线并收到更新的、运行传感器 7.11 及以上版本的 Windows 主机崩溃，Mac 和 Linux 主机不受影响[[21]](https://www.crowdstrike.com/en-us/blog/falcon-content-update-preliminary-post-incident-report/)。Microsoft 估计受影响的 Windows 设备约 850 万台，不到全部 Windows 设备的 1%[[22]](https://blogs.microsoft.com/blog/2024/07/20/helping-our-customers-through-the-crowdstrike-outage/)。

CrowdStrike 的内容分两种：传感器内容随传感器版本发布，经过内部试用、早期用户再到全面可用的分阶段发布，客户还能选择让部分机群停在最新版本之前一到两个版本；快速响应内容是存放配置数据的二进制通道文件，按威胁变化的节奏下发[[21]](https://www.crowdstrike.com/en-us/blog/falcon-content-update-preliminary-post-incident-report/)；RCA 的第 6 条发现是每个模板实例都要分阶段推出，整改后才加了部署环[[4]](https://www.crowdstrike.com/wp-content/uploads/2024/08/Channel-File-291-Incident-Root-Cause-Analysis-08.06.2024.pdf)。也就是说，代码的执行器有闸门，配置的执行器没有，这和第 5.3 节是同一个结构。

校验层的缺口在第 3.3 节已经展开：内容校验器按 21 个输入检查，解释器只拿到 20 个，测试用例在第 21 个字段只用通配符[[4]](https://www.crowdstrike.com/wp-content/uploads/2024/08/Channel-File-291-Incident-Root-Cause-Analysis-08.06.2024.pdf)。从控制器角度还有两点。一是 04:09 到 05:27 的 78 分钟里，推送一直在进行，没有阶段闸门可以停在某一环；二是撤回动作只对还能联网取到新内容的主机有效，已经崩溃的主机无法通过同一条通道收到修复（推断，复盘只写了撤回时间和之后的在线率）。执行器依赖被控对象健康时，回滚不再是一个完整的恢复动作，这也是第 4.2 节要求 LKG 留在本地、能跨重启的原因。

整改项把缺的环节逐个补上：内容配置系统增加部署层次和验收检查，模板实例先过金丝雀，再逐级推广到更大的部署环，每升一环都有额外的烘焙时间收集遥测，发现问题就回滚；给客户提供选择快速响应内容何时、何地部署的控制能力；编译时校验输入个数、解释器加运行时边界检查[[4]](https://www.crowdstrike.com/wp-content/uploads/2024/08/Channel-File-291-Incident-Root-Cause-Analysis-08.06.2024.pdf)。

## 第 6 章 · Runbook：判断是否是配置推送、先停推送器、回到 LKG 与放量

以下阈值是起点建议，按自己的基线调整。命令以 Envoy 为例，`9901` 是常见的管理端口示例，以实际配置为准；其他数据面换成对应的版本与拒收指标。

- [ ] **1. 对齐变更时间线**：把告警起点与最近 60 分钟内所有配置版本变化对齐，包括人工提交、生成器产出、全局复制的数据和开关操作。告警起点落在某次变更后的检测时延内（本篇算例取 3–15 分钟，以自己实测的检测时延为准），先按配置推送处理，不等根因确认。
- [ ] **2. 先停推送器**：冻结配置流水线和生成器的自动发布，确认新的版本不再产生。错误率以固定周期起伏（例如每 5 分钟）时，优先查按同一周期运行的生成任务。处置顺序照 Cloudflare 2025-11-18：停止生成与传播，再放入已知良好版本，再重启[[6]](https://blog.cloudflare.com/18-november-2025-outage/)。
- [ ] **3. 看版本分布**：`curl -s 'http://127.0.0.1:9901/stats?filter=update_(success|rejected)'` 看各订阅的成功与拒收计数，`curl -s http://127.0.0.1:9901/config_dump` 里动态资源带 `version_info`。按实例汇总当前生效版本，新版本占比超过 1% 且该批实例的错误率高于其余实例 2 倍，判为这次推送引起。
- [ ] **4. 拒收计数在涨就停止推进**：`update_rejected` 在超过 1% 的实例上增长，说明新配置在数据面校验不过[[20]](https://www.envoyproxy.io/docs/envoy/latest/configuration/overview/mgmt_server)。拒收本身是保护在起作用，处置是停止推进并修配置，不要靠放宽数据面校验让它通过。
- [ ] **5. 回到 LKG**：数据面还活着时，通过同一通道推回上一份已知良好版本，回退走快车道、不分阶段。数据面已经崩溃或进入重启循环时，确认本地 LKG 是否存在、重启后是否会再次读到坏文件；会的话先删除或隔离本地坏文件，再重启。
- [ ] **6. 用全局开关止血**：只停出问题的模块或规则，确认开关作用的对象类型此前执行过。从决定到生效超过 5 分钟（建议值），复盘时单列开关访问路径上的依赖，例如认证、控制台和构建系统。
- [ ] **7. 回退后控制重启速率**：按 $`N/W`$ 估重启峰值，让它低于依赖方的连接或查询承受能力；没有内置随机退避的服务，用编排层限制任务创建速率。示意：5,000 个任务、60 秒窗口，峰值每秒 83.3 个。
- [ ] **8. 核对阶段闸门是否闭环**：在推送系统日志里确认每个阶段的判定结果被读取；拿不到判定的阶段一律按不通过处理。抽查最近一次被金丝雀否决的推送，确认它确实停住了，且没有人工绕过记录。
- [ ] **9. 核对烘焙时间与检测时延**：每个阶段的烘焙时间 $`b`$ 要不短于该阶段实测的检测时延加判定时间；$`b < T_{\text{det}}`$ 的计划，把阶段合并成更少、更长的阶段。烘焙期间还要等到足够的请求数，例如 AWS 文中举的 Create API 至少 100 次请求[[13]](https://aws.amazon.com/builders-library/automating-safe-hands-off-deployments/)，数量按各接口的流量自己定。
- [ ] **10. 金丝雀规模**：按 $`n \ge \ln(1-P)/\ln(1-q)`$ 估金丝雀实例数，$`q = 1\%`$、$`P = 95\%`$ 时 $`n = 299`$。负载类问题另加一个集群规模的阶段，并让阶段闸门读这一阶段自己的指标。
- [ ] **11. 生成器类配置的差异检查**：发布点对比新旧版本的条目数、大小与关键集合（例如一定要出现的 IP 段），条目数变化超过 50% 或必需条目缺失即停止发布（阈值为建议值）。校验调用数据面自己的加载代码，例如 `envoy --mode validate -c <file>`，退出码非 0 即拒绝[[19]](https://www.envoyproxy.io/docs/envoy/latest/operations/cli)。
- [ ] **12. 复盘记录五个量**：传播时延 $`T_{\text{prop}}`$、检测时延 $`T_{\text{det}}`$、告警时暴露比例 $`E`$、开关从决定到生效的时间、恢复期重启峰值。行动项至少一条落在缩小 $`E`$（阶段与烘焙）上，一条落在数据面退路（拒收、LKG、放行或拒绝的默认值）上。

## 延伸阅读

- 📎 [CTL-01｜控制论底座｜反馈回路解剖：传感、控制器与执行器，时延、增益、死区与迟滞](./01-feedback-loop-anatomy.md)：回路要素和时延的一般定义，本篇的传播时延与检测时延是它在配置推送上的特例。
- 📎 [CTL-03｜控制论底座｜亚稳态故障：触发与维持效应、迟滞环、重试放大与恢复所需的降载深度](./03-metastable-failures.md)：Facebook 2010 年配置自修复回路的完整经过，以及恢复期放量的计算。
- 📎 [CTL-07｜过载与准入｜重试预算与截止时间传播：重试放大算术、客户端自适应限流与 deadline 透传](./07-retry-budget-deadline.md)：回退后重启与重连的退避和抖动。
- 📎 [CTL-12｜伸缩与编排｜协调循环与自动化爆炸半径：选主、reconcile 风暴、级联驱逐与速率护栏](./12-reconcile-automation-blast-radius.md)：自动化执行动作前的比例上限、速率护栏和停在原地。
- 📎 [CTL-14｜变更控制｜渐进发布控制器：Argo Rollouts 与 Flagger 分析阶段、自动回滚判据与回滚本身的风险](./14-progressive-delivery-controllers.md)：二进制的渐进发布控制器与回滚风险。
- 📎 [CTL-15｜变更控制｜金丝雀的统计判定：样本量与功效、SPRT 与 mSPRT 序贯检验、多重比较与偷看问题](./15-canary-sequential-testing.md)：金丝雀阶段的判定统计。
- 📎 [CTL-16｜变更控制｜功能开关与熔断开关：评估一致性、开关依赖、过期开关清理与开关系统自身故障](./16-feature-flags-kill-switch.md)：开关系统本身的一致性、依赖与故障。
- 📎 [SRE-09｜地基｜变更是头号故障源：发布、灰度、回滚与冻结](https://zyaochen.github.io/sre-runbook/09-change-management/)：变更管理的方法论，以及 Cloudflare、CrowdStrike、Google Cloud 事故的变更视角。
- 📎 [SRE-19｜云原生｜流量治理下沉：服务网格、网关与 Gateway API](https://zyaochen.github.io/sre-runbook/19-traffic-mesh-gateway/)：xDS 下发与 NACK 在服务网格里的位置。
- 📎 [SRE-20｜云原生｜一切即代码：IaC、GitOps、策略即代码与平台工程](https://zyaochen.github.io/sre-runbook/20-everything-as-code/)：配置即代码与 GitOps。
- 📎 [SRE-22｜云原生｜云也会坏：公有云事故、多区域与多云的取舍、FinOps](https://zyaochen.github.io/sre-runbook/22-cloud-also-fails/)：Google Cloud 2025 与 CrowdStrike 2024 对多区域架构的影响。
- 📎 [SEC-17｜云原生与供应链｜应用边界防护与规则安全变更：WAF 正则回溯（ReDoS）打满 CPU、令牌桶限流、机器人对抗与规则灰度熔断](https://zyaochen.github.io/sre-security/17-waf-bot-edge-guardrails/)：WAF 规则的正则引擎、灰度与熔断。
- 📎 [NET-13｜多数据中心｜边界防护与变更护栏：DDoS 清洗、SYN Proxy 与全球网络瘫痪复盘](https://zyaochen.github.io/sre-network/13-edge-ddos-outages/)：网络变更护栏。
- 📎 [OBS-16｜持续剖析与关联｜变更感知与自动定界工程：发布/配置/开关事件接入、对照窗口统计检验与依赖拓扑上游根因收敛](https://zyaochen.github.io/sre-observability/16-change-aware-triage/)：把配置与开关事件接进告警定界，缩短检测时延。

## 参考文献

[1] Google. The Site Reliability Workbook, Appendix C: Results of Postmortem Analysis (2018) [https://sre.google/workbook/postmortem-analysis/](https://sre.google/workbook/postmortem-analysis/)

[2] Chunqiang Tang, Thawan Kooburat, Pradeep Venkatachalam, Akshay Chander, Zhe Wen, Aravind Narayanan, Patrick Dowell, Robert Karl. Holistic Configuration Management at Facebook. ACM SOSP (2015) [https://sigops.org/s/conferences/sosp/2015/current/2015-Monterey/printable/008-tang.pdf](https://sigops.org/s/conferences/sosp/2015/current/2015-Monterey/printable/008-tang.pdf)

[3] John Graham-Cumming. Details of the Cloudflare outage on July 2, 2019. Cloudflare Blog (2019) [https://blog.cloudflare.com/details-of-the-cloudflare-outage-on-july-2-2019/](https://blog.cloudflare.com/details-of-the-cloudflare-outage-on-july-2-2019/)

[4] CrowdStrike. External Technical Root Cause Analysis — Channel File 291 (2024) [https://www.crowdstrike.com/wp-content/uploads/2024/08/Channel-File-291-Incident-Root-Cause-Analysis-08.06.2024.pdf](https://www.crowdstrike.com/wp-content/uploads/2024/08/Channel-File-291-Incident-Root-Cause-Analysis-08.06.2024.pdf)

[5] Envoy Project. xDS REST and gRPC protocol (latest docs, 2026) [https://www.envoyproxy.io/docs/envoy/latest/api-docs/xds_protocol](https://www.envoyproxy.io/docs/envoy/latest/api-docs/xds_protocol)

[6] Matthew Prince. Cloudflare outage on November 18, 2025. Cloudflare Blog (2025) [https://blog.cloudflare.com/18-november-2025-outage/](https://blog.cloudflare.com/18-november-2025-outage/)

[7] Jeremy Hartman. Code Orange: Fail Small is complete. The result is a stronger Cloudflare network. Cloudflare Blog (2026) [https://blog.cloudflare.com/code-orange-fail-small-complete/](https://blog.cloudflare.com/code-orange-fail-small-complete/)

[8] Dane Knecht. Cloudflare outage on December 5, 2025. Cloudflare Blog (2025) [https://blog.cloudflare.com/5-december-2025-outage/](https://blog.cloudflare.com/5-december-2025-outage/)

[9] Dane Knecht. Code Orange: Fail Small — our resilience plan following recent incidents. Cloudflare Blog (2025) [https://blog.cloudflare.com/fail-small-resilience-plan/](https://blog.cloudflare.com/fail-small-resilience-plan/)

[10] Google Cloud. Google Compute Engine Incident #16007 (2016) [https://status.cloud.google.com/incident/compute/16007](https://status.cloud.google.com/incident/compute/16007)

[11] Google Cloud. Multiple GCP products are experiencing Service issues: Incident Report (2025) [https://status.cloud.google.com/incidents/ow5i3PPK96RduMcb1SsW](https://status.cloud.google.com/incidents/ow5i3PPK96RduMcb1SsW)

[12] Google. The Site Reliability Workbook, Chapter 14: Configuration Design and Best Practices (2018) [https://sre.google/workbook/configuration-design/](https://sre.google/workbook/configuration-design/)

[13] Clare Liguori. Automating safe, hands-off deployments. Amazon Builders' Library (2020) [https://aws.amazon.com/builders-library/automating-safe-hands-off-deployments/](https://aws.amazon.com/builders-library/automating-safe-hands-off-deployments/)

[14] AWS. AWS AppConfig User Guide: Working with deployment strategies (2026) [https://docs.aws.amazon.com/appconfig/latest/userguide/appconfig-creating-deployment-strategy.html](https://docs.aws.amazon.com/appconfig/latest/userguide/appconfig-creating-deployment-strategy.html)

[15] AWS. AWS AppConfig User Guide: Using predefined deployment strategies (2026) [https://docs.aws.amazon.com/appconfig/latest/userguide/appconfig-creating-deployment-strategy-predefined.html](https://docs.aws.amazon.com/appconfig/latest/userguide/appconfig-creating-deployment-strategy-predefined.html)

[16] Google. The Site Reliability Workbook, Chapter 16: Canarying Releases (2018) [https://sre.google/workbook/canarying-releases/](https://sre.google/workbook/canarying-releases/)

[17] Google. The Site Reliability Workbook, Chapter 15: Configuration Specifics (2018) [https://sre.google/workbook/configuration-specifics/](https://sre.google/workbook/configuration-specifics/)

[18] AWS. AWS AppConfig User Guide: Understanding validators (2026) [https://docs.aws.amazon.com/appconfig/latest/userguide/appconfig-creating-configuration-and-profile-validators.html](https://docs.aws.amazon.com/appconfig/latest/userguide/appconfig-creating-configuration-and-profile-validators.html)

[19] Envoy Project. Command line options (latest docs, 2026) [https://www.envoyproxy.io/docs/envoy/latest/operations/cli](https://www.envoyproxy.io/docs/envoy/latest/operations/cli)

[20] Envoy Project. Management Server (latest docs, 2026) [https://www.envoyproxy.io/docs/envoy/latest/configuration/overview/mgmt_server](https://www.envoyproxy.io/docs/envoy/latest/configuration/overview/mgmt_server)

[21] CrowdStrike. Falcon Content Update Preliminary Post Incident Report (2024) [https://www.crowdstrike.com/en-us/blog/falcon-content-update-preliminary-post-incident-report/](https://www.crowdstrike.com/en-us/blog/falcon-content-update-preliminary-post-incident-report/)

[22] Microsoft (David Weston). Helping our customers through the CrowdStrike outage. Official Microsoft Blog (2024) [https://blogs.microsoft.com/blog/2024/07/20/helping-our-customers-through-the-crowdstrike-outage/](https://blogs.microsoft.com/blog/2024/07/20/helping-our-customers-through-the-crowdstrike-outage/)

---

上一篇：[CTL-12｜伸缩与编排｜协调循环与自动化爆炸半径：选主、reconcile 风暴、级联驱逐与速率护栏](./12-reconcile-automation-blast-radius.md) · [目录](./README.md) · 下一篇：[CTL-14｜变更控制｜渐进发布控制器：Argo Rollouts 与 Flagger 分析阶段、自动回滚判据与回滚本身的风险](./14-progressive-delivery-controllers.md)
