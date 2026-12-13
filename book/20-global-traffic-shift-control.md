# CTL-20｜算力与流量护栏｜全局切流作为控制器：切流速率、缓存冷启动、惊群与切回的迟滞

> **一句话**：全局切流是一条时延以分钟计、执行器一次动一整个区域的控制回路：健康检查和错误率是传感器，自动规则或值班人员是控制器，DNS 权重、Anycast 通告、边缘权重和 GSLB 容量系数是执行器，被控对象是目标区的缓存、连接和容量。它出事有四种方式：切得太猛，冷缓存和建连成本一起倒进目标区；执行时延和长尾没算进去，以为切完了其实没切完；健康信号翻转，执行器跟着来回切；切回时一步到位，把刚恢复的区再压垮一次。设计上要守住四个数：每步步长按目标区的回源余量算，步间观察窗口长于执行时延，切回门槛高于切走门槛并带驻留时间，自动摘除有比例上限。
>
> 🎯 **这篇文档解决什么问题**：线上有四个反直觉现象。DNS 权重改完、TTL 也过了，旧区仍有一成流量；目标区 CPU 只有一半，一次切过去 30% 流量它的数据库就被打满；故障区恢复后切回，偏偏在切回那几分钟出第二次故障；健康检查本身出问题时，自动故障转移在好坏之间来回翻转，把健康的容量也摘掉。
>
> 使用方式：第 1 章把切流拆成传感、决策、执行三段，算执行时延和长尾；第 2 章算切流速率：步长、观察窗口和目标区余量；第 3 章算冷缓存、建连惊群和冷实例三种冷启动；第 4 章讲切回的迟滞、阻尼、摘除上限和容量检查；第 5 章读三起公开事故和一个示意场景。值班排障可直接翻到第 6 章。文中公开资料核对于 2026 年 12 月。

## 导读 · 先给结论

- **执行时延要按四段相加，最慢的一段常常在目标区**：Netflix 在 2018 年拆过自己旧的区域切换流程，约 50 分钟里，决定要不要切 5 分钟，申请资源 3–5 分钟，服务启动 25 分钟，分批代理流量 10 分钟以上，DNS 切换 5 分钟[[1]](https://netflixtechblog.com/project-nimble-region-evacuation-reimagined-d0d0568254d4)。Route 53 的健康检查默认连续 3 次失败才改状态，按 30 s 间隔算，光检测就要 90 s[[2]](https://docs.aws.amazon.com/Route53/latest/DeveloperGuide/dns-failover-determining-health-of-endpoints.html)。
- **切流速率受目标区的冷缓存限制，切回比切走慢得多**：Facebook 的 Maelstrom 把网页流量从一个数据中心切走约 10 分钟，切回要 50 分钟，原因是要避免冷缓存让后端过载[[3]](https://www.usenix.org/system/files/osdi18-veeraraghavan.pdf)；Taiji 每 5 分钟最多把一个数据中心的利用率抬高 0.04，让下游缓存有时间预热[[4]](https://doi.org/10.1145/3341301.3359655)。本文示意模型里，一次把 50,000 req/s 冷流量切进目标区，数据库回源峰值到容量的 3.43 倍；按命中率反馈放量，峰值不超过 0.9 倍，代价是 55 分钟才切完。
- **惊群来自同步：重连、重试和会话重建挤在同一秒**：Maelstrom 切粘滞会话流量时要给作业重启限速，避免会话建立的惊群[[3]](https://www.usenix.org/system/files/osdi18-veeraraghavan.pdf)；Facebook 2021 年那次故障里，Cloudflare 看到 1.1.1.1 上的请求激增，并写道全球的 DNS 解析器要处理比平时多 30 倍的查询[[5]](https://blog.cloudflare.com/october-2021-facebook-outage/)。示意算例里 200 万条连接在 1 s 内重连，是目标区建连能力的 50 倍，摊到 60 s 的抖动窗口里才降到 0.83 倍。
- **切回需要迟滞、阻尼和上限**：ALB 默认连续 2 次失败摘除、连续 5 次成功才加回[[6]](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/target-group-health-checks.html)；GCP 的自动排空在健康比例低于 25% 时触发，要回到 35% 并保持 60 s 才恢复，而且只在可排空的候选后端占全部后端不到一半时才动作[[7]](https://cloud.google.com/load-balancing/docs/service-lb-policy)；Taiji 小于 1% 的调整不做，每次只走目标的 80%[[4]](https://doi.org/10.1145/3341301.3359655)。示意算例里，健康信号一半时间失败时，对称的 3/3 门槛（10 s 间隔）每小时切换 25.7 次，ALB 默认门槛（30 s 间隔）加 600 s 驻留降到 2.7 次。
- **本篇读的公开事故里，出问题的多是切流控制器自身，而不是切得慢**：AWS 2025-10-20 的 NLB 健康检查好坏交替，节点被反复从 DNS 摘除又加回，最后触发可用区级的 DNS 故障转移，9:36 工程师关掉自动故障转移才止住，整改是给单个 NLB 能摘除的容量加速率控制[[8]](https://aws.amazon.com/message/101925/)；Azure Front Door 2025-10-29 的恢复先手工把流量放到少数健康边缘站点，1 小时 50 分钟后才交回自动调度[[9]](https://azure.status.microsoft/en-us/status/history/?trackingId=YKYN-BWZ)。

本篇在全书四个维度里的位置：执行与爆炸半径是主线，切流的执行器一次动一个区域，步长、速率和切回方式决定了它会不会把一处故障变成两处；信号与时延对应健康检查的检测时间、DNS 缓存和长连接造成的执行长尾；增益与稳定对应切回时的迟滞、死区和阻尼；护栏与回退对应摘除比例上限、全部不健康时的退路和切回前的容量检查。切流的机制（Anycast、GSLB、BGP）见 [NET-11](https://zyaochen.github.io/sre-network/11-internet-bgp-anycast/)，切流的指挥流程和每层的生效时间见 [SRE-13](https://zyaochen.github.io/sre-runbook/13-traffic-failover/)，本篇只讲控制动态。

![切流回路的时延以分钟计，执行器一次动一整个区域](assets/20-global-traffic-shift-control/fig-01.svg)

| 章节 | 回答的线上问题 | 核心机制 | 首选工具 |
|---|---|---|---|
| 第 1 章 · 切流回路的三段时延 | 改完配置多久才真的切完，增益有多准 | 检测时间、TTL、进程内缓存、长连接、执行器增益 | `dig`、健康检查状态、旧区连接数 |
| 第 2 章 · 切流速率 | 一次切多少、隔多久切下一步 | 目标区余量、冷缓存回源、反馈放量 | `calc/20.py` 放量模型、回源速率 |
| 第 3 章 · 三种冷启动 | 目标区为什么在 CPU 还低时就出问题 | 缓存预热曲线、建连惊群、冷实例 | 命中率、建连速率、抖动窗口 |
| 第 4 章 · 切回的迟滞 | 为什么会来回切，怎么切回才稳 | 不对称门槛、驻留、死区与阻尼、摘除上限、容量检查 | LB 健康阈值、自动排空配置 |
| 第 5 章 · 公开事故 | 真实事故里切流控制器怎么失效 | 共模信号、健康检查翻转、恢复期放量 | 官方复盘原文 |
| 第 6 章 · Runbook | 值班时怎么切、怎么切回 | 12 条检查项 | 命令与阈值 |

## 第 1 章 · 切流是一条慢回路：传感、决策、执行与客户端里的长尾

切流的配置改动几秒就能下发，流量真正离开故障区要几分钟到几十分钟，最后一小部分可能要更久。时延分布在回路的每一段，其中有一段不归切流系统控制。

### 1.1 把回路要素对上号

按 [CTL-01](./01-feedback-loop-anatomy.md) 的回路要素拆一遍全局切流：

| 回路要素 | 在全局切流里是什么 | 关键参数 |
|---|---|---|
| 传感器 | 多地探测的健康检查、错误率、时延、外部拨测 | 检查间隔、连续失败次数、聚合规则 |
| 控制器 | 自动故障转移规则，或值班人员加 Runbook | 判定条件、决策时间、步长、等待时间 |
| 执行器 | DNS 记录与权重、Anycast 通告、边缘负载均衡权重、GSLB 容量系数 | 下发时延、粒度、能否按比例 |
| 被控对象 | 目标区的缓存、连接、实例与数据库 | 余量、预热时间、建连能力 |
| 扰动 | 故障区失效、目标区自身的局部问题、客户端行为 | 幅度、持续时间、是否同步 |

和服务内部的控制器相比，这条回路有三个特点。第一，执行器和被控对象之间隔着别人的系统：递归解析器、客户端操作系统和运行时、长连接池。Google SRE Book 讲 DNS 负载均衡时指出，权威服务器无法清除解析器的缓存，所以记录要用较低的 TTL，这给 DNS 变更的传播速度设了下限，而且并非所有解析器都遵守权威服务器设置的 TTL[[10]](https://sre.google/sre-book/load-balancing-frontend/)。第二，执行器的增益不确定：同一个权威应答可能只到一个用户，也可能到几千个用户，Google 的做法是持续估计每个已知解析器背后的用户规模[[10]](https://sre.google/sre-book/load-balancing-frontend/)。第三，被控对象有记忆：目标区的缓存、连接和实例数取决于它过去承接过多少流量，切流动作本身会改变它接下来能承接多少。

### 1.2 四段时延：检测、决策、下发、生效

把一次切流从故障发生到流量离开拆成四段：

$$T_{\text{shift}} = T_{\text{detect}} + T_{\text{decide}} + T_{\text{push}} + T_{\text{effect}}$$

检测时间由检查间隔乘连续失败次数决定。Route 53 的健康检查器每 10 s 或 30 s 发一次请求，端点连续失败达到失败门槛（默认 3 次）才被判为不健康，全球检查器里报告健康的不超过 18% 时，Route 53 才认为端点不健康，这样做是为了避免单个地区的检查器网络问题误判[[2]](https://docs.aws.amazon.com/Route53/latest/DeveloperGuide/dns-failover-determining-health-of-endpoints.html)。按默认值，30 s 间隔要 90 s，10 s 间隔要 30 s。ALB 目标组默认 30 s 一次、连续 2 次失败摘除，检测 60 s[[6]](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/target-group-health-checks.html)。

决策时间在自动切流里接近 0，在人工切流里常常是最长的一段。Netflix 拆解旧流程时，决定要不要按下切换按钮就要 5 分钟，因为切换本身要对 EC2 做大量变更，有可能扰乱一个健康区域的状态，是一条有风险的路[[1]](https://netflixtechblog.com/project-nimble-region-evacuation-reimagined-d0d0568254d4)。

下发时间是配置到达执行器的时间。Maelstrom 修改边缘负载均衡的切流乘数，下发到边缘不到 1 分钟[[3]](https://www.usenix.org/system/files/osdi18-veeraraghavan.pdf)；Taiji 生成路由表并部署到边缘节点约 1 分钟，路由表每 5 分钟更新一次[[4]](https://doi.org/10.1145/3341301.3359655)。

生效时间是流量真正改变路径的时间，DNS 类执行器的长尾都在这一段，1.3 节展开。Netflix 旧流程的 50 分钟可以按这四段归类：决定 5 分钟；申请资源 3–5 分钟、服务启动 25 分钟，这两段其实是在给目标区扩容；分批通过 Zuul 代理把流量转过去 10 分钟以上，分批是为了让新实例有机会吸收新流量；DNS 切换 5 分钟，指大部分设备在 TTL 作用下移过去的时间[[1]](https://netflixtechblog.com/project-nimble-region-evacuation-reimagined-d0d0568254d4)。四段加起来 48–50 分钟，最长的一段在目标区的容量准备上，这是第 2、3 章的主题。

### 1.3 DNS 执行器的长尾：TTL 管得到解析器，管不到进程和连接

RFC 1035 把 TTL 定义为资源记录在被丢弃之前可以缓存的秒数[[11]](https://www.rfc-editor.org/rfc/rfc1035)。它约束的是解析器，客户端这一侧还有两层缓存不受它约束。

第一层是进程内的名字缓存。以 OpenJDK 21 为例，没有安装安全管理器时，成功的解析结果默认缓存 30 s（`InetAddressCachePolicy.DEFAULT_POSITIVE = 30`），这个时长由 JVM 自己的配置决定，和记录的 TTL 无关[[12]](https://github.com/openjdk/jdk21u/blob/master/src/java.base/share/classes/sun/net/InetAddressCachePolicy.java)。第二层是长连接：HTTP/2、gRPC 和连接池里的连接建立以后不再解析，记录改了，连接还连着旧地址，直到连接关闭。AWS ARC 的文档在讲可用区切流时写明，已有的、进行中的连接要一段时间才会完成，时长取决于客户端行为和连接复用，DNS 设置和已有连接这些因素可能几分钟内完成，也可能更久[[13]](https://docs.aws.amazon.com/r53recovery/latest/dg/arc-zonal-shift.how-it-works.html)。

另一个方向的长尾来自解析器。Moura 等人在 IMC 2019 上实测并总结了 TTL 的运营权衡：因为没有办法删除已缓存的记录，TTL 就是完全切到新服务器所必需的过渡时间；计划内的变更可以先把 TTL 调低，变更完成后再调回去；使用 CDN 或负载均衡的服务可能要 5 或 15 分钟这样的短 TTL；很多递归解析器有几十秒的最短缓存时间，这本身就限制了灵活性[[14]](https://ant.isi.edu/~johnh/PAPERS/Moura19b.pdf)。RFC 8767 允许解析器在权威服务器不可达时继续返回过期记录，返回时把 TTL 设为大于 0 的值，推荐 30 s，过期记录最多保留的时长建议在 1 到 3 天之间[[15]](https://www.rfc-editor.org/rfc/rfc8767)。这个机制在权威服务器出问题时保住了可用性，代价是切流的执行器在那段时间里也失效了。

把这几层放进一个示意模型：80% 的流量跟随 DNS，客户端在解析器之外还有 30 s 的进程内缓存；20% 的流量在长连接上，这些连接平均还要 600 s 才关闭。改完记录以后，已切走流量的比例如下（`calc/20.py`）：

![TTL 从 300 s 降到 60 s，只提前了前半程，尾巴由长连接决定](assets/20-global-traffic-shift-control/fig-02.svg)

改记录后 1 分钟，TTL 60 s 的方案切走 61.9%，TTL 300 s 的方案切走 13.9%；2 分钟时是 83.6% 对 31.6%；5 分钟时是 87.9% 对 83.9%；10 分钟两者都是 92.6%，20 分钟 97.3%，30 分钟 99.0%（图中标 99%）。50% 点从约 183 s 提前到约 51 s，90% 点都在约 416 s，99% 点都在约 1,797 s（约 30 分钟）。跟随 DNS 的那部分在 90 s（TTL 60 s）或 330 s（TTL 300 s）内就全部切完，尾巴全是长连接。在这个模型里，压低 TTL 只能缩短前半程，后半程要靠服务端主动关闭连接：HTTP/2 的 GOAWAY 帧让一端优雅地停止接受新流，同时把已经建立的流处理完[[16]](https://www.rfc-editor.org/rfc/rfc9113)。前提是旧区还活着、还能发出 GOAWAY；旧区整个失联时，连接会因为超时或重置断开，尾巴反而短。

这个模型对控制器的含义是：切流后用旧区的连接数和请求速率确认执行进度，不要用「TTL 已过」推断已经切完；下一步放量的等待时间要覆盖到长尾的主要部分，否则控制器看到的目标区负载是半切状态的负载。

### 1.4 执行器的增益：同一句「切 20%」挪动的量不同

切流执行器大致有五类，越往外生效越慢、粒度越粗：

![执行器越靠外，生效越慢、粒度越粗，增益越难预估](assets/20-global-traffic-shift-control/fig-03.svg)

- DNS 记录与权重能按比例调，但一个权重变化落到多少用户上取决于解析器背后的人群，这就是 1.1 节说的增益不确定[[10]](https://sre.google/sre-book/load-balancing-frontend/)。
- Anycast 通告只有撤与不撤两个状态，撤掉以后流量去哪里由其他网络的路由决定，机制见 [NET-11](https://zyaochen.github.io/sre-network/11-internet-bgp-anycast/)。
- 边缘负载均衡的权重能精确按比例调：Maelstrom 用一个 0.0 到 1.0 之间的乘数改目标数据中心的边缘权重，流量几乎即时跟随乘数变化[[3]](https://www.usenix.org/system/files/osdi18-veeraraghavan.pdf)。
- GSLB 的容量系数：GCP 后端服务的容量系数取 0 表示完全排空，0.1 到 1.0 表示使用后端容量的比例[[17]](https://cloud.google.com/load-balancing/docs/backend-service)；默认的 `WATERFALL_BY_REGION` 算法里，离用户最近的区域的后端都到了配置的容量上限后，流量才溢出到下一个最近的区域[[7]](https://cloud.google.com/load-balancing/docs/service-lb-policy)。
- Envoy 的优先级溢出是按健康比例自动执行的比例控制器：P0 的健康分数是健康主机比例乘以过量配置系数 1.4，上限 100，健康主机低于约 71.4% 才开始溢出；P0 健康 71% 时 99% 的流量留在 P0、1% 去 P1，健康 50% 时是 70% 对 30%；文档同时提醒，这套算法假设每个优先级都能承接 100% 乘以过量系数的流量，P0 有 10 台而 P1 只有 2 台时，这个假设大概不成立[[18]](https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/load_balancing/priority)。

比例式执行器在控制上更友好，它把一次大跳变拆成随健康度连续变化的小调整。全有或全无的执行器（撤路由、整条 DNS 记录摘除）只能靠控制器自己分步，或者靠更上层的执行器分步。

## 第 2 章 · 切流速率：步长、观察窗口与目标区余量

一次切多少，取决于目标区在冷状态下还能多承接多少，而它在冷状态下的能力比热状态低得多。

### 2.1 一次切多少：目标区的容量约束

最直接的约束是目标区的稳态容量。SRE Book 的例子：两个集群各自承接流量，集群 A 的前端在 1,000 req/s 时正常；集群 B 故障后，发往 A 的请求涨到 1,200 req/s，A 的前端撑不住，开始崩溃、错过截止时间，成功处理的请求降到远低于 1,000 req/s；更糟的是，一个集群的本地过载导致服务器崩溃以后，负载均衡控制器把请求发往其他集群，把它们的服务器也压垮，最后变成整个服务的过载[[19]](https://sre.google/sre-book/addressing-cascading-failures/)。这是切流控制器把一处故障扩散成多处的基本路径。多可用区下疏散一个区后其余区的利用率是 $`u \cdot N/(N-1)`$，核对方法见 [SRE-13](https://zyaochen.github.io/sre-runbook/13-traffic-failover/)。

稳态容量只是上限。切流的瞬间，目标区还要付冷启动的成本：缓存里没有新用户的数据，回源量按未命中率放大；新连接要握手；扩出来的实例还没预热。这些成本都在切流后的头几分钟到几小时里集中出现，稳态容量够用的目标区，可能在切流的那一刻被压垮。

### 2.2 冷缓存把步长再砍一刀

用一个示意模型把冷缓存的影响算出来。B 区平时承接自己的 50,000 req/s，缓存命中率 90%，回源 5,000 req/s；B 区数据库容量 12,000 req/s，平时利用率 41.7%。现在要把 A 区的 50,000 req/s 切到 B 区。最坏情况是 A 区用户的数据在 B 区缓存里一条都没有。A 区流量的键空间取 1,000 万个键，访问频率服从参数 0.9 的 Zipf 分布，90% 的请求可以缓存；全部切完、缓存预热以后，数据库回源是 10,000 req/s，利用率 83.3%，稳态是够用的。

四种切法的回源峰值（每秒取一个点，按该秒中点的命中率估算）如下：

![一次切 100% 把数据库压到 3.43 倍，反馈放量全程不超过 0.9 倍](assets/20-global-traffic-shift-control/fig-04.svg)

- 一次切 100%：第 1 秒回源 41,104 req/s，是数据库容量的 3.43 倍；要等 A 区流量的可缓存部分命中率回到 95.6%，数据库才回到容量以内，期间 1,209 s 超过容量。
- 两步各 50%，间隔 5 分钟：峰值 2.0 倍，越限 1,359 s，比一次切还长，因为第二步打进来时缓存只预热了一部分。
- 五步各 20%，间隔 5 分钟：峰值 1.19 倍，越限 1,245 s。每步 20% 是 Maelstrom 论文里举的步长[[3]](https://www.usenix.org/system/files/osdi18-veeraraghavan.pdf)，固定步长在这个余量下仍然过大。
- 按命中率反馈放量：每 60 s 读一次 A 区流量的实测命中率，把放量上限设在数据库负载不超过容量 90% 的位置，第一步只放 5,800 req/s（11.6%），之后随命中率上升逐步加大，峰值 0.9 倍，没有越限，3,300 s（55 分钟）切完。

把数据库容量换成 15,000 req/s 再算一遍，五步各 20% 的峰值降到 0.95 倍，不越限，反馈放量 20 分钟切完。固定步长的计划在余量充足时可以用，余量一变就失效；反馈放量在任何余量下都守住上限，只是余量越小越慢。Maelstrom 的设计正是这样：执行器按步长和步间等待时间分步切流，运行手册用以往演练和事故里的参数作为初值，实际执行时再根据下游系统的健康状况调得更激进或更保守，每一步都让任何数据中心的健康指标不越界；论文特别说明，一步把网页流量从 100% 切到 0 可能带来大量缓存未命中这样的连锁反应，分步是为了让缓存和其他系统在平滑增加的负载下预热[[3]](https://www.usenix.org/system/files/osdi18-veeraraghavan.pdf)。

这个模型有两处简化：把数据库当作超过容量就出错的硬上限，没有建模过载后的排队和超时；假设缓存容量够大，预热期间不淘汰。实际系统里，回源超时会让缓存填不回去，冷缓存因此可能变成亚稳态，机制见 [CTL-03](./03-metastable-failures.md)。

### 2.3 观察窗口：每步之间等多久

反馈放量的前提是控制器看到的是上一步的结果。每一步之后的等待时间要覆盖三段：

$$T_{\text{wait}} \ge T_{\text{effect}} + T_{\text{metric}} + T_{\text{warm}}$$

$`T_{\text{effect}}`$ 是 1.3 节的执行长尾，$`T_{\text{metric}}`$ 是指标的采集和聚合窗口，$`T_{\text{warm}}`$ 是新流量让命中率爬过陡峭段的时间。按 2.2 节的模型，50,000 req/s 的冷流量进入空缓存后，20 s 内整体命中率回到 52.3%，前一半恢复得很快；如果指标窗口是 1 分钟，控制器在第一个窗口里看到的平均命中率已经掩盖了最初几秒的尖峰。Taiji 在 2015 年的灵敏度测试里看到了同样的形状：每次加流量的开头，冷流量带来缓存未命中，后端 CPU 出现尖峰，论文称之为冰柱[[4]](https://doi.org/10.1145/3341301.3359655)。

Taiji 把这一节的约束写成了两个参数：路由表每 5 分钟更新一次，每次更新最多把一个数据中心的利用率抬高 0.04（生产配置），大的变化被拆成多个依次发布的路由表更新，让缓存等下游系统有机会逐步预热；另外还限制了一个数据中心可以承接的最大流量比例[[4]](https://doi.org/10.1145/3341301.3359655)。按这个速率，把一个数据中心的利用率从 0.50 抬到 0.70 要 5 个周期、25 分钟。

### 2.4 切走快，切回慢

同一个系统，切走和切回的速度可以差好几倍。Maelstrom 在一次真实灾难中把一个数据中心的流量全部切走又切回，网页流量切走约 10 分钟，切回 50 分钟，论文的解释是切回慢是有意的，为了尽量减少冷缓存造成的后端过载；切走全部面向用户的流量约 40 分钟[[3]](https://www.usenix.org/system/files/osdi18-veeraraghavan.pdf)。Memcache 的经验更极端：一台 memcached 服务器要几个小时才能达到峰值命中率的 90%，所以升级一批 memcached 服务器可能要 12 小时以上，因为由此带来的数据库负载要小心控制[[20]](https://www.usenix.org/system/files/conference/nsdi13/nsdi13-final170_update.pdf)。

不对称来自两个方向的风险不同。切走时，故障区的流量每多留一分钟就多一分钟的错误，目标区一般是热的；切回时，原区的缓存已经冷了或过期了，没有切回也不会产生新的错误，慢一点的代价只是更高的时延或更低的冗余。所以切回控制器的步长和等待时间要单独设，不能复用切走的参数。

## 第 3 章 · 冷启动与惊群：目标区要付的三种开销

目标区在 CPU 还不高的时候出问题，通常是因为三种冷启动之一：缓存是冷的，连接要重建，实例还没预热。

### 3.1 缓存冷启动的时间常数

2.2 节模型的命中率曲线如下：

![冷缓存 20 s 回到 52.3% 命中率，最后两个点要几个小时](assets/20-global-traffic-shift-control/fig-05.svg)

在 50,000 req/s 下，2 s 时整体命中率 35.9%，20 s 时 52.3%，200 s 时 72.2%，2,000 s 时 88.2%，20,000 s（约 5.6 小时）时到 90.0% 的稳态。热门键几秒内就进了缓存，长尾的键要等它们各自被请求一次。前半段决定切流瞬间的回源峰值，后半段决定回源要多久才回到平时水平。这条曲线对请求数而言是固定的，流量越大走得越快；所以切流的第一步要小（回源峰值小），之后的步可以越来越大（缓存已经替后来的流量预热了热门键）。

SRE Book 列出了冷缓存的几种来源：新上线的集群、维护后重新投入服务的集群、重启的任务；它的建议是给集群加负载时慢慢加，最初的小流量让缓存预热，缓存热了再加流量，并且让所有集群平时都承接一定的名义负载，保持缓存是热的[[19]](https://sre.google/sre-book/addressing-cascading-failures/)。Facebook 的 Cold Cluster Warmup 换了一个思路：冷集群里的客户端未命中时去热集群的缓存取数据，不直接回源数据库，冷集群因此能在几个小时而不是几天内恢复到满负荷[[20]](https://www.usenix.org/system/files/conference/nsdi13/nsdi13-final170_update.pdf)。这相当于在预热期间临时借用另一个区的缓存，代价是要处理两边缓存之间的一致性竞争，论文用删除时的 2 s 拒绝写入期来规避。

### 3.2 建连惊群：连接迁移的成本

切流挪走的连接要在目标区重建。TCP 和 TLS 握手、会话恢复、鉴权，都是每条连接一次的固定开销，而且在切流时集中出现。

Maelstrom 切粘滞会话流量分两步：先改边缘权重，让新会话去其他数据中心；再重启目标数据中心的作业，强制已建立的会话到别处重连。论文图示的一次切流里，第 42 分钟改权重，会话数降到一半用了约 25 分钟，剩下的时间用来重启作业、重置连接；作业重启要限速，因为会话建立的计算开销大，一起重连会引发惊群[[3]](https://www.usenix.org/system/files/osdi18-veeraraghavan.pdf)。Taiji 也观察到，有状态服务的切流比无状态服务代价高，因为切流打断了粘滞的用户会话，需要重建；Taiji 只控制新会话，不打断已建立的会话，所以有状态流量的收敛比无状态慢[[4]](https://doi.org/10.1145/3341301.3359655)。

示意算例：故障区有 200 万条长连接要迁到目标区，目标区每秒能完成 40,000 次新建连接（含 TLS 握手）。

![200 万条连接在 1 s 内重连是建连能力的 50 倍，摊到 60 s 才降到 0.83 倍](assets/20-global-traffic-shift-control/fig-06.svg)

200 万条连接在 1 s 内重连，到达速率是建连能力的 50 倍；按 10 s 抖动窗口均匀摊开是 5.0 倍，30 s 是 1.67 倍，60 s 是 0.83 倍，120 s 是 0.42 倍。最小窗口是 200 万 ÷ 40,000 = 50 s。超过建连能力的那部分会握手超时，客户端再重试，叠加成下一波。计划内的切流可以由服务端分批关闭连接（GOAWAY 或分批重启），把窗口握在自己手里；故障时连接一起断，窗口只能靠客户端的重连抖动。

### 3.3 重试把惊群放大

客户端失败后的重试让惊群再放大一层。Facebook 2021 年的故障里，Cloudflare 观察到应用不接受错误、开始重试，有时很激进，用户也不接受错误，反复刷新页面或杀掉重开应用，1.1.1.1 上的请求随之激增，Cloudflare 写道全球的 DNS 解析器要处理比平时多 30 倍的查询[[5]](https://blog.cloudflare.com/october-2021-facebook-outage/)。被撤掉的是 Facebook 自己的服务，承受重试的是全世界的公共解析器。

对策是让重试去同步。Brooker 的模拟里，100 个客户端争用同一资源时，给指数退避加上完全抖动，调用次数减少了一半以上[[21]](https://aws.amazon.com/blogs/architecture/exponential-backoff-and-jitter/)。Memcache 的租约针对的是单个热键的惊群：键被反复失效时，大量读请求同时走到更贵的回源路径；用租约让同一个键只有一个客户端回源，其余等待后再读缓存，一周的数据里，一组易受惊群影响的键的数据库查询峰值从每秒 17K 降到 1.3K，约为原来的 1/13.1[[20]](https://www.usenix.org/system/files/conference/nsdi13/nsdi13-final170_update.pdf)。切流时这两种手段都要用上：客户端重连加抖动，服务端回源按键合并。

本书其他篇已经有完整的恢复期惊群案例：Spotify 2026-09-29 恢复时登录流量到事故前的 200 倍，见 [CTL-09](./09-autoscaling-loops.md) 第 5.1 节；AWS 2021-12-07 内部网络的连接风暴，见 [CTL-03](./03-metastable-failures.md) 第 5.3 节。重试预算的参数设计见 [CTL-07](./07-retry-budget-deadline.md)。

### 3.4 冷的不只是缓存：实例和容量

Netflix 旧流程里最长的一段是服务启动的 25 分钟：启动实例、下载运行所需的资源、建立后端连接、注册服务发现、应用配置、注册到负载均衡器；分批切流也是因为实例要一段时间才进入最佳状态，例如 JIT 预热[[1]](https://netflixtechblog.com/project-nimble-region-evacuation-reimagined-d0d0568254d4)。Nimble 把切换时间从接近一小时降到 10 分钟以内，办法是在隐藏的影子 Auto Scaling 组里预先放好实例，切流时直接挂进正在运行的服务组，所需数量按时段和预计切过来的流量计算[[1]](https://netflixtechblog.com/project-nimble-region-evacuation-reimagined-d0d0568254d4)。AWS 的可用区自动切流也把预置容量当作前提：它是为在所有可用区都预先扩好容量的应用设计的，切流或演练开始时不要依赖按需扩容[[22]](https://docs.aws.amazon.com/r53recovery/latest/dg/arc-zonal-autoshift.how-it-works.start-stop-auto.html)。

实例级的慢启动帮不上区域级切流。Envoy 的慢启动在一个窗口内逐步抬高新端点的权重，文档写明，它在少数新端点上线时最有效，比如一次扩容；所有端点都比较新时（比如一次全新部署），慢启动的效果不大，因为所有端点最终拿到的请求量一样[[23]](https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/load_balancing/slow_start)。区域切流后整个目标区的新增流量都是冷的，限速要放在切流执行器上。预测与预置容量的算术见 [CTL-10](./10-predictive-scaling-headroom.md)，那里的 Pokémon GO 迁移 GCLB 一案还说明了被拒绝的连接不进入监控时，预测输入会被截断。

## 第 4 章 · 切回的迟滞：门槛、驻留、阻尼与上限

切回是切流控制器最容易振荡的地方。切走用的信号一恢复就切回，信号再坏又切走，每次切换都是一次冷启动和一次重连风暴。

### 4.1 切走与切回用两个门槛

迟滞的一般定义见 [CTL-01](./01-feedback-loop-anatomy.md) 第 4.2 节。在切流里，它有三种实现：

- 不对称的连续次数。ALB 目标组默认连续 2 次失败摘除、连续 5 次成功加回，按 30 s 间隔，摘除要 60 s，加回要 150 s[[6]](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/target-group-health-checks.html)。Route 53 的失败门槛是一个值，同时用于从不健康变健康和从健康变不健康，两个方向是对称的[[24]](https://docs.aws.amazon.com/Route53/latest/DeveloperGuide/health-checks-creating-values.html)；GCP 健康检查的健康门槛和不健康门槛默认都是 2[[25]](https://cloud.google.com/load-balancing/docs/health-check-concepts)。
- 不同的比例门槛加驻留时间。GCP 的自动排空在后端健康比例低于 25% 时把它的容量置零，健康比例回到 35% 以上并保持至少 60 s 才恢复；文档说明，60 s 的要求是为了减少健康检查快速失败又通过时反复排空和恢复的机会[[7]](https://cloud.google.com/load-balancing/docs/service-lb-policy)。
- 切回前的独立检查。AWS ARC 的可用区自动切流在结束时，对负载均衡资源先做一次容量检查，检查不通过就不把流量切回原可用区[[26]](https://docs.aws.amazon.com/r53recovery/latest/dg/arc-zonal-autoshift.how-it-works.capacity-check.html)。

用一个灰色故障的示意算例看迟滞的作用：每次健康检查以 0.5 的概率失败，彼此独立。连续 $`k`$ 次概率为 $`p`$ 的事件平均要等 $`(1-p^k)/\big((1-p)\,p^k\big)`$ 次检查，$`p = 0.5`$ 时连续 3 次要 14 次检查，连续 2 次要 6 次，连续 5 次要 62 次。

![健康信号一半时间失败时，加宽间隔、不对称门槛加驻留把切换压到每小时 2.7 次](assets/20-global-traffic-shift-control/fig-07.svg)

没有迟滞（1 次失败就摘、1 次成功就加回、10 s 间隔）时每小时切换 180.0 次；对称的 3/3 门槛 25.7 次，平均每 140 s 一次；在加回前加 300 s 驻留，降到 12.4 次；ALB 默认的 2/5 门槛、30 s 间隔是 3.5 次，再加 600 s 驻留是 2.7 次。这两行同时把检查间隔从 10 s 放宽到 30 s，降幅里约 3 倍来自间隔本身：同样用 10 s 间隔，2/5 门槛是每小时 10.6 次，再加 600 s 驻留是 5.6 次。驻留只延长切回这一侧，切走一侧的检测时间由间隔乘失败门槛决定：3/3 加驻留仍是 30 s，2/5 门槛在 10 s 间隔下是 20 s，在 30 s 间隔下是 60 s，比 3/3、10 s 慢 30 s。代价是原区真的恢复以后，要多等几分钟才切回。

### 4.2 死区与阻尼：小的调整不做，大的调整不做满

自动调度的切流控制器每个周期都在算目标分配，它面对的是两种噪声：流量本身的波动，以及负载与利用率之间线性模型的误差。Taiji 用两层保护防止不必要的振荡：调整量小于最小切流量（论文举的例子是不到 1% 的流量）时跳过，因为这种小调整价值不大却会引起振荡；再用一个阻尼系数，每次只走向目标的 80%，因为线性模型不完美，精确切到目标可能过冲[[4]](https://doi.org/10.1145/3341301.3359655)。

阻尼的效果可以直接算：每个周期剩余差距乘 0.2，1 个周期后剩 20%，2 个周期后剩 4%，3 个周期后剩 0.8%，低于 1% 的死区就停下，按 5 分钟一个周期是 15 分钟。在模型准确时，阻尼让收敛多花了两个周期；在模型偏差 20% 时，阻尼避免了第一个周期就越过目标，再在下一个周期反向修正。多控制器互扰和阻尼的一般讨论见 [CTL-04](./04-oscillation-stability.md)。

### 4.3 摘除上限与全部不健康时的退路

自动切流的最坏情况是信号共模失效：所有区域的健康检查同时变坏，可能是检查器自己出了问题，也可能是所有区域共同依赖的东西坏了。这时如果照单摘除，就会把全部容量都摘掉。几种现成的护栏：

- 按比例停手。GCP 的自动排空只在被判为可排空的后端占全部后端的比例低于 50% 时才动作[[7]](https://cloud.google.com/load-balancing/docs/service-lb-policy)。
- 恐慌阈值。Envoy 集群里可用主机比例低于恐慌阈值（默认 50%）时，忽略健康状态，在所有主机之间分配流量，或者全部拒绝（可配置），用来避免主机故障随负载上升在集群里级联[[27]](https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/load_balancing/panic_threshold)。
- 全部不健康视为全部健康。Route 53 的一组记录里如果没有一条健康，它没有依据选哪一条，于是把这组记录全部视为健康，照常返回[[28]](https://docs.aws.amazon.com/Route53/latest/DeveloperGuide/health-checks-how-route-53-chooses-records.html)。
- 限制摘除速率。AWS 在 2025-10-20 事故复盘里列出的整改是给 NLB 加速率控制机制：健康检查失败导致可用区故障转移时，限制单个 NLB 可以摘除的容量[[8]](https://aws.amazon.com/message/101925/)。完整经过见第 5.2 节。

这些护栏的共同点是承认传感器会错：当传感器报告大部分容量都坏了时，控制器更可能面对的是传感器自己的问题，继续执行的代价比停手大。速率护栏的一般设计见 [CTL-12](./12-reconcile-automation-blast-radius.md)。

### 4.4 切回前的检查与演练

把前三节合起来，切回控制器是一串放行条件：

![切回要过四道关，任何一道不过就停在当前比例](assets/20-global-traffic-shift-control/fig-08.svg)

第一道，原区的健康信号连续达标一段时间（例如 GCP 自动恢复要求的 60 s），而不是一次成功就算。第二道，容量检查：ARC 在自动切流结束时对负载均衡资源做容量检查，看各可用区的健康主机数是否均衡，不通过就不切回；Auto Scaling 组的健康主机总数是否达到期望容量，是文档里演练容量检查的另一项[[26]](https://docs.aws.amazon.com/r53recovery/latest/dg/arc-zonal-autoshift.how-it-works.capacity-check.html)。第三道，小流量预热：按 2.2 节的模型，第一步只放回源余量允许的量（示意值 11.6%）。第四道，分步放量，每步的利用率增幅有上限（Taiji 的 0.04），等待时间长于执行时延。全量之后保留再次切走的能力，并记录这次切回的实际用时。

切回路径平时很少走，所以要靠演练保持可用。ARC 每周为开启自动切流的资源安排一次约 30 分钟的演练切流，演练期间如果客户配置的告警进入 ALARM 状态，演练就被中断[[29]](https://docs.aws.amazon.com/r53recovery/latest/dg/arc-zonal-autoshift.how-it-works.scheduled-practice-runs.html)；Maelstrom 在 Facebook 运行 4 年，跑过数百次切流演练，参与缓解了 100 多次灾难，最早的切流演练要 10 多个小时，而且多次中断[[3]](https://www.usenix.org/system/files/osdi18-veeraraghavan.pdf)。演练的设计见 [SRE-16](https://zyaochen.github.io/sre-runbook/16-chaos-drills/)。

## 第 5 章 · 典型故障与公开事故：共模信号、健康检查翻转与恢复期放量

三起事故的复盘都没有把切流写成控制器，下面按原文的经过读，再对照第 1–4 章。本书其他篇已有的相关案例只简述：Google Compute Engine 2016-04-11 的配置推送让站点逐个停止通告 IP 段，Anycast 的冗余把前面的撤回掩盖了，直到最后一个站点收到配置才全网中断，完整经过见 [CTL-13](./13-config-push-poison-pill.md) 第 5.1 节；Facebook Altoona 恢复期流量回灌叠加服务器同时启动造成的功率浪涌，见 [CTL-17](./17-power-capping-control.md) 第 5.1 节。

### 5.1 【公开事故】Facebook 2021-10-04：每个站点的撤路由判断同时成立，恢复时不敢一次全开

触发和扩散的完整经过见 SRE-RunBook 的 [SRE-13](https://zyaochen.github.io/sre-runbook/13-traffic-failover/) 第 9.1 节，这里只用到一句：一次评估骨干网容量的维护命令断开了全部骨干连接，而权威 DNS 服务器连不上数据中心时会撤销自己的 BGP 通告，所有站点同时判定自己不健康、一起撤销，DNS 服务器还在运行，外部却已不可达[[30]](https://engineering.fb.com/2021/10/05/networking-traffic/outage-details/)。

恢复阶段是本篇主题的一个直接例子。骨干网连通恢复以后，Facebook 写道，他们知道一次性把服务全部打开可能因为流量激增引发新一轮崩溃；单个数据中心报告的功耗下降在几十兆瓦的量级，突然反转这样的功耗下降，可能让从电气系统到缓存的一切都处于风险之中。他们靠长期进行的 storm 演练应对：演练里把一个服务、一个数据中心或整个区域下线，压测涉及的全部基础设施和软件；演练的经验让他们有信心把服务带回来、小心地管理不断增加的负载，最后服务较快恢复，没有出现新的全系统故障。博客也承认，此前从没有演练过全球骨干网下线的情形[[30]](https://engineering.fb.com/2021/10/05/networking-traffic/outage-details/)。

对照第 1–4 章：

- 撤路由规则是一个本地控制器，传感器是能否连上数据中心。这个信号对单个站点故障有效，对骨干网整体故障是共模的，所有站点同时得出同一个结论，执行器（撤通告）的作用范围就从一个站点变成了全部站点。4.3 节的护栏（比例上限、全部不健康时保持原状）正是针对这种情形；按 [SRE-13](https://zyaochen.github.io/sre-runbook/13-traffic-failover/) 第 9.1 节的说法，这是一次没有下限的全体误判。
- 恢复期的放量要同时顾及三处风险：流量激增引发新一轮崩溃，功耗骤增冲击电气系统，缓存被突然压上负载。复盘只给出几十兆瓦这个量级，没有给出放量的步长和用时，本文不推断。
- storm 演练对应 4.4 节的切回演练：演练覆盖到的路径恢复得快，没覆盖到的（全球骨干网下线）要靠临场判断。

### 5.2 【公开事故】AWS us-east-1 2025-10-20：健康检查好坏交替，DNS 摘除与加回来回翻转

这起事件从 10 月 19 日 23:48（PDT）持续到 10 月 20 日 14:20，共 14 小时 32 分钟，触发是 DynamoDB DNS 管理系统里一个潜伏的竞态条件，它给区域端点留下了一条错误的空 DNS 记录[[8]](https://aws.amazon.com/message/101925/)。触发与 EC2 的恢复过程见 [SRE-22](https://zyaochen.github.io/sre-runbook/22-cloud-also-fails/)，DNS Enactor 的竞态见 [CTL-12](./12-reconcile-automation-blast-radius.md) 第 2.3 节，这里只读复盘中 NLB 的部分。

NLB 用一个独立的健康检查子系统定期检查架构里的所有节点，把被判为不健康的节点移出服务。EC2 恢复过程中，负责传播网络状态的 Network Manager 积压了大量变更，从 6:21 开始传播时延上升，新启动的实例能起来，却暂时没有网络连通。健康检查子系统把这些网络状态还没传播完的新实例投入服务，于是在一些情况下，底层 NLB 节点和后端目标是健康的，健康检查却失败了，结果在失败与健康之间交替：NLB 节点和后端目标被从 DNS 中移除，下一次检查成功时又加回来。监控在 6:52 发现了这个问题。交替的检查结果抬高了健康检查子系统自身的负载，使它性能下降、检查延迟，进而触发了可用区级的自动 DNS 故障转移；对多可用区的负载均衡器，这意味着容量被移出服务，剩余健康容量不足以承载应用负载时，应用就出现连接错误[[8]](https://aws.amazon.com/message/101925/)。

9:36，工程师关掉了 NLB 的自动健康检查故障转移，让所有可用的健康节点和后端目标回到服务，连接错误随之解决；EC2 恢复后不久，14:09 重新启用了自动 DNS 健康检查故障转移。NLB 的影响窗口是 5:30 到 14:09，共 8 小时 39 分钟；从监控发现到关掉自动故障转移是 2 小时 44 分钟。整改里与本篇相关的一条：给 NLB 加速率控制机制，限制健康检查失败导致可用区故障转移时单个 NLB 能摘除的容量[[8]](https://aws.amazon.com/message/101925/)。同一份复盘还写到，从 7:04 开始，NLB 健康检查失败触发了实例终止，让 Lambda 的一部分内部系统容量不足[[8]](https://aws.amazon.com/message/101925/)。

对照第 1–4 章：

- 传感器失真：检查失败反映的是网络状态传播的积压，不是节点本身不健康。被摘除的容量里有健康的部分。
- 加回一侧看不到迟滞：复盘写的是节点被移出 DNS 后，下一次检查成功就回到服务，接近 4.1 节算例里切换最频繁的配置；复盘没有给出检查间隔和摘除门槛，所以本文不估计这次的翻转次数。
- 控制器加重了自己的传感器：翻转本身增加了检查子系统的负载，检查变慢后又触发了更大范围的可用区故障转移，形成了正反馈；复盘没有给出放大倍数，不能据此说回路增益大于 1。
- 止血手段是断开回路：关掉自动故障转移，让执行器停在全部在服务的状态，这和 4.3 节 Route 53 把全部不健康视为全部健康是同一个思路。整改里的速率控制，是把这条退路从人工操作变成执行器自带的上限。

### 5.3 【公开事故】Azure Front Door 2025-10-29：恢复期先手工放少数站点，再交回自动调度

Microsoft 的事后复盘（PIR，Tracking ID YKYN-BWZ）写明，10 月 29 日 15:41 UTC 到 10 月 30 日 00:05 UTC，使用 Azure Front Door 和 Azure CDN 的客户与 Microsoft 服务出现连接超时和 DNS 解析问题[[9]](https://azure.status.microsoft/en-us/status/history/?trackingId=YKYN-BWZ)。触发是一组跨两个控制面版本的客户配置变更生成了不兼容的元数据，数据面异步处理这份元数据时崩溃；配置保护系统按阶段推进、每阶段等约一分钟，崩溃在约五分钟后才异步出现，配置因此通过了保护并传播到大部分边缘站点，最后已知良好（LKG）快照也被更新成了这份配置。15:45 影响扩散到全球所有边缘站点，托管在边缘站点上的 AFD 内部 DNS 服务也受影响[[9]](https://azure.status.microsoft/en-us/status/history/?trackingId=YKYN-BWZ)。推送和 LKG 的问题属于 [CTL-13](./13-config-push-poison-pill.md) 的主题，这里只读恢复阶段。

![Azure Front Door 先手工放少数站点，1 h 50 min 后才交回自动调度](assets/20-global-traffic-shift-control/fig-09.svg)

团队没有回滚到被污染的 LKG，而是手工从最新的 LKG 里删掉有问题的配置，17:30 阻止所有客户配置传播到数据面，17:40 开始向全球部署修正后的 LKG，17:50 所有边缘站点都拿到了它，开始逐步重新加载。复盘写道，恢复需要在每个边缘站点重新加载全部客户配置，并逐步重新平衡流量，避免边缘站点回到服务时出现过载；这种有意的分阶段恢复是稳定系统、恢复规模并确保问题不再出现所必需的。18:30，AFD 的 DNS 服务器恢复，团队开始手工把流量重新平衡到少数健康的边缘站点，客户开始看到可用性改善；20:20，足够多的边缘站点已经恢复，切换到自动流量管理；00:05 可用性和时延回到事故前水平[[9]](https://azure.status.microsoft/en-us/status/history/?trackingId=YKYN-BWZ)。

按复盘时间线算：从开始到手工放流 2 小时 49 分钟，手工阶段 1 小时 50 分钟，交回自动调度以后又过了 3 小时 45 分钟才完全恢复，全程 8 小时 24 分钟。整改里与恢复相关的两条：利用本地客户配置缓存把数据面恢复时间从约 4.5 小时缩短到约 1 小时（已完成），下一步目标是约 10 分钟[[9]](https://azure.status.microsoft/en-us/status/history/?trackingId=YKYN-BWZ)。

对照第 1–4 章：

- 恢复期放弃了自动调度。站点少、状态不明时，自动调度的模型假设（各站点都健康、容量可估）不成立，手工把流量放到少数确认健康的站点，相当于用人做了一个步长很小、每步都核对的控制器。复盘没有写手工阶段的步长和判据，本文不推断。
- 交回自动的条件是足够多的边缘站点已经恢复，对应 4.4 节的容量检查：自动控制器只在它的假设重新成立后才接管。
- 4.5 小时到 1 小时的整改缩短的是 1.2 节里的生效时间（重新加载配置），放量本身仍然要按目标站点的状态分步。

### 5.4 【示意】灰色故障下自动切回来回翻转，每次翻转都是一次重连风暴

以下为按机制构造的示意场景，数字为算例。

一个服务部署在两个区域，用 DNS 健康检查做自动故障转移，检查间隔 10 s，连续 3 次失败切走、连续 3 次成功切回，没有驻留时间。A 区出现灰色故障：一部分请求超时，健康检查约一半时间失败。按 4.1 节的算例，这个配置平均每小时切换 25.7 次，每 140 s 一次。

每次切换都把 A 区的流量推到 B 区，再拉回来。A 区有 200 万条长连接，客户端断线后在 1 s 内重连，到达速率是目标区建连能力的 50 倍；还没等这一波握手完成，下一次切换又来了。B 区的缓存在 A 区流量来回进出之间一直处在预热的前半段，回源维持在高位。值班人员看到的是两个区都在报错，很难判断哪一个是源头。

止血顺序：先冻结自动切回，把流量固定在 B 区（4.3 节的退路）；客户端重连改成带抖动，窗口不小于 50 s；B 区按 2.2 节的反馈放量逐步接住 A 区流量。修复后，切回改用不对称门槛加驻留（例如 2/5 门槛、30 s 间隔、600 s 驻留，每小时 2.7 次），切回前做容量检查，并且每步不超过回源余量。

## 第 6 章 · Runbook：切走、观察、切回

以下阈值是起点建议，按服务的基线调整。示例命令里的域名、资源 ID 和端口都是占位符。

- [ ] **1. 先确认目标区的余量**：按 $`u \cdot N/(N-1)`$ 算疏散后各区利用率，超过 0.8 则先扩容或先降级再切；同时记下目标区数据库的当前回源和容量，算出回源余量。
- [ ] **2. 确认切流执行器可用**：执行器依赖的控制面（DNS API、配置下发）是否也在故障域里。依赖控制面的执行器换成事先配好的、由健康检查驱动的路径，或准备好不经控制面的手工路径。
- [ ] **3. 定第一步步长**：`python3 -c 'cap=12000; own=5000; h=0.0; print(round((0.9*cap-own)/(1-h)))'`，`h` 用目标区对这批流量的实测命中率（未知时取 0）。输出就是第一步最多能放的 req/s；超过它则拆成更多步。
- [ ] **4. 定步间等待时间**：等待 ≥ 执行长尾 + 指标窗口 + 命中率爬过陡峭段的时间；用 DNS 切流时不少于 TTL 加 30 s 的客户端缓存，再加 1 个指标窗口。
- [ ] **5. 用旧区的实际流量确认执行进度**：`dig +noall +answer example.com @<各公共解析器>` 看各解析器返回的记录和剩余 TTL；旧区入口 `ss -Htn state established '( sport = :443 )' | wc -l` 看连接数。改记录 10 分钟后旧区仍有超过 10% 的请求，则排查长连接和不守 TTL 的客户端，计划内切流可以分批发 GOAWAY 或分批重启。
- [ ] **6. 看目标区的冷启动指标**：每一步之后看命中率、回源速率、新建连接速率和 TLS 握手错误。回源超过数据库容量的 90%，或新建连接超过建连能力，则停在当前比例，等命中率回升后再走下一步。
- [ ] **7. 看健康检查是否在翻转**：`aws route53 get-health-check-status --health-check-id <id>`、`aws elbv2 describe-target-health --target-group-arn <arn>`、`gcloud compute backend-services get-health <name> --global`，Envoy 用 `curl -s localhost:9901/clusters | grep health_flags`。同一目标 10 分钟内状态变化超过 3 次，按传感器失真处理：先冻结自动切换，再查检查器本身。
- [ ] **8. 检查摘除比例**：被摘除或排空的容量超过全部容量的 50% 时，暂停自动摘除，按「全部不健康视为全部健康」的思路保留容量，并确认 Envoy 是否已进入恐慌阈值。
- [ ] **9. 客户端重连加抖动**：确认客户端重连和重试使用带抖动的退避；抖动窗口 ≥ 待迁移连接数 ÷ 目标区建连能力（示意 200 万 ÷ 40,000 = 50 s）。
- [ ] **10. 切回前过四道关**：原区健康信号连续达标 ≥ 60 s（或你配置的驻留时间）；各区健康容量均衡（AWS 用 `aws arc-zonal-shift list-autoshifts` 和 `list-zonal-shifts` 查看自动切流和手工切流的状态）；第一步按第 3 条重新算；之后每步利用率增幅不超过上限（Taiji 的生产值是每 5 分钟 0.04，上限要用自己的灵敏度测试定）或回源余量允许的量。
- [ ] **11. 给切回设迟滞**：切回门槛高于切走门槛（例如 2 次失败切走、5 次成功切回），加 5–10 分钟驻留；调整量小于 1% 不执行，每次只走目标的 80%。GCP 后端可用 `gcloud compute backend-services update-backend <name> --instance-group=<ig> --instance-group-zone=<zone> --capacity-scaler=0.2 --global`（实例组是区域级的就改用 `--instance-group-region`） 这类命令按比例逐步放回。
- [ ] **12. 复盘记录四个数**：检测、决策、下发、生效四段各用了多久；每一步的步长和等待时间；回源和建连的峰值相对容量的倍数；切回比切走慢了多少。下一次演练用这些数作为步长和等待时间的初值。

## 延伸阅读

- 📎 [CTL-01｜控制论底座｜反馈回路解剖：传感、控制器与执行器，时延、增益、死区与迟滞](./01-feedback-loop-anatomy.md)：回路要素、死区与迟滞的一般定义，第 4 章的切回门槛是它的特例。
- 📎 [CTL-03｜控制论底座｜亚稳态故障：触发与维持效应、迟滞环、重试放大与恢复所需的降载深度](./03-metastable-failures.md)：冷缓存回源超时为什么会锁住系统，恢复时的逐级放量。
- 📎 [CTL-04｜控制论底座｜控制器振荡与稳定性：采样周期、PID 与积分饱和、抖动抑制与多控制器互扰](./04-oscillation-stability.md)：阻尼与采样周期的一般讨论。
- 📎 [CTL-08｜过载与准入｜熔断与异常摘除的动态行为：半开探测、恢复振荡、摘除上限与负载均衡联动](./08-circuit-breaker-outlier.md)：主机级的摘除上限、恐慌阈值与慢启动。
- 📎 [CTL-09｜伸缩与编排｜自动扩缩控制环：HPA 算法与稳定窗口、KEDA 事件驱动、节点扩缩时延与冷启动](./09-autoscaling-loops.md)：目标区扩容的时延构成，Spotify 恢复期的登录惊群。
- 📎 [CTL-10｜伸缩与编排｜预测式扩缩与容量缓冲：预测误差、提前量、缓冲量算术与预测失效时的回退](./10-predictive-scaling-headroom.md)：为切流预置多少容量。
- 📎 [CTL-12｜伸缩与编排｜协调循环与自动化爆炸半径：选主、reconcile 风暴、级联驱逐与速率护栏](./12-reconcile-automation-blast-radius.md)：自动化的速率护栏与过快过广熔断。
- 📎 [CTL-13｜变更控制｜配置秒级推送与毒丸防护：分阶段推送、配置校验、最后已知良好版本与全局开关](./13-config-push-poison-pill.md)：逐站点撤回被 Anycast 冗余掩盖的完整案例。
- 📎 [SRE-13｜韧性｜流量调度与故障切换：DNS、Anycast、全局负载均衡与切流](https://zyaochen.github.io/sre-runbook/13-traffic-failover/)：切流的指挥流程、每层生效时间与疏散前的容量核对。
- 📎 [SRE-16｜韧性｜演练与混沌工程：从 game day 到持续验证](https://zyaochen.github.io/sre-runbook/16-chaos-drills/)：切流与切回演练怎么设计。
- 📎 [NET-11｜多数据中心｜互联网边界与全局调度：自治系统、Peering、BGP 劫持泄露、Anycast 与 GSLB](https://zyaochen.github.io/sre-network/11-internet-bgp-anycast/)：Anycast、GSLB 和 BGP 的机制。
- 📎 [NET-12｜多数据中心｜多活与跨地域网络：光速时延下限、同城双活、异地单元化与流量逃逸](https://zyaochen.github.io/sre-network/12-multi-dc-ha/)：跨地域切流的网络时延与各层撤回时间。
- 📎 [DATA-14｜缓存与流存储｜内存缓存高可用：Redis 单线程阻塞、大 Key/热 Key、穿透击穿雪崩、fork 写时拷贝与槽迁移](https://zyaochen.github.io/sre-data/14-redis-cache-anomalies/)：缓存击穿、雪崩与回源保护的工程细节。

## 参考文献

[1] Netflix Technology Blog. Project Nimble: Region Evacuation Reimagined (2018) [https://netflixtechblog.com/project-nimble-region-evacuation-reimagined-d0d0568254d4](https://netflixtechblog.com/project-nimble-region-evacuation-reimagined-d0d0568254d4)

[2] AWS. Amazon Route 53 Developer Guide: How Amazon Route 53 determines whether a health check is healthy (2026) [https://docs.aws.amazon.com/Route53/latest/DeveloperGuide/dns-failover-determining-health-of-endpoints.html](https://docs.aws.amazon.com/Route53/latest/DeveloperGuide/dns-failover-determining-health-of-endpoints.html)

[3] Kaushik Veeraraghavan, Justin Meza, Scott Michelson, Sankaralingam Panneerselvam, Alex Gyori, David Chou, Sonia Margulis, Daniel Obenshain, Shruti Padmanabha, Ashish Shah, Yee Jiun Song, Tianyin Xu. Maelstrom: Mitigating Datacenter-level Disasters by Draining Interdependent Traffic Safely and Efficiently. USENIX OSDI (2018) [https://www.usenix.org/system/files/osdi18-veeraraghavan.pdf](https://www.usenix.org/system/files/osdi18-veeraraghavan.pdf)

[4] David Chou, Tianyin Xu, Kaushik Veeraraghavan, Andrew Newell, Sonia Margulis, Lin Xiao, Pol Mauri Ruiz, Justin Meza, Kiryong Ha, Shruti Padmanabha, Kevin Cole, Dmitri Perelman. Taiji: Managing Global User Traffic for Large-Scale Internet Services at the Edge. ACM SOSP (2019) [https://doi.org/10.1145/3341301.3359655](https://doi.org/10.1145/3341301.3359655)

[5] Celso Martinho, Tom Strickx. Understanding how Facebook disappeared from the Internet. Cloudflare Blog (2021) [https://blog.cloudflare.com/october-2021-facebook-outage/](https://blog.cloudflare.com/october-2021-facebook-outage/)

[6] AWS. Elastic Load Balancing: Health checks for Application Load Balancer target groups (2026) [https://docs.aws.amazon.com/elasticloadbalancing/latest/application/target-group-health-checks.html](https://docs.aws.amazon.com/elasticloadbalancing/latest/application/target-group-health-checks.html)

[7] Google Cloud. Cloud Load Balancing: Advanced load balancing optimizations / service load balancing policies (2026) [https://cloud.google.com/load-balancing/docs/service-lb-policy](https://cloud.google.com/load-balancing/docs/service-lb-policy)

[8] AWS. Summary of the Amazon DynamoDB Service Disruption in the Northern Virginia (US-EAST-1) Region (2025) [https://aws.amazon.com/message/101925/](https://aws.amazon.com/message/101925/)

[9] Microsoft Azure. Post Incident Review (PIR) - Azure Front Door - Connectivity issues across multiple regions, Tracking ID YKYN-BWZ (2025) [https://azure.status.microsoft/en-us/status/history/?trackingId=YKYN-BWZ](https://azure.status.microsoft/en-us/status/history/?trackingId=YKYN-BWZ)

[10] Piotr Lewandowski. Site Reliability Engineering, Chapter 19: Load Balancing at the Frontend (online edition, 2016) [https://sre.google/sre-book/load-balancing-frontend/](https://sre.google/sre-book/load-balancing-frontend/)

[11] P. Mockapetris. RFC 1035: Domain Names - Implementation and Specification (1987) [https://www.rfc-editor.org/rfc/rfc1035](https://www.rfc-editor.org/rfc/rfc1035)

[12] OpenJDK. jdk21u source: sun/net/InetAddressCachePolicy.java (2026) [https://github.com/openjdk/jdk21u/blob/master/src/java.base/share/classes/sun/net/InetAddressCachePolicy.java](https://github.com/openjdk/jdk21u/blob/master/src/java.base/share/classes/sun/net/InetAddressCachePolicy.java)

[13] AWS. Application Recovery Controller Developer Guide: How a zonal shift works (2026) [https://docs.aws.amazon.com/r53recovery/latest/dg/arc-zonal-shift.how-it-works.html](https://docs.aws.amazon.com/r53recovery/latest/dg/arc-zonal-shift.how-it-works.html)

[14] Giovane C. M. Moura, John Heidemann, Ricardo de O. Schmidt, Wes Hardaker. Cache Me If You Can: Effects of DNS Time-to-Live. ACM IMC (2019) [https://ant.isi.edu/~johnh/PAPERS/Moura19b.pdf](https://ant.isi.edu/~johnh/PAPERS/Moura19b.pdf)

[15] D. Lawrence, W. Kumari, P. Sood. RFC 8767: Serving Stale Data to Improve DNS Resiliency (2020) [https://www.rfc-editor.org/rfc/rfc8767](https://www.rfc-editor.org/rfc/rfc8767)

[16] M. Thomson, C. Benfield. RFC 9113: HTTP/2 (2022) [https://www.rfc-editor.org/rfc/rfc9113](https://www.rfc-editor.org/rfc/rfc9113)

[17] Google Cloud. Cloud Load Balancing: Backend services overview (2026) [https://cloud.google.com/load-balancing/docs/backend-service](https://cloud.google.com/load-balancing/docs/backend-service)

[18] Envoy Project. Load balancing: Priority levels (latest docs, 2026) [https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/load_balancing/priority](https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/load_balancing/priority)

[19] Mike Ulrich. Site Reliability Engineering, Chapter 22: Addressing Cascading Failures (online edition, 2016) [https://sre.google/sre-book/addressing-cascading-failures/](https://sre.google/sre-book/addressing-cascading-failures/)

[20] Rajesh Nishtala, Hans Fugal, Steven Grimm, Marc Kwiatkowski, Herman Lee, Harry C. Li, Ryan McElroy, Mike Paleczny, Daniel Peek, Paul Saab, David Stafford, Tony Tung, Venkateshwaran Venkataramani. Scaling Memcache at Facebook. USENIX NSDI (2013) [https://www.usenix.org/system/files/conference/nsdi13/nsdi13-final170_update.pdf](https://www.usenix.org/system/files/conference/nsdi13/nsdi13-final170_update.pdf)

[21] Marc Brooker. Exponential Backoff And Jitter. AWS Architecture Blog (2015) [https://aws.amazon.com/blogs/architecture/exponential-backoff-and-jitter/](https://aws.amazon.com/blogs/architecture/exponential-backoff-and-jitter/)

[22] AWS. Application Recovery Controller Developer Guide: When AWS starts and stops autoshifts (2026) [https://docs.aws.amazon.com/r53recovery/latest/dg/arc-zonal-autoshift.how-it-works.start-stop-auto.html](https://docs.aws.amazon.com/r53recovery/latest/dg/arc-zonal-autoshift.how-it-works.start-stop-auto.html)

[23] Envoy Project. Load balancing: Slow start mode (latest docs, 2026) [https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/load_balancing/slow_start](https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/load_balancing/slow_start)

[24] AWS. Amazon Route 53 Developer Guide: Values that you specify when you create or update health checks (2026) [https://docs.aws.amazon.com/Route53/latest/DeveloperGuide/health-checks-creating-values.html](https://docs.aws.amazon.com/Route53/latest/DeveloperGuide/health-checks-creating-values.html)

[25] Google Cloud. Cloud Load Balancing: Health checks overview (2026) [https://cloud.google.com/load-balancing/docs/health-check-concepts](https://cloud.google.com/load-balancing/docs/health-check-concepts)

[26] AWS. Application Recovery Controller Developer Guide: Capacity checks for practice runs (2026) [https://docs.aws.amazon.com/r53recovery/latest/dg/arc-zonal-autoshift.how-it-works.capacity-check.html](https://docs.aws.amazon.com/r53recovery/latest/dg/arc-zonal-autoshift.how-it-works.capacity-check.html)

[27] Envoy Project. Load balancing: Panic threshold (latest docs, 2026) [https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/load_balancing/panic_threshold](https://www.envoyproxy.io/docs/envoy/latest/intro/arch_overview/upstream/load_balancing/panic_threshold)

[28] AWS. Amazon Route 53 Developer Guide: How Amazon Route 53 chooses records when health checking is configured (2026) [https://docs.aws.amazon.com/Route53/latest/DeveloperGuide/health-checks-how-route-53-chooses-records.html](https://docs.aws.amazon.com/Route53/latest/DeveloperGuide/health-checks-how-route-53-chooses-records.html)

[29] AWS. Application Recovery Controller Developer Guide: When ARC schedules, starts, and ends practice runs (2026) [https://docs.aws.amazon.com/r53recovery/latest/dg/arc-zonal-autoshift.how-it-works.scheduled-practice-runs.html](https://docs.aws.amazon.com/r53recovery/latest/dg/arc-zonal-autoshift.how-it-works.scheduled-practice-runs.html)

[30] Santosh Janardhan. More details about the October 4 outage. Engineering at Meta (2021) [https://engineering.fb.com/2021/10/05/networking-traffic/outage-details/](https://engineering.fb.com/2021/10/05/networking-traffic/outage-details/)

---

上一篇：[CTL-19｜算力与流量护栏｜训练作业控制：慢节点检测、Checkpoint 间隔的 Young/Daly 公式与自动重启预算](./19-training-job-control.md) · [目录](./README.md) · 下一篇：[CTL-21｜索引｜控制面排障 Runbook 总表与控制器失效案例库](./21-control-runbook-index.md)
