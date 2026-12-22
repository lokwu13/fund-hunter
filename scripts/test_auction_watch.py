#!/usr/bin/env python3
import copy
import unittest
from datetime import datetime

from auction_watch import TZ, enrich_fund_data, merge_fetch, parse_auction_records, summarize_records


def rec(date, minute, pct):
    return {'time': f'{date} 09:{minute:02d}', 'price': 100 * (1 + pct / 100), 'pct': pct}


def series(date='2026-12-23', moves=None):
    moves = moves or {}
    return [rec(date, minute, moves.get(minute, 0)) for minute in range(15, 26)]


def fetched(code, rows):
    return {'code': code, 'records': rows, 'preClose': 100, 'error': None}


class AuctionWatchTest(unittest.TestCase):
    def test_many_breaks_and_recovery_count_only_one_day(self):
        rows = series(moves={16: -6, 17: -4, 18: -7, 20: -9, 21: -8, 22: -4, 25: 0})
        result = summarize_records(rows, 100)
        self.assertEqual(result['coverageStatus'], 'full')
        self.assertIs(result['dayHit'], True)
        self.assertIs(result['everBelowMinus5'], True)
        self.assertIs(result['recoveredAtOrAboveMinus5'], True)
        self.assertEqual(result['dipPointCount'], 4)
        self.assertEqual(result['minPct'], -9)
        self.assertEqual(result['repairPct'], 9)

    def test_only_close_still_below_minus_five_does_not_count(self):
        no_recovery = summarize_records(series(moves={20: -9, 25: -5.01}), 100)
        self.assertIs(no_recovery['dayHit'], False)
        self.assertIs(no_recovery['recoveredAtOrAboveMinus5'], False)
        exact_dip_only = summarize_records(series(moves={20: -5, 25: 0}), 100)
        self.assertIs(exact_dip_only['everBelowMinus5'], False)
        self.assertIs(exact_dip_only['dayHit'], False)
        minus_two = summarize_records(series(moves={20: -5.01, 25: -2}), 100)
        self.assertIs(minus_two['dayHit'], True)
        exact_recovery = summarize_records(series(moves={20: -9, 25: -5}), 100)
        self.assertIs(exact_recovery['dayHit'], True)
        red = summarize_records(series(moves={20: -9, 25: 1}), 100)
        self.assertIs(red['dayHit'], True)

    def test_missing_or_gapped_coverage_does_not_judge_today(self):
        missing = summarize_records([], 100)
        self.assertEqual(missing['coverageStatus'], 'missing')
        self.assertIsNone(missing['dayHit'])
        gap = [r for r in series(moves={20: -9}) if r['time'] != '2026-12-23 09:18']
        gapped = summarize_records(gap, 100)
        self.assertEqual(gapped['coverageStatus'], 'partial')
        self.assertIsNone(gapped['dayHit'])

    def test_cumulative_by_day_and_reset_after_leaving_both_lists(self):
        cache = {'version': 1, 'days': {}}
        code = '600000.SH'
        targets = {code: {'code': code, 'name': '浦发银行'}}
        d1 = merge_fetch(cache, '20261223', targets,
                         [fetched(code, series('2026-12-23', {20: -9, 25: 0}))],
                         datetime(2026, 12, 23, 9, 26, tzinfo=TZ))
        self.assertEqual(d1['items'][code]['cumulativeCount'], 1)
        d2 = merge_fetch(cache, '20261224', targets,
                         [fetched(code, series('2026-12-24', {16: -6, 20: -9, 25: 1}))],
                         datetime(2026, 12, 24, 9, 26, tzinfo=TZ))
        self.assertEqual(d2['items'][code]['cumulativeCount'], 2)
        d3 = merge_fetch(cache, '20261225', targets,
                         [fetched(code, series('2026-12-25', {20: -9, 25: -2}))],
                         datetime(2026, 12, 25, 9, 26, tzinfo=TZ))
        self.assertEqual(d3['items'][code]['cumulativeCount'], 3)  # 9:25为-2%也要累计。
        # 晚间已退出第3步和我的个股，空名单必须原样保存，不能回退成早间名单。
        enrich_fund_data({'stocks': [], 'funnel': {'steps': []}}, cache, '20261225')
        self.assertEqual(cache['days']['20261225']['membershipCodes'], [])
        d4 = merge_fetch(cache, '20261228', targets,
                         [fetched(code, series('2026-12-28', {20: -9, 25: 0}))],
                         datetime(2026, 12, 28, 9, 26, tzinfo=TZ))
        self.assertEqual(d4['items'][code]['cumulativeCount'], 1)

    def test_parse_uses_f53_and_excludes_regular_session(self):
        payload = {'data': {'preClose': 100, 'trends': [
            '2026-12-23 09:20,91,91,92,90,10,9100,91,0,0,0,0',
            '2026-12-23 09:30,100,100,100,100,20,20000,100,0,0,0,0',
        ]}}
        rows, pre_close, error = parse_auction_records(payload, '20261223')
        self.assertEqual(pre_close, 100)
        self.assertIsNone(error)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['pct'], -9)

    def test_same_cumulative_reaches_step3_bottom_watch_and_my_stocks(self):
        item = {'code': '600000.SH', 'name': '浦发银行', 'tradeDate': '2026-12-23',
                'coverageStatus': 'full', 'dayHit': True, 'cumulativeCount': 3,
                'everBelowMinus5': True, 'recoveredAtOrAboveMinus5': True, 'dipPointCount': 4,
                'minPct': -9, 'minTime': '09:20', 'lastPct': 0, 'repairPct': 9,
                'firstTime': '09:15', 'lastTime': '09:25', 'pointCount': 11, 'records': []}
        cache = {'version': 1, 'days': {'20261223': {'items': {'600000.SH': item}, 'final': True}}}
        data = {'stocks': [{'code': '600000.SH', 'name': '浦发银行'}],
                'funnel': {'steps': [{'n': 3, 'key': 'vcp',
                                      'rows': [{'code': '600000.SH', 'name': '浦发银行'}],
                                      'bottomShapeRows': [{'code': '600000.SH', 'name': '浦发银行'}]}]}}
        original = copy.deepcopy(data)
        enrich_fund_data(data, cache, '20261223')
        stock = data['stocks'][0]['auctionWatch']
        step = data['funnel']['steps'][0]
        self.assertEqual(stock, step['rows'][0]['auctionWatch'])
        self.assertEqual(stock, step['bottomShapeRows'][0]['auctionWatch'])
        self.assertEqual(stock['cumulativeCount'], 3)
        self.assertIs(stock['dayHit'], True)
        self.assertEqual(data['auctionWatch']['eventCount'], 1)
        self.assertEqual(data['auctionWatch']['cumulativeEventCount'], 3)
        self.assertNotEqual(data, original)


if __name__ == '__main__':
    unittest.main()
