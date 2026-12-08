import * as React from 'react'
import { ArrowDownRight, ArrowUpRight, CalendarRange, RefreshCw } from 'lucide-react'
import { api } from '@/lib/api/endpoints'
import type { Pnl } from '@/lib/api/types'
import { useAsync } from '@/lib/hooks'
import { PageHeader, Section, StatStrip } from '@/components/layout/PageHeader'
import { Badge, Button, ErrorState, Field, Input } from '@/components/ui/primitives'
import { DonutChart, CHART_COLORS } from '@/components/charts'
import { MetricRow } from '@/components/domain'
import { money, moneyCompact, num, pct } from '@/lib/format'
import { cn } from '@/lib/utils'

const fmt = (d: Date) =>
  `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`

const shift = (s: string, days: number) => {
  const d = new Date(`${s}T00:00:00`)
  d.setDate(d.getDate() + days)
  return fmt(d)
}

const diffDays = (a: string, b: string) =>
  Math.round((new Date(`${b}T00:00:00`).getTime() - new Date(`${a}T00:00:00`).getTime()) / 86400000) + 1

export default function Finance() {
  const [range, setRange] = React.useState<{ start: string; end: string } | null>(null)
  const base = useAsync<Pnl>(() => api.pnl(), [])
  const [prev, setPrev] = React.useState<Pnl | null>(null)

  React.useEffect(() => {
    if (base.data && !range) setRange({ start: base.data.period.start, end: base.data.period.end })
  }, [base.data, range])

  const current = useAsync<Pnl>(
    async () => (range ? api.pnl(range.start, range.end) : base.data!),
    [range?.start, range?.end],
  )

  const prevRange = React.useMemo(() => {
    if (!range) return null
    const span = diffDays(range.start, range.end)
    const end = shift(range.start, -1)
    return { start: shift(end, -(span - 1)), end }
  }, [range])

  React.useEffect(() => {
    if (!prevRange) return
    let alive = true
    api
      .pnl(prevRange.start, prevRange.end)
      .then((d) => alive && setPrev(d))
      .catch(() => alive && setPrev(null))
    return () => {
      alive = false
    }
  }, [prevRange])

  const p = current.data
  const totalCost =
    (p?.cogs ?? 0) + (p?.commission ?? 0) + (p?.fulfillment ?? 0) + (p?.freight ?? 0) + (p?.ad_spend ?? 0) + (p?.tax ?? 0) + (p?.operating_expense ?? 0)

  const donut = p
    ? [
        { name: '采购成本', value: p.cogs, color: CHART_COLORS.brand },
        { name: '平台佣金', value: p.commission, color: CHART_COLORS.sky },
        { name: '履约费', value: p.fulfillment, color: CHART_COLORS.teal },
        { name: '头程运费', value: p.freight, color: CHART_COLORS.violet },
        { name: '广告费', value: p.ad_spend, color: CHART_COLORS.amber },
        { name: '税费', value: p.tax, color: CHART_COLORS.rose },
        { name: '运营费用', value: p.operating_expense, color: CHART_COLORS.slate },
      ].filter((d) => d.value > 0)
    : []

  const delta = (cur: number, old?: number) => {
    if (!old) return null
    return ((cur - old) / Math.abs(old)) * 100
  }

  // 上期区间落在数据范围之外时，接口会返回全 0。全 0 不等于「上期真的一分钱没做」，
  // 因此统一当作「无可比数据」处理，避免整列显示 $0.00 和空白变化率。
  const prevEmpty = !!prev && prev.revenue === 0 && prev.orders === 0
  const pv = (f: (x: Pnl) => number): number | undefined =>
    prev && !prevEmpty ? f(prev) : undefined

  const rows: { label: string; value: number; prev?: number; bold?: boolean; indent?: boolean; negative?: boolean }[] = p
    ? [
        { label: '营业收入', value: p.revenue, prev: pv((x) => x.revenue) },
        { label: '退款', value: -p.refunds, prev: pv((x) => -x.refunds), indent: true, negative: true },
        { label: '净收入', value: p.net_revenue, prev: pv((x) => x.net_revenue), bold: true },
        { label: '采购成本 COGS', value: -p.cogs, prev: pv((x) => -x.cogs), indent: true, negative: true },
        { label: '毛利', value: p.gross_profit, prev: pv((x) => x.gross_profit), bold: true },
        { label: '平台佣金', value: -p.commission, prev: pv((x) => -x.commission), indent: true, negative: true },
        { label: '履约费', value: -p.fulfillment, prev: pv((x) => -x.fulfillment), indent: true, negative: true },
        { label: '头程运费', value: -p.freight, prev: pv((x) => -x.freight), indent: true, negative: true },
        { label: '广告费', value: -p.ad_spend, prev: pv((x) => -x.ad_spend), indent: true, negative: true },
        { label: '税费', value: -p.tax, prev: pv((x) => -x.tax), indent: true, negative: true },
        { label: '运营费用', value: -p.operating_expense, prev: pv((x) => -x.operating_expense), indent: true, negative: true },
        { label: '净利润', value: p.net_profit, prev: pv((x) => x.net_profit), bold: true },
      ]
    : []

  if (base.error && !base.data) {
    return (
      <div className="card">
        <ErrorState error={base.error} onRetry={base.reload} />
      </div>
    )
  }

  return (
    <>
      <PageHeader
        title="财务中心"
        description="按会计口径汇总的损益表：营收扣退款得净收入，再扣 COGS、佣金、履约、头程、广告、税费与运营费用得净利。采购付款属于存货资产，不进损益"
        actions={
          <Button variant="ghost" size="md" leftIcon={<RefreshCw className="h-3.5 w-3.5" />} onClick={() => { base.reload(); current.reload() }}>
            刷新
          </Button>
        }
        meta={
          p && (
            <>
              <Badge tone="neutral" dot>
                {p.period.start} ~ {p.period.end}
              </Badge>
              <span className="text-2xs text-ink-muted">{p.currency} 口径 · {p.orders} 单</span>
            </>
          )
        }
      />

      <div className="card mb-3 p-4">
        <div className="flex flex-wrap items-end gap-3">
          <Field label="开始日期">
            <Input
              type="date"
              value={range?.start ?? ''}
              onChange={(e) => setRange((r) => ({ start: e.target.value, end: r?.end ?? e.target.value }))}
              className="h-8 w-[148px] text-xs"
            />
          </Field>
          <Field label="结束日期">
            <Input
              type="date"
              value={range?.end ?? ''}
              onChange={(e) => setRange((r) => ({ start: r?.start ?? e.target.value, end: e.target.value }))}
              className="h-8 w-[148px] text-xs"
            />
          </Field>
          <div className="flex items-center gap-1.5 pb-1">
            {[
              { label: '近 30 天', days: 30 },
              { label: '近 90 天', days: 90 },
              { label: '近 180 天', days: 180 },
            ].map((q) => (
              <Button
                key={q.label}
                size="sm"
                variant="secondary"
                onClick={() => {
                  if (!p) return
                  const end = p.period.end
                  setRange({ start: shift(end, -(q.days - 1)), end })
                }}
              >
                {q.label}
              </Button>
            ))}
            <span className="ml-1 flex items-center gap-1 text-2xs text-ink-muted">
              <CalendarRange className="h-3 w-3" />
              对比区间 {prevRange ? `${prevRange.start} ~ ${prevRange.end}` : '—'}
            </span>
          </div>
        </div>
      </div>

      <StatStrip
        className="mb-3"
        items={[
          { label: '营收', value: moneyCompact(p?.revenue ?? 0), hint: prev && !prevEmpty ? `上期 ${moneyCompact(prev.revenue)}` : '上期无可比数据' },
          { label: '净利', value: moneyCompact(p?.net_profit ?? 0), tone: (p?.net_profit ?? 0) >= 0 ? 'positive' : 'negative' },
          { label: '净利率', value: pct(p?.net_margin_pct ?? 0) },
          { label: '毛利率', value: pct(p?.gross_margin_pct ?? 0) },
          { label: '退款率', value: pct(p?.refund_rate_pct ?? 0, 2) },
          { label: '广告费占比', value: pct(p?.ad_cost_ratio_pct ?? 0, 2) },
        ]}
      />

      <div className="mb-3 grid grid-cols-1 gap-3 xl:grid-cols-12">
        <Section
          title="损益表"
          description={prevEmpty ? "负值表示扣减项；所选区间之前没有可比数据，因此上期与变化列留空" : "负值表示扣减项；最右列为与上一等长区间的变化"}
          className="xl:col-span-7"
          bodyClassName="p-0"
        >
          <table className="w-full text-sm">
            <thead className="bg-surface-muted">
              <tr className="border-b border-line">
                {['科目', '本期', '上期', '变化'].map((h, i) => (
                  <th
                    key={h}
                    className={`px-4 py-2 text-2xs font-semibold uppercase tracking-wide text-ink-muted ${i ? 'text-right' : 'text-left'}`}
                  >
                    {h}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => {
                const d = r.prev != null ? delta(Math.abs(r.value), Math.abs(r.prev)) : null
                return (
                  <tr key={r.label} className={cn('border-b border-line last:border-0', r.bold && 'bg-[#fcfcfd]')}>
                    <td className={cn('px-4 py-2 text-xs', r.bold ? 'font-semibold text-ink' : 'text-ink-soft', r.indent && 'pl-7')}>
                      {r.label}
                    </td>
                    <td className={cn('tnum px-4 py-2 text-right text-xs', r.bold ? 'font-semibold text-ink' : r.negative ? 'text-ink-soft' : 'text-ink-soft')}>
                      {money(r.value)}
                    </td>
                    <td className="tnum px-4 py-2 text-right text-2xs text-ink-muted">
                      {r.prev != null ? money(r.prev) : '—'}
                    </td>
                    <td className="px-4 py-2 text-right">
                      {d == null ? (
                        <span className="text-2xs text-ink-muted">—</span>
                      ) : (
                        <span className={cn('tnum inline-flex items-center gap-0.5 text-2xs font-medium', d >= 0 ? 'text-success' : 'text-danger')}>
                          {d >= 0 ? <ArrowUpRight className="h-3 w-3" /> : <ArrowDownRight className="h-3 w-3" />}
                          {Math.abs(d).toFixed(1)}%
                        </span>
                      )}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
          {p && (
            <div className="border-t border-line px-4 py-2 text-2xs text-ink-muted">
              采购付款 {money(p.purchase_cash_out ?? 0)}（存货资产，不进损益）· 退款对应成本冲回 {money(p.refunded_cogs ?? 0)}
            </div>
          )}
        </Section>

        <div className="flex flex-col gap-3 xl:col-span-5">
          <Section title="费用结构" description="按金额排序，占比为各项 ÷ 总费用">
            {donut.length === 0 ? (
              <p className="py-14 text-center text-xs text-ink-muted">暂无费用数据</p>
            ) : (
              <DonutChart
                data={donut}
                height={200}
                innerRadius={54}
                outerRadius={76}
                centerValue={moneyCompact(totalCost)}
                centerLabel="总费用"
                valueFormatter={(v) => moneyCompact(v)}
              />
            )}
          </Section>

          <Section title="单位经济" description="按订单数摊算" bodyClassName="px-3 py-1">
            <MetricRow label="订单数" value={num(p?.orders ?? 0)} />
            <MetricRow label="客单价" value={money(p?.aov_usd ?? 0)} />
            <MetricRow label="单均净利" value={money((p?.net_profit ?? 0) / Math.max(p?.orders ?? 1, 1))} bold />
            <MetricRow label="退款金额" value={money(p?.refunds ?? 0)} tone="negative" />
            <MetricRow label="广告花费" value={money(p?.ad_spend ?? 0)} tone="muted" />
          </Section>
        </div>
      </div>

      <Section title="口径与假设" description="财务数字的边界条件，避免误读" bodyClassName="p-4">
        <ul className="space-y-1.5 text-2xs leading-5 text-ink-muted">
          <li>· 营收按订单金额（已折算 USD）汇总，退款单独立扣减，不做「净额法」重述。</li>
          <li>· COGS 按商品采购成本 × 销量计算；退款部分的成本通过 refunded_cogs 冲回。</li>
          <li>· 佣金按 15%、广告与退货损失按售价比例预提，费率写在 app/services/profit.py 的假设里。</li>
          <li>· 运营费用为本地模拟的固定比例项，不含人员工资与房租等真实开销。</li>
          <li>· 采购付款是现金流科目，不进入损益表；它体现在库存金额与现金流量。</li>
        </ul>
      </Section>
    </>
  )
}
