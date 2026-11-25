# R021 / R050 修改记录

## 对比基线

- GitHub `main`（`668eb7e`）：同伴原始远端代码；其中 `audit/build/` 源码未入库。
- `fix/r021-r050-upstream`：保留 R021、R050 修改，并从同伴提交包补入原有的 `audit/build/` 源码，使远端分支可构建。
- 查看完整差异：`git diff main..fix/r021-r050-upstream -- audit tests .gitignore`。

## 保留的改动

| 规则 | 位置 | 作用 |
| --- | --- | --- |
| R050 | `audit/perceive/vlm.py` | 模型将“组件表”返回为 JSON 数组或对象时，序列化为合法 JSON 文本，供原有规则检查器解析；原来的 Python `str(list)` 不是 JSON。 |
| R021 | `audit/build/policies.py`、`audit/build/compile_rules.py` | 构建产物携带官方规则原文和 R021 专用的视觉抽取要求，明确标签边界证据、字段归属及缺失字段输出格式。 |
| R021 | `audit/perceive/vlm.py` | 使用 R021 专用提示词；兼容模型把单份材料的缺失字段写成字符串的旧格式。多份材料时不猜测字符串属于哪份材料。 |
| R021 | `audit/engine/generic.py`、`audit/perceive/base.py` | 根据可见边界描述、标签区域、字段坐标及关系信号作出通过、驳回或不确定的判断，并保留可核查证据。 |
| 两条规则 | `tests/test_generic.py`、`tests/test_perceive.py` | 覆盖结构化组件表、R021 同标签、分标签、边界未知和完整标签缺字段。 |

## 清理的试验实现

- 移除了 R021 额外调用一次模型并裁剪局部图像复核边界的尝试及其测试；最终采用一次抽取加证据一致性检查。
- 把早期试验对原有 `same_material` 检查器的改动恢复为同伴版本，保留旧产物的兼容性。
- 未带入 `lzk_full/repro` 缓存、临时输入输出、评测报告，以及运行时改写的 UI 报告。
- `.gitignore` 仅忽略根目录的 `build/`，避免误忽略源码目录 `audit/build/`；本地资料包和 `repro/` 也不进入提交。

## 验证

- `python -B -m unittest discover -s tests -q`：运行 94 项，全部通过。
- 用官方最小对接样例构建：62 份规则产物。
- 用此前保存的两批 R021 模型原始回答，经过本分支的感知与判定代码重放：均为 4/4 与公开参考标签一致。
- 2026-11-25 使用新缓存重新调用视觉模型：公开开发集 64/64，R021 4/4，R050 8/8；64 次调用均未命中旧缓存，输出无 invalid、missing 或 error。

公开开发集不参与排名；上述结果不能代表隐藏集或正式比赛成绩。
