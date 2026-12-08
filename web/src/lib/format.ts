/** 统一格式化工具：金额、百分比、数量、日期都走这里，避免各页面口径不一致 */

export const money = (v: number | null | undefined, digits = 2) =>
  v == null || Number.isNaN(v)
    ? '—'
    : `$${v.toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits })}`

export const moneyCompact = (v: number | null | undefined) => {
  if (v == null || Number.isNaN(v)) return '—'
  const abs = Math.abs(v)
  if (abs >= 1_000_000) return `$${(v / 1_000_000).toFixed(2)}M`
  if (abs >= 10_000) return `$${(v / 1000).toFixed(1)}K`
  return money(v, abs >= 100 ? 0 : 2)
}

export const num = (v: number | null | undefined, digits = 0) =>
  v == null || Number.isNaN(v)
    ? '—'
    : v.toLocaleString('en-US', { minimumFractionDigits: digits, maximumFractionDigits: digits })

export const pct = (v: number | null | undefined, digits = 1) =>
  v == null || Number.isNaN(v) ? '—' : `${v.toFixed(digits)}%`

/** 变化率：后端给的是「变化百分比」时用这个，正负号带颜色语义 */
export const delta = (v: number | null | undefined, digits = 1) =>
  v == null || Number.isNaN(v) ? '—' : `${v > 0 ? '+' : ''}${v.toFixed(digits)}%`

export const dateShort = (s?: string | null) => {
  if (!s) return '—'
  const d = new Date(s.replace(' ', 'T'))
  if (Number.isNaN(d.getTime())) return s
  return `${d.getMonth() + 1}/${d.getDate()}`
}

export const dateTime = (s?: string | null) => {
  if (!s) return '—'
  const d = new Date(s.replace(' ', 'T'))
  if (Number.isNaN(d.getTime())) return s
  const p = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`
}

export const relativeTime = (s?: string | null) => {
  if (!s) return '—'
  const d = new Date(s.replace(' ', 'T')).getTime()
  if (Number.isNaN(d)) return s
  const diff = Date.now() - d
  const m = Math.floor(diff / 60000)
  if (m < 1) return '刚刚'
  if (m < 60) return `${m} 分钟前`
  const h = Math.floor(m / 60)
  if (h < 24) return `${h} 小时前`
  const day = Math.floor(h / 24)
  if (day < 30) return `${day} 天前`
  return dateTime(s).slice(0, 10)
}

export const duration = (ms?: number | null) => {
  if (!ms || ms < 0) return '—'
  if (ms < 1000) return `${ms}ms`
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)}s`
  const m = Math.floor(ms / 60000)
  const s = Math.round((ms % 60000) / 1000)
  return `${m}m ${s}s`
}

export const todayLabel = () =>
  new Date().toLocaleDateString('zh-CN', {
    year: 'numeric',
    month: 'long',
    day: 'numeric',
    weekday: 'long',
  })

export const greeting = () => {
  const h = new Date().getHours()
  if (h < 6) return '夜深了'
  if (h < 12) return '早上好'
  if (h < 14) return '中午好'
  if (h < 19) return '下午好'
  return '晚上好'
}
