import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { ThemeProvider } from '@mui/material/styles'
import CssBaseline from '@mui/material/CssBaseline'
import './index.css'
import theme from './theme'
import App from './App'

// Keep the app exactly the size of the visible screen on phones, including
// while the on-screen keyboard is open, and undo Safari's scroll-on-focus.
const vv = window.visualViewport
if (vv) {
  const fit = () => {
    if (vv.scale > 1.01) return // the user pinch-zoomed: leave the layout alone
    document.documentElement.style.setProperty('--app-height', `${Math.round(vv.height)}px`)
    if (window.scrollY || window.scrollX) window.scrollTo(0, 0)
  }
  vv.addEventListener('resize', fit)
  vv.addEventListener('scroll', fit)
  fit()
}

createRoot(document.getElementById('root')).render(
  <StrictMode>
    <ThemeProvider theme={theme}>
      <CssBaseline />
      <App />
    </ThemeProvider>
  </StrictMode>,
)
