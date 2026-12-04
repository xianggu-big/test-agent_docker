-- ============================================================================
-- 第5层·数据层 v1（SQLite 方言）
-- 毕设：《基于大模型 Agent 与容器技术的自动化软件测试方法研究》
--
-- 约定：
--   * 方言 SQLite（借用 Multi-tool Agent Runtime MVP 的 better-sqlite3 同步 API）
--   * 时间统一 TEXT ISO8601（UTC）；比值/覆盖率用 REAL（0~1）；耗时毫秒 INTEGER
--   * 枚举用 TEXT + CHECK，不建字典表（本科规模，简单优先）
--   * 外键运行时开启：PRAGMA foreign_keys = ON
--   * 覆盖学院要求：≥7 张表，且含 智能体 / 会话 / 工具 / 日志 / 评测 —— 本稿 24 张
--     （18 张 L1 全链路 + 19-22 张四级双轨 P1/P2：test_levels / interface_endpoints / call_edges / scenario_cases
--      + 第 23 张 review_decisions：AI 代审/人工审查决策台账，决策必须结构化+可解释
--      + 第 24 张 test_case_results：逐用例执行结果（实时执行看板数据源）)
-- ============================================================================

PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

-- 1) 用户与权限（管理员 admin / 开发者 developer / 调用者 caller）
CREATE TABLE IF NOT EXISTS users (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  username      TEXT NOT NULL UNIQUE,
  password_hash TEXT NOT NULL,
  role          TEXT NOT NULL DEFAULT 'caller'
                CHECK (role IN ('admin','developer','caller')),
  created_at    TEXT NOT NULL DEFAULT (datetime('now'))
);

-- 2) 项目（一次测试的对象仓库；语言占比判定结果落在这里）
CREATE TABLE IF NOT EXISTS projects (
  id               INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id          INTEGER NOT NULL REFERENCES users(id),
  repo_url         TEXT NOT NULL,
  name             TEXT NOT NULL,
  primary_language TEXT,                 -- 主语言（占比最高且 ≥ 阈值 10%）
  language_ratios  TEXT,                 -- JSON：{"python":0.72,"java":0.11,"other":0.17}
  clone_status     TEXT NOT NULL DEFAULT 'pending'
                   CHECK (clone_status IN ('pending','ok','failed')),
  repo_key         TEXT,                 -- B2 项目归一键（normalize_repo_key：本地路径 resolve+normcase / URL 去 .git 小写 host）
  created_at       TEXT NOT NULL DEFAULT (datetime('now'))
);

-- 3) 模块（多模块拆分与分级策略：<10% 语言 static_only，不拉执行镜像）
CREATE TABLE IF NOT EXISTS modules (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id INTEGER NOT NULL REFERENCES projects(id),
  path       TEXT NOT NULL,
  language   TEXT NOT NULL,
  loc        INTEGER NOT NULL DEFAULT 0,
  strategy   TEXT NOT NULL DEFAULT 'skip'
             CHECK (strategy IN ('full','static_only','skip')),
  UNIQUE (project_id, path)
);

-- 4) 测试任务（一次端到端测试 = 一条任务；状态机与界面进度条一一对应）
CREATE TABLE IF NOT EXISTS test_tasks (
  id               INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id       INTEGER NOT NULL REFERENCES projects(id),
  user_id          INTEGER NOT NULL REFERENCES users(id),
  requirement_text TEXT,                              -- 用户自然语言需求
  coverage_target  REAL,                              -- 准出标准：分析阶段冻结（如 0.70），decide 只认任务行的值
  status           TEXT NOT NULL DEFAULT 'queued'
                   CHECK (status IN ('queued','cloning','analyzing','provisioning',
                                     'generating','running','reporting',
                                     'ready_for_review',
                                     'done','failed','cancelled')),
  confirmed        INTEGER NOT NULL DEFAULT 0,        -- 确认门：0 = 禁止下发；两阶段任务确认=授权启动阶段一
  auto_prepare     INTEGER NOT NULL DEFAULT 0,        -- 沙箱自适应：1 = 开局自动拉取/构建执行镜像（模式③）
  two_stage        INTEGER NOT NULL DEFAULT 0,        -- 两阶段人机协作：1 = 确认后先跑准备阶段（克隆/摸底/考纲/出题），停在 ready_for_review 等审查
  verify_mode      INTEGER NOT NULL DEFAULT 0,        -- A2 验证任务冻结（2026-11-20）：1 = 修复验证任务，用例集全程只读——执行图禁生成/剪除/重写/回炉（同卷比较前提）
  ai_reviewer      TEXT NOT NULL DEFAULT 'off'
                   CHECK (ai_reviewer IN ('off','hybrid','auto')),  -- AI 代审三模式（docs/AI代审设计-20261031.md）
  confirmed_by     TEXT,                              -- 满足确认门的主体：用户 id 或 agent:reviewer-<session>（AI 代审，问责链）
  confirmed_at     TEXT,
  error            TEXT,
  created_at       TEXT NOT NULL DEFAULT (datetime('now')),
  updated_at       TEXT NOT NULL DEFAULT (datetime('now'))
);

-- 5) 智能体会话（Test Agent / Planner / Evaluator 各一轮编排 = 一条会话）
CREATE TABLE IF NOT EXISTS agent_sessions (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id    INTEGER NOT NULL REFERENCES test_tasks(id),
  agent_role TEXT NOT NULL DEFAULT 'test_agent'
             CHECK (agent_role IN ('test_agent','planner','evaluator')),
  started_at TEXT NOT NULL DEFAULT (datetime('now')),
  ended_at   TEXT
);

-- 6) 会话消息（智能体多轮交互证据；答辩演示「多轮规划/判读」就查这张表）
CREATE TABLE IF NOT EXISTS agent_messages (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id INTEGER NOT NULL REFERENCES agent_sessions(id),
  seq        INTEGER NOT NULL,           -- 会话内序号，前端按 seq 增量渲染
  role       TEXT NOT NULL CHECK (role IN ('system','assistant','user','tool')),
  content    TEXT NOT NULL,
  tokens     INTEGER,
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  UNIQUE (session_id, seq)
);

-- 7) 测试脚本插件与版本（固定框架 + 可插拔用例；版本不可变，确认后才能下发）
CREATE TABLE IF NOT EXISTS test_scripts (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id      INTEGER NOT NULL REFERENCES test_tasks(id),
  module_id    INTEGER REFERENCES modules(id),
  framework    TEXT NOT NULL,             -- pytest / junit5
  version      INTEGER NOT NULL DEFAULT 1,
  filename     TEXT,                      -- 工作区文件名（test_gen_r1.py / test_gen_fb1.py…）：布考场按审查结论重建文件的键
  content      TEXT NOT NULL,             -- 脚本全文（含固定框架 + 已插入用例）
  content_hash TEXT NOT NULL,
  confirmed_by INTEGER REFERENCES users(id),
  confirmed_at TEXT,
  created_at   TEXT NOT NULL DEFAULT (datetime('now')),
  UNIQUE (task_id, module_id, version)
);

-- 8) 用例库（内置 builtin / AI 生成 ai / 外部导入 imported 三来源统一入库）
CREATE TABLE IF NOT EXISTS test_cases (
  id             INTEGER PRIMARY KEY AUTOINCREMENT,
  script_id      INTEGER NOT NULL REFERENCES test_scripts(id),
  source         TEXT NOT NULL CHECK (source IN ('builtin','ai','imported')),
  name           TEXT NOT NULL,
  method         TEXT,                        -- 测试方法标签：等价类/边界值/判定表/覆盖/错误推测
  content        TEXT NOT NULL,
  priority       TEXT,                        -- 六要素：重要级别（对应用户需求优先级）
  input          TEXT,                        -- 六要素：测试输入条件
  steps          TEXT,                        -- 六要素：操作步骤
  expected       TEXT,                        -- 六要素：预期结果（断言先于执行）
  expected_basis TEXT,                        -- 预期值出处：需求明示/docstring/源码推导/常识（§7 归因证据）
  basis_source   TEXT,                        -- 阶段 2·D1：依据继承留痕 JSON {kind:inherit,hyp,from,resolved_by}（未继承 NULL）
  enabled        INTEGER NOT NULL DEFAULT 1,
  created_at     TEXT NOT NULL DEFAULT (datetime('now'))
);

-- 9) Skill 注册表（Schema、权限、超时 —— 对齐借用框架 ToolRegistry 的约定）
CREATE TABLE IF NOT EXISTS skills (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  name         TEXT NOT NULL UNIQUE,      -- clone_repo / detect_lang / start_container /
                                          -- gen_tests / run_tests / collect_report / ...
  version      TEXT NOT NULL DEFAULT '1.0.0',
  input_schema TEXT NOT NULL,             -- JSON Schema
  risk_level   TEXT NOT NULL DEFAULT 'low'
               CHECK (risk_level IN ('low','medium','high')),
  timeout_ms   INTEGER NOT NULL DEFAULT 60000,
  enabled      INTEGER NOT NULL DEFAULT 1
);

-- 10) Skill 调用日志（工具维度审计 + 成本核算；论文「工具调用成功率」指标数据源）
CREATE TABLE IF NOT EXISTS skill_invocations (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id     INTEGER NOT NULL REFERENCES test_tasks(id),
  skill_id    INTEGER NOT NULL REFERENCES skills(id),
  args_json   TEXT,
  status      TEXT NOT NULL DEFAULT 'running'
              CHECK (status IN ('running','ok','failed','timeout','denied')),
  duration_ms INTEGER,
  tokens      INTEGER,
  error       TEXT,
  created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);

-- 11) 容器任务队列（L4 调度器工作队列 + 资源限额台账）
CREATE TABLE IF NOT EXISTS container_jobs (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id      INTEGER NOT NULL REFERENCES test_tasks(id),
  module_id    INTEGER REFERENCES modules(id),
  image        TEXT NOT NULL,             -- mta-test:py312 / mta-test:jdk17-maven
  priority     INTEGER NOT NULL DEFAULT 5,-- 小值先跑（改动模块/主路径优先）
  status       TEXT NOT NULL DEFAULT 'queued'
               CHECK (status IN ('queued','starting','running','done','failed',
                                 'timeout','cancelled')),
  cpu_limit    REAL NOT NULL DEFAULT 1.0,
  mem_limit_mb INTEGER NOT NULL DEFAULT 1024,
  timeout_at   TEXT,
  container_id TEXT,
  started_at   TEXT,
  finished_at  TEXT
);

-- 12) 测试报告与指标（论文核心实验表：通过率 / 覆盖率 / 缺陷 / 耗时）
CREATE TABLE IF NOT EXISTS test_reports (
  id              INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id         INTEGER NOT NULL REFERENCES test_tasks(id),
  module_id       INTEGER REFERENCES modules(id),
  passed          INTEGER NOT NULL DEFAULT 0,
  failed          INTEGER NOT NULL DEFAULT 0,
  skipped         INTEGER NOT NULL DEFAULT 0,
  coverage_line   REAL,                  -- 0~1，行覆盖率
  coverage_branch REAL,                  -- 0~1，分支覆盖率
  defects         TEXT,                  -- JSON：疑似缺陷清单（文件/行/描述/置信度/分类）
  per_file        TEXT,                  -- JSON：逐文件覆盖率与未覆盖行（B2：覆盖率趋势图与缺口回灌数据源）
  narrative       TEXT,                  -- gen_report 叙述正文（markdown；数字只能来自指标包，E5 审查对象）
  review          TEXT,                  -- JSON：报告二次审查结论 {status, reasons, reviewer}（§3.4 双闸）
  analysis        TEXT,                  -- JSON：AI 缺陷分析与修复建议 {summary, defects[]}（报告概览失败框，按需生成缓存；root_cause/fix 为推测）
  duration_ms     INTEGER,
  created_at      TEXT NOT NULL DEFAULT (datetime('now'))
);

-- 13) 误报/漏报人工标注（正确率闭环：标注回流 → 提示词与规则改进，可写对比实验）
CREATE TABLE IF NOT EXISTS feedback_annotations (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  report_id    INTEGER NOT NULL REFERENCES test_reports(id),
  case_id      INTEGER REFERENCES test_cases(id),
  label        TEXT NOT NULL
               CHECK (label IN ('false_positive','missed','valid','env_issue')),
  note         TEXT,
  annotator_id INTEGER NOT NULL REFERENCES users(id),
  created_at   TEXT NOT NULL DEFAULT (datetime('now'))
);

-- 14) 测试条件（RTM 需求追踪矩阵的条件层：需求 → 测试条件 → 用例 可追溯，防需求变更失控）
CREATE TABLE IF NOT EXISTS test_conditions (
  id              INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id         INTEGER NOT NULL REFERENCES test_tasks(id),
  requirement_ref TEXT,                    -- 需求原文关键句（变更影响分析的反查键）
  condition       TEXT NOT NULL,           -- 可验证的测试条件陈述
  priority        TEXT,                    -- 高/中/低（对应用户需求优先级）
  method_hint     TEXT,                    -- 建议用例设计方法（五方法之一）
  created_at      TEXT NOT NULL DEFAULT (datetime('now'))
);

-- 15) RTM 映射（map_requirements 产物：需求 → 测试条件 → 用例 → 结果 的矩阵快照，每次评估覆盖）
CREATE TABLE IF NOT EXISTS rtm_maps (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id     INTEGER NOT NULL REFERENCES test_tasks(id),
  report_id   INTEGER REFERENCES test_reports(id),
  source      TEXT NOT NULL DEFAULT 'heuristic'
              CHECK (source IN ('llm','heuristic')),
  matrix      TEXT NOT NULL,             -- JSON：[{condition_id, condition, priority, cases, status}]
  created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);

-- 16) 评估轮次台账（P1-③ 根修：R-Loop 每轮评估的结构化落库。此前每轮 passed/failed/
--     覆盖率/判定只存 agent_messages 叙述消息，collect_metrics 靠正则解析散文取轨迹，
--     措辞一变轨迹即静默清空；本表为轨迹唯一真源，叙述消息仅留人读）
CREATE TABLE IF NOT EXISTS evaluation_rounds (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id       INTEGER NOT NULL REFERENCES test_tasks(id),
  level         TEXT NOT NULL DEFAULT 'L1', -- 级别维度（四级双轨）：L1 存量行为不变（默认 L1），L2 评估写 'L2'
  round_no      INTEGER NOT NULL,         -- 本轮编号（重跑从 1 重新计，delete-first 整体替换）
  passed        INTEGER NOT NULL DEFAULT 0,
  failed        INTEGER NOT NULL DEFAULT 0,
  skipped       INTEGER NOT NULL DEFAULT 0,
  coverage_line REAL,                     -- 0~1，行覆盖率（无覆盖率数据时 NULL）
  verdict       TEXT,                     -- R-Loop 判定：pass / repair_gen / repair_env / stop
  failure_kind  TEXT,                     -- 归因分类：use_case / env / product / none
  stop_reason   TEXT,
  fingerprint   TEXT,                     -- 失败指纹（熔断判定的输入，留档可复现）
  created_at    TEXT NOT NULL DEFAULT (datetime('now'))
);

-- 17) 复杂度热点快照（W4：analyze 阶段 radon 确定性扫描落库，报告指标"复杂度热点
--     未覆盖"由本表 × test_reports.per_file 在读取时确定性求值——覆盖状态随每份
--     报告的覆盖数据而变，属派生量不回写本表；任务重跑 delete-first 整体替换）
CREATE TABLE IF NOT EXISTS complexity_hotspots (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id    INTEGER NOT NULL REFERENCES test_tasks(id) ON DELETE CASCADE,
  file       TEXT NOT NULL,               -- workspace 相对路径（POSIX 风格，与 per_file 同口径）
  name       TEXT NOT NULL,               -- 函数/方法名
  complexity INTEGER NOT NULL,            -- V(G) 圈复杂度（radon）
  rank       TEXT NOT NULL,               -- radon 六级制 A-F（入库均为热点 rank≥C）
  lineno     INTEGER NOT NULL,            -- 函数起始行（与 per_file.missing 交叉判覆盖）
  created_at TEXT NOT NULL DEFAULT (datetime('now')),
  UNIQUE(task_id, file, name)
);

-- 18) LLM 调用成本台账（P1-E：每次真实 LLM 调用一行，token 用量落库。覆盖全部
--     7 个调用点——节点直调（plan）与 skill func 内调用（gen_tests 主生成/方案C
--     补生成/rewrite 重写/RTM 映射/报告叙述/报告审查）；论文成本-质量曲线、
--     "每检出 1 个缺陷的 token 成本"的数据源。usage 缺失（fake-LLM/降级链路）
--     不落行——诚实不记 0；追加行不 delete-first：跨轮次/回炉的成本累积即口径）
CREATE TABLE IF NOT EXISTS llm_calls (
  id                INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id           INTEGER NOT NULL REFERENCES test_tasks(id) ON DELETE CASCADE,
  phase             TEXT NOT NULL,           -- plan / gen_tests / refill / rewrite / map_rtm / gen_report / review_report
  prompt_tokens     INTEGER NOT NULL,
  completion_tokens INTEGER NOT NULL,
  total_tokens      INTEGER NOT NULL,        -- = prompt + completion（langchain usage_metadata 原值，缺失时按和补）
  model             TEXT,                    -- config.DEEPSEEK_MODEL 快照（成本换算需按模型计价）
  truncated         INTEGER NOT NULL DEFAULT 0,  -- 任务卡-H 对账闸：实际 prompt_tokens ≥ num_ctx×0.95 时置 1
                                                 -- （本地端点 KV 溢出 CPU=5 倍掉速，打标供归因与预算治理）
  created_at        TEXT NOT NULL DEFAULT (datetime('now'))
);

-- 19) 测试级别台账（四级双轨 D9：level_supervisor 串行接力的账本——每任务×级别一行，
--     上一级 leg 的 id 经 trace_from 串成追溯链头；summary 由确定性代码写本级指标摘要）
CREATE TABLE IF NOT EXISTS test_levels (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id     INTEGER NOT NULL REFERENCES test_tasks(id) ON DELETE CASCADE,
  level       TEXT NOT NULL CHECK (level IN ('L1','L2','L3','L4')),
  strategy    TEXT NOT NULL DEFAULT 'full',   -- full / semi_auto / assist / degraded（D4 降级时如实标）
  status      TEXT NOT NULL DEFAULT 'queued'
              CHECK (status IN ('queued','running','done','failed','skipped','cancelled')),
  verdict     TEXT,                           -- 本级终判（pass/stop/...，不跨级改判）
  stop_reason TEXT,
  trace_from  INTEGER REFERENCES test_levels(id),  -- 接力来源（上一级 leg id），跨级 RTM 溯源链头
  summary     TEXT,                           -- JSON：本级指标摘要（端点覆盖/契约违背/场景通过率…）
  started_at  TEXT,
  finished_at TEXT,
  created_at  TEXT NOT NULL DEFAULT (datetime('now')),
  UNIQUE (task_id, level)
);

-- 20) 接口端点清单（L2 黑盒轨输入：D4 降级链产物——①自带 OpenAPI spec 解析（P1）
--     ②框架路由 AST 提取（P2）③诚实降级不入行；source 记录提取路径供归因与消融）
CREATE TABLE IF NOT EXISTS interface_endpoints (
  id              INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id         INTEGER NOT NULL REFERENCES test_tasks(id) ON DELETE CASCADE,
  method          TEXT NOT NULL,              -- GET/POST/PUT/DELETE/PATCH
  path            TEXT NOT NULL,              -- /orders/{id}
  operation_id    TEXT,                       -- spec 的 operationId（FastAPI 默认值可反查 handler 函数名）
  params          TEXT,                       -- JSON：path/query 参数表（含 schema）
  request_schema  TEXT,                       -- JSON：requestBody schema（$ref 已确定性展开）
  response_schema TEXT,                       -- JSON：首个 2xx 响应 schema（$ref 已展开）
  source          TEXT NOT NULL DEFAULT 'spec'
                  -- 2026-11-15 扩：go_route/go_swag 提取来源（11-11/12 接入时漏扩
                  -- CHECK→落库 IntegrityError→Go L2 诚实降级 no_spec，矩阵最后一格被卡）
                  -- 2026-12-04 再扩：java_route/js_route/php_route/py_route 源码路由四档
                  --（同型第二次踩：枚举不扩=新语言 L2 腿被 CHECK 挡成"无端点提取路径"）
                  CHECK (source IN ('spec','ast','llm','go_route','go_swag',
                                    'java_route','js_route','php_route','py_route')),
  created_at      TEXT NOT NULL DEFAULT (datetime('now')),
  UNIQUE (task_id, method, path)
);

-- 21) 调用边快照（L2 白盒轨：AST 确定性调用图——端点 handler 为根（caller 记 route:METHOD /path），
--     callee 为被调函数，depth 为距 handler 的调用深度；接口顺序约束场景的生成依据）
CREATE TABLE IF NOT EXISTS call_edges (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id    INTEGER NOT NULL REFERENCES test_tasks(id) ON DELETE CASCADE,
  caller     TEXT NOT NULL,                   -- 'route:POST /orders' 或 'module.func'
  callee     TEXT NOT NULL,
  depth      INTEGER NOT NULL DEFAULT 1,      -- 距 handler 深度（route 行 depth=1）
  file       TEXT,                           -- 被调函数定义所在文件（workspace 相对路径）
  lineno     INTEGER,                        -- 被调函数定义起始行（跨级溯源代码位置）
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- 常用查询索引
CREATE INDEX IF NOT EXISTS idx_tasks_status     ON test_tasks(status);
CREATE INDEX IF NOT EXISTS idx_tasks_project    ON test_tasks(project_id);
CREATE INDEX IF NOT EXISTS idx_msgs_session     ON agent_messages(session_id, seq);
CREATE INDEX IF NOT EXISTS idx_invocations_task ON skill_invocations(task_id);
CREATE INDEX IF NOT EXISTS idx_jobs_status      ON container_jobs(status, priority);
CREATE INDEX IF NOT EXISTS idx_reports_task     ON test_reports(task_id);
CREATE INDEX IF NOT EXISTS idx_feedback_report  ON feedback_annotations(report_id);
CREATE INDEX IF NOT EXISTS idx_conditions_task  ON test_conditions(task_id);
CREATE INDEX IF NOT EXISTS idx_rtm_task         ON rtm_maps(task_id);
CREATE INDEX IF NOT EXISTS idx_eval_rounds_task ON evaluation_rounds(task_id);
CREATE INDEX IF NOT EXISTS idx_llm_calls_task   ON llm_calls(task_id);
CREATE INDEX IF NOT EXISTS idx_levels_task      ON test_levels(task_id);
CREATE INDEX IF NOT EXISTS idx_endpoints_task   ON interface_endpoints(task_id);
CREATE INDEX IF NOT EXISTS idx_call_edges_task  ON call_edges(task_id);

-- 22) L3/L4 业务流场景（半自动：冒烟自动判定 + 失败人工介入 D5；L4 预留 G/W/T）
CREATE TABLE IF NOT EXISTS scenario_cases (
  id              INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id         INTEGER NOT NULL REFERENCES test_tasks(id) ON DELETE CASCADE,
  level           TEXT NOT NULL DEFAULT 'L3' CHECK (level IN ('L3','L4')),
  title           TEXT NOT NULL,
  requirement_ref TEXT,
  steps           TEXT NOT NULL,           -- JSON: [{method,path,body?,expect_status?},...]
  expected        TEXT,                    -- 场景预期（业务叙述）
  gwt             TEXT,                    -- JSON: {given,when,then}（L4 预留）
  status          TEXT NOT NULL DEFAULT 'pending'
                  CHECK (status IN ('pending','auto_pass','pending_confirm',
                                    'confirmed_pass','confirmed_defect','confirmed_scenario')),
  last_result     TEXT,                    -- JSON: 最近一次冒烟执行结果摘要
  actual_note     TEXT,                    -- 人工确认记录的实际表现
  confirmed_by    INTEGER REFERENCES users(id),
  confirmed_at    TEXT,
  created_at      TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_scenarios_task ON scenario_cases(task_id, level);

-- 23) AI 代审/人工审查决策台账（docs/AI代审设计-20261031.md：决策必须结构化+可解释，
--     reasoning 必须引用证据——条件编号/断言类型/覆盖缺口，静态闸校验防 vibes 审查）
CREATE TABLE IF NOT EXISTS review_decisions (
  id             INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id        INTEGER NOT NULL REFERENCES test_tasks(id),
  decision       TEXT NOT NULL
                 CHECK (decision IN ('approve','reject','regenerate','insert')),
  target         TEXT,                   -- 决策对象：任务级准入='task' / 用例名 / '用例集' / 缺失行为描述
  reasoning      TEXT NOT NULL,          -- 审查理由（像人写审查意见：为什么通过/删除/再生成/插入）
  evidence       TEXT,                   -- JSON：{condition_ids:[...], risk_points/notes}
  reviewer_role  TEXT NOT NULL DEFAULT 'ai_proxy'
                 CHECK (reviewer_role IN ('ai_proxy','human')),
  round          INTEGER NOT NULL DEFAULT 1,
  created_at     TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_review_decisions_task ON review_decisions(task_id);

-- 24) 逐用例执行结果（任务C/2026-11-01：实时执行看板——每轮跑完逐用例落库，
--     前端轮询展示；pytest --junitxml / jest --json 确定性解析，零 LLM）
CREATE TABLE IF NOT EXISTS test_case_results (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id      INTEGER NOT NULL REFERENCES test_tasks(id),
  round_no     INTEGER NOT NULL DEFAULT 1,
  level        TEXT NOT NULL DEFAULT 'L1',
  nodeid       TEXT NOT NULL,             -- pytest path::name / jest fullName
  name         TEXT NOT NULL,             -- 剥路径的用例名（与 test_cases.name 对齐判 origin）
  status       TEXT NOT NULL
               CHECK (status IN ('passed','failed','error','skipped')),
  duration_ms  INTEGER,
  message      TEXT,                      -- 失败/错误消息摘要（截断存档）
  origin       TEXT NOT NULL DEFAULT 'generated'
               CHECK (origin IN ('generated','repo')),
  created_at   TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_case_results_task ON test_case_results(task_id, round_no);

-- 25) 执行队列（B1/2026-11-02：container_jobs 台账非真队列——并发下发多任务同时跑，
--     容器互挤 + SQLite 写竞争。本表=真队列：单 worker 串行消费，重启可恢复）
CREATE TABLE IF NOT EXISTS exec_queue (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id     INTEGER NOT NULL REFERENCES test_tasks(id),
  kind        TEXT NOT NULL CHECK (kind IN ('prep','exec','auto')),
  status      TEXT NOT NULL DEFAULT 'queued'
              CHECK (status IN ('queued','running','done','failed','cancelled')),
  enqueued_at TEXT NOT NULL DEFAULT (datetime('now')),
  started_at  TEXT,
  finished_at TEXT,
  error       TEXT
);
CREATE INDEX IF NOT EXISTS idx_exec_queue_status ON exec_queue(status, id);
CREATE INDEX IF NOT EXISTS idx_exec_queue_task ON exec_queue(task_id);

-- 26) 环境 recipe 台账（任务F/2026-11-02）：探测→配方→校验→构建→自检全链留痕，
--     供应链可审计（同 review_decisions 纪律）；source=deterministic|llm，stage 记录死在哪一步
CREATE TABLE IF NOT EXISTS image_recipes (
  id          INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id     INTEGER NOT NULL REFERENCES test_tasks(id),
  source      TEXT NOT NULL DEFAULT 'deterministic'
              CHECK (source IN ('deterministic','llm','user')),
  recipe      TEXT NOT NULL,          -- JSON 原文（含 evidence.detected_from）
  image_tag   TEXT,
  status      TEXT NOT NULL DEFAULT 'pending'
              CHECK (status IN ('pending','built','failed','rejected')),
  stage       TEXT,                   -- validate/dockerfile/build/health/done
  error       TEXT,
  created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_image_recipes_task ON image_recipes(task_id);

-- 24) 登录/使用记录（个人信息页：登录、退出、注册、失败尝试；任务 4）
CREATE TABLE IF NOT EXISTS login_events (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  user_id    INTEGER REFERENCES users(id),
  username   TEXT NOT NULL,            -- 冗余存名（用户被删仍可读）
  event      TEXT NOT NULL CHECK (event IN ('login','logout','register','failed')),
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_login_events_user ON login_events(user_id, created_at);

-- 28) 应用运行时日志分档（黑盒能力补齐阶段1：被测服务进程 stdout/stderr 独立采集——
--     容器内重定向 /work/logs/app.log，docker logs 兜底；确定性正则按语言解析错误/警告行，
--     LLM 只在 log_analyze 做摘要且必须引用 line_no，日志原文可追溯）
CREATE TABLE IF NOT EXISTS app_logs (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id    INTEGER NOT NULL REFERENCES test_tasks(id),
  round_no   INTEGER NOT NULL DEFAULT 1,   -- 按轮分档；服务启动失败发生在用例执行前，记 round 1
  level      TEXT NOT NULL CHECK (level IN ('error','warn')),
  kind       TEXT NOT NULL,                -- python_traceback/python_exception/java_exception/java_stack/
                                           -- java_caused_by/go_panic/go_goroutine/node_rejection/node_error/
                                           -- error_log/warn_log
  line_no    INTEGER NOT NULL,             -- 日志文件内 1-based 行号（证据可追溯）
  message    TEXT NOT NULL,                -- 行内容裁剪（≤300 字符）
  raw_line   TEXT NOT NULL,                -- 原始行（逐字）
  source     TEXT NOT NULL CHECK (source IN ('file','docker_logs')),
  log_path   TEXT,                         -- 宿主侧快照路径 data/workspaces/<tid>/logs/app_r<N>.log
  log_lines  INTEGER NOT NULL DEFAULT 0,   -- 本轮采集时日志总行数（log_analyze 引用闸的合法域上界）
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_app_logs_task_round ON app_logs(task_id, round_no);

-- 第 29 表：db_assert 断言台账（黑盒能力补齐阶段2）——LLM 生成验证 SQL 经只读闸
-- （sqlglot 白名单 SELECT/SHOW，任一语句违规整案剔除）后在 DB sidecar 容器内执行的
-- 结构化结果。幂等口径与 app_logs 一致：round≤1 清全任务、round>1 清同轮。
CREATE TABLE IF NOT EXISTS db_asserts (
  id              INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id         INTEGER NOT NULL REFERENCES test_tasks(id),
  round_no        INTEGER NOT NULL DEFAULT 1,
  sidecar         TEXT NOT NULL,               -- sidecar 容器名（证据可追溯）
  engine          TEXT NOT NULL CHECK (engine IN ('mariadb','postgres')),
  sql_text        TEXT NOT NULL,               -- 送闸 SQL 原文（注入形态留痕的依据）
  verdict         TEXT NOT NULL CHECK (verdict IN ('passed','failed','rejected')),
  row_count       INTEGER,                     -- passed 时结果行数
  error           TEXT NOT NULL DEFAULT '',    -- failed 时 DB 侧错误（截断 ≤500）
  rejected_reason TEXT NOT NULL DEFAULT '',    -- rejected 时闸门拒绝理由（语句类型可审计）
  elapsed_ms      INTEGER NOT NULL DEFAULT 0,
  created_at      TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_db_asserts_task_round ON db_asserts(task_id, round_no);

-- 第 30 表：ui_assert 断言台账（黑盒能力补齐阶段3）——UI 操作序列经双闸
-- （动作 schema 闸+selector 真值闸，虚构元素整案剔除）后在 Playwright 容器内
-- 真实执行的结构化结果（场景级 junitxml 权威判定 + 步骤级逐步 verdict）。
-- 幂等口径与 app_logs/db_asserts 一致：round≤1 清全任务、round>1 清同轮。
CREATE TABLE IF NOT EXISTS ui_asserts (
  id              INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id         INTEGER NOT NULL REFERENCES test_tasks(id),
  round_no        INTEGER NOT NULL DEFAULT 1,
  scenario        TEXT NOT NULL,               -- 场景名（LLM 生成，过闸后原样留痕）
  step_no         INTEGER NOT NULL DEFAULT 0,  -- 0=场景级（junit 权威判定），≥1=步骤级
  action          TEXT NOT NULL,               -- scene/goto/click/fill/expect_visible/expect_text/gate
  selector        TEXT NOT NULL DEFAULT '',    -- 步骤 selector 原文（虚构留痕的依据）
  verdict         TEXT NOT NULL CHECK (verdict IN ('passed','failed','rejected')),
  error           TEXT NOT NULL DEFAULT '',    -- failed 时错误消息（截断 ≤500）
  screenshot_path TEXT NOT NULL DEFAULT '',    -- 步骤/场景截图（证据可追溯）
  trace_path      TEXT NOT NULL DEFAULT '',    -- 每场景 trace.zip（Playwright trace viewer）
  rejected_reason TEXT NOT NULL DEFAULT '',    -- rejected 时闸门拒绝理由（双闸可审计）
  elapsed_ms      INTEGER NOT NULL DEFAULT 0,
  created_at      TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_ui_asserts_task_round ON ui_asserts(task_id, round_no);

-- 第 31 表：grpc_assert 断言台账（黑盒能力补齐阶段4）——LLM 构造的 RPC 调用经
-- method 闸（service+method 必须命中 proto 清单，虚构整条剔除）后经 grpcurl 容器内
-- 真实调用的结构化结果。幂等口径与 db_asserts/ui_asserts 一致：round≤1 清全任务、
-- round>1 清同轮。
CREATE TABLE IF NOT EXISTS grpc_asserts (
  id               INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id          INTEGER NOT NULL REFERENCES test_tasks(id),
  round_no         INTEGER NOT NULL DEFAULT 1,
  service          TEXT NOT NULL,               -- proto service 名（闸门核验键）
  method           TEXT NOT NULL,               -- rpc 方法名（虚构留痕的依据）
  request_json     TEXT NOT NULL DEFAULT '',    -- 请求 JSON 原文（可追溯）
  verdict          TEXT NOT NULL CHECK (verdict IN ('passed','failed','rejected')),
  response_excerpt TEXT NOT NULL DEFAULT '',    -- passed 时响应 JSON 摘要（截断 ≤500）
  error            TEXT NOT NULL DEFAULT '',    -- failed 时 grpcurl 错误（截断 ≤500）
  rejected_reason  TEXT NOT NULL DEFAULT '',    -- rejected 时闸门拒绝理由（可审计）
  elapsed_ms       INTEGER NOT NULL DEFAULT 0,
  created_at       TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_grpc_asserts_task_round ON grpc_asserts(task_id, round_no);

-- 第 32 表：app_settings 应用级设置（任务卡-LLM模型选择-20261108）——key-value 单行
-- 存储，当前仅 'llm_profile'（provider/base_url/model/key_env JSON）。铁律：只存
-- key 所在环境变量的"名字"，永不存 key 本体（SQLite 文件会进备份/交接，明文密钥=泄漏面）。
-- 无行=默认 deepseek（config 现值），老任务/老测试零感知。
CREATE TABLE IF NOT EXISTS app_settings (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  key        TEXT NOT NULL UNIQUE,               -- 'llm_profile'
  value      TEXT NOT NULL,                      -- profile JSON（provider/base_url/model/key_env）
  updated_by TEXT NOT NULL DEFAULT '',
  updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- 第 33 表：route_plan 测试路线编排（多测试路线编排 期 A，2026-11-09）——每任务对
-- 全部候选路线各落一行：通过前置条件的 selected=1，被剔除的也记录原因（可审计）。
-- MTA_ROUTER=1 时由确定性路由器写入；LLM 只能在通过前置条件的候选集内排序/给理由。
CREATE TABLE IF NOT EXISTS route_plan (
  id         INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id    INTEGER NOT NULL REFERENCES test_tasks(id),
  route_id   TEXT NOT NULL,                    -- 路线 id（routes.ROUTES）
  selected   INTEGER NOT NULL DEFAULT 0,       -- 1=通过前置条件可选；0=被剔除
  reason     TEXT NOT NULL DEFAULT '',         -- 选/不选的理由（审计口径）
  priority   INTEGER NOT NULL DEFAULT 50,      -- 同通过集内排序（小者优先）
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_route_plan_task ON route_plan(task_id);

-- ============================================================================
-- 第 34 表：module_profiles 模块级画像与策略建议（任务卡-E A 版，2026-11-09）
-- ----------------------------------------------------------------------------
-- 只做"看与建议"，不改执行链（B 版=按模块限定 generate/run，列未来工作）。
-- 每项目多行：path=真实模块目录（posix 相对路径）；模块切分由确定性代码完成
-- （绝不让 LLM 定边界）；建议路线由确定性规则表产生，规则未命中才 LLM 兜底
-- 语义分类一次且理由必须落库（可审计）。MTA_MODULE_PLAN 默认关=analyze 只写
-- path='.' 的整仓行（旧行为逐字节不变）。
CREATE TABLE IF NOT EXISTS module_profiles (
  id              INTEGER PRIMARY KEY AUTOINCREMENT,
  project_id      INTEGER NOT NULL REFERENCES projects(id),
  path            TEXT NOT NULL,                 -- 模块目录（posix 相对路径；'.'=整仓保留行）
  profile_json    TEXT NOT NULL DEFAULT '{}',    -- 9 维画像（语言/类型/LOC/文件数/复杂度/扇入/自带测试/Web入口/DB调用）
  suggested_routes TEXT NOT NULL DEFAULT '[]',   -- 建议路线 JSON：[{route, reason, weight}]
  reason          TEXT NOT NULL DEFAULT '',      -- 规则命中摘要或 LLM 兜底分类理由（审计口径）
  weight          REAL NOT NULL DEFAULT 1.0,     -- 风险权重（复杂度×扇入 加倍规则）
  created_at      TEXT NOT NULL DEFAULT (datetime('now')),
  UNIQUE (project_id, path)
);
CREATE INDEX IF NOT EXISTS idx_module_profiles_project ON module_profiles(project_id);

-- ============================================================
-- 第 40-42 表（Agent Loop 包 2，2026-11-20 设计稿 §4.3；D2 拍板=目录内固定版本
-- 任务内自动安装——内容与 docs/设计方案-AgentLoop文件级实施设计-20261120.md 件 2 一致）
-- ============================================================

CREATE TABLE IF NOT EXISTS tool_catalog (
  id               INTEGER PRIMARY KEY AUTOINCREMENT,
  catalog_id       TEXT NOT NULL UNIQUE,
  version          TEXT NOT NULL,
  digest           TEXT NOT NULL DEFAULT '',
  source_type      TEXT NOT NULL,
  source_url       TEXT,
  license          TEXT,
  entrypoint       TEXT,
  permissions_json TEXT NOT NULL,
  fixtures_json    TEXT,
  status           TEXT NOT NULL DEFAULT 'candidate'
                   CHECK (status IN ('candidate','verified','active','deprecated','revoked')),
  updated_at       TEXT
);

CREATE TABLE IF NOT EXISTS tool_installations (
  id           INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id      INTEGER NOT NULL,
  catalog_id   TEXT NOT NULL,
  version      TEXT NOT NULL,
  status       TEXT NOT NULL DEFAULT 'installed'
               CHECK (status IN ('installed','verified','failed','rolled_back')),
  installed_at TEXT,
  verify_report TEXT
);

CREATE TABLE IF NOT EXISTS plugin_proposals (
  id               INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id          INTEGER NOT NULL,
  capability_needed TEXT NOT NULL,
  evidence         TEXT,
  status           TEXT NOT NULL DEFAULT 'pending'
                   CHECK (status IN ('pending','approved','rejected')),
  decided_by       TEXT,
  decided_at       TEXT
);

-- 43) 智能体运行账本：一次图执行一行，与 agent_sessions 1:1（学院达标 T2，2026-11-25；
--     开关 MTA_RUN_LEDGER 默认关=两表零写入；设计=docs/学院达标-任务规划与设计-20261124.md §6）
CREATE TABLE IF NOT EXISTS agent_runs (
  id             INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id        INTEGER NOT NULL REFERENCES test_tasks(id),
  session_id     INTEGER REFERENCES agent_sessions(id),
  attempt_no     INTEGER NOT NULL DEFAULT 1,
  kind           TEXT NOT NULL CHECK (kind IN ('single','prep','exec','d1_review')),
  queue_id       INTEGER REFERENCES exec_queue(id),
  goal_text      TEXT,
  started_ms     INTEGER,
  ended_ms       INTEGER,
  status         TEXT NOT NULL DEFAULT 'running'
                 CHECK (status IN ('running','done','failed','cancelled','orphan')),
  stop_reason    TEXT,
  outcome        TEXT,          -- 契约 §1.1 五类，由指标层回填
  prompt_version TEXT,
  config_json    TEXT,
  summary_json   TEXT,          -- 终态快照：轮次轨迹/报告关键数字/循环汇总
  metrics_json   TEXT,          -- 计算缓存；真源永远是重算函数
  created_at     TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_agent_runs_task ON agent_runs(task_id, attempt_no);

-- 44) 智能体步骤账本：决策循环逐步一行，只存决策与链接（防双轨：token/耗时/执行结果
--     仍以 llm_calls / skill_invocations 为真源，外键指过去；决策原文封顶 8000 字符）
CREATE TABLE IF NOT EXISTS agent_steps (
  id             INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id         INTEGER NOT NULL REFERENCES agent_runs(id),
  mode           TEXT NOT NULL,            -- strategy / diagnose
  loop_no        INTEGER NOT NULL DEFAULT 1,
  step_no        INTEGER NOT NULL,
  action_type    TEXT NOT NULL CHECK (action_type IN ('call','finish','unparseable')),
  capability     TEXT,
  args_json      TEXT,
  decision_json  TEXT,                     -- 模型原始动作 JSON，封顶 8000 字符
  allowed        INTEGER,                  -- 1 / 0 / NULL=不适用
  deny_reason    TEXT,                     -- 策略闸原文；deny 子类由指标层按前缀推导
  llm_call_id    INTEGER REFERENCES llm_calls(id),
  invocation_id  INTEGER REFERENCES skill_invocations(id),
  result_status  TEXT,
  result_summary TEXT,
  evidence_json  TEXT,                     -- [{kind,path,sha256}] 指针，不存原文
  decision_ms    INTEGER,
  exec_ms        INTEGER,
  created_at     TEXT NOT NULL DEFAULT (datetime('now')),
  UNIQUE (run_id, loop_no, step_no)
);

-- 45) 依据补打留痕表（阶段 2·D4，2026-11-30；旗标 MTA_BASIS_BACKFILL 默认关；设计=docs/设计方案-阶段2扩充-难度路由与依据标签闭环-20261130.md §8）
--     一行=一次对 test_cases.expected_basis 的审计疑点或补打；status 状态机 pending→applied | rejected | rolled_back；
--     只改 expected_basis(+basis_source)，不改 expected/代码/判决；可按本表反向 UPDATE 回滚（scripts/basis_backfill.py --verify 核对）。
CREATE TABLE IF NOT EXISTS basis_backfill_log (
  id             INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id        INTEGER NOT NULL REFERENCES test_tasks(id),
  case_id        INTEGER REFERENCES test_cases(id),
  field          TEXT NOT NULL DEFAULT 'expected_basis',
  before         TEXT,
  after          TEXT,
  rule           TEXT NOT NULL,             -- R1..R5（R6 索引标签走 audit_index_labels.py，不入本表）
  method         TEXT CHECK (method IN ('inherit','rule','llm')),
  evidence       TEXT,                      -- 审计证据 JSON（命中子句/靶点/假设 id）
  llm_call_id    INTEGER REFERENCES llm_calls(id),
  status         TEXT NOT NULL DEFAULT 'pending'
                 CHECK (status IN ('pending','applied','rejected','rolled_back')),
  created_at     TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_basis_backfill_task ON basis_backfill_log(task_id, case_id);
