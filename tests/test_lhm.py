"""Integration test for the LHM HTTP protocol using a fake local server."""

from __future__ import annotations

import json
import os
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.config import Config
from app.hardware.lhm import LibreHardwareMonitorBackend

DATA = {
    "id": 0, "Text": "Sensor", "Children": [
        {"Text": "CPU", "Children": [
            {"Text": "CPU Package", "SensorId": "/intelcpu/0/temperature/0",
             "Type": "Temperature", "Value": "82.0 °C", "RawValue": 82.0},
            {"Text": "Package Power", "SensorId": "/intelcpu/0/power/0",
             "Type": "Power", "Value": "45.0 W", "RawValue": 45.0},
            {"Text": "CPU Total", "SensorId": "/intelcpu/0/load/0",
             "Type": "Load", "RawValue": 100.0},
        ]},
        {"Text": "GPU", "Children": [
            {"Text": "GPU Core", "SensorId": "/nvidiagpu/0/temperature/0",
             "Type": "Temperature", "Value": "70.0 °C", "RawValue": 70.0},
        ]},
        {"Text": "Fans", "Children": [
            {"Text": "Fan #1", "SensorId": "/lpc/it8620e/fan/0",
             "Type": "Fan", "RawValue": 1500.0},
            {"Text": "CPU Fan", "SensorId": "/lpc/it8620e/control/0",
             "Type": "Control", "RawValue": 35.0},
        ]},
    ],
}
STATE = {"fan": 35.0}


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps(DATA).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        params = parse_qs(urlparse(self.path).query)
        if params.get("action") == ["Set"]:
            value = params.get("value", ["null"])[0]
            STATE["fan"] = None if value == "null" else float(value)
        body = json.dumps({"result": "ok"}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args):
        pass


class LhmTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), Handler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def test_read_and_control(self):
        cfg = Config(lhm_url=f"http://127.0.0.1:{self.port}", lhm_timeout_s=3)
        backend = LibreHardwareMonitorBackend(cfg)
        snap = backend.read()
        self.assertTrue(snap.ok)
        self.assertEqual(snap.cpu_temp_c, 82.0)
        self.assertEqual(snap.gpu_temp_c, 70.0)
        self.assertEqual(snap.cpu_power_w, 45.0)
        self.assertEqual(snap.fan_rpm, 1500.0)
        self.assertEqual(snap.fan_percent, 35.0)

        fans = backend.discover_fans()
        self.assertEqual(fans, ["/lpc/it8620e/control/0"])
        self.assertTrue(backend.set_fan_speed(fans[0], 77.5))
        self.assertEqual(STATE["fan"], 77.5)
        self.assertTrue(backend.reset_fan(fans[0]))
        self.assertIsNone(STATE["fan"])


if __name__ == "__main__":
    unittest.main()
