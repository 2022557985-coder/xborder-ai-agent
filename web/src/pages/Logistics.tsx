import * as React from 'react'
import { AlertTriangle, RefreshCw, Truck } from 'lucide-react'
import { api } from '@/lib/api/endpoints'
import type { AnomaliesResponse, CarrierResponse } from '@/lib/api/types'
import { useAsync } from '@/lib/hooks'
import { PageHeader, Section, StatStrip } from '@/components/layout/PageHeader'
import { Badge, Button, ErrorState, Hint } from '@/components/ui/primitives'
import { ColumnChart, CHART_COLORS } from '@/components/charts'
import { money, moneyCompact, num, pct } from '@/lib/format'
import { Progress } from '@/components/ui/primitives'

export default function Logistics() {
  const carriers = useAsync<CarrierResponse>(() => api.carriers(), [])
  const anomalies = useAsync<AnomaliesResponse>(() => api.anomalies(2), [])

  const data = carriers.data
  const stats = data?.stats
  const rows = React.useMemo(
    () => [...(data?.carriers ?? [])].sort((a, b) => b.delay_rate_pct - a.delay_rate_pct),
    [data],
  )
  const worst = rows[0]
  const best = rows.length ? rows[rows.length - 1] : null

  if (carriers.error && !data) {
    return (
      <div className="card">
        <ErrorState error={carriers.error} onRetry={carriers.reload} />
      </div>
    )
  }

  const chart = rows.slice(0, 8).map((c) => ({
    name: c.carrier.length > 12 ? `${c.carrier.slice(0, 12)}…` : c.carrier,
    延迟率: Number(c.delay_rate_pct.toFixed(2)),
    平均运费: Number(c.avg_freight_usd.toFixed(2)),
  }))

  return (
    <>
      <PageHeader
        title="物流管理"
        description="承运商时效与成本对比；延迟率来自运单表的 is_delayed 标记，未做估算"
        actions={
          <Button variant="ghost" size="md" leftIcon={<RefreshCw className="h-3.5 w-3.5" />} onClick={() => { carriers.reload(); anomalies.reload() }}>
            刷新
          </Button>
        }
      />

      <StatStrip
        className="mb-3"
        items={[
          { label: '承运商', value: num(rows.length) },
          { label: '运单总数', value: num(stats?.shipments ?? 0) },
          {
            label: '整体延迟率',
            value: pct(stats?.delay_rate_pct ?? 0, 2),
            tone: (stats?.delay_rate_pct ?? 0) >= 8 ? 'negative' : 'positive',
          },
          { label: '延迟运单', value: num(stats?.delayed_shipments ?? 0), tone: 'warning' },
          { label: '待处理退款', value: num(stats?.by_refund_status?.requested ?? 0) },
        ]}
      />

      <div className="mb-3 grid grid-cols-1 gap-3 xl:grid-cols-12">
        <Section
          title="承运商延迟率对比"
          description="按延迟率降序排列，占比越高越应该压缩单量或换线路"
          className="xl:col-span-7"
        >
          {rows.length === 0 ? (
            <p className="py-16 text-center text-xs text-ink-muted">暂无运单数据</p>
          ) : (
            <ColumnChart
              data={chart}
              xKey="name"
              height={260}
              formatter={(v) => `${Number(v).toFixed(0)}%`}
              series={[{ key: '延迟率', name: '延迟率', color: CHART_COLORS.rose }]}
            />
          )}
        </Section>

        <Section title="切换建议" description="基于延迟率与平均运费的规则判断，供决策参考" className="xl:col-span-5" bodyClassName="p-3">
          <div className="space-y-2.5">
            {worst && (
              <div className="rounded-lg border border-[#f7d4d4] bg-danger-soft px-3 py-2.5">
                <p className="flex items-center gap-1.5 text-2xs font-semibold text-danger">
                  <AlertTriangle className="h-3.5 w-3.5" /> 优先处理：{worst.carrier}
                </p>
                <p className="mt-1 text-2xs leading-5 text-danger">
                  延迟率 {pct(worst.delay_rate_pct, 2)}（{num(worst.delayed)}/{num(worst.shipments)} 单），
                  平均运费 {money(worst.avg_freight_usd)}。建议把该线路的订单分流到延迟率更低的承运商，
                  同时核对 ETA 承诺是否过于激进。
                </p>
              </div>
            )}
            {best && best.carrier !== worst?.carrier && (
              <div className="rounded-lg border border-[#cdeee0] bg-success-soft px-3 py-2.5">
                <p className="text-2xs font-semibold text-success">表现最好：{best.carrier}</p>
                <p className="mt-1 text-2xs leading-5 text-success">
                  延迟率 {pct(best.delay_rate_pct, 2)}，平均运费 {money(best.avg_freight_usd)}，
                  共 {num(best.shipments)} 单。可作为分流首选。
                </p>
              </div>
            )}
            <div className="rounded-lg border border-line px-3 py-2.5">
              <p className="text-2xs font-semibold text-ink">口径说明</p>
              <p className="mt-1 text-2xs leading-5 text-ink-muted">
                延迟由运单的 is_delayed 标记判定（实际送达晚于承诺 ETA）。平均运费为运单 freight_cost_usd 的算术平均，
                不含头程与仓储费。
              </p>
            </div>
          </div>
        </Section>
      </div>

      <Section
        title="承运商明细"
        description="延迟率柱状条以 10% 为满格参考线"
        bodyClassName="p-0"
        actions={<Badge tone="neutral">{rows.length} 家</Badge>}
      >
        <div className="overflow-auto">
          <table className="w-full text-sm">
            <thead className="bg-surface-muted">
              <tr className="border-b border-line">
                {['承运商', '运单数', '延迟数', '延迟率', '运费合计', '平均运费'].map((h, i) => (
                  <th
                    key={h}
                    className={`whitespace-nowrap px-4 py-2 text-2xs font-semibold uppercase tracking-wide text-ink-muted ${
                      i === 0 ? 'text-left' : 'text-right'
                    }`}
                  >
                    {h}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((c, i) => (
                <tr key={c.carrier} className="border-b border-line last:border-0 hover:bg-[#fafbfc]">
                  <td className="px-4 py-2.5">
                    <div className="flex items-center gap-2">
                      <Truck className="h-3.5 w-3.5 text-ink-muted" />
                      <span className="text-xs font-medium text-ink">{c.carrier}</span>
                      {i === 0 && <Badge tone="danger">需关注</Badge>}
                      {i === rows.length - 1 && rows.length > 1 && <Badge tone="success">最佳</Badge>}
                    </div>
                  </td>
                  <td className="tnum px-4 py-2.5 text-right text-xs text-ink-soft">{num(c.shipments)}</td>
                  <td className="tnum px-4 py-2.5 text-right text-xs text-ink-soft">{num(c.delayed)}</td>
                  <td className="px-4 py-2.5">
                    <div className="flex items-center justify-end gap-2">
                      <Hint content={`延迟率 = 延迟运单 ÷ 总运单，参考线 10%`}>
                        <span className="w-16 cursor-help">
                          <Progress
                            value={Math.min(c.delay_rate_pct * 10, 100)}
                            tone={c.delay_rate_pct >= 10 ? 'danger' : c.delay_rate_pct >= 6 ? 'warning' : 'success'}
                            height={5}
                          />
                        </span>
                      </Hint>
                      <span className="tnum w-12 text-right text-xs font-medium text-ink">{pct(c.delay_rate_pct, 2)}</span>
                    </div>
                  </td>
                  <td className="tnum px-4 py-2.5 text-right text-xs text-ink-soft">{moneyCompact(c.freight)}</td>
                  <td className="tnum px-4 py-2.5 text-right text-xs text-ink-soft">{money(c.avg_freight_usd)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Section>

      <div className="mt-3">
        <Section
          title="延迟运单清单"
          description={`来自 /api/orders-anomalies，共 ${anomalies.data?.delayed_shipments.length ?? 0} 笔`}
          bodyClassName="p-0"
        >
          {!anomalies.data?.delayed_shipments.length ? (
            <p className="px-4 py-8 text-center text-xs text-ink-muted">没有延迟运单</p>
          ) : (
            <div className="max-h-[260px] overflow-y-auto divide-y divide-line">
              {anomalies.data.delayed_shipments.slice(0, 30).map((d, i) => (
                <div key={`${d.order_no}-${i}`} className="flex items-center gap-3 px-4 py-2">
                  <span className="h-1.5 w-1.5 rounded-full bg-warning" />
                  <span className="w-[150px] shrink-0 font-mono text-2xs text-ink">{d.order_no}</span>
                  <span className="flex-1 text-2xs text-ink-soft">{d.carrier ?? '未知承运商'}</span>
                  <span className="shrink-0 text-2xs text-ink-muted">
                    {d.eta_date ? `ETA ${d.eta_date}` : d.days ? `延迟 ${d.days} 天` : '—'}
                  </span>
                </div>
              ))}
            </div>
          )}
        </Section>
      </div>
    </>
  )
}
