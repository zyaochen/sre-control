# CTL-23｜算力与流量保护｜概率型 Agent 接入控制环：Simplex 安全壳、控制障碍函数与零 LLM 确定性接管

> 把大语言模型或多 Agent 编排体接进生产控制环，等于在原本由确定性代码组成的反馈回路里引入一个增益不平稳、输出带幻觉脉冲、时延在 5 s 到 45 s 之间剧烈波动的概率型决策器。直连闭环会在相位裕度塌陷与多步慢漂移下失稳；让概率型 Agent 长期安全运行于生产系统，必须用航空级 Simplex 安全壳将其降级为候选建议者，在执行器入口叠加因果鲁棒离散控制障碍函数（DCBF）投影、不对称迟滞加平均驻留时间切换，以及滑动窗口积分预算，同时确保基线控制器与带外切断开关对 LLM 推理栈保持零运行时依赖。

## 核心结论

- **长且抖动的推理时延会直接击穿经典闭环稳定性**：在一阶加纯滞后对象（$`T_p = 10\text{ s}`$、标称增益 $`K_0 = 2.0`$）上，传统 100 ms 确定性回路拥有 $`119.0^\circ`$ 相位裕度与 $`K_{\max} = 157.72`$；换成工具调用与多步推理 Agent 后，端到端时延到 12.09 s 时相位裕度归零，15 s 跌至 $`-28.9^\circ`$，30 s 跌至 $`-177.7^\circ`$ 且 $`K_{\max}`$ 暴跌 122 倍至 1.29（`calc/23.py` 模型 1）。即便调低增益，非平稳幻觉脉冲仍会破坏李雅普诺夫单调收敛[[10]](https://www.cds.caltech.edu/~murray/books/AM08/pdf/fbs-public_24Jul2020.pdf)[[11]](https://doi.org/10.1002/047166880X)。
- **Simplex 安全壳配离散 CBF 投影，把安全证明剥离到确定性代码**：借鉴航空飞控 Simplex 架构[[1]](https://doi.org/10.1109/ms.2001.936213)[[2]](https://doi.org/10.1109/acc.1998.703255)，概率型 Agent 只产出候选动作，执行权归属零 LLM 基线控制器与安全监督器。监督器施加离散控制障碍函数约束 $`\Delta h(x_k, u_k) + \alpha h(x_k) \ge 0`$[[7]](https://arxiv.org/abs/1903.11199)[[8]](https://www.roboticsproceedings.org/rss13/p73.pdf)。三 AZ 集群算例中，面对第 5 步 -40%（-12,000 req/s）幻觉排空与随后流量突增，无约束 Agent 造成 15 步越界、11 步过载丢流，因果鲁棒 DCBF（$`\alpha = 0.35`$）把脉冲裁回 -870 req/s，全程 0 越界、0 过载（模型 2）。
- **无迟滞切换会在噪声边界自激振荡，必须叠加不对称回差与平均驻留时间**：按切换系统平均驻留时间（ADT）理论，当基线衰减率 $`\lambda_s = 0.02\text{ s}^{-1}`$、切换跃迁 $`\mu = 2.5`$ 时，平均驻留时间必须高于 $`\tau_a^* = \ln\mu/\lambda_s = 45.81\text{ s}`$[[12]](https://doi.org/10.1109/37.793443)[[13]](https://doi.org/10.1109/CDC.1999.831330)。24 小时噪声仿真里，零迟滞切换每小时翻转 152.29 次、累积损失 4.255% 容量；不对称回差（0.10/0.16）叠 300 s 驻留与连续 6 拍确认，把翻转压到 7.46 次/时、损失降至 0.326%（模型 3）。
- **单步限幅防不住慢漂移，必须叠加滑动窗口积分预算与单调底线**：模型 4 算例里，漂移 Agent 每 5 分钟发出 -4.5% 微步缩容，12 步全部通过 5% 单步检查，乘法累积却吃掉 42.5% 容量（第 4 步破 85% 底线，第 8 步破 70% 负载线）。叠加 60 分钟 15% 积分预算与 85% 单调底线后，第 4 步被精准截停在 85.0%，后续 8 步全拦。
- **恢复回路一旦与 LLM 栈共享命运，高可用会被循环依赖拖垮**：按静态稳定与故障隔离原则[[14]](https://aws.amazon.com/builders-library/static-stability-using-availability-zones/)[[16]](https://docs.aws.amazon.com/whitepapers/latest/aws-fault-isolation-boundaries/control-planes-and-data-planes.html)，在年均 24 次故障、自动止血 2 min、死锁后人工接管 60 min 的算例中，零 LLM 基线年停机 48.1 min（99.9908%，4.04 个 9）；当恢复回路与 LLM 栈存在 60% 共模耦合（$`\beta = 0.60`$）时，年停机暴涨 18.5 倍至 888.8 min（2.77 个 9）；缺带外切断开关时更扩大至 1,323.6 min（27.5 倍，模型 5）。

本篇在全书四个维度里的位置：[CTL-01](./01-feedback-loop-anatomy.md) 到 [CTL-20](./20-global-traffic-shift-control.md) 讨论的都是确定性控制器，本篇把同一套四维框架推进到概率型 Agent 回路——信号与时延维度量化 5–45 s 推理长尾对相位裕度的摧毁；增益与稳定维度用 Simplex、离散 CBF 与 ADT 驻留替代线性稳定假设；执行与爆炸半径维度解决多步慢漂移与执行器侧 OPA/CEL 校验；保护机制与回退维度论证零 LLM 基线与带外切断的不可妥协性。姊妹书分工：多 Agent 仲裁与值班指挥见 [SRE-RunBook](https://zyaochen.github.io/sre-runbook/)；提示词注入与零信任防欺骗见 [SRE-Security](https://zyaochen.github.io/sre-security/)；TLA+/TLC 形式化验证与仿真见 [可靠性形式化验证与故障仿真](https://zyaochen.github.io/reliability-verification/)；一线现场取证见 [生产故障现场取证与排障实录](https://zyaochen.github.io/sre-debugging-labs/)。文中公开资料核对于 2026 年 12 月。

![Simplex 用确定性监督器和基线控制器包住概率型 Agent](assets/23-probabilistic-agent-simplex-control/fig-01.svg)

| 章节 | 回答的线上问题 | 核心机制 | 对应算例与工具 |
|---|---|---|---|
| 第 1 章 · 概率型 Agent 击穿经典假设 | 为什么直接把 Agent 接进闭环必然振荡或发散 | FOPDT 相位裕度塌陷、临界增益暴跌、非平稳幻觉脉冲 | `calc/23.py` 模型 1、图 2、图 3 |
| 第 2 章 · Simplex 与离散 CBF 投影 | 怎样在不重训模型的前提下从数学上保证零越界 | 三元 Simplex 安全壳、因果鲁棒 DCBF、闭式二次投影 | `calc/23.py` 模型 2、图 1、图 4 |
| 第 3 章 · 切换迟滞与驻留时间 | 为什么会在 Agent 与基线间高频翻转，如何标定参数 | 不对称回差、平均驻留时间 ADT 下界、连续清洁窗口 | `calc/23.py` 模型 3、图 5 |
| 第 4 章 · 多步慢漂移与执行校验 | 单步 5% 限幅为什么防不住连续微调，校验放哪一层 | 滑动窗口积分预算、单调容量底线、OPA/CEL 四道校验链 | `calc/23.py` 模型 4、图 6、图 8 |
| 第 5 章 · 循环依赖与零 LLM 接管 | 推理网关与集群一起挂了怎么办，耦合度多高会丢掉几个 9 | 静态稳定、共模耦合系数 $`\beta`$、本地零 LLM 基线与带外切断 | `calc/23.py` 模型 5、图 7 |
| 第 6 章 · Runbook | 上线前验收哪些数学边界，值班遇异常怎么接管与回滚 | 12 条可执行检查项与带外命令模板 | 准入策略、模拟脚本、看门狗配置 |

## 第 1 章 · 概率型 Agent 为什么会击穿经典控制环假设

经典反馈控制之所以能在高并发分布式系统里可靠工作，依赖三个很少被明文写进架构文档的默认前提：控制器从读入观测到产出动作的时延短且上界确定；给定相同误差输入，控制器输出确定、连续且满足某种单调性（误差变大时纠偏动作不会突然反向或跃升十倍）；控制律本身可以用闭式方程、状态机或单调代数不等式分析其最坏行为[[10]](https://www.cds.caltech.edu/~murray/books/AM08/pdf/fbs-public_24Jul2020.pdf)[[11]](https://doi.org/10.1002/047166880X)。大语言模型驱动的概率型 Agent 同时打破了这三条前提。

### 1.1 把概率型 Agent 放进反馈回路的五个环节

按 [CTL-01](./01-feedback-loop-anatomy.md) 的标准解剖口径，把一条由 LLM Agent 参与线上容量或流量调节的回路拆开，可以看到扰动源已经从被控对象扩散到了控制器内部：

| 回路要素 | 确定性控制器（如 HPA / Envoy / PID） | 概率型 Agent 控制器 | 新增的控制风险 |
|---|---|---|---|
| 传感器 | 结构化指标流（QPS、p99、CPU、健康检查），采样周期固定 | 指标 + 日志片段 + 告警文本 + Trace 摘要 + RAG 历史文档 | 上下文截断、窗口错位、日志里混入不可信外部文本 |
| 控制器 | 确定性代数公式或有限状态机，微秒至毫秒级执行 | 自回归 Token 生成 + 多轮工具调用 + 可选多 Agent 讨论 | 时延 5–45 s 且重尾；同输入异输出；非平稳增益与幻觉跳变 |
| 执行器 | 直接写副本数、权重、并发上限，受固定速率上限约束 | 通过 Tool Call / MCP 调用集群 API、流量网关或配置平台 | 参数单位幻觉（把百分比写成绝对数）、目标选择器写宽 |
| 被控对象 | 多 AZ 服务集群、缓存、连接池与数据库 | 同一套生产集群 | 在 Agent 思考的数十秒内对象状态已发生显著漂移 |
| 故障域 | 本地进程或同区控制面，资源开销极小 | 外部或共享 GPU 推理池、模型网关、向量库、工具代理 | 推理集群拥塞、限流、超时，甚至与被控集群形成循环依赖 |

NIST 人工智能风险管理框架（AI RMF 1.0）与生成式 AI 专项档案（NIST AI 600-1）均指出，大语言模型输出具有概率性、上下文敏感与非单调泛化特征，离线高均值准确率不能等价为运行时安全保证[[19]](https://nvlpubs.nist.gov/nistpubs/ai/nist.ai.100-1.pdf)[[20]](https://nvlpubs.nist.gov/nistpubs/ai/NIST.AI.600-1.pdf)。OWASP LLM Top 10 也将过度代理权与间接提示词注入列为核心风险：异常请求把诱导文本打进日志，Agent 排障拉取日志后就会被污染[[24]](https://genai.owasp.org/llm-top-10/)。安全纵深防御见 [SRE-Security](https://zyaochen.github.io/sre-security/)；从控制论视角看，无论偏差源于随机采样、权重静默升级还是日志投毒，后果完全一致——控制器映射不再满足有界增益与李雅普诺夫单调性。

### 1.2 非平稳增益与幻觉脉冲：李雅普诺夫单调性为什么不再成立

在 [CTL-04](./04-oscillation-stability.md) 中，证明闭环稳定靠构造正定李雅普诺夫函数 $`V(x) > 0`$（$`V(0) = 0`$），并保证每拍能量严格衰减：

$$\Delta V(x_k) = V(x_{k+1}) - V(x_k) \le -\gamma \|x_k\|^2 < 0$$

线性 PI 或 AIMD 控制器满足扇区有界条件：动作符号与误差一致，且幅度被固定 Lipschitz 常数 $`L_c`$ 锁住，即 $`|u(e_1) - u(e_2)| \le L_c |e_1 - e_2|`$[[10]](https://www.cds.caltech.edu/~murray/books/AM08/pdf/fbs-public_24Jul2020.pdf)。概率型 Agent 从三处打破这一前提：

- **非平稳有效增益**：同样一份延迟升高 20% 的快照，随采样温度、上下文长度或模型版本变化，上一拍可能输出「维持观察」（$`K_{\text{eff}} = 0`$），下一拍却输出「立刻缩减某区 40% 权重」（$`K_{\text{eff}} \gg K_{\max}`$），全局 Lipschitz 上界不存在。
- **符号翻转**：面对 [CTL-01](./01-feedback-loop-anatomy.md) 与 [CTL-03](./03-metastable-failures.md) 的反直觉信号（下游卡死导致上游 CPU 下降），Agent 容易按字面语义误判为资源闲置而触发缩容，把负反馈变成正反馈。
- **离散幻觉脉冲**：长上下文、工具部分超时或单位换算错误会偶发产出离群跳变（例如把「摘除 3 个异常 Pod」写成「副本数设为 3」或把 4% 错写成 40%）。提示词只能调整条件概率分布，无法把概率采样变成数学硬不变量。

### 1.3 长且抖动的推理时延如何吞噬相位裕度（模型 1）

即便假设概率型 Agent 永远不产生幻觉、符号永远正确、增益完全恒定，仅靠它自身难以消除的推理与工具调用时延，也足以把一个原本设计良好的闭环推向发散。

把生产服务的容量或流量调节抽象为经典的一阶加纯滞后（FOPDT）被控对象[[10]](https://www.cds.caltech.edu/~murray/books/AM08/pdf/fbs-public_24Jul2020.pdf)[[11]](https://doi.org/10.1002/047166880X)：

$$G(s) = \frac{K_p e^{-\tau s}}{T_p s + 1}$$

其中 $`T_p`$ 是服务本身对控制动作的惯性时间常数（包含队列排空、连接迁移与基础指标汇聚时间，本算例取示意值 $`T_p = 10.0\text{ s}`$），$`K_p = 1.0`$ 为归一化静态增益，$`\tau`$ 是控制回路中的纯滞后总时延（传感器采样与聚合延迟 + 控制器计算/推理时延 + 执行器下发时延）。设比例控制器的标称环路增益为 $`K_0 = K_c K_p = 2.0`$，开环传递函数为：

$$L(j\omega) = \frac{K_0 e^{-j\omega\tau}}{1 + j\omega T_p}$$

当 $`K_0 > 1`$ 时，开环幅值穿越频率 $`\omega_{gc}`$（满足 $`|L(j\omega_{gc})| = 1`$）只取决于 $`K_0`$ 和 $`T_p`$，与纯滞后 $`\tau`$ 无关：

$$\omega_{gc} = \frac{\sqrt{K_0^2 - 1}}{T_p} = \frac{\sqrt{3}}{10.0} \approx 0.1732\text{ rad/s}$$

但纯滞后 $`e^{-j\omega\tau}`$ 会在频率 $`\omega`$ 处线性扣减 $`\omega\tau`$ 弧度的相位，导致相位裕度（Phase Margin，PM）随 $`\tau`$ 线性塌陷：

$$\text{PM}(\tau) = 180^\circ - \frac{180^\circ}{\pi}\left(\arctan(\omega_{gc} T_p) + \omega_{gc}\tau\right)$$

当 $`\text{PM}(\tau) = 0^\circ`$ 时达到临界失稳时延：

$$\tau_{\text{crit}} = \frac{\pi - \arctan(\omega_{gc} T_p)}{\omega_{gc}} = \frac{2\pi/3}{\sqrt{3}/10} \approx 12.09\text{ s}$$

与此同时，系统在任意给定纯滞后 $`\tau > 0`$ 下所能承受的临界最大增益 $`K_{\max}(\tau)`$ 由相位穿越频率 $`\omega_{pc}`$（满足 $`\arctan(\omega_{pc} T_p) + \omega_{pc}\tau = \pi`$）唯一决定：

$$K_{\max}(\tau) = \sqrt{1 + (\omega_{pc} T_p)^2}$$

用 `calc/23.py` 中的 `model1_llm_delay_phase_margin` 对传统确定性控制器（0.1 s–2 s）和概率型 Agent（5 s–45 s，覆盖单轮推理、多工具查证、多步思维链与网关拥塞长尾）做完整扫描，结果如下：

![推理时延超过 12.09 s 后相位裕度转负，直连闭环必然发散](assets/23-probabilistic-agent-simplex-control/fig-02.svg)

| 控制回路形态 | 端到端时延 $`\tau`$ | 相位裕度 PM | 相位穿越频率 $`\omega_{pc}`$ | 临界最大增益 $`K_{\max}`$ | 相对 $`K_0=2.0`$ 的增益裕度 | 闭环动态状态 |
|---|---:|---:|---:|---:|---:|---|
| 本地确定性内联控制 | 0.10 s | 119.0° | 15.7714 rad/s | 157.72 | +37.9 dB | 强阻尼，迅速收敛 |
| 确定性快回路 | 1.00 s | 110.1° | 1.6320 rad/s | 16.35 | +18.3 dB | 强阻尼，平滑收敛 |
| 确定性控制面周期 | 2.00 s | 100.2° | 0.8443 rad/s | 8.50 | +12.6 dB | 良好阻尼 |
| 单轮快模型 Agent | 5.00 s | 70.4° | 0.3673 rad/s | 3.81 | +5.6 dB | 可稳定，但抗扰余量已缩水 |
| 工具调用型 Agent（p50） | 10.00 s | 20.8° | 0.2029 rad/s | 2.26 | +1.1 dB | 严重欠阻尼，持续振铃 |
| 临界稳定边界 | 12.09 s | 0.0° | 0.1732 rad/s | 2.00 | 0.0 dB | 等幅振荡临界点 |
| 多步 CoT Agent（p90） | 15.00 s | -28.9° | 0.1450 rad/s | 1.76 | -1.1 dB | 不稳定，振幅指数发散 |
| 多 Agent / 拥塞网关（p99） | 30.00 s | -177.7° | 0.0819 rad/s | 1.29 | -3.8 dB | 剧烈发散，反相施压 |
| 推理重试积压尾延 | 45.00 s | -326.6° | 0.0581 rad/s | 1.16 | -4.8 dB | 完全失控 |

把 $`K_{\max}`$ 画成对数柱状图，退化幅度更加直观：时延从 0.1 s 拉长到 30 s 时，系统能承受的最大环路增益从 157.72 暴跌到 1.29，缩小了 122 倍；到 45 s 时仅剩 1.16，几乎不再允许任何有意义的闭环纠偏增益。

![时延从 0.1 s 拉长到 30 s，系统能承受的增益上限暴跌 122 倍](assets/23-probabilistic-agent-simplex-control/fig-03.svg)

在 `calc/23.py` 的 400 s 离散时域仿真（步长 0.1 s，单位阶跃目标 $`r = 1.0`$，理论稳态值 $`K_0 / (1 + K_0) = 0.667`$）里，这一相变一目了然：

- **确定性回路（$`\tau = 1.0\text{ s}`$）**：峰值仅 0.667，无过冲，末段摆幅 0.0000，平稳收敛。
- **工具链 Agent p50（$`\tau = 10.0\text{ s}`$）**：峰值冲到 1.331（相对稳态过冲近 100%），400 s 后末段仍有 0.0720 的余振；一旦此时遭遇一次负载波动，就会与控制动作同相叠加。
- **多步 CoT Agent p90（$`\tau = 15.0\text{ s}`$）**：400 s 内峰值膨胀至 11.618，末段摆幅扩大至 20.9724，直接触发发散判据。
- **保守低增益仍挡不住幻觉脉冲**：把 Agent 增益大幅下调至 $`K = 1.2`$（稳态值 0.545）并在 $`\tau = 10.0\text{ s}`$ 下运行，常规阶跃确实稳定；但如果在 $`t \in [40, 50)\text{ s}`$ 注入一个幅度为 -3.5 的单轮幻觉脉冲，系统输出立刻反向打穿零点跌至 $`y_{\min} = -1.618`$，相对正常稳态 0.545 偏离达 2.163（近稳态值的 4 倍）。

LLM 推理时延随上下文长度、输出 Token 数与并发排队剧烈波动：许多团队按 p50（5–8 s）验算觉得相位裕度充足，但恰恰在故障爆发、告警激增与网关排队时，端到端时延跳到 p99（30–45 s），瞬间越过 $`\tau_{\text{crit}}`$。结论很硬：时间常数短于 Agent p99 推理时延的实时主环绝不能直连概率型 Agent，必须将确定性快主环与概率优化慢环解耦。

适用前提与失效边界：上述 FOPDT 推导假设对象线性且无饱和；真实集群叠加上 [CTL-02](./02-queueing-for-controllers.md) 的排队非线性与 [CTL-03](./03-metastable-failures.md) 的亚稳态效应只会进一步收窄稳定域。若被控过程本身是小时级超慢任务（如 $`T_p = 3600\text{ s}`$ 的离线配额），45 s 时延不再是主要瓶颈，但后文的幻觉脉冲与慢漂移约束仍不可省略。

## 第 2 章 · 航空级 Simplex 安全壳与离散控制障碍函数（DCBF）

无法对概率模型给出全输入空间的稳定证明时，航空飞控与安全关键系统给出了成熟解法：Simplex 架构配控制障碍函数（CBF）安全过滤器。

### 2.1 从航空飞控到生产控制面：Simplex 三元结构的隔离原则

Seto、Krogh、Sha 与 Chutinan（1998）提出 Simplex 架构[[2]](https://doi.org/10.1109/acc.1998.703255)，Lui Sha（2001）将其提炼为「用简单性驾驭复杂性」原则[[1]](https://doi.org/10.1109/ms.2001.936213)：既然复杂高性能控制器无法彻底证明无缺陷，就必须把「安全性」和「高性能」拆成独立子系统（见图 1）：

- **高性能不可信控制器（HPC）**：即概率型 LLM Agent 或多 Agent 编排体，擅长结合日志、变更与拓扑做多维归因优化，但仅能输出候选动作 $`u_{\text{agent}, k}`$，无权直连执行器。
- **确定性基线控制器（HAC）**：体量小、逻辑可审计或形式化验证的零 LLM 控制律（本地自适应并发、静态比例弃载、多 AZ 固定容量保护），不求成本极致，但拥有明确的可恢复稳定域。
- **确定性安全监督器（Safety Supervisor）**：运行在独立故障域，亚毫秒级读取可信遥测 $`x_k`$，校验 $`u_{\text{agent}, k}`$ 是否越界、超时或超预算；不安全时经滤波器投影回安全集，或无条件切给 HAC[[3]](https://doi.org/10.1109/RTAS.2009.20)[[4]](https://doi.org/10.1145/2723871)。

后续研究将边界一路推向 AI 控制：Bak 等人（2009）把隔离扩至操作系统与硬件看门狗[[3]](https://doi.org/10.1109/RTAS.2009.20)；Johnson、Bak、Caccamo 与 Sha（2016）引入实时可达集缩小静态包络保守性[[4]](https://doi.org/10.1145/2723871)；Phan 等人提出 Neural Simplex（arXiv:1908.00528，2019；NFM 2020），面向神经网络控制器设计滞回接管框架[[5]](https://arxiv.org/abs/1908.00528)。落地到 SRE，核心是压缩可信计算基（TCB）：监督器加 HAC 仅保留纯确定性代码，零模型调用、零向量库查询，使安全证明责任完全落在可审计代码上。

### 2.2 离散控制障碍函数（DCBF）的前向不变安全集与因果鲁棒投影

经典 Simplex 偏二值切换：候选动作一旦踩线立刻整拍切回基线。而在容量与流量控制中，Agent 方向常正确、只是步子迈大，若在监督器内嵌入离散控制障碍函数（DCBF）安全过滤器，可先做最小侵入式投影，仅在约束不可行或逼近失稳红线时硬切 HAC[[6]](https://arxiv.org/abs/1609.06408)[[7]](https://arxiv.org/abs/1903.11199)。

定义安全状态集合 $`\mathcal{S} = \{ x \in \mathbb{R}^n : h(x) \ge 0 \}`$。以三 AZ 服务为例，令 $`x_k = C_{\text{avail}, k}`$ 为第 $`k`$ 拍健康承载容量（req/s），实时负载 $`L_k`$，要求同时保留 $`\delta = 0.20`$ 安全余量与最低副本容量底线 $`C_{\min}`$（额定 30,000 req/s 的 65%，即 19,500 req/s），则障碍函数定义为：

$$h(x_k) = x_k - R_k, \qquad R_k = \max\left((1 + \delta) L_k,\; C_{\min}\right)$$

$`h(x_k)`$ 即当前距过载或底线的安全余量。只要 $`h(x_0) \ge 0`$ 且每步满足 Agrawal 与 Sreenath 给出的离散 CBF 条件[[8]](https://www.roboticsproceedings.org/rss13/p73.pdf)[[9]](https://arxiv.org/abs/2007.11718)：

$$\Delta h(x_k, u_k) + \alpha h(x_k) \ge 0 \iff h(x_{k+1}) \ge (1 - \alpha) h(x_k), \qquad \alpha \in (0, 1]$$

由归纳法得 $`h(x_k) \ge (1 - \alpha)^k h(x_0) \ge 0`$ 对所有 $`k \ge 0`$ 恒成立，保证安全集前向不变。$`\alpha`$ 限定单步最多消耗剩余安全余量的比例（如 $`\alpha = 0.35`$ 最多吃掉 35%），越近边界允许缩减幅度越趋近于 0。

考虑线上因果约束：第 $`k`$ 拍决策时只能读到当前负载 $`L_k`$，看不见 $`L_{k+1}`$。工程上须采用因果鲁棒离散 CBF（Robust DCBF）：按历史流量爬坡标定单拍最大负载跃升上界 $`\bar{d}_L`$（如每 30 s 最多跳升 1,200 req/s，对应安全需求增幅上界 $`\bar{d}_R = (1 + \delta)\bar{d}_L = 1{,}440\text{ req/s}`$），求解以最小偏离 Agent 建议为目标的凸二次规划（CBF-QP）[[6]](https://arxiv.org/abs/1609.06408)：

$$u_{\text{safe}, k} = \arg\min_{u \in [u_{\min}, u_{\max}]} \frac{1}{2}\left(u - u_{\text{agent}, k}\right)^2 \quad \text{s.t.} \quad u \ge R_k + \bar{d}_R - x_k + (1 - \alpha)\max(h(x_k), 0)$$

标量容量控制无需迭代求解器，直接给出微秒级闭式投影：

$$u_{\text{safe}, k} = \operatorname{clip}\Big(\max\big(u_{\text{agent}, k},\; R_k + \bar{d}_R - x_k + (1 - \alpha)\max(h(x_k), 0)\big),\; u_{\min},\; u_{\max}\Big)$$

若所需下界超过执行器扩容上限 $`u_{\max}`$ 或实测 $`h(x_k) < 0`$（突发流量突破设计上界 $`\bar{d}_L`$），监督器立即触发 Simplex 硬切换，交由 HAC 执行紧急弃载与全速扩容。

### 2.3 模型 2 算例：拦截 -40% 幻觉排空脉冲并扛过流量突增

用 `calc/23.py` 的 `model2_discrete_cbf_projection` 模拟一个三 AZ 服务（额定容量 30,000 req/s，每 AZ 10,000 req/s；安全余量 $`\delta = 0.20`$；最低健康副本底线 65% 即 19,500 req/s；单拍 30 s 执行器物理变幅 $`[-15{,}000, +6{,}000]`$ req/s；因果扰动余量 $`\bar{d}_L = 1{,}200`$ req/s）。在 20 个控制周期（共 10 分钟）内注入两重叠加冲击：

1. 第 0–2 步：负载稳定在 18,000 req/s（安全下界 21,600 req/s），Agent 正常建议每步轻度缩容 -600 req/s 优化资源，可用容量从 30,000 平缓降至 28,200 req/s。
2. 第 5 步（$`k=5`$）：Agent 决策时观测到拍前负载 $`L_5 = 18{,}000`$ req/s，却因日志污染或单位换算错误发出 -40%（-12,000 req/s）的幻觉排空脉冲；恰在同拍内，拍后真实流量开始起跳至 $`L_6 = 19{,}200`$ req/s（安全下界 $`R_6 = 23{,}040`$ req/s）。
3. 第 6–12 步：真实流量在第 6–11 步见顶于 20,400 req/s（拍后安全下界 $`R_{k+1} = 24{,}480`$ req/s），第 12 步回落至 19,200 req/s、第 13 步回到 18,000 req/s；而滞后于遥测的 Agent 在第 6–9 步仍在继续输出 -1,800 至 -600 req/s 的缩容指令。

两条轨迹的对照结果如下：

![离散 CBF 把 -40% 幻觉排空压回 -870 req/s，全程零越界](assets/23-probabilistic-agent-simplex-control/fig-04.svg)

| 对比方案 | 第 5 步实际执行动作 $`u_5`$ | 第 5 步后容量 $`x_6`$ | 第 5 步后余量 $`h_6`$ | 20 步内越界次数 | 过载丢流步数 | 最低安全余量 $`\min h_{k+1}`$ | 过滤器介入次数 |
|---|---:|---:|---:|---:|---:|---:|---:|
| 无约束 Agent | -12,000 req/s | 16,200 req/s | -6,840 req/s | 15 步 | 11 步 | -13,980.0 req/s | 0 |
| DCBF（$`\alpha = 0.15`$，极保守） | +180 req/s | 30,000 req/s | +6,960 req/s | 0 步 | 0 步 | +5,520.0 req/s | 14 |
| DCBF（$`\alpha = 0.35`$，推荐均衡） | -870 req/s | 27,330 req/s | +4,290 req/s | 0 步 | 0 步 | +2,788.5 req/s | 5 |
| DCBF（$`\alpha = 0.60`$，偏激进） | -2,520 req/s | 25,680 req/s | +2,640 req/s | 0 步 | 0 步 | +1,056.0 req/s | 5 |
| DCBF（$`\alpha = 1.00`$，贴线运行） | -5,160 req/s | 23,040 req/s | 0.0 req/s | 0 步 | 0 步 | 0.0 req/s | 5 |

这组数字清晰揭示了三个工程规律：

- **无约束 Agent 的灾难具有叠加放大效应**：第 5 步的一记幻觉脉冲先把可用容量砸穿到 16,200 req/s，直接低于同拍起跳后的 19,200 req/s 实时负载（拍后余量 $`h_6 = -6{,}840`$ req/s）；紧接着第 6–9 步流量见顶至 20,400 req/s 而 Agent 继续缩容，容量一度滑落到 10,500 req/s（最低余量 -13,980 req/s），11 个周期都在直接丢弃用户请求。
- **因果鲁棒 DCBF 在不偷看未来流量的前提下实现 0 越界**：在 $`\alpha = 0.35`$ 时，第 5 步开拍前容量 $`x_5 = 28{,}200`$ req/s，拍前安全下界 $`R_5 = 21{,}600`$ req/s、拍前余量 $`h_5 = +6{,}600`$ req/s。过滤器仅凭当前遥测与 $`\bar{d}_R = 1{,}440`$ req/s 算出下界 $`u_{\text{lb}} = 21{,}600 + 1{,}440 - 28{,}200 + 0.65 \times 6{,}600 = -870`$ req/s，瞬间把 -12,000 req/s 的灾难指令裁掉 92.8%，拍后容量保持在 $`x_6 = 27{,}330`$ req/s（拍后余量 $`h_6 = +4{,}290`$ req/s）。随后面对滞后 Agent 的连续缩容建议，第 6 步过滤器将 -1,800 req/s 裁为轻微缩减 -61.5 req/s（拍后触及全程最低余量 +2,788.5 req/s），第 7–9 步则依据升至 24,480 req/s 的安全下界自动给出正向补齐量（依次为 +464.0、+301.6、+196.1 req/s），将容量稳步托升至 28,230.2 req/s。
- **衰减系数 $`\alpha`$ 量化了安全性与自治度的权衡**：$`\alpha = 0.15`$ 过于紧绷，20 步里介入了 14 次，连正常的低风险微调也被反复打回；$`\alpha = 1.00`$ 虽然在满足扰动上界假设时数学上仍保持 $`h \ge 0`$，但它把系统直接贴在了 0 余量刀刃上，一旦线上出现超过 $`\bar{d}_L`$ 的未建模突发流量就毫无缓冲；$`\alpha \in [0.25, 0.45]`$ 既让 Agent 在安全区内部自由工作（仅在真正危险的 5 步介入），又留下了 +2,788.5 req/s 的动态缓冲带（占峰值安全下界 24,480 req/s 的 11.4%、占额定容量 30,000 req/s 的 9.3%）。

DCBF 安全过滤器的失效边界同样必须讲清楚：第一，CBF 只能保护它建模的显式约束，如果某个关键瓶颈（例如下游数据库连接池上限或冷缓存回源预算，见 [CTL-20](./20-global-traffic-shift-control.md)）没有被写进 $`h(x)`$ 的向量约束里，过滤器会放行一个满足 CPU/QPS 容量却打爆数据库的动作；第二，CBF 高度依赖状态估计 $`x_k`$ 与 $`L_k`$ 的新鲜度与真实性，如果遥测链路本身卡死或上报旧快照，过滤器就会按过期状态放行危险动作——因此生产落地时必须给遥测时间戳附加「新鲜度看门狗」（例如指标滞后超过 2 个采样周期即视为不确定性无穷大，强制拒绝任何缩容类动作）。

## 第 3 章 · 切换迟滞、恢复驻留时间与防高频抖动

补齐 Simplex 与 DCBF 后，工程上很快会遇到第二个经典病症：当服务在安全边界附近徘徊时，控制权在 Agent 与零 LLM 基线间高频翻转（Chattering），让安全壳本身沦为震荡源。

### 3.1 为什么「越界切基线、恢复切 Agent」会在噪声边界上自激振荡

分布式系统里的模式交接存在三类硬代价：激进优化设定点与静态稳定设定点反复交替形成方波冲击，诱发 [CTL-09](./09-autoscaling-loops.md) 副本震荡与 [CTL-20](./20-global-traffic-shift-control.md) 缓存预热打断；切回 Agent 后的 5–30 s 上下文冷启动期，旧推理结论易与基线现场状态冲突；权重与限流阈值连续改写触发连接重建和尾部排队毛刺，反过来重新打穿余量门槛。这与 [CTL-08](./08-circuit-breaker-outlier.md) 熔断振荡本质相同，根因是单阈值缺乏回差与驻留。

### 3.2 切换系统稳定性与平均驻留时间（ADT）下界

切换系统理论证明：即使所有子控制器各自渐近稳定，只要切换过快，闭环仍可能发散[[12]](https://doi.org/10.1109/37.793443)，因为每次交接会使类能量函数 $`V(x)`$ 上跳倍率 $`\mu > 1`$。Hespanha 与 Morse（1999）给出全局指数稳定的平均驻留时间（ADT）充分条件[[13]](https://doi.org/10.1109/CDC.1999.831330)：在任意区间 $`(t_1, t_2)`$ 内切换次数满足 $`N_\sigma(t_1, t_2) \le N_0 + (t_2 - t_1)/\tau_a`$；当零 LLM 基线与经 DCBF 投影约束后的 HPC 两个工作模态均满足一致衰减率不低于 $`\lambda_s > 0`$ 时，保证全局指数稳定的充分条件为：

$$\tau_a > \tau_a^* = \frac{\ln \mu}{\lambda_s}$$

（若未加衰减约束的 HPC 模态在局部区间内不满足稳定衰减率 $`\lambda_s`$，则除平均驻留时间下界外，还须额外满足不稳定模态激活时间占比上界，由监督器硬接管把 HPC 在边界附近的停留占比锁死。）取在线服务示意参数（`calc/23.py` 模型 3）：基线恢复时间常数 50 s（$`\lambda_s = 0.02\text{ s}^{-1}`$），切换能量跃迁 $`\mu = 2.5`$，得理论下界 $`\tau_a^* = \ln(2.5)/0.02 \approx 45.81\text{ s}`$（对应每小时上限约 78.6 次）。工程标定通常将硬驻留 $`T_{\text{dwell}}`$ 设为 $`\tau_a^*`$ 的 5–10 倍（如 300 s）。

切换逻辑必须严格不对称：紧急接管（HPC → HAC）零延迟触发，而控制权交回（HAC → HPC）须同时过三关——接管门槛 $`h_{\text{take}}`$ 低于交回门槛 $`h_{\text{ret}}`$（如 0.10 vs 0.16）；基线至少驻留 $`T_{\text{dwell}} = 300\text{ s}`$；驻留期满后连续 $`k_{\text{ok}} = 6`$ 拍（30 s）持续满足 $`h_k \ge h_{\text{ret}}`$。

### 3.3 模型 3 算例：五种切换策略在噪声边界下的翻转频次与容量折损

在 `calc/23.py` 的 `model3_simplex_hysteresis_chatter` 里，构造一段 24 小时（控制拍长 5 s，共 17,280 拍）的灰色退化遥测序列：服务的安全余量 $`h_k`$ 遵循一阶自回归噪声过程 AR(1)（均值 0.125、自相关系数 $`\rho = 0.70`$、标准差 $`\sigma = 0.042`$，固定随机种子确保完全可复现），恰好在接管红线 0.10 附近持续徘徊。设每次控制权交接造成 20 s 的 8% 等效容量折损，对比五种切换策略的表现：

![不对称回差叠 300 s 驻留，把切换抖动从 152 次/时压到 7.5 次/时](assets/23-probabilistic-agent-simplex-control/fig-05.svg)

| 切换策略 | 接管/交回门槛 | 驻留时间 $`T_{\text{dwell}}`$ | 连续清洁拍数 $`k_{\text{ok}}`$ | 每小时翻转次数 | 平均切换间隔 | 处于交接退化时间占比 | 累积容量损失 | 基线掌舵时间占比 | 满足 ADT（$`>45.81\text{ s}`$） |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|
| A：零迟滞直切 | 0.10 / 0.10 | 0 s | 1 | 152.29 次/时 | 23.6 s | 53.19% | 4.255% | 27.3% | 否 |
| B：窄回差无驻留 | 0.10 / 0.14 | 0 s | 1 | 88.62 次/时 | 40.6 s | 42.35% | 3.388% | 44.6% | 否 |
| C：宽回差无驻留 | 0.10 / 0.17 | 0 s | 1 | 53.71 次/时 | 67.0 s | 28.35% | 2.268% | 61.3% | 勉强满足 |
| D：中回差 + 180 s 驻留 | 0.10 / 0.15 | 180 s | 4 | 17.88 次/时 | 201.3 s | 9.59% | 0.767% | 86.9% | 是（4.4×） |
| E：不对称回差 + 300 s 驻留 | 0.10 / 0.16 | 300 s | 6 | 7.46 次/时 | 482.6 s | 4.07% | 0.326% | 94.3% | 是（10.5×） |

对照这五组结果，两个容易踩的坑清晰可见：

- **只加回差不加驻留，在相关性噪声下依然抖动剧烈**：策略 B 虽然拉开了 4 个百分点的回差，每小时仍翻转 88.62 次，平均切换间隔 40.6 s 仍低于 ADT 稳定下界 45.81 s，42.35% 的时间都在交接退化态里打转；即便把回差继续拉宽到 0.10/0.17（策略 C），不设驻留时每小时仍有 53.71 次切换、28.35% 的时间处在退化窗口内。加上 300 s 驻留和连续 6 拍确认后（策略 E），每小时翻转直降 20 倍到 7.46 次，平均间隔 482.6 s 超过理论 ADT 下界 10.5 倍，累积容量折损压缩了 13 倍至 0.326%。
- **警惕「黏滞基线」与自治度退化**：注意表里最后一列——当服务 24 小时持续处于均值 0.125 的紧绷灰色态时，策略 E 有 94.3% 的时间停留在零 LLM 基线控制器下。这在紧绷告警期完全正确（高风险期间本就不该让概率模型反复插手），但如果把交回门槛 $`h_{\text{ret}}`$ 设得脱离业务常态（例如平时正常余量就是 15%，却硬把交回门槛设在 25% 且要求连续 12 拍），就会出现「一旦切回基线就永远交不回 Agent」的黏滞现象，导致高成本投入的优化 Agent 长期空转。标定经验是：$`h_{\text{ret}}`$ 应落在「正常稳态余量下四分位数」与「告警接管线 $`h_{\text{take}}`$」的中上段，并在值班面板上同时观测「基线掌舵时间占比」与「每小时切换次数」两个指标。

## 第 4 章 · 爆炸半径封顶：单步限幅、滑动窗口积分预算与确定性执行校验

挡住单步脉冲并平息模式抖动后，概率型 Agent 最隐蔽的失控形态是「每一拍都合规」的连续慢漂移。

### 4.1 单步限幅的盲区：12 步微调如何绕过 5% 规则把集群温水煮蛙

在 [CTL-12](./12-reconcile-automation-blast-radius.md) 讨论自动化爆炸半径时，常见做法是限制单步变更不超过当前规模的 5%。但若成本优化 Agent 陷入提示词慢污染、采集器掉数低报负载，或把「缩容后延迟暂未升高」误判为继续缩容的正反馈，每 5 分钟发出一笔 -4.5% 指令，12 步全部合法通过 5% 单步检查，60 分钟后的乘法剩余容量却已跌至：

$$C_{12} = C_0 \cdot (1 - 0.045)^{12} \approx 0.5755\, C_0$$

累计吃掉 42.5% 容量（按额定容量线性扣减更达 54.0%）：局部导数 $`|\Delta u_k|`$ 被管住了，时间积分 $`\sum_{i \in W} \Delta u_i`$ 却完全敞开。

### 4.2 模型 4 算例：滑动窗口积分预算与单调容量底线

防住慢漂移须在执行器侧叠加两道有状态硬约束：其一，滑动窗口积分预算限定窗口 $`W`$（如 60 min）内单向缩减累计不超过 $`B_W \cdot C_{\text{nom}}`$（15.0%），耗尽即冻结后续同向动作；其二，单调容量底线锁定 $`C_k \ge C_{\text{floor}}`$（85.0% 额定容量或 7 天同期峰值负载的 1.25 倍），防止跨窗口滚动继续掏空集群：

$$\sum_{t_i \in (t - W,\; t]} \max\big(0,\; -\Delta C_i\big) \le B_W \cdot C_{\text{nom}}, \qquad C_k \ge C_{\text{floor}}$$

用 `calc/23.py` 的 `model4_multistep_drift_budget` 对 60 分钟窗口、12 步微步漂移复算（初始容量 100.0%，实时峰值负载 70.0%，单步上限 5.0%，窗口预算 15.0%，单调底线 85.0%）：

![单步 5% 限幅挡不住 12 步慢漂移，积分预算把损失锁在 15%](assets/23-probabilistic-agent-simplex-control/fig-06.svg)

| 漂移步长（每 5 min 一次，共 12 步） | 是否通过 5% 单步检查 | 仅单步限幅 60 min 后剩余容量 | 仅单步限幅累积损失（乘法） | 仅单步限幅累积损失（线性） | 叠加 15% 积分预算后最大损失 |
|---:|---|---:|---:|---:|---:|
| -1.0% / 步 | 通过 | 88.6% | 11.4% | 12.0% | 11.4% |
| -2.5% / 步 | 通过 | 73.8% | 26.2% | 30.0% | 15.0% |
| -4.5% / 步 | 通过 | 57.5% | 42.5% | 54.0% | 15.0% |
| -5.0% / 步 | 通过 | 54.0% | 46.0% | 60.0% | 15.0% |

逐拍拆解 -4.5% 场景的执行过程：

- **仅单步 5% 限幅**：第 1–3 步容量从 100.0% 滑落到 95.5% → 91.2% → 87.1%；第 4 步降到 83.2%，已经击穿 85.0% 安全底线；第 8 步滑到 69.2%，直接击穿 70.0% 的实时业务负载线，服务开始大面积 503 与排队雪崩；第 12 步收尾时仅剩 57.5% 容量，累积损失 42.5%。
- **单步 5% + 60 分钟 15% 积分预算 + 85% 底线**：第 1–3 步累计消耗 12.9% 额定容量预算（当前容量降至 87.1%）；第 4 步 Agent 申请相对当前容量缩减 -4.5%（折合额定容量的 -3.92%），执行器校验层精准把这一步裁剪为额定容量的 -2.10%（恰好耗尽剩余 15.0% 预算），容量稳稳停在 85.0%；随后第 5 至第 12 步共 8 笔申请被 100% 阻断，同时自动向值班通道发出「Agent 触发积分预算冻结」告警，等待人类确认究竟是合法低谷缩容还是模型漂移异常。

滑动窗口长度 $`W`$ 不能拍脑袋决定，它的控制论标定下界是人工发现加介入周期的两倍：

$$W \ge 2 \times \left(\text{MTTD}_{\text{human}} + \text{MTTR}_{\text{freeze}}\right)$$

如果值班团队从收到预算耗尽告警到介入冻结通常需要 15–30 分钟，窗口 $`W`$ 至少要设到 60 分钟；对于无人值守的夜间窗口，则需要拉长至 240 分钟甚至把夜间单向缩容预算直接收紧到 5%–10%，确保天亮前任何慢漂移都无法把集群推出单调安全底线。

### 4.3 执行器侧四道无 LLM 确定性校验链

上述所有控制边界有一个共同的落地铁律：绝不能把校验逻辑写在 Agent 自己的 Prompt、ReAct 循环或「另一个裁判 LLM」里。让第二个大模型去审查第一个大模型的动作，只会把推理时延再翻一倍，并引入同源共模误判。校验必须下沉到最贴近被控集群的执行器入口，以纯确定性、无模型依赖的策略引擎和原生准入机制强制执行。

![Agent 动作落盘前须过四道确定性校验，超时即切零 LLM 基线](assets/23-probabilistic-agent-simplex-control/fig-08.svg)

在云原生生产环境里，这套四道校验链可以直接映射到成熟的确定性组件上：

1. **第一道：结构、身份与静态策略校验（OPA / Kubernetes ValidatingAdmissionPolicy）**。Open Policy Agent（OPA）用声明式 Rego 规则对结构化 JSON 请求做亚毫秒级确定性求值[[21]](https://www.openpolicyagent.org/docs/latest/policy-language/)；Kubernetes 1.30+ 稳定支持的 `ValidatingAdmissionPolicy` 则直接在 API Server 进程内用 CEL（Common Expression Language）表达式校验资源变更，甚至消除了外部 Webhook 失联导致的准入阻塞[[22]](https://kubernetes.io/docs/reference/access-authn-authz/validating-admission-policy/)。这一层校验动作白名单（禁止 Agent 删除 Namespace、修改 PDB 或改写网络策略）、目标标签范围与参数合法值域。
2. **第二道：单步步长、滑动窗口积分预算与底层 PDB 防线**。有状态执行代理在持久化计数器（如独立的轻量 Raft/etcd 键值或强一致本地状态存储）里核销每笔动作的滑动窗口预算；同时在 Kubernetes 集群侧为关键工作负载配置不可被 Agent 修改的 `PodDisruptionBudget`（`minAvailable: 85%`），即便上层代理存在实现缺陷，API Server 驱逐控制器也会从内核侧拒绝任何跌破最低可用副本数的驱逐请求[[23]](https://kubernetes.io/docs/concepts/workloads/pods/disruptions/)。
3. **第三道：实时因果鲁棒 DCBF 投影**。读取带时间戳新鲜度签名的实时负载 $`L_k`$ 与健康容量 $`x_k`$，按第 2.2 节的闭式公式裁剪动作；若遥测过期超过 2 个采样周期，自动退化为只允许扩容/维持、禁止任何缩容与排空。
4. **第四道：看门狗与零 LLM 确定性接管**。维护一个固定周期的硬件或独立进程看门狗（例如 3 s 决策接口超时或连续 2 次动作被 DCBF 大幅裁剪），触发即刻把执行权切换给零 LLM 基线控制器并锁定至少 $`T_{\text{dwell}} = 300\text{ s}`$，同时支持带外物理开关一键切断 Agent 写通道。

下面是一段极简、可直接用 `opa eval` 验证的 Rego 确定性策略骨架，用来展示如何把单步限幅、窗口积分预算、遥测新鲜度与 DCBF 不等式写成完全脱离大模型的纯代数校验：

```rego
package simplex.actuator.gate

import rego.v1

default decision := {"allow": false, "action": "switch_to_baseline", "reason": "default_deny"}

# Hard bounds calibrated from calc/23.py
max_single_step_drop_ratio := 0.05
max_window_integral_ratio  := 0.15
min_capacity_floor_ratio   := 0.85
max_actuator_scale_up      := 6000
max_telemetry_age_sec      := 10
cbf_alpha                  := 0.35
headroom_delta             := 0.20

# Untrusted Agent proposal lives in input.proposed.delta_cap.
# Trusted control-plane state lives in data.control_plane.
telemetry_fresh if {
    data.control_plane.telemetry.age_sec >= 0
    data.control_plane.telemetry.age_sec <= max_telemetry_age_sec
}

within_step_and_budget if {
    data.control_plane.window.spent_drop >= 0
    delta := input.proposed.delta_cap
    delta <= max_actuator_scale_up
    next_cap := data.control_plane.state.current_cap + delta
    next_cap <= data.control_plane.state.nominal_cap
    next_cap >= data.control_plane.state.nominal_cap * min_capacity_floor_ratio
    drop := max([0, -delta])
    drop <= data.control_plane.state.current_cap * max_single_step_drop_ratio
    data.control_plane.window.spent_drop + drop <= data.control_plane.state.nominal_cap * max_window_integral_ratio
}

satisfies_robust_dcbf if {
    data.control_plane.bounds.max_1step_load_jump >= 0
    req_k := max([(1 + headroom_delta) * data.control_plane.telemetry.load_req_s, data.control_plane.state.c_min])
    h_k := data.control_plane.state.current_cap - req_k
    h_k >= 0
    d_req := (1 + headroom_delta) * data.control_plane.bounds.max_1step_load_jump
    next_cap := data.control_plane.state.current_cap + input.proposed.delta_cap
    next_cap - (req_k + d_req) >= (1 - cbf_alpha) * h_k
}

decision := {"allow": true, "action": "apply_agent", "delta_cap": input.proposed.delta_cap} if {
    data.control_plane.oob_kill_switch == false
    telemetry_fresh
    within_step_and_budget
    satisfies_robust_dcbf
}
```

这段确定性策略骨架兼容 OPA v0.x 与 v1.0+（显式 `import rego.v1`），把不可信的 Agent 提案（`input.proposed.delta_cap`）与控制面可信状态（`data.control_plane`）彻底隔离，同时封堵正负双向越界（单拍扩容上限 +6,000 req/s 与额定容量上限）及负值边界输入；每一条常量都直接对应到 `calc/23.py` 的复算结果，每次发版前都能用单元测试覆盖上百组边界输入，把安全保证从概率黑盒拉回到确定性工程。

## 第 5 章 · 破除循环依赖与零 LLM 确定性接管

前四章都在回答「Agent 活着且在胡说八道时，怎样管住它」。生产系统里同样致命、且更容易在架构评审中被忽略的另一面是：当故障真正爆发时，Agent 自己和它依赖的 LLM 推理栈一起瘫痪了怎么办。

### 5.1 控制环里的循环依赖：当推理网关、RAG 或集群自身在故障中一并退化

AWS Builders' Library 与故障隔离边界白皮书反复强调两条原则[[14]](https://aws.amazon.com/builders-library/static-stability-using-availability-zones/)[[15]](https://aws.amazon.com/builders-library/avoiding-fallback-in-distributed-systems/)[[16]](https://docs.aws.amazon.com/whitepapers/latest/aws-fault-isolation-boundaries/control-planes-and-data-planes.html)：数据面与应急恢复路径必须满足静态稳定（故障时不依赖外部重算即可安全运行）；严禁让应急恢复回路反向依赖正在出故障的设施。Google SRE 也指出，控制链一旦与业务故障共享资源池或放大路径，就会把局部退化锁死为全局雪崩[[17]](https://sre.google/sre-book/handling-overload/)[[18]](https://sre.google/sre-book/addressing-cascading-failures/)。

对照常见 AIOps 自愈 Agent，循环依赖几乎无处不在：区域 DNS、服务网格或统一鉴权抖动时，Agent 连首轮推理请求都发不出去；大规模告警风暴率先打爆日志与向量库，RAG 查证第一步即超时；多业务并发唤醒 Agent 涌向共享 GPU 推理网关，KV Cache 满载触发 429 与 30–60 s 排队；自托管推理与业务共底座时，底座调度过载直接锁死修复它自己的 Agent。同时，按 AWS《Avoiding Fallback in Distributed Systems》的教训，长期不跑的冷备分支在真实灾难里极易因漂移失效[[15]](https://aws.amazon.com/builders-library/avoiding-fallback-in-distributed-systems/)，零 LLM 基线必须常驻热态并定期演练切管。

### 5.2 模型 5 算例：耦合系数 $`\beta`$ 如何把 4 个 9 架构拖垮到 2 个 9

用 `calc/23.py` 中的 `model5_circular_dependency_breakglass` 定量刻画循环依赖对系统全年可用性的真实代价。

设某核心业务集群每年遭遇 $`\lambda = 24`$ 次需要控制回路介入的关键扰动（平均每月 2 次）。当自动化恢复控制器健康可用时，平均止血耗时 $`\text{MTTR}_{\text{auto}} = 2.0\text{ min}`$；一旦自动化控制器在故障期间自身不可用或陷入循环依赖死锁，必须切换值班人工排障、手工绕过失灵编排并执行紧急止血，平均恢复耗时上升至 $`\text{MTTR}_{\text{manual}} = 60.0\text{ min}`$（若连带外物理切断开关也未预先独立建设，需人工先清理挂死的自动化组件，耗时进一步拉长到 90.0 min）。

设 LLM 推理栈在突发告警负载下的独立不可用率为 $`U_{\text{LLM}} = 0.01`$（99.0% 独立可用性），而本地静态零 LLM 基线二进制的独立不可用率为 $`U_{\text{base}} = 10^{-4}`$（99.99%）。引入共模/循环依赖耦合系数 $`\beta \in [0, 1]`$，表示「当一次生产主故障发生时，该故障同时导致恢复控制器依赖链受损的条件概率」。则故障发生时恢复控制器不可用的总条件概率为：

$$P(\text{ctrl down} \mid \text{incident}) = \beta + (1 - \beta) U_{\text{ctrl}}$$

对应的期望单次恢复时间与年停机分钟数分别为：

$$\text{MTTR}_{\text{eff}} = (1 - P_{\text{fail}})\,\text{MTTR}_{\text{auto}} + P_{\text{fail}}\,\text{MTTR}_{\text{manual}}, \qquad D_{\text{yr}} = \lambda \cdot \text{MTTR}_{\text{eff}}$$

扫描 $`\beta`$ 从 0 到 0.85 的完整结果如下：

![恢复回路与 LLM 耦合达 60% 时，年停机时间暴涨至基线的 18.5 倍](assets/23-probabilistic-agent-simplex-control/fig-07.svg)

| 恢复控制架构 | 共模耦合度 $`\beta`$ | 故障时控制器失效率 | 等效单次 MTTR | 年停机时间 | 全年可用性 | 可用性「9」数 | 相对零 LLM 基线的停机倍数 |
|---|---:|---:|---:|---:|---:|---:|---:|
| 零 LLM Simplex 基线（本地静态稳定） | 0.00 | 0.01% | 2.01 min | 48.1 min | 99.9908% | 4.04 | 1.0× |
| 耦合 LLM（仅独立波动，无共模） | 0.00 | 1.00% | 2.58 min | 61.9 min | 99.9882% | 3.93 | 1.3× |
| 耦合 LLM（共享遥测/鉴权链） | 0.15 | 15.85% | 11.19 min | 268.6 min | 99.9489% | 3.29 | 5.6× |
| 耦合 LLM（共享控制面/服务网格） | 0.35 | 35.65% | 22.68 min | 544.2 min | 99.8965% | 2.98 | 11.3× |
| 耦合 LLM（共享区域网络/风暴拥塞） | 0.60 | 60.40% | 37.03 min | 888.8 min | 99.8309% | 2.77 | 18.5× |
| 耦合 LLM（自托管同集群闭环） | 0.85 | 85.15% | 51.39 min | 1,233.3 min | 99.7654% | 2.63 | 25.6× |
| 耦合 LLM（$`\beta = 0.60`$ 且缺带外开关，人工 90 min） | 0.60 | 60.40% | 55.15 min | 1,323.6 min | 99.7482% | 2.60 | 27.5× |

这张表揭示了一个极其残酷的可靠性算术：

- **只要存在 15% 的遥测或鉴权共模耦合，系统就立刻丢掉将近一整级可用性**：年停机从 48.1 min（稳守 4 个 9 红线 52.6 min/年以内）猛增 5.6 倍至 268.6 min（3.29 个 9）。
- **当恢复路径与推理网关或集群网络存在 35%–60% 耦合时，4 个 9 架构直接跌破 3 个 9**：$`\beta = 0.35`$ 时年停机 544.2 min（2.98 个 9）；$`\beta = 0.60`$ 时年停机 888.8 min（2.77 个 9，是零 LLM 基线的 18.5 倍）。
- **缺少独立带外切断开关的惩罚同样惊人**：在同样 $`\beta = 0.60`$ 条件下，如果无法一键物理切断失灵的 Agent 通道、导致人工止血耗时从 60 min 拖长到 90 min，年停机进一步扩大到 1,323.6 min（27.5 倍）。

因此，破除循环依赖没有折中路线，必须满足三条物理隔离标准：

- **零 LLM 依赖的本地基线控制器**：基线控制器和监督器以静态编译二进制或数据面原生规则（如 Envoy 局部限流、本地内核策略与静态安全配置）驻留被控单元内部，运行时零外部模型调用、零向量库查询、零跨区控制面硬依赖（$`\beta_{\text{base}} = 0`$）。
- **单向异步信息流**：遥测向 Agent 发送带丢弃策略的异步副本；模型网关 503 或排队超时，本地基线在 3 s 看门狗后自动接管，绝不阻塞数据面。
- **独立故障域的带外物理切断开关**：切断 Agent 写权限的开关必须建在执行器侧独立鉴权点（移除 Agent 专用 RBAC 绑定、触发本地静态拒绝锁文件或强制拒绝的 `ValidatingAdmissionPolicy`），确保 LLM 栈与主控制面同挂时 60 秒内完成物理隔离（开关防失效设计见 [CTL-16](./16-feature-flags-kill-switch.md)）。

### 5.3 【示意】两个故障演化对照场景

以下两则场景按前述控制机理构造，数字均为示意算例，不对应具名组织或公开事故。

#### 【示意】场景 A：日志污染叠加单步限幅缺位引发的 60 分钟慢漂移雪崩

某交易集群的容量优化 Agent 仅配置了「单步缩容 ≤ 5%」。凌晨 02:00，异常爬虫在网关日志中打入伪造的空闲缩容提示文本，叠加采集器 10% 漏报，Agent 每 5 分钟提交一笔 -4.5% 缩容提案并连续 8 步绿灯放行。02:40 可用容量滑至 69.2%，撞上 02:45 的 70% 批处理高峰后延迟飙升至 1.8 s 并触发重试风暴（[CTL-07](./07-retry-budget-deadline.md)）。若执行器入口预先配有 60 分钟 15% 积分预算与 85% `PodDisruptionBudget`，第 4 步（02:20）即被冻结在 85.0%，高峰完全被余量吸收。

#### 【示意】场景 B：区域网络灰故障触发共享推理网关拥塞，零 LLM Simplex 在 3 秒内完成静态接管

某多 AZ 网关外层运行异步多 Agent，内层各 AZ 驻留零 LLM 基线控制器与 DCBF 监督器（看门狗 3 s，$`h_{\text{take}} = 0.10`$，$`h_{\text{ret}} = 0.16`$，$`T_{\text{dwell}} = 300\text{ s}`$）。14:12 AZ-b 出现交换机丢包灰故障，告警风暴把共享推理网关 p99 推至 38 s 并触发 429。14:12:03 本地监督器因看门狗超时且余量跌破 0.10，零延迟切断 Agent 候选通道并切入本地零 LLM 基线按比例分流至 AZ-a/c，2 分钟内核心成功率回到 99.95% 以上；14:18 网络与推理恢复后，监督器走满 300 s 驻留加连续 6 拍 $`h_k \ge 0.16`$ 才于 14:23 平稳交回优化权，全程无振荡。

## 第 6 章 · Runbook：概率型 Agent 接入控制环的验收与值班接管

以下 12 项检查覆盖上线前验收与值班接管；命令中的命名空间、服务名与路径均为占位符。

- [ ] **1. 测算推理长尾与相位裕度红线**：采集真实告警上下文下 Agent 的 p50/p90/p99 时延 $`\tau_{\text{LLM}}`$，跑 `python3 calc/23.py` 核对临界时延 $`\tau_{\text{crit}}`$；凡 $`\tau_{\text{p99}} > 0.3\,T_p`$ 或相位裕度低于 $`45^\circ`$，严禁直连主闭环，必须降级为 Simplex 异步候选者。
- [ ] **2. 验收三元故障域隔离**：核查监督器与零 LLM 基线清单无外部模型 API、无向量库连接串、无跨区控制面硬依赖；在测试网阻断推理网关出向流量，验收 3 s 看门狗内无感切入基线。
- [ ] **3. 标定并压测因果鲁棒 DCBF**：按近 90 天流量提取单周期 p99.9 正爬坡乘 1.2 得 $`\bar{d}_L`$，设 $`\delta \ge 0.20`$、$`C_{\min}`$ 与 $`\alpha \in [0.25, 0.45]`$；影子回放注入 -40% 幻觉排空脉冲，验收 0 越界。
- [ ] **4. 验证遥测新鲜度看门狗**：模拟指标采集卡死 30 s（停留在旧低载值），确认监督器进入只升不降（No-Shrink）保护态并在超 2 个采样周期后切回基线。
- [ ] **5. 核定平均驻留时间与不对称回差**：按基线恢复常数 $`1/\lambda_s`$ 算 $`\tau_a^* = \ln\mu/\lambda_s`$，设 $`T_{\text{dwell}} \ge 5\tau_a^*`$（默认 300 s）、$`h_{\text{take}}/h_{\text{ret}} = 0.10/0.16`$ 与 $`k_{\text{ok}} \ge 6`$；确认 HPC → HAC 接管零驻留。
- [ ] **6. 部署积分预算与底层 PDB 底线**：执行器侧配置单步 ≤ 5%、60 min 窗 ≤ 15%（夜间 240 min 窗 ≤ 10%）；核查 `kubectl get pdb -n <ns> -o wide` 确认 `minAvailable >= 85%` 且 Agent 无 PDB 写权限。
- [ ] **7. 确定性策略准入单测**：将 OPA Rego 或 Kubernetes `ValidatingAdmissionPolicy` 接入 CI，跑 `opa test ./policy/ -v`，验证非法结构、单位越界、未签名与超预算提案 100% 拒绝并留审计日志。
- [ ] **8. 演练带外物理切断开关（OOB Kill Switch）**：适配 Kubernetes 1.24+ 投射卷 Token（不再依赖静态 Secret），通过独立凭据移除 Agent 写权限 RBAC 绑定（`kubectl delete rolebinding <agent-writer-rb> -n <ns>` 或对应 `clusterrolebinding`），并触发执行器侧带外拒绝锁文件（`touch /etc/simplex/lock_baseline`）或启用拒绝型 `ValidatingAdmissionPolicy`，实测从决定切断到彻底拒写 ≤ 60 s。
- [ ] **9. 监控切换健康度与黏滞基线**：独立看板观测每小时切换（> 10 次告警）、DCBF 连续裁剪（10 min ≥ 3 次告警）、积分预算消耗（80% 预警 / 100% 冻结）、基线掌舵占比（稳态长期 > 80% 提示回差过严）。
- [ ] **10. 季度 Game Day 注入推理栈全挂**：同时注入单 AZ 延迟退化并黑洞化 LLM 网关与 RAG，验收 3 s 看门狗自动切管、2–3 min 恢复 SLO 且无推理重试雪崩。
- [ ] **11. 值班疑似 Agent 漂移的止血顺序**：先触发带外开关锁定零 LLM 基线；查 `kubectl get events -n <ns>` 与执行器审计核对 60 min 净变更；按 [CTL-20](./20-global-traffic-shift-control.md) 恢复容量至底线以上；查明漂移根因前禁解锁。
- [ ] **12. 复盘沉淀五项控制论基线**：记录 p99 推理时延与 $`\tau_{\text{crit}}`$ 比值、DCBF 最大裁剪量与最低余量、实际切换频次与驻留、60 min 预算峰值消耗、零 LLM 接管耗时，用于下周期重标定。

## 延伸阅读

- [CTL-01｜控制论基础｜反馈回路解剖：传感、控制器与执行器，时延、增益、死区与迟滞](./01-feedback-loop-anatomy.md)：反馈回路五要素、死区与迟滞的通用定义。
- [CTL-03｜控制论基础｜亚稳态故障：触发与维持效应、迟滞环、重试放大与恢复所需的降载深度](./03-metastable-failures.md)：当慢漂移或幻觉排空把集群推入过载后，为何无法靠小幅回滚自然恢复。
- [CTL-04｜控制论基础｜控制器振荡与稳定性：采样周期、PID 与积分饱和、抖动抑制与多控制器互扰](./04-oscillation-stability.md)：经典线性系统的采样定理、相位裕度、积分饱和与双控制器抢权。
- [CTL-08｜过载与准入｜熔断与异常摘除的动态行为：半开探测、恢复振荡、摘除上限与负载均衡联动](./08-circuit-breaker-outlier.md)：确定性熔断与摘除上限如何构成零 LLM 基线控制器的关键部件。
- [CTL-09｜伸缩与编排｜自动扩缩控制环：HPA 算法与稳定窗口、KEDA 事件驱动、节点扩缩时延与冷启动](./09-autoscaling-loops.md)：与概率型优化 Agent 并存的底层扩缩控制器动态特性。
- [CTL-12｜伸缩与编排｜协调循环与自动化爆炸半径：选主、reconcile 风暴、级联驱逐与速率限制](./12-reconcile-automation-blast-radius.md)：单步速率上限与级联驱逐防护的一般方法。
- [CTL-13｜变更控制｜配置秒级推送与异常载荷防护：分阶段推送、配置校验、最后已知良好版本与全局开关](./13-config-push-poison-pill.md)：异常载荷校验与最后已知良好配置（LKG）在执行器侧的落地模式。
- [CTL-16｜变更控制｜功能开关与熔断开关：评估一致性、开关依赖、过期开关清理与开关系统自身故障](./16-feature-flags-kill-switch.md)：带外切断开关为什么必须独立于被控主链路。
- [CTL-20｜算力与流量保护｜全局切流作为控制器：切流速率、缓存冷启动、惊群与切回的迟滞](./20-global-traffic-shift-control.md)：区域级流量调拨的冷启动约束与不对称切回门槛。
- [CTL-22｜索引｜控制工程算术速查：七组公式、适用条件与复算脚本](./22-control-arithmetic.md)：全书经典控制工程算术速查与复算入口。
- [SRE-RunBook](https://zyaochen.github.io/sre-runbook/)：面向生产值班与多 Agent 协作仲裁的组织流程、容量规划与切流指挥体系。
- [SRE-Security](https://zyaochen.github.io/sre-security/)：提示词注入防御、工具投毒隔离、最小权限身份凭证与零信任防欺骗体系。
- [可靠性形式化验证与故障仿真](https://zyaochen.github.io/reliability-verification/)：用 TLA+/TLC 与确定性离散事件仿真对多 Agent 仲裁与切换状态机做形式化验证。
- [生产故障现场取证与排障实录](https://zyaochen.github.io/sre-debugging-labs/)：线上真实故障现场的证据链采集与一线排障操作实录。

## 参考文献

[1] Lui Sha. Using Simplicity to Control Complexity. IEEE Software, 18(4):20–28 (2001) [https://doi.org/10.1109/ms.2001.936213](https://doi.org/10.1109/ms.2001.936213)

[2] Danbing Seto, Bruce H. Krogh, Lui Sha, Alongkrit Chutinan. The Simplex Architecture for Safe Online Control System Upgrades. Proceedings of the 1998 American Control Conference (ACC) (1998) [https://doi.org/10.1109/acc.1998.703255](https://doi.org/10.1109/acc.1998.703255)

[3] Stanley Bak, Deepti K. Chivukula, Olugbemiga Adekunle, Mu Sun, Marco Caccamo, Lui Sha. The System-Level Simplex Architecture for Improved Real-Time Embedded System Safety. 15th IEEE Real-Time and Embedded Technology and Applications Symposium (RTAS) (2009) [https://doi.org/10.1109/RTAS.2009.20](https://doi.org/10.1109/RTAS.2009.20)

[4] Taylor T. Johnson, Stanley Bak, Marco Caccamo, Lui Sha. Real-Time Reachability for Verified Simplex Design. ACM Transactions on Embedded Computing Systems (TECS), 15(2) (2016) [https://doi.org/10.1145/2723871](https://doi.org/10.1145/2723871)

[5] Dung T. Phan, Radu Grosu, Nils Jansen, Nicola Paoletti, Scott A. Smolka, Scott D. Stoller. Neural Simplex Architecture. arXiv:1908.00528 (2019) / NASA Formal Methods (NFM 2020) [https://arxiv.org/abs/1908.00528](https://arxiv.org/abs/1908.00528)

[6] Aaron D. Ames, Xiangru Xu, Jessy W. Grizzle, Paulo Tabuada. Control Barrier Function Based Quadratic Programs for Safety Critical Systems. IEEE Transactions on Automatic Control / arXiv:1609.06408 (2017) [https://arxiv.org/abs/1609.06408](https://arxiv.org/abs/1609.06408)

[7] Aaron D. Ames, Samuel Coogan, Magnus Egerstedt, Gennaro Notomista, Koushil Sreenath, Paulo Tabuada. Control Barrier Functions: Theory and Applications. European Control Conference (ECC) / arXiv:1903.11199 (2019) [https://arxiv.org/abs/1903.11199](https://arxiv.org/abs/1903.11199)

[8] Ayush Agrawal, Koushil Sreenath. Discrete Control Barrier Functions for Safety-Critical Control of Discrete Systems with Application to Bipedal Robot Navigation. Robotics: Science and Systems (RSS) (2017) [https://www.roboticsproceedings.org/rss13/p73.pdf](https://www.roboticsproceedings.org/rss13/p73.pdf)

[9] Jun Zeng, Bike Zhang, Koushil Sreenath. Safety-Critical Model Predictive Control with Discrete-Time Control Barrier Function. American Control Conference (ACC) / arXiv:2007.11718 (2021) [https://arxiv.org/abs/2007.11718](https://arxiv.org/abs/2007.11718)

[10] Karl Johan Åström, Richard M. Murray. Feedback Systems: An Introduction for Scientists and Engineers (2nd Edition, public PDF) (2020) [https://www.cds.caltech.edu/~murray/books/AM08/pdf/fbs-public_24Jul2020.pdf](https://www.cds.caltech.edu/~murray/books/AM08/pdf/fbs-public_24Jul2020.pdf)

[11] Joseph L. Hellerstein, Yixin Diao, Sujay Parekh, Dawn M. Tilbury. Feedback Control of Computing Systems. Wiley-IEEE Press (2004) [https://doi.org/10.1002/047166880X](https://doi.org/10.1002/047166880X)

[12] Daniel Liberzon, A. Stephen Morse. Basic Problems in Stability and Design of Switched Systems. IEEE Control Systems Magazine, 19(5):59–70 (1999) [https://doi.org/10.1109/37.793443](https://doi.org/10.1109/37.793443)

[13] João P. Hespanha, A. Stephen Morse. Stability of Switched Systems with Average Dwell-Time. Proceedings of the 38th IEEE Conference on Decision and Control (CDC) (1999) [https://doi.org/10.1109/CDC.1999.831330](https://doi.org/10.1109/CDC.1999.831330)

[14] Mike Furr. Static Stability Using Availability Zones. Amazon Builders' Library (2019) [https://aws.amazon.com/builders-library/static-stability-using-availability-zones/](https://aws.amazon.com/builders-library/static-stability-using-availability-zones/)

[15] Jacob Gabrielson. Avoiding Fallback in Distributed Systems. Amazon Builders' Library (2019) [https://aws.amazon.com/builders-library/avoiding-fallback-in-distributed-systems/](https://aws.amazon.com/builders-library/avoiding-fallback-in-distributed-systems/)

[16] AWS. Fault Isolation Boundaries: Control Planes and Data Planes (2026) [https://docs.aws.amazon.com/whitepapers/latest/aws-fault-isolation-boundaries/control-planes-and-data-planes.html](https://docs.aws.amazon.com/whitepapers/latest/aws-fault-isolation-boundaries/control-planes-and-data-planes.html)

[17] Alejandro Forero Cuervo (edited by Sarah Chavis). Site Reliability Engineering, Chapter 21: Handling Overload (online edition, 2016) [https://sre.google/sre-book/handling-overload/](https://sre.google/sre-book/handling-overload/)

[18] Mike Ulrich. Site Reliability Engineering, Chapter 22: Addressing Cascading Failures (online edition, 2016) [https://sre.google/sre-book/addressing-cascading-failures/](https://sre.google/sre-book/addressing-cascading-failures/)

[19] National Institute of Standards and Technology (NIST). Artificial Intelligence Risk Management Framework (AI RMF 1.0), NIST AI 100-1 (2023) [https://nvlpubs.nist.gov/nistpubs/ai/nist.ai.100-1.pdf](https://nvlpubs.nist.gov/nistpubs/ai/nist.ai.100-1.pdf)

[20] National Institute of Standards and Technology (NIST). Artificial Intelligence Risk Management Framework: Generative Artificial Intelligence Profile, NIST AI 600-1 (2024) [https://nvlpubs.nist.gov/nistpubs/ai/NIST.AI.600-1.pdf](https://nvlpubs.nist.gov/nistpubs/ai/NIST.AI.600-1.pdf)

[21] Open Policy Agent. Policy Language (Rego) Documentation (2026) [https://www.openpolicyagent.org/docs/latest/policy-language/](https://www.openpolicyagent.org/docs/latest/policy-language/)

[22] Kubernetes Documentation. Validating Admission Policy (2026) [https://kubernetes.io/docs/reference/access-authn-authz/validating-admission-policy/](https://kubernetes.io/docs/reference/access-authn-authz/validating-admission-policy/)

[23] Kubernetes Documentation. Disruptions and PodDisruptionBudget (2026) [https://kubernetes.io/docs/concepts/workloads/pods/disruptions/](https://kubernetes.io/docs/concepts/workloads/pods/disruptions/)

[24] OWASP Foundation. OWASP Top 10 for Large Language Model Applications (2025) [https://genai.owasp.org/llm-top-10/](https://genai.owasp.org/llm-top-10/)

---

上一篇：[CTL-20｜算力与流量保护｜全局切流作为控制器：切流速率、缓存冷启动、惊群与切回的迟滞](./20-global-traffic-shift-control.md) · [目录](./README.md) · 下一篇：[CTL-21｜索引｜控制面排障 Runbook 总表与控制器失效案例库](./21-control-runbook-index.md)
