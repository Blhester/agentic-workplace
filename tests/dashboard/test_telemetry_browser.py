"""Headless browser verification of the telemetry UI (UI-TELEMETRY-001).

Reuses the mechanism of test_browser.py: a synthetic SQLite fixture served by the
real dashboard handler, a headless Edge/Chromium with its own temporary profile,
and a dependency-free DevTools script run by Node. It never opens a desktop
window and never reads a live organization database.
"""
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

from agentic_workplace.dashboard.__main__ import handler
from dashboard import telemetry_fixture


class TelemetryHeadlessTests(unittest.TestCase):
    def run_script(self, mode):
        browser_path = Path(os.environ.get('WORKPLACE_TEST_BROWSER', 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'))
        node = shutil.which('node')
        default_assets = Path(__file__).resolve().parents[2] / 'assets/workplace'
        assets = Path(os.environ.get('WORKPLACE_TEST_ART', str(default_assets)))
        if not browser_path.is_file() or not node or not (assets / 'manifest.json').is_file():
            self.skipTest('Headless Chromium/Edge, Node, or the reviewed art fixture is unavailable; see dashboard README')
        with tempfile.TemporaryDirectory(prefix='workplace-telemetry-headless-') as directory:
            root = Path(directory)
            dbpath = telemetry_fixture.build(root / 'snapshot.sqlite3')
            server = ThreadingHTTPServer(('127.0.0.1', 0), handler(dbpath, assets))
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            args = [str(browser_path), '--headless=new', '--disable-gpu', '--disable-extensions', '--disable-background-networking',
                    '--no-first-run', '--no-default-browser-check', '--remote-allow-origins=*', '--remote-debugging-port=0',
                    '--user-data-dir=' + str(root / 'browser-profile'), 'about:blank']
            flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
            browser = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags)
            try:
                marker = root / 'browser-profile/DevToolsActivePort'
                deadline = time.monotonic() + 30
                while time.monotonic() < deadline and not marker.exists():
                    if browser.poll() is not None:
                        self.fail('Headless browser exited before DevTools started')
                    time.sleep(.1)
                if not marker.exists():
                    self.fail('Headless browser did not expose DevTools')
                port = marker.read_text(encoding='utf-8').splitlines()[0]
                output = os.environ.get('WORKPLACE_DASHBOARD_SCREENSHOTS', '')
                script = Path(__file__).with_name('telemetry_headless_check.cjs')
                run = subprocess.run([node, '--experimental-websocket', str(script), port,
                                      f'http://127.0.0.1:{server.server_port}/', mode, output],
                                     capture_output=True, text=True, encoding='utf-8', timeout=120, creationflags=flags)
                self.assertEqual(0, run.returncode, run.stderr)
                self.assertIn('checks passed', run.stdout)
                if os.environ.get('WORKPLACE_TELEMETRY_VERBOSE'):
                    print(run.stdout.strip())
                return run.stdout
            finally:
                browser.terminate()
                try:
                    browser.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    browser.kill()
                    browser.wait(timeout=10)
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)

    def test_desktop_1440x900_and_mobile_390x844_telemetry_layout(self):
        out = self.run_script('layout')
        self.assertIn('desktop viewport 1440x900', out)
        self.assertIn('mobile viewport 390x844', out)

    def test_telemetry_fallbacks_and_reusable_helpers(self):
        out = self.run_script('fallbacks')
        self.assertIn('older snapshot without telemetry keys', out)
        self.assertIn('telemetry.error shown instead of not enabled', out)


if __name__ == '__main__':
    unittest.main()
