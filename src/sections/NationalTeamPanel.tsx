import { Fragment } from 'react';
import { Card, CardContent, CardHeader, CardTitle, CardDescription } from '@/components/ui/card';
import { Badge } from '@/components/ui/badge';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { Activity, Quote, Radar, ArrowLeftRight, Gauge, Shapes, LayoutGrid, Sigma } from 'lucide-react';
import { useFundData } from '@/hooks/useFundData';

export default function NationalTeamPanel() {
  const { data } = useFundData();

  const trendItems = data.broadTrend?.items ?? [];
  const vcpItems = data.broadVcp?.items ?? [];
  const volItems = data.indexVol?.items ?? [];
  const oscItems = data.broadOsc?.items ?? [];
  const commentLines = data.nationalTeamComment?.split('\n') ?? [];
  const cffexDate = data.cffexPositions?.requestedDate;
  const cffexDateLabel = cffexDate && /^\d{8}$/.test(cffexDate)
    ? `${cffexDate.slice(0, 4)}-${cffexDate.slice(4, 6)}-${cffexDate.slice(6)}` : '暂无';
  const cffexNetLabel = (value: number | null) => {
    if (value == null) return '暂无';
    if (value > 0) return `净空 ${value.toLocaleString('zh-CN')}`;
    if (value < 0) return `净多 ${Math.abs(value).toLocaleString('zh-CN')}`;
    return '中性 0';
  };

  const oscBadge = (state?: string) => {
    const cls = state === '强硬减仓' ? 'bg-red-600 text-white animate-pulse'
      : state === '顶部风险' ? 'bg-orange-500 text-white'
      : state === '完整抄底窗口' ? 'bg-emerald-600 text-white'
      : state === '超跌反弹观察' ? 'bg-amber-500 text-white'
      : state === '超卖观察' ? 'bg-sky-100 text-sky-700'
      : state === '超卖观察(仅观察)' ? 'bg-amber-100 text-amber-700'
      : 'bg-slate-100 text-slate-600';
    return <Badge className={`${cls} text-[10px] border-0`}>{state ?? '无数据'}</Badge>;
  };

  const tierBadge = (tier?: string) => {
    if (tier === '低位') return <Badge className="bg-emerald-100 text-emerald-700 text-[10px]">低位</Badge>;
    if (tier === '高位') return <Badge className="bg-red-100 text-red-700 text-[10px]">高位</Badge>;
    return <Badge className="bg-slate-100 text-slate-600 text-[10px]">半路</Badge>;
  };

  const statusText = (status?: string) => {
    if (status === '✅趋势候选') return <span className="text-emerald-600 font-semibold">{status}</span>;
    if (status === '低位观察（份额流出）') return <span className="text-amber-600">{status}</span>;
    if (status === '高位·仅展示') return <span className="text-slate-400">{status}</span>;
    return <span className="text-slate-500">{status ?? '--'}</span>;
  };

  const vcpBadge = (state?: string) => {
    if (state === '突破确认') return <Badge className="bg-emerald-600 text-white text-[10px]">突破确认</Badge>;
    if (state === '突破待确认（未放量）') return <Badge className="bg-emerald-100 text-emerald-700 text-[10px]">突破待确认</Badge>;
    if (state === '临近枢轴') return <Badge className="bg-amber-500 text-white text-[10px]">临近枢轴</Badge>;
    if (state === '构筑基底') return <Badge className="bg-blue-100 text-blue-700 text-[10px]">构筑基底</Badge>;
    if (state === '低波蓄势') return <Badge className="bg-teal-100 text-teal-700 text-[10px]">低波蓄势</Badge>;
    if (state === '高位发散') return <span className="text-slate-400 text-[10px]">高位发散</span>;
    return <span className="text-slate-300">无形态</span>;
  };

  return (
    <div className="space-y-6">
      <p className="text-[10px] text-slate-400 -mb-3">📌 本栏服务总览漏斗「第1步 · 宽基定风格」：指数趋势/形态/波动率决定做哪类宽基</p>
      {/* ====== 宽基市场短评 ====== */}
      {data.nationalTeamComment && (
        <Card id="nt-comment" className="min-w-0 bg-gradient-to-r from-red-50 to-orange-50 border-red-200">
          <CardContent className="p-3 sm:p-4">
            <div className="flex items-start gap-2 sm:gap-3">
              <Quote className="w-5 h-5 text-red-500 mt-0.5 flex-shrink-0" />
              <div className="min-w-0 flex-1">
                <h3 className="font-bold text-red-800 mb-1">宽基市场短评</h3>
                <p data-testid="nt-comment-conclusion" className="text-sm sm:text-base font-semibold text-slate-900 leading-relaxed break-words">
                  {commentLines[0]}
                </p>
                {commentLines.length > 1 && (
                  <p data-testid="nt-comment-reason" className="text-xs sm:text-sm text-slate-700 leading-relaxed break-words mt-1">
                    {commentLines.slice(1).join(' ')}
                  </p>
                )}
                <p className="text-[10px] text-slate-500 mt-1.5">规则自动生成 · 第0步窗口优先 · 基于BOLL/RSI/周线/形态/ETF资金/波动 · 非个股买卖建议</p>
              </div>
            </div>
          </CardContent>
        </Card>
      )}

      {/* ====== 期现全景：保留紧凑四行；前20席位提醒与10%水温并存 ====== */}
      {(data.cffexPositions || data.futuresSpot) && (
        <Card id="cffex-positions" className="min-w-0 border-slate-200">
          <CardHeader className="p-3 sm:p-4 pb-2">
            <CardTitle className="text-base font-bold flex items-center gap-2">
              <Sigma className="w-4 h-4 text-slate-600" />
              期现全景（目标日 {data.futuresSpot?.requestedDate && /^\d{8}$/.test(data.futuresSpot.requestedDate)
                ? `${data.futuresSpot.requestedDate.slice(0, 4)}-${data.futuresSpot.requestedDate.slice(4, 6)}-${data.futuresSpot.requestedDate.slice(6)}`
                : cffexDateLabel}）
            </CardTitle>
            <CardDescription className="text-[11px] leading-relaxed">
              中金所主力日行情/前20席位 + 宽基ETF；前20席位不代表全市场或外资。基差=期货−现货，日变使用同一合约；缺项显示暂无且按中性计分。
            </CardDescription>
          </CardHeader>
          <CardContent className="p-3 sm:p-4 pt-0">
            <div className="overflow-x-auto max-w-full">
              <Table className="min-w-[720px]" aria-label="期现全景与股指期货前20席位">
                <TableHeader>
                  <TableRow className="bg-slate-50">
                    <TableHead className="text-xs px-2 py-2">指数</TableHead>
                    <TableHead className="text-xs px-2 py-2">品种/主力</TableHead>
                    <TableHead className="text-xs px-2 py-2 text-right">基差bp/日变</TableHead>
                    <TableHead className="text-xs px-2 py-2 text-right">OI日增减</TableHead>
                    <TableHead className="text-xs px-2 py-2 text-right">净持仓</TableHead>
                    <TableHead className="text-xs px-2 py-2 text-right">空单日增减</TableHead>
                    <TableHead className="text-xs px-2 py-2 text-center">席位信号</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {(['IF', 'IH', 'IC', 'IM'] as const).map((product) => {
                    const item = data.cffexPositions?.items.find((row) => row.product === product);
                    const spot = data.futuresSpot?.items.find((row) => row.product === product);
                    const valid = item?.status === 'ok' && item.tradeDate === data.cffexPositions?.requestedDate
                      && (['longPosition', 'longChange', 'shortPosition', 'shortChange', 'netPosition'] as const)
                        .every((key) => typeof item[key] === 'number' && Number.isFinite(item[key]))
                      && item.netPosition === item.shortPosition! - item.longPosition!;
                    const futuresValid = spot?.status === 'ok' && spot.tradeDate === data.futuresSpot?.requestedDate;
                    const basisValid = futuresValid && spot.spotTradeDate === data.futuresSpot?.requestedDate && Number.isFinite(spot.basisBp);
                    const indexName = item?.indexName ?? spot?.indexName ?? ({ IF: '沪深300', IH: '上证50', IC: '中证500', IM: '中证1000' })[product];
                    return (
                      <TableRow key={product} data-testid={`cffex-row-${product}`} className="hover:bg-slate-50">
                        <TableCell className="text-xs font-medium px-2 py-2">{indexName}</TableCell>
                        <TableCell className="text-xs px-2 py-2" title={basisValid ? `${spot.sourceUrl} · ${spot.xmlSourceUrl}` : '目标日行情未发布或异常'}>
                          {product}<span className="block text-[10px] text-slate-400">{futuresValid ? spot.mainContract : '暂无'}</span>
                        </TableCell>
                        <TableCell data-testid={`basis-${product}`} className={`text-xs text-right px-2 py-2 ${basisValid && (spot.basisBp ?? 0) < 0 ? 'text-green-700' : 'text-slate-700'}`}>
                          {basisValid ? (
                            <><span>{spot.basisBp! > 0 ? '+' : ''}{spot.basisBp!.toFixed(2)}</span>
                              <span className="block text-[10px] text-slate-400">日变 {spot.basisChangeBp != null ? `${spot.basisChangeBp > 0 ? '+' : ''}${spot.basisChangeBp.toFixed(2)}` : '暂无'}</span></>
                          ) : '暂无'}
                        </TableCell>
                        <TableCell data-testid={`oi-${product}`} className="text-xs text-right px-2 py-2" title={spot?.structureSignal}>
                          {basisValid && spot.oiChange != null ? (
                            <><span>{spot.oiChange > 0 ? '+' : ''}{spot.oiChange.toLocaleString('zh-CN')}</span>
                              <span className="block text-[10px] text-slate-400">{spot.structureSignal}</span></>
                          ) : '暂无'}
                        </TableCell>
                        <TableCell className={`text-xs text-right px-2 py-2 ${valid && (item.netPosition ?? 0) > 0 ? 'text-green-700 font-semibold' : 'text-slate-700'}`}>
                          {valid ? cffexNetLabel(item.netPosition) : '暂无'}
                        </TableCell>
                        <TableCell className="text-xs text-right px-2 py-2">
                          {valid && item.shortChange != null ? `${item.shortChange > 0 ? '+' : ''}${item.shortChange.toLocaleString('zh-CN')}` : '暂无'}
                        </TableCell>
                        <TableCell className="text-xs text-center px-2 py-2">
                          {valid ? (
                            <Badge className={`text-[10px] border-0 ${item.alert ? 'bg-red-100 text-red-700' : 'bg-slate-100 text-slate-600'}`}>
                              {item.alert ? '偏空提醒' : '无触发'}
                            </Badge>
                          ) : <span className="text-slate-400">暂无</span>}
                        </TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
            </div>
            {data.futuresSpot && (
              <div data-testid="futures-spot-water" className="mt-2 flex flex-wrap items-center gap-x-2 gap-y-1 text-[11px] text-slate-600">
                <span>期现水温：</span>
                <Badge className={`text-[10px] border-0 ${data.futuresSpot.futuresTemperature === '偏多' ? 'bg-red-100 text-red-700'
                  : data.futuresSpot.futuresTemperature === '偏空' ? 'bg-emerald-100 text-emerald-700' : 'bg-slate-100 text-slate-600'}`}>
                  {data.futuresSpot.futuresTemperature}
                </Badge>
                <span>权重10% · 总水温调整 {data.futuresSpot.waterAdjustment >= 0 ? '+' : ''}{data.futuresSpot.waterAdjustment.toFixed(2)}</span>
                <span className="text-slate-400">原冷暖门控与开/关窗不变</span>
              </div>
            )}
          </CardContent>
        </Card>
      )}

      {/* ====== BOLL99·RSI 六宽基状态机 ====== */}
      {oscItems.length > 0 && (
        <Card id="broad-osc" className={data.broadOsc?.topAlert ? 'border-red-400 shadow-red-100 shadow-md' : 'border-indigo-200'}>
          <CardHeader className="pb-2">
            <CardTitle className="text-base font-bold flex items-center gap-2">
              <Gauge className="w-5 h-5 text-indigo-600" />
              BOLL99·RSI 超买超卖系统（截至 {data.broadOsc?.trade_date}）
            </CardTitle>
            <CardDescription>{data.broadOsc?.note}</CardDescription>
          </CardHeader>
          <CardContent>
            <div className="grid grid-cols-1 xl:grid-cols-2 gap-3">
              {oscItems.map((o) => (
                <div key={o.indexCode} className={`rounded-lg border p-3 ${
                  o.state === '强硬减仓' ? 'border-red-300 bg-red-50' :
                  o.state === '顶部风险' ? 'border-orange-200 bg-orange-50' :
                  o.state === '完整抄底窗口' ? 'border-emerald-300 bg-emerald-50' :
                  o.state === '超跌反弹观察' ? 'border-amber-300 bg-amber-50' : 'border-slate-200 bg-slate-50/60'
                }`}>
                  <div className="flex items-center gap-2 flex-wrap">
                    <span className="text-sm font-bold text-slate-800">{o.indexName}</span>
                    <span className="text-[10px] text-slate-400">{o.indexCode}</span>
                    {oscBadge(o.state)}
                    <span className="text-[10px] text-slate-400">始于 {o.since ?? '--'}</span>
                  </div>
                  <div className="grid grid-cols-3 gap-2 my-2 text-center">
                    <div className="rounded bg-white/80 px-2 py-1.5">
                      <p className="text-[9px] text-slate-400">RSI14</p>
                      <p className={`text-sm font-bold ${(o.rsi ?? 50) >= 80 || (o.rsi ?? 50) < 20 ? 'text-orange-600' : 'text-slate-700'}`}>{o.rsi ?? '--'}</p>
                    </div>
                    <div className="rounded bg-white/80 px-2 py-1.5">
                      <p className="text-[9px] text-slate-400">距下轨</p>
                      <p className={`text-sm font-bold ${(o.distLower ?? 0) < 0 ? 'text-sky-600' : 'text-slate-700'}`}>{o.distLower != null ? `${o.distLower > 0 ? '+' : ''}${o.distLower.toFixed(1)}%` : '--'}</p>
                    </div>
                    <div className="rounded bg-white/80 px-2 py-1.5">
                      <p className="text-[9px] text-slate-400">距上轨</p>
                      <p className={`text-sm font-bold ${(o.distUpper ?? 0) > 0 ? 'text-orange-600' : 'text-slate-700'}`}>{o.distUpper != null ? `${o.distUpper > 0 ? '+' : ''}${o.distUpper.toFixed(1)}%` : '--'}</p>
                    </div>
                  </div>
                  <div className="flex items-center gap-1 flex-wrap min-h-[20px]">
                    <Badge variant="outline" className={`text-[9px] ${o.weeklyGate ? 'border-emerald-300 text-emerald-700' : 'border-amber-300 text-amber-700'}`}>
                      周线BOLL{o.weeklyGate ? '通过' : '未通过'}
                    </Badge>
                    <Badge variant="outline" className={`text-[9px] ${o.weeklyMaBull ? 'border-emerald-300 text-emerald-700' : 'border-amber-300 text-amber-700'}`}>
                      周MA{o.weeklyMaBull ? '多头' : '未多头'}
                    </Badge>
                    {o.lowVol && <Badge className="bg-sky-100 text-sky-700 text-[9px] border-0">20日地量</Badge>}
                    {o.divBull && <Badge className="bg-emerald-100 text-emerald-700 text-[9px] border-0">底背离</Badge>}
                    {o.divBear && <Badge className="bg-orange-100 text-orange-700 text-[9px] border-0">顶背离</Badge>}
                    {(o.flatRsi ?? 0) >= 3 && <Badge className="bg-indigo-100 text-indigo-700 text-[9px] border-0">RSI低位钝化{o.flatRsi}日</Badge>}
                    {o.volShrink && <Badge className="bg-teal-100 text-teal-700 text-[9px] border-0">破位放量后缩量</Badge>}
                  </div>
                  <p className="text-[10px] text-slate-500 mt-1.5">{o.weeklyNote}</p>
                  <p className={`text-[10px] mt-0.5 ${o.weeklyMaBull ? 'text-emerald-600' : 'text-amber-600'}`}>{o.weeklyMaNote}</p>
                  <p className="text-[11px] text-slate-700 mt-1 leading-relaxed">{o.comment}</p>
                </div>
              ))}
            </div>
          </CardContent>
        </Card>
      )}

      {/* ====== 宽基指数全景（趋势 + 波动 + 形态 三合一） ====== */}
      {trendItems.length > 0 && (
        <Card id="broad-overview">
          <CardHeader className="pb-2">
            <CardTitle className="text-base font-bold flex items-center gap-2">
              <LayoutGrid className="w-5 h-5 text-red-600" />
              宽基指数全景（截至 {data.broadTrend?.trade_date}）
            </CardTitle>
            <CardDescription>{data.broadTrend?.note}</CardDescription>
          </CardHeader>
          <CardContent>
            <div className="overflow-x-auto">
              <Table className="min-w-[900px]">
                <TableHeader>
                  <TableRow className="bg-red-50">
                    <TableHead className="text-xs">指数</TableHead>
                    <TableHead className="text-xs text-right">现价</TableHead>
                    <TableHead className="text-xs text-right">近20日</TableHead>
                    <TableHead className="text-xs text-right">距60日高点</TableHead>
                    <TableHead className="text-xs text-center">位置层</TableHead>
                    <TableHead className="text-xs text-right">HV年分位</TableHead>
                    <TableHead className="text-xs text-right">PE TTM</TableHead>
                    <TableHead className="text-xs text-center">VCP形态</TableHead>
                    <TableHead className="text-xs">代表ETF</TableHead>
                    <TableHead className="text-xs text-center">状态</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {trendItems.map((t) => {
                    const vol = volItems.find((v) => v.code === t.indexCode);
                    const vcp = vcpItems.find((v) => v.indexCode === t.indexCode);
                    const osc = oscItems.find((o) => o.indexCode === t.indexCode);
                    return (
                      <TableRow key={t.indexCode} className="hover:bg-slate-50">
                        <TableCell className="text-xs font-semibold whitespace-nowrap">
                          {t.indexName}
                          {osc && <div className="mt-1">{oscBadge(osc.state)}</div>}
                        </TableCell>
                        <TableCell className="text-xs text-right font-semibold">{t.close?.toFixed(2) ?? '--'}</TableCell>
                        <TableCell className={`text-xs text-right ${(t.ret20 ?? 0) >= 0 ? 'text-red-600' : 'text-green-600'}`}>
                          {t.ret20 != null ? `${t.ret20 >= 0 ? '+' : ''}${t.ret20.toFixed(1)}%` : '--'}
                        </TableCell>
                        <TableCell className={`text-xs text-right ${(t.distHigh60 ?? 0) > -3 ? 'text-red-600' : 'text-slate-600'}`}>
                          {t.distHigh60 != null ? `${t.distHigh60.toFixed(1)}%` : '--'}
                        </TableCell>
                        <TableCell className="text-xs text-center">{tierBadge(t.tier)}</TableCell>
                        <TableCell className="text-xs text-right">
                          {t.hvPct1y != null ? `${t.hvPct1y.toFixed(0)}%` : '--'}
                        </TableCell>
                        <TableCell className="text-xs text-right text-slate-500">
                          {vol?.peTtm ?? '--'}
                          {vol?.pePct2y != null && <span className="text-slate-400"> / {vol.pePct2y.toFixed(0)}%</span>}
                        </TableCell>
                        <TableCell className="text-xs text-center whitespace-nowrap">
                          {vcpBadge(vcp?.state)}
                          {vcp?.pattern && vcp.distPct != null && (
                            <div className="text-[10px] text-slate-400 mt-0.5">
                              {vcp.pattern} · 距枢轴{vcp.distPct}%
                            </div>
                          )}
                        </TableCell>
                        <TableCell className="text-xs whitespace-nowrap">
                          {t.etfName}
                          <span className="text-slate-400 ml-1">{t.etfCode.split('.')[0]}</span>
                          <div className="text-[10px] text-slate-400">{t.shareNote}</div>
                        </TableCell>
                        <TableCell className="text-xs text-center whitespace-nowrap">{statusText(t.status)}</TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
            </div>
          </CardContent>
        </Card>
      )}

      {/* ====== 宽基形态监测（形态五档 + ETF 买点落地，50/300/500 置顶） ====== */}
      {vcpItems.length > 0 && (
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-base font-bold flex items-center gap-2">
              <Shapes className="w-5 h-5 text-red-600" />
              宽基形态监测 · ETF 买点（截至 {data.broadVcp?.trade_date}）
            </CardTitle>
            <CardDescription>{data.broadVcp?.note}</CardDescription>
          </CardHeader>
          <CardContent>
            <div className="overflow-x-auto">
              <Table className="min-w-[900px]">
                <TableHeader>
                  <TableRow className="bg-red-50">
                    <TableHead className="text-xs">指数</TableHead>
                    <TableHead className="text-xs text-center">形态阶段</TableHead>
                    <TableHead className="text-xs">跟踪ETF</TableHead>
                    <TableHead className="text-xs text-right">ETF现价</TableHead>
                    <TableHead className="text-xs text-right">枢轴价</TableHead>
                    <TableHead className="text-xs text-right">距枢轴</TableHead>
                    <TableHead className="text-xs">突破确认条件</TableHead>
                    <TableHead className="text-xs text-right">失效位</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {vcpItems.map((v) => (
                    <TableRow key={v.indexCode} className={v.state === '临近枢轴' || v.state === '突破确认' ? 'bg-amber-50/50' : v.top3 ? '' : 'opacity-75 hover:bg-slate-50'}>
                      <TableCell className="text-xs font-semibold whitespace-nowrap">
                        {v.indexName}
                        {v.top3 && <span className="text-[9px] text-red-400 ml-1">置顶</span>}
                      </TableCell>
                      <TableCell className="text-xs text-center">
                        {vcpBadge(v.state)}
                        {v.pattern && <p className="text-[9px] text-slate-400 mt-0.5">{v.pattern}{v.days ? `·${v.days}天` : ''}</p>}
                      </TableCell>
                      <TableCell className="text-xs whitespace-nowrap">
                        {v.etfName}
                        <span className="text-slate-400 ml-1">{v.etfCode.split('.')[0]}</span>
                      </TableCell>
                      <TableCell className="text-xs text-right">{v.etfClose != null ? v.etfClose.toFixed(3) : '--'}</TableCell>
                      <TableCell className="text-xs text-right font-semibold">{v.pivot != null ? v.pivot.toFixed(3) : '--'}</TableCell>
                      <TableCell className={`text-xs text-right font-bold ${(v.distPct ?? 99) <= 0 ? 'text-emerald-600' : (v.distPct ?? 99) <= 3 ? 'text-red-500' : (v.distPct ?? 99) <= 8 ? 'text-amber-600' : 'text-slate-500'}`}>
                        {v.distPct != null ? `${v.distPct}%` : '--'}
                      </TableCell>
                      <TableCell className="text-[10px] text-slate-500 whitespace-normal max-w-[220px]">
                        {v.breakoutConfirm ?? <span className="text-slate-300">—（未成型）</span>}
                      </TableCell>
                      <TableCell className="text-xs text-right text-slate-500">
                        {v.invalidation != null ? v.invalidation.toFixed(3) : '--'}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
            <p className="text-[10px] text-slate-400 mt-1.5">枢轴/突破确认/失效位为形态参数（对跟踪 ETF 日线直接计算，可直接下单口径），非操作建议。</p>
          </CardContent>
        </Card>
      )}

      {/* ====== 宽基份额资金流（ETF 份额雷达） ====== */}
      {data.etfShareRadar && data.etfShareRadar.items.length > 0 && (
        <Card>
          <CardHeader className="pb-2">
            <div className="flex items-center justify-between">
              <CardTitle className="text-base font-bold flex items-center gap-2">
                <Radar className="w-5 h-5 text-red-600" />
                宽基份额资金流（截至 {data.etfShareRadar.trade_date}）
              </CardTitle>
              {data.etfShareRadar.alertCount > 0 && (
                <Badge className="bg-red-600 text-white text-xs">{data.etfShareRadar.alertCount} 只异动</Badge>
              )}
            </div>
            <CardDescription>{data.etfShareRadar.note}</CardDescription>
          </CardHeader>
          <CardContent>
            <div className="overflow-x-auto">
              <Table className="min-w-[860px]">
                <TableHeader>
                  <TableRow className="bg-red-50">
                    <TableHead className="text-xs">名称</TableHead>
                    <TableHead className="text-xs text-right">份额(亿)</TableHead>
                    <TableHead className="text-xs text-right">1日变化(亿份)</TableHead>
                    <TableHead className="text-xs text-right">折算金额(亿)</TableHead>
                    <TableHead className="text-xs text-right">5日变化(亿份)</TableHead>
                    <TableHead className="text-xs text-right">20日变化(亿份)</TableHead>
                    <TableHead className="text-xs text-center">信号</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {data.etfShareRadar.items.map((e) => (
                    <TableRow key={e.code} className={e.alert ? 'bg-red-50/60' : 'hover:bg-slate-50'}>
                      <TableCell className="text-xs font-semibold whitespace-nowrap">
                        {e.name}
                        <span className="text-slate-400 ml-1">{e.code.split('.')[0]}</span>
                      </TableCell>
                      <TableCell className="text-xs text-right">{e.share.toFixed(2)}</TableCell>
                      <TableCell className={`text-xs text-right font-semibold ${(e.chg1 ?? 0) >= 0 ? 'text-red-600' : 'text-green-600'}`}>
                        {e.chg1 != null ? `${e.chg1 >= 0 ? '+' : ''}${e.chg1.toFixed(2)}` : '--'}
                        {e.chg1Pct != null && <span className="text-slate-400 font-normal"> ({e.chg1Pct >= 0 ? '+' : ''}{e.chg1Pct.toFixed(1)}%)</span>}
                      </TableCell>
                      <TableCell className={`text-xs text-right font-bold ${(e.amt1 ?? 0) >= 0 ? 'text-red-600' : 'text-green-600'}`}>
                        {e.amt1 != null ? `${e.amt1 >= 0 ? '+' : ''}${e.amt1.toFixed(1)}` : '--'}
                      </TableCell>
                      <TableCell className={`text-xs text-right ${(e.chg5 ?? 0) >= 0 ? 'text-red-600' : 'text-green-600'}`}>
                        {e.chg5 != null ? `${e.chg5 >= 0 ? '+' : ''}${e.chg5.toFixed(2)}` : '--'}
                      </TableCell>
                      <TableCell className={`text-xs text-right ${(e.chg20 ?? 0) >= 0 ? 'text-red-600' : 'text-green-600'}`}>
                        {e.chg20 != null ? `${e.chg20 >= 0 ? '+' : ''}${e.chg20.toFixed(2)}` : '--'}
                      </TableCell>
                      <TableCell className="text-xs text-center">
                        {e.signal === '强信号'
                          ? <Badge className="bg-red-600 text-white text-[10px]">强信号</Badge>
                          : e.signal === '关注'
                            ? <Badge className="bg-amber-100 text-amber-700 text-[10px]">关注</Badge>
                            : <span className="text-slate-300">—</span>}
                        {e.trend3 && <div className="text-[10px] text-blue-600 mt-0.5">{e.trend3}</div>}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          </CardContent>
        </Card>
      )}

      {/* ====== 宽基份额轮动（按系列分节） ====== */}
      {data.ntRotation && data.ntRotation.groups.length > 0 && (
        <Card>
          <CardHeader className="pb-2">
            <div className="flex items-center justify-between">
              <CardTitle className="text-base font-bold flex items-center gap-2">
                <ArrowLeftRight className="w-5 h-5 text-red-600" />
                宽基份额轮动（截至 {data.ntRotation.trade_date}）
              </CardTitle>
              {data.ntRotation.resonance.hit && (
                <Badge className="bg-amber-500 text-white text-xs">
                  共振·大资金{data.ntRotation.resonance.direction}信号
                </Badge>
              )}
            </div>
            <CardDescription>{data.ntRotation.note}</CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            {data.ntRotation.resonance.hit && (
              <div className="bg-amber-50 border border-amber-300 rounded-lg p-3 text-xs text-amber-800">
                <span className="font-bold">⚠ 共振信号：</span>
                {data.ntRotation.resonance.count} 只核心宽基ETF（{data.ntRotation.resonance.names.slice(0, 4).join('、')}
                {data.ntRotation.resonance.names.length > 4 ? ' 等' : ''}）同日同向{data.ntRotation.resonance.direction}，
                属于大资金情绪信号，关注后续 1-2 日是否延续。
              </div>
            )}
            {data.ntRotation.groups.map((g) => (
              <div key={g.key}>
                <h4 className="text-sm font-bold mb-2 text-red-800">{g.name}</h4>
                <div className="overflow-x-auto">
                  <Table className="min-w-[760px]">
                    <TableHeader>
                      <TableRow className="bg-red-50">
                        <TableHead className="text-xs">ETF</TableHead>
                        <TableHead className="text-xs text-right">最新份额(亿)</TableHead>
                        <TableHead className="text-xs text-right">日变化</TableHead>
                        <TableHead className="text-xs text-right">5日累计</TableHead>
                        <TableHead className="text-xs text-right">金额(亿)</TableHead>
                        <TableHead className="text-xs text-center">信号</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {g.series.map((s) => (
                        <Fragment key={s.name}>
                          <TableRow className="bg-slate-50">
                            <TableCell colSpan={6} className="text-[11px] font-bold text-slate-500 py-1">
                              {s.name}
                            </TableCell>
                          </TableRow>
                          {s.items.map((r) => (
                            <TableRow key={r.code} className={r.signal ? 'bg-red-50/50' : 'hover:bg-slate-50'}>
                              <TableCell className="text-xs font-semibold whitespace-nowrap">
                                {r.name}
                                <span className="text-slate-400 ml-1">{r.code.split('.')[0]}</span>
                              </TableCell>
                              <TableCell className="text-xs text-right">{r.share.toFixed(2)}</TableCell>
                              <TableCell className={`text-xs text-right font-semibold ${(r.chg1Pct ?? 0) >= 0 ? 'text-red-600' : 'text-green-600'}`}>
                                {r.chg1Pct != null ? `${r.chg1Pct >= 0 ? '+' : ''}${r.chg1Pct.toFixed(1)}%` : '--'}
                                {r.chg1 != null && <span className="text-slate-400 font-normal"> ({r.chg1 >= 0 ? '+' : ''}{r.chg1.toFixed(2)})</span>}
                              </TableCell>
                              <TableCell className={`text-xs text-right ${(r.chg5Pct ?? 0) >= 0 ? 'text-red-600' : 'text-green-600'}`}>
                                {r.chg5Pct != null ? `${r.chg5Pct >= 0 ? '+' : ''}${r.chg5Pct.toFixed(1)}%` : '--'}
                              </TableCell>
                              <TableCell className={`text-xs text-right font-bold ${(r.amt1 ?? 0) >= 0 ? 'text-red-600' : 'text-green-600'}`}>
                                {r.amt1 != null ? `${r.amt1 >= 0 ? '+' : ''}${r.amt1.toFixed(1)}` : '--'}
                              </TableCell>
                              <TableCell className="text-xs text-center">
                                {r.signal === '强信号'
                                  ? <Badge className="bg-red-600 text-white text-[10px]">强信号</Badge>
                                  : r.signal === '关注'
                                    ? <Badge className="bg-amber-100 text-amber-700 text-[10px]">关注</Badge>
                                    : <span className="text-slate-300">—</span>}
                                {r.trend3 && <div className="text-[10px] text-blue-600 mt-0.5">{r.trend3}</div>}
                              </TableCell>
                            </TableRow>
                          ))}
                          {s.total && (
                            <TableRow className="bg-slate-100 font-bold">
                              <TableCell className="text-xs">{s.name}合计</TableCell>
                              <TableCell className="text-xs text-right">{s.total.share?.toFixed(2) ?? '--'}</TableCell>
                              <TableCell className={`text-xs text-right font-bold ${(s.total.chg1Pct ?? 0) >= 0 ? 'text-red-600' : 'text-green-600'}`}>
                                {s.total.chg1Pct != null ? `${s.total.chg1Pct >= 0 ? '+' : ''}${s.total.chg1Pct.toFixed(1)}%` : '--'}
                                {s.total.chg1 != null && <span className="text-slate-400 font-normal"> ({s.total.chg1 >= 0 ? '+' : ''}{s.total.chg1.toFixed(2)})</span>}
                              </TableCell>
                              <TableCell className={`text-xs text-right font-bold ${(s.total.chg5Pct ?? 0) >= 0 ? 'text-red-600' : 'text-green-600'}`}>
                                {s.total.chg5Pct != null ? `${s.total.chg5Pct >= 0 ? '+' : ''}${s.total.chg5Pct.toFixed(1)}%` : '--'}
                              </TableCell>
                              <TableCell className={`text-xs text-right font-bold ${(s.total.amt1 ?? 0) >= 0 ? 'text-red-600' : 'text-green-600'}`}>
                                {s.total.amt1 != null ? `${s.total.amt1 >= 0 ? '+' : ''}${s.total.amt1.toFixed(1)}` : '--'}
                              </TableCell>
                              <TableCell className="text-xs text-center text-slate-300">—</TableCell>
                            </TableRow>
                          )}
                        </Fragment>
                      ))}
                    </TableBody>
                  </Table>
                </div>
              </div>
            ))}
            <p className="text-[10px] text-slate-400">
              金额=份额变化×当日收盘价 · 系列合计百分比按份额加权
            </p>
          </CardContent>
        </Card>
      )}

      {/* ====== 宽基波动率说明卡（浅色版） ====== */}
      {volItems.length > 0 && (
        <Card className="bg-slate-50 border-slate-200">
          <CardContent className="p-4 space-y-3">
            <div>
              <h4 className="text-sm font-bold text-slate-800 mb-1">🌡️ 这张表量的是什么？——市场的"颠簸程度"</h4>
              <p className="text-xs text-slate-600 leading-relaxed">
                把大盘想象成一辆车：<b>HV20 是最近 1 个月的路面颠簸度，HV60 是最近 3 个月的</b>。数字越大路越烂，坐在车里（持仓）越难受。
              </p>
              <div className="bg-white border-l-2 border-blue-400 rounded-r-lg px-3 py-2 mt-2 text-xs text-slate-600 leading-relaxed">
                <b>"近一年分位"就是排名：</b>把过去一年每个交易日的颠簸度排个队，今天站在什么位置。
                比如 <b>94% 分位</b> = 今天比过去一年 94% 的日子都颠簸，属于一年里最烂的那 6% 路况。
              </div>
            </div>
            <div className="grid grid-cols-3 gap-2">
              <div className="bg-red-50 border border-red-200 rounded-lg p-2.5 text-[11px] leading-relaxed text-slate-600">
                <b className="block text-xs text-red-600 mb-1">🔴 高热（分位 &gt;80%）</b>
                路面最烂的一段。不加仓、不抄底、不追热点，安全带系紧（收紧止损），等路况变好再说。
              </div>
              <div className="bg-amber-50 border border-amber-200 rounded-lg p-2.5 text-[11px] leading-relaxed text-slate-600">
                <b className="block text-xs text-amber-600 mb-1">🟡 升温 / 降温途中</b>
                HV20 明显高于 HV60 = 路在变坏（升温），反过来是在变好（降温）。升温期减减速，降温期可以开始看路边的上车点。
              </div>
              <div className="bg-emerald-50 border border-emerald-200 rounded-lg p-2.5 text-[11px] leading-relaxed text-slate-600">
                <b className="block text-xs text-emerald-600 mb-1">🟢 低位（分位 &lt;25%）</b>
                一年里最平静的路段。平静往往是大行情前的"憋劲"期——这时去翻 VCP 栏目，若有板块🟢收缩共振，就是高质量伏击区。
              </div>
            </div>
          </CardContent>
        </Card>
      )}

      {/* ====== 宽基波动率明细（ETF VIX） ====== */}
      {data.indexVol && data.indexVol.items.length > 0 && (
        <Card id="index-vol">
          <CardHeader className="pb-2">
            <CardTitle className="text-base font-bold flex items-center gap-2">
              <Gauge className="w-5 h-5 text-red-600" />
              宽基波动率明细（截至 {data.indexVol.trade_date}）
            </CardTitle>
            <CardDescription>{data.indexVol.note}</CardDescription>
          </CardHeader>
          <CardContent>
            <div className="overflow-x-auto">
              <Table className="min-w-[720px]">
                <TableHeader>
                  <TableRow className="bg-red-50">
                    <TableHead className="text-xs">指数</TableHead>
                    <TableHead className="text-xs text-right">HV20(%)</TableHead>
                    <TableHead className="text-xs text-right">HV60(%)</TableHead>
                    <TableHead className="text-xs text-right">5日变化</TableHead>
                    <TableHead className="text-xs text-right">年分位</TableHead>
                    <TableHead className="text-xs text-right">PE TTM</TableHead>
                    <TableHead className="text-xs text-right">PE 2年分位</TableHead>
                    <TableHead className="text-xs text-center">状态</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {data.indexVol.items.map((v) => (
                    <TableRow key={v.code} className="hover:bg-slate-50">
                      <TableCell className="text-xs font-semibold">{v.name}</TableCell>
                      <TableCell className="text-xs text-right font-semibold">{v.hv20 ?? '--'}</TableCell>
                      <TableCell className="text-xs text-right text-slate-500">{v.hv60 ?? '--'}</TableCell>
                      <TableCell className={`text-xs text-right ${(v.hv20Chg5 ?? 0) >= 0 ? 'text-red-600' : 'text-green-600'}`}>
                        {v.hv20Chg5 != null ? `${v.hv20Chg5 >= 0 ? '+' : ''}${v.hv20Chg5.toFixed(1)}` : '--'}
                      </TableCell>
                      <TableCell className="text-xs text-right">{v.hvPct1y != null ? `${v.hvPct1y.toFixed(0)}%` : '--'}</TableCell>
                      <TableCell className="text-xs text-right">{v.peTtm ?? '--'}</TableCell>
                      <TableCell className="text-xs text-right">{v.pePct2y != null ? `${v.pePct2y.toFixed(0)}%` : '--'}</TableCell>
                      <TableCell className="text-xs text-center">
                        <Badge className={`text-[10px] ${
                          v.status === '升温' ? 'bg-red-100 text-red-700' :
                          v.status === '降温' ? 'bg-green-100 text-green-700' :
                          'bg-slate-100 text-slate-600'
                        }`}>
                          {v.status}{v.low ? '·低位' : ''}
                        </Badge>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          </CardContent>
        </Card>
      )}

      {/* ====== 板块指增 ETF 跟踪（行业/主题/策略口径 2026-09-17 改版） ====== */}
      <Card>
        <CardHeader className="pb-2">
          <div className="flex items-center justify-between">
            <CardTitle className="text-base font-bold flex items-center gap-2">
              <Sigma className="w-5 h-5 text-red-600" />
              板块指增 ETF 跟踪{data.zizengETF?.nav_date ? `（净值日期 ${data.zizengETF.nav_date}）` : ''}
            </CardTitle>
            {data.zizengETF?.stats && (
              <Badge className="bg-slate-100 text-slate-600 text-xs">
                入选 {data.zizengETF.stats.total} 只 · ≥5亿达标 {data.zizengETF.stats.pass5} 只
              </Badge>
            )}
          </div>
          <CardDescription>{data.zizengETF?.note ?? '板块指增 ETF 超额收益跟踪（行业/主题/策略指数，规模≥2亿，超额=复权净值−跟踪指数）'}</CardDescription>
        </CardHeader>
        <CardContent>
          {data.zizengETF && data.zizengETF.items.length > 0 ? (
            <>
              {data.zizengETF.stats && data.zizengETF.stats.medianYtd != null && (
                <div className="bg-slate-50 border border-slate-200 rounded-lg px-3 py-2 mb-3 text-xs text-slate-600">
                  YTD 超额中位数 <b className={data.zizengETF.stats.medianYtd >= 0 ? 'text-red-600' : 'text-green-600'}>
                    {data.zizengETF.stats.medianYtd >= 0 ? '+' : ''}{data.zizengETF.stats.medianYtd}%
                  </b>，正超额 {data.zizengETF.stats.posYtd}/{data.zizengETF.stats.validYtd} 只
                  <span className="text-slate-400">（规模口径日 {data.zizengETF.trade_date}）</span>
                </div>
              )}
              <div className="overflow-x-auto">
                <Table className="min-w-[1080px]">
                  <TableHeader>
                    <TableRow className="bg-red-50">
                      <TableHead className="text-xs">名称</TableHead>
                      <TableHead className="text-xs">跟踪指数</TableHead>
                      <TableHead className="text-xs text-right">规模(亿)</TableHead>
                      <TableHead className="text-xs text-right">费率</TableHead>
                      <TableHead className="text-xs text-right">份额5日</TableHead>
                      <TableHead className="text-xs text-right">折溢价</TableHead>
                      <TableHead className="text-xs text-right">近1月基金</TableHead>
                      <TableHead className="text-xs text-right">近1月指数</TableHead>
                      <TableHead className="text-xs text-right">近1月超额</TableHead>
                      <TableHead className="text-xs text-right">YTD基金</TableHead>
                      <TableHead className="text-xs text-right">YTD指数</TableHead>
                      <TableHead className="text-xs text-right">YTD超额</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {data.zizengETF.items.map((z) => (
                      <TableRow key={z.tsCode} className="hover:bg-slate-50">
                        <TableCell className="text-xs font-semibold whitespace-nowrap">
                          {z.name}
                          <span className="text-slate-400 ml-1">{z.code}</span>
                          {z.scale >= 5 && (
                            <Badge variant="outline" className="text-[10px] ml-1 bg-amber-50 text-amber-700 border-amber-200">达标</Badge>
                          )}
                        </TableCell>
                        <TableCell className="text-xs whitespace-nowrap">{z.idx}</TableCell>
                        <TableCell className="text-xs text-right">{z.scale.toFixed(1)}</TableCell>
                        <TableCell className="text-xs text-right text-slate-500">{z.fee.toFixed(2)}%</TableCell>
                        <TableCell className={`text-xs text-right ${z.share5Pct == null ? 'text-slate-300' : z.share5Pct > 0 ? 'text-red-600' : z.share5Pct < 0 ? 'text-green-600' : 'text-slate-500'}`}>
                          {z.share5Pct != null ? `${z.share5Pct >= 0 ? '+' : ''}${z.share5Pct.toFixed(1)}%` : '--'}
                        </TableCell>
                        <TableCell className={`text-xs text-right ${z.premiumPct == null ? 'text-slate-300' : Math.abs(z.premiumPct) >= 0.5 ? 'text-amber-600' : 'text-slate-500'}`}>
                          {z.premiumPct != null ? `${z.premiumPct >= 0 ? '+' : ''}${z.premiumPct.toFixed(2)}%` : '--'}
                        </TableCell>
                        {([z.r1m, z.i1m, z.ex1m, z.rytd, z.iytd, z.exytd] as Array<number | null>).map((v, i) => (
                          <TableCell key={i} className={`text-xs text-right ${v == null ? 'text-slate-300' : v > 0 ? 'text-red-600' : v < 0 ? 'text-green-600' : 'text-slate-500'} ${(i === 2 || i === 5) ? 'font-bold' : ''}`}>
                            {v != null ? `${v >= 0 ? '+' : ''}${v.toFixed(2)}%` : '--'}
                          </TableCell>
                        ))}
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
            </>
          ) : (
            <div className="text-sm text-slate-400 text-center py-8">
              当前全市场无跟踪行业/主题/策略指数的指增 ETF（现有指增 ETF 均为宽基口径，已全部移出）；名单每周五刷新，新上市板块指增 ETF 将自动入选
            </div>
          )}
        </CardContent>
      </Card>

      {/* ====== 数据更新说明 ====== */}
      <Card className="bg-slate-50 border-slate-200">
        <CardContent className="p-4">
          <div className="flex items-center gap-2 mb-2">
            <Activity className="w-4 h-4 text-slate-600" />
            <h4 className="font-bold text-slate-800">数据更新说明</h4>
          </div>
          <div className="grid grid-cols-3 gap-4 text-xs text-slate-600">
            <div>
              <p className="font-semibold mb-1">份额资金流 / 轮动</p>
              <p>13 只核心宽基 ETF 份额逐日跟踪，每个交易日更新（T 日份额 T+1 披露）</p>
            </div>
            <div>
              <p className="font-semibold mb-1">位置层 / 形态</p>
              <p>基于宽基指数日线（60 日高点 / 20 日涨幅 / VCP 平台口径），每日收盘后更新</p>
            </div>
            <div>
              <p className="font-semibold mb-1">波动率 / 估值</p>
              <p>HV20/HV60 历史波动率与 PE TTM 分位，每日更新</p>
            </div>
            <div>
              <p className="font-semibold mb-1">板块指增 ETF 跟踪</p>
              <p>行业/主题/策略指数增强型 ETF 的超额收益/份额/折溢价（宽基指增不含）；名单每周五刷新，净值 T+1 披露</p>
            </div>
          </div>
          <p className="text-xs text-slate-400 mt-3">数据来源：Tushare（指数日线 / ETF 份额 / 指数估值） · 口径详见各卡片说明</p>
        </CardContent>
      </Card>
    </div>
  );
}
