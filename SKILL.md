---
name: netease-finance-topic-ops
description: 自动完成网易财经消费行业每日选题运营，包括使用 Web Search、腾讯新闻CLI和指定媒体搜索至少100条按来源时间窗口去重的资料，以S级信源为核心核验事实，力争筛选至少4条成熟选题，完成网易同题查重、Excel与SQLite双台账留痕，并无条件生成末尾集中列明信息来源的Word报送文档；同时内置资讯子Skill和跨电脑部署工具。用于“今日选题”“财经选题搜索”“选题台账”“查重”“选题Word报送”“部署选题Skill”或复盘历史选题等任务。
---

# 网易财经选题运营

把每日选题视为一条可审计的数据流水线。所有候选均入库；聚合平台只提供线索，最终事实必须回到官方、公告、财报或权威媒体原文。

## 启动前

1. 读取 `references/editorial-rules.md`、`references/topic-selection-guidance.md`、`references/channel-priority.md` 和 `references/source-reliability.md`。形成高潜候选后、开始立项判断或撰写选题底稿前，必须完整读取 `references/editorial-working-prompt.md`，并将其作为选题 Word 的编辑工作提示词。
2. 涉及字段、状态或查重时，再读取 `references/ledger-schema.md`。
3. 先确认 Web Search 可用，并用它检索 `references/channel-priority.md` 中的指定站点，优先覆盖界面、澎湃新闻、金错刀、虎嗅、36氪、巨潮资讯网、同花顺、天眼查、裁判文书网、黑猫投诉、小红书和微博。Web Search 是检索手段，不等于信源等级；等级按实际落地页判定。内嵌资讯子 Skill 是补充渠道，不得作为开始搜索的前置条件，也不得替代指定主渠道和官方原文核验。
4. 需要调用内嵌子 Skill 时，再使用工作区依赖加载器取得 Python、Node.js 和可用的 `@oai/artifact-tool` 路径，并用加载器返回的 Python 执行 `scripts/ensure_ready.py --node-executable <node路径>`；取得工作区 `node_modules` 时追加 `--artifact-node-modules <node_modules路径>`。某个子 Skill 不可用时记录 `unavailable`，继续使用 Web Search、官方网站和其他可用渠道；不得把未执行的渠道写成已完成。
5. 首次部署、更换电脑或保障失败时，读取 `references/deployment.md` 和 `references/api-keys.md`。
6. 将当天工作目录设为用户指定目录；未指定时使用当前目录下 `outputs/YYYY-MM-DD/`。
7. 沿用已有 `topic-ledger.sqlite`，不得为新一天另建历史库。

## 每日流程

### 1. 建立搜索窗口

- 以上海时区搜索日为基准，界面新闻只采集搜索日当天及前1个自然日，共2个自然日；其他来源采集搜索日当天及此前2个自然日，共3个自然日。缺失发布时间、早于对应来源窗口或晚于搜索日的资料不计入搜索门槛，也不能作为最终选题信源。
- 聚焦食品、餐饮、酒水、饮料、美妆、日化、服装、医药、零售、汽车和科技；汽车与科技均为正式选题范围，不得视为补位题。
- 优先龙头、独角兽、国内企业及外企中国业务。
- 先列公司池和事件词，再按渠道优先级搜索；不得只搜宽泛的“财经新闻”。

### 2. 搜索并累计至少100条资料

严格按 `references/channel-priority.md` 执行。先用 Web Search、腾讯新闻CLI和指定媒体按公司、行业、事件词搜索新闻池。界面、澎湃新闻、虎嗅、36氪、金错刀和腾讯新闻CLI必须逐项执行并分别留痕。巨潮资讯网不参与原始新闻池堆量；待子agent筛出高潜候选后，再按候选公司、证券代码、事件和公告类型定向检索巨潮，补充公告、财报等S级原文。权威媒体负责热点跟进和交叉核验，商业科技媒体负责选题发现，数据公告平台负责候选补证，投诉和社交平台只提供线索与流量信号。

各站搜索可以并发执行以提高效率，但必须满足三个条件：每站单独记录查询、状态、耗时、返回数、对应时间窗口内原始数和错误；所有并发任务结束后再按各来源窗口做时效过滤和URL去重；汇总门槛未通过前不得开始拆解、评分和选题。单站失败不得取消其他站任务，也不得把失败站记为已完成。

采集阶段禁止用行业关键词或标题规则删除资料。界面新闻持续分页到发布时间早于两天窗口，其他来源持续分页到早于三天窗口，把对应窗口内能取得标题、摘要、正文片段、作者、实际来源和URL的结果全部写入 `raw_materials`。澎湃同时抓财经频道、快讯时间线和精选频道；虎嗅至少抓商业消费、金融财经、医疗、健康频道，并保留接口返回的 `is_original` 与来源标签；36氪同时抓最新、推荐、创投、财经、汽车、AI、科技、项目推荐、专精特新、创新、企服、消费、城市、职场、企业号、红人、其他17个资讯频道及快讯；腾讯新闻除CLI主题检索外还抓财经频道公开信息流和热问频道公开榜单。关键词只用于扩展查询、公司名归一化和查重，不能决定资料是否入池。每个来源记录时间窗口、抓取批次、是否越过时间边界、最早抓取时间和覆盖完整性；算法流、榜单或其他无法证明全量覆盖的检索型来源必须标为 `limited`。

原始池去重后，优先使用配置好的 DeepSeek Flash 批量并发语义审核；运行 `scripts/run_deepseek_review.sh`，由包装器从进程环境或本机配置目录加载 `DEEPSEEK_API_KEY` 后调用 `scripts/review_with_deepseek.py`。不得把密钥写入命令参数、仓库、产物或日志。未配置该API时，才按 `result_id` 稳定排序并拆成互不重叠的批次，启动多个语义筛选子agent并行审核。两种方式均须遵守 `references/semantic-screening.md`，每个审核任务只接收原始资料，不接收关键词命中、主agent预判或其他分片结论。审核器逐条判断是否属于目标消费行业、标记实际来源、渠道类别、S至D等级和理由。主agent不得预筛或直接改写审阅结论；发现漏审或字段错误时只重试对应批次。

这5个子 Skill 的可迁移源码位于 `assets/bundled-skills/`。正常运行时调用安装到 Codex skills 目录中的同名 Skill；缺失时可按部署说明补齐，但不得因此停止 Web Search 和官方源搜索。

每次查询必须记录：查询词、渠道、执行时间、耗时、返回条数、对应来源时间窗口内原始条数和错误。`raw_materials` 按规范化URL去重后至少100条，且每条都必须有且只有一条审核记录。合并分片时以原始池ID全集为基准，校验无漏项、无重复、无陌生ID，并记录每个分片的审核器、起止时间、耗时、输入数、输出数和修正次数。判断为 `include` 的语义合格池也必须至少100条并包含 Web Search 或腾讯新闻CLI结果，才能开始拆解、评分和选题。合格池还必须满足：界面与澎湃新闻合计至少15条且每站至少3条；虎嗅、36氪和金错刀合计至少20条；上述五个媒体合计至少35条；任一实际来源平台不得贡献过半。六个新闻来源均须实际查询，即使某站当日为0条也要保留查询与错误记录。巨潮定向补证结果不计入原始新闻池100条门槛。任一原始资料漏审、审阅字段不全或原始池门槛未达标时继续搜索或退回对应分片，不得提前进入选题。

### 3. 回溯原始证据

- 每个最终候选必须绑定至少1个三天窗口内的S级来源；S级来源负责支撑事件成立、关键数字和核心结论。A级和B级来源只用于交叉验证、背景和补充，不得替代S级门槛。子agent形成高潜候选后，必须按候选公司和事件定向查询巨潮、交易所、监管或公司官网补证。
- 高潜候选全部完成定向补证后，候选证据池按规范化URL去重的S级资料必须至少20条。该门槛在候选形成后、最终提交前检查，不要求原始新闻池预先具备20条S级资料，也不把补证资料计入原始新闻池100条门槛。
- 对数字、日期、公司表述和监管结论逐项核验。
- 保存原文标题、URL、发布时间、抓取时间、关键句及其支持的事实。
- 按 `references/topic-selection-guidance.md` 将最终候选的网页截图、正文 TXT 和 `metadata.json` 保存到 `evidence/<topic_id>/<source_id>/`；承担核心事实的来源归档失败时保持 `needs_verification`。
- 黑猫投诉、小红书、微博、热榜和聚合摘要不得作为事实证据，只能形成线索或流量信号；采用其线索时，必须由三天内的 S 级原文或界面、澎湃新闻等权威媒体独立跟进确认。

### 4. 拆解选题

把候选整理为：`公司 + 最新事件 + 最强数字 + 唯一核心问题 + 统摄判断`。严格使用 `references/editorial-working-prompt.md` 完成立项预审、材料分层、最强数字排序和口径核验，再按“结果、原因、检验”组织2至3个递进矛盾。`references/topic-selection-guidance.md` 继续约束过题共性、热度题和失败题。不得并列堆放互不相关的方向，不得广告化，也不得为了负面而硬黑。

### 5. 评分与否决

按100分制评分：时效20、企业主体15、事件强度15、矛盾20、流量10、延展性10、证据10。先执行否决项，再比较总分。

以下任一项直接淘汰：网易财经或网易号外已发完全同题；核心事实无法核实；超过时效且无新增事实；纯广告；硬黑或明显失衡。对仅有短时热搜、没有主流媒体或责任主体跟进、企业认知度和行业代表性均弱、绝对及相对金额均小、没有企业正式回应且无法独立核实的候选，按 `references/topic-selection-guidance.md` 淘汰或保持待核验。

### 6. 历史查重

1. 先查 SQLite 的精确指纹。
2. 再查同公司、同事件类型和标准关键词的相似度。
3. 再人工搜索网易财经、网易号外和公众号后台；无法访问的渠道标记 `not_checked`，不得假定通过。
4. 旧题出现实质新增事实时，填写“新增事实”和“人工覆盖理由”。

使用：

```powershell
python scripts/topic_ops.py ingest --db topic-ledger.sqlite --input candidates.json --output normalized.json
```

### 7. 选出报送题

- 每日必须提交至少4条状态为 `submitted` 或 `approved` 的成熟选题。
- Word只收录状态为 `submitted` 或 `approved` 的最终题。
- 候选、淘汰、驳回、重复和已发布题仍全部保留在 SQLite 与Excel中。
- 若不足4题，扩大公司池、事件词、Web Search 查询和S级站点覆盖并继续搜索；仍不足时明确说明覆盖渠道、缺口和原因，禁止用低质量题凑数。无论最终有几条成功选题，都继续生成Word，并在Word中标明未达标原因。

### 8. 生成双台账与Word

按 `references/topic-selection-guidance.md` 记录网易财经、APP、PC、微博及APP/WWW分享、回流、跟帖；未取得的字段留空并标记不可用，不得填0。先导出统一JSON：

```powershell
python scripts/topic_ops.py export --db topic-ledger.sqlite --output ledger-export.json
```

再生成Excel。运行前在当天工作目录建立指向加载器所给 `node_modules` 的目录联接：

```powershell
node scripts/build_workbook.mjs --input ledger-export.json --output 每日选题台账.xlsx
```

工作区没有 `@oai/artifact-tool` 时，使用已纳入便携依赖的确定性回退生成器，不得从未知 npm 源安装同名包：

```bash
python scripts/build_workbook_fallback.py --input ledger-export.json --output 每日选题台账.xlsx
```

生成B版Word：

```powershell
python scripts/generate_report.py --input normalized.json --output 每日财经选题.docx
```

Word严格执行 `references/editorial-working-prompt.md`：使用“月.日选题”日期行、24至40字的结论式标题、2至3段新闻触发、2至3个按“结果、原因、检验”递进的核心矛盾、必要的行业延伸和可执行提纲。每个事实段统一写成`- 短结论：对应数据`，提纲条目同样以`- `开头，不使用Word原生圆点项目符号。正文不使用脚注、尾注、上标或下标，所有实际来源在文末“主要信源”去重列出。不得添加封面、目录、表格包装、图片或彩色装饰。即使搜索资料不足100条、成功选题不足4条或没有成功选题，也必须生成Word并写明实际结果与未达标原因。

### 9. 验证与交付

```powershell
python scripts/validate_outputs.py --db topic-ledger.sqlite --xlsx 每日选题台账.xlsx --docx 每日财经选题.docx
```

必须检查：SQLite记录与关系完整性、按来源时间窗口去重的资料数、Web Search或腾讯新闻CLI覆盖、候选补证后的S级来源门槛、Excel四张工作表及公式错误、DOCX在任何结果下均存在、正文不含脚注、尾注、上标或下标、事实段和提纲使用普通段落且以`- `开头、文末存在“主要信源”、每个事实段符合`- 短结论：对应数据`，并完成 `references/editorial-working-prompt.md` 的静默自检。遵从用户要求，不进行图片渲染检查。

交付时报告：搜索截止时间、各来源窗口、去重资料总数、Web Search与腾讯新闻CLI资料数、候选补证S级资料数、覆盖渠道、最终题数、淘汰与重复数量、未核验项、SQLite/Excel/Word路径及验证结果。不得把未执行的搜索或验证写成已完成。

## 跨电脑部署

便携包包含父 Skill、5个资讯子 Skill、依赖锁定文件、安装脚本和预检脚本。部署步骤与支持边界见 `references/deployment.md`；全部密钥名称、获取地址和配置方式见 `references/api-keys.md`。

- Windows：运行 `powershell -ExecutionPolicy Bypass -File scripts/install-portable.ps1`；在 Codex 中优先用 `-PythonExecutable` 指向工作区依赖加载器返回的 Python。
- macOS/Linux：运行 `sh scripts/install-portable.sh`。
- 安装完成后重启 Codex，加载工作区依赖，并运行 `scripts/ensure_ready.py`；该脚本补全可修复组件并调用严格预检。
- 不复制任何真实密钥、账号、Cookie、CLI凭据或本机缓存。
- `@oai/artifact-tool`、Codex文档运行时和工作区依赖加载器由 Codex Desktop 提供，便携包只检测，不从第三方安装。
