"""用 Playwright 和本机 Chromium 验证比较页的 Python 模块关系图。"""

import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Thread

from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from replay_viewer import make_server
from scripts.smoke_mermaid_export import check_mermaid


def find_browser():
    if os.environ.get("CHROME_BIN"):
        return os.environ["CHROME_BIN"]
    cache = Path(os.environ.get("PLAYWRIGHT_BROWSERS_PATH", Path.home() / ".cache" / "ms-playwright"))
    for pattern in ("chromium-*/chrome-linux*/chrome", "chromium-*/chrome-win*/chrome.exe"):
        for browser in sorted(cache.glob(pattern), reverse=True):
            if browser.is_file():
                return browser
    raise RuntimeError("未找到 Chromium，请设置 CHROME_BIN 或 PLAYWRIGHT_BROWSERS_PATH")


def compare(page, button):
    with page.expect_response("**/api/comparison/run", timeout=40000) as response:
        page.locator(button).click()
    assert response.value.ok, response.value.text()
    expect(page.locator("#status.ok")).to_be_visible()
    expect(page.locator("#agents .agent-card")).to_have_count(2)
    expect(page.locator("#module-file-viewer")).to_be_hidden()
    expect(page.locator("#module-source")).to_be_empty()
    expect(page.locator(".module-node")).to_have_count(3)
    return response.value.json()["module_map"]


def check_cycle(page, dependency):
    checkout, target = "shop.checkout", f"shop.{dependency}"
    expect(page.locator("#module-map-empty")).to_be_hidden()
    expect(page.locator(".module-edge")).to_have_count(2)
    for source, dest in ((checkout, target), (target, checkout)):
        expect(page.locator(f'.module-edge[data-source="{source}"][data-target="{dest}"]')).to_be_visible()
    with page.expect_response("**/api/workspace/file?**"):
        page.locator(f'.module-node[data-module-id="{target}"]').click()
    expect(page.locator("#module-file-path")).to_have_text(f"src/shop/{dependency}.py")
    expect(page.locator("#module-source")).to_be_visible()
    expect(page.locator("#module-source")).to_have_text(f'import shop.checkout\nPRICE = "{dependency}"\n')


def verify(page, url, package):
    errors = []
    page.on("console", lambda msg: errors.append(f"console.error: {msg.text}") if msg.type == "error" else None)
    page.on("pageerror", lambda error: errors.append(f"pageerror: {error}"))
    page.on("response", lambda res: errors.append(f"HTTP {res.status}: {res.url}") if res.status >= 500 else None)
    page.goto(url)
    expect(page).to_have_url(url)
    expect(page.locator("#personas input:checked")).to_have_count(2)
    page.locator("#task").fill("Map the shop's local Python imports.")

    checkout = package / "checkout.py"
    prices = package / "prices.py"
    checkout.write_text("from .prices import PRICE\n", encoding="utf-8")
    prices.write_text('import shop.checkout\nPRICE = "prices"\n', encoding="utf-8")
    compare(page, "#run")
    check_cycle(page, "prices")

    offers = prices.rename(package / "offers.py")
    checkout.write_text("from .offers import PRICE\n", encoding="utf-8")
    offers.write_text('import shop.checkout\nPRICE = "offers"\n', encoding="utf-8")
    module_map = compare(page, "#rerun")
    expect(page.locator('[data-module-id="shop.prices"]')).to_have_count(0)
    check_cycle(page, "offers")

    for extension in ("json", "md"):
        with page.expect_download() as download:
            page.locator(f"#export-{extension}").click()
        assert download.value.suggested_filename == f"agent-comparison.{extension}"
        content = download.value.path().read_text(encoding="utf-8")
        if extension == "json":
            assert len(json.loads(content)["module_map"]["edges"]) == 2
        assert "shop.offers" in content and "shop.prices" not in content

    with page.expect_download() as download:
        with page.expect_response("**/api/comparison/export/mermaid") as response:
            page.locator("#export-mermaid").click()
        assert response.value.ok, response.value.text()
    assert download.value.suggested_filename == "agent-comparison.mmd"
    content = download.value.path().read_text(encoding="utf-8")
    assert content == response.value.text()
    check_mermaid(content, module_map)

    checkout.write_text("import math\n", encoding="utf-8")
    offers.write_text("PRICE = 1\n", encoding="utf-8")
    compare(page, "#rerun")
    expect(page.locator(".module-edge")).to_have_count(0)
    expect(page.locator("#module-map-empty")).to_be_visible()
    expect(page.locator("#module-map-empty")).to_have_text("未发现项目内 Python 模块导入关系")
    assert not errors, "\n".join(errors)


def main():
    with TemporaryDirectory(prefix="module-map-", dir=os.environ.get("TMPDIR")) as temporary:
        root = Path(temporary)
        project = root / "project"
        package = project / "src/shop"
        package.mkdir(parents=True)
        (package / "__init__.py").touch()
        traces = root / "traces"
        traces.mkdir()
        with make_server(traces, port=0, workspace=project) as server, sync_playwright() as playwright:
            thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
            thread.start()
            try:
                host, port = server.server_address
                env = dict(os.environ, HOME=str(root), USERPROFILE=str(root))
                with playwright.chromium.launch(executable_path=find_browser(), env=env) as browser:
                    verify(browser.new_page(), f"http://{host}:{port}/comparison", package)
            finally:
                server.shutdown()
                thread.join(timeout=5)
    print("模块关系图烟测通过：真实比较、双向导入、源码定位、改名重跑、空状态与 JSON、Markdown、Mermaid 下载。")


if __name__ == "__main__":
    main()
