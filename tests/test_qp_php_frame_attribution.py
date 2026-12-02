"""QP（任务卡-QP-php归因帧归属-20261202）：classify_failure 补 php TypeError 帧归属。

R1b tid 2999 实锤（php#1，0 过 22 败首轮停判假缺陷）：phpunit 压缩单行形态
"TypeError: /work/TestGenR1.php:16"——TypeError 分支只认 jest `at` 帧（A1），
php 统一文本无 `at` 帧 → 落 FAILED 分支 → product_defect → decide() 1.5 首轮停。
修复前本文件 4 条断言红、修复后绿（对照证据=git 历史）。

防反向误诊（A1 同款）：TypeError 共现被测源 .php 帧（非生成物）→ 保持
product_defect；裸 TypeError 无文件行 → 既有路径不变。
"""
from test_agent.graph.repair import classify_failure, decide

# tid 2999 R1 轮真实文本形态（php_adapter junit→pytest 统一文本，库逐字取证 2026-12-02）
MSG_2999_R1 = (
    "=========================== short test summary info ===========================\n"
    "FAILED TestGenR1::test_post_books_合法title_等价类划分 - TypeError: /work/TestGenR1.php:16\n"
    "FAILED TestGenR1::test_post_books_空body_边界值分析 - TypeError: /work/TestGenR1.php:26\n"
    "FAILED TestGenR1::test_get_books_空库返回空数组_边界值分析 - TypeError: /work/TestGenR1.php:36\n"
    "=========================== 0 passed, 22 failed, 0 skipped ===========================\n")


def test_qp_2999_r1_typeerror_frame_is_case_defect():
    assert classify_failure(1, MSG_2999_R1, "") == "case_defect"


# R2 轮形态（TestGenR2.php 帧）
MSG_2999_R2 = (
    "FAILED TestGenR2::test_post_books_合法title_等价类划分 - TypeError: /work/TestGenR2.php:14\n"
    "FAILED TestGenR2::test_get_books_id为0返回404_边界值分析 - TypeError: /work/TestGenR2.php:55\n"
    "1 failed, 4 passed")


def test_qp_2999_r2_typeerror_frame_is_case_defect():
    assert classify_failure(1, MSG_2999_R2, "") == "case_defect"


def test_qp_php_sut_frame_stays_product_defect():
    """反向保护：TypeError 帧指向被测源（非生成物）→ 保留 product_defect。

    产品真抛类型错（内部签名/返回类型不匹配）是疑似产品缺陷语义，不误伤。"""
    sut = ("FAILED TestGenR1::test_shop_buy_负数价格 - TypeError: /work/src/Shop.php:12\n"
           "1 failed, 9 passed")
    assert classify_failure(1, sut, "") == "product_defect"


def test_qp_decide_repair_gen_within_budget():
    """端到端：2999 R2（round_no=2 < MAX_REPAIR_ROUNDS=3）→ repair_gen 而非首轮停判假缺陷。"""
    verdict, kind, reason = decide(
        exit_code=1, stdout=MSG_2999_R2, stderr="", fingerprints=[], fingerprint="fp2999",
        round_no=2, coverage_line=None, coverage_target=0.7, witness_nodeids=None)
    assert verdict == "repair_gen", reason
    assert kind == "case_defect"
