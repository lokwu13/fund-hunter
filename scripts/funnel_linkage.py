#!/usr/bin/env python3
"""第2步板块与第3步个股的统一 ECI / 底部积聚联动。

只生成解释、验证与排序分，不改变形态识别、共振资格或排雷硬门。
"""
import math


ALIGNED_ECI_MODEL = 'sector_universe_eci_v1'
STOCK_LINKAGE_MODEL = 'stock_sector_eci_bottom_v1'
EARLY_SCAN_STATUSES = {'吸筹中', '低位关注'}


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def _history_series(hist, name):
    """与 update_data 口径一致：同名时优先真实行业，不拿概念资金覆盖行业。"""
    rows = []
    for date in sorted((hist or {}).get('days') or {}):
        day = hist['days'][date]
        sector = (day.get('sectors') or {}).get(name)
        if sector is None:
            sector = (day.get('concepts') or {}).get(name)
        if sector is None:
            continue
        net, ret, amt = (_number(sector.get(k)) for k in ('net', 'ret', 'amt'))
        if net is None or ret is None or amt is None:
            continue
        rows.append((date, net, ret, amt))
    return rows


def _cv(values):
    if len(values) < 2:
        return 0.0
    mean = sum(values) / len(values)
    if mean <= 0:
        return 0.0
    variance = sum((x - mean) ** 2 for x in values) / len(values)
    return variance ** 0.5 / mean


def _pct_rank(values, value):
    if not values:
        return 0.5
    return sum(1 for x in values if x <= value) / len(values)


def _sign(value):
    return 1 if value > 0 else (-1 if value < 0 else 0)


def aligned_eci_delta(eci):
    """ECI 50 为 Pivot，线性换算到 [-6,+6]；缺数据返回 None。"""
    score = _number(eci)
    if score is None:
        return None
    return round(max(-6.0, min(6.0, (score - 50.0) / 5.0)), 1)


def build_aligned_eci(hist, sector_universe, sector_types, eci_data, sector_to_l1):
    """给第2步同一行业/大概念目录计算可比 ECI，原31个一级行业表保持不变。"""
    universe = sector_universe or {}
    names = list(dict.fromkeys((universe.get('industries') or []) + (universe.get('concepts') or [])))
    parent_eci = {x.get('sector'): _number(x.get('eci'))
                  for x in (eci_data or {}).get('sectors') or [] if x.get('sector')}
    raw = {}
    series_map = {}
    for name in names:
        rows = _history_series(hist, name)
        series_map[name] = rows
        if len(rows) < 40:
            continue
        amts60 = [r[3] for r in rows[-60:]]
        amts20 = amts60[-20:]
        nets20 = [r[1] for r in rows[-20:]]
        rets20 = [r[2] for r in rows[-20:]]
        rets5 = rets20[-5:]
        amt20 = sum(amts20)
        if amt20 <= 0:
            continue
        positive = sum(1 for x in rets20 if x > 0)
        negative = sum(1 for x in rets20 if x < 0)
        raw[name] = {
            'conv': _cv(amts60) - _cv(amts20),
            'fund': sum(nets20) / amt20,
            'sync': max(positive, negative) / 20.0,
            'ret5': sum(rets5),
            'align': sum(1 for x in rets5 if x and _sign(x) == _sign(sum(rets20))) / 5.0,
            'act': _pct_rank(amts60, sum(amts60[-5:]) / 5.0),
        }

    dates = sorted((hist or {}).get('days') or {})
    latest = dates[-1] if dates else ''
    trade_date = f'{latest[:4]}-{latest[4:6]}-{latest[6:]}' if len(latest) == 8 else latest
    reference_date = str(universe.get('referenceDate') or '')
    stale = bool(reference_date and trade_date and reference_date.replace('-', '') != trade_date.replace('-', ''))
    if stale:
        # 日更中途或本地旧缓存不得为当天个股提供伪新鲜的横截面分。
        raw = {}

    # 横截面太少或日期不一致时不制造“全员高分”；全部保留目录但标待核验。
    scored = {}
    if len(raw) >= 3:
        conv_values = [v['conv'] for v in raw.values()]
        fund_values = [v['fund'] for v in raw.values()]
        ret5_values = [abs(v['ret5']) for v in raw.values()]
        for name, value in raw.items():
            vol = _pct_rank(conv_values, value['conv']) * 15.0
            fund = _pct_rank(fund_values, value['fund']) * 15.0
            trend = value['sync'] * 15.0
            momentum = (0.6 * value['align'] + 0.4 * _pct_rank(ret5_values, abs(value['ret5']))) * 15.0
            activity = value['act'] * 15.0
            policy = 7.5
            eci = round((vol + fund + trend + momentum + activity + policy) / 90.0 * 100.0, 1)
            scored[name] = {
                'eci': eci,
                'volConvergence': round(vol, 1), 'fundConcentration': round(fund, 1),
                'trendSync': round(trend, 1), 'consistencyMomentum': round(momentum, 1),
                'activity': round(activity, 1), 'policy': policy,
            }

    items = []
    for name in names:
        sector_type = (sector_types or {}).get(name) or '行业'
        parent = (sector_to_l1 or {}).get(name) if sector_type == '行业' else None
        rows = series_map.get(name) or []
        item = {
            'sector': name, 'sectorType': sector_type, 'parent': parent,
            'parentEci': parent_eci.get(parent),
            'sampleDays': len(rows), 'status': 'ready' if name in scored else 'pending',
            'eci': None, 'adjustment': None,
            **scored.get(name, {}),
        }
        item['adjustment'] = aligned_eci_delta(item.get('eci'))
        items.append(item)
    industry_names = set(universe.get('industries') or [])
    concept_names = set(universe.get('concepts') or [])
    block = {
        'trade_date': trade_date, 'expectedDate': reference_date or trade_date,
        'stale': stale, 'model': ALIGNED_ECI_MODEL, 'items': items,
        'coverage': {
            'industryReady': sum(1 for x in items if x['sector'] in industry_names and x['status'] == 'ready'),
            'industryTotal': len(industry_names),
            'conceptReady': sum(1 for x in items if x['sector'] in concept_names and x['status'] == 'ready'),
            'conceptTotal': len(concept_names),
        },
        'note': ('第2步同池ECI：行业与大概念使用各自真实资金历史，横截面六维折算百分制；'
                 '一级母行业原ECI保留作旁证。50为联动 Pivot，换算[-6,+6]；'
                 '历史不足40日、有效横截面不足3个或历史日期与资金榜不一致时待核验，不补中性分。'),
    }
    return block, {x['sector']: x for x in items}


def _industry_eci_evidence(industry, eci_map):
    item = (eci_map or {}).get(industry) or {}
    direct = _number(item.get('eci'))
    if direct is not None:
        return {'sector': industry, 'sectorType': '行业', 'eci': direct,
                'delta': aligned_eci_delta(direct), 'source': ALIGNED_ECI_MODEL,
                'parent': item.get('parent'), 'parentEci': item.get('parentEci')}
    parent_score = _number(item.get('parentEci'))
    if parent_score is not None:
        return {'sector': industry, 'sectorType': '行业', 'eci': parent_score,
                'delta': aligned_eci_delta(parent_score), 'source': 'parent_eci_fallback',
                'parent': item.get('parent'), 'parentEci': parent_score}
    return None


def assess_stock_linkage(industry, concepts, eci_map, bottom_map, classic_score=None, rotation_penalty=0):
    """行业60%＋最强概念40%；底部只取最高档。任何一项都不改变入选资格。"""
    industry_evidence = _industry_eci_evidence(industry, eci_map)
    concept_rows = []
    for name in dict.fromkeys(x for x in (concepts or []) if x):
        item = (eci_map or {}).get(name) or {}
        score = _number(item.get('eci'))
        if score is None:
            continue
        concept_rows.append({'sector': name, 'sectorType': '概念', 'eci': score,
                             'delta': aligned_eci_delta(score), 'source': ALIGNED_ECI_MODEL})
    concept_rows.sort(key=lambda x: (-abs(x['delta']), -x['eci'], x['sector']))
    concept_evidence = concept_rows[0] if concept_rows else None

    contributions = []
    if industry_evidence:
        contributions.append(industry_evidence['delta'] * 0.6)
    if concept_evidence:
        contributions.append(concept_evidence['delta'] * 0.4)
    eci_score = round(max(-6.0, min(6.0, sum(contributions))), 1) if contributions else None

    bottom_rows = []
    for name in dict.fromkeys(x for x in [industry] + list(concepts or []) if x):
        item = (bottom_map or {}).get(name)
        if not item:
            continue
        both = bool(item.get('both') or (item.get('hit30') and item.get('hit60')))
        bonus = 4 if both else 2
        bottom_rows.append({'sector': name, 'sectorType': item.get('sectorType') or '行业',
                            'both': both, 'hit30': item.get('hit30'), 'hit60': item.get('hit60'),
                            'bonus': bonus, 'streakDays': item.get('streakDays')})
    bottom_rows.sort(key=lambda x: (-x['bonus'], -(x['streakDays'] or 0), x['sector']))
    bottom = bottom_rows[0] if bottom_rows else None
    bottom_score = bottom['bonus'] if bottom else 0

    classic = _number(classic_score)
    rotation = _number(rotation_penalty) or 0.0
    pre_link = max(0.0, round(classic - rotation, 2)) if classic is not None else None
    admission = (max(0.0, min(100.0, round(pre_link + (eci_score or 0.0) + bottom_score, 2)))
                 if pre_link is not None else None)
    evidence = {
        'model': STOCK_LINKAGE_MODEL,
        'industry': industry_evidence,
        'concept': concept_evidence,
        'evaluatedConcepts': concept_rows,
        'conceptStatus': ('ready' if concept_evidence else 'pending' if concepts else 'no_membership'),
        'bottom': bottom,
        'bottomCandidates': bottom_rows,
        'scoreAvailable': eci_score is not None,
        'rule': ('行业ECI偏离50的分值×60%＋最强概念偏离分值×40%，合计限制[-6,+6]；'
                 '概念只取绝对偏离最强一项，不叠加。底部30/60日单档+2、双档+4，多板块只取最高档；'
                 '只改验证与排序，不修改形态、共振、资金完整性和排雷资格。'),
    }
    return {
        'preLinkAdmissionScore': pre_link, 'admissionScore': admission,
        'eciLinkScore': eci_score, 'bottomValidationScore': bottom_score,
        'linkageEvidence': evidence,
    }
