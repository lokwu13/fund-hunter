#!/usr/bin/env python3
import os
import sys
import unittest
from unittest.mock import patch

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)

import update_data as ud


def make_hist(days=12):
    hist = {'days': {}}
    for i in range(days):
        date = f'202612{i + 1:02d}'
        hist['days'][date] = {
            'sectors': {
                '半导体': {'net': 1.0, 'ret': 0.0, 'amt': 100.0},
                '同名板块': {'net': 3.0, 'ret': 0.0, 'amt': 100.0},
            },
            'concepts': {
                '预制菜': {'net': 2.0, 'ret': 0.0, 'amt': 200.0},
                '不在大栏目': {'net': 9.0, 'ret': 0.0, 'amt': 900.0},
                '同名板块': {'net': 99.0, 'ret': 9.0, 'amt': 999.0},
            },
        }
    return hist


class FunnelSectorAlignmentTest(unittest.TestCase):
    def test_scan_only_adds_big_panel_concepts_and_keeps_industry_unchanged(self):
        hist = make_hist()
        today = {
            '半导体': [{'name': '行业股', 'code': '600000.SH', 'net': 1, 'pct': 0}],
            '预制菜': [{'name': '概念股', 'code': '000001.SZ', 'net': 2, 'pct': 0}],
        }
        baseline = ud.build_sector_scan(hist, '20261212', today)
        aligned = ud.build_sector_scan(hist, '20261212', today, ['预制菜'])
        base_map = {x['sector']: x for x in baseline['items']}
        aligned_map = {x['sector']: x for x in aligned['items']}
        self.assertNotIn('预制菜', base_map)
        self.assertIn('预制菜', aligned_map)
        self.assertNotIn('不在大栏目', aligned_map)
        self.assertEqual(aligned_map['预制菜']['sectorType'], '概念')
        self.assertEqual(aligned_map['预制菜']['netInflow1d'], 2.0)
        self.assertEqual(aligned_map['预制菜']['stocks'][0]['name'], '概念股')
        self.assertEqual(aligned_map['半导体'], base_map['半导体'])
        self.assertEqual(aligned_map['半导体']['sectorType'], '行业')

    def test_same_name_prefers_real_industry_series_not_concept_money(self):
        result = ud.build_sector_scan(make_hist(), '20261212', {}, ['同名板块'])
        row = next(x for x in result['items'] if x['sector'] == '同名板块')
        self.assertEqual(row['sectorType'], '行业')
        self.assertEqual(row['netInflow1d'], 3.0)
        self.assertEqual(row['sectorPctChg'], 0.0)

    @patch.object(ud, '_load_json_cache', return_value={})
    def test_funnel_step2_audits_exact_big_panel_universe_and_independent_concept_flow(self, _cache):
        hist = make_hist(30)
        data = {
            'sectorFlows': {'trade_date': '2026-12-30', 'items': [
                {'name': '半导体', 'net1': 1, 'net5': 5, 'net10': 10, 'net20': 20},
                {'name': '同名板块', 'net1': 3, 'net5': 15, 'net10': 30, 'net20': 60},
            ]},
            'conceptSectors': [
                {'name': '预制菜', 'mainFlow': 999999},
                {'name': '同名板块', 'mainFlow': 888888},
            ],
            'bottomWatch': {'items': [{
                'sector': '预制菜', 'sectorType': '概念', 'leaders': [],
                'inflow30d': 60, 'inflow60d': 60, 'pricePosition': 0.2,
            }]},
        }
        with patch.object(ud, '_load_sector_history', return_value=hist):
            ud.build_funnel(data)
        step2 = next(x for x in data['funnel']['steps'] if x['key'] == 'sector')
        universe = step2['sectorUniverse']
        self.assertEqual(universe['industryCount'], 2)
        self.assertEqual(universe['conceptCount'], 2)
        self.assertEqual(universe['concepts'], ['同名板块', '预制菜'])
        self.assertEqual(universe['sharedNames'], ['同名板块'])
        concept = next(x for x in step2['observationRows'] if x['sector'] == '预制菜')
        self.assertEqual(concept['sectorType'], '概念')
        self.assertEqual(concept['evidence']['sectorFlows']['net20'], 40.0)
        self.assertNotEqual(concept['evidence']['sectorFlows']['net20'], 999999)


if __name__ == '__main__':
    unittest.main()
