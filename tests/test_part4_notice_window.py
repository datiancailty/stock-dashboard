"""Offline regression: scan the complete requested window, not all history."""
import _test_paths  # Make standalone runtime scripts importable.
import unittest
import contextlib
import io
import json
from datetime import date
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse
import part4_official_announcement_sync as m

class NoticeWindowTests(unittest.TestCase):
    def test_scan_passes_date_window_to_provider(self):
        queries = []
        def transport(url):
            queries.append(parse_qs(urlparse(url).query))
            return {'success': 1, 'data': {'list': [], 'total_hits': 0, 'page_size': 100}}
        with patch.object(m, 'safe_curl_json', side_effect=transport):
            _, coverage, _ = m.scan_stock(m.Stock('000001', '合成标的'), date(2026,8,26), date(2026,9,29))
        self.assertTrue(coverage.complete)
        self.assertEqual(queries[0].get('begin_time'), ['2026-08-26'])
        self.assertEqual(queries[0].get('end_time'), ['2026-09-29'])

    def test_filtered_scan_rejects_out_of_window_rows(self):
        row = {'art_code':'AN202608010000000001', 'notice_date':'2026-08-01', 'title':'合成公告', 'columns':[]}
        with patch.object(m, 'fetch_notice_page', return_value={'list':[row], 'total_hits':1, 'page_size':100}):
            _, coverage, _ = m.scan_stock(m.Stock('000001','合成标的'), date(2026,8,26), date(2026,9,29))
        self.assertFalse(coverage.complete)
        self.assertEqual(coverage.error, 'official_notice_window_mismatch')

    def test_other_consumers_keep_unbounded_request(self):
        with patch.object(m,'safe_curl_json',return_value={'success':1,'data':{'list':[]}}) as get:
            m.fetch_notice_page('000001',1)
        query=parse_qs(urlparse(get.call_args.args[0]).query)
        self.assertNotIn('begin_time',query)
        self.assertNotIn('end_time',query)

    def test_inclusive_boundary_dates_and_complete_pagination(self):
        calls=[]
        def transport(url):
            q=parse_qs(urlparse(url).query);calls.append(q)
            p=int(q['page_index'][0]);day=['2026-09-29','2026-08-26'][p-1]
            return {'success':1,'data':{'list':[{'art_code':f'AN20260929000000000{p}','notice_date':day,'title':'合成分红公告','columns':[],'codes':[{'stock_code':'000001'}]}],'total_hits':2,'page_size':1}}
        with patch.object(m,'safe_curl_json',side_effect=transport):
            events,coverage,count=m.scan_stock(m.Stock('000001','合成标的'),date(2026,8,26),date(2026,9,29))
        self.assertTrue(coverage.complete)
        self.assertEqual((coverage.pages,count,len(events)),(2,2,2))
        self.assertEqual([q['page_index'] for q in calls],[['1'],['2']])
        self.assertTrue(all(q['begin_time']==['2026-08-26'] and q['end_time']==['2026-09-29'] for q in calls))

    def test_failed_second_page_cannot_publish_partial_coverage(self):
        row={'art_code':'AN202609290000000001','notice_date':'2026-09-29','title':'合成分红公告','columns':[],'codes':[{'stock_code':'000001'}]}
        with patch.object(m,'fetch_notice_page',side_effect=[{'list':[row],'total_hits':2,'page_size':1},m.SyncError('official_notice_transport_failed')]):
            _,coverage,_=m.scan_stock(m.Stock('000001','合成标的'),date(2026,8,26),date(2026,9,29))
        self.assertFalse(coverage.complete)
        with self.assertRaises(m.SyncError):
            m.ensure_complete_coverage([m.Stock('000001','合成标的')],[coverage])

    def test_nonfinal_short_page_cannot_reach_any_writer(self):
        import contextlib,io,json
        row=lambda i:{'art_code':f'AN20260920000000{i:04d}','notice_date':'2026-09-20','title':'合成甲:2026年中期利润分配预案公告','columns':[],'codes':[{'stock_code':'600000','short_name':'合成甲'}]}
        output=io.StringIO();written=[]
        def rpc(worker,config,token,name,body):
            if name=='personal_sync_part4_dividend_notices':written.extend(body['p_events']);return {'stored':len(written)}
            if name=='personal_sync_part4_dividend_dates':return {'stored':len(body['p_events'])}
            if name=='personal_get_part4':return {'events':written}
            self.fail('unexpected RPC')
        with contextlib.ExitStack() as stack:
            stack.enter_context(patch('sys.argv',['sync','sync','--from','2026-09-01','--to','2026-09-30','--include-implementation-dates']))
            stack.enter_context(patch.object(m,'load_private_session',return_value=(None,None,None)))
            stack.enter_context(patch.object(m,'private_watchlist',return_value=[m.Stock('600000','合成甲')]))
            stack.enter_context(patch.object(m,'fetch_notice_page',side_effect=[{'total_hits':101,'page_size':100,'list':[row(1)]},{'total_hits':101,'page_size':100,'list':[row(101)]}]))
            secret=stack.enter_context(patch.object(m,'part4_writer_secret',return_value='synthetic'))
            calls=stack.enter_context(patch.object(m,'private_rpc',side_effect=rpc))
            stack.enter_context(contextlib.redirect_stdout(output))
            self.assertEqual(m.main(),2,'a short middle page must not be reported complete')
            secret.assert_not_called();calls.assert_not_called()
        self.assertEqual(json.loads(output.getvalue())['status'],'error')

    def test_real_failures_remain_visible_and_never_write(self):
        stock = m.Stock("600036", "合成标的")
        for scan_error, category in [(None, "official_notice_coverage_incomplete"),
                                     (m.SyncError("official_notice_page_missing"), "official_notice_page_missing")]:
            with self.subTest(category=category), contextlib.ExitStack() as stack:
                output = io.StringIO()
                stack.enter_context(patch("sys.argv", ["sync", "sync", "--from", "2026-08-01",
                    "--to", "2026-08-31"]))
                stack.enter_context(patch.object(m, "load_private_session", return_value=(None, None, None)))
                stack.enter_context(patch.object(m, "private_watchlist", return_value=[stock]))
                stack.enter_context(patch.object(m, "scan_watchlist",
                    return_value=([], [], 1), side_effect=scan_error))
                writer = stack.enter_context(patch.object(m, "part4_writer_secret"))
                rpc = stack.enter_context(patch.object(m, "private_rpc"))
                stack.enter_context(contextlib.redirect_stdout(output))
                self.assertEqual(m.main(), 2)
                self.assertEqual(json.loads(output.getvalue()), {"status": "error", "category": category})
                writer.assert_not_called()
                rpc.assert_not_called()

    def test_sync_keeps_official_only_summary_and_events(self):
        stock = m.Stock("600036", "合成标的")
        direct = {"id": "official-plan", "date": "2026-08-28", "code": stock.code,
                  "type": "分红方案公告", "source": m.DIRECT_SOURCE}
        output = io.StringIO()
        # Every external boundary is replaced; main's orchestration remains real.
        with contextlib.ExitStack() as stack:
            stack.enter_context(patch("sys.argv", ["sync", "sync", "--from", "2026-08-01",
                "--to", "2026-08-31"]))
            stack.enter_context(patch.object(m, "load_private_session", return_value=(None, None, None)))
            stack.enter_context(patch.object(m, "private_watchlist", return_value=[stock]))
            stack.enter_context(patch.object(m, "scan_watchlist", return_value=(
                [direct], [m.ScanCoverage(stock.code, 1, True, None)], 2)))
            stack.enter_context(patch.object(m, "part4_writer_secret", return_value="synthetic"))
            rpc = stack.enter_context(patch.object(m, "private_rpc", side_effect=[{"requested": 1, "stored": 1}, {"events": [direct]}]))
            stack.enter_context(contextlib.redirect_stdout(output))
            self.assertEqual(m.main(), 0)
        result = json.loads(output.getvalue())
        self.assertEqual(result["status"], "ok")
        for field in ("structuredPreDisclosureCount", "structuredCandidateCount", "structuredFailureCount"):
            self.assertEqual(result[field], 0)
        self.assertEqual(result["warnings"], [])
        self.assertTrue(result["published"] and result["readbackVerified"])
        self.assertTrue(result["coverageComplete"])
        self.assertEqual(rpc.call_args_list[0].args[4]["p_events"], [direct])


if __name__ == '__main__':
    unittest.main()
