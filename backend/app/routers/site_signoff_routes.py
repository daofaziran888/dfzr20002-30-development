"""现场签收路由：导入导出、文件接收/重传、逐项签收、回传、通道交接与交场核销。

规则全部落在 services/site_signoff.py，路由层只做参数解析和 HTTP 状态映射。
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.services import site_signoff as signoff_service

router = APIRouter(prefix="/api/site-signoff", tags=["现场签收"])


class ImportPayload(BaseModel):
    csv_text: str = Field(..., description="现场签收清单 CSV 原文")


class FilePayload(BaseModel):
    fingerprint: str
    filename: str = ""


class HazardPayload(BaseModel):
    booth_no: str
    point: str
    credential_type: str
    level: str
    measure: str


class WriteoffPayload(BaseModel):
    acceptance_no: str


def _require_ok(result: dict) -> dict:
    if not result.get("ok"):
        raise HTTPException(status_code=400, detail=result.get("reason", "业务校验未通过"))
    return result


@router.get("")
def list_signoffs() -> dict:
    """现场签收清单列表。"""
    items = signoff_service.list_signoffs()
    return {"items": items, "total": len(items)}


@router.get("/channels")
def list_channel_handovers() -> dict:
    """通道交接记录列表。"""
    rows = signoff_service.store.rows("channel_handover")
    return {"items": rows, "total": len(rows)}


@router.post("/import")
def import_checklist(payload: ImportPayload) -> dict:
    """导入现场签收清单 CSV，生成签收单与逐项行（尚无回执）。"""
    return _require_ok(signoff_service.import_checklist(payload.csv_text))


@router.get("/{header_id}")
def signoff_detail(header_id: int) -> dict:
    """签收单全景：逐项回执、通道交接、回传就绪状态。"""
    result = signoff_service.signoff_detail(header_id)
    if not result.get("ok"):
        raise HTTPException(status_code=404, detail=result.get("reason"))
    return result


@router.get("/{header_id}/export")
def export_checklist(header_id: int) -> StreamingResponse:
    """导出指定签收单的逐项回执 CSV。"""
    result = signoff_service.export_checklist(header_id)
    if not result.get("ok"):
        raise HTTPException(status_code=404, detail=result.get("reason"))
    return StreamingResponse(
        iter([result["csv"]]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{result["filename"]}"'},
    )


@router.post("/{header_id}/receive")
def receive_file(header_id: int, payload: FilePayload) -> dict:
    """文件接收：首次接收生成接收号、回执编号、材料编号。"""
    return _require_ok(
        signoff_service.receive_file(header_id, payload.fingerprint, payload.filename))


@router.post("/{header_id}/retransmit")
def retransmit_file(header_id: int, payload: FilePayload) -> dict:
    """上传中断后重传原文件：回执编号/材料编号不变，重传次数累加。"""
    return _require_ok(
        signoff_service.retransmit_file(header_id, payload.fingerprint, payload.filename))


@router.post("/items/{item_id}/sign")
def signoff_item_line(item_id: int) -> dict:
    """逐条线上签收：采纳当时已确认的消防/配电凭据，写入回执。"""
    return _require_ok(signoff_service.signoff_item_line(item_id))


@router.post("/{header_id}/return-complete")
def complete_return(header_id: int) -> dict:
    """整份回传完成：所有签收行已签收且无待复验。"""
    return _require_ok(signoff_service.complete_return(header_id))


@router.post("/hazard")
def report_hazard(payload: HazardPayload) -> dict:
    """巡检补报新隐患，打回对应签收行待复验。"""
    return _require_ok(signoff_service.report_new_hazard(
        payload.booth_no, payload.point, payload.credential_type,
        payload.level, payload.measure))


@router.post("/items/{item_id}/reinspect")
def reinspect_item(item_id: int) -> dict:
    """补验通过后解除待复验。"""
    return _require_ok(signoff_service.reinspect_item(item_id))


@router.post("/{header_id}/channel-handover")
def channel_handover(header_id: int) -> dict:
    """凭消防结果办理一次独立的通道交接。"""
    return _require_ok(signoff_service.channel_handover(header_id))


@router.get("/handover/{handover_id}/precheck")
def writeoff_precheck(handover_id: int, acceptance_no: str) -> dict:
    """交场核销前置校验（只读）：回传未就绪时明确返回待整份回传。"""
    return signoff_service.handover_writeoff_precheck(handover_id, acceptance_no)


@router.post("/handover/{handover_id}/writeoff")
def write_off_handover(handover_id: int, payload: WriteoffPayload) -> dict:
    """交场核销：只核销清单所列展位/点位，关联当时消防/供电凭据。"""
    return _require_ok(
        signoff_service.write_off_handover(handover_id, payload.acceptance_no))
