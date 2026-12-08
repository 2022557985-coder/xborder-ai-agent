import * as React from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { ExternalLink, RefreshCw, Search, Store } from 'lucide-react'
import { api } from '@/lib/api/endpoints'
import { ApiError } from '@/lib/api/client'
import type { ProductDetail, ProductRow, UnitEconomics } from '@/lib/api/types'
import { useAsync, useDebounced, usePersistentState } from '@/lib/hooks'
import { PageHeader, Section, StatStrip } from '@/components/layout/PageHeader'
import { Badge, Button, Input, Segmented, Select } from '@/components/ui/primitives'
import { ConfirmDialog, Drawer, useToast } from '@/components/ui/overlay'
import { DataTable, type Column } from '@/components/ui/table'
import { MetricRow, ProductAvatar, StatusPill } from '@/components/domain'
import { money, moneyCompact, num, pct } from '@/lib/format'

const STATUS_OPTIONS = [
  { value: '', label: '全部状态' },
  { value: 'live', label: '在售' },
  { value: 'paused', label: '已暂停' },
  { value: 'draft', label: '草稿' },
]

export default function Products() {
  const navigate = useNavigate()
  const toast = useToast()
  const [params, setParams] = useSearchParams()
  const [kw, setKw] = usePersistentState('prod-kw', '')
  const [market, setMarket] = usePersistentState('prod-market', '')
  const [status, setStatus] = usePersistentState('prod-status', '')
  const [category, setCategory] = usePersistentState('prod-category', '')
  const q = useDebounced(kw, 250)

  const [detail, setDetail] = React.useState<ProductDetail | null>(null)
  const [detailLoading, setDetailLoading] = React.useState(false)
  const [publishTarget, setPublishTarget] = React.useState<{ id: number; status: string; title: string } | null>(null)
  const [publishing, setPublishing] = React.useState(false)

  const list = useAsync<{ total: number; items: ProductRow[] }>(
    () => api.products({ keyword: q, market: market || undefined, status: status || undefined, category: category || undefined, limit: 200 }),
    [q, market, status, category],
  )

  const rows = list.data?.items ?? []

  const categories = React.useMemo(() => {
    const set = new Set<string>()
    rows.forEach((r) => set.add(r.category))
    return [...set].sort()
  }, [rows])

  const stats = React.useMemo(
    () => ({
      total: list.data?.total ?? 0,
      live: rows.filter((r) => r.listing_status === 'live').length,
      avgPrice: rows.length ? rows.reduce((s, r) => s + r.price_usd, 0) / rows.length : 0,
      avgMargin: rows.length
        ? rows.reduce((s, r) => s + ((r.price_usd - r.cost_usd) / r.price_usd) * 100, 0) / rows.length
        : 0,
      avgRating: rows.length ? rows.reduce((s, r) => s + r.rating, 0) / rows.length : 0,
    }),
    [list.data, rows],
  )

  const fetchDetail = async (id: number) => {
    setDetailLoading(true)
    try {
      setDetail(await api.product(id))
    } catch {
      setDetail(null)
    } finally {
      setDetailLoading(false)
    }
  }

  /** 点击行/详情按钮：只改 URL，由下面的 effect 负责取数（保证地址栏可分享、可回退） */
  const openDetail = (id: number) => {
    setParams((prev) => {
      const next = new URLSearchParams(prev)
      next.set('focus', String(id))
      return next
    })
  }

  // 跟随 ?focus= 变化取数：从别的页面点 SKU 跳过来、或在本页换一个商品都能生效。
  // 用 ref 记住已加载的 id，避免 setParams 改动引起的重复请求。
  const focusParam = params.get('focus')
  const loadedFocus = React.useRef<string | null>(null)
  React.useEffect(() => {
    if (!focusParam) {
      loadedFocus.current = null
      return
    }
    if (loadedFocus.current === focusParam) return
    const id = Number(focusParam)
    if (!Number.isFinite(id) || id <= 0) return
    loadedFocus.current = focusParam
    void fetchDetail(id)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [focusParam])

  const closeDetail = () => {
    setDetail(null)
    setParams((prev) => {
      const next = new URLSearchParams(prev)
      next.delete('focus')
      return next
    })
  }

  const doPublish = async () => {
    if (!publishTarget) return
    setPublishing(true)
    try {
      const r = await api.publish(publishTarget.id, publishTarget.status)
      toast.success(
        r.unchanged ? '状态未变化' : '状态已更新',
        `${r.sku} ${r.from_status || '未上架'} → ${r.status}（${r.publish_mode}）`,
      )
      setPublishTarget(null)
      list.reload()
      if (detail) setDetail(await api.product(detail.product.id))
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) {
        const issues = (e.payload as { issues?: { item: string; msg: string }[] } | null)?.issues ?? []
        // 关掉确认框：阻塞原因已经在 toast 里，留着弹窗只会挡住商品详情
        setPublishTarget(null)
        toast.error(
          '上架被拒绝',
          issues.length ? issues.map((i) => `${i.item}：${i.msg}`).join('；') : e.friendly,
        )
      } else {
        toast.error('操作失败', e instanceof Error ? e.message : String(e))
      }
    } finally {
      setPublishing(false)
    }
  }

  const columns: Column<ProductRow>[] = [
    {
      key: 'title',
      header: '商品',
      width: 320,
      value: (r) => r.title,
      render: (r) => (
        <div className="flex items-center gap-2.5">
          <ProductAvatar title={r.title} size={32} />
          <div className="w-[184px] min-w-0">
            <p className="truncate text-xs font-medium text-ink" title={r.title}>
              {r.title}
            </p>
            <p className="truncate font-mono text-2xs text-ink-muted">
              {r.sku} · {r.brand}
            </p>
          </div>
        </div>
      ),
    },
    { key: 'category', header: '品类', width: 88, value: (r) => r.category, render: (r) => <span className="whitespace-nowrap text-2xs text-ink-soft">{r.category}</span> },
    { key: 'market', header: '站点', width: 60, render: (r) => <Badge tone="neutral">{r.market}</Badge> },
    {
      key: 'price_usd',
      header: '售价',
      width: 84,
      align: 'right',
      sortable: true,
      value: (r) => r.price_usd,
      render: (r) => <span className="text-xs font-medium text-ink">{money(r.price_usd)}</span>,
    },
    {
      key: 'cost_usd',
      header: '成本',
      width: 76,
      align: 'right',
      sortable: true,
      value: (r) => r.cost_usd,
      render: (r) => <span className="text-2xs text-ink-muted">{money(r.cost_usd)}</span>,
    },
    {
      key: 'margin',
      header: '毛利空间',
      width: 88,
      align: 'right',
      sortable: true,
      value: (r) => ((r.price_usd - r.cost_usd) / r.price_usd) * 100,
      render: (r) => {
        const m = ((r.price_usd - r.cost_usd) / r.price_usd) * 100
        return (
          <span className={`tnum text-2xs font-medium ${m < 40 ? 'text-warning' : 'text-success'}`}>
            {pct(m)}
          </span>
        )
      },
    },
    {
      key: 'rating',
      header: '评分',
      width: 104,
      align: 'right',
      sortable: true,
      value: (r) => r.rating,
      render: (r) => (
        <span className="tnum whitespace-nowrap text-2xs">
          {r.rating.toFixed(2)}
          <span className="text-ink-muted"> · {num(r.review_count)}</span>
        </span>
      ),
    },
    { key: 'listing_status', header: '状态', width: 84, value: (r) => r.listing_status, render: (r) => <StatusPill status={r.listing_status} /> },
    {
      key: 'supplier',
      header: '供应商',
      width: 134,
      value: (r) => r.supplier,
      render: (r) => (
        <span className="block w-[124px] truncate text-2xs text-ink-muted" title={r.supplier}>
          {r.supplier}
        </span>
      ),
    },
    {
      key: 'ops',
      header: '',
      width: 104,
      align: 'right',
      render: (r) => (
        <div className="flex items-center justify-end gap-1" onClick={(e) => e.stopPropagation()}>
          <Button size="sm" variant="ghost" className="whitespace-nowrap" onClick={() => openDetail(r.id)}>
            详情
          </Button>
          <Button
            size="sm"
            variant="ghost"
            className="whitespace-nowrap"
            onClick={() => setPublishTarget({ id: r.id, status: r.listing_status === 'live' ? 'paused' : 'live', title: r.title })}
          >
            {r.listing_status === 'live' ? '下架' : '上架'}
          </Button>
        </div>
      ),
    },
  ]

  return (
    <>
      <PageHeader
        title="商品列表"
        description="SKU 台账与利润空间；毛利空间 =（售价 − 采购成本）÷ 售价，未扣佣金与物流，完整口径见利润分析"
        actions={
          <div className="flex items-center gap-2">
            <Button variant="ghost" size="md" leftIcon={<RefreshCw className="h-3.5 w-3.5" />} onClick={list.reload}>
              刷新
            </Button>
            <Button variant="secondary" size="md" leftIcon={<Store className="h-3.5 w-3.5" />} onClick={() => navigate('/publishing')}>
              发布管理
            </Button>
          </div>
        }
      />

      <StatStrip
        className="mb-3"
        items={[
          { label: '筛选结果', value: num(stats.total), hint: '接口返回 total' },
          { label: '在售', value: num(stats.live), tone: 'positive' },
          { label: '平均售价', value: money(stats.avgPrice) },
          { label: '平均毛利空间', value: pct(stats.avgMargin) },
          { label: '平均评分', value: stats.avgRating.toFixed(2) },
        ]}
      />

      <DataTable
        rows={rows}
        columns={columns}
        rowKey={(r) => String(r.id)}
        loading={list.loading && !list.data}
        error={list.error}
        onRetry={list.reload}
        onRowClick={(r) => openDetail(r.id)}
        defaultPageSize={20}
        emptyTitle="没有匹配的商品"
        emptyDescription="调整关键词、品类、站点或状态筛选"
        toolbar={
          <div className="flex flex-1 flex-wrap items-center gap-2">
            <div className="relative w-[240px]">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-muted" />
              <Input value={kw} onChange={(e) => setKw(e.target.value)} placeholder="搜索标题 / SKU / 品牌" className="h-8 pl-8 text-xs" />
            </div>
            <Select value={category} onChange={(e) => setCategory(e.target.value)} className="h-8 w-[140px] text-xs">
              <option value="">全部品类</option>
              {categories.map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </Select>
            <Select value={market} onChange={(e) => setMarket(e.target.value)} className="h-8 w-[110px] text-xs">
              <option value="">全部站点</option>
              {['US', 'DE', 'UK', 'JP'].map((m) => (
                <option key={m} value={m}>
                  {m}
                </option>
              ))}
            </Select>
            <Segmented options={STATUS_OPTIONS} value={status} onChange={setStatus} size="sm" />
          </div>
        }
        footnote={`共 ${rows.length} 行（本次最多取 200 行，完整分页见商品数据库）`}
      />

      <Drawer
        open={!!detail || detailLoading}
        onOpenChange={(v) => !v && closeDetail()}
        title={detail ? detail.product.title : '读取商品…'}
        description={detail ? `${detail.product.sku} · ${detail.product.market} · ${detail.product.category}` : undefined}
        width={680}
        footer={
          detail && (
            <>
              <Button variant="secondary" size="sm" onClick={() => navigate(`/listing?product=${detail.product.id}`)}>
                去优化 Listing
              </Button>
              <Button
                variant="primary"
                size="sm"
                onClick={() =>
                  setPublishTarget({
                    id: detail.product.id,
                    status: detail.product.listing_status === 'live' ? 'paused' : 'live',
                    title: detail.product.title,
                  })
                }
              >
                {detail.product.listing_status === 'live' ? '下架商品' : '上架商品'}
              </Button>
            </>
          )
        }
      >
        {detail ? <ProductDetailView detail={detail} onRunListing={() => navigate(`/listing?product=${detail.product.id}`)} /> : null}
      </Drawer>

      <ConfirmDialog
        open={!!publishTarget}
        onOpenChange={(v) => !v && setPublishTarget(null)}
        title={publishTarget?.status === 'live' ? '确认上架？' : '确认下架？'}
        description={
          <span>
            商品：{publishTarget?.title}
            <br />
            本次操作<strong className="text-ink"> 只修改本地 listing_status 字段 </strong>，
            不会调用 Amazon 生产接口（返回 publish_mode=SIMULATED）。接入 SP-API 后才会真正推送。
          </span>
        }
        confirmText={publishTarget?.status === 'live' ? '确认上架' : '确认下架'}
        loading={publishing}
        onConfirm={doPublish}
      />
    </>
  )
}

export function ProductDetailView({
  detail,
  onRunListing,
}: {
  detail: ProductDetail
  onRunListing: () => void
}) {
  const p = detail.product
  const e: UnitEconomics = detail.economics
  return (
    <div className="space-y-4 p-5">
      <div className="flex items-start gap-3">
        <ProductAvatar title={p.title} size={44} />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-1.5">
            <StatusPill status={p.listing_status} />
            <Badge tone="neutral">{p.market}</Badge>
            <Badge tone="neutral">{p.category}</Badge>
            <Badge tone="neutral">评分 {p.rating.toFixed(2)}</Badge>
            <Badge tone="neutral">{num(p.review_count)} 条评论</Badge>
          </div>
          <p className="mt-1 text-xs leading-5 text-ink-soft">{p.title}</p>
        </div>
      </div>

      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        {[
          { label: '售价', value: money(e.selling_price_usd) },
          { label: '采购成本', value: money(e.purchase_cost_usd) },
          { label: '净利 / 件', value: money(e.net_profit_usd ?? 0) },
          { label: '净利率', value: pct(e.net_margin_pct ?? 0) },
        ].map((it) => (
          <div key={it.label} className="rounded-lg bg-surface-muted px-3 py-2">
            <p className="text-2xs text-ink-muted">{it.label}</p>
            <p className="tnum mt-0.5 text-sm font-semibold text-ink">{it.value}</p>
          </div>
        ))}
      </div>

      <Section title="单件成本拆解" description="按 USD 口径，来自 /api/profit/{id}" bodyClassName="px-3 py-1" noBorder>
        <MetricRow label="毛收入" value={money(e.gross_revenue_usd)} />
        <MetricRow label="VAT / 税费" value={`-${money(e.vat_usd)}`} indent tone="muted" />
        <MetricRow label="净收入" value={money(e.net_revenue_usd)} />
        <MetricRow label="采购成本 COGS" value={`-${money(e.cogs_usd)}`} indent tone="muted" />
        <MetricRow label="头程运费" value={`-${money(e.head_freight_usd)}`} indent tone="muted" />
        <MetricRow label="平台佣金" value={`-${money(e.referral_fee_usd)}`} indent tone="muted" />
        <MetricRow label="履约费" value={`-${money(e.fulfillment_usd)}`} indent tone="muted" />
        {e.ad_cost_usd != null && <MetricRow label="广告分摊" value={`-${money(e.ad_cost_usd)}`} indent tone="muted" />}
        {e.return_loss_usd != null && <MetricRow label="退货损失" value={`-${money(e.return_loss_usd)}`} indent tone="muted" />}
        <MetricRow
          label="单件净利"
          value={money(e.net_profit_usd ?? 0)}
          bold
          tone={(e.net_profit_usd ?? 0) >= 0 ? 'positive' : 'negative'}
        />
      </Section>

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <Section title="库存" bodyClassName="px-3 py-1" noBorder>
          {/* 后端没有库存记录时返回 null（新品/未入仓），此前直接取 on_hand 会把整页打崩 */}
          {detail.inventory ? (
            <>
              <MetricRow label="现有" value={`${num(detail.inventory.on_hand)} 件`} />
              <MetricRow label="在途" value={`${num(detail.inventory.inbound)} 件`} />
              <MetricRow label="再订货点" value={`${num(detail.inventory.reorder_point)} 件`} />
            </>
          ) : (
            <p className="py-2 text-2xs text-ink-muted">暂无库存记录（未入仓或尚未同步），到「库存管理」建档后可在这里看到</p>
          )}
          <MetricRow label="累计销量" value={`${num(detail.units_sold)} 件`} />
        </Section>
        <Section title="供应商" bodyClassName="px-3 py-1" noBorder>
          {detail.supplier ? (
            <>
              <MetricRow label="名称" value={detail.supplier.name} />
              <MetricRow label="产地" value={`${detail.supplier.country} · ${detail.supplier.city}`} />
              <MetricRow label="交期" value={`${detail.supplier.lead_time_days} 天`} />
              <MetricRow label="起订量" value={`${num(detail.supplier.moq)} 件`} />
              <MetricRow label="准时率" value={pct(detail.supplier.on_time_rate * 100)} />
            </>
          ) : (
            <p className="py-2 text-2xs text-ink-muted">未绑定供应商，到「供应商管理」关联后这里会显示交期、起订量与准时率</p>
          )}
        </Section>
      </div>

      <Section title={`竞品（${detail.competitors.length}）`} description="同品类在售竞品的价格与排名" bodyClassName="p-0" noBorder>
        {detail.competitors.length === 0 ? (
          <p className="px-4 py-6 text-center text-2xs text-ink-muted">暂无竞品数据</p>
        ) : (
          <div className="max-h-[200px] overflow-y-auto">
            <table className="w-full text-2xs">
              <thead className="sticky top-0 bg-surface-muted">
                <tr>
                  {['ASIN', '价格', '评分', '评论', 'BSR'].map((h, i) => (
                    <th key={h} className={`px-3 py-1.5 font-semibold text-ink-muted ${i ? 'text-right' : 'text-left'}`}>
                      {h}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {detail.competitors.map((c) => (
                  <tr key={c.asin} className="border-t border-line">
                    <td className="px-3 py-1.5 font-mono text-ink">
                      {c.asin}
                      {c.price_usd < p.price_usd && <span className="ml-1.5 text-2xs text-danger">低于我们</span>}
                    </td>
                    <td className="tnum px-3 py-1.5 text-right text-ink-soft">{money(c.price_usd)}</td>
                    <td className="tnum px-3 py-1.5 text-right text-ink-soft">{c.rating.toFixed(1)}</td>
                    <td className="tnum px-3 py-1.5 text-right text-ink-muted">{num(c.review_count)}</td>
                    <td className="tnum px-3 py-1.5 text-right text-ink-muted">{num(c.bsr)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Section>

      <Section title={`用户评价（${detail.reviews.length}）`} description="按情感标签着色，便于快速定位差评原因" bodyClassName="p-0" noBorder>
        {detail.reviews.length === 0 ? (
          <p className="px-4 py-6 text-center text-2xs text-ink-muted">暂无评价数据</p>
        ) : (
          <div className="max-h-[260px] divide-y divide-line overflow-y-auto">
            {detail.reviews.map((r, i) => (
              <div key={i} className="px-4 py-2">
                <div className="flex items-center justify-between gap-2">
                  <span className="truncate text-2xs font-medium text-ink">{r.title}</span>
                  <span className="flex shrink-0 items-center gap-1.5">
                    <Badge tone={r.sentiment === 'negative' ? 'danger' : r.sentiment === 'positive' ? 'success' : 'neutral'}>
                      {r.rating.toFixed(1)} 星
                    </Badge>
                    <span className="text-2xs text-ink-muted">{r.date?.slice(0, 10)}</span>
                  </span>
                </div>
                <p className="mt-0.5 line-clamp-2 text-2xs leading-4 text-ink-muted">{r.body}</p>
              </div>
            ))}
          </div>
        )}
      </Section>

      <Button variant="soft" size="md" className="w-full" leftIcon={<ExternalLink className="h-3.5 w-3.5" />} onClick={onRunListing}>
        用 AI 重新生成标题 / 卖点 / 关键词
      </Button>
      <p className="text-center text-2xs text-ink-muted">
        累计销量 {num(detail.units_sold)} 件
        {detail.inventory ? ` · 库存金额 ${moneyCompact(detail.inventory.on_hand * p.cost_usd)}` : ' · 暂无库存记录'}
      </p>
    </div>
  )
}
