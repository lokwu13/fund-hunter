#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""浙江鼎力底部结构、资金证据、突破生命周期与日更保护回归。"""
import copy
import json
import re
import unittest
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
PROJECT_DIR = SCRIPT_DIR.parent
import sys
sys.path.insert(0, str(SCRIPT_DIR))

import update_data as ud
import pattern_history as ph
import daily_guard


FIXTURE_PATH = SCRIPT_DIR / 'fixtures' / 'bottom_603338_20261204.json'


def load_fixture():
    return json.loads(FIXTURE_PATH.read_text(encoding='utf-8'))


def fixture_parts(fixture):
    rows = [r for r in fixture['stockRows'] if r[0] <= fixture['asOf']]
    bars = [(r[0], r[2], r[3], r[1], r[4]) for r in rows]
    structure = ud._bottom_weekly_price_pattern(bars)
    bottom = ud._apply_bottom_eligibility(
        structure, bars, fixture['moneyflow'], fixture['valuation'])
    return bars, structure, bottom


def synthetic_bars(count=30):
    bars = []
    for i in range(count):
        volume = 100 if i < 10 else (300 if 10 <= i < 20 else 50)
        bars.append((f'202611{i + 1:02d}', 10.5, 9.5, 10.0, volume))
    return bars


def synthetic_candidate():
    return {
        'type': '底部整理', 'days': 30, 'weeks': 12,
        'amplitude': 20.0, 'drift': 0.0, 'trendSlopePct': 0.0,
        'weeklyStructure': 'weekly_flat', 'weeklyStructureLabel': '周线长期走平',
        'bottomStart': '20261101', 'bottomEnd': '20261130',
        'pivot': 11.0, 'distPct': 1.0, 'invalidation': 9.0,
    }


def synthetic_valuation():
    rows = {}
    for i in range(24):
        year = 2024 + i // 12
        month = i % 12 + 1
        rows[f'{year}{month:02d}28'] = {'peTtm': float(24 - i), 'pb': float(24 - i)}
    return rows


class BottomSetupQualityTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixture = load_fixture()
        cls.bars, cls.structure, cls.bottom = fixture_parts(cls.fixture)

    def test_zhejiang_dingli_structure_is_pit_and_matches_reference(self):
        expected = self.fixture['expected']
        self.assertEqual(self.structure['bottomStart'], '20260720')
        self.assertEqual(self.structure['bottomEnd'], '20261204')
        self.assertEqual(self.structure['weeks'], 20)
        self.assertEqual(self.structure['days'], 92)
        self.assertEqual(self.structure['pivot'], 62.30)
        self.assertEqual(self.structure['weeklyStructure'], 'weekly_flat')
        self.assertEqual(self.bottom['bottomEnd'], self.fixture['asOf'])
        self.assertTrue(self.bottom['setupQuality']['futureDataUsed'] is False)

    def test_partial_moneyflow_is_not_zero_or_formal_admission(self):
        bottom = self.bottom
        self.assertEqual(bottom['moneyflowDays'], 92)
        self.assertEqual(bottom['moneyflowCoveredDays'], 84)
        self.assertLess(bottom['moneyflowCoveragePct'], 100)
        self.assertIsNotNone(bottom['intervalNetInflow'])
        self.assertFalse(bottom['moneyflowPass'])
        self.assertFalse(bottom['formalAdmission'])
        self.assertFalse(bottom['moneyflowRecent20Complete'])
        self.assertEqual(bottom['moneyflowRecent20CoveredDays'], 12)
        self.assertFalse(bottom['moneyflowRecent20Pass'])
        note = bottom['setupQuality']['classicNote']
        self.assertIn('已覆盖84/92日', note)
        self.assertIn('近20日覆盖12/20日', note)

    def test_first_breakout_is_december_8_and_expires_december_22(self):
        structure = copy.deepcopy(self.structure)
        anchor_high = next(b[1] for b in self.bars if b[0] == structure['bottomStart'])
        gestation = ud._vcp_gestation_new_high_gate(
            self.bars, structure['bottomStart'], structure['pivot'], structure['bottomEnd'], anchor_high)
        history_input = dict(self.bottom)
        history_input['historyGestation'] = gestation
        candidate = ph.candidate_from_formal('底部整理', history_input)
        self.assertIsNotNone(candidate)
        history = ph.empty_history()
        self.assertTrue(ph.register_gestation(
            history, self.fixture['code'], self.fixture['name'], candidate,
            self.fixture['asOf'], origin_formal=False))

        through_1207 = [b for b in self.fixture['postBars'] if b[0] <= '20261207']
        self.assertIsNone(ph.advance_stock(
            history, self.fixture['code'], self.fixture['name'], self.bars + through_1207))
        self.assertEqual(history['stocks'][self.fixture['code']]['episodes'], [])

        through_1208 = [b for b in self.fixture['postBars'] if b[0] <= '20261208']
        active = ph.advance_stock(
            history, self.fixture['code'], self.fixture['name'], self.bars + through_1208)
        self.assertIsNotNone(active)
        self.assertEqual(active['breakoutDate'], '20261208')
        self.assertEqual(active['breakoutClose'], 62.93)
        self.assertEqual(active['breakoutHigh'], 63.18)
        self.assertLess(62.50, active['referenceHigh'])
        self.assertLess(62.25, active['pivot'])

        active_at_end = ph.advance_stock(
            history, self.fixture['code'], self.fixture['name'],
            self.bars + self.fixture['postBars'])
        self.assertIsNone(active_at_end)
        lifecycle = ph.trading_day_lifecycle(
            [b[0] for b in self.bars + self.fixture['postBars']], '20261208')
        self.assertEqual(lifecycle['exitDate'], '20261222')
        self.assertTrue(lifecycle['expired'])

    def test_persistent_inflow_ranks_above_one_day_spike_without_changing_gate(self):
        bars = synthetic_bars()
        dates = [b[0] for b in bars]
        sustained = {d: (1.0 if i < 18 else 0.0) for i, d in enumerate(dates)}
        spike = {d: (18.0 if i == 0 else 0.0) for i, d in enumerate(dates)}
        sustained_bottom = ud._apply_bottom_eligibility(
            synthetic_candidate(), bars, sustained, synthetic_valuation())
        spike_bottom = ud._apply_bottom_eligibility(
            synthetic_candidate(), bars, spike, synthetic_valuation())
        self.assertEqual(sustained_bottom['intervalNetInflow'], 18.0)
        self.assertEqual(spike_bottom['intervalNetInflow'], 18.0)
        self.assertTrue(sustained_bottom['formalAdmission'])
        self.assertTrue(spike_bottom['formalAdmission'])
        self.assertGreater(sustained_bottom['setupQuality']['classicScore'],
                           spike_bottom['setupQuality']['classicScore'])
        self.assertEqual(sustained_bottom['moneyflowPositiveDays'], 18)
        self.assertEqual(spike_bottom['moneyflowPositiveDays'], 1)

    def test_overall_volume_contraction_allows_non_monotonic_middle(self):
        evidence = ud._bottom_volume_evidence(synthetic_candidate(), synthetic_bars())
        self.assertEqual(evidence['volumeEvidenceStatus'], 'ok')
        self.assertEqual(evidence['volumeFirstDays'], 10)
        self.assertEqual(evidence['volumeLastDays'], 10)
        self.assertEqual(evidence['volumeLastToFirst'], 0.5)
        self.assertTrue(evidence['volumeContracted'])
        self.assertIn('不是新增入选硬门', evidence['volumeEvidenceNote'])

    def test_daily_guard_ignores_newer_auction_date_and_rejects_malformed(self):
        stale_main = {
            'updateTime': '2026-12-23 收盘 (Tushare自动)',
            'auctionWatch': {'tradeDate': '2026-12-24'},
        }
        self.assertFalse(daily_guard.is_main_data_current(stale_main, '2026-12-24'))
        self.assertTrue(daily_guard.is_main_data_current(stale_main, '2026-12-23'))
        self.assertFalse(daily_guard.is_main_data_current(
            {'updateTime': '2026-12-24T99:99'}, '2026-12-24'))
        self.assertFalse(daily_guard.is_main_data_current({}, '2026-12-24'))
        self.assertFalse(daily_guard.is_main_data_current(
            {'updateTime': '前缀2026-12-24'}, '2026-12-24'))

    def test_fetch_loop_synchronizes_new_subcaches_into_main_cache(self):
        source = (SCRIPT_DIR / 'update_data.py').read_text(encoding='utf-8')
        money_pattern = re.compile(
            r"pattern_mf_cache\s*=\s*_update_pattern_moneyflow_cache\([^\n]+\)\s*"
            r"(?:#[^\n]*\s*)*c\['patternMoneyflow'\]\s*=\s*pattern_mf_cache")
        valuation_pattern = re.compile(
            r"pattern_val_cache\s*=\s*_update_stock_valuation_cache\([^\n]+\)\s*"
            r"(?:#[^\n]*\s*)*c\['stockValuationHistory'\]\s*=\s*pattern_val_cache")
        self.assertIsNotNone(money_pattern.search(source), '资金子缓存必须同步回主c，防止最终save_cache(c)回退')
        self.assertIsNotNone(valuation_pattern.search(source), '估值子缓存必须同步回主c，防止最终save_cache(c)回退')


if __name__ == '__main__':
    unittest.main()
