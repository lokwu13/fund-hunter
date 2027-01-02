import { Card, CardContent } from '@/components/ui/card';
import { Badge } from '@/components/ui/badge';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { ScrollArea } from '@/components/ui/scroll-area';
import { Layers, FileText, Newspaper, BarChart3, Briefcase, Eye, PieChart } from 'lucide-react';
import { useState } from 'react';
import { useFundData } from '@/hooks/useFundData';
import { broadOscFor, buildFunnelStepViews, dividendDefenseText, extremeReboundActive, oversoldValueDirectionsText, sectorEtfFor } from './funnelConclusions';
import { formalPatternDisplayable, patternEvidenceText, vcpBottomReversalText, vcpDailyTrendText, vcpGestationText, vcpLowVolTightText } from './patternEvidence';
import PatternHistoryLabel from './PatternHistoryLabel';
import ChipShadowBadge, { ChipShadowDetail } from './ChipShadowBadge';
import { CompositeScoreBadge, EntryTrackingBadge } from './Step3RankingBadges';

const GROWTH_SECTORS = new Set(['中证信息', '中证电信', '中证工业', '中证可选']);
const DEFENSIVE_SECTORS = new Set(['中证医药', '中证消费', '中证公用', '中证能源']);

interface WeeklySummaryProps {
  onNavigate?: (tab: string, anchor?: string, highlight?: string) => void;
}

export default function WeeklySummary({ onNavigate }: WeeklySummaryProps) {
  const { data } = useFundData();
  const [openEciBonus, setOpenEciBonus] = useState<string | null>(null);
  const indices = data.indices;

  const myStocks = data.stocks || [];
  const holdStocks = myStocks.filter((s) => s.group === 'hold');
  const step3ByCode = new Map((data.funnel?.steps.find((step) => step.key === 'vcp')?.rows || []).map((item) => [item.code, item]));
  const watchStocks = myStocks
    .filter((s) => s.group === 'watch')
    .map((s) => ({ ...s, step3: step3ByCode.get(s.code) }))
    .sort((a, b) => (a.step3?.compositeRank ?? Number.MAX_SAFE_INTEGER) - (b.step3?.compositeRank ?? Number.MAX_SAFE_INTEGER));
  // 观察股直接复用第3步综合分和全局排名；未入围者保持原顺序且不伪造高分。
  const myETFs = data.myETF || [];
  const sectors = data.sectorCommentary || [];

  // 融资余额分级预警：红灯=3日增量÷流通市值≥3%（脉冲）；黄灯=连续5日增持且5日增量占比≥0.5%（Tushare 融资融券口径，T+1 披露）
  const marginMap = new Map((data.marginWatch?.items || []).map((m) => [m.code, m]));
  const hasMarginAlert = (data.marginWatch?.items || []).some((m) => m.level || m.triggered);
  const marginBadge = (code?: string) => {
    const mw = code ? marginMap.get(code) : undefined;
    if (!mw) return null;
    const isAlert = mw.level ? mw.level === 'alert' : mw.triggered;
    if (isAlert) {
      return (
        <div className="mt-1">
          <Badge
            className="text-[9px] h-4 px-1.5 bg-red-500 text-white border-0 animate-pulse"
            title="红灯：3 日融资余额增量 ÷ 流通市值 ≥3%（Tushare 融资融券口径，T+1 披露）"
          >
            🔥融资3日{mw.inc3d >= 0 ? '+' : ''}{mw.inc3d}亿·占流通{mw.incPct}%
          </Badge>
        </div>
      );
    }
    if (mw.level === 'watch') {
      return (
        <div className="mt-1">
          <Badge
            className="text-[9px] h-4 px-1.5 bg-amber-400 text-white border-0"
            title={`黄灯·温和增持：连续${mw.consecutiveUpDays}个交易日增持，5日累计${(mw.inc5d ?? 0) >= 0 ? '+' : ''}${mw.inc5d ?? 0}亿（占流通市值${mw.inc5dPct}%）；连续5日增持且占比≥0.5%触发（Tushare 融资融券口径，T+1 披露）`}
          >
            ⚠融资增持{mw.consecutiveUpDays}日·{mw.inc5dPct}%
          </Badge>
        </div>
      );
    }
    return null;
  };

  // 个股逆行日流水徽标：近120日逆行天数（2026-09-26 改版④口径）
  const rsMap = new Map((data.stockRS?.items || []).map((r) => [r.code, r]));
  const rsBadge = (code?: string) => {
    const rs = code ? rsMap.get(code) : undefined;
    if (!rs) return null;
    const n = rs.reverseCount ?? 0;
    const flow = (rs.reverseDays || []).map((dd: any) =>
      `${dd.date} ${dd.pct >= 0 ? '+' : ''}${dd.pct}%（${dd.idxPct !== undefined && dd.secPct !== undefined ? `大盘${dd.idxPct}%/板块${dd.secPct}%` : `${dd.base}${dd.basePct}%`}）${dd.big ? `⭐放量${dd.volX}倍` : ''}${dd.ann ? '*' : ''}`
    ).join('｜');
    const cls = n >= 8 ? 'bg-emerald-500' : n >= 4 ? 'bg-teal-500' : n > 0 ? 'bg-slate-400' : 'bg-slate-300';
    return (
      <div className="mt-1">
        <Badge
          className={`text-[9px] h-4 px-1.5 ${cls} text-white border-0`}
          title={`近120日逆行${n}天（上证跌+板块跌+个股收红/平手，三条件缺一不可，收绿不算）：${flow || '无逆行日'}；⭐=大涨≥3%且放量≥2倍20日均量，*=公告日备注不剔除`}
        >
          ⚔逆行{n}天
        </Badge>
      </div>
    );
  };

  const auctionBadge = (aw?: import('@/hooks/useFundData').AuctionWatchItem | null) => {
    if (!aw) return null;
    const detail = aw.coverageStatus === 'full'
      ? `今日${aw.dayHit ? '记1次' : '不记次'}；曾破-5%=${aw.everBelowMinus5 ? '是' : '否'}，9:25回到>=-5%=${aw.recoveredAtOrAboveMinus5 ? '是' : '否'}。最深${aw.minPct ?? '—'}%（${aw.minTime || '—'}），竞价末${aw.lastPct ?? '—'}%，修复${aw.repairPct ?? '—'}个百分点。当天多次击穿也只记1次；连续纳入期间累计${aw.cumulativeCount}天，离开两处名单后重新纳入从0开始。`
      : `今日竞价覆盖不完整，不判定是否记1；历史累计${aw.cumulativeCount}天保留。覆盖${aw.firstTime || '—'}～${aw.lastTime || '—'}。${aw.error || ''}`;
    if (aw.coverageStatus !== 'full' || aw.dayHit == null) {
      return <Badge variant="outline" className="text-[9px] h-4 px-1 border-slate-200 text-slate-400" title={detail}>竞价未完整·累计{aw.cumulativeCount}天</Badge>;
    }
    return (
      <Badge className={`text-[9px] h-4 px-1 border-0 ${aw.dayHit ? 'bg-orange-500 text-white' : aw.cumulativeCount > 0 ? 'bg-amber-100 text-amber-700' : 'bg-slate-100 text-slate-500'}`} title={detail}>
        {aw.dayHit ? `⚠今日+1·累计${aw.cumulativeCount}天` : `竞价累计${aw.cumulativeCount}天`}
      </Badge>
    );
  };

  const pctClass = (v?: number) =>
    (v ?? 0) >= 0 ? 'text-red-500' : 'text-green-500';
  const fmtPct = (v?: number) => `${(v ?? 0) >= 0 ? '+' : ''}${(v ?? 0).toFixed(2)}%`;

  // 细分指数总评：领涨/领跌 + 市场风格
  let sectorSummary = '';
  if (sectors.length > 0) {
    const ranked = [...sectors].sort((a, b) => b.pctChg - a.pctChg);
    const leader = ranked[0];
    const laggard = ranked[ranked.length - 1];
    let style = '均衡';
    if (GROWTH_SECTORS.has(leader.name)) style = '偏成长';
    else if (DEFENSIVE_SECTORS.has(leader.name)) style = '偏防御';
    sectorSummary = `今日${leader.name}领涨 ${fmtPct(leader.pctChg)}，${laggard.name}领跌 ${fmtPct(laggard.pctChg)}，市场风格${style}`;
  }

  const sectorToneClass: Record<string, string> = {
    up: 'bg-red-50 border-red-100',
    down: 'bg-green-50 border-green-100',
    flat: 'bg-slate-50 border-slate-200',
  };

  // 五路资金态度条（fundSources）已于 2026-09-27 按用户指令删除

  // ====== 五步漏斗（2026-09-27 重构：速览/双轴/VCP/排雷四卡已并入漏斗；此处仅保留漏斗仍用的变量） ======
  const mw = data.mineWatch;
  const axes = data.dualAxes;
  const shortSectors = axes?.short?.sectors ?? [];
  const shortConcepts = axes?.short?.concepts ?? [];

  return (
    <div className="space-y-4">
      {/* Week Header */}
      <div className="flex items-center justify-between">
        <div>
          <h2 className="text-lg font-bold text-slate-800">本周资金监测 ({data.week})</h2>
          <p className="text-sm text-slate-500">大盘: {data.marketStatus}</p>
        </div>
        <div className="flex gap-2">
          {Object.entries(indices).map(([key, idx]) => (
            <div key={key} className="bg-white border border-slate-200 rounded-lg px-3 py-1.5 text-center shadow-sm">
              <p className="text-xs text-slate-400">{idx.name}</p>
              <p className="text-sm font-bold text-slate-700">{idx.value.toFixed(2)}</p>
              <p className={`text-xs font-medium ${idx.change >= 0 ? 'text-red-500' : 'text-green-500'}`}>
                {idx.change >= 0 ? '+' : ''}{idx.change}%
              </p>
            </div>
          ))}
        </div>
      </div>

      {extremeReboundActive(data) && (
        <div className="rounded-lg border-2 border-emerald-400 bg-emerald-50 px-4 py-3 text-emerald-900 shadow-sm">
          <p className="text-sm font-bold">⚡ 当周动态RSI6进入20以下区域 · 极端修复临时窗</p>
          <p className="text-[11px] mt-1">{data.longWindow?.extremeRebound?.reason}；任一宽基单独触发，旧风险与估值门不否决；全部离开20以下区域即关闭，这不是普通趋势开窗，非投资建议。</p>
          <div className="mt-1 space-y-0.5 text-[10px]">
            {(data.longWindow?.triggerDetails || []).map((r) => (
              <p key={r.indexCode}>
                {r.indexName}：{r.dynamicWeeklyRsiDate || r.dailyDate || '日期缺失'} 当周动态RSI6={r.dynamicWeeklyRsi6 ?? '—'}≤20；周内会变化
              </p>
            ))}
          </div>
          {data.oversoldValueDirections?.visible && (
            <div className="mt-2 rounded-md border border-emerald-200 bg-white/60 px-2.5 py-2">
              <p className="text-[11px] leading-relaxed">{oversoldValueDirectionsText(data)}</p>
              <button type="button" aria-controls="oversold-value-directions"
                      className="mt-1 text-[10px] font-semibold underline underline-offset-2"
                      onClick={() => onNavigate?.('sectors', 'oversold-value-directions')}>
                查看行业/大概念自身历史估值、双龙头与数据限制 →
              </button>
            </div>
          )}
          {data.dividendWatch?.visible && (
            <div className="mt-2 rounded-md border border-cyan-200 bg-white/60 px-2.5 py-2">
              <p className="text-[11px] leading-relaxed">{dividendDefenseText(data)}</p>
              <button type="button" aria-controls="index-dividend-defensive"
                      className="mt-1 text-[10px] font-semibold underline underline-offset-2"
                      onClick={() => onNavigate?.('sectors', 'index-dividend-defensive')}>
                查看逐指数高股息防御完整榜与数据覆盖 →
              </button>
            </div>
          )}
        </div>
      )}

      {/* BOLL99·RSI：强硬减仓 > 完整抄底 > 超跌反弹观察 */}
      {((data.broadOsc?.sellAlerts?.length ?? 0) > 0 || (data.broadOsc?.buyWindows?.length ?? 0) > 0 || (data.broadOsc?.reboundWatch?.length ?? 0) > 0) && (
        <button
          type="button"
          onClick={() => onNavigate?.('national', 'broad-osc')}
          className={`w-full text-left rounded-lg border px-4 py-3 shadow-sm transition-shadow hover:shadow-md ${
            (data.broadOsc?.sellAlerts?.length ?? 0) > 0
              ? 'border-red-400 bg-red-50 text-red-800'
              : (data.broadOsc?.buyWindows?.length ?? 0) > 0
                ? 'border-emerald-400 bg-emerald-50 text-emerald-800'
                : 'border-amber-400 bg-amber-50 text-amber-800'
          }`}
        >
          {(data.broadOsc?.sellAlerts?.length ?? 0) > 0 ? (
            <>
              <p className="text-sm font-bold">🚨 强硬减仓警报：{data.broadOsc?.sellAlerts?.join('、')}</p>
              <p className="text-[11px] mt-0.5">收回上轨下方 + RSI 不再创新高 + 量能异常：标准窗口关闭；当周动态RSI6≤20新门独立判定，不因此被否决。查看状态证据 →</p>
            </>
          ) : (data.broadOsc?.buyWindows?.length ?? 0) > 0 ? (
            <>
              <p className="text-sm font-bold">🟢 完整抄底窗口：{data.broadOsc?.buyWindows?.join('、')}</p>
              <p className="text-[11px] mt-0.5">日线确认 + 周线BOLL前提 + 周MA50＞MA150＞MA200；寻找板块题材个股。查看状态证据 →</p>
              {(data.broadOsc?.reboundWatch?.length ?? 0) > 0 && (
                <p className="text-[11px] mt-1 text-amber-700">另有超跌反弹观察：{data.broadOsc?.reboundWatch?.join('、')}（非趋势级做多，不升档）</p>
              )}
            </>
          ) : (
            <>
              <p className="text-sm font-bold">🟡 超跌反弹观察：{data.broadOsc?.reboundWatch?.join('、')}</p>
              <p className="text-[11px] mt-0.5">日线确认且周线BOLL前提通过，但周MA未多头：抢反弹性质，非趋势级做多，不升档。查看状态证据 →</p>
            </>
          )}
        </button>
      )}

      {/* ====== 五步漏斗（2026-09-27 用户正式指令重构：0窗口→1宽基→2板块→3个股→4排雷） ====== */}
      {(() => {
        const fn = data.funnel;
        const lampColor = (l?: string) =>
          l === '🟢' ? 'bg-emerald-500' : l === '🔴' ? 'bg-red-500' : 'bg-amber-400';
        const lampBorder = (l?: string) =>
          l === '🟢' ? 'border-emerald-300' : l === '🔴' ? 'border-red-300' : 'border-amber-300';
        const winClosed = fn?.window !== 'open';
        if (!fn || !fn.steps) {
          return (
            <Card className="border-slate-200 shadow-sm">
              <CardContent className="p-4">
                <p className="text-xs text-slate-400">五步漏斗数据积累中（等待晚间数据任务生成 funnel 块）</p>
              </CardContent>
            </Card>
          );
        }
        const navFor = (key: string) =>
          key === 'window' ? () => onNavigate?.('bonds', 'bond-margin')
          : key === 'broad' ? () => onNavigate?.('national')
          : key === 'sector' ? () => onNavigate?.('tools', 'bottom-watch')
          : key === 'vcp' ? () => onNavigate?.('tools')
          : undefined;
        const stepsView = buildFunnelStepViews(data);
        return (
          <div>
            {/* 当日路径总结（点击跳对应步骤） */}
            <div className="mb-3 rounded-lg border border-indigo-200 bg-gradient-to-r from-indigo-50/70 via-white to-emerald-50/60 px-3 py-2 shadow-sm">
              <p className="text-[10px] text-slate-400 mb-1">当日路径 · 点击跳步骤 · {fn.trade_date}</p>
              <div className="flex items-center gap-1 flex-wrap">
                {stepsView.map((st, i) => (
                  <span key={st.key} className="flex items-center gap-1">
                    {i > 0 && <span className="text-slate-300 text-xs">→</span>}
                    <button
                      className={`text-[11px] font-semibold rounded-full px-2 py-0.5 border ${lampBorder(st.lamp)} bg-white hover:bg-indigo-50 transition-colors`}
                      onClick={() => document.getElementById(`funnel-step-${st.n}`)?.scrollIntoView({ behavior: 'smooth', block: 'start' })}
                    >
                      {st.lamp} {st.title}
                    </button>
                  </span>
                ))}
              </div>
              <p className="text-[11px] text-slate-600 mt-1 font-medium">{fn.path}</p>
            </div>

            {/* 五步卡片（编号圆点+竖线串联） */}
            <div className="space-y-3">
              {stepsView.map((st) => (
                <div key={st.key} id={`funnel-step-${st.n}`} className="relative pl-10 scroll-mt-20">
                  {st.n < 4 && <div className="absolute left-[19px] top-9 -bottom-3 w-0.5 bg-slate-200" />}
                  <div className={`absolute left-2 top-3 w-6 h-6 rounded-full flex items-center justify-center text-[12px] font-bold text-white shadow-sm ${lampColor(st.lamp)}`}>
                    {st.n}
                  </div>
                  <Card
                    className={`${lampBorder(st.lamp)} shadow-sm ${navFor(st.key) ? 'cursor-pointer hover:shadow-md transition-shadow' : ''}`}
                    onClick={navFor(st.key)}
                  >
                    <CardContent className="p-4">
                      <div className="flex items-center gap-2 mb-1.5 flex-wrap">
                        <span className="text-base leading-none">{st.lamp}</span>
                        <Badge className={`text-[10px] h-[18px] px-1.5 border-0 text-white ${lampColor(st.lamp)}`}>第{st.n}步</Badge>
                        <h3 className="text-sm font-bold text-slate-800">{st.title}</h3>
                        <span className="text-xs font-semibold text-slate-600">{st.conclusion}</span>
                        {winClosed && st.n > 0 && (
                          <Badge className="text-[9px] h-4 px-1.5 border-0 bg-slate-400 text-white">窗口未开·信号仅观察</Badge>
                        )}
                      </div>
                      <p className="text-[11px] text-slate-400 mb-2">{st.guide}</p>

                      {st.key === 'window' && (
                        <div className="mb-2 rounded-lg border border-sky-100 bg-sky-50/50 px-2 py-1.5">
                          {data.longWindow?.indexWindows && (
                            <>
                              <p className="text-[11px] font-bold text-sky-900">逐指数结论｜{data.longWindow.indexWindows.summary}</p>
                              <div className="mt-1.5 grid gap-1.5 md:grid-cols-2">
                                {data.longWindow.indexWindows.items.map((r) => (
                                  <div key={r.indexCode} className="flex items-center gap-x-2 gap-y-0.5 flex-wrap rounded border border-sky-100 bg-white/80 px-2 py-1.5" title={r.reason}>
                                    <span className="text-xs font-semibold text-slate-800">{r.indexName}</span>
                                    <Badge className={`text-[10px] h-5 border-0 ${r.decision === 'open' ? 'bg-emerald-600 text-white' : r.decision === 'trial' ? 'bg-amber-500 text-white' : 'bg-slate-200 text-slate-700'}`}>{r.reference}</Badge>
                                    {r.decision !== 'closed' && r.windowType && (
                                      <Badge className={`text-[9px] h-4 border-0 ${r.decision === 'trial' ? 'bg-amber-100 text-amber-800' : 'bg-emerald-100 text-emerald-700'}`}>{r.windowType}</Badge>
                                    )}
                                    {r.score != null ? (
                                      <span className="text-[10px] text-slate-600">
                                        四层 {r.score.toFixed(0)}/{data.longWindow?.indexWindows?.openScore ?? 60}分 · 估值{r.valuationComponent?.toFixed(0) ?? '—'}/40 · 债息{r.liquidityComponent?.toFixed(0) ?? '—'}/25 · 资金{r.smartComponent ?? 0}/20 · 冰点{r.iceComponent ?? 0}/15
                                      </span>
                                    ) : (
                                      <span className="text-[10px] text-slate-500">可得历史{r.windowYears}年 · 估值样本不足</span>
                                    )}
                                    {r.decision === 'trial' && (
                                      <span className="block w-full text-[10px] font-medium text-amber-800">国内条件通过，海外利率扣分；仅低仓位左侧试仓，不是四层共振全窗。</span>
                                    )}
                                    {r.decision === 'closed' && !!r.blockers?.length && (
                                      <span className="block w-full text-[10px] font-medium text-amber-700">未过：{r.blockers.join('、')}</span>
                                    )}
                                    {r.technicalReference?.available && (
                                      <span className="block w-full text-[10px] text-sky-700">
                                        技术参考（截至{r.technicalReference.tradeDate || '—'}）｜{r.technicalReference.summary}<br />
                                        周MA20/50/150/200：{r.technicalReference.ma20 ?? '—'} / {r.technicalReference.ma50 ?? '—'} / {r.technicalReference.ma150 ?? '—'} / {r.technicalReference.ma200 ?? '—'}
                                      </span>
                                    )}
                                  </div>
                                ))}
                              </div>
                              <details className="mt-1.5 rounded border border-sky-100 bg-white/60 px-2 py-1">
                                <summary className="cursor-pointer text-[10px] font-semibold text-sky-800">计算口径（无需阅读宏观也能直接看上方结论）</summary>
                                <p className="mt-1 text-[10px] font-semibold text-sky-800">{data.longWindow.indexWindows.liquidity.summary}</p>
                                <p className="mt-0.5 text-[10px] text-slate-500">{data.longWindow.indexWindows.liquidity.items.map((x) => x.reason).join('；')}</p>
                                <p className="mt-1 text-[10px] text-slate-400">{data.longWindow.indexWindows.rule}</p>
                                {data.longWindow.indexWindows.liquidity.dataNote && (
                                  <p className="mt-1 text-[10px] text-amber-700">{data.longWindow.indexWindows.liquidity.dataNote}</p>
                                )}
                              </details>
                            </>
                          )}
                          {data.broadObservation && (
                            <details className="mt-1.5 border-t border-sky-100 pt-1.5">
                              <summary className="cursor-pointer text-[10px] font-semibold text-sky-800">
                                周RSI6的20区域技术参考：{data.broadObservation.qualifiedCount}只触发 · 不独立开窗
                              </summary>
                              <div className="mt-1 grid gap-1">
                                {data.broadObservation.items.map((r) => (
                                  <div key={r.indexCode} className="flex items-center gap-x-2 gap-y-0.5 flex-wrap text-[10px] text-slate-600" title={r.rsiReason || ''}>
                                    <span className={`font-semibold ${r.qualified ? 'text-emerald-700' : 'text-slate-700'}`}>{r.qualified ? '✓' : '—'} {r.indexName}</span>
                                    <span>当周动态RSI6 {r.dynamicWeeklyRsi6 ?? '—'}（{r.dynamicWeeklyRsiDate || '缺'}）· {r.inOversoldZone ? '处于20以下区域' : r.dynamicWeeklyFresh ? '未处于20以下区域' : '行情缺失或不新鲜'}</span>
                                  </div>
                                ))}
                              </div>
                            </details>
                          )}
                        </div>
                      )}

                      {/* 第1步：宽基四态 + ETF 买点 */}
                      {st.key === 'broad' && (
                        <div className="space-y-1">
                          {(st.rows || []).map((r) => (
                            <div key={r.indexCode} className="flex items-center gap-2 flex-wrap rounded-lg px-2 py-1 hover:bg-indigo-50/50">
                              <span className="text-xs font-semibold text-slate-800 flex-shrink-0">{r.indexName}</span>
                              <span className="text-[10px] text-slate-400 flex-shrink-0">{(r.etfCode || '').split('.')[0]}</span>
                              <Badge className={`text-[9px] h-4 px-1 border-0 flex-shrink-0 ${
                                r.label4 === '阶段底部' ? 'bg-emerald-500 text-white' :
                                r.label4 === '多头排列' ? 'bg-red-500 text-white' :
                                r.label4 === '窄幅波动' ? 'bg-sky-500 text-white' :
                                r.label4 === '高位' ? 'bg-slate-500 text-white' : 'bg-slate-300 text-white'
                              }`}>{r.label4}</Badge>
                              <Badge variant="outline" className="text-[9px] h-4 px-1 border-indigo-200 text-indigo-600 flex-shrink-0">{r.state}</Badge>
                              {broadOscFor(data, r.indexCode) && (
                                <Badge className={`text-[9px] h-4 px-1 border-0 flex-shrink-0 ${
                                  broadOscFor(data, r.indexCode).state === '超卖观察' ? 'bg-sky-500 text-white' :
                                  broadOscFor(data, r.indexCode).state === '完整抄底窗口' ? 'bg-emerald-600 text-white' :
                                  broadOscFor(data, r.indexCode).state === '强硬减仓' ? 'bg-rose-600 text-white' :
                                  broadOscFor(data, r.indexCode).state === '中性' ? 'bg-slate-300 text-slate-600' : 'bg-amber-500 text-white'
                                }`}>{broadOscFor(data, r.indexCode).state}</Badge>
                              )}
                              <span className="text-[10px] text-slate-500">
                                {r.pct1y != null ? `一年分位${r.pct1y}%` : ''}{r.maAlign ? ` · ${r.maAlign}` : ''}
                                {r.pivot != null ? ` · 枢轴${r.pivot} · 距${r.distPct}% · 失效${r.invalidation}` : ''}
                              </span>
                            </div>
                          ))}
                          {(!st.rows || st.rows.length === 0) && (
                            <p className="text-xs text-slate-400 px-2">今日无合乎要求的入围</p>
                          )}
                        </div>
                      )}

                      {/* 第2步：核心沿用原严格口径；观察层仅补漏，默认折叠且不取得共振资格。 */}
                      {st.key === 'sector' && (
                        <div className="space-y-1">
                          <p className="px-2 text-[10px] font-semibold text-orange-700">核心板块 {(st.rows || []).length}（原资格、排序与第3步共振联动不变）</p>
                          {(st.rows || []).map((r) => (
                            <div key={r.sector} className="rounded-lg px-2 py-1 hover:bg-orange-50/60">
                              <div className="flex items-center gap-2 flex-wrap">
                                <button
                                  className="text-xs font-semibold text-orange-700 flex-shrink-0 underline decoration-dotted underline-offset-2 hover:text-orange-900"
                                  title="跳工具栏对应卡片并高亮该板块"
                                  onClick={(e) => {
                                    e.stopPropagation();
                                    onNavigate?.('tools', r.lifecycle === '积聚期' ? 'bottom-watch' : 'sector-scan', r.sector);
                                  }}
                                >{r.sector}</button>
                                <Badge variant="outline" className={`text-[9px] h-4 px-1 ${r.sectorType === '概念' ? 'border-purple-200 text-purple-700' : 'border-slate-200 text-slate-600'}`}>{r.sectorType || '行业'}</Badge>
                                <Badge className={`text-[9px] h-4 px-1 border-0 flex-shrink-0 ${
                                  r.lifecycle === '积聚期' ? 'bg-teal-500 text-white' : 'bg-orange-500 text-white'
                                }`}>{r.lifecycle}</Badge>
                                {sectorEtfFor(r.sector) && (
                                  <Badge variant="outline" className="text-[9px] h-4 px-1 border-orange-200 text-orange-700 flex-shrink-0">
                                    {sectorEtfFor(r.sector).name} {sectorEtfFor(r.sector).code}
                                  </Badge>
                                )}
                                {r.dual && <Badge className="text-[9px] h-4 px-1 border-0 bg-red-500 text-white flex-shrink-0">🔥双档共振</Badge>}
                                {r.pattern && (
                                  <Badge className="text-[9px] h-4 px-1 border-0 bg-indigo-500 text-white flex-shrink-0" title={r.patternEvidence}>
                                    {r.pattern}·缩量{(r.volRatio ?? 0).toFixed(2)}
                                  </Badge>
                                )}
                                {r.smart && (
                                  <Badge className={`text-[9px] h-4 px-1 border-0 flex-shrink-0 text-white ${
                                    r.smart.verdict === '✅有效' ? 'bg-emerald-600' :
                                    r.smart.verdict === '❌无效' ? 'bg-rose-600' : 'bg-slate-400'
                                  }`} title={`聪明钱超额（${r.smart.l1}主动基金${r.smart.proxy ? '代理' : ''}，T+1净值）：YTD超额中位 ${r.smart.exytdMed ?? '—'}%`}>
                                    {r.smart.verdict === '✅有效' ? '✅聪明钱' : r.smart.verdict === '❌无效' ? '❌主动资金未验证' : '聪明钱中性'}
                                    {r.smart.proxy && `·${r.smart.l1}代理`}
                                  </Badge>
                                )}
                                {r.eciBonus && (
                                  <button type="button" onClick={(e) => { e.stopPropagation(); setOpenEciBonus(openEciBonus === r.sector ? null : r.sector); }}>
                                    <Badge className="text-[9px] h-4 px-1 border-0 bg-violet-500 text-white flex-shrink-0" title="母板块ECI前10且资金达标；展开子板块四维评分前3">
                                      +ECI·{r.eciBonus.parent}前10 {openEciBonus === r.sector ? '▲' : '▼'}
                                    </Badge>
                                  </button>
                                )}
                                {r.eciAligned?.eci != null && (
                                  <Badge variant="outline" className="text-[9px] h-4 px-1 border-cyan-200 bg-cyan-50 text-cyan-700 flex-shrink-0" title={`第2步同池ECI ${r.eciAligned.eci}；排序加减${r.eciAligned.adjustment}，样本${r.eciAligned.sampleDays}日`}>
                                    ECI {r.eciAligned.eci}·{r.eciAligned.adjustment >= 0 ? '+' : ''}{r.eciAligned.adjustment}
                                  </Badge>
                                )}
                                {r.rotation && (
                                  <Badge className={`text-[9px] h-4 px-1 border-0 flex-shrink-0 text-white ${
                                    r.rotation.overheat ? 'bg-rose-600' : r.rotation.phase === '中段' ? 'bg-amber-500' : 'bg-emerald-500'
                                  }`} title={`轮动热度（每日涨幅榜）：近10日上榜${r.rotation.hits10}次·当前连续${r.rotation.streak}天${r.rotation.overheat ? '——轮动上涨已久·追高风险，第2步已沉底降权' : ''}`}>
                                    {r.rotation.overheat ? '🔥轮动过热·已降权' : r.rotation.phase === '中段' ? '🟠轮动中段' : '🟢轮动启动'}
                                  </Badge>
                                )}
                                <span className="text-[11px] text-slate-500 flex-1 min-w-[120px]">{r.reason}</span>
                                <span className="text-[11px] text-slate-600 flex-shrink-0">
                                  双龙头：{(r.leaders || []).length > 0
                                    ? r.leaders.map((l: any) => `${l.mine ? '⛔' : ''}${l.name}${(l.pctChg ?? 0) >= 0 ? '+' : ''}${l.pctChg}%`).join('、')
                                    : '暂无（待数据）'}
                                </span>
                              </div>
                              {r.eciBonus && openEciBonus === r.sector && (
                                <div className="mt-1.5 ml-2 rounded-md border border-violet-100 bg-violet-50/50 px-2 py-1.5">
                                  <p className="text-[9px] text-violet-500 mb-1">母板块 ECI {r.eciBonus.parentEci} · 子板块四维评分前3（各维满分15；30日净流入均为正）</p>
                                  {(r.eciBonus.subs || []).map((sub: any) => (
                                    <div key={sub.name} className="flex items-center gap-x-2 gap-y-0.5 flex-wrap text-[10px] text-slate-600 py-0.5 border-t border-violet-100/70 first:border-0">
                                      <span className="font-semibold text-violet-700">{sub.name} · ECI {sub.eci}</span>
                                      <span>资金{sub.fundScore} / 趋势{sub.trendScore} / 动量{sub.momentumScore} / 活跃{sub.activityScore}</span>
                                      <span className="text-red-500">30日+{sub.inflow30d}亿</span>
                                      <span className="text-slate-400">方向一致{sub.positiveRatio}%</span>
                                    </div>
                                  ))}
                                </div>
                              )}
                            </div>
                          ))}
                          {(!st.rows || st.rows.length === 0) && (
                            <p className="text-xs text-slate-400 px-2">今日无核心入选（资金流入且板块形态双达标的板块为空）</p>
                          )}
                          {(st.observationRows || []).length > 0 && (
                            <details className="mx-1 mt-2 rounded-lg border border-sky-200 bg-sky-50/40 px-2 py-1.5" onClick={(e) => e.stopPropagation()}>
                              <summary className="cursor-pointer text-[10px] font-semibold text-sky-800">
                                观察板块 {(st.observationRows || []).length}（中期资金／趋势补漏；不升级核心、不产生共振）
                              </summary>
                              <p className="mt-1 text-[9px] text-slate-500">用于发现核心门之外的板块与个股联动；短线热度只提示节奏风险。</p>
                              <div className="mt-1 max-h-80 space-y-1 overflow-y-auto pr-1">
                                {(st.observationRows || []).map((r: any) => (
                                  <div key={`watch-${r.sector}`} className="rounded border border-sky-100 bg-white/75 px-2 py-1.5">
                                    <div className="flex items-center gap-x-2 gap-y-1 flex-wrap">
                                      <button
                                        type="button"
                                        className="text-xs font-semibold text-sky-700 underline decoration-dotted underline-offset-2"
                                        onClick={() => onNavigate?.('tools', r.lifecycle === '积聚期' ? 'bottom-watch' : 'sector-scan', r.sector)}
                                      >{r.sector}</button>
                                      <Badge variant="outline" className={`text-[9px] h-4 px-1 ${r.sectorType === '概念' ? 'border-purple-200 text-purple-700' : 'border-slate-200 text-slate-600'}`}>{r.sectorType || '行业'}</Badge>
                                      <Badge variant="outline" className="text-[9px] h-4 px-1 border-sky-200 text-sky-700">观察联动</Badge>
                                      {r.earlyScan && <Badge className="text-[9px] h-4 px-1 border-0 bg-sky-600 text-white" title="来自扫描榜吸筹中/低位关注；只提前观察，等待原严格核心门">提前资金·{r.scanEvidence?.status}</Badge>}
                                      {r.eciAligned?.eci != null && <Badge variant="outline" className="text-[9px] h-4 px-1 border-cyan-200 text-cyan-700" title="与第2步、个股形态共用同一行业/概念目录">ECI {r.eciAligned.eci}</Badge>}
                                      {r.lifecycle && r.lifecycle !== '半路' && <Badge className="text-[9px] h-4 px-1 border-0 bg-slate-400 text-white">{r.lifecycle}</Badge>}
                                      {r.pattern && <Badge className="text-[9px] h-4 px-1 border-0 bg-indigo-400 text-white" title={r.patternEvidence}>{r.pattern}·缩量{(r.volRatio ?? 0).toFixed(2)}</Badge>}
                                      {r.shortRisk && <Badge className="text-[9px] h-4 px-1 border-0 bg-amber-500 text-white" title={r.shortRisk.note}>短线/过热仅提示</Badge>}
                                      <span className="text-[10px] text-slate-500">双龙头：{(r.leaders || []).length > 0 ? r.leaders.map((l: any) => `${l.mine ? '⛔' : ''}${l.name}`).join('、') : '暂无'}</span>
                                    </div>
                                    <p className="mt-0.5 text-[10px] leading-relaxed text-slate-500">{r.reason}</p>
                                  </div>
                                ))}
                              </div>
                            </details>
                          )}
                          {(st.dropped || []).length > 0 && (
                            <p className="text-[10px] text-amber-600 px-2">
                              ⚠ 资金流入但形态卡掉：{(st.dropped || []).map((d: any) => `${d.sector}（${d.why}）`).join('；')}
                            </p>
                          )}
                          {st.collapsed && Object.keys(st.collapsed).length > 0 && (
                            <p className="text-[10px] text-slate-400 px-2 pt-1 border-t border-slate-100">
                              其余板块（折叠）：{Object.entries(st.collapsed).map(([k, v]) => `${k}${v}`).join(' · ')}（生命周期：积聚/启动/主升/高潮/退潮/半路，仅展开积聚+启动）
                            </p>
                          )}
                          {/* 聪明钱整表已删；第2步徽章与这一行摘要继续保留。 */}
                          {data.sectorSmartMoney && (() => {
                            const sms = data.sectorSmartMoney.sectors;
                            const good = sms.filter((s) => s.verdict === '✅有效').map((s) => s.sector);
                            const bad = sms.filter((s) => s.verdict === '❌无效').length;
                            const mid = sms.filter((s) => s.verdict === '中性').length;
                            const na = sms.length - good.length - bad - mid;
                            return (
                              <p className="text-[10px] text-emerald-700 px-2 pt-1 border-t border-emerald-100">
                                聪明钱：{good.length > 0 ? `${good.join('、')}✅有效` : '无✅有效板块'}，
                                其余 ❌无效{bad}·中性{mid}{na > 0 ? `·无样本${na}` : ''}
                              </p>
                            );
                          })()}
                          {/* 短线题材轴（保留自原并联双轴短线轴，与主线独立） */}
                          {(shortSectors.length > 0 || shortConcepts.length > 0) && (
                            <div className="mt-2 pt-2 border-t border-rose-100">
                              <p className="text-[10px] font-semibold text-rose-600 px-2 mb-1">短线题材（与主线独立，需自行甄别）</p>
                              {shortSectors.map((s) => (
                                <div key={s.sector} className="flex items-center gap-2 flex-wrap rounded-lg px-2 py-1 hover:bg-rose-50/60">
                                  <span className="text-xs font-semibold text-slate-800 flex-shrink-0">{s.sector}</span>
                                  <Badge variant="outline" className="text-[9px] h-4 px-1 border-rose-200 text-rose-600 flex-shrink-0">{s.status}</Badge>
                                  <span className="text-[11px] text-slate-500">
                                    {(s.leaders || []).map((l) => `${l.mine ? '⛔' : ''}${l.name}${l.pctChg >= 0 ? '+' : ''}${l.pctChg}%`).join('、')}
                                  </span>
                                </div>
                              ))}
                              {shortConcepts.map((c) => (
                                <div key={c.name} className="flex items-center gap-2 flex-wrap rounded-lg px-2 py-1 hover:bg-rose-50/60">
                                  <span className="text-xs font-semibold text-rose-800 flex-shrink-0">{c.name}</span>
                                  <span className="text-[11px] font-bold text-red-500 flex-shrink-0">+{c.pctChange}%</span>
                                  <span className="text-[10px] text-slate-400 flex-shrink-0">市值{c.totalMvY}亿·{c.upNum}家涨</span>
                                  <span className="text-[11px] text-slate-500">
                                    {(c.leaders || []).map((l) => `${l.mine ? '⛔' : ''}${l.name}${l.pctChg >= 0 ? '+' : ''}${l.pctChg}%`).join('、')}
                                  </span>
                                </div>
                              ))}
                            </div>
                          )}
                        </div>
                      )}

                      {/* 第3步：高股息仅由每个宽基自身周RSI6独立控制。 */}
                      {st.key === 'vcp' && (() => {
                        const mineCodes = new Set((data.mineWatch?.items || []).map((m) => m.code));
                        const rows = (st.rows || []).filter((r) => formalPatternDisplayable(r) && !mineCodes.has(r.code))
                          .sort((a, b) => (a.compositeRank ?? Number.MAX_SAFE_INTEGER) - (b.compositeRank ?? Number.MAX_SAFE_INTEGER)
                            || (b.compositeScore ?? -1) - (a.compositeScore ?? -1));
                        const resonCount = rows.filter((r) => r.track === 'reson').length;
                        const cherryCount = rows.filter((r) => r.track === 'cherry').length;
                        const reserveCount = rows.filter((r) => r.track === 'reserve').length;
                        const dw = data.dividendWatch;
                        const dividendBoards = (dw?.indexBoards || []).filter((board) => board.open);
                        const renderRow = (r: any) => (
                          <div key={r.code} className={`rounded-lg border px-2 py-1.5 hover:bg-slate-50 ${r.defects?.length ? 'border-amber-200 bg-amber-50/40' : 'border-transparent'} ${r.track === 'reserve' && (r.breakoutAge ?? 0) > 3 ? 'opacity-60' : ''}`}>
                            <div className="flex items-center gap-x-2 gap-y-1 flex-wrap">
                              <span className="text-xs font-semibold text-slate-800">{r.name}</span>
                              <CompositeScoreBadge rank={r.compositeRank} score={r.compositeScore} components={r.compositeComponents} rule={r.compositeRule} />
                              <EntryTrackingBadge tracking={r.entryTracking} />
                              <Badge variant="outline" className={`text-[9px] h-4 px-1 ${r.track === 'reson' ? 'border-violet-200 bg-violet-50 text-violet-700' : r.track === 'cherry' ? 'border-amber-200 bg-amber-50 text-amber-700' : 'border-slate-200 text-slate-600'}`}>
                                {r.track === 'reson' ? '共振' : r.track === 'cherry' ? '精选观察' : '储备观察'}
                              </Badge>
                              <Badge className={`text-[10px] h-[18px] px-1.5 border-0 ${
                                r.pattern === '杯柄型' ? 'bg-violet-500 text-white' :
                                r.pattern === 'VCP收缩型' ? 'bg-orange-500 text-white' : 'bg-slate-500 text-white'
                              }`} title={r.pattern === '杯柄型'
                                ? `历史最高收盘${r.historicalHighClose ?? '—'}(${r.historicalHighDate ?? '—'})·距历史高点${r.distanceToHistoricalHighPct ?? '—'}%·${r.historyScope ?? '历史范围缺失'}·排除原因=${r.historyExclusionReason ?? '无，历史高位门通过'}`
                                : r.vcpEntryId === 'bottom_reversal'
                                ? `${vcpBottomReversalText(r.bottomReversal, r.patternEvidence)}\n${vcpDailyTrendText(r.vcpDailyTrend)}\n${vcpGestationText(r.vcpGestation)}`
                                : r.vcpEntryId === 'low_vol_tight'
                                ? `${vcpLowVolTightText(r.vcpStructure)}\n${vcpDailyTrendText(r.vcpDailyTrend)}\n${vcpGestationText(r.vcpGestation)}`
                                : r.pattern === 'VCP收缩型' ? vcpDailyTrendText(r.vcpDailyTrend)
                                : r.patternEvidence ? patternEvidenceText(r.patternEvidence) : undefined}>
                                {r.patternLabel || (r.vcpEntryId === 'low_vol_tight' ? 'VCP·低量窄幅' : r.pattern)}
                              </Badge>
                              {r.classicScore != null && (
                                <Badge variant="outline" title={r.classicNote} className={`text-[9px] h-4 px-1 ${r.defects?.length ? 'border-amber-200 text-amber-700 bg-amber-50' : r.classicScore >= 85 ? 'border-emerald-200 text-emerald-700 bg-emerald-50' : 'border-slate-200 text-slate-600 bg-slate-50'}`}>
                                  {r.classicLabel}·{r.classicScore}
                                </Badge>
                              )}
                              {r.rotationPenalty > 0 && r.admissionScore != null && (
                                <Badge variant="outline" title={`${r.rotationPenaltyEvidence?.note || ''}\n${r.rotationPenaltyEvidence?.rule || ''}`} className="text-[9px] h-4 px-1 border-rose-200 text-rose-700 bg-rose-50">
                                  入选{r.admissionScore}·轮动-{r.rotationPenalty}
                                </Badge>
                              )}
                              <ChipShadowBadge chip={r.chipShadow} />
                              <span className="text-[11px] text-slate-600">枢轴{r.pivot ?? '—'}</span>
                              <span className="text-[11px] text-slate-600">距枢轴{r.distPct ?? '—'}%</span>
                              <span className={`text-[10px] ${r.moneyConfirmation?.confirmed ? 'font-semibold text-emerald-700' : 'text-slate-500'}`} title={r.moneyConfirmation?.label}>
                                {r.moneyConfirmation?.confirmed ? '资金已确认' : '资金待确认'}·{r.smartMoneyPosDays ?? 0}/10天
                              </span>
                              <Badge variant="outline" className={`text-[9px] h-4 px-1 ${r.sectorLinkTier === 'core' ? 'border-violet-200 text-violet-700' : r.sectorLinkTier === 'watch' ? 'border-sky-200 text-sky-700' : r.sectorLinkTier === 'weak' ? 'border-amber-200 text-amber-700' : 'border-slate-200 text-slate-500'}`} title={r.sectorLinkReason}>
                                {r.sectorLinkLabel || '板块联动'}·{r.resonanceSector || r.sector || '—'}
                              </Badge>
                              {auctionBadge(r.auctionWatch)}
                              {r.entryTier === 'fuzzy' && <Badge className="text-[9px] h-4 px-1 border-0 bg-amber-500 text-white">瑕疵沉底</Badge>}
                            </div>
                            {r.patternEvidence && (
                              <p className="mt-1 text-[10px] leading-relaxed text-slate-500">{patternEvidenceText(r.patternEvidence)}</p>
                            )}
                            {r.vcpEntryId === 'bottom_reversal' && (
                              <div className="mt-1 rounded bg-orange-50 px-2 py-1 text-[10px] leading-relaxed text-orange-800">
                                <p>{vcpBottomReversalText(r.bottomReversal, r.patternEvidence)}</p>
                                <p className="mt-1">{vcpDailyTrendText(r.vcpDailyTrend)}</p>
                                <p className="mt-1">{vcpGestationText(r.vcpGestation)}</p>
                              </div>
                            )}
                            {r.vcpEntryId === 'low_vol_tight' && (
                              <div className="mt-1 rounded bg-orange-50 px-2 py-1 text-[10px] leading-relaxed text-orange-800">
                                <p>{vcpLowVolTightText(r.vcpStructure)}</p>
                                <p className="mt-1">{vcpDailyTrendText(r.vcpDailyTrend)}</p>
                                <p className="mt-1">{vcpGestationText(r.vcpGestation)}</p>
                              </div>
                            )}
                            {r.signalDate && (
                              <p className={`mt-1 rounded px-2 py-1 text-[10px] font-semibold ${r.signalType === 'early' ? 'bg-amber-50 text-amber-800' : 'bg-red-50 text-red-700'}`}>
                                首次信号{r.signalDate} · 枢轴{r.pivot ?? '—'} · 初始失效位{r.initialStop ?? '—'} · 已{r.breakoutAge ?? '—'}日
                              </p>
                            )}
                            {r.patternEpisode && (
                              <p className="mt-1 rounded bg-amber-50 px-2 py-1 text-[10px] leading-relaxed text-amber-800">
                                {r.patternNote} 剩余展示{r.breakoutRemainingDays ?? '—'}个交易日{r.breakoutExitDate ? `·退出日${r.breakoutExitDate}` : ''}
                              </p>
                            )}
                            <PatternHistoryLabel records={r.patternHistory} coverage={r.patternHistoryCoverage} />
                            <ChipShadowDetail chip={r.chipShadow} />
                            {r.defects?.length > 0 && (
                              <p className="text-[10px] text-amber-700 mt-1">具体瑕疵：{r.defects.join('；')}</p>
                            )}
                            {r.track !== 'reson' && r.reserveReasons?.length > 0 && (
                              <p className="text-[10px] text-slate-500 mt-1">观察原因：{r.reserveReasons.join('、')}（不是形态瑕疵；track={r.track}）</p>
                            )}
                          </div>
                        );
                        return (
                          <div className="space-y-1.5" onClick={(e) => e.stopPropagation()}>
                            <div>
                              {data.vcpStocks?.chipShadow?.enabled && (
                                <p className="px-2 pb-1 text-[9px] text-teal-700" title={data.vcpStocks.chipShadow.rule}>
                                  筹码样本第 {data.vcpStocks.chipShadow.trialTradingDays} 个交易日：A {data.vcpStocks.chipShadow.coverage.ready} / B {data.vcpStocks.chipShadow.coverage.partial} / 不足 {data.vcpStocks.chipShadow.coverage.insufficient}；结论分已纳入综合排序，入围、共振、经典分与排雷均不变。
                                </p>
                              )}
                              <details open className="rounded-lg border border-indigo-200 bg-indigo-50/40 px-2 py-1.5" data-step3-composite-list>
                                <summary className="cursor-pointer text-[10px] font-semibold text-indigo-700">全局综合排序 {rows.length} 只（共振 {resonCount} · 精选观察 {cherryCount} · 储备观察 {reserveCount}）</summary>
                                <p className="mt-1 text-[9px] text-indigo-700">基础入选分55% + 共振15% + 筹码15% + 资金确认10% + 无瑕疵5%；筹码不足时剔除该项权重并重归一。只改排序，不改任何资格与硬门。</p>
                                <p className="mt-1 text-[9px] text-slate-500">入选日期按本轮连续入选计算，退出重进重新开始；模拟收益=最新完整交易日未复权收盘÷入选日未复权收盘-1，不含分红、手续费和滑点。近20个交易日内任一日严格跌破此前60日低点者仍统一排除。</p>
                                <div className="mt-1 space-y-1">{rows.length > 0 ? rows.map(renderRow) : <p className="text-[11px] text-slate-400 px-2">无</p>}</div>
                              </details>
                            </div>
                            {(st.bottomShapeRows || []).length > 0 && (
                              <details open className="rounded-lg border border-teal-300 bg-teal-50/60 px-2 py-1.5">
                                <summary className="cursor-pointer text-[10px] font-bold text-teal-800">
                                  底部价格结构观察 {(st.bottomShapeRows || []).length} 只（不计正式入选）
                                </summary>
                                <p className="mt-1 text-[9px] text-teal-800">仅列底部资格合格／待核验且未命中一年高位门、近期60日新低门者；正式底部仍须区间净流入&gt;0且自身估值历史分位≤40%。资格合格不等于即时买点，完整排除记录留在工具栏。</p>
                                <div className="mt-1 space-y-1.5">
                                  {(st.bottomShapeRows || []).map((w: any) => (
                                    <div key={w.code} className="rounded border border-teal-200 bg-white/80 px-2 py-1.5">
                                      <div className="flex items-center gap-x-2 gap-y-1 flex-wrap">
                                        <span className="text-xs font-semibold text-slate-800">{w.name}</span>
                                        <Badge className="text-[9px] h-4 px-1 border-0 bg-teal-600 text-white">底部形态观察</Badge>
                                        <Badge className={`text-[9px] h-4 px-1 border-0 ${w.formalAdmission ? 'bg-emerald-600 text-white' : w.qualificationStatus === 'pending' ? 'bg-slate-500 text-white' : 'bg-amber-500 text-white'}`}>{w.qualificationLabel}</Badge>
                                        {w.classicScore != null && (
                                          <Badge variant="outline" title={w.classicNote} className={`text-[9px] h-4 px-1 ${w.classicScore >= 85 ? 'border-emerald-200 text-emerald-700 bg-emerald-50' : 'border-slate-200 text-slate-600 bg-slate-50'}`}>
                                            {w.classicLabel}·{w.classicScore}
                                          </Badge>
                                        )}
                                        {auctionBadge(w.auctionWatch)}
                                        <ChipShadowBadge chip={w.chipShadow} showRank={false} />
                                      </div>
                                      <p className="mt-1 text-[10px] text-slate-600">{patternEvidenceText(w.patternEvidence)}</p>
                                      <p className="mt-0.5 text-[10px] font-semibold text-amber-700">正式资格：{w.formalAdmission ? '通过' : '未通过'}；{(w.patternReasons || []).join('；')}</p>
                                      <ChipShadowDetail chip={w.chipShadow} showRank={false} />
                                    </div>
                                  ))}
                                </div>
                              </details>
                            )}
                            <details open={dw?.visible ? true : undefined} className={`rounded-lg border px-2 py-1.5 ${dw?.visible ? 'border-cyan-300 bg-cyan-50' : 'border-slate-200 bg-slate-50/70'}`}>
                              <summary className={`cursor-pointer text-[10px] font-semibold ${dw?.visible ? 'text-cyan-800' : 'text-slate-600'}`}>
                                高股息防御 {dw?.visible ? `${dw.triggeredCount}个指数独立触发` : '未展示'}（自身周RSI6严格&lt;20 · 连续5年已实施现金分红）
                              </summary>
                              <p className="mt-1 text-[9px] text-slate-500">先剔除近5年断档、仅短期突击分红及历史缺失者，再按本指数成分正TTM股息率降序取前10；同年多次分红合并，预案不算。</p>
                              <div className="mt-1 grid gap-1.5">
                                {dividendBoards.map((board) => (
                                  <div key={board.indexCode} className="rounded border border-cyan-200 bg-white/70 px-2 py-1">
                                    <p className="text-[10px] font-semibold text-cyan-800">{board.indexName} · 周RSI6 {board.weeklyRsi6 ?? '—'} · asOf {board.asOf || '缺失'} · 实际{board.count}只</p>
                                    <p className="text-[9px] text-slate-500">正股息率{board.coverage.validDividendCount} · 连续5年{board.coverage.longTermDividendCount} · 断档/不足{board.coverage.shortDividendHistoryCount} · 历史缺失{board.coverage.missingDividendHistoryCount}</p>
                                    <div className="mt-1 grid gap-1">
                                      {board.items.map((r) => (
                                        <div key={r.code} className="flex items-center gap-x-2 gap-y-1 flex-wrap rounded bg-white/80 px-2 py-1">
                                          <span className="text-[10px] font-bold text-cyan-700">#{r.rank}</span>
                                          <span className="text-xs font-semibold text-slate-800">{r.name}</span>
                                          <span className="text-[10px] text-slate-400">{r.code}</span>
                                          <span className="text-[11px] font-semibold text-cyan-700">TTM股息率{r.dvTtm}%</span>
                                          <span className="text-[10px] font-medium text-emerald-700" title={r.dividendHistoryReason}>{r.dividendHistoryLabel}</span>
                                          <span className="text-[10px] text-slate-500">{r.tradeDate}</span>
                                        </div>
                                      ))}
                                      {board.count === 0 && <p className="text-[10px] text-amber-700">{board.reasons.join('；')}</p>}
                                    </div>
                                  </div>
                                ))}
                              </div>
                            </details>
                          </div>
                        );
                      })()}

                      {/* 第4步：排雷 */}
                      {st.key === 'mine' && (
                        <div className="space-y-1.5">
                          {(st.rows || []).length > 0 ? (
                            (st.rows || []).map((m) => (
                              <div key={m.code} className="flex items-start gap-2 rounded-lg border border-red-200 bg-white/80 px-2.5 py-1.5">
                                <span className="text-xs font-bold text-red-700 flex-shrink-0 mt-0.5">⛔{m.name}</span>
                                <span className="flex gap-1 flex-shrink-0 mt-0.5">
                                  {(m.types || []).map((t: any) => (
                                    <Badge key={t} className={`text-[9px] h-4 px-1 border-0 ${
                                      t === '资金' ? 'bg-orange-500 text-white' :
                                      t === '消息' ? 'bg-rose-500 text-white' : 'bg-purple-500 text-white'
                                    }`}>{t}</Badge>
                                  ))}
                                </span>
                                <span className="text-[11px] text-slate-600 leading-snug flex-1">
                                  {(m.details || []).map((dd: any) => `${dd.detail}${dd.date ? `（${dd.date}）` : ''}`).join('；')}
                                </span>
                                <span className="text-[9px] text-slate-400 flex-shrink-0 mt-0.5">{m.src}</span>
                              </div>
                            ))
                          ) : (
                            <p className="text-xs text-emerald-600 font-medium px-2">✅ 入围标的今日无雷（命中才上榜，不凑数）</p>
                          )}
                          {mw?.thresholds && <p className="text-[10px] text-slate-400">{mw.thresholds}</p>}
                        </div>
                      )}
                    </CardContent>
                  </Card>
                </div>
              ))}
            </div>
            {fn.note && <p className="text-[10px] text-slate-400 mt-2 pl-10">{fn.note}</p>}
          </div>
        );
      })()}

      {/* 细分指数点评 */}

      {/* 细分指数点评 */}
      {sectors.length > 0 && (
        <div>
          <h3 className="text-base font-bold text-slate-800 mb-2 flex items-center gap-2">
            <Layers className="w-4 h-4 text-indigo-500" />
            细分指数点评
          </h3>
          <p className="text-xs text-slate-500 mb-3 bg-white border border-slate-200 rounded-lg px-3 py-2 shadow-sm">
            {sectorSummary}
          </p>
          <div className="grid grid-cols-2 gap-2">
            {sectors.map((s) => (
              <div key={s.code} className={`border rounded-lg px-3 py-2 ${sectorToneClass[s.tone] || sectorToneClass.flat}`}>
                <div className="flex items-center justify-between">
                  <span className="text-sm font-semibold text-slate-800">{s.name}</span>
                  <span className={`text-sm font-bold ${pctClass(s.pctChg)}`}>{fmtPct(s.pctChg)}</span>
                </div>
                <p className="text-[11px] text-slate-500 mt-0.5 leading-snug">{s.comment}</p>
              </div>
            ))}
          </div>
        </div>
      )}

      {/* 我的个股：固定三只 + 当日第3步形态入围且未被第4步排雷的动态股 */}
      {(holdStocks.length > 0 || watchStocks.length > 0) && (
        <div id="my-stocks">
          <h3 className="text-base font-bold text-slate-800 mb-1 flex items-center gap-2">
            <Briefcase className="w-4 h-4 text-rose-500" />
            我的个股
            <span className="text-[10px] font-normal text-slate-400">截至 {data.stockMembership?.tradeDate || data.updateTime}</span>
          </h3>
          <p className="text-[10px] text-slate-500 mb-3">
            南微医学、上海机场、中国中免固定持股；心脉医疗已清仓移出固定池。其余按第3步形态＋第4步排雷每日进出，累计5日常驻规则已废止。
            当前固定 {myStocks.filter((s) => s.membership === 'fixed').length} 只，漏斗动态 {myStocks.filter((s) => s.membership === 'funnel').length} 只。
          </p>
          {data.auctionWatch && (
            <p className="text-[10px] text-slate-400 -mt-2 mb-3" title={data.auctionWatch.rule}>
              竞价深蹲 {data.auctionWatch.tradeDate}：完整覆盖 {data.auctionWatch.fullCount}/{data.auctionWatch.targetCount}，今日记1共 {data.auctionWatch.eventCount} 只；每天最多记1，连续纳入期间按天累计，不影响入围与排雷。
            </p>
          )}
          {holdStocks.length > 0 && (
            <div className="mb-3">
              <p className="text-xs font-semibold text-slate-500 mb-1.5 flex items-center gap-1">
                <span className="w-1.5 h-1.5 rounded-full bg-rose-500" />
                持股 ({holdStocks.length})
              </p>
              <div className="grid grid-cols-2 gap-2">
                {holdStocks.map((s) => (
                  <div key={s.code} className="bg-white border border-rose-100 rounded-lg px-3 py-2 shadow-sm" data-membership={s.membership}>
                    <div className="flex items-center gap-1.5 min-w-0 flex-wrap">
                      <span className="text-sm font-semibold text-slate-800 truncate">{s.name}</span>
                      {s.industry && (
                        <Badge variant="outline" className="text-[10px] h-4 px-1 border-slate-200 text-slate-500 flex-shrink-0">
                          {s.industry}
                        </Badge>
                      )}
                      <Badge className={`text-[9px] h-4 px-1 border-0 ${s.membership === 'fixed' ? 'bg-rose-500 text-white' : 'bg-violet-500 text-white'}`}
                             title={s.membership === 'fixed' ? '用户指定固定保留，不受漏斗进出影响' : `当日第3步入围且未被第4步排雷；历史累计${s.auto?.days ?? 0}日${s.auto?.since ? `，首次${s.auto.since}` : ''}；次日未入围即退出`}>
                        {s.membership === 'fixed' ? '固定' : `漏斗动态${s.auto?.days ? `·累计${s.auto.days}日` : ''}`}
                      </Badge>
                    </div>
                    <div className="flex items-end justify-between mt-0.5">
                      <span className="text-[10px] text-slate-400">{s.code}{s.quoteDate ? ` · ${s.quoteDate}` : ''}</span>
                      <div className="text-right leading-tight">
                        <span className="text-sm font-bold text-slate-700 mr-1.5">{s.close?.toFixed(2) ?? '-'}</span>
                        <span className={`text-xs font-semibold ${s.pctChg == null ? 'text-slate-400' : pctClass(s.pctChg)}`}>{s.pctChg == null ? '—' : fmtPct(s.pctChg)}</span>
                      </div>
                    </div>
                    <div className="mt-1 flex items-center gap-1 flex-wrap">
                      {auctionBadge(s.auctionWatch)}
                      {marginBadge(s.code)}
                      {rsBadge(s.code)}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}
          {watchStocks.length > 0 && (
            <div>
              <p className="text-xs font-semibold text-slate-500 mb-1.5 flex items-center gap-1">
                <Eye className="w-3 h-3 text-slate-400" />
                观察股 ({watchStocks.length})
              </p>
              <div className="grid grid-cols-2 gap-2">
                {watchStocks.map((s) => (
                  <div key={s.code} className="bg-white border border-slate-200 rounded-lg px-3 py-2 shadow-sm" data-membership={s.membership} data-watch-code={s.code} data-step3-rank={s.step3?.compositeRank}>
                    <div className="flex items-center gap-1.5 min-w-0 flex-wrap">
                      <span className="text-sm font-semibold text-slate-800 truncate">{s.name}</span>
                      {s.industry && (
                        <Badge variant="outline" className="text-[10px] h-4 px-1 border-slate-200 text-slate-500 flex-shrink-0">
                          {s.industry}
                        </Badge>
                      )}
                      <Badge className={`text-[9px] h-4 px-1 border-0 ${s.membership === 'fixed' ? 'bg-rose-500 text-white' : 'bg-violet-500 text-white'}`}
                             title={s.membership === 'fixed' ? '用户指定固定保留，不受漏斗进出影响' : `当日第3步入围且未被第4步排雷；历史累计${s.auto?.days ?? 0}日${s.auto?.since ? `，首次${s.auto.since}` : ''}；次日未入围即退出`}>
                        {s.membership === 'fixed' ? '固定' : `漏斗动态${s.auto?.days ? `·累计${s.auto.days}日` : ''}`}
                      </Badge>
                      <CompositeScoreBadge rank={s.step3?.compositeRank} score={s.step3?.compositeScore} components={s.step3?.compositeComponents} rule={s.step3?.compositeRule} />
                    </div>
                    <div className="flex items-end justify-between mt-0.5">
                      <span className="text-[10px] text-slate-400">{s.code}{s.quoteDate ? ` · ${s.quoteDate}` : ''}</span>
                      <div className="text-right leading-tight">
                        <span className="text-sm font-bold text-slate-700 mr-1.5">{s.close?.toFixed(2) ?? '-'}</span>
                        <span className={`text-xs font-semibold ${s.pctChg == null ? 'text-slate-400' : pctClass(s.pctChg)}`}>{s.pctChg == null ? '—' : fmtPct(s.pctChg)}</span>
                      </div>
                    </div>
                    <div className="mt-1 flex items-center gap-1 flex-wrap">
                      {auctionBadge(s.auctionWatch)}
                      {marginBadge(s.code)}
                      {rsBadge(s.code)}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}
          {hasMarginAlert && (
            <p className="text-[10px] text-slate-400 mt-2">预警口径：红灯=3 日融资余额增量 ÷ 流通市值 ≥3%；黄灯=连续 5 日增持且 5 日增量占比 ≥0.5%（Tushare 融资融券口径，T+1 披露）</p>
          )}
        </div>
      )}

      {/* 我的ETF账户 */}
      {myETFs.length > 0 && (
        <div>
          <h3 className="text-base font-bold text-slate-800 mb-3 flex items-center gap-2">
            <PieChart className="w-4 h-4 text-teal-500" />
            我的ETF账户
          </h3>
          <div className="grid grid-cols-2 gap-2">
            {myETFs.map((e) => (
              <div key={e.ticker} className="bg-white border border-teal-100 rounded-lg px-3 py-2 shadow-sm">
                <p className="text-xs font-semibold text-slate-800 truncate" title={e.name}>{e.name}</p>
                <div className="flex items-end justify-between mt-0.5">
                  <span className="text-[10px] text-slate-400">{e.ticker}</span>
                  <div className="text-right leading-tight">
                    <span className="text-sm font-bold text-slate-700 mr-1.5">{e.close?.toFixed(3) ?? '-'}</span>
                    <span className={`text-xs font-semibold ${pctClass(e.changePct)}`}>{fmtPct(e.changePct)}</span>
                  </div>
                </div>
              </div>
            ))}
          </div>
          {/* 备选池（纯展示，不进信号/预警） */}
          {(data.myETFAlt || []).length > 0 && (
            <div className="mt-2.5 rounded-lg border border-dashed border-amber-300 bg-amber-50/50 px-3 py-2">
              <div className="flex items-center gap-1.5 mb-1">
                <Eye className="w-3 h-3 text-amber-500" />
                <span className="text-[11px] font-semibold text-amber-700">ETF 备选（{(data.myETFAlt || []).length}）</span>
                <span className="text-[9px] text-slate-400">仅观察，不进信号</span>
              </div>
              <div className="flex items-center gap-x-4 gap-y-1 flex-wrap">
                {(data.myETFAlt || []).map((e) => (
                  <span key={e.ticker} className="text-xs text-slate-600 whitespace-nowrap" title={e.name}>
                    <span className="text-slate-400">{e.ticker}</span> {e.name}
                    <span className={`ml-1 font-semibold ${pctClass(e.changePct)}`}>{fmtPct(e.changePct)}</span>
                  </span>
                ))}
              </div>
            </div>
          )}
        </div>
      )}

      {/* Fund Source Cards（五路资金态度条）已于 2026-09-27 按用户指令删除；底层数据块 nationalETFWatch/northbound/southbound 等继续取数，其他栏目仍在用 */}

      {/* 我的个股公告：与最终动态名单同序；名单变化时重置到首个固定股，避免失效选中页 */}
      {data.holdingsNews && data.holdingsNews.length > 0 && (
        <div className="mt-6" id="my-stocks-news">
          <h3 className="text-base font-bold text-slate-800 mb-3 flex items-center gap-2">
            <FileText className="w-4 h-4 text-indigo-500" />
            我的个股 · 公告与动态
          </h3>
          {data.fixedAnnouncementAlerts && (
            <div className="mb-3 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2" id="fixed-announcement-alerts">
              <div className="flex items-center gap-2 flex-wrap mb-1">
                <span className="text-xs font-bold text-slate-800">固定持股公告提醒</span>
                <span className="text-[10px] text-slate-500">标题初判，原文复核</span>
              </div>
              {data.fixedAnnouncementAlerts.items.length > 0 ? (
                <div className="space-y-1">
                  {data.fixedAnnouncementAlerts.items.map((item: any, i: number) => (
                    <div key={`${item.stockCode}-${item.date}-${i}`} className="flex items-start gap-1.5 text-xs leading-relaxed">
                      <Badge variant="outline" className={`text-[10px] h-4 px-1 mt-0.5 flex-shrink-0 ${item.sentiment === 'positive' ? 'border-rose-200 text-rose-700 bg-rose-50' : 'border-emerald-200 text-emerald-700 bg-emerald-50'}`} title={item.sentimentReason}>
                        {item.sentimentLabel}
                      </Badge>
                      <span className="text-slate-500 flex-shrink-0">{item.stockName} {item.date}</span>
                      {item.url ? (
                        <a href={item.url} target="_blank" rel="noreferrer" className="text-slate-700 underline decoration-slate-300 underline-offset-2 hover:text-indigo-600 focus-visible:outline focus-visible:outline-2 focus-visible:outline-indigo-500">{item.title}</a>
                      ) : <span className="text-slate-700">{item.title}</span>}
                    </div>
                  ))}
                </div>
              ) : data.fixedAnnouncementAlerts.pending.length > 0 ? (
                <p className="text-[11px] text-amber-700">部分固定持股公告待补抓，暂不能判断是否没有利多/利空提醒。</p>
              ) : (
                <p className="text-[11px] text-slate-500">暂无明确利多/利空公告提醒。</p>
              )}
            </div>
          )}
          <Tabs key={data.holdingsNews.map((h) => h.stockCode).join('|')}
                defaultValue={data.holdingsNews[0].stockCode} className="w-full">
            <div className="overflow-x-auto -mx-1 px-1">
              <TabsList className="inline-flex h-9 bg-slate-100 w-auto">
                {data.holdingsNews.map((h) => (
                  <TabsTrigger key={h.stockCode} value={h.stockCode} className="text-xs font-medium flex-shrink-0 px-3">
                    {h.group === 'hold' && <span className="w-1.5 h-1.5 rounded-full bg-rose-500 mr-1 inline-block" />}
                    {h.stockName}
                  </TabsTrigger>
                ))}
              </TabsList>
            </div>
            {data.holdingsNews.map((h) => (
              <TabsContent key={h.stockCode} value={h.stockCode} className="mt-2">
                <div className="flex items-center gap-2 mb-2 px-1 flex-wrap">
                  <span className="text-sm font-bold text-slate-800">{h.stockName}</span>
                  <span className="text-[10px] text-slate-400">{h.stockCode}</span>
                  {h.industry && (
                    <Badge variant="outline" className="text-[10px] h-4 px-1 border-indigo-200 text-indigo-600 bg-indigo-50">
                      {h.industry}
                    </Badge>
                  )}
                  {h.group && (
                    <Badge variant="outline" className={`text-[10px] h-4 px-1 ${
                      h.group === 'hold'
                        ? 'border-rose-200 text-rose-600 bg-rose-50'
                        : 'border-slate-200 text-slate-500 bg-slate-50'
                    }`}>
                      {h.group === 'hold' ? '持股' : '观察'}
                    </Badge>
                  )}
                  {h.membership && (
                    <Badge variant="outline" className="text-[10px] h-4 px-1 border-violet-200 text-violet-600 bg-violet-50">
                      {h.membership === 'fixed' ? '固定' : '漏斗动态'}
                    </Badge>
                  )}
                </div>
                <ScrollArea className="h-48 rounded-lg border border-slate-200 bg-white">
                  <div className="p-3 space-y-2">
                    {h.itemsStatus === 'pending' ? (
                      <p className="text-xs text-amber-600 text-center py-8">公告待补抓；当前空列表不代表近 3 个交易日无公告</p>
                    ) : h.items.length === 0 ? (
                      <p className="text-xs text-slate-400 text-center py-8">近 3 个交易日暂无公告</p>
                    ) : (
                      h.items.map((item, i) => (
                        <div key={i} className="flex gap-2 items-start p-2 rounded-md hover:bg-slate-50 transition-colors">
                          <div className="mt-0.5 flex-shrink-0">
                            {item.type === '公告' ? (
                              <FileText className="w-3.5 h-3.5 text-blue-500" />
                            ) : item.type === '财报' ? (
                              <BarChart3 className="w-3.5 h-3.5 text-emerald-500" />
                            ) : (
                              <Newspaper className="w-3.5 h-3.5 text-amber-500" />
                            )}
                          </div>
                          <div className="min-w-0 flex-1">
                            <div className="flex items-center gap-2 mb-0.5">
                              <Badge variant="outline" className={`text-[10px] h-4 px-1 ${
                                item.type === '公告' ? 'border-blue-200 text-blue-600 bg-blue-50' :
                                item.type === '财报' ? 'border-emerald-200 text-emerald-600 bg-emerald-50' :
                                'border-amber-200 text-amber-600 bg-amber-50'
                              }`}>
                                {item.type}
                              </Badge>
                              {h.membership === 'fixed' && item.sentimentLabel && (
                                <Badge variant="outline" className={`text-[10px] h-4 px-1 ${item.sentiment === 'positive' ? 'border-rose-200 text-rose-700 bg-rose-50' : item.sentiment === 'negative' ? 'border-emerald-200 text-emerald-700 bg-emerald-50' : 'border-slate-200 text-slate-500 bg-slate-50'}`} title={item.sentimentReason}>
                                  {item.sentimentLabel}
                                </Badge>
                              )}
                              <span className="text-[10px] text-slate-400">{item.date}</span>
                            </div>
                            {item.url ? (
                              <a href={item.url} target="_blank" rel="noreferrer" className="block text-xs font-semibold text-slate-700 truncate hover:text-indigo-600 focus-visible:outline focus-visible:outline-2 focus-visible:outline-indigo-500" title={item.title}>{item.title}</a>
                            ) : <p className="text-xs font-semibold text-slate-700 truncate">{item.title}</p>}
                            <p className="text-[11px] text-slate-500 leading-relaxed line-clamp-2">{item.content}</p>
                          </div>
                        </div>
                      ))
                    )}
                  </div>
                </ScrollArea>
              </TabsContent>
            ))}
          </Tabs>
        </div>
      )}

    </div>
  );
}
