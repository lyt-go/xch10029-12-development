"""评审用途凭据领域服务：专家评审补录限制时生成凭据，资金经办据此核对用途授权。

凭据按「资金申请 + 设施用途 + 专项来源」三元组生效：
- 同名工程但资金申请不同的凭据不得挪用；
- 其他资金来源的凭据不得用于本专项；
- 已限制凭据对应的用途在资金侧记作被退回，不计入已使用。
"""
from __future__ import annotations

from app.services.base import BaseModuleService


class PurposeCredentialService(BaseModuleService):
    MODULE = "purpose_credential"
    ENTITY = "用途凭据"
    OPERATION_TERM = "核对核准"
    ACTION_HOLD = None
    LIST_FIELDS = ["凭据编号", "资金申请", "关联评审", "设施用途", "专项来源",
                   "核准额度", "登记人", "登记日期", "备注说明"]
    REQUIRED_FIELDS = ["凭据编号", "资金申请", "设施用途", "专项来源"]
    STATUS_ORDER = ["待核对", "已核准", "已限制"]
    ACTION_RULES = {"核对核准": "已核准", "补录限制": "已限制"}
    NEGATIVE_ACTIONS = ["补录限制"]
