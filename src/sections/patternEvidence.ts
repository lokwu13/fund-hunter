export interface PatternEvidence {
  type?: string;
  days?: number;
  weeks?: number;
  amplitude?: number;
  drift?: number;
  volRatio?: number;
  trendSlopePct?: number;
  ma20?: number;
  ma20Previous?: number;
  ma60?: number;
  intervalNetInflow?: number | null;
  moneyflowCoveragePct?: number;
  moneyflowCoveredDays?: number;
  moneyflowDays?: number;
  moneyflowPass?: boolean;
  moneyflowPositiveDays?: number;
  moneyflowPositiveRatioPct?: number | null;
  moneyflowRecent20Days?: number;
  moneyflowRecent20CoveredDays?: number;
  moneyflowRecent20PositiveDays?: number;
  moneyflowRecent20NetInflow?: number | null;
  moneyflowRecent20Complete?: boolean;
  moneyflowRecent20Pass?: boolean;
  volumeEvidenceStatus?: 'ok' | 'insufficient';
  volumeFirstDays?: number;
  volumeLastDays?: number;
  volumeFirstAvg?: number;
  volumeLastAvg?: number;
  volumeLastToFirst?: number | null;
  volumeContracted?: boolean | null;
  volumeEvidenceNote?: string;
  valuationPass?: boolean;
  valuationBasis?: 'dual' | 'single' | 'insufficient';
  valuationScorePct?: number | null;
  weeklyStructureLabel?: string;
  valuationMetrics?: Array<{
    metric: 'peTtm' | 'pb';
    percentile: number | null;
    samples: number;
    sufficient: boolean;
  }>;
  patternReasons?: string[];
  displayEligible?: boolean;
  bottomShape?: boolean;
  bottomPattern?: '底部整理';
  shapeRecognized?: boolean;
  formalAdmission?: boolean;
  qualificationStatus?: 'eligible' | 'pending' | 'excluded';
  qualificationLabel?: string;
}

const FORMAL_PATTERNS = new Set(['平台整理', '长平台整理', '底部整理']);

export interface VcpLowVolTightEvidence {
  entryId: 'low_vol_tight';
  entryLabel: '低量窄幅独立VCP';
  pass: boolean;
  startDate: string;
  endDate: string;
  tradingDays: number;
  minTradingDays: 31;
  durationOperator: '>30';
  amplitudePct: number | null;
  amplitudeLimitPct: 8;
  amplitudeOperator: '<';
  amplitudeBasis: '(interval_max_high-interval_min_low)/interval_min_low*100';
  intervalHigh: number | null;
  intervalLow: number | null;
  belowVol20Days: number;
  belowVol20RatioPct: number;
  belowVol20ThresholdPct: 90;
  belowVol20Operator: '>';
  vol20Window: 20;
  vol20MinSamples: 20;
  vol20IncludesCurrentDay: true;
  vol20ValidDays: number;
  vol20InsufficientDays: number;
  insufficientNotCountedAsBelow: true;
  pitOnly: true;
  traditionalContractionsRequired: false;
  regularSwingRequired: false;
  pivotBasis: 'interval_high_before_final_day';
  volumeChecks?: Array<{
    date: string; volume: number; samples: number; sufficient: boolean;
    ma20: number | null; belowVol20: boolean;
  }>;
  rejectReasons: string[];
}

export function vcpLowVolTightText(evidence?: VcpLowVolTightEvidence | null) {
  if (!evidence) return '低量窄幅独立VCP证据缺失';
  return `${evidence.entryLabel}（low_vol_tight）：区间${evidence.startDate}～${evidence.endDate}；持续${evidence.tradingDays}个交易日（>30，至少31日）；区间高${evidence.intervalHigh ?? '—'}/低${evidence.intervalLow ?? '—'}，振幅${evidence.amplitudePct ?? '—'}%<8%（沿用(区间最高价-区间最低价)/区间最低价，8.00%不通过）；低于当日PIT VOL20共${evidence.belowVol20Days}/${evidence.tradingDays}日，占${evidence.belowVol20RatioPct}%>90%（恰好90%不通过）；VOL20有效${evidence.vol20ValidDays}日/样本不足${evidence.vol20InsufficientDays}日，不足20日样本不得当作缩量，等于VOL20也不算低于；无需传统三次收缩或规律摆动。任务113日线严格多头门与任务114孕育期新高门照常复用，接近新高允许，最后正常突破不被误杀`;
}

export interface VcpDailyTrendEvidence {
  close: number | null;
  ma50: number | null;
  ma150: number | null;
  ma200: number | null;
  samples: number;
  closeAboveMA50: boolean;
  bullish: boolean;
  bullishStatus: 'strict_bullish' | 'not_strict_bullish' | 'insufficient_samples';
  pass: boolean;
  reasons: string[];
  asOf: string | null;
  source: 'daily';
}

export interface VcpGestationEvidence {
  pass: boolean;
  status: 'pass' | 'premature_new_high' | 'insufficient_samples';
  startDate: string;
  endDate: string;
  referenceHigh: number | null;
  referenceDate: string | null;
  referenceSamples: number;
  referenceDays: number;
  anchorHigh?: number | null;
  prematureNewHighs?: Array<{ date: string; high: number; close: number; referenceHigh: number; finalBreakout: boolean }>;
  finalBreakout?: { date: string; high: number; close: number; referenceHigh: number; finalBreakout: true } | null;
  nearHighAllowed: true;
  sidewaysPreferred: boolean;
  sidewaysPreferenceOnly: true;
  sidewaysDriftPct: number | null;
  sidewaysScore: number;
  sidewaysLabel: string;
  rejectReasons: string[];
}

export interface PatternEpisode {
  episodeId: string;
  code: string;
  name: string;
  patternType: string;
  structurePath?: string | null;
  vcpEntryId?: 'low_vol_tight' | 'fixed_base' | 'bottom_reversal' | null;
  vcpEntryLabel?: '低量窄幅独立VCP' | '底部反转VCP' | null;
  vcpStructure?: VcpLowVolTightEvidence | null;
  originPatternEvidence?: PatternEvidence | null;
  originBottomReversal?: VcpBottomReversalEvidence | null;
  originDefects?: string[];
  gestationStart: string;
  gestationEnd: string;
  pivot: number;
  breakoutPoint: number;
  referenceHigh: number;
  referenceDate?: string | null;
  breakoutDate: string;
  breakoutHigh: number;
  breakoutClose: number;
  breakoutVolume?: number;
  breakoutDefinition?: string;
  exitAfterTradingDays: 10;
  originFormalAdmission: boolean;
  originQualificationNote: string;
  sidewaysLabel?: string | null;
  sidewaysScore?: number | null;
  dailyTrend?: VcpDailyTrendEvidence | null;
  vcpGestation?: VcpGestationEvidence | null;
}

export interface PatternHistoryCoverage {
  kind: string;
  fullMarketComplete: false;
  note: string;
  sourceFile?: string;
  sourceSha256?: string;
  sampleEnd?: string;
  originFormalAdmission?: boolean;
}

export function vcpDailyTrendText(evidence?: VcpDailyTrendEvidence | null) {
  if (!evidence) return 'VCP日线趋势证据缺失';
  const state = evidence.pass ? '通过' : '未通过';
  return `VCP日线趋势${state}（${evidence.asOf ?? '—'}·${evidence.source ?? 'daily'}）：收盘${evidence.close ?? '—'} > MA50 ${evidence.ma50 ?? '—'}；MA50 ${evidence.ma50 ?? '—'} > MA150 ${evidence.ma150 ?? '—'} > MA200 ${evidence.ma200 ?? '—'}；样本${evidence.samples}根；严格多头=${evidence.bullish ? '是' : '否'}；原因=${evidence.reasons?.join('、') || '无'}。日线收盘>MA50且MA50>MA150>MA200；VCP不限制接近新高（即接近新高允许），但孕育期内不得先于最终突破创出新高；横盘仅为优选，非完全横盘不硬排除`;
}

export function vcpGestationText(evidence?: VcpGestationEvidence | null) {
  if (!evidence) return 'VCP孕育期新高证据缺失';
  return `孕育${evidence.startDate}～${evidence.endDate}·参考高${evidence.referenceHigh ?? '—'}(${evidence.referenceDate ?? '—'})·参考样本${evidence.referenceSamples}根·${evidence.pass ? '通过' : '未通过'}·${evidence.sidewaysLabel}·提前新高${evidence.prematureNewHighs?.length ?? 0}次·原因=${evidence.rejectReasons?.join('、') || '无'}`;
}

export function completeMoneyflow(evidence?: PatternEvidence | null) {
  return !!evidence && evidence.moneyflowPass === true
    && evidence.moneyflowCoveragePct === 100
    && (evidence.intervalNetInflow ?? 0) > 0;
}

export function completeBottomEvidence(evidence?: PatternEvidence | null) {
  return completeMoneyflow(evidence) && evidence?.displayEligible === true
    && evidence.valuationPass === true && (evidence.valuationScorePct ?? 101) <= 40;
}

export interface VcpBottomReversalEvidence {
  structurePath: 'bottom_reversal';
  structureFormed: boolean;
  eligible: boolean;
  displayEligible: boolean;
  bottomAdmissionPass: boolean;
  startDate: string;
  endDate: string;
  contractions: number[];
  segmentCapsPct: [20, 12, 9] | number[];
  maxDrawdownPct: number;
  maxDrawdownLimitPct: 30 | number;
  volumeLastToFirst: number | null;
  pivot: number;
  distPct: number;
  dailyTrend?: VcpDailyTrendEvidence;
  dailyTrendPass: boolean;
  vcpGestation?: VcpGestationEvidence;
  gestationPass: boolean;
  defects?: string[];
}

export function vcpBottomReversalText(
  evidence?: VcpBottomReversalEvidence | null,
  bottom?: PatternEvidence | null,
) {
  if (!evidence) return '底部反转VCP证据缺失';
  return `底部反转VCP（bottom_reversal）：${evidence.startDate}～${evidence.endDate}；三段${(evidence.contractions || []).join('→')}%（上限20%→12%→9%，相邻相对差异≤5%）；60日最大回撤${evidence.maxDrawdownPct ?? '—'}%≤30%；末/首段均量比${evidence.volumeLastToFirst ?? '—'}；枢轴${evidence.pivot ?? '—'}，距枢轴${evidence.distPct ?? '—'}%；正式周线底部、完整区间资金与自身估值共同确认=${evidence.bottomAdmissionPass ? '是' : '否'}；底部区间净流入${bottom?.intervalNetInflow ?? '—'}亿元/覆盖${bottom?.moneyflowCoveragePct ?? 0}%/估值分位${bottom?.valuationScorePct ?? '—'}%；日线未严格多头只入瑕疵储备，不升精选或无瑕疵共振`;
}

/** 旧缓存或缺证据对象不得在前端继续伪装成正式VCP/平台/底部；旧标签仅作快照兼容。 */
export function formalPatternDisplayable(item: {
  pattern?: string;
  patternEvidence?: PatternEvidence | null;
  vcpDailyTrend?: VcpDailyTrendEvidence | null;
  dailyTrendPass?: boolean | null;
  vcpGestation?: VcpGestationEvidence | null;
  gestationPass?: boolean | null;
  vcpEntryId?: 'low_vol_tight' | 'fixed_base' | 'bottom_reversal' | null;
  vcpStructure?: VcpLowVolTightEvidence | null;
  bottomReversal?: VcpBottomReversalEvidence | null;
}) {
  if (item.pattern === 'VCP收缩型') {
    if (item.vcpEntryId === 'bottom_reversal' || item.bottomReversal) {
      const bottom = item.bottomReversal;
      // 独立底部反转入口允许日线瑕疵展示；其它VCP的严格日线门不变。
      return bottom?.structureFormed === true && bottom.eligible === true
        && bottom.displayEligible === true && bottom.bottomAdmissionPass === true
        && item.vcpGestation?.pass === true && item.gestationPass === true
        && completeBottomEvidence(item.patternEvidence);
    }
    const dailyPassed = item.vcpDailyTrend?.pass === true && item.dailyTrendPass === true;
    const independentPassed = item.vcpEntryId !== 'low_vol_tight' || item.vcpStructure?.pass === true;
    return dailyPassed && independentPassed
      && item.vcpGestation?.pass === true && item.gestationPass === true;
  }
  if (!item.pattern || !FORMAL_PATTERNS.has(item.pattern)) return true;
  if (!item.patternEvidence || item.patternEvidence.displayEligible !== true) return false;
  return item.pattern === '底部整理'
    ? completeBottomEvidence(item.patternEvidence)
    : completeMoneyflow(item.patternEvidence);
}

export function patternEvidenceText(evidence?: PatternEvidence | null) {
  if (!evidence) return '正式形态证据缺失，不展示平台/底部标签';
  const flow = `区间净流入${evidence.intervalNetInflow ?? '—'}亿元·覆盖${evidence.moneyflowCoveragePct ?? 0}%（${evidence.moneyflowCoveredDays ?? 0}/${evidence.moneyflowDays ?? 0}日）`;
  if (evidence.type === '底部整理') {
    const basis = evidence.valuationBasis === 'dual' ? 'PE/PB双指标均值'
      : evidence.valuationBasis === 'single' ? '单指标（另一指标不足）' : '样本不足';
    const metrics = (evidence.valuationMetrics || []).map((m) =>
      `${m.metric === 'peTtm' ? 'PE_TTM' : 'PB'}分位${m.percentile ?? '—'}%·样本${m.samples}个${m.sufficient ? '' : '（不足）'}`
    ).join('；');
    const persistence = evidence.moneyflowPositiveDays != null
      ? `·已覆盖区间流入${evidence.moneyflowPositiveDays}/${evidence.moneyflowCoveredDays ?? '—'}日` : '';
    const recent = evidence.moneyflowRecent20NetInflow != null
      ? `·近20日覆盖${evidence.moneyflowRecent20CoveredDays ?? 0}/${evidence.moneyflowRecent20Days ?? 20}日、净流入${evidence.moneyflowRecent20PositiveDays ?? '—'}日、累计${evidence.moneyflowRecent20NetInflow}亿元` : '';
    const volume = evidence.volumeLastToFirst != null
      ? `·末/首1/3均量比${evidence.volumeLastToFirst}${evidence.volumeContracted ? '（量缩）' : '（未量缩）'}` : '';
    return `底部${evidence.weeks ?? '—'}周（最少12周）·${evidence.weeklyStructureLabel ?? '结构缺失'}·回归${evidence.trendSlopePct ?? '—'}%·振幅${evidence.amplitude ?? '—'}%·${flow}${persistence}${recent}${volume}·估值${basis}${evidence.valuationScorePct ?? '—'}%（≤40%）·${metrics || 'PE/PB明细缺失'}`;
  }
  const platformLabel = evidence.type === '长平台整理' ? '平台整理（旧快照）' : '平台整理';
  return `${platformLabel}${evidence.days ?? '—'}日·统一振幅≤15%·平台前40日斜率${evidence.trendSlopePct ?? '—'}%·MA20 ${evidence.ma20 ?? '—'}（前窗${evidence.ma20Previous ?? '—'}）>MA60 ${evidence.ma60 ?? '—'}·振幅${evidence.amplitude ?? '—'}%·漂移${evidence.drift ?? '—'}%·平台/前20日总体量比${evidence.volRatio ?? '—'}·${flow}`;
}
