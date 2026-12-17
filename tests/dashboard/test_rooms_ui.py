"""UI-ROOMS-001: static, route and art-fallback tests for the V2 rooms Office view.

Browser behaviour (tabs, keyboard, URL restore, pop-up placement, responsive layout) is
covered by test_rooms_browser.py; these tests need no browser.
"""
import hashlib
import json
import re
import shutil
import sqlite3
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from agentic_workplace.dashboard import room_assets
from agentic_workplace.dashboard.__main__ import handler
from dashboard import rooms_fixture

ROOT = Path(__file__).resolve().parents[2]
APP = (ROOT / 'dashboard/app.js').read_text(encoding='utf-8')
HTML = (ROOT / 'dashboard/index.html').read_text(encoding='utf-8')
CSS = (ROOT / 'dashboard/style.css').read_text(encoding='utf-8')
ROOMS_JS = APP[APP.index('const WorkplaceRooms'):APP.index('window.WorkplaceRooms')]
ROOMS_CSS = CSS[CSS.index('.rm-'):]


class StaticContractTests(unittest.TestCase):
    def test_no_hardcoded_room_or_department_names(self):
        vectors = json.loads((ROOT / 'tests/dashboard/rooms_vectors.json').read_text(encoding='utf-8'))
        labels = {room['label'] for case in vectors['cases'] for room in case['expected_rooms']}
        labels |= {person[3] for person in rooms_fixture.WORKPLACE if person[3]}
        labels -= {'Unassigned', 'No department or role'}
        self.assertTrue(labels)
        for label in sorted(labels):
            self.assertIsNone(re.search(r"['\"]" + re.escape(label) + r"['\"]", ROOMS_JS), label)

    def test_rooms_view_builds_dom_without_markup_strings(self):
        self.assertNotIn('innerHTML', ROOMS_JS)
        self.assertNotIn('insertAdjacentHTML', ROOMS_JS)
        self.assertNotRegex(ROOMS_JS, r'\b[Ii]dle\b|\bOnline\b')
        self.assertIn('snapshot', ROOMS_JS)
        self.assertIn('#office/room=', ROOMS_JS)

    def test_markup_has_tablist_panel_dialog_and_disclaimer(self):
        self.assertRegex(HTML, r'<[^>]*id="room-tabs"[^>]*role="tablist"|<[^>]*role="tablist"[^>]*id="room-tabs"')
        self.assertIn('id="room-panel"', HTML)
        self.assertRegex(HTML, r'<div[^>]*id="pop"[^>]*>')
        pop = re.search(r'<div[^>]*id="pop"[^>]*>', HTML).group(0)
        self.assertIn('role="dialog"', pop)
        self.assertIn('aria-modal="false"', pop)
        self.assertIn('Claimed does not mean executing', HTML)
        self.assertIn('id="presence-key"', HTML)
        self.assertNotIn('scene-wrap', HTML)



    def test_team_directory_links_rooms_graph_first_and_v2_portrait(self):
        self.assertIn('WorkplaceRooms.locate(employee.id); render(); WorkplaceRooms.revealDesk(employee.id);', APP)
        self.assertNotIn('avatarFor', APP)
        detail = APP[APP.index('function detail(employee)'):APP.index('function render()')]
        self.assertIn('portraitFor(employee)', detail)
        portrait = APP[APP.index('function portraitFor(employee)'):APP.index('function detail(employee)')]
        self.assertNotIn('.svg', portrait)
        self.assertNotIn('approved_avatar', portrait)
        self.assertIn('WorkplaceRooms.directoryPortrait(employee)', portrait)
        sections = APP[APP.index('function buildSections'):APP.index('return Object.freeze({FAMILY_NAMES')]
        self.assertLess(sections.index("heading('Presence')"), sections.index("heading('Performance over time')"))
        self.assertLess(sections.index("heading('Performance over time')"), sections.index("heading('Token usage')"))
        self.assertRegex(CSS, r'\.profile-icon-v2 \.avatar-v2 img\{[^}]*image-rendering:pixelated')
    def test_room_tabs_hide_native_scrollbar(self):
        rule = re.search(r'\.rm-tabs\{[^}]*\}', CSS).group(0)
        self.assertIn('overflow-x:auto', rule)
        self.assertIn('scrollbar-width:none', rule)
        self.assertIn('-ms-overflow-style:none', rule)
        self.assertNotIn('scrollbar-width:thin', rule)
        self.assertRegex(CSS, r'\.rm-tabs::-webkit-scrollbar\{display:none;width:0;height:0\}')

    def test_pixel_art_is_crisp_and_still(self):
        self.assertRegex(ROOMS_CSS, r'image-rendering:\s*pixelated')
        self.assertIn('prefers-reduced-motion', ROOMS_CSS)
        moving = ROOMS_CSS[:ROOMS_CSS.index('prefers-reduced-motion')]
        self.assertNotRegex(moving, r'@keyframes|animation\s*:|pulse')

    def test_stats_live_only_in_the_popup(self):
        for word in ('Total Accuracy', 'Predicted', 'Elapsed', 'Current task', 'Total'):
            self.assertIn(word.lower(), ROOMS_JS.lower(), word)
        self.assertIn("'—'", ROOMS_JS)


class Server:
    def __init__(self, database, assets, kit=room_assets.ROOMS_KIT):
        self.httpd = ThreadingHTTPServer(('127.0.0.1', 0), handler(database, assets, kit))
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return 'http://127.0.0.1:%d' % self.httpd.server_address[1]

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()


def get(url):
    try:
        with urllib.request.urlopen(url, timeout=10) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as error:
        error.close()
        return error.code, b''


class RouteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='workplace-rooms-ui-')
        root = Path(cls.tmp.name)
        cls.database, cls.assets = rooms_fixture.build(root / 'fixture', kind='workplace', sprites=True, pending=('emp-0003',))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_kit_manifest_and_files_are_served_verified(self):
        raw, files = room_assets.kit_manifest()
        self.assertIn('environment/room-shell.png', files)
        with Server(self.database, self.assets) as origin:
            status, body = get(origin + '/assets/rooms/manifest.json')
            self.assertEqual((200, raw), (status, body))
            status, body = get(origin + '/assets/rooms/environment/room-shell.png')
            self.assertEqual(200, status)
            self.assertEqual(files['environment/room-shell.png'], hashlib.sha256(body).hexdigest())
            for path in ('/assets/rooms/kit.py', '/assets/rooms/../manifest.json', '/assets/rooms/%2e%2e/rooms/manifest.json',
                         '/assets/rooms/environment/not-listed.png', '/assets/rooms/environment/room-shell.svg'):
                self.assertEqual(404, get(origin + path)[0], path)

    def test_tampered_kit_file_is_refused(self):
        with tempfile.TemporaryDirectory() as scratch:
            kit = Path(scratch) / 'rooms'
            shutil.copytree(room_assets.ROOMS_KIT, kit)
            (kit / 'environment/room-shell.png').write_bytes(b'\x89PNG not the accepted art')
            with Server(self.database, self.assets, kit) as origin:
                self.assertEqual(404, get(origin + '/assets/rooms/environment/room-shell.png')[0])
                self.assertEqual(200, get(origin + '/assets/rooms/environment/floor-tile.png')[0])

    def test_snapshot_carries_room_avatar_and_sprite_route_checks_sha(self):
        with Server(self.database, self.assets) as origin:
            status, body = get(origin + '/api/snapshot')
            self.assertEqual(200, status)
            employees = {e['id']: e for e in json.loads(body)['employees']}
            alex = employees['emp-0002']['room_avatar']
            self.assertEqual('generated', alex['desk'])
            self.assertNotIn('path', json.dumps(alex))
            ok = get(origin + '/api/room-sprite/emp-0002/desk/' + alex['desk_sha256'] + '.png')
            self.assertEqual(200, ok[0])
            self.assertEqual(alex['desk_sha256'], hashlib.sha256(ok[1]).hexdigest())
            self.assertEqual(404, get(origin + '/api/room-sprite/emp-0002/desk/' + '0' * 64 + '.png')[0])
            self.assertEqual(404, get(origin + '/api/room-sprite/emp-0002/torso/' + alex['desk_sha256'] + '.png')[0])
            self.assertEqual(404, get(origin + '/api/room-sprite/..%2f/desk/' + alex['desk_sha256'] + '.png')[0])
            self.assertTrue(employees['emp-0003']['room_avatar']['pending'])

    def test_placeholder_when_database_is_not_a_runtime_database(self):
        with tempfile.TemporaryDirectory() as scratch:
            loose = Path(scratch) / 'loose.sqlite3'
            sqlite3.connect(loose).close()
            shown = room_assets.room_avatar(loose, self.assets, 'emp-0002')
            self.assertEqual({'desk': 'placeholder', 'desk_sha256': None, 'portrait': 'placeholder',
                              'portrait_sha256': None, 'pending': False}, shown)
            with self.assertRaises(room_assets.Unavailable):
                room_assets.room_sprite(loose, self.assets, 'emp-0002', 'desk', '0' * 64)
        for bad in (('emp-0002', 'desk', 'xyz'), ('../x', 'desk', '0' * 64), ('emp-0002', 'idle', '0' * 64)):
            with self.assertRaises(room_assets.Unavailable):
                room_assets.room_sprite(self.database, self.assets, *bad)

    def test_unreadable_art_falls_back_to_placeholder(self):
        original = room_assets._display
        room_assets._display = lambda *args: (_ for _ in ()).throw(RuntimeError('broken'))
        try:
            shown = room_assets.room_avatar(self.database, self.assets, 'emp-0002')
        finally:
            room_assets._display = original
        self.assertEqual('placeholder', shown['desk'])
        self.assertIsNone(shown['desk_sha256'])


if __name__ == '__main__':
    unittest.main()
