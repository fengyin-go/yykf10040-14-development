/** 检查批次派单专用接口封装：批次派发/重送、逐条流转、摘牌闸门。 */
import { request } from './client'

export type GateItem = {
  hazard_code: string
  hazard_desc: string
  location: string
  box: string
  tag_group: string
  order_id: number | null
  order_no: string
  team: string
  designated_team: string
  status: string
  review_result: string
  reviewer: string
  reviewed_at: string | null
  passed_at: string | null
  accepted_at: string | null
  completed_at: string | null
  settled_at: string | null
  accepted: boolean
  passed: boolean
  reassignments: Record<string, unknown>[]
  flow: Record<string, unknown>[]
}

export type TagGate = {
  tag_group: string
  box: string
  protected_object: string
  round_ref: string
  items: GateItem[]
  total: number
  passed_count: number
  all_passed: boolean
  can_release_tag: boolean
  releasable_codes: string[]
  blockers: string[]
  settlement: Record<string, { order_no: string; team: string; status: string; can_settle: boolean; settled: boolean }>
  out_of_scope_records: { report_no: string; item: string; result: string; date: string; note: string }[]
  rule: string
}

export type BatchResultItem = {
  hazard_code: string
  outcome: 'issued' | 'reissued' | 'kept' | 'conflict'
  ok: boolean
  order_id?: number
  order_no?: string
  team?: string
  status?: string
  message: string
}

export type BatchRow = Record<string, any>

export type BatchView = {
  batch: BatchRow
  items: GateItem[]
  gate: TagGate
  safety_sync: SafetySync | null
}

export type SafetySync = {
  synced_at: string
  来源批次: string
  逐项结论: {
    隐患编号: string
    整改单编号: string
    责任班组: string
    当前状态: string
    复核结论: string
    复核人: string
    复核通过时间: string | null
    可结清: boolean
  }[]
  挂牌组: string
  保护对象: string
  可摘牌范围: string[]
  可恢复用电: boolean
  阻塞原因: string[]
}

export type RoundView = {
  safety: Record<string, any>
  round_ref: string
  hazards: { hazard: Record<string, any>; order: Partial<GateItem> }[]
  gate: TagGate
  synced: SafetySync | null
}

export type DispatchResponse<T = Record<string, any>> = {
  ok: boolean
  message: string
  batch_no?: string
  resubmitted?: boolean
  results?: BatchResultItem[]
  view?: BatchView
  gate?: TagGate
  order?: Record<string, any>
  tag?: Record<string, any>
  permit?: Record<string, string>
  request?: Record<string, any>
  [key: string]: any
}

async function send<T>(path: string, body?: unknown, method = 'POST'): Promise<T> {
  const response = await request(path, {
    method,
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  let payload: any = null
  try {
    payload = await response.json()
  } catch {
    throw new Error(`接口返回 ${response.status}，数据未更新`)
  }
  if (!response.ok && payload?.ok !== false) {
    throw new Error(payload?.detail ?? `接口返回 ${response.status}`)
  }
  return payload as T
}

export function fetchRounds(): Promise<{ ok: boolean; rounds: RoundView[] }> {
  return send('/api/dispatch/rounds', undefined, 'GET')
}

export function fetchBatches(): Promise<{ ok: boolean; items: BatchView[]; total: number }> {
  return send('/api/dispatch/batches', undefined, 'GET')
}

export function fetchBatch(batchNo: string): Promise<DispatchResponse & BatchView> {
  return send(`/api/dispatch/batches/${encodeURIComponent(batchNo)}`, undefined, 'GET')
}

export type BatchDispatchPayload = {
  batch_no?: string
  safety_ref?: string
  hazard_codes: string[]
  dispatcher?: string
  due_date?: string
  remark?: string
  at?: string
}

export function dispatchBatch(payload: BatchDispatchPayload): Promise<DispatchResponse> {
  return send('/api/dispatch/batches', payload)
}

export function resubmitBatch(batchNo: string, payload?: Partial<BatchDispatchPayload>): Promise<DispatchResponse> {
  return send(`/api/dispatch/batches/${encodeURIComponent(batchNo)}/resubmit`, payload ?? {})
}

export function orderAction(
  orderId: number,
  action: 'accept' | 'complete' | 'review' | 'settle' | 'reassign',
  body: Record<string, unknown> = {},
): Promise<DispatchResponse> {
  return send(`/api/dispatch/orders/${orderId}/${action}`, body)
}

export function tagRequest(batchNo: string, body: Record<string, unknown> = {}): Promise<DispatchResponse> {
  return send(`/api/dispatch/batches/${encodeURIComponent(batchNo)}/tag-request`, body)
}

export function tagRelease(batchNo: string, body: Record<string, unknown> = {}): Promise<DispatchResponse> {
  return send(`/api/dispatch/batches/${encodeURIComponent(batchNo)}/tag-release`, body)
}
