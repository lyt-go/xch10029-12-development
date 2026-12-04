"""资金拨付领域服务：用款受理与报销核销须核对评审用途凭据。

核对规则：
- 凭据按「资金申请 + 设施用途 + 专项来源」匹配，同名工程或其他资金来源的评审意见不得挪用；
- 实际支出只能落在本专项获准用途及可用余额内，当期额度见 PERIOD_QUOTA；
- 被评审补录限制的用途记作退回，欠资格金额不能记作已使用；
- 原来合法办理的用款仍按原意见保存，补评不替换原采用依据；
- 余额冲突或送审失败时，说明未核销受理与另一班组占用各有多少。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class FundAllocateService(BaseModuleService):
    MODULE = "fund_allocate"
    ENTITY = "资金台账"
    OPERATION_TERM = "提交申请"
    ACTION_HOLD = None
    LIST_FIELDS = ["资金申请编号", "项目名称", "关联工程", "设施用途", "关联凭据", "资金来源",
                   "申请金额", "批准金额", "到账金额", "经办人", "登记日期", "备注说明"]
    REQUIRED_FIELDS = ["项目名称", "资金来源", "申请金额"]
    STATUS_ORDER = ["待申请", "已申请", "已受理", "已批准", "已拨付", "已使用", "已退回"]
    ACTION_RULES = {"提交申请": "已申请", "用款受理": "已受理", "批准拨付": "已批准",
                    "到账登记": "已拨付", "报销核销": "已使用", "使用登记": "已使用",
                    "用途退回": "已退回"}
    NEGATIVE_ACTIONS = ["用途退回"]
    # 各专项当期可用额度（万元）；未列出的资金来源沿用旧流程，不做余额核验
    PERIOD_QUOTA = {"地质灾害防治专项资金（2026年度）": 10.0}
    TERMINAL_STATUS = ("已使用", "已退回")

    # ── 动作分派 ────────────────────────────────────────────────

    def _run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        if action == "用款受理":
            return self._accept(entry_id)
        if action == "报销核销":
            return self._reimburse(entry_id)
        if action == "用途退回":
            return self._return_purpose(entry_id)
        entry, message = super()._run_action(entry_id, action)
        if entry is not None and entry.get("status") in self.TERMINAL_STATUS:
            entry["pending"] = False
        return entry, message

    # ── 用款受理：送审时核对凭据与专项余额 ─────────────────────

    def _accept(self, entry_id: int) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if entry.get("status") != "已申请":
            return None, f"当前状态「{entry.get('status')}」不能受理，仅「已申请」可送审"
        missing = self._missing_scope(entry)
        if missing:
            return None, f"缺少{'、'.join(missing)}，无法核对用途授权"
        restriction = self._restriction(entry)
        if restriction is not None:
            return None, (f"用途「{entry['设施用途']}」已被{restriction.get('关联评审')}补录限制"
                          f"（凭据{restriction['凭据编号']}：{restriction.get('备注说明')}），不能受理")
        approved = self._approved(entry)
        if not approved:
            return None, (f"缺少评审用途凭据：{entry['资金申请编号']}的「{entry['设施用途']}」在"
                          f"「{entry['资金来源']}」下无已核准凭据；"
                          f"同名工程或其他资金来源的评审意见不得用于本申请")
        granted = sum(self._credential_amount(row) for row in approved)
        amount = self._amount(entry)
        if granted < amount:
            return None, f"凭据{approved[0]['凭据编号']}核准额度{granted}万，不足本次申请{amount}万"
        quota = self.PERIOD_QUOTA.get(entry.get("资金来源"))
        if quota is not None:
            view = self._quota_view(entry["资金来源"], handler=entry.get("经办人"))
            if amount > view["可用余额"]:
                return None, (f"余额冲突：{view['说明']}，"
                              f"本次申请{amount}万，超出{round(amount - view['可用余额'], 2)}万")
        entry["status"] = "已受理"
        entry["pending"] = True
        entry["abnormal"] = False
        numbers = "、".join(row["凭据编号"] for row in approved)
        return entry, f"资金台账已用款受理（凭据{numbers}核准{granted}万，当期占用{amount}万）"

    # ── 报销核销：持原受理编号办理，支出落在获准用途及余额内 ──

    def _reimburse(self, entry_id: int) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if entry.get("status") != "已受理":
            return None, f"当前状态「{entry.get('status')}」不能报销核销，仅「已受理」可办理"
        missing = self._missing_scope(entry)
        if missing:
            return None, f"缺少{'、'.join(missing)}，无法核对用途授权"
        restriction = self._restriction(entry)
        if restriction is not None:
            return None, (f"用途「{entry['设施用途']}」已被{restriction.get('关联评审')}补录限制"
                          f"（凭据{restriction['凭据编号']}），欠资格金额不能记作已使用")
        approved = self._approved(entry)
        if not approved:
            return None, "缺少评审用途凭据，不能报销核销"
        amount = self._amount(entry)
        quota = self.PERIOD_QUOTA.get(entry.get("资金来源"))
        if quota is not None:
            view = self._quota_view(entry["资金来源"], handler=entry.get("经办人"))
            headroom = round(view["可用余额"] + amount, 2)  # 本行受理占用可转为使用
            if amount > headroom:
                return None, f"余额冲突：{view['说明']}，本次核销{amount}万超出可用余额"
        entry["status"] = "已使用"
        entry["pending"] = False
        entry["abnormal"] = False
        numbers = "、".join(row["凭据编号"] for row in approved)
        return entry, (f"已按原受理编号{entry['资金申请编号']}报销核销{amount}万"
                       f"（凭据{numbers}，{entry['设施用途']}）")

    # ── 用途退回：依据评审补录限制，欠资格金额不计入已使用 ────

    def _return_purpose(self, entry_id: int) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if entry.get("status") not in ("已申请", "已受理"):
            return None, f"当前状态「{entry.get('status')}」不能退回用途"
        restriction = self._restriction(entry)
        if restriction is None:
            return None, "无评审限制凭据，不能退回用途"
        amount = self._amount(entry)
        basis = str(entry.get("关联凭据") or "").strip() or "原评审"
        entry["status"] = "已退回"
        entry["pending"] = False
        entry["abnormal"] = True
        return entry, (f"用途已退回：{entry['设施用途']}{amount}万不计入已使用；"
                       f"原受理依据{basis}仍按原意见保存，"
                       f"{restriction.get('关联评审')}补录限制见凭据{restriction['凭据编号']}")

    # ── 财务审款：专项额度占用对照 ─────────────────────────────

    def quota_audit(self, source: str) -> dict[str, Any]:
        """对照本期能办的支付、无资格用途与各申请的责任原因。"""
        rows = [row for row in store.rows(self.MODULE) if row.get("资金来源") == source]
        view = self._quota_view(source)
        checks = [self._audit_row(row, view["可用余额"]) for row in rows]
        return {
            "资金来源": source,
            "当期额度": view["当期额度"],
            "已使用": view["已使用"],
            "受理未核销": view["受理未核销"],
            "已退回": view["已退回"],
            "可用余额": view["可用余额"],
            "占用明细": view["占用明细"],
            "本期可支付": [item for item in checks if item["本期可支付"]],
            "无资格用途": [item for item in checks if item["资格结论"] == "无资格"],
            "申请核对": checks,
            "办理指引": self._guidance(checks, view["可用余额"]),
        }

    # ── 内部 helpers ───────────────────────────────────────────

    @staticmethod
    def _amount(row: dict[str, Any]) -> float:
        try:
            return round(float(row.get("申请金额") or 0), 2)
        except (TypeError, ValueError):
            return 0.0

    @staticmethod
    def _credential_amount(row: dict[str, Any]) -> float:
        try:
            return round(float(row.get("核准额度") or 0), 2)
        except (TypeError, ValueError):
            return 0.0

    @staticmethod
    def _missing_scope(entry: dict[str, Any]) -> list[str]:
        return [
            field for field in ("资金申请编号", "设施用途")
            if not str(entry.get(field) or "").strip()
        ]

    def _scoped_credentials(self, entry: dict[str, Any]) -> list[dict[str, Any]]:
        """同资金申请、同设施用途、同专项来源的凭据；同名工程或其他资金来源的不计。"""
        return [
            row for row in store.rows("purpose_credential")
            if row.get("资金申请") == entry.get("资金申请编号")
            and row.get("设施用途") == entry.get("设施用途")
            and row.get("专项来源") == entry.get("资金来源")
        ]

    def _restriction(self, entry: dict[str, Any]) -> dict[str, Any] | None:
        restricted = [row for row in self._scoped_credentials(entry)
                      if row.get("status") == "已限制"]
        return restricted[0] if restricted else None

    def _approved(self, entry: dict[str, Any]) -> list[dict[str, Any]]:
        approved = [row for row in self._scoped_credentials(entry)
                    if row.get("status") == "已核准"]
        reference = str(entry.get("关联凭据") or "").strip()
        if reference:
            approved = [row for row in approved if row.get("凭据编号") == reference]
        return approved

    def _quota_view(self, source: str, handler: Any = None) -> dict[str, Any]:
        rows = [row for row in store.rows(self.MODULE) if row.get("资金来源") == source]
        quota = self.PERIOD_QUOTA.get(source)
        used = round(sum(self._amount(row) for row in rows if row.get("status") == "已使用"), 2)
        accepted_rows = [row for row in rows if row.get("status") == "已受理"]
        accepted = round(sum(self._amount(row) for row in accepted_rows), 2)
        other = round(sum(self._amount(row) for row in accepted_rows
                          if row.get("经办人") != handler), 2)
        returned = round(sum(self._amount(row) for row in rows
                             if row.get("status") == "已退回"), 2)
        available = None if quota is None else round(quota - used - accepted, 2)
        text = (f"专项「{source}」当期额度{quota}万、已使用{used}万、"
                f"未核销受理{accepted}万（另一班组占用{other}万）、可用余额{available}万")
        return {
            "当期额度": quota,
            "已使用": used,
            "受理未核销": accepted,
            "另一班组占用": other,
            "已退回": returned,
            "可用余额": available,
            "占用明细": [
                {"资金申请编号": row.get("资金申请编号"), "设施用途": row.get("设施用途"),
                 "申请金额": self._amount(row), "经办人": row.get("经办人"),
                 "状态": row.get("status")}
                for row in (*accepted_rows, *(r for r in rows if r.get("status") == "已使用"))
            ],
            "说明": text,
        }

    def _audit_row(self, row: dict[str, Any], available: float | None) -> dict[str, Any]:
        amount = self._amount(row)
        restriction = self._restriction(row)
        approved = self._approved(row)
        if restriction is not None:
            grade = "无资格"
            credential_note = f"已限制（{restriction['凭据编号']}/{restriction.get('关联评审')}）"
        elif not approved:
            grade = "缺证"
            credential_note = "缺少评审用途凭据"
        else:
            grade = "有效"
            credential_note = f"已核准（{'、'.join(item['凭据编号'] for item in approved)}）"
        status = row.get("status")
        if status == "已退回":
            reason = (f"{restriction.get('关联评审')}补录限制，欠资格金额不计入已使用"
                      if restriction is not None else "用途已退回，金额不计入已使用")
        elif status == "已使用":
            reason = f"凭据核准有效，已按原受理编号{row.get('资金申请编号')}报销"
        elif status == "已受理" and restriction is not None:
            reason = "受理后评审补录限制，待用途退回"
        elif status == "已受理":
            reason = "受理有效未核销，可持原申请报销"
        elif status == "已申请" and grade == "缺证":
            reason = "缺少评审用途凭据，不能送审"
        elif status == "已申请" and available is not None and amount > available:
            reason = f"可用余额{available}万不足{amount}万，送审失败"
        elif status == "已申请":
            reason = "凭据有效，可送审受理"
        else:
            reason = "原来合法办理的用款，按原意见保存"
        payable = (status == "已受理" and grade == "有效"
                   and (available is None or amount <= available))
        return {
            "id": row.get("id"),
            "资金申请编号": row.get("资金申请编号"),
            "设施用途": row.get("设施用途"),
            "申请金额": amount,
            "经办人": row.get("经办人"),
            "状态": status,
            "凭据核对": credential_note,
            "资格结论": grade,
            "责任原因": reason,
            "本期可支付": payable,
        }

    @staticmethod
    def _guidance(checks: list[dict[str, Any]], available: float | None) -> list[str]:
        tips = []
        for item in checks:
            status = item["状态"]
            if status == "已受理" and item["资格结论"] == "有效":
                tips.append(f"{item['经办人']}可持原申请{item['资金申请编号']}"
                            f"报销{item['设施用途']}材料（{item['申请金额']}万）")
            elif status == "已受理" and item["资格结论"] == "无资格":
                tips.append(f"{item['资金申请编号']}的{item['设施用途']}已被评审限制，"
                            f"财务应执行用途退回")
            elif status == "已申请":
                if available is not None and item["申请金额"] > available:
                    tips.append(f"{item['资金申请编号']}（{item['设施用途']}{item['申请金额']}万）"
                                f"应在报销前提交送审；当前可用余额{available}万不足，"
                                f"待受理核销或用途退回释放额度后重新送审")
                else:
                    tips.append(f"{item['资金申请编号']}（{item['设施用途']}{item['申请金额']}万）"
                                f"可在报销前提交送审")
        return tips
