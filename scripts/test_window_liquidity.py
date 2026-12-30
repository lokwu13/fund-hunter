#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import os
import sys
import unittest

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)

from window_liquidity import calculate


def omo_rows(values, dates=None):
    dates = dates or ['2026-12-04', '2026-12-11', '2026-12-18', '2026-12-25']
    return [{'date': date, 'value': value, 'source': '测试'} for date, value in zip(dates, values)]


def make_data():
    return {
        'funnel': {'trade_date': '2026-12-30'},
        'bondData': {
            'stats': {'latest': {'date': '2026-12-30', 'y10': 2.8}, '1m_change': {'y10': 0.0}},
            'liquidityTools': {
                'updateTime': '2026-12-30', 'dr007': 1.40, 'policyRate': 1.40,
                'dr007Date': '2026-12-30', 'policyRateDate': '2026-12-30', 'policyRateValid': True,
                'omoWeekly': [],
            },
            'us': {'latest': {'date': '2026-12-29', 'y10': 3.40},
                   'history': [{'date': '2026-11-28', 'y10': 3.40},
                               {'date': '2026-12-29', 'y10': 3.40}]},
        },
    }


def item(result, key):
    return next(value for value in result['items'] if value['key'] == key)


def subitem(result, channel, key):
    return next(value for value in item(result, channel)['subitems'] if value['key'] == key)


class WindowLiquidityTests(unittest.TestCase):
    def test_legacy_shared_update_time_cannot_score_dr_or_monthly_net(self):
        data = make_data()
        tools = data['bondData']['liquidityTools']
        tools.pop('dr007Date')
        tools.pop('policyRateDate')
        tools['monthlyNet'] = 99999
        tools['operations'] = [{'date': '2026-12-30', 'net': 99999}]
        result = calculate(data)
        dr = subitem(result, 'domestic', 'drPolicy')
        self.assertFalse(dr['fresh'])
        self.assertEqual(dr['score'], 0)
        self.assertEqual(item(result, 'domestic')['score'], 0)

    def test_omo_four_week_direction_and_stale_zero(self):
        positive = calculate(make_data(), omo_rows=omo_rows([1, 2, 3, 4]))
        negative = calculate(make_data(), omo_rows=omo_rows([-1, -2, -3, -4]))
        stale = calculate(make_data(), omo_rows=omo_rows(
            [100] * 4, ['2026-10-01', '2026-10-08', '2026-10-15', '2026-10-22']))
        self.assertEqual(subitem(positive, 'domestic', 'omo4w')['sum'], 10)
        self.assertEqual(subitem(positive, 'domestic', 'omo4w')['score'], 2)
        self.assertEqual(subitem(negative, 'domestic', 'omo4w')['score'], -2)
        self.assertEqual(subitem(stale, 'domestic', 'omo4w')['score'], 0)
        self.assertFalse(subitem(stale, 'domestic', 'omo4w')['fresh'])

    def test_bond_and_overseas_channels_participate_and_are_capped(self):
        favorable = make_data()
        favorable['bondData']['stats'] = {'latest': {'date': '2026-12-30', 'y10': 1.90},
                                           '1m_change': {'y10': -12.0}}
        favorable['bondData']['us'] = {'latest': {'date': '2026-12-29', 'y10': 1.80},
                                        'history': [{'date': '2026-11-28', 'y10': 1.92},
                                                    {'date': '2026-12-29', 'y10': 1.80}]}
        favorable['bondData']['liquidityTools']['dr007'] = 1.30
        result = calculate(favorable, omo_rows=omo_rows([100] * 4))
        self.assertEqual(item(result, 'bond')['score'], 5)
        self.assertEqual(item(result, 'domestic')['score'], 5)
        self.assertEqual(item(result, 'overseas')['score'], 4)
        self.assertEqual(result['total'], 14)
        self.assertEqual(result['component'], 24.2)

        adverse = make_data()
        adverse['bondData']['stats'] = {'latest': {'date': '2026-12-30', 'y10': 3.20},
                                         '1m_change': {'y10': 12.0}}
        adverse['bondData']['us'] = {'latest': {'date': '2026-12-29', 'y10': 5.80},
                                      'history': [{'date': '2026-11-28', 'y10': 5.68},
                                                  {'date': '2026-12-29', 'y10': 5.80}]}
        adverse['bondData']['liquidityTools']['dr007'] = 1.50
        result = calculate(adverse, omo_rows=omo_rows([-100] * 4))
        self.assertEqual(item(result, 'bond')['score'], -4)
        self.assertEqual(item(result, 'domestic')['score'], -5)
        self.assertEqual(item(result, 'overseas')['score'], -5)
        self.assertTrue(all(abs(value['score']) <= 5 for value in result['items']))

    def test_stale_or_invalid_policy_rate_does_not_score_but_fresh_omo_remains(self):
        for field, value in [('policyRateDate', '2026-10-30'), ('policyRateValid', False)]:
            data = make_data()
            data['bondData']['liquidityTools'][field] = value
            result = calculate(data, omo_rows=omo_rows([100] * 4))
            self.assertEqual(subitem(result, 'domestic', 'drPolicy')['score'], 0)
            self.assertEqual(subitem(result, 'domestic', 'omo4w')['score'], 2)
            self.assertEqual(item(result, 'domestic')['score'], 2)

    def test_missing_us_or_cn_values_never_fabricate_spread_score(self):
        data = make_data()
        data['bondData']['us']['latest']['y10'] = None
        result = calculate(data)
        self.assertEqual(subitem(result, 'overseas', 'usCnSpread')['score'], 0)
        self.assertFalse(subitem(result, 'overseas', 'usCnSpread')['fresh'])

    def test_bond_score_can_cross_neutral_gate(self):
        favorable = make_data()
        favorable['bondData']['stats']['1m_change']['y10'] = -12.0
        adverse = make_data()
        adverse['bondData']['stats']['1m_change']['y10'] = 12.0
        favorable_score = calculate(favorable)['component']
        adverse_score = calculate(adverse)['component']
        self.assertGreaterEqual(favorable_score, 12.5)
        self.assertLess(adverse_score, 12.5)


if __name__ == '__main__':
    unittest.main(verbosity=2)
