/** 成对双模型对照接口封装：任务、回执、补算、核对与分歧报告。 */
import { request } from './client'

export type PairTask = {
  id: number
  status: string
  任务名称: string
  负责人: string
  left_model_id: number
  right_model_id: number
  left_model_version: string
  right_model_version: string
  案例数量: number
  开始时间: string
  登记编号: string
}

export type PairItem = {
  id: number
  status: string
  pair_task_id: number
  case_id: number
  case_ref: string
  case_body_snapshot: string
  body_fingerprint: string
  left_adopted_call_id: number | null
  right_adopted_call_id: number | null
}

export type PairCall = {
  id: number
  status: string
  pair_task_id: number
  pair_item_id: number
  side: 'left' | 'right'
  side_label: string
  model_id: number
  attempt: number
  body_fingerprint: string
  created_at: string
  closed_at: string | null
}

export type PairReceipt = {
  id: number
  status: '有效' | '已采纳' | '已拒绝'
  pair_task_id: number
  pair_item_id: number
  call_id: number | null
  side: 'left' | 'right'
  side_label: string
  purpose: string
  predicted_category: string
  confidence: number | string
  received_at: string
  reject_reason: string
  case_ref: string
}

export type CheckRow = {
  item_id: number
  case_ref: string
  case_id: number
  status: string
  left_adopted_call_id: number | null
  right_adopted_call_id: number | null
  missing_sides: ('left' | 'right')[]
  receipts: {
    receipt_id: number
    call_id: number | null
    side: 'left' | 'right'
    purpose: string
    status: string
    reject_reason: string
  }[]
}

export type CheckSnapshot = {
  task: PairTask
  total: number
  ready: number
  waiting: number
  items: CheckRow[]
}

export type ReportRow = {
  item_id: number
  case_ref: string
  body_fingerprint: string
  left: SideResult
  right: SideResult
  is_divergence: boolean
}

export type SideResult = {
  call_id: number
  receipt_id: number | null
  model_version: string
  predicted_category: string | null
  confidence: number | string | null
}

export type PairReport = {
  id: number
  报告名称: string
  登记编号: string
  发布时间: string
  案例数量: number
  分歧数量: number
  left_model_version: string
  right_model_version: string
  rows: ReportRow[]
  rejected_receipts: {
    receipt_id: number
    case_ref: string
    side: string
    call_id: number | null
    reason: string
  }[]
}

async function asJson<T>(response: Response): Promise<T> {
  if (response.ok) return (await response.json()) as T
  let detail = `接口返回 ${response.status}`
  try {
    const body = await response.json()
    detail = typeof body.detail === 'string' ? body.detail : body.detail?.message ?? detail
  } catch {
    /* 保留默认错误文案 */
  }
  throw new Error(detail)
}

export async function listPairTasks(): Promise<PairTask[]> {
  const response = await request('/api/pair/tasks')
  const body = await asJson<{ items: PairTask[] }>(response)
  return body.items
}

export async function createPairTask(payload: {
  task_name: string
  case_ids: number[]
  left_model_id: number
  right_model_id: number
  owner?: string
}): Promise<{ ok: boolean; message: string; entry: PairTask }> {
  const response = await request('/api/pair/tasks', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
  return asJson(response)
}

export async function getPairCheck(taskId: number): Promise<CheckSnapshot> {
  const response = await request(`/api/pair/tasks/${taskId}/check`)
  return asJson(response)
}

export async function getPairItems(taskId: number): Promise<PairItem[]> {
  const response = await request(`/api/pair/tasks/${taskId}/items`)
  const body = await asJson<{ items: PairItem[] }>(response)
  return body.items
}

export async function getPairCalls(taskId: number): Promise<PairCall[]> {
  const response = await request(`/api/pair/tasks/${taskId}/calls`)
  const body = await asJson<{ items: PairCall[] }>(response)
  return body.items
}

export async function getPairReceipts(taskId: number): Promise<PairReceipt[]> {
  const response = await request(`/api/pair/tasks/${taskId}/receipts`)
  const body = await asJson<{ items: PairReceipt[] }>(response)
  return body.items
}

export async function writePairResults(taskId: number): Promise<{ ok: boolean; message: string }> {
  const response = await request(`/api/pair/tasks/${taskId}/write-results`, {
    method: 'POST',
    body: JSON.stringify({}),
  })
  return asJson(response)
}

export async function publishPairReport(taskId: number): Promise<{ ok: boolean; message: string; entry: PairReport }> {
  const response = await request(`/api/pair/tasks/${taskId}/publish`, {
    method: 'POST',
    body: JSON.stringify({}),
  })
  return asJson(response)
}

export async function listPairReports(): Promise<PairReport[]> {
  const response = await request('/api/pair/reports')
  const body = await asJson<{ items: PairReport[] }>(response)
  return body.items
}

export async function recomputePairSide(itemId: number, side: 'left' | 'right'): Promise<{ ok: boolean; message: string }> {
  const response = await request(`/api/pair/items/${itemId}/recompute`, {
    method: 'POST',
    body: JSON.stringify({ side }),
  })
  return asJson(response)
}

/**
 * 模拟模型服务送达对照回执。
 * 422 表示回执已登记但被业务拒绝（迟到 / 正文不符），错误对象带可读原因，调用方可继续展示。
 */
export async function deliverPairReceipt(
  callId: number,
  payload: {
    purpose?: string
    predicted_category: string
    confidence: number
    evidence?: string
    case_body: string
  },
): Promise<{ ok: boolean; message: string; entry?: PairReceipt }> {
  const response = await request(`/api/pair/calls/${callId}/receipts`, {
    method: 'POST',
    body: JSON.stringify({ purpose: '对照', ...payload }),
  })
  if (response.ok) return response.json()
  if (response.status === 422) {
    const body = await response.json()
    return { ok: false, message: body.detail?.reject_reason ?? body.detail?.message ?? '回执被拒绝' }
  }
  return asJson(response)
}

/** 同案常规预测回执：永远不进入对照，后端会以 422 拒绝并留痕。 */
export async function deliverRoutineReceipt(
  itemId: number,
  payload: { side: 'left' | 'right'; predicted_category: string; confidence: number },
): Promise<{ ok: boolean; message: string }> {
  const response = await request(`/api/pair/items/${itemId}/routine-receipts`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
  if (response.status === 422) {
    const body = await response.json()
    return { ok: false, message: body.detail?.reject_reason ?? '常规预测不能计入对照' }
  }
  return asJson(response)
}
