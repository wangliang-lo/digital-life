#!/usr/bin/env python3
# -*- coding: utf-8 -*-
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

BRIDGE_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = BRIDGE_DIR.parent
DEFAULT_DATA_DIR = BRIDGE_DIR / "data"
TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))


def _print_json(payload: Any) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, default=str))


def _data_dir(args: argparse.Namespace) -> Path:
    if args.data_dir:
        return Path(args.data_dir).expanduser().resolve()
    return DEFAULT_DATA_DIR


def _db_path(args: argparse.Namespace, default_name: str = "xiaoyu.db") -> Path:
    if args.db:
        return Path(args.db).expanduser().resolve()
    return _data_dir(args) / default_name


def _cmd_cost(args: argparse.Namespace) -> int:
    import eval_runner

    report = eval_runner.run_cost_report(_db_path(args), days=args.days)
    print(eval_runner.format_cost_report_md(report))
    return 0


def _cmd_report(args: argparse.Namespace) -> int:
    import biomimetic_health_report

    _metrics, markdown, out_path = biomimetic_health_report.write_daily_report(
        _db_path(args),
        _data_dir(args),
        dry_run=not args.write,
    )
    print(markdown)
    if out_path:
        print(f"written: {out_path}")
    return 0


def _cmd_lint_calib(args: argparse.Namespace) -> int:
    import persona_lint

    return int(persona_lint.calib_db(_db_path(args), limit=args.limit, as_json=True))


def _cmd_inspect(args: argparse.Namespace) -> int:
    import memory_governance

    timeline = memory_governance.inspect_memory_timeline(
        _db_path(args),
        keyword=args.keyword,
        source=args.source,
        include_suppressed=args.include_suppressed,
        limit=args.limit,
    )
    report, markdown = memory_governance.build_transparency_report(_db_path(args), _data_dir(args))
    _print_json({"timeline": timeline, "report": report, "markdown": markdown})
    return 0


def _cmd_forget(args: argparse.Namespace) -> int:
    import memory_governance

    result = memory_governance.soft_forget(
        _db_path(args),
        _data_dir(args),
        args.memory_ids,
        reason=args.reason,
        dry_run=not args.apply,
    )
    _print_json(result)
    return 0


def _cmd_restore(args: argparse.Namespace) -> int:
    if not args.apply:
        _print_json({
            "dry_run": True,
            "action": "restore",
            "memory_ids": args.memory_ids,
            "db": _db_path(args),
            "audit_dir": _data_dir(args),
        })
        return 0
    import memory_governance

    result = memory_governance.restore_forgotten(
        _db_path(args),
        _data_dir(args),
        args.memory_ids,
    )
    _print_json(result)
    return 0


def _cmd_redact_queue(args: argparse.Namespace) -> int:
    import memory_governance

    data_dir = _data_dir(args)
    if args.enqueue:
        try:
            ids = [int(part.strip()) for part in args.ids.split(",") if part.strip()]
        except ValueError as exc:
            raise ValueError("--ids must be comma-separated integers") from exc
        keywords = [
            part.strip() for part in args.keywords.replace("，", ",").split(",")
            if part.strip()
        ]
        if not ids and not keywords:
            raise ValueError("--enqueue requires --ids or --keywords")
        _print_json(memory_governance.enqueue_redaction(
            data_dir, ids, keywords, reason=args.reason,
        ))
        return 0
    if args.flush:
        _print_json(memory_governance.flush_redaction_queue(
            _db_path(args), data_dir, dry_run=not args.apply,
        ))
        return 0
    _print_json(memory_governance.list_pending_redactions(data_dir))
    return 0


def _cmd_facts(args: argparse.Namespace) -> int:
    import bitemporal_facts

    db = _db_path(args, "bitemporal_facts.db")
    if args.as_of:
        result = bitemporal_facts.query_as_of(db, args.as_of, subject=args.subject)
    elif args.history:
        result = bitemporal_facts.query_fact_history(db, args.subject, args.predicate)
    else:
        result = bitemporal_facts.query_current_facts(
            db,
            subject=args.subject,
            predicate=args.predicate,
        )
    _print_json(result)
    return 0


def _cmd_bench(args: argparse.Namespace) -> int:
    import benchmark_biomimetic_suite
    import multiturn_eval_runner

    dataset = Path(args.dataset).expanduser().resolve() if args.dataset else REPO_ROOT / "tests" / "eval_biomimetic_50.json"
    extra = Path(args.extra_dataset).expanduser().resolve() if args.extra_dataset else REPO_ROOT / "tests" / "eval_adversarial_grok_30.json"
    multiturn = Path(args.multiturn_dataset).expanduser().resolve() if args.multiturn_dataset else REPO_ROOT / "tests" / "eval_multiturn_trajectories_20.json"
    benchmarks = benchmark_biomimetic_suite.run_all_benchmarks(
        rounds=args.rounds,
        n_memories=args.memories,
        dataset_path=dataset,
        extra_dataset_path=extra if extra.exists() else None,
    )
    evaluation = multiturn_eval_runner.run_self_check(multiturn)
    print(benchmark_biomimetic_suite.render_benchmark_markdown(benchmarks))
    _print_json({"multiturn": evaluation})
    return 0


def _cmd_nightly(args: argparse.Namespace) -> int:
    db = _db_path(args)
    data_dir = _data_dir(args)
    if args.dry_run:
        _print_json({
            "dry_run": True,
            "action": "nightly",
            "db": db,
            "data_dir": data_dir,
            "sleep_hours": args.sleep_hours,
            "use_ollama": False,
        })
        return 0
    import biomimetic_orchestrator

    result = biomimetic_orchestrator.run_nightly_biomimetic_cycle(
        db,
        data_dir,
        sleep_hours=args.sleep_hours,
        use_ollama=False,
    )
    _print_json(result)
    return 0


def _add_path_args(parser: argparse.ArgumentParser, *, suppress: bool = False) -> None:
    default = argparse.SUPPRESS if suppress else None
    parser.add_argument("--db", default=default, help="SQLite path; facts defaults to bitemporal_facts.db")
    parser.add_argument("--data-dir", default=default, help="Biomimetic data directory")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Unified 0-API biomimetic operations console")
    _add_path_args(parser)
    sub = parser.add_subparsers(dest="command")

    cost = sub.add_parser("cost", help="Daily token and KV-cache cost report")
    _add_path_args(cost, suppress=True)
    cost.add_argument("--days", type=int, default=None)
    cost.set_defaults(func=_cmd_cost)

    report = sub.add_parser("report", help="Seven-dimension daily health report")
    _add_path_args(report, suppress=True)
    mode = report.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Print only; this is the default")
    mode.add_argument("--write", action="store_true", help="Write the Markdown report")
    report.set_defaults(func=_cmd_report)

    lint = sub.add_parser("lint-calib", help="Read-only persona calibration")
    _add_path_args(lint, suppress=True)
    lint.add_argument("--limit", type=int, default=500)
    lint.set_defaults(func=_cmd_lint_calib)

    inspect = sub.add_parser("inspect", help="Memory timeline and transparency report")
    _add_path_args(inspect, suppress=True)
    inspect.add_argument("--keyword", default="")
    inspect.add_argument("--source", default="")
    inspect.add_argument("--include-suppressed", action="store_true")
    inspect.add_argument("--limit", type=int, default=50)
    inspect.set_defaults(func=_cmd_inspect)

    forget = sub.add_parser("forget", help="Preview or apply soft forgetting")
    _add_path_args(forget, suppress=True)
    forget.add_argument("memory_ids", type=int, nargs="+")
    forget.add_argument("--reason", default="user_requested")
    forget.add_argument("--apply", action="store_true", help="Apply suppressed status; default is preview")
    forget.set_defaults(func=_cmd_forget)

    restore = sub.add_parser("restore", help="Preview or apply restoration")
    _add_path_args(restore, suppress=True)
    restore.add_argument("memory_ids", type=int, nargs="+")
    restore.add_argument("--apply", action="store_true", help="Apply restoration; default is preview")
    restore.set_defaults(func=_cmd_restore)

    facts = sub.add_parser("facts", help="Current, historical, or as-of bitemporal facts")
    _add_path_args(facts, suppress=True)
    facts.add_argument("--subject", default="")
    facts.add_argument("--predicate", default="")
    facts.add_argument("--history", action="store_true")
    facts.add_argument("--as-of", default="")
    facts.set_defaults(func=_cmd_facts)

    bench = sub.add_parser("bench", help="Run full offline benchmarks and multiturn evaluation")
    _add_path_args(bench, suppress=True)
    bench.add_argument("--rounds", type=int, default=200)
    bench.add_argument("--memories", type=int, default=1000)
    bench.add_argument("--dataset", default="")
    bench.add_argument("--extra-dataset", default="")
    bench.add_argument("--multiturn-dataset", default="")
    bench.set_defaults(func=_cmd_bench)

    redact = sub.add_parser("redact-queue", help="List, enqueue, preview, or flush delayed redactions")
    _add_path_args(redact, suppress=True)
    redact_mode = redact.add_mutually_exclusive_group()
    redact_mode.add_argument("--list", action="store_true", help="List pending entries; this is the default")
    redact_mode.add_argument("--enqueue", action="store_true", help="Append a pending redaction")
    redact_mode.add_argument("--flush", action="store_true", help="Preview the queue flush")
    redact.add_argument("--ids", default="", help="Comma-separated book ids")
    redact.add_argument("--keywords", default="", help="Comma-separated keywords")
    redact.add_argument("--reason", default="user_request")
    redact.add_argument("--apply", action="store_true", help="With --flush, apply soft forgetting")
    redact.set_defaults(func=_cmd_redact_queue)

    nightly = sub.add_parser("nightly", help="Run the six-step offline nightly cycle")
    _add_path_args(nightly, suppress=True)
    nightly.add_argument("--sleep-hours", type=float, default=7.5)
    nightly.add_argument("--dry-run", action="store_true", help="Print the plan without writing")
    nightly.set_defaults(func=_cmd_nightly)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not hasattr(args, "func"):
        parser.print_help()
        return 0
    try:
        return int(args.func(args))
    except Exception as exc:  # noqa: BLE001
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
