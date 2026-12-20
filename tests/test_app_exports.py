import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import app


class ExportTests(unittest.TestCase):
    def test_export_order_cover_and_library_isolation(self):
        with tempfile.TemporaryDirectory() as directory:
            media = Path(directory)
            account = media / "test_account"
            account.mkdir()
            for name in ("first.png", "second.png"):
                (account / name).write_bytes(name.encode())
            server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            with patch.object(app, "MEDIA", media):
                worker.start()
                try:
                    def request(method, path, payload=None):
                        conn = http.client.HTTPConnection(*server.server_address)
                        conn.request(method, path,
                                     body=json.dumps(payload) if payload is not None else None,
                                     headers={"Host": "127.0.0.1:8769", "Content-Type": "application/json"})
                        response = conn.getresponse()
                        data = json.loads(response.read())
                        conn.close()
                        self.assertEqual(response.status, 200, data)
                        return data

                    paths = ["test_account/second.png", "test_account/first.png"]
                    saved = request("POST", "/api/export", {"paths": paths + paths[:1], "caption": "测试草稿"})
                    bundle = media / saved["folder"]
                    self.assertEqual((bundle / "01-test_account-second.png").read_bytes(), b"second.png")
                    self.assertEqual((bundle / "02-test_account-first.png").read_bytes(), b"first.png")
                    exports = request("GET", "/api/exports")["exports"]
                    self.assertEqual(exports[0]["imageCount"], 2)
                    self.assertEqual(exports[0]["images"][0]["name"], "01-test_account-second.png")
                    self.assertEqual(len(request("GET", "/api/images")["images"]), 2)
                    second = request("POST", "/api/export", {"paths": paths, "caption": "第二份"})
                    self.assertNotEqual(saved["folder"], second["folder"])
                    self.assertEqual((bundle / "小红书文案.txt").read_text().strip(), "测试草稿")
                finally:
                    server.shutdown()
                    server.server_close()
                    worker.join()

    def test_draft_title_length(self):
        title = app.draft_caption([{"caption": "很长的标题" * 10}]).splitlines()[0]
        self.assertLessEqual(len(title), 20)
