import * as React from 'react'
import { useNavigate } from 'react-router-dom'
import { ArrowRight } from 'lucide-react'
import type { AdRow, InventoryAlert, OrderStats, ProductPerformance } from '@/lib/api/types'
import { adSummary } from '@/lib/derive'
import { Section } from '@/components/layout/PageHeader'
import { BarList, CHART_COLORS, DonutChart } from '@/components/charts'
import { CardSkeleton, Button, Hint } from '@/components/ui/primitives'
import { statusLabel } from '@/components/domain'
import { money, moneyCompact, num, pct } from '@/lib/format'

const short = (t: string, n = 26) => (t.length > n ? `${t.slice(0, n)}…` : t)

const ORDER_STATUS_COLOR: Record<string, string> = {
  delivered: CHART_COLORS.teal,
  in_transit: CHART_COLORS.brand,
  processing: CHART_COLORS.sky,
  pending: CHART_COLORS.amber,
  refunded: CHART_COLORS.rose,
  cancelled: CHART_COLORS.slate,
}

/* ------------------------------------------------------------ 订单状态分布 */
export function OrderStatusCard({
  orders,
  loading,
}: {
  orders: OrderStats | null
  loading: boolean
}) {
  const navigate = useNavigate()
  const data = React.useMemo(
    () =>
      Object.entries(orders?.by_status ?? {})
        .filter(([, v]) => v > 0)
        .sort((a, b) => b[1] - a[1])
        .map(([k, v]) => ({ name: statusLabel(k), value: v, color: ORDER_STATUS_COLOR[k] ?? CHART_COLORS.slate })),
    [orders],
  )

  return (
    <Section
      title="订单状态分布"
      description="全量订单（不限窗口）的履约状态结构"
      actions={
        <Button size="sm" variant="ghost" rightIcon={<ArrowRight className="h-3 w-3" />} onClick={() => navigate('/orders')}>
          订单
        </Button>
      }
      className="xl:col-span-4"
    >
      {loading ? (
        <CardSkeleton rows={4} className="border-0 shadow-none" />
      ) : data.length === 0 ? (
        <p className="py-14 text-center text-xs text-ink-muted">暂无订单状态数据</p>
      ) : (
        <>
          <DonutChart
            data={data}
            height={176}
            innerRadius={50}
            outerRadius={70}
            centerValue={num(orders?.total_orders ?? 0)}
            centerLabel="总订单"
            valueFormatter={(v) => num(v)}
          />
          <div className="mt-3 grid grid-cols-2 gap-2 border-t border-line pt-3">
            <div>
              <p className="text-2xs text-ink-muted">延迟发货</p>
              <p className="tnum text-sm font-semibold text-warning">
                {num(orders?.delayed_shipments ?? 0)} 笔 · {pct(orders?.delay_rate_pct ?? 0, 2)}
              </p>
            </div>
            <div>
              <p className="text-2xs text-ink-muted">待处理退款</p>
              <p className="tnum text-sm font-semibold text-ink">
                {num(orders?.by_refund_status?.requested ?? 0)} 笔
              </p>
            </div>
          </div>
        </>
      )}
    </Section>
  )
}

/* ------------------------------------------------------------ 商品排行 */
export function ProductRankCard({
  title,
  description,
  rows,
  loading,
  metric,
}: {
  title: string
  description: string
  rows: ProductPerformance[]
  loading: boolean
  metric: 'revenue' | 'profit'
}) {
  const navigate = useNavigate()
  const items = rows.slice(0, 5).map((p) => ({
    label: short(p.title),
    sublabel: p.sku,
    value: metric === 'revenue' ? p.revenue_usd : p.gross_profit_usd,
    hint: `${num(p.units)} 件 · 毛利率 ${pct(p.gross_margin_pct)} · ${p.market}`,
  }))

  return (
    <Section
      title={title}
      description={description}
      actions={
        <Button size="sm" variant="ghost" rightIcon={<ArrowRight className="h-3 w-3" />} onClick={() => navigate('/products')}>
          全部
        </Button>
      }
      className="xl:col-span-4"
    >
      {loading ? (
        <CardSkeleton rows={5} className="border-0 shadow-none" />
      ) : items.length === 0 ? (
        <p className="py-14 text-center text-xs text-ink-muted">暂无商品表现数据</p>
      ) : (
        <BarList
          items={items}
          color={metric === 'revenue' ? CHART_COLORS.brand : CHART_COLORS.teal}
          valueFormatter={(v) => moneyCompact(v)}
        />
      )}
    </Section>
  )
}

/* ------------------------------------------------------------ 广告投入回报 */
export function AdsCard({ ads, loading }: { ads: AdRow[]; loading: boolean }) {
  const navigate = useNavigate()
  const s = adSummary(ads)
  const items = [...ads]
    .filter((a) => a.spend > 0)
    .sort((a, b) => b.roas - a.roas)
    .slice(0, 5)
    .map((a) => ({
      label: short(a.name, 24),
      sublabel: a.market,
      value: a.roas,
      hint: `花费 ${moneyCompact(a.spend)} · 归因销售 ${moneyCompact(a.attributed_sales)} · ACOS ${pct(a.acos_pct)}`,
    }))

  return (
    <Section
      title="广告投入回报"
      description="按 ROAS 排序的活动；ROAS = 归因销售额 ÷ 广告花费"
      actions={
        <Button size="sm" variant="ghost" rightIcon={<ArrowRight className="h-3 w-3" />} onClick={() => navigate('/ads')}>
          广告管理
        </Button>
      }
      className="xl:col-span-4"
    >
      {loading ? (
        <CardSkeleton rows={5} className="border-0 shadow-none" />
      ) : (
        <>
          <div className="mb-3 grid grid-cols-3 gap-2">
            {[
              { label: '花费', value: moneyCompact(s.spend) },
              { label: '归因销售', value: moneyCompact(s.sales) },
              { label: '综合 ROAS', value: s.roas.toFixed(2) },
            ].map((it) => (
              <div key={it.label} className="rounded-md bg-surface-muted px-2.5 py-2">
                <p className="text-2xs text-ink-muted">{it.label}</p>
                <p className="tnum mt-0.5 text-sm font-semibold text-ink">{it.value}</p>
              </div>
            ))}
          </div>
          {items.length === 0 ? (
            <p className="py-8 text-center text-xs text-ink-muted">暂无广告花费记录</p>
          ) : (
            <BarList items={items} color={CHART_COLORS.violet} valueFormatter={(v) => `${v.toFixed(2)}x`} />
          )}
          <p className="mt-3 flex items-center gap-1 border-t border-line pt-2 text-2xs text-ink-muted">
            <Hint content="ACOS = 广告花费 ÷ 归因销售额。综合 ACOS 用全店广告口径计算">
              <span className="cursor-help underline decoration-dotted">综合 ACOS {pct(s.acos)}</span>
            </Hint>
            · CTR {pct(s.ctr, 2)} · CVR {pct(s.cvr, 2)}
          </p>
        </>
      )}
    </Section>
  )
}

/* ------------------------------------------------------------ 库存分布 */
const LEVEL_META: Record<string, { label: string; color: string }> = {
  断货: { label: '断货', color: CHART_COLORS.rose },
  低库存: { label: '低库存', color: CHART_COLORS.amber },
  积压: { label: '积压', color: CHART_COLORS.sky },
}

export function InventoryCard({
  alerts,
  loading,
  inventoryValue,
  turnoverDays,
}: {
  alerts: InventoryAlert[]
  loading: boolean
  inventoryValue?: number
  turnoverDays?: number
}) {
  const navigate = useNavigate()
  const data = React.useMemo(() => {
    const map = new Map<string, number>()
    alerts.forEach((a) => map.set(a.level, (map.get(a.level) ?? 0) + 1))
    return [...map.entries()].map(([k, v]) => ({
      name: LEVEL_META[k]?.label ?? k,
      value: v,
      color: LEVEL_META[k]?.color ?? CHART_COLORS.slate,
    }))
  }, [alerts])

  return (
    <Section
      title="库存预警分布"
      description="断货 / 低库存（可售天数 < 补货周期）/ 积压（> 120 天），健康 SKU 不在预警列表"
      actions={
        <Button size="sm" variant="ghost" rightIcon={<ArrowRight className="h-3 w-3" />} onClick={() => navigate('/inventory')}>
          库存
        </Button>
      }
      className="xl:col-span-4"
    >
      {loading ? (
        <CardSkeleton rows={4} className="border-0 shadow-none" />
      ) : data.length === 0 ? (
        <p className="py-14 text-center text-xs text-ink-muted">暂无库存预警数据</p>
      ) : (
        <>
          <DonutChart
            data={data}
            height={168}
            innerRadius={48}
            outerRadius={68}
            centerValue={num(alerts.length)}
            centerLabel="预警 SKU"
            valueFormatter={(v) => `${num(v)} 个`}
          />
          <div className="mt-3 grid grid-cols-2 gap-2 border-t border-line pt-3">
            <div>
              <p className="text-2xs text-ink-muted">库存金额</p>
              <p className="tnum text-sm font-semibold text-ink">{money(inventoryValue ?? 0, 0)}</p>
            </div>
            <div>
              <p className="text-2xs text-ink-muted">周转天数</p>
              <p className="tnum text-sm font-semibold text-ink">
                {turnoverDays != null ? `${turnoverDays.toFixed(1)} 天` : '—'}
              </p>
            </div>
          </div>
        </>
      )}
    </Section>
  )
}
