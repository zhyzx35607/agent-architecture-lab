"""Keep standalone prototype imports separate during repository-wide tests."""

from contextlib import contextmanager
from pathlib import Path
import sys

import pytest

from shared_sdk.trace import ARCHITECTURES


ROOT = Path(__file__).resolve().parent
PROTOTYPE_MODULES = {}


@contextmanager
def prototype_imports(path):
    project = next((ROOT / name for name in ARCHITECTURES
                    if path.is_relative_to(ROOT / name)), None)
    if project is None:
        yield
        return

    local_names = {entry.stem for entry in project.glob("*.py")}
    local_names.update(entry.name for entry in project.iterdir()
                       if (entry / "__init__.py").is_file())
    saved_path = sys.path[:]
    saved_modules = {name: module for name, module in tuple(sys.modules.items())
                     if name.partition(".")[0] in local_names}
    for name in saved_modules:
        del sys.modules[name]
    sys.modules.update(PROTOTYPE_MODULES.get(project, {}))
    sys.path.insert(0, str(project))
    try:
        yield
    finally:
        local_modules = {name: module for name, module in tuple(sys.modules.items())
                         if name.partition(".")[0] in local_names}
        PROTOTYPE_MODULES[project] = local_modules
        for name in local_modules:
            del sys.modules[name]
        sys.modules.update(saved_modules)
        sys.path[:] = saved_path


@pytest.hookimpl(hookwrapper=True)
def pytest_make_collect_report(collector):
    with prototype_imports(collector.path):
        yield


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_protocol(item):
    with prototype_imports(item.path):
        yield
