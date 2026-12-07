import _test_paths  # Make standalone runtime scripts importable.
import unittest
from unittest.mock import Mock
import importlib.util
from pathlib import Path
P=Path(__file__).resolve().parents[1]/'ops/dashboard_vps.py'
class VpsTests(unittest.TestCase):
    def module(self):
        self.assertTrue(P.exists(),'VPS runner absent')
        s=importlib.util.spec_from_file_location('vps_runner',P);m=importlib.util.module_from_spec(s);s.loader.exec_module(m);return m
    def test_health_requires_all_readbacks(self):
        m=self.module();stages={k:{'status':'ok','published':True,'readbackVerified':True} for k in m.STAGES}
        daily={'status':'ok','published':True,'stages':stages,'healthPublished':True}
        self.assertTrue(m.verify_sync(daily,{'status':'ok','sourceRelease':'r','targetDate':'2026-09-29'},'r','2026-09-29'))
        stages['notices']['readbackVerified']=False
        self.assertFalse(m.verify_sync(daily,{'status':'ok','sourceRelease':'r','targetDate':'2026-09-29'},'r','2026-09-29'))
    def test_stale_health_and_partial_rejected(self):
        m=self.module();self.assertFalse(m.verify_sync({'status':'skipped'},{'status':'ok'},'r','2026-09-29'))
    def test_current_status_rejects_old_running_and_mismatched_state(self):
        from datetime import datetime
        from zoneinfo import ZoneInfo
        import hashlib,json
        m=self.module();self.assertTrue(hasattr(m,'current_status'),'current-slot status gate absent')
        now=datetime(2026,9,30,22,0,tzinfo=ZoneInfo('Asia/Shanghai'))
        state={'attemptedDate':'2026-09-30','sourceRelease':'r','lastStatus':'ok','result':{'status':'ok','published':True,'healthPublished':True,'stages':{k:{'status':'ok','published':True,'readbackVerified':True} for k in m.STAGES}}}
        digest=hashlib.sha256(json.dumps(state,sort_keys=True,separators=(',',':')).encode()).hexdigest()
        receipt={'targetDate':'2026-09-30','release':'r','dailyStatus':'ok','syncVerified':True,'checkedAt':'2026-09-30T20:00:00+08:00','dailyStateSha256':digest,'part3Prepared':True,'part3PayloadSha256':'abc'}
        mirror={'ok':True,'arm_modified':False,'payload_sha256':'abc','checkedAt':'2026-09-30T20:01:00+08:00'}
        self.assertTrue(m.current_status(receipt,state,mirror,now,'r')['syncVerified'])
        self.assertTrue(m.current_status(receipt,state,mirror,now,'r')['part3Verified'])
        for bad in ({},dict(state,lastStatus='running'),dict(state,lastStatus='error'),dict(state,attemptedDate='2026-09-29')):
            self.assertFalse(m.current_status(receipt,bad,mirror,now,'r')['syncVerified'])
        self.assertFalse(m.current_status(receipt,state,dict(mirror,payload_sha256='old'),now,'r')['part3Verified'])
    def mixed(self, m) -> tuple[dict, dict]:
        local: dict[str, dict] = {k: dict(status='ok', published=True, readbackVerified=True) for k in m.STAGES}
        local['forward'].update(category='fallback_used', skippedCount=1, watchlistCount=3)
        hosted = {k: dict(status='ok', published=True) for k in m.STAGES}
        hosted['forward']['category'] = 'fallback_used'
        return (dict(status='ok', published=True, healthPublished=True, stages=local),
                dict(status='partial', sourceRelease='r', targetDate='2026-12-07', stages=hosted))

    def test_verify_mixed_exit_and_archive(self):
        import json, tempfile
        from datetime import datetime
        from unittest.mock import patch
        m = self.module()
        result, health = self.mixed(m)
        state = dict(attemptedDate=health['targetDate'], sourceRelease='r', lastStatus='ok', result=result)
        with tempfile.TemporaryDirectory() as tmp, patch.object(m, 'HOME', Path(tmp)), \
             patch.object(m, 'config', return_value={}), patch.object(m, 'prepare_bridge', return_value={'ok': True}), \
             patch('dashboard_refresh_daily.verify_release', return_value='r'), \
             patch('dashboard_refresh_daily.target_slot', return_value=health['targetDate']), \
             patch('dashboard_refresh_daily.read_state', return_value=state), \
             patch('part4_official_announcement_sync.load_private_session', return_value=(None, None, None)), \
             patch('part4_official_announcement_sync.private_rpc', return_value=health), patch('builtins.print'):
            self.assertEqual(m.verify(), 0)
            receipt = json.loads((Path(tmp) / 'sync-receipt.json').read_text())
            self.assertTrue(m.current_status(receipt, state, {}, datetime.now(m.BJ), 'r')['syncVerified'])
            health['stages']['news']['published'] = False
            self.assertEqual(m.verify(), 2)

    def test_mixed_requires_matching_evidence(self):
        m = self.module()
        for section, key, value in [
            ('forward', 'skippedCount', n) for n in (None, False, True, 0, 3, 4)
        ] + [('forward', 'watchlistCount', '3'), ('forward', 'category', 'complete'),
             ('local_news', 'readbackVerified', False), ('hosted_forward', 'category', 'complete'),
             ('hosted_news', 'status', 'error'), ('hosted_news', 'published', False),
             ('health', 'sourceRelease', 'old'), ('health', 'targetDate', 'old'),
             ('health', 'stages', {}), ('health', 'status', 'ok')]:
            with self.subTest(section=section, key=key, value=value):
                result, health = self.mixed(m)
                obj = {'forward': result['stages']['forward'], 'local_news': result['stages']['news'],
                       'hosted_forward': health['stages']['forward'], 'hosted_news': health['stages']['news'],
                       'health': health}[section]
                obj[key] = value
                self.assertFalse(m.verify_sync(result, health, 'r', '2026-12-07'))

    def test_spool_rejects_symlink(self):
        import tempfile,os
        m=self.module()
        self.assertTrue(hasattr(m,'read_spool'),'descriptor-based spool reader absent')
        with tempfile.TemporaryDirectory() as root:
            p=Path(root)/'data';p.write_text('{}');p.chmod(0o600)
            link=Path(root)/'link';link.symlink_to(p)
            with self.assertRaises((ValueError,OSError)):m.read_spool(link,os.getuid())
            self.assertEqual(m.read_spool(p,os.getuid()),b'{}')
    def test_archive_rejects_unknown_fields(self):
        m=self.module()
        with self.assertRaises(ValueError):m.sanitize_log({'event':'http_start','token':'secret'})
        self.assertEqual(m.sanitize_log({'event':'http_start','host':'example.com','pid':1,'at':'2026-09-29T00:00:00+00:00'})['host'],'example.com')
if __name__=='__main__':unittest.main()
