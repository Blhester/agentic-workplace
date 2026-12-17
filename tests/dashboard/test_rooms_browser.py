"""UI-ROOMS-001: headless browser checks of the V2 rooms Office view; never opens a desktop window.

Builds disposable fixture organizations (tests/dashboard/rooms_fixture.py), serves them with the
real dashboard handler and drives headless Edge/Chromium through the DevTools protocol with
rooms_headless_check.cjs. Set WORKPLACE_ROOMS_SCREENSHOTS to a directory to keep screenshots.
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
from dashboard import rooms_fixture

BROWSER = Path(os.environ.get('WORKPLACE_TEST_BROWSER', 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'))


class RoomsBrowserTests(unittest.TestCase):
    def run_checks(self, kind):
        node = shutil.which('node')
        if not BROWSER.is_file() or not node:
            self.skipTest('Headless Chromium/Edge or Node is unavailable; see docs/dashboard/rooms/README.md')
        # Edge child processes can hold profile files for a moment after the launcher exits (WinError 32); that is not a test failure.
        with tempfile.TemporaryDirectory(prefix='workplace-rooms-', ignore_cleanup_errors=True) as directory:
            root = Path(directory)
            database, assets = rooms_fixture.build(root / 'fixture', kind=kind, sprites=kind == 'workplace')
            server = ThreadingHTTPServer(('127.0.0.1', 0), handler(database, assets))
            server.RequestHandlerClass.log_message = lambda *args: None
            thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
            flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
            browser = subprocess.Popen([str(BROWSER), '--headless=new', '--disable-gpu', '--disable-extensions', '--disable-background-networking',
                                        '--no-first-run', '--no-default-browser-check', '--remote-allow-origins=*', '--remote-debugging-port=0',
                                        '--force-device-scale-factor=1', '--hide-scrollbars', '--user-data-dir=' + str(root / 'browser-profile'), 'about:blank'],
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags)
            try:
                marker = root / 'browser-profile/DevToolsActivePort'; deadline = time.monotonic() + 30
                while time.monotonic() < deadline and not marker.exists():
                    if browser.poll() is not None:
                        self.fail('Headless browser exited before DevTools started')
                    time.sleep(.1)
                if not marker.exists():
                    self.fail('Headless browser did not expose DevTools')
                port = marker.read_text(encoding='utf-8').splitlines()[0]
                output = os.environ.get('WORKPLACE_ROOMS_SCREENSHOTS', '') if kind == 'workplace' else ''
                if output:
                    Path(output).mkdir(parents=True, exist_ok=True)
                script = Path(__file__).with_name('rooms_headless_check.cjs')
                run = subprocess.run([node, '--experimental-websocket', str(script), port, f'http://127.0.0.1:{server.server_port}/', kind, output],
                                     capture_output=True, text=True, encoding='utf-8', timeout=180, creationflags=flags)
                self.assertEqual(0, run.returncode, run.stdout[-6000:] + run.stderr[-3000:])
                self.assertIn('Rooms browser checks passed.', run.stdout)
                return run.stdout
            finally:
                browser.terminate()
                try:
                    browser.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    browser.kill(); browser.wait(timeout=10)
                server.shutdown(); server.server_close(); thread.join(timeout=5)

    def test_workplace_rooms_tabs_keyboard_refresh_states_and_stats_popup(self):
        out = self.run_checks('workplace')
        for name in ('tabs are exactly the runtime snapshot rooms', 'ArrowRight wraps to the first tab', 'refresh restores the selected room',
                     'telemetry absent: pop-up shows unavailable states', 'mobile: the pop-up is a full-width bottom sheet'):
            self.assertIn('ok - ' + name, out)

    def test_cloned_organization_gets_its_own_tabs_without_code_changes(self):
        out = self.run_checks('cloned')
        self.assertIn('ok - cloned organization: tabs derived from records only', out)


if __name__ == '__main__':
    unittest.main()
