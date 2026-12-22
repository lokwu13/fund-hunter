#!/usr/bin/env python3
import copy
import unittest

from auction_watch import enrich_fund_data, parse_auction_records, summarize_records


def rec(minute, pct):
    return {'time': f'2026-12-23 09:{minute:02d}', 'price': 100 * (1 + pct / 100), 'pct': pct}


def series(moves):
    return [rec(minute, moves.get(minute, 0)) for minute in range(15, 26)]


class AuctionWatchTest(unittest.TestCase):
    def test_continuous_dip_is_one_episode_and_exact_minus_five_is_not_dip(self):
        rows = series({16: -5, 17: -5.01, 18: -8, 19: -6})
        result = summarize_records(rows, 100)
        self.assertEqual(result['coverageStatus'], 'full')
        self.assertEqual(result['dipCount'], 1)
        self.assertEqual(result['dipPointCount'], 3)
        self.assertEqual(result['minPct'], -8)
        self.assertEqual(result['minTime'], '09:18')

    def test_two_separate_dips_and_recovery(self):
        rows = series({16: -6, 17: -4, 20: -9, 21: -8, 22: -4})
        result = summarize_records(rows, 100)
        self.assertEqual(result['dipCount'], 2)
        self.assertEqual(result['minPct'], -9)
        self.assertEqual(result['minTime'], '09:20')
        self.assertEqual(result['lastPct'], 0)
        self.assertEqual(result['repairPct'], 9)
        self.assertEqual(len(result['episodes']), 2)

    def test_missing_coverage_never_becomes_zero(self):
        result = summarize_records([], 100)
        self.assertEqual(result['coverageStatus'], 'missing')
        self.assertIsNone(result['dipCount'])
        partial = summarize_records([rec(20, -9), rec(21, 0)], 100)
        self.assertEqual(partial['coverageStatus'], 'partial')
        gap = series({20: -9})
        gap = [r for r in gap if r['time'] != '2026-12-23 09:18']
        gapped = summarize_records(gap, 100)
        self.assertEqual(gapped['coverageStatus'], 'partial')
        self.assertEqual(gapped['firstTime'], '09:15')
        self.assertEqual(gapped['lastTime'], '09:25')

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

    def test_same_result_reaches_step3_bottom_watch_and_my_stocks(self):
        item = {'code': '600000.SH', 'name': '浦发银行', 'tradeDate': '2026-12-23',
                'coverageStatus': 'full', 'dipCount': 2, 'dipPointCount': 3,
                'minPct': -9, 'minTime': '09:20', 'lastPct': 0, 'repairPct': 9,
                'firstTime': '09:15', 'lastTime': '09:25', 'pointCount': 7, 'records': []}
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
        self.assertEqual(stock['dipCount'], 2)
        self.assertEqual(stock['repairPct'], 9)
        self.assertNotEqual(data, original)


if __name__ == '__main__':
    unittest.main()
