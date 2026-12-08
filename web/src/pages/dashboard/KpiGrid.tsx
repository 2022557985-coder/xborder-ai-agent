import * as React from 'react'
import {
  CircleDollarSign, Megaphone, ReceiptText, ShoppingBag, TrendingUp, Undo2,
} from 'lucide-react'
import type { Kpi, Pnl } from '@/lib/api/types'
import type { TrendPoint } from '@/lib/derive'
import { KpiCard } from '@/components/domain'
import { CardSkeleton } from '@/components/ui/primitives'
import { money, moneyCompact, num, pct } from '@/lib/format'

export interface KpiDelta {
  revenue: number | null
  profit: number | null
  orders: number | null
  aov: number | null
  refund: number | null
  ad: number | null
}

export function KpiGrid({
  kpi,
  pnl,
  prevPnl,
  deltas,
  daily,
  loading,
  windowDays,
  prevWindowDays,
}: {
  kpi: Kpi | null
  pnl: Pnl | null
  prevPnl: Pnl | null
  deltas: KpiDelta
  daily: TrendPoint[]
  loading: boolean
  windowDays: number
  prevWindowDays: number
}) {
  if (loading || !kpi) {
    return (
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-6">
        {Array.from({ length: 6 }).map((_, i) => (
          <CardSkeleton key={i} rows={1} />
        ))}
      </div>
    )
  }

  const sparkRevenue = daily.map((d) => ({ value: d.revenue }))
  const sparkOrders = daily.map((d) => ({ value: d.orders }))
  const sparkAov = daily.map((d) => ({ value: d.aov }))

  return (
    <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-6">
      <KpiCard
        label="营收 GMV"
        value={moneyCompact(kpi.revenue_usd)}
        delta={deltas.revenue}
        deltaLabel={`较前 ${prevWindowDays} 天`}
        icon={CircleDollarSign}
        tone="brand"
        spark={sparkRevenue}
        hint={`统计窗口内订单商品的成交金额合计（未扣退款），按 USD 折算。窗口：${windowDays} 天`}
        footer={`${num(kpi.orders)} 单 · ${num(kpi.units)} 件`}
      />
      <KpiCard
        label="净利"
        value={moneyCompact(kpi.net_profit_usd)}
        delta={deltas.profit}
        deltaLabel="较上期"
        icon={TrendingUp}
        tone="success"
        sparkColor="#0e9f6e"
        hint="营收扣除退款、采购成本、平台佣金、履约与头程、广告、税费、运营费用后的净利润"
        footer={
          <span className="flex items-center justify-between">
            <span>净利率 {pct(kpi.net_margin_pct)}</span>
            {prevPnl && <span>上期 {moneyCompact(prevPnl.net_profit)}</span>}
          </span>
        }
      />
      <KpiCard
        label="订单数"
        value={num(kpi.orders)}
        delta={deltas.orders}
        deltaLabel="较上期"
        icon={ShoppingBag}
        tone="brand"
        spark={sparkOrders}
        hint="窗口内创建的订单数量（含后续退款单，退款单独在退款率中体现）"
        footer={`待处理 ${num(kpi.pending_orders)} 单`}
      />
      <KpiCard
        label="客单价 AOV"
        value={money(kpi.aov_usd)}
        delta={deltas.aov}
        deltaLabel="较上期"
        icon={ReceiptText}
        tone="neutral"
        spark={sparkAov}
        sparkColor="#0284c7"
        hint="营收 ÷ 订单数，用于观察结构变化（高价品占比提升会抬高 AOV）"
        footer={`在售 SKU ${num(kpi.live_products)}`}
      />
      <KpiCard
        label="退款率"
        value={pct(kpi.refund_rate_pct, 2)}
        delta={deltas.refund}
        deltaUnit="pp"
        deltaLabel="较上期"
        invert
        icon={Undo2}
        tone="warning"
        hint="退款金额 ÷ 营收。百分比类指标环比用「百分点（pp）」表示，不用百分比变化率以免误导"
        footer={pnl ? `退款金额 ${moneyCompact(pnl.refunds)}` : '退款金额暂缺'}
      />
      <KpiCard
        label="广告费占比"
        value={pct(kpi.ad_cost_ratio_pct, 2)}
        delta={deltas.ad}
        deltaUnit="pp"
        deltaLabel="较上期"
        invert
        icon={Megaphone}
        tone="danger"
        hint="广告花费 ÷ 营收。与 ACOS 不同，这里的分母是全店营收而非广告归因销售额"
        footer={pnl ? `广告花费 ${moneyCompact(pnl.ad_spend)}` : '广告花费暂缺'}
      />
    </div>
  )
}
