import { Input, Select, Space } from 'antd'

/**
 * 标的池选项统一口径。
 * 可用名字以后端 `resolve_universe` 为准：demo / hs300 / zz500 / zz1000 / all /
 * index:<代码> / custom:<代码,代码>。这里只列表单里能直接选的常用项，
 * 自定义走 `custom:` 前缀。
 */
export interface UniverseOption {
  value: string
  label: string
}

export const UNIVERSE_OPTIONS: UniverseOption[] = [
  { value: 'demo', label: '内置样例池（30 只龙头）' },
  { value: 'hs300', label: '沪深300 成分' },
  { value: 'zz500', label: '中证500 成分' },
  { value: 'zz1000', label: '中证1000 成分' },
  { value: 'all', label: '全市场在市（约 5500 只，慎用）' },
  { value: 'custom', label: '自定义代码（逗号分隔）' },
]

export const DEFAULT_UNIVERSE = 'demo'

const CUSTOM_PREFIX = 'custom:'

export function isCustomUniverse(v?: string): boolean {
  return !!v && v.startsWith(CUSTOM_PREFIX)
}

interface Props {
  value?: string
  onChange?: (v: string) => void
  disabled?: boolean
}

/**
 * 池子选择器：预设项 + 自定义代码输入。
 * 放在 antd Form.Item（name="universe"）里使用时，value/onChange 由表单注入。
 */
export default function UniverseSelect({ value, onChange, disabled }: Props) {
  const custom = isCustomUniverse(value)
  const codes = custom ? value!.slice(CUSTOM_PREFIX.length) : ''
  const selectValue = custom ? 'custom' : (value ?? undefined)
  return (
    <Space.Compact style={{ width: '100%' }}>
      <Select
        style={{ flex: 1 }}
        disabled={disabled}
        value={selectValue}
        options={UNIVERSE_OPTIONS}
        onChange={(v) => onChange?.(v === 'custom' ? CUSTOM_PREFIX : v)}
      />
      {custom && (
        <Input
          style={{ flex: 1 }}
          disabled={disabled}
          placeholder="600519,000001"
          value={codes}
          onChange={(e) => onChange?.(`${CUSTOM_PREFIX}${e.target.value}`)}
        />
      )}
    </Space.Compact>
  )
}
