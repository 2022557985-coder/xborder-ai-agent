import * as React from 'react'
import { useSearchParams } from 'react-router-dom'
import {
  AlertTriangle, Check, CheckCircle2, Clipboard, Loader2, RefreshCw, Search, Sparkles, Wand2,
} from 'lucide-react'
import { api } from '@/lib/api/endpoints'
import type { AgentInfo, AgentResult, ListingCheck, ProductRow } from '@/lib/api/types'
import { useAsync, useDebounced, usePersistentState } from '@/lib/hooks'
import { useAgentJob } from '@/lib/useAgentJob'
import { PageHeader } from '@/components/layout/PageHeader'
import { Badge, Button, Chip, Hint, Input, Select } from '@/components/ui/primitives'
import { useToast } from '@/components/ui/overlay'
import { ProductAvatar, SkuLink } from '@/components/domain'
import { duration, money } from '@/lib/format'
import { cn } from '@/lib/utils'

interface ListingCopy {
  title?: string
  bullets?: string[]
  keywords?: string[]
  title_cn?: string
  target_language?: string
  note?: string
  sku?: string
}

const LANGS = [
  { value: 'English', label: 'English（US/UK）' },
  { value: 'German', label: 'Deutsch（DE）' },
  { value: 'Japanese', label: '日本語（JP）' },
]

const ISSUE_TONE = (level: string) =>
  level === 'error' || level === 'high' ? 'danger' : level === 'warning' || level === 'medium' ? 'warning' : 'info'

export default function Listing() {
  const toast = useToast()
  const [params, setParams] = useSearchParams()
  const [kw, setKw] = React.useState('')
  const q = useDebounced(kw, 250)
  const [productId, setProductId] = React.useState<number | null>(null)
  const [language, setLanguage] = usePersistentState('listing:language', 'English')
  const { run: runAgentJob, running, elapsed } = useAgentJob(
    'listing',
    (res, err, meta) => {
      if (!res) {
        toast.error('生成失败', err || '后台任务失败')
        return
      }
      setResult(res)
      // 缓存回填的旧结果不再提示，避免每次进入页面都弹一次"已生成"
      if (meta?.cached) return
      if (res.status === 'success') {
        toast.success('文案已生成', res.llm_used ? '由大模型生成' : '模型未启用，当前为模板生成')
      } else {
        toast.error('生成失败', res.error || 'Agent 未返回结果')
      }
    },
  )
  const [result, setResult] = React.useState<AgentResult | null>(null)
  const [copiedKey, setCopiedKey] = React.useState<string | null>(null)

  const products = useAsync<{ total: number; items: ProductRow[] }>(
    () => api.products({ keyword: q, limit: 40 }),
    [q],
  )
  const agents = useAsync<AgentInfo[]>(() => api.agents(), [])
  const check = useAsync<ListingCheck>(
    async () => (productId ? api.listingCheck(productId) : Promise.resolve(null as unknown as ListingCheck)),
    [productId],
  )

  const selected = (products.data?.items ?? []).find((p) => p.id === productId) ?? null
  const copy = (result?.data?.copy ?? {}) as ListingCopy
  const agentMeta = (agents.data ?? []).find((a) => a.name === 'listing')

  React.useEffect(() => {
    const pid = params.get('product')
    if (pid) setProductId(Number(pid))
  }, [params])

  const pick = (id: number) => {
    setProductId(id)
    setResult(null)
    setParams({ product: String(id) })
  }

  const generate = async () => {
    if (!productId) {
      toast.warning('先选一个商品', '左侧列表里点选商品后再生成')
      return
    }
    setResult(null)
    runAgentJob('listing', { product_id: productId, language })
  }

  const copyText = async (key: string, text: string) => {
    try {
      await navigator.clipboard.writeText(text)
      setCopiedKey(key)
      setTimeout(() => setCopiedKey(null), 1600)
    } catch {
      toast.error('复制失败', '浏览器拒绝了剪贴板权限')
    }
  }

  return (
    <>
      <PageHeader
        title="Listing 优化"
        description="左侧选商品，中间看检查项与生成结果，右侧是 Agent 执行状态；未接入模型时标题与卖点为模板生成，会在结果里标注"
        actions={
          <div className="flex items-center gap-2">
            <Select value={language} onChange={(e) => setLanguage(e.target.value)} className="h-9 w-[168px] text-xs">
              {LANGS.map((l) => (
                <option key={l.value} value={l.value}>
                  {l.label}
                </option>
              ))}
            </Select>
            <Button
              variant="primary"
              size="md"
              loading={running}
              leftIcon={<Sparkles className="h-3.5 w-3.5" />}
              onClick={generate}
              disabled={!productId}
            >
              生成文案
            </Button>
          </div>
        }
      />

      <div className="grid grid-cols-1 gap-3 xl:grid-cols-12">
        {/* 左：商品选择 */}
        <aside className="card flex h-[calc(100vh-220px)] min-h-[520px] flex-col overflow-hidden xl:col-span-3">
          <div className="border-b border-line p-2.5">
            <div className="relative">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-muted" />
              <Input value={kw} onChange={(e) => setKw(e.target.value)} placeholder="搜索商品 / SKU" className="h-8 pl-8 text-xs" />
            </div>
          </div>
          <div className="flex-1 overflow-y-auto p-1.5">
            {products.loading && !products.data ? (
              <p className="py-6 text-center text-2xs text-ink-muted">加载商品…</p>
            ) : (products.data?.items ?? []).length === 0 ? (
              <p className="py-6 text-center text-2xs text-ink-muted">没有匹配的商品</p>
            ) : (
              (products.data?.items ?? []).map((p) => (
                <button
                  key={p.id}
                  onClick={() => pick(p.id)}
                  className={cn(
                    'flex w-full items-start gap-2 rounded-md px-2 py-1.5 text-left transition-colors',
                    p.id === productId ? 'bg-brand-soft' : 'hover:bg-[#f7f8fa]',
                  )}
                >
                  <ProductAvatar title={p.title} size={26} />
                  <span className="min-w-0 flex-1">
                    <span
                      className={cn(
                        'block truncate text-xs',
                        p.id === productId ? 'font-medium text-brand-ink' : 'text-ink-soft',
                      )}
                      title={p.title}
                    >
                      {p.title}
                    </span>
                    <span className="block font-mono text-2xs text-ink-muted">
                      {p.sku} · {p.market} · {money(p.price_usd)}
                    </span>
                  </span>
                </button>
              ))
            )}
          </div>
          <div className="border-t border-line px-2.5 py-2 text-2xs text-ink-muted">
            共 {products.data?.total ?? 0} 个商品，显示前 40 个
          </div>
        </aside>

        {/* 中：检查 + 文案 */}
        <section className="flex h-[calc(100vh-220px)] min-h-[520px] flex-col gap-3 overflow-y-auto xl:col-span-5">
          <div className="card p-4">
            <p className="text-2xs text-ink-muted">当前商品</p>
            {selected ? (
              <>
                <p className="mt-1 text-sm font-semibold leading-6 text-ink">{selected.title}</p>
                <div className="mt-1.5 flex flex-wrap items-center gap-1.5">
                  <Chip>
                    <SkuLink id={selected.id} sku={selected.sku} />
                  </Chip>
                  <Chip>{selected.market}</Chip>
                  <Badge tone="neutral">{selected.category}</Badge>
                  <span className="text-2xs text-ink-muted">
                    {money(selected.price_usd)} · 评分 {selected.rating.toFixed(2)}
                  </span>
                </div>
              </>
            ) : (
              <p className="mt-2 text-xs text-ink-muted">从左侧选择一个商品，或用 ⌘K 搜索 SKU</p>
            )}
          </div>

          <div className="card">
            <div className="flex items-center justify-between border-b border-line px-4 py-2.5">
              <div>
                <h3 className="text-sm font-semibold text-ink">上架资料检查</h3>
                <p className="text-2xs text-ink-muted">来自 /api/products/{'{id}'}/listing-check</p>
              </div>
              <Button size="sm" variant="ghost" leftIcon={<RefreshCw className="h-3 w-3" />} onClick={check.reload} disabled={!productId}>
                重新检查
              </Button>
            </div>
            <div className="p-4">
              {!productId ? (
                <p className="py-6 text-center text-2xs text-ink-muted">未选择商品</p>
              ) : check.loading ? (
                <p className="py-6 text-center text-2xs text-ink-muted">检查中…</p>
              ) : check.data ? (
                <>
                  <div className="mb-2 flex items-center gap-2">
                    <Badge tone={check.data.can_publish ? 'success' : 'danger'} dot>
                      {check.data.can_publish ? '可以上架' : '存在阻塞项，不可上架'}
                    </Badge>
                    <span className="text-2xs text-ink-muted">{check.data.issues.length} 个问题</span>
                  </div>
                  {check.data.issues.length === 0 ? (
                    <p className="flex items-center gap-1.5 rounded-md bg-success-soft px-3 py-2 text-2xs text-success">
                      <CheckCircle2 className="h-3.5 w-3.5" /> 标题、卖点、图片、关键词都完整
                    </p>
                  ) : (
                    <ul className="space-y-1.5">
                      {check.data.issues.map((iss, i) => (
                        <li key={`${iss.item}-${i}`} className="flex items-start gap-2 rounded-md border border-line px-2.5 py-1.5">
                          <AlertTriangle
                            className={cn(
                              'mt-0.5 h-3 w-3 shrink-0',
                              iss.level === 'error' ? 'text-danger' : iss.level === 'warn' ? 'text-warning' : 'text-ink-muted',
                            )}
                          />
                          <span className="min-w-0 text-2xs leading-5 text-ink-soft">
                            <span className="font-medium text-ink">{iss.item}：</span>
                            {iss.msg}
                          </span>
                        </li>
                      ))}
                    </ul>
                  )}
                </>
              ) : (
                <p className="py-6 text-center text-2xs text-ink-muted">选择商品后自动检查</p>
              )}
            </div>
          </div>

          <div className="card flex-1">
            <div className="flex items-center justify-between border-b border-line px-4 py-2.5">
              <div>
                <h3 className="text-sm font-semibold text-ink">AI 生成结果</h3>
                <p className="text-2xs text-ink-muted">
                  {result
                    ? `${result.llm_used ? '大模型生成' : '模板生成'} · ${duration(result.duration_ms)}`
                    : '尚未生成，点右上角「生成文案」'}
                </p>
              </div>
              {result && (
                <Button
                  size="sm"
                  variant="ghost"
                  leftIcon={copiedKey === 'all' ? <Check className="h-3 w-3" /> : <Clipboard className="h-3 w-3" />}
                  onClick={() =>
                    copyText(
                      'all',
                      [
                        `Title: ${copy.title ?? ''}`,
                        copy.title_cn ? `中文标题: ${copy.title_cn}` : '',
                        '',
                        'Bullets:',
                        ...(copy.bullets ?? []).map((b, i) => `${i + 1}. ${b}`),
                        '',
                        `Keywords: ${(copy.keywords ?? []).join(', ')}`,
                      ]
                        .filter(Boolean)
                        .join('\n'),
                    )
                  }
                >
                  {copiedKey === 'all' ? '已复制' : '复制全部'}
                </Button>
              )}
            </div>
            <div className="p-4">
              {running ? (
                <div className="py-10 text-center">
                  <Loader2 className="mx-auto h-5 w-5 animate-spin text-brand" />
                  <p className="mt-2 text-xs text-ink-soft">后台生成中… {elapsed}s</p>
                  <p className="mt-1 text-2xs text-ink-muted">
                    任务在服务端执行，可切换页面或做其它操作；完成后结果会回到这里
                  </p>
                </div>
              ) : !result ? (
                <div className="py-10 text-center">
                  <Wand2 className="mx-auto h-5 w-5 text-ink-muted" />
                  <p className="mt-2 text-xs text-ink-soft">还没有生成结果</p>
                  <p className="mt-1 text-2xs text-ink-muted">生成后会给出标题、5 条卖点与 10 个关键词</p>
                </div>
              ) : (
                <div className="space-y-3">
                  <div>
                    <div className="mb-1 flex items-center justify-between">
                      <p className="text-2xs font-semibold text-ink">标题（{copy.target_language ?? language}）</p>
                      <button
                        onClick={() => copyText('title', copy.title ?? '')}
                        className="text-2xs text-brand hover:text-brand-hover"
                      >
                        {copiedKey === 'title' ? '已复制' : '复制'}
                      </button>
                    </div>
                    <p className="rounded-md bg-surface-muted px-3 py-2 text-xs leading-5 text-ink">{copy.title ?? '—'}</p>
                    {copy.title_cn && <p className="mt-1 text-2xs text-ink-muted">中文回译：{copy.title_cn}</p>}
                  </div>

                  {(copy.bullets ?? []).length > 0 && (
                    <div>
                      <p className="mb-1 text-2xs font-semibold text-ink">五点描述</p>
                      <ol className="space-y-1">
                        {(copy.bullets ?? []).map((b, i) => (
                          <li key={i} className="flex gap-2 rounded-md border border-line px-2.5 py-1.5">
                            <span className="tnum shrink-0 text-2xs font-semibold text-ink-muted">{i + 1}</span>
                            <span className="text-2xs leading-5 text-ink-soft">{b}</span>
                          </li>
                        ))}
                      </ol>
                    </div>
                  )}

                  {(copy.keywords ?? []).length > 0 && (
                    <div>
                      <p className="mb-1 text-2xs font-semibold text-ink">关键词（{copy.keywords?.length}）</p>
                      <div className="flex flex-wrap gap-1.5">
                        {(copy.keywords ?? []).map((k, i) => (
                          <Chip key={i} className="font-sans">
                            {k}
                          </Chip>
                        ))}
                      </div>
                    </div>
                  )}

                  {copy.note && (
                    <p className="flex items-start gap-1.5 rounded-md bg-warning-soft px-2.5 py-2 text-2xs leading-5 text-warning">
                      <AlertTriangle className="mt-0.5 h-3 w-3 shrink-0" />
                      {copy.note}
                    </p>
                  )}
                </div>
              )}
            </div>
          </div>
        </section>

        {/* 右：Agent 状态 */}
        <aside className="flex h-[calc(100vh-220px)] min-h-[520px] flex-col gap-3 overflow-y-auto xl:col-span-4">
          <div className="card p-4">
            <p className="mb-2 flex items-center gap-1.5 text-sm font-semibold text-ink">
              <Sparkles className="h-3.5 w-3.5 text-brand" /> Agent 状态
            </p>
            <div className="space-y-1.5 text-2xs">
              <Row k="Agent" v="商品内容 Agent（listing）" />
              <Row k="状态" v={running ? '执行中' : result ? (result.status === 'success' ? '成功' : '失败') : '待运行'} />
              <Row k="耗时" v={result ? duration(result.duration_ms) : running ? `${elapsed}s` : '—'} />
              <Row k="目标语言" v={language} />
              <Row k="成稿方式" v={result ? (result.llm_used ? 'Qwen 生成' : '模板生成') : '—'} />
            </div>
            <div className="mt-2 border-t border-line pt-2">
              <p className="text-2xs text-ink-muted">可用工具</p>
              <div className="mt-1 flex flex-wrap gap-1">
                {(agentMeta?.tools ?? []).map((t) => (
                  <Chip key={t} className="font-sans">
                    {t}
                  </Chip>
                ))}
              </div>
            </div>
          </div>

          <div className="card p-4">
            <p className="mb-2 text-sm font-semibold text-ink">工具调用</p>
            {!result?.tool_calls?.length ? (
              <p className="text-2xs leading-5 text-ink-muted">
                运行后这里会显示每次工具调用的耗时与结果。
              </p>
            ) : (
              <div className="space-y-1.5">
                {result.tool_calls.map((t, i) => (
                  <div key={i} className="rounded-md bg-surface-muted px-2 py-1.5">
                    <div className="flex items-center justify-between">
                      <span className="truncate font-mono text-2xs text-ink">{t.tool ?? t.name}</span>
                      <span className={cn('text-2xs', t.ok === false ? 'text-danger' : 'text-success')}>
                        {t.ok === false ? '失败' : '成功'}
                      </span>
                    </div>
                    <p className="text-2xs text-ink-muted">{duration(t.duration_ms)}</p>
                  </div>
                ))}
              </div>
            )}
          </div>

          <div className="card p-4">
            <p className="mb-2 text-sm font-semibold text-ink">证据与建议</p>
            {!result ? (
              <p className="text-2xs text-ink-muted">暂无</p>
            ) : (
              <>
                <ul className="space-y-1">
                  {(result.evidence ?? []).map((e, i) => (
                    <li key={i} className="text-2xs leading-5 text-ink-soft">
                      · {e}
                    </li>
                  ))}
                </ul>
                {(result.recommendations ?? []).length > 0 && (
                  <ul className="mt-2 space-y-1 border-t border-line pt-2">
                    {result.recommendations.map((r, i) => (
                      <li key={i} className="text-2xs leading-5 text-brand-ink">
                        → {r}
                      </li>
                    ))}
                  </ul>
                )}
              </>
            )}
          </div>

          <div className="card p-4">
            <p className="mb-1.5 text-sm font-semibold text-ink">使用说明</p>
            <p className="text-2xs leading-5 text-ink-muted">
              生成结果只用于人工复核，不会自动写回商品表，也不会调用 Amazon 接口。
              需要真正上架，请到「商品发布管理」执行，那里会先做一次阻塞项检查。
            </p>
            <Hint content="模型不可用时仍会返回模板文案，但会明确标注「未使用大模型」，不会伪装成 AI 生成">
              <span className="mt-2 inline-block cursor-help text-2xs text-brand underline decoration-dotted">
                为什么有时标注「模板生成」？
              </span>
            </Hint>
          </div>
        </aside>
      </div>
    </>
  )
}

function Row({ k, v }: { k: string; v: React.ReactNode }) {
  return (
    <div className="flex items-center justify-between gap-2">
      <span className="text-ink-muted">{k}</span>
      <span className="truncate font-medium text-ink">{v}</span>
    </div>
  )
}
