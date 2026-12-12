# CTL-17｜算力与流量护栏｜功率封顶控制环：机柜与机房超额订阅、封顶时延与优先级降频

> **一句话**：超额订阅把「各台服务器的峰值不会同时出现」这条统计规律换成了多放的机器，功率封顶是它的安全阀：一条要在断路器或 UPS 撑不住之前把功率压回限值以下的反馈回路。设计这条回路要回答四个问题：信号有多旧，阈值放多高，先降谁的功率，控制器自己读不到数或失联时系统停在哪里。
>
> 🎯 **这篇文档解决什么问题**：线上有四个反直觉现象。超额订阅比例只从 20% 加到 30%，示意分布下封顶时间占比就从约 1% 升到 14%；阈值放在限值的 98% 可以和放在 90% 一样安全，前提是回路够快，RPP 层的回路从 3 s 拖到 30 s，阈值就要降到 88.9%；用 SIGSTOP 暂停低优先级任务 2 分钟，受影响任务的失败比例从 0.0007 升到 0.06，比留一点 CPU 份额的节流高一个数量级；同一型号的服务器有的被 11 个 `acpi_pad` 内核线程占满，监控上像是 CPU 很忙，实际是平台在要求操作系统闲置处理器以降低功耗；有的卸载这个模块后频率仍停在约 175 MHz。
>
> 使用方式：第 1 章讲超额订阅比例怎么定、封顶会多频繁；第 2 章讲封顶回路的时间预算和阈值；第 3 章讲服务器层执行器、降频的性能代价和优先级降频；第 4 章讲稳定性、多层协调和控制器自身的失效；第 5 章读两起公开事件和一个示意场景。值班排障可直接翻到第 6 章。文中公开资料核对于 2026 年 12 月。

## 导读 · 先给结论

- **超额订阅能做多大，由不能削减的那部分功率决定**：Google 把超额订阅比例写成 $`1/U - 1`$，$`U`$ 是要保住的那部分负载的峰值功率利用率；按全机群观测到的最大集群峰值利用率 85% 估算，至少能做到约 17%，只保住生产负载、而生产负载峰值不超过 80% 时可以做到 25%[[3]](https://research.google/pubs/data-center-power-oversubscription-with-a-medium-voltage-power-plane-and-priority-aware-capping/)。Fan 等人 2007 年的估算里，允许 1% 的时间处于封顶状态，Mapreduce 负载可多放的机器从 11.0% 升到 21.5%[[1]](https://research.google/pubs/power-provisioning-for-a-warehouse-sized-computer/)。
- **回路要跑赢断路器，更要跑赢功率爬升**：Dynamo 的叶子控制器每 3 s 采一次、上层每 9 s 采一次，控制动作加功率稳定的设计目标是 10 s，因为 MSB 过载约 5% 最快 2 分钟就会跳闸[[2]](https://research.facebook.com/publications/dynamo-facebooks-data-center-wide-power-management-system/)；Thunderbolt 按 5 s 做时延预算，5 s 内功率上涨不超过受保护限值的 2%，于是把高阈值放在 98%[[4]](https://www.usenix.org/conference/osdi20/presentation/li-shaohong)。
- **先降低优先级的负载，降不动的部分才是风险**：Dynamo 按服务分优先级组，从最低组开始分摊削减量[[2]](https://research.facebook.com/publications/dynamo-facebooks-data-center-wide-power-management-system/)；CapMaestro 的实机实验里，高优先级服务器在不分优先级时吞吐下降 18%，只在本地按优先级分配时下降 13%，按全局优先级分配时不下降[[7]](https://people.inf.ethz.ch/omutlu/pub/capmaestro-data-center-power-manager_hpca19.pdf)。
- **执行器决定副作用**：RAPL 能把 CPU 功率压到不限制时的 0.22，但压到最低时系统管理任务反应迟钝；SIGSTOP 2 分钟让受影响任务的失败比例到 0.06，乘数 0.01 的持续节流是 0.003，基线是 0.0007[[4]](https://www.usenix.org/conference/osdi20/presentation/li-shaohong)；Google 用 SIGSTOP 暂停非生产任务，恢复后通常约三分之一任务会死掉重调度[[3]](https://research.google/pubs/data-center-power-oversubscription-with-a-medium-voltage-power-plane-and-priority-aware-capping/)。
- **控制器最常见的坏法是看不见**：Thunderbolt 的表计和设施网络平均可用性约 99.9%，所以另做了不依赖功率读数的开环兜底[[4]](https://www.usenix.org/conference/osdi20/presentation/li-shaohong)；Flex 在生产中发现反复轮询 UPS 表计常常在长达 5 s 内拿到同一个值[[5]](https://doi.org/10.1109/ISCA52012.2021.00033)；Dynamo 在超过 20% 的服务器读不到功率时宣布聚合值无效、不动作、叫人[[2]](https://research.facebook.com/publications/dynamo-facebooks-data-center-wide-power-management-system/)。

本篇在全书四个维度里的位置：护栏与回退是主线，封顶就是超额订阅的护栏，失灵时的默认行为决定事故形态；信号与时延决定阈值能放多高；执行与爆炸半径对应降频幅度、受影响的任务范围和优先级；增益与稳定对应三段阈值、乘性降和分批解封。断路器、配电层级和机柜功率预算的物理面见 SRE-Facility 的 [FAC-03](https://zyaochen.github.io/sre-facility/03-rack-power-budget/)，本篇只讲控制器；加速卡自身的功耗墙和热降频见 [CTL-18](./18-gpu-power-thermal-throttling.md)。

控制器跟着配电层级分层。Dynamo 论文里的典型数据中心，每台 MSB 额定 2.5 MW，向下接 1.25 MW 的 SB、每行末端 190 kW 的 RPP，机柜电源架 12.6 kW[[2]](https://research.facebook.com/publications/dynamo-facebooks-data-center-wide-power-management-system/)。Dynamo 在 RPP 或 PDU 断路器上放叶子控制器、每 3 s 拉一次服务器功率，上层控制器每 9 s 拉一次，三段阈值的封顶阈值取限值的 99%；CapMaestro 在机柜一级按 A、B 两路分别封顶，控制周期 8 s[[7]](https://people.inf.ethz.ch/omutlu/pub/capmaestro-data-center-power-manager_hpca19.pdf)；最底层的执行器都在服务器上，RAPL 约 2 s 稳定。遥测一侧，卡脖子点的表计每 1 s 上报一次[[3]](https://research.google/pubs/data-center-power-oversubscription-with-a-medium-voltage-power-plane-and-priority-aware-capping/)，Dynamo 在服务器读数缺失超过 20% 时告警。

![封顶控制按配电层级分层，越往上采样越慢、管得越宽](assets/17-power-capping-control/fig-01.svg)

| 章节 | 回答的线上问题 | 核心机制 | 首选工具 |
|---|---|---|---|
| 第 1 章 · 超额订阅 | 能多放多少机器，封顶会多频繁 | $`1/U-1`$、群体峰值、封顶时间占比 | 历史功率分布、`calc/17.py` |
| 第 2 章 · 时间预算 | 回路多快才够，阈值放多高 | 设备耐受时间、端到端时延、功率爬升 | 回路时延分解、p99 功率波动 |
| 第 3 章 · 执行器与优先级 | 在哪一层动手，先降谁，代价多大 | RAPL、DVFS、cgroup 带宽、暂停与关机；优先级组 | `powercap` sysfs、`ipmitool dcmi`、Redfish |
| 第 4 章 · 稳定与失效 | 控制器会不会振荡，读不到数时怎么办 | 三段阈值、分批解封、多层协调、开环兜底 | 阈值配置、遥测新鲜度 |
| 第 5 章 · 公开事件 | 真实系统里封顶回路长什么样 | 恢复期浪涌、平台降功耗请求卡住 | 论文与公开工单原文 |
| 第 6 章 · Runbook | 值班时先查什么 | 12 条检查项 | 命令与阈值 |

## 第 1 章 · 超额订阅：拿统计换机器，拿封顶兜底

能多放多少机器，取决于峰值里有多少能被削掉，封顶控制器决定的是这个「能削掉」是否真的兑现。

### 1.1 峰值不同时出现，所以能多放机器

铭牌功率远高于实测峰值、群体峰值又低于单机峰值之和，这两层保守在 [FAC-03](https://zyaochen.github.io/sre-facility/03-rack-power-budget/) 第 3 章已经逐项算过。对控制器来说，关键是同时性随层级变化。Dynamo 论文用一个机房模块约 3 万台服务器 6 个多月、每 3 s 一个点的功率数据统计过：机柜层在不同时间窗内最坏的功率波动是 10% 到 50%，MSB 层只有 1% 到 6%，层级越高，负载相互抵消得越多[[2]](https://research.facebook.com/publications/dynamo-facebooks-data-center-wide-power-management-system/)。Google 的 MVPP 论文把这件事写成了超额订阅比例（oversubscription ratio，OSR）的上限[[3]](https://research.google/pubs/data-center-power-oversubscription-with-a-medium-voltage-power-plane-and-priority-aware-capping/)：

$$\text{OSR} = \frac{1}{U} - 1$$

$`U`$ 是功率利用率，即实际功率与全部已部署设备理论峰值之比。取哪一部分负载的峰值，决定了三种做法：

- 用配电单元下全部负载的峰值：最保守，不封顶也安全。
- 把电力域从 PDU 扩大到整个集群：负载复用更充分。按全机群最大集群利用率 85% 估算，至少能做到 17%（$`1/0.85-1`$ 算出 17.6%）。
- 只保证生产负载：非生产负载在封顶时暂停。论文观测到单个集群生产负载利用率最高约 80%，于是把 MVPP 的初始 OSR 定在 25%；生产负载峰值不超过 60% 的场景可以到约 66%；生产负载 99.99 分位利用率最低的集群是 50.7%，对应 97%。

论文提到，Google 第一代封顶架构只能做到个位数的 OSR，新架构在生产中做到 25% 或更高[[3]](https://research.google/pubs/data-center-power-oversubscription-with-a-medium-voltage-power-plane-and-priority-aware-capping/)。其他公开数字可以对照：Thunderbolt 部署后做到 9% 到 25%[[4]](https://www.usenix.org/conference/osdi20/presentation/li-shaohong)；Dynamo 让其中一个数据中心在同样的供电限值下多放了 8% 的服务器[[2]](https://research.facebook.com/publications/dynamo-facebooks-data-center-wide-power-management-system/)；Azure 的公有云场景看不到虚拟机里跑的是什么，论文靠预测虚拟机是否面向用户，在评估中把超额订阅从对照做法的 6% 提到 12%[[6]](https://www.usenix.org/conference/atc21/presentation/kumbhare)。差距来自 $`U`$ 取的是哪部分负载，以及控制器能不能只动不重要的那部分。

### 1.2 安全阀的价值：封顶 1% 的时间换来多少机器

Fan、Weber 与 Barroso 在 2007 年的论文里用半年的功率估算数据模拟了封顶的收益[[1]](https://research.google/pubs/power-provisioning-for-a-warehouse-sized-computer/)：

| 负载 | 不封顶可多放 | 封顶 1% 的时间 | 封顶 2% 的时间 |
|---|---|---|---|
| Mapreduce | 11.0% | 21.5% | 23.8% |
| 三种负载混合 | 17.1% | 21.7% | 23.5% |
| 真实数据中心 | 39.1% | 44.7% | 46.0% |

论文的判断是，收益明显但不大，1% 已经拿到大部分好处，2% 只多一点；负载混合以后，同时冲高的概率本来就低，封顶的相对收益也变小。Websearch 和 Webmail 单独跑时没有计入封顶收益，因为它们是在线服务，峰值时可能没有削减余地[[1]](https://research.google/pubs/power-provisioning-for-a-warehouse-sized-computer/)。

同一张表还给出了封顶区间：Mapreduce 在 1% 的设定下每月约 21.0 次、平均每次 20.5 min，乘起来 430.5 min，约等于 30 天里 432 min 的 1%；真实数据中心每月约 9.0 次、平均 47.9 min。论文认为少而长的区间更好，因为每次进出封顶都有损失；封顶最大的好处是放宽了上线前精确刻画负载的要求，在负载行为意外变化时充当安全阀[[1]](https://research.google/pubs/power-provisioning-for-a-warehouse-sized-computer/)。

### 1.3 触发封顶的概率：按功率分布估一个量级（示意）

以下为示意参数，用来说明超额订阅比例和封顶频率的关系。设某个电力域的功率利用率服从均值 0.70、标准差 0.05 的正态分布；超额订阅比例为 $`r`$ 时，受保护限值折算成利用率是 $`1/(1+r)`$，控制器在限值的 98% 处开始封顶：

$$P(\text{封顶}) = P\!\left(U > \frac{0.98}{1+r}\right)$$

超额订阅 10% 时，封顶阈值在 0.891，封顶时间只占 0.007%，每月约 3 min；15% 时 0.12%；20% 时阈值降到 0.817，封顶时间占 0.98%，每月约 424 min，相当于 Fan 等人说的 1%；25% 时 4.65%；30% 时 14.08%。

![超额订阅从 20% 加到 30%，封顶时间占比从 0.98% 升到 14.08%](assets/17-power-capping-control/fig-02.svg)

正态分布尾部很薄，阈值每往分布中心挪一点，封顶时间成倍增长。实际分布的尾部通常更厚，还有日周期，所以生产中直接拿历史功率序列来算：Google 用真实集群的功率时间序列做时域蒙特卡洛仿真[[3]](https://research.google/pubs/data-center-power-oversubscription-with-a-medium-voltage-power-plane-and-priority-aware-capping/)；Azure 把历史机箱功率从高到低排序，逐个候选预算检查封顶事件频率是否超过约定（例如非关键虚拟机不超过 1%），选出最低预算后再加一个缓冲（例如 10%）[[6]](https://www.usenix.org/conference/atc21/presentation/kumbhare)。

这个估算只回答「多常封顶」。会不会出事，还取决于封顶时能削掉多少：只有可削减部分足够大，封顶才能把功率拉回来。Thunderbolt 把这个前提写成一条不等式：豁免任务的 CPU 功率、机器空载功率和制冷等不受控的用电之和，任何时刻都要低于受保护限值；他们特意把超额订阅比例定在这条线以内，并持续监控和预测不可削减功率的占比[[4]](https://www.usenix.org/conference/osdi20/presentation/li-shaohong)。

## 第 2 章 · 封顶时延：回路要跑赢断路器，也要跑赢功率爬升

封顶控制器的时间预算从被保护设备倒推：设备能在过载下撑多久，回路就要在这之前把功率压下去；设备撑得越久，阈值越可以贴近限值，但也有系统选择不动用这段余量。

### 2.1 被保护设备给出的时间上限

断路器按反时限曲线跳闸，过载越小撑得越久，曲线和降额的细节见 [FAC-03](https://zyaochen.github.io/sre-facility/03-rack-power-budget/) 第 2 章。各系统论文给出的设备耐受时间和回路时延如下：

- Dynamo：MSB 过载约 5% 时最快 2 分钟跳闸，系统要在 2 分钟内发出封顶命令并让功率稳定，设计目标是 10 s[[2]](https://research.facebook.com/publications/dynamo-facebooks-data-center-wide-power-management-system/)。10 s 只用掉 120 s 的 8.3%。
- CapMaestro：双路 30 A 供电时，不封顶每相平时只能带 12 A（40%），一路失电后另一路到 24 A，即 80%；有了封顶，每路平时带到 80%，一路失电时另一路到 160%。论文引用的 UL 489 断路器在 160% 负载下至少 30 s 才跳，它的回路是 8 s 控制周期加节点管理器 6 s 生效，最多 14 s，占 30 s 的 46.7%[[7]](https://people.inf.ethz.ch/omutlu/pub/capmaestro-data-center-power-manager_hpca19.pdf)。
- Flex：一台 UPS 退出后，其余 UPS 最坏带载 133%，只能撑 10 s，所以端到端时延上限是 10 s；生产中 99.9 分位的数据时延低于 1.5 s，动作时延约 2 s，合计 3.5 s，占 35%[[5]](https://doi.org/10.1109/ISCA52012.2021.00033)。
- Azure 机箱：BMC 用 RAPL 通常在 2 s 内把功率压到上限以下，论文写明按跳闸曲线，叶子级 PDU 在 2 s 内能承受很高的过载（例如 7 倍）[[6]](https://www.usenix.org/conference/atc21/presentation/kumbhare)。
- Thunderbolt 和 Google MVPP：都不动用过载区，把阈值放在受保护限值的 98%，预算分别是 5 s 和 4 s。Thunderbolt 的理由是断路器能撑多久难以预测，过载还会缩短设备寿命[[4]](https://www.usenix.org/conference/osdi20/presentation/li-shaohong)。

![封顶回路的端到端时延，要落在被保护设备撑得住的时间以内](assets/17-power-capping-control/fig-03.svg)

Flex 一行保护的是 UPS 和电池，论文写明配电柜、电缆和断路器的过载耐受一般更高[[5]](https://doi.org/10.1109/ISCA52012.2021.00033)。保护对象换了，时间预算可以差一个数量级，所以先确认回路保护的是哪一台设备。

### 2.2 端到端时延拆成四段

一次封顶从功率越限到功率稳定，依次经过四段（决策本身的计算可以忽略）：

1. 测量与上报。Google MVPP 用的表计能在亚秒级测量，但通过网络稳定上报只能每秒一次，封顶服务也每秒轮询一次，所以按 2 s 预算读表时延[[3]](https://research.google/pubs/data-center-power-oversubscription-with-a-medium-voltage-power-plane-and-priority-aware-capping/)。
2. 聚合。Dynamo 的断路器只能分钟级采样，而且控制器要知道每台服务器的功率才能决定封谁，所以叶子控制器每 3 s 向几百到一千台服务器拉一次功率，断路器读数只用来校验总和[[2]](https://research.facebook.com/publications/dynamo-facebooks-data-center-wide-power-management-system/)；Thunderbolt 改为直接读安装在 PDU 或中压电力平面这些「卡脖子点」上的表计，省掉聚合，也就避开了时间不对齐和部分采集失败的问题[[4]](https://www.usenix.org/conference/osdi20/presentation/li-shaohong)。
3. 下发。Google MVPP 把封顶服务按约 2 MW 一片分片，预先分配 RPC 桩的内存、保持到所有节点控制器的热 TCP 连接，通知到全部机器不到 100 ms，节点上暂停任务也不到 100 ms[[3]](https://research.google/pubs/data-center-power-oversubscription-with-a-medium-voltage-power-plane-and-priority-aware-capping/)。
4. 执行器生效与功率稳定。Dynamo 实测从发出 RAPL 命令到目标服务器生效并稳定约 2 s[[2]](https://research.facebook.com/publications/dynamo-facebooks-data-center-wide-power-management-system/)；CapMaestro 经 IPMI 下发给节点管理器后 6 s 内进入上限[[7]](https://people.inf.ethz.ch/omutlu/pub/capmaestro-data-center-power-manager_hpca19.pdf)。

通常最慢的是第 1 段和第 4 段。Google MVPP 平均响应远低于 2 s，时间主要花在等表计遥测上，按 4 s 预算是为了覆盖网络尾时延；慢或不响应的机器不要紧，因为暂停全部低优先级任务通常削得比需要的多[[3]](https://research.google/pubs/data-center-power-oversubscription-with-a-medium-voltage-power-plane-and-priority-aware-capping/)。Dynamo 在 Ashburn 一个前端集群记录了一次真实封顶：叶子控制器保护一台额定 127.5 kW 的 PDU 断路器，生产压测把流量切过来，功率在约 11:15 超过 127 kW 的封顶阈值，控制器在约 6 s 内把功率压到安全水平，并保持在 126 kW 的封顶目标略下方，直到 11:45 压测结束，约 12:00 功率降到解封阈值以下后解封[[2]](https://research.facebook.com/publications/dynamo-facebooks-data-center-wide-power-management-system/)。

### 2.3 阈值放多高：限值减去回路时间内的最大爬升

阈值的上限可以写成：

$$\theta \le L \cdot \big(1 - \Delta_{p99}(T)\big)$$

$`L`$ 是受保护限值，$`T`$ 是回路端到端时延，$`\Delta_{p99}(T)`$ 是长度为 $`T`$ 的时间窗内功率上涨幅度的 99 分位。Thunderbolt 正是这样定的：5 s 内接近满载的集群功率上涨不超过限值的 2%，所以高阈值是 98%[[4]](https://www.usenix.org/conference/osdi20/presentation/li-shaohong)。Google MVPP 也在限值的 98% 处触发，2% 的缓冲用来吸收响应时间内的功率增长[[3]](https://research.google/pubs/data-center-power-oversubscription-with-a-medium-voltage-power-plane-and-priority-aware-capping/)。

Dynamo 论文给出了各层级、各时间窗下功率波动（时间窗内最大值与最小值之差）的 99 分位[[2]](https://research.facebook.com/publications/dynamo-facebooks-data-center-wide-power-management-system/)，把它当作上涨幅度的保守估计代入上式，就能看到回路时延的代价。论文的波动是相对高峰时段平均功率归一化的，这里近似当作相对限值的余量。3 s 的回路，RPP 层阈值可以放在 96.6%，SB 层 98.5%，MSB 层 98.6%，机柜层 87.2%；回路拖到 30 s，RPP 层要降到 88.9%，机柜层降到 73.4%，SB 层 96.6%，MSB 层 97.1%。

![回路从 3 s 拖到 30 s，RPP 层的封顶阈值要从 96.6% 降到 88.9%](assets/17-power-capping-control/fig-04.svg)

阈值以下到限值之间的功率平时用不上，等于搁浅的容量，所以回路时延直接折算成超额订阅比例。层级越低波动越大。Dynamo 把叶子控制器放在 RPP 或 PDU 断路器、跳过机柜层，论文给的原因是在他们 30 MW 的数据中心设计里，机柜功率总是富余的，不是瓶颈；这样叶子控制器也从每个机柜一个减到每个 RPP 或 PDU 断路器一个[[2]](https://research.facebook.com/publications/dynamo-facebooks-data-center-wide-power-management-system/)。

### 2.4 采样周期的下限与上下层的节拍

采样不是越快越好。Dynamo 测得 RAPL 命令约 2 s 才生效稳定，叶子控制器的拉取周期要大于 2 s 才能读到稳定的功率，于是选了 3 s；上层控制器的拉取周期要长于下层的稳定时间，取 9 s，是叶子的 3 倍[[2]](https://research.facebook.com/publications/dynamo-facebooks-data-center-wide-power-management-system/)。CapMaestro 每秒读一次传感器，每 8 s 的控制周期取平均再计算，用平均换更稳定的响应[[7]](https://people.inf.ethz.ch/omutlu/pub/capmaestro-data-center-power-manager_hpca19.pdf)。

这和 [CTL-04](./04-oscillation-stability.md) 讲的采样周期与多控制器互扰是同一件事：周期短于执行器稳定时间，控制器会对上一个动作的半截结果再动作一次；上下层同一节拍，两层会对同一次越限各削一遍。

## 第 3 章 · 执行器与优先级：在哪一层动手、先降谁

执行器都在服务器上，控制器只决定对哪些机器、哪些任务下多大的命令。

### 3.1 服务器层的几种执行器

RAPL（Running Average Power Limit）是 Intel 处理器上的功率上报和限制接口。Intel 对它的描述是上报片上各功率域累计能耗的接口，处理器内部也用这些能耗值配合睿频的功率限制做控制[[11]](https://www.intel.com/content/www/us/en/developer/articles/technical/software-security-guidance/advisory-guidance/running-average-power-limit-energy-reporting.html)。Linux 通过 powercap 框架把它暴露在 sysfs 的 `intel-rapl` 下：每个功率区有能耗计数 `energy_uj` 和若干约束，每个约束有功率上限和时间窗；因为 RAPL 不提供瞬时功率，所以没有 `power_uw` 属性，功率要用两次能耗读数相减再除以间隔得到[[9]](https://docs.kernel.org/power/powercap/powercap.html)。内核驱动里功率区的名字是 package、core、uncore、dram 和 psys，三个约束的名字分别是 `long_term`、`short_term` 和 `peak_power`，对应 PL1、PL2 和 PL4[[10]](https://github.com/torvalds/linux/blob/master/drivers/powercap/intel_rapl_common.c)。

带外的入口是 BMC。DCMI 的功率限制有四个参数：上限（W）、修正时间（ms）、统计采样周期（s），以及超限时的例外动作，`ipmitool` 里可选不动作、硬关机并记 SEL、只记 SEL 三种[[15]](https://github.com/ipmitool/ipmitool/blob/master/doc/ipmitool.1.in)。Redfish 的 `PowerLimit` 对应 `LimitInWatts`、`CorrectionInMs` 和 `LimitException`，后者的取值有 `NoAction`、`HardPowerOff`、`LogEventOnly` 和 `Oem`，语义是在若干个修正周期后仍压不到上限时采取的动作；这个 `Power` 资源已被标为弃用，由 `PowerSubsystem` 取代[[13]](https://redfish.dmtf.org/schemas/v1/Power.v1_7_3.json)。例外动作取 `HardPowerOff` 时，限值设错就会直接变成关机。

软件执行器绕开硬件差异：Thunderbolt 用 Linux CFS 的 CPU 带宽控制（cgroup 的 quota 与 period）只节流吞吐型任务，功率表做负反馈[[4]](https://www.usenix.org/conference/osdi20/presentation/li-shaohong)；Google MVPP 用 SIGSTOP 暂停非生产任务，端到端响应平均不到 2 s[[3]](https://research.google/pubs/data-center-power-oversubscription-with-a-medium-voltage-power-plane-and-priority-aware-capping/)；Flex 对有软件冗余的机柜直接关机，对能封顶的非冗余机柜用 RAPL 之类的手段限到预先约定的下限[[5]](https://doi.org/10.1109/ISCA52012.2021.00033)。

Thunderbolt 在一颗 Skylake 处理器上跑功耗病毒负载，比较了三种手段能把 CPU 功率压到多低：CPU 带宽控制到 0.34，DVFS 用最低频率时仍有 0.57，RAPL 能到 0.22；三者的响应时间分别约为 1 ms、100 µs 和 100 µs，粒度分别是 cgroup、物理核和处理器插槽，RAPL 自带反馈回路，另两种要靠外部功率测量做反馈[[4]](https://www.usenix.org/conference/osdi20/presentation/li-shaohong)。100 µs 是硬件动作的量级，整颗处理器稳定到新上限要更久：Zhang 与 Hoffmann 在 20 个基准程序上测得 RAPL 的平均稳定时间是 356 ms，软件 DVFS 控制平均 7,300 ms，软件搜索资源配置的方法平均 95,000 ms[[8]](https://people.cs.uchicago.edu/~hankhoffmann/zhang-asplos2016.pdf)。服务器上从下发命令到功率稳定的实测值更长：Dynamo 从发出 RAPL 命令到目标服务器生效并稳定约 2 s，Azure 的 BMC 用 RAPL 通常在 2 s 内把功率压到上限以下[[2]](https://research.facebook.com/publications/dynamo-facebooks-data-center-wide-power-management-system/)[[6]](https://www.usenix.org/conference/atc21/presentation/kumbhare)。

![RAPL 压得最低但只能整颗插槽降，cgroup 能按任务降却要外部反馈](assets/17-power-capping-control/fig-05.svg)

### 3.2 降频的性能代价（示意加实测）

降功率换来多大的性能损失，可以用一个简单模型估量级。Linux 能耗模型文档里「简单」模型用的公式是 $`P = C V^2 f`$，同时提醒静态功耗（漏电）占比大时这个公式不准[[12]](https://docs.kernel.org/power/energy-model.html)。以下为示意参数：整机满载功率里 CPU 动态功耗占 50%，DVFS 范围内电压随频率线性变化，于是动态功耗正比于 $`s^3`$（$`s`$ 为相对频率），其余功耗不随频率变；整机要降 $`x`$ 的功率，需要

$$s^3 = 1 - \frac{x}{0.5}, \qquad \text{性能损失} = 1 - \frac{1}{(1-m)/s + m}$$

$`m`$ 是运行时间里不随核心频率变化的比例，例如等内存。

整机功率降 5%，频率只需降到 96.5%，CPU 密集负载慢 3.5%；降 10% 时频率 92.8%，慢 7.2%；降 20% 时频率到 84.3%，慢 15.7%；降 30% 时频率 73.7%，慢 26.3%；降 40% 时频率 58.5%，慢 41.5%。一半时间在等内存的负载，对应损失依次是 1.8%、3.7%、8.5%、15.2%、26.2%，大约减半。频率下限按 50% 算时，DVFS 单独最多只能把整机功率降 43.8%，再往下要靠暂停任务或关机。

![示意模型里，整机功率降 20%，CPU 密集负载慢 15.7%](assets/17-power-capping-control/fig-06.svg)

实测曲线是同一个形状。Dynamo 在 6 台 Web 服务器上做的对照实验里，功率降幅在 20% 以内时服务端时延变差得很慢，超过 20% 以后变差得快得多，论文推测此时 CPU 频率成了瓶颈[[2]](https://research.facebook.com/publications/dynamo-facebooks-data-center-wide-power-management-system/)；Thunderbolt 的视频转码任务在 CPU 功率高于 0.85 时吞吐只受轻微影响，论文推测这一段的瓶颈可能是内存带宽，低于 0.85 以后明显下降，同样功率下 DVFS 的吞吐高于 CPU 带宽控制[[4]](https://www.usenix.org/conference/osdi20/presentation/li-shaohong)。反方向也成立：Dynamo 给一个 Hadoop 集群打开睿频，性能提升约 13%，功率增加约 20%，这部分功率规划时没有预留，是靠封顶兜底才打开的[[2]](https://research.facebook.com/publications/dynamo-facebooks-data-center-wide-power-management-system/)。轻度封顶便宜，深度封顶很贵，这就是优先级降频的经济理由：与其让所有服务器都降 20%，不如让一部分不敏感的负载降得更深。

### 3.3 优先级降频：先降谁、降到哪

各系统都把「先降谁」做成了显式的配置：

- **Dynamo 的优先级组**：服务按封顶对性能的影响分成若干优先级组，例如缓存服务器少数几台就影响大量用户，优先级高于 Web 和信息流服务器；每组有自己能接受的最低功率上限。总削减量（当前功率减去封顶目标）从最低优先级组开始分摊，不够再找次低的组。组内按「高桶优先」：服务器按当前功率分桶（桶宽 20 W），先削最高的桶，因为功率最高的更可能是应用回退或异常行为；一台当前 250 W、分到 30 W 削减量的服务器，上限就设为 220 W[[2]](https://research.facebook.com/publications/dynamo-facebooks-data-center-wide-power-management-system/)。
- **Thunderbolt 的任务级节流**：在线和批处理混部在同一台机器上，所以用 cgroup 只节流吞吐型任务，豁免时延敏感任务[[4]](https://www.usenix.org/conference/osdi20/presentation/li-shaohong)。论文指出 Dynamo 和 CapMaestro 是按机器分优先级的，要区分就得把不同优先级的任务调度到不同机器上，这和混部提高利用率的目标冲突。
- **Azure 的按虚拟机降频**：机箱管理器每 200 ms 轮询一次电源，接近预算时通知每台服务器上的控制器，控制器先把非面向用户虚拟机所在核心的频率降到最低档（最高频率的一半），再以 100 MHz 为步长、每次 4 个核心往回加，直到功率贴近预算；压不下来时由 BMC 用 RAPL 整机兜底；默认 30 s 后解除上限；上线后又加了按优先顺序的节流名单和「不许节流」名单[[6]](https://www.usenix.org/conference/atc21/presentation/kumbhare)。
- **Flex 的影响函数**：负载分为有软件冗余、能封顶、不能封顶三类，每个负载用影响函数描述受影响机柜比例与感知影响的关系，控制器据此挑选要关机或节流的机柜[[5]](https://doi.org/10.1109/ISCA52012.2021.00033)。

优先级只在全局范围内分配才有效。CapMaestro 的实机实验用 4 台服务器，其中一台高优先级，总预算 1240 W，低于 4 台合计的 1680 W 需求：不分优先级时，高优先级服务器吞吐比不封顶时低 18%、平均时延高 21%；只在同一个上级节点内部按优先级挪功率时吞吐低 13%；按全局优先级从整个配电树上挪功率时，吞吐与不封顶相同，代价是其他三台吞吐略降[[7]](https://people.inf.ethz.ch/omutlu/pub/capmaestro-data-center-power-manager_hpca19.pdf)。

![按全局优先级分摊削减，高优先级服务器的吞吐不再下降](assets/17-power-capping-control/fig-07.svg)

优先级降频的上限来自 1.3 节的那条不等式：豁免部分的功率越接近限值，可削减部分越少，同样的削减量要压得越深。Thunderbolt 论文的两条应对是：时延敏感负载可能用掉太多功率的集群，可以把它们再分成几个优先级桶，在各自 SLO 允许的范围内节流；预测到某个集群不可削减功率过高时，由站点运维用全局负载均衡把时延敏感流量引到别处[[4]](https://www.usenix.org/conference/osdi20/presentation/li-shaohong)。切流本身作为控制器的动态见 [CTL-20](./20-global-traffic-shift-control.md)。

### 3.4 动作的副作用

几种执行器的代价差别很大，Thunderbolt 和 Google MVPP 的数据可以直接比：

- 乘数 0.95 的持续节流施加 20 分钟，任务失败比例 0.0007，与基线相同；乘数 0.01 的节流和 SIGSTOP 各施加 2 分钟，失败比例分别是 0.003 和 0.06，比基线高一到两个数量级。失败多数是任务没能响应健康检查被终止；乘数 0.01 时任务还留着最低 CPU 份额，一部分能活下来[[4]](https://www.usenix.org/conference/osdi20/presentation/li-shaohong)。
- Google MVPP 用 SIGSTOP 暂停任务、功率降下来后发 SIGCONT 恢复，通常约三分之一的任务会死掉并重新调度，多数是没能回应应用层看门狗；选 SIGSTOP 是为了让一部分任务活下来、少浪费已完成的工作；有两种例外改用 SIGKILL：加速卡在宿主任务暂停后还会继续处理几秒数据，SIGKILL 能清空主机与加速卡之间的队列、更快降功率；云虚拟机的管理本身就用 SIGSTOP 和 SIGCONT，为免混淆也改用 SIGKILL[[3]](https://research.google/pubs/data-center-power-oversubscription-with-a-medium-voltage-power-plane-and-priority-aware-capping/)。
- RAPL 压到最低几档时，系统管理任务反应迟钝，Thunderbolt 认为这意味着机器超时的风险更高[[4]](https://www.usenix.org/conference/osdi20/presentation/li-shaohong)。

这些副作用会被上层自动化接住：健康检查杀掉被节流的任务，调度器把它们挪到别处。Google MVPP 论文写道，从集群调度器的角度看，封顶就像另一种故障模式，和其他故障域一起处理[[3]](https://research.google/pubs/data-center-power-oversubscription-with-a-medium-voltage-power-plane-and-priority-aware-capping/)。封顶事件与健康检查、重调度之间的级联，和 [CTL-12](./12-reconcile-automation-blast-radius.md) 讲的协调循环爆炸半径是同一类问题。

## 第 4 章 · 稳定、分层与失效：控制器自己怎么坏

封顶控制器自己也会振荡、和别的控制器打架、读到错的数、在失联时停在一个没人检查过的状态。

### 4.1 三段阈值、乘性降与分批解封

Dynamo 用三段阈值：封顶阈值（通常为断路器限值的 99%）、封顶目标（限值以下 5%）和更低的解封阈值，功率越过封顶阈值就压到目标，降到解封阈值以下才解封，中间是死区；论文说这个简单算法在实践中有效地消除了控制振荡，响应也够快[[2]](https://research.facebook.com/publications/dynamo-facebooks-data-center-wide-power-management-system/)。Thunderbolt 用两档阈值的乘性降：功率超过高阈值（98%）时，每个可控任务的 CPU 上限乘以接近 0 的硬乘数（0.01），先保证安全；同时激活低阈值（96%），超过它时乘以软乘数（0.75），换取更小的振荡幅度；低阈值在 5 分钟没有节流后失效[[4]](https://www.usenix.org/conference/osdi20/presentation/li-shaohong)。

解封的方式同样重要。Thunderbolt 不发「停止节流」的 RPC，而是在每秒刷新的节流 RPC 里给每台机器一个 1 到 20 s 的随机超时，功率回落后不再刷新，机器各自到期解封；这样既逐步解封、避免回冲，也不怕停止节流的 RPC 在网络分区时丢失[[4]](https://www.usenix.org/conference/osdi20/presentation/li-shaohong)。Google MVPP 则明确不做迟滞，而是让任务逐步恢复，因为相当一部分低优先级任务在恢复前就已经中止，快速振荡不太可能发生[[3]](https://research.google/pubs/data-center-power-oversubscription-with-a-medium-voltage-power-plane-and-priority-aware-capping/)。

下面用一个示意仿真比较一次性解封和随机分批解封。以下为示意参数：功率以受保护限值为 100%，不可削减部分 55%，可削减部分分布在 100 台机器上，全部不封顶时总功率 103%；表计延迟 1 s；控制规则照搬两档阈值和对应乘数。

一次性解封时，功率在 103% 和 55% 之间来回跳，每 4 s 越限一次，600 s 里有 300 s 高于限值，高阈值被触发 150 次。随机分批解封时，功率从 55% 慢慢爬回去，前 30 s 每 2 s 取一点依次是 103%、55%、60%、65%、71%、75%、79%、83%、90%、95%、98%、89%、58%、61%、69%、73%，碰到高阈值后再被压下；600 s 里只有 11 s 高于限值，高阈值触发 29 次（换三个随机种子，越限 5 到 16 s）。

![一次性解封让功率每 4 s 越限一次，随机分批解封 600 s 里只越限 11 s](assets/17-power-capping-control/fig-08.svg)

两种做法 600 s 的平均功率差不多，分别是限值的 79.2% 和 78.2%，可见分批解封几乎不损失吞吐，换来的是越限时间少一个量级以上（300 s 对 11 s），高阈值触发次数降到约五分之一（150 次对 29 次）。这个仿真里每次越限只是持续 2 s 的 3% 过载，断路器完全撑得住；可削减部分越大、不封顶时的总需求越高，一次性解封的回冲就越大。一次性解封时被节流的任务每 4 s 在 1% 与 100% 的 CPU 之间切换一次，对健康检查和尾时延的影响也比平滑节流大。

### 4.2 多层控制器怎么不打架

每一层都超额订阅，每一层就都要有控制器，同一台服务器会同时受几层控制器管。Dynamo 的协调规则是「先罚超额者」：上层设备越限时，检查各子设备的功率配额（计划峰值），把削减量分给超过配额的子设备，以契约限值的形式下发[[2]](https://research.facebook.com/publications/dynamo-facebooks-data-center-wide-power-management-system/)。论文的例子：父设备 P1 物理限值 300 kW，两个子设备 C1、C2 物理限值都是 200 kW、配额都是 150 kW；某时 C1 用 190 kW、C2 用 130 kW，合计 320 kW，超出 20 kW；C1 超过配额，于是 P1 给 C1 下发 170 kW 的契约限值，C2 不受影响。子控制器取物理限值和契约限值中较小的一个做决策。

其他系统选择减少层数。Thunderbolt 只在供电链上最先到限的卡脖子点装表计做闭环，论文认为这比从各台服务器采集再逐级汇总简单[[4]](https://www.usenix.org/conference/osdi20/presentation/li-shaohong)；CapMaestro 设想的多机柜部署用机柜级和机房级两级 worker，每 8 s 交换一次指标和预算（论文的实机原型只用一个 worker）[[7]](https://people.inf.ethz.ch/omutlu/pub/capmaestro-data-center-power-manager_hpca19.pdf)。Flex 的控制器多主运行，各实例收到 UPS（约每 1.5 s）和机柜（约每 2 s）遥测的时刻不同，可能各自动作，导致过度纠正，论文写明节流和关机动作是幂等的、由各实例独立执行，这可能导致过度纠正，但不影响安全[[5]](https://doi.org/10.1109/ISCA52012.2021.00033)。

封顶控制器还会和设施侧的控制器互相作用。Google MVPP 在柴发供电时按成功同步的柴发容量下调限值；柴发的负载需求响应会在一次封顶后减少运行台数，阈值随之下降，而非生产负载已经削完，下一次越限就可能让柴发过载，所以始终在需求之上保留一段柴发容量余量[[3]](https://research.google/pubs/data-center-power-oversubscription-with-a-medium-voltage-power-plane-and-priority-aware-capping/)。最后一道护栏是柴发控制的负载保全：柴发过载时按行的优先级断开行级母线断路器；它由柴发频率跌到欠频限值触发，封顶由功率阈值触发，两者的阈值让封顶总是先动作，因为封顶只影响非生产负载，负载保全影响全部负载。柴发带载见 [FAC-02](https://zyaochen.github.io/sre-facility/02-ups-generator/)。

### 4.3 信号失效：读不到、读到旧值、读到错值

封顶控制器看不见时，有三种选择：照旧动作、停止动作、按最坏情况动作。各系统的做法不同：

- Dynamo 在部分服务器读不到功率时，用同类型、同负载的邻近服务器读数估算；超过 20% 的服务器读数失败时，把这次聚合当作无效，告警让人介入，避免误动作。断路器的粗粒度读数用来校验和动态校准服务器功率估算[[2]](https://research.facebook.com/publications/dynamo-facebooks-data-center-wide-power-management-system/)。
- Thunderbolt 的表计和设施网络平均可用性约 99.9%，表计故障可能几天后才修好。读不到功率时，按最近的功率和失联时长估算越限概率，概率高就触发 CPU 隔离（jailing）：屏蔽每台机器上一部分逻辑 CPU，直接给整机 CPU 利用率封顶，是开环控制。屏蔽比例按 $`J = 1 - g\big(1/(1+r)\big)`$ 计算，$`g`$ 把功率利用率换算成 CPU 利用率，$`r`$ 是超额订阅比例；生产中 $`J`$ 取 20% 到 50%；模型宁可多触发，也不漏掉真正的越限[[4]](https://www.usenix.org/conference/osdi20/presentation/li-shaohong)。2020 年前 130 天里，闭环封顶因功率过高触发 3 次，开环兜底因遥测不可用触发 2 次，相关方都没有察觉，对生产的影响可以忽略。
- Flex 的遥测管线没有单点：用三个逻辑表计（UPS 输出表、IT 表、总表减机械表）互相印证，容忍其中一个故障或读错；表计接到两个机房的管理交换机，采集器和发布订阅系统也分布在不同故障域[[5]](https://doi.org/10.1109/ISCA52012.2021.00033)。生产中发现反复轮询 UPS 表计常常在长达 5 s 内返回同一个值，只好加装 UPS 输出表；多个系统争抢轮询同一块表计也会降低保真度，改成专用表计后轮询间隔从约 3 s 降到约 1 s。

CPU 隔离比例可以按一个示意功率模型算一下：设整机功率利用率 = 0.5 + 0.5 × CPU 利用率（空载功率是峰值的一半，示意参数）。超额订阅 10% 时，安全功率利用率是 0.909，要屏蔽 18.2% 的 CPU；25% 时安全功率利用率 0.800，要屏蔽 40.0%；40% 时安全功率利用率 0.714，要屏蔽 57.1%。超额订阅越激进，看不见时付出的性能代价越高。Thunderbolt 也承认开环兜底可能成为限制超额订阅的因素，建议投资一套可靠的第二功率信号源，例如机柜或机器级功率传感器，或者把资源使用换算成功率的模型[[4]](https://www.usenix.org/conference/osdi20/presentation/li-shaohong)。

读到旧值最难发现：冻结的读数看起来完全正常，聚合层没有时间戳校验时会被当作新值参与决策。判断新鲜度可以比较读数时间戳与采样时刻，或统计连续相同读数的次数，Flex 观察到的 5 s 可作报警线参考。

### 4.4 控制器失联时停在哪里

控制器进程挂掉、网络分区或者被误下线时，已下发的上限会怎样，决定了故障的形态：

- 上限自动过期，服务器回到不封顶。Thunderbolt 的随机超时和 Azure 的 30 s 自动解除都属于这一类[[4]](https://www.usenix.org/conference/osdi20/presentation/li-shaohong)[[6]](https://www.usenix.org/conference/atc21/presentation/kumbhare)。控制器故障不会把性能永久压住，代价是失联期间没有保护，要靠冗余补上：Dynamo 在不同位置放备份控制器，主控制器崩溃时接管[[2]](https://research.facebook.com/publications/dynamo-facebooks-data-center-wide-power-management-system/)；Thunderbolt 每个电力域 4 个副本、2 个领导者同时工作，选主期间也能削减功率，节点上的削减 RPC 是幂等的[[4]](https://www.usenix.org/conference/osdi20/presentation/li-shaohong)。
- 上限一直保持，直到有人改。好处是失联期间仍受保护，代价是性能可能被长期压住，而且很难发现，第 5.2 节就是一个服务器层的例子。
- 超限时执行例外动作。BMC 的 `HardPowerOff` 属于这一类，它把封顶失败直接变成停机[[13]](https://redfish.dmtf.org/schemas/v1/Power.v1_7_3.json)。

执行器本身也会坏。Flex 通过机柜管理器和 BMC 的带外通道节流或关机，所以单独做了一个后台服务，持续检查所有机柜管理器的固件状态和网络可达性，并定期注入故障、执行假动作，确认固件回退、软件缺陷不会让真正维护事件中的动作失败[[5]](https://doi.org/10.1109/ISCA52012.2021.00033)。Dynamo 挑一组非关键服务定期做端到端封顶测试，在关键服务上只开演练模式、记录决策但不真正节流，控制逻辑的变更分四个阶段灰度发布[[2]](https://research.facebook.com/publications/dynamo-facebooks-data-center-wide-power-management-system/)。封顶控制器动作频率很低，Thunderbolt 预计一年只触发几次[[4]](https://www.usenix.org/conference/osdi20/presentation/li-shaohong)，长期不动作的代码路径和熔断开关一样，要靠定期演练证明它还能工作，见 [CTL-16](./16-feature-flags-kill-switch.md)。

## 第 5 章 · 典型故障与公开事故：恢复期浪涌、卡住的平台降功耗请求与解封振荡

封顶失败的直接后果是断路器跳闸，机柜和 PDU 层面的断路器跳闸与熔断器熔断案例（Monnit 2026、Wikimedia eqsin 2018 和 eqiad 2019）已在 [FAC-03](https://zyaochen.github.io/sre-facility/03-rack-power-budget/) 第 5 章写过。本章看控制器一侧：一次封顶成功拦下的浪涌，一次服务器层降功耗机制卡住的事件，以及一个示意场景。

### 5.1 【公开事故】Facebook Altoona（Dynamo 论文披露，未注明日期）：恢复期浪涌由 SB 级控制器压住

这起事件的公开来源是 Dynamo 论文第 IV-A 节和图 12，FAC-03 第 4.4 节简述过，以下按论文原文从控制器一侧展开[[2]](https://research.facebook.com/publications/dynamo-facebooks-data-center-wide-power-management-system/)。一次影响多个 Facebook 数据中心的计划外站点故障之后，恢复中的操作问题让艾奥瓦州 Altoona 的一个数据中心接到明显高于平时的流量，又叠加大量服务器同时启动：一台 SB 的功率升到日常峰值的 1.3 倍，逼近断路器限值。保护这台 SB 的上层控制器启动，对三个超额的行封顶，避免了 SB 断路器跳闸。论文指出，恢复期再出一次 SB 级断电可能引发级联故障。

论文给出的时间线：故障约在 12:00 开始，此后约 10 分钟 SB 功率下跌；随后几次部分恢复尝试失败，功率在约 30 分钟里来回摆动；约 12:48 恢复成功，大量流量涌入；12:48 后不久 SB 级控制器介入，对三个超额行封顶，把功率稳定在限值以下；这样持续了约 20 分钟，功率降到安全水平后开始解封，解封后功率有所回弹但仍在限值以下；约 13:35 更多流量被切到其他数据中心，约 14:00 该数据中心负载回到正常[[2]](https://research.facebook.com/publications/dynamo-facebooks-data-center-wide-power-management-system/)。

![Altoona 恢复期，SB 级控制器把功率压在限值以下约 20 分钟](assets/17-power-capping-control/fig-09.svg)

论文说这类前端集群上的封顶对性能的影响可以忽略，因为只影响某几行里的一部分服务器，负载均衡也把流量从它们上面移走了。从控制器一侧看有四点：

- 触发来自恢复动作本身。大量服务器同时启动加流量回灌，让负载在同一时刻冲高，超额订阅的统计前提在这时失效。
- 「先罚超额者」把爆炸半径限制在超过配额的三个行里。
- 解封后功率有所回弹但仍在限值以下。论文没有分析原因；解封阈值低于封顶阈值，留出的正是这类回弹的余地（推断）。
- 最终靠把流量切到其他数据中心解决：封顶持续约 20 分钟、功率降到安全水平后已经解封，约 13:35 更多流量才被切走。封顶守住了断路器，自身并不消除需求。恢复期切流的速率与回切的迟滞见 [CTL-20](./20-global-traffic-shift-control.md)。

论文汇总说 Dynamo 在 6 个月里阻止了 18 次潜在断电，Altoona 是写得最详细的一次。

### 5.2 【公开事故】Wikimedia Dell R320（2016–2018，公开工单，无正式复盘）：平台要求闲置处理器，内核线程占满 CPU

以下只转述 Wikimedia 公开工单原文，这组事件没有正式复盘。2016 年 1 月 18 日，服务器 praseodymium 报告高负载，`top` 显示负载均值约 72，名为 `acpi_pad/0` 到 `acpi_pad/10` 的 11 个内核线程各占 100% 的 CPU，系统态占 90.2%；处理人在 BIOS 里把逻辑处理器（超线程）关掉再打开，问题消失[[19]](https://phabricator.wikimedia.org/T123924)。2016 年 7 月 29 日，主机 xenon 失去响应，11 个 `acpi_pad` 线程占满 CPU，重启后仍是同样的状态，`rmmod acpi_pad` 卸载模块后负载恢复正常[[20]](https://phabricator.wikimedia.org/T141675)。2017 年 3 月 7 日，权威 DNS 服务器 baham（ns1）在一次例行 DNS 更新时卡住，卸载 `acpi_pad` 后系统仍然很慢，CPU 频率停在约 175 MHz，重启后依旧；再次重启进 BIOS，打开超线程，把 CPU 电源管理从「Performance Per Watt (OS)」改成「Performance」，才以正常频率启动；处理人写明不确定这是硬件故障还是 iDRAC（Dell 的 BMC）故障[[18]](https://phabricator.wikimedia.org/T159870)。

2017 年 4 月 12 日开出的汇总工单把这些事件归在一起，对比后发现受影响的机器（包括更早出过问题的 nembus）全部是 Dell PowerEdge R320；4 月 17 日，运维在全部 16 台 R320 上运行 Puppet 把 `acpi_pad` 列入模块黑名单（15 台成功，tin 未成功），并在 16 台上批量卸载了运行中的模块[[17]](https://phabricator.wikimedia.org/T162850)。黑名单没有解决问题：5 月 acamar 和 tin 又出现同样症状；6 月 19 日 achernar 再次出现时，处理人判断这显然是硬件或固件问题，并指出名单上的机器 BIOS 都是过时的 1.2.4（heze 是 1.3.5），而可用的最新版本是 2.4.2。此后名单上仍在用的 R320 陆续升级 BIOS 到 2.4.2（即将下线的 logstash 三台按评论建议不再投入），最后一台 baham 在 2018 年 8 月 9 日升级完成，工单关闭。期间还加了一个 Icinga 检查，解析 `/proc/cpuinfo` 判断 CPU 是否运行在预期频率，只部署在 R320 上；说明页写明固件升级以后没有再见到这个告警[[21]](https://wikitech.wikimedia.org/wiki/Monitoring/check_cpufreq)。

`acpi_pad` 是 Linux 的 ACPI 处理器聚合器驱动。内核配置说明里写的是，ACPI 4.0 定义了处理器聚合器设备，目前只定义了逻辑处理器空闲这一项控制，用途是降低功耗[[16]](https://github.com/torvalds/linux/blob/master/drivers/acpi/Kconfig)。驱动收到平台通知后读取 `_PUR` 对象给出的数量，为每个要闲置的处理器起一个内核线程，让该处理器进入空闲状态。也就是说，这是平台固件向操作系统发出的「请闲置若干个处理器以降低功耗」的请求，由操作系统执行；工单里没有记录平台为什么发出这个请求。

用控制回路的语言看，这是一个服务器层降功耗执行器的失效：

- 执行器对上层监控不透明。被闲置的处理器在 `top` 里显示为内核线程占满 CPU，与降功耗的真实意图正好相反。
- 关掉操作系统一侧的执行器不够。baham 卸载 `acpi_pad` 后频率还停在约 175 MHz；在全部 R320 上拉黑模块以后，acamar、tin、achernar 仍再次出现同样的问题；最终起作用的是改 BIOS 电源策略和升级固件，请求来自哪一层，就要在哪一层处理。
- 控制器是谁不清楚。处理人写明不确定这是硬件故障还是 iDRAC（BMC）故障，这是 4.4 节「上限一直保持」在服务器层的样子。
- 事后补上的是执行器输出的传感器：频率检查比负载和 CPU 利用率这些被扭曲的信号更直接。

这起事件没有数据中心级的封顶控制器参与，也没有证据表明与超额订阅有关。放在这里，是因为它展示了服务器层降功耗机制卡住时的症状；控制器下发的上限一旦持久化在固件或寄存器里，就可能出现同样的形态（推断）。

### 5.3 【示意】表计冻结叠加一次性解封：行级配电在恢复期被反复顶到限值

以下为按机制构造的示意场景，数字为算例。

一个行级配电单元下的服务器混跑在线服务和批处理，不可削减功率约占限值的 55%，批处理全速时总需求是限值的 103%。封顶控制器沿用早期版本：越过 98% 时把批处理任务的 CPU 份额乘以 0.01，功率回到阈值以下就立即对所有机器发「停止节流」。

一次上游故障恢复后，批处理作业集中重新提交。按 4.1 节的仿真，控制器每 4 s 完成一次「封顶、解封」循环，600 s 里有 300 s 高于限值。每次越限只有 3%、持续 2 s，断路器撑得住，配电监控看不到告警；能看到的是批处理任务健康检查失败率上升，调度器把任务迁往跑着同一版本控制器的其他行。

此时这一行的表计又开始连续返回同一个值，类似 4.3 节提到的 UPS 表计连续 5 s 不变。控制器读到的是冻结前的高值，于是持续把份额压在最低档，批处理吞吐降到接近零；表计恢复后读数大幅下降，控制器一次性解封，功率回冲到 103%。若冻结的恰好是一个低值，控制器在冻结期间对真实的越限一无所知。按 2.3 节 RPP 层 3 s 的 p99 波动 3.4% 推断，冻结 5 s 再加 1 s 轮询，真实功率可能已经比读数高出几个百分点。

改进项落在四处：解封改为随机超时到期（1 到 20 s），不依赖停止节流的 RPC；读数带时间戳，连续 3 次相同或时间戳早于 2 个轮询周期即视为缺失，缺失时按 4.3 节的开环兜底处理；节流任务保留最低 CPU 份额，避免健康检查连锁失败；被迁走的任务在调度器里带上「本行正在封顶」的标记，避免把问题搬到相邻的行。

## 第 6 章 · Runbook：封顶回路的检查项

阈值是起点建议。`<bmc>`、`<id>` 换成实际值，凭据从环境变量读入。

- [ ] **1. 确认保护对象和它的耐受时间**：列出每个控制器保护的设备（PDU 断路器、RPP、SB、UPS、柴发）、限值是否已降额，以及该设备的过载耐受（厂商曲线或 FAC-03 的方法）。回路端到端时延超过耐受时间的 50% 时，下调阈值或加快回路。
- [ ] **2. 核对阈值与功率爬升**：用历史功率算回路时延窗口内上涨幅度的 p99，检查 $`\theta \le L\,(1-\Delta_{p99}(T))`$。阈值高于这个上限，越限就可能发生在控制器动作之前。
- [ ] **3. 读服务器的 RAPL 设置**：`grep -H . /sys/class/powercap/intel-rapl:*/{name,enabled,constraint_*_name,constraint_*_power_limit_uw,constraint_*_time_window_us}`。`long_term` 的上限低于该机型日常峰值，说明有人或某个控制器留下了上限[[9]](https://docs.kernel.org/power/powercap/powercap.html)[[10]](https://github.com/torvalds/linux/blob/master/drivers/powercap/intel_rapl_common.c)。
- [ ] **4. 用能耗计数算实际功率**：`e1=$(cat /sys/class/powercap/intel-rapl:0/energy_uj); sleep 5; e2=$(cat /sys/class/powercap/intel-rapl:0/energy_uj); echo $(( (e2 - e1) / 5000000 )) W`。结果为负说明计数器回绕，按 `max_energy_range_uj` 修正；长期贴着上限，说明 RAPL 正在限制[[9]](https://docs.kernel.org/power/powercap/powercap.html)。
- [ ] **5. 查 BMC 的功率上限与例外动作**：`ipmitool dcmi power reading` 和 `ipmitool dcmi power get_limit`[[15]](https://github.com/ipmitool/ipmitool/blob/master/doc/ipmitool.1.in)；Redfish 用 `curl -sk -u "$BMC_USER:$BMC_PASS" https://<bmc>/redfish/v1/Chassis/<id>/Power | jq '.PowerControl[].PowerLimit'`[[14]](https://redfish.dmtf.org/schemas/v1/openapi.yaml)。例外动作为 `HardPowerOff` 时，确认这是有意的设计，并记录修正时间[[13]](https://redfish.dmtf.org/schemas/v1/Power.v1_7_3.json)。
- [ ] **6. 看执行器输出，不只看负载**：`grep MHz /proc/cpuinfo | sort | uniq -c`，或读 `/sys/devices/system/cpu/cpu*/cpufreq/scaling_cur_freq`。非空闲时频率低于标称频率的 50%，先查封顶和平台降功耗请求，再查负载。
- [ ] **7. 查平台降功耗线程与固件**：`lsmod | grep acpi_pad` 与 `ps -eo pid,comm,pcpu | grep acpi_pad`，再用 `dmidecode -s bios-version` 记下 BIOS 版本。出现占满 CPU 的 `acpi_pad/N` 线程，按 5.2 节处理：卸载模块只能暂时止血，同型号机器反复出现时查 BIOS 电源策略和固件版本[[17]](https://phabricator.wikimedia.org/T162850)[[16]](https://github.com/torvalds/linux/blob/master/drivers/acpi/Kconfig)。
- [ ] **8. 检查不可削减功率的余量**：按 $`\text{OSR} \le 1/U_{\text{prod}} - 1`$ 核对，$`U_{\text{prod}}`$ 取豁免负载功率利用率的高分位（例如 99.99 分位）[[3]](https://research.google/pubs/data-center-power-oversubscription-with-a-medium-voltage-power-plane-and-priority-aware-capping/)。豁免负载加空载功率加制冷超过限值的 90%，封顶已经削不动，转为切流或停批处理。
- [ ] **9. 检查遥测新鲜度**：每个读数带时间戳；连续 3 次读数完全相同、或时间戳早于 2 个轮询周期，按缺失处理。一个控制器下超过 20% 的服务器读数缺失时，不按估算值动作，告警叫人[[2]](https://research.facebook.com/publications/dynamo-facebooks-data-center-wide-power-management-system/)。
- [ ] **10. 确认看不见时的兜底**：遥测中断时启用的开环动作（CPU 隔离比例、暂停哪些任务）要事先算好并写进文档，比例按 $`J = 1 - g(1/(1+r))`$ 估算[[4]](https://www.usenix.org/conference/osdi20/presentation/li-shaohong)；同时写明控制器失联时已下发的上限是过期还是保持。
- [ ] **11. 解封方式**：解封用随机超时分批进行（例如 1 到 20 s），不依赖单条「停止节流」命令；一次封顶事件中高阈值被反复触发超过 10 次，检查是否为一次性解封或阈值死区过窄[[4]](https://www.usenix.org/conference/osdi20/presentation/li-shaohong)。
- [ ] **12. 定期演练与事后记录**：每月对非关键负载做一次端到端封顶演练，对关键负载只开演练模式记录决策；检查 BMC 固件状态与带外可达性[[5]](https://doi.org/10.1109/ISCA52012.2021.00033)。每次封顶事件记录触发层级、持续时间、受影响机器数、封顶深度和期间的任务重调度数。

## 延伸阅读

- 📎 [CTL-04｜控制论底座｜控制器振荡与稳定性：采样周期、PID 与积分饱和、抖动抑制与多控制器互扰](./04-oscillation-stability.md)：第 2.4 节采样周期与第 4.2 节多层控制器互扰的一般讨论。
- 📎 [CTL-06｜过载与准入｜弃载：自适应 LIFO 与 CoDel、优先级与按成本弃载、弃载点选在哪一层](./06-load-shedding.md)：优先级降频和按优先级弃载是同一种思路，作用在功率而不是请求上。
- 📎 [CTL-12｜伸缩与编排｜协调循环与自动化爆炸半径：选主、reconcile 风暴、级联驱逐与速率护栏](./12-reconcile-automation-blast-radius.md)：封顶触发健康检查失败与重调度的级联。
- 📎 [CTL-16｜变更控制｜功能开关与熔断开关：评估一致性、开关依赖、过期开关清理与开关系统自身故障](./16-feature-flags-kill-switch.md)：很少动作的保护路径怎样靠演练证明可用。
- 📎 [CTL-18｜算力与流量护栏｜GPU 功耗墙与热降频：功率上限、时钟调节与同步训练中的慢节点放大](./18-gpu-power-thermal-throttling.md)：加速卡自身的功率上限与时钟调节。
- 📎 [CTL-20｜算力与流量护栏｜全局切流作为控制器：切流速率、缓存冷启动、惊群与切回的迟滞](./20-global-traffic-shift-control.md)：封顶削不动时把负载切走。
- 📎 [FAC-03｜供电｜机柜配电与功率预算：三相平衡、断路器跳闸曲线、铭牌功率与超额订阅](https://zyaochen.github.io/sre-facility/03-rack-power-budget/)：断路器跳闸曲线、功率预算与超额订阅的物理面。
- 📎 [FAC-16｜硬件机群｜固件与 BMC 机群管理：Redfish 与 IPMI、固件分批升级、固件缺陷与带外管理安全](https://zyaochen.github.io/sre-facility/16-firmware-bmc-fleet/)：带外执行器和 BIOS 固件的机群管理，对应第 5.2 节的固件升级。
- 📎 [SYS-11｜容器运行时｜cgroups v2 与资源配额：CPU 节流真相、Memory 水线、I/O 权重与 PSI](https://zyaochen.github.io/sre-system/11-cgroups-v2-psi/)：CPU 带宽控制（quota 与 period）的内核机制。

## 参考文献

[1] Xiaobo Fan, Wolf-Dietrich Weber, Luiz André Barroso. Power Provisioning for a Warehouse-sized Computer. ISCA (2007) [https://research.google/pubs/power-provisioning-for-a-warehouse-sized-computer/](https://research.google/pubs/power-provisioning-for-a-warehouse-sized-computer/)

[2] Qiang Wu, Qingyuan Deng, Lakshmi Ganesh, et al. Dynamo: Facebook's Data Center-Wide Power Management System. ISCA (2016) [https://research.facebook.com/publications/dynamo-facebooks-data-center-wide-power-management-system/](https://research.facebook.com/publications/dynamo-facebooks-data-center-wide-power-management-system/)

[3] Varun Sakalkar, Vasileios Kontorinis, David Landhuis, et al. Data Center Power Oversubscription with a Medium Voltage Power Plane and Priority-Aware Capping. ASPLOS (2020) [https://research.google/pubs/data-center-power-oversubscription-with-a-medium-voltage-power-plane-and-priority-aware-capping/](https://research.google/pubs/data-center-power-oversubscription-with-a-medium-voltage-power-plane-and-priority-aware-capping/)

[4] Shaohong Li, Xi Wang, Xiao Zhang, et al. Thunderbolt: Throughput-Optimized, Quality-of-Service-Aware Power Capping at Scale. USENIX OSDI (2020) [https://www.usenix.org/conference/osdi20/presentation/li-shaohong](https://www.usenix.org/conference/osdi20/presentation/li-shaohong)

[5] Chaojie Zhang, Alok Gautam Kumbhare, Ioannis Manousakis, et al. Flex: High-Availability Datacenters With Zero Reserved Power. ISCA (2021) [https://doi.org/10.1109/ISCA52012.2021.00033](https://doi.org/10.1109/ISCA52012.2021.00033)

[6] Alok Gautam Kumbhare, Reza Azimi, Ioannis Manousakis, et al. Prediction-Based Power Oversubscription in Cloud Platforms. USENIX ATC (2021) [https://www.usenix.org/conference/atc21/presentation/kumbhare](https://www.usenix.org/conference/atc21/presentation/kumbhare)

[7] Yang Li, Charles R. Lefurgy, Karthick Rajamani, et al. A Scalable Priority-Aware Approach to Managing Data Center Server Power (CapMaestro). HPCA (2019) [https://people.inf.ethz.ch/omutlu/pub/capmaestro-data-center-power-manager_hpca19.pdf](https://people.inf.ethz.ch/omutlu/pub/capmaestro-data-center-power-manager_hpca19.pdf)

[8] Huazhe Zhang, Henry Hoffmann. Maximizing Performance Under a Power Cap: A Comparison of Hardware, Software, and Hybrid Techniques. ASPLOS (2016) [https://people.cs.uchicago.edu/~hankhoffmann/zhang-asplos2016.pdf](https://people.cs.uchicago.edu/~hankhoffmann/zhang-asplos2016.pdf)

[9] The Linux Kernel Documentation. Power Capping Framework (2026) [https://docs.kernel.org/power/powercap/powercap.html](https://docs.kernel.org/power/powercap/powercap.html)

[10] Linux kernel source. drivers/powercap/intel_rapl_common.c (2026) [https://github.com/torvalds/linux/blob/master/drivers/powercap/intel_rapl_common.c](https://github.com/torvalds/linux/blob/master/drivers/powercap/intel_rapl_common.c)

[11] Intel. Running Average Power Limit Energy Reporting, INTEL-SA-00389 (2020) [https://www.intel.com/content/www/us/en/developer/articles/technical/software-security-guidance/advisory-guidance/running-average-power-limit-energy-reporting.html](https://www.intel.com/content/www/us/en/developer/articles/technical/software-security-guidance/advisory-guidance/running-average-power-limit-energy-reporting.html)

[12] The Linux Kernel Documentation. Energy Model of devices (2026) [https://docs.kernel.org/power/energy-model.html](https://docs.kernel.org/power/energy-model.html)

[13] DMTF. Redfish schema Power.v1_7_3, release 2020.4 (2020) [https://redfish.dmtf.org/schemas/v1/Power.v1_7_3.json](https://redfish.dmtf.org/schemas/v1/Power.v1_7_3.json)

[14] DMTF. Redfish OpenAPI specification, openapi.yaml (2026) [https://redfish.dmtf.org/schemas/v1/openapi.yaml](https://redfish.dmtf.org/schemas/v1/openapi.yaml)

[15] ipmitool project. ipmitool(1) manual page source, dcmi power commands (2026) [https://github.com/ipmitool/ipmitool/blob/master/doc/ipmitool.1.in](https://github.com/ipmitool/ipmitool/blob/master/doc/ipmitool.1.in)

[16] Linux kernel source. drivers/acpi/Kconfig: ACPI_PROCESSOR_AGGREGATOR (2026) [https://github.com/torvalds/linux/blob/master/drivers/acpi/Kconfig](https://github.com/torvalds/linux/blob/master/drivers/acpi/Kconfig)

[17] Wikimedia Foundation. T162850: CPU throttling on DELL PowerEdge R320, Phabricator (2017) [https://phabricator.wikimedia.org/T162850](https://phabricator.wikimedia.org/T162850)

[18] Wikimedia Foundation. T159870: baham (ns1) CPU-related issues, Phabricator (2017) [https://phabricator.wikimedia.org/T159870](https://phabricator.wikimedia.org/T159870)

[19] Wikimedia Foundation. T123924: acpi_pad runaway processes on praseodymium, Phabricator (2016) [https://phabricator.wikimedia.org/T123924](https://phabricator.wikimedia.org/T123924)

[20] Wikimedia Foundation. T141675: xenon.eqiad.wmnet: very high cpu utilization, Phabricator (2016) [https://phabricator.wikimedia.org/T141675](https://phabricator.wikimedia.org/T141675)

[21] Wikimedia Foundation. Monitoring/check cpufreq, Wikitech (n.d.) [https://wikitech.wikimedia.org/wiki/Monitoring/check_cpufreq](https://wikitech.wikimedia.org/wiki/Monitoring/check_cpufreq)

---

上一篇：[CTL-16｜变更控制｜功能开关与熔断开关：评估一致性、开关依赖、过期开关清理与开关系统自身故障](./16-feature-flags-kill-switch.md) · [目录](./README.md) · 下一篇：[CTL-18｜算力与流量护栏｜GPU 功耗墙与热降频：功率上限、时钟调节与同步训练中的慢节点放大](./18-gpu-power-thermal-throttling.md)
