import * as React from 'react'
import { cn } from './utils'

/**
 * 轻量 Markdown 渲染：只覆盖 Agent 成稿实际会用到的语法
 * （标题、段落、列表、表格、代码块、加粗、行内代码、引用）。
 * 不引第三方依赖，避免为渲染一块文本引入 100KB 的解析器。
 */

const INLINE = /(\*\*[^*]+\*\*|`[^`]+`|\[[^\]]+\]\([^)]+\))/g

function renderInline(text: string, keyPrefix: string): React.ReactNode[] {
  const parts = text.split(INLINE).filter((p) => p !== '')
  return parts.map((p, i) => {
    const key = `${keyPrefix}-${i}`
    if (p.startsWith('**') && p.endsWith('**')) {
      return (
        <strong key={key} className="font-semibold text-ink">
          {p.slice(2, -2)}
        </strong>
      )
    }
    if (p.startsWith('`') && p.endsWith('`')) {
      return (
        <code key={key} className="rounded bg-[#f1f2f5] px-1 py-0.5 font-mono text-[12px] text-ink-soft">
          {p.slice(1, -1)}
        </code>
      )
    }
    const link = /^\[([^\]]+)\]\(([^)]+)\)$/.exec(p)
    if (link) {
      return (
        <a key={key} href={link[2]} className="text-brand underline decoration-dotted" target="_blank" rel="noreferrer">
          {link[1]}
        </a>
      )
    }
    return <React.Fragment key={key}>{p}</React.Fragment>
  })
}

interface TableBlock {
  header: string[]
  rows: string[][]
}

function parseTable(lines: string[]): TableBlock | null {
  if (lines.length < 2) return null
  const split = (l: string) =>
    l
      .trim()
      .replace(/^\|/, '')
      .replace(/\|$/, '')
      .split('|')
      .map((c) => c.trim())
  const header = split(lines[0])
  if (!/^[\s:|-]+$/.test(lines[1])) return null
  const rows = lines.slice(2).map(split).filter((r) => r.length > 1)
  return { header, rows }
}

const isNumeric = (s: string) => /^-?[\d,]+(\.\d+)?%?$/.test(s.replace(/\s/g, ''))

/** 表格里出现连续数值列时，顺手给一个横向对比条：让「表格 + 图表」一次到位 */
function TableBlockView({ table }: { table: TableBlock }) {
  const numericCol = React.useMemo(() => {
    for (let c = 1; c < table.header.length; c += 1) {
      if (table.rows.length >= 3 && table.rows.every((r) => isNumeric(r[c] ?? ''))) return c
    }
    return -1
  }, [table])

  const values = numericCol >= 0 ? table.rows.map((r) => Number(r[numericCol].replace(/[,%]/g, ''))) : []
  const max = Math.max(...values.map(Math.abs), 1)

  return (
    <div className="my-2 overflow-hidden rounded-md border border-line">
      <table className="w-full border-collapse text-2xs">
        <thead className="bg-surface-muted">
          <tr>
            {table.header.map((h, i) => (
              <th
                key={i}
                className={cn(
                  'px-2.5 py-1.5 font-semibold text-ink-muted',
                  i === 0 ? 'text-left' : 'text-right',
                )}
              >
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {table.rows.map((r, ri) => (
            <tr key={ri} className="border-t border-line">
              {r.map((c, ci) => (
                <td
                  key={ci}
                  className={cn(
                    'px-2.5 py-1.5',
                    ci === 0 ? 'text-left text-ink' : 'tnum text-right text-ink-soft',
                    ci === numericCol && 'font-medium text-ink',
                  )}
                >
                  {ci === numericCol ? (
                    <span className="flex items-center justify-end gap-1.5">
                      <span
                        className="h-1 rounded-full bg-brand/70"
                        style={{ width: Math.max(4, (Math.abs(values[ri]) / max) * 56) }}
                      />
                      {c}
                    </span>
                  ) : (
                    renderInline(c, `c-${ri}-${ci}`)
                  )}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

export function Markdown({ text, className }: { text: string; className?: string }) {
  const blocks = React.useMemo(() => {
    const lines = (text ?? '').replace(/\r/g, '').split('\n')
    const out: React.ReactNode[] = []
    let i = 0
    let list: string[] = []
    let ordered = false

    const flushList = () => {
      if (!list.length) return
      const Tag = ordered ? 'ol' : 'ul'
      out.push(
        <Tag
          key={`list-${out.length}`}
          className={cn('my-1.5 space-y-1 pl-4', ordered ? 'list-decimal' : 'list-disc')}
        >
          {list.map((item, idx) => (
            <li key={idx} className="text-ink-soft marker:text-ink-muted">
              {renderInline(item, `li-${out.length}-${idx}`)}
            </li>
          ))}
        </Tag>,
      )
      list = []
    }

    while (i < lines.length) {
      const line = lines[i]

      if (/^```/.test(line.trim())) {
        flushList()
        const buf: string[] = []
        i += 1
        while (i < lines.length && !/^```/.test(lines[i].trim())) {
          buf.push(lines[i])
          i += 1
        }
        i += 1
        out.push(
          <pre
            key={`code-${out.length}`}
            className="my-2 overflow-auto rounded-md bg-[#0c111d] p-3 font-mono text-[12px] leading-5 text-[#c9d1e3]"
          >
            {buf.join('\n')}
          </pre>,
        )
        continue
      }

      if (/^\s*\|/.test(line) && /^\s*\|/.test(lines[i + 1] ?? '')) {
        flushList()
        const buf: string[] = []
        while (i < lines.length && /^\s*\|/.test(lines[i])) {
          buf.push(lines[i])
          i += 1
        }
        const table = parseTable(buf)
        if (table && table.rows.length) out.push(<TableBlockView key={`t-${out.length}`} table={table} />)
        continue
      }

      const heading = /^(#{1,4})\s+(.*)$/.exec(line)
      if (heading) {
        flushList()
        const level = heading[1].length
        const sizes = ['text-base', 'text-sm', 'text-xs', 'text-xs']
        out.push(
          <p
            key={`h-${out.length}`}
            className={cn('mb-1 mt-3 font-semibold text-ink first:mt-0', sizes[level - 1])}
          >
            {renderInline(heading[2], `h-${out.length}`)}
          </p>,
        )
        i += 1
        continue
      }

      if (/^>\s?/.test(line)) {
        flushList()
        out.push(
          <p
            key={`q-${out.length}`}
            className="my-1.5 border-l-2 border-brand/40 pl-2.5 text-ink-muted"
          >
            {renderInline(line.replace(/^>\s?/, ''), `q-${out.length}`)}
          </p>,
        )
        i += 1
        continue
      }

      const ul = /^\s*[-*]\s+(.*)$/.exec(line)
      const ol = /^\s*\d+[.)]\s+(.*)$/.exec(line)
      if (ul || ol) {
        const nextOrdered = !!ol
        if (list.length && ordered !== nextOrdered) flushList()
        ordered = nextOrdered
        list.push((ul ? ul[1] : ol![1]) ?? '')
        i += 1
        continue
      }

      if (!line.trim()) {
        flushList()
        i += 1
        continue
      }

      flushList()
      out.push(
        <p key={`p-${out.length}`} className="my-1.5 leading-6">
          {renderInline(line, `p-${out.length}`)}
        </p>,
      )
      i += 1
    }
    flushList()
    return out
  }, [text])

  return <div className={cn('text-xs text-ink-soft', className)}>{blocks}</div>
}
