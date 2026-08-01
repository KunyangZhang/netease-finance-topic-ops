# 生成后质量闭环

本流程在选题、信源和状态确定且初始Word生成后执行，只提高写作水准，不重新筛题或补造事实。

## 产物目录

固定目录：`outputs/$RUN_DATE/delivery/editorial-quality/`

- `initial-finance-topics.docx`：进入闭环前的标准Word副本。
- `deepseek-first-pass.json`：第一轮逐题比较、建议及完整模型响应。
- `deepseek-first-pass-topics.json`：第一轮改写后的完整流程JSON。
- `codex-review.json`：Codex对照范例后的逐题复审意见。
- `deepseek-final-pass.json`：保留前文后的第二轮响应及问题存在性标记。
- `final-processed-topics.json`：质量终稿结构化JSON。

## 第一轮DeepSeek

```bash
QUALITY="$DELIVERY/editorial-quality"
mkdir -p "$QUALITY"
cp "$DELIVERY/$RUN_DATE-finance-topics.docx" "$QUALITY/initial-finance-topics.docx"
sh scripts/run_editorial_quality_pass.sh \
  --stage initial \
  --input "$DELIVERY/processed-topics.json" \
  --draft-docx "$QUALITY/initial-finance-topics.docx" \
  --exemplar assets/editorial-exemplar.txt \
  --output "$QUALITY/deepseek-first-pass-topics.json" \
  --audit "$QUALITY/deepseek-first-pass.json"
```

逐题发送当前Word文本、结构化题目、该题全部对应信源及范例。输出必须同时包含与范例的具体差距和改写后的结构化题目。

## Codex复审

Codex读取第一轮完整结果、`deepseek-first-pass-topics.json`和`assets/editorial-exemplar.txt`，逐题复审并写入：

```json
{
  "reviewed_by": "Codex",
  "reviews": [
    {
      "topic_id": "YYYY-MM-DD-topic-id",
      "level": "comparable或below",
      "summary": "与范例相比的总体判断",
      "gaps": ["具体差距"],
      "required_changes": ["可直接执行的完整修改意见"],
      "keep": ["应保留的优点或事实边界"]
    }
  ]
}
```

每个正式报送题必须恰有一条复审记录。意见至少检查标题信息密度、`contradictions`是否逐题具体且没有跨题重复、段落长度、段首总括是否简洁准确并贴合本段、主线是否完整且不断裂、各段是否依证据自然递进、是否存在机械套用固定板块、权威信源是否围绕主线、深层经营含义和事实边界。还要按稿件形态对照范例的有效信息量和数据密度，判断是否明显偏薄；标题、类型行、板块标题、提纲、信源和占位式待核句不能用来凑量。不得对段首总括设置字数或字符类型硬门槛，不得设置固定条数、字符数或字数阈值，也不得机械拆句凑数。

## 第二轮DeepSeek与发布

```bash
sh scripts/run_editorial_quality_pass.sh \
  --stage final \
  --input "$QUALITY/deepseek-first-pass-topics.json" \
  --draft-docx "$QUALITY/initial-finance-topics.docx" \
  --exemplar assets/editorial-exemplar.txt \
  --first-audit "$QUALITY/deepseek-first-pass.json" \
  --codex-review "$QUALITY/codex-review.json" \
  --source-input "$DELIVERY/processed-topics.json" \
  --output "$QUALITY/final-processed-topics.json" \
  --audit "$QUALITY/deepseek-final-pass.json"
python scripts/apply_editorial_overrides.py \
  --base "$DELIVERY/candidates.json" \
  --overrides "$QUALITY/final-processed-topics.json" \
  --allow-full-topic-payload \
  --output "$QUALITY/candidates-final.json"
mv "$QUALITY/candidates-final.json" "$DELIVERY/candidates.json"
python scripts/topic_ops.py ingest \
  --require-editorial-dispositions \
  --db "$DELIVERY/topic-ledger.sqlite" \
  --input "$DELIVERY/candidates.json" \
  --output "$DELIVERY/processed-topics.json"
python scripts/topic_ops.py export \
  --db "$DELIVERY/topic-ledger.sqlite" \
  --output "$DELIVERY/ledger-export.json"
python scripts/build_workbook_fallback.py \
  --input "$DELIVERY/ledger-export.json" \
  --output "$DELIVERY/$RUN_DATE-topic-ledger.xlsx"
python scripts/generate_report.py \
  --input "$QUALITY/final-processed-topics.json" \
  --output "$DELIVERY/$RUN_DATE-finance-topics.docx"
python scripts/render_daily_dashboard.py \
  --processed "$QUALITY/final-processed-topics.json" \
  --output-dir "$RUN_DIR" \
  --delivery-dir delivery
```

第二轮必须把第一轮DeepSeek响应作为`assistant`前文保留，再把Codex意见作为后续`user`消息发送。第二轮输出直接作为最终稿，不再将校验结果或新增意见发给DeepSeek。终稿发布前只运行确定性文件校验。质量脚本允许删除不服务主线的未使用信源，并自动丢弃陌生`source_id`，不因解释/检验信源数量机械退回；未知数字、超过150字的段落、缺少多段正文、缺失逐题矛盾或跨题重复矛盾都会阻止发布，原台账中的完整信源不受影响。
