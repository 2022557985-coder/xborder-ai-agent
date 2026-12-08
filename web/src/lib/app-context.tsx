import * as React from 'react'
import { api } from './api/endpoints'
import type { HealthResponse, QueueHealth } from './api/types'
import { ApiError } from './api/client'

interface AppCtx {
  health: HealthResponse | null
  queue: QueueHealth | null
  loading: boolean
  error: ApiError | null
  refresh: () => void
  /** 数据模式，未加载时给 MOCK 之外的保守值以免误导 */
  mode: string
}

const Ctx = React.createContext<AppCtx | null>(null)

export function AppProvider({ children }: { children: React.ReactNode }) {
  const [health, setHealth] = React.useState<HealthResponse | null>(null)
  const [queue, setQueue] = React.useState<QueueHealth | null>(null)
  const [loading, setLoading] = React.useState(true)
  const [error, setError] = React.useState<ApiError | null>(null)
  const [tick, setTick] = React.useState(0)

  React.useEffect(() => {
    let alive = true
    Promise.allSettled([api.health(), api.queueHealth()]).then(([h, q]) => {
      if (!alive) return
      if (h.status === 'fulfilled') {
        setHealth(h.value)
        setError(null)
      } else {
        setError(h.reason instanceof ApiError ? h.reason : new ApiError(0, String(h.reason), '/api/health'))
      }
      if (q.status === 'fulfilled') setQueue(q.value)
      setLoading(false)
    })
    return () => {
      alive = false
    }
  }, [tick])

  // 队列状态每 30 秒刷新一次，任务跑动时页面不需要手动刷
  React.useEffect(() => {
    const t = setInterval(() => setTick((v) => v + 1), 30_000)
    return () => clearInterval(t)
  }, [])

  const value = React.useMemo<AppCtx>(
    () => ({
      health,
      queue,
      loading,
      error,
      mode: health?.data_mode ?? '—',
      refresh: () => setTick((v) => v + 1),
    }),
    [health, queue, loading, error],
  )

  return <Ctx.Provider value={value}>{children}</Ctx.Provider>
}

export function useApp() {
  const ctx = React.useContext(Ctx)
  if (!ctx) throw new Error('useApp 必须在 AppProvider 内使用')
  return ctx
}
