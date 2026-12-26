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

    def test_option_state_survives_reload_and_revision_conflict(self):
        original = layouts.load_layout()
        options = layouts.OptionState(selectedStrikes={'123': ['BTC-26DEC26-20000-C']}, compactDates=['123'], markingOptions=True,
                                      optionPoints=[{'id': 'point', 'kind': 'projection', 'contracts': [{'state': 'ok', 'estimate_btc': 0.1234}]}], openExpiry='123')
        saved = layouts.save_layout(original.model_copy(update={'options': options}))
        self.assertEqual(layouts.load_layout().options, options)
        with self.assertRaises(layouts.LayoutConflict):
            layouts.save_layout(original)
        self.assertEqual(layouts.load_layout(), saved)
        legacy = layouts.Layout.model_validate(saved.model_dump(exclude={'options'}))
        self.assertEqual(layouts.save_layout(legacy).options, options)

    def test_legacy_drawings_get_stable_ids_without_rewriting(self):
        path = self.path / 'default.json'
        drawing = {'tool': 'trend', 'first': {'time': 1, 'price': 10}, 'second': {'time': 2, 'price': 20}}
        raw = json.dumps({'schema_version': 1, 'drawings': [drawing, drawing]})
        path.write_text(raw, encoding='utf-8')
        first, second = layouts.load_layout(), layouts.load_layout()
        self.assertEqual(first, second)
        self.assertNotEqual(first.drawings[0].id, first.drawings[1].id)
        self.assertEqual(first.drawings[0].opacity, 100)
        self.assertEqual(first.drawings[0].line_width, 1)
        self.assertEqual(path.read_text(encoding='utf-8'), raw)
        saved = layouts.save_layout(first)
        self.assertEqual(saved.schema_version, 2)
        self.assertEqual(layouts.load_layout(), saved)

    def test_rejects_duplicate_ids_and_invalid_style(self):
        drawing = {'id': 'same', 'tool': 'horizontal', 'first': {'time': 1, 'price': 10}, 'second': {'time': 1, 'price': 10}}
        with self.assertRaises(ValueError):
            layouts.Layout.model_validate({'schema_version': 2, 'drawings': [drawing, drawing]})
        with self.assertRaises(ValueError):
            layouts.Drawing.model_validate({**drawing, 'line_width': 9})
        with self.assertRaises(ValueError):
            layouts.Drawing.model_validate({**drawing, 'line_width': 0.75})
        self.assertEqual(layouts.Drawing.model_validate({**drawing, 'line_width': 0.5}).line_width, 0.5)
        with self.assertRaises(ValueError):
            layouts.Drawing.model_validate({**drawing, 'opacity': 101})
        self.assertEqual(layouts.Drawing.model_validate({**drawing, 'opacity': 45}).opacity, 45)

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
