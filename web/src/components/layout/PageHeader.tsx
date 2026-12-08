import * as React from 'react'
import { cn } from '@/lib/utils'

/**
 * 页面头：标题 + 说明 + 右侧操作。
 * 所有业务页统一使用，保证首屏节奏一致。
 */
export function PageHeader({
  title,
  description,
  actions,
  meta,
  className,
}: {
  title: string
  description?: React.ReactNode
  actions?: React.ReactNode
  /** 标题下方的一行附加信息：数据来源、更新时间、口径说明等 */
  meta?: React.ReactNode
  className?: string
}) {
  return (
    <div className={cn('mb-4 flex flex-wrap items-start justify-between gap-3', className)}>
      <div className="min-w-0">
        <h1 className="text-2xl font-semibold tracking-tight text-ink">{title}</h1>
        {description && <p className="mt-1 max-w-4xl text-sm leading-6 text-ink-muted">{description}</p>}
        {meta && <div className="mt-2 flex flex-wrap items-center gap-2">{meta}</div>}
      </div>
      {actions && <div className="flex shrink-0 flex-wrap items-center gap-2">{actions}</div>}
    </div>
  )
}

/** 顶部关键指标条：一行小指标，替代重复的 KPI 卡 */
export function StatStrip({
  items,
  className,
}: {
  items: { label: string; value: React.ReactNode; hint?: string; tone?: 'default' | 'positive' | 'negative' | 'warning' }[]
  className?: string
}) {
  return (
    <div className={cn('card overflow-x-auto', className)}>
      <div
        className="grid min-w-full divide-x divide-line"
        style={{ gridTemplateColumns: `repeat(${items.length}, minmax(0, 1fr))` }}
      >
      {items.map((it, i) => (
        <div key={`${it.label}-${i}`} className="px-4 py-2.5">
          <p className="text-2xs text-ink-muted">{it.label}</p>
          <p
            className={cn(
              'tnum mt-1 text-xl font-semibold leading-7',
              it.tone === 'positive' && 'text-success',
              it.tone === 'negative' && 'text-danger',
              it.tone === 'warning' && 'text-warning',
              (!it.tone || it.tone === 'default') && 'text-ink',
            )}
          >
            {it.value}
          </p>
          {it.hint && <p className="mt-0.5 text-2xs text-ink-muted">{it.hint}</p>}
        </div>
      ))}
      </div>
    </div>
  )
}

/** 区块容器：标题 + 说明 + 操作 + 内容，业务页二级分块统一用它 */
export function Section({
  title,
  description,
  actions,
  children,
  className,
  bodyClassName,
  noBorder,
}: {
  title?: React.ReactNode
  description?: React.ReactNode
  actions?: React.ReactNode
  children: React.ReactNode
  className?: string
  bodyClassName?: string
  noBorder?: boolean
}) {
  return (
    <section className={cn('card flex flex-col', className)}>
      {(title || actions) && (
        <div className={cn('flex items-start justify-between gap-3 px-4 py-2.5', !noBorder && 'border-b border-line')}>
          <div className="min-w-0">
            {title && <h3 className="text-base font-semibold text-ink">{title}</h3>}
            {description && <p className="mt-0.5 text-xs leading-5 text-ink-muted">{description}</p>}
          </div>
          {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
        </div>
      )}
      <div className={cn('flex-1', bodyClassName ?? 'p-4')}>{children}</div>
    </section>
  )
}
