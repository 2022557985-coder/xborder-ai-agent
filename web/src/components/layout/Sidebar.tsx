import * as React from 'react'
import { NavLink, useLocation } from 'react-router-dom'
import { ChevronDown, PanelLeftClose, PanelLeftOpen, Sparkles } from 'lucide-react'
import { cn } from '@/lib/utils'
import { NAV_GROUPS } from '@/lib/nav'
import { Hint } from '@/components/ui/primitives'
import { usePersistentState } from '@/lib/hooks'

export function Sidebar({
  collapsed,
  onToggleCollapse,
  onNavigate,
  mobileOpen,
  onCloseMobile,
}: {
  collapsed: boolean
  onToggleCollapse: () => void
  onNavigate?: () => void
  mobileOpen?: boolean
  onCloseMobile?: () => void
}) {
  const location = useLocation()
  const [openGroups, setOpenGroups] = usePersistentState<string[]>(
    'nav-groups',
    NAV_GROUPS.map((g) => g.key),
  )

  const isGroupOpen = (key: string) => openGroups.includes(key)
  const toggleGroup = (key: string) => {
    setOpenGroups((prev) => (prev.includes(key) ? prev.filter((k) => k !== key) : [...prev, key]))
  }

  // 当前路由所在分组默认展开，避免折叠状态下「页面在但看不见」
  React.useEffect(() => {
    const group = NAV_GROUPS.find((g) => g.items.some((i) => i.path === location.pathname))
    if (group && !openGroups.includes(group.key)) {
      setOpenGroups((prev) => [...prev, group.key])
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [location.pathname])

  return (
    <aside
      className={cn(
        'z-50 flex h-full shrink-0 flex-col border-r border-white/[0.06] bg-navy-900 transition-[width] duration-200',
        collapsed ? 'w-[72px]' : 'w-[268px]',
        // 移动端：抽屉式
        'max-lg:fixed max-lg:inset-y-0 max-lg:left-0 max-lg:w-[268px] max-lg:shadow-pop',
        mobileOpen ? 'max-lg:animate-slide-in-right max-lg:translate-x-0' : 'max-lg:-translate-x-full max-lg:transition-transform',
      )}
      aria-label="主导航"
    >
      {/* Logo */}
      <div className={cn('flex h-[60px] items-center gap-2.5 border-b border-white/[0.06]', collapsed ? 'justify-center px-2' : 'px-4')}>
        <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-gradient-to-br from-indigo-500 to-indigo-700 shadow-[0_2px_8px_rgba(79,70,229,.35)]">
          <Sparkles className="h-[18px] w-[18px] text-white" />
        </div>
        {!collapsed && (
          <div className="min-w-0 flex-1">
            <p className="truncate text-sm font-semibold leading-5 text-white">蛮多多选品调研测试</p>
            <p className="truncate whitespace-nowrap text-[12px] leading-4 text-white/40">AI Commerce Platform</p>
          </div>
        )}
      </div>

      {/* 菜单 */}
      {/* min-h-0 必需：flex 子项默认 min-height:auto，导航内容比视口高时不会收缩，
          而是溢出到整个文档，导致每个页面都能整页滚一屏空白 */}
      <nav className="sidebar-scroll min-h-0 flex-1 overflow-y-auto overflow-x-hidden px-2 py-3">
        {NAV_GROUPS.map((group) => {
          const open = isGroupOpen(group.key)
          const groupActive = group.items.some((i) => i.path === location.pathname)
          return (
            <div key={group.key} className="mb-0.5">
              {collapsed ? (
                <div className="mx-auto my-2 h-px w-6 bg-white/[0.08]" />
              ) : (
                <button
                  onClick={() => toggleGroup(group.key)}
                  className={cn(
                    'group flex w-full items-center justify-between rounded px-2 py-1.5 text-[12px] font-semibold uppercase tracking-wider transition-colors',
                    groupActive ? 'text-white/70' : 'text-white/35 hover:text-white/60',
                  )}
                >
                  <span>{group.label}</span>
                  <ChevronDown
                    className={cn('h-3 w-3 transition-transform duration-200', !open && '-rotate-90 opacity-0 group-hover:opacity-100')}
                  />
                </button>
              )}

              {(open || collapsed) && (
                <div className={cn('space-y-0.5', !collapsed && 'mt-0.5')}>
                  {group.items.map((item) => {
                    const active = location.pathname === item.path
                    const Icon = item.icon
                    const link = (
                      <NavLink
                        key={item.key}
                        to={item.path}
                        onClick={onNavigate}
                        className={cn(
                          'relative flex items-center rounded-md text-sm transition-colors duration-150',
                          collapsed ? 'mx-auto h-10 w-10 justify-center' : 'gap-2.5 px-2 py-[7px]',
                          active
                            ? 'bg-white/[0.08] font-medium text-white'
                            : 'text-white/55 hover:bg-white/[0.04] hover:text-white/85',
                        )}
                      >
                        {active && !collapsed && (
                          <span className="absolute -left-2 top-1/2 h-4 w-[2px] -translate-y-1/2 rounded-r bg-indigo-400" />
                        )}
                        <Icon className={cn('h-[17px] w-[17px] shrink-0', active ? 'text-indigo-300' : 'text-white/45')} />
                        {!collapsed && <span className="truncate">{item.label}</span>}
                      </NavLink>
                    )
                    return collapsed ? (
                      <Hint key={item.key} content={item.label} side="right">
                        <div>{link}</div>
                      </Hint>
                    ) : (
                      link
                    )
                  })}
                </div>
              )}
            </div>
          )
        })}
      </nav>

      {/* 底部 */}
      <div className={cn('border-t border-white/[0.06] p-2', collapsed && 'flex justify-center')}>
        {collapsed ? (
          <Hint content="展开侧边栏" side="right">
            <button
              onClick={onToggleCollapse}
              className="flex h-8 w-8 items-center justify-center rounded-md text-white/40 transition-colors hover:bg-white/[0.06] hover:text-white/80"
              aria-label="展开侧边栏"
            >
              <PanelLeftOpen className="h-4 w-4" />
            </button>
          </Hint>
        ) : (
          <div className="flex items-center justify-between px-1">
            <div className="min-w-0">
              <p className="text-[12px] text-white/40">v0.2.0 · 本地部署</p>
              <p className="truncate text-[12px] text-white/30">PostgreSQL + Celery</p>
            </div>
            <button
              onClick={onToggleCollapse}
              className="rounded p-1 text-white/35 transition-colors hover:bg-white/[0.06] hover:text-white/75"
              aria-label="收起侧边栏"
            >
              <PanelLeftClose className="h-4 w-4" />
            </button>
          </div>
        )}
      </div>

      {/* 移动端遮罩由外层负责 */}
      {mobileOpen && (
        <button
          className="absolute inset-0 -z-10 hidden max-lg:block"
          aria-label="关闭菜单"
          onClick={onCloseMobile}
        />
      )}
    </aside>
  )
}
