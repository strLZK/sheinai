"""B001 的可用策略（3.0 / 3.1 仅阈值不同）。

策略是数据：判定树只读它，不读规则 ID 的硬编码逻辑。
后续 R001–R060 用同一结构描述，engine/b001.py 的检查器逐步抽成通用件。
"""
from __future__ import annotations

B001_30 = {
    "rule_id": "B001",
    "version": "3.0",
    "title": "包装标签与关联证明文件",
    "applicability": {
        "all": [
            {"field": "market", "op": "eq", "value": "Q"},
            {"field": "category", "op": "eq", "value": "桌面灯"},
            {"field": "power_mode", "op": "eq", "value": "可充电"},
        ]
    },
    "params": {"small_package_threshold_mm": 100},
    "requirements": [
        "tag_fields_on_same_label",
        "tag_model_matches_declared",
        "material_number_format",
        "tag_placement_by_package_size",
        "certificate_fields",
        "certificate_number_matches_tag",
        "certificate_covers_declared_model",
        "certificate_validity_contains_review_date",
        "conflict_before_failure",
    ],
    "evidence": {"requires_image": True},
    "cite_map": {
        "tag_fields_split": "#2", "tag_field_missing": "#1", "tag_field_unreadable": "#1",
        "model_mismatch": "#1", "number_format_invalid": "#1",
        "placement_violation": "#2", "package_size_unknown": "#2",
        "certificate_missing": "#3", "certificate_unreadable": "#3",
        "certificate_number_mismatch": "#3", "certificate_model_not_covered": "#3",
        "certificate_field_missing": "#3", "certificate_fields_missing": "#3",
        "certificate_date_invalid": "#4", "certificate_date_unreadable": "#4",
        "material_conflict": "#5",
    },
}

B001_31 = {
    **B001_30,
    "version": "3.1",
    "params": {"small_package_threshold_mm": 80},
}

POLICIES = {
    "B001@3.0": B001_30,
    "B001@3.1": B001_31,
}


def _p(rule_id: str, checks: list[dict], fields: list[str] | None = None,
       visual: list[str] | None = None, hint: str = "",
       applicability: dict | None = None, prompt_scope: str | None = None) -> dict:
    return {
        "rule_id": rule_id,
        "version": "3.0",
        "applicability": applicability or {"all": []},   # 默认：任务已指定全范围适用
        "extract": {"fields": fields or [], "visual": visual or [], "hint": hint,
                    **({"prompt_scope": prompt_scope} if prompt_scope else {})},
        "checks": checks,
    }


GENERIC = {p["rule_id"] + "@3.0": p for p in [
    # ---- 纯元数据可判 ----
    _p("R002", [{"type": "faces"}]),
    _p("R003", [{"type": "pages"}]),
    _p("R006", [{"type": "sources"}]),
    _p("R019", [{"type": "front_face"}], fields=["主型号"]),
    _p("R022", [{"type": "size_rule", "threshold": 80}], fields=["材料编号"]),
    _p("R024", [{"type": "visual_flag", "key": "mark_center_upper",
                 "code": "mark_not_upper", "reason": "练习标志中心未位于展示面上半区。"}],
       visual=["mark_center_upper：练习标志的中心点是否位于展示面上半区（正好在水平中线算合格）"]),
    _p("R030", [{"type": "visual_flag", "key": "mark_height_ratio_ok",
                 "code": "mark_too_small", "reason": "练习标志高度小于型号文字字符高度的 1.5 倍。"}],
       visual=["mark_height_ratio_ok：练习标志高度是否 ≥ 同组型号文字字符高度的 1.5 倍"]),
    _p("R059", [{"type": "color_conflict"}],
       visual=["hollow_circle_visible：练习盒正面是否出现空心圆标志"]),

    # ---- 公开集里的 10 条 ----
    _p("R005", [{"type": "occlusion", "link_field": "材料编号"}],
       fields=["型号", "材料编号"],
       hint="有多个视图时，每张图都要读出“型号”和“材料编号”；被遮挡的字段用 readable=false，不要猜。"),
    _p("R010", [{"type": "model_match", "field": "主型号", "fallback_field": "兼容型号"}],
       fields=["主型号", "兼容型号"],
       hint="“主型号”是主型号字段的值；“兼容型号”是兼容型号列表的原文。"),
    _p("R014", [{"type": "field_regex", "field": "批次号", "pattern": r"^(\d{8})-(\d{3})$",
                 "date_part": True, "code": "batch_format_invalid"}],
       fields=["批次号"],
       hint="“批次号”形如 20240229-001，原样逐字读出。"),
    _p("R021", [{"type": "label_relation_evidence", "fields": ["型号", "材料编号"]}],
       fields=["型号", "材料编号"],
       prompt_scope="rule_only",
       hint=("只核对两字段是否位于同一张边界可辨认的标签。"
             "不要添加规则原文未要求的标签贴附方式、材料真实性或载体证明条件。"
             "文字靠近或落在同一矩形定位框内，不能单独证明同一标签。"
             "确认完整可见标签缺字段时，missing_fields 必须列出包含 material_id 与 key 的对象。"),
       visual=["label_boundary_evidence：先用一句话描述实际可见的边线、分隔或遮挡及其位置；不确定就说明缺少什么证据",
               "label_relation：在描述证据后，只填 confirmed_same、confirmed_separate、uncertain 之一。"
               "confirmed_same 仅当可见边界足以确认两字段属于同一标签；"
               "confirmed_separate 仅当可见独立边界确认分属两张；"
               "只有边界或字段归属无法确认时才填 uncertain",
               "labels：逐张列出 material_id、可定位的候选标签框和其中实际可见的字段 key，形如 "
               "[{\"material_id\":\"...\",\"bbox\":[x1,y1,x2,y2],\"keys\":[\"型号\",\"材料编号\"]}]；无法定位边界时不要编造框",
               "label_count：能够确认边界的标签数量（整数）；无法确认时填 null"]),
    _p("R026", [{"type": "visual_flag", "key": "triangle_single_dot",
                 "code": "triangle_bad", "reason": "三角点标不是“闭合三角边框 + 框内一个实心点”。"}],
       visual=["triangle_single_dot：三角点标是否由闭合三角边框与框内唯一实心点组成"]),
    _p("R035", [{"type": "language"}], fields=["中文语句", "英文语句"],
       hint="“中文语句”填包含‘保持干燥’的整句原文；“英文语句”填对应的英文整句原文，大小写逐字保留。"
            "如果文字区域完整清晰可见、但确实没有对应语种的句子，把它写进 missing_fields。"),
    _p("R041", [{"type": "weight_diff", "fields": ["正面重量", "背面重量"], "tolerance": 0.01}],
       fields=["正面重量", "背面重量"],
       hint="重量请连同单位原样读出，例如 500 g、0.5 kg。"),
    _p("R048", [{"type": "withdrawal", "issue_fields": ["签发日", "有效起始日"]}],
       fields=["签发日", "有效起始日", "有效截止日"]),
    _p("R050", [{"type": "declared_pairs", "field": "组件表"}], fields=["组件表"],
       visual=["component_table_complete：组件表是否所有单元都清晰可读（有任何一格读不清就填 false）"],
       hint="把证明文件里的组件表读成 JSON 数组，元素形如 {\"component_id\":\"C1\",\"model\":\"A-1\"}，"
            "整体作为“组件表”这一个字段的值。"),
    _p("R060", [{"type": "undefined_small"}],
       visual=["model_on_package：外包装上是否印有型号",
               "model_on_attached_tag：附签上是否印有型号"]),

    # ---- 其余 42 条 ----
    _p("R001", [{"type": "visual_flag", "key": "boundary_visible", "code": "boundary_cut",
                 "reason": "主视图未完整显示包装主面的四个边界。"}],
       visual=["boundary_visible：包装主面的四个边界是否都完整可见（任一边被裁掉填 false）"]),
    _p("R004", [{"type": "visual_flag", "key": "attached_full", "code": "attached_detached",
                 "reason": "只提交了脱离载体的附签，未同时显示连接件与商品/包装。"}],
       visual=["attached_full：同一张图里是否同时出现附签、连接件和相连的商品或包装"]),
    _p("R007", [{"type": "model_match", "field": "型号", "fallback_field": "兼容型号"}],
       fields=["型号"]),
    _p("R008", [{"type": "set_equals", "field": "组件型号", "target": "declared_component_models",
                 "complete_key": "model_list_complete"}],
       fields=["组件型号"],
       visual=["model_list_complete：外包装列出的组件型号列表是否完整可见"]),
    _p("R009", [{"type": "unique_serials", "field": "序列号"}], fields=["序列号"],
       hint="每件商品的序列号分别写一条，key 都用“序列号”。"),
    _p("R011", [{"type": "visual_flag", "key": "mapping_stated", "code": "mapping_missing",
                 "reason": "证明文件未明确写出旧型号到申报型号的一对一替代关系。"}],
       visual=["mapping_stated：证明文件是否明确写出“旧型号 → 申报型号”的替代关系（只并列两个型号不算）"]),
    _p("R012", [{"type": "visual_flag", "key": "char_ambiguous", "unknown_when_true": True,
                 "unknown_code": "char_ambiguous", "unknown_reason": "图像无法区分 0/O 或 1/I。"},
                {"type": "model_match", "field": "型号", "fallback_field": "兼容型号"}],
       fields=["型号"]),
    _p("R013", [{"type": "field_regex", "field": "材料编号", "pattern": r"^QLAB-[0-9]{6}$",
                 "code": "number_format_invalid"}], fields=["材料编号"]),
    _p("R015", [{"type": "field_regex", "field": "件数", "pattern": r"^[1-9][0-9]*件$",
                 "code": "quantity_format"}], fields=["件数"]),
    _p("R016", [{"type": "field_regex", "field": "支持地址", "pattern": r"^https://[^\s/]+",
                 "code": "url_format", "missing_is_fail": True}], fields=["支持地址"]),
    _p("R017", [{"type": "date_pair", "start": "启用日", "end": "截止日", "both_required": True}],
       fields=["启用日", "截止日"]),
    _p("R018", [{"type": "field_present", "field": "产品名称"},
                {"type": "field_present", "field": "英文名称"}],
       fields=["产品名称", "英文名称"]),
    _p("R020", [{"type": "visual_flag", "key": "serial_on_product", "code": "serial_not_on_product",
                 "reason": "序列号未直接标记或固定在商品本体上。"}],
       visual=["serial_on_product：序列号是否直接标记或固定在商品本体上（仅在外包装或可取下说明纸上填 false）"]),
    _p("R023", [{"type": "cut_crossing", "fields": ["型号", "材料编号"]}],
       fields=["型号", "材料编号"],
       hint="同时给出型号与材料编号各自的 bbox，用于与任务标注的切线比对。"),
    _p("R025", [{"type": "visual_flag", "key": "circle_valid", "code": "circle_invalid",
                 "reason": "不是闭合空心圆，或圆内有文字。"}],
       visual=["circle_valid：是否为一个闭合空心圆、且圆内没有文字（实心圆或明显未闭合填 false）"]),
    _p("R027", [{"type": "visual_flag", "key": "circle_left_of_square", "code": "order_wrong",
                 "reason": "圆标中心未位于方标中心左侧。"}],
       visual=["circle_left_of_square：圆标中心是否位于方标中心左侧（上下排列但横坐标相同填 false）"]),
    _p("R028", [{"type": "dot_color", "key": "dot_color"}],
       visual=["dot_color：标识区圆点的颜色，只填“蓝色”或“黄色”，判断不了填 null"]),
    _p("R029", [{"type": "visual_value", "key": "star_count", "eq": 3, "code": "star_count",
                 "reason": "正面未恰好出现三个未作废的实心星形标志。"},
                {"type": "visual_flag", "key": "front_complete", "code": "front_incomplete",
                 "reason": "主面未完整展示，不能认定图标数量满足。"}],
       visual=["star_count：包装正面清晰可见的实心星形标志数量，填整数",
               "front_complete：包装主面是否完整展示"]),
    _p("R031", [{"type": "text_contains", "field": "警示语", "must": ["仅供练习使用"],
                 "code": "warning_incomplete"}], fields=["警示语"],
       hint="“警示语”填包装上该段警示文字的完整原文，允许换行。"),
    _p("R032", [{"type": "text_contains", "field": "文案", "must": ["仅供室内使用"],
                 "forbid": ["适合室外长期放置"], "code": "text_conflict"}], fields=["文案"],
       hint="“文案”填包装上所有限制性说明的原文，用换行分隔。"),
    _p("R033", [{"type": "text_order", "field": "步骤",
                 "sequence": ["1 连接底座", "2 固定主体", "3 检查连接"], "code": "step_error"}],
       fields=["步骤"],
       hint="“步骤”按图上顺序原样抄写全部步骤文字，保留编号。"),
    _p("R034", [{"type": "text_contains", "field": "说明",
                 "must": ["使用时不可拆卸", "收纳时可拆卸"], "code": "exception_incomplete"}],
       fields=["说明"]),
    _p("R036", [{"type": "text_contains", "field": "文案", "must": ["请勿倒置"],
                 "code": "negation_missing"}], fields=["文案"]),
    _p("R037", [{"type": "numeric", "field": "容量", "op": "eq", "tolerance": 0,
                 "units": {"ml": 1, "毫升": 1, "l": 1000, "升": 1000},
                 "target": {"kind": "metadata", "key": "declared_capacity_ml"}}], fields=["容量"],
       hint="容量连单位原样读出，例如 500 mL、1 L。"),
    _p("R038", [{"type": "numeric_pair", "fields": ["净重", "总重"], "op": "le",
                 "units": {"g": 1, "克": 1, "kg": 1000, "千克": 1000}, "code": "net_over_gross"}],
       fields=["净重", "总重"]),
    _p("R039", [{"type": "range_contains", "field": "高度区间", "target": "declared_height_cm",
                 "units": {"cm": 1, "厘米": 1, "mm": 0.1, "毫米": 0.1}}], fields=["高度区间"],
       hint="高度区间原样读出，例如 12~30 cm。"),
    _p("R040", [{"type": "percent_sum", "fields": ["填充物A", "填充物B", "填充物C"]}],
       fields=["填充物A", "填充物B", "填充物C"],
       hint="三类填充物的百分比分别读出，例如 50%。"),
    _p("R042", [{"type": "date_window", "days": 30}], fields=["生产日期"]),
    _p("R043", [{"type": "field_present", "field": "证明材料编号"}], fields=["证明材料编号"]),
    _p("R044", [{"type": "date_pair", "start": "有效起始日", "end": "有效截止日",
                 "both_required": True, "within_review": True}],
       fields=["有效起始日", "有效截止日"]),
    _p("R045", [{"type": "model_coverage", "field": "覆盖型号"}], fields=["覆盖型号"]),
    _p("R046", [{"type": "visual_flag", "key": "void_marker", "fail_when_true": True,
                 "code": "voided", "reason": "证明文件出现清晰“作废”标记。"}],
       visual=["void_marker：证明文件上是否有清晰的“作废”标记"]),
    _p("R047", [{"type": "version_match", "field": "版本"}], fields=["版本"]),
    _p("R049", [{"type": "three_way", "fields": ["包装编号", "证明编号"],
                 "declared_key": "declared_material_number"}], fields=["包装编号", "证明编号"]),
    _p("R051", [{"type": "batch_range", "field": "批次号", "low": "区间下限", "high": "区间上限"}],
       fields=["批次号", "区间下限", "区间上限"]),
    _p("R052", [{"type": "spec_match", "table": "规格表", "field": "包装规格"}],
       fields=["规格表", "包装规格"],
       hint="“规格表”读成 JSON 数组，元素形如 {\"model\":\"A-1\",\"spec\":\"S\"}。"),
    _p("R053", [{"type": "anchor_match", "pairs": [["主型号", "附图型号"], ["材料编号", "附图编号"]]}],
       fields=["主型号", "材料编号", "附图型号", "附图编号"]),
    _p("R054", [{"type": "cert_conflict"}], fields=["材料编号", "联系方名称"]),
    _p("R055", [{"type": "text_contains", "field": "说明", "must": ["充电前阅读说明"],
                 "code": "charge_notice_missing"}], fields=["说明"],
       applicability={"all": [{"field": "category", "op": "eq", "value": "桌面灯"},
                               {"field": "power_mode", "op": "eq", "value": "可充电"}]}),
    _p("R056", [{"type": "field_present", "field": "内含物清单"}], fields=["内含物清单"],
       applicability={"all": [{"field": "declared_quantity", "op": "gt", "value": 1}]}),
    _p("R057", [{"type": "scheme", "field": "材料编号"}], fields=["材料编号"],
       visual=["tag_on_outer_package：材料编号是否直接位于外包装上",
               "label_connected：若为附签，连接关系是否明确"]),
    _p("R058", [{"type": "version_prefix", "field": "型号", "cutoff": "2026-01-01",
                 "before": "OLD-", "after": "NEW-"}], fields=["型号"]),
]}

POLICIES.update(GENERIC)


def policy_for(rule_id: str, version: str) -> dict | None:
    return POLICIES.get(f"{rule_id}@{version}")
