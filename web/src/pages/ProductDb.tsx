import * as React from 'react'
import { ChevronLeft, ChevronRight, Database, RefreshCw, Search } from 'lucide-react'
import { api } from '@/lib/api/endpoints'
import type { ProductDetail, ProductRow } from '@/lib/api/types'
import { useAsync, useDebounced, usePersistentState } from '@/lib/hooks'
import { PageHeader } from '@/components/layout/PageHeader'
import { Badge, Button, Chip, ErrorState, Input, Select, TableSkeleton } from '@/components/ui/primitives'
import { Drawer } from '@/components/ui/overlay'
import { ProductAvatar, StatusPill } from '@/components/domain'
import { money, num, pct } from '@/lib/format'
import { ProductDetailView } from './Products'

const PAGE_SIZES = [20, 50, 100]

/**
 * 商品数据库走服务端分页（limit/offset），
 * 和「商品列表」的区别是这里不做客户端排序，直接看全量台账。
 */
export default function ProductDb() {
  const [kw, setKw] = usePersistentState('pdb-kw', '')
  const [market, setMarket] = usePersistentState('pdb-market', '')
  const [status, setStatus] = usePersistentState('pdb-status', '')
  const [page, setPage] = usePersistentState('pdb-page', 1)
  const [size, setSize] = usePersistentState('pdb-size', 20)
  const q = useDebounced(kw, 300)

  const [detail, setDetail] = React.useState<ProductDetail | null>(null)
  const [detailLoading, setDetailLoading] = React.useState(false)

  const state = useAsync<{ total: number; items: ProductRow[] }>(
    () =>
      api.products({
        keyword: q,
        market: market || undefined,
        status: status || undefined,
        limit: size,
        offset: (page - 1) * size,
      }),
    [q, market, status, page, size],
  )

  React.useEffect(() => setPage(1), [q, market, status, size, setPage])

  const total = state.data?.total ?? 0
  const totalPages = Math.max(1, Math.ceil(total / size))
  const rows = state.data?.items ?? []

  const open = async (id: number) => {
    setDetailLoading(true)
    try {
      setDetail(await api.product(id))
    } finally {
      setDetailLoading(false)
    }
  }

  return (
    <>
      <PageHeader
        title="商品数据库"
        description="全量 SKU 台账，服务端分页（limit/offset）；支持按标题、SKU、品牌、品类关键词检索"
        actions={
          <Button variant="ghost" size="md" leftIcon={<RefreshCw className="h-3.5 w-3.5" />} onClick={state.reload}>
            刷新
          </Button>
        }
        meta={
          <>
            <Badge tone="neutral" dot>
              共 {num(total)} 条记录
            </Badge>
            <span className="text-2xs text-ink-muted">
              第 {page} / {totalPages} 页 · 每页 {size} 条
            </span>
          </>
        }
      />

      <div className="card overflow-hidden">
        <div className="flex flex-wrap items-center gap-2 border-b border-line px-4 py-2.5">
          <div className="relative w-[260px]">
            <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-muted" />
            <Input value={kw} onChange={(e) => setKw(e.target.value)} placeholder="标题 / SKU / 品牌 / 品类" className="h-8 pl-8 text-xs" />
          </div>
          <Select value={market} onChange={(e) => setMarket(e.target.value)} className="h-8 w-[110px] text-xs">
            <option value="">全部站点</option>
            {['US', 'DE', 'UK', 'JP'].map((m) => (
              <option key={m} value={m}>
                {m}
              </option>
            ))}
          </Select>
          <Select value={status} onChange={(e) => setStatus(e.target.value)} className="h-8 w-[110px] text-xs">
            <option value="">全部状态</option>
            <option value="live">在售</option>
            <option value="paused">已暂停</option>
            <option value="draft">草稿</option>
          </Select>
          <div className="ml-auto flex items-center gap-2">
            <Select value={String(size)} onChange={(e) => setSize(Number(e.target.value))} className="h-8 w-[92px] text-xs">
              {PAGE_SIZES.map((s) => (
                <option key={s} value={s}>
                  {s} 条/页
                </option>
              ))}
            </Select>
            <Button size="icon" variant="ghost" disabled={page <= 1} onClick={() => setPage((p) => Math.max(1, p - 1))} aria-label="上一页">
              <ChevronLeft className="h-3.5 w-3.5" />
            </Button>
            <span className="min-w-[48px] text-center text-2xs text-ink-soft">
              {page} / {totalPages}
            </span>
            <Button size="icon" variant="ghost" disabled={page >= totalPages} onClick={() => setPage((p) => Math.min(totalPages, p + 1))} aria-label="下一页">
              <ChevronRight className="h-3.5 w-3.5" />
            </Button>
          </div>
        </div>

        {state.loading && !state.data ? (
          <TableSkeleton cols={7} rows={8} />
        ) : state.error ? (
          <ErrorState error={state.error} onRetry={state.reload} />
        ) : rows.length === 0 ? (
          <div className="flex flex-col items-center justify-center py-16">
            <Database className="mb-2 h-6 w-6 text-ink-muted" />
            <p className="text-xs font-medium text-ink">没有匹配的 SKU</p>
            <p className="mt-1 text-2xs text-ink-muted">换个关键词，或清空站点与状态筛选</p>
          </div>
        ) : (
          <div className="overflow-auto">
            <table className="w-full border-collapse text-sm">
              <thead className="sticky top-0 z-10 bg-[#f4f6fa]">
                <tr className="border-b border-line-strong">
                  {['SKU', '标题', '品类', '站点', '售价', '成本', '毛利空间', '评分', '状态', '供应商'].map((h, i) => (
                    <th
                      key={h}
                      className={`whitespace-nowrap px-3 py-2 text-2xs font-semibold uppercase tracking-wide text-ink-soft ${
                        i >= 4 && i <= 7 ? 'text-right' : 'text-left'
                      }`}
                    >
                      {h}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.map((r, idx) => (
                  <tr
                    key={r.id}
                    onClick={() => open(r.id)}
                    className={`cursor-pointer border-b border-line transition-colors last:border-0 hover:bg-[#f5f8fd] ${
                      idx % 2 === 1 ? 'bg-[#fcfcfd]' : ''
                    }`}
                  >
                    <td className="whitespace-nowrap px-3 py-2 font-mono text-2xs text-ink">{r.sku}</td>
                    <td className="px-3 py-2">
                      <div className="flex items-center gap-2">
                        <ProductAvatar title={r.title} size={24} />
                        <div className="w-[186px] min-w-0">
                          <span className="block truncate text-xs text-ink-soft" title={r.title}>
                            {r.title}
                          </span>
                        </div>
                      </div>
                    </td>
                    <td className="whitespace-nowrap px-3 py-2 text-2xs text-ink-muted">{r.category}</td>
                    <td className="whitespace-nowrap px-3 py-2">
                      <Chip>{r.market}</Chip>
                    </td>
                    <td className="tnum whitespace-nowrap px-3 py-2 text-right text-xs text-ink">{money(r.price_usd)}</td>
                    <td className="tnum whitespace-nowrap px-3 py-2 text-right text-2xs text-ink-muted">{money(r.cost_usd)}</td>
                    <td className="tnum whitespace-nowrap px-3 py-2 text-right text-2xs text-ink-soft">
                      {pct(((r.price_usd - r.cost_usd) / r.price_usd) * 100)}
                    </td>
                    <td className="tnum whitespace-nowrap px-3 py-2 text-right text-2xs text-ink-soft">{r.rating.toFixed(2)}</td>
                    <td className="whitespace-nowrap px-3 py-2">
                      <StatusPill status={r.listing_status} />
                    </td>
                    <td className="px-3 py-2">
                      <span className="block w-[124px] truncate text-2xs text-ink-muted" title={r.supplier}>
                        {r.supplier}
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        <div className="flex items-center justify-between border-t border-line px-4 py-2.5">
          <span className="text-2xs text-ink-muted">
            第 {(page - 1) * size + 1}-{Math.min(page * size, total)} 条 · 共 {num(total)} 条
          </span>
          <div className="flex items-center gap-1">
            <Button size="sm" variant="ghost" disabled={page <= 1} onClick={() => setPage(1)}>
              首页
            </Button>
            <Button size="sm" variant="ghost" disabled={page <= 1} onClick={() => setPage((p) => Math.max(1, p - 1))}>
              上一页
            </Button>
            <Button size="sm" variant="ghost" disabled={page >= totalPages} onClick={() => setPage((p) => Math.min(totalPages, p + 1))}>
              下一页
            </Button>
            <Button size="sm" variant="ghost" disabled={page >= totalPages} onClick={() => setPage(totalPages)}>
              末页
            </Button>
          </div>
        </div>
      </div>

      <Drawer
        open={!!detail || detailLoading}
        onOpenChange={(v) => !v && setDetail(null)}
        title={detail?.product.title ?? '读取商品…'}
        description={detail ? `${detail.product.sku} · ${detail.product.market}` : undefined}
        width={680}
        footer={
          <Button variant="secondary" size="sm" onClick={() => setDetail(null)}>
            关闭
          </Button>
        }
      >
        {detail ? <ProductDetailView detail={detail} onRunListing={() => {}} /> : null}
      </Drawer>
    </>
  )
}
