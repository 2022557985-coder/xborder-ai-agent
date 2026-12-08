import * as React from 'react'
import { ArrowDown, ArrowUp, ChevronLeft, ChevronRight, ChevronsUpDown } from 'lucide-react'
import { cn } from '@/lib/utils'
import { Button, EmptyState, ErrorState, Select, TableSkeleton } from './primitives'

export interface Column<T> {
  key: string
  header: React.ReactNode
  /** 取值函数；默认取 row[key] */
  value?: (row: T) => string | number | null | undefined
  render?: (row: T, index: number) => React.ReactNode
  align?: 'left' | 'right' | 'center'
  width?: number | string
  sortable?: boolean
  className?: string
  headerClassName?: string
}

export interface DataTableProps<T> {
  rows: T[]
  columns: Column<T>[]
  rowKey: (row: T) => string
  loading?: boolean
  error?: { friendly: string; status: number; path?: string } | null
  onRetry?: () => void
  onRowClick?: (row: T) => void
  pageSizeOptions?: number[]
  defaultPageSize?: number
  emptyTitle?: string
  emptyDescription?: React.ReactNode
  emptyAction?: React.ReactNode
  dense?: boolean
  /** 表格上方工具条（搜索、筛选），会被一起放进卡片头部 */
  toolbar?: React.ReactNode
  /** 表格下方左侧说明文案 */
  footnote?: React.ReactNode
  className?: string
  maxHeight?: number
}

type SortState = { key: string; dir: 'asc' | 'desc' } | null

export function DataTable<T>({
  rows,
  columns,
  rowKey,
  loading,
  error,
  onRetry,
  onRowClick,
  pageSizeOptions = [10, 20, 50, 100],
  defaultPageSize = 20,
  emptyTitle = '暂无数据',
  emptyDescription,
  emptyAction,
  dense,
  toolbar,
  footnote,
  className,
  maxHeight,
}: DataTableProps<T>) {
  const [sort, setSort] = React.useState<SortState>(null)
  const [page, setPage] = React.useState(1)
  const [pageSize, setPageSize] = React.useState(defaultPageSize)

  const sorted = React.useMemo(() => {
    if (!sort) return rows
    const col = columns.find((c) => c.key === sort.key)
    if (!col) return rows
    const getVal = (row: T) => (col.value ? col.value(row) : (row as Record<string, unknown>)[col.key])
    return [...rows].sort((a, b) => {
      const va = getVal(a)
      const vb = getVal(b)
      if (va == null) return 1
      if (vb == null) return -1
      if (typeof va === 'number' && typeof vb === 'number') return sort.dir === 'asc' ? va - vb : vb - va
      return sort.dir === 'asc'
        ? String(va).localeCompare(String(vb), 'zh-CN')
        : String(vb).localeCompare(String(va), 'zh-CN')
    })
  }, [rows, sort, columns])

  const totalPages = Math.max(1, Math.ceil(sorted.length / pageSize))
  const current = Math.min(page, totalPages)
  const paged = React.useMemo(
    () => sorted.slice((current - 1) * pageSize, current * pageSize),
    [sorted, current, pageSize],
  )

  React.useEffect(() => {
    setPage(1)
  }, [rows.length, pageSize])

  const toggleSort = (key: string) => {
    setSort((prev) => {
      if (!prev || prev.key !== key) return { key, dir: 'desc' }
      if (prev.dir === 'desc') return { key, dir: 'asc' }
      return null
    })
  }

  const alignCls = (a?: string) => (a === 'right' ? 'text-right' : a === 'center' ? 'text-center' : 'text-left')

  return (
    <div className={cn('card overflow-hidden', className)}>
      {toolbar && (
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line px-3 py-2">
          {toolbar}
        </div>
      )}

      {loading ? (
        <TableSkeleton cols={Math.min(columns.length, 7)} />
      ) : error ? (
        <ErrorState error={error} onRetry={onRetry} />
      ) : sorted.length === 0 ? (
        <EmptyState title={emptyTitle} description={emptyDescription} action={emptyAction} />
      ) : (
        <div className="min-w-0 overflow-auto" style={maxHeight ? { maxHeight } : undefined}>
          <table className="w-full border-collapse text-sm">
            <thead className="sticky top-0 z-10 bg-[#f4f6fa]">
              <tr className="border-b border-line-strong">
                {columns.map((c) => (
                  <th
                    key={c.key}
                    style={{ width: c.width }}
                    className={cn(
                      'whitespace-nowrap px-3 py-2 text-2xs font-semibold uppercase tracking-wide text-ink-soft',
                      alignCls(c.align),
                      c.sortable && 'cursor-pointer select-none hover:text-ink',
                      c.headerClassName,
                    )}
                    onClick={c.sortable ? () => toggleSort(c.key) : undefined}
                  >
                    <span className={cn('inline-flex items-center gap-1', c.align === 'right' && 'justify-end')}>
                      {c.header}
                      {c.sortable &&
                        (sort?.key === c.key ? (
                          sort.dir === 'desc' ? (
                            <ArrowDown className="h-3 w-3" />
                          ) : (
                            <ArrowUp className="h-3 w-3" />
                          )
                        ) : (
                          <ChevronsUpDown className="h-3 w-3 opacity-40" />
                        ))}
                    </span>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {paged.map((row, idx) => (
                <tr
                  key={rowKey(row)}
                  onClick={onRowClick ? () => onRowClick(row) : undefined}
                  className={cn(
                    'border-b border-line last:border-0 transition-colors',
                    idx % 2 === 1 && 'bg-[#fcfcfd]',
                    onRowClick && 'cursor-pointer hover:bg-[#f5f8fd]',
                  )}
                >
                  {columns.map((c) => (
                    <td
                      key={c.key}
                      className={cn(
                        'px-3 text-sm text-ink-soft',
                        dense ? 'py-1.5' : 'py-2',
                        alignCls(c.align),
                        c.align === 'right' && 'tnum',
                        c.className,
                      )}
                    >
                      {c.render
                        ? c.render(row, (current - 1) * pageSize + idx)
                        : String((row as Record<string, unknown>)[c.key] ?? '—')}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {!loading && !error && sorted.length > 0 && (
        <div className="flex flex-wrap items-center justify-between gap-3 border-t border-line px-3 py-2">
          <div className="text-2xs text-ink-muted">
            {footnote ?? `共 ${sorted.length.toLocaleString()} 条`}
            {sorted.length > 0 && (
              <span className="ml-1">
                · 第 {(current - 1) * pageSize + 1}-{Math.min(current * pageSize, sorted.length)} 条
              </span>
            )}
          </div>
          <div className="flex items-center gap-2">
            <Select
              value={String(pageSize)}
              onChange={(e) => setPageSize(Number(e.target.value))}
              className="h-8 w-[88px] text-2xs"
            >
              {pageSizeOptions.map((s) => (
                <option key={s} value={s}>
                  {s} 条/页
                </option>
              ))}
            </Select>
            <div className="flex items-center gap-1">
              <Button
                size="icon"
                variant="ghost"
                disabled={current <= 1}
                onClick={() => setPage((p) => Math.max(1, p - 1))}
                aria-label="上一页"
              >
                <ChevronLeft className="h-3.5 w-3.5" />
              </Button>
              <span className="min-w-[58px] text-center text-2xs text-ink-soft">
                {current} / {totalPages}
              </span>
              <Button
                size="icon"
                variant="ghost"
                disabled={current >= totalPages}
                onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                aria-label="下一页"
              >
                <ChevronRight className="h-3.5 w-3.5" />
              </Button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
