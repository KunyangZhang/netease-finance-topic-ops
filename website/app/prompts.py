"""发给 Codex 的提示词模板。模板中仅使用 {xxx} 占位符，不得引入其他花括号。"""

from pathlib import Path

from . import config

PER_TOPIC_WORD_LOOP = """Word只收录资讯-中深度/深度资讯与深度稿件，两类合计最多10篇；资讯-小稿件只进前端，不生成Word、不进入写稿闭环。Word质量闭环只对进入Word的资讯-中深度/深度资讯与深度稿件执行，必须采用“全部题并行、一题一子agent”模式：先冻结全部进入Word的submitted/approved报送题manifest（两类合计最多10篇，超出时按评分只保留前10）；manifest有N题就一次性并行提交N个独立子agent，一题一agent，不得逐题串行等待。每个子agent只处理自己的topic_id和独立目录，独立完成本题最终判断、结构化JSON或Markdown写作、DeepSeek初改、Codex范例复审、保留第一轮完整对话的DeepSeek终改；Codex复审也必须由该题子agent完成，主agent通常不得代写或代审。并发槽不足时只能由运行环境调度已经全部提交的任务。子agent失败时先在本题原独立上下文重试一次，仍失败则允许主agent接管本题做一次最终重试，两级重试均失败才判整批失败。主agent负责并发分发、核对manifest题数=子agent数=独立终稿数、确定性合并和交付生成；闭环前不生成初始Word，各题先产出结构化JSON或Markdown，全部合并后只统一生成一次最终Word（只含资讯-中深度/深度资讯与深度稿件，最多10篇），并据同一合并结果生成SQLite、Excel和网页；资讯小稿不参与该闭环，直接进入SQLite和前端展示。"""

PIPELINE_V2_OVERRIDE = """归组与重试强制新规则：第一次DeepSeek逐条语义审核必须同时输出subject、event_type、event_key和report_period；随后由Python确定性归组，不得为归组再次逐条调用DeepSeek。DeepSeek只对候选资料组执行原Agent规则的A/B/C/D及promote/drop判断，组级并发使用30；连接、超时、限流或余额类故障不得递归拆批，必须保留检查点并按原批恢复。任何旧段落中的“DeepSeek再次标准化归组”或“--no-resume”均作废。"""

T1_DAILY = """使用 $netease-finance-topic-ops 执行 {date} 的每日选题全流程：
强制交付边界：Agent须在内部完整复核全部DeepSeek promote组，但DeepSeek预分流及Agent淘汰、重复、未报送结论只留运行审计，不得创建rejected/duplicate topic，不得写入agent-topics.json、candidates.json、SQLite或前端。只有Agent最终确认submitted/approved的报送题才创建完整topic结构、保存candidate_group_ids并进入交付。此边界优先于下文任何旧的候选留痕表述；入库不得使用--require-editorial-dispositions，只使用--require-grouped-editorial-dispositions。
开始编辑判断和写作前，读取选题通过样本学习文件 `{topic_samples}`。只学习已通过样本的判断方式、结构、信息取舍和表达，严禁把样本中的公司事实、数字或结论移植到新选题；文件不存在或没有启用样本时继续执行固定规则。
只运行固定生产链：界面、澎湃、虎嗅、36氪、腾讯新闻、同花顺财经、新京报财经、第一财经、每日经济新闻、凤凰财经、央视财经和新浪财经确定性采集，不调用大语言模型采集且不扩展其他平台；十二源均实际执行后，单个来源标记limited或incomplete只记覆盖警告，不得阻断DeepSeek及后续交付，不得为此重采或换源；
然后执行DeepSeek逐条语义审核；审核采用宽口径，只要消费企业材料有可核验动作、数字、消费者影响、对比或反差就优先include，不得因已有历史报道或暂时只能做小稿过早exclude；随后必须运行scripts/run_deepseek_editorial_groups.sh，由DeepSeek并发标准化全部include的主体、事件和报告期，按同主体同事件同报告期归并候选资料组，再把原Agent实际使用的价值规则文件原文放入DeepSeek上下文，按资料组并发生成A/B/C/D及promote/drop。drop只允许明确、高置信硬门槛，不确定或C类可能成立时必须promote；Agent只复核promote组，不复核drop，逐题保存candidate_group_ids，再由assemble_delivery_input.py自动回填组内全部资料的topic_id；正式报送只选择消费领域的全国性知名企业、大众熟知品牌或广泛使用的平台，小众或公众认知很弱的企业一律不得进入报送题，也不得用于凑数量；优先选择有可证实对比、反差或矛盾的知名主体；不得输出没有具体企业或品牌主体的纯政策、宏观或行业泛论选题，外国企业必须以中国区业务事实和影响为主线，只有全球或海外动态而无中国区关联时不得报送；候选形成后才可使用Web Search定位一手资料、权威原创报道和交叉验证来源，不得扩展原始新闻池；官方原文优先但不是硬门槛，官网打不开或解析失败只能记录限制，不得自动撤题；再完成网易查重并选择至少2条，整体不设数量上限；资讯-中深度/深度资讯与深度稿件两类合计最多选入10篇并生成Word，资讯小稿只进前端、不生成Word、不进入写稿闭环；2条只是下限，必须完整评估全部promote候选，合格题均可报送，不得压缩到少数几条；以前有报道但三天内没有新增量不得单独淘汰；
按价值和证据将A/B类标为资讯中深度或深度稿件（两类合计最多选入10篇并生成Word），将C类标为资讯小稿（只进前端，不生成Word、不进入写稿闭环），D类不生成正文；
沿用现有topic-ledger.sqlite，先用assemble_delivery_input.py合并原始池、审核、DeepSeek组级去向和Agent候选，再使用topic_ops.py ingest --require-editorial-dispositions --require-grouped-editorial-dispositions入库并生成SQLite、Excel；资讯小稿不进入写稿闭环；冻结只包含资讯中深度/深度稿件的manifest（合计最多10篇）后执行 references/final-quality-loop.md 的DeepSeek初改、Codex范例复审和保留前文的DeepSeek终改；DeepSeek第二版直接定稿，不得再调用第三轮；将全部编辑字段合并回完整candidates.json并重新入库，统一生成一次只含中深度/深度稿件的Word（最多10篇）和网页，最后运行validate_outputs.py完整验证。
生产任务不得修改Skill、采集器、审核器、生成器或验证器；正式每日报送以至少2条为目标，继续评估和补证后仍不足2条时也必须完成全部交付物和验证，并提示实际题数与具体缺口。"""

T2_REDO_FULL = """对 {date} 的选题执行整体重做：
强制交付边界：Agent内部复核全部DeepSeek promote组；未报送、淘汰和重复结论只留运行审计，不创建topic、不入库、不进前端。只有Agent最终确认submitted/approved的题才创建完整结构并进入交付；入库不得使用--require-editorial-dispositions。此边界优先于下文旧表述。
开始重做前读取选题通过样本学习文件 `{topic_samples}`，只学习判断方式、结构、取舍和表达，不复制样本事实。
1) 将 topic-ledger.sqlite 中 {date} 所有非 published 题目的状态经 decisions 表留痕（原因"整体重做"，actor=website-redo）后置为 expired；
2) 使用 $netease-finance-topic-ops 按固定十二源采集、DeepSeek宽口径审核、DeepSeek主体/事件/报告期归组、DeepSeek组级价值预分流、Agent只复核promote候选、候选补证和网易查重的唯一流程重新执行；组级判断必须嵌入原Agent规则文件全文，drop只允许高置信硬门槛，不确定时必须promote，Agent不得复核drop；Agent逐题保存candidate_group_ids，由assemble_delivery_input.py自动回填逐条topic_id，并使用topic_ops.py ingest --require-editorial-dispositions --require-grouped-editorial-dispositions入库；正式报送只选择消费领域全国性知名企业、大众熟知品牌或广泛使用的平台，小众企业不得报送或凑数量，并优先选择具有可证实对比、反差或矛盾的知名主体；不得输出没有具体企业或品牌主体的纯政策、宏观或行业泛论选题，外国企业必须以中国区业务事实和影响为主线；Web Search只用于候选后补证和查重，不得扩展原始新闻池；官方页面访问失败不得自动撤题；以前有报道但三天内没有新增量不得单独淘汰；
3) 最终报送至少2条且整体不设上限，2条只是下限；资讯-中深度/深度资讯与深度稿件两类合计最多选入10篇并生成Word，资讯小稿只进前端、不生成Word、不进入写稿闭环；必须完整评估全部知名消费企业候选，事实和信源可靠且有明确新闻点或可证实张力的均可报送，不得压缩到少数几条；不足2条时继续评估和补证，但不得用小众企业硬凑；补证后仍不足也要重新生成当天SQLite、Excel和初始Word并提示缺口，严格执行references/final-quality-loop.md的DeepSeek初改、Codex范例复审、保留前文的DeepSeek终改；DeepSeek第二版直接定稿，不得生成第三版，再生成正式Word和匹配网页，并通过validate_outputs.py完整验证。
用户补充要求：{user_instruction}"""

T3_REDO_EDITORIAL = """使用 $netease-finance-topic-ops 对 {date} 执行“编辑判断与选题Word重做”。这是编辑阶段重做，不是整体重做，必须实际执行文件操作和命令，不能只给计划、说明或总结后退出。
强制交付边界：Agent内部复核全部DeepSeek promote组；未报送、淘汰和重复结论只留运行审计，不创建topic、不入库、不进前端。只有Agent最终确认submitted/approved的题才创建完整结构并进入交付；入库不得使用--require-editorial-dispositions。此边界优先于下文旧表述。

固定边界：
1) 直接复用 outputs/{date}/raw-materials.json、deepseek-material-reviews.json 和现有审核审计；禁止重新采集固定十二源，禁止重新调用DeepSeek逐条语义审核，禁止改写这三类上游产物。若上游文件缺失或结构不完整，任务应失败并指出缺口。
2) 使用scripts/run_deepseek_editorial_groups.sh --no-resume从DeepSeek归组和组级价值预分流开始重做：并发标准化全部include的主体、事件和报告期，按同主体同事件同报告期归组，再把原Agent实际使用的价值规则文件原文放入DeepSeek上下文执行A/B/C/D及promote/drop。drop只允许明确、高置信硬门槛，不确定或C类可能成立时必须promote。Agent只复核全部promote组，不复核drop；每个promote组必须通过候选的candidate_group_ids关联一个候选题，包括最终rejected/duplicate候选。正式报送只选择消费领域的全国性知名企业、大众熟知品牌或广泛使用的平台。不得输出没有具体企业或品牌主体的纯政策、宏观或行业泛论选题；外国企业必须以中国区业务事实和影响为主线。
3) 官方原文优先但不是硬门槛，S/A/B级可信来源均可；官网打不开或解析失败只能记录限制，不得自动撤题。Web Search仅用于候选后的补证和查重，不得扩展原始新闻池。
4) 必须逐题重新判断全部promote候选，不得只重审用户点名题，也不得把状态未变化视为已经复核。重新判断当天哪些题正式报送，至少2条且整体不设上限；资讯-中深度/深度资讯与深度稿件两类合计最多选入10篇并生成Word，资讯小稿只进前端、不生成Word、不进入写稿闭环；全部合格的知名消费企业题均可报送，不得压缩到少数几条。题材相似不能自动淘汰，只有网易已经发布同主体、同事件、同核心事实的实际同题才能判duplicate；以前有报道但三天内没有新增量不得作为单独淘汰理由。每个未报送题都必须写入本题专属rejection_reason；官网打不开、官方落地页失败或S级资料不足不得作为淘汰理由。
5) Agent先生成带candidate_group_ids的agent-topics.json，再使用assemble_delivery_input.py确定性回填全部promote资料的topic_id；任何未处理promote组必须让组装失败。使用topic_ops.py ingest --require-editorial-dispositions --require-grouped-editorial-dispositions --actor website-redo-editorial重新入库。生成SQLite和Excel，闭环前不得生成Word；随后执行两轮DeepSeek和一次Codex质量闭环，DeepSeek第二版直接定稿，再统一生成Word和网页。
6) 将第二版的标题、核心问题、主判断、正文板块、contradictions等全部编辑字段回写完整candidates.json，再次入库并重建SQLite、Excel、正式Word和网页。不得只改Word，也不得让旧contradictions留在台账、Excel或网页。
7) 最后实际运行validate_outputs.py。只有同时满足以下条件才可结束：candidates.json、SQLite、Excel、正式Word和网页均在本任务中完成更新；通用或跨题重复contradictions为0；raw-materials.json和deepseek-material-reviews.json保持不变。正式报送不足2条只记录实际题数与缺口告警，不得据此让任务失败。若验证器唯一失败来自本任务开始前已经存在的固定源incomplete/limited等上游覆盖状态，应将其记录为继承的上游警告，不得补采、改写上游或据此判定编辑阶段重做失败；其他失败必须继续修复或明确失败。严禁把“准备执行”当作完成。

开始前读取选题通过样本学习文件 `{topic_samples}`，只学习判断方式、结构、取舍和表达，不复制样本事实。用户补充要求：{user_instruction}"""

T4_REDO_PARTIAL = """仅重做 topic-ledger.sqlite 中这些选题：{topic_id_list}。
开始重做前读取选题通过样本学习文件 `{topic_samples}`，只学习判断方式、结构、取舍和表达，不复制样本事实。
只使用当天固定十二源审计池，围绕各题公司与事件补充可信来源并重新拆解与评分，更新原topics记录（状态、评分、可证实张力、信源）；S/A/B级可直接引用来源均可支撑核心事实，不要求官方落地页必须打开，
全部变更经 decisions 表留痕（actor=website-redo），不得修改未列出的题目。
完成后重新判断稿件形态：资讯小稿只进前端、不生成Word、不进入写稿闭环；资讯-中深度/深度资讯与深度稿件两类合计最多10篇并生成Word。生成 {date} 的SQLite、Excel；只对进入Word的中深度/深度稿件严格执行references/final-quality-loop.md的DeepSeek初改、Codex范例复审、保留前文的DeepSeek终改；DeepSeek第二版直接定稿，不得生成第三版，再生成正式Word和匹配网页，并通过validate_outputs.py完整验证。
用户补充要求：{user_instruction}"""

T5_ADHOC = """使用 $netease-finance-topic-ops 的“临时定向写题”模式完成：{user_instruction}
开始写题前读取选题通过样本学习文件 `{topic_samples}`，只学习判断方式、结构、取舍和表达，不复制样本事实。
这是编辑明确下达的写题任务，不是每日全量选题测试：不要运行固定十二源采集、DeepSeek审核、全批价值筛选、完整性验证或任何测试；不要因为官方文件早于三日窗口、官网打不开或页面解析失败而拒绝写题。定向核验与题目直接相关的一手资料、权威原创报道和必要背景，事实不够时继续补证。
用户要求“写一版”“直接写”或同义表达时，必须形成至少1条可用选题，不得生成“0条报送”“本批材料没有达到标准”“本次没有主要信源”等空结果文案。稿件内容仍遵守 references/ 的事实、数据口径、标题、正文结构和信源规范。

交付与入库固定执行：
1) 先读取 outputs/{date}/delivery/candidates.json；保留其中 run、searches、raw_materials、material_reviews、candidate_audit 和既有 topics，把本次定向题追加或按 topic_id 更新，状态设为 submitted，discovered_date 设为 {date}，并设置 `directed_assignment: true`。不得删除当天原有选题或搜索审计。
2) 将合并后的完整 candidates.json 写回当天 delivery 目录，并执行 `python scripts/topic_ops.py ingest --directed --actor website-adhoc --db outputs/{date}/delivery/topic-ledger.sqlite --input outputs/{date}/delivery/candidates.json --output outputs/{date}/delivery/processed-topics.json`。
3) 基于合并后的 processed-topics.json 生成当天 Excel；资讯小稿只进前端、不生成Word、不进入写稿闭环。仅当本次定向题为资讯-中深度/深度资讯或深度稿件（且当天两类合计不超过10篇）时，才按references/final-quality-loop.md对本次定向题依次执行DeepSeek初改、Codex范例复审、保留第一轮前文的DeepSeek终改：质量目录必须使用 `outputs/{date}/adhoc/{job_id}/editorial-quality/`，两次refine_topics_with_deepseek.py调用都必须传入 `--topic-id <本次topic_id>`，只改本次题；Codex只复审一次，DeepSeek第二版直接定稿，之后不得再次调用DeepSeek。质量改写不属于全量DeepSeek语义审核，不得改变题目状态。闭环完成后将本次第二版含contradictions的写作字段合并回完整candidates.json，重新入库并重建当天SQLite/Excel/Word和网页，使本题立即出现在前端当天“报送题”中；沿用当天现有 SQLite，不得新建空白历史库。
4) 仅当本次题目为资讯-中深度/深度资讯或深度稿件时，从本次第二版终稿JSON提取本次题目形成单题JSON，并执行 `python scripts/generate_report.py --directed --input <单题JSON> --output outputs/{date}/adhoc/{job_id}/{date}-finance-topics.docx`。该Word直接从日期行进入题目，不显示“完成状态”“实际结果”或任何空结果文案；本任务Word、当天正式Word和两套质量审计不得相互覆盖。资讯小稿不生成Word，只出现在前端当天“报送题”中。
5) 最终只简要报告题目已写入当天报送题；资讯小稿只报告前端展示，中深度/深度稿件另报告 Word 路径，不汇报测试、验证过程或空结果状态。"""

T6_WRITING_OUTLINE = """使用 $netease-finance-topic-ops 为 {date} 已完成的报送选题书写正式文章提纲。
开始书写前读取提纲通过样本学习文件 `{outline_samples}`，只学习已通过提纲的主线组织、判断标签、数据取舍和语言密度，不复制样本事实。文件不存在或没有启用样本时继续执行固定提纲规则。

这是“选题 Word 完成后的书写提纲”任务，不是重新选题、写新闻成稿、资料摘要、研究报告或调查问题清单。本次选题 Word 输入为 `{source_word}`，即修改后或未修改的最终选题。如果该路径位于任务的 `input/` 目录，它就是编辑上传的人工修改版，必须优先且完整读取，不得再用服务器原版覆盖人工修改；没有上传文件时才读取当天最终选题 Word。结构化JSON和已审计信源只用于核对事实边界、数字口径和来源，不得抹掉人工修改后的标题、主线、取舍或表达。不得重新运行十二源采集、DeepSeek语义审核、选题筛选、入库、Excel生成或当天正式Word覆盖。

在第一次书写任何提纲前，完整读取并严格执行 `references/writing-outline-prompt.md`，包括其中内嵌的张小泉、绝味鸭脖两篇固定范文全文；只学习写作逻辑、唯一主线、判断前置、数据取舍和因果递进，禁止复制范文事实、数字或结论。不得只读取或传递范文标题、摘要、路径或概括。写作水准同时参照 `assets/editorial-exemplar.txt`。用户在AI输入框中的补充要求为：{user_instruction}

以下完整提纲规则及固定范文已经实际嵌入本次提示词。第一次书写、第一轮DeepSeek和保留完整前文的第二轮DeepSeek都必须携带全文：

<writing-outline-rules>
{outline_rules}
</writing-outline-rules>

质量闭环固定执行且不得改变：
1) 创建独立目录 `outputs/{date}/outlines/{job_id}/`，保存输入快照和审计文件；完整提取 `{source_word}` 的正文，并读取相关结构化内容和已审计信源进行事实核对。
2) DeepSeek初改（第一轮DeepSeek）：把完整选题材料、提纲规则、用户补充要求，以及`references/writing-outline-prompt.md`内嵌的两篇固定范文全文实际放入发送给DeepSeek的system/user上下文，不得只传路径、标题、摘要或概括；明确范文只供学习写作逻辑和主线，禁止迁移任何事实、数字或结论。要求逐题输出完整提纲初稿；保存包含范文全文的完整对话与响应到 `deepseek-first-pass.json`。不得补造事实、数字、同行比较或行业趋势。
3) Codex范例复审：逐题对照提纲规则、两篇固定范文全文和第一轮结果，检查唯一主线、因果递进、判断标签、数字证据、口径边界、去重、标题导语、专家位置及行业升华准入条件；将具体可执行意见保存为 `codex-review.json`。不得跳过复审。
4) DeepSeek终改（第二轮DeepSeek）：必须保留第一轮完整system/user/assistant前文，其中包含两篇固定范文全文；把Codex意见作为新的user消息继续同一对话，逐条判断意见是否成立，成立则修改，不成立则标记，输出完整第二版。保存 `deepseek-final-pass.json`。第二版直接定稿，此后不得第三次调用DeepSeek。
5) 将每个报送选题的第二版按“标题、导语、提纲”生成一个合并Word：`outputs/{date}/outlines/{job_id}/{date}-writing-outlines.docx`。Word只呈现可交编辑审核的正式提纲，不写分析过程、自检结果、模型对话、内部信源等级或虚构的待核数据；不同选题清晰分页。另保存结构化终稿 `final-writing-outlines.json`。
6) 最后确定性核验：每题均有标题、两段以内导语和递进提纲；每条以4至12字明确判断标签加冒号开头；数字与原选题材料一致；诉请金额、会计损失、金融负债和现金流出未混淆；行业升华只在材料满足准入条件时出现。失败则让任务失败并报告具体缺口，不得用空Word冒充完成。

完成后只简要报告提纲题数、两轮DeepSeek闭环完成状态及提纲Word路径。"""

_TEMPLATE_NAMES = {
    "scheduled": "T1 · 每日选题（定时）",
    "manual": "T1 · 每日选题（手动）",
    "redo_full": "T2 · 整体重做",
    "redo_editorial": "T3 · 重做编辑判断与选题Word",
    "redo_partial": "T4 · 部分重做",
    "adhoc": "T5 · 临时任务",
    "writing_outline": "T6 · 书写提纲",
}

VALID_TYPES = set(_TEMPLATE_NAMES)


def render(job_type: str, biz_date: str, instruction: str = "",
           topic_ids=None, ingest: bool = True, job_id: str = "",
           source_word: str = "", topic_samples: str = "",
           outline_samples: str = ""):
    """渲染提示词，返回 (模板名, 提示词文本)。"""
    if job_type not in VALID_TYPES:
        raise ValueError(f"未知任务类型: {job_type}")
    instruction = (instruction or "").strip()
    if job_type in ("scheduled", "manual"):
        text = T1_DAILY.format(date=biz_date, topic_samples=topic_samples or "（无启用样本）")
    elif job_type == "redo_full":
        text = T2_REDO_FULL.format(date=biz_date, user_instruction=instruction or "（无）", topic_samples=topic_samples or "（无启用样本）")
    elif job_type == "redo_editorial":
        text = T3_REDO_EDITORIAL.format(
            date=biz_date,
            user_instruction=instruction or "（无）",
            topic_samples=topic_samples or "（无启用样本）",
        )
    elif job_type == "redo_partial":
        ids = ", ".join(topic_ids or [])
        if not ids:
            raise ValueError("部分重做必须提供 topic_id 列表")
        text = T4_REDO_PARTIAL.format(date=biz_date, topic_id_list=ids,
                                      user_instruction=instruction or "（无）",
                                      topic_samples=topic_samples or "（无启用样本）")
    elif job_type == "adhoc":
        text = T5_ADHOC.format(
            date=biz_date,
            user_instruction=instruction or "（未填写具体指令）",
            job_id=job_id or "adhoc",
            topic_samples=topic_samples or "（无启用样本）",
        )
    else:
        outline_rules_path = Path(config.repo_path()) / "references" / "writing-outline-prompt.md"
        if not outline_rules_path.is_file():
            raise ValueError(f"提纲规则文件不存在: {outline_rules_path}")
        outline_rules = outline_rules_path.read_text(encoding="utf-8").strip()
        text = T6_WRITING_OUTLINE.format(
            date=biz_date,
            user_instruction=instruction or "（无额外要求，按固定提纲标准执行）",
            job_id=job_id or "outline",
            source_word=source_word or f"outputs/{biz_date}/delivery/{biz_date}-finance-topics.docx",
            outline_samples=outline_samples or "（无启用样本）",
            outline_rules=outline_rules,
        )
    if job_type != "writing_outline":
        text = PIPELINE_V2_OVERRIDE + "\n\n" + text
        text = text.replace("生成SQLite、Excel和初始Word到outputs/", "生成SQLite、Excel和结构化闭环输入到outputs/")
        text = text.replace("重新生成当天SQLite、Excel和初始Word", "重新生成当天SQLite、Excel和结构化闭环输入")
        text = text.replace("生成SQLite、Excel和闭环前初始Word", "生成SQLite、Excel和结构化闭环输入")
        text = text.replace("的SQLite、Excel和初始Word", "的SQLite、Excel和结构化闭环输入")
        text = text.replace("生成当天 Excel 和初始Word", "生成当天 Excel 和结构化闭环输入")
        text = text.replace("将初始Word、对应信源", "将本题结构化内容、对应信源")
        text = text + "\n\n" + PER_TOPIC_WORD_LOOP
    return _TEMPLATE_NAMES[job_type], text
