/** Dashboard 与各业务页共用的派生计算：全部基于接口真实返回，不做占位数据 */
import type {
  AdRow, DailyPoint, InventoryAlert, OrderStats, Pnl, ProductPerformance,
} from './api/types'

export type TrendMode = 'day' | 'week' | 'month'

export interface TrendPoint {
  label: string
  revenue: number
  orders: number
  aov: number
  /** 完整区间说明，用于 tooltip */
  range: string
}

const parseDate = (s: string) => new Date(`${s.slice(0, 10)}T00:00:00`)
const md = (d: Date) => `${d.getMonth() + 1}/${d.getDate()}`

function weekStart(d: Date) {
  const x = new Date(d)
  const day = (x.getDay() + 6) % 7 // 周一为一周起点
  x.setDate(x.getDate() - day)
  return x
}

/**
 * 把日粒度序列聚合成日/周/月。
 * daily 由 /api/overview 返回（最多 180 天），这里只做聚合，不补数据点。
 */
export function bucketedSeries(daily: DailyPoint[], mode: TrendMode): TrendPoint[] {
  if (!daily.length) return []
  const rows = daily.map((d) => {
    const date = parseDate(d.date)
    return { date, revenue: d.revenue_usd, orders: d.orders }
  })

  if (mode === 'day') {
    return rows.slice(-30).map((r) => ({
      label: md(r.date),
      range: r.date.toISOString().slice(0, 10),
      revenue: r.revenue,
      orders: r.orders,
      aov: r.orders ? r.revenue / r.orders : 0,
    }))
  }

  if (mode === 'week') {
    const map = new Map<string, { start: Date; end: Date; revenue: number; orders: number }>()
    rows.forEach((r) => {
      const s = weekStart(r.date)
      const key = s.toISOString().slice(0, 10)
      const cur = map.get(key)
      if (cur) {
        cur.revenue += r.revenue
        cur.orders += r.orders
        if (r.date > cur.end) cur.end = r.date
      } else {
        map.set(key, { start: s, end: r.date, revenue: r.revenue, orders: r.orders })
      }
    })
    return [...map.entries()]
      .sort(([a], [b]) => a.localeCompare(b))
      .slice(-12)
      .map(([, v]) => ({
        label: md(v.start),
        range: `${md(v.start)} - ${md(v.end)}`,
        revenue: Math.round(v.revenue * 100) / 100,
        orders: v.orders,
        aov: v.orders ? v.revenue / v.orders : 0,
      }))
  }

  const map = new Map<string, { revenue: number; orders: number }>()
  rows.forEach((r) => {
    const key = `${r.date.getFullYear()}-${r.date.getMonth() + 1}`
    const cur = map.get(key) ?? { revenue: 0, orders: 0 }
    cur.revenue += r.revenue
    cur.orders += r.orders
    map.set(key, cur)
  })
  return [...map.entries()]
    .sort(([a], [b]) => {
      const [ya, ma] = a.split('-').map(Number)
      const [yb, mb] = b.split('-').map(Number)
      return ya * 12 + ma - (yb * 12 + mb)
    })
    .slice(-6)
    .map(([k, v]) => {
      const [y, m] = k.split('-').map(Number)
      return {
        label: `${m}月`,
        range: `${y} 年 ${m} 月`,
        revenue: Math.round(v.revenue * 100) / 100,
        orders: v.orders,
        aov: v.orders ? v.revenue / v.orders : 0,
      }
    })
}

/** 变化率；上一期为 0 时返回 null，避免出现 Infinity */
export function changePct(cur: number, prev: number): number | null {
  if (!prev) return null
  return ((cur - prev) / Math.abs(prev)) * 100
}

/** 差值（百分点），用于退款率、广告占比这类本身就是百分比的指标 */
export function changePoint(cur: number, prev: number): number | null {
  if (prev == null || Number.isNaN(prev)) return null
  return cur - prev
}

export interface Formula {
  cur: number
  prev: number
}

/** 从两个 PnL 区间算出可直接展示的环比口径 */
export function pnlDeltas(cur: Pnl | null, prev: Pnl | null) {
  if (!cur) return { revenue: null, profit: null, orders: null, aov: null, refund: null, ad: null }
  const p = prev
  return {
    revenue: p ? changePct(cur.revenue, p.revenue) : null,
    profit: p ? changePct(cur.net_profit, p.net_profit) : null,
    orders: p ? changePct(cur.orders, p.orders) : null,
    aov: p ? changePct(cur.aov_usd, p.aov_usd) : null,
    refund: p ? changePoint(cur.refund_rate_pct, p.refund_rate_pct) : null,
    ad: p ? changePoint(cur.ad_cost_ratio_pct, p.ad_cost_ratio_pct) : null,
  }
}

/* ------------------------------------------------------------------ AI 建议 */

export type InsightLevel = 'high' | 'medium' | 'low'

export interface Insight {
  id: string
  level: InsightLevel
  title: string
  reason: string
  action: string
  metric?: string
  path: string
  /** 判断依据的量化阈值，帮助使用者复核结论 */
  rule: string
}

export interface InsightInput {
  alerts: InventoryAlert[]
  ads: AdRow[]
  products: ProductPerformance[]
  pnl: Pnl | null
  prevPnl: Pnl | null
  orders: OrderStats | null
}

const shortTitle = (t: string, n = 34) => (t.length > n ? `${t.slice(0, n)}…` : t)

/**
 * 经营建议由本地规则引擎产出（阈值全部写死在下方，可复核），
 * 不调用大模型；需要深挖时跳转 AI 助手交给 Agent。
 */
export function buildInsights({ alerts, ads, products, pnl, prevPnl, orders }: InsightInput): Insight[] {
  const out: Insight[] = []

  const critical = alerts.filter((a) => a.level === '断货')
  const warning = alerts.filter((a) => a.level === '低库存')
  if (critical.length) {
    const worst = [...critical].sort((a, b) => a.days_of_cover - b.days_of_cover)[0]
    out.push({
      id: 'inv-critical',
      level: 'high',
      title: `${critical.length} 个 SKU 库存低于安全线`,
      reason: `最紧急的 ${worst.sku} 仅剩 ${worst.days_of_cover.toFixed(1)} 天可售（现有 ${worst.on_hand} 件、在途 ${worst.inbound} 件），供应商 ${worst.supplier} 的交期为 ${worst.lead_time_days} 天，已覆盖不了销售速度。`,
      action: `立即向 ${worst.supplier} 追加下单，数量参考 ${worst.action || '补货建议'}；同时评估是否临时提高售价或暂停广告以延缓断货。`,
      metric: `缺口约 ${Math.max(0, Math.ceil(worst.daily_velocity * worst.lead_time_days) - worst.on_hand - worst.inbound)} 件`,
      path: '/inventory',
      rule: 'on_hand <= 0 判定为断货（后端 inventory_alerts）',
    })
  } else if (warning.length) {
    out.push({
      id: 'inv-warning',
      level: 'medium',
      title: `${warning.length} 个 SKU 可售天数偏低`,
      reason: `这些 SKU 的可售天数已进入补货窗口，但尚未断货，其中 ${warning[0].sku} 剩 ${warning[0].days_of_cover.toFixed(1)} 天。`,
      action: '按补货点批量生成采购计划，避免逐单空运推高头程成本。',
      path: '/inventory',
      rule: '可售天数 < 供应商补货周期 lead_time_days 判定为低库存',
    })
  }

  const overstock = alerts.filter((a) => a.level === '积压')
  if (overstock.length) {
    const value = overstock.reduce((s, a) => s + a.inventory_value_usd, 0)
    out.push({
      id: 'inv-overstock',
      level: 'low',
      title: `${overstock.length} 个 SKU 库存积压`,
      reason: `合计占用资金 $${value.toLocaleString('en-US', { maximumFractionDigits: 0 })}，周转天数高于目标区间，仓储费与资金占用双重损耗。`,
      action: '用捆绑销售或限时折扣清理，同时暂停对应 SKU 的补货。',
      metric: `占用 $${value.toLocaleString('en-US', { maximumFractionDigits: 0 })}`,
      path: '/inventory',
      rule: '可售天数 > 120 天判定为积压',
    })
  }

  if (pnl && prevPnl) {
    const diff = pnl.refund_rate_pct - prevPnl.refund_rate_pct
    if (diff >= 1) {
      out.push({
        id: 'refund-up',
        level: 'high',
        title: `退款率上升 ${diff.toFixed(1)} 个百分点`,
        reason: `本期退款率 ${pnl.refund_rate_pct.toFixed(2)}%，上期 ${prevPnl.refund_rate_pct.toFixed(2)}%，退款金额 $${pnl.refunds.toLocaleString('en-US', { maximumFractionDigits: 0 })}，退款成本已开始侵蚀净利。`,
        action: '按退款原因分层处理：质量/破损类先查供应商批次，描述不符类先改 Listing 尺寸与材质说明。',
        metric: `退款 $${pnl.refunds.toLocaleString('en-US', { maximumFractionDigits: 0 })}`,
        path: '/after-sales',
        rule: '本期退款率 - 上期退款率 ≥ 1pp',
      })
    }
    if (pnl.net_margin_pct < prevPnl.net_margin_pct - 2) {
      out.push({
        id: 'margin-down',
        level: 'medium',
        title: '净利率环比下滑',
        reason: `净利率从 ${prevPnl.net_margin_pct.toFixed(2)}% 降至 ${pnl.net_margin_pct.toFixed(2)}%，毛利端变化不大，说明费用端（佣金、履约、广告、税费）在放大。`,
        action: '到财务中心逐项核对费用结构，优先压履约与头程。',
        metric: `净利率 ${pnl.net_margin_pct.toFixed(2)}%`,
        path: '/finance',
        rule: '本期净利率低于上期 2pp 以上',
      })
    }
  }

  const badAds = ads.filter((a) => a.spend > 0 && a.acos_pct > 35)
  if (badAds.length) {
    const waste = badAds.reduce((s, a) => s + a.spend, 0)
    const worst = [...badAds].sort((a, b) => b.acos_pct - a.acos_pct)[0]
    out.push({
      id: 'ads-acos',
      level: 'medium',
      title: `${badAds.length} 个广告活动 ACOS 超 35%`,
      reason: `最高的是「${shortTitle(worst.name, 20)}」，ACOS ${worst.acos_pct.toFixed(1)}%、ROAS ${worst.roas.toFixed(2)}，该类活动共花费 $${waste.toLocaleString('en-US', { maximumFractionDigits: 0 })}。`,
      action: '下调高出价词、否定无效搜索词，把预算挪给 ROAS 高于 4 的活动。',
      metric: `可优化花费 $${waste.toLocaleString('en-US', { maximumFractionDigits: 0 })}`,
      path: '/ads',
      rule: 'spend > 0 且 acos_pct > 35 判定为低效活动',
    })
  }

  const losers = products.filter((p) => p.gross_margin_pct < 30 && p.revenue_usd > 0)
  if (losers.length) {
    const worst = [...losers].sort((a, b) => a.gross_margin_pct - b.gross_margin_pct)[0]
    out.push({
      id: 'product-margin',
      level: 'medium',
      title: `${losers.length} 个在售商品毛利率低于 30%`,
      reason: `最低的是 ${worst.sku}（毛利率 ${worst.gross_margin_pct.toFixed(1)}%），已售 ${worst.units} 件、营收 $${worst.revenue_usd.toLocaleString('en-US', { maximumFractionDigits: 0 })}。`,
      action: '先用利润分析跑目标毛利定价，再决定涨价、换供应商还是清仓。',
      metric: `${worst.sku} · ${worst.gross_margin_pct.toFixed(1)}%`,
      path: '/profit',
      rule: 'gross_margin_pct < 30 且 revenue_usd > 0',
    })
  }

  if (orders && orders.delay_rate_pct >= 8) {
    out.push({
      id: 'delay',
      level: 'medium',
      title: `物流延迟率 ${orders.delay_rate_pct.toFixed(2)}%`,
      reason: `${orders.delayed_shipments} 笔发货延迟（共 ${orders.shipments} 笔），延迟会直接拉低店铺绩效并推高退款。`,
      action: '到物流管理对比各承运商延迟率，把高延迟线路的订单切到备用渠道。',
      metric: `${orders.delayed_shipments} 笔延迟`,
      path: '/logistics',
      rule: 'delay_rate_pct ≥ 8',
    })
  }

  const stars = [...products].sort((a, b) => b.gross_profit_usd - a.gross_profit_usd)
  if (stars.length && pnl) {
    const top = stars[0]
    const share = pnl.net_profit > 0 ? (top.gross_profit_usd / pnl.net_profit) * 100 : 0
    if (share > 0) {
      out.push({
        id: 'top-product',
        level: 'low',
        title: `${top.sku} 是本期利润主力`,
        reason: `${top.title} 贡献毛利 $${top.gross_profit_usd.toLocaleString('en-US', { maximumFractionDigits: 0 })}，相当于本期净利的 ${share.toFixed(0)}%，毛利 ${top.gross_margin_pct.toFixed(1)}%。`,
        action: '优先保这类的库存与广告位，并复制其卖点做变体或捆绑。',
        metric: `毛利 $${top.gross_profit_usd.toLocaleString('en-US', { maximumFractionDigits: 0 })}`,
        path: '/products',
        rule: '按 gross_profit_usd 排序取第一名',
      })
    }
  }

  const rank: Record<InsightLevel, number> = { high: 0, medium: 1, low: 2 }
  return out.sort((a, b) => rank[a.level] - rank[b.level]).slice(0, 5)
}

/** 广告整体投放效率：单个活动之和，避免各卡片口径不一致 */
export function adSummary(ads: AdRow[]) {
  const spend = ads.reduce((s, a) => s + a.spend, 0)
  const sales = ads.reduce((s, a) => s + a.attributed_sales, 0)
  const clicks = ads.reduce((s, a) => s + a.clicks, 0)
  const impressions = ads.reduce((s, a) => s + a.impressions, 0)
  const orders = ads.reduce((s, a) => s + a.attributed_orders, 0)
  return {
    spend,
    sales,
    clicks,
    impressions,
    orders,
    roas: spend > 0 ? sales / spend : 0,
    acos: sales > 0 ? (spend / sales) * 100 : 0,
    ctr: impressions > 0 ? (clicks / impressions) * 100 : 0,
    cvr: clicks > 0 ? (orders / clicks) * 100 : 0,
  }
}
