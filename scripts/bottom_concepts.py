#!/usr/bin/env python3
"""大概念底部资金积聚：真实THS概念成分 → 每日资金/收益/成交额聚合。

与行业积聚共用30/60日阈值，但分开排名、分开披露历史覆盖。概念成分可重叠，
资金按各概念真实成分分别汇总，绝不把所属行业资金直接复制到概念。
"""

from datetime import datetime, timedelta


# 在既有15个形态概念、拥挤度独立宇宙之外，补充用户关注的大消费/农业及主要赛道。
# 只加入能由ths_index真实解析、ths_member真实取得成分的名称；匹配不到就如实跳过。
BOTTOM_CONCEPT_EXTRA_NAMES = [
    '预制菜', '猪肉', '乡村振兴', '农业种植', '乳业',
    '白酒概念', '医疗器械概念', 'CRO概念', '养老概念',
    '储能', '机器人概念', '信创', '军工信息化', '稀土永磁',
    '央企国企改革', '锂电池概念', '汽车电子', '数据要素', '算力租赁',
]


def ensure_bottom_concept_members(pro, trade_date):
    """返回 {展示名: [真实A股代码]}；修复旧海外/停更代码并保留来源审计。

    不改concepts/concepts_done/leaders等既有形态监测字段，避免扩大原15概念形态池。
    原15个展示概念优先复用oversold_concept_members已核验的活跃A股指数；其余概念
    仍按ths_index真实解析。所有成分统一过滤非A股并去重，海外指数不得贡献A股资金。
    """
    import vcp_preview as vcp
    from oversold_concept_members import (MIN_CONCEPT_MEMBERS, OVERSOLD_CONCEPT_SOURCES,
                                          ensure_oversold_concept_members, is_real_a_share_code)

    c = vcp.load_cache()
    if not c.get('ths_index'):
        df = vcp.api(pro, 'ths_index')
        c['ths_index'] = {r['name']: r['ts_code'] for _, r in df.iterrows()}
        vcp.save_cache(c)
    index_names = c.get('ths_index') or {}
    members_cache = c.setdefault('ths_members', {})
    core_names = {x.get('name') for x in c.get('concepts') or []}
    repair_names = core_names & set(OVERSOLD_CONCEPT_SOURCES)
    repaired, repair_errors = ensure_oversold_concept_members(
        pro, trade_date, c, save_cache=vcp.save_cache, names=repair_names)
    c['oversoldConceptMembers'] = repaired
    c['oversoldConceptMemberErrors'] = repair_errors

    # 展示名不变，但底层指数必须是有真实A股成分的活跃代码；旧代码留作审计。
    specs = []
    used_codes = set()
    for concept in c.get('concepts') or []:
        name, legacy_code = concept.get('name'), concept.get('code')
        record = repaired.get(name) or {}
        code = record.get('code') or legacy_code
        if record.get('members'):
            members_cache[code] = list(record['members'])
        if name and code and code not in used_codes:
            specs.append({'name': name, 'code': code,
                          'indexName': record.get('indexName') or concept.get('name'),
                          'legacyCode': legacy_code if legacy_code != code else None,
                          'memberSource': record.get('source'),
                          'memberAsOf': record.get('asOf')})
            used_codes.add(code)
    source_names = list(vcp.CONCEPT_HEAT_UNIVERSE_NAMES) + BOTTOM_CONCEPT_EXTRA_NAMES
    for name in source_names:
        code = index_names.get(name)
        if not code or code in used_codes:
            continue
        specs.append({'name': name, 'code': code, 'indexName': name})
        used_codes.add(code)

    managed_codes = {x.get('code') for x in c.get('concepts') or []}
    last_refresh = str(c.get('bottom_concept_members_date') or '')
    stale = False
    if last_refresh:
        try:
            stale = (datetime.strptime(trade_date, '%Y%m%d')
                     - datetime.strptime(last_refresh, '%Y%m%d')).days > 10
        except ValueError:
            stale = True
    friday_refresh = datetime.strptime(trade_date, '%Y%m%d').weekday() == 4
    loaded, failed = 0, list(repair_errors)
    a_members_by_code = {}
    for i, spec in enumerate(specs, 1):
        code = spec['code']
        # 原15个由fetch_vcp_watch周五刷新；补充池在周五或超过10天时刷新。
        need = code not in members_cache or (
            code not in managed_codes and not spec.get('memberSource') and (friday_refresh or stale))
        if need:
            try:
                df = vcp.api(pro, 'ths_member', ts_code=code)
                members_cache[code] = [r['con_code'] for _, r in df.iterrows()]
            except Exception as exc:
                failed.append(spec['name'])
                print(f"  bottomConcept member {spec['name']} failed: {str(exc)[:100]}")
        raw_members = members_cache.get(code) or []
        a_members = sorted({str(x).upper() for x in raw_members if is_real_a_share_code(x)})
        a_members_by_code[code] = a_members
        spec['memberCount'] = len(a_members)
        if len(a_members) >= MIN_CONCEPT_MEMBERS:
            loaded += 1
        if i % 10 == 0:
            vcp.save_cache(c)
            print(f'  bottomConcept members {i}/{len(specs)}')
    c['bottom_concepts'] = specs
    c['bottom_concept_members_date'] = trade_date
    vcp.save_cache(c)
    out = {s['name']: a_members_by_code.get(s['code']) or []
           for s in specs if len(a_members_by_code.get(s['code']) or []) >= MIN_CONCEPT_MEMBERS}
    print(f'  bottomConcept universe: {len(out)}/{len(specs)} groups with verified A-share members'
          + (f'；member failures: {"、".join(failed[:5])}' if failed else ''))
    return out


def _concept_map(concept_members):
    out = {}
    for name, codes in (concept_members or {}).items():
        for code in codes:
            out.setdefault(code, []).append(name)
    return out


def cached_stock_concepts(cache):
    """从真实THS缓存还原 {A股代码:[概念...]}；一股多概念完整保留，供漏斗联动。"""
    from oversold_concept_members import is_real_a_share_code

    members = cache.get('ths_members') or {}
    out = {}
    for spec in cache.get('bottom_concepts') or []:
        name, index_code = spec.get('name'), spec.get('code')
        if not name or not index_code:
            continue
        for raw_code in members.get(index_code) or []:
            stock_code = str(raw_code or '').upper()
            if is_real_a_share_code(stock_code):
                out.setdefault(stock_code, []).append(name)
    return {code: list(dict.fromkeys(names)) for code, names in out.items()}


def aggregate_concept_frames(mf, dl, concept_members):
    """把当日全市场moneyflow/daily帧聚合为 {概念:{net,ret,amt}}。"""
    code_map = _concept_map(concept_members)
    if not code_map:
        return {}
    mf = mf.copy()
    mf['concept'] = mf['ts_code'].map(code_map)
    mf = mf.dropna(subset=['concept']).explode('concept')
    g = mf.groupby('concept')['net_mf_amount'].sum() / 1e4  # 万元→亿
    concepts = {name: {'net': round(float(v), 2), 'ret': 0.0, 'amt': 0.0}
                for name, v in g.items()}
    if dl is not None and len(dl) > 0:
        dl = dl.copy()
        dl['concept'] = dl['ts_code'].map(code_map)
        valid = dl.dropna(subset=['concept']).explode('concept')
        rg = valid.groupby('concept')['pct_chg'].mean()
        ag = valid.groupby('concept')['amount'].sum() / 1e5  # 千元→亿
        for name in set(rg.index) | set(ag.index):
            concepts.setdefault(name, {'net': 0.0, 'ret': 0.0, 'amt': 0.0})
            if name in rg.index:
                concepts[name]['ret'] = round(float(rg[name]), 2)
            if name in ag.index:
                concepts[name]['amt'] = round(float(ag[name]), 2)
    return concepts


def concept_stock_lists(mf, dl, concept_members, name_map):
    """当日概念内个股资金榜，结构与既有today_map行业榜完全一致。"""
    code_map = _concept_map(concept_members)
    if not code_map:
        return {}
    pct_map = {}
    if dl is not None and len(dl) > 0:
        pct_map = dict(zip(dl['ts_code'], dl['pct_chg']))
    mf = mf.copy()
    mf['concept'] = mf['ts_code'].map(code_map)
    mf = mf.dropna(subset=['concept']).explode('concept')
    mf = mf.sort_values('net_mf_amount', ascending=False)
    out = {}
    for _, r in mf.iterrows():
        out.setdefault(r['concept'], []).append({
            'name': name_map.get(r['ts_code'], r['ts_code']),
            'code': r['ts_code'],
            'net': round(float(r['net_mf_amount']) / 1e4, 2),
            'pct': round(float(pct_map.get(r['ts_code'], 0.0)), 2),
        })
    return out


def concept_history_series(hist, name):
    rows = []
    for day in sorted(hist.get('days') or {}):
        record = ((hist['days'][day].get('concepts') or {}).get(name))
        if record is not None:
            rows.append((day, record.get('net', 0.0), record.get('ret', 0.0),
                         record.get('amt', 0.0)))
    return rows


def build_concept_bottom_watch(hist, pro, trade_date, today_map, leader_picker,
                               tiers=(30, 60), min_days=40, tier_min_rows=None,
                               pos_ratio=0.5, price_pos_max=0.4,
                               scale_pct=0.005, leader_groups=4, max_items=8):
    """与行业build_bottom_watch同规则；历史不足不判定，不用0补齐。"""
    tier_min_rows = tier_min_rows or {30: 25, 60: 50}
    names = set()
    concept_days = set()
    for day, payload in (hist.get('days') or {}).items():
        concepts = payload.get('concepts') or {}
        if concepts:
            concept_days.add(day)
            names.update(concepts)
    latest = max(concept_days) if concept_days else trade_date
    result = {
        'trade_date': f'{latest[:4]}-{latest[4:6]}-{latest[6:]}',
        'days': len(concept_days), 'windows': list(tiers), 'items': [],
        'counts': {'both': 0, 'd30': 0, 'd60': 0},
        'thresholds': {'posRatio': int(pos_ratio * 100),
                       'pricePos': int(price_pos_max * 100),
                       'scalePct': scale_pct * 100, 'inflow5d': '仍为正'},
    }
    if len(concept_days) < min_days:
        result['note'] = (f'大概念历史积累中（{len(concept_days)}/{min_days}个交易日），'
                          '达到最低样本后才开始判定')
        return result
    items = []
    for name in sorted(names):
        rows = concept_history_series(hist, name)
        if len(rows) < tier_min_rows[min(tiers)]:
            continue
        inflow5 = sum(r[1] for r in rows[-5:])
        level, curve = 1.0, []
        for row in rows:
            level *= 1 + row[2] / 100.0
            curve.append(level)
        lo, hi = min(curve), max(curve)
        price_position = (curve[-1] - lo) / (hi - lo) if hi > lo else 0.5
        hit, stat = {}, {}
        for window in tiers:
            if len(rows) < tier_min_rows[window]:
                hit[window] = False
                continue
            win = rows[-window:]
            nets = [r[1] for r in win]
            inflow = sum(nets)
            amount = sum(r[3] for r in win)
            positive_ratio = sum(1 for x in nets if x > 0) / len(nets)
            stat[window] = (round(inflow, 2), round(positive_ratio * 100, 1))
            hit[window] = (inflow > 0 and inflow >= amount * scale_pct
                           and positive_ratio >= pos_ratio
                           and price_position < price_pos_max and inflow5 > 0)
        if not any(hit.get(w) for w in tiers):
            continue
        in30, pr30 = stat.get(30, (0.0, 0.0))
        in60, pr60 = stat.get(60, (0.0, 0.0))
        items.append({
            'sector': name, 'sectorType': '概念',
            'hit30': bool(hit.get(30)), 'hit60': bool(hit.get(60)),
            'both': bool(hit.get(30) and hit.get(60)),
            'inflow30d': in30, 'inflow60d': in60,
            'positiveRatio30': pr30, 'positiveRatio60': pr60,
            'inflow5d': round(inflow5, 2),
            'pricePosition': round(price_position, 3),
        })
    if not items:
        result['summary'] = '大概念暂无符合30/60日底部资金积聚条件的方向。'
        return result
    count = len(items)
    key_inflow = lambda x: x['inflow60d'] if x['hit60'] else x['inflow30d']
    key_ratio = lambda x: x['positiveRatio60'] if x['hit60'] else x['positiveRatio30']
    by_inflow = sorted(items, key=key_inflow, reverse=True)
    rank = {id(it): (count - 1 - i) / (count - 1) if count > 1 else 0.5
            for i, it in enumerate(by_inflow)}
    for item in items:
        item['score'] = round(key_ratio(item) / 100 * 40 + rank[id(item)] * 40
                              + (1 - item['pricePosition']) * 20
                              + (30 if item['both'] else 0), 1)
    items.sort(key=lambda x: (-x['both'], -x['score']))
    items = items[:max_items]
    result['counts'] = {
        'both': sum(1 for x in items if x['both']),
        'd30': sum(1 for x in items if x['hit30'] and not x['hit60']),
        'd60': sum(1 for x in items if x['hit60'] and not x['hit30']),
    }
    for item in items[:leader_groups]:
        item['leaders'], item['leaderVia'] = leader_picker(
            pro, trade_date, item['sector'], today_map)
    both = [x['sector'] for x in items if x['both']]
    only30 = [x['sector'] for x in items if x['hit30'] and not x['hit60']]
    only60 = [x['sector'] for x in items if x['hit60'] and not x['hit30']]
    parts = []
    if both:
        parts.append('🔥双档共振：' + '、'.join(both[:4]))
    if only30:
        parts.append('30日档：' + '、'.join(only30[:4]))
    if only60:
        parts.append('60日档：' + '、'.join(only60[:4]))
    result['items'] = items
    result['summary'] = f"大概念{len(items)}个——" + '；'.join(parts) + '。'
    return result


def merge_bottom_watch(industry, concept, concept_universe=0):
    """保留原items字段供漏斗消费，行业在前、概念在后；前端再按类型分榜。"""
    result = dict(industry or {})
    industry_items = []
    for item in (industry or {}).get('items') or []:
        industry_items.append({**item, 'sectorType': '行业'})
    concept_items = list((concept or {}).get('items') or [])
    result['items'] = industry_items + concept_items
    ic = (industry or {}).get('counts') or {}
    cc = (concept or {}).get('counts') or {}
    result['counts'] = {k: int(ic.get(k, 0)) + int(cc.get(k, 0))
                        for k in ('both', 'd30', 'd60')}
    result['countsByType'] = {
        '行业': {k: int(ic.get(k, 0)) for k in ('both', 'd30', 'd60')},
        '概念': {k: int(cc.get(k, 0)) for k in ('both', 'd30', 'd60')},
    }
    result['coverage'] = {
        'industryDays': int((industry or {}).get('days') or 0),
        'conceptDays': int((concept or {}).get('days') or 0),
        'conceptUniverse': int(concept_universe or 0),
    }
    summaries = []
    if industry_items:
        summaries.append(f"行业{len(industry_items)}个")
    if concept_items:
        summaries.append(f"大概念{len(concept_items)}个")
    details = []
    for label, block in (('行业', industry), ('大概念', concept)):
        items = (block or {}).get('items') or []
        if not items:
            continue
        both = [x['sector'] for x in items if x.get('both')]
        only30 = [x['sector'] for x in items if x.get('hit30') and not x.get('hit60')]
        only60 = [x['sector'] for x in items if x.get('hit60') and not x.get('hit30')]
        part = []
        if both:
            part.append('双档共振=' + '、'.join(both[:3]))
        if only30:
            part.append('30日=' + '、'.join(only30[:3]))
        if only60:
            part.append('60日=' + '、'.join(only60[:3]))
        details.append(label + '：' + '；'.join(part))
    if summaries:
        result['summary'] = ('底部资金积聚：' + '、'.join(summaries) + '。'
                             + '｜'.join(details)
                             + '。行业与大概念分别判定、分别排名；概念按真实成分汇总。')
    else:
        result['summary'] = '当前行业与大概念均无符合条件的底部资金积聚信号。'
    notes = [x.get('note') for x in (industry, concept) if x and x.get('note')]
    if notes:
        result['note'] = '；'.join(notes)
    elif result.get('note'):
        result.pop('note', None)
    dates = [x.get('trade_date') for x in (industry, concept) if x and x.get('trade_date')]
    if dates:
        result['trade_date'] = max(dates)
    return result
