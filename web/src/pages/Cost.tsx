import * as React from 'react'
import { RefreshCw, Search, Sliders } from 'lucide-react'
import { api } from '@/lib/api/endpoints'
import type { EconomicsRow, ProfitDetailResponse, UnitEconomics } from '@/lib/api/types'
import { useAsync, useDebounced } from '@/lib/hooks'
import { PageHeader, Section, StatStrip } from '@/components/layout/PageHeader'
import { Badge, Button, Chip, Field, Hint, Input, Select } from '@/components/ui/primitives'
import { MetricRow, ProductAvatar } from '@/components/domain'
import { money, moneyCompact, pct } from '@/lib/format'
import { CHART_COLORS } from '@/components/charts'
import { cn } from '@/lib/utils'

const COST_ITEMS: { key: keyof UnitEconomics; label: string; color: string }[] = [
  { key: 'cogs_usd', label: '采购成本', color: CHART_COLORS.brand },
  { key: 'head_freight_usd', label: '头程运费', color: CHART_COLORS.violet },
  { key: 'referral_fee_usd', label: '平台佣金', color: CHART_COLORS.sky },
  { key: 'fulfillment_usd', label: '履约费', color: CHART_COLORS.teal },
  { key: 'ad_cost_usd', label: '广告分摊', color: CHART_COLORS.amber },
  { key: 'return_loss_usd', label: '退货损失', color: CHART_COLORS.rose },
]

export default function Cost() {
  const [kw, setKw] = React.useState('')
  const q = useDebounced(kw, 250)
  const [productId, setProductId] = React.useState<number | null>(null)
  const [adRate, setAdRate] = React.useState(10)
  const [returnRate, setReturnRate] = React.useState(6)
  const [targetMargin, setTargetMargin] = React.useState(15)

  const rows = useAsync<EconomicsRow[]>(() => api.profitList({ limit: 120, sort_by: 'net_margin' }), [])
  const detail = useAsync<ProfitDetailResponse | null>(
    async () =>
      productId
        ? api.profit(productId, { ad_rate: adRate / 100, return_rate: returnRate / 100, target_margin: targetMargin / 100 })
        : Promise.resolve(null),
    [productId, adRate, returnRate, targetMargin],
  )

  const filtered = React.useMemo(() => {
    const all = rows.data ?? []
    if (!q.trim()) return all
    const k = q.trim().toUpperCase()
    return all.filter((r) => r.sku.toUpperCase().includes(k))
  }, [rows.data, kw])

  React.useEffect(() => {
    if (!productId && filtered.length) setProductId(filtered[0].product_id)
  }, [filtered, productId])

  const e = detail.data?.economics
  const sug = detail.data?.price_suggestion
  const items = React.useMemo(() => {
    if (!e) return []
    return COST_ITEMS.map((c) => ({
      ...c,
      value: Number(e[c.key] ?? 0),
    })).filter((c) => c.value > 0)
  }, [e])
  const totalCost = items.reduce((s, c) => s + c.value, 0)
  const price = e?.selling_price_usd ?? 0
  const netProfit = e?.net_profit_usd ?? 0
  const profitPct = price ? (netProfit / price) * 100 : 0

  return (
    <>
      <PageHeader
        title="成本分析"
        description="单件成本结构拆解与定价敏感性。费率可调，改动后实时重算（后端 /api/profit/{id}），不是前端估算"
        actions={
          <div className="flex items-center gap-2">
            <Badge tone="neutral">
              费率：广告 {adRate}% · 退货 {returnRate}%
            </Badge>
            <Button variant="ghost" size="md" leftIcon={<RefreshCw className="h-3.5 w-3.5" />} onClick={rows.reload}>
              刷新
            </Button>
          </div>
        }
      />

      <div className="grid grid-cols-1 gap-3 xl:grid-cols-12">
        <aside className="card flex h-[calc(100vh-200px)] min-h-[480px] flex-col overflow-hidden xl:col-span-3">
          <div className="border-b border-line p-2.5">
            <div className="relative">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-muted" />
              <Input value={kw} onChange={(e) => setKw(e.target.value)} placeholder="搜索 SKU" className="h-8 pl-8 text-xs" />
            </div>
            <p className="mt-1.5 text-2xs text-ink-muted">按净利率升序，最差的排在最前面</p>
          </div>
          <div className="flex-1 overflow-y-auto p-1.5">
            {filtered.map((r) => (
              <button
                key={r.product_id}
                onClick={() => setProductId(r.product_id)}
                className={cn(
                  'flex w-full items-center gap-2 rounded-md px-2 py-1.5 text-left transition-colors',
                  r.product_id === productId ? 'bg-brand-soft' : 'hover:bg-[#f7f8fa]',
                )}
              >
                <div className="min-w-0 flex-1">
                  <p className="font-mono text-2xs text-ink">{r.sku}</p>
                  <p className="text-2xs text-ink-muted">
                    {money(r.selling_price_usd)} · 净利 {money(r.net_profit_usd)}
                  </p>
                </div>
                <span
                  className={cn(
                    'tnum shrink-0 text-2xs font-medium',
                    r.net_margin_pct >= 15 ? 'text-success' : r.net_margin_pct >= 8 ? 'text-warning' : 'text-danger',
                  )}
                >
                  {pct(r.net_margin_pct)}
                </span>
              </button>
            ))}
          </div>
        </aside>

        <div className="flex flex-col gap-3 xl:col-span-9">
          <Section
            title="费率与目标"
            description="拖动后自动重算——广告费率影响净利，目标毛利影响建议售价"
            actions={<Chip className="font-sans">GET /api/profit/{'{id}'}</Chip>}
          >
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
              <Field label={`广告费率 ${adRate}%`} hint="按售价比例预提的广告分摊">
                <input
                  type="range"
                  min={0}
                  max={30}
                  value={adRate}
                  onChange={(ev) => setAdRate(Number(ev.target.value))}
                  className="w-full accent-[var(--brand)]"
                />
              </Field>
              <Field label={`退货率 ${returnRate}%`} hint="退货损失按售价 × 退货率预提">
                <input
                  type="range"
                  min={0}
                  max={25}
                  value={returnRate}
                  onChange={(ev) => setReturnRate(Number(ev.target.value))}
                  className="w-full accent-[var(--brand)]"
                />
              </Field>
              <Field label="目标净利率" hint="仅影响「建议售价」的测算">
                <Select value={String(targetMargin)} onChange={(ev) => setTargetMargin(Number(ev.target.value))} className="h-8 text-xs">
                  {[10, 15, 20, 25, 30, 35, 40].map((m) => (
                    <option key={m} value={m}>
                      {m}%
                    </option>
                  ))}
                </Select>
              </Field>
            </div>
          </Section>

          {!e ? (
            <div className="card py-20 text-center text-xs text-ink-muted">选择左侧商品查看成本结构</div>
          ) : (
            <>
              <StatStrip
                items={[
                  { label: '售价', value: money(price) },
                  { label: '单件总成本', value: money(totalCost) },
                  {
                    label: '单件净利',
                    value: money(netProfit),
                    tone: netProfit >= 0 ? 'positive' : 'negative',
                  },
                  { label: '净利率', value: pct(profitPct), tone: profitPct >= 15 ? 'positive' : 'negative' },
                  { label: '保本价', value: money(e.breakeven_price_usd ?? 0), hint: '净利为 0 的售价' },
                  { label: '价格底线', value: money(e.price_floor_usd ?? 0), hint: '后端给出的最低可接受价' },
                ]}
              />

              <Section
                title="成本结构"
                description="按占售价比从高到低排列，条带总长等于售价"
                bodyClassName="p-4"
                actions={<span className="text-2xs text-ink-muted">总成本 {money(totalCost)}</span>}
              >
                <div className="flex h-6 w-full overflow-hidden rounded-md bg-[#f1f2f5]">
                  {items.map((c) => (
                    <Hint key={c.key as string} content={`${c.label} ${money(c.value)} · 占售价 ${pct((c.value / price) * 100)}`}>
                      <div
                        className="h-full cursor-help transition-all"
                        style={{ width: `${(c.value / price) * 100}%`, background: c.color }}
                      />
                    </Hint>
                  ))}
                  {netProfit > 0 && (
                    <Hint content={`净利 ${money(netProfit)} · 占售价 ${pct(profitPct)}`}>
                      <div
                        className="h-full cursor-help"
                        style={{ width: `${(netProfit / price) * 100}%`, background: '#cdeee0' }}
                      />
                    </Hint>
                  )}
                </div>
                <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1.5">
                  {items.map((c) => (
                    <span key={c.key as string} className="flex items-center gap-1.5 text-2xs text-ink-soft">
                      <span className="h-2 w-2 rounded-sm" style={{ background: c.color }} />
                      {c.label} {pct((c.value / price) * 100)}
                    </span>
                  ))}
                  <span className="flex items-center gap-1.5 text-2xs text-ink-soft">
                    <span className="h-2 w-2 rounded-sm bg-[#cdeee0]" />
                    净利 {pct(profitPct)}
                  </span>
                </div>

                <div className="mt-3 grid grid-cols-1 gap-3 sm:grid-cols-2">
                  <div className="rounded-lg border border-line px-3 py-1">
                    {COST_ITEMS.map((c) => (
                      <MetricRow
                        key={c.key as string}
                        label={c.label}
                        value={money(Number(e[c.key] ?? 0))}
                        tone="muted"
                      />
                    ))}
                    <MetricRow label="合计成本" value={money(totalCost)} bold />
                  </div>
                  <div className="rounded-lg border border-line px-3 py-1">
                    <MetricRow label="售价" value={money(price)} />
                    <MetricRow label="净收入（含税口径）" value={money(e.net_revenue_usd)} tone="muted" />
                    <MetricRow
                      label="单件净利"
                      value={money(netProfit)}
                      bold
                      tone={netProfit >= 0 ? 'positive' : 'negative'}
                    />
                    <MetricRow label="投资回报 ROI" value={pct(e.roi_pct ?? 0)} tone="muted" />
                    <MetricRow label="保本广告费率" value={pct(e.breakeven_ad_rate_pct ?? 0)} tone="muted" />
                  </div>
                </div>
              </Section>

              {sug && (
                <Section
                  title="定价建议"
                  description={`目标净利率 ${pct(sug.target_margin_pct * 100)}，按当前费率结构反推售价`}
                  bodyClassName="p-4"
                >
                  <div className="flex flex-wrap items-end gap-6">
                    <div>
                      <p className="text-2xs text-ink-muted">当前售价</p>
                      <p className="tnum text-base font-semibold text-ink">{money(sug.current_price_usd)}</p>
                    </div>
                    <div>
                      <p className="text-2xs text-ink-muted">建议售价</p>
                      <p className="tnum text-base font-semibold text-brand">{money(sug.suggested_price_usd)}</p>
                    </div>
                    <div>
                      <p className="text-2xs text-ink-muted">差额</p>
                      <p className={`tnum text-base font-semibold ${sug.delta_usd >= 0 ? 'text-success' : 'text-danger'}`}>
                        {sug.delta_usd >= 0 ? '+' : ''}
                        {money(sug.delta_usd)}
                      </p>
                    </div>
                    <div>
                      <p className="text-2xs text-ink-muted">当前净利率</p>
                      <p className="tnum text-base font-semibold text-ink">{pct(sug.current_margin_pct * 100)}</p>
                    </div>
                  </div>
                  <p className="mt-3 rounded-lg bg-surface-muted px-3 py-2 text-2xs leading-5 text-ink-muted">
                    {sug.delta_usd > 0
                      ? `当前售价比目标净利率所需的售价低 ${money(sug.delta_usd)}，若市场可接受，建议至少提价到 ${money(sug.suggested_price_usd)}；直接提价有转化风险，可先用优惠券逐步测试。`
                      : `当前售价比目标净利率所需的高 ${money(Math.abs(sug.delta_usd))}，价格有下调空间，可用降价换销量或用广告加投拉排名。`}
                  </p>
                </Section>
              )}

              <p className="text-2xs leading-5 text-ink-muted">
                成本构成来自后端假设：平台佣金 {pct((e.assumptions?.commission_rate ?? 0) * 100)}、
                VAT {pct((e.assumptions?.vat_rate ?? 0) * 100)}、公告费率 {pct((e.assumptions?.ad_rate ?? 0) * 100)}、
                退货率 {pct((e.assumptions?.return_rate ?? 0) * 100)}、头程 ${e.assumptions?.head_freight_per_g ?? 0}/g。
                所有假设都写在 <code className="font-mono">app/services/profit.py</code>，可自行改。
              </p>
            </>
          )}
        </div>
      </div>
    </>
  )
}
