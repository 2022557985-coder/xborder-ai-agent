import * as React from 'react'
import { AlertTriangle, CheckCircle2, RefreshCw, Search, Store } from 'lucide-react'
import { api } from '@/lib/api/endpoints'
import { ApiError } from '@/lib/api/client'
import type { ListingCheck, ListingIssue, ProductRow, PublishEventRow } from '@/lib/api/types'
import { useAsync, useDebounced, usePersistentState } from '@/lib/hooks'
import { PageHeader, StatStrip } from '@/components/layout/PageHeader'
import { Badge, Button, Input, Segmented, Select } from '@/components/ui/primitives'
import { ConfirmDialog, Drawer, useToast } from '@/components/ui/overlay'
import { DataTable, type Column } from '@/components/ui/table'
import { ProductAvatar, StatusPill } from '@/components/domain'
import { money, num } from '@/lib/format'
import { cn } from '@/lib/utils'

type CheckState = 'idle' | 'loading' | 'pass' | 'blocked'

export default function Publishing() {
  const toast = useToast()
  const [kw, setKw] = usePersistentState('pub-kw', '')
  const [status, setStatus] = usePersistentState('pub-status', '')
  const q = useDebounced(kw, 250)
  const [checks, setChecks] = React.useState<Record<number, { state: CheckState; data?: ListingCheck }>>({})
  const [drawerProduct, setDrawerProduct] = React.useState<ProductRow | null>(null)
  const [history, setHistory] = React.useState<PublishEventRow[]>([])
  const [target, setTarget] = React.useState<{ row: ProductRow; status: string } | null>(null)
  const [submitting, setSubmitting] = React.useState(false)

  const list = useAsync<{ total: number; items: ProductRow[] }>(
    () => api.products({ keyword: q, status: status || undefined, limit: 100 }),
    [q, status],
  )

  const rows = list.data?.items ?? []
  const stats = React.useMemo(() => {
    const checked = Object.values(checks).filter((c) => c.state === 'pass' || c.state === 'blocked')
    return {
      total: list.data?.total ?? 0,
      live: rows.filter((r) => r.listing_status === 'live').length,
      paused: rows.filter((r) => r.listing_status === 'paused').length,
      draft: rows.filter((r) => r.listing_status === 'draft').length,
      checked: checked.length,
      blocked: checked.filter((c) => c.state === 'blocked').length,
    }
  }, [list.data, rows, checks])

  const runCheck = async (row: ProductRow, openDrawer = false) => {
    setChecks((prev) => ({ ...prev, [row.id]: { state: 'loading', data: prev[row.id]?.data } }))
    if (openDrawer) setDrawerProduct(row)
    try {
      const data = await api.listingCheck(row.id)
      setChecks((prev) => ({ ...prev, [row.id]: { state: data.can_publish ? 'pass' : 'blocked', data } }))
    } catch {
      setChecks((prev) => ({ ...prev, [row.id]: { state: 'idle' } }))
      toast.error('检查失败', `商品 ${row.sku} 的检查接口未返回结果`)
    }
  }

  const doPublish = async () => {
    if (!target) return
    setSubmitting(true)
    try {
      const r = await api.publish(target.row.id, target.status)
      toast.success(
        r.unchanged ? '状态未变化' : '状态已更新',
        `${r.sku} ${r.from_status || '未上架'} → ${r.status}，已写入发布审计${r.warnings ? `；${r.warnings} 条提醒未阻断` : ''}`,
      )
      setTarget(null)
      if (drawerProduct) void runCheck(drawerProduct)
      loadHistory(target.row.id)
      list.reload()
    } catch (e) {
      // 后端闸门：有 error 级阻塞项时返回 409 + 阻塞清单
      if (e instanceof ApiError && e.status === 409) {
        const p = e.payload as { issues?: ListingIssue[] } | null
        const errs = p?.issues ?? []
        toast.error(
          '上架被拒绝',
          errs.length ? errs.map((i) => `${i.item}：${i.msg}`).join('；') : e.friendly,
        )
        runCheck(target.row)
      } else {
        toast.error('操作失败', e instanceof Error ? e.message : String(e))
      }
    } finally {
      setSubmitting(false)
    }
  }

  const loadHistory = React.useCallback(async (productId: number) => {
    try {
      setHistory(await api.publishHistory(productId, 10))
    } catch {
      setHistory([])
    }
  }, [])

  React.useEffect(() => {
    if (drawerProduct) {
      void loadHistory(drawerProduct.id)
      // 打开抽屉时顺手跑一次检查，别让人对着「未检查」猜
      if (!checks[drawerProduct.id] || checks[drawerProduct.id].state === 'idle') {
        void runCheck(drawerProduct)
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [drawerProduct?.id])

  const columns: Column<ProductRow>[] = [
    {
      key: 'title',
      header: '商品',
      width: 320,
      value: (r) => r.title,
      render: (r) => (
        <div className="flex items-center gap-2.5">
          <ProductAvatar title={r.title} size={30} />
          <div className="min-w-0">
            <p className="truncate text-xs font-medium text-ink" title={r.title}>
              {r.title}
            </p>
            <p className="font-mono text-2xs text-ink-muted">
              {r.sku} · {r.market} · {money(r.price_usd)}
            </p>
          </div>
        </div>
      ),
    },
    { key: 'listing_status', header: '上架状态', width: 100, value: (r) => r.listing_status, render: (r) => <StatusPill status={r.listing_status} /> },
    {
      key: 'check',
      header: '资料检查',
      width: 160,
      render: (r) => {
        const c = checks[r.id]
        if (!c || c.state === 'idle') return <span className="text-2xs text-ink-muted">未检查</span>
        if (c.state === 'loading') return <span className="text-2xs text-ink-muted">检查中…</span>
        return (
          <span className="flex items-center gap-1.5">
            {c.state === 'pass' ? (
              <Badge tone="success" dot>
                通过
              </Badge>
            ) : (
              <Badge tone="danger" dot>
                {c.data?.issues.filter((i) => i.level === 'error').length ?? 0} 个阻塞项
              </Badge>
            )}
          </span>
        )
      },
    },
    {
      key: 'category',
      header: '品类',
      width: 100,
      value: (r) => r.category,
      render: (r) => <span className="text-2xs text-ink-muted">{r.category}</span>,
    },
    {
      key: 'supplier',
      header: '供应商',
      width: 150,
      value: (r) => r.supplier,
      render: (r) => <span className="truncate text-2xs text-ink-muted">{r.supplier}</span>,
    },
    {
      key: 'ops',
      header: '操作',
      width: 200,
      align: 'right',
      render: (r) => {
        const c = checks[r.id]
        return (
          <div className="flex items-center justify-end gap-1" onClick={(e) => e.stopPropagation()}>
            <Button size="sm" variant="ghost" onClick={() => runCheck(r, true)}>
              检查
            </Button>
            <Button
              size="sm"
              variant={r.listing_status === 'live' ? 'ghost' : 'soft'}
              className={cn(r.listing_status === 'live' && 'text-danger')}
              disabled={c?.state === 'blocked' && r.listing_status !== 'live'}
              onClick={() => setTarget({ row: r, status: r.listing_status === 'live' ? 'paused' : 'live' })}
            >
              {r.listing_status === 'live' ? '下架' : '上架'}
            </Button>
          </div>
        )
      },
    },
  ]

  const drawerCheck = drawerProduct ? checks[drawerProduct.id] : undefined

  return (
    <>
      <PageHeader
        title="商品发布管理"
        description="发布前必须先过资料检查：标题、卖点、图片、关键词缺一项就判为阻塞。当前所有发布动作只改本地状态（SIMULATED）"
        actions={
          <div className="flex items-center gap-2">
            <Button variant="ghost" size="md" leftIcon={<RefreshCw className="h-3.5 w-3.5" />} onClick={list.reload}>
              刷新
            </Button>
            <Button
              variant="secondary"
              size="md"
              leftIcon={<Store className="h-3.5 w-3.5" />}
              onClick={async () => {
                const pending = rows.filter((r) => !checks[r.id] || checks[r.id].state === 'idle')
                for (const r of pending.slice(0, 10)) {
                  await runCheck(r)
                }
                if (pending.length > 10) toast.info('仅检查了前 10 个', `还有 ${pending.length - 10} 个未检查`)
                else if (pending.length) toast.success('检查完成', `本次检查 ${pending.length} 个商品`)
              }}
            >
              批量检查本页
            </Button>
          </div>
        }
      />

      <StatStrip
        className="mb-3"
        items={[
          { label: '筛选结果', value: num(stats.total) },
          { label: '在售', value: num(stats.live), tone: 'positive' },
          { label: '已暂停', value: num(stats.paused), tone: 'warning' },
          { label: '草稿', value: num(stats.draft) },
          { label: '本次已检查', value: num(stats.checked), hint: '仅统计当前会话' },
          { label: '不可上架', value: num(stats.blocked), tone: stats.blocked ? 'negative' : 'default' },
        ]}
      />

      <DataTable
        rows={rows}
        columns={columns}
        rowKey={(r) => String(r.id)}
        loading={list.loading && !list.data}
        error={list.error}
        onRetry={list.reload}
        onRowClick={(r) => runCheck(r, true)}
        defaultPageSize={20}
        emptyTitle="没有匹配的商品"
        toolbar={
          <>
            <div className="relative w-[240px]">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-muted" />
              <Input value={kw} onChange={(e) => setKw(e.target.value)} placeholder="搜索商品 / SKU" className="h-8 pl-8 text-xs" />
            </div>
            <Segmented
              options={[
                { value: '', label: '全部' },
                { value: 'live', label: '在售' },
                { value: 'paused', label: '已暂停' },
                { value: 'draft', label: '草稿' },
              ]}
              value={status}
              onChange={setStatus}
              size="sm"
            />
            <Select value="" onChange={() => {}} className="hidden" />
          </>
        }
        footnote={`共 ${rows.length} 个商品（接口上限 100 条）· 检查状态只保存在当前会话`}
      />

      <Drawer
        open={!!drawerProduct}
        onOpenChange={(v) => !v && setDrawerProduct(null)}
        title={drawerProduct ? `发布检查 · ${drawerProduct.sku}` : ''}
        description={drawerProduct?.title}
        width={560}
        footer={
          drawerProduct && (
            <>
              <Button variant="secondary" size="sm" onClick={() => setDrawerProduct(null)}>
                关闭
              </Button>
              <Button
                variant="primary"
                size="sm"
                disabled={drawerCheck?.state === 'blocked' && drawerProduct.listing_status !== 'live'}
                onClick={() =>
                  setTarget({ row: drawerProduct, status: drawerProduct.listing_status === 'live' ? 'paused' : 'live' })
                }
              >
                {drawerProduct.listing_status === 'live' ? '下架商品' : '发布上架'}
              </Button>
            </>
          )
        }
      >
        {drawerProduct && (
          <div className="space-y-4 p-5">
            <div className="flex items-center gap-2">
              <StatusPill status={drawerProduct.listing_status} />
              <Badge tone="neutral">{drawerProduct.market}</Badge>
              <Badge tone="neutral">{drawerProduct.category}</Badge>
            </div>

            {drawerCheck?.state === 'loading' ? (
              <p className="text-xs text-ink-muted">正在检查上架资料…</p>
            ) : drawerCheck?.data ? (
              <>
                <div
                  className={cn(
                    'flex items-start gap-2 rounded-lg px-3 py-2.5',
                    drawerCheck.data.can_publish ? 'bg-success-soft' : 'bg-danger-soft',
                  )}
                >
                  {drawerCheck.data.can_publish ? (
                    <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-success" />
                  ) : (
                    <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-danger" />
                  )}
                  <div>
                    <p className={cn('text-xs font-semibold', drawerCheck.data.can_publish ? 'text-success' : 'text-danger')}>
                      {drawerCheck.data.can_publish
                        ? '资料完整，可以上架'
                        : `存在 ${drawerCheck.data.issues.filter((i) => i.level === 'error').length} 个阻塞项`}
                    </p>
                    <p className="mt-0.5 text-2xs text-ink-soft">
                      {drawerCheck.data.can_publish
                        ? '发布后仅修改本地 listing_status，不会推送 Amazon 生产环境'
                        : '请先补齐下列内容，或回到 Listing 优化页用 AI 生成'}
                    </p>
                  </div>
                </div>

                {drawerCheck.data.issues.length > 0 && (
                  <ul className="space-y-1.5">
                    {drawerCheck.data.issues.map((iss, i) => (
                      <li key={`${iss.item}-${i}`} className="flex items-start gap-2 rounded-md border border-line px-3 py-2">
                        <Badge
                          tone={iss.level === 'error' ? 'danger' : iss.level === 'warn' ? 'warning' : 'neutral'}
                          className="mt-0.5 shrink-0"
                        >
                          {iss.level === 'error' ? '阻塞' : iss.level === 'warn' ? '提醒' : '提示'}
                        </Badge>
                        <span className="min-w-0">
                          <span className="block text-2xs font-medium text-ink">{iss.item}</span>
                          <span className="block text-2xs leading-5 text-ink-soft">{iss.msg}</span>
                        </span>
                      </li>
                    ))}
                  </ul>
                )}

                <Button variant="ghost" size="sm" leftIcon={<RefreshCw className="h-3 w-3" />} onClick={() => runCheck(drawerProduct)}>
                  重新检查
                </Button>
              </>
            ) : (
              <Button variant="secondary" size="sm" onClick={() => runCheck(drawerProduct)}>
                开始检查
              </Button>
            )}

            <p className="rounded-lg border border-dashed border-line px-3 py-2 text-2xs leading-4 text-ink-muted">
              发布模式：SIMULATED。接入 SP-API 沙箱或生产环境后，该动作才会真正调用平台接口；
              在此之前所有上架/下架都只是本地状态变更。
            </p>

            <div>
              <div className="mb-1.5 flex items-center justify-between">
                <p className="text-xs font-semibold text-ink">发布历史</p>
                <span className="text-2xs text-ink-muted">每次状态变更都会留痕</span>
              </div>
              {history.length === 0 ? (
                <p className="rounded-md border border-dashed border-line px-3 py-4 text-center text-2xs text-ink-muted">
                  这个商品还没有发布记录
                </p>
              ) : (
                <ul className="space-y-1.5">
                  {history.map((h) => (
                    <li key={h.id} className="flex items-center gap-2 rounded-md border border-line px-3 py-2">
                      <span className="font-mono text-2xs text-ink-muted">{h.created_at.slice(0, 16)}</span>
                      <span className="text-2xs text-ink-soft">
                        {h.from_status || '未上架'} → <strong className="text-ink">{h.to_status}</strong>
                      </span>
                      {h.blocking_errors > 0 && <Badge tone="danger">{h.blocking_errors} 阻塞</Badge>}
                      {h.warnings > 0 && <Badge tone="warning">{h.warnings} 提醒</Badge>}
                      <Badge tone="neutral" className="ml-auto">
                        {h.mode}
                      </Badge>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>
        )}
      </Drawer>

      <ConfirmDialog
        open={!!target}
        onOpenChange={(v) => !v && setTarget(null)}
        title={target?.status === 'live' ? '确认上架该商品？' : '确认下架该商品？'}
        description={
          <span>
            {target?.row.title}
            <br />
            状态将变更为 <strong className="text-ink">{target?.status}</strong>，本次操作仅写本地数据库。
          </span>
        }
        confirmText={target?.status === 'live' ? '上架' : '下架'}
        loading={submitting}
        onConfirm={doPublish}
      />
    </>
  )
}
