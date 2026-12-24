#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import copy
import json
import tempfile
import unittest
from pathlib import Path

from chip_shadow import score_chip, update_chip_shadow

AS_OF = '2026-12-23'
REPORTS = [
    ('20241231', '20250130'), ('20250331', '20250430'),
    ('20250630', '20250730'), ('20250930', '20251030'),
    ('20251231', '20260130'), ('20260331', '20260430'),
    ('20260630', '20260730'), ('20260930', '20261030'),
]


def make_stock(holder_values=None, top10=(30, 32)):
    holder_values = holder_values or [100000, 95000, 90000, 85000, 80000, 75000, 70000, 65000]
    holders = []
    daily = []
    for value, (end, ann) in zip(holder_values, REPORTS):
        holders.append({'ts_code': '000001.SZ', 'ann_date': ann, 'end_date': end, 'holder_num': value})
        daily.append({'ts_code': '000001.SZ', 'trade_date': end, 'close': 10,
                      'total_share': 20000, 'float_share': 15000, 'free_share': 10000})
    daily.append({'ts_code': '000001.SZ', 'trade_date': AS_OF.replace('-', ''), 'close': 10,
                  'total_share': 20000, 'float_share': 15000, 'free_share': 10000})
    top = []
    for (end, ann), ratio in zip(REPORTS[-2:], top10):
        top.append({'ts_code': '000001.SZ', 'ann_date': ann, 'end_date': end,
                    'holder_name': '示例股东', 'hold_float_ratio': ratio})
    return {'holders': holders, 'daily': daily, 'top10': top,
            'blocks': [], 'floats': [], 'repurchases': [], 'errors': {}}


class ChipScoreTests(unittest.TestCase):
    def test_strong_persistent_concentration_with_confirmed_blocks(self):
        stock = make_stock()
        stock['blocks'] = [
            {'trade_date': '20261001', 'price': 10.1, 'vol': 30, 'amount': 303,
             'buyer': '机构专用', 'seller': '某营业部'},
            {'trade_date': '20261002', 'price': 10.0, 'vol': 30, 'amount': 300,
             'buyer': '机构专用', 'seller': '某营业部'},
        ]
        result = score_chip('000001.SZ', stock, AS_OF)
        self.assertEqual(result['status'], 'ready')
        self.assertEqual(result['confidence'], 'A')
        self.assertEqual(result['trendScore'], 8)
        self.assertEqual(result['levelScore'], 4)
        self.assertEqual(result['persistenceScore'], 3)
        self.assertEqual(result['blockScore'], 2)
        self.assertTrue(result['block']['postDisclosureConfirmed'])
        self.assertEqual(result['score'], 17)
        self.assertLess(result['holderChangePct'], 0)
        self.assertGreater(result['avgFreeShareChangePct'], 0)

    def test_summary_score_is_readable_without_replacing_raw_score(self):
        concentrated = score_chip('000001.SZ', make_stock(), AS_OF)
        self.assertEqual(concentrated['score'], 15)
        self.assertEqual(concentrated['summaryScore'], 92)
        self.assertEqual(concentrated['summaryLabel'], '高度集中')
        dispersed = score_chip('000001.SZ', make_stock(
            [65000, 70000, 75000, 80000, 85000, 90000, 95000, 100000]), AS_OF)
        self.assertEqual(dispersed['score'], 0)
        self.assertEqual(dispersed['summaryScore'], 50)
        insufficient_stock = make_stock()
        insufficient_stock['holders'] = insufficient_stock['holders'][:2]
        insufficient = score_chip('000001.SZ', insufficient_stock, AS_OF)
        self.assertIsNone(insufficient['summaryScore'])
        self.assertEqual(insufficient['summaryLabel'], '样本不足')

    def test_institutional_block_without_later_disclosure_gets_no_bonus(self):
        stock = make_stock()
        stock['blocks'] = [
            {'trade_date': '20261201', 'price': 10.1, 'vol': 30, 'amount': 303,
             'buyer': '机构专用', 'seller': '某营业部'},
            {'trade_date': '20261202', 'price': 10.0, 'vol': 30, 'amount': 300,
             'buyer': '机构专用', 'seller': '某营业部'},
        ]
        result = score_chip('000001.SZ', stock, AS_OF)
        self.assertFalse(result['block']['postDisclosureConfirmed'])
        self.assertEqual(result['blockScore'], 0)

    def test_dispersion_gets_no_concentration_bonus(self):
        stock = make_stock([65000, 70000, 75000, 80000, 85000, 90000, 95000, 100000], (35, 30))
        result = score_chip('000001.SZ', stock, AS_OF)
        self.assertEqual(result['trendScore'], 0)
        self.assertEqual(result['levelScore'], 0)
        self.assertEqual(result['persistenceScore'], 0)
        self.assertEqual(result['score'], 0)

    def test_other_positive_evidence_cannot_override_two_year_dispersion(self):
        stock = make_stock([65000, 70000, 75000, 80000, 85000, 90000, 95000, 100000], (30, 40))
        stock['repurchases'] = [{'proc': '注销完成', 'exp_date': '20261201'}]
        result = score_chip('000001.SZ', stock, AS_OF)
        self.assertEqual(result['capitalScore'], 1)
        self.assertEqual(result['score'], 0)
        self.assertTrue(result['dispersionCapped'])

    def test_insufficient_history_is_neutral(self):
        stock = make_stock()
        stock['holders'] = stock['holders'][:3]
        result = score_chip('000001.SZ', stock, AS_OF)
        self.assertEqual(result['confidence'], 'C')
        self.assertEqual(result['status'], 'insufficient')
        self.assertIsNone(result['score'])
        self.assertEqual(result['scoreForSort'], 0)

    def test_future_announcement_is_not_used(self):
        stock = make_stock()
        stock['holders'].append({'ann_date': '20270130', 'end_date': '20261231', 'holder_num': 1000})
        stock['top10'].append({'ann_date': '20270130', 'end_date': '20261231', 'hold_float_ratio': 99})
        result = score_chip('000001.SZ', stock, AS_OF)
        self.assertEqual(result['holderEndDate'], '2026-09-30')
        self.assertEqual(result['holderPoints'], 8)
        self.assertEqual(result['top10EndDate'], '2026-09-30')

    def test_high_discount_diffusion_is_not_double_penalized(self):
        stock = make_stock([100000, 100000, 100000, 100000, 100000, 100000, 100000, 130000], (35, 30))
        stock['daily'].insert(-1, {'trade_date': '20261201', 'close': 10,
                                  'total_share': 22000, 'float_share': 15000, 'free_share': 10000})
        stock['daily'][-1]['total_share'] = 22000
        stock['blocks'] = [
            {'trade_date': f'2026120{i}', 'price': 8, 'vol': 200,
             'buyer': '某营业部', 'seller': '机构专用'} for i in range(1, 4)
        ]
        result = score_chip('000001.SZ', stock, AS_OF)
        self.assertEqual(result['blockScore'], -3)
        self.assertEqual(result['capitalScore'], 0)
        self.assertTrue(result['capital']['deduplicatedWithBlock'])
        self.assertGreaterEqual(result['score'], -8)

    def test_mechanical_split_is_not_automatically_negative(self):
        stock = make_stock([100000] * 8)
        stock['daily'].insert(-1, {'trade_date': '20261201', 'close': 10,
                                  'total_share': 20000, 'float_share': 15000, 'free_share': 10000})
        stock['daily'].insert(-1, {'trade_date': '20261202', 'close': 5,
                                  'total_share': 40000, 'float_share': 30000, 'free_share': 20000})
        result = score_chip('000001.SZ', stock, AS_OF)
        self.assertEqual(result['capitalScore'], 0)
        self.assertTrue(any('机械' in event['kind'] for event in result['capital']['events']))

    def test_unknown_block_buyer_is_neutral(self):
        stock = make_stock()
        stock['blocks'] = [
            {'trade_date': '20261201', 'price': 10, 'vol': 100,
             'buyer': '某普通营业部', 'seller': '另一营业部'},
            {'trade_date': '20261202', 'price': 10, 'vol': 100,
             'buyer': '某普通营业部', 'seller': '另一营业部'},
        ]
        result = score_chip('000001.SZ', stock, AS_OF)
        self.assertEqual(result['blockScore'], 0)


class ShadowRankingTests(unittest.TestCase):
    @staticmethod
    def sort_key(row, track_rank):
        score = row.get('classicScore')
        return (track_rank.get(row.get('track'), 3), 1 if row.get('defects') else 0,
                1 if score is None else 0, -score if score is not None else 0)

    def make_data(self):
        rows = [
            {'code': 'WEAK', 'name': '弱集中', 'track': 'reserve', 'classicScore': 80, 'sector': '银行'},
            {'code': 'STRONG', 'name': '强集中', 'track': 'reserve', 'classicScore': 80, 'sector': '银行'},
        ]
        return {
            'funnel': {'trade_date': AS_OF, 'steps': [{'key': 'vcp', 'rows': copy.deepcopy(rows)}]},
            'vcpStocks': {'patternCandidates': copy.deepcopy(rows), 'items': copy.deepcopy(rows),
                          'resonanceItems': [], 'observationItems': copy.deepcopy(rows)},
            'dataSources': {},
        }

    def test_shadow_reorders_but_never_changes_admission_or_classic(self):
        data = self.make_data()
        with tempfile.TemporaryDirectory() as tmp:
            cache, history = Path(tmp) / 'cache.json', Path(tmp) / 'history.json'
            cache.write_text(json.dumps({'stocks': {
                'WEAK': make_stock([65000, 70000, 75000, 80000, 85000, 90000, 95000, 100000]),
                'STRONG': make_stock(),
            }}), encoding='utf-8')
            update_chip_shadow(None, data, AS_OF, self.sort_key, {'reserve': 2},
                               cache, history, allow_network=False)
            rows = data['funnel']['steps'][0]['rows']
            self.assertEqual([row['code'] for row in rows], ['STRONG', 'WEAK'])
            self.assertEqual({row['code'] for row in rows}, {'STRONG', 'WEAK'})
            self.assertEqual([row['classicScore'] for row in rows], [80, 80])
            self.assertEqual(rows[0]['chipBaselineRank'], 2)
            self.assertEqual(rows[0]['chipShadowRank'], 1)
            self.assertEqual(rows[0]['chipRankDelta'], 1)
            self.assertFalse(data['vcpStocks']['chipShadow']['admissionChanged'])
            self.assertEqual(data['vcpStocks']['chipShadow']['trialTradingDays'], 1)
            self.assertTrue(history.exists())

    def test_neutral_missing_data_preserves_order(self):
        data = self.make_data()
        with tempfile.TemporaryDirectory() as tmp:
            cache, history = Path(tmp) / 'cache.json', Path(tmp) / 'history.json'
            weak, strong = make_stock(), make_stock()
            weak['holders'], strong['holders'] = weak['holders'][:2], strong['holders'][:2]
            cache.write_text(json.dumps({'stocks': {'WEAK': weak, 'STRONG': strong}}), encoding='utf-8')
            update_chip_shadow(None, data, AS_OF, self.sort_key, {'reserve': 2},
                               cache, history, allow_network=False)
            rows = data['funnel']['steps'][0]['rows']
            self.assertEqual([row['code'] for row in rows], ['WEAK', 'STRONG'])
            self.assertTrue(all(row['chipShadow']['score'] is None for row in rows))
            self.assertTrue(all(row['chipRankDelta'] == 0 for row in rows))


if __name__ == '__main__':
    unittest.main(verbosity=2)
