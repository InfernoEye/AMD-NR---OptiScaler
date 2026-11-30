"""Network-framing regressions for opt-in local NeuralHub 0.9 WebView2 mirror."""
import base64
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import socket
import struct
import threading
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[1] / "tools/neuralhub09_webview_mirror.py"
spec = importlib.util.spec_from_file_location("nh_webview_mirror", SCRIPT)
mirror = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mirror)


class NeuralHubWebviewMirrorTests(unittest.TestCase):
    def test_browser_page_mirror_does_not_invent_ui_contents(self):
        self.assertIn("Page.captureScreenshot", SCRIPT.read_text())
        self.assertIn("Input.dispatchMouseEvent", SCRIPT.read_text())
        self.assertIn("Input.insertText", SCRIPT.read_text())
        self.assertNotIn("WebView2 model imported", mirror.HTML)
        self.assertIn("NeuralHub 0.9", mirror.HTML)

    def test_cdp_websocket_performs_real_masked_request_and_reads_response(self):
        server = socket.socket()
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        self.addCleanup(server.close)
        port = server.getsockname()[1]
        requested = []
        errors = []

        def accept():
            try:
                conn, _ = server.accept()
                with conn:
                    conn.settimeout(4)
                    headers = bytearray()
                    while b"\r\n\r\n" not in headers:
                        headers.extend(mirror._exact(conn, 1))
                    key = next(line.split(":", 1)[1].strip()
                               for line in headers.decode().split("\r\n")
                               if line.lower().startswith("sec-websocket-key:"))
                    value = base64.b64encode(hashlib.sha1((
                        key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
                    ).encode()).digest()).decode()
                    conn.sendall((
                        "HTTP/1.1 101 Switching Protocols\r\n"
                        "Upgrade: websocket\r\nConnection: Upgrade\r\n"
                        f"Sec-WebSocket-Accept: {value}\r\n\r\n"
                    ).encode())
                    a, b = mirror._exact(conn, 2)
                    self.assertTrue(b & 0x80)  # CDP client masks every payload
                    size = b & 0x7f
                    if size == 126:
                        size = struct.unpack("!H", mirror._exact(conn, 2))[0]
                    mask = mirror._exact(conn, 4)
                    raw = mirror._exact(conn, size)
                    data = json.loads(bytes(v ^ mask[i % 4]
                                            for i, v in enumerate(raw)))
                    requested.append(data["method"])
                    response = json.dumps({
                        "id": data["id"], "result": {"data": "aGVsbG8="}
                    }).encode()
                    conn.sendall(
                        bytes([0x81, len(response)]) + response)
            except Exception as exc:
                errors.append(str(exc))

        thread = threading.Thread(target=accept, daemon=True)
        thread.start()
        self.addCleanup(lambda: thread.join(timeout=3))
        target = json.dumps([{
            "type": "page",
            "title": "NeuralHub",
            "url": "http://tauri.localhost/",
            "webSocketDebuggerUrl":
                f"ws://127.0.0.1:{port}/devtools/page/123",
        }]).encode()

        class Response(io.BytesIO):
            def __enter__(self):
                return self
            def __exit__(self, *_):
                self.close()

        client = mirror.CDP(port)
        with patch.object(mirror, "urlopen", return_value=Response(target)):
            result = client.call("Page.captureScreenshot", {"format": "jpeg"})
        self.assertEqual(result["data"], "aGVsbG8=")
        self.assertEqual(requested, ["Page.captureScreenshot"])
        self.assertFalse(errors)
        if client.sock:
            client.sock.close()

    def test_rejects_non_local_devtools_target(self):
        client = mirror.CDP(19327)
        payload = json.dumps([{
            "type": "page", "url": "http://tauri.localhost",
            "webSocketDebuggerUrl":
                "ws://www.example.org:19327/devtools/page/123"
        }]).encode()

        class Response(io.BytesIO):
            def __enter__(self):
                return self
            def __exit__(self, *_):
                self.close()

        with patch.object(mirror, "urlopen", return_value=Response(payload)):
            with self.assertRaisesRegex(RuntimeError, "non-local"):
                client._connect()


if __name__ == "__main__":
    unittest.main()
