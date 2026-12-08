import * as React from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import {
  AlertTriangle, Bell, BookOpen, ChevronRight, CircleHelp, Database,
  ExternalLink, Keyboard, Menu, PanelLeftClose, PanelLeftOpen, RefreshCw, Search, Settings, Sparkles, User,
} from 'lucide-react'
import { cn } from '@/lib/utils'
import { findItemByPath } from '@/lib/nav'
import { useApp } from '@/lib/app-context'
import { useNotifications } from '@/lib/notifications'
import { usePersistentState } from '@/lib/hooks'
import { ModeBadge, statusLabel } from '@/components/domain'
import { Badge, Hint, Kbd } from '@/components/ui/primitives'
import {
  Dropdown, DropdownContent, DropdownItem, DropdownLabel, DropdownSeparator, DropdownTrigger,
} from '@/components/ui/overlay'
import { GlobalSearch } from './GlobalSearch'
import { relativeTime } from '@/lib/format'

const TONE_DOT: Record<string, string> = {
  danger: 'bg-danger',
  warning: 'bg-warning',
  info: 'bg-info',
  success: 'bg-success',
}

export function TopBar({
  onOpenMobileNav,
  navCollapsed,
  onToggleNav,
}: {
  onOpenMobileNav: () => void
  navCollapsed: boolean
  onToggleNav: () => void
}) {
  const location = useLocation()
  const navigate = useNavigate()
  const { health, queue, mode, refresh, error } = useApp()
  const [searchOpen, setSearchOpen] = React.useState(false)
  const [readAt, setReadAt] = usePersistentState<number>('notify-read-at', 0)
  const { items, counts, loading } = useNotifications(health, queue)

  const found = findItemByPath(location.pathname)
  const unread = items.filter((i) => i.tone !== 'success').length

  React.useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        setSearchOpen((v) => !v)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  return (
    <>
      <header className="sticky top-0 z-40 flex h-[60px] shrink-0 items-center gap-3 border-b border-line bg-surface/90 px-4 backdrop-blur-md lg:px-5">
        <button
          onClick={onOpenMobileNav}
          className="rounded-md p-1.5 text-ink-soft transition-colors hover:bg-[#f1f2f5] lg:hidden"
          aria-label="打开导航"
        >
          <Menu className="h-5 w-5" />
        </button>

        {/* 桌面端常驻的侧栏折叠/展开按钮：放在顶栏最左侧，
            折叠后也能一眼找到恢复入口（原来只在侧栏最底部有一行小字） */}
        <Hint content={navCollapsed ? '展开侧边栏' : '折叠侧边栏'} side="bottom">
          <button
            onClick={onToggleNav}
            className="hidden rounded-md p-1.5 text-ink-soft transition-colors hover:bg-[#f1f2f5] hover:text-ink lg:block"
            aria-label={navCollapsed ? '展开侧边栏' : '折叠侧边栏'}
          >
            {navCollapsed ? <PanelLeftOpen className="h-[18px] w-[18px]" /> : <PanelLeftClose className="h-[18px] w-[18px]" />}
          </button>
        </Hint>

        {/* 面包屑 */}
        <div className="flex min-w-0 items-center gap-1.5 text-sm">
          <span className="hidden shrink-0 text-ink-muted sm:inline">{found?.group.label ?? '工作台'}</span>
          <ChevronRight className="hidden h-3 w-3 shrink-0 text-ink-muted/60 sm:inline" />
          <span className="truncate font-semibold text-ink">{found?.item.label ?? '页面不存在'}</span>
          {found?.item.subtitle && (
            <span className="hidden truncate text-ink-muted xl:inline">· {found.item.subtitle}</span>
          )}
        </div>

        <div className="flex-1" />

        {/* 全局搜索 */}
        <button
          onClick={() => setSearchOpen(true)}
          className="hidden h-9 w-[230px] items-center gap-2 rounded-md border border-line bg-surface-muted px-3 text-sm text-ink-muted transition-colors hover:border-line-strong hover:bg-surface md:flex xl:w-[300px]"
        >
          <Search className="h-4 w-4 shrink-0" />
          {/* truncate：被顶栏挤压时收成省略号，不然会折成两行、把 h-9 按钮顶高 */}
          <span className="min-w-0 flex-1 truncate text-left">搜索页面、SKU、Agent</span>
          <span className="flex shrink-0 items-center gap-0.5">
            <Kbd>⌘</Kbd>
            <Kbd>K</Kbd>
          </span>
        </button>
        <button
          onClick={() => setSearchOpen(true)}
          className="rounded-md p-1.5 text-ink-soft transition-colors hover:bg-[#f1f2f5] md:hidden"
          aria-label="搜索"
        >
          <Search className="h-4 w-4" />
        </button>

        {/* 数据模式标识 */}
        <Hint
          content={
            mode === 'MOCK'
              ? '当前为模拟数据模式，所有经营数字由模拟引擎生成，不代表真实业绩'
              : `当前数据模式：${statusLabel(mode)}`
          }
        >
          <button onClick={() => navigate('/data-sources')} className="cursor-pointer" aria-label="数据模式">
            <ModeBadge mode={mode} />
          </button>
        </Hint>

        {/* 通知 */}
        <Dropdown>
          <DropdownTrigger asChild>
            <button
              className="relative rounded-md p-1.5 text-ink-soft transition-colors hover:bg-[#f1f2f5] hover:text-ink"
              aria-label="通知"
            >
              <Bell className="h-[18px] w-[18px]" />
              {unread > 0 && (
                <span className="absolute right-0.5 top-0.5 flex h-3.5 min-w-[14px] items-center justify-center rounded-full bg-danger px-0.5 text-[10px] font-bold leading-none text-white ring-2 ring-surface">
                  {unread > 9 ? '9+' : unread}
                </span>
              )}
            </button>
          </DropdownTrigger>
          <DropdownContent className="w-[340px] p-0">
            <div className="flex items-center justify-between border-b border-line px-3 py-2">
              <span className="text-sm font-semibold text-ink">通知</span>
              <div className="flex items-center gap-1.5">
                {counts.danger > 0 && <Badge tone="danger">{counts.danger} 紧急</Badge>}
                {counts.warning > 0 && <Badge tone="warning">{counts.warning} 待处理</Badge>}
              </div>
            </div>
            <div className="max-h-[320px] overflow-y-auto p-1">
              {loading ? (
                <p className="px-3 py-6 text-center text-2xs text-ink-muted">正在读取预警…</p>
              ) : items.length === 0 ? (
                <p className="px-3 py-6 text-center text-2xs text-ink-muted">
                  暂无预警，库存、物流与任务都正常
                </p>
              ) : (
                items.map((n) => (
                  <button
                    key={n.id}
                    onClick={() => navigate(n.path ?? '/')}
                    className="flex w-full items-start gap-2 rounded px-2 py-2 text-left transition-colors hover:bg-[#f7f8fa]"
                  >
                    <span className={cn('mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full', TONE_DOT[n.tone])} />
                    <span className="min-w-0 flex-1">
                      <span className="block truncate text-sm font-medium text-ink">{n.title}</span>
                      <span className="mt-0.5 block text-2xs leading-5 text-ink-muted">{n.description}</span>
                    </span>
                  </button>
                ))
              )}
            </div>
            <div className="flex items-center justify-between border-t border-line px-3 py-2">
              <button
                onClick={() => {
                  setReadAt(Date.now())
                  navigate('/inventory')
                }}
                className="text-2xs font-medium text-brand hover:text-brand-hover"
              >
                查看全部预警
              </button>
              <span className="text-2xs text-ink-muted">
                {readAt ? `上次标记 ${relativeTime(new Date(readAt).toISOString())}` : '实时来自接口'}
              </span>
            </div>
          </DropdownContent>
        </Dropdown>

        {/* 帮助 */}
        <Dropdown>
          <DropdownTrigger asChild>
            <button
              className="hidden rounded-md p-1.5 text-ink-soft transition-colors hover:bg-[#f1f2f5] hover:text-ink sm:block"
              aria-label="帮助"
            >
              <CircleHelp className="h-[18px] w-[18px]" />
            </button>
          </DropdownTrigger>
          <DropdownContent className="w-[260px]">
            <DropdownLabel>帮助与文档</DropdownLabel>
            <DropdownItem icon={<BookOpen className="h-3.5 w-3.5" />} onSelect={() => navigate('/reports')}>
              验收与对账报告
            </DropdownItem>
            <DropdownItem
              icon={<ExternalLink className="h-3.5 w-3.5" />}
              onSelect={() => window.open('/docs', '_blank')}
              shortcut="API"
            >
              OpenAPI 接口文档
            </DropdownItem>
            <DropdownSeparator />
            <DropdownLabel>快捷键</DropdownLabel>
            <div className="space-y-1 px-2 py-1">
              {[
                ['全局搜索', '⌘ / Ctrl + K'],
                ['选择结果', '↑ ↓'],
                ['打开结果', 'Enter'],
                ['关闭浮层', 'Esc'],
              ].map(([label, key]) => (
                <div key={label} className="flex items-center justify-between text-2xs text-ink-soft">
                  <span>{label}</span>
                  <Kbd>{key}</Kbd>
                </div>
              ))}
            </div>
            <DropdownSeparator />
            <DropdownItem
              icon={<Keyboard className="h-3.5 w-3.5" />}
              onSelect={() => setSearchOpen(true)}
              shortcut="⌘K"
            >
              打开命令面板
            </DropdownItem>
          </DropdownContent>
        </Dropdown>

        <div className="mx-0.5 hidden h-5 w-px bg-line sm:block" />

        {/* 头像 */}
        <Dropdown>
          <DropdownTrigger asChild>
            <button className="flex items-center gap-2 rounded-md py-1 pl-1 pr-1.5 transition-colors hover:bg-[#f4f5f7]">
              <span className="flex h-8 w-8 items-center justify-center rounded-full bg-gradient-to-br from-indigo-500 to-violet-600 text-2xs font-semibold text-white">
                运营
              </span>
              {/* whitespace-nowrap + shrink-0：1024 这类窄宽度下顶栏被挤时，
                  「运营管理员」会被压成两行，头像块跟着变高 */}
              <span className="hidden shrink-0 whitespace-nowrap text-left leading-tight lg:block">
                <span className="block text-sm font-medium text-ink">运营管理员</span>
                <span className="block text-2xs text-ink-muted">蛮多多</span>
              </span>
            </button>
          </DropdownTrigger>
          <DropdownContent className="w-[280px]">
            <div className="px-2 py-2">
              <div className="flex items-center gap-2">
                <span className="flex h-8 w-8 items-center justify-center rounded-full bg-gradient-to-br from-indigo-500 to-violet-600 text-xs font-semibold text-white">
                  运营
                </span>
                <div className="min-w-0">
                  <p className="truncate text-xs font-semibold text-ink">运营管理员</p>
                  <p className="truncate text-2xs text-ink-muted">本地部署 · 单租户</p>
                </div>
              </div>
              <div className="mt-2.5 space-y-1 rounded-md bg-surface-muted p-2">
                <div className="flex items-center justify-between text-2xs">
                  <span className="text-ink-muted">数据模式</span>
                  <span className="font-medium text-ink">{statusLabel(mode)}</span>
                </div>
                <div className="flex items-center justify-between text-2xs">
                  <span className="text-ink-muted">数据库</span>
                  <span className="font-medium text-ink">{health?.db.backend ?? '—'}</span>
                </div>
                <div className="flex items-center justify-between text-2xs">
                  <span className="text-ink-muted">队列 broker</span>
                  <span className="font-medium text-ink">{queue?.broker_kind ?? '—'}</span>
                </div>
                <div className="flex items-center justify-between text-2xs">
                  <span className="text-ink-muted">大模型</span>
                  <span className="max-w-[140px] truncate font-medium text-ink">
                    {health?.llm.model ?? '未配置'}
                  </span>
                </div>
              </div>
              {error && (
                <p className="mt-2 flex items-start gap-1.5 rounded bg-danger-soft px-2 py-1.5 text-2xs leading-4 text-danger">
                  <AlertTriangle className="mt-0.5 h-3 w-3 shrink-0" />
                  {error.friendly}
                </p>
              )}
            </div>
            <DropdownSeparator />
            <DropdownItem icon={<RefreshCw className="h-3.5 w-3.5" />} onSelect={refresh}>
              刷新运行时状态
            </DropdownItem>
            <DropdownItem icon={<Database className="h-3.5 w-3.5" />} onSelect={() => navigate('/data-sources')}>
              数据源与模式切换
            </DropdownItem>
            <DropdownItem icon={<Settings className="h-3.5 w-3.5" />} onSelect={() => navigate('/settings')}>
              系统设置
            </DropdownItem>
            <DropdownSeparator />
            <div className="px-2 py-1.5 text-2xs text-ink-muted">
              <p className="flex items-center gap-1">
                <Sparkles className="h-3 w-3" /> v0.2.0 · {health?.agents ?? 13} 个 Agent
              </p>
              <p className="mt-0.5 flex items-center gap-1">
                <User className="h-3 w-3" /> 本系统无登录体系，仅限本地/内网使用
              </p>
            </div>
          </DropdownContent>
        </Dropdown>
      </header>

      <GlobalSearch open={searchOpen} onOpenChange={setSearchOpen} />
    </>
  )
}
