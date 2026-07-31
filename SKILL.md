---
name: netease-finance-topic-ops
description: 运行网易财经消费行业每日选题固定生产链：无模型并发采集界面、澎湃、虎嗅、36氪、金错刀和腾讯新闻，使用 DeepSeek 逐条语义审核，再由 agent 完成价值分流、高潜候选、S级补证、网易查重和0至4题决策，生成 SQLite、Excel、Word 和网页，并以 DeepSeek初改、Codex范例复审、DeepSeek第二版直接定稿完成写作质量闭环。用于今日选题、财经选题、快讯/深度选题、选题台账、Word报送、范例对比改稿、网页交付、历史查重或部署该流程。
---

# 网易财经选题运营

每日选题生产任务只运行这一条生产链，不扩源、不跳步、不在生产任务中修改脚本：

`固定六源全量采集 -> DeepSeek语义审核 -> A/B/C/D价值分流 -> 高潜候选 -> S级补证 -> 网易查重 -> 选出0至4题 -> SQLite/Excel/Word -> DeepSeek初改 -> Codex范例复审 -> DeepSeek终改 -> 完整性验证 -> 网页匹配`

## 任务模式边界

- “今日选题”“每日选题”“整体重做”属于每日生产任务，严格执行上述完整链路。
- 网站“临时任务”，或用户点名主体并要求“写一版”“直接写”“加入报送题”，属于临时定向写题。它是编辑下达的写作任务，不是重新测试该题能否通过每日全量筛选。
- 临时定向写题不运行固定六源采集、DeepSeek全量审核、100条原始池、20条S级候选池、全批验证或测试。只围绕指定主体和事件定向核验官方原文、最新报道及必要背景。
- 临时定向写题仍须保证事实准确、口径可比并绑定至少1条可直接引用的S级原文；官方基础文件可以早于三日窗口，最新媒体披露、监管公示或编辑指令可以构成当次写作触发，不得仅因机械时间窗输出0条。
- 用户明确要求写题时必须产出至少1条可用选题。事实确实无法核实时应让任务失败并简要说明缺口，不得生成包含“0条报送”“本批材料没有达到标准”或“本次没有主要信源”的空Word冒充完成。
- 临时题固定设置`directed_assignment: true`，以`submitted`状态使用`topic_ops.py ingest --directed --actor website-adhoc`合并到当天`delivery/topic-ledger.sqlite`，保留当天原有题目和搜索审计；随后重建当天Excel、Word和网页，使其出现在前端当天“报送题”中，并使用`generate_report.py --directed`在`adhoc/<job_id>/`另存本次题目的Word。定向Word直接从日期行进入题目，不显示完成状态、实际结果或空结果文案。
- 除非用户明确要求，临时定向写题不运行测试，也不在交付说明中汇报测试或验证过程。

## 运行原则

- 把采集、审核、编辑判断和文件生成分开。确定性阶段只运行固定脚本。
- 原始池只包含界面新闻、澎湃新闻、虎嗅、36氪、金错刀和腾讯新闻。不得加入IT之家或其他平台，不使用Web Search扩充原始池。Web Search只在高潜候选形成后用于定位S级官方原文。
- 采集阶段不调用大语言模型，不按关键词、行业或标题删除新闻；只做时间过滤、字段规范化和URL去重。
- DeepSeek只做逐条语义审核，不做最终选题和写作。agent不得预筛或改写DeepSeek结论。
- agent只在语义审核和来源门槛通过后做价值判断、补证、查重和编辑内容。
- Word、Excel、SQLite、验证和网页由确定性脚本生成。0条也必须生成Word和完整台账。
- 生产运行不得创建或修改采集器、审核器、入库器、生成器、验证器和Skill规则。发现代码问题时终止生产任务，另开维护任务。
- DeepSeek和腾讯新闻凭证只从本机安全配置读取，不写入仓库、日志、命令参数或产物。

## 1. 启动与规则加载

先完整读取：

1. `references/selection-value-gate.md`
2. `references/article-classification.md`
3. `references/editorial-rules.md`
4. `references/channel-priority.md`
5. `references/source-reliability.md`
6. `references/editorial-working-prompt.md`
7. `references/research-material-requirements.md`
8. `references/ledger-schema.md`

运行严格保障：

```bash
python scripts/ensure_ready.py \
  --skills-dir "${CODEX_HOME:-$HOME/.codex}/skills" \
  --node-executable "$(command -v node)"
```

必须得到`ready: true`。失败时停止，不得降级成临时爬虫或其他新闻源。

## 2. 固定六源全量采集

唯一生产入口：

```bash
RUN_DATE=YYYY-MM-DD
RUN_DIR="outputs/$RUN_DATE"
python scripts/collect_named_sources.py \
  --search-date "$RUN_DATE" \
  --output-dir "$RUN_DIR"
```

固定来源和窗口：

- 界面新闻：搜索日及前1个自然日，共2天。
- 澎湃新闻、虎嗅、36氪、金错刀、腾讯新闻：搜索日及前2个自然日，共3天。
- 覆盖采集器内已定义的快讯、精选、原创、财经、消费、汽车、AI、科技等频道。
- 六源并发结束后再统一按窗口过滤和规范化URL去重。
- 每个来源分别记录状态、耗时、返回量、窗口内数量、最早日期和`complete/limited/incomplete`覆盖状态。
- 六个来源都必须实际执行并留痕；原始去重池至少100条。

产物固定为`source-tests.json`、`source-tests.html`和`raw-materials.json`。禁止在运行时新增来源、改写采集器或生成日期专用采集脚本。

## 3. DeepSeek逐条语义审核

```bash
sh scripts/run_deepseek_review.sh \
  --input "$RUN_DIR/raw-materials.json" \
  --output "$RUN_DIR/deepseek-material-reviews.json" \
  --audit "$RUN_DIR/deepseek-review-audit.json" \
  --batch-size 15 \
  --concurrency 200 \
  --timeout 120 \
  --retries 3
```

DeepSeek直接阅读标题、摘要、作者、来源和页面信息。每条资料唯一输出：

- `include`或`exclude`
- 所属行业
- 实际来源
- 渠道类型
- S/A/B/C/D信源等级
- 具体判断理由

按原始`result_id`全集检查漏审、重复和陌生ID；失败批次只重试对应批次或从检查点恢复。语义合格池至少100条，并满足`references/channel-priority.md`的来源配额，才进入编辑阶段。DeepSeek不可用时停止生产任务；不得用关键词规则或临时agent审核替代。

## 4. 价值分流与稿件形态

agent读取全部`include`结果，先执行价值门槛，再决定稿件形态。每条`include`必须写入`editorial_material_dispositions`，不得只记录高潜候选：

- `A_company`：形成企业经营主线。
- `B_industry_case`：能够由多案例形成行业问题。
- `C_newsflash`：事实明确、时效强，适合资讯小稿。
- `D_drop`：价值或证据不足，保留记录但不生成正文。

逐条记录固定包含`result_id`、`decision=promote|drop`、具体`reason`、`story_route`、关联`topic_id`、`evaluated_by`和`evaluated_at`。进入高潜候选用`promote`；未进入候选用`drop`并说明价值、证据、时效、重复或范围原因。全部DeepSeek `include`必须恰有一条编辑去向记录。

A/B类按证据和研究需求选择资讯中深度或深度稿件；C类固定为资讯小稿。不得为凑题升级类别。

## 5. 高潜候选

每个候选整理为：

`公司或主体 + 最新事件 + 最强数字 + 唯一核心问题 + 暂定主判断`

每个选题必须建立数据分析链条。先确认核心结论需要回答哪些问题：数字相对历史是改善还是恶化、相对同行处于什么水平、金额对公司是否重大、战略投入是否取得回报、经营改善是否得到利润和现金流支持、最坏情景能否承受、变化属于短期波动还是结构性趋势。只要核心结论依赖其中任一问题，就不得只引用单期、孤立或公告披露数据。

在`最新数据 -> 历史趋势 -> 同行参照 -> 原因拆解 -> 财务影响 -> 风险情景`六个环节中至少形成四个，并写入`selection_gate.data_chain`。缺少关键数据时必须在`data_gaps`和`interview_questions`中列明，不得直接给出确定性结论。详细结构见`references/research-material-requirements.md`。

只保留能服务唯一主线的材料，并标记为：

- `result`：证明事件和异常结果。
- `explanation`：解释结果如何形成。
- `test`：检验解释是否持续或是否属于行业共性。

无法映射到以上用途的资料不进入最终来源池。正文结构由主线和证据链决定，不设置固定板块数、矛盾数或提纲数。

## 6. S级定向补证

高潜候选形成后，才按公司、证券代码和事件定向检索巨潮、交易所、市场监管、法院、政府、公司公告、财报和正式回应。允许使用Web Search、官方站内搜索或公开接口定位原文，但搜索结果页和摘要不算S级证据，必须回到实际官方落地页。

- 每个最终选题至少绑定1条近3日、可直接引用的S级核心事件原文。
- 全部候选补证后，候选证据池至少有20条按规范化URL去重的S级资料。
- S级补证不计入原始新闻池100条门槛。
- 保存标题、URL、发布时间、抓取时间、关键句和支持事实；默认不下载截图、HTML、TXT或PDF副本。

## 7. 网易查重与排序

查重顺序：

1. SQLite历史指纹。
2. 同公司、同事件和标准关键词相似度。
3. 网易财经和网易号外。
4. 可访问的公众号后台；无权限时标记`not_checked`。

100分制只用于已通过价值门槛的候选排序，不得挽救不成立的选题。

## 8. 选出0至4题

- 最终报送0至4条，不设最低数量。
- 汽车和科技属于正常范围，但不得机械补数量。
- Word只收录`submitted`或`approved`题目。
- 候选、淘汰、重复和报送状态全部进入SQLite和Excel。
- 0条时Word明确写“本批材料没有达到网易财经报送标准的选题”。

## 9. 生成SQLite、Excel、Word和网页

将搜索、审核、候选和来源组装为`$RUN_DIR/delivery/candidates.json`，字段遵守`references/ledger-schema.md`。沿用现有历史SQLite，不新建空白历史库。

```bash
DELIVERY="$RUN_DIR/delivery"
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
  --input "$DELIVERY/processed-topics.json" \
  --output "$DELIVERY/$RUN_DATE-finance-topics.docx"
python scripts/render_daily_dashboard.py \
  --processed "$DELIVERY/processed-topics.json" \
  --output-dir "$RUN_DIR" \
  --delivery-dir delivery
```

所有稿件使用正常正文结构，只保留证明结果、解释原因或检验判断所需内容。Word不使用脚注、尾注、上标或下标；事实段和写稿要点使用普通段落并以`- `开头；实际使用的信源统一列在文末，不显示内部信源等级。

网页必须与同一份`processed-topics.json`匹配，展示采集覆盖、DeepSeek审核完整性、候选去向、S级补证、最终状态及SQLite/Excel/Word下载入口，不得硬编码日期、数量或来源说明。

## 10. 生成后质量闭环

每日正式Word生成后，读取`references/final-quality-loop.md`并执行三段闭环。范例固定使用`assets/editorial-exemplar.txt`，只学习写作水准、风格、格式、篇幅和段落密度，不作为事实信源。

1. DeepSeek读取当前Word文本、每题结构化内容、对应信源及范例，先比较差距，再在现有版本上改写。每段不超过150字，段前用2至12个汉字总括；保持唯一主线，以结果、原因和检验组织矛盾，权威信源只服务主线。
2. Codex读取DeepSeek初改结果和同一范例，逐题判断水准是否接近范例，输出完整、可执行的修改意见到`delivery/editorial-quality/codex-review.json`，不得直接跳过复审或只给笼统评价。
3. 将Codex意见作为新一轮用户消息接在DeepSeek第一轮完整对话之后。DeepSeek逐条标记问题是否存在；存在则改正，不存在则明确标记，不得丢弃前文另起一稿。该第二版直接作为最终稿，此后不得再把校验或新增意见发给DeepSeek形成第三版。

质量闭环只能修改标题、核心问题、主判断、主数字、新闻触发、正文板块、提纲、内容增量和采访方向。允许从终稿删除未实际使用的信源，陌生或无效`source_id`由脚本丢弃，不因解释/检验信源数量机械打回；不得修改题目状态、选题结论、数字口径、保留信源的内容，不得新增事实信源或从范例复制事实，完整信源仍保留在原台账。保留初稿、两轮DeepSeek审计、Codex意见和终稿结构化JSON；第二版成功生成后直接覆盖当天标准Word并重建网页，不再调用DeepSeek。

命令和Codex复审JSON格式见`references/final-quality-loop.md`。整体重做和部分重做生成的Word必须执行同一质量闭环；部分重做可使用`--topic-id`只改本次重做题。临时定向写题固定使用`--topic-id <本次题目ID>`，审计目录放在`outputs/$RUN_DATE/adhoc/<job_id>/editorial-quality/`，只处理本次定向题；从DeepSeek第二版提取单题生成任务Word，再将同一终稿字段合并回当天正式Word，保持任务Word、每日Word及各自审计文件隔离。

## 11. 完整性验证与交付

```bash
python scripts/validate_outputs.py \
  --db "$DELIVERY/topic-ledger.sqlite" \
  --xlsx "$DELIVERY/$RUN_DATE-topic-ledger.xlsx" \
  --docx "$DELIVERY/$RUN_DATE-finance-topics.docx" \
  --web-dir "$RUN_DIR"
```

检查SQLite关系、六源采集记录、原始池和审核ID全集、语义合格池、来源配额、S级证据、网易查重状态、Excel四张表、Word格式与引用、网页链接和交付文件一致性。只有验证结果`complete: true`且`failures`为空，任务才算成功；生成了文件但验证失败时必须报告失败。

交付时报告搜索截止时间、各来源窗口、六源数量、原始去重数、DeepSeek纳入/排除数、高潜候选数、S级补证数、查重限制、最终题数、质量闭环状态、SQLite/Excel/Word/网页路径和验证结果。

## Git与注册边界

- GitHub只保存可复用的Skill、references、固定脚本、生成器、网页生成器、测试、样例和部署清单。
- `outputs/`、SQLite、日志、API Key、日期专用脚本和其他运行产物只留本机。
- 修改Skill后运行`skill-creator`的`quick_validate.py`、仓库测试和便携包检查，再通过安装脚本同步到`${CODEX_HOME:-$HOME/.codex}/skills`。

跨电脑部署和密钥配置见`references/deployment.md`与`references/api-keys.md`。
