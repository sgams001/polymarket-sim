(function () {
  "use strict";

  var MODELS = {
    "4plus25": {
      kind: "goals",
      title: "4+ 大2.5 · 买价 0.70–0.80",
      desc: "TTG4 4+ strict/core 信号 · 全场大 2.5 · 开球前 T-30..T-24 锁价 · TTG4 单场页赛果结算"
    },
    "ruleliq": {
      kind: "goals",
      title: "规则·流动 · 大 2.5",
      desc: "p2.5 0.70–0.90 · p3.5≥0.50 · p2.5−p3.5 差 0.05–0.35 · 价差≤0.03 · 深度≥10 · 流动性≥2000 · 不限联赛 · PM 结算优先，feed 兜底"
    },
    "fav": {
      kind: "fav",
      title: "热门 FLB · 1X2 热门 YES",
      desc: "热门端买价 0.45–0.85 · 全联赛参考板 · 开球前 T-30..T-24 锁价 · 持有到结算 · PM 结算优先，feed 兜底"
    },
    "fav_dir": {
      kind: "fav",
      title: "热门 FLB · 方向优选",
      desc: "主队热门买价 0.55–<0.65 · 客队强热门买价 ≥0.65（且 ≤0.85） · 全联赛参考板 · 开球前 T-30..T-24 锁价 · 持有到结算 · PM 结算优先，feed 兜底"
    }
  };

  var STATUS = { pending: "待结算", won: "赢", lost: "输", void: "走水" };
  var active = "4plus25";
  var requestSeq = 0;
  var errorBox = null;

  function $(id) { return document.getElementById(id); }

  function el(tag, cls, text) {
    var node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text instanceof Node) node.append(text);
    else if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function fmtTime(iso) {
    if (!iso) return "-";
    var date = new Date(iso);
    if (Number.isNaN(date.getTime())) return "-";
    return new Intl.DateTimeFormat("zh-CN", {
      timeZone: "Asia/Shanghai",
      month: "2-digit", day: "2-digit",
      hour: "2-digit", minute: "2-digit", hour12: false
    }).format(date);
  }

  function pct(x) { return x === null || x === undefined ? "-" : (Number(x) * 100).toFixed(1) + "%"; }
  function money(x) { return x === null || x === undefined ? "-" : Number(x).toFixed(2); }
  function pnlFmt(x) {
    if (x === null || x === undefined) return "-";
    var v = Number(x);
    return (v > 0 ? "+" : "") + v.toFixed(2);
  }
  function pnlClass(x) { return x > 0 ? "pos" : x < 0 ? "neg" : ""; }
  function setPnlClass(node, x) {
    if (x > 0) node.classList.add("pos");
    else if (x < 0) node.classList.add("neg");
  }

  function showError(message) {
    if (!errorBox) {
      errorBox = el("div", "error-box");
      errorBox.id = "error-box";
      $("summary").before(errorBox);
    }
    errorBox.hidden = false;
    errorBox.textContent = message;
  }
  function clearError() { if (errorBox) errorBox.hidden = true; }

  function emptyRow(tbody, span, text) {
    var tr = el("tr");
    var td = el("td", "empty", text || "暂无数据");
    td.colSpan = span;
    tr.append(td);
    tbody.append(tr);
  }

  function card(label, value, sub, valueCls) {
    var box = el("div", "card");
    box.append(el("p", "card-label", label));
    box.append(el("p", "card-value " + (valueCls || ""), value));
    if (sub) box.append(el("p", "card-sub", sub));
    return box;
  }

  function renderSummary(total) {
    var root = $("summary");
    root.replaceChildren();
    root.append(card("胜率", pct(total.win_rate), total.won + " 胜 / " + total.lost + " 负" + (total.void ? " · 走 " + total.void : "")));
    root.append(card("盈亏", pnlFmt(total.pnl), "投入 " + money(total.staked), pnlClass(total.pnl)));
    root.append(card("ROI", pct(total.roi), "回收 " + money(total.returned), pnlClass(total.roi)));
    root.append(card("已结算", String(total.settled), "共 " + total.bets + " 单"));
    root.append(card("待结算", String(total.pending), "锁定金额 " + money(total.pending_stake)));
  }

  function statRow(label, s, cls) {
    var tr = el("tr", cls || "");
    var pnlCls = "num " + pnlClass(s.pnl);
    var cells = [
      [label, ""],
      [s.settled, "num"],
      [s.void ? s.won + " / " + s.lost + "（走" + s.void + "）" : s.won + " / " + s.lost, "num"],
      [pct(s.win_rate), "num"],
      [money(s.staked), "num"],
      [money(s.returned), "num"],
      [pnlFmt(s.pnl), pnlCls],
      [pct(s.roi), "num"],
      [s.pending + " 单 · " + money(s.pending_stake), "num"]
    ];
    cells.forEach(function (item) { tr.append(el("td", item[1], item[0])); });
    return tr;
  }

  function renderGoalLines(data) {
    var tbody = $("goal-lines");
    tbody.replaceChildren();
    var lines = Object.keys(data.lines || {}).sort(function (a, b) { return Number(a) - Number(b); });
    if (!lines.length) emptyRow(tbody, 9, "暂无数据");
    lines.forEach(function (line) { tbody.append(statRow("大 " + line, data.lines[line])); });
    tbody.append(statRow("合计", data.total, "total"));
  }

  function renderFavBands(bands) {
    var tbody = $("fav-bands");
    tbody.replaceChildren();
    if (!bands.length) { emptyRow(tbody, 9, "暂无已结算单"); return; }
    bands.forEach(function (b) {
      var tr = el("tr");
      var edgeCls = b.edge === null || b.edge === undefined ? "num" : "num " + pnlClass(b.edge);
      var cells = [
        [b.band, ""],
        [b.settled, "num"],
        [b.won + " / " + b.lost, "num"],
        [pct(b.implied), "num"],
        [pct(b.actual), "num"],
        [b.edge === null || b.edge === undefined ? "-" : (b.edge > 0 ? "+" : "") + (b.edge * 100).toFixed(1) + "pp", edgeCls],
        [money(b.staked), "num"],
        [pnlFmt(b.pnl), "num " + pnlClass(b.pnl)],
        [pct(b.roi), "num"]
      ];
      cells.forEach(function (item) { tr.append(el("td", item[1], item[0])); });
      tbody.append(tr);
    });
  }

  function leagueRow(name, s, cls) {
    var tr = el("tr", cls || "");
    var cells = [
      [name, ""],
      [s.settled, "num"],
      [pct(s.win_rate), "num"],
      [money(s.staked), "num"],
      [money(s.returned), "num"],
      [pnlFmt(s.pnl), "num " + pnlClass(s.pnl)],
      [pct(s.roi), "num"],
      [s.pending + " 单", "num"]
    ];
    cells.forEach(function (item) { tr.append(el("td", item[1], item[0])); });
    return tr;
  }

  function renderFavLeagues(leagues, total) {
    var tbody = $("fav-leagues");
    tbody.replaceChildren();
    if (!leagues.length) emptyRow(tbody, 8, "暂无已结算单");
    leagues.forEach(function (l) { tbody.append(leagueRow(l.league, l)); });
    tbody.append(leagueRow("合计", total, "total"));
  }

  function statusCell(status) {
    return el("span", "badge st-" + status, STATUS[status] || status);
  }

  function renderGoalRecent(recent) {
    var head = $("recent-head");
    var body = $("recent-body");
    head.replaceChildren();
    var trh = el("tr");
    [
      ["开球(北京)", ""], ["比赛", ""], ["联赛", ""], ["线口", ""], ["锁定价", "num"],
      ["欧赔", "num"], ["金额", "num"], ["赛果", "num"], ["状态", ""], ["盈亏", "num"]
    ].forEach(function (item) { trh.append(el("th", item[1], item[0])); });
    head.append(trh);
    body.replaceChildren();
    if (!recent.length) { emptyRow(body, 10, "暂无模拟单"); return; }
    recent.forEach(function (b) {
      var tr = el("tr");
      if (b.note) tr.title = b.note;
      var result = "-";
      if (b.goals !== null && b.goals !== undefined) {
        result = b.score ? b.score + " · " + b.goals + "球" : "总进球 " + b.goals;
      }
      var cells = [
        [fmtTime(b.kickoff), ""],
        [b.home + " vs " + b.away, "team"],
        [b.league || "-", ""],
        ["大 " + b.line, ""],
        [b.price === null || b.price === undefined ? "-" : Number(b.price).toFixed(2), "num"],
        [b.odds === null || b.odds === undefined ? "-" : b.odds, "num"],
        [money(b.stake), "num"],
        [result, "num"],
        [statusCell(b.status), ""],
        [pnlFmt(b.pnl), "num " + pnlClass(b.pnl)]
      ];
      cells.forEach(function (item) { tr.append(el("td", item[1], item[0])); });
      body.append(tr);
    });
  }

  function renderFavRecent(recent) {
    var head = $("recent-head");
    var body = $("recent-body");
    head.replaceChildren();
    var trh = el("tr");
    [
      ["开球(北京)", ""], ["比赛", ""], ["方向", ""], ["入场价", "num"],
      ["欧赔", "num"], ["金额", "num"], ["状态", ""], ["盈亏", "num"]
    ].forEach(function (item) { trh.append(el("th", item[1], item[0])); });
    head.append(trh);
    body.replaceChildren();
    if (!recent.length) { emptyRow(body, 8, "暂无模拟单"); return; }
    recent.forEach(function (b) {
      var tr = el("tr");
      if (b.note) tr.title = b.note;
      var side = b.side === "H" ? "主" : b.side === "A" ? "客" : "-";
      var cells = [
        [fmtTime(b.kickoff), ""],
        [b.home + " vs " + b.away, "team"],
        [side + " · " + (b.team || "-"), ""],
        [b.price === null || b.price === undefined ? "-" : Number(b.price).toFixed(2), "num"],
        [b.odds === null || b.odds === undefined ? "-" : b.odds, "num"],
        [money(b.stake), "num"],
        [statusCell(b.status), ""],
        [pnlFmt(b.pnl), "num " + pnlClass(b.pnl)]
      ];
      cells.forEach(function (item) { tr.append(el("td", item[1], item[0])); });
      body.append(tr);
    });
  }

  function render(model, data) {
    var cfg = MODELS[model];
    $("model-title").textContent = cfg.title;
    $("model-desc").textContent = cfg.desc;
    var extra = "";
    if (cfg.kind === "fav" && data.filters) {
      extra = model === "fav_dir"
        ? " · 主 0.55–<0.65 / 客 ≥0.65"
        : " · 区间 " + data.filters.min + "–" + data.filters.max;
    }
    $("model-meta").textContent =
      "单注 " + data.stake + " USDC · 锁价 T-" + data.lockMinutes + " 分钟" + extra +
      " · 数据 " + fmtTime(data.updatedAt);
    $("sync-state").textContent = "数据 " + fmtTime(data.updatedAt);

    renderSummary(data.total);
    var isFav = cfg.kind === "fav";
    $("goal-section").hidden = isFav;
    $("fav-section").hidden = !isFav;
    $("fav-league-section").hidden = !isFav;
    if (isFav) {
      renderFavBands(data.bands || []);
      renderFavLeagues(data.leagues || [], data.total);
      renderFavRecent(data.recent || []);
    } else {
      renderGoalLines(data);
      renderGoalRecent(data.recent || []);
    }
    $("recent-count").textContent = "最近 " + (data.recent || []).length + " 单";
  }

  function selectTab(model, pushHash) {
    if (!MODELS[model]) model = "4plus25";
    active = model;
    document.querySelectorAll(".tab").forEach(function (tab) {
      tab.setAttribute("aria-selected", tab.dataset.model === model ? "true" : "false");
    });
    document.title = MODELS[model].title + " · Polymarket 模拟盘";
    if (pushHash && location.hash !== "#" + model) {
      history.replaceState(null, "", "#" + model);
    }
    load();
  }

  function load() {
    var model = active;
    var seq = ++requestSeq;
    var button = $("refresh");
    button.disabled = true;
    fetch("data/" + model + ".json?t=" + Date.now(), { cache: "no-store" })
      .then(function (res) {
        if (!res.ok) throw new Error("HTTP " + res.status);
        return res.json();
      })
      .then(function (data) {
        if (seq !== requestSeq) return;
        clearError();
        render(model, data);
      })
      .catch(function (err) {
        if (seq !== requestSeq) return;
        showError("统计加载失败：" + err.message + "（请稍后重试）");
        $("sync-state").textContent = "加载失败";
      })
      .finally(function () {
        if (seq === requestSeq) button.disabled = false;
      });
  }

  document.querySelectorAll(".tab").forEach(function (tab) {
    tab.addEventListener("click", function () { selectTab(tab.dataset.model, true); });
  });
  $("refresh").addEventListener("click", load);
  window.addEventListener("hashchange", function () {
    var model = location.hash.replace(/^#/, "");
    if (MODELS[model] && model !== active) selectTab(model, false);
  });
  setInterval(function () {
    if (!document.hidden) load();
  }, 60000);

  var initial = location.hash.replace(/^#/, "");
  selectTab(MODELS[initial] ? initial : "4plus25", false);
})();
