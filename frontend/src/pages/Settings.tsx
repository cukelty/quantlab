import { ApiOutlined, GithubOutlined, InfoCircleOutlined } from '@ant-design/icons'
import { Card, Descriptions, Tag, Typography } from 'antd'
import { useEffect, useState } from 'react'
import { api } from '../api/client'

export default function Settings() {
  const [cfg, setCfg] = useState<any>(null)

  useEffect(() => {
    api.config().then(setCfg).catch(() => {})
  }, [])

  const cost = cfg?.cost || {}

  return (
    <div>
      <h2 className="page-title">设置</h2>
      <div className="page-desc">成本模型、任务参数、接口文档入口。修改默认成本请编辑 backend/app/core/config.py 或 .env。</div>

      <Card className="panel" title="系统信息" style={{ marginBottom: 16 }}>
        <Descriptions column={2} size="small" bordered items={[
          { key: '1', label: '应用', children: cfg?.app },
          { key: '2', label: '版本', children: <Tag color="blue">{cfg?.version}</Tag> },
          { key: '3', label: '默认标的池', children: cfg?.default_universe },
          { key: '4', label: '默认数据源', children: cfg?.default_provider },
          { key: '5', label: '数据目录', children: <span className="ql-mono">{cfg?.data_dir}</span> },
          { key: '6', label: '任务类型', children: (cfg?.task_types || []).join(' / ') },
        ]} />
      </Card>

      <Card className="panel" title="默认成本模型（A 股）" style={{ marginBottom: 16 }}>
        <Descriptions column={3} size="small" bordered items={[
          { key: '1', label: '初始资金', children: Number(cost.initial_cash || 0).toLocaleString() },
          { key: '2', label: '佣金率', children: cost.commission_rate },
          { key: '3', label: '单笔最低佣金', children: `${cost.commission_min} 元` },
          { key: '4', label: '印花税（卖出）', children: cost.stamp_duty_rate },
          { key: '5', label: '过户费', children: cost.transfer_fee_rate },
          { key: '6', label: '滑点', children: `${cost.slippage_bps} bps` },
          { key: '7', label: '成交量参与上限', children: `${(cost.max_volume_participation || 0) * 100}%` },
          { key: '8', label: '最小交易金额', children: `${cost.min_trade_value} 元` },
          { key: '9', label: '最小交易单位', children: `${cost.lot_size} 股` },
        ]} />
      </Card>

      <Card className="panel" title="接口与文档">
        <Typography.Paragraph style={{ color: '#93a3c2', fontSize: 13 }}>
          <ApiOutlined /> 自动生成的 OpenAPI 文档：<a href="/docs" target="_blank" rel="noreferrer">/docs</a>（Swagger UI），
          JSON Schema：<a href="/openapi.json" target="_blank" rel="noreferrer">/openapi.json</a>
        </Typography.Paragraph>
        <Typography.Paragraph style={{ color: '#93a3c2', fontSize: 13 }}>
          <GithubOutlined /> 代码仓库：本地 Git 管理，策略每次保存自动提交；
          远端可推送到 Gitee / GitHub（见 README「推送到远端仓库」一节）。
        </Typography.Paragraph>
        <Typography.Paragraph style={{ color: '#64748b', fontSize: 12.5 }}>
          <InfoCircleOutlined /> 提醒：本平台默认只做研究与回测，不接券商交易接口。
          把回测跑通、纸面验证过再谈实盘，是成本最低的顺序。
        </Typography.Paragraph>
      </Card>
    </div>
  )
}
