#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""四层开窗模型的债息25分：纯计分、逐字段新鲜度，不使用前端文字评分。"""
import csv
from datetime import datetime
from pathlib import Path

FRESH_DAYS = 10
OMO_HISTORY_PATH = Path(__file__).resolve().parent / 'data' / 'omo_weekly_net_wind.csv'


def as_float(value):
    try:
        number = float(value)
        return number if number == number and abs(number) != float('inf') else None
    except (TypeError, ValueError):
        return None


def as_date(value):
    text = str(value or '')[:10]
    for fmt in ('%Y-%m-%d', '%Y%m%d'):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            pass
    return None


def date_text(value):
    date = as_date(value)
    return date.strftime('%Y-%m-%d') if date else None


def fresh(value, reference):
    date, ref = as_date(value), as_date(reference)
    if not date or not ref:
        return False
    return 0 <= (ref - date).days <= FRESH_DAYS


def clamp(value, low=-5, high=5):
    return max(low, min(high, value))


def sub_months(value, months=1):
    date = as_date(value)
    if not date:
        return None
    year, month = date.year, date.month - months
    while month <= 0:
        year, month = year - 1, month + 12
    days = [31, 29 if year % 4 == 0 and (year % 100 != 0 or year % 400 == 0) else 28,
            31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    return date.replace(year=year, month=month, day=min(date.day, days[month - 1]))


def load_omo_history():
    if not OMO_HISTORY_PATH.exists():
        return []
    with OMO_HISTORY_PATH.open('r', encoding='utf-8-sig', newline='') as handle:
        return list(csv.DictReader(handle))


def omo_four_weeks(rows, reference):
    ref = as_date(reference)
    usable = []
    for row in rows or []:
        date, value = as_date(row.get('date')), as_float(row.get('value'))
        if ref and date and date <= ref and value is not None:
            usable.append((date, value, row))
    usable.sort(key=lambda item: item[0])
    if len(usable) < 4 or not fresh(usable[-1][0], ref):
        return {'score': 0, 'fresh': False, 'date': date_text(usable[-1][0]) if usable else None,
                'sum': None, 'observations': len(usable[-4:]),
                'reason': 'OMO最近4周合计缺少独立日期、样本不足或已陈旧，修正0分'}
    selected = usable[-4:]
    total = round(sum(item[1] for item in selected), 2)
    score = 2 if total > 0 else -2 if total < 0 else 0
    latest = selected[-1]
    source = latest[2].get('source') or '公开市场操作周度净投放'
    return {'score': score, 'fresh': True, 'date': date_text(latest[0]), 'sum': total,
            'observations': 4, 'source': source,
            'reason': f'OMO最近4周合计{total:+.0f}亿元，修正{score:+d}分（截至{date_text(latest[0])}）'}


def calculate(data, reference=None, omo_rows=None):
    """返回原始修正[-15,+15]及映射分[0,25]；每条通道独立截断至±5。"""
    bond = data.get('bondData') or {}
    reference = (reference or ((data.get('broadObservation') or {}).get('tradeDate'))
                 or (data.get('funnel') or {}).get('trade_date'))
    stats = bond.get('stats') or {}
    latest = stats.get('latest') or {}
    cn_date = latest.get('date')
    cn_y10 = as_float(latest.get('y10'))
    cn_change = as_float((stats.get('1m_change') or {}).get('y10'))
    cn_fresh = fresh(cn_date, reference)
    trend_fresh = cn_fresh and cn_change is not None
    level_fresh = cn_fresh and cn_y10 is not None
    trend_score = (3 if cn_change <= -10 else -3 if cn_change >= 10 else 0) if trend_fresh else 0
    level_score = (2 if cn_y10 < 2.0 else 1 if cn_y10 < 2.5 else 0 if cn_y10 < 3.0 else -1) if level_fresh else 0
    bond_score = clamp(trend_score + level_score)
    bond_reason = (f"中债10Y近1月{cn_change:+.1f}bp（{trend_score:+d}），水位{cn_y10:.3f}%（{level_score:+d}），"
                   f"国内债市{bond_score:+d}分（{date_text(cn_date)}）"
                   if trend_fresh and level_fresh else '中债10Y趋势或水位缺失、陈旧，已有有效子项计分，其余0分')
    bond_subitems = [
        {'key': 'cnTrend', 'label': '中债10Y近1月', 'score': trend_score, 'fresh': trend_fresh,
         'date': date_text(cn_date), 'change1mBp': cn_change},
        {'key': 'cnLevel', 'label': '中债10Y水位', 'score': level_score, 'fresh': level_fresh,
         'date': date_text(cn_date), 'value': cn_y10},
    ]

    tools = bond.get('liquidityTools') or {}
    dr007, policy = as_float(tools.get('dr007')), as_float(tools.get('policyRate'))
    dr_date, policy_date = tools.get('dr007Date'), tools.get('policyRateDate')
    dr_fresh = (fresh(dr_date, reference) and fresh(policy_date, reference)
                and tools.get('policyRateValid') is not False and dr007 is not None and policy is not None)
    dr_spread = dr007 - policy if dr_fresh else None
    dr_score = (3 if dr_spread <= -0.05 else -3 if dr_spread >= 0.05 else 0) if dr_fresh else 0
    dr_reason = (f"DR007-政策利率{dr_spread:+.2f}pct，修正{dr_score:+d}分"
                 f"（DR007 {date_text(dr_date)}；政策利率 {date_text(policy_date)}）" if dr_fresh
                 else 'DR007或政策利率缺少独立日期、已陈旧或锚点失效，修正0分')
    if omo_rows is not None:
        omo_source = omo_rows
    elif 'omoWeekly' in tools:
        omo_source = tools.get('omoWeekly') or []
    else:
        omo_source = load_omo_history()
    omo = omo_four_weeks(omo_source, reference)
    domestic_score = clamp(dr_score + omo['score'])
    domestic_reason = f"{dr_reason}；{omo['reason']}；国内流动性通道{domestic_score:+d}分"
    domestic_subitems = [
        {'key': 'drPolicy', 'label': 'DR007-政策利率', 'score': dr_score, 'fresh': dr_fresh,
         'date': date_text(dr_date), 'policyDate': date_text(policy_date), 'spread': dr_spread,
         'reason': dr_reason},
        {'key': 'omo4w', 'label': 'OMO最近4周', **omo},
    ]

    us = bond.get('us') or {}
    us_latest = us.get('latest') or {}
    us_date, us_y10 = us_latest.get('date'), as_float(us_latest.get('y10'))
    us_history = sorted(us.get('history') or [], key=lambda row: row.get('date') or '')
    target = sub_months(us_date)
    candidates = []
    for row in us_history:
        date, value = as_date(row.get('date')), as_float(row.get('y10'))
        if date and value is not None and target and as_date(us_date) and date <= as_date(us_date):
            candidates.append((abs((date - target).days), date, value))
    previous = min(candidates, key=lambda item: item[0]) if candidates else None
    us_fresh = fresh(us_date, reference)
    us_change_fresh = us_fresh and us_y10 is not None and previous is not None
    us_change = round((us_y10 - previous[2]) * 100, 1) if us_change_fresh else None
    us_score = (3 if us_change <= -10 else -3 if us_change >= 10 else 0) if us_change_fresh else 0
    spread_fresh = us_fresh and cn_fresh and us_y10 is not None and cn_y10 is not None
    us_cn_spread = round(us_y10 - cn_y10, 4) if spread_fresh else None
    spread_score = (-2 if us_cn_spread > 2.5 else -1 if us_cn_spread > 1.5 else 0
                    if us_cn_spread > 0.5 else 1) if spread_fresh else 0
    overseas_score = clamp(us_score + spread_score)
    overseas_reason = (f"美国10Y近1月{us_change:+.1f}bp（{us_score:+d}），美中10Y利差{us_cn_spread:+.2f}pct"
                       f"（{spread_score:+d}），海外利率通道{overseas_score:+d}分"
                       if us_change_fresh and spread_fresh else '美国10Y或中美利差缺失、陈旧，已有有效子项计分，其余0分')
    overseas_subitems = [
        {'key': 'usTrend', 'label': '美债10Y近1月', 'score': us_score, 'fresh': us_change_fresh,
         'date': date_text(us_date), 'previousDate': date_text(previous[1]) if previous else None,
         'change1mBp': us_change},
        {'key': 'usCnSpread', 'label': '美中10Y利差', 'score': spread_score, 'fresh': spread_fresh,
         'date': date_text(us_date), 'cnDate': date_text(cn_date), 'spread': us_cn_spread},
    ]

    items = [
        {'key': 'bond', 'label': '国内债市', 'score': bond_score, 'fresh': trend_fresh or level_fresh,
         'date': date_text(cn_date), 'reason': bond_reason, 'subitems': bond_subitems},
        {'key': 'domestic', 'label': '国内流动性', 'score': domestic_score, 'fresh': dr_fresh or omo['fresh'],
         'date': date_text(dr_date), 'reason': domestic_reason, 'spread': dr_spread,
         'subitems': domestic_subitems},
        {'key': 'overseas', 'label': '海外利率', 'score': overseas_score,
         'fresh': us_change_fresh or spread_fresh, 'date': date_text(us_date),
         'reason': overseas_reason, 'change1mBp': us_change, 'usCnSpread': us_cn_spread,
         'subitems': overseas_subitems},
    ]
    total = int(sum(item['score'] for item in items))
    component = round(clamp(12.5 + total * (12.5 / 15), 0, 25), 1)
    return {
        'items': items, 'total': total, 'maxAbsEach': 5, 'component': component,
        'summary': (f"债市与流动性{component:.1f}/25分（原始修正{total:+d}：国内债市{bond_score:+d}/"
                    f"国内流动性{domestic_score:+d}/海外利率{overseas_score:+d}）"),
        'rule': ('国内债市（中债10Y趋势+水位）、国内流动性（DR007政策利差+OMO最近4周）、'
                 '海外利率（美债10Y趋势+美中利差）各限±5分，合计映射0—25分；'
                 '同一利率不重复计分，各字段独立核验日期，距本批超过10天、缺失或政策锚失效即0分。'),
        'dataNote': ('中债/美债由日更接口参与计算；DR007与OMO须各有独立新鲜日期。'
                     '随包OMO为Wind M0061614研究种子，未接入GitHub自动刷新，过期自动归零。'),
    }
