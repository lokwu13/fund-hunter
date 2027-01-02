#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import copy
import unittest

from step3_tracking import cached_close, update_entry_tracking


CLOSES = {
    ('A', '20261201'): 100,
    ('A', '20261202'): 105,
    ('A', '20261204'): 110,
    ('A', '20261207'): 112,
    ('B', '20261202'): 50,
}


def close_for(code, date):
    return CLOSES.get((code, date))


class EntryTrackingTests(unittest.TestCase):
    def test_reconstruct_continuous_entry_and_same_day_is_idempotent(self):
        hist = {'days': {'20261201': ['A']}, 'stocks': {}}
        rows = [{'code': 'A', 'name': '示例'}]
        update_entry_tracking(hist, rows, '20261202', close_for)
        tracking = rows[0]['entryTracking']
        self.assertEqual(tracking['entryDate'], '2026-12-01')
        self.assertEqual(tracking['entryClose'], 100)
        self.assertEqual(tracking['currentClose'], 105)
        self.assertEqual(tracking['returnPct'], 5.0)
        self.assertTrue(tracking['historyLimited'])
        before = copy.deepcopy(tracking)
        update_entry_tracking(hist, rows, '20261202', close_for)
        self.assertEqual(rows[0]['entryTracking'], before)
        self.assertEqual(hist['days']['20261202'], ['A'])

    def test_exit_and_reentry_resets_entry_date(self):
        hist = {'days': {'20261201': ['A']}, 'stocks': {}}
        rows = [{'code': 'A'}]
        update_entry_tracking(hist, rows, '20261202', close_for)
        update_entry_tracking(hist, [], '20261204', close_for)
        self.assertNotIn('currentEntry', hist['stocks']['A'])
        update_entry_tracking(hist, rows, '20261207', close_for)
        tracking = rows[0]['entryTracking']
        self.assertEqual(tracking['entryDate'], '2026-12-07')
        self.assertEqual(tracking['entryClose'], 112)
        self.assertEqual(tracking['currentClose'], 112)
        self.assertEqual(tracking['returnPct'], 0.0)
        self.assertFalse(tracking['historyLimited'])

    def test_entry_close_is_frozen(self):
        hist = {'days': {'20261201': ['A']}, 'stocks': {
            'A': {'currentEntry': {'entryDate': '2026-12-01', 'entryClose': 99}}
        }}
        rows = [{'code': 'A'}]
        update_entry_tracking(hist, rows, '20261202', close_for)
        self.assertEqual(rows[0]['entryTracking']['entryClose'], 99)
        self.assertEqual(rows[0]['entryTracking']['returnPct'], 6.06)

    def test_missing_close_is_pending_not_fake_zero(self):
        hist = {'days': {}, 'stocks': {}}
        rows = [{'code': 'MISSING'}]
        update_entry_tracking(hist, rows, '20261202', close_for)
        tracking = rows[0]['entryTracking']
        self.assertEqual(tracking['status'], 'pending_entry_close')
        self.assertIsNone(tracking['entryClose'])
        self.assertIsNone(tracking['returnPct'])
        rows = [{'code': 'B'}]
        hist = {'days': {'20261202': ['B']}, 'stocks': {
            'B': {'currentEntry': {'entryDate': '2026-12-02', 'entryClose': 50}}
        }}
        update_entry_tracking(hist, rows, '20261203', close_for)
        self.assertEqual(rows[0]['entryTracking']['status'], 'pending_current_close')
        self.assertIsNone(rows[0]['entryTracking']['returnPct'])

    def test_cached_close_requires_exact_date(self):
        daily = {'A': [['20261201', 100, 101, 99, 123], ['2026-12-02', 105, 106, 104, 234]]}
        self.assertEqual(cached_close(daily, 'A', '20261202'), 105)
        self.assertIsNone(cached_close(daily, 'A', '20261203'))


if __name__ == '__main__':
    unittest.main(verbosity=2)
