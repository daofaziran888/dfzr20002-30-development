"""现场签收领域确定性测试。

覆盖题面规则：
1. 验收清单逐条线上签收 + 现场签收清单导入/导出
2. 展位验收项 + 消防/配电巡检凭据形成逐项签收回执，交场据此核销
3. 回传只能核销清单所列展位和点位（范围外拒绝）
4. 同一次现场签收重传只有一个回执编号；材料编号重传不变
5. 交场核销必须关联当时的消防或供电凭据，且整份回传就绪
6. 凭消防结果办理一次独立通道交接（回传未完成也可办）
7. 回传处理中补报新隐患 → 签收行打回待复验 → 未补验配电不能进交场
"""
from __future__ import annotations

import copy
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.services import site_signoff as signoff
from app.store import store

GUARDED_TABLES = ("site_signoff", "site_signoff_item", "channel_handover",
                  "safety", "handover", "checklist")

IMPORT_CSV = (
    "展位编号,点位,验收项,凭据类型\n"
    "BOOT-A01,BOOT-A01-消防通道,消防安全通道检查,消防\n"
    "BOOT-A01,BOOT-A01-配电柜,电气系统绝缘测试,配电\n"
)


class SiteSignoffTestCase(unittest.TestCase):
    def setUp(self):
        # 深拷贝相关表，保证每个用例都从同一份种子状态开始，互不污染。
        self._backup = {
            name: copy.deepcopy(store.rows(name)) for name in GUARDED_TABLES
        }

    def tearDown(self):
        for name in GUARDED_TABLES:
            table = store.rows(name)
            table.clear()
            table.extend(copy.deepcopy(self._backup[name]))
        store.rebuild_indices()

    # ---------- 辅助 ----------

    def _fresh_signoff(self, csv_text: str = IMPORT_CSV):
        result = signoff.import_checklist(csv_text)
        self.assertTrue(result["ok"], result.get("reason"))
        header_id = int(result["header"]["id"])
        receive = signoff.receive_file(header_id, "fp-fresh-001", "fresh.csv")
        self.assertTrue(receive["ok"], receive.get("reason"))
        return header_id

    def _add_safety_credential(self, point: str, credential_type: str,
                               booth_no: str = "BOOT-A01", status: str = "已确认",
                               reg_no: str | None = None, level: str = "无",
                               measure: str = "测试凭据"):
        row_id = store.next_id("safety")
        row = {
            "id": row_id, "status": status,
            "pending": status != "已确认", "abnormal": status != "已确认",
            "检查点位": booth_no, "点位": point, "凭据类型": credential_type,
            "隐患等级": level, "整改措施": measure, "复查日期": "2026-09-18",
            "登记编号": reg_no or f"SAFE-T{row_id:03d}", "负责人": "测试岗",
            "生效版本": "v1.0", "备注说明": "测试凭据",
        }
        store.rows("safety").append(row)
        store.rebuild_indices()
        return row


class TestImportExport(SiteSignoffTestCase):
    def test_import_creates_header_and_lines_without_receipt(self):
        result = signoff.import_checklist(IMPORT_CSV)
        self.assertTrue(result["ok"], result.get("reason"))
        header = result["header"]
        self.assertEqual(header["status"], "草稿")
        self.assertEqual(header["接收号"], "")
        self.assertEqual(header["回执编号"], "")
        self.assertEqual(len(result["items"]), 2)
        self.assertTrue(all(item["status"] == "待签收" for item in result["items"]))

    def test_import_rejects_unknown_booth(self):
        bad_booth = signoff.import_checklist(
            "展位编号,点位,验收项,凭据类型\nBOOT-X,p,i,消防\n")
        self.assertFalse(bad_booth["ok"])

    def test_import_rejects_missing_column_and_bad_credential_type(self):
        bad_column = signoff.import_checklist("展位编号,点位,验收项\nBOOT-A01,p,i\n")
        self.assertFalse(bad_column["ok"])
        bad_type = signoff.import_checklist(
            "展位编号,点位,验收项,凭据类型\nBOOT-A01,p,消防安全通道检查,给水\n")
        self.assertFalse(bad_type["ok"])

    def test_import_rejects_item_not_in_booth_checklist(self):
        # BOOT-A01 的验收清单里没有「虚构验收项」，导入必须拒绝。
        result = signoff.import_checklist(
            "展位编号,点位,验收项,凭据类型\nBOOT-A01,p,虚构验收项,消防\n")
        self.assertFalse(result["ok"])
        self.assertIn("验收清单", result["reason"])

    def test_import_rejects_duplicate_line(self):
        dup_csv = (
            "展位编号,点位,验收项,凭据类型\n"
            "BOOT-A01,p,消防安全通道检查,消防\n"
            "BOOT-A01,p,消防安全通道检查,消防\n"
        )
        result = signoff.import_checklist(dup_csv)
        self.assertFalse(result["ok"])
        self.assertIn("重复", result["reason"])

    def test_export_contains_receipt_and_material_no(self):
        header_id = self._fresh_signoff()
        items = signoff.items_of(header_id)
        signoff.signoff_item_line(int(items[0]["id"]))
        exported = signoff.export_checklist(header_id)
        self.assertTrue(exported["ok"])
        self.assertIn("材料编号", exported["csv"])
        self.assertIn("MAT-SITE", exported["csv"])
        self.assertIn("REC-", exported["csv"])


class TestFileReceiveAndRetransmit(SiteSignoffTestCase):
    def test_first_receive_generates_stable_numbers(self):
        result = signoff.import_checklist(IMPORT_CSV)
        header_id = int(result["header"]["id"])
        receive = signoff.receive_file(header_id, "fp-1", "a01.csv")
        self.assertTrue(receive["ok"])
        header = receive["header"]
        self.assertTrue(header["接收号"].startswith("RCV-"))
        self.assertTrue(header["回执编号"].startswith("REC-"))
        self.assertTrue(header["材料编号"].startswith("MAT-SITE-"))

    def test_retransmit_keeps_single_receipt_and_material_number(self):
        header_id = self._fresh_signoff()
        header = store.find("site_signoff", header_id)
        receipt_before = header["回执编号"]
        material_before = header["材料编号"]

        first = signoff.retransmit_file(header_id, "fp-fresh-001", "fresh.csv")
        second = signoff.retransmit_file(header_id, "fp-fresh-001", "fresh.csv")
        self.assertTrue(first["ok"] and second["ok"])
        self.assertEqual(first["回执编号"], receipt_before)
        self.assertEqual(second["回执编号"], receipt_before)
        self.assertEqual(second["材料编号"], material_before)
        self.assertEqual(header["重传次数"], 2)

    def test_retransmit_rejects_different_fingerprint(self):
        header_id = self._fresh_signoff()
        result = signoff.retransmit_file(header_id, "fp-tampered", "fresh.csv")
        self.assertFalse(result["ok"])
        self.assertIn("指纹", result["reason"])

    def test_duplicate_receive_is_idempotent(self):
        result = signoff.import_checklist(IMPORT_CSV)
        header_id = int(result["header"]["id"])
        signoff.receive_file(header_id, "fp-1", "a01.csv")
        again = signoff.receive_file(header_id, "fp-1", "a01.csv")
        self.assertTrue(again["ok"])
        self.assertTrue(again.get("idempotent"))


class TestLineByLineSignoff(SiteSignoffTestCase):
    def test_signoff_adopts_confirmed_credential_snapshot(self):
        header_id = self._fresh_signoff()
        fire_item = next(item for item in signoff.items_of(header_id)
                         if item["凭据类型"] == "消防")
        result = signoff.signoff_item_line(int(fire_item["id"]))
        self.assertTrue(result["ok"], result.get("reason"))
        self.assertEqual(result["item"]["status"], "已签收")
        self.assertEqual(result["adopted_credential"]["登记编号"], "SAFE-0004")
        self.assertEqual(result["item"]["回执编号"],
                         store.find("site_signoff", header_id)["回执编号"])

    def test_signoff_blocked_when_credential_unconfirmed(self):
        header_id = self._fresh_signoff()
        self._add_safety_credential(
            "P-待确认", "消防", status="待确认", reg_no="SAFE-TWAIT")
        result = signoff.import_checklist(
            "展位编号,点位,验收项,凭据类型\nBOOT-A01,P-待确认,消防安全通道检查,消防\n")
        self.assertTrue(result["ok"])
        new_header_id = int(result["header"]["id"])
        signoff.receive_file(new_header_id, "fp-wait", "w.csv")
        line = signoff.items_of(new_header_id)[0]
        blocked = signoff.signoff_item_line(int(line["id"]))
        self.assertFalse(blocked["ok"])
        self.assertIn("尚未确认", blocked["reason"])

    def test_signoff_without_credential_rejected(self):
        result = signoff.import_checklist(
            "展位编号,点位,验收项,凭据类型\nBOOT-A01,P-无凭据,电气系统绝缘测试,配电\n")
        self.assertTrue(result["ok"])
        header_id = int(result["header"]["id"])
        signoff.receive_file(header_id, "fp-noc", "n.csv")
        line = signoff.items_of(header_id)[0]
        blocked = signoff.signoff_item_line(int(line["id"]))
        self.assertFalse(blocked["ok"])
        self.assertIn("巡检凭据", blocked["reason"])

    def test_repeated_signoff_is_idempotent(self):
        header_id = self._fresh_signoff()
        fire_item = next(item for item in signoff.items_of(header_id)
                         if item["凭据类型"] == "消防")
        signoff.signoff_item_line(int(fire_item["id"]))
        again = signoff.signoff_item_line(int(fire_item["id"]))
        self.assertTrue(again["ok"])
        self.assertTrue(again.get("idempotent"))


class TestA01NarrativeScenario(SiteSignoffTestCase):
    """A01：消防和配电同一文件已接收；消防回执已写、配电处理中补报新隐患。"""

    def test_full_a01_flow_including_hazard_and_writeoff(self):
        # 种子签收单1：已接收，消防行已签收，配电行处理中。
        header = signoff.find_header_by_receipt("RCV-20260918-001")
        self.assertIsNotNone(header)
        header_id = int(header["id"])
        self.assertEqual(header["status"], "已接收")
        fire_item = next(item for item in signoff.items_of(header_id)
                         if item["凭据类型"] == "消防")
        power_item = next(item for item in signoff.items_of(header_id)
                          if item["凭据类型"] == "配电")
        self.assertEqual(fire_item["status"], "已签收")
        self.assertEqual(power_item["status"], "处理中")

        # 回传完成前，用接收号尝试交场核销消防：只能待整份回传就绪，
        # 且此时不应已办通道交接（通道交接是独立动作）。
        precheck = signoff.handover_writeoff_precheck(1, header["接收号"])
        self.assertFalse(precheck["ok"])
        self.assertTrue(precheck.get("waiting_return"))
        self.assertIn("整份回传", precheck["reason"])
        self.assertEqual(store.rows("channel_handover"), [])
        self.assertFalse(store.find("handover", 1).get("已核销"))

        # 消防回执已写入，可凭消防结果独立办理一次通道交接（配电仍处理中）。
        channel = signoff.channel_handover(header_id)
        self.assertTrue(channel["ok"], channel.get("reason"))
        self.assertEqual(channel["channel_handover"]["消防凭据编号"], "SAFE-0004")
        # 重复办理只返回同一记录，不产生第二张通道交接单。
        again = signoff.channel_handover(header_id)
        self.assertTrue(again.get("idempotent"))
        self.assertEqual(len(store.rows("channel_handover")), 1)

        # 消防回执写入之后，配电巡检补报新隐患。
        hazard = signoff.report_new_hazard(
            "BOOT-A01", "BOOT-A01-配电柜", "配电", "一般", "接线端子温升异常")
        self.assertTrue(hazard["ok"], hazard.get("reason"))
        self.assertEqual(hazard["credential"]["status"], "待确认")
        self.assertEqual(power_item["status"], "待复验")
        self.assertTrue(power_item["待复验"])

        # 新隐患未补验：整份回传不能完成，配电不能进交场核销。
        incomplete = signoff.complete_return(header_id)
        self.assertFalse(incomplete["ok"])
        blocked = signoff.handover_writeoff_precheck(1, header["接收号"])
        self.assertFalse(blocked["ok"])
        self.assertFalse(store.find("handover", 1).get("已核销"))
        # 待复验状态下连配电行再次签收也被拒绝。
        re_sign = signoff.signoff_item_line(int(power_item["id"]))
        self.assertFalse(re_sign["ok"])

        # 补验通过：隐患凭据确认后解除待复验，配电行恢复并采纳最新凭据。
        hazard["credential"]["status"] = "已确认"
        hazard["credential"]["pending"] = False
        hazard["credential"]["abnormal"] = False
        reinspect = signoff.reinspect_item(int(power_item["id"]))
        self.assertTrue(reinspect["ok"], reinspect.get("reason"))
        self.assertFalse(power_item["待复验"])
        self.assertEqual(power_item["status"], "处理中")

        # 配电行逐条签收（只有逐条，没有批量入口）。
        signed = signoff.signoff_item_line(int(power_item["id"]))
        self.assertTrue(signed["ok"], signed.get("reason"))
        self.assertEqual(signed["item"]["凭据编号"], "SAFE-0005")

        # 整份回传就绪并完成。
        completed = signoff.complete_return(header_id)
        self.assertTrue(completed["ok"], completed.get("reason"))
        self.assertEqual(store.find("site_signoff", header_id)["status"], "已回传")

        # 交场核销：只核销清单内 A01，且同时关联当时的消防+供电凭据。
        writeoff = signoff.write_off_handover(1, header["接收号"])
        self.assertTrue(writeoff["ok"], writeoff.get("reason"))
        handover = store.find("handover", 1)
        self.assertTrue(handover["已核销"])
        self.assertEqual(handover["核销回执编号"], header["回执编号"])
        self.assertIn("SAFE-0004", handover["核销凭据"])
        self.assertIn("SAFE-0005", handover["核销凭据"])
        self.assertTrue(all(item["已核销"] for item in signoff.items_of(header_id)))

        # 重复核销幂等。
        again_writeoff = signoff.write_off_handover(1, header["接收号"])
        self.assertTrue(again_writeoff.get("idempotent"))


class TestWriteoffScopeAndCredentials(SiteSignoffTestCase):
    def test_writeoff_rejects_booth_outside_list_scope(self):
        header_id = self._fresh_signoff()
        for item in signoff.items_of(header_id):
            signoff.signoff_item_line(int(item["id"]))
        signoff.complete_return(header_id)
        acceptance_no = store.find("site_signoff", header_id)["接收号"]
        # 交场单2属于 BOOT-A02，不在这份 A01 清单范围内。
        result = signoff.write_off_handover(2, acceptance_no)
        self.assertFalse(result["ok"])
        self.assertIn("范围", result["reason"])
        self.assertFalse(store.find("handover", 2).get("已核销"))

    def test_writeoff_accepts_single_credential_type_in_scope(self):
        """清单只含消防行时，关联当时消防凭据即可核销（消防或供电满足其一即可）。"""
        # BOOT-B01 在种子里没有验收项，先补一条，使清单的验收项可被核验。
        checklist_id = store.next_id("checklist")
        store.rows("checklist").append({
            "id": checklist_id, "status": "已确认", "pending": False, "abnormal": False,
            "验收条目": "通道检查", "验收标准": "通道无堵塞", "负责班组": "BOOT-B01",
            "完成时间": "2026-09-18", "登记编号": f"CHEC-T{checklist_id}", "负责人": "测试",
            "生效版本": "v1.0", "备注说明": "B01测试验收项",
        })
        store.rebuild_indices()
        csv_text = (
            "展位编号,点位,验收项,凭据类型\n"
            "BOOT-B01,BOOT-B01-消防点,通道检查,消防\n"
        )
        self._add_safety_credential("BOOT-B01-消防点", "消防",
                                    booth_no="BOOT-B01", reg_no="SAFE-BFIRE")
        result = signoff.import_checklist(csv_text)
        self.assertTrue(result["ok"])
        header_id = int(result["header"]["id"])
        signoff.receive_file(header_id, "fp-b01", "b.csv")
        line = signoff.items_of(header_id)[0]
        signoff.signoff_item_line(int(line["id"]))
        signoff.complete_return(header_id)
        acceptance_no = store.find("site_signoff", header_id)["接收号"]

        # BOOT-B01 没有交场单，登记一张草稿交场单用于核销。
        handover_id = store.next_id("handover")
        store.rows("handover").append({
            "id": handover_id, "status": "草稿", "pending": True, "abnormal": False,
            "交出班组": "测试组", "接收人员": "运营组", "遗留事项": "BOOT-B01",
            "交接时刻": "2026-09-19", "登记编号": f"HAND-T{handover_id}",
            "负责人": "测试", "生效版本": "v1.0", "备注说明": "范围测试",
        })
        writeoff = signoff.write_off_handover(handover_id, acceptance_no)
        self.assertTrue(writeoff["ok"], writeoff.get("reason"))
        self.assertEqual(writeoff["credential_nos"], ["SAFE-BFIRE"])
        self.assertTrue(store.find("handover", handover_id)["已核销"])


class TestHazardBeforeReturnBlocksHandover(SiteSignoffTestCase):
    def test_power_hazard_without_reinspection_blocks_everything(self):
        header_id = self._fresh_signoff()
        items = signoff.items_of(header_id)
        for item in items:
            signoff.signoff_item_line(int(item["id"]))
        # 回传处理进行中补报配电新隐患。
        hazard = signoff.report_new_hazard(
            "BOOT-A01", "BOOT-A01-配电柜", "配电", "严重", "漏电保护动作异常")
        self.assertTrue(hazard["ok"])
        power_item = next(item for item in items if item["凭据类型"] == "配电")
        self.assertTrue(power_item["待复验"])

        # 未补验：回传不能完成。
        self.assertFalse(signoff.complete_return(header_id)["ok"])
        acceptance_no = store.find("site_signoff", header_id)["接收号"]
        # 未补验：交场核销被拒，配电不能进交场。
        precheck = signoff.handover_writeoff_precheck(1, acceptance_no)
        self.assertFalse(precheck["ok"])
        self.assertFalse(store.find("handover", 1).get("已核销"))

        # 补验未通过（凭据仍待确认）时 reinspect 同样被拒。
        self.assertFalse(signoff.reinspect_item(int(power_item["id"]))["ok"])

        # 通道交接只凭消防，仍可独立办理，不受配电隐患影响。
        channel = signoff.channel_handover(header_id)
        self.assertTrue(channel["ok"])


class TestRetransmitAfterInterruption(SiteSignoffTestCase):
    def test_interrupted_upload_retransmit_keeps_material_no(self):
        result = signoff.import_checklist(IMPORT_CSV)
        header_id = int(result["header"]["id"])
        first = signoff.receive_file(header_id, "fp-interrupt", "a01.csv")
        self.assertTrue(first["ok"])
        material_no = first["header"]["材料编号"]
        receipt_no = first["header"]["回执编号"]

        # 模拟上传响应中断：服务端已接收，客户端重传原文件。
        retry = signoff.retransmit_file(header_id, "fp-interrupt", "a01.csv")
        self.assertTrue(retry["ok"])
        self.assertEqual(retry["材料编号"], material_no)
        self.assertEqual(retry["回执编号"], receipt_no)

        # 实际采纳凭据在逐条签收后仍指向同一份材料编号。
        fire_item = next(item for item in signoff.items_of(header_id)
                         if item["凭据类型"] == "消防")
        signed = signoff.signoff_item_line(int(fire_item["id"]))
        self.assertTrue(signed["ok"])
        self.assertEqual(signed["item"]["材料编号"], material_no)


if __name__ == "__main__":
    unittest.main(verbosity=2)
