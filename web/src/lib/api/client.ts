/**
 * HTTP 客户端：全站唯一出网口。
 * 组件不允许直接 fetch，只允许调 endpoints.ts 里的函数。
 */

const BASE = (import.meta.env.VITE_API_BASE as string | undefined) ?? ''

export class ApiError extends Error {
  status: number
  detail: string
  path: string
  /** 后端返回的原始 detail。409 这类业务拒绝会带结构化字段，界面要用它而不是字符串。 */
  payload: unknown
  constructor(status: number, detail: string, path: string, payload?: unknown) {
    super(`${status} ${detail}`)
    this.name = 'ApiError'
    this.status = status
    this.detail = detail
    this.path = path
    this.payload = payload
  }
  /** 用户可读的错误说明，页面直接用这个展示 */
  get friendly() {
    const msg = (this.payload as { message?: string } | null)?.message
    if (typeof msg === 'string' && msg) return msg
    if (this.status === 0) return '无法连接后端服务，请确认 API 已启动（uvicorn app.api.main:app --port 8000）'
    if (this.status === 404) return `资源不存在：${this.detail || this.path}`
    if (this.status === 409) return this.detail || '操作被业务规则拒绝'
    if (this.status === 503) return `服务暂不可用：${this.detail}`
    if (this.status >= 500) return `服务端异常（${this.status}）：${this.detail}`
    return this.detail || `请求失败（${this.status}）`
  }
}

type Query = Record<string, string | number | boolean | undefined | null>

export function toQuery(q?: Query): string {
  if (!q) return ''
  const p = new URLSearchParams()
  Object.entries(q).forEach(([k, v]) => {
    if (v !== undefined && v !== null && v !== '') p.set(k, String(v))
  })
  const s = p.toString()
  return s ? `?${s}` : ''
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response
  try {
    res = await fetch(`${BASE}${path}`, {
      headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
      ...init,
    })
  } catch (e) {
    throw new ApiError(0, e instanceof Error ? e.message : 'network error', path)
  }

  const text = await res.text()
  let body: unknown = null
  if (text) {
    try {
      body = JSON.parse(text)
    } catch {
      body = text
    }
  }

  if (!res.ok) {
    const detail =
      (body as { detail?: unknown })?.detail ??
      (typeof body === 'string' ? body : '') ??
      res.statusText
    const payload = typeof detail === 'object' ? detail : undefined
    throw new ApiError(
      res.status,
      typeof detail === 'string' ? detail : JSON.stringify(detail),
      path,
      payload,
    )
  }
  return body as T
}

export const http = {
  get: <T>(path: string, q?: Query) => request<T>(`${path}${toQuery(q)}`),
  post: <T>(path: string, body?: unknown) =>
    request<T>(path, { method: 'POST', body: body === undefined ? undefined : JSON.stringify(body) }),
}
