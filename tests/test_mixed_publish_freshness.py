import _test_paths  # Make standalone runtime scripts importable.
import json
import os
import subprocess
import unittest
from datetime import datetime
from unittest.mock import patch

import dashboard_refresh_sync as sync
from dashboard_refresh_health import HealthReporter, current_release, target_slot


class MixedPublishFreshness(unittest.TestCase):
    def test_target_slot_is_latest_due_shanghai_weekday(self):
        for utc, day in [('2026-09-10T07:59:59Z', '2026-09-09'),
                         ('2026-09-10T08:00:00Z', '2026-09-10'),
                         ('2026-09-13T01:00:00Z', '2026-09-11'),
                         ('2026-09-14T01:00:00Z', '2026-09-11')]:
            with self.subTest(utc=utc):
                self.assertEqual(target_slot(datetime.fromisoformat(utc.replace('Z', '+00:00'))), day)

    def test_release_prefers_valid_ref_then_sha_then_manual(self):
        sha = 'a' * 40
        for ref, commit, expected in [('main', sha, 'main'), ('feature/test', sha, sha),
                                      ('', '', 'manual')]:
            with patch.dict(os.environ, {'GITHUB_REF_NAME': ref, 'GITHUB_SHA': commit}, clear=True):
                self.assertEqual(current_release(), expected)

    def test_health_distinguishes_publication_from_freshness(self):
        for skipped, verified, health in [(1, True, 'partial'), (1, False, 'partial'), (0, True, 'ok')]:
            with self.subTest(skipped=skipped, verified=verified):
                reporter = HealthReporter(adapter=object())

                def child(command, env):
                    payload = {'status': 'ok', 'published': True, 'readbackVerified': True}
                    if env['DASHBOARD_DIAGNOSTICS_STAGE'] == 'quotes':
                        payload['readbackVerified'] = verified
                    if env['DASHBOARD_DIAGNOSTICS_STAGE'] == 'forward':
                        payload.update(skippedCount=skipped, skippedCodes=['PRIVATE_SYMBOL'])
                    return subprocess.CompletedProcess(command, 0, json.dumps(payload), '')

                with patch.object(sync, '_run_child', side_effect=child), patch.object(reporter, 'emit'):
                    result = sync.run_refresh(True, reporter)
                self.assertEqual(result['status'], 'ok' if verified else 'error')
                self.assertIs(result['published'], verified)
                self.assertEqual(reporter.payload['status'], health)
                self.assertEqual(result['stages']['forward']['skippedCount'], skipped)
                self.assertNotIn('PRIVATE_SYMBOL', json.dumps(result) + json.dumps(reporter.payload))
