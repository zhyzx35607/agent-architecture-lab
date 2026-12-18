"""用真实 CLI、Workflow Studio 服务与已有 Chromium 验证节点详情。"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
from time import monotonic
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "agent_architecture_lab.workflow_canvas"
BROWSER_WORKFLOW_NAME = "node-details-smoke"
BROWSER_TEMPLATE = "Summarize {{reviewed_context}}\n保留关键事实。"
BROWSER_CONFIGURATION = {
    "model": "gpt-4o-mini",
    "template": BROWSER_TEMPLATE,
    "settings": {"enabled": False, "limit": 0, "tags": ["draft", "审核"]},
}


def run_cli(*arguments):
    environment = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    return subprocess.run(
        [sys.executable, "-X", "utf8", "-m", PACKAGE, *map(str, arguments)],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=15,
        check=False,
    )


def load_node_details(source, node_id):
    completed = run_cli("node-details", source, "--node", node_id)
    assert completed.returncode == 0, completed.stderr or completed.stdout
    assert completed.stderr == "", completed.stderr
    details = json.loads(completed.stdout)
    assert isinstance(details, dict), details
    assert details["id"] == node_id, details
    return details


def start_server(directory):
    environment = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    process = subprocess.Popen(
        [sys.executable, "-X", "utf8", "-m", "workflow_studio", "serve",
         "--directory", str(directory), "--port", "0"],
        cwd=ROOT,
        env=environment,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        bufsize=1,
    )
    output_queue = Queue()

    def read_output():
        for line in process.stdout:
            output_queue.put(line)
        output_queue.put(None)

    Thread(target=read_output, daemon=True).start()
    deadline = monotonic() + 15
    output = []
    try:
        while monotonic() < deadline:
            try:
                line = output_queue.get(timeout=0.1)
            except Empty:
                if process.poll() is not None:
                    break
                continue
            if line is None:
                break
            output.append(line)
            match = re.search(r"https?://[^\s]+", line)
            if match:
                return process, match.group(0).rstrip("/.,)")
        raise RuntimeError("Workflow Studio 未在 15 秒内启动：" + "".join(output))
    except BaseException:
        stop_server(process)
        raise


def stop_server(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def find_chromium():
    configured_binary = os.environ.get("CHROME_BIN")
    if configured_binary:
        candidate = Path(configured_binary).expanduser()
        if candidate.is_file():
            return candidate
    for executable in ("chromium", "chromium-browser", "google-chrome", "chrome"):
        candidate = shutil.which(executable)
        if candidate:
            return Path(candidate)
    roots = [Path.home() / ".cache" / "ms-playwright",
             Path.home() / "Library" / "Caches" / "ms-playwright"]
    configured = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if configured and configured != "0":
        roots.insert(0, Path(configured).expanduser())
    if os.environ.get("LOCALAPPDATA"):
        roots.append(Path(os.environ["LOCALAPPDATA"]) / "ms-playwright")
    patterns = (
        "chromium-*/chrome-linux*/chrome",
        "chromium-*/chrome-linux*/headless_shell",
        "chromium-*/chrome-win*/chrome.exe",
        "chromium-*/chrome-mac*/Chromium.app/Contents/MacOS/Chromium",
        "chromium_headless_shell-*/chrome-linux*/headless_shell",
        "chromium_headless_shell-*/chrome-win*/headless_shell.exe",
        "chromium_headless_shell-*/chrome-mac*/headless_shell",
    )
    for root in roots:
        for candidate in sorted(
            {path for pattern in patterns for path in root.glob(pattern)}, reverse=True
        ):
            if candidate.is_file():
                return candidate
    raise RuntimeError("未找到已有 Chromium；请设置 PLAYWRIGHT_BROWSERS_PATH 或 CHROME_BIN。不会下载浏览器。")


def save_browser_workflow(base_url):
    workflow = {
        "name": BROWSER_WORKFLOW_NAME,
        "nodes": [
            {"id": "collect_context", "type": "prompt", "label": "Collect context",
             "template": "Review {{question}}", "x": 60, "y": 70},
            {"id": "prepare_prompt", "type": "prompt", "label": "Prepare request",
             **BROWSER_CONFIGURATION, "x": 360, "y": 70},
            {"id": "result_node", "type": "output", "label": "Smoke result",
             "template": "Result: {{summary_text}}", "x": 660, "y": 70},
        ],
        "edges": [
            {"from": "collect_context", "to": "prepare_prompt", "input": "reviewed_context"},
            {"from": "prepare_prompt", "to": "result_node", "input": "summary_text"},
        ],
    }
    request = Request(
        base_url + "/api/canvas/workflows",
        data=json.dumps({"name": BROWSER_WORKFLOW_NAME, "workflow": workflow}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(request, timeout=10) as response:
        assert response.status == 200, response.status
        assert json.load(response)["name"] == BROWSER_WORKFLOW_NAME
    return workflow


def verify_browser(base_url, import_source):
    try:
        from playwright.sync_api import expect, sync_playwright
    except ImportError:
        raise RuntimeError("需要已安装的 Playwright 才能验证真实画布；不会安装依赖或下载浏览器。") from None

    browser_errors = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True, executable_path=str(find_chromium()))
        try:
            page = browser.new_page(viewport={"width": 1440, "height": 1000})

            def expect_prompt_details(prefix):
                configuration = page.locator(f"#{prefix}Configuration")
                expect(configuration).to_be_visible()
                expect(configuration).to_contain_text('"settings"')
                actual = json.loads(configuration.inner_text())
                assert actual == BROWSER_CONFIGURATION, actual
                expect(configuration.locator("input, textarea, select, [contenteditable=true]")).to_have_count(0)
                for suffix, fragments in (
                    ("Inputs", ("collect_context", "reviewed_context")),
                    ("Outputs", ("result_node", "summary_text")),
                ):
                    connections = page.locator(f"#{prefix}{suffix}")
                    expect(connections).to_be_visible()
                    for fragment in fragments:
                        expect(connections).to_contain_text(fragment)
                expect(page.locator(f"#{prefix}Missing")).to_be_hidden()

            page.on("console", lambda message: browser_errors.append(f"console.error: {message.text}")
                    if message.type == "error" else None)
            page.on("pageerror", lambda error: browser_errors.append(f"pageerror: {error}"))
            page.on("response", lambda response: browser_errors.append(f"HTTP {response.status}: {response.url}")
                    if 500 <= response.status < 600 else None)
            response = page.goto(
                f"{base_url}/canvas?workflow={BROWSER_WORKFLOW_NAME}",
                wait_until="domcontentloaded",
            )
            assert response.status == 200, response.status
            expect(page.locator("#workflowName")).to_have_value(BROWSER_WORKFLOW_NAME)
            expect(page.locator("#canvas .node")).to_have_count(3)
            expect(page.locator("#canvas .edge")).to_have_count(2)

            page.get_by_role("button", name="Prepare request 节点", exact=True).click()
            inspector = page.locator("#nodeInspector")
            expect(inspector).to_be_visible()
            expect(page.locator("#inspectorTitle")).to_have_text("提示节点")
            expect(inspector.get_by_label("提示模板", exact=True)).to_have_value(BROWSER_TEMPLATE)
            expect(inspector.get_by_label("模型", exact=True)).to_have_value("gpt-4o-mini")
            expect(inspector.get_by_role("heading", name="输入映射", exact=True)).to_be_visible()
            mappings = inspector.locator(".mapping")
            expect(mappings).to_have_count(1)
            expect(mappings.locator("select")).to_have_value("collect_context")
            expect(mappings.get_by_label("输入字段名", exact=True)).to_have_value("reviewed_context")
            expect_prompt_details("nodeDetails")

            template_editor = inspector.get_by_label("提示模板", exact=True)
            template_editor.fill("")
            missing = page.locator("#nodeDetailsMissing")
            expect(missing).to_be_visible()
            expect(missing).to_contain_text("缺少")
            expect(missing).to_contain_text("template")
            template_editor.fill(BROWSER_TEMPLATE)
            expect_prompt_details("nodeDetails")

            page.get_by_role("button", name="Smoke result 节点", exact=True).click()
            mappings = inspector.locator(".mapping")
            expect(mappings).to_have_count(1)
            expect(mappings.locator("select")).to_have_value("prepare_prompt")
            expect(mappings.get_by_label("输入字段名", exact=True)).to_have_value("summary_text")
            expect(page.locator("#nodeDetailsInputs")).to_contain_text("prepare_prompt")
            expect(page.locator("#nodeDetailsInputs")).to_contain_text("summary_text")

            page.locator("#workflowImportFile").set_input_files(import_source)
            dialog = page.locator("#workflowImportDialog")
            expect(dialog).to_be_visible()
            expect(dialog.locator(".workflow-import-node")).to_have_count(3)
            expect(dialog.locator(".edge")).to_have_count(2)
            missing = page.locator("#workflowImportNodeDetailsMissing")
            expect(missing).to_be_visible()
            expect(missing).to_contain_text("缺少")
            expect(missing).to_contain_text("template")
            expect(page.locator("#workflowImportNodeDetailsConfiguration")).to_have_text("{}")

            dialog.get_by_role("button", name="编辑 Prepare request 节点配置", exact=True).click()
            expect_prompt_details("workflowImportNodeDetails")
            dialog.get_by_role("button", name="编辑 Smoke result 节点配置", exact=True).click()
            expect(page.locator("#workflowImportNodeDetailsInputs")).to_contain_text("prepare_prompt")
            expect(page.locator("#workflowImportNodeDetailsInputs")).to_contain_text("summary_text")
            dialog.get_by_role("button", name="编辑 Collect context 节点配置", exact=True).click()
            expect(missing).to_be_visible()
            expect(page.locator("#workflowImportNodeDetailsOutputs")).to_contain_text("prepare_prompt")
            expect(page.locator("#workflowImportNodeDetailsOutputs")).to_contain_text("reviewed_context")

            node_editor = dialog.locator("#workflowImportNodeConfig")
            configured_node = json.loads(node_editor.input_value())
            configured_node["template"] = "Review {{question}}"
            node_editor.fill(json.dumps(configured_node, ensure_ascii=False))
            dialog.locator("#applyWorkflowImportNode").click()
            expect(missing).to_be_hidden()
            actual = json.loads(page.locator("#workflowImportNodeDetailsConfiguration").inner_text())
            assert actual == {"template": "Review {{question}}"}, actual
            expect(dialog.locator(".edge")).to_have_count(2)
            dialog.locator("#cancelWorkflowImport").click()
            expect(dialog).to_be_hidden()
            expect(page.locator("#workflowName")).to_have_value(BROWSER_WORKFLOW_NAME)
            expect(page.locator("#canvas .node")).to_have_count(3)
            expect(page.locator("#canvas .edge")).to_have_count(2)
        finally:
            browser.close()
    assert not browser_errors, "浏览器错误：" + "; ".join(browser_errors)
    print("真实 /canvas 与导入预览已核验完整配置、输入/输出连线、缺配置提示及编辑同步；浏览器错误为零。")


def main():
    workflow_yaml = (
        "name: Node details smoke\n"
        "nodes:\n"
        "  - id: bare_review\n"
        "    type: prompt\n"
        "    label: Empty review configuration\n"
        "  - id: prepare_prompt\n"
        "    type: prompt\n"
        "    label: Prepare request\n"
        "    model: smoke-model\n"
        "    template: Summarize {{question}}\n"
        "  - id: result_node\n"
        "    type: output\n"
        "    label: Smoke result\n"
        '    template: "Result: {{prepare_prompt}}"\n'
        "edges:\n"
        "  - from: bare_review\n"
        "    to: prepare_prompt\n"
        "    input: reviewed_context\n"
        "  - from: prepare_prompt\n"
        "    to: result_node\n"
        "    input: summary_text\n"
    )

    with tempfile.TemporaryDirectory(
        prefix="architecture-node-details-smoke-", dir=os.environ.get("TMPDIR")
    ) as temporary:
        temporary_root = Path(temporary)
        source = temporary_root / "workflow.yaml"
        source.write_text(workflow_yaml, encoding="utf-8")

        configured = load_node_details(source, "prepare_prompt")
        assert configured["configuration"] == {
            "model": "smoke-model",
            "template": "Summarize {{question}}",
        }, configured
        assert configured["inputs"] == [
            {"from": "bare_review", "input": "reviewed_context", "when": None}
        ], configured
        assert configured["outputs"] == [
            {"to": "result_node", "input": "summary_text", "when": None}
        ], configured
        assert configured["configuration_prompt"] is None, configured

        empty_configuration = load_node_details(source, "bare_review")
        assert empty_configuration["configuration"] == {}, empty_configuration
        assert empty_configuration["missing_configuration"] == ["template"], empty_configuration
        prompt = empty_configuration["configuration_prompt"]
        assert isinstance(prompt, str) and "template" in prompt, empty_configuration

        strict_export = run_cli("graph", source)
        assert strict_export.returncode == 2, strict_export
        assert "needs a template" in strict_export.stderr, strict_export

        workflow_yaml = workflow_yaml.replace(
            "    label: Empty review configuration\n",
            "    label: Empty review configuration\n"
            "    template: Review {{reviewed_context}}\n",
        )
        source.write_text(workflow_yaml, encoding="utf-8")

        stdout_export = run_cli("graph", source)
        assert stdout_export.returncode == 0, stdout_export.stderr or stdout_export.stdout
        assert stdout_export.stderr == "", stdout_export.stderr
        assert stdout_export.stdout.startswith("flowchart TD\n"), stdout_export.stdout

        mermaid_output = temporary_root / "exports" / "workflow.mmd"
        file_export = run_cli("graph", source, "--mermaid-output", mermaid_output)
        assert file_export.returncode == 0, file_export.stderr or file_export.stdout
        assert file_export.stdout == "", file_export.stdout
        assert mermaid_output.is_file(), f"未创建 Mermaid 文件：{mermaid_output}"
        assert mermaid_output.read_text(encoding="utf-8") == stdout_export.stdout

        process, base_url = start_server(temporary_root)
        try:
            browser_workflow = save_browser_workflow(base_url)
            browser_workflow["nodes"][0].pop("template")
            import_source = temporary_root / "import-preview.json"
            import_source.write_text(json.dumps(browser_workflow, ensure_ascii=False), encoding="utf-8")
            verify_browser(base_url, import_source)
        finally:
            stop_server(process)

    print("架构节点详情冒烟检查通过：CLI 与真实画布配置、输入/输出连线、缺少配置提示及 Mermaid 导出均正常。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
