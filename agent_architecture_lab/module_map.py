import ast
import os
import subprocess
import tokenize
from collections import defaultdict, deque
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory


_IGNORED_DIRECTORIES = {
    "__pycache__",
    "build",
    "bower_components",
    "deps",
    "dependencies",
    "dist",
    "dist-packages",
    "env",
    "node_modules",
    "site-packages",
    "third-party",
    "third_party",
    "vendor",
    "vendors",
    "venv",
    "virtualenv",
}


def analyze_modules(root: Path) -> dict:
    root = Path(root)
    if root.is_symlink() or not root.is_dir():
        return {"nodes": [], "edges": [], "skipped": []}

    root = root.absolute()
    records = []
    skipped = []

    for directory, directories, filenames in os.walk(root, topdown=True, followlinks=False):
        directory_path = Path(directory)
        directories[:] = sorted(
            name
            for name in directories
            if not name.startswith(".")
            and name.lower() not in _IGNORED_DIRECTORIES
            and not (directory_path / name).is_symlink()
        )

        for filename in sorted(filenames):
            if not filename.endswith(".py"):
                continue

            file_path = directory_path / filename
            if file_path.is_symlink():
                continue

            relative_path = file_path.relative_to(root).as_posix()
            path_parts = list(Path(relative_path).parts)
            if path_parts and path_parts[0] == "src":
                path_parts = path_parts[1:]

            is_package = filename == "__init__.py"
            if is_package:
                path_parts = path_parts[:-1]
            else:
                path_parts[-1] = Path(path_parts[-1]).stem

            is_root_package = is_package and not path_parts
            module_id = ".".join(path_parts) or "__init__"

            try:
                with tokenize.open(file_path) as source_file:
                    source = source_file.read()
                tree = ast.parse(source)
            except (OSError, SyntaxError, UnicodeError):
                skipped.append(relative_path)
                continue

            records.append((module_id, relative_path, tree, is_package, is_root_package))

    records.sort(key=lambda record: (record[0], record[1]))
    modules = {}
    for record in records:
        modules.setdefault(record[0], record)

    edges = {}

    def add_edge(source: str, target: str, line: int) -> None:
        if target in modules:
            key = (source, target)
            edges[key] = min(line, edges.get(key, line))

    for source, _, tree, is_package, is_root_package in modules.values():
        if is_root_package:
            package_parts = []
        elif is_package:
            package_parts = source.split(".")
        else:
            package_parts = source.split(".")[:-1]

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    add_edge(source, alias.name, node.lineno)
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    if node.level > len(package_parts) + int(is_root_package):
                        continue
                    prefix_length = len(package_parts) - node.level + 1
                    base_parts = package_parts[:max(prefix_length, 0)]
                else:
                    base_parts = []

                if node.module:
                    base_parts.extend(node.module.split("."))
                base = ".".join(base_parts)

                for alias in node.names:
                    child_parts = base_parts + ([alias.name] if alias.name != "*" else [])
                    child = ".".join(child_parts)
                    target = child if child in modules else base
                    add_edge(source, target, node.lineno)

    nodes = [
        {"id": module_id, "path": record[1]}
        for module_id, record in sorted(modules.items())
    ]
    edge_list = [
        {"source": source, "target": target, "line": line}
        for (source, target), line in sorted(edges.items())
    ]
    return {"nodes": nodes, "edges": edge_list, "skipped": sorted(skipped)}


def _run_git(root: Path, *arguments: str) -> bytes:
    completed = subprocess.run(
        ["git", "-C", str(root), *arguments],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if completed.returncode:
        detail = os.fsdecode(completed.stderr).strip()
        raise ValueError(detail or "Git command failed")
    return completed.stdout


def _workspace_git_path(path: bytes, workspace_prefix: bytes) -> str | None:
    if workspace_prefix:
        prefix = workspace_prefix + b"/"
        if not path.startswith(prefix):
            return None
        path = path[len(prefix):]
    if not path.endswith(b".py"):
        return None
    return os.fsdecode(path)


def _changed_git_paths(diff: bytes, workspace_prefix: bytes) -> set[str]:
    fields = diff.split(b"\0")
    paths = set()
    index = 0
    while index < len(fields) - 1:
        status = fields[index]
        index += 1
        path_count = 2 if status.startswith((b"R", b"C")) else 1
        for _ in range(path_count):
            if index >= len(fields) - 1:
                break
            path = _workspace_git_path(fields[index], workspace_prefix)
            if path is not None:
                paths.add(path)
            index += 1
    return paths


def _analyze_git_revision(root: Path, workspace_prefix: bytes, revision: str) -> dict:
    tree = _run_git(root, "ls-tree", "-r", "-z", "--full-tree", revision)
    blobs = []
    for entry in tree.split(b"\0"):
        if not entry:
            continue
        metadata, separator, git_path = entry.partition(b"\t")
        if not separator:
            continue
        mode, object_type, object_id = metadata.split(b" ", 2)
        if mode not in (b"100644", b"100755") or object_type != b"blob":
            continue
        relative_path = _workspace_git_path(git_path, workspace_prefix)
        if relative_path is not None:
            blobs.append((relative_path, object_id))

    with TemporaryDirectory(prefix="module-map-baseline-") as temporary:
        snapshot = Path(temporary).resolve()
        if blobs:
            input_data = b"".join(object_id + b"\n" for _, object_id in blobs)
            completed = subprocess.run(
                ["git", "-C", str(root), "cat-file", "--batch"],
                input=input_data,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
            )
            if completed.returncode:
                detail = os.fsdecode(completed.stderr).strip()
                raise ValueError(detail or "Git could not read baseline files")

            output = completed.stdout
            offset = 0
            for relative_path, expected_object_id in blobs:
                header_end = output.find(b"\n", offset)
                if header_end < 0:
                    raise ValueError("Git returned an incomplete baseline object")
                header = output[offset:header_end].split()
                if len(header) != 3 or header[0] != expected_object_id or header[1] != b"blob":
                    raise ValueError("Git returned an invalid baseline object")
                size = int(header[2])
                content_start = header_end + 1
                content_end = content_start + size
                if content_end >= len(output) or output[content_end:content_end + 1] != b"\n":
                    raise ValueError("Git returned a truncated baseline object")
                target = snapshot.joinpath(*PurePosixPath(relative_path).parts).resolve()
                if not target.is_relative_to(snapshot):
                    raise ValueError("基线包含不受支持的工作区路径")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(output[content_start:content_end])
                offset = content_end + 1
        return analyze_modules(snapshot)


def analyze_change_impact(root: Path, base: str = "HEAD") -> dict:
    root = Path(root)
    if root.is_symlink() or not root.is_dir():
        raise ValueError("root must be an existing directory and cannot be a symlink")
    if not isinstance(base, str) or not base.strip():
        raise ValueError("base must be a non-empty Git revision")

    workspace = root.resolve()
    git_root_output = _run_git(workspace, "rev-parse", "--show-toplevel")
    git_root = Path(os.fsdecode(git_root_output).rstrip("\r\n")).resolve()
    try:
        workspace_relative = workspace.relative_to(git_root)
    except ValueError as exc:
        raise ValueError("root must be inside a Git working tree") from exc
    workspace_prefix = os.fsencode(workspace_relative.as_posix()) if workspace_relative.parts else b""

    revision_output = _run_git(
        git_root,
        "rev-parse",
        "--verify",
        "--end-of-options",
        f"{base.strip()}^{{commit}}",
    )
    revision = os.fsdecode(revision_output).strip()
    diff = _run_git(
        git_root,
        "diff",
        "--name-status",
        "-z",
        "--find-renames",
        revision,
        "--",
    )
    changed_paths = _changed_git_paths(diff, workspace_prefix)
    untracked = _run_git(
        git_root, "ls-files", "--others", "--exclude-standard", "-z"
    )
    for git_path in untracked.split(b"\0"):
        if git_path:
            relative_path = _workspace_git_path(git_path, workspace_prefix)
            if relative_path is not None:
                changed_paths.add(relative_path)

    if not changed_paths:
        return {"changed_modules": [], "affected_modules": []}

    current_map = analyze_modules(workspace)
    baseline_map = _analyze_git_revision(git_root, workspace_prefix, revision)
    nodes_by_id = {}
    module_ids_by_path = {}
    for module_map in (baseline_map, current_map):
        for node in module_map["nodes"]:
            nodes_by_id[node["id"]] = node
            module_ids_by_path[node["path"]] = node["id"]

    changed_modules = sorted(
        (module_ids_by_path[path], path)
        for path in changed_paths
        if path in module_ids_by_path
    )
    changed_module_rows = [
        {"id": module_id, "path": path}
        for module_id, path in changed_modules
    ]
    changed_ids = {module_id for module_id, _ in changed_modules}

    reverse_dependencies = defaultdict(set)
    for module_map in (baseline_map, current_map):
        for edge in module_map["edges"]:
            reverse_dependencies[edge["target"]].add(edge["source"])

    impact_paths = {}
    for changed_id in sorted(changed_ids):
        paths = {changed_id: (changed_id,)}
        pending = deque([changed_id])
        while pending:
            target = pending.popleft()
            for dependent in sorted(reverse_dependencies[target]):
                if dependent in paths:
                    continue
                paths[dependent] = (dependent, *paths[target])
                pending.append(dependent)
        for module_id, dependency_path in paths.items():
            if module_id in changed_ids:
                continue
            previous = impact_paths.get(module_id)
            if previous is None or (len(dependency_path), dependency_path) < (
                len(previous), previous
            ):
                impact_paths[module_id] = dependency_path

    affected_modules = [
        {
            "id": module_id,
            "path": nodes_by_id[module_id]["path"],
            "dependency_path": list(impact_paths[module_id]),
        }
        for module_id in sorted(impact_paths)
        if module_id in nodes_by_id
    ]
    return {
        "changed_modules": changed_module_rows,
        "affected_modules": affected_modules,
    }


def rank_coupling_hotspots(module_map: dict, limit: int = 10) -> list[dict]:
    if not isinstance(limit, int) or isinstance(limit, bool) or limit <= 0:
        raise ValueError("limit must be a positive integer")

    depended_on_by = defaultdict(set)
    dependencies = defaultdict(set)
    distinct_edges = {
        (edge["source"], edge["target"]) for edge in module_map["edges"]
    }
    for source, target in distinct_edges:
        depended_on_by[target].add(source)
        dependencies[source].add(target)

    rows = []
    for node in module_map["nodes"]:
        module_id = node["id"]
        fan_in = len(depended_on_by[module_id])
        fan_out = len(dependencies[module_id])
        rows.append({
            "id": module_id,
            "path": node["path"],
            "depended_on_by": fan_in,
            "dependencies": fan_out,
            "total_associations": fan_in + fan_out,
        })

    rows.sort(key=lambda row: (
        -row["total_associations"],
        -row["depended_on_by"],
        -row["dependencies"],
        row["id"],
        row["path"],
    ))
    return rows[:limit]


def find_dependency_path(module_map: dict, start: str, end: str) -> dict:
    known_modules = {node["id"] for node in module_map["nodes"]}
    if start not in known_modules:
        return {"status": "missing_start", "path": [], "shortest_paths": 0}
    if end not in known_modules:
        return {"status": "missing_end", "path": [], "shortest_paths": 0}
    if start == end:
        return {"status": "same", "path": [start], "shortest_paths": 1}

    dependencies = {module_id: set() for module_id in known_modules}
    for edge in module_map["edges"]:
        source = edge["source"]
        target = edge["target"]
        if source in known_modules and target in known_modules:
            dependencies[source].add(target)

    distances = {start: 0}
    path_counts = {start: 1}
    parents = {start: None}
    pending = deque([start])

    while pending:
        source = pending.popleft()
        next_distance = distances[source] + 1
        for target in sorted(dependencies[source]):
            if target not in distances:
                distances[target] = next_distance
                path_counts[target] = path_counts[source]
                parents[target] = source
                pending.append(target)
            elif distances[target] == next_distance:
                path_counts[target] += path_counts[source]

    if end not in distances:
        return {"status": "unreachable", "path": [], "shortest_paths": 0}
    path = []
    current = end
    while current is not None:
        path.append(current)
        current = parents[current]
    path.reverse()
    return {
        "status": "found",
        "path": path,
        "shortest_paths": path_counts[end],
    }


def find_dependency_cycles(module_map: dict) -> list[dict]:
    module_ids = sorted({node["id"] for node in module_map["nodes"]})
    known_modules = set(module_ids)
    dependencies = {module_id: set() for module_id in module_ids}
    dependents = {module_id: set() for module_id in module_ids}
    for edge in module_map["edges"]:
        source = edge["source"]
        target = edge["target"]
        if source in known_modules and target in known_modules:
            dependencies[source].add(target)
            dependents[target].add(source)

    visited = set()
    finished = []
    for start in module_ids:
        if start in visited:
            continue
        visited.add(start)
        pending = [(start, iter(dependencies[start]))]
        while pending:
            current, targets = pending[-1]
            target = next(targets, None)
            if target is None:
                finished.append(current)
                pending.pop()
            elif target not in visited:
                visited.add(target)
                pending.append((target, iter(dependencies[target])))

    components = []
    visited.clear()
    for start in reversed(finished):
        if start in visited:
            continue
        component = set()
        visited.add(start)
        pending = [start]
        while pending:
            current = pending.pop()
            component.add(current)
            for source in dependents[current]:
                if source not in visited:
                    visited.add(source)
                    pending.append(source)
        if len(component) > 1 or start in dependencies[start]:
            components.append(component)

    cycles = []
    for component in components:
        component_dependencies = {
            module_id: sorted(dependencies[module_id] & component)
            for module_id in component
        }
        for start in sorted(component):
            if not any(source >= start for source in dependents[start] & component):
                continue
            path = [start]
            visited = {start}
            pending = [iter(component_dependencies[start])]
            while pending:
                target = next(pending[-1], None)
                if target is None:
                    pending.pop()
                    visited.remove(path.pop())
                elif target == start:
                    cycles.append({"modules": path.copy(), "path": [*path, start]})
                elif target > start and target not in visited:
                    visited.add(target)
                    path.append(target)
                    pending.append(iter(component_dependencies[target]))

    cycles.sort(key=lambda cycle: tuple(cycle["path"]))
    return cycles


def compare_dependency_architectures(before_root: Path, after_root: Path) -> dict:
    roots = []
    for label, value in (("基线目录", before_root), ("当前目录", after_root)):
        root = Path(value)
        if root.is_symlink() or not root.is_dir():
            raise ValueError(
                f"{label}必须是存在的普通目录（不接受符号链接）：{root}"
            )
        roots.append(root.absolute())
    before_path, after_path = roots

    before_graph = analyze_modules(before_path)
    after_graph = analyze_modules(after_path)

    def dependency_rows(graph):
        module_paths = {node["id"]: node["path"] for node in graph["nodes"]}
        return {
            (edge["source"], edge["target"]): {
                "source": edge["source"],
                "target": edge["target"],
                "source_path": module_paths[edge["source"]],
                "target_path": module_paths[edge["target"]],
                "line": edge["line"],
            }
            for edge in graph["edges"]
        }

    before_dependencies = dependency_rows(before_graph)
    after_dependencies = dependency_rows(after_graph)

    def cycle_rows(graph, dependencies):
        rows = {}
        for cycle in find_dependency_cycles(graph):
            signature = tuple(cycle["path"])
            edges = []
            for source, target in zip(cycle["path"], cycle["path"][1:]):
                dependency = dependencies[(source, target)]
                edges.append({
                    "source": source,
                    "target": target,
                    "path": dependency["source_path"],
                    "line": dependency["line"],
                })
            rows[signature] = {
                "modules": cycle["modules"],
                "path": cycle["path"],
                "edges": edges,
            }
        return rows

    before_cycles = cycle_rows(before_graph, before_dependencies)
    after_cycles = cycle_rows(after_graph, after_dependencies)
    added_cycles = [after_cycles[key] for key in sorted(after_cycles.keys() - before_cycles.keys())]
    removed_cycles = [before_cycles[key] for key in sorted(before_cycles.keys() - after_cycles.keys())]

    def cycle_dependency_keys(cycles):
        return {
            (edge["source"], edge["target"])
            for cycle in cycles
            for edge in cycle["edges"]
        }

    added_cycle_dependencies = cycle_dependency_keys(added_cycles)
    removed_cycle_dependencies = cycle_dependency_keys(removed_cycles)
    added_dependencies = [
        after_dependencies[key]
        for key in sorted(after_dependencies.keys() - before_dependencies.keys())
        if key not in added_cycle_dependencies
    ]
    removed_dependencies = [
        before_dependencies[key]
        for key in sorted(before_dependencies.keys() - after_dependencies.keys())
        if key not in removed_cycle_dependencies
    ]

    return {
        "before": str(before_path),
        "after": str(after_path),
        "before_root": str(before_path),
        "after_root": str(after_path),
        "added_dependencies": added_dependencies,
        "removed_dependencies": removed_dependencies,
        "added_cycles": added_cycles,
        "removed_cycles": removed_cycles,
        "has_changes": bool(
            added_dependencies or removed_dependencies or added_cycles or removed_cycles
        ),
    }


def find_dependency_cycle_groups(module_map: dict) -> list[dict]:
    module_ids = sorted({node["id"] for node in module_map["nodes"]})
    known_modules = set(module_ids)
    dependencies = {module_id: set() for module_id in module_ids}
    dependents = {module_id: set() for module_id in module_ids}
    for edge in module_map["edges"]:
        source = edge["source"]
        target = edge["target"]
        if source in known_modules and target in known_modules:
            dependencies[source].add(target)
            dependents[target].add(source)

    visited = set()
    finished = []
    for start in module_ids:
        if start in visited:
            continue
        visited.add(start)
        pending = [(start, iter(sorted(dependencies[start])))]
        while pending:
            current, targets = pending[-1]
            target = next(targets, None)
            if target is None:
                finished.append(current)
                pending.pop()
            elif target not in visited:
                visited.add(target)
                pending.append((target, iter(sorted(dependencies[target]))))

    components = []
    visited.clear()
    for start in reversed(finished):
        if start in visited:
            continue
        component = set()
        visited.add(start)
        pending = [start]
        while pending:
            current = pending.pop()
            component.add(current)
            for source in sorted(dependents[current], reverse=True):
                if source not in visited:
                    visited.add(source)
                    pending.append(source)
        if len(component) > 1 or start in dependencies[start]:
            components.append(component)

    cycle_groups = []
    for component in components:
        start = min(component)
        if len(component) == 1:
            path = [start, start]
        else:
            path = [start]
            visited_path = {start}
            pending = [(start, iter(sorted(dependencies[start] & component)))]
            while pending:
                current, targets = pending[-1]
                target = next(targets, None)
                if target is None:
                    pending.pop()
                    if len(path) > 1:
                        visited_path.remove(path.pop())
                elif target == start:
                    path.append(start)
                    break
                elif target not in visited_path:
                    visited_path.add(target)
                    path.append(target)
                    pending.append((target, iter(sorted(dependencies[target] & component))))
        cycle_groups.append({"modules": sorted(component), "path": path})

    cycle_groups.sort(key=lambda group: tuple(group["modules"]))
    return cycle_groups


def export_dependency_cycle_markdown(module_map: dict) -> str:
    """Render a stable Markdown report for the graph's dependency cycle groups."""
    module_paths = {node["id"]: node["path"] for node in module_map["nodes"]}
    edge_lines = {}
    for edge in module_map["edges"]:
        pair = (edge["source"], edge["target"])
        if pair not in edge_lines or edge["line"] < edge_lines[pair]:
            edge_lines[pair] = edge["line"]

    cycle_groups = find_dependency_cycle_groups(module_map)
    lines = [
        "# 模块循环依赖报告",
        "",
        f"- 循环组数：{len(cycle_groups)}",
        "",
    ]
    if not cycle_groups:
        lines.append("未发现循环依赖。")
        return "\n".join(lines) + "\n"

    for index, group in enumerate(cycle_groups, start=1):
        lines.extend((f"## 循环组 {index}", "", "成员模块："))
        for module_id in group["modules"]:
            lines.append(f"- {module_id}（{module_paths[module_id]}）")

        closed_path = group["path"]
        lines.extend(("", f"代表闭环路径：{' -> '.join(closed_path)}", "", "闭环导入位置："))
        for source, target in zip(closed_path, closed_path[1:]):
            lines.append(
                f"- {module_paths[source]}:{edge_lines[(source, target)]}："
                f"{source} -> {target}"
            )
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"
