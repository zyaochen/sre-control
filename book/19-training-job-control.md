# CTL-19｜算力与流量护栏｜训练作业控制：慢节点检测、Checkpoint 间隔的 Young/Daly 公式与自动重启预算

> **一句话**：同步预训练把成千上万张加速卡绑进串联屏障链，作业级故障间隔随规模反比坍缩，单台慢机拖住全场；作业控制由三条回路组成：按失效率与暴露开销调检查点间隔，用带迟滞的双轨探针识别替换慢节点，用先隔离后扣配额的分层重启预算挡住死循环。
>
> 🎯 **这篇文档解决什么问题**：单台八卡机平均两百多天才坏一次，拼成 16,384 卡作业后每 3.09 小时意外中断一次，24 小时零中断概率仅 0.04%；Daly 方程里恢复耗时 $`R`$ 从最优间隔公式里抵消，面对 10 min 超时与 20 min 重启，单调保存间隔只能把有效训练时间占比从 67.33% 挪到 70.12%；16,384 张健康卡即便只有 2% 常态高斯抖动，每步最慢卡也偏慢 7.94%，单轮判定在 2,048 节点上 24 小时误摘除率达 100%；把 `torchrun --max-restarts=3` 套进按索引重试 `backoffLimitPerIndex=6` 的 Kubernetes Indexed Job 而不隔离坏机，单次卡死会连撞 28 轮超时，在 1,024 卡上空烧 5,913.6 GPU 小时。
>
> 使用方式：第 1 章算串联失效率、极值噪声与有效训练时间拆解；第 2 章推导 Young/Daly 公式与异步脆弱窗；第 3 章讲慢卡双轨评分、滑窗迟滞与换机盈亏线；第 4 章讲先隔离后重配与分层重启预算；第 5 章复盘三组公开记录与一个示意场景；排障直翻第 6 章。公开资料核对于 2026 年 12 月。

## 导读 · 先给结论

- **万卡同步训练的常态是小时级中断与必现的慢机**：Llama 3 405B 在 16,384 张 H100 上预训练 54 天经历 466 次中断，其中 419 次意外中断，作业级平均无故障时间（MTBF）仅 3.09 小时[[3]](https://arxiv.org/abs/2407.21783)；Meta 研究集群统计显示 8 卡作业平均无故障运行时间（MTTF）为 47.7 天，1,024 卡降至 7.9 小时，外推 16,384 卡约 1.8 小时[[4]](https://arxiv.org/abs/2410.21680)。若机群存在 0.5% 的偏慢机器[[5]](https://www.usenix.org/system/files/nsdi24-jiang-ziheng.pdf)，2,048 节点混入至少一台慢机的概率达 100.0%。
- **Young 公式在小 MTBF 下高估保存间隔超三成，重启耗时不改最优周期**：Young（1974）一阶近似 $`\tau = \sqrt{2\delta M}`$ 假设保存耗时 $`\delta \ll M`$[[1]](https://doi.org/10.1145/361147.361115)；当 $`M`$ 逼近 $`\delta`$（如 $`\delta = 3\text{ min}`$、$`M = 10\text{ min}`$），写盘期自身也会撞上故障，Young 解比 Daly（2006）Lambert $`W_0`$ 精确解（5.89 min）偏高 31.5%[[2]](https://doi.org/10.1016/j.future.2004.11.016)。恢复耗时 $`R`$ 以公因子 $`e^{R/M}`$ 乘在外侧，不改变最优间隔，却直接压低有效算力占比。
- **有效训练时间占比过 90% 需同时压低暂存阻塞、检测超时与建组耗时**：在 $`M = 3.0\text{ h}`$ 算例中，仅把同步写盘（$`\delta = 180\text{ s}`$）调到 Daly 最优间隔 30.89 min，有效训练时间占比（ETTR）仅从 67.33% 升至 70.12%；改用两阶段异步快照把阻塞压到 4 s[[6]](https://files.usenix.org/s3fs-public/cdn/fast21-mohan.pdf)[[10]](https://docs.pytorch.org/docs/stable/distributed.checkpoint.html)，若保留默认 10 min 超时[[11]](https://docs.pytorch.org/docs/stable/distributed.html)与 20 min 重启恢复，ETTR 仍停在 81.67%；把故障检测压到 45 s、建组与恢复压到 135 s[[5]](https://www.usenix.org/system/files/nsdi24-jiang-ziheng.pdf)，ETTR 才升至 94.88%。
- **慢节点控制靠滑窗迟滞防误杀，靠换机耗时定动作门槛**：NVIDIA Resiliency Extension（NVRx）同时计算同构相对分与单卡历史个体分[[18]](https://github.com/NVIDIA/nvidia-resiliency-ext/blob/main/docs/source/straggler_det/usage_guide.rst)。在 2,048 节点、单窗口 0.1% 瞬态毛刺率下，连续 3 个 2 分钟窗口越界才动作，可把 24 小时误摘除率从 100.00% 压到 0.15%；仅当降速比例 $`s > C_{\text{swap}} / T_{\text{rem}}`$（热备 3 min 对应 1.67%，冷排队 30 min 对应 16.67%）时，主动换机才净赚算力。
- **自动重启先隔离坏机，再用进度门禁限制爆炸半径**：OPT-175B 早期 124 台节点仅配 4 台缓冲机且坏机未隔离时反复拿回原坏机（按均匀随机重抽折算命中率达 96.88%）[[23]](https://arxiv.org/abs/2205.01068)[[24]](https://github.com/facebookresearch/metaseq/blob/main/projects/OPT/chronicles/27_percent_update.md)[[28]](https://github.com/facebookresearch/metaseq/blob/main/projects/OPT/chronicles/56_percent_update.md)；Meta 研究集群曾出现单个 1,024 卡作业重入队 35 次、累计触发 548 次抢占[[4]](https://arxiv.org/abs/2410.21680)。闭环做法是退出码分流（确定性错误零次重试[[19]](https://kubernetes.io/docs/concepts/workloads/controllers/job/)）、重排前 `cordon`/`DRAIN` 隔离[[21]](https://slurm.schedmd.com/prolog_epilog.html)与步数进度门禁联动。

本篇在全书四个维度里的位置：信号与时延对应单步分段计时、NCCL 心跳超时与落盘完成信号；增益与稳定对应检查点周期凸优化与慢卡滑窗迟滞；执行与爆炸半径对应原地重启、热备换机与重入队引发的二阶抢占；护栏与回退对应异步检查点背压、退出码分流与无进展熔断。GPUDirect Storage 与并行文件系统落盘 I/O 见 [SYS-19](https://zyaochen.github.io/sre-system/19-ai-storage-checkpoint/)，单机 Xid/ECC 与节点自愈见 [SYS-20](https://zyaochen.github.io/sre-system/20-gpu-cluster-sre/)，机群硬件故障统计与备机容量见 [FAC-18](https://zyaochen.github.io/sre-facility/18-gpu-fleet-hardware-failures/)，单卡功耗墙与热降频见 [CTL-18](./18-gpu-power-thermal-throttling.md)；本篇只聚焦作业级控制器。

![四层训练作业护栏将万卡中断损耗压进 10% 以内](assets/19-training-job-control/fig-01.svg)

| 章节 | 回答的线上问题 | 核心机制 | 首选工具 |
|---|---|---|---|
| 第 1 章 · 规模与损耗拆解 | 为什么单机很稳，上万卡后每隔几小时就停机或变慢 | 串联失效率叠加、高斯极值放大、ETTR 分解 | `ml-goodput-measurement`、`calc/19.py` |
| 第 2 章 · 检查点周期控制 | 检查点隔多久存一次，异步快照怎样改写最优周期 | Young 一阶解、Daly Lambert $`W_0`$ 精确解、脆弱窗 | `torch.distributed.checkpoint` (`async_save`) |
| 第 3 章 · 慢节点检测控制环 | 怎样从天然抖动里揪出真慢卡而不误杀健康节点 | CUDA Event 分段计时、相对/个体双分、迟滞与盈亏线 | NVRx `straggler`、NCCL Flight Recorder |
| 第 4 章 · 重启预算与隔离联动 | 怎样防止坏机原地死循环或拖垮全集群低优任务 | 先 Cordon 后重配、退出码分流、进度门禁与滑窗预算 | `torchrun`、K8s `podFailurePolicy`/`JobSet` |
| 第 5 章 · 公开事件复盘 | 真实千亿参数训练里控制环坏在哪一环 | 原坏机重抽、存盘前崩溃、死锁空转、35 次重入队 | OPT-175B、BLOOM-176B、Meta AI 集群报告 |
| 第 6 章 · Runbook | 值班遇到吞吐下滑、通信挂死或反复重启先查什么 | 12 条量化检查项与默认参数核对 | 命令行探针、环境变量与编排配置 |

## 第 1 章 · 串联规模定律：为什么万卡作业把偶发异常变成稳态扰动

无状态服务里 1,000 个实例坏掉 1 个，摘掉故障后端即可照常服务，见 [CTL-08](./08-circuit-breaker-outlier.md)。同步预训练正好相反：数据并行（DP/FSDP）、张量并行（TP）、流水线并行（PP）与上下文并行（CP）用集合通信屏障把所有节点串成同步链[[3]](https://arxiv.org/abs/2407.21783)。任一进程崩溃或通信超时，整个进程组都要停下回滚；任一张卡算力下滑或重传变慢，其余卡都要在屏障前空等。

### 1.1 串联失效率叠加：从单机两百天无故障到整作业 3 小时一停

设同步训练作业独占 $`N`$ 台八卡节点，单节点独立故障到达近似服从失效率为 $`r_f`$ 的泊松过程。任一节点未屏蔽故障都会打断训练，作业级总失效率为 $`\Lambda(N) = N \cdot r_f`$，作业级 MTBF 与规模 $`N`$ 成反比[[4]](https://arxiv.org/abs/2410.21680)：

$$M(N) = \frac{1}{N \cdot r_f}, \qquad P(\text{连续运行 } T \text{ 无中断}) = e^{-T / M(N)} = e^{-N \cdot r_f \cdot T}$$

公开生产数据可以直接标定 $`r_f`$。Llama 3 405B 在最多 16,384 张 H100（$`N = 2,048`$ 台八卡服务器）上的 54 天（1,296 小时）快照期内，共发生 466 次中断：47 次为计划内中断（含自动化维护与人工发起的配置或数据集更新），419 次为意外中断[[3]](https://arxiv.org/abs/2407.21783)。单看意外中断，实测 $`M = 1296 / 419 = 3.09\text{ h}`$，折合单节点意外失效率 $`r_f = 3.79`$ 次/千节点天（单机平均 264 天一次意外故障）；计入全部 466 次中断则每 2.78 小时停机一次。约 78% 的意外中断源于已确认或疑似硬件问题，GPU 类占 58.7%（含 6 次静默数据损坏），另有归入未知（Unknown）类的 7 次 NCCL 看门狗超时（1.7%）[[3]](https://arxiv.org/abs/2407.21783)。Meta 对两座 A100 研究集群（16k 卡 RSC-1 与 8k 卡 RSC-2）跨 11 个月、400 万作业的统计给出同样规律：RSC-1 与 RSC-2 节点故障率分别为 $`r_f = 6.50`$ 与 $`2.34`$ 次/千节点天；8 卡作业实测 MTTF 为 47.7 天，1,024 卡降至 7.9 小时；按 RSC-1 故障率外推，16,384 卡 MTTF 为 1.8 小时（按 $`r_f = 6.50`$ 复算为 1.80 小时），131,072 卡仅 0.23 小时（按未取整值折合 13.5 分钟）[[4]](https://arxiv.org/abs/2410.21680)。

![规模扩至万卡后 24 小时无中断概率跌至 0.04%](assets/19-training-job-control/fig-02.svg)

按 Llama 3 实测 $`r_f = 3.79`$ 次/千节点天复算（`calc/19.py`）：64、512、1,024、2,048、4,096、8,192、16,384 卡的作业 MTBF 依次为 791.83、98.98、49.49、24.74、12.37、6.19、3.09 小时，连续 24 小时无中断存活率依次为 97.01%、78.47%、61.57%、37.91%、14.37%、2.07%、0.04%。同时，隐性缺陷节点命中率按 $`1 - (1 - p)^N`$ 饱和：MegaScale 观测到约 $`p = 0.5\%`$ 的机器明显计算偏慢[[5]](https://www.usenix.org/system/files/nsdi24-jiang-ziheng.pdf)，RSC-1 检出占总节点 1.2%（24/2,000）的反复致败「柠檬节点」[[4]](https://arxiv.org/abs/2410.21680)；上述七档规模混入至少一台 0.5% 慢机的概率依次为 3.9%、27.4%、47.4%、72.3%、92.3%、99.4%、100.0%。万卡作业全天候运行在故障恢复与慢机抑制回路中。

### 1.2 同步屏障的极值放大：为什么常态抖动会伪装成慢节点

软退化（热降频、PCIe 降速、RDMA 重传或宿主机垃圾回收停顿）表现为步时拉长。设 $`N`$ 个同步单元在第 $`k`$ 步本地计算耗时为 $`t_{k,1}, \dots, t_{k,N}`$，不可重叠通信固定开销为 $`t_{\text{comm}}`$，则整步墙钟耗时由最慢单元决定：

$$T_{\text{step}}(k) = \max_{1 \le i \le N} t_{k,i} + t_{\text{comm}}$$

即便所有卡硬件完全健康，独立随机微抖动也会被 $`\max`$ 算子随 $`N`$ 对数放大。设健康卡单步计算耗时服从独立正态分布 $`t_i \sim \mathcal{N}(\mu, \sigma^2)`$，均值 $`\mu = 2.000\text{ s}`$，标准差 $`\sigma = 0.040\text{ s}`$（变异系数 2.0%）。数值积分精确求期望极值（`calc/19.py`）：$`N = 8`$ 时最慢健康 Rank 期望落在 $`+1.424\sigma`$（2.057 s，偏慢 2.85%）；$`N = 64`$ 时为 $`+2.344\sigma`$（+4.69%）；$`N = 512`$ 时为 $`+3.044\sigma`$（+6.09%）；$`N = 2,048`$ 时为 $`+3.442\sigma`$（+6.88%）；$`N = 16,384`$ 时达 $`+3.971\sigma`$（2.159 s，偏慢 7.94%）。

而真实硬件慢卡的幅度往往比这个单步极值尾巴还小：BLOOM-176B 在 2022-04-28 遇到的慢 GPU 单机基准仅慢 2.5%，在流水线里把全局吞吐拉低 5.4%[[26]](https://github.com/bigscience-workshop/bigscience/blob/master/train/tr11-176B-ml/chronicles.md)；MegaScale 抓到的典型慢宿主机前向计算偏慢约 10%[[5]](https://www.usenix.org/system/files/nsdi24-jiang-ziheng.pdf)；Llama 3 405B 还记录了午间高温触发 GPU 动态调频带来的 1%–2% 昼夜吞吐波动[[3]](https://arxiv.org/abs/2407.21783)。单步视野里健康卡 +7.94% 的随机极值足以淹没 2.5%–5.4% 的真慢卡——两者的本质区别在于，高斯极值每步在不同卡间随机游走，真慢卡则持续钉在同一物理节点上。

### 1.3 被控目标拆解：有效训练时间占比（ETTR / Goodput）

单卡 MFU 看不见存盘停顿、回退重算与重启等待。作业级控制器的核心指标是有效训练时间占比（Meta 称 ETTR[[4]](https://arxiv.org/abs/2410.21680)，MegaScale 称 effective training time rate[[5]](https://www.usenix.org/system/files/nsdi24-jiang-ziheng.pdf)，Google `ml-goodput-measurement` 称 Goodput[[9]](https://github.com/AI-Hypercomputer/ml-goodput-measurement)），即最终被持久化保留的有效训练时间 $`T_s`$ 与总墙钟时间 $`T_w`$ 之比。全部非有效损耗（Badput $`= 1 - \text{ETTR}`$）拆成五项：

- **检查点停顿损耗**：每隔计算间隔 $`\tau`$ 保存状态时阻塞训练流的暴露时间 $`\delta`$，无故障占比约 $`\delta / \tau`$。
- **故障重算损耗**：两次持久化检查点之间中断，已跑未存的步骤作废；当 $`\tau \ll M`$ 时单次中断平均回退约 $`\tau / 2`$。
- **故障检测与清场损耗 $`D`$**：从算子挂死或断链，到看门狗超时并清场其余进程的时间。`init_process_group` 在 NCCL 后端默认超时为 10 分钟（600 s）[[11]](https://docs.pytorch.org/docs/stable/distributed.html)，`TORCH_NCCL_HEARTBEAT_TIMEOUT_SEC` 默认 480 s[[12]](https://docs.pytorch.org/docs/main/torch_nccl_environment_variables.html)。
- **重启编排与恢复损耗 $`R_0`$**：坏机隔离、备机补位、Rendezvous 协商、NCCL 建组及数 TB 检查点加载。
- **在途慢节点损耗**：未中断但单步被慢卡拖慢比例 $`s`$，运行期等效吞吐打折为 $`1-s`$。

忽略排队等待时，Kokolis 等人给出期望一阶关系[[4]](https://arxiv.org/abs/2410.21680)：

$$\mathbb{E}[\text{ETTR}] \approx \frac{1 - \frac{1}{M}\left(D + R_0 + \frac{\tau}{2}\right)}{1 + \frac{\delta}{\tau}}$$

检查点控制器平衡 $`\tau/(2M)`$ 与 $`\delta/\tau`$；看门狗与弹性重配压缩 $`D + R_0`$；慢节点控制器守住单步转换率 $`1-s`$；重启预算防止坏机未隔离时 $`1/M`$ 局部失控。Llama 3 405B 与 MegaScale 均以 $`\text{ETTR} > 90\%`$ 作为万卡生产基线[[3]](https://arxiv.org/abs/2407.21783)[[5]](https://www.usenix.org/system/files/nsdi24-jiang-ziheng.pdf)。

## 第 2 章 · Checkpoint 间隔控制：从 Young 一阶公式、Daly 高阶解到两阶段异步快照

检查点间隔 $`\tau`$ 设得过宽，一次崩溃丢几小时算力；设得过密，上万张 GPU 停在原地等存储写盘，突发写流量还会打满后端存储[[3]](https://arxiv.org/abs/2407.21783)。

### 2.1 Young（1974）一阶近似与它的三个前提

Young（1974）假设每跑满计算段 $`\tau`$ 花固定时间 $`\delta`$ 同步写盘，故障按失效率 $`1/M`$ 的泊松过程到达[[1]](https://doi.org/10.1145/361147.361115)。一阶近似下，单位有效计算的浪费率约为写盘摊销 $`\delta/\tau`$ 加期望回退重算 $`\tau/(2M)`$。令导数为零即得 Young 公式：

$$\tau_{\text{Young}}^* = \sqrt{2 \delta M}$$

最优点处写盘损耗率与期望重算损耗率相等，同为 $`\sqrt{\delta/(2M)}`$。若线上监控显示写盘停顿占 8% 而回退重算仅 1%，说明存得太密；反之则太稀。但该式隐含三个前提：一是小开销假设 $`\delta \ll M`$，忽略了写盘期 $`\delta`$ 自身撞上故障与单段多次失败重试；二是假设故障瞬时发现、零恢复停顿[[1]](https://doi.org/10.1145/361147.361115)；三是无记忆泊松假设——Young 在原文特地提醒，工程现场故障常成簇出现，「因为你以为修好了根因，其实并没有」[[1]](https://doi.org/10.1145/361147.361115)。

### 2.2 Daly（2006）高阶精确解：为什么重启耗时 $`R`$ 从最优间隔里消失了

当万卡至十万卡规模把 $`M`$ 压向几十分钟而同步写盘 $`\delta`$ 需数分钟时，一阶展开失准。Daly（2006）推导了允许故障落在计算段 $`\tau`$、写盘段 $`\delta`$ 与重启恢复段 $`R`$ 任意时刻、且同一段可多次重试的精确期望墙钟时间（Daly 式 20）[[2]](https://doi.org/10.1016/j.future.2004.11.016)：

$$T_w(\tau) = T_s \cdot \frac{M}{\tau} \, e^{R/M} \left( e^{(\tau + \delta)/M} - 1 \right)$$

对 $`\tau`$ 求导令导数为零，外层 $`T_s M e^{R/M}`$ 直接约去，化为 $`(1 - \tau/M)e^{(\tau+\delta)/M} = 1`$（Daly 式 21），用主支 Lambert $`W_0`$ 函数写出精确闭式最优间隔（Daly 式 25），并给出三项摄动解（式 37，总墙钟误差 <0.2%）与一阶移位解（式 38，$`\delta < M/2`$ 时误差 <5%），其中 $`\xi = \sqrt{\delta/(2M)}`$[[2]](https://doi.org/10.1016/j.future.2004.11.016)：

$$\tau_{\text{Daly}}^* = M \left[ 1 + W_0\!\left( -e^{-\frac{\delta}{M} - 1} \right) \right], \qquad \tilde{\tau}_{\text{Daly-3}} = \sqrt{2\delta M}\left(1 + \frac{1}{3}\xi + \frac{1}{9}\xi^2\right) - \delta$$

这里有两个关键推论：

- **重启恢复耗时 $`R`$ 不改变最优检查点间隔**。只要存盘本身不改变故障到达率 $`1/M`$，单位墙钟时间内撞上故障的期望次数与存盘疏密无关，每次故障都要照付恢复停顿（含恢复期再故障后合并为 $`e^{R/M}`$）[[2]](https://doi.org/10.1016/j.future.2004.11.016)。因此 $`R`$ 从极值点里完全消失，却以乘子 $`e^{-R/M}`$ 直接压低 ETTR 上限。
- **小 $`M`$ 下 Young 公式显著高估保存间隔**。真实单段暴露窗口是 $`\tau + \delta`$，写盘末尾崩溃会把整段计算一并报废。

![MTBF 逼近写盘耗时后 Young 公式高估超三成](assets/19-training-job-control/fig-03.svg)

取同步写盘 $`\delta = 3.0\text{ min}`$、恢复 $`R = 6.0\text{ min}`$ 复算（`calc/19.py`）：当 $`M`$ 依次取 1,440、480、180、60、30、15、10 min 时，Young 一阶近似依次给出 92.95、53.67、32.86、18.97、13.42、9.49、7.75 min，Daly 精确解依次为 90.96、51.68、30.89、17.03、11.50、7.60、5.89 min（一阶移位修正 $`\sqrt{2\delta M}-\delta`$ 依次为 89.95、50.67、29.86、15.97、10.42、6.49、4.75 min）；在 15 min 与 10 min 处 Young 偏高 24.8% 与 31.5%。复核 Daly 论文基准点（$`\delta = 5\text{ min}, R = 10\text{ min}, M = 15\text{ min}`$），脚本算出精确解 9.17 min（Young 为 12.25 min，偏高 33.6%），与论文图 5 的 9.1 min 一致[[2]](https://doi.org/10.1016/j.future.2004.11.016)。

### 2.3 两阶段异步快照：暂存停顿、背压下限与未落盘脆弱窗

CheckFreq（FAST 2021）与 PyTorch `torch.distributed.checkpoint.async_save`（DCP）把单次保存拆成两个阶段[[6]](https://files.usenix.org/s3fs-public/cdn/fast21-mohan.pdf)[[10]](https://docs.pytorch.org/docs/stable/distributed.checkpoint.html)（底层存储栈见 [SYS-19](https://zyaochen.github.io/sre-system/19-ai-storage-checkpoint/)）：

- **阶段一：GPU 至锁页内存暂存（耗时 $`\delta_{\text{stage}}`$）**。以周期 $`\tau = 300\text{ s}`$ 为例，第 300 s 触发保存后，同步流会阻塞 180 s 到第 480 s（直至 500 s 观察窗结束仅剩短暂推进）；异步流仅暂存 4 s，第 304 s 完成 `staging_completion` 立即恢复计算（CheckFreq 将拷贝与计算重叠，运行期开销 <3.5%[[6]](https://files.usenix.org/s3fs-public/cdn/fast21-mohan.pdf)）。
- **阶段二：后台异步持久化（耗时 $`\delta_{\text{persist}}`$）**。后台线程从第 304 s 起刷盘 90 s，至第 394 s 触发 `upload_completion`[[10]](https://docs.pytorch.org/docs/stable/distributed.checkpoint.html)，期间不阻塞 GPU。

![两阶段异步快照把训练阻塞从 180 秒缩至 4 秒](assets/19-training-job-control/fig-04.svg)

把 $`\delta_{\text{stage}}`$ 代入公式时，还要叠加两条边界：

- **单槽位背压下限**：为防撑爆锁页内存，下一次快照前上一轮 `upload_completion` 要先完成[[6]](https://files.usenix.org/s3fs-public/cdn/fast21-mohan.pdf)[[10]](https://docs.pytorch.org/docs/stable/distributed.checkpoint.html)，故间隔需满足 $`\tau \ge \gamma_{\text{safety}} \cdot \delta_{\text{persist}, p99}`$（常取 $`\gamma_{\text{safety}} \in [1.5, 3.0]`$），否则退化回同步等待。
- **后台未落盘脆弱窗**：在 `upload_completion` 完成前的 $`\delta_{\text{persist}}`$ 秒内，若节点掉电或失联，本地内存快照丢失，只能回退到上上一份完整检查点，以约 $`\delta_{\text{persist}} / (\tau + \delta_{\text{stage}})`$ 的条件概率额外多丢一轮 $`\tau`$。

要消掉远端盘脆弱窗，Gemini（SOSP 2023）利用训练网络空闲间隙将快照以双副本伙伴组冗余写入对等节点的宿主机 CPU 内存，单机故障 100%、双机故障在非同伙伴组时（16 机下占 93.3%）直接从邻居内存恢复，恢复速度提升逾 13 倍且支持每步快照[[7]](https://cs.rice.edu/~eugeneng/papers/SOSP23.pdf)；超大稀疏嵌入模型则可用 Check-N-Run 的差分与量化压缩写盘体积[[8]](https://www.usenix.org/system/files/nsdi22-paper-eisenman.pdf)。

### 2.4 万卡 ETTR 五档算例：单调保存间隔救不回超时损耗

固定万卡作业 $`M = 3.0\text{ h}`$（10,800 s），复算五种控制配置（`calc/19.py` 第 3 节）：

- **A. 同步落盘 + 默认超时（$`\tau = 60\text{ min}`$）**：$`\delta = 180\text{ s}`$，默认超时 $`D = 600\text{ s}`$[[11]](https://docs.pytorch.org/docs/stable/distributed.html)，重初始化加载 $`R_0 = 1,200\text{ s}`$。得 $`\text{ETTR} = 67.33\%`$（写盘 3.37%、重算 13.95%、检测 5.12%、重启 10.23%）。
- **B. 同步落盘 + Daly 最优（$`\tau^* = 30.89\text{ min}`$）**：仅调优间隔，重算降到 7.72%，写盘升至 6.81%，检测与重启合计仍占 15.35%，$`\text{ETTR}`$ 只微升至 $`70.12\%`$。
- **C. 异步两阶段 + 默认超时（$`\tau = 5\text{ min}`$）**：$`\delta_{\text{stage}} = 4\text{ s}`$，$`\delta_{\text{persist}} = 90\text{ s}`$（含脆弱窗附加回退）。写盘与重算压至 1.09% 与 1.89%，但受 $`D + R_0 = 30\text{ min}`$ 拖累，$`\text{ETTR}`$ 停在 $`81.67\%`$。
- **D. 异步两阶段 + 快检快启（$`\tau = 5\text{ min}`$）**：把故障检测压到 $`D = 45\text{ s}`$，$`O(n)`$ 协商与热备恢复压到 $`R_0 = 135\text{ s}`$，写盘、重算、检测、重启四项损耗分别为 1.27%、2.20%、0.41%、1.24%，$`\text{ETTR}`$ 达 $`94.88\%`$。
- **E. 跨机内存快照 + 快检快启（$`\tau = 1\text{ min}`$）**：$`\delta_{\text{stage}} = 1.5\text{ s}`$，无远端脆弱窗，$`D = 30\text{ s}, R_0 = 60\text{ s}`$，四项损耗分别为 2.41%、0.28%、0.28%、0.55%，$`\text{ETTR}`$ 达 $`96.48\%`$。

![单调保存间隔救不回超时，三管齐下 ETTR 达 94.88%](assets/19-training-job-control/fig-05.svg)

当 $`(D + R_0)/M = 1800/10800`$ 时，单外层因子 $`e^{-(D+R_0)/M} = 0.8465`$ 就把 ETTR 封死在 84.65% 以下；异步快照与快检快启要同时到位才能跨过 90%。

## 第 3 章 · 慢节点在线检测控制环：双轨评分、滑窗迟滞与换机盈亏线

单台仍在工作但变慢的节点足以拖慢数千张 GPU，且常伪装成缓慢的集合通信[[3]](https://arxiv.org/abs/2407.21783)。底层遥测与物理成因见 [OBS-18](https://zyaochen.github.io/sre-observability/18-gpu-rdma-hardware-telemetry/)、[NET-20](https://zyaochen.github.io/sre-network/20-gpu-fabric-sre/) 与 [CTL-18](./18-gpu-power-thermal-throttling.md)，本章聚焦作业控制器的信号剥离、防误杀迟滞与换机决策门槛。

### 3.1 剥离屏障等待假象：CUDA Event 计算计时与双轨归一化评分

如果直接统计每个 Rank 在 `all_reduce` 上的墙钟耗时，耗时最长的反而是最早算完、停在屏障里等别人的快卡。剥离等待假象靠两步：

- **单独包裹纯计算段并采集入屏障偏移**。MegaScale 通过 `CUDA Event` 尽量减少 CUDA 同步开销来记录前反向内核纯计算耗时，并记录各数据并行 Rank 进入 `reduce-scatter` 的时间戳：纯计算变慢指向 GPU 降频或宿主机喂数受阻；MegaScale 还借此发现两 Rank 启动通信的时间差随步数交替拉大（归因于关键路径代码段波动，如不规则垃圾回收与部分 PyTorch 算子抖动），修复后消除了 MFU 随步数下滑[[5]](https://www.usenix.org/system/files/nsdi24-jiang-ziheng.pdf)。
- **并行计算同构相对分与单卡个体分**。NVRx `straggler` 模块对窗口 $`w`$ 内样本取中位数 $`m_{w,i}`$，输出两个 $`(0,1]`$ 分数[[18]](https://github.com/NVIDIA/nvidia-resiliency-ext/blob/main/docs/source/straggler_det/usage_guide.rst)：

$$S_{\text{rel}}(w, i) = \frac{\min_{1 \le j \le G} m_{w,j}}{m_{w,i}}, \qquad S_{\text{indiv}}(w, i) = \frac{\min_{1 \le u \le w} m_{u,i}}{m_{w,i}}$$

横向对比组 $`G`$ 限定在相同并行角色（如同一流水线 Stage 的不同 DP 副本），捕获开局即慢的坏卡；个体分 $`S_{\text{indiv}}`$ 与自身历史最佳窗口比，捕获运行中途热降频或全机房集体退化。NVRx `identify_stragglers` 默认阈值均为 `0.75`（耗时偏慢 33.3%）[[18]](https://github.com/NVIDIA/nvidia-resiliency-ext/blob/main/docs/source/straggler_det/usage_guide.rst)；要抓 5%–10% 级别的慢卡，阈值需提至 `0.90`–`0.95` 并配强迟滞滤波。

### 3.2 滑窗迟滞：把 2,048 节点 24 小时误摘除率从 100% 压到 0.15%

先用 2 分钟窗口（如 60 步）中位数滤除单步白噪声后，后台刷盘、数据拉取或日志轮转仍会造成数十秒瞬态干扰。这与 [CTL-15](./15-canary-sequential-testing.md) 的多重比较同构：设单台健康节点在单个 2 分钟窗口偶发越界的假阳性率为 $`\alpha_1 = 0.1\%`$，在 $`N = 2,048`$ 节点、24 小时共 720 个窗口下，若单窗口越界即摘除（$`W = 1`$），单轮并发误报率达 $`1 - 0.999^{2048} = 87.11\%`$，24 小时误摘除率为 $`100.00\%`$。

引入连续 $`W`$ 个窗口越界才动作的迟滞门禁（中途恢复则计数归零），用吸收态马尔可夫链精确计算 2,048 节点 24 小时至少一次误摘除概率（`calc/19.py` 第 4B 节）：

![连续 3 个窗口迟滞把 24 小时误摘除压至 0.15%](assets/19-training-job-control/fig-06.svg)

- **$`W = 1`$（时延 2.0 min）**：单轮并发误报 87.11%，24 小时误摘除率 100.00%；
- **$`W = 2`$（时延 4.0 min）**：单轮并发误报 0.20%，但累积 720 个窗口后 24 小时误摘除率仍达 77.03%；
- **$`W = 3`$（时延 6.0 min）**：24 小时误摘除率压降逾 500 倍至 0.15%（0.1468%）；
- **$`W = 4`$（时延 8.0 min）**：24 小时误摘除率降至 0.0001%，以多等 6 分钟的代价消除了瞬态误杀。

### 3.3 慢卡主动换机的盈亏平衡线：执行器越慢，容忍带越宽

确认某节点持续拉低吞吐比例 $`s`$ 后，是否立即停机换卡取决于换机总耗时 $`C_{\text{swap}}`$ 与剩余期望连续运行窗口 $`T_{\text{rem}}`$（常取 $`M`$）。只有挽回的慢行损失大于换机停顿时才净赚算力：

$$s \cdot T_{\text{rem}} > C_{\text{swap}} \implies s > s_{\min} = \frac{C_{\text{swap}}}{T_{\text{rem}}}, \qquad S_{\text{rel}} \le 1 - s_{\min}$$

在 $`T_{\text{rem}} = 3.0\text{ h}`$（10,800 s）下对比三档换机速度（`calc/19.py` 第 4C 节）：

- **热备池快换（$`C_{\text{swap}} = 180\text{ s}`$）**：盈亏线 $`s_{\min} = 1.67\%`$（$`S_{\text{rel}} \le 0.983`$）。换掉 5% 慢卡单周期净赚 +6.0 min，换掉 10% 慢卡净赚 +15.0 min（MegaScale 摘除偏慢 10% 的机器后全作业 MFU 提升约 0.7%[[5]](https://www.usenix.org/system/files/nsdi24-jiang-ziheng.pdf)）。
- **常规重初始化（$`C_{\text{swap}} = 540\text{ s}`$）**：盈亏线 $`s_{\min} = 5.00\%`$（$`S_{\text{rel}} \le 0.950`$）。对 3%–5% 轻度退化宜打待替换标记，等下次例行检查点或中断顺带替换。
- **冷排队重调度（$`C_{\text{swap}} = 1,800\text{ s}`$）**：盈亏线升至 $`s_{\min} = 16.67\%`$（$`S_{\text{rel}} \le 0.833`$），强换 5% 或 10% 慢卡单周期反亏 21.0 min 或 12.0 min。

## 第 4 章 · 弹性重配与自动重启预算：看门狗、先隔离后补齐与多层重试止损

线上最昂贵的算力损耗常出在恢复动作失控：一个进程卡住导致几千张卡在通信内核里自旋空烧数小时，坏机器未隔离导致反复抽回原坏机，或两层编排器的重试上限连乘烧光数千卡时。

### 4.1 拦截死锁空转与压缩恢复耗时：看门狗、飞行记录仪与 $`O(n)`$ 建组

NVLink 远端访存挂起或 RDMA 死锁时，等待方 GPU 持续自旋轮询，`GPU-Util` 常显示 `100%`[[3]](https://arxiv.org/abs/2407.21783)[[26]](https://github.com/bigscience-workshop/bigscience/blob/master/train/tr11-176B-ml/chronicles.md)。把故障检测 $`D`$ 与恢复 $`R_0`$ 压进分钟级需对齐四项参数：

- **收紧集合通信超时与监控线程**。`init_process_group` 的 `timeout` 在 NCCL 后端默认 10 分钟（600 s），其他后端默认 30 分钟[[11]](https://docs.pytorch.org/docs/stable/distributed.html)；`nccl-legacy` 下 `TORCH_NCCL_ENABLE_MONITORING` 默认 `1`，看门狗线程自身卡死满 `TORCH_NCCL_HEARTBEAT_TIMEOUT_SEC`（默认 `480` s）无心跳时强制中止进程[[12]](https://docs.pytorch.org/docs/main/torch_nccl_environment_variables.html)。单步数秒的作业宜将 `timeout` 收紧至 60–120 s，心跳超时对齐至 120–180 s。
- **开启超时现场自动转储**。PyTorch Flight Recorder 默认维护容量为 `2000` 个通信事件的环形缓冲区（`TORCH_FR_BUFFER_SIZE` / `TORCH_NCCL_TRACE_BUFFER_SIZE` 默认 `2000`），配合 `TORCH_NCCL_DUMP_ON_TIMEOUT=1` 可在超时退出前转储各 Rank 挂起与已完成的通信序列，直接定位首个缺席的源头 Rank[[12]](https://docs.pytorch.org/docs/main/torch_nccl_environment_variables.html)[[13]](https://docs.pytorch.org/tutorials/unstable/flight_recorder_tutorial.html)。
- **打通单进程坏退到整步清场**。Slurm `srun` 的 `-W, --wait` 默认取 `WaitTime`（常为 `0`，即首个任务退出后无限等待其余任务）[[22]](https://slurm.schedmd.com/srun.html)，需显式加 `srun --wait=60 --kill-on-bad-exit=1` 并保持异步错误处理开启（PyTorch 2.x 环境变量已更名为 `TORCH_NCCL_ASYNC_ERROR_HANDLING`，默认 `3`、`torchrun` 默认设为 `1`[[12]](https://docs.pytorch.org/docs/main/torch_nccl_environment_variables.html)；早期版本如 BLOOM 2022 年用 `NCCL_ASYNC_ERROR_HANDLING=1`[[26]](https://github.com/bigscience-workshop/bigscience/blob/master/train/tr11-176B-ml/chronicles.md)）。PyTorch `LocalElasticAgent` 默认每 `0.1 s` 轮询子进程（`--monitor-interval=0.1`），在 `exit_barrier_timeout=300` s 与 `shutdown_timeout=30` s 内清场同组进程[[15]](https://github.com/pytorch/pytorch/blob/main/torch/distributed/run.py)[[16]](https://docs.pytorch.org/docs/stable/elastic/agent.html)。
- **消除建组控制面串行瓶颈**。`DynamicRendezvous` 默认 `join=600 s`、`last_call=30 s`、`close=30 s`、`heartbeat=5 s`[[17]](https://github.com/pytorch/pytorch/blob/main/torch/distributed/elastic/rendezvous/dynamic_rendezvous.py)，固定规模作业若误设 `min_nodes < max_nodes` 每次会白等 `last_call` 的 30 s；默认单线程 `TCPStore` 叠加 $`O(n^2)`$ 屏障在 2,048 卡上初始化通信组实测耗时 1,047 s，MegaScale 换用高并发异步存储并消去冗余屏障降为 $`O(n)`$ 后，2,048 卡压至 5 s 内、超万卡压至 30 s 内[[5]](https://www.usenix.org/system/files/nsdi24-jiang-ziheng.pdf)。

### 4.2 先隔离坏机再补齐节点：为什么小备机池挡不住未隔离故障机

若坏机器因停机后空载看似正常而直接放回容量为 $`N + S`$（作业需 $`N`$ 台，热备 $`S`$ 台）的资源池，下次随机重抽 $`N`$ 台时再次分回这台坏机的概率为（`calc/19.py` 第 5B 节）：

$$p_{\text{hit}}(1) = \frac{N}{N + S}, \qquad \mathbb{E}[\text{脱困前白白重排次数}] = \frac{p_{\text{hit}}(1)}{1 - p_{\text{hit}}(1)} = \frac{N}{S}$$

代入 OPT-175B 早期规模（$`N = 124`$ 台八卡主机共 992 卡，缓冲池 $`S = 4`$ 台）[[23]](https://arxiv.org/abs/2205.01068)[[28]](https://github.com/facebookresearch/metaseq/blob/main/projects/OPT/chronicles/56_percent_update.md)：池中留 1 台未隔离坏机时，重抽命中率达 $`124/128 = 96.88\%`$，期望白白重排 31.0 次；留 2 台未隔离坏机时命中率升至 $`99.93\%`$（期望白重排 1,353.7 次）；即便备机扩到充裕的 $`S = 32`$ 台，1 台未隔离坏机重抽率仍有 79.49%（期望白重排 3.9 次）。

因此备机池只能提供替补容量，不能替代隔离。重配顺序只能是单向门禁：先将疑似坏机移出调度池（Kubernetes `cordon` 加污点，或 Slurm `Prolog`/`Epilog` 返回非零退出码置为 `DRAIN`[[21]](https://slurm.schedmd.com/prolog_epilog.html)），再补入热备节点，后台异步对隔离机跑环回、RNIC 与邻机 AllReduce 压测[[5]](https://www.usenix.org/system/files/nsdi24-jiang-ziheng.pdf)；同时结合 28 天节点历史特征（XID 频次、工单、下线次数与作业失败率）识别逃过每 5 分钟一次周期性健康检查的柠檬节点[[4]](https://arxiv.org/abs/2410.21680)。

![先隔离坏机再从热备补齐可阻断原坏机重入循环](assets/19-training-job-control/fig-07.svg)

### 4.3 分层自动重启预算：防连乘放大、退出码分流与进度门禁

面对代码错误、确定性 OOM、连续 `NaN` 或全局存储故障，换多少台机器都会再次失败。若把多层重启器直接叠用，就会触发 [CTL-07](./07-retry-budget-deadline.md) 的重试连乘与 [CTL-12](./12-reconcile-automation-blast-radius.md) 的爆炸半径失控：

- **作业内弹性层**：`torch/distributed/run.py` 命令行 `--max-restarts` 默认为 `0`，Python `WorkerSpec` 默认 `3`，容错示例常设 `--max-restarts=3`[[14]](https://docs.pytorch.org/docs/stable/elastic/run.html)[[15]](https://github.com/pytorch/pytorch/blob/main/torch/distributed/run.py)[[16]](https://docs.pytorch.org/docs/stable/elastic/agent.html)。
- **集群编排层**：Kubernetes `Job` 的 `backoffLimit` 默认为 `6`（按 10 s、20 s……指数退避，封顶 10 min）[[19]](https://kubernetes.io/docs/concepts/workloads/controllers/job/)；`JobSet` 用 `failurePolicy.maxRestarts` 控制整组重建上限[[20]](https://jobset.sigs.k8s.io/docs/tasks/failure_policy/)。

把 `torchrun --max-restarts=3` 套进按节点索引配置 `backoffLimitPerIndex: 6` 的 Kubernetes Indexed Job 且不隔离坏机（普通并行 Job 的全局 `backoffLimit: 6` 会在首代 128 个 Pod 齐败时即刻超限终止；`calc/19.py` 第 5A 节）：1,024 卡作业单轮经历 10 min 超时加 2 min 初始化共 12 min，单代 Pod 内原地连撞 4 次（48 min），外层各索引再按指数退避重建 6 代 Pod（共 7 代）加 10.5 min 退避，合计执行 $`4 \times 7 = 28`$ 次超时尝试、耗时 346.5 min（5.78 h），空烧 5,913.6 GPU 小时而推进零步。

![分层预算与节点隔离将单次卡死空耗削减 97.4%](assets/19-training-job-control/fig-08.svg)

工程上应把重启预算拆成正交的三道门禁：

- **退出码与驱逐条件分流**：将配置、代码与确定性 OOM 映射为专用退出码（如 `42`），在子 Job 的 Kubernetes `podFailurePolicy` 中设为 `FailJob`，并在外层 `JobSet` 的 `failurePolicy` 中联动 `onJobFailureReasons: [PodFailurePolicy]` 执行 `FailJobSet` 立即止损（零次重试）；对带 `DisruptionTarget` 条件的维护驱逐或抢占设为 `Ignore`（`JobSet` 对应 `RestartJobSetAndIgnoreMaxRestarts`），安全重排且免扣故障配额[[19]](https://kubernetes.io/docs/concepts/workloads/controllers/job/)[[20]](https://jobset.sigs.k8s.io/docs/tasks/failure_policy/)。
- **内层零重试或单次吸收**：容器内 `torchrun --max-restarts` 设为 `0`（至多 `1`），把节点级异常直接上交外层执行先隔离后换机。
- **步数进度重置与滑窗熔断**：重启后至少持续推进 $`K_{\min} = 20`$ 步并完成一次检查点落盘，才清零连续无进展计数；若连续 3 次无进展，或 1 小时滑窗内重启满 4 次，立即转入 `Fail-Static` 停机告警并停止高优抢占。配合 1 min 快检与 2 min 快启，1,024 卡遭遇全局死锁的最坏损耗封顶在 9.0 min（153.6 GPU 小时），削减 97.4%。

## 第 5 章 · 典型故障与公开事故：原坏机重抽、存盘前崩溃、死锁空转与重入队级联

下面复盘三组公开训练记录与一个示意场景。

### 5.1 【公开事故】Meta OPT-175B（2021–2022 公开训练日志）：缺少隔离与缓冲池致重抽原坏机、检查点拉取挂死与整集群误删

Meta 在 OPT 论文与 `metaseq` 仓库编年史中公开了用 992 张 80GB A100（124 台八卡机；`final_update.md` 估算零中断工期时按 1,024 张 A100 折算约 33 天）训练 OPT-175B 的记录[[23]](https://arxiv.org/abs/2205.01068)[[24]](https://github.com/facebookresearch/metaseq/blob/main/projects/OPT/chronicles/27_percent_update.md)[[25]](https://github.com/facebookresearch/metaseq/blob/main/projects/OPT/chronicles/final_update.md)。两个月内因硬件故障经历至少 35 次手动重启、轮换超 100 台主机，另有估计 70 次以上自动重启；`12.xx` 主线笔记记录了约 90 次重启。

早期（2021 年 12 月初）算力主要耗在三处缺口上：

- **坏机未硬隔离叠加极小缓冲池**。12 月 3 日记录写明，当时缺乏充足缓冲机替换 ECC 报错节点，云控制台换单机需数小时，且多半又拿回同一台坏机器[[24]](https://github.com/facebookresearch/metaseq/blob/main/projects/OPT/chronicles/27_percent_update.md)（若按 124+4 池均匀重抽模型估算，单坏机命中率为 `124/128 = 96.88%`）；12 月 6 日 5 台主机同时故障，击穿仅 4 台的缓冲池，随后云厂商才增配 18 台缓冲机[[28]](https://github.com/facebookresearch/metaseq/blob/main/projects/OPT/chronicles/56_percent_update.md)。
- **并发读盘挂起拖长恢复**。每份检查点约 1.6 TB（992 个约 1.7 GB 文件），并发从对象存储下载时常不确定性挂死[[24]](https://github.com/facebookresearch/metaseq/blob/main/projects/OPT/chronicles/27_percent_update.md)。
- **扩池运维爆炸半径**。团队按日均坏 2 台机器申请补充 12 台缓冲机，12 月 21 日云支持团队操作时误删整个集群，恢复后又有 16 台机器未过自检[[25]](https://github.com/facebookresearch/metaseq/blob/main/projects/OPT/chronicles/final_update.md)。打通监控、自检与自动换机闭环后，圣诞至元旦间系统自动从 8 次硬件故障中恢复。

### 5.2 【公开事故】BigScience BLOOM-176B（2022 公开训练记录）：存盘前两步崩溃丢 7.3 h 与评估死锁空转逾 3 h

BigScience 在 Jean Zay 超算用 48 台八卡节点（384 张 80GB A100）加 4 台备用节点（32 张 A100）训练 BLOOM-176B，稳态单步约 105 s，保存 2.3 TB 检查点仅需 40 s[[26]](https://github.com/bigscience-workshop/bigscience/blob/master/train/tr11-176B-ml/chronicles.md)[[27]](https://github.com/bigscience-workshop/bigscience/blob/master/train/tr11-176B-ml/README.md)。除 2022-04-28 因缺乏分段算力探针被迫靠轮换 `sbatch --exclude` 二分排查单张慢卡（完整吞吐跌落数据见 [CTL-18](./18-gpu-power-thermal-throttling.md) 第 5.3 节）[[26]](https://github.com/bigscience-workshop/bigscience/blob/master/train/tr11-176B-ml/chronicles.md) 外，公开日志还记录了两处检查点与看门狗控制失灵：

- **保存间隔过宽撞上存盘前崩溃**。2022-03-21 13:34:34 一张 GPU 报 `c10::CUDAError: unknown error` 退出，距下一次存盘仅差 2 步，单次丢掉 7.3 小时工作；团队先改为 200 步，次日遇紧急维护再改为 `SAVE_INTERVAL=100`（约 2.92 小时）[[26]](https://github.com/bigscience-workshop/bigscience/blob/master/train/tr11-176B-ml/chronicles.md)。即便按 $`M = 24\text{ h}`$ 算，40 s 存盘对应的 Daly 最优间隔也仅 43.4 min（约 25 步），早期 250 步（7.29 h）敞口大了近 10 倍。
- **评估切换死锁与无看门狗空转**。2022-04-30 第 45,000 步完成首个验证集后发生评估死锁（48 节点现场未能抓出栈追踪，双节点复现显示 48 号节点 1 个进程卡在数据队列等待、其余进程分卡在 `broadcast`、`all_reduce` 与 `recv`，作者起初猜测该进程漏同步），384 卡 `GPU-Util` 显示 `100%` 空转超 3 小时且未触发通信超时，累计损失约 18 小时；5 月 9 日加评估前 `dist.barrier` 未能根治，5 月 18 日复发后定位为 PyTorch `DataLoader` 锁竞态并将验证集设为 `num_workers=0` 才消除死锁；针对崩溃不退出的另一顽疾则补上 `NCCL_ASYNC_ERROR_HANDLING=1`（管理员确认 Jean Zay 的 Slurm 原已默认配置 `KillWait=60` 与 `KillOnBadExit=1`[[22]](https://slurm.schedmd.com/srun.html)）[[26]](https://github.com/bigscience-workshop/bigscience/blob/master/train/tr11-176B-ml/chronicles.md)。

![DataLoader 死锁且未触发超时致 384 卡空转逾 3 小时](assets/19-training-job-control/fig-09.svg)

### 5.3 【公开事故】Meta AI 研究集群（HPCA 2025 论文披露）：1,024 卡作业循环重排 35 次，级联触发 548 次抢占

Kokolis 等人在 Meta 多租户研究集群（16,000 卡 RSC-1 与 8,000 卡 RSC-2）上记录了一起无上限重入队引发的级联损耗[[4]](https://arxiv.org/abs/2410.21680)。一个 1,024 卡作业遭遇 `NODE_FAIL` 后在自动重排机制下连续重入队 35 次，每次重调度都抢占在途低优任务，累计触发 548 次抢占、波及超过 7,000 张 GPU；整个 RSC-1 因硬件故障损失的有效算力中，有 16% 来自重调度造成的二阶抢占重算[[4]](https://arxiv.org/abs/2410.21680)。

同时，常规每 5 分钟运行的周期性健康检查与修复流程漏掉了 40 台柠檬节点（RSC-1 中 24 台占 1.2% 规模却影响每日 13% 作业，RSC-2 中 16 台占 1.7%）。上线聚合 28 天历史故障信号、人工整定阈值的柠檬节点检测机制后（检出节点超 85% 未通过硬件复检），512 卡以上大作业失败率从 14% 降至 4%[[4]](https://arxiv.org/abs/2410.21680)。

### 5.4 【示意】双层默认重启叠加未隔离坏卡：1,024 卡作业在 5.78 小时内空烧 5,913.6 GPU 小时

以下为按机制构造的示意场景，数字为算例。

某 128 节点（1,024 卡）预训练作业以 Kubernetes Indexed `Job` 运行，同时配置了容器内 `torchrun --max-restarts=3` 与按索引独立重试的 `backoffLimitPerIndex: 6`（`restartPolicy: Never`），未配 `podFailurePolicy` 与自动 `cordon`，NCCL 保持默认 10 分钟超时。凌晨 01:10，37 号节点一块光模块高误码卡住 RDMA 队列，但宿主机与设备插件仍显示 `Ready`。

其余 1,016 张卡在 `all_reduce` 自旋满 10 分钟超时退出；`torchrun` 在原容器内连跑 4 轮「2 分钟加载 + 10 分钟超时」（48 分钟）后容器退出；Job 控制器再按指数退避（合计 10.5 分钟）重建 6 代新 Pod，因 37 号节点未隔离，每代都被分回原节点并再跑满 4 轮超时。到 06:56:30，28 轮超时耗尽 346.5 分钟（5.78 小时），空烧 5,913.6 GPU 小时且步数零推进。将 `--max-restarts` 归零、通信超时收至 60 s、重排前先 `cordon` 源头节点并加「连续 3 次未推进满 20 步即熔断」后，同类死锁最坏耗时封顶在 9.0 分钟（153.6 GPU 小时）。

## 第 6 章 · Runbook：训练作业控制回路的检查项

以下阈值为万卡同步训练起点建议；占位参数按现场替换。

- [ ] **1. 实测作业级 MTBF 与 ETTR 基线**：统计近 14 天同规模意外中断次数与运行小时数求 $`M`$，用 `ml-goodput-measurement` 算 $`\text{ETTR}`$[[9]](https://github.com/AI-Hypercomputer/ml-goodput-measurement)。万卡 $`\text{ETTR} < 90\%`$ 时先拆写盘、重算、检测、重启四项占比。
- [ ] **2. 用 Daly 公式校准检查点间隔**：实测训练流暂存阻塞 $`\delta`$（异步取 `staging_completion` 耗时[[10]](https://docs.pytorch.org/docs/stable/distributed.checkpoint.html)），按 $`\tilde{\tau} = \sqrt{2\delta M}(1 + \xi/3 + \xi^2/9) - \delta`$ 核对间隔[[2]](https://doi.org/10.1016/j.future.2004.11.016)；写盘损耗率与重算率相差超 2 倍时调整周期。
- [ ] **3. 核对异步持久化的背压余量**：监控 `upload_completion` 的 p99 耗时，确认 $`\tau \ge 2 \cdot \delta_{\text{persist}, p99}`$，防止下一轮快照阻塞退化回同步写盘[[6]](https://files.usenix.org/s3fs-public/cdn/fast21-mohan.pdf)。
- [ ] **4. 收紧集合通信与监控线程超时**：将 `init_process_group` 的 `timeout` 从默认 600 s 改为 60–120 s[[11]](https://docs.pytorch.org/docs/stable/distributed.html)，核对 `TORCH_NCCL_ENABLE_MONITORING=1` 与 `TORCH_NCCL_HEARTBEAT_TIMEOUT_SEC=120`（默认 `480`）[[12]](https://docs.pytorch.org/docs/main/torch_nccl_environment_variables.html)。
- [ ] **5. 开启 Flight Recorder 超时转储**：注入 `TORCH_NCCL_TRACE_BUFFER_SIZE=2000`、`TORCH_NCCL_DUMP_ON_TIMEOUT=1` 与转储路径前缀[[13]](https://docs.pytorch.org/tutorials/unstable/flight_recorder_tutorial.html)，超时后先解析环形日志定位首个未入队 Rank。
- [ ] **6. 补齐单进程坏退整步清场**：Slurm 携带 `srun --wait=60 --kill-on-bad-exit=1` 覆盖默认 `WaitTime=0`[[22]](https://slurm.schedmd.com/srun.html)，确认 `TORCH_NCCL_ASYNC_ERROR_HANDLING` 非 `0`[[12]](https://docs.pytorch.org/docs/main/torch_nccl_environment_variables.html)，验证集 `DataLoader` 避免多进程锁竞态（如必要时设 `num_workers=0`[[26]](https://github.com/bigscience-workshop/bigscience/blob/master/train/tr11-176B-ml/chronicles.md)）。
- [ ] **7. 压缩 Rendezvous 与建组耗时**：固定规模作业锁死确定节点数，避免白等 `DynamicRendezvous` 默认 `last_call=30 s`[[17]](https://github.com/pytorch/pytorch/blob/main/torch/distributed/elastic/rendezvous/dynamic_rendezvous.py)；超 2,000 卡若建组超 60 s，替换单线程 `TCPStore`[[5]](https://www.usenix.org/system/files/nsdi24-jiang-ziheng.pdf)。
- [ ] **8. 部署纯计算分段双轨慢卡探针**：用异步 `CUDA Event` 或 NVRx `straggler` 只包裹纯计算段，在同构角色内算 `Relative` 分并跟踪单卡 `Individual` 分[[18]](https://github.com/NVIDIA/nvidia-resiliency-ext/blob/main/docs/source/straggler_det/usage_guide.rst)。
- [ ] **9. 设定慢卡滑窗迟滞与换机门槛**：窗口取 50–100 步（约 2 min）、连续越界阈值 $`W \ge 3`$；按 $`s_{\min} = C_{\text{swap}} / M`$ 算盈亏线，仅当 $`s > 1.5 \cdot s_{\min}`$ 时立即换机。
- [ ] **10. 落地先隔离后补位与柠檬节点拦截**：重排前先 `kubectl cordon <node>` 或由 Slurm `Prolog` 非零退出置 `DRAIN`[[21]](https://slurm.schedmd.com/prolog_epilog.html)，并用 28 天历史故障特征拦截间歇性坏机[[4]](https://arxiv.org/abs/2410.21680)。
- [ ] **11. 消除双层重启连乘**：将容器内 `torchrun --max-restarts` 设为 `0`（至多 `1`）[[15]](https://github.com/pytorch/pytorch/blob/main/torch/distributed/run.py)，跨机重建统一收口至 `JobSet` `maxRestarts`[[20]](https://jobset.sigs.k8s.io/docs/tasks/failure_policy/)。
- [ ] **12. 配置退出码止损与步数进度门禁**：子 Job 的 `podFailurePolicy` 对代码与确定性 OOM 退出码设 `FailJob`、对 `DisruptionTarget` 抢占设 `Ignore`[[19]](https://kubernetes.io/docs/concepts/workloads/controllers/job/)，并在外层 `JobSet` `failurePolicy` 中映射为 `FailJobSet`[[20]](https://jobset.sigs.k8s.io/docs/tasks/failure_policy/)；连续 3 次未推进满 20 步或 1 小时重启满 4 次立即停入 `Fail-Static`。

## 延伸阅读

- 📎 [CTL-07｜过载与准入｜重试预算与截止时间传播：重试放大算术、客户端自适应限流与 deadline 透传](./07-retry-budget-deadline.md)：多层重试连乘放大与全局重试预算。
- 📎 [CTL-12｜伸缩与编排｜协调循环与自动化爆炸半径：选主、reconcile 风暴、级联驱逐与速率护栏](./12-reconcile-automation-blast-radius.md)：自动驱逐循环的爆炸半径护栏。
- 📎 [CTL-18｜算力与流量护栏｜GPU 功耗墙与热降频：功率上限、时钟调节与同步训练中的慢节点放大](./18-gpu-power-thermal-throttling.md)：单卡功耗墙与热降频控制机制。
- 📎 [SYS-19｜AI 系统｜AI 存储与 Checkpoint 工程：数据供给瓶颈、GPUDirect Storage 与百 GB 秒级落盘](https://zyaochen.github.io/sre-system/19-ai-storage-checkpoint/)：异步检查点底层的锁页内存与并行存储实现。
- 📎 [SYS-20｜AI 系统｜异构调度与万卡节点 SRE：DRA/MIG、DCGM 遥测、Xid/ECC 自愈、降频与静默损坏](https://zyaochen.github.io/sre-system/20-gpu-cluster-sre/)：隔离节点的单机 Xid/ECC 诊断与自愈准入。
- 📎 [FAC-18｜AI 设施｜GPU 机群硬件故障统计：公开训练报告中的中断来源、故障率与备机比例](https://zyaochen.github.io/sre-facility/18-gpu-fleet-hardware-failures/)：硬件故障率分布与热备池容量测算。
- 📎 [OBS-18｜AI 遥测与成本｜万卡硬件与通信遥测：DCGM SM 有效利用率、毫秒级功率/PFC 微突发高频采样与训练慢节点（Straggler）定位](https://zyaochen.github.io/sre-observability/18-gpu-rdma-hardware-telemetry/)：高频遥测采样底座。
- 📎 [NET-20｜AI 基础设施｜万卡集群网络演进与运维：包喷洒、UEC、PD 分离 KV 网络、光模块闪断与慢节点定位](https://zyaochen.github.io/sre-network/20-gpu-fabric-sre/)：光模块闪断与网络侧慢节点排查。

## 参考文献

[1] John W. Young. A First Order Approximation to the Optimum Checkpoint Interval. Communications of the ACM 17(9), 530–531 (1974) [https://doi.org/10.1145/361147.361115](https://doi.org/10.1145/361147.361115)

[2] John T. Daly. A Higher Order Estimate of the Optimum Checkpoint Interval for Restart Dumps. Future Generation Computer Systems 22(3), 303–312 (2006) [https://doi.org/10.1016/j.future.2004.11.016](https://doi.org/10.1016/j.future.2004.11.016)

[3] Aaron Grattafiori, Abhimanyu Dubey, Abhinav Jauhri, Abhinav Pandey, et al. The Llama 3 Herd of Models. arXiv:2407.21783 (2024) [https://arxiv.org/abs/2407.21783](https://arxiv.org/abs/2407.21783)

[4] Apostolos Kokolis, Michael Kuchnik, John Hoffman, et al. Revisiting Reliability in Large-Scale Machine Learning Research Clusters. IEEE HPCA / arXiv:2410.21680 (2025) [https://arxiv.org/abs/2410.21680](https://arxiv.org/abs/2410.21680)

[5] Ziheng Jiang, Haibin Lin, Yinmin Zhong, et al. MegaScale: Scaling Large Language Model Training to More Than 10,000 GPUs. USENIX NSDI (2024) [https://www.usenix.org/system/files/nsdi24-jiang-ziheng.pdf](https://www.usenix.org/system/files/nsdi24-jiang-ziheng.pdf)

[6] Jayashree Mohan, Amar Phanishayee, Vijay Chidambaram. CheckFreq: Frequent, Fine-Grained DNN Checkpointing. USENIX FAST (2021) [https://files.usenix.org/s3fs-public/cdn/fast21-mohan.pdf](https://files.usenix.org/s3fs-public/cdn/fast21-mohan.pdf)

[7] Zhuang Wang, Zhen Jia, Shuai Zheng, et al. GEMINI: Fast Failure Recovery in Distributed Training with In-Memory Checkpoints. ACM SOSP (2023) [https://cs.rice.edu/~eugeneng/papers/SOSP23.pdf](https://cs.rice.edu/~eugeneng/papers/SOSP23.pdf)

[8] Assaf Eisenman, Kiran Kumar Matam, Steven Ingram, et al. Check-N-Run: A Checkpointing System for Training Deep Learning Recommendation Models. USENIX NSDI (2022) [https://www.usenix.org/system/files/nsdi22-paper-eisenman.pdf](https://www.usenix.org/system/files/nsdi22-paper-eisenman.pdf)

[9] AI-Hypercomputer Contributors. ML Goodput Measurement Library (`ml-goodput-measurement`) (2026) [https://github.com/AI-Hypercomputer/ml-goodput-measurement](https://github.com/AI-Hypercomputer/ml-goodput-measurement)

[10] PyTorch Contributors. Distributed Checkpoint - `torch.distributed.checkpoint` Documentation (2026) [https://docs.pytorch.org/docs/stable/distributed.checkpoint.html](https://docs.pytorch.org/docs/stable/distributed.checkpoint.html)

[11] PyTorch Contributors. Distributed Communication Package - `torch.distributed` Documentation (2026) [https://docs.pytorch.org/docs/stable/distributed.html](https://docs.pytorch.org/docs/stable/distributed.html)

[12] PyTorch Contributors. PYTORCH NCCL Backend Environment Variables Documentation (2026) [https://docs.pytorch.org/docs/main/torch_nccl_environment_variables.html](https://docs.pytorch.org/docs/main/torch_nccl_environment_variables.html)

[13] Chirag Pandya, Junjie Wang. Flight Recorder for Debugging Stuck Jobs — PyTorch Tutorials (2024) [https://docs.pytorch.org/tutorials/unstable/flight_recorder_tutorial.html](https://docs.pytorch.org/tutorials/unstable/flight_recorder_tutorial.html)

[14] PyTorch Contributors. `torchrun` (Elastic Launch) Documentation (2026) [https://docs.pytorch.org/docs/stable/elastic/run.html](https://docs.pytorch.org/docs/stable/elastic/run.html)

[15] PyTorch Contributors. PyTorch Source: `torch/distributed/run.py` (2026) [https://github.com/pytorch/pytorch/blob/main/torch/distributed/run.py](https://github.com/pytorch/pytorch/blob/main/torch/distributed/run.py)

[16] PyTorch Contributors. Elastic Agent - `torch.distributed.elastic.agent` Documentation (2026) [https://docs.pytorch.org/docs/stable/elastic/agent.html](https://docs.pytorch.org/docs/stable/elastic/agent.html)

[17] PyTorch Contributors. PyTorch Source: `torch/distributed/elastic/rendezvous/dynamic_rendezvous.py` (2026) [https://github.com/pytorch/pytorch/blob/main/torch/distributed/elastic/rendezvous/dynamic_rendezvous.py](https://github.com/pytorch/pytorch/blob/main/torch/distributed/elastic/rendezvous/dynamic_rendezvous.py)

[18] NVIDIA Corporation. NVIDIA Resiliency Extension (`nvidia-resiliency-ext`): Straggler Detection Usage Guide (2026) [https://github.com/NVIDIA/nvidia-resiliency-ext/blob/main/docs/source/straggler_det/usage_guide.rst](https://github.com/NVIDIA/nvidia-resiliency-ext/blob/main/docs/source/straggler_det/usage_guide.rst)

[19] The Kubernetes Authors. Kubernetes Documentation: Jobs (`backoffLimit` and `podFailurePolicy`) (2026) [https://kubernetes.io/docs/concepts/workloads/controllers/job/](https://kubernetes.io/docs/concepts/workloads/controllers/job/)

[20] Kubernetes SIGs. JobSet Documentation: Failure Policy (2026) [https://jobset.sigs.k8s.io/docs/tasks/failure_policy/](https://jobset.sigs.k8s.io/docs/tasks/failure_policy/)

[21] SchedMD. Slurm Workload Manager: Prolog and Epilog Guide (2026) [https://slurm.schedmd.com/prolog_epilog.html](https://slurm.schedmd.com/prolog_epilog.html)

[22] SchedMD. Slurm Workload Manager: `srun` Manual Page (2026) [https://slurm.schedmd.com/srun.html](https://slurm.schedmd.com/srun.html)

[23] Susan Zhang, Stephen Roller, Naman Goyal, et al. OPT: Open Pre-trained Transformer Language Models. arXiv:2205.01068 (2022) [https://arxiv.org/abs/2205.01068](https://arxiv.org/abs/2205.01068)

[24] Susan Zhang, Stephen Roller, Naman Goyal, Sam Shleifer, Myle Ott. Chronicles of OPT Development: 27% Update (`metaseq`) (2021) [https://github.com/facebookresearch/metaseq/blob/main/projects/OPT/chronicles/27_percent_update.md](https://github.com/facebookresearch/metaseq/blob/main/projects/OPT/chronicles/27_percent_update.md)

[25] Susan Zhang, Stephen Roller, Naman Goyal, Sam Shleifer. Chronicles of OPT Development: 175B Training Run Completed (`metaseq/final_update.md`) (2022) [https://github.com/facebookresearch/metaseq/blob/main/projects/OPT/chronicles/final_update.md](https://github.com/facebookresearch/metaseq/blob/main/projects/OPT/chronicles/final_update.md)

[26] BigScience Workshop. BLOOM-176B Training Chronicles (`tr11-176B-ml/chronicles.md`) (2022) [https://github.com/bigscience-workshop/bigscience/blob/master/train/tr11-176B-ml/chronicles.md](https://github.com/bigscience-workshop/bigscience/blob/master/train/tr11-176B-ml/chronicles.md)

[27] BigScience Workshop. BLOOM-176B Training Setup (`tr11-176B-ml/README.md`) (2022) [https://github.com/bigscience-workshop/bigscience/blob/master/train/tr11-176B-ml/README.md](https://github.com/bigscience-workshop/bigscience/blob/master/train/tr11-176B-ml/README.md)

[28] Susan Zhang, Stephen Roller, Anjali Sridhar, Naman Goyal, Sam Shleifer, Myle Ott. Chronicles of OPT Development: Update on 175B Training Run: 56% through (`metaseq`) (2021) [https://github.com/facebookresearch/metaseq/blob/main/projects/OPT/chronicles/56_percent_update.md](https://github.com/facebookresearch/metaseq/blob/main/projects/OPT/chronicles/56_percent_update.md)

---

上一篇：[CTL-18｜算力与流量护栏｜GPU 功耗墙与热降频：功率上限、时钟调节与同步训练中的慢节点放大](./18-gpu-power-thermal-throttling.md) · [目录](./README.md) · 下一篇：[CTL-20｜算力与流量护栏｜全局切流作为控制器：切流速率、缓存冷启动、惊群与切回的迟滞](./20-global-traffic-shift-control.md)
