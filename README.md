# SRE-Control

我写的一本面向 SRE 的运行时控制工程电子书。限流、弃载、重试、熔断、自动扩缩、Kubernetes 控制面流控、配置推送、渐进发布与金丝雀判定、功率封顶、全局切流与概率型 Agent Simplex 安全控制，在书里都按同一种结构来读：传感器量出信号，控制器算出动作，执行器改变系统，系统再改变信号。很多线上大事故里部件没坏，坏的是这条回路，所以每篇讲一个控制器怎么设计、参数怎么算、它自己怎么失稳、失灵时怎么备用保障，并配公开事故复盘和一份能照做的 Runbook 清单。全书贯穿四个维度：信号与时延、增益与稳定、执行与爆炸半径、保护机制与回退。

全书 23 篇（正文 CTL-01～CTL-20、CTL-23 共 21 篇，外加两篇索引卷），分控制论基础、过载与准入、伸缩与编排、变更控制、算力与流量保护五个阶段：CTL-21 汇总全书 274 项检查和 51 起公开案例，CTL-22 汇总七组控制工程公式和 29 个子命令的复算脚本。

正文在 [`book/`](book/README.md)，从总览 CTL-00 读起，里面有篇目表和按线上症状跳读的路径；各篇末尾有上一篇、目录、下一篇的链接。

在线阅读：<https://zyaochen.github.io/sre-control/>，带侧边目录、全文搜索、深浅色切换和公式渲染。站点由 `mkdocs.yml` 从 `book/` 生成，推送到 `main` 后由 CI 发布；本地预览：`pip install -r docs-site/requirements.txt && mkdocs serve`。

交互游乐场：<https://zyaochen.github.io/sre-control/playground/>，把亚稳态迟滞环、利特尔定律拐点、反馈环振荡、自适应并发、弃载、断路器、重试预算、概率型 Agent 可变延迟相位裕度崩塌与 Simplex 安全壳（CTL-23）等八个控制器做成可拖参数、可分享现场链接的手绘实验，纯浏览器运行、免装依赖。

## SRE 系列

这本书讲控制器本身，和下面几本错开写、互相链接：

- [SRE-RunBook](https://zyaochen.github.io/sre-runbook/)：可靠性目标、度量、事故、变更与切流指挥
- [SRE-Network](https://zyaochen.github.io/sre-network/)：从协议栈到万卡集群的网络工程
- [SRE-System](https://zyaochen.github.io/sre-system/)：Linux 内核、容器运行时与 Kubernetes 节点
- [SRE-Data](https://zyaochen.github.io/sre-data/)：存储引擎、共识、数据库多活与缓存
- [SRE-Security](https://zyaochen.github.io/sre-security/)：证书、零信任、供应链与边界防护
- [SRE-Observability](https://zyaochen.github.io/sre-observability/)：遥测采集、时序与日志、变更感知
- [SRE-Facility](https://zyaochen.github.io/sre-facility/)：姊妹书，讲机房供电、制冷与硬件机群的物理面
- [SRE-AI Infra](https://zyaochen.github.io/sre-ai-infra/)：GPU 算力池化、万卡训练容错与检查点、在线推理显存与投机解码、模型网关与 Agent 运维治理
- [SRE-Runtime](https://zyaochen.github.io/sre-runtime/)：JVM/Go/Python/Node.js 内存与 GC、进程内并发舱壁、客户端 SDK、消息幂等与在线真实取证
- [SRE-Platform](https://zyaochen.github.io/sre-platform/)：IaC 状态与漂移、CI/CD 自依赖、GitOps 多集群、压测 FinOps、混沌工程与区域级冷启动
- [SRE-Edge](https://zyaochen.github.io/sre-edge/)：全球 Anycast/DNS/多 CDN 调度、多级缓存护源、边缘计算与抗 DDoS、移动端弱网/离线韧性与 95 计费 FinOps

延伸编外体系（4 卷独立手绘插画专著，不写值班 Runbook，与十二卷正传互补互链）：

- [分布式算法演进录](https://zyaochen.github.io/distributed-algorithms/)：1978–2026 分布式共识、复制、事务与形式化验证算法的理论推演、企业魔改与仿真
- [世界级生产事故解剖录](https://zyaochen.github.io/outage-anatomy/)：22 起跨层公开生产大停机的逐分钟全栈解剖、级联分类学与 12 书反查表
- [SRE 架构评审与故障推演](https://zyaochen.github.io/sre-review-drills/)：覆盖全部 12 层的 50 道生产级开放推演题、快速量级估算与三档评估标尺
- [可靠性形式化验证与故障仿真](https://zyaochen.github.io/reliability-verification/)：9 套 CI 实跑 TLA+ 双配置反例与 10 个纯标准库离散事件仿真相变实验
- [生产故障现场取证与排障实录](https://zyaochen.github.io/sre-debugging-labs/)：18 起六大故障域现场破案实录、干扰假线索证伪与确定性取证引擎 `tools/forensics.py`

## 目录结构

| 路径 | 内容 |
|---|---|
| `book/README.md` | CTL-00 总览：四维地图、23 篇篇目、按症状跳读的路径和与其他书的分工 |
| `book/NN-slug.md` | 第 NN 篇，文件名编号与标题里的 `CTL-NN` 一致 |
| `book/assets/NN-slug/fig-KK.svg` | 配图，共 206 张，已提交在仓库里，克隆即可离线看 |
| `figures/NN-slug/KK.json` | 配图 spec：只写一句判断标题、要素、数字和来源，版式由排版引擎生成 |
| `book.json` | 篇号前缀、阶段名与校验机制阈值，由 `tools/check_book.py` 读取；检查脚本、配图构建、站点钩子和 CI 与我的其他书稿仓库共用同一份 |
| `tools/check_book.py` | 全书校验机制：标题格式、开篇与导读、内联引用与参考文献一一对应、配图标题与 spec 对齐、Runbook 清单、篇幅和禁用词 |
| `tools/build_figures.py` | 从 spec 生成 SVG；`--check` 校验已提交的 SVG 与 spec 是否一致 |
| `tools/arith.py` | 复算书里的七组控制工程算术，只依赖 Python 标准库 |
| `calc/NN.py` | 每篇一个复算脚本（CTL-01～CTL-20、CTL-23），正文里注明「按 `calc/NN.py` 复算」的数字和代码块输出由它打印，只依赖 Python 标准库，在仓库根目录用 `python3 calc/NN.py` 运行 |
| `tools/test_check_book.py`、`tools/test_arith.py` | 上面两个脚本的单测 |
| `mkdocs.yml`、`docs-site/` | 在线阅读站的配置、构建钩子、样式和锁定依赖 |
| `.github/workflows/` | `check.yml` 跑 ruff、单测和校验机制；`pages.yml` 构建在线版并在推送 `main` 后发布 |

## 怎么检查

```bash
python3 -m unittest discover -s tools      # check_book 与 arith 的单测
python3 -m unittest discover -s docs-site  # MkDocs 构建钩子的单测
python3 tools/check_book.py --all          # 23 篇加总览，共 24 份 Markdown 的门禁
python3 calc/05.py                         # 复算某一篇正文里的全部算例
python3 tools/arith.py retry 0.5 3 3       # 复算示例：底层失败率 50%，每层重试 3 次，共 3 层
```

最后一条输出 `expected bottom-layer attempts x2.000 (worst case x64), failure passed up 5.421e-20`：底层的尝试次数期望只放大 2 倍，全败时是 64 倍。CTL-07 和 CTL-22 第 3 章讲为什么重试放大要按最坏值评审。全部子命令见 `python3 tools/arith.py` 的说明。

CI 在每次推送和 PR 上运行 `ruff`、单测和 `check_book.py --all`，并用 `mkdocs build --strict` 构建在线版。

## 限制

- 事实只用公开来源：IETF RFC、学术论文、开源项目的文档和源码，以及各家公开发布的事故复盘，正文每个事实带内联引用。书里不包含任何私有系统的未公开信息。
- 算例是示意：没有公开出处的参数都标明了「示意」，算式写在正文里，可以用 `tools/arith.py` 或该篇的 `calc/NN.py` 复算。它们不代表任何特定生产系统的读数，也不能代替压测。
- Runbook 命令上线前先演练：Kubernetes、Envoy、Argo Rollouts、Flagger、DCGM 等的默认值和指标名随版本变化，驱逐、切流、推送、封顶这类写操作要先在测试环境核验。
- 配图的排版引擎没有随本仓开源，`tools/build_figures.py` 需要它才能重新生成 SVG；渲染好的 SVG 已全部提交在 `book/assets/` 下，阅读不受影响。

## 许可

[MIT](LICENSE)。正文引用的标准、论文和公开技术报告，版权归原作者所有。
