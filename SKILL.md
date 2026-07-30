---
name: netease-finance-topic-ops
description: 运行网易财经消费行业每日选题固定生产链：无模型并发采集界面、澎湃、虎嗅、36氪、金错刀和腾讯新闻，使用 DeepSeek 逐条语义审核，再由 agent 完成价值分流、高潜候选、S级补证、网易查重和0至4题决策，最后生成并验证 SQLite、Excel、Word 和网页。用于今日选题、财经选题、快讯/深度选题、选题台账、Word报送、网页交付、历史查重或部署该流程。
---

# 网易财经选题运营

只运行这一条生产链，不扩源、不跳步、不在生产任务中修改脚本：

`固定六源全量采集 -> DeepSeek语义审核 -> A/B/C/D价值分流 -> 高潜候选 -> S级补证 -> 网易查重 -> 选出0至4题 -> SQLite/Excel/Word -> 完整性验证 -> 网页匹配`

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

agent读取全部`include`结果，先执行价值门槛，再决定稿件形态：

- `A_company`：形成企业经营主线。
- `B_industry_case`：能够由多案例形成行业问题。
- `C_newsflash`：事实明确、时效强，适合资讯小稿。
- `D_drop`：价值或证据不足，保留记录但不生成正文。

A/B类按证据和研究需求选择资讯中深度或深度稿件；C类固定为资讯小稿。不得为凑题升级类别。

## 5. 高潜候选

每个候选整理为：

`公司或主体 + 最新事件 + 最强数字 + 唯一核心问题 + 暂定主判断`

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

旧题只有出现实质新增事实时才能再次报送。100分制只用于已通过价值门槛的候选排序，不得挽救不成立的选题。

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

## 10. 完整性验证与交付

```bash
python scripts/validate_outputs.py \
  --db "$DELIVERY/topic-ledger.sqlite" \
  --xlsx "$DELIVERY/$RUN_DATE-topic-ledger.xlsx" \
  --docx "$DELIVERY/$RUN_DATE-finance-topics.docx" \
  --web-dir "$RUN_DIR"
```

检查SQLite关系、六源采集记录、原始池和审核ID全集、语义合格池、来源配额、S级证据、网易查重状态、Excel四张表、Word格式与引用、网页链接和交付文件一致性。只有验证结果`complete: true`且`failures`为空，任务才算成功；生成了文件但验证失败时必须报告失败。

交付时报告搜索截止时间、各来源窗口、六源数量、原始去重数、DeepSeek纳入/排除数、高潜候选数、S级补证数、查重限制、最终题数、SQLite/Excel/Word/网页路径和验证结果。

## Git与注册边界

- GitHub只保存可复用的Skill、references、固定脚本、生成器、网页生成器、测试、样例和部署清单。
- `outputs/`、SQLite、日志、API Key、日期专用脚本和其他运行产物只留本机。
- 修改Skill后运行`skill-creator`的`quick_validate.py`、仓库测试和便携包检查，再通过安装脚本同步到`${CODEX_HOME:-$HOME/.codex}/skills`。

跨电脑部署和密钥配置见`references/deployment.md`与`references/api-keys.md`。
