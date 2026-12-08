import * as React from 'react'
import { useNavigate } from 'react-router-dom'
import {
  ArrowRight, CornerDownLeft, Loader2, Package, Search, Sparkles, X,
} from 'lucide-react'
import { cn } from '@/lib/utils'
import { ALL_ITEMS } from '@/lib/nav'
import { api } from '@/lib/api/endpoints'
import type { AgentInfo, ProductRow } from '@/lib/api/types'
import { useDebounced, usePersistentState } from '@/lib/hooks'
import { money } from '@/lib/format'
import { Kbd } from '@/components/ui/primitives'
import { ProductAvatar } from '@/components/domain'

interface ResultRow {
  id: string
  group: '页面' | '商品' | 'Agent'
  label: string
  hint?: string
  icon: React.ReactNode
  run: () => void
}

/**
 * 全局搜索：页面跳转 + 商品检索 + Agent 直达。
 * ⌘K / Ctrl+K 唤起，↑↓ 选择，Enter 执行。
 */
export function GlobalSearch({ open, onOpenChange }: { open: boolean; onOpenChange: (v: boolean) => void }) {
  const navigate = useNavigate()
  const [raw, setRaw] = React.useState('')
  const query = useDebounced(raw.trim(), 220)
  const [products, setProducts] = React.useState<ProductRow[]>([])
  const [agents, setAgents] = React.useState<AgentInfo[]>([])
  const [searching, setSearching] = React.useState(false)
  const [active, setActive] = React.useState(0)
  const [recent, setRecent] = usePersistentState<string[]>('search-recent', ['/', '/orders', '/products'])
  const inputRef = React.useRef<HTMLInputElement>(null)
  const listRef = React.useRef<HTMLDivElement>(null)

  /* Agent 列表只取一次，用于本地过滤 */
  React.useEffect(() => {
    if (!open || agents.length) return
    api.agents().then(setAgents).catch(() => setAgents([]))
  }, [open, agents.length])

  /* 商品检索走后端，失败时静默降级为仅页面搜索 */
  React.useEffect(() => {
    if (!open || query.length < 1) {
      setProducts([])
      return
    }
    let alive = true
    setSearching(true)
    api
      .products({ keyword: query, limit: 5 })
      .then((r) => alive && setProducts(r.items))
      .catch(() => alive && setProducts([]))
      .finally(() => alive && setSearching(false))
    return () => {
      alive = false
    }
  }, [query, open])

  React.useEffect(() => {
    if (!open) return
    setRaw('')
    setActive(0)
    const t = setTimeout(() => inputRef.current?.focus(), 30)
    return () => clearTimeout(t)
  }, [open])

  const go = React.useCallback(
    (path: string) => {
      setRecent((prev) => [path, ...prev.filter((p) => p !== path)].slice(0, 5))
      onOpenChange(false)
      navigate(path)
    },
    [navigate, onOpenChange, setRecent],
  )

  const rows = React.useMemo<ResultRow[]>(() => {
    const q = raw.trim().toLowerCase()
    const pageRows: ResultRow[] = (q
      ? ALL_ITEMS.filter(
          (i) =>
            i.label.toLowerCase().includes(q) ||
            i.key.includes(q) ||
            (i.subtitle ?? '').toLowerCase().includes(q),
        )
      : ALL_ITEMS.filter((i) => recent.includes(i.path))
    )
      .slice(0, q ? 8 : 5)
      .map((i) => ({
        id: `page-${i.key}`,
        group: '页面' as const,
        label: i.label,
        hint: i.subtitle,
        icon: <i.icon className="h-3.5 w-3.5" />,
        run: () => go(i.path),
      }))

    const productRows: ResultRow[] = products.map((p) => ({
      id: `p-${p.id}`,
      group: '商品' as const,
      label: p.title,
      hint: `${p.sku} · ${p.market} · ${money(p.price_usd)}`,
      icon: <ProductAvatar title={p.title} size={18} />,
      run: () => go(`/products?focus=${p.id}`),
    }))

    const agentRows: ResultRow[] = (q
      ? agents.filter(
          (a) =>
            a.display_name.toLowerCase().includes(q) ||
            a.name.includes(q) ||
            a.description.toLowerCase().includes(q),
        )
      : []
    )
      .slice(0, 4)
      .map((a) => ({
        id: `a-${a.name}`,
        group: 'Agent' as const,
        label: a.display_name,
        hint: a.description,
        icon: <Sparkles className="h-3.5 w-3.5" />,
        run: () => go(`/agents?agent=${a.name}`),
      }))

    return [...pageRows, ...productRows, ...agentRows]
  }, [raw, products, agents, recent, go])

  React.useEffect(() => setActive(0), [raw])

  React.useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        onOpenChange(false)
        return
      }
      if (e.key === 'ArrowDown') {
        e.preventDefault()
        setActive((i) => (rows.length ? (i + 1) % rows.length : 0))
      } else if (e.key === 'ArrowUp') {
        e.preventDefault()
        setActive((i) => (rows.length ? (i - 1 + rows.length) % rows.length : 0))
      } else if (e.key === 'Enter') {
        e.preventDefault()
        rows[active]?.run()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open, rows, active, onOpenChange])

  React.useEffect(() => {
    const el = listRef.current?.querySelector<HTMLElement>(`[data-idx="${active}"]`)
    el?.scrollIntoView({ block: 'nearest' })
  }, [active])

  if (!open) return null

  let idx = -1
  const grouped = ['页面', '商品', 'Agent'] as const

  return (
    <div className="fixed inset-0 z-[95] flex items-start justify-center px-4 pt-[12vh]">
      <div
        className="absolute inset-0 animate-fade-in bg-[#0c111d]/40 backdrop-blur-[2px]"
        onClick={() => onOpenChange(false)}
      />
      <div className="relative w-full max-w-[620px] animate-slide-up overflow-hidden rounded-xl border border-line bg-surface shadow-pop">
        <div className="flex items-center gap-2.5 border-b border-line px-3.5 py-3">
          <Search className="h-4 w-4 shrink-0 text-ink-muted" />
          <input
            ref={inputRef}
            value={raw}
            onChange={(e) => setRaw(e.target.value)}
            placeholder="搜索页面、商品 SKU、Agent…"
            className="h-5 flex-1 bg-transparent text-sm text-ink placeholder:text-ink-muted focus:outline-none"
          />
          {searching && <Loader2 className="h-3.5 w-3.5 animate-spin text-ink-muted" />}
          <button
            onClick={() => onOpenChange(false)}
            className="rounded p-1 text-ink-muted transition-colors hover:bg-[#f1f2f5] hover:text-ink"
            aria-label="关闭搜索"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>

        <div ref={listRef} className="max-h-[52vh] overflow-y-auto p-1.5">
          {rows.length === 0 ? (
            <div className="px-3 py-10 text-center">
              <p className="text-sm font-medium text-ink">没有匹配结果</p>
              <p className="mt-1 text-xs text-ink-muted">
                试试商品 SKU（如 XB-00001）、页面名（如 订单）或 Agent 名称
              </p>
            </div>
          ) : (
            grouped.map((g) => {
              const groupRows = rows.filter((r) => r.group === g)
              if (!groupRows.length) return null
              return (
                <div key={g} className="mb-1">
                  <p className="px-2 py-1.5 text-2xs font-semibold uppercase tracking-wider text-ink-muted">
                    {g}
                    {g === '页面' && !raw.trim() && <span className="ml-1 normal-case text-ink-muted/70">最近访问</span>}
                  </p>
                  {groupRows.map((r) => {
                    idx += 1
                    const i = idx
                    return (
                      <button
                        key={r.id}
                        data-idx={i}
                        onMouseEnter={() => setActive(i)}
                        onClick={() => r.run()}
                        className={cn(
                          'flex w-full items-center gap-2.5 rounded-md px-2 py-2 text-left transition-colors',
                          active === i ? 'bg-brand-soft' : 'hover:bg-[#f7f8fa]',
                        )}
                      >
                        <span className={cn('shrink-0', active === i ? 'text-brand' : 'text-ink-muted')}>{r.icon}</span>
                        <span className="min-w-0 flex-1">
                          <span className="block truncate text-xs font-medium text-ink">{r.label}</span>
                          {r.hint && <span className="block truncate text-2xs text-ink-muted">{r.hint}</span>}
                        </span>
                        {active === i ? (
                          <CornerDownLeft className="h-3 w-3 shrink-0 text-brand" />
                        ) : (
                          <ArrowRight className="h-3 w-3 shrink-0 text-ink-muted/40" />
                        )}
                      </button>
                    )
                  })}
                </div>
              )
            })
          )}
        </div>

        <div className="flex items-center justify-between border-t border-line bg-surface-muted px-3 py-2 text-2xs text-ink-muted">
          <span className="flex items-center gap-3">
            <span className="flex items-center gap-1">
              <Kbd>↑</Kbd>
              <Kbd>↓</Kbd> 选择
            </span>
            <span className="flex items-center gap-1">
              <Kbd>↵</Kbd> 打开
            </span>
            <span className="flex items-center gap-1">
              <Kbd>esc</Kbd> 关闭
            </span>
          </span>
          <span className="flex items-center gap-1">
            <Package className="h-3 w-3" />
            商品结果来自 /api/products
          </span>
        </div>
      </div>
    </div>
  )
}
