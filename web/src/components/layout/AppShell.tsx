import * as React from 'react'
import { Outlet, useLocation } from 'react-router-dom'
import { Sidebar } from './Sidebar'
import { TopBar } from './TopBar'
import { AlertCircle } from 'lucide-react'
import { usePersistentState } from '@/lib/hooks'

/**
 * 页面级懒加载占位：与页面真实骨架同构（标题条 + 指标条 + 卡片区），
 * 避免切换模块时出现整屏空白。
 */
function PageFallback() {
  return (
    <div className="animate-pulse">
      <div className="mb-5">
        <div className="h-6 w-40 rounded bg-[#eceef2]" />
        <div className="mt-2 h-3 w-2/3 max-w-xl rounded bg-[#f1f2f5]" />
      </div>
      <div className="mb-4 grid grid-cols-2 gap-3 lg:grid-cols-6">
        {Array.from({ length: 6 }).map((_, i) => (
          <div key={i} className="card h-[74px]" />
        ))}
      </div>
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-3">
        <div className="card h-[300px] xl:col-span-2" />
        <div className="card h-[300px]" />
      </div>
    </div>
  )
}

/**
 * 页面级错误边界：单个页面渲染异常时只替换内容区，
 * 侧栏与顶栏保持可用，用户可以切到别的页面而不是整站白屏。
 */
class PageErrorBoundary extends React.Component<
  { children: React.ReactNode; routeKey: string },
  { error: Error | null }
> {
  state = { error: null as Error | null }

  static getDerivedStateFromError(error: Error) {
    return { error }
  }

  componentDidUpdate(prev: { routeKey: string }) {
    if (prev.routeKey !== this.props.routeKey && this.state.error) {
      this.setState({ error: null })
    }
  }

  render() {
    if (this.state.error) {
      return (
        <div className="card flex flex-col items-center justify-center px-6 py-16 text-center">
          <div className="mb-3 flex h-10 w-10 items-center justify-center rounded-lg bg-danger-soft text-danger">
            <AlertCircle className="h-5 w-5" />
          </div>
          <p className="text-sm font-medium text-ink">这个页面渲染出错了</p>
          <p className="mt-1 max-w-lg text-xs leading-5 text-ink-muted">
            其余页面不受影响，可以从左侧切换。错误信息如下，便于定位接口字段与预期不一致的问题：
          </p>
          <code className="mt-2 max-w-full overflow-x-auto rounded bg-[#f4f5f7] px-2 py-1 text-2xs text-danger">
            {this.state.error.message}
          </code>
          <button
            type="button"
            onClick={() => this.setState({ error: null })}
            className="mt-4 rounded-md border border-line-strong bg-surface px-3 py-1.5 text-xs font-medium text-ink hover:bg-surface-muted"
          >
            重新渲染
          </button>
        </div>
      )
    }
    return this.props.children
  }
}

/**
 * 应用骨架：深色侧栏 + 顶栏 + 内容区。
 * 侧栏折叠状态持久化；移动端为抽屉式，路由变化时自动收起。
 */
export function AppShell() {
  const location = useLocation()
  const [collapsed, setCollapsed] = usePersistentState('sidebar-collapsed', false)
  const [mobileOpen, setMobileOpen] = React.useState(false)
  const mainRef = React.useRef<HTMLElement>(null)

  React.useEffect(() => {
    setMobileOpen(false)
    // 滚动容器已从 window 移到 <main>：切页时复位内部滚动，否则新页面会停在上一页的位置
    mainRef.current?.scrollTo({ top: 0 })
    window.scrollTo({ top: 0 })
  }, [location.pathname])

  return (
    // 骨架锁死视口高度：侧栏与内容各自内部滚动。
    // 若用 min-h-screen，侧栏导航（27 项）比视口高就会把整个文档撑高，
    // 每个页面底部都会凭空多出一大块空白。
    <div className="flex h-screen overflow-hidden bg-canvas">
      {mobileOpen && (
        <div
          className="fixed inset-0 z-40 animate-fade-in bg-[#0c111d]/45 lg:hidden"
          onClick={() => setMobileOpen(false)}
          aria-hidden
        />
      )}

      <Sidebar
        collapsed={collapsed}
        onToggleCollapse={() => setCollapsed((v) => !v)}
        onNavigate={() => setMobileOpen(false)}
        mobileOpen={mobileOpen}
        onCloseMobile={() => setMobileOpen(false)}
      />

      <div className="flex min-h-0 min-w-0 flex-1 flex-col">
        <TopBar
          onOpenMobileNav={() => setMobileOpen(true)}
          navCollapsed={collapsed}
          onToggleNav={() => setCollapsed((v) => !v)}
        />
        <main ref={mainRef} className="min-h-0 flex-1 overflow-y-auto px-3 py-3 lg:px-4 lg:py-4">
          <div
            key={location.pathname}
            className="mx-auto flex h-full min-h-full w-full max-w-[1760px] animate-fade-in flex-col"
          >
            <PageErrorBoundary routeKey={location.pathname}>
              <React.Suspense fallback={<PageFallback />}>
                <Outlet />
              </React.Suspense>
            </PageErrorBoundary>
          </div>
        </main>
        <footer className="shrink-0 border-t border-line px-6 py-2.5 text-2xs text-ink-muted">
          蛮多多选品调研测试 · 本地部署 · 数据模式以顶栏标识为准，模拟数据不代表真实经营业绩
        </footer>
      </div>
    </div>
  )
}
