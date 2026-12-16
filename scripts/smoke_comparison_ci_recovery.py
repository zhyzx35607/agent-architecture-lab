#!/usr/bin/env python3
"""Run the real offline architecture comparison CLI against two local samples."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "scripts" / "compare_architectures.py"
DEFAULT_INPUT = ROOT / "examples" / "architecture_comparison" / "input"
ARCHITECTURES = ("01-stategraph-agent", "02-agent-handoff-runtime")


def _files(directory: Path) -> list[Path]:
    return sorted(
        (path for path in directory.rglob("*") if path.is_file() and not path.is_symlink()),
        key=lambda path: path.relative_to(directory).as_posix(),
    )


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _category(path: Path) -> str:
    return {
        ".md": "markdown",
        ".txt": "text",
        ".csv": "table",
    }.get(path.suffix.lower(), "other")


def _input_manifest(directory: Path) -> list[dict[str, str]]:
    return [
        {"path": path.relative_to(directory).as_posix(), "sha256": _sha256(path)}
        for path in _files(directory)
    ]


def _create_second_sample(directory: Path) -> None:
    nested = directory / "批次二"
    nested.mkdir(parents=True)
    (nested / "fixture.csv").write_text("kind,value\nsmoke,23\n", encoding="utf-8")
    (nested / "notes.md").write_text("# 离线样例\n用于比较恢复 smoke。\n", encoding="utf-8")
    (directory / "opaque.bin").write_bytes(b"offline fixture\x00")


def _write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _verify_run(input_directory: Path, results_directory: Path, stdout: str) -> dict[str, object]:
    comparison_path = results_directory / "comparison.json"
    if not comparison_path.is_file():
        raise RuntimeError("CLI did not create comparison.json")
    comparison = json.loads(comparison_path.read_text(encoding="utf-8"))
    expected_inputs = _input_manifest(input_directory)
    expected_outputs = {
        f"{_category(path)}/{path.relative_to(input_directory).as_posix()}": _sha256(path)
        for path in _files(input_directory)
    }

    if comparison.get("architectures") != list(ARCHITECTURES):
        raise RuntimeError("comparison.json did not record both real architecture entries")
    if comparison.get("input_digests_equal") is not True or comparison.get("winner") is not None:
        raise RuntimeError("comparison.json reported unequal inputs or an automatic winner")
    if comparison.get("task") != "local-file-sort":
        raise RuntimeError("comparison.json recorded an unexpected task")

    for architecture in ARCHITECTURES:
        run_directory = results_directory / architecture
        stats_path = run_directory / "stats.json"
        if not stats_path.is_file():
            raise RuntimeError(f"CLI did not create stats.json for {architecture}")
        stats = json.loads(stats_path.read_text(encoding="utf-8"))
        if comparison.get("results", {}).get(architecture) != stats:
            raise RuntimeError(f"comparison.json disagrees with {architecture}/stats.json")
        if stats.get("architecture") != architecture or stats.get("task") != "local-file-sort":
            raise RuntimeError(f"Unexpected architecture or task in {architecture}/stats.json")
        if (stats.get("completion_status") != "已完成"
                or stats.get("output_correctness") != "正确"):
            raise RuntimeError(f"{architecture} did not complete with correct outputs")
        if (stats.get("tool_calls") != 1 or stats.get("model_calls") != 0
                or not isinstance(stats.get("elapsed_ms"), (int, float))
                or stats["elapsed_ms"] <= 0):
            raise RuntimeError(f"{architecture} did not record the expected local execution metrics")
        if stats.get("input_files") != expected_inputs:
            raise RuntimeError(f"{architecture} did not receive the sample's exact input files")

        output_manifest = stats.get("output_files")
        if not isinstance(output_manifest, list):
            raise RuntimeError(f"{architecture} output manifest is missing")
        actual_outputs = {item.get("path"): item.get("sha256") for item in output_manifest}
        if actual_outputs != expected_outputs:
            raise RuntimeError(f"{architecture} output manifest does not match categorized inputs")
        for relative_path, expected_digest in expected_outputs.items():
            output_path = run_directory / "output" / relative_path
            if not output_path.is_file() or _sha256(output_path) != expected_digest:
                raise RuntimeError(f"{architecture} produced a missing or changed file: {relative_path}")
            if relative_path not in stdout:
                raise RuntimeError(f"CLI stdout omitted the actual output path {relative_path}")
        if f"{stats['elapsed_ms']:.3f}" not in stdout:
            raise RuntimeError(f"CLI stdout omitted the measured time for {architecture}")

    if stdout.count("已完成") < 2 or stdout.count("正确") < 2:
        raise RuntimeError("CLI stdout does not show the successful status of both architectures")
    if "两份输入摘要一致：是" not in stdout or "模型调用：0" not in stdout:
        raise RuntimeError("CLI stdout did not confirm equal inputs and zero model calls")
    return {
        "status": "passed",
        "input_files": len(expected_inputs),
        "output_files_per_architecture": len(expected_outputs),
        "architectures": list(ARCHITECTURES),
        "model_calls": 0,
    }


def _run_sample(name: str, input_directory: Path, sample_directory: Path, timeout: float) -> dict[str, object]:
    results_directory = sample_directory / "results"
    command = [
        sys.executable, "-X", "utf8", str(CLI),
        "--task", "local-file-sort",
        "--architectures", *ARCHITECTURES,
        "--input-dir", str(input_directory),
        "--output-dir", str(results_directory),
    ]
    record: dict[str, object] = {
        "sample": name,
        "input_directory": str(input_directory),
        "results_directory": str(results_directory),
        "cwd": str(ROOT),
        "argv": command,
        "command": shlex.join(command),
        "status": "failed",
        "returncode": None,
        "error": None,
    }
    _write_json(sample_directory / "command.json", record)

    environment = {
        key: value for key, value in os.environ.items()
        if key.upper() not in {"OPENAI_API_KEY", "OPENAI_BASE_URL"}
    }
    environment.update({"PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"})
    try:
        result = subprocess.run(
            command,
            cwd=ROOT,
            env=environment,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=timeout,
            check=False,
        )
        (sample_directory / "cli.stdout").write_text(result.stdout, encoding="utf-8")
        (sample_directory / "cli.stderr").write_text(result.stderr, encoding="utf-8")
        record["returncode"] = result.returncode
        if result.returncode != 0:
            raise RuntimeError(f"comparison CLI exited with status {result.returncode}: {result.stderr.strip()}")
        record["verification"] = _verify_run(input_directory, results_directory, result.stdout)
        record["status"] = "passed"
    except subprocess.TimeoutExpired as error:
        record["error"] = f"comparison CLI timed out after {timeout:g} seconds"
        for filename, content in (("cli.stdout", error.stdout), ("cli.stderr", error.stderr)):
            if content is not None:
                text = content.decode("utf-8", errors="replace") if isinstance(content, bytes) else content
                (sample_directory / filename).write_text(text, encoding="utf-8")
    except (OSError, RuntimeError, ValueError) as error:
        record["error"] = str(error)
    _write_json(sample_directory / "command.json", record)
    return record


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output-dir",
        type=Path,
        help="Retain commands, logs, and CLI outputs here (default: a retained system temporary directory)",
    )
    parser.add_argument("--timeout", type=float, default=30, help="Seconds allowed per CLI run")
    args = parser.parse_args(argv)
    if args.timeout <= 0:
        parser.error("--timeout must be positive")

    try:
        if args.output_dir is None:
            output_directory = Path(tempfile.mkdtemp(prefix="comparison-ci-recovery-")).resolve()
        else:
            output_directory = args.output_dir.expanduser().resolve()
            if output_directory.exists() and any(output_directory.iterdir()):
                parser.error(f"output directory must be empty: {output_directory}")
            output_directory.mkdir(parents=True, exist_ok=True)

        sample_one_directory = output_directory / "sample-1-default"
        sample_two_directory = output_directory / "sample-2-mixed-files"
        sample_one_directory.mkdir()
        sample_two_input = sample_two_directory / "input"
        _create_second_sample(sample_two_input)

        if not DEFAULT_INPUT.is_dir() or not _files(DEFAULT_INPUT):
            raise RuntimeError(f"Repository sample input is missing or empty: {DEFAULT_INPUT}")
        results = [
            _run_sample("repository-default", DEFAULT_INPUT, sample_one_directory, args.timeout),
            _run_sample("nested-mixed-files", sample_two_input, sample_two_directory, args.timeout),
        ]
        summary = {
            "status": "passed" if all(result["status"] == "passed" for result in results) else "failed",
            "python": sys.executable,
            "results": results,
        }
        _write_json(output_directory / "summary.json", summary)
        passed = sum(result["status"] == "passed" for result in results)
        for result in results:
            print(f"{result['status'].upper()} {result['sample']}")
        print(f"Architecture comparison smoke passed: {passed}/2")
        print(f"Artifacts saved to {output_directory}")
        return 0 if passed == len(results) else 1
    except (OSError, RuntimeError) as error:
        print(f"Architecture comparison smoke failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
