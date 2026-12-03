# Q10 验收批判读（判据=预注册卡 §1 冻结）

**overall=PASS**（8 格）

- b1_form: PASS （3/2 格；>=2格）——触发于 ui-form-hub#1、ui-form-hub#2、ui-form-hub#3
- b2_network: PASS （8/2 格；>=2格）——触发于 ui-form-hub#1、ui-form-hub#2、ui-form-hub#3、ui-idem-defect#1、ui-idem-defect#2、ui-spa-nav#1、ui-spa-nav#2、ui-spa-nav#3
- b4_navigation: PASS （3/2 格；>=2格）——触发于 ui-spa-nav#1、ui-spa-nav#2、ui-spa-nav#3
- idem: PASS （8/2 格；>=2格）——触发于 ui-form-hub#1、ui-form-hub#2、ui-form-hub#3、ui-idem-defect#1、ui-idem-defect#2、ui-spa-nav#1、ui-spa-nav#2、ui-spa-nav#3
- 误报闸：PASS（干净面 fp=0）
- 标本应检出：['ui-idem-defect#1', 'ui-idem-defect#2']；争议区：0
- 非法终态格：无
- 旗标快照不符格：无