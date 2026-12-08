import * as React from 'react'
import * as TooltipPrimitive from '@radix-ui/react-tooltip'
import { cn } from '@/lib/utils'
import { AlertCircle, Inbox, Loader2, RefreshCw } from 'lucide-react'

/* ---------------------------------------------------------------- Button */
type ButtonVariant = 'primary' | 'secondary' | 'ghost' | 'danger' | 'soft'
type ButtonSize = 'sm' | 'md' | 'lg' | 'icon'

const buttonVariants: Record<ButtonVariant, string> = {
  primary:
    'bg-brand text-white hover:bg-brand-hover active:bg-brand-hover shadow-[0_1px_2px_rgba(16,24,40,.08)] border border-transparent',
  secondary:
    'bg-surface text-ink border border-line-strong hover:bg-surface-muted active:bg-[#f1f2f5]',
  ghost: 'bg-transparent text-ink-soft hover:bg-[#f1f2f5] hover:text-ink border border-transparent',
  danger: 'bg-danger text-white hover:brightness-95 border border-transparent',
  soft: 'bg-brand-soft text-brand-ink hover:bg-[#e3e9ff] border border-transparent',
}

const buttonSizes: Record<ButtonSize, string> = {
  sm: 'h-9 px-3 text-xs gap-1.5 rounded',
  md: 'h-10 px-4 text-sm gap-2 rounded-md',
  lg: 'h-11 px-5 text-base gap-2 rounded-md',
  icon: 'h-9 w-9 justify-center rounded',
}

export interface ButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant
  size?: ButtonSize
  loading?: boolean
  leftIcon?: React.ReactNode
  rightIcon?: React.ReactNode
}

export const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(function Button(
  { className, variant = 'secondary', size = 'md', loading, leftIcon, rightIcon, children, disabled, ...rest },
  ref,
) {
  return (
    <button
      ref={ref}
      disabled={disabled || loading}
      className={cn(
        'inline-flex select-none items-center justify-center font-medium transition-colors duration-150',
        'disabled:cursor-not-allowed disabled:opacity-50',
        buttonVariants[variant],
        buttonSizes[size],
        className,
      )}
      {...rest}
    >
      {loading ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : leftIcon}
      {children}
      {!loading && rightIcon}
    </button>
  )
})

/* ---------------------------------------------------------------- Badge */
type Tone = 'neutral' | 'brand' | 'success' | 'warning' | 'danger' | 'info'

const toneStyles: Record<Tone, string> = {
  neutral: 'bg-[#f1f2f5] text-ink-soft ring-1 ring-inset ring-[#e4e6ec]',
  brand: 'bg-brand-soft text-brand-ink ring-1 ring-inset ring-[#dfe5ff]',
  success: 'bg-success-soft text-success ring-1 ring-inset ring-[#cdeee0]',
  warning: 'bg-warning-soft text-warning ring-1 ring-inset ring-[#f8e3c0]',
  danger: 'bg-danger-soft text-danger ring-1 ring-inset ring-[#f7d4d4]',
  info: 'bg-info-soft text-info ring-1 ring-inset ring-[#cbe8f6]',
}

export const Badge = React.forwardRef<
  HTMLSpanElement,
  { tone?: Tone; children: React.ReactNode; className?: string; dot?: boolean }
>(function Badge({ tone = 'neutral', children, className, dot }, ref) {
  return (
    <span
      ref={ref}
      className={cn(
        'inline-flex h-[25px] items-center gap-1.5 whitespace-nowrap rounded px-2 text-2xs font-medium',
        toneStyles[tone],
        className,
      )}
    >
      {dot && <span className="h-1.5 w-1.5 rounded-full bg-current opacity-80" />}
      {children}
    </span>
  )
})

/* ---------------------------------------------------------------- Card */
export function Card({ className, children, ...rest }: React.HTMLAttributes<HTMLDivElement>) {
  return (
    <div className={cn('card', className)} {...rest}>
      {children}
    </div>
  )
}

export function CardHeader({
  title,
  description,
  actions,
  className,
  compact,
}: {
  title: React.ReactNode
  description?: React.ReactNode
  actions?: React.ReactNode
  className?: string
  compact?: boolean
}) {
  return (
    <div
      className={cn(
        'flex items-start justify-between gap-4 border-b border-line',
        compact ? 'px-4 py-3' : 'px-5 py-3.5',
        className,
      )}
    >
      <div className="min-w-0">
        <h3 className="truncate text-base font-semibold text-ink">{title}</h3>
        {description && <p className="mt-0.5 text-xs leading-5 text-ink-muted">{description}</p>}
      </div>
      {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
    </div>
  )
}

/* ---------------------------------------------------------------- Input / Select */
export const Input = React.forwardRef<HTMLInputElement, React.InputHTMLAttributes<HTMLInputElement>>(
  function Input({ className, ...rest }, ref) {
    return (
      <input
        ref={ref}
        className={cn(
          'h-10 w-full rounded-md border border-line-strong bg-surface px-3 text-sm text-ink',
          'placeholder:text-ink-muted focus:border-brand focus:outline-none focus:ring-2 focus:ring-brand/15',
          'transition-colors disabled:bg-surface-muted disabled:text-ink-muted',
          className,
        )}
        {...rest}
      />
    )
  },
)

export function Select({
  className,
  children,
  ...rest
}: React.SelectHTMLAttributes<HTMLSelectElement>) {
  return (
    <div className="relative">
      <select
        className={cn(
          'h-10 w-full appearance-none rounded-md border border-line-strong bg-surface pl-3 pr-9 text-sm text-ink',
          'focus:border-brand focus:outline-none focus:ring-2 focus:ring-brand/15 transition-colors',
          className,
        )}
        {...rest}
      >
        {children}
      </select>
      <svg
        className="pointer-events-none absolute right-3 top-1/2 h-4 w-4 -translate-y-1/2 text-ink-muted"
        viewBox="0 0 16 16"
        fill="none"
      >
        <path d="M4 6l4 4 4-4" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
      </svg>
    </div>
  )
}

export function Field({
  label,
  hint,
  children,
  className,
}: {
  label: string
  hint?: string
  children: React.ReactNode
  className?: string
}) {
  return (
    <label className={cn('block', className)}>
      <span className="mb-1.5 block text-xs font-medium text-ink-soft">{label}</span>
      {children}
      {hint && <span className="mt-1 block text-2xs text-ink-muted">{hint}</span>}
    </label>
  )
}

/* ---------------------------------------------------------------- Segmented */
export function Segmented<T extends string>({
  options,
  value,
  onChange,
  size = 'md',
  className,
}: {
  options: { value: T; label: React.ReactNode }[]
  value: T
  onChange: (v: T) => void
  size?: 'sm' | 'md'
  className?: string
}) {
  return (
    <div
      className={cn(
        'inline-flex items-center rounded-md border border-line bg-[#f4f5f7] p-0.5',
        className,
      )}
    >
      {options.map((o) => (
        <button
          key={o.value}
          onClick={() => onChange(o.value)}
          className={cn(
            'rounded-[5px] font-medium transition-all duration-150',
            size === 'sm' ? 'h-6 px-2 text-2xs' : 'h-7 px-2.5 text-xs',
            value === o.value
              ? 'bg-surface text-ink shadow-[0_1px_2px_rgba(16,24,40,.08)]'
              : 'text-ink-muted hover:text-ink-soft',
          )}
        >
          {o.label}
        </button>
      ))}
    </div>
  )
}

/* ---------------------------------------------------------------- Progress */
export function Progress({
  value,
  tone = 'brand',
  className,
  height = 6,
}: {
  value: number
  tone?: 'brand' | 'success' | 'warning' | 'danger'
  className?: string
  height?: number
}) {
  const colors = {
    brand: 'bg-brand',
    success: 'bg-success',
    warning: 'bg-warning',
    danger: 'bg-danger',
  }
  return (
    <div
      className={cn('w-full overflow-hidden rounded-full bg-[#eef0f4]', className)}
      style={{ height }}
    >
      <div
        className={cn('h-full rounded-full transition-[width] duration-500 ease-out', colors[tone])}
        style={{ width: `${Math.max(0, Math.min(100, value))}%` }}
      />
    </div>
  )
}

/* ---------------------------------------------------------------- Skeleton / 状态 */
export function Skeleton({ className, style }: { className?: string; style?: React.CSSProperties }) {
  return <div className={cn('skeleton', className)} style={style} />
}

export function CardSkeleton({ rows = 3, className }: { rows?: number; className?: string }) {
  return (
    <div className={cn('card p-5', className)}>
      <Skeleton className="h-3.5 w-24" />
      <Skeleton className="mt-4 h-7 w-32" />
      <div className="mt-5 space-y-2.5">
        {Array.from({ length: rows }).map((_, i) => (
          <Skeleton key={i} className="h-3" />
        ))}
      </div>
    </div>
  )
}

export function TableSkeleton({ rows = 6, cols = 5 }: { rows?: number; cols?: number }) {
  return (
    <div className="space-y-2 p-4">
      <div className="flex gap-3">
        {Array.from({ length: cols }).map((_, i) => (
          <Skeleton key={i} className="h-3 flex-1" />
        ))}
      </div>
      {Array.from({ length: rows }).map((_, r) => (
        <div key={r} className="flex gap-3 py-1.5">
          {Array.from({ length: cols }).map((_, c) => (
            <Skeleton key={c} className="h-3.5 flex-1" style={{ opacity: 1 - r * 0.12 }} />
          ))}
        </div>
      ))}
    </div>
  )
}

export function EmptyState({
  title = '暂无数据',
  description,
  action,
  icon,
  className,
  compact,
}: {
  title?: string
  description?: React.ReactNode
  action?: React.ReactNode
  icon?: React.ReactNode
  className?: string
  compact?: boolean
}) {
  return (
    <div className={cn('flex flex-col items-center justify-center text-center', compact ? 'py-8' : 'py-14', className)}>
      <div className="mb-3 flex h-10 w-10 items-center justify-center rounded-lg bg-[#f4f5f7] text-ink-muted">
        {icon ?? <Inbox className="h-5 w-5" />}
      </div>
      <p className="text-sm font-medium text-ink">{title}</p>
      {description && <p className="mt-1 max-w-sm text-xs leading-5 text-ink-muted">{description}</p>}
      {action && <div className="mt-4">{action}</div>}
    </div>
  )
}

export function ErrorState({
  error,
  onRetry,
  className,
}: {
  error: { friendly: string; status: number; path?: string }
  onRetry?: () => void
  className?: string
}) {
  return (
    <div className={cn('flex flex-col items-center justify-center px-6 py-12 text-center', className)}>
      <div className="mb-3 flex h-10 w-10 items-center justify-center rounded-lg bg-danger-soft text-danger">
        <AlertCircle className="h-5 w-5" />
      </div>
      <p className="text-sm font-medium text-ink">数据加载失败</p>
      <p className="mt-1 max-w-md text-xs leading-5 text-ink-muted">{error.friendly}</p>
      {error.path && (
        <code className="mt-2 rounded bg-[#f4f5f7] px-1.5 py-0.5 text-2xs text-ink-muted">{error.path}</code>
      )}
      {onRetry && (
        <Button className="mt-4" size="sm" variant="secondary" leftIcon={<RefreshCw className="h-3.5 w-3.5" />} onClick={onRetry}>
          重试
        </Button>
      )}
    </div>
  )
}

/* ---------------------------------------------------------------- Tooltip */
export const TooltipProvider = TooltipPrimitive.Provider

export function Hint({
  content,
  children,
  side = 'top',
}: {
  content: React.ReactNode
  children: React.ReactNode
  side?: 'top' | 'right' | 'bottom' | 'left'
}) {
  return (
    <TooltipPrimitive.Root delayDuration={200}>
      <TooltipPrimitive.Trigger asChild>{children}</TooltipPrimitive.Trigger>
      <TooltipPrimitive.Portal>
        <TooltipPrimitive.Content
          side={side}
          sideOffset={6}
          className="z-[80] max-w-xs animate-fade-in rounded-md bg-navy-900 px-2.5 py-1.5 text-2xs leading-4 text-white shadow-pop"
        >
          {content}
          <TooltipPrimitive.Arrow className="fill-navy-900" />
        </TooltipPrimitive.Content>
      </TooltipPrimitive.Portal>
    </TooltipPrimitive.Root>
  )
}

/* ---------------------------------------------------------------- 小工具 */
export function Kbd({ children }: { children: React.ReactNode }) {
  return (
    <kbd className="inline-flex h-[18px] min-w-[18px] items-center justify-center rounded border border-line bg-surface px-1 font-sans text-[11px] font-medium text-ink-muted">
      {children}
    </kbd>
  )
}

/** 代码/编码类短标签，用于站点、SKU、枚举值。forwardRef：会被 Hint/Dropdown 的 asChild 包住 */
export const Chip = React.forwardRef<HTMLSpanElement, { children: React.ReactNode; className?: string }>(
  function Chip({ children, className }, ref) {
    return (
      <span
        ref={ref}
        className={cn(
          'inline-flex h-5 items-center rounded border border-line bg-surface-muted px-1.5 font-mono text-[11px] leading-none text-ink-soft',
          className,
        )}
      >
        {children}
      </span>
    )
  },
)

export function Divider({ className }: { className?: string }) {
  return <div className={cn('h-px w-full bg-line', className)} />
}

export function Tabs({
  tabs,
  value,
  onChange,
  className,
}: {
  tabs: { value: string; label: string; count?: number }[]
  value: string
  onChange: (v: string) => void
  className?: string
}) {
  return (
    <div className={cn('flex items-center gap-1 border-b border-line', className)}>
      {tabs.map((t) => {
        const active = t.value === value
        return (
          <button
            key={t.value}
            onClick={() => onChange(t.value)}
            className={cn(
              'relative -mb-px flex items-center gap-1.5 border-b-2 px-2.5 py-2 text-xs font-medium transition-colors',
              active
                ? 'border-brand text-ink'
                : 'border-transparent text-ink-muted hover:text-ink-soft',
            )}
          >
            {t.label}
            {t.count !== undefined && (
              <span
                className={cn(
                  'rounded px-1 text-[11px] leading-4',
                  active ? 'bg-brand-soft text-brand-ink' : 'bg-[#f1f2f5] text-ink-muted',
                )}
              >
                {t.count}
              </span>
            )}
          </button>
        )
      })}
    </div>
  )
}
