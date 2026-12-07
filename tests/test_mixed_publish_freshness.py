import _test_paths  # Make standalone runtime scripts importable.
import json
import subprocess
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import dashboard_refresh_daily as daily
import dashboard_refresh_sync as sync
from dashboard_refresh_health import HealthReporter


class MixedPublishFreshness(unittest.TestCase):
    def test_daily_and_health_distinguish_publication_from_freshness(self):
        now = datetime(2026, 12, 7, 17, tzinfo=daily.BJ)
        previous = '2026-12-04'
        for skipped, verified, expected_date, health in [(1, True, previous, 'partial'),
                (1, False, previous, 'partial'), (0, True, '2026-12-07', 'ok')]:
            with self.subTest(skipped=skipped), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / 'state.json'
                daily.save_state(path, {'successfulDate': previous})
                reporter = HealthReporter(now=now, adapter=object())

                def child(command, env):
                    payload = {'status': 'ok', 'published': True, 'readbackVerified': True}
                    if env['DASHBOARD_DIAGNOSTICS_STAGE'] == 'quotes':
                        payload['readbackVerified'] = verified
                    if env['DASHBOARD_DIAGNOSTICS_STAGE'] == 'forward':
                        payload.update(skippedCount=skipped, skippedCodes=['PRIVATE_SYMBOL'])
                    return subprocess.CompletedProcess(command, 0, json.dumps(payload), '')

                with patch.object(sync, '_run_child', side_effect=child), patch.object(reporter, 'emit'):
                    result = daily.run_once(now=now, state_dir=tmp, publish=True,
                                            refresh_fn=lambda publish: sync.run_refresh(publish, reporter))
                self.assertEqual(result['status'], 'ok' if verified else 'error')
                self.assertIs(result['published'], verified)
                self.assertEqual(daily.read_state(path)['successfulDate'], expected_date)
                self.assertEqual(reporter.payload['status'], health)
                self.assertEqual(result['stages']['forward']['skippedCount'], skipped)
                self.assertNotIn('PRIVATE_SYMBOL', path.read_text() + json.dumps(reporter.payload))
