#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import copy
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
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
    def valuation_item(code, name, base=50.0, z=0.0, eligible=True, years=5.0):
        return {
            'indexCode': code, 'indexName': name, 'peTtm': 12.0, 'pb': 1.2,
            'fresh': True, 'valuationDate': '20261229',
            'windowEligible': eligible, 'valuationBaseScore': base if eligible else None,
            'valuationZ5y': z if eligible else None, 'peZ5y': z if eligible else None,
            'pbZ5y': z if eligible else None, 'windowYears': years,
            'windowStart': '20211229' if years >= 4 else '20240923',
            'windowObservations': 1212 if years >= 4 else 550,
            'windowReason': ('估值中枢样本有效' if eligible else f'可得历史仅{years:.1f}年，不足4年，暂不开窗'),
        }

    def make_data(self, overrides=None, bond_change=0.0, dr007=1.40, us_change=0.0):
        values = [self.valuation_item(code, name) for code, name in ud.OBSERVATION_INDICES]
        for item in values:
            if overrides and item['indexCode'] in overrides:
                values[values.index(item)] = self.valuation_item(
                    item['indexCode'], item['indexName'], **overrides[item['indexCode']])
        # 中性样本：中债水位0、DR政策利差0、OMO空、美债趋势0、美中利差0。
        us_latest = 3.40
        return {
            'funnel': {'trade_date': '2026-12-29'},
            'bondData': {
                'marginTrading': {'temp': '🔴冷', 'verdict': '不支持'},
                'stats': {'latest': {'date': '2026-12-29', 'y10': 2.80}, '1m_change': {'y10': bond_change}},
                'liquidityTools': {
                    'updateTime': '2026-12-29', 'dr007': dr007, 'policyRate': 1.40,
                    'dr007Date': '2026-12-29', 'policyRateDate': '2026-12-29',
                    'policyRateValid': True, 'omoWeekly': [],
                },
                'us': {
                    'latest': {'date': '2026-12-29', 'y10': us_latest},
                    'history': [
                        {'date': '2026-11-28', 'y10': us_latest - us_change / 100},
                        {'date': '2026-12-29', 'y10': us_latest},
                    ],
                },
            },
            'broadObservation': {'tradeDate': '20261229', 'items': values},
            'broadOsc': {
                'trade_date': '2026-12-29', 'sellAlerts': [], 'buyWindows': [], 'reboundWatch': [],
                'items': [],
            },
        }

    @staticmethod
    def add_reference(data, code, name, rsi6=18.0, dist_lower=-2.0, weekly_ma_bull=True):
        data.setdefault('broadWeeklyReference', {'items': []})['items'].append({
            'indexCode': code, 'indexName': name, 'available': True,
            'weeklyRsi6': rsi6, 'rsi6Oversold': rsi6 <= 20,
            'weeklyDistLower': dist_lower, 'weeklyMaBull': weekly_ma_bull,
            'ma20': 110.0, 'ma50': 105.0, 'ma150': 100.0, 'ma200': 95.0,
            'summary': f'周RSI6 {rsi6} · 周BOLL99距下轨{dist_lower:+.1f}% · 仅参考，不决定开窗',
        })

    @staticmethod
    def market_evidence(_data):
        return {code: {
            'smartComponent': 20, 'iceComponent': 5, 'etf5Pct': 2.0, 'etf20Pct': 4.0,
            'etfDate': '20261229', 'etfValidCount': len(ud.WINDOW_ETF_MAP[code]),
            'etfTotalCount': len(ud.WINDOW_ETF_MAP[code]), 'price20Down': True, 'leftInflow': True,
            'finIcePct': 10.0, 'finChange20Pct': -2.0, 'finDate': '20261228', 'finFresh': True,
            'turnoverIcePct': 50.0, 'turnoverRatio': 1.0, 'turnoverDate': '20261229',
            'weeklyRsi6': 25.0, 'factorReady': True,
        } for code, _name in ud.OBSERVATION_INDICES}

    def build(self, data, extreme=quiet_extreme, evidence_overrides=None):
        evidence = self.market_evidence(data)
        for code, values in (evidence_overrides or {}).items():
            evidence[code].update(values)
        with patch.object(ud, '_load_json_cache', return_value={}), \
                patch.object(ud, '_window_market_evidence', return_value=evidence), \
                patch.object(ud, '_build_broad_weekly_reference',
                             side_effect=lambda d: d.get('broadWeeklyReference') or {'items': []}), \
                patch.object(ud, '_extreme_rebound_decision', side_effect=extreme), \
                patch.object(ud, 'apply_futures_spot_water', lambda _data: None):
            ud.build_long_window(data)
        return data['longWindow']

    def test_oversold_reference_does_not_open_or_change_legacy_score(self):
        data = self.make_data({'000300.SH': {'base': 46.0, 'z': 0.17}},
                              bond_change=12, dr007=1.50, us_change=12)
        self.add_reference(data, '000300.SH', '沪深300')
        result = self.build(data)
        row = next(x for x in result['indexWindows']['items'] if x['indexCode'] == '000300.SH')
        self.assertEqual(row['decision'], 'closed')
        self.assertIsNone(row['openBasis'])
        self.assertIsNone(row['windowType'])
        self.assertEqual(row['score'], 46.6)
        self.assertEqual(row['legacyScore'], 37.0)
        self.assertTrue(row['technicalReference']['rsi6Oversold'])
        self.assertIn('仅参考', row['technicalReference']['summary'])
        self.assertEqual(result['indexWindows']['openCount'], 0)
        self.assertIsNone(result['standardOpenBasis'])

    def test_four_pillar_window_opens_without_technical_veto(self):
        data = self.make_data({'000300.SH': {'base': 80.0, 'z': -1.2}})
        self.add_reference(data, '000300.SH', '沪深300')
        result = self.build(data)
        row = next(x for x in result['indexWindows']['items'] if x['indexCode'] == '000300.SH')
        self.assertEqual(row['decision'], 'open')
        self.assertEqual(row['openBasis'], 'four_pillar')
        self.assertEqual(row['windowType'], '四层共振窗')
        self.assertEqual(row['score'], 77.5)
        self.assertEqual(result['standardOpenBasis'], 'four_pillar')

    def test_technical_reference_does_not_fabricate_missing_valuation_score(self):
        data = self.make_data({'000300.SH': {'eligible': False, 'years': 2.3}})
        self.add_reference(data, '000300.SH', '沪深300')
        result = self.build(data)
        row = next(x for x in result['indexWindows']['items'] if x['indexCode'] == '000300.SH')
        self.assertEqual(row['decision'], 'closed')
        self.assertIsNone(row['score'])
        self.assertIsNone(row['baseScore'])

    def test_chinext_reference_never_maps_to_chinext50_by_proxy(self):
        data = self.make_data()
        self.add_reference(data, '399006.SZ', '创业板指')
        result = self.build(data)
        self.assertEqual(result['indexWindows']['openCount'], 0)
        chinext50 = next(x for x in result['indexWindows']['items'] if x['indexCode'] == '399673.SZ')
        self.assertEqual(chinext50['decision'], 'closed')
        self.assertFalse(chinext50['technicalReference']['available'])

    def test_weekly_snapshot_computes_requested_indicators_as_reference_only(self):
        end = datetime(2026, 12, 29)
        rows = []
        for i in range(240):
            date = (end - timedelta(days=7 * (239 - i))).strftime('%Y%m%d')
            close = 80.0 + i
            rows.append([date, close, close + 1, close - 1, 1000 + i])
        result = ud._weekly_reference_snapshot(rows, dynamic_rsi6=18.2)
        self.assertTrue(result['available'])
        self.assertTrue(result['rsi6Oversold'])
        self.assertIsNotNone(result['weeklyDistLower'])
        self.assertGreater(result['ma20'], result['ma50'])
        self.assertGreater(result['ma50'], result['ma150'])
        self.assertGreater(result['ma150'], result['ma200'])
        self.assertTrue(result['weeklyMaBull'])
        self.assertIn('仅计冰点分项', result['summary'])
        self.assertIn('BOLL/MA仅参考', result['summary'])

    def test_neutral_center_scores_57_5_and_stays_closed(self):
        result = self.build(self.make_data())
        self.assertEqual(result['window'], 'closed')
        self.assertEqual(result['standardWindow'], 'closed')
        self.assertEqual(result['indexWindows']['openCount'], 0)
        self.assertTrue(all(x['decision'] == 'closed' for x in result['indexWindows']['items']))
        self.assertTrue(all(x['score'] == 57.5 for x in result['indexWindows']['items']))
        self.assertNotIn('pricePosition', result)
        self.assertNotIn('valuationGate', result)

    def test_only_low_valuation_index_opens_and_market_is_partial_open(self):
        data = self.make_data({'399673.SZ': {'base': 88.9, 'z': -1.556}})
        result = self.build(data)
        self.assertEqual(result['window'], 'open')
        self.assertEqual(result['standardOpenBasis'], 'four_pillar')
        self.assertEqual(result['indexWindows']['openIndices'], ['创业板50'])
        self.assertIn('局部开窗：创业板50', result['indexWindows']['summary'])
        decisions = {x['indexName']: x['decision'] for x in result['indexWindows']['items']}
        self.assertEqual(decisions['上证50'], 'closed')
        self.assertEqual(decisions['创业板50'], 'open')

    def test_supportive_liquidity_can_tip_borderline_valuation(self):
        data = self.make_data({'000300.SH': {'base': 65.0, 'z': -0.6}},
                              bond_change=-12, dr007=1.30, us_change=-12)
        result = self.build(data)
        liquidity = result['indexWindows']['liquidity']
        self.assertEqual([x['score'] for x in liquidity['items']], [3, 3, 3])
        row = next(x for x in result['indexWindows']['items'] if x['indexCode'] == '000300.SH')
        self.assertEqual(row['score'], 77.0)
        self.assertEqual(row['decision'], 'open')

    def test_adverse_liquidity_blocks_even_when_total_is_70(self):
        data = self.make_data({'000300.SH': {'base': 75.0, 'z': -1.0}},
                              bond_change=12, dr007=1.50, us_change=12)
        result = self.build(data)
        self.assertEqual(result['indexWindows']['liquidity']['total'], -9)
        row = next(x for x in result['indexWindows']['items'] if x['indexCode'] == '000300.SH')
        self.assertEqual(row['score'], 70.0)
        self.assertEqual(row['decision'], 'closed')
        self.assertIn('债市与流动性未达中性线', row['blockers'])

    def test_smart_money_and_ice_have_independent_minimum_gates(self):
        data = self.make_data({'000300.SH': {'base': 75.0, 'z': -1.0}})
        no_smart = self.build(data, evidence_overrides={'000300.SH': {'smartComponent': 0, 'iceComponent': 15}})
        row = next(x for x in no_smart['indexWindows']['items'] if x['indexCode'] == '000300.SH')
        self.assertGreaterEqual(row['score'], 60)
        self.assertEqual(row['decision'], 'closed')
        self.assertIn('ETF份额未见左侧流入', row['blockers'])
        data = self.make_data({'000300.SH': {'base': 75.0, 'z': -1.0}})
        no_ice = self.build(data, evidence_overrides={'000300.SH': {'iceComponent': 0}})
        row = next(x for x in no_ice['indexWindows']['items'] if x['indexCode'] == '000300.SH')
        self.assertGreaterEqual(row['score'], 60)
        self.assertEqual(row['decision'], 'closed')
        self.assertIn('两融/成交/周RSI未到冰点', row['blockers'])

    def test_above_center_valuation_is_blocked_even_with_high_total(self):
        data = self.make_data({'000300.SH': {'base': 47.5, 'z': 0.1}})
        result = self.build(data, evidence_overrides={'000300.SH': {'iceComponent': 15}})
        row = next(x for x in result['indexWindows']['items'] if x['indexCode'] == '000300.SH')
        self.assertGreaterEqual(row['score'], 60)
        self.assertEqual(row['decision'], 'closed')
        self.assertIn('估值未在中枢下沿', row['blockers'])

    def test_other_index_short_history_is_explicitly_closed_without_fake_score(self):
        data = self.make_data({'000300.SH': {'base': 95.0, 'z': -1.8, 'eligible': False, 'years': 2.3}})
        result = self.build(data)
        row = next(x for x in result['indexWindows']['items'] if x['indexCode'] == '000300.SH')
        self.assertEqual(row['decision'], 'closed')
        self.assertIsNone(row['score'])
        self.assertIn('不足4年', row['reason'])

    def test_a500_two_year_eligible_score_participates_in_window_decision(self):
        data = self.make_data({'000510.SH': {'base': 95.0, 'z': -1.8, 'eligible': True, 'years': 2.3}})
        result = self.build(data)
        row = next(x for x in result['indexWindows']['items'] if x['indexCode'] == '000510.SH')
        self.assertEqual(row['decision'], 'open')
        self.assertEqual(row['score'], 77.5)
        self.assertEqual(row['windowYears'], 2.3)
        self.assertEqual(result['indexWindows']['openIndices'], ['中证A500'])

    def test_stale_overseas_data_scores_zero(self):
        data = self.make_data()
        data['bondData']['us']['latest']['date'] = '2026-07-02'
        result = self.build(data)
        overseas = result['indexWindows']['liquidity']['items'][2]
        self.assertFalse(overseas['fresh'])
        self.assertEqual(overseas['score'], 0)
        self.assertIn('陈旧', overseas['reason'])

    def test_five_year_center_computes_boll_bands_and_z(self):
        end = datetime(2026, 12, 29)
        rows = []
        for i in range(1500):
            date = (end - timedelta(days=1499 - i)).strftime('%Y%m%d')
            rows.append([date, 9.0 if i % 2 == 0 else 11.0, 0.9 if i % 2 == 0 else 1.1])
        rows[-1] = ['20261229', 8.0, 0.8]
        result = ud._broad_valuation_center(rows, fresh=True)
        self.assertTrue(result['windowFullHistory'])
        self.assertTrue(result['windowEligible'])
        self.assertAlmostEqual(result['peMean5y'], 10.0, places=1)
        self.assertAlmostEqual(result['peLower5y'], 8.0, places=1)
        self.assertLess(result['valuationZ5y'], -1.5)
        self.assertGreater(result['valuationBaseScore'], 80)

    def test_center_rejects_less_than_four_years(self):
        end = datetime(2026, 12, 29)
        rows = [[(end - timedelta(days=699 - i)).strftime('%Y%m%d'), 10 + (i % 3), 1.2]
                for i in range(700)]
        result = ud._broad_valuation_center(rows, fresh=True)
        self.assertFalse(result['windowFullHistory'])
        self.assertFalse(result['windowEligible'])
        self.assertIn('不足4年', result['windowReason'])

    def test_a500_center_accepts_actual_two_year_history(self):
        end = datetime(2026, 12, 29)
        rows = []
        for i in range(500):
            date = (end - timedelta(days=round((499 - i) * 730 / 499))).strftime('%Y%m%d')
            rows.append([date, 9.0 if i % 2 == 0 else 11.0, 0.9 if i % 2 == 0 else 1.1])
        rows[-1] = ['20261229', 8.0, 0.8]
        min_years, min_obs = ud._window_valuation_requirements('000510.SH')
        result = ud._broad_valuation_center(rows, fresh=True, min_years=min_years, min_obs=min_obs)
        self.assertEqual(result['windowYears'], 2.0)
        self.assertEqual(result['windowObservations'], 500)
        self.assertTrue(result['windowFullHistory'])
        self.assertTrue(result['windowEligible'])
        self.assertGreater(result['valuationBaseScore'], 80)

    def test_a500_center_still_rejects_less_than_two_years(self):
        end = datetime(2026, 12, 29)
        rows = []
        for i in range(400):
            date = (end - timedelta(days=round((399 - i) * 600 / 399))).strftime('%Y%m%d')
            rows.append([date, 10 + (i % 3), 1.2 + (i % 2) * 0.1])
        min_years, min_obs = ud._window_valuation_requirements('000510.SH')
        result = ud._broad_valuation_center(rows, fresh=True, min_years=min_years, min_obs=min_obs)
        self.assertFalse(result['windowEligible'])
        self.assertIn('不足2年', result['windowReason'])

    def test_rsi6_twenty_zone_is_reference_only_and_does_not_open_window(self):
        def active_extreme(*_args, **_kwargs):
            return {**quiet_extreme(), 'active': True, 'reason': '测试：RSI6进入20区域'}
        result = self.build(self.make_data(), extreme=active_extreme)
        self.assertEqual(result['standardWindow'], 'closed')
        self.assertEqual(result['window'], 'closed')
        self.assertEqual(result['windowType'], 'standard')
        self.assertFalse(result['temporary'])
        self.assertFalse(result['extremeRebound']['active'])
        self.assertTrue(result['extremeRebound']['qualified'])
        self.assertTrue(result['extremeRebound']['referenceOnly'])
        self.assertEqual(result['indexWindows']['openCount'], 0)
        self.assertTrue(all(x['decision'] == 'closed' for x in result['indexWindows']['items']))

    def make_left_trial_data(self, overrides=None):
        data = self.make_data(overrides or {'399673.SZ': {'base': 80.0, 'z': -1.0}})
        data['bondData']['stats']['latest']['y10'] = 1.90  # 国内债市水位+2
        data['bondData']['liquidityTools']['omoWeekly'] = [
            {'date': date, 'value': -1000, 'source': '测试OMO'}
            for date in ('2026-12-04', '2026-12-11', '2026-12-18', '2026-12-25')
        ]  # DR007为0、OMO为-2，国内债市+国内流动性恰好为0
        data['bondData']['us']['latest']['y10'] = 5.00
        data['bondData']['us']['history'] = [
            {'date': '2026-11-28', 'y10': 4.88}, {'date': '2026-12-29', 'y10': 5.00},
        ]  # 美债趋势-3、利差-2，海外利率-5
        return data

    def test_left_trial_opens_only_chinext50_without_inflating_formal_open_count(self):
        data = self.make_left_trial_data()
        result = self.build(data)
        matrix = result['indexWindows']
        row = next(x for x in matrix['items'] if x['indexCode'] == '399673.SZ')
        self.assertEqual(matrix['liquidity']['total'], -5)
        self.assertEqual(row['liquidityComponent'], 8.3)
        self.assertEqual(row['score'], 73.3)
        self.assertEqual(row['domesticGateScore'], 0)
        self.assertEqual(row['overseasRateScore'], -5)
        self.assertEqual(row['decision'], 'trial')
        self.assertEqual(row['openBasis'], 'left_trial')
        self.assertEqual(row['windowType'], '左侧试仓窗')
        self.assertEqual(matrix['openCount'], 0)
        self.assertEqual(matrix['openIndices'], [])
        self.assertEqual(matrix['trialCount'], 1)
        self.assertEqual(matrix['trialIndices'], ['创业板50'])
        self.assertEqual(result['window'], 'open')
        self.assertEqual(result['standardOpenBasis'], 'left_trial')

    def test_left_trial_requires_nonnegative_domestic_bond_and_liquidity(self):
        data = self.make_left_trial_data()
        data['bondData']['stats']['latest']['y10'] = 2.80
        data['bondData']['stats']['1m_change']['y10'] = 12.0
        result = self.build(data)
        row = next(x for x in result['indexWindows']['items'] if x['indexCode'] == '399673.SZ')
        self.assertLess(row['domesticGateScore'], 0)
        self.assertGreaterEqual(row['score'], 60)
        self.assertEqual(row['decision'], 'closed')
        self.assertEqual(result['indexWindows']['trialCount'], 0)

    def test_left_trial_does_not_relax_score_valuation_smart_or_ice_gates(self):
        cases = [
            ('总分', {'399673.SZ': {'base': 60.0, 'z': -0.3}}, {}),
            ('估值', {'399673.SZ': {'base': 47.0, 'z': 0.1}}, {'399673.SZ': {'iceComponent': 15}}),
            ('ETF', None, {'399673.SZ': {'smartComponent': 0, 'iceComponent': 15}}),
            ('冰点', None, {'399673.SZ': {'iceComponent': 0}}),
        ]
        for label, overrides, evidence in cases:
            with self.subTest(label=label):
                result = self.build(self.make_left_trial_data(overrides), evidence_overrides=evidence)
                row = next(x for x in result['indexWindows']['items'] if x['indexCode'] == '399673.SZ')
                self.assertEqual(row['decision'], 'closed')
                self.assertEqual(result['indexWindows']['trialCount'], 0)
                self.assertEqual(result['indexWindows']['openCount'], 0)

    def test_formal_four_pillar_window_stays_open_not_downgraded_to_trial(self):
        result = self.build(self.make_data({'399673.SZ': {'base': 80.0, 'z': -1.0}}))
        row = next(x for x in result['indexWindows']['items'] if x['indexCode'] == '399673.SZ')
        self.assertEqual(row['decision'], 'open')
        self.assertEqual(row['openBasis'], 'four_pillar')
        self.assertEqual(result['indexWindows']['openIndices'], ['创业板50'])
        self.assertEqual(result['indexWindows']['trialCount'], 0)
        self.assertEqual(result['standardOpenBasis'], 'four_pillar')

    def test_trial_only_short_comment_is_low_position_and_prioritizes_trial_index(self):
        data = self.make_left_trial_data()
        self.build(data)
        data['broadOsc']['items'] = [
            {'indexCode': code, 'indexName': name, 'state': '中性'}
            for code, name in ud.OBSERVATION_INDICES
        ]
        data['broadTrend'] = {'items': [
            {'indexCode': code, 'indexName': name, 'status': '无数据'}
            for code, name in ud.OBSERVATION_INDICES
        ]}
        comment = ud._build_nt_comment_core(data)
        self.assertTrue(comment.startswith('结论：左侧试仓｜参考仓位：低（10%–30%）｜优先：创业板50'))
        self.assertNotIn('参考仓位：中性', comment)
        self.assertIn('左侧试仓（低仓位）：创业板50', comment)

    def test_us_treasury_official_csv_updates_history(self):
        class Response:
            text = 'Date,"2 Yr","5 Yr","10 Yr","30 Yr"\n12/29/2026,4.85,4.89,5.07,5.46\n'

            @staticmethod
            def raise_for_status():
                return None

        data = {'bondData': {'us': {'history': []}}}
        with patch.object(ud.requests, 'get', return_value=Response()):
            self.assertTrue(ud.fetch_us_treasury_liquidity('20261229', data))
        self.assertEqual(data['bondData']['us']['latest']['y10'], 5.07)
        self.assertEqual(data['bondData']['us']['latest']['date'], '2026-12-29')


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
