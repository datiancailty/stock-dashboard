"""Synthetic getter → three live-table adapters → exact readback. No network."""
import copy
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

from test_personal_public_forward_sync import index_note, index_page, content_page, row, report, STOCKS
from test_confirmed_dividend_basis import row as paid_row
import part4_official_announcement_sync as api
import personal_dividend_refresh_sync as sync

NOW = datetime.fromisoformat('2026-10-20T15:00:00+08:00')
SUMMARY = report('本报告期每10股派发现金红利5元（含税）。')


def snapshot(doc=SUMMARY, table=None, age=1):
    stamp = (NOW - timedelta(days=age)).isoformat()
    record = sync.forward_basis.build_records(table or [row()], [doc], STOCKS, stamp)[0]
    del record['code']
    return record


class IncrementalTests(unittest.TestCase):
    def refresh(self, old, *, table=None, recent=(), full=SUMMARY, extra=(), earlier=None):
        state = {'code': STOCKS[0]['code'], 'forwardBasis': copy.deepcopy(old)}
        calls, windows, documents = [], [], []
        def rpc(w, c, t, name, body):
            calls.append(name)
            if name == 'personal_get_part4_v4':
                return {'stocks': [copy.deepcopy(state)]}
            field = {'personal_sync_forward_basis': 'forwardBasis',
                     'personal_sync_confirmed_dividends': 'confirmedBasis'}[name]
            state[field] = {k: v for k, v in body['p_records'][0].items() if k != 'code'}
            return {'stored': 1}
        adapter = SimpleNamespace(load_private_session=lambda: (None, {}, 'unit'),
            private_watchlist=lambda *a: [SimpleNamespace(**STOCKS[0])],
            private_rpc=rpc, part4_writer_secret=lambda *a: 'unit')
        def fetch(code, page, **kw):
            windows.append(kw)
            if not kw:
                return index_page([*extra, index_note(full)] + ([index_note(earlier)] if earlier else []))
            self.assertEqual(kw, {'window_start': NOW.date()-timedelta(days=29), 'window_end': NOW.date()})
            if isinstance(recent, Exception):
                raise recent
            return index_page(list(recent[page-1:page]), page_size=1, page_index=page, total_hits=len(recent))
        def response(url):
            params = parse_qs(urlparse(url).query)
            if 'art_code' in params:
                documents.append(params['art_code'][0])
                if earlier and params['art_code'][0] == earlier['id']:
                    return content_page(earlier)
                if params['art_code'][0] != full['id']:
                    return content_page(art_code=extra[0]['art_code'], notice_title=extra[0]['title'],
                                        notice_date=extra[0]['notice_date'], notice_content='特别分红方案')
                return content_page(full)
            paid = paid_row()
            if params['reportName'] == ['RPT_F10_DIVIDEND_MAIN']:
                calls.append('f10')
                rows = [{**paid, 'ASSIGN_PROGRESS': '实施方案', 'PAY_CASH_DATE': paid['EX_DIVIDEND_DATE']}]
            elif 'REPORT_DATE' in params['filter'][0]:
                calls.append('forward')
                rows = table or [row()]
            else:
                calls.append('confirmed')
                rows = [paid]
            return {'success': True, 'result': {'data': rows, 'pages': 1, 'count': len(rows)}}
        with tempfile.TemporaryDirectory() as d, patch.object(api, 'safe_curl_json', response), \
                patch.object(api, 'fetch_notice_page', fetch), \
                patch.object(sync.collector, '_private_evidence_root', return_value=Path(d).resolve()):
            result = sync.sync(adapter=adapter, now=NOW, publish=True, evidence_root=Path(d).resolve())
        self.assertEqual(calls, ['personal_get_part4_v4', 'forward', 'confirmed', 'f10',
            'personal_sync_forward_basis', 'personal_sync_confirmed_dividends', 'personal_get_part4_v4'])
        self.assertTrue(result['readbackVerified'])
        self.assertEqual(state['confirmedBasis']['amount'], .47881)
        self.assertEqual(state['confirmedBasis']['asOf'], NOW.isoformat())
        self.assertNotIn(state['code'], str(result))
        return state['forwardBasis'], result, windows, documents

    def test_replay_keeps_verified_evidence_and_only_advances_observation(self):
        for text, status in [('每10股派发现金红利5元（含税）。', 'ready'), ('无明确计划。', 'missing'),
                             ('本报告期取消分配。', 'negated'), ('公司计划不派发现金红利。', 'ready'),
                             ('公司计划不派发现金红利。本报告期每10股派发现金红利5元（含税）。', 'conflict')]:
            with self.subTest(status=status):
                old = snapshot(report(text), age=23)
                self.assertEqual(old['status'], status)
                new, out, windows, docs = self.refresh(old)
                self.assertEqual(new, {**old, 'asOf': NOW.isoformat()})
                self.assertEqual((len(windows), docs, out['incrementalCount'], out['skippedCount']), (1, [], 1, 0))

    def test_earlier_unquantified_pre_disclosure_does_not_exclude_parsed_missing(self):
        rows = [row(), row('2026-06-30', '--', '预披露', '2026-08-10')]
        old = snapshot(report('本报告期暂无量化分配预案。'), rows)
        new, out, _, docs = self.refresh(old, table=rows)
        self.assertEqual((new['status'], new['amount'], out['incrementalCount'], docs), ('missing', None, 1, []))

    def test_new_summary_on_page_two_rescans_and_updates(self):
        revised = {**report('公司计划不派发现金红利。'), 'id': 'AN2026101900000001', 'date': '2026-10-19'}
        other = {**index_note(), 'title': '普通公告', 'notice_date': '2026-10-20'}
        new, out, windows, docs = self.refresh(snapshot(), recent=[other, index_note(revised)], full=revised)
        self.assertEqual((len(windows), windows[-1], docs), (3, {}, [revised['id']]))
        self.assertEqual((new['amount'], new['asOf'], out['incrementalCount']), (.88, NOW.isoformat(), 0))

    def test_new_annual_and_interim_rows_use_full_parser_without_download(self):
        old = snapshot(table=[row('2024-12-31')])
        annual = row(amount='9', stage='董事会决议通过', notice='2026-10-20')
        for rows in ([annual], [annual, row('2026-06-30', '6', '董事会决议通过', '2026-10-20')],
                     [annual, row('2026-06-30', '6', '董事会决议通过', SUMMARY['date'])]):
            new, out, _, docs = self.refresh(old, table=rows)
            self.assertEqual(new, snapshot(table=rows, age=0))
            self.assertEqual((new['components']['annual']['amount'], docs, out['incrementalCount']), (.9, [], 1))

    def test_table_winner_is_recalculated_not_replayed_as_a_report(self):
        old = snapshot(table=[row(), row('2026-06-30', '6', '董事会决议通过', '2026-09-01')])
        rows = [row(), row('2026-06-30', '7', '实施分配', '2026-10-20')]
        new, _, _, docs = self.refresh(old, table=rows)
        self.assertEqual((new, docs), (snapshot(table=rows, age=0), []))

    def test_absent_stale_future_placeholder_or_wrong_issuer_requires_full_scan(self):
        old = snapshot()
        bad = copy.deepcopy(old)
        bad['components']['interim']['source']['dto_code'] = '600001'
        for prior in (None, snapshot(age=24), snapshot(age=-1), {**old, 'asOf': 'invalid'},
                      {**old, 'amount': True}, {**old, 'amount': 1.39}, {**old, 'asOf': '2026-10-19X15:00:00+08:00'},
                      {**old, 'status': 'other'}, bad, sync.missing_forward(None, 'not_collected'),
                      sync.missing_forward(old['asOf'], 'public_report_unavailable')):
            new, out, windows, docs = self.refresh(prior)
            self.assertEqual((windows, docs, out['incrementalCount']), ([{}], [SUMMARY['id']], 0))
            self.assertEqual(new['amount'], 1.38)

    def test_transport_skip_never_advances_or_counts_as_reuse(self):
        old = snapshot()
        new, out, _, docs = self.refresh(old, recent=api.SyncError('official_notice_transport_failed'))
        self.assertEqual((new, docs, out['skippedCount'], out['incrementalCount']), (old, [], 1, 0))

    def test_implementation_can_expose_an_earlier_report_missing_from_the_snapshot(self):
        latest = {**report('本报告期无新利润分配预案。'), 'date': '2026-08-29', 'id': 'AN2026082900000001',
                  'sourceUrl': 'https://data.eastmoney.com/notices/detail/600000/AN2026082900000001.html'}
        before = [row(), row('2026-06-30', '6', '董事会决议通过', '2026-08-10')]
        after = [row(), row('2026-06-30', '6', '实施分配', '2026-08-10')]
        old = snapshot(latest, before)
        ref = sync.forward_basis.build_records(after, [latest, SUMMARY], STOCKS, NOW.isoformat())[0]
        new, out, _, docs = self.refresh(old, table=after, full=latest, earlier=SUMMARY)
        for key in ('amount', 'status', 'reason'):
            self.assertEqual(new[key], ref[key])
        self.assertEqual(new['components']['interim']['source']['official_notice']['id'], 'eastmoney:'+SUMMARY['id'])
        self.assertEqual((new['amount'], out['incrementalCount'], len(docs)), (1.38, 0, 2))
        # Conversely, table corrections can unmask the suppressed later report.
        prior = sync.forward_basis.build_records(after, [latest, SUMMARY], STOCKS, old['asOf'])[0]
        del prior['code']
        variants = [before, [row()], [row(), row('2026-06-30', '6', '董事会决议通过', '2026-08-25')],
                    [row(), row('2026-06-30', '--', '预披露', '2026-08-10')]]
        for rows in variants:
            revised, out, _, docs = self.refresh(prior, table=rows, full=latest, earlier=SUMMARY)
            self.assertEqual((revised['status'], revised['amount']), ('missing', None))
        # A pre-upgrade report-only winner cannot prove which notices were lost.
        part = prior['components']['interim']
        for src in [part['source'], *part['evidence']]:
            src['field'].pop('subsequentUnquantifiedReports', None)
        rebuilt, out, _, docs = self.refresh(prior, table=after, full=latest, earlier=SUMMARY)
        self.assertEqual((len(docs), out['incrementalCount']), (2, 0))
        new, out, _, docs = self.refresh(rebuilt, table=after)
        self.assertEqual((new['amount'], out['incrementalCount'], docs), (1.38, 1, []))

    def test_table_period_alone_does_not_cover_a_new_interim_body(self):
        rows = [row(), row('2026-06-30', '6', '董事会决议通过', '2026-09-01')]
        body = {**index_note(), 'art_code': 'AN2026102000000001', 'title': '合成甲:2026年中期报告',
                'notice_date': '2026-10-20'}
        _, out, _, docs = self.refresh(snapshot(table=rows), table=rows, recent=[body], extra=[body])
        self.assertEqual((out['incrementalCount'], docs), (0, [SUMMARY['id']]))

    def test_backdated_table_correction_cannot_promote_an_unquantified_report(self):
        later = {**report('本报告期无新利润分配预案。'), 'date': '2026-08-29', 'id': 'AN2026082900000001',
                 'sourceUrl': 'https://data.eastmoney.com/notices/detail/600000/AN2026082900000001.html'}
        before = [row(), row('2026-06-30', '6', '实施分配', '2026-08-10')]
        after = [row(), row('2026-06-30', '6', '董事会决议通过', '2026-08-25')]
        for text in ('本报告期暂无量化分配预案。', '本报告期取消分配。'):
            earlier = report(text)
            old = sync.forward_basis.build_records(before, [later, earlier], STOCKS, snapshot()['asOf'])[0]
            del old['code']
            new, out, _, docs = self.refresh(old, table=after)
            self.assertEqual((new['status'], new['amount'], out['incrementalCount'], docs), ('missing', None, 1, []))
            part = old['components']['interim']
            for src in [part['source'], *part['evidence']]:
                src['field'].pop('subsequentUnquantifiedReports', None)
            # A legacy missing can still roll forward without inventing a receipt.
            carried, out, _, docs = self.refresh(old)
            self.assertEqual((out['incrementalCount'], docs), (1, []))
            new, out, _, docs = self.refresh(carried, table=after, full=later, earlier=earlier)
            self.assertEqual((new['status'], new['amount'], len(docs)), ('missing', None, 2))

    def test_inconsistent_component_or_related_notice_falls_back_per_stock(self):
        bad = snapshot()
        bad['components']['interim']['amount'] = .6
        bad['amount'] = 1.48
        linked = snapshot()
        part = linked['components']['interim']
        for source in [part['source'], *part['evidence']]:
            source['field']['distributionNature'] = 'special'
            source['official_notice']['relatedNotice'] = {'title': '合成甲:2026年特别分红方案'}
        for old in (bad, linked):
            new, out, _, docs = self.refresh(old)
            self.assertEqual((new['amount'], out['incrementalCount'], docs), (1.38, 0, [SUMMARY['id']]))

    def test_special_triggers_full_check_and_both_documents(self):
        note = {**index_note(), 'title': '合成甲:2026年特别分红方案', 'notice_date': '2026-10-20',
                'art_code': 'AN2026102000000001'}
        _, out, windows, docs = self.refresh(snapshot(), recent=[note], extra=[note])
        self.assertEqual((len(windows), windows[-1], out['incrementalCount']), (2, {}, 0))
        self.assertCountEqual(docs, [SUMMARY['id'], note['art_code']])

    def test_annual_requires_table_coverage_even_if_full_index_loses_the_signal(self):
        note = {**index_note(), 'title': '合成甲:2025年年度报告', 'notice_date': '2026-10-20',
                'art_code': 'AN2026102000000001'}
        rows = [row('2024-12-31')]
        for extra in ([note], []):
            with self.assertRaisesRegex(ValueError, 'annual_coverage_incomplete'):
                self.refresh(snapshot(table=rows), table=rows, recent=[note], extra=extra)
        new, out, _, docs = self.refresh(snapshot(table=rows), recent=[note])
        self.assertEqual((new['components']['annual']['year'], docs, out['incrementalCount']), (2025, [], 1))

    def test_recent_seen_summary_does_not_force_thirty_days_of_downloads(self):
        seen = {**SUMMARY, 'date': '2026-10-17'}
        old = snapshot(seen)
        new, out, _, docs = self.refresh(old, recent=[index_note(seen)])
        self.assertEqual((new, docs, out['incrementalCount']), ({**old, 'asOf': NOW.isoformat()}, [], 1))

    def test_incremental_does_not_relax_today_identity_amount_or_pagination(self):
        for bad, category in [({**row(), 'SECUCODE': '600001.SH'}, 'identity_invalid'),
                              ({**row(), 'PRETAX_BONUS_RMB': True}, 'component_amount_invalid'),
                              ({**row(), 'NOTICE_DATE': 'not-a-date'}, 'date_invalid')]:
            with self.assertRaisesRegex(ValueError, category):
                self.refresh(snapshot(), table=[bad])
        with self.assertRaisesRegex(ValueError, 'index_page_incomplete'):
            self.refresh(snapshot(), recent=[index_note()])
