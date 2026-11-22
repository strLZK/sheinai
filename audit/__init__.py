"""O2 商品审核官 —— 参赛实现包。

分层：
  build/     规则编译（rules.jsonl -> policy + manifest）
  perceive/  云 VLM 调用、结构化解析、二次校验、缓存
  engine/    判定树与原子检查器
  evidence/  证据装配
  version/   产物哈希与版本隔离
"""
