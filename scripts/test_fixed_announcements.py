#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import os
import sys
import unittest
from unittest.mock import patch

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)
import update_data as ud


class FixedAnnouncementTests(unittest.TestCase):
    def test_fixed_pool_is_exactly_three_holdings(self):
        self.assertEqual(set(ud.FIXED_STOCKS), {'688029.SH', '600009.SH', '601888.SH'})
        self.assertNotIn('688016.SH', ud.FIXED_STOCKS)
        self.assertTrue(all(x['group'] == 'hold' for x in ud.FIXED_STOCKS.values()))

    def test_title_sentiment_and_ambiguity(self):
        cases = [
            ('关于股东增持公司股份的公告', 'positive'),
            ('关于产品中标的公告', 'positive'),
            ('关于收到立案告知书的公告', 'negative'),
            ('关于持股5%以上股东减持计划的公告', 'negative'),
            ('关于股东承诺不减持公司股份的公告', 'neutral'),
            ('关于减持计划届满暨实施结果的公告', 'neutral'),
            ('关于回购注销部分限制性股票的公告', 'neutral'),
            ('关于股权激励计划的公告', 'neutral'),
            ('关于召开临时股东大会的公告', 'neutral'),
        ]
        for title, expected in cases:
            with self.subTest(title=title):
                sentiment, label, reason = ud._announcement_sentiment({'title': title})
                self.assertEqual(sentiment, expected)
                self.assertTrue(label and reason)

    def test_old_cached_news_is_relabelled_and_cleared_stock_exits(self):
        old_stocks = [
            {'code': code, 'name': info['name'], 'group': info['group'], 'close': 10, 'pctChg': 0, 'vol': 1}
            for code, info in ud.FIXED_STOCKS.items()
        ]
        old_stocks.append({'code': '688016.SH', 'name': '心脉医疗', 'group': 'hold', 'close': 10})
        old_news = []
        for code, info in ud.FIXED_STOCKS.items():
            title = '关于股东增持公司股份的公告' if code == '688029.SH' else '关于召开股东大会的公告'
            old_news.append({
                'stockCode': code, 'stockName': info['name'], 'membership': 'fixed',
                'itemsStatus': 'ready', 'items': [{'type': '公告', 'date': '2026-12-30', 'title': title}],
            })
        old_news.append({'stockCode': '688016.SH', 'stockName': '心脉医疗', 'membership': 'fixed',
                         'itemsStatus': 'ready', 'items': []})
        data = {
            'funnel': {'trade_date': '2026-12-30', 'steps': []},
            'stocks': old_stocks, 'holdingsNews': old_news,
            'marginWatch': {'items': [{'code': '688016.SH'}]},
            'stockRS': {'items': [{'code': '688016.SH'}]},
        }
        with patch.object(ud, '_load_json_cache', return_value={}):
            audit = ud.sync_funnel_stock_membership(None, '20261230', data, allow_network=False)
        self.assertEqual(audit['fixedCodes'], ['688029.SH', '600009.SH', '601888.SH'])
        self.assertNotIn('688016.SH', [x['stockCode'] for x in data['holdingsNews']])
        self.assertNotIn('688016.SH', [x['code'] for x in data['stocks']])
        self.assertEqual(data['marginWatch']['items'], [])
        self.assertEqual(data['stockRS']['items'], [])
        south = next(x for x in data['holdingsNews'] if x['stockCode'] == '688029.SH')
        self.assertEqual(south['items'][0]['sentiment'], 'positive')
        self.assertEqual(len(data['fixedAnnouncementAlerts']['items']), 1)
        self.assertEqual(data['fixedAnnouncementAlerts']['items'][0]['stockCode'], '688029.SH')

    def test_alerts_only_include_fixed_stocks(self):
        entries = [
            {'stockCode': '601888.SH', 'stockName': '中国中免', 'membership': 'fixed', 'itemsStatus': 'ready',
             'items': [{'date': '2026-12-30', 'title': '关于项目中标的公告'}]},
            {'stockCode': '688016.SH', 'stockName': '心脉医疗', 'membership': 'funnel', 'itemsStatus': 'ready',
             'items': [{'date': '2026-12-30', 'title': '关于收到立案告知书的公告'}]},
        ]
        alerts = ud.build_fixed_announcement_alerts(entries)
        self.assertEqual([x['stockCode'] for x in alerts['items']], ['601888.SH'])
        self.assertEqual(alerts['items'][0]['sentiment'], 'positive')

    def test_pending_is_not_empty_or_no_announcement(self):
        alerts = ud.build_fixed_announcement_alerts([
            {'stockCode': '600009.SH', 'stockName': '上海机场', 'membership': 'fixed',
             'itemsStatus': 'pending', 'items': []},
        ])
        self.assertEqual(alerts['items'], [])
        self.assertEqual(alerts['pending'], ['600009.SH'])
        entries = ud.build_holdings_news({}, '20261230', codes=['600009.SH'])
        self.assertEqual(entries[0]['itemsStatus'], 'pending')
        self.assertEqual(entries[0]['items'], [])


if __name__ == '__main__':
    unittest.main(verbosity=2)
