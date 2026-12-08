"""Shared-domain contracts with fixed outputs from the reviewed 7e378a41 baseline."""
import _test_paths  # Make standalone runtime scripts importable.
import copy
import importlib
import importlib.util
import json
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

BJ = ZoneInfo('Asia/Shanghai')
EXPECTED = json.loads((Path(__file__).parent / 'fixtures/shared_domain_expected.json').read_text())


class SharedDomainTests(unittest.TestCase):
    def test_position_consumer_uses_pure_module_with_exact_old_results(self):
        import dashboard_technical_indicators as domain
        import personal_technical_snapshot_sync as consumer
        self.assertTrue(hasattr(domain, 'position_item'), 'range position is still borrowed from legacy main')
        self.assertIs(consumer.position_item, domain.position_item)
        fixtures = [(None, []), (0, None), (None, [{'low': 1, 'high': 3}]),
                    (1, [{}]), (1, [{'low': None, 'high': 3}]),
                    (3, [{'low': 2, 'high': 2}])]
        fixtures += [(value, [{'low': 0, 'high': 3}]) for value in (-1, 0, 0.999, 1, 1.001, 2, 3, 4)]
        for (current, rows), expected in zip(fixtures, EXPECTED['position'], strict=True):
            with self.subTest(current=current, rows=rows):
                if expected[0] == 'error':
                    with self.assertRaises(Exception) as caught:
                        domain.position_item(current, rows)
                    self.assertEqual([type(caught.exception).__name__, str(caught.exception)], expected[1:])
                else:
                    self.assertEqual(domain.position_item(current, rows), expected[1])

    def test_news_normalization_is_shared_without_legacy_writer(self):
        self.assertIsNotNone(importlib.util.find_spec('dashboard_news_normalization'), 'missing pure news module')
        domain = importlib.import_module('dashboard_news_normalization')
        import personal_news_sync as consumer
        self.assertIs(consumer.news, domain)
        stocks = [{'code': '600000', 'name': '合成甲'}, {'code': '000001', 'name': '合成乙'}]
        cases = [(None, ''), ('', ''), ('每10股派发现金红利2元', '合成甲实施公告'),
                 ('归母净利润2亿元，分红比例50%，总股本1亿股', '合成甲股东回报规划'),
                 ('现金分红总额2亿元；总股本4亿股', '合成甲利润分配预案'),
                 ('营业收入1, 234. 56万元，尚需提交', '合成甲公告')]
        for (content, title), expected in zip(cases, EXPECTED['normalization'], strict=True):
            with self.subTest(title=title):
                cleaned = domain.clean_text(content)
                self.assertEqual(cleaned, expected['cleaned'])
                self.assertEqual(domain.extract_estimate(cleaned, title), expected['estimate'])
        raw = [{'code': '600000', 'title': '<b>合成甲公告</b>', 'content': None,
                'date': '2026-09-01', 'jumpUrl': None}]
        raw += [dict(raw[0], content='每10股派2元'), {'code': '000001', 'title': '合成乙公告', 'date': '2026-09-01'},
                {'title': '不在自选范围', 'date': '2026-09-01'}]
        now = datetime(2026, 9, 4, 18, tzinfo=BJ)
        for item, expected in zip(raw, EXPECTED['identity'], strict=True):
            self.assertEqual(domain.identify_stock(item, stocks), expected['stock'])
            self.assertEqual(domain.item_id(stocks[0], item), expected['id'])
        current = consumer.map_items(raw, stocks, [], now)
        self.assertEqual(current, EXPECTED['mapped'])
        self.assertEqual(len(current), 2)
        self.assertIsNone(current[0]['estimatedDividendPerShare'])
        self.assertEqual(consumer.map_items(raw, stocks, current, now), [])

    def test_recommendation_outcomes_keep_30_session_and_missing_semantics(self):
        self.assertIsNotNone(importlib.util.find_spec('dashboard_recommendation_outcomes'), 'missing outcome domain')
        domain = importlib.import_module('dashboard_recommendation_outcomes')
        import personal_recommendation_eval_sync as consumer
        self.assertIs(consumer.evaluate_recommendations, domain.evaluate_recommendations)
        self.assertIs(consumer.recommendation_stats, domain.recommendation_stats)
        start = date(2026, 7, 1)
        days = [start + timedelta(days=i) for i in range(1, 60) if (start + timedelta(days=i)).weekday() < 5]
        now = datetime.combine(days[35], datetime.min.time(), tzinfo=BJ)
        base = dict(id='original-id', recommendationId='original-rec', recommendedAt=start.isoformat(),
                    code='600000', action='分批买入', snapshot={'price': 100}, evaluation=None)
        for size, hit_at in [(0, None), (1, None), (29, None), (30, None), (31, 31), (30, 30), (31, 1)]:
            rows = [{'date': day, 'close': 102, 'low': 99, 'high': 106 if i == hit_at else 104}
                    for i, day in enumerate(days[:size], 1)]
            cases = [base, {**base, 'snapshot': None}, {**base, 'snapshot': {}},
                     {**base, 'recommendedAt': 'invalid'}, {**base, 'action': '当前不买'},
                     {**base, 'action': '当前不买', 'evaluation': {'status': 'not_scored', 'extra': None}}]
            expected_cases = EXPECTED['windows'][f'{size}/{hit_at}']
            for record, (ev, stats, changed, repeated) in zip(cases, expected_cases, strict=True):
                data = {'records': [copy.deepcopy(record)]}
                expected_data = {'records': [{**record, 'evaluation': EXPECTED['evaluations'][ev]}]}
                expected_stats = EXPECTED['stats'][stats]
                with self.subTest(size=size, hit=hit_at, record=record):
                    def evaluate():
                        return domain.evaluate_recommendations(data, fetch_rows=lambda *args: rows, now=lambda: now)
                    self.assertEqual(evaluate(), (changed, expected_stats))
                    self.assertEqual(json.dumps(data, sort_keys=True), json.dumps(expected_data, sort_keys=True))
                    self.assertEqual(domain.recommendation_stats(data['records']), expected_stats)
                    self.assertEqual(evaluate(), (repeated, expected_stats))

    def test_history_fetcher_uses_normal_module_with_exact_transport_contract(self):
        self.assertIsNotNone(importlib.util.find_spec('dashboard_recommendation_history'), 'missing history adapter')
        domain = importlib.import_module('dashboard_recommendation_history')
        import personal_recommendation_eval_sync as consumer
        self.assertIs(consumer.legacy_fetcher, domain.history_fetcher)

        class OfflineHTTP:
            class RequestException(Exception):
                pass
            def __init__(self, bodies):
                self.bodies = list(bodies)
                self.calls = []
            def get(self, *args, **kwargs):
                self.calls.append((args, kwargs))
                body = self.bodies.pop(0)
                if body == 'error':
                    raise self.RequestException('synthetic transport failure')
                return SimpleNamespace(raise_for_status=lambda: None, json=lambda: copy.deepcopy(body))

        start, end = date(2026, 9, 1), date(2026, 9, 4)
        for code in ('600000', '000001', '110001'):
            market = 'sh' if code.startswith(('5', '6', '9', '11')) else 'sz'
            primary = {'data': {'klines': ['2026-09-01,100,101,102,99,500', '2026-09-02,100,,0,0,500']}}
            fallback = {'data': {market + code: {'day': [['2026-09-01', '100', '101', '102', '99', '500']]}}}
            for bodies in ([primary], [{'data': None}, fallback], ['error', 'error'],
                           [{'data': {'klines': ['bad-date,1,2,3,4']}}, fallback]):
                after = OfflineHTTP(bodies)
                fetch = domain.history_fetcher(after)
                self.assertEqual(after.calls, [], 'factory must not fetch')
                with self.subTest(code=code, responses=len(bodies)):
                    expected = [] if bodies[0] == 'error' else [dict(date=start, close=101.0, high=102.0, low=99.0)]
                    headers = {'User-Agent': 'Mozilla/5.0', 'Referer': 'https://quote.eastmoney.com/'}
                    params = dict(secid=('1.' if market == 'sh' else '0.') + code, klt='101', fqt='0',
                                  lmt='1000', beg='20260822', end='20260907', fields1='f1,f2,f3,f4,f5,f6',
                                  fields2='f51,f52,f53,f54,f55,f56', ut='fa5fd1943c7b386f172d6893dbfba10b')
                    expected_calls = [(('https://push2his.eastmoney.com/api/qt/stock/kline/get',),
                                       dict(params=params, headers=headers, timeout=20))]
                    if len(bodies) == 2:
                        expected_calls.append((('https://web.ifzq.gtimg.cn/appstock/app/fqkline/get',),
                                               dict(params={'param': f'{market}{code},day,2026-08-22,2026-09-07,80,'},
                                                    headers=headers, timeout=20)))
                    self.assertEqual(fetch(code, start, end), expected)
                    self.assertEqual(fetch(code, start, end), expected)
                    self.assertEqual(after.calls, expected_calls)

    def test_refresh_matches_frozen_envelope_for_settled_and_active_history(self):
        import personal_recommendation_eval_sync as consumer
        from test_personal_recommendation_eval_sync import fixture
        original, rows, calendar = fixture()
        settled = copy.deepcopy(original)
        for status in ('success', 'failed'):
            record = copy.deepcopy(original['records'][0])
            record['sourceId'] = 'settled-' + status
            record['payload'].update(date='2026-07-01', recommendedAt='2026-07-01', evaluation={
                'status': status, 'observedTradingDays': 30, 'evaluatedAt': '2026-08-31T18:00:00+08:00',
                'firstHitAt': '2026-07-02' if status == 'success' else None,
                'tradingDaysToHit': 1 if status == 'success' else None})
            settled['records'].append(record)
        mixed = copy.deepcopy(settled)
        settled['records'].pop(0)
        nonbuy = copy.deepcopy(original)
        nonbuy['records'][0]['payload'].update(action='当前不买', evaluation=None)
        for scenario, context, cal in [('active', original, calendar), ('mixed', mixed, calendar),
                                       ('settled', settled, None), ('nonbuy', nonbuy, None)]:
            captured = copy.deepcopy(context)
            def fetch(*args):
                if context in (settled, nonbuy):
                    self.fail('settled and non-buy history must not fetch')
                return rows
            kwargs = dict(as_of='2026-09-04T18:00:00+08:00', data_as_of='2026-09-04')
            with self.subTest(records=len(context['records']), calendar=cal is not None):
                case = EXPECTED['refresh_scenarios'][scenario]
                expected = {**EXPECTED['refresh_common'],
                            'records': [EXPECTED['refresh_records'][key] for key in case['records']],
                            'performance': {**EXPECTED['performance_common'], **case['performance']}}
                self.assertEqual(consumer.build_refresh(context, fetch, cal, **kwargs), expected)
                self.assertEqual(context, captured)


if __name__ == '__main__':
    unittest.main()
