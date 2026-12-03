# ui-form-hub 靶场（2026-12-03 三包验收 Q10/Q14 备料，零 API）

静态多页靶场，补 ui-spa-nav（无表单/无存储写入）撑不起的判据面。四个角色：

| 文件 | 角色 |
|---|---|
| index.html | B1 表单校验（required/maxlength/email/pattern 四形态）+ B3 幂等干净面（btnLog 幂等守卫；btnSubmit 提交控件已被候选提取跳过）+ C1 干净面（theme/visits 良性键）+ B2/C2（交互信号） |
| profile.html | B1 第二表单（required/url）+ C1 会话级良性键（cartCount） |
| specimen-sensitive.html | **C1 检出标本**（token/password/session_key/jwt 明文落存储，期望词表命中如实上报，非误报） |
| xss-sink.html | **C3 静态规则检出标本**（innerHTML 直取 location.hash，期望"XSS 汇点"线索命中） |

预期路由面（MTA_ROUTER=1 + 五件旗标开）：ui_form_routes / ui_network_routes /
ui_navigation_routes（SPA 形态不匹配→包装器诚实跳过）/ ui_storage_audit /
ui_listener_leak / ui_interaction_idempotency / static_scan。
