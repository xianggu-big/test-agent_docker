# Q6 验收批判读（判据=预注册卡 §1 冻结）

**overall=PASS**（8 格）

- a1_db_combo: PASS （6/3 格；>=3格）——触发于 db-combo-api#1、db-combo-api#2、db-combo-api#3、db-combo-api#4、db-combo-api#5、db-combo-api#6
- a2_concurrency: PASS （7/3 格；>=3格）——触发于 db-combo-api#1、db-combo-api#2、db-combo-api#3、db-combo-api#4、db-combo-api#5、db-combo-api#6、go-api-book#1
- go_contract: PASS （2/2 格；2/2格）——触发于 go-api-book#1、go-api-book#2
- 误报闸：PASS（干净面 fp=0）
- 标本应检出：无（如实记）；争议区：['db-combo-api#1', 'go-api-book#1', 'go-api-book#2']
- 非法终态格：无
- 旗标快照不符格：无