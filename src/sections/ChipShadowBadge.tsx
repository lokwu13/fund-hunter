import { Badge } from '@/components/ui/badge';
import type { ChipShadowEvidence } from '@/hooks/useFundData';

const signed = (value?: number | null) => value == null ? '—' : `${value > 0 ? '+' : ''}${value}`;
const pct = (value?: number | null) => value == null ? '—' : `${signed(value)}%`;

export function chipShadowText(chip: ChipShadowEvidence, showRank = true) {
  return [
    `筹码结论：${chip.summaryScore == null ? '样本不足·不评分' : `${chip.summaryScore}/100·${chip.summaryLabel}`}·置信度${chip.confidence}`,
    `原始分 ${signed(chip.score)}（旧影子排序审计）；0～100 结论分纳入综合排序，以 50 为中性，越高代表持续集中证据越强`,
    chip.dispersionCapped ? '两年账户趋势扩散：其他正项已封顶0，不允许拉成正分' : '',
    `两年趋势 ${chip.trendScore}/8；当前水平 ${chip.levelScore}/4；持续确认 ${chip.persistenceScore}/3；大宗 ${signed(chip.blockScore)}；股本 ${signed(chip.capitalScore)}`,
    `股东户数累计 ${pct(chip.holderChangePct)}；户均自由流通股 ${pct(chip.avgFreeShareChangePct)}；当前自身历史分位 ${chip.currentOwnPercentile ?? '—'}%`,
    `十大流通股东比例 ${chip.top10FloatRatioPct ?? '—'}%；较上期 ${pct(chip.top10FloatChangePct)}`,
    showRank
      ? `原排名 ${chip.baselineRank}；影子排名 ${chip.shadowRank}；经典形态分保持 ${chip.classicScoreUnchanged ?? '—'}，不影响入围/共振/排雷`
      : '仅展示筹码结论，不改变底部观察纳入条件、经典形态分与原有顺序',
    `股东户数截至 ${chip.holderEndDate ?? '—'}（公告 ${chip.holderAnnDate ?? '—'}）；股本截至 ${chip.capitalAsOf ?? '—'}；大宗截至 ${chip.blockAsOf ?? '—'}`,
    chip.levelNote,
    chip.block?.note,
    chip.capital?.note,
    chip.qualityWarnings?.length ? `数据警告：${chip.qualityWarnings.join('；')}` : '',
    `来源：${chip.source}`,
  ].filter(Boolean).join('\n');
}

export default function ChipShadowBadge({ chip, showRank = true }: { chip?: ChipShadowEvidence | null; showRank?: boolean }) {
  if (!chip) return null;
  const positive = (chip.summaryScore ?? 50) > 50;
  const negative = (chip.summaryScore ?? 50) < 50;
  const delta = chip.rankDelta || 0;
  return (
    <Badge
      variant="outline"
      title={chipShadowText(chip, showRank)}
      className={`text-[9px] h-4 px-1 ${positive ? 'border-teal-200 text-teal-700 bg-teal-50' : negative ? 'border-rose-200 text-rose-700 bg-rose-50' : 'border-slate-200 text-slate-500 bg-slate-50'}`}
    >
      {chip.summaryScore == null ? '筹码—' : `筹码${chip.summaryScore}`}·{chip.summaryLabel}·{chip.confidence}
      {showRank && delta !== 0 && <span className="ml-0.5">{delta > 0 ? `↑${delta}` : `↓${Math.abs(delta)}`}</span>}
      {showRank && <span className="ml-0.5 opacity-70">影子</span>}
    </Badge>
  );
}

function HolderSparkline({ chip }: { chip: ChipShadowEvidence }) {
  const rows = (chip.holders || []).filter((row) => row.holderNum > 0);
  if (rows.length < 2) return null;
  const values = rows.map((row) => row.holderNum);
  const min = Math.min(...values);
  const max = Math.max(...values);
  const span = max - min || 1;
  const points = rows.map((row, index) => {
    const x = 3 + (index * 174) / (rows.length - 1);
    const y = 4 + ((row.holderNum - min) * 28) / span;
    return `${x.toFixed(1)},${y.toFixed(1)}`;
  }).join(' ');
  return (
    <div className="mt-1.5">
      <svg viewBox="0 0 180 36" className="h-9 w-[180px]" role="img" aria-label="股东户数历史走势，向下表示账户集中">
        <polyline points={points} fill="none" stroke="#0f766e" strokeWidth="1.7" />
        <circle cx={points.split(' ').at(-1)?.split(',')[0]} cy={points.split(' ').at(-1)?.split(',')[1]} r="2.3" fill="#0f766e" />
      </svg>
      <p className="text-[9px] text-slate-400">股东户数走势（向下=账户集中）·{rows[0].endDate}～{rows.at(-1)?.endDate}</p>
    </div>
  );
}

export function ChipShadowDetail({ chip, showRank = true }: { chip?: ChipShadowEvidence | null; showRank?: boolean }) {
  if (!chip) return null;
  const rankText = chip.status === 'insufficient'
    ? (showRank ? '样本不足·综合排序剔除筹码权重' : '样本不足·不评分/不排序')
    : (showRank ? `旧排序第${chip.baselineRank}→影子第${chip.shadowRank}（审计）·结论分已纳入综合排序` : '仅展示结论·不改底部纳入与顺序');
  return (
    <details className="mt-1 rounded border border-teal-100 bg-teal-50/40 px-2 py-1" onClick={(event) => event.stopPropagation()}>
      <summary className="cursor-pointer text-[10px] font-medium text-teal-800">
        筹码结论 {chip.summaryScore == null ? '—' : `${chip.summaryScore}/100·${chip.summaryLabel}`} · {chip.holderPoints}期/{Math.round(chip.coverageDays / 30.44)}个月 · {rankText}
      </summary>
      <div className="mt-1 grid gap-1 text-[10px] leading-relaxed text-slate-600 md:grid-cols-2">
        <p className="md:col-span-2 font-semibold text-teal-800">{chip.summaryConclusion}</p>
        <p>原始评分：趋势 {chip.trendScore}/8 + 当前 {chip.levelScore}/4 + 持续 {chip.persistenceScore}/3 + 大宗 {signed(chip.blockScore)} + 股本 {signed(chip.capitalScore)} = <b>{chip.score == null ? '中性' : signed(chip.score)}</b></p>
        <p>户数累计 {pct(chip.holderChangePct)}；最近一期 {pct(chip.latestHolderChangePct)}；年化趋势 {pct(chip.annualHolderTrendPct)}</p>
        <p>户均自由流通股 {pct(chip.avgFreeShareChangePct)}；自身历史分位 {chip.currentOwnPercentile ?? '—'}%；行业分位未采用</p>
        <p>十大流通 {chip.top10FloatRatioPct ?? '—'}%（较上期 {pct(chip.top10FloatChangePct)}，报告期 {chip.top10EndDate ?? '—'}）</p>
        <p className="md:col-span-2">{chip.block?.note || '大宗数据缺失，保持中性'}；大宗修正 {signed(chip.blockScore)}</p>
        <p className="md:col-span-2">{chip.capital?.note || '股本数据缺失，保持中性'}；股本修正 {signed(chip.capitalScore)}</p>
        {(chip.capital?.events || []).slice(-4).map((event) => (
          <p key={`${event.date}-${event.kind}`} className="md:col-span-2 text-slate-500">股本事件 {event.date}：{event.kind}；总股本 {pct(event.totalShareChangePct)}，流通口径 {pct(event.freeShareChangePct)}</p>
        ))}
        <p className="md:col-span-2 text-slate-400">户数截至 {chip.holderEndDate ?? '—'} / 公告 {chip.holderAnnDate ?? '—'}；股本截至 {chip.capitalAsOf ?? '—'}；大宗截至 {chip.blockAsOf ?? '—'}。日更只是拉取最新披露，不代表户数每日变化。</p>
        {chip.qualityWarnings?.length ? <p className="md:col-span-2 text-amber-700">数据警告：{chip.qualityWarnings.join('；')}</p> : null}
      </div>
      <HolderSparkline chip={chip} />
    </details>
  );
}
