#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""第三步全局综合排序：只改展示顺序，不改入选、轨道或硬门槛。"""
from __future__ import annotations

import math


WEIGHTS = {
    'base': 55.0,
    'resonance': 15.0,
    'chip': 15.0,
    'money': 10.0,
    'clean': 5.0,
}
RULE = ('综合分=基础入选分55%+共振15%+筹码结论15%+资金确认10%+无瑕疵5%；'
        '基础入选分已含经典形态、轮动、ECI与底部验证。筹码缺失时剔除该项权重并重归一，'
        '不补中性分；只改变全局展示顺序，不改变入选、共振资格、排雷及近期60日新低硬门。')


def number(value):
    try:
        if value is None or isinstance(value, bool):
            return None
        result = float(value)
        return result if math.isfinite(result) else None
    except (TypeError, ValueError):
        return None


def money_confirmed(row):
    money = row.get('moneyConfirmation')
    if isinstance(money, dict) and isinstance(money.get('confirmed'), bool):
        return money['confirmed']
    return (number(row.get('mfDays')) or 0) >= 6


def composite_assessment(row):
    """返回0~100综合分及可审计拆解；缺基础分或筹码分时不伪造分数。"""
    admission = number(row.get('admissionScore'))
    classic = number(row.get('classicScore'))
    base = admission if admission is not None else classic
    chip = number((row.get('chipShadow') or {}).get('summaryScore'))
    raw = {
        'base': ('基础入选分', base),
        'resonance': ('共振', 100.0 if row.get('track') == 'reson' else 0.0),
        'chip': ('筹码结论', chip),
        'money': ('资金确认', 100.0 if money_confirmed(row) else 0.0),
        'clean': ('无瑕疵', 0.0 if row.get('defects') else 100.0),
    }
    available_weight = sum(WEIGHTS[key] for key, (_label, score) in raw.items() if score is not None)
    components = []
    weighted_total = 0.0
    for key, (label, score) in raw.items():
        available = score is not None and available_weight > 0
        effective_weight = WEIGHTS[key] * 100 / available_weight if available else 0.0
        contribution = score * effective_weight / 100 if available else None
        if contribution is not None:
            weighted_total += contribution
        components.append({
            'key': key,
            'label': label,
            'available': score is not None,
            'score': round(score, 2) if score is not None else None,
            'weight': WEIGHTS[key],
            'effectiveWeight': round(effective_weight, 2),
            'contribution': round(contribution, 2) if contribution is not None else None,
            'note': ('缺失，剔除该项权重后重归一' if score is None else
                     '优先采用admissionScore，缺失才用classicScore' if key == 'base' else
                     '使用chipShadow.summaryScore，不补50中性分' if key == 'chip' else ''),
        })
    return (round(weighted_total, 2) if available_weight > 0 else None), components


def apply_composite_ranking(rows, baseline_rank=None):
    """按综合分全局排序并写回所有行；同分以旧影子顺序保证稳定。"""
    baseline_rank = baseline_rank or {}
    for row in rows:
        score, components = composite_assessment(row)
        row['compositeScore'] = score
        row['compositeComponents'] = components
        row['compositeRule'] = RULE

    def sort_key(row):
        score = number(row.get('compositeScore'))
        classic = number(row.get('admissionScore'))
        if classic is None:
            classic = number(row.get('classicScore'))
        chip = number((row.get('chipShadow') or {}).get('summaryScore'))
        code = row.get('code') or ''
        return (
            1 if score is None else 0,
            -score if score is not None else 0,
            1 if row.get('defects') else 0,
            -classic if classic is not None else 0,
            -chip if chip is not None else 0,
            baseline_rank.get(code, 10 ** 9),
            code,
        )

    ordered = sorted(rows, key=sort_key)
    for rank, row in enumerate(ordered, 1):
        row['compositeRank'] = rank
    return ordered
