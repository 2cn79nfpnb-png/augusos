Augus Breathe 用户规则目录
- 在本目录新建 *.json 文件。
- 结构：{"enabled": true, "id": "规则名", "keywords": ["关键词1", "关键词2"], "then": [动作...], "note": "说明"}
- 动作格式与 prompts/system.md 中列出的动作类型相同，并会被同一个校验器校验。
- 关键词命中用户请求后，规则动作会追加到提案末尾（可编辑/删除）。
