(function () {
  const styleId = "run-cost-view-styles";

  function addStyles() {
    if (document.getElementById(styleId)) return;
    const style = document.createElement("style");
    style.id = styleId;
    style.textContent = `
      .run-cost-summary { border: 1px solid #d7dfeb; border-radius: 9px; padding: 14px; margin: 14px 0; background: #fff; }
      .run-cost-summary h2 { font-size: 16px; margin: 0; }
      .run-cost-summary-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
      .run-cost-sort { display: flex; align-items: center; gap: 7px; color: #53617a; font-size: 12px; }
      .run-cost-sort select { border: 1px solid #cbd3e1; border-radius: 6px; padding: 6px; background: white; color: #172033; font: inherit; }
      .run-cost-totals { display: flex; flex-wrap: wrap; gap: 8px 18px; margin: 10px 0; color: #34435e; font-size: 13px; }
      .run-cost-totals strong { color: #192a45; }
      .run-cost-note { color: #65728a; font-size: 12px; line-height: 1.45; margin: 7px 0; }
      .run-cost-table-wrap { overflow-x: auto; }
      .run-cost-table { border-collapse: collapse; width: 100%; min-width: 700px; font-size: 12px; }
      .run-cost-table th, .run-cost-table td { border: 1px solid #d7dfeb; padding: 7px; text-align: left; vertical-align: top; }
      .run-cost-table th { background: #f5f7fb; white-space: nowrap; }
      .run-cost-step { min-width: 120px; overflow-wrap: anywhere; }
      .run-cost-model { min-width: 115px; overflow-wrap: anywhere; }
      .run-cost-number { white-space: nowrap; text-align: right !important; }
      .run-cost-source { min-width: 145px; }
      .run-cost-source details summary { cursor: pointer; color: #2458b5; }
      .run-cost-source p { white-space: pre-wrap; overflow-wrap: anywhere; margin: 6px 0 0; color: #53617a; line-height: 1.45; }
      @media (max-width: 560px) { .run-cost-summary { padding: 10px; } }
    `;
    document.head.appendChild(style);
  }

  function element(tag, text, className) {
    const node = document.createElement(tag);
    if (text !== undefined) node.textContent = text;
    if (className) node.className = className;
    return node;
  }

  function money(value) {
    const amount = Number(value);
    if (!Number.isFinite(amount)) return "未估算";
    if (amount === 0) return "US$0.00";
    const [whole, fraction = ""] = amount.toFixed(8).split(".");
    const decimals = fraction.replace(/0+$/, "").padEnd(2, "0");
    return `US$${whole}.${decimals}`;
  }

  function usageLabel(source) {
    const labels = { provider: "服务商返回", estimate: "本地文本估算", local: "本地文本估算", local_estimate: "本地文本估算", mixed: "多种来源", none: "未采集", reused: "沿用上次结果，本次不计用量" };
    return labels[source] || (source ? `其他来源（${source}）` : "未采集");
  }

  function priceLabel(source) {
    const labels = { catalog: "定价目录", partial: "部分模型未定价", unpriced: "模型未配置价格", reused: "沿用上次结果，本次不重复计费", none: "没有适用的模型价格" };
    return labels[source] || (source ? `其他来源（${source}）` : "未提供价格来源");
  }

  function sortRows(rows, sortBy) {
    return [...rows].sort((left, right) => {
      const leftOrder = Number(left.execution_index) || 0;
      const rightOrder = Number(right.execution_index) || 0;
      if (sortBy === "step") return String(left.step).localeCompare(String(right.step), "zh-CN") || leftOrder - rightOrder;
      if (sortBy === "cost") return Number(right.estimated_cost_usd || 0) - Number(left.estimated_cost_usd || 0) || leftOrder - rightOrder;
      if (sortBy === "tokens") return Number(right.total_tokens || 0) - Number(left.total_tokens || 0) || leftOrder - rightOrder;
      return leftOrder - rightOrder;
    });
  }

  function render(container, summary, selectedSort) {
    if (!container) return;
    addStyles();
    const priorSort = container.querySelector("#runCostSort");
    const sortBy = selectedSort || priorSort && priorSort.value || summary && summary.sort_by || "execution";
    container.replaceChildren();
    if (!summary || typeof summary !== "object") {
      container.hidden = true;
      return;
    }

    container.hidden = false;
    container.className = "run-cost-summary";
    const rows = Array.isArray(summary.rows) ? summary.rows : [];
    const head = element("div", undefined, "run-cost-summary-head");
    head.appendChild(element("h2", "步骤用量与费用估算"));
    const sortLabel = element("label", "排序", "run-cost-sort");
    sortLabel.htmlFor = "runCostSort";
    const sort = element("select");
    sort.id = "runCostSort";
    for (const [value, label] of [
      ["execution", "执行顺序"],
      ["step", "步骤名称"],
      ["cost", "费用从高到低"],
      ["tokens", "Token 从高到低"],
    ]) {
      const option = element("option", label);
      option.value = value;
      sort.appendChild(option);
    }
    sort.value = sortBy;
    sort.addEventListener("change", () => render(container, summary, sort.value));
    sortLabel.appendChild(sort);
    head.appendChild(sortLabel);
    container.appendChild(head);

    const total = element("div", undefined, "run-cost-totals");
    for (const [label, value] of [
      ["输入", summary.total_input_tokens],
      ["输出", summary.total_output_tokens],
      ["合计", summary.total_tokens],
    ]) {
      const item = element("span");
      item.append(element("strong", `${label} Token：`), document.createTextNode(String(Number(value) || 0)));
      total.appendChild(item);
    }
    const uncollected = rows.filter(row => row.type === "prompt" && row.usage_source === "none" && !row.reused).length;
    const unpriced = rows.filter(row => row.price_source === "unpriced" && row.usage_source !== "none").length;
    const partiallyPriced = rows.filter(row => row.price_source === "partial").length;
    const priced = rows.filter(row => !["unpriced", "reused"].includes(row.price_source)
      && !["none", "reused"].includes(row.usage_source)).length;
    const reused = rows.filter(row => row.reused || row.usage_source === "reused").length;
    let totalCost = "US$0.00";
    if (priced === 0 && uncollected > 0 && unpriced > 0) totalCost = "信息不完整";
    else if (priced === 0 && uncollected > 0) totalCost = "未采集";
    else if (priced === 0 && unpriced > 0) totalCost = "未定价";
    else if (summary.total_cost_usd !== undefined) totalCost = money(summary.total_cost_usd);
    const cost = element("span");
    cost.append(element("strong", "预计总费用："), document.createTextNode(totalCost));
    total.appendChild(cost);
    container.appendChild(total);

    container.appendChild(element("p", "费用 =（输入 Token × 输入单价 + 输出 Token × 输出单价）÷ 1,000,000。单价按每百万 Token 计，金额使用 USD 价格目录估算。", "run-cost-note"));
    if (uncollected || unpriced || partiallyPriced) {
      container.appendChild(element("p", "总额只统计已采集且可按价格目录计价的用量。未采集、未定价或部分定价的步骤会使总额低于实际费用。", "run-cost-note"));
    }
    if (reused) {
      container.appendChild(element("p", "沿用上次结果的步骤不重复计入本次用量和费用。", "run-cost-note"));
    }
    if (!rows.length) {
      container.appendChild(element("p", "当前运行暂无可汇总的步骤用量。", "run-cost-note"));
      return;
    }

    const wrapper = element("div", undefined, "run-cost-table-wrap");
    const table = element("table", undefined, "run-cost-table");
    const header = element("thead");
    const headerRow = element("tr");
    for (const [label, className] of [["步骤", "run-cost-step"], ["模型", "run-cost-model"], ["输入 Token", "run-cost-number"], ["输出 Token", "run-cost-number"], ["合计 Token", "run-cost-number"], ["预计费用", "run-cost-number"], ["来源说明", "run-cost-source"]]) {
      headerRow.appendChild(element("th", label, className));
    }
    header.appendChild(headerRow);
    table.appendChild(header);
    const body = element("tbody");
    body.id = "runCostRows";
    for (const row of sortRows(rows, sortBy)) {
      const tr = element("tr");
      tr.dataset.step = String(row.step || "");
      tr.appendChild(element("td", `${row.step || "未知步骤"}${row.type ? ` · ${row.type}` : ""}`, "run-cost-step"));
      tr.appendChild(element("td", row.model || "未知模型", "run-cost-model"));
      const notCollected = row.usage_source === "none" && !row.reused;
      for (const value of [row.input_tokens, row.output_tokens, row.total_tokens]) {
        tr.appendChild(element("td", notCollected ? "未采集" : String(Number(value) || 0), "run-cost-number"));
      }
      let rowCost = money(row.estimated_cost_usd);
      if (notCollected) rowCost = "未采集";
      else if (row.price_source === "unpriced") rowCost = "未定价";
      else if (row.price_source === "partial") rowCost += "（部分）";
      tr.appendChild(element("td", rowCost, "run-cost-number"));
      const sourceCell = element("td", undefined, "run-cost-source");
      const disclosure = element("details");
      disclosure.appendChild(element("summary", "查看用量来源与估算说明"));
      const details = [
        `用量来源：${usageLabel(row.usage_source)}`,
        `价格来源：${priceLabel(row.price_source)}`,
      ];
      if (row.call_count !== undefined) details.push(`模型调用次数：${Number(row.call_count) || 0}`);
      if (row.explanation) details.push(row.explanation);
      disclosure.appendChild(element("p", details.join("\n")));
      sourceCell.appendChild(disclosure);
      tr.appendChild(sourceCell);
      body.appendChild(tr);
    }
    table.appendChild(body);
    wrapper.appendChild(table);
    container.appendChild(wrapper);
  }

  window.RunCostView = { render };
})();
