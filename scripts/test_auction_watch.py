#!/usr/bin/env python3
import copy
import unittest
from datetime import datetime
from unittest.mock import Mock, patch

from auction_watch import TZ, enrich_fund_data, fetch_one, merge_fetch, parse_fenshi_page, summarize_records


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

    def test_parse_fenshi_ticks_and_excludes_regular_session(self):
        payload = {'data': {'cp': 100000, 'tc': 2, 'data': [
            {'t': 92006, 'p': 91000, 'v': 10, 'bs': 4},
            {'t': 93001, 'p': 100000, 'v': 20, 'bs': 1},
        ]}}
        rows, pre_close, meta, error = parse_fenshi_page(payload, '20261223')
        self.assertEqual(pre_close, 100)
        self.assertIsNone(error)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['time'], '2026-12-23 09:20:06')
        self.assertEqual(rows[0]['pct'], -9)
        self.assertEqual(rows[0]['volume'], 10)
        self.assertEqual(rows[0]['bs'], 4)
        self.assertEqual(meta['lastTick'], 93001)

    def test_sparse_ticks_require_capture_completeness(self):
        rows = [{'time': '2026-12-23 09:20:06', 'pct': -9},
                {'time': '2026-12-23 09:25:00', 'pct': 0}]
        complete = summarize_records(rows, 100, capture_complete=True)
        self.assertEqual(complete['coverageStatus'], 'full')
        self.assertIs(complete['dayHit'], True)
        incomplete = summarize_records(rows, 100, capture_complete=False)
        self.assertEqual(incomplete['coverageStatus'], 'partial')
        self.assertIsNone(incomplete['dayHit'])

    def test_dizal_688192_deep_dip_then_near_flat_is_one_daily_hit(self):
        # 用户提供的2026-12-24真实正样本：09:16:36报58.00，09:25修复至63.30。
        rows = [
            {'time': '2026-12-24 09:15:03', 'price': 63.4, 'pct': 0.0},
            {'time': '2026-12-24 09:16:36', 'price': 58.0, 'pct': -8.5174},
            {'time': '2026-12-24 09:20:00', 'price': 63.2, 'pct': -0.3155},
            {'time': '2026-12-24 09:25:00', 'price': 63.3, 'pct': -0.1577},
        ]
        result = summarize_records(rows, 63.4, capture_complete=True)
        self.assertEqual(result['coverageStatus'], 'full')
        self.assertIs(result['dayHit'], True)
        self.assertEqual(result['dipPointCount'], 1)
        self.assertEqual(result['minPct'], -8.52)
        self.assertEqual(result['minTime'], '09:16:36')
        self.assertEqual(result['lastPct'], -0.16)
        self.assertEqual(result['repairPct'], 8.36)

    @patch('auction_watch.requests.get')
    def test_junshi_688180_opening_match_at_92501_is_complete_daily_hit(self, get):
        # 用户第二个真实样本：接口没有92500，开盘撮合在92501，必须纳入。
        response = Mock()
        response.json.return_value = {'rc': 0, 'data': {'cp': 25790, 'tc': 4, 'data': [
            {'t': 91837, 'p': 24180, 'v': 569.6, 'bs': 4},
            {'t': 92458, 'p': 25780, 'v': 141.36, 'bs': 4},
            {'t': 92501, 'p': 25800, 'v': 230.91, 'bs': 1},
            {'t': 93001, 'p': 25940, 'v': 169.83, 'bs': 2},
        ]}}
        response.raise_for_status.return_value = None
        get.return_value = response
        result = fetch_one('688180.SH', '20261224')
        summary = summarize_records(result['records'], result['preClose'], result['auctionComplete'])
        self.assertIs(result['auctionComplete'], True)
        self.assertEqual(len(result['records']), 3)
        self.assertEqual(result['records'][-1]['time'], '2026-12-24 09:25:01')
        self.assertEqual(summary['coverageStatus'], 'full')
        self.assertIs(summary['dayHit'], True)
        self.assertEqual(summary['minPct'], -6.24)
        self.assertEqual(summary['lastPct'], 0.04)

    @patch('auction_watch.requests.get')
    def test_fetch_one_stops_after_continuous_auction_and_never_passes_date(self, get):
        response = Mock()
        response.json.return_value = {'rc': 0, 'data': {'cp': 100000, 'tc': 3, 'data': [
            {'t': 92006, 'p': 91000, 'v': 10, 'bs': 4},
            {'t': 92500, 'p': 100000, 'v': 20, 'bs': 4},
            {'t': 93001, 'p': 100000, 'v': 30, 'bs': 1},
        ]}}
        response.raise_for_status.return_value = None
        get.return_value = response
        result = fetch_one('600000.SH', '20261223')
        self.assertEqual(get.call_count, 1)
        params = get.call_args.kwargs['params']
        self.assertNotIn('date', params)
        self.assertNotIn('_var', params)
        self.assertIs(result['auctionComplete'], True)
        self.assertEqual(result['pagesFetched'], 1)
        self.assertEqual(len(result['records']), 2)

    def test_raw_ticks_pruned_but_daily_history_and_cumulative_survive(self):
        cache = {'version': 1, 'days': {}}
        code = '600000.SH'
        targets = {code: {'code': code, 'name': '浦发银行'}}
        for day_number in range(1, 14):
            date = f'202612{day_number:02d}'
            merge_fetch(cache, date, targets,
                        [fetched(code, series(f'2026-12-{day_number:02d}', {20: -9, 25: 0}))],
                        datetime(2026, 12, day_number, 22, 47, tzinfo=TZ))
        self.assertEqual(len(cache['days']), 13)
        self.assertEqual(cache['days']['20261201']['items'][code]['records'], [])
        self.assertIs(cache['days']['20261201']['items'][code]['rawRecordsArchived'], True)
        self.assertEqual(cache['days']['20261213']['items'][code]['cumulativeCount'], 13)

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
