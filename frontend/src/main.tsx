import { ConfigProvider, theme } from 'antd'
import zhCN from 'antd/locale/zh_CN'
import React from 'react'
import ReactDOM from 'react-dom/client'
import { BrowserRouter } from 'react-router-dom'
import App from './App'
import './styles.css'

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <ConfigProvider
      locale={zhCN}
      theme={{
        algorithm: theme.darkAlgorithm,
        token: {
          colorPrimary: '#3b82f6',
          colorInfo: '#3b82f6',
          colorSuccess: '#22c55e',
          colorError: '#ef4444',
          colorWarning: '#f59e0b',
          borderRadius: 8,
          colorBgBase: '#070b14',
          colorBgContainer: '#0f1626',
          colorBgElevated: '#131c30',
          colorBorder: '#1e2b45',
          colorBorderSecondary: '#172033',
          fontSize: 13,
        },
        components: {
          Layout: { siderBg: '#0a1120', headerBg: '#0a1120', bodyBg: '#070b14' },
          Menu: { itemBg: 'transparent', itemSelectedBg: '#132242' },
          Card: { colorBgContainer: '#0f1626' },
          Table: { headerBg: '#0c1424', rowHoverBg: '#131d33' },
        },
      }}
    >
      <BrowserRouter>
        <App />
      </BrowserRouter>
    </ConfigProvider>
  </React.StrictMode>,
)
