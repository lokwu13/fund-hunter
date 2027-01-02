import { useState, Fragment } from 'react';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Badge } from '@/components/ui/badge';
import {
  TrendingUp, TrendingDown, Minus, Zap,
  Activity, Waves, Target, Gauge, ArrowRight, Lightbulb,
  SortDesc, Filter, Star, AlertTriangle, CheckCircle2,
  Crown, Trophy, TrendingDown as TrendDown, Radar, Sprout, Swords
} from 'lucide-react';
import type { FundData } from '@/hooks/useFundData';
import { formalPatternDisplayable, patternEvidenceText, vcpBottomReversalText, vcpDailyTrendText, vcpGestationText, vcpLowVolTightText } from './patternEvidence';
import PatternHistoryLabel from './PatternHistoryLabel';
import ChipShadowBadge, { ChipShadowDetail } from './ChipShadowBadge';
import { CompositeScoreBadge, EntryTrackingBadge } from './Step3RankingBadges';
import type { ChipShadowEvidence } from '@/hooks/useFundData';
import {
  BarChart, Bar, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer, Cell,
} from 'recharts';

interface ECIPanelProps {
  data: FundData;
  highlightSector?: string | null;   // 漏斗联动：总览第2步 chips 跳入时高亮该板块行（2026-09-27）
  onNavigate?: (tab: string, anchor?: string) => void;  // 跨栏目互跳（预留；聪明钱超额榜 2026-09-29 已迁入本栏目，改锚点直达）
}

type VcpDisplayItem = NonNullable<FundData['vcpStocks']>['items'][number] & {
  track?: 'reson' | 'cherry' | 'reserve';
  displayGroup?: 'resonance' | 'pattern_observation';
  reserveReasons?: string[];
  patternQuality?: 'strict' | 'low_vol_tight' | 'fixed_base' | 'bottom_reversal' | 'qualified' | 'fuzzy';
  patternLabel?: string;
  chipShadow?: ChipShadowEvidence;
  smartMoneyPosDays?: number;
  moneyConfirmation?: {
    confirmed: boolean; label: string; positiveDays: number; requiredDays: number;
    intervalNetInflow?: number | null; intervalPass?: boolean | null;
  };
  sectorLinkTier?: 'core' | 'watch' | 'neutral' | 'weak';
  sectorLinkLabel?: string;
  sectorLinkReason?: string;
  conceptSectors?: string[];
  matchedCoreSectors?: string[];
  matchedWatchSectors?: string[];
  resonanceSector?: string | null;
};
type VcpDisplayCollection = NonNullable<FundData['vcpStocks']> & {
  resonanceItems?: VcpDisplayItem[];
  observationItems?: VcpDisplayItem[];
};
type VcpTrackRow = Pick<VcpDisplayItem,
  'code' | 'track' | 'reserveReasons' | 'patternQuality' | 'patternLabel' | 'chipShadow' |
  'smartMoneyPosDays' | 'moneyConfirmation' | 'sectorLinkTier' | 'sectorLinkLabel' | 'sectorLinkReason' |
  'conceptSectors' | 'matchedCoreSectors' | 'matchedWatchSectors' | 'resonanceSector' |
  'preLinkAdmissionScore' | 'admissionScore' | 'eciLinkScore' | 'bottomValidationScore' | 'linkageEvidence' |
  'compositeScore' | 'compositeRank' | 'compositeComponents' | 'compositeRule' | 'entryTracking'
>;

const TREND_ICONS: Record<string, typeof TrendingUp> = {
  '↑上升': TrendingUp,
  '↓下降': TrendingDown,
  '→震荡': Minus,
};

const TREND_COLORS: Record<string, string> = {
  '↑上升': '#22c55e',
  '↓下降': '#ef4444',
  '→震荡': '#f59e0b',
};

const INDICATOR_ICONS: Record<string, typeof Activity> = {
  'volConvergence': Waves,
  'fundConcentration': Target,
  'trendSync': Zap,
  'consistencyMomentum': TrendingUp,
  'activity': Activity,
  'policy': Star,
};

const INDICATOR_COLORS: Record<string, string> = {
  'volConvergence': '#3b82f6',
  'fundConcentration': '#8b5cf6',
  'trendSync': '#f59e0b',
  'consistencyMomentum': '#22c55e',
  'activity': '#ec4899',
  'policy': '#06b6d4',
};

function getECILevel(eci: number) {
  if (eci >= 65) return { label: '强预期一致', color: 'text-emerald-600', bg: 'bg-emerald-50', border: 'border-emerald-200', badge: 'bg-emerald-500' };
  if (eci >= 50) return { label: '中等预期', color: 'text-amber-600', bg: 'bg-amber-50', border: 'border-amber-200', badge: 'bg-amber-500' };
  return { label: '预期分化', color: 'text-red-600', bg: 'bg-red-50', border: 'border-red-200', badge: 'bg-red-500' };
}

function getCorrLevel(corr: number) {
  if (corr >= 0.6) return { label: '强一致', color: '#22c55e' };
  if (corr >= 0.3) return { label: '中等', color: '#f59e0b' };
  return { label: '分化', color: '#ef4444' };
}

const MY_HOLDING_SECTORS = ['医药生物'];

const SCAN_STATUS_COLORS: Record<string, string> = {
  '吸筹中': 'bg-blue-500 text-white',
  '启动确认': 'bg-emerald-500 text-white',
  '高潮风险': 'bg-orange-500 text-white',
  '双头风险': 'bg-rose-600 text-white',
  '低位关注': 'bg-teal-600 text-white',
  '高位流入·谨慎': 'bg-slate-300 text-slate-600',
  '无信号': 'bg-slate-200 text-slate-500',
};

export default function ECIPanel({ data, highlightSector }: ECIPanelProps) {
  const eciData = data.eciData;
  const [sortBy, setSortBy] = useState<'eci' | 'trend'>('eci');
  const [filterLevel, setFilterLevel] = useState<'all' | 'high' | 'mid' | 'low'>('all');
  const [openVcp, setOpenVcp] = useState<string | null>(null);

  // ── 漏斗联动（2026-09-27 工具栏目漏斗化）：生命周期徽章 + 第2步入选徽章 + 行高亮 ──
  const fnHook = data.funnel;
  const lcAll = fnHook?.lifecycleAll || {};
  const lcL1 = fnHook?.lifecycleL1 || {};
  const step2 = (fnHook?.steps || []).find((s) => s.key === 'sector');
  const step2Sel = new Set<string>((step2?.rows || []).map((r: any) => r.sector));
  const step2Early = new Set<string>(
    (step2?.observationRows || []).filter((r: any) => r.earlyScan).map((r: any) => r.sector)
  );
  const alignedEciBySector = new Map<string, any>(
    (data.eciUniverse?.items || []).map((item) => [item.sector, item])
  );
  const LC_CLS: Record<string, string> = {
    '积聚期': 'bg-teal-500', '启动期': 'bg-orange-500', '主升期': 'bg-red-500',
    '高潮期': 'bg-purple-500', '退潮期': 'bg-slate-400', '半路': 'bg-slate-300',
  };
  const funnelBadges = (name?: string) => {
    if (!name) return null;
    const lc = lcAll[name] || lcL1[name];
    const sm = (fnHook?.smartMoney?.byL2 || {})[name];
    return (
      <>
        {step2Sel.has(name) && (
          <Badge className="ml-1 text-[9px] h-4 px-1 border-0 bg-orange-500 text-white" title="总览漏斗第2步入选板块">←第2步入选</Badge>
        )}
        {step2Early.has(name) && (
          <Badge className="ml-1 text-[9px] h-4 px-1 border-0 bg-sky-600 text-white" title="扫描榜吸筹/低位关注已提前进入第2步观察层；不升级核心、不产生共振">←提前资金</Badge>
        )}
        {lc && lc !== '半路' && (
          <Badge className={`ml-1 text-[9px] h-4 px-1 border-0 text-white ${LC_CLS[lc] || 'bg-slate-300'}`}
                 title="板块生命周期（与总览第2步同口径）">{lc}</Badge>
        )}
        {sm && (
          <Badge className={`ml-1 text-[9px] h-4 px-1 border-0 text-white ${
            sm.verdict === '✅有效' ? 'bg-emerald-600' : sm.verdict === '❌无效' ? 'bg-rose-600' : 'bg-slate-400'
          }`} title={`聪明钱超额（${sm.l1}主动基金，T+1净值口径）：YTD超额中位 ${sm.exytdMed ?? '—'}%`}>
            {sm.verdict === '✅有效' ? '✅聪明钱' : sm.verdict === '❌无效' ? '❌聪明钱' : '聪明钱中性'}
          </Badge>
        )}
      </>
    );
  };
  const hlRow = (name?: string) =>
    name && highlightSector === name ? ' ring-2 ring-orange-400 bg-orange-50/70' : '';

  // 与总览第3步共用track/reserveReasons/defects；旧快照用漏斗行回填，新快照直接使用双组字段。
  const vcpForDisplay = data.vcpStocks as VcpDisplayCollection | undefined;
  const patternStepRows = (((fnHook?.steps || []).find((s) => s.key === 'vcp')?.rows || []) as VcpTrackRow[]);
  const patternTrackByCode = new Map<string, VcpTrackRow>(patternStepRows.map((r) => [r.code, r]));
  const patternMineCodes = new Set<string>((data.mineWatch?.items || []).map((m) => m.code));
  const decoratePattern = (it: VcpDisplayItem): VcpDisplayItem => {
    const linked = patternTrackByCode.get(it.code);
    const track = it.track || linked?.track || 'reserve';
    return {
      ...it, track, displayGroup: track === 'reson' ? 'resonance' : 'pattern_observation',
      reserveReasons: it.reserveReasons || linked?.reserveReasons || [],
      patternQuality: it.patternQuality || linked?.patternQuality,
      patternLabel: it.patternLabel || linked?.patternLabel,
      chipShadow: it.chipShadow || linked?.chipShadow,
      smartMoneyPosDays: it.smartMoneyPosDays ?? linked?.smartMoneyPosDays,
      moneyConfirmation: it.moneyConfirmation || linked?.moneyConfirmation,
      sectorLinkTier: it.sectorLinkTier || linked?.sectorLinkTier,
      sectorLinkLabel: it.sectorLinkLabel || linked?.sectorLinkLabel,
      sectorLinkReason: it.sectorLinkReason || linked?.sectorLinkReason,
      conceptSectors: it.conceptSectors || linked?.conceptSectors,
      matchedCoreSectors: it.matchedCoreSectors || linked?.matchedCoreSectors,
      matchedWatchSectors: it.matchedWatchSectors || linked?.matchedWatchSectors,
      resonanceSector: it.resonanceSector || linked?.resonanceSector,
      preLinkAdmissionScore: it.preLinkAdmissionScore ?? linked?.preLinkAdmissionScore,
      admissionScore: it.admissionScore ?? linked?.admissionScore,
      eciLinkScore: it.eciLinkScore ?? linked?.eciLinkScore,
      bottomValidationScore: it.bottomValidationScore ?? linked?.bottomValidationScore,
      linkageEvidence: it.linkageEvidence || linked?.linkageEvidence,
      compositeScore: it.compositeScore ?? linked?.compositeScore,
      compositeRank: it.compositeRank ?? linked?.compositeRank,
      compositeComponents: it.compositeComponents || linked?.compositeComponents,
      compositeRule: it.compositeRule || linked?.compositeRule,
      entryTracking: it.entryTracking || linked?.entryTracking,
    };
  };
  const admittedPatterns = (items: VcpDisplayItem[]) => items.filter(formalPatternDisplayable)
    .filter((it) => !patternMineCodes.has(it.code));
  const legacyPatternItems = admittedPatterns((vcpForDisplay?.items || []).map(decoratePattern));
  const resonancePatternItems = (vcpForDisplay?.resonanceItems
    ? admittedPatterns(vcpForDisplay.resonanceItems.map(decoratePattern))
    : legacyPatternItems.filter((it) => it.track === 'reson'));
  const observationPatternItems = (vcpForDisplay?.observationItems
    ? admittedPatterns(vcpForDisplay.observationItems.map(decoratePattern))
    : legacyPatternItems.filter((it) => it.track !== 'reson'));
  // 后端已给出跨轨道综合排名；这里不能再按共振/观察拼接而破坏全局顺序。
  const patternDisplayItems = [...resonancePatternItems, ...observationPatternItems].sort((a, b) => {
    const rankA = a.compositeRank ?? Number.MAX_SAFE_INTEGER;
    const rankB = b.compositeRank ?? Number.MAX_SAFE_INTEGER;
    if (rankA !== rankB) return rankA - rankB;
    return (b.compositeScore ?? -1) - (a.compositeScore ?? -1);
  });

  if (!eciData || !eciData.sectors || eciData.sectors.length === 0) {
    return (
      <Card className="border-slate-200">
        <CardContent className="p-8 text-center text-slate-400">
          <Activity className="w-8 h-8 mx-auto mb-2" />
          <p>预期一致性监测数据加载中...</p>
        </CardContent>
      </Card>
    );
  }

  let sectors = [...eciData.sectors];

  if (filterLevel === 'high') sectors = sectors.filter(s => s.eci >= 65);
  else if (filterLevel === 'mid') sectors = sectors.filter(s => s.eci >= 50 && s.eci < 65);
  else if (filterLevel === 'low') sectors = sectors.filter(s => s.eci < 50);

  if (sortBy === 'eci') sectors.sort((a, b) => b.eci - a.eci);
  else if (sortBy === 'trend') {
    const order = { '↑上升': 0, '→震荡': 1, '↓下降': 2 };
    sectors.sort((a, b) => (order[a.trend as keyof typeof order] || 1) - (order[b.trend as keyof typeof order] || 1));
  }

  const indicators = eciData.indicators;
  const divergentSectors = eciData.sectors.filter((s: any) => s.eci < 50);

  // 柱状图数据
  const barData = sectors.map(s => ({
    sector: s.sector,
    eci: s.eci,
    currentCorr: s.currentCorr,
    predictedCorr: s.predictedCorr,
  }));

  const highCount = eciData.sectors.filter((s: any) => s.eci >= 65).length;
  const midCount = eciData.sectors.filter((s: any) => s.eci >= 50 && s.eci < 65).length;
  const lowCount = eciData.sectors.filter((s: any) => s.eci < 50).length;
  const risingCount = eciData.sectors.filter((s: any) => s.trend === '↑上升').length;

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex items-center justify-between flex-wrap gap-2">
        <div>
          <h2 className="text-lg font-bold flex items-center gap-2">
            <Gauge className="w-6 h-6 text-cyan-600" />
            预期一致性监测 (ECI)
          </h2>
          <p className="text-xs text-slate-500 mt-1">
            31个申万一级行业 · 6维模型 · 覆盖全部A股行业板块
          </p>
        </div>
        <Badge variant="outline" className="text-xs bg-cyan-50 text-cyan-700 border-cyan-200">
          <Activity className="w-3 h-3 mr-1" />
          {eciData.period}
        </Badge>
      </div>

      {/* ===== ① 第2步 · 圈板块工具（配合总览漏斗第2步，行内徽章与总览口径同源） ===== */}
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg border border-dashed border-orange-300 bg-orange-50/40 px-3 py-2 text-xs text-orange-800">
        <span className="text-sm font-bold">① 第2步 · 圈板块工具</span>
        <span className="text-orange-700/80">今日能投 / 扫描榜 / 底部观察池 / ECI 统计与筛选——配合总览第2步「圈板块」使用</span>
        <a href="#eci-quadrant" className="text-orange-600 underline decoration-dotted">ECI 四象限图在「板块」栏目 ↗</a>
        {data.eciUniverse && (
          <span className="w-full text-[10px] text-cyan-700" title={data.eciUniverse.note}>
            同池ECI：行业 {data.eciUniverse.coverage.industryReady}/{data.eciUniverse.coverage.industryTotal} · 大概念 {data.eciUniverse.coverage.conceptReady}/{data.eciUniverse.coverage.conceptTotal}；个股排序权重 ECI ±6，底部验证 +2/+4，不改入选资格
            {data.eciUniverse.stale && `；历史日期 ${data.eciUniverse.trade_date} ≠ 资金榜 ${data.eciUniverse.expectedDate}，本次同池横截面分停用，一级母行业旁证保留`}
          </span>
        )}
      </div>

      {/* 今日能投板块（数据依据：bottomWatch × ECI × 资金节奏 × 扫描榜）；层级服从：窗口关闭时标灰降级 */}
      {data.actionableSectors && (
        <Card id="actionable-eci" className={`border-emerald-300 shadow-sm ${data.longWindow?.window === 'closed' ? 'opacity-60 grayscale' : ''}`}>
          <CardContent className="p-3">
            <div className="flex items-center gap-2 mb-1.5 flex-wrap">
              <span className="text-xs font-bold text-emerald-700">🎯 今日能投板块</span>
              <span className="text-[10px] text-slate-400">{data.actionableSectors.trade_date} · 优先级：双确认 &gt; 🔥双档 &gt; 60日档 &gt; 30日档；资金节奏转流出/持续流出与扫描榜高潮风险一票否决</span>
              {data.longWindow?.window === 'closed' && (
                <Badge className="bg-slate-500 text-white text-[10px] border-0">窗口未开，信号仅观察</Badge>
              )}
              {data.longWindow?.window === 'half' && (
                <Badge className="bg-amber-400 text-white text-[10px] border-0">半窗·谨慎关注</Badge>
              )}
              <span className="text-[10px] text-emerald-600/80 w-full">口径关系：能投名单 = 总览第1步趋势轴的输入之一（趋势轴 = 能投 ∪ 底部积聚 ∪ 吸筹⭐观察）</span>
            </div>
            {data.actionableSectors.items.length > 0 ? (
              <div className="flex flex-wrap gap-1.5">
                {data.actionableSectors.items.map((it) => (
                  <Badge key={`${it.sector}-${it.subSector || 'main'}`} className={`text-[11px] border-0 ${
                    it.priority === 1 ? 'bg-red-500 text-white' :
                    it.priority === 2 ? 'bg-orange-400 text-white' :
                    it.priority === 3 ? 'bg-indigo-400 text-white' : 'bg-teal-400 text-white'
                  }`} title={`${it.sector}${it.subSector ? `／${it.subSector}` : ''}：${it.reasons.join('；')}`}>
                    {it.priority === 1 && '✅'}{it.subSector || it.sector}
                  </Badge>
                ))}
              </div>
            ) : (
              <p className="text-[11px] text-slate-400">今日无能投板块（名单为空或全部被否决）</p>
            )}
            {data.actionableSectors.vetoed.length > 0 && (
              <p className="text-[10px] text-slate-400 mt-1.5">
                否决：{data.actionableSectors.vetoed.map(v => `${v.sector}（${v.veto}）`).join('；')}
              </p>
            )}
          </CardContent>
        </Card>
      )}

      {/* 板块资金扫描榜 */}
      {data.sectorScan && data.sectorScan.items && data.sectorScan.items.length > 0 && (
        <Card id="sector-scan" className="border-indigo-200 shadow-sm">
          <CardHeader className="pb-2">
            <div className="flex items-center justify-between flex-wrap gap-2">
              <CardTitle className="text-sm font-bold flex items-center gap-2">
                <Radar className="w-4 h-4 text-indigo-500" />
                板块资金扫描榜
              </CardTitle>
              <Badge variant="outline" className="text-xs bg-indigo-50 text-indigo-700 border-indigo-200">
                {data.sectorScan.trade_date}
              </Badge>
            </div>
            {data.sectorScan.summary && (
              <p className="text-[11px] text-indigo-800 bg-indigo-50 rounded-md px-2 py-1.5 mt-1 leading-relaxed">
                {data.sectorScan.summary}
              </p>
            )}
          </CardHeader>
          <CardContent>
            <div className="overflow-x-auto max-h-80 overflow-y-auto">
              <table className="w-full text-xs min-w-[560px]">
                <thead className="sticky top-0 bg-white z-10">
                  <tr className="text-slate-500 border-b border-slate-200">
                    <th className="text-left py-1.5 font-medium">行业</th>
                    <th className="text-right font-medium">连续天数</th>
                    <th className="text-right font-medium">今日净流入</th>
                    <th className="text-right font-medium">5日净流入</th>
                    <th className="text-right font-medium">板块涨跌</th>
                    <th className="text-left font-medium pl-3">吸筹个股</th>
                    <th className="text-right font-medium">状态</th>
                  </tr>
                </thead>
                <tbody>
                  {data.sectorScan.items.map((it: any) => (
                    <tr key={it.sector} className={`border-b border-slate-50 hover:bg-slate-50/60 ${it.tier === 'high' ? 'opacity-50' : ''}${hlRow(it.sector)}`}>
                      <td className="py-1.5 font-medium text-slate-700">
                        {it.tier === 'core' && <span title="⭐低位核心信号（距60日高点回撤≥3%且近20日涨幅≤10%）">⭐</span>}
                        {it.sector}{funnelBadges(it.sector)}
                        {alignedEciBySector.get(it.sector)?.eci != null && (
                          <span className="ml-1 text-[9px] text-cyan-600" title={data.eciUniverse?.note}>
                            ECI {alignedEciBySector.get(it.sector).eci}·{alignedEciBySector.get(it.sector).adjustment >= 0 ? '+' : ''}{alignedEciBySector.get(it.sector).adjustment}
                          </span>
                        )}
                        {it.histLow && <span className="ml-1 text-[9px] text-green-600" title={`🟢历史低位：一年分位 ${it.histPct}%（≤30%）或距250日高点 ${it.distHigh250}%（回撤≥20%）`}>🟢历史低位</span>}
                        {it.lowVol && <span className="ml-1 text-[9px] text-indigo-500" title="缩量：近5日均额/前5日均额<0.8">缩量</span>}
                      </td>
                      <td className="text-right">
                        {it.consecutiveDays > 0
                          ? <span className="text-emerald-600 font-semibold">{it.consecutiveDays}天</span>
                          : <span className="text-slate-300">-</span>}
                      </td>
                      <td className={`text-right font-semibold ${it.netInflow1d >= 0 ? 'text-red-500' : 'text-emerald-600'}`}>
                        {it.netInflow1d >= 0 ? '+' : ''}{it.netInflow1d}亿
                      </td>
                      <td className={`text-right ${it.netInflow5d >= 0 ? 'text-red-500' : 'text-emerald-600'}`}>
                        {it.netInflow5d >= 0 ? '+' : ''}{it.netInflow5d}亿
                      </td>
                      <td className={`text-right ${it.sectorPctChg >= 0 ? 'text-red-500' : 'text-emerald-600'}`}>
                        {it.sectorPctChg >= 0 ? '+' : ''}{it.sectorPctChg}%
                      </td>
                      <td className="pl-3">
                        <div className="flex flex-col gap-0.5">
                          {(it.stocks || []).map((s: any) => (
                            <span key={s.code} className="text-[10px] text-slate-600 whitespace-nowrap">
                              {s.name}
                              <span className={`ml-1 font-semibold ${s.pctChg >= 0 ? 'text-red-500' : 'text-emerald-600'}`}>
                                {s.pctChg >= 0 ? '+' : ''}{s.pctChg}%
                              </span>
                            </span>
                          ))}
                        </div>
                      </td>
                      <td className="text-right">
                        <Badge
                          className={`text-[10px] border-0 ${SCAN_STATUS_COLORS[it.status] || SCAN_STATUS_COLORS['无信号']}`}
                          title={it.distHigh !== undefined ? `距60日高点 ${it.distHigh}%${it.ret20 != null ? `，近20日 ${it.ret20 >= 0 ? '+' : ''}${it.ret20}%` : ''}${it.histPct != null ? `，一年分位 ${it.histPct}%` : ''}` : undefined}
                        >
                          {it.status}
                        </Badge>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <p className="text-[10px] text-slate-400 mt-1.5">主力净流入=特大单+大单买入-卖出（Tushare 口径）；底部积聚分 30 日/60 日双档：持续净流入且行业/概念价格处于长期低位，双档同时命中为🔥共振；吸筹中=资金连续流入但价格未动，启动确认=资金流入+当日大涨，高潮风险=连续流入+5日涨幅过热；低位关注=历史低位（一年分位≤30%或距250日高点回撤≥20%）+连续净流入≥2天但涨幅温和</p>
            {data.sectorScan.note && (
              <p className="text-[10px] text-slate-400 mt-1">{data.sectorScan.note}</p>
            )}
          </CardContent>
        </Card>
      )}

      {/* 底部资金积聚监测（30日/60日双档） */}
      {data.bottomWatch && (() => {
        const bw = data.bottomWatch;
        const groups = (['行业', '概念'] as const).flatMap(sectorType => {
          const typedItems = bw.items.filter(i => (i.sectorType || '行业') === sectorType);
          const prefix = sectorType === '概念' ? '大概念' : '行业';
          return [
            { key: `${sectorType}-both`, label: `${prefix} · 🔥 双档共振（30日+60日，最扎实）`, items: typedItems.filter(i => i.both), cls: 'text-orange-700' },
            { key: `${sectorType}-d30`, label: `${prefix} · 30日档（较新积聚）`, items: typedItems.filter(i => i.hit30 && !i.hit60), cls: 'text-teal-700' },
            { key: `${sectorType}-d60`, label: `${prefix} · 60日档（长期缓慢吸筹）`, items: typedItems.filter(i => i.hit60 && !i.hit30), cls: 'text-indigo-700' },
          ].filter(g => g.items.length > 0);
        });
        const flowCell = (v?: number, ratio?: number) => (
          v === undefined ? <span className="text-slate-300">—</span> : (
            <>
              <span className={`font-semibold ${v >= 0 ? 'text-red-500' : 'text-emerald-600'}`}>
                {v >= 0 ? '+' : ''}{v}亿
              </span>
              {ratio !== undefined && <span className="text-slate-400 ml-1">{ratio}%天数</span>}
            </>
          )
        );
        return (
        <Card id="bottom-watch" className="border-teal-200 shadow-sm">
          <CardHeader className="pb-2">
            <div className="flex items-center justify-between flex-wrap gap-2">
              <CardTitle className="text-sm font-bold flex items-center gap-2">
                <Sprout className="w-4 h-4 text-teal-600" />
                底部资金积聚监测（行业＋大概念 · 30日 / 60日双档）
              </CardTitle>
              <Badge variant="outline" className="text-xs bg-teal-50 text-teal-700 border-teal-200">
                {bw.trade_date}
              </Badge>
            </div>
            {bw.summary && (
              <p className="text-[11px] text-teal-800 bg-teal-50 rounded-md px-2 py-1.5 mt-1 leading-relaxed">
                {bw.summary}
              </p>
            )}
            {bw.note && (
              <p className="text-[11px] text-slate-500 bg-slate-50 rounded-md px-2 py-1.5 mt-1">
                {bw.note}
              </p>
            )}
            {bw.freshness && bw.freshness.length > 0 && (
              <p className="text-[11px] text-slate-500 mt-1 leading-relaxed">
                积聚新鲜度：
                {bw.freshness.map((f: any, i: number) => (
                  <span key={`${f.sectorType || '行业'}:${f.sector}`}>
                    {i > 0 && '；'}
                    <span className="text-slate-700 font-medium">{f.sectorType === '概念' ? '[概念] ' : ''}{f.sector}</span>
                    <span className="text-slate-400"> 首触{f.firstSeen}·连续{f.streakDays}天</span>
                    <span className={f.stage === '新进入积聚' ? 'text-teal-600' : f.stage === '积聚已久' ? 'text-amber-600' : 'text-slate-500'}>
                      （{f.stage}）
                    </span>
                  </span>
                ))}
                <span className="text-slate-300"> · ≤5天为早期可跟踪，&gt;15天临近启动或陷阱</span>
              </p>
            )}
          </CardHeader>
          <CardContent>
            {groups.length > 0 ? (
              <div className="overflow-x-auto space-y-3">
                {groups.map(g => (
                  <div key={g.key}>
                    <p className={`text-[11px] font-bold mb-1 ${g.cls}`}>{g.label}（{g.items.length}）</p>
                    <table className="w-full text-xs min-w-[640px]">
                      <thead>
                        <tr className="text-slate-500 border-b border-slate-200">
                          <th className="text-left py-1 font-medium">板块</th>
                          <th className="text-right font-medium">30日净流入</th>
                          <th className="text-right font-medium">60日净流入</th>
                          <th className="text-right font-medium">价格底部分位</th>
                          <th className="text-right font-medium">近5日净流入</th>
                          <th className="text-left font-medium pl-3">率先走强龙头</th>
                        </tr>
                      </thead>
                      <tbody>
                        {g.items.map((it: any) => (
                          <tr key={`${it.sectorType || '行业'}:${it.sector}`} className={`border-b border-slate-50 hover:bg-slate-50/60 align-top${hlRow(it.sector)}`}>
                            <td className="py-1.5 font-medium text-slate-700">
                              <span className={`mr-1 text-[9px] rounded px-1 ${it.sectorType === '概念' ? 'bg-violet-100 text-violet-700' : 'bg-cyan-100 text-cyan-700'}`}>{it.sectorType || '行业'}</span>
                              {it.sector}{funnelBadges(it.sector)}
                              {alignedEciBySector.get(it.sector)?.eci != null && (
                                <span className="ml-1 text-[9px] text-cyan-600" title="与第2步同池ECI；用于对应个股的排序加减分">
                                  ECI {alignedEciBySector.get(it.sector).eci}
                                </span>
                              )}
                              {it.dualConfirm && (
                                <span className="ml-1 text-[9px] bg-amber-100 text-amber-700 rounded px-1 font-bold">双确认</span>
                              )}
                              {it.streakDays !== undefined && (
                                <span className="ml-1 text-[9px] text-slate-400">连续{it.streakDays}天</span>
                              )}
                            </td>
                            <td className="text-right">{flowCell(it.inflow30d, it.positiveRatio30)}</td>
                            <td className="text-right">{flowCell(it.inflow60d, it.positiveRatio60)}</td>
                            <td className="text-right">
                              <span className={it.pricePosition < 0.4 ? 'text-teal-600 font-semibold' : 'text-slate-500'}>
                                {(it.pricePosition * 100).toFixed(0)}%
                              </span>
                            </td>
                            <td className={`text-right ${it.inflow5d >= 0 ? 'text-red-500' : 'text-emerald-600'}`}>
                              {it.inflow5d >= 0 ? '+' : ''}{it.inflow5d}亿
                            </td>
                            <td className="pl-3">
                              <div className="flex flex-col gap-1">
                                {(it.leaders || []).map((l: any) => (
                                  <div key={l.code} className="text-[10px]">
                                    <span className="text-slate-700 font-medium">{l.name}</span>
                                    <span className={`ml-1 font-semibold ${l.pctChg >= 0 ? 'text-red-500' : 'text-emerald-600'}`}>
                                      {l.pctChg >= 0 ? '+' : ''}{l.pctChg}%
                                    </span>
                                    <span className="ml-1 text-slate-400">{l.strength}</span>
                                  </div>
                                ))}
                                {(!it.leaders || it.leaders.length === 0) && (
                                  <span className="text-[10px] text-slate-300">暂无个股确认走强</span>
                                )}
                              </div>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                ))}
              </div>
            ) : (
              !bw.note && (
                <p className="text-xs text-slate-400 py-3 text-center">当前无符合条件的板块，监测持续进行中</p>
              )
            )}
            <p className="text-[10px] text-slate-400 mt-2">行业与大概念分别判定、分别排名（两档规则相同）：窗口累计净流入&gt;0且≥窗口成交额0.5%；净流入天数占比≥50%；价格底部分位&lt;40%（成分股等权累计收益的长期分位）；近5日仍净流入。概念按THS真实成分逐日聚合，同一股票可计入多个概念；双档共振=30日与60日同时命中。</p>
            {bw.coverage && <p className="text-[10px] text-slate-400 mt-1">样本覆盖：行业{bw.coverage.industryDays}日；大概念{bw.coverage.conceptDays}日／监测池{bw.coverage.conceptUniverse}个。历史不足的方向不判定、不补0。</p>}
          </CardContent>
        </Card>
        );
      })()}

      {/* 统计概览 */}
      <div className="grid grid-cols-2 md:grid-cols-5 gap-3">
        <Card className="border-slate-200">
          <CardContent className="p-3 text-center">
            <p className="text-xl font-bold text-slate-800">{eciData.totalIndustries}</p>
            <p className="text-[10px] text-slate-500">检测行业</p>
          </CardContent>
        </Card>
        <Card className="border-emerald-200 bg-emerald-50">
          <CardContent className="p-3 text-center">
            <p className="text-xl font-bold text-emerald-600">{highCount}</p>
            <p className="text-[10px] text-emerald-700">强预期一致</p>
            <p className="text-[9px] text-emerald-500">ECI ≥ 65</p>
          </CardContent>
        </Card>
        <Card className="border-amber-200 bg-amber-50">
          <CardContent className="p-3 text-center">
            <p className="text-xl font-bold text-amber-600">{midCount}</p>
            <p className="text-[10px] text-amber-700">中等预期</p>
            <p className="text-[9px] text-amber-500">ECI 50~65</p>
          </CardContent>
        </Card>
        <Card className="border-red-200 bg-red-50">
          <CardContent className="p-3 text-center">
            <p className="text-xl font-bold text-red-600">{lowCount}</p>
            <p className="text-[10px] text-red-700">预期分化</p>
            <p className="text-[9px] text-red-500">ECI &lt; 50</p>
          </CardContent>
        </Card>
        <Card className="border-blue-200 bg-blue-50">
          <CardContent className="p-3 text-center">
            <p className="text-xl font-bold text-blue-600">{risingCount}</p>
            <p className="text-[10px] text-blue-700">一致性上升</p>
            <p className="text-[9px] text-blue-500">趋势↑</p>
          </CardContent>
        </Card>
      </div>

      {/* 六维指标说明 */}
      <div className="grid grid-cols-2 md:grid-cols-3 lg:grid-cols-6 gap-2">
        {Object.entries(indicators).map(([key, info]: [string, any]) => {
          const Icon = INDICATOR_ICONS[key] || Activity;
          const color = INDICATOR_COLORS[key] || '#64748b';
          return (
            <Card key={key} className="border-slate-200 shadow-sm">
              <CardContent className="p-2.5">
                <div className="flex items-center gap-1.5 mb-1">
                  <Icon className="w-3.5 h-3.5" style={{ color }} />
                  <span className="text-[11px] font-bold text-slate-700">{info.name}</span>
                  <span className="text-[9px] text-slate-400 ml-auto">{info.weight}</span>
                </div>
                <p className="text-[9px] text-slate-500 leading-tight">{info.desc}</p>
              </CardContent>
            </Card>
          );
        })}
      </div>
      {eciData.note && (
        <p className="text-[10px] text-slate-400 -mt-4">{eciData.note}</p>
      )}

      {/* 筛选排序 */}
      <div className="flex items-center gap-3 flex-wrap">
        <div className="flex items-center gap-1">
          <Filter className="w-3.5 h-3.5 text-slate-400" />
          <span className="text-xs text-slate-500">筛选:</span>
          {[
            { key: 'all', label: `全部(${eciData.totalIndustries})` },
            { key: 'high', label: `强预期(${highCount})` },
            { key: 'mid', label: `中等(${midCount})` },
            { key: 'low', label: `分化(${lowCount})` },
          ].map(f => (
            <button
              key={f.key}
              onClick={() => setFilterLevel(f.key as any)}
              className={`text-xs px-2 py-1 rounded-md transition-colors ${
                filterLevel === f.key ? 'bg-cyan-500 text-white' : 'bg-slate-100 text-slate-600 hover:bg-slate-200'
              }`}
            >
              {f.label}
            </button>
          ))}
        </div>
        <div className="flex items-center gap-1">
          <SortDesc className="w-3.5 h-3.5 text-slate-400" />
          <span className="text-xs text-slate-500">排序:</span>
          {[
            { key: 'eci', label: 'ECI得分' },
            { key: 'trend', label: '趋势方向' },
          ].map(s => (
            <button
              key={s.key}
              onClick={() => setSortBy(s.key as any)}
              className={`text-xs px-2 py-1 rounded-md transition-colors ${
                sortBy === s.key ? 'bg-cyan-500 text-white' : 'bg-slate-100 text-slate-600 hover:bg-slate-200'
              }`}
            >
              {s.label}
            </button>
          ))}
        </div>
      </div>

      {/* ECI柱状图 - 垂直排列，31个行业全部显示 */}
      <Card className="border-slate-200 shadow-sm">
        <CardHeader className="pb-2">
          <CardTitle className="text-sm font-bold">31行业ECI得分排名（可横向滚动查看全部）</CardTitle>
        </CardHeader>
        <CardContent>
          <div className="overflow-x-auto">
            <div style={{ minWidth: '900px' }}>
              <ResponsiveContainer width="100%" height={320}>
                <BarChart data={barData} margin={{ left: 10, right: 10, bottom: 60 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                  <XAxis
                    dataKey="sector"
                    type="category"
                    tick={{ fontSize: 10 }}
                    angle={-45}
                    textAnchor="end"
                    height={80}
                    interval={0}
                  />
                  <YAxis type="number" domain={[0, 100]} tick={{ fontSize: 11 }} />
                  <Tooltip
                    formatter={(_value: number, _name: string, props: any) => {
                      const d = props.payload;
                      return [`ECI:${d.eci} 当前一致性:${(d.currentCorr*100).toFixed(1)}% 预测:${(d.predictedCorr*100).toFixed(1)}%`, d.sector];
                    }}
                    contentStyle={{ fontSize: 12 }}
                  />
                  <Bar dataKey="eci" barSize={20} radius={[4, 4, 0, 0]}>
                    {barData.map((d, i) => {
                      const color = d.eci >= 65 ? '#22c55e' : d.eci >= 50 ? '#f59e0b' : '#ef4444';
                      return <Cell key={i} fill={color} />;
                    })}
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
            </div>
          </div>
          <p className="text-[10px] text-slate-400 text-center mt-1">绿色=强预期 黄色=中等 红色=分化 | 左右滑动或缩小页面查看全部31个行业</p>
        </CardContent>
      </Card>

      {/* 分化行业龙头专区 */}
      {divergentSectors.length > 0 && (
        <Card className="border-red-200 shadow-sm">
          <CardHeader className="pb-2">
            <CardTitle className="text-sm font-bold flex items-center gap-2 text-red-700">
              <AlertTriangle className="w-4 h-4" />
              预期分化行业 — 龙头个股参考（ECI &lt; 50）
            </CardTitle>
          </CardHeader>
          <CardContent className="space-y-3">
            {divergentSectors.map((s: any) => (
              <div key={s.sector} className="rounded-lg border border-red-100 bg-red-50/50 p-3">
                <div className="flex items-center justify-between mb-2">
                  <div className="flex items-center gap-2">
                    <span className="font-bold text-slate-800">{s.sector}</span>{funnelBadges(s.sector)}
                    <Badge className="text-[10px] bg-red-500 text-white border-0">ECI {s.eci}</Badge>
                    <Badge className="text-[10px] bg-red-100 text-red-600 border-0">
                      {s.trend}
                    </Badge>
                  </div>
                  <span className="text-xs text-slate-500">
                    当前一致性: {(s.currentCorr * 100).toFixed(1)}% → 预测: {(s.predictedCorr * 100).toFixed(1)}%
                  </span>
                </div>

                {s.leaders ? (
                  <div className="grid grid-cols-3 gap-3 text-xs">
                    <div className="bg-white rounded-lg p-2 border border-amber-200">
                      <div className="flex items-center gap-1 text-amber-600 mb-1">
                        <Crown className="w-3.5 h-3.5" />
                        <span className="font-semibold">市值龙头</span>
                      </div>
                      <p className="font-bold text-slate-800">{s.leaders.mvLeader.name}</p>
                      <p className="text-[10px] text-slate-500">{s.leaders.mvLeader.code} · {s.leaders.mvLeader.mv}</p>
                    </div>
                    <div className="bg-white rounded-lg p-2 border border-emerald-200">
                      <div className="flex items-center gap-1 text-emerald-600 mb-1">
                        <Trophy className="w-3.5 h-3.5" />
                        <span className="font-semibold">近一月领涨</span>
                      </div>
                      <p className="font-bold text-slate-800">{s.leaders.gainLeader.name}</p>
                      <p className="text-[10px] text-emerald-600 font-semibold">{s.leaders.gainLeader.return}</p>
                    </div>
                    <div className="bg-white rounded-lg p-2 border border-red-200">
                      <div className="flex items-center gap-1 text-red-600 mb-1">
                        <TrendDown className="w-3.5 h-3.5" />
                        <span className="font-semibold">近一月领跌</span>
                      </div>
                      <p className="font-bold text-slate-800">{s.leaders.lossLeader.name}</p>
                      <p className="text-[10px] text-red-600 font-semibold">{s.leaders.lossLeader.return}</p>
                    </div>
                  </div>
                ) : (
                  <p className="text-xs text-slate-400">龙头数据获取中...</p>
                )}

                {/* 操作建议 */}
                <div className="mt-2 bg-white/80 rounded px-2 py-1.5 text-[11px] text-amber-900 flex items-start gap-1.5">
                  <Lightbulb className="w-3.5 h-3.5 text-amber-500 shrink-0 mt-0.5" />
                  <span>{s.advice}</span>
                </div>
              </div>
            ))}
          </CardContent>
        </Card>
      )}

      {/* 行业详细卡片 */}
      <div className="space-y-3">
        {sectors.map((s: any, i: number) => {
          const level = getECILevel(s.eci);
          const TrendIcon = TREND_ICONS[s.trend] || Minus;
          const trendColor = TREND_COLORS[s.trend] || '#94a3b8';
          const currentLevel = getCorrLevel(s.currentCorr);
          const predictedLevel = getCorrLevel(s.predictedCorr);
          const isMyHolding = MY_HOLDING_SECTORS.includes(s.sector);
          const isDivergent = s.eci < 50;

          return (
            <Card
              key={s.sector}
              className={`border shadow-sm transition-all hover:shadow-md ${
                isMyHolding ? 'border-pink-300 ring-1 ring-pink-100' :
                isDivergent ? 'border-red-200' : level.border
              }`}
            >
              <CardContent className="p-4">
                <div className="flex items-center justify-between mb-3">
                  <div className="flex items-center gap-2 flex-wrap">
                    <span className="text-lg font-bold text-slate-400 w-7">{i + 1}</span>
                    <span className="font-bold text-slate-800 text-base">{s.sector}</span>{funnelBadges(s.sector)}
                    {isMyHolding && (
                      <Badge className="text-[10px] bg-pink-500 text-white border-0">
                        <Star className="w-2.5 h-2.5 mr-0.5" />持仓
                      </Badge>
                    )}
                    {s.fundAccum && (
                      <Badge className="text-[10px] bg-teal-600 text-white border-0">资金积聚中</Badge>
                    )}
                    {isDivergent && (
                      <Badge className="text-[10px] bg-red-500 text-white border-0">分化</Badge>
                    )}
                    <Badge className={`text-[10px] ${level.bg} ${level.color} border-0`}>
                      {level.label}
                    </Badge>
                  </div>
                  <div className="flex items-center gap-3">
                    <div className="text-right">
                      <span className="text-2xl font-bold text-slate-800">{s.eci}</span>
                      <span className="text-xs text-slate-400 ml-1">ECI</span>
                      {typeof s.change5d === 'number' && (
                        <div className={`text-[10px] font-semibold ${s.change5d >= 0 ? 'text-red-500' : 'text-emerald-600'}`}>
                          {s.change5d >= 0 ? `▲+${s.change5d.toFixed(1)}` : `▼${s.change5d.toFixed(1)}`}
                          <span className="text-slate-400 font-normal"> 5日</span>
                        </div>
                      )}
                    </div>
                    <div className="flex flex-col items-center">
                      <TrendIcon className="w-5 h-5" style={{ color: trendColor }} />
                      <span className="text-[9px]" style={{ color: trendColor }}>{s.trend.replace(/[↑↓→]/, '')}</span>
                    </div>
                  </div>
                </div>

                {/* 六维得分条 */}
                <div className="grid grid-cols-3 md:grid-cols-6 gap-2 mb-3">
                  {[
                    { key: 'volConvergence', label: '波动收敛', val: s.volConvergence, max: 15, color: '#3b82f6' },
                    { key: 'fundConcentration', label: '资金集中', val: s.fundConcentration, max: 15, color: '#8b5cf6' },
                    { key: 'trendSync', label: '趋势同步', val: s.trendSync, max: 15, color: '#f59e0b' },
                    { key: 'consistencyMomentum', label: '一致性动量', val: s.consistencyMomentum, max: 15, color: '#22c55e' },
                    { key: 'activity', label: '成交活跃', val: s.activity, max: 15, color: '#ec4899' },
                    { key: 'policy', label: '政策景气', val: s.policy, max: 15, color: '#06b6d4' },
                  ].map(dim => (
                    <div key={dim.key}>
                      <div className="flex justify-between text-[10px] text-slate-500 mb-0.5">
                        <span>{dim.label}</span>
                        <span style={{ color: dim.color }} className="font-semibold">{dim.val}</span>
                      </div>
                      <div className="h-1.5 bg-slate-100 rounded-full overflow-hidden">
                        <div className="h-full rounded-full transition-all" style={{ width: `${(dim.val / dim.max) * 100}%`, backgroundColor: dim.color }} />
                      </div>
                    </div>
                  ))}
                </div>

                {/* 当前→预测 + 操作建议 */}
                <div className="flex flex-col md:flex-row md:items-center gap-2 md:gap-4">
                  <div className="flex items-center gap-2 text-xs shrink-0">
                    <span className="text-slate-500">当前:</span>
                    <span className="font-semibold" style={{ color: currentLevel.color }}>{(s.currentCorr * 100).toFixed(1)}%</span>
                    <ArrowRight className="w-3 h-3 text-slate-400" />
                    <span className="text-slate-500">预测:</span>
                    <span className="font-semibold" style={{ color: predictedLevel.color }}>{(s.predictedCorr * 100).toFixed(1)}%</span>
                    <span className="text-[10px] text-slate-400 ml-1">({s.stocks}只样本)</span>
                  </div>
                  <div className="flex-1 bg-gradient-to-r from-amber-50 to-orange-50 border border-amber-200 rounded-lg px-3 py-2 flex items-start gap-2">
                    <Lightbulb className="w-4 h-4 text-amber-500 shrink-0 mt-0.5" />
                    <div className="text-[11px] text-amber-900 leading-relaxed">
                      {s.advice.split(' | ').map((part: string, idx: number) => (
                        <span key={idx}>
                          {idx > 0 && <span className="text-amber-300 mx-1">|</span>}
                          {part}
                        </span>
                      ))}
                    </div>
                  </div>
                </div>
              </CardContent>
            </Card>
          );
        })}
      </div>

      {/* VCP 波动收缩监测：只放宽指数侧，个股形态精扫不变 */}
      {data.vcpWatch && (
        <Card className="border-emerald-200 shadow-sm">
          <CardHeader className="pb-2">
            <div className="flex items-center justify-between flex-wrap gap-2">
              <CardTitle className="text-sm font-bold flex items-center gap-2">
                <Waves className="w-4 h-4 text-emerald-500" />
                VCP 波动收缩监测
                <span className="text-[10px] font-normal text-slate-400">
                  🟢{data.vcpWatch.stats?.green ?? 0} 🟡{data.vcpWatch.stats?.yellow ?? 0} · 共监测{data.vcpWatch.stats?.total ?? 0}个板块
                  {data.vcpWatch.stats?.conceptMonitored != null && ` · 概念${data.vcpWatch.stats.conceptMonitored}/${data.vcpWatch.stats.conceptTotal ?? 0}（短历史${data.vcpWatch.stats.conceptShortHistory ?? 0}）`}
                </span>
              </CardTitle>
              <Badge variant="outline" className="text-xs bg-emerald-50 text-emerald-700 border-emerald-200">
                {data.vcpWatch.trade_date}
              </Badge>
            </div>
            <p className="text-[10px] text-slate-400 mt-1">{data.vcpWatch.note}</p>
          </CardHeader>
          <CardContent>
            {data.vcpWatch.items && data.vcpWatch.items.length > 0 ? (
              <div className="overflow-x-auto">
                <table className="w-full text-xs min-w-[720px]">
                  <thead>
                    <tr className="text-slate-500 border-b border-slate-200">
                      <th className="text-left py-1.5 font-medium">板块</th>
                      <th className="text-right font-medium">20日波动率</th>
                      <th className="text-right font-medium">波动率分位</th>
                      <th className="text-right font-medium">成交收缩比</th>
                      <th className="text-right font-medium">窄幅+缩量龙头</th>
                      <th className="text-center font-medium">信号</th>
                      <th className="text-left font-medium pl-3">代表龙头</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.vcpWatch.items.map((r: any) => {
                      const open = openVcp === r.code;
                      const reps = (r.leaders || []).filter((l: any) => l.narrow && l.shrink);
                      const repTxt = (reps.length ? reps : (r.leaders || [])).slice(0, 2).map((l: any) => l.name).join('、');
                      return [
                        <tr
                          key={r.code}
                          className={`border-b border-slate-50 cursor-pointer hover:bg-emerald-50/40 ${open ? 'bg-emerald-50/60' : ''}`}
                          onClick={() => setOpenVcp(open ? null : r.code)}
                        >
                          <td className="py-1.5 font-medium text-slate-700">
                            <span className={`text-[9px] rounded px-1 mr-1 ${r.kind === '概念' ? 'bg-violet-100 text-violet-600' : 'bg-cyan-100 text-cyan-700'}`}>{r.kind}</span>
                            {r.name}
                            {r.signal === '⚪' && <span className="text-[9px] text-slate-300 ml-1">对照</span>}
                          </td>
                          <td className="text-right">{r.vol20}%</td>
                          <td className={`text-right font-semibold ${r.volPct < 35 ? 'text-emerald-600' : r.volPct < 50 ? 'text-amber-500' : 'text-slate-500'}`}>
                            {r.volPct}%{r.shortHistory && <span className="block text-[9px] font-normal text-amber-500">短历史·{r.historyDays}日</span>}
                          </td>
                          <td className={`text-right ${r.amtRatio != null && r.amtRatio < 0.85 ? 'text-emerald-600 font-semibold' : 'text-slate-500'}`}>
                            {r.amtRatio != null ? r.amtRatio : '—'}
                          </td>
                          <td className="text-right">{r.nHit}/{r.nLeaders}</td>
                          <td className="text-center text-sm">{r.signal}</td>
                          <td className="pl-3 text-slate-600">{repTxt}</td>
                        </tr>,
                        open && (
                          <tr key={r.code + '-detail'} className="border-b border-slate-100">
                            <td colSpan={7} className="bg-slate-50/60 px-3 py-2">
                              <table className="w-full text-[11px]">
                                <thead>
                                  <tr className="text-slate-400">
                                    <th className="text-left font-medium py-1">股票</th>
                                    <th className="text-right font-medium">20日波动率</th>
                                    <th className="text-right font-medium">年分位</th>
                                    <th className="text-right font-medium">振幅比</th>
                                    <th className="text-right font-medium">量比</th>
                                    <th className="text-center font-medium">窄幅&lt;0.85</th>
                                    <th className="text-center font-medium">缩量&lt;0.85</th>
                                  </tr>
                                </thead>
                                <tbody>
                                  {(r.leaders || []).map((l: any) => (
                                    <tr key={l.code} className="border-t border-slate-100">
                                      <td className="py-1 text-slate-700">{l.name}<span className="text-[9px] text-slate-400 ml-1">{l.code}</span></td>
                                      <td className="text-right">{l.vol20}%</td>
                                      <td className={`text-right ${l.volPct < 35 ? 'text-emerald-600 font-semibold' : 'text-slate-500'}`}>{l.volPct}%</td>
                                      <td className={`text-right ${l.ampRatio < 0.85 ? 'text-emerald-600 font-semibold' : 'text-slate-500'}`}>{l.ampRatio}</td>
                                      <td className={`text-right ${l.volRatio < 0.85 ? 'text-emerald-600 font-semibold' : 'text-slate-500'}`}>{l.volRatio}</td>
                                      <td className="text-center">{l.narrow ? '✅' : <span className="text-slate-300">—</span>}</td>
                                      <td className="text-center">{l.shrink ? '✅' : <span className="text-slate-300">—</span>}</td>
                                    </tr>
                                  ))}
                                </tbody>
                              </table>
                            </td>
                          </tr>
                        ),
                      ];
                    })}
                  </tbody>
                </table>
              </div>
            ) : (
              <p className="text-xs text-slate-400 py-3 text-center">本期无共振信号且暂无对照数据</p>
            )}
            <div className="mt-4 pt-3 border-t border-emerald-100">
              <p className="text-xs font-semibold text-slate-600 mb-2">杯柄监测 · 指数放宽口径</p>
              {data.vcpWatch.cupItems && data.vcpWatch.cupItems.length > 0 ? (
                <div className="overflow-x-auto">
                  <table className="w-full text-[11px] min-w-[780px]">
                    <thead><tr className="text-slate-400 border-b border-slate-100">
                      <th className="text-left py-1 font-medium">板块/概念</th><th className="text-right font-medium">杯深</th>
                      <th className="text-right font-medium">柄日/振幅</th><th className="text-right font-medium">柄/杯量比</th>
                      <th className="text-right font-medium">枢轴</th><th className="text-right font-medium">距枢轴</th>
                      <th className="text-right font-medium">突破放量状态</th>
                    </tr></thead>
                    <tbody>{data.vcpWatch.cupItems.map((r) => (
                      <tr key={r.code} className="border-t border-slate-50">
                        <td className="py-1.5 text-slate-700">{r.name}<span className="text-[9px] text-slate-400 ml-1">{r.kind}</span></td>
                        <td className="text-right">{r.cupDepth}%</td><td className="text-right">{r.days}日 / {r.amplitude}%</td>
                        <td className="text-right">{r.volRatio}</td><td className="text-right">{r.pivot}</td><td className="text-right">{r.distPct}%</td>
                        <td className={`text-right ${r.breakout ? 'text-emerald-600 font-semibold' : 'text-slate-500'}`}>
                          {r.breakout ? `已突破 · ${r.breakoutVolX}×柄量` : `待收盘≥枢轴且量≥1.5×柄量（${r.volConfirm}）`}
                        </td>
                      </tr>
                    ))}</tbody>
                  </table>
                  <p className="text-[9px] text-slate-400 mt-1">指数无日内高低价，以收盘近似 OHLC；突破需收盘≥枢轴且当日量≥1.5×柄均量。</p>
                </div>
              ) : <p className="text-[11px] text-slate-400">本期无命中</p>}
            </div>
            {data.vcpWatch.conceptShort && data.vcpWatch.conceptShort.length > 0 && (
              <p className="text-[10px] text-amber-500 mt-2">
                概念指数历史不足60日，暂不监测：{data.vcpWatch.conceptShort.join('、')}
              </p>
            )}
          </CardContent>
        </Card>
      )}

      {/* ===== ② 第3步 · 个股形态工具（服务第3步「看形态」选股与第4步跟踪） ===== */}
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg border border-dashed border-violet-300 bg-violet-50/40 px-3 py-2 text-xs text-violet-800">
        <span className="text-sm font-bold">② 第3步 · 个股形态工具</span>
        <span className="text-violet-700/80">形态精扫 / 逆行流水——从第2步圈定的板块里挑形态过硬的个股（VCP收缩/杯柄·奥尼尔CANSLIM/底部整理/统一平台/旗形整理；平台路径高位硬拒）</span>
      </div>

      {/* 形态精扫（原个股 VCP 精扫，2026-10-01 多形态并列：VCP收缩/杯柄/平台整理/旗形整理；上证50∪中证500∪沪深300∪科创50∪创业板50∪中证1000 池） */}
      {data.vcpStocks && (
        <Card className={`border-violet-200 shadow-sm ${data.longWindow?.window === 'closed' ? 'opacity-60 grayscale' : ''}`}>
          <CardHeader className="pb-2">
            <div className="flex items-center justify-between flex-wrap gap-2">
              <CardTitle className="text-sm font-bold flex items-center gap-2">
                <Waves className="w-4 h-4 text-violet-500" />
                形态精扫
                <span className="text-[10px] font-normal text-violet-400">VCP收缩 / 杯柄·CANSLIM / 底部整理 / 统一平台 / 旗形整理</span>
                <span className="text-[10px] font-normal text-slate-400">
                  {data.vcpStocks.poolRaw
                    ? `池${data.vcpStocks.poolRaw}→${data.vcpStocks.poolSize ?? '—'}只(≥250亿) · 精扫${data.vcpStocks.scanned ?? 0}只`
                    : `池${data.vcpStocks.poolSize ?? '—'}只 · 精扫${data.vcpStocks.scanned ?? 0}只`}
                </span>
                {data.longWindow?.window === 'closed' && (
                  <Badge className="bg-slate-500 text-white text-[10px]">窗口未开，信号仅观察</Badge>
                )}
                {data.longWindow?.window === 'half' && (
                  <Badge className="bg-amber-400 text-white text-[10px]">半窗·谨慎关注</Badge>
                )}
                {data.longWindow?.window === 'open' && (
                  <Badge className={`${data.longWindow.standardOpenBasis === 'left_trial' ? 'bg-amber-500' : 'bg-emerald-600'} text-white text-[10px]`}>
                    {data.longWindow.windowType === 'extreme_rebound'
                      ? '当周动态RSI6≤20·临时窗（周内会变化）'
                      : data.longWindow.standardOpenBasis === 'left_trial' ? '左侧试仓·低仓位' : '四层共振窗打开'}
                  </Badge>
                )}
              </CardTitle>
              <Badge variant="outline" className="text-xs bg-violet-50 text-violet-700 border-violet-200">
                {data.vcpStocks.trade_date}
              </Badge>
            </div>
            <p className="text-[10px] text-slate-400 mt-1">{data.vcpStocks.note}</p>
          </CardHeader>
          <CardContent>
            <div className="mb-2 flex items-center gap-2 flex-wrap text-[10px]" data-pattern-layer-summary>
              <Badge className="bg-indigo-600 text-white border-0" title="基础入选分55% + 共振15% + 筹码15% + 资金确认10% + 无瑕疵5%；只改排序，不改资格">全局综合排序 {patternDisplayItems.length}</Badge>
              <Badge className="bg-violet-600 text-white border-0">共振组 {resonancePatternItems.length}</Badge>
              <Badge variant="outline" className="bg-slate-50 text-slate-600 border-slate-200">形态观察组 {observationPatternItems.length}</Badge>
              <span className="text-slate-400">跨轨道按综合分排列；入选日期与模拟收益按本轮连续入选计算；观察不放宽形态识别，排雷股全组排除。</span>
              <Badge variant="outline" className="border-rose-200 bg-rose-50 text-rose-700" title={data.vcpStocks.recent60dLowRule}>
                60日新低门·剔除 {data.vcpStocks.droppedByRecent60dLowCount ?? 0} 只
              </Badge>
              {(data.vcpStocks.recent60dLowPendingCount ?? 0) > 0 && (
                <span className="text-amber-700">历史不足待核验 {data.vcpStocks.recent60dLowPendingCount} 只</span>
              )}
            </div>
            {patternDisplayItems.length > 0 ? (
              <div className="overflow-x-auto">
                <table className="w-full text-xs min-w-[760px]">
                  <thead>
                    <tr className="text-slate-500 border-b border-slate-200">
                      <th className="text-left py-1.5 font-medium">股票</th>
                      <th className="text-left font-medium">板块归属</th>
                      <th className="text-center font-medium" title="Minervini 趋势模板（Stage 2 资格审查）：现价>150/200日线、200日线上行≥1月、50>150>200日线、距52周低点≥+25%、距52周高点≤25%；VCP收缩型/杯柄型强制，底部整理=Stage 1 基底单独分层">趋势模板</th>
                      <th className="text-center font-medium">形态</th>
                      <th className="text-left font-medium" title="Minervini 摆动口径：每次收缩振幅与前次相对差异≤5%（允许相等，不再要求逐次严格缩小），不达标项标红；末次收缩均量<首次">日线收缩序列</th>
                      <th className="text-left font-medium">周线收缩序列</th>
                      <th className="text-right font-medium">枢轴价</th>
                      <th className="text-right font-medium">现价距枢轴</th>
                      <th className="text-left font-medium" title="失效位=末次收缩低点/柄部低点；突破确认=收盘>枢轴且量≥50日均量×1.4（形态参数，非操作建议）">买点参数</th>
                      <th className="text-center font-medium">级别</th>
                      <th className="text-left font-medium">综合建议</th>
                    </tr>
                  </thead>
                  <tbody>
                    {patternDisplayItems.map((it: any, idx: number) => {
                      const grpOf = (x: any) => {
                        const layer = x.displayGroup === 'resonance' ? '🔗 共振组' : x.track === 'cherry' ? '⭐ 精选子层' : '◇ 储备子层';
                        const label = x.patternLabel || (x.vcpEntryId === 'low_vol_tight' ? 'VCP·低量窄幅' : x.pattern);
                        const pattern = x.defects?.length
                          ? `⚠ 模糊入围 · ${label} · 独立沉底`
                          : `${x.moneyConfirmation?.confirmed ? '✅ 资金确认 · ' : ''}${label}${x.pattern === '底部整理' ? ' · 最少12周+资金估值双门' : x.pattern === '平台整理' ? ' · 期限振幅门' : ''}`;
                        return `${layer} · ${pattern}`;
                      };
                      const grp = grpOf(it);
                      const prevGrp = idx > 0 ? grpOf(patternDisplayItems[idx - 1]) : null;
                      const isDefect = !!it.defects?.length;
                      const isResonance = it.displayGroup === 'resonance';
                      const isContract = it.pattern === 'VCP收缩型';
                      const isBottomReversal = isContract && (it.vcpEntryId === 'bottom_reversal' || !!it.bottomReversal);
                      const isPlatform = !!it.patternEvidence && !isBottomReversal;
                      const isFixedBase = isContract && !!it.fixedBase;
                      const isLowVolTight = isContract && it.vcpEntryId === 'low_vol_tight' && !!it.vcpStructure;
                      const isCup = it.pattern === '杯柄型' && !!it.cupHandle;
                      const isFlag = it.pattern === '旗形整理' && !!it.flag;
                      const lv = isBottomReversal
                        ? it.bottomReversal
                        : isLowVolTight
                        ? (it.lowVolTight ?? it.vcpStructure)
                        : isFixedBase
                        ? it.fixedBase
                        : isContract
                        ? ((it.daily?.formed && it.daily?.count >= 3) ? it.daily : it.weekly)
                        : (it.daily?.formed ? it.daily : it.weekly);
                      const pv = it.patternEpisode
                        ? { pivot: it.buyPoint?.pivot, distPct: it.buyPoint?.distanceToPivotPct }
                        : isBottomReversal ? it.bottomReversal
                        : isLowVolTight ? (it.lowVolTight ?? { pivot: it.buyPoint?.pivot, distPct: it.buyPoint?.distanceToPivotPct })
                        : isFixedBase ? it.fixedBase : isCup ? it.cupHandle : isFlag ? it.flag : (isPlatform ? it.patternEvidence : lv);
                      return (
                        <Fragment key={it.code}>
                        {grp !== prevGrp && (
                          <tr className={isDefect ? 'bg-amber-50/70' : isResonance ? 'bg-violet-50/70' : 'bg-slate-50/80'}>
                            <td colSpan={11} className={`py-1 px-1 text-[10px] font-bold tracking-wide ${isDefect ? 'text-amber-700' : isResonance ? 'text-violet-600' : 'text-slate-600'}`}>{grp}</td>
                          </tr>
                        )}
                        <tr className={`border-b border-slate-50 align-top ${isDefect ? 'bg-slate-50/70 opacity-75 hover:bg-amber-50/40' : isResonance ? 'hover:bg-violet-50/40' : 'hover:bg-slate-50/70'}`}>
                          <td className="py-1.5 font-medium text-slate-700">
                            {it.star && <Star className="w-3 h-3 text-pink-500 inline mr-0.5 -mt-0.5" />}
                            {it.name}
                            <span className="text-[9px] text-slate-400 ml-1">{it.code}</span>
                            <span className="mt-1 flex max-w-[230px] flex-wrap gap-1">
                              <CompositeScoreBadge rank={it.compositeRank} score={it.compositeScore} components={it.compositeComponents} rule={it.compositeRule} />
                              <EntryTrackingBadge tracking={it.entryTracking} />
                            </span>
                          </td>
                          <td className="text-slate-500">
                            <span title={it.sectorLinkReason}>{it.sector}</span>
                            {it.sectorLinkLabel && <span title={it.sectorLinkReason} className={`block text-[9px] ${it.sectorLinkTier === 'core' ? 'text-violet-600' : it.sectorLinkTier === 'watch' ? 'text-sky-600' : it.sectorLinkTier === 'weak' ? 'text-amber-600' : 'text-slate-400'}`}>{it.sectorLinkLabel}{it.resonanceSector && it.resonanceSector !== it.sector ? `·${it.resonanceSector}` : ''}</span>}
                            <span className={`block text-[9px] ${it.moneyConfirmation?.confirmed ? 'font-semibold text-emerald-600' : 'text-slate-400'}`} title={it.moneyConfirmation?.label}>
                              {it.moneyConfirmation?.confirmed ? '资金已确认' : '资金待确认'}·{it.smartMoneyPosDays ?? it.mfDays ?? 0}/10天
                            </span>
                          </td>
                          <td className="text-center">
                            {it.trendTemplate ? (
                              <span
                                className={`text-[10px] font-bold rounded px-1.5 py-0.5 ${it.trendTemplate.pass ? 'bg-emerald-100 text-emerald-700' : 'bg-slate-200 text-slate-500'}`}
                                title={(it.trendTemplate.evidence || []).map((e: any) => `${e.ok ? '✅' : '❌'}${e.item}（${e.val}）`).join('\n')}
                              >{it.trendTemplate.pass ? 'Stage 2 ✅' : '未过'}</span>
                            ) : <span className="text-slate-300">—</span>}
                            {it.stage && it.stage.includes('Stage 1') && (
                              <p className="text-[9px] text-slate-400 mt-0.5">Stage 1 基底</p>
                            )}
                          </td>
                          <td className="text-center">
                            {isPlatform || isContract || isFlag || isCup ? (
                              <div>
                                <span
                                  className={`text-[10px] font-bold text-white rounded px-1.5 py-0.5 ${
                                    isDefect ? 'bg-amber-600' : it.pattern === '杯柄型' ? 'bg-violet-500' : isContract ? 'bg-orange-500' : it.pattern === '旗形整理' ? 'bg-sky-500' : it.pattern === '底部整理' ? 'bg-slate-500' : it.pattern === '高位平台⚠️' ? 'bg-amber-500' : 'bg-teal-500'
                                  }`}
                                  title={isBottomReversal
                                    ? `${vcpBottomReversalText(it.bottomReversal, it.patternEvidence)}\n${vcpDailyTrendText(it.vcpDailyTrend)}\n${vcpGestationText(it.vcpGestation)}`
                                    : isLowVolTight
                                    ? `${vcpLowVolTightText(it.vcpStructure)}\n${vcpDailyTrendText(it.vcpDailyTrend)}\n${vcpGestationText(it.vcpGestation)}`
                                    : isFixedBase
                                    ? `${it.patternNote || `固定区间VCP：${it.fixedBase.days}日振幅${it.fixedBase.amplitude}%·三段振幅${(it.fixedBase.segAmps || []).join('→')}%·区间/前20日均量${it.fixedBase.volRatio}·仅使用识别日当时数据`}\n${vcpDailyTrendText(it.vcpDailyTrend)}`
                                    : isContract
                                    ? `收缩${lv?.count ?? 0}次·${(lv?.contractions || []).join('→')}%·量能${lv?.volTrend ?? ''}（首${lv?.volFirst ?? '—'}→末${lv?.volLast ?? '—'}）·枢轴=末次收缩高点\n${vcpDailyTrendText(it.vcpDailyTrend)}`
                                    : it.cupHandle
                                    ? `杯柄·CANSLIM：杯深${it.cupHandle.cupDepth}%·前置涨幅${it.cupHandle.preGain ?? '—'}%·柄${it.cupHandle.days}天振幅${it.cupHandle.amplitude ?? '—'}%·柄/杯量比${it.cupHandle.volRatio ?? '—'}·柄末段量比${it.cupHandle.tailRatio ?? '—'}·杯柄共${it.cupHandle.totalDays}天·枢轴=柄部高点${it.cupHandle.breakout ? `·锚点${it.cupHandle.anchorDate}` : ''}·历史最高收盘${it.cupHandle.historicalHighClose ?? '—'}(${it.cupHandle.historicalHighDate ?? '—'})·距历史高点${it.cupHandle.distanceToHistoricalHighPct ?? '—'}%·${it.cupHandle.historyScope ?? '历史范围缺失'}·排除原因=${it.cupHandle.historyExclusionReason ?? '无，历史高位门通过'}`
                                    : isFlag
                                    ? `旗面${it.flag.days}天·振幅${it.flag.amplitude}%·旗杆+${it.flag.polePct}%·量比${it.flag.volRatio}·一年分位${it.histPct ?? '—'}%`
                                    : patternEvidenceText(it.patternEvidence)}
                                >{isDefect ? `模糊·${it.patternLabel || it.pattern}` : isBottomReversal ? '底部反转VCP' : isLowVolTight ? 'VCP·低量窄幅' : it.cupHandle?.breakout ? ((it.cupHandle.breakoutAge ?? 0) <= 3 ? '🚀 杯柄突破初期' : '杯柄首次信号后观察') : it.patternLabel || it.pattern}</span>
                                {it.classicScore != null && (
                                  <span title={it.classicNote} className={`inline-block ml-1 rounded border px-1 py-0.5 text-[9px] font-semibold ${isDefect ? 'border-amber-200 bg-amber-50 text-amber-700' : it.classicScore >= 85 ? 'border-emerald-200 bg-emerald-50 text-emerald-700' : 'border-slate-200 bg-slate-50 text-slate-600'}`}>
                                    {it.classicLabel}·{it.classicScore}
                                  </span>
                                )}
                                {(it.rotationPenalty > 0 || it.eciLinkScore != null || it.bottomValidationScore > 0) && it.admissionScore != null && (
                                  <span title={`${it.rotationPenaltyEvidence?.note || ''}\n${it.rotationPenaltyEvidence?.rule || ''}\n${it.linkageEvidence?.rule || '同池ECI与底部验证只改排序，不改入选资格'}`} className={`inline-block ml-1 rounded border px-1 py-0.5 text-[9px] font-semibold ${it.rotationPenalty > 0 ? 'border-rose-200 bg-rose-50 text-rose-700' : 'border-cyan-200 bg-cyan-50 text-cyan-700'}`}>
                                    入选{it.admissionScore}
                                    {it.rotationPenalty > 0 && `·轮动-${it.rotationPenalty}`}
                                    {it.eciLinkScore != null && `·ECI${it.eciLinkScore >= 0 ? '+' : ''}${it.eciLinkScore}`}
                                    {it.bottomValidationScore > 0 && `·积聚+${it.bottomValidationScore}`}
                                  </span>
                                )}
                                <span className="inline-block ml-1 align-middle"><ChipShadowBadge chip={it.chipShadow} /></span>
                                {isDefect && (
                                  <p className="text-[9px] font-semibold text-amber-700 bg-amber-100/70 rounded px-1 py-0.5 mt-1">
                                    瑕疵：{it.defects.join('、')}
                                  </p>
                                )}
                                {!isResonance && it.reserveReasons?.length > 0 && (
                                  <p className="text-[9px] text-slate-500 bg-slate-100/80 rounded px-1 py-0.5 mt-1">
                                    观察原因：{it.reserveReasons.join('、')}（不是形态瑕疵；track={it.track}）
                                  </p>
                                )}
                                <p className={`text-[9px] mt-0.5 ${isDefect ? 'text-slate-400' : isResonance ? 'text-violet-400' : 'text-slate-400'}`}>
                                  {isBottomReversal
                                    ? `底部反转三段${(it.bottomReversal?.contractions || []).join('→')}%·回撤${it.bottomReversal?.maxDrawdownPct ?? '—'}%·末/首量比${it.bottomReversal?.volumeLastToFirst ?? '—'}`
                                    : isLowVolTight
                                    ? `${it.vcpStructure.tradingDays}日·振幅${it.vcpStructure.amplitudePct}%·低于VOL20 ${it.vcpStructure.belowVol20RatioPct}%`
                                    : isFixedBase
                                    ? `固定区间${it.fixedBase.days}日·振幅${it.fixedBase.amplitude}%·三段${(it.fixedBase.segAmps || []).join('→')}%`
                                    : isContract
                                    ? `收缩${lv?.count ?? 0}次·量能${lv?.volTrend ?? '—'}`
                                    : it.cupHandle?.breakout
                                    ? `${it.cupHandle.breakoutDate}·${it.cupHandle.breakoutVolX}×柄均 / ${it.cupHandle.breakoutVol50X}×50日均·${it.cupHandle.breakoutAge}日前`
                                    : it.cupHandle
                                    ? `杯深${it.cupHandle.cupDepth}%·柄${it.cupHandle.days}天`
                                    : isFlag
                                    ? `旗面${it.flag.days}天·旗杆+${it.flag.polePct}%·量比${it.flag.volRatio}`
                                    : isPlatform
                                    ? `${it.patternEvidence.days ?? it.patternEvidence.weeks}${it.pattern === '底部整理' ? '周' : '日'}·振幅${it.patternEvidence.amplitude}%·区间净流入${it.patternEvidence.intervalNetInflow}亿`
                                    : '—'}
                                </p>
                                {isBottomReversal && (
                                  <div className="mt-1 max-w-[360px] rounded bg-orange-50 px-2 py-1 text-left text-[9px] leading-relaxed text-orange-800">
                                    <p>{vcpBottomReversalText(it.bottomReversal, it.patternEvidence)}</p>
                                    <p className="mt-1">{vcpDailyTrendText(it.vcpDailyTrend)}</p>
                                    <p className="mt-1">{vcpGestationText(it.vcpGestation)}</p>
                                  </div>
                                )}
                                {isLowVolTight && (
                                  <div className="mt-1 max-w-[360px] rounded bg-orange-50 px-2 py-1 text-left text-[9px] leading-relaxed text-orange-800">
                                    <p>{vcpLowVolTightText(it.vcpStructure)}</p>
                                    <p className="mt-1">{vcpDailyTrendText(it.vcpDailyTrend)}</p>
                                    <p className="mt-1">{vcpGestationText(it.vcpGestation)}</p>
                                  </div>
                                )}
                                {it.vcpAttribute?.formed && (
                                  <span
                                    className="inline-block text-[9px] font-bold text-cyan-700 bg-cyan-50 border border-cyan-200 rounded px-1 py-0.5 mt-1"
                                    title={it.patternNote || it.vcpAttribute.note || '平台型VCP属性；仅为阶段性证据，不计入正式VCP'}
                                  >平台型VCP属性（非正式VCP）</span>
                                )}
                                {!isContract && (it.histPct ?? 0) > 60 && (
                                  <span
                                    className="inline-block text-[9px] font-bold text-amber-700 bg-amber-100 rounded px-1 py-0.5 mt-0.5"
                                    title={`一年分位 ${it.histPct}%——高位${it.pattern === '旗形整理' ? '旗形' : '平台'}，形态成立但位置偏高，风险自担`}
                                  >⚠ 高位</span>
                                )}
                                {it.longPlat && it.pattern !== '长平台整理' && (
                                  <span
                                    className="inline-block text-[9px] font-bold text-slate-600 bg-slate-100 rounded px-1 py-0.5 mt-0.5 ml-0.5"
                                    title={`旧快照同时成型平台；${patternEvidenceText(it.longPlat)}`}
                                  >旧快照兼平台{it.longPlat.days}日</span>
                                )}
                              </div>
                            ) : (
                              <span className="text-[10px] text-violet-600">{it.pattern || '—'}</span>
                            )}
                            {it.patternEpisode && (
                              <p className="mt-1 max-w-[220px] text-left text-[9px] leading-relaxed text-amber-700"
                                 title={it.pattern === 'VCP收缩型' ? vcpGestationText(it.vcpGestation) : undefined}>
                                {it.patternNote}
                              </p>
                            )}
                            <PatternHistoryLabel records={it.patternHistory} coverage={it.patternHistoryCoverage} />
                          </td>
                          <td className="font-mono text-[11px]">
                            {it.daily ? (
                              <span title={`收缩${it.daily.decreasing ? '✅（相邻相对差异≤5%）' : '❌（标红项未达标）'}·量能${it.daily.volTrend ?? ''}`}>
                                {(it.daily.contractions || []).map((c: number, i: number) => (
                                  <span key={i}>
                                    {i > 0 && <span className="text-slate-300">→</span>}
                                    <span className={(it.daily.contractionsOk?.[i] ?? true) ? (it.daily.decreasing ? 'text-violet-700 font-semibold' : 'text-slate-500') : 'text-red-500 font-bold line-through'}>
                                      {c}%
                                    </span>
                                  </span>
                                ))}
                              </span>
                            ) : <span className="text-slate-300">—</span>}
                          </td>
                          <td className="font-mono text-[11px]">
                            {it.weekly ? (
                              <span>
                                {(it.weekly.contractions || []).map((c: number, i: number) => (
                                  <span key={i}>
                                    {i > 0 && <span className="text-slate-300">→</span>}
                                    <span className={(it.weekly.contractionsOk?.[i] ?? true) ? (it.weekly.decreasing ? 'text-violet-700 font-semibold' : 'text-slate-500') : 'text-red-500 font-bold line-through'}>
                                      {c}%
                                    </span>
                                  </span>
                                ))}
                              </span>
                            ) : <span className="text-slate-300">—</span>}
                          </td>
                          <td className="text-right font-semibold text-slate-700">{pv?.pivot}</td>
                          <td className={`text-right font-bold ${(pv?.distPct ?? 99) <= 3 ? 'text-red-500' : (pv?.distPct ?? 99) <= 8 ? 'text-amber-600' : 'text-slate-500'}`}>
                            {pv?.distPct}%
                          </td>
                          <td className="text-left text-[10px] text-slate-500 leading-snug min-w-[170px]">
                            {it.buyPoint ? (
                              <>
                                {!it.buyPoint.signalDate && <p>失效位 <b className="text-slate-600">{it.buyPoint.invalidation ?? '—'}</b></p>}
                                {it.buyPoint.signalDate && (
                                  <p className={`my-1 rounded px-1.5 py-1 font-semibold ${it.buyPoint.signalType === 'early' ? 'bg-amber-50 text-amber-800' : 'bg-red-50 text-red-700'}`}>
                                    首次信号{it.buyPoint.signalDate} · 枢轴{it.buyPoint.pivot} · 初始失效位{it.buyPoint.initialStop ?? '—'} · 已{it.buyPoint.breakoutAge ?? '—'}日
                                  </p>
                                )}
                                <p className="text-slate-400">{it.buyPoint.breakoutConfirm}</p>
                                <p className="text-[9px] text-slate-300">形态参数，非操作建议</p>
                              </>
                            ) : <span className="text-slate-300">—</span>}
                          </td>
                          <td className="text-center">
                            <span className={`text-[10px] font-bold ${it.tag.includes('+') ? 'text-red-500' : 'text-violet-600'}`}>{it.tag}</span>
                          </td>
                          <td className="text-left text-[10px] text-slate-500 leading-snug min-w-[180px]">
                            {it.advice && (
                              <>
                                <span className={it.sectorFit?.includes('✅') ? 'text-emerald-600 font-semibold' : it.sectorFit?.includes('⚠️') ? 'text-amber-600 font-semibold' : ''}>
                                  {it.advice}
                                </span>
                                <p className="text-[9px] text-slate-300">关注优先级参考，非操作建议</p>
                              </>
                            )}
                          </td>
                        </tr>
                        </Fragment>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            ) : (
              <p className="text-xs text-slate-400 py-3 text-center">本期形态精扫无成型或临近成型个股</p>
            )}
            {(data.vcpStocks.bottomShapeWatch?.length ?? 0) > 0 && (
              <details open className="mt-3 rounded-lg border border-teal-300 bg-teal-50/50 px-3 py-2">
                <summary className="cursor-pointer text-[11px] font-bold text-teal-800">
                  底部价格结构观察 {data.vcpStocks.bottomShapeWatchCount} 只（不等于正式底部入选）
                </summary>
                <p className="mt-1 text-[10px] text-teal-800">{data.vcpStocks.bottomShapeWatchNote}</p>
                <div className="mt-2 grid gap-2">
                  {data.vcpStocks.bottomShapeWatch!.map((w) => (
                    <div key={w.code} className="rounded-md border border-teal-200 bg-white/80 px-2.5 py-2">
                      <div className="flex items-center gap-2 flex-wrap">
                        <span className="text-xs font-bold text-slate-800">{w.name}</span>
                        <span className="text-[9px] text-slate-400">{w.code}</span>
                        <Badge className="text-[9px] h-4 px-1.5 border-0 bg-teal-600 text-white">底部形态观察</Badge>
                        <Badge className={`text-[9px] h-4 px-1.5 border-0 ${w.formalAdmission ? 'bg-emerald-600 text-white' : w.qualificationStatus === 'pending' ? 'bg-slate-500 text-white' : 'bg-amber-500 text-white'}`}>
                          {w.qualificationLabel}
                        </Badge>
                        <ChipShadowBadge chip={w.chipShadow} showRank={false} />
                        {(w.eciLinkScore != null || (w.bottomValidationScore ?? 0) > 0) && (
                          <Badge variant="outline" className="text-[9px] h-4 px-1.5 border-cyan-200 bg-cyan-50 text-cyan-700" title={w.linkageEvidence?.rule}>
                            {w.admissionScore != null ? `验证排序${w.admissionScore}·` : ''}
                            {w.eciLinkScore != null && `ECI${w.eciLinkScore >= 0 ? '+' : ''}${w.eciLinkScore}`}
                            {(w.bottomValidationScore ?? 0) > 0 && `·积聚+${w.bottomValidationScore}`}
                          </Badge>
                        )}
                      </div>
                      <p className="mt-1 text-[10px] text-slate-600">{patternEvidenceText(w.patternEvidence)}</p>
                      <p className="mt-1 text-[10px] font-semibold text-amber-700">
                        正式资格：{w.formalAdmission ? '通过' : '未通过'}；{w.patternReasons.join('；')}
                      </p>
                      <ChipShadowDetail chip={w.chipShadow} showRank={false} />
                    </div>
                  ))}
                </div>
              </details>
            )}
            {(data.vcpStocks.droppedByPatternEvidence?.length ?? 0) > 0 && (
              <details className="mt-3 rounded-lg border border-amber-200 bg-amber-50/50 px-3 py-2">
                <summary className="cursor-pointer text-[10px] font-semibold text-amber-800">
                  价格结构有候选但证据门未通过 {data.vcpStocks.droppedByPatternEvidenceCount} 项（不作为正式平台/底部）
                </summary>
                <div className="mt-2 space-y-1 text-[10px] text-amber-800">
                  {data.vcpStocks.droppedByPatternEvidence!.map((d, i) => (
                    <p key={`${d.code}-${d.pattern}-${i}`}>
                      {d.name}·{d.pattern}·{d.gate === 'year_high' ? '仅位置门排除' : '证据门未通过'}：{d.reasons.join('；')}；净流入{d.intervalNetInflow ?? '—'}亿·覆盖{d.moneyflowCoveragePct ?? 0}%{d.valuationScorePct != null ? `·估值分位${d.valuationScorePct}%` : ''}
                    </p>
                  ))}
                </div>
              </details>
            )}
          </CardContent>
        </Card>
      )}

      {/* 个股逆行日流水（近120个交易日：上证跌+板块跌+个股收红/平手 三条件交集；2026-09-26 口径收紧，永远渲染+空态） */}
      <Card className="border-amber-200 shadow-sm">
        <CardHeader className="pb-2">
          <div className="flex items-center justify-between flex-wrap gap-2">
            <CardTitle className="text-sm font-bold flex items-center gap-2">
              <Swords className="w-4 h-4 text-amber-500" />
              个股逆行日流水
              <span className="text-[10px] font-normal text-slate-400">
                近{data.stockRS?.window ?? 120}个交易日 · 持仓+观察股 vs 上证综指/所属行业板块
              </span>
            </CardTitle>
            {data.stockRS?.trade_date && (
              <Badge variant="outline" className="text-xs bg-amber-50 text-amber-700 border-amber-200">
                {data.stockRS.trade_date}
              </Badge>
            )}
          </div>
        </CardHeader>
        <CardContent>
          {data.stockRS && data.stockRS.items && data.stockRS.items.length > 0 ? (
            <div className="overflow-x-auto max-h-96 overflow-y-auto">
              <table className="w-full text-xs min-w-[640px]">
                <thead className="sticky top-0 bg-white z-10">
                  <tr className="text-slate-500 border-b border-slate-200">
                    <th className="text-left py-1.5 font-medium">个股</th>
                    <th className="text-center font-medium" title="近120日中 上证跌 且 所属板块跌 且 个股收红/平手（三条件缺一不可，收绿不算）的天数">逆行天数</th>
                    <th className="text-left font-medium" title="逐日流水（最新在前）：日期+个股涨幅（大盘/板块跌幅）；⭐=大涨≥3%且放量≥2倍20日均量；*=公告日（备注不剔除）">逆行日流水（悬浮看全部）</th>
                  </tr>
                </thead>
                <tbody>
                  {data.stockRS.items.map((it) => {
                    const flow = (it.reverseDays || []) as Array<{date: string; pct: number; basePct: number; base: string; idxPct?: number; secPct?: number; volX?: number | null; big: boolean; ann: boolean}>;
                    const baseTxt = (d: {basePct: number; base: string; idxPct?: number; secPct?: number}) =>
                      d.idxPct !== undefined && d.secPct !== undefined
                        ? `大盘${d.idxPct}%/板块${d.secPct}%`
                        : `${d.base}${d.basePct}%`;
                    const flowText = flow.map(d =>
                      `${d.date} ${d.pct >= 0 ? '+' : ''}${d.pct}%（${baseTxt(d)}）${d.big ? `⭐放量${d.volX}倍` : ''}${d.ann ? '*' : ''}`
                    ).join('｜');
                    return (
                      <tr key={it.code}
                          className={`border-b border-slate-50 hover:bg-amber-50/40 ${it.group === 'hold' ? 'font-semibold bg-rose-50/30' : ''}`}>
                        <td className="py-1.5 text-slate-700 whitespace-nowrap">
                          {it.group === 'hold' && <Star className="w-3 h-3 text-pink-500 inline mr-0.5 -mt-0.5" />}
                          {it.name}
                          <span className="text-[9px] text-slate-400 ml-1">{it.sectorName || it.industry}</span>
                        </td>
                        <td className="text-center">
                          <span className={`font-bold ${(it.reverseCount ?? 0) >= 8 ? 'text-red-500' : (it.reverseCount ?? 0) >= 4 ? 'text-amber-600' : 'text-slate-500'}`}>
                            逆行{it.reverseCount ?? 0}天
                          </span>
                        </td>
                        <td className="text-left text-[11px] text-slate-600 leading-relaxed" title={flowText || '近120日无逆行日'}>
                          {flow.length > 0 ? flow.slice(0, 8).map((dd, i) => (
                            <span key={i} className={dd.big ? 'font-bold text-red-600' : ''}>
                              {i > 0 && <span className="text-slate-300">｜</span>}
                              {dd.date} {dd.pct >= 0 ? '+' : ''}{dd.pct}%
                              <span className="text-slate-400">（{baseTxt(dd)}）</span>
                              {dd.big && `⭐`}
                              {dd.ann && <span className="text-slate-400">*</span>}
                            </span>
                          )) : <span className="text-slate-300">—</span>}
                          {flow.length > 8 && <span className="text-slate-300"> ｜…共{flow.length}天</span>}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          ) : (
            <p className="text-xs text-slate-400 py-3 text-center">逆行流水数据积累中（首日板块日K回补后展示）</p>
          )}
          {data.stockRS?.note && (
            <p className="text-[10px] text-slate-400 mt-1.5">{data.stockRS.note}</p>
          )}
        </CardContent>
      </Card>
      {/* ===== ③ 全层 · 资金监控（融资异动覆盖持仓+观察股，服务第0步水温佐证与第3/4步个股验证） ===== */}
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-lg border border-dashed border-rose-300 bg-rose-50/40 px-3 py-2 text-xs text-rose-800">
        <span className="text-sm font-bold">③ 全层 · 资金监控</span>
        <span className="text-rose-700/80">融资异动 + ECI 总策略——贯穿第0步水温、第3步选股、第4步跟踪验证</span>
      </div>

      {/* 融资异动监控（观察池+持仓） */}
      <Card className="border-rose-200 shadow-sm">
        <CardHeader className="pb-2">
          <CardTitle className="text-sm font-bold flex items-center gap-2">
            <AlertTriangle className="w-4 h-4 text-rose-500" />
            融资异动监控（观察池 + 持仓）
            {data.marginWatch && (
              <span className="text-[10px] font-normal text-slate-400">
                {data.marginWatch.trade_date} · 共 {data.marginWatch.items.length} 只 · 阈值 {data.marginWatch.threshold}
              </span>
            )}
          </CardTitle>
        </CardHeader>
        <CardContent>
          {data.marginWatch && data.marginWatch.items.length > 0 ? (
            <div className="space-y-1">
              {data.marginWatch.items.map((it: any) => (
                <div key={it.code} className="flex items-center gap-2 text-xs flex-wrap">
                  {it.level === 'alert' || it.triggered
                    ? <span className="inline-block h-2 w-2 shrink-0 rounded-full bg-red-500" />
                    : it.level === 'watch'
                      ? <span className="inline-block h-2 w-2 shrink-0 rounded-full bg-amber-400" />
                      : <span className="inline-block h-2 w-2 shrink-0 rounded-full bg-slate-200" />}
                  <span className="font-medium text-slate-700">{it.name}</span>
                  <span className="text-[10px] text-slate-400">{it.group}</span>
                  {it.level === 'alert' || it.triggered
                    ? <span className="text-red-600">🔥 融资3日 +{it.inc3d}亿 · 占流通 {it.incPct}%</span>
                    : it.level === 'watch'
                      ? <span className="text-amber-600">⚠ 连续{it.consecutiveUpDays}日 · 5日 +{it.inc5d}亿（{it.inc5dPct}%）</span>
                      : <span className="text-slate-400">3日 {it.inc3d >= 0 ? '+' : ''}{it.inc3d}亿 · 5日 {it.inc5d != null ? `${it.inc5d >= 0 ? '+' : ''}${it.inc5d}亿` : '—'}</span>}
                </div>
              ))}
            </div>
          ) : (
            <p className="text-xs text-slate-400">✅ 无融资异常</p>
          )}
        </CardContent>
      </Card>

      <Card className="border-cyan-200 bg-gradient-to-r from-cyan-50 to-blue-50">
        <CardHeader className="pb-2">
          <CardTitle className="text-sm font-bold flex items-center gap-2 text-cyan-800">
            <Zap className="w-4 h-4 text-cyan-600" />
            ECI交易总策略
          </CardTitle>
        </CardHeader>
        <CardContent className="text-xs text-cyan-900 space-y-2">
          <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
            <div className="bg-white/60 rounded-lg p-3">
              <p className="font-bold text-emerald-700 mb-1 flex items-center gap-1">
                <CheckCircle2 className="w-3.5 h-3.5" /> ECI ≥ 65 强预期一致 ({highCount}个)
              </p>
              <p className="text-[11px] leading-relaxed">板块即将强联动，适合ETF或龙头一揽子买入。一致性在高位，减少选股风险。代表行业: {eciData.sectors.filter((s: any) => s.eci >= 65).map((s: any) => s.sector).join('、')}</p>
            </div>
            <div className="bg-white/60 rounded-lg p-3">
              <p className="font-bold text-amber-700 mb-1 flex items-center gap-1">
                <AlertTriangle className="w-3.5 h-3.5" /> ECI 50~65 中等预期 ({midCount}个)
              </p>
              <p className="text-[11px] leading-relaxed">关注龙头个股，避开一致性动量最低的子领域。动量向上可试探建仓，动量不足等回调。</p>
            </div>
            <div className="bg-white/60 rounded-lg p-3">
              <p className="font-bold text-red-700 mb-1 flex items-center gap-1">
                <AlertTriangle className="w-3.5 h-3.5" /> ECI &lt; 50 预期分化 ({lowCount}个)
              </p>
              <p className="text-[11px] leading-relaxed">必须精选个股，板块参考意义不大。参考上方"分化行业龙头"专区，只买市值龙头或近月强势龙头。</p>
            </div>
          </div>
          <div className="bg-white/80 rounded-lg p-3 mt-2">
            <p className="font-bold text-cyan-800 mb-1">您的持仓板块分析:</p>
            <p className="text-[11px] leading-relaxed">
              <span className="text-pink-600 font-semibold">医药生物 ECI=74.7 ↑</span> — 31行业中排名第1，一致性最强且上升，恒瑞/心脉/南微可持有或加仓，适合ETF策略
            </p>
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
