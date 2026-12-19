"""Packaging & isolation verification suite for biomimetic-memory."""
from __future__ import annotations

import sys as _sys
from pathlib import Path as _Path
_ROOT = _Path(__file__).resolve().parents[1]
for _p in (_ROOT / 'packages' / 'biomimetic_memory', _ROOT / 'chat_bridge' / 'tools', _ROOT):
    if _p.exists() and str(_p) not in _sys.path:
        _sys.path.insert(0, str(_p))


import importlib.util
import io
import json
import re
import sys
import tempfile
import tomllib
import unittest
from contextlib import redirect_stdout
from pathlib import Path

PKG_DIR = _ROOT / "packages" / "biomimetic_memory"
CONFIGS_DIR = PKG_DIR / "configs"

if str(PKG_DIR) not in sys.path:
    sys.path.insert(0, str(PKG_DIR))


def _load_module_from_path(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestBiomimeticMemoryPackaging(unittest.TestCase):
    def test_pyproject_toml_valid_and_zero_deps(self) -> None:
        toml_path = PKG_DIR / "pyproject.toml"
        self.assertTrue(toml_path.is_file(), "pyproject.toml must exist")
        data = tomllib.loads(toml_path.read_text(encoding="utf-8"))
        project = data["project"]
        self.assertEqual(project["name"], "biomimetic-memory")
        self.assertEqual(project["requires-python"], ">=3.10")
        self.assertEqual(project["dependencies"], [])
        self.assertIn("fast", project["optional-dependencies"])
        self.assertTrue(any("numpy" in dep for dep in project["optional-dependencies"]["fast"]))
        scripts = project["scripts"]
        self.assertEqual(scripts["biomimetic-mcp"], "biomimetic_memory.cli:run_mcp")
        self.assertEqual(scripts["biomimetic-proxy"], "biomimetic_memory.cli:run_proxy")
        self.assertEqual(scripts["biomimetic-doctor"], "biomimetic_memory.cli:run_doctor")

    def test_import_isolation_no_host_modules(self) -> None:
        import os  # noqa: PLC0415
        import subprocess  # noqa: PLC0415

        env = dict(os.environ)
        env["PYTHONPATH"] = str(PKG_DIR)
        code = (
            "import sys, biomimetic_memory; "
            "expected=('BiomimeticMemoryEngine','BeforeReplyResult','AfterReplyResult',"
            "'to_openai_messages','to_mcp_tool_schemas','LangGraphBiomimeticStore','__version__'); "
            "assert all(hasattr(biomimetic_memory, n) for n in expected); "
            "bad=[m for m in ('HORMONE','garden','dl_api') if m in sys.modules]; "
            "assert not bad, f'forbidden host modules loaded: {bad}'"
        )
        proc = subprocess.run([sys.executable, "-X", "utf8", "-c", code], env=env, capture_output=True, text=True, timeout=15)
        self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)

    def test_run_doctor_passes_in_tempdir(self) -> None:
        import os  # noqa: PLC0415
        import subprocess  # noqa: PLC0415

        env = dict(os.environ)
        env["PYTHONPATH"] = str(PKG_DIR)
        with tempfile.TemporaryDirectory() as tmp:
            proc = subprocess.run(
                [sys.executable, "-X", "utf8", "-c",
                 "import sys; from biomimetic_memory.cli import run_doctor; raise SystemExit(run_doctor(sys.argv[1:]))",
                 "--data-dir", tmp, "--json"],
                env=env, capture_output=True, text=True, timeout=15,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout)
            report = json.loads(proc.stdout)
            self.assertTrue(report["ok"])
            self.assertTrue(report["python"]["ok"])
            self.assertTrue(report["sqlite"]["ok"])
            self.assertTrue(report["data_dir"]["ok"])
            self.assertEqual(report["bridge"]["forbidden_host_modules_loaded"], [])

    def test_sdk_grounding_and_kv_message_layout(self) -> None:
        from biomimetic_memory import BiomimeticMemoryEngine, to_mcp_tool_schemas, to_openai_messages

        with tempfile.TemporaryDirectory() as tmp:
            engine = BiomimeticMemoryEngine(tmp)
            pre = engine.before_reply("u1", "Alice", "我今天去了图书馆")
            msgs = to_openai_messages(pre, "我今天去了图书馆", system_persona="Persona")
            self.assertEqual(msgs[0]["role"], "system")
            self.assertIn("Persona", msgs[0]["content"])
            self.assertEqual(msgs[-1]["role"], "user")

            # <=2 char outside-only entity must be blocked
            post_bad = engine.after_reply(
                "u1",
                "Alice",
                "今天聊点别的",
                "薄荷",
                outside_text="转发文章里提到了薄荷",
            )
            self.assertFalse(post_bad.is_grounded)
            self.assertEqual(post_bad.grounding_reason, "short_entity_outside_only")

            schemas = to_mcp_tool_schemas()
            names = {s["name"] for s in schemas}
            self.assertIn("biomimetic_before_reply", names)
            self.assertIn("biomimetic_after_reply", names)
            self.assertIn("biomimetic_sleep_consolidate", names)

    def test_examples_run_and_respect_line_limits(self) -> None:
        lg_path = CONFIGS_DIR / "langgraph_minimal_example.py"
        bot_path = CONFIGS_DIR / "generic_bot_webhook_example.py"

        lg_lines = len(lg_path.read_text(encoding="utf-8").splitlines())
        bot_lines = len(bot_path.read_text(encoding="utf-8").splitlines())
        self.assertLess(lg_lines, 45, f"langgraph_minimal_example.py has {lg_lines} lines (must be <45)")
        self.assertLess(bot_lines, 55, f"generic_bot_webhook_example.py has {bot_lines} lines (must be <55)")

        lg_mod = _load_module_from_path("lg_example", lg_path)
        lg_res = lg_mod.run_demo()
        self.assertTrue(lg_res["grounded"])
        self.assertIn("Shanghai", lg_res["dynamic_tail"])

        bot_mod = _load_module_from_path("bot_example", bot_path)
        bot_res = bot_mod.run_demo()
        self.assertFalse(bot_res["skipped"])
        self.assertTrue(bot_res["is_grounded"])

    def test_json_configs_valid_and_privacy_clean(self) -> None:
        json_files = sorted(CONFIGS_DIR.glob("*.json"))
        self.assertGreaterEqual(len(json_files), 2)
        privacy_patterns = [
            re.compile(r"C:\\\\?aihuman", re.IGNORECASE),
            re.compile(r"xiaoyu\.db", re.IGNORECASE),
            re.compile(r"sk-[A-Za-z0-9]{16,}"),
            re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"),
        ]
        for path in json_files:
            raw = path.read_text(encoding="utf-8")
            obj = json.loads(raw)
            self.assertIsInstance(obj, dict)
            for pat in privacy_patterns:
                self.assertIsNone(pat.search(raw), f"privacy pattern {pat.pattern} hit in {path.name}")

        mcp_cfg = json.loads((CONFIGS_DIR / "mcp_claude_cursor.json").read_text(encoding="utf-8"))
        self.assertIn("<YOUR_DATA_DIR>", mcp_cfg["mcpServers"]["biomimetic-memory"]["args"])


if __name__ == "__main__":
    unittest.main()
