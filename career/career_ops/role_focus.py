"""Route a vacancy to relevant *reviewed* work, without inferring qualifications."""
from __future__ import annotations

import re
from unicodedata import normalize


def _compact(value):
    return re.sub(r"\s+", "", normalize("NFKC", value or "")).casefold()


def _has(pattern, value):
    return bool(re.search(pattern, value, re.I))


# Role labels are for reading and sorting only. E.g. a workflow in a factory
# is not a software Agent, and AI in a job title does not override testing.
def role_area(title: str) -> str:
    t = _compact(title)
    if _has(r"网络安全|信息安全|攻防|渗透测试|安全研究|密码分析", t):
        return "信息安全"
    if _has(r"模型预训练|预训练算法|基础模型训练|大模型训练研究", t):
        return "模型预训练"
    if _has(r"设备[/、与及]?(?:测试|质量)|设备.{0,4}检验|(?:制程|制造|生产|来料|电子|硬件|产线|工业)(?:品质|质量|测试)|可靠性测试|工艺验证|电机驱动", t):
        return "电子硬件"
    if _has(r"运维|维护工程师|维修|设备保养|设备技术员|设备保全|设备工程师|技术支持|it工程师|系统网络工程师|it支持|桌面支持|it服务台|devops|^sre", t):
        return "运维与设备维护"
    if _has(r"品牌营销|市场营销|市场推广|电商推广|营销策划|广告投放|市场(专员|实习|策划|助理|部|拓展|管培|调研|经理|支持)|品牌推广|营销|marketing|网络推广|商务推广", t):
        return "市场营销"
    if _has(r"运营|自媒体|新媒体|内容策划|视频编导|用户增长|品类管理|社群|内容编辑|文案编辑", t):
        return "内容与产品运营"
    if _has(r"嵌入式|单片机|固件|mcu|bsp|rtos|embedded|firmware", t):
        return "嵌入式"
    if _has(r"产品经理|产品助理|产品设计|产品研究|产品策划|产品实习|产品应用顾问|解决方案|实施顾问", t):
        return "AI 应用与产品" if _has(r"agent|ai|智能体|大模型|智能硬件", t) else "产品与实施"
    if _has(r"硬件|电子(?!商务)|电路|芯片|电气|机电|电源|射频|仪表|模电|电控|电力|电器|板卡|半导体|单板|电磁|pcb|传感器|半导体|电机|存储器|dram|模拟ic|逻辑ic|物理验证|硬体|fpga|硬件质量", t):
        return "电子硬件"
    if _has(r"测试|测开|评测|测评|质量保障|qualityassurance|(?<![a-z])qa(?![a-z])|testengineer", t):
        return "软件与 AI 测试"
    if _has(r"(?<![a-z])ai(?![a-z])|fde|agent|智能体|ai应用|ai产品|ai平台|ai工具|ai开发|aigc|ai原生|ainative|ai工作|大模型应用|应用大模型|工作流|知识库|大模型开发|mcp|rag应用", t):
        return "AI 应用与产品"
    if _has(r"算法|机器学习|模型研究|深度学习", t):
        return "算法研究"
    if _has(r"系统研发|开发|软件|程序员|前端|后端|全栈|前后台|编程|计算机|java|python|c\+\+|javascript|software|developer|客户端|数据工程师", t):
        return "软件开发"
    if _has(r"内容|产品|实施", t):
        return "产品与实施"
    return "其他"


# Signals are directions for presentation, never new claims or skill levels.
# The topic names are matched to the candidate's resume_title topics.
# Each signal counts at most once, regardless of how often a JD repeats it.
_TASKS = (
    ("电路与固件", "固件", "electronics", (
        (6, r"嵌入式|单片机|mcu|firmware|固件|驱动程序|板级|rtos|stm32|gpio|i2c|uart|spi总线|串口通信"),
        (5, r"硬件调试|硬件测试|电路|焊接|电路板|硬件研发|硬件开发|板卡|电子元器件|pcb(?!a)|原理图|电气接线"),
        (2, r"电子工程师|电源|硬件工程|射频|电子技术|硬件实习|模拟电子|示波器"))),
    ("质量与业务流转", "ERP", "electronics", (
        (8, r"erp|mes系统|(?<![a-z])mes(?![a-z])|pcba|物料|过账|仓储|供应链|库存|报工|工单流转|批次|来料检验"),
        (6, r"生产测试|产线测试|生产质量|检验报告|质量管理|品质管理|质量检验|质量追溯|生产异常|不良品|质量工程师|制程|生产流程"),
        (2, r"签核|复检|采购|质检|设备[/、与及]?测试|测试[/、与及]质量|生产制造|仓库管理"))),
    ("问答与接口测试", "SSE", "qa", (
        (7, r"多轮对话|问答|dify|流式|sse(?![a-z])|会话|上下文管理|对话式|客服机器人|智能客服"),
        (7, r"评测|效果评估|模型评估|模型测试|产品测试|效果验证|实际测试|对比测试|工具测评|回答质量|回答准确|幻觉|badcase|验收标准|缺陷复现|并发测试|异常场景|缺陷跟踪"),
        (5, r"接口联调|接口测试|api测试|功能测试|软件测试|测试用例|测试开发|测试计划|软件质量|(?<![a-z])qa(?![a-z])"),
        (3, r"node\.?js|http接口|接口调试|功能验证|模型调用|测试工程师|测试实习|质量保障|交互测试"))),
    ("记录自动化与回归", "日报", "ai", (
        (8, r"待办|纪要|会议记录|行动项|日报|语音转|口述|自动归档|幂等|防重|消息去重|断点续|sqlite|回归测试|自动化测试"),
        (6, r"飞书|重复工作|减少重复|办公提效|办公效率|流程自动化|业务自动化|自动化流程|消息队列|定时任务|失败重试|任务流转|数据一致性|边界值"),
        (3, r"业务工作流|工作流搭建|搭建业务工作流|流程跟进|整理待办|工作流编排|脚本自动化|测试脚本|接口集成|机器人消息|异常处理|工作流优化|数据同步"))),
    ("知识库与交付", "离线", "ai", (
        (8, r"知识库|(?<![a-z])rag(?![a-z])|检索增强|知识检索|召回|引用溯源|知识管理|faq|文档检索|知识问答|知识图谱|知识整理"),
        (5, r"离线搜索|产品手册|操作手册|文档工程|安装指南|使用说明|技术文档编写|交付验收|资料整理|知识沉淀|文档整理"),
        (2, r"资料收集|案例库|文档维护|交付文档|技术写作|工具使用教程"))),
    ("授权读取与检索", "本地资料", "ai", (
        (8, r"mcp|工具调用|toolcall|functioncall|模型上下文协议|tooluse|目录授权|访问权限|文件检索"),
        (5, r"cli工具|上下文工程|搜索优化|检索性能|权限管理|文件处理|全文搜索|开发工具链|长文本|大文件|开发者工具"),
        (3, r"智能体开发|agent开发|agent研发|agent平台|agent系统|agent工作流|智能体应用|智能体平台|agent应用|开发智能体|aicoding|vibecoding|ai编程|效率工具|开发提效"))),
    ("产品流程与交互", "真机", "product", (
        (7, r"微信小程序|小程序开发|记账|消费分析|财务管理|真机|首页优化|原型设计|可交互原型|产品原型|产品交互"),
        (5, r"用户体验|交互设计|产品需求|产品设计|使用流程|页面优化|用户流程|功能设计|产品迭代|原型图|需求文档|用户反馈"),
        (3, r"产品经理|产品助理|版本迭代|需求拆解|需求分析|产品体验|产品功能|可用性|pr[dＤ]"))),
    ("网站与页面体验", "网站", "product", (
        (8, r"网页|网站|建站|前端|web端|web前端|浏览器|页面交互|界面还原|html|css|前台页面|响应式|页面性能"),
        (4, r"动效|资源加载|图文排版|界面布局|vue|react(?!ive)|用户界面|ui设计|兼容性测试|界面设计"),
        (1, r"ui|视觉设计|图文编辑"))),
)

def _score(task, title, duties, other):
    label, _, _, patterns = task
    score, terms = 0, []
    for weight, pattern in patterns:
        for section, factor in ((title, 3), (duties, 2), (other, 1)):
            match = re.search(pattern, section, re.I)
            if match:
                score += weight * factor
                terms.append(match[0])
                break
    return score, terms


def _area_for_duties(title, clauses):
    """Disambiguate broad titles with actual work, never a major or a bonus."""
    area = role_area(title)
    if area not in {"其他", "软件与 AI 测试", "运维与设备维护", "软件开发"}:
        return area
    if _has(r"软件测试|软件质量|系统运维|服务器|测试开发|自动化测试|接口测试|前端|后端|全栈|ai测试|模型评测|互联网|游戏测试", title):
        return area
    duties = "｜".join(s for s, priority in clauses if
                      priority == "responsibility" or (priority == "required" and
                      _has(r"^(?:协助|参与|负责|完成|配合|开展|承担|搭建)", s)))
    relevant = "｜".join(s for s in duties.split("｜") if not _has(
        r"专业(?:优先|背景|要求|不限)|相关专业|无需|不涉及|不负责|不要求|不参与|不包括|无需负责", s))
    embedded = _has(r"嵌入式(?:软件|系统|程序)?(?:研发|开发|调试|测试)|(?:单片机|固件|mcu|bsp|stm32|rtos)(?:的)?(?:研发|开发|调试|移植|烧录|验证|测试)", relevant)
    hardware = _has(r"硬件(?:测试|验证|调试|联调|维修)|电路板|电路(?:设计|调试|测试)|芯片(?:验证|测试)|电气接线|pcba|pcb(?:布局|布线|设计|焊接|测试)|焊接调试|示波器测", relevant)
    if (embedded or hardware) and not _has(
            r"网页测试|软件功能测试|接口测试|客户端测试|服务端测试|软件回归|接口自动化|app测试|前端开发|后端开发", relevant):
        return "嵌入式" if embedded else "电子硬件"
    return area


def _evidence_limit(project, title, clauses):
    # Limit this assessment to the specific project. A role can still use
    # the electronics layout even when the keyboard is only adjacent work.
    needed = "｜".join([title] + [s for s, role in clauses if role in ("responsibility", "required")])
    if project == "zmk":
        # A concrete task in the duties is still present in a mixed role.
        # Keep the specialized gap visible even if the task is transferable.
        tasks = "｜".join(s for s, role in clauses if role == "responsibility")
        if _has(r"焊接|接线|按键矩阵|固件配置|引脚配置|设备树配置|样(?:板|机)制作", tasks):
            return ""
        if _has(r"电源拓扑|开关电源|逆变器|功率变换|电机控制|运动控制|控制算法|光学仿真|电磁兼容|emc设计|bms|电源软件|高速电路|射频设计", needed):
            return "键盘接线和引脚配置不能证明专用电路设计或控制算法经验"
        if _has(r"内核驱动|驱动开发|开发驱动|linux内核|底层驱动|bootloader|bios|bsp开发|协议栈|hal库|rtl设计|verilog|fpga开发|芯片设计|数字电路设计", needed):
            return "ZMK 设备树配置不能证明驱动、协议栈或芯片设计能力"
        if not _has(r"焊接|接线|引脚|gpio|按键|矩阵扫描|主控板|固件配置|设备树|zmk|nrf52|硬件调试|硬件联调|样机调试|硬件测试|电路板调试|蓝牙.{0,6}固件|硬件.{0,8}(?:调试|测试)|嵌入式.{0,6}(?:测试|验证)", needed):
            return "只看到硬件或嵌入式方向词，需核对是否有接线、调试或固件配置任务"
    if project == "campus-qa" and _has(r"游戏测试|游戏玩法|色彩校准|老化测试|测试仪器|仪器控制|自动化仪表", needed):
        return "问答服务的接口验证不覆盖该岗位的专门测试对象"
    return ""


def _guide_direction(area, title, ordering, equipment):
    if area in {"电子硬件", "嵌入式"} or equipment:
        return "electronics"
    if area == "软件与 AI 测试":
        return "qa"
    if area in {"市场营销", "内容与产品运营", "产品与实施"}:
        return "product"
    if _has(r"产品经理|产品实习|产品助理|产品策划|产品研究|产品运营|产品设计|产品体验|解决方案|实施顾问", title):
        return "product"
    if area in {"软件开发", "AI 应用与产品"} and _has(r"前端|网页|网站|小程序|web端", title):
        return "product"
    if area in {"AI 应用与产品", "软件开发", "运维与设备维护"}:
        return "ai"
    return ordering[0]["edition"] if ordering else None


# Match a narrow JD task to a reviewed sentence in the chosen project.
# Matching only retrieves an example; it never certifies a new skill.
_EXAMPLE_PAIRS = (
    (r"页面|前端|网站|站点|浏览器|网页|用户界面|交互设计", r"网站|交互设计|开场|播放"),
    (r"多轮|语境|追问|客服|对话|问答|模型测试|评测|效果评估|badcase|回答准确|测试验证", r"评测|通知|引用来源|原问题"),
    (r"缺陷|复现|异常|并发|隔离|多用户|历史恢复|会话|功能测试|软件测试|测试用例", r"第三人|历史列表|同时提问|复现"),
    (r"接口联调|流式|接口测试|dify|node\.?js|sse", r"接口联调|流式|dify|node\.?js|sse"),
    (r"重试|重复|飞书|待办|工作流|会议记录|纪要|办公提效", r"待办|飞书|日报|归档|去重"),
    (r"知识库|知识管理|知识检索|离线|原文|文档整理", r"概念页|离线|知识页|知识库"),
    (r"检索|mcp|工具调用|性能|效率|上下文|响应速度|工具开发", r"云端|检索|命中|读取范围|按游标"),
    (r"原型|信息架构|体验|流程|交互|产品设计|用户需求|产品需求", r"回顾|消费结构|分析|真机|交互设计"),
    (r"质量|打包|交付|验收|安装", r"解压|打包|验收"),
)


def example_affinity(assessment, fact):
    source = _compact(assessment.get("job_title", "")) + "｜" + "｜".join(
        _compact(r["quote"]) for r in assessment.get("requirements", []) if r.get("priority") != "bonus"
    )
    text = _compact(fact["text"])
    return sum(_has(task, source) and _has(evidence, text) for task, evidence in _EXAMPLE_PAIRS)


def build_guide(candidate, title, requirements):
    """Return reviewed examples to consider. Abstain when only broad words match."""
    topics = {f["project_id"]: set(f.get("topics", [])) for f in candidate.get("facts", [])
              if f.get("kind") == "resume_title" and f.get("project_id")}
    if not any(topic in keys for _, topic, _, _ in _TASKS for keys in topics.values()) or not candidate.get("materials", {}).get("resume"):
        return {}
    t = _compact(title)
    clauses = [(_compact(r["quote"]), r.get("priority")) for r in requirements
               if r.get("source_field") != "role_title"]
    duties = "｜".join(s for s, kind in clauses if kind == "responsibility")
    other = "｜".join(s for s, kind in clauses if kind != "responsibility")
    area = _area_for_duties(t, clauses)
    equipment = area == "运维与设备维护" and _has(r"设备|机电|电力|电气|仪表|电子|供配电|电站|机器|电工|硬件|光伏|电梯|产线|施工|工厂", t)
    hardware = area in {"电子硬件", "嵌入式"} or equipment
    marketing = area in {"市场营销", "内容与产品运营"}
    excluded = area in {"信息安全", "模型预训练", "算法研究"}
    aux = "｜".join([t, duties, other])
    entries = []
    for task in _TASKS:
        label, topic, edition, _ = task
        pid = next((key for key, words in topics.items() if topic in words), None)
        if pid is None or excluded:
            continue
        if hardware and edition != "electronics":
            continue
        if not hardware and edition == "electronics" and not _has(
                r"仓储|物料|供应链|库存|(?<![a-z])(?:erp|mes|pcba)(?![a-z])|制造质量|批次放行|生产流程", aux):
            continue
        if marketing and not _has(r"知识库|工作流|网站优化|网页设计|内容管理系统|流程自动化|产品迭代|用户体验|问答|智能体|助手搭建|ai工具应用|工具评测", aux):
            continue
        if area == "运维与设备维护" and not equipment and not _has(
                r"知识库|问答|工具开发|自动化脚本|脚本开发|办公自动化|自动化流程|权限管理|检索|用户手册|产品手册|操作手册|故障复现|回归测试|网页|网站", aux):
            continue
        score, terms = _score(task, t, duties, other)
        if not score:
            continue
        if area == "软件与 AI 测试" and topic in {"SSE", "日报"}:
            score += 5
        if topic == "SSE" and _has(r"模型测试|模型评测|评测集|回答准确率|多轮对话|历史恢复|实际测试", duties):
            score += 15
        if topic == "日报" and _has(r"待办|会议记录|行动项|减少重复|飞书|工作流搭建|搭建业务工作流", aux):
            score += 8
        if area == "嵌入式" and topic == "固件":
            score += 8
        if area in {"产品与实施", "AI 应用与产品"} and topic == "ERP" and _has(r"供应链|库存|物料|批次", aux):
            score += 26
        if score < 6:
            continue
        entries.append(dict(project_id=pid, task=label, terms=terms, score=score, edition=edition))
    entries.sort(key=lambda row: -row["score"])
    key = _guide_direction(area, t, entries, equipment)
    if not key:
        key = "ai"
    # A named track changes presentation only. When the current profile has
    # no compatible edition, the ordinary title/topic fallback remains valid.
    options = candidate["materials"]["resume"].get("directions", {})
    if key not in options:
        return {}
    key_topics = {f["id"]: f.get("project_id") for f in candidate["facts"]}
    allowed = {key_topics.get(refs[0]) for refs in options[key]["groups"]}
    entries = [e for e in entries if e["project_id"] in allowed]
    caution = []
    if excluded:
        caution.append("方向在本轮范围之外，核实主要工作前不触达")
    if not entries:
        caution.append("未匹配到可直接展示的任务，先补作品或换岗，不能用通用工具名代替")
    if area in {"市场营销", "内容与产品运营"}:
        caution.append("产品和资料整理案例不能证明投放、转化、增长或真实店铺业绩")
    if hardware:
        caution.append("课程、接线与仿真不证明独立设计、量产经验或设备实机验证")
        if entries and entries[0]["project_id"] == "zmk":
            caution.append("键盘项目只支持焊接、接线、引脚和固件配置，不能据此声称具备电源、驱动或芯片设计能力")
    if area == "运维与设备维护":
        caution.append("个人工具不证明生产值班、服务器运维或设备检修资质")
    if any(e["task"] == "质量与业务流转" for e in entries):
        caution.append("涉及制造或库存只展示模拟流程，不当作企业落地")
    if _has(r"独立.{0,14}(?:编写|开发|编码|交付|实现|开发调试)|精通|熟练掌握.{0,10}(?:python|go|java|编程)", duties+"｜"+other):
        caution.append("独立编码与语言熟练度须另行验证，项目协作不足以证明")
    limit = _evidence_limit(entries[0]["project_id"], t, clauses) if entries else ""
    strong = bool(entries and entries[0]["score"] >= 9 and not limit)
    if limit:
        caution.append(limit)
    if not strong and entries:
        caution.append("只找到相邻场景，先核对真实任务再选例")
    if strong:
        primary = entries[0]["project_id"]
        approved = set(candidate.get("materials", {}).get("evidence_fact_ids", []))
        if not any(f.get("project_id") == primary and f.get("kind") == "project"
                   and f["id"] in approved and not f.get("resume_only") for f in candidate["facts"]):
            caution.append("首个项目缺少获准用于首联的事实，保留在简历内，不替换为其他项目凑数")
    return {"area": area, "direction": key, "projects": entries,
            "evidence": "none" if not entries else "adjacent" if not strong else "example",
            "cautions": caution, "excluded": excluded, "evidence_limit": limit}
