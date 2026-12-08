/**
 * 通用 Agent 异步执行 hook。
 *
 * 把原来的同步 `await api.runAgent(...)` 换成：
 *   提交 specialist_agent 后台任务 → 立即返回 job_no → 模块级轮询订阅结果。
 * 好处：任务在后端 worker 执行，切换页面/点其它按钮不会中断；
 * 页面卸载只是取消订阅，不影响任务本身；切回来时按 scope 恢复任务或最近结果。
 *
 * 计时也在这里统一管理：起点取任务的真实提交时间，页面卸载重挂后接着走，
 * 不会从 0 重来（这是"切回来像被重置"的主要来源之一）。
 */
import * as React from 'react'
import {
  initJobs, isScopeRunning, parseTs, resumeJob, scopeStartedAt, submitJob, watchJob, type ListenerMeta,
} from './jobs'
import type { AgentResult, TaskJob } from './api/types'

export interface AgentJobControls {
  /** 提交任务；立即返回，真正的执行在后端 */
  run: (agent: string, params: Record<string, unknown>) => void
  /** 是否有任务在跑（含切页面回来恢复的任务） */
  running: boolean
  /** 已运行秒数，基准是任务提交时间，切页面回来连续累计 */
  elapsed: number
  /** 任务开始时间戳；等于 0 表示当前没有进行中的任务 */
  startedAt: number
}

export function useAgentJob(
  scope: string,
  onResult: (result: AgentResult | null, err?: string, meta?: ListenerMeta) => void,
): AgentJobControls {
  const [running, setRunning] = React.useState(false)
  const [startedAt, setStartedAt] = React.useState(0)
  const [elapsed, setElapsed] = React.useState(0)
  const unsub = React.useRef<(() => void) | null>(null)
  const onResultRef = React.useRef(onResult)
  onResultRef.current = onResult

  const settle = React.useCallback((job: TaskJob, meta?: ListenerMeta) => {
    // 计时基准必须单调，否则会出现"排队时显示 211s，开始跑变 39s"的回跳，看起来又像重置。
    // 优先用本机记录的提交时间（含排队等待，切页面/刷新都保留）；
    // 只有在没有本机记录时（例如任务来自别的标签页）才退回后端 started_at。
    // 不能用 created_at —— 后端这个字段是 UTC 裸时间，与本地 started_at 差 8 小时。
    const now = Date.now()
    const backend = parseTs(job.started_at)
    const started =
      scopeStartedAt(scope) || (backend && backend <= now ? backend : 0) || now
    if (job.status !== 'success' && job.status !== 'failed') {
      setStartedAt((prev) => (prev === started ? prev : started))
      setRunning(true)
      return
    }
    unsub.current?.()
    unsub.current = null
    setRunning(false)
    if (job.status === 'failed') {
      onResultRef.current(null, job.error || '后台任务失败', meta)
    } else {
      onResultRef.current((job.result ?? {}) as unknown as AgentResult, undefined, meta)
    }
  }, [scope])

  React.useEffect(() => {
    // 先从 localStorage 恢复模块状态，再判断有没有在跑的任务
    initJobs()
    // 先按模块状态点亮 loading：任务还 tracked 里时就立刻显示"后台执行中"，
    // 不用等第一次轮询回来才从空白切过去（那一帧很像被重置）。
    if (isScopeRunning(scope)) {
      const t = scopeStartedAt(scope)
      if (t) setStartedAt((prev) => (prev === t ? prev : t))
      setRunning(true)
    }
    // 页面挂载时恢复：任务仍在跑则继续订阅；已完成则用缓存结果回填
    unsub.current = resumeJob(scope, settle)
    return () => {
      unsub.current?.()
      unsub.current = null
    }
  }, [scope, settle])

  React.useEffect(() => {
    if (!running || !startedAt) {
      setElapsed(0)
      return
    }
    const tick = () => setElapsed(Math.max(0, Math.round((Date.now() - startedAt) / 1000)))
    tick()
    const id = window.setInterval(tick, 500)
    return () => window.clearInterval(id)
  }, [running, startedAt])

  /**
   * @param agent Agent 名
   * @param params 传给 Agent 的参数
   */
  const run = React.useCallback(
    (agent: string, params: Record<string, unknown>) => {
      unsub.current?.()
      setStartedAt(Date.now())
      setElapsed(0)
      setRunning(true)
      submitJob('specialist_agent', { agent, params }, scope)
        .then((jobNo) => {
          unsub.current = watchJob(jobNo, settle)
        })
        .catch((e: unknown) => {
          setRunning(false)
          onResultRef.current(null, e instanceof Error ? e.message : String(e), undefined)
        })
    },
    [scope, settle],
  )

  return { run, running, elapsed, startedAt }
}
