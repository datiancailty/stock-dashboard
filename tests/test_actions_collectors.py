"""Offline collector credentials; never consult a real HOME/keychain."""
import _test_paths
import os
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import dashboard_data_sources as source
import part4_official_announcement_sync as part4


class ActionsCredentials(unittest.TestCase):
    def test_writer_env_precedes_local_store_and_is_validated(self):
        worker = Mock()
        worker.keychain_read.return_value = 'L' * 43
        with patch.dict(os.environ, {'PART4_WRITER_SECRET': 'W' * 43}, clear=True):
            self.assertEqual(part4.part4_writer_secret(worker, {}), 'W' * 43)
            os.environ['PART4_WRITER_SECRET'] = 'invalid'
            with self.assertRaisesRegex(part4.SyncError, '^part4_writer_secret_invalid$'):
                part4.part4_writer_secret(worker, {})
        worker.keychain_read.assert_not_called()
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(part4.part4_writer_secret(worker, {'username': 'fixture'}), 'L' * 43)

    def test_actions_missing_credentials_do_not_probe_local_stores(self):
        worker = Mock()
        with patch.dict(os.environ, {'GITHUB_ACTIONS': 'true', 'DASHBOARD_SECRET_DIR': '/unused'}, clear=True):
            with self.assertRaisesRegex(part4.SyncError, '^part4_writer_not_initialized$'):
                part4.part4_writer_secret(worker, {'username':'fixture'})
            worker.keychain_read.assert_not_called()
            with patch.object(Path, 'home', side_effect=AssertionError('must not consult HOME')):
                with self.assertRaisesRegex(source.DataSourceError, '^hithink_credential_unavailable$'):
                    source.read_hithink_key()
                os.environ['HITHINK_FINANCE_API_KEY'] = 'fixture'
                self.assertEqual(source.read_hithink_key(), 'fixture')
