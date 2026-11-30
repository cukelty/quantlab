import { Button, Result } from 'antd'
import { Component, type ErrorInfo, type ReactNode } from 'react'

/**
 * 页面级兜底：单个页面渲染崩了，只挂这一块 + 给出可复制的错误信息，
 * 不再是整站白屏（曾经 Settings 把一个对象直接渲染成 child，整站全白）。
 */
export default class ErrorBoundary extends Component<
  { children: ReactNode; resetKey?: string },
  { err: Error | null }
> {
  state = { err: null as Error | null }

  static getDerivedStateFromError(err: Error) {
    return { err }
  }

  componentDidCatch(err: Error, info: ErrorInfo) {
    // 留在控制台，方便开发者一眼定位组件栈
    console.error('[page crash]', err, info.componentStack)
  }

  componentDidUpdate(prev: { resetKey?: string }) {
    if (prev.resetKey !== this.props.resetKey && this.state.err) this.setState({ err: null })
  }

  render() {
    if (!this.state.err) return this.props.children
    return (
      <Result
        status="error"
        title="这个页面渲染出错了"
        subTitle={<span style={{ fontFamily: 'monospace', fontSize: 12 }}>{String(this.state.err.message).slice(0, 300)}</span>}
        extra={<Button type="primary" onClick={() => this.setState({ err: null })}>重试</Button>}
      />
    )
  }
}
