import * as React from 'react'
import { RefreshCw, Search, Users } from 'lucide-react'
import { api } from '@/lib/api/endpoints'
import type { Supplier, SupplierScore } from '@/lib/api/types'
import { useAsync, useDebounced, usePersistentState } from '@/lib/hooks'
import { PageHeader, Section, StatStrip } from '@/components/layout/PageHeader'
import { Badge, Button, Chip, Hint, Input, Progress, Select } from '@/components/ui/primitives'
import { Drawer } from '@/components/ui/overlay'
import { DataTable, type Column } from '@/components/ui/table'
import { LevelBar, MetricRow } from '@/components/domain'
import { money, num, pct } from '@/lib/format'
import { BarList, CHART_COLORS } from '@/components/charts'

export default function Suppliers() {
  const [kw, setKw] = usePersistentState('sup-kw', '')
  const [category, setCategory] = usePersistentState('sup-category', '')
  const [country, setCountry] = usePersistentState('sup-country', '')
  const q = useDebounced(kw, 250)
  const [active, setActive] = React.useState<Supplier | null>(null)

  const scores = useAsync<SupplierScore[]>(() => api.supplierScore(100), [])
  const pool = useAsync<Supplier[]>(() => api.suppliers(undefined, 200), [])

  const categories = React.useMemo(() => {
    const s = new Set<string>()
    ;(pool.data ?? []).forEach((x) => s.add(x.main_category))
    return [...s].sort()
  }, [pool.data])

  const countries = React.useMemo(() => {
    const s = new Set<string>()
    ;(pool.data ?? []).forEach((x) => s.add(x.country))
    return [...s].sort()
  }, [pool.data])

  const rows = React.useMemo(() => {
    let list = scores.data ?? []
    if (q.trim()) {
      const k = q.trim().toLowerCase()
      list = list.filter((s) => s.name.toLowerCase().includes(k) || s.city.toLowerCase().includes(k))
    }
    if (category) list = list.filter((s) => s.category === category || s.main_category === category)
    if (country) list = list.filter((s) => s.country === country)
    return list
  }, [scores.data, q, category, country])

  const stats = React.useMemo(() => {
    const all = rows
    const avg = (f: (s: SupplierScore) => number) => (all.length ? all.reduce((s, x) => s + f(x), 0) / all.length : 0)
    return {
      count: all.length,
      avgScore: avg((s) => s.score),
      avgOnTime: avg((s) => s.on_time_rate * 100),
      avgDefect: avg((s) => s.defect_rate * 100),
      avgLead: avg((s) => s.lead_time_days),
    }
  }, [rows])

  const compare = React.useMemo(() => {
    const list = [...rows].sort((a, b) => b.score - a.score).slice(0, 6)
    return list.map((s) => ({
      label: s.name,
      sublabel: `${s.city} · 交期 ${s.lead_time_days} 天`,
      value: s.score,
      hint: `单价指数 ${s.cost_index.toFixed(2)} · 准时率 ${pct(s.on_time_rate * 100)} · 次品率 ${pct(s.defect_rate * 100, 2)}`,
    }))
  }, [rows])

  const columns: Column<SupplierScore>[] = [
    {
      key: 'name',
      header: '供应商',
      width: 260,
      value: (s) => s.name,
      render: (s) => (
        <div>
          <p className="truncate text-xs font-medium text-ink">{s.name}</p>
          <p className="text-2xs text-ink-muted">
            {s.country} · {s.city} · {s.products} 个 SKU
          </p>
        </div>
      ),
    },
    {
      key: 'category',
      header: '主营品类',
      width: 110,
      value: (s) => s.category,
      render: (s) => <Chip className="font-sans">{s.category}</Chip>,
    },
    {
      key: 'score',
      header: '综合评分',
      width: 130,
      align: 'right',
      sortable: true,
      value: (s) => s.score,
      render: (s) => (
        <div className="flex items-center justify-end">
          <LevelBar value={s.score} max={100} tone={s.score >= 85 ? 'success' : s.score >= 70 ? 'brand' : 'warning'} label={s.score.toFixed(1)} />
        </div>
      ),
    },
    {
      key: 'cost_index',
      header: '成本指数',
      width: 90,
      align: 'right',
      sortable: true,
      value: (s) => s.cost_index,
      render: (s) => (
        <span className={`tnum text-2xs font-medium ${s.cost_index <= 0.95 ? 'text-success' : s.cost_index >= 1.05 ? 'text-danger' : 'text-ink-soft'}`}>
          {s.cost_index.toFixed(3)}
        </span>
      ),
    },
    {
      key: 'avg_product_cost_usd',
      header: '平均单价',
      width: 90,
      align: 'right',
      sortable: true,
      value: (s) => s.avg_product_cost_usd,
      render: (s) => <span className="tnum text-2xs">{money(s.avg_product_cost_usd)}</span>,
    },
    {
      key: 'lead_time_days',
      header: '交期',
      width: 76,
      align: 'right',
      sortable: true,
      value: (s) => s.lead_time_days,
      render: (s) => <span className="tnum text-2xs text-ink-soft">{s.lead_time_days} 天</span>,
    },
    {
      key: 'on_time_rate',
      header: '准时率',
      width: 96,
      align: 'right',
      sortable: true,
      value: (s) => s.on_time_rate,
      render: (s) => (
        <span className={`tnum text-2xs font-medium ${s.on_time_rate >= 0.9 ? 'text-success' : s.on_time_rate >= 0.8 ? 'text-warning' : 'text-danger'}`}>
          {pct(s.on_time_rate * 100)}
        </span>
      ),
    },
    {
      key: 'defect_rate',
      header: '次品率',
      width: 88,
      align: 'right',
      sortable: true,
      value: (s) => s.defect_rate,
      render: (s) => (
        <span className={`tnum text-2xs ${s.defect_rate <= 0.01 ? 'text-success' : s.defect_rate <= 0.03 ? 'text-warning' : 'text-danger'}`}>
          {pct(s.defect_rate * 100, 2)}
        </span>
      ),
    },
    {
      key: 'moq',
      header: '起订量',
      width: 76,
      align: 'right',
      sortable: true,
      value: (s) => s.moq,
      render: (s) => <span className="tnum text-2xs text-ink-muted">{num(s.moq)}</span>,
    },
    {
      key: 'rating',
      header: '评级',
      width: 70,
      align: 'right',
      sortable: true,
      value: (s) => s.rating,
      render: (s) => <span className="tnum text-2xs text-ink-soft">{s.rating.toFixed(2)}</span>,
    },
  ]

  return (
    <>
      <PageHeader
        title="供应商管理"
        description="综合评分由成本指数、准时率、次品率、评级与起订量加权得出（后端 /api/analytics/suppliers），成本指数越低越便宜"
        actions={
          <Button variant="ghost" size="md" leftIcon={<RefreshCw className="h-3.5 w-3.5" />} onClick={() => { scores.reload(); pool.reload() }}>
            刷新
          </Button>
        }
      />

      <StatStrip
        className="mb-3"
        items={[
          { label: '供应商', value: num(stats.count) },
          { label: '平均综合评分', value: stats.avgScore.toFixed(1) },
          { label: '平均准时率', value: pct(stats.avgOnTime), tone: stats.avgOnTime >= 90 ? 'positive' : 'warning' },
          { label: '平均次品率', value: pct(stats.avgDefect, 2) },
          { label: '平均交期', value: `${stats.avgLead.toFixed(0)} 天` },
        ]}
      />

      <div className="mb-3 grid grid-cols-1 gap-3 xl:grid-cols-12">
        <Section title="评分榜" description="当前筛选条件下的前 6 名" className="xl:col-span-7">
          {compare.length === 0 ? (
            <p className="py-14 text-center text-xs text-ink-muted">没有匹配的供应商</p>
          ) : (
            <BarList items={compare} color={CHART_COLORS.brand} valueFormatter={(v) => v.toFixed(1)} />
          )}
        </Section>
        <Section title="如何选供应商" description="比价不等于选最便宜的" className="xl:col-span-5" bodyClassName="p-4">
          <ul className="space-y-2 text-2xs leading-5 text-ink-soft">
            <li>
              <span className="font-medium text-ink">成本指数 ≤ 0.95</span>：报价低于同类均值，可优先询价；
              但要同时看次品率，便宜的次品率高反而拉高退货成本。
            </li>
            <li>
              <span className="font-medium text-ink">准时率 ≥ 90%</span>：低于 90% 会直接体现为断货与延迟发货，
              库存管理页的补货周期就是按供应商交期算的。
            </li>
            <li>
              <span className="font-medium text-ink">起订量</span>：新品验证阶段优先选低 MOQ（≤50）的供应商，避免压货。
            </li>
            <li>点任意一行可看该供应商的完整档案与同品类比价结果。</li>
          </ul>
        </Section>
      </div>

      <DataTable
        rows={rows}
        columns={columns}
        rowKey={(s) => String(s.supplier_id ?? s.id)}
        loading={scores.loading && !scores.data}
        error={scores.error}
        onRetry={scores.reload}
        onRowClick={(s) => setActive(s)}
        defaultPageSize={20}
        emptyTitle="没有匹配的供应商"
        toolbar={
          <div className="flex flex-1 flex-wrap items-center gap-2">
            <div className="relative w-[220px]">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-muted" />
              <Input value={kw} onChange={(e) => setKw(e.target.value)} placeholder="搜索供应商 / 城市" className="h-8 pl-8 text-xs" />
            </div>
            <Select value={category} onChange={(e) => setCategory(e.target.value)} className="h-8 w-[140px] text-xs">
              <option value="">全部品类</option>
              {categories.map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </Select>
            <Select value={country} onChange={(e) => setCountry(e.target.value)} className="h-8 w-[120px] text-xs">
              <option value="">全部国家</option>
              {countries.map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </Select>
          </div>
        }
        footnote={`共 ${rows.length} 家供应商 · 评分来源 /api/analytics/suppliers`}
      />

      <Drawer
        open={!!active}
        onOpenChange={(v) => !v && setActive(null)}
        title={active?.name ?? ''}
        description={active ? `${active.country} · ${active.city} · ${active.main_category}` : undefined}
        width={560}
        footer={
          <Button variant="secondary" size="sm" onClick={() => setActive(null)}>
            关闭
          </Button>
        }
      >
        {active && <SupplierDetail supplier={active} />}
      </Drawer>
    </>
  )
}

function SupplierDetail({ supplier }: { supplier: Supplier }) {
  const compare = useAsync<Supplier[]>(() => api.compareSuppliers(supplier.main_category, 100), [supplier.main_category])
  const peers = compare.data ?? []

  return (
    <div className="space-y-4 p-5">
      <div className="grid grid-cols-2 gap-2">
        {[
          { label: '评级', value: supplier.rating.toFixed(2) },
          { label: '交期', value: `${supplier.lead_time_days} 天` },
          { label: '起订量', value: `${num(supplier.moq)} 件` },
          { label: '成本指数', value: supplier.cost_index.toFixed(3) },
        ].map((it) => (
          <div key={it.label} className="rounded-lg bg-surface-muted px-3 py-2">
            <p className="text-2xs text-ink-muted">{it.label}</p>
            <p className="tnum mt-0.5 text-sm font-semibold text-ink">{it.value}</p>
          </div>
        ))}
      </div>

      <Section title="交付与质量" bodyClassName="px-3 py-1" noBorder>
        <MetricRow label="准时率" value={pct(supplier.on_time_rate * 100)} tone={supplier.on_time_rate >= 0.9 ? 'positive' : 'negative'} />
        <MetricRow label="次品率" value={pct(supplier.defect_rate * 100, 2)} tone={supplier.defect_rate <= 0.01 ? 'positive' : 'negative'} />
        <MetricRow label="在供 SKU" value={`${supplier.products} 个`} />
        <MetricRow label="付款方式" value={supplier.payment_terms} />
      </Section>

      <div>
        <div className="mb-1.5 flex items-center justify-between">
          <p className="text-xs font-semibold text-ink">准时率</p>
          <span className="tnum text-2xs text-ink-muted">{pct(supplier.on_time_rate * 100)}</span>
        </div>
        <Progress
          value={supplier.on_time_rate * 100}
          tone={supplier.on_time_rate >= 0.9 ? 'success' : supplier.on_time_rate >= 0.8 ? 'warning' : 'danger'}
        />
        <div className="mt-1 flex justify-between text-2xs text-ink-muted">
          <span>0%</span>
          <span>准入线 80%</span>
          <span>100%</span>
        </div>
      </div>

      <Section
        title={`同品类比价（${supplier.main_category}）`}
        description="来自 /api/suppliers/compare，按 100 件口径比价"
        bodyClassName="p-0"
        noBorder
      >
        {compare.loading ? (
          <p className="px-3 py-6 text-center text-2xs text-ink-muted">比价中…</p>
        ) : peers.length === 0 ? (
          <p className="px-3 py-6 text-center text-2xs text-ink-muted">该品类没有可比供应商</p>
        ) : (
          <div className="max-h-[240px] overflow-y-auto">
            <table className="w-full text-2xs">
              <thead className="sticky top-0 bg-surface-muted">
                <tr>
                  {['供应商', '成本指数', '交期', '起订量', '准时率'].map((h, i) => (
                    <th key={h} className={`px-3 py-1.5 font-semibold text-ink-muted ${i ? 'text-right' : 'text-left'}`}>
                      {h}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {peers.slice(0, 12).map((p) => (
                  <tr key={p.id} className={p.id === supplier.id ? 'bg-brand-soft/50' : 'border-t border-line'}>
                    <td className="px-3 py-1.5">
                      <span className="truncate text-ink">{p.name}</span>
                      {p.id === supplier.id && <Badge tone="brand">当前</Badge>}
                    </td>
                    <td className="tnum px-3 py-1.5 text-right text-ink-soft">{p.cost_index.toFixed(3)}</td>
                    <td className="tnum px-3 py-1.5 text-right text-ink-soft">{p.lead_time_days} 天</td>
                    <td className="tnum px-3 py-1.5 text-right text-ink-muted">{num(p.moq)}</td>
                    <td className="tnum px-3 py-1.5 text-right text-ink-soft">{pct(p.on_time_rate * 100)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Section>

      <Hint content="比价结果只比较报价系数与交付指标，不含账期、包装、验货成本等软性条件">
        <p className="cursor-help rounded-lg border border-dashed border-line px-3 py-2 text-2xs leading-4 text-ink-muted">
          想算落地成本？到「采购管理」用具体数量跑一次采购测算，会把起订量与总成本一起算进去。
        </p>
      </Hint>
    </div>
  )
}
