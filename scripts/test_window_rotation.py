#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import copy
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)

import update_data as ud
from chip_shadow import update_chip_shadow
from test_chip_shadow import AS_OF, make_stock


def quiet_extreme(*_args, **_kwargs):
    return {
        'active': False, 'pendingConfirmation': False, 'expired': False,
        'extremeEvidence': [], 'triggerIndices': [], 'triggerDetails': [],
        'startedDate': None, 'remainingDays': 0, 'reason': '测试：未触发极端临时窗',
    }


class LongWindowRegressionTests(unittest.TestCase):
    @staticmethod
    def valuation_item(code, name, pe, pb, fresh=True, sufficient=True, pe_ttm=None, pb_value=None):
        return {
            'indexCode': code, 'indexName': name, 'pePct10y': pe, 'pbPct10y': pb,
            'peTtm': pe_ttm, 'pb': pb_value,
            'fresh': fresh, 'sufficientHistory': sufficient, 'valuationDate': '20261229',
            'historyStart': '20161229', 'observations': 2428,
        }

    @staticmethod
    def acceptable_valuations():
        return [
            LongWindowRegressionTests.valuation_item(
                '000016.SH', '上证50', 90.8, 70.5, pe_ttm=12, pb_value=1.2),
            LongWindowRegressionTests.valuation_item(
                '000300.SH', '沪深300', 80.0, 75.0, pe_ttm=13, pb_value=1.4),
        ]

    def make_data(self, temp='🔴冷', state='无形态', valuations=None, low_price=(), year_low=()):
        codes = ('000016.SH', '000300.SH', '000905.SH')
        names = {'000016.SH': '上证50', '000300.SH': '沪深300', '000905.SH': '中证500'}
        return {
            'bondData': {
                'marginTrading': {'temp': temp, 'verdict': '不支持' if '冷' in temp else '支持'},
                'stats': {'1m_change': {'y10': -6.6}},
            },
            'broadTrend': {
                'trade_date': '2026-12-29',
                'items': [{
                    'indexCode': c, 'indexName': names[c],
                    'tier': '低位' if c in low_price else '半路',
                    'pricePct1y': 20.0 if c in year_low else 60.0,
                    'distHigh250': -25.0 if c in year_low else -5.0,
                    'positionLow': c in low_price or c in year_low,
                } for c in codes],
            },
            'broadVcp': {'items': [{'indexCode': code, 'state': state} for code in codes]},
            'broadOsc': {
                'trade_date': '2026-12-29', 'sellAlerts': [], 'buyWindows': [], 'reboundWatch': [],
                'items': [],
            },
            'broadObservation': {'items': valuations or []},
        }

    def build(self, data, extreme=quiet_extreme):
        with patch.object(ud, '_load_json_cache', return_value={}), \
                patch.object(ud, '_extreme_rebound_decision', side_effect=extreme), \
                patch.object(ud, 'apply_futures_spot_water', lambda _data: None):
            ud.build_long_window(data)
        return data['longWindow']

    def test_no_low_position_or_valuation_is_closed(self):
        result = self.build(self.make_data())
        self.assertEqual(result['window'], 'closed')
        self.assertEqual(result['standardWindow'], 'closed')
        self.assertFalse(result['nearPivot'])
        self.assertNotIn('sellingExhaustion', result)

    def test_cold_near_pattern_alone_is_closed_without_low_position_and_valuation(self):
        result = self.build(self.make_data(state='临近枢轴'))
        self.assertTrue(result['nearPivot'])
        self.assertEqual(result['window'], 'closed')

    def test_warm_water_requires_near_pivot_or_breakout(self):
        self.assertEqual(self.build(self.make_data(temp='🟢暖'))['window'], 'closed')
        self.assertEqual(self.build(self.make_data(temp='🟢暖', state='临近枢轴'))['window'], 'open')
        self.assertEqual(self.build(self.make_data(temp='🟢暖', state='突破确认'))['window'], 'open')

    def test_20261229_real_snapshot_opens_and_ignores_ten_year_percentiles(self):
        valuations = [
            self.valuation_item('000016.SH', '上证50', 90.8, 70.5, pe_ttm=11.9987, pb_value=1.2866),
            self.valuation_item('000300.SH', '沪深300', 58.4, 26.7, pe_ttm=13.168, pb_value=1.3564),
            self.valuation_item('000510.SH', '中证A500', 39.6, 22.7, pe_ttm=15.3982, pb_value=1.5082),
            self.valuation_item('000905.SH', '中证500', 46.5, 44.3, pe_ttm=25.2183, pb_value=1.8565),
            self.valuation_item('000688.SH', '科创50', 5.6, 80.6, pe_ttm=39.7694, pb_value=6.9167),
            self.valuation_item('399673.SZ', '创业板50', 0.1, 3.6, pe_ttm=19.4499, pb_value=3.5876),
        ]
        result = self.build(self.make_data(
            valuations=valuations, low_price=('000300.SH', '000905.SH')))
        self.assertEqual(result['window'], 'open')
        self.assertEqual(result['standardWindow'], 'open')
        self.assertEqual(result['standardOpenBasis'], 'low_position_valuation')
        self.assertEqual(result['pricePosition']['lowCount'], 2)
        self.assertEqual(result['pricePosition']['lowIndices'], ['沪深300', '中证500'])
        self.assertEqual(result['valuationGate']['acceptableCount'], 2)
        self.assertEqual(result['valuationGate']['acceptableIndices'], ['上证50', '沪深300'])
        self.assertNotIn('score', result['valuationGate'])
        self.assertNotIn('risk', result['valuationGate'])

    def test_valuation_alone_cannot_open(self):
        result = self.build(self.make_data(valuations=self.acceptable_valuations()))
        self.assertTrue(result['valuationGate']['support'])
        self.assertFalse(result['pricePosition']['support'])
        self.assertEqual(result['window'], 'closed')

    def test_low_position_alone_cannot_open(self):
        result = self.build(self.make_data(low_price=('000300.SH', '000905.SH')))
        self.assertTrue(result['pricePosition']['support'])
        self.assertFalse(result['valuationGate']['support'])
        self.assertEqual(result['window'], 'closed')

    def test_one_acceptable_valuation_is_not_enough(self):
        result = self.build(self.make_data(
            valuations=self.acceptable_valuations()[:1], low_price=('000300.SH', '000905.SH')))
        self.assertEqual(result['valuationGate']['acceptableCount'], 1)
        self.assertEqual(result['window'], 'closed')

    def test_one_year_low_position_counts_without_short_term_low_tier(self):
        result = self.build(self.make_data(
            valuations=self.acceptable_valuations(), year_low=('000300.SH', '000905.SH')))
        self.assertEqual(result['pricePosition']['lowCount'], 2)
        self.assertEqual(result['window'], 'open')

    def test_absolute_value_needs_fresh_positive_values_but_not_long_history(self):
        items = [
            self.valuation_item('000016.SH', '上证50', None, None, sufficient=False,
                                pe_ttm=12, pb_value=1.2),
            self.valuation_item('000300.SH', '沪深300', None, None, sufficient=False,
                                pe_ttm=13, pb_value=1.4),
            self.valuation_item('000510.SH', '中证A500', None, None, fresh=False,
                                pe_ttm=12, pb_value=1.2),
        ]
        gate = ud._broad_window_valuation(items)
        self.assertTrue(gate['support'])
        self.assertEqual(gate['acceptableCount'], 2)
        self.assertNotIn('score', gate)

    def test_bond_tightness_closes_low_valuation_window(self):
        data = self.make_data(valuations=self.acceptable_valuations(),
                              low_price=('000300.SH', '000905.SH'))
        data['bondData']['stats']['1m_change']['y10'] = 12
        self.assertEqual(self.build(data)['window'], 'closed')

    def test_boll_can_open_but_strong_sell_alert_has_priority(self):
        data = self.make_data()
        data['broadOsc']['buyWindows'] = ['沪深300']
        result = self.build(data)
        self.assertEqual(result['window'], 'open')
        self.assertEqual(result['standardOpenBasis'], 'boll_reversal')
        data = self.make_data(valuations=self.acceptable_valuations(),
                              low_price=('000300.SH', '000905.SH'))
        data['broadOsc']['sellAlerts'] = ['沪深300']
        self.assertEqual(self.build(data)['window'], 'closed')

    def test_extreme_rsi_window_still_overrides_closed_standard_window(self):
        def active_extreme(*_args, **_kwargs):
            return {**quiet_extreme(), 'active': True, 'reason': '测试：RSI6极端临时窗'}
        result = self.build(self.make_data(), extreme=active_extreme)
        self.assertEqual(result['standardWindow'], 'closed')
        self.assertEqual(result['window'], 'open')
        self.assertEqual(result['windowType'], 'extreme_rebound')
        self.assertTrue(result['temporary'])


class RotationPenaltyTests(unittest.TestCase):
    def test_threshold_overheat_deducts_eight_without_changing_classic_score(self):
        item = {'classicScore': 69}
        rotation = {'IT设备': {'overheat': True, 'hits10': 4, 'streak': 1, 'cum10': -0.47}}
        result = ud._rotation_admission_assessment(item, ['IT设备'], rotation)
        self.assertEqual(result['rotationPenalty'], 8)
        self.assertEqual(result['admissionScore'], 61)
        self.assertEqual(item['classicScore'], 69)
        self.assertEqual(result['rotationPenaltyEvidence']['dominantSector'], 'IT设备')

    def test_non_overheat_and_missing_classic_do_not_fabricate_score(self):
        normal = ud._rotation_admission_assessment(
            {'classicScore': 80}, ['银行'], {'银行': {'overheat': False, 'hits10': 2, 'streak': 1}})
        self.assertEqual(normal['rotationPenalty'], 0)
        self.assertEqual(normal['admissionScore'], 80)
        missing = ud._rotation_admission_assessment(
            {}, ['IT设备'], {'IT设备': {'overheat': True, 'hits10': 4, 'streak': 1}})
        self.assertEqual(missing['rotationPenalty'], 8)
        self.assertIsNone(missing['admissionScore'])

    def test_multiple_concepts_use_maximum_single_penalty_not_sum(self):
        rotation = {
            'IT设备': {'overheat': True, 'hits10': 4, 'streak': 1},
            '软件服务': {'overheat': True, 'hits10': 6, 'streak': 3},
        }
        result = ud._rotation_admission_assessment(
            {'classicScore': 90}, ['IT设备', '软件服务', 'IT设备'], rotation)
        # 软件服务：8 + (6-4)*3 + 6 = 20；不得再叠IT设备的8分。
        self.assertEqual(result['rotationPenalty'], 20)
        self.assertEqual(result['admissionScore'], 70)
        self.assertEqual(result['rotationPenaltyEvidence']['dominantSector'], '软件服务')
        self.assertEqual(len(result['rotationPenaltyEvidence']['sectors']), 2)

    def test_extreme_frequency_and_streak_are_capped_and_score_floors_at_zero(self):
        result = ud._rotation_admission_assessment(
            {'classicScore': 20}, ['通信设备'],
            {'通信设备': {'overheat': True, 'hits10': 10, 'streak': 8}})
        self.assertEqual(result['rotationPenalty'], 25)
        self.assertEqual(result['admissionScore'], 0)
        sector = result['rotationPenaltyEvidence']['sectors'][0]
        self.assertTrue(sector['capped'])
        self.assertGreater(sector['rawPenalty'], 25)

    def test_sort_uses_admission_score_and_falls_back_to_classic_for_old_snapshots(self):
        hot = {'track': 'reserve', 'pattern': 'VCP收缩型', 'classicScore': 90,
               'admissionScore': 65, 'mfDays': 6}
        cool = {'track': 'reserve', 'pattern': 'VCP收缩型', 'classicScore': 80,
                'admissionScore': 80, 'mfDays': 6}
        legacy = {'track': 'reserve', 'pattern': 'VCP收缩型', 'classicScore': 70, 'mfDays': 6}
        rows = [hot, legacy, cool]
        rows.sort(key=lambda row: ud._pattern_classic_sort_key(row, {'reserve': 2}))
        self.assertEqual(rows, [cool, legacy, hot])

    def test_chip_shadow_preserves_rotation_penalty_in_baseline_and_composite(self):
        rows = [
            {'code': 'HOT', 'name': '过热强集中', 'track': 'reserve', 'pattern': 'VCP收缩型',
             'sector': 'IT设备', 'classicScore': 90, 'admissionScore': 65, 'mfDays': 6},
            {'code': 'COOL', 'name': '非过热弱集中', 'track': 'reserve', 'pattern': 'VCP收缩型',
             'sector': '银行', 'classicScore': 75, 'admissionScore': 75, 'mfDays': 6},
        ]
        data = {
            'funnel': {'trade_date': AS_OF, 'steps': [{'key': 'vcp', 'rows': copy.deepcopy(rows)}]},
            'vcpStocks': {'patternCandidates': copy.deepcopy(rows), 'items': copy.deepcopy(rows),
                          'resonanceItems': [], 'observationItems': copy.deepcopy(rows)},
            'dataSources': {},
        }
        with tempfile.TemporaryDirectory() as tmp:
            cache, history = Path(tmp) / 'cache.json', Path(tmp) / 'history.json'
            cache.write_text(json.dumps({'stocks': {
                'HOT': make_stock(),
                'COOL': make_stock([65000, 70000, 75000, 80000, 85000, 90000, 95000, 100000]),
            }}), encoding='utf-8')
            update_chip_shadow(None, data, AS_OF, ud._pattern_classic_sort_key,
                               {'reserve': 2}, cache, history, allow_network=False)
        actual = data['funnel']['steps'][0]['rows']
        by_code = {row['code']: row for row in actual}
        # 原入选分75>65，所以COOL基线在前；筹码加15后HOT=80，影子排序反超且不丢25分惩罚。
        self.assertEqual(by_code['COOL']['chipBaselineRank'], 1)
        self.assertEqual(by_code['HOT']['chipBaselineRank'], 2)
        self.assertEqual([row['code'] for row in actual], ['HOT', 'COOL'])
        self.assertEqual(by_code['HOT']['chipShadow']['shadowComposite'], 80)
        self.assertEqual(by_code['HOT']['classicScore'], 90)
        self.assertEqual(by_code['HOT']['admissionScore'], 65)


if __name__ == '__main__':
    unittest.main(verbosity=2)
