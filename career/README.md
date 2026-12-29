---
module: career
---

# 求职执行系统

`career-ops` 将公开岗位、已审核的候选人事实、岗位版材料和求职反馈接入同一条状态链。它帮助判断为什么值得投、还有哪些未知、该展示哪些已有证据；材料审阅、人工批准和实际发送分别记录。当前没有自动发送、海投、账号 Cookie 或 HR 消息监听。

本目录是 `context-resume` 的求职流程模块，使用项目根目录的一份 Git。统一导航、公开与个人资料边界见 [项目入口](../README.md)；操作命令可以从本模块目录运行。

## 安装与开始

需要 Python 3.10+。岗位采集、匹配和状态存储使用标准库；PDF 生成使用 ReportLab，PDF 文本检查使用 pypdf。PyMuPDF 可选，用于图片预览，也可替代 pypdf 做文本检查。

在项目目录运行：

```powershell
python -m pip install -r requirements.txt
python -m career_ops --help
python -m career_ops status
```

Windows 也可以使用项目根的 `scripts/career-ops.cmd`；它调用当前环境的 `python`。测试环境使用 `python -m pip install -r requirements-dev.txt`，再从项目根运行 `python -m pytest -q`。测试临时目录和缓存都在项目内部。

## 候选人事实与个人资料

默认读取同一项目的 `../self/career-profile.json`；公开下载不包含本人事实。`examples/career-profile.json`、`examples/evidence.md` 和 `examples/baseline.md` 是合成示例，不是任何人的真实履历。可以先检查示例：

```powershell
python -m career_ops --candidate examples/career-profile.json --db private/demo.sqlite3 status
```

真正生成材料前，要配置自己的 `career-profile-v1` 文件，填写本人真实事实、已审原句与必要条件。每条事实必须有证据文件、定位和 SHA-256；基线也必须绑定原始简历与哈希。校验见 `career_ops/candidate.py`。证据变化后须重新审核，不能直接更新哈希掩盖内容变化。

事实库在同一项目的 `self/` 中维护。在忽略的 `private/local-config.json` 中配置外部证据工作区 `workspace_root` 和 `candidate_profile`；相对路径以本模块目录为基准。明确授权的证据范围必须覆盖事实文件及证据文件，例如：

```json
{
  "workspace_root": "..",
  "candidate_profile": "../self/career-profile.json"
}
```

`CAREER_WORKSPACE_ROOT` 和 `CAREER_OPS_CANDIDATE` 可分别覆盖这两个配置。命令的 `--candidate` 可选择具体事实文件，`status` 会显示实际采用的事实入口。事实源由本人维护，本项目只读，不按 JD 新增经历或升级熟练度。

真实 JD、原响应、SQLite、投递包、简历预览、联系人和回复全部保存在本模块忽略的 `private/`。这些资料需要单独备份，GitHub 源码不能恢复个人台账。网页 Project Brain MCP 通过唯一来源 `context-resume` 读取授权范围，具体排除项见项目根说明。

投递包与采集回执的文件字段保存为 `private/...`，以本模块目录为基准；通过 `career_ops.config.private_path` 解析，拒绝越界。审阅页链接相对于页面位置。事实主张审计的 `identity_source.path` 以项目根为基准；事实证据使用账本声明的来源路径和哈希。

## 从岗位到审阅材料

### BOSS 交流与已审事实

`communication-evidence --request-stdin` 为首次自荐和 HR 后续回复提供可用于求职沟通的已审事实目录。`purpose` 为 `initial` 时，输出另外包含 `public_introduction`，用于首轮的公共自我介绍。它核对学校、专业、学历、毕业届别、线下实习地点、每周投入和持续时间，从已审固定来源按原句读取。`ready` 返回单段 `text` 和本次 `facts` 中可核对的 `fact_ids`。缺项时返回 `missing` 及待补事项，正文为空。`purpose` 为 `followup` 时沿用原事实目录。

本机在 `career/private/local-config.json` 的 `initial_public_introduction` 中设定 `profile_id`、已确认 `fields`、`support_fact_ids` 和已审固定来源 `fact.source`。`fields` 使用 `education`、`graduation`、`onsite_location`、`weekly_days`、`duration`。来源通过 `path`、`sha256` 和二级标题 `locator` 定位唯一原句，须核对本人表述后再变更。公共信息只适用于该本机配置的候选人文件和 `profile_id`，示例与其他显式候选人资料各自核对。此设定也独立于常规简历材料的候选人摘要。

`boss-review-register --record-stdin` 由插件调用，将公司、岗位、联系人、JD、已观察到的交流和复盘写入本模块私有库。使用 `python -m career_ops boss-review --company "公司名"` 可查看该公司的各次交流，`python -m career_ops show 岗位编号` 可查看对应岗位。登记交流不会自动新增个人履历事实。

默认接口只给出文字事实。能校验作品链接的客户端可明确传 `--with-public-artifacts`，每个网址须对应已审核、获准公开且随本次选择的事实。只有招聘方索要或接受作品时才将链接写进消息。作品网址不会替代简历附件回执。

### 历史自荐的素材核对

`outreach-evidence` 通过本地 CLI 输出一次 JD 的最小事实包，不打开 `Store`、联系人或投递库，不调用模型、网络或浏览器。Boss 以子进程调用本项目，不导入另一项目的运行时代码，也不复制本人资料库。

从项目根运行合成例：

```powershell
'职责：只读 MCP 工具集成。' | python -X utf8 -B -m career_ops --candidate career/examples/career-profile.json outreach-evidence --jd-stdin --max-facts 4
```

实际本人使用省略 `--candidate`，沿现有本机配置读取 `self/career-profile.json`。标准输入是 UTF-8 原始 JD，摘要不折叠空白；`--max-facts` 可为 1–6，默认 4。程序按已审能力别名与事实链接导航、优先已有主材料顺序，**不能视作任意 JD 的语义匹配或投递适合性判定**；最终选择须依据原句与岗位要求。没有相关项目返回 `no_match`，不填通用项目凑自荐。

成功输出 `schema_version: career-outreach-evidence-v1`，包含 `ready/no_match`、`profile_version/profile_sha256/jd_sha256`、少量 `facts`、`contribution_boundary`、相关 `matched_capabilities/gaps` 以及 `evidence_digest`。事实只有 ID、版本、项目名、已审原句、来源匿名标识与来源 SHA-256，不包含本人姓名联系方式、原文文件、来源路径或 locator；原句夹带这些内容时拒绝导出。缺少唯一已审角色边界时也拒绝使用项目。事实和边界不输出自由改写或新增 approved_variants。

`source_id` 是账本内来源路径 UTF-8 的 SHA-256，仅供本轮归属核对。`evidence_digest` 是成功对象去掉 `evidence_digest` 后的规范 JSON 摘要：`ensure_ascii=False`、`sort_keys=True`、`separators=(',', ':')`，再计算 UTF-8 SHA-256。消费者生成后及使用前用**同 JD、同数量上限**重新导出并比较摘要；本人源、事实版本、JD 或所选原句变化后不能沿用旧消息依据。消费者只接受本包 `fact_id` 和 `facts.text` 原句，有项目自荐时须带出已审贡献边界。它仍须核对岗位身份、整条消息长度和真实发送授权。

来源校验沿用完整账本与基线，未选中的坏源也会阻断，不绕过保护。失败只输出不含私人路径的错误码；定向复审与固定快照规则见 [审核入口](../self/reviews/REVIEW-PROTOCOL.md#长期事实的来源稳定性)。现有四类项目可按相关职责选择；`core/项目介绍.md` 的介绍、求职项目本身及五平台候选都不因文件存在进入本包。五平台草案独立保存在 `self/reviews/20261029-五平台项目贡献候选.md`，保持 pending。

国内来源是 NCSS，海外来源是雇主 Greenhouse 公共 Job Board API。来源刊登、雇主独立核验、明确关闭、超时和未知分别保存。`official_platform_live` 只表示官方平台页面可核实，不等于雇主已确认仍在招；`employer_verified` 需要雇主官网与该岗位申请入口的对应证据。

```powershell
python -m career_ops discover ncss --keyword "AI 实习" --limit 20
python -m career_ops discover greenhouse --board anthropic --limit 3
python -m career_ops list
python -m career_ops verify 1
python -m career_ops assess 1
python -m career_ops prepare 1
python -m career_ops report
```

机会 ID 使用实际返回值，示例 `1` 不代表推荐岗位。采集保存原响应与回执；手工导入默认未核验。带回执导入时使用 `import --file private/samples.json --receipt private/collection-receipt.json`，核对原响应、摘要和岗位身份后才保留采集核验。`scripts/collect_samples.py` 可采集批量验收样本，所有结果仍留在 `private/`，不会投递。

匹配输出要求原句与位置、直接或部分证据、明确缺口、未知和需要核验的问题。评分只用于排序，不能覆盖来源失败、届别冲突或未知条件。当前匹配采用可检查的本地规则，不能穷尽任意 JD 语义。

投递包包含原 JD、要求到证据的映射、理由与风险、原始简历、逐行差异、MD/HTML/PDF 简历、逐句主张审计、联系草稿和项目证据。内容仅从已审核的事实原句或批准变体中选择与排序。`private/review/index.html` 是本地只读审阅入口。

项目在简历中按岗位匹配程度分组。生成自荐时，优先选择能直接说明岗位要求的已审句子，避免因某个项目条目较多而把另一项工作的指标放在开场。新版本的材料生成器会新建材料包，保留原件。同一岗位、事实、匹配结果和生成版本重复执行时复用已有包。

## 批准、实际投递与反馈

```powershell
python -m career_ops shortlist 1 --actor 用户 --note "实际选择理由"
python -m career_ops approve 1 --digest 实际材料摘要 --actor 用户 --confirm-reviewed
python -m career_ops mark-applied 1 --confirmation user_confirmation --evidence "真实发送确认或回执" --confirm-sent
python -m career_ops record-reply 1 --type hr_reply --content "实际回复" --event-id "渠道消息唯一编号"
python -m career_ops funnel
python -m career_ops next-actions
python -m career_ops export
```

岗位 ID、材料包 ID 与材料摘要以本次输出为准。短名单、材料批准和实际发送是三个动作；参数不能代替用户授权或证明发送。批准绑定当前 JD、候选人版本和材料摘要，任何变化或撤销都会使旧批准失效。接受未知条件须显式使用 `--accept-unknowns --review-note`，仍保留 Unknown；明确硬冲突、关闭、来源失败或缺少可信入口不能由风险接受绕过。

投前联系单独记录，不进入投后回复率。后续拒绝不会抹掉已有回复或面试。相同回复默认去重；另一次真实发生的相同回复需提供独立事件 ID 或实际时间。`private/exports/career-ops-readonly.json` 可供其他工作台只读消费，机会、投递和互动仍只有本项目一个写入权威。

## 发邮件前核对附件

在 `career/` 下运行 `python -m career_ops mail-preflight --request-stdin`，用标准输入传入一个 UTF-8 JSON 对象。附件是实际准备发出的那一份。建议传 `opportunity_id`、`recipient`、`local_file`，工具会读取岗位的当前原文、核验状态和工作方式。没有岗位编号时，改传 `company`、`role_title`、`location`、`jd_raw`、`source_url`、`recipient` 和 `local_file`。单独传入的原文没有已核验的招聘状态和出勤方式，至少需要复核。

工具会逐项比对 PDF 的可提取文字和当前事实库生成的内容，核对方向、正文、项目次序和联系记录。默认库读取已登记回执和同级 `private/market-research/` 下已有的 `seen-mail.jsonl` 与 `mail-inspection.jsonl` 快照。另选数据库时只查该库，不混用个人邮箱索引。快照有时间和覆盖范围限制，每次发信前仍要查最新原会话和官方招聘入口。

| 命令结果 | 后续动作 |
|---|---|
| `stop` | 停下核对明确冲突、错版、重复地址或永久退信。换文件名不会改变识别结果。 |
| `review` | 先核实未知条件、项目证据、同单位记录或索引缺失。 |
| `checked` | 本地检查通过。核实拟发正文、实际收件人和最终附件的 SHA-256，沿已有授权执行。 |

只有 `checked` 返回退出码 0。`stop`、`review` 和输入错误都返回非零。这里不会发送邮件，也无法拦截绕过工具直接从邮箱发出的操作。使用已配置分方向简历的事实库时，正式材料包的 `approve` 还会独立按当前岗位重新选稿，对照实际 PDF 正文。宽泛的测试或技术支持岗会结合职责区分软件和硬件，专业名称或加分项不能单独决定换版。

## 投递跟进

在项目根运行以下命令，生成仅保存在本机的离线跟进页。输出位置相对 `career/` 解析。按需添加 `--since YYYY-MM-DD` 查看指定日期起有时间戳的记录。如果只有邮件数据，去掉 `--include-boss`。

```powershell
python -X utf8 -B -m career_ops contact-progress --include-boss --html private/review/跟进.html
```

跟进页读取已登记邮件与同级 BOSS 项目的原始问询状态。每条已发正文单独算一次联系，同一公司可能有多个招聘人。未确认或只发了一段的尝试单列。站内附件要有真实回执或经复盘确认，邮件 PDF 要与本机文件一致。无附件咨询、收件、阅读、面试和回复各自需要证据。回看日按发送日后的两个工作日（仅按周一至周五估算）和七个自然日计算。页面不会自动刷新、发信或设置提醒。

邮件由外部邮箱执行。先查 Gmail 已发送，逐封核对收件地址、原件、岗位来源及附件内容。再将一个 JSON 对象通过标准输入交给 `python -m career_ops record-sent-email --receipt-stdin`。必填 `message_id`、`thread_id`、`label_ids`（含 `SENT`）、`company`、`role_title`、`location`、`source_url`、`recipient`、`subject`、带时区的 `sent_at`。一份附件须再给 `filename`、`local_file` 和原附件的 `sha256`，无附件咨询只补 `attachment_count: 0`。登记器检查输入和本地文件，不能独立访问 Gmail 或证明招聘方收件。同一邮件 ID 重复登记不增加计数，冲突不覆盖。回看后用 `record-reply` 登记已观察到的结果，明确检查过未见回复才用 `no_response`。外部邮件回执独立于从本地材料包发起的批准和申请，不补造批准，也不进入该材料包的投递漏斗。

若岗位明确要求一封邮件同时发送给多个招聘人，`recipient` 可传地址数组，按同一邮件 ID 记一次。发信后还应检查退信。收到永久失败通知时，通过 `record-email-failure --receipt-stdin` 登记原 `message_id`、`thread_id`、退信的 `notice_id`、带时区的 `failed_at`、失败的单个 `recipient` 和字符串 `smtp_code`（5xx）。全部地址失败后保留原发件证据并取消回看，部分失败仍显示待查。退信不计招聘方回复。

## 状态模型与研究

`opportunities` / `source_aliases` 保存机会与来源身份；`observations` / `jd_revisions` 保留原观察和实质变化；`assessments` / `packets` 绑定事实与材料版本；`human_decisions` / `approvals` / `applications` 区分选择、批准和实际投递；`contacts` / `interactions` / `next_actions` 接续反馈。`events` / `legacy_records` 保存追加事件和旧记录，迁移不会凭旧评分补造批准或投递。

开源取舍与固定提交依据见 [开源研究](docs/oss-research.md)。`scripts/research_oss.py` 只读取上游说明与许可证，不执行上游代码。默认登记使用 `examples/oss-registry.json`，下载快照保存在 `private/oss-reference/`；本机可以通过 `private/local-config.json` 的 `oss_registry`、`oss_reference` 或脚本的明确参数接续既有资料。

历史验收原件保留在项目根 `private/archives/`，只说明当时运行范围；当前使用以本 README 和实际代码为准。合成测试不证明真实投递或 HR 回复，也不证明公开接口永久可用。本项目没有 BOSS 在线简历自动更新或浏览器自动投递适配器。

当前仅公开源码，尚未新增开源许可证；第三方依赖遵守各自许可。
