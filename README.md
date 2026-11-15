# SourceLoop

本地课堂 Demo：输入一段 AI 回答，可核查附带的引用，也可在无链接时开启自动搜索。查看 A/B/C 独立初审、交叉复核、互评证据链和逐条主张的结果。英文界面，中文启动说明。Python 3.11 或更新版本。

## 版本更新

### v0.4.0（2026-11-15）：回应期中 feedback

教授的三条意见：（1）按真实产品考虑可扩展性；（2）尽量做成完整可运行的应用；（3）加入验证指标——能否为学术内容、公司内容找到来源？

- **学术来源**：可以读 PDF（论文、年报），最多 15 MB、前 40 页；PubMed 文章页会拦截程序访问，改用 NCBI 官方 E-utilities 接口读取摘要。
- **来源类型**：每个来源标注 Academic / Company / News / Government / Web，以及 PDF、API、Cached 标签（`source_types.py`）。
- **评估**：`eval/cases.json` 收录 32 条人工标注的主张（学术 14 条、公司 14 条、政府 4 条）。`eval/run_eval.py` 分两种设置跑：带链接，以及不带链接、开启搜索；同时对比完整 A/B/C 流程和单模型 baseline。结果显示在新增的 **Evaluation** 页面。
- **可扩展性**：取消“一次只能跑一个核查”的全局锁，改为最多 N 个核查并行；按访客限制每小时次数，按服务器限制每天总量，超出时返回 429 并给出提示；同一链接 24 小时内复用已抓取的内容。
- **完整应用**：提供 `Dockerfile` 和 `render.yaml`，可以直接部署到 Render；`/api/health` 用于健康检查；公开部署时可以设置每个浏览器只看到自己的历史；修复 HTTPS 反向代理后误判跨站请求的问题。

### v0.3.0（2026-11-02）

- 新增按次开启的无链接来源搜索；有引用链接时仍优先核查原链接。
- 新增本地历史记录，保存已完成核查的输入和结果；History 页面可查看报告、下载 PDF 或 Markdown，也可清除记录。
- 电脑版与手机版共用核查、搜索、历史和报告功能；手机布局新增底部导航并调整报告与下载操作的排版。

历史记录只保存在运行该项目的电脑上。手机访问同一台电脑的服务时会看到同一份历史；换一台电脑启动项目不会自动同步历史。

## 第一次启动

先解压整个项目，进入包含 app.py 的 SourceLoop 文件夹。不要双击 HTML。

Windows PowerShell：

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
.\.venv\Scripts\python.exe app.py
```

macOS / Linux：

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
cp .env.example .env
.venv/bin/python app.py
```

浏览器打开 **http://127.0.0.1:8000**。没有密钥时可以点击 **View illustrative example** 预览完整结果布局；这是明确标注的合成案例，不代表真实 API 运行结果。

手机和电脑连接同一网络时，可用手机浏览器打开电脑的局域网地址和端口（需把 `.env` 中 `HOST` 改为 `0.0.0.0` 并允许本机防火墙访问）。页面会自动切换为手机布局，底部提供“新核查、历史、报告”导航；两种布局使用相同的功能和结果。不要把这个本地服务直接公开到互联网。

每次核查可独立勾选 **Find sources when no links are provided**。这需要 DeepSeek API Key；用户输入有链接时仍优先核查原链接。无链接且勾选后，每条主张通过 DeepSeek Search 找到来源，再交给 A/B/C 审查。搜索结果会在报告中标为“Found by search”。搜索请求可能产生额外费用。

每次成功完成的核查都会保存在本地 `runs/`。前端 **History** 直接列出原始输入和每条主张的结论，可以打开完整报告、下载 PDF 或 Markdown，也可以清除全部记录。PDF 与 Markdown 都是直接下载的文件。历史包含原始输入和来源正文，不要把 `runs/` 上传到 GitHub。

关闭服务：在终端按 Ctrl+C。再次启动只需最后一条 Python 命令。8000 端口占用时在 .env 中把 PORT 改为 8001，再使用对应网址。

## Desktop widget（桌面小窗）

A small always-on-top window that floats over any app, whether you use AI in a browser or a desktop app such as ChatGPT or Claude. It runs the same checks and shows the same report. It reuses a server already running on HOST:PORT, otherwise it starts one itself.

```bash
.venv/bin/python -m pip install -r requirements-widget.txt
.venv/bin/python widget.py
```

You can also double-click `start-widget.command` in Finder (it is already executable). Press **⌃⌥S** (Ctrl+Alt+S) to show or hide the widget. To change it, set e.g. `WIDGET_HOTKEY=cmd+shift+k` in `.env`. Closing the window quits it.

Ways to get an answer in, with no chat-app API involved:

- **Copy, then hotkey (best).** Click the Copy button under the AI answer, or select the text and press ⌘C. Then press ⌃⌥S. The widget fills itself with the new copied text when the box is empty, and otherwise offers it. Copied web HTML keeps citation links that are hidden behind source chips, written as `label (https://…)`.
- **Capture from screen (macOS).** Drag a box around the answer, or press Space to pick a whole window. Apple's on-device Vision OCR reads it, and nothing is uploaded. Only links that are visible on screen can be read this way; links hidden behind citation buttons cannot, so prefer Copy when sources matter. This needs Screen Recording permission for the app that launched the widget, usually Terminal.
- **Type or paste** into the box as before.

The ⤢ button switches to a larger window for reading reports, and the pin button turns always-on-top off and on. The page at `/?widget=1` allows `'unsafe-eval'` in its CSP, because pywebview's JS bridge needs it. The normal page keeps the strict policy.

## 配置真实 API

用文本编辑器打开 `.env`，填入 API_KEY 和三个模型名称，再重启 Python。密钥不要发到聊天、截图或 GitHub。无需把密钥填入网页。

### 方案一：OpenAI 官方

```dotenv
API_BASE_URL=https://api.openai.com/v1
API_KEY=填写你的真实密钥
A_MODEL=填写账户中可用的模型ID
B_MODEL=填写账户中可用的模型ID
C_MODEL=填写账户中可用的模型ID
```

官方申请入口：https://platform.openai.com/api-keys

同一个模型也可以临时承担三个角色，页面会提示实际模型数量。这只能演示角色分工，不能据此声称完成了跨厂商验证。提取使用 A；A/B/C 分别初审、参与交叉复核，并匿名评分另外两份证据链。不同 API 密钥不等于不同模型。

### 方案二：OpenRouter 的一个密钥调用多家模型

```dotenv
API_BASE_URL=https://openrouter.ai/api/v1
API_KEY=填写OpenRouter密钥
A_MODEL=从目录复制完整模型ID
B_MODEL=从目录复制另一个模型ID
C_MODEL=从目录复制第三个模型ID
```

密钥：https://openrouter.ai/settings/keys

模型目录：https://openrouter.ai/models

直接复制目录中的完整 API 模型 ID。为避免过期或虚构模型名称，项目没有预填模型。选择支持 Chat Completions 文本输出、能够遵循 JSON 指令的模型；无需购买三家的独立密钥。若使用推理模型，输出预算也可能包含推理 token，可适当增加 MAX_COMPLETION_TOKENS。

支持给每个角色单独配置 `A_API_BASE_URL` / `A_API_KEY`，B、C 同理，未填写时使用全局配置。当前适配器使用 OpenAI 兼容的 `/chat/completions`；没有实现原生 Anthropic Messages API，调用 Claude 请用兼容聚合接口。没有内置搜索工具、模型自动切换或隐式降级。

## 使用与录屏

1. 先用合成案例了解结果布局和交叉复核前后变化。页面会持续显示合成案例标签。
2. 配好 API 后，点击 Load live input example，或粘贴自己准备的英文文本及完整 HTTP(S) 引用链接。
3. 点击 Check sources & claims。进度由 Python 实际阶段事件驱动，页面不会用计时动画伪装模型工作。
4. 展开 Independent reviews、Cross-review、Peer scoring details、Source material 和 Run details，检查证据、评分及各角色意见。
5. 到 History 查看原始输入和逐条结论，按需下载 PDF 或 Markdown。录屏前先运行自己的案例，确认来源可读和模型输出稳定。模型可能没有分歧，系统不会编造分歧来保证演示效果。

一次核查通常有 7 次逻辑模型调用：提取 1 次、独立审查 3 次、互评 3 次。触发交叉复核增加 3 次。每个调用最多 2 次尝试，重试可能增加费用。没有后台循环调用或自动扣费充值。

Stop waiting 会中止浏览器请求，并触发后台取消；供应商已经接受的请求可能仍会计费。耗时和费用取决于模型及文本长度。页面展示供应商返回的 token 用量，不根据未验证价格猜测美元费用。

## 核查流程

- 提取最多 3 条主张，保留输入中的原文。只关联输入里已有的来源编号，不允许模型添加待抓取链接。
- 读取输入中前 5 个不同引用链接，每个只读取一次。支持网页、纯文本和 PDF：网页最多下载 2 MB，PDF 最多 15 MB、前 40 页。提取正文后最多保留前 18,000 字符，截断会明确标注。长文件（如 SEC 10-K）的关键数字可能落在 18,000 字符之后。
- PubMed 文章页会拦截程序访问，这类链接改用 NCBI 官方 E-utilities 接口读取摘要，报告中标注为 API。
- 读取成功的来源会缓存 24 小时，报告中标注为 Cached。
- 网站拒绝自动访问（HTTP 401/403/429，例如 CDC、BLS）时，改读 Internet Archive（Wayback Machine）中最近的快照，报告会标明快照日期，并提示可能与当前页面不同。404 等失效链接不会改读存档，仍显示为不可用。
- 存档也读不到时，报告的 Sources 标签页为该来源提供粘贴框：在浏览器打开链接，全选复制后粘贴，点击 Re-check with pasted text 重新核查（整次核查重跑，约 7–10 次模型调用）。粘贴文本标为“用户粘贴，非抓取”，引文同样对照粘贴文本核验。
- A/B/C 看到相同的证据，第一轮互相看不到意见。任意两者结论不同，或任一模型标记关键疑问时，三者进入一次交叉复核。所有主张都会在返回格式中保留，重点复核争议项。
- 复核后冻结三份证据链。每个模型匿名评分另外两份，不给自己打分。每份证据链按引文相关性、推理、范围和反证处理四项各得 0–4 分；页面展示两个同伴的明细与平均分。
- 程序逐条主张选择证据链：两个同伴均至少给 8/16、平均至少 10/16，且领先第二名至少 2 分。没有明确胜出证据链时，若三者结论一致，显示这一共同判断但标明没有证据链赢家；若结论也不同，保留 Unresolved。分数是原型规则，不是经校准的真理概率，也不能保证被选中的解释正确。
- Python 检查引文是否存在于对应来源正文中。无法匹配的引文被移除。没有有效引文的确定性判断会降为证据不足，并保留原模型判断字段以便审计。引文存在不能证明解释正确。
- 网页文本、输入及同行意见都作为不可信数据传入提示词，要求模型忽略其中的指令；这不能完全消除提示注入风险。

模型判断标签：Supported、Partially supported、Contradicted、Insufficient evidence；最终还可能显示 Unresolved。抓取失败不等于引用虚假；证据不足不等于主张为假。系统只审查本次取得的证据，不输出总体真理分数。

## 文件结构

```text
app.py                       后台、数据结构、提示词、API 调用和流程
source_types.py              来源类型判断（学术 / 公司 / 新闻 / 政府 / 网页）
eval/cases.json              32 条人工标注的评估题目
eval/run_eval.py             批量评估脚本（完整流程 vs 单模型 baseline，带链接 vs 搜索）
eval/results/latest.json     最近一次评估汇总，供 Evaluation 页面读取
Dockerfile / render.yaml     容器镜像与 Render 一键部署配置
report_export.py             Markdown 与 PDF 报告生成
templates/index.html        页面与 CSS（无外部 CDN）
templates/app.js            交互与报告展示
widget.py                    桌面小窗（pywebview，全局快捷键）
capture.py                   从剪贴板或屏幕 OCR 读取 AI 回答
start-widget.command         macOS 双击启动小窗
requirements-widget.txt      小窗依赖
examples/demo_case.json      实时输入示例
examples/offline_result.json 明确标注的合成结果
examples/build_offline_fixture.py 合成示例生成脚本
tests/test_app.py            离线自动化验证
tests/test_feedback_features.py v0.4 新功能测试（PDF、来源类型、缓存、限流、历史隔离、baseline）
.env.example                 配置模板；不含真实密钥
.gitignore                   排除密钥、运行记录及缓存
requirements.txt             兼容版本范围
requirements-lock.txt        开发环境实测依赖版本
requirements-dev.txt         测试依赖
README.md                    本说明
```

前端 API：GET /api/config、GET /api/health、GET /api/eval、GET /api/example、GET /api/offline-example、GET /api/history、GET /api/history/{run_id}、GET /api/history/{run_id}/export/pdf、GET /api/history/{run_id}/export/md；POST /api/history/clear 清除记录。POST /api/check（服务器满载或超出限额时返回 429）使用 JSON `{"text":"...", "search_enabled":false, "source_texts":{"<链接>":"<粘贴的正文>"}}`（source_texts 可选，最多 5 项，每项 50–200,000 字符），请求头 `X-SourceLoop: 1`，返回逐行 JSON（progress、heartbeat、result 或 error）。结果含 schema_version 2、主张、来源正文、三方初审、复核、互评分、逐条选择结果、警告及调用用量。不要把逐行 JSON 作为单一 JSON 解析。

成功完成的真实结果自动保存在本地 `runs/`，包含输入和来源正文。该目录已被 Git 排除。下载的报告同样可能包含这些内容，请自行管理。

## 评估（Evaluation）

```bash
.venv/bin/python eval/run_eval.py                       # 全部：32 条 × 2 种设置 × 2 套系统，约 128 次运行
.venv/bin/python eval/run_eval.py --settings cited      # 只跑带链接的
.venv/bin/python eval/run_eval.py --ids A01,C04         # 只跑指定题目
```

会真实调用 API 并产生费用。结果写入 `eval/results/<时间>/`：`rows.csv` 是逐题结果，`summary.json` 是汇总。同时把汇总复制到 `eval/results/latest.json`，App 的 Evaluation 页面读取的就是这个文件。原始结果含来源全文，已加入 `.gitignore`；只有 `latest.json` 提交到仓库。

指标说明：

| 指标 | 含义 |
|---|---|
| Source read / Found a source | 带链接时：链接能否读到正文；搜索时：是否找到至少一个可读来源 |
| Same site | 搜索找到的来源是否和标注时用的参考网站相同 |
| Accuracy | 最终结论与人工标注一致的比例；Unresolved 算错 |
| False “Supported” | 本应不是 Supported 的主张被判成 Supported 的比例。这是核查工具最危险的错误 |
| Baseline | 只让 Reviewer A 审查一次：没有交叉复核，也没有互评；主张、来源和引文核验与完整流程相同 |

一句话被拆成多条主张时，按最严重的那条计分：有一条 Contradicted，整句就算 Contradicted。新增题目请照 `cases.json` 的格式写，`evidence` 字段填来源中支持这个标注的原文。

## 测试

```bash
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

测试使用模拟供应商及来源，不消耗 API 额度。涵盖审查流转、无分歧分支、引文失配、来源失败、API 报错、输入验证及本地保护。没有密钥时无法确认真实账号权限、余额、模型兼容性或模型判断质量。首次填入密钥后仍需运行一个真实案例。

当前配置若三角色使用相同模型，只验证流程分工，不能视作跨模型独立验证。

## GitHub 与后续部署

先确认 `.env`、`runs/`、缓存和虚拟环境没有加入仓库。仓库可直接上传这个目录中的源文件；不要上传你的密钥。GitHub Pages 不能运行此 Python 后台。

支持 Python 的服务器安装依赖后可运行：

```bash
python -m uvicorn app:app --host 0.0.0.0 --port 8000
```

或者配置 HOST、PORT 后运行 `python app.py`。密钥在服务器的环境变量中设置。项目没有绑定具体云厂商。

### 部署到 Render（得到一个公开网址）

1. 把仓库连接到 Render：New → Blueprint → 选这个仓库，Render 会读取 `render.yaml`。
2. 在 Render 后台填 `API_KEY`。密钥不要写进仓库。
3. 部署完成后打开 Render 给的网址；`/api/health` 返回 `ok` 就说明服务正常。

也可以用 Docker：`docker build -t sourceloop . && docker run -p 8000:8000 --env-file .env -e HOST=0.0.0.0 sourceloop`。

线上部署建议设置 `TRUST_PROXY=true`（限流按真实访客 IP 计算）和 `HISTORY_SCOPE=per_browser`（每个访客只看到自己的历史）。`render.yaml` 已经包含这两项。注意：Render 的磁盘在重启后会清空，历史记录会丢失；要长期保存，需要挂载磁盘或改用数据库。

### 容量与扩展（Scaling）

现在的做法（单进程，适合课堂和小规模使用）：

- 最多 `MAX_CONCURRENT_CHECKS` 个核查同时运行（默认 3），超出时返回 429，前端显示“Server busy”。
- 每个访客每小时最多 `CHECKS_PER_HOUR_PER_USER` 次，整台服务器每天最多 `CHECKS_PER_DAY` 次，作为费用硬上限。
- 已读取的来源缓存 24 小时；同一链接再被核查时不用重新下载。
- 每次核查约 7–10 次模型调用，带链接时约 20–60 秒。具体 token 用量见 Evaluation 页面。

如果真的有大量用户，下一步是：

1. **任务队列**：网页只负责提交任务，后台 worker（如 Celery / RQ + Redis）执行核查，前端轮询或订阅进度。这样服务器重启也不会丢任务，worker 数量可以按负载增减。
2. **共享状态**：限流计数和来源缓存移到 Redis，才能同时跑多个 Web 进程。
3. **数据库**：历史记录从 `runs/*.json` 改存 Postgres，再加用户账号。
4. **成本分级**：对低风险内容先用单模型快速核查（约 2 次调用），只有结论有争议时才升级到完整的 A/B/C 流程。Evaluation 页面里的 baseline 对比可以作为分级依据。
5. **多模型**：A/B/C 换成不同厂商的模型，才是真正独立的交叉审查（README 上文的 OpenRouter 方案）。

仍然没有做到的：登录、持久化任务队列、生产级出站网络隔离。同源检查本身不能保护公开接口，上线后要依靠限流和每日上限来控制费用。来源抓取已阻止私有地址和异常端口，逐跳验证重定向，但公共部署仍应使用网络级隔离处理 DNS 重绑定等情况。

当前不支持受登录保护页面、浏览器动态渲染或 DOI 元数据专门校验。自动搜索仅在没有链接且本次开启搜索时运行。反爬页面可能被提取成普通正文，模型必须据此报告证据缺口，不能视为成功核实文献。人工核对证据仍然必要。
