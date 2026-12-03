# Q14 验收批判读（判据=预注册卡 §1 冻结）

**overall=PASS**（6 格）

- c1_storage: PASS （4/2 格；>=2格）——触发于 ui-form-hub#1、ui-form-hub#2、ui-form-hub#3、ui-form-hub#4
- c2_listener: PASS （6/2 格；>=2格）——触发于 ui-form-hub#1、ui-form-hub#2、ui-form-hub#3、ui-form-hub#4、ui-spa-nav#1、ui-spa-nav#2
- c3_static_xss: PASS （6/2 格；>=2格）——触发于 ui-form-hub#1、ui-form-hub#2、ui-form-hub#3、ui-form-hub#4、ui-spa-nav#1、ui-spa-nav#2
- 误报闸：PASS（干净面 fp=0）
- 标本应检出：无（如实记）；争议区：0
- 非法终态格：无
- 旗标快照不符格：无