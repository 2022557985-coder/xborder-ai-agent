import * as React from 'react'
import { Search, Swords } from 'lucide-react'
import { api } from '@/lib/api/endpoints'
import type { ProductDetail, ProductRow } from '@/lib/api/types'
import { useAsync, useDebounced } from '@/lib/hooks'
import { PageHeader, Section, StatStrip } from '@/components/layout/PageHeader'
import { Badge, Button, ErrorState, Input } from '@/components/ui/primitives'
import { ColumnChart, CHART_COLORS } from '@/components/charts'
import { ProductAvatar } from '@/components/domain'
import { money, num, pct } from '@/lib/format'
import { cn } from '@/lib/utils'

export default function Competitors() {
  const [kw, setKw] = React.useState('')
  const q = useDebounced(kw, 250)
  const [productId, setProductId] = React.useState<number | null>(null)

  const products = useAsync<{ total: number; items: ProductRow[] }>(() => api.products({ keyword: q, limit: 50 }), [q])
  const detail = useAsync<ProductDetail | null>(
    async () => (productId ? api.product(productId) : Promise.resolve(null)),
    [productId],
  )

  React.useEffect(() => {
    if (!productId && products.data?.items?.length) setProductId(products.data.items[0].id)
  }, [products.data, productId])

  const d = detail.data
  const comps = d?.competitors ?? []
  // 后端 Decimal 字段序列化为字符串（如 "20.7500"），竞品价格是 number；
  // 统一转成 number，避免 toFixed / 算术比较时崩溃
  const myPrice = Number(d?.product.price_usd ?? 0)
  const prices = comps.map((c) => c.price_usd)
  const avgComp = prices.length ? prices.reduce((s, p) => s + p, 0) / prices.length : 0
  const cheaper = comps.filter((c) => c.price_usd < myPrice)
  const stronger = comps.filter((c) => c.review_count > (d?.product.review_count ?? 0))

  const chart = [
    { name: '我方', 价格: Number(myPrice.toFixed(2)), 评论数: d?.product.review_count ?? 0 },
    ...comps.slice(0, 8).map((c) => ({ name: c.asin.slice(-6), 价格: Number(c.price_usd.toFixed(2)), 评论数: c.review_count })),
  ]

  return (
    <>
      <PageHeader
        title="竞品分析"
        description="以单个商品为锚点，对比同品类竞品的价格带、评分与评论量；竞品数据来自本地竞品表，非实时抓取"
        meta={
          d && (
            <>
              <Badge tone="neutral">{d.product.category}</Badge>
              <Badge tone="neutral">{d.product.market} 站</Badge>
              <span className="text-2xs text-ink-muted">{comps.length} 个竞品样本</span>
            </>
          )
        }
      />

      <div className="grid grid-cols-1 gap-3 xl:grid-cols-12">
        <aside className="card flex h-[calc(100vh-200px)] min-h-[480px] flex-col overflow-hidden xl:col-span-3">
          <div className="border-b border-line p-2.5">
            <div className="relative">
              <Search className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-ink-muted" />
              <Input value={kw} onChange={(e) => setKw(e.target.value)} placeholder="搜索商品" className="h-8 pl-8 text-xs" />
            </div>
          </div>
          <div className="flex-1 overflow-y-auto p-1.5">
            {(products.data?.items ?? []).map((p) => (
              <button
                key={p.id}
                onClick={() => setProductId(p.id)}
                className={cn(
                  'flex w-full items-start gap-2 rounded-md px-2 py-1.5 text-left transition-colors',
                  p.id === productId ? 'bg-brand-soft' : 'hover:bg-[#f7f8fa]',
                )}
              >
                <ProductAvatar title={p.title} size={24} />
                <span className="min-w-0 flex-1">
                  <span className={cn('block truncate text-xs', p.id === productId ? 'font-medium text-brand-ink' : 'text-ink-soft')}>
                    {p.title}
                  </span>
                  <span className="block font-mono text-2xs text-ink-muted">
                    {p.sku} · {money(p.price_usd)}
                  </span>
                </span>
              </button>
            ))}
          </div>
        </aside>

        <div className="flex flex-col gap-3 xl:col-span-9">
          {detail.error ? (
            <div className="card">
              <ErrorState error={detail.error} onRetry={detail.reload} />
            </div>
          ) : !d ? (
            <div className="card py-20 text-center text-xs text-ink-muted">选择左侧商品查看竞品</div>
          ) : (
            <>
              <StatStrip
                items={[
                  { label: '我方售价', value: money(myPrice) },
                  { label: '竞品均价', value: money(avgComp) },
                  {
                    label: '价差',
                    value: `${avgComp ? (((myPrice - avgComp) / avgComp) * 100).toFixed(1) : '0'}%`,
                    tone: myPrice > avgComp ? 'negative' : 'positive',
                    hint: '正数表示我们更贵',
                  },
                  { label: '比我们便宜的竞品', value: num(cheaper.length), tone: cheaper.length ? 'warning' : 'positive' },
                  { label: '评论量高于我们的', value: num(stronger.length) },
                ]}
              />

              <Section
                title="价格带对比"
                description="柱为我方与竞品售价，横轴为 ASIN 末 6 位"
                actions={<Badge tone="neutral">共 {comps.length} 个竞品</Badge>}
              >
                <ColumnChart
                  data={chart}
                  xKey="name"
                  height={240}
                  formatter={(v) => `$${Number(v).toFixed(0)}`}
                  series={[{ key: '价格', name: '售价', color: CHART_COLORS.brand }]}
                />
              </Section>

              <Section title="竞品明细" description="按价格升序，便于定位低价竞争者" bodyClassName="p-0">
                <div className="min-w-0 overflow-x-auto">
                <table className="w-full text-sm">
                  <thead className="bg-surface-muted">
                    <tr className="border-b border-line">
                      {['ASIN', '价格', '与我方差价', '评分', '评论数', 'BSR', '判断'].map((h, i) => (
                        <th
                          key={h}
                          className={`whitespace-nowrap px-4 py-2 text-2xs font-semibold uppercase tracking-wide text-ink-muted ${
                            i === 0 ? 'text-left' : 'text-right'
                          }`}
                        >
                          {h}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {[...comps]
                      .sort((a, b) => a.price_usd - b.price_usd)
                      .map((c) => {
                        const diff = myPrice ? ((c.price_usd - myPrice) / myPrice) * 100 : 0
                        return (
                          <tr key={c.asin} className="border-b border-line last:border-0 hover:bg-[#fafbfc]">
                            <td className="px-4 py-2.5 font-mono text-2xs text-ink">{c.asin}</td>
                            <td className="tnum px-4 py-2.5 text-right text-xs font-medium text-ink">{money(c.price_usd)}</td>
                            <td className={`tnum px-4 py-2.5 text-right text-2xs ${diff < 0 ? 'text-danger' : 'text-success'}`}>
                              {diff >= 0 ? '+' : ''}
                              {diff.toFixed(1)}%
                            </td>
                            <td className="tnum px-4 py-2.5 text-right text-2xs text-ink-soft">{c.rating.toFixed(2)}</td>
                            <td className="tnum px-4 py-2.5 text-right text-2xs text-ink-soft">{num(c.review_count)}</td>
                            <td className="tnum px-4 py-2.5 text-right text-2xs text-ink-muted">{num(c.bsr)}</td>
                            <td className="px-4 py-2.5 text-right">
                              {c.price_usd < myPrice && c.review_count > d.product.review_count ? (
                                <Badge tone="danger">强竞争</Badge>
                              ) : c.price_usd < myPrice ? (
                                <Badge tone="warning">价格压力</Badge>
                              ) : c.review_count > d.product.review_count ? (
                                <Badge tone="info">口碑更强</Badge>
                              ) : (
                                <span className="text-2xs text-ink-muted">无明显威胁</span>
                              )}
                            </td>
                          </tr>
                        )
                      })}
                  </tbody>
                </table>
                </div>
              </Section>

              <Section title="结论与动作" description="规则判断，不调用大模型" bodyClassName="p-4">
                <ul className="space-y-2 text-xs leading-6 text-ink-soft">
                  <li>
                    <Swords className="mr-1 inline h-3.5 w-3.5 text-ink-muted" />
                    {cheaper.length > 0 ? (
                      <>
                        有 <span className="font-medium text-ink">{cheaper.length}</span> 个竞品价格低于我们，
                        最低 {money(Math.min(...cheaper.map((c) => c.price_usd)))}（低于我方{' '}
                        {pct(((myPrice - Math.min(...cheaper.map((c) => c.price_usd))) / myPrice) * 100)}）。
                        若净利率仍高于 25%，可考虑用优惠券而非直接降价来守价格锚点。
                      </>
                    ) : (
                      <>没有竞品比我们更便宜，价格带处于安全位置，可测试小幅提价（目标净利率见利润分析）。</>
                    )}
                  </li>
                  <li>
                    {stronger.length > 0 ? (
                      <>
                        有 <span className="font-medium text-ink">{stronger.length}</span> 个竞品评论量高于我们，
                        评论量差距是转化的主要阻力，建议把预算从纯曝光转向评价获取。
                      </>
                    ) : (
                      <>评论量已领先多数竞品，可用「同类目最畅销」角度强化 Listing 卖点。</>
                    )}
                  </li>
                  <li>
                    评分方面我方 {d.product.rating.toFixed(2)}，竞品均值{' '}
                    {(comps.reduce((s, c) => s + c.rating, 0) / Math.max(comps.length, 1)).toFixed(2)}。
                    {d.product.rating < comps.reduce((s, c) => s + c.rating, 0) / Math.max(comps.length, 1)
                      ? ' 低于均值应先处理差评原因（见售后管理）。'
                      : ' 高于均值，可在主图与卖点中强调品质。'}
                  </li>
                </ul>
              </Section>
            </>
          )}
        </div>
      </div>
    </>
  )
}
