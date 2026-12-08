import unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]

class MaintenanceEntryTests(unittest.TestCase):
    def test_current_entry_classifies_active_legacy_and_pending(self):
        path = ROOT/'docs/MAINTENANCE-ENTRY.md'
        self.assertTrue(path.is_file(), 'one current maintenance index is missing')
        text = path.read_text()
        for contract in ('GitHub Pages', 'Supabase', 'GitHub Actions', 'daily-refresh.yml',
                         '工作日北京时间 16:00', 'update-catalog.yml', '每月',
                         '旧 VPS 和 Mac 看板调度已停用', '仅供取证'):
            self.assertIn(contract, text)
        self.assertIn('MAINTENANCE-ENTRY.md', (ROOT/'README.md').read_text())
        self.assertNotIn('本机确定性日更按', (ROOT/'README.md').read_text())
        self.assertNotIn('10:05、11:55、15:20', (ROOT/'README.md').read_text())

if __name__ == '__main__':
    unittest.main()
