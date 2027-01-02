#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import unittest

from stock_ranking import apply_composite_ranking, composite_assessment


class CompositeScoreTests(unittest.TestCase):
    def test_weights_and_transparent_components(self):
        row = {
            'code': 'A', 'track': 'reson', 'admissionScore': 80,
            'chipShadow': {'summaryScore': 90},
            'moneyConfirmation': {'confirmed': False}, 'defects': [],
        }
        score, components = composite_assessment(row)
        self.assertEqual(score, 77.5)
        self.assertEqual([c['contribution'] for c in components], [44.0, 15.0, 13.5, 0.0, 5.0])
        self.assertEqual(sum(c['effectiveWeight'] for c in components), 100.0)

    def test_missing_chip_renormalizes_instead_of_adding_neutral_50(self):
        row = {
            'code': 'A', 'track': 'reson', 'admissionScore': 80,
            'chipShadow': {'summaryScore': None},
            'moneyConfirmation': {'confirmed': False}, 'defects': [],
        }
        score, components = composite_assessment(row)
        self.assertEqual(score, 75.29)
        chip = next(c for c in components if c['key'] == 'chip')
        self.assertFalse(chip['available'])
        self.assertIsNone(chip['score'])
        self.assertIsNone(chip['contribution'])
        self.assertEqual(chip['effectiveWeight'], 0.0)
        self.assertAlmostEqual(sum(c['effectiveWeight'] for c in components), 100.0)
        row['chipShadow']['summaryScore'] = 50
        self.assertNotEqual(composite_assessment(row)[0], score)

    def test_missing_base_is_not_fabricated(self):
        row = {'code': 'A', 'track': 'reserve', 'defects': ['示例瑕疵'],
               'moneyConfirmation': {'confirmed': False}}
        score, components = composite_assessment(row)
        self.assertEqual(score, 0.0)
        base = next(c for c in components if c['key'] == 'base')
        self.assertIsNone(base['score'])
        self.assertIsNone(base['contribution'])

    def test_global_rank_can_put_classic_observation_above_weaker_resonance(self):
        rows = [
            {'code': 'RESON', 'track': 'reson', 'admissionScore': 40,
             'chipShadow': {'summaryScore': 50}, 'moneyConfirmation': {'confirmed': False}, 'defects': []},
            {'code': 'CLASSIC', 'track': 'reserve', 'admissionScore': 95,
             'chipShadow': {'summaryScore': 90}, 'moneyConfirmation': {'confirmed': True}, 'defects': []},
        ]
        ordered = apply_composite_ranking(rows, baseline_rank={'RESON': 1, 'CLASSIC': 2})
        self.assertEqual([r['code'] for r in ordered], ['CLASSIC', 'RESON'])
        self.assertEqual([r['compositeRank'] for r in ordered], [1, 2])
        self.assertEqual(rows[0]['track'], 'reson')
        self.assertEqual(rows[0]['admissionScore'], 40)


if __name__ == '__main__':
    unittest.main(verbosity=2)
