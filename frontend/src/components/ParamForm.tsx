import { Form, Input, InputNumber, Select } from 'antd'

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
          return (
            <Form.Item key={key} name={key} label={label} tooltip={tip}>
              <InputNumber
                style={{ width: '100%' }}
                min={raw.minimum}
                max={raw.maximum}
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
