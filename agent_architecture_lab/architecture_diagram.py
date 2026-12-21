"""从显式 JSON 配置加载 Agent 架构并导出 Markdown 或离线 HTML。"""

import json
from pathlib import Path


def _normalize_agents(
    agents: object, *, allow_empty: bool = False, allow_missing_role: bool = False
) -> list[dict]:
    if not isinstance(agents, list) or (not agents and not allow_empty):
        raise ValueError("架构配置中的 agents 必须是非空列表。")

    normalized = []
    names = set()
    for index, agent in enumerate(agents, start=1):
        if not isinstance(agent, dict):
            raise ValueError(f"第 {index} 个 Agent 必须是 JSON 对象。")

        name = agent.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"第 {index} 个 Agent 的 name 必须是非空字符串。")
        if name in names:
            raise ValueError("架构配置中的 Agent 名称不能重复。")
        names.add(name)

        role = agent.get("role", "")
        if not isinstance(role, str) or (not role.strip() and not allow_missing_role):
            raise ValueError(f"第 {index} 个 Agent 的 role 必须是非空字符串。")
        if not role.strip():
            role = ""

        targets = agent.get("can_handoff_to", [])
        if not isinstance(targets, list) or any(
            not isinstance(target, str) for target in targets
        ):
            raise ValueError(
                f"第 {index} 个 Agent 的 can_handoff_to 必须是字符串列表。"
            )

        normalized.append({
            "name": name,
            "role": role,
            "can_handoff_to": list(targets),
        })

    for index, agent in enumerate(normalized, start=1):
        if any(target not in names for target in agent["can_handoff_to"]):
            raise ValueError(
                f"第 {index} 个 Agent 的 can_handoff_to 包含未定义的目标。"
            )
    return normalized


def load_architecture(
    path: str | Path, *, allow_missing_role: bool = False
) -> list[dict]:
    """只读取 JSON 中的名称、角色和显式交接关系，不执行配置内容。"""
    try:
        source = Path(path).read_text(encoding="utf-8")
    except (OSError, ValueError, TypeError):
        raise ValueError("无法读取架构 JSON 文件，请检查路径和 UTF-8 编码。") from None

    try:
        architecture = json.loads(source)
    except (json.JSONDecodeError, RecursionError):
        raise ValueError("架构配置不是有效的 JSON。") from None

    if not isinstance(architecture, dict):
        raise ValueError("架构配置必须是包含 agents 列表的 JSON 对象。")
    return _normalize_agents(
        architecture.get("agents"), allow_missing_role=allow_missing_role
    )


def _mermaid_label(value: str) -> str:
    reserved = '&<>"\'`|\\[]{}()#'
    flattened = " ".join(value.splitlines())
    return "".join(
        f"#{ord(character)};"
        if character in reserved or not character.isprintable()
        else character
        for character in flattened
    )


def render_architecture_markdown(agents: list[dict]) -> str:
    """将显式 Agent 交接关系渲染为完整的 Mermaid Markdown 文档。"""
    normalized = _normalize_agents(agents)
    identifiers = {
        agent["name"]: f"agent_{index}"
        for index, agent in enumerate(normalized)
    }
    lines = [
        "# Agent 架构图",
        "",
        "箭头仅表示 can_handoff_to 显式声明的单向交接关系。",
        "",
        "```mermaid",
        "flowchart LR",
    ]
    for agent in normalized:
        lines.append(
            f'    {identifiers[agent["name"]]}["{_mermaid_label(agent["name"])}'
            f'<br/>角色：{_mermaid_label(agent["role"])}"]'
        )

    emitted_edges = set()
    for agent in normalized:
        for target in agent["can_handoff_to"]:
            edge = (agent["name"], target)
            if edge not in emitted_edges:
                lines.append(
                    f"    {identifiers[agent['name']]} --> {identifiers[target]}"
                )
                emitted_edges.add(edge)
    lines.extend(["```", ""])
    return "\n".join(lines)


def render_architecture_html(agents: list[dict]) -> str:
    """将显式交接关系渲染为无需联网的交互式 HTML。"""
    normalized = _normalize_agents(
        agents, allow_empty=True, allow_missing_role=True
    )
    data = json.dumps(normalized, ensure_ascii=False, separators=(",", ":"))
    data = (
        data.replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )
    template = r'''<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Agent 架构交接图</title>
  <style>
    :root { color-scheme: light; font-family: system-ui, -apple-system, "Segoe UI", sans-serif; color: #172033; background: #f4f7fb; }
    * { box-sizing: border-box; }
    body { margin: 0; padding: 28px; }
    main { max-width: 1180px; margin: 0 auto; }
    h1 { margin: 0 0 8px; font-size: 1.7rem; }
    .intro { margin: 0 0 22px; color: #4c5870; line-height: 1.6; }
    .layout { display: grid; grid-template-columns: minmax(0, 1fr) minmax(260px, 340px); gap: 18px; align-items: start; }
    .sidebar { display: grid; gap: 18px; min-width: 0; }
    .panel { min-width: 0; padding: 18px; border: 1px solid #d9e1ec; border-radius: 12px; background: #fff; box-shadow: 0 2px 8px #1720330a; }
    .panel-heading { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 12px; }
    h2 { margin: 0; font-size: 1.08rem; }
    .hint { margin: 0 0 14px; color: #5b6679; font-size: .92rem; }
    .graph-scroll { overflow: auto; padding: 2px 2px 10px; }
    .graph-canvas { position: relative; }
    .connections { position: absolute; inset: 0; overflow: visible; pointer-events: none; }
    .connection { fill: none; stroke: #71809a; stroke-width: 2; marker-end: url(#handoff-arrow); transition: opacity .15s, stroke .15s, stroke-width .15s; }
    .connection.muted { opacity: .18; }
    .connection.active { stroke: #155eef; stroke-width: 3; opacity: 1; }
    .node-grid { position: relative; display: grid; }
    .role-node { min-width: 0; padding: 13px 15px; border: 1px solid #b9c6d8; border-radius: 10px; background: #fff; color: inherit; text-align: left; cursor: pointer; box-shadow: 0 2px 5px #17203312; }
    .role-node:hover { border-color: #155eef; box-shadow: 0 3px 10px #155eef20; }
    .role-node:focus-visible, .clear-selection:focus-visible, .search-input:focus-visible, .search-result:focus-visible { outline: 3px solid #8bb4ff; outline-offset: 2px; }
    .role-node[aria-pressed="true"] { outline: 2px solid #155eef; outline-offset: -2px; background: #eff5ff; }
    .role-node strong, .role-node span { display: block; overflow-wrap: anywhere; }
    .role-node strong { margin-bottom: 6px; font-size: .98rem; }
    .role-node span { color: #4c5870; font-size: .88rem; line-height: 1.4; }
    .clear-selection { padding: 7px 10px; border: 1px solid #b9c6d8; border-radius: 7px; background: #fff; color: #24324a; cursor: pointer; }
    .clear-selection:disabled { color: #7b8493; background: #f5f6f8; cursor: not-allowed; }
    .search-label { display: block; margin-bottom: 8px; font-size: .94rem; font-weight: 600; }
    .search-controls { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 12px; }
    .search-input { min-width: 0; flex: 1 1 160px; padding: 8px 10px; border: 1px solid #b9c6d8; border-radius: 7px; color: inherit; font: inherit; }
    .search-count { margin: 0; color: #39465c; font-size: .92rem; line-height: 1.55; }
    .search-results { display: grid; gap: 8px; max-height: 320px; margin: 12px 0 0; padding: 0; overflow: auto; list-style: none; }
    .search-results:empty { margin-top: 0; }
    .search-result { display: block; width: 100%; padding: 10px; border: 1px solid #b9c6d8; border-radius: 7px; background: #fff; color: inherit; font: inherit; text-align: left; cursor: pointer; }
    .search-result:hover { border-color: #155eef; background: #eff5ff; }
    .search-result strong, .search-result span { display: block; overflow-wrap: anywhere; }
    .search-result span { margin-top: 4px; color: #4c5870; font-size: .88rem; line-height: 1.4; }
    .empty-state { margin: 0; color: #5b6679; line-height: 1.6; }
    .details-name { margin: 0 0 14px; overflow-wrap: anywhere; font-size: 1.16rem; }
    .detail-group { margin-top: 16px; }
    .detail-group h3 { margin: 0 0 6px; font-size: .94rem; }
    .detail-group p, .detail-group ul { margin: 0; color: #39465c; line-height: 1.55; overflow-wrap: anywhere; }
    .detail-group ul { padding-left: 20px; }
    .sr-only { position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip: rect(0, 0, 0, 0); white-space: nowrap; border: 0; }
    @media (max-width: 820px) {
      body { padding: 18px; }
      .layout { grid-template-columns: 1fr; }
    }
  </style>
</head>
<body>
  <main>
    <h1>Agent 架构交接图</h1>
    <p class="intro">节点按配置顺序排布；箭头只表示 <code>can_handoff_to</code> 中显式声明的单向直接交接，不根据职责文字推断关系。当前配置模型没有边级交接说明字段，因此不虚构交接说明。</p>
    <div class="layout">
      <section class="panel" aria-labelledby="graph-heading">
        <div class="panel-heading"><h2 id="graph-heading">角色与交接关系</h2></div>
        <p class="hint">选择角色节点可查看职责及直接上游、下游。</p>
        <div class="graph-scroll">
          <div id="graph-canvas" class="graph-canvas">
            <svg id="connections" class="connections" aria-hidden="true">
              <defs><marker id="handoff-arrow" viewBox="0 0 10 8" refX="9" refY="4" markerWidth="8" markerHeight="8" orient="auto"><path d="M 0 0 L 10 4 L 0 8 z" fill="context-stroke"></path></marker></defs>
            </svg>
            <div id="node-grid" class="node-grid" role="group" aria-label="Agent 角色节点"></div>
          </div>
        </div>
        <p id="graph-status" class="sr-only" aria-live="polite"></p>
      </section>
      <div class="sidebar">
        <section class="panel" aria-labelledby="search-heading">
          <div class="panel-heading"><h2 id="search-heading">角色职责搜索</h2></div>
          <label class="search-label" for="role-search">搜索名称或职责</label>
          <div class="search-controls">
            <input id="role-search" class="search-input" type="search" placeholder="输入名称或职责关键词" aria-describedby="search-hint search-count" autocomplete="off">
            <button id="clear-search" class="clear-selection" type="button">清空搜索</button>
          </div>
          <p id="search-hint" class="hint">仅分别匹配名称、职责中的字面子串，英文忽略大小写；不是智能推荐，不推断关系。搜索不会隐藏节点或边，也不会改变图布局。</p>
          <p id="search-count" class="search-count" role="status" aria-live="polite" aria-atomic="true"></p>
          <ul id="search-results" class="search-results" aria-label="角色职责搜索结果"></ul>
        </section>
        <section class="panel" aria-labelledby="detail-heading">
          <div class="panel-heading">
            <h2 id="detail-heading">角色详情</h2>
            <button id="clear-selection" class="clear-selection" type="button" disabled>清除选择</button>
          </div>
          <div id="details" aria-live="polite"></div>
        </section>
      </div>
    </div>
  </main>
  <script type="application/json" id="architecture-data">__AGENT_DATA__</script>
  <script>
    (() => {
      "use strict";
      const agents = JSON.parse(document.getElementById("architecture-data").textContent);
      const canvas = document.getElementById("graph-canvas");
      const grid = document.getElementById("node-grid");
      const svg = document.getElementById("connections");
      const details = document.getElementById("details");
      const clearButton = document.getElementById("clear-selection");
      const status = document.getElementById("graph-status");
      const searchInput = document.getElementById("role-search");
      const searchCount = document.getElementById("search-count");
      const searchResults = document.getElementById("search-results");
      const clearSearchButton = document.getElementById("clear-search");
      const byName = new Map(agents.map((agent, index) => [agent.name, index]));
      const nodeButtons = [];
      const edgePaths = [];
      const edges = [];
      let selectedIndex = null;

      const columns = Math.max(1, Math.min(4, Math.ceil(Math.sqrt(agents.length))));
      for (const agent of agents) {
        const responsibility = agent.role || "配置未提供职责说明。";
        const button = document.createElement("button");
        button.type = "button";
        button.className = "role-node";
        button.setAttribute("aria-pressed", "false");
        button.setAttribute("aria-label", `选择角色：${agent.name}`);
        button.title = `${agent.name}：${responsibility}`;
        const name = document.createElement("strong");
        name.textContent = agent.name;
        const role = document.createElement("span");
        role.textContent = responsibility;
        button.append(name, role);
        button.addEventListener("click", () => selectAgent(nodeButtons.indexOf(button)));
        nodeButtons.push(button);
        grid.append(button);
      }

      const uniqueEdges = new Set();
      agents.forEach((agent, sourceIndex) => {
        for (const target of agent.can_handoff_to) {
          const targetIndex = byName.get(target);
          const key = `${sourceIndex}:${targetIndex}`;
          if (!uniqueEdges.has(key)) {
            uniqueEdges.add(key);
            edges.push({ sourceIndex, targetIndex });
          }
        }
      });

      const rowLanes = Array(Math.max(1, Math.ceil(agents.length / columns))).fill(0);
      const columnLanes = Array(columns).fill(0);
      for (const edge of edges) {
        const sourceRow = Math.floor(edge.sourceIndex / columns);
        const targetRow = Math.floor(edge.targetIndex / columns);
        edge.sourceLane = rowLanes[sourceRow]++;
        edge.targetLane = sourceRow === targetRow ? edge.sourceLane : rowLanes[targetRow]++;
        edge.railLane = sourceRow === targetRow ? null : columnLanes[edge.sourceIndex % columns]++;
      }
      const laneSpacing = 10;
      const rowGap = 44 + Math.max(...rowLanes) * laneSpacing;
      const columnGap = 44 + Math.max(...columnLanes) * laneSpacing;
      const availableWidth = canvas.parentElement.clientWidth - 4;
      const nodeWidth = Math.max(160, Math.min(220,
        Math.floor((availableWidth - columns * columnGap - 24) / columns)));
      grid.style.gridTemplateColumns = `repeat(${columns}, ${nodeWidth}px)`;
      grid.style.rowGap = `${rowGap}px`;
      grid.style.columnGap = `${columnGap}px`;
      grid.style.padding = `${rowGap}px ${columnGap}px 24px 24px`;
      grid.style.width = `${columns * nodeWidth + columns * columnGap + 24}px`;
      if (agents.length === 0) {
        const empty = document.createElement("p");
        empty.className = "empty-state";
        empty.textContent = "当前配置没有可显示的角色。";
        grid.append(empty);
      }

      const canvasWidth = grid.offsetWidth;
      const canvasHeight = grid.offsetHeight;
      canvas.style.width = `${canvasWidth}px`;
      canvas.style.height = `${canvasHeight}px`;
      svg.setAttribute("viewBox", `0 0 ${canvasWidth} ${canvasHeight}`);
      svg.setAttribute("width", String(canvasWidth));
      svg.setAttribute("height", String(canvasHeight));

      function roundedPath(points) {
        const commands = [`M ${points[0].x} ${points[0].y}`];
        for (let index = 1; index < points.length - 1; index++) {
          const previous = points[index - 1];
          const corner = points[index];
          const next = points[index + 1];
          const incoming = Math.hypot(corner.x - previous.x, corner.y - previous.y);
          const outgoing = Math.hypot(next.x - corner.x, next.y - corner.y);
          const radius = Math.min(8, incoming / 2, outgoing / 2);
          if (radius === 0) continue;
          const beforeX = corner.x + (previous.x - corner.x) * radius / incoming;
          const beforeY = corner.y + (previous.y - corner.y) * radius / incoming;
          const afterX = corner.x + (next.x - corner.x) * radius / outgoing;
          const afterY = corner.y + (next.y - corner.y) * radius / outgoing;
          commands.push(`L ${beforeX} ${beforeY} Q ${corner.x} ${corner.y} ${afterX} ${afterY}`);
        }
        const end = points[points.length - 1];
        commands.push(`L ${end.x} ${end.y}`);
        return commands.join(" ");
      }

      for (const edge of edges) {
        const source = nodeButtons[edge.sourceIndex];
        const target = nodeButtons[edge.targetIndex];
        const sourceX = source.offsetLeft + source.offsetWidth * .32;
        const targetX = target.offsetLeft + target.offsetWidth * .68;
        const sourceY = source.offsetTop - 3;
        const targetY = target.offsetTop - 3;
        const sourceLaneY = source.offsetTop - 22 - edge.sourceLane * laneSpacing;
        const targetLaneY = target.offsetTop - 22 - edge.targetLane * laneSpacing;
        const points = [{ x: sourceX, y: sourceY }, { x: sourceX, y: sourceLaneY }];
        if (edge.railLane !== null) {
          const railX = source.offsetLeft + source.offsetWidth + 20 + edge.railLane * laneSpacing;
          points.push({ x: railX, y: sourceLaneY }, { x: railX, y: targetLaneY });
        }
        points.push({ x: targetX, y: targetLaneY }, { x: targetX, y: targetY });
        const path = document.createElementNS("http" + "://www.w3.org/2000/svg", "path");
        path.classList.add("connection");
        path.setAttribute("aria-hidden", "true");
        path.dataset.source = String(edge.sourceIndex);
        path.dataset.target = String(edge.targetIndex);
        path.setAttribute("d", roundedPath(points));
        svg.append(path);
        edgePaths.push(path);
      }

      function makeDetailGroup(label, names, emptyMessage) {
        const group = document.createElement("section");
        group.className = "detail-group";
        const heading = document.createElement("h3");
        heading.textContent = label;
        group.append(heading);
        if (names.length === 0) {
          const empty = document.createElement("p");
          empty.textContent = emptyMessage;
          group.append(empty);
        } else {
          const list = document.createElement("ul");
          for (const name of names) {
            const item = document.createElement("li");
            item.textContent = name;
            list.append(item);
          }
          group.append(list);
        }
        return group;
      }

      function renderDetails() {
        details.replaceChildren();
        clearButton.disabled = selectedIndex === null;
        if (selectedIndex === null) {
          const empty = document.createElement("p");
          empty.className = "empty-state";
          empty.textContent = "尚未选择角色。请选择图中的节点，查看职责及直接交接关系。";
          details.append(empty);
          return;
        }

        const agent = agents[selectedIndex];
        const name = document.createElement("h3");
        name.className = "details-name";
        name.textContent = agent.name;
        details.append(name);

        const responsibility = document.createElement("section");
        responsibility.className = "detail-group";
        const responsibilityHeading = document.createElement("h3");
        responsibilityHeading.textContent = "职责描述";
        const responsibilityText = document.createElement("p");
        responsibilityText.textContent = agent.role || "配置未提供职责说明。";
        responsibility.append(responsibilityHeading, responsibilityText);
        details.append(responsibility);

        const upstream = [...new Set(agents
          .filter(candidate => candidate.can_handoff_to.includes(agent.name))
          .map(candidate => candidate.name))];
        const downstream = [...new Set(agent.can_handoff_to)];
        details.append(makeDetailGroup(
          "直接上游",
          upstream,
          "没有角色在配置中显式声明向此角色交接。"
        ));
        details.append(makeDetailGroup(
          "直接下游",
          downstream,
          "此角色未在配置中显式声明任何直接交接目标。"
        ));
      }

      function selectAgent(index, toggleSelection = true) {
        selectedIndex = toggleSelection && selectedIndex === index ? null : index;
        nodeButtons.forEach((button, nodeIndex) => {
          button.setAttribute("aria-pressed", String(nodeIndex === selectedIndex));
        });
        edgePaths.forEach(path => {
          const sourceIndex = Number(path.dataset.source);
          const targetIndex = Number(path.dataset.target);
          const connected = selectedIndex !== null && (sourceIndex === selectedIndex || targetIndex === selectedIndex);
          path.classList.toggle("active", connected);
          path.classList.toggle("muted", selectedIndex !== null && !connected);
        });
        renderDetails();
        status.textContent = selectedIndex === null ? "已清除角色选择。" : `已选择角色：${agents[selectedIndex].name}。`;
      }

      function renderSearchResults() {
        const query = searchInput.value.trim().toLowerCase();
        searchResults.replaceChildren();
        if (!query) {
          searchCount.textContent = agents.length === 0
            ? "当前配置没有可搜索的角色。"
            : "请输入名称或职责关键词，完整架构保持显示。";
          if (selectedIndex !== null) selectAgent(null, false);
          return;
        }

        const matchingIndexes = [];
        agents.forEach((agent, index) => {
          if (agent.name.toLowerCase().includes(query) || agent.role.toLowerCase().includes(query)) {
            matchingIndexes.push(index);
          }
        });
        searchCount.textContent = matchingIndexes.length === 0
          ? "未找到匹配角色（0 个）。请尝试其他名称或职责关键词。"
          : `找到 ${matchingIndexes.length} 个匹配角色。`;

        for (const index of matchingIndexes) {
          const agent = agents[index];
          const item = document.createElement("li");
          const result = document.createElement("button");
          result.type = "button";
          result.className = "search-result";
          result.dataset.index = String(index);
          result.setAttribute("aria-label", `定位并选择角色：${agent.name}`);
          const name = document.createElement("strong");
          name.textContent = agent.name;
          const responsibility = document.createElement("span");
          responsibility.textContent = agent.role || "配置未提供职责说明。";
          result.append(name, responsibility);
          result.addEventListener("click", () => {
            selectAgent(index, false);
            nodeButtons[index].scrollIntoView({ block: "center", inline: "center" });
            nodeButtons[index].focus({ preventScroll: true });
          });
          item.append(result);
          searchResults.append(item);
        }
      }

      clearButton.addEventListener("click", () => {
        if (selectedIndex !== null) selectAgent(selectedIndex);
      });
      searchInput.addEventListener("input", renderSearchResults);
      clearSearchButton.addEventListener("click", () => {
        searchInput.value = "";
        renderSearchResults();
        searchInput.focus();
      });
      renderDetails();
      renderSearchResults();
    })();
  </script>
</body>
</html>
'''
    return template.replace("__AGENT_DATA__", data)


def build_handoff_graph(agents: list[dict]) -> dict[str, list[str]]:
    """Build the explicit Agent handoff graph without importing eagerly."""
    from .handoff_path import build_handoff_graph as _build_handoff_graph

    return _build_handoff_graph(agents)


def find_handoff_path(
    agents: list[dict], source: str, target: str
) -> dict[str, object]:
    """Find a shortest path through the explicit Agent handoff graph."""
    from .handoff_path import find_handoff_path as _find_handoff_path

    return _find_handoff_path(agents, source, target)


def find_shortest_handoff_path(
    agents: list[dict], source: str, target: str
) -> dict[str, object]:
    """Alias for :func:`find_handoff_path`."""
    return find_handoff_path(agents, source, target)


def query_handoff_path(
    agents: list[dict], source: str, target: str
) -> dict[str, object]:
    """Alias for :func:`find_handoff_path`."""
    return find_handoff_path(agents, source, target)


def render_handoff_path_markdown(result: dict) -> str:
    """Render a handoff path result as Markdown."""
    from .handoff_path import (
        render_handoff_path_markdown as _render_handoff_path_markdown,
    )

    return _render_handoff_path_markdown(result)


def export_handoff_path_json(result: dict) -> str:
    """Serialize a handoff path result as stable JSON."""
    from .handoff_path import export_handoff_path_json as _export_handoff_path_json

    return _export_handoff_path_json(result)
