#!/usr/bin/env python3
"""
Fund Hunter - Daily Data Updater (Batch Mode)
Uses Tushare Pro API to fetch market data and generate fund_data.json
Triggered by GitHub Actions daily at 19:00 CST (after market close)

Batch requests reduce API calls to avoid IP limits.
"""

import os
import sys
import json
import csv
import copy
import io
import time
import statistics
import hashlib
import requests
import tushare as ts
from bs4 import BeautifulSoup
import re
import urllib.request
import urllib.parse

# Delay between API calls to avoid IP rate limits
API_DELAY = float(os.environ.get('API_DELAY', '1.5'))  # seconds（本地调试可用环境变量调低）
import pandas as pd
from datetime import datetime, timedelta
from rsi6_oversold import weekly_rsi6_evidence, build_direction_groups
from sector_valuation_history import (group_valuation_snapshot, history_valuation_position,
                                      month_end_sample_dates, MIN_HISTORY_SAMPLES,
                                      MIN_METRIC_COUNT, MIN_METRIC_COVERAGE)
from oversold_concept_members import (OVERSOLD_CONCEPT_SOURCES, ensure_oversold_concept_members)
from dividend_history import (DIVIDEND_HISTORY_FIELDS, DIVIDEND_HISTORY_SOURCE, DIVIDEND_HISTORY_YEARS,
                              dividend_history_evidence, normalize_dividend_rows)

# ── Configuration ──
TUSHARE_TOKEN = os.environ.get('TUSHARE_TOKEN', '')
OUTPUT_PATH = os.environ.get('OUTPUT_PATH', 'public/fund_data.json')

# Index codes: ts_code → internal key
INDICES = {
    '000001.SH': {'key': 'shIndex', 'name': '上证指数'},
    '399001.SZ': {'key': 'szIndex', 'name': '深证成指'},
    '000300.SH': {'key': 'hs300', 'name': '沪深300'},
    '399006.SZ': {'key': 'cyIndex', 'name': '创业板指'},
}

# 我的个股：仅南微医学、上海机场、中国中免固定保留；其余全部随当日第3步
# 形态名单（已在漏斗构建时排除第4步重大排雷股）动态进入/退出。
# 心脉医疗已清仓，仅移出固定池；以后若重新通过第3步，仍按普通动态股处理。
# 恒瑞不再固定，但其原“持股”属性在动态入围时保留；其他动态股默认观察。
FIXED_STOCKS = {
    '688029.SH': {'name': '南微医学', 'industry': '医疗保健', 'group': 'hold', 'watchPrice': 0},
    '600009.SH': {'name': '上海机场', 'industry': '机场',     'group': 'hold', 'watchPrice': 0},
    '601888.SH': {'name': '中国中免', 'industry': '旅游服务', 'group': 'hold', 'watchPrice': 0},
}
DYNAMIC_HOLD_CODES = {'600276.SH'}  # 恒瑞医药：仅在当日通过第3步且未排雷时出现
STOCKS = {code: dict(info) for code, info in FIXED_STOCKS.items()}

# 用户 ETF 账户（行情走 fund_daily，与 nationalETF 的 daily 不同）
MY_ETFS = {
    '159883.SZ': {'name': '永赢中证全指医疗器械ETF',   'ticker': '159883'},
    '159892.SZ': {'name': '华夏恒生生物科技ETF(QDII)', 'ticker': '159892'},
    '159265.SZ': {'name': '鹏华国证港股通消费主题ETF', 'ticker': '159265'},
    '518880.SH': {'name': '华安易富黄金ETF',           'ticker': '518880'},
    '562510.SH': {'name': '华夏中证旅游主题ETF',       'ticker': '562510'},
    '159731.SZ': {'name': '华夏中证石化产业ETF',         'ticker': '159731'},
    '512070.SH': {'name': '易方达沪深300非银行金融ETF',  'ticker': '512070'},
}

# 备选 ETF 池（2026-08-28 用户指令新增；09-03 石化/非银转正后仅剩银行）：纯展示，不进任何信号/预警计算
MY_ETFS_ALT = {
    '512800.SH': {'name': '华宝中证银行ETF',             'ticker': '512800'},
}

# ETFs
ETFS = {
    '510300.SH': {'name': '华泰柏瑞沪深300ETF', 'ticker': '510300'},
    '510310.SH': {'name': '易方达沪深300ETF', 'ticker': '510310'},
    '510330.SH': {'name': '华夏沪深300ETF', 'ticker': '510330'},
    '159919.SZ': {'name': '嘉实沪深300ETF', 'ticker': '159919'},
    '510050.SH': {'name': '华夏上证50ETF', 'ticker': '510050'},
    '510500.SH': {'name': '南方中证500ETF', 'ticker': '510500'},
    '512100.SH': {'name': '华夏中证1000ETF', 'ticker': '512100'},
}


def get_trade_date(pro):
    """Get the most recent trade date."""
    today = datetime.now()
    # Try today first, then go backwards
    for i in range(7):
        date_str = (today - timedelta(days=i)).strftime('%Y%m%d')
        try:
            df = pro.trade_cal(exchange='SSE', start_date=date_str, end_date=date_str)
            if len(df) > 0 and df.iloc[0]['is_open'] == 1:
                return date_str
        except:
            pass
    return '20260721'


def fetch_indices_batch(pro, trade_date):
    """Fetch all indices; batch first, fall back to per-code (batch may return empty)."""
    time.sleep(API_DELAY)
    indices_data = {}
    ts_codes = ','.join(INDICES.keys())
    rows = []
    try:
        df = pro.index_daily(ts_code=ts_codes, start_date=trade_date, end_date=trade_date)
        rows = list(df.iterrows())
    except Exception as e:
        print(f"  Warning: Failed to fetch indices (batch): {e}")
    if not rows:
        for tc in INDICES:
            try:
                time.sleep(API_DELAY)
                df = pro.index_daily(ts_code=tc, start_date=trade_date, end_date=trade_date)
                if len(df) > 0:
                    rows.append((0, df.iloc[0]))
            except Exception as e:
                print(f"  Warning: Failed to fetch index {tc}: {e}")
    for _, row in rows:
        tc = row['ts_code']
        if tc in INDICES:
            info = INDICES[tc]
            indices_data[info['key']] = {
                'name': info['name'],
                'value': round(float(row['close']), 2),
                'change': round(float(row['pct_chg']), 2),
            }
    return indices_data


def fetch_stocks_batch(pro, trade_date):
    """Fetch all stocks in one batch request."""
    time.sleep(API_DELAY)
    stocks_data = []
    ts_codes = ','.join(STOCKS.keys())
    try:
        df = pro.daily(ts_code=ts_codes, start_date=trade_date, end_date=trade_date)
        for _, row in df.iterrows():
            tc = row['ts_code']
            if tc in STOCKS:
                info = STOCKS[tc]
                stocks_data.append({
                    'code': tc,
                    'name': info['name'],
                    'industry': info['industry'],
                    'group': info['group'],
                    'close': round(float(row['close']), 2),
                    'pctChg': round(float(row['pct_chg']), 2),
                    'vol': round(float(row['vol']) / 10000, 2),
                    'watchPrice': info['watchPrice'],
                    'membership': 'fixed' if tc in FIXED_STOCKS else 'funnel',
                    'auto': info.get('auto'),   # 动态股历史累计；不代表常驻资格
                })
    except Exception as e:
        print(f"  Warning: Failed to fetch stocks: {e}")
    return stocks_data


def fetch_etfs_batch(pro, trade_date):
    """Fetch all national-team ETFs; batch first, fall back to per-code."""
    time.sleep(API_DELAY)
    etf_data = []
    ts_codes = ','.join(ETFS.keys())
    rows = []
    try:
        df = pro.daily(ts_code=ts_codes, start_date=trade_date, end_date=trade_date)
        rows = list(df.iterrows())
    except Exception as e:
        print(f"  Warning: Failed to fetch ETFs (batch): {e}")
    if not rows:
        for tc in ETFS:
            try:
                time.sleep(API_DELAY)
                df = pro.daily(ts_code=tc, start_date=trade_date, end_date=trade_date)
                if len(df) > 0:
                    rows.append((0, df.iloc[0]))
            except Exception as e:
                print(f"  Warning: Failed to fetch ETF {tc}: {e}")
    for _, row in rows:
        tc = row['ts_code']
        if tc in ETFS:
            info = ETFS[tc]
            etf_data.append({
                'ticker': info['ticker'],
                'name': info['name'],
                'market': 'sh' if '.SH' in tc else 'sz',
                'q1Note': '',
                'close': round(float(row['close']), 3),
                'changePct': round(float(row['pct_chg']), 2),
                'preClose': round(float(row['pre_close']), 3),
            })
    return etf_data


def fetch_my_etfs(pro, trade_date, etfs=None):
    """Fetch user's own ETF account quotes via fund_daily.

    注意：fund_daily 不支持逗号分隔的批量 ts_code（实测批量返回空），
    因此逐只查询。etfs 默认 MY_ETFS，备选池传 MY_ETFS_ALT（纯展示用）。
    """
    etf_data = []
    for tc, info in (etfs or MY_ETFS).items():
        try:
            time.sleep(API_DELAY)
            df = pro.fund_daily(ts_code=tc, start_date=trade_date, end_date=trade_date)
            if len(df) == 0:
                continue
            row = df.iloc[0]
            etf_data.append({
                'ticker': info['ticker'],
                'name': info['name'],
                'close': round(float(row['close']), 3),
                'changePct': round(float(row['pct_chg']), 2),
                'preClose': round(float(row['pre_close']), 3),
            })
        except Exception as e:
            print(f"  Warning: Failed to fetch my ETF {tc}: {e}")
    return etf_data


# ── 公告抓取：雪球为主，巨潮兜底 ──
# 雪球接口参考 https://stock.xueqiu.com/v5/stock/f10/cn/announcement.json
# （需先 GET https://xueqiu.com/hq 拿 xq_a_token cookie，否则 401/400）。
# 注意：本机实测（2026-07）该公告路径返回 404（token 有效，其它 f10 接口正常），
# 疑似雪球已下线/迁移该接口；代码仍保留雪球为首选，若接口恢复即自动生效。
# 雪球失败时自动降级到巨潮资讯 hisAnnouncement/query（POST，需先 topSearch 取 orgId）。
# 两者都失败则该股票 items 置空，绝不让脚本崩溃。
# 另外注意：GitHub Actions 为美国机房 IP，雪球/巨潮都可能拒绝海外 IP，
# 失败时同样优雅降级为空 items。

UA_BROWSER = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
              '(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36')


def _xq_symbol(ts_code):
    """600276.SH → SH600276"""
    num, exch = ts_code.split('.')
    return f"{exch}{num}"


def fetch_anns_xueqiu(trade_date, codes=None):
    """雪球公告（首选）。codes 可限制为新入围股；整体失败返回 None。"""
    selected = list(codes) if codes is not None else list(STOCKS)
    if not selected:
        return {}
    try:
        import requests
        session = requests.Session()
        session.headers.update({'User-Agent': UA_BROWSER, 'Referer': 'https://xueqiu.com/'})
        # 先拿 xq_a_token cookie
        session.get('https://xueqiu.com/hq', timeout=15)
        result = {}
        probe_ok = False
        for tc in selected:
            try:
                time.sleep(API_DELAY)
                url = (f"https://stock.xueqiu.com/v5/stock/f10/cn/announcement.json"
                       f"?symbol={_xq_symbol(tc)}&page=1&size=10")
                r = session.get(url, timeout=15)
                if r.status_code != 200:
                    if not probe_ok:
                        print(f"  Warning: Xueqiu announcement API returned {r.status_code}; will fall back to cninfo.")
                        return None
                    continue
                probe_ok = True
                data = r.json()
                lst = (data.get('data') or {}).get('list') or []
                items = []
                for a in lst:
                    title = str(a.get('title', '')).strip()
                    decl = str(a.get('decl_date') or a.get('pub_date') or a.get('date') or '')[:10]
                    link = str(a.get('url') or a.get('pdf_url') or '')
                    if not title or not decl:
                        continue
                    item = {'type': '公告', 'date': decl, 'title': title, 'content': title}
                    if link:
                        item['url'] = link
                    items.append(item)
                result[tc] = items
            except Exception as e:
                print(f"  Warning: Xueqiu announcements failed for {tc}: {e}")
        return result if probe_ok else None
    except Exception as e:
        print(f"  Warning: Xueqiu session init failed: {e}")
        return None


def fetch_anns_cninfo(pro, trade_date, codes=None):
    """巨潮资讯公告（兜底）。codes 可限制为新入围股，单只失败返回空列表。"""
    selected = list(codes) if codes is not None else list(STOCKS)
    if not selected:
        return {}
    try:
        import requests
    except Exception:
        print("  Warning: requests not installed; cninfo fallback unavailable.")
        return {}
    session = requests.Session()
    session.headers.update({
        'User-Agent': UA_BROWSER,
        'Referer': 'http://www.cninfo.com.cn/new/commonUrl?url=disclosure/list/notice',
        'X-Requested-With': 'XMLHttpRequest',
    })
    start = (datetime.strptime(trade_date, '%Y%m%d') - timedelta(days=7)).strftime('%Y-%m-%d')
    end = f"{trade_date[:4]}-{trade_date[4:6]}-{trade_date[6:]}"
    result = {}
    for tc in selected:
        items = []
        code = tc.split('.')[0]
        column = 'sse' if tc.endswith('.SH') else 'szse'
        try:
            # 1) topSearch 取 orgId（hisAnnouncement 的 stock 参数需要 code,orgId 格式）
            time.sleep(API_DELAY)
            r = session.post('http://www.cninfo.com.cn/new/information/topSearch/query',
                             data={'keyWord': code, 'maxNum': 10}, timeout=15)
            org_id = ''
            for it in r.json():
                if it.get('code') == code:
                    org_id = it.get('orgId', '')
                    break
            # 2) 查询公告
            time.sleep(API_DELAY)
            stock_param = f"{code},{org_id}" if org_id else code
            r2 = session.post('http://www.cninfo.com.cn/new/hisAnnouncement/query', data={
                'pageNum': 1, 'pageSize': 10, 'column': column, 'tabName': 'fulltext',
                'plate': '', 'stock': stock_param, 'searchkey': '', 'secid': '',
                'category': '', 'trade': '', 'seDate': f'{start}~{end}',
                'sortName': '', 'sortType': '', 'isHLtitle': 'true',
            }, timeout=15)
            anns = (r2.json().get('announcements') or [])
            seen = set()
            for a in anns:
                title = str(a.get('announcementTitle', '')).replace('<em>', '').replace('</em>', '').strip()
                ts_ms = a.get('announcementTime', 0)
                # 巨潮时间戳为北京时间零点；GitHub Actions 容器是 UTC，
                # 直接 fromtimestamp 会早一天，故显式按 UTC+8 转换
                date_fmt = (datetime.utcfromtimestamp(ts_ms / 1000) + timedelta(hours=8)).strftime('%Y-%m-%d') if ts_ms else ''
                if not title or not date_fmt:
                    continue
                key = (date_fmt, title)
                if key in seen:  # 同一公告多个 PDF 版本，去重
                    continue
                seen.add(key)
                adj = str(a.get('adjunctUrl', ''))
                item = {'type': '公告', 'date': date_fmt, 'title': title, 'content': title}
                if adj:
                    item['url'] = f"http://static.cninfo.com.cn/{adj}"
                items.append(item)
        except Exception as e:
            print(f"  Warning: cninfo announcements failed for {tc}: {e}")
        result[tc] = items
    return result


def fetch_announcements(pro, trade_date, codes=None):
    """公告：雪球为主、巨潮兜底；可只补抓指定的新入围股。"""
    if codes is not None and not codes:
        return {}
    anns = fetch_anns_xueqiu(trade_date, codes)
    if anns is not None:
        print("  Announcements source: Xueqiu")
        return anns
    anns = fetch_anns_cninfo(pro, trade_date, codes)
    print("  Announcements source: cninfo (fallback)")
    return anns


def _announcement_sentiment(item):
    """公告标题关键词初判；歧义、完成性和否定句不强行归入单边。"""
    title = str((item or {}).get('title') or (item or {}).get('content') or '').strip()
    neutral_phrases = (
        '不减持', '减持计划届满', '减持计划实施完毕', '减持计划期限届满', '减持股份结果',
        '回购注销', '股权激励', '问询函回复', '回复问询函', '诉讼进展', '仲裁进展',
    )
    negative_phrases = (
        '立案调查', '立案', '行政处罚', '处罚', '监管警示', '警示函', '问询函', '诉讼', '仲裁',
        '减持', '退市', '违规', '业绩预亏', '预亏', '亏损', '大幅下滑', '业绩预减',
        '终止', '风险提示', '被执行', '冻结',
    )
    positive_phrases = (
        '增持', '回购', '中标', '重大合同', '签订合同', '获批', '注册证', '业绩增长',
        '业绩预增', '扭亏', '利润分配', '现金分红', '分红派息', '获得批准', '通过审批',
    )
    for phrase in neutral_phrases:
        if phrase in title:
            return 'neutral', '中性待判', f'标题初判：含“{phrase}”，属否定、完成或歧义表述，需原文复核'
    for phrase in negative_phrases:
        if phrase in title:
            return 'negative', '利空', f'标题初判：命中“{phrase}”'
    for phrase in positive_phrases:
        if phrase in title:
            return 'positive', '利多', f'标题初判：命中“{phrase}”'
    return 'neutral', '中性待判', '标题初判：未命中明确利多/利空关键词，需原文复核'


def _with_announcement_sentiment(item):
    enriched = dict(item or {})
    sentiment, label, reason = _announcement_sentiment(enriched)
    enriched.update({'sentiment': sentiment, 'sentimentLabel': label, 'sentimentReason': reason})
    return enriched


def build_fixed_announcement_alerts(news_entries):
    """只汇总固定持股的明确标题初判；pending 单列，绝不解释成“无公告”。"""
    alerts, pending = [], []
    for entry in news_entries or []:
        if entry.get('membership') != 'fixed' or entry.get('stockCode') not in FIXED_STOCKS:
            continue
        if entry.get('itemsStatus') == 'pending':
            pending.append(entry.get('stockCode'))
        for item in entry.get('items') or []:
            enriched = _with_announcement_sentiment(item)
            if enriched.get('sentiment') not in ('positive', 'negative'):
                continue
            alerts.append({
                'stockCode': entry.get('stockCode'), 'stockName': entry.get('stockName'),
                'date': enriched.get('date'), 'title': enriched.get('title'),
                'url': enriched.get('url'), 'sentiment': enriched.get('sentiment'),
                'sentimentLabel': enriched.get('sentimentLabel'),
                'sentimentReason': enriched.get('sentimentReason'),
            })
    return {'items': alerts, 'pending': pending, 'rule': '仅固定持股；公告标题关键词初判，实际影响请阅读原文复核'}


def build_holdings_news(anns_map, trade_date, codes=None):
    """按当前名单生成公告条目；未实际抓到的股票标 pending，不冒充“无公告”。"""
    entries = []
    selected = list(codes) if codes is not None else list(STOCKS)
    cutoff = (datetime.strptime(trade_date, '%Y%m%d') - timedelta(days=5)).strftime('%Y-%m-%d')
    for tc in selected:
        info = STOCKS[tc]
        items = [_with_announcement_sentiment(it) for it in (anns_map.get(tc) or [])
                 if it.get('date', '') >= cutoff]
        items.sort(key=lambda x: x['date'], reverse=True)
        entries.append({
            'stockCode': tc,
            'stockName': info['name'],
            'group': info['group'],
            'industry': info['industry'],
            'membership': 'fixed' if tc in FIXED_STOCKS else 'funnel',
            'itemsStatus': 'ready' if tc in anns_map else 'pending',
            'items': items,
        })
    return entries


def fetch_mainforce_flow(pro, trade_date):
    """Fetch mainforce inflow/outflow top10."""
    time.sleep(API_DELAY)
    inflow, outflow = [], []
    try:
        df_mf = pro.moneyflow(trade_date=trade_date)
        if len(df_mf) == 0:
            return inflow, outflow

        # Get stock names in batch
        all_codes = df_mf['ts_code'].tolist()
        # Tushare stock_basic doesn't support batch ts_code query well,
        # so we load all stock basics once
        df_basic = pro.stock_basic(exchange='', list_status='L')
        name_map = dict(zip(df_basic['ts_code'], df_basic['name']))
        ind_map = dict(zip(df_basic['ts_code'], df_basic['industry']))

        df_mf['name'] = df_mf['ts_code'].map(name_map)
        df_mf['industry'] = df_mf['ts_code'].map(ind_map)

        # Inflow top10
        df_in = df_mf[df_mf['net_mf_amount'] > 0].nlargest(10, 'net_mf_amount')
        for _, row in df_in.iterrows():
            name = row['name'] if pd.notna(row['name']) else row['ts_code']
            concept = row['industry'] if pd.notna(row['industry']) else '-'
            inflow.append({
                'name': name,
                'code': row['ts_code'],
                'concept': concept,
                'sector': concept if concept else '其他',
                'amount': f"+{round(float(row['net_mf_amount']) / 10000, 2)}亿",
            })

        # Outflow top10
        df_out = df_mf[df_mf['net_mf_amount'] < 0].nsmallest(10, 'net_mf_amount')
        for _, row in df_out.iterrows():
            name = row['name'] if pd.notna(row['name']) else row['ts_code']
            concept = row['industry'] if pd.notna(row['industry']) else '-'
            outflow.append({
                'name': name,
                'code': row['ts_code'],
                'concept': concept,
                'sector': concept if concept else '其他',
                'amount': f"{round(float(row['net_mf_amount']) / 10000, 2)}亿",
            })
    except Exception as e:
        print(f"  Warning: Failed to fetch mainforce flow: {e}")
    return inflow, outflow


# fetch_hot_fund_navs 已删除（2026-10-01 死字段清理：hotFundNavs 前端无消费，省 fund_nav 调用/日）
# 宽基 ETF 份额监控池（核心宽基申赎动向名单，16 只）
NATIONAL_ETF_WATCH = {
    '159919.SZ': '嘉实300ETF',
    '510300.SH': '华泰柏瑞300ETF',
    '510310.SH': '易方达300ETF',
    '510330.SH': '华夏300ETF',
    '510050.SH': '华夏上证50ETF',
    '588000.SH': '华夏科创50ETF',
    '588080.SH': '易方达科创50ETF',
    '510500.SH': '南方中证500ETF',
    '512100.SH': '南方中证1000ETF',
    '159915.SZ': '易方达创业板ETF',
    '159949.SZ': '华安创业板50ETF',
    '563360.SH': '华泰柏瑞A500ETF',
    '159352.SZ': '南方A500ETF',
    '159338.SZ': '国泰A500ETF',
    '512050.SH': '华夏A500ETF',
    '159361.SZ': '易方达A500ETF',
}


def fetch_national_etf_watch(pro, trade_date, existing):
    """宽基 ETF 份额监控：最新份额 / 前一日对比 / 5日对比 / VWAP 估算净流入。

    - 份额：pro.fund_share（已实测有权限），fd_share 单位为万份，统一换算亿份
    - 成交均价：pro.fund_daily 的 VWAP = amount(千元)*10 / vol(手)（元）
    - 当日净流入 = 当日份额变动(亿份) × 当日成交均价(元)，单位亿元
    - 5日净流入 = 近 5 个交易日每日净流入之和
    单只取不到数据时：优先保留旧数据条目，否则跳过，不报错。
    """
    start = (datetime.strptime(trade_date, '%Y%m%d') - timedelta(days=20)).strftime('%Y%m%d')
    existing_map = {e.get('code'): e for e in (existing or {}).get('items', [])}
    items = []
    latest_dates = []
    for tc, name in NATIONAL_ETF_WATCH.items():
        try:
            time.sleep(API_DELAY)
            df_share = pro.fund_share(ts_code=tc, start_date=start, end_date=trade_date)
            time.sleep(API_DELAY)
            df_daily = pro.fund_daily(ts_code=tc, start_date=start, end_date=trade_date)
            if df_share is None or len(df_share) < 2:
                raise ValueError('fund_share empty')
            shares = dict(zip(df_share['trade_date'], df_share['fd_share'] / 10000.0))  # 亿份
            vwap = {}
            if df_daily is not None and len(df_daily) > 0:
                for _, r in df_daily.iterrows():
                    if float(r['vol']) > 0:
                        vwap[r['trade_date']] = float(r['amount']) * 10.0 / float(r['vol'])
            days = sorted(shares.keys())
            latest = days[-1]
            latest_dates.append(latest)
            # 每日份额变动 × 当日 VWAP = 当日净流入（亿元）
            daily_flow = {}
            daily_chg = {}
            for i in range(1, len(days)):
                d0, d1 = days[i - 1], days[i]
                chg = shares[d1] - shares[d0]
                daily_chg[d1] = chg
                daily_flow[d1] = chg * vwap.get(d1, 0.0)
            prev = days[-2]
            last5 = days[-5:]  # 近 5 个交易日
            share_chg = daily_chg.get(latest, 0.0)
            net_flow = daily_flow.get(latest, 0.0)
            share_chg_5d = sum(daily_chg.get(d, 0.0) for d in last5)
            net_flow_5d = sum(daily_flow.get(d, 0.0) for d in last5)
            items.append({
                'name': name,
                'code': tc,
                'share': round(shares[latest], 2),
                'prevShare': round(shares[prev], 2),
                'shareChg': round(share_chg, 2),
                'avgPrice': round(vwap.get(latest, 0.0), 3),
                'netFlow': round(net_flow, 2),
                'shareChg5d': round(share_chg_5d, 2),
                'netFlow5d': round(net_flow_5d, 2),
            })
        except Exception as e:
            print(f"  Warning: ETF watch failed for {tc}: {e}")
            if tc in existing_map:
                items.append(existing_map[tc])  # 保留旧数据
    if not items:
        return None
    total = {
        'shareChg': round(sum(i['shareChg'] for i in items), 2),
        'netFlow': round(sum(i['netFlow'] for i in items), 2),
        'shareChg5d': round(sum(i['shareChg5d'] for i in items), 2),
        'netFlow5d': round(sum(i['netFlow5d'] for i in items), 2),
    }
    d = max(latest_dates) if latest_dates else trade_date
    return {
        'trade_date': f"{d[:4]}-{d[4:6]}-{d[6:]}",
        'items': items,
        'total': total,
    }


# 东方财富 中债国债收益率接口（已实测可用，主流口径，免费）
BOND_YIELD_URL = 'https://datacenter-web.eastmoney.com/api/data/v1/get'
BOND_YIELD_MAP = {  # 内部字段 → 东财列名
    'y2': 'EMM00588704',   # 2年
    'y5': 'EMM00166462',   # 5年
    'y10': 'EMM00166466',  # 10年
    'y30': 'EMM00166469',  # 30年
}


def _sub_months(dt, months):
    """日期减 N 个自然月（月末日钳位）。"""
    m = dt.month - months
    y = dt.year
    while m <= 0:
        m += 12
        y -= 1
    days_in_month = [31, 29 if (y % 4 == 0 and (y % 100 != 0 or y % 400 == 0)) else 28,
                     31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    return datetime(y, m, min(dt.day, days_in_month[m - 1]))


def _nearest_row(rows, target_dt):
    """rows 已按 date 升序，取 date <= target 的最近一行。"""
    best = None
    for r in rows:
        if datetime.strptime(r['date'], '%Y-%m-%d') <= target_dt:
            best = r
        else:
            break
    return best


def fetch_bond_yields(trade_date, data):
    """国债收益率 + 资金面点评自动更新（东方财富 datacenter 接口）。

    - bondData.daily：新日期按 date 去重 append（历史手工值不覆盖），y*_chg 统一重算
    - bondData.stats：latest（spread=y30-y2）、1m_change（单位 bp）、近一年 range 全部重算
    - bondData.curveCompare：latest / 1M / 3M / 6M / 1Y，按 <=目标日 最近邻取值
    - bondData.news：头部追加当日条目（当日已存在则跳过，cap 30 条）
    - bondData.liquidityTools：updateTime 刷新 + comment 模板自动生成
    TODO: DR001/DR007 暂无可靠免费接口（中国货币网质押式回购历史接口未找到，
          ShiborHis 可用但口径不同），dr001/dr007/monthlyNet 暂保留手工值。
    """
    try:
        resp = requests.get(BOND_YIELD_URL, params={
            'reportName': 'RPTA_WEB_TREASURYYIELD',
            'columns': 'ALL',
            'pageSize': 30,
            'pageNumber': 1,
            'sortColumns': 'SOLAR_DATE',
            'sortTypes': -1,
            'source': 'WEB',
            'client': 'WEB',
        }, headers={'User-Agent': 'Mozilla/5.0'}, timeout=20)
        rows_raw = (resp.json().get('result') or {}).get('data') or []
        new_rows = {}
        for r in rows_raw:
            vals = {k: r.get(col) for k, col in BOND_YIELD_MAP.items()}
            if any(v is None for v in vals.values()):
                continue
            d = str(r.get('SOLAR_DATE', ''))[:10]
            if len(d) != 10:
                continue
            new_rows[d] = {'date': d, **{k: round(float(v), 4) for k, v in vals.items()}}
        if not new_rows:
            raise ValueError('eastmoney treasury yield empty')

        bd = data.setdefault('bondData', {})
        daily_map = {r['date']: dict(r) for r in bd.get('daily', [])}
        added = 0
        for d, row in new_rows.items():
            if d not in daily_map:  # 历史手工值不覆盖
                daily_map[d] = row
                added += 1
        daily = [daily_map[d] for d in sorted(daily_map)]
        if not daily:
            raise ValueError('bond daily empty')
        # 统一重算 chg（当日 - 前一交易日，百分点，round 4）
        for i, r in enumerate(daily):
            for k in BOND_YIELD_MAP:
                r[f'{k}_chg'] = 0 if i == 0 else round(r[k] - daily[i - 1][k], 4)
        bd['daily'] = daily

        latest = daily[-1]
        latest_dt = datetime.strptime(latest['date'], '%Y-%m-%d')

        # stats：latest / 1m_change(bp) / 近一年 range
        r1m = _nearest_row(daily, _sub_months(latest_dt, 1)) or daily[0]
        bd['stats'] = {
            'latest': {'date': latest['date'],
                       **{k: latest[k] for k in BOND_YIELD_MAP},
                       'spread': round(latest['y30'] - latest['y2'], 3)},
            '1m_change': {k: round((latest[k] - r1m[k]) * 100, 1) for k in BOND_YIELD_MAP},
            'range': {k: {'min': round(min(r[k] for r in daily
                                         if datetime.strptime(r['date'], '%Y-%m-%d')
                                         >= latest_dt - timedelta(days=365)), 3),
                          'max': round(max(r[k] for r in daily
                                         if datetime.strptime(r['date'], '%Y-%m-%d')
                                         >= latest_dt - timedelta(days=365)), 3)}
                      for k in BOND_YIELD_MAP},
        }

        # curveCompare（<=目标日 最近邻）
        cc = {'latest': {'date': latest['date'], **{k: latest[k] for k in BOND_YIELD_MAP}}}
        for label, months in [('1M_ago', 1), ('3M_ago', 3), ('6M_ago', 6), ('1Y_ago', 12)]:
            rr = _nearest_row(daily, _sub_months(latest_dt, months)) or daily[0]
            cc[label] = {'date': rr['date'], **{k: rr[k] for k in BOND_YIELD_MAP}}
        bd['curveCompare'] = cc

        # news：当日条目 prepend（已存在则跳过）
        news = bd.setdefault('news', [])
        if not any(n.get('date') == latest['date'] for n in news):
            c = latest['y10_chg']
            if c < 0:
                title = f"10年期国债收益率续降至{latest['y10']:.3f}%，债市持续走牛"
            elif c > 0:
                title = f"10年期国债收益率回升至{latest['y10']:.3f}%，债市出现调整"
            else:
                title = f"10年期国债收益率持平于{latest['y10']:.3f}%，债市横盘整理"
            news.insert(0, {'date': latest['date'], 'title': title, 'source': '中债登'})
            bd['news'] = news[:30]

        # 资金字段保留自己的日期；绝不能用中债最新日期伪装DR007/OMO已更新。
        lt = bd.get('liquidityTools')
        if lt:
            try:
                dr007 = float(lt.get('dr007', 0))
                policy = float(lt.get('policyRate', 1.40))
                if dr007 <= policy - 0.05:
                    s1 = f"DR007（{dr007:.2f}%）低于7天逆回购政策利率（{policy:.2f}%），资金面偏松"
                elif dr007 >= policy + 0.05:
                    s1 = f"DR007（{dr007:.2f}%）高于7天逆回购政策利率（{policy:.2f}%），资金面边际收敛"
                else:
                    s1 = f"DR007（{dr007:.2f}%）贴近7天逆回购政策利率（{policy:.2f}%），资金面整体均衡"
                dr_date, policy_date = lt.get('dr007Date'), lt.get('policyRateDate')
                if dr_date and policy_date:
                    s1 += f"（DR007截至{dr_date}，政策利率截至{policy_date}）"
                else:
                    s1 += '（历史保留值，缺少独立日期，不参与开窗计分）'
                net = float(lt.get('monthlyNet', 0))
                net_date = lt.get('monthlyNetDate')
                if net_date:
                    direction = '净投放' if net > 0 else '净回笼' if net < 0 else '投放与到期持平'
                    amount = f'{abs(net):.0f}亿元' if net else ''
                    s2 = f"公开市场{direction}{amount}（截至{net_date}）。"
                else:
                    s2 = '历史月度净投放缺少独立日期，不参与开窗计分。'
                lt['comment'] = s1 + '；' + s2
                dates = [str(x) for x in (dr_date, policy_date, net_date) if x]
                lt['updateTime'] = max(dates) if dates else '历史资金数据·不参与计分'
                lt['scoreStatus'] = 'independent_dates_required'
            except Exception as e:
                print(f"  Warning: liquidity comment build failed: {e}")

        print(f"  daily 末行 {latest['date']}: 2Y {latest['y2']}, 5Y {latest['y5']}, "
              f"10Y {latest['y10']}, 30Y {latest['y30']} (新增 {added} 行)")
        fetch_us_treasury_liquidity(trade_date, data)
        return True
    except Exception as e:
        print(f"  Warning: fetch_bond_yields failed: {e}")
        return False


def fetch_us_treasury_liquidity(trade_date, data):
    """美国财政部官方日频收益率；失败保留旧值，陈旧时在开窗模型中自动计0分。"""
    td = str(trade_date).replace('-', '')
    year = td[:4]
    url = (f'https://home.treasury.gov/resource-center/data-chart-center/interest-rates/'
           f'daily-treasury-rates.csv/{year}/all?type=daily_treasury_yield_curve&'
           f'field_tdr_date_value={year}&page&_format=csv')
    try:
        response = requests.get(url, headers={'User-Agent': 'Mozilla/5.0'}, timeout=25)
        response.raise_for_status()
        us = data.setdefault('bondData', {}).setdefault('us', {})
        history = {str(r.get('date')): dict(r) for r in us.get('history') or [] if r.get('date')}
        for row in csv.DictReader(io.StringIO(response.text)):
            try:
                date = datetime.strptime(row.get('Date') or '', '%m/%d/%Y').strftime('%Y-%m-%d')
                if date.replace('-', '') > td:
                    continue
                values = {key: float(row.get(column) or '') for key, column in
                          [('y2', '2 Yr'), ('y5', '5 Yr'), ('y10', '10 Yr'), ('y30', '30 Yr')]}
                history[date] = {'date': date, **values}
            except (TypeError, ValueError):
                continue
        rows = [history[d] for d in sorted(history) if d.replace('-', '') <= td][-400:]
        if not rows:
            raise ValueError('US Treasury csv empty')
        latest = rows[-1]
        us['history'] = rows
        us['latest'] = {**latest, 'spread': round(latest['y30'] - latest['y2'], 3)}
        us['source'] = 'U.S. Treasury Daily Treasury Par Yield Curve Rates'
        us['sourceUrl'] = url
        us['updated'] = td
        print(f"  US Treasury 10Y {latest['y10']:.2f}% ({latest['date']})")
        return True
    except Exception as exc:
        print(f"  Warning: US Treasury liquidity failed (keep old): {str(exc)[:120]}")
        return False


# ── 行业资金历史沉淀 + 板块资金扫描榜 + 底部资金积聚监测（Tushare）──
# 设计目标：监测"长时间大资金缓慢流入、在底部形成积聚、且有龙头率先脱离底部"的板块。
# 历史数据每天增量积累在 scripts/cache/sector_history.json（不部署，随 workflow 提交回写延续）。
SECTOR_HISTORY_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'cache', 'sector_history.json')
SECTOR_HISTORY_MAX_DAYS = 250   # 历史最长保留交易日数
SECTOR_BACKFILL_DAYS = 250      # 首次运行回补交易日数（250=一年窗口，支撑历史位置分层；每日 2 次调用，落盘可断点续传）
BOTTOM_WINDOW = 60              # 底部积聚监测窗口（交易日）
BOTTOM_CONCEPT_BACKFILL_DAYS = 90  # 概念首跑回补90日，兼顾60日资金档与第2步至少80日形态样本
BOTTOM_MIN_DAYS = 40            # 历史不足该天数时降级为"数据积累中"
BOTTOM_TIERS = (30, 60)         # 双档监测窗口（30日=较新积聚，60日=长期扎实吸筹）
BOTTOM_POS_RATIO = 0.5          # 窗口内净流入天数过半
BOTTOM_PRICE_POS = 0.4          # 价格底部分位上限（沿用原判据：等权累计收益指数长期分位）
BOTTOM_SCALE_PCT = 0.005        # 窗口累计净流入 ≥ 窗口累计成交额的 0.5%（"有一定规模"下限）
BOTTOM_TIER_MIN_ROWS = {30: 25, 60: 50}  # 行业历史不足则该档不判定（不为用不满窗口的板块造假数）
BOTTOM_LEADER_SECTORS = 4       # 只为评分前 4 的板块抓龙头，控制每晚 API 增量


def _load_sector_history():
    try:
        with open(SECTOR_HISTORY_PATH, encoding='utf-8') as f:
            h = json.load(f)
        return h if isinstance(h.get('days'), dict) else {'days': {}}
    except Exception:
        return {'days': {}}


def _save_sector_history(hist):
    os.makedirs(os.path.dirname(SECTOR_HISTORY_PATH), exist_ok=True)
    days = hist['days']
    keep = sorted(days)[-SECTOR_HISTORY_MAX_DAYS:]
    hist['days'] = {d: days[d] for d in keep}
    with open(SECTOR_HISTORY_PATH, 'w', encoding='utf-8') as f:
        json.dump(hist, f, ensure_ascii=False)


def _aggregate_industry_day(pro, date, ind_map, concept_members=None):
    """单日全市场 moneyflow + daily 聚合行业；传入概念成分时同帧附带概念聚合。

    返回保持旧调用兼容：默认仅sectors；concept_members非None时返回(sectors, concepts)。
    """
    time.sleep(API_DELAY)
    mf = pro.moneyflow(trade_date=date)
    time.sleep(API_DELAY)
    dl = pro.daily(trade_date=date)
    if mf is None or len(mf) == 0:
        raise ValueError(f'moneyflow empty for {date}')
    mf = mf.copy()
    mf['industry'] = mf['ts_code'].map(ind_map)
    g = mf.dropna(subset=['industry']).groupby('industry')['net_mf_amount'].sum() / 1e4  # 万元→亿
    sectors = {ind: {'net': round(float(v), 2), 'ret': 0.0, 'amt': 0.0} for ind, v in g.items()}
    if dl is not None and len(dl) > 0:
        dl = dl.copy()
        dl['industry'] = dl['ts_code'].map(ind_map)
        valid = dl.dropna(subset=['industry'])
        rg = valid.groupby('industry')['pct_chg'].mean()  # 等权涨跌幅
        ag = valid.groupby('industry')['amount'].sum() / 1e5  # 成交额 千元→亿
        for ind in set(rg.index) | set(ag.index):
            sectors.setdefault(ind, {'net': 0.0, 'ret': 0.0, 'amt': 0.0})
            if ind in rg.index:
                sectors[ind]['ret'] = round(float(rg[ind]), 2)
            if ind in ag.index:
                sectors[ind]['amt'] = round(float(ag[ind]), 2)
    if concept_members is not None:
        from bottom_concepts import aggregate_concept_frames
        return sectors, aggregate_concept_frames(mf, dl, concept_members)
    return sectors


def update_sector_history(pro, trade_date, concept_members=None):
    """增量维护行业250日历史；大概念首跑回补90日，之后逐日延续。

    每日落盘一次，中断后下次可续传。返回 (hist, ind_map, name_map)。
    """
    basic = pro.stock_basic(exchange='', list_status='L', fields='ts_code,name,industry')
    ind_map = dict(zip(basic['ts_code'], basic['industry']))
    name_map = dict(zip(basic['ts_code'], basic['name']))
    hist = _load_sector_history()
    start = (datetime.strptime(trade_date, '%Y%m%d')
             - timedelta(days=int(SECTOR_BACKFILL_DAYS * 1.6))).strftime('%Y%m%d')
    cal = pro.trade_cal(exchange='SSE', start_date=start, end_date=trade_date, is_open='1')
    # trade_cal 返回顺序不保证升序，必须显式排序（已实测踩坑）
    dates = sorted(cal['cal_date'].tolist())[-SECTOR_BACKFILL_DAYS:]
    if trade_date not in dates:
        dates.append(trade_date)
    concept_dates = set(dates[-BOTTOM_CONCEPT_BACKFILL_DAYS:])
    # 行业缺日/缺amt重抓；大概念仅回补最近90日，避免首跑250日双倍回补。
    def _day_ok(day, date):
        secs = day.get('sectors', {})
        industry_ok = bool(secs) and all('amt' in s for s in secs.values())
        if not industry_ok:
            return False
        if concept_members is not None and date in concept_dates:
            concepts = day.get('concepts')
            expected = set(concept_members)
            # 不能只凭“有任意概念”跳过；旧海外代码或新增展示概念缺名时必须回补。
            return isinstance(concepts, dict) and expected.issubset(concepts) \
                and all(isinstance(concepts.get(name), dict) and 'amt' in concepts[name]
                        for name in expected)
        return True
    todo = [d for d in dates if d not in hist['days'] or not _day_ok(hist['days'][d], d)]
    if todo:
        print(f"  sector history backfill: {len(todo)} days to fetch ({todo[0]}~{todo[-1]})")
    for d in todo:
        try:
            aggregated = _aggregate_industry_day(pro, d, ind_map, concept_members)
            if concept_members is None:
                sectors, concepts = aggregated, None
            else:
                sectors, concepts = aggregated
            payload = {'sectors': sectors}
            if concepts is not None:
                payload['concepts'] = concepts
            hist['days'][d] = payload
            _save_sector_history(hist)  # 每日落盘，中断可续
        except Exception as e:
            print(f"  Warning: industry/concept aggregate failed for {d}: {e}")
    _save_sector_history(hist)
    concept_days = sum(1 for day in hist['days'].values() if day.get('concepts'))
    print(f"  sector history: {len(hist['days'])} industry days; {concept_days} concept days accumulated")
    return hist, ind_map, name_map


def _today_industry_stocks(pro, trade_date, ind_map, name_map, concept_members=None):
    """当日行业与大概念内个股资金榜；同一名称冲突时保留行业，不静默覆盖。"""
    try:
        time.sleep(API_DELAY)
        mf = pro.moneyflow(trade_date=trade_date)
        time.sleep(API_DELAY)
        dl = pro.daily(trade_date=trade_date)
        if mf is None or len(mf) == 0:
            raise ValueError('moneyflow empty')
        pct_map = {}
        if dl is not None and len(dl) > 0:
            pct_map = dict(zip(dl['ts_code'], dl['pct_chg']))
        mf_all = mf.copy()
        mf = mf_all.copy()
        mf['industry'] = mf['ts_code'].map(ind_map)
        mf = mf.dropna(subset=['industry']).sort_values('net_mf_amount', ascending=False)
        out = {}
        for _, r in mf.iterrows():
            out.setdefault(r['industry'], []).append({
                'name': name_map.get(r['ts_code'], r['ts_code']),
                'code': r['ts_code'],
                'net': round(float(r['net_mf_amount']) / 1e4, 2),
                'pct': round(float(pct_map.get(r['ts_code'], 0.0)), 2),
            })
        if concept_members:
            from bottom_concepts import concept_stock_lists
            for name, stocks in concept_stock_lists(mf_all, dl, concept_members, name_map).items():
                if name not in out:
                    out[name] = stocks
        return out
    except Exception as e:
        print(f"  Warning: today industry/concept stocks failed: {e}")
        return {}


def _history_series(hist, industry):
    """行业/概念逐日 (date, net, ret, amt)；同名时行业优先，概念仅作无行业映射时补位。"""
    rows = []
    for d in sorted(hist['days']):
        day = hist['days'][d]
        s = day.get('sectors', {}).get(industry)
        if s is None:
            s = day.get('concepts', {}).get(industry)
        if s is not None:
            rows.append((d, s.get('net', 0.0), s.get('ret', 0.0), s.get('amt', 0.0)))
    return rows


def _scan_rank_scores(items, n):
    """5日净流入排名分（0~40，越高越好）。"""
    if n <= 1:
        return {id(it): 20.0 for it in items}
    by_net5 = sorted(items, key=lambda x: x['netInflow5d'], reverse=True)
    return {id(it): round((n - 1 - i) / (n - 1) * 40, 1) for i, it in enumerate(by_net5)}


def _scan_summary(items):
    """扫描榜自动总评（items 已只含信号板块，2026-08-22 起含位置分层）。"""
    absorb = [i for i in items if i['status'] == '吸筹中']
    start = [i for i in items if i['status'] == '启动确认']
    risk = [i for i in items if i['status'] == '高潮风险']
    dt = [i for i in items if i['status'] == '双头风险']
    hi = [i for i in items if i['status'] == '高位流入·谨慎']
    lw = [i for i in items if i['status'] == '低位关注']
    parts = []
    if absorb:
        core = [i for i in absorb if i.get('tier') == 'core']
        txt = (f"{len(absorb)}个板块出现吸筹信号："
               + '、'.join(f"{i['sector']}连续{i['consecutiveDays']}日净流入" for i in absorb[:3]))
        if core:
            txt += f"（其中⭐低位 {len(core)} 个）"
        parts.append(txt)
    if start:
        core = [i for i in start if i.get('tier') == 'core']
        txt = f"{len(start)}个板块启动确认（{'、'.join(i['sector'] for i in start[:3])}）"
        if core:
            txt += f"，其中⭐低位 {len(core)} 个"
        parts.append(txt)
    if risk:
        parts.append(f"{len(risk)}个板块存在高潮风险（{'、'.join(i['sector'] for i in risk[:3])}），谨慎追高")
    if dt:
        parts.append(f"{len(dt)}个板块双头风险（{'、'.join(i['sector'] for i in dt[:3])}）：接近前高且流入减速")
    if hi:
        parts.append(f"{len(hi)}个板块高位流入（{'、'.join(i['sector'] for i in hi[:3])}），位置偏高谨慎")
    if lw:
        parts.append(f"{len(lw)}个板块低位关注（{'、'.join(i['sector'] for i in lw[:3])}）：历史低位+持续流入")
    return '今日' + '；'.join(parts) + '。'


SCAN_POSITION_NOTE = ('位置口径：行业等权收益合成指数近似（非真实板块指数）；'
                      '⭐低位=距60日高点回撤≥3%且近20日涨幅≤10%（回测10日胜率约59%）；'
                      '高位=距60日高点<3%或近20日涨幅>10%（回测10日胜率仅17~29%）；'
                      '历史位置=250日（或可得最长）窗口一年分位，🟢历史低位=分位≤30%或距250日高点回撤≥20%；'
                      '双头风险/高位流入·谨慎需一年分位≥70%才生效（历史低位的短窗新高不再误判）；'
                      '低位关注=历史低位+连续净流入≥2天（涨幅温和未触发启动/吸筹）；'
                      '缩量=近5日均额/前5日均额<0.8，低位缩量吸筹加分')


def build_sector_scan(hist, trade_date, today_map, concept_names=None):
    """板块资金扫描榜（精简版）：行业与大栏目15概念同口径、分类型监测。

    概念只使用真实THS成分聚合历史；concept_names为空时保持原行业扫描兼容行为。
    每个触发板块附2只吸筹个股，概念成分可重叠，绝不复制所属行业资金。

    信号规则（2026-09-08 历史位置分层版，数据来自行业资金历史沉淀）：
    - 短窗位置分层（等权收益合成指数近似，非真实板块指数）：
      高位 = 距60日高点 <3% 或 近20日涨幅 >10%；
      低位 = 距60日高点回撤 ≥3% 且 近20日涨幅 ≤10%；半路 = 历史不足等兜底。
    - 长窗历史位置（一年窗口）：histPct=250日（或可得最长）价格分位，
      distHigh250=距250日高点回撤；历史低位=分位≤30 或 回撤≥20%，历史高位=分位≥70。
    - 高潮风险：连续净流入 ≥3 天 且 近5日涨幅 ≥8%（任何位置都发，最高优先）
    - 双头风险：距60日高点<3% + 连续净流入 ≥2 天 + 流入减速（当日 < 近3日均值）
      **且历史高位（一年分位≥70）**——历史低位的"接近短窗前高"不再误判双头
    - 启动确认：连续净流入 ≥2 天 且 当日涨幅 ≥1.5%（仅当 短窗高位且历史高位 时降「高位流入·谨慎」；
      短窗高但长窗不高 → 正常发启动确认，tier=mid）
    - 吸筹中：连续净流入 ≥3 天 且 当日涨幅 <1%（同上高位谨慎门槛；低位/历史低位+量比<0.8 标记"缩量"）
    - 低位关注：历史低位 + 连续净流入 ≥2 天（涨幅温和未触发启动/吸筹的兜底信号，tier=core）
    回测依据（81交易日×110行业）：低位信号10日胜率~59%/中位+1.4~1.9%，
    高位信号胜率17~29%/中位-3.4~-3.8%；高潮风险高位触发 8/8 后续下跌。
    """
    concept_names = set(concept_names or [])
    groups = {}
    for day in hist['days'].values():
        for name in (day.get('sectors') or {}):
            groups.setdefault(name, '行业')
        for name in (day.get('concepts') or {}):
            if name in concept_names and name not in groups:
                groups[name] = '概念'
    items = []
    latest = trade_date
    for ind in sorted(groups):
        rows = _history_series(hist, ind)
        if len(rows) < 3:
            continue
        latest = rows[-1][0]
        consec = 0
        for _, net, _r, _a in reversed(rows):
            if net > 0:
                consec += 1
            else:
                break
        ret1 = rows[-1][2]
        acc = 1.0
        for r in rows[-5:]:
            acc *= (1 + r[2] / 100.0)
        pct5 = (acc - 1) * 100

        # ── 位置分层：等权收益合成指数（与 2026-08-22 回测同口径）──
        px = 1.0
        pxs = []
        for _, _n, r, _a in rows:
            px *= (1 + r / 100.0)
            pxs.append(px)
        win60 = pxs[-60:]
        dist_high = (px / max(win60) - 1) * 100
        ret20 = (px / pxs[-21] - 1) * 100 if len(pxs) >= 21 else None
        if ret20 is None:
            tier = 'mid'  # 历史不足 20 日，兜底半路层
        elif dist_high > -3 or ret20 > 10:
            tier = 'high'
        else:
            tier = 'low'

        # ── 长周期历史位置（2026-09-08 新增）：一年窗口分位 + 距250日高点回撤 ──
        # 短窗（60日）分层无法识别"长期低位反弹"（如机场/旅游服务：长周期低位、
        # 短期贴近60日新高被误判双头）。历史高位（hist_high）作为双头/高位谨慎的一票否决前提。
        win250 = pxs[-250:]
        hist_pct = _pct_rank100(win250, px)
        dist_high250 = (px / max(win250) - 1) * 100
        hist_low = hist_pct is not None and (hist_pct <= 30 or dist_high250 <= -20)
        hist_high = hist_pct is not None and hist_pct >= 70

        # 量比：近5日均额 / 前5日均额
        amt5 = sum(r[3] for r in rows[-5:]) / 5
        amt_prev5 = sum(r[3] for r in rows[-10:-5]) / 5 if len(rows) >= 10 else 0
        vol_ratio = round(amt5 / amt_prev5, 2) if amt_prev5 > 0 else None

        # ── 信号判定（高潮风险 > 双头风险（需历史高位）> 启动/吸筹（高位谨慎需历史高位）> 低位关注）──
        slowing = consec >= 2 and rows[-1][1] < sum(r[1] for r in rows[-3:]) / 3
        low_vol = (tier == 'low' or hist_low) and vol_ratio is not None and vol_ratio < 0.8
        if consec >= 3 and pct5 >= 8:
            status, out_tier = '高潮风险', 'risk'
        elif dist_high > -3 and slowing and hist_high:
            status, out_tier = '双头风险', 'risk'
        elif consec >= 2 and ret1 >= 1.5:
            if tier == 'high' and hist_high:
                status, out_tier = '高位流入·谨慎', 'high'
            else:
                # 短窗偏高但一年分位未达高位 → 正常发启动确认（不降级）
                status, out_tier = '启动确认', ('core' if (tier == 'low' or hist_low) else 'mid')
        elif consec >= 3 and ret1 < 1:
            if tier == 'high' and hist_high:
                status, out_tier = '高位流入·谨慎', 'high'
            else:
                status, out_tier = '吸筹中', ('core' if (tier == 'low' or hist_low) else 'mid')
        elif hist_low and consec >= 2:
            status, out_tier = '低位关注', 'core'
        else:
            continue  # 无信号不展示
        stocks = [{'name': s['name'], 'code': s['code'], 'netInflow': s['net'], 'pctChg': s['pct']}
                  for s in (today_map.get(ind) or [])[:2]]
        items.append({
            'sector': ind,
            'sectorType': groups[ind],
            'netInflow1d': round(rows[-1][1], 2),
            'netInflow5d': round(sum(r[1] for r in rows[-5:]), 2),
            'consecutiveDays': consec,
            'sectorPctChg': round(ret1, 2),
            'pct5d': round(pct5, 2),
            'status': status,
            'tier': out_tier,
            'distHigh': round(dist_high, 1),
            'ret20': round(ret20, 1) if ret20 is not None else None,
            'volRatio': vol_ratio,
            'lowVol': low_vol,
            'histPct': hist_pct,
            'distHigh250': round(dist_high250, 1),
            'histLow': hist_low,
            'histHigh': hist_high,
            'stocks': stocks,
        })
    d = f"{latest[:4]}-{latest[4:6]}-{latest[6:]}"
    if not items:
        return {'trade_date': d, 'summary': '今日无板块触发吸筹/启动/高潮信号，资金以观望为主。', 'items': [],
                'note': SCAN_POSITION_NOTE}
    rank_score = _scan_rank_scores(items, len(items))
    tier_adj = {'core': 30, 'mid': 0, 'high': -50, 'risk': 0}
    for it in items:
        it['score'] = round(it['consecutiveDays'] * 20 + rank_score[id(it)]
                            - (20 if it['pct5d'] > 8 else 0)
                            + tier_adj.get(it['tier'], 0)
                            + (10 if it.get('lowVol') else 0), 1)
    items.sort(key=lambda x: -x['score'])
    return {'trade_date': d, 'summary': _scan_summary(items), 'items': items,
            'note': SCAN_POSITION_NOTE}


def _find_bottom_leaders(pro, trade_date, sector, today_map, max_check=5):
    """率先脱离底部的龙头：今日行业主力净流入前 max_check 只，逐只拉近 60 日行情，
    筛选收盘价站上 20 日线 且 逼近/站上 60 日线（≥95%）且 距 60 日高点 <15%（率先走强）。
    2026-08-29 放宽：原要求严格站上 60 日线，底部启动初期的龙头常仍在 60 日线下方，
    导致板块龙头恒为空（08-28 水力发电/石油加工实证）。"""
    leaders = []
    start60 = (datetime.strptime(trade_date, '%Y%m%d') - timedelta(days=100)).strftime('%Y%m%d')
    for s in (today_map.get(sector) or [])[:max_check]:
        try:
            time.sleep(API_DELAY)
            df = pro.daily(ts_code=s['code'], start_date=start60, end_date=trade_date)
            if df is None or len(df) < 25:
                continue
            df = df.sort_values('trade_date')
            closes = df['close'].tolist()
            close = closes[-1]
            ma20 = sum(closes[-20:]) / 20
            ma60 = sum(closes[-60:]) / min(60, len(closes))
            high60 = df['high'].max()
            dist = (high60 / close - 1) * 100 if close else 999
            if close > ma20 and close >= ma60 * 0.95 and dist <= 15:
                ma_txt = '站上20/60日线' if close > ma60 else '站上20日线·逼近60日线'
                leaders.append({'name': s['name'], 'code': s['code'], 'pctChg': s['pct'],
                                'strength': f"{ma_txt}，距60日高点{dist:.0f}%"})
        except Exception as e:
            print(f"  Warning: bottom leader check failed for {s['code']}: {e}")
    leaders.sort(key=lambda x: -x['pctChg'])
    return leaders[:3]


def _pick_sector_leaders(pro, trade_date, sector, today_map, max_n=3):
    """板块龙头统一口径（bottomWatch 卡片与 dualAxes 趋势轴共用，禁止各算各的）：
    优先"率先脱离底部"趋势判定；无命中时扶正兜底——今日板块内主力净流入前 N（today_map）。
    返回 (leaders, via)，via: 'trend'=率先脱离底部 / 'inflow'=主力净流入口径。"""
    leaders = _find_bottom_leaders(pro, trade_date, sector, today_map)
    if leaders:
        return leaders[:max_n], 'trend'
    fallback = [{'name': s['name'], 'code': s['code'], 'pctChg': s['pct'],
                 'strength': '今日主力净流入居前（资金口径）'}
                for s in (today_map.get(sector) or [])[:max_n]]
    return fallback, 'inflow'


def build_bottom_watch(hist, pro, trade_date, today_map):
    """底部资金积聚监测（30日/60日双档）：长窗口 + 缓慢持续流入 + 价格底部 + 龙头先行。

    每档独立判定（同一口径，仅窗口长度不同）：
    - 窗口累计净流入 >0 且 ≥ 窗口累计成交额的 0.5%（有一定规模）
    - 净流入天数占比 ≥50%（缓慢持续）
    - 价格底部分位 <0.4（等权累计收益指数处于长期低位，未大幅上涨）
    - 近 5 日仍净流入（积聚仍在进行）
    60日档命中且30日档也命中 = 🔥双档共振（最扎实，排最前）。
    score = 持续性×40% + 累计流入排名分×40% + 底部深度×20%（双档 +30 优先分）。
    行业历史不足该档最低天数时该档不判定；全量历史不足 BOTTOM_MIN_DAYS 时输出 note"数据积累中"。
    """
    industries = set()
    for day in hist['days'].values():
        industries.update(day.get('sectors', {}).keys())
    n_days = len(hist['days'])
    latest = max(hist['days']) if hist['days'] else trade_date
    d = f"{latest[:4]}-{latest[4:6]}-{latest[6:]}"
    result = {'trade_date': d, 'days': n_days, 'windows': list(BOTTOM_TIERS),
              'thresholds': {'posRatio': int(BOTTOM_POS_RATIO * 100),
                             'pricePos': int(BOTTOM_PRICE_POS * 100),
                             'scalePct': BOTTOM_SCALE_PCT * 100,
                             'inflow5d': '仍为正'},
              'counts': {'both': 0, 'd30': 0, 'd60': 0}, 'items': []}
    if n_days < BOTTOM_MIN_DAYS:
        result['note'] = f'数据积累中（已积累 {n_days} 个交易日，满 {BOTTOM_MIN_DAYS} 天后开始判定）'
        return result
    if n_days < BOTTOM_TIER_MIN_ROWS[60]:
        result['note'] = f'60日档数据积累中（已积累 {n_days} 个交易日，随每日增量补足），当前仅判定30日档'
    items = []
    for ind in sorted(industries):
        rows = _history_series(hist, ind)
        if len(rows) < BOTTOM_TIER_MIN_ROWS[30]:
            continue
        inflow5 = sum(r[1] for r in rows[-5:])
        # 价格位置：等权累计收益指数在全部已积累历史（最多 250 日）区间中的分位
        idx = 1.0
        curve = []
        for r in rows:
            idx *= (1 + r[2] / 100.0)
            curve.append(idx)
        lo, hi = min(curve), max(curve)
        price_pos = (curve[-1] - lo) / (hi - lo) if hi > lo else 0.5
        hit = {}
        stat = {}
        for w in BOTTOM_TIERS:
            if len(rows) < BOTTOM_TIER_MIN_ROWS[w]:
                hit[w] = False
                continue
            win = rows[-w:]
            nets = [r[1] for r in win]
            inflow = sum(nets)
            amt = sum(r[3] for r in win)
            pos_ratio = sum(1 for x in nets if x > 0) / len(nets)
            stat[w] = (round(inflow, 2), round(pos_ratio * 100, 1))
            hit[w] = (inflow > 0 and inflow >= amt * BOTTOM_SCALE_PCT
                      and pos_ratio >= BOTTOM_POS_RATIO
                      and price_pos < BOTTOM_PRICE_POS and inflow5 > 0)
        if not (hit.get(30) or hit.get(60)):
            continue
        in30, pr30 = stat.get(30, (0.0, 0.0))
        in60, pr60 = stat.get(60, (0.0, 0.0))
        items.append({'sector': ind, 'hit30': bool(hit.get(30)), 'hit60': bool(hit.get(60)),
                      'both': bool(hit.get(30) and hit.get(60)),
                      'inflow30d': in30, 'inflow60d': in60,
                      'positiveRatio30': pr30, 'positiveRatio60': pr60,
                      'inflow5d': round(inflow5, 2),
                      'pricePosition': round(price_pos, 3)})
    if not items:
        return result
    m = len(items)
    # 排名分按主档口径：命中60日档用60日累计，否则用30日累计
    key_inflow = lambda x: x['inflow60d'] if x['hit60'] else x['inflow30d']
    key_ratio = lambda x: x['positiveRatio60'] if x['hit60'] else x['positiveRatio30']
    by_inflow = sorted(items, key=key_inflow, reverse=True)
    rank = {id(it): (m - 1 - i) / (m - 1) if m > 1 else 0.5 for i, it in enumerate(by_inflow)}
    for it in items:
        it['score'] = round(key_ratio(it) / 100 * 40 + rank[id(it)] * 40
                            + (1 - it['pricePosition']) * 20
                            + (30 if it['both'] else 0), 1)
    items.sort(key=lambda x: (-x['both'], -x['score']))
    items = items[:8]
    counts = {'both': sum(1 for i in items if i['both']),
              'd30': sum(1 for i in items if i['hit30'] and not i['hit60']),
              'd60': sum(1 for i in items if i['hit60'] and not i['hit30'])}
    result['counts'] = counts
    for it in items[:BOTTOM_LEADER_SECTORS]:
        it['leaders'], it['leaderVia'] = _pick_sector_leaders(pro, trade_date, it['sector'], today_map)
    parts = []
    both = [i['sector'] for i in items if i['both']]
    only30 = [i['sector'] for i in items if i['hit30'] and not i['hit60']]
    only60 = [i['sector'] for i in items if i['hit60'] and not i['hit30']]
    if both:
        parts.append(f"🔥双档共振（30日+60日持续积聚）：{'、'.join(both[:4])}")
    if only30:
        parts.append(f"30日档（较新积聚）：{'、'.join(only30[:4])}")
    if only60:
        parts.append(f"60日档（长期吸筹）：{'、'.join(only60[:4])}")
    result['items'] = items
    result['summary'] = (f"{len(items)} 个板块出现底部资金积聚信号——"
                         + '；'.join(parts)
                         + "。长周期资金缓慢流入且价格处于长期低位，关注率先走强的龙头。")
    return result


# ══════════ 总览漏斗：第2步·选龙头 + 第4步·排雷（2026-08-29 用户拍板新增） ══════════

MINE_MF_CACHE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                  'cache', 'mine_moneyflow_cache.json')
MINE_FINA_CACHE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                    'cache', 'mine_fundamental_cache.json')
MINE_FINA_PERIOD = '20260630'      # 基本面雷使用的最新报告期（中报）
MINE_KEYWORDS = ['处罚', '立案', '问询', '警示', '诉讼', '仲裁', '退市', '违规',
                 '减持', '冻结', '下修', '预亏', '商誉减值', '担保逾期']
_CONCEPT_EXCLUDE = ('昨日', '涨停', '连板', '新高', '新低', '破净', '含一字', 'ST', '退市', 'B股')


def _ensure_mf_cache(pro, trade_date):
    """主力资金流缓存（全市场，10 天滚动）：短线轴龙头排名 + 排雷资金雷共用。
    每晚 1 次全市场 moneyflow 调用（当日已缓存则 0 调用）。net_mf_amount 万元→亿。"""
    mf_cache = _load_json_cache(MINE_MF_CACHE_PATH, {})
    if trade_date not in mf_cache:
        try:
            time.sleep(API_DELAY)
            mf = pro.moneyflow(trade_date=trade_date)
            if mf is not None and len(mf):
                mf_cache[trade_date] = {r['ts_code']: round(float(r['net_mf_amount']) / 1e4, 2)
                                        for _, r in mf.iterrows()}
        except Exception as e:
            print(f"  Warning: moneyflow cache update failed: {e}")
        days_sorted = sorted(mf_cache)[-10:]
        mf_cache = {d: mf_cache[d] for d in days_sorted}
        _save_json_cache(MINE_MF_CACHE_PATH, mf_cache)
    return mf_cache


def _short_leaders(sector, today_map, mf_cache, max_n=3):
    """短线龙头：板块成员按近 5 日主力净流入（全市场缓存，0 额外调用）排名取前 N；
    缓存覆盖不足 2 只时回退今日主力净流入前 N（today_map 既有顺序）。"""
    members = today_map.get(sector) or []
    days = sorted(mf_cache)[-5:]
    scored = []
    for s in members[:12]:
        nets = [mf_cache[d][s['code']] for d in days if s['code'] in mf_cache.get(d, {})]
        if len(nets) >= 3:
            scored.append((sum(nets), s))
    if len(scored) < 2:
        return [{'name': s['name'], 'code': s['code'], 'pctChg': s['pct'],
                 'strength': '今日主力净流入居前（资金口径）'} for s in members[:max_n]]
    scored.sort(key=lambda x: -x[0])
    return [{'name': s['name'], 'code': s['code'], 'pctChg': s['pct'],
             'strength': f'近5日主力净流入{net:+.1f}亿'} for net, s in scored[:max_n]]


# ══════════ 宽基 ETF：趋势评估 + 宽基 VCP（2026-09-01 用户拍板新增） ══════════

BROAD_IDX_CACHE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                    'cache', 'broad_idx_cache.json')
# 9 大宽基 → 代表 ETF；任务102观察窗独立回补创业板50，不扩改本层与OSC_INDICES。
BROAD_ETF_MAP = [
    ('000300.SH', '沪深300',   '510300.SH', '华泰柏瑞沪深300ETF'),
    ('000016.SH', '上证50',    '510050.SH', '华夏上证50ETF'),
    ('000905.SH', '中证500',   '510500.SH', '南方中证500ETF'),
    ('000852.SH', '中证1000',  '512100.SH', '南方中证1000ETF'),
    ('000688.SH', '科创50',    '588000.SH', '华夏科创50ETF'),
    ('399006.SZ', '创业板指',  '159915.SZ', '易方达创业板ETF'),
    ('000510.SH', '中证A500',  '512050.SH', '华夏中证A500ETF'),
    ('000001.SH', '上证综指',  '510210.SH', '富国上证综指ETF'),
    ('399001.SZ', '深证成指',  '159903.SZ', '南方深证成份ETF'),
]


def _effective_batch_trade_date(trade_date, data):
    """盘前日期不得领先真实行情：优先本批sectorFlows有效日，否则用已确认行情最新日。"""
    requested = str(trade_date).replace('-', '')
    sector_date = str((data.get('sectorFlows') or {}).get('trade_date') or '').replace('-', '')
    if len(sector_date) == 8 and sector_date <= requested:
        return sector_date
    candidates = []
    for key in ('indexVol', 'etfShareRadar', 'nationalETFWatch'):
        value = str((data.get(key) or {}).get('trade_date') or '').replace('-', '')
        if len(value) == 8 and value <= requested:
            candidates.append(value)
    return max(candidates) if candidates else requested


def _broad_idx_bars(pro, trade_date, codes=None):
    """统一有效日增量；第6列amount供四层成交冰点，旧5列缓存自动回补。"""
    td = str(trade_date).replace('-', '')
    cache = _load_json_cache(BROAD_IDX_CACHE_PATH, {})
    codes = list(codes) if codes is not None else [c for c, _, _, _ in BROAD_ETF_MAP]
    prior_last = {tc: ((cache.get(tc) or [None])[-1][0] if cache.get(tc) else '') for tc in codes}
    try:
        time.sleep(API_DELAY)
        snap = pro.index_daily(trade_date=td)
        if snap is not None and len(snap):
            for _, r in snap.iterrows():
                tc = r['ts_code']
                if tc not in codes:
                    continue
                date = str(r['trade_date'])
                rows = cache.setdefault(tc, [])
                amount = round(float(r['amount']), 1) if pd.notna(r.get('amount')) else None
                if not rows or rows[-1][0] != date:
                    rows.append([date, round(float(r['close']), 3),
                                 round(float(r['high']), 3), round(float(r['low']), 3),
                                 round(float(r['vol']), 1), amount])
    except Exception as e:
        print(f"  Warning: broad idx daily batch failed for effective {td}: {e}")
    end_dt = datetime.strptime(td, '%Y%m%d')
    for tc in codes:
        rows = cache.get(tc, [])
        start = None
        amount_backfill = any(len(r) < 6 for r in rows[-320:])
        if len(rows) < 1100:
            start = (end_dt - timedelta(days=2200)).strftime('%Y%m%d')
        elif amount_backfill:
            start = (end_dt - timedelta(days=600)).strftime('%Y%m%d')
        elif prior_last[tc] and prior_last[tc] < td:
            gap_days = (end_dt - datetime.strptime(prior_last[tc], '%Y%m%d')).days
            # 批量快照失败时即使只缺1天也逐只补；快照成功仅对长缺口补，避免每日9次重复调用。
            if not rows or rows[-1][0] != td or gap_days > 4:
                start = (datetime.strptime(prior_last[tc], '%Y%m%d') + timedelta(days=1)).strftime('%Y%m%d')
        if start and start <= td:
            try:
                time.sleep(API_DELAY)
                df = pro.index_daily(ts_code=tc, start_date=start, end_date=td)
                if df is not None and len(df):
                    by_date = {r[0]: r for r in rows}
                    for _, r in df.sort_values('trade_date').iterrows():
                        date = str(r['trade_date'])
                        amount = round(float(r['amount']), 1) if pd.notna(r.get('amount')) else None
                        by_date[date] = [date, round(float(r['close']), 3),
                                         round(float(r['high']), 3), round(float(r['low']), 3),
                                         round(float(r['vol']), 1), amount]
                    rows = [by_date[d] for d in sorted(by_date)]
                    cache[tc] = rows
                    print(f'  broad idx {tc}: incremental {start}~{td}, latest {rows[-1][0]}')
            except Exception as e:
                print(f"  Warning: broad idx backfill failed for {tc}: {e}")
        cache[tc] = [r for r in cache.get(tc, []) if r[0] <= td][-1200:]
    _save_json_cache(BROAD_IDX_CACHE_PATH, cache)
    return cache


BROAD_ETF_CACHE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                    'cache', 'broad_etf_cache.json')
# 2026-09-26 用户拍板：50/300/500 置顶（只做不高估的 500/300/50 标的，直接买宽基 ETF）
BROAD_TOP3 = ['000016.SH', '000300.SH', '000905.SH']


def _broad_etf_bars(pro, trade_date):
    """9 只宽基代表 ETF 日线 OHLCV 缓存（fund_daily，[date, close, high, low, vol]，≤300 条滚动）。
    每晚 fund_daily(trade_date) 批量 1 次过滤 9 只；首次/缺历史逐只回补（≤9 次，一次性）。
    2026-09-26 月底大改版②：宽基买点直接对 ETF 行情算（枢轴价=ETF 价格，可直接下单口径）。"""
    cache = _load_json_cache(BROAD_ETF_CACHE_PATH, {})
    codes = [ec for _, _, ec, _ in BROAD_ETF_MAP]
    try:
        time.sleep(API_DELAY)
        snap = pro.fund_daily(trade_date=trade_date)
        if snap is not None and len(snap):
            for _, r in snap.iterrows():
                tc = r['ts_code']
                if tc not in codes:
                    continue
                rows = cache.setdefault(tc, [])
                if not rows or rows[-1][0] != trade_date:
                    rows.append([trade_date, round(float(r['close']), 4),
                                 round(float(r['high']), 4), round(float(r['low']), 4),
                                 round(float(r['vol']), 1)])
    except Exception as e:
        print(f"  Warning: broad etf daily batch failed: {e}")
    for tc in codes:
        rows = cache.get(tc, [])
        if len(rows) < 120:
            try:
                time.sleep(API_DELAY)
                start = (datetime.strptime(trade_date, '%Y%m%d') - timedelta(days=600)).strftime('%Y%m%d')
                df = pro.fund_daily(ts_code=tc, start_date=start, end_date=trade_date)
                if df is not None and len(df):
                    have = {r[0] for r in rows}
                    for _, r in df.sort_values('trade_date').iterrows():
                        if r['trade_date'] not in have:
                            rows.append([r['trade_date'], round(float(r['close']), 4),
                                         round(float(r['high']), 4), round(float(r['low']), 4),
                                         round(float(r['vol']), 1)])
                    rows.sort(key=lambda x: x[0])
                    cache[tc] = rows
            except Exception as e:
                print(f"  Warning: broad etf backfill failed for {tc}: {e}")
        cache[tc] = cache.get(tc, [])[-300:]
    _save_json_cache(BROAD_ETF_CACHE_PATH, cache)
    return cache


def _etf_form_state(ebars, tier):
    """宽基 ETF 形态五档（2026-09-26 用户口径）：
    高位发散 / 突破确认（收盘>枢轴且量≥50日均量×1.4）/ 临近枢轴（距枢轴≤3%）/
    构筑基底（平台成型，距枢轴 3~8%）/ 低波蓄势（未成型但近20日振幅≤8%且缩量）。
    返回 dict（state/pivot/distPct/volConfirm/invalidation/pattern/days）。"""
    if len(ebars) < 60:
        return {'state': '无形态', 'pattern': None}
    bars = [[r[0], r[2], r[3], r[1], r[4]] for r in ebars]  # (date, high, low, close, vol)
    close = ebars[-1][1]
    vol50 = sum(r[4] for r in ebars[-50:]) / 50
    last_vol = ebars[-1][4]
    v = _vcp_platform(bars)
    if tier == '高位':
        st = {'state': '高位发散', 'pattern': None}
    elif v and v['formed']:
        n = v['days']
        plat_lo = min(b[2] for b in bars[-n:])
        dist = v['distPct']
        if dist < -5:
            state = '高位发散'
        elif dist < 0:
            state = '突破确认' if last_vol >= vol50 * BREAKOUT_VOL_X else '突破待确认（未放量）'
        elif dist <= 3:
            state = '临近枢轴'
        else:
            state = '构筑基底'
        st = {'state': state, 'pattern': v['type'], 'days': v['days'],
              'pivot': v['pivot'], 'distPct': dist,
              'amplitude': v['amplitude'], 'volRatio': v.get('volRatio'),
              'volConfirm': round(vol50 * BREAKOUT_VOL_X, 0),
              'invalidation': round(plat_lo, 4)}
    else:
        recent = ebars[-20:]
        amp20 = (max(r[2] for r in recent) - min(r[3] for r in recent)) / min(r[3] for r in recent) * 100
        vol10 = sum(r[4] for r in ebars[-10:]) / 10
        if amp20 <= 8 and vol10 < vol50:
            st = {'state': '低波蓄势', 'pattern': None,
                  'amp20': round(amp20, 1), 'volRatio': round(vol10 / vol50, 2) if vol50 else None}
        else:
            st = {'state': '无形态', 'pattern': None}
    st['etfClose'] = close
    return st


def build_broad_watch(pro, trade_date, data):
    """宽基 ETF 趋势评估（趋势轴宽基组）+ 宽基 VCP 三档监测（第3步宽基分区+速览提示）。

    - 趋势位置层（与板块扫描同口径，用指数收盘）：高位=距60日高点>-3% 或 近20日涨幅>10%；
      低位=距60日高点≤-5% 且 近20日涨幅≤5%；其余=半路。
      低位且份额资金未流出=✅趋势候选；半路=观察；高位=仅展示标灰。
    - 份额资金：etfShareRadar 13 只雷达内 ETF 直接引用 5 日份额变化；雷达外标注"无份额监测"。
    - 波动率：引用 indexVol 的 HV20 近一年分位。
    - 宽基 VCP：复用 _vcp_platform（杯柄型/底部平台型同口径），状态三档——
      未突破·观察（成型但距枢轴≥5%，盯突破）、临近买点（距枢轴<5%）、已突破（收盘站上枢轴）。
    每晚新增调用：index_daily 批量 1 次（与 nt_upgrade 既有调用不同维度，独立缓存）。
    """
    effective_date = _effective_batch_trade_date(trade_date, data)
    d = f"{effective_date[:4]}-{effective_date[4:6]}-{effective_date[6:]}"
    cache = _broad_idx_bars(pro, effective_date)
    etf_cache = _broad_etf_bars(pro, effective_date)   # ETF同样不得用盘前领先日期空快照
    radar = {i['code']: i for i in (data.get('etfShareRadar') or {}).get('items', [])}
    vol_map = {i['code']: i for i in (data.get('indexVol') or {}).get('items', [])}
    trend_items, vcp_items = [], []
    # 展示顺序：上证50/沪深300/中证500 置顶，其余宽基排后（2026-09-26 用户拍板）
    ordered = sorted(BROAD_ETF_MAP,
                     key=lambda m: (BROAD_TOP3.index(m[0]) if m[0] in BROAD_TOP3 else 99))
    for ic, iname, ec, ename in ordered:
        rows = cache.get(ic, [])
        if len(rows) < 25:
            continue
        closes = [r[1] for r in rows]
        close = closes[-1]
        dist_high = round((close / max(closes[-60:]) - 1) * 100, 1)
        ret20 = round((close / closes[-21] - 1) * 100, 1) if len(closes) >= 21 else None
        year_closes = closes[-250:]
        price_pct1y = _pct_rank100(year_closes, close)
        dist_high250 = round((close / max(year_closes) - 1) * 100, 1)
        if dist_high > -3 or (ret20 is not None and ret20 > 10):
            tier = '高位'
        elif dist_high <= -5 and (ret20 is None or ret20 <= 5):
            tier = '低位'
        else:
            tier = '半路'
        ri = radar.get(ec)
        if ri:
            share5, share20 = ri.get('chg5Pct'), ri.get('chg20Pct')
            share_txt = f"份额5日{share5:+.1f}%" if share5 is not None else '份额无变化数据'
            flow_out = share5 is not None and share5 < 0
        else:
            share5 = share20 = None
            share_txt = '无份额监测'
            flow_out = False
        hv = (vol_map.get(ic) or {}).get('hvPct1y')
        if tier == '高位':
            status = '高位·仅展示'
        elif tier == '低位':
            status = '低位观察（份额流出）' if flow_out else '✅趋势候选'
        else:
            status = '观察'
        position_low = bool(tier == '低位' or (price_pct1y is not None and price_pct1y <= 30)
                            or dist_high250 <= -20)
        trend_items.append({'indexCode': ic, 'indexName': iname, 'etfCode': ec, 'etfName': ename,
                            'close': close, 'distHigh60': dist_high, 'ret20': ret20,
                            'pricePct1y': price_pct1y, 'distHigh250': dist_high250,
                            'positionLow': position_low, 'tier': tier,
                            'share5Pct': share5, 'share20Pct': share20,
                            'shareNote': share_txt, 'hvPct1y': hv, 'status': status})
        # ── 形态阶段 + ETF 买点（2026-09-26 改版②：枢轴/失效位直接对 ETF 日线算）──
        eb = etf_cache.get(ec, [])
        st = _etf_form_state(eb, tier)
        vcp_items.append({'indexCode': ic, 'indexName': iname, 'etfCode': ec, 'etfName': ename,
                          'pattern': st.get('pattern'), 'days': st.get('days'),
                          'pivot': st.get('pivot'), 'distPct': st.get('distPct'),
                          'amplitude': st.get('amplitude'), 'volRatio': st.get('volRatio'),
                          'state': st['state'], 'etfClose': st.get('etfClose'),
                          'volConfirm': st.get('volConfirm'), 'invalidation': st.get('invalidation'),
                          'breakoutConfirm': (f"收盘>{st['pivot']} 且成交量≥50日均量×1.4"
                                              f"（≈{st['volConfirm']:.0f}手）"
                                              if st.get('pivot') and st.get('volConfirm') else None),
                          'top3': ic in BROAD_TOP3})
    data['broadTrend'] = {
        'trade_date': d, 'items': trend_items,
        'note': ('位置层口径同板块扫描（高位=距60日高点>-3%或近20日>10%；低位=距高点≤-5%且20日≤5%）；'
                 '开窗位置另看近一年：250日（或可得最长）价格分位≤30%或距250日高点回撤≥20%也算低位；'
                 '低位且份额未流出=✅趋势候选；份额=etfShareRadar 5日份额变化，雷达外标"无份额监测"；'
                 '波动=HV20近一年分位（indexVol）')}
    data['broadVcp'] = {
        'trade_date': d, 'items': vcp_items,
        'note': ('宽基形态五档（2026-09-26 改版，上证50/沪深300/中证500置顶）：高位发散/突破确认（收盘>枢轴且量≥50日均量×1.4）/'
                 '临近枢轴（距枢轴≤3%）/构筑基底（平台成型距枢轴3~8%）/低波蓄势（近20日振幅≤8%且缩量）；'
                 '枢轴价/失效位直接对跟踪 ETF 日线计算（fund_daily），为可直接下单口径；'
                 '突破确认与失效位为形态参数，非操作建议')}
    # broadVcpDigest 字段已删除（2026-10-01 死字段清理：前端无任何渲染消费）
    print(f"  broadWatch: 趋势 {len(trend_items)} 只"
          f"（✅{sum(1 for i in trend_items if i['status'] == '✅趋势候选')}），"
          f"形态五档 "
          + '、'.join(f"{i['indexName']}:{i['state']}" for i in vcp_items[:4]))


# ══════════ BOLL99·RSI 宽基超买超卖粗略系统（2026-10-25 用户指令） ══════════
# 指标：BOLL 参数 99（日线+周线，2 倍标准差）、RSI14（Wilder）。
# 日线两阶段做多：①下破下轨+RSI<20=超卖观察（加分：钝化/底背离/破位放量后缩量）；
# ②收回下轨不再破+近 20 日地量后反弹+RSI 不再<20=日线抄底确认。
# 周线前提（必备过滤器）：A 未大幅击穿中轨（周收≥中轨×0.97）；B 击穿中轨≤4 周；
# C 多次徘徊下轨后收口（带宽≤26 周最大带宽×0.8）且周收不再破下轨。不满足→日线信号降级仅观察。
# BOLL前提通过后再分：周MA50>MA150>MA200=完整抄底窗口；未多头=超跌反弹观察（非趋势级做多）。
# 镜像顶部：突破上轨+RSI≥80=顶部风险；随后收回上轨下方+RSI 不再新高+量能异常
# （量>50 日均量×1.5）=强硬减仓警报（最高优先级，压过一切板块个股信号）。
OSC_INDICES = [('000016.SH', '上证50'), ('000300.SH', '沪深300'), ('000905.SH', '中证500'),
               ('000852.SH', '中证1000'), ('000688.SH', '科创50'), ('399006.SZ', '创业板指')]


def _rsi_series(closes, n=14):
    """Wilder RSI：首个 n 日均值起步，之后平滑递推。"""
    out = [None] * len(closes)
    if len(closes) <= n:
        return out
    gains = losses = 0.0
    for i in range(1, n + 1):
        ch = closes[i] - closes[i - 1]
        gains += max(ch, 0); losses += max(-ch, 0)
    ag, al = gains / n, losses / n
    out[n] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    for i in range(n + 1, len(closes)):
        ch = closes[i] - closes[i - 1]
        ag = (ag * (n - 1) + max(ch, 0)) / n
        al = (al * (n - 1) + max(-ch, 0)) / n
        out[i] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    return out


def _weekly_rsi6_evidence(rows, trade_date):
    """统一复用本文件Wilder实现，避免RSI6算法漂移。"""
    return weekly_rsi6_evidence(rows, trade_date, _rsi_series)


def _boll_series(closes, n=99, k=2.0):
    """BOLL(n,k)：返回 (mid, upper, lower) 三个等长数组，前 n-1 个为 None。"""
    mid = [None] * len(closes); up = [None] * len(closes); lo = [None] * len(closes)
    for i in range(n - 1, len(closes)):
        seg = closes[i - n + 1:i + 1]
        m = sum(seg) / n
        sd = (sum((x - m) ** 2 for x in seg) / n) ** 0.5
        mid[i] = m; up[i] = m + k * sd; lo[i] = m - k * sd
    return mid, up, lo


def _osc_weekly_bars(rows):
    """按 ISO 周重采样：[周首交易日, 周末交易日, close, high, low, vol]。"""
    wkey = pd.to_datetime(pd.Series([r[0] for r in rows]), format='%Y%m%d').dt.strftime('%G%V')
    bars = []
    for k, r in zip(wkey, rows):
        if bars and bars[-1][0] == k:
            b = bars[-1]
            b[2] = r[0]; b[3] = r[1]
            b[4] = max(b[4], r[2]); b[5] = min(b[5], r[3]); b[6] += r[4]
        else:
            bars.append([k, r[0], r[0], r[1], r[2], r[3], r[4]])
    return bars


def _osc_weekly_gate(wcloses, wlows):
    """周线前提（最近已完成周线）：返回 (通过与否, 说明)。wcloses/wlows 为已完成周线序列。"""
    if len(wcloses) < 99:
        return False, '周线数据不足 99 周'
    mid, up, lo = _boll_series(wcloses, 99, 2.0)
    c, m, l = wcloses[-1], mid[-1], lo[-1]
    if c >= m * 0.97:
        return True, f'周线未大幅击穿中轨（周收/中轨={c / m:.3f}）'
    # 连续低于中轨的周数（含最近完成周）
    below = 0
    for i in range(len(wcloses) - 1, -1, -1):
        if mid[i] is not None and wcloses[i] < mid[i]:
            below += 1
        else:
            break
    if below <= 4:
        return True, f'周线击穿中轨仅 {below} 周（≤4 周）'
    width = [(up[i] - lo[i]) / mid[i] if mid[i] else None for i in range(len(wcloses))]
    w26 = [x for x in width[-26:] if x]
    hover = sum(1 for i in range(max(98, len(wcloses) - 26), len(wcloses)) if wlows[i] <= lo[i] * 1.01)
    if w26 and hover >= 2 and width[-1] <= max(w26) * 0.8 and c >= l:
        return True, f'周线多次徘徊下轨后收口（带宽 {width[-1]:.3f}≤26 周峰值×0.8）且不再破下轨'
    return False, f'周线跌破中轨已 {below} 周且未收口（周收/中轨={c / m:.3f}）'


def _osc_weekly_ma(wcloses):
    """最近已完成周线的 MA50/150/200 多头排列证据；不足200周不得视为通过。"""
    if len(wcloses) < 200:
        return {'weeklyMaBull': False, 'weeklyMa50': None, 'weeklyMa150': None,
                'weeklyMa200': None, 'weeklyMaNote': '周线不足200周，MA趋势前提未通过'}
    ma50 = sum(wcloses[-50:]) / 50
    ma150 = sum(wcloses[-150:]) / 150
    ma200 = sum(wcloses[-200:]) / 200
    bull = ma50 > ma150 > ma200
    note = (f"周线MA多头排列（MA50 {ma50:.2f} > MA150 {ma150:.2f} > MA200 {ma200:.2f}）"
            if bull else
            f"周线MA未多头（MA50 {ma50:.2f} / MA150 {ma150:.2f} / MA200 {ma200:.2f}）")
    return {'weeklyMaBull': bull, 'weeklyMa50': round(ma50, 3),
            'weeklyMa150': round(ma150, 3), 'weeklyMa200': round(ma200, 3),
            'weeklyMaNote': note}


def _osc_replay(rows):
    """逐日回放状态机。rows=[date, close, high, low, vol] 升序。
    返回每日状态字典列表（state/rsi/dist 轨/背离/地量/周线前提等证据）。
    state ∈ 中性 / 超卖观察 / 超卖观察(仅观察) / 超跌反弹观察 / 完整抄底窗口 / 顶部风险 / 强硬减仓。"""
    closes = [r[1] for r in rows]; highs = [r[2] for r in rows]
    lows = [r[3] for r in rows]; vols = [r[4] for r in rows]
    n = len(rows)
    mid, up, lo = _boll_series(closes, 99, 2.0)
    rsi = _rsi_series(closes, 14)
    vol20 = [None] * n; vol50 = [None] * n
    for i in range(n):
        if i >= 19:
            vol20[i] = sum(vols[i - 19:i + 1]) / 20
        if i >= 49:
            vol50[i] = sum(vols[i - 49:i + 1]) / 50
    wbars = _osc_weekly_bars(rows)
    # 每日所属周 index（wbars 的 start/end 日期）
    wk_of_day = []
    wi = 0
    for r in rows:
        while wi + 1 < len(wbars) and wbars[wi + 1][1] <= r[0]:
            wi += 1
        wk_of_day.append(wi)
    out = []
    os_ep = None; top_ep = None
    gate_cache = {}
    ma_cache = {}
    for t in range(n):
        state, ev = '中性', {}
        if t >= 98 and rsi[t] is not None:
            c, m, u, l, r14 = closes[t], mid[t], up[t], lo[t], rsi[t]
            # BOLL与MA前提均只用最近已完成周，不引用当日所在的未完成周。
            wi = wk_of_day[t]
            if wi not in gate_cache:
                wc = [b[3] for b in wbars[:wi]]
                wl = [b[5] for b in wbars[:wi]]
                gate_cache[wi] = _osc_weekly_gate(wc, wl) if wc else (False, '周线数据不足')
                ma_cache[wi] = _osc_weekly_ma(wc)
            gate, gate_note = gate_cache[wi]
            ma_ev = ma_cache[wi]
            lowvol = vol20[t] is not None and vols[t] == min(vols[max(0, t - 19):t + 1])
            # ── 顶部镜像 ──
            if top_ep is None and c > u and r14 >= 80:
                start = max(0, t - 60)
                prior_rsi = [x for x in rsi[start:t] if x is not None]
                top_ep = {'start': t, 'rsi_high': r14, 'price_high': c, 'trig': None,
                          'prev_price_high': max(highs[start:t]) if t > start else c,
                          'prev_rsi_high': max(prior_rsi) if prior_rsi else r14,
                          'divBear': False}
            if top_ep is not None:
                ep = top_ep
                # 价格创 episode 新高、RSI 未同步创新高 = 顶背离证据。
                if c > ep['price_high'] and r14 < ep['rsi_high']:
                    ep['divBear'] = True
                ep['price_high'] = max(ep['price_high'], c)
                ep['rsi_high'] = max(ep['rsi_high'], r14)
                vol_abn = vol50[t] is not None and vols[t] > vol50[t] * 1.5
                if ep['trig'] is None and c < u and r14 < ep['rsi_high'] and vol_abn:
                    ep['trig'] = t                      # 收回上轨+RSI 不再新高+量能异常
                if c < m:                                    # 回归中轨=顶部 episode 结束
                    top_ep = None
                elif ep['trig'] is not None and t - ep['trig'] > 10:
                    top_ep = None                            # 警报 10 个交易日后解除
            # ── 超卖两阶段 ──
            if os_ep is None and c < l and r14 < 20:
                start = max(0, t - 60)
                prior = closes[start:t]
                prev_i = start + prior.index(min(prior)) if prior else t
                os_ep = {'start': t, 'rsi_low': r14, 'price_low': c,
                         'prev_lo': closes[prev_i], 'prev_rsi': rsi[prev_i] if rsi[prev_i] is not None else 100,
                         'break_vol': bool(vol20[t] and vols[t] > vol20[t] * 1.5),
                         'lowvol_t': None, 'stage2': False, 'flat': 0, 'divBull': False}
            if os_ep is not None:
                ep = os_ep
                new_low = c < ep['price_low']
                initial_div = t == ep['start'] and c < ep['prev_lo'] and r14 > ep['prev_rsi']
                if (new_low and r14 > ep['rsi_low']) or initial_div:
                    ep['divBull'] = True
                if new_low:
                    ep['lowvol_t'] = None                  # 创新低后须重新等待地量
                if c < l:
                    ep['stage2'] = False                   # 收回下轨后再破，抄底确认失效
                ep['price_low'] = min(ep['price_low'], c)
                ep['rsi_low'] = min(ep['rsi_low'], r14)
                ep['flat'] = ep['flat'] + 1 if r14 < 25 else 0
                if lowvol and ep['lowvol_t'] is None:
                    ep['lowvol_t'] = t
                if ep['lowvol_t'] is not None and ep['lowvol_t'] < t:
                    if (c > l and c > closes[ep['lowvol_t']] and r14 >= 20
                            and c > closes[t - 1] and t - ep['start'] <= 40):
                        ep['stage2'] = True                     # 收回下轨+地量后反弹+RSI≥20
                if c > m or t - ep['start'] > 60:
                    os_ep = None                               # 回归中轨/超时=episode 结束
            # ── 状态裁决（顶部优先级最高）──
            if top_ep is not None and top_ep['trig'] is not None:
                state = '强硬减仓'
            elif top_ep is not None:
                state = '顶部风险'
            elif os_ep is not None and os_ep['stage2']:
                if not gate:
                    state = '超卖观察(仅观察)'
                elif ma_ev['weeklyMaBull']:
                    state = '完整抄底窗口'
                else:
                    state = '超跌反弹观察'
            elif os_ep is not None:
                state = '超卖观察'
            ev = {'rsi': round(r14, 1), 'distLower': round((c / l - 1) * 100, 1),
                  'distUpper': round((c / u - 1) * 100, 1), 'lowVol': bool(lowvol),
                  'weeklyGate': bool(gate), 'weeklyNote': gate_note, **ma_ev,
                  'divBull': bool(os_ep and os_ep.get('divBull')),
                  'divBear': bool(top_ep and top_ep.get('divBear')),
                  'flatRsi': int(os_ep['flat']) if os_ep else 0,
                  'volShrink': bool(os_ep and os_ep['break_vol'] and vol20[t] and vols[t] < vol20[t] * 0.9)}
        out.append({'date': rows[t][0], 'close': closes[t], 'state': state, **ev})
    return out


OSC_COMMENT = {
    '强硬减仓': '收回上轨下方+RSI 不再新高+量能异常：强硬减仓警报（状态信号，非仓位建议）',
    '顶部风险': '价格突破 BOLL99 上轨且 RSI≥80：顶部风险，不能做多',
    '完整抄底窗口': '日线确认+周线BOLL前提+周MA50>MA150>MA200：完整抄底窗口→寻找板块题材个股',
    '超跌反弹观察': '日线确认且周线BOLL前提通过，但周MA未多头：抢反弹性质，非趋势级做多',
    '超卖观察(仅观察)': '日线抄底形态出现但周线BOLL前提未通过：降级仅观察，不开抄底窗口',
    '超卖观察': '下破 BOLL99 下轨+RSI<20：下跌超卖观察，等地量+收回下轨确认',
    '中性': '未触发超卖、抄底或顶部状态条件：中性',
}


EXTREME_REBOUND_MIN_OVERSOLD = 2
EXTREME_REBOUND_MAX_DAYS = 5
EXTREME_REBOUND_LOOKBACK = 20
EXTREME_REBOUND_CORE = {'上证50', '沪深300', '中证500'}


def _extreme_rebound_decision(observation, current_date, previous=None, trading_days=None):
    """任一六宽基当周动态Wilder RSI6<=20即open；离开区域立即回退，不延续旧状态。"""
    details = []
    for item in (observation or {}).get('items') or []:
        if not item.get('rsiPass'):
            continue
        details.append({
            'indexCode': item.get('indexCode'), 'indexName': item.get('indexName'),
            'dynamicWeeklyRsi6': item.get('dynamicWeeklyRsi6'),
            'dynamicWeeklyRsiDate': item.get('dynamicWeeklyRsiDate'),
            'previousWeeklyRsi6': item.get('previousWeeklyRsi6'),
            'weeklyRsi6': item.get('weeklyRsi6'),
            'previousWeeklyRsiDate': item.get('previousWeeklyRsiDate'),
            'weeklyRsiDate': item.get('weeklyRsiDate'), 'dailyDate': item.get('dailyDate'),
        })
    triggers = [x['indexName'] for x in details]
    active = bool((observation or {}).get('active') and details)
    if active:
        evidence = '、'.join(f"{x['indexName']} {x['dynamicWeeklyRsiDate']} 当周动态RSI6={x['dynamicWeeklyRsi6']:.2f}≤20"
                             for x in details)
        reason = f'当周动态RSI6进入20以下区域，强制开窗：{evidence}；周内会变化，不是趋势反转或买点'
    else:
        reason = '六宽基当周动态RSI6均未处于20以下区域，或行情缺失/不新鲜；不开窗且不延续旧active状态'
    return {
        'active': active, 'qualified': active, 'expired': False, 'pendingConfirmation': False,
        'extremeEvidence': details, 'triggerDetails': details, 'triggerIndices': triggers,
        'topRisks': [], 'blockedBy': [],
        'startedDate': (f'{current_date[:4]}-{current_date[4:6]}-{current_date[6:]}' if active else None),
        'tradeDate': current_date, 'elapsedDays': 0,
        'remainingDays': 1 if active else 0, 'maxDays': None, 'lookbackDays': None,
        'reason': reason,
    }


def build_broad_osc(data):
    """六宽基 BOLL99·RSI 超买超卖系统；另留近20日超卖证据供独立临时窗。"""
    cache = _load_json_cache(BROAD_IDX_CACHE_PATH, {})
    items = []
    extreme_evidence = []
    latest = ''
    for ic, iname in OSC_INDICES:
        rows = cache.get(ic) or []
        if len(rows) < 120:
            continue
        latest = max(latest, rows[-1][0])
        series = _osc_replay(rows)
        cur = series[-1]
        oversold_dates = [r['date'] for r in series[-EXTREME_REBOUND_LOOKBACK:]
                          if r['state'] in ('超卖观察', '超卖观察(仅观察)')]
        if oversold_dates:
            extreme_evidence.append({
                'indexCode': ic, 'indexName': iname, 'currentState': cur['state'],
                'oversoldDates': oversold_dates, 'latestOversoldDate': oversold_dates[-1],
                'lookbackDays': EXTREME_REBOUND_LOOKBACK,
                'evidence': '历史序列近20个交易日内曾进入超卖观察（含仅观察）'})
        j = len(series) - 2
        while j >= 0 and series[j]['state'] == cur['state']:
            j -= 1
        since = series[j + 1]['date'] if j + 1 < len(series) else series[0]['date']
        items.append({'indexCode': ic, 'indexName': iname, 'close': cur['close'],
                      'state': cur['state'], 'comment': OSC_COMMENT[cur['state']],
                      'since': since, **{k: v for k, v in cur.items()
                      if k not in ('date', 'close', 'state')}})
    buy = [i['indexName'] for i in items if i['state'] == '完整抄底窗口']
    rebound = [i['indexName'] for i in items if i['state'] == '超跌反弹观察']
    sell = [i['indexName'] for i in items if i['state'] == '强硬减仓']
    triggers = [x for x in buy if x in EXTREME_REBOUND_CORE]
    trade_date = f'{latest[:4]}-{latest[4:6]}-{latest[6:]}' if latest else None
    data['broadOsc'] = {
        'trade_date': trade_date, 'items': items,
        'buyWindows': buy, 'reboundWatch': rebound, 'sellAlerts': sell,
        'topAlert': bool(sell), 'extremeEvidence': extreme_evidence,
        'triggerIndices': triggers,
        'note': ('BOLL99（日线+周线，2σ）+RSI14 超买超卖粗略系统（2026-10-25 用户口径）：'
                 '超卖观察=下破下轨+RSI<20；完整抄底窗口=收回下轨+近20日地量后反弹+RSI≥20'
                 ' +周线BOLL前提通过+周MA50>MA150>MA200；周MA未多头=超跌反弹观察（抢反弹性质，非趋势级做多）；'
                 '周线BOLL前提不满足=超卖观察(仅观察)；顶部风险=突破上轨+RSI≥80；'
                 '强硬减仓=收回上轨+RSI不再新高+量>50日均×1.5（最高优先级）。'
                 '极端修复证据另取_osc_replay历史序列近20日超卖观察（含仅观察），不只看当前状态；'
                 '状态信号非操作建议，不指导仓位比例')}
    print('  broadOsc: ' + '，'.join(f"{i['indexName']}:{i['state']}" for i in items))


# ══════════ 六宽基完成周 Wilder RSI6 收复20观察证据 ══════════
OBSERVATION_INDICES = [('000016.SH', '上证50'), ('000300.SH', '沪深300'), ('000510.SH', '中证A500'),
                       ('000905.SH', '中证500'), ('000688.SH', '科创50'), ('399673.SZ', '创业板50')]
OBSERVATION_MIN_QUALIFIED = 1
OBSERVATION_VALUATION_MAX_PCT = 20.0
OBSERVATION_VALUATION_MIN_OBS = 500
OBSERVATION_VALUATION_MAX_AGE_DAYS = 10
BROAD_VALUATION_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                    'cache', 'broad_valuation.json')


def _broad_weekly_rsi(trade_date, idx_cache=None):
    """六宽基当周动态RSI6；只有≤20且最新行情日等于本批有效日才通过。"""
    td = str(trade_date).replace('-', '')
    idx_cache = _load_json_cache(BROAD_IDX_CACHE_PATH, {}) if idx_cache is None else idx_cache
    return [{'indexCode': code, 'indexName': name,
             **_weekly_rsi6_evidence(idx_cache.get(code) or [], td)}
            for code, name in OBSERVATION_INDICES]


WINDOW_VALUATION_YEARS = 5
WINDOW_VALUATION_MIN_YEARS = 4
WINDOW_VALUATION_MIN_OBS = 500
WINDOW_VALUATION_A500_MIN_YEARS = 2
WINDOW_VALUATION_A500_MIN_OBS = 400
WINDOW_OPEN_SCORE = 60.0

from window_four_pillars import WINDOW_ETF_MAP, build_market_evidence as _four_pillar_market_evidence


def _window_market_evidence(data):
    """读取本批既有缓存，不新增行情请求；缺数只记0分并在理由中明示。"""
    reference = ((data.get('broadObservation') or {}).get('tradeDate')
                 or (data.get('funnel') or {}).get('trade_date') or '')
    observations = (data.get('broadObservation') or {}).get('items') or []
    index_cache = _load_json_cache(BROAD_IDX_CACHE_PATH, {})
    etf_cache = _etf_cache_load().get('watch') or {}
    margin_daily = ((data.get('bondData') or {}).get('marginTrading') or {}).get('windowDaily') or []
    return _four_pillar_market_evidence(observations, index_cache, etf_cache, margin_daily, reference)


def _window_valuation_requirements(code):
    """A500上市历史较短，按实际两年以上样本计算；其他宽基仍至少四年。"""
    if code == '000510.SH':
        return WINDOW_VALUATION_A500_MIN_YEARS, WINDOW_VALUATION_A500_MIN_OBS
    return WINDOW_VALUATION_MIN_YEARS, WINDOW_VALUATION_MIN_OBS


def _broad_valuation_center(rows, fresh=False, min_years=WINDOW_VALUATION_MIN_YEARS,
                            min_obs=WINDOW_VALUATION_MIN_OBS):
    """近五年PE/PB各自均值±2σ；按指数自身最低历史要求决定开窗资格。"""
    empty = {
        'windowStart': None, 'windowObservations': 0, 'windowYears': 0.0,
        'windowFullHistory': False, 'windowEligible': False,
        'peMean5y': None, 'peSd5y': None, 'peLower5y': None, 'peUpper5y': None, 'peZ5y': None,
        'pbMean5y': None, 'pbSd5y': None, 'pbLower5y': None, 'pbUpper5y': None, 'pbZ5y': None,
        'valuationZ5y': None, 'valuationBaseScore': None,
        'windowReason': '估值历史缺失，暂不开窗',
    }
    if not rows:
        return empty
    latest = rows[-1]
    cutoff = (pd.Timestamp(latest[0]) - pd.DateOffset(years=WINDOW_VALUATION_YEARS)).strftime('%Y%m%d')
    history = [r for r in rows if cutoff <= r[0] <= latest[0]]
    if len(history) < 2:
        return empty
    years = (datetime.strptime(latest[0], '%Y%m%d') - datetime.strptime(history[0][0], '%Y%m%d')).days / 365.2425
    pe_values, pb_values = [r[1] for r in history], [r[2] for r in history]
    pe_mean, pb_mean = statistics.mean(pe_values), statistics.mean(pb_values)
    pe_sd, pb_sd = statistics.pstdev(pe_values), statistics.pstdev(pb_values)
    pe_z = (latest[1] - pe_mean) / pe_sd if pe_sd > 0 else None
    pb_z = (latest[2] - pb_mean) / pb_sd if pb_sd > 0 else None
    required_start = pd.Timestamp(latest[0]) - pd.DateOffset(years=min_years)
    full_history = pd.Timestamp(history[0][0]) <= required_start and len(history) >= min_obs
    eligible = bool(fresh and full_history and pe_z is not None and pb_z is not None)
    z = (pe_z + pb_z) / 2 if eligible else None
    base_score = round(max(0.0, min(100.0, 50.0 - 25.0 * z)), 1) if z is not None else None
    if not fresh:
        reason = '估值数据陈旧，暂不开窗'
    elif not full_history:
        reason = f'可得历史仅{years:.1f}年/{len(history)}个有效日，不足{min_years}年/{min_obs}个有效日，暂不开窗'
    elif not eligible:
        reason = 'PE/PB波动样本无效，暂不开窗'
    else:
        reason = f'近{years:.1f}年PE/PB综合偏离{z:+.2f}σ，估值主分{base_score:.0f}'
    return {
        'windowStart': history[0][0], 'windowObservations': len(history), 'windowYears': round(years, 1),
        'windowFullHistory': full_history, 'windowEligible': eligible,
        'peMean5y': round(pe_mean, 4), 'peSd5y': round(pe_sd, 4),
        'peLower5y': round(pe_mean - 2 * pe_sd, 4), 'peUpper5y': round(pe_mean + 2 * pe_sd, 4),
        'peZ5y': round(pe_z, 3) if pe_z is not None else None,
        'pbMean5y': round(pb_mean, 4), 'pbSd5y': round(pb_sd, 4),
        'pbLower5y': round(pb_mean - 2 * pb_sd, 4), 'pbUpper5y': round(pb_mean + 2 * pb_sd, 4),
        'pbZ5y': round(pb_z, 3) if pb_z is not None else None,
        'valuationZ5y': round(z, 3) if z is not None else None,
        'valuationBaseScore': base_score, 'windowReason': reason,
    }


def _broad_valuation_gate(pro, trade_date):
    """Tushare日频PE/PB：保留十年原始字段，第0步另算近五年中枢与2σ极值。"""
    td = str(trade_date).replace('-', '')
    cache = _load_json_cache(BROAD_VALUATION_PATH, {})
    cached_rows = cache.get('rows') or {}
    output_rows = {}
    items = []
    for code, name in OBSERVATION_INDICES:
        normalized = {}
        for row in cached_rows.get(code) or []:
            try:
                date, pe, pb = str(row[0]), float(row[1]), float(row[2])
                if len(date) == 8 and date <= td and pe > 0 and pb > 0:
                    normalized[date] = [date, pe, pb]
            except (IndexError, TypeError, ValueError):
                continue
        rows = [normalized[d] for d in sorted(normalized)]
        error = None
        latest_cached = rows[-1][0] if rows else ''
        if latest_cached < td:
            start = ((datetime.strptime(latest_cached, '%Y%m%d') + timedelta(days=1)).strftime('%Y%m%d')
                     if latest_cached else
                     (datetime.strptime(td, '%Y%m%d') - timedelta(days=3653)).strftime('%Y%m%d'))
            try:
                time.sleep(API_DELAY)
                frame = pro.index_dailybasic(ts_code=code, start_date=start, end_date=td,
                                             fields='ts_code,trade_date,pe_ttm,pb')
                if frame is not None and len(frame):
                    for _, r in frame.iterrows():
                        date = str(r['trade_date'])
                        if (date <= td and pd.notna(r['pe_ttm']) and pd.notna(r['pb'])
                                and float(r['pe_ttm']) > 0 and float(r['pb']) > 0):
                            normalized[date] = [date, float(r['pe_ttm']), float(r['pb'])]
                elif not rows:
                    error = f'{code} index_dailybasic无有效返回'
            except Exception as exc:
                error = str(exc)[:240]
                print(f'  Warning: broad valuation {code} failed: {error[:100]}')
        rows = [normalized[d] for d in sorted(normalized)]
        output_rows[code] = rows
        base = {'indexCode': code, 'indexName': name, 'source': 'Tushare index_dailybasic',
                'peTtm': None, 'pb': None, 'pePct10y': None, 'pbPct10y': None,
                'valuationDate': None, 'observations': 0, 'historyStart': None,
                'sufficientHistory': False, 'fresh': False, 'valuationLow': False,
                'dataError': error}
        if not rows:
            items.append({**base, **_broad_valuation_center([], False),
                          'reason': '估值数据缺失，观察窗锁门' + (f'：{error}' if error else '')})
            continue
        latest = rows[-1]
        cutoff = (pd.Timestamp(latest[0]) - pd.DateOffset(years=10)).strftime('%Y%m%d')
        history = [r for r in rows if cutoff <= r[0] <= latest[0]]
        observations = len(history)
        pe, pb = latest[1], latest[2]
        pe_pct = sum(r[1] <= pe for r in history) / observations * 100
        pb_pct = sum(r[2] <= pb for r in history) / observations * 100
        age_days = (datetime.strptime(td, '%Y%m%d') - datetime.strptime(latest[0], '%Y%m%d')).days
        fresh = 0 <= age_days <= OBSERVATION_VALUATION_MAX_AGE_DAYS
        sufficient = observations >= OBSERVATION_VALUATION_MIN_OBS
        low = bool(fresh and sufficient and pe_pct <= OBSERVATION_VALUATION_MAX_PCT
                   and pb_pct <= OBSERVATION_VALUATION_MAX_PCT)
        if not fresh:
            reason = f'估值日期{latest[0]}距本批{td}共{age_days}天，超过{OBSERVATION_VALUATION_MAX_AGE_DAYS}天，锁门'
        elif not sufficient:
            reason = f'估值历史仅{observations}日，不足{OBSERVATION_VALUATION_MIN_OBS}日，锁门'
        else:
            reason = f'PE_TTM/PB自身历史（最长10年）分位={pe_pct:.1f}%/{pb_pct:.1f}%' + ('，均≤20%' if low else '，未同时≤20%')
        if error:
            reason += f'；本次更新失败，使用缓存：{error[:100]}'
        min_years, min_obs = _window_valuation_requirements(code)
        center = _broad_valuation_center(rows, fresh, min_years, min_obs)
        items.append({**base, 'peTtm': round(pe, 4), 'pb': round(pb, 4),
                      'pePct10y': round(pe_pct, 1), 'pbPct10y': round(pb_pct, 1),
                      'valuationDate': latest[0], 'observations': observations,
                      'historyStart': history[0][0], 'sufficientHistory': sufficient,
                      'fresh': fresh, 'ageDays': age_days, 'valuationLow': low,
                      **center, 'reason': reason})
    _save_json_cache(BROAD_VALUATION_PATH, {
        'source': 'Tushare index_dailybasic', 'updated': td,
        'method': ('原始缓存保留最长10年日频PE_TTM/PB；第0步按最新有效日前5年均值±2σ计算；'
                   '中证A500按实际历史至少2年且400个有效日，其他宽基至少4年且500个有效日'),
        'rows': output_rows})
    return items


def _broad_observation_decision(weekly_items, valuation_items, trade_date):
    """任一六宽基当周动态RSI6<=20决定临时窗资格；估值只参与普通standardWindow。"""
    weekly = {x['indexCode']: x for x in weekly_items or []}
    valuation = {x['indexCode']: x for x in valuation_items or []}
    items = []
    for code, name in OBSERVATION_INDICES:
        w = weekly.get(code) or {'weeklyRsi6': None, 'previousWeeklyRsi6': None,
                                 'dynamicWeeklyRsi6': None, 'dynamicWeeklyRsiDate': None,
                                 'rsiPass': False, 'rsiReason': '当周动态周RSI6缺失'}
        v = valuation.get(code) or {'pePct10y': None, 'pbPct10y': None,
                                    'valuationLow': False, 'reason': '估值缺失（普通窗不计分）'}
        items.append({'indexCode': code, 'indexName': name, **w, **v,
                      'rsiReason': w.get('rsiReason'), 'valuationReason': v.get('reason'),
                      'reason': w.get('rsiReason'), 'qualified': bool(w.get('rsiPass'))})
    triggers = [x['indexName'] for x in items if x['qualified']]
    active = len(triggers) >= OBSERVATION_MIN_QUALIFIED
    reason = (f'当周动态RSI6进入20以下区域：{len(triggers)}只=' + '、'.join(triggers) + '；周内会变化'
              if active else '六宽基当周动态RSI6均未进入20以下区域，不开窗')
    return {'active': active, 'label': '当周动态RSI6进入20以下区域', 'tradeDate': trade_date,
            'requiredCount': OBSERVATION_MIN_QUALIFIED, 'qualifiedCount': len(triggers),
            'qualifiedIndices': triggers, 'items': items, 'reason': reason,
            'note': ('上证50、沪深300、中证A500、中证500、科创50、创业板50；任一指数包含最新交易日所在未完结周的'
                     'Wilder RSI6≤20且行情日等于本批有效日即满足；399300/000300不重复。'
                     '临时窗只看当前是否处于≤20区域；全部>20即关闭，不延续旧active状态。'
                     'PE/PB参与普通standardWindow，但不否决RSI6极端临时窗；本证据不是趋势反转或买点。')}


def build_broad_observation(pro, trade_date, data):
    effective = _effective_batch_trade_date(trade_date, data)
    idx_cache = _broad_idx_bars(pro, effective, codes=[c for c, _ in OBSERVATION_INDICES])
    weekly = _broad_weekly_rsi(effective, idx_cache)
    # 估值进入普通窗口矩阵，但其失败/分位/数量均不进入RSI6临时窗链。
    valuation = _broad_valuation_gate(pro, effective)
    data['broadObservation'] = _broad_observation_decision(weekly, valuation, effective)
    print('  broadObservation: ' + data['broadObservation']['reason'])


def _window_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _window_float(value):
    try:
        number = float(value)
        return number if pd.notna(number) else None
    except (TypeError, ValueError):
        return None


def _window_date(value):
    text = str(value or '')[:10]
    for fmt in ('%Y-%m-%d', '%Y%m%d'):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            pass
    return None


def _window_fresh(value, reference):
    date, ref = _window_date(value), _window_date(reference)
    if not date or not ref:
        return False
    age = (ref - date).days
    return 0 <= age <= OBSERVATION_VALUATION_MAX_AGE_DAYS


def _window_liquidity(data):
    """债市实际参与四层计分；各子项独立核验日期，陈旧或缺失记0。"""
    from window_liquidity import calculate
    return calculate(data)


def _weekly_reference_snapshot(rows, dynamic_rsi6=None):
    """周RSI6供冰点分项；周BOLL99与周MA20/50/150/200只作技术参考。"""
    bars = _osc_weekly_bars(rows or [])
    if not bars:
        return {'available': False, 'summary': '同指数周线行情缺失，仅作参考'}
    closes = [b[3] for b in bars]
    result = {
        'available': True, 'tradeDate': bars[-1][2], 'weeklyClose': closes[-1],
        'weeklyRsi6': dynamic_rsi6 if _window_number(dynamic_rsi6) else None,
        'rsi6Oversold': bool(_window_number(dynamic_rsi6) and dynamic_rsi6 <= 20),
        'weeklyDistLower': None, 'weeklyBelowLower': None,
        'ma20': None, 'ma50': None, 'ma150': None, 'ma200': None, 'weeklyMaBull': None,
    }
    if len(closes) >= 99:
        _, _, lower = _boll_series(closes, 99, 2.0)
        if lower[-1]:
            result['weeklyDistLower'] = round((closes[-1] / lower[-1] - 1) * 100, 1)
            result['weeklyBelowLower'] = bool(closes[-1] < lower[-1])
    for n in (20, 50, 150, 200):
        if len(closes) >= n:
            result[f'ma{n}'] = round(sum(closes[-n:]) / n, 3)
    mas = [result[f'ma{n}'] for n in (20, 50, 150, 200)]
    if all(_window_number(x) for x in mas):
        result['weeklyMaBull'] = bool(mas[0] > mas[1] > mas[2] > mas[3])
    rsi_text = (f"周RSI6 {result['weeklyRsi6']:.1f}{'≤20' if result['rsi6Oversold'] else ''}"
                if result['weeklyRsi6'] is not None else '周RSI6缺失')
    boll_text = (f"周BOLL99距下轨{result['weeklyDistLower']:+.1f}%"
                 if result['weeklyDistLower'] is not None else '周BOLL99样本不足')
    ma_text = ('周MA20>50>150>200' if result['weeklyMaBull'] is True
               else '周MA20/50/150/200未多头' if result['weeklyMaBull'] is False
               else '周MA长样本不足')
    result['summary'] = f'{rsi_text}（仅计冰点分项） · {boll_text} · {ma_text}（BOLL/MA仅参考）'
    return result


def _build_broad_weekly_reference(data):
    cache = _load_json_cache(BROAD_IDX_CACHE_PATH, {})
    observations = {x.get('indexCode'): x for x in (data.get('broadObservation') or {}).get('items') or []}
    items = []
    for code, name in OBSERVATION_INDICES:
        value = observations.get(code) or {}
        snapshot = _weekly_reference_snapshot(cache.get(code) or [], value.get('dynamicWeeklyRsi6'))
        items.append({'indexCode': code, 'indexName': name, **snapshot})
    return {'items': items,
            'note': '周RSI6的20区域仅计四层模型冰点5分，不独立开窗；周BOLL99和周MA20/50/150/200只作技术参考。'}


def _broad_index_windows(data):
    """双窗：原四层共振窗不变，另设仅低仓位的左侧试仓窗。"""
    liquidity = _window_liquidity(data)
    observations = {x.get('indexCode'): x for x in (data.get('broadObservation') or {}).get('items') or []}
    references = {x.get('indexCode'): x for x in (data.get('broadWeeklyReference') or {}).get('items') or []}
    evidence = _window_market_evidence(data)
    liquidity_component = round(max(0.0, min(25.0, 12.5 + liquidity['total'] * (12.5 / 15))), 1)
    channels = {x.get('key'): x for x in liquidity['items']}
    domestic_gate_score = int((channels.get('bond') or {}).get('score') or 0) + int(
        (channels.get('domestic') or {}).get('score') or 0)
    overseas_rate_score = int((channels.get('overseas') or {}).get('score') or 0)
    rows = []
    for code, name in OBSERVATION_INDICES:
        value = observations.get(code) or {}
        factor = evidence.get(code) or {}
        eligible = bool(value.get('windowEligible') and _window_number(value.get('valuationBaseScore')))
        base = value.get('valuationBaseScore') if eligible else None
        z = value.get('valuationZ5y') if eligible else None
        valuation_component = round(max(0.0, min(40.0, 20 - 20 * z)), 1) if z is not None else None
        smart_component = int(factor.get('smartComponent') or 0)
        ice_component = int(factor.get('iceComponent') or 0)
        score = (round(valuation_component + liquidity_component + smart_component + ice_component, 1)
                 if valuation_component is not None else None)
        legacy_score = round(max(0.0, min(100.0, base + liquidity['total'])), 1) if eligible else None
        blockers = []
        if not eligible:
            blockers.append('估值样本无效')
        else:
            if valuation_component < 20:
                blockers.append('估值未在中枢下沿')
            if liquidity_component < 12.5:
                blockers.append('债市与流动性未达中性线')
            if smart_component < 5:
                blockers.append('ETF份额未见左侧流入')
            if ice_component < 5:
                blockers.append('两融/成交/周RSI未到冰点')
            if score < WINDOW_OPEN_SCORE:
                blockers.append(f'四层总分不足{WINDOW_OPEN_SCORE:.0f}')
        trial_eligible = bool(
            eligible and score >= WINDOW_OPEN_SCORE and valuation_component >= 20
            and smart_component >= 5 and ice_component >= 5
            and domestic_gate_score >= 0 and liquidity_component < 12.5)
        decision = 'open' if eligible and not blockers else 'trial' if trial_eligible else 'closed'
        zone = ('下轨极值' if z <= -2 else '中枢下方' if z < 0 else '中枢上方' if z <= 2 else '上轨极值') if z is not None else '样本不足'
        def fmt(value, digits=1, suffix=''):
            return f'{value:.{digits}f}{suffix}' if _window_number(value) else '—'
        factor_reason = (
            f"估值{fmt(valuation_component)}/40 + 债息{liquidity_component:.1f}/25 + "
            f"聪明钱{smart_component}/20 + 冰点{ice_component}/15 = {fmt(score)}分；"
            f"ETF份额5日{fmt(factor.get('etf5Pct'), 1, '%')}/20日{fmt(factor.get('etf20Pct'), 1, '%')}；"
            f"融资20日变化分位{fmt(factor.get('finIcePct'), 0, '%')}、成交冰点分位{fmt(factor.get('turnoverIcePct'), 0, '%')}、"
            f"周RSI6 {fmt(factor.get('weeklyRsi6'))}")
        trial_reason = (f'国内债市+国内流动性{domestic_gate_score:+d}分，海外利率{overseas_rate_score:+d}分；'
                        '国内条件通过，海外利率仍扣分，仅未达四层共振窗债息门槛，左侧试仓且限低仓位')
        decision_reason = ('四层证据齐备，打开四层共振窗' if decision == 'open'
                           else trial_reason if decision == 'trial'
                           else '暂不开窗：' + '、'.join(blockers))
        reason = (factor_reason + '；' + decision_reason
                  if eligible else value.get('windowReason') or '估值数据缺失，暂不开窗')
        technical_reference = references.get(code) or {'available': False, 'summary': '同指数周线技术参考缺失'}
        reason += '；技术参考：' + (technical_reference.get('summary') or '缺失')
        rows.append({
            'indexCode': code, 'indexName': name, 'decision': decision,
            'reference': '开窗' if decision == 'open' else '左侧试仓' if decision == 'trial' else '暂不开窗',
            'openBasis': 'four_pillar' if decision == 'open' else 'left_trial' if decision == 'trial' else None,
            'windowType': '四层共振窗' if decision == 'open' else '左侧试仓窗' if decision == 'trial' else None,
            'technicalReference': technical_reference, 'blockers': blockers,
            'trialReason': trial_reason if decision == 'trial' else None,
            'domesticGateScore': domestic_gate_score, 'overseasRateScore': overseas_rate_score,
            'score': score, 'baseScore': base, 'liquidityAdjustment': liquidity['total'] if eligible else None,
            'valuationComponent': valuation_component, 'liquidityComponent': liquidity_component,
            'smartComponent': smart_component, 'iceComponent': ice_component,
            'legacyScore': legacy_score,
            'legacyDecision': 'open' if eligible and legacy_score >= 70 else 'closed',
            'z': z, 'zone': zone, 'peZ': value.get('peZ5y'), 'pbZ': value.get('pbZ5y'),
            'peTtm': value.get('peTtm'), 'pb': value.get('pb'),
            'peMean5y': value.get('peMean5y'), 'peLower5y': value.get('peLower5y'), 'peUpper5y': value.get('peUpper5y'),
            'pbMean5y': value.get('pbMean5y'), 'pbLower5y': value.get('pbLower5y'), 'pbUpper5y': value.get('pbUpper5y'),
            'windowStart': value.get('windowStart'), 'windowYears': value.get('windowYears'),
            'windowObservations': value.get('windowObservations', 0),
            'valuationDate': value.get('valuationDate'), 'reason': reason,
            'smartMoney': {k: factor.get(k) for k in (
                'etf5Pct', 'etf20Pct', 'etfDate', 'etfValidCount', 'etfTotalCount',
                'price20Down', 'leftInflow')},
            'iceEvidence': {k: factor.get(k) for k in (
                'finIcePct', 'finChange20Pct', 'finDate', 'finFresh', 'turnoverIcePct',
                'turnoverRatio', 'turnoverDate', 'weeklyRsi6')},
            'factorReady': bool(factor.get('factorReady')),
        })
    open_indices = [x['indexName'] for x in rows if x['decision'] == 'open']
    trial_indices = [x['indexName'] for x in rows if x['decision'] == 'trial']
    summary_parts = []
    if open_indices:
        summary_parts.append('局部开窗：' + '、'.join(f'{x}（四层共振窗）' for x in open_indices))
    if trial_indices:
        summary_parts.append('左侧试仓（低仓位）：' + '、'.join(trial_indices))
    has_closed = len(open_indices) + len(trial_indices) < len(rows)
    summary = ('；'.join(summary_parts) + ('；其余暂不开窗' if has_closed else '') if summary_parts
               else '全部暂不开窗：六宽基未满足四层共振窗或左侧试仓窗门槛')
    return {'items': rows, 'openCount': len(open_indices), 'openIndices': open_indices,
            'trialCount': len(trial_indices), 'trialIndices': trial_indices,
            'summary': summary, 'liquidity': liquidity, 'openScore': WINDOW_OPEN_SCORE,
            'modelVersion': 'four_pillar_v3_dual_trial', 'trial': True,
            'hkShortSelling': {'includedInScore': False,
                               'reason': '港股做空只展示，不纳入A股宽基评分；现有历史快照不足以形成可靠历史分位。'},
            'rule': (f'四层固定试行：近{WINDOW_VALUATION_YEARS}年PE/PB综合Z→估值0—40分（Z≤0才过最低线）；'
                     '国内债市（中债10Y趋势+水位）、国内流动性（DR007政策利差+OMO最近4周）、'
                     '海外利率（美债10Y趋势+美中利差）各限±5分→债息0—25分（至少中性12.5）；'
                     'ETF份额5日/20日增长及价格20日下跌时5日份额逆势增长→聪明钱0—20分（至少5）；'
                     '融资20日变化近一年≤20%分位、成交额20/120日比近一年≤20%分位、周RSI6≤20各5分（至少5）。'
                     f'四项最低证据同时满足且总分≥{WINDOW_OPEN_SCORE:.0f}才打开四层共振窗；不是单纯降低旧70分门槛。'
                     f'左侧试仓窗不替代全窗：总分≥{WINDOW_OPEN_SCORE:.0f}、估值≥20、ETF≥5、冰点≥5、'
                     '国内债市+国内流动性原始分≥0，且仅总债息<12.5未过；海外利率仍计入债息和总分，试仓只对应低仓位。'
                     '债息各字段独立核验日期，陈旧/缺失/政策锚失效记0；同一利率不重复计分。'
                     '两融按T+1可得性对齐；周BOLL99和周MA20/50/150/200只参考，不独立开窗。'
                     f'中证A500按实际历史至少{WINDOW_VALUATION_A500_MIN_YEARS}年/{WINDOW_VALUATION_A500_MIN_OBS}个有效日，'
                     f'其他宽基至少{WINDOW_VALUATION_MIN_YEARS}年/{WINDOW_VALUATION_MIN_OBS}个有效日；陈旧或缺失不补假数据。')}


def build_long_window(data):
    """第0步双窗：四层共振窗为正式窗，左侧试仓窗只允许低仓位。"""
    previous_window = dict(data.get('longWindow') or {})
    margin = ((data.get('bondData') or {}).get('marginTrading') or {})
    temp, verdict = margin.get('temp') or '', margin.get('verdict') or ''
    data['broadWeeklyReference'] = _build_broad_weekly_reference(data)
    matrix = _broad_index_windows(data)
    standard_window = 'open' if matrix['openCount'] or matrix['trialCount'] else 'closed'
    open_basis = 'four_pillar' if matrix['openCount'] else 'left_trial' if matrix['trialCount'] else ''

    osc = data.get('broadOsc') or {}
    sell_alerts = osc.get('sellAlerts') or []
    buy_windows = osc.get('buyWindows') or []
    rebound_watch = osc.get('reboundWatch') or []
    osc_note = ''
    if sell_alerts:
        osc_note = '强硬减仓技术风险参考：' + '、'.join(sell_alerts)
    elif buy_windows:
        osc_note = '完整抄底技术参考（不独立开窗）：' + '、'.join(buy_windows)
    if rebound_watch:
        osc_note = (osc_note + '；' if osc_note else '') + '超跌反弹技术参考（不独立开窗）：' + '、'.join(rebound_watch)

    current_date = (osc.get('trade_date') or (data.get('sectorFlows') or {}).get('trade_date') or '').replace('-', '')
    idx_cache = _load_json_cache(BROAD_IDX_CACHE_PATH, {})
    trading_days = sorted({r[0] for rows in idx_cache.values() for r in rows
                           if r and r[0] <= current_date})
    observation = dict(data.get('broadObservation') or {})
    raw_extreme = _extreme_rebound_decision(observation, current_date, previous_window, trading_days)
    technical_extreme_active = bool(raw_extreme['active'])
    extreme = {**raw_extreme, 'active': False, 'qualified': technical_extreme_active,
               'referenceOnly': True, 'startedDate': None, 'remainingDays': 0,
               'reason': ('当周动态RSI6进入20以下区域，仅作技术参考，不独立开窗'
                          if technical_extreme_active else raw_extreme['reason'])}
    oversold_watch = {**observation, 'effectiveActive': False,
                      'blockedBy': ['周RSI6只计四层模型冰点5分，不独立打开临时窗'] if technical_extreme_active else []}
    if technical_extreme_active or raw_extreme['pendingConfirmation'] or raw_extreme['expired']:
        osc_note = (osc_note + '；' if osc_note else '') + '⚡' + extreme['reason']

    reason_parts = [matrix['summary'], matrix['liquidity']['summary']]
    if osc_note:
        reason_parts.append(osc_note)
    data['longWindow'] = {
        'window': standard_window, 'standardWindow': standard_window,
        'windowType': 'standard', 'temporary': False, 'standardOpenBasis': open_basis or None,
        'temp': temp, 'verdict': verdict,
        'indexWindows': matrix,
        'bondY10_1m': (((data.get('bondData') or {}).get('stats') or {}).get('1m_change') or {}).get('y10'),
        'bondNote': matrix['liquidity']['items'][0]['reason'],
        'oscSellAlerts': sell_alerts, 'oscBuyWindows': buy_windows,
        'oscReboundWatch': rebound_watch, 'oscNote': osc_note,
        'extremeEvidence': extreme['extremeEvidence'], 'triggerIndices': extreme['triggerIndices'],
        'triggerDetails': extreme['triggerDetails'],
        'startedDate': None, 'remainingDays': 0,
        'extremeRebound': extreme, 'oversoldValuationWatch': oversold_watch,
        'reason': '；'.join(reason_parts),
        'note': (matrix['rule'] + ' 周RSI6只作为冰点三项证据之一，不强制打开临时窗；'
                 '周BOLL99和周MA20/50/150/200不独立开窗。所有信号仅供研究，非投资建议。'),
    }
    apply_futures_spot_water(data)
    print(f"  longWindow: {standard_window}（standard={standard_window}；{matrix['summary']}；"
          f"{matrix['liquidity']['summary']}；{extreme['reason']}）")


# ══════════ 板块形态判定（2026-10-25 指数门槛放宽，个股精扫不变）══════════
SECTOR_VOL_SHRINK_MAX = 0.85  # 板块侧：近10日均成交额/近60日均成交额 ≤0.85


def _sector_pattern(hist, name):
    """板块等权合成指数形态检测；VCP/底部不变，杯柄使用指数独立放宽口径。

    价格=行业等权日收益复利净值（无日内高低价，以收盘近似 OHLC）；量能=成交额合计。
    qualified = VCP/底部/指数放宽杯柄任一命中 且 10日/60日均额 ≤0.85。
    """
    rows = _history_series(hist, name)
    if len(rows) < 80:
        return None
    level, closes, amts = 1.0, [], []
    for _, _, ret, amt in rows:
        level *= (1 + ret / 100.0)
        closes.append(level)
        amts.append(amt)
    vol10 = sum(amts[-10:]) / 10
    vol60 = sum(amts[-60:]) / 60
    vol_ratio = vol10 / vol60 if vol60 > 0 else 1.0
    shrink = vol_ratio <= SECTOR_VOL_SHRINK_MAX
    pct1y = _pct_rank100(closes[-250:], closes[-1])
    bottom = pct1y is not None and pct1y <= 30
    bars = [(rows[i][0], closes[i], closes[i], closes[i], amts[i]) for i in range(len(rows))]
    vcp = _vcp_level_strict(bars, VCP_DAILY_WIN, VCP_DAILY_K)
    cup = _index_cup_handle(bars)
    patterns = []
    if vcp and vcp['formed']:
        patterns.append('VCP收缩')
    if cup and cup['formed'] and cup.get('displayEligible'):
        patterns.append('杯柄')
    if bottom:
        patterns.append('底部')
    ev = []
    if vcp and vcp['formed']:
        ev.append(f"VCP {vcp['count']}次收缩{vcp['contractions']}·距枢轴{vcp['distPct']}%")
    if cup and cup['formed'] and cup.get('displayEligible'):
        ev.append(f"指数放宽杯柄·杯深{cup['cupDepth']}%·柄{cup['days']}日")
    if bottom:
        ev.append(f"一年分位{pct1y}%")
    ev.append(f"量能比10/60={vol_ratio:.2f}{'≤0.85✓' if shrink else '>0.85✗'}")
    return {'patterns': patterns,
            'pattern': '+'.join(patterns) if patterns else None,
            'volRatio': round(vol_ratio, 2), 'shrinkExtreme': bool(shrink),
            'pct1y': pct1y, 'qualified': bool(patterns and shrink),
            'evidence': '；'.join(ev)}


# ══════════ 板块聪明钱超额榜（2026-09-27 大改版收官，用户批准并入第2步）══════════
# 名单=三十六节样表策展 45 只主动基金（A 类），家电无合适标的空档保留；覆盖 12 个一级板块。
SMART_NAV_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                              'cache', 'smart_money_nav.json')
SMART_META_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               'cache', 'smart_money_meta.json')
SMART_MONEY_NAV_BACKFILL = '20251201'   # 首次回补起点（须覆盖 YTD 基期=上年末）
SMART_MONEY_FUNDS = {
    '医药生物': [
        ('003095.OF', '中欧医疗健康混合-A', 134.1),
        ('001717.OF', '工银瑞信前沿医疗股票-A', 73.5),
        ('004851.OF', '广发医疗保健股票-A', 35.6),
        ('006113.OF', '汇添富创新医药主题混合-A', 92.3),
        ('005176.OF', '富国精准医疗灵活配置混合-A', 28.2),
    ],
    '食品饮料': [
        ('013289.OF', '工银瑞信食品饮料行业混合-A', 0.4),
        ('110022.OF', '易方达消费行业股票', 102.6),
        ('000083.OF', '汇添富消费行业混合', 63.1),
        ('519915.OF', '富国消费主题混合-A', 22.8),
        ('001044.OF', '嘉实新消费股票-A', 11.1),
    ],
    '电子': [
        ('012650.OF', '博时半导体主题混合-A', 9.1),
        ('013339.OF', '创金合信芯片产业股票-A', 1.9),
        ('016500.OF', '华夏半导体龙头混合-A', 4.7),
        ('014319.OF', '德邦半导体产业混合-A', 6.7),
        ('017746.OF', '建信电子行业股票-A', 3.8),
    ],
    '电力设备': [
        ('012445.OF', '华富新能源股票-A', 8.8),
        ('013103.OF', '博时新能源主题混合-A', 1.2),
        ('012354.OF', '南方新能源产业趋势混合-A', 4.2),
        ('013395.OF', '华夏新能源车龙头混合-A', 2.7),
        ('014141.OF', '大成新能源混合-A', 0.2),
    ],
    '国防军工': [
        ('014686.OF', '招商核心装备混合-A', 0.3),
        ('001475.OF', '易方达国防军工混合-A', 64.1),
        ('004698.OF', '博时军工主题股票-A', 14.8),
        ('005609.OF', '富国军工主题混合-A', 21.7),
    ],
    '有色金属': [
        ('021642.OF', '富国资源精选混合-A', 5.0),
        ('023036.OF', '中欧资源精选混合-A', 9.0),
        ('023834.OF', '广发资源智选股票-A', 2.5),
        ('024895.OF', '泰康资源精选股票-A', 1.0),
    ],
    '机械设备': [
        ('016847.OF', '中欧高端装备股票-A', 1.9),
        ('014606.OF', '招商高端装备混合-A', 0.7),
        ('018611.OF', '鹏华高端装备一年持有期混合-A', 0.8),
        ('020057.OF', '银河高端装备混合-A', 0.1),
    ],
    '非银金融': [
        ('012244.OF', '广发金融地产精选股票-A', 0.2),
        ('013490.OF', '同泰金融精选股票-A', 0.3),
        ('000251.OF', '工银瑞信金融地产行业混合-A', 9.2),
    ],
    '银行': [
        ('015887.OF', '国投瑞银行业睿选混合-A', 0.6),
        ('001054.OF', '工银瑞信新金融股票-A', 10.5),
        ('004871.OF', '中银金融地产混合-A', 0.4),
    ],
    '家用电器': [],   # 空档如实保留：全市场无合适主动家电基金（样表结论）
    '农林牧渔': [
        ('016725.OF', '农银汇理品质农业股票-A', 0.1),
        ('021830.OF', '国寿安保农业产业股票-A', 0.1),
        ('022521.OF', '中欧农业产业混合-A', 0.7),
        ('005106.OF', '银华农业产业股票-A', 4.4),
    ],
    '社会服务': [
        ('013132.OF', '创金合信文娱媒体股票-A', 2.0),
        ('001628.OF', '招商体育文化休闲股票-A', 1.6),
        ('001714.OF', '工银瑞信文体产业股票-A', 23.3),
    ],
}
# L1 → 东财行业板块候选名（push2 clist m:90+t:2 动态解析；无干净对应板的板块不列，直接走合成降级）
SMART_MONEY_EM_BOARD = {
    '食品饮料': ['食品饮料'], '银行': ['银行'], '有色金属': ['有色金属'],
    '家用电器': ['家电行业', '家用电器'], '农林牧渔': ['农牧饲渔', '农林牧渔'],
}


def _series_ret(series, sessions=None, ytd_base=None):
    """升序 [(date, val)] 序列的区间收益 %。sessions=向前N个交易点；ytd_base=上年末基期日。"""
    rows = [(d, v) for d, v in series if v]
    if len(rows) < 2:
        return None
    ev = rows[-1][1]
    if ytd_base:
        base = [r for r in rows if r[0] <= ytd_base]
        if not base:
            return None
        bv = base[-1][1]
    else:
        if len(rows) <= sessions:
            return None
        bv = rows[-1 - sessions][1]
    if bv <= 0:
        return None
    return round((ev / bv - 1) * 100, 2)


def fetch_sector_smart_money(pro, trade_date, data):
    """板块聪明钱超额榜：12 板块 × 45 只主动基金，超额=复权净值区间收益 − 板块基准。

    调用量：每晚 fund_nav 增量 45 次；周五加 fund_basic 分页(≤5)+fund_share×45（周更）。
    基准：东财行业板块指数日K优先（SMART_MONEY_EM_BOARD 候选名动态解析），
    封禁/无对应板降级 sector_history L1 成交额加权合成，逐板块注明 benchSrc。
    判定（YTD 超额）：中位>0 且 跑赢占比≥60% → ✅有效；中位<0 且 ≤40% → ❌无效；其余中性。
    窗口：近1月=21 交易点 / 近3月=63 / YTD=上年末基期。T+1 净值口径。
    """
    try:
        nav_cache = _load_json_cache(SMART_NAV_PATH, {})
        meta = _load_json_cache(SMART_META_PATH, {})
        all_funds = [(tc, nm, sec) for sec, fs in SMART_MONEY_FUNDS.items() for tc, nm, _ in fs]

        # ── 1. 元数据周更（周五或缓存缺失：fund_basic 分页 ≤5 次 + fund_share 逐只 45 次）──
        friday = datetime.strptime(trade_date, '%Y%m%d').weekday() == 4
        if friday or not meta.get('funds'):
            fm = meta.setdefault('funds', {})
            try:
                frames = []
                for off in range(0, 25000, 5000):
                    time.sleep(API_DELAY)
                    fb = pro.fund_basic(market='O', status='L', limit=5000, offset=off)
                    if fb is None or not len(fb):
                        break
                    frames.append(fb)
                if frames:
                    fbx = pd.concat(frames).drop_duplicates('ts_code').set_index('ts_code')
                    for tc, _, _ in all_funds:
                        if tc in fbx.index:
                            r = fbx.loc[tc]
                            fm.setdefault(tc, {})['name'] = str(r.get('name') or '')
                            mgmt = r.get('management')
                            if pd.notna(mgmt):
                                fm[tc]['mgmt'] = str(mgmt)
                    print(f'  smartMoney fund_basic: {len(fbx)} funds scanned')
            except Exception as e:
                print(f'  Warning: smartMoney fund_basic failed: {e}')
            share_start = (datetime.strptime(trade_date, '%Y%m%d') - timedelta(days=40)).strftime('%Y%m%d')
            for tc, _, _ in all_funds:
                try:
                    time.sleep(API_DELAY)
                    sh = pro.fund_share(ts_code=tc, start_date=share_start, end_date=trade_date)
                    if sh is not None and len(sh):
                        last = sh.sort_values('trade_date').iloc[-1]
                        fm.setdefault(tc, {})['share'] = round(float(last['fd_share']) / 1e4, 2)  # 万份→亿份
                        fm[tc]['shareDate'] = str(last['trade_date'])
                except Exception as e:
                    print(f'  Warning: smartMoney fund_share {tc} failed: {str(e)[:50]}')
            meta['updated'] = trade_date
            _save_json_cache(SMART_META_PATH, meta)
            print(f'  smartMoney meta refreshed (Friday): {len(meta.get("funds") or {})} funds')

        # ── 2. 净值增量（每晚 45 次 fund_nav；首次全量回补自 20251201）──
        fetched = 0
        for tc, _, _ in all_funds:
            rows = nav_cache.get(tc) or []
            start = SMART_MONEY_NAV_BACKFILL if not rows else \
                (datetime.strptime(rows[-1][0], '%Y%m%d') + timedelta(days=1)).strftime('%Y%m%d')
            if start > trade_date:
                continue
            try:
                time.sleep(API_DELAY)
                df = pro.fund_nav(ts_code=tc, start_date=start, end_date=trade_date)
                if df is None or not len(df):
                    continue
                fetched += 1
                for _, r in df.iterrows():
                    if pd.notna(r.get('adj_nav')):
                        rows.append([str(r['nav_date']), round(float(r['adj_nav']), 4)])
                dd = {r[0]: r[1] for r in rows}
                nav_cache[tc] = [list(x) for x in sorted(dd.items())[-220:]]
            except Exception as e:
                print(f'  Warning: smartMoney nav {tc} failed: {str(e)[:50]}')
        _save_json_cache(SMART_NAV_PATH, nav_cache)
        print(f'  smartMoney nav updated: {fetched} funds fetched, cache {len(nav_cache)}')

        # ── 3. 板块基准（东财优先，降级 L1 成交额加权合成）──
        hist = _load_sector_history()
        l1s = _l1_series(hist)
        boards, board_broken = None, False
        bench = {}
        for l1 in SMART_MONEY_FUNDS:
            series, src = None, None
            if not board_broken:
                for cand in SMART_MONEY_EM_BOARD.get(l1, []):
                    try:
                        if boards is None:
                            boards = _em_board_list()
                        bk = boards.get(cand)
                        if not bk:
                            continue
                        pct = _em_kline_pct(f'90.{bk}')
                        if pct:
                            level, out = 1.0, []
                            for d in sorted(pct):
                                level *= 1 + pct[d] / 100.0
                                out.append((d, level))
                            series, src = out, f'东财板块指数·{cand}'
                            break
                    except Exception:
                        board_broken = True   # IP 封禁/网络问题：本晚全部降级合成
                        break
            if series is None:
                level, out = 1.0, []
                for d, _, ret, _a in (l1s.get(l1) or []):
                    level *= 1 + ret / 100.0
                    out.append((d, level))
                series, src = out, '等权合成·sector_history'
            bench[l1] = {'series': series, 'src': src}

        # ── 4. 收益 / 超额 / 板块级判定 ──
        ytd_base = f'{int(trade_date[:4]) - 1}1231'
        meta_funds = meta.get('funds') or {}
        sectors_out, latest_nav = [], '00000000'
        for l1, funds in SMART_MONEY_FUNDS.items():
            bs, bsrc = bench[l1]['series'], bench[l1]['src']
            b1, b3, bytd = _series_ret(bs, 21), _series_ret(bs, 63), _series_ret(bs, ytd_base=ytd_base)
            fund_rows = []
            for tc, nm, scale0 in funds:
                rows = nav_cache.get(tc) or []
                if rows:
                    latest_nav = max(latest_nav, rows[-1][0])
                r1, r3, rytd = _series_ret(rows, 21), _series_ret(rows, 63), _series_ret(rows, ytd_base=ytd_base)
                mfr = meta_funds.get(tc) or {}
                share = mfr.get('share')
                fund_rows.append({
                    'ts_code': tc, 'name': mfr.get('name') or nm,
                    'scale': round(share * rows[-1][1], 1) if share and rows else scale0,
                    'navDate': rows[-1][0] if rows else None,
                    'r1m': r1, 'r3m': r3, 'rytd': rytd,
                    'ex1m': round(r1 - b1, 2) if r1 is not None and b1 is not None else None,
                    'ex3m': round(r3 - b3, 2) if r3 is not None and b3 is not None else None,
                    'exytd': round(rytd - bytd, 2) if rytd is not None and bytd is not None else None,
                })
            exs = [f['exytd'] for f in fund_rows if f['exytd'] is not None]
            if not fund_rows:
                verdict, med, win_pct = '无样本', None, None
            elif not exs:
                verdict, med, win_pct = '数据积累中', None, None
            else:
                med = round(statistics.median(exs), 2)
                win_pct = round(sum(1 for v in exs if v > 0) / len(exs) * 100)
                verdict = ('✅有效' if med > 0 and win_pct >= 60
                           else '❌无效' if med < 0 and win_pct <= 40 else '中性')
            ex1s = [f['ex1m'] for f in fund_rows if f['ex1m'] is not None]
            ex3s = [f['ex3m'] for f in fund_rows if f['ex3m'] is not None]
            sectors_out.append({
                'sector': l1, 'nFunds': len(fund_rows), 'benchSrc': bsrc,
                'ex1mMed': round(statistics.median(ex1s), 2) if ex1s else None,
                'ex3mMed': round(statistics.median(ex3s), 2) if ex3s else None,
                'exytdMed': med, 'winYtdPct': win_pct, 'verdict': verdict,
                'funds': fund_rows,
            })
        data['sectorSmartMoney'] = {
            'trade_date': f'{trade_date[:4]}-{trade_date[4:6]}-{trade_date[6:]}',
            'nav_date': f'{latest_nav[:4]}-{latest_nav[4:6]}-{latest_nav[6:]}' if latest_nav > '00000000' else None,
            'ytdBase': ytd_base,
            'sectors': sectors_out,
            'note': ('聪明钱超额榜（2026-09-27 样表产品化）：45 只主动基金 × 12 板块（名单为策展样本，'
                     '家电无合适标的空档保留）；超额=复权净值区间收益−板块基准'
                     '（近1月=21交易点/近3月=63/YTD=上年末基期），T+1 净值口径（判定滞后一天）；'
                     '判定：YTD超额中位>0 且 跑赢占比≥60% → ✅有效；中位<0 且 ≤40% → ❌无效；其余中性；'
                     '基准东财板块指数优先、封禁降级等权合成，逐板块见 benchSrc。'),
        }
        print('  smartMoney: ' + '；'.join(
            f"{s['sector']}{s['verdict']}(YTD中位{s['exytdMed']}%/赢{s['winYtdPct']}%·{s['benchSrc'][:4]})"
            for s in sectors_out if s['nFunds'] > 0))
    except Exception as e:
        print(f"  Warning: fetch_sector_smart_money failed (keep old): {e}")


# ── 板块每日涨幅轮动榜（2026-09-29 用户正式指令）──
# 阈值口径（2026-09-29 用户批准下调，可调）：近10日上榜≥4次 或 当前连续上榜≥3天 = 🔥过热（惩罚）；
# 上榜3次/10日 = 🟠中段（中性）；其余（首次/隔日上榜）= 🟢启动。
ROTATION_DAYS = 15            # 轮动榜网格列数（近15个交易日）
ROTATION_TOPN = 10            # 每日涨幅前10
ROTATION_STAT_WINDOW = 10     # 上榜次数统计窗口
ROTATION_OVERHEAT_HITS = 4    # ≥4次/10日 = 过热（2026-09-29 用户批准自 5 下调，房产服务类高频上榜纳入惩罚）
ROTATION_OVERHEAT_STREAK = 3  # 连续≥3天 = 过热
ROTATION_MID_HITS = 3         # 3次/10日 = 中段
# 第3步入选分只惩罚轮动节奏，不篡改经典形态分，也不改变入围/共振/排雷资格。
ROTATION_PENALTY_BASE = 8
ROTATION_PENALTY_HIT_STEP = 3
ROTATION_PENALTY_STREAK_BASE = 6
ROTATION_PENALTY_STREAK_STEP = 2
ROTATION_PENALTY_MAX = 25

# 东财行业板块涨幅榜快照缓存（第二口径，2026-09-29 用户批准双轨）：
# 东财只有当日快照无历史回补——每晚积累一列，随 workflow 提交回写延续。
EM_BOARD_CACHE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'cache', 'em_board_snapshot.json')
_EM_BOARD_HEADERS = {'User-Agent': 'Mozilla/5.0', 'Referer': 'https://quote.eastmoney.com/'}


def update_em_board_snapshot(trade_date):
    """东财行业板块当日涨幅榜快照（push2 clist，m:90+t:2 行业板块，按涨跌幅降序前30）入缓存。

    本地 IP 封禁是已知问题：失败返回 None 优雅跳过（不影响主流程），Actions 可通就走 Actions 积累。
    首日只有 1 列，如实展示。
    """
    try:
        r = requests.get('https://push2.eastmoney.com/api/qt/clist/get', params={
            'pn': 1, 'pz': 30, 'po': 1, 'np': 1, 'fltt': 2, 'invt': 2,
            'fid': 'f3', 'fs': 'm:90 t:2', 'fields': 'f12,f14,f3',
        }, headers=_EM_BOARD_HEADERS, timeout=15)
        diff = ((r.json().get('data') or {}).get('diff')) or []
        rows = [{'code': x.get('f12'), 'name': x.get('f14'),
                 'ret': round(float(x['f3']), 2)} for x in diff
                if x.get('f14') and x.get('f3') not in (None, '-')]
        if not rows:
            print('  Warning: EM board snapshot empty (skip)')
            return None
        cache = _load_json_cache(EM_BOARD_CACHE_PATH, {})
        days = cache.setdefault('days', {})
        days[trade_date] = rows
        for d in sorted(days)[:-40]:   # 滚动保留最近 40 个快照日
            del days[d]
        with open(EM_BOARD_CACHE_PATH, 'w', encoding='utf-8') as f:
            json.dump(cache, f, ensure_ascii=False)
        print(f'  emBoard: {trade_date} 快照 {len(rows)} 板块入缓存（榜首 {rows[0]["name"]} {rows[0]["ret"]:+.2f}%），累计 {len(days)} 天')
        return len(rows)
    except Exception as e:
        print(f'  Warning: EM board snapshot failed (skip, 东财IP封禁则待Actions积累): {str(e)[:60]}')
        return None


def build_sector_rotation(data):
    """每日涨幅轮动榜：近15交易日×每日涨幅前10 网格 + 轮动热度判定（过热因子供漏斗第2步降权）。

    数据全部来自 sector_history 沉淀（110 个 L2 板块等权日收益），零新增 API 调用。
    过热口径：轮动上涨已久的板块后面容易滞涨回落，要惩罚（用户原话）——
    近10日上榜≥4次（2026-09-29 用户批准自5下调）或 当前连续上榜≥3天 判 🔥过热；
    积聚期板块通常不在涨幅榜上，天然规避过热。
    东财双轨（2026-09-29 用户批准）：em 子块给东财行业板块口径网格（当日快照积累，无历史回补）；
    过热因子仅按 Tushare 口径计算（缓存深、口径稳），东财口径只做展示对照。
    """
    try:
        hist = _load_sector_history()
        days_map = (hist or {}).get('days') or {}
        all_days = sorted(days_map)
        if len(all_days) < ROTATION_DAYS:
            print('  rotation: 历史不足15日，跳过')
            return
        last15 = all_days[-ROTATION_DAYS:]
        topsets = {}   # date -> [(sector, ret)] 涨幅前10
        grid = []
        for d in last15:
            secs = (days_map[d].get('sectors') or {})
            ranked = sorted(((n, v.get('ret')) for n, v in secs.items() if v.get('ret') is not None),
                            key=lambda x: -x[1])[:ROTATION_TOPN]
            topsets[d] = ranked
            grid.append({'date': f'{d[4:6]}-{d[6:]}',
                         'rows': [{'rank': i + 1, 'sector': n, 'ret': round(r, 2)}
                                  for i, (n, r) in enumerate(ranked)]})
        last10 = set(last15[-ROTATION_STAT_WINDOW:])
        hit_days = {}
        for d in last15:
            for n, _r in topsets[d]:
                hit_days.setdefault(n, []).append(d)

        def _on_board(d, name):
            return any(nn == name for nn, _ in topsets[d])

        stats = []
        for n, ds in hit_days.items():
            hits10 = sum(1 for d in ds if d in last10)
            streak = 0
            for d in reversed(last15):
                if _on_board(d, n):
                    streak += 1
                else:
                    break
            since = 0
            for d in reversed(last15):
                if _on_board(d, n):
                    break
                since += 1
            rows = _history_series(hist, n)
            cum10 = None
            if len(rows) >= 10:
                lvl = 1.0
                for r in [x[2] for x in rows[-10:]]:
                    lvl *= (1 + r / 100.0)
                cum10 = round((lvl - 1) * 100, 2)
            overheat = hits10 >= ROTATION_OVERHEAT_HITS or streak >= ROTATION_OVERHEAT_STREAK
            phase = '过热' if overheat else ('中段' if hits10 >= ROTATION_MID_HITS else '启动')
            stats.append({'sector': n, 'hits10': hits10, 'streak': streak, 'sinceLast': since,
                          'cum10': cum10, 'phase': phase, 'overheat': overheat,
                          'label': ('🔥轮动过热·追高风险' if overheat
                                    else '🟠中段' if phase == '中段' else '🟢启动')})
        stats.sort(key=lambda s: (-s['hits10'], -s['streak'], s['sector']))
        # 轮动解读：当前连续霸榜板块 + 过热警示
        hot = [s for s in stats if s['streak'] >= 2]
        hot.sort(key=lambda s: (-s['streak'], -s['hits10']))
        ovh = [s for s in stats if s['overheat']]
        parts = []
        if hot:
            parts.append('当前连续上榜：' + '、'.join(f"{s['sector']}（连{s['streak']}天）" for s in hot[:4]))
        if ovh:
            parts.append('🔥过热警示：' + '、'.join(f"{s['sector']}（10日上榜{s['hits10']}次/连{s['streak']}天）"
                                                  for s in ovh[:6]) + '——轮动上涨已久，谨防滞涨回落')
        summary = '；'.join(parts) if parts else '近15日无连续上榜板块，轮动分散'
        latest_d = last15[-1]
        # ── 东财第二口径网格（当日快照积累，无历史回补；首日可能只有 1-2 列，如实展示）──
        em_cache = _load_json_cache(EM_BOARD_CACHE_PATH, {})
        em_days_map = (em_cache or {}).get('days') or {}
        em_keys = sorted(em_days_map)[-ROTATION_DAYS:]
        if em_keys:
            em_grid = [{'date': f'{d[4:6]}-{d[6:]}',
                        'rows': [{'rank': i + 1, 'sector': x['name'], 'ret': x['ret']}
                                 for i, x in enumerate(em_days_map[d][:ROTATION_TOPN])]}
                       for d in em_keys]
            em_block = {'available': True, 'snapshotDays': len(em_days_map),
                        'days': [g['date'] for g in em_grid], 'grid': em_grid,
                        'note': ('东财行业板块口径（push2 当日快照前10，约496个行业板块）；'
                                 '东财无历史回补，自 2026-09-29 起每晚积累一列，列数随天数增长；'
                                 '与 Tushare L2 等权口径成分/加权不同，仅作对照，过热判定仍以 Tushare 口径为准。')}
        else:
            em_block = {'available': False, 'snapshotDays': 0, 'days': [], 'grid': [],
                        'note': ('东财口径待补：东财行业板块榜只有当日快照、无历史回补，'
                                 '自 2026-09-29 起每晚积累（本地 IP 封禁时由 Actions  runner 抓取）；当前快照 0 天。')}
        data['sectorRotation'] = {
            'trade_date': f'{latest_d[:4]}-{latest_d[4:6]}-{latest_d[6:]}',
            'days': [g['date'] for g in grid],
            'grid': grid,
            'stats': stats,
            'summary': summary,
            'em': em_block,
            'note': ('每日涨幅轮动榜（2026-09-29 用户指令）：sector_history 沉淀等权日收益，近15交易日×每日涨幅前10；'
                     f'热度口径（2026-09-29 用户批准下调，可调）：近10日上榜≥{ROTATION_OVERHEAT_HITS}次 或 连续≥{ROTATION_OVERHEAT_STREAK}天=🔥过热、'
                     f'{ROTATION_MID_HITS}次=🟠中段、其余=🟢启动；过热板块在漏斗第2步一票降权（排序沉底+警示，不否决）。'),
        }
        print(f"  rotation: 15日网格 ✓ 上榜板块{len(stats)}个，过热{len(ovh)}个"
              + (('（' + '、'.join(s['sector'] for s in ovh[:5]) + '）') if ovh else ''))
    except Exception as e:
        print(f"  Warning: build_sector_rotation failed (keep old): {e}")


# ── 行业/概念拥挤度简表（2026-10-28 用户指令）──
# 零新增 API：行业复用 sector_history 与既有轮动统计；概念复用 vcp_cache 同花顺指数日线。
# 不造黑箱综合分：轮动过热一票对齐，其余只按透明的20日涨幅、成交分位与热榜阈值分档。
SECTOR_CROWDING_CACHE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'cache', 'vcp_cache.json')
SECTOR_CROWDING_GROUP_TOPN = 5
CONCEPT_HEAT_MIN_SAMPLES = 2 * ROTATION_TOPN
CROWDING_RET20_HOT = 15.0
CROWDING_AMOUNT_HOT = 80.0
CROWDING_RET20_WARM = 8.0
CROWDING_AMOUNT_WARM = 60.0
CROWDING_RET20_COLD = 0.0
CROWDING_AMOUNT_COLD = 20.0


def _crowding_num(v):
    """只接受有限数值；缺日、None、NaN、inf 均不补0。"""
    return (isinstance(v, (int, float)) and not isinstance(v, bool)
            and v == v and abs(v) != float('inf'))


def _crowding_level(ret20, amount_pct, hits10, streak):
    """拥挤度透明分档；热榜无效时不用空值冒充0，也不继承过热。"""
    heat_ready = hits10 is not None and streak is not None
    if heat_ready and (hits10 >= ROTATION_OVERHEAT_HITS or streak >= ROTATION_OVERHEAT_STREAK):
        return '过热', '轮动过热'
    if (ret20 is not None and amount_pct is not None
            and ret20 >= CROWDING_RET20_HOT and amount_pct >= CROWDING_AMOUNT_HOT):
        return '过热', '20日涨幅与成交热度双高'
    if heat_ready and hits10 == ROTATION_MID_HITS:
        return '偏高', '近10日热榜3次'
    if (ret20 is not None and amount_pct is not None
            and ret20 >= CROWDING_RET20_WARM and amount_pct >= CROWDING_AMOUNT_WARM):
        return '偏高', '20日涨幅与成交热度偏热'
    if (heat_ready and ret20 is not None and amount_pct is not None and hits10 == 0 and streak == 0
            and ret20 <= CROWDING_RET20_COLD and amount_pct <= CROWDING_AMOUNT_COLD):
        return '低', '涨幅、成交与热榜均低'
    if not heat_ready and amount_pct is None:
        if ret20 is not None and ret20 >= CROWDING_RET20_HOT:
            return '偏高', '热榜样本不足；20日涨幅≥15%，纯价格保守分档'
        return '正常', '热榜样本不足且成交缺失；纯价格保守分档'
    return '正常', '未触发拥挤阈值'


def build_sector_crowding(data):
    """行业、概念各取Top5；概念热榜逐日样本门控，缺失与陈旧均不补0。"""
    try:
        hist = _load_sector_history()
        cache = _load_json_cache(SECTOR_CROWDING_CACHE_PATH, {}) or {}
        flows_date = str((data.get('sectorFlows') or {}).get('trade_date') or '')
        rotation_date = str((data.get('sectorRotation') or {}).get('trade_date') or '')
        effective = (flows_date or rotation_date).replace('-', '')
        if not effective:
            data['sectorCrowding'] = {
                'trade_date': None, 'stale': True, 'items': [],
                'note': '缺少本批有效交易日，拥挤度不沿用旧榜。',
            }
            return

        def _iso(d):
            return f'{d[:4]}-{d[4:6]}-{d[6:]}'

        items = []
        stale_industries = []
        stale_concepts = []
        days_map = (hist or {}).get('days') or {}
        industry_days = sorted(d for d in days_map if len(str(d)) == 8 and str(d) <= effective)
        latest_industry = industry_days[-1] if industry_days else ''
        rotation = data.get('sectorRotation') or {}
        rotation_stats = ({s.get('sector'): s for s in rotation.get('stats') or []}
                          if str(rotation.get('trade_date') or '').replace('-', '') == effective else {})

        # 行业：20个真实日收益复利；成交额只取最新有效日在过去250日中的真实分位。
        current_sectors = ((days_map.get(latest_industry) or {}).get('sectors') or {}) if latest_industry else {}
        for name in sorted(current_sectors):
            rows = [r for r in _history_series(hist, name) if r[0] <= effective]
            if not rows or rows[-1][0] != effective:
                stale_industries.append(name)
                continue
            last20 = rows[-20:]
            ret20 = None
            if len(last20) == 20 and all(_crowding_num(r[2]) for r in last20):
                level_value = 1.0
                for r in last20:
                    level_value *= 1 + r[2] / 100.0
                ret20 = round((level_value - 1) * 100, 1)
            amount_pct = None
            amount_rows = rows[-250:]
            latest_amount = amount_rows[-1][3] if amount_rows else None
            if _crowding_num(latest_amount) and latest_amount > 0:
                amounts = [r[3] for r in amount_rows if _crowding_num(r[3]) and r[3] > 0]
                if len(amounts) >= 20:
                    amount_pct = _pct_rank100(amounts, latest_amount)
            stat = rotation_stats.get(name) or {}
            hits10 = int(stat.get('hits10') or 0)
            streak = int(stat.get('streak') or 0)
            level, reason = _crowding_level(ret20, amount_pct, hits10, streak)
            items.append({'name': name, 'type': '行业', 'ret20': ret20,
                          'amountPct': amount_pct, 'hits10': hits10, 'streak': streak,
                          'heatReady': True, 'heatReason': None, 'level': level, 'reason': reason})

        # 概念：独立缓存[date,close,volume,amount]，只读真实close与amount。
        # 旧index_daily第三列混写amount/vol，明确禁止作为拥挤度成交样本。
        def _concept_rows(code):
            by_date = {}
            for row in (cache.get('concept_heat_daily') or {}).get(code) or []:
                if (isinstance(row, (list, tuple)) and len(row) >= 4
                        and len(str(row[0])) == 8 and str(row[0]) <= effective
                        and _crowding_num(row[1]) and row[1] > 0):
                    by_date[str(row[0])] = (float(row[1]), row[2], row[3])
            return [(d,) + by_date[d] for d in sorted(by_date)]

        universe = cache.get('concept_heat_universe') or []
        display_map = cache.get('concept_heat_display_map') or [
            {'name': x.get('name'), 'code': x.get('code'), 'indexName': x.get('name')}
            for x in cache.get('concepts') or [] if x.get('name') and x.get('code')
        ]
        concept_series = {}
        concept_returns = {}
        short_history = []
        stale_universe = []
        for target in universe:
            name, code = target.get('name'), target.get('code')
            if not name or not code:
                continue
            rows = _concept_rows(code)
            if len(rows) < 21:
                short_history.append({'name': name, 'code': code, 'days': len(rows)})
                continue
            if not rows or rows[-1][0] != effective:
                stale_universe.append(name)
            rets = {}
            for i in range(1, len(rows)):
                prev_close, close = rows[i - 1][1], rows[i][1]
                if prev_close:
                    rets[rows[i][0]] = (close / prev_close - 1) * 100.0
            concept_returns[name] = rets

        # 每日独立核验真实收益样本；不足20个时该日无热榜，不能让小池全员自动上榜。
        board_dates = sorted({d for rets in concept_returns.values() for d in rets})
        last15 = board_dates[-ROTATION_DAYS:]
        concept_boards = {}
        sample_counts = {}
        for d in last15:
            daily = [(name, rets[d]) for name, rets in concept_returns.items() if d in rets]
            sample_counts[d] = len(daily)
            if sample_counts[d] >= CONCEPT_HEAT_MIN_SAMPLES:
                ranked = sorted(daily, key=lambda x: (-x[1], x[0]))[:ROTATION_TOPN]
                concept_boards[d] = [name for name, _ in ranked]
            else:
                concept_boards[d] = []
        last10 = last15[-ROTATION_STAT_WINDOW:]
        insufficient10 = [d for d in last10 if sample_counts.get(d, 0) < CONCEPT_HEAT_MIN_SAMPLES]
        latest_is_effective = bool(last15) and last15[-1] == effective
        latest_samples = sample_counts.get(effective, 0) if latest_is_effective else 0
        heat_ready = (latest_is_effective and len(last10) == ROTATION_STAT_WINDOW
                      and not insufficient10)
        if not latest_is_effective or latest_samples < CONCEPT_HEAT_MIN_SAMPLES:
            heat_reason = f'最新日可用概念{latest_samples}个，低于{CONCEPT_HEAT_MIN_SAMPLES}个有效样本门'
        elif len(last10) < ROTATION_STAT_WINDOW:
            heat_reason = f'连续热榜窗口仅{len(last10)}日，不足{ROTATION_STAT_WINDOW}日'
        elif insufficient10:
            heat_reason = f'近10日有{len(insufficient10)}个样本不足日，完整热榜窗口不可用'
        else:
            heat_reason = None

        # 展示职责与样本职责分离：排行榜用sourceName，页面仍显示用户指定概念名。
        source_names = {x.get('code'): x.get('name') for x in universe}
        for target in display_map:
            name, code = target.get('name'), target.get('code')
            source_name = target.get('indexName') or source_names.get(code) or name
            if not code:
                stale_concepts.append(name)
                continue
            rows = _concept_rows(code)
            concept_series[name] = rows
            if not rows or rows[-1][0] != effective:
                stale_concepts.append(name)
                continue
            ret20 = None
            if len(rows) >= 21 and rows[-21][1]:
                ret20 = round((rows[-1][1] / rows[-21][1] - 1) * 100, 1)
            amount_pct = None
            amount_rows = rows[-250:]
            latest_amount = amount_rows[-1][3] if amount_rows else None
            if _crowding_num(latest_amount) and latest_amount > 0:
                amounts = [r[3] for r in amount_rows if _crowding_num(r[3]) and r[3] > 0]
                if len(amounts) >= 20:
                    amount_pct = _pct_rank100(amounts, latest_amount)
            if heat_ready:
                hits10 = sum(1 for d in last10 if source_name in concept_boards.get(d, []))
                streak = 0
                for d in reversed(last15):
                    if source_name in concept_boards.get(d, []):
                        streak += 1
                    else:
                        break
            else:
                hits10 = None
                streak = None
            level, reason = _crowding_level(ret20, amount_pct, hits10, streak)
            items.append({'name': name, 'type': '概念', 'code': code, 'indexName': source_name,
                          'ret20': ret20, 'amountPct': amount_pct,
                          'amountSource': '同花顺公开指数日线.amount（元）',
                          'hits10': hits10, 'streak': streak,
                          'heatReady': heat_ready, 'heatReason': heat_reason,
                          'level': level, 'reason': reason})

        level_order = {'过热': 0, '偏高': 1, '正常': 2, '低': 3}

        def _item_sort_key(x):
            return (
                level_order[x['level']],
                -(x['hits10'] if x['hits10'] is not None else -float('inf')),
                -(x['streak'] if x['streak'] is not None else -float('inf')),
                -(x['amountPct'] if x['amountPct'] is not None else -float('inf')),
                -(x['ret20'] if x['ret20'] is not None else -float('inf')),
                x['name'],
            )

        # 固定行业5行在前、概念5行在后；候选不足时如实少于10行。
        industry_items = sorted((x for x in items if x['type'] == '行业'), key=_item_sort_key)
        concept_items = sorted((x for x in items if x['type'] == '概念'), key=_item_sort_key)
        items = (industry_items[:SECTOR_CROWDING_GROUP_TOPN]
                 + concept_items[:SECTOR_CROWDING_GROUP_TOPN])
        stale_note = f'剔除陈旧行业{len(stale_industries)}个、概念{len(stale_concepts)}个'
        if stale_concepts:
            stale_note += '（' + '、'.join(stale_concepts[:5]) + ('等' if len(stale_concepts) > 5 else '') + '）'
        heat_window_note = (
            f'最新日可用概念{latest_samples}个，低于{CONCEPT_HEAT_MIN_SAMPLES}个有效样本门'
            if not last15 or latest_samples < CONCEPT_HEAT_MIN_SAMPLES
            else f'最新日可用概念{latest_samples}个；近10日样本不足日{len(insufficient10)}个'
        )
        note = (
            f'行业Top{SECTOR_CROWDING_GROUP_TOPN}＋概念Top{SECTOR_CROWDING_GROUP_TOPN}，行业在前、概念在后；{stale_note}。'
            f'概念每日仅有真实收益的概念数≥{CONCEPT_HEAT_MIN_SAMPLES}才生成Top{ROTATION_TOPN}热榜，否则该日无有效热榜；'
            f'{heat_window_note}。近10日任一日样本不足则完整热榜窗口不可用，上榜次数与连续天数留空，不补0、不继承此前连续天数。'
            f'可靠热榜近10日上榜≥{ROTATION_OVERHEAT_HITS}次或连续≥{ROTATION_OVERHEAT_STREAK}天直接判过热；'
            f'20日复利涨幅≥{CROWDING_RET20_HOT:.0f}%且最新成交额在过去250交易日分位≥{CROWDING_AMOUNT_HOT:.0f}也判过热；'
            f'热榜3次，或20日涨幅≥{CROWDING_RET20_WARM:.0f}%且成交分位≥{CROWDING_AMOUNT_WARM:.0f}为偏高；'
            f'20日涨幅≤{CROWDING_RET20_COLD:.0f}%、成交分位≤{CROWDING_AMOUNT_COLD:.0f}且未上热榜为低，其余正常。'
            f'概念收益与成交额来自同花顺公开指数日线，热榜独立样本宇宙{len(universe)}个、展示候选{len(display_map)}个；'
            f'成交额单位为元，不使用旧缓存amount/vol混写列。历史不足21日{len(short_history)}个、样本宇宙最新日陈旧{len(stale_universe)}个，均不补入有效样本。'
            '成交缺失仍显示—，不补0；热榜不可靠且成交缺失时采用纯价格保守分档：'
            f'20日涨幅≥{CROWDING_RET20_HOT:.0f}%仅为偏高，其余正常，不仅凭负涨幅、样本不足或空热榜判过热或低。'
            '拥挤度仅为风险提示，不直接等同买卖结论。'
        )
        data['sectorCrowding'] = {
            'trade_date': _iso(effective), 'stale': latest_industry != effective,
            'items': items, 'note': note,
            'conceptCoverage': {
                'source': (cache.get('concept_heat_source') or {}).get('provider') or '同花顺公开指数日线',
                'schema': (cache.get('concept_heat_source') or {}).get('schema') or ['date', 'close', 'volume', 'amount'],
                'asOf': _iso(effective), 'minSamples': CONCEPT_HEAT_MIN_SAMPLES,
                'universeCount': len(universe), 'displayCount': len(display_map),
                'dailySamples': {d: sample_counts.get(d, 0) for d in last15},
                'last10': last10, 'heatReady': heat_ready, 'heatReason': heat_reason,
                'shortHistory': short_history, 'staleUniverse': stale_universe,
                'displayMap': display_map,
            },
        }
        print(f"  sectorCrowding: {len(items)}行（行业{sum(x['type'] == '行业' for x in items)}+"
              f"概念{sum(x['type'] == '概念' for x in items)}），剔除陈旧行业{len(stale_industries)}、概念{len(stale_concepts)}；"
              f"最新概念样本{latest_samples}，热榜窗口{'可靠' if heat_ready else '不可用'}")
    except Exception as e:
        print(f"  Warning: build_sector_crowding failed (keep old): {e}")


# ── 我的个股：四只固定 + 当日漏斗动态（2026-12-06 用户正式指令）──
# 第3步 rows 已在 build_funnel 中排除第4步重大排雷股；这里直接消费该最终名单。
# 历史累计天数只用于复盘展示，不再因累计满5日获得常驻席位，也不新增窗口/宽基硬否决。
STEP3_HISTORY_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'cache', 'step3_history.json')
STEP3_AUTO_WATCH_DAYS = 5     # 已废止的旧常驻阈值；常量仅为兼容历史回归与数据字段
STEP3_HISTORY_KEEP = 120      # 日名单滚动保留天数


def _step3_day_counts(hist):
    """step3_history days 映射 → {code: 累计入选交易日数}。"""
    cnt = {}
    for _d, codes in (hist.get('days') or {}).items():
        for c in codes:
            cnt[c] = cnt.get(c, 0) + 1
    return cnt


def _funnel_step3_rows(data):
    """当日第3步最终名单，按漏斗原顺序去重；无名单即无动态股。"""
    steps = (data.get('funnel') or {}).get('steps') or []
    step = next((s for s in steps if s.get('key') == 'vcp'), None)
    rows, seen = [], set()
    for row in (step or {}).get('rows') or []:
        code = row.get('code')
        if code and code not in seen:
            seen.add(code)
            rows.append(row)
    return rows


def _stock_universe_infos(data):
    """固定三只 + data 当前第3步名单 → 有序个股元数据。"""
    infos = {code: dict(info) for code, info in FIXED_STOCKS.items()}
    hist = _load_json_cache(STEP3_HISTORY_PATH, {})
    meta = hist.get('stocks') or {}
    old_stocks = {s.get('code'): s for s in data.get('stocks') or []}
    for row in _funnel_step3_rows(data):
        code = row['code']
        if code in infos:
            continue
        old = old_stocks.get(code) or {}
        saved = meta.get(code) or {}
        first = str(saved.get('first') or '')
        since = f'{first[:4]}-{first[4:6]}-{first[6:]}' if len(first) == 8 else first
        days = max(int(saved.get('days') or 0), int(row.get('selDays') or 0))
        infos[code] = {
            'name': row.get('name') or old.get('name') or saved.get('name') or code,
            'industry': old.get('industry') or row.get('sector') or saved.get('sector') or '',
            'group': 'hold' if code in DYNAMIC_HOLD_CODES else 'watch',
            'watchPrice': 0,
            'auto': {'source': 'step3', 'days': days, 'since': since},
        }
    return infos


def apply_funnel_dynamic_universe(data):
    """ nightly 取数前：固定三只 + 上一期第3步名单，保证连续股当晚继续全链跟踪。"""
    infos = _stock_universe_infos(data)
    STOCKS.clear()
    STOCKS.update(infos)
    dynamic = [code for code in infos if code not in FIXED_STOCKS]
    print(f'  我的个股取数池: 固定{len(FIXED_STOCKS)} + 上期漏斗动态{len(dynamic)}')
    return dynamic


def _cached_stock_quote(stock_daily, code, trade_date):
    """只取与漏斗数据日完全一致的真实收盘；旧日期/未来日期均不用于补卡。"""
    rows = sorted((r for r in stock_daily.get(code) or []
                   if len(r) >= 5 and str(r[0]) <= trade_date), key=lambda r: str(r[0]))
    if not rows or str(rows[-1][0]) != trade_date:
        return None
    last = rows[-1]
    prev_close = float(rows[-2][1]) if len(rows) >= 2 and float(rows[-2][1]) > 0 else None
    close = float(last[1])
    date = str(last[0])
    return {
        'close': round(close, 2),
        'pctChg': round((close / prev_close - 1) * 100, 2) if prev_close else None,
        'vol': round(float(last[4]) / 10000, 2),
        'quoteDate': f'{date[:4]}-{date[4:6]}-{date[6:]}' if len(date) == 8 else date,
    }


def sync_funnel_stock_membership(pro, trade_date, data, allow_network=True):
    """漏斗生成后同步最终名单及所有“我的个股”下游展示块。

    固定股始终保留；动态股只来自当日第3步且已被第4步排雷过滤。新入围股优先复用
    vcp_cache 当日真实行情，缓存缺失时可批量补取；公告只对新入围股补抓，离线回放标 pending。
    返回并写入 stockMembership 审计块，退出股不得残留在行情/公告/融资/强弱列表。
    """
    infos = _stock_universe_infos(data)
    target_codes = list(infos)
    target = set(target_codes)
    dynamic_codes = [code for code in target_codes if code not in FIXED_STOCKS]
    old_stocks = {s.get('code'): s for s in data.get('stocks') or []}
    old_news = {n.get('stockCode'): n for n in data.get('holdingsNews') or []}
    entered = [code for code in dynamic_codes if code not in old_stocks]
    exited = [code for code in old_stocks if code not in target]
    STOCKS.clear()
    STOCKS.update(infos)
    # 以漏斗实际数据日为准；早间运行时 trade_date 可能晚于最新完整行情日。
    quote_date = str((data.get('funnel') or {}).get('trade_date') or '').replace('-', '') or trade_date

    # 保留本期已抓行情；只给目标中尚无行情的成员补真实收盘。
    quotes = {}
    for code in target_codes:
        if code not in old_stocks:
            continue
        item = dict(old_stocks[code])
        info = infos[code]
        item.update({'code': code, 'name': info['name'], 'industry': info['industry'],
                     'group': info['group'], 'watchPrice': 0,
                     'membership': 'fixed' if code in FIXED_STOCKS else 'funnel',
                     'auto': info.get('auto')})
        quotes[code] = item

    missing_quotes = [code for code in target_codes if code not in quotes]
    cache = _load_json_cache(SECTOR_CROWDING_CACHE_PATH, {})
    stock_daily = cache.get('stock_daily') or {}
    quote_backfilled = []
    for code in list(missing_quotes):
        quote = _cached_stock_quote(stock_daily, code, quote_date)
        if quote:
            quotes[code] = quote
            quote_backfilled.append(code)
            missing_quotes.remove(code)

    if missing_quotes and allow_network and pro is not None:
        try:
            time.sleep(API_DELAY)
            df = pro.daily(ts_code=','.join(missing_quotes), start_date=quote_date, end_date=quote_date)
            for _, row in df.iterrows():
                code = row['ts_code']
                if code not in missing_quotes:
                    continue
                quotes[code] = {
                    'close': round(float(row['close']), 2),
                    'pctChg': round(float(row['pct_chg']), 2),
                    'vol': round(float(row['vol']) / 10000, 2),
                    'quoteDate': f'{quote_date[:4]}-{quote_date[4:6]}-{quote_date[6:]}',
                }
                quote_backfilled.append(code)
            missing_quotes = [code for code in missing_quotes if code not in quotes]
        except Exception as e:
            print(f'  Warning: 新入围股行情补取失败: {e}')

    stocks = []
    for code in target_codes:
        info = infos[code]
        item = dict(quotes.get(code) or {})
        item.update({'code': code, 'name': info['name'], 'industry': info['industry'],
                     'group': info['group'], 'watchPrice': 0,
                     'membership': 'fixed' if code in FIXED_STOCKS else 'funnel',
                     'auto': info.get('auto')})
        item.setdefault('close', None)
        item.setdefault('pctChg', None)
        item.setdefault('vol', None)
        stocks.append(item)
    data['stocks'] = stocks

    # 固定/连续成员使用本批已抓公告；仅新出现的成员需要补抓。
    need_news = [code for code in target_codes if code not in old_news]
    new_anns = {}
    if need_news and allow_network and pro is not None:
        try:
            new_anns = fetch_announcements(pro, trade_date, codes=need_news) or {}
        except Exception as e:
            print(f'  Warning: 新入围股公告补抓失败: {e}')
    news_entries = []
    for code in target_codes:
        info = infos[code]
        if code in old_news:
            entry = dict(old_news[code])
            entry.update({'stockCode': code, 'stockName': info['name'], 'group': info['group'],
                          'industry': info['industry'],
                          'membership': 'fixed' if code in FIXED_STOCKS else 'funnel'})
            entry['itemsStatus'] = entry.get('itemsStatus') or 'ready'
            entry['items'] = [_with_announcement_sentiment(it) for it in (entry.get('items') or [])]
        elif code in new_anns:
            entry = build_holdings_news(new_anns, trade_date, codes=[code])[0]
        else:
            entry = {'stockCode': code, 'stockName': info['name'], 'group': info['group'],
                     'industry': info['industry'],
                     'membership': 'fixed' if code in FIXED_STOCKS else 'funnel',
                     'itemsStatus': 'pending', 'items': []}
        news_entries.append(entry)
    data['holdingsNews'] = news_entries
    data['fixedAnnouncementAlerts'] = build_fixed_announcement_alerts(news_entries)

    # 新成员融资/RS 可在下一次 nightly 全链计算；固定和连续成员保留本批结果。
    for key, code_field in (('marginWatch', 'code'), ('stockRS', 'code')):
        block = data.get(key)
        if not isinstance(block, dict) or not isinstance(block.get('items'), list):
            continue
        retained = []
        for old in block['items']:
            code = old.get(code_field)
            if code not in target:
                continue
            item = dict(old)
            item.update({'code': code, 'name': infos[code]['name'], 'group': infos[code]['group']})
            retained.append(item)
        block['items'] = retained

    audit = {
        'tradeDate': str((data.get('funnel') or {}).get('trade_date') or
                         f'{trade_date[:4]}-{trade_date[4:6]}-{trade_date[6:]}'),
        'fixedCodes': list(FIXED_STOCKS),
        'dynamicCodes': dynamic_codes,
        'entered': entered,
        'exited': exited,
        'quoteBackfilled': quote_backfilled,
        'quotePending': missing_quotes,
        'announcementsPending': [n['stockCode'] for n in news_entries if n.get('itemsStatus') == 'pending'],
        'rule': '南微医学、上海机场、中国中免固定；心脉医疗已清仓移出固定池；其余仅按当日第3步形态名单动态进出，重大排雷股已在漏斗中排除；累计5日常驻规则废止。',
    }
    data['stockMembership'] = audit
    print(f"  我的个股最终名单: 固定{len(FIXED_STOCKS)} + 动态{len(dynamic_codes)}；新进入{len(entered)}，退出{len(exited)}；"
          f"行情待补{len(missing_quotes)}，公告待补{len(audit['announcementsPending'])}")
    return audit


def update_step3_history(data, pro=None, allow_network=True, history_path=None, quote_cache_path=None):
    """记录第3步历史、本轮连续入选日期与固定入选收盘的模拟收益。"""
    try:
        from step3_tracking import cached_close, normalize_date, update_entry_tracking
        funnel = data.get('funnel') or {}
        steps = funnel.get('steps') or []
        s3 = next((s for s in steps if s.get('key') == 'vcp'), None)
        if s3 is None:
            return
        td = normalize_date(funnel.get('trade_date'))
        rows = s3.get('rows') or []
        history_path = str(history_path or STEP3_HISTORY_PATH)
        quote_cache_path = str(quote_cache_path or SECTOR_CROWDING_CACHE_PATH)
        hist = _load_json_cache(history_path, {})
        days = hist.setdefault('days', {})
        meta = hist.setdefault('stocks', {})
        quote_cache = _load_json_cache(quote_cache_path, {}) or {}
        stock_daily = quote_cache.get('stock_daily') or {}
        close_for = lambda code, date: cached_close(stock_daily, code, date)
        if td:
            update_entry_tracking(hist, rows, td, close_for)

        # 入选价/本期收盘有缺口时，只批量补一次真实未复权日线；不以0%代替缺失。
        pending = [r for r in rows if (r.get('entryTracking') or {}).get('status') != 'ready']
        if pending and td and allow_network and pro is not None:
            try:
                entry_dates = [normalize_date((r.get('entryTracking') or {}).get('entryDate'))
                               for r in rows]
                entry_dates = [d for d in entry_dates if d]
                start_date = min(entry_dates or [td])
                codes = sorted({r.get('code') for r in pending if r.get('code')})
                if codes:
                    time.sleep(API_DELAY)
                    df = pro.daily(ts_code=','.join(codes), start_date=start_date, end_date=td)
                    fetched = {}
                    for _, quote in df.iterrows():
                        code = normalize_date(quote.get('trade_date')) and quote.get('ts_code')
                        date = normalize_date(quote.get('trade_date'))
                        close = quote.get('close')
                        if code and date:
                            fetched[(code, date)] = close
                    close_for = lambda code, date: (cached_close(stock_daily, code, date)
                                                    if cached_close(stock_daily, code, date) is not None
                                                    else fetched.get((code, date)))
                    update_entry_tracking(hist, rows, td, close_for)
            except Exception as e:
                print(f'  Warning: 第三步入选收益行情补取失败，保留待补状态: {e}')

        for dd in sorted(days)[:-STEP3_HISTORY_KEEP]:
            del days[dd]
        # 元数据与累计统计；currentEntry已由纯追踪函数按本轮连续性维护。
        for r in rows:
            c = r.get('code')
            if not c:
                continue
            m = meta.setdefault(c, {'name': r.get('name'), 'sector': r.get('sector')})
            m['name'] = m.get('name') or r.get('name')
            m['sector'] = m.get('sector') or r.get('sector')
        cnt = _step3_day_counts(hist)
        for c, m in meta.items():
            m['days'] = cnt.get(c, 0)
            hits = [d for d, codes in days.items() if c in codes]
            if hits:
                m['first'], m['last'] = hits[0], hits[-1]
        hist['note'] = ('第三步入选历史：每日记录共振轨与形态观察轨最终名单；历史累计天数仅供复盘，'
                        '不再因累计满5日自动常驻。entryTracking按本轮连续入选固定入选价，退出重进重新开始。')
        _save_json_cache(history_path, hist)
        # selQualified 仅为旧数据兼容标记，前端和名单逻辑均不再使用。
        for r in rows:
            n = cnt.get(r.get('code'), 0)
            r['selDays'] = n
            r['selQualified'] = n >= STEP3_AUTO_WATCH_DAYS
        rows_by_code = {r.get('code'): r for r in rows}
        vcp = data.get('vcpStocks') or {}
        for key in ('items', 'patternCandidates', 'resonanceItems', 'observationItems'):
            for item in vcp.get(key) or []:
                row = rows_by_code.get(item.get('code'))
                if row is not None:
                    item['entryTracking'] = dict(row.get('entryTracking') or {})
                    item['selDays'] = row.get('selDays')
        if vcp:
            vcp['entryTrackingRule'] = hist.get('entryTrackingRule')
        if td:
            ready = sum((r.get('entryTracking') or {}).get('status') == 'ready' for r in rows)
            print(f"  step3History: {td} 记录 {len(days[td])} 只；本轮入选收益 ready={ready}，"
                  f"待补={len(rows) - ready}")
        return {r.get('code'): r.get('entryTracking') for r in rows if r.get('code')}
    except Exception as e:
        print(f"  Warning: update_step3_history failed (keep old): {e}")


def _funnel_sector_link(sector, core_sectors, watch_sectors, flow, trade_date, sector_fit=None):
    """板块联动只解释个股环境；watch 永不取得核心共振资格。"""
    if sector in core_sectors:
        return {'sectorLinkTier': 'core', 'sectorLinkLabel': '核心共振',
                'sectorLinkReason': f'{trade_date} 原严格第2步核心板块；仅原items可进入reson'}
    if sector in watch_sectors:
        return {'sectorLinkTier': 'watch', 'sectorLinkLabel': '观察联动',
                'sectorLinkReason': f'{trade_date} 第2步观察板块；不进入reson，也不改变核心排序'}
    net20, net10 = (flow or {}).get('net20'), (flow or {}).get('net10')
    weak = ('不配合' in str(sector_fit or '')
            or (isinstance(net20, (int, float)) and isinstance(net10, (int, float))
                and net20 < 0 and net10 < 0))
    if weak:
        return {'sectorLinkTier': 'weak', 'sectorLinkLabel': '板块偏弱',
                'sectorLinkReason': '板块不配合或net20/net10均为负；只提示联动，不作为重大排雷'}
    return {'sectorLinkTier': 'neutral', 'sectorLinkLabel': '板块中性',
            'sectorLinkReason': '未命中核心/观察联动；不隐藏形态，不作为重大排雷'}


# ── 杯柄 / VCP 经典度：只解释和排序既有候选，不参与任何入选硬门 ──
_CLASSIC_PATTERN_ORDER = {'VCP收缩型': 0, '杯柄型': 1, '底部整理': 2, '超窄幅整理': 2,
                          '底部平台型': 2, '平台整理': 3, '旗形整理': 4}


def _classic_number(value):
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _classic_component(components, key, label, score, maximum, note):
    components.append({'key': key, 'label': label, 'score': round(max(0.0, min(score, maximum)), 1),
                       'maxScore': maximum, 'note': note})


def _classic_distance(item, source):
    bp = item.get('buyPoint') or {}
    value = _classic_number(bp.get('distanceToPivotPct'))
    if value is None:
        value = _classic_number((source or {}).get('distPct'))
    if value is None:
        value = _classic_number(item.get('distMain'))
    return value


def _classic_distance_component(components, item, source, maximum):
    value = _classic_distance(item, source)
    distance = abs(value) if value is not None else None
    if distance is None:
        score = 0.0
    elif distance <= 2:
        score = maximum
    elif distance <= 4:
        score = maximum * 0.8
    elif distance <= 5:
        score = maximum * 0.6
    elif distance <= 8:
        score = maximum * 0.4
    elif distance <= 12:
        score = maximum * 0.2
    else:
        score = 0.0
    _classic_component(components, 'pivotDistance', '距枢轴', score, maximum,
                       f"识别窗口距枢轴{value:.2f}%" if value is not None else '距枢轴证据缺失')


def _classic_daily_trend_component(components, item, source, maximum):
    evidence = item.get('vcpDailyTrend') or (source or {}).get('dailyTrend') or {}
    passed = item.get('dailyTrendPass')
    if passed is None:
        passed = (source or {}).get('dailyTrendPass', evidence.get('pass'))
    score = maximum if passed is True else 0.0
    values = ('；'.join(f"{key.upper()}={evidence[key]}" for key in ('close', 'ma50', 'ma150', 'ma200')
                       if evidence.get(key) is not None) or '均线数值缺失')
    _classic_component(components, 'dailyTrend', '日线趋势', score, maximum,
                       ('close>MA50>MA150>MA200通过' if passed is True else '日线严格多头未通过/证据缺失')
                       + '；' + values)


def _classic_finish(item, components):
    raw = sum(c['score'] for c in components)
    defects = list(item.get('defects') or [])
    score = int(round(min(raw, 69.0) if defects else raw))
    label = ('瑕疵参考' if defects else '经典度高' if score >= 85 else
             '经典度较高' if score >= 75 else '经典度一般')
    note = '；'.join(f"{c['label']} {c['score']:g}/{c['maxScore']:g}（{c['note']}）" for c in components)
    if defects:
        note += '；存在瑕疵：' + '、'.join(defects) + '，经典度封顶69且不得升精选'
    note += '。仅使用识别日及此前证据，不读取突破后收益；经典度只表示形态完整度，不是胜率或荐股分'
    return {'classicScore': score, 'classicLabel': label, 'classicNote': note,
            'classicComponents': components, 'futureDataUsed': False}


def _classic_cup_assessment(item):
    cup = item.get('cupHandle') or {}
    if not cup:
        return None
    components = []
    depth = _classic_number(cup.get('cupDepth'))
    depth_score = (15 if depth is not None and 15 <= depth <= 30 else
                   11 if depth is not None and 12 <= depth <= 33 else 0)
    _classic_component(components, 'cupDepth', '杯深', depth_score, 15,
                       f"杯深{depth:.2f}%；15%~30%为经典高分区，硬门12%~33%不变"
                       if depth is not None else '杯深证据缺失')
    bottom_days = _classic_number(cup.get('bottomZoneDays'))
    _classic_component(components, 'cupShape', 'U形杯底', 5 if bottom_days is not None and bottom_days >= 3 else 0, 5,
                       f"杯底3%区域停留{bottom_days:g}日；至少3日" if bottom_days is not None else 'U形杯底证据缺失')
    position = _classic_number(cup.get('handlePosition'))
    position_score = (15 if position is not None and 0.50 <= position <= 0.85 else
                      12 if position is not None and 0.85 < position <= 1.0 else
                      10 if position is not None and 0.45 <= position < 0.50 else 0)
    _classic_component(components, 'handlePosition', '柄位', position_score, 15,
                       f"柄底位于杯体{position * 100:.1f}%高度；上半区更经典"
                       if position is not None else '柄位证据缺失')
    amplitude = _classic_number(cup.get('amplitude'))
    amplitude_score = (15 if amplitude is not None and amplitude <= 6 else
                       12 if amplitude is not None and amplitude <= 8 else
                       9 if amplitude is not None and amplitude <= 10 else 0)
    _classic_component(components, 'handleAmplitude', '柄振幅', amplitude_score, 15,
                       f"柄振幅{amplitude:.2f}%；≤6%最紧，既有10%硬门不变"
                       if amplitude is not None else '柄振幅证据缺失')
    vol_ratio = _classic_number(cup.get('volRatio'))
    tail_ratio = _classic_number(cup.get('tailRatio'))
    volume_score = (10 if vol_ratio is not None and vol_ratio <= 0.80 else
                    8 if vol_ratio is not None and vol_ratio <= 0.95 else
                    6 if vol_ratio is not None and vol_ratio < 1 else 0)
    volume_score += (5 if tail_ratio is not None and tail_ratio <= 1.0 else
                     3 if tail_ratio is not None and tail_ratio <= 1.20 else 0)
    _classic_component(components, 'handleVolume', '柄/杯量能', volume_score, 15,
                       f"柄/杯均量比{vol_ratio if vol_ratio is not None else '—'}；"
                       f"柄末段量比{tail_ratio if tail_ratio is not None else '—'}；总体清淡优先，允许末端温和放量")
    recovery = _classic_number(cup.get('pivotRecovery'))
    overshoot = _classic_number(cup.get('rightSideOvershootPct'))
    pivot_score = (8 if recovery is not None and recovery >= 98 else
                   6 if recovery is not None and recovery >= 95 else
                   4 if recovery is not None and recovery >= 92 else 0)
    pivot_score += (7 if overshoot is not None and overshoot <= 0 else
                    6 if overshoot is not None and overshoot <= 2 else
                    4 if overshoot is not None and overshoot <= 5 else 0)
    _classic_component(components, 'pivotRecovery', '杯沿收复', pivot_score, 15,
                       f"枢轴/左杯沿{recovery if recovery is not None else '—'}%；"
                       f"右侧超杯沿{overshoot if overshoot is not None else '—'}%；92%与5%硬门不变")
    weekly = cup.get('weeklyTrend') or {}
    ma_bull = weekly.get('maBull150_200') is True
    weekly_pass = weekly.get('pass') is True
    weekly_score = 10 if weekly_pass and ma_bull else (6 if ma_bull and weekly.get('bollPass') is True else 0)
    _classic_component(components, 'weeklyTrend', '周趋势', weekly_score, 10,
                       f"周MA150>MA200={'是' if ma_bull else '否/缺失'}；周BOLL趋势={'通过' if weekly_pass else '包容/未通过'}；原硬门不变")
    _classic_distance_component(components, item, cup, 10)
    return _classic_finish(item, components)


def _classic_swing_vcp_assessment(item, swing):
    components = []
    contractions = [_classic_number(x) for x in (swing.get('contractions') or [])]
    contractions = [x for x in contractions if x is not None]
    count = len(contractions)
    count_score = 10 if 3 <= count <= 4 else (8 if 5 <= count <= 6 else (7 if count == 2 else 0))
    _classic_component(components, 'contractionCount', '收缩次数', count_score, 10,
                       f"识别到{count}次；3~4次最清晰，5~6次仍可参考")
    last = contractions[-1] if contractions else None
    last_score = (20 if last is not None and last <= 8 else
                  18 if last is not None and last <= 10 else
                  10 if last is not None and last <= 15 else 0)
    _classic_component(components, 'lastContraction', '末次收缩', last_score, 20,
                       f"末次振幅{last:.2f}%；理想3%~8%" if last is not None else '末次收缩证据缺失')
    ratio = last / contractions[0] if contractions and contractions[0] > 0 else None
    ratio_score = (15 if ratio is not None and ratio <= 0.50 else
                   13 if ratio is not None and ratio <= 0.67 else
                   10 if ratio is not None and ratio <= 0.80 else
                   7 if ratio is not None and ratio < 1 else 0)
    _classic_component(components, 'contractionRatio', '末/首收缩', ratio_score, 15,
                       f"末/首振幅比{ratio:.3f}；右侧明显紧于左侧更经典" if ratio is not None else '首末收缩比缺失')
    first_vol, last_vol = _classic_number(swing.get('volFirst')), _classic_number(swing.get('volLast'))
    vol_ratio = last_vol / first_vol if first_vol is not None and first_vol > 0 and last_vol is not None else None
    vol_score = (15 if vol_ratio is not None and vol_ratio <= 0.60 else
                 12 if vol_ratio is not None and vol_ratio <= 0.80 else
                 9 if vol_ratio is not None and vol_ratio < 1 else 0)
    _classic_component(components, 'firstLastVolume', '首末均量', vol_score, 15,
                       f"末/首均量比{vol_ratio:.3f}；总体量缩" if vol_ratio is not None else '首末均量证据缺失')
    volume_ma = swing.get('volumeMA') or {}
    ma_ratio = _classic_number(volume_ma.get('ma10ToBase'))
    ma_score = (10 if ma_ratio is not None and ma_ratio <= 0.80 else
                8 if ma_ratio is not None and ma_ratio <= 1.0 else
                5 if ma_ratio is not None and ma_ratio <= 1.20 else 0)
    _classic_component(components, 'volumeMA', 'MA10/长均量', ma_score, 10,
                       f"MA10/长均量={ma_ratio:.3f}；短均量低于长均量更经典" if ma_ratio is not None else '均量均线证据缺失')
    _classic_daily_trend_component(components, item, swing, 15)
    _classic_distance_component(components, item, swing, 15)
    return _classic_finish(item, components)


def _classic_fixed_vcp_assessment(item, fixed):
    components = []
    amplitude = _classic_number(fixed.get('amplitude'))
    amp_score = (20 if amplitude is not None and amplitude <= 6 else
                 17 if amplitude is not None and amplitude <= 8 else
                 12 if amplitude is not None and amplitude <= 10.5 else 0)
    _classic_component(components, 'fixedAmplitude', '区间振幅', amp_score, 20,
                       f"固定区间振幅{amplitude:.2f}%；≤6%最紧" if amplitude is not None else '区间振幅缺失')
    seg = [_classic_number(x) for x in (fixed.get('segAmps') or [])]
    seg = [x for x in seg if x is not None]
    strict = len(seg) >= 3 and all(seg[i] < seg[i - 1] for i in range(1, len(seg)))
    adjacent = max((seg[i] / seg[i - 1] for i in range(1, len(seg)) if seg[i - 1] > 0), default=None)
    seg_score = (20 if strict else 16 if adjacent is not None and adjacent <= 1.05 else
                 13 if adjacent is not None and adjacent <= 1.10 else 0)
    _classic_component(components, 'threeContractions', '三段收缩', seg_score, 20,
                       f"三段振幅{'→'.join(f'{x:g}' for x in seg) if seg else '—'}%；严格递减最经典")
    interval_vol = _classic_number(fixed.get('volRatio'))
    interval_score = (15 if interval_vol is not None and interval_vol <= 0.75 else
                      12 if interval_vol is not None and interval_vol <= 0.90 else
                      9 if interval_vol is not None and interval_vol < 1 else 0)
    _classic_component(components, 'intervalVolume', '区间/前段量', interval_score, 15,
                       f"区间/前20日均量{interval_vol:.3f}" if interval_vol is not None else '阶段量比缺失')
    first_vol, last_vol = _classic_number(fixed.get('volFirst')), _classic_number(fixed.get('volLast'))
    vol_ratio = last_vol / first_vol if first_vol is not None and first_vol > 0 and last_vol is not None else None
    first_last_score = (10 if vol_ratio is not None and vol_ratio <= 0.70 else
                        8 if vol_ratio is not None and vol_ratio <= 0.85 else
                        6 if vol_ratio is not None and vol_ratio < 1 else 0)
    _classic_component(components, 'firstLastVolume', '首末均量', first_last_score, 10,
                       f"末/首均量比{vol_ratio:.3f}" if vol_ratio is not None else '首末均量证据缺失')
    _classic_daily_trend_component(components, item, fixed, 15)
    _classic_distance_component(components, item, fixed, 20)
    return _classic_finish(item, components)


def _classic_low_vol_vcp_assessment(item, low):
    structure = item.get('vcpStructure') or low.get('vcpStructure') or low
    components = []
    amplitude = _classic_number(structure.get('amplitudePct', structure.get('amplitude')))
    amp_score = (25 if amplitude is not None and amplitude <= 4 else
                 22 if amplitude is not None and amplitude <= 6 else
                 18 if amplitude is not None and amplitude < 8 else 0)
    _classic_component(components, 'lowVolAmplitude', '区间振幅', amp_score, 25,
                       f"振幅{amplitude:.3f}%；严格<8%硬门不变" if amplitude is not None else '振幅证据缺失')
    below = _classic_number(structure.get('belowVol20RatioPct'))
    below_score = (30 if below is not None and below >= 98 else
                   27 if below is not None and below >= 95 else
                   23 if below is not None and below > 90 else 0)
    _classic_component(components, 'belowVol20', '低于PIT VOL20', below_score, 30,
                       f"低于VOL20占比{below:.3f}%；>90%硬门不变" if below is not None else 'PIT VOL20证据缺失')
    days = _classic_number(structure.get('tradingDays', low.get('days')))
    day_score = 10 if days is not None and 31 <= days <= 120 else (8 if days is not None and days > 120 else 0)
    _classic_component(components, 'lowVolDays', '持续日数', day_score, 10,
                       f"持续{days:g}个交易日；至少31日" if days is not None else '持续日数缺失')
    _classic_daily_trend_component(components, item, low, 20)
    _classic_distance_component(components, item, low, 15)
    return _classic_finish(item, components)


def _classic_bottom_assessment(item):
    """底部孕育经典度：持续吸筹/量缩/枢轴就绪用于排序，不改变任何入选硬门。"""
    evidence = item.get('patternEvidence') or {}
    if evidence.get('type') != '底部整理':
        return None
    components = []
    structure = evidence.get('weeklyStructure')
    structure_score = {'weekly_flat': 15, 'multi_bottom': 12, 'higher_lows': 10}.get(structure, 0)
    _classic_component(components, 'weeklyStructure', '周线底部结构', structure_score, 15,
                       f"{evidence.get('weeklyStructureLabel') or '结构缺失'}；长期走平优先，多重底/抬升低点保留")
    amplitude = _classic_number(evidence.get('amplitude'))
    amplitude_score = (15 if amplitude is not None and amplitude <= 30 else
                       10 if amplitude is not None and amplitude <= 40 else
                       6 if amplitude is not None and amplitude <= 45 else 0)
    _classic_component(components, 'bottomAmplitude', '底部振幅', amplitude_score, 15,
                       f"振幅{amplitude:.2f}%；30%以内更紧，45%硬门不变" if amplitude is not None else '振幅证据缺失')
    drift = abs(_classic_number(evidence.get('drift')) or 999)
    slope = abs(_classic_number(evidence.get('trendSlopePct')) or 999)
    flat_score = 10 if drift <= 8 and slope <= 10 else (6 if drift <= 15 and slope <= 20 else 0)
    _classic_component(components, 'weeklyFlat', '长期走平', flat_score, 10,
                       f"首末漂移{evidence.get('drift')}%、回归{evidence.get('trendSlopePct')}%；原15%/20%硬门不变")
    volume_ratio = _classic_number(evidence.get('volumeLastToFirst'))
    volume_score = (20 if volume_ratio is not None and volume_ratio <= 0.80 else
                    16 if volume_ratio is not None and volume_ratio < 1 else
                    9 if volume_ratio is not None and volume_ratio <= 1.15 else 0)
    _classic_component(components, 'bottomVolume', '底部总体量缩', volume_score, 20,
                       f"末/首1/3均量比{volume_ratio:.3f}；<1为量缩，仅排序不新增硬门"
                       if volume_ratio is not None else '首末均量证据缺失')
    positive_ratio = _classic_number(evidence.get('moneyflowPositiveRatioPct'))
    covered_days = evidence.get('moneyflowCoveredDays')
    complete = covered_days == evidence.get('moneyflowDays') and evidence.get('moneyflowDays', 0) > 0
    positive_days = evidence.get('moneyflowPositiveDays')
    total_days = evidence.get('moneyflowDays')
    persistence_score = (15 if complete and positive_ratio is not None and positive_ratio >= 55 else
                         12 if complete and positive_ratio is not None and positive_ratio >= 50 else
                         6 if complete else 0)
    _classic_component(components, 'moneyflowPersistence', '区间吸筹持续性', persistence_score, 15,
                       f"已覆盖{covered_days}/{total_days}日，其中净流入{positive_days}日（占已覆盖{positive_ratio}%）；累计>0原硬门不变"
                       if positive_ratio is not None else '区间流入天数证据缺失')
    recent_pass = evidence.get('moneyflowRecent20Pass') is True
    recent_days = evidence.get('moneyflowRecent20PositiveDays')
    recent_covered = evidence.get('moneyflowRecent20CoveredDays')
    recent_total = evidence.get('moneyflowRecent20Days')
    recent_net = _classic_number(evidence.get('moneyflowRecent20NetInflow'))
    recent_score = (10 if recent_pass and (recent_days or 0) >= 10 else 7 if recent_pass else 0)
    _classic_component(components, 'recentMoneyflow', '近20日资金延续', recent_score, 10,
                       f"近20日覆盖{recent_covered}/{recent_total}日、净流入{recent_days}日、累计{recent_net}亿元；缺失不当作0"
                       if recent_net is not None else '近20日资金证据缺失')
    _classic_distance_component(components, item, evidence, 15)
    return _classic_finish(item, components)


def _classic_pattern_assessment(item):
    """处理已识别的杯柄/VCP/底部；不补造缺失结构，不使用任何未来数据。"""
    pattern = item.get('pattern')
    if pattern == '杯柄型':
        return _classic_cup_assessment(item)
    if pattern == '底部整理':
        return _classic_bottom_assessment(item)
    if pattern != 'VCP收缩型':
        return None
    entry = item.get('vcpEntryId')
    low = item.get('lowVolTight')
    fixed = item.get('fixedBase')
    bottom_reversal = item.get('bottomReversal')
    if entry == 'bottom_reversal' or bottom_reversal:
        return (_classic_swing_vcp_assessment(item, bottom_reversal)
                if bottom_reversal else None)
    if entry == 'low_vol_tight' or low:
        return _classic_low_vol_vcp_assessment(item, low or item)
    # 旧快照的fixedBase可能未回填vcpEntryId，实际结构优先于缺失的旧标记。
    if entry == 'fixed_base' or fixed:
        return _classic_fixed_vcp_assessment(item, fixed or item)
    daily, weekly = item.get('daily') or {}, item.get('weekly') or {}
    swing = daily if daily.get('contractions') else weekly
    return _classic_swing_vcp_assessment(item, swing) if swing else None


def _rotation_overheat_penalty(stat):
    """把轮动过热程度换成0~25分惩罚；10日累计涨幅只展示，不抵减频繁上榜风险。"""
    if not stat or not stat.get('overheat'):
        return {'penalty': 0, 'rawPenalty': 0, 'capped': False}
    hits = int(_classic_number(stat.get('hits10')) or 0)
    streak = int(_classic_number(stat.get('streak')) or 0)
    hit_extra = max(0, hits - ROTATION_OVERHEAT_HITS) * ROTATION_PENALTY_HIT_STEP
    streak_extra = (ROTATION_PENALTY_STREAK_BASE
                    + max(0, streak - ROTATION_OVERHEAT_STREAK) * ROTATION_PENALTY_STREAK_STEP
                    if streak >= ROTATION_OVERHEAT_STREAK else 0)
    raw = ROTATION_PENALTY_BASE + hit_extra + streak_extra
    return {'penalty': min(ROTATION_PENALTY_MAX, raw), 'rawPenalty': raw,
            'capped': raw > ROTATION_PENALTY_MAX}


def _rotation_admission_assessment(item, sector_names, rot_map):
    """行业与全部真实概念取最大单项惩罚，避免一股多概念被重复扣分。"""
    matches = []
    for name in dict.fromkeys(x for x in sector_names if x):
        stat = rot_map.get(name)
        if not stat or not stat.get('overheat'):
            continue
        penalty = _rotation_overheat_penalty(stat)
        matches.append({'sector': name, 'hits10': stat.get('hits10'),
                        'streak': stat.get('streak'), 'cum10': stat.get('cum10'), **penalty})
    matches.sort(key=lambda x: (-x['penalty'], -(x['hits10'] or 0),
                                -(x['streak'] or 0), x['sector']))
    penalty = matches[0]['penalty'] if matches else 0
    classic = _classic_number(item.get('classicScore'))
    admission = max(0, round(classic - penalty, 2)) if classic is not None else None
    evidence = None
    if matches:
        dominant = matches[0]
        evidence = {
            'sectors': matches, 'dominantSector': dominant['sector'],
            'rule': (f'过热基础-{ROTATION_PENALTY_BASE}；10日上榜每多于{ROTATION_OVERHEAT_HITS}次再-'
                     f'{ROTATION_PENALTY_HIT_STEP}；当前连续≥{ROTATION_OVERHEAT_STREAK}天另-'
                     f'{ROTATION_PENALTY_STREAK_BASE}，每多1天再-{ROTATION_PENALTY_STREAK_STEP}；'
                     f'单项封顶-{ROTATION_PENALTY_MAX}，行业与概念不叠加'),
            'note': (f"{dominant['sector']}：10日上榜{dominant['hits10']}次/连续{dominant['streak']}天，"
                     f"轮动惩罚-{penalty}" +
                     (f'；经典形态分{classic:g}→入选分{admission:g}' if classic is not None and admission is not None
                      else '；经典形态分缺失，入选分留空')),
        }
    return {'rotationPenalty': penalty, 'admissionScore': admission,
            'rotationPenaltyEvidence': evidence}


def _pattern_classic_sort_key(item, track_rank=None):
    """保持轨道/瑕疵/形态/资金优先级，同层按轮动调整后的入选分与距枢轴排序。"""
    key = [track_rank.get(item.get('track'), 3)] if track_rank is not None else []
    money = item.get('moneyConfirmation')
    money_ready = (money.get('confirmed') if isinstance(money, dict)
                   else (item.get('mfDays') or 0) >= 6)
    score = _classic_number(item.get('admissionScore'))
    if score is None:
        score = _classic_number(item.get('classicScore'))
    bp = item.get('buyPoint') or {}
    distance = _classic_number(bp.get('distanceToPivotPct'))
    if distance is None:
        distance = _classic_number(item.get('distPct'))
    if distance is None:
        distance = _classic_number(item.get('distMain'))
    key.extend([1 if item.get('defects') else 0,
                _CLASSIC_PATTERN_ORDER.get(item.get('pattern'), 4),
                0 if money_ready else 1, 1 if score is None else 0,
                -score if score is not None else 0,
                distance if distance is not None else 99])
    return tuple(key)


def _funnel_pattern_decision(item, sm_days):
    """非共振精选的独立分层；不修改pattern及历史识别证据。"""
    pattern = item.get('pattern')
    defects = list(item.get('defects') or [])
    entry = item.get('vcpEntryId')
    fixed = bool(pattern == 'VCP收缩型'
                 and (entry == 'fixed_base' or item.get('fixedBase')))
    bottom_reversal = bool(pattern == 'VCP收缩型' and entry == 'bottom_reversal')
    quality = ('fixed_base' if fixed else
               'bottom_reversal' if bottom_reversal else
               'low_vol_tight' if pattern == 'VCP收缩型' and entry == 'low_vol_tight' else
               'strict' if pattern == 'VCP收缩型' else
               'fuzzy' if defects else 'qualified')
    label = ('固定区间收缩' if fixed else
             VCP_BOTTOM_REVERSAL_ENTRY_LABEL if bottom_reversal else pattern)
    evidence = item.get('patternEvidence') or {}
    interval_net = evidence.get('intervalNetInflow')
    interval_required = bool(pattern in ('平台整理', '底部整理') or bottom_reversal)
    interval_pass = bool(interval_required
                         and evidence.get('moneyflowCoveragePct') == 100
                         and isinstance(interval_net, (int, float)) and not isinstance(interval_net, bool)
                         and interval_net > 0)
    required_days = 4 if interval_required else 6
    smart_pass = sm_days >= required_days
    money = {
        'positiveDays': sm_days, 'requiredDays': required_days, 'smartMoneyPass': smart_pass,
        'intervalRequired': interval_required,
        'intervalNetInflow': interval_net if interval_required else None,
        'intervalCoveragePct': evidence.get('moneyflowCoveragePct') if interval_required else None,
        'intervalPass': interval_pass if interval_required else None,
        'confirmed': bool(smart_pass and (interval_pass if interval_required else True)),
        'label': (f'近10日主力净流入{sm_days}天（精选需≥{required_days}天）'
                  + (f'；完整区间净流入{interval_net}亿元' if interval_required else '')),
    }
    in_pool = bool(item.get('inPool'))
    cherry = False
    if in_pool:
        if pattern == 'VCP收缩型':
            # 底部反转入口永远只作储备；其他既有strict/low_vol_tight入口不变。
            cherry = quality in ('strict', 'low_vol_tight') and sm_days >= 6
        elif pattern == '杯柄型':
            cherry = sm_days >= 6
        elif pattern in ('平台整理', '底部整理'):
            cherry = not defects and interval_pass and sm_days >= 4
        elif pattern == '旗形整理':
            cherry = not defects and sm_days >= 6
    reasons = []
    if not cherry:
        if not in_pool:
            reasons.append('非原精选池')
        if bottom_reversal:
            reasons.append('底部反转VCP仅入储备，不升精选')
        elif pattern == 'VCP收缩型' and quality not in ('strict', 'low_vol_tight'):
            reasons.append('固定区间收缩不升精选' if fixed else 'VCP入口不属于strict/low_vol_tight')
        if pattern in ('平台整理', '底部整理', '旗形整理') and defects:
            reasons.append('形态存在瑕疵')
        if interval_required and not interval_pass:
            reasons.append(str(evidence.get('moneyflowReason') or '完整区间净流入未大于0或覆盖不完整'))
        if pattern in ('VCP收缩型', '杯柄型', '平台整理', '底部整理', '旗形整理') and not smart_pass:
            reasons.append(f'资金未确认（{sm_days}/10天，需≥{required_days}天）')
        if pattern not in ('VCP收缩型', '杯柄型', '平台整理', '底部整理', '旗形整理'):
            reasons.append('形态类型不在精选规则')
    return {'patternQuality': quality, 'patternLabel': label,
            'moneyConfirmation': money, 'cherry': cherry, 'reserveReasons': reasons}


def build_funnel(data):
    """总览五步漏斗结论汇总（2026-09-27 用户正式指令：0窗口→1宽基→2板块→3个股→4排雷）。

    纯汇总层：只读既有块（longWindow/broadTrend/broadVcp/bottomWatch/sectorScan/
    sectorFlows/vcpStocks/mineWatch/dualAxes/actionableSectors）+ 本地缓存
    （宽基指数日线、sector_history），零新增 API 调用。
    板块生命周期（2026-09-27 用户拍板规则）：
      积聚期=bottomWatch 命中；启动期=sectorScan 启动确认；高潮期=scan 高潮/双头风险；
      退潮期=近5日净流出 且 一年价格分位≥70%；主升期=近20日涨>10% 且 近5日净流入；
      其余=半路。优先级：积聚>启动>高潮>退潮>主升>半路。
    第2步入选=（积聚期∪启动期）且 板块形态达标（VCP/底部/杯柄任一+缩量极致，2026-09-27 升级）。
    """
    hist = _load_sector_history()
    from bottom_concepts import cached_stock_concepts
    from funnel_linkage import (EARLY_SCAN_STATUSES, aligned_eci_delta,
                                assess_stock_linkage, build_aligned_eci)
    stock_concepts = cached_stock_concepts(
        _load_json_cache(SECTOR_CROWDING_CACHE_PATH, {}) or {})
    flows = {i['name']: i for i in (data.get('sectorFlows') or {}).get('items') or []}
    industry_names = set(flows)
    concept_names = {str(i.get('name')) for i in data.get('conceptSectors') or [] if i.get('name')}
    sector_universe = {
        'industryCount': len(industry_names), 'conceptCount': len(concept_names),
        'industries': sorted(industry_names), 'concepts': sorted(concept_names),
        'sharedNames': sorted(industry_names & concept_names),
        'referenceDate': str((data.get('sectorFlows') or {}).get('trade_date') or ''),
        'source': '板块大栏目 sectorFlows 行业 ∪ conceptSectors 概念',
    }
    sector_types = {name: '行业' for name in industry_names}
    for name in concept_names:
        sector_types.setdefault(name, '概念')
    # 第2步与板块大栏目共用110行业+15概念目录。概念资金只读真实THS成分聚合历史，
    # 不读取大栏目静态mainFlow，也不把所属行业资金复制到概念。
    for name in sorted(concept_names - industry_names):
        rows = _history_series(hist, name)
        flow = {'name': name, 'sectorType': '概念'}
        if rows:
            for window in (1, 5, 10, 20):
                flow[f'net{window}'] = round(sum(r[1] for r in rows[-window:]), 2)
        flows[name] = flow
    bw_map = {i['sector']: i for i in (data.get('bottomWatch') or {}).get('items') or []}
    scan_map = {i['sector']: i for i in (data.get('sectorScan') or {}).get('items') or []}
    for item in list(bw_map.values()) + list(scan_map.values()):
        sector_types.setdefault(item['sector'], item.get('sectorType') or '行业')
    # 第2步目录就是ECI联动目录；原31个一级行业ECI保留，不另造一套股票池。
    aligned_eci, eci_aligned_map = build_aligned_eci(
        hist, sector_universe, sector_types, data.get('eciData'), SECTOR_TO_L1)
    data['eciUniverse'] = aligned_eci
    sector_universe['eciCoverage'] = aligned_eci['coverage']

    def _eci_aligned(name):
        item = eci_aligned_map.get(name) or {}
        score = item.get('eci')
        return {'sector': name, 'sectorType': item.get('sectorType') or sector_types.get(name),
                'eci': score, 'adjustment': aligned_eci_delta(score),
                'parent': item.get('parent'), 'parentEci': item.get('parentEci'),
                'sampleDays': item.get('sampleDays') or 0,
                'status': item.get('status') or 'pending'}

    def _scan_evidence(name):
        item = scan_map.get(name) or {}
        if not item:
            return None
        return {k: item.get(k) for k in ('status', 'score', 'consecutiveDays', 'netInflow1d',
                                         'netInflow5d', 'pct5d', 'tier', 'histPct', 'lowVol')}

    mine_codes = {m['code'] for m in (data.get('mineWatch') or {}).get('items') or []}
    # 第3步最终防线：即使用户数据块来自旧缓存，也重新用日K核验60日新低。
    vcp_cache_path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                  'cache', 'vcp_cache.json')
    recent_low_daily = (_load_json_cache(vcp_cache_path, {}) or {}).get('stock_daily') or {}

    def _recent_low_for_item(item):
        rows = recent_low_daily.get(item.get('code')) or []
        if rows:
            return _recent_60d_low_gate_from_stock_rows(rows)
        return item.get('recent60dLowGate') or {
            'status': 'insufficient', 'recentNewLow': None, 'eligible': None,
            'reason': '本地日K不可用，60日新低状态待核验', 'rule': RECENT_60D_LOW_RULE}

    def _sector_stats(name):
        """sector_history 逐日序列 → (ret20%, 一年价格分位%)（复利近似）。"""
        rows = _history_series(hist, name)
        if len(rows) < 30:
            return None, None
        rets = [r[2] for r in rows]
        level, levels = 1.0, []
        for r in rets[-250:]:
            level *= (1 + r / 100.0)
            levels.append(level)
        ret20 = round((levels[-1] / levels[-21] - 1) * 100, 1) if len(levels) >= 21 else None
        pct1y = _pct_rank100(levels, levels[-1])
        return ret20, pct1y

    def _lifecycle(name):
        if name in bw_map:
            return '积聚期'
        st = (scan_map.get(name) or {}).get('status') or ''
        if '启动' in st:
            return '启动期'
        if '高潮' in st or '双头' in st:
            return '高潮期'
        fl = flows.get(name) or {}
        ret20, pct1y = _sector_stats(name)
        if (fl.get('net5') or 0) < 0 and pct1y is not None and pct1y >= 70:
            return '退潮期'
        if ret20 is not None and ret20 > 10 and (fl.get('net5') or 0) > 0:
            return '主升期'
        return '半路'

    # ── 第0步 做多窗口 ──
    lw = data.get('longWindow') or {}
    w = 'open' if lw.get('window') == 'open' else 'closed'
    trial_only = lw.get('standardOpenBasis') == 'left_trial'
    lamp0 = '🟡' if trial_only else '🟢' if w == 'open' else '🔴'
    extreme_open = lw.get('windowType') == 'extreme_rebound'
    concl0 = ((lw.get('indexWindows') or {}).get('summary')
              or ('开窗：RSI6极端修复临时窗' if extreme_open else '全部暂不开窗'))
    if extreme_open:
        concl0 += '；另有RSI6极端修复临时窗（独立信号）'
    # 高股息逐指数榜和超跌估值只读现有证据，均不反向修改0步窗口。
    value_directions_summary = _oversold_value_directions_summary(data)
    if value_directions_summary:
        concl0 += '；' + value_directions_summary
    dividend_summary = _index_dividend_summary(data)
    if dividend_summary:
        concl0 += '；' + dividend_summary
    guide0 = ('本步回答：今天能不能做多？' + concl0 +
              ('。下级全部标灰"窗口未开"，无需往下翻' if w == 'closed'
               else '。继续第1步定风格，仅低仓位左侧试仓，不等同四层共振全窗' if trial_only
               else '。可以继续看第1步，但只观察不动手' if w == 'half'
               else '。继续第1步定风格，RSI6临时窗不解释为趋势反转或买点' if extreme_open
               else '。继续第1步定风格'))

    # ── 第1步 宽基定风格（四态标签 + ETF 买点）──
    idx_cache = _load_json_cache(BROAD_IDX_CACHE_PATH, {})
    bt_map = {i['indexCode']: i for i in (data.get('broadTrend') or {}).get('items') or []}
    bv_map = {i['indexCode']: i for i in (data.get('broadVcp') or {}).get('items') or []}
    step1_rows = []
    focus = []
    for ic, iname, ec, ename in BROAD_ETF_MAP:
        if ic in ('000001.SH', '399001.SZ'):
            continue  # 上证/深证综指仅展示于趋势层，不进风格判定（用户口径：50/300/500/1000/A500/创业板/科创50）
        rows = idx_cache.get(ic) or []
        closes = [r[1] for r in rows]
        label4, pct1y, ma_align = '无数据', None, ''
        if len(closes) >= 200:
            close = closes[-1]
            pct1y = _pct_rank100(closes[-250:], close)
            ma50 = sum(closes[-50:]) / 50
            ma150 = sum(closes[-150:]) / 150
            ma200 = sum(closes[-200:]) / 200
            bull = ma50 > ma150 > ma200
            bt = bt_map.get(ic) or {}
            low_vol = (bt.get('hvPct1y') is not None and bt['hvPct1y'] <= 20)
            if pct1y is not None and pct1y <= 30:
                label4 = '阶段底部'
            elif bull:
                label4 = '多头排列'
            elif low_vol:
                label4 = '窄幅波动'
            elif pct1y is not None and pct1y >= 80:
                label4 = '高位'
            else:
                label4 = '半路'
            ma_align = f"50/150/200={'多头' if bull else '非多头'}"
        bv = bv_map.get(ic) or {}
        row = {'indexCode': ic, 'indexName': iname, 'etfCode': ec, 'etfName': ename,
               'etfClose': bv.get('etfClose'), 'label4': label4, 'pct1y': pct1y,
               'maAlign': ma_align, 'state': bv.get('state') or '无数据',
               'pivot': bv.get('pivot'), 'distPct': bv.get('distPct'),
               'invalidation': bv.get('invalidation'),
               'volConfirm': bv.get('volConfirm')}
        step1_rows.append(row)
        if row['state'] in ('临近枢轴', '突破确认', '突破待确认'):
            focus.append(f"{iname}（{row['state']}，盯 {ec.split('.')[0]} 突破 {row['pivot']}）")
        elif row['state'] in ('构筑基底', '低波蓄势') and row['distPct'] is not None and row['distPct'] <= 8:
            focus.append(f"{iname}（{row['state']}，距枢轴{row['distPct']}%）")
        elif label4 == '阶段底部':
            focus.append(f"{iname}（一年分位{pct1y}%，阶段底部）")
    lamp1 = ('🟢' if any(r['state'] in ('临近枢轴', '突破确认') for r in step1_rows)
             else '🔴' if step1_rows and all(r['label4'] == '高位' for r in step1_rows) else '🟡')
    concl1 = ('当前可关注：' + '；'.join(focus[:3])) if focus else '七只宽基均无可关注形态，空仓等待'
    guide1 = '本步回答：买哪类宽基/什么风格？' + concl1 + '。选好风格后进第2步圈板块'

    # ── 第2步 圈板块（生命周期分级 + 板块形态双达标）──
    # 入选 = 资金持续流入（积聚期∪启动期，现有口径）且 板块自身形态达标
    #       （VCP收缩/底部/指数放宽杯柄任一命中 + 10/60≤0.85）。两条都要。
    all_sectors = sorted(set(list(flows.keys()) + list(bw_map.keys()) + list(scan_map.keys())))
    lc_map = {n: _lifecycle(n) for n in all_sectors}
    sp_map = {}
    for n in all_sectors:
        sp = _sector_pattern(hist, n)
        if sp:
            sp_map[n] = sp
    # ── 聪明钱超额并入第2步（2026-09-27 用户批准）：L1 判定 → L2 解析（代理注明）──
    sm_l1 = {s['sector']: s for s in (data.get('sectorSmartMoney') or {}).get('sectors') or []}
    smart_l2 = {}
    for _l2, _l1 in SECTOR_TO_L1.items():
        _s = sm_l1.get(_l1)
        if _s and _s.get('verdict') not in (None, '无样本', '数据积累中'):
            smart_l2[_l2] = {'verdict': _s['verdict'], 'exytdMed': _s.get('exytdMed'), 'l1': _l1}
    # ── 轮动过热因子并入第2步（2026-09-29 用户正式指令）：🔥过热一票降权（排序沉底+警示，不否决）──
    rot_map = {s['sector']: s for s in (data.get('sectorRotation') or {}).get('stats') or []}
    # ECI 子板块拆解作为加分项，不改入选硬门；复用既有计算结果，零新增取数。
    eci_by_parent = {x['parent']: x for x in (data.get('eciSubsectors') or {}).get('items') or []}
    step2_rows = []
    dropped2 = []   # 积聚/启动但形态未达标（如实展示哪条卡掉）
    for n in all_sectors:
        lc = lc_map[n]
        if lc not in ('积聚期', '启动期'):
            continue
        bw_for_type = bw_map.get(n) or {}
        sector_type = sector_types.get(n) or bw_for_type.get('sectorType') or '行业'
        sp = sp_map.get(n)
        if not (sp and sp['qualified']):
            why = ('历史不足80日' if sp is None
                   else '板块形态未命中（VCP/底部/杯柄均无）' if not sp['patterns']
                   else f"量能萎缩未达极致（10/60={sp['volRatio']}>0.85）")
            dropped2.append({'sector': n, 'sectorType': sector_type,
                             'lifecycle': lc, 'why': why,
                             'pattern': (sp or {}).get('pattern'),
                             'volRatio': (sp or {}).get('volRatio')})
            continue
        bw, sc = bw_map.get(n), scan_map.get(n)
        leaders = []
        if bw and bw.get('leaders'):
            leaders = [{'name': l['name'], 'code': l.get('code'), 'pctChg': l.get('pctChg'),
                        'mine': bool(l.get('code') and l['code'] in mine_codes)} for l in bw['leaders'][:2]]
        elif sc and sc.get('stocks'):
            leaders = [{'name': s['name'], 'code': s.get('code'), 'pctChg': s.get('pctChg'),
                        'mine': bool(s.get('code') and s['code'] in mine_codes)}
                       for s in sorted(sc['stocks'], key=lambda x: -(x.get('netInflow') or 0))[:2]]
        reason = ''
        if bw:
            reason = (f"{sector_type}底部积聚：30日流入{bw.get('inflow30d')}亿/60日{bw.get('inflow60d')}亿，"
                      f"价格低位（分位{round((bw.get('pricePosition') or 0) * 100)}%）")
        elif sc:
            reason = f"{sc.get('status')}：连续净流入{sc.get('consecutiveDays')}天，近5日{sc.get('netInflow5d')}亿"
        eci_parent = SECTOR_TO_L1.get(n, n) if sector_type == '行业' else n
        eci_bonus = eci_by_parent.get(eci_parent) if sector_type == '行业' else None
        eci_aligned = _eci_aligned(n)
        scan_evidence = _scan_evidence(n)
        flow_priority = round(((sc or {}).get('score') or 0) / 20.0
                              + (4 if bw and bw.get('both') else 2 if bw else 0)
                              + (eci_aligned.get('adjustment') or 0), 1)
        step2_rows.append({'sector': n, 'sectorType': sector_type,
                           'lifecycle': lc, 'reason': reason, 'leaders': leaders,
                           'dual': bool(bw and bw.get('both')),
                           'pattern': sp['pattern'], 'volRatio': sp['volRatio'],
                           'patternEvidence': sp['evidence'],
                           'rotation': ({'phase': rot_map[n]['phase'], 'hits10': rot_map[n]['hits10'],
                                         'streak': rot_map[n]['streak'], 'overheat': rot_map[n]['overheat'],
                                         'label': rot_map[n]['label']} if n in rot_map else None),
                           'smart': dict(smart_l2[n], proxy=(n != smart_l2[n]['l1'])) if n in smart_l2 else None,
                           'eciBonus': ({'parent': eci_parent, 'parentEci': eci_bonus['parentEci'],
                                         'subs': eci_bonus['subs'][:3]} if eci_bonus else None),
                           'eciAligned': eci_aligned, 'scanEvidence': scan_evidence,
                           'earlyScan': False, 'flowPriorityScore': flow_priority})
    # 过热仍一票沉底；同层由扫描榜提前资金、底部双档与同池ECI共同排序，不改核心资格。
    step2_rows.sort(key=lambda r: (1 if (r.get('rotation') or {}).get('overheat') else 0,
                                   -(r.get('flowPriorityScore') or 0), r['sector']))
    flow_date = str((data.get('sectorFlows') or {}).get('trade_date') or '')
    core_sectors = {r['sector'] for r in step2_rows}
    for row in step2_rows:
        row.update({'tier': 'core', 'linkEligible': True, 'watchReasons': [], 'tradeDate': flow_date})

    # 观察层是独立补漏，不反向进入rows/sel_sectors；只使用同一flow_date的中期资金和趋势证据。
    axes = data.get('dualAxes') or {}
    axes_date = str(axes.get('trade_date') or '')
    axes_same_date = bool(flow_date and axes_date == flow_date)
    trend_map = {r.get('sector'): r for r in (axes.get('trend') or {}).get('sectors') or []
                 if r.get('sector')} if axes_same_date else {}
    short_map = {r.get('sector'): r for r in (axes.get('short') or {}).get('sectors') or []
                 if r.get('sector')} if axes_same_date else {}
    watch_map = {}

    scan_date = str((data.get('sectorScan') or {}).get('trade_date') or '')
    scan_same_date = not (flow_date and scan_date) or flow_date == scan_date

    def _watch_row(name):
        sp = sp_map.get(name)
        flow = flows.get(name) or {}
        if name not in watch_map:
            watch_map[name] = {
                'sector': name, 'sectorType': sector_types.get(name) or (bw_map.get(name) or {}).get('sectorType') or '行业',
                'lifecycle': lc_map.get(name), 'tier': 'watch', 'linkEligible': False,
                'tradeDate': flow_date, 'pattern': (sp or {}).get('pattern'),
                'volRatio': (sp or {}).get('volRatio'), 'patternEvidence': (sp or {}).get('evidence'),
                'watchReasons': [], 'leaders': [], 'earlyScan': False,
                'eciAligned': _eci_aligned(name), 'scanEvidence': _scan_evidence(name),
                'evidence': {'sectorFlows': {'tradeDate': flow_date, 'net20': flow.get('net20'),
                                             'net10': flow.get('net10')}},
            }
        return watch_map[name]

    for dropped in dropped2:
        row = _watch_row(dropped['sector'])
        row['watchReasons'].append(f"原严格门掉落：{dropped['why']}")
    # 扫描榜的“吸筹中/低位关注”是第2步的提前资金信号；只入观察层，绝不产生核心共振。
    for name, scan in scan_map.items():
        if name in core_sectors or not scan_same_date or scan.get('status') not in EARLY_SCAN_STATUSES:
            continue
        row = _watch_row(name)
        row['earlyScan'] = True
        row['evidence']['sectorScan'] = {'tradeDate': scan_date, **_scan_evidence(name)}
        row['watchReasons'].append(
            f"扫描榜提前资金：{scan.get('status')}·连续净流入{scan.get('consecutiveDays')}天"
            f"·近5日{scan.get('netInflow5d')}亿；等待原严格核心门")
    for name in all_sectors:
        if name in core_sectors:
            continue
        sp, flow = sp_map.get(name), flows.get(name) or {}
        net20, net10 = flow.get('net20'), flow.get('net10')
        positive_mid = ((isinstance(net20, (int, float)) and net20 > 0)
                        or (isinstance(net10, (int, float)) and net10 > 0))
        if sp and sp.get('qualified') and positive_mid:
            row = _watch_row(name)
            row['watchReasons'].append(f'形态qualified且中期资金为正（net20={net20}/net10={net10}）')
    for name, trend in trend_map.items():
        if name in core_sectors:
            continue
        row = _watch_row(name)
        row['watchReasons'].append(f"dualAxes趋势轴去重补漏（{trend.get('source') or '趋势观察'}）")
        row['evidence']['dualAxes'] = {'tradeDate': axes_date, 'source': trend.get('source'),
                                       'fromActionable': bool(trend.get('fromActionable'))}
        row['leaders'] = [{'name': l.get('name'), 'code': l.get('code'), 'pctChg': l.get('pctChg'),
                           'mine': bool(l.get('code') and l['code'] in mine_codes)}
                          for l in (trend.get('leaders') or [])[:2]]
    observation_rows = list(watch_map.values())
    for row in observation_rows:
        name = row['sector']
        if not row['leaders']:
            bw, sc = bw_map.get(name), scan_map.get(name)
            source = (bw or {}).get('leaders') or (sc or {}).get('stocks') or []
            row['leaders'] = [{'name': l.get('name'), 'code': l.get('code'),
                               'pctChg': l.get('pctChg'),
                               'mine': bool(l.get('code') and l['code'] in mine_codes)} for l in source[:2]]
        short = short_map.get(name)
        rotation = rot_map.get(name) or {}
        if short or rotation.get('overheat'):
            row['shortRisk'] = {
                'status': (short or {}).get('status'), 'netInflow5d': (short or {}).get('netInflow5d'),
                'overheat': bool(rotation.get('overheat')),
                'note': '短线轴/轮动仅作过热与节奏风险，不单独升级核心'}
        row['reason'] = '；'.join(row['watchReasons'])
    observation_rows.sort(key=lambda r: (0 if r.get('earlyScan') else 1,
                                         -((r.get('scanEvidence') or {}).get('score') or 0)
                                         if r.get('earlyScan') else 0,
                                         -((r.get('eciAligned') or {}).get('adjustment') or 0),
                                         r['sector']))
    collapsed = {}
    for n, lc in lc_map.items():
        if lc not in ('积聚期', '启动期'):
            collapsed[lc] = collapsed.get(lc, 0) + 1
    # 生命周期全量映射（2026-09-27 工具/板块栏目联动用）：L2 全量 + 归并 L1（取成员最高优先级）
    _lc_prio = ['积聚期', '启动期', '主升期', '高潮期', '退潮期', '半路']
    lc_l1 = {}
    for _l2, _lc in lc_map.items():
        _l1 = SECTOR_TO_L1.get(_l2)
        if not _l1:
            continue
        if _l1 not in lc_l1 or _lc_prio.index(_lc) < _lc_prio.index(lc_l1[_l1]):
            lc_l1[_l1] = _lc
    early_scan_rows = [r for r in observation_rows if r.get('earlyScan')]
    lamp2 = '🟢' if step2_rows else ('🟡' if collapsed.get('主升期') or dropped2 or early_scan_rows else '🔴')
    sm_bad = [r['sector'] for r in step2_rows if (r.get('smart') or {}).get('verdict') == '❌无效']
    concl2 = (f"入选{len(step2_rows)}个：" + '、'.join(f"{r['sector']}（{r['lifecycle']}·{r['pattern']}）" for r in step2_rows)) \
        if step2_rows else (
            f"今日无入选：{len(dropped2)}个资金流入板块被形态条件卡掉（"
            + '、'.join(f"{d['sector']}·{d['why']}" for d in dropped2[:3])
            + ('…' if len(dropped2) > 3 else '') + '）' if dropped2 else '今日无入选（无积聚期/启动期板块）')
    if sm_bad:
        concl2 += '；⚠主动资金未验证：' + '、'.join(sm_bad)
    rot_hot2 = [r['sector'] for r in step2_rows if (r.get('rotation') or {}).get('overheat')]
    if rot_hot2:
        concl2 += ('；🔥轮动过热（已沉底降权，追高风险）：'
                   + '、'.join(f"{r['sector']}（10日上榜{r['rotation']['hits10']}次/连{r['rotation']['streak']}天）"
                               for r in step2_rows if (r.get('rotation') or {}).get('overheat')))
    if observation_rows:
        concl2 += f"；观察{len(observation_rows)}个（不进入核心共振）：" + '、'.join(
            r['sector'] for r in observation_rows[:8]) + ('…' if len(observation_rows) > 8 else '')
    if early_scan_rows:
        concl2 += '；扫描榜提前资金' + str(len(early_scan_rows)) + '个：' + '、'.join(
            r['sector'] for r in early_scan_rows[:5])
    guide2 = ('本步回答：主线板块是哪几个？' + concl2 + '。'
              + ('带着核心板块去第3步看个股形态（共振轨优先）' if step2_rows else '第3步共振轨为空，只能看形态观察轨')
              + '；扫描榜吸筹/低位关注只提前进入观察层，observationRows均linkEligible=false')

    # ── 第3步 个股形态：共振组 / 形态观察组；原track仅保留为观察子层 ──
    # 正常items保留原展示上限；patternCandidates仅补回被每组10只上限截断的非共振候选。
    # 经典度只改变同瑕疵/形态/资金层排序；排雷股仍在第4步单列。
    sel_sectors = {r['sector'] for r in step2_rows if r.get('linkEligible')}
    watch_sectors = {r['sector'] for r in observation_rows}
    mf_cache = _load_json_cache(MINE_MF_CACHE_PATH, {})
    mf_days = sorted(mf_cache)[-10:]

    def _smart_money_days(code):
        return sum(1 for d in mf_days if (mf_cache[d].get(code) or 0) > 0)

    vcp_block = data.get('vcpStocks') or {}
    normal_items = list(vcp_block.get('items') or [])
    normal_codes = {it['code'] for it in normal_items}
    candidate_items = list(vcp_block.get('patternCandidates') or normal_items)
    step3_rows = []
    step3_excluded = 0
    dropped_by_mine = []
    dropped_by_recent_low = list(vcp_block.get('droppedByRecent60dLow') or [])
    recent_low_drop_codes = {r.get('code') for r in dropped_by_recent_low}
    item_by_code = {}
    seen_candidates = set()
    for it in candidate_items:
        if it['code'] in seen_candidates:
            continue
        seen_candidates.add(it['code'])
        recent_low_gate = _recent_low_for_item(it)
        if recent_low_gate.get('recentNewLow'):
            if it['code'] not in recent_low_drop_codes:
                dropped_by_recent_low.append({'code': it['code'], 'name': it['name'],
                                              'source': 'funnel_final_guard', **recent_low_gate})
                recent_low_drop_codes.add(it['code'])
            step3_excluded += 1
            continue
        bp = it.get('buyPoint') or {}
        bottom_reversal_defect = bool(it.get('vcpEntryId') == 'bottom_reversal'
                                      and not it.get('dailyTrendPass'))
        # 行业＋所有真实概念成员关系共同参与联动；一股多概念不互相覆盖。
        industry_sector = it.get('sector')
        concept_sectors = stock_concepts.get(it['code'], [])
        sector_candidates = list(dict.fromkeys(
            [x for x in [industry_sector] + concept_sectors if x]))
        matched_core = [x for x in sector_candidates if x in sel_sectors]
        matched_watch = [x for x in sector_candidates if x in watch_sectors and x not in matched_core]
        reson = bool(matched_core and not bottom_reversal_defect)
        resonance_sector = matched_core[0] if reson else None
        primary_link_sector = (resonance_sector or (matched_watch[0] if matched_watch else None)
                               or industry_sector)
        sm_days = _smart_money_days(it['code'])
        decision = _funnel_pattern_decision(it, sm_days)
        classic = _classic_pattern_assessment(it) or {}
        classic.update(_rotation_admission_assessment({**it, **classic}, sector_candidates, rot_map))
        # 同池ECI与底部积聚只调整验证/排序分；track、cherry和共振资格沿用原判定。
        classic.update(assess_stock_linkage(
            industry_sector, concept_sectors, eci_aligned_map, bw_map,
            classic_score=classic.get('classicScore'),
            rotation_penalty=classic.get('rotationPenalty') or 0))
        cherry = decision['cherry']
        track = 'reson' if reson else ('cherry' if cherry else 'reserve')
        sector_fit = it.get('sectorFit')
        if reson and (not sector_fit or sector_fit == '板块中性'):
            sector_fit = '板块配合✅'
        sector_link = _funnel_sector_link(primary_link_sector, sel_sectors, watch_sectors,
                                          flows.get(primary_link_sector), flow_date, sector_fit)
        concept_core = [x for x in matched_core if x != industry_sector]
        concept_watch = [x for x in matched_watch if x != industry_sector]
        if concept_core or concept_watch:
            sector_link['sectorLinkReason'] += (
                ('；核心概念=' + '、'.join(concept_core) if concept_core else '')
                + ('；观察概念=' + '、'.join(concept_watch) if concept_watch else ''))
        # 截断池不得改变既有共振资格、数量或名单；重大排雷是全组硬排除。
        if it['code'] in mine_codes:
            dropped_by_mine.append({'code': it['code'], 'name': it['name'], 'track': track,
                                    'reason': '命中第4步重大排雷，不进入正常、模糊或形态观察组'})
            step3_excluded += 1
            continue
        if reson and it['code'] not in normal_codes:
            step3_excluded += 1
            continue
        reserve_reasons = [] if track == 'reson' else list(decision['reserveReasons'])
        display_group = 'resonance' if track == 'reson' else 'pattern_observation'
        observation_origin = 'standard' if it['code'] in normal_codes else 'cap_overflow'
        it.update({'track': track, 'displayGroup': display_group,
                   'smartMoneyPosDays': sm_days, 'reserveReasons': list(reserve_reasons),
                   'observationOrigin': observation_origin,
                   'conceptSectors': concept_sectors, 'matchedCoreSectors': matched_core,
                   'matchedWatchSectors': matched_watch, 'resonanceSector': resonance_sector,
                   'sectorFit': sector_fit, 'recent60dLowGate': recent_low_gate,
                   'patternQuality': decision['patternQuality'], 'patternLabel': decision['patternLabel'],
                   'moneyConfirmation': decision['moneyConfirmation'], **classic, **sector_link})
        item_by_code[it['code']] = it
        step3_rows.append({'code': it['code'], 'name': it['name'], 'pattern': it.get('pattern'),
                           'stage': it.get('stage'), 'sector': it.get('sector'),
                           'conceptSectors': concept_sectors, 'matchedCoreSectors': matched_core,
                           'matchedWatchSectors': matched_watch, 'resonanceSector': resonance_sector,
                           'sectorFit': sector_fit or ('板块配合✅' if reson else '板块未共振'),
                           'pivot': bp.get('pivot'), 'distPct': bp.get('distanceToPivotPct') if bp.get('distanceToPivotPct') is not None else it.get('distMain'),
                           'invalidation': bp.get('invalidation'),
                           'cupStart': bp.get('cupStart'), 'cupEnd': bp.get('cupEnd'),
                           'handleStart': bp.get('handleStart'), 'handleEnd': bp.get('handleEnd'),
                           'doubleBottom': bp.get('doubleBottom'),
                           'signalDate': bp.get('signalDate'), 'signalType': bp.get('signalType'),
                           'signalLabel': bp.get('signalLabel'), 'signalClose': bp.get('signalClose'),
                           'signalHigh': bp.get('signalHigh'), 'signalVolX': bp.get('signalVolX'),
                           'initialStop': bp.get('initialStop'), 'firstSignal': bp.get('firstSignal'),
                           'breakoutAge': bp.get('breakoutAge'), 'currentDist': bp.get('currentDist'),
                           'currentValid': bp.get('currentValid'),
                           'breakoutDate': bp.get('breakoutDate'),
                           'breakoutRemainingDays': bp.get('breakoutRemainingDays'),
                           'breakoutExitDate': bp.get('breakoutExitDate'),
                           'track': track, 'displayGroup': display_group,
                           'observationOrigin': observation_origin, 'smartMoneyPosDays': sm_days,
                           'inPool': bool(it.get('inPool')), 'reson': reson,
                           'recent60dLowGate': recent_low_gate,
                           **sector_link,
                           'patternQuality': decision['patternQuality'], 'patternLabel': decision['patternLabel'],
                           'moneyConfirmation': decision['moneyConfirmation'],
                           **classic,
                           'entryTier': it.get('entryTier') or 'qualified',
                           'defects': list(it.get('defects') or []),
                           'reserveReasons': reserve_reasons,
                           'histPct': it.get('histPct'), 'distHigh250': it.get('distHigh250'),
                           'patternEvidence': it.get('patternEvidence'),
                           'patternNote': it.get('patternNote'),
                           'patternEpisode': it.get('patternEpisode'),
                           'patternHistory': it.get('patternHistory') or [],
                           'patternHistoryCoverage': it.get('patternHistoryCoverage'),
                           'vcpEntryId': it.get('vcpEntryId'),
                           'vcpEntryLabel': it.get('vcpEntryLabel'),
                           'vcpStructure': it.get('vcpStructure'),
                           'bottomReversal': it.get('bottomReversal'),
                           'vcpDailyTrend': it.get('vcpDailyTrend'),
                           'dailyTrendPass': it.get('dailyTrendPass'),
                           'vcpGestation': it.get('vcpGestation'),
                           'gestationPass': it.get('gestationPass'),
                           'historicalHighClose': (it.get('cupHandle') or {}).get('historicalHighClose'),
                           'historicalHighDate': (it.get('cupHandle') or {}).get('historicalHighDate'),
                           'distanceToHistoricalHighPct': (it.get('cupHandle') or {}).get('distanceToHistoricalHighPct'),
                           'historyStart': (it.get('cupHandle') or {}).get('historyStart'),
                           'historyEnd': (it.get('cupHandle') or {}).get('historyEnd'),
                           'historyBars': (it.get('cupHandle') or {}).get('historyBars'),
                           'historyMayBeTruncated': (it.get('cupHandle') or {}).get('historyMayBeTruncated'),
                           'historyScope': (it.get('cupHandle') or {}).get('historyScope'),
                           'historyExclusionReason': (it.get('cupHandle') or {}).get('historyExclusionReason'),
                           'mine': False, 'star': bool(it.get('star'))})
    track_rank = {'reson': 0, 'cherry': 1, 'reserve': 2}
    step3_rows.sort(key=lambda r: _pattern_classic_sort_key(r, track_rank))
    n_reson = sum(1 for r in step3_rows if r['track'] == 'reson')
    n_cherry = sum(1 for r in step3_rows if r['track'] == 'cherry')
    n_reserve = sum(1 for r in step3_rows if r['track'] == 'reserve')
    vcp_block['resonanceItems'] = [item_by_code[r['code']] for r in step3_rows if r['track'] == 'reson']
    vcp_block['observationItems'] = [item_by_code[r['code']] for r in step3_rows if r['track'] != 'reson']
    vcp_block['droppedByMine'] = dropped_by_mine
    vcp_block['droppedByRecent60dLow'] = dropped_by_recent_low[:100]
    vcp_block['droppedByRecent60dLowCount'] = len(dropped_by_recent_low)
    vcp_block['recent60dLowRule'] = RECENT_60D_LOW_RULE
    vcp_block['displayPolicy'] = {
        'resonance': '仅原items中所属行业或任一真实概念命中第2步核心的形态股；一股多概念完整保留；资格、高亮和数量保持原口径',
        'observation': 'cherry+reserve；只补回原每组10只上限截断的非共振形态候选，排雷股与近期60日新低股硬排除',
        'normalCountsUnchanged': True,
        'mineExcludedFromAllAdmissionGroups': True,
        'recent60dLowExcludedFromAllAdmissionGroups': True,
    }
    bottom_shape_rows = []
    bottom_display_rows = []
    mine_drop_codes = {x['code'] for x in dropped_by_mine}
    for r in (data.get('vcpStocks') or {}).get('bottomShapeWatch') or []:
        # 前端详细观察直接读取bottomShapeWatch，排雷/新低必须在写回展示列表之前过滤。
        if r['code'] in mine_codes:
            if r['code'] not in mine_drop_codes:
                dropped_by_mine.append({'code': r['code'], 'name': r['name'], 'track': 'bottom_shape',
                                        'reason': '命中第4步重大排雷，不进入底部详细观察'})
                mine_drop_codes.add(r['code'])
            continue
        recent_low_gate = _recent_low_for_item(r)
        if recent_low_gate.get('recentNewLow'):
            if r['code'] not in recent_low_drop_codes:
                dropped_by_recent_low.append({'code': r['code'], 'name': r['name'],
                                              'source': 'bottom_shape_final_guard', **recent_low_gate})
                recent_low_drop_codes.add(r['code'])
            continue
        # 非正式资格和一年高位详细说明保留；只有重大排雷与近期60日新低是全展示硬门。
        bottom_display_rows.append(r)
        if not (r.get('eligible') or r.get('qualificationStatus') in ('eligible', 'pending')):
            continue
        if r.get('yearHighExcluded') or (r.get('patternEvidence') or {}).get('yearHighExcluded'):
            continue
        concept_sectors = stock_concepts.get(r['code'], [])
        linkage = assess_stock_linkage(
            r.get('sector'), concept_sectors, eci_aligned_map, bw_map,
            classic_score=r.get('classicScore'), rotation_penalty=r.get('rotationPenalty') or 0)
        # 写回详细观察卡片；不改变底部资格，也不在排雷/新低排除之前加分。
        r.update({'conceptSectors': concept_sectors, **linkage})
        bottom_shape_rows.append({
            'code': r['code'], 'name': r['name'], 'sector': r.get('sector'),
            'star': bool(r.get('star')), 'inPool': bool(r.get('inPool')),
            'bottomShape': True, 'bottomPattern': '底部整理',
            'qualificationStatus': r.get('qualificationStatus'),
            'qualificationLabel': r.get('qualificationLabel'),
            'eligible': bool(r.get('eligible')), 'formalAdmission': bool(r.get('formalAdmission')),
            'recent60dLowGate': recent_low_gate,
            'patternReasons': list(r.get('patternReasons') or []),
            'patternEvidence': r.get('patternEvidence'),
            'classicScore': r.get('classicScore'), 'classicLabel': r.get('classicLabel'),
            'classicNote': r.get('classicNote'), 'classicComponents': r.get('classicComponents'),
            'conceptSectors': concept_sectors, **linkage,
            'futureDataUsed': False})
    # 写回前端实际读取的详细观察列表；联动本身不增删股票，排雷/新低硬门优先。
    vcp_block['bottomShapeWatch'] = bottom_display_rows
    vcp_block['bottomShapeWatchCount'] = len(bottom_display_rows)
    vcp_block['droppedByMine'] = dropped_by_mine
    bottom_shape_rows.sort(key=lambda r: (-(r.get('admissionScore')
                                            if r.get('admissionScore') is not None
                                            else r.get('classicScore') or 0), r['code']))
    vcp_block['linkagePolicy'] = {
        'model': 'stock_sector_eci_bottom_v1', 'eciRange': [-6, 6],
        'industryWeight': 0.6, 'conceptWeight': 0.4,
        'bottomSingleBonus': 2, 'bottomDualBonus': 4,
        'admissionChanged': False, 'resonanceChanged': False,
        'note': '行业60%+最强概念40%；底部单档+2/双档+4，均不重复累计，只作验证与排序。'}
    # 底部观察也可能新增排除记录，写回时以最终去重名单为准。
    vcp_block['droppedByRecent60dLow'] = dropped_by_recent_low[:100]
    vcp_block['droppedByRecent60dLowCount'] = len(dropped_by_recent_low)
    bottom_eligible = sum(r['qualificationStatus'] == 'eligible' or r['eligible'] for r in bottom_shape_rows)
    bottom_pending = sum(r['qualificationStatus'] == 'pending' for r in bottom_shape_rows)
    bottom_reversal_count = sum(r.get('patternQuality') == 'bottom_reversal' for r in step3_rows)
    lamp3 = ('🟢' if any(r['distPct'] is not None and r['distPct'] <= 3 for r in step3_rows)
             else '🟡' if step3_rows or bottom_shape_rows else '🔴')
    concl3 = ((f"形态合格{len(step3_rows)}只：🔗共振{n_reson} + 形态观察{n_cherry + n_reserve}"
               f"（⭐精选{n_cherry}·储备{n_reserve}）"
               if step3_rows else '今日无形态合格入选股')
              + (f"；底部反转VCP {bottom_reversal_count}只（只入储备）" if bottom_reversal_count else '')
              + f"；底部资格合格{bottom_eligible}只/待核验{bottom_pending}只"
                '（不额外计入形态入选，资格合格≠即时买点）'
              + f"；近20日刷新60日低点剔除{len(dropped_by_recent_low)}只")
    guide3 = ('共振组只含原正常名单中所属行业或任一真实概念命中第2步核心的个股；一股多概念完整保留；观察板块与截断补回候选均不得新增reson。'
              '非共振精选：strict/low_vol_tight VCP或杯柄需6/10天；无瑕疵平台/底部需完整区间净流入>0且4/10天；无瑕疵旗形需6/10天。'
              'fixed_base仅标固定区间收缩，不升精选；底部反转VCP须三段20%/12%/9%上限内收紧、完整底部资金与估值确认，永远只入储备；日线未严格多头再标瑕疵且不得进入无瑕疵共振。'
              '板块中性/偏弱只影响sectorLink说明，不隐藏形态，也不作为重大排雷。'
              + RECENT_60D_LOW_RULE + '历史不足只标待核验，不冒充通过；固定个股和高股息独立榜不适用此形态门。'
              '重大排雷股全组硬排除。bottomShapeRows只保留底部资格合格/待核验且未命中一年高位门和近期60日新低门者，其余详细观察仍保留；资格合格不等于即时买点。'
              '同池ECI按行业60%与最强概念40%加减分，底部积聚单档+2/双档+4；均只改排序和证据展示，不放宽形态、共振、资金完整性或排雷。')

    # ── 第4步 排雷（范围=第2步核心/观察龙头∪第3步入围及被排除者∪持仓观察股）──
    scope = {l['code'] for r in step2_rows + observation_rows for l in r['leaders'] if l.get('code')} \
        | {r['code'] for r in step3_rows} | {r['code'] for r in dropped_by_mine} | set(STOCKS.keys())
    mw_items = [m for m in (data.get('mineWatch') or {}).get('items') or [] if m.get('code') in scope]
    lamp4 = '🔴' if mw_items else '🟢'
    concl4 = (f"⛔{len(mw_items)}只有雷：" + '、'.join(m['name'] for m in mw_items[:5])
              + ('…' if len(mw_items) > 5 else '')) if mw_items else '✅ 入围标的今日无雷'
    guide4 = '本步回答：入围的有没有雷？' + concl4 + ('。有雷标的一票否决，不碰' if mw_items else '。可以放心按前面步骤执行')

    # ── 当日路径总结 ──
    w_txt = ('当周动态RSI6≤20临时窗' if extreme_open
             else {'open': '窗口开', 'half': '窗口半开', 'closed': '窗口关'}[w])
    broad_txt = '、'.join(f"{r['indexName']}{r['state']}" for r in step1_rows[:3] if r['state'] != '无数据') or '无形态'
    path = (f"{w_txt} → 宽基：{broad_txt} → 板块：{len(step2_rows)}个入选 → "
            f"个股：{len(step3_rows)}只成型 → 排雷：{len(mw_items)}只")

    data['funnel'] = {
        'trade_date': flow_date,
        'path': path, 'window': w,
        'lifecycleAll': lc_map, 'lifecycleL1': lc_l1,
        'sectorPattern': sp_map,
        'smartMoney': {'byL2': smart_l2,
                       'byL1': {k: {'verdict': v['verdict'], 'exytdMed': v.get('exytdMed'),
                                    'winYtdPct': v.get('winYtdPct'), 'benchSrc': v.get('benchSrc')}
                                for k, v in sm_l1.items()}},
        'steps': [
            {'n': 0, 'key': 'window',
             'title': '当周动态RSI6≤20临时窗' if extreme_open else '做多窗口', 'lamp': lamp0,
             'conclusion': concl0, 'guide': guide0, 'reason': lw.get('reason')},
            {'n': 1, 'key': 'broad', 'title': '宽基定风格', 'lamp': lamp1,
             'conclusion': concl1, 'guide': guide1, 'rows': step1_rows},
            {'n': 2, 'key': 'sector', 'title': '圈板块', 'lamp': lamp2,
             'conclusion': concl2, 'guide': guide2, 'rows': step2_rows,
             'observationRows': observation_rows, 'allRows': step2_rows + observation_rows,
             'collapsed': collapsed, 'dropped': dropped2, 'sectorUniverse': sector_universe},
            {'n': 3, 'key': 'vcp', 'title': '个股形态', 'lamp': lamp3,
             'conclusion': concl3, 'guide': guide3, 'rows': step3_rows,
             'bottomShapeRows': bottom_shape_rows, 'excluded': step3_excluded},
            {'n': 4, 'key': 'mine', 'title': '排雷', 'lamp': lamp4,
             'conclusion': concl4, 'guide': guide4, 'rows': mw_items},
        ],
        'note': ('五步漏斗（2026-09-27 第二波修订，用户正式指令）：0窗口（水温×债券相互关系）→1宽基四态'
                 '（阶段底部=一年分位≤30%/窄幅波动=低波/多头排列=50>150>200日线/高位）→2板块生命周期'
                 '（积聚=bottomWatch命中，启动=scan启动确认，主升=20日涨>10%且流入，高潮=高潮风险，'
                 '退潮=流出+一年分位≥70%）；第2步目录与板块大栏目对齐=sectorFlows行业∪conceptSectors十五概念，概念使用真实THS成分独立资金历史，一股可命中多个概念；第2步入选=积聚∪启动 且 板块自身形态达标'
                 '（VCP收缩/底部/指数放宽杯柄任一+10日/60日均额≤0.85，收盘口径近似，两条都要；'
                 '被卡掉的积聚/启动板块在 dropped 字段如实列出；rows仅原严格核心，observationRows独立收 dropped、形态合格且net20/net10有正证据、同日期dualAxes趋势补漏，均linkEligible=false，短线只作风险。'
                 '→3个股形态分共振组与形态观察组：🔗共振=原items中第2步核心板块；fixed_base标固定区间收缩且不升精选，strict/low_vol_tight VCP或杯柄仍需近10缓存日主力净流入≥6天；'
                 '无瑕疵平台/底部另须完整区间净流入>0且≥4天，无瑕疵旗形≥6天；track/reserveReasons/defects分别记录子层、观察原因与具体瑕疵。'
                 '板块中性/偏弱只影响sectorLink说明，不隐藏形态；重大排雷股从正常、模糊和观察展示统一排除；近20个交易日（约一个月）任一日盘中最低价严格跌破此前60个交易日最低点者，由扫描端和漏斗日K复核双重排除，覆盖共振、精选、储备、底部反转及底部结构观察，等于前低不算，历史不足标待核验；固定个股与高股息独立榜不适用；bottomShapeRows仅底部资格合格/待核验且未命中一年高位门和近期60日新低门，资格合格不等于即时买点。'
                 '高股息防御按六宽基自身新鲜当周动态Wilder RSI6严格<20逐指数开门；先要求近5个完整会计年度连续已实施现金分红，同年多次合并，预案/历史缺失/断档/短期突击分红均剔除，再取本指数成分正TTM股息率原始值降序前10；20整不触发，不做全市场混排或行业概念分组，也不叠加形态、位置、估值分位、缩量、均线、市值或资金流门。'
                 '→4排雷（范围=第2步核心/观察龙头∪第3步入围及排雷排除股∪持仓观察股，复用mineWatch缓存）。'
                 '状态灯🟢可看/🟡谨慎/🔴停；窗口🔴时下级全部降级为观察但绝不隐藏。'),
    }
    print(f"  funnel: {path}")
    print(f"  funnel 生命周期分布: "
          f"{ {lc: sum(1 for v in lc_map.values() if v == lc) for lc in ['积聚期','启动期','主升期','高潮期','退潮期','半路'] if lc in lc_map.values()} }")
    print(f"  funnel 板块形态: 达标{sum(1 for s in sp_map.values() if s['qualified'])}个/"
          f"{len(sp_map)}个有数据；第2步入选{len(step2_rows)}，形态卡掉{len(dropped2)}"
          f"（{[d['sector'] for d in dropped2]}）；第3步 共振{n_reson}/精选{n_cherry}/储备{n_reserve}/剔除{step3_excluded}")


def build_dual_axes(pro, trade_date, data, today_map):
    """总览并联双轴（2026-08-29 用户拍板：趋势轴∥短线轴，替代原串联第1/2步）。

    - 趋势轴（周线/日线级，中线布局，下游接 VCP 形态确认）：板块 = ① actionableSectors
      能投名单（subSector 二级口径优先）∪ ② bottomWatch 入围积聚 ∪ ③ sectorScan ⭐核心层
      "吸筹中"板块（source=吸筹观察，排最后；双头/高潮/高位天然排除）；同时在能投与积聚中
      出现的标注"能投名单·X档"。龙头统一走 _pick_sector_leaders（bottomWatch 已算好的
      直接复用，两处一致）。
    - 短线轴（60分钟/日线级）：题材活跃概念（东财 dc_index 当日口径）+ 短线强势板块
      （sectorScan「启动确认」信号：连续净流入≥2天+当日涨幅≥1.5%，仅低位/半路层——
      高潮风险/双头风险/高位流入一律排除，短线不追双头）。龙头=近5日主力净流入口径
      （全市场缓存，0 额外行情调用）。
    60分钟线实测：stk_mins 有权限但限频 1 次/分钟，全扫描需 10+ 分钟且挤占每晚预算，
    成本不可控未启用，短线口径用日线近似（note 注明）。
    每晚新增调用：dc_index 1 + dc_member ≤3 + moneyflow 1（缓存）+ 能投独有板块日线 ≤5×2。
    """
    d = f"{trade_date[:4]}-{trade_date[4:6]}-{trade_date[6:]}"
    flat = {s['code']: s for lst in today_map.values() for s in lst}
    mf_cache = _ensure_mf_cache(pro, trade_date)
    bw_items = (data.get('bottomWatch') or {}).get('items', [])
    bw_by_sector = {b['sector']: b for b in bw_items}

    def _norm_leaders(leaders):
        return [{'name': l['name'], 'code': l['code'], 'pctChg': l.get('pctChg', 0),
                 **({'strength': l['strength']} if l.get('strength') else {})}
                for l in (leaders or [])[:3]]

    # ── 趋势轴：能投名单板块（排最前）──
    trend_sectors = []
    seen = set()
    for it in (data.get('actionableSectors') or {}).get('items', []):
        sub = it.get('subSector') or it.get('sector')
        if sub in seen:
            continue
        bw = bw_by_sector.get(sub)
        if bw and bw.get('leaders'):
            leaders = _norm_leaders(bw['leaders'])
            via = bw.get('leaderVia', 'trend')
            tier = '双档共振' if bw.get('both') else ('60日档' if bw.get('hit60') else '30日档')
            src = f'能投名单·{tier}'
        else:
            leaders, via = _pick_sector_leaders(pro, trade_date, sub, today_map)
            src = '能投名单'
        if leaders:
            trend_sectors.append({'sector': sub, 'source': src, 'fromActionable': True,
                                  'leaderVia': via, 'leaders': leaders})
            seen.add(sub)
    # bottomWatch 其余入围板块（能投名单之外的积聚命中）
    for b in bw_items:
        if b['sector'] in seen:
            continue
        if b.get('leaders'):
            leaders, via = _norm_leaders(b['leaders']), b.get('leaderVia', 'trend')
        else:
            leaders, via = _pick_sector_leaders(pro, trade_date, b['sector'], today_map)
        if leaders:
            trend_sectors.append({'sector': b['sector'],
                                  'source': '双档共振' if b.get('both') else ('60日档' if b.get('hit60') else '30日档'),
                                  'fromActionable': False, 'leaderVia': via, 'leaders': leaders})
            seen.add(b['sector'])
    # sectorScan ⭐核心层"吸筹中"板块（2026-08-29 断层修复：吸筹层不再是孤儿；
    # 双头/高潮/高位风险天然排除——只收 status=吸筹中 且 tier=core）
    for it in (data.get('sectorScan') or {}).get('items', []):
        if it.get('status') != '吸筹中' or it.get('tier') != 'core':
            continue
        if it['sector'] in seen:
            continue
        leaders, via = _pick_sector_leaders(pro, trade_date, it['sector'], today_map)
        if leaders:
            trend_sectors.append({'sector': it['sector'], 'source': '吸筹观察',
                                  'fromActionable': False, 'leaderVia': via, 'leaders': leaders})
            seen.add(it['sector'])
    trend_sectors = trend_sectors[:8]

    # ── 短线轴 A：短线强势板块（启动确认信号，排除高潮/双头/高位）──
    trend_names = {s['sector'] for s in trend_sectors}
    short_sectors = []
    for it in (data.get('sectorScan') or {}).get('items', []):
        if it.get('status') != '启动确认':
            continue  # 高潮风险/双头风险/高位流入·谨慎/吸筹中 一律不进短线轴
        leaders = _short_leaders(it['sector'], today_map, mf_cache)
        if not leaders:
            continue
        short_sectors.append({'sector': it['sector'], 'status': it['status'],
                              'pct5d': it.get('pct5d'), 'netInflow5d': it.get('netInflow5d'),
                              'consecDays': it.get('consecutiveDays'),
                              'trendOverlap': it['sector'] in trend_names,
                              'leaders': leaders})
    short_sectors = short_sectors[:4]

    # ── 短线轴 B：题材活跃概念（东财概念指数当日口径，与能投名单独立）──
    concepts = []
    try:
        time.sleep(API_DELAY)
        dc = pro.dc_index(trade_date=trade_date)
        if dc is not None and len(dc):
            df = dc[~dc['name'].str.contains('|'.join(_CONCEPT_EXCLUDE))].copy()
            df = df[(df['total_mv'] >= 3_000_000) & (df['up_num'] >= 5)]  # total_mv 单位万元
            df = df.sort_values('pct_change', ascending=False).head(3)
            for _, r in df.iterrows():
                leaders = []
                try:
                    time.sleep(API_DELAY)
                    mb = pro.dc_member(ts_code=r['ts_code'], trade_date=trade_date)
                    for _, m in mb.iterrows():
                        s = flat.get(m['con_code'])
                        if s:
                            leaders.append({'name': s['name'], 'code': m['con_code'], 'pctChg': s['pct']})
                    leaders.sort(key=lambda x: -x['pctChg'])
                except Exception as e:
                    print(f"  Warning: dc_member failed for {r['name']}: {e}")
                if not leaders:
                    leaders = [{'name': r['leading'], 'code': str(r.get('leading_code', '')),
                                'pctChg': round(float(r['leading_pct']), 2)}]
                concepts.append({'name': r['name'],
                                 'pctChange': round(float(r['pct_change']), 2),
                                 'totalMvY': round(float(r['total_mv']) / 1e4, 0),
                                 'upNum': int(r['up_num']),
                                 'leaders': leaders[:3]})
    except Exception as e:
        print(f"  Warning: dual axes concepts failed: {e}")

    data['dualAxes'] = {
        'trade_date': d,
        'trend': {'sectors': trend_sectors,
                  'broadEtfs': (data.get('broadTrend') or {}).get('items', []),
                  'note': ('趋势机会：周线/日线级别，服务中线布局，配合第3步形态确认等买点；'
                           '板块=能投名单∪底部积聚命中∪吸筹⭐观察（扫描榜核心层吸筹中，'
                           '双头/高潮/高位已排除），龙头=率先脱离底部（站上20日线·逼近/站上60日线·'
                           '距60日高点<15%），无率先龙头时用今日主力净流入居前（与底部监测卡同口径）')},
        'short': {'sectors': short_sectors, 'concepts': concepts,
                  'note': ('短线机会：60分钟/日线级别，实际口径为日线近似（60分钟线限频1次/分钟未启用）；'
                           '短线强势板块=启动确认信号（连续净流入≥2天+当日涨幅≥1.5%，低位/半路层，'
                           '已排除高潮/双头/高位）；题材活跃概念=东财概念指数当日口径'
                           '（涨幅+总市值≥300亿+上涨家数≥5，剔除打板/新高类），需自行甄别；'
                           '龙头=近5日主力净流入口径')},
    }
    data.pop('leaderStep', None)
    print(f"  dualAxes: 趋势轴板块 {len(trend_sectors)} 个, "
          f"短线轴强势板块 {len(short_sectors)} 个"
          + (f"（{'、'.join(s['sector'] for s in short_sectors)}）" if short_sectors else '')
          + f", 概念 {len(concepts)} 个"
          + (f"（{'、'.join(c['name'] for c in concepts)}）" if concepts else ''))


def _cninfo_anns_for(tc, trade_date, days=7, session=None):
    """单只个股巨潮公告（排雷消息面用，非自选股兜底）。"""
    import requests
    s = session or requests.Session()
    s.headers.update({'User-Agent': UA_BROWSER,
                      'Referer': 'http://www.cninfo.com.cn/new/commonUrl?url=disclosure/list/notice',
                      'X-Requested-With': 'XMLHttpRequest'})
    code = tc.split('.')[0]
    column = 'sse' if tc.endswith('.SH') else 'szse'
    start = (datetime.strptime(trade_date, '%Y%m%d') - timedelta(days=days)).strftime('%Y-%m-%d')
    end = f"{trade_date[:4]}-{trade_date[4:6]}-{trade_date[6:]}"
    time.sleep(API_DELAY)
    r = s.post('http://www.cninfo.com.cn/new/information/topSearch/query',
               data={'keyWord': code, 'maxNum': 10}, timeout=15)
    org_id = ''
    for it in r.json():
        if it.get('code') == code:
            org_id = it.get('orgId', '')
            break
    time.sleep(API_DELAY)
    r2 = s.post('http://www.cninfo.com.cn/new/hisAnnouncement/query', data={
        'pageNum': 1, 'pageSize': 10, 'column': column, 'tabName': 'fulltext',
        'plate': '', 'stock': f"{code},{org_id}" if org_id else code, 'searchkey': '',
        'secid': '', 'category': '', 'trade': '', 'seDate': f'{start}~{end}',
        'sortName': '', 'sortType': '', 'isHLtitle': 'true'}, timeout=15)
    out = []
    for a in (r2.json().get('announcements') or []):
        title = str(a.get('announcementTitle', '')).replace('<em>', '').replace('</em>', '').strip()
        ts_ms = a.get('announcementTime', 0)
        d = (datetime.utcfromtimestamp(ts_ms / 1000) + timedelta(hours=8)).strftime('%Y-%m-%d') if ts_ms else ''
        if title and d:
            out.append({'title': title, 'date': d})
    return out


def build_mine_watch(pro, trade_date, data):
    """第4步·排雷：入围标的重大缺陷扫描（总览红色卡，无雷也要明示）。

    范围：能投/入围板块龙头 + 概念龙头 + 形态精扫名单 + 自选持仓观察（去重）。
    三类雷（命中才上榜，不凑数）：
    - 资金面：融资红灯（marginWatch 既有口径直接引用）；近 5 日主力净流出 ≥3 亿
      （moneyflow 每日 1 次全市场调用，缓存 10 天增量累加）；
    - 消息面：近 7 天公告命中 处罚/立案/问询/诉讼/减持/退市 等关键词
      （自选股复用 holdingsNews，0 调用；非自选 ≤5 只走巨潮，≤10 次）；
    - 基本面：最新中报归母净利同比 ≤-30% 或亏损；商誉/归母净资产 >40%
      （fina_indicator + balancesheet，周更缓存，每晚 0 增量）。
    """
    # ── 扫描名单（去重）──
    uni = {}
    for tc, info in STOCKS.items():
        uni[tc] = {'name': info['name'], 'src': '自选'}
    vcp_for_mine = (data.get('vcpStocks') or {})
    for it in vcp_for_mine.get('patternCandidates') or vcp_for_mine.get('items', []):
        uni.setdefault(it['code'], {'name': it['name'], 'src': 'VCP'})
    for it in (data.get('dividendWatch') or {}).get('items', []):
        uni.setdefault(it['code'], {'name': it['name'], 'src': '高股息防御'})
    for it in (data.get('bottomWatch') or {}).get('items', []):
        for l in (it.get('leaders') or []):
            if l.get('code'):
                uni.setdefault(l['code'], {'name': l['name'], 'src': '板块龙头'})
    axes = data.get('dualAxes') or {}
    for sec in (axes.get('trend') or {}).get('sectors', []):
        for l in sec.get('leaders', []):
            if l.get('code'):
                uni.setdefault(l['code'], {'name': l['name'], 'src': '趋势轴龙头'})
    for grp in ('sectors', 'concepts'):
        for sec in (axes.get('short') or {}).get(grp, []):
            for l in sec.get('leaders', []):
                if l.get('code'):
                    uni.setdefault(l['code'], {'name': l['name'], 'src': '短线轴龙头'})

    mines = {}  # code -> {'types': set, 'details': []}
    def _hit(code, typ, detail, date=''):
        m = mines.setdefault(code, {'types': set(), 'details': []})
        m['types'].add(typ)
        m['details'].append({'type': typ, 'detail': detail, 'date': date})

    # ── ① 资金面：融资红灯（marginWatch 既有口径）+ 主力5日净流出≥3亿（全市场缓存）──
    mw_map = {m.get('code'): m for m in (data.get('marginWatch') or {}).get('items', [])}
    mf_cache = _ensure_mf_cache(pro, trade_date)
    for code, meta in uni.items():
        m = mw_map.get(code)
        if m and (m.get('level') == 'alert' or m.get('triggered')):
            _hit(code, '资金', f"融资红灯：3日融资余额增量占流通市值{m.get('incPct', '?')}%", m.get('trade_date', ''))
        nets = [mf_cache[d][code] for d in sorted(mf_cache)[-5:] if code in mf_cache[d]]
        if len(nets) >= 3:
            net5 = sum(nets)
            if net5 <= -3:
                _hit(code, '资金', f"近5日主力净流出{abs(net5):.1f}亿", trade_date)

    # ── ② 消息面：公告关键词（自选复用 holdingsNews；非自选 ≤5 只巨潮兜底）──
    hn = {}
    for e in (data.get('holdingsNews') or []):
        hn[e.get('code') or ''] = e.get('items') or []
    extra = [c for c in uni if c not in hn][:5]
    extra_anns = {}
    if extra:
        try:
            import requests
            sess = requests.Session()
            for tc in extra:
                try:
                    extra_anns[tc] = _cninfo_anns_for(tc, trade_date, 7, sess)
                except Exception as e:
                    print(f"  Warning: mineWatch cninfo failed for {tc}: {e}")
        except ImportError:
            print("  Warning: requests not installed; mineWatch 消息面仅覆盖自选股")
    cutoff = (datetime.strptime(trade_date, '%Y%m%d') - timedelta(days=7)).strftime('%Y-%m-%d')
    for code in uni:
        anns = list(hn.get(code) or []) + list(extra_anns.get(code) or [])
        for a in anns:
            title = a.get('title', '')
            if a.get('date', '') >= cutoff and any(k in title for k in MINE_KEYWORDS):
                _hit(code, '消息', f"公告：{title[:38]}", a.get('date', ''))
                break  # 每只股票消息面最多列一条最重

    # ── ③ 基本面：中报净利/商誉（周更缓存）──
    fina_cache = _load_json_cache(MINE_FINA_CACHE_PATH, {})
    today_str = datetime.now().strftime('%Y-%m-%d')
    need = [c for c in uni
            if fina_cache.get(c, {}).get('period') != MINE_FINA_PERIOD
            or (datetime.now() - datetime.strptime(fina_cache[c].get('at', '2000-01-01'), '%Y-%m-%d')).days > 7]
    for tc in need[:40]:  # 周更刷新，单次运行硬上限
        rec = {'period': MINE_FINA_PERIOD, 'at': today_str}
        try:
            time.sleep(API_DELAY)
            fi = pro.fina_indicator(ts_code=tc, period=MINE_FINA_PERIOD,
                                    fields='ts_code,end_date,netprofit_yoy')
            if fi is not None and len(fi):
                v = fi.iloc[0]['netprofit_yoy']
                rec['yoy'] = round(float(v), 1) if pd.notna(v) else None
            time.sleep(API_DELAY)
            inc = pro.income(ts_code=tc, period=MINE_FINA_PERIOD,
                             fields='ts_code,end_date,n_income_attr_p')
            if inc is not None and len(inc):
                ni = inc.iloc[0]['n_income_attr_p']
                rec['nIncome'] = round(float(ni) / 1e8, 2) if pd.notna(ni) else None
            time.sleep(API_DELAY)
            bs = pro.balancesheet(ts_code=tc, period=MINE_FINA_PERIOD,
                                  fields='ts_code,goodwill,total_hldr_eqy_exc_min_int')
            if bs is not None and len(bs):
                gw, eq = bs.iloc[0]['goodwill'], bs.iloc[0]['total_hldr_eqy_exc_min_int']
                if pd.notna(gw) and pd.notna(eq) and float(eq) > 0:
                    rec['gwRatio'] = round(float(gw) / float(eq) * 100, 1)
        except Exception as e:
            print(f"  Warning: mineWatch fina failed for {tc}: {e}")
        fina_cache[tc] = rec
    if need:
        _save_json_cache(MINE_FINA_CACHE_PATH, fina_cache)
    for code in uni:
        r = fina_cache.get(code) or {}
        if r.get('period') != MINE_FINA_PERIOD:
            continue
        if r.get('nIncome') is not None and r['nIncome'] < 0:
            _hit(code, '基本面', f"中报亏损（归母净利{r['nIncome']}亿）", MINE_FINA_PERIOD)
        elif r.get('yoy') is not None and r['yoy'] <= -30:
            _hit(code, '基本面', f"中报归母净利同比{r['yoy']}%", MINE_FINA_PERIOD)
        if r.get('gwRatio') is not None and r['gwRatio'] > 40:
            _hit(code, '基本面', f"商誉/归母净资产{r['gwRatio']}%", MINE_FINA_PERIOD)

    items = []
    for code, m in mines.items():
        items.append({'code': code, 'name': uni[code]['name'], 'src': uni[code]['src'],
                      'types': sorted(m['types']), 'details': m['details']})
    items.sort(key=lambda x: (-len(x['types']), x['code']))
    data['mineWatch'] = {
        'trade_date': f"{trade_date[:4]}-{trade_date[4:6]}-{trade_date[6:]}",
        'checked': len(uni),
        # 任务104：新方向龙头据此区分“已覆盖未命中”与“未覆盖”，不把未扫描写成无风险。
        'checkedCodes': sorted(uni),
        'items': items,
        'thresholds': ('资金=融资红灯(marginWatch既有口径)或近5日主力净流出≥3亿；'
                       '消息=近7天公告命中处罚/立案/问询/诉讼/减持/退市等关键词；'
                       '基本面=中报归母净利同比≤-30%或亏损、商誉/净资产>40%（周更缓存）'),
    }
    # 联动双轴：有雷的板块/概念龙头在 dualAxes 里就地打 ⛔ 标记
    mined = {m['code']: m['types'] for m in items}
    axes = data.get('dualAxes')
    if axes and mined:
        groups = list((axes.get('trend') or {}).get('sectors', [])) \
            + list((axes.get('short') or {}).get('sectors', [])) \
            + list((axes.get('short') or {}).get('concepts', []))
        for grp in groups:
            for l in grp.get('leaders', []):
                if l.get('code') in mined:
                    l['mine'] = mined[l['code']]
    print(f"  mineWatch: 扫描 {len(uni)} 只, 上榜 {len(items)} 只"
          + (f"（{'、'.join(i['name'] for i in items[:6])}）" if items else '，今日无雷'))


def fetch_sector_watch(pro, trade_date, data):
    """行业＋大概念双轨积聚；概念故障不拖断既有行业链路。

    数据源为Tushare真实THS成分、moneyflow与daily；概念首跑回补90日，之后每日增量。
    成功返回 (hist, ind_map, name_map, today_map) 供ECI、双轴和个股精扫复用。
    """
    try:
        from bottom_concepts import (ensure_bottom_concept_members,
                                     build_concept_bottom_watch, merge_bottom_watch)
        concept_members = None
        concept_error = None
        try:
            concept_members = ensure_bottom_concept_members(pro, trade_date)
        except Exception as e:
            concept_error = str(e)[:160]
            print(f"  Warning: bottom concept members failed (industry continues): {concept_error}")
        hist, ind_map, name_map = update_sector_history(pro, trade_date, concept_members)
        if len(hist['days']) < 3:
            raise ValueError('sector history empty')
        today_map = _today_industry_stocks(pro, trade_date, ind_map, name_map, concept_members)
        big_concept_names = [str(x.get('name')) for x in data.get('conceptSectors') or [] if x.get('name')]
        scan = build_sector_scan(hist, trade_date, today_map, big_concept_names)
        data['sectorScan'] = scan
        n_stocks = sum(len(i.get('stocks', [])) for i in scan['items'])
        print(f"  sectorScan: {len(scan['items'])} signal sectors ({n_stocks} stocks attached)")
        print(f"  summary: {scan['summary']}")
        industry_bottom = build_bottom_watch(hist, pro, trade_date, today_map)
        concept_bottom = build_concept_bottom_watch(
            hist, pro, trade_date, today_map, _pick_sector_leaders,
            tiers=BOTTOM_TIERS, min_days=BOTTOM_MIN_DAYS,
            tier_min_rows=BOTTOM_TIER_MIN_ROWS, pos_ratio=BOTTOM_POS_RATIO,
            price_pos_max=BOTTOM_PRICE_POS, scale_pct=BOTTOM_SCALE_PCT,
            leader_groups=BOTTOM_LEADER_SECTORS)
        if concept_error and not concept_bottom.get('days'):
            concept_bottom['note'] = f'大概念成分本次更新失败：{concept_error}；行业结果不受影响'
        bottom = merge_bottom_watch(industry_bottom, concept_bottom,
                                    len(concept_members or {}))
        update_bottom_freshness(bottom, hist)
        data['bottomWatch'] = bottom
        if bottom.get('note') and not bottom['items']:
            print(f"  bottomWatch: {bottom['note']}")
        else:
            c = bottom.get('counts', {})
            by_type = bottom.get('countsByType') or {}
            industry_count = sum((by_type.get('行业') or {}).values())
            concept_count = sum((by_type.get('概念') or {}).values())
            print(f"  bottomWatch: {len(bottom['items'])} triggered groups "
                  f"(行业{industry_count}/概念{concept_count}) "
                  f"🔥双档{c.get('both', 0)} / 30日档{c.get('d30', 0)} / 60日档{c.get('d60', 0)}")
            if bottom.get('note'):
                print(f"  note: {bottom['note']}")
            if bottom.get('summary'):
                print(f"  {bottom['summary']}")
        return hist, ind_map, name_map, today_map
    except Exception as e:
        print(f"  Warning: fetch_sector_watch failed: {e}")
        return None


# ── ECI 六维分每日自动真算 + 强势一级行业子板块精选 ──
# Tushare 二级行业 → 申万一级行业映射（覆盖 sector_history 中全部 110 个二级行业，
# 商贸零售类因 ECI 31 行业无此一级，归入 None 并打印警告，不参与一级聚合）
SECTOR_TO_L1 = {
    # 医药生物
    '化学制药': '医药生物', '生物制药': '医药生物', '中成药': '医药生物',
    '医疗保健': '医药生物', '医药商业': '医药生物',
    # 电子 / 计算机 / 通信
    '半导体': '电子', '元器件': '电子',
    '软件服务': '计算机', 'IT设备': '计算机',
    '通信设备': '通信', '电信运营': '通信',
    # 电力设备
    '电气设备': '电力设备', '电器仪表': '电力设备',
    # 食品饮料
    '白酒': '食品饮料', '红黄酒': '食品饮料', '啤酒': '食品饮料',
    '食品': '食品饮料', '乳制品': '食品饮料', '软饮料': '食品饮料',
    # 金融
    '银行': '银行',
    '证券': '非银金融', '保险': '非银金融', '多元金融': '非银金融',
    # 汽车 / 机械设备 / 国防军工
    '汽车整车': '汽车', '汽车配件': '汽车', '汽车服务': '汽车', '摩托车': '汽车',
    '专用机械': '机械设备', '工程机械': '机械设备', '机床制造': '机械设备',
    '机械基件': '机械设备', '农用机械': '机械设备', '化工机械': '机械设备',
    '轻工机械': '机械设备', '纺织机械': '机械设备', '运输设备': '机械设备',
    '航空': '国防军工', '船舶': '国防军工',
    # 有色金属 / 钢铁 / 煤炭 / 石油石化 / 基础化工
    '铜': '有色金属', '铝': '有色金属', '铅锌': '有色金属',
    '小金属': '有色金属', '黄金': '有色金属',
    '普钢': '钢铁', '特种钢': '钢铁', '钢加工': '钢铁',
    '煤炭开采': '煤炭', '焦炭加工': '煤炭',
    '石油开采': '石油石化', '石油加工': '石油石化', '石油贸易': '石油石化',
    '化工原料': '基础化工', '化纤': '基础化工', '塑料': '基础化工',
    '染料涂料': '基础化工', '橡胶': '基础化工', '农药化肥': '基础化工',
    # 家用电器 / 轻工制造 / 纺织服装 / 美容护理
    '家用电器': '家用电器',
    '家居用品': '轻工制造', '造纸': '轻工制造',
    '纺织': '纺织服装', '服饰': '纺织服装',
    '日用化工': '美容护理',
    # 房地产 / 建筑装饰 / 建筑材料
    '全国地产': '房地产', '区域地产': '房地产', '房产服务': '房地产', '园区开发': '房地产',
    '建筑工程': '建筑装饰', '装修装饰': '建筑装饰',
    '水泥': '建筑材料', '玻璃': '建筑材料', '陶瓷': '建筑材料',
    '其他建材': '建筑材料', '矿物制品': '建筑材料',
    # 交通运输
    '水运': '交通运输', '港口': '交通运输', '空运': '交通运输', '机场': '交通运输',
    '铁路': '交通运输', '公路': '交通运输', '路桥': '交通运输',
    '仓储物流': '交通运输', '公共交通': '交通运输',
    # 传媒
    '出版业': '传媒', '影视音像': '传媒', '广告包装': '传媒', '互联网': '传媒',
    # 农林牧渔 / 公用事业 / 社会服务 / 环保 / 综合
    '种植业': '农林牧渔', '林业': '农林牧渔', '渔业': '农林牧渔',
    '饲料': '农林牧渔', '农业综合': '农林牧渔',
    '火力发电': '公用事业', '水力发电': '公用事业', '新型电力': '公用事业',
    '供气供热': '公用事业', '水务': '公用事业',
    '旅游景点': '社会服务', '旅游服务': '社会服务', '酒店餐饮': '社会服务', '文教休闲': '社会服务',
    '环境保护': '环保',
    '综合类': '综合',
    # ECI 31 行业无"商贸零售"，以下归入 None（打印警告，不参与一级聚合）
    '商品城': None, '商贸代理': None, '百货': None, '超市连锁': None,
    '批发业': None, '电器连锁': None, '其他商业': None,
}

_ECI_DIM_MAX = 15  # 六维各维度满分（ECI 总分折算百分制）


def _l1_series(hist):
    """二级历史按 SECTOR_TO_L1 归并 → {一级: [(date, net, ret, amt)]}（ret 按成交额加权）。"""
    out = {}
    warned = set()
    for d in sorted(hist['days']):
        acc = {}
        for ind, s in hist['days'][d].get('sectors', {}).items():
            if ind not in SECTOR_TO_L1 and ind not in warned:
                warned.add(ind)
                print(f"  Warning: unknown industry '{ind}' not in SECTOR_TO_L1, skipped")
            l1 = SECTOR_TO_L1.get(ind)
            if not l1:
                continue
            a = acc.setdefault(l1, {'net': 0.0, 'amt': 0.0, 'ret_amt': 0.0, 'ret_eq': 0.0, 'n': 0})
            amt = s.get('amt', 0.0)
            a['net'] += s.get('net', 0.0)
            a['amt'] += amt
            a['ret_amt'] += s.get('ret', 0.0) * amt
            a['ret_eq'] += s.get('ret', 0.0)
            a['n'] += 1
        for l1, a in acc.items():
            ret = a['ret_amt'] / a['amt'] if a['amt'] > 0 else (a['ret_eq'] / a['n'] if a['n'] else 0.0)
            out.setdefault(l1, []).append((d, a['net'], ret, a['amt']))
    return out


def _cv(xs):
    """变异系数 std/mean（量能波动度量）。"""
    if len(xs) < 2:
        return 0.0
    m = sum(xs) / len(xs)
    if m <= 0:
        return 0.0
    var = sum((x - m) ** 2 for x in xs) / len(xs)
    return (var ** 0.5) / m


def _pct_rank(values, v):
    """v 在 values 中的分位（0-1，越高越大）。"""
    if not values:
        return 0.5
    return sum(1 for x in values if x <= v) / len(values)


def _pearson(xs, ys):
    n = len(xs)
    if n < 5:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    cov = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    vx = sum((x - mx) ** 2 for x in xs)
    vy = sum((y - my) ** 2 for y in ys)
    if vx <= 0 or vy <= 0:
        return None
    return cov / (vx ** 0.5 * vy ** 0.5)


def _mean_pairwise_corr(member_rets):
    """一级内部各二级行业 20 日日收益的两两 Pearson 相关均值；不足 2 个成员返回 None。"""
    corrs = []
    for i in range(len(member_rets)):
        for j in range(i + 1, len(member_rets)):
            c = _pearson(member_rets[i], member_rets[j])
            if c is not None:
                corrs.append(c)
    return sum(corrs) / len(corrs) if corrs else None


def _sign(x):
    return 1 if x > 0 else (-1 if x < 0 else 0)


def _rebuild_eci_from_history(hist, old):
    """用 sector_history 真实数据按一级行业重算 ECI 31 行六维分（每维 0-15，总分折算百分制）。

    - volConvergence 量能收敛：20日成交额变异系数 vs 60日（CV 下降=收敛），跨行业分位归一
    - fundConcentration 资金集中度：20日累计净流入 / 20日累计成交额，跨行业分位归一
    - trendSync 趋势同步：一级内部各二级 20 日日收益的符号一致率（绝对值映射）
    - consistencyMomentum 一致性动量：近5日方向与近20日一致性 0.6 + 动量强度分位 0.4
    - activity 活跃度：近5日成交额均值在 60 日中的分位（绝对值映射）
    - policy 政策分：固定中性 7.5/15（无法自动化，页面注明）
    currentCorr=一级内二级 20 日日收益两两相关均值；predictedCorr=其 5 日前移窗口的变化外推。
    历史不足 40 天或无二级成员的一级行业：保留旧数据行。
    """
    try:
        l1s = _l1_series(hist)
        old_sectors = {s.get('sector'): s for s in (old or {}).get('sectors', [])}
        # 原始指标
        raw = {}
        for l1, rows in l1s.items():
            if len(rows) < 40:
                continue
            amts60 = [r[3] for r in rows[-60:]]
            amts20 = amts60[-20:]
            nets20 = [r[1] for r in rows[-20:]]
            nets5 = nets20[-5:]
            rets20 = [r[2] for r in rows[-20:]]
            rets5 = rets20[-5:]
            raw[l1] = {
                'conv': _cv(amts60) - _cv(amts20),          # 量能收敛（越大越收敛）
                'fund': (sum(nets20) / sum(amts20)) if sum(amts20) > 0 else 0.0,
                'ret5': sum(rets5),
                'align': (sum(1 for x in rets5 if _sign(x) == _sign(sum(rets20)) and x != 0) / 5),
                'act': _pct_rank(amts60, sum(amts20[-5:]) / 5),
                'dates': (rows[-20][0], rows[-1][0]),
            }
        if len(raw) < 20:
            print(f"  Warning: eci history rebuild skipped, only {len(raw)} L1 sectors")
            return None
        conv_vals = [v['conv'] for v in raw.values()]
        fund_vals = [v['fund'] for v in raw.values()]
        ret5_vals = [abs(v['ret5']) for v in raw.values()]

        # 一级内二级 20 日收益矩阵（trendSync / currentCorr 用）
        def member_ret_matrix(l1, end_offset=0):
            mats = []
            for ind, m1 in SECTOR_TO_L1.items():
                if m1 != l1:
                    continue
                rows = _history_series(hist, ind)
                if len(rows) >= 20 + end_offset:
                    seg = rows[-(20 + end_offset):len(rows) - end_offset or None]
                    mats.append([r[2] for r in seg])
            return mats

        sectors = []
        for l1, v in raw.items():
            vol = round(_pct_rank(conv_vals, v['conv']) * _ECI_DIM_MAX, 1)
            fund = round(_pct_rank(fund_vals, v['fund']) * _ECI_DIM_MAX, 1)
            mats = member_ret_matrix(l1)
            if mats:
                sync_days = []
                for k in range(20):
                    signs = [_sign(m[k]) for m in mats if k < len(m)]
                    signs = [s for s in signs if s != 0]
                    if signs:
                        up = signs.count(1)
                        sync_days.append(max(up, len(signs) - up) / len(signs))
                trend_sync = round((sum(sync_days) / len(sync_days)) * _ECI_DIM_MAX, 1) if sync_days else 7.5
                cur = _mean_pairwise_corr(mats)
            else:
                trend_sync = 7.5
                cur = None
            strength = _pct_rank(ret5_vals, abs(v['ret5']))
            mom = round((0.6 * v['align'] + 0.4 * strength) * _ECI_DIM_MAX, 1)
            act = round(v['act'] * _ECI_DIM_MAX, 1)
            policy = 7.5  # 政策维度：人工中性分（无法自动化）
            eci = round((vol + fund + trend_sync + mom + act + policy) / (_ECI_DIM_MAX * 6) * 100, 1)
            current_corr = round(min(0.95, max(0.05, cur if cur is not None else trend_sync / _ECI_DIM_MAX)), 2)
            prev_corr = _mean_pairwise_corr(member_ret_matrix(l1, end_offset=5))
            if prev_corr is not None and cur is not None:
                predicted = cur + (cur - prev_corr)
            else:
                predicted = current_corr + (mom - _ECI_DIM_MAX / 2) * 0.01
            predicted_corr = round(min(0.95, max(0.05, predicted)), 2)
            trend = '↑上升' if mom >= 9 else ('↓下降' if mom <= 6 else '→震荡')
            if eci >= 65:
                a1 = '板块即将强联动，适合ETF或龙头一揽子买入'
            elif eci >= 50:
                a1 = '关注龙头个股，等待一致性确认'
            else:
                a1 = '必须精选个股，板块参考意义不大'
            a2 = {'↑上升': '一致性在增强，可加仓', '→震荡': '一致性震荡，观望为主',
                  '↓下降': '一致性在减弱，控制仓位'}[trend]
            prev_s = old_sectors.get(l1, {})
            sec = {
                'sector': l1, 'eci': eci,
                'volConvergence': vol, 'fundConcentration': fund, 'trendSync': trend_sync,
                'consistencyMomentum': mom, 'activity': act, 'policy': policy,
                'currentCorr': current_corr, 'predictedCorr': predicted_corr,
                'trend': trend,
                'stocks': prev_s.get('stocks', 0),
                'advice': f'{a1} | {a2}',
                'sampleStocks': prev_s.get('sampleStocks', []),
            }
            if prev_s.get('leaders'):
                sec['leaders'] = prev_s['leaders']  # 手工龙头数据保留
            sectors.append(sec)
        # 无数据/历史不足的一级行业：保留旧数据行，不裁减 31 行展示
        sectors.extend(s for name, s in old_sectors.items() if name not in raw)
        old_order = [s.get('sector') for s in (old or {}).get('sectors', [])]
        sectors.sort(key=lambda s: (old_order.index(s['sector']) if s['sector'] in old_order else 999))

        indicators = dict((old or {}).get('indicators') or {})
        for k in ['volConvergence', 'fundConcentration', 'trendSync',
                  'consistencyMomentum', 'activity', 'policy']:
            if k in indicators:
                indicators[k] = {**indicators[k], 'weight': '15分'}
        d0, d1 = next(iter(raw.values()))['dates']
        def _fmt(dd):
            return dd.replace('-', '.') if '-' in dd else f'{dd[:4]}.{dd[4:6]}.{dd[6:]}'
        p0, p1 = _fmt(d0), _fmt(d1)
        return {
            'updateTime': f"{p1.replace('.', '-')} 收盘（Tushare自动）",
            'period': f'{p0}~{p1} (20个交易日)',
            'totalIndustries': len(sectors),
            'divergentCount': sum(1 for s in sectors if s['eci'] < 50),
            'sectors': sectors,
            'indicators': indicators,
            'note': '评分口径：量能收敛=20日vs60日成交额变异系数变化；资金集中度=20日净流入/成交额；'
                    '趋势同步=二级行业日收益符号一致率；一致性动量=5日方向一致性×动量强度；'
                    '活跃度=5日成交额60日分位（以上均为 Tushare 真实数据，二级行业按申万一级归并）；'
                    '政策维度为人工中性评分（固定7.5/15）；ECI总分=六维加总折算百分制',
        }
    except Exception as e:
        print(f"  Warning: eci history rebuild failed: {e}")
        return None


def build_eci_subsectors(hist, eci_data, today_map):
    """强势一级行业子板块分级展示：达标精选 + 观察池。

    达标（金标准，不放松）：母板块 ECI前10 且 30日累计净流入>0 且 30日流入天数占比≥50%；
    子板块四维简版打分（0-15×4 折算百分制）：资金集中度/趋势同步(20日上涨天数占比)/
    一致性动量/活跃度；选得分前 3 且 30日净流入>0（宁缺毋滥，可少于 3 个甚至为 0）；
    每个入选子板块带今日主力净流入前 2 的龙头。
    观察池：ECI前10 中未达标但接近的，必须先满足30日净流入>0；
    再要求流入天数占比≥40%或母板块ECI前5。资金为负一律禁入，包括ECI前5。
    """
    days = sorted(hist['days'])
    if len(days) < 40:
        return None
    latest = days[-1]
    # 一级 30 日聚合（母板块资金条件）
    l1_30 = {}
    for d in days[-30:]:
        for ind, s in hist['days'][d].get('sectors', {}).items():
            l1 = SECTOR_TO_L1.get(ind)
            if not l1:
                continue
            a = l1_30.setdefault(l1, {'net': 0.0, 'pos': 0, 'n': 0})
            a['net'] += s.get('net', 0.0)
            a['pos'] += 1 if s.get('net', 0.0) > 0 else 0
            a['n'] += 1
    top10 = sorted((eci_data or {}).get('sectors', []), key=lambda x: -x.get('eci', 0))[:10]
    top5_names = {s['sector'] for s in top10[:5]}
    items = []
    watchlist = []
    for sec in top10:
        parent = sec['sector']
        a = l1_30.get(parent)
        net30 = a['net'] if a else 0.0
        pos_ratio = (a['pos'] / a['n']) if a and a['n'] else 0.0
        if not (a and a['n'] > 0 and net30 > 0 and pos_ratio >= 0.5):
            # 观察池资金硬门：net30>0 是一票前提，ECI前5也不能豁免。
            if net30 > 0 and (pos_ratio >= 0.4 or parent in top5_names):
                if pos_ratio < 0.4:
                    gap = f'流入占比{pos_ratio * 100:.1f}%，不足40%'
                else:
                    gap = f'流入占比{pos_ratio * 100:.1f}%，未过半'
                watchlist.append({'parent': parent, 'eci': sec['eci'],
                                  'inflow30d': round(net30, 2),
                                  'posRatio': round(pos_ratio * 100, 1),
                                  'gap': gap})
            continue
        subs = []
        stat_list = []
        for ind, l1 in SECTOR_TO_L1.items():
            if l1 != parent:
                continue
            rows = _history_series(hist, ind)
            if len(rows) < 40:
                continue
            nets20 = [r[1] for r in rows[-20:]]
            rets20 = [r[2] for r in rows[-20:]]
            rets5 = rets20[-5:]
            amts60 = [r[3] for r in rows[-60:]]
            net30 = sum(r[1] for r in rows[-30:])
            pos30 = sum(1 for r in rows[-30:] if r[1] > 0) / len(rows[-30:])
            amt20 = sum(r[3] for r in rows[-20:])
            stat_list.append({
                'name': ind, 'net30': net30, 'pos30': pos30,
                'inflow20d': round(sum(nets20), 2),
                'fund': (sum(nets20) / amt20) if amt20 > 0 else 0.0,
                'up_ratio': sum(1 for x in rets20 if x > 0) / 20,
                'align': sum(1 for x in rets5 if _sign(x) == _sign(sum(rets20)) and x != 0) / 5,
                'ret5': abs(sum(rets5)),
                'act': _pct_rank(amts60, sum(amts60[-5:]) / 5) if amts60 else 0.5,
            })
        if not stat_list:
            continue
        fund_vals = [s['fund'] for s in stat_list]
        ret5_vals = [s['ret5'] for s in stat_list]
        for s in stat_list:
            fund = round(_pct_rank(fund_vals, s['fund']) * _ECI_DIM_MAX, 1)
            tsync = round(s['up_ratio'] * _ECI_DIM_MAX, 1)
            mom = round((0.6 * s['align'] + 0.4 * _pct_rank(ret5_vals, s['ret5'])) * _ECI_DIM_MAX, 1)
            act = round(s['act'] * _ECI_DIM_MAX, 1)
            s['fundScore'], s['trendScore'] = fund, tsync
            s['momentumScore'], s['activityScore'] = mom, act
            s['eci'] = round((fund + tsync + mom + act) / (_ECI_DIM_MAX * 4) * 100, 1)
        picked = [s for s in sorted(stat_list, key=lambda x: -x['eci']) if s['net30'] > 0][:3]
        if not picked:
            continue
        subs = [{
            'name': s['name'], 'eci': s['eci'], 'inflow20d': s['inflow20d'],
            'inflow30d': round(s['net30'], 2),
            'positiveRatio': round(s['pos30'] * 100, 1),
            'fundScore': s['fundScore'], 'trendScore': s['trendScore'],
            'momentumScore': s['momentumScore'], 'activityScore': s['activityScore'],
            'leaders': [{'name': t['name'], 'code': t['code'], 'pctChg': t['pct']}
                        for t in (today_map.get(s['name']) or [])[:2]],
        } for s in picked]
        items.append({'parent': parent, 'parentEci': sec['eci'], 'subs': subs})
    return {
        'trade_date': f"{latest[:4]}-{latest[4:6]}-{latest[6:]}",
        'items': items,
        'watchlist': watchlist,
    }


def fetch_eci_daily(pro, trade_date, data, watch_ctx=None):
    """ECI 每日自动真算（任务1）+ 强势一级行业子板块精选（任务2）。

    数据全部来自 sector_history 沉淀；watch_ctx 为第 12 步返回的 (hist, ind_map, name_map, today_map)，
    缺省时自行从缓存加载历史（today_map 为空则子板块龙头为空，不致命）。
    """
    try:
        if watch_ctx:
            hist, ind_map, name_map, today_map = watch_ctx
        else:
            hist = _load_sector_history()
            today_map = {}
        if len(hist['days']) < 40:
            print(f"  eciDaily: history only {len(hist['days'])} days, keep old eciData")
            return
        eci = _rebuild_eci_from_history(hist, data.get('eciData'))
        if eci:
            # 5日变化标记：同一口径把历史窗口前移 5 个交易日重算一次做对比（无需额外存储）
            days_all = sorted(hist['days'])
            if len(days_all) >= 45:
                cutoff = days_all[-6]
                hist5 = {'days': {d: v for d, v in hist['days'].items() if d <= cutoff}}
                prev = _rebuild_eci_from_history(hist5, data.get('eciData'))
                if prev:
                    prev_map = {s['sector']: s['eci'] for s in prev['sectors']}
                    for s in eci['sectors']:
                        p = prev_map.get(s['sector'])
                        if p is not None:
                            s['change5d'] = round(s['eci'] - p, 1)
            data['eciData'] = eci
            # 月度变化标记：同一口径把历史窗口前移 21 个交易日重算一次做对比
            # （sector_history 即 ECI 历史沉淀，无需另建缓存；不足 62 天时前端暂用 change5d 并标注）
            if len(days_all) >= 62:
                cutoff = days_all[-22]
                hist21 = {'days': {d: v for d, v in hist['days'].items() if d <= cutoff}}
                prev = _rebuild_eci_from_history(hist21, data.get('eciData'))
                if prev:
                    prev_map = {s['sector']: s['eci'] for s in prev['sectors']}
                    for s in eci['sectors']:
                        p = prev_map.get(s['sector'])
                        if p is not None:
                            s['change1m'] = round(s['eci'] - p, 1)
            top = sorted(eci['sectors'], key=lambda x: -x['eci'])[:3]
            print(f"  eciData rebuilt from history: {eci['totalIndustries']} sectors, "
                  f"top3: {[(s['sector'], s['eci']) for s in top]}")
        subs = build_eci_subsectors(hist, data.get('eciData'), today_map)
        if subs is not None:
            data['eciSubsectors'] = subs
            n = sum(len(i['subs']) for i in subs['items'])
            print(f"  eciSubsectors: {len(subs['items'])} parents, {n} subs picked, "
                  f"watchlist: {[w['parent'] for w in subs.get('watchlist', [])]}")
    except Exception as e:
        print(f"  Warning: fetch_eci_daily failed: {e}")


MARGIN_HISTORY_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'cache', 'margin_history.json')
MARGIN_HISTORY_MAX_DAYS = 60    # 每只股票保留最近交易日数
MARGIN_BACKFILL_CAL_DAYS = 90   # 首次回补日历日（覆盖约 60 个交易日）
MARGIN_TRIGGER_PCT = 3.0        # 红灯阈值：3日融资余额增量 ÷ 流通市值 ≥3%
MARGIN_WATCH_DAYS = 5           # 黄灯：连续增持交易日数
MARGIN_WATCH_PCT = 0.5          # 黄灯：5日累计增量 ÷ 流通市值 ≥0.5%


def _load_margin_history():
    try:
        with open(MARGIN_HISTORY_PATH, encoding='utf-8') as f:
            h = json.load(f)
        return h if isinstance(h.get('stocks'), dict) else {'stocks': {}}
    except Exception:
        return {'stocks': {}}


def _save_margin_history(hist):
    os.makedirs(os.path.dirname(MARGIN_HISTORY_PATH), exist_ok=True)
    for entry in hist['stocks'].values():
        days = entry.get('days', {})
        keep = sorted(days)[-MARGIN_HISTORY_MAX_DAYS:]
        entry['days'] = {d: days[d] for d in keep}
    with open(MARGIN_HISTORY_PATH, 'w', encoding='utf-8') as f:
        json.dump(hist, f, ensure_ascii=False)


def _update_margin_stock(pro, code, hist, trade_date):
    """增量更新单只股票的 rzye(亿)/circ_mv(亿) 日线缓存，返回 sorted 日期列表。

    rzye：margin_detail 融资余额（元）→ 亿；circ_mv：daily_basic 流通市值（万元）→ 亿。
    """
    entry = hist['stocks'].setdefault(code, {'days': {}})
    days = entry['days']
    if days:
        start = (datetime.strptime(max(days), '%Y%m%d') - timedelta(days=10)).strftime('%Y%m%d')
    else:
        start = (datetime.strptime(trade_date, '%Y%m%d')
                 - timedelta(days=MARGIN_BACKFILL_CAL_DAYS)).strftime('%Y%m%d')
    time.sleep(API_DELAY)
    md = pro.margin_detail(ts_code=code, start_date=start, end_date=trade_date,
                           fields='ts_code,trade_date,rzye')
    time.sleep(API_DELAY)
    db = pro.daily_basic(ts_code=code, start_date=start, end_date=trade_date,
                         fields='ts_code,trade_date,circ_mv')
    mv_map = {}
    if db is not None and len(db) > 0:
        for _, r in db.iterrows():
            if pd.notna(r['circ_mv']):
                mv_map[str(r['trade_date'])] = float(r['circ_mv']) / 1e4  # 万元→亿
    if md is not None and len(md) > 0:
        for _, r in md.iterrows():
            if pd.isna(r['rzye']):
                continue
            d = str(r['trade_date'])
            cur = days.setdefault(d, {})
            cur['rzye'] = round(float(r['rzye']) / 1e8, 4)  # 元→亿
    for d, mv in mv_map.items():
        if d in days:
            days[d]['circ_mv'] = round(mv, 2)
    if not days:
        raise ValueError(f'no margin data for {code}')
    return sorted(days)


def fetch_margin_watch(pro, trade_date, data):
    """融资余额突变预警：红灯=3 日融资余额增量 ÷ 流通市值 ≥3%；黄灯=连续 5 日增持且 5 日累计增量占流通市值 ≥0.5%。

    口径：inc3d/inc5d = rzye最新 − rzye前3/前5个交易日（亿元）；incPct = 增量 / circ_mv × 100。
    Tushare 融资融券口径，T+1 披露。单只失败保留旧条目。
    level: "alert"(红) / "watch"(黄) / None，红灯优先级高于黄灯。
    """
    try:
        hist = _load_margin_history()
        old_items = {it['code']: it for it in (data.get('marginWatch') or {}).get('items', [])}
        items = []
        latest_dates = []
        for code, info in STOCKS.items():
            try:
                dates = _update_margin_stock(pro, code, hist, trade_date)
                if len(dates) < 6:
                    raise ValueError(f'only {len(dates)} days cached')
                days = hist['stocks'][code]['days']
                d1, d0 = dates[-1], dates[-4]
                latest_dates.append(d1)
                circ = days[d1].get('circ_mv') or next(
                    (days[d]['circ_mv'] for d in reversed(dates) if days[d].get('circ_mv')), None)
                if not circ:
                    raise ValueError('no circ_mv')
                inc3d = round(days[d1]['rzye'] - days[d0]['rzye'], 2)
                inc_pct = round(inc3d / circ * 100, 2)
                # 黄灯：连续 N 个交易日增持（每天 rzye 较前一日增加）
                consec = 0
                for i in range(len(dates) - 1, 0, -1):
                    if days[dates[i]]['rzye'] > days[dates[i - 1]]['rzye']:
                        consec += 1
                    else:
                        break
                inc5d = round(days[d1]['rzye'] - days[dates[-6]]['rzye'], 2)
                inc5d_pct = round(inc5d / circ * 100, 2)
                red = inc_pct >= MARGIN_TRIGGER_PCT
                yellow = consec >= MARGIN_WATCH_DAYS and inc5d_pct >= MARGIN_WATCH_PCT
                level = 'alert' if red else ('watch' if yellow else None)
                items.append({
                    'code': code, 'name': info['name'], 'group': info['group'],
                    'rzye': round(days[d1]['rzye'], 2), 'inc3d': inc3d, 'incPct': inc_pct,
                    'inc5d': inc5d, 'inc5dPct': inc5d_pct,
                    'consecutiveUpDays': consec,
                    'triggered': red, 'level': level,
                })
            except Exception as e:
                print(f"  Warning: margin watch {code} failed: {e}")
                if code in old_items:
                    items.append(old_items[code])
        _save_margin_history(hist)
        items.sort(key=lambda x: -x.get('incPct', 0))
        td = max(latest_dates) if latest_dates else trade_date
        data['marginWatch'] = {
            'trade_date': f"{td[:4]}-{td[4:6]}-{td[6:]}",
            'threshold': MARGIN_TRIGGER_PCT,
            'items': items,
        }
        trig = [(i['name'], i['level']) for i in items if i.get('level')]
        print(f"  marginWatch: {len(items)} stocks as of {td}, signals: {trig or '无'}")
    except Exception as e:
        print(f"  Warning: fetch_margin_watch failed: {e}")


def fetch_north_south(pro, trade_date):
    """北向成交额 + 南向净买入（真实历史累计口径）。

    口径说明（2026-08 实测）：
    - moneyflow_hsgt 的 north_money 自 2024-08 官方停披净买入后实为【北向成交总额】（百万），
      hgt+sgt 与之吻合；因此北向只展示成交额，不再冒充"净买入"。
    - ggt_daily 的 buy_amount-sell_amount 为南向真实净买入（亿，港元），该口径官方仍披露。
    week/month 均为近 5/20 个交易日真实累计，不做倍数估算。
    """
    north, south = {}, {}
    start = (datetime.strptime(trade_date, '%Y%m%d') - timedelta(days=45)).strftime('%Y%m%d')
    try:
        time.sleep(API_DELAY)
        df_hsgt = pro.moneyflow_hsgt(start_date=start, end_date=trade_date)
        if df_hsgt is not None and len(df_hsgt) > 0:
            df_hsgt = df_hsgt.sort_values('trade_date')
            vals = [float(v) / 100 for v in df_hsgt['north_money']]  # 百万→亿
            d_last = str(df_hsgt['trade_date'].iloc[-1])
            north = {
                'today': round(vals[-1], 1),
                'week': round(sum(vals[-5:]), 1),
                'month': round(sum(vals[-20:]), 1),
                'updateTime': f'{d_last[:4]}-{d_last[4:6]}-{d_last[6:]}',
                'note': '北向成交总额（亿元）；官方2024-08起停披净买入，仅披露成交额',
            }
    except Exception as e:
        print(f"  Warning: Failed to fetch northbound: {e}")

    try:
        time.sleep(API_DELAY)
        df_ggt = pro.ggt_daily(start_date=start, end_date=trade_date)
        if df_ggt is not None and len(df_ggt) > 0:
            df_ggt = df_ggt.sort_values('trade_date')
            nets = [float(r['buy_amount']) - float(r['sell_amount']) for _, r in df_ggt.iterrows()]
            d_last = str(df_ggt['trade_date'].iloc[-1])
            south = {
                'today': round(nets[-1], 2),
                'week': round(sum(nets[-5:]), 2),
                'month': round(sum(nets[-20:]), 2),
                'updateTime': f'{d_last[:4]}-{d_last[4:6]}-{d_last[6:]}',
            }
    except Exception as e:
        print(f"  Warning: Failed to fetch southbound: {e}")
    return north, south


# ── 两融数据事故修正（2026-09-28 用户确认）──
# tushare margin 接口 2026-09-24 起口径异常：全市场两融余额 09-23 26,550 亿 → 09-24 13,505 亿
# 断崖腰斩（疑只含单交易所）。以下按交易所口径/Gildata 核实值写死修正，守卫规则兜底未来异常。
MARGIN_TRUTH_OVERRIDE = {
    '20260924': {'total': 26373.03, 'fin': 26078.71, 'sec': 294.32,
                 'src': '交易所口径/Gildata核实（tushare margin 接口异常值13,505亿已剔除）'},
}
MARGIN_GUARD_MAX_CHG = 0.15   # 异常守卫：单日总余额变化 |Δ|>15% 即判数据源异常，丢弃该点沿用前值
MARGIN_DIVERGENCE_PCT = 2.0   # 双源比对（2026-09-29 用户指令）：|东财−Tushare|/Tushare >2% 打分歧标记
# TODO(备选源)：东财 datacenter 两融汇总接口（datacenter-web.eastmoney.com，RPTA_WEB_RZRQ_GGMX
# 或沪深汇总报表）作为 tushare 异常时的自动降级；本地 IP 封禁未实测，目前仅做守卫剔除（2026-09-28）。
# 2026-09-29 更新：RPTA_RZRQ_LSHJ（市场合计历史）本地实测可用，已落地为每日比对源（见下）。

_EM_DC_HEADERS = {'User-Agent': 'Mozilla/5.0', 'Referer': 'https://data.eastmoney.com/'}


def _em_margin_totals():
    """东财 datacenter 两融市场合计（RPTA_RZRQ_LSHJ）→ {YYYYMMDD: {total,fin,sec}}（元→亿）。

    每日比对源（2026-09-29）：仅取最近 5 行供最新交易日比对；任何失败返回 None（优雅跳过，
    不影响主流程）。实测 2026-09-29：09-24 RZRQYE=26,373.03 亿，与交易所口径/Gildata 一致。
    """
    try:
        r = requests.get('https://datacenter-web.eastmoney.com/api/data/v1/get', params={
            'reportName': 'RPTA_RZRQ_LSHJ', 'columns': 'DIM_DATE,RZYE,RQYE,RZRQYE',
            'sortColumns': 'DIM_DATE', 'sortTypes': '-1',
            'pageSize': 5, 'pageNumber': 1, 'source': 'WEB', 'client': 'WEB',
        }, headers=_EM_DC_HEADERS, timeout=15)
        rows = ((r.json().get('result') or {}).get('data')) or []
        out = {}
        for x in rows:
            d = str(x['DIM_DATE'])[:10].replace('-', '')
            if x.get('RZRQYE'):
                out[d] = {'total': round(float(x['RZRQYE']) / 1e8, 2),
                          'fin': round(float(x['RZYE']) / 1e8, 2) if x.get('RZYE') else None,
                          'sec': round(float(x['RQYE']) / 1e8, 2) if x.get('RQYE') else None}
        return out or None
    except Exception as e:
        print(f'  Warning: EM margin compare unavailable (skip): {str(e)[:60]}')
        return None


def fetch_margin_summary(pro, trade_date, data):
    """全市场两融余额自动日更（Tushare margin，沪深北三所合计）。

    T+1 口径：交易日当晚披露前一交易日数据，updateTime 如实标注数据日期。
    daily 滚动保留最近 40 个交易日；windowDaily 保留约400个自然日供第0步一年分位计算。
    异常守卫（2026-09-28）：单日总余额 |Δ|>15% 判数据源异常，丢弃该点沿用最后正常值，
    块内标 suspect:true + suspectNote；连续异常保持哨兵直到恢复。MARGIN_TRUTH_OVERRIDE
    内核实值优先于接口原始值（修正记录于 corrections）。
    """
    try:
        start = (datetime.strptime(trade_date, '%Y%m%d') - timedelta(days=400)).strftime('%Y%m%d')
        time.sleep(API_DELAY)
        df = pro.margin(start_date=start, end_date=trade_date)
        if df is None or not len(df):
            raise ValueError('margin empty')
        agg = df.groupby('trade_date')[['rzye', 'rqye', 'rzrqye']].sum().sort_index()
        window_daily = []
        for td, row in agg.iterrows():
            total = round(float(row['rzrqye']) / 1e8)
            fin = round(float(row['rzye']) / 1e8, 2)
            override = MARGIN_TRUTH_OVERRIDE.get(str(td))
            if override:
                total, fin = override['total'], override['fin']
            if window_daily and window_daily[-1]['total'] > 0:
                previous = window_daily[-1]
                if abs(total - previous['total']) / previous['total'] > MARGIN_GUARD_MAX_CHG:
                    total, fin = previous['total'], previous['fin']
            window_daily.append({'date': str(td), 'total': total, 'fin': fin})
        days = list(agg.index[-40:])
        if len(days) < 2:
            raise ValueError('margin history too short')
        daily = [{
            'date': f'{td[4:6]}-{td[6:]}',
            'total': round(float(agg.loc[td, 'rzrqye']) / 1e8),
            'fin': round(float(agg.loc[td, 'rzye']) / 1e8, 2),
            'sec': round(float(agg.loc[td, 'rqye']) / 1e8, 2),
        } for td in days]
        # ── ① 核实值修正（写死，来源注明）──
        corrections = []
        for i, td in enumerate(days):
            ov = MARGIN_TRUTH_OVERRIDE.get(td)
            if ov and abs(daily[i]['total'] - ov['total']) > 1:
                corrections.append({'date': daily[i]['date'], 'from': daily[i]['total'],
                                    'to': ov['total'], 'src': ov['src']})
                daily[i] = {'date': daily[i]['date'], 'total': ov['total'],
                            'fin': ov['fin'], 'sec': ov['sec'], 'corrected': True}
        # ── ② 异常守卫：|Δ|>15% 丢弃该点、沿用前值、标 suspect ──
        suspect_dates = []
        for i in range(1, len(daily)):
            prev_t = daily[i - 1]['total']
            if prev_t > 0 and abs(daily[i]['total'] - prev_t) / prev_t > MARGIN_GUARD_MAX_CHG:
                suspect_dates.append(daily[i]['date'])
                daily[i] = {'date': daily[i]['date'], 'total': prev_t,
                            'fin': daily[i - 1]['fin'], 'sec': daily[i - 1]['sec'],
                            'suspect': True}
        suspect = bool(suspect_dates and suspect_dates[-1] == daily[-1]['date'])
        suspect_note = (f"数据源异常守卫：{('、'.join(suspect_dates))} Tushare 两融值单日偏离前日>15%，"
                        f"已丢弃并沿用最后正常值；接口恢复后自动消除。") if suspect_dates else None
        # ── ③ 东财双源比对（2026-09-29 用户指令：Tushare 为主、东财 RPTA_RZRQ_LSHJ 每日比对）──
        # 偏差>2% 打 divergence 标记（块内注记两边数值与来源）；>15% 按守卫逻辑沿用前值+suspect；
        # 东财不可用（IP封禁/接口异常）优雅跳过并注明，绝不影响主流程。
        em = _em_margin_totals()
        compare = None
        if em:
            em_d = sorted(em)[-1]
            em_v = em[em_d]
            cur_t = daily[-1]['total']
            diff_pct = abs(em_v['total'] - cur_t) / cur_t * 100 if cur_t else 999.0
            compare = {'emDate': f'{em_d[:4]}-{em_d[4:6]}-{em_d[6:]}',
                       'emTotal': em_v['total'], 'tushareTotal': cur_t,
                       'diffPct': round(diff_pct, 2),
                       'divergence': bool(diff_pct > MARGIN_DIVERGENCE_PCT),
                       'source': 'Tushare margin（主） vs 东财datacenter RPTA_RZRQ_LSHJ（比对）'}
            if diff_pct > 15:
                # 双源严重分歧=数据源异常，按守卫逻辑沿用前日值 + suspect 哨兵
                daily[-1] = {'date': daily[-1]['date'], 'total': daily[-2]['total'],
                             'fin': daily[-2]['fin'], 'sec': daily[-2]['sec'], 'suspect': True}
                suspect = True
                suspect_note = ((suspect_note or '')
                                + f"双源严重分歧：Tushare {cur_t:.0f}亿 vs 东财 {em_v['total']:.0f}亿"
                                  f"（{compare['emDate']}，偏差{diff_pct:.1f}%>15%），已沿用前值并标 suspect。")
                compare['action'] = '沿用前值+suspect'
            elif diff_pct > MARGIN_DIVERGENCE_PCT:
                suspect_note = ((suspect_note or '')
                                + f"双源分歧：Tushare {cur_t:.0f}亿 vs 东财 {em_v['total']:.0f}亿"
                                  f"（{compare['emDate']}，偏差{diff_pct:.1f}%>2%），数值保留待观察。")
        else:
            compare = {'skipped': True,
                       'note': '东财比对源不可用（IP封禁/接口异常），本日仅 Tushare 单源'}
        latest, prev = daily[-1], daily[-2]
        td_last = days[-1]
        update_time = f'{td_last[:4]}-{td_last[4:6]}-{td_last[6:]}'
        chg = latest['total'] - prev['total']
        # 连续升/降天数
        streak, direction = 0, 0
        for i in range(len(daily) - 1, 0, -1):
            diff = daily[i]['total'] - daily[i - 1]['total']
            if diff == 0:
                break
            sign = 1 if diff > 0 else -1
            if direction == 0:
                direction = sign
            if sign != direction:
                break
            streak += 1
        d5 = latest['total'] - daily[-6]['total'] if len(daily) >= 6 else chg
        # 噪声带（2026-09-28 起注明）：5日变动 ±50亿内（≈余额0.2%）视为持平，避免微噪误判趋势
        trend = '上升' if d5 > 50 else ('下降' if d5 < -50 else '持平')
        md = f"{int(td_last[4:6])}月{int(td_last[6:])}日"
        c = f"截至{md}两融余额{latest['total']:.0f}亿，较前日{'增加' if chg >= 0 else '减少'}约{abs(chg):.0f}亿"
        if streak >= 2:
            c += f"，连续{streak}日{'上升' if direction > 0 else '下降'}"
        c += f"。融资余额{latest['fin']:.0f}亿，融券余额{latest['sec']:.0f}亿。"
        if trend == '上升':
            c += "杠杆资金持续回流，市场风险偏好回升。"
        elif trend == '下降':
            c += "杠杆资金持续离场，市场风险偏好下降。"
        else:
            c += "杠杆资金总体观望，市场风险偏好平稳。"
        if corrections:
            c += '（' + '；'.join(f"{x['date']}值{x['from']:.0f}亿系接口异常，已按{x['src']}修正为{x['to']:.0f}亿"
                                 for x in corrections) + '）'
        if suspect_note:
            c += f'（{suspect_note}）'

        # ── 水温 + 做多结论（A. 结论先行，依据随后）──
        bd = data.get('bondData') or {}
        lt = bd.get('liquidityTools') or {}
        dr007 = float(lt.get('dr007') or 0)
        policy = float(lt.get('policyRate') or 0)
        net = float(lt.get('monthlyNet') or 0)
        y10_1m = ((bd.get('stats') or {}).get('1m_change') or {}).get('y10')  # bp
        loose = bool((dr007 and policy and dr007 <= policy - 0.05)
                     or net > 0 or (y10_1m is not None and y10_1m < 0))
        tight = bool((dr007 and policy and dr007 >= policy + 0.05 and net < 0)
                     or (y10_1m is not None and y10_1m > 20))
        if streak >= 5 and direction > 0 and loose and not tight:
            temp, verdict = '🟢暖', '支持'
        elif (streak >= 5 and direction < 0) or tight:
            temp, verdict = '🔴冷', '不支持'
        else:
            temp, verdict = '🟡平', '中性（谨慎）'
        basis = []
        if streak >= 2:
            basis.append(f"两融连续{streak}日{'上升' if direction > 0 else '下降'}")
        basis.append(f"较前日{'增加' if chg >= 0 else '减少'}约{abs(chg):.0f}亿")
        if dr007 and policy:
            basis.append(f"DR007 {dr007:.2f}%{'低于' if dr007 < policy else '高于'}政策利率{policy:.2f}%")
        if net:
            basis.append(f"本月公开市场净{'投放' if net > 0 else '回笼'}{abs(net):.0f}亿")
        if y10_1m is not None:
            basis.append(f"10Y收益率近1月{y10_1m:+.0f}bp")
        conclusion = {
            '支持': '支持股票市场做多',
            '不支持': '不支持股票市场做多',
            '中性（谨慎）': '中性，股票市场做多需谨慎',
        }[verdict]
        c += (f"水温{temp}（{'；'.join(basis)}）。"
              f"结论：当前杠杆资金环境{conclusion}。")
        mt = data.setdefault('bondData', {}).setdefault('marginTrading', {})
        mt.update({
            'updateTime': update_time,
            'totalBalance': float(latest['total']),
            'finBalance': latest['fin'],
            'secBalance': latest['sec'],
            'trend': trend,
            'streak': streak,
            'direction': direction,
            'd5': d5,
            'temp': temp,
            'verdict': verdict,
            'daily': daily,
            'windowDaily': window_daily,
            'comment': c,
            'suspect': suspect,
            'suspectNote': suspect_note,
            'corrections': corrections,
            'compare': compare,
        })
        ds = data.setdefault('dataSources', {}).setdefault('marginTrading', {})
        ds.update({'source': 'Tushare margin（沪深北交易所两融汇总）', 'freq': '日更',
                   'lastUpdate': update_time,
                   'note': 'T+1口径：交易日当晚更新前一交易日数据；异常守卫：单日|Δ|>15%剔除沿用前值（2026-09-28）；双源比对=东财RPTA_RZRQ_LSHJ每日对照，偏差>2%标分歧、>15%沿用前值+suspect（2026-09-29）'})
        cmp_txt = ''
        if compare and not compare.get('skipped'):
            cmp_txt = f" | 比对 Tushare {compare['tushareTotal']:.0f} vs 东财 {compare['emTotal']:.0f}（差{compare['diffPct']}%{' ⚠分歧' if compare['divergence'] else ' ✓一致'}）"
        elif compare:
            cmp_txt = ' | 比对：东财不可用，单源'
        print(f"  marginTrading: {update_time} 余额{latest['total']:.0f}亿 近5日{d5:+.0f}亿{cmp_txt}")
    except Exception as e:
        print(f"  Warning: fetch_margin_summary failed: {e}")


CONCENTRATION_FREQ = '交易日日更'
SOUTHBOUND_CONCENTRATION_NOTE = ('每交易日 nightly 检查并刷新最新可得港股通快照；源数据按交易日披露，'
                                 '可能有发布滞后，周末/假期沿用最近交易日；名称为港交所登记繁体原名')
FOREIGN_CONCENTRATION_NOTE = ('现有20只港股蓝筹跟踪池，非全市场排名；每交易日 nightly 检查最新CCASS快照，'
                              '比例=主流外资托管行合计持股/已发行股本；托管行持股≠最终外资实益持仓，'
                              '源数据可能延迟，断源沿用最近可得日期')


def _mark_concentration_last_good(data, key, base_note, reason):
    """仅给已接入日更的数据标记断源；旧的静态/手工数据不冒充新观测。"""
    ds = data.setdefault('dataSources', {}).get(key) or {}
    if ds.get('freq') == CONCENTRATION_FREQ and ds.get('lastUpdate'):
        ds['note'] = f"{base_note}；本次{reason}，沿用 {ds['lastUpdate']} 最近可得数据"


def _recent_open_dates(pro, trade_date, lookback_days=45):
    """项目交易日历优先，失败时至少排除周末；港交所额外假期由源空结果继续回退。"""
    end = datetime.strptime(trade_date, '%Y%m%d')
    start = end - timedelta(days=lookback_days)
    try:
        cal = pro.trade_cal(exchange='SSE', start_date=start.strftime('%Y%m%d'), end_date=trade_date)
        days = sorted(cal.loc[cal['is_open'].astype(int) == 1, 'cal_date'].astype(str).tolist())
        days = [d for d in days if d <= trade_date]
        if days:
            return days
    except Exception as e:
        print(f'  Warning: concentration trade calendar unavailable (weekday fallback): {e}')
    days = []
    for offset in range(lookback_days + 1):
        day = end - timedelta(days=offset)
        if day.weekday() < 5:
            days.append(day.strftime('%Y%m%d'))
    return sorted(days)


def _fetch_hk_hold_latest(pro, trade_date, max_backtrack=15):
    """取最近交易日 hk_hold；周末重复快照不得伪装成新交易日观测。"""
    open_days = _recent_open_dates(pro, trade_date)
    for d in list(reversed(open_days))[:max_backtrack]:
        time.sleep(API_DELAY)
        df = pro.hk_hold(trade_date=d)
        if df is not None and len(df):
            actual = d
            if 'trade_date' in df.columns:
                dates = df['trade_date'].dropna().astype(str).str.replace('-', '', regex=False)
                dates = dates[dates.str.fullmatch(r'\d{8}') & dates.isin(open_days)]
                if len(dates):
                    actual = dates.max()
            return actual, df
    raise ValueError('hk_hold empty')


def fetch_southbound_concentration(pro, trade_date, data):
    """南向持股集中度 TOP10；成功返回真实 as-of，失败保留 last-good。"""
    try:
        d, df = _fetch_hk_hold_latest(pro, trade_date)
        top = df.dropna(subset=['ratio']).sort_values('ratio', ascending=False).head(10)
        if not len(top):
            raise ValueError('hk_hold has no valid ratio')
        items = [{
            'name': r['name'], 'code': r['ts_code'],
            'ratio': f"{float(r['ratio']):.2f}%",
            'vol': int(r['vol']), 'concept': '—', 'sector': '—',
        } for _, r in top.iterrows()]
        data['southbound_concentration_top10'] = items
        ds = data.setdefault('dataSources', {}).setdefault('southbound_concentration_top10', {})
        ds.update({'source': 'Tushare hk_hold（港交所CCASS港股通持股）', 'freq': CONCENTRATION_FREQ,
                   'lastUpdate': f'{d[:4]}-{d[4:6]}-{d[6:]}',
                   'note': SOUTHBOUND_CONCENTRATION_NOTE})
        print(f"  southbound_concentration_top10: as of {d}, top {items[0]['name']} {items[0]['ratio']}")
        return d
    except Exception as e:
        _mark_concentration_last_good(data, 'southbound_concentration_top10',
                                      SOUTHBOUND_CONCENTRATION_NOTE, '获取失败')
        print(f"  Warning: fetch_southbound_concentration failed: {e}")
        return None


# ── CCASS 外资托管持股快照（2026-09-30 用户正式指令：外资栏目加港交所月底月初公布的外资加减仓动向）──
# 数据源考证结论（2026-09-30 本机实测）：
#   HKEX SDW（www3.hkexnews.hk/sdw/search/searchsdw.aspx）可机查——GET 取 __VIEWSTATE 后 POST 表单
#   （无需 __EVENTVALIDATION），返回全部 CCASS 参与者（托管行/券商）持股明细；历史≥12 个月可回补
#   （实测 2025/12/31、2026/03/31、2026/08/31 均通）；需 ~4s 间隔+退避，快速连发会被断连。
#   Tushare 无 CCASS 托管行接口（hk_hold=港股通内资南向，勿混）；akshare 无 CCASS 接口。
# 口径免责：CCASS 托管行持股≠纯外资最终持仓（nominee 混合账户，含该行全部客户），仅作参考口径。
CCASS_CACHE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'cache', 'ccass_history.json')
CCASS_SDW_URL = 'https://www3.hkexnews.hk/sdw/search/searchsdw.aspx'
CCASS_REQ_GAP = 4.0           # SDW 请求间隔（实测限流）
# 港股大市值蓝筹 20 只（配置化可改）
CCASS_STOCKS = [
    ('00700', '腾讯控股'), ('03690', '美团-W'), ('00005', '汇丰控股'), ('01299', '友邦保险'),
    ('00941', '中国移动'), ('00388', '香港交易所'), ('09988', '阿里巴巴-W'), ('01398', '工商银行'),
    ('00939', '建设银行'), ('02318', '中国平安'), ('01810', '小米集团-W'), ('01211', '比亚迪股份'),
    ('00857', '中国石油股份'), ('00883', '中国海洋石油'), ('02628', '中国人寿'), ('01088', '中国神华'),
    ('09618', '京东集团-SW'), ('09999', '网易-S'), ('09888', '百度集团-SW'), ('09633', '农夫山泉'),
]
# 外资托管行/券商名称关键词（大写包含匹配，覆盖主流外资行；名单可调）
CCASS_FOREIGN_KEYS = [
    'HONGKONG AND SHANGHAI BANKING', 'HSBC', 'CITIBANK', 'STANDARD CHARTERED',
    'JPMORGAN', 'J.P. MORGAN', 'MORGAN STANLEY', 'MERRILL LYNCH', 'UBS', 'GOLDMAN SACHS',
    'DEUTSCHE BANK', 'BNP PARIBAS', 'CREDIT SUISSE', 'NOMURA', 'BARCLAYS', 'MACQUARIE',
    'STATE STREET', 'INTERACTIVE BROKERS', 'BANK OF NEW YORK', 'CACEIS', 'CLEARSTREAM',
]
CCASS_SOUTHBOND_KEY = 'CHINA SECURITIES DEPOSITORY'   # 中国结算=港股通内资（对照项，不计入外资）


def _sdw_http(data=None, tries=3):
    """SDW GET/POST（gzip 兼容、限流退避）。失败返回 None。
    注意：GET 不得带 Content-Type/Referer，否则被 WAF 重定向到门户首页（2026-09-30 实测）。"""
    import ssl as _ssl
    ctx = _ssl.create_default_context(); ctx.check_hostname = False; ctx.verify_mode = _ssl.CERT_NONE
    for k in range(tries):
        try:
            headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'}
            if data is not None:
                headers['Content-Type'] = 'application/x-www-form-urlencoded'
                headers['Referer'] = CCASS_SDW_URL
            req = urllib.request.Request(CCASS_SDW_URL, data=data, headers=headers)
            with urllib.request.urlopen(req, timeout=40, context=ctx) as r:
                raw = r.read()
                if r.headers.get('Content-Encoding') == 'gzip':
                    import gzip as _gz, io as _io
                    raw = _gz.GzipFile(fileobj=_io.BytesIO(raw)).read()
                return raw.decode('utf-8', errors='ignore')
        except Exception as e:
            print(f'    sdw retry{k}: {type(e).__name__} {str(e)[:50]}')
            time.sleep(12 * (k + 1))
    return None


def _ccass_query(code5, date_dash, form):
    """查某股某日 CCASS 参与者持股 → (foreign, south, n_participants)；失败/非交易日返回 None。
    form=(vs, vg) 可跨查询复用；返回 None 时调用方应刷新表单重试一次。"""
    import urllib.parse
    payload = {
        '__EVENTTARGET': '', '__EVENTARGUMENT': '', '__VIEWSTATE': form[0], '__VIEWSTATEGENERATOR': form[1],
        'today': datetime.now().strftime('%Y%m%d'), 'sortBy': 'shareholding', 'sortDirection': 'desc',
        'alertMsg': '', 'txtShareholdingDate': date_dash, 'txtStockCode': code5,
        'txtStockName': '', 'txtParticipantID': '', 'txtParticipantName': '',
        'txtShareholdingName': '', 'btnSearch': 'Search',
    }
    h = _sdw_http(data=urllib.parse.urlencode(payload).encode())
    if not h:
        return None
    trs = re.findall(r'<tr>\s*<td class="col-participant-id">([\s\S]*?)</tr>', h)
    rows = []
    for t in trs:
        m = re.search(r'col-participant-name[\s\S]*?mobile-list-body">([^<]*)</div>', t)
        s = re.search(r'col-shareholding [\s\S]*?mobile-list-body">([^<]*)</div>', t)
        if m and s:
            try:
                rows.append((m.group(1).strip(), int(s.group(1).replace(',', ''))))
            except ValueError:
                pass
    if not rows:
        return None   # 非交易日/日期超限/被限流
    foreign = sum(s for n, s in rows if any(k in n.upper() for k in CCASS_FOREIGN_KEYS))
    south = sum(s for n, s in rows if CCASS_SOUTHBOND_KEY in n.upper())
    issued = re.search(r'<div class="summary-header">\s*Total number of Issued Shares/Warrants/Units[\s\S]*?'
                       r'<div class="summary-value">([\d,]+)</div>', h)
    return {'foreign': foreign, 'south': south, 'nPart': len(rows),
            'totalIssued': int(issued.group(1).replace(',', '')) if issued else None}


def _ccass_get_form():
    h = _sdw_http()
    if not h:
        return None
    vs = re.search(r'__VIEWSTATE[^>]*value="([^"]*)"', h)
    vg = re.search(r'__VIEWSTATEGENERATOR[^>]*value="([^"]*)"', h)
    return (vs.group(1), vg.group(1)) if vs and vg else None


def fetch_ccass_foreign(pro, trade_date, data, backfill_dates=None):
    """CCASS 外资托管持股月末快照（月底/月初双触发 + 首次回补）。

    触发：trade_date 为当月最后一个交易日→快照=当日；为当月第一个交易日→快照=上月末（兜底月末失败）。
    backfill_dates（一次性本地回填用）：给定 ['2025-12-31', ...] 直接抓这些日期。
    快照数据入 ccass_history.json 滚动持久（随 workflow 回写）；SDW 不可达→本月快照缺失标注，
    绝不影响 nightly 主流程。展示块 data['ccassForeign']=最新月末 vs 上月末 环比。
    """
    cache = _load_json_cache(CCASS_CACHE_PATH, {})
    snaps = cache.setdefault('snapshots', {})

    def _hk_trade_dates(ym):
        """A股历近似当月起止（港股历差异由 SDW 空结果兜底）。"""
        try:
            cal = pro.trade_cal(exchange='SSE', start_date=f'{ym}01',
                                end_date=f'{ym}31', is_open='1')
            return sorted(cal['cal_date'].tolist())
        except Exception:
            return []

    targets = []
    if backfill_dates:
        targets = [d for d in backfill_dates if len(snaps.get(d) or {}) < len(CCASS_STOCKS)]
    else:
        days_cur = _hk_trade_dates(trade_date[:6])
        if days_cur:
            if trade_date == days_cur[-1]:      # 月末交易日
                targets = [f'{trade_date[:4]}-{trade_date[4:6]}-{trade_date[6:]}']
            elif trade_date == days_cur[0]:     # 月初交易日→补上月末
                prev = (datetime.strptime(trade_date, '%Y%m%d').replace(day=1) - timedelta(days=1))
                pd_days = _hk_trade_dates(prev.strftime('%Y%m'))
                if pd_days:
                    t = pd_days[-1]
                    t_iso = f'{t[:4]}-{t[4:6]}-{t[6:]}'
                    targets = [t_iso] if len(snaps.get(t_iso) or {}) < len(CCASS_STOCKS) else []
        targets = [t for t in targets if len(snaps.get(t) or {}) < len(CCASS_STOCKS)]

    fetched, failed = 0, 0
    if targets:
        form = _ccass_get_form()
        for tgt in targets:
            dd = tgt.replace('-', '/')
            snap = snaps.setdefault(tgt, {})   # 部分完成可续：只补缺的股票
            for code5, name in CCASS_STOCKS:
                if code5 in snap:
                    continue
                time.sleep(CCASS_REQ_GAP)
                r = _ccass_query(code5, dd, form) if form else None
                if r is None and form:   # 可能是 viewstate 过期：刷新表单重试一次
                    form = _ccass_get_form() or form
                    time.sleep(CCASS_REQ_GAP)
                    r = _ccass_query(code5, dd, form)
                if r is None:
                    failed += 1
                    continue
                r['name'] = name
                snap[code5] = r
                fetched += 1
                _save_json_cache(CCASS_CACHE_PATH, cache)   # 逐股落盘（SDW 慢，防超时中断丢失）
            if snap:
                print(f'  ccass: {tgt} 快照 {len(snap)}/{len(CCASS_STOCKS)} 只入缓存')
            else:
                print(f'  ccass: {tgt} 全部失败（SDW 不可达/非交易日），本月快照缺失')
        cache['note'] = ('CCASS 托管持股快照（HKEX SDW 机查，2026-09-30 上线）：每月最后/第一个交易日双触发；'
                         'foreign=外资托管行合计（汇丰/花旗/渣打/摩根大通/摩根士丹利/美林/瑞银/高盛等关键词匹配），'
                         'south=中国结算（港股通内资，对照项）。口径免责：托管行持股≠纯外资最终持仓'
                         '（nominee 混合账户含该行全部客户），仅作参考口径。')
        _save_json_cache(CCASS_CACHE_PATH, cache)

    # ── 展示块：最新月末 vs 上月末 环比（无论本月是否触发都重建）──
    try:
        dates = sorted(snaps)
        if not dates:
            data['ccassForeign'] = {'asOf': None, 'items': [], 'topUp': [], 'topDown': [],
                                    'missing': True,
                                    'note': 'CCASS 快照缓存为空（SDW 不可达待积累）'}
            return
        latest, prev = dates[-1], dates[-2] if len(dates) >= 2 else None
        items = []
        for code5, name in CCASS_STOCKS:
            cur = snaps[latest].get(code5)
            if not cur:
                continue
            pv = (snaps.get(prev) or {}).get(code5) if prev else None
            chg = cur['foreign'] - pv['foreign'] if pv else None
            chg_pct = round(chg / pv['foreign'] * 100, 2) if pv and pv['foreign'] else None
            items.append({'code': code5, 'name': name,
                          'foreign': cur['foreign'], 'south': cur['south'],
                          'chg': chg, 'chgPct': chg_pct,
                          'southChg': (cur['south'] - pv['south']) if pv else None})
        ranked = sorted((i for i in items if i['chg'] is not None), key=lambda x: -x['chg'])
        data['ccassForeign'] = {
            'asOf': latest, 'prevAsOf': prev,
            'items': items,
            'topUp': ranked[:5], 'topDown': ranked[-5:][::-1] if ranked else [],
            'missing': bool(targets and fetched == 0),
            'note': ('外资托管行合计持股（HKEX CCASS/SDW 月末快照）；环比=最新月末 vs 上月末。'
                     '口径免责：托管行持股≠纯外资最终持仓（nominee 混合账户），港股通内资单列对照，仅作参考。'),
        }
        print(f"  ccassForeign: asOf {latest}（vs {prev}），{len(items)} 只"
              + (f"，增持居首 {ranked[0]['name']}" if ranked else ''))
    except Exception as e:
        print(f"  Warning: ccassForeign display failed: {e}")


def fetch_foreign_concentration(pro, trade_date, data, preferred_date=None):
    """外资托管持股集中度 TOP10（现有20只蓝筹池，每日检查最新完整CCASS快照）。

    与月末 ccassForeign 共用 SDW 链路及 ccass_history.json，但使用 concentrationSnapshots
    独立命名空间，避免改变月末卡的快照选择和环比口径。只有20只全部有效才发布新榜单；
    断源或部分快照不完整时保留 last-good 和其真实 as-of。
    """
    try:
        cache = _load_json_cache(CCASS_CACHE_PATH, {})
        daily = cache.setdefault('concentrationSnapshots', {})
        start = preferred_date or trade_date
        start_iso = f'{start[:4]}-{start[4:6]}-{start[6:]}'

        def valid(code5, row):
            return bool(row and row.get('totalIssued') and int(row['totalIssued']) > 0
                        and row.get('foreign') is not None)

        def complete(iso):
            snap = daily.get(iso) or {}
            return all(valid(code5, snap.get(code5)) for code5, _ in CCASS_STOCKS)

        completed = None
        form = None
        for offset in range(10):
            day = datetime.strptime(start, '%Y%m%d') - timedelta(days=offset)
            d = day.strftime('%Y%m%d')
            iso = f'{d[:4]}-{d[4:6]}-{d[6:]}'
            if iso > start_iso:
                continue
            if complete(iso):
                completed = iso
                break
            if form is None:
                form = _ccass_get_form()
                if not form:
                    raise ValueError('SDW form unavailable')
            snap = daily.setdefault(iso, {})
            dd = iso.replace('-', '/')
            fetched = 0
            misses = 0
            retried_form = False
            for code5, name in CCASS_STOCKS:
                if valid(code5, snap.get(code5)):
                    continue
                time.sleep(CCASS_REQ_GAP)
                r = _ccass_query(code5, dd, form)
                if r is None and not retried_form:
                    retried_form = True
                    form = _ccass_get_form() or form
                    time.sleep(CCASS_REQ_GAP)
                    r = _ccass_query(code5, dd, form)
                if not valid(code5, r):
                    misses += 1
                    if misses >= 3:
                        raise ValueError('SDW连续3只查询失败，本次停止并沿用last-good')
                    continue
                misses = 0
                r['name'] = name
                snap[code5] = r
                fetched += 1
                _save_json_cache(CCASS_CACHE_PATH, cache)
            if complete(iso):
                completed = iso
                break
            if snap:
                print(f'  foreign_concentration_top10: {iso} 快照不完整 '
                      f'({sum(valid(c, snap.get(c)) for c, _ in CCASS_STOCKS)}/{len(CCASS_STOCKS)})，保留 last-good')
                break
            daily.pop(iso, None)
            print(f'  foreign_concentration_top10: {iso} 无可用快照，尝试前一日期')
            if fetched == 0:
                continue

        if not completed:
            candidates = [iso for iso in daily if iso <= start_iso and complete(iso)]
            completed = max(candidates) if candidates else None
        if not completed:
            raise ValueError('no complete CCASS concentration snapshot')

        previous = {item.get('code'): item for item in data.get('foreign_concentration_top10') or []}
        ranked = []
        for code5, name in CCASS_STOCKS:
            cur = daily[completed][code5]
            ratio = float(cur['foreign']) / int(cur['totalIssued']) * 100
            old = previous.get(f'{code5}.HK') or {}
            ranked.append((ratio, {
                'name': cur.get('name') or name, 'code': f'{code5}.HK',
                'ratio': f'{ratio:.2f}%', 'institution': '主流外资托管行合计',
                'concept': old.get('concept') or '—', 'sector': old.get('sector') or '—',
            }))
        items = [item for _, item in sorted(ranked, key=lambda row: row[0], reverse=True)[:10]]
        if len(items) != min(10, len(CCASS_STOCKS)):
            raise ValueError('incomplete foreign concentration ranking')
        data['foreign_concentration_top10'] = items
        ds = data.setdefault('dataSources', {}).setdefault('foreign_concentration_top10', {})
        ds.update({'source': 'HKEX CCASS/SDW + 项目外资托管行名单', 'freq': CONCENTRATION_FREQ,
                   'lastUpdate': completed, 'note': FOREIGN_CONCENTRATION_NOTE})
        cache['concentrationNote'] = ('concentrationSnapshots 为现有20只蓝筹池的交易日检查缓存；'
                                      '与 snapshots 月末卡缓存分离；仅完整快照可发布。')
        _save_json_cache(CCASS_CACHE_PATH, cache)
        print(f"  foreign_concentration_top10: as of {completed}, top {items[0]['name']} {items[0]['ratio']}")
        return completed
    except Exception as e:
        _mark_concentration_last_good(data, 'foreign_concentration_top10',
                                      FOREIGN_CONCENTRATION_NOTE, '获取失败或快照不完整')
        print(f"  Warning: fetch_foreign_concentration failed: {e}")
        return None


# ── DI 权益披露：外资大机构增减仓（2026-09-30 用户指令：雪球爬港交所公告→考证后改披露易直连）──
# 数据源考证结论（2026-09-30 本机实测）：
#   雪球港股公告 f10 接口 404、notice/hk/list 403（openresty 封 IP），不可用；
#   披露易 DI 门户 di.hkex.com.hk 可机查：GET NSSrchDate.aspx 取 VIEWSTATE（含 __EVENTVALIDATION）
#   → POST cmdSearchSS（大股东申报）+ 日期下拉 → NSNoticeSSDateList.aspx 分页列表（50 条/页，
#   pg=N GET 翻页），字段含 申报号/事件日/上市公司/申报人/代码/涉及股数/价格/变动后持股/变动后比例；
#   详情页 NSForm2.aspx?fn=<ref> 有股票代码（lblDStockCode）。服务器慢（~9s/次），需 4s 间隔+退避。
#   代码语义（官方 NSStdCode.aspx）：前两位 10=首次≥5%(新进)、11=增持、12=减持、13=权益性质变化
#   （1311/1313=借出、1312/1314=召回借券，非买卖）、14=淡仓增、15=淡仓减、16=借贷池、17=其他
#   （1704=清仓退出）。后缀 (L)=好仓/(S)=淡仓。
# 口径免责：仅持股跨越 5% 整数关口才强制申报（非全量持仓变动），申报滞后≤3 个交易日；
#   13xx 为借券/质押等性质变化并非买卖。Actions 出口 IP 可达性未实测，失败只标缺失不断流。
DI_CACHE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'cache', 'di_notices.json')
DI_BASE = 'https://di.hkex.com.hk/di'
DI_REQ_GAP = 4.0            # di.hkex 请求间隔（实测服务器慢+会断连）
DI_WINDOW_DAYS = 7          # nightly 回看窗口（周末/漏跑兜底，按申报号去重）
DI_DISPLAY_DAYS = 30        # 前端展示窗口
DI_MAX_PAGES = 60           # 单次分页上限（防失控）
DI_CACHE_KEEP_DAYS = 90     # 缓存滚动保留天数（展示窗口 30 天，多留余量防膨胀：实测 ~80 条/交易日）

# 外资大机构白名单：(规范名, [匹配式])；英文用 \b 词边界正则，中文用子串。名单可调。
DI_FOREIGN_INSTITUTIONS = [
    ('BlackRock 贝莱德',       [r'\bblackrock\b', '贝莱德']),
    ('Vanguard 先锋领航',      [r'\bvanguard\b', '先锋领航', '先锋集团']),
    ('JPMorgan 摩根大通',      [r'\bjpmorgan\b', r'j\.?\s*p\.?\s*morgan', '摩根大通']),
    ('Morgan Stanley 摩根士丹利', [r'\bmorgan stanley\b', '摩根士丹利', '大摩']),
    ('Norges Bank 挪威央行',   [r'\bnorges bank\b', '挪威央行']),
    ('GIC 新加坡政府投资',     [r'\bgic\b', '新加坡政府投资']),
    ('Temasek 淡马锡',         [r'\btemasek\b', '淡马锡']),
    ('Capital Group 资本集团', [r'\bcapital group\b', '资本集团']),
    ('Fidelity 富达',          [r'\bfmr\b', r'\bfil limited\b', r'\bfidelity\b', '富达']),
    ('State Street 道富',      [r'\bstate street\b', '道富']),
    ('Goldman Sachs 高盛',     [r'\bgoldman sachs\b', '高盛']),
    ('UBS 瑞银',               [r'\bubs\b', '瑞银']),
    ('Citigroup 花旗',         [r'\bcitigroup\b', r'\bcitibank\b', r'\bciticorp\b', '花旗']),
    ('HSBC 汇丰',              [r'\bhsbc\b', r'hongkong and shanghai banking', '汇丰']),
    ('Schroders 施罗德',       [r'\bschroder', '施罗德']),
    ('Allianz 安联',           [r'\ballianz\b', '安联']),
    ('T. Rowe Price 普信',     [r't\.?\s*rowe\s*price', '普信']),
    ('Invesco 景顺',           [r'\binvesco\b', '景顺']),
    ('Amundi 东方汇理',        [r'\bamundi\b', '东方汇理']),
    ('Wellington 威灵顿',      [r'\bwellington\b', '威灵顿']),
    ('Baillie Gifford 柏基',   [r'\bbaillie gifford\b', '柏基']),
    ('Macquarie 麦格理',       [r'\bmacquarie\b', '麦格理']),
    ('Nomura 野村',            [r'\bnomura\b', '野村']),
    ('Daiwa 大和',             [r'\bdaiwa\b', '大和证券']),
    ('Mizuho 瑞穗',            [r'\bmizuho\b', '瑞穗']),
    ('Mitsubishi UFJ 三菱UFJ', [r'\bmitsubishi\b', '三菱']),
    ('Sumitomo Mitsui 三井住友', [r'\bsumitomo\b', '三井住友']),
    ('Northern Trust 北方信托', [r'\bnorthern trust\b', '北方信托']),
    ('Legal & General 励正',   [r'\blegal\s*&\s*general\b', r'\blegal and general\b', '励正']),
    ('Pictet 百达',            [r'\bpictet\b', '百达']),
    ('BNP Paribas 法巴',       [r'\bbnp paribas\b', '法国巴黎银行']),
    ('Deutsche Bank 德银',     [r'\bdeutsche bank\b', '德意志银行']),
    ('Barclays 巴克莱',        [r'\bbarclays\b', '巴克莱']),
    ('Standard Chartered 渣打', [r'\bstandard chartered\b', '渣打']),
    ('Manulife 宏利',          [r'\bmanulife\b', '宏利']),
    ('Prudential 保诚',        [r'\bprudential\b', '保诚']),
    ('abrdn 安本',             [r'\babrdn\b', r'\baberdeen\b', '安本']),
    ('Franklin Templeton 富兰克林', [r'\bfranklin\b', '富兰克林']),
    ('Qatar Investment 卡塔尔', [r'\bqatar\b', '卡塔尔投资']),
    ('ADIA 阿布扎比投资局',    [r'\babu dhabi\b', '阿布扎比']),
]
# 申报代码前两位 → 方向（官方 NSStdCode 语义）
DI_DIRECTION_MAP = {'10': '新进', '11': '增持', '12': '减持', '13': '性质变化',
                    '14': '淡仓增', '15': '淡仓减', '16': '借贷池', '17': '其他'}


def _di_match_institution(holder_name):
    """申报人名匹配外资白名单 → 规范名；不匹配返回 None。"""
    low = holder_name.lower()
    for canon, keys in DI_FOREIGN_INSTITUTIONS:
        for k in keys:
            if k.startswith('\\') or '\\b' in k or '\\s' in k or '.' in k:
                if re.search(k, low):
                    return canon
            elif k.lower() in low:
                return canon
    return None


def _di_direction(code_str):
    """'1201(L)' → (方向, 好仓/淡仓)。"""
    m = re.match(r'(\d{4,5})\s*\(([LS])\)', code_str)
    if not m:
        return '其他', ''
    num, pos = m.group(1), m.group(2)
    if num == '1704':
        return '清仓退出', pos
    return DI_DIRECTION_MAP.get(num[:2], '其他'), pos


# ── 港股英文名→中文简称映射（2026-09-30 用户指令：权益披露卡片标的中文化）──
# Tushare hk_basic 一次性全量拉取（enname+name），规范化英文名做 key 落 hk_names.json 持久缓存
# （随 workflow 回写，>30 天自动刷新，1 次调用）。翻译在展示块构建时进行——缓存里查不到的
# 标的保留英文名并计数，映射表日后补全后 nightly 自动补译（不改 notices 历史缓存）。
HK_NAMES_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'cache', 'hk_names.json')
HK_NAMES_REFRESH_DAYS = 30


def _hk_norm_name(s):
    """港股公司英文名规范化（双向同规则，DI 列表名 ↔ hk_basic enname）。"""
    from html import unescape as _unesc
    s = _unesc(s or '').upper()
    s = re.sub(r"(\s*-\s*(?:H SHARES|SW|W2?|SB|B|S|P))\s*$", '', s)   # 类别后缀
    s = re.sub(r"(\s*-\s*(?:H SHARES|SW|W2?|SB|B|S|P))\s*$", '', s)   # 双重后缀（如 "- B - H Shares"）
    s = re.sub(r"['\u2019]", '', s)
    s = re.sub(r'\bCOMPANY\b', 'CO', s)
    s = re.sub(r'\bLIMITED\b', 'LTD', s)
    s = re.sub(r'\bINTERNATIONAL\b', 'INTL', s)
    s = re.sub(r'\bCORPORATION\b', 'CORP', s)
    s = re.sub(r'\bHOLDINGS\b', 'HLDG', s)
    return re.sub(r'[^A-Z0-9]', '', s)


def _hk_names_map(pro):
    """加载/刷新港股名称映射 → {normKey: {code, cn}}；失败返回现有缓存或 {}。"""
    cache = _load_json_cache(HK_NAMES_PATH, {})
    mp = cache.get('map') or {}
    refreshed = cache.get('refreshedAt') or ''
    stale = True
    if refreshed:
        try:
            stale = (datetime.now() - datetime.strptime(refreshed, '%Y-%m-%d')).days > HK_NAMES_REFRESH_DAYS
        except ValueError:
            stale = True
    if (not mp or stale) and pro is not None:
        try:
            time.sleep(API_DELAY)
            df = pro.hk_basic(list_status='L', fields='ts_code,name,enname')
            new_mp = {}
            for _, r in df.iterrows():
                k = _hk_norm_name(r.get('enname'))
                if k and r.get('name'):
                    new_mp[k] = {'code': str(r['ts_code'])[:5], 'cn': r['name']}
            if len(new_mp) > 1000:
                cache = {'map': new_mp, 'refreshedAt': datetime.now().strftime('%Y-%m-%d'),
                         'note': 'Tushare hk_basic 英文名→中文简称映射（key=规范化英文名），权益披露标的中文化用'}
                _save_json_cache(HK_NAMES_PATH, cache)
                print(f'  hk_names: 映射表刷新 {len(new_mp)} 条')
                return new_mp
        except Exception as e:
            print(f'  Warning: hk_basic 刷新失败（用旧缓存）: {e}')
    return mp


def _di_session():
    s = requests.Session()
    s.headers.update({'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
                                    'AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'})
    return s


def _di_req(fn, tries=3):
    """di.hkex 请求带退避（服务器慢，偶发断连/超时）。"""
    for k in range(tries):
        try:
            return fn()
        except Exception as e:
            print(f'    di retry{k}: {type(e).__name__} {str(e)[:50]}')
            time.sleep(12 * (k + 1))
    return None


def _di_search_form(s):
    """GET 按日期搜索表单 → (vs, vsg, ev)；失败 None。"""
    r = _di_req(lambda: s.get(f'{DI_BASE}/NSSrchDate.aspx?src=MAIN&lang=EN&g_lang=en',
                              timeout=(20, 60)))
    if r is None or r.status_code != 200:
        return None
    h = r.text
    vs = re.search(r'__VIEWSTATE" value="([^"]*)"', h)
    vg = re.search(r'__VIEWSTATEGENERATOR" value="([^"]*)"', h)
    ev = re.search(r'__EVENTVALIDATION" value="([^"]*)"', h)
    return (vs.group(1), vg.group(1), ev.group(1)) if vs and vg and ev else None


def _di_parse_list(html):
    """解析大股东申报列表页 → [row dict]（不过滤白名单）。"""
    from html import unescape as _unesc
    rows = []
    for tr in re.findall(r'<tr[^>]*>[\s\S]*?</tr>', html):
        cells = re.findall(r'<td[^>]*>([\s\S]*?)</td>', tr)
        if len(cells) < 9:
            continue
        clean = [_unesc(re.sub(r'\s+', ' ', re.sub(r'<[^>]+>', '', c))).replace('\xa0', '').strip()
                 for c in cells]   # 2026-09-30 修复：HTML 实体（&#39;/&amp;）要反转义，否则英文名匹配失败
        ref = clean[0]
        if not re.match(r'^[A-Z]{2}\d{8}[A-Z]\d{5}$', ref):
            continue
        dm = re.match(r'(\d{2})/(\d{2})/(\d{4})', clean[1])
        if not dm:
            continue
        iso = f'{dm.group(3)}-{dm.group(2)}-{dm.group(1)}'
        direction, pos = _di_direction(clean[4])

        def _num(x):
            m2 = re.match(r'([\d,]+)', x)   # '5,515,000(L)' → 5515000；空/&nbsp; → None
            return int(m2.group(1).replace(',', '')) if m2 else None

        pm = re.search(r'([\d.]+)%?', clean[8])
        rows.append({
            'ref': ref, 'date': iso, 'corp': clean[2], 'holder': clean[3],
            'code': clean[4], 'direction': direction, 'pos': pos,
            'shares': _num(clean[5]),
            'price': clean[6] or None,
            'resultShares': _num(clean[7]),
            'resultPct': float(pm.group(1)) if pm else None,
            'url': f'{DI_BASE}/NSForm2.aspx?fn={ref}&lang=EN',
        })
    return rows


def fetch_di_foreign(pro, trade_date, data, backfill_days=None):
    """外资大机构权益披露（大股东申报）增量抓取 + 展示块。

    nightly：搜 [trade_date-7d, trade_date] 窗口，按申报号去重增量入 di_notices.json；
    backfill_days（一次性本地回填）：搜 [trade_date-Nd, trade_date]。
    分页早停：整页申报号全部已在缓存→停止翻页（窗口内旧页重复扫描）。
    展示块 data['diForeign']=近 30 天白名单申报（日期倒序，封顶 80 条）+ 机构活跃度榜。
    """
    notices_cache = _load_json_cache(DI_CACHE_PATH, {})
    notices = notices_cache.setdefault('notices', {})

    end_dt = datetime.strptime(trade_date, '%Y%m%d')
    days = backfill_days if backfill_days else DI_WINDOW_DAYS
    start_dt = end_dt - timedelta(days=days - 1)

    fetched, dup_stop = 0, False
    s = _di_session()
    form = _di_search_form(s)
    if not form:
        print('  di: 搜索表单获取失败（di.hkex 不可达），本期跳过')
    else:
        payload = {
            '__EVENTTARGET': '', '__EVENTARGUMENT': '',
            '__VIEWSTATE': form[0], '__VIEWSTATEGENERATOR': form[1], '__EVENTVALIDATION': form[2],
            'reCaptchaSS': '', 'reCaptchaDir': '', 'reCaptchaAllForm': '',
            'ddlStartDateDD': start_dt.strftime('%d'), 'ddlStartDateMM': start_dt.strftime('%m'),
            'ddlStartDateYYYY': start_dt.strftime('%Y'),
            'ddlEndDateDD': end_dt.strftime('%d'), 'ddlEndDateMM': end_dt.strftime('%m'),
            'ddlEndDateYYYY': end_dt.strftime('%Y'),
            'cmdSearchSS': 'Search Substantial Shareholder Notice',
        }
        time.sleep(DI_REQ_GAP)
        r = _di_req(lambda: s.post(f'{DI_BASE}/NSSrchDate.aspx?src=MAIN&lang=EN&g_lang=en',
                                   data=payload, timeout=(20, 120),
                                   headers={'Referer': f'{DI_BASE}/NSSrchDate.aspx?src=MAIN&lang=EN&g_lang=en'}))
        if r is None or 'NSNoticeSSDateList' not in r.url:
            print('  di: 搜索 POST 失败，本期跳过')
        else:
            list_url = r.url.replace('&', '&')  # 结果页 URL（含 scsd/sced），翻页加 &pg=N
            html = r.text
            # 总记录数 → 计算总页数（非末页也可能 <50 行：部分行结构不符被解析跳过，
            # 不能用 len<50 判末页，2026-09-30 回补时曾因此截断漏数据）
            tm = re.search(r'Total records[^0-9]*(\d+)', re.sub(r'<[^>]+>', ' ', html))
            total_rec = int(tm.group(1)) if tm else 0
            max_pg = min(DI_MAX_PAGES, (total_rec + 49) // 50) if total_rec else DI_MAX_PAGES
            for pg in range(1, max_pg + 1):
                if pg > 1:
                    time.sleep(DI_REQ_GAP)
                    sep = '&' if '?' in list_url else '?'
                    rr = _di_req(lambda pg=pg: s.get(f'{list_url}{sep}pg={pg}', timeout=(20, 90)))
                    if rr is None or rr.status_code != 200:
                        break
                    html = rr.text
                rows = _di_parse_list(html)
                if not rows:
                    break
                new_on_page = 0
                for row in rows:
                    if row['ref'] in notices:
                        continue
                    inst = _di_match_institution(row['holder'])
                    if not inst:
                        continue
                    row['inst'] = inst
                    notices[row['ref']] = row
                    fetched += 1
                    new_on_page += 1
                if all(row['ref'] in notices for row in rows):
                    dup_stop = True   # 整页都是旧数据 → 提前停止
                    break
                if new_on_page:
                    _save_json_cache(DI_CACHE_PATH, notices_cache)   # 逐页落盘（服务器慢，防中断丢失）
            notices_cache['note'] = ('港交所权益披露（披露易 DI，大股东 Form 1/2 申报，2026-09-30 上线）：'
                                     '外资大机构白名单命中才入缓存；direction 由官方申报代码映射'
                                     '（10=新进 11=增持 12=减持 13=性质变化[借券/质押等非买卖] '
                                     '14/15=淡仓增减 1704=清仓）。口径：仅持股跨越 5% 整数关口才强制申报，'
                                     '滞后≤3 个交易日，非全量持仓变动。')
            _save_json_cache(DI_CACHE_PATH, notices_cache)
            print(f'  di: 窗口 {start_dt:%Y-%m-%d}~{end_dt:%Y-%m-%d} 新增 {fetched} 条'
                  + ('（早停去重）' if dup_stop else ''))

    # 滚动裁剪旧缓存
    cutoff = (end_dt - timedelta(days=DI_CACHE_KEEP_DAYS)).strftime('%Y-%m-%d')
    stale = [k for k, v in notices.items() if (v.get('date') or '') < cutoff]
    for k in stale:
        notices.pop(k, None)
    if stale:
        _save_json_cache(DI_CACHE_PATH, notices_cache)

    # ── 展示块：近 30 天白名单申报（无论本期是否抓到都重建）──
    try:
        win_start = (end_dt - timedelta(days=DI_DISPLAY_DAYS - 1)).strftime('%Y-%m-%d')
        win_items = sorted((v for v in notices.values() if (v.get('date') or '') >= win_start),
                           key=lambda x: (x['date'], x['ref']), reverse=True)
        inst_stat = {}
        for it in win_items:   # 统计用窗口全量（不受列表封顶影响）
            st = inst_stat.setdefault(it.get('inst') or it['holder'], {'n': 0, 'up': 0, 'down': 0})
            st['n'] += 1
            if it['direction'] in ('新进', '增持'):
                st['up'] += 1
            elif it['direction'] in ('减持', '清仓退出'):
                st['down'] += 1
        items = win_items[:80]   # 前端列表封顶 80 条
        # ── 标的中文化：英文名→中文简称(代码)（hk_names 映射，展示时翻译自动补译；查不到保留英文）──
        hk_mp = _hk_names_map(pro)
        unmatched = 0
        for it in items:
            hit = hk_mp.get(_hk_norm_name(it.get('corp')))
            if hit:
                it['corpCn'] = hit['cn']
                it['stockCode'] = hit['code']
            else:
                it['corpCn'] = None
                it['stockCode'] = None
                unmatched += 1
            # ── 涉及股数占该机构持仓比例（2026-09-30 用户指令）──
            # DI 列表页无"变动前持股"字段（详情 Form 才有，逐条抓太贵）→ 按方向反推：
            # 增持 before=resultShares-shares；减持 before=resultShares+shares；
            # 新进无分母→标签'新进建仓'；清仓→'清仓退出'；性质变化/淡仓/借贷池非买卖→None。
            # 反推口径：假设涉及股数全部计入好仓变动（11x/12x 成立），近似值。
            sh, rs = it.get('shares'), it.get('resultShares')
            d = it.get('direction')
            it['pctOfHolding'] = None
            it['pctOfTotal'] = None
            it['holdingNote'] = None
            if d == '新进':
                it['holdingNote'] = '新进建仓'
            elif d == '清仓退出':
                it['holdingNote'] = '清仓退出'
            elif d in ('增持', '减持') and sh and rs is not None:
                before = (rs - sh) if d == '增持' else (rs + sh)
                if before > 0:
                    p = round(sh / before * 100, 2)
                    it['pctOfHolding'] = p if d == '增持' else -p
            # 占总股本比例（便宜顺算：总股本=resultShares/resultPct）
            if sh and rs and it.get('resultPct'):
                total_sh = rs / (it['resultPct'] / 100.0)
                if total_sh > 0:
                    it['pctOfTotal'] = round(sh / total_sh * 100, 3)
        top_inst = sorted(({'name': k, **v} for k, v in inst_stat.items()),
                          key=lambda x: -x['n'])[:8]
        data['diForeign'] = {
            'asOf': end_dt.strftime('%Y-%m-%d'),
            'windowDays': DI_DISPLAY_DAYS,
            'items': items,
            'topInst': top_inst,
            'total': len(win_items),
            'unmatched': unmatched,
            'missing': not items,
            'note': ('港交所权益披露（大股东申报）：仅持股跨越 5% 整数关口才强制申报，非全量持仓变动；'
                     '申报滞后≤3 个交易日；「性质变化」多为借券/质押等非买卖操作；'
                     '淡仓(S)=做空方向。机构名单为主流外资白名单，不代表全部外资。'),
        }
        print(f"  diForeign: 近{DI_DISPLAY_DAYS}天 {len(win_items)} 条（展示 {len(items)}）"
              + (f"，最活跃 {top_inst[0]['name']}×{top_inst[0]['n']}" if top_inst else ''))
    except Exception as e:
        print(f"  Warning: diForeign display failed: {e}")


# fetch_leverage_concentration 已删除（2026-10-01 死字段清理：杠杆控盘卡下线，函数只喂该卡）
# 中证行业指数系列（细分指数每日点评）
# 实测（2026-07，当前 token）：000929/000930/000931/000936/000937 及其深市镜像
# 399929/399930/399931/399936/399937 在 index_daily 均无数据（需更高积分），
# 因此这 5 个板块按顺序回退到覆盖相同行业的其它指数：
#   材料 → 000987.SH 全指材料；工业 → 399383.SZ 中证1000工业；
#   可选 → 000989.SH 全指可选；电信 → 801770.SI 申万通信；公用 → 801160.SI 申万公用事业
# 若 token 升级积分，原 0009xx 代码会自动优先生效。
SECTOR_INDICES = [
    {'codes': ['000928.SH'], 'name': '中证能源'},
    {'codes': ['000929.SH', '000987.SH'], 'name': '中证材料'},
    {'codes': ['000930.SH', '399383.SZ'], 'name': '中证工业'},
    {'codes': ['000931.SH', '000989.SH'], 'name': '中证可选'},
    {'codes': ['000932.SH'], 'name': '中证消费'},
    {'codes': ['000933.SH'], 'name': '中证医药'},
    {'codes': ['000934.SH'], 'name': '中证金融'},
    {'codes': ['000935.SH'], 'name': '中证信息'},
    {'codes': ['000936.SH', '801770.SI'], 'name': '中证电信'},
    {'codes': ['000937.SH', '801160.SI'], 'name': '中证公用'},
]

# 风格归类：用于总评"市场风格偏成长/偏防御"
_GROWTH_SECTORS = {'中证信息', '中证电信', '中证工业', '中证可选'}
_DEFENSIVE_SECTORS = {'中证医药', '中证消费', '中证公用', '中证能源'}


def fetch_sector_commentary(pro, trade_date):
    """拉取中证行业指数近约 6 个交易日行情，自动生成中文简评。

    index_daily 批量 ts_code 实测返回空，逐只查询。
    每条: {code, name, pctChg, close, comment, tone('up'/'down'/'flat')}
    """
    start = (datetime.strptime(trade_date, '%Y%m%d') - timedelta(days=12)).strftime('%Y%m%d')
    entries = []
    for sector in SECTOR_INDICES:
        df = None
        used_code = None
        for tc in sector['codes']:
            try:
                time.sleep(API_DELAY)
                d = pro.index_daily(ts_code=tc, start_date=start, end_date=trade_date)
                if len(d) > 0:
                    df = d
                    used_code = tc
                    break
            except Exception as e:
                print(f"  Warning: Failed to fetch sector index {tc}: {e}")
        if df is None:
            print(f"  Warning: No data for {sector['name']} ({'/'.join(sector['codes'])})")
            continue
        try:
            df = df.sort_values('trade_date').reset_index(drop=True)
            last = df.iloc[-1]
            pct = round(float(last['pct_chg']), 2)
            close = round(float(last['close']), 2)
            # 连续同向天数（含当日）
            signs = [1 if v > 0 else (-1 if v < 0 else 0) for v in df['pct_chg'].tolist()]
            streak = 0
            cur = signs[-1]
            for s in reversed(signs):
                if s == cur and cur != 0:
                    streak += 1
                else:
                    break
            entries.append({
                'code': used_code,
                'name': sector['name'],
                'pctChg': pct,
                'close': close,
                '_streak': streak,
                '_sign': cur,
            })
        except Exception as e:
            print(f"  Warning: Failed to parse sector index {used_code}: {e}")

    if not entries:
        return []

    # 排名生成点评
    ranked = sorted(entries, key=lambda e: e['pctChg'], reverse=True)
    top2 = {e['code'] for e in ranked[:2]}
    bottom2 = {e['code'] for e in ranked[-2:]}
    for e in entries:
        pct = e['pctChg']
        if e['code'] in top2 and pct > 0:
            comment = '领涨，资金关注度高'
        elif e['code'] in bottom2 and pct < 0:
            comment = '领跌，注意风险'
        elif abs(pct) < 0.3:
            comment = '窄幅震荡'
        elif pct > 0:
            comment = '跟涨，表现平稳'
        else:
            comment = '回调，观望为主'
        if e['_streak'] >= 3:
            comment += f"，{'连涨' if e['_sign'] > 0 else '连跌'}{e['_streak']}日"
        e['comment'] = comment
        e['tone'] = 'up' if pct > 0.3 else ('down' if pct < -0.3 else 'flat')
        del e['_streak']
        del e['_sign']
    return entries


def build_sector_flows(data, expected_date=None):
    """短期行业资金统一榜：当日、近5/前5日、加速度与5/10日持续性。

    全部行业严格对齐全局最近20个历史日期；缺日或非有限数值不补0、不入榜。
    旧 tag 保留给 build_actionable_sectors 的否决规则，新 tags 只描述短期资金。
    20日仅作背景，不参与流入/流出排序。expected_date 只供新鲜度锁门和回归测试。
    """
    import math

    def empty_flows(data_date=None, stale=False):
        expected = str(expected_date).replace('-', '') if expected_date else None
        data['sectorFlows'] = {
            'trade_date': (f'{data_date[:4]}-{data_date[4:6]}-{data_date[6:]}'
                           if data_date else None),
            'dataDate': (f'{data_date[:4]}-{data_date[4:6]}-{data_date[6:]}'
                         if data_date else None),
            'expectedDate': (f'{expected[:4]}-{expected[4:6]}-{expected[6:]}'
                             if expected else None),
            'stale': stale,
            'items': [], 'inflowTop': [], 'outflowTop': [], 'incompleteSectors': [],
            'note': '资金历史不足或有效日不符合预期，本期不保留旧榜。',
        }

    try:
        hist = _load_sector_history()
        days = sorted(hist.get('days') or {})
        latest = days[-1] if days else None
        expected = str(expected_date).replace('-', '') if expected_date else None
        if len(days) < 20:
            print(f"  sectorFlows: history only {len(days)} days, empty current rankings")
            empty_flows(latest, stale=bool(expected and latest != expected))
            return
        if expected and latest != expected:
            print(f"  sectorFlows: stale history {latest}, expected {expected}; empty rankings")
            empty_flows(latest, stale=True)
            return

        window = days[-20:]
        names = sorted({ind for d in window
                        for ind in (hist['days'][d].get('sectors') or {})})
        rows, incomplete = [], []
        for ind in names:
            nets = []
            valid = True
            for d in window:
                value = ((hist['days'][d].get('sectors') or {}).get(ind) or {}).get('net')
                if (not isinstance(value, (int, float)) or isinstance(value, bool)
                        or not math.isfinite(value)):
                    valid = False
                    break
                nets.append(float(value))
            if not valid:
                incomplete.append(ind)
                continue
            n1 = nets[-1]
            n5 = sum(nets[-5:])
            prev5 = sum(nets[-10:-5])
            n10 = n5 + prev5
            n20 = sum(nets)
            accel = n5 - prev5
            p5, p10 = n5 / 5, prev5 / 5
            if n5 < 0 and n10 < 0 and n20 < 0:
                tag = '持续流出'
            elif n5 > 0 and n10 <= 0:
                tag = '拐点·转流入'
            elif n5 < 0 and n10 >= 0:
                tag = '拐点·转流出'
            elif n5 > 0 and p5 > p10 * 1.2:
                tag = '加速流入'
            elif n5 > 0:
                tag = '减速流入'
            else:
                tag = '反复'
            tags = []
            if n5 > 0:
                if prev5 <= 0:
                    tags.append('新晋')
                elif accel > 0:
                    tags.append('加速')
                elif accel < 0:
                    tags.append('降温')
                if sum(v > 0 for v in nets[-5:]) >= 4:
                    tags.append('持续')
            elif n5 < 0:
                if prev5 >= 0:
                    tags.append('转流出')
                elif accel < 0:
                    tags.append('加速')
                elif accel > 0:
                    tags.append('降温')
                if sum(v < 0 for v in nets[-5:]) >= 4:
                    tags.append('持续')
            # 展示值先保留1位小数，再由展示值计算加速度/10日，避免两项分别取整后公式出现0.1尾差。
            n5_display, prev5_display = round(n5, 1), round(prev5, 1)
            rows.append({
                'name': ind,
                'net1': round(n1, 1), 'net5': n5_display,
                'prevNet5': prev5_display, 'accel5': round(n5_display - prev5_display, 1),
                'net10': round(n5_display + prev5_display, 1), 'net20': round(n20, 1),
                'inflowDays5': sum(v > 0 for v in nets[-5:]),
                'inflowDays10': sum(v > 0 for v in nets[-10:]),
                'outflowDays5': sum(v < 0 for v in nets[-5:]),
                'outflowDays10': sum(v < 0 for v in nets[-10:]),
                'tag': tag, 'tags': tags,
            })
        rows.sort(key=lambda x: (-x['net5'], x['name']))
        inflow = sorted((r for r in rows if r['net5'] > 0),
                        key=lambda r: (-r['accel5'], -r['inflowDays5'], -r['net5'], r['name']))
        outflow = sorted((r for r in rows if r['net5'] < 0),
                         key=lambda r: (r['accel5'], -r['outflowDays5'], r['net5'], r['name']))
        d1 = days[-1]
        iso_date = f'{d1[:4]}-{d1[4:6]}-{d1[6:]}'
        data['sectorFlows'] = {
            'trade_date': iso_date, 'dataDate': iso_date,
            'expectedDate': (f'{expected[:4]}-{expected[4:6]}-{expected[6:]}'
                             if expected else None),
            'stale': False,
            'items': rows,
            'inflowTop': inflow[:10], 'outflowTop': outflow[:10],
            'incompleteSectors': incomplete,
            'note': ('Tushare二级行业；流入按加速度降序→近5日流入天数→近5日净流入，流出镜像；'
                     '加速度=近5日−前5日，20日仅作背景。旧tag仅供既有能否投否决规则。'),
        }
        print(f"  sectorFlows: {len(rows)} complete/{len(incomplete)} incomplete as of {d1}, "
              f"inflow: {[(r['name'], r['net5'], r['accel5']) for r in inflow[:3]]}, "
              f"outflow: {[(r['name'], r['net5'], r['accel5']) for r in outflow[:3]]}")
    except Exception as e:
        empty_flows(stale=True)
        print(f"  Warning: build_sector_flows failed (empty current rankings): {e}")


def attach_sector_flow_evidence(data):
    """给短期资金榜挂载本批已有 ECI/积聚/漏斗/VCP 证据，零新增抓取。"""
    try:
        flows = data.get('sectorFlows') or {}
        eci_rows = (data.get('eciData') or {}).get('sectors') or []
        eci_ranked = sorted(eci_rows, key=lambda x: (-x.get('eci', float('-inf')), x.get('sector', '')))
        eci_map = {r['sector']: {'parent': r['sector'], 'rank': i + 1, 'score': r.get('eci')}
                   for i, r in enumerate(eci_ranked)}
        bottom_map = {r['sector']: r for r in (data.get('bottomWatch') or {}).get('items') or []}
        step2 = next((s for s in (data.get('funnel') or {}).get('steps') or []
                      if s.get('key') == 'sector'), {})
        step2_map = {r['sector']: r for r in step2.get('rows') or []}
        vcp_map = {r['name']: r for r in (data.get('vcpWatch') or {}).get('items') or []}
        source_order = ('eciData', 'bottomWatch', 'step2', 'vcpWatch')

        for row in flows.get('items') or []:
            name = row['name']
            sources = set()
            parent = SECTOR_TO_L1.get(name)
            row['eci'] = dict(eci_map[parent]) if parent in eci_map else None
            if row['eci']:
                sources.add('eciData')

            bw = bottom_map.get(name)
            row['bottom'] = ({key: bw.get(key) for key in
                              ('hit30', 'hit60', 'both', 'inflow30d', 'inflow60d')}
                             if bw else None)
            if bw:
                sources.add('bottomWatch')

            s2 = step2_map.get(name)
            vcp = vcp_map.get(name)
            active_vcp = vcp if vcp and vcp.get('signal') and vcp.get('signal') != '⚪' else None
            if s2:
                row['resonance'] = {'source': 'step2', 'lifecycle': s2.get('lifecycle'),
                                    'pattern': s2.get('pattern'), 'signal': None}
                sources.add('step2')
            elif active_vcp:
                row['resonance'] = {'source': 'vcpWatch', 'lifecycle': None,
                                    'pattern': None, 'signal': active_vcp.get('signal')}
                sources.add('vcpWatch')
            else:
                row['resonance'] = None

            leaders = []
            if s2 and s2.get('leaders'):
                leaders = [dict(x) for x in s2['leaders'][:2]]
            elif bw and bw.get('leaders'):
                leaders = [dict(x) for x in bw['leaders'][:2]]
            elif active_vcp:
                leaders = [dict(x) for x in (active_vcp.get('leaders') or [])
                           if x.get('narrow') and x.get('shrink')][:2]
                if leaders:
                    sources.add('vcpWatch')
            row['leaders'] = leaders
            row['evidenceSources'] = [s for s in source_order if s in sources]
        print(f"  sectorFlows evidence: attached to {len(flows.get('items') or [])} industries")
    except Exception as e:
        print(f"  Warning: attach_sector_flow_evidence failed: {e}")


def _vcp_append_rows(old_rows, new_rows, max_len=300):
    """把新抓的日线行并入口径一致的缓存行（按日期去重追加，裁尾）。"""
    seen = {r[0] for r in old_rows}
    out = list(old_rows) + [r for r in new_rows if r[0] not in seen]
    out.sort()
    return out[-max_len:]


RECENT_60D_LOW_RECENT_DAYS = 20
RECENT_60D_LOW_LOOKBACK_DAYS = 60
RECENT_60D_LOW_RULE = ('近20个交易日（约一个月）内，任一日盘中最低价严格低于其此前60个交易日最低价，'
                       '即排除出漏斗第3步全部形态组及底部结构观察；等于前低不算刷新。')


def _recent_60d_low_gate(bars, recent_days=RECENT_60D_LOW_RECENT_DAYS,
                         lookback_days=RECENT_60D_LOW_LOOKBACK_DAYS):
    """检查最近窗口是否刷新此前60日盘中低点；bars=(date, high, low, close, vol)。

    只使用每个候选日当时已经可见的历史，不用后续行情倒推。历史不足时仍排除
    已能确认的新低，其余返回None（待核验），不伪造“已安全通过”。
    """
    ordered = sorted((b for b in bars if b and len(b) >= 3), key=lambda b: str(b[0]))
    events = []
    checked_dates = []
    first = max(lookback_days, len(ordered) - recent_days)
    for i in range(first, len(ordered)):
        try:
            low = float(ordered[i][2])
            previous = [float(b[2]) for b in ordered[i - lookback_days:i]]
        except (TypeError, ValueError):
            continue
        if low <= 0 or len(previous) != lookback_days or any(v <= 0 for v in previous):
            continue
        previous_low = min(previous)
        checked_dates.append(str(ordered[i][0]))
        if low < previous_low:
            events.append({'date': str(ordered[i][0]), 'low': low,
                           'previous60dLow': previous_low,
                           'breakPct': round((low / previous_low - 1) * 100, 3)})
    expected_dates = [str(b[0]) for b in ordered[-recent_days:]]
    sufficient = len(ordered) >= lookback_days + recent_days and checked_dates == expected_dates
    recent_new_low = True if events else (False if sufficient else None)
    latest = events[-1] if events else None
    return {
        'status': 'ok' if sufficient else 'insufficient',
        'recentDays': recent_days, 'lookbackDays': lookback_days,
        'asOf': str(ordered[-1][0]) if ordered else None,
        'recentNewLow': recent_new_low,
        'eligible': False if events else (True if sufficient else None),
        'eventCount': len(events), 'events': events,
        'latestEventDate': latest.get('date') if latest else None,
        'latestLow': latest.get('low') if latest else None,
        'latestPrevious60dLow': latest.get('previous60dLow') if latest else None,
        'rule': RECENT_60D_LOW_RULE,
        'reason': (f"{latest['date']}盘中最低{latest['low']:g}，跌破此前60日低点"
                   f"{latest['previous60dLow']:g}" if latest else
                   ('近20个交易日（约一个月）未刷新此前60日盘中低点' if sufficient else
                    '历史或近期低点字段不足，60日新低状态待核验；已能确认的新低仍会排除')),
    }


def _recent_60d_low_gate_from_stock_rows(rows):
    """vcp_cache原始行=(date, close, high, low, vol)，与扫描端统一转换。"""
    bars = [(r[0], r[2], r[3], r[1], r[4]) for r in rows or [] if r and len(r) >= 5]
    return _recent_60d_low_gate(bars)


def fetch_vcp_watch(pro, trade_date, data):
    """VCP 板块-龙头共振监测（并入版，每晚增量控制成本）。

    增量方案：龙头个股日线用 daily(trade_date) 全市场批量 1 次本地过滤追加；
    指数日线增量 31 SW + 15 概念 ≈46 次；daily_basic 批量 1 次；
    成分股名单/流通市值/龙头名单 每周五刷新。全部读写给 vcp_preview 同一缓存。
    失败时保留旧 vcpWatch，不中断主流程。
    """
    try:
        import vcp_preview as vcp
        c = vcp.load_cache()
        cold = not c.get('sw_list')
        if cold:
            # 冷启动（仅首次）：全量首抓，与样张脚本同路径
            print('  vcpWatch cold start: full bootstrap (~250 calls)')
            vcp.ensure_basics(pro, c)
            vcp.ensure_sw_list(pro, c)
            vcp.ensure_stock_basic(pro, c)
            vcp.ensure_circ_mv(pro, c)
            vcp.ensure_sw_members(pro, c)
            vcp.ensure_concepts(pro, c)
            vcp.ensure_leaders(c)
            vcp.ensure_index_daily(pro, c)
            vcp.ensure_stock_daily(pro, c)
        else:
            # 盘中/早间数据可能尚未发布：逐日回探到首个有数据的交易日，只重算不追加
            eff = None
            df_probe = None
            for k in range(0, 8):
                d = (datetime.strptime(trade_date, '%Y%m%d')
                     - timedelta(days=k)).strftime('%Y%m%d')
                df_probe = vcp.api(pro, 'daily_basic', trade_date=d,
                                   fields='ts_code,trade_date,circ_mv')
                if df_probe is not None and len(df_probe) > 0:
                    eff = d
                    break
            if not eff:
                raise RuntimeError('vcpWatch: no daily_basic data in last 8 days')
            if eff != trade_date:
                print(f'  vcpWatch: {trade_date} 数据未发布，回退有效日期 {eff}')
            c['trade_date'] = eff
            start = (datetime.strptime(eff, '%Y%m%d')
                     - timedelta(days=10)).strftime('%Y%m%d')
            # ── 每周五：成分/市值/龙头名单刷新 ──
            if datetime.strptime(eff, '%Y%m%d').weekday() == 4:
                print('  vcpWatch Friday refresh: members + circ_mv + leaders')
                vcp.ensure_stock_basic(pro, c)
                c.pop('circ_mv', None)
                vcp.ensure_circ_mv(pro, c)
                for s in c['sw_list']:
                    df = vcp.api(pro, 'index_member', index_code=s['code'])
                    c['sw_members'][s['code']] = [
                        r['con_code'] for _, r in df.iterrows()
                        if str(r.get('out_date')) in ('None', 'nan', 'NaT', '')]
                for con in c.get('concepts', []):
                    df = vcp.api(pro, 'ths_member', ts_code=con['code'])
                    c['ths_members'][con['code']] = [r['con_code'] for _, r in df.iterrows()]
                c.pop('leaders', None)
                vcp.ensure_leaders(c)
                vcp.save_cache(c)
            else:
                # 平日：daily_basic 批量更新市值快照（不重排龙头）；df_probe 为 None 说明当日数据未发布，跳过
                df = df_probe
                if df is not None and len(df) > 0:
                    for _, r in df.iterrows():
                        if r['circ_mv'] == r['circ_mv']:
                            c['circ_mv'][r['ts_code']] = float(r['circ_mv']) / 1e4
            # ── 龙头个股日线：单日全市场批量 1 次，本地过滤追加 ──
            df = None if eff != trade_date else vcp.api(pro, 'daily', trade_date=eff)
            if df is not None and len(df) > 0:
                want = set(c['stock_daily'])
                appended = 0
                for _, r in df.iterrows():
                    code = r['ts_code']
                    if code not in want:
                        continue
                    row = [str(r['trade_date']), float(r['close']), float(r['high']),
                           float(r['low']), float(r['vol'])]
                    c['stock_daily'][code] = _vcp_append_rows(
                        c['stock_daily'][code], [row], max_len=1200)
                    appended += 1
                print(f'  vcpWatch stock_daily appended: {appended}/{len(want)}')
            # ── 指数日线增量（31 SW + 15 概念）──
            for s in c['sw_list']:
                code = s['code']
                df = vcp.api(pro, 'index_daily', ts_code=code,
                             start_date=start, end_date=eff)
                if df is not None and len(df) > 0:
                    rows = [[str(r['trade_date']), float(r['close']), float(r.get('amount') or 0)]
                            for _, r in df.iterrows()]
                    c['index_daily'][code] = _vcp_append_rows(
                        c['index_daily'].get(code, []), rows, max_len=290)
            for con in c.get('concepts', []):
                code = con['code']
                old = c['index_daily'].get(code, [])
                fetch_start = start
                if len(old) < vcp.VOL_WIN + vcp.VOL_YEAR:
                    fetch_start = (datetime.strptime(eff, '%Y%m%d')
                                   - timedelta(days=1200)).strftime('%Y%m%d')
                try:
                    df = vcp.api(pro, 'ths_daily', ts_code=code,
                                 start_date=fetch_start, end_date=eff)
                    if df is not None and len(df) > 0:
                        rows = vcp.ths_daily_rows(df)
                        c['index_daily'][code] = vcp.merge_index_rows(old, rows, max_len=700)
                except Exception as e:
                    print(f'  vcpWatch ths_daily {con["name"]} failed: {str(e)[:60]}')
            # 周五新入名单的龙头补约1200交易日长历史
            need = sorted({x for v in c['leaders'].values() for x in v}
                          - set(c['stock_daily']))
            back_start = (datetime.strptime(eff, '%Y%m%d')
                          - timedelta(days=vcp.STOCK_BACK_CAL_DAYS)).strftime('%Y%m%d')
            for code in need:
                try:
                    df = vcp.api(pro, 'daily', ts_code=code, start_date=back_start, end_date=eff)
                    rows = [[str(r['trade_date']), float(r['close']), float(r['high']),
                             float(r['low']), float(r['vol'])] for _, r in df.iterrows()]
                    rows.sort()
                    c['stock_daily'][code] = rows[-1200:]
                except Exception as e:
                    print(f'  vcpWatch leader backfill {code} failed: {str(e)[:60]}')
            if need:
                print(f'  vcpWatch new leaders backfilled: {len(need)}')
        # 拥挤度独立真实样本：不复用amount/vol混写的index_daily，也不改变VCP龙头口径。
        try:
            vcp.ensure_concept_heat_daily(c, c['trade_date'])
        except Exception as e:
            print(f'  conceptHeat public daily failed (keep old cache): {str(e)[:120]}')
        vcp.save_cache(c)

        res = vcp.compute_results(c, cup_detector=_index_cup_handle)
        green = [r for r in res if r['signal'] == '🟢']
        yellow = [r for r in res if r['signal'] == '🟡']
        white = [r for r in res if r['signal'] == '⚪'][:5]
        concepts = c.get('concepts', [])
        concept_res = [r for r in res if r['kind'] == '概念']
        concept_short = [x['name'] for x in concepts
                         if len(c['index_daily'].get(x['code'], [])) < 60]
        cup_items = [{'code': r['code'], 'name': r['name'], 'kind': r['kind'],
                      'historyDays': r['historyDays'], 'shortHistory': r['shortHistory'],
                      **r['cup']} for r in res if r.get('cup') and r['cup'].get('displayEligible')]
        cup_items.sort(key=lambda x: abs(x.get('distPct', 999)))
        td = c['trade_date']
        data['vcpWatch'] = {
            'trade_date': f'{td[:4]}-{td[4:6]}-{td[6:]}',
            'stats': {'total': len(res), 'green': len(green), 'yellow': len(yellow),
                      'conceptTotal': len(concepts), 'conceptMonitored': len(concept_res),
                      'conceptShortHistory': sum(1 for r in concept_res if r['shortHistory'])},
            'items': green + yellow + white,
            'conceptShort': concept_short,
            'cupItems': cup_items,
            'note': '指数监测：20日波动率分位<35% 且 ≥3/5 龙头窄幅(振幅比<0.85)+缩量(量比<0.85)=🟢；'
                    '2只=🟡。概念≥60日纳监，不足264日标短历史并用全部可得波动率历史；'
                    '概念无成交额时用成交量。杯柄为独立指数放宽口径，不改个股精扫。',
        }
        print(f"  vcpWatch: {len(res)} sectors, 🟢{len(green)} 🟡{len(yellow)}, "
              f"概念 {len(concept_res)}/{len(concepts)}，杯柄 {len(cup_items)}，"
              f"展示 {len(green) + len(yellow) + len(white)} 行")
    except Exception as e:
        print(f"  Warning: fetch_vcp_watch failed (keep old vcpWatch): {e}")


# ══════════════════════════════════════════════════════════════════
# A. 个股级形态精扫（上证50∪中证500∪沪深300∪科创50∪创业板50∪中证1000 成分池，日线+周线双级别）
# B. bottomWatch 积聚新鲜度（首触日+连续命中天数持久化）
# C. 资金+预期双确认（bottomWatch × ECI 前10 展示层联动）
# ══════════════════════════════════════════════════════════════════

VCP_MEMBERS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                'cache', 'index_members.json')
VCP_FRESHNESS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                  'cache', 'bottomwatch_first_seen.json')
VCP_POOL_INDICES = ['000016.SH', '000905.SH', '000300.SH', '000688.SH', '399673.SZ', '000852.SH']
# 上证50∪中证500∪沪深300∪科创50∪创业板50∪中证1000（2026-10-01 用户口径恢复中证1000，六指数池；
# 2026-09-27 口径曾去掉中证1000、加入科创50/创业板50）。周五刷新调用 5→6 次。
VCP_MIN_MV = 2_500_000                    # 高股息旧规则总市值下限 250 亿（daily_basic total_mv，万元）
VCP_FORM_MIN_MV = 1_800_000               # 个股形态精扫总市值下限 180 亿（2026-12-15 用户放宽）
VCP_DAILY_WIN, VCP_DAILY_K = 60, 2      # 日线级：近60交易日窗口，摆动高点±2日确认
VCP_WEEK_WIN, VCP_WEEK_K = 40, 1        # 周线级：近40周窗口，摆动高点±1周确认
VCP_MIN_CONTRACTIONS = 2                # 最少收缩次数（递减即达标）
VCP_DECAY_TOL = 1.25                    # 收缩递减容差（后次 ≤ 前次×1.25 且末次<首次）
VCP_CONTRACT_MIN = 3                    # VCP收缩型正式类别：≥3 次递减收缩（2026-09-08 用户口径，优先级最高）
VCP_SHOW_DIST = 8.0                     # 收缩型/杯柄型只展示距枢轴 <8%（容忍 3% 以内已突破）
VCP_SHOW_DIST_LO = -5.0                 # 距枢轴下限（负值=已突破容忍幅度）
VCP_SHOW_DIST_PLAT = 12.0               # 底部平台型展示距枢轴放宽至 12%（2026-10-01 十二案例校准：
                                        # 底部平台枢轴常偏离 8% 以上，中信特钢 11.4%/思源电气 10.7%）
VCP_SECTOR_LEADERS = 3                  # 每个命中板块取池内龙头数


def _load_json_cache(path, default):
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return default


def _save_json_cache(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False)
    os.replace(tmp, path)


# ══════════════════════════════════════════════════════════════════
# 中金所每日前20席位：独立提醒，同时作为期现综合因子的一个分项。
# ══════════════════════════════════════════════════════════════════
CFFEX_PRODUCTS = (('IF', '沪深300'), ('IH', '上证50'), ('IC', '中证500'), ('IM', '中证1000'))
CFFEX_CACHE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                'cache', 'cffex_positions.json')
CFFEX_SOURCE = '中金所CFFEX每日前20席位持仓排名'
CFFEX_NOTE = ('前20席位口径，不代表全市场或外资；净持仓=空单-多单（正数净空、负数净多）；'
              '前20席位是期现综合因子的一部分，不单独决定水温、参考仓位、开/关窗及宽基排序。'
              '目标日缺失/异常显示暂无，不用旧日期替代。')


def _cffex_source_url(product, target_date):
    return (f'http://www.cffex.com.cn/sj/ccpm/{target_date[:4]}{target_date[4:6]}/'
            f'{target_date[6:]}/{product}_1.csv')


def _cffex_empty_item(product, index_name, target_date):
    return {
        'indexName': index_name, 'product': product, 'status': 'unavailable',
        'tradeDate': None, 'sourceUrl': _cffex_source_url(product, target_date),
        'contracts': [], 'longPosition': None, 'longChange': None,
        'shortPosition': None, 'shortChange': None, 'netPosition': None,
        'signal': '暂无', 'alert': False,
    }


def _cffex_valid_item(item, product, target_date):
    """缓存/短评共用严格门槛：旧日期、缺字段或异常数值一律不展示、不触发。"""
    if not isinstance(item, dict) or item.get('status') != 'ok':
        return False
    if item.get('product') != product or item.get('tradeDate') != target_date:
        return False
    fields = ('longPosition', 'longChange', 'shortPosition', 'shortChange', 'netPosition')
    if any(not isinstance(item.get(k), int) or isinstance(item.get(k), bool) for k in fields):
        return False
    if item['longPosition'] < 0 or item['shortPosition'] < 0:
        return False
    if item['netPosition'] != item['shortPosition'] - item['longPosition']:
        return False
    contracts = item.get('contracts')
    if (not isinstance(contracts, list) or not contracts
            or any(not isinstance(c, str) or not re.fullmatch(product + r'\d{4}', c) for c in contracts)):
        return False
    alert = item['netPosition'] > 0 and item['shortChange'] > 0
    return item.get('alert') is alert and item.get('signal') == ('偏空提醒' if alert else '无触发')


def _parse_cffex_csv(payload, product, index_name, target_date, source_url):
    """解析复合表头下的所有公布合约；合计行不参与二次累加。"""
    text = payload.decode('gb18030') if isinstance(payload, bytes) else payload
    contracts = {}
    for row in csv.reader(io.StringIO(text)):
        if not row or not re.fullmatch(r'\d{8}', row[0].strip()):
            continue
        if len(row) < 12 or row[0].strip() != target_date:
            raise ValueError('CFFEX日期或字段数异常')
        contract = row[1].strip().upper()
        if not re.fullmatch(product + r'\d{4}', contract):
            raise ValueError('CFFEX合约品种异常')
        rank_text = row[2].strip()
        if rank_text == '合计':
            continue
        if not rank_text.isdigit():
            raise ValueError('CFFEX排名异常')
        rank = int(rank_text)
        if rank < 1 or rank > 20:
            continue
        ranks = contracts.setdefault(contract, {})
        if rank in ranks:
            raise ValueError('CFFEX排名重复')
        try:
            # 7/8=持买单量及日增减；10/11=持卖单量及日增减。
            values = tuple(int(row[col].strip().replace(',', '')) for col in (7, 8, 10, 11))
        except (ValueError, IndexError) as exc:
            raise ValueError('CFFEX持仓数值异常') from exc
        if values[0] < 0 or values[2] < 0:
            raise ValueError('CFFEX持仓不能为负数')
        ranks[rank] = values
    if not contracts:
        raise ValueError('CFFEX目标日无公布合约')
    for contract, ranks in contracts.items():
        if set(ranks) != set(range(1, 21)):
            raise ValueError(f'{contract}前20席位不完整')
    rows = [values for ranks in contracts.values() for values in ranks.values()]
    long_position = sum(v[0] for v in rows)
    long_change = sum(v[1] for v in rows)
    short_position = sum(v[2] for v in rows)
    short_change = sum(v[3] for v in rows)
    net_position = short_position - long_position
    alert = net_position > 0 and short_change > 0
    return {
        'indexName': index_name, 'product': product, 'status': 'ok',
        'tradeDate': target_date, 'sourceUrl': source_url,
        'contracts': sorted(contracts), 'longPosition': long_position,
        'longChange': long_change, 'shortPosition': short_position,
        'shortChange': short_change, 'netPosition': net_position,
        'signal': '偏空提醒' if alert else '无触发', 'alert': alert,
    }


def fetch_cffex_positions(target_date, cache_path=CFFEX_CACHE_PATH, fetcher=None):
    """逐品种获取并缓存目标日数据；单品种失败不影响其他三个品种。"""
    datetime.strptime(target_date, '%Y%m%d')
    cache = _load_json_cache(cache_path, {})
    days = cache.get('days') if isinstance(cache, dict) else None
    if not isinstance(days, dict):
        days = {}
    day_items = dict(days.get(target_date) or {})
    result_items = []
    for product, index_name in CFFEX_PRODUCTS:
        cached = day_items.get(product)
        if _cffex_valid_item(cached, product, target_date):
            item = cached
        else:
            source_url = _cffex_source_url(product, target_date)
            try:
                if fetcher is None:
                    response = requests.get(source_url, headers={
                        'User-Agent': 'Mozilla/5.0 (fund-hunter CFFEX position reader)',
                    }, timeout=(5, 20))
                    response.raise_for_status()
                    payload = response.content
                else:
                    payload = fetcher(source_url)
                item = _parse_cffex_csv(payload, product, index_name, target_date, source_url)
                print(f'  CFFEX {product}: {len(item["contracts"])} contracts, '
                      f'net={item["netPosition"]}, shortChange={item["shortChange"]}, {item["signal"]}')
            except Exception as exc:
                item = _cffex_empty_item(product, index_name, target_date)
                print(f'  Warning: CFFEX {product} {target_date} unavailable: {str(exc)[:100]}')
        day_items[product] = item
        days[target_date] = day_items
        # 每个品种成功后立即落盘；旧日期只留缓存，绝不用于目标日展示。
        _save_json_cache(cache_path, {'days': days})
        result_items.append(item)
    return {
        'requestedDate': target_date, 'source': CFFEX_SOURCE, 'note': CFFEX_NOTE,
        'items': result_items,
    }


# ══════════════════════════════════════════════════════════════════
# 期现全景：只占数值总水温10%，不改原categorical水温和任何开窗硬规则。
# 固定权重，缺数记0且不归一化放大；期限结构只作数据背景，不纳入评分。
# ══════════════════════════════════════════════════════════════════
FUTURES_SPOT_WEIGHT = 0.10
FUTURES_SPOT_COMPONENT_WEIGHTS = {'etf': 0.30, 'basis': 0.35, 'structure': 0.15, 'positions': 0.20}
FUTURES_SPOT_INDICES = {'IF': '000300.SH', 'IH': '000016.SH', 'IC': '000905.SH', 'IM': '000852.SH'}
FUTURES_SPOT_ETF_SERIES = {'IF': '沪深300系列', 'IH': '上证50', 'IC': '中证500系列', 'IM': '中证1000系列'}
FUTURES_SPOT_EM_SECIDS = {'000300.SH': '1.000300', '000016.SH': '1.000016',
                          '000905.SH': '1.000905', '000852.SH': '1.000852'}


def _futures_spot_urls(target_date, suffix):
    return (f'http://www.cffex.com.cn/fzjy/mrhq/{target_date[:4]}{target_date[4:6]}/'
            f'{target_date[6:]}/{target_date}_1.{suffix}')


def _futures_spot_number(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not pd.notna(value):
        return None
    return float(value)


def _futures_spot_clamp(value):
    return max(-1.0, min(1.0, float(value)))


def _futures_spot_structure(basis_change_bp, oi_change):
    """OI只在基差日变有方向时解释；四象限不单独把OI当方向。"""
    if basis_change_bp is None or oi_change is None or basis_change_bp == 0 or oi_change == 0:
        return '暂无'
    if basis_change_bp > 0 and oi_change < 0:
        return '基差走强+OI下降≈空头回补'
    if basis_change_bp < 0 and oi_change > 0:
        return '基差走弱+OI上升≈新增偏空'
    if basis_change_bp > 0 and oi_change > 0:
        return '基差走强+OI上升≈新增偏多'
    return '基差走弱+OI下降≈多头减仓'


def _parse_futures_spot_daily(csv_payload, xml_payload, target_date, source_url, xml_url, main_contracts=None):
    """全市场CSV选成交量最大非期权主力，XML逐字段核验日期和主力数值。"""
    import xml.etree.ElementTree as ET
    text = csv_payload.decode('gb18030') if isinstance(csv_payload, bytes) else csv_payload
    rows = {}
    reader = csv.DictReader(io.StringIO(text))
    expected = {'合约代码', '成交量', '持仓量', '持仓变化', '今收盘'}
    if not expected.issubset(set(reader.fieldnames or [])):
        raise ValueError('CFFEX日行情CSV表头异常')
    for row in reader:
        contract = (row.get('合约代码') or '').strip().upper()
        if not re.fullmatch(r'(?:IF|IH|IC|IM)\d{4}', contract):
            continue
        try:
            item = {'mainContract': contract, 'volume': int(row['成交量']),
                    'openInterest': int(row['持仓量']), 'csvOiChange': int(row['持仓变化']),
                    'futuresClose': float(row['今收盘'])}
        except (TypeError, ValueError) as exc:
            raise ValueError('CFFEX日行情CSV数值异常') from exc
        if min(item['volume'], item['openInterest']) < 0 or item['futuresClose'] <= 0:
            raise ValueError('CFFEX日行情数值越界')
        rows[contract] = item
    xml_root = ET.fromstring(xml_payload.decode('utf-8') if isinstance(xml_payload, bytes) else xml_payload)
    xml_rows = {}
    for node in xml_root.findall('.//dailydata'):
        contract = (node.findtext('instrumentid') or '').strip().upper()
        if contract not in rows:
            continue
        if (node.findtext('tradingday') or '').strip() != target_date:
            raise ValueError('CFFEX日行情XML日期不匹配')
        xml_rows[contract] = {'close': float(node.findtext('closeprice')),
                              'volume': int(node.findtext('volume')),
                              'openInterest': int(node.findtext('openinterest'))}
    if set(xml_rows) != set(rows):
        raise ValueError('CFFEX日行情CSV/XML合约集合不一致')
    for contract, row in rows.items():
        check = xml_rows[contract]
        if (row['volume'] != check['volume'] or row['openInterest'] != check['openInterest']
                or abs(row['futuresClose'] - check['close']) > 1e-8):
            raise ValueError(f'CFFEX日行情CSV/XML不一致:{contract}')
    main = {}
    for product, _ in CFFEX_PRODUCTS:
        required_contract = (main_contracts or {}).get(product)
        candidates = [r for c, r in rows.items()
                      if c == required_contract] if required_contract else [r for c, r in rows.items() if c.startswith(product)]
        if not candidates:
            raise ValueError(f'CFFEX日行情缺少{product}目标合约')
        selected = max(candidates, key=lambda r: (r['volume'], r['mainContract']))
        main[product] = {**selected, 'status': 'ok', 'tradeDate': target_date,
                         'sourceUrl': source_url, 'xmlSourceUrl': xml_url}
    return main


def _fetch_futures_spot_payload(url):
    response = requests.get(url, headers={'User-Agent': 'Mozilla/5.0 (fund-hunter futures-spot reader)'},
                            timeout=(5, 20))
    response.raise_for_status()
    return response.content


def _futures_spot_em_history(index_code, target_date):
    response = requests.get('https://push2his.eastmoney.com/api/qt/stock/kline/get', params={
        'secid': FUTURES_SPOT_EM_SECIDS[index_code], 'klt': 101, 'fqt': 0, 'lmt': 12,
        'end': target_date, 'fields1': 'f1,f2,f3,f7', 'fields2': 'f51,f53',
    }, headers={'User-Agent': 'Mozilla/5.0 (fund-hunter futures-spot reader)'}, timeout=(5, 15))
    response.raise_for_status()
    result = {}
    for raw in (((response.json().get('data') or {}).get('klines')) or []):
        date, close = raw.split(',')[:2]
        result[date.replace('-', '')] = float(close)
    return result


def _futures_spot_spot_history(pro, index_code, target_date, previous_date):
    history = {}
    if pro is not None:
        try:
            df = pro.index_daily(ts_code=index_code, start_date=previous_date, end_date=target_date)
            if df is not None and len(df):
                history = {str(r['trade_date']): float(r['close']) for _, r in df.iterrows()}
        except Exception as exc:
            print(f'  Warning: futures-spot index_daily {index_code} failed: {str(exc)[:80]}')
    if history.get(target_date) is None or (previous_date and history.get(previous_date) is None):
        # 本机无Tushare token时，沿用项目已有东财指数日线备用通道；仍严格按目标日取值。
        fallback = _futures_spot_em_history(index_code, target_date)
        history.update({k: v for k, v in fallback.items() if k in (target_date, previous_date)})
    return history


def _futures_spot_etf_amounts(data, target_date):
    rotation = data.get('ntRotation') or {}
    expected = f'{target_date[:4]}-{target_date[4:6]}-{target_date[6:]}'
    result = {product: None for product, _ in CFFEX_PRODUCTS}
    if rotation.get('trade_date') != expected:
        return result
    wanted = {name: product for product, name in FUTURES_SPOT_ETF_SERIES.items()}
    for group in rotation.get('groups') or []:
        for series in (group or {}).get('series') or []:
            product = wanted.get((series or {}).get('name'))
            if not product:
                continue
            # 明细合计而非total：上证50单只时total=null，但amt1仍有效。
            values = [_futures_spot_number(row.get('amt1')) for row in (series or {}).get('items') or []
                      if isinstance(row, dict)]
            values = [v for v in values if v is not None]
            if values:
                result[product] = round(sum(values), 2)
    return result


def _futures_spot_position_scores(data, target_date):
    positions = data.get('cffexPositions') or {}
    by_product = {item.get('product'): item for item in positions.get('items') or []
                  if isinstance(item, dict)} if positions.get('requestedDate') == target_date else {}
    result = {}
    for product, _ in CFFEX_PRODUCTS:
        item = by_product.get(product)
        if not _cffex_valid_item(item, product, target_date):
            result[product] = None
            continue
        direction = 0 if item['netPosition'] == 0 else (1 if item['netPosition'] > 0 else -1)
        result[product] = round(0.4 * (-direction) + 0.6 * _futures_spot_clamp(-item['shortChange'] / 5000), 4)
    return result


def _futures_spot_mean(scores):
    valid = [v for v in scores.values() if _futures_spot_number(v) is not None]
    return round(sum(valid) / len(valid), 4) if valid else 0.0


def fetch_futures_spot(target_date, data, pro=None, previous_date=None, spot_history=None, fetcher=None):
    """目标日缺失即中性；现货ETF/席位各自独立可用，前日仅计算日变化。"""
    datetime.strptime(target_date, '%Y%m%d')
    if previous_date is not None:
        datetime.strptime(previous_date, '%Y%m%d')
        if previous_date >= target_date:
            raise ValueError('期现前交易日必须早于目标日')
    fetcher = fetcher or _fetch_futures_spot_payload
    items = []
    current = {}
    previous = {}
    current_error = None
    try:
        csv_url = _futures_spot_urls(target_date, 'csv')
        xml_url = _futures_spot_urls(target_date, 'xml')
        current = _parse_futures_spot_daily(fetcher(csv_url), fetcher(xml_url), target_date, csv_url, xml_url)
    except Exception as exc:
        current_error = str(exc)[:240]
        print(f'  Warning: futures-spot {target_date} unavailable: {current_error}')
    actual_previous = previous_date
    # 日变化必须比较目标日主力同一合约，避免换月把不同合约OI差误作增减仓。
    main_contracts = {p: row['mainContract'] for p, row in current.items()}
    if current and actual_previous is None:
        for days in range(1, 8):
            candidate = (datetime.strptime(target_date, '%Y%m%d') - timedelta(days=days)).strftime('%Y%m%d')
            try:
                previous = _parse_futures_spot_daily(
                    fetcher(_futures_spot_urls(candidate, 'csv')), fetcher(_futures_spot_urls(candidate, 'xml')),
                    candidate, _futures_spot_urls(candidate, 'csv'), _futures_spot_urls(candidate, 'xml'), main_contracts)
                actual_previous = candidate
                break
            except Exception:
                continue
    elif current and actual_previous:
        try:
            previous = _parse_futures_spot_daily(
                fetcher(_futures_spot_urls(actual_previous, 'csv')), fetcher(_futures_spot_urls(actual_previous, 'xml')),
                actual_previous, _futures_spot_urls(actual_previous, 'csv'), _futures_spot_urls(actual_previous, 'xml'), main_contracts)
        except Exception as exc:
            print(f'  Warning: futures-spot previous {actual_previous} unavailable: {str(exc)[:100]}')
    etf_amounts = _futures_spot_etf_amounts(data, target_date)
    position_scores = _futures_spot_position_scores(data, target_date)
    etf_scores, basis_scores, structure_scores = {}, {}, {}
    for product, index_name in CFFEX_PRODUCTS:
        index_code = FUTURES_SPOT_INDICES[product]
        cur = current.get(product)
        history = dict((spot_history or {}).get(index_code) or {})
        if cur and (history.get(target_date) is None or (actual_previous and history.get(actual_previous) is None)):
            try:
                history.update(_futures_spot_spot_history(pro, index_code, target_date, actual_previous))
            except Exception as exc:
                print(f'  Warning: futures-spot spot {index_code} unavailable: {str(exc)[:100]}')
        spot_close = _futures_spot_number(history.get(target_date)) if cur else None
        previous_spot = _futures_spot_number(history.get(actual_previous)) if cur and actual_previous else None
        prev = previous.get(product) if cur else None
        basis_bp = ((cur['futuresClose'] - spot_close) / spot_close * 10000
                    if cur and spot_close and spot_close > 0 else None)
        previous_basis = ((prev['futuresClose'] - previous_spot) / previous_spot * 10000
                          if prev and previous_spot and previous_spot > 0 else None)
        basis_change = round(basis_bp - previous_basis, 2) if basis_bp is not None and previous_basis is not None else None
        oi_change = (cur['openInterest'] - prev['openInterest']) if cur and prev else None
        oi_change_pct = (round(oi_change / prev['openInterest'] * 100, 4)
                         if oi_change is not None and prev['openInterest'] > 0 else None)
        etf_amt = etf_amounts.get(product)
        etf_scores[product] = _futures_spot_clamp(etf_amt / 20) if etf_amt is not None else None
        basis_scores[product] = (round(0.5 * _futures_spot_clamp(basis_bp / 50)
                                       + 0.5 * _futures_spot_clamp((basis_change or 0) / 10), 4)
                                 if basis_bp is not None else None)
        structure_scores[product] = (round(_futures_spot_clamp(basis_change / 10)
                                           * min(abs(oi_change_pct) / 2, 1), 4)
                                     if basis_change is not None and oi_change_pct is not None else None)
        items.append({
            'indexName': index_name, 'indexCode': index_code, 'product': product,
            'status': 'ok' if cur else 'unavailable', 'tradeDate': target_date if cur else None,
            'mainContract': cur['mainContract'] if cur else None,
            'futuresClose': cur['futuresClose'] if cur else None, 'volume': cur['volume'] if cur else None,
            'spotClose': round(spot_close, 4) if spot_close is not None else None,
            'spotTradeDate': target_date if spot_close is not None else None,
            'previousTradeDate': actual_previous if prev else None,
            'basisBp': round(basis_bp, 2) if basis_bp is not None else None,
            'basisChangeBp': basis_change, 'openInterest': cur['openInterest'] if cur else None,
            'oiChange': oi_change, 'oiChangePct': oi_change_pct,
            'structureSignal': _futures_spot_structure(basis_change, oi_change),
            'etfAmt1': etf_amt, 'etfScore': etf_scores[product], 'basisScore': basis_scores[product],
            'structureScore': structure_scores[product], 'positionScore': position_scores.get(product),
            'sourceUrl': cur['sourceUrl'] if cur else _futures_spot_urls(target_date, 'csv'),
            'xmlSourceUrl': cur['xmlSourceUrl'] if cur else _futures_spot_urls(target_date, 'xml'),
        })
    components = {
        'etf': {'score': _futures_spot_mean(etf_scores),
                'available': sum(v is not None for v in etf_scores.values()), 'weight': 0.30},
        'basis': {'score': _futures_spot_mean(basis_scores),
                  'available': sum(v is not None for v in basis_scores.values()), 'weight': 0.35},
        'structure': {'score': _futures_spot_mean(structure_scores),
                      'available': sum(v is not None for v in structure_scores.values()), 'weight': 0.15},
        'positions': {'score': _futures_spot_mean(position_scores),
                      'available': sum(v is not None for v in position_scores.values()), 'weight': 0.20},
    }
    composite = round(sum(FUTURES_SPOT_COMPONENT_WEIGHTS[k] * v['score'] for k, v in components.items()), 4)
    return {
        'requestedDate': target_date, 'previousTradeDate': actual_previous if previous else None,
        'source': '中金所每日行情/前20席位 + 项目ETF份额 + Tushare指数日线（缺失时东财备用）',
        'weight': FUTURES_SPOT_WEIGHT, 'maxAdjustment': FUTURES_SPOT_WEIGHT,
        'componentWeights': dict(FUTURES_SPOT_COMPONENT_WEIGHTS), 'components': components,
        'compositeScore': composite, 'waterAdjustment': round(FUTURES_SPOT_WEIGHT * composite, 4),
        'futuresTemperature': '偏多' if composite > 0.15 else ('偏空' if composite < -0.15 else '中性'),
        'status': 'ok' if current else 'unavailable', 'error': current_error, 'items': items,
        'note': ('总水温=原水温分(暖1/平0/冷-1)×90% + 期现综合分×10%。期现内部ETF30%、基差35%、'
                 '基差×OI辅助15%、前20席位20%；缺项记0且固定权重不归一化。基差分=50%×clamp(基差bp/50)'
                 '+50%×clamp(基差日变bp/10)；OI仅配合基差日变解释，不单独定方向。期限结构不纳入评分。'
                 '此调整不进入原水温门控，不改变窗口、参考仓位、宽基排序及周RSI6极端强制开窗。'),
    }


def apply_futures_spot_water(data):
    """原temp原样保留；数值水温可重复执行，ETF/席位不会重复累计。"""
    futures = data.get('futuresSpot')
    if not isinstance(futures, dict):
        return
    margin = (data.get('bondData') or {}).get('marginTrading') or {}
    base_temp = margin.get('temp') or (data.get('longWindow') or {}).get('temp') or ''
    base_score = 1 if '暖' in base_temp else (-1 if '冷' in base_temp else 0)
    composite = _futures_spot_clamp(_futures_spot_number(futures.get('compositeScore')) or 0)
    adjustment = round(FUTURES_SPOT_WEIGHT * composite, 4)
    score = round((1 - FUTURES_SPOT_WEIGHT) * base_score + adjustment, 4)
    futures.update({'baseTemp': base_temp, 'baseWaterScore': base_score,
                    'compositeScore': composite, 'waterAdjustment': adjustment, 'waterScore': score,
                    'futuresTemperature': '偏多' if composite > 0.15 else ('偏空' if composite < -0.15 else '中性')})
    fields = {'baseWaterScore': base_score, 'futuresSpotScore': composite,
              'futuresSpotWeight': FUTURES_SPOT_WEIGHT, 'futuresSpotAdjustment': adjustment,
              'waterScore': score, 'futuresTemperature': futures['futuresTemperature']}
    if isinstance(data.get('longWindow'), dict):
        data['longWindow'].update(fields)
    if isinstance(margin, dict):
        margin.update(fields)


def ensure_index_members(pro, trade_date):
    """上证50∪中证500∪沪深300∪科创50∪创业板50∪中证1000 成分股池：index_weight 取最新月度权重，每周五刷新。

    刷新时一并取 daily_basic 总市值快照（1 次调用），供个股形态精扫全池 ≥180 亿市值过滤。
    （2026-10-01 恢复中证1000 六指数池，周五刷新 5→6 次调用；
    缓存键不匹配时立即强制刷新，不必等周五。）
    """
    c = _load_json_cache(VCP_MEMBERS_PATH, {})
    friday = datetime.strptime(trade_date, '%Y%m%d').weekday() == 4
    if (c.get('members') and c.get('mv') and not friday
            and sorted(c['members'].keys()) == sorted(VCP_POOL_INDICES)):
        return c
    members = {}
    # 注意：index_weight 按月发布、trade_date 为月末日，查询区间必须覆盖月末日，
    # 否则返回空（2026-08-18 实测：~0727 无行，~0731 有行）。取 70 日宽窗内最新快照。
    wide_start = (datetime.strptime(trade_date, '%Y%m%d') - timedelta(days=70)).strftime('%Y%m%d')
    for idx in VCP_POOL_INDICES:
        try:
            time.sleep(API_DELAY)
            df = pro.index_weight(index_code=idx, start_date=wide_start, end_date=trade_date)
            if df is not None and len(df):
                snap = df['trade_date'].max()
                cur = df[df['trade_date'] == snap]
                members[idx] = sorted(set(cur['con_code'].tolist()))
                print(f'  index members {idx}: {len(members[idx])} (snapshot {snap})')
        except Exception as e:
            print(f'  Warning: index_weight {idx} failed: {str(e)[:60]}')
    mv = {}
    mv_date = None
    if members:
        # 总市值快照：从 trade_date 往前最多找 5 个自然日（应对非交易日周五刷新）
        for back in range(0, 6):
            td = (datetime.strptime(trade_date, '%Y%m%d') - timedelta(days=back)).strftime('%Y%m%d')
            try:
                time.sleep(API_DELAY)
                df = pro.daily_basic(trade_date=td, fields='ts_code,total_mv')
                if df is not None and len(df):
                    all_codes = set()
                    for v in members.values():
                        all_codes.update(v)
                    sub = df[df['ts_code'].isin(all_codes)]
                    mv = {r['ts_code']: float(r['total_mv']) for _, r in sub.iterrows()
                          if r['total_mv'] == r['total_mv']}
                    mv_date = td
                    print(f'  pool market-cap snapshot: {len(mv)}/{len(all_codes)} codes ({td})')
                    break
            except Exception as e:
                print(f'  Warning: daily_basic {td} failed: {str(e)[:60]}')
                break
    if members:
        c = {'updated': trade_date, 'members': members, 'mv': mv, 'mvDate': mv_date}
        _save_json_cache(VCP_MEMBERS_PATH, c)
    return c


# 任务116：六宽基各自独立高股息榜；成分缓存不得与VCP形态池混用。
DIVIDEND_POOL_INDICES = [code for code, _ in OBSERVATION_INDICES]
DIVIDEND_INDEX_NAMES = dict(OBSERVATION_INDICES)
DIVIDEND_MEMBERS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                     'cache', 'dividend_index_members.json')
DIVIDEND_MIN_DV_TTM = 4.0  # 旧函数保留常量；任务116新榜无4%门槛。


def ensure_dividend_members(pro, trade_date):
    """六指数成分周缓存；记录每指数真实index_weight快照日，未知日期不伪造。"""
    c = _load_json_cache(DIVIDEND_MEMBERS_PATH, {})
    friday = datetime.strptime(trade_date, '%Y%m%d').weekday() == 4
    if (not friday and c.get('members') and c.get('names')
            and sorted(c['members'].keys()) == sorted(DIVIDEND_POOL_INDICES)):
        return c
    members = dict(c.get('members') or {})
    member_snapshots = dict(c.get('memberSnapshots') or {})
    wide_start = (datetime.strptime(trade_date, '%Y%m%d') - timedelta(days=70)).strftime('%Y%m%d')
    for idx in DIVIDEND_POOL_INDICES:
        try:
            time.sleep(API_DELAY)
            df = pro.index_weight(index_code=idx, start_date=wide_start, end_date=trade_date)
            if df is not None and len(df):
                snap = str(df['trade_date'].max())
                cur = df[df['trade_date'] == df['trade_date'].max()]
                members[idx] = sorted(set(cur['con_code'].tolist()))
                member_snapshots[idx] = snap
                print(f'  dividend members {idx}: {len(members[idx])} (snapshot {snap})')
        except Exception as e:
            print(f'  Warning: dividend index_weight {idx} failed (keep cached): {str(e)[:60]}')
    if sorted(members.keys()) != sorted(DIVIDEND_POOL_INDICES):
        raise RuntimeError('高股息六指数成分不完整，清空旧dividendWatch并锁定触发榜')
    names = dict(c.get('names') or {})
    try:
        time.sleep(API_DELAY)
        basic = pro.stock_basic(exchange='', list_status='L', fields='ts_code,name')
        if basic is not None and len(basic):
            names.update({r['ts_code']: r['name'] for _, r in basic.iterrows()})
    except Exception as e:
        print(f'  Warning: dividend stock_basic failed (keep cached names): {str(e)[:60]}')
    c = {'updated': trade_date, 'members': members, 'names': names,
         'memberSnapshots': member_snapshots, 'indices': list(DIVIDEND_POOL_INDICES),
         'dividendHistories': dict(c.get('dividendHistories') or {}),
         'dividendHistoryErrors': dict(c.get('dividendHistoryErrors') or {}),
         'source': 'Tushare index_weight最新可见成分快照；stock_basic名称缓存'}
    _save_json_cache(DIVIDEND_MEMBERS_PATH, c)
    return c


DIVIDEND_HISTORY_REFRESH_DAYS = 7


def _dividend_history_due(record, trade_date):
    try:
        fetched = datetime.strptime(str(record.get('fetchedAt') or ''), '%Y%m%d')
        effective = datetime.strptime(trade_date, '%Y%m%d')
        return fetched > effective or (effective - fetched).days >= DIVIDEND_HISTORY_REFRESH_DAYS
    except (TypeError, ValueError):
        return True


def ensure_dividend_histories(pro, trade_date, member_cache, codes):
    """仅对触发指数的正股息率候选取历史；7天增量缓存，失败保留旧证据，未知不放行。"""
    histories = dict((member_cache or {}).get('dividendHistories') or {})
    errors = {}
    attempted = 0
    for code in sorted(set(codes or [])):
        old = histories.get(code) or {}
        if old.get('rows') is not None and not _dividend_history_due(old, trade_date):
            continue
        attempted += 1
        try:
            time.sleep(API_DELAY)
            frame = pro.dividend(ts_code=code, fields=DIVIDEND_HISTORY_FIELDS)
            if frame is None:
                raise RuntimeError('dividend返回None')
            rows = normalize_dividend_rows(frame.to_dict('records'))
            histories[code] = {'fetchedAt': trade_date, 'rows': rows, 'source': DIVIDEND_HISTORY_SOURCE}
        except Exception as exc:
            errors[code] = str(exc)[:240]
            if old.get('rows') is not None:
                histories[code] = old
        if attempted % 20 == 0:
            member_cache['dividendHistories'] = histories
            member_cache['dividendHistoryErrors'] = errors
            _save_json_cache(DIVIDEND_MEMBERS_PATH, member_cache)
    member_cache['dividendHistories'] = histories
    member_cache['dividendHistoryErrors'] = errors
    if attempted or errors:
        _save_json_cache(DIVIDEND_MEMBERS_PATH, member_cache)
    return histories, errors


MARKET_VALUATION_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                     'cache', 'market_valuation.json')
LEGULEGU_VALUATION_PAGE = 'https://legulegu.com/stockdata/index-basic?indexCode=000985.SH'
LEGULEGU_PE_API = 'https://www.legulegu.com/api/stock-data/market-ttm-lyr'
LEGULEGU_PB_API = 'https://www.legulegu.com/api/stock-data/market-index-pb'
LEGULEGU_UA = ('Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
               'AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36')
DIVIDEND_VALUATION_MIN_MONTHS = 96
DIVIDEND_VALUATION_MAX_PCT = 30.0
DIVIDEND_VALUATION_MAX_AGE_DAYS = 45
MARKET_VALUATION_META = {
    'source': '乐咕乐股 legulegu（PE marketId=5；PB marketId=ALL）',
    'coverage': '沪深全部A股（不含北交所）',
    'frequency': '月度',
    'metric': '个股中位数：PE_TTM=middlePETTM，PB=middlePB',
    'joinMethod': 'PE/PB按YYYY-MM月度inner join；保留双方原始日期',
    'percentileMethod': '最新共同月向前10年；当前月计入；分位=历史中≤当前值的月份数/共同有效月数×100%',
}


def _dividend_weekly_gate(trade_date):
    """六宽基日线同批、完成周同周且属于当前上一周，再判定RSI14是否全部<20。"""
    idx_cache = _load_json_cache(BROAD_IDX_CACHE_PATH, {})
    td = str(trade_date).replace('-', '')
    current_week = pd.to_datetime(td, format='%Y%m%d').strftime('%G%V')
    items = []
    missing = []
    for code, name in OSC_INDICES:
        rows = [r for r in (idx_cache.get(code) or []) if r and r[0] <= td]
        wbars = _osc_weekly_bars(rows) if rows else []
        completed = [b for b in wbars if b[0] != current_week]
        rsi = _rsi_series([b[3] for b in completed], 14) if completed else []
        value = rsi[-1] if rsi else None
        date = completed[-1][2] if completed and value is not None else None
        daily_date = rows[-1][0] if rows else None
        if value is None or not daily_date:
            missing.append(name)
        items.append({'indexCode': code, 'indexName': name,
                      'dailyDate': (f'{daily_date[:4]}-{daily_date[4:6]}-{daily_date[6:]}' if daily_date else None),
                      'weeklyRsi': round(value, 2) if value is not None else None,
                      'weeklyRsiDate': (f'{date[:4]}-{date[4:6]}-{date[6:]}' if date else None),
                      'below20': bool(value is not None and value < 20)})
    dates = {r['weeklyRsiDate'] for r in items if r['weeklyRsiDate']}
    daily_dates = {r['dailyDate'] for r in items if r['dailyDate']}
    satisfied = sum(r['below20'] for r in items)
    weekly_aligned = not missing and len(dates) == 1
    daily_aligned = not missing and len(daily_dates) == 1
    expected_week = (pd.to_datetime(td, format='%Y%m%d') - pd.Timedelta(days=7)).strftime('%G%V')
    actual_week = (pd.to_datetime(next(iter(dates))).strftime('%G%V') if weekly_aligned else None)
    fresh = daily_aligned and weekly_aligned and actual_week == expected_week
    all_below = fresh and satisfied == len(OSC_INDICES)
    reason = f'最近完成周RSI14<20满足{satisfied}/{len(OSC_INDICES)}' + ('，六只全部满足' if all_below else '，未达六只全部满足')
    if missing:
        freshness_reason = '周RSI数据不足：' + '、'.join(missing)
    elif not daily_aligned:
        freshness_reason = '六宽基最新日线日期不一致，周RSI门不通过'
    elif not weekly_aligned:
        freshness_reason = '六宽基最近完成周日期不一致，周RSI门不通过'
    elif not fresh:
        freshness_reason = f'周RSI缓存完成周{next(iter(dates))}不是当前最近完成周（预期周{expected_week}），周RSI门不通过'
    else:
        freshness_reason = f'六宽基日线统一至{next(iter(daily_dates))}；周RSI使用当前最近完成周{next(iter(dates))}'
    if not fresh:
        reason = freshness_reason
    return {'weeklyAllBelow20': all_below, 'weeklySatisfiedCount': satisfied,
            'weeklyRequiredCount': len(OSC_INDICES), 'weeklyItems': items,
            'dailyDate': next(iter(daily_dates)) if daily_aligned else None,
            'freshnessReason': freshness_reason, 'weeklyReason': reason}


def _legulegu_token(day=None):
    """乐咕token=当天YYYY-MM-DD的MD5；day仅供离线测试注入。"""
    value = day or datetime.now().date().isoformat()
    return hashlib.md5(value.encode('utf-8')).hexdigest()


def _fetch_legulegu_market_data():
    """页面1次取CSRF/cookies，随后PE/PB API各1次；返回原始记录及分项错误。"""
    session = requests.Session()
    session.headers.update({'User-Agent': LEGULEGU_UA})
    datasets, errors = {}, []
    try:
        page = session.get(LEGULEGU_VALUATION_PAGE, timeout=45)
        page.raise_for_status()
        soup = BeautifulSoup(page.text, 'html.parser')
        csrf = soup.find('meta', attrs={'name': '_csrf'})
        if csrf is None or not csrf.get('content'):
            raise RuntimeError('legulegu页面200但缺少_csrf，可能为拦截页或上游改版')
        headers = {'User-Agent': LEGULEGU_UA, 'X-CSRF-Token': csrf['content'],
                   'Referer': LEGULEGU_VALUATION_PAGE}
        token = _legulegu_token()
        for key, url, market_id in (
                ('pe', LEGULEGU_PE_API, '5'), ('pb', LEGULEGU_PB_API, 'ALL')):
            try:
                response = session.get(url, params={'marketId': market_id, 'token': token},
                                       cookies=session.cookies, headers=headers, timeout=45)
                response.raise_for_status()
                payload = response.json()
                records = payload.get('data') if isinstance(payload, dict) else None
                if not isinstance(records, list) or not records:
                    raise RuntimeError(f'{key} API未返回非空data数组')
                datasets[key] = records
            except Exception as exc:
                errors.append(f'{key} API失败：{str(exc)[:160]}')
        return datasets, errors
    finally:
        session.close()


def _normalize_legulegu_rows(records, metric):
    """提取middlePETTM/middlePB，统一成YYYY-MM月度并保留原始日期。"""
    frame = pd.DataFrame(records or [])
    if frame.empty:
        return []
    if 'date' not in frame or metric not in frame:
        raise RuntimeError(f'legulegu记录缺少date或{metric}字段')
    if metric == 'middlePB':
        dates = pd.to_datetime(frame['date'], errors='coerce', utc=True).dt.tz_convert('Asia/Shanghai')
    else:
        dates = pd.to_datetime(frame['date'], errors='coerce')
    frame['_date'] = dates.dt.strftime('%Y-%m-%d')
    frame['_month'] = frame['_date'].str[:7]
    frame['_value'] = pd.to_numeric(frame[metric], errors='coerce')
    frame = frame.dropna(subset=['_month', '_value'])
    frame = frame[frame['_value'] > 0]
    return [{'month': r['_month'], 'date': r['_date'], 'value': float(r['_value'])}
            for _, r in frame.iterrows()]


def _market_valuation_gate(pro, trade_date):
    """沪深全A月度中位数PE/PB共同月缓存；近10年双30分位且缓存≤45天才开估值门。"""
    del pro  # 保留旧调用签名；生产估值不再使用Tushare或单指数。
    td = str(trade_date).replace('-', '')
    batch_date = f'{td[:4]}-{td[4:6]}-{td[6:]}'
    cache = _load_json_cache(MARKET_VALUATION_PATH, {})
    rows = [dict(r) for r in (cache.get('rows') or []) if isinstance(r, dict) and r.get('month')]
    fetch_error = cache.get('fetchError')
    needs_fetch = cache.get('updated') != td or cache.get('source') != MARKET_VALUATION_META['source']
    if needs_fetch:
        by_month = {r['month']: r for r in rows}
        try:
            datasets, errors = _fetch_legulegu_market_data()
            fetch_error = '；'.join(errors) if errors else None
            for key, metric, value_key, date_key in (
                    ('pe', 'middlePETTM', 'pe', 'peDate'),
                    ('pb', 'middlePB', 'pb', 'pbDate')):
                if key not in datasets:
                    continue
                for fresh in _normalize_legulegu_rows(datasets[key], metric):
                    row = by_month.setdefault(fresh['month'], {'month': fresh['month']})
                    row[value_key] = fresh['value']
                    row[date_key] = fresh['date']
        except Exception as exc:
            fetch_error = str(exc)[:240]
            print(f'  Warning: legulegu全市场估值更新失败，保留月度缓存: {fetch_error[:120]}')
        rows = [by_month[m] for m in sorted(by_month)]
        cache = {**MARKET_VALUATION_META, 'updated': td, 'fetchError': fetch_error, 'rows': rows}
        _save_json_cache(MARKET_VALUATION_PATH, cache)

    common = []
    for row in rows:
        try:
            pe, pb = float(row['pe']), float(row['pb'])
            pe_date, pb_date = str(row['peDate']), str(row['pbDate'])
            if pe > 0 and pb > 0 and pe_date <= batch_date and pb_date <= batch_date:
                common.append({**row, 'pe': pe, 'pb': pb,
                               'valuationDate': max(pe_date, pb_date),
                               'freshnessDate': min(pe_date, pb_date)})
        except (KeyError, TypeError, ValueError):
            continue
    common.sort(key=lambda r: r['month'])
    base = {**MARKET_VALUATION_META, 'fetchError': fetch_error}
    if not common:
        reason = '全市场估值数据不足：legulegu PE/PB无共同有效月'
        if fetch_error:
            reason += f'；本次接口失败：{fetch_error[:100]}'
        return {'valuationLow': False,
                'valuation': {**base, 'peTtm': None, 'pb': None,
                              'pePct10y': None, 'pbPct10y': None,
                              'observations': 0, 'historyStart': None, 'cutoff': None,
                              'trade_date': None, 'peDate': None, 'pbDate': None,
                              'sufficientHistory': False, 'fresh': False, 'ageDays': None,
                              'reason': reason}}

    latest = common[-1]
    latest_date = latest['valuationDate']
    cutoff = (pd.Timestamp(latest_date) - pd.DateOffset(years=10)).strftime('%Y-%m-%d')
    history = [r for r in common if cutoff <= r['valuationDate'] <= latest_date]
    observations = len(history)
    pe, pb = latest['pe'], latest['pb']
    # 当前月包含在窗口及分子内；不是仅取120条，缺月会真实减少observations。
    pe_pct = sum(r['pe'] <= pe for r in history) / observations * 100
    pb_pct = sum(r['pb'] <= pb for r in history) / observations * 100
    age_days = (pd.Timestamp(batch_date) - pd.Timestamp(latest['freshnessDate'])).days
    fresh = 0 <= age_days <= DIVIDEND_VALUATION_MAX_AGE_DAYS
    sufficient = observations >= DIVIDEND_VALUATION_MIN_MONTHS
    low = sufficient and fresh and pe_pct <= DIVIDEND_VALUATION_MAX_PCT and pb_pct <= DIVIDEND_VALUATION_MAX_PCT
    if not fresh:
        reason = (f'全市场估值缓存最新共同日期{latest["freshnessDate"]}距本批有效日{batch_date}'
                  f'{age_days}天，超过{DIVIDEND_VALUATION_MAX_AGE_DAYS}天，估值门锁门')
    elif not sufficient:
        reason = f'全市场估值数据不足：近10年仅{observations}个PE/PB共同有效月，至少需{DIVIDEND_VALUATION_MIN_MONTHS}个'
    elif low:
        reason = f'沪深全部A股月度中位数PE/PB近10年分位均≤{DIVIDEND_VALUATION_MAX_PCT:.0f}%'
    else:
        reason = f'沪深全部A股月度中位数PE/PB近10年分位未同时≤{DIVIDEND_VALUATION_MAX_PCT:.0f}%'
    if fetch_error:
        reason += f'；本次更新失败，使用月度缓存（{fetch_error[:80]}）'
    return {'valuationLow': low,
            'valuation': {**base, 'peTtm': round(pe, 4), 'pb': round(pb, 4),
                          'pePct10y': round(pe_pct, 1), 'pbPct10y': round(pb_pct, 1),
                          'observations': observations, 'historyStart': history[0]['month'],
                          'cutoff': cutoff, 'trade_date': latest_date,
                          'peDate': latest['peDate'], 'pbDate': latest['pbDate'],
                          'sufficientHistory': sufficient, 'fresh': fresh, 'ageDays': age_days,
                          'reason': reason}}


DIVIDEND_GROUP_CACHE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                         'cache', 'vcp_cache.json')
DIVIDEND_GROUP_RSI_WEEKS = 4
DIVIDEND_GROUP_SHRINK_MAX = 0.85
DIVIDEND_GROUP_MIN_PCT = 1.0
DIVIDEND_GROUP_MIN_AMOUNT_X = 1.2


def _dividend_group_catalyst(group, rows, trade_date):
    """单组最新有效日首次催化；RSI、缩量均只看催化前证据，严禁陈旧行情开门。"""
    td = str(trade_date).replace('-', '')
    normalized = []
    for row in rows or []:
        try:
            date, close, amount = str(row[0]), float(row[1]), float(row[2])
            if len(date) == 8 and date <= td and close > 0 and amount >= 0:
                normalized.append([date, close, amount])
        except (IndexError, TypeError, ValueError):
            continue
    rows = sorted({r[0]: r for r in normalized}.values())
    base = {'type': group['type'], 'code': group['code'], 'name': group['name'],
            'catalyzed': False, 'catalystDate': None, 'signalAge': None,
            'dailyDate': rows[-1][0] if rows else None}
    if not rows or rows[-1][0] != td:
        return {**base, 'reason': f'行情陈旧或缺失：最新{base["dailyDate"] or "无"}，本批有效日{td}'}
    if len(rows) < 61:
        return {**base, 'reason': '日线不足61日，无法计算催化前10日/60日成交额比'}

    current_week = pd.to_datetime(td, format='%Y%m%d').strftime('%G%V')
    expected_week = (pd.to_datetime(td, format='%Y%m%d') - pd.Timedelta(days=7)).strftime('%G%V')
    weekly_rows = [[r[0], r[1], r[1], r[1], r[2]] for r in rows]
    weekly = _osc_weekly_bars(weekly_rows)
    completed = [b for b in weekly if b[0] != current_week]
    latest_week = completed[-1][0] if completed else None
    closes = [b[3] for b in completed]
    rsi_values = _rsi_series(closes, 14) if completed else []
    recent = completed[-DIVIDEND_GROUP_RSI_WEEKS:]
    recent_rsi = rsi_values[-DIVIDEND_GROUP_RSI_WEEKS:]
    rsi_evidence = [{'date': b[2], 'rsi': round(value, 2) if value is not None else None,
                     'below20': bool(value is not None and value < 20)}
                    for b, value in zip(recent, recent_rsi)]
    rsi_ready = (len(rsi_evidence) == DIVIDEND_GROUP_RSI_WEEKS
                 and all(x['rsi'] is not None for x in rsi_evidence))
    rsi_pass = rsi_ready and any(x['below20'] for x in rsi_evidence)
    weekly_fresh = latest_week == expected_week
    base['rsiEvidence'] = rsi_evidence
    base['weeklyRsiPass'] = rsi_pass
    base['weeklyFresh'] = weekly_fresh
    if not weekly_fresh:
        base['reason'] = f'完成周{latest_week or "无"}不是当前最近完成周{expected_week}'
    elif not rsi_ready:
        base['reason'] = '近4个完成周RSI14不足'
    elif not rsi_pass:
        base['reason'] = '近4个完成周未曾周RSI14<20'

    i = len(rows) - 1
    amounts = [r[2] for r in rows]
    avg10 = sum(amounts[i - 10:i]) / 10
    avg60 = sum(amounts[i - 60:i]) / 60
    shrink_ratio = avg10 / avg60 if avg60 > 0 else None
    shrink_pass = shrink_ratio is not None and shrink_ratio <= DIVIDEND_GROUP_SHRINK_MAX
    base['shrinkEvidence'] = {
        'avg10Amount': round(avg10, 2), 'avg60Amount': round(avg60, 2),
        'ratio': round(shrink_ratio, 4) if shrink_ratio is not None else None,
        'threshold': DIVIDEND_GROUP_SHRINK_MAX, 'pass': shrink_pass}
    if not shrink_pass:
        base['reason'] = '催化前10日/60日成交额比未≤0.85'

    closes = [r[1] for r in rows]

    def price_volume_at(pos):
        prev_ma5 = sum(closes[pos - 5:pos]) / 5
        ma5 = sum(closes[pos - 4:pos + 1]) / 5
        prev5_amount = sum(amounts[pos - 5:pos]) / 5
        pct = (closes[pos] / closes[pos - 1] - 1) * 100
        amount_x = amounts[pos] / prev5_amount if prev5_amount > 0 else None
        reclaimed = closes[pos - 1] < prev_ma5 and closes[pos] >= ma5
        passed = (pct >= DIVIDEND_GROUP_MIN_PCT and reclaimed
                  and amount_x is not None and amount_x >= DIVIDEND_GROUP_MIN_AMOUNT_X)
        return passed, {'date': rows[pos][0], 'prevClose': round(closes[pos - 1], 4),
                        'close': round(closes[pos], 4), 'pctChange': round(pct, 2),
                        'prevMa5': round(prev_ma5, 4), 'ma5': round(ma5, 4),
                        'reclaimedMa5': reclaimed, 'amount': round(amounts[pos], 2),
                        'prev5AvgAmount': round(prev5_amount, 2),
                        'amountRatio': round(amount_x, 4) if amount_x is not None else None,
                        'pctThreshold': DIVIDEND_GROUP_MIN_PCT,
                        'amountThreshold': DIVIDEND_GROUP_MIN_AMOUNT_X, 'pass': passed}

    price_pass, price_evidence = price_volume_at(i)
    previous_price_pass, _ = price_volume_at(i - 1)
    price_evidence['previousDayCatalyzed'] = previous_price_pass
    base['priceVolumeEvidence'] = price_evidence
    base['priceVolumePass'] = price_pass and not previous_price_pass
    if not price_pass:
        base['reason'] = '最新有效日未同时满足涨幅、收复5日线与成交额放大'
    elif previous_price_pass:
        base['reason'] = '量价催化并非最新有效日刚开始'
    catalyzed = weekly_fresh and rsi_pass and shrink_pass and price_pass and not previous_price_pass
    if catalyzed:
        base.update({'catalyzed': True, 'catalystDate': td, 'signalAge': 0,
                     'reason': '本批最新有效日首次满足量价催化；仅保留信号当日，次日自动退出'})
    return base


def build_dividend_watch(pro, trade_date, data):
    """行业/概念独立RSI×缩量×最新日首次量价催化；股票按组展示、跨组去重排雷。"""
    snapshot_date = _effective_batch_trade_date(trade_date, data)
    cache = _load_json_cache(DIVIDEND_GROUP_CACHE_PATH, {})
    index_daily = cache.get('index_daily') or {}
    ths_index = cache.get('ths_index') or {}
    specs = ([{'type': 'industry', 'code': x['code'], 'name': x['name'],
               'members': set((cache.get('sw_members') or {}).get(x['code']) or [])}
              for x in cache.get('sw_list') or []]
             + [{'type': 'concept', 'code': x.get('code') or ths_index.get(x['name']), 'name': x['name'],
                 'members': set((cache.get('ths_members') or {}).get(x.get('code') or ths_index.get(x['name'])) or [])}
                for x in cache.get('concepts') or [] if x.get('code') or ths_index.get(x['name'])])
    evaluated = [{**_dividend_group_catalyst(x, index_daily.get(x['code']), snapshot_date),
                  '_members': x['members']} for x in specs]
    active = [x for x in evaluated if x['catalyzed']]
    base = {
        'trade_date': snapshot_date, 'visible': False,
        'evaluatedGroupCount': len(specs), 'catalystGroupCount': len(active),
        'groups': [], 'reasons': ([f'{len(specs)}个行业/概念组无最新有效日首次催化'] if not active
                                   else [f'{len(active)}个行业/概念组开始催化，按组核验高股息股票']),
        'poolIndices': list(DIVIDEND_POOL_INDICES),
        'minTotalMv': VCP_MIN_MV, 'minDvTtm': DIVIDEND_MIN_DV_TTM,
        'source': 'vcp_cache申万sw_list/sw_members与同花顺ths_index/ths_members/concepts；独立组催化后才取五指数成分与daily_basic',
        'note': ('系统规则：每组近4个完成周曾周RSI14<20；催化前10日平均成交额/前60日平均成交额≤0.85；'
                 '随后最新有效日涨幅≥1%、由5日线下方收复5日线且成交额≥此前5日均量1.2倍，才算开始催化。'
                 '仅保留信号当日（signalAge=0），陈旧行情或连续已催化不开门。股票池=沪深300、中证A500、上证50、科创50、创业板50并集，'
                 '总市值≥250亿元且daily_basic.dv_ttm≥4；同股可跨组重复展示，items与排雷使用跨组去重并集。'
                 '旧全市场估值双门不再是高股息条件；TTM股息率非预测，未做分红质量审查，非投资建议。')}
    if not active:
        data['dividendWatch'] = {**base, 'poolSize': 0, 'count': 0, 'items': []}
        print(f'  dividendWatch hidden: {len(specs)}组无最新日首次催化；未请求成分或daily_basic')
        return

    mc = ensure_dividend_members(pro, snapshot_date)
    membership = {}
    for idx, codes in (mc.get('members') or {}).items():
        for code in codes:
            membership.setdefault(code, []).append(DIVIDEND_INDEX_NAMES[idx])
    time.sleep(API_DELAY)
    snap = pro.daily_basic(trade_date=snapshot_date,
                           fields='ts_code,trade_date,close,total_mv,dv_ttm')
    if snap is None or not len(snap):
        raise RuntimeError(f'daily_basic {snapshot_date}为空，保留上一有效dividendWatch')
    sub = snap[snap['ts_code'].isin(membership)]
    eligible = {}
    for _, r in sub.iterrows():
        code = r['ts_code']
        if pd.isna(r['total_mv']) or float(r['total_mv']) < VCP_MIN_MV:
            continue
        if pd.isna(r['dv_ttm']) or float(r['dv_ttm']) < DIVIDEND_MIN_DV_TTM:
            continue
        eligible[code] = {
            'code': code, 'name': (mc.get('names') or {}).get(code, code),
            'indexMembership': membership[code],
            'close': round(float(r['close']), 2) if pd.notna(r['close']) else None,
            'totalMv': round(float(r['total_mv']), 2),
            'dvTtm': round(float(r['dv_ttm']), 2),
            'trade_date': str(r['trade_date']),
            'source': 'Tushare daily_basic.dv_ttm'}

    groups = []
    union = {}
    for group in active:
        members = group.pop('_members')
        # 成分只来自指定缓存，绝不回退stock_industry或猜测行业。
        items = [dict(eligible[code]) for code in members if code in eligible]
        items.sort(key=lambda x: (-x['dvTtm'], x['code']))
        label = f"{'行业' if group['type'] == 'industry' else '概念'}:{group['name']}"
        for item in items:
            union.setdefault(item['code'], {**item, 'groupMembership': []})
            union[item['code']]['groupMembership'].append(label)
        groups.append({**group, 'count': len(items), 'items': items})
    items = sorted(union.values(), key=lambda x: (-x['dvTtm'], x['code']))
    visible = any(g['count'] > 0 for g in groups)
    data['dividendWatch'] = {**base, 'visible': visible, 'groups': groups,
                             'poolSize': len(membership), 'count': len(items), 'items': items}
    print(f'  dividendWatch {"visible" if visible else "hidden"}: 催化{len(groups)}组，'
          f'跨组唯一高股息{len(items)}只（{snapshot_date}）')


# 任务116：只按各宽基自身当周动态Wilder RSI6<20开对应成分股股息率榜。
INDEX_DIVIDEND_TOP_N = 10
INDEX_DIVIDEND_RSI_THRESHOLD = 20.0


def _dividend_record_yield(record):
    try:
        raw = record.get('dvTtm') if record else None
        value = None if raw is None or pd.isna(raw) else float(raw)
        if value is not None and (not pd.notna(value) or value in (float('inf'), float('-inf'))):
            return None
        return value
    except (TypeError, ValueError):
        return None


def _cached_dividend_evidence(member_cache, code, trade_date):
    record = ((member_cache or {}).get('dividendHistories') or {}).get(code) or {}
    if record.get('rows') is None:
        return None
    return dividend_history_evidence(record['rows'], trade_date, DIVIDEND_HISTORY_YEARS)


def _index_dividend_boards(observation, member_cache, records, trade_date,
                           snapshot_status='ok', snapshot_error=None):
    """六指数独立开门；先过近5个完整年度连续现金分红，再按原始dv_ttm降序。"""
    effective = str(trade_date).replace('-', '')
    observed = {x.get('indexCode'): x for x in (observation or {}).get('items') or []}
    members = (member_cache or {}).get('members') or {}
    names = (member_cache or {}).get('names') or {}
    member_snapshots = (member_cache or {}).get('memberSnapshots') or {}
    boards = []
    for code, name in OBSERVATION_INDICES:
        evidence = observed.get(code) or {}
        rsi = evidence.get('dynamicWeeklyRsi6')
        as_of = evidence.get('dynamicWeeklyRsiDate')
        fresh = evidence.get('dynamicWeeklyFresh') is True
        # 不复用0步rsiPass（其边界为<=20）；本榜自身严格<20且日期必须等于本批有效日。
        opened = bool(fresh and rsi is not None and as_of == effective and rsi < INDEX_DIVIDEND_RSI_THRESHOLD)
        constituents = sorted(set(members.get(code) or []))
        coverage = {
            'memberCount': len(constituents), 'membershipAsOf': member_snapshots.get(code),
            'membershipCacheUpdated': (member_cache or {}).get('updated'),
            'membershipSource': 'Tushare index_weight最新可见成分快照',
            'snapshotMatchedCount': 0, 'validDividendCount': 0,
            'missingDividendCount': 0, 'nonPositiveDividendCount': 0,
            'longTermDividendCount': 0, 'shortDividendHistoryCount': 0,
            'missingDividendHistoryCount': 0, 'requiredDividendYears': DIVIDEND_HISTORY_YEARS,
            'dividendCoveragePct': None,
            'dividendSource': 'Tushare daily_basic.dv_ttm + dividend已实施现金分红历史',
            'missingPolicy': ('股息率缺失/非数值/非正不入选；分红历史缺失、非实施、只有预案、'
                              '近5个完整年度断档或仅一两年/几个季度分红均不入选，不补0、不虚构'),
        }
        board = {
            'indexCode': code, 'indexName': name, 'open': opened, 'visible': opened,
            'weeklyRsi6': rsi, 'dynamicWeeklyRsi6': rsi, 'asOf': as_of,
            'dynamicWeeklyFresh': fresh, 'rsiOperator': '<20', 'rsi20Excluded': True,
            'triggerReason': (f'{name}自身当周动态Wilder RSI6={rsi}<20，打开本指数榜' if opened else
                              f'{name}自身当周动态Wilder RSI6={rsi if rsi is not None else "缺失"}；严格<20才开，20整及其他指数触发均不开本榜'),
            'tradeDate': effective, 'snapshotDate': effective if opened and snapshot_status == 'ok' else None,
            'status': 'missing' if opened else 'not_requested',
            'rankingLocked': opened, 'snapshotError': snapshot_error if opened else None,
            'requestedCount': INDEX_DIVIDEND_TOP_N, 'count': 0, 'items': [], 'coverage': coverage,
            'source': '指数行情、成分、daily_basic.dv_ttm与dividend分红历史：Tushare',
            'rankingMethod': ('本指数成分先满足近5个完整会计年度每年至少一笔已实施现金分红（同年多次合并），'
                              '再取dv_ttm>0者按原始值严格降序、代码升序破并列，最多前10'),
            'reasons': ([] if opened else ['本指数自身未严格满足周RSI6<20或行情日期不新鲜：清空旧项，不展示本指数榜']),
        }
        if not opened:
            boards.append(board)
            continue
        if snapshot_status != 'ok':
            board['status'] = snapshot_status
            board['reasons'] = [f'本指数已触发，但股息率快照{snapshot_status}：{snapshot_error or "数据不可用"}；锁空旧项，不伪装新榜']
            boards.append(board)
            continue

        eligible = []
        for constituent in constituents:
            record = (records or {}).get(constituent)
            dv = _dividend_record_yield(record)
            if dv is None:
                coverage['missingDividendCount'] += 1
                continue
            coverage['snapshotMatchedCount'] += 1
            if dv <= 0:
                coverage['nonPositiveDividendCount'] += 1
                continue
            coverage['validDividendCount'] += 1
            history = _cached_dividend_evidence(member_cache, constituent, effective)
            if history is None:
                coverage['missingDividendHistoryCount'] += 1
                continue
            if not history['qualified']:
                coverage['shortDividendHistoryCount'] += 1
                continue
            eligible.append({
                'indexCode': code, 'indexName': name, 'code': constituent,
                'name': str(names.get(constituent) or constituent), 'dvTtmRaw': dv,
                'tradeDate': record.get('tradeDate'), 'source': 'Tushare daily_basic.dv_ttm + dividend',
                'dividendYears': history['dividendYears'],
                'dividendYearCount': history['dividendYearCount'],
                'dividendHistoryLabel': history['label'],
                'dividendHistoryReason': history['reason'],
                'dividendHistoryDate': history['evidenceDate'],
                'dividendHistorySource': history['source'],
            })
        eligible.sort(key=lambda x: (-x['dvTtmRaw'], x['code']))
        coverage['longTermDividendCount'] = len(eligible)
        coverage['dividendCoveragePct'] = (round(coverage['validDividendCount'] / len(constituents) * 100, 2)
                                           if constituents else None)
        items = []
        for rank, item in enumerate(eligible[:INDEX_DIVIDEND_TOP_N], 1):
            items.append({k: v for k, v in {**item, 'rank': rank,
                                            'dvTtm': round(item['dvTtmRaw'], 4)}.items() if k != 'dvTtmRaw'})
        board.update({'status': 'ok', 'rankingLocked': False, 'count': len(items), 'items': items})
        board['reasons'] = [
            (f'成分{len(constituents)}只；正股息率{coverage["validDividendCount"]}只，其中连续5年分红{len(eligible)}只；'
             f'分红断档/不足{coverage["shortDividendHistoryCount"]}只，历史缺失{coverage["missingDividendHistoryCount"]}只；'
             f'实际展示{len(items)}只'),
            '同年年度/季度分红合并计1年；预案不算实施；历史未知不放行；不叠加形态、估值、市值或资金流门',
        ]
        if len(items) < INDEX_DIVIDEND_TOP_N:
            board['reasons'].append(f'长期分红合格候选不足10只，实际{len(items)}只，不凑数')
        boards.append(board)
    return boards


def _index_dividend_base(trade_date, data, member_cache=None, records=None,
                         snapshot_status='ok', snapshot_error=None):
    effective = _effective_batch_trade_date(trade_date, data)
    boards = _index_dividend_boards(data.get('broadObservation'), member_cache, records,
                                    effective, snapshot_status, snapshot_error)
    opened = [x for x in boards if x['open']]
    items = [item for board in boards for item in board['items']]
    return {
        'version': 117, 'tradeDate': effective, 'trade_date': effective,
        'visible': bool(opened), 'triggeredCount': len(opened),
        'triggeredIndices': [x['indexName'] for x in opened],
        'count': len(items), 'poolSize': sum(x['coverage']['memberCount'] for x in boards),
        'items': items, 'indexBoards': boards, 'requestedCountPerIndex': INDEX_DIVIDEND_TOP_N,
        'source': ('RSI6：既有六宽基同批行情与Wilder口径；成分：Tushare index_weight；'
                   '股息率：Tushare daily_basic.dv_ttm；连续性：Tushare dividend已实施现金分红'),
        'rankingMethod': ('逐指数独立严格RSI6<20开门；先要求近5个完整会计年度连续已实施现金分红，'
                          '再将本指数成分正dv_ttm按原始值降序取前10，代码升序破并列'),
        'reasons': ([f'{len(opened)}个宽基独立触发；只打开对应指数榜'] if opened else
                    ['六宽基各自均未严格满足新鲜当周动态RSI6<20；清空全部旧高股息项']),
        'note': ('20整不触发，其他指数触发不打开本指数榜。缺失/非数值/非正股息率不入选、不补0。'
                 '最近5个完整会计年度每年至少一笔已实施现金分红才可入选；同年年度/季度分红合并计1年，'
                 '预案不算实施，历史缺失、近5年断档、仅近一两年或几个季度突击分红均剔除。'
                 '无VCP/杯柄/平台/底部形态、价格位置、估值历史分位、阶段缩量、均线、市值、资金流或排雷门；'
                 '不做全市场混排或行业/概念分组。成分缓存快照日逐指数披露，历史成分未知时不伪造；TTM股息率非预测，高股息不等于安全或买点。'),
    }


def build_index_dividend_watch(pro, trade_date, data):
    """高股息唯一生产入口；先核验连续分红，失败/陈旧清旧，0步窗口不参与。"""
    effective = _effective_batch_trade_date(trade_date, data)
    base = _index_dividend_base(effective, data)
    data['dividendWatch'] = base
    if not base['visible']:
        print('  indexDividendWatch hidden: 六宽基均未严格RSI6<20，未请求成分或daily_basic')
        return
    mc = ensure_dividend_members(pro, effective)
    time.sleep(API_DELAY)
    try:
        snap = pro.daily_basic(trade_date=effective, fields='ts_code,trade_date,dv_ttm')
    except Exception as exc:
        data['dividendWatch'] = _index_dividend_base(
            effective, data, mc, {}, 'missing', f'daily_basic失败：{str(exc)[:220]}')
        return
    if snap is None or not len(snap):
        data['dividendWatch'] = _index_dividend_base(effective, data, mc, {}, 'missing', 'daily_basic为空')
        return
    records, snapshot_dates = {}, set()
    for _, row in snap.iterrows():
        code = str(row.get('ts_code') or '').upper()
        raw_date = row.get('trade_date')
        date = '' if raw_date is None or pd.isna(raw_date) else str(raw_date).replace('-', '')
        if date:
            snapshot_dates.add(date)
        if code:
            records[code] = {'tradeDate': date, 'dvTtm': _dividend_record_yield({'dvTtm': row.get('dv_ttm')})}
    if snapshot_dates != {effective}:
        actual = '、'.join(sorted(snapshot_dates)) or '缺失'
        data['dividendWatch'] = _index_dividend_base(
            effective, data, mc, records, 'stale',
            f'股息率快照日期{actual}不等于本批有效日{effective}')
        return

    opened_codes = [x['indexCode'] for x in _index_dividend_boards(
        data.get('broadObservation'), mc, {}, effective, 'missing') if x['open']]
    history_codes = set()
    for index_code in opened_codes:
        for code in (mc.get('members') or {}).get(index_code) or []:
            value = _dividend_record_yield(records.get(code))
            if value is not None and value > 0:
                history_codes.add(code)
    _, history_errors = ensure_dividend_histories(pro, effective, mc, history_codes)
    data['dividendWatch'] = _index_dividend_base(effective, data, mc, records)
    print(f'  indexDividendWatch: {data["dividendWatch"]["triggeredCount"]}个独立触发，'
          f'历史候选{len(history_codes)}只，历史接口异常{len(history_errors)}只，'
          f'各榜合计展示{data["dividendWatch"]["count"]}只（{effective}）')


def _index_dividend_summary(data):
    block = data.get('dividendWatch') or {}
    boards = [x for x in block.get('indexBoards') or [] if x.get('open')]
    if not boards:
        return ''
    parts = []
    for board in boards:
        leaders = '、'.join(f"{x['name']}{x['dvTtm']}%" for x in board['items'][:3]) or '暂无连续5年分红合格项'
        parts.append(f"{board['indexName']}周RSI6={board['weeklyRsi6']}（{board['asOf'] or '日期缺失'}）"
                     f"实际{board['count']}只：{leaders}")
    return '逐指数高股息防御（严格RSI6<20＋连续5年已实施现金分红）｜' + '｜'.join(parts) + '；高股息≠安全/买点'


# 任务108：RSI6进入20以下区域后，行业/概念按自身历史估值分位从低到高展示。
OVERSOLD_VALUE_MAX_PCT = 20.0
OVERSOLD_VALUE_MIN_COMMON = MIN_METRIC_COUNT
OVERSOLD_VALUE_MIN_COVERAGE = MIN_METRIC_COVERAGE
# 复用nightly已提交的vcp_cache.json，独立嵌套键保存；不改计划任务，也不覆盖其它缓存字段。
SECTOR_VALUATION_HISTORY_PATH = DIVIDEND_GROUP_CACHE_PATH
SECTOR_VALUATION_HISTORY_CACHE_KEY = 'sectorValuationHistory'
SECTOR_VALUATION_HISTORY_YEARS = 10
SECTOR_VALUATION_MIN_SAMPLES = MIN_HISTORY_SAMPLES
OVERSOLD_VALUE_METHOD = ('当前有效日真实成分股PE_TTM>0、PB>0分别取中位数；与自身历史有效月末中位数比较，'
                         'PE/PB各自有效数量≥5且覆盖率≥60%，历史样本分别至少24个（含当前点）；'
                         '双指标有效取历史分位均值，单指标有效按单指标排序，均无效置后。亏损/非正PE不进PE中位数。')


def _load_sector_valuation_history():
    container = _load_json_cache(SECTOR_VALUATION_HISTORY_PATH, {})
    return dict(container.get(SECTOR_VALUATION_HISTORY_CACHE_KEY) or {})


def _save_sector_valuation_history(history):
    container = _load_json_cache(SECTOR_VALUATION_HISTORY_PATH, {})
    container[SECTOR_VALUATION_HISTORY_CACHE_KEY] = history
    _save_json_cache(SECTOR_VALUATION_HISTORY_PATH, container)


def _sector_valuation_key(spec):
    return f"{spec['type']}:{spec['code']}"


def _daily_valuation_records(frame):
    records = {}
    if frame is None:
        return records
    for _, row in frame.iterrows():
        code = str(row.get('ts_code') or '').upper()
        if not _is_real_a_share_code(code):
            continue

        def number(key):
            value = row.get(key)
            if value is None or pd.isna(value):
                return None
            try:
                return float(value)
            except (TypeError, ValueError):
                return None

        records[code] = {'code': code, 'tradeDate': str(row.get('trade_date') or ''),
                         'close': number('close'), 'totalMv': number('total_mv'),
                         'peTtm': number('pe_ttm'), 'pb': number('pb')}
    return records


def _spec_membership_fingerprint(spec):
    members = sorted(spec.get('members') or [])
    return hashlib.sha256('|'.join(members).encode('utf-8')).hexdigest()


def _history_spec_needs_refresh(row, spec):
    if not row:
        return True
    expected = spec.get('membershipFingerprint')
    return bool(expected and row.get('membershipFingerprint') != expected)


def _update_sector_valuation_history(pro, trade_date, specs):
    """按日期×组键增量补样；已有日期缺新组键同样请求，绝不复制旧错代码记录。"""
    cache = _load_sector_valuation_history()
    rows = dict(cache.get('rows') or {})
    cache.update({'version': 2, 'frequency': 'month_end',
                  'membershipBasis': 'current_constituents_non_pit',
                  'survivorshipBias': True, 'minSamples': SECTOR_VALUATION_MIN_SAMPLES,
                  'rows': rows, 'fetchError': None})
    start = (pd.Timestamp(trade_date) - pd.DateOffset(years=SECTOR_VALUATION_HISTORY_YEARS)).strftime('%Y%m%d')
    previous_month_end = (pd.Timestamp(trade_date).replace(day=1) - pd.Timedelta(days=1)).strftime('%Y%m%d')
    try:
        time.sleep(API_DELAY)
        cal = pro.trade_cal(exchange='SSE', start_date=start, end_date=previous_month_end, is_open='1')
        dates = month_end_sample_dates([] if cal is None else cal['cal_date'].tolist(), trade_date,
                                       SECTOR_VALUATION_HISTORY_YEARS)
    except Exception as exc:
        cache['fetchError'] = f'trade_cal失败：{str(exc)[:200]}'
        _save_sector_valuation_history(cache)
        return cache
    missing = [date for date in dates
               if any(_history_spec_needs_refresh((rows.get(date) or {}).get(_sector_valuation_key(spec)), spec)
                      for spec in specs)]
    added = 0
    added_keys = 0
    for date in missing:
        try:
            time.sleep(API_DELAY)
            frame = pro.daily_basic(trade_date=date, fields='ts_code,trade_date,pe_ttm,pb')
            if frame is None or not len(frame):
                raise RuntimeError('daily_basic为空')
            records = _daily_valuation_records(frame)
            if not records or {r['tradeDate'] for r in records.values()} != {date}:
                raise RuntimeError('daily_basic日期不一致')
            existing = dict(rows.get(date) or {})
            changed = 0
            for spec in specs:
                key = _sector_valuation_key(spec)
                if not _history_spec_needs_refresh(existing.get(key), spec):
                    continue
                snapshot = dict(group_valuation_snapshot(spec['members'], records), tradeDate=date)
                if spec.get('membershipFingerprint'):
                    snapshot['membershipFingerprint'] = spec['membershipFingerprint']
                existing[key] = snapshot
                changed += 1
            if changed:
                rows[date] = existing
                added += 1
                added_keys += changed
                cache['updated'] = trade_date
                _save_sector_valuation_history(cache)
        except Exception as exc:
            cache['fetchError'] = f'{date}采样失败，停止本轮历史请求并保留既有缓存：{str(exc)[:200]}'
            break
    cache['lastRequestedMonthEnds'] = len(missing)
    cache['lastAddedMonthEnds'] = added
    cache['lastAddedGroupKeys'] = added_keys
    cache['updated'] = trade_date
    _save_sector_valuation_history(cache)
    return cache


def _oversold_value_extreme_active(data):
    lw = data.get('longWindow') or {}
    return bool(lw.get('window') == 'open' and lw.get('windowType') == 'extreme_rebound'
                and (lw.get('extremeRebound') or {}).get('active') is True)


RSI6_DIVIDEND_TOP_N = 20


def _rsi6_dividend_top20_base(trade_date, active):
    return {
        'visible': bool(active), 'tradeDate': trade_date, 'snapshotDate': None,
        'snapshotDates': [], 'status': 'missing' if active else 'not_requested',
        'rankingLocked': bool(active), 'snapshotError': None,
        'requestedCount': RSI6_DIVIDEND_TOP_N, 'count': 0, 'eligibleCount': 0,
        'excludedCount': 0, 'excludedItems': [], 'remainingCandidateCount': 0,
        'mineCoverageStatus': 'missing', 'snapshotRows': 0, 'items': [],
        'marketScope': '同一有效交易日沪深北真实全A股；不限宽基/VCP池，排除指数、ETF与B股',
        'source': 'Tushare daily_basic.dv_ttm（股息率TTM，%）',
        'rankingMethod': ('仅有效dv_ttm>0参与；先按原始dv_ttm降序、代码升序确定原始名次，'
                          '再剔除既有排雷明确命中项并由后续候选顺延补足前20；不按PE/PB、概念或市值过滤'),
        'reasons': ([] if active else ['现行RSI6极端强制开窗未触发：不请求daily_basic，清空旧Top20且不展示']),
        'note': ('股息率TTM为历史滚动口径，不是预测；高股息不等于安全或买点。'
                 '警惕一次性/特别分红、分红持续性、基本面与除权风险。'
                 '明确命中排雷剔除并顺延补足；未覆盖仅标未核验，已覆盖未命中不代表无风险。'
                 '排雷数据整体缺失时不擅自剔除，全部标未核验。ST未命中保留并继续标ST，明确命中剔除。'),
    }


def _is_real_a_share_code(code):
    """daily_basic理论为股票横截面；仍显式排除测试或异常混入的指数、ETF、B股。"""
    code = str(code or '').upper()
    if code.endswith('.SH'):
        return code.startswith(('600', '601', '603', '605', '688', '689'))
    if code.endswith('.SZ'):
        return code.startswith(('000', '001', '002', '003', '300', '301', '302'))
    if code.endswith('.BJ'):
        return code.startswith(('43', '83', '87', '88', '92'))
    return False


def build_rsi6_dividend_top20(pro, trade_date, data):
    """原始高息序先剔除明确排雷命中再取Top20；失败/陈旧锁榜且绝不留旧项。"""
    effective = _effective_batch_trade_date(trade_date, data)
    active = _oversold_value_extreme_active(data)
    block = _rsi6_dividend_top20_base(effective, active)
    dividend_watch = dict(data.get('dividendWatch') or {})
    dividend_watch['rsi6Top20'] = block
    data['dividendWatch'] = dividend_watch
    if not active:
        print('  rsi6DividendTop20 hidden: 非现行RSI6极端强制开窗，未请求daily_basic')
        return

    snap = None
    try:
        time.sleep(API_DELAY)
        snap = pro.daily_basic(
            trade_date=effective,
            fields='ts_code,trade_date,close,total_mv,dv_ttm,pe_ttm,pb')
    except Exception as exc:
        block['snapshotError'] = str(exc)[:240]
        block['reasons'] = [f'全A daily_basic失败，Top20锁榜并清空旧清单：{block["snapshotError"]}']
        print(f'  Warning: rsi6DividendTop20 daily_basic failed (locked): {exc}')
        return
    if snap is None or not len(snap):
        block['reasons'] = [f'全A daily_basic为空（{effective}），Top20锁榜并清空旧清单']
        return

    def number(row, key):
        value = row.get(key)
        if value is None or pd.isna(value):
            return None
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    records = {}
    snapshot_dates = set()
    for _, row in snap.iterrows():
        code = str(row.get('ts_code') or '').upper()
        if not _is_real_a_share_code(code):
            continue
        raw_date = row.get('trade_date')
        date = '' if raw_date is None or pd.isna(raw_date) else str(raw_date)
        if date:
            snapshot_dates.add(date)
        records[code] = {
            'code': code, 'tradeDate': date, 'close': number(row, 'close'),
            'totalMv': number(row, 'total_mv'), 'dvTtm': number(row, 'dv_ttm'),
            'peTtm': number(row, 'pe_ttm'), 'pb': number(row, 'pb'),
        }
    block['snapshotRows'] = len(records)
    block['snapshotDates'] = sorted(snapshot_dates)
    block['snapshotDate'] = max(snapshot_dates) if snapshot_dates else None
    if snapshot_dates != {effective}:
        actual = '、'.join(sorted(snapshot_dates)) or '缺失'
        block['status'] = 'stale'
        block['reasons'] = [f'全A快照日期{actual}不等于本批有效日{effective}，Top20锁榜并清空旧清单；不把旧日期伪装成当前']
        return

    cache = _load_json_cache(DIVIDEND_GROUP_CACHE_PATH, {})
    stock_info = cache.get('stock_info') or {}
    stock_industry = cache.get('stock_industry') or {}
    sw_industry = {}
    for group in cache.get('sw_list') or []:
        for code in (cache.get('sw_members') or {}).get(group.get('code')) or []:
            sw_industry.setdefault(code, group.get('name'))
    raw_mine_watch = data.get('mineWatch')
    mine_available = isinstance(raw_mine_watch, dict) and ('items' in raw_mine_watch or 'checkedCodes' in raw_mine_watch)
    mine_watch = raw_mine_watch if mine_available else {}
    mine_map = {x.get('code'): x for x in mine_watch.get('items') or [] if x.get('code')}
    checked_codes = set(mine_watch.get('checkedCodes') or []) | set(mine_map)
    block['mineCoverageStatus'] = 'ok' if mine_available else 'missing'

    eligible = [r for r in records.values() if r['dvTtm'] is not None and r['dvTtm'] > 0]
    eligible.sort(key=lambda r: (-r['dvTtm'], r['code']))
    block['eligibleCount'] = len(eligible)
    candidates = []
    excluded_items = []
    for original_rank, row in enumerate(eligible, 1):
        code = row['code']
        name = str((stock_info.get(code) or {}).get('name') or '名称缺失')
        industry = stock_industry.get(code) or (stock_info.get(code) or {}).get('industry') or sw_industry.get(code) or '行业未标注'
        mine = mine_map.get(code)
        mine_types = list((mine or {}).get('types') or [])
        mine_details = list((mine or {}).get('details') or [])
        explicit_hit = bool(mine and (mine_types or mine_details))
        covered = mine_available and code in checked_codes
        if not mine_available:
            mine_note = '既有排雷数据整体缺失，未核验'
        elif explicit_hit:
            mine_note = '既有排雷明确命中：' + ('、'.join(mine_types) or '详见命中明细')
        elif covered:
            mine_note = '既有排雷已覆盖，未命中既有规则（不代表无风险）'
        else:
            mine_note = '既有排雷未覆盖，未核验'
        total_mv = row['totalMv']
        item = {
            'originalRank': original_rank, 'code': code, 'name': name, 'industry': str(industry),
            'dvTtm': round(row['dvTtm'], 4), 'peTtm': round(row['peTtm'], 4) if row['peTtm'] is not None else None,
            'pb': round(row['pb'], 4) if row['pb'] is not None else None,
            'close': round(row['close'], 4) if row['close'] is not None else None,
            'totalMv': round(total_mv, 2) if total_mv is not None else None,
            'totalMvYi': round(total_mv / 10000, 2) if total_mv is not None else None,
            'tradeDate': row['tradeDate'], 'isST': 'ST' in name.upper(),
            'mineCovered': covered, 'mineTypes': mine_types, 'mineDetails': mine_details,
            'mineStatus': 'hit' if explicit_hit else 'clear' if covered else 'unchecked', 'mineNote': mine_note,
            'source': 'Tushare daily_basic.dv_ttm',
        }
        if explicit_hit:
            detail = '；'.join(str(x.get('detail') or x.get('type') or '明确命中') for x in mine_details)
            reason = '明确命中既有排雷：' + ('、'.join(mine_types) or '命中明细') + (f'（{detail}）' if detail else '')
            excluded_items.append(dict(item, reason=reason))
        else:
            candidates.append(item)

    items = []
    for rank, item in enumerate(candidates[:RSI6_DIVIDEND_TOP_N], 1):
        items.append(dict(item, rank=rank))
    block.update({'status': 'ok', 'rankingLocked': False, 'count': len(items), 'items': items,
                  'excludedCount': len(excluded_items), 'excludedItems': excluded_items,
                  'remainingCandidateCount': len(candidates)})
    exclusion_summary = '、'.join(f"{x['code']}（原#{x['originalRank']}：{x['reason']}）" for x in excluded_items)
    block['reasons'] = [
        (f'全A有效dv_ttm>0共{len(eligible)}只；明确命中排雷剔除{len(excluded_items)}只，'
         f'剩余候选{len(candidates)}只，后续候选自动顺延，实际展示{len(items)}只'),
    ]
    if exclusion_summary:
        block['reasons'].append('剔除代码/原因：' + exclusion_summary)
    if not mine_available:
        block['reasons'].append('既有排雷数据整体缺失：未把未知当成未命中或无风险，不剔除候选，所有项目标未核验')
    if len(items) < RSI6_DIVIDEND_TOP_N:
        block['reasons'].append(f'候选不足或数据限制，实际{len(items)}只，不足20不凑数')
    print(f'  rsi6DividendTop20: {len(items)}只（原始有效{len(eligible)}只，排雷剔除{len(excluded_items)}只，'
          f'剩余候选{len(candidates)}只，{effective}）')


def _rsi6_dividend_top20_summary(data):
    block = (data.get('dividendWatch') or {}).get('rsi6Top20') or {}
    if not (_oversold_value_extreme_active(data) and block.get('visible')):
        return ''
    if block.get('status') != 'ok':
        detail = '；'.join(block.get('reasons') or ['快照缺失'])
        return f'全A股息率TTM Top20：{detail}；高股息≠安全/买点'
    leaders = '、'.join(f"{x['name']}{x['dvTtm']}%" for x in (block.get('items') or [])[:3]) or '无有效项'
    excluded = block.get('excludedCount', 0)
    filter_text = (f'明确命中排雷剔除{excluded}只并顺延补足' if excluded else
                   '无明确排雷命中剔除；未覆盖仅标未核验')
    if block.get('mineCoverageStatus') == 'missing':
        filter_text = '排雷数据整体缺失，未剔除且全部标未核验'
    return (f"全A股息率TTM Top20（{block.get('snapshotDate')}，实际{block.get('count', 0)}只）：{leaders}"
            f'｜{filter_text}；完整榜见板块RSI6区域；高股息≠安全/买点')


def build_oversold_value_directions(pro, trade_date, data):
    """行业/大概念按自身历史估值分位低→高；历史不足明示，不回退横截面。"""
    effective = _effective_batch_trade_date(trade_date, data)
    extreme_active = _oversold_value_extreme_active(data)
    base = {
        'visible': extreme_active, 'tradeDate': effective, 'snapshotDate': None,
        'valuationStatus': 'missing', 'valuationError': None,
        'source': ('申万sw_list/sw_members与同花顺真实现行A股成分；估值专用oversoldConceptMembers独立缓存，'
                   'Tushare ths_member优先、公开概念页h3身份核验及全分页兜底；'
                   'Tushare daily_basic当前有效日及真实月末按日期×组键增量采样；不沿用旧海外指数成分'),
        'valuationMethod': OVERSOLD_VALUE_METHOD,
        'rankingMethod': ('PE/PB自身历史分位均有效取二者平均作为综合估值分位，从低到高；'
                          '仅一个有效按单一指标并标注；均无效置后标历史样本不足或覆盖不足；不按RSI6排序。'),
        'maxPct': OVERSOLD_VALUE_MAX_PCT, 'minCommon': OVERSOLD_VALUE_MIN_COMMON,
        'minCoverage': OVERSOLD_VALUE_MIN_COVERAGE,
        'industries': [], 'concepts': [],
        'counts': {'industryCount': 0, 'conceptCount': 0, 'directionCount': 0,
                   'leaderCount': 0, 'evaluatedGroupCount': 0, 'rsiInsufficientGroupCount': 0,
                   'insufficientCoverageGroupCount': 0, 'highValuationGroupCount': 0,
                   'rankedGroupCount': 0, 'insufficientHistoryGroupCount': 0},
        'reasons': [], 'coverage': {},
        'historySampling': {'frequency': 'month_end', 'years': SECTOR_VALUATION_HISTORY_YEARS,
                            'minSamples': SECTOR_VALUATION_MIN_SAMPLES, 'cachedMonthEnds': 0,
                            'historyStart': None, 'historyEnd': None, 'membershipBasis': 'current_constituents_non_pit',
                            'pit': False, 'survivorshipBias': True, 'fetchError': None},
        'note': ('仅在任一六宽基当周动态RSI6进入20以下区域时展示；本模块不反向影响longWindow。'
                 '估值按自身历史中位数分位低→高，不是当日全A横截面分位，也不按RSI6超跌排序。'
                 '历史月末采样按现行成分回溯，非PIT，存在生存者偏差；历史样本不足明确披露，不伪造、不充数。'
                 'daily_basic有效时龙头按total_mv总市值前2；失败或陈旧时用既有circ_mv流通市值排序并明确非总市值，'
                 '无市值不凑数。估值与排雷仅为参考，不变成入围门；既有排雷未覆盖不等于无风险。'),
    }
    data['oversoldValueDirections'] = base
    if not extreme_active:
        base['reasons'] = ['当周动态RSI6进入20以下区域未触发：不请求估值数据，清空旧名单且不展示']
        print('  oversoldValueDirections hidden: 当周动态RSI6未进入20以下区域，未请求估值数据')
        return

    cache = _load_json_cache(DIVIDEND_GROUP_CACHE_PATH, {})
    ths_index = cache.get('ths_index') or {}
    original_concepts = cache.get('concepts') or []
    repaired_names = {x.get('name') for x in original_concepts if x.get('name') in OVERSOLD_CONCEPT_SOURCES}
    member_records, member_errors = {}, {}
    if repaired_names:
        member_records, member_errors = ensure_oversold_concept_members(
            pro, effective, cache,
            save_cache=lambda updated: _save_json_cache(DIVIDEND_GROUP_CACHE_PATH, updated),
            names=repaired_names)
        cache = dict(cache, oversoldConceptMembers=member_records,
                     oversoldConceptMemberErrors=member_errors)
        base['reasons'].append(f'估值专用真实A股概念映射{len(member_records)}/{len(repaired_names)}组；'
                               '不使用旧海外指数成分或旧零覆盖历史键')

    def concept_spec(concept):
        name = concept.get('name')
        if name in repaired_names:
            source = OVERSOLD_CONCEPT_SOURCES[name]
            record = member_records.get(name) or {}
            error = member_errors.get(name) or {}
            members = {code for code in record.get('members') or [] if _is_real_a_share_code(code)}
            spec = {'type': 'concept', 'code': source['code'], 'name': name,
                    'indexName': source['indexName'], 'queryCode': source['queryCode'],
                    'members': members, 'membershipSource': record.get('source'),
                    'membershipAsOf': record.get('asOf'), 'membershipRetrievedAt': record.get('retrievedAt'),
                    'membershipError': (error or {}).get('error')}
            spec['membershipFingerprint'] = _spec_membership_fingerprint(spec)
            return spec
        code = concept.get('code') or ths_index.get(name)
        members = {member for member in (cache.get('ths_members') or {}).get(code) or []
                   if _is_real_a_share_code(member)}
        spec = {'type': 'concept', 'code': code, 'name': name, 'indexName': name,
                'members': members, 'membershipSource': 'Tushare ths_member既有A股缓存',
                'membershipAsOf': cache.get('trade_date'), 'membershipError': None}
        spec['membershipFingerprint'] = _spec_membership_fingerprint(spec)
        return spec

    specs = ([{'type': 'industry', 'code': x['code'], 'name': x['name'],
               'members': {member for member in (cache.get('sw_members') or {}).get(x['code']) or []
                           if _is_real_a_share_code(member)}}
              for x in cache.get('sw_list') or []]
             + [concept_spec(x) for x in original_concepts if x.get('code') or ths_index.get(x.get('name'))])
    base['membershipCoverage'] = {'repairedConceptCount': len(member_records),
                                  'failedConceptCount': len(member_errors), 'errors': member_errors}
    base['coverage'] = {'groupTotal': len(specs), 'snapshotRows': 0, 'stale': False, 'insufficientGroups': []}
    snap = None
    try:
        time.sleep(API_DELAY)
        snap = pro.daily_basic(trade_date=effective,
                               fields='ts_code,trade_date,close,total_mv,pe_ttm,pb')
    except Exception as exc:
        base['valuationError'] = str(exc)[:240]
        base['reasons'].append(f'当前全A daily_basic失败，估值标缺失且不影响开窗或股息Top20：{base["valuationError"]}')
        print(f'  Warning: sector historical valuation current snapshot failed: {exc}')
    if snap is None or not len(snap):
        if not base['valuationError']:
            base['reasons'].append(f'当前全A daily_basic为空（{effective}），估值标缺失且不影响开窗或股息Top20')
        snap = None

    records = _daily_valuation_records(snap)
    snapshot_dates = {r['tradeDate'] for r in records.values() if r['tradeDate']}
    base['coverage']['snapshotRows'] = len(records)
    base['snapshotDate'] = max(snapshot_dates) if snapshot_dates else None
    if records:
        if snapshot_dates != {effective}:
            actual = '、'.join(sorted(snapshot_dates)) or '缺失'
            base['valuationStatus'] = 'stale'
            base['coverage']['stale'] = True
            base['reasons'].append(f'估值快照日期{actual}不等于本批有效日{effective}，当前中位数与历史分位均标缺失，不用旧快照')
            records = {}
        else:
            base['valuationStatus'] = 'ok'

    history_cache = (_update_sector_valuation_history(pro, effective, specs) if records else
                     _load_sector_valuation_history())
    history_rows = history_cache.get('rows') or {}
    dates = sorted(history_rows)
    base['historySampling'].update({
        'cachedMonthEnds': len(dates), 'historyStart': dates[0] if dates else None,
        'historyEnd': dates[-1] if dates else None, 'fetchError': history_cache.get('fetchError'),
        'lastRequestedMonthEnds': history_cache.get('lastRequestedMonthEnds', 0),
        'lastAddedMonthEnds': history_cache.get('lastAddedMonthEnds', 0),
        'lastAddedGroupKeys': history_cache.get('lastAddedGroupKeys', 0),
    })
    if history_cache.get('fetchError'):
        base['reasons'].append('历史估值缓存增量：' + history_cache['fetchError'])

    stock_info = cache.get('stock_info') or {}
    circ_mv = cache.get('circ_mv') or {}
    mine_watch = data.get('mineWatch') or {}
    mine_map = {x.get('code'): x for x in mine_watch.get('items') or []}
    checked_codes = set(mine_watch.get('checkedCodes') or []) | set(mine_map)

    def leaders_for(spec):
        members = sorted(spec['members'])
        if records:
            rows = [records[code] for code in members if code in records]
            leader_rows = sorted((r for r in rows if r.get('totalMv') is not None),
                                 key=lambda r: (-r['totalMv'], r['code']))[:2]
            leader_sort = 'daily_basic.total_mv总市值降序，代码升序打破并列'
        else:
            leader_rows = []
            for code in members:
                value = circ_mv.get(code)
                if value is not None:
                    leader_rows.append({'code': code, 'tradeDate': None, 'close': None,
                                        'totalMv': None, 'peTtm': None, 'pb': None, 'circMv': float(value)})
            leader_rows = sorted(leader_rows, key=lambda r: (-r['circMv'], r['code']))[:2]
            leader_sort = 'daily_basic缺失；vcp_cache.circ_mv既有流通市值降序（非总市值）'
        leaders = []
        for row in leader_rows:
            code = row['code']
            name = str((stock_info.get(code) or {}).get('name') or code)
            mine = mine_map.get(code)
            covered = code in checked_codes
            types = list((mine or {}).get('types') or [])
            details = list((mine or {}).get('details') or [])
            note = (('既有排雷命中：' + '、'.join(types)) if mine else
                    '既有排雷已覆盖，未命中既有规则（不代表无风险）' if covered else '既有排雷未覆盖')
            pe, pb, mv = row.get('peTtm'), row.get('pb'), row.get('totalMv')
            leaders.append({'code': code, 'name': name, 'close': row.get('close'),
                            'peTtm': pe, 'pb': pb,
                            'peStatus': '估值快照缺失' if pe is None else '亏损/非正PE，未计入组内PE中位数' if pe <= 0 else '有效PE',
                            'pbStatus': '估值快照缺失' if pb is None else '有效PB',
                            'totalMv': mv, 'totalMvYi': round(mv / 10000, 2) if mv is not None else None,
                            'circMv': circ_mv.get(code), 'isST': 'ST' in name.upper(),
                            'tradeDate': row.get('tradeDate'), 'mineCovered': covered,
                            'mineTypes': types, 'mineDetails': details, 'mineNote': note})
        return leaders, leader_sort

    groups = []
    for spec in specs:
        current = dict(group_valuation_snapshot(spec['members'], records), tradeDate=effective)
        history = [history_rows[date].get(_sector_valuation_key(spec)) for date in dates]
        history = [row for row in history if not _history_spec_needs_refresh(row, spec)]
        position = history_valuation_position(current, history)
        leaders, leader_sort = leaders_for(spec)
        reason = position['historyReason']
        if spec.get('membershipError'):
            reason += f'；真实A股成分恢复失败：{spec["membershipError"]}'
        groups.append({**{k: v for k, v in spec.items() if k not in ('members', 'membershipFingerprint')}, **position,
                       'leaders': leaders, 'leaderSortMethod': leader_sort,
                       'leaderNote': leader_sort if len(leaders) == 2 else f'可用市值成员仅{len(leaders)}只，不凑数',
                       'valuationReferenceOnly': True, 'peCrossPct': None, 'pbCrossPct': None,
                       'historyReason': reason, 'reason': reason})
    sort_key = lambda g: (g['compositeHistoryPct'] is None,
                          g['compositeHistoryPct'] if g['compositeHistoryPct'] is not None else 999,
                          g['type'], g['code'])
    groups.sort(key=sort_key)
    industries = [g for g in groups if g['type'] == 'industry']
    concepts = [g for g in groups if g['type'] == 'concept']
    base['industries'], base['concepts'] = industries, concepts
    base['counts'] = {
        'industryCount': len(industries), 'conceptCount': len(concepts),
        'directionCount': len(groups), 'leaderCount': sum(len(g['leaders']) for g in groups),
        'evaluatedGroupCount': len(specs), 'rsiInsufficientGroupCount': 0,
        'insufficientCoverageGroupCount': sum(g['historyStatus'] == 'coverage_insufficient' for g in groups),
        'snapshotMissingGroupCount': sum(g['historyStatus'] == 'snapshot_missing' for g in groups),
        'highValuationGroupCount': 0,
        'rankedGroupCount': sum(g['rankEligible'] for g in groups),
        'insufficientHistoryGroupCount': sum(g['historyStatus'] == 'insufficient' for g in groups),
    }
    base['coverage']['insufficientGroups'] = [
        {'type': g['type'], 'code': g['code'], 'name': g['name'], 'memberCount': g['memberCount'],
         'membershipSource': g.get('membershipSource'), 'membershipAsOf': g.get('membershipAsOf'),
         'membershipError': g.get('membershipError'), 'reason': g['historyReason']}
        for g in groups if not g['rankEligible']]
    base['reasons'].append(
        f'{len(groups)}个行业/大概念按自身历史估值分位低→高；可排{base["counts"]["rankedGroupCount"]}组，'
        f'历史样本不足{base["counts"]["insufficientHistoryGroupCount"]}组，'
        f'覆盖不足{base["counts"]["insufficientCoverageGroupCount"]}组，'
        f'当前有效快照缺失{base["counts"]["snapshotMissingGroupCount"]}组')
    print(f'  oversoldValueDirections: 行业{len(industries)}组/概念{len(concepts)}组，'
          f'历史估值可排{base["counts"]["rankedGroupCount"]}组，缓存月末{len(dates)}个，估值{base["valuationStatus"]}（{effective}）')


def _oversold_value_directions_summary(data):
    """自身历史估值分位低→高摘要；历史不足明示，不回退横截面或RSI排序。"""
    block = data.get('oversoldValueDirections') or {}
    if not (_oversold_value_extreme_active(data) and block.get('visible')):
        return ''

    def groups_text(groups):
        ranked = [g for g in groups if g.get('compositeHistoryPct') is not None]
        if not ranked:
            return '历史样本不足或当前估值缺失，暂无可排组'
        return '、'.join(f"{g['name']}[综合{g['compositeHistoryPct']}%"
                         f"{'·单指标' if g.get('valuationRankBasis') == 'single' else ''}]" for g in ranked[:8])

    insufficient = (block.get('counts') or {}).get('insufficientHistoryGroupCount') or 0
    suffix = f'｜{insufficient}组历史样本不足' if insufficient else ''
    return ('板块估值（PE/PB自身历史分位低→高，非横截面、非RSI排序）｜行业：'
            + groups_text(block.get('industries') or []) + '｜大概念：'
            + groups_text(block.get('concepts') or []) + suffix
            + '｜现行成分回溯非PIT、有生存者偏差；估值仅参考，非操作买卖建议')


def _vcp_swing_highs(bars, k):
    """bars: 升序 [(date, high, low, close, vol)]；返回摆动高点下标（前后 k 根内最高）。"""
    idx = []
    for i in range(k, len(bars) - k):
        h = bars[i][1]
        if h >= max(b[1] for b in bars[i - k:i + k + 1]):
            idx.append(i)
    return idx


def _vcp_level(bars, win, k):
    """单级别 VCP 判定：收缩序列递减 + 量能递减 + 右侧缩量 + 枢轴/距买点。

    返回 dict 或 None（历史不足/摆动点不足）。
    """
    bars = bars[-win:]
    if len(bars) < 12:
        return None
    sh = _vcp_swing_highs(bars, k)
    if len(sh) < VCP_MIN_CONTRACTIONS + 1:
        return None
    sh = sh[-(VCP_MIN_CONTRACTIONS + 3):]   # 最多取最近 5 个摆动高点 → 4 段收缩
    depths, seg_vols = [], []
    for a, b in zip(sh, sh[1:]):
        hi = bars[a][1]
        lo = min(x[2] for x in bars[a:b + 1])
        if hi <= 0:
            return None
        depths.append((hi - lo) / hi * 100)
        seg_vols.append(sum(x[4] for x in bars[a:b + 1]) / (b - a + 1))
    if len(depths) < VCP_MIN_CONTRACTIONS:
        return None
    dec = (all(depths[i + 1] <= depths[i] * VCP_DECAY_TOL for i in range(len(depths) - 1))
           and depths[-1] < depths[0])
    vol_ratio = seg_vols[-1] / seg_vols[0] if seg_vols[0] > 0 else 1.0
    vol_trend = '递减' if vol_ratio <= 0.9 else ('放大' if vol_ratio >= 1.15 else '持平')
    avg_all = sum(x[4] for x in bars) / len(bars)
    right = sum(x[4] for x in bars[-3:]) / 3
    right_shrink = right < avg_all if avg_all > 0 else False
    pivot = bars[sh[-1]][1]
    close = bars[-1][3]
    dist = (pivot / close - 1) * 100 if close > 0 else 999
    formed = dec and vol_trend == '递减'
    return {'contractions': [round(x, 1) for x in depths],
            'count': len(depths), 'decreasing': bool(dec),
            'volTrend': vol_trend, 'rightShrink': bool(right_shrink),
            'pivot': round(pivot, 2), 'distPct': round(dist, 1),
            'formed': bool(formed)}


PATTERN_TAIL_VOL_MAX = 1.35  # 任务96多样本校准：温和末端放量共享上限，平台/杯柄/旗形一致
PLATFORM_RALLY_VOL_MAX = 0.95  # 抬升后平台日均量须比拉升段至少低5%，底部平台型不追加此门


def _vol_shrink_ok(vols, tail_max=PATTERN_TAIL_VOL_MAX, tail_shrink=0.85, decline_min=0.6):
    """大比例缩量判定（2026-10-01 第三轮③，用户口径）：5 段均量相邻递减对占比≥60%
    或末段均量/全程均量 ≤0.85，二者必居其一（强制缩量，斜率旁路已删除）；
    允许后期温和放量——末段/全程 ≤tail_max（任务96共享上限1.35），超出=异常放量拒。
    返回 (ok, tail_ratio)。平台/杯柄/旗形统一套用。"""
    n = len(vols)
    if n < 4:
        return False, 9.0
    avg = sum(vols) / n
    if avg <= 0:
        return False, 9.0
    q = max(1, n // 5)
    parts = [vols[i * q:(i + 1) * q] for i in range(4)] + [vols[4 * q:]]
    sv = [sum(p) / len(p) for p in parts if p]
    tail_ratio = sv[-1] / avg
    if tail_ratio > tail_max:
        return False, round(tail_ratio, 3)
    pairs = sum(1 for i in range(len(sv) - 1) if sv[i + 1] < sv[i])
    decline_ok = len(sv) > 1 and pairs / (len(sv) - 1) >= decline_min
    return bool(decline_ok or tail_ratio <= tail_shrink), round(tail_ratio, 3)


def _platform_contraction_ok(seg_amps):
    """平台三段严格收缩：相邻10%容差，末段必须小于首段。"""
    return bool(len(seg_amps) == 3 and seg_amps[2] < seg_amps[0]
                and all(seg_amps[i + 1] <= seg_amps[i] * MINERVINI_VCP_TOL
                        for i in range(2)))


def _platform_contraction_practical_ok(seg_amps):
    """任务98b平台务实收缩：最多一次温和反复，单次≤前次1.25，末段<首段。"""
    if len(seg_amps) != 3 or not seg_amps[2] < seg_amps[0]:
        return False
    strict_marks = [seg_amps[i + 1] <= seg_amps[i] * MINERVINI_VCP_TOL for i in range(2)]
    return bool(sum(not x for x in strict_marks) <= VCP_PRACTICAL_MAX_EXPANSIONS
                and all(seg_amps[i + 1] <= seg_amps[i] * VCP_PRACTICAL_TOL for i in range(2)))


def _vcp_platform(bars, min_days=10, max_days=50, max_amp=0.14, min_rise=0.10, dist_gate=None,
                  tail_vol_max=None, rise_max=None, trend60_min=None, practical=False,
                  dist_high250=None):
    """平台候选入口；严格/务实收缩优先，深度回撤后的内部底部平台走独立律动路径。

    平台量能有律动、可温和放大，不错套VCP的总体缩量门；旧调用默认行为不变。
    """
    modes = ('strict', 'practical') if practical else ('strict',)
    for mode in modes:
        candidate = _vcp_platform_once(
            bars, min_days=min_days, max_days=max_days, max_amp=max_amp, min_rise=min_rise,
            dist_gate=dist_gate, tail_vol_max=tail_vol_max, rise_max=rise_max,
            trend60_min=trend60_min, contraction_mode=mode)
        if candidate:
            return candidate
    if dist_high250 is not None and dist_high250 <= -15:
        return _bottom_platform_rhythmic(bars, min_days=min_days, max_days=max_days,
                                        dist_gate=dist_gate)
    return None


def _bottom_platform_rhythmic(bars, min_days=10, max_days=50, dist_gate=None):
    """内部底部平台：距一年高点已≥15%，10~50日、振幅≤15%，平台未破前低。

    平台/前20日均量≤1.15且末段/首段≤1.40，允许量能律动和温和放大；
    不强制VCP式总体缩量或机械三段价格收缩。
    """
    if len(bars) < min_days + 70:
        return None
    close = bars[-1][3]
    if close <= 0:
        return None
    best = None
    for n in range(max_days, min_days - 1, -1):
        plat = bars[-n:]
        hi, lo = max(x[1] for x in plat), min(x[2] for x in plat)
        if lo <= 0 or (hi - lo) / lo > 0.15:
            continue
        prior = bars[-(n + 60):-n]
        prior_low = min(x[2] for x in prior)
        if prior_low <= 0 or lo < prior_low * 0.98:
            continue
        rally = bars[-(n + 20):-n]
        rally_vol = sum(x[4] for x in rally) / len(rally)
        plat_vol = sum(x[4] for x in plat) / n
        if rally_vol <= 0 or plat_vol > rally_vol * 1.15:
            continue
        seg = n // 3
        seg_amps, seg_vols = [], []
        for i in range(3):
            part = plat[i * seg:(i + 1) * seg] if i < 2 else plat[i * seg:]
            part_lo = min(x[2] for x in part)
            seg_amps.append((max(x[1] for x in part) - part_lo) / part_lo)
            seg_vols.append(sum(x[4] for x in part) / len(part))
        if seg_vols[0] <= 0 or seg_vols[-1] > seg_vols[0] * 1.40:
            continue
        dist = (hi / close - 1) * 100
        cand = {'type': '底部平台型', 'days': n, 'amplitude': round((hi - lo) / lo * 100, 1),
                'riseFromLow': round((plat[0][3] / prior_low - 1) * 100, 1),
                'tailRatio': round(seg_vols[-1] / plat_vol, 2),
                'volRatio': round(plat_vol / rally_vol, 2),
                'segAmps': [round(x * 100, 1) for x in seg_amps],
                'contractionMode': 'rhythmic', 'volumePolicy': 'rhythmic_mild_expansion',
                'pivot': round(hi, 2), 'distPct': round(dist, 1), 'formed': True}
        if dist_gate is None:
            return cand
        if best is None:
            best = cand
        if dist_gate[0] <= dist <= dist_gate[1]:
            return cand
    return best


def _vcp_platform_once(bars, min_days=10, max_days=50, max_amp=0.14, min_rise=0.10, dist_gate=None,
                       tail_vol_max=None, rise_max=None, trend60_min=None, contraction_mode='strict'):
    """平台判定（2026-08-19 用户口径重命名两类，缺一不入选）。

    共同要件：平台期 10~50 个交易日窄幅横盘（振幅≤14%）、缩量（平台日均量<前 20 日拉升段）、
    三段收缩；strict沿用10%相邻容差，practical按98b允许一次≤25%的温和反复，均要求末段<首段。
    2026-10-01 收紧（用户反馈粤高速A/联影一眼假，12 案例口径锚定，默认 None=旧行为，
    宽基/杯柄调用不受影响；个股精扫调用处启用）：
    - tail_vol_max：末段量/区间均量失控上限；任务96个股精扫与杯柄/旗形共享1.35，
      大比例缩量强制不变，温和末端放量可接受、异常放量仍拒绝；
    - rise_max：杯柄型温和抬升上限（用户⑤「一段温和抬升后的平台整理」抬升段 ≤20%）；
    - trend60_min：近 60 日涨跌下限（排除下跌中继——粤高速A 60 日 -14% 的 12 天停顿非底部基座）。
    分类：
    - 杯柄型：底部已抬升（平台起点收盘相对前 60 日最低 ≥10%）且平台最低价未跌回前低
      → 底部起来后做平台，平台上沿=柄/枢轴（用户认定的高胜率形态）；
    - 底部平台型：抬升不足 10%，平台就在底部区域做规律窄幅缩量波动
      （平台最低价不破前低×0.98），上沿突破即底部确认。
    选择规则：dist_gate=None 时取满足条件的最长平台（从 50 日往下试，旧行为，宽基/杯柄沿用）；
    dist_gate=(lo, hi) 时优先取距枢轴落在窗内的最长成型平台，都不在窗内退回最长成型平台
    （2026-10-01 十二案例校准：中信特钢最长 47 日平台 dist 11.4% 被展示门槛误杀，
    缩短至 40 日则 dist 7.0% 达标）。
    """
    if len(bars) < min_days + 70:
        return None
    close = bars[-1][3]
    if close <= 0:
        return None
    # 96b仅个股精扫把平台上限调至12%；宽基旧调用不传tail_vol_max，保持原振幅。
    amp_limit = max(max_amp, 0.12) if tail_vol_max is not None else max_amp
    best = None
    for n in range(max_days, min_days - 1, -1):
        plat = bars[-n:]
        hi = max(b[1] for b in plat)
        lo = min(b[2] for b in plat)
        if lo <= 0:
            continue
        amp = (hi - lo) / lo
        if amp > amp_limit:
            continue
        prior = bars[-(n + 60):-n]
        if not prior:
            continue
        prior_low = min(b[2] for b in prior)
        if prior_low <= 0:
            continue
        rise = plat[0][3] / prior_low - 1
        if rise >= min_rise and lo > prior_low:
            if rise_max is not None and rise > rise_max:
                continue
            kind = '杯柄型'
        elif lo >= prior_low * 0.98:
            kind = '底部平台型'
        else:
            continue
        rally = bars[-(n + 20):-n]
        plat_vol = sum(b[4] for b in plat) / n
        rally_vol = sum(b[4] for b in rally) / len(rally) if rally else 0
        if rally_vol <= 0 or plat_vol > rally_vol:
            continue
        if (kind == '杯柄型' and tail_vol_max is not None
                and plat_vol > rally_vol * PLATFORM_RALLY_VOL_MAX):
            continue
        seg = n // 3
        seg_amps, seg_vols = [], []
        for i in range(3):
            part = plat[i * seg:(i + 1) * seg] if i < 2 else plat[i * seg:]
            seg_amps.append((max(b[1] for b in part) - min(b[2] for b in part))
                            / min(b[2] for b in part))
            seg_vols.append(sum(b[4] for b in part) / len(part))
        contraction_ok = (_platform_contraction_practical_ok(seg_amps)
                          if contraction_mode == 'practical' else _platform_contraction_ok(seg_amps))
        if not contraction_ok:
            continue
        tail_ratio = seg_vols[2] / plat_vol if plat_vol > 0 else 9.0
        if tail_vol_max is not None:
            vol_ok, tail_ratio = _vol_shrink_ok([b[4] for b in plat], tail_max=tail_vol_max)
            # 96b：相对拉升段整体量缩至少40%可作为独立整体缩量证据；尾量硬门不变。
            overall_shrink = plat_vol <= rally_vol * 0.60
            if not ((vol_ok or overall_shrink) and tail_ratio <= tail_vol_max):
                continue
        if trend60_min is not None and len(bars) > 61:
            t60 = close / bars[-61][3] - 1
            if t60 < trend60_min:
                # 仅近期已走平且显著缩量者可认定为稳定，不普遍删除下跌中继门。
                drift = close / plat[0][3] - 1
                if not (abs(drift) <= 0.03 and plat_vol <= rally_vol * 0.75):
                    continue
        pivot = hi
        dist = (pivot / close - 1) * 100
        cand = {'type': kind, 'days': n, 'amplitude': round(amp * 100, 1),
                'riseFromLow': round(rise * 100, 1),
                'tailRatio': round(tail_ratio, 2),
                'volRatio': round(plat_vol / rally_vol, 2) if rally_vol > 0 else None,
                'segAmps': [round(a * 100, 1) for a in seg_amps],
                'contractionMode': contraction_mode,
                'pivot': round(pivot, 2), 'distPct': round(dist, 1), 'formed': True}
        if dist_gate is None:
            best = cand
            break   # 已取最长平台（旧行为）
        if best is None:
            best = cand   # 最长成型平台兜底
        if dist_gate[0] <= dist <= dist_gate[1]:
            best = cand   # 距枢轴在展示窗内的最长平台，优先采用
            break
    return best


# ── 任务112：统一平台与周线底部的独立展示资格；旧短平台仅保留给VCP几何 ──
PLATFORM_MIN_DAYS, PLATFORM_MAX_DAYS = 15, 120
PLATFORM_MAX_AMP = 0.15
PLATFORM_MAX_DRIFT = 0.06
BOTTOM_MIN_WEEKS, BOTTOM_MAX_WEEKS = 12, 104
BOTTOM_MAX_AMP = 0.45
BOTTOM_MAX_DRIFT = 0.15
BOTTOM_MAX_REGRESSION = 0.20
STOCK_VALUATION_MIN_SAMPLES = 24
STOCK_VALUATION_MAX_PCT = 40.0


def _linear_regression_change_pct(closes):
    """ closes 回归斜率折算为全窗相对均值的百分比；正负方向透明。 """
    if len(closes) < 3 or any(x <= 0 for x in closes):
        return None
    mean = sum(closes) / len(closes)
    xm = (len(closes) - 1) / 2
    den = sum((i - xm) ** 2 for i in range(len(closes)))
    if mean <= 0 or den <= 0:
        return None
    slope = sum((i - xm) * (value - mean) for i, value in enumerate(closes)) / den
    return slope * (len(closes) - 1) / mean * 100


def _platform_amplitude_limit(days):
    """期限越长允许的振幅越宽，50日及以上沿用15%上限。"""
    return min(PLATFORM_MAX_AMP, 0.075 + 0.0015 * days)


def _platform_price_pattern(bars):
    """ 15~120日平台：振幅门=min(15%,7.5%+0.15%×日数)，其他证据门不变。 """
    if len(bars) < PLATFORM_MAX_DAYS + 60 or bars[-1][3] <= 0:
        return None
    for n in range(PLATFORM_MAX_DAYS, PLATFORM_MIN_DAYS - 1, -1):
        plat = bars[-n:]
        prior = bars[-(n + 60):-n]
        if len(prior) < 60:
            continue
        hi, lo = max(b[1] for b in plat), min(b[2] for b in plat)
        if lo <= 0:
            continue
        amp = (hi - lo) / lo
        drift = plat[-1][3] / plat[0][3] - 1
        amp_limit = _platform_amplitude_limit(n)
        if amp > amp_limit or abs(drift) > PLATFORM_MAX_DRIFT:
            continue
        trend_closes = [b[3] for b in prior[-40:]]
        slope = _linear_regression_change_pct(trend_closes)
        ma20 = sum(b[3] for b in prior[-20:]) / 20
        ma20_previous = sum(b[3] for b in prior[-40:-20]) / 20
        ma60 = sum(b[3] for b in prior) / 60
        # 平台自身不用于证明上升趋势；三项必须同时成立。
        if slope is None or not (slope > 0 and ma20 > ma20_previous and ma20 > ma60):
            continue
        rally = bars[-(n + 20):-n]
        plat_vol = sum(b[4] for b in plat) / n
        prior_vol = sum(b[4] for b in rally) / len(rally)
        if prior_vol <= 0 or plat_vol >= prior_vol:
            continue
        dist = (hi / plat[-1][3] - 1) * 100
        return {'type': '平台整理', 'days': n,
                'amplitude': round(amp * 100, 2), 'amplitudeLimitPct': round(amp_limit * 100, 2),
                'drift': round(drift * 100, 2),
                'volRatio': round(plat_vol / prior_vol, 4),
                'trendSlopePct': round(slope, 4), 'ma20': round(ma20, 4),
                'ma20Previous': round(ma20_previous, 4), 'ma60': round(ma60, 4),
                'trendWindowDays': 40, 'trendEvidence': '平台前40日回归斜率>0且MA20上升并高于MA60',
                'pivot': round(hi, 2), 'distPct': round(dist, 1),
                'invalidation': round(lo, 2),
                'volConfirm': round(sum(b[4] for b in bars[-50:]) / min(50, len(bars)) * BREAKOUT_VOL_X, 1),
                'note': f'{n}日平台振幅{round(amp * 100, 2)}%≤期限门{round(amp_limit * 100, 2)}%；前置趋势、漂移与总体缩量门不变',
                'formed': True, 'structureOnly': True}
    return None


def _pattern_moneyflow_evidence(candidate, bars, flows):
    """区间每日主力净流入必须完整覆盖且累计>0；补充持续性与近20日证据，不新增硬门。"""
    if not candidate:
        return None
    out = dict(candidate)
    days = [b[0] for b in bars[-candidate['days']:]]
    values = [(flows or {}).get(date) for date in days]
    valid_values = [v for v in values if isinstance(v, (int, float)) and not isinstance(v, bool)]
    covered = len(valid_values)
    net = sum(valid_values) if covered else None
    complete = bool(days) and covered == len(days)
    passed = bool(complete and net is not None and net > 0)
    recent = values[-20:]
    recent_valid = [v for v in recent if isinstance(v, (int, float)) and not isinstance(v, bool)]
    recent_net = sum(recent_valid) if recent_valid else None
    recent_complete = bool(recent) and len(recent_valid) == len(recent)
    out.update({'moneyflowStart': days[0] if days else None,
                'moneyflowEnd': days[-1] if days else None,
                'moneyflowDays': len(days), 'moneyflowCoveredDays': covered,
                'moneyflowCoveragePct': round(covered / len(days) * 100, 2) if days else 0,
                'intervalNetInflow': round(net, 4) if net is not None else None,
                'moneyflowUnit': '亿元', 'moneyflowPass': passed,
                'moneyflowPositiveDays': sum(v > 0 for v in valid_values),
                'moneyflowPositiveRatioPct': round(sum(v > 0 for v in valid_values) / covered * 100, 2) if covered else None,
                'moneyflowRecent20Days': len(recent),
                'moneyflowRecent20CoveredDays': len(recent_valid),
                'moneyflowRecent20PositiveDays': sum(v > 0 for v in recent_valid),
                'moneyflowRecent20NetInflow': round(recent_net, 4) if recent_net is not None else None,
                'moneyflowRecent20Complete': recent_complete,
                'moneyflowRecent20Pass': bool(recent_complete and recent_net is not None and recent_net > 0),
                'moneyflowReason': ('区间累计净流入>0' if passed else
                                    ('资金历史覆盖不足' if not complete else '区间累计净流入未大于0'))})
    return out


def _bottom_volume_evidence(candidate, bars):
    """底部区间首/末各约1/3均量比；只衡量总体量缩，绝不要求每日单调缩量。"""
    if not candidate or not candidate.get('days'):
        return {}
    window = list(bars[-candidate['days']:])
    segment = len(window) // 3
    if segment < 5:
        return {'volumeEvidenceStatus': 'insufficient', 'volumeLastToFirst': None,
                'volumeContracted': None}
    first, last = window[:segment], window[-segment:]
    first_avg = sum(b[4] for b in first) / segment
    last_avg = sum(b[4] for b in last) / segment
    ratio = last_avg / first_avg if first_avg > 0 else None
    return {'volumeEvidenceStatus': 'ok' if ratio is not None else 'insufficient',
            'volumeFirstDays': segment, 'volumeLastDays': segment,
            'volumeFirstAvg': round(first_avg, 4), 'volumeLastAvg': round(last_avg, 4),
            'volumeLastToFirst': round(ratio, 4) if ratio is not None else None,
            'volumeContracted': bool(ratio is not None and ratio < 1),
            'volumeEvidenceNote': '末1/3均量/首1/3均量；<1为总体量缩，仅用于证据与经典度排序，不是新增入选硬门'}


def _bottom_weekly_price_pattern(bars):
    """ 12~104周走平/多重底/抬升低点；排除明显回归下跌、创新低及近历史高位。 """
    if len(bars) < BOTTOM_MIN_WEEKS * 5 + 2 or bars[-1][3] <= 0:
        return None
    rows = [[b[0], b[3], b[1], b[2], b[4]] for b in bars]
    weeks = _resample_weekly(rows)
    if len(weeks) < BOTTOM_MIN_WEEKS:
        return None
    all_closes = [b[3] for b in bars]
    previous_high = max(all_closes[:-1]) if len(all_closes) > 1 else 0
    dist_high = (all_closes[-1] / previous_high - 1) * 100 if previous_high > 0 else None
    if dist_high is None or dist_high > -10:
        return None
    week_start = {}
    for b in bars:
        d = datetime.strptime(b[0], '%Y%m%d')
        key = f'{d.isocalendar()[0]}W{d.isocalendar()[1]:02d}'
        week_start.setdefault(key, b[0])
    max_weeks = min(BOTTOM_MAX_WEEKS, len(weeks))
    best, best_rank = None, None
    for n in range(max_weeks, BOTTOM_MIN_WEEKS - 1, -1):
        window = weeks[-n:]
        hi, lo = max(b[1] for b in window), min(b[2] for b in window)
        if lo <= 0:
            continue
        amp = (hi - lo) / lo
        drift = window[-1][3] / window[0][3] - 1
        regression = _linear_regression_change_pct([b[3] for b in window])
        if (amp > BOTTOM_MAX_AMP or abs(drift) > BOTTOM_MAX_DRIFT
                or regression is None or abs(regression) > BOTTOM_MAX_REGRESSION * 100):
            continue
        # 最近四周不得仍在有效创新低；允许形成更高一级的新基底，但不接受下跌中继。
        if min(b[2] for b in window[-4:]) < lo * 1.01:
            continue
        swing = []
        for i in range(2, len(window) - 2):
            if window[i][2] == min(b[2] for b in window[i - 2:i + 3]):
                if not swing or i - swing[-1][0] >= 3:
                    swing.append((i, window[i][0], window[i][2]))
                elif window[i][2] < swing[-1][2]:
                    swing[-1] = (i, window[i][0], window[i][2])
        multi = False
        for i, first in enumerate(swing):
            for second in swing[i + 1:]:
                if second[0] - first[0] >= 3 and abs(second[2] / first[2] - 1) <= 0.08:
                    multi = True
                    break
            if multi:
                break
        higher = bool(len(swing) >= 2 and swing[-1][0] - swing[-2][0] >= 3
                      and swing[-1][2] >= swing[-2][2] * 1.02)
        flat = abs(drift) <= 0.08 and abs(regression) <= 10
        if not (flat or multi or higher):
            continue
        structure = ('weekly_flat' if flat else ('multi_bottom' if multi else 'higher_lows'))
        start_date = week_start[window[0][0]]
        daily = [b for b in bars if b[0] >= start_date]
        dist = (hi / bars[-1][3] - 1) * 100
        candidate = {'type': '底部整理', 'weeks': n, 'days': len(daily),
                     'amplitude': round(amp * 100, 2), 'drift': round(drift * 100, 2),
                     'trendSlopePct': round(regression, 4), 'weeklyStructure': structure,
                     'weeklyStructureLabel': {'weekly_flat': '周线长期走平', 'multi_bottom': '周线双底/多重底',
                                               'higher_lows': '周线底部抬升'}[structure],
                     'swingLows': [{'week': x[1], 'low': round(x[2], 4)} for x in swing],
                     'bottomStart': daily[0][0], 'bottomEnd': daily[-1][0],
                     'distanceToAvailableHighPct': round(dist_high, 2),
                     'pivot': round(hi, 2), 'distPct': round(dist, 1),
                     'invalidation': round(lo, 2),
                     'volConfirm': round(sum(b[4] for b in bars[-50:]) / min(50, len(bars)) * BREAKOUT_VOL_X, 1),
                     'formed': True, 'structureOnly': True}
        # 先选结构更明确的走平，再选多重底/抬升；同级取更长窗，不用资金或估值倒选。
        rank = (0 if flat else 1, -n)
        if best is None or rank < best_rank:
            best, best_rank = candidate, rank
    return best


def _stock_valuation_evidence(history, as_of):
    """ 个股自身月末PE_TTM/PB历史分位；双有效取均值，单有效须明确标记。 """
    rows = {d: r for d, r in (history or {}).items() if d <= as_of}
    latest_date = max(rows) if rows else None
    latest = rows.get(latest_date) or {}
    metrics = []
    for key in ('peTtm', 'pb'):
        current = latest.get(key)
        values = [(d, r.get(key)) for d, r in sorted(rows.items())
                  if isinstance(r.get(key), (int, float)) and r.get(key) > 0]
        sufficient = isinstance(current, (int, float)) and current > 0 and len(values) >= STOCK_VALUATION_MIN_SAMPLES
        percentile = (sum(v <= current for _, v in values) / len(values) * 100) if sufficient else None
        metrics.append({'metric': key, 'value': current if isinstance(current, (int, float)) else None,
                        'percentile': round(percentile, 4) if percentile is not None else None,
                        'samples': len(values), 'historyStart': values[0][0] if values else None,
                        'historyEnd': values[-1][0] if values else None,
                        'sufficient': bool(sufficient)})
    valid = [m['percentile'] for m in metrics if m['sufficient']]
    score = sum(valid) / len(valid) if valid else None
    basis = 'dual' if len(valid) == 2 else ('single' if len(valid) == 1 else 'insufficient')
    passed = score is not None and score <= STOCK_VALUATION_MAX_PCT + 1e-12
    return {'valuationPass': passed, 'valuationBasis': basis,
            'valuationScorePct': round(score, 4) if score is not None else None,
            'valuationDate': latest_date, 'valuationMetrics': metrics,
            'valuationMinSamples': STOCK_VALUATION_MIN_SAMPLES,
            'valuationReason': ('双指标历史分位均值≤40%' if passed and basis == 'dual' else
                                '单指标历史分位≤40%' if passed else
                                '个股估值历史不足24个有效月末样本' if basis == 'insufficient' else
                                '个股自身PE/PB历史分位未通过40%门')}


def _apply_bottom_eligibility(candidate, bars, flows, valuation_history):
    if not candidate:
        return None
    out = _pattern_moneyflow_evidence(candidate, bars, flows)
    valuation = _stock_valuation_evidence(valuation_history, bars[-1][0])
    out.update(valuation)
    out.update(_bottom_volume_evidence(candidate, bars))
    reasons = []
    if not out['moneyflowPass']:
        reasons.append(out['moneyflowReason'])
    if not out['valuationPass']:
        reasons.append(out['valuationReason'])
    eligible = not reasons
    pending = (out.get('moneyflowCoveragePct') != 100
               or out.get('valuationBasis') == 'insufficient')
    status = 'eligible' if eligible else ('pending' if pending else 'excluded')
    out.update({
        # 价格结构与正式入选是两层事实：资格失败绝不反向否认已成立的周线形态。
        'bottomShape': True, 'bottomPattern': '底部整理', 'shapeRecognized': True,
        'eligible': eligible, 'displayEligible': eligible, 'formalAdmission': eligible,
        'qualificationStatus': status,
        'qualificationLabel': ('正式底部入选' if eligible else
                               '底部形态观察·资格待核验' if status == 'pending' else
                               '底部形态观察·资格排除'),
        'patternReasons': reasons or ['周线底部结构、区间资金与个股历史估值全部通过']})
    # 浙江鼎力类“长期走平+持续吸筹+缩量+临近枢轴”只影响同类排序；资格与高位门原样保留。
    out['setupQuality'] = _classic_bottom_assessment({
        'pattern': '底部整理', 'patternEvidence': out, 'defects': [],
        'buyPoint': {'distanceToPivotPct': out.get('distPct')}})
    return out


def _apply_platform_eligibility(candidate, bars, flows):
    out = _pattern_moneyflow_evidence(candidate, bars, flows)
    if not out:
        return None
    reasons = [] if out['moneyflowPass'] else [out['moneyflowReason']]
    out.update({'eligible': not reasons, 'displayEligible': not reasons,
                'patternReasons': reasons or ['前期上升趋势、固定窄幅、总体缩量与区间资金全部通过']})
    return out


def _update_pattern_moneyflow_cache(pro, trade_date, codes):
    """ 仅对价格结构候选按股增量回补，独立缓存，失败保留旧数据。 """
    import vcp_preview as vcp
    container = vcp.load_cache()
    cache = dict(container.get('patternMoneyflow') or {})
    rows_by_code = dict(cache.get('rows') or {})
    cache.update({'version': 1, 'source': 'Tushare moneyflow.net_mf_amount', 'unit': '亿元',
                  'errors': dict(cache.get('errors') or {})})
    start_all = (datetime.strptime(trade_date, '%Y%m%d') - timedelta(days=3 * 365)).strftime('%Y%m%d')
    for code in sorted(set(codes)):
        rows = dict(rows_by_code.get(code) or {})
        if rows and max(rows) >= trade_date:
            continue
        try:
            start = max(start_all, max(rows) if rows else start_all)
            time.sleep(API_DELAY)
            frame = pro.moneyflow(ts_code=code, start_date=start, end_date=trade_date)
            if frame is None or not len(frame):
                raise RuntimeError('moneyflow为空')
            for _, r in frame.iterrows():
                if pd.notna(r['net_mf_amount']):
                    rows[str(r['trade_date'])] = round(float(r['net_mf_amount']) / 1e4, 6)
            rows_by_code[code] = rows
            cache['errors'].pop(code, None)
        except Exception as exc:
            cache['errors'][code] = str(exc)[:240]
        cache['rows'] = rows_by_code
        cache['updated'] = trade_date
        container['patternMoneyflow'] = cache
        vcp.save_cache(container)
    return cache


def _update_stock_valuation_cache(pro, trade_date, codes):
    """ 个股十年daily_basic增量抓取后取真实月末；每只有效候选最多一次调用。 """
    import vcp_preview as vcp
    container = vcp.load_cache()
    cache = dict(container.get('stockValuationHistory') or {})
    rows_by_code = dict(cache.get('rows') or {})
    latest_by_code = dict(cache.get('latest') or {})
    cache.update({'version': 1, 'source': 'Tushare daily_basic', 'frequency': 'month_end',
                  'minSamples': STOCK_VALUATION_MIN_SAMPLES, 'errors': dict(cache.get('errors') or {})})
    start_all = (datetime.strptime(trade_date, '%Y%m%d') - timedelta(days=10 * 365)).strftime('%Y%m%d')
    for code in sorted(set(codes)):
        rows = dict(rows_by_code.get(code) or {})
        latest = latest_by_code.get(code) or {}
        if latest.get('tradeDate', '') >= trade_date:
            continue
        try:
            start = max(start_all, latest.get('tradeDate', start_all))
            time.sleep(API_DELAY)
            frame = pro.daily_basic(ts_code=code, start_date=start, end_date=trade_date,
                                    fields='ts_code,trade_date,pe_ttm,pb')
            if frame is None or not len(frame):
                raise RuntimeError('daily_basic为空')
            daily = {}
            for _, r in frame.iterrows():
                date = str(r['trade_date'])
                daily[date] = {
                    'peTtm': float(r['pe_ttm']) if pd.notna(r['pe_ttm']) and float(r['pe_ttm']) > 0 else None,
                    'pb': float(r['pb']) if pd.notna(r['pb']) and float(r['pb']) > 0 else None}
            month_ends = {}
            for date in sorted(daily):
                month_ends[date[:6]] = date
            for date in month_ends.values():
                rows[date] = daily[date]
            if daily:
                latest_date = max(daily)
                latest = dict(daily[latest_date], tradeDate=latest_date)
            rows_by_code[code] = rows
            latest_by_code[code] = latest
            cache['errors'].pop(code, None)
        except Exception as exc:
            cache['errors'][code] = str(exc)[:240]
        cache.update({'rows': rows_by_code, 'latest': latest_by_code, 'updated': trade_date})
        container['stockValuationHistory'] = cache
        vcp.save_cache(container)
    return cache


# ══════════ Minervini 精修（2026-09-26 月底大改版①，用户拍板口径） ══════════
MINERVINI_VCP_TOL = 1.10    # 平台/固定区间路径收缩容差（_platform_contraction_ok/practical_ok 专用；任务117 起不再用于摆动VCP成型）
# 任务117（2026-11-25 用户拍板）：普通波段VCP每次收缩振幅与上一波动振幅的相对差异≤5%即视为有效，
# 允许相等、不再要求每一次都严格小于前一次；仅用于 _vcp_level_strict 摆动路径，
# 低量窄幅VCP独立识别通道与平台/固定区间路径均不使用本常量。
VCP_SWING_ADJACENT_TOL = 1.05
# 浮点边界保护：振幅经 (hi-lo)/hi*100 实算后恰为前次×1.05 时可能存在 1e-15 量级尾差，
# 加 1e-9  epsilon 保证"恰+5%"边界按用户口径稳定通过（远小于任何真实数据可分辨幅度）。
VCP_SWING_ADJACENT_EPS = 1e-9
MINERVINI_MIN_CONTR = 3     # VCP 收缩次数下限
CUP_DEPTH_MIN, CUP_DEPTH_MAX = 12.0, 33.0   # 杯深 %（任务E 2026-10-25 奥尼尔《笑傲股市》12~33%）
CUP_MIN_TOTAL_DAYS = 40     # 杯+柄总时长 ≥40 交易日（奥尼尔杯身≥7周≈35交易日，取 40 沿用）
BREAKOUT_VOL_X = 1.4        # 突破确认：成交量 ≥ 50 日均量 ×1.4（=均量+40%，奥尼尔 +40~50% 口径）
CUP_HANDLE_AMP_MAX = 0.10   # 任务81校准：柄窄幅横盘振幅 ≤10%（惠泰实测8.98%）
CUP_BRK_VOL_X = 1.5         # 强确认：单日量 ≥ 柄均量 ×1.5；近期突破初期的温和量门另见下项
CUP_PRE_GAIN_MIN = 0.15     # 任务81校准：杯沿高 ÷ 其前250日最低收盘 −1 ≥ +15%（惠泰18.4%）
CUP_PIVOT_RECOVERY_MIN = 92.0  # 任务95：柄枢轴至少收复原左杯沿92%，即低于杯沿最多8%
CUP_RIGHT_OVERSHOOT_MAX = 5.0  # 任务95：柄前右侧最高不得先明显突破原左杯沿5%以上
CUP_BOTTOM_ZONE_PCT = 0.03     # 任务96：U形杯底最低价上方3%区域
CUP_BOTTOM_ZONE_MIN_DAYS = 3   # 至少3个交易日，排除南微医学类2日尖V
CUP_PCT_MAX = 82.0          # 位置守卫（自校准非原典）：一年分位 25~82（任务B 沿用）
CUP_SHOW_DIST = 5.0         # 杯柄只展示临近成型 ≤5%（任务B 沿用）
CUP_RECENT_BRK_LOOKBACK = 10  # 历史杯柄锚点回看10个交易日；每日仅用当时可见数据
CUP_RECENT_BRK_VOL_MIN = 1.0  # 突破初期温和量门：收盘≥锚点枢轴且量≥锚点柄均量×1.0
CUP_RECENT_BRK_MAX_PCT = 15.0 # 当前仍站上枢轴且不高于枢轴15%

# ── 平台整理（任务D 2026-10-01 晚，用户口径：标的大+K线长时间走平+波动窄+跨度大）──
# 标定案例：海光信息 2024-05-07~09-09（90日 幅20.8% 漂移-3.6% 末段量0.74x）
#           海光信息 2025-06-10~08-12（46日 幅12.1% 漂移-2.2% 末段量1.31x）
#           中微公司 2025-05-15~07-22（48日 幅14.9% 漂移+2.6% 末段量1.39x）
# ⚠️实测修正：用户口述「量能持续萎缩」仅段①成立（0.74x），段②/③末段放量 1.3x（启动前兆）
# →量能门定为末 1/3 均量 ≤ 首 1/3×1.4（不强制缩量），已如实上报
LP_MIN_DAYS, LP_MAX_DAYS = 45, 120   # 跨度 45~120 交易日（现行平台路径 10~50 日接不住段①的 90 日）
LP_MAX_AMP = 0.21        # 区间振幅 ≤21%（案例 max 20.8%）
LP_MAX_DRIFT = 0.06      # 期末/期初收盘漂移 |≤6%|（案例 -3.6%/-2.2%/+2.6%）=「走平」量化
LP_VOL_EXP_MAX = 1.4     # 末 1/3 均量 ≤ 首 1/3 ×1.4
LP_MIN_MV = 800.0        # 流通/总市值 ≥800 亿（「标的大」量化；海光 1776~3227 亿、中微 1161 亿）
LP_PCT_LO, LP_PCT_HI = 40.0, 80.0   # 一年分位 40~80（案例 50.9/65.0/67.4）


def _trend_template(rows):
    """Minervini 趋势模板（Stage 2 资格审查）。rows=[date,close,high,low,vol] 升序。
    52 周≈250 交易日（vcp 缓存 300 日窗口内近似）。返回 {'pass': bool, 'evidence': [...]}。"""
    closes = [r[1] for r in rows]
    if len(closes) < 220:
        return {'pass': False, 'evidence': [{'item': '历史≥220日', 'ok': False, 'val': f'仅{len(closes)}日'}]}

    def ma(n, off=0):
        seg = closes[len(closes) - n - off: len(closes) - off if off else len(closes)]
        return sum(seg) / len(seg) if len(seg) == n else None

    c = closes[-1]
    ma50, ma150, ma200 = ma(50), ma(150), ma(200)
    ma200_1m = ma(200, 20)
    win = closes[-250:]
    lo52, hi52 = min(win), max(win)
    checks = [
        ('现价>150日线', ma150 is not None and c > ma150,
         f'{c:.2f} vs MA150 {ma150:.2f}' if ma150 else '—'),
        ('现价>200日线', ma200 is not None and c > ma200,
         f'{c:.2f} vs MA200 {ma200:.2f}' if ma200 else '—'),
        ('200日线上行≥1个月', ma200 is not None and ma200_1m is not None and ma200 > ma200_1m,
         f'MA200 {ma200_1m:.2f}→{ma200:.2f}' if ma200 and ma200_1m else '—'),
        ('50日线>150日线', ma50 is not None and ma150 is not None and ma50 > ma150,
         f'{ma50:.2f} vs {ma150:.2f}' if ma50 and ma150 else '—'),
        ('150日线>200日线', ma150 is not None and ma200 is not None and ma150 > ma200,
         f'{ma150:.2f} vs {ma200:.2f}' if ma150 and ma200 else '—'),
        ('距52周低点≥+25%', c >= lo52 * 1.25,
         f'低点{lo52:.2f}→现价{c:.2f}（{(c / lo52 - 1) * 100:+.0f}%）'),
        ('距52周高点≤25%', c >= hi52 * 0.75,
         f'高点{hi52:.2f}→现价{c:.2f}（{(c / hi52 - 1) * 100:+.0f}%）'),
    ]
    return {'pass': bool(all(ok for _, ok, _ in checks)),
            'evidence': [{'item': n, 'ok': bool(ok), 'val': v} for n, ok, v in checks]}


VCP_PRACTICAL_TOL = 1.25       # 价格反复仅保留为结构证据，不再独立形成VCP
VCP_PRACTICAL_MAX_EXPANSIONS = 1
VCP_VOL_MA_RATIO_MAX = 1.20    # 多窗口量能异常放大上限；不强制MA10≤MA20≤长均量
VCP_READY_DIST_MAX = 4.0       # 识别日距枢轴右侧不超过4%，左侧仍沿用-5%展示窗
VCP_RIGHT_DOWN_DAYS_MIN = 0.70
VCP_RIGHT_DRIFT_MAX = -0.025
VCP_RIGHT_POSITION_MAX = 25.0
VCP_RIGHT_VOLATILITY_MIN = 35.0
VCP_RIGHT_MAX_DAY_MIN = 5.0
VCP_REEXPAND_MA5_MA10_MIN = 1.08
VCP_REEXPAND_LAST3_MA10_MIN = 1.10
PLATFORM_VCP_STAGE_VOL_MAX = 0.75  # 低位平台VCP属性的阶段缩量证据门


def _vcp_recent_volume_quality(bars, pivot=None):
    """近期量能质量；已突破日只审查突破前基底，绝不以突破大量反判原基底失效。"""
    if len(bars) < 11:
        return {'pass': False, 'reason': '近期量能至少11根K线'}
    close = bars[-1][3]
    excludes_breakout = bool(pivot is not None and pivot > 0 and close > pivot)
    base = bars[:-1] if excludes_breakout else bars
    if len(base) < 10:
        return {'pass': False, 'reason': '突破前基底量能不足10根K线'}
    vols = [x[4] for x in base]
    ma10 = sum(vols[-10:]) / 10
    ma5 = sum(vols[-5:]) / 5
    last3 = sum(vols[-3:]) / 3
    if ma10 <= 0:
        return {'pass': False, 'reason': '近期均量为0'}
    ma5_ma10 = ma5 / ma10
    last3_ma10 = last3 / ma10
    reexpanded = ma5_ma10 > VCP_REEXPAND_MA5_MA10_MIN and last3_ma10 > VCP_REEXPAND_LAST3_MA10_MIN
    return {'pass': not reexpanded, 'ma5ToMa10': round(ma5_ma10, 3),
            'last3ToMa10': round(last3_ma10, 3),
            'reexpanded': bool(reexpanded), 'basisExcludesBreakout': excludes_breakout,
            'reason': '5日与最近3日均量同步重新放大' if reexpanded else None}


def _vcp_right_side_quality(bars):
    """识别日右侧质量：排除持续下滑与急跌后剧烈起伏，只使用当时及此前K线。"""
    if len(bars) < 21:
        return {'pass': False, 'rejectReasons': ['右侧质量至少21根K线']}
    closes = [x[3] for x in bars]
    rets = [closes[i] / closes[i - 1] - 1 for i in range(len(closes) - 10, len(closes))
            if closes[i - 1] > 0]
    if len(rets) != 10:
        return {'pass': False, 'rejectReasons': ['右侧收益率数据无效']}
    last20 = bars[-20:]
    hi20, lo20 = max(x[1] for x in last20), min(x[2] for x in last20)
    close = closes[-1]
    drift10 = close / closes[-11] - 1 if closes[-11] > 0 else -1
    down_ratio = sum(x < 0 for x in rets) / 10
    pos20 = (close - lo20) / (hi20 - lo20) * 100 if hi20 > lo20 else 50.0
    mean = sum(rets) / len(rets)
    variance = sum((x - mean) ** 2 for x in rets) / (len(rets) - 1)
    annual_vol = variance ** 0.5 * 252 ** 0.5 * 100
    max_abs_day = max(abs(x) for x in rets) * 100
    persistent_down = (down_ratio >= VCP_RIGHT_DOWN_DAYS_MIN
                       and drift10 <= VCP_RIGHT_DRIFT_MAX and pos20 <= VCP_RIGHT_POSITION_MAX)
    violent = max_abs_day >= VCP_RIGHT_MAX_DAY_MIN and annual_vol >= VCP_RIGHT_VOLATILITY_MIN
    reasons = []
    if persistent_down:
        reasons.append('近10日持续下滑且末端处20日低位')
    if violent:
        reasons.append('近10日单日剧烈波动且年化波动过高')
    return {'pass': not reasons, 'drift10Pct': round(drift10 * 100, 3),
            'downDayRatio10': round(down_ratio, 3), 'position20Pct': round(pos20, 3),
            'annualVolatility10Pct': round(annual_vol, 3), 'maxAbsDay10Pct': round(max_abs_day, 3),
            'persistentDownslide': bool(persistent_down), 'violent': bool(violent),
            'rejectReasons': reasons}


def _vcp_volume_ma_evidence(bars, win):
    """多窗口均量证据：保留各均线供审计，但不再机械要求MA10≤MA20≤长均量。"""
    bars = bars[-win:]
    if len(bars) < 20:
        return {'pass': False, 'reason': '均量校准至少20根K线'}
    vols = [x[4] for x in bars]
    base_n = 50 if win >= 50 else 20

    def ma(n):
        return sum(vols[-n:]) / n if len(vols) >= n else None

    ma5, ma10, ma20, ma_base = ma(5), ma(10), ma(20), ma(base_n)
    if not all(x is not None and x > 0 for x in (ma10, ma20, ma_base)):
        return {'pass': False, 'reason': '均量缺失或为0'}
    ratio = ma10 / ma_base
    sequence_ok = ma10 <= ma20 <= ma_base
    ratio_ok = ratio <= VCP_VOL_MA_RATIO_MAX
    return {'pass': bool(ratio_ok),
            'ma5': round(ma5, 1) if ma5 is not None else None,
            'ma10': round(ma10, 1), 'ma20': round(ma20, 1),
            'maBase': round(ma_base, 1), 'baseWindow': base_n,
            'ma10ToBase': round(ratio, 3), 'sequenceOk': bool(sequence_ok),
            'ratioMax': VCP_VOL_MA_RATIO_MAX,
            'reason': None if ratio_ok else '10日/长均量超过1.20，近期量能异常放大'}


def _vcp_daily_trend_gate(bars):
    """任务113所有VCP路径共用识别日日线硬门；绝不读取识别日之后的数据。"""
    samples = len(bars or [])
    evidence = {'close': None, 'ma50': None, 'ma150': None, 'ma200': None,
                'samples': samples, 'closeAboveMA50': False, 'bullish': False,
                'bullishStatus': 'insufficient_samples', 'pass': False,
                'reasons': [], 'asOf': bars[-1][0] if samples else None, 'source': 'daily'}
    if samples < 200:
        evidence['reasons'].append(f'日线样本不足200根（当前{samples}根）')
        return evidence
    closes = [b[3] for b in bars]
    close = closes[-1]
    ma50 = sum(closes[-50:]) / 50
    ma150 = sum(closes[-150:]) / 150
    ma200 = sum(closes[-200:]) / 200
    close_above = close > ma50
    bullish = ma50 > ma150 > ma200
    reasons = []
    if not close_above:
        reasons.append('识别日收盘价未严格高于日线MA50')
    if not bullish:
        reasons.append('日线MA50>MA150>MA200严格多头排列不成立')
    evidence.update({'close': round(close, 4), 'ma50': round(ma50, 4),
                     'ma150': round(ma150, 4), 'ma200': round(ma200, 4),
                     'closeAboveMA50': close_above, 'bullish': bullish,
                     'bullishStatus': 'strict_bullish' if bullish else 'not_strict_bullish',
                     'pass': close_above and bullish, 'reasons': reasons})
    return evidence


VCP_GESTATION_REFERENCE_DAYS = 250
VCP_GESTATION_MIN_REFERENCE_SAMPLES = 20
VCP_SIDEWAYS_DRIFT_MAX = 3.0       # 横盘仅为优选标签，不是成型硬门


def _vcp_gestation_new_high_gate(bars, start_date, pivot, end_date=None, anchor_high=None):
    """任务114：孕育期内不得先于最终突破创出新高，接近新高始终允许。

    参考=孕育起点前最多250个交易日的最高收盘与起点锚高孰高；只用识别日前数据。
    最后一天仅在实际收盘严格高于枢轴时视为正常最终突破并豁免盘中新高；
    其他孕育日盘中突破参考高点即留下反例证据。横盘漂移只生成优选分/标签。
    """
    ordered = list(bars or [])
    end_date = end_date or (ordered[-1][0] if ordered else None)
    start_idx = next((i for i, b in enumerate(ordered) if b[0] >= start_date), None)
    end_idx = next((i for i in range(len(ordered) - 1, -1, -1) if ordered[i][0] <= end_date), None)
    evidence = {
        'pass': False, 'status': 'insufficient_samples', 'startDate': start_date, 'endDate': end_date,
        'referenceBasis': 'prior_250d_highest_close_plus_anchor_high',
        'referenceDays': VCP_GESTATION_REFERENCE_DAYS, 'referenceSamples': 0,
        'referenceHigh': None, 'referenceDate': None, 'anchorHigh': anchor_high,
        'prematureNewHighs': [], 'finalBreakout': None, 'nearHighAllowed': True,
        'sidewaysPreferred': False, 'sidewaysPreferenceOnly': True,
        'sidewaysDriftPct': None, 'sidewaysScore': 0, 'sidewaysLabel': '样本不足',
        'rejectReasons': [],
    }
    if start_idx is None or end_idx is None or end_idx <= start_idx or pivot is None or pivot <= 0:
        evidence['rejectReasons'].append('VCP孕育期起止或枢轴样本不足')
        return evidence
    prior = ordered[max(0, start_idx - VCP_GESTATION_REFERENCE_DAYS):start_idx]
    evidence['referenceSamples'] = len(prior)
    anchor = anchor_high if anchor_high is not None else ordered[start_idx][1]
    evidence['anchorHigh'] = round(anchor, 4) if anchor is not None else None
    if len(prior) < VCP_GESTATION_MIN_REFERENCE_SAMPLES or anchor is None or anchor <= 0:
        evidence['rejectReasons'].append(
            f'VCP新高参考样本不足{VCP_GESTATION_MIN_REFERENCE_SAMPLES}根（当前{len(prior)}根）')
        return evidence
    prior_high_bar = max(prior, key=lambda b: b[3])
    reference = max(prior_high_bar[3], anchor)
    reference_date = start_date if anchor >= prior_high_bar[3] else prior_high_bar[0]
    base = ordered[start_idx:end_idx + 1]
    drift = (base[-1][3] / base[0][3] - 1) * 100 if base[0][3] > 0 else None
    sideways = drift is not None and abs(drift) <= VCP_SIDEWAYS_DRIFT_MAX
    score = 100 if sideways else max(0, round(100 - (abs(drift or 100) - VCP_SIDEWAYS_DRIFT_MAX) * 10))
    hits, final_breakout = [], None
    for i in range(start_idx + 1, end_idx + 1):
        bar = ordered[i]
        if bar[1] <= reference + 1e-9:
            continue
        is_final = bool(i == end_idx and bar[3] > pivot)
        item = {'date': bar[0], 'high': round(bar[1], 4), 'close': round(bar[3], 4),
                'referenceHigh': round(reference, 4), 'finalBreakout': is_final}
        if is_final:
            final_breakout = item
        else:
            hits.append(item)
    reasons = []
    if hits:
        first = hits[0]
        reasons.append(f"VCP孕育期内{first['date']}盘中{first['high']}先于最终突破创出新高"
                       f"（参考{reference:.4f}）")
    evidence.update({
        'pass': not hits, 'status': 'pass' if not hits else 'premature_new_high',
        'referenceHigh': round(reference, 4), 'referenceDate': reference_date,
        'prematureNewHighs': hits, 'finalBreakout': final_breakout,
        'sidewaysPreferred': bool(sideways), 'sidewaysDriftPct': round(drift, 3) if drift is not None else None,
        'sidewaysScore': score, 'sidewaysLabel': '横盘优选' if sideways else '非完全横盘但可入（仅降低优选分）',
        'rejectReasons': reasons,
    })
    return evidence


def _apply_vcp_daily_trend_eligibility(candidate, bars):
    """保留几何结构，幂等应用任务113日线硬门与任务114孕育期新高门。"""
    if not candidate:
        return None
    result = dict(candidate)
    structure_formed = bool(result.get('structureFormed', result.get('formed')))
    trend = _vcp_daily_trend_gate(bars)
    gestation = None
    gestation_pass = True       # 无起点旧单元包装器兼容；正式生产四入口均显式提供起点
    if result.get('startDate'):
        gestation = _vcp_gestation_new_high_gate(
            bars, result['startDate'], result.get('pivot'), result.get('endDate'), result.get('anchorHigh'))
        gestation_pass = bool(gestation['pass'])
    result['structureFormed'] = structure_formed
    result['dailyTrend'] = trend
    result['dailyTrendPass'] = bool(trend['pass'])
    result['vcpGestation'] = gestation
    result['gestationPass'] = gestation_pass
    result['formed'] = structure_formed and trend['pass'] and gestation_pass
    result['eligible'] = result['formed']
    result['displayEligible'] = result['formed']
    reasons = list(result.get('rejectReasons') or [])
    for reason in list(trend['reasons']) + list((gestation or {}).get('rejectReasons') or []):
        if reason not in reasons:
            reasons.append(reason)
    result['rejectReasons'] = reasons
    return result


def _platform_vcp_attribute(bars, platform, hist_pct, dist_high250):
    """窄幅平台的VCP属性；只附证据，不伪造第二个形态标签。

    平台候选自身保证10~50日、振幅≤12%和下跌中继稳定门；98b价格走务实收缩。
    任务113取消一年分位/临近新高排除，统一接入识别日收盘与MA50/150/200硬门。
    平台量≤拉升段75%、多窗口量能与完整性门不变，且不修改底层平台标签。
    """
    if not platform or not platform.get('formed'):
        return None
    reasons = []
    # 日线趋势只由末尾统一资格包装器加入，避免污染structureFormed的结构判断。
    if platform.get('amplitude') is None or platform['amplitude'] > 12:
        reasons.append('平台振幅>12%')
    if not _platform_contraction_practical_ok([x / 100 for x in platform.get('segAmps') or []]):
        reasons.append('平台三段价格未满足务实收缩')
    days = platform.get('days')
    plat = bars[-days:] if days and len(bars) > days else []
    daily = []
    if plat:
        before = bars[-days - 1]
        for i, bar in enumerate(plat):
            previous = before if i == 0 else plat[i - 1]
            if previous[3] > 0:
                daily.append({'date': bar[0], 'first': i == 0,
                              'pct': (bar[3] / previous[3] - 1) * 100})
    breaches = [x for x in daily if x['pct'] <= -5.0]
    integrity_ok = bool(plat) and len(daily) == len(plat) and not breaches
    if not integrity_ok:
        reasons.append('平台首日相对前收或内部单日收跌≥5%（仅拒VCP属性）' if breaches
                       else '平台单日完整性数据不足')
    first = next((x for x in daily if x['first']), None)
    worst = min(daily, key=lambda x: x['pct']) if daily else None
    narrow_integrity = {
        'pass': integrity_ok, 'limitPct': -5.0,
        'firstDayPct': round(first['pct'], 2) if first else None,
        'worstDayPct': round(worst['pct'], 2) if worst else None,
        'worstDate': worst['date'] if worst else None,
        'breaches': [{'date': x['date'], 'first': x['first'], 'pct': round(x['pct'], 2)}
                     for x in breaches],
        'scope': '仅VCP属性，不修改底层平台标签'}
    vol_ratio = platform.get('volRatio')
    if vol_ratio is None or vol_ratio > PLATFORM_VCP_STAGE_VOL_MAX:
        reasons.append('平台/拉升段均量比>0.75')
    volume_ma = _vcp_volume_ma_evidence(bars, VCP_DAILY_WIN)
    if not volume_ma['pass']:
        reasons.append(volume_ma['reason'])
    recent_volume = _vcp_recent_volume_quality(bars, platform.get('pivot'))
    if not recent_volume['pass']:
        reasons.append(recent_volume['reason'])
    trend60 = bars[-1][3] / bars[-61][3] - 1 if len(bars) > 61 and bars[-61][3] > 0 else None
    drift = bars[-1][3] / bars[-platform['days']][3] - 1 if platform.get('days') else None
    stable = trend60 is not None and (trend60 >= -0.10 or
             (drift is not None and abs(drift) <= 0.03 and vol_ratio is not None and vol_ratio <= 0.75))
    if not stable:
        reasons.append('近60日明显下跌且平台未稳定')
    formed = not reasons
    note = None
    if formed:
        note = (f"平台型VCP属性：{platform['days']}日振幅{platform['amplitude']:.1f}%≤12%，"
                f"三段振幅{'→'.join(f'{x:.1f}' for x in platform['segAmps'])}%，"
                "务实收缩最多一次≤前次1.25的温和反复且末段<首段；"
                "平台首日相对前收及内部单日收跌均<5%（仅属性门，不改底层平台标签）；"
                "日线收盘>MA50且MA50>MA150>MA200；VCP孕育期内不得先于最终突破创出新高，接近新高允许；"
                f"平台/拉升段均量{vol_ratio:.2f}≤0.75，"
                f"MA10/MA20/MA50={volume_ma['ma10']:.0f}/{volume_ma['ma20']:.0f}/{volume_ma['maBase']:.0f}，"
                f"MA10/MA50={volume_ma['ma10ToBase']:.3f}≤1.20（不强制短长均量排列）；"
                f"60日趋势{trend60 * 100:.1f}%、平台漂移{drift * 100:.1f}%，"
                "若60日跌幅超10%须同时满足|漂移|≤3%及上述阶段缩量；横盘仅为优选标签；单标签仍为平台整理，不伪造双标签。")
    return _apply_vcp_daily_trend_eligibility(
            {'formed': formed, 'style': 'platform_vcp', 'rejectReasons': reasons,
            'histPct': round(hist_pct, 1) if hist_pct is not None else None,
            'distHigh250': round(dist_high250, 2) if dist_high250 is not None else None,
            'platformDays': platform.get('days'), 'amplitudePct': platform.get('amplitude'),
            'segAmpsPct': platform.get('segAmps'),
            'startDate': plat[0][0] if plat else None, 'endDate': bars[-1][0],
            'anchorHigh': plat[0][1] if plat else None, 'pivot': platform.get('pivot'),
            'contractionMode': platform.get('contractionMode') or 'strict',
            'narrowIntegrity': narrow_integrity, 'platformToRallyVol': vol_ratio,
            'volumeMA': volume_ma, 'recentVolumeQuality': recent_volume,
            'trend60Pct': round(trend60 * 100, 2) if trend60 is not None else None,
            'platformDriftPct': round(drift * 100, 2) if drift is not None else None,
            'note': note}, bars)


def _vcp_level_strict(bars, win, k, max_dd=None, max_contraction=None,
                      dist_high250=None, hist_pct=None, practical=False, trend_bars=None):
    """VCP摆动证据：只有严格价格收缩可成型，务实反复序列不再独立形成VCP。

    成型还须总体段量收缩、近期量未同步重新放大、右侧无持续下滑/剧烈起伏，
    且距枢轴处于-5%~+4%。任务113移除一年位置排除；trend_bars可为周线结构显式提供原始日线。
    突破日的近期量只审查突破前基底，不读取后续行情。
    任务117起收缩口径为相邻振幅相对差异≤5%（含相等），不再要求逐次严格递减。
    """
    trend_bars = bars if trend_bars is None else trend_bars
    bars = bars[-win:]
    if len(bars) < 12:
        return None
    if max_dd is not None:
        w_hi = max(x[1] for x in bars)
        w_lo = min(x[2] for x in bars)
        if w_hi <= 0 or (w_hi - w_lo) / w_hi > max_dd:
            return None
    sh = _vcp_swing_highs(bars, k)
    if len(sh) < MINERVINI_MIN_CONTR + 1:
        return None
    sh = sh[-(MINERVINI_MIN_CONTR + 3):]
    depths, seg_vols, seg_lows = [], [], []
    for a, b in zip(sh, sh[1:]):
        hi = bars[a][1]
        lo = min(x[2] for x in bars[a:b + 1])
        if hi <= 0:
            return None
        depths.append((hi - lo) / hi * 100)
        seg_lows.append(lo)
        seg_vols.append(sum(x[4] for x in bars[a:b + 1]) / (b - a + 1))
    if len(depths) < MINERVINI_MIN_CONTR:
        return None
    if max_contraction is not None and any(d > max_contraction for d in depths):
        return None
    # 任务117（2026-11-25 用户拍板）：相邻振幅相对差异≤5%（含相等）即通过，
    # 不再要求逐次严格递减，也不再附加"末次<首次"的总体递减要求。
    marks = [True] + [depths[i] <= depths[i - 1] * VCP_SWING_ADJACENT_TOL + VCP_SWING_ADJACENT_EPS
                      for i in range(1, len(depths))]
    dec_strict = bool(all(marks))
    # dec_practical 仅作结构证据、永不独立成型，口径保持原样（10%容差+总体递减），不受任务117影响。
    practical_marks = [depths[i] <= depths[i - 1] * MINERVINI_VCP_TOL
                       for i in range(1, len(depths))]
    dec_practical = bool(depths[-1] < depths[0]
                         and sum(not x for x in practical_marks) <= VCP_PRACTICAL_MAX_EXPANSIONS
                         and all(depths[i] <= depths[i - 1] * VCP_PRACTICAL_TOL
                                 for i in range(1, len(depths))))
    segment_vol_ok = bool(seg_vols[0] > 0 and seg_vols[-1] < seg_vols[0])
    volume_ma = _vcp_volume_ma_evidence(bars, win)
    pivot = bars[sh[-1]][1]
    close = bars[-1][3]
    dist = (pivot / close - 1) * 100 if close > 0 else 999
    recent_volume = _vcp_recent_volume_quality(bars, pivot)
    right_quality = _vcp_right_side_quality(bars)
    reasons = list(right_quality['rejectReasons'])
    if not recent_volume['pass']:
        reasons.append(recent_volume['reason'])
    if not volume_ma['pass']:
        reasons.append(volume_ma['reason'])
    if not (-5.0 <= dist <= VCP_READY_DIST_MAX):
        reasons.append(f'距枢轴{dist:.1f}%超出VCP就绪窗-5%~+4%')
    strict_formed = dec_strict and segment_vol_ok and not reasons
    # practical_formed只保留兼容字段；务实摆动本身永远不足以形成VCP。
    practical_formed = False
    vol50 = sum(x[4] for x in bars[-50:]) / min(50, len(bars))
    price_mode = 'strict' if dec_strict else ('practical' if dec_practical else '未递减')
    structure_start = bars[sh[0]][0]
    gestation_start, gestation_end = structure_start, bars[-1][0]
    # 周线索引用YYYYWww；新高门和日线趋势一样必须映射回原始交易日，不能把周键当日期。
    if 'W' in structure_start and trend_bars:
        try:
            year_text, week_text = structure_start.split('W', 1)
            iso_year, iso_week = int(year_text), int(week_text)
            daily_in_week = [b[0] for b in trend_bars
                             if (lambda d: d.isocalendar().year == iso_year and d.isocalendar().week == iso_week)(
                                 datetime.strptime(b[0], '%Y%m%d'))]
            if daily_in_week:
                gestation_start = daily_in_week[0]
            gestation_end = trend_bars[-1][0]
        except (ValueError, TypeError):
            gestation_start, gestation_end = structure_start, trend_bars[-1][0]
    return _apply_vcp_daily_trend_eligibility(
            {'contractions': [round(x, 1) for x in depths],
            'contractionsOk': marks,
            'count': len(depths), 'decreasing': dec_strict,
            'practicalDecreasing': dec_practical, 'priceMode': price_mode,
            'structurePath': 'swing_strict' if dec_strict else 'swing_evidence_only',
            'volTrend': '递减' if segment_vol_ok else '未递减',
            'volFirst': round(seg_vols[0], 1), 'volLast': round(seg_vols[-1], 1),
            'volumeMA': volume_ma, 'recentVolumeQuality': recent_volume,
            'rightSideQuality': right_quality, 'rejectReasons': reasons,
            'practical': bool(practical),
            'pivot': round(pivot, 2), 'distPct': round(dist, 1),
            'invalidation': round(seg_lows[-1], 2),
            'volConfirm': round(vol50 * BREAKOUT_VOL_X, 1),
            'startDate': gestation_start, 'endDate': gestation_end, 'anchorHigh': bars[sh[0]][1],
            'structureStartDate': structure_start, 'structureEndDate': bars[-1][0],
            'formed': bool(strict_formed or practical_formed)}, trend_bars)


def _vcp_fixed_base(bars, min_days=15, max_days=50, max_amp=0.105):
    """固定区间紧致VCP：承接非机械摆动序列的真实三段收缩。

    每个识别日独立搜索15~50日、振幅≤10.5%的区间；只按当时振幅、阶段量比和枢轴距离选最佳结构。
    不沿用摆动路径的临近一年新高硬拒，也不使用后续收益或突破成败。
    """
    if len(bars) < max_days + 20:
        return None
    candidates = []
    close = bars[-1][3]
    if close <= 0:
        return None
    for n in range(min_days, max_days + 1):
        base = bars[-n:]
        hi, lo = max(x[1] for x in base), min(x[2] for x in base)
        if lo <= 0:
            continue
        amplitude = (hi - lo) / lo
        if amplitude > max_amp:
            continue
        seg = n // 3
        seg_amps, seg_vols = [], []
        for i in range(3):
            part = base[i * seg:(i + 1) * seg] if i < 2 else base[i * seg:]
            part_lo = min(x[2] for x in part)
            if part_lo <= 0:
                break
            seg_amps.append((max(x[1] for x in part) - part_lo) / part_lo)
            seg_vols.append(sum(x[4] for x in part) / len(part))
        if len(seg_amps) != 3 or not _platform_contraction_practical_ok(seg_amps):
            continue
        rally = bars[-(n + 20):-n]
        rally_vol = sum(x[4] for x in rally) / len(rally)
        base_vol = sum(x[4] for x in base) / n
        if rally_vol <= 0 or base_vol >= rally_vol or seg_vols[-1] >= seg_vols[0]:
            continue
        pivot = hi
        dist = (pivot / close - 1) * 100
        if not (-5.0 <= dist <= VCP_READY_DIST_MAX):
            continue
        recent_volume = _vcp_recent_volume_quality(bars, pivot)
        right_quality = _vcp_right_side_quality(bars)
        if not recent_volume['pass'] or not right_quality['pass']:
            continue
        vol_ratio = base_vol / rally_vol
        candidates.append({
            'type': 'VCP收缩型', 'structurePath': 'fixed_base', 'priceMode': 'fixed_base',
            'days': n, 'amplitude': round(amplitude * 100, 1),
            'segAmps': [round(x * 100, 1) for x in seg_amps],
            'contractionMode': 'practical', 'volRatio': round(vol_ratio, 3),
            'volFirst': round(seg_vols[0], 1), 'volLast': round(seg_vols[-1], 1),
            'pivot': round(pivot, 2), 'distPct': round(dist, 1),
            'invalidation': round(lo, 2),
            'volConfirm': round(sum(x[4] for x in bars[-50:]) / min(50, len(bars)) * BREAKOUT_VOL_X, 1),
            'recentVolumeQuality': recent_volume, 'rightSideQuality': right_quality,
            'formed': True, 'startDate': base[0][0], 'endDate': base[-1][0],
            'anchorHigh': base[0][1],
            'selectionScore': [round(amplitude, 6), round(vol_ratio, 6), round(abs(dist), 3), -n]})
    if not candidates:
        return None
    # 紧致度优先，其次总体量缩、贴近枢轴，最后才以较长区间作稳定排序；无未来数据。
    return _apply_vcp_daily_trend_eligibility(
        min(candidates, key=lambda x: x['selectionScore']), bars)


VCP_LOW_VOL_TIGHT_ENTRY_ID = 'low_vol_tight'
VCP_LOW_VOL_TIGHT_MIN_DAYS = 31             # 持续>30交易日：至少31日，30日不通过
VCP_LOW_VOL_TIGHT_MAX_DAYS = 250
VCP_LOW_VOL_TIGHT_AMPLITUDE_MAX = 0.08      # 沿用(high-low)/low；严格<8%，8.00%不通过
VCP_LOW_VOL_TIGHT_VOL20_MIN_RATIO = 0.90    # 严格>90%，恰好90%不通过
VCP_LOW_VOL_TIGHT_VOL20_SAMPLES = 20


def _vcp_pit_vol20_flags(bars):
    """任务115逐日PIT VOL20证据；均线含当日及此前19根，绝不读取未来。

    不足20根的日期保留在区间分母，但below=False，不得冒充缩量；等于VOL20也不算低于。
    """
    ordered = list(bars or [])
    flags = []
    for i, bar in enumerate(ordered):
        samples = min(VCP_LOW_VOL_TIGHT_VOL20_SAMPLES, i + 1)
        sufficient = i + 1 >= VCP_LOW_VOL_TIGHT_VOL20_SAMPLES
        ma20 = (sum(x[4] for x in ordered[i - 19:i + 1]) / 20) if sufficient else None
        below = bool(sufficient and ma20 is not None and bar[4] < ma20)
        flags.append({'date': bar[0], 'volume': round(float(bar[4]), 4),
                      'samples': samples, 'sufficient': sufficient,
                      'ma20': round(ma20, 4) if ma20 is not None else None,
                      'belowVol20': below})
    return flags


def _vcp_low_vol_tight_window(bars, days, volume_flags=None):
    """任务115独立低量窄幅VCP单个窗口；除五项硬门外不加传统收缩条件。

    振幅沿用固定区间口径=(区间最高价-区间最低价)/区间最低价；持续>30交易日；
    期间低于当日PIT VOL20的天数/全部区间交易日严格>90%，不足20根不计缩量。
    枢轴取最后一日之前的区间高点，避免正常最终突破被突破日自身高点误杀。
    """
    ordered = list(bars or [])
    base = ordered[-days:] if days and len(ordered) >= days else []
    evidence = {
        'entryId': VCP_LOW_VOL_TIGHT_ENTRY_ID, 'entryLabel': '低量窄幅独立VCP',
        'pass': False, 'startDate': base[0][0] if base else None,
        'endDate': base[-1][0] if base else None, 'tradingDays': len(base),
        'minTradingDays': VCP_LOW_VOL_TIGHT_MIN_DAYS, 'durationOperator': '>30',
        'amplitudePct': None, 'amplitudeLimitPct': 8.0, 'amplitudeOperator': '<',
        'amplitudeBasis': '(interval_max_high-interval_min_low)/interval_min_low*100',
        'intervalHigh': None, 'intervalLow': None,
        'belowVol20Days': 0, 'belowVol20RatioPct': 0.0,
        'belowVol20ThresholdPct': 90.0, 'belowVol20Operator': '>',
        'vol20Window': 20, 'vol20MinSamples': 20, 'vol20IncludesCurrentDay': True,
        'vol20ValidDays': 0, 'vol20InsufficientDays': 0,
        'insufficientNotCountedAsBelow': True, 'pitOnly': True,
        'traditionalContractionsRequired': False, 'regularSwingRequired': False,
        'pivotBasis': 'interval_high_before_final_day',
        'volumeChecks': [], 'rejectReasons': [],
    }
    if not base:
        evidence['rejectReasons'].append('低量窄幅VCP区间样本不足')
        return _apply_vcp_daily_trend_eligibility({
            'type': 'VCP收缩型', 'formed': False, 'structureFormed': False,
            'structurePath': VCP_LOW_VOL_TIGHT_ENTRY_ID,
            'vcpEntryId': VCP_LOW_VOL_TIGHT_ENTRY_ID, 'vcpEntryLabel': '低量窄幅独立VCP',
            'vcpStructure': evidence, 'rejectReasons': list(evidence['rejectReasons'])}, ordered)

    hi = max(x[1] for x in base)
    lo = min(x[2] for x in base)
    amplitude = (hi - lo) / lo if lo > 0 else None
    flags = (volume_flags if volume_flags is not None else _vcp_pit_vol20_flags(ordered))[-days:]
    low_days = sum(x['belowVol20'] for x in flags)
    valid_days = sum(x['sufficient'] for x in flags)
    ratio = low_days / len(base) if base else 0.0
    pivot = max(x[1] for x in base[:-1]) if len(base) > 1 else hi
    close = base[-1][3]
    reasons = []
    duration_ok = len(base) > 30
    amplitude_ok = amplitude is not None and amplitude < VCP_LOW_VOL_TIGHT_AMPLITUDE_MAX
    volume_ok = ratio > VCP_LOW_VOL_TIGHT_VOL20_MIN_RATIO
    if not duration_ok:
        reasons.append(f'持续{len(base)}个交易日未超过30日（至少31日，30日不通过）')
    if not amplitude_ok:
        reasons.append('区间振幅未达到严格<8%（8.00%不通过）' if amplitude is not None
                       else '区间最低价为非正数，振幅不可计算')
    if not volume_ok:
        reasons.append(f'低于PIT VOL20占比{ratio * 100:.6f}%未严格超过90%（恰好90%不通过）')
    evidence.update({
        'pass': bool(duration_ok and amplitude_ok and volume_ok),
        'amplitudePct': round(amplitude * 100, 6) if amplitude is not None else None,
        'intervalHigh': round(hi, 4), 'intervalLow': round(lo, 4),
        'belowVol20Days': low_days, 'belowVol20RatioPct': round(ratio * 100, 6),
        'vol20ValidDays': valid_days, 'vol20InsufficientDays': len(base) - valid_days,
        'volumeChecks': flags, 'rejectReasons': reasons,
    })
    structure = evidence['pass']
    dist = (pivot / close - 1) * 100 if close > 0 else 999
    note = None
    if structure:
        note = (f"低量窄幅独立VCP：{base[0][0]}～{base[-1][0]}，持续{len(base)}个交易日>30；"
                f"区间高{hi:.4f}/低{lo:.4f}，振幅{amplitude * 100:.6f}%<8%"
                "（振幅=(区间最高价-区间最低价)/区间最低价）；"
                f"低于当日PIT VOL20共{low_days}/{len(base)}日，占{ratio * 100:.6f}%>90%，"
                f"VOL20有效{valid_days}日/不足{len(base) - valid_days}日，不足样本不计缩量；"
                "无需传统三次收缩或规律摆动，不另加阶段量比或右侧质量门；"
                "仍须任务113日线严格多头与样本门、任务114孕育期新高门。")
    candidate = {
        'type': 'VCP收缩型', 'formed': structure, 'structureFormed': structure,
        'structurePath': VCP_LOW_VOL_TIGHT_ENTRY_ID,
        'vcpEntryId': VCP_LOW_VOL_TIGHT_ENTRY_ID, 'vcpEntryLabel': '低量窄幅独立VCP',
        'vcpStructure': evidence, 'days': len(base), 'amplitude': evidence['amplitudePct'],
        'pivot': round(pivot, 4), 'distPct': round(dist, 4),
        'invalidation': round(lo, 4),
        'volConfirm': round(sum(x[4] for x in ordered[-50:]) / min(50, len(ordered)) * BREAKOUT_VOL_X, 4),
        'startDate': base[0][0], 'endDate': base[-1][0], 'anchorHigh': base[0][1],
        'rejectReasons': reasons, 'note': note,
        'selectionScore': [-len(base), amplitude if amplitude is not None else 999, -ratio],
    }
    return _apply_vcp_daily_trend_eligibility(candidate, ordered)


def _vcp_low_vol_tight_base(bars, min_days=VCP_LOW_VOL_TIGHT_MIN_DAYS,
                            max_days=VCP_LOW_VOL_TIGHT_MAX_DAYS):
    """搜索当时可见的31~250日窗口；任一完整通过五门的窗口即可取得独立资格。"""
    ordered = list(bars or [])
    upper = min(max_days, VCP_LOW_VOL_TIGHT_MAX_DAYS, len(ordered) - 20)
    lower = max(VCP_LOW_VOL_TIGHT_MIN_DAYS, min_days)
    if upper < lower:
        return None
    volume_flags = _vcp_pit_vol20_flags(ordered)
    candidates = [_vcp_low_vol_tight_window(ordered, n, volume_flags) for n in range(lower, upper + 1)]
    eligible = [x for x in candidates if x.get('formed')]
    # 若全部资格失败，保留一个结构成立的候选供日线/孕育排除证据使用。
    pool = eligible or [x for x in candidates if x.get('structureFormed')]
    if not pool:
        return None
    return min(pool, key=lambda x: x['selectionScore'])


# ── 底部反转型 VCP（2026-12-07 用户批准）──
# 与 Stage 2 摆动、固定区间、低量窄幅入口并列：允许底部第一段较大，随后三段收紧。
# 结构成立并不等于正式入围；还必须绑定同一识别日的正式周线底部、区间资金与自身估值证据。
VCP_BOTTOM_REVERSAL_ENTRY_ID = 'bottom_reversal'
VCP_BOTTOM_REVERSAL_ENTRY_LABEL = '底部反转VCP'
VCP_BOTTOM_REVERSAL_WINDOW = 60
VCP_BOTTOM_REVERSAL_K = 2
VCP_BOTTOM_REVERSAL_MAX_DD = 0.30
VCP_BOTTOM_REVERSAL_SEGMENT_MAX_PCT = (20.0, 12.0, 9.0)


def _vcp_bottom_reversal_base(bars):
    """只识别最近连续四个摆动高点形成的三段收缩，不读取未来数据。

    首/中/末段上限分别20%/12%/9%，60日总深度≤30%；相邻段沿用普通摆动VCP
    的+5%相对容差。日线均线在这里只记录事实，不作结构硬门，正式资格由
    _apply_bottom_reversal_eligibility 绑定完整底部证据后决定。
    """
    ordered = list(bars or [])
    window = ordered[-VCP_BOTTOM_REVERSAL_WINDOW:]
    if len(window) < 12:
        return None
    swing = _vcp_swing_highs(window, VCP_BOTTOM_REVERSAL_K)
    if len(swing) < MINERVINI_MIN_CONTR + 1:
        return None
    # 只评估以最后一个摆动高点结尾的连续四高点，避免更早无关波动污染当前基底。
    swing = swing[-(MINERVINI_MIN_CONTR + 1):]
    depths, segment_vols, segment_lows = [], [], []
    for first, last in zip(swing, swing[1:]):
        high = window[first][1]
        low = min(x[2] for x in window[first:last + 1])
        if high <= 0 or low <= 0 or last <= first:
            return None
        depths.append((high - low) / high * 100)
        segment_lows.append(low)
        segment_vols.append(sum(x[4] for x in window[first:last + 1]) / (last - first + 1))
    window_high = max(x[1] for x in window)
    window_low = min(x[2] for x in window)
    max_drawdown = ((window_high - window_low) / window_high * 100
                    if window_high > 0 and window_low > 0 else 100.0)
    cap_marks = [depth <= cap + 1e-9
                 for depth, cap in zip(depths, VCP_BOTTOM_REVERSAL_SEGMENT_MAX_PCT)]
    adjacent_marks = [True] + [
        depths[i] <= depths[i - 1] * VCP_SWING_ADJACENT_TOL + VCP_SWING_ADJACENT_EPS
        for i in range(1, len(depths))]
    segment_volume_ok = bool(segment_vols[0] > 0 and segment_vols[-1] < segment_vols[0])
    pivot = window[swing[-1]][1]
    close = window[-1][3]
    dist = (pivot / close - 1) * 100 if close > 0 else 999
    volume_ma = _vcp_volume_ma_evidence(window, len(window))
    recent_volume = _vcp_recent_volume_quality(window, pivot)
    right_quality = _vcp_right_side_quality(window)
    reasons = []
    if max_drawdown > VCP_BOTTOM_REVERSAL_MAX_DD * 100 + 1e-9:
        reasons.append(f'60日最大回撤{max_drawdown:.4f}%超过30%')
    for i, (depth, cap, ok) in enumerate(zip(depths, VCP_BOTTOM_REVERSAL_SEGMENT_MAX_PCT, cap_marks), 1):
        if not ok:
            reasons.append(f'第{i}段收缩{depth:.4f}%超过{cap:g}%')
    if not all(adjacent_marks):
        reasons.append('相邻收缩相对差异超过5%')
    if not segment_volume_ok:
        reasons.append('末段均量未低于首段')
    for evidence in (volume_ma, recent_volume):
        if not evidence['pass'] and evidence.get('reason'):
            reasons.append(evidence['reason'])
    reasons.extend(right_quality['rejectReasons'])
    if not (-5.0 <= dist <= VCP_READY_DIST_MAX):
        reasons.append(f'距枢轴{dist:.1f}%超出VCP就绪窗-5%~+4%')
    structure = not reasons
    start_date = window[swing[0]][0]
    trend = _vcp_daily_trend_gate(ordered)
    gestation = _vcp_gestation_new_high_gate(
        ordered, start_date, pivot, window[-1][0], window[swing[0]][1])
    return {
        'type': 'VCP收缩型', 'structurePath': VCP_BOTTOM_REVERSAL_ENTRY_ID,
        'vcpEntryId': VCP_BOTTOM_REVERSAL_ENTRY_ID,
        'vcpEntryLabel': VCP_BOTTOM_REVERSAL_ENTRY_LABEL,
        'contractions': [round(x, 4) for x in depths], 'contractionsOk': adjacent_marks,
        'segmentCapsPct': list(VCP_BOTTOM_REVERSAL_SEGMENT_MAX_PCT),
        'segmentCapOk': cap_marks, 'count': len(depths),
        'decreasing': bool(all(adjacent_marks)),
        'swingHighDates': [window[i][0] for i in swing],
        'maxDrawdownPct': round(max_drawdown, 4),
        'maxDrawdownLimitPct': VCP_BOTTOM_REVERSAL_MAX_DD * 100,
        'volTrend': '递减' if segment_volume_ok else '未递减',
        'volFirst': round(segment_vols[0], 4), 'volLast': round(segment_vols[-1], 4),
        'volumeLastToFirst': (round(segment_vols[-1] / segment_vols[0], 6)
                              if segment_vols[0] > 0 else None),
        'volumeMA': volume_ma, 'recentVolumeQuality': recent_volume,
        'rightSideQuality': right_quality, 'rejectReasons': reasons,
        'pivot': round(pivot, 4), 'distPct': round(dist, 4),
        'invalidation': round(segment_lows[-1], 4),
        'volConfirm': round(sum(x[4] for x in ordered[-50:]) / min(50, len(ordered)) * BREAKOUT_VOL_X, 4),
        'startDate': start_date, 'endDate': window[-1][0], 'anchorHigh': window[swing[0]][1],
        'structureStartDate': start_date, 'structureEndDate': window[-1][0],
        'structureFormed': bool(structure), 'formed': False,
        'eligible': False, 'displayEligible': False,
        'dailyTrend': trend, 'dailyTrendPass': bool(trend['pass']),
        'vcpGestation': gestation, 'gestationPass': bool(gestation['pass']),
        'bottomAdmissionPass': False, 'patternEvidence': None,
    }


def _apply_bottom_reversal_eligibility(candidate, bars, bottom):
    """结构、孕育期与完整底部证据共同决定资格；均线未多头只进瑕疵储备。"""
    if not candidate:
        return None
    result = dict(candidate)
    bottom_evidence = copy.deepcopy(bottom) if bottom else None
    bottom_pass = bool(
        bottom_evidence and bottom_evidence.get('shapeRecognized') is True
        and bottom_evidence.get('formalAdmission') is True
        and bottom_evidence.get('displayEligible') is True
        and bottom_evidence.get('moneyflowPass') is True
        and bottom_evidence.get('moneyflowCoveragePct') == 100
        and isinstance(bottom_evidence.get('intervalNetInflow'), (int, float))
        and not isinstance(bottom_evidence.get('intervalNetInflow'), bool)
        and bottom_evidence.get('intervalNetInflow') > 0
        and bottom_evidence.get('valuationPass') is True
        and bottom_evidence.get('valuationScorePct') is not None
        and bottom_evidence.get('valuationScorePct') <= STOCK_VALUATION_MAX_PCT)
    structure = bool(result.get('structureFormed'))
    gestation_pass = bool((result.get('vcpGestation') or {}).get('pass'))
    eligible = bool(structure and bottom_pass and gestation_pass)
    trend = result.get('dailyTrend') or _vcp_daily_trend_gate(bars)
    defects = list(result.get('defects') or [])
    if eligible and not trend.get('pass'):
        defects.append('日线收盘/MA50/MA150/MA200未全部满足严格多头；底部反转VCP仅入瑕疵储备')
    reasons = list(result.get('rejectReasons') or [])
    if not bottom_pass:
        reasons.extend((bottom_evidence or {}).get('patternReasons') or ['正式周线底部、完整区间资金或自身估值证据缺失'])
    reasons.extend((result.get('vcpGestation') or {}).get('rejectReasons') or [])
    # 去重但保持证据顺序；不改变其他VCP入口的 rejectReasons。
    reasons = list(dict.fromkeys(str(x) for x in reasons if x))
    result.update({
        'formed': eligible, 'eligible': eligible, 'displayEligible': eligible,
        'bottomAdmissionPass': bottom_pass, 'patternEvidence': bottom_evidence,
        'dailyTrend': trend, 'dailyTrendPass': bool(trend.get('pass')),
        'gestationPass': gestation_pass, 'defects': defects, 'rejectReasons': reasons,
        'note': (f"底部反转VCP：{result.get('startDate')}～{result.get('endDate')}，"
                 f"三段{'→'.join(str(x) for x in result.get('contractions') or [])}%"
                 f"（上限20%→12%→9%，相邻相对差异≤5%），60日最大回撤{result.get('maxDrawdownPct')}%≤30%，"
                 f"末/首段均量比{result.get('volumeLastToFirst')}；正式周线底部、完整区间净流入>0与自身PE/PB历史分位≤40%共同确认；"
                 f"日线严格多头={'通过' if trend.get('pass') else '未通过，仅入瑕疵储备，不升精选或无瑕疵共振'}。"
                 if eligible else None),
    })
    return result


def _cup_weekly_trend(bars):
    """杯柄专用长期趋势门（任务86）；不触碰broadOsc的MA50>150>200规则。

    只用最近已完成周线。无瑕疵：周收≥BOLL99中轨×0.97且MA150>MA200；
    包容：未达中轨条件，但连续收在下轨下方不足4周，可作深度回踩瑕疵；
    拒绝：连续≥4周收在下轨下方。MA150/200正利差及扩大仅作证据，MA50不看不否决。
    """
    if len(bars) < 5:
        return {'pass': False, 'reason': '数据不足'}
    rows = [(b[0], b[3], b[1], b[2], b[4]) for b in bars]
    weekly = _osc_weekly_bars(rows)[:-1]       # 当前未完成周不参与
    closes = [b[3] for b in weekly]
    if len(closes) < 200:
        return {'pass': False, 'reason': f'仅{len(closes)}根已完成周线，不足200周',
                'weeks': len(closes)}
    mid, _, lower = _boll_series(closes, 99, 2.0)
    close, m, lo = closes[-1], mid[-1], lower[-1]
    below = 0
    below_lower = 0
    for i in range(len(closes) - 1, -1, -1):
        if mid[i] is not None and closes[i] < mid[i]:
            below += 1
        else:
            break
    for i in range(len(closes) - 1, -1, -1):
        if lower[i] is not None and closes[i] < lower[i]:
            below_lower += 1
        else:
            break
    boll_a = close >= m * 0.97
    boll_effective_breakdown = below_lower >= 4
    boll_b = not boll_a and not boll_effective_breakdown  # 深度回踩包容档
    boll_pass = not boll_effective_breakdown             # 中轨型或包容型；有效破位拒绝
    ma150 = sum(closes[-150:]) / 150
    ma200 = sum(closes[-200:]) / 200
    ma150_prev = sum(closes[-151:-1]) / 150 if len(closes) >= 151 else None
    ma200_prev = sum(closes[-201:-1]) / 200 if len(closes) >= 201 else None
    spread = (ma150 / ma200 - 1) * 100 if ma200 > 0 else None
    prev_spread = ((ma150_prev / ma200_prev - 1) * 100
                   if ma150_prev is not None and ma200_prev else None)
    ma_bull = ma150 > ma200
    return {'pass': bool(boll_a and ma_bull), 'completedWeekEnd': weekly[-1][2],
            'weeks': len(closes), 'weeklyClose': round(close, 4),
            'bollMid99': round(m, 4), 'closeToMid': round(close / m, 4),
            'bollLower99': round(lo, 4), 'closeToLower': round(close / lo, 4) if lo > 0 else None,
            'weeksBelowMid': below, 'weeksBelowLower': below_lower,
            'bollA': boll_a, 'bollB': boll_b, 'bollTolerated': boll_b,
            'bollEffectiveBreakdown': boll_effective_breakdown,
            'bollPass': boll_pass, 'ma150': round(ma150, 4), 'ma200': round(ma200, 4),
            'maBull150_200': ma_bull,
            'spreadPct': round(spread, 3) if spread is not None else None,
            'prevSpreadPct': round(prev_spread, 3) if prev_spread is not None else None,
            'spreadExpanding': spread is not None and prev_spread is not None and spread > prev_spread,
            'ma150Rising': ma150 > ma150_prev if ma150_prev is not None else None,
            'ma200Rising': ma200 > ma200_prev if ma200_prev is not None else None}


def _weekly_ma150_200_display_gate(weekly_trend):
    """形态精扫通用周MA状态门：只看MA150与MA200的相对关系。

    MA150<MA200为明确空头，直接拒绝；相等或多头不被本门误杀。不足200根
    已完成周线或均线缺失时返回不通过，绝不把未知状态伪造成安全通过。
    本门不看价格与均线关系，也不新增MA50条件；BOLL等旧瑕疵机制不变。
    """
    weeks = weekly_trend.get('weeks', 0)
    ma150, ma200 = weekly_trend.get('ma150'), weekly_trend.get('ma200')
    if weeks < 200 or ma150 is None or ma200 is None:
        return {'pass': False, 'state': 'unknown',
                'reason': weekly_trend.get('reason') or '周MA150/200数据不足'}
    if ma150 < ma200:
        return {'pass': False, 'state': 'bearish', 'reason': '周MA150<MA200空头排列'}
    return {'pass': True, 'state': 'bull' if ma150 > ma200 else 'neutral',
            'reason': None}


def _cup_right_side_gate(cup_hi, pivot, right_side):
    """任务95共用右侧硬门：返回可复算证据与透明拒绝原因，不看股票代码。"""
    if cup_hi <= 0 or pivot <= 0 or not right_side:
        return {'pass': False, 'rejectReasons': ['杯沿/枢轴或右侧回升段无效']}
    pivot_recovery = pivot / cup_hi * 100
    right_high = max(b[1] for b in right_side)
    right_overshoot = (right_high / cup_hi - 1) * 100
    reasons = []
    if pivot_recovery < CUP_PIVOT_RECOVERY_MIN - 1e-9:
        reasons.append(f'枢轴收复原杯沿仅{pivot_recovery:.2f}%，低于{CUP_PIVOT_RECOVERY_MIN:.0f}%')
    if right_overshoot > CUP_RIGHT_OVERSHOOT_MAX + 1e-9:
        reasons.append(f'柄前右侧超原杯沿{right_overshoot:.2f}%，超过{CUP_RIGHT_OVERSHOOT_MAX:.0f}%')
    return {'pass': not reasons, 'pivotRecovery': round(pivot_recovery, 2),
            'rightSideHigh': round(right_high, 2),
            'rightSideOvershootPct': round(right_overshoot, 2),
            'rejectReasons': reasons,
            'structureGate': {'pivotRecoveryMin': CUP_PIVOT_RECOVERY_MIN,
                              'rightSideOvershootMax': CUP_RIGHT_OVERSHOOT_MAX}}


def _cup_shape_gate(body, cup_lo):
    """任务96：U形杯底须在最低价上方3%区域停留至少3日，排除2日尖V。"""
    if cup_lo <= 0 or not body:
        return {'pass': False, 'rejectReasons': ['杯身或杯底无效']}
    zone_limit = cup_lo * (1 + CUP_BOTTOM_ZONE_PCT)
    dates = [b[0] for b in body if b[2] <= zone_limit + 1e-12]
    reasons = ([] if len(dates) >= CUP_BOTTOM_ZONE_MIN_DAYS else
               [f'杯底{CUP_BOTTOM_ZONE_PCT:.0%}区域仅{len(dates)}日，'
                f'少于{CUP_BOTTOM_ZONE_MIN_DAYS}日，属于尖V而非充分筑底'])
    return {'pass': not reasons, 'bottomZoneDays': len(dates),
            'bottomZonePct': round(CUP_BOTTOM_ZONE_PCT * 100, 1),
            'bottomZoneLimit': round(zone_limit, 4), 'bottomZoneDates': dates,
            'rejectReasons': reasons,
            'structureGate': {'bottomZonePct': round(CUP_BOTTOM_ZONE_PCT * 100, 1),
                              'bottomZoneMinDays': CUP_BOTTOM_ZONE_MIN_DAYS}}


CUP_HANDLE_FUZZY_POS_MIN = 0.35  # 仅普通精扫瑕疵档；干净杯与首次信号仍要求50%
CUP_HANDLE_CLEAN_AMP_MAX = 0.08  # 任务99：8~10%仍可普通fuzzy观察，干净柄要求更窄
CUP_HANDLE_CLEAN_DRIFT_MAX = 5.0
CUP_HANDLE_CLEAN_TREND_MAX = 6.0
CUP_HANDLE_MA10_FULL_MAX = 1.05
CUP_HANDLE_MA5_MA10_MAX = 1.10
CUP_RANGE_LOOKBACK = 120
CUP_RANGE_MIN_BARS = 60
CUP_RANGE_MIN_SPAN = 0.15
CUP_RANGE_MAX_NET_DRIFT = 0.15
CUP_RANGE_MIN_MEDIAN_CROSSES = 2


def _cup_handle_quality(handle):
    """任务99柄质量：漂移/回归趋势、窄幅和5/10/全柄量能共同分级。

    首尾量点不能单独证明缩量；持续滑梯同时要求净跌、回归下跌、多数下跌日和低位收尾，
    避免把净向上但中间连跌的横盘柄误删。非干净不等于硬失效，普通精扫可标fuzzy。
    """
    n = len(handle)
    if n < 10:
        return {'clean': False, 'persistentDownslide': False, 'multiWindowClean': False}
    closes = [b[3] for b in handle]
    vols = [b[4] for b in handle]
    h_hi, h_lo = max(b[1] for b in handle), min(b[2] for b in handle)
    if min(closes) <= 0 or h_lo <= 0:
        return {'clean': False, 'persistentDownslide': True, 'multiWindowClean': False}
    mean_close = sum(closes) / n
    x_mean = (n - 1) / 2
    denominator = sum((i - x_mean) ** 2 for i in range(n))
    slope = sum((i - x_mean) * (c - mean_close) for i, c in enumerate(closes)) / denominator
    trend_pct = slope * (n - 1) / mean_close * 100
    drift_pct = (closes[-1] / closes[0] - 1) * 100
    down_ratio = sum(closes[i] < closes[i - 1] for i in range(1, n)) / (n - 1)
    end_position = (closes[-1] - h_lo) / (h_hi - h_lo) if h_hi > h_lo else 0.5
    persistent_downslide = bool(drift_pct <= -4.0 and trend_pct <= -4.0
                                and down_ratio >= 0.60 and end_position <= 0.45)
    ma5 = sum(vols[-5:]) / 5
    ma10 = sum(vols[-10:]) / min(10, n)
    ma_full = sum(vols) / n
    ma5_ma10 = ma5 / ma10 if ma10 > 0 else 9.0
    ma10_full = ma10 / ma_full if ma_full > 0 else 9.0
    multi_clean = ma10_full <= CUP_HANDLE_MA10_FULL_MAX and ma5_ma10 <= CUP_HANDLE_MA5_MA10_MAX
    amp = (h_hi - h_lo) / h_lo
    clean = bool(not persistent_downslide and abs(drift_pct) <= CUP_HANDLE_CLEAN_DRIFT_MAX
                 and abs(trend_pct) <= CUP_HANDLE_CLEAN_TREND_MAX
                 and amp <= CUP_HANDLE_CLEAN_AMP_MAX and multi_clean)
    return {'clean': clean, 'persistentDownslide': persistent_downslide,
            'multiWindowClean': multi_clean, 'driftPct': round(drift_pct, 2),
            'trendPct': round(trend_pct, 2), 'downDayRatio': round(down_ratio, 3),
            'endPosition': round(end_position, 3), 'amplitudePct': round(amp * 100, 2),
            'ma5ToMa10': round(ma5_ma10, 3), 'ma10ToFull': round(ma10_full, 3),
            'cleanGate': {'absDriftPctMax': CUP_HANDLE_CLEAN_DRIFT_MAX,
                          'absTrendPctMax': CUP_HANDLE_CLEAN_TREND_MAX,
                          'amplitudePctMax': CUP_HANDLE_CLEAN_AMP_MAX * 100,
                          'ma10ToFullMax': CUP_HANDLE_MA10_FULL_MAX,
                          'ma5ToMa10Max': CUP_HANDLE_MA5_MA10_MAX}}


def _cup_body_background(pre_bars, cup_hi):
    """任务99杯身背景：保留前置多头，新增区间震荡后的明显回撤修复路径。

    区间路径只替代preGain>=15%的前置背景判断；杯深、U底、双底与右侧修复仍由
    原有独立硬门检验。区间须至少60根、真实摆动、净漂移有限，且杯沿接近区间上沿。
    """
    pre_closes = [b[3] for b in pre_bars if b[3] > 0]
    pre_gain = cup_hi / min(pre_closes) - 1 if pre_closes and cup_hi > 0 else 0
    if pre_gain >= CUP_PRE_GAIN_MIN:
        return {'pass': True, 'mode': 'uptrend', 'preGainPct': round(pre_gain * 100, 2)}
    recent = pre_bars[-CUP_RANGE_LOOKBACK:]
    evidence = {'mode': 'none', 'preGainPct': round(pre_gain * 100, 2),
                'rangeBars': len(recent)}
    if len(recent) < CUP_RANGE_MIN_BARS or cup_hi <= 0:
        evidence['pass'] = False
        return evidence
    range_high = max(b[1] for b in recent)
    range_low = min(b[2] for b in recent)
    if range_low <= 0 or range_high <= range_low:
        evidence['pass'] = False
        return evidence
    mid = (range_high + range_low) / 2
    signs = [1 if b[3] >= mid else -1 for b in recent]
    crosses = sum(signs[i] != signs[i - 1] for i in range(1, len(signs)))
    span = range_high / range_low - 1
    net_drift = recent[-1][3] / recent[0][3] - 1
    rim_vs_high = cup_hi / range_high - 1
    range_ok = bool(span >= CUP_RANGE_MIN_SPAN
                    and abs(net_drift) <= CUP_RANGE_MAX_NET_DRIFT
                    and crosses >= CUP_RANGE_MIN_MEDIAN_CROSSES
                    and -0.15 <= rim_vs_high <= 0.10)
    evidence.update({'pass': range_ok, 'mode': 'range_repair' if range_ok else 'none',
                     'rangeSpanPct': round(span * 100, 2),
                     'rangeNetDriftPct': round(net_drift * 100, 2),
                     'rangeMedianCrosses': crosses,
                     'rimVsRangeHighPct': round(rim_vs_high * 100, 2),
                     'rangeGate': {'lookbackMax': CUP_RANGE_LOOKBACK,
                                   'barsMin': CUP_RANGE_MIN_BARS,
                                   'spanPctMin': CUP_RANGE_MIN_SPAN * 100,
                                   'absNetDriftPctMax': CUP_RANGE_MAX_NET_DRIFT * 100,
                                   'medianCrossesMin': CUP_RANGE_MIN_MEDIAN_CROSSES,
                                   'rimVsRangeHighPct': [-15.0, 10.0]}})
    return evidence


def _cup_structure_segments(cup, h_lo, fuzzy=False):
    """干净路径只看全局杯底；fuzzy才增加前后5日确认的局部摆动低点。"""
    global_lo = min(range(len(cup)), key=lambda i: cup[i][2])
    lows = [global_lo]
    if fuzzy:
        lows += [i for i in range(5, len(cup) - 5)
                 if i != global_lo and cup[i][2] == min(x[2] for x in cup[i - 5:i + 6])]
    out = []
    for lo_pos in lows:
        cup_lo = cup[lo_pos][2]
        rims = []
        for i in range(lo_pos):
            high = cup[i][1]
            depth = (high - cup_lo) / high * 100 if high > 0 else -1
            h_pos = (h_lo - cup_lo) / (high - cup_lo) if high > cup_lo else -1
            if fuzzy and lo_pos == global_lo:
                # 先让全局杯接受全部独立硬门检验；柄位不合格本身才允许局部回退。
                h_ok = True
            else:
                h_ok = ((0.50 - 1e-9 <= h_pos <= 0.80 + 1e-9) if not fuzzy
                        else (CUP_HANDLE_FUZZY_POS_MIN <= h_pos <= 0.80 + 1e-9))
            if CUP_DEPTH_MIN <= depth <= CUP_DEPTH_MAX and h_ok:
                rims.append((i, high))
        if not rims:
            continue
        hi_pos, cup_hi = max(rims, key=lambda x: (x[1], x[0]))
        out.append({'hiPos': hi_pos, 'cupHi': cup_hi, 'loPos': lo_pos, 'cupLo': cup_lo,
                    'segmentBasis': 'global_lowest_low' if lo_pos == global_lo else 'local_swing_low'})
    out.sort(key=lambda s: (s['segmentBasis'] != 'global_lowest_low', -s['loPos']))
    return out


CUP_HISTORY_NEAR_HIGH_EXCLUSION = '距历史高点不足8%'


def _cup_history_position_gate(bars):
    """任务110：使用识别日前全部可得日线收盘，排除距可得历史高点不足8%的杯柄。

    最新收盘不参与历史高点；只用当时bars，未来数据不会影响过去识别。距高点>-8%拒绝，
    恰好-8%及更深回撤通过。缓存达到1200根时明确披露区间可能被截断，不冒充上市全史。
    """
    if not bars or len(bars) < 2 or bars[-1][3] <= 0:
        return {'historyGatePass': False, 'historyExclusionReason': '历史数据不足'}
    previous = bars[:-1]
    high_bar = max(previous, key=lambda b: b[3])
    high = high_bar[3]
    if high <= 0:
        return {'historyGatePass': False, 'historyExclusionReason': '历史数据不足'}
    close = bars[-1][3]
    distance = (close / high - 1) * 100
    passed = distance <= -8.0 + 1e-12
    truncated = len(bars) >= 1200
    return {
        'historyGatePass': passed,
        'historyExclusionReason': None if passed else CUP_HISTORY_NEAR_HIGH_EXCLUSION,
        'historicalHighClose': round(high, 4),
        'historicalHighDate': high_bar[0],
        'distanceToHistoricalHighPct': round(distance, 4),
        'historyStart': previous[0][0],
        'historyEnd': previous[-1][0],
        'historyBars': len(previous),
        'historyMayBeTruncated': truncated,
        'historyScope': (f'识别日前全部可得日线收盘（{previous[0][0]}~{previous[-1][0]}，'
                         f'{len(previous)}根）' + ('；达到1200根缓存上限，非上市全史' if truncated else '')),
    }


def _apply_cup_history_eligibility(cup, bars):
    """保留formed几何证据；生产资格与展示统一由本门决定，不改成fuzzy瑕疵。"""
    if not cup:
        return cup
    gate = _cup_history_position_gate(bars)
    cup.update(gate)
    cup['eligible'] = bool(gate['historyGatePass'])
    cup['displayEligible'] = bool(gate['historyGatePass'])
    return cup


def _cup_handle_strict(bars, market_weak=False, dist_high250=None, hist_pct=None,
                       allow_weekly_defect=False, allow_structure_defect=None):
    """杯柄·CANSLIM v6（任务99：趋势/区间修复双背景，柄质量干净与fuzzy分级）。
    周线有效破位、杯深12~33%、U底、双底、92%收复、右侧≤5%、总天数、柄均量
    与尾量始终是独立硬门。持续下滑柄直接拒绝；温和漂移/宽幅/多窗口量能瑕疵仅
    普通精扫可展示为fuzzy。早期信号默认allow_structure_defect=False，只接受干净柄。
    """
    if allow_structure_defect is None:
        allow_structure_defect = allow_weekly_defect
    if len(bars) < 175:
        return None
    closes = [b[3] for b in bars]
    close = closes[-1]
    if close <= 0:
        return None
    if dist_high250 is None or hist_pct is None:
        win = closes[-250:]
        if dist_high250 is None:
            dist_high250 = (close / max(win) - 1) * 100
        if hist_pct is None:
            hist_pct = _pct_rank100(win, close)
    if hist_pct is None or not (25 <= hist_pct <= CUP_PCT_MAX):
        return None
    weekly_trend = _cup_weekly_trend(bars)
    # 任务97：MA150<MA200及未知状态直接拒绝；相等仍走原“周MA未多头”fuzzy。
    if not _weekly_ma150_200_display_gate(weekly_trend)['pass']:
        return None
    enough_weeks = weekly_trend.get('weeks', 0) >= 200 and 'bollPass' in weekly_trend
    if weekly_trend.get('bollEffectiveBreakdown'):
        return None
    boll_defect = enough_weeks and not weekly_trend.get('bollA')
    ma_defect = enough_weeks and weekly_trend.get('maBull150_200') is False
    weekly_defect = boll_defect or ma_defect
    if not weekly_trend.get('pass') and not (allow_weekly_defect and weekly_defect):
        return None
    weekly_defects = ([('周BOLL深度回踩+周MA未多头' if boll_defect and ma_defect else
                        '周BOLL深度回踩（包容）' if boll_defect else '周MA未多头')]
                      if weekly_defect else [])
    vol50 = sum(b[4] for b in bars[-50:]) / min(50, len(bars))
    for fuzzy in ([False, True] if allow_structure_defect else [False]):
        best = None
        best_rank = None
        for n in range(20, 9, -1):
            handle = bars[-n:]
            h_hi, h_lo = max(b[1] for b in handle), min(b[2] for b in handle)
            if h_lo <= 0 or (h_hi - h_lo) / h_lo > CUP_HANDLE_AMP_MAX:
                continue
            handle_quality = _cup_handle_quality(handle)
            if handle_quality['persistentDownslide'] or (not fuzzy and not handle_quality['clean']):
                continue
            handle_defects = []
            if not handle_quality['clean']:
                handle_defects.append(
                    f"柄质量近似（漂移{handle_quality['driftPct']:.1f}%·振幅{handle_quality['amplitudePct']:.1f}%·"
                    f"5/10日量{handle_quality['ma5ToMa10']:.2f}x·10/全柄量{handle_quality['ma10ToFull']:.2f}x）")
            amp = (h_hi - h_lo) / h_lo
            cup = bars[-(n + 120):-n]
            if len(cup) < 40:
                continue
            global_hard_conflict = False
            for segment in _cup_structure_segments(cup, h_lo, fuzzy):
                is_global = segment['segmentBasis'] == 'global_lowest_low'
                if not is_global and global_hard_conflict:
                    continue
                lo_pos, cup_lo = segment['loPos'], segment['cupLo']
                hi_pos, cup_hi = segment['hiPos'], segment['cupHi']
                rim_i = max(0, len(bars) - (n + 120)) + hi_pos
                pre_bars = bars[max(0, rim_i - 250):rim_i]
                pre = [b[3] for b in pre_bars]
                pre_gain = cup_hi / min(pre) - 1 if pre else 0
                background = _cup_body_background(pre_bars, cup_hi)
                body = cup[hi_pos:]
                shape = _cup_shape_gate(body, cup_lo)
                half = len(body) // 2
                double_ok = not half or min(b[2] for b in body[half:]) >= min(b[2] for b in body[:half]) * .96
                right = _cup_right_side_gate(cup_hi, h_hi, cup[lo_pos + 1:])
                total_days = len(body) + n
                cv = sum(b[4] for b in body) / len(body)
                hv = sum(b[4] for b in handle) / n
                _, tail = _vol_shrink_ok([b[4] for b in handle])
                hard_ok = (background['pass'] and shape['pass'] and double_ok
                           and h_lo >= cup_lo * .98 and right['pass']
                           and total_days >= CUP_MIN_TOTAL_DAYS and cv > 0 and hv < cv
                           and tail <= PATTERN_TAIL_VOL_MAX)
                if not hard_ok:
                    global_hard_conflict = global_hard_conflict or is_global
                    continue
                h_pos = (h_lo - cup_lo) / (cup_hi - cup_lo)
                structure_defects = []
                if not (0.50 - 1e-9 <= h_pos <= 0.80 + 1e-9):
                    if not (fuzzy and CUP_HANDLE_FUZZY_POS_MIN <= h_pos < 0.50):
                        continue
                    structure_defects.append(f'柄底位置{h_pos * 100:.1f}%（低于50%·近似）')
                if not is_global:
                    if not fuzzy:
                        continue
                    if not structure_defects:
                        structure_defects.append('局部杯沿/杯底分段（近似）')
                if len(structure_defects) > 1:
                    continue
                dist = (h_hi / close - 1) * 100
                defects = weekly_defects + structure_defects + handle_defects
                if fuzzy and dist > CUP_SHOW_DIST:
                    defects = defects + [f'距枢轴{dist:.1f}%（模糊观察·非干净高亮）']
                depth = (cup_hi - cup_lo) / cup_hi * 100
                candidate = {'type': '杯柄型', 'days': n, 'totalDays': total_days,
                             'cupDepth': round(depth, 1), 'depthOk': True, 'depthMax': CUP_DEPTH_MAX,
                             'amplitude': round(amp * 100, 1), 'tailRatio': round(tail, 2),
                             'volRatio': round(hv / cv, 2), 'pivot': round(h_hi, 2),
                             'distPct': round(dist, 1), 'invalidation': round(h_lo, 2),
                             'volConfirm': round(vol50 * BREAKOUT_VOL_X, 1),
                             'preGain': round(pre_gain * 100, 1), 'weeklyUp': not weekly_defects,
                             'backgroundMode': background['mode'], 'cupBackground': background,
                             'handleQuality': handle_quality, 'handleFuzzy': bool(handle_defects),
                             'weeklyTrend': weekly_trend, 'defects': defects, 'qualified': not defects,
                             'structureFuzzy': fuzzy,
                             'rimDate': bars[rim_i][0], 'rimHigh': round(cup_hi, 2),
                             'handleStart': handle[0][0], 'handleEnd': handle[-1][0],
                             'bottomDate': cup[lo_pos][0], 'cupLow': round(cup_lo, 2),
                             'segmentBasis': segment['segmentBasis'],
                             'bottomZoneDays': shape['bottomZoneDays'],
                             'bottomZonePct': shape['bottomZonePct'],
                             'bottomZoneLimit': shape['bottomZoneLimit'],
                             'handlePosition': round(h_pos, 3), 'pivotRecovery': right['pivotRecovery'],
                             'rightSideHigh': right['rightSideHigh'],
                             'rightSideOvershootPct': right['rightSideOvershootPct'],
                             'structureGate': {**right['structureGate'], **shape['structureGate']},
                             'brkNeedVol': round(hv * CUP_BRK_VOL_X, 1), 'formed': True}
                candidate = _apply_cup_history_eligibility(candidate, bars)
                dist_limit = 12.0 if fuzzy else CUP_SHOW_DIST
                if not fuzzy and VCP_SHOW_DIST_LO <= dist <= dist_limit:
                    return candidate
                # 同柄位时优先右侧收复更充分者，再全局杯与较长柄；不机械取最长。
                rank = (0 if VCP_SHOW_DIST_LO <= dist <= dist_limit else 1,
                        0 if dist <= CUP_SHOW_DIST else 1,
                        -h_pos if h_pos < 0.50 else 0,
                        -right['rightSideOvershootPct'] if h_pos < 0.50 else 0,
                        0 if is_global else 1, -n)
                if best is None or (fuzzy and rank < best_rank):
                    best, best_rank = candidate, rank
        if best is not None:
            return best
    return None


BREAKOUT_NEAR_HIGH_DIST = -8.0       # 突破后当前位置距250日高点不足8%时进入位置风险判定
BREAKOUT_NEAR_HIGH_HIST = 60.0       # 同时一年价格分位>60才标瑕疵，避免误伤低位修复


def _apply_post_breakout_position_defect(main_lv, hist_pct, dist_high250):
    """突破锚点通过后，独立检查当前位置；原锚点结构不失效，只追加当前位置瑕疵。"""
    if not main_lv or not main_lv.get('breakout'):
        return main_lv
    if (dist_high250 is not None and dist_high250 > BREAKOUT_NEAR_HIGH_DIST
            and hist_pct is not None and hist_pct > BREAKOUT_NEAR_HIGH_HIST):
        label = f'临近前高（距250日高点{abs(dist_high250):.1f}%·一年分位{hist_pct:.1f}%）'
        defects = list(main_lv.get('defects') or [])
        if label not in defects:
            defects.append(label)
        main_lv['defects'] = defects
        main_lv['qualified'] = False
        main_lv['positionRisk'] = {
            'type': 'post_breakout_near_high', 'distHigh250': round(dist_high250, 1),
            'histPct': round(hist_pct, 1), 'structureIntact': True,
            'note': '突破后新增的位置风险，不是原杯柄结构失效'}
    return main_lv


CUP_EARLY_SIGNAL_LOOKBACK = 60
CUP_EARLY_SIGNAL_VOL_X = 1.4
CUP_EARLY_CLOSE_MIN = 0.99
CUP_SIGNAL_MAX_AGE = 5       # 首次有效信号后仅5个交易日内可入围；旧信号证据仍保留


def _cup_signal_kind(bar, pivot, handle_vol):
    """用户习惯两类信号；强确认优先，早期信号绝不冒充收盘强确认。"""
    if not bar or not pivot or not handle_vol or handle_vol <= 0:
        return None
    strong = bar[3] >= pivot and bar[4] >= handle_vol * CUP_BRK_VOL_X
    if strong:
        return 'strong'
    early = (bar[1] >= pivot and bar[3] >= pivot * CUP_EARLY_CLOSE_MIN
             and bar[4] >= handle_vol * CUP_EARLY_SIGNAL_VOL_X)
    return 'early' if early else None


def _cup_signal_displayable(signal):
    """失效位、离枢轴距离与首次信号年龄是展示硬门，不改写首次信号历史。"""
    age = signal.get('breakoutAge') if signal else None
    return bool(signal and signal.get('currentValid')
                and signal.get('currentDist') is not None
                and signal['currentDist'] <= CUP_RECENT_BRK_MAX_PCT
                and type(age) is int and 0 <= age <= CUP_SIGNAL_MAX_AGE)


def _cup_body_evidence(bars, anchor_end, handle_days, rim_date):
    """用最近低位前最后一个主导高点划分用户习惯杯身，保留双底证据。"""
    handle_start = anchor_end - handle_days + 1
    body_end = handle_start - 1
    body_lo_start = max(0, handle_start - 120)
    cup_window = bars[body_lo_start:handle_start]
    if not cup_window or body_end < body_lo_start:
        return {}
    low_rel = min(range(len(cup_window)), key=lambda i: cup_window[i][2])
    low_i = body_lo_start + low_rel
    rim_default = next((i for i in range(body_lo_start, low_i)
                        if bars[i][0] == rim_date), body_lo_start)
    # 最后一个“其后直到杯身结束都未再创新高”的主导高点=本轮杯身起点；
    # 必须看完整回升段，不能把杯底前一两根普通较低高点误当杯沿。
    body_start = rim_default
    for i in range(rim_default, low_i):
        if bars[i][1] >= max(x[1] for x in bars[i:body_end + 1]):
            body_start = i
    body = bars[body_start:body_end + 1]
    if not body:
        return {}
    cup_hi = max(x[1] for x in body)
    cup_lo = min(x[2] for x in body)
    half = len(body) // 2
    first = body[:half] if half else body
    second = body[half:] if half else body
    b1 = min(first, key=lambda x: x[2])
    b2 = min(second, key=lambda x: x[2])
    return {
        'cupStart': bars[body_start][0], 'cupEnd': bars[body_end][0],
        'cupHigh': round(cup_hi, 2), 'cupLow': round(cup_lo, 2),
        'cupDepth': round((cup_hi - cup_lo) / cup_hi * 100, 1) if cup_hi > 0 else None,
        'totalDays': len(body) + handle_days,
        'rimDate': bars[body_start][0], 'rimHigh': round(cup_hi, 2),
        'doubleBottom': {
            'firstDate': b1[0], 'firstPrice': round(b1[2], 2),
            'secondDate': b2[0], 'secondPrice': round(b2[2], 2),
            'secondVsFirstPct': round((b2[2] / b1[2] - 1) * 100, 1) if b1[2] > 0 else None}}


def _cup_early_breakout(bars, lookback=CUP_EARLY_SIGNAL_LOOKBACK,
                        tick_size=0.01, price_digits=2):
    """用户习惯·早期杯柄信号：60日回看，先量价预筛，再记忆化运行完整杯柄。

    早期=最高≥柄枢轴、收盘≥枢轴×0.99、量≥柄均量×1.4；强确认仍为收盘≥枢轴且量≥1.5。
    每个已完成10~20日柄只取其后首个信号；跨锚点先取最早信号，再取最近锚点/较长柄。
    tick_size/price_digits必须由调用方按市场提供；本生产链A股为0.01元/2位，港股不得盲用。
    """
    if len(bars) < 176 or tick_size <= 0:
        return None
    n_bars = len(bars)
    first_possible = max(175, n_bars - max(60, lookback))
    current_close = bars[-1][3]
    if current_close <= 0:
        return None
    anchor_cache = {}
    candidates = []
    for signal_i in range(first_possible, n_bars):
        bar = bars[signal_i]
        # 通常就是信号前一日；最多回看前3日，防止滚动柄边界漏掉已完成结构。
        for anchor_i in range(signal_i - 1, max(-1, signal_i - 4), -1):
            if anchor_i + 1 < 175:
                continue
            anchor = bars[:anchor_i + 1]
            potential = False
            for days in range(10, 21):
                handle = anchor[-days:]
                if len(handle) < days:
                    continue
                pivot = max(x[1] for x in handle)
                handle_vol = sum(x[4] for x in handle) / days
                if _cup_signal_kind(bar, pivot, handle_vol):
                    potential = True
                    break
            if not potential:
                continue
            if anchor_i not in anchor_cache:
                closes = [x[3] for x in anchor]
                win = closes[-250:]
                hist_pct = _pct_rank100(win, closes[-1])
                dist_high = (closes[-1] / max(win) - 1) * 100
                ch = _cup_handle_strict(anchor, True, dist_high250=dist_high, hist_pct=hist_pct)
                if (not ch or not ch.get('formed') or not ch.get('displayEligible')
                        or not (VCP_SHOW_DIST_LO <= ch['distPct'] <= CUP_SHOW_DIST)
                        or (dist_high > -7 and hist_pct is not None and hist_pct > 60)):
                    ch = None
                anchor_cache[anchor_i] = ch
            ch = anchor_cache[anchor_i]
            if not ch:
                continue
            pivot = ch['pivot']
            handle_vol = ch['brkNeedVol'] / CUP_BRK_VOL_X
            handle_start = anchor_i - ch['days'] + 1
            handle = bars[handle_start:anchor_i + 1]
            handle_low = min(x[2] for x in handle)
            initial_stop = round(handle_low - tick_size, price_digits)
            # 从柄完成后的第一天开始找，后面的放量日不能冒充“首次”。
            # 任务101：首个有效信号之前若收盘已跌破初始失效位，此锚点永久失效；
            # 跳出本锚点并继续检查其他锚点，不允许价格收回后复活旧柄。
            for j in range(anchor_i + 1, n_bars):
                if j > anchor_i + 1 and bars[j - 1][3] < initial_stop:
                    break
                signal_type = _cup_signal_kind(bars[j], pivot, handle_vol)
                if not signal_type:
                    continue
                if j < first_possible:
                    break           # 首次信号已在回看窗外，后续信号不是新的首次信号
                signal_bar = bars[j]
                current_dist = (current_close / pivot - 1) * 100
                history = bars[:j + 1]
                vol50 = sum(x[4] for x in history[-50:]) / min(50, len(history))
                body_ev = _cup_body_evidence(bars, anchor_i, ch['days'], ch.get('rimDate'))
                # 当前识别日也须重新过门：突破创可得历史新高时直接取消，不保留早期/fuzzy入口。
                if not _cup_history_position_gate(bars)['historyGatePass']:
                    break
                candidate = _apply_cup_history_eligibility({
                    **ch, **body_ev,
                    'anchorDate': anchor[-1][0], 'anchorDistPct': ch['distPct'],
                    'handleStart': bars[handle_start][0], 'handleEnd': anchor[-1][0],
                    'handleHigh': round(max(x[1] for x in handle), price_digits),
                    'handleLow': round(handle_low, price_digits),
                    'handleVol': round(handle_vol, 2),
                    'pivot': pivot, 'initialStop': initial_stop, 'invalidation': initial_stop,
                    'signalDate': signal_bar[0], 'signalType': signal_type,
                    'signalLabel': '盘中突破·贴近枢轴' if signal_type == 'early' else '收盘强确认',
                    'signalClose': round(signal_bar[3], price_digits),
                    'signalHigh': round(signal_bar[1], price_digits),
                    'signalVolX': round(signal_bar[4] / handle_vol, 2),
                    'firstSignal': True,
                    'breakout': True, 'breakoutDate': signal_bar[0],
                    'breakoutAge': n_bars - 1 - j,
                    'breakoutVolX': round(signal_bar[4] / handle_vol, 2),
                    'breakoutVol50X': round(signal_bar[4] / vol50, 2),
                    'currentDist': round(current_dist, 1),
                    'currentValid': current_close >= initial_stop,
                    'distPct': round((pivot / current_close - 1) * 100, 1)}, bars)
                candidates.append((j, -anchor_i, -ch['days'], candidate))
                break
    if not candidates:
        return None
    candidates.sort(key=lambda x: x[:3])
    return candidates[0][3]


def _cup_recent_breakout(bars):
    """兼容旧调用名；生产新链请直接使用_cup_early_breakout。"""
    return _cup_early_breakout(bars)


def _index_cup_handle(bars):
    """指数放宽版 CANSLIM 杯柄；不改个股 _cup_handle_strict 精扫口径。

    bars 为 (date, high, low, close, vol)；指数只有收盘时由调用方以收盘近似 OHLC。
    前置上升≥20%、杯深12~35%、柄10~20日且振幅≤12%、柄位于杯体上半部、
    柄均量<杯身均量、现价在30周线上且30周线较4周前上行；杯身回看120日。
    """
    if len(bars) < 175:
        return None
    closes = [b[3] for b in bars]
    close = closes[-1]
    if close <= 0:
        return None
    wkey = pd.to_datetime(pd.Series([b[0] for b in bars]), format='%Y%m%d').dt.strftime('%G%V')
    wk_closes = []
    for k, value in zip(wkey, closes):
        if wk_closes and k == wk_closes[-1][0]:
            wk_closes[-1] = (k, value)
        else:
            wk_closes.append((k, value))
    wk = [value for _, value in wk_closes]
    if len(wk) < 35:
        return None
    ma30w = sum(wk[-30:]) / 30
    ma30w_4 = sum(wk[-34:-4]) / 30
    if not (close > ma30w and ma30w > ma30w_4):
        return None
    for n in range(20, 9, -1):
        handle = bars[-n:]
        h_hi = max(b[1] for b in handle)
        h_lo = min(b[2] for b in handle)
        if h_lo <= 0:
            continue
        amp = (h_hi - h_lo) / h_lo
        if amp > 0.12:
            continue
        cup = bars[-(n + 120):-n]
        if len(cup) < 40:
            continue
        lo_pos = min(range(len(cup)), key=lambda i: cup[i][2])
        cup_lo = cup[lo_pos][2]
        if cup_lo <= 0:
            continue
        hi_pos, cup_hi = None, 0
        for i in range(lo_pos):
            high = cup[i][1]
            if high <= cup_hi:
                continue
            depth_candidate = (high - cup_lo) / high * 100
            if 12 <= depth_candidate <= 35:
                hi_pos, cup_hi = i, high
        if hi_pos is None:
            continue
        cup_start = max(0, len(bars) - (n + 120))
        rim_i = cup_start + hi_pos
        pre_closes = closes[max(0, rim_i - 250):rim_i]
        pre_low = min(pre_closes) if pre_closes else 0
        pre_gain = (cup_hi / pre_low - 1) if pre_low > 0 else 0
        if pre_gain < 0.20:
            continue
        body = cup[hi_pos:]
        depth = (cup_hi - cup_lo) / cup_hi * 100
        if h_lo < cup_lo * 0.98:
            continue
        h_pos = (h_lo - cup_lo) / (cup_hi - cup_lo)
        if not (0.50 <= h_pos <= 1.00):
            continue
        total_days = len(body) + n
        if total_days < 40:
            continue
        cup_vol = sum(b[4] for b in body) / len(body)
        h_vol = sum(b[4] for b in handle) / n
        if cup_vol <= 0 or h_vol <= 0 or h_vol >= cup_vol:
            continue
        vol_confirm = h_vol * 1.5
        breakout = bool(close >= h_hi and bars[-1][4] >= vol_confirm)
        dist = (h_hi / close - 1) * 100
        return _apply_cup_history_eligibility({
                'type': '指数放宽杯柄', 'days': n, 'totalDays': total_days,
                'cupDepth': round(depth, 1), 'amplitude': round(amp * 100, 1),
                'volRatio': round(h_vol / cup_vol, 2),
                'pivot': round(h_hi, 2), 'distPct': round(dist, 1),
                'invalidation': round(h_lo, 2), 'preGain': round(pre_gain * 100, 1),
                'weeklyUp': True, 'volConfirm': round(vol_confirm, 1),
                'breakout': breakout, 'breakoutVolX': round(bars[-1][4] / h_vol, 2),
                'priceBasis': '收盘近似OHLC', 'formed': True}, bars)
    return None


def _cup_breakout_check(post_bars, pivot, h_vol):
    """杯柄突破确认信号（2026-10-01 晚 09987 百胜中国校准，用户口径
    「量能在杯柄末端以后快速放大、价格走高」）：柄末端之后，首个
    收盘 ≥ 枢轴 且 成交量 ≥ 柄均量×1.5 的交易日即确认。
    09987：柄末 2024-09-19，09-24 收 284.1 破枢轴 266.5、量 3.05 倍柄均 → 确认，
    随后两周 +33%。返回 {'date','close','volX'} 或 None。
    post_bars: (date, high, low, close, vol) 升序。"""
    if h_vol <= 0:
        return None
    for b in post_bars:
        if b[3] >= pivot and b[4] >= h_vol * CUP_BRK_VOL_X:
            return {'date': b[0], 'close': b[3], 'volX': round(b[4] / h_vol, 2)}
    return None


def _long_platform(bars, circ_mv=None, hist_pct=None, dist_high250=None):
    """平台整理：96b分位25~85；中高位不再一律拒绝，须真实三段收缩且末量未增。"""
    if len(bars) < LP_MIN_DAYS + 10:
        return None
    closes = [b[3] for b in bars]
    close = closes[-1]
    if close <= 0 or (circ_mv is not None and circ_mv < LP_MIN_MV):
        return None
    if hist_pct is None:
        hist_pct = _pct_rank100(closes[-250:], close)
    if dist_high250 is None:
        dist_high250 = (close / max(closes[-250:]) - 1) * 100
    if hist_pct is None or not 25 <= hist_pct <= 85:
        return None
    if hist_pct > 80 and dist_high250 < -15:
        return None
    vol50 = sum(b[4] for b in bars[-50:]) / min(50, len(bars))
    for n in range(min(LP_MAX_DAYS, len(bars)), LP_MIN_DAYS - 1, -1):
        seg = bars[-n:]
        hi, lo = max(b[1] for b in seg), min(b[2] for b in seg)
        if lo <= 0 or (hi - lo) / lo > LP_MAX_AMP:
            continue
        drift = close / seg[0][3] - 1
        if abs(drift) > LP_MAX_DRIFT:
            continue
        t = max(1, n // 3)
        parts = [seg[:t], seg[t:2 * t], seg[2 * t:]]
        v_first = sum(b[4] for b in parts[0]) / len(parts[0])
        v_last = sum(b[4] for b in parts[-1]) / len(parts[-1])
        if v_first > 0 and v_last > v_first * LP_VOL_EXP_MAX:
            continue
        amps = [(max(b[1] for b in p) - min(b[2] for b in p)) / min(b[2] for b in p)
                for p in parts]
        strong_base = _platform_contraction_ok(amps) and v_last <= v_first
        if hist_pct > 65 and -20 < dist_high250 < -8 and not strong_base:
            continue
        if hist_pct > 80 and not strong_base:
            continue
        dist = (hi / close - 1) * 100
        if dist > VCP_SHOW_DIST_PLAT:
            continue
        return {'type': '平台整理', 'days': n,
                'amplitude': round((hi - lo) / lo * 100, 1),
                'drift': round(drift * 100, 1),
                'volRatio': round(v_last / v_first, 2) if v_first > 0 else None,
                'segAmps': [round(x * 100, 1) for x in amps],
                'pivot': round(hi, 2), 'distPct': round(dist, 1),
                'invalidation': round(lo, 2),
                'volConfirm': round(vol50 * BREAKOUT_VOL_X, 1), 'formed': True}
    return None


# ══════════ 旗形整理简版检测（2026-10-01 用户指令：形态精扫多形态并列） ══════════
FLAG_MIN_DAYS, FLAG_MAX_DAYS = 5, 15     # 旗面 5~15 个交易日
FLAG_POLE_MIN = 0.15                     # 旗杆：旗面前约 12 个交易日收盘区间涨幅 ≥15%
FLAG_MAX_AMP = 0.09                      # 旗面振幅 ≤9%（窄幅下飘/横盘）
FLAG_BAND_LO, FLAG_BAND_HI = 0.85, 1.03  # 现价相对旗杆顶部的下飘/上飘容忍带


def _flag_pattern(bars):
    """旗形整理（简版，2026-10-01 用户口径）：旗杆急涨 ≥15%（旗面前约 12 个交易日收盘区间涨幅），
    随后 5~15 日窄幅下飘/横盘旗面（振幅 ≤9%、现价在旗杆顶部 0.85~1.03 带内）、
    旗面均量 < 旗杆均量（缩量）。枢轴=旗面高点；失效位=旗面低点；放量确认线=50日均量×1.4。
    取满足条件的最长旗面。bars: (date, high, low, close, vol) 升序。"""
    if len(bars) < FLAG_MAX_DAYS + 14:
        return None
    close = bars[-1][3]
    if close <= 0:
        return None
    for n in range(FLAG_MAX_DAYS, FLAG_MIN_DAYS - 1, -1):
        flag = bars[-n:]
        hi = max(b[1] for b in flag)
        lo = min(b[2] for b in flag)
        if lo <= 0:
            continue
        amp = (hi - lo) / lo
        if amp > FLAG_MAX_AMP:
            continue
        pole = bars[-(n + 12):-n]
        if len(pole) < 8:
            continue
        pole_ret = flag[0][3] / pole[0][3] - 1
        if pole_ret < FLAG_POLE_MIN:
            continue
        pole_top = max(b[1] for b in pole)
        if not (pole_top * FLAG_BAND_LO <= close <= pole_top * FLAG_BAND_HI):
            continue
        flag_vol = sum(b[4] for b in flag) / n
        pole_vol = sum(b[4] for b in pole) / len(pole)
        if not (pole_vol > 0 and flag_vol < pole_vol):
            continue
        # 旗面大比例缩量③：递减对≥60% 或末段/均量≤0.85；任务96共享末段≤1.35上限
        vol_ok, flag_tail = _vol_shrink_ok([b[4] for b in flag])
        if not vol_ok:
            continue
        dist = (hi / close - 1) * 100
        vol50 = sum(b[4] for b in bars[-50:]) / min(50, len(bars))
        return {'type': '旗形整理', 'days': n, 'amplitude': round(amp * 100, 1),
                'polePct': round(pole_ret * 100, 1),
                'volRatio': round(flag_vol / pole_vol, 2),
                'tailRatio': round(flag_tail, 2),
                'pivot': round(hi, 2), 'distPct': round(dist, 1),
                'invalidation': round(lo, 2),
                'volConfirm': round(vol50 * BREAKOUT_VOL_X, 1),
                'formed': True}
    return None


def _resample_weekly(rows):
    """日线 rows [date, close, high, low, vol] → 周线 bars [(week, high, low, close, vol)]。"""
    weeks = {}
    order = []
    for r in rows:
        d = datetime.strptime(r[0], '%Y%m%d')
        key = f'{d.isocalendar()[0]}W{d.isocalendar()[1]:02d}'
        if key not in weeks:
            weeks[key] = [key, r[2], r[3], r[1], r[4]]  # high, low, close(首), vol
            order.append(key)
        w = weeks[key]
        w[1] = max(w[1], r[2])
        w[2] = min(w[2], r[3])
        w[3] = r[1]          # close 取周内最后一日
        w[4] += r[4]
    return [weeks[k] for k in order]


def _repair_vcp_recent_gaps(pro, trade_date, targets, stock_daily, recent_days=20, exclude=None):
    """只修复近期真实交易日内部缺口；先一次日历比对，再仅请求缺日股票。

    不对全池无差别回补；失败保留旧行并记录pending。返回完整调用与修复审计，
    调用方写入vcp_cache，不能把其它数据源的校准文件冒充生产Tushare修复。
    """
    exclude = set(exclude or [])
    codes = [c for c in (targets.keys() if isinstance(targets, dict) else targets)
             if c not in exclude and stock_daily.get(c)]
    report = {'asOf': trade_date, 'recentDays': recent_days, 'calendarCalls': 0,
              'dailyCalls': 0, 'compared': len(codes), 'gapTargets': 0,
              'repaired': {}, 'repairedDateCount': 0, 'pending': [], 'status': 'ok'}
    if pro is None or not codes:
        report['status'] = 'skipped'
        return report
    try:
        start = (datetime.strptime(trade_date, '%Y%m%d') - timedelta(days=45)).strftime('%Y%m%d')
        report['calendarCalls'] = 1
        calendar = pro.trade_cal(exchange='SSE', start_date=start, end_date=trade_date,
                                 is_open='1', fields='cal_date,is_open')
        if calendar is None or not len(calendar):
            raise RuntimeError('trade_cal近期开市日为空')
        dates = sorted({str(r['cal_date']) for _, r in calendar.iterrows()
                        if ('is_open' not in r or pd.isna(r['is_open']) or int(r['is_open']) == 1)
                        and str(r['cal_date']) <= trade_date})[-recent_days:]
        if not dates:
            raise RuntimeError('trade_cal近期开市日为空')
        report['openDates'] = dates
    except Exception as exc:
        report.update({'status': 'error', 'error': str(exc)[:240]})
        return report

    for code in codes:
        old = stock_daily.get(code) or []
        have = {str(r[0]) for r in old}
        first = min(have) if have else trade_date
        expected = [d for d in dates if first <= d <= trade_date]
        missing = [d for d in expected if d not in have]
        if not missing:
            continue
        report['gapTargets'] += 1
        try:
            time.sleep(API_DELAY)
            report['dailyCalls'] += 1
            frame = pro.daily(ts_code=code, start_date=dates[0], end_date=trade_date)
            if frame is None or not len(frame):
                raise RuntimeError('daily近期回补为空')
            rows = [[str(r['trade_date']), float(r['close']), float(r['high']),
                     float(r['low']), float(r['vol'])] for _, r in frame.iterrows()
                    if dates[0] <= str(r['trade_date']) <= trade_date]
            stock_daily[code] = _vcp_append_rows(old, rows, max_len=1200)
            repaired = [d for d in missing if d in {r[0] for r in stock_daily[code]}]
            if repaired:
                report['repaired'][code] = repaired
                report['repairedDateCount'] += len(repaired)
            remaining = [d for d in missing if d not in repaired]
            if remaining:
                report['pending'].append({'code': code, 'missingDates': remaining,
                                          'reason': 'Tushare近期回补后仍缺日'})
        except Exception as exc:
            report['pending'].append({'code': code, 'missingDates': missing,
                                      'reason': str(exc)[:240]})
    if report['pending']:
        report['status'] = 'partial'
    return report


def fetch_vcp_stocks(pro, trade_date, data, today_map):
    """个股级形态精扫（原个股 VCP 精扫，2026-10-01 改名多形态并列：VCP收缩/杯柄/平台整理/旗形整理）：上证50∪中证500∪沪深300∪科创50∪创业板50∪中证1000 成分池 ∩（持仓观察股 ∪ 积聚板块龙头 ∪ vcpWatch信号板块龙头）。

    个股日线历史复用 vcp_cache.stock_daily（最多1200交易日，覆盖杯柄MA200周）；
    缺失、过期或不足1050行的票一次性回补2200日历日后并入缓存，之后每日增量。
    首次nightly目标池长历史回补调用量会增加；行业指数仍沿用原420日历日规则。
    成分池 index_weight 仅周五刷新（4 次调用）+ daily_basic 市值快照（1 次）。失败保留旧 vcpStocks。
    """
    try:
        import vcp_preview as vcp
        c = vcp.load_cache()
        stock_daily = c.get('stock_daily') or {}
        info = c.get('stock_info') or {}
        mc = ensure_index_members(pro, trade_date)
        pool_raw = set()
        for v in (mc.get('members') or {}).values():
            pool_raw.update(v)
        if not pool_raw:
            raise ValueError('index members pool empty')
        # 个股形态精扫：全池总市值 ≥180 亿（daily_basic total_mv，万元；快照随周五成分刷新更新）
        mv = mc.get('mv') or {}
        if mv:
            pool = {c2 for c2 in pool_raw if mv.get(c2, 0) >= VCP_FORM_MIN_MV}
            print(f'  vcpStocks pool: {len(pool_raw)} raw → {len(pool)} after ≥180亿 mv filter '
                  f'(mv snapshot {mc.get("mvDate")})')
        else:
            pool = pool_raw
            print(f'  vcpStocks pool: {len(pool)} (no mv snapshot, filter skipped)')

        # ── 精扫对象 ──
        targets = {}   # code → {'sector': ..., 'star': bool}
        for code, s in STOCKS.items():           # 用户 14 只持仓/观察股（星标，点名纳入，不受池限制）
            targets[code] = {'sector': s['industry'], 'star': True, 'inPool': code in pool}
        bw = data.get('bottomWatch') or {}
        for it in bw.get('items', []):
            sector = it['sector']
            cand = [s for s in (today_map.get(sector) or []) if s['code'] in pool]
            for s in cand[:VCP_SECTOR_LEADERS]:
                targets.setdefault(s['code'], {'sector': sector, 'star': False, 'inPool': True})
        vw = data.get('vcpWatch') or {}
        for r in vw.get('items', []):
            if r.get('signal') == '⚪':
                continue
            for l in r.get('leaders', []):
                if l['code'] in pool:
                    targets.setdefault(l['code'], {'sector': r['name'], 'star': False, 'inPool': True})
        # ── 指数成分全覆盖（2026-10-01 晚 用户指令：精扫池=沪深300+中证500+上证50(中证50)+
        #    创业板50+科创50+中证1000 全部成分 ∩≥180亿（2026-12-15 由250亿放宽），修复"池内形态达标的非观察股扫不到"
        #    ——伊利股份类；观察股★不受池限照旧。失败降级回龙头口径并标注，绝不断流）──
        scan_scope = '指数成分全覆盖'
        try:
            # 行业映射：stock_basic 全市场 1 次调用，vcp_cache.stock_industry 周级缓存
            ind_map = c.get('stock_industry') or {}
            ind_cut = (datetime.strptime(trade_date, '%Y%m%d') - timedelta(days=7)).strftime('%Y%m%d')
            if not ind_map or c.get('stock_industry_date', '') < ind_cut:
                df_b = pro.stock_basic(exchange='', list_status='L', fields='ts_code,industry')
                ind_map = dict(zip(df_b['ts_code'], df_b['industry']))
                c['stock_industry'] = ind_map
                c['stock_industry_date'] = trade_date
                vcp.save_cache(c)
            for code in pool:
                if code not in targets:
                    targets[code] = {'sector': ind_map.get(code) or '—', 'star': False, 'inPool': True}
        except Exception as e:
            scan_scope = '龙头口径（全覆盖失败降级）'
            print(f'  Warning: vcpStocks full-pool expand failed, degrade to leaders: {str(e)[:60]}')
        print(f'  vcpStocks targets: {len(targets)} (pool {len(pool)}, {scan_scope})')

        # ── 历史补缺（一次性，并入 vcp 缓存随日更维护）──
        eff = None
        for rows in stock_daily.values():
            if rows:
                eff = rows[-1][0]
                break
        eff = eff or trade_date
        stale_cut = (datetime.strptime(eff, '%Y%m%d') - timedelta(days=7)).strftime('%Y%m%d')
        need = [code for code in targets
                if not stock_daily.get(code) or stock_daily[code][-1][0] < stale_cut
                or len(stock_daily[code]) < 1050]
        if need:
            back_start = (datetime.strptime(eff, '%Y%m%d')
                          - timedelta(days=vcp.STOCK_BACK_CAL_DAYS)).strftime('%Y%m%d')
            for i, code in enumerate(need):
                try:
                    time.sleep(API_DELAY)
                    df = pro.daily(ts_code=code, start_date=back_start, end_date=eff)
                    if df is None or not len(df):
                        continue
                    rows = [[str(r['trade_date']), float(r['close']), float(r['high']),
                             float(r['low']), float(r['vol'])] for _, r in df.iterrows()]
                    rows.sort()
                    c.setdefault('stock_daily', {})[code] = rows[-1200:]
                    stock_daily = c['stock_daily']
                except Exception as e:
                    print(f'  Warning: vcpStocks backfill {code} failed: {str(e)[:60]}')
                # 全覆盖首跑回补量级 ~480 只×1.5s≈12 分钟，每 50 只落盘断点续传（2026-10-01 晚）
                if (i + 1) % 50 == 0:
                    vcp.save_cache(c)
                    print(f'  vcpStocks backfill progress: {i + 1}/{len(need)}')
            vcp.save_cache(c)
            print(f'  vcpStocks backfilled: {len(need)}')

        # 近期内部缺口：一次真实开市日历 + 仅缺日股票回补；长历史回补目标不重复请求。
        recent_targets = [code for code in targets
                          if code not in need and stock_daily.get(code)
                          and stock_daily[code][-1][0] >= stale_cut]
        gap_report = _repair_vcp_recent_gaps(pro, eff, recent_targets, stock_daily)
        c['stock_daily'] = stock_daily
        c['recentDailyGapRepair'] = gap_report
        if gap_report.get('calendarCalls'):
            vcp.save_cache(c)
        print(f"  vcpStocks recent gaps: 比对{gap_report['compared']}只，缺日{gap_report['gapTargets']}只，"
              f"修复{gap_report['repairedDateCount']}日，pending {len(gap_report['pending'])}，"
              f"日历/日线调用{gap_report['calendarCalls']}/{gap_report['dailyCalls']}")

        # ── 综合建议维度：水温 × 板块合适度（关注优先级，不含操作指令）──
        temp = ((data.get('bondData') or {}).get('marginTrading') or {}).get('temp') or ''
        if '冷' in temp:
            water_txt = '水温偏冷·只观察'
        elif '平' in temp:
            water_txt = '水温中性·谨慎关注'
        elif '暖' in temp:
            water_txt = '水温偏暖·正常关注'
        else:
            water_txt = ''
        good_sectors = set()
        for a in (data.get('actionableSectors') or {}).get('items', []):
            good_sectors.add(a['sector'])
            if a.get('subSector'):
                good_sectors.add(a['subSector'])
        for b in (bw.get('items') or []):          # 积聚档（含双确认）
            good_sectors.add(b['sector'])
        bad_sectors = set()
        for f in (data.get('sectorFlows') or {}).get('items', []):
            if f.get('tag') in ('拐点·转流出', '持续流出'):
                bad_sectors.add(f['name'])
        for s in (data.get('sectorScan') or {}).get('items', []):
            if s.get('status') == '高潮风险':
                bad_sectors.add(s['sector'])

        # ── 形态判定（2026-09-26 Minervini 精修口径，月底大改版①）──
        # 趋势模板前置：严格摆动VCP保留Stage 2；任务103固定区间路径独立判定紧致结构。
        # 杯柄原周趋势与结构门不变；底部整理类保留并标注 Stage 1 基底分层。
        # VCP：严格摆动或固定区间三段收缩，均须总体量缩、近期量质量和右侧稳定；
        # 杯柄：杯深12~33%（大盘弱势期放宽40%）+柄在杯体上半部+杯柄总时长≥25交易日；
        # 每只入围股输出买点参数（精确枢轴/突破放量确认条件/失效位/距枢轴%）——形态参数，非操作建议。
        market_weak = ('冷' in temp) or ('平' in temp)   # 大盘弱势期杯深上限放宽至 40%
        # 主力资金确认加分项（2026-10-01 用户口径）：复用 MINE_MF 全市场 moneyflow 10 日滚动缓存
        # （此处先调一次，16c 步第3/4步命中同一缓存，全天仍只 1 次全市场调用）；
        # 近 10 个缓存交易日主力净流入为正天数 ≥6 记为资金确认，advice 标注 + 同形态排序优先。
        try:
            mf_cache = _ensure_mf_cache(pro, trade_date)
        except Exception as e:
            print(f'  Warning: vcpStocks mf cache failed: {e}')
            mf_cache = {}
        mf_days = sorted(mf_cache)[-10:]
        items = []
        dropped_tt = []
        dropped_weekly_ma = []
        dropped_vcp_daily_trend = []
        dropped_vcp_gestation = []
        dropped_pattern_evidence = []
        dropped_recent_60d_low = []
        recent_60d_low_pending = []
        bottom_shape_watch = []
        pattern_mf_cache = c.get('patternMoneyflow') or {}
        pattern_val_cache = c.get('stockValuationHistory') or {}
        import pattern_history as ph
        pattern_history = ph.load_history(c)
        for code, meta in targets.items():
            try:
                rows = stock_daily.get(code) or []
                if len(rows) < 60:
                    continue
                bars = [(r[0], r[2], r[3], r[1], r[4]) for r in rows]  # (date, high, low, close, vol)
                recent_low_gate = _recent_60d_low_gate(bars)
                if recent_low_gate['recentNewLow']:
                    dropped_recent_60d_low.append({
                        'code': code, 'name': info.get(code, {}).get('name', code),
                        'source': 'pattern_scan', **recent_low_gate})
                    continue
                if recent_low_gate['status'] != 'ok':
                    recent_60d_low_pending.append({
                        'code': code, 'name': info.get(code, {}).get('name', code),
                        'reason': recent_low_gate['reason']})
                # 任务97只硬删已确认空头；未知不冒充MA通过，沿用各形态原有数据审慎门。
                weekly_ma = _cup_weekly_trend(bars)
                weekly_ma_gate = _weekly_ma150_200_display_gate(weekly_ma)
                if weekly_ma_gate['state'] == 'bearish':
                    dropped_weekly_ma.append({
                        'code': code, 'name': info.get(code, {}).get('name', code),
                        'state': weekly_ma_gate['state'], 'reason': weekly_ma_gate['reason'],
                        'ma150': weekly_ma.get('ma150'), 'ma200': weekly_ma.get('ma200')})
                    continue
                # 个股一年位置：250 交易日窗口价格分位 + 距250日高点回撤（复用日线缓存，零新增调用）
                closes250 = [r[1] for r in rows[-250:]]
                hist_pct = _pct_rank100(closes250, rows[-1][1])
                dist_high250 = (rows[-1][1] / max(closes250) - 1) * 100
                hist_low = (hist_pct is not None and hist_pct <= 30) or dist_high250 <= -20
                tt = _trend_template(rows)
                pf = _vcp_platform(bars, max_amp=0.105, tail_vol_max=PATTERN_TAIL_VOL_MAX,
                                   rise_max=0.20, trend60_min=-0.10,
                                   dist_gate=(VCP_SHOW_DIST_LO, VCP_SHOW_DIST_PLAT), practical=True,
                                   dist_high250=dist_high250)
                fl = _flag_pattern(bars)
                # 任务113：所有VCP路径只看识别日日线趋势，不再以接近一年/历史新高排除。
                d_lv = _vcp_level_strict(bars, VCP_DAILY_WIN, VCP_DAILY_K, max_dd=0.15,
                                         max_contraction=8.0, dist_high250=dist_high250,
                                         hist_pct=hist_pct, practical=True)
                w_lv = _vcp_level_strict(_resample_weekly(rows), VCP_WEEK_WIN, VCP_WEEK_K,
                                         max_dd=0.15, max_contraction=8.0,
                                         dist_high250=dist_high250, hist_pct=hist_pct, practical=True,
                                         trend_bars=bars)
                fixed_lv = _vcp_fixed_base(bars)
                platform_vcp = _platform_vcp_attribute(bars, pf, hist_pct, dist_high250)
                # 生产入口再统一应用一次，防止测试替身或未来新增路径绕过日线硬门。
                d_lv = _apply_vcp_daily_trend_eligibility(d_lv, bars)
                w_lv = _apply_vcp_daily_trend_eligibility(w_lv, bars)
                fixed_lv = _apply_vcp_daily_trend_eligibility(fixed_lv, bars)
                platform_vcp = _apply_vcp_daily_trend_eligibility(platform_vcp, bars)
                low_vol_tight_lv = _vcp_low_vol_tight_base(bars)
                bottom_reversal_structure = _vcp_bottom_reversal_base(bars)
                for path, candidate in (('daily_swing', d_lv), ('weekly_swing_daily_trend', w_lv),
                                        ('fixed_base', fixed_lv), ('platform_attribute', platform_vcp),
                                        ('low_vol_tight', low_vol_tight_lv)):
                    if candidate and candidate.get('structureFormed') and not candidate.get('dailyTrendPass'):
                        trend = candidate['dailyTrend']
                        dropped_vcp_daily_trend.append({
                            'code': code, 'name': info.get(code, {}).get('name', code), 'path': path,
                            'asOf': trend['asOf'], 'close': trend['close'], 'ma50': trend['ma50'],
                            'ma150': trend['ma150'], 'ma200': trend['ma200'],
                            'samples': trend['samples'], 'reasons': list(trend['reasons'])})
                    if candidate and candidate.get('structureFormed') and not candidate.get('gestationPass', True):
                        gestation = candidate.get('vcpGestation') or {}
                        dropped_vcp_gestation.append({
                            'code': code, 'name': info.get(code, {}).get('name', code), 'path': path,
                            'asOf': bars[-1][0], 'startDate': gestation.get('startDate'),
                            'endDate': gestation.get('endDate'), 'referenceHigh': gestation.get('referenceHigh'),
                            'prematureNewHighs': gestation.get('prematureNewHighs') or [],
                            'reasons': list(gestation.get('rejectReasons') or [])})
                # 底部反转的日线未多头是允许的展示瑕疵，不写入“被日线门排除”清单；孕育新高仍是硬门。
                if (bottom_reversal_structure and bottom_reversal_structure.get('structureFormed')
                        and not bottom_reversal_structure.get('gestationPass')):
                    gestation = bottom_reversal_structure.get('vcpGestation') or {}
                    dropped_vcp_gestation.append({
                        'code': code, 'name': info.get(code, {}).get('name', code), 'path': 'bottom_reversal',
                        'asOf': bars[-1][0], 'startDate': gestation.get('startDate'),
                        'endDate': gestation.get('endDate'), 'referenceHigh': gestation.get('referenceHigh'),
                        'prematureNewHighs': gestation.get('prematureNewHighs') or [],
                        'reasons': list(gestation.get('rejectReasons') or [])})
                if platform_vcp and platform_vcp['formed']:
                    pf = dict(pf)
                    pf['vcpAttribute'] = platform_vcp
                d_c3 = bool(d_lv and d_lv.get('displayEligible'))
                w_c3 = bool(w_lv and w_lv.get('displayEligible'))
                f_c3 = bool(fixed_lv and fixed_lv.get('displayEligible'))
                l_c3 = bool(low_vol_tight_lv and low_vol_tight_lv.get('displayEligible'))
                active_episode = ph.advance_stock(
                    pattern_history, code, info.get(code, {}).get('name', code), bars)
                ch = _cup_handle_strict(bars, market_weak, dist_high250=dist_high250,
                                        hist_pct=hist_pct, allow_weekly_defect=True)
                recent = _cup_early_breakout(bars) if not (d_c3 or w_c3) else None
                # 任务112：旧pf仅供任务103 VCP属性；正式平台只有一条统一识别与回退证据链。
                platform_structure = _platform_price_pattern(bars)
                bottom_structure = _bottom_weekly_price_pattern(bars)
                flows = {}
                if platform_structure or bottom_structure:
                    mf_rows = (pattern_mf_cache.get('rows') or {}).get(code) or {}
                    if not mf_rows or max(mf_rows) < eff:
                        pattern_mf_cache = _update_pattern_moneyflow_cache(pro, eff, [code])
                        # 更新函数内部虽已落盘，最终save_cache(c)前必须同步主对象，否则旧c会覆盖新结果。
                        c['patternMoneyflow'] = pattern_mf_cache
                    flows = (pattern_mf_cache.get('rows') or {}).get(code) or {}
                plat = _apply_platform_eligibility(platform_structure, bars, flows)
                valuation_rows = {}
                if bottom_structure:
                    latest = ((pattern_val_cache.get('latest') or {}).get(code) or {}).get('tradeDate', '')
                    if latest < eff:
                        pattern_val_cache = _update_stock_valuation_cache(pro, eff, [code])
                        # 与资金缓存相同：保留到主c，避免日终旧对象回写造成证据日期倒退。
                        c['stockValuationHistory'] = pattern_val_cache
                    valuation_rows = (pattern_val_cache.get('rows') or {}).get(code) or {}
                bottom = _apply_bottom_eligibility(bottom_structure, bars, flows, valuation_rows)
                bottom_reversal_lv = _apply_bottom_reversal_eligibility(
                    bottom_reversal_structure, bars, bottom)
                b_c3 = bool(bottom_reversal_lv and bottom_reversal_lv.get('displayEligible'))
                # 一年高位是平台/底部共同位置门；主分支和杯柄失败回退共用同一证据，不得绕门。
                ext_high = ((hist_pct is not None and hist_pct > 85)
                            or (dist_high250 > -7
                                and hist_pct is not None and hist_pct > 60))
                if bottom:
                    # 独立观察层仍保留全部价格结构；额外位置证据只供funnel收窄总览，不删除明细。
                    bottom_shape_watch.append({
                        'code': code, 'name': info.get(code, {}).get('name', code),
                        'sector': meta['sector'], 'star': meta['star'],
                        'inPool': bool(meta.get('inPool')), 'asOf': bars[-1][0],
                        'bottomShape': True, 'bottomPattern': '底部整理',
                        'qualificationStatus': bottom['qualificationStatus'],
                        'qualificationLabel': bottom['qualificationLabel'],
                        'eligible': bottom['eligible'], 'displayEligible': bottom['displayEligible'],
                        'formalAdmission': bottom['formalAdmission'],
                        'histPct': hist_pct, 'distHigh250': dist_high250, 'yearHighExcluded': bool(ext_high),
                        'recent60dLowGate': recent_low_gate,
                        'patternReasons': bottom['patternReasons'],
                        'patternEvidence': bottom,
                        **(bottom.get('setupQuality') or {})})
                for evidence in (plat, bottom):
                    if evidence and not evidence.get('displayEligible'):
                        dropped_pattern_evidence.append({
                            'code': code, 'name': info.get(code, {}).get('name', code),
                            'pattern': evidence['type'], 'reasons': evidence.get('patternReasons') or [],
                            'gate': 'pattern_evidence',
                            'moneyflowCoveragePct': evidence.get('moneyflowCoveragePct'),
                            'intervalNetInflow': evidence.get('intervalNetInflow'),
                            'valuationScorePct': evidence.get('valuationScorePct')})
                if ext_high:
                    for evidence in (plat, bottom):
                        if evidence and evidence.get('displayEligible'):
                            dropped_pattern_evidence.append({
                                'code': code, 'name': info.get(code, {}).get('name', code),
                                'pattern': evidence['type'], 'gate': 'year_high',
                                'qualificationStatus': evidence.get('qualificationStatus'),
                                'histPct': round(hist_pct, 2) if hist_pct is not None else None,
                                'distHigh250': round(dist_high250, 2),
                                'reasons': [f'一年分位{hist_pct:.1f}%、距一年高点{dist_high250:.1f}%，触发平台/底部正式展示位置门；不否定已通过的周线结构、资金或估值证据'],
                                'moneyflowCoveragePct': evidence.get('moneyflowCoveragePct'),
                                'intervalNetInflow': evidence.get('intervalNetInflow'),
                                'valuationScorePct': evidence.get('valuationScorePct')})
                def non_cup_fallback():
                    """杯柄失败后只回退到已完整通过统一证据门且位置合格的非杯柄候选。"""
                    if ext_high:
                        return None, None
                    if (plat and plat.get('displayEligible')
                            and VCP_SHOW_DIST_LO <= plat['distPct'] <= VCP_SHOW_DIST_PLAT):
                        return '平台整理', plat
                    if fl and fl['formed'] and VCP_SHOW_DIST_LO <= fl['distPct'] <= VCP_SHOW_DIST:
                        return '旗形整理', fl
                    if bottom and bottom.get('displayEligible'):
                        return '底部整理', bottom
                    return None, None

                raw, main_lv = None, None
                if d_c3 or w_c3:
                    swing_lv = d_lv if d_c3 else w_lv
                    if tt['pass']:
                        raw, main_lv = 'VCP收缩型', swing_lv
                    else:
                        dropped_tt.append(f"{info.get(code, {}).get('name', code)}:VCP收缩型")
                if raw is None and recent and recent.get('displayEligible'):
                    raw, main_lv = '杯柄型', recent
                    ch = recent
                elif raw is None and (ch and ch['formed'] and ch.get('displayEligible')
                      and not (dist_high250 > -7 and hist_pct is not None and hist_pct > 60)):
                    raw, main_lv = '杯柄型', ch
                elif raw is None and f_c3:
                    # 固定区间VCP不抢占已经成立的杯柄；自身仍独立于摆动Stage2/高位门。
                    raw, main_lv = 'VCP收缩型', fixed_lv
                elif raw is None and l_c3:
                    # 任务115独立低量窄幅入口不抢占既有strict/fixed/周线或杯柄。
                    raw, main_lv = 'VCP收缩型', low_vol_tight_lv
                elif raw is None and b_c3:
                    # 底部反转VCP只在其它正式路径均未入选时承接，不抢占既有形态。
                    raw, main_lv = 'VCP收缩型', bottom_reversal_lv
                elif raw is None and not ext_high and plat and plat.get('displayEligible'):
                    raw, main_lv = '平台整理', plat
                if raw is None:
                    pattern, main_lv = non_cup_fallback()
                    if not main_lv and active_episode:
                        pattern, main_lv = active_episode['patternType'], ph.active_candidate(active_episode, bars)
                    if not main_lv:
                        continue
                else:
                    pattern = raw
                # 任务114：突破当天也立即进入统一事件生命周期；不能因当日几何仍成型而绕过10日退出门。
                # 杯柄继续使用自身5日信号门，不被持久化VCP/底部事件覆盖。
                if (active_episode and pattern != '杯柄型'
                        and not (main_lv and main_lv.get('patternEpisode'))):
                    pattern = active_episode['patternType']
                    main_lv = ph.active_candidate(active_episode, bars)
                # 任务87：非VCP形态的突破后路径统一补查当前位置，不重写锚点或形态参数。
                # 任务113：VCP不得再被一年位置瑕疵门排除或降级；其他形态位置门保持原样。
                # 任务101：recent/普通杯柄展示失败后，允许回退到自身可展示的既有非杯柄候选；
                # 只向前走一次，不重选旧杯柄，也不扩展到VCP或其他形态的回退。
                display_ok = False
                for display_attempt in range(2):
                    if pattern != 'VCP收缩型':
                        _apply_post_breakout_position_defect(main_lv, hist_pct, dist_high250)
                    if main_lv.get('patternEpisode'):
                        # 任务114：VCP/底部事件统一10个交易日退出，绝不错套杯柄5日门。
                        display_ok = bool(main_lv.get('displayEligible')) and (main_lv.get('breakoutRemainingDays') or 0) > 0
                    elif main_lv.get('breakout'):
                        # 杯柄早期/强确认共用原5日新鲜度、失效位与距枢轴门。
                        display_ok = _cup_signal_displayable(main_lv)
                    else:
                        if pattern in ('底部整理', '平台整理', '高位平台⚠️'):
                            dist_limit = VCP_SHOW_DIST_PLAT
                        elif pattern == '杯柄型':
                            # 干净杯仍-5~+5；仅结构近似观察到12%，且函数已追加距离瑕疵。
                            dist_limit = 12.0 if main_lv.get('structureFuzzy') else CUP_SHOW_DIST
                        else:
                            dist_limit = VCP_SHOW_DIST
                        display_ok = VCP_SHOW_DIST_LO <= main_lv['distPct'] <= dist_limit
                    if display_ok:
                        break
                    if display_attempt == 0 and pattern == '杯柄型':
                        pattern, main_lv = non_cup_fallback()
                        if main_lv:
                            continue
                    break
                if not display_ok:
                    continue
                sec = meta['sector']
                if sec in bad_sectors:
                    fit_txt = '板块不配合⚠️'
                elif sec in good_sectors:
                    fit_txt = '板块配合✅'
                else:
                    fit_txt = '板块中性'
                stage = 'Stage 2' if tt['pass'] else 'Stage 1 基底（未过趋势模板）'
                sm_days = sum(1 for d in mf_days if (mf_cache.get(d) or {}).get(code, 0) > 0)
                mf_txt = (f'｜主力10日净流入{sm_days}天✅' if sm_days >= 6
                          else (f'｜主力10日净流入{sm_days}天' if mf_days else ''))
                advice = (f"{pattern}·距枢轴{main_lv['distPct']}%｜{water_txt}｜{fit_txt}{mf_txt}"
                          if water_txt else f"{pattern}·距枢轴{main_lv['distPct']}%｜{fit_txt}{mf_txt}")
                if main_lv.get('breakout'):
                    advice = (f"首次信号后已{main_lv['breakoutAge']}日·已离枢轴"
                              f"{main_lv['currentDist']:+.1f}%｜" + advice)
                close = rows[-1][1]
                d_ok = bool(d_lv and d_lv.get('displayEligible'))
                w_ok = bool(w_lv and w_lv.get('displayEligible'))
                tag = ('日线✅+周线✅' if d_ok and w_ok else
                       ('日线✅' if d_ok else ('周线✅' if w_ok else '—')))
                brk_txt = (f"收盘>{main_lv['pivot']} 且成交量≥50日均量×1.4"
                           + (f"（≈{main_lv['volConfirm']:.0f}手）"
                              if main_lv.get('volConfirm') else ''))
                if main_lv.get('patternEpisode'):
                    episode = main_lv['patternEpisode']
                    brk_txt = (f"{episode['breakoutDate']} 首个参考高点突破：高{episode['breakoutHigh']}>"
                               f"参考{episode['referenceHigh']}，收{episode['breakoutClose']}>枢轴{episode['pivot']}；"
                               f"已{main_lv['breakoutAge']}个交易日，满10个交易日后退出"
                               + (f"，退出日{main_lv['breakoutExitDate']}" if main_lv.get('breakoutExitDate') else ''))
                elif pattern == '杯柄型' and ch and ch.get('formed'):
                    if ch.get('breakout'):
                        if ch.get('signalType') == 'early':
                            brk_txt = (f"⚡ {ch['signalDate']} 首次·盘中突破·贴近枢轴：高{ch['signalHigh']}/"
                                       f"收{ch['signalClose']}/量{ch['signalVolX']}×柄均；非收盘强确认；"
                                       f"已{ch['breakoutAge']}日·离枢轴{ch['currentDist']:+.1f}%")
                        else:
                            brk_txt = (f"🚀 {ch['signalDate']} 首次·收盘强确认：收{ch['signalClose']}/"
                                       f"量{ch['signalVolX']}×柄均；已{ch['breakoutAge']}日·"
                                       f"离枢轴{ch['currentDist']:+.1f}%")
                    else:
                        # 原强确认不变：收盘≥枢轴且单日量≥柄均量×1.5。
                        brk_txt = (f"收盘≥{ch['pivot']} 且单日成交量≥柄均量×1.5"
                                   + (f"（≈{ch['brkNeedVol']:.0f}手）" if ch.get('brkNeedVol') else ''))
                signal_fields = ('cupStart', 'cupEnd', 'handleStart', 'handleEnd', 'doubleBottom',
                                 'signalDate', 'signalType', 'signalLabel', 'signalClose', 'signalHigh',
                                 'signalVolX', 'initialStop', 'firstSignal', 'breakoutAge',
                                 'breakoutDate', 'breakoutRemainingDays', 'breakoutExitDate',
                                 'currentDist', 'currentValid')
                buy_point = {'pivot': main_lv['pivot'],
                             'distanceToPivotPct': main_lv['distPct'],
                             'invalidation': main_lv.get('invalidation'),
                             'volConfirm': main_lv.get('volConfirm'),
                             'breakoutConfirm': brk_txt,
                             **{k: main_lv.get(k) for k in signal_fields if main_lv.get(k) is not None}}
                evidence_note = None
                episode_note = None
                if main_lv.get('patternEpisode'):
                    episode = main_lv['patternEpisode']
                    episode_note = (
                        f"{episode['patternType']}结构突破回放：孕育{episode['gestationStart']}～{episode['gestationEnd']}，"
                        f"突破日{episode['breakoutDate']}，突破点/枢轴{episode['pivot']}，"
                        f"参考高{episode['referenceHigh']}；突破日起满10个交易日后退出。"
                        f"{episode.get('originQualificationNote') or '原资格说明缺失，不补造正式入选结论'}；"
                        f"横盘属性={episode.get('sidewaysLabel') or '未记录'}。")
                elif pattern == '平台整理':
                    evidence_note = (f"{pattern}：前期40日斜率{main_lv.get('trendSlopePct')}%，"
                                     f"MA20 {main_lv.get('ma20')} > MA60 {main_lv.get('ma60')}；"
                                     f"{main_lv.get('days')}日、振幅{main_lv.get('amplitude')}%"
                                     f"（期限门≤{main_lv.get('amplitudeLimitPct')}%）、"
                                     f"总体量比{main_lv.get('volRatio')}；区间净流入"
                                     f"{main_lv.get('intervalNetInflow')}亿元，覆盖{main_lv.get('moneyflowCoveragePct')}%。")
                elif pattern == '底部整理':
                    metric_note = '；'.join(
                        f"{m['metric']}分位{m['percentile']}%/样本{m['samples']}" for m in main_lv.get('valuationMetrics') or [])
                    evidence_note = (f"底部整理：{main_lv.get('weeks')}周{main_lv.get('weeklyStructureLabel')}，"
                                     f"回归变化{main_lv.get('trendSlopePct')}%、振幅{main_lv.get('amplitude')}%；"
                                     f"区间净流入{main_lv.get('intervalNetInflow')}亿元，"
                                     f"估值{main_lv.get('valuationBasis')}={main_lv.get('valuationScorePct')}%（≤40%）；{metric_note}。")
                elif main_lv.get('structurePath') in (VCP_LOW_VOL_TIGHT_ENTRY_ID,
                                                      VCP_BOTTOM_REVERSAL_ENTRY_ID):
                    evidence_note = main_lv.get('note')
                items.append({'code': code,
                              'name': info.get(code, {}).get('name', code),
                              'sector': sec, 'star': meta['star'],
                              'inPool': bool(meta.get('inPool')),
                              'recent60dLowGate': recent_low_gate,
                              'close': round(close, 2), 'tag': tag,
                              'pattern': pattern,
                              'platform': main_lv if pattern in ('平台整理', '底部整理') else plat,
                              'patternEvidence': ((main_lv.get('patternEvidence') or main_lv)
                                                  if pattern in ('平台整理', '底部整理')
                                                  or main_lv.get('structurePath') == VCP_BOTTOM_REVERSAL_ENTRY_ID
                                                  else None),
                              'entryTier': 'fuzzy' if main_lv.get('defects') else 'qualified',
                              'defects': main_lv.get('defects') or [],
                              'cupHandle': ch if pattern == '杯柄型' else None,
                              'flag': fl if pattern == '旗形整理' else None,
                              'fixedBase': fixed_lv if main_lv is fixed_lv else None,
                              'lowVolTight': low_vol_tight_lv if main_lv is low_vol_tight_lv else None,
                              'bottomReversal': (main_lv if main_lv.get('structurePath') ==
                                                 VCP_BOTTOM_REVERSAL_ENTRY_ID else None),
                              'vcpEntryId': main_lv.get('vcpEntryId'),
                              'vcpEntryLabel': main_lv.get('vcpEntryLabel'),
                              'vcpStructure': main_lv.get('vcpStructure'),
                              'patternEpisode': main_lv.get('patternEpisode'),
                              'vcpGestation': main_lv.get('vcpGestation'),
                              'gestationPass': main_lv.get('gestationPass'),
                              'vcpDailyTrend': main_lv.get('dailyTrend') if pattern == 'VCP收缩型' else None,
                              'dailyTrendPass': bool(main_lv.get('dailyTrendPass')) if pattern == 'VCP收缩型' else None,
                              'vcpAttribute': main_lv.get('vcpAttribute'),
                              'patternNote': (episode_note or evidence_note or
                                              ((main_lv.get('vcpAttribute') or {}).get('note')
                                               if main_lv.get('vcpAttribute') else
                                               (f"固定区间VCP：{main_lv.get('days')}日振幅{main_lv.get('amplitude')}%≤10.5%，"
                                                f"三段振幅{'→'.join(str(x) for x in main_lv.get('segAmps') or [])}%，"
                                                f"平台/前段量{main_lv.get('volRatio')}，总体缩量且近期量未同步放大；"
                                                "右侧无持续下滑或剧烈起伏，仅使用识别日当时可见数据。"
                                                if main_lv.get('structurePath') == 'fixed_base' else None))),
                              'trendTemplate': tt, 'stage': stage,
                              'buyPoint': buy_point,
                              'histPct': hist_pct,
                              'distHigh250': round(dist_high250, 1),
                              'distMain': main_lv['distPct'],
                              'mfDays': sm_days,
                              'sectorFit': fit_txt, 'advice': advice,
                              'daily': d_lv, 'weekly': w_lv})
                items[-1].update(_classic_pattern_assessment(items[-1]) or {})
                # 只登记当前正式入选且尚未突破的VCP/底部孕育证据；资格门本身不因历史功能改变。
                if (not main_lv.get('patternEpisode') and not main_lv.get('breakout')
                        and pattern in ('VCP收缩型', '底部整理', '底部平台型')):
                    history_input = main_lv
                    if not history_input.get('vcpGestation'):
                        history_input = dict(history_input)
                        start = history_input.get('startDate') or history_input.get('bottomStart')
                        end = history_input.get('endDate') or history_input.get('bottomEnd') or bars[-1][0]
                        if start:
                            history_input['historyGestation'] = _vcp_gestation_new_high_gate(
                                bars, start, history_input.get('pivot'), end,
                                next((b[1] for b in bars if b[0] == start), None))
                    formal_candidate = ph.candidate_from_formal(pattern, history_input)
                    if formal_candidate:
                        ph.register_gestation(pattern_history, code,
                                              info.get(code, {}).get('name', code),
                                              formal_candidate, bars[-1][0], origin_formal=True)
            except Exception as e:
                print(f'  Warning: vcpStocks scan {code} failed: {str(e)[:60]}')
                continue   # 逐股防护：单票失败不拖垮全池扫描（2026-10-01 晚 全覆盖兜底）
        # 入选硬门不变；仅在同瑕疵/形态/资金层内按经典度，再按距枢轴排序。
        pat_order = _CLASSIC_PATTERN_ORDER
        items.sort(key=_pattern_classic_sort_key)
        grouped = []
        group_counts = {}
        for it in items:
            g = ('fuzzy' if it.get('defects') else 'qualified', pat_order.get(it['pattern'], 4))
            if group_counts.get(g, 0) >= 10:
                continue
            group_counts[g] = group_counts.get(g, 0) + 1
            grouped.append(it)
        ph.attach_history(items, pattern_history, eff)
        c['patternEpisodeHistory'] = pattern_history
        vcp.save_cache(c)
        eff_d = f'{eff[:4]}-{eff[4:6]}-{eff[6:]}'
        data['vcpStocks'] = {
            'trade_date': eff_d, 'poolSize': len(pool), 'poolRaw': len(pool_raw),
            'mvDate': mc.get('mvDate'), 'scanned': len(targets),
            'formed': len(items),
            'qualifiedCount': sum(not x.get('defects') for x in items),
            'fuzzyCount': sum(bool(x.get('defects')) for x in items),
            # 正常items仍走原展示上限；额外候选只供build_funnel筛选非共振观察，不改变共振。
            'items': grouped,
            'patternCandidates': items,
            'patternHistoryCoverage': pattern_history.get('coverage'),
            'bottomShapeWatch': bottom_shape_watch[:100],
            'bottomShapeWatchCount': len(bottom_shape_watch),
            'bottomShapeWatchNote': '仅证明通用周线底部价格结构成立（最少12周）；不等于正式入选。正式底部仍须区间资金100%覆盖且累计净流入>0、个股自身PE/PB历史分位≤40%；缺证据只列资格待核验。',
            'droppedByTrendTemplate': dropped_tt[:50],
            'droppedByWeeklyMA': dropped_weekly_ma[:50],
            'droppedByWeeklyMACount': len(dropped_weekly_ma),
            'droppedByVcpDailyTrend': dropped_vcp_daily_trend[:100],
            'droppedByVcpDailyTrendCount': len(dropped_vcp_daily_trend),
            'droppedByVcpGestation': dropped_vcp_gestation[:100],
            'droppedByVcpGestationCount': len(dropped_vcp_gestation),
            'droppedByPatternEvidence': dropped_pattern_evidence[:100],
            'droppedByPatternEvidenceCount': len(dropped_pattern_evidence),
            'droppedByRecent60dLow': dropped_recent_60d_low[:100],
            'droppedByRecent60dLowCount': len(dropped_recent_60d_low),
            'recent60dLowPending': recent_60d_low_pending[:100],
            'recent60dLowPendingCount': len(recent_60d_low_pending),
            'recent60dLowRule': RECENT_60D_LOW_RULE,
            'recentDailyGapRepair': gap_report,
            'scanScope': scan_scope,
            'note': f'池=沪深300∪中证500∪上证50(中证50)∪创业板50∪科创50∪中证1000 成分全覆盖（index_weight周五刷新）∩总市值≥180亿（daily_basic口径，随成分周更；2026-12-15由250亿放宽，仅个股形态精扫，高股息规则不变）；精扫=池内全部成分股+持仓观察股(★点名纳入,不受池限)（2026-10-01晚用户指令：由"积聚/信号板块龙头"扩为指数成分全覆盖，当前口径={scan_scope}）；'
                    '统一60日新低硬门=近20个交易日（约一个月）内，任一日盘中最低价严格低于其此前60个交易日最低价，即在任何形态识别之前排除，覆盖共振、精选、储备、底部反转VCP及底部结构观察；等于前低不算；历史不足标待核验，不伪造安全通过，已能确认的新低仍排除；固定个股与高股息独立榜不套用本形态门；'
                    '近期日线缺口修复=每晚一次trade_cal获取最近20个真实开市日，本地比对后仅对缺日股票调用daily回补，按日期合并去重；失败保留旧数据并写入recentDailyGapRepair.pending，不以其它来源冒充生产修复；'
                    '形态口径（任务112统一平台/底部证据门，保留任务97周MA状态门）：'
                    '全部形态先查最近已完成周MA150/200：MA150<MA200为明确空头，直接从形态精扫及漏斗第3步剔除，不再作为fuzzy瑕疵展示；MA150=MA200不被本门硬删，仍按原周MA未多头fuzzy；MA150>MA200不因此误杀；不足200根完成周或均线缺失不伪造MA安全通过，沿用各形态原有数据审慎门（杯柄仍拒绝不足）；本门不看价格与均线关系、不新增MA50条件，既有周BOLL深度回踩包容与有效破位门不变；'
                    'VCP收缩型（任务113统一日线趋势门，任务114孕育期新高门，保留任务103结构校准）=所有摆动、固定区间、周线结构和平台型VCP属性路径均须至少200根日线，日线收盘>MA50且MA50>MA150>MA200；VCP不限制接近新高（即接近新高允许），但孕育期内不得先于最终突破创出新高；横盘仅为优选。参考高=孕育起点前最多250个交易日最高收盘与起点锚高孰高，不足20根参考样本明确拒绝；最后一天仅实际收盘>枢轴才可作为正常最终突破豁免；非完全横盘但可入，只降低优选分，不作资格硬门。等号不通过，周线结构的均线仍取原始日线，样本不足或趋势不符记录排除原因；突破事件=孕育结束后首个盘中最高>参考高且收盘>枢轴的交易日，突破日age=0，之后第10个交易日退出；再次入选展示此前不同episode的小字历史记录，首批历史仅为已验证结构回放，不是全市场全历史归档，originFormalAdmission=false时不冒充当时正式入选；严格摆动仍保留完整Stage 2趋势模板，固定区间不额外套用其他Stage 2条件。严格摆动证据须≥3次收缩、每次≤前次1.10且末次<首次、末段均量<首段；务实反复序列只留证据、不再独立成型。严格摆动另须近期量未出现5日/10日>1.08且最近3日/10日>1.10的同步重新放大、近10日无持续下滑（下跌日≥70%+漂移≤-2.5%+20日位置≤25%）或剧烈起伏（单日绝对涨跌≥5%+年化波动≥35%），识别日距枢轴-5%~+4%；不强制MA10≤MA20≤MA50，多窗口短长均量比≤1.20仅作异常放量门；已突破日只审突破前基底量，不用突破大量或后续结果反判。固定区间路径=15~50日+振幅≤10.5%+三段务实价格收缩+区间/前20日均量<1且末段量<首段+相同近期量/右侧质量/枢轴门；按当时紧致度、阶段量比、枢轴距离选最佳；VCP不再应用突破后一年位置瑕疵门；'
                    '任务115低量窄幅独立VCP入口（low_vol_tight）=任一当时可见的31~250日窗口同时满足：区间振幅严格<8%（沿用(区间最高价-区间最低价)/区间最低价，8.00%不通过）；持续>30个交易日（至少31日）；超过90%的区间交易日成交量严格低于当日可见VOL20（含当日及此前19根，恰好90%不通过，20日样本不足日留在分母但不计缩量，等于VOL20不计）；通过任务113日线样本及close>MA50>MA150>MA200严格门与任务114孕育期新高门，接近新高允许，最后正常突破不误杀。满足即取得新入口结构资格，不要求传统三次收缩、规律摆动、阶段量比或右侧质量门；枢轴取最后一日之前区间高点，strict/fixed/周线/平台属性全部保留，共同股票池、数据质量、普通展示窗、突破10日生命周期和历史标签复用；'
                    '底部反转型VCP独立入口（bottom_reversal，2026-12-07用户批准）=最近60日连续四个K=2摆动高点形成三段收缩，首/中/末段上限20%/12%/9%，相邻段沿用+5%相对容差，60日最大回撤≤30%，末段均量<首段，并复用多窗口量能、近期量质量、右侧质量、-5%~+4%就绪窗及孕育期新高门；必须另有同一识别日正式周线底部、区间资金100%覆盖且累计净流入>0、自身PE/PB历史分位≤40%全部确认。日线未严格多头不否决该独立入口，但明确列瑕疵，只进储备，不升精选，也不进入无瑕疵共振；其它VCP入口的日线硬门和阈值完全不变；'
                    '平台型VCP属性（任务103）保留旧10~50日短平台作为VCP几何/量能属性证据，不直接产生平台整理或底部整理标签；属性首日/内部单日完整性门只作用于VCP属性，不得反向改写新平台或底部资格；'
                    '杯柄型（任务99双背景与柄质量分级）=杯身背景满足前置250日涨幅≥15%（uptrend）或60~120日震荡修复（range_repair：区间跨度≥15%+首末净漂移绝对值≤15%+中位穿越≥2次+杯沿相对区间上沿-15%~+10%）之一，仍须最近完成周BOLL99中轨附近/上方（周收≥中轨×0.97）+周MA150/200通用状态门+杯深12~33%+杯底3%区域至少3日排尖V+杯柄≥40日+双底第二坑最多低4%+柄10~20日振幅≤10%+柄底位于杯体50~80%+枢轴收复原杯沿≥92%+柄前右侧最高超原杯沿≤5%+柄均量<杯身且柄末量≤1.35+一年分位25~82+贴新高中高位拒；干净柄须净漂移绝对值≤5%+全程回归趋势绝对值≤6%+振幅≤8%+10日/全柄均量≤1.05+5日/10日均量≤1.10；干净杯只看全局杯底且展示距枢轴-5~+5；普通精扫在干净杯无候选后可用前后5日确认的局部摆动低点、35~50%柄位或8~10%振幅/温和漂移/多窗口量能瑕疵进入fuzzy，但不得换局部杯身绕过全局杯的杯深/U底/双底/杯身背景/右侧/缩量等独立硬门；持续滑梯（净漂移≤-4%+回归趋势≤-4%+下跌日≥60%+末端处柄区间下45%）硬拒绝；结构或柄质量fuzzy观察到12%时追加距离瑕疵，entryTier=fuzzy；任务86周线瑕疵与有效破位门不变；任务110统一历史高位资格门=几何formed后，以识别日前全部可得日线最高收盘为历史高点，最新收盘距其>-8%直接eligible/display=false且不作为fuzzy展示，恰好-8%及更深回撤通过；输出历史起止/样本数/高点日期与收盘/距离，达到1200根缓存上限明确非上市全史；VCP和底部平台不适用此门；'
                    '用户习惯·早期杯柄信号（任务92新鲜度+任务99干净柄硬门+任务101等待期失效门）=回看至少60交易日，先量价预筛再对候选日前1~3日记忆化运行完整杯柄；早期链只走干净全局杯、50~80%柄位与干净柄，不用局部/35~50%结构fuzzy或柄质量fuzzy重置首次信号；首个有效信号分早期（最高≥枢轴+收盘≥枢轴×0.99+量≥柄均量×1.4）与强确认（收盘≥枢轴+量≥柄均量×1.5）；初始失效位=柄低−A股最小价位0.01；柄锚点后、首个有效信号前任一收盘跌破初始失效位即永久放弃该锚点并继续检查其他锚点，不得收回后复活旧柄；信号后当前跌破同样剔除；首次有效信号后仅5个交易日内可入围，超过即旧信号；'
                    '统一平台整理（期限联动试稿）=15~120交易日、振幅≤min(15%,7.5%+0.15%×日数)（15日9.75%、20日10.5%、50日及以上15%）、首末漂移绝对值≤6%；证据记录amplitudeLimitPct；平台前40日回归斜率>0且平台前MA20较前一20日上升并高于MA60，平台日均量严格低于前20日（允许律动但不接受整体放量），区间每日主力资金覆盖100%且累计净流入>0；平台与正式底部共同保留一年高位排除门，主分支与杯柄失败回退复用同一证据对象，任一资金、趋势或位置门失败均不正式展示；'
                    '底部形态观察与正式底部入选分层（任务112）：价格结构=12~104周、振幅≤45%、首末漂移绝对值≤15%、全窗回归变化绝对值≤20%，距全部可得历史收盘高点至少10%且最近4周不继续创新低；支持周线走平/多重底/底部抬升，结构优先走平、同级取更长窗，不以资金或估值倒选窗口；bottomShapeWatch只证明此层成立，资格失败不反向否认形态。正式入选另须区间资金100%覆盖且累计净流入>0，以及个股自身月末PE_TTM/PB各至少24个正有效样本、双指标有效取历史分位均值、单指标有效明确标注、分位≤40%；缺证据列资格待核验，负流入或估值超门列资格排除，均不得进入正式底部items/formed计数；'
                    '旗形整理=旗杆急涨≥15%后5~15日窄幅下飘/横盘旗面（振幅≤9%+旗面均量<旗杆均量+大比例缩量③）；'
                    '大比例缩量③=5段均量递减对≥60% 或 末段/区间均量≤0.85，允许末段≤1.35温和放量；'
                    '买点参数：枢轴价/失效位/距枢轴%/形态对应的突破确认——均为形态参数，非操作建议；'
                    '普通形态只展示距枢轴-5~+8（干净杯柄+5、结构fuzzy杯柄/平台+12）；杯柄首次早期/强确认信号另按当前位置离枢轴≤15%且年龄0~5个交易日展示，早期允许贴近枢轴下方且不等于收盘强确认；任务101回退=recent/普通杯柄因年龄、当前失效或距离等展示门失败后，重新选择已经形成且自身可展示的统一平台/旗形/底部，不回选旧杯柄、不放宽其他形态门；'
                    '主力资金确认=近10个缓存交易日主力净流入≥6天（MINE_MF缓存，0新增调用）；无瑕疵名单按VCP/杯柄（前端细分🚀突破初期）/底部整理/平台整理/旗形分组，组内资金确认优先→距枢轴升序；杯柄瑕疵档独立分组沉底弱展示，不参与无瑕疵资金确认排序；'
                    '建议=水温×板块合适度×资金确认，仅供关注优先级参考',
        }
        print(f"  vcpStocks: scanned {len(targets)}, formed {len(items)} "
              f"({[i['name'] + ':' + i['pattern'] for i in items[:5]]})"
              + f", 周MA状态门拦截 {len(dropped_weekly_ma)}"
              + (f", 趋势模板拦截 {len(dropped_tt)}: {dropped_tt[:6]}" if dropped_tt else ''))
    except Exception as e:
        print(f"  Warning: fetch_vcp_stocks failed (keep old vcpStocks): {e}")


# ── 个股半年对抗统计（2026-09-09 用户指令）──
STOCK_RS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                             'cache', 'stock_rs_cache.json')
STOCK_RS_ANN_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                 'cache', 'stock_rs_ann_cache.json')
STOCK_RS_WINDOW = 120       # 近120个交易日（约半年）
STOCK_RS_BASE_TH = 0.3      # 基准涨/跌判定阈值 %
STOCK_RS_EXCESS_TH = 1.5    # 个股超额阈值 pct
STOCK_RS_GAP_TH = 1.5       # 开盘跳空≥+1.5% 的强对抗日剔除（隔夜消息定价签名，2026-09-09 用户指令）
# tushare 二级行业 → 东财行业板块名（push2 clist m:90+t:2，板块代码运行时动态解析，
# 2026-09-08 实测清单对齐；两个一级近似已在此标注并在前端 note 披露）
STOCK_RS_INDUSTRY_MAP = {
    '化学制药': '化学制药',
    '医疗保健': '医疗器械',    # 心脉/南微/迈瑞/联影均为器械股
    '机场': '航空机场',
    '化工原料': '化学原料',
    '电气设备': '电网设备',
    '食品': '食品饮料',
    '红黄酒': '食品饮料',      # 东财新版行业板块无酒类二级，归入食品饮料一级（近似）
    '旅游服务': '社会服务',    # 东财新版无旅游酒店二级，归入社会服务一级（近似）
    '特种钢': '钢铁',
    '工程机械': '工程机械',  # 东财行业板块清单精确存在（2026-09-13 探针验证）
}
_EM_HEADERS = {'User-Agent': 'Mozilla/5.0', 'Referer': 'https://quote.eastmoney.com/'}


# 东财限频对策（2026-09-09 实测）：瞬时高频会被单个边缘节点瞬断 IP，换编号子域即恢复。
# 每次调用在多宿主间轮换 + 失败退避重试；调用间隔 1s。
_EM_KLINE_HOSTS = ['https://push2his.eastmoney.com', 'https://83.push2his.eastmoney.com',
                   'https://91.push2his.eastmoney.com', 'https://39.push2his.eastmoney.com']
_EM_CLIST_HOSTS = ['https://push2.eastmoney.com', 'https://83.push2.eastmoney.com',
                   'https://91.push2.eastmoney.com']


def _em_get_json(hosts, path, params, tries=4):
    """东财 HTTP GET：多宿主轮换 + 退避重试（5/10/15/20s）。"""
    last = None
    for t in range(tries):
        try:
            r = requests.get(hosts[t % len(hosts)] + path, params=params,
                             headers=_EM_HEADERS, timeout=20)
            return r.json() or {}
        except Exception as e:
            last = e
            if t < tries - 1:
                time.sleep(5 * (t + 1))
    raise last


def _em_board_list():
    """东财行业板块清单 {板块名: BK代码}（push2 clist，m:90+t:2=行业板块）。"""
    diff = ((_em_get_json(_EM_CLIST_HOSTS, '/api/qt/clist/get',
                          {'pn': 1, 'pz': 300, 'po': 1, 'np': 1, 'fltt': 2, 'invt': 2,
                           'fs': 'm:90+t:2', 'fields': 'f12,f14'}).get('data') or {}).get('diff') or [])
    return {x['f14']: x['f12'] for x in diff}


def _em_kline_pct(secid, lmt=300):
    """东财 push2his 日K → {YYYYMMDD: 涨跌幅%}（secid：指数 1.000001 / 板块 90.BKxxxx）。"""
    out = {}
    for k in (((_em_get_json(_EM_KLINE_HOSTS, '/api/qt/stock/kline/get',
                             {'secid': secid, 'klt': 101, 'fqt': 0, 'lmt': lmt,
                              'end': '20500101', 'iscca': 1,
                              'fields1': 'f1,f2,f3,f7', 'fields2': 'f51,f59'})
                .get('data') or {}).get('klines') or [])):
        p = k.split(',')
        out[p[0].replace('-', '')] = float(p[1])
    return out


def _rs_hit(bucket, base_pct, excess, excl=False):
    """单日判定：强对抗 +1 / 弱对抗 -1 / 不计 0。excl=True 的消息面驱动强对抗日剔除并计数。"""
    strong = base_pct < -STOCK_RS_BASE_TH and excess >= STOCK_RS_EXCESS_TH
    if strong and excl:
        bucket['excluded'] += 1
        bucket['days'].append(0)
    elif strong:
        bucket['win'] += 1
        bucket['days'].append(1)
    elif base_pct > STOCK_RS_BASE_TH and excess <= -STOCK_RS_EXCESS_TH:
        bucket['lose'] += 1
        bucket['days'].append(-1)
    else:
        bucket['days'].append(0)


def _rs_pack(bk):
    d20 = bk['days'][-20:]
    return {'win': bk['win'], 'lose': bk['lose'], 'net': bk['win'] - bk['lose'],
            'win20': sum(1 for x in d20 if x > 0), 'lose20': sum(1 for x in d20 if x < 0),
            'net20': sum(d20), 'excluded': bk['excluded']}


def _cninfo_org_id(session, code):
    """巨潮 topSearch 取 orgId（hisAnnouncement 的 stock 参数需要 code,orgId 格式）。"""
    time.sleep(API_DELAY)
    r = session.post('http://www.cninfo.com.cn/new/information/topSearch/query',
                     data={'keyWord': code, 'maxNum': 10}, timeout=15)
    for it in r.json():
        if it.get('code') == code:
            return it.get('orgId', '')
    return ''


def _rs_ann_backfill(pro, trade_date, need_start):
    """消息面过滤数据维护：公告日期（巨潮，每股列表）+ 开盘价（tushare daily）。

    返回 (ann_map, open_map)：ann_map {ts_code: set(YYYYMMDD)}，open_map {ts_code: {date: open}}。
    断点续传入 stock_rs_ann_cache.json（每股落盘）。成本：公告首跑≈每股 1 topSearch + 1~3 页查询，
    之后每晚每股 1 次（增量窗口=最近公告日-3天起，orgId 缓存）；开盘价首跑每股 1 次，
    之后每晚全市场批量 1 次。合计每晚 ≈17 次（<30 阈值）。
    """
    cache = _load_json_cache(STOCK_RS_ANN_PATH, {})
    orgs = cache.setdefault('orgIds', {})
    anns = cache.setdefault('anns', {})
    opens = cache.setdefault('opens', {})
    session = requests.Session()
    session.headers.update({'User-Agent': UA_BROWSER,
                            'Referer': 'http://www.cninfo.com.cn/new/commonUrl?url=disclosure/list/notice',
                            'X-Requested-With': 'XMLHttpRequest'})
    ann_calls = 0
    q_end = f"{trade_date[:4]}-{trade_date[4:6]}-{trade_date[6:]}"
    for tc in STOCKS:
        code = tc.split('.')[0]
        have = set(anns.get(tc, []))
        if have and max(have) >= (datetime.strptime(trade_date, '%Y%m%d')
                                  - timedelta(days=3)).strftime('%Y%m%d'):
            continue   # 近3天已覆盖（公告会补发/改期，保留 3 天回溯重叠）
        q_start = ((datetime.strptime(max(have), '%Y%m%d') - timedelta(days=3)).strftime('%Y-%m-%d')
                   if have else f"{need_start[:4]}-{need_start[4:6]}-{need_start[6:]}")
        try:
            if not orgs.get(tc):
                orgs[tc] = _cninfo_org_id(session, code)
                ann_calls += 1
            column = 'sse' if tc.endswith('.SH') else 'szse'
            new_dates = set()
            for page in range(1, 9):
                time.sleep(API_DELAY)
                ann_calls += 1
                r = session.post('http://www.cninfo.com.cn/new/hisAnnouncement/query', data={
                    'pageNum': page, 'pageSize': 30, 'column': column, 'tabName': 'fulltext',
                    'plate': '', 'stock': f"{code},{orgs[tc]}" if orgs[tc] else code,
                    'searchkey': '', 'secid': '', 'category': '', 'trade': '',
                    'seDate': f'{q_start}~{q_end}', 'sortName': '', 'sortType': '',
                    'isHLtitle': 'true'}, timeout=15)
                lst = (r.json().get('announcements') or [])
                if not lst:
                    break
                for a in lst:
                    ts_ms = a.get('announcementTime', 0)
                    if ts_ms:
                        new_dates.add((datetime.utcfromtimestamp(ts_ms / 1000)
                                       + timedelta(hours=8)).strftime('%Y%m%d'))
                if len(lst) < 30:
                    break
            anns[tc] = sorted(have | new_dates)
            _save_json_cache(STOCK_RS_ANN_PATH, cache)   # 每股落盘，中断可续
        except Exception as e:
            print(f'  Warning: stockRS anns {tc} failed: {str(e)[:60]}')
    # 开盘价：全部个股都在 7 天新鲜度内 → 每日全市场批量 1 次；否则逐股回补（首跑）
    stale = (datetime.strptime(trade_date, '%Y%m%d') - timedelta(days=7)).strftime('%Y%m%d')
    open_calls = 0
    all_fresh = all(opens.get(tc) and max(opens[tc]) >= stale for tc in STOCKS)
    if all_fresh:
        try:
            time.sleep(API_DELAY)
            open_calls += 1
            df = pro.daily(trade_date=trade_date, fields='ts_code,trade_date,open')
            if df is not None and len(df):
                for _, r in df.iterrows():
                    tc = str(r['ts_code'])
                    if tc in STOCKS:
                        opens.setdefault(tc, {})[str(r['trade_date'])] = float(r['open'])
        except Exception as e:
            print(f'  Warning: stockRS opens batch failed: {str(e)[:60]}')
    else:
        for tc in STOCKS:
            od = opens.setdefault(tc, {})
            if od and max(od) >= stale:
                continue
            try:
                time.sleep(API_DELAY)
                open_calls += 1
                df = pro.daily(ts_code=tc,
                               start_date=(datetime.strptime(trade_date, '%Y%m%d')
                                           - timedelta(days=200)).strftime('%Y%m%d'),
                               end_date=trade_date, fields='trade_date,open')
                if df is not None and len(df):
                    for _, r in df.iterrows():
                        od[str(r['trade_date'])] = float(r['open'])
            except Exception as e:
                print(f'  Warning: stockRS opens {tc} failed: {str(e)[:60]}')
    # 裁剪：公告日期/开盘价各保留最近 200 个
    for tc in list(anns.keys()):
        if len(anns[tc]) > 200:
            anns[tc] = anns[tc][-200:]
    for tc in list(opens.keys()):
        if len(opens[tc]) > 200:
            for k in sorted(opens[tc].keys())[:-200]:
                opens[tc].pop(k, None)
    _save_json_cache(STOCK_RS_ANN_PATH, cache)
    print(f'  stockRS ann/open cache: anns {sum(len(v) for v in anns.values())} dates, '
          f'cninfo calls {ann_calls}, open calls {open_calls}')
    return {tc: set(v) for tc, v in anns.items()}, opens


def fetch_stock_rs(pro, trade_date, data):
    """个股半年对抗统计：STOCKS 全部个股 vs 上证综指 / 所属东财行业板块。

    判定（日线口径近似"日内对抗"）：
    - 强对抗日：基准跌（pct<-0.3%）且个股超额（个股pct-基准pct）≥+1.5pct → 记+1
    - 弱对抗日：基准涨（pct>+0.3%）且个股超额≤-1.5pct → 记-1
    窗口=近120个交易日（约半年），近20日为子项。
    行情源：个股=vcp_cache 日线缓存（零新增调用）；大盘/板块=东财 push2his
    （首日回补300日≈板块数+2 次 HTTP，之后每晚增量 lmt=10，断点续传入 stock_rs_cache）。
    """
    try:
        import vcp_preview as vcp
        vc = vcp.load_cache()
        stock_daily = vc.get('stock_daily') or {}
        # 缺历史/过期的个股回补（与 fetch_vcp_stocks 同口径；首日预计全部已齐、零回补）
        stale = (datetime.strptime(trade_date, '%Y%m%d') - timedelta(days=7)).strftime('%Y%m%d')
        for code in STOCKS:
            rows = stock_daily.get(code) or []
            if len(rows) < STOCK_RS_WINDOW + 10 or rows[-1][0] < stale:
                try:
                    time.sleep(API_DELAY)
                    df = pro.daily(ts_code=code,
                                   start_date=(datetime.strptime(trade_date, '%Y%m%d')
                                               - timedelta(days=vcp.STOCK_BACK_CAL_DAYS)).strftime('%Y%m%d'),
                                   end_date=trade_date)
                    if df is not None and len(df):
                        rows = [[str(r['trade_date']), float(r['close']), float(r['high']),
                                 float(r['low']), float(r['vol'])] for _, r in df.iterrows()]
                        rows.sort()
                        vc.setdefault('stock_daily', {})[code] = rows[-1200:]
                        stock_daily = vc['stock_daily']
                except Exception as e:
                    print(f'  Warning: stockRS backfill {code} failed: {str(e)[:60]}')
        vcp.save_cache(vc)

        # 交易日序列：任取一只历史最完整的个股（A股统一历）
        ref = max((r for r in stock_daily.values() if r), key=len)
        all_dates = [r[0] for r in ref]
        need_dates = set(all_dates[-(STOCK_RS_WINDOW + 2):])

        # 消息面过滤数据（2026-09-09 用户指令：强对抗日必须是盘面自身打出来的强度，
        # 公告/隔夜消息推动的强势日剔除；弱对抗侧用户未提，暂不过滤）：
        # ①开盘跳空≥+1.5% ②当日或前一交易日有公告（巨潮口径）
        ann_map, open_map = _rs_ann_backfill(pro, trade_date, min(need_dates))

        cache = _load_json_cache(STOCK_RS_PATH, {})
        idx_days = cache.setdefault('index', {})
        boards = cache.setdefault('boards', {})
        calls = 0

        # 大盘=上证综指（东财 secid=1.000001 优先；东财被限流时回退 tushare index_daily，
        # 2026-09-09 本地实测东财共享出口 IP 会被瞬断，Actions 环境正常）
        # 来源随缓存持久化（cache['indexSrc']），避免"本期未取数"时误标来源
        src_idx = cache.get('indexSrc') or 'eastmoney'
        if not need_dates.issubset(idx_days.keys()):
            try:
                idx_days.update(_em_kline_pct('1.000001',
                                              lmt=300 if len(idx_days) < STOCK_RS_WINDOW else 10))
                calls += 1
                time.sleep(1)   # 东财限频：每次调用间隔 1s（瞬时高频会断 IP）
                cache['indexSrc'] = src_idx = 'eastmoney'
            except Exception as e:
                print(f'  Warning: stockRS EM index failed ({str(e)[:50]}), fallback tushare index_daily')
                time.sleep(API_DELAY)
                di = pro.index_daily(ts_code='000001.SH',
                                     start_date=(datetime.strptime(trade_date, '%Y%m%d')
                                                 - timedelta(days=200)).strftime('%Y%m%d'),
                                     end_date=trade_date)
                for _, r in di.iterrows():
                    idx_days[str(r['trade_date'])] = float(r['pct_chg'])
                cache['indexSrc'] = src_idx = 'tushare'

        # 行业板块：映射 + 日K回补（缓存已有的日期不重抓，断点续传；东财失败逐板块降级合成指数）
        board_names = sorted({STOCK_RS_INDUSTRY_MAP.get(s['industry'])
                              for s in STOCKS.values()} - {None})
        bl = cache.get('boardList') or {}
        try:
            bl_age = (datetime.strptime(trade_date, '%Y%m%d')
                      - datetime.strptime(cache.get('boardListDate', '20000101'), '%Y%m%d')).days
        except Exception:
            bl_age = 99
        if not bl or bl_age > 7:
            try:
                bl = _em_board_list()
                calls += 1
                time.sleep(1)
                cache['boardList'] = bl
                cache['boardListDate'] = trade_date
            except Exception as e:
                print(f'  Warning: stockRS EM board list failed ({str(e)[:50]}), 全部板块走合成指数')
                bl = cache.get('boardList') or {}
        unmapped_boards = []
        em_failed_boards = set()
        for bn in board_names:
            bcode = bl.get(bn)
            if not bcode:
                unmapped_boards.append(bn)
                em_failed_boards.add(bn)
                continue
            b = boards.setdefault(bn, {'code': bcode, 'days': {}})
            b['code'] = bcode
            if not need_dates.issubset(b['days'].keys()):
                try:
                    b['days'].update(_em_kline_pct(f'90.{bcode}',
                                                   lmt=300 if len(b['days']) < STOCK_RS_WINDOW else 10))
                    calls += 1
                    time.sleep(1)
                except Exception as e:
                    print(f'  Warning: stockRS EM kline {bn} failed ({str(e)[:50]}), 该股走合成指数')
                    em_failed_boards.add(bn)
        # 兜底基准：sector_history 等权合成指数（tushare 行业名精确匹配，零调用，本地常驻）
        syn = cache.setdefault('boardsSyn', {})
        hist = _load_sector_history()
        for ind in sorted({s['industry'] for s in STOCKS.values()}):
            sd = syn.setdefault(ind, {})
            for dt, _n, ret, _a in _history_series(hist, ind):
                sd[dt] = ret
            if len(sd) > 260:
                for k in sorted(sd.keys())[:-260]:
                    sd.pop(k, None)
        # 裁剪缓存：指数/板块各保留最近 260 个交易日
        for days in [idx_days] + [b['days'] for b in boards.values()]:
            if len(days) > 260:
                for k in sorted(days.keys())[:-260]:
                    days.pop(k, None)
        _save_json_cache(STOCK_RS_PATH, cache)

        def _sector_days(ind):
            """个股行业基准序列：东财板块优先（覆盖≥80%窗口），否则等权合成指数。返回 (days, 名称, 来源)。"""
            bn = STOCK_RS_INDUSTRY_MAP.get(ind)
            if bn and bn not in em_failed_boards:
                emd = (boards.get(bn) or {}).get('days') or {}
                if emd and len(need_dates & set(emd.keys())) >= len(need_dates) * 0.8:
                    return emd, bn, 'eastmoney'
            sd = syn.get(ind) or {}
            return (sd, f'{ind}(合成)', 'tushare合成') if sd else ({}, None, None)

        # ── 逐股逆行日流水（2026-09-26 月底大改版④：废除"强X/弱Y/剔除"表）──
        # 逆行日（2026-09-26 用户正式指令·三条件交集，缺一不可）：
        #   上证当日跌（pct<0）且 所属板块当日跌（pct<0）且 个股收红或平手（pct≥0）；
        #   废除旧"或"逻辑与"抗跌（跌幅<基准一半）"类别——收绿一律不算；
        #   基准跌幅不设幅度下限（只要下跌即算）。
        # 大涨（≥3%）且放量（≥2倍20日均量）的加粗标⭐；公告日打*号备注、不剔除。
        items = []
        skipped = []
        sec_src_used = set()
        for code, s in STOCKS.items():
            rows = stock_daily.get(code) or []
            closes = {r[0]: r[1] for r in rows}
            vols = {r[0]: r[4] for r in rows}
            seq = [d for d in all_dates if d in closes and d in idx_days][-(STOCK_RS_WINDOW + 1):]
            if len(seq) < 30:
                skipped.append(s['name'])
                continue
            bdays, sec_name, sec_src = _sector_days(s['industry'])
            if sec_src:
                sec_src_used.add(sec_src)
            ann_set = ann_map.get(code) or set()
            rev = []
            for i, (a, b) in enumerate(zip(seq, seq[1:])):
                if closes[a] <= 0:
                    continue
                pct = (closes[b] / closes[a] - 1) * 100
                idx_pct, sec_pct = idx_days.get(b), bdays.get(b)
                # 三条件交集：大盘跌 + 板块跌 + 个股收红/平手
                if idx_pct is None or sec_pct is None:
                    continue
                if not (idx_pct < 0 and sec_pct < 0 and pct >= 0):
                    continue
                hit_base, base_pct = ('板块', sec_pct) if sec_pct <= idx_pct else ('大盘', idx_pct)
                prior = [vols[d2] for d2 in seq[max(0, i + 1 - 20):i + 1] if d2 in vols]
                vol_x = (vols.get(b, 0) / (sum(prior) / len(prior))) if prior and sum(prior) > 0 else None
                big = bool(pct >= 3.0 and vol_x is not None and vol_x >= 2.0)
                rev.append({'date': f'{b[4:6]}/{b[6:]}', 'pct': round(pct, 1),
                            'basePct': round(base_pct, 1), 'base': hit_base,
                            'idxPct': round(idx_pct, 1), 'secPct': round(sec_pct, 1),
                            'volX': round(vol_x, 1) if vol_x is not None else None,
                            'big': big, 'ann': bool(b in ann_set or a in ann_set)})
            items.append({'code': code, 'name': s['name'], 'group': s['group'],
                          'industry': s['industry'], 'sectorName': sec_name,
                          'sectorSrc': sec_src,
                          'reverseCount': len(rev),
                          'reverseDays': rev[::-1],   # 最新在前
                          'daysUsed': len(seq) - 1})
        # 排序（2026-09-26 用户口径）：逆行天数降序
        items.sort(key=lambda x: (-x['reverseCount'], x['code']))
        d = f"{trade_date[:4]}-{trade_date[4:6]}-{trade_date[6:]}"
        src_txt = f"大盘={'东财' if src_idx == 'eastmoney' else 'tushare'}，板块={'东财行业板块' if sec_src_used == {'eastmoney'} else '含tushare合成指数降级（标注（合成））'}"
        data['stockRS'] = {
            'trade_date': d, 'window': STOCK_RS_WINDOW, 'baseIndex': '上证综指',
            'indexSrc': src_idx,
            'items': items,
            'unmapped': sorted({s['industry'] for s in STOCKS.values()
                                if s['industry'] not in STOCK_RS_INDUSTRY_MAP}),
            'unmappedBoards': unmapped_boards,
            'note': ('逆行日流水（2026-09-26 三条件交集口径，用户正式指令）：'
                     '逆行日=上证当日跌 且 所属板块当日跌 且 个股收红或平手（pct≥0），三者缺一不可；'
                     '收绿一律不算（原"抗跌"类别已废除）；基准跌幅不设幅度下限；'
                     '逐日列出 日期+个股涨幅+大盘/板块跌幅；大涨≥3%且放量≥2倍20日均量加粗标⭐；'
                     '公告日打*号备注（不剔除，消息面强势如实展示由读者自判）；'
                     '基准=上证综指+所属行业板块（东财行业板块优先，限流时降级Tushare等权合成，'
                     '名称带（合成）者；东财行业为近似映射：医疗保健→医疗器械、红黄酒→食品饮料、'
                     '旅游服务→社会服务）；个股涨跌幅=日线收盘环比（未复权，除权日略有误差）；'
                     '窗口=近120个交易日（约半年）；'
                     f'本期数据源：{src_txt}'),
        }
        print(f"  stockRS(逆行流水): {len(items)} stocks × {STOCK_RS_WINDOW}d, EM HTTP calls: {calls}, "
              f"sources: idx={src_idx}, sec={sorted(sec_src_used)}"
              + (f", skipped: {skipped}" if skipped else '')
              + f", top: {[(i['name'], i['reverseCount']) for i in items[:3]]}")
    except Exception as e:
        print(f"  Warning: fetch_stock_rs failed (keep old stockRS): {e}")


def update_bottom_freshness(bottom, hist):
    """行业沿用旧记录键；概念使用“概念:名称”独立记录首触日，避免同名串档。"""
    try:
        days = sorted(hist['days'])
        if not days:
            return
        today, prev = days[-1], (days[-2] if len(days) > 1 else days[-1])
        rec = _load_json_cache(VCP_FRESHNESS_PATH, {})
        key_of = lambda it: ('概念:' + it['sector']) if it.get('sectorType') == '概念' else it['sector']
        hit_keys = [key_of(it) for it in bottom.get('items', [])]
        for key, record in rec.items():
            if key not in hit_keys:
                record['streak'] = 0
        for key in hit_keys:
            record = rec.setdefault(key, {'first': today, 'streak': 0, 'last': ''})
            if record.get('last') == prev or record.get('last') == today:
                record['streak'] = int(record.get('streak', 0)) \
                    + (0 if record['last'] == today else 1)
            else:
                record['streak'] = 1
                record['first'] = today
            record['last'] = today
        _save_json_cache(VCP_FRESHNESS_PATH, rec)
        fmt = lambda dd: f'{dd[4:6]}-{dd[6:]}'
        fresh = []
        for item in bottom.get('items', []):
            record = rec.get(key_of(item))
            if not record:
                continue
            item['firstSeen'] = fmt(record['first'])
            item['streakDays'] = record['streak']
            fresh.append({'sector': item['sector'], 'sectorType': item.get('sectorType') or '行业',
                          'firstSeen': fmt(record['first']), 'streakDays': record['streak'],
                          'stage': ('新进入积聚' if record['streak'] <= 5 else
                                    ('积聚已久' if record['streak'] > 15 else '积聚跟踪中'))})
        bottom['freshness'] = fresh
        if fresh:
            print('  bottomWatch freshness: '
                  + '、'.join(f"{f['sectorType']}:{f['sector']}{f['streakDays']}天({f['stage']})"
                               for f in fresh))
    except Exception as e:
        print(f"  Warning: bottom freshness failed: {e}")


def apply_dual_confirm(data):
    """C. 资金+预期双确认：bottomWatch 任一档命中 且 ECI 总分前10 → 双向打标 + 短评一句。"""
    try:
        bw = data.get('bottomWatch') or {}
        eci = data.get('eciData') or {}
        hit_l1 = set()
        for it in bw.get('items', []):
            l1 = SECTOR_TO_L1.get(it['sector'])
            if l1:
                hit_l1.add(l1)
        if not hit_l1 or not eci.get('sectors'):
            return
        top10 = sorted(eci['sectors'], key=lambda s: -s.get('eci', 0))[:10]
        top10_names = {s['sector'] for s in top10}
        dual = sorted(hit_l1 & top10_names)
        for s in eci['sectors']:
            if s['sector'] in hit_l1:
                s['fundAccum'] = True
        for it in bw.get('items', []):
            if SECTOR_TO_L1.get(it['sector']) in top10_names:
                it['dualConfirm'] = True
        if dual:
            note = '双确认：' + '、'.join(f'{n}（资金积聚+预期一致前10）' for n in dual) + '。'
            bw['dualConfirmNote'] = note
            bw['summary'] = (bw.get('summary') or '') + note
            print(f'  双确认: {"、".join(dual)}')
    except Exception as e:
        print(f'  Warning: dual confirm failed: {e}')


def build_eci_quadrant(data):
    """行业景气四象限数据块（参照券商产业景气四象限图，用最贴近的 ECI 口径日更）。

    X=31 行业 ECI 总分当前值；Y=ECI 较上月变化（同口径：sector_history 窗口前移 21 交易日重算，
    历史不足时暂用 change5d 并标注 yMode='5d'）；中线=31 行业当前中位数（与原图一致，非 0 轴）。
    """
    try:
        eci = data.get('eciData') or {}
        secs = eci.get('sectors') or []
        if not secs:
            return
        y_mode = 'monthly' if any(s.get('change1m') is not None for s in secs) else '5d'
        items = []
        for s in secs:
            chg = (s.get('change1m') if y_mode == 'monthly' else s.get('change5d'))
            items.append({'sector': s['sector'], 'eci': float(s['eci']),
                          'chg': float(chg if chg is not None else 0.0)})
        xs = sorted(i['eci'] for i in items)
        ys = sorted(i['chg'] for i in items)
        xm, ym = xs[len(xs) // 2], ys[len(ys) // 2]
        for i in items:
            hi, up = i['eci'] >= xm, i['chg'] >= ym
            i['quadrant'] = ('景气高位·持续改善' if hi and up else
                             '景气高位·边际走弱' if hi else
                             '景气低位·边际修复' if up else '景气低位·仍在筑底')
        data['eciQuadrant'] = {
            'trade_date': eci.get('period') or '',
            'yMode': y_mode,
            'xMedian': xm, 'yMedian': ym,
            'items': items,
            'note': '以 ECI 预期一致性指数近似行业景气度（日更），较券商产业景气指数（月更）更及时；'
                    'X/Y 中线=31 行业当前中位数',
        }
        print(f"  eciQuadrant: {len(items)} sectors, yMode={y_mode}, median=({xm}, {ym})")
    except Exception as e:
        print(f'  Warning: build_eci_quadrant failed: {e}')


def build_actionable_sectors(data):
    """行业与大概念共用积聚能投短名单；ECI双确认只适用于有L1映射的行业。"""
    try:
        bw = data.get('bottomWatch') or {}
        eci = data.get('eciData') or {}
        flows = {r['name']: r for r in (data.get('sectorFlows') or {}).get('items', [])}
        scan_veto = {i['sector'] for i in (data.get('sectorScan') or {}).get('items', [])
                     if i.get('status') == '高潮风险'}
        eci_sorted = sorted(eci.get('sectors', []), key=lambda s: -s.get('eci', 0))
        top10 = [s['sector'] for s in eci_sorted[:10]]
        fresh_map = {(f.get('sectorType') or '行业', f['sector']): f
                     for f in bw.get('freshness', [])}
        out, vetoed = [], []
        for it in bw.get('items', []):
            sector_type = it.get('sectorType') or '行业'
            is_concept = sector_type == '概念'
            l1 = it['sector'] if is_concept else SECTOR_TO_L1.get(it['sector'])
            if not l1:
                continue
            reasons = ['大概念真实成分聚合'] if is_concept else []
            if it.get('dualConfirm') and not is_concept:
                rank = top10.index(l1) + 1 if l1 in top10 else None
                reasons.append(f"双确认（资金积聚+ECI预期前10{('第' + str(rank) + '名') if rank else ''}）")
            if it.get('both'):
                reasons.append('🔥30日+60日双档共振')
            elif it.get('hit60'):
                reasons.append('60日档长期吸筹')
            elif it.get('hit30'):
                reasons.append('30日档较新积聚')
            f = fresh_map.get((sector_type, it['sector']))
            if f:
                reasons.append(f"积聚{f['streakDays']}天（{f['stage']}）")
            fr = None if is_concept else flows.get(it['sector'])
            if fr:
                reasons.append(f"资金节奏：{fr['tag']}（近5日{fr['net5']:+.1f}亿）")
            veto = None
            if fr and fr['tag'] in ('拐点·转流出', '持续流出'):
                veto = f"资金节奏{fr['tag']}"
            if not is_concept and it['sector'] in scan_veto:
                veto = '扫描榜高潮风险'
            entry = {'sector': l1, 'subSector': it['sector'], 'sectorType': sector_type,
                     'reasons': reasons,
                     'priority': 1 if it.get('dualConfirm') else (2 if it.get('both') else 3),
                     'pricePosition': it.get('pricePosition'),
                     'firstSeen': it.get('firstSeen'), 'streakDays': it.get('streakDays')}
            (vetoed if veto else out).append({**entry, **({'veto': veto} if veto else {})})
        out.sort(key=lambda x: (x['priority'], x.get('pricePosition') or 9))
        td = bw.get('trade_date', '')
        data['actionableSectors'] = {
            'trade_date': td,
            'items': out[:8],
            'vetoed': [{'sector': v['sector'], 'subSector': v['subSector'], 'veto': v['veto']}
                       for v in vetoed[:5]],
            'note': '行业/大概念均按30日、60日积聚入选；行业可叠加ECI双确认及原否决规则；'
                    '概念使用真实成分聚合，不套用行业ECI或行业资金节奏，无命中则空名单',
        }
        print(f"  actionableSectors: {len(out)} 入选, {len(vetoed)} 否决"
              f"({[o['sector'] for o in out[:5]]})")
    except Exception as e:
        print(f"  Warning: actionableSectors failed: {e}")


def load_existing_data():
    """Load existing fund_data.json to preserve manually maintained fields."""
    try:
        with open(OUTPUT_PATH, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return {}


# ══════════════════════════════════════════════════════════════
# 宽基栏目：ETF份额雷达 / 板块资金轮动(份额口径) / 宽基波动率
# ══════════════════════════════════════════════════════════════
import re as _re

ETF_SHARE_CACHE = 'scripts/cache/etf_share_history.json'
# ETF 份额雷达监控池（13 只宽基；名称已用 fund_basic 核对）
# group 统一为 broad；series 用于轮动表分节与合计行
ETF_RADAR_WATCH = {
    '510300.SH': {'name': '华泰柏瑞300ETF', 'group': 'broad', 'series': '沪深300系列'},
    '510310.SH': {'name': '易方达300ETF',   'group': 'broad', 'series': '沪深300系列'},
    '510330.SH': {'name': '华夏300ETF',     'group': 'broad', 'series': '沪深300系列'},
    '159919.SZ': {'name': '嘉实300ETF',     'group': 'broad', 'series': '沪深300系列'},
    '510050.SH': {'name': '华夏50ETF',      'group': 'broad', 'series': '上证50'},
    '510500.SH': {'name': '南方500ETF',     'group': 'broad', 'series': '中证500系列'},
    '512500.SH': {'name': '华夏500ETF',     'group': 'broad', 'series': '中证500系列'},
    '512100.SH': {'name': '南方1000ETF',    'group': 'broad', 'series': '中证1000系列'},
    '159845.SZ': {'name': '华夏1000ETF',    'group': 'broad', 'series': '中证1000系列'},
    '588000.SH': {'name': '华夏科创50ETF',  'group': 'broad', 'series': '科创50系列'},
    '588080.SH': {'name': '易方达科创50ETF', 'group': 'broad', 'series': '科创50系列'},
    '510180.SH': {'name': '华安180ETF',     'group': 'broad', 'series': '上证180'},
    '159915.SZ': {'name': '易方达创业板ETF', 'group': 'broad', 'series': '创业板'},
}

# 宽基系列 → 份额异动影响映射（用于短评）
SERIES_IMPACT = {
    '沪深300系列': '沪深300/大盘蓝筹',
    '上证50': '上证50/超大盘蓝筹',
    '中证500系列': '中证500/中盘股',
    '中证1000系列': '中证1000/小盘股',
    '科创50系列': '科创50/硬科技',
    '上证180': '上证180/大盘价值',
    '创业板': '创业板/成长股',
}

# 宽基波动率（ETF VIX）标的指数
VOL_INDICES = {
    '000300.SH': '沪深300',
    '000905.SH': '中证500',
    '000852.SH': '中证1000',
    '000016.SH': '上证50',
    '399006.SZ': '创业板指',
    '000688.SH': '科创50',
    '000510.SH': '中证A500',
    '000001.SH': '上证综指',
    '399001.SZ': '深证成指',
}

# 板块资金轮动分类（名称关键词，按优先级从上到下匹配）
ETF_CATEGORY_RULES = [
    ('货币',   r'货币|添益|日利|快线|保证金|理财金'),
    ('债券',   r'债|国开|利率|信用'),
    ('商品',   r'黄金|白银|豆粕|原油|能源化工|饲料'),
    ('港股海外', r'恒生|港股|H股|中概|纳斯达克|标普|日经|德国|法国|亚太|全球|美国|沙特|QDII|海外|国际原油'),
    ('红利',   r'红利|股息|低波|现金流'),
    ('宽基',   r'沪深300|中证500|中证1000|中证2000|上证50|科创50|科创创业|创业板|A500|中证800|上证180|深证100|中证100|MSCI|综指|深证成|双创'),
    ('科技',   r'半导体|芯片|科技|科创|人工智能|智能|通信|计算机|电子|5G|软件|云|大数据|信创|机器人|军工|互联网|游戏|传媒|VR|信息安全'),
    ('医药',   r'医药|医疗|生物|创新药|中药|疫苗|健康'),
    ('消费',   r'消费|食品|饮料|酒|家电|农业|养殖|旅游|畜牧'),
    ('金融地产', r'银行|证券|保险|金融|地产|券商|非银'),
    ('新能源', r'新能源|光伏|锂电|电池|储能|风电|碳中和|充电'),
]


def _etf_classify(name):
    for cat, pat in ETF_CATEGORY_RULES:
        if _re.search(pat, name or ''):
            return cat
    return '其他'


def _etf_cache_load():
    try:
        with open(ETF_SHARE_CACHE, encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return {}


def _etf_cache_save(c):
    try:
        os.makedirs(os.path.dirname(ETF_SHARE_CACHE), exist_ok=True)
        with open(ETF_SHARE_CACHE, 'w', encoding='utf-8') as f:
            json.dump(c, f, ensure_ascii=False)
    except Exception as e:
        print(f"  Warning: etf share cache save failed: {e}")


def _hv(closes, win):
    """年化历史波动率(%)：对最近 win 个日收益率取标准差 ×√252。"""
    if len(closes) < win + 1:
        return None
    rets = [closes[i] / closes[i - 1] - 1 for i in range(len(closes) - win, len(closes))]
    m = sum(rets) / len(rets)
    var = sum((r - m) ** 2 for r in rets) / (len(rets) - 1)
    return round((var ** 0.5) * (252 ** 0.5) * 100, 1)


def _pct_rank100(values, v):
    """v 在 values 中的百分位(0-100)。注意与 ECI 用的 _pct_rank(0-1) 区分，勿同名覆盖。"""
    vals = [x for x in values if x is not None]
    if not vals or v is None:
        return None
    return round(sum(1 for x in vals if x <= v) / len(vals) * 100, 1)


def fetch_nt_upgrade(pro, trade_date, data):
    """宽基栏目主流程：份额雷达 + 板块轮动 + 宽基波动率 + 自动短评。

    每晚增量调用（≤10 次）：fund_share 批量 1 + fund_daily 批量 1 +
    index_daily 按 trade_date 1 + index_dailybasic 6 + （名称表每周五 1）。
    首次运行本地回补历史：radar 13×2 + 指数 6×2 ≈ 38 次。
    全模块 try/except，单块失败不影响主流程。
    """
    cache = _etf_cache_load()
    cache.setdefault('watch', {})      # {code: {date: [share亿份, close]}}  ~400 天
    cache.setdefault('snapshots', {})  # {date: {code: share亿份}} 全市场，保留 12 天
    cache.setdefault('names', {})      # {code: name}
    cache.setdefault('idx', {})        # {idx_code: {date: close}}
    cache.setdefault('idxBasic', {})   # {idx_code: {date: pe_ttm}}

    # ── 有效日期回探（数据未发布时退到前一交易日）──
    eff = None
    df_share_all = None
    d = trade_date
    for _ in range(5):
        try:
            time.sleep(API_DELAY)
            df_share_all = pro.fund_share(trade_date=d)
            if df_share_all is not None and len(df_share_all) > 0:
                eff = d
                break
        except Exception as e:
            print(f"  Warning: fund_share batch {d} failed: {e}")
        d = (datetime.strptime(d, '%Y%m%d') - timedelta(days=1)).strftime('%Y%m%d')
    if eff is None or df_share_all is None:
        print("  Warning: fund_share unavailable, skip national team upgrade")
        return
    if eff != trade_date:
        print(f"  fund_share {trade_date} 未发布，回退有效日期 {eff}")

    # 全市场 ETF 份额（亿份）
    shares_now = {}
    for _, r in df_share_all.iterrows():
        try:
            shares_now[r['ts_code']] = float(r['fd_share']) / 10000.0
        except Exception:
            continue
    cache['snapshots'][eff] = {k: round(v, 4) for k, v in shares_now.items()}
    cache['snapshots'] = dict(sorted(cache['snapshots'].items())[-12:])

    # ── fund_daily 批量：收盘价 ──
    close_now = {}
    try:
        time.sleep(API_DELAY)
        df_fd = pro.fund_daily(trade_date=eff)
        if df_fd is not None and len(df_fd) > 0:
            close_now = dict(zip(df_fd['ts_code'], df_fd['close'].astype(float)))
    except Exception as e:
        print(f"  Warning: fund_daily batch failed: {e}")

    # ── 雷达池 + 第0步ETF历史维护；雷达展示与80%覆盖门槛仍只用原雷达池 ──
    backfill_start = (datetime.strptime(eff, '%Y%m%d') - timedelta(days=600)).strftime('%Y%m%d')
    window_etfs = [etf for codes in WINDOW_ETF_MAP.values() for etf in codes]
    for tc in dict.fromkeys([*ETF_RADAR_WATCH, *window_etfs]):
        try:
            hist = cache['watch'].setdefault(tc, {})
            if eff in hist:
                continue
            if not hist:
                # 首次回补：份额 + 收盘价各 1 次
                time.sleep(API_DELAY)
                dfs = pro.fund_share(ts_code=tc, start_date=backfill_start, end_date=eff)
                time.sleep(API_DELAY)
                dfd = pro.fund_daily(ts_code=tc, start_date=backfill_start, end_date=eff)
                closes = dict(zip(dfd['trade_date'], dfd['close'].astype(float))) if dfd is not None and len(dfd) else {}
                if dfs is not None and len(dfs):
                    for _, r in dfs.iterrows():
                        hist[r['trade_date']] = [round(float(r['fd_share']) / 10000.0, 4),
                                                 round(float(closes.get(r['trade_date'], 0)), 4)]
            else:
                if tc in shares_now:
                    hist[eff] = [round(shares_now[tc], 4), round(float(close_now.get(tc, 0)), 4)]
            cache['watch'][tc] = dict(sorted(hist.items())[-400:])
        except Exception as e:
            print(f"  Warning: radar history {tc} failed: {e}")

    # ── 输出日期 od：雷达池覆盖≥80%的最新日期（防 fund_share 部分发布导致数据残缺）──
    _cnt = {}
    for tc in ETF_RADAR_WATCH:
        for d0 in cache['watch'].get(tc, {}):
            _cnt[d0] = _cnt.get(d0, 0) + 1
    _need = max(1, int(len(ETF_RADAR_WATCH) * 0.8))
    _covered = [d0 for d0, n in _cnt.items() if n >= _need]
    od = max(_covered) if _covered else eff
    if od != eff:
        print(f"  雷达池 {eff} 覆盖不足（部分发布），输出日期回退 {od}")

    # ── 快照回补（首次运行补最近 8 个交易日，供板块轮动 1日/5日对比）──
    try:
        if len(cache['snapshots']) < 6:
            cal = sorted(cache['watch'].get('510300.SH', {}).keys())
            todo = [d0 for d0 in cal[-9:] if d0 not in cache['snapshots'] and d0 <= od]
            for d0 in todo:
                time.sleep(API_DELAY)
                dfs = pro.fund_share(trade_date=d0)
                if dfs is not None and len(dfs):
                    cache['snapshots'][d0] = {
                        r['ts_code']: round(float(r['fd_share']) / 10000.0, 4)
                        for _, r in dfs.iterrows()
                    }
            cache['snapshots'] = dict(sorted(cache['snapshots'].items())[-12:])
            print(f"  snapshots backfilled: {len(cache['snapshots'])} days")
    except Exception as e:
        print(f"  Warning: snapshot backfill failed: {e}")

    # ── ETF 名称表（分类用；每周五或缺失时刷新，1 次调用）──
    try:
        wd = datetime.strptime(eff, '%Y%m%d').weekday()
        need = (not cache['names']) or cache.get('namesUpdated', '') < cache.get('lastFriday', '') \
            or len([c for c in shares_now if c not in cache['names']]) > 200
        if wd == 4:
            cache['lastFriday'] = eff
        if wd == 4 or not cache['names'] or need:
            time.sleep(API_DELAY)
            fb = pro.fund_basic(market='E', status='L', fields='ts_code,name')
            if fb is not None and len(fb):
                cache['names'] = dict(zip(fb['ts_code'], fb['name']))
                cache['namesUpdated'] = eff
    except Exception as e:
        print(f"  Warning: fund_basic names refresh failed: {e}")

    # ── 指数日线（HV）：先按 trade_date 全量 1 次，缺失逐只回补 ──
    for ic in VOL_INDICES:
        try:
            cache['idx'].setdefault(ic, {})
        except Exception:
            pass
    try:
        time.sleep(API_DELAY)
        di = pro.index_daily(trade_date=eff)
        if di is not None and len(di):
            for ic in VOL_INDICES:
                row = di[di['ts_code'] == ic]
                if len(row):
                    cache['idx'][ic][eff] = round(float(row.iloc[0]['close']), 4)
    except Exception as e:
        print(f"  Warning: index_daily batch failed: {e}")
    for ic in VOL_INDICES:
        try:
            hist = cache['idx'][ic]
            if len(hist) < 80:
                start = (datetime.strptime(eff, '%Y%m%d') - timedelta(days=600)).strftime('%Y%m%d')
            elif eff not in hist:
                start = (datetime.strptime(max(hist), '%Y%m%d') + timedelta(days=1)).strftime('%Y%m%d')
            else:
                start = None
            if start:
                time.sleep(API_DELAY)
                d1 = pro.index_daily(ts_code=ic, start_date=start, end_date=eff)
                if d1 is not None and len(d1):
                    for _, r in d1.iterrows():
                        hist[r['trade_date']] = round(float(r['close']), 4)
            cache['idx'][ic] = dict(sorted(hist.items())[-320:])
        except Exception as e:
            print(f"  Warning: index daily {ic} failed: {e}")

    # ── 指数估值（PE TTM）：逐只增量，首次回补约 2.5 年 ──
    for ic in VOL_INDICES:
        try:
            hist = cache['idxBasic'].setdefault(ic, {})
            if eff in hist:
                continue
            start = (datetime.strptime(eff, '%Y%m%d') - timedelta(days=920)).strftime('%Y%m%d') if not hist \
                else (datetime.strptime(max(hist), '%Y%m%d') + timedelta(days=1)).strftime('%Y%m%d')
            time.sleep(API_DELAY)
            db = pro.index_dailybasic(ts_code=ic, start_date=start, end_date=eff, fields='ts_code,trade_date,pe_ttm')
            if db is not None and len(db):
                for _, r in db.iterrows():
                    if pd.notna(r['pe_ttm']):
                        hist[r['trade_date']] = round(float(r['pe_ttm']), 2)
            cache['idxBasic'][ic] = dict(sorted(hist.items())[-620:])
        except Exception as e:
            print(f"  Warning: index_dailybasic {ic} failed: {e}")

    _etf_cache_save(cache)

    # ════════ 1. ETF 份额雷达（13 只核心宽基） ════════
    try:
        items = []
        for tc, meta in ETF_RADAR_WATCH.items():
            hist = cache['watch'].get(tc, {})
            days = [d0 for d0 in sorted(hist.keys()) if d0 <= od]
            if len(days) < 2:
                continue
            share = hist[days[-1]][0]
            close = hist[days[-1]][1] or close_now.get(tc, 0)

            def _chg(n):
                if len(days) > n and hist[days[-1 - n]][0] > 0:
                    prev = hist[days[-1 - n]][0]
                    return round(share - prev, 2), round((share - prev) / prev * 100, 2)
                return None, None

            c1, p1 = _chg(1)
            c5, p5 = _chg(5)
            c20, p20 = _chg(20)
            amt1 = round(c1 * close, 2) if c1 is not None and close else None
            # 信号口径：单日份额|>3%|且金额|>1亿|，或金额|>20亿| = 强信号；|>2%|且|>5亿| = 关注
            # （金额下限防止小规模ETF因份额基数小而出Percentage大、金额微不足道的伪强信号）
            if p1 is not None and amt1 is not None and ((abs(p1) > 3 and abs(amt1) > 1) or abs(amt1) > 20):
                signal = '强信号'
            elif p1 is not None and amt1 is not None and abs(p1) > 2 and abs(amt1) > 5:
                signal = '关注'
            else:
                signal = None
            # 连续 3 日同向份额变化 = 趋势性增/减仓
            trend3 = None
            if len(days) >= 4:
                diffs = []
                ok = True
                for k in (1, 2, 3):
                    a, b = hist[days[-k]][0], hist[days[-1 - k]][0]
                    if b <= 0:
                        ok = False
                        break
                    diffs.append(a - b)
                if ok and all(x > 0 for x in diffs):
                    trend3 = '趋势性增持'
                elif ok and all(x < 0 for x in diffs):
                    trend3 = '趋势性减持'
            items.append({
                'code': tc, 'name': meta['name'], 'group': meta['group'], 'series': meta['series'],
                'share': round(share, 2), 'close': round(close, 3),
                'chg1': c1, 'chg1Pct': p1, 'amt1': amt1,
                'chg5': c5, 'chg5Pct': p5, 'chg20': c20, 'chg20Pct': p20,
                'signal': signal, 'trend3': trend3, 'alert': signal is not None,
            })
        data['etfShareRadar'] = {
            'trade_date': f"{od[:4]}-{od[4:6]}-{od[6:]}",
            'items': items,
            'alertCount': sum(1 for i in items if i['alert']),
            'note': '份额变化×当日收盘价折算金额；单日|>2%|且|>5亿|=关注，|>3%|且|>1亿|或|>20亿|=强信号',
        }
        print(f"  etfShareRadar: {len(items)} ETFs, alerts {data['etfShareRadar']['alertCount']}")
    except Exception as e:
        print(f"  Warning: etfShareRadar failed: {e}")

    # ════════ 1b. 宽基份额轮动表（按系列分节） ════════
    try:
        radar_items = (data.get('etfShareRadar') or {}).get('items') or []
        if radar_items:
            def _rot_row(it):
                return {
                    'code': it['code'], 'name': it['name'],
                    'share': it['share'], 'chg1': it['chg1'], 'chg1Pct': it['chg1Pct'],
                    'amt1': it['amt1'], 'chg5Pct': it['chg5Pct'],
                    'signal': it['signal'], 'trend3': it['trend3'],
                }

            groups = []
            for gkey, gname in (('broad', '宽基组'),):
                gitems = [i for i in radar_items if i.get('group') == gkey]
                series_list = []
                seen = []
                for i in gitems:
                    if i['series'] not in seen:
                        seen.append(i['series'])
                for sname in seen:
                    sitems = [i for i in gitems if i['series'] == sname]
                    rows = [_rot_row(i) for i in sitems]
                    total = None
                    if len(rows) > 1:
                        def _s(key):
                            vals = [r[key] for r in rows if r.get(key) is not None]
                            return round(sum(vals), 2) if vals else None
                        # 系列合计：份额/变化额/金额直接加总；百分比按份额加权
                        def _wp(key):
                            num = sum(r[key] * r['share'] for r in rows
                                      if r.get(key) is not None and r.get('share'))
                            den = sum(r['share'] for r in rows
                                      if r.get(key) is not None and r.get('share'))
                            return round(num / den, 2) if den > 0 else None
                        total = {'share': _s('share'), 'chg1': _s('chg1'), 'chg1Pct': _wp('chg1Pct'),
                                 'amt1': _s('amt1'), 'chg5Pct': _wp('chg5Pct')}
                    series_list.append({'name': sname, 'items': rows, 'total': total})
                groups.append({'key': gkey, 'name': gname, 'series': series_list})

            # 共振判定：宽基组有信号且单日份额变化同向的 ≥3 只
            sig_broad = [i for i in radar_items
                         if i.get('group') == 'broad' and i.get('signal') and i.get('chg1')]
            ups = [i['name'] for i in sig_broad if i['chg1'] > 0]
            downs = [i['name'] for i in sig_broad if i['chg1'] < 0]
            if len(ups) >= 3:
                resonance = {'hit': True, 'count': len(ups), 'direction': '增持', 'names': ups}
            elif len(downs) >= 3:
                resonance = {'hit': True, 'count': len(downs), 'direction': '减持', 'names': downs}
            else:
                resonance = {'hit': False, 'count': max(len(ups), len(downs)), 'direction': None, 'names': []}
            data['ntRotation'] = {
                'trade_date': f"{od[:4]}-{od[4:6]}-{od[6:]}",
                'groups': groups,
                'resonance': resonance,
                'note': '信号口径：单日份额|>2%|且金额|>5亿|=关注，|>3%|且|>1亿|或|>20亿|=强信号；≥3只核心宽基同向异动=共振·大资金情绪信号；连续3日同向=趋势性增/减仓',
            }
            print(f"  ntRotation: {len(groups)} groups, resonance={resonance['hit']}")
    except Exception as e:
        print(f"  Warning: ntRotation failed: {e}")

    # ════════ 2. 板块资金轮动（份额口径） ════════
    try:
        snap_days = [d0 for d0 in sorted(cache['snapshots'].keys()) if d0 <= od]
        cur_day = snap_days[-1] if snap_days else None
        prev1 = snap_days[-2] if len(snap_days) >= 2 else None
        prev5 = snap_days[-6] if len(snap_days) >= 6 else None
        shares_cur = cache['snapshots'].get(cur_day, {}) if cur_day else {}
        cats = {}
        for tc, s1 in shares_cur.items():
            cat = _etf_classify(cache['names'].get(tc, ''))
            close = float(close_now.get(tc, 0) or 0)
            if close <= 0:
                continue
            slot = cats.setdefault(cat, {'todayNet': 0.0, 'net5d': 0.0, 'count': 0})
            slot['count'] += 1
            if prev1 and tc in cache['snapshots'][prev1]:
                slot['todayNet'] += (s1 - cache['snapshots'][prev1][tc]) * close
            if prev5 and tc in cache['snapshots'][prev5]:
                slot['net5d'] += (s1 - cache['snapshots'][prev5][tc]) * close
        money = cats.pop('货币', None)  # 货币ETF份额巨大且属现金管理，不计入轮动
        items = [{'cat': c, 'todayNet': round(v['todayNet'], 1),
                  'net5d': round(v['net5d'], 1), 'count': v['count']}
                 for c, v in cats.items()]
        items.sort(key=lambda x: -x['net5d'])
        inflow3 = [i['cat'] for i in items if i['net5d'] > 0][:3]
        outflow3 = [i['cat'] for i in reversed(items) if i['net5d'] < 0][:3]
        data['etfRotation'] = {
            'trade_date': f"{od[:4]}-{od[4:6]}-{od[6:]}",
            'items': items,
            'inflowTop3': inflow3,
            'outflowTop3': outflow3,
            'totalToday': round(sum(i['todayNet'] for i in items), 1),
            'total5d': round(sum(i['net5d'] for i in items), 1),
            'moneyToday': round(money['todayNet'], 1) if money else None,
            'note': '份额变化×当日收盘价估算（不含货币ETF），5日净额按分类汇总；新发/退市ETF会造成少量误差',
        }
        print(f"  etfRotation: {len(items)} categories, inflow {inflow3}, outflow {outflow3}")
    except Exception as e:
        print(f"  Warning: etfRotation failed: {e}")

    # ════════ 3. 主体持仓估算（已下线，清除存量字段） ════════
    data.pop('nationalTeamEst', None)

    # ════════ 4. 宽基波动率（ETF VIX） ════════
    try:
        vol_items = []
        for ic, iname in VOL_INDICES.items():
            hist = cache['idx'].get(ic, {})
            days = sorted(hist.keys())
            closes = [hist[d] for d in days]
            hv20 = _hv(closes, 20)
            hv60 = _hv(closes, 60)
            hv20_prev = _hv(closes[:-5], 20) if len(closes) > 25 else None
            # HV20 近一年分位
            hv20_series = [_hv(closes[:i + 1], 20) for i in range(20, len(closes))]
            hv20_1y = hv20_series[-250:] if len(hv20_series) > 250 else hv20_series
            hv_pct = _pct_rank100(hv20_1y, hv20)
            # PE TTM + 近2年分位
            bh = cache['idxBasic'].get(ic, {})
            bdays = sorted(bh.keys())
            pe = bh[bdays[-1]] if bdays else None
            pe_pct = _pct_rank100([bh[d] for d in bdays], pe)
            if hv20 is not None and hv60 is not None:
                if hv20 > hv60 * 1.2:
                    status = '升温'
                elif hv20 < hv60 * 0.85:
                    status = '降温'
                else:
                    status = '平稳'
            else:
                status = '数据不足'
            low = bool(hv_pct is not None and hv_pct < 25)
            vol_items.append({
                'code': ic, 'name': iname, 'hv20': hv20, 'hv60': hv60,
                'hv20Chg5': round(hv20 - hv20_prev, 1) if hv20 is not None and hv20_prev is not None else None,
                'hvPct1y': hv_pct, 'peTtm': pe, 'pePct2y': pe_pct,
                'status': status, 'low': low,
            })
        data['indexVol'] = {
            'trade_date': f"{eff[:4]}-{eff[4:6]}-{eff[6:]}",
            'items': vol_items,
            'note': 'HV20/HV60为年化历史波动率；HV20>HV60×1.2升温，<HV60×0.85降温；低位=HV20近一年分位<25%',
        }
        # 每日评语速览·宽基低波提示：HV20 近一年分位 <25% 的宽基（lowVolDigest 字段 2026-10-01 已删，前端无消费）
        low_hits = [v for v in vol_items if v.get('low')]
        print(f"  indexVol: {len(vol_items)} indices, low={len(low_hits)}, "
              + ', '.join(f"{v['name']}{v['status']}" for v in vol_items[:3]))
    except Exception as e:
        print(f"  Warning: indexVol failed: {e}")

    # ════════ 5. 中金所前20席位 + 期现全景（10%数值水温，不改硬门控） ════════
    data['cffexPositions'] = fetch_cffex_positions(eff)
    try:
        data['futuresSpot'] = fetch_futures_spot(eff, data, pro=pro)
    except Exception as exc:
        # 现货ETF和席位仍可独立展示；整模块意外失败仅保持中性，不沿用旧期现分数。
        data['futuresSpot'] = {
            'requestedDate': eff, 'previousTradeDate': None, 'weight': FUTURES_SPOT_WEIGHT,
            'maxAdjustment': FUTURES_SPOT_WEIGHT, 'componentWeights': dict(FUTURES_SPOT_COMPONENT_WEIGHTS),
            'components': {k: {'score': 0.0, 'available': 0, 'weight': w}
                           for k, w in FUTURES_SPOT_COMPONENT_WEIGHTS.items()},
            'compositeScore': 0.0, 'waterAdjustment': 0.0, 'futuresTemperature': '中性',
            'status': 'unavailable', 'error': str(exc)[:240], 'items': [],
        }
        print(f'  Warning: futuresSpot failed (neutral): {str(exc)[:100]}')

    # ════════ 6. 自动短评（最终窗口构建后再生成一次，以追加期现理由） ════════
    try:
        data['nationalTeamComment'] = _build_nt_comment(data)
        print(f"  nationalTeamComment: {data['nationalTeamComment'][:60]}...")
    except Exception as e:
        print(f"  Warning: nationalTeamComment failed: {e}")


def _build_nt_comment_core(data):
    """生成两行宽基短评；双窗结论优先，技术排序不得推翻第0步名单。

    固定仓位映射：四层共振窗=可操作/中性（30%–60%）；左侧试仓窗、半窗或RSI6临时窗=
    左侧试仓或谨慎操作/低（10%–30%）；关窗=暂不适合操作/低（0%–20%）。关键数据不足=
    暂不判断。仅作宽基仓位研究，不构成个股买卖建议。
    """
    lw = data.get('longWindow') or {}
    window = lw.get('window')
    temp = lw.get('temp') or ''
    osc_items = (data.get('broadOsc') or {}).get('items') or []
    trend_items = (data.get('broadTrend') or {}).get('items') or []
    vcp_items = (data.get('broadVcp') or {}).get('items') or []
    vol_items = (data.get('indexVol') or {}).get('items') or []
    if window not in ('open', 'half', 'closed') or not temp or not osc_items or not (trend_items or vcp_items):
        return ('结论：暂不判断｜参考仓位：暂不判断｜优先：暂不判断｜回避/暂不做：暂不判断\n'
                '理由：第0步水温/宽基窗口或BOLL/RSI、形态数据不足，暂不推导操作结论。')

    if window == 'closed':
        action, position = '暂不适合操作', '低（0%–20%）'
    elif lw.get('standardOpenBasis') == 'left_trial':
        action, position = '左侧试仓', '低（10%–30%）'
    elif window == 'half' or lw.get('windowType') == 'extreme_rebound' or lw.get('temporary'):
        action, position = '谨慎操作', '低（10%–30%）'
    elif '冷' in temp:
        # 防御性降级：即使上游字段异常，也不把冷水温写成积极操作。
        action, position = '谨慎操作', '低（10%–30%）'
    else:
        action, position = '可操作', '中性（30%–60%）'

    osc = {i.get('indexCode'): i for i in osc_items}
    trend = {i.get('indexCode'): i for i in trend_items}
    vcp = {i.get('indexCode'): i for i in vcp_items}
    vol = {i.get('code'): i for i in vol_items}
    names = {}
    for item in trend_items + osc_items + vcp_items:
        if item.get('indexCode') and item.get('indexName'):
            names[item['indexCode']] = item['indexName']
    for item in vol_items:
        if item.get('code') and item.get('name'):
            names.setdefault(item['code'], item['name'])

    trigger_names = set(lw.get('triggerIndices') or
                        ((lw.get('extremeRebound') or {}).get('triggerIndices') or []))
    trigger_codes = {code for code, name in names.items()
                     if name in trigger_names or (name == '创业板指' and '创业板50' in trigger_names)}
    flow_series = {
        '沪深300系列': '000300.SH', '上证50': '000016.SH', '中证500系列': '000905.SH',
        '中证1000系列': '000852.SH', '科创50系列': '000688.SH', '创业板': '399006.SZ',
    }
    flows = {}
    for group in (data.get('ntRotation') or {}).get('groups') or []:
        for series in group.get('series') or []:
            code = flow_series.get(series.get('name'))
            total = series.get('total') or {}
            if code and total.get('amt1') is not None:
                flows[code] = {'series': series['name'], 'amt': total['amt1']}
                names.setdefault(code, code)

    records = []
    for code, name in names.items():
        o, t, v, hv = osc.get(code) or {}, trend.get(code) or {}, vcp.get(code) or {}, vol.get(code) or {}
        flow = flows.get(code)
        score = 0
        if code in trigger_codes:
            score += 4
        if t.get('status') == '✅趋势候选':
            score += 3
        if o.get('state') == '完整抄底窗口':
            score += 6
        elif o.get('state') == '超跌反弹观察':
            score += 4
        if v.get('state') == '突破确认':
            score += 5
        elif v.get('state') == '临近枢轴':
            score += 3
        amt = (flow or {}).get('amt')
        if amt is not None and amt >= 20:
            score += 3
        elif amt is not None and amt >= 5:
            score += 2
        elif amt is not None and amt > 0:
            score += 1
        if hv.get('status') == '平稳':
            score += 1
        if hv.get('low'):
            score += 1

        blockers = []
        if o.get('state') in ('强硬减仓', '顶部风险'):
            blockers.append(o['state'])
        if v.get('state') in ('高位发散', '破位') or t.get('status') == '高位·仅展示':
            blockers.append('高位/破位')
        if o.get('state') == '超卖观察(仅观察)':
            blockers.append('周线BOLL未通过')
        elif o.get('state') == '超卖观察' and o.get('weeklyGate') is False:
            blockers.append('周线前提未通过')
        if t.get('status') == '低位观察（份额流出）':
            blockers.append('份额流出')
        if hv.get('status') == '升温' and hv.get('hvPct1y') is not None and hv['hvPct1y'] >= 80:
            blockers.append('高波动')
        records.append({'code': code, 'name': name, 'score': score, 'blockers': blockers,
                        'osc': o, 'trend': t, 'vcp': v, 'vol': hv, 'flow': flow,
                        'triggered': code in trigger_codes})

    ranked = sorted(records, key=lambda r: (-r['score'], r['name']))
    eligible = [r for r in ranked if not r['blockers'] and r['score'] > 0]
    blocked = [r for r in ranked if r['blockers']]
    matrix = lw.get('indexWindows') or {}
    matrix_items = matrix.get('items') or []
    open_names = [r.get('indexName') for r in matrix_items if r.get('decision') == 'open']
    trial_names = [r.get('indexName') for r in matrix_items if r.get('decision') == 'trial']
    closed_names = [r.get('indexName') for r in matrix_items if r.get('decision') == 'closed']
    if window == 'closed':
        priority_text, avoid_text = '暂不做', '全部宽基（关窗）'
    elif str(matrix.get('modelVersion') or '').startswith('four_pillar_'):
        # 第0步已逐指数决策，短评不得再由另一套技术排序推翻开窗/试仓名单。
        priority_text = '、'.join((open_names or trial_names)[:2]) or '暂不做'
        avoid_text = '、'.join(closed_names[:2]) or '无特别回避'
    else:
        priority_text = '、'.join(r['name'] for r in eligible[:2]) or '暂不做'
        avoid_text = '、'.join(r['name'] for r in blocked[:2]) or '无特别回避'
    conclusion = f'结论：{action}｜参考仓位：{position}｜优先：{priority_text}｜回避/暂不做：{avoid_text}'

    if str(matrix.get('modelVersion') or '').startswith('four_pillar_'):
        window_reason = matrix.get('summary') or f'第0步{window}（水温{temp}）'
        if not open_names and trial_names:
            window_reason += '；海外利率仍计入债息和总分，左侧试仓不等于四层共振全窗'
    elif window == 'closed':
        window_reason = f'第0步关窗（水温{temp}），大级别约束优先于ETF资金信号'
    elif window == 'half':
        window_reason = f'第0步半窗且水温{temp}，仓位按固定规则降为低'
    elif lw.get('windowType') == 'extreme_rebound' or lw.get('temporary'):
        window_reason = f'第0步为RSI6极端修复临时窗且水温{temp}，不等同趋势反转'
    else:
        window_reason = f'第0步开窗且水温{temp}，允许按中性仓位观察宽基机会'

    lead = eligible[0] if eligible else (blocked[0] if blocked else None)
    pattern_evidence = ''
    if lead:
        name = lead['name']
        if lead['vcp'].get('state') in ('突破确认', '临近枢轴'):
            pattern_evidence = f"{name}形态{lead['vcp']['state']}"
        elif lead['osc'].get('state') == '完整抄底窗口':
            pattern_evidence = f'{name}完成日线抄底确认且周线通过'
        elif lead['triggered']:
            pattern_evidence = f'{name}当周动态RSI6≤20'
        elif lead['trend'].get('status') == '✅趋势候选':
            pattern_evidence = f'{name}处低位且份额未流出'
        elif lead['osc'].get('state') == '超跌反弹观察':
            pattern_evidence = f'{name}仅为超跌反弹观察'
        if lead['vol'].get('status') == '平稳':
            pattern_evidence += '、波动平稳'
        elif lead['vol'].get('status') == '升温':
            pattern_evidence += '、波动升温'
        if lead['blockers']:
            pattern_evidence += f"，但{lead['blockers'][0]}"

    flow_candidates = [r for r in records if r['flow'] and abs(r['flow']['amt']) >= 5]
    flow_candidates.sort(key=lambda r: (-abs(r['flow']['amt']), r['name']))
    flow_evidence = ''
    if flow_candidates:
        r = flow_candidates[0]
        amt = r['flow']['amt']
        flow_evidence = f"{r['flow']['series']}ETF合计净{'流入' if amt >= 0 else '流出'}{abs(amt):.1f}亿元"
        if window == 'closed':
            flow_evidence += '，但不改变关窗结论'
        elif r['blockers']:
            flow_evidence += f"，但{r['name']}{r['blockers'][0]}，不提高优先级"

    if pattern_evidence and flow_evidence:
        evidence = pattern_evidence + '；' + flow_evidence
    elif flow_evidence:
        evidence = flow_evidence
    elif pattern_evidence:
        evidence = pattern_evidence
    else:
        evidence = 'ETF资金或宽基形态证据不足，仅按大级别窗口控制仓位'
    return conclusion + '\n理由：' + window_reason + '。' + evidence + '。'


def _build_nt_comment(data):
    """原结论与原IM提醒逐字保留；期现非中性时至多追加一句理由。"""
    comment = _build_nt_comment_core(data)
    cffex = data.get('cffexPositions') or {}
    requested_date = cffex.get('requestedDate')
    alerts = []
    if isinstance(requested_date, str) and re.fullmatch(r'\d{8}', requested_date):
        by_product = {item.get('product'): item for item in cffex.get('items') or []
                      if isinstance(item, dict)}
        for product, index_name in CFFEX_PRODUCTS:
            item = by_product.get(product)
            if _cffex_valid_item(item, product, requested_date) and item['alert']:
                alerts.append(f'{index_name}前20席位净空且空单增加，偏空提醒')
    comment += '；'.join(alerts) + '。' if alerts else ''
    futures = data.get('futuresSpot') or {}
    direction = futures.get('futuresTemperature')
    if direction not in ('偏多', '偏空'):
        return comment
    labels = {'etf': ('ETF资金偏流入', 'ETF资金偏流出'), 'basis': ('主力基差偏强', '主力基差偏弱'),
              'structure': ('基差×OI偏多', '基差×OI偏空'), 'positions': ('前20席位偏多', '前20席位偏空')}
    reasons = []
    for key, (positive, negative) in labels.items():
        component = (futures.get('components') or {}).get(key) or {}
        score = _futures_spot_number(component.get('score'))
        if component.get('available') and score is not None and abs(score) >= 0.05:
            reasons.append(positive if score > 0 else negative)
    detail = '、'.join(reasons) if reasons else '各分项综合'
    return comment + f'期现全景{direction}：{detail}，仅按10%权重调整数值总水温。'


# ══════════════════════════════════════════════════════════════
# 指增 ETF 跟踪（宽基栏目第六卡，2026-09-04 样表验收后上线）
# ══════════════════════════════════════════════════════════════
ZIZENG_BASIC_CACHE = 'scripts/cache/zizeng_basic_cache.json'
ZIZENG_INDEX_BASIC_CACHE = 'scripts/cache/zizeng_index_basic.json'  # 板块指增跟踪指数代码名录（index_basic 周更）
ZIZENG_MIN_SCALE = 2.0  # 亿；≥5 亿前端打"达标"徽标

# 宽基（规模类）指数关键字：命中即从板块指增口径剔除（2026-09-17 用户口径：只保留行业/主题/策略指增）
ZIZENG_BROAD_KEYWORDS = [
    '上证科创板综合价格', '上证科创板综合', '上证科创板50成份', '上证科创板100',
    'MSCI中国A50互联互通', '创业板综合', '创业板指数',
    '中证A500', '中证A50', '中证1000', '中证2000', '中证800', '中证500', '中证小盘500',
    '沪深300', '上证50', '上证综合', '科创创业50', '中证A100', '巨潮100',
]

# benchmark 关键字 → 指数代码（按关键字长度降序匹配，避免 中证A50 误中 中证A500）
ZIZENG_INDEX_MAP = [
    ('上证科创板综合价格', '000681.SH'), ('上证科创板综合', '000680.SH'),
    ('上证科创板50成份', '000688.SH'), ('上证科创板100', '000698.SH'),
    ('MSCI中国A50互联互通', None),
    ('创业板综合', '399102.SZ'), ('创业板指数', '399006.SZ'),
    ('中证A500', '000510.SH'), ('中证A50', '930050.CSI'),
    ('中证1000', '000852.SH'), ('中证2000', '932000.CSI'),
    ('中证800', '000906.SH'), ('中证500', '000905.SH'),
    ('沪深300', '000300.SH'), ('上证50', '000016.SH'), ('上证综合', '000001.SH'),
]
ZIZENG_INDEX_NAME = {'000300.SH': '沪深300', '000905.SH': '中证500', '000852.SH': '中证1000',
                     '932000.CSI': '中证2000', '000510.SH': '中证A500', '930050.CSI': '中证A50',
                     '000016.SH': '上证50', '399006.SZ': '创业板指', '399102.SZ': '创业板综',
                     '000688.SH': '科创50', '000698.SH': '科创100', '000680.SH': '科创综指',
                     '000681.SH': '科创综合价格', '000001.SH': '上证综指', '000906.SH': '中证800'}


def _zizeng_map_index(benchmark):
    for kw, code in ZIZENG_INDEX_MAP:
        if kw in (benchmark or ''):
            return code
    return None


def _zizeng_is_broad(benchmark):
    """宽基（规模类）判定：benchmark 命中宽基关键字清单。MSCI A50 等 map 值为 None 的也算宽基。"""
    bm = benchmark or ''
    return any(kw in bm for kw in ZIZENG_BROAD_KEYWORDS)


def _zizeng_index_basic(pro, trade_date):
    """指数名录（CSI/SSE/SZSE 三市场 index_basic），周五刷新，缓存复用；失败回退旧缓存。"""
    basic = None
    try:
        with open(ZIZENG_INDEX_BASIC_CACHE, encoding='utf-8') as f:
            basic = json.load(f)
    except Exception:
        basic = None
    if basic is None or datetime.strptime(trade_date, '%Y%m%d').weekday() == 4:
        items = []
        for mk in ['CSI', 'SSE', 'SZSE']:
            try:
                time.sleep(API_DELAY)
                ib = pro.index_basic(market=mk, fields='ts_code,name,category')
                if ib is not None and len(ib):
                    items.extend(ib.to_dict('records'))
            except Exception as e:
                print(f"  Warning: zizeng index_basic {mk} failed: {e}")
        if items:
            basic = {'fetched': trade_date, 'items': items}
            os.makedirs(os.path.dirname(ZIZENG_INDEX_BASIC_CACHE), exist_ok=True)
            with open(ZIZENG_INDEX_BASIC_CACHE, 'w', encoding='utf-8') as f:
                json.dump(basic, f, ensure_ascii=False)
    return (basic or {}).get('items') or []


def _zizeng_match_sector_index(ib_items, benchmark):
    """板块/主题/策略 benchmark → 指数 ts_code。

    benchmark 形如 '中证医药主题指数收益率×95%+活期存款…'：截取'收益率'/'×'前为核心名，
    去掉尾部'指数'后在名录中找 名称相等 / 名称+指数相等 / 互为包含 的最长匹配。
    解析不到返回 None（该只剔除并计数披露）。
    """
    bm = benchmark or ''
    for sep in ['收益率', '×']:
        if sep in bm:
            bm = bm.split(sep)[0]
    core = bm.strip()
    if core.endswith('指数'):
        core = core[:-2]
    if not core or not ib_items:
        return None
    best, best_len = None, 0
    for r in ib_items:
        nm = str(r.get('name') or '').strip()
        if not nm:
            continue
        if nm == core or nm + '指数' == core or core in nm or nm in core:
            if len(nm) > best_len:
                best, best_len = r['ts_code'], len(nm)
    return best


def build_zizeng_etf(pro, trade_date, data):
    """板块指增 ETF 超额收益跟踪（2026-09-17 用户口径改：只保留行业/主题/策略指增，宽基全移出）。

    - 候选：fund_basic 名称含"增强"且 invest_type=增强指数型 的场内 ETF（fund_basic 周五周更，缓存复用）；
      宽基（规模类）指数关键字命中即剔除；板块指增的跟踪指数经 index_basic 名录（周五周更缓存）解析代码；
      规模 = 份额(fund_share) × 收盘(fund_daily) ≥ 2 亿。当前全市场板块指增 ETF 为 0 只（空态展示，
      名单周更，新上市板块指增自动入选）。
    - 超额 = 复权净值(adj_nav)涨幅 − 跟踪指数涨幅，近1月(21个交易日)/YTD 双档；
      YTD 基准 = 上一年最后一个净值日/交易日。
    - 份额变化：复用 fetch_nt_upgrade 的 etf cache snapshots（12 天全市场快照），零新增调用。
    - 折溢价 = 当日收盘 / 最新单位净值 - 1（净值 T+1 披露，输出带 nav_date 供前端注明）。
    每晚调用 ≈25 次：fund_basic 1(仅周五) + index_basic 3(仅周五且有板块候选时) + fund_daily 1
      + index_daily ≈指数种数 + fund_nav ≈入选只数。
    """
    y0 = str(int(trade_date[:4]) - 1)
    nav_start, ytd_base = f'{y0}1210', f'{y0}1231'

    # ── 1. fund_basic 周更（周五刷新 / 缓存缺失时刷新，失败回退旧缓存）──
    basic = None
    try:
        with open(ZIZENG_BASIC_CACHE, encoding='utf-8') as f:
            basic = json.load(f)
    except Exception:
        basic = None
    if basic is None or datetime.strptime(trade_date, '%Y%m%d').weekday() == 4:
        try:
            time.sleep(API_DELAY)
            fb_new = pro.fund_basic(market='E', status='L')
            if fb_new is not None and len(fb_new):
                basic = {'fetched': trade_date, 'items': fb_new.to_dict('records')}
                os.makedirs(os.path.dirname(ZIZENG_BASIC_CACHE), exist_ok=True)
                with open(ZIZENG_BASIC_CACHE, 'w', encoding='utf-8') as f:
                    json.dump(basic, f, ensure_ascii=False)
        except Exception as e:
            print(f"  Warning: zizeng fund_basic failed: {e}")
    if not basic:
        print("  Warning: zizeng basic unavailable, skip")
        return
    fb = pd.DataFrame(basic['items'])
    # 只要场内 ETF：fund_basic(market='E') 含 LOF，名称带 (LOF) 的一律剔除
    # （板块指增 LOF 存在，如 501089 消费红利/161035 医药主题，但非 ETF 且份额不可得，不计入）
    cand = fb[fb['name'].str.contains('增强', na=False)
              & (fb['invest_type'] == '增强指数型')
              & ~fb['name'].str.contains('LOF', na=False)].copy()
    # 2026-09-17 用户口径：剔除宽基（规模类），只保留行业/主题/策略指增
    cand['broad'] = cand['benchmark'].map(_zizeng_is_broad)
    broad_n = int(cand['broad'].sum())
    sector = cand[~cand['broad']].copy()
    # 板块指增跟踪指数代码：index_basic 名录解析（周五周更缓存；无候选时零调用）
    if len(sector):
        ib_items = _zizeng_index_basic(pro, trade_date)
        sector['idx_code'] = sector['benchmark'].map(
            lambda b: _zizeng_match_sector_index(ib_items, b))
    else:
        sector['idx_code'] = pd.Series(dtype=object)

    # ── 2. 份额（复用 etf cache 全市场快照）+ 收盘（同一日期配对）──
    cache = _etf_cache_load()
    snaps = cache.get('snapshots') or {}
    sdates = [d0 for d0 in sorted(snaps) if d0 <= trade_date]
    if not sdates:
        print("  Warning: zizeng no share snapshot, skip")
        return
    sd = sdates[-1]
    share_now = snaps[sd]
    share_5ago = snaps[sdates[-6]] if len(sdates) >= 6 else {}
    close_now = {}
    try:
        time.sleep(API_DELAY)
        df_fd = pro.fund_daily(trade_date=sd)
        if df_fd is not None and len(df_fd):
            close_now = dict(zip(df_fd['ts_code'], df_fd['close'].astype(float)))
    except Exception as e:
        print(f"  Warning: zizeng fund_daily failed: {e}")

    sector['scale'] = sector['ts_code'].map(
        lambda c: round(share_now.get(c, 0) * close_now.get(c, 0), 2))
    unresolved = sector[sector['idx_code'].isna()] if len(sector) else sector
    pool = sector[(sector['scale'] >= ZIZENG_MIN_SCALE) & sector['idx_code'].notna()].copy()
    if not len(pool):
        # 板块指增当前为 0 只（2026-09-17 实测）：空态落盘，绝不保留旧宽基数据
        data['zizengETF'] = {
            'trade_date': f"{sd[:4]}-{sd[4:6]}-{sd[6:]}",
            'nav_date': None,
            'items': [],
            'stats': {'total': 0, 'pass5': 0, 'medianYtd': None, 'posYtd': 0, 'validYtd': 0,
                      'candidates': len(cand), 'broad': broad_n,
                      'sectorPool': len(sector), 'unresolved': len(unresolved)},
            'note': ('口径（2026-09-17 用户指令改）：只跟踪行业/主题/策略指数的增强指数型场内 ETF（板块指增），'
                     '宽基指增（沪深300/中证500/中证1000/中证2000/中证A500/上证50/科创/创业板等规模指数）已全部移出，'
                     '指数增强 LOF 非 ETF 亦不计入；'
                     '规模=份额×收盘，入选门槛≥2亿（≥5亿=达标）；超额=复权净值涨幅−跟踪指数涨幅'
                     '（未含指数股息，全收益口径超额会再低1-3点/年），近1月=21个交易日，YTD基准=上年末；'
                     '净值T+1披露；基金名单每周五刷新，新上市的板块指增 ETF 将自动入选'),
        }
        print(f"  zizengETF: 板块指增 0 只（候选 {len(cand)} 只均为宽基，已移出），空态展示")
        return

    # ── 3. 跟踪指数行情（每只指数 1 次）──
    idx_ret = {}
    for ic in sorted(pool['idx_code'].unique()):
        try:
            time.sleep(API_DELAY)
            df = pro.index_daily(ts_code=ic, start_date=nav_start, end_date=trade_date)
            if df is None or not len(df):
                continue
            df = df.sort_values('trade_date')
            closes = list(df['close'].astype(float))
            base = df[df['trade_date'] <= ytd_base]
            r1m = closes[-1] / closes[-22] - 1 if len(closes) >= 22 else None
            rytd = closes[-1] / float(base.iloc[-1]['close']) - 1 if len(base) else None
            idx_ret[ic] = {'r1m': r1m, 'rytd': rytd}
        except Exception as e:
            print(f"  Warning: zizeng index {ic} failed: {e}")

    # ── 4. 逐只基金复权净值（T+1 披露，记录 nav_date）──
    idx_name_map = {r['ts_code']: str(r.get('name') or '') for r in (ib_items if len(sector) else [])}
    items, nav_dates = [], []
    for _, f in pool.iterrows():
        try:
            time.sleep(API_DELAY)
            nav = pro.fund_nav(ts_code=f['ts_code'], start_date=nav_start, end_date=trade_date)
        except Exception as e:
            print(f"  Warning: zizeng nav {f['ts_code']} failed: {e}")
            continue
        if nav is None or not len(nav):
            continue
        nav = nav.sort_values('nav_date')
        adj = list(nav['adj_nav'].astype(float))
        nav_dates.append(str(nav.iloc[-1]['nav_date']))
        base = nav[nav['nav_date'] <= ytd_base]
        r1m = adj[-1] / adj[-22] - 1 if len(adj) >= 22 else None
        rytd = adj[-1] / float(base.iloc[-1]['adj_nav']) - 1 if len(base) else None
        ir = idx_ret.get(f['idx_code']) or {}
        ex1m = round((r1m - ir['r1m']) * 100, 2) if r1m is not None and ir.get('r1m') is not None else None
        exytd = round((rytd - ir['rytd']) * 100, 2) if rytd is not None and ir.get('rytd') is not None else None
        s_now = share_now.get(f['ts_code'])
        s_5 = share_5ago.get(f['ts_code'])
        share5 = round((s_now / s_5 - 1) * 100, 2) if s_now and s_5 else None
        unit_nav = nav.iloc[-1]['unit_nav']
        cl = close_now.get(f['ts_code'])
        prem = round((cl / float(unit_nav) - 1) * 100, 2) if cl and pd.notna(unit_nav) and float(unit_nav) > 0 else None
        fee = round(float(f['m_fee'] or 0) + float(f['c_fee'] or 0), 2)
        items.append({
            'code': f['ts_code'].split('.')[0], 'tsCode': f['ts_code'], 'name': f['name'],
            'idx': idx_name_map.get(f['idx_code']) or ZIZENG_INDEX_NAME.get(f['idx_code'], f['idx_code']),
            'scale': f['scale'], 'fee': fee, 'share5Pct': share5, 'premiumPct': prem,
            'r1m': round(r1m * 100, 2) if r1m is not None else None,
            'i1m': round(ir['r1m'] * 100, 2) if ir.get('r1m') is not None else None,
            'ex1m': ex1m,
            'rytd': round(rytd * 100, 2) if rytd is not None else None,
            'iytd': round(ir['rytd'] * 100, 2) if ir.get('rytd') is not None else None,
            'exytd': exytd, 'list': f.get('list_date'),
        })
    items.sort(key=lambda r: (r['exytd'] is None, -(r['exytd'] or -999)))
    if not items:
        print("  Warning: zizeng items empty, skip")
        return

    valid = [r['exytd'] for r in items if r['exytd'] is not None]
    med = round(sorted(valid)[len(valid) // 2], 2) if valid else None
    data['zizengETF'] = {
        'trade_date': f"{sd[:4]}-{sd[4:6]}-{sd[6:]}",
        'nav_date': f"{max(nav_dates)[:4]}-{max(nav_dates)[4:6]}-{max(nav_dates)[6:]}" if nav_dates else None,
        'items': items,
        'stats': {'total': len(items), 'pass5': sum(1 for r in items if r['scale'] >= 5),
                  'medianYtd': med, 'posYtd': sum(1 for v in valid if v > 0), 'validYtd': len(valid),
                  'candidates': len(cand), 'broad': broad_n,
                  'sectorPool': len(sector), 'unresolved': len(unresolved)},
        'note': ('口径（2026-09-17 用户指令改）：只跟踪行业/主题/策略指数的增强指数型场内 ETF（板块指增），'
                 f"宽基指增已全部移出（本周剔除 {broad_n} 只，宽基关键字或指数名录判定）；"
                 '超额=复权净值涨幅−跟踪指数涨幅（未含指数股息，全收益口径超额会再低1-3点/年）；'
                 '近1月=21个交易日，YTD基准=上年末；规模=份额×收盘（≥5亿=达标）；'
                 '净值T+1披露，折溢价=当日收盘/最新单位净值−1（存在口径时差，仅供参考）；'
                 '基金名单每周五刷新，新上市的板块指增 ETF 将自动入选'),
    }
    print(f"  zizengETF: {len(items)} 只（≥5亿 {data['zizengETF']['stats']['pass5']}），"
          f"YTD超额中位 {med}%，净值日 {data['zizengETF']['nav_date']}")


def main():
    print("=" * 60)
    print("Fund Hunter - Daily Data Update (Batch Mode)")
    print(f"Started at: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print("=" * 60)

    if not TUSHARE_TOKEN:
        print("ERROR: TUSHARE_TOKEN not set in environment!")
        sys.exit(1)

    ts.set_token(TUSHARE_TOKEN)
    pro = ts.pro_api()

    trade_date = get_trade_date(pro)
    print(f"Trade date: {trade_date}")

    data = load_existing_data()

    # ── 0. 我的个股取数池：四只固定 + 上一期第3步动态名单（累计5日常驻规则已废止）──
    apply_funnel_dynamic_universe(data)

    # ── 1. Indices (batch) ──
    print("\n[1/17] Fetching indices (batch)...")
    indices = fetch_indices_batch(pro, trade_date)
    if indices:
        data['indices'] = indices
        for k, v in indices.items():
            print(f"  {v['name']}: {v['value']} ({v['change']:+.2f}%)")

    # ── 2. Stocks (batch) ──
    print("\n[2/17] Fetching stocks (batch)...")
    stocks = fetch_stocks_batch(pro, trade_date)
    if stocks:
        data['stocks'] = stocks
        print(f"  Updated {len(stocks)} stocks")
        for s in stocks[:3]:
            print(f"    {s['name']}: {s['close']} ({s['pctChg']:+.2f}%)")

    # ── 3. ETFs (batch) ──
    print("\n[3/17] Fetching ETFs (batch)...")
    etfs = fetch_etfs_batch(pro, trade_date)
    if etfs:
        data['nationalETF'] = etfs
        print(f"  Updated {len(etfs)} ETFs")
        for e in etfs[:3]:
            print(f"    {e['name']}: {e['close']} ({e['changePct']:+.2f}%)")

    # ── 4. My ETF account (fund_daily, batch) ──
    print("\n[4/17] Fetching my ETF account (fund_daily, batch)...")
    my_etfs = fetch_my_etfs(pro, trade_date)
    if my_etfs:
        data['myETF'] = my_etfs
        print(f"  Updated {len(my_etfs)} my ETFs")
        for e in my_etfs[:3]:
            print(f"    {e['name']}: {e['close']} ({e['changePct']:+.2f}%)")

    # ── 4b. 备选 ETF 池（纯展示，不进信号/预警）──
    alt_etfs = fetch_my_etfs(pro, trade_date, MY_ETFS_ALT)
    if alt_etfs:
        data['myETFAlt'] = alt_etfs
        print(f"  Updated {len(alt_etfs)} alt ETFs（备选池）")

    # ── 5. Announcements + holdingsNews (全量覆盖旧手工数据) ──
    print("\n[5/17] Fetching announcements & building holdingsNews...")
    anns_map = fetch_announcements(pro, trade_date)
    data['holdingsNews'] = build_holdings_news(anns_map, trade_date)
    data['fixedAnnouncementAlerts'] = build_fixed_announcement_alerts(data['holdingsNews'])
    total_anns = sum(len(e['items']) for e in data['holdingsNews'])
    print(f"  Built {len(data['holdingsNews'])} holdingsNews entries, {total_anns} announcements")

    # ── 6. Mainforce flow ──
    print("\n[6/17] Fetching mainforce flow...")
    inflow, outflow = fetch_mainforce_flow(pro, trade_date)
    if inflow:
        data['mainforce_inflow_top10'] = inflow
        print(f"  Inflow #1: {inflow[0]['name']} {inflow[0]['amount']}")
    if outflow:
        data['mainforce_outflow_top10'] = outflow
        print(f"  Outflow #1: {outflow[0]['name']} {outflow[0]['amount']}")

    # ── 7. Hot fund NAVs：已停用并删除字段（2026-10-01 死字段清理：hotFundNavs 前端无渲染消费，
    #        fetch_hot_fund_navs 函数体一并删除，省 fund_nav 逐只调用/日）──

    # ── 7b. 全市场公开净值基金盈亏分布（单批次；断源沿用最近完整统计）──
    try:
        from fund_profit_breadth import update_fund_profit_breadth
        breadth = update_fund_profit_breadth(trade_date, data)
        print(f"  fundProfitBreadth: {breadth['counts']['profit']['count']} 盈利 / "
              f"{breadth['counts']['loss']['count']} 亏损，主披露日 {breadth['primaryDate']}")
    except Exception as e:
        print(f"  Warning: fundProfitBreadth failed (keep old): {e}")

    # ── 8. National ETF watch (宽基ETF份额监控) ──
    print("\n[8/17] Fetching national ETF watch (fund_share)...")
    etf_watch = fetch_national_etf_watch(pro, trade_date, data.get('nationalETFWatch'))
    if etf_watch:
        data['nationalETFWatch'] = etf_watch
        t = etf_watch['total']
        print(f"  {len(etf_watch['items'])} ETFs as of {etf_watch['trade_date']}, "
              f"total netFlow {t['netFlow']:+.2f}亿, 5d {t['netFlow5d']:+.2f}亿")

    # ── 9. Bond yields + liquidity commentary (东方财富) ──
    print("\n[9/17] Fetching bond yields & liquidity commentary (eastmoney)...")
    fetch_bond_yields(trade_date, data)

    # ── 10. North/South bound ──
    print("\n[10/17] Fetching north/south bound...")
    north, south = fetch_north_south(pro, trade_date)
    if north:
        data['northbound'] = north
        print(f"  Northbound: {north['today']}亿")
    if south:
        data['southbound'] = south
        print(f"  Southbound: {south['today']}亿")

    # ── 10b. 两融汇总 + A/H 卖空监测（同一既有 nightly；失败分市场保留 last-good）──
    fetch_margin_summary(pro, trade_date, data)
    # 六张旧卡已下线：移除专属静态残留；月末 CCASS snapshots 与共享北/南数据不动。
    for removed_key in ('southbound_concentration_top10', 'foreign_concentration_top10',
                        'top10_foreign', 'foreignInstitution_top10'):
        data.pop(removed_key, None)
        data.setdefault('dataSources', {}).pop(removed_key, None)
    try:
        from short_selling import update_short_selling_monitor
        update_short_selling_monitor(trade_date, data)
    except Exception as e:
        print(f"  Warning: shortSellingMonitor failed (keep old): {e}")
    # fetch_leverage_concentration 已停用（2026-10-01 用户指令）：杠杆资金控盘集中度TOP10 卡下线，
    # 该函数只喂那张卡，停用省 3 次 Tushare 调用/日（margin_detail+daily_basic+stock_basic）。
    # 函数体保留未删；fund_data.json 存量 leverage_concentration_top10 静态残留无害（前端不再渲染）。

    # ── 10c. CCASS 外资托管持股月末快照（HKEX SDW；月底/月初双触发，SDW 失败只标缺失不断流）──
    try:
        fetch_ccass_foreign(pro, trade_date, data)
    except Exception as e:
        print(f"  Warning: ccassForeign failed (keep old): {e}")

    # ── 10d. 外资机构权益披露增减仓（披露易 DI 大股东申报；每日增量，失败只标缺失不断流）──
    try:
        fetch_di_foreign(pro, trade_date, data)
    except Exception as e:
        print(f"  Warning: diForeign failed (keep old): {e}")

    # ── 11. Sector index commentary (细分指数每日点评) ──
    print("\n[11/17] Fetching sector index commentary...")
    # 涨跌停信号卡已废弃：不再生成 keySignals，并删除存量字段
    data.pop('keySignals', None)
    commentary = fetch_sector_commentary(pro, trade_date)
    if commentary:
        data['sectorCommentary'] = commentary
        print(f"  Built {len(commentary)} sector commentaries")
        for c in commentary[:3]:
            print(f"    {c['name']}: {c['pctChg']:+.2f}% - {c['comment']}")

    # ── 12. Sector watch: 扫描榜(仅信号) + 底部资金积聚 (Tushare 历史沉淀) ──
    print("\n[12/17] Building sector watch (scan + bottom accumulation)...")
    watch_ctx = fetch_sector_watch(pro, trade_date, data)
    data.pop('conceptHot', None)  # 主题概念领涨栏目已下线，清除存量字段

    # ── 13. ECI 六维分每日真算 + 强势一级行业子板块精选 ──
    print("\n[13/17] Rebuilding ECI from sector history + picking subsectors...")
    fetch_eci_daily(pro, trade_date, data, watch_ctx)
    apply_dual_confirm(data)   # C. 资金积聚×ECI前10 双确认（纯展示层联动）

    # ── 14. 融资余额突变预警（持仓+观察股） ──
    print("\n[14/17] Building margin watch (融资融券)...")
    fetch_margin_watch(pro, trade_date, data)

    # ── 15. 三档净流入（近5/10/20日 + 资金节奏，sector_history 缓存计算） ──
    print("\n[15/17] Building sector flows (3-tier net inflow)...")
    build_sector_flows(data)
    build_actionable_sectors(data)   # D. 能投板块短名单（bottomWatch×ECI×资金节奏×扫描榜）
    build_eci_quadrant(data)         # 行业景气四象限（X=ECI 当前值，Y=较上月同口径变化）

    # ── 16. VCP 板块-龙头共振监测（增量维护 vcp_cache） ──
    print("\n[16/17] Building VCP watch (板块-龙头共振)...")
    fetch_vcp_watch(pro, trade_date, data)

    # ── 16b. 个股级形态精扫（六指数池，日线+周线双级别，VCP/杯柄/平台/旗形多形态）──
    print("\n[16b/17] Building stock-level pattern scan (vcpStocks)...")
    _today_map = watch_ctx[3] if watch_ctx else {}
    fetch_vcp_stocks(pro, trade_date, data, _today_map)

    # ── 16b2. 个股半年对抗统计（持仓+观察股 vs 上证综指/所属行业板块）──
    print("\n[16b2/17] Building stock RS battle stats (stockRS)...")
    try:
        fetch_stock_rs(pro, trade_date, data)
    except Exception as e:
        print(f"  Warning: stockRS failed: {e}")

    # ── 16c. 总览并联双轴（趋势轴∥短线轴）+ 宽基趋势/VCP + 第4步排雷 ──
    print("\n[16c/17] Building dual axes (trend/short) + broad watch + mine watch...")
    try:
        build_broad_watch(pro, trade_date, data)
    except Exception as e:
        print(f"  Warning: broadWatch failed: {e}")

    try:
        build_dual_axes(pro, trade_date, data, _today_map)
    except Exception as e:
        print(f"  Warning: dualAxes failed: {e}")
    try:
        build_mine_watch(pro, trade_date, data)
    except Exception as e:
        print(f"  Warning: mineWatch failed: {e}")

    # ── 17. 宽基升级：份额雷达 + 板块轮动 + 宽基波动率 + 短评 ──
    print("\n[17/17] Building national team upgrade (share radar / rotation / est / vol)...")
    fetch_nt_upgrade(pro, trade_date, data)

    # ── 17b. 指增 ETF 跟踪（宽基栏目第六卡；份额复用 nt 快照）──
    try:
        build_zizeng_etf(pro, trade_date, data)
    except Exception as e:
        print(f"  Warning: zizengETF failed: {e}")

    # ── 17c. BOLL99·RSI 六宽基状态机 + 做多窗口判定 ──
    try:
        build_broad_osc(data)
    except Exception as e:
        print(f"  Warning: broadOsc failed: {e}")
    # RSI6数据链失败必须锁门，绝不沿用存量active。
    data['broadObservation'] = {
        'active': False, 'label': '当周动态RSI6进入20以下区域',
        'tradeDate': _effective_batch_trade_date(trade_date, data),
        'requiredCount': OBSERVATION_MIN_QUALIFIED, 'qualifiedCount': 0,
        'qualifiedIndices': [], 'items': [],
        'reason': '本批RSI6数据链尚未完成，锁门',
        'note': '缺数/失败不沿用存量active；当周动态值必须新鲜且≤20才触发。'}
    try:
        build_broad_observation(pro, trade_date, data)
    except Exception as e:
        data['broadObservation']['reason'] = f'本批RSI6数据链失败，锁门：{str(e)[:240]}'
        print(f"  Warning: broadObservation failed (locked): {e}")
    try:
        build_long_window(data)
        data['nationalTeamComment'] = _build_nt_comment(data)
    except Exception as e:
        print(f"  Warning: longWindow/finalComment failed: {e}")
    # 任务116高股息在本批RSI6证据之后独立构建；任何异常清旧，超跌估值仍走原模块。
    try:
        build_index_dividend_watch(pro, trade_date, data)
    except Exception as e:
        data['dividendWatch'] = _index_dividend_base(
            _effective_batch_trade_date(trade_date, data), data,
            snapshot_status='missing', snapshot_error=f'本批高股息计算异常：{str(e)[:240]}')
        print(f'  Warning: indexDividendWatch failed (locked and cleared): {e}')
    try:
        build_oversold_value_directions(pro, trade_date, data)
    except Exception as e:
        previous_values = data.get('oversoldValueDirections') or {}
        data['oversoldValueDirections'] = {
            **previous_values, 'visible': _oversold_value_extreme_active(data),
            'valuationStatus': 'missing', 'industries': [], 'concepts': [],
            'counts': {'industryCount': 0, 'conceptCount': 0, 'directionCount': 0,
                       'leaderCount': 0, 'evaluatedGroupCount': 0, 'rsiInsufficientGroupCount': 0,
                       'insufficientCoverageGroupCount': 0, 'highValuationGroupCount': 0},
            'reasons': [f'本批RSI6超跌方向计算异常，清空旧名单：{str(e)[:240]}'], 'coverage': {},
        }
        print(f"  Warning: oversoldValueDirections failed (locked): {e}")

    # ── 17c2. 板块聪明钱超额榜（45只主动基金×12板块；每晚净值增量45次，周五+份额周更）──
    try:
        fetch_sector_smart_money(pro, trade_date, data)
    except Exception as e:
        print(f"  Warning: sectorSmartMoney failed: {e}")

    # ── 17c3. 板块每日涨幅轮动榜（sector_history 零新增调用；🔥过热因子供漏斗第2步降权）──
    try:
        update_em_board_snapshot(trade_date)   # 东财第二口径当日快照（失败优雅跳过，Actions 积累）
    except Exception as e:
        print(f"  Warning: emBoardSnapshot failed: {e}")
    try:
        build_sector_rotation(data)
    except Exception as e:
        print(f"  Warning: sectorRotation failed: {e}")
    try:
        build_sector_crowding(data)
    except Exception as e:
        print(f"  Warning: sectorCrowding failed: {e}")

    # ── 17d. 总览五步漏斗结论汇总（2026-09-27 改版第二波，纯汇总零新增调用）──
    try:
        build_funnel(data)
    except Exception as e:
        print(f"  Warning: funnel failed: {e}")
    else:
        # 资金统一榜只挂载本批已经生成的证据；不在此处新增任何数据请求。
        attach_sector_flow_evidence(data)

    # ── 17d2. 第三步筹码集中度影子评分：只试行同层排序，资格/经典分/排雷不变 ──
    try:
        from chip_shadow import update_chip_shadow
        update_chip_shadow(pro, data, (data.get('funnel') or {}).get('trade_date') or trade_date,
                           classic_sort_key=_pattern_classic_sort_key,
                           track_rank={'reson': 0, 'cherry': 1, 'reserve': 2})
    except Exception as e:
        print(f"  Warning: chipShadow failed (keep admission and previous evidence): {e}")

    # ── 17e. 第3步本轮入选收益 + 我的个股最终动态名单（退出股同步清除下游残留）──
    update_step3_history(data, pro=pro)
    sync_funnel_stock_membership(pro, trade_date, data)

    # ── Metadata ──
    # updateTime 以数据实际最新日期为准（盘中/早间运行时各板块数据仍是前一交易日）
    actual_date = (data.get('sectorFlows') or {}).get('trade_date') or \
        f"{trade_date[:4]}-{trade_date[4:6]}-{trade_date[6:]}"
    data['updateTime'] = f"{actual_date} 收盘 (Tushare自动)"

    # 本周资金监测标签：最新数据日所在交易周的周一~周五（动态计算，修复静态残留）
    _dt = datetime.strptime(actual_date, '%Y-%m-%d')
    _mon = _dt - timedelta(days=_dt.weekday())
    _fri = _mon + timedelta(days=4)
    data['week'] = f"{_mon:%Y.%m.%d} - {_fri:%m.%d}"

    # sectorPeriod（近4周主力累计）：最新数据日往前 20 个交易日的窗口（同为静态残留修复）
    try:
        _cal_start = (_dt - timedelta(days=45)).strftime('%Y%m%d')
        _cal = pro.trade_cal(exchange='SSE', start_date=_cal_start,
                             end_date=actual_date.replace('-', ''), is_open='1')
        _open_days = sorted(_cal['cal_date'].tolist())[-20:]
        if len(_open_days) >= 2:
            _p0 = f"{_open_days[0][:4]}.{_open_days[0][4:6]}.{_open_days[0][6:]}"
            _p1 = f"{_open_days[-1][:4]}.{_open_days[-1][4:6]}.{_open_days[-1][6:]}"
            data['sectorPeriod'] = f"{_p0}~{_p1} (近4周主力累计)"
    except Exception as e:
        print(f"  Warning: sectorPeriod compute failed, keep existing: {e}")

    # 大盘状态：最新数据日=今天 → 正常交易；否则明示数据截至日期（周末/节假日）
    if actual_date == datetime.now().strftime('%Y-%m-%d'):
        data['marketStatus'] = '正常交易'
    else:
        data['marketStatus'] = f"数据至 {actual_date[5:7]}月{actual_date[8:10]}日 收盘"

    # ── 集合竞价深蹲统计：读取当日盘后缓存；本步保存后由独立采集器抓当天逐笔 ──
    try:
        from auction_watch import enrich_fund_data, load_cache, save_cache
        auction_cache = load_cache()
        enrich_fund_data(data, auction_cache)
        save_cache(auction_cache)  # 保存晚间最终名单，离开后才真正结束连续累计周期。
    except Exception as e:
        print(f"  Warning: auctionWatch enrichment failed: {e}")

    # ── Save ──
    print(f"\n[Saving] {OUTPUT_PATH}")
    os.makedirs(os.path.dirname(OUTPUT_PATH), exist_ok=True)
    with open(OUTPUT_PATH, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

    # Also save to src/data/
    src_path = OUTPUT_PATH.replace('public/', 'src/data/')
    if 'public/' in OUTPUT_PATH:
        os.makedirs(os.path.dirname(src_path), exist_ok=True)
        with open(src_path, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        print(f"[Saving] {src_path}")

    print("\n" + "=" * 60)
    print("SUCCESS!")
    print("=" * 60)


if __name__ == '__main__':
    main()
