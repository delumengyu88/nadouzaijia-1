# 片名自动复核（GRO-51）

目的：上游 OCR 偶尔把「少年康熙」之类的片名截成「康熙」，截断片名被当成真节目上架。
思路：**不删数据**，用 `v3_listings.review_state` 把可疑记录先藏起来，再由视觉模型或人工放行 / 下架。

## 状态

| review_state | 含义 | 前台可见 |
| --- | --- | --- |
| ok | 正常（默认，存量全是它） | 是 |
| pending | 命中规则或 AI 拿不准 | 否 |
| auto_approved / auto_renamed / manual_approved | AI 放行 / AI 还原完整片名并改名 / 人工放行 | 是 |
| auto_rejected / manual_rejected | AI 判定不符或无法还原 / 人工下架 | 否 |

## 导入拦截规则（新记录，命中且不在 `v3_title_whitelist` 才拦）

1. 上游 `truncated=1`，或 `text_source` 是海报 / 菜单 / 非标题
2. 同一张截图里有以它开头（或结尾）的更长节目名，且它 ≤ 3 字
3. 片名以 `…` / `...` 结尾（`... 未来电视` 这种后面跟平台名的不算）
4. 单字片名

已有终结结论（auto_* / manual_*）且截图没换，重新导入不会被冲掉。
对照表 schema_version=3 的 `ocr_text / title_text / truncated / full_title_guess / bbox / text_source / confidence`
都是可选列；缺列、空串都当没有，不会报错也不会据此拦截。

## 命令

```
python -m nadou v3-scan-suspect [--dry-run] [--scope kangxi|single-char|all] [--batch-size N]
python -m nadou v3-auto-verify  [--limit N] [--dry-run] [--program 康熙] [--concurrency N] [--source DIR]
```

`v3-auto-verify` 走 OpenAI 兼容的视觉 Chat Completions 接口，配置全在环境变量（密钥不进代码、不进日志）：

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `VLM_VERIFY_BASE_URL` | `https://dashscope.aliyuncs.com/compatible-mode/v1` | 百炼或自建兼容服务 |
| `VLM_VERIFY_API_KEY` | 无 | 未配置直接报错退出 |
| `VLM_VERIFY_MODEL` | `qwen3.5-ocr` | 已用真实 Key 在百炼上验证可调通 |
| `VLM_VERIFY_DAILY_LIMIT` | `500` | 每日（北京时间）最多调用张数，到了就停 |
| `VLM_VERIFY_CONFIDENCE_THRESHOLD` | `0.85` | 自动生效阈值 |

处置：match → auto_approved（≤3 字短名进白名单）；truncated 且清晰完整片名 → 改名留痕
（目标片名+平台已存在则当前条 auto_rejected 并注明已归并）；truncated 无完整片名 / mismatch → auto_rejected；
uncertain 或置信度不足 → pending（继续隐藏）。同一（截图, 片名）结果缓存在 `v3_listing_ocr`，不重复花钱。

防幻觉：模型必须引用标题原文 `title_seen`；`match` 引用对不上就降级为 uncertain；
标题被省略号截断时 `full_title` 一律作废，不让模型自己补全。

规则直拒：待核片名没有任何 Unicode 字母或数字（纯标点、箭头、符号、空白），或去掉空白后只剩一个非汉字字符
（如 `!`、`あ`、`한`、`A`、`1`）时，调用视觉模型之前直接 `auto_rejected`，原因「规则直拒：纯符号或非汉字单字」。
不读截图、不调模型、不占用 `VLM_VERIFY_DAILY_LIMIT`。汉字单字不直拒。多字符假名、韩文、西里尔文等交给模型。
未指定 `--program` 时，这条规则先扫完全部候选，再对剩余记录应用 `--limit`，排在汉字后面的纯符号不会被截掉。
运行报告单列 `rule_rejected`，并用 `candidate_total`（总候选）和 `submitted`（本次送审条数）分开计数；`candidates` 仍保留。
`--dry-run` 同样不写库，但会计入 `rule_rejected`。

改名：纯符号或非汉字单字不允许 `auto_renamed`。多字符外文片名不因此被拦住。

候选顺序：含汉字的记录在前，组内按片名、平台排序。未指定 `--program` 时 `--limit` 只截送审的那一段。

报告 `token_usage` 汇总本次真实调用的 `prompt_tokens` / `completion_tokens` / `total_tokens`
（响应里没有 usage 时按 0；缺 `total_tokens` 时用前两项之和）。缓存命中不计，不改表。

`--dry-run` 只调模型、输出判定清单，不写库（不写缓存、计数、白名单，规则直拒也不写）。
`--program 康熙` 会把该节目名下 ok 与 pending 的记录一起拿来核。
