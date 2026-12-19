# CTL-21｜索引｜控制面排障 Runbook 总表与控制器失效案例库

> 本卷收拢 21 篇正文（CTL-01～CTL-20、CTL-23）的 250 项排查清单与 51 起公开案例（50 起公开事故与 1 则厂商公告）及 24 个示意场景，按阶段、控制维度和使用时机建立索引，并摘出每份清单第一条可直接执行的命令。文末归结六种共同放大器，以及把公开事故改写成可验证演练题的五个步骤。

## 核心结论

- **21 份正文清单共 250 项**：控制论基础、伸缩与编排、变更控制各 48 项，过载与准入 46 项（[CTL-06](./06-load-shedding.md) 是 10 项），算力与流量保护 60 项（含 [CTL-23](./23-probabilistic-agent-simplex-control.md) 12 项）。加上 [CTL-22](./22-control-arithmetic.md) 与本篇各 12 项，全书 274 项。
- **维持效应把短触发拖成长故障**：DynamoDB 2015 年一次短暂网络中断后，重试让元数据服务停在高负载，恢复用了 4 小时 51 分钟[[1]](https://aws.amazon.com/message/5467D2/)；Cloudflare 2020 年交换机 6 分钟后自愈，自动切主却让 API 与控制台受影响 6 小时 33 分钟[[2]](https://blog.cloudflare.com/a-byzantine-failure-in-the-real-world/)。
- **全局一次性推送让故障没有阶段可停**：Cloudflare 2025-12-05 的熔断开关 1 分钟传遍全网[[3]](https://blog.cloudflare.com/5-december-2025-outage/)；Google Cloud 2025-06-12 一条策略几秒复制到全球[[4]](https://status.cloud.google.com/incidents/ow5i3PPK96RduMcb1SsW)；CrowdStrike 2024-07-19 的内容更新推了 78 分钟[[5]](https://www.crowdstrike.com/en-us/blog/falcon-content-update-preliminary-post-incident-report/)。
- **恢复期是第二个事故窗口**：Facebook 2021-10-04 担心流量激增和功耗反转，没有一次打开全部服务[[6]](https://engineering.fb.com/2021/10/05/networking-traffic/outage-details/)；Azure Front Door 2025-10-29 先手工放少数站点，1 小时 50 分钟后才交回自动调度[[7]](https://azure.status.microsoft/en-us/status/history/?trackingId=YKYN-BWZ)。

本篇在四个维度上的位置：第 1 章按维度给清单归类；第 3–5 章的失效环节里，传感器失真属于信号与时延，正反馈与互锁属于增益与稳定，推送范围属于执行与爆炸半径，退路缺失与恢复放量属于保护机制与回退；第 6 章的放大器是这些维度的交叉点。文中公开资料核对于 2026 年 12 月。

![正文 20 份清单共 238 项，五个阶段各约 48 项](assets/21-control-runbook-index/fig-01.svg)

| 章节 | 回答的线上问题 | 核心内容 | 首选工具 |
|---|---|---|---|
| 第 1 章 · 清单索引 | 全书有多少项检查，按维度和时机翻哪份 | 脚本实数、维度表、时机表 | 计数脚本 |
| 第 2 章 · 第一条命令 | 每份清单先敲什么，判据是什么 | 22 份清单的首条命令 | 各篇 Runbook |
| 第 3 章 · 信号、重试与互锁 | 小触发怎样被回路放大 | 17 起公开事故 | 官方复盘 |
| 第 4 章 · 全局推送 | 配置、开关和发布怎样一次伤到全网 | 11 起公开事故 | 官方复盘 |
| 第 5 章 · 自动化、算力与流量层 | 自动化、控制面、功率、算力与切流怎样坏 | 23 起公开案例、24 个示意 | 官方复盘 |
| 第 6 章 · 放大器与演练 | 共同结构是什么，怎样改成演练题 | 六种放大器、五步改题 | `tools/arith.py` |
| 第 7 章 · Runbook | 值班和评审时怎样用这些清单 | 12 条检查项 | 命令与判据 |

## 第 1 章 · 21 份正文清单、250 项检查：按阶段、维度与使用时机索引

清单项数用脚本数。全书 21 篇正文（CTL-01～CTL-20、CTL-23）每篇末章是一份 Runbook（图 1、图 2 保持前 20 篇基线分布，新增 CTL-23 计入算力与流量保护及保护机制与回退维度）。

### 1.1 用脚本数清每份清单

在仓库根目录运行，取每篇最后一个含 Runbook 的二级章节，数 `- [ ]` 开头的行；维度归属见第 1.2 节。

```bash
python3 - <<'EOF'
import collections, pathlib, re
DIM = {"信号与时延": "01 02 09 10 11 15", "增益与稳定": "03 04 05 08",
       "执行与爆炸半径": "06 12 13 18 20", "保护机制与回退": "07 14 16 17 19 23"}
stage, dim, row = collections.Counter(), collections.Counter(), collections.defaultdict(list)
for p in sorted(pathlib.Path("book").glob("[0-9][0-9]-*.md")):
    nn, t = p.name[:2], p.read_text(encoding="utf-8")
    name, heads = t.split("｜")[1], list(re.finditer(r"^## .*Runbook.*$", t, re.M))
    sec = re.split(r"^## ", t[heads[-1].end():], maxsplit=1, flags=re.M)[0] if heads else ""
    n = len(re.findall(r"^\s*- \[ \] ", sec, re.M))
    row[name].append(f"{nn}:{n}")
    stage[name] += n
    dim.update({d: n for d, ids in DIM.items() if nn in ids.split()})
for name, parts in row.items():
    print(name, " ".join(parts), "小计", stage[name])
print("正文", sum(stage.values()) - stage["索引"], "索引卷", stage["索引"], "全书", sum(stage.values()))
print("按维度:", "，".join(f"{k} {v}" for k, v in dim.items()))
EOF
```

```text
控制论基础 01:12 02:12 03:12 04:12 小计 48
过载与准入 05:12 06:10 07:12 08:12 小计 46
伸缩与编排 09:12 10:12 11:12 12:12 小计 48
变更控制 13:12 14:12 15:12 16:12 小计 48
算力与流量保护 17:12 18:12 19:12 20:12 23:12 小计 60
索引 21:12 22:12 小计 24
正文 250 索引卷 24 全书 274
按维度: 信号与时延 72，增益与稳定 48，执行与爆炸半径 58，保护机制与回退 72
```

正文清单只有 CTL-06 是 10 项，其余 20 篇均为 12 项。索引卷的 24 项是本篇第 7 章与 CTL-22 第 9 章的参数评审核对。

### 1.2 按四个维度归类

每份清单跨几个维度，这里按主维度归类：16 份沿用 MAINLINE 里各维度首次展开的篇目，其余 5 份按主线归入。[CTL-10](./10-predictive-scaling-headroom.md) 与 [CTL-15](./15-canary-sequential-testing.md) 核对的预测输入和判定样本属于信号是否可信，[CTL-18](./18-gpu-power-thermal-throttling.md) 聚焦单卡降频在同步屏障下的爆炸半径，[CTL-19](./19-training-job-control.md) 聚焦检查点回退、坏机隔离与重启预算限制，[CTL-23](./23-probabilistic-agent-simplex-control.md) 聚焦概率型 Agent 的 Simplex 安全壳、DCBF 投影与零 LLM 带外接管。

![四个维度里信号与时延的清单最多，6 份 72 项](assets/21-control-runbook-index/fig-02.svg)

| 维度 | 清单（份数，项数） | 回答的问题 | 值班先看 |
|---|---|---|---|
| 信号与时延 | CTL-01、CTL-02、CTL-09、CTL-10、CTL-11、CTL-15（6 份，72 项） | 控制器读的是哪个量、多旧、方向对不对 | CTL-01 第 2 条量感知时延；CTL-02 第 3 条 |
| 增益与稳定 | CTL-03、CTL-04、CTL-05、CTL-08（4 份，48 项） | 是否进入亚稳态、振荡或互锁 | CTL-03 第 1 条判定亚稳态；CTL-04 第 1 条量振荡周期 |
| 执行与爆炸半径 | CTL-06、CTL-12、CTL-13、CTL-18、CTL-20（5 份，58 项） | 一次动作影响多大、多快生效 | CTL-12 第 10 条先停执行器；CTL-18 第 3 条看异常位图；CTL-20 第 3 条定步长 |
| 保护机制与回退 | CTL-07、CTL-14、CTL-16、CTL-17、CTL-19、CTL-23（6 份，72 项） | 控制器失灵时停在哪里、谁接管 | CTL-07 第 5 条切断重试与对冲；CTL-16 第 7 条；CTL-19 第 10–12 条；CTL-23 第 8、11 条带外切断 |

### 1.3 按五个使用时机调取

下表按时机列出先翻的条目，判据取自对应条目。

![五个使用时机各有首选清单，事故中先停执行器](assets/21-control-runbook-index/fig-03.svg)

| 时机 | 先翻的条目 | 判据示例 |
|---|---|---|
| 上线前评审 | CTL-22 第 9 章；CTL-10 第 1–5 条；CTL-13 第 8–10 条；CTL-15 第 3 条；CTL-18 第 1–2 条；CTL-19 第 2–4、11 条 | 扩容批次就绪时延 p95 超过 120 s 才值得上预测器 |
| 参数变更 | CTL-01 第 6–7 条；CTL-02 第 7–8 条；CTL-04 第 9–11 条；CTL-08 第 3 条；CTL-19 第 2、9 条；CTL-20 第 3–4 条 | 同一字段有两个以上写入者，按单一属主处理 |
| 告警响应 | CTL-13 与 CTL-16 第 1 条；CTL-03 第 1–2 条；CTL-06、CTL-07、CTL-09、CTL-11 第 1 条；CTL-18 第 3–5 条 | 告警起点落在某次变更后的检测时延内，先按变更处理 |
| 事故中止血 | CTL-13 第 2、5、6 条；CTL-03 第 7–9 条；CTL-07 第 5 条；CTL-09 第 4 条；CTL-12 第 10 条；CTL-19 第 10、12 条 | 先停推送器，再回到最后已知良好版本 |
| 复盘后整改 | CTL-03、CTL-13、CTL-14、CTL-16、CTL-20 第 12 条；CTL-18 第 11–12 条 | 记下检测、决策、下发、生效四段各用了多久 |

止血一行的共同点是先停执行器：推送器、清理任务、节点扩缩器在故障中仍按原规则动作。Cloudflare 2026-02-20 的清理子任务撤回 1,100 个前缀后才被工程师手工终止[[8]](https://blog.cloudflare.com/cloudflare-outage-february-20-2026/)。

## 第 2 章 · 每份清单先敲哪条命令：按阶段速查

第一条命令用来尽快分清是哪个控制器在动、它的信号可不可信。每行写出项数、第一条带完整命令的条目号、命令原文和判据；第 1 条没有命令的，同时写出第 1 条的判断。占位符照搬原文。

![告警响后先按症状选清单，再敲那份清单的第一条命令](assets/21-control-runbook-index/fig-04.svg)

### 2.1 控制论基础（CTL-01–04：4 份，48 项）

- **CTL-01（12 项，第 1 条）**：`kubectl get hpa <name> -o yaml`。判据：写不出传感器的完整链路（谁采集、多久一次、窗口多长）时，先补这一段。
- **CTL-02（12 项，第 1 条）**：PromQL `sum(inflight_requests) / (sum(rate(requests_total[1m])) * sum(rate(request_duration_seconds_sum[1m])) / sum(rate(request_duration_seconds_count[1m])))`。判据：偏离 1 超过 20% 时，口径对齐之前不拿这些信号驱动控制器。
- **CTL-03（12 项，第 2 条）**：第 1 条先判定亚稳态，触发撤销后 10 分钟错误率仍高于基线 5 倍即按亚稳态处理。第 2 条：`curl -s 'http://127.0.0.1:9901/stats?filter=upstream_rq_(retry|total)$'`。判据：重试占比超过 10% 视为重试正在放大负载。
- **CTL-04（12 项，第 1 条）**：PromQL `kube_horizontalpodautoscaler_status_desired_replicas{namespace="<ns>",horizontalpodautoscaler="<name>"}` 画 6 小时曲线。判据：周期折成 $`P`$ 拍，回路时延约 $`(P/2-1)/2`$ 拍；比各段实测之和大 1 倍以上，先找漏算的那一段。

### 2.2 过载与准入（CTL-05–08：4 份，46 项）

- **CTL-05（12 项，第 1 条）**：`curl -s 'http://127.0.0.1:9901/stats?filter=adaptive_concurrency'`。判据：平时 `sample_rtt_msecs` 贴近 `min_rtt_msecs`、仅探测期报 503，按第 5 条调高 `min_concurrency` 与 `jitter`。
- **CTL-06（10 项，第 1 条）**：`curl -s 'http://127.0.0.1:9901/stats?filter=(downstream_rq_(2xx|4xx|5xx)|overload)'`。判据：混合 `p50` 降到 1–2 ms 而 `2xx` 速率下跌，判为快失败污染，之后只盯 `2xx`。
- **CTL-07（12 项，第 1 条）**：`curl -s 'http://127.0.0.1:9901/stats?filter=upstream_rq_(total|retry)$'`。判据：重试与首次请求之比正常期低于 2%，超过 10% 判定重试正在放大过载。
- **CTL-08（12 项，第 3 条）**：第 1 条读 `upstream_rq_pending_overflow`、`outlier_detection.ejections_active` 与客户端状态机 `OPEN`，分清舱壁、摘除还是熔断。第 3 条：`python3 -c 'rho0=0.60; e=0.25; print(round(rho0/(1-e)*100,1), round((1-rho0/0.85)*100,1))'`。判据：`max_ejection_percent` 不超过 $`(1 - \rho_0/0.85)\times 100\%`$。

### 2.3 伸缩与编排（CTL-09–12：4 份，48 项）

- **CTL-09（12 项，第 1 条）**：`kubectl describe hpa <name>` 读 Conditions。判据：`TooManyReplicas` 是顶到上限，`ScaleUpLimit` 是被限速，`ScaleDownStabilized` 是稳定窗口在保持高位；`ScalingActive` 为 False 先修指标。
- **CTL-10（12 项，第 1 条）**：`kubectl get pod <pod> -o jsonpath='{.metadata.creationTimestamp} {.status.conditions[?(@.type=="Ready")].lastTransitionTime}'`。判据：扩容批次 p95 超过 120 s 才值得上预测器，低于约 40 s 优先用温池和占位 Pod。
- **CTL-11（12 项，第 1 条）**：`kubectl get --raw /metrics | grep apiserver_flowcontrol_rejected_requests_total`。判据：只有一个优先级在拒绝，查该级客户端；多个优先级同时拒绝而请求量没变，转查 API Server 和 etcd 耗时。
- **CTL-12（12 项，第 1 条）**：`sum by (controller) (rate(controller_runtime_reconcile_total{result="success"}[5m]))` 除以对象数。判据：远高于对象 spec 的变化频率而 spec 没在变，查是否每轮写回时间戳类字段。

### 2.4 变更控制（CTL-13–16：4 份，48 项）

- **CTL-13（12 项，第 3 条）**：第 1 条对齐 60 分钟变更时间线，第 2 条先停推送器。第 3 条：`curl -s 'http://127.0.0.1:9901/stats?filter=update_(success|rejected)'`。判据：新版本占比超过 1% 且该批实例错误率高于其余 2 倍，判为这次推送引起。
- **CTL-14（12 项，第 1 条）**：`kubectl argo rollouts get rollout <name> -n <ns>`。判据：版本分布和控制器声称的权重不一致，先停发布再排查。
- **CTL-15（12 项，第 2 条）**：第 1 条确认判定的每条序列都按金丝雀和基线分开。第 2 条：`sum by (version) (increase(http_requests_total{service="svc"}[30m]))`。判据：两臂合计错误数少于 20 个，按样本不足处理，延长而不判定。
- **CTL-16（12 项，第 2 条）**：第 1 条导出开关平台告警前 60 分钟的审计日志。第 2 条：`sum by (service, reason) (rate(feature_flag_evaluations_total[5m]))`。判据：`ERROR` 加 `DEFAULT` 超过评估总量的 1%，或出现 `STALE`，说明有进程没用上开关服务的规则。

### 2.5 算力与流量保护与索引卷（CTL-17–20、CTL-23、CTL-22：6 份，72 项）

- **CTL-17（12 项，第 3 条）**：第 1 条确认保护对象的过载耐受，回路时延超过耐受时间的 50% 时下调阈值。第 3 条：`grep -H . /sys/class/powercap/intel-rapl:*/{name,enabled,constraint_*_name,constraint_*_power_limit_uw,constraint_*_time_window_us}`。判据：`long_term` 上限低于该机型日常峰值，说明有人或某个控制器留下了上限。
- **CTL-18（12 项，第 1 条）**：`nvidia-smi --query-gpu=index,persistence_mode --format=csv,noheader`（配合第 2 条查 `pstate,power.limit,enforced.power.limit`）。判据：非 `Enabled` 时容器退出会让 `-pl` 与 `-lgc` 退回默认值；`enforced < power.limit` 说明存在带外残留封顶，先 `DRAIN` 节点。
- **CTL-19（12 项，第 6 条）**：第 1 条统计近 14 天意外中断求作业级 $`M`$ 与 $`\text{ETTR}`$（万卡低于 90% 先拆四项损耗）。第 6 条：`srun --wait=60 --kill-on-bad-exit=1`（同时配第 4 条通信超时 60–120 s 与第 10 条 `kubectl cordon <node>`）。判据：阻断单进程坏退后其余节点无限空等，以及未隔离坏机重回调度池。
- **CTL-20（12 项，第 3 条）**：第 1 条按 $`u \cdot N/(N-1)`$ 算疏散后利用率，超过 0.8 先扩容或降级再切。第 3 条：`python3 -c 'cap=12000; own=5000; h=0.0; print(round((0.9*cap-own)/(1-h)))'`。判据：输出是第一步最多能放的 req/s，超过就拆成更多步。
- **CTL-23（12 项，第 1 条）**：`python3 calc/23.py`（核对真实告警上下文的 Agent p99 推理时延与临界时延 $`\tau_{\text{crit}}`$）。判据：$`\tau_{\text{p99}} > 0.3\,T_p`$ 或相位裕度低于 $`45^\circ`$ 时严禁直连主闭环，必须降级为 Simplex 异步候选者。
- **CTL-22（12 项，第 1 条）**：`python3 tools/arith.py mmc <c> <ρ> <S>`。判据：输出的 $`E[W]`$ 超过 $`S/2`$ 时下调目标利用率。


## 第 3 章 · 控制器失效案例库（一）：信号失真、重试放大与控制器互锁

第 3–5 章只收各篇第 5 章的 51 起公开案例（50 起公开事故与 1 则厂商公告），标签照抄原篇，每起给日期、原篇写了的时长、一句机制、失效环节和出处篇；数字以原篇为准，两篇都写过的链接到完整展开的那一篇。

本章 17 起的触发都很小，回路里的某一段把它放大或锁住：传感器读反方向，重试和回源把过载喂回系统，或两个各自正确的控制器作用在同一个对象上。

![触发都很小，维持效应把影响拖到数小时](assets/21-control-runbook-index/fig-05.svg)

### 3.1 【公开事故】Slack 2021-01-04：CPU 读数与负载反向

丢包让线程等待、CPU 下降，控制器先缩容；线程利用率随后上升，7:01 到 7:15 尝试加 1,200 台服务器，压垮了装机用的 provision-service[[9]](https://slack.engineering/slacks-outage-on-january-4th-2021/)。失效环节：传感器方向反了，执行链路接不住动作（[CTL-02](./02-queueing-for-controllers.md) 第 5.1 节）。

### 3.2 【公开事故】Heroku 2011–2013：路由集群扩容，排队指标失真

每个路由节点各自维护每个应用的队列，节点越加越多，最后实际上在做随机负载均衡，路由层报告的排队和服务时间与实际不符[[10]](https://www.heroku.com/blog/routing_performance_update/)。失效环节：执行器随扩容退化，传感器随之失真（[CTL-02](./02-queueing-for-controllers.md) 第 5.2 节）。

### 3.3 【公开事故】Facebook 2010-09-23：自动修复配置的回路锁住数据库

网站约 2.5 小时无法访问。一个配置值被判无效，每个客户端都查数据库修复；查询出错又被当成无效值并删掉缓存键，原始问题修好后查询仍在继续[[11]](https://engineering.fb.com/2010/09/23/uncategorized/more-details-on-today-s-outage/)。失效环节：控制器把自身造成的错误当成输入（[CTL-03](./03-metastable-failures.md) 第 5.1 节）。

### 3.4 【公开事故】DynamoDB 2015-09-20：扩容要先暂停请求

一次短暂网络中断后，存储服务器取成员数据超时、下线并重试，错误率稳定在约 55%；扩容的管理请求执行不了，5:06 暂停请求后才加上容量，从中断到恢复 4 小时 51 分钟[[1]](https://aws.amazon.com/message/5467D2/)。失效环节：重试维持过载，扩容依赖被压住的对象（[CTL-03](./03-metastable-failures.md) 第 5.2 节）。

### 3.5 【公开事故】AWS us-east-1 2021-12-07：连接风暴与同网的监控

一次扩容自动化触发内部网络客户端的意外行为，连接与重试压垮两张网络之间的设备；监控也在内部网络上，团队只能看日志，6 小时 52 分钟后设备才全部恢复[[12]](https://aws.amazon.com/message/12721/)。失效环节：客户端没有退避，传感器与被控对象同网（[CTL-03](./03-metastable-failures.md) 第 5.3 节）。

### 3.6 【公开事故】Grafana Labs 2019-07-19：副本补齐与优先级抢占首尾相接

新集群 Pod 拿到默认 medium 优先级，抢占了尚未设优先级的生产 Ingester；ReplicaSet 补出的新 Pod 也是 medium，又抢占下一个，直到全部被抢占，持续 26 分钟[[13]](https://grafana.com/blog/2019/07/24/how-a-production-outage-was-caused-using-kubernetes-pod-priorities/)。失效环节：两个正确的控制器作用于同一对象（[CTL-04](./04-oscillation-stability.md) 第 5.1 节）。

### 3.7 【公开事故】Uber Cinnamon 早期版本（2023 披露）：参考时延随过载上漂

早期版本周期性地把 `targetLatency` 重置为最新样本，长过载中取到带排队的高时延，参考时延与并发上限一起阶梯式上漂；博客没有给出时长与影响[[14]](https://www.uber.com/us/en/blog/cinnamon-auto-tuner-adaptive-concurrency-in-the-wild/)。失效环节：设定值被受控量污染（[CTL-05](./05-adaptive-concurrency.md) 第 5.1 节）。

### 3.8 【公开事故】GitLab.com Gitaly 2025-11-20（#20875）：限流在 60 与 20 间振荡

内存观察器把 `active_file` 页缓存算作占用，2 个周期（60 s）把上限从 60 砍到 20，再用 20 min 爬回 60[[15]](https://gitlab.com/gitlab-com/gl-infra/production/-/work_items/20875)。失效环节：传感器口径（[CTL-05](./05-adaptive-concurrency.md) 第 5.2 节）。

### 3.9 【公开事故】Discord 2026-03-25：无界邮箱堵住 etcd 续约

持续 3 小时 17 分钟。会话启动限额迁到 Kubernetes 后没有重调；etcd 租约请求与连接池共用一个单线程监管进程，阻塞超过 60 s TTL 后 15 台同步器全部掉出哈希环，单纯重启连续失败[[16]](https://discord.com/blog/behind-the-scenes-of-the-3-25-26-voice-outage)。失效环节：静态限额失配，心跳没有与数据面隔离（[CTL-06](./06-load-shedding.md) 第 5.3 节）。

### 3.10 【公开事故】GitHub 2026-02-09：上层缺定向弃载开关

客户端发版使读请求增长 10 倍以上，缓存 TTL 又从 12 小时改为 2 小时，周一峰值压垮认证与用户管理数据库；复盘指出缺乏足够细的开关封堵特定异常客户端[[17]](https://github.blog/news-insights/company-news/addressing-githubs-recent-availability-issues-2/)。失效环节：弃载粒度不够（[CTL-06](./06-load-shedding.md) 第 5.1 节）。

### 3.11 【公开事故】GitHub 2026-08-26：压力信号没有接到自动节流

约 2 小时 53 分钟，波及 386 个组织。突发打满 Actions 共享主库，没有在早期压力信号出现时自动节流入站流量的机制，人工首轮限流又偏高[[18]](https://github.blog/news-insights/company-news/github-availability-report-august-2026/)。失效环节：信号与执行器之间没有回路（[CTL-06](./06-load-shedding.md) 第 5.2 节）。

### 3.12 【公开事故】Cloudflare 2025-09-12：循环调用叠加重启后集中重新认证

降级 75 分钟。控制台循环请求 Tenant Service；重启服务时所有控制台同时重新认证形成惊群，遥测又不区分重试与新请求[[19]](https://blog.cloudflare.com/deep-dive-into-cloudflares-sept-12-dashboard-and-api-outage/)。失效环节：重启后客户端集中重新认证形成惊群（复盘把随机延迟列为事后改进项），传感器混同重试与首发（[CTL-07](./07-retry-budget-deadline.md) 第 5.1 节）。

### 3.13 【公开事故】GitHub 2026-08-17：边车触顶叠加认证重试

历时 7 小时 35 分钟，峰值 56.07% 的请求失败或变慢。边车触及并发上限未扩缩，潜伏的客户端重试缺陷放大了打向内部认证端点的流量，止血后分阶段放回[[18]](https://github.blog/news-insights/company-news/github-availability-report-august-2026/)。失效环节：重试缺预算，执行器有隐性上限（[CTL-07](./07-retry-budget-deadline.md) 第 5.2 节）。

### 3.14 【公开事故】DoorDash 2022-05-12：超时重试打满共享 Envoy

约三个半小时。配送库缩容后查询变慢，超时与重试推高共享 Envoy 的在途请求，16:12 撞上 Envoy 默认熔断并发上限（Envoy 文档默认值为 1,024），连无关的主站一起返回 503；关掉消费者流量后用 30 分钟逐步放量[[20]](https://careersatdoordash.com/blog/doordashs-may-12th-outage/)。失效环节：静态超时与无预算重试压垮共享执行器（[CTL-07](./07-retry-budget-deadline.md) 第 5.3 节）。

### 3.15 【公开事故】Zalando（2026-10-08 披露）：半开探测与 HPA 缩容互锁

熔断后流量跌到约 5 req/s/Pod，HPA 缩到 3 个 Pod；空载探针跑出低时延令熔断器合闸，单 Pod 流量跃升 10 倍，约 3 s 内重开，约 95% 的流量持续数小时被拒[[21]](https://engineering.zalando.com/posts/2026/10/thundering-herd-of-circuit-breakers.html)。失效环节：两个控制器互为输入（[CTL-08](./08-circuit-breaker-outlier.md) 第 5.1 节）。

### 3.16 【公开事故】HubSpot 2024-08-27：批量摘除带来 11 倍连接冲击

配置更新拖慢健康检查，一批负载均衡实例被同时摘除，存活实例承受平时峰值 11 倍的连接，共 68 分钟，客户显性受损 56 分钟[[22]](https://hubspot.engineering/blog/hubspot-incident-aug27/)。失效环节：摘除没有比例上限（[CTL-08](./08-circuit-breaker-outlier.md) 第 5.2 节）。

### 3.17 【公开事故】Miro 2023–2024：拉长健康检查超时，堵住了泄压阀

健康检查超时从 4 s 改成 59 s 后摘除止住，此后连续 6 周每天午后有单机 CPU 冲上 100%；粘滞 Cookie 不断续期，原来的 4 s 摘除恰好在打断粘滞[[23]](https://miro.com/articles/engineering/a-sticky-post-mortem/)。失效环节：改参数去掉了一处隐含的负反馈（[CTL-08](./08-circuit-breaker-outlier.md) 第 5.3 节）。

## 第 4 章 · 控制器失效案例库（二）：配置、开关与发布的全局推送

本章 11 起坏在变更的执行器上：推送器、生成器、熔断开关、发布控制器。作用范围大过故障本身，判定是否安全的信号要么来得太晚，要么没有接回执行器。

![数据和开关几秒到几分钟传遍全网，叫停要几十分钟以上](assets/21-control-runbook-index/fig-06.svg)

### 4.1 【公开事故】Google Compute Engine 2016-04-11：金丝雀的结论没有回到推送器

失败保护路径的缺陷删掉了全部 GCE IP 段，金丝雀判定不安全，结论却没传回推送流程；Anycast 冗余掩盖了逐站点撤回，4 小时 17 分钟后最后一个站点收到配置，全部区域失去外部连接 18 分钟[[24]](https://status.cloud.google.com/incident/compute/16007)。失效环节：判定没有进回路，传感器被冗余掩盖（[CTL-13](./13-config-push-poison-pill.md) 第 5.1 节）。

### 4.2 【公开事故】Cloudflare 2025-11-18：每 5 分钟生成一次的异常载荷

权限变更让特征文件超过代理预分配的 200 个特征上限，代理 panic；生成器每 5 分钟跑一次，好坏文件交替，错误率来回摆动。从影响开始到停止生成共 176 分钟[[25]](https://blog.cloudflare.com/18-november-2025-outage/)。失效环节：推送器就是生成器，代理没有退回上一份文件的路径（[CTL-13](./13-config-push-poison-pill.md) 第 5.2 节）。

### 4.3 【公开事故】Google Cloud 2025-06-12：代码分区域发布，数据几秒到全球

新代码按区域发布，出错路径要一次策略变更才触发，且无开关保护；一条带空白字段的策略几秒复制到全球，各区域崩溃循环。红色按钮 40 分钟内推完，us-central1 因重启惊群用了约 2 小时 40 分钟[[4]](https://status.cloud.google.com/incidents/ow5i3PPK96RduMcb1SsW)。失效环节：代码有阶段闸门，数据没有（[CTL-13](./13-config-push-poison-pill.md) 第 5.3 节）。

### 4.4 【公开事故】CrowdStrike 2024-07-19：内容更新没有分阶段

UTC 04:09 推送快速响应内容，05:27 撤回，这 78 分钟里推送一直在进行[[5]](https://www.crowdstrike.com/en-us/blog/falcon-content-update-preliminary-post-incident-report/)；校验器按 21 个输入检查、解释器只拿到 20 个，整改后才给模板实例加了部署环[[26]](https://www.crowdstrike.com/wp-content/uploads/2024/08/Channel-File-291-Incident-Root-Cause-Analysis-08.06.2024.pdf)。失效环节：配置执行器没有阶段，校验与解释的约定不一致（[CTL-13](./13-config-push-poison-pill.md) 第 5.4 节）。

### 4.5 【公开事故】Cloudflare 2025-12-05：熔断开关第一次作用在 execute 规则上

熔断开关走全局配置系统，1 分钟传遍全网；规则被跳过后，Lua 代码读取不存在的 execute 对象，使用旧代理与托管规则集的客户请求全部返回 500，约占全部 HTTP 流量的 28%，影响约 25 分钟[[3]](https://blog.cloudflare.com/5-december-2025-outage/)。失效环节：止损开关自身有一条从未执行过的代码路径（[CTL-16](./16-feature-flags-kill-switch.md) 第 5.1 节）。

### 4.6 【公开事故】LaunchDarkly 2026-07-10：一部分 SDK 停止重连

只有状态页记录。日志出现 giving up permanently 或 401 的服务，重启前收不到旗标更新[[27]](https://status.launchdarkly.com/incidents/chywwz01ptb0)。受影响的是 09:11 至 11:42 PT 尝试建连的实例，窗口 151 分钟，残留事件到 07-29 关闭[[28]](https://status.launchdarkly.com/incidents/44vx9yyr4vgw)。失效环节：执行器静默掉出回路（[CTL-16](./16-feature-flags-kill-switch.md) 第 5.2 节）。

### 4.7 【公开事故】Stripe 2019-07-10：回滚到稳定版本，撞上新配置

选主缺陷造成第一次降级 27 分钟；回滚到旧版本后，旧版本与新近的配置变更相互作用耗尽 CPU，第二次降级 93 分钟，比第一次长 66 分钟[[29]](https://stripe.com/rcas/2019-07-10)。失效环节：回滚目标只在旧配置下验证过（[CTL-14](./14-progressive-delivery-controllers.md) 第 5.1 节）。

### 4.8 【公开事故】Knight Capital 2012-08-01：回滚唤醒旧代码

新代码复用了旧功能的标志位，8 台服务器漏更 1 台；排障时从另外 7 台卸载新代码，让旧代码在全部 8 台上被激活，约 45 分钟里不断发出子订单，亏损 4.6 亿美元[[30]](https://www.sec.gov/files/litigation/admin/2013/34-70694.pdf)。失效环节：回滚没有考虑标志位语义（[CTL-14](./14-progressive-delivery-controllers.md) 第 5.2 节）。

### 4.9 【公开事故】Facebook 配置金丝雀（SOSP 2015 论文，未注明日期）：拒绝被当成误报

论文记录三件事：20 台的阶段拦下一次模式不兼容；工程师认定拒绝是误报并越过，引起更多崩溃；小规模金丝雀压不出存储负载问题，之后加了数千台的阶段[[31]](https://sigops.org/s/conferences/sosp/2015/current/2015-Monterey/printable/008-tang.pdf)。失效环节：人把判定挡在回路外，规模不足以触发（[CTL-15](./15-canary-sequential-testing.md) 第 5.1 节）。

### 4.10 【公开事故】GitHub 2025-08-05：删列迁移没有接上监控信号

ORM 仍引用被删的列，峰值约 4% 的网页和 REST API 流量出错，持续 32 分钟；修复漏了定制与金丝雀环境，又引发约 0.1% 拉取请求流量的二次事故，到 19:45 才解决[[32]](https://github.blog/news-insights/company-news/github-availability-report-august-2025/)。失效环节：推进关卡没有读应用监控（[CTL-15](./15-canary-sequential-testing.md) 第 5.2 节）。

### 4.11 【公开事故】Spotify 2026-09-29：发布系统每次同步改回 minReplicas

两项变更叠加，副本数字段进了 diff，每次同步都被设成最小副本数，历时 5 小时 49 分钟；恢复时登录流量是事故前的 200 倍[[33]](https://engineering.atspotify.com/2026/11/september-29-outage-incident-report-what-we-learnt)。失效环节：发布系统与 HPA 抢写同一字段（[CTL-09](./09-autoscaling-loops.md) 第 5.1 节）。

## 第 5 章 · 控制器失效案例库（三）：自动化与控制面自身失效、算力功率与流量层的控制器

第 5.1–5.12 节是自动化和控制面：切主太快、执行器撞上隐性上限、修复路径经过故障对象、空输入被读成全部。第 5.13–5.23 节是功率、GPU 算力与切流这类物理、训练作业和流量层的控制器。最后一节单独列出示意场景。

![控制面与自动化的失效集中在五处](assets/21-control-runbook-index/fig-07.svg)

### 5.1 【公开事故】GitHub 2018-10-21：43 秒的分区触发跨区域切主

一次维护让东海岸枢纽与主数据中心断连 43 秒，Orchestrator 在分区期间把写入切到西海岸，两边各有对方没有的写入，主库无法安全切回，服务降级 24 小时 11 分钟[[34]](https://github.blog/news-insights/company-news/oct21-post-incident-analysis/)。失效环节：不可逆动作没有足够的驻留时间（[CTL-01](./01-feedback-loop-anatomy.md) 第 5.2 节）。

### 5.2 【公开事故】Cloudflare 2020-11-02：选举平票，一分钟内自动切主

交换机部分失效 6 分钟后自愈；etcd 选举反复平票而只读，集群管理系统把只读当成主库不健康，自动提升副本并重建全部副本，承载认证的集群被压垮，API 与控制台受影响 6 小时 33 分钟[[2]](https://blog.cloudflare.com/a-byzantine-failure-in-the-real-world/)。失效环节：快控制器做了要几小时才能撤销的动作（[CTL-04](./04-oscillation-stability.md) 第 5.2 节）。

### 5.3 【公开事故】Datadog 2023-03-08：节点不就绪，CA 一直加到上限

节点无法 Ready，Pending 不减，CA 一直加到每集群 6,000 节点的上限，挂网卡的云 API 调用超过 99% 被限流；停掉 CA、删除未就绪节点后才恢复[[35]](https://www.datadoghq.com/blog/engineering/2023-03-08-deep-dive-into-platform-level-recovery/)。失效环节：传感器分不清没有节点和节点未就绪，执行器加重共享依赖（[CTL-09](./09-autoscaling-loops.md) 第 5.2 节）。

### 5.4 【公开事故】Pokémon GO 2016：被拒的连接不在监控里

真实客户端需求比观测高 200%，因为前端代理拒绝的连接没进入站监控；随后的重试让 GCLB 全球容量实际减少了 50%[[36]](https://sre.google/workbook/managing-load/)。失效环节：容量规划的输入被过载截断（[CTL-10](./10-predictive-scaling-headroom.md) 第 5.1 节）。

### 5.5 【公开事故】GitHub Actions 2026-08-06：常规部署吃掉了缓冲

报告标题记 10 小时 42 分，影响摘要写约 9 小时。滚动替换 Pod 让一个站点容量短暂下降，流量转向其余站点并推过上限，贴着上限运行的服务与网格入口没有余量[[18]](https://github.blog/news-insights/company-news/github-availability-report-august-2026/)。失效环节：缓冲被执行动作本身消耗（[CTL-10](./10-predictive-scaling-headroom.md) 第 5.2 节）。

### 5.6 【公开事故】Neon 2025-05：冷启动路径失效，预热池接住新请求

控制面查询变慢 10 到 100 倍，Pod 涨到约 8,000 个（规划 6,000），耗尽 3 个子网中 2 个的 IP，新数据库无法启动，两次合计 5.5 小时；预热池扩大一倍后客户影响消失[[37]](https://neon.com/blog/postmortem-delayed-start-compute-operations)。失效环节：执行器的隐性上限是子网 IP（[CTL-10](./10-predictive-scaling-headroom.md) 第 5.3 节）。

### 5.7 【公开事故】OpenAI 2024-12-11：删除肇事服务也要经过控制面

新遥测服务让每个节点执行高开销 API 操作，压垮大集群的 API Server；删除它要访问 API，复盘称被锁在外面，客户影响共 262 分钟[[38]](https://status.openai.com/incidents/ctrsv3lwd797)。失效环节：执行器依赖被控对象（[CTL-11](./11-k8s-control-plane-overload.md) 第 5.1 节）。

### 5.8 【公开事故】Pinterest 2020：kubelet 无界重试，API Server 负载跳升 7 倍

Pod 创建达到规划容量约 3 倍，API Server 被 OOM 杀掉；Reflector 重试无上界，全集群同步重连让负载跳升 7 倍[[39]](https://medium.com/pinterest-engineering/scaling-kubernetes-with-assurance-at-pinterest-a23f821168da)。整改是给 ListWatch 重试加指数退避和抖动（[CTL-11](./11-k8s-control-plane-overload.md) 第 5.2 节）。

### 5.9 【公开事故】Palark 2023：Cilium 批量 LIST，内存到 50 GB

Cilium 大量 LIST 让 API Server 内存到 50 GB，一台崩溃后请求转到另一台再崩；单建 FlowSchema 与优先级（份额 5、16 个队列、手牌 4）后，控制面节点恢复原规格[[40]](https://palark.com/blog/kubernetes-api-flow-control-management/)。失效环节：单一客户端没有在 APF 里隔离（[CTL-11](./11-k8s-control-plane-overload.md) 第 5.3 节）。

### 5.10 【公开事故】Cloudflare 2026-02-20：空参数被读成全部前缀

清理子任务调用 `/v1/prefixes?pending_delete` 没带值，服务端返回全部 BYOIP 前缀，子任务逐个删除，50 分钟里某个 BGP 邻居看到 1,100 个前缀被撤回，由工程师手工终止[[8]](https://blog.cloudflare.com/cloudflare-outage-february-20-2026/)。失效环节：空输入的语义是全部，没有过快或过广的熔断（[CTL-12](./12-reconcile-automation-blast-radius.md) 第 5.1 节）。

### 5.11 【公开事故】Google 退役自动化（SRE 书第 7 章，未注明日期）：空集被读成全部

重跑的退役流程算出待擦除集合为空，空集被当成特殊值解释为全部，几分钟内几乎全部 CDN 机器被擦盘，重装用了将近两天[[41]](https://sre.google/sre-book/automation-at-google/)。失效环节：输入校验与执行速率都没有保护边界（[CTL-12](./12-reconcile-automation-blast-radius.md) 第 5.2 节）。

### 5.12 【公开事故】Google Cloud GCVE（2024 年 5 月披露）：留空参数变成一年后的删除

部署时一个参数留空，系统填入 1 年期满自动删除的默认值；一年后私有云被删且没有通知，备份支撑了恢复[[42]](https://cloud.google.com/blog/products/infrastructure/details-of-google-cloud-gcve-incident)。失效环节：以时间为触发的控制器执行一年前算好的差集（[CTL-12](./12-reconcile-automation-blast-radius.md) 第 5.3 节）。

### 5.13 【公开事故】Facebook Altoona（Dynamo 论文，未注明日期）：恢复期浪涌被压住

恢复时流量回灌、服务器同时启动，一台 SB 的功率升到日常峰值的 1.3 倍；上层控制器对三个超额的行封顶约 20 分钟，解封后回弹仍在限值以下[[43]](https://research.facebook.com/publications/dynamo-facebooks-data-center-wide-power-management-system/)。这是控制器按设计工作的记录（[CTL-17](./17-power-capping-control.md) 第 5.1 节）。

### 5.14 【公开事故】Wikimedia Dell R320（2016–2018，公开工单）：平台降功耗请求卡住

多台 R320 出现 `acpi_pad` 内核线程占满 CPU，在 16 台上批量卸载模块并在其中 15 台成功列入黑名单后仍复发，将仍在用机器的 BIOS（多为 1.2.4、`heze` 为 1.3.5）升至 2.4.2 后工单关闭[[44]](https://phabricator.wikimedia.org/T162850)，升级后未再见告警见 CTL-17 第 5.2 节所引监控说明页。失效环节：执行器卡在动作状态，输出看不见（[CTL-17](./17-power-capping-control.md) 第 5.2 节）。

### 5.15 【公开事故】Facebook 2021-10-04：所有站点同时撤路由

维护命令断开全部骨干连接，权威 DNS 服务器连不上数据中心就撤销 BGP 通告，所有站点一起撤销；恢复时担心流量激增和几十兆瓦的功耗反转，逐步放回负载[[6]](https://engineering.fb.com/2021/10/05/networking-traffic/outage-details/)。失效环节：本地控制器的传感器对全局故障是共模的（[CTL-20](./20-global-traffic-shift-control.md) 第 5.1 节）。

### 5.16 【公开事故】AWS us-east-1 2025-10-20：健康检查好坏交替，DNS 来回翻转

全事件 14 小时 32 分钟。新实例没连通就被投入服务，检查结果交替，NLB 节点被从 DNS 移除又加回，进而触发可用区级自动故障转移，9:36 关掉自动故障转移才止住[[45]](https://aws.amazon.com/message/101925/)。失效环节：传感器翻转，执行器没有迟滞（[CTL-20](./20-global-traffic-shift-control.md) 第 5.2 节）。

### 5.17 【公开事故】Azure Front Door 2025-10-29：先手工放少数站点

最后已知良好快照也被坏配置污染；修正后 18:30 手工把流量放到少数健康站点，20:20 交回自动调度，全程 8 小时 24 分钟[[7]](https://azure.status.microsoft/en-us/status/history/?trackingId=YKYN-BWZ)。失效环节：站点状态不明时自动调度的前提不成立（[CTL-20](./20-global-traffic-shift-control.md) 第 5.3 节）。

### 5.18 【厂商公告】Dell PowerEdge XE8640（2025-04，KB 000220508）：边角条件激活外部电源刹车

4 卡 H100 SXM5 满载压测温度仅 45–47 °C、功耗 197–386 W，却同时亮起 `HW Slowdown` 与 `HW Power Brake Slowdown`（`0x88`），算力跌至约 54k–58k Gflops；同步升级 BIOS、CPLD 1.2.2 与 iDRAC 7.10.30 后恢复约 300k Gflops[[46]](https://www.dell.com/support/kbdoc/en-us/000220508/poweredge-xe8640)。失效环节：硬件级否决权绕过带内上限设置（[CTL-18](./18-gpu-power-thermal-throttling.md) 第 5.1 节）。

### 5.19 【公开事故】LUMI 超算 2025-07-23 至 08-03：热浪下预留超 1,000 个节点并停日间 GPU

数据中心遭遇热浪，运维预留超 1,000 个节点并在 7 月 31 日与 8 月 1 日高温时段将 GPU 节点置为不可用，至 8 月 3 日早间解除[[47]](https://lumi-supercomputer.eu/lumi-service-status/lumi-service-notice-increased-queue-times/)。失效环节：排热封顶时用上层准入减载避免在役节点落入热降频慢卡放大（[CTL-18](./18-gpu-power-thermal-throttling.md) 第 5.2 节）。

### 5.20 【公开事故】BigScience BLOOM-176B 2022-04-28：单卡慢 2.39% 拖低 384 卡吞吐 5.37%

384 张 A100 训练无报错下步时从 105.16 s 升至 111.14 s（吞吐从 149.10 跌至 141.09 TFLOPs）；周末仅 3 台备机，轮换 `sbatch --exclude` 二分查出单机基准仅慢 2.39% 的慢卡[[48]](https://raw.githubusercontent.com/bigscience-workshop/bigscience/master/train/tr11-176B-ml/chronicles.md)。失效环节：缺分段算力探针，单卡微慢在同步训练中被跨倍放大（原文未解释放大机理，见 [CTL-18](./18-gpu-power-thermal-throttling.md) 第 5.3 节）。

### 5.21 【公开事故】Meta OPT-175B 2021–2022：坏机未硬隔离叠加小缓冲池反复抽回原坏机

992 张 A100 早期仅配 4 台缓冲主机，换机常再次拿回同一台坏机器；CTL-19 按 124+4 池均匀重抽模型估算命中率为 `124/128 = 96.88%`（原日志未给出该数）。12 月 6 日 5 台同坏超出缓冲池容量，12 月 21 日扩池时又误删整个集群[[49]](https://github.com/facebookresearch/metaseq/blob/main/projects/OPT/chronicles/27_percent_update.md)[[50]](https://github.com/facebookresearch/metaseq/blob/main/projects/OPT/chronicles/56_percent_update.md)[[51]](https://github.com/facebookresearch/metaseq/blob/main/projects/OPT/chronicles/final_update.md)。失效环节：重排前未隔离坏节点，人工扩池缺爆炸半径限制（[CTL-19](./19-training-job-control.md) 第 5.1 节）。

### 5.22 【公开事故】BigScience BLOOM-176B 2022-03/04/05：存盘前两步崩溃丢 7.3 h 与评估死锁空转

2022-03-21 在 250 步保存周期末差 2 步崩溃丢 7.3 小时工作，CTL-19 推算 40 s 存盘对应的 Daly 最优间隔远短于 7.29 h。04-30 评估死锁致 384 卡 `GPU-Util` 显示 100% 空转超 3 小时、查因与回滚累计损失约 18 小时，05-18 复发后定位为验证集 `DataLoader` 锁竞态[[48]](https://raw.githubusercontent.com/bigscience-workshop/bigscience/master/train/tr11-176B-ml/chronicles.md)。失效环节：保存周期脱离故障率，通信看门狗缺位且 `GPU-Util` 失真（[CTL-19](./19-training-job-control.md) 第 5.2 节）。

### 5.23 【公开事故】Meta AI 研究集群（HPCA 2025 披露）：1,024 卡作业循环重排 35 次触发 548 次抢占

一个 1,024 卡作业遇 `NODE_FAIL` 后无上限重入队 35 次，累计触发 548 次低优任务抢占、波及超 7,000 张 GPU；常规每 5 分钟运行的周期性健康检查漏掉了 40 台柠檬节点[[52]](https://arxiv.org/abs/2410.21680)。失效环节：重入队无进度校验机制与速率上限，常规周期性健康检查漏检间歇故障（[CTL-19](./19-training-job-control.md) 第 5.3 节）。

### 5.24 【示意】各篇的示意场景

以下 24 个场景按机制构造，数字是算例，不对应具名组织；CTL-01 第 5.3 节取自 SRE Workbook 的虚构公司算例。

| 篇·节 | 场景 |
|---|---|
| CTL-01 5.3 | 利用率感知的负载均衡吸进弃载区 |
| CTL-02 5.3 | 按平均时延做比例扩缩 |
| CTL-03 5.4 | 发布清空进程内缓存 |
| CTL-04 5.3 | HPA 与 VPA 同时盯 CPU |
| CTL-05 5.4 | `min_concurrency` 默认值叠加零抖动 |
| CTL-06 5.4 | 鉴权之后才弃载 |
| CTL-07 5.4 | 三跳静态超时叠加静态对冲 |
| CTL-08 5.4 | 同区路由、摘除与无预算重试 |
| CTL-09 5.3 | JVM 预热与过早就绪 |
| CTL-09 5.4 | 缩容断连 |
| CTL-10 5.4 | 预测器学进上周的故障凹坑 |
| CTL-11 5.4 | 滚动升级后的重新 LIST 风暴 |
| CTL-12 5.4 | 网络分区卡在 54.5% |
| CTL-14 5.3 | 低流量服务的金丝雀 |
| CTL-14 5.4 | 共享 ConfigMap |
| CTL-15 5.3 | 每 10 分钟判一次 |
| CTL-15 5.4 | 从 19 个指标加到 20 个 |
| CTL-16 5.3 | 前后端分桶键不同 |
| CTL-17 5.3 | 表计冻结叠加一次性解封 |
| CTL-18 5.4 | 机柜无死区封顶切入 512 卡训练 |
| CTL-19 5.4 | 双层默认重启叠加未隔离坏卡空烧 5,913.6 卡时 |
| CTL-20 5.4 | 灰色故障下自动切回反复翻转 |
| CTL-23 5.3 | 日志污染叠加单步限幅缺位引发 60 分钟慢漂移雪崩 |
| CTL-23 5.3 | 区域灰故障拖垮推理网关，零 LLM Simplex 3 秒内静态接管 |

## 第 6 章 · 六种共同放大器，以及把公开事故改成演练题

51 起公开案例里把小扰动放大的是以下六种结构，同一起案例常带两三种。

### 6.1 六种放大器

- **传感器共模失真或口径错位**：读到的量方向反了、被截断，或所有节点同时得出同一个错误结论。见第 3.1、3.2、3.8、3.15、4.1、5.3、5.4、5.15、5.16、5.22 节；对冲：[CTL-02](./02-queueing-for-controllers.md) 第 1、3 条，[CTL-01](./01-feedback-loop-anatomy.md) 第 5 条，[CTL-19](./19-training-job-control.md) 第 4–5 条，[CTL-20](./20-global-traffic-shift-control.md) 第 7 条。
- **没有迟滞和速率上限的执行**：难撤销的动作一分钟内触发，或一次作用到全部对象。见第 3.16、5.1、5.2、5.10、5.11、5.16、5.23 节；对冲：[CTL-04](./04-oscillation-stability.md) 第 12 条、[CTL-08](./08-circuit-breaker-outlier.md) 第 3 条、[CTL-12](./12-reconcile-automation-blast-radius.md) 第 10–11 条、[CTL-18](./18-gpu-power-thermal-throttling.md) 第 11 条、CTL-19 第 11–12 条、CTL-20 第 11 条。
- **全局一次性推送**：配置、数据或开关没有阶段，几秒到几分钟传遍全网。见第 3.3、4.1–4.5、4.11、5.17 节；对冲：[CTL-13](./13-config-push-poison-pill.md) 第 2、8–10 条与 [CTL-16](./16-feature-flags-kill-switch.md) 第 6 条。
- **控制器依赖被它控制的对象**：扩容、删除、监控、心跳与故障对象同路径。见第 3.1、3.4、3.5、3.9、5.3、5.7 节；对冲：[CTL-11](./11-k8s-control-plane-overload.md) 第 12 条、CTL-20 第 2 条、[CTL-06](./06-load-shedding.md) 第 3 条。
- **重试与回源的维持效应**：重试、未隔离重抽和无上限重排把系统锁在坏状态。见第 3.3、3.4、3.5、3.12、3.13、3.14、5.8、5.21、5.23 节；对冲：[CTL-07](./07-retry-budget-deadline.md) 第 1、5、12 条、[CTL-03](./03-metastable-failures.md) 第 2–3、7–9 条与 CTL-19 第 10–12 条。
- **恢复期放量**：重启、回灌和重新认证同时到来。见第 3.12、3.14、4.3、4.11、5.13、5.15、5.17 节；对冲：CTL-03 第 11 条（每档不超过上一档的 2 倍）、CTL-13 第 7 条、CTL-20 第 3–4 条。

![六种放大器反复出现，每种都有对应的清单条目](assets/21-control-runbook-index/fig-08.svg)

全局推送和依赖被控对象常一起出现：推送把故障带到全网，修复又要经过同一条通道。CTL-13 第 5.4 节推断，CrowdStrike 2024 的撤回只对还能联网的主机有效。

### 6.2 把公开事故改成演练题

复盘给出机制和时间线，缺的是本团队的参数。改题分五步，每步落到一条清单条目上：

1. 选一起事故，写出回路四段（传感器、控制器、执行器、保护边界）和坏掉的那一段，例如第 5.16 节坏在传感器翻转。
2. 把坏掉的一段改成可注入的扰动，例如让一个目标的健康检查一半时间失败。
3. 写出可证伪的预期和中止条件，判据取自清单，例如 [CTL-20](./20-global-traffic-shift-control.md) 第 7 条：同一目标 10 分钟内状态变化超过 3 次，按传感器失真处理。
4. 在最小范围注入，按清单处置，记下检测、叫停、恢复三个时延。
5. 把预期与实测的差距落成清单条目或保护边界改动，例如记下 CTL-20 第 12 条的四个数。

第 3 步的预期可以先用 `tools/arith.py` 算。以第 5.16 节为题，取 CTL-20 第 5.4 节的示意参数：检查间隔 10 s，连续 3 次失败切走、3 次成功切回，健康检查一半时间失败。

```bash
python3 tools/arith.py flaps 0.5 3 3 10
python3 tools/arith.py flaps 0.5 3 6 10
```

```text
25.7 state changes per hour
5.14 state changes per hour
```

原配置每小时翻转 25.7 次；切回门槛加到 6 次成功后是 5.14 次，低于 [CTL-22](./22-control-arithmetic.md) 第 9 章第 8 条的每小时 6 次。实测明显高于算出的值，说明检查器还有别的失真，按中止条件先冻结自动切换。

![把公开事故改成演练题：五步一轮，结果回填清单](assets/21-control-runbook-index/fig-09.svg)

## 第 7 章 · Runbook：值班与评审时怎样用这本书的清单

阈值是起点建议；命令里的路径、名字与端口是示例。

- [ ] **1. 告警卡片带上清单链接和第一条命令**：`grep -L 'CTL-' alerts/*.yaml` 列出没带清单链接的控制器告警规则。判据：有输出就补上第 2 章对应的命令和判据。
- [ ] **2. 先对齐 60 分钟变更时间线**：按 [CTL-13](./13-config-push-poison-pill.md) 与 [CTL-16](./16-feature-flags-kill-switch.md) 第 1 条，把告警起点与 60 分钟内的配置、生成器产出和开关变化对齐。判据：告警起点落在某次变更后的检测时延内，先按变更处理。
- [ ] **3. 判断是否进入亚稳态**：对照触发撤销时间与特征指标回落时间。判据：撤销后 10 分钟错误率仍高于基线 5 倍，转 [CTL-03](./03-metastable-failures.md) 第 7–11 条，停止寻找新的触发。
- [ ] **4. 先停仍在动作的执行器**：推送器、清理任务、节点扩缩器先停，例如 `kubectl -n kube-system scale deployment cluster-autoscaler --replicas=0`。判据：动作计数一个控制周期内不再增长；还在涨，说明停的不是真正的执行器。
- [ ] **5. 确认修复路径不经过故障对象**：修复动作是否要经过正在过载的 API、网络或配置通道。判据：要经过，就换成 [CTL-11](./11-k8s-control-plane-overload.md) 第 12 条或 [CTL-20](./20-global-traffic-shift-control.md) 第 2 条事先准备的路径。
- [ ] **6. 恢复期按阶梯放量**：用 CTL-20 第 3 条的 `python3 -c` 命令代入目标侧容量、现有负载和命中率，算第一步能放多少。判据：每档不超过上一档的 2 倍，特征指标回到基线 1.2 倍以内再进下一档。
- [ ] **7. 参数评审过一遍算术**：跑 [CTL-22](./22-control-arithmetic.md) 第 9 章的命令，例如 `python3 tools/arith.py kmax 2` 输出 `K_max = 0.6180`。判据：单步纠正比例超过输出的一半，延长周期、加阻尼或把在途动作计入。
- [ ] **8. 列出作用在同一对象上的控制器**：`kubectl get hpa,vpa,scaledobject -n <ns>`，再用 `kubectl get deploy <name> -o yaml --show-managed-fields` 看字段属主。判据：同一字段有两个以上写入者，按单一属主处理，第 3.6、4.11 节都是这种结构。
- [ ] **9. 熔断开关按对象类型留演练记录**：按 CTL-16 第 6 条，确认要作用的对象类型最近 90 天内被按下过。判据：没有记录，改用范围更窄、走过的方式，按下后 1 分钟内盯住 5xx。
- [ ] **10. 清单命令本地化**：替换团队清单里的占位符后跑 `grep -nE '<(name|ns|pod|id|bmc)>' runbooks/*.md`。判据：0 命中，值班时能直接粘贴。
- [ ] **11. 每季度从第 3–5 章抽一题演练**：按第 6.2 节五步做，记录检测、叫停、恢复三个时延。判据：实测超过清单判据（例如每小时翻转超过 6 次）就开整改项。
- [ ] **12. 新事故按本书的卡片格式归档**：标签、日期、时长、机制、失效环节、对应条目。判据：每起至少落到一条清单条目或保护边界改动，不改的写明理由。

## 延伸阅读

- [CTL-22｜索引｜控制工程算术速查：七组公式、适用条件与复算脚本](./22-control-arithmetic.md)：第 6.2 节与第 7 章用到的 `tools/arith.py` 子命令。
- [CTL-01｜控制论基础｜反馈回路解剖：传感、控制器与执行器，时延、增益、死区与迟滞](./01-feedback-loop-anatomy.md)：标注失效环节时用的回路要素。
- [SRE-27｜索引｜Runbook 清单总表与公开事故案例库](https://zyaochen.github.io/sre-runbook/27-runbook-index/)：方法论一侧的清单与事故库。
- [SRE-16｜韧性｜演练与混沌工程：从 game day 到持续验证](https://zyaochen.github.io/sre-runbook/16-chaos-drills/)：演练题怎样组织成 game day。

## 参考文献

[1] AWS. Summary of the Amazon DynamoDB Service Disruption and Related Impacts in the US-East Region (2015) [https://aws.amazon.com/message/5467D2/](https://aws.amazon.com/message/5467D2/)

[2] Cloudflare. A Byzantine failure in the real world (2020) [https://blog.cloudflare.com/a-byzantine-failure-in-the-real-world/](https://blog.cloudflare.com/a-byzantine-failure-in-the-real-world/)

[3] Cloudflare. Cloudflare outage on December 5, 2025 (2025) [https://blog.cloudflare.com/5-december-2025-outage/](https://blog.cloudflare.com/5-december-2025-outage/)

[4] Google Cloud. Multiple GCP products are experiencing Service issues (2025) [https://status.cloud.google.com/incidents/ow5i3PPK96RduMcb1SsW](https://status.cloud.google.com/incidents/ow5i3PPK96RduMcb1SsW)

[5] CrowdStrike. Falcon Content Update Preliminary Post Incident Report (2024) [https://www.crowdstrike.com/en-us/blog/falcon-content-update-preliminary-post-incident-report/](https://www.crowdstrike.com/en-us/blog/falcon-content-update-preliminary-post-incident-report/)

[6] Meta. More details about the October 4 outage (2021) [https://engineering.fb.com/2021/10/05/networking-traffic/outage-details/](https://engineering.fb.com/2021/10/05/networking-traffic/outage-details/)

[7] Microsoft Azure. Post Incident Review: Azure Front Door, Tracking ID YKYN-BWZ (2025) [https://azure.status.microsoft/en-us/status/history/?trackingId=YKYN-BWZ](https://azure.status.microsoft/en-us/status/history/?trackingId=YKYN-BWZ)

[8] Cloudflare. Cloudflare outage on February 20, 2026 (2026) [https://blog.cloudflare.com/cloudflare-outage-february-20-2026/](https://blog.cloudflare.com/cloudflare-outage-february-20-2026/)

[9] Slack Engineering. Slack's Outage on January 4th 2021 (2021) [https://slack.engineering/slacks-outage-on-january-4th-2021/](https://slack.engineering/slacks-outage-on-january-4th-2021/)

[10] Heroku. Routing Performance Update (2013; current page heading: Updated Network Routing for Improved Performance) [https://www.heroku.com/blog/routing_performance_update/](https://www.heroku.com/blog/routing_performance_update/)

[11] Facebook. More Details on Today's Outage (2010) [https://engineering.fb.com/2010/09/23/uncategorized/more-details-on-today-s-outage/](https://engineering.fb.com/2010/09/23/uncategorized/more-details-on-today-s-outage/)

[12] AWS. Summary of the AWS Service Event in the Northern Virginia (US-EAST-1) Region (2021) [https://aws.amazon.com/message/12721/](https://aws.amazon.com/message/12721/)

[13] Grafana Labs. How a Production Outage Was Caused Using Kubernetes Pod Priorities (2019) [https://grafana.com/blog/2019/07/24/how-a-production-outage-was-caused-using-kubernetes-pod-priorities/](https://grafana.com/blog/2019/07/24/how-a-production-outage-was-caused-using-kubernetes-pod-priorities/)

[14] Uber. Cinnamon Auto-Tuner: Adaptive Concurrency in the Wild (2023) [https://www.uber.com/us/en/blog/cinnamon-auto-tuner-adaptive-concurrency-in-the-wild/](https://www.uber.com/us/en/blog/cinnamon-auto-tuner-adaptive-concurrency-in-the-wild/)

[15] GitLab. Production Issue #20875 / INC-5893 (2025) [https://gitlab.com/gitlab-com/gl-infra/production/-/work_items/20875](https://gitlab.com/gitlab-com/gl-infra/production/-/work_items/20875)

[16] Discord. You've Got (Too Much) Mail: Behind the Scenes of the 3/25/26 Voice Outage (2026) [https://discord.com/blog/behind-the-scenes-of-the-3-25-26-voice-outage](https://discord.com/blog/behind-the-scenes-of-the-3-25-26-voice-outage)

[17] GitHub. Addressing GitHub's recent availability issues (2026) [https://github.blog/news-insights/company-news/addressing-githubs-recent-availability-issues-2/](https://github.blog/news-insights/company-news/addressing-githubs-recent-availability-issues-2/)

[18] GitHub. GitHub availability report: August 2026 (2026) [https://github.blog/news-insights/company-news/github-availability-report-august-2026/](https://github.blog/news-insights/company-news/github-availability-report-august-2026/)

[19] Cloudflare. A deep dive into Cloudflare's September 12, 2025 dashboard and API outage (2025) [https://blog.cloudflare.com/deep-dive-into-cloudflares-sept-12-dashboard-and-api-outage/](https://blog.cloudflare.com/deep-dive-into-cloudflares-sept-12-dashboard-and-api-outage/)

[20] DoorDash. DoorDash's May 12th Outage (2022) [https://careersatdoordash.com/blog/doordashs-may-12th-outage/](https://careersatdoordash.com/blog/doordashs-may-12th-outage/)

[21] Zalando. Thundering Herd of Circuit Breakers (2026) [https://engineering.zalando.com/posts/2026/10/thundering-herd-of-circuit-breakers.html](https://engineering.zalando.com/posts/2026/10/thundering-herd-of-circuit-breakers.html)

[22] HubSpot. HubSpot Incident Report: August 27, 2024 (2024) [https://hubspot.engineering/blog/hubspot-incident-aug27/](https://hubspot.engineering/blog/hubspot-incident-aug27/)

[23] Miro. A Sticky Post Mortem (2026) [https://miro.com/articles/engineering/a-sticky-post-mortem/](https://miro.com/articles/engineering/a-sticky-post-mortem/)

[24] Google Cloud. Google Compute Engine Incident #16007 (2016) [https://status.cloud.google.com/incident/compute/16007](https://status.cloud.google.com/incident/compute/16007)

[25] Cloudflare. Cloudflare outage on November 18, 2025 (2025) [https://blog.cloudflare.com/18-november-2025-outage/](https://blog.cloudflare.com/18-november-2025-outage/)

[26] CrowdStrike. External Technical Root Cause Analysis: Channel File 291 (2024) [https://www.crowdstrike.com/wp-content/uploads/2024/08/Channel-File-291-Incident-Root-Cause-Analysis-08.06.2024.pdf](https://www.crowdstrike.com/wp-content/uploads/2024/08/Channel-File-291-Incident-Root-Cause-Analysis-08.06.2024.pdf)

[27] LaunchDarkly Status. Web application unavailable and flag delivery evaluations have elevated failure rate (2026) [https://status.launchdarkly.com/incidents/chywwz01ptb0](https://status.launchdarkly.com/incidents/chywwz01ptb0)

[28] LaunchDarkly Status. LaunchDarkly is operational but customer action may be required (2026) [https://status.launchdarkly.com/incidents/44vx9yyr4vgw](https://status.launchdarkly.com/incidents/44vx9yyr4vgw)

[29] Stripe. Root cause analysis: significantly elevated error rates on 2019-07-10 (2019) [https://stripe.com/rcas/2019-07-10](https://stripe.com/rcas/2019-07-10)

[30] U.S. SEC. In the Matter of Knight Capital Americas LLC, Release No. 34-70694 (2013) [https://www.sec.gov/files/litigation/admin/2013/34-70694.pdf](https://www.sec.gov/files/litigation/admin/2013/34-70694.pdf)

[31] Chunqiang Tang et al. Holistic Configuration Management at Facebook. SOSP (2015) [https://sigops.org/s/conferences/sosp/2015/current/2015-Monterey/printable/008-tang.pdf](https://sigops.org/s/conferences/sosp/2015/current/2015-Monterey/printable/008-tang.pdf)

[32] GitHub. GitHub Availability Report: August 2025 (2025) [https://github.blog/news-insights/company-news/github-availability-report-august-2025/](https://github.blog/news-insights/company-news/github-availability-report-august-2025/)

[33] Spotify. September 29 Outage Incident Report (2026) [https://engineering.atspotify.com/2026/11/september-29-outage-incident-report-what-we-learnt](https://engineering.atspotify.com/2026/11/september-29-outage-incident-report-what-we-learnt)

[34] GitHub. October 21 post-incident analysis (2018) [https://github.blog/news-insights/company-news/oct21-post-incident-analysis/](https://github.blog/news-insights/company-news/oct21-post-incident-analysis/)

[35] Datadog. 2023-03-08 incident: A deep dive into the platform-level recovery (2023) [https://www.datadoghq.com/blog/engineering/2023-03-08-deep-dive-into-platform-level-recovery/](https://www.datadoghq.com/blog/engineering/2023-03-08-deep-dive-into-platform-level-recovery/)

[36] Google. The Site Reliability Workbook, Chapter 11: Managing Load (2018) [https://sre.google/workbook/managing-load/](https://sre.google/workbook/managing-load/)

[37] Neon. Postmortem: Delayed Start Compute Operations (2025) [https://neon.com/blog/postmortem-delayed-start-compute-operations](https://neon.com/blog/postmortem-delayed-start-compute-operations)

[38] OpenAI. API, ChatGPT & Sora Facing Issues (2024) [https://status.openai.com/incidents/ctrsv3lwd797](https://status.openai.com/incidents/ctrsv3lwd797)

[39] Pinterest. Scaling Kubernetes with Assurance at Pinterest (2021) [https://medium.com/pinterest-engineering/scaling-kubernetes-with-assurance-at-pinterest-a23f821168da](https://medium.com/pinterest-engineering/scaling-kubernetes-with-assurance-at-pinterest-a23f821168da)

[40] Palark. Kubernetes API and flow control (2023) [https://palark.com/blog/kubernetes-api-flow-control-management/](https://palark.com/blog/kubernetes-api-flow-control-management/)

[41] Google. Site Reliability Engineering, Chapter 7: The Evolution of Automation at Google (2016) [https://sre.google/sre-book/automation-at-google/](https://sre.google/sre-book/automation-at-google/)

[42] Google Cloud. Sharing details on a recent incident impacting one of our customers (2024) [https://cloud.google.com/blog/products/infrastructure/details-of-google-cloud-gcve-incident](https://cloud.google.com/blog/products/infrastructure/details-of-google-cloud-gcve-incident)

[43] Qiang Wu et al. Dynamo: Facebook's Data Center-Wide Power Management System. ISCA (2016) [https://research.facebook.com/publications/dynamo-facebooks-data-center-wide-power-management-system/](https://research.facebook.com/publications/dynamo-facebooks-data-center-wide-power-management-system/)

[44] Wikimedia Foundation. T162850: CPU throttling on DELL PowerEdge R320. Phabricator (2017) [https://phabricator.wikimedia.org/T162850](https://phabricator.wikimedia.org/T162850)

[45] AWS. Summary of the Amazon DynamoDB Service Disruption in the Northern Virginia (US-EAST-1) Region (2025) [https://aws.amazon.com/message/101925/](https://aws.amazon.com/message/101925/)

[46] Dell Technologies. PowerEdge: XE8640 with H100 - GPU Performance Issue (KB 000220508) (2025) [https://www.dell.com/support/kbdoc/en-us/000220508/poweredge-xe8640](https://www.dell.com/support/kbdoc/en-us/000220508/poweredge-xe8640)

[47] LUMI Supercomputer Operations. LUMI Service Notice: Increased Queue Times (23 July – 3 August 2025 Heat Wave) (2025) [https://lumi-supercomputer.eu/lumi-service-status/lumi-service-notice-increased-queue-times/](https://lumi-supercomputer.eu/lumi-service-status/lumi-service-notice-increased-queue-times/)

[48] BigScience Workshop (Stas Bekman et al.). BLOOM-176B Training Chronicles (`tr11-176B-ml/chronicles.md`) (2022) [https://raw.githubusercontent.com/bigscience-workshop/bigscience/master/train/tr11-176B-ml/chronicles.md](https://raw.githubusercontent.com/bigscience-workshop/bigscience/master/train/tr11-176B-ml/chronicles.md)

[49] Susan Zhang, Stephen Roller, Naman Goyal, Sam Shleifer, Myle Ott. Update on 175B Training Run: 27% through (`metaseq`) (2021) [https://github.com/facebookresearch/metaseq/blob/main/projects/OPT/chronicles/27_percent_update.md](https://github.com/facebookresearch/metaseq/blob/main/projects/OPT/chronicles/27_percent_update.md)

[50] Susan Zhang, Stephen Roller, Anjali Sridhar, Naman Goyal, Sam Shleifer, Myle Ott. Update on 175B Training Run: 56% through (`metaseq`) (2021) [https://github.com/facebookresearch/metaseq/blob/main/projects/OPT/chronicles/56_percent_update.md](https://github.com/facebookresearch/metaseq/blob/main/projects/OPT/chronicles/56_percent_update.md)

[51] Susan Zhang, Stephen Roller, Naman Goyal, Sam Shleifer. Chronicles of OPT Development: 175B Training Run Completed (`metaseq/final_update.md`) (2022) [https://github.com/facebookresearch/metaseq/blob/main/projects/OPT/chronicles/final_update.md](https://github.com/facebookresearch/metaseq/blob/main/projects/OPT/chronicles/final_update.md)

[52] Apostolos Kokolis, Michael Kuchnik, John Hoffman, et al. Revisiting Reliability in Large-Scale Machine Learning Research Clusters. IEEE HPCA / arXiv:2410.21680 (2025) [https://arxiv.org/abs/2410.21680](https://arxiv.org/abs/2410.21680)

---

上一篇：[CTL-23｜算力与流量保护｜概率型 Agent 接入控制环：Simplex 安全壳、控制障碍函数与零 LLM 确定性接管](./23-probabilistic-agent-simplex-control.md) · [目录](./README.md) · 下一篇：[CTL-22｜索引｜控制工程算术速查：七组公式、适用条件与复算脚本](./22-control-arithmetic.md)
