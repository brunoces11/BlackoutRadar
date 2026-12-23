import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import layouts_grafico as layouts


class LayoutTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name)
        self.patcher = patch.object(layouts, 'LAYOUT_DIR', self.path)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)

    def test_restoration_and_revision_conflict(self):
        original = layouts.load_layout()
        edited = original.model_copy(update={'resolution': '1H', 'time_zone': 'America/Sao_Paulo', 'drawings': [layouts.Drawing(tool='trend', first=layouts.Anchor(time=1, price=10), second=layouts.Anchor(time=2, price=20))]})
        saved = layouts.save_layout(edited)
        self.assertEqual(saved.revision, 1)
        self.assertEqual(layouts.load_layout(), saved)
        with self.assertRaises(layouts.LayoutConflict):
            layouts.save_layout(original)
        self.assertEqual(layouts.load_layout(), saved)

    def test_failed_replacement_preserves_original(self):
        original = layouts.load_layout()
        with patch.object(layouts.os, 'replace', side_effect=OSError('erro de disco')):
            with self.assertRaises(OSError):
                layouts.save_layout(original.model_copy(update={'resolution': '1H'}))
        self.assertEqual(layouts.load_layout(), original)
        self.assertEqual([item.name for item in self.path.iterdir()], ['default.json'])

    def test_invalid_file_is_not_overwritten(self):
        path = self.path / 'default.json'
        path.write_text('{inválido', encoding='utf-8')
        with self.assertRaises(json.JSONDecodeError):
            layouts.load_layout()
        self.assertEqual(path.read_text(encoding='utf-8'), '{inválido')

    def test_simultaneous_writes_one_wins(self):
        original = layouts.load_layout()
        def save(resolution):
            try:
                return layouts.save_layout(original.model_copy(update={'resolution': resolution})).resolution
            except layouts.LayoutConflict:
                return 'conflict'
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(save, ['1H', '4H']))
        self.assertEqual(results.count('conflict'), 1)
        self.assertIn(layouts.load_layout().resolution, ['1H', '4H'])


if __name__ == '__main__':
    unittest.main()
