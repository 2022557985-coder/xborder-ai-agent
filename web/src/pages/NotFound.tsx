import { Link } from 'react-router-dom'
import { Compass } from 'lucide-react'
import { Button } from '@/components/ui/primitives'

export default function NotFound() {
  return (
    <div className="card flex flex-col items-center justify-center py-24">
      <div className="mb-4 flex h-12 w-12 items-center justify-center rounded-xl bg-brand-soft text-brand">
        <Compass className="h-6 w-6" />
      </div>
      <h1 className="text-lg font-semibold text-ink">页面不存在</h1>
      <p className="mt-1 max-w-sm text-center text-xs leading-5 text-ink-muted">
        这个地址没有对应的页面。可以从左侧导航进入，或用 ⌘K 搜索页面名称。
      </p>
      <Link to="/" className="mt-5">
        <Button variant="primary" size="md">
          回到经营总览
        </Button>
      </Link>
    </div>
  )
}
