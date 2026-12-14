"""README-backed architecture catalog and comparison data."""

from __future__ import annotations

import re
from pathlib import Path

from shared_sdk.trace import ARCHITECTURES


_ROOT = Path(__file__).resolve().parents[1]
_ARCHITECTURE_TABLE_ROW = re.compile(
    r"^\s*\|\s*\[([^\]]+)\]\(([^)]+)\)\s*\|\s*([^|]+)\|\s*([^|]+)\|"
)
_MARKDOWN_LINK = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_INLINE_CODE = re.compile(r"`([^`\r\n]+)`")
_PYTHON_PATH = re.compile(r"(?:[A-Za-z0-9_.-]+/)*[A-Za-z0-9_.-]+\.py\Z")
_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_BULLET = re.compile(r"^\s*[-*+]\s+(.+)$")

_MEMORY_TERMS = re.compile(
    r"memory|记忆|状态|\bstate\b|checkpoint|检查点|cache|缓存|sqlite|"
    r"episodic|semantic|procedural|working window",
    re.IGNORECASE,
)
_TOOL_TERMS = re.compile(
    r"\btools?\b|工具|callable|\bactions?\b|调用预算|工具调用",
    re.IGNORECASE,
)
_FLOW_TERMS = re.compile(
    r"route|路由|workflow|流程|节点|顺序边|条件|handoff|交接|bfs|导航|"
    r"proposal|质询|回合|轮数|选择|搜索树|\bselection\b|\bbackpropagation\b|"
    r"订阅|发布|租约|队列|检索|验证后|审批|批准|执行顺序|事件记录",
    re.IGNORECASE,
)


def _architecture_directory(architecture_id: str) -> Path:
    if architecture_id not in ARCHITECTURES:
        raise ValueError(f"Unknown architecture: {architecture_id!r}")
    return _ROOT / architecture_id


def _plain_markdown(text: str) -> str:
    text = _MARKDOWN_LINK.sub(r"\1", text)
    text = text.replace("**", "").replace("__", "")
    return text.replace("`", "").strip()


def _root_catalog() -> dict[str, dict[str, str]]:
    readme = (_ROOT / "README.md").read_text(encoding="utf-8")
    catalog: dict[str, dict[str, str]] = {}
    for line in readme.splitlines():
        match = _ARCHITECTURE_TABLE_ROW.match(line)
        if not match:
            continue
        name, destination, theme, capabilities = match.groups()
        architecture_id = destination.strip().strip("/")
        if architecture_id in ARCHITECTURES:
            catalog[architecture_id] = {
                "name": _plain_markdown(name),
                "summary": f"{_plain_markdown(theme)}，{_plain_markdown(capabilities)}",
            }
    return catalog


def _readme_sections(readme_text: str) -> list[tuple[str, str]]:
    """Return plain text paragraphs and bullets with their Markdown section."""
    sections: list[tuple[str, str]] = []
    heading = ""
    paragraph: list[str] = []
    in_code_block = False

    def flush() -> None:
        if paragraph:
            value = _plain_markdown(" ".join(paragraph))
            if value:
                sections.append((heading, value))
            paragraph.clear()

    for line in readme_text.splitlines():
        if line.strip().startswith("```"):
            flush()
            in_code_block = not in_code_block
            continue
        if in_code_block:
            continue

        heading_match = _HEADING.match(line)
        if heading_match:
            flush()
            # The first paragraph follows the document title, not a data section.
            heading = "" if len(heading_match.group(1)) == 1 else _plain_markdown(heading_match.group(2))
            continue

        if not line.strip():
            flush()
            continue

        bullet_match = _BULLET.match(line)
        if bullet_match:
            flush()
            value = _plain_markdown(bullet_match.group(1))
            if value:
                sections.append((heading, value))
            continue

        paragraph.append(line.strip())

    flush()
    return sections


def _first_paragraph(sections: list[tuple[str, str]]) -> str:
    for section, value in sections:
        if not section:
            return value
    return ""


def _group_facts(sections: list[tuple[str, str]]) -> dict[str, list[str]]:
    components: list[str] = []
    flow: list[str] = []
    memory: list[str] = []
    tools: list[str] = []

    for section, value in sections:
        normalized_heading = section.casefold()
        is_capability_section = any(
            marker in normalized_heading
            for marker in ("能力", "capabilit", "protocol", "协议", "search contract", "搜索接口", "安全边界")
        )
        if is_capability_section and value not in components:
            components.append(value)
        if _FLOW_TERMS.search(value) and value not in flow:
            flow.append(value)
        if _MEMORY_TERMS.search(value) and value not in memory:
            memory.append(value)
        if _TOOL_TERMS.search(value) and value not in tools:
            tools.append(value)

    introduction = _first_paragraph(sections)
    if introduction and introduction not in components:
        components.insert(0, introduction)
    return {
        "components": components,
        "flow": flow,
        "memory": memory,
        "tools": tools,
    }


def _source_files(directory: Path, readme_text: str) -> list[str]:
    """List the README and confirmed Python sources for an architecture."""
    active_entry_documented = (
        "active implementation is" in readme_text.casefold()
        or "当前入口和验收只使用" in readme_text
    )
    if active_entry_documented:
        candidates: set[Path] = set()
        for inline_code in _INLINE_CODE.findall(readme_text):
            candidate = inline_code.strip()
            if not _PYTHON_PATH.fullmatch(candidate):
                continue
            resolved = (directory / candidate).resolve()
            if resolved.is_relative_to(directory.resolve()) and resolved.is_file():
                candidates.add(resolved)
    else:
        candidates = set(directory.rglob("*.py"))

    sources = [(directory / "README.md").relative_to(_ROOT).as_posix()]
    for path in candidates:
        relative = path.relative_to(directory)
        if "tests" in relative.parts or path.name.startswith("test_"):
            continue
        sources.append(path.relative_to(_ROOT).as_posix())
    return sorted(sources)


def _detail(architecture_id: str, catalog: dict[str, dict[str, str]]) -> dict[str, object]:
    directory = _architecture_directory(architecture_id)
    readme_path = directory / "README.md"
    if not readme_path.is_file():
        raise FileNotFoundError(f"Missing architecture README: {readme_path}")
    readme_text = readme_path.read_text(encoding="utf-8")
    sections = _readme_sections(readme_text)
    metadata = catalog.get(architecture_id, {})
    name = metadata.get("name") or _plain_markdown(directory.name)
    summary = metadata.get("summary") or _first_paragraph(sections)
    facts = _group_facts(sections)
    return {
        "id": architecture_id,
        "name": name,
        "summary": summary,
        **facts,
        "source_files": _source_files(directory, readme_text),
    }


def list_architectures() -> dict[str, list[dict[str, str]]]:
    """Return the catalog entries from the root README."""
    catalog = _root_catalog()
    architectures = []
    for architecture_id in ARCHITECTURES:
        metadata = catalog.get(architecture_id)
        if metadata is None:
            detail = _detail(architecture_id, catalog)
            metadata = {key: str(detail[key]) for key in ("name", "summary")}
        architectures.append({"id": architecture_id, **metadata})
    return {"architectures": architectures}


def get_architecture(architecture_id: str) -> dict[str, object]:
    """Read one architecture's details from its current README and source tree."""
    return _detail(architecture_id, _root_catalog())


def compare_architectures(first_id: str, second_id: str) -> dict[str, object]:
    """Compare the README-derived detail groups for two distinct architectures."""
    if first_id == second_id:
        raise ValueError("Choose two different architectures")
    first = get_architecture(first_id)
    second = get_architecture(second_id)
    labels = {
        "components": "主要组件",
        "flow": "控制流程",
        "memory": "记忆机制",
        "tools": "工具能力",
    }
    differences = []
    for key, label in labels.items():
        first_value = first[key]
        second_value = second[key]
        differences.append({
            "key": key,
            "label": label,
            "first": first_value,
            "second": second_value,
            "changed": first_value != second_value,
        })
    return {"first": first, "second": second, "differences": differences}

