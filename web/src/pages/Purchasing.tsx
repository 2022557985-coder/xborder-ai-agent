import * as React from 'react'
import { Calculator, PackageCheck, RefreshCw } from 'lucide-react'
import { api } from '@/lib/api/endpoints'
import type { InventoryAlert, SupplierAdvice } from '@/lib/api/types'
import { useAsync } from '@/lib/hooks'
import { PageHeader, Section, StatStrip } from '@/components/layout/PageHeader'
import { Badge, Button, Hint, Input, Progress } from '@/components/ui/primitives'
import { useToast } from '@/components/ui/overlay'
import { ProductAvatar, StatusPill } from '@/components/domain'
import { money, moneyCompact, num, pct } from '@/lib/format'

interface PlanRow {
  alert: InventoryAlert
  qty: number
  selected: boolean
  advice?: SupplierAdvice
  loading?: boolean
  error?: string
}

/** 建议采购量：覆盖「补货周期 + 30 天安全库存」所需的量，减去现有与在途 */
const suggestQty = (a: InventoryAlert) =>
  Math.max(0, Math.ceil(a.daily_velocity * (a.lead_time_days + 30) - a.on_hand - a.inbound))

export default function Purchasing() {
  const toast = useToast()
  const list = useAsync<InventoryAlert[]>(() => api.inventoryAlerts(200), [])
  const [rows, setRows] = React.useState<PlanRow[]>([])
  const [measuring, setMeasuring] = React.useState(false)

  React.useEffect(() => {
    const shortages = (list.data ?? []).filter((a) => a.level !== '积压')
    setRows(
      shortages.map((a) => ({
        alert: a,
        qty: suggestQty(a),
        selected: true,
      })),
    )
  }, [list.data])

  const patch = (id: number, p: Partial<PlanRow>) =>
    setRows((prev) => prev.map((r) => (r.alert.product_id === id ? { ...r, ...p } : r)))

  const measure = async (row: PlanRow) => {
    patch(row.alert.product_id, { loading: true, error: undefined })
    try {
      const adv = await api.supplierAdvice(row.alert.product_id, Math.max(row.qty, row.alert.reorder_point))
      patch(row.alert.product_id, { advice: adv, loading: false })
    } catch (e) {
      patch(row.alert.product_id, { loading: false, error: e instanceof Error ? e.message : '测算失败' })
    }
  }

  const measureSelected = async () => {
    const targets = rows.filter((r) => r.selected && !r.advice)
    if (!targets.length) {
      toast.info('无需重复测算', '选中项都已拿到报价')
      return
    }
    setMeasuring(true)
    for (const r of targets.slice(0, 10)) {
      // 串行，避免一次打满后端；每项都是本地查询，速度很快
      // eslint-disable-next-line no-await-in-loop
      await measure(r)
    }
    setMeasuring(false)
    toast.success('测算完成', `已更新 ${Math.min(targets.length, 10)} 项报价`)
  }

  const selected = rows.filter((r) => r.selected)
  const measured = selected.filter((r) => r.advice)
  const totalSpend = measured.reduce((s, r) => s + (r.advice?.primary.unit_cost_usd ?? 0) * r.qty, 0)
  const totalQty = selected.reduce((s, r) => s + r.qty, 0)
  const totalUnits = measured.reduce((s, r) => s + r.qty, 0)

  return (
    <>
      <PageHeader
        title="采购管理"
        description="把库存预警转成可执行的采购计划：建议量 = 日均销量 ×（补货周期 + 30 天安全库存）− 现有 − 在途；报价来自供应商比价"
        actions={
          <div className="flex items-center gap-2">
            <Button variant="ghost" size="md" leftIcon={<RefreshCw className="h-3.5 w-3.5" />} onClick={list.reload}>
              刷新
            </Button>
            <Button variant="primary" size="md" loading={measuring} leftIcon={<Calculator className="h-3.5 w-3.5" />} onClick={measureSelected}>
              测算选中项
            </Button>
          </div>
        }
      />

      <StatStrip
        className="mb-3"
        items={[
          { label: '需补货 SKU', value: num(rows.length) },
          { label: '已勾选', value: num(selected.length) },
          { label: '合计采购件数', value: num(totalQty) },
          {
            label: '已测算支出',
            value: totalSpend ? moneyCompact(totalSpend) : '—',
            hint: measured.length ? `覆盖 ${num(totalUnits)} 件` : '勾选后点「测算选中项」',
          },
          {
            label: '未测算',
            value: num(selected.length - measured.length),
            tone: selected.length - measured.length > 0 ? 'warning' : 'default',
          },
        ]}
      />

      <Section
        title="采购计划"
        description="数量可手工调整；调整后重新测算会按新数量重算总成本与起订量是否满足"
        bodyClassName="p-0"
        actions={<Badge tone="neutral">{rows.length} 行</Badge>}
      >
        {list.loading && !list.data ? (
          <p className="px-4 py-10 text-center text-xs text-ink-muted">读取库存预警…</p>
        ) : rows.length === 0 ? (
          <div className="flex flex-col items-center justify-center py-14">
            <PackageCheck className="mb-2 h-6 w-6 text-success" />
            <p className="text-xs font-medium text-ink">当前没有需要补货的 SKU</p>
            <p className="mt-1 text-2xs text-ink-muted">断货与低库存都为零，可以暂缓下单</p>
          </div>
        ) : (
          <div className="overflow-auto">
            <table className="w-full text-sm">
              <thead className="bg-surface-muted">
                <tr className="border-b border-line">
                  <th className="w-9 px-3 py-2">
                    <input
                      type="checkbox"
                      checked={selected.length === rows.length && rows.length > 0}
                      onChange={(e) => setRows((prev) => prev.map((r) => ({ ...r, selected: e.target.checked })))}
                      className="accent-[var(--brand)]"
                      aria-label="全选"
                    />
                  </th>
                  {['商品', '分级', '现有/在途', '日均销量', '建议采购量', '首选单价', '预计总成本', '起订量', ''].map((h, i) => (
                    <th
                      key={h}
                      className={`whitespace-nowrap px-3 py-2 text-2xs font-semibold uppercase tracking-wide text-ink-muted ${
                        i >= 5 && i <= 7 ? 'text-right' : 'text-left'
                      }`}
                    >
                      {h}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.alert.product_id} className="border-b border-line last:border-0 hover:bg-[#fafbfc]">
                    <td className="px-3 py-2.5">
                      <input
                        type="checkbox"
                        checked={r.selected}
                        onChange={(e) => patch(r.alert.product_id, { selected: e.target.checked })}
                        className="accent-[var(--brand)]"
                        aria-label={`选择 ${r.alert.sku}`}
                      />
                    </td>
                    <td className="max-w-[280px] px-3 py-2.5">
                      <div className="flex items-center gap-2">
                        <ProductAvatar title={r.alert.title} size={26} />
                        <div className="min-w-0">
                          <p className="truncate text-xs text-ink" title={r.alert.title}>
                            {r.alert.title}
                          </p>
                          <p className="font-mono text-2xs text-ink-muted">
                            {r.alert.sku} · {r.alert.market} · {r.alert.supplier}
                          </p>
                        </div>
                      </div>
                    </td>
                    <td className="px-3 py-2.5">
                      <StatusPill status={r.alert.level} />
                    </td>
                    <td className="tnum px-3 py-2.5 text-2xs text-ink-soft">
                      {num(r.alert.on_hand)} / {num(r.alert.inbound)}
                      <p className="text-2xs text-ink-muted">可售 {r.alert.days_of_cover} 天</p>
                    </td>
                    <td className="tnum px-3 py-2.5 text-2xs text-ink-soft">
                      {r.alert.daily_velocity.toFixed(2)}
                      <p className="text-2xs text-ink-muted">交期 {r.alert.lead_time_days} 天</p>
                    </td>
                    <td className="px-3 py-2.5">
                      <div className="flex items-center gap-1.5">
                        <Input
                          type="number"
                          min={1}
                          value={r.qty}
                          onChange={(e) => patch(r.alert.product_id, { qty: Math.max(1, Number(e.target.value) || 1), advice: undefined })}
                          className="h-7 w-[80px] text-xs"
                        />
                        <span className="text-2xs text-ink-muted">件</span>
                      </div>
                    </td>
                    <td className="tnum px-3 py-2.5 text-right text-2xs">
                      {r.loading ? (
                        <span className="text-ink-muted">测算中…</span>
                      ) : r.advice ? (
                        <span className="font-medium text-ink">{money(r.advice.primary.unit_cost_usd)}</span>
                      ) : r.error ? (
                        <span className="text-danger">失败</span>
                      ) : (
                        <span className="text-ink-muted">未测算</span>
                      )}
                    </td>
                    <td className="tnum px-3 py-2.5 text-right text-xs font-medium text-ink">
                      {r.advice ? money(r.advice.primary.unit_cost_usd * r.qty) : '—'}
                    </td>
                    <td className="px-3 py-2.5 text-right">
                      {r.advice ? (
                        r.advice.primary.moq_ok ? (
                          <Badge tone="success">满足</Badge>
                        ) : (
                          <Hint content={`该供应商起订量 ${r.advice.primary.moq} 件，当前 ${r.qty} 件不满足`}>
                            <Badge tone="warning">不足</Badge>
                          </Hint>
                        )
                      ) : (
                        <span className="text-2xs text-ink-muted">—</span>
                      )}
                    </td>
                    <td className="px-3 py-2.5 text-right">
                      <Button size="sm" variant="ghost" disabled={r.loading} onClick={() => measure(r)}>
                        {r.advice ? '重算' : '测算'}
                      </Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Section>

      {selected.length > 0 && (
        <div className="mt-3 grid grid-cols-1 gap-3 xl:grid-cols-12">
          <Section title="采购测算汇总" description="只统计已测算项，未测算项不计入金额" className="xl:col-span-5" bodyClassName="p-4">
            <div className="space-y-2">
              <div className="flex items-baseline justify-between">
                <span className="text-xs text-ink-muted">预计支出</span>
                <span className="tnum text-lg font-semibold text-ink">{money(totalSpend)}</span>
              </div>
              <div className="flex items-baseline justify-between text-2xs">
                <span className="text-ink-muted">覆盖件数</span>
                <span className="tnum text-ink-soft">{num(totalUnits)} 件</span>
              </div>
              <div className="flex items-baseline justify-between text-2xs">
                <span className="text-ink-muted">已测算 / 已勾选</span>
                <span className="tnum text-ink-soft">
                  {measured.length} / {selected.length}
                </span>
              </div>
              <Progress value={selected.length ? (measured.length / selected.length) * 100 : 0} tone="brand" />
              <p className="pt-1 text-2xs leading-4 text-ink-muted">
                采购付款属于存货资产，不计入损益；它会体现在现金流与库存金额，等商品卖出后才进 COGS。
              </p>
            </div>
          </Section>

          <Section title="测算明细" description="按供应商汇总" className="xl:col-span-7" bodyClassName="p-0">
            {measured.length === 0 ? (
              <p className="px-4 py-10 text-center text-xs text-ink-muted">还没有测算结果</p>
            ) : (
              <div className="divide-y divide-line">
                {measured.map((r) => (
                  <div key={r.alert.product_id} className="flex items-center gap-3 px-4 py-2.5">
                    <span className="w-[92px] shrink-0 font-mono text-2xs text-ink">{r.alert.sku}</span>
                    <span className="min-w-0 flex-1 truncate text-2xs text-ink-soft">
                      {r.advice?.primary.name}
                      <span className="ml-1 text-ink-muted">
                        · 交期 {r.advice?.primary.lead_time_days} 天 · 准时率 {pct((r.advice?.primary.on_time_rate ?? 0) * 100)}
                      </span>
                    </span>
                    <span className="tnum shrink-0 text-2xs text-ink-muted">{num(r.qty)} 件</span>
                    <span className="tnum w-[92px] shrink-0 text-right text-xs font-medium text-ink">
                      {money((r.advice?.primary.unit_cost_usd ?? 0) * r.qty)}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </Section>
        </div>
      )}

      <p className="mt-3 rounded-lg border border-dashed border-line px-3.5 py-2.5 text-2xs leading-5 text-ink-muted">
        采购建议基于供应商报价系数、准时率、次品率与起订量的加权评分，
        <span className="font-medium text-ink"> 不构成实际下单</span>。
        本系统未接入供应商 EDI / 平台采购单接口，请在线下确认价格后再执行。
      </p>
    </>
  )
}
