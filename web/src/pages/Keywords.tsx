import * as React from 'react'
import {
  Check, Clipboard, Info, RefreshCw, Search, Sparkles,
} from 'lucide-react'
import { api } from '@/lib/api/endpoints'
import type { AgentResult, ProductRow } from '@/lib/api/types'
import { useAsync, useDebounced, usePersistentState } from '@/lib/hooks'
import { useAgentJob } from '@/lib/useAgentJob'
import { PageHeader, Section, StatStrip } from '@/components/layout/PageHeader'
import { Badge, Button, Chip, EmptyState, Hint, Input, Progress, Select } from '@/components/ui/primitives'
import { useToast } from '@/components/ui/overlay'
import { DataTable, type Column } from '@/components/ui/table'
import { ProductAvatar, SkuLink } from '@/components/domain'
import { money } from '@/lib/format'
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

interface KwRow {
  kw: string
  inTitle: boolean
  inBullets: boolean
  len: number
  where: '标题' | '卖点' | '未覆盖'
  advice: string
}

const LANGS = [
  { value: 'English', label: 'English（US/UK）' },
  { value: 'German', label: 'Deutsch（DE）' },
  { value: 'Japanese', label: '日本語（JP）' },
]

const TITLE_LIMIT = 180

export default function Keywords() {
  const toast = useToast()
  const [kw, setKw] = React.useState('')
  const q = useDebounced(kw, 250)
  const [productId, setProductId] = usePersistentState<number | null>('keywords:product', null)
  const [language, setLanguage] = usePersistentState('keywords:language', 'English')
  const { run: runAgentJob, running, elapsed } = useAgentJob(
    'keywords',
    (res, err, meta) => {
      if (!res) {
        toast.error('生成失败', err || '后台任务失败')
        return
      }
      setResult(res)
      // 缓存回填的旧结果不再提示，避免每次进入页面都弹一次"已生成"
      if (meta?.cached) return
      if (res.status === 'success') {
        const n = ((res.data?.copy ?? {}) as ListingCopy).keywords?.length ?? 0
        toast.success('关键词已生成', `${n} 个关键词 · ${res.llm_used ? '大模型生成' : '模板生成'}`)
      } else {
        toast.error('生成失败', res.error || 'Agent 未返回结果')
      }
    },
  )
  const [result, setResult] = React.useState<AgentResult | null>(null)
  const [copied, setCopied] = React.useState<string | null>(null)

  const products = useAsync<{ total: number; items: ProductRow[] }>(
    () => api.products({ keyword: q, limit: 40 }),
    [q],
  )

  const items = products.data?.items ?? []
  const selected = items.find((p) => p.id === productId) ?? null
  const copy = (result?.data?.copy ?? {}) as ListingCopy

  const rows: KwRow[] = React.useMemo(() => {
    const title = (copy.title ?? '').toLowerCase()
    const bullets = (copy.bullets ?? []).map((b) => b.toLowerCase())
    return (copy.keywords ?? []).map((k) => {
      const kk = k.toLowerCase()
      const inTitle = !!title && title.includes(kk)
      const inBullets = bullets.some((b) => b.includes(kk))
      return {
        kw: k,
        inTitle,
        inBullets,
        len: k.length,
        where: inTitle ? '标题' : inBullets ? '卖点' : '未覆盖',
        advice: inTitle
          ? '已被标题覆盖'
          : inBullets
            ? '仅出现在卖点，可考虑前移到标题'
            : k.length > 24
              ? '偏长，建议精简后再补进五点'
              : '未覆盖，建议补进五点或后台搜索词',
      }
    })
  }, [copy])

  const inTitle = rows.filter((r) => r.inTitle).length
  const onlyBullets = rows.filter((r) => !r.inTitle && r.inBullets).length
  const missing = rows.filter((r) => r.where === '未覆盖')
  const titleLen = (copy.title ?? '').length

  function generate() {
    if (!productId) {
      toast.warning('先选一个商品', '左侧列表里点选商品后再生成关键词')
      return
    }
    setResult(null)
    runAgentJob('listing', { product_id: productId, language })
  }

  async function copyText(key: string, text: string, label: string) {
    if (!text) return
    try {
      await navigator.clipboard.writeText(text)
      setCopied(key)
      setTimeout(() => setCopied(null), 1600)
      toast.success(`${label}已复制`, `${text.length} 个字符`)
    } catch {
      toast.error('复制失败', '浏览器拒绝了剪贴板权限')
    }
  }

  const columns: Column<KwRow>[] = [
    {
      key: 'kw',
      header: '关键词',
      value: (r) => r.kw,
      render: (r) => <span className="font-mono text-xs text-ink">{r.kw}</span>,
    },
    {
      key: 'where',
      header: '覆盖位置',
      width: 104,
      value: (r) => r.where,
      render: (r) => (
        <Badge tone={r.where === '标题' ? 'success' : r.where === '卖点' ? 'warning' : 'neutral'}>{r.where}</Badge>
      ),
    },
    {
      key: 'len',
      header: '字符数',
      align: 'right',
      width: 76,
      sortable: true,
      value: (r) => r.len,
      render: (r) => <span className="tnum text-2xs text-ink-soft">{r.len}</span>,
    },
    {
      key: 'advice',
      header: '建议',
      value: (r) => r.advice,
      render: (r) => <span className="text-2xs leading-4 text-ink-muted">{r.advice}</span>,
    },
    {
      key: 'act',
      header: '',
      width: 64,
      align: 'right',
      render: (r) => (
        <Button
          variant="ghost"
          size="sm"
          onClick={(e) => {
            e.stopPropagation()
            copyText(`kw-${r.kw}`, r.kw, '关键词')
          }}
        >
          {copied === `kw-${r.kw}` ? <Check className="h-3 w-3 text-success" /> : <Clipboard className="h-3 w-3" />}
        </Button>
      ),
    },
  ]

  return (
    <>
      <PageHeader
        title="关键词研究"
        description="关键词来自商品内容 Agent 的真实生成结果，覆盖位置由本页对标题与五点描述做字符串比对得出；搜索量、竞争度需要接入第三方关键词工具，当前未接入，因此不展示这两项。"
        meta={
          <>
            <Badge tone="neutral">数据源 /api/agents/listing/run</Badge>
            {copy.note && (
              <Hint content={copy.note}>
                <span className="flex cursor-help items-center gap-1 text-2xs text-warning">
                  <Info className="h-3 w-3" />
                  模板生成（未调用大模型）
                </span>
              </Hint>
            )}
          </>
        }
        actions={
          <>
            <Select
              value={language}
              onChange={(e) => setLanguage(e.target.value)}
              className="w-[168px]"
              aria-label="目标语言"
            >
              {LANGS.map((l) => (
                <option key={l.value} value={l.value}>
                  {l.label}
                </option>
              ))}
            </Select>
            <Button size="sm" onClick={generate} loading={running} disabled={!productId}>
              <Sparkles className="h-3.5 w-3.5" />
              {result ? '重新生成' : '生成关键词'}
            </Button>
          </>
        }
      />

      <div className="grid grid-cols-1 gap-4 xl:grid-cols-4">
        <Section
          title="选择商品"
          description={`共 ${products.data?.total ?? 0} 个 SKU`}
          className="xl:col-span-1"
          noBorder
          bodyClassName="p-0"
        >
          <div className="border-b border-line p-2.5">
            <div className="relative">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-muted" />
              <Input
                value={kw}
                onChange={(e) => setKw(e.target.value)}
                placeholder="搜索 SKU / 标题"
                className="h-8 pl-8 text-xs"
              />
            </div>
          </div>
          <div className="max-h-[560px] overflow-y-auto">
            {products.loading && !products.data ? (
              <div className="space-y-2 p-2.5">
                {Array.from({ length: 6 }).map((_, i) => (
                  <div key={i} className="h-12 animate-pulse rounded-md bg-[#f6f7f9]" />
                ))}
              </div>
            ) : items.length ? (
              items.map((p) => {
                const active = p.id === productId
                return (
                  <button
                    key={p.id}
                    type="button"
                    onClick={() => {
                      setProductId(p.id)
                      setResult(null)
                    }}
                    className={cn(
                      'flex w-full items-center gap-2.5 border-b border-line/70 px-2.5 py-2 text-left transition-colors last:border-0',
                      active ? 'bg-brand-soft/60' : 'hover:bg-[#fafbfc]',
                    )}
                  >
                    <ProductAvatar title={p.title} market={p.market} size={28} />
                    <div className="min-w-0 flex-1">
                      <p className="truncate text-2xs font-medium text-ink" title={p.title}>
                        {p.title}
                      </p>
                      <p className="mt-0.5 flex items-center gap-1.5 text-2xs text-ink-muted">
                        <span className="font-mono">{p.sku}</span>
                        <span>·</span>
                        <span>{money(p.price_usd)}</span>
                      </p>
                    </div>
                  </button>
                )
              })
            ) : (
              <EmptyState compact title="没有匹配的商品" description="换个关键词试试" />
            )}
          </div>
        </Section>

        <div className="space-y-4 xl:col-span-3">
          <StatStrip
            items={[
              { label: '关键词总数', value: rows.length || '—' },
              { label: '标题命中', value: rows.length ? inTitle : '—', tone: 'positive' },
              { label: '仅卖点命中', value: rows.length ? onlyBullets : '—' },
              {
                label: '未覆盖',
                value: rows.length ? missing.length : '—',
                tone: missing.length ? 'warning' : 'default',
              },
              {
                label: '标题字符',
                value: titleLen ? `${titleLen} / ${TITLE_LIMIT}` : '—',
                tone: titleLen > TITLE_LIMIT ? 'negative' : 'default',
              },
            ]}
          />

          {!productId ? (
            <Section title="关键词分析" description="先从左侧选择一个商品">
              <EmptyState
                title="还没有选择商品"
                description="选中商品后点击右上角「生成关键词」，系统会调用商品内容 Agent 产出标题、五点与关键词，并在这里做覆盖分析"
              />
            </Section>
          ) : running ? (
            <Section
              title={
                <span className="flex items-center gap-1.5">
                  后台生成中 ·
                  {selected ? <SkuLink id={selected.id} sku={selected.sku} /> : `商品 #${productId}`}
                </span>
              }
              description={`任务在服务端执行，已运行 ${elapsed}s；可切换页面，完成后结果会回到这里`}
            >
              <div className="space-y-3">
                <div className="h-3 w-1/4 animate-pulse rounded bg-[#eef0f4]" />
                <div className="h-24 animate-pulse rounded bg-[#eef0f4]" />
                <div className="h-3 w-1/2 animate-pulse rounded bg-[#eef0f4]" />
              </div>
            </Section>
          ) : !result ? (
            <Section
              title={
                <span className="flex items-center gap-1.5">
                  {selected ? <SkuLink id={selected.id} sku={selected.sku} /> : `商品 #${productId}`}
                  <span className="text-ink-muted">· 待生成</span>
                </span>
              }
              description={selected?.title}
            >
              <EmptyState
                title="尚未生成关键词"
                description="点击右上角「生成关键词」调用 Agent；未配置大模型时使用模板生成，结果里会明确标注"
                action={
                  <Button size="sm" onClick={generate}>
                    <Sparkles className="h-3.5 w-3.5" />
                    立即生成
                  </Button>
                }
              />
            </Section>
          ) : (
            <>
              <Section
                title={
                  <span className="flex items-baseline gap-1.5">
                    关键词覆盖分析
                    {selected && <SkuLink id={selected.id} sku={selected.sku} />}
                  </span>
                }
                description="标题命中的词权重最高；只在卖点出现或完全未覆盖的词，需要人工决定是否补进标题或后台搜索词"
                noBorder
                bodyClassName="p-0"
                actions={
                  <Button
                    variant="secondary"
                    size="sm"
                    onClick={() => copyText('all-kw', (copy.keywords ?? []).join(', '), '全部关键词')}
                  >
                    {copied === 'all-kw' ? <Check className="h-3 w-3 text-success" /> : <Clipboard className="h-3 w-3" />}
                    复制全部
                  </Button>
                }
              >
                <DataTable
                  columns={columns}
                  rows={rows}
                  rowKey={(r) => r.kw}
                  defaultPageSize={10}
                  dense
                  emptyTitle="Agent 未返回关键词"
                  emptyDescription="该商品的关键词列表为空，可换语言重新生成"
                  footnote={
                    rows.length
                      ? `共 ${rows.length} 个关键词：标题覆盖 ${inTitle} 个、仅卖点 ${onlyBullets} 个、未覆盖 ${missing.length} 个。覆盖判断为大小写不敏感的字符串包含匹配。`
                      : undefined
                  }
                />
              </Section>

              <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
                <Section
                  title="标题"
                  description={`${copy.target_language ?? language} · ${titleLen} 字符（上限 ${TITLE_LIMIT}）`}
                  actions={
                    <Button variant="ghost" size="sm" onClick={() => copyText('title', copy.title ?? '', '标题')}>
                      {copied === 'title' ? <Check className="h-3 w-3 text-success" /> : <Clipboard className="h-3 w-3" />}
                    </Button>
                  }
                >
                  <p className="rounded-lg border border-line bg-[#fafbfc] p-3 text-xs leading-6 text-ink">
                    {copy.title || '—'}
                  </p>
                  {copy.title_cn && (
                    <p className="mt-2 text-2xs leading-5 text-ink-muted">中文回译：{copy.title_cn}</p>
                  )}
                  <div className="mt-3">
                    <Progress
                      value={Math.min(100, (titleLen / TITLE_LIMIT) * 100)}
                      tone={titleLen > TITLE_LIMIT ? 'danger' : titleLen > 150 ? 'warning' : 'success'}
                      height={5}
                    />
                    <p className="mt-1 text-2xs text-ink-muted">
                      {titleLen > TITLE_LIMIT
                        ? `超出 ${titleLen - TITLE_LIMIT} 个字符，部分站点会被截断`
                        : `还可再用 ${TITLE_LIMIT - titleLen} 个字符`}
                    </p>
                  </div>
                </Section>

                <Section
                  title="五点描述"
                  description={`${copy.bullets?.length ?? 0} 条 · 卖点中是否自然包含关键词`}
                  actions={
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={() => copyText('bullets', (copy.bullets ?? []).join('\n'), '五点描述')}
                    >
                      {copied === 'bullets' ? <Check className="h-3 w-3 text-success" /> : <Clipboard className="h-3 w-3" />}
                    </Button>
                  }
                >
                  <ol className="space-y-2">
                    {(copy.bullets ?? []).map((b, i) => (
                      <li key={i} className="flex gap-2 text-xs leading-5 text-ink-soft">
                        <span className="tnum mt-0.5 shrink-0 font-semibold text-brand">{i + 1}.</span>
                        <span>{b}</span>
                      </li>
                    ))}
                    {!copy.bullets?.length && <EmptyState compact title="没有卖点内容" />}
                  </ol>
                </Section>
              </div>

              {missing.length > 0 && (
                <Section
                  title="未覆盖关键词"
                  description="这些词已经在关键词列表里，但没有出现在标题或五点中；补进去才算真正被索引"
                  actions={<Badge tone="warning">{missing.length} 个</Badge>}
                >
                  <div className="flex flex-wrap gap-1.5">
                    {missing.map((r) => (
                      <button
                        key={r.kw}
                        type="button"
                        onClick={() => copyText(`miss-${r.kw}`, r.kw, '关键词')}
                        className="group inline-flex items-center gap-1 rounded-md border border-line bg-surface px-2 py-1 font-mono text-2xs text-ink-soft transition-colors hover:border-brand/40 hover:text-brand"
                        title="点击复制"
                      >
                        {r.kw}
                        {copied === `miss-${r.kw}` ? (
                          <Check className="h-2.5 w-2.5 text-success" />
                        ) : (
                          <Clipboard className="h-2.5 w-2.5 opacity-0 transition-opacity group-hover:opacity-60" />
                        )}
                      </button>
                    ))}
                  </div>
                  <div className="mt-3 flex flex-wrap gap-2">
                    <Chip>未覆盖 {missing.length} 个</Chip>
                    <Chip>仅卖点 {onlyBullets} 个</Chip>
                    <Chip>标题 {inTitle} 个</Chip>
                  </div>
                </Section>
              )}

              {result.recommendations.length > 0 && (
                <Section
                  title="Agent 建议"
                  description="来自本次运行的 recommendations，原样展示未做改写"
                  actions={
                    <Button variant="ghost" size="sm" onClick={generate} loading={running}>
                      <RefreshCw className="h-3 w-3" />
                      重新生成
                    </Button>
                  }
                >
                  <ol className="space-y-1.5">
                    {result.recommendations.map((r, i) => (
                      <li
                        key={i}
                        className="flex gap-2 rounded-lg border border-line px-3 py-2 text-xs leading-5 text-ink"
                      >
                        <span className="tnum shrink-0 font-semibold text-brand">{i + 1}.</span>
                        <span>{r}</span>
                      </li>
                    ))}
                  </ol>
                </Section>
              )}
            </>
          )}
        </div>
      </div>
    </>
  )
}
