# -*- coding: utf-8 -*-
"""第0步四层开窗的纯计算函数。

固定权重：估值40、债市与流动性25、ETF聪明钱20、冰点15。
本模块只处理ETF份额、两融、成交额和周RSI证据，不获取网络数据。
"""
from bisect import bisect_right
from datetime import datetime, timedelta


WINDOW_ETF_MAP = {
    '000016.SH': ['510050.SH'],
    '000300.SH': ['510300.SH', '510310.SH', '510330.SH', '159919.SZ'],
    '000510.SH': ['563360.SH', '159352.SZ', '159338.SZ', '512050.SH', '159361.SZ'],
    '000905.SH': ['510500.SH'],
    '000688.SH': ['588000.SH', '588080.SH'],
    '399673.SZ': ['159949.SZ'],
}


def _date(value):
    text = str(value or '')[:10]
    for fmt in ('%Y%m%d', '%Y-%m-%d'):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            pass
    return None


def _number(value):
    try:
        result = float(value)
        return result if result == result and abs(result) != float('inf') else None
    except (TypeError, ValueError):
        return None


def percentile_latest(values, window=250, minimum=120):
    """当前值在最近window个有效值中的弱百分位；只用当前及历史值。"""
    valid = [_number(x) for x in values]
    valid = [x for x in valid if x is not None]
    if len(valid) < minimum:
        return None
    sample = valid[-window:]
    return sum(x <= sample[-1] for x in sample) / len(sample) * 100


def _source(rows):
    """rows={date: value}或[(date,value)] → 排序日期、值。"""
    items = rows.items() if isinstance(rows, dict) else rows
    clean = []
    for date, value in items:
        d, v = str(date).replace('-', ''), _number(value)
        if len(d) == 8 and v is not None:
            clean.append((d, v))
    clean.sort()
    return [x[0] for x in clean], [x[1] for x in clean]


def _asof(dates, source_dates, source_values, targets=None):
    targets = list(targets or dates)
    result, actual = [], []
    for target in targets:
        pos = bisect_right(source_dates, target) - 1
        if pos >= 0:
            result.append(source_values[pos])
            actual.append(source_dates[pos])
        else:
            result.append(None)
            actual.append(None)
    return result, actual


def etf_change(index_dates, watch, codes, periods):
    """按指数交易日对齐份额；单只ETF只有首尾均有效才进入合计。"""
    if len(index_dates) <= periods:
        return {'changePct': None, 'date': None, 'validCount': 0, 'totalCount': len(codes)}
    current_date, previous_date = index_dates[-1], index_dates[-1 - periods]
    current_sum = previous_sum = 0.0
    actual_dates, valid = [], 0
    for code in codes:
        raw = watch.get(code) or {}
        share_rows = [(d, (v[0] if isinstance(v, (list, tuple)) and v else None))
                      for d, v in raw.items()]
        dates, values = _source(share_rows)
        current, current_actual = _asof(index_dates, dates, values, [current_date])
        previous, _ = _asof(index_dates, dates, values, [previous_date])
        if current[0] is not None and previous[0] is not None and previous[0] > 0:
            current_sum += current[0]
            previous_sum += previous[0]
            actual_dates.append(current_actual[0])
            valid += 1
    change = (current_sum / previous_sum - 1) * 100 if valid and previous_sum > 0 else None
    return {'changePct': change, 'date': min(actual_dates) if actual_dates else None,
            'validCount': valid, 'totalCount': len(codes)}


def margin_ice(index_dates, daily, reference):
    """融资余额20日变化的一年分位；对齐时额外滞后一自然日，避免T+1前视。"""
    source = []
    for row in daily or []:
        date = str(row.get('date') or '').replace('-', '')
        fin = _number(row.get('fin'))
        if len(date) == 8 and fin is not None and fin > 0:
            source.append((date, fin))
    dates, values = _source(source)
    if not dates or len(index_dates) < 21:
        return {'finIcePct': None, 'finChange20Pct': None, 'date': None, 'fresh': False}
    targets = [(datetime.strptime(d, '%Y%m%d') - timedelta(days=1)).strftime('%Y%m%d')
               for d in index_dates]
    aligned, actual = _asof(index_dates, dates, values, targets)
    changes = []
    for i in range(len(index_dates)):
        if i >= 20 and aligned[i] is not None and aligned[i - 20]:
            changes.append(aligned[i] / aligned[i - 20] - 1)
        else:
            changes.append(None)
    latest_date = actual[-1]
    ref = _date(reference)
    actual_date = _date(latest_date)
    fresh = bool(ref and actual_date and actual_date < ref and 0 <= (ref - actual_date).days <= 10)
    latest_change = changes[-1]
    return {
        'finIcePct': percentile_latest(changes) if fresh else None,
        'finChange20Pct': latest_change * 100 if fresh and latest_change is not None else None,
        'date': latest_date, 'fresh': fresh,
    }


def turnover_ice(rows, reference):
    """指数成交额20/120日均值比的一年分位；amount为第6列，旧5列缓存不伪造。"""
    rows = [r for r in rows or [] if r and str(r[0]) <= str(reference)]
    if not rows or rows[-1][0] != str(reference):
        return {'turnoverIcePct': None, 'turnoverRatio': None, 'date': rows[-1][0] if rows else None}
    ratios = []
    for i in range(len(rows)):
        if i < 119:
            ratios.append(None)
            continue
        amounts = [_number(r[5]) if len(r) > 5 else None for r in rows[i - 119:i + 1]]
        if any(x is None or x < 0 for x in amounts):
            ratios.append(None)
            continue
        mean20 = sum(amounts[-20:]) / 20
        mean120 = sum(amounts) / 120
        ratios.append(mean20 / mean120 if mean120 > 0 else None)
    ratio = ratios[-1]
    return {'turnoverIcePct': percentile_latest(ratios), 'turnoverRatio': ratio,
            'date': rows[-1][0]}


def build_market_evidence(observation_items, index_cache, etf_cache, margin_daily, reference):
    """生成六指数聪明钱与冰点分项；分数口径与研究脚本完全一致。"""
    reference = str(reference or '').replace('-', '')
    observations = {x.get('indexCode'): x for x in observation_items or []}
    output = {}
    for code, etfs in WINDOW_ETF_MAP.items():
        rows = [r for r in (index_cache.get(code) or []) if r and str(r[0]) <= reference]
        dates = [str(r[0]) for r in rows]
        index_fresh = bool(dates and dates[-1] == reference)
        etf5 = etf_change(dates, etf_cache, etfs, 5) if index_fresh else {}
        etf20 = etf_change(dates, etf_cache, etfs, 20) if index_fresh else {}
        etf5_pct, etf20_pct = etf5.get('changePct'), etf20.get('changePct')
        etf_date = etf20.get('date') or etf5.get('date')
        ref_date, share_date = _date(reference), _date(etf_date)
        shares_fresh = bool(ref_date and share_date and 0 <= (ref_date - share_date).days <= 10)
        if not shares_fresh:
            etf5_pct = etf20_pct = None
        price20_down = bool(index_fresh and len(rows) >= 21
                            and _number(rows[-1][1]) is not None and _number(rows[-21][1]) is not None
                            and rows[-1][1] < rows[-21][1])
        left_inflow = bool(etf5_pct is not None and etf5_pct > 0 and price20_down)
        smart = ((8 if etf5_pct is not None and etf5_pct > 0 else 0)
                 + (6 if etf20_pct is not None and etf20_pct > 0 else 0)
                 + (6 if left_inflow else 0))

        margin = margin_ice(dates, margin_daily, reference) if index_fresh else {}
        turnover = turnover_ice(rows, reference) if index_fresh else {}
        observation = observations.get(code) or {}
        rsi = _number(observation.get('dynamicWeeklyRsi6'))
        rsi_fresh = bool(observation.get('dynamicWeeklyFresh') and rsi is not None)
        fin_pct, turnover_pct = margin.get('finIcePct'), turnover.get('turnoverIcePct')
        ice = ((5 if fin_pct is not None and fin_pct <= 20 else 0)
               + (5 if turnover_pct is not None and turnover_pct <= 20 else 0)
               + (5 if rsi_fresh and rsi <= 20 else 0))
        output[code] = {
            'smartComponent': smart, 'iceComponent': ice,
            'etf5Pct': etf5_pct, 'etf20Pct': etf20_pct, 'etfDate': etf_date,
            'etfValidCount': max(etf5.get('validCount', 0), etf20.get('validCount', 0)),
            'etfTotalCount': len(etfs), 'price20Down': price20_down, 'leftInflow': left_inflow,
            'finIcePct': fin_pct, 'finChange20Pct': margin.get('finChange20Pct'),
            'finDate': margin.get('date'), 'finFresh': margin.get('fresh', False),
            'turnoverIcePct': turnover_pct, 'turnoverRatio': turnover.get('turnoverRatio'),
            'turnoverDate': turnover.get('date'),
            'weeklyRsi6': rsi if rsi_fresh else None,
            'factorReady': bool(etf20_pct is not None and fin_pct is not None and turnover_pct is not None),
            'indexFresh': index_fresh,
        }
    return output
