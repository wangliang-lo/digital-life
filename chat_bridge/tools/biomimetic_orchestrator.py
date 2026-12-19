#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""统一 Token 预算控管仿生记忆编排器（G11 — 10 大 0-API 仿生模块唯一门面）。

两大核心统一入口：
1. compose_dynamic_memory_tail(...) -> tuple[str, dict]
   - 留白轮 (blank_turn=True) 0 注入 0 token；
   - 严格 P1→P5 优先级 + 硬字数预算（总长绝不超过 max_budget_chars）；
   - 严格隐私隔离（is_owner=False 严禁泄漏周度摘要与爸爸私密双时态事实）；
   - 出口 6 小时口头禅冷却过滤（命中 suppress 自动拦截该块）；
   - 单模块异常隔离，确保在线热路径极速（< 5ms 典型耗时）且永不崩溃。
2. run_nightly_biomimetic_cycle(...) -> dict
   - 串联 6 步夜间 0-API 离线仿生整理闭环（原 db_path 全程只读）。
"""
from __future__ import annotations

import json
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

# 允许同目录相对导入
_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

DEFAULT_DATA_DIR = Path(__file__).resolve().parent.parent / "data"


def _try_import(module_name: str) -> Any:
    try:
        return __import__(module_name)
    except Exception:  # noqa: BLE001
        return None


# 动态可选加载（合入主线后自动全部命中）
bitemporal_facts = _try_import("bitemporal_facts")
sleep_hippocampus = _try_import("sleep_hippocampus")
emotional_residue = _try_import("emotional_residue")
social_impression = _try_import("social_impression")
weekly_rollup = _try_import("weekly_rollup")
attention_gate = _try_import("attention_gate")
fact_extractor_offline = _try_import("fact_extractor_offline")
biomimetic_health_report = _try_import("biomimetic_health_report")


def _now_local(now: datetime | None = None) -> datetime:
    if now is None:
        return datetime.now().astimezone()
    return now if now.tzinfo is not None else now.astimezone()


def _load_tracked_phrases(data_dir: Path) -> list[str]:
    """合并默认追踪短语与 phrase_cooldown.json 中已记录的短语。"""
    phrases: list[str] = []
    if attention_gate is not None and hasattr(attention_gate, "DEFAULT_TRACKED_PHRASES"):
        phrases.extend(str(p) for p in attention_gate.DEFAULT_TRACKED_PHRASES if p)
    cd_path = Path(data_dir) / "phrase_cooldown.json"
    if cd_path.exists():
        try:
            obj = json.loads(cd_path.read_text(encoding="utf-8", errors="ignore"))
            if isinstance(obj, dict):
                for k in obj.keys():
                    ks = str(k).strip()
                    if ks and ks not in phrases:
                        phrases.append(ks)
        except (OSError, json.JSONDecodeError):
            pass
    return phrases


def _filter_private_owner_lines(text: str) -> tuple[str, bool]:
    """非主人视角过滤爸爸私密事实行。"""
    kept: list[str] = []
    filtered = False
    for ln in str(text or "").splitlines():
        if "爸爸·" in ln or ("爸爸" in ln and "【最新状态" in ln):
            filtered = True
            continue
        kept.append(ln)
    return "\n".join(kept).strip(), filtered


def compose_dynamic_memory_tail(
    *,
    query: str,
    data_dir: Path | None = None,
    speaker: str = "",
    contact_id: str = "",
    is_owner: bool = True,
    channel: str = "wechat_private",
    blank_turn: bool = False,
    max_budget_chars: int = 450,
    now: datetime | None = None,
) -> tuple[str, dict[str, Any]]:
    """在线动态尾块统一编排（严格 P1→P5 优先级 + 硬预算 + 隐私隔离 + 冷却过滤）。"""
    t0 = time.perf_counter()
    base = Path(data_dir) if data_dir is not None else DEFAULT_DATA_DIR
    ref_now = _now_local(now)
    budget = max(0, int(max_budget_chars))

    telemetry: dict[str, Any] = {
        "total_chars": 0,
        "budget_chars": budget,
        "elapsed_ms": 0.0,
        "included_blocks": [],
        "suppressed_blocks": [],
        "privacy_filtered": [],
        "channel": str(channel or ""),
        "is_owner": bool(is_owner),
    }

    # 留白轮：0 注入 0 Token
    if blank_turn or budget == 0:
        telemetry["skipped"] = "blank_turn" if blank_turn else "zero_budget"
        telemetry["elapsed_ms"] = round((time.perf_counter() - t0) * 1000.0, 3)
        return "", telemetry

    candidates: list[tuple[str, str]] = []

    # P1: 双时态最新事实与变更（最高优，防旧事实串台）
    if bitemporal_facts is not None and hasattr(bitemporal_facts, "render_conflict_aware_block"):
        try:
            hint = speaker if (is_owner or speaker != "爸爸") else ""
            txt = str(
                bitemporal_facts.render_conflict_aware_block(
                    base / "bitemporal_facts.db",
                    query,
                    subject_hint=hint,
                )
                or ""
            ).strip()
            if txt and not is_owner:
                txt, did_filter = _filter_private_owner_lines(txt)
                if did_filter:
                    telemetry["privacy_filtered"].append("p1_bitemporal_owner_fact")
            if txt:
                candidates.append(("P1_bitemporal", txt))
        except Exception as exc:  # noqa: BLE001
            telemetry["suppressed_blocks"].append({"block": "P1_bitemporal", "reason": f"error:{exc}"})

    # P2: 原话立场演进
    if sleep_hippocampus is not None and hasattr(sleep_hippocampus, "recall_drift_block"):
        try:
            txt = str(
                sleep_hippocampus.recall_drift_block(query, base / "opinion_drift.jsonl", limit=1) or ""
            ).strip()
            if txt:
                candidates.append(("P2_opinion_drift", txt))
        except Exception as exc:  # noqa: BLE001
            telemetry["suppressed_blocks"].append({"block": "P2_opinion_drift", "reason": f"error:{exc}"})

    # P3: 无数字情绪余波
    if emotional_residue is not None and hasattr(emotional_residue, "render_residue_block"):
        try:
            txt = str(emotional_residue.render_residue_block(base, now=ref_now) or "").strip()
            if txt:
                candidates.append(("P3_emotional_residue", txt))
        except Exception as exc:  # noqa: BLE001
            telemetry["suppressed_blocks"].append({"block": "P3_emotional_residue", "reason": f"error:{exc}"})

    # P4: AGA 联系人印象卡（仅当 contact_id 非空）
    if contact_id.strip() and social_impression is not None and hasattr(social_impression, "render_impression_block"):
        try:
            txt = str(
                social_impression.render_impression_block(base, contact_id.strip(), max_chars=110) or ""
            ).strip()
            if txt:
                candidates.append(("P4_social_impression", txt))
        except Exception as exc:  # noqa: BLE001
            telemetry["suppressed_blocks"].append({"block": "P4_social_impression", "reason": f"error:{exc}"})

    # P5: 周度里程碑摘要（硬隐私红线：仅主人可见！）
    if is_owner:
        if weekly_rollup is not None and hasattr(weekly_rollup, "render_latest_weekly_block"):
            try:
                txt = str(weekly_rollup.render_latest_weekly_block(base, max_chars=220) or "").strip()
                if txt:
                    candidates.append(("P5_weekly_milestone", txt))
            except Exception as exc:  # noqa: BLE001
                telemetry["suppressed_blocks"].append({"block": "P5_weekly_milestone", "reason": f"error:{exc}"})
    else:
        telemetry["privacy_filtered"].append("p5_weekly_milestone_non_owner")

    # 出口冷却过滤 + 严格 P1->P5 硬预算装配
    tracked_phrases = _load_tracked_phrases(base)
    has_phrase_gate = attention_gate is not None and hasattr(attention_gate, "phrase_gate")

    selected: list[str] = []
    used_chars = 0

    for name, block in candidates:
        # 检查是否命中 6 小时冷却 suppress
        suppressed_by: str | None = None
        if has_phrase_gate and tracked_phrases:
            for p in tracked_phrases:
                if p in block:
                    try:
                        if attention_gate.phrase_gate(base, p, now=ref_now) == "suppress":
                            suppressed_by = p
                            break
                    except Exception:  # noqa: BLE001
                        continue
        if suppressed_by is not None:
            telemetry["suppressed_blocks"].append({
                "block": name,
                "reason": f"cooldown_suppress:{suppressed_by}",
            })
            continue

        sep_len = 1 if selected else 0
        remaining = budget - used_chars - sep_len
        if remaining <= 0:
            telemetry["suppressed_blocks"].append({"block": name, "reason": "budget_exhausted"})
            continue

        if len(block) <= remaining:
            selected.append(block)
            used_chars += sep_len + len(block)
            telemetry["included_blocks"].append({"block": name, "chars": len(block), "truncated": False})
        elif remaining >= 20:
            clipped = block[: remaining - 1] + "…"
            selected.append(clipped)
            used_chars += sep_len + len(clipped)
            telemetry["included_blocks"].append({"block": name, "chars": len(clipped), "truncated": True})
        else:
            telemetry["suppressed_blocks"].append({"block": name, "reason": "budget_insufficient"})

    rendered = "\n".join(selected)
    telemetry["total_chars"] = len(rendered)
    telemetry["elapsed_ms"] = round((time.perf_counter() - t0) * 1000.0, 3)
    return rendered, telemetry


def run_nightly_biomimetic_cycle(
    db_path: Path,
    data_dir: Path,
    *,
    sleep_hours: float = 7.5,
    now: datetime | None = None,
    use_ollama: bool = False,
) -> dict[str, Any]:
    """一键串联 6 步夜间 0-API 离线仿生整理闭环（原 db_path 全程只读）。"""
    ref_now = _now_local(now)
    base = Path(data_dir)
    base.mkdir(parents=True, exist_ok=True)
    db_p = Path(db_path)
    facts_db = base / "bitemporal_facts.db"

    steps: dict[str, dict[str, Any]] = {}
    t_all = time.perf_counter()

    def _run_step(step_name: str, fn: Any) -> None:
        st0 = time.perf_counter()
        try:
            detail = fn()
            steps[step_name] = {
                "ok": True,
                "elapsed_ms": round((time.perf_counter() - st0) * 1000.0, 2),
                "detail": detail,
            }
        except Exception as exc:  # noqa: BLE001
            steps[step_name] = {
                "ok": False,
                "elapsed_ms": round((time.perf_counter() - st0) * 1000.0, 2),
                "error": str(exc),
            }

    # Step 1: 双时态事实增量抽取
    def step_extract_facts() -> dict[str, Any]:
        if fact_extractor_offline is None:
            return {"skipped": "module_missing"}
        s_struct = fact_extractor_offline.sync_structured_sources(base, facts_db, now=ref_now)
        s_traces = fact_extractor_offline.sync_from_traces_readonly(db_p, base, facts_db)
        return {"structured": s_struct, "traces": s_traces}

    _run_step("1_fact_extractor", step_extract_facts)

    # Step 2: 睡眠期离线海马体整合（艾宾浩斯 + 联想边 + 立场漂移）
    def step_hippocampus() -> dict[str, Any]:
        if sleep_hippocampus is None:
            return {"skipped": "module_missing"}
        return sleep_hippocampus.run_sleep_consolidation(db_p, base, now=ref_now)

    _run_step("2_sleep_hippocampus", step_hippocampus)

    # Step 3: 睡醒情绪余波重置
    def step_residue_reset() -> dict[str, Any]:
        if emotional_residue is None:
            return {"skipped": "module_missing"}
        return emotional_residue.apply_sleep_reset(base, sleep_hours=sleep_hours, now=ref_now)

    _run_step("3_emotional_residue_reset", step_residue_reset)

    # Step 4: 口头禅冷却器夜间遗忘（清理超 7 天记录）
    def step_nightly_forget() -> dict[str, Any]:
        if attention_gate is None:
            return {"skipped": "module_missing"}
        removed = attention_gate.nightly_forget(base, keep_days=7, now=ref_now)
        return {"removed_entries": removed}

    _run_step("4_attention_nightly_forget", step_nightly_forget)

    # Step 5: 周日自动触发周度里程碑压缩
    def step_weekly_rollup() -> dict[str, Any]:
        if ref_now.weekday() != 6:
            return {"skipped": "not_sunday", "weekday": ref_now.weekday()}
        if weekly_rollup is None:
            return {"skipped": "module_missing"}
        art = weekly_rollup.generate_weekly_rollup(
            base,
            use_ollama=use_ollama,
            today=ref_now.date(),
        )
        return {"week_id": art.get("week_id"), "mode": art.get("mode"), "chars": len(art.get("prompt_digest") or "")}

    _run_step("5_weekly_rollup", step_weekly_rollup)

    # Step 6: 当日仿生实验观察战报落盘
    def step_daily_report() -> dict[str, Any]:
        if biomimetic_health_report is None:
            return {"skipped": "module_missing"}
        _, _, out_path = biomimetic_health_report.write_daily_report(db_p, base, now=ref_now)
        return {"report_path": str(out_path) if out_path else ""}

    _run_step("6_daily_health_report", step_daily_report)

    all_ok = all(s.get("ok") for s in steps.values())
    return {
        "ok": all_ok,
        "ran_at": ref_now.isoformat(timespec="seconds"),
        "total_elapsed_ms": round((time.perf_counter() - t_all) * 1000.0, 2),
        "steps": steps,
    }
