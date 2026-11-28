/** 现场签收 API：导入导出、文件接收/重传、逐项签收、回传、通道交接、交场核销。 */
import { request } from './client'

const BASE = '/api/site-signoff'

export type SignoffHeader = {
  id: number
  status: string
  pending: boolean
  接收号: string
  回执编号: string
  材料编号: string
  文件指纹: string
  文件名: string
  签收批次: string
  重传次数: number
  范围: string
  备注说明: string
  [field: string]: string | number | boolean
}

export type SignoffItem = {
  id: number
  status: string
  签收单id: number
  接收号: string
  回执编号: string
  展位编号: string
  点位: string
  验收项: string
  凭据类型: string
  凭据编号: string
  材料编号: string
  待复验: boolean
  已核销: boolean
  采纳快照: Record<string, string> | null
  备注说明: string
  [field: string]: string | number | boolean | Record<string, string> | null
}

export type ChannelHandover = {
  id: number
  通道交接编号: string
  接收号: string
  回执编号: string
  展位编号: string
  点位: string
  消防凭据编号: string
  消防回执编号: string
  材料编号: string
  [field: string]: string | number | boolean
}

export type SignoffDetail = {
  ok: boolean
  reason?: string
  header: SignoffHeader
  items: SignoffItem[]
  channel_handovers: ChannelHandover[]
  signed_count: number
  pending_reinspect: SignoffItem[]
  return_ready: boolean
}

type ApiResult = { ok: boolean; reason?: string; detail?: string; [key: string]: unknown }

async function call<T = ApiResult>(method: string, path: string, body?: unknown): Promise<T> {
  const response = await request(BASE + path, {
    method,
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  const payload = (await response.json()) as T
  if (!response.ok) {
    const detail = (payload as ApiResult).detail ?? (payload as ApiResult).reason ?? '操作失败'
    throw new Error(detail)
  }
  return payload
}

export async function listSignoffs(): Promise<{ items: SignoffHeader[]; total: number }> {
  return call('GET', '')
}

export async function fetchSignoffDetail(headerId: number): Promise<SignoffDetail> {
  return call('GET', `/${headerId}`)
}

export async function importChecklist(csvText: string): Promise<ApiResult> {
  return call('POST', '/import', { csv_text: csvText })
}

export async function receiveFile(headerId: number, fingerprint: string, filename: string): Promise<ApiResult> {
  return call('POST', `/${headerId}/receive`, { fingerprint, filename })
}

export async function retransmitFile(headerId: number, fingerprint: string, filename: string): Promise<ApiResult> {
  return call('POST', `/${headerId}/retransmit`, { fingerprint, filename })
}

export async function signoffItemLine(itemId: number): Promise<ApiResult> {
  return call('POST', `/items/${itemId}/sign`)
}

export async function reinspectItem(itemId: number): Promise<ApiResult> {
  return call('POST', `/items/${itemId}/reinspect`)
}

export async function completeReturn(headerId: number): Promise<ApiResult> {
  return call('POST', `/${headerId}/return-complete`)
}

export async function channelHandover(headerId: number): Promise<ApiResult> {
  return call('POST', `/${headerId}/channel-handover`)
}

export async function writeoffPrecheck(handoverId: number, acceptanceNo: string): Promise<ApiResult> {
  return call('GET', `/handover/${handoverId}/precheck?acceptance_no=${encodeURIComponent(acceptanceNo)}`)
}

export async function writeoffHandover(handoverId: number, acceptanceNo: string): Promise<ApiResult> {
  return call('POST', `/handover/${handoverId}/writeoff`, { acceptance_no: acceptanceNo })
}

export function exportUrl(headerId: number): string {
  return `${BASE}/${headerId}/export`
}
