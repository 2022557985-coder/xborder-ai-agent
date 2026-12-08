/**
 * 后台任务管理器（异步化的核心）。
 *
 * 设计目标：耗时操作提交后立即返回 job_no，真正的执行在后端 worker，
 * 前端只负责订阅状态。轮询是**模块级单例**，不绑在任何页面组件上——
 * 因此切换页面、点击其它按钮、甚至刷新页面，都不会中断正在跑的任务；
 * 页面重新挂载后按 job_no 重新订阅，仍能拿到最终结果。
 */
import { api } from './api/endpoints'
import type { TaskJob } from './api/types'

const STORAGE_KEY = 'cbai:active-jobs'
const RESULT_KEY = 'cbai:recent-job-results'
// 1s 一拉：主 Agent 一次要跑 1-3 分钟，2s 的间隔会让阶段进度看起来一顿一顿的。
// 只轮询进行中的任务，任务结束后定时器自动停，不会一直占请求。
const POLL_MS = 1000
const MAX_RECENT = 24

/**
 * 订阅回调的第二个参数说明这次回调的来源：
 * - `cached: true` 表示是切回页面时从缓存回填的旧结果，不是本次会话刚跑完的，
 *   页面据此可以跳过"完成"提示，避免每次进页面都弹一次成功 toast。
 */
export interface ListenerMeta {
  cached?: boolean
}

type Listener = (job: TaskJob, meta?: ListenerMeta) => void

interface Tracked {
  jobNo: string
  kind: string
  label: string
  /** 任务提交的真实时间戳：切页面回来计时接着走，不从 0 重来 */
  startedAt: number
  listeners: Set<Listener>
  last: TaskJob | null
}

/** 按页面 scope 缓存最近一次终态结果：切走再回来时结果仍能回填 */
interface CachedResult {
  jobNo: string
  status: string
  result?: Record<string, unknown> | null
  error?: string
  /** 终态落库时间 */
  at: number
  /** 任务开始时间（用于回填后展示总耗时） */
  startedAt?: number
}

const tracked = new Map<string, Tracked>()
const recent = new Map<string, CachedResult>()
let timer: number | null = null
let recentLoaded = false

function loadRecent() {
  if (recentLoaded) return
  recentLoaded = true
  try {
    const raw = localStorage.getItem(RESULT_KEY)
    if (!raw) return
    const rows = JSON.parse(raw) as (CachedResult & { scope: string })[]
    for (const r of rows) {
      if (r && typeof r.scope === 'string' && r.jobNo) recent.set(r.scope, r)
    }
  } catch {
    /* 忽略坏数据 */
  }
}

function saveRecent() {
  try {
    const rows = [...recent.entries()]
      .map(([scope, r]) => ({ scope, ...r }))
      .slice(-MAX_RECENT)
    localStorage.setItem(RESULT_KEY, JSON.stringify(rows))
  } catch {
    /* 配额错误忽略：结果仍在内存，本次会话内可恢复 */
  }
}

function persist() {
  try {
    const jobs = [...tracked.values()].map((t) => ({
      job_no: t.jobNo,
      kind: t.kind,
      label: t.label,
      started_at: t.startedAt,
    }))
    localStorage.setItem(STORAGE_KEY, JSON.stringify(jobs))
  } catch {
    /* 配额错误忽略：任务仍在后端跑，只是刷新后无法自动恢复订阅 */
  }
}

function restore() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    if (!raw) return
    const jobs = JSON.parse(raw) as {
      job_no: string
      kind: string
      label: string
      started_at?: number
    }[]
    for (const j of jobs) {
      if (!tracked.has(j.job_no)) {
        tracked.set(j.job_no, {
          jobNo: j.job_no, kind: j.kind, label: j.label,
          startedAt: typeof j.started_at === 'number' ? j.started_at : Date.now(),
          listeners: new Set(), last: null,
        })
      }
    }
  } catch {
    /* 忽略坏数据 */
  }
}

const TERMINAL = new Set(['success', 'failed'])

async function pollOne(t: Tracked) {
  try {
    const job = await api.task(t.jobNo)
    t.last = job
    for (const fn of t.listeners) {
      try { fn(job) } catch { /* 单个订阅者异常不影响其它 */ }
    }
    if (TERMINAL.has(job.status)) {
      // 终态结果按 scope 缓存：页面卸载后切回来仍能拿到结果
      recent.set(t.label, {
        jobNo: t.jobNo,
        status: job.status,
        result: job.result ?? null,
        error: job.error || undefined,
        at: Date.now(),
        startedAt: t.startedAt,
      })
      saveRecent()
      tracked.delete(t.jobNo)
      persist()
    }
  } catch {
    /* 网络抖动：下次轮询重试，不误判失败 */
  }
}

function tick() {
  for (const t of [...tracked.values()]) {
    void pollOne(t)
  }
}

function ensureTimer() {
  if (timer !== null) return
  timer = window.setInterval(() => {
    if (tracked.size === 0) {
      if (timer !== null) window.clearInterval(timer)
      timer = null
      return
    }
    tick()
  }, POLL_MS)
}

/** 提交异步任务：立即返回 job_no；后端 worker 真正执行。 */
export async function submitJob(
  kind: string,
  params: Record<string, unknown> = {},
  label = '',
): Promise<string> {
  const job = await api.submitTask(kind, params)
  tracked.set(job.job_no, {
    jobNo: job.job_no, kind, label, startedAt: Date.now(), listeners: new Set(), last: job,
  })
  persist()
  ensureTimer()
  // 立即拉一次，让状态尽快从 queued 变成 running
  void tick()
  return job.job_no
}

/**
 * 订阅任务状态。立即用已知状态回调一次；刷新页面后若 job 仍在跑，
 * 会从 localStorage 恢复并继续轮询，直到终态。返回取消订阅函数。
 */
export function watchJob(jobNo: string, cb: Listener): () => void {
  const t = tracked.get(jobNo)
  if (!t) return () => {}
  t.listeners.add(cb)
  if (t.last) cb(t.last)
  else void pollOne(t)
  ensureTimer()
  return () => { t.listeners.delete(cb) }
}

/** 页面卸载后不再需要订阅时调用（任务本身继续在后端跑，不受影响）。 */
export function unwatchJob(jobNo: string, cb: Listener): void {
  tracked.get(jobNo)?.listeners.delete(cb)
}

/** 把后端的 "YYYY-MM-DD HH:MM:SS" / ISO 时间转成毫秒；解析不出来返回 0。 */
export function parseTs(s?: string | null): number {
  if (!s) return 0
  const t = Date.parse(String(s).replace(' ', 'T'))
  return Number.isNaN(t) ? 0 : t
}

/** 由缓存构造一个终态 TaskJob，供页面直接回填结果。 */
function jobFromCache(cached: CachedResult, kind: string): TaskJob {
  const startedAt = cached.startedAt || cached.at
  return {
    job_no: cached.jobNo,
    kind,
    kind_label: '',
    status: cached.status,
    queue: '',
    worker: '',
    celery_task_id: '',
    duration_ms: Math.max(0, cached.at - startedAt),
    created_at: new Date(startedAt).toISOString(),
    started_at: new Date(startedAt).toISOString(),
    finished_at: new Date(cached.at).toISOString(),
    error: cached.error ?? '',
    params: {},
    result: cached.result ?? null,
  } as TaskJob
}

/**
 * 按 job_no 恢复单个任务（助手页用）。
 *
 * 与 watchJob 的区别：任务若在页面卸载期间已完成，会被从 tracked 删除并存入 recent，
 * 此时 watchJob 找不到任务会直接返回空函数，导致消息永远卡在 running。
 * 这里先查 recent 缓存；缓存未命中则重新纳入 tracked 轮询（后端是真实状态源）。
 */
export function resumeJobByNo(jobNo: string, cb: Listener): () => void {
  // 自己保证模块状态已从 localStorage 恢复，不依赖 App 挂载时的 initJobs 先跑
  // （懒加载页面可能晚于/早于 App 的 effect，靠时序会偶发"任务明明在跑却显示旧结果"）
  initJobs()
  loadRecent()
  if (tracked.has(jobNo)) return watchJob(jobNo, cb)

  const cached = [...recent.values()].find((r) => r.jobNo === jobNo)
  if (cached) {
    cb(jobFromCache(cached, 'master_agent'), { cached: true })
    return () => {}
  }

  // 任务可能仍在后端跑（只是 tracked 被清空）：重新纳入轮询
  tracked.set(jobNo, {
    jobNo,
    kind: 'master_agent',
    label: 'assistant-resume',
    startedAt: Date.now(),
    listeners: new Set(),
    last: null,
  })
  persist()
  ensureTimer()
  return watchJob(jobNo, cb)
}

/** 该 scope 是否还有在跑的任务（页面挂载时先据此点亮 loading，避免首帧空白）。 */
export function isScopeRunning(scope: string): boolean {
  for (const t of tracked.values()) {
    if (t.label !== scope) continue
    if (!t.last) return true
    if (!TERMINAL.has(t.last.status)) return true
  }
  return false
}

/**
 * 该 scope 当前任务的本地提交时间戳（毫秒）。
 * 这是"切页面回来计时接着走"的基准：任务提交时记在本机，
 * 比后端 created_at 可靠（后端 created_at 是 UTC 裸时间，与本地的 started_at 混用）。
 */
export function scopeStartedAt(scope: string): number {
  for (const t of tracked.values()) {
    if (t.label === scope) return t.startedAt
  }
  return 0
}

/**
 * 按页面 scope 恢复任务：
 * - 若该 scope 还有在跑的任务 → 继续订阅，直到终态；
 * - 否则用最近一次终态结果立即回调，让切回页面的用户看到结果。
 */
export function resumeJob(scope: string, cb: Listener): () => void {
  initJobs()
  loadRecent()
  const active = [...tracked.values()].find((t) => t.label === scope)
  if (active) return watchJob(active.jobNo, cb)

  const cached = recent.get(scope)
  if (cached) cb(jobFromCache(cached, 'specialist_agent'), { cached: true })
  return () => {}
}

/** 恢复模块单例（页面首次加载时调用一次即可；幂等）。 */
export function initJobs() {
  loadRecent()
  if (tracked.size > 0) return
  restore()
  if (tracked.size > 0) {
    ensureTimer()
    tick()
  }
}
