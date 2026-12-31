#!/usr/bin/env python3
import os
import sys
import unittest
from datetime import date, timedelta
from unittest.mock import patch

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)

import update_data as ud
from funnel_linkage import assess_stock_linkage, build_aligned_eci


def make_hist(days=70):
    hist = {'days': {}}
    start = date(2026, 12, 30) - timedelta(days=days - 1)
    names = ('半导体', '白酒', '石油开采')
    for i in range(days):
        day = (start + timedelta(days=i)).strftime('%Y%m%d')
        hist['days'][day] = {
            'sectors': {
                name: {'net': (j + 1) * (1 if i % 5 else -0.4),
                       'ret': (j - 1) * 0.2 + (0.3 if i % 3 else -0.2),
                       'amt': 100.0 + j * 30 + i % 7}
                for j, name in enumerate(names)
            },
            'concepts': {
                '预制菜': {'net': 2.0 if i % 4 else -0.2,
                          'ret': 0.25 if i % 3 else -0.1, 'amt': 180.0 + i % 5},
                '不在大栏目': {'net': 99.0, 'ret': 9.0, 'amt': 999.0},
            },
        }
    return hist


def universe():
    return {
        'industries': ['半导体', '白酒', '石油开采'], 'concepts': ['预制菜'],
        'industryCount': 3, 'conceptCount': 1,
    }


def parents():
    return {'半导体': '电子', '白酒': '食品饮料', '石油开采': '石油石化'}


class AlignedEciTest(unittest.TestCase):
    def test_industry_and_big_concept_share_one_aligned_universe(self):
        block, score_map = build_aligned_eci(
            make_hist(), universe(),
            {'半导体': '行业', '白酒': '行业', '石油开采': '行业', '预制菜': '概念'},
            {'sectors': [{'sector': '电子', 'eci': 68.0}]}, parents())
        self.assertEqual({x['sector'] for x in block['items']}, {'半导体', '白酒', '石油开采', '预制菜'})
        self.assertNotIn('不在大栏目', score_map)
        self.assertEqual(score_map['半导体']['parent'], '电子')
        self.assertEqual(score_map['半导体']['parentEci'], 68.0)
        self.assertEqual(score_map['预制菜']['sectorType'], '概念')
        self.assertIsNotNone(score_map['预制菜']['eci'])
        self.assertEqual(block['coverage']['conceptReady'], 1)

    def test_stale_history_never_scores_current_cross_section(self):
        aligned_universe = {**universe(), 'referenceDate': '2026-12-31'}
        block, score_map = build_aligned_eci(
            make_hist(), aligned_universe,
            {'半导体': '行业', '白酒': '行业', '石油开采': '行业', '预制菜': '概念'},
            {'sectors': []}, parents())
        self.assertTrue(block['stale'])
        self.assertEqual(block['expectedDate'], '2026-12-31')
        self.assertEqual(block['coverage']['industryReady'], 0)
        self.assertTrue(all(x['eci'] is None for x in score_map.values()))

    def test_positive_weight_multi_concept_and_bottom_do_not_stack(self):
        score_map = {
            '半导体': {'sector': '半导体', 'eci': 80, 'parent': '电子', 'parentEci': 70},
            '预制菜': {'sector': '预制菜', 'eci': 70},
            '国企改革': {'sector': '国企改革', 'eci': 75},
        }
        bottom = {
            '半导体': {'sector': '半导体', 'both': True, 'hit30': True, 'hit60': True},
            '预制菜': {'sector': '预制菜', 'both': False, 'hit30': True},
        }
        result = assess_stock_linkage('半导体', ['预制菜', '国企改革'], score_map, bottom, 90, 5)
        self.assertEqual(result['preLinkAdmissionScore'], 85)
        # 80→+6×60%=3.6；概念只取最强的75→+5×40%=2.0，不能再叠预制菜。
        self.assertEqual(result['eciLinkScore'], 5.6)
        self.assertEqual(result['linkageEvidence']['concept']['sector'], '国企改革')
        self.assertEqual(result['bottomValidationScore'], 4)
        self.assertEqual(result['admissionScore'], 94.6)
        self.assertLessEqual(result['eciLinkScore'], 6)

    def test_negative_and_missing_eci_have_explicit_semantics(self):
        negative = assess_stock_linkage(
            '半导体', ['预制菜'],
            {'半导体': {'eci': 20}, '预制菜': {'eci': 30}}, {}, 90, 5)
        self.assertEqual(negative['eciLinkScore'], -5.2)
        self.assertEqual(negative['admissionScore'], 79.8)
        missing = assess_stock_linkage(
            '未知行业', ['未知概念'], {'未知行业': {'eci': None, 'parentEci': None}}, {}, 90, 5)
        self.assertIsNone(missing['eciLinkScore'])
        self.assertFalse(missing['linkageEvidence']['scoreAvailable'])
        self.assertEqual(missing['admissionScore'], 85)

    def test_final_score_is_capped_at_100(self):
        result = assess_stock_linkage(
            '半导体', ['预制菜'], {'半导体': {'eci': 100}, '预制菜': {'eci': 100}},
            {'半导体': {'both': True}}, 100, 0)
        self.assertEqual(result['eciLinkScore'], 6)
        self.assertEqual(result['admissionScore'], 100)


class FunnelLinkageIntegrationTest(unittest.TestCase):
    def make_data(self, mine=False, scan_date='2026-12-30'):
        item = {'code': '000001.SZ', 'name': '样本股', 'sector': '半导体',
                'pattern': '平台整理', 'buyPoint': {}, 'defects': []}
        return {
            'sectorFlows': {'trade_date': '2026-12-30', 'items': [
                {'name': name, 'net1': 1, 'net5': 5, 'net10': 10, 'net20': 20}
                for name in ('半导体', '白酒', '石油开采')]},
            'conceptSectors': [{'name': '预制菜'}],
            'eciData': {'sectors': [{'sector': '电子', 'eci': 68}]},
            'sectorScan': {'trade_date': scan_date, 'items': [{
                'sector': '预制菜', 'sectorType': '概念', 'status': '吸筹中', 'score': 88,
                'consecutiveDays': 3, 'netInflow1d': 2, 'netInflow5d': 8,
                'pct5d': 1.2, 'tier': 'core', 'histPct': 20, 'lowVol': True,
                'stocks': [{'name': '样本股', 'code': '000001.SZ', 'pctChg': 1}],
            }]},
            'bottomWatch': {'items': [{
                'sector': '预制菜', 'sectorType': '概念', 'both': True,
                'hit30': True, 'hit60': True, 'leaders': [],
                'inflow30d': 20, 'inflow60d': 40, 'pricePosition': 0.2,
            }]},
            'vcpStocks': {'items': [item], 'patternCandidates': [item]},
            'mineWatch': {'items': ([{'code': '000001.SZ', 'name': '样本股'}] if mine else [])},
        }

    def run_funnel(self, data):
        with patch.object(ud, '_load_sector_history', return_value=make_hist()), \
             patch.object(ud, '_load_json_cache', return_value={}), \
             patch('bottom_concepts.cached_stock_concepts', return_value={'000001.SZ': ['预制菜']}):
            ud.build_funnel(data)
        return data

    def test_early_scan_enters_watch_only_and_bottom_cannot_create_resonance(self):
        data = self.run_funnel(self.make_data())
        step2 = next(x for x in data['funnel']['steps'] if x['key'] == 'sector')
        early = next(x for x in step2['observationRows'] if x['sector'] == '预制菜')
        self.assertTrue(early['earlyScan'])
        self.assertFalse(early['linkEligible'])
        self.assertNotIn('预制菜', {x['sector'] for x in step2['rows']})
        stock = data['funnel']['steps'][3]['rows'][0]
        self.assertNotEqual(stock['track'], 'reson')
        self.assertEqual(stock['sectorLinkTier'], 'watch')
        self.assertEqual(stock['bottomValidationScore'], 4)
        self.assertIsNotNone(stock['eciLinkScore'])
        self.assertIn('eciCoverage', step2['sectorUniverse'])

    def test_bottom_validation_never_overrides_mine_exclusion(self):
        data = self.make_data(mine=True)
        data['vcpStocks']['bottomShapeWatch'] = [{
            'code': '000001.SZ', 'name': '样本股', 'sector': '半导体',
            'eligible': True, 'qualificationStatus': 'eligible', 'classicScore': 80,
            'patternEvidence': {},
        }]
        data = self.run_funnel(data)
        step3 = next(x for x in data['funnel']['steps'] if x['key'] == 'vcp')
        self.assertEqual(step3['rows'], [])
        self.assertEqual(step3['bottomShapeRows'], [])
        self.assertEqual(data['vcpStocks']['bottomShapeWatch'], [])
        self.assertEqual(data['vcpStocks']['droppedByMine'][0]['code'], '000001.SZ')

    def test_stale_scan_is_not_an_early_signal(self):
        data = self.run_funnel(self.make_data(scan_date='2026-12-29'))
        step2 = next(x for x in data['funnel']['steps'] if x['key'] == 'sector')
        concept = next(x for x in step2['observationRows'] if x['sector'] == '预制菜')
        self.assertFalse(concept['earlyScan'])
        self.assertFalse(any('扫描榜提前资金' in x for x in concept['watchReasons']))


class ConceptMemberRepairTest(unittest.TestCase):
    def test_display_concepts_use_verified_active_a_share_members(self):
        from unittest.mock import Mock
        import bottom_concepts as bc

        active_members = ['300866.SZ', '002311.SZ', '603259.SH', '601888.SH', '600276.SH']
        repaired = {'人形机器人': {
            'name': '人形机器人', 'indexName': '人形机器人', 'code': '886069.TI',
            'members': active_members, 'memberCount': 5,
            'source': 'Tushare ths_member（真实A股，公开页核验指数）', 'asOf': '20261230'}}
        cache = {
            'ths_index': {'未使用': '885959.TI'},
            'concepts': [{'name': '人形机器人', 'code': '865166.TI'},
                         {'name': 'AI算力', 'code': '885957.TI'}],
            'ths_members': {
                '865166.TI': ['TSLA.O'],
                '885957.TI': ['000001.SZ', '000001.SZ', '000002.SZ', '600000.SH',
                              '600009.SH', '688029.SH', '9995.HK'],
            },
        }
        with patch('vcp_preview.load_cache', return_value=cache), \
             patch('vcp_preview.save_cache'), \
             patch('oversold_concept_members.ensure_oversold_concept_members', return_value=(repaired, {})):
            out = bc.ensure_bottom_concept_members(Mock(), '20261230')
        self.assertEqual(out['人形机器人'], sorted(active_members))
        self.assertNotIn('9995.HK', out['AI算力'])
        self.assertEqual(len(out['AI算力']), 5)
        human = next(x for x in cache['bottom_concepts'] if x['name'] == '人形机器人')
        self.assertEqual(human['code'], '886069.TI')
        self.assertEqual(human['legacyCode'], '865166.TI')
        linked = bc.cached_stock_concepts(cache)
        self.assertIn('人形机器人', linked['300866.SZ'])
        self.assertNotIn('TSLA.O', linked)
        self.assertNotIn('9995.HK', linked)

    def test_history_backfill_requires_every_expected_concept(self):
        from unittest.mock import Mock
        import pandas as pd

        pro = Mock()
        pro.stock_basic.return_value = pd.DataFrame([
            {'ts_code': '000001.SZ', 'name': '样本股', 'industry': '半导体'}])
        pro.trade_cal.return_value = pd.DataFrame([{'cal_date': '20261230'}])
        old_hist = {'days': {'20261230': {
            'sectors': {'半导体': {'net': 1, 'ret': 1, 'amt': 10}},
            'concepts': {'其他': {'net': 1, 'ret': 1, 'amt': 10}},
        }}}
        with patch.object(ud, '_load_sector_history', return_value=old_hist), \
             patch.object(ud, '_save_sector_history'), \
             patch.object(ud, '_aggregate_industry_day', return_value=(
                 {'半导体': {'net': 1, 'ret': 1, 'amt': 10}},
                 {'预制菜': {'net': 2, 'ret': 1, 'amt': 20}})) as aggregate:
            hist, _, _ = ud.update_sector_history(pro, '20261230', {'预制菜': ['000001.SZ']})
        aggregate.assert_called_once()
        self.assertIn('预制菜', hist['days']['20261230']['concepts'])


if __name__ == '__main__':
    unittest.main()
