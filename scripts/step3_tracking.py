#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""第三步本轮连续入选与未复权收盘收益追踪（纯函数，无网络）。"""
from __future__ import annotations

import math


def normalize_date(value):
    text = str(value or '').replace('-', '')[:8]
    if len(text) != 8 or not text.isdigit():
        return ''
    return text


def iso_date(value):
    text = normalize_date(value)
    return f'{text[:4]}-{text[4:6]}-{text[6:]}' if text else None


def valid_close(value):
    try:
        if value is None or isinstance(value, bool):
            return None
        result = float(value)
        return result if math.isfinite(result) and result > 0 else None
    except (TypeError, ValueError):
        return None


def cached_close(stock_daily, code, date):
    """vcp_cache.stock_daily 行形为[date, close, high, low, vol]，只接受精确日期。"""
    target = normalize_date(date)
    for row in (stock_daily or {}).get(code) or []:
        if isinstance(row, (list, tuple)) and len(row) >= 2 and normalize_date(row[0]) == target:
            close = valid_close(row[1])
            if close is not None:
                return close
    return None


def _entry_record(entry_date, entry_close, current_date, current_close,
                  trading_days, history_limited=False):
    entry_close = valid_close(entry_close)
    current_close = valid_close(current_close)
    if entry_close is None:
        status = 'pending_entry_close'
    elif current_close is None:
        status = 'pending_current_close'
    else:
        status = 'ready'
    return_pct = round((current_close / entry_close - 1) * 100, 2) if status == 'ready' else None
    return {
        'entryDate': iso_date(entry_date),
        'entryClose': round(entry_close, 2) if entry_close is not None else None,
        'currentDate': iso_date(current_date),
        'currentClose': round(current_close, 2) if current_close is not None else None,
        'returnPct': return_pct,
        'tradingDays': trading_days,
        'status': status,
        'historyLimited': bool(history_limited),
        'priceBasis': '未复权实际收盘价；不含分红、手续费和滑点；入选价冻结，最新价须等于本期完整交易日',
    }


def update_entry_tracking(hist, rows, trade_date, close_for):
    """更新days与currentEntry；同日幂等，退出后重进重置本轮入选日。

    close_for(code, YYYYMMDD) 只返回该精确日期的真实未复权收盘，不确定时返回None。
    """
    td = normalize_date(trade_date)
    if not td:
        return []
    days = hist.setdefault('days', {})
    meta = hist.setdefault('stocks', {})
    previous_days = sorted(d for d in days if normalize_date(d) < td)
    previous_day = previous_days[-1] if previous_days else None
    previous_codes = set(days.get(previous_day) or []) if previous_day else set()
    current_codes = sorted({row.get('code') for row in rows if row.get('code')})
    days[td] = current_codes
    records = {}
    for row in rows:
        code = row.get('code')
        if not code:
            continue
        stock_meta = meta.setdefault(code, {'name': row.get('name'), 'sector': row.get('sector')})
        stock_meta['name'] = stock_meta.get('name') or row.get('name')
        stock_meta['sector'] = stock_meta.get('sector') or row.get('sector')
        old = stock_meta.get('currentEntry') or {}
        old_date = normalize_date(old.get('entryDate'))
        continued = code in previous_codes
        history_limited = False
        if continued and old_date and old_date <= td:
            entry_date = old_date
            history_limited = bool(old.get('historyLimited'))
        elif continued:
            # 旧缓存没有currentEntry时，只沿连续记录还原，绝不取数月前first入选日。
            run = []
            for day in reversed(previous_days):
                if code not in (days.get(day) or []):
                    break
                run.append(normalize_date(day))
            entry_date = min(run) if run else td
            history_limited = True
        else:
            entry_date = td
        old_entry_close = valid_close(old.get('entryClose')) if old_date == entry_date else None
        entry_close = old_entry_close if old_entry_close is not None else close_for(code, entry_date)
        current_close = close_for(code, td)
        trading_days = sum(
            code in (days.get(day) or [])
            for day in days
            if entry_date <= normalize_date(day) <= td
        )
        record = _entry_record(entry_date, entry_close, td, current_close,
                               trading_days, history_limited=history_limited)
        stock_meta['currentEntry'] = dict(record)
        row['entryTracking'] = dict(record)
        records[code] = record
    # 退出后清除本轮状态；历史days/first/last仍保留供复盘。
    for code, stock_meta in meta.items():
        if code not in current_codes:
            stock_meta.pop('currentEntry', None)
    hist['entryTrackingRule'] = ('本轮连续入选：上一记录日仍在名单则延续，退出后重新进入则重置；'
                                 '同日重复更新不重置。入选价固定为入选日未复权收盘，收益按本期完整交易日未复权收盘计算。')
    return records
