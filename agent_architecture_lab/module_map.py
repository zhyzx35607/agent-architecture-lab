import ast
import os
import tokenize
from collections import defaultdict, deque
from pathlib import Path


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
