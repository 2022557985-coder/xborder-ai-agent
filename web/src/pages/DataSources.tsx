import * as React from 'react'
import {
  AlertTriangle, CheckCircle2, Database, ExternalLink, Lock, Plug, RefreshCw, ShieldAlert,
} from 'lucide-react'
import { api } from '@/lib/api/endpoints'
import type { SourceMode, DataSourcesResponse } from '@/lib/api/types'
import { useAsync } from '@/lib/hooks'
import { useApp } from '@/lib/app-context'
import { PageHeader, Section, StatStrip } from '@/components/layout/PageHeader'
import { Badge, Button, Chip, EmptyState, Hint, Segmented } from '@/components/ui/primitives'
import { ConfirmDialog, useToast } from '@/components/ui/overlay'
import { DataTable, type Column } from '@/components/ui/table'
import { ModeBadge } from '@/components/domain'
import { num, dateShort } from '@/lib/format'
import { cn } from '@/lib/utils'

const MODE_META: Record<SourceMode, { label: string; desc: string; tone: 'warning' | 'info' | 'brand' | 'success' }> = {
  MOCK: {
    label: 'MOCK 模拟',
    desc: '本地模拟库，固定随机种子生成的全量经营数据。数字自洽、可用于开发与验收，但绝不代表真实市场。',
    tone: 'warning',
  },
  PUBLIC: {
    label: 'PUBLIC 公开数据',
    desc: 'Amazon Reviews 2023 / Olist 等公开历史数据集，仅用于商品与评价样本，不参与经营口径。',
    tone: 'info',
  },
  SANDBOX: {
    label: 'SANDBOX 沙箱',
    desc: 'Amazon SP-API 沙箱环境，官方测试数据。需要 SP-API 凭证，未配置时代码直接拒绝请求，不返回伪造数据。',
    tone: 'brand',
  },
  LIVE: {
    label: 'LIVE 真实',
    desc: '真实店铺数据。没有店铺授权时强制禁用，避免把模拟结果误当成真实经营。',
    tone: 'success',
  },
}

const COUNT_LABEL: Record<string, string> = {
  products: '商品',
  competitors: '竞品',
  reviews: '评价',
  suppliers: '供应商',
  customers: '客户',
  orders: '订单',
  inventory: '库存',
  shipments: '物流单',
  ad_campaigns: '广告活动',
  purchase_orders: '采购单',
  refunds: '退款单',
  finance_txns: '财务流水',
}

type PlatformRow = DataSourcesResponse['platforms'][number]

export default function DataSources() {
  const toast = useToast()
  const app = useApp()
  const [pending, setPending] = React.useState<SourceMode | null>(null)
  const [switching, setSwitching] = React.useState(false)
  const [view, setView] = React.useState<'all' | 'missing'>('all')

  const src = useAsync<DataSourcesResponse>(() => api.dataSources(), [])
  const data = src.data

  const modes = data?.modes ?? []
  const platforms = data?.platforms ?? []
  const shownPlatforms = view === 'missing' ? platforms.filter((p) => !p.configured) : platforms
  const counts = Object.entries(data?.counts ?? {})

  async function doSwitch(mode: SourceMode) {
    setSwitching(true)
    try {
      const r = await api.setMode(mode, '前端手动切换')
      if (r.available) {
        toast.success(`已切换到 ${mode}`, r.detail || '数据源适配器已更新')
      } else {
        toast.warning(`${mode} 不可用`, r.detail || '该模式尚未配置，后端已拒绝切换')
      }
      src.reload()
      app.refresh()
    } catch (e) {
      toast.error('切换失败', e instanceof Error ? e.message : String(e))
    } finally {
      setSwitching(false)
      setPending(null)
    }
  }

  async function copyEnv(names: string[]) {
    try {
      await navigator.clipboard.writeText(names.join('\n'))
      toast.success('已复制环境变量名', `${names.length} 个变量，粘贴到 .env 后重启服务`)
    } catch {
      toast.error('复制失败', '浏览器拒绝了剪贴板权限')
    }
  }

  const platformColumns: Column<PlatformRow>[] = [
    {
      key: 'label',
      header: '平台',
      width: 180,
      value: (p) => p.label,
      render: (p) => (
        <div>
          <p className="text-xs font-medium text-ink">{p.label}</p>
          <p className="font-mono text-2xs text-ink-muted">{p.platform}</p>
        </div>
      ),
    },
    {
      key: 'configured',
      header: '配置状态',
      width: 110,
      value: (p) => (p.configured ? '已配置' : '未配置'),
      render: (p) => (
        <Badge tone={p.configured ? 'success' : 'neutral'} dot>
          {p.configured ? '已配置' : '未配置'}
        </Badge>
      ),
    },
    {
      key: 'missing',
      header: '缺失环境变量',
      value: (p) => p.missing_env.join(','),
      render: (p) =>
        p.missing_env.length ? (
          <div className="flex flex-wrap items-center gap-1">
            {p.missing_env.map((m) => (
              <Chip key={m}>{m}</Chip>
            ))}
            <button
              type="button"
              onClick={() => copyEnv(p.missing_env)}
              className="ml-1 text-2xs text-brand hover:underline"
            >
              复制
            </button>
          </div>
        ) : (
          <span className="text-2xs text-success">已齐全</span>
        ),
    },
    {
      key: 'enabled',
      header: '业务可用',
      width: 96,
      value: (p) => (p.enabled ? '已启用' : '未启用'),
      render: (p) =>
        p.enabled ? (
          <Badge tone="success">已启用</Badge>
        ) : (
          <span className="flex items-center gap-1 text-2xs text-ink-muted">
            <Lock className="h-3 w-3" />
            未启用
          </span>
        ),
    },
    {
      key: 'docs',
      header: '文档',
      width: 80,
      align: 'right',
      render: (p) => (
        <a
          href={p.docs}
          target="_blank"
          rel="noreferrer noopener"
          className="inline-flex items-center gap-1 text-2xs text-brand hover:underline"
        >
          查看
          <ExternalLink className="h-2.5 w-2.5" />
        </a>
      ),
    },
  ]

  return (
    <>
      <PageHeader
        title="数据源管理"
        description="四种数据模式互斥切换：所有页面读到的数据都来自同一个适配器，顶栏的模式标识随它变化。切换是运行时动作，不会重写数据。"
        meta={
          <>
            {data ? <ModeBadge mode={data.current_mode} /> : <Badge tone="neutral">模式未知</Badge>}
            {data && <Chip>适配器 {data.adapter}</Chip>}
            {data && <span className="text-2xs text-ink-muted">业务日期 {dateShort(data.today)}</span>}
          </>
        }
        actions={
          <Button variant="secondary" size="sm" onClick={src.reload} loading={src.loading}>
            <RefreshCw className="h-3.5 w-3.5" />
            刷新
          </Button>
        }
      />

      <div className="space-y-4">
        <StatStrip
          items={[
            { label: '当前模式', value: data?.current_mode ?? '—' },
            { label: '适配器', value: data?.adapter ?? '—' },
            { label: '可用模式', value: modes.filter((m) => m.available).length, hint: `共 ${modes.length} 种` },
            {
              label: '已配置平台',
              value: platforms.filter((p) => p.configured).length,
              hint: `共 ${platforms.length} 个平台`,
              tone: platforms.some((p) => p.configured) ? 'positive' : 'default',
            },
            { label: '实体类型', value: counts.length, hint: '数据源暴露的表' },
          ]}
        />

        <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-4">
          {modes.map((m) => {
            const meta = MODE_META[m.mode]
            const isActive = m.active
            return (
              <div
                key={m.mode}
                className={cn(
                  'card flex flex-col p-4 transition-shadow',
                  isActive ? 'ring-1 ring-brand/40' : 'hover:shadow-cardHover',
                )}
              >
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <p className="text-sm font-semibold text-ink">{meta.label}</p>
                    <div className="mt-1 flex flex-wrap items-center gap-1">
                      {isActive && <Badge tone="brand" dot>当前使用</Badge>}
                      <Badge tone={m.available ? 'success' : 'neutral'}>{m.available ? '可切换' : '不可用'}</Badge>
                      {!m.configured && <Badge tone="warning">未配置</Badge>}
                    </div>
                  </div>
                  {m.available ? (
                    <CheckCircle2 className="h-4 w-4 shrink-0 text-success" />
                  ) : (
                    <ShieldAlert className="h-4 w-4 shrink-0 text-warning" />
                  )}
                </div>

                <p className="mt-2 flex-1 text-2xs leading-5 text-ink-muted">{meta.desc}</p>

                <div className="mt-2 rounded-lg bg-[#fafbfc] p-2">
                  <p className="text-2xs leading-4 text-ink-soft">{m.detail}</p>
                </div>

                <div className="mt-3">
                  {isActive ? (
                    <Button variant="secondary" size="sm" className="w-full" disabled>
                      正在使用
                    </Button>
                  ) : m.available ? (
                    <Button size="sm" className="w-full" onClick={() => setPending(m.mode)}>
                      切换到 {m.mode}
                    </Button>
                  ) : (
                    <Hint content={m.detail || '该模式缺少必要配置，后端会拒绝切换'}>
                      <Button variant="secondary" size="sm" className="w-full" disabled>
                        暂不可切换
                      </Button>
                    </Hint>
                  )}
                </div>
              </div>
            )
          })}
        </div>

        {!modes.length && !src.loading && (
          <Section title="数据源">
            <EmptyState
              title="没有读取到数据源信息"
              description={src.error?.friendly ?? '/api/data-sources 返回空列表'}
              action={
                <Button size="sm" variant="secondary" onClick={src.reload}>
                  重试
                </Button>
              }
            />
          </Section>
        )}

        <Section
          title="当前数据源实体计数"
          description="适配器实际暴露的行数，和库里的表一一对应；数字为 0 通常意味着该表未初始化"
          actions={<Badge tone="neutral">{data?.current_mode ?? '—'}</Badge>}
        >
          {counts.length ? (
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6">
              {counts.map(([k, v]) => (
                <div key={k} className="rounded-lg border border-line px-2.5 py-2">
                  <p className="text-2xs text-ink-muted">{COUNT_LABEL[k] ?? k}</p>
                  <p className={cn('tnum mt-0.5 text-sm font-semibold', v ? 'text-ink' : 'text-ink-muted')}>
                    {num(v)}
                  </p>
                  <p className="truncate font-mono text-2xs text-ink-muted" title={k}>
                    {k}
                  </p>
                </div>
              ))}
            </div>
          ) : (
            <EmptyState compact title="没有计数信息" />
          )}
        </Section>

        <Section
          title="平台接入状态"
          description="这里只反映环境变量是否配齐，不代表已经获得店铺授权；LIVE 模式还需要真实的卖家授权流程"
          noBorder
          bodyClassName="p-0"
          actions={
            <Segmented
              size="sm"
              options={[
                { value: 'all', label: `全部 ${platforms.length}` },
                { value: 'missing', label: `待配置 ${platforms.filter((p) => !p.configured).length}` },
              ]}
              value={view}
              onChange={(v) => setView(v)}
            />
          }
        >
          <DataTable
            columns={platformColumns}
            rows={shownPlatforms}
            rowKey={(p) => p.platform}
            loading={src.loading}
            error={src.error}
            onRetry={src.reload}
            dense
            emptyTitle="没有待配置的平台"
            emptyDescription="所有平台的环境变量都已配齐"
            footnote="缺少环境变量时，后端会直接禁用对应能力，不会返回伪造数据；补全后需要重启服务生效。"
          />
        </Section>

        <Section title="为什么默认不放真实数据" description="这是刻意的产品决策，不是没做完">
          <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
            <div className="rounded-lg border border-line p-3">
              <div className="flex items-center gap-2">
                <Database className="h-3.5 w-3.5 text-brand" />
                <p className="text-xs font-semibold text-ink">数据可核验</p>
              </div>
              <p className="mt-1.5 text-2xs leading-5 text-ink-muted">
                MOCK 数据由固定种子生成，任何人重跑都能得到同一份结果，13 条对账才能稳定通过。
              </p>
            </div>
            <div className="rounded-lg border border-line p-3">
              <div className="flex items-center gap-2">
                <AlertTriangle className="h-3.5 w-3.5 text-warning" />
                <p className="text-xs font-semibold text-ink">不混淆口径</p>
              </div>
              <p className="mt-1.5 text-2xs leading-5 text-ink-muted">
                顶栏始终显示 MOCK 标识，Dashboard 顶部也有提示条，避免把模拟数字当成真实业绩对外披露。
              </p>
            </div>
            <div className="rounded-lg border border-line p-3">
              <div className="flex items-center gap-2">
                <Plug className="h-3.5 w-3.5 text-info" />
                <p className="text-xs font-semibold text-ink">接真只改适配器</p>
              </div>
              <p className="mt-1.5 text-2xs leading-5 text-ink-muted">
                业务代码只依赖适配器接口，接入真实平台时替换适配器实现即可，页面与 Agent 不用改。
              </p>
            </div>
          </div>
        </Section>
      </div>

      <ConfirmDialog
        open={!!pending}
        onOpenChange={(v) => !v && setPending(null)}
        title={`切换到 ${pending ?? ''} 模式？`}
        description={
          <div className="space-y-2">
            <p>
              切换后所有页面读取的数据源会立即变化，当前页面上的数字会在下次请求时全部替换。
            </p>
            <p className="text-2xs text-ink-muted">
              {pending ? MODE_META[pending].desc : ''}
            </p>
            <p className="text-2xs text-ink-muted">
              切换不会修改或删除任何已有数据；如果目标模式未配置，后端会拒绝并返回原因。
            </p>
          </div>
        }
        confirmText="确认切换"
        loading={switching}
        onConfirm={() => pending && doSwitch(pending)}
      />
    </>
  )
}
