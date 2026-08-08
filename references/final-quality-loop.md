# 生成后质量闭环

本流程在选题、信源和状态确定后执行，只面向进入Word的资讯-中深度/深度资讯与深度稿件（两类合计最多10篇）；资讯-小稿件只进前端，不生成Word、不进入本闭环。闭环期间只使用结构化JSON或Markdown，不生成初始Word；全部进入Word的报送题完成并合并后只生成一次最终Word。

## 一题一子agent

主agent先冻结`manifest.json`，只列出进入Word的`submitted/approved`题目（资讯-中深度/深度资讯与深度稿件，合计最多10篇）的`topic_id`；资讯-小稿件不进manifest、不进入本闭环。manifest有`N`题，就必须在同一分发阶段一次性并行提交`N`个上下文隔离的自定义`luna_worker`子agent，一题一agent；每次spawn显式选择自定义agent名称或`agent_type=luna_worker`，不得使用默认worker或未指定类型的子agent。自定义agent类型不得继承完整父线程历史；直接向每个任务传入本题ID、输入路径、独立输出目录和完成标准。每个`luna_worker`只读取并写入自己的题目目录，独立完成：成立性复核、正文写作、第一轮DeepSeek、Codex范例复审、保留完整前文的第二轮DeepSeek。并发槽不足时仍须先提交全部N个任务，由运行环境排队调度，不得由主agent人为串行。

Codex复审必须由处理该题的`luna_worker`完成。主agent通常只负责分发、检查题目与目录一一对应、合并终稿JSON，以及生成SQLite、Excel、Word和网页。子agent失败时先在该题原上下文重试一次；仍失败时主agent可接管该题再重试一次。只有两级重试都失败才终止整批。

## 写作前定向研究

每个`luna_worker`在生成`draft.md`和启动第一轮DeepSeek前，必须独立完成本题定向研究：

1. 搜索该企业最新及必要历史财报、公告、业绩说明会/投资者问答，以及与核心问题直接相关的可比行业数据。
2. 根据企业的业务结构、收入来源、销售渠道和行业商业逻辑选择指标，不得套用统一财务清单。按需比较同口径的收入、利润、现金流、费用率、库存、门店/渠道效率、销量、客单价或市占率。
3. 寻找有证据支持的数据背离、口径冲突或经营现象反差，例如收入增长与现金流走弱、渠道扩张与单店效率下降、销量增长与经销商库存上升。示例只是检索方向，不得在本题数据不支持时套用。
4. 从可证实现象解构表层新闻，明确写出相对常规报道新增了哪个计算、比较、解释或判断，再追到可被证据解释的底层问题：商业模式、单店/单客经济性、供应链、成本传导、渠道利益分配、经销商与品牌关系、库存压力、品牌定价权或现金流质量。不得用空泛的“商业模式待验证”代替证据链。
5. 所有新增数据保留来源标题、URL、发布日期、原始口径、支持事实和`source_id`。不同主体、时期、指标、合并范围或商业模式的数据不得硬比；不得为了制造矛盾而曲解数据。无法证实矛盾时记录数据缺口，不得推测或虚构。

定向搜索是本题候选形成后的补证，不计入每日原始新闻池，不触发重新采集或全批筛选。将结果保存到`topics/<topic_id>/research-supplement.json`，再把核验后的事实和信源合并进`topics/<topic_id>/topic-input.json`。`topic-input.json`冻结后才能生成`draft.md`并运行第一轮DeepSeek；两轮DeepSeek和Codex复审只能使用该冻结输入，不得新增事实、数字或信源。

## 产物目录

总目录：`outputs/$RUN_DATE/delivery/editorial-quality/`。每题独立目录：`topics/<topic_id>/`。

- `manifest.json`：冻结的进入Word的报送题ID（只含资讯-中深度/深度资讯与深度稿件，合计最多10篇）、子agent标识、固定`agent_type: luna_worker`和完成状态。
- `topics/<topic_id>/research-supplement.json`：本题写作前定向搜索、财报/行业比较、增量结论与数据缺口。
- `topics/<topic_id>/topic-input.json`：合并定向补证后供两轮DeepSeek与Codex复审共同使用的冻结输入。
- `topics/<topic_id>/draft.md`：该题闭环前的结构化文本快照。
- `topics/<topic_id>/deepseek-first-pass.json`：该题第一轮完整模型响应。
- `topics/<topic_id>/deepseek-first-pass-topics.json`：该题第一轮结构化结果。
- `topics/<topic_id>/codex-review.json`：该题子agent完成的复审意见。
- `topics/<topic_id>/deepseek-final-pass.json`：该题第二轮响应。
- `topics/<topic_id>/final-processed-topics.json`：该题终稿结构化JSON。
- `final-processed-topics.json`：主agent确定性合并后的完整终稿。

## 第一轮DeepSeek

```bash
QUALITY="$DELIVERY/editorial-quality"
TOPIC_ID="<该子agent唯一负责的topic_id>"
TOPIC_QUALITY="$QUALITY/topics/$TOPIC_ID"
mkdir -p "$TOPIC_QUALITY"
sh scripts/run_editorial_quality_pass.sh \
  --stage initial \
  --input "$DELIVERY/processed-topics.json" \
  --topic-id "$TOPIC_ID" \
  --draft-markdown "$TOPIC_QUALITY/draft.md" \
  --exemplar assets/editorial-exemplar.txt \
  --output "$TOPIC_QUALITY/deepseek-first-pass-topics.json" \
  --audit "$TOPIC_QUALITY/deepseek-first-pass.json"
```

子agent只发送本题Markdown、冻结后的结构化题目、该题全部对应信源及范例。输出必须同时包含与范例的具体差距和改写后的结构化题目；必须利用冻结输入中的财报和行业补证解构表层新闻，说清增量与可证实的底层经营问题，但不得超出输入新增事实。

## Codex复审

本题子agent读取自己的第一轮完整结果、`deepseek-first-pass-topics.json`和`assets/editorial-exemplar.txt`，复审并写入本题目录：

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

每个进入Word的报送题必须由其子agent产出恰好一条复审记录；资讯小稿不进入本闭环、不产生复审记录。意见至少检查标题信息密度、`contradictions`是否逐题具体且没有跨题重复、段落长度、段首总括是否简洁准确并贴合本段、核心数据是否按`- 短结论：最少充分数据 + 直接意义`极精简罗列并保留必要口径、主线是否完整且不断裂、各段是否依证据自然递进、是否存在机械套用固定板块、权威信源是否围绕主线、深层经营含义和事实边界。还要检查定向财报/行业研究是否选择了符合该企业经营特点的指标，数据比较是否同口径，矛盾是否可证实，增量是否明确，是否真正解释了商业模式、渠道/经销商与品牌关系等底层机制，而非只复述新闻和财报数字。还要按稿件形态对照范例的有效信息量和数据密度，判断是否明显偏薄；标题、类型行、板块标题、提纲、信源和占位式待核句不能用来凑量。不得对段首总括设置字数或字符类型硬门槛，不得设置固定条数、字符数或字数阈值，也不得机械拆句凑数。

## 第二轮DeepSeek与发布

```bash
sh scripts/run_editorial_quality_pass.sh \
  --stage final \
  --input "$TOPIC_QUALITY/deepseek-first-pass-topics.json" \
  --topic-id "$TOPIC_ID" \
  --draft-markdown "$TOPIC_QUALITY/draft.md" \
  --exemplar assets/editorial-exemplar.txt \
  --first-audit "$TOPIC_QUALITY/deepseek-first-pass.json" \
  --codex-review "$TOPIC_QUALITY/codex-review.json" \
  --source-input "$DELIVERY/processed-topics.json" \
  --output "$TOPIC_QUALITY/final-processed-topics.json" \
  --audit "$TOPIC_QUALITY/deepseek-final-pass.json"

# 全部并行子agent完成后，主agent将manifest中的每题终稿确定性合并回完整candidates.json，再入库。
python scripts/apply_editorial_overrides.py \
  --base "$DELIVERY/candidates.json" \
  --overrides "$TOPIC_QUALITY/final-processed-topics.json" \
  --allow-full-topic-payload \
  --output "$QUALITY/candidates-final.json"
mv "$QUALITY/candidates-final.json" "$DELIVERY/candidates.json"
python scripts/topic_ops.py ingest \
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
  --input "$DELIVERY/processed-topics.json" \
  --output "$DELIVERY/$RUN_DATE-finance-topics.docx"
python scripts/render_daily_dashboard.py \
  --processed "$QUALITY/final-processed-topics.json" \
  --output-dir "$RUN_DIR" \
  --delivery-dir delivery
```

第二轮必须把本题第一轮DeepSeek响应作为`assistant`前文保留，再把本题`luna_worker`的Codex意见作为后续`user`消息发送。第二轮输出直接作为本题终稿，不再将校验结果或新增意见发给DeepSeek。主agent必须先确认manifest题数、`luna_worker`子agent数、独立目录数和终稿数完全相等，全部manifest项的`agent_type`均为`luna_worker`，且topic_id无缺失无重复，随后才合并并统一生成一次Word。质量脚本允许删除不服务主线的未使用信源，并自动丢弃陌生`source_id`，不因解释/检验信源数量机械退回；未知数字、超过150字的段落、缺少多段正文、缺失逐题矛盾或跨题重复矛盾都会阻止发布，原台账中的完整信源不受影响。
