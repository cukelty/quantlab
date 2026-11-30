import { LockOutlined, UserOutlined } from '@ant-design/icons'
import { Button, Card, Form, Input, Typography, message } from 'antd'
import { useEffect, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { api, auth } from '../api/client'

/**
 * 登录 / 首次建管理员。
 * 两种状态共用一个页面：系统里还没有任何用户时，这里就是"创建管理员"，
 * 建完自动登录 —— 不用再教用户去点第二遍。
 */
export default function Login() {
  const nav = useNavigate()
  const [sp] = useSearchParams()
  const [needsBootstrap, setNeedsBootstrap] = useState<boolean | null>(null)
  const [loading, setLoading] = useState(false)

  useEffect(() => {
    api.authStatus().then((s) => setNeedsBootstrap(s.users === 0)).catch(() => setNeedsBootstrap(false))
  }, [])

  const submit = async (v: any) => {
    setLoading(true)
    try {
      if (needsBootstrap) {
        await api.createUser({ username: v.username, password: v.password, role: 'admin' })
      }
      const r = await api.login(v.username, v.password)
      auth.set(r.token)
      message.success(`欢迎，${r.user.display_name || r.user.username}`)
      nav(sp.get('from') || '/', { replace: true })
    } catch (e: any) {
      message.error(e.message)
    } finally {
      setLoading(false)
    }
  }

  return (
    <div style={{
      minHeight: '100vh', display: 'flex', alignItems: 'center', justifyContent: 'center',
      background: 'radial-gradient(1000px 500px at 50% -10%, #14213d 0%, #0a1120 60%, #070c17 100%)',
    }}>
      <Card style={{ width: 380, background: '#0f1728', border: '1px solid #1b2740' }}>
        <div style={{ textAlign: 'center', marginBottom: 18 }}>
          <div style={{
            width: 46, height: 46, borderRadius: 12, margin: '0 auto 10px',
            background: 'linear-gradient(135deg,#3b82f6,#8b5cf6)', display: 'flex',
            alignItems: 'center', justifyContent: 'center', fontSize: 22, fontWeight: 700, color: '#fff',
          }}>Q</div>
          <Typography.Title level={4} style={{ margin: 0 }}>QuantLab</Typography.Title>
          <div style={{ color: '#7f90b0', fontSize: 12.5, marginTop: 4 }}>
            {needsBootstrap === null ? '正在检查系统状态…'
              : needsBootstrap ? '还没有账号，先创建管理员' : '登录后开始研究'}
          </div>
        </div>

        <Form layout="vertical" onFinish={submit} requiredMark={false}>
          <Form.Item name="username" label="用户名" rules={[{ required: true, min: 2 }]}>
            <Input prefix={<UserOutlined />} placeholder="比如 admin" autoFocus />
          </Form.Item>
          <Form.Item name="password" label="密码" rules={[{ required: true, min: 6, message: '至少 6 位' }]}>
            <Input.Password prefix={<LockOutlined />} placeholder="至少 6 位" />
          </Form.Item>
          <Button type="primary" htmlType="submit" block loading={loading} disabled={needsBootstrap === null}>
            {needsBootstrap ? '创建管理员并进入' : '登录'}
          </Button>
        </Form>

        <div style={{ color: '#5d6c8a', fontSize: 11.5, marginTop: 14, lineHeight: 1.7 }}>
          数据在你自己机器上：每个账号有独立的策略仓库、回测记录和纸面账户，
          内置策略对普通账号只读（可以复制一份再改）。
        </div>
      </Card>
    </div>
  )
}
