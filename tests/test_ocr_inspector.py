"""Unit tests for local Apple OCR inspection parser, row clustering, tail-first short-circuit, and fallback."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from saltfish.ocr_inspector import (
    analyze_item_images_ocr,
    classify_apple_screenshot,
    group_ocr_boxes_to_rows,
    parse_apple_report_rows,
    preprocess_image_for_ocr,
)
from saltfish.scraper import _write_candidate_reports


def test_group_ocr_boxes_to_rows_reconstructs_table_columns() -> None:
    boxes = [
        [[900, 610], [960, 610], [960, 630], [900, 630]],
        [[50, 611], [110, 611], [110, 631], [50, 631]],
        [[50, 570], [110, 570], [110, 590], [50, 590]],
        [[900, 569], [965, 569], [965, 589], [900, 589]],
    ]
    txts = ["可能更换", "显示屏", "后摄像头", "生产日期异"]
    rows = group_ocr_boxes_to_rows(boxes, txts, [1.0, 1.0, 1.0, 1.0])
    assert rows == [
        ["后摄像头", "生产日期异"],
        ["显示屏", "可能更换"],
    ]


def test_parse_aisi_report_strict_camera_and_screen_vs_battery_only() -> None:
    # 1. Screen replaced + rear camera date anomaly -> hard_reject with both reasons
    bad_rows = [
        ["验机完毕，该机有异常项，请谨慎对待。", "2026-12-02 18:03:11"],
        ["验机项", "出厂值", "读出值", "验机结果"],
        ["设备型号", "iPhone SE 2", "iPhone SE 2", "正常"],
        ["设备容量", "64GB", "64GB", "正常"],
        ["销售地区", "LL/A(美国)", "LL/A(美国)", "无网络锁", "正常"],
        ["电池序列号", "F5D018", "F5D018", "正常"],
        ["后摄像头", "GCF047", "LG 2020-11-17", "生产日期异"],
        ["显示屏", "2222", "2022", "可能更换"],
        ["指纹串号", "0219", "0219", "正常"],
    ]
    assert classify_apple_screenshot(bad_rows) == "aisi_report"
    parsed_bad = parse_apple_report_rows(bad_rows, task_exclude_words=["国行", "ch/a"], strict_camera_defect=True)
    assert parsed_bad["matched"] is True
    assert parsed_bad["model"] == "iPhone SE 2"
    assert parsed_bad["capacity"] == "64GB"
    assert parsed_bad["region"] == "LL/A(美国)"
    assert parsed_bad["lock_status"] == "无锁"
    assert parsed_bad["hard_reject"] is True
    assert any("显示屏异常" in r for r in parsed_bad["hard_reject_reasons"])
    assert any("后摄像头异常" in r for r in parsed_bad["hard_reject_reasons"])

    # 2. Battery-only replacement -> allowed (soft warning only, NOT hard_reject)
    batt_only_rows = [
        ["验机完毕，该机有异常项"],
        ["验机项", "出厂值", "读出值", "验机结果"],
        ["设备型号", "iPhone SE 3", "iPhone SE 3", "正常"],
        ["销售地区", "J/A(日本)", "J/A(日本)", "无网络锁", "正常"],
        ["电池序列号", "F5D001", "F5D999", "可能更换"],
        ["显示屏", "C3F", "C3F", "正常"],
        ["后摄像头", "GCF", "GCF", "正常"],
    ]
    parsed_batt = parse_apple_report_rows(batt_only_rows, task_exclude_words=["国行"], strict_camera_defect=True)
    assert parsed_batt["hard_reject"] is False
    assert parsed_batt["battery_replaced"] is True
    assert any("电池提示" in w for w in parsed_batt["soft_warnings"])


def test_parse_ios_about_and_battery_parts_cn_and_lock_and_unknown_screen() -> None:
    about_cn_locked = [
        ["关于本机"],
        ["型号名称", "iPhone SE (第3代)"],
        ["型号号码", "MMYC3CH/A"],
        ["总容量", "128 GB"],
        ["网络提供商锁定", "SIM 卡被锁定"],
    ]
    assert classify_apple_screenshot(about_cn_locked) == "ios_about"
    res = parse_apple_report_rows(about_cn_locked, task_exclude_words=["国行", "ch/a"])
    assert res["hard_reject"] is True
    assert res["is_cn_model"] is True
    assert any("国行" in r for r in res["hard_reject_reasons"])
    assert any("sim" in r.lower() for r in res["hard_reject_reasons"])

    parts_unknown = [
        ["电池健康与充电"],
        ["最大容量", "78%"],
        ["零件与服务历史记录"],
        ["显示屏", "未知部件"],
    ]
    assert classify_apple_screenshot(parts_unknown) == "ios_battery_parts"
    res_parts = parse_apple_report_rows(parts_unknown, task_exclude_words=[])
    assert res_parts["battery_health_pct"] == 78
    assert res_parts["hard_reject"] is True
    assert any("显示屏异常" in r for r in res_parts["hard_reject_reasons"])
    assert any("78%" in w for w in res_parts["soft_warnings"])


def test_analyze_item_images_ocr_tail_first_short_circuits_and_fails_open(
    tmp_path: Path, monkeypatch: Any
) -> None:
    img1 = tmp_path / "img_1.jpg"
    img9 = tmp_path / "img_9.jpg"
    img1.write_bytes(b"fake1")
    img9.write_bytes(b"fake9")

    visited: list[str] = []

    def fake_run(path: Path) -> tuple[list[Any], list[str], list[float]]:
        visited.append(path.name)
        if path.name == "img_9.jpg":
            return (
                [
                    [[10, 10], [200, 10], [200, 30], [10, 30]],
                    [[10, 60], [80, 60], [80, 80], [10, 80]],
                    [[300, 60], [380, 60], [380, 80], [300, 80]],
                ],
                ["验机报告", "显示屏", "可能更换"],
                [1.0, 1.0, 1.0],
            )
        return ([], [], [])

    monkeypatch.setattr("saltfish.ocr_inspector._get_ocr_engine", lambda: object())
    monkeypatch.setattr("saltfish.ocr_inspector._run_ocr_on_image", fake_run)

    summary = analyze_item_images_ocr(
        [str(img1), str(img9)],
        ocr_profile="apple_phone",
        task_exclude_words=["国行"],
        auto_filter_hard_defects=True,
        strict_camera_defect=True,
    )
    assert visited == ["img_9.jpg"]  # tail-first short-circuited without scanning img_1.jpg!
    assert summary["short_circuited"] is True
    assert summary["hard_reject"] is True
    assert summary["scanned_count"] == 1

    # Fail-open when OCR engine is unavailable
    monkeypatch.setattr("saltfish.ocr_inspector._get_ocr_engine", lambda: None)
    fallback = analyze_item_images_ocr([str(img1), str(img9)], ocr_profile="apple_phone")
    assert fallback["engine_available"] is False
    assert fallback["hard_reject"] is False


def test_parse_ios_about_ignores_os_version_and_handles_short_label_and_missing_slash() -> None:
    # Real iOS 18/26 screenshot where label is 'iOS版本' + '型号'
    ios_us = [
        ["关于本机"],
        ["iOS版本", "27.2.1 >"],
        ["型号名称", "iPhone SE"],
        ["型号", "MXCL2LL/A"],
        ["部件与维修历史"],
    ]
    res_us = parse_apple_report_rows(ios_us, task_exclude_words=["国行", "ch/a"])
    assert res_us["matched"] is True
    assert res_us["region"] == "LL/A"
    assert res_us["is_cn_model"] is False
    assert res_us["hard_reject"] is False

    # Real iOS 18 screenshot with Japanese J/A
    ios_jp = [
        ["关于本机"],
        ["iOS版本", "18.5>"],
        ["型号名称", "iPhone SE"],
        ["型号", "MX9R2J/A"],
        ["总容量", "64 GB"],
    ]
    res_jp = parse_apple_report_rows(ios_jp, task_exclude_words=["国行", "ch/a"])
    assert res_jp["region"] == "J/A"
    assert res_jp["capacity"] == "64GB"
    assert res_jp["hard_reject"] is False

    # Real photographed screen where '/' was dropped -> MMY33LLA & tilted 64 GB
    ios_dropped_slash = [
        ["<通用", "关于本机"],
        ["软件版本", "15.4.1"],
        ["型号名称", "iPhone SE"],
        ["型号号码", "MMY33LLA"],
        ["64 GB"],
        ["总容量"],
    ]
    res_slash = parse_apple_report_rows(ios_dropped_slash, task_exclude_words=["国行", "ch/a"])
    assert res_slash["region"] == "LL/A"
    assert res_slash["capacity"] == "64GB"
    assert res_slash["hard_reject"] is False

    # Dropped slash on CN model MLPF3CHA must still hard-reject when CN excluded
    ios_cn_dropped = [
        ["关于本机"],
        ["iOS版本", "18.1"],
        ["型号名称", "iPhone SE"],
        ["型号", "MLPF3CHA"],
    ]
    res_cn = parse_apple_report_rows(ios_cn_dropped, task_exclude_words=["国行", "ch/a"])
    assert res_cn["region"] == "CH/A"
    assert res_cn["is_cn_model"] is True
    assert res_cn["hard_reject"] is True


def test_preprocess_image_for_ocr_resizes_oversized_and_small_images(tmp_path: Path) -> None:
    from PIL import Image

    big_path = tmp_path / "big.jpg"
    Image.new("RGB", (2400, 3200), color=(240, 240, 240)).save(big_path)
    arr_big = preprocess_image_for_ocr(big_path, max_long_side=1920, min_long_side=960)
    assert arr_big is not None
    assert max(arr_big.shape[0], arr_big.shape[1]) == 1920
    assert arr_big.shape[2] == 3

    small_path = tmp_path / "small.png"
    Image.new("RGBA", (400, 300), color=(20, 20, 20, 255)).save(small_path)
    arr_small = preprocess_image_for_ocr(small_path, max_long_side=1920, min_long_side=960)
    assert arr_small is not None
    assert max(arr_small.shape[0], arr_small.shape[1]) == 960


def test_candidates_md_shows_compact_ocr_status_when_no_report_matched(tmp_path: Path) -> None:
    cand = {
        "task_id": "t1",
        "task_name": "iPhone SE3",
        "item_id": "999",
        "title": "SE3 64G",
        "price": 550,
        "price_raw": "550",
        "city": "上海",
        "seller_nick": "测试",
        "seller_tags": [],
        "item_url": "https://www.goofish.com/item?id=999",
        "local_images": [],
        "ocr_summary": {
            "enabled": True,
            "engine_available": True,
            "provider": "DmlExecutionProvider",
            "scanned_count": 3,
            "matched_reports": [],
        },
    }
    stats = [
        {
            "task_id": "t1",
            "stage1_passed": 2,
            "detail_requests": 2,
            "detail_filtered": 1,
            "candidates": 1,
            "burst_used": 0,
            "overflow_count": 0,
            "ocr_scanned_items": 2,
            "ocr_matched_reports": 1,
            "ocr_hard_rejected": 1,
            "ocr_provider": "DmlExecutionProvider",
        }
    ]
    _, md_path = _write_candidate_reports(tmp_path, "test_run", [cand], task_stats=stats)
    md_text = md_path.read_text(encoding="utf-8")
    assert "OCR 扫描 2 件（命中验机图 1 件，硬伤拦截 1 件，引擎 DmlExecutionProvider）" in md_text
    assert "已扫描 3 张本地图（引擎: `DmlExecutionProvider`），未检出爱思/沙漏/关于本机/电池系统截图。" in md_text
