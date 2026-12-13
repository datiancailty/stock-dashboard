"""Last-good dividend retention: synthetic transport, real parsing, no network."""
import _test_paths  # Make standalone runtime scripts importable.
import copy
import io
import json
import unittest
from contextlib import redirect_stdout
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import Mock, patch

import personal_dividend_refresh_sync as m
from test_public_forward_basis import row

OLD = '2026-09-10T18:05:00+08:00'
NOW = datetime.fromisoformat('2026-10-09T18:05:00+08:00')
STOCKS = [{'code': '600000', 'name': '合成甲'}]


def stored():
    record = m.forward_basis.build_records([row(), row('2025-06-30', '5')], [], STOCKS, OLD)[0]
    assert record['status'] == 'ready'
    return {'stocks': [{'code': '600000', 'forwardBasis': {k: v for k, v in record.items() if k != 'code'},
                       'confirmedBasis': {'status': 'missing', 'amount': None, 'asOf': None}}]}


class RetentionTests(unittest.TestCase):
    def adapter(self, previous=None):
        previous = stored() if previous is None else previous
        a = SimpleNamespace(load_private_session=Mock(return_value=(None, {}, 'synthetic')),
                            private_watchlist=Mock(return_value=[SimpleNamespace(**s) for s in STOCKS]),
                            part4_writer_secret=Mock(side_effect=AssertionError('retention must not load writer')))
        def rpc(worker, config, token, name, body):
            self.assertEqual(name, 'personal_get_part4_v4')
            self.assertEqual(body, {})
            return copy.deepcopy(previous)
        a.private_rpc = Mock(side_effect=rpc)
        return a

    def test_all_forward_skipped_still_refreshes_confirmed_and_reports_skip_count(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from test_confirmed_dividend_basis import coverage
        from test_personal_public_forward_sync import offline_collect, content_page
        stamp=NOW.isoformat()
        def empty_report(stocks,moment):
            batch,_=offline_collect(m.collector,contents=[content_page(notice_content=' ')],
                                    stocks=stocks,now=moment.isoformat())
            return batch
        for old in ({'status': 'ready', 'asOf': stamp}, None):
            state={'code':'600000','forwardBasis':old}; a=self.adapter()
            a.part4_writer_secret=Mock(return_value='synthetic')
            def rpc(w,c,t,name,body):
                if name=='personal_get_part4_v4':return {'stocks':[copy.deepcopy(state)]}
                field={'personal_sync_forward_basis':'forwardBasis','personal_sync_confirmed_dividends':'confirmedBasis'}[name]
                state[field]={k:v for k,v in body['p_records'][0].items() if k!='code'}
                return {'stored':1}
            a.private_rpc.side_effect=rpc
            with TemporaryDirectory() as folder:
                out=m.sync(adapter=a,now=NOW,publish=True,evidence_root=Path(folder).resolve(),
                    collect_forward=empty_report,
                    collect_actual=Mock(return_value=([],[],{'asOf':stamp,'confirmedCoverage':coverage([],stamp)})))
            self.assertEqual(out['skippedCount'],out['watchlistCount']); self.assertNotEqual(out['category'],'complete')
            self.assertTrue(out['published'] and out['readbackVerified'])
            self.assertEqual((state['confirmedBasis']['status'],state['confirmedBasis']['asOf']),('ready',stamp))
            if old:self.assertEqual(state['forwardBasis'],old)
            else:self.assertEqual((state['forwardBasis']['status'],state['forwardBasis']['amount']),('missing',None))

    def test_invalid_skip_metadata_or_previous_basis_blocks_before_writer(self):
        from test_confirmed_dividend_basis import coverage
        stamp = NOW.isoformat()
        valid = stored()['stocks'][0]['forwardBasis']
        cases = [(skips, rows, valid, 'dividend_skipped_') for skips, rows in
                 [(None, []), (['600000'] * 2, []), (['600001'], []), (['600000'], [row()])]]
        for basis in ([], dict(valid, status='unknown'), dict(valid, asOf=None),
                      dict(valid, asOf='2026-09-10T18:05:00'), dict(valid, asOf='2099-01-01T00:00:00Z')):
            cases.append((['600000'], [], basis, 'dividend_retained_'))
        for skips, rows, basis, error in cases:
            with self.subTest(skips=skips, rows=bool(rows), basis=basis):
                a = self.adapter({'stocks': [{'code': '600000', 'forwardBasis': basis}]})
                with self.assertRaisesRegex(ValueError, error):
                    m.sync(adapter=a, now=NOW, publish=True, retain_previous=True,
                           collect_forward=Mock(return_value=(rows, [], {'coverageComplete': True, 'skippedCodes': skips})),
                           collect_actual=Mock(return_value=([], [], {'asOf': stamp, 'confirmedCoverage': coverage([], stamp)})))
                a.part4_writer_secret.assert_not_called()

    def test_mixed_publish_retains_forward_only_and_verifies_getter(self):
        import tempfile
        from pathlib import Path
        from test_confirmed_dividend_basis import coverage
        stocks = STOCKS + [{'code':'600001','name':'合成乙'}, {'code':'600002','name':'合成丙'}]
        a = self.adapter(); a.private_watchlist.return_value = [SimpleNamespace(**s) for s in stocks]
        a.part4_writer_secret = Mock(return_value='synthetic')
        reason = 'not_collected'
        absent = {'amount':None,'status':'missing','reason':reason,'asOf':None,'components':{
            k:{'kind':k,'year':None,'amount':None,'status':'missing','reason':reason,'amount_scope':'unknown',
               'published_at':None,'source':None,'evidence':[]} for k in ('annual','interim')}}
        state = stored()['stocks'] + [{'code':'600001','forwardBasis':absent}, {'code':'600002'}]
        old = copy.deepcopy(state[0]['forwardBasis']); names = []
        def rpc(w,c,t,name,body):
            names.append(name)
            if name=='personal_get_part4_v4': return {'stocks':copy.deepcopy(state)}
            field = {'personal_sync_forward_basis':'forwardBasis','personal_sync_confirmed_dividends':'confirmedBasis'}[name]
            records = {r['code']:{k:v for k,v in r.items() if k!='code'} for r in body['p_records']}
            for stock in state: stock[field] = records[stock['code']]
            return {'stored':len(state)}
        a.private_rpc.side_effect = rpc
        stamp = NOW.isoformat(); rows = [dict(r,SECURITY_CODE='600002',SECUCODE='600002.SH') for r in (row(),row('2025-06-30','5'))]
        fc = Mock(return_value=(rows,[],{'coverageComplete':True,'skippedCodes':['600000','600001']}))
        ac = Mock(return_value=([],[],{'asOf':stamp,'confirmedCoverage':dict(coverage([],stamp),codes=[s['code'] for s in stocks])}))
        with tempfile.TemporaryDirectory() as folder:
            out = m.sync(adapter=a,now=NOW,publish=True,collect_forward=fc,collect_actual=ac,evidence_root=Path(folder).resolve())
        self.assertEqual(names,['personal_get_part4_v4','personal_sync_forward_basis','personal_sync_confirmed_dividends','personal_get_part4_v4'])
        self.assertEqual(state[0]['forwardBasis'],old)
        self.assertEqual((state[1]['forwardBasis']['status'],state[1]['forwardBasis']['amount'],state[1]['forwardBasis']['asOf']),('missing',None,stamp))
        self.assertEqual((state[2]['forwardBasis']['status'],state[2]['forwardBasis']['asOf']),('ready',stamp))
        self.assertTrue(all(s['confirmedBasis']['asOf']==stamp for s in state))
        self.assertEqual(out['skippedCount'],2); self.assertTrue(out['published'] and out['readbackVerified'])
        self.assertNotIn('600000',json.dumps(out))

    def test_cli_retains_verified_old_basis_on_source_timeout_without_writing(self):
        import part4_official_announcement_sync as real
        a = self.adapter(); before = stored(); output = io.StringIO()
        with patch.object(real, 'load_private_session', a.load_private_session), \
             patch.object(real, 'private_watchlist', a.private_watchlist), \
             patch.object(real, 'part4_writer_secret', a.part4_writer_secret), \
             patch.object(real, 'private_rpc', a.private_rpc), \
             patch.object(m.collector, 'collect', side_effect=TimeoutError('synthetic outage')), \
             patch.object(m.collector, 'collect_confirmed') as cash, \
             patch('sys.argv', ['personal_dividend_refresh_sync.py', '--publish']), redirect_stdout(output):
            code = m.main()
        result = json.loads(output.getvalue())
        self.assertEqual(code, 0, result)
        self.assertEqual(result['status'], 'skipped')
        self.assertTrue(result['retainedPrevious'])
        self.assertTrue(result['readbackVerified'])
        self.assertFalse(result['published'])
        self.assertEqual(result['retainedAsOf'], OLD)
        self.assertEqual(before, stored())
        self.assertEqual(a.private_rpc.call_count, 1)
        a.part4_writer_secret.assert_not_called(); cash.assert_not_called()
    def test_verified_retention_appends_only_reviewed_categories_to_actions_summary(self):
        from contextlib import redirect_stderr
        from pathlib import Path
        from tempfile import TemporaryDirectory
        import subprocess
        cases = [(TimeoutError('secret URL'), 'timeout', 'timeout'),
                 (subprocess.TimeoutExpired(['secret command'], 10), 'timeout', 'timeout'),
                 (json.JSONDecodeError('secret body', 'secret', 0), 'json_decode_error', 'invalid_data'),
                 (ValueError('confirmed_public_provider_failed'), 'confirmed_public_provider_failed', 'provider_failed'),
                 (ValueError('dividend_actual_scan_incomplete'), 'dividend_actual_scan_incomplete', 'invalid_data')]
        with TemporaryDirectory() as folder:
            summary = Path(folder) / 'summary'
            for error, raw, mapped in cases:
                setattr(error, 'step', 'confirmed_f10')
                summary.write_text('existing\n'); stderr = io.StringIO()
                with self.subTest(raw=raw), patch.dict(m.os.environ, GITHUB_ACTIONS='true', GITHUB_STEP_SUMMARY=str(summary)), redirect_stderr(stderr):
                    out = m.sync(adapter=self.adapter(), now=NOW, retain_previous=True, collect_forward=Mock(side_effect=error))
                    line = f'[forward] retained_fallback step=confirmed_f10 raw={raw} category={mapped}\n'
                    self.assertEqual(stderr.getvalue(), line)
                    self.assertEqual(summary.read_text(), 'existing\n' + line)
                    self.assertEqual(out['category'], mapped)
                    self.assertEqual((out['failedStep'],out['rawCategory']),('confirmed_f10',raw))

    def test_summary_is_actions_only_and_best_effort(self):
        from contextlib import redirect_stderr
        from pathlib import Path
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as folder:
            summary = Path(folder) / 'summary'
            for actions, path in [('false', summary), ('true', Path(folder))]:
                error = TimeoutError('private body'); setattr(error, 'step', 'forward_doc\nprivate')
                with patch.dict(m.os.environ, GITHUB_ACTIONS=actions, GITHUB_STEP_SUMMARY=str(path)), redirect_stderr(io.StringIO()) as stderr:
                    out = m.sync(adapter=self.adapter(), now=NOW, retain_previous=True, collect_forward=Mock(side_effect=error))
                self.assertTrue(out['retainedPrevious'])
                self.assertNotIn('failedStep', out); self.assertEqual(out['rawCategory'], 'timeout')
                self.assertEqual(stderr.getvalue(), '[forward] retained_fallback raw=timeout category=timeout\n')
                self.assertFalse(summary.exists())

    def test_unreviewed_error_or_unverified_retention_emits_nothing(self):
        from contextlib import redirect_stderr
        from tempfile import NamedTemporaryFile
        with NamedTemporaryFile() as summary, patch.dict(m.os.environ, GITHUB_ACTIONS='true', GITHUB_STEP_SUMMARY=summary.name):
            for error in (ValueError('confirmed_public_provider_failed_secret'), ValueError('confirmed_public_provider_failed\nsecret'), TimeoutError()):
                with redirect_stderr(io.StringIO()) as stderr, self.assertRaises(ValueError):
                    m.sync(adapter=self.adapter({}), now=NOW, retain_previous=True, collect_forward=Mock(side_effect=error))
                self.assertEqual(stderr.getvalue(), '')
            self.assertEqual(summary.read(), b'')

    def test_public_transport_and_response_failures_retain_without_writers(self):
        import part4_official_announcement_sync as real
        errors = [real.SyncError('official_notice_transport_failed'),
                  real.SyncError('official_notice_response_shape_invalid'),
                  json.JSONDecodeError('synthetic malformed JSON', '', 0),
                  ValueError('forward_basis_public_page_incomplete'),
                  ValueError('confirmed_public_pagination_incomplete')]
        for error in errors:
            with self.subTest(error=type(error).__name__, message=str(error)):
                a = self.adapter()
                out = m.sync(adapter=a, now=NOW, publish=True, retain_previous=True,
                             collect_forward=Mock(side_effect=error))
                self.assertTrue(out['retainedPrevious']); self.assertFalse(out['published'])
                self.assertIn(out['category'], {'provider_failed', 'invalid_data', 'timeout'})
                a.part4_writer_secret.assert_not_called()

    def test_partial_scan_and_incomplete_metadata_do_not_publish_partial_values(self):
        for phase in ('coverage', 'cash'):
            a = self.adapter()
            forward = Mock(return_value=([row()], [], {'coverageComplete':phase != 'coverage'}))
            cash = Mock(side_effect=TimeoutError('synthetic cash outage'))
            out = m.sync(adapter=a, now=NOW, publish=True, retain_previous=True,
                         collect_forward=forward, collect_actual=cash)
            self.assertTrue(out['retainedPrevious']); self.assertEqual(out['retainedAsOf'], OLD)
            a.part4_writer_secret.assert_not_called()

    def test_unusable_or_future_previous_data_cannot_be_reported_as_retained(self):
        changes = [('amount', True), ('amount', -1), ('amount', float('nan')),
                   ('amount', None), ('amount', '1'), ('amount', float('inf')), ('asOf', None), ('asOf', '2026-09-10T18:05:00'),
                   ('asOf', '2026-10-10T18:05:00+08:00'), ('status', 'conflict')]
        for key, value in changes:
            previous = stored(); previous['stocks'][0]['forwardBasis'][key] = value
            a = self.adapter(previous)
            with self.subTest(key=key,value=value), self.assertRaisesRegex(ValueError, 'dividend_retained_'):
                m.sync(adapter=a,now=NOW,publish=True,retain_previous=True,
                       collect_forward=Mock(side_effect=TimeoutError()))
            a.part4_writer_secret.assert_not_called()

    def test_missing_duplicate_or_changed_watchlist_rejects_retention(self):
        for previous in ({}, {'stocks':[]}, {'stocks':stored()['stocks']*2},
                         {'stocks':[{**stored()['stocks'][0], 'code':'600001'}]}):
            a = self.adapter(previous)
            with self.assertRaisesRegex(ValueError, 'retained_coverage_invalid'):
                m.sync(adapter=a,now=NOW,publish=True,retain_previous=True,
                       collect_forward=Mock(side_effect=TimeoutError()))
            a.part4_writer_secret.assert_not_called()

    def test_semantic_errors_auth_and_evidence_failures_are_not_downgraded(self):
        for error in (ValueError('forward_basis_evidence_path_invalid'),
                      ValueError('private_auth_failed'), RuntimeError('synthetic bug')):
            a = self.adapter()
            with self.assertRaises(type(error)):
                m.sync(adapter=a,now=NOW,publish=True,retain_previous=True,
                       collect_forward=Mock(side_effect=error))
            a.private_rpc.assert_not_called(); a.part4_writer_secret.assert_not_called()

    def test_batch_selects_manual_then_ready_forward_then_ready_cash(self):
        stamp = NOW.isoformat()
        forward = {'status': 'ready', 'amount': 999999.99, 'asOf': stamp}
        cash = {'status': 'ready', 'amount': 0, 'asOf': OLD}
        for extra, basis, expected in [({'forwardBasisOverride': 0, 'forwardOverrideAsOf': OLD}, forward, OLD),
                                       ({}, forward, stamp), ({}, {'status': 'missing'}, OLD)]:
            with self.subTest(extra=extra, basis=basis):
                stock = {'code': '600000', 'forwardBasis': basis, 'confirmedBasis': cash, **extra}
                a = self.adapter({'stocks': [stock]})
                out = m.sync(adapter=a, now=NOW, retain_previous=True, collect_forward=Mock(side_effect=TimeoutError()))
                self.assertTrue(out['retainedPrevious'])
                self.assertEqual(out['retainedAsOf'], expected)
                a.part4_writer_secret.assert_not_called()

    def test_fresh_zero_and_changed_values_replace_old_after_outage_recovers(self):
        import tempfile
        from pathlib import Path
        from test_personal_dividend_refresh_sync import DividendWriterTests
        for amount in (0,2.75):
            _,a,n,forward,cash,fc,ac=DividendWriterTests().fixture()
            forward[0].update(status='ready',amount=amount)
            saved={};names=[]
            def rpc(w,c,t,name,body):
                names.append(name)
                if name.startswith('personal_sync_'):
                    saved['forwardBasis' if name.endswith('forward_basis') else 'confirmedBasis']={k:v for k,v in body['p_records'][0].items() if k!='code'}
                    return {'stored':1}
                return {'stocks':[{'code':'600000',**copy.deepcopy(saved)}]}
            a.private_rpc.side_effect=rpc
            with tempfile.TemporaryDirectory() as folder,patch.object(m.forward_basis,'build_records',return_value=forward),patch.object(m.confirmed_basis,'build_confirmed_records',return_value=cash):
                out=m.sync(adapter=a,now=n,publish=True,retain_previous=True,collect_forward=fc,collect_actual=ac,evidence_root=Path(folder).resolve())
            self.assertTrue(out['published']);self.assertNotIn('retainedPrevious',out)
            self.assertEqual(saved['forwardBasis']['amount'],amount)
            self.assertEqual(names,['personal_sync_forward_basis','personal_sync_confirmed_dividends','personal_get_part4_v4'])

    def test_real_parser_recovery_uses_zero_interim_not_retained_previous(self):
        import tempfile
        from pathlib import Path
        from test_public_forward_basis import report
        from test_confirmed_dividend_basis import coverage
        a = self.adapter()
        retained = m.sync(adapter=a, now=NOW, publish=True, retain_previous=True,
                          collect_forward=Mock(side_effect=TimeoutError()))
        self.assertTrue(retained['retainedPrevious']); a.part4_writer_secret.assert_not_called()
        saved = {}; names = []
        def rpc(w, c, token, name, body):
            names.append(name)
            if name.startswith('personal_sync_'):
                field = 'forwardBasis' if name.endswith('forward_basis') else 'confirmedBasis'
                saved[field] = {k: v for k, v in body['p_records'][0].items() if k != 'code'}
                return {'stored': 1}
            return {'stocks': [{'code': '600000', **copy.deepcopy(saved)}]}
        a.private_rpc.side_effect = rpc
        a.part4_writer_secret = Mock(return_value='synthetic-writer')
        with tempfile.TemporaryDirectory() as folder:
            out = m.sync(adapter=a, now=NOW, publish=True, retain_previous=True, evidence_root=Path(folder),
                         collect_forward=lambda *args: ([row()], [report('公司计划不派发现金红利。')], {'coverageComplete': True}),
                         collect_actual=lambda *args: ([], [], {'asOf': NOW.isoformat(),
                                                    'confirmedCoverage': coverage([], NOW.isoformat()), 'paymentRows': []}))
        self.assertTrue(out['published']); self.assertNotIn('retainedPrevious', out)
        self.assertEqual(saved['forwardBasis']['components']['interim']['status'], 'no_distribution')
        self.assertEqual(saved['forwardBasis']['components']['interim']['amount'], 0)
        self.assertEqual(saved['forwardBasis']['amount'], .88)
        self.assertEqual(saved['forwardBasis']['asOf'], NOW.isoformat())
        self.assertEqual(names, ['personal_sync_forward_basis', 'personal_sync_confirmed_dividends', 'personal_get_part4_v4'])

    def test_write_or_postwrite_readback_failure_never_enters_retention(self):
        import tempfile
        from pathlib import Path
        from test_personal_dividend_refresh_sync import DividendWriterTests
        for phase in ('first','second','readback'):
            _,a,n,forward,cash,fc,ac=DividendWriterTests().fixture();names=[]
            def rpc(w,c,t,name,body):
                names.append(name)
                index={'first':1,'second':2,'readback':3}[phase]
                if len(names)==index:raise TimeoutError('unknown writer or readback outcome')
                return {'stored':1}
            a.private_rpc.side_effect=rpc
            with tempfile.TemporaryDirectory() as folder,patch.object(m.forward_basis,'build_records',return_value=forward),patch.object(m.confirmed_basis,'build_confirmed_records',return_value=cash),self.assertRaisesRegex(RuntimeError,'forward_rpc_result_unknown'):
                m.sync(adapter=a,now=n,publish=True,retain_previous=True,collect_forward=fc,collect_actual=ac,evidence_root=Path(folder).resolve())
            self.assertEqual(len(names),{'first':1,'second':2,'readback':3}[phase])

    def test_strict_business_parser_still_rejects_invalid_or_future_evidence(self):
        from test_personal_dividend_refresh_sync import DividendWriterTests
        for error in ('forward_basis_public_future_period','forward_basis_public_date_invalid'):
            _,a,n,forward,cash,fc,ac=DividendWriterTests().fixture()
            with patch.object(m.forward_basis,'build_records',side_effect=ValueError(error)),self.assertRaisesRegex(ValueError,error):
                m.sync(adapter=a,now=n,publish=True,retain_previous=True,collect_forward=fc,collect_actual=ac)
            a.private_rpc.assert_not_called();a.part4_writer_secret.assert_not_called()

    def test_postwrite_readback_does_not_confuse_boolean_with_number(self):
        import tempfile
        from pathlib import Path
        from test_personal_dividend_refresh_sync import DividendWriterTests
        _,a,n,forward,cash,fc,ac=DividendWriterTests().fixture();saved={}
        def rpc(w,c,t,name,body):
            if name.startswith('personal_sync_'):
                saved['forwardBasis' if name.endswith('forward_basis') else 'confirmedBasis']={k:v for k,v in body['p_records'][0].items() if k!='code'}
                return {'stored':1}
            altered=copy.deepcopy(saved);altered['confirmedBasis']['amount']=True
            return {'stocks':[{'code':'600000',**altered}]}
        a.private_rpc.side_effect=rpc
        with tempfile.TemporaryDirectory() as folder,patch.object(m.forward_basis,'build_records',return_value=forward),patch.object(m.confirmed_basis,'build_confirmed_records',return_value=cash),self.assertRaisesRegex(RuntimeError,'forward_rpc_result_unknown'):
            m.sync(adapter=a,now=n,publish=True,retain_previous=True,collect_forward=fc,collect_actual=ac,evidence_root=Path(folder).resolve())
        self.assertEqual(a.private_rpc.call_count,3)

    def test_retained_run_reports_partial_health_and_recovery_reports_ok(self):
        from dashboard_refresh_health import HealthReporter
        import dashboard_refresh_sync as chain

        def stage(name,*args):
            if name=='forward':return {'status':'skipped','category':'timeout','published':False,'retainedPrevious':True,'readbackVerified':True,'retainedAsOf':OLD}
            return {'status':'ok','published':True,'readbackVerified':True}

        reporter=HealthReporter(adapter=object(),now=NOW)
        with patch.object(chain,'run_stage',side_effect=stage), patch.object(reporter,'emit'):
            result=chain.run_refresh(True,reporter)
        self.assertEqual(result['status'],'error');self.assertFalse(result['published'])
        self.assertTrue(result['stages']['forward']['retainedPrevious'])
        self.assertEqual(reporter.payload['status'],'partial')
        self.assertEqual(reporter.payload['stages']['forward']['status'],'skipped')
        self.assertFalse(reporter.payload['stages']['forward']['published'])

        reporter=HealthReporter(adapter=object(),now=NOW.replace(day=12))
        with patch.object(chain,'run_stage',return_value={'status':'ok','published':True,'readbackVerified':True}), patch.object(reporter,'emit'):
            result=chain.run_refresh(True,reporter)
        self.assertEqual(result['status'],'ok');self.assertTrue(result['published'])
        self.assertEqual(reporter.payload['status'],'ok')
        self.assertEqual(reporter.payload['targetDate'],'2026-10-12')

    def test_unattested_skips_or_other_stage_skips_cannot_claim_retention(self):
        import subprocess
        import dashboard_refresh_sync as chain
        good={'status':'skipped','category':'timeout','published':False,'retainedPrevious':True,
              'readbackVerified':True,'retainedAsOf':OLD,'watchlistCount':1,'usableCount':1}
        for name,change in [('news',{}),('forward',{'readbackVerified':1}),('forward',{'usableCount':0}),
                            ('forward',{'published':True}),('forward',{'retainedAsOf':'2099-01-01T00:00:00+08:00'})]:
            payload={**good,**change}
            with patch.object(chain,'_run_child',return_value=subprocess.CompletedProcess([],0,json.dumps(payload),'')):
                out=chain.run_stage(name,['synthetic'],True)
            self.assertEqual(out['status'],'error');self.assertNotIn('retainedPrevious',out)

    def test_stage_reports_retention_as_skipped_not_fresh_publication(self):
        import subprocess
        import dashboard_refresh_sync as chain
        payload = {'status':'skipped','category':'timeout','published':False,
                   'retainedPrevious':True,'readbackVerified':True,'retainedAsOf':OLD,
                   'watchlistCount':1,'usableCount':1,'source':'eastmoney_public'}
        with patch.object(chain,'_run_child',return_value=subprocess.CompletedProcess([],0,json.dumps(payload),'')):
            out = chain.run_stage('forward',['synthetic'],True)
        self.assertEqual(out['status'],'skipped')
        self.assertTrue(out['retainedPrevious']); self.assertEqual(out['retainedAsOf'],OLD)
        self.assertFalse(out['published'])


if __name__ == '__main__':
    unittest.main()
