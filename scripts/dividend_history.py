# -*- coding: utf-8 -*-
"""长期现金分红资格：纯计算、可复算，不访问 API、不读写生产数据。"""
import math


DIVIDEND_HISTORY_YEARS = 5
DIVIDEND_HISTORY_FIELDS = (
    'ts_code,end_date,ann_date,imp_ann_date,div_proc,cash_div,cash_div_tax,ex_date,pay_date'
)
DIVIDEND_HISTORY_SOURCE = 'Tushare dividend（div_proc=实施；cash_div_tax优先、 cash_div兜底）'


def _date(value):
    if value is None:
        return None
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        value = int(value) if value.is_integer() else value
    text = str(value).strip().replace('-', '')
    return text[:8] if len(text) >= 8 and text[:8].isdigit() else None


def _number(value):
    if value is None:
        return None
    try:
        number = float(value)
        return number if math.isfinite(number) else None
    except (TypeError, ValueError):
        return None


def normalize_dividend_rows(rows):
    """把 DataFrame.to_dict('records') 等输入转为可安全写入 JSON 的有限字段。"""
    normalized = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        item = {'ts_code': str(row.get('ts_code') or '').upper(),
                'div_proc': str(row.get('div_proc') or '').strip()}
        for key in ('end_date', 'ann_date', 'imp_ann_date', 'ex_date', 'pay_date'):
            item[key] = _date(row.get(key))
        for key in ('cash_div', 'cash_div_tax'):
            item[key] = _number(row.get(key))
        normalized.append(item)
    return normalized


def dividend_history_evidence(rows, trade_date, required_years=DIVIDEND_HISTORY_YEARS):
    """最近N个完整会计年度每年至少一笔已实施现金分红；同年季度/年度分红只算一年。"""
    effective = _date(trade_date)
    if not effective or required_years < 1:
        raise ValueError('有效交易日和分红年数不能为空')
    latest_completed_year = int(effective[:4]) - 1
    required = list(range(latest_completed_year - required_years + 1, latest_completed_year + 1))
    required_set = set(required)
    matched = {}
    all_implemented_years = set()
    for row in normalize_dividend_rows(rows):
        if row['div_proc'] != '实施':
            continue
        announcement = row.get('ann_date') or row.get('imp_ann_date')
        implementation = row.get('imp_ann_date') or row.get('ex_date') or row.get('pay_date')
        if (announcement and announcement > effective) or (implementation and implementation > effective):
            continue
        if not announcement and not implementation:
            continue
        cash = row.get('cash_div_tax')
        if cash is None or cash <= 0:
            cash = row.get('cash_div')
        if cash is None or cash <= 0 or not row.get('end_date'):
            continue
        year = int(row['end_date'][:4])
        all_implemented_years.add(year)
        if year in required_set:
            matched.setdefault(year, 0)
            matched[year] += 1
    years = sorted(matched)
    missing = [year for year in required if year not in matched]
    qualified = not missing
    period = f'{required[0]}–{required[-1]}'
    if qualified:
        reason = f'{period}连续{required_years}个完整会计年度均有已实施现金分红；同年多次分红合并计1年'
    elif years:
        reason = f'{period}仅{years}年有已实施现金分红，缺少{missing}年；不属连续长期分红'
    else:
        reason = f'{period}未核验到已实施现金分红；季度突击分红、预案或历史缺失均不放行'
    return {
        'qualified': qualified,
        'requiredYears': required,
        'dividendYears': years,
        'dividendYearCount': len(years),
        'missingYears': missing,
        'cashDividendEventCount': sum(matched.values()),
        'latestImplementedYear': max(all_implemented_years) if all_implemented_years else None,
        'evidenceDate': effective,
        'label': f'连续分红{required_years}年（{period}）' if qualified else f'连续分红不足（{len(years)}/{required_years}年）',
        'reason': reason,
        'source': DIVIDEND_HISTORY_SOURCE,
    }
