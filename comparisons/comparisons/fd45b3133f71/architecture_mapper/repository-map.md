# Repository map

Task: Inspect this repository and explain its entry points, verification flow, and trace format.

Shared context: Focus on useful evidence for someone extending the local agent tooling.

## Entry points and organization

The repository README documents eight standalone architecture experiments and identifies the local verification and replay entry points.

## Verification flow

`run_checks.py` discovers each architecture project, runs its unit tests and offline demo, validates trace output, then runs shared SDK and replay checks. This makes it the repository-wide verification entry point.

## Evidence collected

The README and verification runner were read directly through the configured repository tools. The README describes the eight experiments and documents `python run_checks.py`. The runner executes each experiment's tests and offline demo, validates its trace, then runs shared tests.

### Verification runner evidence

```python
"""Run every offline suite and demo, calibrate the replay schema, and update the matrix."""

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

from benchmarks.compare_all import write_matrix
from shared_sdk.trace import ARCHITECTURES, load_trace

ROOT = Path(__file__).resolve().parent
PROJECTS = ARCHITECTURES
MIN_TESTS = 200


def run(directory, env, arguments):
    result = subprocess.run(
        [sys.executable, "-X", "utf8", *arguments], cwd=directory, env=env,
        capture_output=True, text=True, encoding="utf-8", timeout=180,
    )
    print(result.stdout, end="", flush=True)
    print(result.stderr, end="", file=sys.stderr, flush=True)
    return result


def verify(scratch, report, export, env):
 …
```
