"""HTTP regression checks for the Mermaid browser smoke test server."""

from functools import partial
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest

from scripts.smoke_mermaid_export import MermaidFileHandler


class MermaidFileHandlerTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(
            prefix="mermaid-render-http-", dir=os.environ.get("TMPDIR")
        )
        self.addCleanup(temporary.cleanup)
        Path(temporary.name, "sample.mjs").write_text(
            "export default {};\n", encoding="utf-8"
        )
        handler = partial(MermaidFileHandler, directory=temporary.name)
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        thread = Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
        )
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.connection = HTTPConnection(*server.server_address, timeout=5)
        self.addCleanup(self.connection.close)

    def test_browser_favicon_request_returns_no_content(self):
        self.connection.request("GET", "/favicon.ico")
        response = self.connection.getresponse()

        self.assertEqual(204, response.status)
        self.assertEqual(b"", response.read())

    def test_modules_are_served_without_hiding_missing_files(self):
        self.connection.request("GET", "/sample.mjs")
        response = self.connection.getresponse()

        self.assertEqual(200, response.status)
        self.assertEqual("text/javascript", response.getheader("Content-Type"))
        self.assertEqual(b"export default {};\n", response.read())

        self.connection.request("GET", "/missing.mjs")
        response = self.connection.getresponse()
        self.assertEqual(404, response.status)
        response.read()


if __name__ == "__main__":
    unittest.main()
