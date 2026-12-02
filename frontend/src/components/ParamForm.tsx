import { Form, Input, InputNumber, Select } from 'antd'

/** 按 schema 数值约束做前端即时校验，越界当场报错，不等后端 400。 */
function numError(spec: Record<string, unknown>, v: unknown): string | null {
  if (v === null || v === undefined || v === '') return null
  const n = Number(v)
  if (Number.isNaN(n)) return '应为数字'
  const num = (k: string): number | undefined =>
    typeof spec[k] === 'number' ? (spec[k] as number) : undefined
  const min = num('minimum')
  const max = num('maximum')
  const exMin = num('exclusiveMinimum')
  const exMax = num('exclusiveMaximum')
  const step = typeof spec.multipleOf === 'number' ? spec.multipleOf : undefined
  if (min !== undefined && n < min) return `不得小于 ${min}`
  if (max !== undefined && n > max) return `不得大于 ${max}`
  if (exMin !== undefined && n <= exMin) return `必须大于 ${exMin}`
  if (exMax !== undefined && n >= exMax) return `必须小于 ${exMax}`
  if (step !== undefined && step > 0 && Math.abs(n / step - Math.round(n / step)) > 1e-9) {
    return `必须是 ${step} 的整数倍`
  }
  return null
}

/** 根据 JSON Schema 渲染表单字段 —— 策略加参数，前端零改动。 */
export default function SchemaFields({ schema }: { schema: any }) {
  const props = schema?.properties || {}
  return (
    <>
      {Object.entries(props).map(([key, raw]: [string, any]) => {
        const label = raw.title || key
        const tip = raw.description
        if (raw.enum) {
          return (
            <Form.Item key={key} name={key} label={label} tooltip={tip}>
              <Select options={raw.enum.map((v: string) => ({ value: v, label: v }))} />
            </Form.Item>
          )
        }
        if (raw.type === 'integer' || raw.type === 'number') {
          const min = raw.minimum ?? raw.exclusiveMinimum
          const max = raw.maximum ?? raw.exclusiveMaximum
          return (
            <Form.Item
              key={key}
              name={key}
              label={label}
              tooltip={tip}
              rules={[{
                validator: (_, v) => {
                  const err = numError(raw, v)
                  return err ? Promise.reject(new Error(err)) : Promise.resolve()
                },
              }]}
            >
              <InputNumber
                style={{ width: '100%' }}
                min={min}
                max={max}
                step={raw.type === 'integer' ? 1 : 0.1}
              />
            </Form.Item>
          )
        }
        return (
          <Form.Item key={key} name={key} label={label} tooltip={tip}>
            <Input />
          </Form.Item>
        )
      })}
    </>
  )
}

export function defaultsOf(schema: any) {
  const out: Record<string, any> = {}
  const props = schema?.properties || {}
  Object.entries(props).forEach(([k, v]: [string, any]) => {
    if (v.default !== undefined) out[k] = v.default
    else if (v.enum) out[k] = v.enum[0]
  })
  return out
}
