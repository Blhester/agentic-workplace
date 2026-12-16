"""Disposable fixture checks for the artist fulfillment utility."""
import hashlib
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

SCRIPT = Path(__file__).with_name('fulfill_avatar.py')


class FulfillmentTest(unittest.TestCase):
    def test_fixture_is_safe_and_immutable(self):
        with tempfile.TemporaryDirectory(prefix='avatar-fixture-') as folder:
            command = [sys.executable, str(SCRIPT), '--art-root', folder,
                       '--request-id', 'fixture-42', '--name', 'Test & "Name"',
                       '--coat', '#123456']
            first = subprocess.run(command, check=True, capture_output=True, text=True)
            path = Path(folder) / 'avatars/fixture-42-idle.svg'
            data = path.read_bytes()
            root = ET.fromstring(data)
            self.assertEqual(root.attrib['viewBox'], '0 0 32 48')
            self.assertEqual(root.attrib['aria-label'], 'Test & "Name" workplace avatar')
            self.assertIn(b'#123456', data)
            self.assertIn(b'#66544d', data)  # unspecified hair: generic default
            self.assertIn(b'prefers-reduced-motion', data)
            self.assertNotIn(b'<script', data)
            self.assertNotIn(b'href=', data)
            self.assertIn(hashlib.sha256(data).hexdigest(), first.stdout)
            self.assertNotEqual(subprocess.run(command, capture_output=True).returncode, 0)
            self.assertEqual(path.read_bytes(), data)
            bad = [sys.executable, str(SCRIPT), '--art-root', folder,
                   '--request-id', '../bad', '--name', 'Fixture']
            self.assertNotEqual(subprocess.run(bad, capture_output=True).returncode, 0)
            self.assertFalse((Path(folder) / 'manifest.json').exists())


if __name__ == '__main__':
    unittest.main()
