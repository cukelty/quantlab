import {
  ApiOutlined, AreaChartOutlined, BulbOutlined, DatabaseOutlined, ExperimentOutlined,
  FundOutlined, HomeOutlined, LineChartOutlined, RocketOutlined, SafetyOutlined, SendOutlined,
  SettingOutlined, ThunderboltOutlined, UserOutlined,
} from '@ant-design/icons'
import { Button, Layout, Menu, Result, Space, Spin, Tag, Tooltip } from 'antd'
import { Suspense, lazy, useEffect, useState } from 'react'
import { Link, Route, Routes, useLocation, useNavigate } from 'react-router-dom'
import { api, auth } from './api/client'
import ErrorBoundary from './components/ErrorBoundary'

// 路由级懒加载：首屏只含框架与总览，其余页面按需拉取
const Overview = lazy(() => import('./pages/Overview'))
const DataCenter = lazy(() => import('./pages/DataCenter'))
const StrategyCenter = lazy(() => import('./pages/StrategyCenter'))
const StrategyDetail = lazy(() => import('./pages/StrategyDetail'))
const BacktestCenter = lazy(() => import('./pages/BacktestCenter'))
const RunDetail = lazy(() => import('./pages/RunDetail'))
const Findings = lazy(() => import('./pages/Findings'))
const FactorLab = lazy(() => import('./pages/FactorLab'))
const Validation = lazy(() => import('./pages/Validation'))
const Live = lazy(() => import('./pages/Live'))
const PaperTrade = lazy(() => import('./pages/PaperTrade'))
const Experiments = lazy(() => import('./pages/Experiments'))
const Settings = lazy(() => import('./pages/Settings'))
const Login = lazy(() => import('./pages/Login'))

const { Sider, Header, Content } = Layout

function NotFound() {
  return (
    <Result
      status="404"
      title="页面不存在"
      subTitle="地址可能拼错了，或者这个页面已经被合并到别处。"
      extra={<Link to="/"><Button type="primary">回总览</Button></Link>}
    />
  )
}

const NAV = [
  { key: '/', icon: <HomeOutlined />, label: '总览' },
  { key: '/data', icon: <DatabaseOutlined />, label: '数据中心' },
  { key: '/strategies', icon: <ThunderboltOutlined />, label: '策略中心' },
  { key: '/backtests', icon: <AreaChartOutlined />, label: '回测中心' },
  { key: '/findings', icon: <BulbOutlined />, label: '结论墙' },
  { key: '/factors', icon: <LineChartOutlined />, label: '因子实验室' },
  { key: '/validation', icon: <SafetyOutlined />, label: '验证工作台' },
  { key: '/paper', icon: <RocketOutlined />, label: '纸面交易' },
  { key: '/live', icon: <SendOutlined />, label: '实盘清单' },
  { key: '/experiments', icon: <ExperimentOutlined />, label: '实验对比' },
  { key: '/settings', icon: <SettingOutlined />, label: '设置' },
]

export default function App() {
  const nav = useNavigate()
  const loc = useLocation()
  const [latest, setLatest] = useState<string>('—')
  const [me, setMe] = useState<any>(null)

  const reloadMe = () => { api.me().then(setMe).catch(() => {}) }

  useEffect(() => {
    if (loc.pathname.startsWith('/login')) return
    api.dashboard().then((d) => setLatest(d.latest_data || '无数据')).catch(() => {})
    reloadMe()
  }, [loc.pathname])

  useEffect(() => {
    const h = () => reloadMe()
    window.addEventListener('ql:me', h)
    return () => window.removeEventListener('ql:me', h)
  }, [])

  if (loc.pathname.startsWith('/login')) {
    return (
      <Suspense fallback={<div style={{ padding: 80, textAlign: 'center' }}><Spin /></div>}>
        <Routes><Route path="/login" element={<Login />} /></Routes>
      </Suspense>
    )
  }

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
          items={NAV.filter((n) => n.key !== '/live' || me?.role === 'admin' || !me?.authenticated)
            .map((n) => ({ key: n.key, icon: n.icon, label: n.label }))}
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
            {me?.authenticated ? (
              <Space size={6}>
                {/* 点名字直接进设置页：之前藏在 hover 菜单里，用户找不到"改资料"在哪 */}
                <Tooltip title="个人设置：改显示名、改密码">
                  <Tag color="purple" style={{ margin: 0, cursor: 'pointer' }} onClick={() => nav('/settings')}>
                    <UserOutlined /> {me.display_name || me.username}
                    {me.role === 'admin' ? ' · 管理员' : ''}
                  </Tag>
                </Tooltip>
                <Button size="small" type="text" onClick={() => {
                  api.logout().finally(() => { auth.clear(); location.href = '/login' })
                }}>退出</Button>
              </Space>
            ) : (
              // 免登录模式也要有入口：不然第一次建管理员时，用户根本找不到登录页
              <Link to="/login">
                <Tag color="blue" style={{ margin: 0, cursor: 'pointer' }}>
                  <UserOutlined /> 登录 / 建管理员
                </Tag>
              </Link>
            )}
          </div>
        </Header>
        <Content className="ql-content">
          <ErrorBoundary resetKey={loc.pathname}>
          <Suspense fallback={<div style={{ padding: 60, textAlign: 'center' }}><Spin /></div>}>
          <Routes>
            <Route path="/" element={<Overview />} />
            <Route path="/data" element={<DataCenter />} />
            <Route path="/strategies" element={<StrategyCenter />} />
            <Route path="/strategies/:id" element={<StrategyDetail />} />
            <Route path="/backtests" element={<BacktestCenter />} />
            <Route path="/backtests/:id" element={<RunDetail />} />
            <Route path="/findings" element={<Findings />} />
            <Route path="/factors" element={<FactorLab />} />
            <Route path="/validation" element={<Validation />} />
            <Route path="/paper" element={<PaperTrade />} />
            <Route path="/live" element={<Live />} />
            <Route path="/experiments" element={<Experiments />} />
            <Route path="/settings" element={<Settings />} />
            <Route path="/login" element={<Login />} />
            <Route path="*" element={<NotFound />} />
          </Routes>
          </Suspense>
          </ErrorBoundary>
        </Content>
      </Layout>
    </Layout>
  )
}
