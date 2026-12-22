#!/usr/bin/env python3
"""集合竞价深蹲监测：东财 trends2，9:15–9:25 匹配价相对昨收严格 < -5%。

只统计和展示，不改变漏斗资格。连续低于阈值的一轮下压合并为一次；缓存保留
原始价格点，多次云端快照按时间戳去重合并。缺少完整竞价覆盖时不得把缺失当 0。
"""
from __future__ import annotations

import argparse
import copy
import json
import time as time_module
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, time as clock_time
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import requests

TZ = ZoneInfo('Asia/Shanghai')
SOURCE = '东方财富 push2his trends2（f53匹配价/昨收）'
URL = 'https://push2his.eastmoney.com/api/qt/stock/trends2/get'
CACHE_PATH = Path('scripts/cache/auction_watch.json')
DATA_PATH = Path('public/fund_data.json')
KEEP_DAYS = 12
FIELDS1 = ','.join(f'f{i}' for i in range(1, 14))
FIELDS2 = ','.join(f'f{i}' for i in range(51, 66))


def _code6(code: str) -> str:
    return str(code or '').split('.')[0]


def _secid(code: str) -> str | None:
    raw = str(code or '').upper()
    num, _, suffix = raw.partition('.')
    if len(num) != 6 or not num.isdigit():
        return None
    if suffix == 'SH' or (not suffix and num.startswith(('5', '6', '9'))):
        return f'1.{num}'
    if suffix == 'SZ' or (not suffix and num.startswith(('0', '1', '2', '3'))):
        return f'0.{num}'
    return None


def target_stocks(data: dict[str, Any]) -> dict[str, dict[str, str]]:
    """我的个股 ∪ 第3步正式/观察/底部结构；同一代码只请求一次。"""
    result: dict[str, dict[str, str]] = {}
    for item in data.get('stocks') or []:
        code = str(item.get('code') or '')
        if code:
            result[code] = {'code': code, 'name': str(item.get('name') or _code6(code))}
    steps = (data.get('funnel') or {}).get('steps') or []
    step3 = next((s for s in steps if s.get('n') == 3 or s.get('key') == 'vcp'), {})
    for key in ('rows', 'bottomShapeRows'):
        for item in step3.get(key) or []:
            code = str(item.get('code') or '')
            if code:
                result.setdefault(code, {'code': code, 'name': str(item.get('name') or _code6(code))})
    return result


def parse_auction_records(payload: dict[str, Any], trade_date: str) -> tuple[list[dict[str, Any]], float | None, str | None]:
    """只取 f51 时间和 f53 匹配价；量/未匹配量不参与本次统计。"""
    body = payload.get('data') or {}
    try:
        pre_close = float(body.get('preClose'))
    except (TypeError, ValueError):
        pre_close = None
    if pre_close is not None and pre_close <= 0:
        pre_close = None
    records: dict[str, dict[str, Any]] = {}
    for raw in body.get('trends') or []:
        cols = str(raw).split(',')
        if len(cols) < 3:
            continue
        try:
            dt = datetime.strptime(cols[0], '%Y-%m-%d %H:%M')
            price = float(cols[2])
        except (ValueError, TypeError):
            continue
        if dt.strftime('%Y%m%d') != trade_date or not (clock_time(9, 15) <= dt.time() <= clock_time(9, 25)):
            continue
        if price <= 0:
            continue
        pct = (price / pre_close - 1) * 100 if pre_close else None
        records[dt.strftime('%Y-%m-%d %H:%M')] = {
            'time': dt.strftime('%Y-%m-%d %H:%M'),
            'price': price,
            'pct': round(pct, 4) if pct is not None else None,
        }
    error = None if pre_close else '昨收缺失，无法计算竞价跌幅'
    return [records[k] for k in sorted(records)], pre_close, error


def summarize_records(records: list[dict[str, Any]], pre_close: float | None = None) -> dict[str, Any]:
    ordered = sorted({str(r['time']): r for r in records if r.get('time') and r.get('pct') is not None}.values(),
                     key=lambda r: str(r['time']))
    dip_count = 0
    dip_point_count = 0
    in_dip = False
    episodes: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for rec in ordered:
        pct = float(rec['pct'])
        is_dip = pct < -5.0  # 恰好 -5% 不算。
        if is_dip:
            dip_point_count += 1
            if not in_dip:
                dip_count += 1
                current = {'startTime': rec['time'], 'endTime': rec['time'], 'minPct': pct, 'minTime': rec['time']}
                episodes.append(current)
            elif current is not None:
                current['endTime'] = rec['time']
                if pct < current['minPct']:
                    current['minPct'] = pct
                    current['minTime'] = rec['time']
        in_dip = is_dip
    min_rec = min(ordered, key=lambda r: float(r['pct']), default=None)
    last_rec = ordered[-1] if ordered else None
    min_pct = float(min_rec['pct']) if min_rec else None
    last_pct = float(last_rec['pct']) if last_rec else None
    first_time = str(ordered[0]['time'])[11:16] if ordered else None
    last_time = str(last_rec['time'])[11:16] if last_rec else None
    expected_minutes = {f'09:{minute:02d}' for minute in range(15, 26)}
    observed_minutes = {str(r['time'])[11:16] for r in ordered}
    # 只有11个分钟点全部齐全才算完整；中间缺点同样不能声称0次/准确次数。
    full = observed_minutes == expected_minutes
    status = 'full' if full else ('partial' if ordered else 'missing')
    return {
        'coverageStatus': status,
        'dipCount': dip_count if ordered else None,
        'dipPointCount': dip_point_count,
        'minPct': round(min_pct, 2) if min_pct is not None else None,
        'minTime': str(min_rec['time'])[11:16] if min_rec else None,
        'lastPct': round(last_pct, 2) if last_pct is not None else None,
        'repairPct': round(last_pct - min_pct, 2) if min_pct is not None and last_pct is not None else None,
        'firstTime': first_time,
        'lastTime': last_time,
        'pointCount': len(ordered),
        'preClose': pre_close,
        'episodes': episodes,
    }


def fetch_one(code: str, trade_date: str) -> dict[str, Any]:
    secid = _secid(code)
    if not secid:
        return {'code': code, 'records': [], 'preClose': None, 'error': f'不支持的市场代码：{code}'}
    params = {
        'secid': secid, 'fields1': FIELDS1, 'fields2': FIELDS2,
        'ndays': 1, 'iscr': 0, 'ut': 'fa5fd1943c7b386f172d6893dbfba10b',
    }
    try:
        response = requests.get(URL, params=params, timeout=15,
                                headers={'User-Agent': 'Mozilla/5.0', 'Referer': 'https://quote.eastmoney.com/'})
        response.raise_for_status()
        records, pre_close, error = parse_auction_records(response.json(), trade_date)
        if not records and not error:
            error = '当日未返回9:15–9:25竞价记录'
        return {'code': code, 'records': records, 'preClose': pre_close, 'error': error}
    except Exception as exc:  # 单票失败不拖断其他票或 nightly。
        return {'code': code, 'records': [], 'preClose': None, 'error': f'{type(exc).__name__}: {exc}'[:300]}


def load_cache(path: Path = CACHE_PATH) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {'version': 1, 'days': {}}


def save_cache(cache: dict[str, Any], path: Path = CACHE_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding='utf-8')


def merge_fetch(cache: dict[str, Any], trade_date: str, targets: dict[str, dict[str, str]],
                fetched: list[dict[str, Any]], now: datetime) -> dict[str, Any]:
    days = cache.setdefault('days', {})
    day = days.setdefault(trade_date, {'items': {}, 'final': False})
    items = day.setdefault('items', {})
    for result in fetched:
        code = result['code']
        old = items.get(code) or {}
        merged = {str(r['time']): r for r in old.get('records') or [] if r.get('time')}
        merged.update({str(r['time']): r for r in result.get('records') or []})
        records = [merged[k] for k in sorted(merged)]
        pre_close = result.get('preClose') or old.get('preClose')
        summary = summarize_records(records, pre_close)
        summary.update({
            'code': code,
            'name': (targets.get(code) or {}).get('name') or old.get('name') or _code6(code),
            'tradeDate': f'{trade_date[:4]}-{trade_date[4:6]}-{trade_date[6:]}',
            'records': records,
            'observedAt': now.isoformat(timespec='seconds'),
            'source': SOURCE,
            'error': None if records else (result.get('error') or old.get('error')),
        })
        items[code] = summary
    statuses = [(items.get(code) or {}).get('coverageStatus') for code in targets]
    day['fullCount'] = statuses.count('full')
    day['targetCount'] = len(targets)
    day['final'] = bool(targets and all(s == 'full' for s in statuses))
    if now.time() >= clock_time(9, 35) and any(s in ('full', 'partial') for s in statuses):
        day['final'] = True  # 最后一次备份仍缺覆盖时封账，但保留 partial/missing，绝不填0。
    day['updatedAt'] = now.isoformat(timespec='seconds')
    for old_date in sorted(days)[:-KEEP_DAYS]:
        del days[old_date]
    cache['version'] = 1
    return day


def collect(data_path: Path = DATA_PATH, cache_path: Path = CACHE_PATH, once: bool = False) -> dict[str, Any]:
    data = json.loads(data_path.read_text(encoding='utf-8'))
    targets = target_stocks(data)
    cache = load_cache(cache_path)
    now = datetime.now(TZ)
    trade_date = now.strftime('%Y%m%d')
    day = (cache.get('days') or {}).get(trade_date) or {}
    if day.get('final'):
        print(f'竞价监测 {trade_date} 已封账，跳过。')
        enrich_fund_data(data, cache, trade_date)
        _save_data(data, data_path)
        return day
    if not targets:
        print('无竞价目标股票，跳过。')
        return day
    while True:
        now = datetime.now(TZ)
        print(f'[{now.isoformat(timespec="seconds")}] 采集 {len(targets)} 只竞价快照')
        fetched = []
        with ThreadPoolExecutor(max_workers=6) as pool:
            futures = {pool.submit(fetch_one, code, trade_date): code for code in targets}
            for future in as_completed(futures):
                fetched.append(future.result())
        day = merge_fetch(cache, trade_date, targets, fetched, now)
        has_records = any((item.get('records') or []) for item in (day.get('items') or {}).values())
        if has_records:
            save_cache(cache, cache_path)
            enrich_fund_data(data, cache, trade_date)
            _save_data(data, data_path)
        else:
            # 节假日/接口尚未给出竞价：不落一份“全缺失”脏数据，也不产生无意义提交。
            (cache.get('days') or {}).pop(trade_date, None)
            print('  当日尚无竞价记录，不写缓存、不把缺失当0次')
        print(f"  完整 {day.get('fullCount', 0)}/{len(targets)}；final={day.get('final')}")
        if once or day.get('final') or now.time() >= clock_time(9, 26):
            break
        time_module.sleep(45)
    return day


def _public_item(item: dict[str, Any] | None, code: str, name: str, trade_date: str) -> dict[str, Any]:
    source = item or {}
    return {
        'code': code, 'name': source.get('name') or name,
        'tradeDate': source.get('tradeDate') or f'{trade_date[:4]}-{trade_date[4:6]}-{trade_date[6:]}',
        'coverageStatus': source.get('coverageStatus') or 'missing',
        'dipCount': source.get('dipCount'),
        'dipPointCount': source.get('dipPointCount', 0),
        'minPct': source.get('minPct'), 'minTime': source.get('minTime'),
        'lastPct': source.get('lastPct'), 'repairPct': source.get('repairPct'),
        'firstTime': source.get('firstTime'), 'lastTime': source.get('lastTime'),
        'pointCount': source.get('pointCount', 0),
        'episodes': copy.deepcopy(source.get('episodes') or []),
        'source': SOURCE, 'error': source.get('error') or ('当日未完整监测' if source.get('coverageStatus') != 'full' else None),
    }


def enrich_fund_data(data: dict[str, Any], cache: dict[str, Any], trade_date: str | None = None) -> dict[str, Any]:
    """晚间和早间共用同一注入函数，确保两个展示位置拿到同一统计。"""
    td = trade_date or datetime.now(TZ).strftime('%Y%m%d')
    day = (cache.get('days') or {}).get(td) or {}
    cached_items = day.get('items') or {}
    targets = target_stocks(data)
    public = {code: _public_item(cached_items.get(code), code, meta['name'], td) for code, meta in targets.items()}
    for stock in data.get('stocks') or []:
        code = str(stock.get('code') or '')
        if code in public:
            stock['auctionWatch'] = copy.deepcopy(public[code])
    steps = (data.get('funnel') or {}).get('steps') or []
    step3 = next((s for s in steps if s.get('n') == 3 or s.get('key') == 'vcp'), None)
    if step3 is not None:
        for key in ('rows', 'bottomShapeRows'):
            for row in step3.get(key) or []:
                code = str(row.get('code') or '')
                if code in public:
                    row['auctionWatch'] = copy.deepcopy(public[code])
    statuses = [v['coverageStatus'] for v in public.values()]
    data['auctionWatch'] = {
        'version': 1,
        'tradeDate': f'{td[:4]}-{td[4:6]}-{td[6:]}',
        'status': 'ok' if public and all(s == 'full' for s in statuses) else ('partial' if any(s in ('full', 'partial') for s in statuses) else 'missing'),
        'targetCount': len(public), 'fullCount': statuses.count('full'),
        'partialCount': statuses.count('partial'), 'missingCount': statuses.count('missing'),
        'eventCount': sum(1 for v in public.values() if v['coverageStatus'] == 'full' and (v['dipCount'] or 0) > 0),
        'final': bool(day.get('final')), 'updatedAt': day.get('updatedAt'),
        'source': SOURCE,
        'rule': '9:15–9:25匹配价相对昨收严格<-5%；连续一轮下压合并1次；修复幅度=竞价末值−最深跌幅（百分点）。仅展示，不影响选股、共振或排雷。',
        'note': '首次真实竞价字段验收前为待验证口径；缺覆盖显示未完整监测，不当作0次。',
    }
    return data


def _save_data(data: dict[str, Any], data_path: Path) -> None:
    data_path.parent.mkdir(parents=True, exist_ok=True)
    data_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    src_path = data_path.parent.parent / 'src' / 'data' / data_path.name
    src_path.parent.mkdir(parents=True, exist_ok=True)
    src_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('--data', type=Path, default=DATA_PATH)
    parser.add_argument('--cache', type=Path, default=CACHE_PATH)
    parser.add_argument('--once', action='store_true', help='只抓一次；正常云端任务默认轮询至9:26')
    args = parser.parse_args()
    collect(args.data, args.cache, args.once)


if __name__ == '__main__':
    main()
