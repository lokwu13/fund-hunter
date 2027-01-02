import { Badge } from '@/components/ui/badge';
import type { CompositeScoreComponent, EntryTracking } from '@/hooks/useFundData';

export function compositeScoreTitle(components?: CompositeScoreComponent[], rule?: string) {
  const lines = (components || []).map((component) => {
    if (!component.available) return `${component.label}：缺失，剔除原权重${component.weight}%后重归一`;
    return `${component.label}：${component.score}/100 × 有效权重${component.effectiveWeight}% = ${component.contribution ?? '—'}分（原权重${component.weight}%）`;
  });
  return [...lines, rule || '只改变综合展示顺序，不改变入选、共振资格、排雷及近期60日新低硬门。'].join('\n');
}

export function CompositeScoreBadge({ rank, score, components, rule }: {
  rank?: number | null;
  score?: number | null;
  components?: CompositeScoreComponent[];
  rule?: string;
}) {
  if (score == null) return null;
  return (
    <Badge
      variant="outline"
      data-composite-rank={rank ?? undefined}
      data-composite-score={score}
      title={compositeScoreTitle(components, rule)}
      className="h-4 border-indigo-200 bg-indigo-50 px-1 text-[9px] font-bold text-indigo-700"
    >
      {rank != null ? `#${rank}·` : ''}综合{score}
    </Badge>
  );
}

function shortDate(value?: string | null) {
  if (!value) return '日期待补';
  const parts = value.split('-');
  return parts.length === 3 ? `${Number(parts[1])}月${Number(parts[2])}日` : value;
}

export function EntryTrackingBadge({ tracking }: { tracking?: EntryTracking | null }) {
  if (!tracking?.entryDate) return null;
  const ready = tracking.status === 'ready' && tracking.returnPct != null;
  const firstDay = tracking.entryDate === tracking.currentDate;
  const positive = (tracking.returnPct ?? 0) > 0;
  const negative = (tracking.returnPct ?? 0) < 0;
  const returnLabel = ready
    ? `${positive ? '浮盈' : negative ? '浮亏' : '浮动'}${positive ? '+' : ''}${tracking.returnPct}%`
    : tracking.status === 'pending_entry_close' ? '入选价待补' : '最新价待补';
  const priceLabel = tracking.entryClose != null
    ? `${tracking.entryClose}→${tracking.currentClose ?? '—'}`
    : '入选价—';
  return (
    <Badge
      variant="outline"
      data-entry-date={tracking.entryDate}
      data-entry-return={tracking.returnPct ?? undefined}
      data-entry-first-day={firstDay ? 'true' : undefined}
      title={`本轮连续入选，退出后重进会重新开始；同日重复更新不重置。\n入选日 ${tracking.entryDate}；收益截至 ${tracking.currentDate ?? '—'}；已记录 ${tracking.tradingDays} 个入选交易日。\n${firstDay ? '今日为本轮入选首日，使用明亮高亮；次日起恢复普通配色。\n' : ''}${tracking.priceBasis}${tracking.historyLimited ? '\n早期名单为历史记录还原，覆盖范围有限。' : ''}`}
      className={`h-4 px-1 text-[9px] font-semibold ${firstDay ? 'border-amber-400 bg-amber-300 text-amber-950 shadow-sm' : !ready ? 'border-slate-200 bg-slate-50 text-slate-500' : positive ? 'border-red-200 bg-red-50 text-red-700' : negative ? 'border-emerald-200 bg-emerald-50 text-emerald-700' : 'border-slate-200 bg-slate-50 text-slate-600'}`}
    >
      {firstDay ? '首日·' : ''}{shortDate(tracking.entryDate)}入选·{priceLabel}·{returnLabel}
    </Badge>
  );
}
