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

    def make_data(self, temp='🔴冷', state='无形态', valuations=None,
                  low_price=(), low_volume=(), margin_down=False):
        codes = ('000016.SH', '000300.SH', '000905.SH')
        return {
            'bondData': {
                'marginTrading': {
                    'temp': temp, 'verdict': '不支持' if '冷' in temp else '支持',
                    'trend': '下降' if margin_down else '持平',
                    'streak': 5 if margin_down else 0, 'direction': -1 if margin_down else 0,
                    'suspect': False,
                },
                'stats': {'1m_change': {'y10': -6.6}},
            },
            'broadTrend': {
                'trade_date': '2026-12-29',
                'items': [{'indexCode': c, 'tier': '低位' if c in low_price else '半路'} for c in codes],
            },
            'broadVcp': {'items': [
                {'indexCode': code, 'state': state}
                for code in codes
            ]},
            'broadOsc': {
                'trade_date': '2026-12-29', 'sellAlerts': [],
                'buyWindows': [], 'reboundWatch': [],
                'items': [{'indexCode': c, 'lowVol': c in low_volume, 'volShrink': False} for c in codes],
            },
            'broadObservation': {'items': valuations or []},
        }

    def build(self, data, extreme=quiet_extreme):
        with patch.object(ud, '_load_json_cache', return_value={}), \
                patch.object(ud, '_extreme_rebound_decision', side_effect=extreme), \
                patch.object(ud, 'apply_futures_spot_water', lambda _data: None):
            ud.build_long_window(data)
        return data['longWindow']

    def test_20261229_cold_margin_no_pattern_and_no_valuation_stays_closed(self):
        result = self.build(self.make_data())
        self.assertEqual(result['window'], 'closed')
        self.assertEqual(result['standardWindow'], 'closed')
        self.assertFalse(result['nearPivot'])
        self.assertEqual(result['bondY10_1m'], -6.6)
        self.assertEqual(result['bondNote'], '')
        self.assertEqual(result['oscBuyWindows'], [])
        self.assertEqual(result['oscSellAlerts'], [])

    def test_cold_water_with_near_pattern_is_half_not_hard_closed(self):
        result = self.build(self.make_data(state='临近枢轴'))
        self.assertTrue(result['nearPivot'])
        self.assertEqual(result['window'], 'half')

    def test_warm_water_also_requires_near_pivot_or_breakout(self):
        self.assertEqual(self.build(self.make_data(temp='🟢暖'))['window'], 'half')
        self.assertEqual(self.build(self.make_data(temp='🟢暖', state='临近枢轴'))['window'], 'open')
        self.assertEqual(self.build(self.make_data(temp='🟢暖', state='突破确认'))['window'], 'open')

    def test_20261229_real_valuation_snapshot_supports_half_window(self):
        valuations = [
            self.valuation_item('000016.SH', '上证50', 90.8, 70.5, pe_ttm=11.9987, pb_value=1.2866),
            self.valuation_item('000300.SH', '沪深300', 58.4, 26.7, pe_ttm=13.168, pb_value=1.3564),
            self.valuation_item('000510.SH', '中证A500', 39.6, 22.7, pe_ttm=15.3982, pb_value=1.5082),
            self.valuation_item('000905.SH', '中证500', 46.5, 44.3, pe_ttm=25.2183, pb_value=1.8565),
            self.valuation_item('000688.SH', '科创50', 5.6, 80.6, pe_ttm=39.7694, pb_value=6.9167),
            self.valuation_item('399673.SZ', '创业板50', 0.1, 3.6, pe_ttm=19.4499, pb_value=3.5876),
        ]
        result = self.build(self.make_data(valuations=valuations))
        gate = result['valuationGate']
        self.assertEqual(result['window'], 'half')
        self.assertEqual(result['standardWindow'], 'half')
        self.assertTrue(gate['support'])
        self.assertTrue(gate['absoluteSupport'])
        self.assertTrue(gate['effectiveSupport'])
        self.assertEqual(gate['score'], 2)
        self.assertFalse(gate['risk'])
        self.assertEqual(gate['supportCount'], 2)
        self.assertEqual(gate['absoluteLowCount'], 2)
        self.assertEqual(gate['highCount'], 1)
        self.assertEqual(gate['supportIndices'], ['中证A500', '创业板50'])
        self.assertEqual(gate['absoluteLowIndices'], ['上证50', '沪深300'])
        self.assertFalse(result['sellingExhaustion']['active'])
        levels = {x['indexName']: x['windowValuationLevel'] for x in gate['items']}
        self.assertEqual(levels, {'上证50': '高估', '沪深300': '中性', '中证A500': '偏低',
                                  '中证500': '中性', '科创50': '分化', '创业板50': '低估'})

    def test_one_low_valuation_index_cannot_create_market_support(self):
        data = self.make_data(valuations=[self.valuation_item('399673.SZ', '创业板50', 0.1, 3.6)])
        result = self.build(data)
        self.assertFalse(result['valuationGate']['support'])
        self.assertEqual(result['valuationGate']['supportCount'], 1)
        self.assertEqual(result['window'], 'closed')

    def test_absolute_low_alone_can_support_half_but_not_open(self):
        valuations = [
            self.valuation_item('000016.SH', '上证50', 50, 50, pe_ttm=12, pb_value=1.2),
            self.valuation_item('000300.SH', '沪深300', 55, 45, pe_ttm=13, pb_value=1.4),
        ]
        result = self.build(self.make_data(valuations=valuations))
        gate = result['valuationGate']
        self.assertFalse(gate['support'])
        self.assertTrue(gate['absoluteSupport'])
        self.assertTrue(gate['effectiveSupport'])
        self.assertEqual(gate['score'], 1)
        self.assertEqual(result['window'], 'half')

    def test_valuation_plus_near_pattern_opens_cold_window(self):
        valuations = [
            self.valuation_item('000510.SH', '中证A500', 20, 20),
            self.valuation_item('399673.SZ', '创业板50', 10, 10),
        ]
        result = self.build(self.make_data(state='临近枢轴', valuations=valuations))
        self.assertEqual(result['window'], 'open')
        self.assertEqual(result['standardOpenBasis'], 'valuation_pattern')

    def test_valuation_plus_selling_exhaustion_opens_bottom_repair_window(self):
        valuations = [
            self.valuation_item('000510.SH', '中证A500', 20, 20),
            self.valuation_item('399673.SZ', '创业板50', 10, 10),
        ]
        data = self.make_data(valuations=valuations,
                              low_price=('000300.SH', '000905.SH'),
                              low_volume=('000300.SH', '000905.SH'), margin_down=True)
        result = self.build(data)
        self.assertTrue(result['sellingExhaustion']['active'])
        self.assertEqual(result['window'], 'open')
        self.assertEqual(result['standardOpenBasis'], 'valuation_selling_exhaustion')
        self.assertIn('不等于反转已确认', result['valuationGate']['effect'])

    def test_selling_exhaustion_without_valuation_is_only_half(self):
        data = self.make_data(low_price=('000300.SH', '000905.SH'),
                              low_volume=('000300.SH', '000905.SH'), margin_down=True)
        result = self.build(data)
        self.assertTrue(result['sellingExhaustion']['active'])
        self.assertEqual(result['window'], 'half')
        self.assertIn('缺少有效估值支撑', result['valuationGate']['effect'])

    def test_exhaustion_requires_two_indices_and_aligned_dates(self):
        data = self.make_data(low_price=('000300.SH', '000905.SH'),
                              low_volume=('000300.SH',), margin_down=True)
        self.assertFalse(self.build(data)['sellingExhaustion']['active'])
        data = self.make_data(low_price=('000300.SH', '000905.SH'),
                              low_volume=('000300.SH', '000905.SH'), margin_down=True)
        data['broadTrend']['trade_date'] = '2026-12-28'
        result = self.build(data)
        self.assertFalse(result['sellingExhaustion']['aligned'])
        self.assertFalse(result['sellingExhaustion']['active'])

    def test_absolute_low_needs_fresh_positive_values_but_not_long_history(self):
        items = [
            self.valuation_item('000016.SH', '上证50', None, None, sufficient=False,
                                pe_ttm=12, pb_value=1.2),
            self.valuation_item('000300.SH', '沪深300', None, None, sufficient=False,
                                pe_ttm=13, pb_value=1.4),
            self.valuation_item('000510.SH', '中证A500', None, None, fresh=False,
                                pe_ttm=12, pb_value=1.2),
        ]
        gate = ud._broad_window_valuation(items)
        self.assertTrue(gate['absoluteSupport'])
        self.assertEqual(gate['absoluteLowCount'], 2)
        self.assertFalse(gate['support'])
        self.assertEqual([x['windowValuationLevel'] for x in gate['items']], ['未知', '未知', '未知'])

    def test_two_high_indices_cap_warm_and_boll_upgrade_and_close_cold(self):
        highs = [
            self.valuation_item('000016.SH', '上证50', 90.8, 70.5),
            self.valuation_item('000300.SH', '沪深300', 80.0, 75.0),
        ]
        warm = self.make_data(temp='🟢暖', state='临近枢轴', valuations=highs)
        warm['broadOsc']['buyWindows'] = ['沪深300']
        result = self.build(warm)
        self.assertTrue(result['valuationGate']['risk'])
        self.assertEqual(result['standardWindow'], 'half')
        self.assertIn('含完整抄底升档', result['valuationGate']['effect'])
        cold = self.build(self.make_data(state='临近枢轴', valuations=highs))
        self.assertEqual(cold['window'], 'closed')

    def test_divergence_missing_stale_and_short_history_are_not_scored(self):
        items = [
            self.valuation_item('000688.SH', '科创50', 5.6, 80.6),
            self.valuation_item('000300.SH', '沪深300', None, 20.0),
            self.valuation_item('000016.SH', '上证50', 10.0, 10.0, fresh=False),
            self.valuation_item('000510.SH', '中证A500', 10.0, 10.0, sufficient=False),
        ]
        gate = ud._broad_window_valuation(items)
        self.assertEqual([x['windowValuationLevel'] for x in gate['items']],
                         ['分化', '未知', '未知', '未知'])
        self.assertFalse(gate['support'])
        self.assertFalse(gate['absoluteSupport'])
        self.assertFalse(gate['risk'])
        self.assertEqual(gate['supportCount'], 0)
        self.assertEqual(gate['highCount'], 0)

    def test_extreme_rsi_window_still_overrides_universal_high_valuation(self):
        def active_extreme(*_args, **_kwargs):
            return {**quiet_extreme(), 'active': True, 'reason': '测试：RSI6极端临时窗'}
        highs = [
            self.valuation_item('000016.SH', '上证50', 90.8, 70.5),
            self.valuation_item('000300.SH', '沪深300', 80.0, 75.0),
        ]
        result = self.build(self.make_data(valuations=highs), extreme=active_extreme)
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
