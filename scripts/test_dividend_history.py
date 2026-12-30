# -*- coding: utf-8 -*-
import copy
import tempfile
import unittest
from pathlib import Path

import pandas as pd

import update_data as ud
from dividend_history import dividend_history_evidence


AS_OF = '20261230'
REQUIRED_YEARS = [2021, 2022, 2023, 2024, 2025]


def dividend_rows(years=REQUIRED_YEARS, div_proc='实施'):
    return [{
        'ts_code': '000001.SZ', 'end_date': f'{year}1231',
        'ann_date': f'{year + 1}0601', 'imp_ann_date': f'{year + 1}0610',
        'div_proc': div_proc, 'cash_div_tax': 0.2, 'cash_div': 0.18,
        'ex_date': f'{year + 1}0615', 'pay_date': f'{year + 1}0616',
    } for year in years]


class DividendHistoryEvidenceTest(unittest.TestCase):
    def test_five_full_years_qualify_and_same_year_counts_once(self):
        rows = dividend_rows() + [dict(dividend_rows([2025])[0], ann_date='20261001', cash_div_tax=0.1)]
        result = dividend_history_evidence(rows, AS_OF)
        self.assertTrue(result['qualified'])
        self.assertEqual(result['dividendYears'], REQUIRED_YEARS)
        self.assertEqual(result['dividendYearCount'], 5)
        self.assertEqual(result['cashDividendEventCount'], 6)
        self.assertEqual(result['label'], '连续分红5年（2021–2025）')

    def test_only_one_or_two_years_and_quarterly_surge_fail(self):
        self.assertFalse(dividend_history_evidence(dividend_rows([2024, 2025]), AS_OF)['qualified'])
        quarterly = [dict(dividend_rows([2025])[0], end_date=end, ann_date=ann)
                     for end, ann in [('20250331', '20250420'), ('20250630', '20250720'),
                                      ('20250930', '20251020'), ('20251231', '20260420')]]
        result = dividend_history_evidence(quarterly, AS_OF)
        self.assertFalse(result['qualified'])
        self.assertEqual(result['dividendYearCount'], 1)

    def test_gap_plan_and_future_rows_do_not_pass(self):
        self.assertEqual(dividend_history_evidence(dividend_rows([2021, 2022, 2024, 2025]), AS_OF)['missingYears'], [2023])
        self.assertEqual(dividend_history_evidence(dividend_rows(div_proc='预案'), AS_OF)['dividendYearCount'], 0)
        rows = dividend_rows()
        rows[-1] = dict(rows[-1], ann_date='20270101', imp_ann_date='20270110', ex_date='20270115')
        self.assertEqual(dividend_history_evidence(rows, AS_OF)['missingYears'], [2025])

    def test_zero_cash_and_missing_history_fail_closed(self):
        rows = dividend_rows()
        for row in rows:
            row['cash_div_tax'] = 0
            row['cash_div'] = None
        self.assertFalse(dividend_history_evidence(rows, AS_OF)['qualified'])
        self.assertFalse(dividend_history_evidence([], AS_OF)['qualified'])


class DividendBoardFilterTest(unittest.TestCase):
    def setUp(self):
        ud.API_DELAY = 0
        self.codes = list(dict(ud.OBSERVATION_INDICES))
        self.observation = {'items': [
            {'indexCode': code, 'dynamicWeeklyRsi6': 19.0 if i == 0 else 25.0,
             'dynamicWeeklyRsiDate': AS_OF, 'dynamicWeeklyFresh': True}
            for i, code in enumerate(self.codes)]}

    def test_short_and_unknown_history_are_excluded_before_ranking(self):
        first = self.codes[0]
        members = {first: ['000001.SZ', '000002.SZ', '000003.SZ', '000004.SZ', '000005.SZ']}
        names = {code: f'股票{i}' for i, code in enumerate(members[first], 1)}
        records = {code: {'tradeDate': AS_OF, 'dvTtm': dv}
                   for code, dv in zip(members[first], [12, 11, 10, 9, 8])}
        histories = {
            '000001.SZ': {'fetchedAt': AS_OF, 'rows': dividend_rows([2024, 2025])},
            '000002.SZ': {'fetchedAt': AS_OF, 'rows': dividend_rows()},
            '000003.SZ': {'fetchedAt': AS_OF, 'rows': dividend_rows()},
        }
        cache = {'updated': AS_OF, 'members': members, 'names': names,
                 'memberSnapshots': {first: '20261225'}, 'dividendHistories': histories}
        board = ud._index_dividend_boards(self.observation, cache, records, AS_OF)[0]
        self.assertEqual([x['code'] for x in board['items']], ['000002.SZ', '000003.SZ'])
        self.assertTrue(all(x['dividendYearCount'] == 5 for x in board['items']))
        self.assertEqual(board['coverage']['validDividendCount'], 5)
        self.assertEqual(board['coverage']['longTermDividendCount'], 2)
        self.assertEqual(board['coverage']['shortDividendHistoryCount'], 1)
        self.assertEqual(board['coverage']['missingDividendHistoryCount'], 2)

    def test_rsi_gate_still_independent_per_index(self):
        boards = ud._index_dividend_boards(self.observation, {}, {}, AS_OF)
        self.assertEqual([x['indexCode'] for x in boards if x['open']], [self.codes[0]])
        self.assertTrue(all(x['count'] == 0 for x in boards[1:]))


class DividendHistoryCacheTest(unittest.TestCase):
    class FakePro:
        def __init__(self, rows, fail=False):
            self.rows, self.fail, self.calls = rows, fail, []

        def dividend(self, **kwargs):
            self.calls.append(kwargs)
            if self.fail:
                raise RuntimeError('受控分红历史失败')
            return pd.DataFrame(self.rows)

    def test_cache_reuse_and_failure_preserves_old_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            old_path = ud.DIVIDEND_MEMBERS_PATH
            ud.DIVIDEND_MEMBERS_PATH = str(Path(tmp) / 'members.json')
            try:
                cache = {'members': {}, 'names': {}}
                pro = self.FakePro(dividend_rows())
                ud.ensure_dividend_histories(pro, AS_OF, cache, ['000001.SZ'])
                ud.ensure_dividend_histories(pro, AS_OF, cache, ['000001.SZ'])
                self.assertEqual(len(pro.calls), 1)
                self.assertEqual(len(cache['dividendHistories']['000001.SZ']['rows']), 5)

                cache['dividendHistories']['000001.SZ']['fetchedAt'] = '20261201'
                failing = self.FakePro([], fail=True)
                _, errors = ud.ensure_dividend_histories(failing, AS_OF, cache, ['000001.SZ'])
                self.assertIn('000001.SZ', errors)
                self.assertEqual(len(cache['dividendHistories']['000001.SZ']['rows']), 5)
            finally:
                ud.DIVIDEND_MEMBERS_PATH = old_path


class DividendProductionEntryTest(unittest.TestCase):
    def setUp(self):
        ud.API_DELAY = 0
        self.codes = list(dict(ud.OBSERVATION_INDICES))

    class FakePro:
        def __init__(self, codes):
            self.codes = codes
            self.dividend_calls = []

        def index_weight(self, index_code, **_kwargs):
            members = ['000001.SZ', '000002.SZ'] if index_code == self.codes[0] else ['000003.SZ']
            return pd.DataFrame([{'trade_date': '20261023', 'con_code': code} for code in members])

        def stock_basic(self, **_kwargs):
            return pd.DataFrame([{'ts_code': '000001.SZ', 'name': '长期分红'},
                                 {'ts_code': '000002.SZ', 'name': '突击分红'},
                                 {'ts_code': '000003.SZ', 'name': '未触发指数'}])

        def daily_basic(self, trade_date, **_kwargs):
            return pd.DataFrame([
                {'ts_code': '000001.SZ', 'trade_date': trade_date, 'dv_ttm': 8.0},
                {'ts_code': '000002.SZ', 'trade_date': trade_date, 'dv_ttm': 12.0},
                {'ts_code': '000003.SZ', 'trade_date': trade_date, 'dv_ttm': 20.0},
            ])

        def dividend(self, ts_code, **_kwargs):
            self.dividend_calls.append(ts_code)
            years = REQUIRED_YEARS if ts_code != '000002.SZ' else [2024, 2025]
            return pd.DataFrame(dividend_rows(years))

    def test_production_filters_surge_and_only_fetches_open_index_candidates(self):
        with tempfile.TemporaryDirectory() as tmp:
            old_path = ud.DIVIDEND_MEMBERS_PATH
            ud.DIVIDEND_MEMBERS_PATH = str(Path(tmp) / 'members.json')
            try:
                pro = self.FakePro(self.codes)
                data = {
                    'sectorFlows': {'trade_date': '2026-10-30'},
                    'broadObservation': {'items': [
                        {'indexCode': code, 'dynamicWeeklyRsi6': 19.0 if i == 0 else 25.0,
                         'dynamicWeeklyRsiDate': '20261030', 'dynamicWeeklyFresh': True}
                        for i, code in enumerate(self.codes)]},
                    'longWindow': {'window': 'closed'},
                }
                before = copy.deepcopy(data['longWindow'])
                ud.build_index_dividend_watch(pro, '20261030', data)
                block = data['dividendWatch']
                self.assertEqual(block['version'], 117)
                self.assertEqual([x['name'] for x in block['items']], ['长期分红'])
                self.assertEqual(pro.dividend_calls, ['000001.SZ', '000002.SZ'])
                self.assertNotIn('000003.SZ', pro.dividend_calls)
                self.assertEqual(data['longWindow'], before)
                self.assertEqual(block['indexBoards'][0]['coverage']['shortDividendHistoryCount'], 1)
            finally:
                ud.DIVIDEND_MEMBERS_PATH = old_path


if __name__ == '__main__':
    unittest.main()
