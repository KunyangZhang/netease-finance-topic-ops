# 选题编辑台（topic-ops-site）

网易财经选题运营的持久化网站：每日 06:00（Asia/Shanghai）自动调用 Codex 执行选题流水线，
网页查看当天候选题 / 被 pass 的题、下载 Word/Excel/SQLite、在线只读预览台账，
并通过「选题指令单」（AI 输入框 + 整体重做 / 重做编辑判断与选题 Word / 部分重做 / 临时任务 / 书写提纲）指挥 Codex。
书写提纲支持上传编辑人工修改后的 `.docx`，上传版优先于服务器上的原始选题 Word。
独立“通过样本库”保存直接通过、修改后通过和临时选题通过的选题或提纲；样本可启停、查看、下载和删除，并按选题/提纲类别分别进入未来任务提示词。

> 依据《网易财经选题网站-建站提示词(优化版).md》实现。
> 前端为手写「选题编辑台」设计系统（纸墨底色 + 朱砂/黛蓝/瓦灰三状态色 + 宋体报头 +
> 方形印章 + SVG 评分环 + 落选红笔批注 + 终端风日志），无任何 UI 框架皮肤。
当前部署已连接 `/root/netease-finance-topic-ops` 的真实台账与交付文件，使用 systemd 常驻在3002端口，并通过HTTP Basic Auth保护任务和配置接口。

## 目录结构

```
topic-ops-site/
├── run.py                  # 启动入口
├── config.yaml             # 全部可调项（仓库路径/codex 命令/cron/端口）
├── requirements.txt
├── app/
│   ├── main.py             # FastAPI 路由（页面 + API）
│   ├── config.py           # 配置加载/保存
│   ├── db.py               # 台账只读访问 + website.db（job_runs）
│   ├── prompts.py          # Codex 提示词模板
│   ├── codex_runner.py     # codex exec 子进程：队列 + 全局锁 + 重试 + 日志
│   ├── scheduler.py        # APScheduler 每日 06:00，jobstore 持久化
│   ├── templates/          # base / index / jobs / ledger / settings
│   └── static/css|js/      # tokens.css 设计令牌 + app.css + app.js
└── website-data/           # 运行后自动生成：website.db、apscheduler.sqlite、logs/
```

## 快速开始

```bash
pip install -r requirements.txt        # Python 3.11+
# 编辑 config.yaml：repo.path 指向选题仓库根目录（含 SKILL.md、scripts/、outputs/）
python run.py                          # 按 config.yaml 启动，当前为 http://0.0.0.0:3002
```

前置条件：服务器上 `codex` CLI 可用（`codex exec "<prompt>"` 非交互模式），
选题仓库已部署且技能 `$netease-finance-topic-ops` 可用。

## 部署建议

- 常驻：systemd unit（`ExecStart=/usr/bin/python3 run.py`，`Restart=always`）或 supervisor。
- 仅监听 `127.0.0.1`；如需外网访问请自行加反代与鉴权。
- 台账库与网站库都在文件中，备份 `website-data/` 与仓库的 `topic-ledger.sqlite` 即可。

## 当前修复与验证

- 看板联表读取 `article_class`、中文稿件分类、写稿周期和板块计划，并支持分类筛选。
- 产物接口递归查找 `outputs/<date>/delivery/`，优先下载正式命名的Word和Excel。
- FastAPI使用lifespan启动和关闭调度器；服务重启时会终结无法恢复的遗留排队或运行任务。
- 设置保存前验证日期、时区、端口和cron，配置使用原子写入。
- 部署通过 `TOPIC_OPS_USER` 和 `TOPIC_OPS_PASSWORD` 环境变量启用Basic Auth。
- `python -m unittest discover -s tests -v` 覆盖9项API和数据测试。
- `python tests/ui_smoke.py` 使用Chromium覆盖四个页面、分类筛选、指令预览、详情抽屉、台账、下载链接、日期导航及桌面/手机布局。

为避免覆盖当天正式台账，验收没有真正提交Codex写入任务；任务提示词预览、队列接口、命令存在性和调度器启动均已验证。
