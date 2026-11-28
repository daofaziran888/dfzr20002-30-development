"""现场签收领域服务。

业务规则（全部集中在本模块，路由层不做判断）：
1. 验收清单只能逐条线上签收，不提供批量签收；现场签收清单支持 CSV 导入/导出。
2. 用展位验收项 + 消防/配电巡检凭据形成逐项签收回执，交场确认据此核销。
3. 回传只能核销这份清单所列的展位和点位，范围外一律拒绝。
4. 同一次现场签收重传只有一个回执编号；材料编号在文件首次接收时生成且重传不变。
5. 交场核销必须关联当时的消防或供电（配电）凭据，并要求整份回传就绪。
6. 交场同时凭消防结果办理一次独立的通道交接，通道交接不依赖整份回传完成。
7. 回传处理进行中补报的新隐患会把对应签收行打回待复验，补验通过前配电不能进交场。
"""
from __future__ import annotations

import copy
import csv
import io
import time
from typing import Any

from app.store import store

CREDENTIAL_TYPES = ("消防", "配电")
SIGNOFF_STATUS_ORDER = ["草稿", "已接收", "处理中", "已回传"]
ITEM_STATUS_ORDER = ["待签收", "处理中", "已签收", "待复验"]
IMPORT_COLUMNS = ["展位编号", "点位", "验收项", "凭据类型"]


# ---------- 编号生成 ----------

def _max_suffix(rows: list[dict[str, Any]], field: str, prefix: str) -> int:
    biggest = 0
    for row in rows:
        value = str(row.get(field, ""))
        if value.startswith(prefix):
            try:
                biggest = max(biggest, int(value[len(prefix):]))
            except ValueError:
                continue
    return biggest


def _next_receipt_no() -> str:
    seq = _max_suffix(store.rows("site_signoff"), "回执编号", "REC-") + 1
    return f"REC-{seq:04d}"


def _next_material_no() -> str:
    seq = _max_suffix(store.rows("site_signoff"), "材料编号", "MAT-SITE-") + 1
    return f"MAT-SITE-{seq:04d}"


def _next_acceptance_no() -> str:
    seq = _max_suffix(store.rows("site_signoff"), "接收号", "RCV-") + 1
    date_compact = time.strftime("%Y%m%d")
    return f"RCV-{date_compact}-{seq:03d}"


def _next_batch_no() -> str:
    seq = _max_suffix(store.rows("site_signoff"), "签收批次", "SIGN-BATCH-") + 1
    return f"SIGN-BATCH-{seq:04d}"


def _next_item_reg_no() -> str:
    seq = _max_suffix(store.rows("site_signoff_item"), "登记编号", "SITI-") + 1
    return f"SITI-{seq:04d}"


def _next_safety_reg_no() -> str:
    seq = _max_suffix(store.rows("safety"), "登记编号", "SAFE-") + 1
    return f"SAFE-{seq:04d}"


def _next_pass_no() -> str:
    seq = len(store.rows("channel_handover")) + 1
    return f"PASS-{seq:04d}"


# ---------- 查询辅助 ----------

def find_header_by_receipt(acceptance_no: str) -> dict[str, Any] | None:
    for header in store.rows("site_signoff"):
        if str(header.get("接收号", "")) == acceptance_no:
            return header
    return None


def items_of(header_id: int) -> list[dict[str, Any]]:
    return [row for row in store.rows("site_signoff_item") if int(row.get("签收单id", 0)) == header_id]


def find_safety_credential(point: str, credential_type: str) -> dict[str, Any] | None:
    """按点位 + 凭据类型定位巡检凭据；点位缺失时回退到展位级检查点位。"""
    for row in store.rows("safety"):
        if str(row.get("点位", "")) == point and str(row.get("凭据类型", "")) == credential_type:
            return row
    for row in store.rows("safety"):
        if str(row.get("检查点位", "")) == point and str(row.get("凭据类型", "")) == credential_type:
            return row
    return None


def _credential_snapshot(credential: dict[str, Any]) -> dict[str, Any]:
    return {
        "凭据id": credential.get("id"),
        "登记编号": credential.get("登记编号", ""),
        "凭据类型": credential.get("凭据类型", ""),
        "检查点位": credential.get("检查点位", ""),
        "点位": credential.get("点位", ""),
        "隐患等级": credential.get("隐患等级", ""),
        "整改措施": credential.get("整改措施", ""),
        "复查日期": credential.get("复查日期", ""),
        "状态": credential.get("status", ""),
    }


def _booth_items(header: dict[str, Any], booth_no: str) -> list[dict[str, Any]]:
    header_id = int(header.get("id", 0))
    return [item for item in items_of(header_id) if str(item.get("展位编号", "")) == booth_no]


# ---------- 清单导入 / 导出 ----------

def import_checklist(csv_text: str) -> dict[str, Any]:
    """导入现场签收清单（CSV），生成签收单头和逐项行；导入时不产生任何回执。"""
    reader = csv.DictReader(io.StringIO(csv_text.lstrip("﻿")))
    missing_columns = [column for column in IMPORT_COLUMNS if column not in (reader.fieldnames or [])]
    if missing_columns:
        return {"ok": False, "reason": f"缺少必填列：{'、'.join(missing_columns)}"}

    parsed: list[dict[str, str]] = []
    seen: set[tuple[str, str, str]] = set()
    for line_no, raw in enumerate(reader, start=2):
        row = {key: (value or "").strip() for key, value in raw.items()}
        if not any(row.values()):
            continue
        absent = [column for column in IMPORT_COLUMNS if not row.get(column)]
        if absent:
            return {"ok": False, "reason": f"第{line_no}行缺少字段：{'、'.join(absent)}"}
        if row["凭据类型"] not in CREDENTIAL_TYPES:
            return {"ok": False,
                    "reason": f"第{line_no}行凭据类型 {row['凭据类型']} 不支持，仅允许 消防/配电"}
        if store.find_booth(row["展位编号"]) is None:
            return {"ok": False, "reason": f"第{line_no}行展位 {row['展位编号']} 不存在"}
        booth_checklist = store.booth_checklist(row["展位编号"])
        if not any(str(item.get("验收条目", "")) == row["验收项"] for item in booth_checklist):
            return {
                "ok": False,
                "reason": (f"第{line_no}行验收项「{row['验收项']}」不在展位 {row['展位编号']} "
                           "的验收清单中，无法与巡检凭据形成签收回执"),
            }
        dedupe_key = (row["展位编号"], row["点位"], row["凭据类型"])
        if dedupe_key in seen:
            return {"ok": False, "reason": f"第{line_no}行与前文重复：{dedupe_key}"}
        seen.add(dedupe_key)
        parsed.append(row)

    if not parsed:
        return {"ok": False, "reason": "清单内容为空，无可导入的签收行"}

    booths = sorted({row["展位编号"] for row in parsed})
    header_id = store.next_id("site_signoff")
    header = {
        "id": header_id,
        "status": "草稿",
        "pending": True,
        "abnormal": False,
        "接收号": "",
        "回执编号": "",
        "材料编号": "",
        "文件指纹": "",
        "文件名": "",
        "签收批次": _next_batch_no(),
        "重传次数": 0,
        "范围": ",".join(booths),
        "登记编号": f"SITE-{header_id:04d}",
        "负责人": "现场签收岗",
        "生效版本": "v1.0",
        "备注说明": "CSV导入，待文件接收",
    }
    store.rows("site_signoff").append(header)

    imported_items: list[dict[str, Any]] = []
    for row in parsed:
        item_id = store.next_id("site_signoff_item")
        item = {
            "id": item_id,
            "签收单id": header_id,
            "status": "待签收",
            "pending": True,
            "abnormal": False,
            "接收号": "",
            "回执编号": "",
            "展位编号": row["展位编号"],
            "点位": row["点位"],
            "验收项": row["验收项"],
            "凭据类型": row["凭据类型"],
            "凭据编号": "",
            "材料编号": "",
            "待复验": False,
            "复验前状态": "",
            "已核销": False,
            "采纳快照": None,
            "登记编号": _next_item_reg_no(),
            "负责人": "现场签收岗",
            "生效版本": "v1.0",
            "备注说明": "导入待签收",
        }
        store.rows("site_signoff_item").append(item)
        imported_items.append(item)

    store.event_log.record(
        module="site_signoff", entry_id=header_id, action="导入清单",
        after=copy.deepcopy(header),
        extra={"booths": booths, "item_count": len(imported_items)},
    )
    store.rebuild_indices()
    return {
        "ok": True,
        "reason": f"已导入 {len(imported_items)} 条签收行，覆盖展位 {'、'.join(booths)}",
        "header": header,
        "items": imported_items,
    }


def export_checklist(header_id: int) -> dict[str, Any]:
    """导出指定签收单的逐项回执 CSV（含采纳凭据编号与材料编号）。"""
    header = store.find("site_signoff", header_id)
    if header is None:
        return {"ok": False, "reason": f"签收单 {header_id} 不存在"}
    output = io.StringIO()
    output.write("﻿")
    columns = ["登记编号", "展位编号", "点位", "验收项", "凭据类型", "凭据编号",
               "材料编号", "回执编号", "待复验", "已核销"]
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow([*columns, "状态"])
    for item in items_of(header_id):
        writer.writerow([item.get(column, "") for column in columns] + [item.get("status", "")])
    return {
        "ok": True,
        "filename": f"site_signoff_{header_id}.csv",
        "csv": output.getvalue(),
        "header": header,
    }


# ---------- 文件接收与重传 ----------

def receive_file(header_id: int, fingerprint: str, filename: str) -> dict[str, Any]:
    """文件接收：首次接收生成稳定的接收号、回执编号、材料编号。"""
    header = store.find("site_signoff", header_id)
    if header is None:
        return {"ok": False, "reason": f"签收单 {header_id} 不存在"}
    if not fingerprint:
        return {"ok": False, "reason": "文件指纹不能为空"}

    before = copy.deepcopy(header)
    if header.get("接收号"):
        # 已接收过：同指纹按幂等处理，不新发编号
        if header.get("文件指纹") != fingerprint:
            return {"ok": False, "reason": "文件指纹与已接收文件不一致，不能覆盖接收"}
        store.event_log.record(
            module="site_signoff", entry_id=header_id, action="重复接收(幂等)",
            before=before, after=copy.deepcopy(header),
            extra={"fingerprint": fingerprint},
        )
        return {"ok": True, "reason": "文件已接收，沿用原接收号/回执编号/材料编号",
                "header": header, "idempotent": True}

    header["接收号"] = _next_acceptance_no()
    header["回执编号"] = _next_receipt_no()
    header["材料编号"] = _next_material_no()
    header["文件指纹"] = fingerprint
    header["文件名"] = filename
    header["status"] = "已接收"
    for item in items_of(header_id):
        item["接收号"] = header["接收号"]
    store.event_log.record(
        module="site_signoff", entry_id=header_id, action="接收文件",
        before=before, after=copy.deepcopy(header),
        extra={"fingerprint": fingerprint, "receipt_no": header["回执编号"],
               "material_no": header["材料编号"]},
    )
    store.rebuild_indices()
    return {"ok": True, "reason": "文件已接收，回执编号与材料编号已生成",
            "header": header, "idempotent": False}


def retransmit_file(header_id: int, fingerprint: str, filename: str) -> dict[str, Any]:
    """上传响应中断后重传原文件：回执编号、材料编号保持不变，仅累加重传次数。"""
    header = store.find("site_signoff", header_id)
    if header is None:
        return {"ok": False, "reason": f"签收单 {header_id} 不存在"}
    if not header.get("接收号"):
        return {"ok": False, "reason": "文件尚未首次接收，不能走重传，请先接收文件"}
    if header.get("文件指纹") != fingerprint:
        return {"ok": False, "reason": "重传文件指纹与原文件不一致，必须重传原文件"}
    if header.get("status") == "已回传":
        return {"ok": False, "reason": "整份回传已完成，无需重传"}

    before = copy.deepcopy(header)
    original_receipt = header["回执编号"]
    original_material = header["材料编号"]
    header["重传次数"] = int(header.get("重传次数", 0)) + 1
    if filename:
        header["文件名"] = filename
    store.event_log.record(
        module="site_signoff", entry_id=header_id, action="重传原文件",
        before=before, after=copy.deepcopy(header),
        extra={"fingerprint": fingerprint, "receipt_no": original_receipt,
               "material_no": original_material, "retry": header["重传次数"]},
    )
    return {
        "ok": True,
        "reason": "原文件重传已受理，回执编号与材料编号保持不变",
        "header": header,
        "回执编号": original_receipt,
        "材料编号": original_material,
        "重传次数": header["重传次数"],
    }


# ---------- 逐项签收（只允许逐条） ----------

def signoff_item_line(item_id: int) -> dict[str, Any]:
    """逐条线上签收：采纳当时已确认的消防/配电凭据，写入逐项回执。"""
    item = store.find("site_signoff_item", item_id)
    if item is None:
        return {"ok": False, "reason": f"签收行 {item_id} 不存在"}
    header = store.find("site_signoff", int(item.get("签收单id", 0)))
    if header is None:
        return {"ok": False, "reason": "签收行所属签收单不存在"}
    if header.get("status") == "已回传":
        return {"ok": False, "reason": "整份回传已完成，签收行不可再变更"}
    if item.get("待复验"):
        return {"ok": False,
                "reason": f"点位 {item.get('点位', '')} 存在待复验隐患，补验通过前不能签收"}
    if item.get("status") == "已签收":
        return {"ok": True, "reason": "该签收行已签收，沿用原回执", "item": item,
                "idempotent": True}
    if item.get("status") not in ("待签收", "处理中"):
        return {"ok": False, "reason": f"签收行状态 {item.get('status')} 不允许签收"}

    credential = find_safety_credential(str(item.get("点位", "")), str(item.get("凭据类型", "")))
    if credential is None:
        return {"ok": False,
                "reason": f"缺少 {item.get('凭据类型', '')} 巡检凭据，不能形成签收回执"}
    if credential.get("status") != "已确认":
        return {
            "ok": False,
            "reason": (f"{item.get('凭据类型', '')}巡检凭据 {credential.get('登记编号', '')} "
                       f"尚未确认（状态：{credential.get('status', '')}），不能签收"),
            "credential": credential,
        }

    before = copy.deepcopy(item)
    item["status"] = "已签收"
    item["pending"] = False
    item["abnormal"] = False
    item["回执编号"] = header["回执编号"]
    item["接收号"] = header["接收号"]
    item["凭据编号"] = credential.get("登记编号", "")
    item["材料编号"] = header["材料编号"]
    item["采纳快照"] = _credential_snapshot(credential)

    if header.get("status") == "已接收":
        header["status"] = "处理中"
    store.event_log.record(
        module="site_signoff_item", entry_id=item_id, action="逐项签收",
        before=before, after=copy.deepcopy(item),
        extra={"booth_no": item.get("展位编号", ""), "receipt_no": header["回执编号"],
               "credential_no": item["凭据编号"], "credential_type": item.get("凭据类型", "")},
    )
    store.rebuild_indices()
    return {"ok": True, "reason": "逐项签收回执已写入", "item": item,
            "header": header, "adopted_credential": item["采纳快照"]}


# ---------- 整份回传 ----------

def complete_return(header_id: int) -> dict[str, Any]:
    """整份回传：所有签收行都已签收且无待复验，才能标记回传完成。"""
    header = store.find("site_signoff", header_id)
    if header is None:
        return {"ok": False, "reason": f"签收单 {header_id} 不存在"}
    if header.get("status") == "已回传":
        return {"ok": True, "reason": "整份回传已完成", "header": header, "idempotent": True}

    pending_items = [
        {"id": item.get("id"), "点位": item.get("点位", ""), "状态": item.get("status", ""),
         "待复验": item.get("待复验", False)}
        for item in items_of(header_id)
        if item.get("status") != "已签收" or item.get("待复验")
    ]
    if pending_items:
        return {"ok": False, "reason": f"还有 {len(pending_items)} 条签收行未完成，整份回传未就绪",
                "pending_items": pending_items}

    before = copy.deepcopy(header)
    header["status"] = "已回传"
    header["pending"] = False
    store.event_log.record(
        module="site_signoff", entry_id=header_id, action="完成回传",
        before=before, after=copy.deepcopy(header),
        extra={"receipt_no": header["回执编号"], "material_no": header["材料编号"]},
    )
    store.rebuild_indices()
    return {"ok": True, "reason": "整份回传完成", "header": header}


# ---------- 新隐患补报与复验 ----------

def report_new_hazard(booth_no: str, point: str, credential_type: str,
                      level: str, measure: str) -> dict[str, Any]:
    """巡检补报新隐患：写入待确认凭据，并把对应签收行打回待复验。"""
    if credential_type not in CREDENTIAL_TYPES:
        return {"ok": False, "reason": "凭据类型仅允许 消防/配电"}
    if level not in ("轻微", "一般", "严重", "重大"):
        return {"ok": False, "reason": "隐患等级仅允许 轻微/一般/严重/重大"}
    if store.find_booth(booth_no) is None:
        return {"ok": False, "reason": f"展位 {booth_no} 不存在"}

    safety_id = store.next_id("safety")
    credential = {
        "id": safety_id,
        "status": "待确认",
        "pending": True,
        "abnormal": True,
        "检查点位": booth_no,
        "点位": point,
        "凭据类型": credential_type,
        "隐患等级": level,
        "整改措施": measure,
        "复查日期": time.strftime("%Y-%m-%d"),
        "登记编号": _next_safety_reg_no(),
        "负责人": "现场巡检岗",
        "生效版本": "v1.0",
        "备注说明": "现场签收期间补报隐患",
    }
    store.rows("safety").append(credential)

    affected: list[dict[str, Any]] = []
    for item in store.rows("site_signoff_item"):
        if (str(item.get("展位编号", "")) == booth_no
                and str(item.get("点位", "")) == point
                and str(item.get("凭据类型", "")) == credential_type):
            before = copy.deepcopy(item)
            item["待复验"] = True
            item["复验前状态"] = str(item.get("status", ""))
            item["status"] = "待复验"
            item["pending"] = True
            item["abnormal"] = True
            affected.append(item)
            store.event_log.record(
                module="site_signoff_item", entry_id=int(item["id"]), action="补报隐患打回",
                before=before, after=copy.deepcopy(item),
                extra={"booth_no": booth_no, "safety_no": credential["登记编号"]},
            )

    store.event_log.record(
        module="safety", entry_id=safety_id, action="补报新隐患",
        after=copy.deepcopy(credential),
        extra={"booth_no": booth_no, "point": point, "affected_items": len(affected)},
    )
    store.rebuild_indices()
    if not affected:
        return {"ok": False,
                "reason": "隐患已登记，但现场签收清单不含该展位/点位，不能据此打回签收行",
                "credential": credential}
    return {"ok": True,
            "reason": f"新隐患 {credential['登记编号']} 已登记，{len(affected)} 条签收行待复验",
            "credential": credential, "affected_items": affected}


def reinspect_item(item_id: int) -> dict[str, Any]:
    """补验：对应凭据全部确认后解除待复验，并刷新实际采纳凭据快照。"""
    item = store.find("site_signoff_item", item_id)
    if item is None:
        return {"ok": False, "reason": f"签收行 {item_id} 不存在"}
    if not item.get("待复验"):
        return {"ok": False, "reason": "该签收行不在待复验状态"}

    point = str(item.get("点位", ""))
    credential_type = str(item.get("凭据类型", ""))
    open_credentials = [
        row for row in store.rows("safety")
        if str(row.get("点位", "")) == point
        and str(row.get("凭据类型", "")) == credential_type
        and row.get("status") != "已确认"
    ]
    if open_credentials:
        return {"ok": False,
                "reason": f"仍有 {len(open_credentials)} 条凭据未确认，补验未通过",
                "open_credentials": open_credentials}

    latest = find_safety_credential(point, credential_type)
    before = copy.deepcopy(item)
    previous_status = item.get("复验前状态") or "处理中"
    item["待复验"] = False
    item["复验前状态"] = ""
    item["abnormal"] = False
    item["status"] = previous_status if previous_status in ITEM_STATUS_ORDER else "处理中"
    item["pending"] = item["status"] != "已签收"
    if latest is not None and item["status"] == "已签收":
        item["凭据编号"] = latest.get("登记编号", "")
        item["采纳快照"] = _credential_snapshot(latest)
    store.event_log.record(
        module="site_signoff_item", entry_id=item_id, action="补验通过",
        before=before, after=copy.deepcopy(item),
        extra={"booth_no": item.get("展位编号", ""),
               "credential_no": latest.get("登记编号", "") if latest else ""},
    )
    store.rebuild_indices()
    return {"ok": True, "reason": "补验通过，签收行已恢复", "item": item}


# ---------- 通道交接（凭消防结果独立办理） ----------

def channel_handover(header_id: int) -> dict[str, Any]:
    """凭消防签收结果办理一次独立的通道交接，不要求整份回传就绪。"""
    header = store.find("site_signoff", header_id)
    if header is None:
        return {"ok": False, "reason": f"签收单 {header_id} 不存在"}

    fire_items = [item for item in items_of(header_id)
                  if str(item.get("凭据类型", "")) == "消防"]
    if not fire_items:
        return {"ok": False, "reason": "本签收清单不含消防签收行，不能办理通道交接"}
    fire_item = next((item for item in fire_items if item.get("status") == "已签收"), None)
    if fire_item is None:
        return {"ok": False, "reason": "消防签收回执尚未写入，通道交接不能办理"}

    for existing in store.rows("channel_handover"):
        if (str(existing.get("接收号", "")) == header.get("接收号", "")
                and str(existing.get("点位", "")) == fire_item.get("点位", "")):
            return {"ok": True, "reason": "通道交接已办理，沿用原交接记录",
                    "channel_handover": existing, "idempotent": True}

    pass_id = store.next_id("channel_handover")
    record = {
        "id": pass_id,
        "status": "已确认",
        "pending": False,
        "abnormal": False,
        "通道交接编号": _next_pass_no(),
        "接收号": header.get("接收号", ""),
        "回执编号": header.get("回执编号", ""),
        "展位编号": fire_item.get("展位编号", ""),
        "点位": fire_item.get("点位", ""),
        "消防凭据编号": fire_item.get("凭据编号", ""),
        "消防回执编号": fire_item.get("回执编号", ""),
        "材料编号": header.get("材料编号", ""),
        "登记编号": f"CHAN-{pass_id:04d}",
        "负责人": "现场签收岗",
        "生效版本": "v1.0",
        "备注说明": "凭消防结果独立办理，不依赖整份回传",
    }
    store.rows("channel_handover").append(record)
    store.event_log.record(
        module="channel_handover", entry_id=pass_id, action="通道交接",
        after=copy.deepcopy(record),
        extra={"booth_no": record["展位编号"], "receipt_no": record["回执编号"],
               "fire_credential": record["消防凭据编号"]},
    )
    store.rebuild_indices()
    return {"ok": True, "reason": "通道交接已凭消防结果独立办理",
            "channel_handover": record}


# ---------- 交场核销门禁 ----------

def handover_writeoff_precheck(handover_id: int, acceptance_no: str) -> dict[str, Any]:
    """交场核销前置校验（只读，不落任何状态）。"""
    handover = store.find("handover", handover_id)
    if handover is None:
        return {"ok": False, "reason": f"交场单 {handover_id} 不存在"}
    header = find_header_by_receipt(acceptance_no)
    if header is None:
        return {"ok": False, "reason": f"接收号 {acceptance_no} 无对应现场签收清单"}

    booth_no = str(handover.get("遗留事项", ""))
    scoped_booths = [part.strip() for part in str(header.get("范围", "")).split(",") if part.strip()]
    if booth_no not in scoped_booths:
        return {"ok": False,
                "reason": f"展位 {booth_no} 不在接收号 {acceptance_no} 清单范围内，回传不能核销"}

    booth_items = _booth_items(header, booth_no)
    if not booth_items:
        return {"ok": False, "reason": f"清单中没有展位 {booth_no} 的签收行，不能核销"}

    out_of_scope_points = [item.get("点位", "") for item in booth_items
                           if str(item.get("展位编号", "")) != booth_no]
    if out_of_scope_points:
        return {"ok": False, "reason": f"存在非本展位点位，拒绝核销：{out_of_scope_points}"}

    if header.get("status") != "已回传":
        return {
            "ok": False,
            "reason": f"整份回传尚未就绪（当前状态：{header.get('status', '')}），交场核销待整份回传就绪",
            "waiting_return": True,
            "header": header,
        }

    unfinished = [
        {"id": item.get("id"), "点位": item.get("点位", ""), "状态": item.get("status", "")}
        for item in booth_items
        if item.get("status") != "已签收" or item.get("待复验")
    ]
    if unfinished:
        return {"ok": False, "reason": "存在未签收或待复验的签收行，交场核销被拒绝",
                "unfinished": unfinished}

    missing_credentials = [item.get("点位", "") for item in booth_items
                           if not item.get("凭据编号") or not item.get("采纳快照")]
    if missing_credentials:
        return {"ok": False,
                "reason": f"以下签收行未关联当时的消防/供电凭据：{missing_credentials}"}

    adopted_types = sorted({str(item.get("凭据类型", "")) for item in booth_items})
    if not adopted_types or any(kind not in CREDENTIAL_TYPES for kind in adopted_types):
        return {"ok": False, "reason": "交场核销必须关联当时的消防或供电凭据"}

    return {
        "ok": True,
        "reason": "核销前置条件全部满足",
        "header": header,
        "booth_no": booth_no,
        "items": booth_items,
        "credential_nos": [item.get("凭据编号", "") for item in booth_items],
        "adopted_types": adopted_types,
    }


def write_off_handover(handover_id: int, acceptance_no: str) -> dict[str, Any]:
    """交场核销：只核销清单所列展位/点位，并关联当时采纳的消防或供电凭据。"""
    handover = store.find("handover", handover_id)
    if handover is None:
        return {"ok": False, "reason": f"交场单 {handover_id} 不存在"}
    if handover.get("已核销"):
        return {"ok": True, "reason": "交场单已核销，沿用原核销结论",
                "handover": handover, "idempotent": True}

    precheck = handover_writeoff_precheck(handover_id, acceptance_no)
    if not precheck["ok"]:
        return precheck

    header = precheck["header"]
    booth_no = precheck["booth_no"]
    booth_items = precheck["items"]
    credential_nos = precheck["credential_nos"]

    before = copy.deepcopy(handover)
    handover["status"] = "已确认"
    handover["pending"] = False
    handover["已核销"] = True
    handover["核销接收号"] = header["接收号"]
    handover["核销回执编号"] = header["回执编号"]
    handover["核销材料编号"] = header["材料编号"]
    handover["核销凭据"] = ",".join(credential_nos)
    for item in booth_items:
        item["已核销"] = True

    store.event_log.record(
        module="handover", entry_id=handover_id, action="现场签收核销",
        before=before, after=copy.deepcopy(handover),
        extra={"booth_no": booth_no, "acceptance_no": header["接收号"],
               "receipt_no": header["回执编号"], "material_no": header["材料编号"],
               "credential_nos": credential_nos},
    )
    store.rebuild_indices()
    return {"ok": True, "reason": f"展位 {booth_no} 已按接收号 {acceptance_no} 核销交场",
            "handover": handover, "credential_nos": credential_nos}


# ---------- 汇总视图 ----------

def signoff_detail(header_id: int) -> dict[str, Any]:
    """签收单全景：头信息、逐项回执、通道交接与关联凭据。"""
    header = store.find("site_signoff", header_id)
    if header is None:
        return {"ok": False, "reason": f"签收单 {header_id} 不存在"}
    items = items_of(header_id)
    channels = [row for row in store.rows("channel_handover")
                if str(row.get("接收号", "")) == header.get("接收号", "")]
    return {
        "ok": True,
        "header": header,
        "items": items,
        "channel_handovers": channels,
        "signed_count": sum(1 for item in items if item.get("status") == "已签收"),
        "pending_reinspect": [item for item in items if item.get("待复验")],
        "return_ready": header.get("status") == "已回传",
    }


def list_signoffs() -> list[dict[str, Any]]:
    return list(store.rows("site_signoff"))
