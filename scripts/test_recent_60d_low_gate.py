#!/usr/bin/env python3
import copy
import json
import os
import sys
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_DIR = os.path.dirname(SCRIPT_DIR)
sys.path.insert(0, SCRIPT_DIR)

import update_data as ud


def make_bars(count=90):
    start = datetime(2026, 1, 1)
    return [((start + timedelta(days=i)).strftime('%Y%m%d'), 11.0, 10.0, 10.5, 100.0)
            for i in range(count)]


def make_stock_rows(count=70, newest_low=False):
    bars = make_bars(count)
    if newest_low:
        bars[-1] = (bars[-1][0], 11.0, 9.5, 10.5, 100.0)
    return [(b[0], b[3], b[1], b[2], b[4]) for b in bars]


class Recent60dLowGateTest(unittest.TestCase):
    def test_break_ten_days_ago_is_excluded_by_one_month_window(self):
        bars = make_bars()
        # 10个交易日前：超出旧5日窗口，但仍在用户要求的近一个月内。
        bars[-10] = (bars[-10][0], 11.0, 9.99, 10.5, 100.0)
        gate = ud._recent_60d_low_gate(bars)
        self.assertEqual(gate['recentDays'], 20)
        self.assertEqual(gate['status'], 'ok')
        self.assertIs(gate['recentNewLow'], True)
        self.assertIs(gate['eligible'], False)
        self.assertEqual(gate['eventCount'], 1)
        self.assertEqual(gate['latestLow'], 9.99)
        self.assertEqual(gate['latestPrevious60dLow'], 10.0)

    def test_break_outside_recent_twenty_days_does_not_block(self):
        bars = make_bars(100)
        # 第70根距离末端30根，已在近20日之外；后续低点基准包含它，不会反复触发。
        bars[70] = (bars[70][0], 11.0, 9.9, 10.5, 100.0)
        gate = ud._recent_60d_low_gate(bars)
        self.assertEqual(gate['status'], 'ok')
        self.assertIs(gate['recentNewLow'], False)
        self.assertIs(gate['eligible'], True)
        self.assertEqual(gate['eventCount'], 0)

    def test_equal_to_previous_low_is_not_a_new_low(self):
        gate = ud._recent_60d_low_gate(make_bars())
        self.assertIs(gate['recentNewLow'], False)
        self.assertIs(gate['eligible'], True)

    def test_insufficient_history_is_pending_but_known_break_still_blocks(self):
        pending = ud._recent_60d_low_gate(make_bars(64))
        self.assertEqual(pending['status'], 'insufficient')
        self.assertIsNone(pending['recentNewLow'])
        self.assertIsNone(pending['eligible'])
        known_break = ud._recent_60d_low_gate_from_stock_rows(make_stock_rows(64, newest_low=True))
        self.assertEqual(known_break['status'], 'insufficient')
        self.assertIs(known_break['recentNewLow'], True)
        self.assertIs(known_break['eligible'], False)

    def test_funnel_final_guard_covers_all_groups_and_bottom_watch(self):
        with open(os.path.join(PROJECT_DIR, 'src', 'data', 'fund_data.json'), encoding='utf-8') as f:
            original = json.load(f)

        baseline_data = copy.deepcopy(original)
        ud.build_funnel(baseline_data)
        baseline_steps = baseline_data['funnel']['steps']
        core_rows = next(s for s in baseline_steps if s['key'] == 'sector')['rows']
        self.assertTrue(core_rows, '回放数据至少需要一个核心板块以验证共振组')
        core_sector = core_rows[0]['sector']

        codes = ['TEST_RESON.SH', 'TEST_CHERRY.SH', 'TEST_RESERVE.SH',
                 'TEST_BOTTOM.SH', 'TEST_BOTTOM_SHAPE.SH']

        def candidate(code, name, sector, entry):
            item = {
                'code': code, 'name': name, 'sector': sector, 'star': False, 'inPool': True,
                'pattern': 'VCP收缩型', 'vcpEntryId': entry, 'dailyTrendPass': entry != 'bottom_reversal',
                'buyPoint': {'pivot': 11.0, 'distanceToPivotPct': 0.0},
                'defects': [], 'close': 10.5,
            }
            if entry == 'fixed_base':
                item['fixedBase'] = {'formed': True}
            if entry == 'bottom_reversal':
                item['bottomReversal'] = {'formed': True}
                item['patternEvidence'] = {'intervalNetInflow': 1.0, 'moneyflowCoveragePct': 100}
            return item

        candidates = [
            candidate(codes[0], '共振测试', core_sector, 'strict'),
            candidate(codes[1], '精选测试', '非核心测试板块', 'strict'),
            candidate(codes[2], '储备测试', '非核心测试板块', 'fixed_base'),
            candidate(codes[3], '底部反转测试', '非核心测试板块', 'bottom_reversal'),
        ]
        bottom_watch = [{
            'code': codes[4], 'name': '底部观察测试', 'sector': '非核心测试板块',
            'eligible': True, 'qualificationStatus': 'eligible', 'qualificationLabel': '资格合格',
            'formalAdmission': True, 'patternReasons': [], 'patternEvidence': {},
        }]
        mf_cache = {f'202612{i:02d}': {code: 1.0 for code in codes} for i in range(1, 11)}
        original_load = ud._load_json_cache

        def run_with_rows(newest_low):
            stock_daily = {code: make_stock_rows(newest_low=newest_low) for code in codes}

            def fake_load(path, default):
                normalized = str(path).replace('\\', '/')
                if normalized.endswith('/cache/vcp_cache.json'):
                    return {'stock_daily': stock_daily}
                if path == ud.MINE_MF_CACHE_PATH:
                    return mf_cache
                return original_load(path, default)

            data = copy.deepcopy(original)
            data['vcpStocks']['items'] = copy.deepcopy(candidates)
            data['vcpStocks']['patternCandidates'] = copy.deepcopy(candidates)
            data['vcpStocks']['bottomShapeWatch'] = copy.deepcopy(bottom_watch)
            data['vcpStocks']['droppedByRecent60dLow'] = []
            data['vcpStocks']['droppedByRecent60dLowCount'] = 0
            with patch.object(ud, '_load_json_cache', side_effect=fake_load):
                ud.build_funnel(data)
            return data

        admitted = run_with_rows(newest_low=False)
        admitted_step = next(s for s in admitted['funnel']['steps'] if s['key'] == 'vcp')
        tracks = {r['code']: r['track'] for r in admitted_step['rows']}
        self.assertEqual(tracks[codes[0]], 'reson')
        self.assertEqual(tracks[codes[1]], 'cherry')
        self.assertEqual(tracks[codes[2]], 'reserve')
        self.assertEqual(tracks[codes[3]], 'reserve')
        self.assertEqual([r['code'] for r in admitted_step['bottomShapeRows']], [codes[4]])

        blocked = run_with_rows(newest_low=True)
        blocked_step = next(s for s in blocked['funnel']['steps'] if s['key'] == 'vcp')
        self.assertFalse({r['code'] for r in blocked_step['rows']} & set(codes))
        self.assertEqual(blocked_step['bottomShapeRows'], [])
        dropped = {r['code'] for r in blocked['vcpStocks']['droppedByRecent60dLow']}
        self.assertEqual(dropped, set(codes))
        self.assertTrue(blocked['vcpStocks']['displayPolicy']['recent60dLowExcludedFromAllAdmissionGroups'])
        # 新形态门不得移除固定个股，也不得改独立高股息防御榜。
        self.assertEqual(blocked['stocks'], original['stocks'])
        self.assertEqual(blocked.get('dividendWatch'), original.get('dividendWatch'))


if __name__ == '__main__':
    unittest.main()
