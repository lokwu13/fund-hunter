# -*- coding: utf-8 -*-
"""主数据日更保护：只识别updateTime主交易日，竞价等其它模块日期不得冒充主数据。"""
import json
import re
import sys


def main_trade_date(data):
    match = re.match(r'^(\d{4}-\d{2}-\d{2})(?:\s|$)', str((data or {}).get('updateTime') or ''))
    return match.group(1) if match else None


def is_main_data_current(data, today):
    return main_trade_date(data) == today


def main():
    if len(sys.argv) != 3:
        print('usage: python scripts/daily_guard.py <fund_data.json> <YYYY-MM-DD>', file=sys.stderr)
        return 2
    path, today = sys.argv[1:]
    try:
        with open(path, encoding='utf-8') as handle:
            data = json.load(handle)
    except (OSError, ValueError) as exc:
        print(f'主数据不可读取，继续抓取：{exc}')
        return 1
    current = is_main_data_current(data, today)
    print(f'主数据交易日={main_trade_date(data) or "缺失"}；北京时间={today}；'
          + ('已最新' if current else '需要抓取'))
    return 0 if current else 1


if __name__ == '__main__':
    raise SystemExit(main())
