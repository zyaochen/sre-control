# CTL-19｜算力与流量护栏｜训练作业控制：慢节点检测、Checkpoint 间隔的 Young/Daly 公式与自动重启预算

> 本篇待写。下面是计划覆盖的内容，正文写成后替换本页。

- 大规模同步作业的中断频率，以及作业级平均无故障时间随规模下降的算术。
- 用 Young/Daly 公式求最优 checkpoint 间隔，checkpoint 开销、恢复时间与有效计算时间比例之间的关系。
- 按步时分布找慢节点、自动隔离与替换，以及给自动重启设预算，避免在坏节点上反复重启。

写成之前，相关内容可以先看：[CTL-07](./07-retry-budget-deadline.md) 的重试预算、[CTL-12](./12-reconcile-automation-blast-radius.md) 的自动化爆炸半径。

---

上一篇：[CTL-18｜算力与流量护栏｜GPU 功耗墙与热降频：功率上限、时钟调节与同步训练中的慢节点放大](./18-gpu-power-thermal-throttling.md) · [目录](./README.md) · 下一篇：[CTL-20｜算力与流量护栏｜全局切流作为控制器：切流速率、缓存冷启动、惊群与切回的迟滞](./20-global-traffic-shift-control.md)
