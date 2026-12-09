"""Local lightweight OCR analyzer for Apple inspection reports and iOS system screenshots."""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any, Callable

VALID_OCR_PROFILES = ("", "apple_phone")

_OCR_ENGINE: Any = None
_OCR_LOAD_ATTEMPTED = False
_OCR_ACTIVE_DEVICE = ""
_OCR_ACTIVE_PROVIDER = ""
_DML_CFG_PATCHED = False

_CAPACITY_RE = re.compile(r"\b(32|64|128|256|512|1024)\s*GB\b", re.IGNORECASE)
_REGION_CODES_ALT = "CH|LL|ZP|ZA|KH|VC|DN|ZD|AE|HN|MY|TH|VN|TA|TW|J|B|D|F|X"
_MODEL_REGION_RE = re.compile(rf"\b[A-Z0-9]{{4,8}}\s*({_REGION_CODES_ALT})/A\b")
_MODEL_REGION_LOOSE_RE = re.compile(
    rf"\b[MNFP3][A-Z0-9]{{4}}({_REGION_CODES_ALT})(?:/|[1Il])?A\b"
)
_REGION_CODE_RE = re.compile(rf"\b({_REGION_CODES_ALT})/A\b")
_OS_VERSION_VAL_RE = re.compile(r"^\d+(?:\.\d+){1,3}\s*[>＞]?$")
_BATTERY_PCT_RE = re.compile(r"(\d{2,3})\s*%")
_IMG_IDX_RE = re.compile(r"img_(\d+)", re.IGNORECASE)

_NON_REGION_VERSION_LABELS = (
    "ios版本",
    "软件版本",
    "系统版本",
    "固件版本",
    "基带版本",
    "调制解调器",
)

_ANOMALY_MARKERS = (
    "可能更换",
    "已更换",
    "生产日期异",
    "未知部件",
    "无法验证",
    "非正品",
    "不匹配",
    "已拆",
    "已改",
    "翻新",
    "扩容",
    "搬板",
    "打磨",
    "异常",
    "更换",
    "维修",
)
_LOCK_HARD_MARKERS = (
    "有网络锁",
    "sim卡被锁定",
    "sim 卡被锁定",
    "sim卡受限",
    "sim 卡受限",
    "网络提供商已锁定",
    "运营商已锁定",
    "配置锁",
    "远程管理",
    "mdm",
    "卡贴",
    "有锁",
)
_UNLOCK_MARKERS = (
    "无网络锁",
    "无sim卡限制",
    "无 sim 卡限制",
    "无sim卡锁",
    "无锁",
)


def _patch_rapidocr_dml_provider_config() -> None:
    """Fix RapidOCR 3.x passing OmegaConf DictConfig instead of plain dict for dml_ep_cfg."""
    global _DML_CFG_PATCHED
    if _DML_CFG_PATCHED:
        return
    try:
        from rapidocr.inference_engine.onnxruntime.provider_config import ProviderConfig  # type: ignore[import-untyped]

        orig = ProviderConfig.dml_ep_cfg

        def _safe_dml_ep_cfg(self: Any) -> dict[str, Any]:
            res = orig(self)
            return dict(res) if res is not None else {"device_id": 0}

        ProviderConfig.dml_ep_cfg = _safe_dml_ep_cfg  # type: ignore[method-assign]
        _DML_CFG_PATCHED = True
    except Exception:
        pass


def _inspect_engine_provider(engine: Any) -> str:
    """Inspect active ONNX Runtime ExecutionProvider from a loaded RapidOCR instance."""
    for attr in ("text_det", "text_rec", "text_cls"):
        mod = getattr(engine, attr, None)
        sess = getattr(getattr(mod, "session", None), "session", None)
        if sess is not None and hasattr(sess, "get_providers"):
            try:
                provs = list(sess.get_providers() or [])
                if provs:
                    return str(provs[0])
            except Exception:
                pass
    return ""


def get_ocr_runtime_info() -> dict[str, Any]:
    """Return current OCR runtime provider info without forcing heavy model loading."""
    available: list[str] = []
    try:
        import onnxruntime as ort  # type: ignore[import-untyped]

        available = [str(p) for p in (ort.get_available_providers() or [])]
    except Exception:
        pass
    provider = _OCR_ACTIVE_PROVIDER
    if not provider:
        if "CUDAExecutionProvider" in available:
            provider = "CUDAExecutionProvider"
        elif "DmlExecutionProvider" in available:
            provider = "DmlExecutionProvider"
        elif "CPUExecutionProvider" in available:
            provider = "CPUExecutionProvider"
    return {
        "loaded": _OCR_ENGINE is not None,
        "provider": provider,
        "is_gpu": provider in ("CUDAExecutionProvider", "DmlExecutionProvider"),
        "available_providers": available,
    }


def _get_ocr_engine(device: str = "auto") -> Any:
    """Lazily initialize RapidOCR singleton with automatic GPU (CUDA/DirectML) -> CPU fallback."""
    global _OCR_ENGINE, _OCR_LOAD_ATTEMPTED, _OCR_ACTIVE_DEVICE, _OCR_ACTIVE_PROVIDER
    req_device = str(device or "auto").strip().lower()
    if req_device not in ("auto", "gpu", "cpu"):
        req_device = "auto"

    if _OCR_LOAD_ATTEMPTED and (_OCR_ENGINE is None or _OCR_ACTIVE_DEVICE == req_device):
        return _OCR_ENGINE

    _OCR_LOAD_ATTEMPTED = True
    _OCR_ACTIVE_DEVICE = req_device
    _OCR_ACTIVE_PROVIDER = ""
    _OCR_ENGINE = None

    available_providers: list[str] = []
    try:
        import onnxruntime as ort  # type: ignore[import-untyped]

        available_providers = [str(p) for p in (ort.get_available_providers() or [])]
    except Exception:
        pass

    try:
        logging.getLogger("RapidOCR").setLevel(logging.WARNING)
        from rapidocr import RapidOCR  # type: ignore[import-untyped]

        candidate_configs: list[tuple[str, dict[str, Any]]] = []
        if req_device in ("auto", "gpu"):
            if "CUDAExecutionProvider" in available_providers:
                candidate_configs.append(
                    (
                        "CUDAExecutionProvider",
                        {
                            "EngineConfig.onnxruntime.use_cuda": True,
                            "Rec.rec_batch_num": 16,
                        },
                    )
                )
            if "DmlExecutionProvider" in available_providers:
                _patch_rapidocr_dml_provider_config()
                candidate_configs.append(
                    (
                        "DmlExecutionProvider",
                        {
                            "EngineConfig.onnxruntime.use_dml": True,
                            "EngineConfig.onnxruntime.dml_ep_cfg": {"device_id": 0},
                            "Rec.rec_batch_num": 16,
                        },
                    )
                )
        candidate_configs.append(("CPUExecutionProvider", {}))

        for expected_provider, params in candidate_configs:
            try:
                eng = RapidOCR(params=params) if params else RapidOCR()
                actual = _inspect_engine_provider(eng) or expected_provider
                if expected_provider != "CPUExecutionProvider" and actual == "CPUExecutionProvider":
                    # GPU init silently degraded; keep trying next candidate if available
                    if len(candidate_configs) > 1 and expected_provider != candidate_configs[-1][0]:
                        _OCR_ENGINE = eng
                        _OCR_ACTIVE_PROVIDER = actual
                        continue
                _OCR_ENGINE = eng
                _OCR_ACTIVE_PROVIDER = actual
                return _OCR_ENGINE
            except Exception:
                continue
        if _OCR_ENGINE is not None:
            return _OCR_ENGINE
    except Exception:
        pass

    try:
        from rapidocr_onnxruntime import RapidOCR as LegacyRapidOCR  # type: ignore[import-untyped]

        _OCR_ENGINE = LegacyRapidOCR()
        _OCR_ACTIVE_PROVIDER = "CPUExecutionProvider"
        return _OCR_ENGINE
    except Exception:
        _OCR_ENGINE = None
        _OCR_ACTIVE_PROVIDER = ""
        return None


def preprocess_image_for_ocr(
    image_path: Path,
    *,
    max_long_side: int = 1920,
    min_long_side: int = 960,
) -> Any:
    """Normalize EXIF orientation, smart-resize, and enhance text contrast/sharpness for OCR.

    Returns a BGR numpy.ndarray ready for RapidOCR, or None if image decoding fails.
    """
    try:
        import numpy as np
        from PIL import Image, ImageFilter, ImageOps
    except Exception:
        return None

    try:
        with Image.open(image_path) as raw_im:
            im = ImageOps.exif_transpose(raw_im).convert("RGB")
            w, h = im.size
            long_side = max(w, h)
            if long_side <= 0:
                return None
            if max_long_side > 0 and long_side > max_long_side:
                scale = max_long_side / float(long_side)
                im = im.resize(
                    (max(1, int(round(w * scale))), max(1, int(round(h * scale)))),
                    Image.Resampling.LANCZOS,
                )
            elif min_long_side > 0 and long_side < min_long_side:
                scale = min_long_side / float(long_side)
                im = im.resize(
                    (max(1, int(round(w * scale))), max(1, int(round(h * scale)))),
                    Image.Resampling.LANCZOS,
                )
            rgb = np.array(im)
    except Exception:
        return None

    try:
        import cv2  # type: ignore[import-untyped]

        bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
        lab = cv2.cvtColor(rgb, cv2.COLOR_RGB2LAB)
        l_ch, a_ch, b_ch = cv2.split(lab)
        p2, p98 = np.percentile(l_ch, [2, 98])
        contrast_span = float(p98 - p2)
        gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
        lap_var = float(cv2.Laplacian(gray, cv2.CV_64F).var())

        # Adaptive CLAHE: only boost when dynamic range is compressed or image is dim
        if contrast_span < 190.0 or float(p98) < 180.0:
            clahe = cv2.createCLAHE(clipLimit=1.5, tileGridSize=(8, 8))
            l_eq = clahe.apply(l_ch)
            bgr = cv2.cvtColor(cv2.merge((l_eq, a_ch, b_ch)), cv2.COLOR_LAB2BGR)

        # Adaptive unsharp mask: only gently sharpen soft/defocused photographed screens
        if lap_var < 220.0:
            blurred = cv2.GaussianBlur(bgr, (0, 0), sigmaX=1.0)
            bgr = cv2.addWeighted(bgr, 1.25, blurred, -0.25, 0)

        return bgr
    except Exception:
        try:
            # Fallback to pure Pillow autocontrast + unsharp mask if OpenCV is unavailable
            pil_im = Image.fromarray(rgb)
            pil_im = ImageOps.autocontrast(pil_im, cutoff=0.5)
            pil_im = pil_im.filter(ImageFilter.UnsharpMask(radius=1.0, percent=100, threshold=3))
            arr = np.array(pil_im)
            return arr[:, :, ::-1].copy()
        except Exception:
            return rgb[:, :, ::-1].copy()


def _run_ocr_on_image(
    image_path: Path,
    *,
    device: str = "auto",
    preprocess: bool = True,
) -> tuple[list[Any], list[str], list[float]] | None:
    """Execute RapidOCR on one image file and normalize output into (boxes, txts, scores)."""
    engine = _get_ocr_engine(device=device) if device != "auto" else _get_ocr_engine()
    if engine is None or not image_path.is_file():
        return None
    ocr_input: Any = str(image_path)
    if preprocess:
        prepared = preprocess_image_for_ocr(image_path)
        if prepared is not None:
            ocr_input = prepared
    try:
        result = engine(ocr_input)
    except Exception:
        if ocr_input is not str(image_path):
            try:
                result = engine(str(image_path))
            except Exception:
                return None
        else:
            return None

    # Refresh active provider once models are lazily initialized by RapidOCR 3.x
    global _OCR_ACTIVE_PROVIDER
    detected_prov = _inspect_engine_provider(engine)
    if detected_prov:
        _OCR_ACTIVE_PROVIDER = detected_prov

    # rapidocr >= 2.x returns RapidOCROutput with .boxes, .txts, .scores
    if hasattr(result, "txts"):
        txts = list(result.txts or [])
        boxes = list(result.boxes) if getattr(result, "boxes", None) is not None else []
        scores = [float(s) for s in (result.scores if getattr(result, "scores", None) is not None else [1.0] * len(txts))]
        return boxes, [str(t) for t in txts], scores

    # rapidocr_onnxruntime returns ([(box, txt, score), ...], elapse)
    if isinstance(result, tuple) and result:
        raw_list = result[0] or []
        boxes_out: list[Any] = []
        txts_out: list[str] = []
        scores_out: list[float] = []
        for entry in raw_list:
            if isinstance(entry, (list, tuple)) and len(entry) >= 2:
                boxes_out.append(entry[0])
                txts_out.append(str(entry[1]))
                scores_out.append(float(entry[2]) if len(entry) >= 3 else 1.0)
        return boxes_out, txts_out, scores_out

    return None


def group_ocr_boxes_to_rows(
    boxes: list[Any],
    txts: list[str],
    scores: list[float] | None = None,
    *,
    min_score: float = 0.45,
) -> list[list[str]]:
    """Cluster OCR text boxes into visual table rows ordered top-to-bottom, left-to-right."""
    if not txts:
        return []
    score_list = scores if scores is not None and len(scores) == len(txts) else [1.0] * len(txts)

    items: list[dict[str, Any]] = []
    for idx, (txt, sc) in enumerate(zip(txts, score_list)):
        cleaned = str(txt or "").strip()
        if not cleaned or float(sc) < min_score:
            continue
        if idx < len(boxes) and boxes[idx] is not None and len(boxes[idx]) >= 4:
            pts = boxes[idx]
            ys = [float(p[1]) for p in pts]
            xs = [float(p[0]) for p in pts]
            y_min, y_max = min(ys), max(ys)
            y_center = (y_min + y_max) / 2.0
            height = max(12.0, y_max - y_min)
            x_left = min(xs)
        else:
            y_center = float(idx) * 30.0
            height = 20.0
            x_left = 0.0
        items.append({"text": cleaned, "y": y_center, "h": height, "x": x_left})

    if not items:
        return []

    items.sort(key=lambda d: (d["y"], d["x"]))
    rows: list[list[dict[str, Any]]] = []
    for item in items:
        placed = False
        if rows:
            last_row = rows[-1]
            avg_y = sum(c["y"] for c in last_row) / len(last_row)
            avg_h = sum(c["h"] for c in last_row) / len(last_row)
            tolerance = max(14.0, avg_h * 0.65)
            if abs(item["y"] - avg_y) <= tolerance:
                last_row.append(item)
                placed = True
        if not placed:
            rows.append([item])

    out: list[list[str]] = []
    for row in rows:
        row.sort(key=lambda c: c["x"])
        out.append([c["text"] for c in row])
    return out


def classify_apple_screenshot(rows: list[list[str]]) -> str:
    """Identify whether OCR rows belong to one of the 4 supported Apple inspection screenshot types."""
    if not rows:
        return ""
    joined = "\n".join(" ".join(r) for r in rows)
    lower = joined.lower()

    if "沙漏" in joined and any(k in joined for k in ("验机", "出厂值", "读出值", "显示屏", "主板", "电池", "总分")):
        return "shalou_report"

    if (
        "验机完毕" in joined
        or "验机报告" in joined
        or ("验机项" in joined and any(k in joined for k in ("出厂值", "读出值", "验机结果")))
        or (sum(1 for k in ("设备型号", "销售地区", "主板序列号", "电池序列号", "前摄像头", "后摄像头", "指纹串号") if k in joined) >= 3)
    ):
        return "aisi_report"

    about_hits = sum(
        1
        for k in (
            "关于本机",
            "型号名称",
            "型号号码",
            "序列号",
            "运营商锁",
            "网络提供商锁定",
            "ios版本",
            "软件版本",
            "可用容量",
            "总容量",
        )
        if k in lower
    )
    if about_hits >= 2 or ("关于本机" in joined and ("型号" in joined or "容量" in joined)):
        return "ios_about"

    battery_part_hits = (
        "电池健康",
        "最大容量",
        "峰值性能容量",
        "优化电池充电",
        "零件与服务历史记录",
        "零件和服务历史记录",
        "部件与维修历史",
        "重要电池信息",
        "重要显示屏信息",
        "重要相机信息",
        "无法验证此",
        "未知部件",
    )
    if any(k in joined for k in battery_part_hits):
        return "ios_battery_parts"

    return ""


def _extract_anomaly_detail(text: str) -> str:
    cleaned = text.replace("未发现异常", "").replace("无异常", "").replace("均正常", "")
    for marker in _ANOMALY_MARKERS:
        if marker in cleaned:
            return marker if marker != "生产日期异" else "生产日期异常"
    return ""


def _task_excludes_cn(task_exclude_words: list[str] | None) -> bool:
    norm = {str(w).strip().lower() for w in (task_exclude_words or []) if str(w).strip()}
    return bool(norm & {"国行", "ch/a", "国行版", "大陆国行"})


def parse_apple_report_rows(
    rows: list[list[str]],
    *,
    task_exclude_words: list[str] | None = None,
    strict_camera_defect: bool = True,
) -> dict[str, Any]:
    """Parse OCR rows from an Apple inspection report or iOS settings screenshot."""
    report_type = classify_apple_screenshot(rows)
    if not report_type:
        return {"matched": False, "report_type": ""}

    joined = "\n".join(" ".join(r) for r in rows)
    lower = joined.lower()
    exclude_cn = _task_excludes_cn(task_exclude_words)

    model = ""
    capacity = ""
    region = ""
    is_cn_model = False
    lock_status = ""
    battery_health_pct: int | None = None
    battery_replaced = False
    overall_verdict = ""
    anomalies: list[dict[str, str]] = []
    hard_reasons: list[str] = []
    soft_warnings: list[str] = []

    def _add_anomaly(part: str, detail: str, severity: str, reason: str) -> None:
        key = (part, detail, severity)
        if not any((a["part"], a["detail"], a["severity"]) == key for a in anomalies):
            anomalies.append({"part": part, "detail": detail, "severity": severity})
        if severity == "hard":
            if reason not in hard_reasons:
                hard_reasons.append(reason)
        else:
            if reason not in soft_warnings:
                soft_warnings.append(reason)

    if any(k in joined for k in ("该机有异常项", "有异常项", "存在异常", "验机未通过")):
        overall_verdict = "有异常项"
    elif any(k in joined for k in ("全绿", "未发现异常", "无异常项", "验机通过", "均正常")):
        overall_verdict = "正常/全绿"

    for row in rows:
        row_text = " ".join(row)
        row_lower = row_text.lower()
        label = row[0] if row else ""
        rest_cells = row[1:] if len(row) > 1 else []
        rest_text = " ".join(rest_cells)

        # Model
        if not model and any(k in label for k in ("设备型号", "型号名称", "产品型号")):
            for cell in rest_cells:
                if cell not in ("正常", "异常", "未知"):
                    model = cell
                    break

        # Capacity
        if not capacity and any(k in row_text for k in ("设备容量", "总容量", "机身容量", "容量")):
            m_cap = _CAPACITY_RE.search(row_text)
            if m_cap:
                capacity = f"{m_cap.group(1)}GB"

        # Region & Model Number (CH/A, LL/A, J/A, etc.)
        label_clean = label.strip()
        label_lower = label_clean.lower()
        is_os_version_row = any(k in label_lower for k in _NON_REGION_VERSION_LABELS)
        is_model_number_row = any(k in label_clean for k in ("型号号码", "销售型号")) or label_clean == "型号"
        is_region_row = (
            any(k in label_clean for k in ("销售地区", "销售国家"))
            or (not is_os_version_row and "版本" in label_clean)
        )

        if is_region_row:
            for cell in rest_cells:
                c_strip = cell.strip()
                if not c_strip or c_strip in ("正常", "无网络锁", "有网络锁", "异常"):
                    continue
                if _OS_VERSION_VAL_RE.match(c_strip):
                    continue
                region = c_strip
                break
            if "ch/a" in row_lower or "中国大陆" in row_text or "国行" in row_text:
                is_cn_model = True
        elif is_model_number_row:
            upper_row = row_text.upper()
            m_mod = _MODEL_REGION_RE.search(upper_row)
            code = f"{m_mod.group(1)}/A" if m_mod else ""
            if not code:
                m_loose = _MODEL_REGION_LOOSE_RE.search(upper_row)
                if m_loose:
                    code = f"{m_loose.group(1)}/A"
            if code:
                if not region:
                    region = code
                if code == "CH/A":
                    is_cn_model = True
        elif not is_os_version_row:
            m_reg = _REGION_CODE_RE.search(row_text.upper())
            if m_reg and not region:
                region = f"{m_reg.group(1)}/A"
                if m_reg.group(1) == "CH":
                    is_cn_model = True

        # Lock status
        if any(k in row_lower for k in _UNLOCK_MARKERS):
            if not lock_status:
                lock_status = "无锁"
        else:
            for lk in _LOCK_HARD_MARKERS:
                if lk in row_lower:
                    lock_status = f"有锁/监管锁({lk})"
                    _add_anomaly("网络/监管锁", lk, "hard", f"截图检出{lk}")
                    break

        # Battery health percentage
        if battery_health_pct is None and any(k in row_text for k in ("最大容量", "电池寿命", "电池效率", "电池健康")):
            m_pct = _BATTERY_PCT_RE.search(row_text)
            if m_pct:
                val = int(m_pct.group(1))
                if 40 <= val <= 100:
                    battery_health_pct = val

        # Component anomaly checks (only inspect value/status part so header words don't misfire)
        status_scope = rest_text if rest_text else row_text
        detail_hit = _extract_anomaly_detail(status_scope)

        # Battery row MUST be evaluated before generic "序列号" row
        if any(k in label for k in ("电池序列号", "电池", "重要电池信息")) or (
            "电池" in row_text and any(k in row_text for k in ("未知部件", "无法验证", "维修", "可能更换", "已更换"))
        ):
            if detail_hit:
                battery_replaced = True
                _add_anomaly("电池", detail_hit, "soft", f"电池提示({detail_hit}，允许仅换电池)")
            continue

        # Screen row
        if any(k in label for k in ("显示屏", "屏幕", "液晶", "原彩", "重要显示屏信息")) or (
            ("显示屏" in row_text or "屏幕" in row_text)
            and any(k in row_text for k in ("未知部件", "无法验证", "可能更换", "已更换", "非正品"))
        ):
            if detail_hit:
                _add_anomaly("显示屏", detail_hit, "hard", f"显示屏异常({detail_hit})")
            continue

        # Front / Rear Camera row
        if any(k in label for k in ("前摄像头", "后摄像头", "前置摄像头", "后置摄像头", "摄像头", "相机", "重要相机信息")) or (
            ("相机" in row_text or "摄像头" in row_text)
            and any(k in row_text for k in ("未知部件", "无法验证", "可能更换", "已更换", "生产日期异"))
        ):
            if detail_hit:
                part_name = "前摄像头" if "前" in row_text else "后摄像头" if "后" in row_text else "摄像头"
                sev = "hard" if strict_camera_defect else "soft"
                _add_anomaly(part_name, detail_hit, sev, f"{part_name}异常({detail_hit})")
            continue

        # Motherboard / Touch ID / Face ID / Storage / Baseband
        if any(k in label for k in ("主板", "指纹", "touch id", "面容", "face id", "硬盘", "闪存", "基带", "整机序列号")):
            if detail_hit:
                part_name = label[:8] or "核心部件"
                _add_anomaly(part_name, detail_hit, "hard", f"{part_name}异常({detail_hit})")
            continue

    # Fallback global capacity / CN detection on matched screenshots
    if not capacity:
        m_cap_all = _CAPACITY_RE.search(joined)
        if m_cap_all:
            capacity = f"{m_cap_all.group(1)}GB"

    if is_cn_model or ("ch/a" in lower and ("型号" in joined or "销售地区" in joined or "中国大陆" in joined)):
        is_cn_model = True
        if not region:
            region = "CH/A(中国大陆)"
        if exclude_cn:
            _add_anomaly("销售地区", "CH/A国行", "hard", "截图确认国行版本(CH/A)")
        else:
            _add_anomaly("销售地区", "CH/A国行", "soft", "截图显示国行版本(CH/A)")

    if battery_health_pct is not None and battery_health_pct < 80:
        msg = f"电池最大容量偏低({battery_health_pct}%)"
        if msg not in soft_warnings:
            soft_warnings.append(msg)

    if not overall_verdict:
        if anomalies:
            overall_verdict = "检出异常项"
        elif report_type in ("aisi_report", "shalou_report"):
            overall_verdict = "未见明显异常"

    return {
        "matched": True,
        "report_type": report_type,
        "model": model,
        "capacity": capacity,
        "region": region,
        "is_cn_model": is_cn_model,
        "lock_status": lock_status,
        "battery_health_pct": battery_health_pct,
        "battery_replaced": battery_replaced,
        "overall_verdict": overall_verdict,
        "anomalies": anomalies,
        "hard_reject": bool(hard_reasons),
        "hard_reject_reasons": hard_reasons,
        "soft_warnings": soft_warnings,
    }


def _image_index_from_path(path: Path, fallback_idx: int) -> int:
    m = _IMG_IDX_RE.search(path.name)
    return int(m.group(1)) if m else fallback_idx


def analyze_item_images_ocr(
    image_paths: list[str],
    *,
    ocr_profile: str = "",
    task_exclude_words: list[str] | None = None,
    auto_filter_hard_defects: bool = True,
    strict_camera_defect: bool = True,
    max_images: int = 9,
    device: str = "auto",
    preprocess_images: bool = True,
    log_callback: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Run tail-first local OCR over cached product images for the given task ocr_profile."""
    profile = str(ocr_profile or "").strip().lower()
    summary: dict[str, Any] = {
        "enabled": bool(profile),
        "engine_available": True,
        "provider": "",
        "preprocessed": bool(preprocess_images),
        "profile": profile,
        "scanned_count": 0,
        "matched_reports": [],
        "model": "",
        "capacity": "",
        "region": "",
        "lock_status": "",
        "battery_health_pct": None,
        "battery_replaced": False,
        "overall_verdict": "",
        "anomalies": [],
        "hard_reject": False,
        "hard_reject_reasons": [],
        "soft_warnings": [],
        "short_circuited": False,
    }
    if profile != "apple_phone" or not image_paths or max_images <= 0:
        return summary

    engine = _get_ocr_engine(device=device) if device != "auto" else _get_ocr_engine()
    if engine is None:
        summary["engine_available"] = False
        return summary
    summary["provider"] = _OCR_ACTIVE_PROVIDER

    indexed_paths = [
        (_image_index_from_path(Path(p), idx), Path(p))
        for idx, p in enumerate(image_paths[:max_images], start=1)
        if p and Path(p).is_file()
    ]
    # Tail-first scan: inspection reports are usually uploaded in the last few slots
    indexed_paths.sort(key=lambda pair: pair[0], reverse=True)

    seen_anomalies: set[tuple[str, str, str]] = set()

    for img_idx, img_path in indexed_paths:
        if device == "auto" and preprocess_images is True:
            raw_ocr = _run_ocr_on_image(img_path)
        else:
            raw_ocr = _run_ocr_on_image(img_path, device=device, preprocess=preprocess_images)
        summary["scanned_count"] += 1
        if _OCR_ACTIVE_PROVIDER:
            summary["provider"] = _OCR_ACTIVE_PROVIDER
        if raw_ocr is None:
            continue
        boxes, txts, scores = raw_ocr
        rows = group_ocr_boxes_to_rows(boxes, txts, scores)
        parsed = parse_apple_report_rows(
            rows,
            task_exclude_words=task_exclude_words,
            strict_camera_defect=strict_camera_defect,
        )
        if not parsed.get("matched"):
            continue

        summary["matched_reports"].append(
            {
                "image_index": img_idx,
                "image_name": img_path.name,
                "report_type": parsed["report_type"],
                "overall_verdict": parsed.get("overall_verdict", ""),
                "anomalies": parsed.get("anomalies", []),
            }
        )
        for field in ("model", "capacity", "region", "lock_status"):
            if not summary[field] and parsed.get(field):
                summary[field] = parsed[field]
        if summary["battery_health_pct"] is None and parsed.get("battery_health_pct") is not None:
            summary["battery_health_pct"] = parsed["battery_health_pct"]
        if parsed.get("battery_replaced"):
            summary["battery_replaced"] = True
        if parsed.get("overall_verdict"):
            if not summary["overall_verdict"] or "异常" in parsed["overall_verdict"]:
                summary["overall_verdict"] = parsed["overall_verdict"]

        for anom in parsed.get("anomalies") or []:
            key = (anom["part"], anom["detail"], anom["severity"])
            if key not in seen_anomalies:
                seen_anomalies.add(key)
                summary["anomalies"].append(anom)
        for r in parsed.get("hard_reject_reasons") or []:
            if r not in summary["hard_reject_reasons"]:
                summary["hard_reject_reasons"].append(r)
        for w in parsed.get("soft_warnings") or []:
            if w not in summary["soft_warnings"]:
                summary["soft_warnings"].append(w)

        if summary["hard_reject_reasons"]:
            summary["hard_reject"] = True
            if auto_filter_hard_defects:
                summary["short_circuited"] = True
                if log_callback is not None:
                    try:
                        log_callback(
                            f"[ocr] 第 {img_idx} 张图({parsed['report_type']}) 命中硬伤红线：{'；'.join(summary['hard_reject_reasons'])}"
                        )
                    except Exception:
                        pass
                break

    summary["matched_reports"].sort(key=lambda r: r["image_index"])
    return summary
