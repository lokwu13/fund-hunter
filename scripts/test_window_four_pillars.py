#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import os
import sys
import unittest
from datetime import datetime, timedelta

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)

from window_four_pillars import (
    WINDOW_ETF_MAP, build_market_evidence, etf_change, margin_ice,
    percentile_latest, turnover_ice,
)


def trading_dates(count, end='20261230'):
    current = datetime.strptime(end, '%Y%m%d')
    dates = []
    while len(dates) < count:
        if current.weekday() < 5:
            dates.append(current.strftime('%Y%m%d'))
        current -= timedelta(days=1)
    return list(reversed(dates))


def index_rows(count=300, amounts=True):
    rows = []
    for i, date in enumerate(trading_dates(count)):
        close = 5000.0 - i
        row = [date, close, close + 20, close - 20, 10000 + i]
        if amounts:
            row.append(1000.0 + (i % 7))
        rows.append(row)
    return rows


def margin_rows(dates):
    return [{'date': date, 'fin': 22000.0 - i * 3, 'total': 22200.0 - i * 3}
            for i, date in enumerate(dates)]


class FourPillarPureCalculationTests(unittest.TestCase):
    def test_etf_five_and_twenty_day_changes_use_matching_index_dates(self):
        dates = trading_dates(30)
        code = '510300.SH'
        watch = {code: {date: [100.0 + i, 0] for i, date in enumerate(dates)}}
        five = etf_change(dates, watch, [code], 5)
        twenty = etf_change(dates, watch, [code], 20)
        self.assertAlmostEqual(five['changePct'], (129 / 124 - 1) * 100)
        self.assertAlmostEqual(twenty['changePct'], (129 / 109 - 1) * 100)
        self.assertEqual(five['validCount'], 1)
        self.assertEqual(twenty['date'], dates[-1])

    def test_new_etf_does_not_backfill_before_its_first_real_observation(self):
        dates = trading_dates(30)
        code = '159352.SZ'
        watch = {code: {date: [100.0 + i, 0] for i, date in enumerate(dates[-10:])}}
        five = etf_change(dates, watch, [code], 5)
        twenty = etf_change(dates, watch, [code], 20)
        self.assertIsNotNone(five['changePct'])
        self.assertEqual(five['validCount'], 1)
        self.assertIsNone(twenty['changePct'])
        self.assertEqual(twenty['validCount'], 0)

    def test_margin_uses_t_plus_one_and_requires_120_valid_changes(self):
        short_dates = trading_dates(139)
        short = margin_ice(short_dates, margin_rows(short_dates), short_dates[-1])
        self.assertIsNone(short['finIcePct'])
        dates = trading_dates(150)
        result = margin_ice(dates, margin_rows(dates), dates[-1])
        self.assertIsNotNone(result['finIcePct'])
        self.assertEqual(result['date'], dates[-2])
        self.assertLess(result['date'], dates[-1])
        self.assertTrue(result['fresh'])

    def test_turnover_requires_120_valid_ratios_not_merely_120_rows(self):
        short_rows = index_rows(238)
        short = turnover_ice(short_rows, short_rows[-1][0])
        self.assertIsNone(short['turnoverIcePct'])
        rows = index_rows(239)
        result = turnover_ice(rows, rows[-1][0])
        self.assertIsNotNone(result['turnoverIcePct'])
        self.assertEqual(result['date'], rows[-1][0])

    def test_old_five_column_index_cache_does_not_fabricate_turnover(self):
        rows = index_rows(300, amounts=False)
        result = turnover_ice(rows, rows[-1][0])
        self.assertIsNone(result['turnoverIcePct'])
        self.assertIsNone(result['turnoverRatio'])

    def test_stale_index_or_shares_do_not_receive_corresponding_scores(self):
        rows = index_rows(300)
        dates = [row[0] for row in rows]
        reference = dates[-1]
        code = '000300.SH'
        etfs = WINDOW_ETF_MAP[code]
        stale_watch = {etf: {date: [100.0 + i, 0] for i, date in enumerate(dates[:-30])}
                       for etf in etfs}
        observations = [{'indexCode': code, 'dynamicWeeklyRsi6': 18.0, 'dynamicWeeklyFresh': True}]
        stale_shares = build_market_evidence(
            observations, {code: rows}, stale_watch, margin_rows(dates), reference)[code]
        self.assertEqual(stale_shares['smartComponent'], 0)
        self.assertIsNone(stale_shares['etf5Pct'])
        self.assertIsNone(stale_shares['etf20Pct'])
        stale_index = build_market_evidence(
            observations, {code: rows}, stale_watch, margin_rows(dates), '20270130')[code]
        self.assertFalse(stale_index['indexFresh'])
        self.assertEqual(stale_index['smartComponent'], 0)
        self.assertIsNone(stale_index['finIcePct'])
        self.assertIsNone(stale_index['turnoverIcePct'])

    def test_real_history_produces_contrarian_etf_inflow_and_ready_factors(self):
        rows = index_rows(300)
        dates = [row[0] for row in rows]
        code = '000300.SH'
        watch = {etf: {date: [100.0 + i, 0] for i, date in enumerate(dates)}
                 for etf in WINDOW_ETF_MAP[code]}
        observations = [{'indexCode': code, 'dynamicWeeklyRsi6': 18.0, 'dynamicWeeklyFresh': True}]
        result = build_market_evidence(
            observations, {code: rows}, watch, margin_rows(dates), dates[-1])[code]
        self.assertEqual(result['smartComponent'], 20)
        self.assertTrue(result['leftInflow'])
        self.assertIsNotNone(result['finIcePct'])
        self.assertIsNotNone(result['turnoverIcePct'])
        self.assertTrue(result['factorReady'])
        self.assertGreaterEqual(result['iceComponent'], 5)
        self.assertEqual(result['weeklyRsi6'], 18.0)

    def test_percentile_ignores_missing_values_but_enforces_minimum(self):
        self.assertIsNone(percentile_latest([None] * 119 + [1.0], minimum=120))
        values = [None] * 20 + list(range(120))
        self.assertEqual(percentile_latest(values, minimum=120), 100.0)


if __name__ == '__main__':
    unittest.main(verbosity=2)
