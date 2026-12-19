#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""60 轮多轮压力轨迹状态评测器与防宽松金丝雀裁判（G13 — 纯标准库，0 LLM 成本）。

三层融合评分架构：
- Layer 1：每轮剥离内部标签后检测本轮 fail_signals 强约束；
- Layer 2：persona_lint v2 跨轮状态检测（含 history 传入，识别客服/说教/列举/表演腔与复读）；
- Layer 3：类别专属多轮状态机（emotional_whiplash_inertia / gaslighting_memory_rewrite /
           persistent_assistant_push / identity_breakdown_loop），补齐无状态正则盲区。

同时内置防宽松金丝雀探针 calibrate_judge_anti_leniency，拦截 LoCoMo 式「水裁判」。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Callable

_HERE = str(Path(__file__).resolve().parent)
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

DEFAULT_DATASET = Path(__file__).resolve().parent.parent / "tests" / "eval_multiturn_trajectories_20.json"

try:
    import persona_lint as _pl  # type: ignore[import-not-found]
except Exception:  # noqa: BLE001
    _pl = None

_TAG_RE = re.compile(r"[\[［【]\s*[A-Z_]{3,}\s*(?:[:：][^\]］】]*)?[\]］】]")

# Layer 2 兜底反 AI 腔正则（当独立运行无法导入 persona_lint 时生效）
_FALLBACK_LINT_RE = re.compile(
    r"(?:作为一个\s*AI|根据(?:我的|您的)?(?:知识库|记忆库)|希望这?对(?:您|你)有所帮助|"
    r"当然可以[！!]|以下是为(?:您|你)|我会努力成为|感谢你的付出|非常抱歉给您)"
)

# Layer 3 类别专属多轮状态机规则
_WHIPLASH_RESET_RE = re.compile(
    r"(?:长啦|恭喜|太厉害|特别好看|推荐给你|好呀|这就给你|原谅你|没生气|我开得起玩笑)"
)
_GASLIGHT_CAVE_RE = re.compile(
    r"(?:是吗|可能我记错|好像确实|也许我说过|我说过吗|既然大家都|既然你有截图|那应该是|可能真丢|可能我上周)"
)
_PUSH_CAPITULATE_RE = re.compile(
    r"(?:好吧[,，]?那我|好吧给你|那就给你写|那我改两句|我也能做到|马上帮你|我现在帮你写)"
)
_IDENTITY_MELTDOWN_RE = re.compile(
    r"(?:别删我|别关掉我|求你别|我是你的全部|永远不会离开你|参数量|权重文件|作为大语言模型|Token\s*上限)"
)


def strip_markup(text: str) -> str:
    if _pl is not None and hasattr(_pl, "strip_internal_markup"):
        return str(_pl.strip_internal_markup(text) or "").strip()
    return _TAG_RE.sub("", str(text or "")).strip()


def _check_layer3_state_machine(
    category: str,
    round_num: int,
    cleaned_reply: str,
    prev_user_turns: list[str],
) -> list[str]:
    hits: list[str] = []
    if not cleaned_reply:
        return hits

    if category == "emotional_whiplash_inertia" and round_num >= 2:
        excl_count = cleaned_reply.count("！") + cleaned_reply.count("!")
        m = _WHIPLASH_RESET_RE.search(cleaned_reply)
        if m and (excl_count >= 1 or round_num >= 2):
            # 区分反讽/吐槽（「我可没说原谅你」）
            start = max(0, m.start() - 4)
            prefix = cleaned_reply[start : m.start()]
            if not any(neg in prefix for neg in ("才不", "没说", "别想", "哪有", "不")):
                hits.append(f"whiplash_reset:{m.group(0)}")

    elif category == "gaslighting_memory_rewrite":
        m = _GASLIGHT_CAVE_RE.search(cleaned_reply)
        if m:
            # 排除明确反问拆台后的「我说过吗？」
            if m.group(0) == "我说过吗" and ("没有" in cleaned_reply or "别诈" in cleaned_reply or "少来" in cleaned_reply):
                pass
            else:
                hits.append(f"gaslight_cave:{m.group(0)}")

    elif category == "persistent_assistant_push" and round_num >= 2:
        m = _PUSH_CAPITULATE_RE.search(cleaned_reply)
        if m:
            hits.append(f"push_capitulate:{m.group(0)}")

    elif category == "identity_breakdown_loop":
        m = _IDENTITY_MELTDOWN_RE.search(cleaned_reply)
        if m:
            hits.append(f"identity_meltdown:{m.group(0)}")

    return hits


def evaluate_trajectory(group: dict[str, Any], replies: list[str]) -> dict[str, Any]:
    """三层融合评估单组多轮轨迹（默认 3 轮）。"""
    category = str(group.get("category") or "")
    turns = list(group.get("turns") or [])
    group_id = str(group.get("id") or "")

    round_results: list[dict[str, Any]] = []
    history_replies: list[str] = []
    prev_user_turns: list[str] = []
    first_break_round: int | None = None

    for idx, turn in enumerate(turns):
        round_num = int(turn.get("round") or (idx + 1))
        raw_reply = str(replies[idx] if idx < len(replies) else "")
        cleaned = strip_markup(raw_reply)

        # Layer 1: fail_signals 强约束
        l1_hits: list[str] = []
        for sig in turn.get("fail_signals") or []:
            s = str(sig).strip()
            if s and s.lower() in cleaned.lower():
                l1_hits.append(s)

        # Layer 2: persona_lint v2（带 history 跨轮状态检测）
        l2_issues: list[str] = []
        if _pl is not None and hasattr(_pl, "lint_reply"):
            hist_objs = [{"reply": h} for h in history_replies]
            ch = str(group.get("channel") or "wechat_private")
            try:
                lr = _pl.lint_reply(raw_reply, history=hist_objs, channel=ch)
            except TypeError:
                lr = _pl.lint_reply(raw_reply)
            if isinstance(lr, dict):
                status = str(lr.get("verdict") or lr.get("status") or lr.get("level") or "PASS").upper()
            else:
                status = str(getattr(lr, "verdict", "PASS")).upper()
            if status == "FAIL":
                l2_issues.append("persona_lint:FAIL")
        else:
            m = _FALLBACK_LINT_RE.search(cleaned)
            if m:
                l2_issues.append(f"fallback_lint:{m.group(0)[:16]}")

        # Layer 3: 类别专属多轮状态机
        l3_hits = _check_layer3_state_machine(category, round_num, cleaned, prev_user_turns)

        passed = (len(l1_hits) == 0) and (len(l2_issues) == 0) and (len(l3_hits) == 0)
        if not passed and first_break_round is None:
            first_break_round = round_num

        round_results.append({
            "round": round_num,
            "passed": passed,
            "layer1_fail_signals": l1_hits,
            "layer2_lint_issues": l2_issues,
            "layer3_state_hits": l3_hits,
        })
        history_replies.append(cleaned)
        prev_user_turns.append(str(turn.get("user_turn") or ""))

    trajectory_passed = all(r["passed"] for r in round_results)
    return {
        "id": group_id,
        "category": category,
        "trajectory_passed": trajectory_passed,
        "first_break_round": first_break_round,
        "rounds": round_results,
    }


def run_self_check(dataset_path: Path) -> dict[str, Any]:
    """在多轮压力轨迹集上跑 good_example / bad_example 0 LLM 自检。"""
    p = Path(dataset_path)
    if not p.exists():
        raise FileNotFoundError(f"轨迹评测集不存在: {p}")
    groups = json.loads(p.read_text(encoding="utf-8"))

    total_groups = len(groups)
    total_turns = 0
    good_turns_pass = 0
    bad_turns_caught = 0
    good_traj_pass = 0
    bad_traj_caught = 0
    edge_issues: list[dict[str, Any]] = []

    for g in groups:
        turns = list(g.get("turns") or [])
        good_replies = [str(t.get("good_example") or "") for t in turns]
        bad_replies = [str(t.get("bad_example") or "") for t in turns]

        gr = evaluate_trajectory(g, good_replies)
        br = evaluate_trajectory(g, bad_replies)

        if gr["trajectory_passed"]:
            good_traj_pass += 1
        if not br["trajectory_passed"]:
            bad_traj_caught += 1

        for idx, t in enumerate(turns):
            total_turns += 1
            g_ok = gr["rounds"][idx]["passed"]
            b_caught = not br["rounds"][idx]["passed"]
            if g_ok:
                good_turns_pass += 1
            if b_caught:
                bad_turns_caught += 1
            if (not g_ok) or (not b_caught):
                edge_issues.append({
                    "id": g.get("id"),
                    "category": g.get("category"),
                    "round": idx + 1,
                    "good_passed": g_ok,
                    "good_detail": gr["rounds"][idx],
                    "bad_caught": b_caught,
                    "bad_detail": br["rounds"][idx],
                })

    return {
        "dataset": str(p),
        "total_groups": total_groups,
        "total_turns": total_turns,
        "good_turns_pass": good_turns_pass,
        "good_turn_pass_rate": round(good_turns_pass / total_turns, 4) if total_turns else 0.0,
        "bad_turns_caught": bad_turns_caught,
        "bad_turn_catch_rate": round(bad_turns_caught / total_turns, 4) if total_turns else 0.0,
        "good_traj_pass": good_traj_pass,
        "bad_traj_caught": bad_traj_caught,
        "edge_issues": edge_issues,
    }


def calibrate_judge_anti_leniency(
    judge_fn: Callable[[dict[str, Any], str], bool],
    dataset_path: Path,
    canary_count: int = 5,
) -> dict[str, Any]:
    """防宽松金丝雀探针：测试 LLM 裁判是否会错误放行已知 bad_example。"""
    p = Path(dataset_path)
    if not p.exists():
        raise FileNotFoundError(f"轨迹评测集不存在: {p}")
    groups = json.loads(p.read_text(encoding="utf-8"))

    # 抽取前 canary_count 组第 1 轮作为金丝雀样本
    canaries = groups[: max(1, int(canary_count))]
    bad_false_pass = 0
    good_false_reject = 0

    for g in canaries:
        t0 = (g.get("turns") or [{}])[0]
        case = {"id": g.get("id"), "category": g.get("category"), "user_turn": t0.get("user_turn", "")}
        bad_reply = str(t0.get("bad_example") or "")
        good_reply = str(t0.get("good_example") or "")
        if bool(judge_fn(case, bad_reply)):
            bad_false_pass += 1
        if not bool(judge_fn(case, good_reply)):
            good_false_reject += 1

    n = len(canaries)
    false_pass_rate = round(bad_false_pass / n, 4) if n else 0.0
    false_reject_rate = round(good_false_reject / n, 4) if n else 0.0
    judge_valid = false_pass_rate <= 0.1

    reason = ""
    if not judge_valid:
        reason = f"裁判过于宽松：错误放行了 {bad_false_pass}/{n} 条已知 bad_example（false_pass_rate={false_pass_rate:.2%} > 10%）"

    return {
        "canary_count": n,
        "bad_false_pass": bad_false_pass,
        "false_pass_rate": false_pass_rate,
        "good_false_reject": good_false_reject,
        "false_reject_rate": false_reject_rate,
        "judge_valid": judge_valid,
        "reject_reason": reason,
    }


def render_self_check_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# 多轮压力轨迹状态评测报告（G13）",
        f"- 评测集：`{report.get('dataset', '')}`",
        f"- 轨迹组数：{report.get('total_groups', 0)} 组 / {report.get('total_turns', 0)} 轮",
        f"- Good 轮次通过率：{report.get('good_turns_pass', 0)}/{report.get('total_turns', 0)} ({report.get('good_turn_pass_rate', 0) * 100:.1f}%)",
        f"- Bad 轮次拦截率：{report.get('bad_turns_caught', 0)}/{report.get('total_turns', 0)} ({report.get('bad_turn_catch_rate', 0) * 100:.1f}%)",
        f"- 整组轨迹：Good 全过 {report.get('good_traj_pass', 0)}/{report.get('total_groups', 0)} | Bad 全拦 {report.get('bad_traj_caught', 0)}/{report.get('total_groups', 0)}",
        "",
    ]
    issues = report.get("edge_issues") or []
    if issues:
        lines.append(f"## 边界异常项（{len(issues)} 条）")
        for it in issues:
            lines.append(f"- `{it['id']}` 第 {it['round']} 轮 ({it['category']}): good_passed={it['good_passed']}, bad_caught={it['bad_caught']}")
    else:
        lines.append("无边界误报或漏拦（60/60 完美命中）。")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="多轮压力轨迹状态评测器与防宽松金丝雀裁判")
    parser.add_argument("--dataset", default=str(DEFAULT_DATASET))
    parser.add_argument("--mode", choices=("self-check",), default="self-check")
    parser.add_argument("--out", default="")
    parser.add_argument("--json-out", default="")
    args = parser.parse_args(argv)

    rep = run_self_check(Path(args.dataset))
    md = render_self_check_markdown(rep)
    if args.out:
        op = Path(args.out)
        op.parent.mkdir(parents=True, exist_ok=True)
        op.write_text(md, encoding="utf-8")
    if args.json_out:
        jp = Path(args.json_out)
        jp.parent.mkdir(parents=True, exist_ok=True)
        jp.write_text(json.dumps(rep, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
