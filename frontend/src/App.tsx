import {
  ApiOutlined, AreaChartOutlined, DatabaseOutlined, ExperimentOutlined,
  FundOutlined, HomeOutlined, LineChartOutlined, RocketOutlined, SafetyOutlined, SettingOutlined, ThunderboltOutlined,
} from '@ant-design/icons'
import { Layout, Menu, Tag } from 'antd'
import { useEffect, useState } from 'react'
import { Link, Route, Routes, useLocation, useNavigate } from 'react-router-dom'
import { api } from './api/client'
import BacktestCenter from './pages/BacktestCenter'
import DataCenter from './pages/DataCenter'
import Experiments from './pages/Experiments'
import FactorLab from './pages/FactorLab'
import Overview from './pages/Overview'
import RunDetail from './pages/RunDetail'
import Settings from './pages/Settings'
import StrategyCenter from './pages/StrategyCenter'
import StrategyDetail from './pages/StrategyDetail'
import PaperTrade from './pages/PaperTrade'
import Validation from './pages/Validation'

const { Sider, Header, Content } = Layout

const NAV = [
  { key: '/', icon: <HomeOutlined />, label: '总览' },
  { key: '/data', icon: <DatabaseOutlined />, label: '数据中心' },
  { key: '/strategies', icon: <ThunderboltOutlined />, label: '策略中心' },
  { key: '/backtests', icon: <AreaChartOutlined />, label: '回测中心' },
  { key: '/factors', icon: <LineChartOutlined />, label: '因子实验室' },
  { key: '/validation', icon: <SafetyOutlined />, label: '验证工作台' },
  { key: '/paper', icon: <RocketOutlined />, label: '纸面交易' },
  { key: '/experiments', icon: <ExperimentOutlined />, label: '实验对比' },
  { key: '/settings', icon: <SettingOutlined />, label: '设置' },
]

export default function App() {
  const nav = useNavigate()
  const loc = useLocation()
  const [latest, setLatest] = useState<string>('—')

  useEffect(() => {
    api.dashboard().then((d) => setLatest(d.latest_data || '无数据')).catch(() => {})
  }, [loc.pathname])

  const selected = NAV.find((n) => n.key !== '/' && loc.pathname.startsWith(n.key))?.key || '/'

  return (
    <Layout style={{ minHeight: '100vh' }}>
      <Sider width={214} style={{ borderRight: '1px solid #131d33' }}>
        <div className="ql-sider-logo">
          <div className="mark">Q</div>
          <div>
            <div className="name">QuantLab</div>
            <div className="sub">A 股量化研究平台</div>
          </div>
        </div>
        <Menu
          mode="inline"
          selectedKeys={[selected]}
          style={{ borderInlineEnd: 'none', padding: '4px 10px' }}
          onClick={(e) => nav(e.key)}
          items={NAV.map((n) => ({ key: n.key, icon: n.icon, label: n.label }))}
        />
        <div style={{ position: 'absolute', bottom: 18, left: 18, right: 18, color: '#5d6c8a', fontSize: 11.5 }}>
          <FundOutlined /> 数据更新至
          <Tag color="blue" style={{ marginLeft: 8, fontSize: 11 }}>
            {latest}
          </Tag>
        </div>
      </Sider>
      <Layout>
        <Header className="ql-header">
          <div style={{ color: '#93a3c2', fontSize: 13 }}>
            {NAV.find((n) => n.key === selected)?.label}
            <span style={{ color: '#3f4d68', margin: '0 8px' }}>/</span>
            <span style={{ color: '#5b6a88' }}>本地研究与回测</span>
          </div>
          <div style={{ display: 'flex', gap: 14, alignItems: 'center' }}>
            <Tag color="geekblue" style={{ margin: 0 }}>
              <ApiOutlined /> <Link to="/settings" style={{ color: 'inherit' }}>API 文档 /docs</Link>
            </Tag>
          </div>
        </Header>
        <Content className="ql-content">
          <Routes>
            <Route path="/" element={<Overview />} />
            <Route path="/data" element={<DataCenter />} />
            <Route path="/strategies" element={<StrategyCenter />} />
            <Route path="/strategies/:id" element={<StrategyDetail />} />
            <Route path="/backtests" element={<BacktestCenter />} />
            <Route path="/backtests/:id" element={<RunDetail />} />
            <Route path="/factors" element={<FactorLab />} />
            <Route path="/validation" element={<Validation />} />
            <Route path="/paper" element={<PaperTrade />} />
            <Route path="/experiments" element={<Experiments />} />
            <Route path="/settings" element={<Settings />} />
          </Routes>
        </Content>
      </Layout>
    </Layout>
  )
}
