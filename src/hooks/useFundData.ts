import { useState, useEffect, useCallback } from 'react';
import fundDataFallback from '../data/fund_data.json';

export interface WeeklyFlowItem {
  week: string;
  mainFlow: number;
  foreignFlow: number;
}

export interface ForeignHolding {
  institution: string;
  action: string;
  shares: string;
  price: string;
  date: string;
  holdingAfter: string;
}

export interface RatingChange {
  from: string;
  to: string;
  date: string;
  institution: string;
}

export interface AuctionWatchItem {
  code: string;
  name: string;
  tradeDate: string;
  coverageStatus: 'full' | 'partial' | 'missing';
  /** 当日曾破-5%且9:25回到>=-5%就记1；9:25仍<-5%才不计，非完整覆盖为null。 */
  dayHit: boolean | null;
  /** 连续纳入第3步或我的个股期间的达标日累计；离开两处后重新纳入则从0开始。 */
  cumulativeCount: number;
  everBelowMinus5: boolean | null;
  recoveredAtOrAboveMinus5: boolean | null;
  dipPointCount: number;
  minPct: number | null;
  minTime: string | null;
  lastPct: number | null;
  /** 竞价末值相对最深跌幅修复的百分点，不是收益率。 */
  repairPct: number | null;
  firstTime: string | null;
  lastTime: string | null;
  pointCount: number;
  source: string;
  error?: string | null;
}

export interface Recent60dLowGate {
  status: 'ok' | 'insufficient';
  recentDays: 20;
  lookbackDays: 60;
  asOf: string | null;
  /** true=严格刷新低点，false=完整样本确认未刷新，null=历史不足待核验。 */
  recentNewLow: boolean | null;
  eligible: boolean | null;
  eventCount: number;
  latestEventDate?: string | null;
  latestLow?: number | null;
  latestPrevious60dLow?: number | null;
  rule: string;
  reason: string;
}

export interface CompositeScoreComponent {
  key: 'base' | 'resonance' | 'chip' | 'money' | 'clean';
  label: string;
  available: boolean;
  score: number | null;
  weight: number;
  effectiveWeight: number;
  contribution: number | null;
  note: string;
}

export interface EntryTracking {
  entryDate: string | null;
  entryClose: number | null;
  currentDate: string | null;
  currentClose: number | null;
  returnPct: number | null;
  tradingDays: number;
  status: 'ready' | 'pending_entry_close' | 'pending_current_close';
  historyLimited: boolean;
  priceBasis: string;
}

export interface ChipShadowEvidence {
  shadow: true;
  admissionImpact: false;
  score: number | null;
  scoreForSort: number;
  summaryScore: number | null;
  summaryLabel: '高度集中' | '偏集中' | '温和集中' | '中性' | '偏扩散' | '明显扩散' | '样本不足';
  summaryConclusion: string;
  status: 'ready' | 'partial' | 'insufficient';
  confidence: 'A' | 'B' | 'C';
  trendScore: number;
  levelScore: number;
  persistenceScore: number;
  blockScore: number;
  capitalScore: number;
  dispersionCapped?: boolean;
  holderPoints: number;
  coverageDays: number;
  holderChangePct?: number | null;
  latestHolderChangePct?: number | null;
  annualHolderTrendPct?: number | null;
  avgFreeShareChangePct?: number | null;
  currentOwnPercentile?: number | null;
  industryPercentile?: number | null;
  top10FloatRatioPct?: number | null;
  top10FloatChangePct?: number | null;
  top10EndDate?: string | null;
  holderEndDate?: string | null;
  holderAnnDate?: string | null;
  capitalAsOf?: string | null;
  blockAsOf?: string | null;
  baselineRank: number;
  shadowRank: number;
  rankDelta: number;
  shadowComposite?: number | null;
  classicScoreUnchanged?: number | null;
  note: string;
  levelNote?: string;
  source: string;
  qualityWarnings?: string[];
  holders?: Array<{
    endDate: string; annDate: string; holderNum: number;
    freeShareWan?: number | null; avgFreeShare?: number | null; capitalBasis?: string;
  }>;
  block?: {
    score?: number; count: number; institutionalBuyerCount: number;
    postDisclosureConfirmed?: boolean;
    volumeToFreeFloatPct?: number | null; highDiscountCount: number;
    highDiscountVolumePct?: number | null; minDiscountPct?: number | null; note: string;
  };
  capital?: {
    score: number; eventCount: number; cancellationRepurchase: boolean;
    deduplicatedWithBlock: boolean; note: string;
    events: Array<{ date: string; kind: string; totalShareChangePct?: number | null; freeShareChangePct?: number | null }>;
  };
}

export interface ChipShadowMeta {
  enabled: true;
  mode: 'shadow';
  tradeDate: string;
  startedAt: string;
  trialTradingDays: number;
  coverage: { ready: number; partial: number; insufficient: number };
  admissionChanged: false;
  classicScoreChanged: false;
  resonanceChanged: false;
  source: string;
  rule: string;
}

export interface AlignedEciItem {
  sector: string;
  sectorType: '行业' | '概念';
  parent?: string | null;
  parentEci?: number | null;
  sampleDays: number;
  status: 'ready' | 'pending';
  eci: number | null;
  adjustment: number | null;
}

export interface StockLinkageEvidence {
  model: 'stock_sector_eci_bottom_v1';
  scoreAvailable: boolean;
  rule: string;
  industry?: ({ sector: string; eci: number; delta: number; source: string } | null);
  concept?: ({ sector: string; eci: number; delta: number; source: string } | null);
  conceptStatus: 'ready' | 'pending' | 'no_membership';
  bottom?: ({ sector: string; both: boolean; bonus: number; streakDays?: number | null } | null);
}

export interface StockItem {
  name: string;
  code: string;
  market: string;
  sector: string;
  concept: string;
  ratingChange: RatingChange | null;
  foreignHoldings: ForeignHolding[];
  weeklyFlow: WeeklyFlowItem[];
  /** 用户个股扩展字段（由 update_data.py 每日生成） */
  group?: 'hold' | 'watch';
  industry?: string;
  close?: number;
  pctChg?: number;
  vol?: number;
  watchPrice?: number;
  /** 固定保留或当日漏斗动态；动态股次日未入围即退出。 */
  membership?: 'fixed' | 'funnel';
  quoteDate?: string | null;
  /** 第3步历史累计，仅用于复盘，不再代表常驻资格。 */
  auto?: { source: string; days: number; since: string } | null;
  auctionWatch?: AuctionWatchItem | null;
}

export interface MyETFItem {
  ticker: string;
  name: string;
  close?: number;
  changePct?: number;
  preClose?: number;
}

export interface DivergenceItem {
  name: string;
  code: string;
  southInflow: string;
  foreignOutflow: string;
  netDivergence: string;
  concept: string;
  sector: string;
  note: string;
}

export interface Top5Item {
  name: string;
  code: string;
  inflow: string;
  concept: string;
  sector: string;
  note: string;
  holder?: string;
}

export interface VcpIndexCup {
  type: string;
  days: number;
  totalDays: number;
  cupDepth: number;
  amplitude: number;
  volRatio: number;
  pivot: number;
  distPct: number;
  invalidation: number;
  preGain: number;
  weeklyUp: boolean;
  volConfirm: number;
  breakout: boolean;
  breakoutVolX: number;
  priceBasis: string;
  formed: boolean;
}

export interface SectorFlowItem {
  name: string;
  net1: number;
  net5: number;
  prevNet5: number;
  accel5: number;
  net10: number;
  net20: number;
  inflowDays5: number;
  inflowDays10: number;
  outflowDays5: number;
  outflowDays10: number;
  /** 旧资金节奏：能否投否决逻辑仍使用，不与新短期标签混用。 */
  tag: string;
  tags: string[];
  eci?: { parent: string; rank: number; score: number } | null;
  bottom?: {
    hit30?: boolean; hit60?: boolean; both?: boolean;
    inflow30d?: number | null; inflow60d?: number | null;
  } | null;
  resonance?: {
    source: 'step2' | 'vcpWatch';
    lifecycle: string | null; pattern: string | null; signal: string | null;
  } | null;
  leaders?: Array<{
    name: string; code?: string | null; pctChg?: number | null;
    strength?: string; mine?: boolean;
  }>;
  evidenceSources?: string[];
}

export interface OversoldValueLeader {
  code: string;
  name: string;
  close: number | null;
  peTtm: number | null;
  pb: number | null;
  peStatus: string;
  pbStatus: string;
  totalMv: number | null;
  totalMvYi: number | null;
  circMv: number | null;
  isST: boolean;
  tradeDate: string | null;
  mineCovered: boolean;
  mineTypes: string[];
  mineDetails: Array<{ type: string; detail: string; date: string }>;
  mineNote: string;
}

export interface OversoldValueGroup {
  type: 'industry' | 'concept';
  code: string;
  name: string;
  memberCount: number;
  tradeDate: string;
  snapshotCount: number;
  missingSnapshotCount: number;
  peCount: number;
  pbCount: number;
  commonCount: number;
  peCoverage: number;
  pbCoverage: number;
  commonCoverage: number;
  lossPeCount: number;
  peTtmMedian: number | null;
  pbMedian: number | null;
  peHistoryPct: number | null;
  pbHistoryPct: number | null;
  compositeHistoryPct: number | null;
  peHistorySamples: number;
  pbHistorySamples: number;
  valuationRankBasis: 'dual' | 'single' | 'missing';
  rankEligible: boolean;
  historyStatus: 'ok' | 'insufficient' | 'coverage_insufficient' | 'snapshot_missing';
  historyReason: string;
  indexName?: string;
  queryCode?: string;
  membershipSource?: string | null;
  membershipAsOf?: string | null;
  membershipRetrievedAt?: string | null;
  membershipError?: string | null;
  peCrossPct: null;
  pbCrossPct: null;
  leaders: OversoldValueLeader[];
  leaderNote: string;
  leaderSortMethod: string;
  valuationReferenceOnly: boolean;
  reason: string;
}

export interface OversoldValueDirections {
  visible: boolean;
  tradeDate: string;
  snapshotDate: string | null;
  valuationStatus: 'ok' | 'missing' | 'stale';
  valuationError: string | null;
  source: string;
  valuationMethod: string;
  rankingMethod: string;
  maxPct: number;
  minCommon: number;
  minCoverage: number;
  industries: OversoldValueGroup[];
  concepts: OversoldValueGroup[];
  counts: {
    industryCount: number;
    conceptCount: number;
    directionCount: number;
    leaderCount: number;
    evaluatedGroupCount: number;
    rsiInsufficientGroupCount: number;
    insufficientCoverageGroupCount: number;
    highValuationGroupCount: number;
    rankedGroupCount: number;
    insufficientHistoryGroupCount: number;
  };
  reasons: string[];
  coverage: {
    groupTotal?: number;
    snapshotRows?: number;
    stale?: boolean;
    insufficientGroups?: Array<{
      type: 'industry' | 'concept'; code: string; name: string;
      memberCount: number; reason: string;
    }>;
  };
  historySampling: {
    frequency: 'month_end';
    years: number;
    minSamples: number;
    cachedMonthEnds: number;
    historyStart: string | null;
    historyEnd: string | null;
    membershipBasis: 'current_constituents_non_pit';
    pit: false;
    survivorshipBias: true;
    fetchError: string | null;
    lastRequestedMonthEnds?: number;
    lastAddedMonthEnds?: number;
  };
  note: string;
}

export interface IndexDividendItem {
  rank: number;
  indexCode: string;
  indexName: string;
  code: string;
  name: string;
  dvTtm: number;
  tradeDate: string;
  source: string;
  dividendYears: number[];
  dividendYearCount: number;
  dividendHistoryLabel: string;
  dividendHistoryReason: string;
  dividendHistoryDate: string;
  dividendHistorySource: string;
}

export interface IndexDividendBoard {
  indexCode: string;
  indexName: string;
  open: boolean;
  visible: boolean;
  weeklyRsi6: number | null;
  dynamicWeeklyRsi6: number | null;
  asOf: string | null;
  dynamicWeeklyFresh: boolean;
  rsiOperator: '<20';
  rsi20Excluded: true;
  triggerReason: string;
  tradeDate: string;
  snapshotDate: string | null;
  status: 'ok' | 'missing' | 'stale' | 'not_requested';
  rankingLocked: boolean;
  snapshotError: string | null;
  requestedCount: 10;
  count: number;
  items: IndexDividendItem[];
  coverage: {
    memberCount: number;
    membershipAsOf: string | null;
    membershipCacheUpdated: string | null;
    membershipSource: string;
    snapshotMatchedCount: number;
    validDividendCount: number;
    missingDividendCount: number;
    nonPositiveDividendCount: number;
    longTermDividendCount: number;
    shortDividendHistoryCount: number;
    missingDividendHistoryCount: number;
    requiredDividendYears: number;
    dividendCoveragePct: number | null;
    dividendSource: string;
    missingPolicy: string;
  };
  source: string;
  rankingMethod: string;
  reasons: string[];
}

export interface CffexPositionItem {
  indexName: string;
  product: 'IF' | 'IH' | 'IC' | 'IM';
  status: 'ok' | 'unavailable';
  tradeDate: string | null;
  sourceUrl: string;
  contracts: string[];
  longPosition: number | null;
  longChange: number | null;
  shortPosition: number | null;
  shortChange: number | null;
  netPosition: number | null;
  signal: string;
  alert: boolean;
}

export interface FuturesSpotItem {
  indexName: string;
  indexCode: string;
  product: 'IF' | 'IH' | 'IC' | 'IM';
  status: 'ok' | 'unavailable';
  tradeDate: string | null;
  mainContract: string | null;
  futuresClose: number | null;
  volume: number | null;
  spotClose: number | null;
  spotTradeDate: string | null;
  previousTradeDate: string | null;
  basisBp: number | null;
  basisChangeBp: number | null;
  openInterest: number | null;
  oiChange: number | null;
  oiChangePct: number | null;
  structureSignal: string;
  etfAmt1: number | null;
  etfScore: number | null;
  basisScore: number | null;
  structureScore: number | null;
  positionScore: number | null;
  sourceUrl: string;
  xmlSourceUrl: string;
}

export interface FuturesSpotData {
  requestedDate: string;
  previousTradeDate: string | null;
  source?: string;
  weight: number;
  maxAdjustment: number;
  componentWeights: { etf: number; basis: number; structure: number; positions: number };
  components: Record<'etf' | 'basis' | 'structure' | 'positions', {
    score: number; available: number; weight: number;
  }>;
  compositeScore: number;
  waterAdjustment: number;
  baseTemp?: string;
  baseWaterScore?: number;
  waterScore?: number;
  futuresTemperature: '偏多' | '中性' | '偏空';
  status: 'ok' | 'unavailable';
  error?: string | null;
  note?: string;
  items: FuturesSpotItem[];
}

export interface FundData {
  updateTime: string;
  week: string;
  marketStatus: string;
  sectorPeriod?: string;
  indices: Record<string, { name: string; value: number; change: number }>;
  sectors: Array<{
    name: string;
    mainFlow: number;
    change?: number;
    color?: string;
    leadStock?: string;
    companyNum?: number;
    maxWeeklyFlow?: number;
    isAnomaly?: boolean;
  }>;
  stocks: StockItem[];
  auctionWatch?: {
    version: 2;
    tradeDate: string;
    status: 'ok' | 'partial' | 'missing';
    targetCount: number;
    fullCount: number;
    partialCount: number;
    missingCount: number;
    eventCount: number;
    cumulativeEventCount: number;
    final: boolean;
    updatedAt?: string | null;
    source: string;
    rule: string;
    note: string;
  };
  stockMembership?: {
    tradeDate: string;
    fixedCodes: string[];
    dynamicCodes: string[];
    entered: string[];
    exited: string[];
    quoteBackfilled?: string[];
    quotePending?: string[];
    announcementsPending?: string[];
    rule: string;
  };
  northbound: { today: number; week: number; month?: number; medical?: number; updateTime?: string; note?: string };
  southbound: { today: number; week: number; month: number; updateTime?: string };
  sectorCommentary?: Array<{
    code: string;
    name: string;
    pctChg: number;
    close: number;
    comment: string;
    tone: 'up' | 'down' | 'flat';
  }>;
  divergence_top10?: DivergenceItem[];
  top5_publicfund?: Top5Item[];
  top5_foreign?: Top5Item[];
  top5_sector?: Top5Item[];
  auction_rebound_weekly?: {
    week: string;
    updateDate: string;
    summary: string;
    dataSourceNote: string;
    stocks: Array<{date: string; name: string; code: string; openChange: string; volumeRatio: string; amplitude: string; isST: boolean; concept: string; sector: string; note: string}>;
  };
  wash_trade_weekly?: {
    week: string;
    updateDate: string;
    summary: string;
    method: string;
    stocks: Array<{date: string; name: string; code: string; auctionLow: string; open: string; rebound: string; volumeBefore: string; volumeAfter: string; concept: string; sector: string; signal: string}>;
    pattern_analysis?: {
      total: number;
      avg_rebound: string;
      avg_volume_expand: string;
      common_sectors: string[];
      common_features: string;
    };
  };
  fundProfitBreadth?: {
    version: 1;
    unit: string;
    total: number;
    validCount: number;
    validPct: number;
    counts: Record<'profit' | 'loss' | 'flat' | 'missing', { count: number; pct: number }>;
    distribution?: {
      tradeDate: string;
      validTotal: number;
      totalCount: number;
      totalPct: number;
      bins: Array<{
        key: 'ge_5' | '3_5' | '1_3' | '0_1' | 'flat' | 'neg1_0' | 'neg3_neg1' | 'neg5_neg3' | 'le_neg5';
        label: string;
        count: number;
        pct: number;
      }>;
    };
    asOf: string;
    primaryDate: string;
    primaryDateValidCount: number;
    primaryDateValidPct: number;
    earliestDisclosureDate: string;
    disclosureDateCount: number;
    status: 'ok' | 'stale';
    source: string;
    sourceUrl: string;
    checkedAt: string;
    error?: string | null;
    note: string;
  };
  conceptSectors?: Array<{
    name: string;
    mainFlow: number;
    change?: number;
    maxWeeklyFlow?: number;
    isAnomaly?: boolean;
  }>;
  dataSources?: Record<string, {
    source: string;
    freq: string;
    lastUpdate: string;
    note: string;
  }>;
  bondData?: {
    daily: Array<{
      date: string; y2: number; y5: number; y10: number; y30: number;
      y2_chg: number; y5_chg: number; y10_chg: number; y30_chg: number;
    }>;
    curveCompare: Record<string, { date: string; y2: number; y5: number; y10: number; y30: number }>;
    stats: {
      latest: { date: string; y2: number; y5: number; y10: number; y30: number; spread: number };
      '1m_change': Record<string, number>;
      range: Record<string, { min: number; max: number }>;
    };
    us?: {
      latest: { date: string; y2: number; y5: number; y10: number; y30: number; spread: number };
      history: Array<{ date: string; y2: number; y5: number; y10: number; y30: number }>;
    };
    news?: Array<{ date: string; time?: string; title: string; source?: string }>;
    liquidityTools?: {
      updateTime: string;
      policyRate: number;
      dr001: number;
      dr007: number;
      monthlyNet: number;
      monthlyNetUnit: string;
      comment: string;
      operations: Array<{
        date: string;
        tool: string;
        amount: number;
        rate: number | null;
        matured: number;
        net: number;
      }>;
    };
    marginTrading?: {
      updateTime: string;
      totalBalance: number;
      totalBalanceUnit: string;
      finBalance: number;
      secBalance: number;
      comment: string;
      trend: string;
      temp?: string;
      verdict?: string;
      baseWaterScore?: number;
      futuresSpotScore?: number;
      futuresSpotWeight?: number;
      futuresSpotAdjustment?: number;
      waterScore?: number;
      futuresTemperature?: '偏多' | '中性' | '偏空';
      compare?: {
        skipped?: boolean;
        note?: string;
        emDate?: string;
        emTotal?: number;
        tushareTotal?: number;
        diffPct?: number;
        divergence?: boolean;
        action?: string;
      };
      daily: Array<{
        date: string;
        total: number;
        fin: number;
        sec: number;
      }>;
    };
  };
  eciData?: {
    updateTime: string;
    period: string;
    note?: string;
    sectors: Array<{
      sector: string;
      eci: number;
      change5d?: number;
      change1m?: number;
      volConvergence: number;
      fundConcentration: number;
      trendSync: number;
      consistencyMomentum: number;
      activity: number;
      policy: number;
      currentCorr: number;
      predictedCorr: number;
      trend: string;
      stocks: number;
      advice: string;
      sampleStocks?: string[];
      fundAccum?: boolean;
      leaders?: {
        mvLeader: { name: string; code: string; mv: string };
        gainLeader: { name: string; code: string; return: string };
        lossLeader: { name: string; code: string; return: string };
      };
    }>;
    indicators: Record<string, { name: string; weight: string; desc: string }>;
    totalIndustries?: number;
    divergentCount?: number;
  };
  sectorScan?: {
    trade_date: string;
    summary: string;
    note?: string;
    items: Array<{
      sector: string;
      netInflow1d: number;
      netInflow5d: number;
      consecutiveDays: number;
      sectorPctChg: number;
      pct5d?: number;
      score: number;
      status: string;
      tier?: 'core' | 'mid' | 'high' | 'risk';
      distHigh?: number;
      ret20?: number | null;
      volRatio?: number | null;
      lowVol?: boolean;
      histPct?: number | null;
      distHigh250?: number;
      histLow?: boolean;
      histHigh?: boolean;
      stocks?: Array<{ name: string; code: string; netInflow: number; pctChg: number }>;
    }>;
  };
  eciQuadrant?: {
    trade_date: string;
    yMode: 'monthly' | '5d';
    xMedian: number;
    yMedian: number;
    note?: string;
    items: Array<{
      sector: string;
      eci: number;
      chg: number;
      quadrant: string;
    }>;
  };
  bottomWatch?: {
    trade_date: string;
    window?: number;
    windows?: number[];
    days?: number;
    note?: string;
    summary?: string;
    thresholds?: { posRatio: number; pricePos: number; scalePct: number; inflow5d: string };
    counts?: { both: number; d30: number; d60: number };
    countsByType?: Record<'行业' | '概念', { both: number; d30: number; d60: number }>;
    coverage?: { industryDays: number; conceptDays: number; conceptUniverse: number };
    freshness?: Array<{ sector: string; sectorType?: '行业' | '概念'; firstSeen: string; streakDays: number; stage: string }>;
    dualConfirmNote?: string;
    items: Array<{
      sector: string;
      sectorType?: '行业' | '概念';
      hit30?: boolean;
      hit60?: boolean;
      both?: boolean;
      inflow30d?: number;
      inflow60d: number;
      positiveRatio30?: number;
      positiveRatio60?: number;
      positiveRatio?: number;
      inflow5d: number;
      pricePosition: number;
      score?: number;
      firstSeen?: string;
      streakDays?: number;
      dualConfirm?: boolean;
      leaders?: Array<{ name: string; code: string; pctChg: number; strength: string }>;
      leaderVia?: string;
    }>;
  };
  vcpStocks?: {
    trade_date: string;
    chipShadow?: ChipShadowMeta;
    poolSize?: number;
    poolRaw?: number;
    mvDate?: string | null;
    scanned?: number;
    qualifiedCount?: number;
    fuzzyCount?: number;
    note?: string;
    recent60dLowRule?: string;
    droppedByRecent60dLowCount?: number;
    droppedByRecent60dLow?: Array<Recent60dLowGate & {
      code: string; name: string; source?: 'pattern_scan' | 'funnel_final_guard' | 'bottom_shape_final_guard';
    }>;
    recent60dLowPendingCount?: number;
    recent60dLowPending?: Array<{ code: string; name: string; reason: string }>;
    recentDailyGapRepair?: {
      asOf: string; recentDays: number; calendarCalls: number; dailyCalls: number;
      compared: number; gapTargets: number; repaired: Record<string, string[]>;
      repairedDateCount: number; openDates?: string[];
      pending: Array<{ code: string; missingDates: string[]; reason: string }>;
      status: 'ok' | 'partial' | 'error' | 'skipped'; error?: string;
    };
    droppedByTrendTemplate?: string[];
    droppedByVcpDailyTrendCount?: number;
    droppedByVcpDailyTrend?: Array<{
      code: string; name: string; path: 'daily_swing' | 'weekly_swing_daily_trend' | 'fixed_base' | 'platform_attribute' | 'low_vol_tight';
      asOf: string | null; close: number | null; ma50: number | null; ma150: number | null; ma200: number | null;
      samples: number; reasons: string[];
    }>;
    droppedByVcpGestationCount?: number;
    droppedByVcpGestation?: Array<{
      code: string; name: string; path: 'daily_swing' | 'weekly_swing_daily_trend' | 'fixed_base' | 'platform_attribute' | 'low_vol_tight' | 'bottom_reversal';
      asOf: string; startDate?: string; endDate?: string; referenceHigh?: number | null;
      prematureNewHighs?: Array<{ date: string; high: number; close: number; referenceHigh: number; finalBreakout: boolean }>;
      reasons: string[];
    }>;
    patternHistoryCoverage?: import('../sections/patternEvidence').PatternHistoryCoverage;
    droppedByPatternEvidenceCount?: number;
    droppedByPatternEvidence?: Array<{
      code: string; name: string; pattern: string; reasons: string[];
      gate?: 'pattern_evidence' | 'year_high';
      qualificationStatus?: 'eligible' | 'pending' | 'excluded';
      histPct?: number | null; distHigh250?: number | null;
      moneyflowCoveragePct?: number; intervalNetInflow?: number | null; valuationScorePct?: number | null;
    }>;
    bottomShapeWatchCount?: number;
    bottomShapeWatchNote?: string;
    bottomShapeWatch?: Array<{
      code: string; name: string; sector: string; star?: boolean; inPool?: boolean; asOf: string;
      bottomShape: true; bottomPattern: '底部整理';
      qualificationStatus: 'eligible' | 'pending' | 'excluded'; qualificationLabel: string;
      eligible: boolean; displayEligible: boolean; formalAdmission: boolean; patternReasons: string[];
      patternEvidence: import('../sections/patternEvidence').PatternEvidence;
      recent60dLowGate?: Recent60dLowGate;
      chipShadow?: ChipShadowEvidence;
      conceptSectors?: string[];
      preLinkAdmissionScore?: number | null;
      admissionScore?: number | null;
      eciLinkScore?: number | null;
      bottomValidationScore?: number;
      linkageEvidence?: StockLinkageEvidence;
    }>;
    items: Array<{
      code: string;
      name: string;
      sector: string;
      star?: boolean;
      recent60dLowGate?: Recent60dLowGate;
      close: number;
      tag: string;
      pattern?: '杯柄型' | '底部平台型' | '底部整理' | '收缩型' | 'VCP收缩型' | '旗形整理' | '平台整理' | '长平台整理';
      patternQuality?: 'strict' | 'low_vol_tight' | 'fixed_base' | 'bottom_reversal' | 'qualified' | 'fuzzy';
      patternLabel?: string;
      classicScore?: number;
      preLinkAdmissionScore?: number | null;
      admissionScore?: number | null;
      eciLinkScore?: number | null;
      bottomValidationScore?: number;
      linkageEvidence?: StockLinkageEvidence;
      rotationPenalty?: number;
      rotationPenaltyEvidence?: {
        dominantSector: string;
        rule: string;
        note: string;
        sectors: Array<{
          sector: string; hits10: number; streak: number; cum10: number | null;
          penalty: number; rawPenalty: number; capped: boolean;
        }>;
      } | null;
      chipShadow?: ChipShadowEvidence;
      chipBaselineRank?: number;
      chipShadowRank?: number;
      chipRankDelta?: number;
      compositeScore?: number | null;
      compositeRank?: number;
      compositeComponents?: CompositeScoreComponent[];
      compositeRule?: string;
      entryTracking?: EntryTracking;
      selDays?: number;
      classicLabel?: '经典度高' | '经典度较高' | '经典度一般' | '瑕疵参考';
      classicNote?: string;
      classicComponents?: Array<{
        key: string; label: string; score: number; maxScore: number; note: string;
      }>;
      futureDataUsed?: false;
      track?: 'reson' | 'cherry' | 'reserve';
      displayGroup?: 'resonance' | 'pattern_observation';
      reserveReasons?: string[];
      smartMoneyPosDays?: number;
      moneyConfirmation?: {
        positiveDays: number; requiredDays: number; smartMoneyPass: boolean;
        intervalRequired: boolean; intervalNetInflow?: number | null;
        intervalCoveragePct?: number | null; intervalPass?: boolean | null;
        confirmed: boolean; label: string;
      };
      sectorLinkTier?: 'core' | 'watch' | 'neutral' | 'weak';
      sectorLinkLabel?: string;
      sectorLinkReason?: string;
      conceptSectors?: string[];
      matchedCoreSectors?: string[];
      matchedWatchSectors?: string[];
      resonanceSector?: string | null;
      inPool?: boolean;
      stage?: string;
      entryTier?: 'qualified' | 'fuzzy';
      defects?: string[];
      mfDays?: number;
      flag?: {
        days: number; amplitude: number; polePct: number; volRatio: number;
        pivot: number; distPct: number; invalidation?: number; volConfirm?: number; formed: boolean;
      } | null;
      trendTemplate?: { pass: boolean; evidence: Array<{ item: string; ok: boolean; val: string }> } | null;
      buyPoint?: {
        pivot: number; distanceToPivotPct: number; invalidation?: number | null;
        volConfirm?: number | null; breakoutConfirm?: string;
        cupStart?: string; cupEnd?: string; handleStart?: string; handleEnd?: string;
        doubleBottom?: { firstDate: string; firstPrice: number; secondDate: string; secondPrice: number; secondVsFirstPct: number | null };
        signalDate?: string; signalType?: 'early' | 'strong' | 'pattern_new_high'; signalLabel?: string;
        signalClose?: number; signalHigh?: number; signalVolX?: number;
        initialStop?: number; firstSignal?: boolean; breakoutAge?: number;
        breakoutDate?: string; breakoutRemainingDays?: number; breakoutExitDate?: string | null;
        currentDist?: number; currentValid?: boolean;
      } | null;
      cupHandle?: {
        days: number; totalDays: number; cupDepth: number; depthOk: boolean; depthMax: number;
        amplitude?: number; volRatio?: number; tailRatio?: number; bottomVolRatio?: number;
        pivot: number; distPct: number;
        invalidation?: number; volConfirm?: number; formed: boolean;
        preGain?: number; weeklyUp?: boolean; brkNeedVol?: number;
        qualified?: boolean; defects?: string[];
        breakout?: boolean; anchorDate?: string; anchorDistPct?: number;
        breakoutDate?: string; breakoutAge?: number; breakoutVolX?: number; breakoutVol50X?: number;
        signalType?: 'early' | 'strong'; signalLabel?: string; currentDist?: number;
      } | null;
      histPct?: number | null;
      distHigh250?: number;
      distMain?: number;
      sectorFit?: string;
      advice?: string;
      platform?: {
        days: number; amplitude: number; riseFromLow?: number;
        volRatio: number; tailRatio?: number; segAmps?: number[]; pivot: number; distPct: number; formed: boolean;
      } | null;
      patternEvidence?: (import('../sections/patternEvidence').PatternEvidence & {
        pivot: number; distPct: number; invalidation?: number; volConfirm?: number; formed: boolean;
      }) | null;
      longPlat?: (import('../sections/patternEvidence').PatternEvidence & {
        pivot: number; distPct: number; invalidation?: number; volConfirm?: number; formed: boolean;
      }) | null;
      patternEpisode?: import('../sections/patternEvidence').PatternEpisode | null;
      patternHistory?: import('../sections/patternEvidence').PatternEpisode[];
      patternHistoryCoverage?: import('../sections/patternEvidence').PatternHistoryCoverage;
      vcpDailyTrend?: import('../sections/patternEvidence').VcpDailyTrendEvidence | null;
      dailyTrendPass?: boolean | null;
      vcpGestation?: import('../sections/patternEvidence').VcpGestationEvidence | null;
      gestationPass?: boolean | null;
      vcpEntryId?: 'low_vol_tight' | 'fixed_base' | 'bottom_reversal' | null;
      vcpEntryLabel?: '低量窄幅独立VCP' | '底部反转VCP' | null;
      vcpStructure?: import('../sections/patternEvidence').VcpLowVolTightEvidence | null;
      bottomReversal?: import('../sections/patternEvidence').VcpBottomReversalEvidence | null;
      vcpAttribute?: {
        formed: boolean; structureFormed?: boolean; eligible?: boolean; displayEligible?: boolean;
        dailyTrendPass?: boolean; dailyTrend?: import('../sections/patternEvidence').VcpDailyTrendEvidence;
        vcpGestation?: import('../sections/patternEvidence').VcpGestationEvidence | null; gestationPass?: boolean;
        rejectReasons?: string[]; style?: 'platform_vcp'; note?: string | null;
        platformDays?: number; amplitudePct?: number; segAmpsPct?: number[];
      } | null;
      fixedBase?: {
        days: number; amplitude: number; segAmps: number[]; volRatio: number;
        volFirst: number; volLast: number; pivot: number; distPct: number;
        invalidation?: number; volConfirm?: number; formed: boolean;
        structureFormed?: boolean; eligible?: boolean; displayEligible?: boolean; dailyTrendPass?: boolean;
        dailyTrend?: import('../sections/patternEvidence').VcpDailyTrendEvidence; rejectReasons?: string[];
        structurePath?: 'fixed_base'; startDate?: string; endDate?: string;
      } | null;
      lowVolTight?: {
        days: number; amplitude: number; pivot: number; distPct: number;
        invalidation?: number; volConfirm?: number; formed: boolean;
        structureFormed?: boolean; eligible?: boolean; displayEligible?: boolean; dailyTrendPass?: boolean;
        dailyTrend?: import('../sections/patternEvidence').VcpDailyTrendEvidence;
        vcpEntryId: 'low_vol_tight'; vcpEntryLabel: '低量窄幅独立VCP';
        vcpStructure: import('../sections/patternEvidence').VcpLowVolTightEvidence;
        structurePath?: 'low_vol_tight'; startDate?: string; endDate?: string;
      } | null;
      patternNote?: string | null;
      daily?: {
        contractions: number[]; contractionsOk?: boolean[]; count: number; decreasing: boolean;
        volTrend: string; volFirst?: number; volLast?: number;
        pivot: number; distPct: number; invalidation?: number; volConfirm?: number; formed: boolean;
        structureFormed?: boolean; eligible?: boolean; displayEligible?: boolean; dailyTrendPass?: boolean;
        dailyTrend?: import('../sections/patternEvidence').VcpDailyTrendEvidence; rejectReasons?: string[];
      } | null;
      weekly?: {
        contractions: number[]; contractionsOk?: boolean[]; count: number; decreasing: boolean;
        volTrend: string; volFirst?: number; volLast?: number;
        pivot: number; distPct: number; invalidation?: number; volConfirm?: number; formed: boolean;
        structureFormed?: boolean; eligible?: boolean; displayEligible?: boolean; dailyTrendPass?: boolean;
        dailyTrend?: import('../sections/patternEvidence').VcpDailyTrendEvidence; rejectReasons?: string[];
      } | null;
    }>;
  };
  dividendWatch?: {
    version: 117;
    tradeDate: string;
    trade_date: string;
    visible: boolean;
    triggeredCount: number;
    triggeredIndices: string[];
    count: number;
    poolSize: number;
    requestedCountPerIndex: 10;
    indexBoards: IndexDividendBoard[];
    items: IndexDividendItem[];
    source: string;
    rankingMethod: string;
    reasons: string[];
    note: string;
  };
  oversoldValueDirections?: OversoldValueDirections;
  stockRS?: {
    trade_date: string;
    window: number;
    baseIndex?: string;
    note?: string;
    unmapped?: string[];
    unmappedBoards?: string[];
    items: Array<{
      code: string;
      name: string;
      group: 'hold' | 'watch';
      industry?: string;
      sectorName?: string | null;
      daysUsed?: number;
      reverseCount?: number;
      reverseDays?: Array<{
        date: string; pct: number; basePct: number; base: string;
        idxPct?: number; secPct?: number;
        volX?: number | null; big: boolean; ann: boolean;
      }>;
    }>;
  };
  eciUniverse?: {
    trade_date: string;
    expectedDate: string;
    stale: boolean;
    model: 'sector_universe_eci_v1';
    note: string;
    coverage: { industryReady: number; industryTotal: number; conceptReady: number; conceptTotal: number };
    items: AlignedEciItem[];
  };
  eciSubsectors?: {
    trade_date: string;
    items: Array<{
      parent: string;
      parentEci: number;
      subs: Array<{
        name: string;
        eci: number;
        inflow20d: number;
        inflow30d: number;
        positiveRatio: number;
        fundScore: number;
        trendScore: number;
        momentumScore: number;
        activityScore: number;
        leaders: Array<{ name: string; code: string; pctChg: number }>;
      }>;
    }>;
    watchlist?: Array<{
      parent: string;
      eci: number;
      inflow30d: number;
      posRatio: number;
      gap: string;
    }>;
  };
  marginWatch?: {
    trade_date: string;
    threshold: number;
    items: Array<{
      code: string;
      name: string;
      group: string;
      rzye: number;
      inc3d: number;
      incPct: number;
      inc5d?: number;
      inc5dPct?: number;
      consecutiveUpDays?: number;
      triggered: boolean;
      level?: 'alert' | 'watch' | null;
    }>;
  };
  sectorFlows?: {
    trade_date: string | null;
    dataDate?: string | null;
    expectedDate?: string | null;
    stale?: boolean;
    note?: string;
    incompleteSectors?: string[];
    items: SectorFlowItem[];
    inflowTop: SectorFlowItem[];
    outflowTop: SectorFlowItem[];
  };
  vcpWatch?: {
    trade_date: string;
    stats: {
      total: number;
      green: number;
      yellow: number;
      conceptTotal?: number;
      conceptMonitored?: number;
      conceptShortHistory?: number;
    };
    conceptShort?: string[];
    cupItems?: Array<VcpIndexCup & {
      code: string;
      name: string;
      kind: string;
      historyDays: number;
      shortHistory: boolean;
    }>;
    note?: string;
    items: Array<{
      code: string;
      name: string;
      kind: string;
      vol20: number;
      volPct: number;
      amtRatio: number | null;
      nHit: number;
      nLeaders: number;
      historyDays: number;
      shortHistory: boolean;
      cup?: VcpIndexCup | null;
      signal: string;
      leaders: Array<{
        code: string;
        name: string;
        mv: number;
        vol20: number;
        volPct: number;
        ampRatio: number;
        volRatio: number;
        narrow: boolean;
        shrink: boolean;
      }>;
    }>;
  };
  nationalETF?: Array<{
    ticker: string;
    name: string;
    market: string;
    q1Note: string;
    close?: number;
    changePct?: number;
    preClose?: number;
  }>;
  myETF?: MyETFItem[];
  myETFAlt?: MyETFItem[];
  nationalETFWatch?: {
    trade_date: string;
    items: Array<{
      name: string;
      code: string;
      share: number;
      prevShare: number;
      shareChg: number;
      avgPrice: number;
      netFlow: number;
      shareChg5d: number;
      netFlow5d: number;
    }>;
    total: {
      shareChg: number;
      netFlow: number;
      shareChg5d: number;
      netFlow5d: number;
    };
  };
  etfShareRadar?: {
    trade_date: string;
    alertCount: number;
    note?: string;
    items: Array<{
      code: string;
      name: string;
      group?: 'broad' | 'soe';
      series?: string;
      share: number;
      close: number;
      chg1: number | null;
      chg1Pct: number | null;
      amt1: number | null;
      chg5: number | null;
      chg5Pct: number | null;
      chg20: number | null;
      chg20Pct: number | null;
      signal?: '强信号' | '关注' | null;
      trend3?: '趋势性增持' | '趋势性减持' | null;
      alert: boolean;
    }>;
  };
  ntRotation?: {
    trade_date: string;
    note?: string;
    groups: Array<{
      key: 'broad' | 'soe';
      name: string;
      series: Array<{
        name: string;
        items: Array<{
          code: string;
          name: string;
          share: number;
          chg1: number | null;
          chg1Pct: number | null;
          amt1: number | null;
          chg5Pct: number | null;
          signal?: '强信号' | '关注' | null;
          trend3?: '趋势性增持' | '趋势性减持' | null;
          owner?: string;
          ratio?: number;
        }>;
        total: {
          share: number | null;
          chg1: number | null;
          chg1Pct: number | null;
          amt1: number | null;
          chg5Pct: number | null;
        } | null;
      }>;
    }>;
    resonance: {
      hit: boolean;
      count: number;
      direction: '增持' | '减持' | null;
      names: string[];
    };
  };
  etfRotation?: {
    trade_date: string;
    inflowTop3: string[];
    outflowTop3: string[];
    totalToday: number;
    total5d: number;
    moneyToday?: number | null;
    note?: string;
    items: Array<{
      cat: string;
      todayNet: number;
      net5d: number;
      count: number;
    }>;
  };
  indexVol?: {
    trade_date: string;
    note?: string;
    items: Array<{
      code: string;
      name: string;
      hv20: number | null;
      hv60: number | null;
      hv20Chg5: number | null;
      hvPct1y: number | null;
      peTtm: number | null;
      pePct2y: number | null;
      status: string;
      low: boolean;
    }>;
  };
  cffexPositions?: {
    requestedDate: string;
    source: string;
    note: string;
    items: CffexPositionItem[];
  };
  futuresSpot?: FuturesSpotData;
  dualAxes?: {
    trade_date: string;
    trend: {
      sectors: Array<{
        sector: string;
        source: string;
        fromActionable?: boolean;
        leaderVia?: string;
        leaders: Array<{ name: string; code: string; pctChg: number; strength?: string; mine?: string[] }>;
      }>;
      broadEtfs?: Array<{
        indexCode: string;
        indexName: string;
        etfCode: string;
        etfName: string;
        close: number;
        distHigh60: number;
        ret20: number | null;
        tier: string;
        share5Pct: number | null;
        share20Pct: number | null;
        shareNote: string;
        hvPct1y: number | null;
        status: string;
      }>;
      note?: string;
    };
    short: {
      sectors: Array<{
        sector: string;
        status: string;
        pct5d?: number;
        netInflow5d?: number;
        consecDays?: number;
        trendOverlap?: boolean;
        leaders: Array<{ name: string; code: string; pctChg: number; strength?: string; mine?: string[] }>;
      }>;
      concepts: Array<{
        name: string;
        pctChange: number;
        totalMvY: number;
        upNum: number;
        leaders: Array<{ name: string; code: string; pctChg: number; mine?: string[] }>;
      }>;
      note?: string;
    };
  };
  broadOsc?: {
    trade_date: string | null;
    note?: string;
    topAlert: boolean;
    buyWindows: string[];
    reboundWatch: string[];
    sellAlerts: string[];
    extremeEvidence?: Array<{
      indexCode: string; indexName: string; currentState: string;
      oversoldDates: string[]; latestOversoldDate: string;
      lookbackDays: number; evidence: string;
    }>;
    triggerIndices?: string[];
    items: Array<{
      indexCode: string; indexName: string; close: number; state: string;
      comment: string; since: string | null;
      rsi?: number; distLower?: number; distUpper?: number;
      lowVol?: boolean; weeklyGate?: boolean; weeklyNote?: string;
      weeklyMaBull?: boolean; weeklyMa50?: number | null;
      weeklyMa150?: number | null; weeklyMa200?: number | null; weeklyMaNote?: string;
      divBull?: boolean; divBear?: boolean; flatRsi?: number; volShrink?: boolean;
    }>;
  };
  broadObservation?: {
    active: boolean;
    label: string;
    tradeDate: string;
    requiredCount: number;
    qualifiedCount: number;
    qualifiedIndices: string[];
    reason: string;
    note: string;
    items: Array<{
      indexCode: string; indexName: string; qualified: boolean;
      dailyDate?: string | null; weeklyRsiDate?: string | null; previousWeeklyRsiDate?: string | null;
      weeklyRsi6: number | null; previousWeeklyRsi6: number | null;
      dynamicWeeklyRsi6?: number | null; dynamicWeeklyRsiDate?: string | null;
      dynamicWatch?: boolean; weeklyCross20?: boolean;
      dynamicWeeklyFresh?: boolean; inOversoldZone?: boolean;
      weeklyFresh?: boolean; rsiPass: boolean; rsiReason?: string; valuationReason?: string;
      source?: string; valuationDate?: string | null; observations?: number;
      historyStart?: string | null; sufficientHistory?: boolean; fresh?: boolean; ageDays?: number;
      peTtm: number | null; pb: number | null; pePct10y: number | null; pbPct10y: number | null;
      valuationLow: boolean; reason?: string; dataError?: string | null;
      windowStart?: string | null; windowObservations?: number; windowYears?: number;
      windowFullHistory?: boolean; windowEligible?: boolean; windowReason?: string;
      peMean5y?: number | null; peSd5y?: number | null; peLower5y?: number | null; peUpper5y?: number | null; peZ5y?: number | null;
      pbMean5y?: number | null; pbSd5y?: number | null; pbLower5y?: number | null; pbUpper5y?: number | null; pbZ5y?: number | null;
      valuationZ5y?: number | null; valuationBaseScore?: number | null;
    }>;
  };
  broadTrend?: {
    trade_date: string;
    note?: string;
    items: Array<{
      indexCode: string; indexName: string; etfCode: string; etfName: string;
      close: number; distHigh60: number; ret20: number | null; tier: string;
      pricePct1y?: number | null; distHigh250?: number | null; positionLow?: boolean;
      share5Pct: number | null; share20Pct: number | null; shareNote: string;
      hvPct1y: number | null; status: string;
    }>;
  };
  broadVcp?: {
    trade_date: string;
    note?: string;
    items: Array<{
      indexCode: string; indexName: string; etfCode: string; etfName: string;
      pattern: string | null; days?: number; pivot?: number; distPct?: number;
      amplitude?: number; volRatio?: number | null; state: string;
      etfClose?: number; volConfirm?: number; invalidation?: number;
      breakoutConfirm?: string | null; top3?: boolean;
    }>;
  };
  longWindow?: {
    window: 'open' | 'half' | 'closed';
    standardWindow?: 'open' | 'half' | 'closed';
    windowType?: 'standard' | 'extreme_rebound' | 'oversold_valuation_watch';
    temporary?: boolean;
    temp?: string; verdict?: string;
    baseWaterScore?: number;
    futuresSpotScore?: number;
    futuresSpotWeight?: number;
    futuresSpotAdjustment?: number;
    waterScore?: number;
    futuresTemperature?: '偏多' | '中性' | '偏空';
    broadStates?: Record<string, string>;
    nearPivot?: boolean; allHigh?: boolean;
    indexWindows?: {
      openCount: number; openIndices: string[]; trialCount?: number; trialIndices?: string[];
      summary: string; rule: string; openScore: number;
      modelVersion?: 'four_pillar_v1_trial' | string; trial?: boolean;
      hkShortSelling?: { includedInScore: boolean; reason: string };
      liquidity: {
        total: number; maxAbsEach: number; summary: string; rule: string; component?: number; dataNote?: string;
        items: Array<{
          key: string; label: string; score: number; fresh: boolean; reason: string; date?: string | null;
          subitems?: Array<{ key: string; label: string; score: number; fresh: boolean; reason?: string; date?: string | null }>;
        }>;
      };
      items: Array<{
        indexCode: string; indexName: string; decision: 'open' | 'trial' | 'closed'; reference: string;
        openBasis?: 'valuation_center' | 'four_pillar' | 'left_trial' | null;
        windowType?: '估值窗' | '四层共振窗' | '左侧试仓窗' | null;
        blockers?: string[]; factorReady?: boolean; trialReason?: string | null;
        domesticGateScore?: number; overseasRateScore?: number;
        technicalReference?: {
          available: boolean; tradeDate?: string; weeklyClose?: number; summary?: string;
          weeklyRsi6?: number | null; rsi6Oversold?: boolean;
          weeklyDistLower?: number | null; weeklyBelowLower?: boolean | null;
          ma20?: number | null; ma50?: number | null; ma150?: number | null; ma200?: number | null;
          weeklyMaBull?: boolean | null;
        };
        score: number | null; baseScore: number | null; liquidityAdjustment: number | null;
        valuationComponent?: number | null; liquidityComponent?: number | null;
        smartComponent?: number; iceComponent?: number;
        legacyScore?: number | null; legacyDecision?: 'open' | 'closed';
        smartMoney?: {
          etf5Pct?: number | null; etf20Pct?: number | null; etfDate?: string | null;
          etfValidCount?: number; etfTotalCount?: number; price20Down?: boolean; leftInflow?: boolean;
        };
        iceEvidence?: {
          finIcePct?: number | null; finChange20Pct?: number | null; finDate?: string | null;
          finFresh?: boolean; turnoverIcePct?: number | null; turnoverRatio?: number | null;
          turnoverDate?: string | null; weeklyRsi6?: number | null;
        };
        z: number | null; zone: string; peZ: number | null; pbZ: number | null;
        peTtm: number | null; pb: number | null;
        peMean5y: number | null; peLower5y: number | null; peUpper5y: number | null;
        pbMean5y: number | null; pbLower5y: number | null; pbUpper5y: number | null;
        windowStart: string | null; windowYears: number; windowObservations: number;
        valuationDate: string | null; reason: string;
      }>;
    };
    standardOpenBasis?: 'valuation_center' | 'four_pillar' | 'left_trial' | null;
    bondY10_1m?: number | null; bondNote?: string;
    startedDate?: string | null; remainingDays?: number;
    extremeEvidence?: Array<any>; triggerIndices?: string[];
    triggerDetails?: Array<{
      indexCode: string; indexName: string;
      dynamicWeeklyRsi6: number | null; dynamicWeeklyRsiDate: string | null;
      previousWeeklyRsi6: number | null; weeklyRsi6: number | null;
      previousWeeklyRsiDate: string | null; weeklyRsiDate: string | null; dailyDate: string | null;
    }>;
    extremeRebound?: {
      active: boolean; qualified: boolean; expired: boolean; pendingConfirmation: boolean;
      triggerIndices: string[]; topRisks: string[]; blockedBy: string[];
      triggerDetails?: Array<{
        indexCode: string; indexName: string;
        dynamicWeeklyRsi6: number | null; dynamicWeeklyRsiDate: string | null;
        previousWeeklyRsi6: number | null; weeklyRsi6: number | null;
        previousWeeklyRsiDate: string | null; weeklyRsiDate: string | null; dailyDate: string | null;
      }>;
      startedDate: string | null; remainingDays: number; maxDays: number | null;
      reason: string;
    };
    oversoldValuationWatch?: NonNullable<FundData['broadObservation']> & {
      effectiveActive: boolean; blockedBy: string[];
    };
    reason?: string; note?: string;
  };
  // 五步漏斗（2026-09-27 总览重构，build_funnel 汇总层）
  funnel?: {
    trade_date: string;
    path: string;
    window: 'open' | 'half' | 'closed';
    note?: string;
    lifecycleAll?: Record<string, string>;
    lifecycleL1?: Record<string, string>;
    sectorPattern?: Record<string, {
      patterns: string[]; pattern: string | null; volRatio: number;
      shrinkExtreme: boolean; pct1y: number | null; qualified: boolean; evidence: string;
    }>;
    smartMoney?: {
      byL2?: Record<string, { verdict: string; exytdMed: number | null; l1: string }>;
      byL1?: Record<string, { verdict: string; exytdMed: number | null; winYtdPct: number | null; benchSrc?: string }>;
    };
    steps: Array<{
      n: number; key: string; title: string; lamp: string;
      conclusion: string; guide: string; reason?: string;
      collapsed?: Record<string, number>;
      dropped?: Array<any>;
      excluded?: number;
      rows?: Array<any>;
      observationRows?: Array<any>;
      allRows?: Array<any>;
      bottomShapeRows?: Array<any>;
    }>;
  };
  // 板块聪明钱超额榜（2026-09-27 样表产品化：45只主动基金×12板块，并入漏斗第2步）
  sectorSmartMoney?: {
    trade_date: string;
    nav_date?: string | null;
    ytdBase?: string;
    note?: string;
    sectors: Array<{
      sector: string; nFunds: number; benchSrc: string;
      ex1mMed: number | null; ex3mMed: number | null; exytdMed: number | null;
      winYtdPct: number | null; verdict: string;
      funds: Array<{
        ts_code: string; name: string; scale?: number | null; navDate?: string | null;
        r1m: number | null; r3m: number | null; rytd: number | null;
        ex1m: number | null; ex3m: number | null; exytd: number | null;
      }>;
    }>;
  };
  // 板块每日涨幅轮动榜（2026-09-29 用户指令：近15交易日×每日涨幅前10 网格 + 过热因子并入漏斗第2步降权）
  sectorRotation?: {
    trade_date: string;
    days: string[];
    grid: Array<{ date: string; rows: Array<{ rank: number; sector: string; ret: number }> }>;
    stats: Array<{
      sector: string; hits10: number; streak: number; sinceLast: number;
      cum10: number | null; phase: string; overheat: boolean; label: string;
    }>;
    summary: string;
    em?: {
      available: boolean;
      snapshotDays: number;
      days: string[];
      grid: Array<{ date: string; rows: Array<{ rank: number; sector: string; ret: number }> }>;
      note: string;
    };
    note?: string;
  };
  // 行业/概念拥挤度简表：真实20日涨幅、成交分位与热榜；缺失不补0，陈旧对象不入榜。
  sectorCrowding?: {
    trade_date: string | null;
    stale: boolean;
    items: Array<{
      name: string;
      type: '行业' | '概念';
      ret20: number | null;
      amountPct: number | null;
      amountSource?: string;
      code?: string;
      indexName?: string;
      hits10: number | null;
      streak: number | null;
      heatReady: boolean;
      heatReason?: string | null;
      level: '过热' | '偏高' | '正常' | '低';
      reason?: string;
    }>;
    note: string;
    conceptCoverage?: {
      source: string;
      schema: string[];
      asOf: string;
      minSamples: number;
      universeCount: number;
      displayCount: number;
      dailySamples: Record<string, number>;
      last10: string[];
      heatReady: boolean;
      heatReason: string | null;
      shortHistory: Array<{ name: string; code: string; days: number }>;
      staleUniverse: string[];
      displayMap: Array<{ name: string; code: string | null; indexName: string | null }>;
    };
  };
  // CCASS 外资托管持股月末快照（2026-09-30 用户指令：港交所 SDW 机查，月底/月初双触发）
  ccassForeign?: {
    asOf: string | null;
    prevAsOf?: string | null;
    missing?: boolean;
    note?: string;
    items: Array<{
      code: string; name: string;
      foreign: number; south: number;
      chg: number | null; chgPct: number | null; southChg: number | null;
    }>;
    topUp: Array<any>;
    topDown: Array<any>;
  };
  // 外资机构权益披露增减仓（2026-09-30 用户指令：披露易 DI 大股东申报机查，每日增量）
  diForeign?: {
    asOf: string | null;
    windowDays: number;
    total: number;
    missing?: boolean;
    note?: string;
    items: Array<{
      ref: string; date: string; corp: string; holder: string; inst?: string;
      corpCn?: string | null; stockCode?: string | null;
      code: string; direction: string; pos?: string;
      shares: number | null; price: string | null;
      resultShares: number | null; resultPct: number | null;
      pctOfHolding?: number | null; pctOfTotal?: number | null; holdingNote?: string | null;
      url: string;
    }>;
    topInst: Array<{ name: string; n: number; up: number; down: number }>;
    unmatched?: number;
  };
  zizengETF?: {
    trade_date: string;
    nav_date?: string | null;
    note?: string;
    stats?: { total: number; pass5: number; medianYtd: number | null; posYtd: number; validYtd: number;
              candidates?: number; broad?: number; sectorPool?: number; unresolved?: number };
    items: Array<{
      code: string; tsCode: string; name: string; idx: string;
      scale: number; fee: number; share5Pct: number | null; premiumPct: number | null;
      r1m: number | null; i1m: number | null; ex1m: number | null;
      rytd: number | null; iytd: number | null; exytd: number | null;
      list?: string;
    }>;
  };
  mineWatch?: {
    trade_date: string;
    checked: number;
    checkedCodes?: string[];
    thresholds?: string;
    items: Array<{
      code: string;
      name: string;
      src: string;
      types: string[];
      details: Array<{ type: string; detail: string; date: string }>;
    }>;
  };
  nationalTeamComment?: string;
  actionableSectors?: {
    trade_date: string;
    note?: string;
    items: Array<{
      sector: string;
      subSector?: string;
      sectorType?: '行业' | '概念';
      reasons: string[];
      priority: number;
      pricePosition?: number;
      firstSeen?: string;
      streakDays?: number;
    }>;
    vetoed: Array<{
      sector: string;
      subSector?: string;
      veto: string;
    }>;
  };
  holdingsNews?: Array<{
    stockCode: string;
    stockName: string;
    group?: 'hold' | 'watch';
    industry?: string;
    membership?: 'fixed' | 'funnel';
    itemsStatus?: 'ready' | 'pending';
    items: Array<{
      type: string;
      date: string;
      title: string;
      content: string;
      url?: string;
      sentiment?: 'positive' | 'negative' | 'neutral';
      sentimentLabel?: '利多' | '利空' | '中性待判';
      sentimentReason?: string;
    }>;
  }>;
  fixedAnnouncementAlerts?: {
    items: Array<{
      stockCode: string;
      stockName: string;
      date: string;
      title: string;
      url?: string;
      sentiment: 'positive' | 'negative';
      sentimentLabel: '利多' | '利空';
      sentimentReason: string;
    }>;
    pending: string[];
    rule: string;
  };
}

interface UseFundDataResult {
  data: FundData;
  isLoading: boolean;
  error: string | null;
  lastUpdate: string;
  refresh: () => void;
}

export function useFundData(): UseFundDataResult {
  const [data, setData] = useState<FundData>(fundDataFallback as unknown as FundData);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [lastUpdate, setLastUpdate] = useState('');

  const loadData = useCallback(async () => {
    setIsLoading(true);
    setError(null);

    try {
      const cacheBuster = `?t=${Date.now()}`;
      const response = await fetch(`./fund_data.json${cacheBuster}`, {
        method: 'GET',
        headers: {
          'Cache-Control': 'no-cache, no-store, must-revalidate',
          'Pragma': 'no-cache',
        },
      });

      if (!response.ok) {
        throw new Error(`HTTP ${response.status}`);
      }

      const freshData = await response.json();
      setData(freshData as FundData);
      setLastUpdate(freshData.updateTime || new Date().toLocaleString('zh-CN'));

      try {
        localStorage.setItem('fund_data_cache', JSON.stringify(freshData));
        localStorage.setItem('fund_data_cache_time', Date.now().toString());
      } catch {
        // localStorage may be unavailable
      }
    } catch (err) {
      console.warn('Failed to fetch fresh data, using fallback:', err);
      try {
        const cached = localStorage.getItem('fund_data_cache');
        if (cached) {
          const parsed = JSON.parse(cached);
          setData(parsed as FundData);
          setLastUpdate(parsed.updateTime + ' (缓存)');
          setError('已加载缓存数据，联网后自动更新');
          return;
        }
      } catch {
        // localStorage unavailable
      }
      setData(fundDataFallback as unknown as FundData);
      setLastUpdate((fundDataFallback as unknown as FundData).updateTime);
      setError('当前使用默认数据，联网后自动更新');
    } finally {
      setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    loadData();
    const handleVisibilityChange = () => {
      if (document.visibilityState === 'visible') {
        loadData();
      }
    };
    const interval = setInterval(() => {
      if (document.visibilityState === 'visible') {
        loadData();
      }
    }, 5 * 60 * 1000);
    document.addEventListener('visibilitychange', handleVisibilityChange);
    return () => {
      document.removeEventListener('visibilitychange', handleVisibilityChange);
      clearInterval(interval);
    };
  }, [loadData]);

  return {
    data,
    isLoading,
    error,
    lastUpdate,
    refresh: loadData,
  };
}
