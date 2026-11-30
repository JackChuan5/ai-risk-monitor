/* AI Build-out Risk Monitor: renders site/data/*.json with Observable Plot. */
(async function () {
  const files = ["meta", "latest", "history", "signals", "fundamentals", "options", "backtest", "content"];
  const D = {};
  try {
    await Promise.all(files.map(async (f) => {
      const r = await fetch(`data/${f}.json`, { cache: "no-cache" });
      if (!r.ok) throw new Error(`${f}.json: HTTP ${r.status}`);
      D[f] = await r.json();
    }));
  } catch (e) {
    document.getElementById("updated").textContent =
      `Data files could not be loaded (${e.message}). Run "python -m pipeline.build" to generate site/data/.`;
    return;
  }

  // ------------------------------------------------------------------ helpers
  const $ = (s) => document.querySelector(s);
  const css = (v) => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
  const parse = d3.utcParse("%Y-%m-%d");
  const fmt0 = d3.format(".0f"), pct0 = d3.format(".0%"), pct1 = d3.format(".1%");
  const signed = (v, f = fmt0) => (v == null || isNaN(v) ? "n/a" : (v > 0 ? "+" : v < 0 ? "−" : "") + f(Math.abs(v)));
  const SEG_ORDER = Object.keys(D.meta.weights);
  const SEG_COLOR = Object.fromEntries(SEG_ORDER.map((k, i) => [k, `--s${i + 1}`]));
  const label = (k) => D.meta.segment_labels[k];
  const regimeOf = (s) => D.meta.regimes.find((r) => s < r.upper) || D.meta.regimes.at(-1);
  const dates = D.history.dates.map(parse);
  const state = { range: 3 };

  function shapeSVG(key, size = 10) {
    const c = css(`--${key}`), h = size / 2;
    const shapes = {
      calm: `<circle cx="${h}" cy="${h}" r="${h - 0.5}" fill="${c}"/>`,
      normal: `<rect x="0.5" y="0.5" width="${size - 1}" height="${size - 1}" rx="1.5" fill="${c}"/>`,
      elevated: `<path d="M${h} 0.5 L${size - 0.5} ${size - 0.5} L0.5 ${size - 0.5}Z" fill="${c}"/>`,
      stress: `<path d="M${h} 0 L${size} ${h} L${h} ${size} L0 ${h}Z" fill="${c}"/>`,
    };
    return `<svg width="${size}" height="${size}" viewBox="0 0 ${size} ${size}" aria-hidden="true">${shapes[key]}</svg>`;
  }
  const regimeTag = (score) => {
    const r = regimeOf(score);
    return `<span class="regime-tag">${shapeSVG(r.key)}${r.name}</span>`;
  };
  const chgHTML = (v) => {
    if (v == null || isNaN(v)) return "n/a";
    if (Math.abs(v) < 0.5) return "0";
    const cls = v >= 1 ? "chg-up" : v <= -1 ? "chg-down" : "";
    return `<span class="${cls}">${signed(v)}</span>`;
  };
  const rangeStart = () => {
    const end = dates.at(-1);
    return state.range >= 99 ? dates[0] : d3.utcYear.offset(end, -state.range);
  };
  const baseStyle = () => ({ fontFamily: css("--display"), fontSize: "12px", color: css("--ink-2"), background: "transparent", overflow: "visible" });
  const widthOf = (el) => Math.max(280, el.clientWidth || el.parentElement.clientWidth);
  const tipStyle = () => ({ fill: css("--panel"), stroke: css("--rule"), textPadding: 8 });

  // --------------------------------------------------------------- hero text
  const L = D.latest, C = L.composite;
  if (D.meta.mode === "demo") $("#demo-banner").hidden = false;
  const day = (s) => (s ? d3.utcFormat("%b %-d, %Y")(parse(s)) : "n/a");
  const src = D.meta.sources || {};
  const stale = (k) => (src[k] && String(src[k].status || "").startsWith("failed") ? " (today's update failed; last good data shown)" : "");
  $("#updated").innerHTML = `Data as of ${day(L.as_of)}. Page rebuilt ${D.meta.updated_at}.` +
    (src.prices ? `<span class="fresh">Prices through ${day(src.prices.through)}${stale("prices")}, credit spreads through ${day(src.fred?.through)}${stale("fred")}, ` +
      `company filings through the quarter ending ${day(src.sec?.through)}${stale("sec")}, options snapshot ${day(src.options?.through)}${stale("options")}.</span>` : "");
  const reg = regimeOf(C.score);
  $("#headline").innerHTML =
    `AI Risk Index <span class="score">${fmt0(C.score)}</span>` +
    `<span class="regime-word">${shapeSVG(reg.key, 14)} ${reg.name}. ${C.is_max ? `The highest daily reading since ${D.history.dates[0].slice(0, 4)}` :
      `Higher than ${C.pct_rank > 0.99 ? pct1(C.pct_rank) : pct0(C.pct_rank)} of daily readings since ${D.history.dates[0].slice(0, 4)}`}.</span>`;
  $("#reading").innerHTML = L.narrative.map((p) => `<p>${p}</p>`).join("");
  const nNames = new Set(Object.values(D.meta.segments).flatMap((s) => s.tickers)).size;
  $("#validation .rail-head p").textContent =
    `Each day's reading compared with what an equal-weight basket of all ${nNames} AI names did over the next three months.`;

  // ----------------------------------------------------------- value chain
  function drawChainCompact(seg) {
    // Narrow screens: same chain, stacked vertically so text stays readable.
    const W = 340, bw = 274, bh = 66, x0 = 34;
    const ink = css("--ink"), ink2 = css("--ink-2"), ink3 = css("--ink-3"), panel = css("--panel");
    const Y = { funding: 4, hyperscalers: 106, compute: 268, power: 346, neocloud: 424 };
    const node = (k) => {
      const y = Y[k], s = seg[k], r = regimeOf(s.score);
      return `<g class="node" tabindex="0" role="img" aria-label="${s.label}: ${fmt0(s.score)}, ${r.name}, ${signed(s.chg_1w)} this week">
        <rect x="${x0}" y="${y}" width="${bw}" height="${bh}" rx="6" fill="${css(`--${r.key}-tint`)}" stroke="${css(`--${r.key}`)}" stroke-width="1.5"/>
        <text x="${x0 + 12}" y="${y + 20}" font-size="13" font-weight="600" fill="${ink}">${s.label}</text>
        <text x="${x0 + 12}" y="${y + 54}" font-size="28" font-weight="800" fill="${ink}" style="font-stretch:80%">${fmt0(s.score)}</text>
        <g transform="translate(${x0 + 62},${y + 35})">${shapeSVG(r.key, 11)}</g>
        <text x="${x0 + 78}" y="${y + 45}" font-size="13" font-weight="600" fill="${ink}">${r.name}</text>
        <text x="${x0 + 160}" y="${y + 45}" font-size="12" fill="${ink2}">${signed(s.chg_1w)} this week</text>
      </g>`;
    };
    const cx = seg.capex, cr = regimeOf(cx.score), hub = [x0 + bw / 2, 214];
    const arrow = (x1, y1, x2, y2, dash = "") => `<path d="M${x1} ${y1} L${x2} ${y2}" fill="none" stroke="${ink3}" stroke-width="1.5" ${dash} marker-end="url(#arr-c)"/>`;
    const spine = 16;
    $("#chain").innerHTML = `<svg viewBox="0 0 ${W} 494" role="group" aria-label="AI value chain stress map">
      <defs><marker id="arr-c" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0 L10 5 L0 10z" fill="${ink3}"/></marker></defs>
      ${arrow(hub[0], 70, hub[0], 104)}<text x="${hub[0] + 8}" y="92" font-size="12" fill="${ink2}">bonds, leases</text>
      <path d="M${hub[0]} 172 L${hub[0]} 186" stroke="${ink3}" stroke-width="1.5"/>
      <path d="M${hub[0] - 56} 214 L${spine} 214 L${spine} 457" fill="none" stroke="${ink3}" stroke-width="1.5"/>
      ${["compute", "power", "neocloud"].map((k) => arrow(spine, Y[k] + bh / 2, x0 - 2, Y[k] + bh / 2)).join("")}
      <path d="M${x0 + bw} 37 L${W - 4} 37 L${W - 4} 457 L${x0 + bw + 4} 457" fill="none" stroke="${ink3}" stroke-width="1.5" stroke-dasharray="4 3" marker-end="url(#arr-c)"/>
      <text x="${W - 19}" y="252" font-size="11" fill="${ink2}" text-anchor="middle" transform="rotate(90 ${W - 19} 252)" dy="4">junk bonds, private credit</text>
      <g role="img" aria-label="Capex strain: ${fmt0(cx.score)}, ${cr.name}">
        <rect x="${hub[0] - 56}" y="${hub[1] - 27}" width="112" height="54" rx="27" fill="${panel}" stroke="${css(`--${cr.key}`)}" stroke-width="1.5"/>
        <text x="${hub[0]}" y="${hub[1] - 7}" text-anchor="middle" font-size="12" fill="${ink2}">Capex strain</text>
        <text x="${hub[0] - 6}" y="${hub[1] + 17}" text-anchor="middle" font-size="20" font-weight="800" fill="${ink}">${fmt0(cx.score)}</text>
        <g transform="translate(${hub[0] + 14},${hub[1] + 6})">${shapeSVG(cr.key, 11)}</g>
      </g>
      ${["funding", "hyperscalers", "compute", "power", "neocloud"].map(node).join("")}
    </svg>`;
  }

  function drawChain() {
    const seg = Object.fromEntries(L.segments.map((s) => [s.key, s]));
    if ($("#chain").clientWidth < 500) return drawChainCompact(seg);
    const W = 600, H = 392, w = 200, h = 96;
    const nodes = {
      hyperscalers: [20, 148], compute: [380, 16], power: [380, 148], neocloud: [380, 280], funding: [20, 296],
    };
    const ink = css("--ink"), ink2 = css("--ink-2"), ink3 = css("--ink-3"), panel = css("--panel");
    const node = (k) => {
      const [x, y] = nodes[k], s = seg[k], r = regimeOf(s.score);
      const hh = k === "funding" ? 88 : h;
      return `<g class="node" tabindex="0" role="img" aria-label="${s.label}: ${fmt0(s.score)}, ${r.name}">
        <rect x="${x}" y="${y}" width="${w}" height="${hh}" rx="6" fill="${css(`--${r.key}-tint`)}" stroke="${css(`--${r.key}`)}" stroke-width="1.5"/>
        <text x="${x + 14}" y="${y + 24}" font-size="14" font-weight="600" fill="${ink}">${s.label}</text>
        <text x="${x + 14}" y="${y + 64}" font-size="36" font-weight="800" fill="${ink}" style="font-stretch:80%">${fmt0(s.score)}</text>
        <g transform="translate(${x + 72},${y + 46})">${shapeSVG(r.key, 11)}</g>
        <text x="${x + 88}" y="${y + 56}" font-size="13" font-weight="600" fill="${ink}">${r.name}</text>
        <text x="${x + 72}" y="${y + 76}" font-size="12" fill="${ink2}">${signed(s.chg_1w)} this week</text>
      </g>`;
    };
    const cx = seg.capex, cr = regimeOf(cx.score);
    const hub = [300, 196];
    const edge = (x1, y1, x2, y2) => `<path d="M${x1} ${y1} C${(x1 + x2) / 2} ${y1}, ${(x1 + x2) / 2} ${y2}, ${x2} ${y2}" fill="none" stroke="${ink3}" stroke-width="1.5" marker-end="url(#arr)"/>`;
    const svg = `<svg viewBox="0 0 ${W} ${H}" role="group" aria-label="AI value chain stress map">
      <defs><marker id="arr" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0 L10 5 L0 10z" fill="${ink3}"/></marker></defs>
      ${edge(220, hub[1], hub[0] - 58, hub[1]).replace(' marker-end="url(#arr)"', "")}
      ${edge(hub[0] + 58, hub[1], 380, 64)}${edge(hub[0] + 58, hub[1], 380, 196)}${edge(hub[0] + 58, hub[1], 380, 328)}
      <path d="M120 296 L120 ${148 + h + 4}" stroke="${ink3}" stroke-width="1.5" marker-end="url(#arr)"/>
      <text x="128" y="${276}" font-size="12" fill="${ink2}">bonds, leases</text>
      <path d="M220 352 L376 352" stroke="${ink3}" stroke-width="1.5" stroke-dasharray="4 3" marker-end="url(#arr)"/>
      <text x="230" y="344" font-size="12" fill="${ink2}">junk bonds, private credit</text>
      <g role="img" aria-label="Capex strain: ${fmt0(cx.score)}, ${cr.name}">
        <rect x="${hub[0] - 58}" y="${hub[1] - 30}" width="116" height="60" rx="30" fill="${panel}" stroke="${css(`--${cr.key}`)}" stroke-width="1.5"/>
        <text x="${hub[0]}" y="${hub[1] - 8}" text-anchor="middle" font-size="12" fill="${ink2}">Capex strain</text>
        <text x="${hub[0] - 6}" y="${hub[1] + 18}" text-anchor="middle" font-size="22" font-weight="800" fill="${ink}">${fmt0(cx.score)}</text>
        <g transform="translate(${hub[0] + 16},${hub[1] + 6})">${shapeSVG(cr.key, 11)}</g>
      </g>
      ${["hyperscalers", "compute", "power", "neocloud", "funding"].map(node).join("")}
    </svg>`;
    $("#chain").innerHTML = svg;
  }

  // -------------------------------------------------------- segment table
  function sparkline(values, colorVar) {
    const v = values.slice(-252), w = 120, h = 28;
    const x = d3.scaleLinear([0, v.length - 1], [1, w - 3]), y = d3.scaleLinear([0, 100], [h - 2, 2]);
    const line = d3.line().defined((d) => d != null).x((_, i) => x(i)).y((d) => y(d));
    const last = v.at(-1);
    return `<svg width="${w}" height="${h}" aria-hidden="true">
      <line x1="0" x2="${w}" y1="${y(50)}" y2="${y(50)}" stroke="${css("--rule")}" stroke-dasharray="2 2"/>
      <path d="${line(v)}" fill="none" stroke="${css(colorVar)}" stroke-width="1.5"/>
      ${last != null ? `<circle cx="${x(v.length - 1)}" cy="${y(last)}" r="2.5" fill="${css(colorVar)}"/>` : ""}</svg>`;
  }
  function drawTable() {
    const tb = $("#seg-table tbody");
    tb.innerHTML = "";
    for (const s of L.segments) {
      const r = regimeOf(s.score);
      const tickers = s.tickers.length ? s.tickers.join(", ") : s.key === "funding" ? "IG, HY and Baa spreads, real yields, VXN" : "SEC 10-Q/10-K data";
      const row = document.createElement("tr");
      row.className = "seg-row";
      row.tabIndex = 0;
      row.setAttribute("aria-expanded", "false");
      row.innerHTML = `
        <td><div class="seg-name"><span class="key" style="background:${css(SEG_COLOR[s.key])}"></span><div>${s.label}<span class="tickers">${tickers}</span></div></div></td>
        <td class="num hide-sm">${pct0(s.weight)}</td>
        <td><div class="scorebar"><span class="val">${s.score == null ? "n/a" : fmt0(s.score)}</span><span class="track"><span class="fill" style="width:${s.score ?? 0}%;background:${css(`--${r.key}`)}"></span><span class="mid"></span></span></div></td>
        <td>${s.score == null ? "n/a" : regimeTag(s.score)}</td>
        <td class="num">${chgHTML(s.chg_1w)}</td><td class="num hide-sm">${chgHTML(s.chg_1m)}</td>
        <td class="driver">${s.driver_label ? `<span class="lg">${s.driver_label}</span><span class="sm">${s.driver_short}</span>: <strong>${s.driver_value}</strong> <span class="z">(${signed(s.driver_z, d3.format(".1f"))}σ)</span>` : "n/a"}</td>
        <td class="hide-sm">${sparkline(D.history.segments[s.key], SEG_COLOR[s.key])}</td>`;
      const det = document.createElement("tr");
      det.className = "seg-detail";
      det.hidden = true;
      const blurb = D.meta.segments[s.key]?.blurb ||
        (s.key === "funding" ? "The credit markets that fund the build-out, plus the rates and volatility backdrop."
          : "Whether the hyperscalers' spending is outrunning the cash their businesses generate.");
      det.innerHTML = `<td colspan="8"><div class="inner"><p class="blurb">${blurb}</p>
        <table class="sig-table"><thead><tr><th>Signal</th><th class="num">Latest</th><th class="num">z-score</th></tr></thead><tbody>
        ${s.signals.map((g) => `<tr><td>${g.label}</td><td class="num">${g.value}</td><td class="num">${g.z == null ? "n/a" : signed(g.z, d3.format(".2f"))}</td></tr>`).join("")}
        </tbody></table></div></td>`;
      const toggle = () => { det.hidden = !det.hidden; row.setAttribute("aria-expanded", String(!det.hidden)); };
      row.addEventListener("click", toggle);
      row.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggle(); } });
      tb.append(row, det);
    }
  }

  // ------------------------------------------------------ composite chart
  function seriesFrom(arr, start) {
    return dates.map((d, i) => ({ date: d, v: arr[i] })).filter((d) => d.v != null && d.date >= start);
  }
  function regimeBands(x1, x2) {
    let lo = 0;
    return D.meta.regimes.map((r) => {
      const b = Plot.rect([0], { x1, x2, y1: lo, y2: Math.min(r.upper, 100), fill: css(`--${r.key}-tint`) });
      lo = r.upper;
      return b;
    });
  }
  function drawComposite() {
    const el = $("#chart-composite");
    const start = rangeStart();
    const data = seriesFrom(D.history.composite, start);
    const x1 = data[0].date, x2 = data.at(-1).date;
    const ev = D.history.events.map((e) => ({ date: parse(e.date), label: e.label })).filter((e) => e.date >= x1);
    const last = data.at(-1);
    // Greedy label placement: each event label goes on the first row where it doesn't overlap.
    const W = widthOf(el), mL = 36, mR = 70;
    const xs = d3.scaleUtc([x1, x2], [mL, W - mR]);
    const rowEnds = [];
    for (const e of ev) {
      const x0 = xs(e.date) + 4, w = e.label.length * 6.1 + 6;
      let row = rowEnds.findIndex((end) => end < x0);
      if (row < 0) { row = rowEnds.length; rowEnds.push(0); }
      rowEnds[row] = x0 + w;
      e.row = row;
      e.anchor = x0 + w > W ? "end" : "start";  // flip labels that would run off the right edge
    }
    const nRows = Math.max(1, rowEnds.length), mTop = 10 + nRows * 15;
    const regLabels = []; let lo = 0;
    for (const r of D.meta.regimes) { regLabels.push({ y: (lo + Math.min(r.upper, 100)) / 2, t: r.name }); lo = r.upper; }
    el.replaceChildren(Plot.plot({
      width: W, height: 310 + mTop, marginLeft: mL, marginRight: mR, marginTop: mTop, style: baseStyle(),
      x: { type: "utc", label: null }, y: { domain: [0, 100], label: null, ticks: [0, 40, 60, 75, 100] },
      marks: [
        ...regimeBands(x1, x2),
        Plot.text(regLabels, { x: x1, y: "y", text: "t", dx: 6, textAnchor: "start", fill: css("--ink-3"), fontSize: 11 }),
        Plot.ruleX(ev, { x: "date", y1: 0, y2: 100, stroke: css("--ink-3"), strokeDasharray: "3 3" }),
        ...d3.range(nRows).flatMap((row) => ["start", "end"].map((anchor) => Plot.text(ev.filter((e) => e.row === row && e.anchor === anchor),
          { x: "date", y: 100, text: "label", dx: anchor === "start" ? 4 : -4, dy: -6 - row * 15, lineAnchor: "bottom", textAnchor: anchor, fill: css("--ink-2"), fontSize: 11 }))),
        Plot.lineY(data, { x: "date", y: "v", stroke: css("--ink"), strokeWidth: 2 }),
        Plot.dot([last], { x: "date", y: "v", r: 4.5, fill: css("--ink"), stroke: css("--panel"), strokeWidth: 2 }),
        Plot.text([last], { x: "date", y: "v", text: (d) => fmt0(d.v), dx: 10, textAnchor: "start", fontWeight: 700, fontSize: 14, fill: css("--ink") }),
        Plot.ruleX(data, Plot.pointerX({ x: "date", stroke: css("--ink-3") })),
        Plot.dot(data, Plot.pointerX({ x: "date", y: "v", r: 4, fill: css("--ink"), stroke: css("--panel"), strokeWidth: 2 })),
        Plot.tip(data, Plot.pointerX({ x: "date", y: "v", ...tipStyle(),
          title: (d) => `${d3.utcFormat("%b %d, %Y")(d.date)}\nAI Risk Index ${fmt0(d.v)} (${regimeOf(d.v).name})` })),
      ],
    }));
  }
  function drawMultiples() {
    const el = $("#chart-multiples");
    el.innerHTML = "";
    const start = rangeStart();
    for (const k of SEG_ORDER) {
      const data = seriesFrom(D.history.segments[k], start);
      const box = document.createElement("div");
      const last = data.at(-1);
      box.innerHTML = `<p class="m-title">${label(k)} <span>${last ? fmt0(last.v) : "n/a"}</span></p>`;
      el.append(box);
      if (!data.length) continue;
      box.append(Plot.plot({
        width: Math.max(200, box.clientWidth), height: 120, marginLeft: 26, marginRight: 8, marginTop: 6, marginBottom: 22,
        style: baseStyle(), x: { type: "utc", label: null, ticks: 3 }, y: { domain: [0, 100], ticks: [0, 50, 100], label: null },
        marks: [
          Plot.ruleY([50], { stroke: css("--rule"), strokeDasharray: "2 2" }),
          Plot.lineY(data, { x: "date", y: "v", stroke: css(SEG_COLOR[k]), strokeWidth: 1.6 }),
          Plot.ruleX(data, Plot.pointerX({ x: "date", stroke: css("--ink-3") })),
          Plot.tip(data, Plot.pointerX({ x: "date", y: "v", ...tipStyle(), title: (d) => `${d3.utcFormat("%b %d, %Y")(d.date)}\n${label(k)} ${fmt0(d.v)}` })),
        ],
      }));
    }
  }

  // ------------------------------------------------------------- heatmap
  function drawHeatmap() {
    const el = $("#chart-heatmap");
    el.innerHTML = "";
    const S = D.signals, sd = S.dates.map(parse);
    // one column per week: take every 5th trading day counting back from the latest
    const idx = [];
    for (let i = sd.length - 1; i >= 0 && idx.length < 104; i -= 5) idx.unshift(i);
    const legend = document.createElement("div");
    el.append(legend);
    const W = widthOf(el);
    const color = { type: "linear", domain: [-3, 0, 3], range: [css("--div-neg"), css("--div-mid"), css("--div-pos")], clamp: true };
    SEG_ORDER.forEach((seg, si) => {
      const cells = [];
      const short = (S.short || S.labels)[seg];
      for (const [k, lab] of Object.entries(S.labels[seg])) {
        for (const i of idx) cells.push({ date: sd[i], sig: short[k], long: lab, z: S.z[seg][k][i] });
      }
      const head = document.createElement("p");
      head.className = "chart-title";
      head.style.marginTop = si ? "14px" : "0";
      head.textContent = label(seg);
      el.append(head);
      const last = si === SEG_ORDER.length - 1;
      el.append(Plot.plot({
        width: W, height: Object.keys(S.labels[seg]).length * 18 + (last ? 26 : 2), marginLeft: W < 520 ? 96 : 118, marginRight: 4, marginTop: 0, marginBottom: last ? 24 : 0,
        style: baseStyle(), color,
        x: { type: "band", label: null, axis: last ? "bottom" : null, padding: 0.05,
             ticks: idx.filter((_, j) => j % (W < 520 ? 26 : 13) === 0).map((i) => sd[i]), tickFormat: d3.utcFormat(W < 520 ? "%b %y" : "%b %Y") },
        y: { label: null, domain: Object.values(short) },
        marks: [
          Plot.cell(cells.filter((c) => c.z != null), { x: "date", y: "sig", fill: "z", inset: 0.5, rx: 1 }),
          Plot.tip(cells, Plot.pointer({ x: "date", y: "sig", ...tipStyle(),
            title: (d) => `${d.long}\nWeek of ${d3.utcFormat("%b %d, %Y")(d.date)}\nz = ${d.z == null ? "n/a" : d3.format("+.2f")(d.z)}` })),
        ],
      }));
    });
    legend.append(Plot.legend({ color: { ...color, label: "z-score (+ = more stress)" }, width: 280, style: baseStyle() }));
  }

  // -------------------------------------------------------------- credit
  function lineChart(el, data, opts) {
    el.innerHTML = opts.title ? `<p class="chart-title">${opts.title}</p>` : "";
    const last = data.at(-1);
    el.append(Plot.plot({
      width: widthOf(el), height: opts.height || 170, marginLeft: 44, marginRight: 56, marginTop: 8, style: baseStyle(),
      x: { type: "utc", label: null, ticks: opts.ticks || 6, domain: opts.xDomain }, y: { label: null, grid: true, tickFormat: opts.yFmt, domain: opts.domain, nice: true },
      marks: [
        ...(opts.rule != null ? [Plot.ruleY([opts.rule], { stroke: css("--ink-3") })] : []),
        opts.area ? Plot.areaY(data, { x: "date", y: "v", fill: css(opts.color), fillOpacity: 0.25 }) : null,
        Plot.lineY(data, { x: "date", y: "v", stroke: css(opts.color), strokeWidth: 2 }),
        Plot.text([last], { x: "date", y: "v", text: (d) => opts.valFmt(d.v), dx: 8, textAnchor: "start", fontWeight: 700, fill: css("--ink") }),
        Plot.ruleX(data, Plot.pointerX({ x: "date", stroke: css("--ink-3") })),
        Plot.tip(data, Plot.pointerX({ x: "date", y: "v", ...tipStyle(), title: (d) => `${d3.utcFormat("%b %d, %Y")(d.date)}\n${opts.name} ${opts.valFmt(d.v)}` })),
      ].filter(Boolean),
    }));
    if (opts.note) el.insertAdjacentHTML("beforeend", `<p class="chart-note">${opts.note}</p>`);
  }
  function drawCredit() {
    const start = rangeStart(), H = D.history;
    lineChart($("#chart-dd"), seriesFrom(H.ai_drawdown, start), { title: "AI basket, drawdown from its running high", name: "Drawdown",
      color: "--s1", area: true, yFmt: pct0, valFmt: pct1, rule: 0, height: 190 });
    const firstDate = (arr) => { const i = arr.findIndex((v) => v != null); return i < 0 ? null : D.history.dates[i]; };
    const iceStart = firstDate(H.ig_oas);
    const iceNote = iceStart && parse(iceStart) > start ? `FRED serves this ICE BofA series from ${day(iceStart)}; the pipeline keeps everything it has downloaded, so the history grows from here.` : null;
    const xDom = [start < dates[0] ? dates[0] : start, dates.at(-1)];
    lineChart($("#chart-ig"), seriesFrom(H.ig_oas, start), { title: "Investment-grade spread (ICE BofA OAS, bp)", name: "IG OAS", color: "--ink", valFmt: (v) => `${fmt0(v)}bp`, xDomain: xDom, note: iceNote, ticks: 4 });
    lineChart($("#chart-hy"), seriesFrom(H.hy_oas, start), { title: "High-yield spread (ICE BofA OAS, bp)", name: "HY OAS", color: "--ink", valFmt: (v) => `${fmt0(v)}bp`, xDomain: xDom, ticks: 4 });
    if (H.baa_spread) lineChart($("#chart-baa"), seriesFrom(H.baa_spread, start), { title: "Moody's Baa corporate yield minus 10y Treasury (bp)", name: "Baa spread", color: "--ink", valFmt: (v) => `${fmt0(v)}bp`, ticks: 4,
      note: "A longer-history credit gauge (FRED carries it back decades). It stands in for the ICE spreads in the index only before they have enough history." });
    const prem = dates.map((d, i) => ({ date: d, v: H.vxn[i] != null && H.vix[i] != null ? H.vxn[i] - H.vix[i] : null })).filter((d) => d.v != null && d.date >= start);
    lineChart($("#chart-vxn"), prem, { title: "Tech volatility premium: VXN minus VIX (points)", name: "VXN − VIX", ticks: 4,
      color: "--s2", valFmt: d3.format(".1f"), rule: 0, note: "Nasdaq-100 implied vol minus S&P 500 implied vol. When it is wide, investors are paying up specifically to hedge the AI-heavy index." });
  }

  // --------------------------------------------------------------- capex
  function drawCapex() {
    const A = D.fundamentals.aggregate;
    const ad = A.dates.map(parse);
    const long = ad.flatMap((d, i) => [{ date: d, v: A.capex[i], s: "Capex" }, { date: d, v: A.ocf[i], s: "Operating cash flow" }]).filter((d) => d.v != null);
    const el = $("#chart-capex");
    const colors = { Capex: css("--s2"), "Operating cash flow": css("--s1") };
    el.innerHTML = `<p class="chart-title">Capex vs operating cash flow, TTM ($bn)</p>
      <div class="legend"><span><i style="background:${colors["Operating cash flow"]}"></i>Operating cash flow</span><span><i style="background:${colors.Capex}"></i>Capex</span></div>`;
    const lasts = ["Capex", "Operating cash flow"].map((s) => long.filter((d) => d.s === s).at(-1));
    const yMax = d3.max(long, (d) => d.v);
    const close = lasts[0] && lasts[1] && Math.abs(lasts[0].v - lasts[1].v) < yMax * 0.07;
    const endLabel = (s, dy) => Plot.text(lasts.filter((d) => d && d.s === s), { x: "date", y: "v", text: (d) => `$${fmt0(d.v)}bn`, dx: 8, dy, textAnchor: "start", fontWeight: 700, fill: css("--ink") });
    const capexBelow = close && lasts[0].v <= lasts[1].v;
    el.append(Plot.plot({
      width: widthOf(el), height: 230, marginLeft: 44, marginRight: 64, style: baseStyle(),
      x: { type: "utc", label: null, ticks: 5 }, y: { label: null, grid: true }, color: { domain: Object.keys(colors), range: Object.values(colors) },
      marks: [
        Plot.lineY(long, { x: "date", y: "v", stroke: "s", strokeWidth: 2 }),
        Plot.dot(long, { x: "date", y: "v", fill: "s", r: 2 }),
        endLabel("Capex", close ? (capexBelow ? 8 : -8) : 0),
        endLabel("Operating cash flow", close ? (capexBelow ? -8 : 8) : 0),
        Plot.tip(long, Plot.pointer({ x: "date", y: "v", ...tipStyle(), title: (d) => `${d3.utcFormat("%b %Y")(d.date)}\n${d.s}: $${fmt0(d.v)}bn` })),
      ],
    }));
    const ratio = ad.map((d, i) => ({ date: d, v: A.capex_to_ocf[i] })).filter((d) => d.v != null);
    lineChart($("#chart-ratio"), ratio, { title: "Capex as a share of operating cash flow", name: "Capex / OCF", color: "--s2", yFmt: pct0, valFmt: pct0, rule: 1,
      height: 230, ticks: 5, note: "Above 100%, the five companies together spend more on capex than their businesses generate in cash; the rest comes from balance sheets and debt." });

    const rows = D.fundamentals.companies || [];
    const money = (v) => (v == null ? "n/a" : `$${fmt0(v)}bn`);
    $("#capex-table").innerHTML = `<caption class="sr-only">Latest trailing-twelve-month capex, operating cash flow and debt by company</caption><thead><tr><th scope="col">Company</th><th scope="col" class="hide-sm">Latest quarter</th><th scope="col" class="num">Capex TTM</th><th scope="col" class="num">OCF TTM</th><th scope="col" class="num">Capex / OCF</th><th scope="col" class="num hide-sm">Debt</th><th scope="col" class="num">Debt YoY</th></tr></thead><tbody>` +
      rows.map((r) => `<tr><td><strong>${r.ticker}</strong></td><td class="hide-sm">${day(r.quarter_end)}</td><td class="num">${money(r.capex)}</td><td class="num">${money(r.ocf)}</td><td class="num">${r.capex_to_ocf == null ? "n/a" : pct0(r.capex_to_ocf)}</td><td class="num hide-sm">${money(r.debt)}</td><td class="num">${r.debt_yoy != null ? signed(r.debt_yoy * 100) + "%" : "n/a"}</td></tr>`).join("") + "</tbody>";
    $("#capex-note").textContent = `Capex is purchases of property and equipment from the cash-flow statement (gross, before finance leases). Debt is long-term debt as tagged in each filing. ` +
      `Fiscal quarters are mapped to the calendar quarter they end in (Oracle's ends in Aug, Nov, Feb and May), and each quarter enters the index ${D.fundamentals.filing_lag_days} days after it closes.`;
  }

  // ------------------------------------------------------------- options
  function drawOptions() {
    const O = D.options;
    if (!O.latest || !O.latest.length) {
      $("#chart-iv").innerHTML = `<p class="chart-note">No option snapshot yet. The first scheduled run records one, and a history builds up from there.</p>`;
      return;
    }
    const lastQuotes = O.latest.some((r) => r.quotes === "last");
    $("#options-note").textContent = `About 30-day at-the-money implied volatility compared with the last 21 days of realised volatility. Snapshot from ${day(O.as_of)}. ` +
      `Free data sources have no option history, so the pipeline records one snapshot per run: ${O.days_of_history} day${O.days_of_history === 1 ? "" : "s"} recorded so far, starting ${day(O.first_date || O.as_of)}.` +
      (lastQuotes ? " This snapshot was taken while the market was closed, so some implied vols come from last trades and are noisier than usual." : "");
    const rows = O.latest.filter((r) => r.atm_iv != null).sort((a, b) => b.atm_iv - a.atm_iv);
    const el = $("#chart-iv");
    const cIV = css("--s1"), cRV = css("--s2");
    el.innerHTML = `<p class="chart-title">Implied vs realised volatility</p><div class="legend"><span><i class="dot" style="background:${cIV}"></i>Implied (30d ATM)</span><span><i class="dot" style="background:${cRV}"></i>Realised (21d)</span></div>`;
    const long = rows.flatMap((r) => [{ t: r.ticker, v: r.atm_iv, s: "Implied" }, { t: r.ticker, v: r.rv21, s: "Realised" }]).filter((d) => d.v != null);
    el.append(Plot.plot({
      width: widthOf(el), height: rows.length * 26 + 40, marginLeft: 52, marginRight: 40, style: baseStyle(),
      x: { label: null, grid: true, tickFormat: pct0, nice: true }, y: { label: null, domain: rows.map((r) => r.ticker) },
      color: { domain: ["Implied", "Realised"], range: [cIV, cRV] },
      marks: [
        Plot.link(rows.filter((r) => r.rv21 != null), { x1: "rv21", x2: "atm_iv", y1: "ticker", y2: "ticker", stroke: css("--rule"), strokeWidth: 3 }),
        Plot.dot(long, { x: "v", y: "t", fill: "s", r: 5, stroke: css("--panel"), strokeWidth: 2 }),
        Plot.tip(long, Plot.pointer({ x: "v", y: "t", ...tipStyle(), title: (d) => `${d.t}\n${d.s}: ${pct1(d.v)}` })),
      ],
    }));
    const f = (v, g = pct1) => (v == null ? "n/a" : g(v));
    $("#options-table").innerHTML = `<thead><tr><th scope="col">Ticker</th><th scope="col" class="hide-sm">Expiry</th><th scope="col" class="num">Implied vol</th><th scope="col" class="num">Realised 21d</th><th scope="col" class="num">IV − RV</th><th scope="col" class="num">25Δ put skew</th><th scope="col" class="num hide-sm">Straddle-implied move</th></tr></thead><tbody>` +
      rows.map((r) => `<tr><td><strong>${r.ticker}</strong></td><td class="hide-sm">${r.expiry || "n/a"}${r.days ? ` (${r.days}d)` : ""}</td><td class="num">${f(r.atm_iv)}</td><td class="num">${f(r.rv21)}</td><td class="num">${r.iv_rv == null ? "n/a" : signed(r.iv_rv * 100, d3.format(".1f")) + " pts"}</td><td class="num">${r.put25_skew == null ? "n/a" : signed(r.put25_skew * 100, d3.format(".1f")) + " pts"}</td><td class="num hide-sm">±${f(r.implied_move)}</td></tr>`).join("") + "</tbody>";
  }

  // ------------------------------------------------------------ backtest
  function drawBacktest() {
    const B = D.backtest;
    if (!B.buckets || !B.buckets.length) { $("#chart-bt").innerHTML = `<p class="chart-note">Not enough history yet.</p>`; return; }
    const keys = D.meta.regimes.map((r) => r.key);
    const bk = B.buckets.map((b, i) => ({ ...b, key: b.key || keys[i] })).filter((b) => b.days > 0);
    const ddTxt = pct0(B.dd_threshold ?? 0.15);
    const el = $("#chart-bt");
    el.innerHTML = `<p class="chart-title">Chance the AI basket falls more than ${ddTxt} from its peak within the next 3 months, by regime on the day</p>
      <div class="legend"><span><i style="background:none;border-top:2px dashed ${css("--ink")};height:0"></i>All days: ${pct0(B.stats.base_p_dd15)}</span></div>`;
    const bw = Math.min(widthOf(el), 720);
    el.append(Plot.plot({
      width: bw, height: 240, marginLeft: 44, marginTop: 16, style: baseStyle(),
      x: { label: null, domain: bk.map((b) => b.bucket), padding: 0.35, tickFormat: bw < 520 ? (b) => b.split(" ")[0] : undefined }, y: { label: null, domain: [0, 1], tickFormat: pct0, grid: true },
      marks: [
        Plot.barY(bk, { x: "bucket", y: "p_dd15", fill: (d) => css(`--${d.key}`), rx: 4, insetBottom: 0 }),
        Plot.text(bk, { x: "bucket", y: "p_dd15", text: (d) => pct0(d.p_dd15), dy: -9, fontWeight: 700, fill: css("--ink") }),
        Plot.ruleY([B.stats.base_p_dd15], { stroke: css("--ink"), strokeDasharray: "4 3" }),
        Plot.ruleY([0], { stroke: css("--ink-3") }),
        Plot.tip(bk, Plot.pointer({ x: "bucket", y: "p_dd15", ...tipStyle(), title: (d) => `${d.bucket}\n${d.days} days\nP(drawdown > ${ddTxt}) ${pct0(d.p_dd15)}` })),
      ],
    }));
    $("#bt-table").innerHTML = `<thead><tr><th>Regime on the day</th><th class="num">Days</th><th class="num">Avg next-3m return</th><th class="num">Avg next-3m volatility</th><th class="num">Avg next-3m max drawdown</th><th class="num">P(drawdown > ${ddTxt})</th></tr></thead><tbody>` +
      B.buckets.map((b) => b.days ? `<tr><td>${b.bucket}</td><td class="num">${b.days}</td><td class="num">${signed(b.fwd_ret * 100, d3.format(".1f"))}%</td><td class="num">${pct0(b.fwd_vol)}</td><td class="num">${pct1(b.fwd_mdd)}</td><td class="num">${pct0(b.p_dd15)}</td></tr>` : `<tr><td>${b.bucket}</td><td class="num">0</td><td colspan="4">No days in this regime</td></tr>`).join("") + "</tbody>";
    const s = B.stats, r2 = d3.format(".2f");
    $("#bt-text").innerHTML = `<p>Sample: ${B.n.toLocaleString()} trading days, ${day(B.start)} to ${day(B.end)} (the most recent three months have no complete forward window yet). Spearman rank correlations between the index and what the basket did next: realised volatility ${r2(s.spearman_fwd_vol)}, max drawdown ${r2(s.spearman_fwd_mdd)}, return ${r2(s.spearman_fwd_ret)}.</p>
      ${(B.reading || []).map((p) => `<p>${p}</p>`).join("")}
      <h3>Limits of this test</h3>
      <ul>
        <li>The three-month forward windows overlap, so neighbouring days are not independent and the effective sample is far smaller than the day count.</li>
        <li>There are only a handful of distinct stress episodes since ${B.start.slice(0, 4)}, so one episode can move these numbers a lot.</li>
        <li>The 19 stocks were chosen with hindsight about which companies became AI names (survivorship and selection bias), which flatters the basket's history.</li>
      </ul>
      <p>Every z-score uses only data available on the day, and filings enter only after a ${D.meta.filing_lag_days}-day lag, so there is no look-ahead in the index itself.</p>`;
  }

  // -------------------------------------------------------- thesis, method
  function drawText() {
    $("#thesis-body").innerHTML = D.content.thesis || "<p>Thesis coming soon.</p>";
    const S = D.signals.labels, W = D.meta.weights;
    const sigList = (seg) => Object.values(S[seg]).join("; ");
    const fromConfig = "The table below is generated from the pipeline's configuration file, so it always matches what the index actually uses.";
    $("#method-body").innerHTML = `
      <h3>How the index is built</h3>
      <p>Each equity component is an equal-weight basket of its stocks, rebalanced daily. For every component I compute a handful of stress signals. Each raw signal is converted to a z-score against its own trailing three years (${D.meta.z_window} trading days, at least one year required), signed so that a positive value means more stress, and clipped at ±3. A component's z-score is the average of its signals; its score is that z-score mapped through the normal distribution, so 50 means "average for the last three years" and 84 means about one standard deviation above it. The composite is the weighted average of component z-scores, mapped the same way.</p>
      <p>${fromConfig}</p>
      <div class="table-scroll"><table><thead><tr><th scope="col">Component</th><th scope="col">Weight</th><th scope="col">Inputs</th><th scope="col">Signals</th></tr></thead><tbody>
      ${SEG_ORDER.map((k) => `<tr><td>${label(k)}</td><td>${pct0(W[k])}</td><td>${D.meta.segments[k] ? D.meta.segments[k].tickers.join(", ") : k === "funding" ? "FRED" : "SEC XBRL"}</td><td>${sigList(k)}</td></tr>`).join("")}
      </tbody></table></div>
      <p>Regimes: ${D.meta.regimes.map((r, i, a) => i === 0 ? `${r.name} below ${r.upper}` : r.upper > 100 ? `${r.name} ${a[i - 1].upper} and above` : `${r.name} ${a[i - 1].upper}–${r.upper}`).join(", ")}. Quarterly fundamentals are lagged ${D.meta.filing_lag_days} days after quarter end before they enter the index, so the index only uses numbers that had actually been published. If a component has no data on a day, the remaining weights are rescaled to sum to one.</p>
      <p>FRED only serves the ICE BofA spread series (IG, HY, BBB) from late 2023, so those three signals start counting about a year later, once they have ${D.meta.z_min_periods} observations. Until then, Moody's Baa spread (which FRED carries back decades) stands in as the Funding component's credit-spread signal; it drops out as soon as the ICE investment-grade spread has a z-score. FRED data is used with a one-day lag, because each day's spreads are published the next morning.</p>
      <h3>Why these signals</h3>
      <p>Drawdown and relative strength capture how much the market has already repriced a segment. Realised volatility and average pairwise correlation capture how it is trading: when every stock in a basket moves together, investors are selling "AI" as one trade rather than distinguishing between companies. Breadth shows whether weakness is broad or concentrated in a few names. Credit spreads, the HY–IG gap and real yields measure the cost of financing the build-out, and the VXN–VIX gap measures how much more investors pay to hedge tech than the broad market. Capex relative to operating cash flow and debt growth measure how far spending has run ahead of internally generated cash.</p>
      <h3>Data</h3>
      <ul>
        <li>Prices and option chains: Yahoo Finance via <code>yfinance</code> (adjusted close; option snapshots are recorded daily because free historical chains are not available).</li>
        <li>Credit spreads, Treasury and TIPS yields, VIX and VXN: FRED, Federal Reserve Bank of St. Louis (${Object.keys(D.meta.fred_series).join(", ")}).</li>
        <li>Capex, operating cash flow and long-term debt: SEC EDGAR XBRL company facts, converted from year-to-date filings to trailing twelve months.</li>
      </ul>
      <p>A GitHub Actions job runs the Python pipeline every weekday after the US close, rebuilds every number and chart on this page, and redeploys it. If a source is down, the last good data is kept and the date at the top of the page shows how fresh it is.</p>
      <h3>Limitations</h3>
      <p>The baskets are hand-picked and fixed, which introduces survivorship and selection bias. Some names (CoreWeave, Nebius, GE Vernova) have short trading histories, so early readings for their components rely on fewer stocks. Broad credit indices are an imperfect proxy for AI-specific credit; issuer-level bond spreads and CDS would be better but are not freely available. Weights are judgement calls, not fitted, which keeps the index from being over-tuned to a short history.</p>`;
  }

  // ----------------------------------------------------------------- run
  function drawRanged() { drawComposite(); drawMultiples(); drawCredit(); }
  function drawAll() { drawChain(); drawTable(); drawRanged(); drawHeatmap(); drawCapex(); drawOptions(); drawBacktest(); }
  drawText();
  drawAll();
  let repoUrl = D.meta.repo_url;
  if (!repoUrl && location.hostname.endsWith("github.io")) {
    const repo = location.pathname.split("/").filter(Boolean)[0];
    repoUrl = `https://github.com/${location.hostname.split(".")[0]}/${repo || location.hostname}`;
  }
  if (repoUrl) $("#repo-link").href = repoUrl;
  else $("#repo-link").replaceWith(document.createTextNode("GitHub"));

  $("#range").addEventListener("click", (e) => {
    const b = e.target.closest("button[data-range]");
    if (!b) return;
    state.range = +b.dataset.range;
    for (const x of $("#range").querySelectorAll("button")) x.setAttribute("aria-pressed", String(x === b));
    drawRanged();
  });
  let t;
  let lastW = window.innerWidth;
  window.addEventListener("resize", () => {
    if (Math.abs(window.innerWidth - lastW) < 20) return;
    lastW = window.innerWidth;
    clearTimeout(t); t = setTimeout(drawAll, 200);
  });
  window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", drawAll);
})();
