import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { ApiError } from './api/client'

export interface AsyncState<T> {
  data: T | null
  loading: boolean
  error: ApiError | null
  reload: () => void
  setData: (v: T | null) => void
  /** 首次加载完成前为 true，用于区分骨架屏与后台刷新 */
  firstLoad: boolean
}

/** 通用异步取数：自动处理 loading / error / 竞态（只认最后一次请求） */
export function useAsync<T>(fn: () => Promise<T>, deps: unknown[] = []): AsyncState<T> {
  const [data, setData] = useState<T | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<ApiError | null>(null)
  const [tick, setTick] = useState(0)
  const loadedOnce = useRef(false)
  const seq = useRef(0)

  // eslint-disable-next-line react-hooks/exhaustive-deps
  const memoFn = useCallback(fn, deps)

  useEffect(() => {
    const id = ++seq.current
    setLoading(true)
    setError(null)
    memoFn()
      .then((res) => {
        if (id !== seq.current) return
        setData(res)
        setError(null)
      })
      .catch((e: unknown) => {
        if (id !== seq.current) return
        setError(e instanceof ApiError ? e : new ApiError(0, String(e), ''))
      })
      .finally(() => {
        if (id !== seq.current) return
        setLoading(false)
        loadedOnce.current = true
      })
  }, [memoFn, tick])

  const reload = useCallback(() => setTick((t) => t + 1), [])
  return { data, loading, error, reload, setData, firstLoad: !loadedOnce.current }
}

export function useDebounced<T>(value: T, delay = 300): T {
  const [v, setV] = useState(value)
  useEffect(() => {
    const t = setTimeout(() => setV(value), delay)
    return () => clearTimeout(t)
  }, [value, delay])
  return v
}

/** 页面刷新后保留必要状态（筛选、分页、选择的时间范围等） */
export function usePersistentState<T>(key: string, initial: T): [T, (v: T | ((p: T) => T)) => void] {
  const storageKey = `cbai:${key}`
  const [value, setValue] = useState<T>(() => {
    try {
      const raw = localStorage.getItem(storageKey)
      return raw ? (JSON.parse(raw) as T) : initial
    } catch {
      return initial
    }
  })
  useEffect(() => {
    try {
      localStorage.setItem(storageKey, JSON.stringify(value))
    } catch {
      /* 忽略配额错误 */
    }
  }, [storageKey, value])
  return [value, setValue]
}

/** 轮询：条件满足时自动停，避免无意义请求 */
export function usePolling(cb: () => void, ms: number, enabled = true) {
  const ref = useRef(cb)
  ref.current = cb
  useEffect(() => {
    if (!enabled) return
    const t = setInterval(() => ref.current(), ms)
    return () => clearInterval(t)
  }, [ms, enabled])
}

export function useClickOutside<T extends HTMLElement>(onOutside: () => void) {
  const ref = useRef<T | null>(null)
  useEffect(() => {
    const handler = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) onOutside()
    }
    document.addEventListener('mousedown', handler)
    return () => document.removeEventListener('mousedown', handler)
  }, [onOutside])
  return ref
}

export function useMemoCompare<T>(value: T, compare: (a: T, b: T) => boolean) {
  const prev = useRef(value)
  return useMemo(() => {
    if (prev.current === value || compare(prev.current, value)) return prev.current
    prev.current = value
    return value
  }, [value, compare])
}
