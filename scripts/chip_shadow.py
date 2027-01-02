#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""第三步筹码集中度影子评分。

只改变同层展示顺序并保存新旧排名，不改变入围、经典形态分、共振资格或排雷。
所有历史输入按公告日/交易日截断；缺数据为中性，不作利空。
"""
from __future__ import annotations

import argparse
import json
import math
import os
import statistics
import time
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CACHE_PATH = ROOT / 'scripts/cache/chip_shadow_cache.json'
HISTORY_PATH = ROOT / 'scripts/cache/chip_shadow_history.json'
SOURCE = ('Tushare stk_holdernumber/top10_floatholders/daily_basic/'
          'block_trade/share_float/repurchase')
API_DELAY = float(os.environ.get('CHIP_API_DELAY', '0.35'))


def _date(value):
    if not value:
        return None
    text = str(value).replace('-', '')[:8]
    try:
        return datetime.strptime(text, '%Y%m%d')
    except ValueError:
        return None


def _iso(value):
    dt = _date(value)
    return dt.strftime('%Y-%m-%d') if dt else None


def _num(value):
    try:
        if value is None or isinstance(value, bool):
            return None
        number = float(value)
        return number if math.isfinite(number) else None
    except (TypeError, ValueError):
        return None


def _round(value, digits=2):
    number = _num(value)
    return round(number, digits) if number is not None else None


def _load(path, default):
    try:
        with open(path, encoding='utf-8') as handle:
            return json.load(handle)
    except (OSError, ValueError, TypeError):
        return default


def _save(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + '.tmp')
    with open(temporary, 'w', encoding='utf-8') as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2)
    os.replace(temporary, path)


def _records(frame):
    if frame is None:
        return []
    result = []
    for row in frame.to_dict('records'):
        clean = {}
        for key, value in row.items():
            clean[key] = None if _num(value) is None and isinstance(value, float) else value
        result.append(clean)
    return result


def _call(pro, api, retries=3, **kwargs):
    last_error = None
    for attempt in range(retries):
        try:
            time.sleep(API_DELAY)
            return _records(getattr(pro, api)(**kwargs))
        except Exception as exc:  # 单接口失败保留缓存，绝不把失败当成空数据。
            last_error = str(exc)[:240]
            if attempt + 1 < retries:
                time.sleep(2 ** attempt)
    raise RuntimeError(f'{api}: {last_error}')


def _fetch_stock(pro, code, as_of, previous):
    end = as_of.replace('-', '')
    start_2y = (_date(end) - timedelta(days=770)).strftime('%Y%m%d')
    start_1y = (_date(end) - timedelta(days=370)).strftime('%Y%m%d')
    queries = {
        'holders': ('stk_holdernumber', dict(ts_code=code, start_date=start_2y, end_date=end)),
        'top10': ('top10_floatholders', dict(ts_code=code)),
        'daily': ('daily_basic', dict(
            ts_code=code, start_date=start_2y, end_date=end,
            fields='ts_code,trade_date,close,total_share,float_share,free_share')),
        'blocks': ('block_trade', dict(ts_code=code, start_date=start_1y, end_date=end)),
        'floats': ('share_float', dict(ts_code=code, start_date=start_1y, end_date=end)),
        'repurchases': ('repurchase', dict(ts_code=code, start_date=start_1y, end_date=end)),
    }
    result = dict(previous or {})
    result.setdefault('errors', {})
    for key, (api, kwargs) in queries.items():
        try:
            result[key] = _call(pro, api, **kwargs)
            result['errors'].pop(key, None)
        except Exception as exc:
            result.setdefault(key, [])
            result['errors'][key] = str(exc)
    result['updatedAt'] = datetime.now().isoformat(timespec='seconds')
    return result


def _on_or_before(rows, date_key, target):
    eligible = [row for row in rows if _date(row.get(date_key)) and _date(row.get(date_key)) <= target]
    return max(eligible, key=lambda row: _date(row.get(date_key))) if eligible else None


def _holder_series(stock, as_of):
    end = _date(as_of)
    cutoff = end - timedelta(days=760)
    latest_by_end = {}
    for row in stock.get('holders') or []:
        ann, report = _date(row.get('ann_date')), _date(row.get('end_date'))
        holders = _num(row.get('holder_num'))
        if not ann or not report or ann > end or report > end or report < cutoff or not holders or holders <= 0:
            continue
        key = report.strftime('%Y%m%d')
        if key not in latest_by_end or ann > _date(latest_by_end[key]['ann_date']):
            latest_by_end[key] = row
    daily = sorted((row for row in stock.get('daily') or [] if _date(row.get('trade_date'))),
                   key=lambda row: _date(row.get('trade_date')))
    output = []
    for row in sorted(latest_by_end.values(), key=lambda item: (_date(item['end_date']), _date(item['ann_date']))):
        report = _date(row['end_date'])
        capital = _on_or_before(daily, 'trade_date', report) or {}
        free = _num(capital.get('free_share'))
        basis = 'free_share'
        if free is None or free <= 0:
            free = _num(capital.get('float_share'))
            basis = 'float_share_fallback'
        holders = _num(row['holder_num'])
        avg_free = free * 10000 / holders if free is not None and free > 0 else None
        output.append({
            'endDate': _iso(report), 'annDate': _iso(row['ann_date']),
            'holderNum': int(round(holders)), 'freeShareWan': _round(free, 4),
            'avgFreeShare': _round(avg_free, 2), 'capitalBasis': basis if free else 'missing',
        })
    return output, daily


def _theil_sen_annual_log(series, value_key):
    points = [(_date(row['endDate']), math.log(_num(row[value_key])))
              for row in series if _date(row.get('endDate')) and (_num(row.get(value_key)) or 0) > 0]
    slopes = []
    for index, (date_a, value_a) in enumerate(points):
        for date_b, value_b in points[index + 1:]:
            years = (date_b - date_a).days / 365.25
            if years > 0:
                slopes.append((value_b - value_a) / years)
    return statistics.median(slopes) if slopes else None


def _percentile(values, current):
    values = [value for value in values if _num(value) is not None]
    if not values or _num(current) is None:
        return None
    return round(100 * sum(value <= current for value in values) / len(values), 1)


def _latest_top10(stock, as_of):
    end = _date(as_of)
    grouped = {}
    for row in stock.get('top10') or []:
        ann, report = _date(row.get('ann_date')), _date(row.get('end_date'))
        if not ann or not report or ann > end or report > end:
            continue
        key = report.strftime('%Y%m%d')
        grouped.setdefault(key, []).append(row)
    periods = sorted(grouped)
    if not periods:
        return None, None, None, None
    def ratio(period):
        values = [_num(row.get('hold_float_ratio')) for row in grouped[period]]
        values = [value for value in values if value is not None]
        return sum(values) if values else None
    latest = periods[-1]
    latest_ratio = ratio(latest)
    previous_ratio = ratio(periods[-2]) if len(periods) > 1 else None
    change = latest_ratio - previous_ratio if latest_ratio is not None and previous_ratio is not None else None
    return _iso(latest), _round(latest_ratio, 3), _round(change, 3), grouped[latest]


def _block_assessment(stock, daily, holder_change, trend_score, top10_change,
                      holder_ann, top10_ann, as_of):
    end = _date(as_of)
    cutoff = end - timedelta(days=365)
    rows = [row for row in stock.get('blocks') or []
            if _date(row.get('trade_date')) and cutoff <= _date(row['trade_date']) <= end]
    close = {_iso(row.get('trade_date')): _num(row.get('close')) for row in daily}
    latest_capital = _on_or_before(daily, 'trade_date', end) or {}
    free = _num(latest_capital.get('free_share')) or _num(latest_capital.get('float_share'))
    volume = sum(_num(row.get('vol')) or 0 for row in rows)
    volume_ratio = 100 * volume / free if free and free > 0 else None
    discounts = []
    for row in rows:
        price, day_close = _num(row.get('price')), close.get(_iso(row.get('trade_date')))
        if price is not None and day_close:
            discounts.append((row, (price / day_close - 1) * 100))
    institutional = [row for row in rows if '机构专用' in str(row.get('buyer') or '')]
    latest_institutional = max((_date(row.get('trade_date')) for row in institutional), default=None)
    post_disclosure_confirmed = bool(latest_institutional and any(
        disclosure and disclosure >= latest_institutional
        for disclosure in (_date(holder_ann), _date(top10_ann))))
    high_discount = [row for row, discount in discounts if discount <= -8]
    high_volume = sum(_num(row.get('vol')) or 0 for row in high_discount)
    high_ratio = 100 * high_volume / free if free and free > 0 else None
    concentration_confirmed = trend_score >= 4 and holder_change is not None and holder_change <= 0
    positive = 0
    if (len(institutional) >= 2 and (volume_ratio or 0) >= 0.05
            and concentration_confirmed and post_disclosure_confirmed):
        positive = 1
        if (volume_ratio or 0) >= 0.2 and (top10_change or 0) >= 1:
            positive = 2
    negative = 0
    if high_discount and (high_ratio or 0) >= 0.2:
        negative = -1
        if len(high_discount) >= 3 or (high_ratio or 0) >= 1:
            negative = -2
        if (holder_change or 0) >= 10 and (top10_change or 0) < 0:
            negative = -3
    score = negative if negative else positive
    note = (f'近一年大宗{len(rows)}笔，机构专用买方{len(institutional)}笔，'
            f'成交/自由流通股本{_round(volume_ratio, 3) if volume_ratio is not None else "—"}%，'
            f'高折价{len(high_discount)}笔，后续披露确认={"是" if post_disclosure_confirmed else "否"}；'
            '席位不等于最终持有人，未获成交后的集中披露确认不加分')
    return score, {
        'count': len(rows), 'institutionalBuyerCount': len(institutional),
        'postDisclosureConfirmed': post_disclosure_confirmed,
        'volumeToFreeFloatPct': _round(volume_ratio, 4),
        'highDiscountCount': len(high_discount), 'highDiscountVolumePct': _round(high_ratio, 4),
        'minDiscountPct': _round(min(discount for _, discount in discounts), 2) if discounts else None,
        'note': note,
    }


def _capital_assessment(stock, daily, holder_change, top10_change, block_score, as_of):
    end = _date(as_of)
    cutoff = end - timedelta(days=365)
    rows = [row for row in daily if _date(row.get('trade_date')) and cutoff <= _date(row['trade_date']) <= end]
    events = []
    for previous, current in zip(rows, rows[1:]):
        total0, total1 = _num(previous.get('total_share')), _num(current.get('total_share'))
        free0 = _num(previous.get('free_share')) or _num(previous.get('float_share'))
        free1 = _num(current.get('free_share')) or _num(current.get('float_share'))
        total_pct = (total1 / total0 - 1) * 100 if total0 and total1 else 0
        free_pct = (free1 / free0 - 1) * 100 if free0 and free1 else 0
        if abs(total_pct) < 0.5 and abs(free_pct) < 0.5:
            continue
        close0, close1 = _num(previous.get('close')), _num(current.get('close'))
        mechanical = False
        if total0 and total1 and close0 and close1 and total_pct > 0:
            mechanical = abs((total1 / total0) * (close1 / close0) - 1) < 0.08
        kind = ('可能送转/除权机械变化，待公告核验' if mechanical else
                '总股本减少，待核验是否注销' if total_pct < -0.5 else
                '总股本增加，需区分融资与送转' if total_pct > 0.5 else
                '流通口径变化/可能解禁，不等于卖出')
        events.append({'date': _iso(current['trade_date']), 'kind': kind,
                       'totalShareChangePct': _round(total_pct, 3),
                       'freeShareChangePct': _round(free_pct, 3), 'score': 0})
    repurchase_positive = any('注销' in (str(row.get('proc') or '') + str(row.get('exp_date') or ''))
                              for row in stock.get('repurchases') or [])
    score = 1 if repurchase_positive else 0
    total_increase = sum((_num(event.get('totalShareChangePct')) or 0) for event in events)
    diffusion = (holder_change is not None and holder_change >= 10
                 and top10_change is not None and top10_change <= -1 and total_increase >= 5)
    if diffusion:
        score = -2
    deduplicated = False
    if score < 0 and block_score < 0:
        # 同一扩散证据只取较重负项，不在两个模块重复扣。
        score, block_score = 0, min(score, block_score)
        deduplicated = True
    note = ('近一年识别股本口径变化事件；送转/解禁先调口径不直接扣分，'
            '注销回购不当作二级市场吸筹；同一减持证据不重复扣分')
    return score, block_score, {
        'score': score, 'events': events[-20:], 'eventCount': len(events),
        'cancellationRepurchase': repurchase_positive, 'deduplicatedWithBlock': deduplicated,
        'note': note,
    }


def score_chip(code, stock, as_of, sector=None):
    """纯评分函数；输入必须已是缓存字典，不访问网络。"""
    series, daily = _holder_series(stock, as_of)
    count = len(series)
    span = (_date(series[-1]['endDate']) - _date(series[0]['endDate'])).days if count >= 2 else 0
    confidence = 'A' if count >= 6 and span >= 540 else ('B' if count >= 4 and span >= 300 else 'C')
    holder_change = ((series[-1]['holderNum'] / series[0]['holderNum'] - 1) * 100) if count >= 2 else None
    avg_values = [row['avgFreeShare'] for row in series if row.get('avgFreeShare') is not None]
    avg_latest = series[-1].get('avgFreeShare') if series else None
    avg_change = ((avg_latest / avg_values[0] - 1) * 100) if len(avg_values) >= 2 and avg_values[0] else None
    slope = _theil_sen_annual_log(series, 'holderNum')
    concentration_strength = -slope if slope is not None else None
    trend_score = (8 if concentration_strength is not None and concentration_strength >= 0.20 else
                   6 if concentration_strength is not None and concentration_strength >= 0.12 else
                   4 if concentration_strength is not None and concentration_strength >= 0.06 else
                   2 if concentration_strength is not None and concentration_strength >= 0.02 else
                   1 if concentration_strength is not None and concentration_strength > 0 else 0)
    own_percentile = _percentile(avg_values, avg_latest)
    level_score = (4 if own_percentile is not None and own_percentile >= 80 else
                   3 if own_percentile is not None and own_percentile >= 60 else
                   2 if own_percentile is not None and own_percentile >= 40 else
                   1 if own_percentile is not None and own_percentile >= 20 else 0)
    transitions = []
    for previous, current in zip(series, series[1:]):
        transitions.append(current['holderNum'] < previous['holderNum'])
    recent = transitions[-4:]
    persistence_score = 1 if len(recent) >= 3 and sum(recent) >= 3 else 0
    if count >= 6:
        midpoint = count // 2
        if statistics.median(row['holderNum'] for row in series[midpoint:]) < statistics.median(row['holderNum'] for row in series[:midpoint]):
            persistence_score += 1
    latest_change = ((series[-1]['holderNum'] / series[-2]['holderNum'] - 1) * 100) if count >= 2 else None
    if latest_change is not None and latest_change <= 5:
        persistence_score += 1
    top10_date, top10_ratio, top10_change, top10_rows = _latest_top10(stock, as_of)
    top10_ann = max((_date(row.get('ann_date')) for row in top10_rows or []), default=None)
    holder_ann = _date(series[-1]['annDate']) if series else None
    block_score, block = _block_assessment(
        stock, daily, latest_change, trend_score, top10_change, holder_ann, top10_ann, as_of)
    capital_score, block_score, capital = _capital_assessment(
        stock, daily, latest_change, top10_change, block_score, as_of)
    block['score'] = block_score
    total = trend_score + level_score + persistence_score + block_score + capital_score
    dispersion_capped = concentration_strength is not None and concentration_strength <= 0 and total > 0
    # 核心要求：两年账户趋势没有向下集中时，其他正证据不得把总分拉正。
    if concentration_strength is not None and concentration_strength <= 0:
        total = min(total, 0)
    total = max(-8, min(18, total))
    errors = {key: value for key, value in (stock.get('errors') or {}).items() if value}
    if errors and confidence == 'A':
        confidence = 'B'
    neutral = confidence == 'C'
    # 0~100结论分进入全局综合排序；原始分与旧影子排序保留作审计。
    summary_score = None if neutral else round(50 + (total / 18 * 50 if total >= 0 else total / 8 * 50))
    summary_label = ('样本不足' if neutral else
                     '高度集中' if summary_score >= 80 else
                     '偏集中' if summary_score >= 65 else
                     '温和集中' if summary_score > 50 else
                     '中性' if summary_score == 50 else
                     '偏扩散' if summary_score >= 35 else '明显扩散')
    result = {
        'shadow': True, 'admissionImpact': False, 'score': None if neutral else round(total, 1),
        'scoreForSort': 0 if neutral else round(total, 1),
        'summaryScore': summary_score, 'summaryLabel': summary_label,
        'summaryConclusion': ('样本不足，不给出结论分；综合排序剔除筹码权重并重归一' if neutral else
                              f'{summary_label}｜结论分{summary_score}/100；原始分{total:+g}，结论分纳入综合排序'),
        'status': 'insufficient' if neutral else ('partial' if confidence == 'B' else 'ready'),
        'confidence': confidence, 'trendScore': trend_score, 'levelScore': level_score,
        'persistenceScore': persistence_score, 'blockScore': block_score, 'capitalScore': capital_score,
        'dispersionCapped': dispersion_capped,
        'holderPoints': count, 'coverageDays': span, 'holderChangePct': _round(holder_change, 2),
        'latestHolderChangePct': _round(latest_change, 2),
        'annualHolderTrendPct': _round((math.exp(slope) - 1) * 100 if slope is not None else None, 2),
        'avgFreeShareChangePct': _round(avg_change, 2),
        'currentOwnPercentile': own_percentile, 'industryPercentile': None,
        'top10FloatRatioPct': top10_ratio, 'top10FloatChangePct': top10_change,
        'top10EndDate': top10_date,
        'holderEndDate': series[-1]['endDate'] if series else None,
        'holderAnnDate': series[-1]['annDate'] if series else None,
        'capitalAsOf': _iso(max((_date(row['trade_date']) for row in daily), default=None)),
        'blockAsOf': _iso(as_of) if not errors.get('blocks') else None,
        'block': block, 'capital': capital, 'holders': series[-12:],
        'qualityWarnings': list(errors.values()),
        'levelNote': '当前水平仅用个股自身历史分位；行业横截面尚未达到可信样本，不伪作行业排名',
        'note': ('样本不足，综合排序剔除筹码权重并重归一' if neutral else
                 ('两年账户趋势扩散，其他正项已封顶0；' if dispersion_capped else '')
                 + f'两年趋势{trend_score}/8 + 当前水平{level_score}/4 + 持续确认{persistence_score}/3 '
                 f'+ 大宗{block_score:+g} + 股本{capital_score:+g}；结论分纳入综合排序，不影响入围'),
        'source': SOURCE, 'sector': sector,
    }
    return result


def _step3(data):
    return next((step for step in (data.get('funnel') or {}).get('steps', [])
                 if step.get('key') == 'vcp'), None)


def update_chip_shadow(pro, data, as_of, classic_sort_key=None, track_rank=None,
                       cache_path=CACHE_PATH, history_path=HISTORY_PATH, allow_network=True):
    step = _step3(data)
    if not step:
        return None
    rows = list(step.get('rows') or [])
    vcp = data.get('vcpStocks') or {}
    bottom_rows = list(vcp.get('bottomShapeWatch') or [])
    if not rows and not bottom_rows:
        return None
    as_of = _iso(as_of) or _iso((data.get('funnel') or {}).get('trade_date'))
    cache = _load(cache_path, {'version': 1, 'stocks': {}})
    stocks = cache.setdefault('stocks', {})
    assessments = {}
    # 第三步与底部观察按代码合并采集；同一股票重叠时只请求、评分一次。
    targets = {}
    for row in rows + bottom_rows:
        code = row.get('code')
        if code:
            targets.setdefault(code, row)
    for code, row in targets.items():
        previous = stocks.get(code) or {}
        if pro is not None and allow_network:
            try:
                previous = _fetch_stock(pro, code, as_of, previous)
            except Exception as exc:
                previous = dict(previous)
                previous.setdefault('errors', {})['all'] = str(exc)[:240]
        stocks[code] = previous
        assessments[code] = score_chip(code, previous, as_of, row.get('sector'))
    if classic_sort_key is None:
        baseline = list(rows)
        baseline_key = lambda row: (baseline.index(row),)
    else:
        baseline_key = lambda row: classic_sort_key(row, track_rank)
        baseline = sorted(rows, key=baseline_key)
    baseline_rank = {row['code']: index + 1 for index, row in enumerate(baseline)}
    composites = {}
    for row in rows:
        chip = assessments[row['code']]
        classic = _num(row.get('classicScore'))
        admission = _num(row.get('admissionScore'))
        base_score = admission if admission is not None else classic
        # 以轮动调整后的入选分为基底；原经典形态分不变，缺数据不伪造分数。
        composites[row['code']] = (base_score + chip['scoreForSort']
                                   if base_score is not None and chip['score'] is not None else base_score)
    def shadow_key(row):
        if classic_sort_key is None:
            return (baseline_rank[row['code']],)
        composite = composites[row['code']]
        return classic_sort_key({**row, 'classicScore': composite,
                                 'admissionScore': composite}, track_rank)
    shadow = sorted(rows, key=shadow_key)
    shadow_rank = {row['code']: index + 1 for index, row in enumerate(shadow)}
    for row in rows:
        code = row['code']
        chip = dict(assessments[code])
        chip.update({
            'baselineRank': baseline_rank[code], 'shadowRank': shadow_rank[code],
            'rankDelta': baseline_rank[code] - shadow_rank[code],
            'shadowComposite': _round(composites[code], 2),
            'classicScoreUnchanged': row.get('classicScore'),
        })
        row['chipShadow'] = chip
        row['chipBaselineRank'] = baseline_rank[code]
        row['chipShadowRank'] = shadow_rank[code]
        row['chipRankDelta'] = chip['rankDelta']
    # 旧影子排名继续保留作审计；最终展示改为跨轨道、跨形态的全局综合排序。
    from stock_ranking import RULE as COMPOSITE_RULE, apply_composite_ranking
    composite = apply_composite_ranking(rows, baseline_rank=shadow_rank)
    step['rows'] = composite
    item_map = {}
    for key in ('items', 'patternCandidates', 'resonanceItems', 'observationItems'):
        for item in vcp.get(key) or []:
            if item.get('code') in assessments:
                item_map[item['code']] = item
    rows_by_code = {row['code']: row for row in rows}
    for code, item in item_map.items():
        row = rows_by_code.get(code)
        if row is None:
            continue
        for field in ('chipShadow', 'chipBaselineRank', 'chipShadowRank', 'chipRankDelta',
                      'compositeScore', 'compositeComponents', 'compositeRank', 'compositeRule'):
            item[field] = row.get(field)
    # 底部观察仅附结论，不参与综合排名，也不改变其纳入条件、经典分与原顺序。
    bottom_chips = {}
    for index, row in enumerate(bottom_rows):
        code = row['code']
        chip = dict(assessments[code])
        chip.update({
            'baselineRank': index + 1, 'shadowRank': index + 1, 'rankDelta': 0,
            'shadowComposite': None, 'classicScoreUnchanged': row.get('classicScore'),
        })
        row['chipShadow'] = chip
        bottom_chips[code] = chip
    for row in step.get('bottomShapeRows') or []:
        chip = bottom_chips.get(row.get('code'))
        if chip is not None:
            row['chipShadow'] = dict(chip)
    if vcp:
        vcp['resonanceItems'] = [item_map[row['code']] for row in composite
                                 if row.get('track') == 'reson' and row['code'] in item_map]
        vcp['observationItems'] = [item_map[row['code']] for row in composite
                                   if row.get('track') != 'reson' and row['code'] in item_map]
        history = _load(history_path, {'version': 1, 'startedAt': as_of, 'days': {}})
        history.setdefault('days', {})[as_of] = {
            row['code']: {
                'name': row.get('name'), 'track': row.get('track'),
                'classicScore': row.get('classicScore'), 'chipScore': row['chipShadow']['score'],
                'confidence': row['chipShadow']['confidence'],
                'baselineRank': row['chipBaselineRank'], 'shadowRank': row['chipShadowRank'],
                'rankDelta': row['chipRankDelta'],
                'compositeScore': row.get('compositeScore'), 'compositeRank': row.get('compositeRank'),
            } for row in composite
        }
        for old in sorted(history['days'])[:-45]:
            del history['days'][old]
        history['note'] = '每日保留原排序、筹码影子排序及全局综合排序，不记录任何入围资格变化。'
        _save(history_path, history)
        def coverage(chip_rows):
            return {
                'ready': sum(assessments[row['code']]['status'] == 'ready' for row in chip_rows),
                'partial': sum(assessments[row['code']]['status'] == 'partial' for row in chip_rows),
                'insufficient': sum(assessments[row['code']]['status'] == 'insufficient' for row in chip_rows),
            }
        counts = coverage(rows)
        bottom_counts = coverage(bottom_rows)
        meta = {
            'enabled': True, 'mode': 'shadow', 'tradeDate': as_of,
            'startedAt': history.get('startedAt') or as_of, 'trialTradingDays': len(history['days']),
            'coverage': counts, 'bottomCoverage': bottom_counts,
            'admissionChanged': False, 'classicScoreChanged': False,
            'resonanceChanged': False, 'bottomAdmissionChanged': False, 'bottomOrderChanged': False,
            'compositeRankingChanged': True, 'compositeRule': COMPOSITE_RULE,
            'source': SOURCE,
            'rule': ('两年股东户数稳健趋势0~8 + 自身户均自由流通股历史分位0~4 + 持续性0~3 '
                     '+ 大宗-3~+2 + 股本-5~+1；筹码结论分纳入全局综合排序。'
                     '不足6个披露点或覆盖不足时剔除筹码权重并重归一，不补中性分；'
                     '行业横截面未达可信样本，不参与本版评分。'),
        }
        vcp['chipShadow'] = meta
        vcp['compositeRanking'] = {
            'enabled': True, 'tradeDate': as_of, 'rule': COMPOSITE_RULE,
            'admissionChanged': False, 'resonanceChanged': False, 'hardGatesChanged': False,
        }
        vcp.setdefault('displayPolicy', {})['chipShadow'] = meta['rule']
        vcp['displayPolicy']['compositeRanking'] = COMPOSITE_RULE
        vcp['displayPolicy']['chipBottomWatch'] = '底部价格结构观察只展示同一筹码结论与证据，不改变纳入条件、经典形态分或原有顺序。'
        data.setdefault('dataSources', {})['chipShadow'] = {
            'source': SOURCE, 'lastUpdate': as_of, 'freq': '日更拉取，披露日更新实际分数',
            'note': '股东户数、十大流通股东、股本、大宗交易各自保留截至日；失败沿用缓存并降级，不伪造空数据。第三步与底部观察按代码去重采集。',
        }
    _save(cache_path, cache)
    print('  chipShadow: 第三步', len(rows), '只，底部观察', len(bottom_rows), '只，合并采集', len(targets), '只；',
          {key: sum(assessments[row['code']]['status'] == key for row in rows)
           for key in ('ready', 'partial', 'insufficient')})
    return assessments


def main():
    parser = argparse.ArgumentParser(description='单独回填/更新第三步筹码影子评分')
    parser.add_argument('--input', default=str(ROOT / 'src/data/fund_data.json'))
    parser.add_argument('--output', default=None)
    parser.add_argument('--mirror-public', action='store_true')
    parser.add_argument('--offline', action='store_true')
    args = parser.parse_args()
    with open(args.input, encoding='utf-8') as handle:
        data = json.load(handle)
    pro = None
    if not args.offline:
        import tushare as ts
        token = os.environ.get('TUSHARE_TOKEN', '')
        if not token:
            raise RuntimeError('需要 TUSHARE_TOKEN；也可使用 --offline 仅按缓存重算')
        pro = ts.pro_api(token)
    from update_data import _pattern_classic_sort_key
    as_of = (data.get('funnel') or {}).get('trade_date')
    update_chip_shadow(pro, data, as_of, _pattern_classic_sort_key,
                       {'reson': 0, 'cherry': 1, 'reserve': 2}, allow_network=not args.offline)
    output = args.output or args.input
    _save(output, data)
    if args.mirror_public:
        _save(ROOT / 'public/fund_data.json', data)
    print('saved', output)


if __name__ == '__main__':
    main()
