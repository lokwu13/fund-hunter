import { Card, CardContent, CardHeader, CardTitle, CardDescription } from '@/components/ui/card';
import { Badge } from '@/components/ui/badge';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { useFundData } from '@/hooks/useFundData';
import { Bar, BarChart, Cell, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';

const distributionColors: Record<string, { text: string; bar: string }> = {
  ge_5: { text: 'text-red-600', bar: 'bg-red-500' },
  '3_5': { text: 'text-red-600', bar: 'bg-red-500' },
  '1_3': { text: 'text-red-600', bar: 'bg-red-500' },
  '0_1': { text: 'text-red-600', bar: 'bg-red-400' },
  flat: { text: 'text-slate-600', bar: 'bg-slate-400' },
  neg1_0: { text: 'text-emerald-600', bar: 'bg-emerald-400' },
  neg3_neg1: { text: 'text-emerald-600', bar: 'bg-emerald-500' },
  neg5_neg3: { text: 'text-emerald-600', bar: 'bg-emerald-500' },
  le_neg5: { text: 'text-emerald-600', bar: 'bg-emerald-500' },
};

export default function PublicFundPanel() {
  const { data } = useFundData();
  const breadth = data.fundProfitBreadth;
  const distribution = breadth?.distribution;

  return (
    <div className="space-y-6">
      {breadth && (
        <Card id="fund-profit-breadth" data-testid="fund-profit-breadth">
          <CardHeader className="pb-2">
            <div className="flex flex-wrap items-center gap-2">
              <CardTitle className="text-base font-bold">全市场公开净值基金盈利情况</CardTitle>
              <Badge variant="outline" className="text-xs">
                {breadth.status === 'stale' ? '沿用最近完整数据' : '日更'}
              </Badge>
            </div>
            <CardDescription className="text-xs leading-5">
              {breadth.source}覆盖 {breadth.total.toLocaleString('zh-CN')} 个代码/份额 ·
              最近披露 {breadth.asOf}
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4 items-center">
              <div className="h-48 min-w-0" role="img" aria-label="公开净值基金盈利、亏损、平盘和未披露家数柱状图">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={Object.entries(breadth.counts).map(([key, value]) => ({
                    key, count: value.count,
                    name: { profit: '盈利', loss: '亏损', flat: '平盘', missing: '未披露' }[key] || key,
                    color: { profit: '#dc2626', loss: '#059669', flat: '#64748b', missing: '#94a3b8' }[key],
                  }))} margin={{ top: 12, right: 8, bottom: 0, left: 8 }}>
                    <XAxis dataKey="name" tickLine={false} axisLine={false} tick={{ fontSize: 12 }} />
                    <YAxis hide domain={[0, 'auto']} />
                    <Tooltip formatter={(value) => [`${Number(value).toLocaleString('zh-CN')} 家`, '家数']} />
                    <Bar dataKey="count" radius={[4, 4, 0, 0]} isAnimationActive={false}>
                      {Object.entries(breadth.counts).map(([key]) => (
                        <Cell key={key} fill={{ profit: '#dc2626', loss: '#059669', flat: '#64748b', missing: '#94a3b8' }[key]} />
                      ))}
                    </Bar>
                  </BarChart>
                </ResponsiveContainer>
              </div>
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead className="text-xs">披露日表现</TableHead>
                    <TableHead className="text-xs text-right">家数</TableHead>
                    <TableHead className="text-xs text-right">占覆盖</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {([
                    ['profit', '盈利', 'text-red-600'],
                    ['loss', '亏损', 'text-emerald-600'],
                    ['flat', '平盘', 'text-slate-600'],
                    ['missing', '未披露', 'text-slate-400'],
                  ] as const).map(([key, label, color]) => (
                    <TableRow key={key} data-breadth-row={key}>
                      <TableCell className={`text-sm font-medium ${color}`}>{label}</TableCell>
                      <TableCell className="text-sm text-right font-semibold" data-breadth-count={key}>
                        {breadth.counts[key].count.toLocaleString('zh-CN')}
                      </TableCell>
                      <TableCell className="text-sm text-right">{breadth.counts[key].pct.toFixed(2)}%</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
            {distribution && (
              <section className="border-t border-slate-100 pt-4" aria-label="日涨跌幅九档分布">
                <div className="mb-2 flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
                  <h3 className="text-sm font-semibold text-slate-800">日涨跌幅分布</h3>
                  <p className="text-xs text-slate-500">
                    统计日期 {distribution.tradeDate} · 有效样本 {distribution.validTotal.toLocaleString('zh-CN')} 家
                  </p>
                </div>
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead className="text-xs">日涨跌幅</TableHead>
                      <TableHead className="text-xs text-right">家数</TableHead>
                      <TableHead className="w-2/5 text-xs text-right">占有效样本</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {distribution.bins.map((bin) => {
                      const colors = distributionColors[bin.key];
                      return (
                        <TableRow key={bin.key} data-distribution-row={bin.key}>
                          <TableCell className={`py-2 text-xs font-medium sm:text-sm ${colors.text}`}>{bin.label}</TableCell>
                          <TableCell className="py-2 text-right text-xs font-semibold sm:text-sm" data-distribution-count={bin.key}>
                            {bin.count.toLocaleString('zh-CN')}
                          </TableCell>
                          <TableCell className="py-2">
                            <div className="flex items-center justify-end gap-2">
                              <div className="h-1.5 min-w-0 flex-1 overflow-hidden rounded-full bg-slate-100" aria-hidden="true">
                                <div className={`h-full rounded-full ${colors.bar}`} style={{ width: `${bin.pct}%` }} />
                              </div>
                              <span className="w-14 text-right text-xs tabular-nums text-slate-600" data-distribution-pct={bin.key}>
                                {bin.pct.toFixed(2)}%
                              </span>
                            </div>
                          </TableCell>
                        </TableRow>
                      );
                    })}
                    <TableRow className="bg-slate-50/60" data-distribution-row="total">
                      <TableCell className="py-2 text-xs font-semibold">九档合计</TableCell>
                      <TableCell className="py-2 text-right text-xs font-semibold" data-distribution-total>
                        {distribution.totalCount.toLocaleString('zh-CN')}
                      </TableCell>
                      <TableCell className="py-2 text-right text-xs font-semibold tabular-nums">
                        {distribution.totalPct.toFixed(2)}%
                      </TableCell>
                    </TableRow>
                  </TableBody>
                </Table>
                <p className="mt-2 text-xs leading-5 text-slate-500">按每只基金各自最近披露日增长率归档；占比以有效日增长率为分母，分项四舍五入可能产生尾差。</p>
              </section>
            )}
            <div className="text-xs text-slate-500 leading-5 space-y-1">
              <p>有效日增长率 {breadth.validCount.toLocaleString('zh-CN')} 家（{breadth.validPct.toFixed(2)}%） · 主披露日 {breadth.primaryDate}：{breadth.primaryDateValidCount.toLocaleString('zh-CN')} 家，占有效样本 {breadth.primaryDateValidPct.toFixed(2)}%</p>
              <p>披露日范围 {breadth.earliestDisclosureDate} 至 {breadth.asOf}，共 {breadth.disclosureDateCount} 个日期</p>
              <p>家数按公开基金代码/份额计，A/C 分开；盈利仅指该披露日增长率 &gt; 0，不代表持有至今收益；缺失不补 0。非完整法定基金名录，各基金披露日可能不同。</p>
              {breadth.status === 'stale' && <p className="text-amber-600">本次数据源异常，展示最近一次通过完整性校验的数据。</p>}
            </div>
          </CardContent>
        </Card>
      )}
    </div>
  );
}
