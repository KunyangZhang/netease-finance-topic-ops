---
name: netease-finance-topic-ops
description: 运行网易财经消费行业每日选题固定生产链：无模型并发采集十二个指定财经新闻来源，使用 DeepSeek 一次性逐条语义审核并输出归组字段，再由 Python 确定性归组、DeepSeek 并发完成价值预分流，agent 只复核 promote 候选、补证、查重和完成至少2题决策，生成 SQLite、Excel、Word 和网页，并以 DeepSeek初改、Codex范例复审、DeepSeek第二版直接定稿完成写作质量闭环。用于今日选题、财经选题、快讯/深度选题、选题台账、Word报送、范例对比改稿、网页交付、历史查重或部署该流程。
---

# 网易财经选题运营

每日选题生产任务只运行这一条生产链，不扩源、不跳步、不在生产任务中修改脚本：

`固定十二源采集 -> DeepSeek一次性逐条审核并输出主体/事件/报告期 -> Python确定性归组 -> DeepSeek组级A/B/C/D预分流 -> agent内部复核全部promote组 -> 只为最终报送题建结构 -> 定向补证与网易查重 -> 并行一题一子agent质量闭环 -> SQLite/Excel/Word/网页一次生成 -> 完整性验证`

## 任务模式边界

- “今日选题”“每日选题”“整体重做”属于每日生产任务，严格执行上述完整链路。
- 网站“临时任务”，或用户点名主体并要求“写一版”“直接写”“加入报送题”，属于临时定向写题。它是编辑下达的写作任务，不是重新测试该题能否通过每日全量筛选。
- 临时定向写题不运行固定十二源采集、DeepSeek全量审核、100条原始池、全批验证或测试。只围绕指定主体和事件定向核验一手资料、权威报道及必要背景。
- 临时定向写题仍须保证事实准确、口径可比并绑定至少1条可直接引用的可信核心来源。官方原文优先但不是硬门槛；官网打不开、动态渲染、跳转失败或PDF解析失败只能记录为核验限制，不得据此自动撤题。
- 用户明确要求写题时必须产出至少1条可用选题。事实确实无法核实时应让任务失败并简要说明缺口，不得生成包含“0条报送”“本批材料没有达到标准”或“本次没有主要信源”的空Word冒充完成。
- 临时题固定设置`directed_assignment: true`，以`submitted`状态使用`topic_ops.py ingest --directed --actor website-adhoc`合并到当天`delivery/topic-ledger.sqlite`，保留当天原有题目和搜索审计；随后重建当天Excel、Word和网页，使其出现在前端当天“报送题”中。临时定向题同样遵守Word边界：资讯-小稿件只进前端，不生成Word、不进入写稿闭环；只有资讯-中深度/深度资讯与深度稿件生成Word，且当天两类合计最多10篇。仅当本次题目为资讯-中深度/深度资讯或深度稿件时，使用`generate_report.py --directed`在`adhoc/<job_id>/`另存本次题目的Word；定向Word直接从日期行进入题目，不显示完成状态、实际结果或空结果文案。
- 除非用户明确要求，临时定向写题不运行测试，也不在交付说明中汇报测试或验证过程。

## 运行原则

- 把采集、审核、编辑判断和文件生成分开。确定性阶段只运行固定脚本。
- 原始池只包含界面新闻、澎湃新闻、虎嗅、36氪、腾讯新闻、同花顺财经、新京报财经、第一财经、每日经济新闻、凤凰财经、央视财经和新浪财经。不得加入IT之家或其他平台，不使用Web Search扩充原始池。Web Search只在高潜候选形成后用于定位一手资料、权威原创报道和必要的交叉验证来源。
- 采集阶段不调用大语言模型，不按关键词、行业或标题删除新闻；只做时间过滤、字段规范化和URL去重。
- DeepSeek逐条宽口径语义审核时同步输出归组字段，Python按主体、事件和报告期归并`include`资料组；DeepSeek再使用与原agent相同的价值门槛并发生成组级`promote/drop`预分流，不做最终报送和写作。agent不得预筛或改写逐条`include/exclude`结论。
- `drop`只允许明确、高置信硬门槛；任何不确定、材料可能互补或C类可能成立的组一律`promote`。agent只在内部复核`promote`候选组，不逐条复核`drop`；DeepSeek预分流和Agent未报送结论都不进入前端或交付结构。
- Word、Excel、SQLite、验证和网页由确定性脚本生成。0条也必须生成完整台账和Word。资讯-小稿件只进前端，不生成Word、不进入写稿闭环；Word只收录资讯-中深度/深度资讯与深度稿件，且这两类报送题合计最多10篇，选入即为硬性上限。报送题确定后必须一次性并行启动一题一子agent：有几条进入Word的报送题（资讯-中深度/深度资讯与深度稿件）就同时提交几个独立子agent，不得逐题串行等待。每个写作子agent必须明确选择自定义agent `luna_worker`（`agent_type`或自定义agent名称为`luna_worker`），从`~/.codex/agents/luna-worker.toml`加载`gpt-5.6-luna`与`model_reasoning_effort="max"`；不得用未指定类型的默认worker替代。每个`luna_worker`只处理一题，独立完成最终判断、写作、Codex复审和两轮DeepSeek对话；主agent通常只负责并发分发、完整性检查、结构化合并和确定性文件生成。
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

## 2. 固定十二源采集

唯一生产入口：

```bash
RUN_DATE=YYYY-MM-DD
RUN_DIR="outputs/$RUN_DATE"
python scripts/collect_named_sources.py \
  --search-date "$RUN_DATE" \
  --output-dir "$RUN_DIR"
```

固定来源和窗口：

- 十二个来源全部使用搜索日及前2个自然日，共3天。
- 覆盖采集器内已定义的快讯、精选、原创、财经、消费、汽车、AI、科技等频道。
- 十二源并发结束后再统一按窗口过滤和规范化URL去重。
- 每个来源分别记录状态、耗时、返回量、窗口内数量、最早日期和`complete/limited/incomplete`覆盖状态。
- 十二个来源都必须实际执行并留痕；原始去重池至少100条。
- `limited`或`incomplete`只表示该来源覆盖受限或部分接口失败，必须如实记录为采集警告，但不得阻断DeepSeek、后续筛选、质量闭环或交付，也不得为此重采或换源。只有来源完全未执行、采集产物缺失或损坏、原始去重池不足100条等无法满足下游输入条件时才停止。

产物固定为`source-tests.json`、`source-tests.html`和`raw-materials.json`。禁止在运行时新增来源、改写采集器或生成日期专用采集脚本。

## 3. DeepSeek逐条语义审核

```bash
sh scripts/run_deepseek_review.sh \
  --input "$RUN_DIR/raw-materials.json" \
  --output "$RUN_DIR/deepseek-material-reviews.json" \
  --audit "$RUN_DIR/deepseek-review-audit.json" \
  --batch-size 15 \
  --concurrency 1000 \
  --timeout 120 \
  --retries 3
```

语义审核最多开放1000个并发批次；出现限流或连接写超时时按原批次重试并从检查点恢复，只有模型返回结构校验失败时才允许拆分批次。

DeepSeek直接阅读标题、摘要、作者、来源和页面信息。每条资料唯一输出：

- `include`或`exclude`
- 所属行业
- 实际来源
- 渠道类型
- S/A/B/C/D信源等级
- 明确涉及且处于叙事中心的公司或品牌标准名称数组（无明确主体时为空）
- `subject`、`event_type`、`event_key`和`report_period`归组字段（无法确定报告期时为`unspecified`）
- 具体判断理由

DeepSeek审核是宽口径材料筛选，不是最终报送裁决。只要资料明确涉及消费领域企业或品牌，且存在可核验的经营动作、数字变化、消费者影响、同行对比或事实反差，就优先`include`；不得因为事件不够重大、分析深度暂时不足、企业知名度待编辑判断或已有历史报道而过早`exclude`。知名度、小众企业淘汰和最终数量由agent在编辑阶段判断。

按原始`result_id`全集检查漏审、重复和陌生ID；失败批次只重试对应批次或从检查点恢复。语义合格池至少100条，并满足`references/channel-priority.md`的来源配额，才进入编辑阶段。DeepSeek不可用时停止生产任务；不得用关键词规则或临时agent审核替代。

DeepSeek审核文件同时输出公司统计。网站“热点排行”按本日、自然周或自然月读取所有`include`记录，只使用DeepSeek返回的公司数组，跨日按原始`result_id`去重；不得从标题、摘要或关键词规则补猜公司。

## 4. DeepSeek并发归组与价值预分流

语义审核通过后，必须运行固定归组与预分流脚本，不得由agent串行逐条生成去向：

```bash
sh scripts/run_deepseek_editorial_groups.sh \
  --raw-input "$RUN_DIR/raw-materials.json" \
  --review-input "$RUN_DIR/deepseek-material-reviews.json" \
  --groups-output "$RUN_DIR/deepseek-editorial-groups.json" \
  --grouping-audit "$RUN_DIR/deepseek-editorial-grouping-audit.json" \
  --dispositions-output "$RUN_DIR/deepseek-editorial-dispositions.json" \
  --disposition-audit "$RUN_DIR/deepseek-editorial-disposition-audit.json" \
  --topic-samples "${TOPIC_SAMPLES:-}" \
  --grouping-batch-size 15 \
  --decision-batch-size 6 \
  --concurrency 30 \
  --timeout 180 \
  --retries 3
```

第一次逐条审核同时输出`subject`、`event_type`、`event_key`和`report_period`；Python据此生成稳定`candidate_group_id`，把同主体、同事件、同报告期的跨来源资料归为一组。此阶段不再发起第二次逐条DeepSeek请求。随后将原Agent规则文件原文实际放入DeepSeek组级判断上下文；组级默认并发30，连接超时只重试原批次并从检查点继续，禁止用`--no-resume`反复重做已成功批次。

每个组综合全部资料执行原价值门槛和A/B/C/D分流：

- 不生成没有明确具体企业或品牌作为核心主体的纯政策、宏观或行业泛论选题；政策只能作为具体企业事件的背景、原因或影响依据。
- 每日正式选题以消费领域为主，报送主体必须是全国性知名企业、大众熟知品牌或拥有广泛消费者认知的平台。地方性、小众、专业圈层内才知名或公众认知很弱的企业，即使材料完整也不得进入报送题；不得用小众企业凑数量。是否知名应综合品牌消费者覆盖、全国渠道或用户规模、行业地位和持续公共关注判断，不以是否上市作为唯一标准。
- 对知名或大众熟知主体，优先保留具有明确同行对比、同一企业前后变化、经营目标与结果背离、规模与利润分化、宣传口径与可核事实反差或消费者体验与企业经营矛盾的材料。反差必须可证实，不得靠猜测制造。
- 外国企业选题必须以其中国区业务为主线，至少有中国市场经营、产品、渠道、供应链、监管、消费者或财务影响中的具体事实；只有全球总部动态且无法证明与中国区业务有关时不得报送。

- `A_company`：形成企业经营主线。
- `B_industry_case`：能够由多案例形成行业问题。
- `C_newsflash`：事实明确、时效强，适合资讯小稿。
- `D_drop`：价值或证据不足，保留记录但不生成正文。

`drop`只允许`no_concrete_subject`、`outside_consumer_scope`、`foreign_without_china_link`、`local_or_niche_subject`、`pure_macro_or_policy`、`no_substantive_consequence`、`insufficient_verifiable_facts`、`direct_veto`或`non_news_content`之一，并且`confidence=high`；模型不确定、组内资料可能互补、主体边界不清或C类可能成立时必须`promote`。不得因已有报道、三日内无新增事实、官网打不开、S级原文不足或只能做C类而`drop`。

DeepSeek逐条预分流记录固定包含`result_id`、`decision=promote|drop`、具体`reason`、`story_route`、`candidate_group_id`、`subject`、`event_type`、`event_key`、`report_period`、`hard_gate`、`confidence`、空`topic_id`、`evaluated_by`和`evaluated_at`。全部DeepSeek `include`必须恰有一条预分流记录，但该文件只作后端审计，不组装进`candidates.json`、SQLite或前端。只有agent最终确认报送的组，才由确定性脚本生成Agent确认的`promote`交付记录并回填`topic_id`。

A/B类按证据和研究需求选择资讯中深度或深度稿件（两类合计最多选入10篇并生成Word）；C类固定为资讯小稿，只进前端、不生成Word、不进入写稿闭环。不得为凑题升级类别。

## 5. Agent只复核promote并形成高潜候选

agent只读取`deepseek-editorial-dispositions.json`中的`promote`组，不逐条复核或重写`drop`。对全部`promote`组在内部逐组执行原Agent价值判断，综合组内资料重新确认主体知名度、消费范围、A/B/C路由、候选价值、补证和查重；不得在找到少数题后提前停止。未报送、淘汰和重复判断不创建topic对象、不写`agent-topics.json`、不进入SQLite或前端。只有最终确认`submitted`的题才创建完整结构并列出其`candidate_group_ids`；多个组可以归并到同一报送题。

每个候选整理为：

`公司或主体 + 最新事件 + 最强数字 + 唯一核心问题 + 暂定主判断`

其中“主体”必须落到可核验的具体企业或品牌，不得用政策、行业或宏观概念代替。外国企业的最新事件、最强数字和核心问题必须优先对应中国区业务，全球数据只能作为比较背景。

高潜候选只保留消费领域的全国性知名企业、大众熟知品牌或广泛使用的平台，并优先选择有可证实对比、反差或矛盾的题。完成全部`promote`组判断，不得在找到少数几题后提前停止；知名主体且事实可信、具备清晰新闻点或可证实张力的，原则上先进入高潜候选和补证，不因暂时只能做C类小稿而提前淘汰。

每个选题必须建立数据分析链条。先确认核心结论需要回答哪些问题：数字相对历史是改善还是恶化、相对同行处于什么水平、金额对公司是否重大、战略投入是否取得回报、经营改善是否得到利润和现金流支持、最坏情景能否承受、变化属于短期波动还是结构性趋势。只要核心结论依赖其中任一问题，就不得只引用单期、孤立或公告披露数据。

在`最新数据 -> 历史趋势 -> 同行参照 -> 原因拆解 -> 财务影响 -> 风险情景`六个环节中至少形成四个，并写入`selection_gate.data_chain`。缺少关键数据时必须在`data_gaps`和`interview_questions`中列明，不得直接给出确定性结论。详细结构见`references/research-material-requirements.md`。

只保留能服务唯一主线的材料，并标记为：

- `result`：证明事件和异常结果。
- `explanation`：解释结果如何形成。
- `test`：检验解释是否持续或是否属于行业共性。

无法映射到以上用途的资料不进入最终来源池。正文结构由主线和证据链决定，不设置固定板块数、矛盾数或提纲数。

## 6. 候选定向补证

高潜候选形成后，才按公司、证券代码和事件定向检索公司公告、财报、监管与法院文件、正式回应、权威媒体原创报道和专业数据。允许使用Web Search、站内搜索或公开接口定位来源；搜索结果页和摘要只能作为线索，不能单独支撑核心事实。

- 每个最终选题至少绑定1条近3日、可直接引用的可信核心来源，S/A/B级均可，由编辑结合来源责任、独立采写、原始材料引用和交叉验证判断。
- 近3日用于限定本次采集或可引用报道的时间窗口，不要求事件相较历史报道必须出现新的事实增量。不得以“以前报道过但三天内没有新增量”作为单独淘汰理由；是否重复只按同主体、同事件、同核心事实的网易实际同题判断。
- 官方原文和一手文件优先，但不是选题成立的硬门槛；无法打开官方落地页时，继续使用可访问的官方PDF、正式发布渠道、权威媒体原创采访或多源交叉验证。
- 不设置S级资料数量配额，不因官方页面访问或解析失败自动把选题降级、撤稿或改为`needs_verification`。
- 候选补证不计入原始新闻池100条门槛。
- 保存标题、URL、发布时间、抓取时间、关键句和支持事实；默认不下载截图、HTML、TXT或PDF副本。

## 7. 网易查重与排序

查重顺序：

1. SQLite历史指纹。
2. 同公司、同事件和标准关键词相似度。
3. 网易财经和网易号外。
4. 可访问的公众号后台；无权限时标记`not_checked`。

100分制只用于已通过价值门槛的候选排序，不得挽救不成立的选题。

## 8. 选出至少2题

- 每日正式任务最终报送至少2条，整体不设数量上限；资讯-中深度/深度资讯与深度稿件两类合计最多选入10篇（硬性上限），资讯-小稿件数量不受限但只进前端、不生成Word、不进入写稿闭环。
- “至少2条”是下限，不是建议数量。必须完整评估全部知名或大众熟知消费企业候选，凡事实可靠、核心来源达标且有明确新闻点或可证实对比、反差、矛盾的均可报送；资讯小稿不得为了控制篇数而压缩，中深度/深度超过10篇时按价值排序只选入前10。
- 正式报送前逐题确认主体知名度和消费领域相关性；不知名、小众或只在专业圈层有认知的企业一律不得进入`submitted/approved`，应记录为`rejected`，且不得用其补足最低题数。
- 初次筛选不足2条时，继续从已完成语义审核的材料中评估高潜候选并补充可信证据，直至形成至少2条；不得通过放宽事实准确性、可信来源或内容质量标准硬凑。
- 经补证仍不足2条时继续完成SQLite、Excel、Word、网页和验证，并在交付结果中提示实际题数与具体缺口；不得降低事实或信源标准硬凑。
- 消费汽车、消费电子和大众科技平台属于正常范围；纯工业、企业服务、专业技术公司不属于消费报送范围，也不得机械补数量。
- Word只收录`submitted`或`approved`的资讯-中深度/深度资讯与深度稿件（合计最多10篇）；资讯-小稿件只进前端，不生成Word。
- 候选、淘汰、重复和报送状态全部进入SQLite和Excel。
- 每个高潜候选都必须在本轮重新判断，不得只复核用户点名题或只改状态发生变化的题。`submitted/approved`写清本轮入选依据；`rejected/duplicate`必须写入本题专属的`rejection_reason`，明确缺少哪项价值、事实、证据或增量，以及为什么不足以作为C类快讯报送。
- 不得仅因“以前有报道”“三天内没有新增量”或“只能做C类快讯”淘汰知名消费企业题。已有报道只触发查重，不自动否决；未构成网易实际同题且当前报道本身有明确新闻点时，继续判断并可报送。
- “历史SQLite及网易公开检索未发现同事实匹配”表示查重通过，不是淘汰理由；“公众号后台未授权”只能记录查重限制，也不是淘汰理由。官网打不开、官方落地页核验失败、S级原文不足或S级数量不足不得作为淘汰理由。题材相似也不是重复；只有同主体、同事件、同核心事实且没有足以覆盖旧题的新事实，才能标为`duplicate`并指明匹配的历史题。

## 9. 生成SQLite、Excel和闭环输入

agent只将最终确认报送的题写入`$DELIVERY/agent-topics.json`，每题状态为`submitted`并保留所采用的`candidate_group_ids`。再用确定性脚本从DeepSeek审计中只提取这些报送组的资料，生成Agent确认的`promote`记录并写入`$RUN_DIR/delivery/candidates.json`；未报送组不得进入该文件。字段遵守`references/ledger-schema.md`。沿用现有历史SQLite，不新建空白历史库。

```bash
DELIVERY="$RUN_DIR/delivery"
python scripts/assemble_delivery_input.py \
  --raw "$RUN_DIR/raw-materials.json" \
  --reviews "$RUN_DIR/deepseek-material-reviews.json" \
  --dispositions "$RUN_DIR/deepseek-editorial-dispositions.json" \
  --topics "$DELIVERY/agent-topics.json" \
  --output "$DELIVERY/candidates.json"
python scripts/topic_ops.py ingest \
  --require-grouped-editorial-dispositions \
  --db "$DELIVERY/topic-ledger.sqlite" \
  --input "$DELIVERY/candidates.json" \
  --output "$DELIVERY/processed-topics.json"
python scripts/topic_ops.py export \
  --db "$DELIVERY/topic-ledger.sqlite" \
  --output "$DELIVERY/ledger-export.json"
python scripts/build_workbook_fallback.py \
  --input "$DELIVERY/ledger-export.json" \
  --output "$DELIVERY/$RUN_DATE-topic-ledger.xlsx"
```

本阶段不得生成初始Word。资讯-小稿件只进前端，不进入写稿闭环；冻结的报送题manifest只包含进入Word的资讯-中深度/深度资讯与深度稿件（合计最多10篇）。完成一题一子agent闭环后，主agent才从合并后的最终`processed-topics.json`统一生成一次Word和匹配网页。

所有稿件使用正常正文结构，保证从最新触发、核心问题、关键证据到当前意义形成一条完整主线；结果、原因和检验只是可选的组织视角，不要求每题凑齐或按固定顺序展开。Word不使用脚注、尾注、上标或下标；事实段和写稿要点使用普通段落并以`- `开头；实际使用的信源统一列在文末，不显示内部信源等级。

网页必须与同一份`processed-topics.json`匹配，展示采集覆盖、DeepSeek审核完整性、候选去向、补证情况、最终状态及SQLite/Excel/Word下载入口，不得硬编码日期、数量或来源说明。

## 10. 生成后质量闭环

每日正式报送题清单确定后，只对进入Word的资讯-中深度/深度资讯与深度稿件执行逐题隔离的三段闭环；资讯-小稿件只进前端，不执行写稿闭环、不生成Word。范例固定使用`assets/editorial-exemplar.txt`，只学习写作水准、风格、格式、篇幅和段落密度，不作为事实信源。闭环前不得生成Word；每个子agent先产出本题结构化JSON或Markdown，全部完成并合并后只统一生成一次最终Word。

必须先冻结报送题manifest。manifest只包含进入Word的`submitted/approved`题目（资讯-中深度/深度资讯与深度稿件，合计最多10篇）；manifest中有`N`个题目，就必须在同一分发阶段一次性并行提交`N`个上下文隔离的`luna_worker`子agent，一题一agent；每次spawn都显式指定自定义agent名称或`agent_type=luna_worker`，并把`agent_type: luna_worker`写入manifest。自定义agent类型不得使用继承完整历史的fork；向每个任务直接传入本题ID、输入路径、独立输出目录和完成标准。不得处理完一题再启动下一题，也不得让一个子agent处理多题。每个`luna_worker`使用独立目录、独立上下文和独立审计文件，自行完成本题成立性复核、写作前定向研究、写作、DeepSeek初改、Codex范例复审及保留第一轮完整对话的DeepSeek终改。若并发槽小于N，仍须先提交全部N个任务，只允许由运行环境排队调度，主agent不得人为串行。子agent失败时先在该题原独立上下文内重试；再次失败时允许主agent接管本题做一次最终重试。只有两级重试仍失败才判整批失败。合并前除核对manifest题数、子agent数、目录数和终稿数外，还必须确认全部manifest项的`agent_type`均为`luna_worker`。

每个`luna_worker`在第一次写作前必须先读取`references/research-material-requirements.md`，自行定向搜索该企业最新及必要历史财报、公告、业绩说明会/投资者问答和可比行业资料。根据该企业的实际经营特点与行业商业逻辑，寻找有证据支持的数据背离、口径冲突或经营现象反差，从这些现象解构表层新闻，写出常规报道之外的增量，并继续追到可被证据解释的底层问题，如商业模式、单店/单客经济性、供应链、成本传导、渠道利益分配、经销商与品牌关系、库存压力、品牌定价权和现金流质量。新增事实必须保留可引用来源、原口径和`source_id`；不同主体、时期、指标或商业模式的数据不得硬比，不得为制造矛盾而曲解数据。未找到可证实矛盾时如实记录数据缺口，不得推测或虚构。定向研究仅补充本题，不计入每日原始新闻池，不重跑全批筛选。子agent将研究结果保存为本题`research-supplement.json`，合并进本题独立结构化输入后再启动DeepSeek初改；该输入冻结后，两轮DeepSeek与Codex复审均不得新增事实、数字或信源。

1. DeepSeek读取当前Word文本、每题结构化内容、对应信源及范例，先比较差距，再在现有版本上改写。每段不超过150字，段首用简洁、准确且贴合本段的短语总括，不设置字数或字符类型硬门槛；必须逐题重写`contradictions`，删除通用占位句和跨题重复矛盾；保证选题有一条完整主线，依照证据自然递进，不机械套用“结果、原因、检验”或固定板块数量，权威信源只服务主线。
   核心数据必须用极精简的`- 短结论：数据`罗列：每条只讲一个经营判断，只保留最少充分数据，优先合并同口径多年趋势、同比/绝对额、占比或同行参照，后接一句直接意义；删除背景铺垫、重复解释和无关数字，但不得删掉时间、主体、指标及可比口径。参照句式：`- 营收持续下滑：2023—2025年分别为A、B、C，同比分别变动X%、Y%，期间绝对金额缩水Z。`
   还必须按稿件形态与范例对应检查有效信息量，Word正文的信息量和数据密度原则上只能比对应范文多、不能明显更少：A/B类中深度或深度题对照宜家范例，C类小稿对照盒马、山姆、膳魔师范例。只把推进主线的已核事实、编辑测算和有明确核验对象的问题视为有效内容；标题、类型行、板块标题、提纲、信源或“待核/需说明”占位句不能用来制造内容充足的假象。不得设置固定条数、字符数或字数阈值，也不允许机械拆段凑数；应由DeepSeek和Codex结合题材复杂度、证据丰富度和对应范文判断是否明显偏薄。内容不足时在现有证据范围内补足，证据不足则回到报送判断，不得注水或虚构。
2. Codex读取DeepSeek初改结果和同一范例，逐题判断水准是否接近范例，输出完整、可执行的修改意见到`delivery/editorial-quality/codex-review.json`，不得直接跳过复审或只给笼统评价。
3. 将Codex意见作为新一轮用户消息接在DeepSeek第一轮完整对话之后。DeepSeek逐条标记问题是否存在；存在则改正，不存在则明确标记，不得丢弃前文另起一稿。该第二版直接作为最终稿，此后不得再把校验或新增意见发给DeepSeek形成第三版。

质量闭环只能修改标题、核心问题、主判断、主数字、`contradictions`、新闻触发、正文板块、提纲、内容增量和采访方向。允许从终稿删除未实际使用的信源，陌生或无效`source_id`由脚本丢弃，不因解释/检验信源数量机械打回；不得修改题目状态、选题结论、数字口径、保留信源的内容，不得新增事实信源或从范例复制事实，完整信源仍保留在原台账。第二版完成后必须把全部编辑字段（含`contradictions`）合并回完整`candidates.json`，重新入库并重建SQLite、Excel、Word和网页；不得只发布质量终稿Word而保留旧台账字段。保留初稿、两轮DeepSeek审计、Codex意见和终稿结构化JSON；第二版成功后不再调用DeepSeek。

命令和Codex复审JSON格式见`references/final-quality-loop.md`。整体重做和部分重做生成的Word必须执行同一质量闭环；部分重做可使用`--topic-id`只改本次重做题。临时定向写题固定使用`--topic-id <本次题目ID>`，审计目录放在`outputs/$RUN_DATE/adhoc/<job_id>/editorial-quality/`，只处理本次定向题；从DeepSeek第二版提取单题生成任务Word，再将同一终稿字段合并回当天正式Word，保持任务Word、每日Word及各自审计文件隔离。

## 11. 完整性验证与交付

```bash
python scripts/validate_outputs.py \
  --db "$DELIVERY/topic-ledger.sqlite" \
  --xlsx "$DELIVERY/$RUN_DATE-topic-ledger.xlsx" \
  --docx "$DELIVERY/$RUN_DATE-finance-topics.docx" \
  --web-dir "$RUN_DIR"
```

检查SQLite关系、十二源采集记录、原始池和审核ID全集、语义合格池、DeepSeek归组与组级预分流全集、全部drop高置信硬门槛、全部promote组的Agent候选关联、来源配额、可信核心来源、网易查重状态、Excel四张表、Word格式与引用（只含资讯-中深度/深度资讯与深度稿件且合计不超过10篇）、网页链接和交付文件一致性。来源`limited/incomplete`进入`warnings`而非`failures`，不影响`complete: true`。只有其他验证结果`complete: true`且`failures`为空，任务才算成功；生成了文件但存在其他验证失败时必须报告失败。

交付时报告搜索截止时间、各来源窗口、十二源数量、原始去重数、DeepSeek纳入/排除数、高潜候选数、补证情况、查重限制、最终题数、质量闭环状态、SQLite/Excel/Word/网页路径和验证结果。

## 12. 选题完成后的书写提纲

网站“书写提纲”只面向进入Word的资讯-中深度/深度资讯与深度稿件；资讯-小稿件只进前端、不生成Word，不参与书写提纲。网站“书写提纲”支持上传编辑人工修改后的`.docx`选题Word；有上传文件时必须优先完整读取，未上传时才使用当天最终选题Word。读取`references/writing-outline-prompt.md`、质量终稿结构化JSON、已审计信源和编辑在AI输入框中的补充要求；其中`writing-outline-prompt.md`内嵌的张小泉、绝味鸭脖两篇固定范文必须在第一次书写前完整进入Codex上下文，只学习写作逻辑、唯一主线、判断前置、数据取舍和因果递进，不得复制范文事实、数字或结论。结构化资料只用于事实核对，不得覆盖人工修改后的主线与取舍，也不得重跑采集、语义审核、筛选、入库或覆盖当天选题Word。

提纲任务继续采用两轮DeepSeek闭环：第一轮DeepSeek生成提纲初稿时，发送给DeepSeek的实际system/user上下文必须包含两篇固定范文全文及“只学习写作逻辑与主线、不得迁移事实”的边界，不得只传路径、标题、摘要或概括；Codex对照同一范文全文和提纲规则复审，再把复审意见接在第一轮完整对话后交给DeepSeek输出第二版并直接定稿，因此第二轮也必须保留两篇范文全文。不得调用第三轮。产物固定隔离在`outputs/$RUN_DATE/outlines/<job_id>/`，至少包含两轮审计、Codex意见、结构化终稿及`$RUN_DATE-writing-outlines.docx`。

## 13. 通过样本学习

网站将编辑确认的“直接通过”“修改后通过”“临时选题通过”持久保存到独立样本库。样本库必须提供“选题通过表”和“提纲通过表”两张独立表，两张表使用相同的三种通过方式和行内操作；修改后版本保留上传Word、提取正文、编辑说明和来源关联。只有启用样本进入学习文件，停用或删除后立即移除。

样本正文的唯一来源是Word产物，不得从前端台账字段重组，也不得用标题或关键词匹配内容。资讯-小稿件不生成Word，因此不作为选题样本来源。选题表按正式选题Word的分页和文档格式读取完整题目页段；提纲表只读取成功“书写提纲”流程新生成的Word，选题Word中的基础“提纲”或“写稿要点”不属于提纲样本。没有对应流程Word时不得保存；修改后通过还必须关联原Word并上传修改后的具体Word。

选题样本和提纲样本分别持久化：每日选题、整体重做、部分重做和临时写题只读取选题样本；书写提纲只读取提纲样本。只学习判断方式、结构、信息取舍和表达密度，不得把历史样本中的公司事实、数字或结论移植到新任务。

## Git与注册边界

- GitHub只保存可复用的Skill、references、固定脚本、生成器、网页生成器、测试、样例和部署清单。
- `outputs/`、SQLite、日志、API Key、日期专用脚本和其他运行产物只留本机。
- 修改Skill后运行`skill-creator`的`quick_validate.py`、仓库测试和便携包检查，再通过安装脚本同步到`${CODEX_HOME:-$HOME/.codex}/skills`。

跨电脑部署和密钥配置见`references/deployment.md`与`references/api-keys.md`。
