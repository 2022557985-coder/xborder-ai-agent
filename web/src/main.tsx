import React from 'react'
import { createRoot } from 'react-dom/client'
import App from './App'
import './index.css'
import { AppProvider } from './lib/app-context'
import { ToastProvider } from './components/ui/overlay'
import { TooltipProvider } from './components/ui/primitives'

createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <AppProvider>
      <ToastProvider>
        <TooltipProvider delayDuration={200} skipDelayDuration={300}>
          <App />
        </TooltipProvider>
      </ToastProvider>
    </AppProvider>
  </React.StrictMode>,
)
