"""全局配置：路径、镜像 tag、预算参数。

原则：所有可调参数集中在这里；做实验时只改这里，不散落魔数。
实验预注册纪律：进入实验阶段后以下预算值冻结，中途不得修改。
"""
import json
import os
from pathlib import Path

# —— 路径 ——
ROOT = Path(__file__).resolve().parent.parent          # 项目根目录
DATA_DIR = ROOT / "data"
DB_PATH = DATA_DIR / "test_agent.db"                   # 第 5 层数据库
SCHEMA_PATH = ROOT / "docs" / "layer5-data-schema.sql"  # 建库脚本（22 张表）
COLLECT_GATE_FAIL_DIR = DATA_DIR / "reports" / "collect_gate_fail"  # 顺延收集闸废案完整输出留档（0'' 取证缺口）

# —— L4 执行镜像（与 docker/ 下 Dockerfile 对应；注册表供镜像管理/自动补齐用） ——
# Python 执行镜像（2026-11-23 请示卡 A：env 可覆盖——BugsInPy 2019 生态格走
# mta-test:py38 基座；默认 py312 逐字节不变。bench3 worker 按 item 注入）
IMAGE_PY = os.environ.get("MTA_PY_IMAGE", "mta-test:py312")
IMAGE_JAVA = "mta-test:jdk17-maven"
IMAGE_JS = "mta-test:node20-jest"     # JS/TS 执行链路（jest Tier2，2026-11-01）
IMAGE_UI = "mta-test:playwright"      # UI 黑盒执行链路（黑盒能力补齐阶段3，2026-11-07）
IMAGE_GO = "mta-test:go127"           # Go 执行链路（白包阶段3，2026-11-07；1.26 基座 2026-11-08——
                                      # gin-master 等新库 go.mod 要求 go>=1.26；1.27 基座 2026-11-16——
                                      # go-ver-gate 靶 go.mod 要求 go>=1.27（GOTOOLCHAIN=local 不自动下载））
IMAGE_GRPC = "mta-test:grpcurl"       # gRPC 黑盒执行链路（黑盒能力补齐阶段4，2026-11-07）
IMAGE_PHP = "mta-test:php83"          # PHP 执行链路（白包阶段4，2026-11-07）
IMAGE_BUILD_CTX = {
    IMAGE_PY: ROOT / "docker" / "python-test",
    # py38 基座（请示卡 A）：MTA_PY_IMAGE=mta-test:py38 时 ensure_image 兜底构建路径
    "mta-test:py38": ROOT / "docker" / "python38-test",
    IMAGE_JAVA: ROOT / "docker" / "java-test",
    IMAGE_JS: ROOT / "docker" / "js-test",
    IMAGE_UI: ROOT / "docker" / "playwright-test",
    IMAGE_GO: ROOT / "docker" / "go-test",
    IMAGE_GRPC: ROOT / "docker" / "grpcurl-test",
    IMAGE_PHP: ROOT / "docker" / "php-test",
}
# 分级（analyze 判定）：可容器执行的语言 → 执行镜像；其余走 static_scan 兜底（Tier3）。
# typescript 升 Tier2（白包阶段1，2026-11-06）：镜像已全局备 jest+ts-jest+typescript，
# 散装 TS 走内联 transform 配置、带 package.json 项目由 install_deps --no-save 补装工具链，
# 收集闸=tsc --noEmit 类型闸；与 javascript 同走 node20-jest 镜像与 js_adapter。
# java=镜像已备、生成/执行链路未接（白包阶段2 接线）。
EXEC_LANGUAGES = {"python": IMAGE_PY, "javascript": IMAGE_JS, "typescript": IMAGE_JS,
                  "java": IMAGE_JAVA, "go": IMAGE_GO, "php": IMAGE_PHP}

# —— 构建缓存持久化（2026-11-15 卡 4，1139/1140/1142/1143-1145 冷缓存家族总解） ——
# fresh 容器每次重建都清零依赖下载成果：maven/go 依赖树 >>600s 冷下载（1139 gin-master
# /1143-1145 petclinic 实锤）× repair_env fresh 重建清零 → 同指纹熔断。解=bind mount
# 宿主缓存目录进容器（跨容器/跨任务共享），+ provision 预热步（首轮冷下载 900s
# fail-open，二轮起秒级）。路径按镜像实测：go126 以 root 跑（GOMODCACHE=/go/pkg/mod、
# GOCACHE=/root/.cache/go-build）；jdk17-maven USER tester（localRepository=/home/
# tester/.m2）。宿主目录在 data/build_cache/ 下按用途分子目录。
BUILD_CACHE_HOST_DIR = DATA_DIR / "build_cache"
BUILD_CACHE_BINDS = {   # image → [(容器路径, 宿主子目录名)]
    IMAGE_GO: [("/go/pkg/mod", "go-mod"), ("/root/.cache/go-build", "go-build")],
    IMAGE_JAVA: [("/home/tester/.m2", "m2")],
}
# D2（2026-11-20 设计方案）：构建缓存可信模式——True=跨任务共享（当前语料全部自选
# 可信开源仓库，行为与历史一致）；接入不可信仓库时置 False=写缓存按任务隔离
# （data/build_cache/<sub>/task_<id>/，缓存投毒免疫）。
BUILD_CACHE_TRUSTED = True

# —— 噪声目录（clone 快照 / 语言统计 / 源码收集共用一份定义） ——
SKIP_DIRS = {".git", "__pycache__", ".venv", "venv", "node_modules", "vendor", "dist",
              "build", ".idea",   # vendor=php/composer（白包阶段4）
              ".pytest_cache", ".mypy_cache", ".ruff_cache", ".tox", "target",
              ".gradle", ".cache", "htmlcov", ".next", ".nuxt", "coverage",
              "*.egg-info"}   # 与 SNAPSHOT_EXCLUDE_DIRS 对齐（2026-11-15 闲时找bug：
                              # 两表漂移会让 .tox/target 只挡容器快照、不挡 LOC/热点/源码收集）

# —— 工作区快照预算（任务B/2026-11-01：#281 7.7GB 工作区 io.BytesIO 打 tar 宿主 OOM 实锤） ——
# copy_dir_into 尊重 .gitignore（pathspec）+ 内置排除 + 以下预算；总量超限复制前 fail-fast
SNAPSHOT_MAX_TOTAL_BYTES = 512 * 1024 * 1024   # 快照总预算（默认 512MB，超限报错不 OOM）
SNAPSHOT_MAX_FILE_BYTES = 64 * 1024 * 1024     # 单文件预算（超限跳过该文件并记录）
SNAPSHOT_EXCLUDE_DIRS = {                      # 内置排除（gitignore 之外的兜底；可追加）
    ".git", "node_modules", "__pycache__", ".venv", "venv", ".pytest_cache",
    ".mypy_cache", ".ruff_cache", ".tox", "dist", "build", "target",
    ".gradle", ".cache", "htmlcov", ".next", ".nuxt", "coverage", "*.egg-info",
}

# —— 逐用例执行结果（任务C/2026-11-01：实时执行看板） ——
JUNIT_PATH = "/tmp/mta_junit.xml"              # 容器内 pytest --junitxml 输出（每轮覆盖）

# —— 容器默认资源限额（对应 container_jobs 表默认值） ——
DEFAULT_CPU_LIMIT = 1.0
DEFAULT_MEM_LIMIT_MB = 1024
DEFAULT_JOB_TIMEOUT_S = 600          # 单次容器任务超时（秒）
# 任务3（2026-11-22）per-test 粒度超时：bench3 第四轮活案例 find_first_in_sorted——
# 1 条挂死用例烧穿整轮超时→junit 未落盘→证据蒸发判 not_detected。0=关（逐字节不变）；
# >0 时 build_run_cmd 注入 pytest-timeout（--timeout N --timeout-method signal——
# 真机容器实测 thread 法超时即 os._exit 无 junit，signal 法 junit 落盘才达验收）。
# 分层约束：per-test << 轮超时（DEFAULT_JOB_TIMEOUT_S）<< worker 封顶——挂死只杀单条
# （failed+Timeout 进 junit message），其余用例结果保住，repair 轮不替挂死用例付时钟。
PER_TEST_TIMEOUT_S = int(os.environ.get("MTA_PER_TEST_TIMEOUT_S", "0") or 0)

# —— R-Loop 补测闭环预算（第 4 步启用） ——
MAX_REPAIR_ROUNDS = 3                # 同一模块最多补测轮数
FINGERPRINT_BREAKER = 3              # 相同失败指纹出现次数 >= 此值即熔断（2026-11-02 用户改：
                                     # 三次再熔断，多一轮自愈；X8 对照格同步调 4）
COVERAGE_TARGET = 0.70               # 准出标准：行覆盖率阈值（分析阶段冻结进任务）

# —— ②定向修复策略（调研报告 §8 行2/行3；三链路对比见 benchmarks/compare_pipelines.py） ——
# prune  = 链路A基线：剪坏用例+下轮全量重生成 ｜ rewrite = 链路B：带失败上下文重写（YATE）
# hybrid = 链路C：重写(预算+准入闸)+缺口回灌全量补测+剪除兜底 —— 优缺点合成路线
REPAIR_STRATEGY = "prune"
REWRITE_BUDGET = 3                   # 单轮重写条数上限（防重写风暴）

LEVELS_L3_ENABLED = False            # L3 系统测试半自动（D5：冒烟自动判定+失败人工介入）
LEVELS_L4_ENABLED = False            # L4 验收辅助（GWT 场景生成+人工确认+D6 转化回归）
                                     # 默认关=四级接力止于 L2，口径逐字节不变
# —— 实验开关（docs/链路方法测试文档.md 控制变量矩阵：每次实验只动一个，其余保持默认） ——
GEN_METHODS_ENABLED = True           # 五方法骨架注入 gen 提示词（变量 V2：False=自由发挥）
PLAN_ENABLED = True                  # plan/RTM 测试条件拆解（变量 V3：False=跳过 plan 节点）
COVERAGE_FEEDBACK_ENABLED = True     # 缺口回灌 generate 提示词（变量 V4：False=盲补）
GEN_BOUNDARY_ATTACK = False          # 边界攻击纪律（变量 V6：True=强制每函数至少 1 条边界外输入；
                                     # corpus-002 recall=0 的改进实验，默认关）
WITNESS_CONTINUE_ENABLED = False     # 证人冻结+继续补测（变量 V8：True=疑似产品缺陷不首轮停，
                                     # 断言失败证人冻结挂账、其指纹不参与熔断，继续补测至
                                     # 非证人全过+覆盖达标或预算耗尽；X 格 V2/V4 循环类开关的
                                     # 表达前提——证人首轮即停则循环机制无运行空间。
                                     # 旗标化赋值在下方 _flag 定义之后（MTA_V8，2026-11-27 V8 小卡）
GEN_CROSS_REVIEW_ENABLED = False     # 生成用例 LLM 交叉语义审（变量 V9，vision §3.6 第 3 道闸）：
                                     # 审查者角色逐案审断言是否对应需求，fail 单独重造 1 次、
                                     # 复审仍 fail 剔除（单案处置不拖累整批）；审查输出不可解析
                                     # fail-open 放行；默认关=零 LLM 调用、口径逐字节不变

# —— 三方案改造开关（docs/设计方案对比实验.md：同基线同语料，各改一层，各带一个独有指标） ——
ASSERTION_GATE_ENABLED = False       # 方案A·断言质量闸：全弱断言用例在静态闸后剔除（锚点 2412.14137）
PBT_ENABLED = False                  # 方案B·属性测试第七法：PBT 骨架注入 + 容器/宿主装 hypothesis（锚点 Tanaka 2510.25297）
COND_FEEDBACK_ENABLED = False        # 方案C·条件缺口回灌：生成后 2-gram 查 RTM 缺口 → 定向补生成 1 轮（锚点 Gotel&Finkelstein）

# —— 方法组合扩展（docs/黑盒白盒方法组合与沙箱自适应设计.md；新法默认关，逐个开做消融） ——
TEMPLATES_ENABLED = True             # 槽位填充模板通道（T1/T2/T5）：基础方法结构先验，降 token 提过闸率
STATE_TRANSITION_ENABLED = False     # B4 状态迁移法（T4 迁移清单模板；锚点 Chow TSE 1978）
METAMORPHIC_ENABLED = False          # B8 蜕变法（MR 模式库提示词；锚点 Chen CSUR 2018）

# —— 沙箱自适应（同上设计文档 §6；用户三模式） ——
AUTO_PREPARE_ENV = False             # 模式③一条龙：True=provision 缺镜像时自动构建（开局等待）；
                                     # False=模式①手动感知（provision 诚实 stop 并提示）；模式②=界面「一键准备」始终可用

# —— LLM 配置（第 3~4 步启用；密钥走环境变量 DEEPSEEK_API_KEY，不进代码库） ——
DEEPSEEK_BASE_URL = "https://api.deepseek.com"
DEEPSEEK_MODEL = "deepseek-chat"

# —— 三源知识注入（docs/领域知识注入调研-20261031.md：C docstring/A 用法锚点/B 陷阱库，默认关做消融） ——
DOCSTRING_GROUNDING_ENABLED = False  # C源：目标函数 docstring 注入生成提示词（预期冲突时以 docstring 为准）
USAGE_EXAMPLES_ENABLED = False       # A源：仓库自带测试的调用形态注入（断言已剥离——只锚定 API 用法层，
                                     # 不锚定预期输出值；防迁就切分线，全过率上升=迁就发生应回滚）
# PITFALL_KB_ENABLED 旧位（B源：语言×类型陷阱清单注入错误推测法；发现二前车之鉴：X9 消融
# 0.44 vs 0.56 诚实负结果）——真值已改 env 旗标声明于 _flag 区（下方 MTA_PITFALL_KB，
# 2026-12-03 用户拍板改回默认关）：三源区块在 _flag 定义之前，旗标只能后置声明。

# —— E10 Arm 1：动态陷阱库 v2 注入（2026-11-16；默认关=提示词逐字节不变） ——
TRAPKB_V2_ENABLED = False            # 开=build_user_prompt 尾部追加历史失败聚类段
TRAPKB_V2_PATH = os.environ.get(
    "MTA_TRAPKB_V2_PATH",
    str(DATA_DIR / "reports" / "e10" / "trapkb_v2.json"))   # 聚类产物（build_trapkb_v2.py 产）

# —— 两阶段人机协作（docs/两阶段人机协作流程设计-20261031.md；任务级 two_stage 开关） ——
FEEDBACK_MAX_ROUNDS = 5              # 对话增补预算封顶：增补 ≤5 轮（防"再来一次"无限对话）
PREP_GEN_MAX_ROUNDS = 2              # 阶段一出题 0 条（LLM 偶发不可解析）自动重试上限——
                                     # 单阶段主图 repair_gen 兜底的两阶段对等物（E2E 实锤后补）

# —— AI 代审（docs/AI代审设计-20261031.md：任务级 ai_reviewer off/hybrid/auto） ——
AI_REVIEWER_TOKEN_BUDGET = 80_000    # 代审停车线（任务级）：D2 审查+增补循环 token 超线即停等人工（fail-closed）
AI_REVIEWER_MAX_ROUNDS = 5           # auto 模式 D2 审查→增补→再审循环上限（与 FEEDBACK_MAX_ROUNDS 同源语义）

# —— 种子自举模板（docs/种子自举模板设计-20261105.md：先造1条最简种子→容器collect验证→结构锚点注入批量；默认关） ——
SEED_BOOTSTRAP_ENABLED = False

# —— 防御矩阵 v2 新设计（docs/防御矩阵-prompt与非prompt措施-20261105.md §四：P1/P2/N1/N2 打包；
#    默认关=提示词与静态闸行为逐字节不变；F4 红队对抗格以此旗标测拦截率） ——
def _flag(env_key: str, default: bool) -> bool:
    """环境变量覆盖旗标：MTA_*=1/true/y 开，0/false/no/off 关，未设=代码默认。"""
    v = (os.environ.get(env_key) or "").strip().lower()
    if not v:
        return default
    return v not in ("0", "false", "no", "off")


DEFENSE_V2_ENABLED = False
WITNESS_CONTINUE_ENABLED = _flag("MTA_V8", False)   # V8 小卡（2026-11-27）：旗标化，默认关=行为不变
SUT_MANIFEST_ENABLED = _flag("MTA_SUT_MANIFEST", False)
# 任务6 java 半（2026-11-22）：多模块 jacoco 兜底——多模块 Maven 每模块各产
# jacoco.xml，适配器只认根 target 单 XML → 解析失败熔断（存疑 35 姊妹首案）。
# 开=发现多份 jacoco.xml 时调 jacoco_multimodule 合并出统一 TOTAL；关=现状逐字节不变。
JACOCO_MULTIMODULE_FALLBACK = _flag("MTA_JACOCO_MULTIMODULE", False)
# 任务2（2026-11-22）：伪造网络环境——--internal Docker 网+桩服务器（WireMock），
# 容器"有网的感觉、零真实外发"。开=provision 起桩容器+SUT 双网络挂载
# （bridge 保 host.docker.internal MySQL + mta-fakenet 挂桩）；关=现状逐字节不变。
FAKE_NET_ENABLED = _flag("MTA_FAKE_NET", False)
WORKSPACE_RECYCLE_ENABLED = _flag("MTA_WS_RECYCLE", False)  # B7 工作区回收：启动清扫删终态>14天且有冻结快照的 task_* 工作区（默认关）
EXPECT_BASIS_AUDIT_ENABLED = _flag("MTA_EXPECT_BASIS_AUDIT", True)  # C7 预期依据审计：product_defect 停判时逐条标依据/需求可溯性，全无据降级「预期存疑待裁决」（2026-12-02 拍板 A 默认开=cx1 验收底座）
BASIS_CLAUSE_ENABLED = _flag("MTA_BASIS_CLAUSE", False)                # 阶段 2·D2 子句级对齐（2026-11-30）：_req_supports 改按子句逐条核验，默认关=原函数体逐字节不变（维持关：消融 B 臂洗清嫌疑但未单独验收）
BASIS_INHERIT_ENABLED = _flag("MTA_BASIS_INHERIT", True)               # 阶段 2·D1 依据透传（2026-11-30）：命中假设靶点的用例继承假设 basis（只升不降）（2026-12-02 拍板 A 默认开=cx1 验收底座）
BASIS_BACKFILL_ENABLED = _flag("MTA_BASIS_BACKFILL", False)              # 阶段 2·D4 依据补打闭环（2026-11-30）：审计器+留痕表，默认关=主链路零引用；写库只在 scripts/basis_backfill.py（副本库）
GEN_ISOLATION_ENABLED = _flag("MTA_GEN_ISOLATION", False)            # C8 用例隔离纪律：生成提示词加隔离段（自建数据/独立 id/不依赖顺序），默认关
HYPOTHESIS_SHEET_ENABLED = _flag("MTA_HYPOTHESIS", True)             # 假设单形态（提案 §14，0'' 全过后开工）：策略 agent 产物 priorities→hypotheses
                                                                     # （四元组 id/target/input_construction/expected/basis），finish 示例升 v4、
                                                                     # 泛指闸认靶点、生成提示词注入假设单段（2026-12-02 拍板 A 默认开=闸控为其边界）
FAKE_NET_NAME = os.environ.get("MTA_FAKE_NET_NAME", "mta-fakenet")
# 真仓库破局（2026-11-23 外部 AI 协同定稿）：方案 D 线束卡+方案 1 盲意图骨架
# 注入 gen_tests 提示词。REPO_PROBE=线束卡（治断言瞎猜+脚手架）；INTENT=加盲意图
# +调用点（治没 oracle）。默认全关=逐字节不变；三道泄漏门禁 tests/test_no_leakage.py
REPO_PROBE_ENABLED = _flag("MTA_REPO_PROBE", False)
REPO_PROBE_INTENT = _flag("MTA_REPO_PROBE_INTENT", False)
# B2（任务卡-369：SUT 功能函数候选清单注入——治「纯数据文件被当被测单元」，
# 369 实锤 questions.js 被当 SUT 而真功能 app.js 零执行）
DEFECT_CLUSTERING_ENABLED = _flag("MTA_DEFECT_CLUSTER", False)
# 缺陷去重/同根因聚类（任务卡-369 E：确定性签名 sha1(failure_kind|error_class|
# 归一化消息|SUT首帧)[:12]；Sentry in-app frames/ReBucket 桶思想，零 LLM）

# 层位感知生成（2026-11-08 653/652 实锤：注入 bug 在错误映射中间件，AI 用例全落
# service 层手写 stub——stub 世界不含中间件=bug 在测试链路里根本不运行；D2 反馈
# 指了方向 AI 仍落错层。注入层位覆盖纪律+HTTP 层骨架；默认关=提示词逐字节不变）
LAYER_AWARE_ENABLED = _flag("MTA_LAYER_AWARE", False)

# 多测试路线编排（期 A，2026-11-09）：确定性路由器按项目特征选路线（LLM 不得越过
# 前置条件），route_plan 第 33 表落库每条候选的选/不选+理由；2026-12-04 用户拍板翻默认开
# （三包验收批 Q10/Q14 PASS：UI 路线只对 static_only 项目生效，full 主项目不进路由分支零影响）
ROUTER_ENABLED = _flag("MTA_ROUTER", True)

# 任务卡-D+（2026-11-10）：差分与快照两条新 oracle 路线。默认关=路线被 route_plan
# 剔除（理由可审计）+执行函数闸拒绝，主链路行为逐字节不变
DIFF_ROUTE_ENABLED = _flag("MTA_DIFF_ROUTE", False)
SNAPSHOT_ROUTE_ENABLED = _flag("MTA_SNAPSHOT_ROUTE", False)
SNAPSHOT_DIR = Path(os.environ.get("MTA_SNAPSHOT_DIR", "data/snapshots"))

# 任务卡-E A 版（2026-11-09）：模块级画像与策略建议——只"看与建议"不改执行链。
# 默认关=analyze 只写 path='.' 整仓行（旧行为逐字节不变）；开=追加逐模块画像落
# module_profiles（第 34 表）+报告页建议卡
MODULE_PLAN_ENABLED = _flag("MTA_MODULE_PLAN", False)

# —— 项目知识索引·L2 覆盖率闭环兜底（2026-11-18 设计方案-L1L2L3辅助急救层 §2；默认开） ——
# 跑后校验"锁定范围有没有真覆盖"：零覆盖=路由标签漏了→扩圈重跑一次；仍零覆盖=放弃
# 路由回退全库（急救失败的诚实出口）。校验本身零成本，重跑才有 LLM 成本且被 repair_gen
# 轮次预算天然约束（一轮急救=一次 repair_gen 轮）。关=整段跳过（主方法行为逐字节不变）。
INDEX_L2_RESCUE_ENABLED = _flag("MTA_INDEX_L2_RESCUE", True)

# 任务卡-F2 阶段 1 #2/#4（2026-11-11）：Go 静态分析层——gocyclo 热点（radon 同尺
# rank，进 plan 提示词）+ go vet 结构化发现。默认关=analyze 对 go 项目零容器操作
# （旧行为逐字节不变）
GO_STATIC_ENABLED = _flag("MTA_GO_STATIC", False)

# —— Agent Loop 决策循环（2026-11-20 设计稿 docs/设计方案-AgentLoop文件级实施设计-20261120.md
#    包 1；默认关=图/提示词/库行为逐字节不变——关态有 compile 期节点集合断言锁） ——
# 定位=固定图拓扑内的节点内有界决策循环（开题口径"LLM 规划作为节点产物而非流程控制"：
# 模型永不决定节点间流转，只决定节点内调哪个能力）。D3 拍板预算默认值 8 步/30k tok/600s。
AGENT_LOOP_ENABLED = _flag("MTA_AGENT_LOOP", True)   # 2026-12-02 拍板 A：cx1 验收配置默认化（闸控/路由均在其下运行；原"默认关待判据"拍板被本次覆盖）
AGENT_LOOP_MAX_STEPS = int(os.environ.get("MTA_AGENT_LOOP_STEPS", "8") or 8)
AGENT_LOOP_MAX_TOKENS = int(os.environ.get("MTA_AGENT_LOOP_TOKENS", "30000") or 30000)
AGENT_LOOP_MAX_SECONDS = int(os.environ.get("MTA_AGENT_LOOP_SECONDS", "600") or 600)
AGENT_LOOP_DIAG_STEPS = int(os.environ.get("MTA_AGENT_LOOP_DIAG_STEPS", "3") or 3)
AGENT_LOOP_DIAG_MAX_ROUNDS = int(os.environ.get("MTA_AGENT_LOOP_DIAG_ROUNDS", "2") or 2)
# v1.1（2026-11-21 欠账清偿）：strategy 模式观察子预算——2×2 首夜实锤模型倾向
# 观察不 finish（策略产物零出现）；observe 类能力 ≤CAP 步后闸拒绝（denied 留痕
# 提示必须 finish），execute 类不受限；诊断模式不受影响（3 步即全预算）
AGENT_LOOP_OBSERVE_CAP = int(os.environ.get("MTA_AGENT_LOOP_OBSERVE_CAP", "3") or 3)
# —— 阶段 2·D5 难度路由闸（2026-11-30 设计方案 §4；默认关=两态图/提示词/库行为逐字节不变）
# 路由模式 = MTA_LOOP_ROUTER=1 ∧ MTA_AGENT_LOOP=1：节点集合同开态，strategy 入口闸 1 判易→
# 直通固定流程（零 token），evaluate 首轮闸 2 判难→diagnose。阈值来自 A1 回测
# （docs/阶段2-D0-难度信号回测-20261130.md §5 进闸结论）。
# 闸 1 阈值 None = 恒判「难」=退化成全程开循环（宁多开不漏检）：A1 实锤 S1/S3 只能分项目不能
# 分格（同项目需求逐字相同；难项目 n=1），未达进闸条件。
# 闸 2 候选 coverage_line>0.985 ∧ n_cases>26.5 → 难：A1 标「方向性」——难格全为 corpus-001、
# 同批选阈（n=50，准确率 0.98 CI95 [0.94,1.0]）；且经验方向与设计卡 §4.1 原表相反（难格覆盖率≈1.0）。
# 令 B 预注册 R3/R4 不过则回落 None（闸 2 关）。
LOOP_ROUTER_ENABLED = _flag("MTA_LOOP_ROUTER", True)   # 2026-12-02 拍板 A 默认开：闸控 S2 信号 index_hit 依赖 analyze 写入（路由关则闸控退化全含糊）
LOOP_ROUTER_GATE1 = None                         # 闸 1 阈值：None=恒判难
LOOP_ROUTER_GATE2 = {"coverage_line_gt": 0.985,  # 覆盖率 > 此值
                     "n_cases_gt": 26.5,         # ∧ 首轮执行结果行数（test_case_results，A1 同口径）> 此值 → 难
                     "directional": True}        # 方向性候选，令 B 验证
# —— 阶段 3·件① 假设单闸控（2026-12-01 设计方案-阶段3 §2；默认关=strategy_node 主链路零引用） ——
# 干净需求（零歧义信号）不开假设单形态，循环照常但降级 v3 优先项形态（消融 A 臂行为 0/5 误报）。
# 阈值独立于 LOOP_ROUTER_GATE1——后者 None=恒判难是路由语义，混用会把闸控做成死闸或恒开。
# 宁可判歧义不判干净：漏开=回到现状，误判干净=误报。
HYP_GATE_ENABLED = _flag("MTA_HYP_GATE", True)   # 件①：干净需求 run_tool_loop(hyp_sheet=False) → 版本戳 v3-nohyp（2026-12-02 拍板 A 默认开；cx1 实证 coupon 误报 0/5、检出 5/5 不降）
LOOP_ROUTER_HYP_GATE = {"vague_gte": 1,           # S3.vague_words ≥ 此值 → 歧义
                        "need_number": True}      # 零数字∧零状态码也是歧义信号（True=启用）
# —— 阶段 3·件② 惯例豁免标记（2026-12-01 设计方案-阶段3 §3；默认关=cases 一字不动） ——
# basis='惯例' 的假设命中（case_hits_hypothesis）且 expected 2-gram 重叠的用例，落库前
# 确定性改标 expected_basis='惯例'（basis_source.kind=convention_exempt）→ 下游
# UNFOUNDED_BASIS 命中 → lane=dispute，不进缺陷清单。调用顺序在 D8/D1 之后（豁免最后盖章）。
CONVENTION_EXEMPT_ENABLED = _flag("MTA_CONVENTION_EXEMPT", True)   # 件②（2026-12-02 拍板 A 默认开）：basis=惯例 的假设命中用例改标 expected_basis=惯例 → 审计/lane 自动进争议区
BASIS_SCOPE_ENABLED = _flag("MTA_BASIS_SCOPE", True)   # R6 数字锚加端点限定：引用状态码的期望子句，码不在需求原文或资源与码所在需求行无交集 → 判不可溯（不看依据标签，根治在 oracle）。（2026-12-02 验收 PASS 后用户拍板翻默认开）
EXPECT_ANCHOR_ENABLED = _flag("MTA_EXPECT_ANCHOR", False)  # Q0 预期族锚定（2026-12-02）：泛需求明示"非法输入/错误处理"短语族 → 子句引用 4xx 码视为族级已锚上（R6 码级/资源级判定之后的语义补层；跨资源否决不豁免）。默认关=验收批（go×5+corpus-001×5）PASS 后翻默认开待拍板
DB_COMBO_ENABLED = _flag("MTA_DB_COMBO", True)        # A1 契约+db_assert 组合断言（总包 v3 2026-12-02）：sqlite 家族写操作用例自动注入"请求后查库"断言（落库/不落库；表名与 DB 路径源码静态提取，提取失败不注入=fail-open）。默认开=2026-12-04 用户拍板翻默认开（三包验收批 PASS：Q6/Q10/Q14 误报 0、机制全触发；env=0 可单件关回）
# A3 陷阱库（2026-12-03 用户拍板改回默认关）：上方 PITFALL_KB_ENABLED 旧位留给 import 顺序——
# 三源区块在 _flag 定义之前，旗标只能在此声明后回填
PITFALL_KB_ENABLED = _flag("MTA_PITFALL_KB", False)    # B源静态陷阱库，默认关（X9 消融 0.44 vs 默认 0.56 诚实负结果，2026-12-03 用户拍板从 516d8b2 改回默认关；保留 env=1 供实验/消融按需开，web 组黑盒可判定 hint 改写保留）
UI_IDEM_B3_ENABLED = _flag("MTA_UI_IDEM_B3", False)    # B3 幂等路线增强（总包 v3 2026-12-02）：dblclick vs 两次独立 click 对照 + 连点 N 次 + 服务型页面串 db 后端核对（sqlite 家族复用 A1 db_combo 探测；静态页 file:// 如实不注入）。默认开=2026-12-04 用户拍板翻默认开（三包验收批 PASS：Q6/Q10/Q14 误报 0、机制全触发；env=0 可单件关回）
CONCURRENCY_GEN_ENABLED = _flag("MTA_CONCURRENCY_GEN", True)  # A2 并发编排用例生成（总包 v3 2026-12-02）：ThreadPoolExecutor 同 payload N=8 并发，oracle=无5xx（普适）+一致性（2xx数==db新增行数）+唯一/上限（调用方显式声明不猜库存字段）。默认开=2026-12-04 用户拍板翻默认开（三包验收批 PASS：Q6/Q10/Q14 误报 0、机制全触发；env=0 可单件关回）
FORM_ROUTES_ENABLED = _flag("MTA_FORM_ROUTES", True)     # B1 表单交互路线（总包 v3 2026-12-02）：HTML 静态提取 required/maxlength/pattern/type 约束→等价类校验场景模板（零 LLM），断言双通道=原生 validationMessage 或页面提示变化。默认开=2026-12-04 用户拍板翻默认开（三包验收批 PASS：Q6/Q10/Q14 误报 0、机制全触发；env=0 可单件关回）
NETWORK_ROUTES_ENABLED = _flag("MTA_NETWORK_ROUTES", True)  # B2 网络条件注入路线（总包 v3 2026-12-02）：离线/route.abort/延迟/慢网连点四态场景模板（零 LLM），oracle=不崩(body在+零pageerror)+反馈面如实记录（弱 oracle 不硬断）。默认开=2026-12-04 用户拍板翻默认开（三包验收批 PASS：Q6/Q10/Q14 误报 0、机制全触发；env=0 可单件关回）
STORAGE_AUDIT_ENABLED = _flag("MTA_STORAGE_AUDIT", True)    # C1 localStorage/token 敏感信息断言（总包 v3 2026-12-02）：静态层=存储写入面+高危键名线索扫描；动态层=Playwright 三存储全量读+敏感词表法（值脱敏不落原值）。默认开=2026-12-04 用户拍板翻默认开（三包验收批 PASS：Q6/Q10/Q14 误报 0、机制全触发；env=0 可单件关回）
LISTENER_LEAK_ENABLED = _flag("MTA_LISTENER_LEAK", True)   # C2 监听器泄漏检测（总包 v3 2026-12-02）：Playwright CDP getEventListeners 对 window/document 计数，进出 N=5 次增量口径（三采样防抖，内建基线不计）。默认开=2026-12-04 用户拍板翻默认开（三包验收批 PASS：Q6/Q10/Q14 误报 0、机制全触发；env=0 可单件关回）
NAVIGATION_ROUTES_ENABLED = _flag("MTA_NAVIGATION_ROUTES", True)  # B4 路由导航路线（总包 v3 2026-12-02）：hash 路由四场景模板（导航/back/deep-link/404），SPA 靶场 data/demo/ui-spa-nav；history.pushState 路由属靶场扩展面。默认关=Q10 靶场验收批后待拍板
# —— 阶段 3·件③ 工具乙档最小可运行版（2026-12-01 设计方案-阶段3 §4；默认关=能力菜单零新增） ——
# 工作区内白名单工具：catalog.json 条目 kind=local-script、status∈(verified,active)、语言/applies
# 匹配、任务内未禁用且已启用数<TOOL_B_MAX_PER_TASK 才入菜单（Capability id=tool_<id>，R0 observe）。
# 主机执行面五条安全约束（§4.3，硬性前置）：①argv 固定模板（entrypoint+子命令白名单）
# ②args_schema 校验拒路径分隔符与 shell 元字符 ③shell=False cwd=ROOT_SRC 只读
# ④超时≤60s 输出截断 ⑤违规→本任务禁用+记账——缺任一条不得翻开本旗标。
TOOL_B_ENABLED = _flag("MTA_TOOL_B", False)
TOOL_B_MAX_PER_TASK = int(os.environ.get("MTA_TOOL_B_MAX_PER_TASK", "2") or 2)
# —— 阶段 3·件④ 体量预算与分层阅读（2026-12-01 设计方案-阶段3 §5；默认关=主链路逐字节不变） ——
# 分档阈值=重设计提案 §6.2「范围内代码」列（S≤2千行/M 2千–2万/L 2万–10万/XL>10万，
# 阈值实现在 size_profile.profile）；S 档四值=现 AGENT_LOOP_* 常量（关态与 S 档等价）；
# max_seconds 各档维持 600（提案 §6.2 表只变步数/token/观察步，秒预算未变）。
# env MTA_BUDGET_TABLE=整体覆盖 JSON（标定实验用；非法 JSON=诚实回退默认表不炸导入）。
AGENT_LOOP_BUDGET_ENABLED = _flag("MTA_BUDGET", False)
AGENT_LOOP_BUDGET_TIERS = {
    "S":  {"max_steps": 8,  "max_tokens": 30000,  "max_seconds": 600, "observe_cap": 3},
    "M":  {"max_steps": 16, "max_tokens": 80000,  "max_seconds": 600, "observe_cap": 8},
    "L":  {"max_steps": 32, "max_tokens": 200000, "max_seconds": 600, "observe_cap": 16},
    "XL": {"max_steps": 48, "max_tokens": 300000, "max_seconds": 600, "observe_cap": 24},
}
try:
    _budget_table = json.loads(os.environ.get("MTA_BUDGET_TABLE", "") or "")
    if isinstance(_budget_table, dict) and _budget_table:
        AGENT_LOOP_BUDGET_TIERS = _budget_table
except ValueError:
    pass   # 非法 JSON=回退默认表（诚实降级）
# V4（宏观稿附录 B 对码实锤 nodes.py:1049 l4 误用 L3 开关）：独立 L4 开关，
# 默认 False=现状逐字节不变（此前 l4 路线随 LEVELS_L3_ENABLED 联动）
LEVELS_L4_ENABLED = _flag("MTA_LEVELS_L4", False)

# —— 运行级账本（学院达标 T2，2026-11-25 设计稿 §6）：旁路两表 agent_runs/agent_steps，
#    只多写不改任何现有输出；Q1 已拍板（2026-11-25）默认开——纯记账不触发"默认关"
#    惯例要护的可比性，防手动跑/演示忘开旗标丢证据；MTA_RUN_LEDGER=0 仍可关
#    （两表零写入，行为逐字节不变，由 test_ledger_off_zero_writes 锁）——
RUN_LEDGER_ENABLED = _flag("MTA_RUN_LEDGER", True)

# 连接探针（2026-11-08 655/656 锁循环诊断：未提交事务悬挂持锁的运行时定位器，
# 后台线程周期点名 in_transaction 连接的创建栈；默认关=零行为变化）
CONN_PROBE_ENABLED = _flag("MTA_CONN_PROBE", False)

# —— 测试广度增强（docs 任务卡 .autonomous-loop/e9e10_daily/task_card_breadth_5q.md，2026-11-06） ——
# E9 实锤：plan 只看需求文本，条件全挤在核心函数域（task432 的 15 条件全落 password 模块）；
# 降采样纯按优先级保 15 同函数域挤占名额。两层治理（防御矩阵范式）：
# prompt 层=plan 提示词注入源码结构清单+广度纪律（信息提供）；闸层=降采样「15 优先级+≤5 函数域
# 分散补充」总 ≤20（E2E 实锤 20 条=DeepSeek 稳定输出上限）。默认关=提示词与闸行为逐字节不变。
BREADTH_SAMPLING_ENABLED = _flag("MTA_BREADTH", False)

# —— 需求理解与提炼层（2026-11-08：任意形态输入归一——一句话/小白话/任务书 → 测试方向/目标） ——
# 默认关=plan 提示词逐字节不变（消融格：理解层开/关对比输入形态鲁棒性）；产物是策略不是条件
# （test_goals 只当 plan 上下文，测试条件仍必须锚真值清单——闸不放松）。
UNDERSTAND_ENABLED = _flag("MTA_UNDERSTAND", False)

# —— 每任务用例数上限（2026-11-08 用户指令：小步验证跑通整线，勿铺量）——
# 替代硬编码 15（原 15/20=DeepSeek 稳定输出上限实锤，仍可通过 env 上调回 15+）；
# 消融/回归历史口径需要 15 时设 MTA_GEN_MAX_CASES=15。
GEN_MAX_CASES = int(os.environ.get("MTA_GEN_MAX_CASES", "10") or 10)

# —— 四级双轨 P1（L2 集成层，docs/四级双轨测试框架研究规划.md §3.2/§3.5/§11） ——
ROUTE_EXTRACT_V2_ENABLED = _flag("MTA_ROUTE_EXTRACT_V2", False)  # L2 端点降级链补档（2026-12-04）：spec→Go 之后新增源码路由档（Spring 注解/JS·TS 注册行与原生 http 条件/PHP 注册行与前置控制器/无文档 FastAPI 装饰器），确定性正则零 LLM。默认关=验收批（js/java/php 各≥1 格真机）PASS 后再请拍板翻默认；关态下提取链逐字节不变
LEVELS_ENABLED = _flag("MTA_LEVELS", True)   # D9 串行任务接力总开关：True=API 下发在 L1 后自动接力 L2 leg（2026-12-04 用户拍板翻默认开=三包验收批 Q6 PASS：Go 契约轨 2/2 真执行+A1/A2 有消费点；L2 leg 对带 OpenAPI 文档或 Go 路由的项目触发；启动服务分支有 python/go/java/php，js 的 _start_service_js 无调用点；历史只在 python/go 上真跑过（java/php 零执行未验证）。2026-12-04 更正：此前注释写“js/java/php 无 L2 链不受影响”不准确；env=0 可关回）

# —— E6 集成层消融三开关（S0，2026-10-31；默认 True=全轨，消融格 L2E1/L2E2/L2E3 逐个关） ——
L2_BLACKBOX_ENABLED = True   # 黑盒轨：契约确定性用例+需求断言用例（False=只留白盒/顺序场景）
L2_WHITEBOX_ENABLED = True   # 白盒轨：调用图+顺序场景（False=只留黑盒契约用例）
TRACE_ENABLED = True         # 跨级溯源确定性建链（False=build_task_traces 返回空+gaps 标注）
L2_SERVICE_PORT = 8000       # v0 单容器：被测服务与测试执行同容器，localhost 端口
L2_SERVICE_WAIT_S = 30       # 服务健康检查等待上限（秒）

# —— 失败归因三闸 v1（11.4 恢复计划 §3；研究先行引用见 skills/attribution.py 模块头） ——
# 生产接线（2026-11-05，开源调研：SWE-bench harness 同思路——开关经环境变量进入评估
# 环境而非改代码默认值）：代码默认保持关（526 基线保护），真实任务一键开启=
# MTA_ENV_GATE=1 / MTA_DIFF_GATE=1 / MTA_FLAKY_RERUNS=3
ENV_GATE_ENABLED = _flag("MTA_ENV_GATE", False)     # 环境闸：首轮真实用例前跑金丝雀（框架/IO 自检），失败 fail-fast 判环境无效
DIFF_GATE_ENABLED = _flag("MTA_DIFF_GATE", False)   # 差分闸：疑似产品缺陷在对照 ref 复跑失败子集（2×2 判定；要求工作区 .git）
DIFF_GATE_REF = "HEAD~1"    # 差分闸对照 ref（基准场景可指向已知 fix 提交）
FLAKY_RERUNS = int(os.environ.get("MTA_FLAKY_RERUNS", "0") or 0)
# 连跑：>0 时疑似产品缺陷终判前同命令连跑 N 次，结果不一致在 stop_reason 标 flaky

# —— LLM 本地备胎（2026-11-07；用户定调"离线模型作为 token 耗尽的备用品"） ——
# 定位=演示/开发兜底，不是数据生产（本地 4B 质量与 DeepSeek 有实测差距，混入实验数据会破坏可比性）。
# 只对 API 侧余额耗尽（402 类）降级；自家 token 停车线的预算停止不降级（实验预注册边界）。
# 前置：ollama serve 已启动 + 备胎模型就绪（qwen3-4b-inst-test，见 docker/ollama/Modelfile.qwen3-instruct-test）
LLM_FALLBACK_ENABLED = _flag("MTA_LLM_FALLBACK", False)   # True=402 时自动降级本地模型继续
LLM_FALLBACK_BASE_URL = os.environ.get("MTA_LLM_FALLBACK_URL", "http://localhost:11434/v1")
LLM_FALLBACK_MODEL = os.environ.get("MTA_LLM_FALLBACK_MODEL", "qwen3-4b-inst-test")
LLM_FALLBACK_TIMEOUT = int(os.environ.get("MTA_LLM_FALLBACK_TIMEOUT", "600") or 600)
LLM_FALLBACK_MAX_TOKENS = int(os.environ.get("MTA_LLM_FALLBACK_MAX_TOKENS", "3000") or 3000)
# gen_tests 输出上限（2026-11-17 卡 2，task1278 三份留档实锤：构造时不传 max_tokens →
# DeepSeek 走默认 ≈4K → Java 冗长用例 25-30KB 处截断 → 0 生成熔断；8192=deepseek-chat
# 硬上限，冗长 Java 代码（静态夹具类）单轮可到 25KB+）。截断兜底另见 _salvage_json_output。
LLM_GEN_MAX_TOKENS = int(os.environ.get("MTA_LLM_GEN_MAX_TOKENS", "8192") or 8192)

# —— 环境自适应 recipe（任务F / 2026-11-02，docs/环境自适应调研与设计.md §6） ——
RECIPE_ENABLED = False              # 默认关：关=EXEC_LANGUAGES 旧路径逐字节不变（可回滚）
DB_SIDECAR_ENABLED = _flag("MTA_DB_SIDECAR", False)   # 默认关（2026-11-15 卡 6：服务端库
# 自动拉起 sidecar——检测✓+sidecar✓中间接线✗补齐；开=pg/mysql 家族自动起同网络栈
# sidecar（testcontainers 同 pod 语义，被测容器 127.0.0.1 直通），E9 大批量跑勿开）
RECIPE_MAX_BUILD_S = 900            # 单次镜像构建超时（秒）
RECIPE_MAX_DOCKERFILE_LINES = 40    # Dockerfile 行数预算（>此值拒）
RECIPE_MAX_IMAGE_MB = 2048          # 镜像大小预算（构建后 inspect 校验）
RECIPE_REPAIR_ROUNDS = 2            # 构建失败自修复轮数上限（失败日志回灌提案）
# 基础镜像池：recipe 只能从这里选（LLM 不得自造镜像名）
RECIPE_IMAGE_POOL = {
    "python": {"3.9": "python:3.9-slim", "3.10": "python:3.10-slim",
               "3.11": "python:3.11-slim", "3.12": "python:3.12-slim",
               "3.13": "python:3.13-slim"},
    "javascript": {"18": "node:18-bookworm-slim", "20": "node:20-bookworm-slim",
                   "22": "node:22-bookworm-slim"},
    "go": {"1.27": "golang:1.27", "1.26": "golang:1.26", "1.25": "golang:1.25",
           "1.24": "golang:1.24", "1.22": "golang:1.22", "1.21": "golang:1.21"},
    "php": {"8.3": "php:8.3-cli", "8.4": "php:8.4-cli"},
}
# 辅助镜像清单（镜像管理动态化 2026-11-07）：sidecar/recipe 基础池等「仅展示」镜像——
# 接入方式：可自动构建的注册进 IMAGE_BUILD_CTX（buildable=true）；仅作依赖/基础镜像
# 的进本清单（buildable=false，页面显示存在状态、无构建按钮）
AUX_IMAGES = ["mariadb:11", "postgres:16"] + sorted(
    {v for pool in RECIPE_IMAGE_POOL.values() for v in pool.values()})

# 允许的安装命令前缀（正则全匹配；其余一律拒绝——LLM 不能写任意命令）
RECIPE_ALLOWED_INSTALL = [
    r"pip install -r [A-Za-z0-9._/\-]+",
    r"pip install --no-cache-dir -r [A-Za-z0-9._/\-]+",
    r"pip install \.(\[dev\])?",
    r"pip install --no-cache-dir \.(\[dev\])?",
    r"pip install (pytest|coverage|pytest-cov|pytest-mock|pytest-asyncio|httpx|requests|hypothesis)(==[\w.]+)?",
    r"pip install poetry && poetry install( --no-root)?",
    r"npm ci",
    r"npm install --no-save --ignore-scripts( jest)?",
    r"npm install --ignore-scripts",
    # 测试工具链组合（多个白名单包一起装；仍限定在固定包集合内，不含任意第三方）
    r"pip install ((pytest|pytest-cov|coverage|pytest-mock|pytest-asyncio|hypothesis|"
    r"httpx|requests)( (pytest|pytest-cov|coverage|pytest-mock|pytest-asyncio|"
    r"hypothesis|httpx|requests))*)",
    r"yarn install --frozen-lockfile --ignore-scripts",
    r"pnpm install --frozen-lockfile --ignore-scripts",
]
