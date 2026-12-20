/* ==========================================================================
   SRE-Control 手绘交互游乐场 · Modules
   8 个模块覆盖 CTL-01/02/03/05/06/07/08 + 演进剧场；引擎见 pg_core.js (window.PG)。
   数值口径均对齐各章 calc/ 模型（重试不动点、利特尔定律、M/M/1、静态并发等），
   文案遵守系列直述约定（数字保留、不堆夸大副词）。
   ========================================================================== */
(function () {
  "use strict";

  const PG = window.PG;
  const { appState, awardBadge } = PG;
  const {
    $, esc, f1, toneVar, mkRng,
    sketchLine, sketchArrow, sketchRect, sketchCircle, sketchZigzag, sketchSpeechBubble,
    svgText, measureApprox, formatTs, wrapSvg,
    renderStatusCard, renderExplainer,
    setCaption, setPlaybackUI, stopPlayback,
  } = PG;

  /* -- 通用小助手：文本换行 -------------------------------------------------- */

  function wrapLines(text, maxChars) {
    const chunks = String(text || "").match(new RegExp(`.{1,${maxChars}}`, "g"));
    return chunks || [String(text || "")];
  }

  function toneCls(kind) { return kind === "bad" ? "red" : kind === "warn" ? "amber" : "green"; }

  /* =========================================================================
     TAB 0: 亚稳态迟滞环（CTL-03）——重试放大把崩溃点和恢复点撕成两个负载
     模型：calc/03.py 固定点 p_timeout = exp(-(mu-x)*tau)，attempts = Σp^k（可加预算）
     ========================================================================= */

  const META = { MU: 1000, TAU: 0.05 };

  function metaPTimeout(x, mu, tau) {
    if (x >= mu) return 1.0;
    return Math.exp(-(mu - x) * tau);
  }
  function metaAttempts(p, retries, budget) {
    let s = 0;
    for (let k = 0; k <= retries; k++) s += Math.pow(p, k);
    if (budget != null) s = Math.min(s, 1 + budget);
    return s;
  }
  function metaHealthy(lam, retries, budget, mu, tau) {
    let x = lam;
    for (let i = 0; i < 20000; i++) {
      if (x >= mu) return null;
      const nx = lam * metaAttempts(metaPTimeout(x, mu, tau), retries, budget);
      if (Math.abs(nx - x) < 1e-9) return x;
      x = nx;
    }
    return null;
  }
  function metaCollapse(retries, budget, mu, tau) {
    let lam = 1, last = null;
    while (lam < mu * 1.5) {
      if (metaHealthy(lam, retries, budget, mu, tau) == null) return last;
      last = lam;
      lam += 0.5;
    }
    return last;
  }
  function metaRecover(retries, mu) {
    // 失败分支自我维持的临界：x > mu 时 p=1，attempts = retries+1，lam*(retries+1) > mu
    return mu / (retries + 1);
  }

  const tabMeta = {
    lam: 280, retries: 3, budgetOn: false, mode: "curve", // curve | live
    liveX: 280, history: [],
    mu() { return META.MU; },
    tau() { return META.TAU; },
    budget() { return this.budgetOn ? 0.1 : null; },
    collapse() { return metaCollapse(this.retries, this.budget(), this.mu(), this.tau()); },
    recover() { return metaRecover(this.retries, this.mu()); },
    healthyAt(lam) { return metaHealthy(lam, this.retries, this.budget(), this.mu(), this.tau()); },

    render() {
      const W = 780, H = 470;
      const mu = this.mu(), lam = this.lam, retries = this.retries, budget = this.budget();
      const col = this.collapse() || 1, rec = this.recover();
      let svg = "";

      // axes
      const x0 = 74, x1 = W - 40, y0 = 92, y1 = H - 128;
      const toX = (l) => x0 + (l / (mu * 1.35)) * (x1 - x0);
      svg += sketchLine(x0, y1, x1, y1, { seed: "m-ax", stroke: "var(--ink)", width: 2, single: true });
      svg += sketchArrow(x1 - 24, y1, x1, y1, { seed: "m-ax-a", stroke: "var(--ink)", width: 2, single: true });
      svg += svgText(x1, y1 + 22, "外部负载 λ (req/s) →", { anchor: "end", size: 11, mono: true, fill: "var(--ink-muted)" });
      svg += sketchLine(x0, y1, x0, y0, { seed: "m-ay", stroke: "var(--ink)", width: 2, single: true });
      svg += sketchArrow(x0, y0 + 16, x0, y0, { seed: "m-ay-a", stroke: "var(--ink)", width: 2, single: true });
      svg += svgText(x0 - 6, y0 - 4, "实际到达 x", { anchor: "middle", size: 11, mono: true, fill: "var(--ink-muted)" });

      // capacity line
      svg += sketchLine(x0, y1 - (1.0) * (y1 - y0), x1, y1 - (1.0) * (y1 - y0), { seed: "m-mu", stroke: "var(--red-stroke)", width: 1.6, dashed: "7 5" });
      svg += svgText(x1 - 6, y1 - (y1 - y0) - 8, `容量 μ=${mu}`, { anchor: "end", size: 10.5, mono: true, fill: "var(--red-stroke)" });

      // goodput curve: x*(1-p) 归一化到 [0,1]，到崩溃点陡降；恢复点以下才能自回
      // 真正的迟滞环是「两条分支」：绿色健康分支（λ ≤ 崩溃点）+ 红色失败分支（λ ≥ 恢复点）
      // 实现要点：只画「连续同 frac 符号」的区段；跨过崩溃/恢复区时重新开始，避免错位斜线
      const yOf = (frac) => y1 - frac * (y1 - y0);
      function drawBranch(fromL, toL, isHealthy) {
        const stroke = isHealthy ? "var(--green-stroke)" : "var(--red-stroke)";
        const step = 8;
        let prev = null;
        for (let l = fromL; l <= toL + 0.001; l += step) {
          let frac, ok;
          if (isHealthy) {
            const x = metaHealthy(l, retries, budget, mu, META.TAU);
            ok = x != null;
            frac = ok ? (x * (1 - metaPTimeout(x, mu, META.TAU))) / mu : 0;
          } else {
            // 失败分支只存在于 λ ≥ 恢复点
            frac = 0;
            ok = l >= rec - 1e-9;
          }
          const px = toX(l);
          const py = yOf(Math.max(0, Math.min(1.15, frac)));
          if (ok && prev) {
            svg += sketchLine(prev[0], prev[1], px, py, { seed: `m-b-${isHealthy ? "h" : "f"}-${Math.round(l)}`, stroke, width: isHealthy ? 3 : 2.4, single: true });
          } else if (ok && !prev) {
            svg += sketchCircle(px, py, 3.4, { seed: `m-b-${isHealthy ? "h" : "f"}-s-${Math.round(l)}`, fill: "var(--paper-card)", stroke, width: 2.4 });
          }
          prev = ok ? [px, py] : null;
        }
      }
      // 健康分支：λ 0 → 崩溃点
      drawBranch(0, Math.min(col, mu * 1.33), true);
      // 失败分支：λ 恢复点 → 图上界
      drawBranch(Math.max(rec, 0), mu * 1.33, false);

      // collapse & recover markers（垂直参考线，不用 sketchZigzag —— 后者对垂直线的偏移会远超点位本身）
      svg += sketchLine(toX(col), y1, toX(col), y0 + 18, { seed: "m-col-line", stroke: "var(--red-stroke)", width: 2, dashed: "5 4", single: true });
      svg += sketchCircle(toX(col), y1, 5, { seed: "m-col-dot", fill: "var(--red-fill)", stroke: "var(--red-stroke)", width: 2 });
      svg += svgText(toX(col), y0 + 10, `崩溃点 ≈${Math.round(col)}`, { size: 10.5, mono: true, weight: 700, fill: "var(--red-stroke)" });
      svg += sketchLine(toX(rec), y1, toX(rec), y0 + 58, { seed: "m-rec-line", stroke: "var(--blue-stroke)", width: 2, dashed: "5 4", single: true });
      svg += sketchCircle(toX(rec), y1, 5, { seed: "m-rec-dot", fill: "var(--blue-fill)", stroke: "var(--blue-stroke)", width: 2 });
      svg += svgText(toX(rec), y0 + 50, `恢复点 ≈${Math.round(rec)}`, { size: 10.5, mono: true, weight: 700, fill: "var(--blue-stroke)" });

      // hysteresis band
      if (col > rec) {
        svg += sketchRect(toX(rec), y0 + 64, toX(col) - toX(rec), y1 - y0 - 64, { seed: "m-band", fill: "var(--amber-fill)", stroke: "var(--amber-stroke)", width: 1.6, dashed: "5 4" });
        svg += svgText((toX(rec) + toX(col)) / 2, y0 + 84, `迟滞带：λ 回落到此区间仍不自愈`, { size: 10.5, weight: 700, fill: "var(--amber-text)" });
      } else {
        svg += svgText((toX(rec) + toX(col)) / 2, y0 + 84, "重试预算把崩溃/恢复点压到同一负载", { size: 10.5, weight: 700, fill: "var(--green-text)" });
      }

      // current λ marker
      const curX = metaHealthy(lam, retries, budget, mu, this.tau());
      const curGood = curX == null ? 0 : (curX * (1 - metaPTimeout(curX, mu, this.tau()))) / mu;
      svg += sketchCircle(toX(lam), yOf(Math.max(0, Math.min(1.1, curGood))), 12, {
        seed: "m-cur", fill: curX == null ? "var(--red-fill)" : "var(--green-fill)", stroke: curX == null ? "var(--red-stroke)" : "var(--green-stroke)", width: 2.4, shadow: true,
      });
      svg += svgText(toX(lam), yOf(Math.max(0, Math.min(1.1, curGood))) + 3.5, "λ", { size: 12, weight: 800, fill: curX == null ? "var(--red-text)" : "var(--green-text)" });

      $("stage-host").innerHTML = wrapSvg(W, H, svg);
      const stateTxt =
        curX == null
          ? `λ=${lam} 已越过崩溃点（≈${Math.round(col)}）：好吞吐归零。要把 λ 砍到恢复点 ≈${Math.round(rec)} 以下（-${Math.round((1 - rec / lam) * 100)}%）才会恢复——不是回到崩溃点就行。`
          : curGood > 0.7
            ? `λ=${lam} 时好吞吐 ${(curGood * 100).toFixed(0)}%（健康分支）。把 λ 推过 ≈${Math.round(col)} 再降下来，对比「回到同 λ」与「砍到恢复点以下」两种结局。`
            : `λ=${lam} 靠近崩溃沿（≈${Math.round(col)}），重试把 x 放大到 ${curX ? Math.round(curX) : "∞"}，好吞吐只剩 ${(curGood * 100).toFixed(0)}%。`;
      setCaption(stateTxt, curX == null);
      setPlaybackUI(0, 0, false);
      $("stage-title").textContent = "亚稳态迟滞环：崩溃点和恢复点是两个负载";
      $("stage-subtitle").textContent = "拖动 λ 与重试次数，看重试放大如何把『还能扛』和『能自愈』撕成两个数";
      $("stage-header-extra").innerHTML = `<span class="stamp-badge" style="color:${budget == null ? "var(--red-stroke)" : "var(--green-stroke)"}">${budget == null ? "无重试预算" : "10% 重试预算"}</span>`;

      $("invariant-panel").innerHTML = renderStatusCard(
        curX == null ? "violated" : "ok",
        "稳态分支",
        curX == null ? "故障分支锁死" : "健康分支可达",
        [
          { label: "外部负载 λ", val: `${lam} req/s`, cls: "blue" },
          { label: "崩溃点", val: `≈${Math.round(col)} req/s`, cls: "red" },
          { label: "恢复点", val: `≈${Math.round(rec)} req/s`, cls: "amber" },
          { label: "重试次数", val: `${retries} 次${budget == null ? "" : " + 10% 预算"}`, cls: retries >= 3 && budget == null ? "red" : "green" },
        ]
      );

      $("controls-panel").innerHTML = `
        <div class="panel-heading"><span>负载与重试</span></div>
        <div class="ctrl-group"><div class="ctrl-label"><span>外部负载 λ = <strong>${lam}</strong> req/s</span></div>
          <input class="ctrl-slider" type="range" min="50" max="${Math.round(col * 1.15)}" step="10" value="${lam}" data-m="lam" /></div>
        <div class="ctrl-group"><div class="ctrl-label"><span>重试次数 = <strong>${retries}</strong>（崩溃点几乎不动，恢复点 = μ/(次数+1)）</span></div>
          <input class="ctrl-slider" type="range" min="0" max="5" step="1" value="${retries}" data-m="retries" /></div>
        <div class="ctrl-group">
          <label class="check-row"><input type="checkbox" data-m="budget" ${this.budgetOn ? "checked" : ""} /> 10% 重试预算（按 Google SRE 口径把放大上限压到 1.1 倍）</label>
        </div>
        <div class="ctrl-group"><div class="ctrl-label"><span>用一个动作看亚稳态</span></div>
          <div class="btn-row">
            <button class="action-btn" data-m-act="push" type="button">把 λ 推到崩溃点上方再降回</button>
            <button class="action-btn" data-m-act="shed" type="button">砍到恢复点以下（正确止血）</button>
          </div>
        </div>
      `;

      $("explainer-panel").innerHTML = renderExplainer(
        "为什么流量回到平时水平，系统还起不来？",
        `<p>重试等维持效应把「客户端想发多少」放大成「服务端实际收多少」：λ 越大超时越多，超时越多重试越多，x 超过 μ 之后队列只增不减、好吞吐归零——即使 λ 撤回原值，这个自维持分支还在。</p>
         <ul>
           <li><strong>崩溃点 vs 恢复点</strong>：崩溃点是「模型还能给出健康定点的最大 λ」；恢复点是「失败分支刚好维持不住」的 λ（无预算时 ≈ μ/(r+1)）。把 λ 只降回崩溃点以下不够，必须砍到恢复点以下，迟滞环才会合上。</li>
           <li><strong>重试预算的杠杆</strong>：增加重试次数，崩溃点几乎不动（903.7 vs 903.3），恢复点却从 μ/2 掉到 μ/4。叠加 10% 预算后放大上限 ≈1.1 倍，恢复点回到崩溃点附近，迟滞环基本消失。</li>
           <li><strong>降载深度按当前容量算</strong>：此刻还活着的实例决定真正的 μ，砍负载要对着「当前 μ ÷ 放大系数」，不是健康时那个数。队列上限别超过「处理速率 × 客户端超时」。</li>
         </ul>`,
        "../03-metastable-failures/",
        "CTL-03 亚稳态故障：触发与维持效应"
      );

      $("controls-panel").querySelectorAll("[data-m]").forEach((el) => {
        el.oninput = el.onchange = () => {
          const k = el.dataset.m;
          if (k === "lam") this.lam = Number(el.value);
          else if (k === "retries") this.retries = Number(el.value);
          else if (k === "budget") this.budgetOn = el.checked;
          this.render();
          if (this.healthyAt(this.lam) == null) awardBadge("meta_lock");
        };
      });
      $("controls-panel").querySelectorAll("[data-m-act]").forEach((b) => {
        b.onclick = () => {
          if (b.dataset.mAct === "push") {
            const col = this.collapse() || this.mu();
            this.lam = Math.round(col * 1.08);
          } else {
            this.lam = Math.max(50, Math.round(this.recover() * 0.9));
          }
          this.render();
          if (this.healthyAt(this.lam) == null) awardBadge("meta_lock");
          else if (this.lam < this.collapse() && this.lam > this.recover()) awardBadge("meta_hyst");
        };
      });
      if (this.healthyAt(this.lam) == null) awardBadge("meta_lock");
    },
    next() {}, prev() {}, seek() {},
    reset() { stopPlayback(); this.lam = 280; this.retries = 3; this.budgetOn = false; this.render(); },
  };

  /* =========================================================================
     TAB 1: 利特尔定律与利用率拐点（CTL-02）
     ========================================================================= */

  const tabQueue = {
    s: 20,      // service time ms
    rhoPct: 70, // utilization %
    fanout: 1,
    render() {
      const W = 780, H = 440;
      const s = this.s / 1000; // s
      const mu = 1 / s;
      const rho = this.rhoPct / 100;
      const lam = rho * mu;
      const L = rho / (1 - rho); // in-flight (M/M/1)
      const Ws = s / (1 - rho); // sojourn s
      const p50 = -Math.log(0.5) * Ws;
      const p99 = -Math.log(0.01) * Ws * this.fanout;
      let svg = "";

      // sojourn vs rho curve
      const x0 = 70, x1 = W - 46, yTop = 60, yBot = 250;
      svg += sketchLine(x0, yBot, x1, yBot, { seed: "q-ax", stroke: "var(--ink)", width: 2, single: true });
      svg += svgText(x1, yBot + 20, "利用率 ρ →", { anchor: "end", size: 11, mono: true, fill: "var(--ink-muted)" });
      [0, 0.5, 0.7, 0.8, 0.85, 0.9, 0.95, 0.99].forEach((r) => {
        const x = x0 + r / 1.0 * (x1 - x0);
        svg += svgText(x, yBot + 16, `${Math.round(r * 100)}%`, { size: 9.5, mono: true, fill: "var(--ink-muted)" });
      });
      let prev = null;
      for (let r = 0.05; r <= 0.99; r += 0.01) {
        const soj = (s / (1 - r)) * 1000;
        const y = yBot - Math.min(1, soj / (s * 1000 * 30)) * (yBot - yTop);
        const x = x0 + r / 1.0 * (x1 - x0);
        if (prev) svg += sketchLine(prev[0], prev[1], x, y, { seed: `q-c-${r.toFixed(2)}`, stroke: r < 0.7 ? "var(--green-stroke)" : r < 0.9 ? "var(--amber-stroke)" : "var(--red-stroke)", width: 3, single: true });
        prev = [x, y];
      }
      // knee（垂直参考线，不用 sketchZigzag —— 后者对垂直线的偏移会远超点位本身）
      const kneeX = x0 + 0.7 * (x1 - x0);
      svg += sketchLine(kneeX, yBot, kneeX, yTop + 30, { seed: "q-knee", stroke: "var(--amber-stroke)", width: 2, dashed: "5 4", single: true });
      svg += sketchCircle(kneeX, yBot, 5, { seed: "q-knee-dot", fill: "var(--amber-fill)", stroke: "var(--amber-stroke)", width: 2 });
      svg += svgText(kneeX, yTop + 20, "拐点 ≈70%：增益 dW/dρ 从这里开始爆炸", { size: 10.5, weight: 700, fill: "var(--amber-text)" });
      // current point
      const curSoj = s / (1 - rho) * 1000;
      const curX = x0 + rho * (x1 - x0);
      const curY = yBot - Math.min(1, curSoj / (s * 1000 * 30)) * (yBot - yTop);
      svg += sketchCircle(curX, curY, 11, { seed: "q-cur", fill: rho < .7 ? "var(--green-fill)" : rho < .9 ? "var(--amber-fill)" : "var(--red-fill)", stroke: "var(--ink)", width: 2.2, shadow: true });
      svg += svgText(curX, curY + 3.5, `${Math.round(rho * 100)}%`, { size: 10, weight: 800, fill: "var(--ink)" });

      // latency ladder card
      svg += sketchRect(70, 280, W - 140, 118, { seed: "q-card", fill: rho < .7 ? "var(--green-fill)" : rho < .9 ? "var(--amber-fill)" : "var(--red-fill)", stroke: "var(--ink)", width: 2, shadow: true });
      svg += svgText(96, 308, `服务时间 s=${this.s}ms  ·  λ=${Math.round(lam)} req/s  ·  在途 L=λW=${L.toFixed(1)}`, { anchor: "start", size: 12, mono: true, weight: 700, fill: "var(--ink)" });
      svg += svgText(96, 336, `平均时延 W=${(Ws * 1000).toFixed(0)}ms  ·  P50=${(p50 * 1000).toFixed(0)}ms  ·  P99=${(p99 * 1000).toFixed(0)}ms${this.fanout > 1 ? `（扇出 ×${this.fanout}）` : ""}`, { anchor: "start", size: 12, mono: true, weight: 700, fill: "var(--ink)" });
      svg += svgText(96, 364, rho < .7 ? "离拐点还很远：用利用率做告警太晚，盯在途数 L 和排队时延" : rho < .9 ? "过了拐点：增益翻倍，同样 +10% 流量带来的时延增加比 50% 时大数倍" : "接近 1：时延发散，任何小抖动都被放大成雪崩", { anchor: "start", size: 11, weight: 700, fill: rho < .7 ? "var(--green-text)" : rho < .9 ? "var(--amber-text)" : "var(--red-text)" });

      $("stage-host").innerHTML = wrapSvg(W, H, svg);
      setCaption(
        `服务时间 ${this.s}ms 在 ρ=${Math.round(rho * 100)}% 时，平均时延 ${(Ws * 1000).toFixed(0)}ms；同样的 s 在 ρ=95% 会到 ${(s / 0.05 * 1000).toFixed(0)}ms。在途请求数 L=${L.toFixed(1)} 是过载最早冒头的地方。`,
        rho >= 0.9
      );
      setPlaybackUI(0, 0, false);
      $("stage-title").textContent = "利特尔定律与利用率拐点：过载信号先看在途数";
      $("stage-subtitle").textContent = "拖利用率 ρ，看 M/M/1 时延如何过拐点后加速发散，以及 P99 如何先于平均值告警";
      $("stage-header-extra").innerHTML = `<span class="stamp-badge" style="color:${rho < .7 ? "var(--green-stroke)" : rho < .9 ? "var(--amber-stroke)" : "var(--red-stroke)"}">ρ=${Math.round(rho * 100)}%</span>`;

      $("invariant-panel").innerHTML = renderStatusCard(
        rho < .7 ? "ok" : rho < .9 ? "warn" : "violated",
        "排队论约束",
        rho < .7 ? "拐点前" : rho < .9 ? "拐点后" : "发散区",
        [
          { label: "服务时间 s", val: `${this.s} ms`, cls: "blue" },
          { label: "利用率 ρ", val: `${Math.round(rho * 100)}%（λ=${Math.round(lam)}）`, cls: toneCls(rho < .7 ? "ok" : rho < .9 ? "warn" : "bad") },
          { label: "在途数 L", val: L.toFixed(1), cls: "amber" },
          { label: "P99 时延", val: `${(p99 * 1000).toFixed(0)} ms`, cls: p99 * 1000 > 10 * this.s ? "red" : "green" },
        ]
      );

      $("controls-panel").innerHTML = `
        <div class="panel-heading"><span>工作点</span></div>
        <div class="ctrl-group"><div class="ctrl-label"><span>服务时间 s = <strong>${this.s}</strong> ms</span></div>
          <input class="ctrl-slider" type="range" min="5" max="100" step="5" value="${this.s}" data-q="s" /></div>
        <div class="ctrl-group"><div class="ctrl-label"><span>利用率 ρ = <strong>${Math.round(rho * 100)}%</strong></span></div>
          <input class="ctrl-slider" type="range" min="10" max="98" step="1" value="${this.rhoPct}" data-q="rho" /></div>
        <div class="ctrl-group"><div class="ctrl-label"><span>扇出（一次页面调用打几个下游） = <strong>${this.fanout}</strong></span></div>
          <input class="ctrl-slider" type="range" min="1" max="10" step="1" value="${this.fanout}" data-q="fanout" /></div>
      `;

      $("explainer-panel").innerHTML = renderExplainer(
        "控制器为什么不能用「利用率」当触发线？",
        `<p>M/M/1 里 W=s/(1−ρ)：ρ=50% 时 W=2s，ρ=80% 时 5s，ρ=95% 时 20s。增益 dW/dρ 随工作点差近百倍，所以「80% CPU」对高负载服务和平稳服务完全不是一个意思。</p>
         <ul>
           <li><strong>更早的信号</strong>：利特尔定律 L=λW，在途请求数与排队时延先于平均时延和利用率拐弯，扩缩容和告警要用它们。</li>
           <li><strong>尾延迟放大两次</strong>：分位数先把 s 放大（P99≈4.6 倍 W），扇出再乘一次 —— 一次页面调用打 N 个下游，P99 由最慢的那个决定。</li>
           <li><strong>滞后信号</strong>：控制器拿到的是几十秒前、带误差的利用率；真正的欠供早就在 L 和 P99 里露头了。</li>
         </ul>`,
        "../02-queueing-for-controllers/",
        "CTL-02 排队论给控制器的约束"
      );

      $("controls-panel").querySelectorAll("[data-q]").forEach((el) => {
        el.oninput = () => {
          const k = el.dataset.q;
          this[k === "rho" ? "rhoPct" : k] = Number(el.value);
          this.render();
        };
      });
    },
    next() {}, prev() {}, seek() {},
    reset() { stopPlayback(); this.s = 20; this.rhoPct = 70; this.fanout = 1; this.render(); },
  };

  /* =========================================================================
     TAB 2: 反馈回路：阻尼与振荡（CTL-01/04）
     ========================================================================= */

  const tabLoop = {
    delay: 4,      // measurement delay (steps)
    gain: 0.7,     // correction aggressiveness 0-1.5
    target: 100,
    series: [],
    noiseSeed: 7,
    render() {
      const W = 780, H = 440;
      const steps = 60;
      // simulate: value -> actuator -> system -> measure(delay) -> controller
      let v = 20; // start far from target
      const buf = [];
      const hist = [v];
      const rng = mkRng(this.noiseSeed);
      for (let t = 0; t < steps; t++) {
        const delayed = t >= this.delay ? hist[t - this.delay] : 20;
        const err = this.target - delayed;
        let u = this.gain * err;
        u = Math.max(-30, Math.min(30, u));
        v = v + u * 0.35 + (rng() - 0.5) * 2.2;
        hist.push(v);
      }
      const ys = hist.slice(0, steps + 1);
      const maxV = Math.max(...ys, this.target * 1.4);
      const minV = Math.min(...ys, 0);
      const peak = Math.max(...ys.map((x) => Math.abs(x - this.target)));
      const settledTail = ys.slice(-15);
      const oscill = Math.max(...settledTail) - Math.min(...settledTail);
      const stable = oscill < 6;

      let svg = "";
      const x0 = 60, x1 = W - 40, yTop = 60, yBot = 300;
      const toY = (vv) => yBot - ((vv - minV) / (maxV - minV + 1e-9)) * (yBot - yTop);
      const toX = (t) => x0 + (t / steps) * (x1 - x0);
      svg += sketchLine(x0, yBot, x1, yBot, { seed: "l-ax", stroke: "var(--ink)", width: 2, single: true });
      svg += svgText(x1, yBot + 18, "控制周期 t →", { anchor: "end", size: 11, mono: true, fill: "var(--ink-muted)" });
      svg += sketchLine(x0, toY(this.target), x1, toY(this.target), { seed: "l-tg", stroke: "var(--green-stroke)", width: 2, dashed: "7 5" });
      svg += svgText(x0 - 8, toY(this.target) + 4, `目标 ${this.target}`, { anchor: "end", size: 10, mono: true, fill: "var(--green-stroke)" });

      let prev = null;
      ys.forEach((vv, t) => {
        const px = toX(t), py = toY(vv);
        if (prev) svg += sketchLine(prev[0], prev[1], px, py, { seed: `l-s-${t}`, stroke: stable ? "var(--green-stroke)" : "var(--red-stroke)", width: 2.6, single: true });
        prev = [px, py];
      });

      svg += sketchRect(70, 330, W - 140, 84, { seed: "l-card", fill: stable ? "var(--green-fill)" : "var(--red-fill)", stroke: "var(--ink)", width: 2, shadow: true });
      svg += svgText(94, 358, stable ? `晚期振荡 ±${oscill.toFixed(1)}：在测量延迟 ${this.delay} 拍、增益 ${this.gain} 下系统收敛` : `晚期振荡 ±${oscill.toFixed(1)}：延迟×增益过大，修正在追着过时误差振荡`, { anchor: "start", size: 12, mono: true, weight: 700, fill: "var(--ink)" });
      svg += svgText(94, 386, stable ? "加延迟或加增益试试：反馈环的稳定性由「信号延迟 × 修正力度」共同决定" : "降增益或降延迟就稳了：振荡不是 bug，是环路的固有动力学", { anchor: "start", size: 11, fill: stable ? "var(--green-text)" : "var(--red-text)" });

      $("stage-host").innerHTML = wrapSvg(W, H, svg);
      setCaption(
        stable
          ? `目标 ${this.target}，测量延迟 ${this.delay} 拍、增益 ${this.gain}，系统最终稳在目标附近（晚期振荡 ±${oscill.toFixed(1)}）。把延迟加大或增益调高，看修正如何开始追着过时误差振荡。`
          : `延迟 ${this.delay} 拍、增益 ${this.gain} 让控制器用 ${this.delay} 拍前的误差做修正，修正过头→反向误差→再修正，晚期振荡 ±${oscill.toFixed(1)}。这是环路的动力学，不是实现 bug。`,
        !stable
      );
      setPlaybackUI(0, 0, false);
      $("stage-title").textContent = "反馈回路：信号延迟 × 修正力度决定收敛还是振荡";
      $("stage-subtitle").textContent = "调延迟与增益，看同一个控制器在「滞后信号」下从稳定退化成持续振荡";
      $("stage-header-extra").innerHTML = `<span class="stamp-badge" style="color:${stable ? "var(--green-stroke)" : "var(--red-stroke)"}">${stable ? "收敛" : "振荡"}</span>`;

      $("invariant-panel").innerHTML = renderStatusCard(
        stable ? "ok" : "violated",
        "环路稳定性",
        stable ? "晚期振荡 < 阈值" : "持续振荡",
        [
          { label: "测量延迟", val: `${this.delay} 拍`, cls: "blue" },
          { label: "增益", val: `${this.gain}`, cls: "amber" },
          { label: "晚期峰峰", val: `±${oscill.toFixed(1)}`, cls: stable ? "green" : "red" },
          { label: "目标", val: String(this.target), cls: "" },
        ]
      );

      $("controls-panel").innerHTML = `
        <div class="panel-heading"><span>环路参数</span></div>
        <div class="ctrl-group"><div class="ctrl-label"><span>测量延迟 = <strong>${this.delay}</strong> 拍（监控/上报常见 10–60s）</span></div>
          <input class="ctrl-slider" type="range" min="0" max="12" step="1" value="${this.delay}" data-l="delay" /></div>
        <div class="ctrl-group"><div class="ctrl-label"><span>控制器增益 = <strong>${this.gain}</strong>（1 = 一拍把误差修完）</span></div>
          <input class="ctrl-slider" type="range" min="0.1" max="1.6" step="0.05" value="${this.gain}" data-l="gain" /></div>
        <div class="ctrl-group"><div class="ctrl-label"><span>目标值 = <strong>${this.target}</strong></span></div>
          <input class="ctrl-slider" type="range" min="60" max="150" step="10" value="${this.target}" data-l="target" /></div>
      `;

      $("explainer-panel").innerHTML = renderExplainer(
        "为什么加了自动化，系统反而开始周期性抖动？",
        `<p>控制器做修正用的是「测量时刻」的误差，但系统状态已经往前走了。延迟越大，看到的离现实越远；增益越大，每拍修正越猛。两者相乘超过临界，修正永远追着「过去的误差」跑，形成自持振荡。</p>
         <ul>
           <li><strong>HPA/Autoscaler 的坑</strong>：指标 pipeline 数十秒滞后 + 每次大步扩缩，副本数呈锯齿——加冷却窗口本质是压低有效增益。</li>
           <li><strong>整定直觉</strong>：延迟是约束，增益是旋钮；先把信号延迟压小，再谈把增益调大。</li>
           <li><strong>判稳</strong>：看修正后至少在「信噪比允许的时间窗」内是否把峰峰值压下去，而不是看单点是否回到目标。</li>
         </ul>`,
        "../01-feedback-loop-anatomy/",
        "CTL-01 反馈回路解剖"
      );

      $("controls-panel").querySelectorAll("[data-l]").forEach((el) => {
        el.oninput = () => {
          this[el.dataset.l] = el.dataset.l === "gain" ? Number(el.value) : Number(el.value);
          if (el.dataset.l === "delay" || el.dataset.l === "target") this[el.dataset.l] = Number(el.value);
          this.render();
        };
      });
      if (!stable) awardBadge("loop_osc");
    },
    next() {}, prev() {}, seek() {},
    reset() { stopPlayback(); this.delay = 4; this.gain = 0.7; this.target = 100; this.render(); },
  };

  /* =========================================================================
     TAB 3: 自适应并发限制（CTL-05）
     ========================================================================= */

  const tabAcl = {
    loadMul: 1.6,   // offered load / true capacity
    mode: "acl",    // static | acl
    render() {
      const W = 780, H = 440;
      const cores = 32, sNormal = 0.02, sHeavy = 0.04, rpsLimit = 1200;
      const capNormal = cores / sNormal, capHeavy = cores / sHeavy;
      const offered = rpsLimit * this.loadMul;
      const concLimit = 40;
      let svg = "";

      // static model: if heavy phase shares creep in with load, throughput collapses
      const heavyFrac = Math.min(0.9, (this.loadMul - 1) * 0.75);
      const effSvc = sNormal * (1 - heavyFrac) + sHeavy * heavyFrac;
      const capStatic = cores / effSvc;
      const goodStatic = Math.min(offered, capStatic);
      const dropStatic = offered - goodStatic;
      // ACL model: cap concurrency -> queue excess instead of melting CPU
      const capAcl = cores / sNormal;
      const admitAcl = Math.min(offered, capAcl);
      const queued = Math.max(0, offered - admitAcl);

      // bars
      const bars = [
        { name: "无并发上限", good: goodStatic, extra: dropStatic, maxX: offered, tone: "red", label: "CPU 榨干" },
        { name: "自适应并发", good: admitAcl, extra: queued, maxX: offered, tone: "green", label: "超载进队列" },
      ];
      const bx = 200, bw = 430;
      const scale = bw / offered;
      svg += svgText(90, 66, "λ（offered）", { size: 11, mono: true, fill: "var(--ink-muted)" });
      svg += sketchLine(bx, 78, bx + bw, 78, { seed: "a-ax", stroke: "var(--ink)", width: 2, single: true });
      [capNormal, offered].forEach((v, i) => {
        svg += sketchLine(bx + v * scale, 74, bx + v * scale, 82, { seed: `a-tk-${i}`, stroke: "var(--ink)", width: 2, single: true });
      });
      svg += svgText(bx + capNormal * scale, 60, `健康容量 ${Math.round(capNormal)}`, { size: 10, mono: true, fill: "var(--green-stroke)" });
      svg += svgText(bx + offered * scale, 60, `offered ${Math.round(offered)}`, { size: 10, mono: true, fill: "var(--red-stroke)", anchor: "end" });

      bars.forEach((b, i) => {
        const y = 120 + i * 110;
        svg += svgText(bx - 16, y + 22, b.name, { anchor: "end", size: 12, weight: 700, fill: "var(--ink)" });
        const wGood = b.good * scale;
        const wExtra = b.extra * scale;
        svg += sketchRect(bx, y, wGood, 34, { seed: `a-g-${i}`, fill: b.tone === "green" ? "var(--green-fill)" : "var(--red-fill)", stroke: "var(--ink)", width: 2 });
        if (wExtra > 2) {
          svg += sketchRect(bx + wGood, y, wExtra, 34, { seed: `a-e-${i}`, fill: b.tone === "green" ? "var(--amber-fill)" : "var(--red-fill)", stroke: b.tone === "green" ? "var(--amber-stroke)" : "var(--red-stroke)", width: 1.8, dashed: "4 3" });
        }
        svg += svgText(bx + wGood / 2, y + 22, `好吞吐 ${Math.round(b.good)}`, { size: 11, weight: 800, fill: "var(--ink)" });
        if (wExtra > 2) svg += svgText(bx + wGood + wExtra / 2, y + 22, b.tone === "green" ? `排队 ${Math.round(b.extra)}` : `超时 ${Math.round(b.extra)}`, { size: 10.5, weight: 700, fill: b.tone === "green" ? "var(--amber-text)" : "var(--red-text)" });
        svg += svgText(bx + wGood + wExtra + 10, y + 22, b.label, { anchor: "start", size: 10.5, mono: true, fill: "var(--ink-muted)" });
      });

      svg += sketchRect(70, 340, W - 140, 78, { seed: "a-card", fill: "var(--blue-fill)", stroke: "var(--blue-stroke)", width: 2, shadow: true });
      svg += svgText(94, 366, `offered=${Math.round(offered)} req/s（健康容量 ${Math.round(capNormal)} 的 ${(offered / capNormal * 100).toFixed(0)}%）`, { anchor: "start", size: 12, mono: true, weight: 700, fill: "var(--blue-text)" });
      svg += svgText(94, 392, this.mode === "acl" ? "并发上限把『做不完』挡在队列/快速失败，保住还在做的；静态 RPS 让重请求把 CPU 榨干，好吞吐跟着崩" : "切到自适应并发看对照", { anchor: "start", size: 11, fill: "var(--ink)" });

      $("stage-host").innerHTML = wrapSvg(W, H, svg);
      setCaption(
        this.mode === "acl"
          ? `offered ${Math.round(offered)} req/s，并发上限让多出来的 ${Math.round(queued)} 个排队/快速失败，已完成请求不受污染；无上限时重请求占比 ${(heavyFrac * 100).toFixed(0)}% 就把好吞吐拖到 ${Math.round(goodStatic)}。`
          : "切到「自适应并发」：同样 offered，好吞吐几乎不掉。",
        this.mode !== "acl"
      );
      setPlaybackUI(0, 0, false);
      $("stage-title").textContent = "自适应并发限制：把过载挡在队列，别放进 CPU";
      $("stage-subtitle").textContent = "对比无上限与自适应并发下，请求变重（混部/慢查询占比升高）时的结局";
      $("stage-header-extra").innerHTML = `<span class="stamp-badge" style="color:${this.mode === "acl" ? "var(--green-stroke)" : "var(--red-stroke)"}">${this.mode === "acl" ? "并发封顶" : "无上限"}</span>`;

      $("invariant-panel").innerHTML = renderStatusCard(
        this.mode === "acl" ? "ok" : "warn",
        "准入与在途",
        this.mode === "acl" ? "超载在队列" : "超载在 CPU",
        [
          { label: "offered λ", val: `${Math.round(offered)} req/s`, cls: "blue" },
          { label: "健康容量", val: `${Math.round(capNormal)} req/s`, cls: "green" },
          { label: "好吞吐", val: this.mode === "acl" ? `${Math.round(admitAcl)}` : `${Math.round(goodStatic)}`, cls: this.mode === "acl" ? "green" : "red" },
          { label: "并发上限", val: `${concLimit}`, cls: "amber" },
        ]
      );

      $("controls-panel").innerHTML = `
        <div class="panel-heading"><span>对照与负载</span></div>
        <div class="ctrl-group">
          <div class="seg-control">
            <button class="seg-btn ${this.mode === "static" ? "active danger-active" : ""}" data-a-m="static" type="button">无并发上限</button>
            <button class="seg-btn ${this.mode === "acl" ? "active green-active" : ""}" data-a-m="acl" type="button">自适应并发</button>
          </div>
        </div>
        <div class="ctrl-group"><div class="ctrl-label"><span>offered = 健康容量的 <strong>${(this.loadMul * 100).toFixed(0)}%</strong></span></div>
          <input class="ctrl-slider" type="range" min="0.8" max="2.5" step="0.1" value="${this.loadMul}" data-a="load" /></div>
      `;

      $("explainer-panel").innerHTML = renderExplainer(
        "为什么限 RPS 不如限并发？",
        `<p>RPS 假设每个请求成本一样；慢查询、大 payload、混部一来，同样 RPS 的实际成本翻倍，静态上限失效。并发上限看「在途请求数」，直接对应资源占用——重请求天然占更久，不需要先识别出来。</p>
         <ul>
           <li><strong>gradient2 思路</strong>：用近期 RTT 相对长期 RTT 的梯度判断系统是真慢还是客户变多，只在真过载时收缩许可。</li>
           <li><strong>超载去哪</strong>：并发满了应「快速失败」或进有界队列（带截止时间），而不是排队等资源。</li>
           <li><strong>配合弃载</strong>：并发是保 CPU 的第一道闸；优先级弃载决定超载时谁先被丢。</li>
         </ul>`,
        "../05-adaptive-concurrency/",
        "CTL-05 自适应并发限制"
      );

      $("controls-panel").querySelectorAll("[data-a-m]").forEach((b) => { b.onclick = () => { this.mode = b.dataset.aM; this.render(); }; });
      const sld = $("controls-panel").querySelector("[data-a=load]");
      if (sld) sld.oninput = (e) => { this.loadMul = Number(e.target.value); this.render(); };
    },
    next() {}, prev() {}, seek() {},
    reset() { stopPlayback(); this.loadMul = 1.6; this.mode = "acl"; this.render(); },
  };

  /* =========================================================================
     TAB 4: 弃载保住好吞吐（CTL-06）
     ========================================================================= */

  const tabShed = {
    overload: 1.8, priRatio: 0.4, mode: "adaptive", // none|fifo|adaptive
    render() {
      const W = 780, H = 440;
      const cap = 1000, offered = cap * this.overload;
      const hiShare = this.priRatio, loShare = 1 - hiShare;
      let hiGood, loGood, hiDrop, loDrop;
      if (this.mode === "none") {
        const thr = cap / offered;
        hiGood = offered * hiShare * thr; loGood = offered * loShare * thr;
        hiDrop = offered * hiShare - hiGood; loDrop = offered * loShare - loGood;
      } else if (this.mode === "fifo") {
        // FIFO queue drops tail evenly by time, roughly fair across classes
        const thr = cap / offered;
        hiGood = offered * hiShare * thr; loGood = offered * loShare * thr;
        hiDrop = offered * hiShare - hiGood; loDrop = offered * loShare - loGood;
      } else {
        // adaptive: drop low-pri first until shedding need is met
        const needDrop = offered - cap;
        loDrop = Math.min(offered * loShare, needDrop);
        hiDrop = Math.max(0, needDrop - loDrop);
        hiGood = offered * hiShare - hiDrop;
        loGood = offered * loShare - loDrop;
      }
      let svg = "";
      const bx = 190, bw = 470, scale = bw / offered;
      svg += svgText(86, 60, `λ（offered ${Math.round(offered)}）`, { size: 11, mono: true, fill: "var(--ink-muted)" });
      svg += sketchLine(bx, 74, bx + bw, 74, { seed: "s-ax", stroke: "var(--ink)", width: 2, single: true });
      svg += sketchLine(bx + cap * scale, 70, bx + cap * scale, 78, { seed: "s-tk", stroke: "var(--green-stroke)", width: 2.4, single: true });
      svg += svgText(bx + cap * scale, 56, `容量 ${cap}`, { size: 10, mono: true, fill: "var(--green-stroke)" });

      const rows = [
        { name: "高优先", good: hiGood, drop: hiDrop, y: 110, cls: "blue" },
        { name: "低优先", good: loGood, drop: loDrop, y: 180, cls: "slate" },
      ];
      rows.forEach((r) => {
        svg += svgText(bx - 14, r.y + 20, r.name, { anchor: "end", size: 12, weight: 700, fill: "var(--ink)" });
        svg += sketchRect(bx, r.y, Math.max(2, r.good * scale), 30, { seed: `s-g-${r.cls}`, fill: `var(--${r.cls}-fill)`, stroke: "var(--ink)", width: 2 });
        if (r.drop > 1) svg += sketchRect(bx + r.good * scale, r.y, r.drop * scale, 30, { seed: `s-d-${r.cls}`, fill: "var(--red-fill)", stroke: "var(--red-stroke)", width: 1.8, dashed: "4 3" });
        svg += svgText(bx + Math.max(2, r.good * scale) / 2, r.y + 20, `${Math.round(r.good)}`, { size: 11, weight: 800, fill: "var(--ink)" });
        if (r.drop > 1) svg += svgText(bx + r.good * scale + r.drop * scale / 2, r.y + 20, `丢 ${Math.round(r.drop)}`, { size: 10, weight: 700, fill: "var(--red-text)" });
      });

      const goodput = hiGood + loGood;
      const hiRatio = (hiGood / (offered * hiShare)) * 100;
      svg += sketchRect(70, 250, W - 140, 108, { seed: "s-card", fill: this.mode === "adaptive" ? "var(--green-fill)" : this.mode === "none" ? "var(--red-fill)" : "var(--amber-fill)", stroke: "var(--ink)", width: 2, shadow: true });
      const verdict =
        this.mode === "adaptive"
          ? `好吞吐 ${Math.round(goodput)}（${(goodput / cap * 100).toFixed(0)}% 满），高优先保住 ${hiRatio.toFixed(0)}%；先把「不心疼的」丢掉，才轮得到保重要流量`
          : this.mode === "none"
            ? `不丢弃：全靠超时兜底，高/低优先同比例坏死（好吞吐 ${Math.round(goodput)} Capacity 的 ${(goodput / cap * 100).toFixed(0)}%）`
            : `FIFO 队尾丢：按比例无差别丢，高优先也被一起拖下水（保住 ${hiRatio.toFixed(0)}%，与低优先相同）`;
      svg += svgText(94, 280, verdict, { anchor: "start", size: 11.5, weight: 700, fill: "var(--ink)" });
      svg += svgText(94, 308, `高优先占比 ${(hiShare * 100).toFixed(0)}%  ·  过载 ${(this.overload * 100).toFixed(0)}%  ·  弃载策略=${this.mode === "adaptive" ? "按优先级自适应" : this.mode === "fifo" ? "FIFO 队尾" : "不丢弃"}`, { anchor: "start", size: 11, mono: true, fill: "var(--ink-muted)" });
      svg += svgText(94, 334, "弃载点越靠上游越省 CPU；按请求的成本与优先级丢，比按到达顺序丢更保值", { anchor: "start", size: 10.5, fill: "var(--ink-muted)" });

      $("stage-host").innerHTML = wrapSvg(W, H, svg);
      setCaption(
        this.mode === "adaptive"
          ? `过载 ${(this.overload * 100).toFixed(0)}% 时自适应弃载先丢低优先，好吞吐顶住容量线，高优先保住 ${hiRatio.toFixed(0)}%。`
          : "切到「按优先级自适应」看同过载下好吞吐如何被拉回容量线。",
        this.mode !== "adaptive"
      );
      setPlaybackUI(0, 0, false);
      $("stage-title").textContent = "弃载：先丢谁，决定过载时谁还能活";
      $("stage-subtitle").textContent = "对比不丢弃 / FIFO 队尾 / 按优先级自适应三种策略下高优先流量的存活率";
      $("stage-header-extra").innerHTML = `<span class="stamp-badge" style="color:${this.mode === "adaptive" ? "var(--green-stroke)" : "var(--red-stroke)"}">${this.mode === "adaptive" ? "优先保高优" : "无差别受损"}</span>`;

      $("invariant-panel").innerHTML = renderStatusCard(
        this.mode === "adaptive" ? "ok" : "warn",
        "过载时好吞吐",
        `${Math.round(goodput)} req/s`,
        [
          { label: "offered", val: `${Math.round(offered)} req/s`, cls: "blue" },
          { label: "容量", val: `${cap} req/s`, cls: "green" },
          { label: "高优保住", val: `${hiRatio.toFixed(0)}%`, cls: this.mode === "adaptive" ? "green" : "red" },
          { label: "策略", val: this.mode === "adaptive" ? "优先级自适应" : this.mode === "fifo" ? "FIFO 队尾" : "不丢弃", cls: "amber" },
        ]
      );

      $("controls-panel").innerHTML = `
        <div class="panel-heading"><span>过载与流量构成</span></div>
        <div class="ctrl-group"><div class="ctrl-label"><span>过载 = 容量的 <strong>${(this.overload * 100).toFixed(0)}%</strong></span></div>
          <input class="ctrl-slider" type="range" min="1" max="3" step="0.1" value="${this.overload}" data-s="overload" /></div>
        <div class="ctrl-group"><div class="ctrl-label"><span>高优先占比 = <strong>${(this.priRatio * 100).toFixed(0)}%</strong></span></div>
          <input class="ctrl-slider" type="range" min="0.1" max="0.9" step="0.05" value="${this.priRatio}" data-s="priRatio" /></div>
        <div class="ctrl-group">
          <div class="seg-control">
            <button class="seg-btn ${this.mode === "none" ? "active danger-active" : ""}" data-s-m="none" type="button">不丢弃</button>
            <button class="seg-btn ${this.mode === "fifo" ? "active danger-active" : ""}" data-s-m="fifo" type="button">FIFO 队尾</button>
            <button class="seg-btn ${this.mode === "adaptive" ? "active green-active" : ""}" data-s-m="adaptive" type="button">优先级自适应</button>
          </div>
        </div>
      `;

      $("explainer-panel").innerHTML = renderExplainer(
        "为什么「先丢请求」反而能保住系统？",
        `<p>过载时继续照单全收，CPU 被到期的请求吃光，好吞吐一起塌。主动丢弃「反正来不及处理」的那部分，把资源保给还能完成的请求——好吞吐立刻贴近容量线。</p>
         <ul>
           <li><strong>按优先级丢</strong>：先丢低优/可重试/成本低的，再动高优；AWS Builders Library 的核心结论就是「按成本弃载」。</li>
           <li><strong>丢在哪一层</strong>：越早丢越省 CPU——边缘/网关丢一次只花几微秒，比请求穿过所有层在数据库门口被丢省得多。</li>
           <li><strong>自适应 LIFO/CoDel</strong>：队列里等最久的先丢（其截止时间大概率已过），队头的是最有希望完成的。</li>
         </ul>`,
        "../06-load-shedding/",
        "CTL-06 弃载：自适应 LIFO、按成本丢弃"
      );

      $("controls-panel").querySelectorAll("[data-s]").forEach((el) => {
        el.oninput = () => { this[el.dataset.s] = Number(el.value); this.render(); };
      });
      $("controls-panel").querySelectorAll("[data-s-m]").forEach((b) => { b.onclick = () => { this.mode = b.dataset.sM; this.render(); }; });
    },
    next() {}, prev() {}, seek() {},
    reset() { stopPlayback(); this.overload = 1.8; this.priRatio = 0.4; this.mode = "adaptive"; this.render(); },
  };

  /* =========================================================================
     TAB 5: 断路器驱逐与恢复（CTL-08）
     ========================================================================= */

  const tabCb = {
    failRate: 0.85, probe: 1, state: "closed", // closed|open|half
    render() {
      const W = 780, H = 440;
      const st = this.state;
      let svg = "";
      // outlier host pool
      for (let i = 0; i < 5; i++) {
        const x = 120 + i * 110, bad = i === 2;
        const ejected = bad && st !== "closed";
        svg += sketchCircle(x, 110, 30, { seed: `cb-h-${i}`, fill: bad ? (ejected ? "var(--red-fill)" : "var(--amber-fill)") : "var(--green-fill)", stroke: "var(--ink)", width: 2.2, dashed: ejected, shadow: !ejected });
        svg += svgText(x, 114, `H${i + 1}`, { size: 14, weight: 700, fill: "var(--ink)" });
        svg += svgText(x, 152, bad ? (ejected ? "已驱逐" : "异常主机") : "健康", { size: 10, mono: true, fill: bad ? "var(--red-stroke)" : "var(--green-stroke)" });
      }
      svg += svgText(W / 2, 60, st === "closed" ? "断路器 CLOSED：请求打向全部主机（含异常那台）" : st === "open" ? "断路器 OPEN：异常主机被踢出池，只放探针" : "HALF-OPEN: 少量探针试水，成功才合闸", { size: 12, weight: 700, fill: st === "closed" ? "var(--amber-text)" : st === "open" ? "var(--red-text)" : "var(--blue-text)" });

      // request flows
      const flowY = 220;
      for (let i = 0; i < 8; i++) {
        const hostIdx = st === "closed" ? (i % 5) : st === "open" ? [0, 1, 3, 4][i % 4] : (i < 6 ? [0, 1, 3, 4][i % 4] : 2);
        const hx = 120 + hostIdx * 110;
        const fx = 90 + i * 82;
        const badHost = hostIdx === 2;
        const hitBad = badHost && st === "closed";
        svg += sketchArrow(fx, 300, hx, flowY + 30, { seed: `cb-f-${i}-${st}`, stroke: hitBad ? "var(--red-stroke)" : "var(--green-stroke)", width: hitBad ? 2.6 : 2, dashed: st !== "closed" && badHost });
        if (badHost && st !== "closed") {
          svg += svgText(fx + 18, 262, "探针", { size: 9.5, mono: true, fill: "var(--blue-stroke)" });
        }
      }
      // caption card
      const goodShare = st === "closed" ? 1 - this.failRate * (1 / 5) : st === "open" ? 1 : 0.95;
      svg += sketchRect(70, 340, W - 140, 78, { seed: "cb-card", fill: st === "closed" ? "var(--amber-fill)" : "var(--green-fill)", stroke: "var(--ink)", width: 2, shadow: true });
      svg += svgText(94, 366, st === "closed" ? `1/5 流量撞上坏主机：错误率被钉在 ${(this.failRate / 5 * 100).toFixed(0)}% 下不来` : st === "open" ? "坏主机被驱逐，剩余流量全部打向健康池；少量探针盯住它的恢复信号" : "探针连续成功才合闸，避免「一恢复就瞬间回满流量」二次打崩", { anchor: "start", size: 12, weight: 700, fill: "var(--ink)" });
      svg += svgText(94, 392, `连续错误率阈值=${(this.failRate * 100).toFixed(0)}%  ·  驱逐后探针=${this.probe} qps`, { anchor: "start", size: 11, mono: true, fill: "var(--ink-muted)" });

      $("stage-host").innerHTML = wrapSvg(W, H, svg);
      setCaption(
        st === "closed" ? "点「打开断路器」把异常主机踢出池，看剩余流量全部走健康主机。" : st === "open" ? "坏主机已只收探针；点「恢复探针成功」进入半开，再放它回池。" : "半开状态下试探成功即可合闸回池——这个「逐步放回」是避免二次打崩的关键。",
        st === "closed"
      );
      setPlaybackUI(0, 0, false);
      $("stage-title").textContent = "断路器与异常主机驱逐：把错误钉在一台机器上";
      $("stage-subtitle").textContent = "CLOSED→OPEN→HALF-OPEN 三态切换，看驱逐与逐步放回如何把局部故障隔离";
      $("stage-header-extra").innerHTML = `<span class="stamp-badge" style="color:${st === "closed" ? "var(--amber-stroke)" : st === "open" ? "var(--red-stroke)" : "var(--blue-stroke)"}">${st.toUpperCase()}</span>`;

      $("invariant-panel").innerHTML = renderStatusCard(
        st === "closed" ? "warn" : "ok",
        "故障域隔离",
        st === "closed" ? "坏主机仍在池" : "坏主机已隔离",
        [
          { label: "状态", val: st.toUpperCase(), cls: st === "closed" ? "amber" : "green" },
          { label: "驱逐阈值", val: `${(this.failRate * 100).toFixed(0)}% 错误`, cls: "red" },
          { label: "探针", val: `${this.probe} qps`, cls: "blue" },
          { label: "好请求占比", val: `${(goodShare * 100).toFixed(0)}%`, cls: st === "closed" ? "amber" : "green" },
        ]
      );

      $("controls-panel").innerHTML = `
        <div class="panel-heading"><span>断路器操作</span></div>
        <div class="ctrl-group"><div class="ctrl-label"><span>驱逐错误率阈值 = <strong>${(this.failRate * 100).toFixed(0)}%</strong></span></div>
          <input class="ctrl-slider" type="range" min="0.1" max="1" step="0.05" value="${this.failRate}" data-b="failRate" /></div>
        <div class="ctrl-group"><div class="btn-row">
          <button class="action-btn" data-b-act="open" type="button">打开断路器（驱逐）</button>
          <button class="action-btn" data-b-act="half" type="button">恢复探针试水</button>
          <button class="action-btn" data-b-act="close" type="button">探针成功合闸</button>
        </div></div>
      `;

      $("explainer-panel").innerHTML = renderExplainer(
        "断路器和重试为什么必须配合？",
        `<p>没有断路器，1/5 流量持续撞上坏主机，错误率被钉在一个下不来的水平——重试反而把问题放大。断路器把「可疑主机」从池里逐出去，只留探针观察，恢复后按半开→合闸逐步放回。</p>
         <ul>
           <li><strong>判异常用「连续错误」而非「瞬时尖峰」</strong>：outlier detection 看连续 5xx 或连续超时，避免被毛刺误伤。</li>
           <li><strong>恢复要渐进</strong>：探针连续 N 次成功才合闸，防止刚回池就被满流量再次打崩。</li>
           <li><strong>别把重试打向同一故障域</strong>：断路器 + 重试要配合做「重试挑别的实例」，否则越重试越帮故障巩固。</li>
         </ul>`,
        "../08-circuit-breaker-outlier/",
        "CTL-08 断路器与异常主机驱逐"
      );

      $("controls-panel").querySelectorAll("[data-b]").forEach((el) => {
        el.oninput = () => { this[el.dataset.b] = Number(el.value); this.render(); };
      });
      $("controls-panel").querySelectorAll("[data-b-act]").forEach((b) => {
        b.onclick = () => {
          const a = b.dataset.bAct;
          if (a === "open") this.state = "open";
          else if (a === "half") { if (this.state !== "closed") this.state = "half"; }
          else { if (this.state !== "closed") { this.state = "closed"; awardBadge("cb_recover"); } }
          this.render();
        };
      });
    },
    next() {}, prev() {}, seek() {},
    reset() { stopPlayback(); this.failRate = 0.85; this.probe = 1; this.state = "closed"; this.render(); },
  };

  /* =========================================================================
     TAB 6: 重试预算与截止时间（CTL-07）
     ========================================================================= */

  const tabRetry = {
    retries: 3, budget: 0.1, layers: 3, pFail: 0.3,
    render() {
      const W = 780, H = 440;
      const p = this.pFail;
      const noBudget = Math.pow(1 + 1 + 1, this.layers); // rough: each layer multiplies attempts
      const layered = (1 + this.retries) ** this.layers;
      const budgeted = Math.min(layered, Math.pow(1 + this.budget, this.layers) * (1 + this.retries));
      let svg = "";

      // layered retry fanout
      const cols = 4;
      let counts = [1];
      svg += svgText(60, 60, "一个入口请求", { size: 11, mono: true, fill: "var(--ink-muted)", anchor: "start" });
      svg += sketchCircle(90, 130, 16, { seed: "r-root", fill: "var(--blue-fill)", stroke: "var(--ink)", width: 2, shadow: true });
      svg += svgText(90, 134, "1", { size: 12, weight: 800, fill: "var(--ink)" });
      for (let L = 0; L < this.layers; L++) {
        counts = counts.map(() => (1 + this.retries)).flat();
        counts = [counts.reduce((a, b) => a + b, 0) * (counts.length === 1 ? 1 : 1)];
        const cx = 90 + (L + 1) * ((W - 220) / (this.layers + 1));
        const cy = 130;
        const scaleN = Math.min(3.5, 0.55 + Math.log10(counts[0] + 1) * 0.7);
        svg += sketchArrow(90 + L * ((W - 220) / (this.layers + 1)) + 18, 130, cx - 16 * scaleN, 130, { seed: `r-e-${L}`, stroke: "var(--ink)", width: 2 });
        svg += sketchCircle(cx, cy, 16 * scaleN, { seed: `r-n-${L}`, fill: "var(--amber-fill)", stroke: "var(--ink)", width: 2 });
        svg += svgText(cx, cy + 4, `×${1 + this.retries}`, { size: 11, weight: 800, fill: "var(--amber-text)" });
        svg += svgText(cx, cy + 16 * scaleN + 18, `第 ${L + 1} 层下游，最坏尝试 ${counts[0]} 次`, { size: 10, mono: true, fill: "var(--ink-muted)" });
      }

      const withB = budgeted;
      const worst = layered;
      const capTxt = layered > 999 ? Math.round(layered).toLocaleString() : String(worst);
      svg += sketchRect(70, 250, W - 140, 124, { seed: "r-card", fill: layered / withB > 10 ? "var(--red-fill)" : "var(--amber-fill)", stroke: "var(--ink)", width: 2, shadow: true });
      svg += svgText(94, 280, `每层重试 ${this.retries} 次 × 共 ${this.layers} 层 → 服务端最坏承接 ${capTxt} 次尝试（1 次逻辑请求）`, { anchor: "start", size: 11.5, weight: 700, fill: "var(--ink)" });
      svg += svgText(94, 306, `叠加 ${(this.budget * 100).toFixed(0)}% 重试预算：放大上限 ≈ ${withB.toFixed(1)} 次（预算按同一逻辑请求跨层共享）`, { anchor: "start", size: 11.5, weight: 700, fill: "var(--green-text)" });
      svg += svgText(94, 332, `截止时间：预算锁重试量，还要配「整链路一个 deadline」锁尾延迟，否则各层各自续命照样拖过用户超时`, { anchor: "start", size: 10.5, weight: 700, fill: "var(--red-text)" });
      svg += svgText(94, 358, `单次失败概率 p=${(p * 100).toFixed(0)}%：预算同时压住「平均情形」与「最坏情形」`, { anchor: "start", size: 10.5, mono: true, fill: "var(--ink-muted)" });

      $("stage-host").innerHTML = wrapSvg(W, H, svg);
      setCaption(
        `把每层重试拨到 ${this.retries} 次：${this.layers} 层串联后服务端最坏承接 ${worst.toFixed(0)} 次尝试；加 ${(this.budget * 100).toFixed(0)}% 预算压回 ≈${withB.toFixed(1)} 次。重试杠杆在「预算 + 截止时间」，不在「每层重试次数」。`,
        worst > 20
      );
      setPlaybackUI(0, 0, false);
      $("stage-title").textContent = "重试预算与截止时间：别让分层重试做乘法";
      $("stage-subtitle").textContent = "拖每层重试次数与层数，看放大倍数如何从加法失控成乘法";
      $("stage-header-extra").innerHTML = `<span class="stamp-badge" style="color:${worst > 20 ? "var(--red-stroke)" : "var(--green-stroke)"}">×${worst.toFixed(0)} → ×${withB.toFixed(1)}</span>`;

      $("invariant-panel").innerHTML = renderStatusCard(
        worst < 12 ? "ok" : "violated",
        "重试放大",
        worst < 12 ? "有界" : "乘法失控",
        [
          { label: "每层重试", val: `${this.retries} 次`, cls: "blue" },
          { label: "链路层数", val: `${this.layers}`, cls: "amber" },
          { label: "最坏放大", val: `×${worst.toFixed(0)}`, cls: worst > 20 ? "red" : "amber" },
          { label: "预算后", val: `×${withB.toFixed(1)}`, cls: "green" },
        ]
      );

      $("controls-panel").innerHTML = `
        <div class="panel-heading"><span>重试拓扑</span></div>
        <div class="ctrl-group"><div class="ctrl-label"><span>每层重试 = <strong>${this.retries}</strong> 次</span></div>
          <input class="ctrl-slider" type="range" min="0" max="5" step="1" value="${this.retries}" data-r="retries" /></div>
        <div class="ctrl-group"><div class="ctrl-label"><span>链路层数（入口→网关→服务→DB） = <strong>${this.layers}</strong></span></div>
          <input class="ctrl-slider" type="range" min="1" max="5" step="1" value="${this.layers}" data-r="layers" /></div>
        <div class="ctrl-group"><div class="ctrl-label"><span>重试预算 = <strong>${(this.budget * 100).toFixed(0)}%</strong></span></div>
          <input class="ctrl-slider" type="range" min="0" max="0.5" step="0.05" value="${this.budget}" data-r="budget" /></div>
        <div class="ctrl-group"><div class="ctrl-label"><span>单次失败概率 = <strong>${(p * 100).toFixed(0)}%</strong></span></div>
          <input class="ctrl-slider" type="range" min="0.05" max="0.9" step="0.05" value="${this.pFail}" data-r="pFail" /></div>
      `;

      $("explainer-panel").innerHTML = renderExplainer(
        "Google SRE 为什么坚持「重试预算 + 截止时间」一起上？",
        `<p>分层重试的放大倍数为 (1+r)^L：每层 3 次、4 层就到 256 倍。只有预算（同一逻辑请求全链路共享 ~10% 重试额度）能把放大上限压回 1.1 倍/层，配合跨层一致的 deadline 才同时锁住「重试量」与「尾延迟」。</p>
         <ul>
           <li><strong>预算的实现</strong>：客户端侧 token bucket；比例达到预算时新请求直接快速失败，不再加重试。</li>
           <li><strong>截止时间</strong>：在入口定一个 deadline 逐层透传，任何一层「等不起」就立刻放弃该分支，避免下游排队白等。</li>
           <li><strong>度量口径</strong>：重试率 = 重试请求 / 逻辑请求；持续高于预算说明真出问题了，不是流量常态。</li>
         </ul>`,
        "../07-retry-budget-deadline/",
        "CTL-07 重试预算与截止时间"
      );

      $("controls-panel").querySelectorAll("[data-r]").forEach((el) => {
        el.oninput = () => { this[el.dataset.r === "pFail" ? "pFail" : el.dataset.r] = Number(el.value); this.render(); };
      });
      if (worst > 50) awardBadge("retry_storm");
    },
    next() {}, prev() {}, seek() {},
    reset() { stopPlayback(); this.retries = 3; this.budget = 0.1; this.layers = 3; this.pFail = 0.3; this.render(); },
  };

  /* =========================================================================
     TAB 7: 控制时间剧场（串联）
     ========================================================================= */

  const tabTheater = {
    sel: 2,
    items: [
      { icon: "🌀", name: "反馈回路", tab: 2, tone: "purple", line: "信号延迟×增益决定稳定" },
      { icon: "📈", name: "排队约束", tab: 1, tone: "blue", line: "在途数是最早知道过载的" },
      { icon: "🧯", name: "亚稳态", tab: 0, tone: "red", line: "崩溃点和恢复点不是一个数" },
      { icon: "🚦", name: "并发上限", tab: 3, tone: "teal", line: "把过载挡在队列别进 CPU" },
      { icon: "✂", name: "主动弃载", tab: 4, tone: "amber", line: "先丢不心疼的保重要的" },
      { icon: "⏱", name: "重试预算", tab: 6, tone: "red", line: "分层重试要共享额度" },
      { icon: "🔌", name: "断路器", tab: 5, tone: "green", line: "把故障钉在一台机器上" },
    ],
    render() {
      const W = 780, H = 460;
      let svg = "";
      const x0 = 80, x1 = W - 60, y = 130;
      svg += sketchLine(x0, y, x1, y, { seed: "th-ax", stroke: "var(--ink)", width: 2.4, single: true });
      svg += sketchArrow(x1 - 20, y, x1, y, { seed: "th-ax-a", stroke: "var(--ink)", width: 2, single: true });
      this.items.forEach((it, i) => {
        const x = x0 + (i / (this.items.length - 1)) * (x1 - x0);
        const up = i % 2 === 0;
        const yy = up ? y - 40 : y + 40;
        const active = i === this.sel;
        svg += sketchLine(x, y, x, yy + (up ? 10 : -10), { seed: `th-t-${i}`, stroke: active ? toneVar(it.tone, "stroke") : "var(--paper-border)", width: active ? 2.6 : 1.6 });
        svg += sketchCircle(x, yy, active ? 17 : 12, { seed: `th-c-${i}`, fill: active ? toneVar(it.tone, "fill") : "var(--paper-card)", stroke: toneVar(it.tone, "stroke"), width: active ? 2.6 : 2, shadow: active });
        svg += svgText(x, yy + 3, it.icon, { size: active ? 14 : 11 });
        svg += `<g class="svg-clickable" data-th="${i}"><circle cx="${x}" cy="${yy}" r="22" fill="transparent"/></g>`;
        svg += svgText(x, yy + (up ? -24 : 24), it.name, { size: 10.5, weight: 700, fill: active ? toneVar(it.tone, "text") : "var(--ink-muted)" });
      });
      const m = this.items[this.sel];
      svg += sketchRect(80, 230, W - 160, 140, { seed: "th-card", fill: toneVar(m.tone, "fill"), stroke: toneVar(m.tone, "stroke"), width: 2.4, shadow: true });
      svg += svgText(W / 2, 268, `${m.icon} ${m.name}`, { size: 20, hand: true, weight: 800, fill: toneVar(m.tone, "text") });
      svg += svgText(W / 2, 300, m.line, { size: 13, fill: "var(--ink)" });
      svg += svgText(W / 2, 332, "点上方里程碑切换，或右侧按钮直达对应实验", { size: 11.5, mono: true, fill: toneVar(m.tone, "stroke") });
      svg += `<g><rect x="${W / 2 - 180}" y="${H - 42}" width="360" height="30" rx="8" fill="var(--paper-card)" stroke="${toneVar(m.tone, "stroke")}" stroke-width="2"/>`;
      svg += svgText(W / 2, H - 22, "控制论七件兵器：先稳环，再限流，再隔离故障", { size: 12, weight: 700, fill: "var(--ink)" });
      svg += `</g>`;

      $("stage-host").innerHTML = wrapSvg(W, H, svg);
      setCaption(`选中「${m.name}」：${m.line}。控制系统的胜率靠「先把环稳住→再限制进入系统的功→再把局部故障钉在局部」，顺序反了就是在火上浇油。`, false);
      setPlaybackUI(0, 0, false);
      $("stage-title").textContent = "SRE-Control 时间剧场：一套过载控制组合拳";
      $("stage-subtitle").textContent = "从反馈环稳定性到故障隔离，七个可玩实验按真实排障顺序排开";
      $("stage-header-extra").innerHTML = `<span class="stamp-badge" style="color:${toneVar(m.tone, "stroke")}">${m.name}</span>`;

      $("invariant-panel").innerHTML = renderStatusCard(
        "ok",
        "控制主线",
        "7 个实验",
        [
          { label: "当前选中", val: m.name, cls: m.tone },
          { label: "主线", val: m.line, cls: "" },
          { label: "直达实验", val: `Tab ${m.tab + 1}`, cls: "blue" },
        ]
      );

      $("controls-panel").innerHTML = `
        <div class="panel-heading"><span>进入实验</span></div>
        <div class="ctrl-group"><div class="btn-row">
          <button class="action-btn" data-th-go="${m.tab}" type="button">打开「${esc(m.name)}」实验 →</button>
        </div></div>
        <div class="ctrl-group"><div class="ctrl-label"><span>点上方任一里程碑圆点切换选中</span></div></div>
      `;

      $("explainer-panel").innerHTML = renderExplainer(
        "为什么按这个顺序学？",
        `<p>SRE-Control 的主线是「先理解回路动力学，再谈怎么限制进入系统的功，最后处理故障隔离」：</p>
         <ul>
           <li><strong>先稳回路</strong>：反馈环一旦振荡，所有下游控制器都被晃得失准（CTL-01/04）；</li>
           <li><strong>再控功</strong>：排队论给出「什么信号更早」（CTL-02），并发上限/弃载/重试预算决定「过载时系统的功花在哪」（CTL-05/06/07）；</li>
           <li><strong>最后隔离故障</strong>：断路器与驱逐把局部问题钉在局部（CTL-08）；亚稳态告诉你「维持效应消失之前，任何恢复动作都会被吞掉」（CTL-03）。</li>
         </ul>`,
        "../README/",
        "SRE-Control 全书地图"
      );

      $("stage-host").querySelectorAll("[data-th]").forEach((g) => { g.onclick = () => { this.sel = Number(g.dataset.th); this.render(); }; });
      $("controls-panel").querySelectorAll("[data-th-go]").forEach((b) => { b.onclick = () => { PG.switchTab(Number(b.dataset.thGo)); }; });
    },
    next() { this.sel = (this.sel + 1) % this.items.length; this.render(); },
    prev() { this.sel = (this.sel - 1 + this.items.length) % this.items.length; this.render(); },
    seek(i) { this.sel = i % this.items.length; this.render(); },
    reset() { stopPlayback(); this.sel = 2; this.render(); },
  };

  /* -- Badges & boot ----------------------------------------------------------- */


  /* =========================================================================
     TAB 09: 前沿新章交互实验台（数字口径 100% 取自对应章节 calc/NN.py 实跑）
     ========================================================================= */
  const FRONTIER_SCENARIOS = [
  {
    "id": "ctl23",
    "chapter": "CTL-23",
    "href": "../23-probabilistic-agent-simplex-control/",
    "name": "可变 LLM 推理延迟击穿闭环相位裕度（calc/23.py）",
    "xLabel": "LLM Agent 端到端决策延迟 τ (s)",
    "yLabel": "闭环相位裕度 PM (°)",
    "xMin": 0,
    "xMax": 30,
    "xStep": 1,
    "xDefault": 15,
    "critX": 12.09,
    "critNote": "τ_crit=12.09s 失稳",
    "riskName": "直连 LLM 闭环 PM (°)",
    "safeName": "Simplex 零 LLM 确定性接管 (°)",
    "xs": [
      0.1,
      1,
      2,
      5,
      10,
      12.09,
      15,
      20,
      30
    ],
    "riskYs": [
      119.0,
      110.1,
      100.2,
      70.4,
      20.8,
      0.0,
      -28.9,
      -78.5,
      -177.7
    ],
    "safeYs": [
      110.1,
      110.1,
      110.1,
      110.1,
      110.1,
      110.1,
      110.1,
      110.1,
      110.1
    ],
    "unit": "°",
    "blurb": "Tp=10s, K0=2.0：LLM 决策延迟超过 12.09s 时相位裕度跌破 0° 进入发散振荡；Simplex 在边界即时切回 τ=1s 确定性控制器。"
  }
];

  function interpSeries(xs, ys, x) {
    if (x <= xs[0]) return ys[0];
    if (x >= xs[xs.length - 1]) return ys[ys.length - 1];
    for (let i = 0; i < xs.length - 1; i++) {
      if (x >= xs[i] && x <= xs[i + 1]) {
        const t = (x - xs[i]) / (xs[i + 1] - xs[i]);
        return ys[i] + t * (ys[i + 1] - ys[i]);
      }
    }
    return ys[ys.length - 1];
  }

  const tabFrontier = {
    scenIdx: 0,
    x: FRONTIER_SCENARIOS[0].xDefault,
    render() {
      const s = FRONTIER_SCENARIOS[this.scenIdx % FRONTIER_SCENARIOS.length];
      if (this.x < s.xMin || this.x > s.xMax) this.x = s.xDefault;
      const W = 780, H = 430;
      const x0 = 74, x1 = W - 46, y0 = 64, y1 = 286;
      const allYs = [...s.riskYs, ...s.safeYs];
      const minY = Math.min(0, ...allYs);
      const maxY = Math.max(...allYs) * 1.12 || 1;
      const px = (xv) => x0 + ((xv - s.xMin) / (s.xMax - s.xMin)) * (x1 - x0);
      const py = (yv) => y1 - ((yv - minY) / (maxY - minY)) * (y1 - y0);

      let svg = "";
      svg += svgText(W / 2, 24, `${s.chapter} · ${s.name}`, { size: 13.5, weight: 800, fill: "var(--ink)" });
      svg += sketchLine(x0, y1, x1, y1, { seed: `fr-ax-${s.id}`, stroke: "var(--ink)", width: 2, single: true });
      svg += sketchLine(x0, y1, x0, y0, { seed: `fr-ay-${s.id}`, stroke: "var(--ink)", width: 2, single: true });
      svg += svgText(x0 - 10, y0 - 6, s.yLabel, { size: 10, mono: true, fill: "var(--ink-muted)", anchor: "end" });
      svg += svgText((x0 + x1) / 2, y1 + 24, s.xLabel, { size: 10.5, mono: true, fill: "var(--ink-muted)" });

      // 临界参考虚线（不用 sketchZigzag，用标准虚线 + 圆点）
      const cx = px(s.critX);
      svg += sketchLine(cx, y1, cx, y0, { seed: `fr-cr-${s.id}`, stroke: "var(--amber-stroke)", width: 1.8, dashed: "6 4", single: true });
      svg += svgText(Math.min(x1 - 54, Math.max(x0 + 54, cx)), y0 + 10, s.critNote, { size: 10, mono: true, weight: 700, fill: "var(--amber-text)" });

      // 风险曲线（红）与稳态/治理曲线（绿）
      for (let i = 0; i < s.xs.length - 1; i++) {
        svg += sketchLine(px(s.xs[i]), py(s.riskYs[i]), px(s.xs[i + 1]), py(s.riskYs[i + 1]), { seed: `fr-r-${s.id}-${i}`, stroke: "var(--red-stroke)", width: 2.8 });
        svg += sketchLine(px(s.xs[i]), py(s.safeYs[i]), px(s.xs[i + 1]), py(s.safeYs[i + 1]), { seed: `fr-g-${s.id}-${i}`, stroke: "var(--green-stroke)", width: 2.4, dashed: "6 4" });
      }
      const curRisk = interpSeries(s.xs, s.riskYs, this.x);
      const curSafe = interpSeries(s.xs, s.safeYs, this.x);
      const curPx = px(this.x);
      svg += sketchLine(curPx, y1, curPx, y0, { seed: `fr-cur-${s.id}`, stroke: "var(--blue-stroke)", width: 2, dashed: "4 4", single: true });
      svg += sketchCircle(curPx, py(curRisk), 7, { seed: `fr-pr-${s.id}`, fill: "var(--red-fill)", stroke: "var(--red-stroke)", width: 2.4, shadow: true });
      svg += sketchCircle(curPx, py(curSafe), 6, { seed: `fr-pg-${s.id}`, fill: "var(--green-fill)", stroke: "var(--green-stroke)", width: 2.2 });

      // 图例 + 底栏判词
      svg += sketchLine(x0 + 10, y1 + 48, x0 + 38, y1 + 48, { seed: `fr-lr-${s.id}`, stroke: "var(--red-stroke)", width: 2.8, single: true });
      svg += svgText(x0 + 46, y1 + 52, `${s.riskName}: ${curRisk.toFixed(2)}${s.unit}`, { size: 10.5, mono: true, fill: "var(--red-text)", anchor: "start" });
      svg += sketchLine(W / 2 + 10, y1 + 48, W / 2 + 38, y1 + 48, { seed: `fr-lg-${s.id}`, stroke: "var(--green-stroke)", width: 2.4, dashed: "5 3", single: true });
      svg += svgText(W / 2 + 46, y1 + 52, `${s.safeName}: ${curSafe.toFixed(2)}${s.unit}`, { size: 10.5, mono: true, fill: "var(--green-text)", anchor: "start" });

      const crossed = this.x >= s.critX;
      svg += sketchRect(x0, y1 + 72, x1 - x0, 44, {
        seed: `fr-box-${s.id}`,
        fill: crossed ? "var(--red-fill)" : "var(--green-fill)",
        stroke: crossed ? "var(--red-stroke)" : "var(--green-stroke)",
        width: 1.8, shadow: true, rx: 8,
      });
      svg += svgText((x0 + x1) / 2, y1 + 98, crossed ? `⚠ 参数 ${this.x} 已跨过临界区（${s.critNote}）· 对比红/绿曲线落差` : `✓ 参数 ${this.x} 尚处安全区 · 继续向右拖动可触发临界拐点`, {
        size: 11.5, weight: 800, fill: crossed ? "var(--red-text)" : "var(--green-text)",
      });

      $("stage-host").innerHTML = wrapSvg(W, H, svg);
      setCaption(s.blurb, crossed);
      setPlaybackUI(0, 0, false);
      $("stage-title").textContent = `${s.chapter} · ${s.name}`;
      $("stage-subtitle").textContent = "前沿补篇可拖参数实验室 · 红线无治理 vs 绿线护栏口径（全部源自 calc/ 实算）";
      $("stage-header-extra").innerHTML = `<span class="stamp-badge" style="color:${crossed ? "var(--red-stroke)" : "var(--green-stroke)"}">${s.chapter}</span>`;

      $("invariant-panel").innerHTML = renderStatusCard(
        crossed ? "violated" : "ok",
        crossed ? "已跨临界拐点" : "处于稳态安全区",
        `${s.chapter} · x=${this.x}`,
        [
          { label: s.riskName, val: `${curRisk.toFixed(2)}${s.unit}`, cls: "red" },
          { label: s.safeName, val: `${curSafe.toFixed(2)}${s.unit}`, cls: "green" },
          { label: "临界阈值", val: s.critNote, cls: "blue" },
        ]
      );
      if (crossed) awardBadge("frontier_lab");

      const scenButtons = FRONTIER_SCENARIOS.length > 1
        ? `<div class="ctrl-group"><div class="ctrl-label"><span>切换前沿新章场景</span></div><div class="seg-control">${FRONTIER_SCENARIOS.map((sc, i) => `<button class="seg-btn ${i === this.scenIdx ? "active" : ""}" data-fr-sc="${i}" type="button">${esc(sc.chapter)}</button>`).join("")}</div></div>`
        : "";
      $("controls-panel").innerHTML = `
        <div class="panel-heading"><span>前沿新章参数调节</span></div>
        ${scenButtons}
        <div class="ctrl-group">
          <div class="ctrl-label"><span>${esc(s.xLabel)} = <strong>${this.x}</strong></span></div>
          <input type="range" id="fr-slider" min="${s.xMin}" max="${s.xMax}" step="${s.xStep}" value="${this.x}" style="width:100%" />
        </div>
      `;
      $("controls-panel").querySelectorAll("[data-fr-sc]").forEach((b) => {
        b.onclick = () => {
          this.scenIdx = Number(b.dataset.frSc);
          this.x = FRONTIER_SCENARIOS[this.scenIdx].xDefault;
          this.render();
        };
      });
      const sl = $("fr-slider");
      if (sl) sl.oninput = () => { this.x = Number(sl.value); this.render(); };

      $("explainer-panel").innerHTML = renderExplainer(
        `${s.chapter} 为什么必须用定量曲线卡红线？`,
        `<p>${esc(s.blurb)}</p>`,
        s.href,
        `阅读 ${s.chapter} 完整正文章节`
      );
    },
    next() { stopPlayback(); },
    prev() { stopPlayback(); },
    seek() {},
    reset() {
      const s = FRONTIER_SCENARIOS[this.scenIdx % FRONTIER_SCENARIOS.length];
      this.x = s.xDefault;
      this.render();
    },
  };

  const BADGES = {
    meta_lock: { icon: "🧯", name: "锁进故障分支", desc: "把 λ 推过崩溃点，亲眼看好吞吐归零、常规降载救不回来" },
    meta_hyst: { icon: "➰", name: "踩进迟滞带", desc: "把 λ 压回崩溃点以下、恢复点以上，系统仍不自愈——亚稳态实锤" },
    loop_osc: { icon: "🌀", name: "调出自持振荡", desc: "把延迟或增益调过头，让反馈环从收敛退化成持续振荡" },
    cb_recover: { icon: "🔌", name: "合闸不炸", desc: "在断路器流程里走完驱逐→探针→合闸，把坏主机安全放回池" },
    retry_storm: { icon: "⏱", name: "看出乘法失控", desc: "把分层重试调到 50 倍放大以上，看见重试风暴的真实量级" },
    shed_save: { icon: "✂", name: "弃载救主", desc: "在 overload≥2 时切到优先级自适应，让高优保住 ≥90%" },
    queue_knee: { icon: "📈", name: "摸到拐点", desc: "把利用率推过 90%，亲眼见到时延加速发散" },
    acl_queue: { icon: "🚦", name: "让队列承压", desc: "在 offered≥150% 时切到自适应并发，对比无上限时的好吞吐" },
    frontier_lab: { icon: "🛡", name: "安全壳接管通关", desc: "在 CTL-23 实验台把 LLM 延迟推过 12.09s 失稳边界" },
  };

  const TABS = [tabMeta, tabQueue, tabLoop, tabAcl, tabShed, tabCb, tabRetry, tabTheater, tabFrontier];

  const TAB_STATE_FIELDS = {
    0: ["lam", "retries", "budgetOn"],
    1: ["s", "rhoPct", "fanout"],
    2: ["delay", "gain", "target"],
    3: ["loadMul", "mode"],
    4: ["overload", "priRatio", "mode"],
    5: ["failRate", "state"],
    6: ["retries", "budget", "layers", "pFail"],
    7: ["sel"],
    8: ["scenIdx", "x"],
  };

  PG.boot({
    book: { slug: "sre-control", title: "SRE-Control", siteTitle: "SRE-Control", home: "../" },
    tabs: TABS,
    badges: BADGES,
    stateFields: TAB_STATE_FIELDS,
  });
})();
