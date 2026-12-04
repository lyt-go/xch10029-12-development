"""专家评审领域服务：补录限制时生成评审用途凭据，供资金模块核对用途授权。

补录限制只新增限制凭据，不改写原评审与原凭据——原来合法办理的用款仍按原意见保存，
补评不能换掉采用依据。
"""
from __future__ import annotations

import re
from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class ExpertReviewService(BaseModuleService):
    MODULE = "expert_review"
    ENTITY = "评审意见"
    OPERATION_TERM = "组织评审"
    ACTION_HOLD = None
    LIST_FIELDS = ["评审编号", "评审项目", "评审专家", "评审意见", "风险等级", "处理建议",
                   "资金申请", "设施用途", "专项来源", "限制额度",
                   "评审日期", "记录人", "备注说明"]
    REQUIRED_FIELDS = ["评审项目", "评审专家", "评审意见"]
    STATUS_ORDER = ["待评审", "评审中", "已出具", "已采纳", "有争议", "已补录"]
    ACTION_RULES = {"组织评审": "评审中", "出具意见": "已出具", "采纳建议": "已采纳",
                    "记录争议": "有争议", "补录限制": "已补录"}
    NEGATIVE_ACTIONS = ["记录争议", "补录限制"]

    def run_action(self, entry_id: int, action: str) -> tuple[dict[str, Any] | None, str]:
        if action != "补录限制":
            return super().run_action(entry_id, action)
        review = self.get_entry(entry_id)
        if review is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        missing = [
            field for field in ("评审编号", "资金申请", "设施用途", "专项来源")
            if not str(review.get(field) or "").strip()
        ]
        if missing:
            return None, f"补录限制缺少{'、'.join(missing)}，无法生成评审用途凭据"
        existing = [
            row for row in store.rows("purpose_credential")
            if row.get("关联评审") == review["评审编号"]
            and row.get("资金申请") == review["资金申请"]
            and row.get("设施用途") == review["设施用途"]
            and row.get("status") == "已限制"
        ]
        entry, message = super().run_action(entry_id, action)
        if entry is None:
            return None, message
        if existing:
            return entry, f"{message}，限制凭据{existing[0]['凭据编号']}此前已生成，未重复补录"
        credential = self._issue_credential(review)
        return entry, (f"{message}，已生成评审用途凭据{credential['凭据编号']}"
                       f"（{review['设施用途']}不适用本专项，原核准意见保留不变）")

    def _issue_credential(self, review: dict[str, Any]) -> dict[str, Any]:
        """按补录限制生成评审用途凭据：核准额度为 0，关联本次评审编号。"""
        with store.edit("purpose_credential"):
            rows = store.rows("purpose_credential")
            serial = max(
                (int(match.group(1)) for row in rows
                 if (match := re.fullmatch(r"UC-(\d+)", str(row.get("凭据编号", ""))))),
                default=280,
            ) + 1
            note = f"补录限制：{review.get('评审意见', '')}"
            limit = review.get("限制额度")
            if limit not in (None, ""):
                note += f"，退回{limit}万"
            credential = {
                "id": max((int(row.get("id", 0)) for row in rows), default=0) + 1,
                "status": "已限制",
                "pending": False,
                "abnormal": True,
                "凭据编号": f"UC-{serial}",
                "资金申请": review["资金申请"],
                "关联评审": review["评审编号"],
                "设施用途": review["设施用途"],
                "专项来源": review["专项来源"],
                "核准额度": 0,
                "登记人": review.get("记录人", ""),
                "登记日期": review.get("评审日期", ""),
                "备注说明": note,
            }
            rows.append(credential)
            return credential
