// 五步漏斗结论全部由既有数据块派生；不新增取数，不硬配不确定的行业 ETF。
export const SECTOR_ETF_MAP: Record<string, { code: string; name: string }> = {
  煤炭: { code: '515220', name: '煤炭ETF' },
  券商: { code: '512000', name: '券商ETF' },
  证券: { code: '512000', name: '券商ETF' },
  医药: { code: '512010', name: '医药ETF' },
  医药生物: { code: '512010', name: '医药ETF' },
  军工: { code: '512660', name: '军工ETF' },
  国防军工: { code: '512660', name: '军工ETF' },
  银行: { code: '512800', name: '银行ETF' },
  酒: { code: '512690', name: '酒ETF' },
  白酒: { code: '512690', name: '酒ETF' },
  半导体: { code: '512480', name: '半导体ETF' },
};

const shortNames = (names: string[], max = 3) =>
  names.length > max ? `${names.slice(0, max).join('、')}等${names.length}项` : names.join('、');

// 任务104：三条件缺一不可；观察窗、普通open或旧名单都不能触发本模块。
export const extremeReboundActive = (data: any) => !!(
  data.longWindow?.window === 'open'
  && data.longWindow?.windowType === 'extreme_rebound'
  && data.longWindow?.extremeRebound?.active === true
);

export const oversoldValueDirectionsText = (data: any) => {
  const block = data.oversoldValueDirections;
  if (!extremeReboundActive(data) || !block?.visible) return '';
  const groupsText = (groups: any[]) => {
    const ranked = groups.filter((g) => g.compositeHistoryPct != null);
    if (!ranked.length) return '当前快照、覆盖率或历史样本不足，暂无可排组';
    return ranked.slice(0, 8).map((g) =>
      `${g.name}[综合${g.compositeHistoryPct}%·PE/PB ${g.peHistoryPct ?? '—'}%/${g.pbHistoryPct ?? '—'}%${g.valuationRankBasis === 'single' ? '·单指标' : ''}]`
    ).join('、');
  };
  const insufficient = block.counts?.insufficientHistoryGroupCount || 0;
  const coverage = block.counts?.insufficientCoverageGroupCount || 0;
  const suffix = `${insufficient ? `｜${insufficient}组历史样本不足` : ''}${coverage ? `｜${coverage}组覆盖不足` : ''}`;
  if (!(block.counts?.directionCount > 0)) {
    return `板块自身历史估值（PE/PB分位低→高）：${(block.reasons || ['暂无可复算方向']).join('；')}｜估值仅参考，非操作买卖建议`;
  }
  return `板块估值（PE/PB自身历史分位低→高，非横截面）｜行业：${groupsText(block.industries || [])}｜大概念：${groupsText(block.concepts || [])}${suffix}｜现行成分回溯非PIT、有生存者偏差；估值仅参考，非操作买卖建议`;
};

export const dividendDefenseText = (data: any) => {
  const boards = (data.dividendWatch?.indexBoards || []).filter((board: any) => board.open);
  if (!boards.length) return '';
  const parts = boards.map((board: any) => {
    const leaders = (board.items || []).slice(0, 3).map((r: any) => `${r.name}${r.dvTtm}%`).join('、') || '暂无有效正股息率项';
    return `${board.indexName}周RSI6=${board.weeklyRsi6 ?? '—'}（${board.asOf || '日期缺失'}）实际${board.count || 0}只：${leaders}`;
  });
  return `逐指数高股息防御（严格RSI6<20，20整不触发）｜${parts.join('｜')}｜仅本指数成分正股息率降序前10，不足10不凑数；高股息≠安全/买点`;
};

const oversoldWait = (items: any[]) => {
  const pending = [
    items.some((r) => (r.rsi ?? 100) < 20) ? 'RSI回20上方' : '',
    items.some((r) => (r.distLower ?? 0) < 0) ? '收回下轨' : '',
    items.some((r) => !r.lowVol) ? '地量' : '',
  ].filter(Boolean);
  return pending.length > 0 ? `待${pending.join('+')}` : '待日线确认';
};

export const sectorEtfFor = (sector: string) => SECTOR_ETF_MAP[sector];

const sectorRef = (sector: string) => {
  const etf = sectorEtfFor(sector);
  return `${sector}${etf ? `→${etf.code}` : ''}`;
};

export const broadOscFor = (data: any, indexCode: string) =>
  (data.broadOsc?.items || []).find((r: any) => r.indexCode === indexCode);

function windowConclusion(data: any) {
  const lw = data.longWindow || {};
  const observation = data.broadObservation;
  const openBasis = lw.standardOpenBasis === 'valuation_pattern' ? '·低估值+形态'
    : lw.standardOpenBasis === 'valuation_selling_exhaustion' ? '·低估值+抛售衰竭'
    : lw.standardOpenBasis === 'boll_reversal' ? '·完整抄底' : '';
  const windowLabel = lw.windowType === 'extreme_rebound'
    ? '当周动态RSI6进入20以下区域·极端修复临时窗（周内会变化）'
    : lw.window === 'open' ? `开窗${openBasis}` : lw.window === 'closed' ? '关窗' : '半窗';
  const water = [
    lw.temp ? `水温${lw.temp}` : '',
    lw.verdict ? String(lw.verdict).replace(/[（）]/g, '') : '',
    typeof lw.bondY10_1m === 'number' ? `10Y ${lw.bondY10_1m >= 0 ? '+' : ''}${lw.bondY10_1m}bp` : '',
  ].filter(Boolean).join('·');
  const osc = data.broadOsc || {};
  const items = osc.items || [];
  const signals: string[] = [];
  if ((osc.sellAlerts || []).length > 0) {
    signals.push(`强硬减仓：${osc.sellAlerts.join('、')}`);
  } else {
    const topRisks = items.filter((r: any) => r.state === '顶部风险');
    if (topRisks.length > 0) {
      signals.push(`顶部风险：${topRisks.map((r: any) => r.indexName).join('、')}（标准门风险，不否决RSI6新门）`);
    }
    if ((osc.buyWindows || []).length > 0) signals.push(`完整抄底窗口：${osc.buyWindows.join('、')}`);
    if ((osc.reboundWatch || []).length > 0) signals.push(`反弹观察：${osc.reboundWatch.join('、')}（不升档）`);
    const oversold = items.filter((r: any) => String(r.state).includes('超卖观察'));
    if (oversold.length > 0) {
      const rsis = oversold.map((r: any) => r.rsi ?? '—').join('/');
      signals.push(`${oversold.map((r: any) => r.indexName).join('、')}超卖观察（RSI${rsis}，${oversoldWait(oversold)}）`);
    }
  }
  if (observation) {
    signals.push(`当周动态RSI6进入20以下区域（任一即可）${observation.qualifiedCount}只：` + (observation.items || []).map((r: any) =>
      `${r.indexName}${r.qualified ? '✓' : '—'} ${r.dynamicWeeklyRsiDate || '缺'} 动态RSI6=${r.dynamicWeeklyRsi6 ?? '—'}`
    ).join('；') + '；周内会变化');
  }
  const valueDirections = oversoldValueDirectionsText(data);
  if (valueDirections) signals.push(valueDirections);
  const dividendDefense = dividendDefenseText(data);
  if (dividendDefense) signals.push(dividendDefense);
  if (signals.length === 0) signals.push('宽基无超买超卖触发');
  const bulls = items.filter((r: any) => r.weeklyMaBull).map((r: any) => r.indexName);
  const ma = items.length > 0
    ? bulls.length === items.length ? '周线MA全多头' : bulls.length > 0 ? `周MA多头：${bulls.join('、')}` : '周线MA未多头'
    : '';
  return [windowLabel, water, ...signals, ma].filter(Boolean).join('｜');
}

function broadConclusion(data: any, step: any) {
  const rows = step.rows || [];
  const oscTriggered = rows.filter((r: any) => {
    const state = broadOscFor(data, r.indexCode)?.state;
    return state && state !== '中性';
  });
  const patternTriggered = rows.filter((r: any) => r.state && r.state !== '无形态');
  const selected = oscTriggered.length > 0 ? oscTriggered : patternTriggered;
  if (selected.length === 0) return 'ETF参考｜宽基形态与超买超卖均未触发';
  const refs = selected.map((r: any) => {
    const code = String(r.etfCode || '').split('.')[0];
    const osc = broadOscFor(data, r.indexCode);
    if (osc && osc.state !== '中性') {
      const action = String(osc.state).includes('超卖观察') ? oversoldWait([osc])
        : osc.state === '超跌反弹观察' ? '反弹观察·不升档'
        : osc.state === '完整抄底窗口' ? '日线+周线已确认'
        : osc.state;
      return `${r.indexName}${osc.state}→${code} ${action}`;
    }
    const pivot = r.pivot != null ? ` 枢轴${r.pivot}·距${r.distPct}%` : '';
    return `${r.indexName}${r.state}→${code}${pivot}`;
  });
  return `ETF参考｜${shortNames(refs, 3)}`;
}

function sectorConclusion(data: any, step: any) {
  const rows = step.rows || [];
  const observations = step.observationRows || [];
  const green = (data.vcpWatch?.items || []).filter((r: any) => r.signal === '🟢');
  const cups = data.vcpWatch?.cupItems || [];
  const parts = [
    `核心${rows.length}${rows.length > 0 ? `：${shortNames(rows.map((r: any) => `${r.sectorType === '概念' ? '[概念]' : ''}${sectorRef(r.sector)}`))}` : ''}`,
    `观察${observations.length}（不升级核心共振）`,
    green.length > 0 ? `VCP强共振：${shortNames(green.map((r: any) => sectorRef(r.name)))}` : '',
    cups.length > 0
      ? `杯柄：${shortNames(cups.map((r: any) => `${sectorRef(r.name)}距枢轴${r.distPct}%${r.breakout ? '已放量' : '待放量'}`))}`
      : '',
  ].filter(Boolean);
  if (green.length === 0 && cups.length === 0) parts.push('VCP强共振/杯柄均无');
  if (rows.length === 0 && (step.dropped || []).length > 0) {
    parts.push(`原严格门掉落${step.dropped.length}，已归观察层`);
  }
  return parts.join('｜');
}

const GUIDES: Record<string, string> = {
  window: '普通窗=水温×形态×估值×抛售衰竭；低估值+形态或低位缩量两融出清可开窗；RSI6极端临时窗独立；周内会变化',
  broad: '宽基形态＋超买超卖＋ETF，只点触发项',
  sector: '核心沿用原严格门；观察层补漏但不升级共振；ETF仅用可靠映射',
  vcp: '共振资格不变；观察层展示形态与板块联动，资金按形态分级；底部反转须周线底部+完整资金+估值确认，日线瑕疵只入储备；高股息仅按各宽基自身周RSI6<20开榜',
  mine: '入围标的资金、消息与交易风险排查',
};

export interface FunnelStepView {
  n: number;
  key: string;
  title: string;
  lamp: string;
  conclusion: string;
  guide: string;
  reason?: string;
  rows?: any[];
  dropped?: any[];
  [key: string]: any;
}

export function buildFunnelStepViews(data: any): FunnelStepView[] {
  return (data.funnel?.steps || []).map((step: any) => {
    let conclusion = step.conclusion;
    if (step.key === 'window') conclusion = windowConclusion(data);
    else if (step.key === 'broad') conclusion = broadConclusion(data, step);
    else if (step.key === 'sector') conclusion = sectorConclusion(data, step);
    else if (step.key === 'vcp') {
      const rows = step.rows || [];
      const count = (track: string) => rows.filter((r: any) => r.track === track).length;
      const dw = data.dividendWatch;
      const dividendText = dw?.visible
        ? `高股息${dw.triggeredCount || 0}个指数独立触发，各榜前10（合计展示${dw.count || 0}项）`
        : '高股息未展示（无指数自身严格周RSI6<20）';
      const fixedBase = rows.filter((r: any) => r.patternQuality === 'fixed_base').length;
      const bottomReversal = rows.filter((r: any) => r.patternQuality === 'bottom_reversal').length;
      conclusion = `形态合格${rows.length}只｜共振${count('reson')}·形态观察${count('cherry') + count('reserve')}（精选${count('cherry')}·储备${count('reserve')}）${fixedBase ? `｜固定区间收缩${fixedBase}只（不升精选）` : ''}${bottomReversal ? `｜底部反转VCP ${bottomReversal}只（储备）` : ''}｜${dividendText}`;
    }
    return { ...step, conclusion, guide: GUIDES[step.key] || step.guide };
  });
}
