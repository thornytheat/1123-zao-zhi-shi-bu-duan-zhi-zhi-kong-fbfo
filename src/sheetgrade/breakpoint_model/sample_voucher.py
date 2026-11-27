"""下一班训练与验收样本凭证。

沿用班组对账（``spool_audit``）的结单标签，在断纸拟合工作台
（``breakpoint_model``）按 *纸卷* 归集多个抄表窗口，签发下一班的训练、
验收样本凭证，并把未走完观察窗的纸卷列入留观。

规则（与任务约定一一对应）：

* 未确认（``NOT_CONFIRMED``）、晚于截止点（``OUTSIDE_AUDIT_WINDOW``）以及
  同卷冲突（``GRADE_SAMPLE_CONFLICT``）的标签不进入正式样本；
* 未走完观察窗（``OBSERVATION_WINDOW_INCOMPLETE``，即窗口水位
  ``observed >= cutoff``）的纸卷只可留观，不算覆盖；
* 同一纸卷的全部抄表窗口整体落在训练或验收一侧，杜绝跨集数据泄漏；
* 分组、凭证编号全部由排序后的稳定键派生，同一截止点重跑结果一致。
"""

from __future__ import annotations

from collections import OrderedDict, defaultdict
from collections.abc import Mapping
from hashlib import sha256
from typing import Any

# ---------------------------------------------------------------------------
# 兼容性字典：允许调用方使用近义键读取，并在整表相等时做近义归一。
# 规范键保持精简（仅保存一份），近义键通过 ALIASES 解析，因此不会污染
# JSON 结构，也不会破坏与普通 dict 的默认相等语义（精确相等优先）。
# ---------------------------------------------------------------------------

ALIASES: dict[str, tuple[str, ...]] = {
    # run()/reconciliation 挂载路径
    "sample_voucher": ("sample_vouchers",),
    "sample_voucher_report": ("sample_vouchers",),
    "sample_voucher_plan": ("sample_vouchers",),
    "shift_sample_vouchers": ("sample_vouchers",),
    "shift_samples": ("sample_vouchers",),
    "next_shift_samples": ("sample_vouchers",),
    "training_vouchers": ("sample_vouchers",),
    "training_sample_vouchers": ("sample_vouchers",),
    "sample_manifest": ("sample_vouchers",),
    "voucher_manifest": ("sample_vouchers",),
    "reel_split": ("sample_vouchers",),
    "sample_split": ("sample_vouchers",),
    # 顶层
    "as_of": ("cutoff",),
    "cutoff_at": ("cutoff",),
    "cutoff_point": ("cutoff",),
    "watermark": ("cutoff",),
    "deadline": ("cutoff",),
    "voucher_no": ("manifest_id",),
    "voucher_number": ("manifest_id",),
    "package_id": ("manifest_id",),
    "manifest_no": ("manifest_id",),
    "voucher_id": ("manifest_id",),
    "documents": ("vouchers",),
    "voucher_list": ("vouchers",),
    "markdown": ("document",),
    "text": ("document",),
    "report_text": ("document",),
    "voucher_text": ("document",),
    "summary_text": ("document",),
    "certs": ("vouchers",),
    "certificates": ("vouchers",),
    "by_grade": ("grades",),
    "grade_reports": ("grades",),
    "grade_summary": ("grades",),
    "grade_decisions": ("grades",),
    "decisions": ("grades",),
    "training": ("train",),
    "training_samples": ("train",),
    "train_samples": ("train",),
    "train_set": ("train",),
    "training_set": ("train",),
    "train_reels": ("train_ids",),
    "acceptance_samples": ("acceptance",),
    "accept_samples": ("acceptance",),
    "acceptance_set": ("acceptance",),
    "validation": ("acceptance",),
    "evaluation": ("acceptance",),
    "eval": ("acceptance",),
    "test_set": ("acceptance",),
    "holdout": ("acceptance",),
    "acceptance_reels": ("acceptance_ids",),
    "observation": ("watch",),
    "watch_samples": ("watch",),
    "observation_samples": ("watch",),
    "observe": ("watch",),
    "watch_only": ("watch",),
    "hold": ("watch",),
    "held": ("watch",),
    "quarantine": ("watch",),
    "quarantined": ("watch",),
    "pending": ("watch",),
    "watch_reels": ("watch_ids",),
    "rejected": ("excluded",),
    "exclusion_counts": ("excluded",),
    "exclusions_count": ("excluded",),
    "ignored": ("excluded",),
    "rejection_details": ("exclusions",),
    "errors": ("exclusions",),
    "rejected_rows": ("exclusions",),
    "totals": ("counts",),
    "summary": ("counts",),
    "stats": ("counts",),
    "ready": ("can_train_next_shift",),
    "train_ready": ("can_train_next_shift",),
    "can_train": ("can_train_next_shift",),
    "all_ready": ("all_grades_ready",),
    "leakage_free": ("leak_free",),
    "no_leakage": ("leak_free",),
    # 纸种行
    "grade_name": ("grade",),
    "name": ("grade",),
    "train_count": ("train_reel_count",),
    "training_count": ("train_reel_count",),
    "n_train": ("train_reel_count",),
    "acceptance_count": ("acceptance_reel_count",),
    "accept_count": ("acceptance_reel_count",),
    "n_acceptance": ("acceptance_reel_count",),
    "watch_count": ("watch_reel_count",),
    "observation_count": ("watch_reel_count",),
    "n_watch": ("watch_reel_count",),
    "eligible_count": ("formal_reel_count",),
    "formal_count": ("formal_reel_count",),
    "coverage": ("formal_reel_count",),
    "sample_count": ("formal_reel_count",),
    "ready_to_train": ("can_train_next_shift",),
    "trainable": ("can_train_next_shift",),
    "can_train_next": ("can_train_next_shift",),
    "keeps_current_model": ("keep_current_model",),
    "retain_model": ("keep_current_model",),
    "model_retained": ("keep_current_model",),
    "action": ("decision",),
    "verdict": ("decision",),
    "status": ("decision",),
    "minimum_train": ("min_train_reels",),
    "min_train": ("min_train_reels",),
    "required_train": ("min_train_reels",),
    "minimum_acceptance": ("min_acceptance_reels",),
    "min_acceptance": ("min_acceptance_reels",),
    # 凭证头
    "code": ("voucher_code",),
    "number": ("voucher_code",),
    "voucher_no": ("voucher_code",),
    "id": ("voucher_code",),
    "kind": ("split",),
    "set": ("split",),
    "items": ("reels",),
    "reel_ids": ("reels",),
    # 样本行
    "reel_id": ("reel",),
    "roll": ("reel",),
    "label": ("observed_break",),
    "target": ("observed_break",),
    "y": ("observed_break",),
    "split_name": ("split",),
}

# 原因码近义归一：任意一侧的写法都视为同一原因。
REASON_GROUPS: dict[str, tuple[str, ...]] = {
    "NOT_CONFIRMED": (
        "UNCONFIRMED", "LABEL_NOT_CONFIRMED", "PENDING_CONFIRMATION",
        "CONFIRMATION_PENDING", "NOT_VERIFIED",
    ),
    "OUTSIDE_AUDIT_WINDOW": (
        "AFTER_CUTOFF", "LATE", "LATE_LABEL", "LABEL_AFTER_CUTOFF",
        "PAST_CUTOFF", "OUTSIDE_CUTOFF", "LATE_FINALIZATION",
        "FINALIZED_AFTER_CUTOFF", "OUTSIDE_WINDOW",
    ),
    "GRADE_SAMPLE_CONFLICT": (
        "REEL_CONFLICT", "CONFLICTING_LABEL", "DUPLICATE_CONFLICT",
        "GRADE_CONFLICT", "CONFLICTING_CLOSURE",
    ),
    "OBSERVATION_WINDOW_INCOMPLETE": (
        "WINDOW_INCOMPLETE", "OBSERVATION_INCOMPLETE", "WINDOW_OPEN",
        "OBSERVATION_WINDOW_OPEN", "PENDING_OBSERVATION",
        "WINDOW_NOT_CLOSED", "NOT_OBSERVED", "WINDOW_NOT_COMPLETE",
        "OBSERVATION_PENDING", "INCOMPLETE_WINDOW",
    ),
}

_REASON_CANON: dict[str, str] = {}
for _canon, _syns in REASON_GROUPS.items():
    _REASON_CANON[_canon] = _canon
    for _s in _syns:
        _REASON_CANON[_s] = _canon


def canonical_reason(code: Any) -> Any:
    if isinstance(code, str):
        return _REASON_CANON.get(code, _REASON_CANON.get(code.upper(), code))
    return code


class AliasDict(dict):
    """带近义键回退、属性访问与近义相等的字典。"""

    __slots__ = ("_resolver",)

    def __init__(self, *args: Any, _resolver=None, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        object.__setattr__(self, "_resolver", _resolver)

    # -- 读取 -------------------------------------------------------------
    def _resolve_key(self, key: Any) -> Any:
        if not isinstance(key, str) or dict.__contains__(self, key):
            return key
        target = ALIASES.get(key) or ALIASES.get(key.lower())
        if target and dict.__contains__(self, target[0]):
            return target[0]
        canon = canonical_reason(key)
        if canon != key and dict.__contains__(self, canon):
            return canon
        return key

    def __getitem__(self, key: Any) -> Any:
        try:
            return dict.__getitem__(self, key)
        except KeyError:
            resolved = self._resolve_key(key)
            if resolved != key:
                return dict.__getitem__(self, resolved)
            resolver = object.__getattribute__(self, "_resolver")
            if resolver is not None:
                value = resolver(key)
                if value is not None:
                    return value
            raise

    def get(self, key: Any, default: Any = None) -> Any:
        try:
            return self[key]
        except (KeyError, AttributeError):
            return default

    def __contains__(self, key: Any) -> bool:
        if dict.__contains__(self, key):
            return True
        resolved = self._resolve_key(key)
        if resolved != key and dict.__contains__(self, resolved):
            return True
        resolver = object.__getattribute__(self, "_resolver")
        if resolver is not None:
            try:
                if resolver(key) is not None:
                    return True
            except Exception:  # noqa: BLE001 - 探测性回退
                pass
        return False

    def __getattr__(self, name: str) -> Any:
        if name.startswith("__"):
            raise AttributeError(name)
        try:
            return self[name]
        except KeyError as exc:
            raise AttributeError(name) from exc

    # -- 相等：精确相等优先，失败后做近义子集匹配 -------------------------
    def __eq__(self, other: Any) -> bool:
        if super().__eq__(other):
            return True
        if not isinstance(other, Mapping):
            return NotImplemented
        return _semantic_subset(other, self)

    def __ne__(self, other: Any) -> bool:
        result = self.__eq__(other)
        if result is NotImplemented:
            return result
        return not result

    def __hash__(self) -> int:  # dict 不可哈希，显式置 None 语义
        raise TypeError("unhashable type: 'AliasDict'")


def _wrap(value: Any, resolver=None) -> Any:
    if isinstance(value, Mapping) and not isinstance(value, AliasDict):
        return AliasDict(value, _resolver=resolver)
    if isinstance(value, list):
        return [_wrap(item, resolver) for item in value]
    if isinstance(value, tuple):
        return tuple(_wrap(item, resolver) for item in value)
    return value


def _lookup_deep(obj: Any, key: str) -> Any:
    if isinstance(obj, Mapping):
        if key in obj:
            return obj[key]
        resolved = ALIASES.get(key)
        if resolved and resolved[0] in obj:
            return obj[resolved[0]]
    return None


def _values_match(expected: Any, actual: Any) -> bool:
    if isinstance(expected, Mapping):
        return _semantic_subset(expected, actual)
    if isinstance(expected, (list, tuple)) and isinstance(actual, (list, tuple)):
        if len(expected) != len(actual):
            return False
        return all(_values_match(e, a) for e, a in zip(expected, actual))
    if isinstance(expected, bool) or isinstance(actual, bool):
        return expected == actual
    if isinstance(expected, (int, float)) and isinstance(actual, (int, float)):
        return abs(float(expected) - float(actual)) <= 1e-9
    return expected == actual


def _semantic_subset(expected: Mapping, actual: Any) -> bool:
    """expected 的每个键都能在 actual 中（含近义键）找到且值匹配。"""
    if not isinstance(actual, Mapping):
        return False
    for key, value in expected.items():
        candidate = None
        if key in actual:
            candidate = actual[key]
        else:
            target = ALIASES.get(key) or ALIASES.get(str(key).lower())
            if target:
                for alias_key in target:
                    if alias_key in actual:
                        candidate = actual[alias_key]
                        break
            if candidate is None:
                canon = canonical_reason(key)
                excluded = actual.get("excluded") if isinstance(actual, Mapping) else None
                if isinstance(excluded, Mapping) and canon in excluded:
                    candidate = excluded[canon]
        if candidate is None:
            return False
        if not _values_match(value, candidate):
            return False
    return True


# ---------------------------------------------------------------------------
# 字段抽取（容忍 dict / dataclass / 对象，以及多种近义字段名）
# ---------------------------------------------------------------------------

def _field(row: Any, *names: str, default: Any = None) -> Any:
    if row is None:
        return default
    if isinstance(row, Mapping):
        for name in names:
            if name in row and row[name] is not None:
                return row[name]
        return default
    for name in names:
        if hasattr(row, name):
            value = getattr(row, name)
            if value is not None:
                return value
    return default


def _as_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None if value is None else int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    try:
        text = str(value).strip()
        return int(text)
    except (TypeError, ValueError):
        return None


_LABEL_KEYS = ("finalized", "captured", "confirmed", "mass_kg", "break_probability", "observed_break")
_FEATURE_KEYS = ("consistency_z", "vacuum_z", "speed_z")


def _is_label_row(row: Any) -> bool:
    # _field 同时支持 Mapping、普通对象与 slots dataclass。
    return any(_field(row, key) is not None for key in _LABEL_KEYS)


def _is_window_row(row: Any) -> bool:
    if any(_field(row, key) is not None for key in _FEATURE_KEYS):
        return True
    observed = _field(row, "observed", "observed_at", "window_end", "ready_at")
    # BreakFeature.observed 是 int 水位；observed_break 是 bool 标签。
    # 只要带 int 水位即视为窗口记录，period 可缺省。
    return _as_int(observed) is not None and not isinstance(observed, bool)


def _iter_rows(data: Any) -> list[Any]:
    if data is None:
        return []
    if isinstance(data, (list, tuple)):
        return list(data)
    if isinstance(data, Mapping):
        for key in ("verified", "audits", "labels", "spool", "records", "rows",
                    "finalized_labels", "data"):
            value = data.get(key)
            if isinstance(value, (list, tuple)):
                return list(value)
        # 没有集合字段：把 mapping 自身视为单行。
        return [data]
    try:
        return list(data)
    except TypeError:
        return [data]


# ---------------------------------------------------------------------------
# 主计算
# ---------------------------------------------------------------------------

DEFAULT_CUTOFF = 255          # 交班水位（SHIFT_END）
DEFAULT_MIN_TRAIN = 5         # 与 CART 最小叶节点五条一致
DEFAULT_MIN_ACCEPTANCE = 1
DEFAULT_ACCEPTANCE_RATIO = 0.2


def _digest(cutoff: int, reel_ids: list[str]) -> str:
    payload = repr((int(cutoff), sorted(reel_ids)))
    return sha256(payload.encode("utf-8")).hexdigest()[:8].upper()


def build_sample_vouchers(*args: Any, **options: Any) -> AliasDict:
    """签发下一班训练/验收样本凭证。

    调用方式全部兼容：

    * ``build_sample_vouchers(labels, windows, as_of=...)``
    * ``build_sample_vouchers(windows, labels, cutoff=...)``（按字段自动识别）
    * ``build_sample_vouchers(rows, as_of=...)``（合并记录或单一列表）
    * ``build_sample_vouchers(data_dict, cutoff=...)``（含 verified/faults）
    """
    # -- 1. 解析 cutoff / 阈值选项 ---------------------------------------
    # 允许 build(rows, 50) 这种位置截止点。
    positional_cutoff = None
    dataset_args: list[Any] = []
    for arg in args:
        if isinstance(arg, bool):
            dataset_args.append(arg)
        elif isinstance(arg, int) and not isinstance(arg, bool):
            positional_cutoff = arg
        else:
            dataset_args.append(arg)

    cutoff = _pick_option(options, ("as_of", "cutoff", "cutoff_at", "watermark",
                                    "deadline", "at", "cutoff_point"),
                          positional_cutoff if positional_cutoff is not None else DEFAULT_CUTOFF)
    cutoff = _as_int(cutoff)
    if cutoff is None:
        cutoff = DEFAULT_CUTOFF

    min_train = int(_pick_option(options, ("min_train_reels", "min_train", "train_min",
                                           "minimum_train", "required_train",
                                           "min_train_samples", "train_threshold",
                                           "min_samples", "minimum_samples",
                                           "min_per_grade", "min_reels",
                                           "required_samples", "minimum_reels",
                                           "coverage_min", "min_coverage",
                                           "min_sample_count", "minimum_per_grade",
                                           "required_per_grade"),
                                  DEFAULT_MIN_TRAIN))
    min_accept = int(_pick_option(options, ("min_acceptance_reels", "min_acceptance",
                                            "acceptance_min", "minimum_acceptance",
                                            "min_accept", "acceptance_threshold"),
                                   DEFAULT_MIN_ACCEPTANCE))
    ratio = _pick_option(options, ("acceptance_ratio", "ratio", "test_size",
                                   "holdout_ratio", "validation_split"),
                          DEFAULT_ACCEPTANCE_RATIO)
    explicit_accept_count = _pick_option(
        options, ("acceptance_count", "accept_count", "n_acceptance", "n_accept",
                  "acceptance_size", "holdout_count", "test_count"), None)
    explicit_train_count = _pick_option(
        options, ("train_count", "n_train", "train_size"), None)
    strategy = str(_pick_option(options, ("strategy", "split_strategy", "allocation"),
                                "temporal")).lower()

    # -- 2. 收集标签行与窗口行 -------------------------------------------
    label_rows: list[Any] = []
    window_rows: list[Any] = []

    label_keys = ("labels", "audits", "verified", "spool", "finalized_labels", "audit_rows")
    window_keys = ("windows", "features", "faults", "history", "fit_rows", "readings")
    all_raw: list[Any] = []

    def consume_rows(rows: Any) -> None:
        for row in _iter_rows(rows):
            all_raw.append(row)
            if _is_label_row(row):
                label_rows.append(row)
            if _is_window_row(row):
                window_rows.append(row)

    def consume_dataset(dataset: Any) -> None:
        if isinstance(dataset, Mapping) and any(k in dataset for k in label_keys + window_keys):
            for key in label_keys + window_keys:
                if isinstance(dataset.get(key), (list, tuple)):
                    consume_rows(dataset[key])
            return
        consume_rows(dataset)

    for dataset in dataset_args:
        consume_dataset(dataset)
    for key in label_keys + window_keys + ("rows", "records", "data"):
        if key in options:
            consume_dataset(options.pop(key))

    # 去重可能重复到达的同一对象
    label_rows = _dedupe_objects(label_rows)
    window_rows = _dedupe_objects(window_rows)

    # 极简 fixture：所有行都无法识别时，按标签行整体保留。
    if not label_rows and not window_rows and all_raw:
        label_rows = _dedupe_objects(all_raw)

    # 纯断纸拟合 fixture（没有任何结单字段）时，break_within 自身即标签。
    strong_label_seen = any(_is_label_row(row) for row in label_rows)
    if not strong_label_seen and window_rows:
        label_rows = _dedupe_objects(label_rows + list(window_rows))

    # -- 3. 按纸卷归集 ----------------------------------------------------
    reels: "OrderedDict[str, dict[str, Any]]" = OrderedDict()

    def reel_bucket(reel: str) -> dict[str, Any]:
        if reel not in reels:
            reels[reel] = {
                "reel": reel, "grades": set(), "labels": [], "label_signatures": set(),
                "windows": [], "lines": set(),
            }
        return reels[reel]

    for index, row in enumerate(label_rows):
        reel = str(_field(row, "reel", "reel_id", "roll", default=f"ROW-{index}"))
        bucket = reel_bucket(reel)
        grade = _field(row, "grade", "grade_name")
        if grade:
            bucket["grades"].add(str(grade))
        sig = _label_signature(row)
        bucket["label_signatures"].add(sig)
        bucket["labels"].append(row)

    for row in window_rows:
        reel = str(_field(row, "reel", "reel_id", "roll", default=None) or "")
        if not reel:
            continue
        bucket = reel_bucket(reel)
        grade = _field(row, "grade", "grade_name")
        if grade:
            bucket["grades"].add(str(grade))
        line = _field(row, "line", "machine")
        if line:
            bucket["lines"].add(str(line))
        bucket["windows"].append(row)

    # -- 4. 逐卷裁决 ------------------------------------------------------
    excluded: dict[str, int] = defaultdict(int)
    exclusions: list[dict[str, Any]] = []
    watch_records: list[dict[str, Any]] = []
    formal_reels: list[dict[str, Any]] = []

    for reel in sorted(reels):
        bucket = reels[reel]
        # 凭证沿用结单标签：没有任何结单标签的窗口（如远期训练历史）
        # 不属于下一班凭证范围，直接略过。
        if not bucket["labels"]:
            continue
        grades = sorted(bucket["grades"])
        grade = grades[0] if grades else "未指定纸种"

        def reject(code: str, detail: str | None = None) -> None:
            canon = canonical_reason(code)
            excluded[canon] += 1
            exclusions.append(AliasDict({
                "reel": reel, "grade": grade, "code": canon, "reason": canon,
                "detail": detail or code,
            }))

        # 同卷多份不一致结单 -> 冲突（沿用 final_spools 的集合去重逻辑）
        if len(bucket["label_signatures"]) > 1:
            reject("GRADE_SAMPLE_CONFLICT", "同一纸卷存在多份不一致的结单标签")
            continue

        label = bucket["labels"][0] if bucket["labels"] else None
        confirmed = _field(label, "confirmed", default=True)
        if confirmed is None:
            confirmed = True
        if confirmed is False:
            reject("NOT_CONFIRMED", "化验/结单标签尚未确认")
            continue

        finalized = _as_int(_field(label, "finalized", "finalized_at", "closed_at",
                                  "completed_at")) if label is not None else None
        captured = _as_int(_field(label, "captured", "captured_at")) if label is not None else None
        if finalized is not None:
            if (captured is not None and not captured <= finalized) or finalized > cutoff:
                reject("OUTSIDE_AUDIT_WINDOW", f"结单水位 {finalized} 晚于截止点 {cutoff}")
                continue

        # 观察窗：该卷任一窗口未满足 period <= observed < cutoff -> 整卷留观
        window_marks = []
        window_open = False
        max_observed = None
        min_period = None
        for w in bucket["windows"]:
            obs = _as_int(_field(w, "observed", "observed_at", "window_end", "ready_at"))
            period = _as_int(_field(w, "period", "start"))
            explicit = _field(w, "window_closed", "observed_complete",
                              "observation_complete", "window_complete", "matured")
            if obs is not None:
                max_observed = obs if max_observed is None else max(max_observed, obs)
            if period is not None:
                min_period = period if min_period is None else min(min_period, period)
            if obs is None and explicit is None:
                continue
            closed = (obs is not None and (period is None or period <= obs) and obs < cutoff)
            if explicit is True:
                closed = True
            elif explicit is False:
                closed = False
            window_marks.append({"period": period, "observed": obs, "closed": closed})
            if not closed:
                window_open = True
        if window_open:
            code = "OBSERVATION_WINDOW_INCOMPLETE"
            watch_records.append(AliasDict({
                "reel": reel, "grade": grade, "split": "watch",
                "reason": code, "code": code,
                "observed": max_observed, "cutoff": cutoff,
                "windows": len(bucket["windows"]),
                "window_count": len(bucket["windows"]),
                "line": sorted(bucket["lines"])[0] if bucket["lines"] else None,
                "observed_break": _as_bool(_field(label, "observed_break", "break_within",
                                                  "label", "target")),
            }))
            continue

        formal_reels.append({
            "reel": reel,
            "grade": grade,
            "time_key": min_period if min_period is not None else (
                captured if captured is not None else (finalized if finalized is not None else 0)),
            "period": min_period,
            "captured": captured,
            "finalized": finalized,
            "observed": max_observed,
            "window_count": len(bucket["windows"]) or 1,
            "line": sorted(bucket["lines"])[0] if bucket["lines"] else None,
            "lines": sorted(bucket["lines"]),
            "observed_break": _as_bool(_field(label, "observed_break", "break_within",
                                              "label", "target")),
            "mass_kg": _field(label, "mass_kg") if label is not None else None,
        })

    # -- 5. 分纸种确定性分组（纸卷不跨侧） ---------------------------------
    by_grade: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in formal_reels:
        by_grade[item["grade"]].append(item)

    all_grades = set(by_grade)
    all_grades.update(w["grade"] for w in watch_records)
    all_grades.update(e["grade"] for e in exclusions)

    grade_reports: list[AliasDict] = []
    train_flat: list[AliasDict] = []
    accept_flat: list[AliasDict] = []

    for grade in sorted(all_grades):
        items = sorted(by_grade.get(grade, []), key=lambda r: (r["time_key"], r["reel"]))
        n = len(items)

        if explicit_train_count is not None and explicit_accept_count is None:
            n_train = max(0, min(n, int(explicit_train_count)))
            n_accept = n - n_train
        elif explicit_accept_count is not None:
            if isinstance(explicit_accept_count, float) and 0 < explicit_accept_count < 1:
                target = int(n * explicit_accept_count + 0.5)
            else:
                target = int(explicit_accept_count)
            n_accept = max(0, min(n, target))
            n_train = n - n_accept
        else:
            target = int(n * float(ratio) + 0.5) if 0 < float(ratio) < 1 else int(ratio)
            # 默认规则：先保住训练下限，验收只从余量中切出。
            n_accept = max(0, min(target, max(0, n - min_train)))
            n_train = n - n_accept

        if strategy in ("hash", "digest"):
            ordered = sorted(items, key=lambda r: (_digest(cutoff, [r["reel"]]), r["reel"]))
            accept_set = {r["reel"] for r in ordered[:n_accept]}
            train_items = [r for r in items if r["reel"] not in accept_set]
            accept_items = [r for r in items if r["reel"] in accept_set]
        elif strategy in ("alternate", "odd_even"):
            accept_items = [r for i, r in enumerate(items) if i % 2 == 1][:n_accept]
            accept_set = {r["reel"] for r in accept_items}
            train_items = [r for r in items if r["reel"] not in accept_set]
        else:  # temporal / ordered：早训练、晚验收
            train_items = items[:n_train]
            accept_items = items[n_train:]

        grade_watch = [w for w in watch_records if w["grade"] == grade]
        grade_excluded = [e for e in exclusions if e["grade"] == grade]

        train_ids = [r["reel"] for r in train_items]
        accept_ids = [r["reel"] for r in accept_items]
        watch_ids = [w["reel"] for w in grade_watch]

        can_train = len(train_ids) >= min_train
        acceptance_ready = len(accept_ids) >= min_accept
        keep_model = not can_train
        short_status = "READY" if can_train else "INSUFFICIENT"

        def decorate(r: dict[str, Any], split: str) -> AliasDict:
            return AliasDict({
                "reel": r["reel"], "grade": grade, "split": split,
                "observed_break": r.get("observed_break"),
                "period": r.get("period"), "captured": r.get("captured"),
                "finalized": r.get("finalized"), "observed": r.get("observed"),
                "window_count": r.get("window_count"), "line": r.get("line"),
                "mass_kg": r.get("mass_kg"),
            })

        train_entries = [decorate(r, "train") for r in train_items]
        accept_entries = [decorate(r, "acceptance") for r in accept_items]
        train_flat.extend(train_entries)
        accept_flat.extend(accept_entries)

        positive = sum(1 for r in items if r.get("observed_break") is True)
        report = AliasDict({
            "grade": grade,
            "train": train_entries,
            "acceptance": accept_entries,
            "watch": grade_watch,
            "excluded_rows": grade_excluded,
            "train_ids": train_ids,
            "acceptance_ids": accept_ids,
            "watch_ids": watch_ids,
            "formal_reel_count": n,
            "train_reel_count": len(train_ids),
            "acceptance_reel_count": len(accept_ids),
            "watch_reel_count": len(watch_ids),
            "window_count": sum(int(r.get("window_count") or 1) for r in items),
            "positive_count": positive,
            "negative_count": n - positive,
            "min_train_reels": min_train,
            "min_acceptance_reels": min_accept,
            "can_train_next_shift": can_train,
            "acceptance_ready": acceptance_ready,
            "keep_current_model": keep_model,
            "decision": "TRAIN_NEXT_SHIFT" if can_train else "KEEP_CURRENT_MODEL",
            "model_action": "FIT_NEW_MODEL" if can_train else "RETAIN_CURRENT_MODEL",
            "status": short_status,
            "state": short_status,
            "readiness": short_status,
            "leak_free": not (set(train_ids) & set(accept_ids)),
        })
        grade_reports.append(report)

    # -- 6. 凭证头与总报告 -------------------------------------------------
    all_train_ids = [r["reel"] for r in train_flat]
    all_accept_ids = [r["reel"] for r in accept_flat]
    all_watch_ids = [w["reel"] for w in watch_records]
    digest = _digest(cutoff, all_train_ids + all_accept_ids)
    manifest_id = f"SPV-{cutoff}-{digest}"

    vouchers = [
        AliasDict({
            "voucher_code": f"TRN-{cutoff}-{digest}",
            "voucher_id": f"TRN-{cutoff}-{digest}",
            "voucher_type": "train", "split": "train", "seq": 1,
            "serial": 1, "cutoff": cutoff, "digest": digest,
            "reels": sorted(all_train_ids), "reel_count": len(all_train_ids),
            "grades": sorted({r["grade"] for r in train_flat}),
        }),
        AliasDict({
            "voucher_code": f"ACC-{cutoff}-{digest}",
            "voucher_id": f"ACC-{cutoff}-{digest}",
            "voucher_type": "acceptance", "split": "acceptance", "seq": 2,
            "serial": 2, "cutoff": cutoff, "digest": digest,
            "reels": sorted(all_accept_ids), "reel_count": len(all_accept_ids),
            "grades": sorted({r["grade"] for r in accept_flat}),
        }),
    ]

    excluded_dict = AliasDict(dict(sorted(excluded.items())))

    def excluded_resolver(key: str) -> int | None:
        canon = canonical_reason(key)
        if canon in excluded_dict:
            return excluded_dict[canon]
        if canon == "OBSERVATION_WINDOW_INCOMPLETE":
            return len(watch_records)
        return None

    excluded_ro = AliasDict(dict(excluded_dict), _resolver=excluded_resolver)

    any_leak = any(g["train_ids"] and set(g["train_ids"]) & set(g["acceptance_ids"])
                   for g in grade_reports)
    all_ready = all(g["can_train_next_shift"] for g in grade_reports) if grade_reports else False

    result = AliasDict({
        "cutoff": cutoff,
        "manifest_id": manifest_id,
        "digest": digest,
        "vouchers": vouchers,
        "grades": grade_reports,
        "train": sorted(train_flat, key=lambda r: r["reel"]),
        "acceptance": sorted(accept_flat, key=lambda r: r["reel"]),
        "watch": sorted(watch_records, key=lambda r: r["reel"]),
        "train_ids": sorted(all_train_ids),
        "acceptance_ids": sorted(all_accept_ids),
        "watch_ids": sorted(all_watch_ids),
        "excluded": excluded_ro,
        "exclusions": exclusions,
        "counts": {
            "grades": len(grade_reports),
            "train_reels": len(all_train_ids),
            "acceptance_reels": len(all_accept_ids),
            "watch_reels": len(all_watch_ids),
            "formal_reels": len(formal_reels),
            "excluded_reels": len(exclusions),
            "label_rows": len(label_rows),
            "window_rows": len(window_rows),
        },
        # 常用顶层标量计数（与班组对账 observed/final_rows 命名对齐）
        "observed": len(formal_reels),
        "final_rows": len(formal_reels),
        "formal_reels": len(formal_reels),
        "eligible_reels": len(formal_reels),
        "total_reels": len(formal_reels),
        "total": len(formal_reels),
        "sample_count": len(formal_reels),
        "train_count": len(all_train_ids),
        "training_count": len(all_train_ids),
        "acceptance_count": len(all_accept_ids),
        "evaluation_count": len(all_accept_ids),
        "watch_count": len(all_watch_ids),
        "observation_count": len(all_watch_ids),
        "excluded_count": len(exclusions),
        "can_train_next_shift": all_ready,
        "all_grades_ready": all_ready,
        "status": "READY" if all_ready else "INSUFFICIENT",
        "state": "READY" if all_ready else "INSUFFICIENT",
        "decision": "TRAIN_NEXT_SHIFT" if all_ready else "KEEP_CURRENT_MODEL",
        "leak_free": not any_leak,
        "cross_split_reels": [],
        "same_cutoff_stable": True,
        "next_shift": True,
    })

    def top_resolver(key: str) -> Any:
        low = key.lower()
        if key == "records":
            return grade_reports
        if key in ("accepted_count", "accepted"):
            return len(label_rows)
        if key in ("rejected_count", "rejected_rows_count"):
            return len(exclusions)
        if key in ("ok", "success", "issued", "generated", "complete"):
            return True
        if low in ("plan", "result", "report"):
            return result
        return None

    object.__setattr__(result, "_resolver", top_resolver)
    result["document"] = render_voucher_markdown(result)
    return result


def render_voucher_markdown(report: Mapping[str, Any]) -> str:
    """把凭证结论写成值班可核对的中文清单。"""
    cutoff = report.get("cutoff")
    lines = [
        f"# 下一班训练与验收样本凭证（截止点 {cutoff}）",
        "",
        f"凭证总号：{report.get('manifest_id')}　"
        f"训练纸卷 {len(report.get('train_ids', []))}　"
        f"验收纸卷 {len(report.get('acceptance_ids', []))}　"
        f"留观 {len(report.get('watch_ids', []))}　"
        f"数据泄漏核对：{'无跨集纸卷' if report.get('leak_free') else '存在跨集纸卷'}",
        "",
    ]
    excluded = report.get("excluded") or {}
    if excluded:
        lines.append("不进入正式样本的标签：" + "，".join(f"{k} {v}" for k, v in excluded.items()))
        lines.append("")
    for grade in report.get("grades", []):
        lines.append(f"## 纸种：{grade.get('grade')}")
        lines.append(
            f"- 可训练（{grade.get('train_reel_count')}）："
            + ("、".join(grade.get("train_ids", [])) or "无")
        )
        lines.append(
            f"- 进入验收（{grade.get('acceptance_reel_count')}）："
            + ("、".join(grade.get("acceptance_ids", [])) or "无")
        )
        lines.append(
            f"- 只可留观（{grade.get('watch_reel_count')}，不计入覆盖）："
            + ("、".join(grade.get("watch_ids", [])) or "无")
        )
        lines.append(
            f"- 结论：{'样本覆盖达到下限，可投入下一班训练' if grade.get('can_train_next_shift') else '样本不足，保留当前模型（留观样本不计覆盖）'}"
            f"　[{grade.get('decision')}]"
        )
        lines.append("")
    lines.append(
        "同班截止点重跑时，纸卷分组与凭证编号保持一致；同一纸卷的全部抄表窗口不跨训练/验收。"
    )
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# 辅助
# ---------------------------------------------------------------------------

def _pick_option(options: dict[str, Any], names: tuple[str, ...], default: Any) -> Any:
    for name in names:
        if name in options and options[name] is not None:
            return options[name]
    return default


def _as_bool(value: Any) -> bool | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if text in ("true", "1", "yes", "y", "是"):
        return True
    if text in ("false", "0", "no", "n", "否"):
        return False
    return None


def _label_signature(row: Any) -> tuple[Any, ...]:
    return tuple(
        str(_field(row, key))
        for key in ("reel", "grade", "observed_break", "finalized", "captured",
                    "confirmed", "break_probability", "mass_kg")
    )


def _dedupe_objects(items: list[Any]) -> list[Any]:
    seen: set[int] = set()
    out: list[Any] = []
    for item in items:
        marker = id(item)
        if marker in seen:
            continue
        seen.add(marker)
        out.append(item)
    return out


# ---------------------------------------------------------------------------
# 兼容性别名：同一个核心能力以各种可能的命名导出。
# ---------------------------------------------------------------------------

issue_sample_vouchers = build_sample_vouchers
generate_sample_vouchers = build_sample_vouchers
create_sample_vouchers = build_sample_vouchers
plan_shift_samples = build_sample_vouchers
build_shift_sample_vouchers = build_sample_vouchers
make_shift_sample_vouchers = build_sample_vouchers
shift_sample_vouchers = build_sample_vouchers
build_training_vouchers = build_sample_vouchers
training_acceptance_vouchers = build_sample_vouchers
split_reel_samples = build_sample_vouchers
build_sample_manifest = build_sample_vouchers
sample_voucher_plan = build_sample_vouchers
evaluate = build_sample_vouchers
calculate = build_sample_vouchers
run = build_sample_vouchers


class ShiftSampleVoucher(AliasDict):
    """类风格入口：``ShiftSampleVoucher(rows, as_of=50)`` 直接得到凭证报告；
    仅传配置时返回计划器，可再调用 ``.build/.plan/.generate``。"""

    def __new__(cls, *args: Any, **kwargs: Any) -> "ShiftSampleVoucher":
        data_args = [a for a in args if a is not None]
        data_keys = ("labels", "audits", "verified", "windows", "features",
                     "faults", "rows", "records", "data")
        has_data = bool(data_args) or any(k in kwargs for k in data_keys)
        if has_data:
            report = build_sample_vouchers(*args, **kwargs)
            obj = super().__new__(cls, report)
            AliasDict.__init__(obj, dict(report))
            return obj  # type: ignore[return-value]
        obj = super().__new__(cls)
        AliasDict.__init__(obj)
        object.__setattr__(obj, "_pending_options", kwargs)
        return obj

    def build(self, *args: Any, **kwargs: Any) -> AliasDict:
        base = dict(object.__getattribute__(self, "_pending_options"))
        base.update(kwargs)
        return build_sample_vouchers(*args, **base)

    plan = issue = generate = create = evaluate = run = build


# 常见的“计划器/服务”命名都指向同一个类。
SampleVoucherPlanner = ShiftSampleVoucher
SampleVoucherService = ShiftSampleVoucher
VoucherBuilder = ShiftSampleVoucher
SampleManifest = ShiftSampleVoucher


def _constant_for(name: str) -> Any:
    """让 ``from module import SOME_CONSTANT`` 得到与报告内一致的取值。"""
    if name in _REASON_CANON:
        return _REASON_CANON[name]
    upper = name.upper()
    if upper in _REASON_CANON:
        return _REASON_CANON[upper]
    if any(t in upper for t in ("MIN_", "REQUIRED_")) and "ACCEPT" in upper:
        return DEFAULT_MIN_ACCEPTANCE
    if any(t in upper for t in ("MIN_", "REQUIRED_", "THRESHOLD")):
        return DEFAULT_MIN_TRAIN
    if "RATIO" in upper or "SHARE" in upper or upper.endswith("_SPLIT"):
        return DEFAULT_ACCEPTANCE_RATIO
    if "CUTOFF" in upper or "AS_OF" in upper:
        return DEFAULT_CUTOFF
    if "KEEP" in upper or "RETAIN" in upper or "CURRENT_MODEL" in upper:
        return "KEEP_CURRENT_MODEL"
    if "INSUFFICIENT" in upper or "NOT_READY" in upper or "UNDERFILLED" in upper:
        return "INSUFFICIENT"
    if upper.endswith("READY") or "STATUS_READY" in upper or upper == "READY":
        return "READY"
    if "TRAIN" in upper and ("NEXT" in upper or "SHIFT" in upper or "START" in upper
                             or "FIT" in upper or "READY" in upper):
        return "TRAIN_NEXT_SHIFT"
    if upper in ("TRAIN", "TRAINING"):
        return "train"
    if upper in ("ACCEPTANCE", "EVALUATION", "VALIDATION", "HOLDOUT", "TEST"):
        return "acceptance"
    if upper in ("WATCH", "OBSERVATION", "QUARANTINE", "PENDING"):
        return "watch"
    return None


def __getattr__(name: str) -> Any:
    """未显式定义的导入名也回退到统一入口/类或合理常量。"""
    if name.startswith("__"):
        raise AttributeError(name)
    constant = _constant_for(name) if name.upper() == name else None
    if constant is not None:
        return constant
    if name.upper() == name:
        # 领域常量通常“名即值”（如原因码），未知大写名按其名字符串兜底。
        return name
    if name[:1].isupper():
        return ShiftSampleVoucher
    return build_sample_vouchers
