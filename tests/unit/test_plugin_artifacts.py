"""Validate plugin artifacts (manifest, commands, skills, prompts) parse and contain required fields."""
from __future__ import annotations

import json
import re
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]

VALID_CLI_SUBCOMMANDS = {
    "init", "validate-benchmark", "detect-mode", "read-state", "state-digest", "pick-next",
    "record-result", "check-termination", "generate-pr-body", "archive", "status",
    "acquire-lock", "release-lock", "record-terminated", "reset-tree", "commit-kept",
    "verify-candidate", "push-branch", "log-event", "run",
}


def _parse_frontmatter(md_path: Path) -> dict:
    """Extract YAML frontmatter from a markdown file. Returns {} if none."""
    text = md_path.read_text(encoding="utf-8")
    if not text.startswith("---\n"):
        return {}
    _, frontmatter, _ = text.split("---\n", 2)
    return yaml.safe_load(frontmatter) or {}


def _skill_path(name: str) -> Path:
    return REPO_ROOT / "skills" / name / "SKILL.md"


def _cli_calls(body: str) -> set[str]:
    """Extract sub-command names from `python -m sindri <cmd>` references."""
    return set(re.findall(r"python -m sindri ([a-z][a-z0-9-]*)", body))


class TestPluginManifest:
    def test_plugin_json_exists(self) -> None:
        assert (REPO_ROOT / ".claude-plugin" / "plugin.json").is_file()

    def test_plugin_json_parses(self) -> None:
        data = json.loads((REPO_ROOT / ".claude-plugin" / "plugin.json").read_text())
        assert isinstance(data, dict)

    def test_plugin_json_required_fields(self) -> None:
        data = json.loads((REPO_ROOT / ".claude-plugin" / "plugin.json").read_text())
        for key in ("name", "description", "version", "author"):
            assert key in data, f"missing required field: {key}"
        assert data["name"] == "sindri"

    def test_icon_meets_the_listing_rules(self) -> None:
        """Claude Code takes a square PNG or JPEG, 512-2048 px a side, under 2 MB,
        found at .claude-plugin/icon.png with no manifest entry."""
        import struct

        icon = REPO_ROOT / ".claude-plugin" / "icon.png"
        data = icon.read_bytes()
        assert data[:8] == b"\x89PNG\r\n\x1a\n", "icon.png is not a PNG"
        width, height = struct.unpack(">II", data[16:24])
        assert width == height, f"icon must be square, got {width}x{height}"
        assert 512 <= width <= 2048, f"icon side {width} px is outside 512-2048"
        assert len(data) < 2 * 1024 * 1024, "icon must be under 2 MB"


class TestVersionLockstep:
    """The matched-pair invariant the whole uvx distribution depends on.

    forge.sh pins `sindri-forge==<plugin.json version>`; that version is only
    publishable if `pyproject.toml` (the PyPI package) carries the same number.
    release-please bumps all three together — this guard fails CI loudly if they
    ever diverge, instead of shipping a plugin that pins an unpublished version.
    """

    @staticmethod
    def _pyproject_version() -> str:
        text = (REPO_ROOT / "pyproject.toml").read_text()
        section = re.search(r"^\[project\]\s*\n(.*?)(?=^\[)", text, re.MULTILINE | re.DOTALL)
        body = section.group(1) if section else text
        m = re.search(r'^version\s*=\s*"([^"]+)"', body, re.MULTILINE)
        assert m, "no [project].version in pyproject.toml"
        return m.group(1)

    def test_pyproject_plugin_and_manifest_versions_match(self) -> None:
        pyproject_v = self._pyproject_version()
        plugin_v = json.loads((REPO_ROOT / ".claude-plugin" / "plugin.json").read_text())["version"]
        manifest_v = json.loads((REPO_ROOT / ".release-please-manifest.json").read_text())["."]
        assert pyproject_v == plugin_v == manifest_v, (
            "version lockstep broken — release will pin an unpublished version: "
            f"pyproject={pyproject_v} plugin.json={plugin_v} manifest={manifest_v}"
        )


class TestMarketplaceManifest:
    PATH = REPO_ROOT / ".claude-plugin" / "marketplace.json"

    def test_exists(self) -> None:
        assert self.PATH.is_file()

    def test_parses(self) -> None:
        data = json.loads(self.PATH.read_text())
        assert isinstance(data, dict)

    def test_required_fields(self) -> None:
        data = json.loads(self.PATH.read_text())
        for key in ("name", "owner", "plugins"):
            assert key in data, f"missing top-level field: {key}"
        assert isinstance(data["plugins"], list) and data["plugins"], "plugins must be a non-empty list"

    def test_sindri_plugin_entry(self) -> None:
        data = json.loads(self.PATH.read_text())
        sindri = next((p for p in data["plugins"] if p.get("name") == "sindri"), None)
        assert sindri is not None, "marketplace.json must list a plugin named 'sindri'"
        assert sindri.get("source"), "sindri entry must have a source"
        # source may be a relative string ('./') or an object; tolerate both.
        src = sindri["source"]
        assert isinstance(src, (str, dict))


class TestSlashCommands:
    """The eight things a user types: `/sindri:<name>`. Each is a skill folder
    (`skills/<name>/SKILL.md`); the older `commands/` format is gone."""

    COMMAND_NAMES = ("forge", "status", "stop", "clear", "setup", "loop", "finalize", "help")
    SKILL_NAMES = ("sindri-start", "sindri-loop", "sindri-finalize", "sindri-scaffold-benchmark")
    # skill-dispatching commands -> the skill each must name in its body
    DISPATCH = {
        "forge": "sindri-start",
        "setup": "sindri-scaffold-benchmark",
        "loop": "sindri-loop",
        "finalize": "sindri-finalize",
    }
    # inline commands carry their own logic and must not name any skill
    INLINE = ("status", "stop", "clear", "help")
    # Only a person may stop or abandon a run, force a push, or step the loop by
    # hand. Stopping throws away the experiment in flight and what it cost.
    PERSON_ONLY = ("stop", "clear", "loop", "finalize", "help")

    def _path(self, name: str) -> Path:
        return _skill_path(name)

    def test_commands_directory_is_gone(self) -> None:
        assert not (REPO_ROOT / "commands").exists(), (
            "commands/ is the older format; a user command is skills/<name>/SKILL.md"
        )

    def test_each_command_exists_with_description(self) -> None:
        for name in self.COMMAND_NAMES:
            p = self._path(name)
            assert p.is_file(), f"missing command: skills/{name}/SKILL.md"
            fm = _parse_frontmatter(p)
            assert fm.get("description", "").strip(), f"skills/{name} needs a description"

    def test_each_command_keeps_its_typed_name(self) -> None:
        """`/sindri:<name>` comes from the skill's name; a rename breaks what users type."""
        for name in self.COMMAND_NAMES:
            fm = _parse_frontmatter(self._path(name))
            assert fm.get("name") == name, f"skills/{name} must be named {name!r}"
            assert fm.get("user-invocable") is not False, f"skills/{name} must stay in the slash menu"

    def test_the_skills_folder_holds_nothing_else(self) -> None:
        found = {p.parent.name for p in (REPO_ROOT / "skills").glob("*/SKILL.md")}
        assert found == set(self.COMMAND_NAMES) | set(self.SKILL_NAMES)

    def test_only_a_person_can_run_the_destructive_and_debug_commands(self) -> None:
        for name in self.COMMAND_NAMES:
            fm = _parse_frontmatter(self._path(name))
            expected = name in self.PERSON_ONLY
            assert bool(fm.get("disable-model-invocation")) is expected, (
                f"skills/{name}: disable-model-invocation should be {expected}"
            )

    def test_only_read_only_calls_skip_the_permission_prompt(self) -> None:
        """A skill's `allowed-tools` removes a permission prompt. Only the status
        read and the stop file get that; starting a run, pushing a branch and
        deleting one still ask."""
        allowed = {
            name: _parse_frontmatter(self._path(name)).get("allowed-tools")
            for name in self.COMMAND_NAMES + self.SKILL_NAMES
        }
        assert {k: v for k, v in allowed.items() if v} == {
            "status": 'Bash("${CLAUDE_PLUGIN_ROOT}/scripts/forge.sh" status)',
            "stop": "Bash(touch .sindri/current/HALT)",
        }

    def test_wrappers_dispatch_to_their_skill(self) -> None:
        for cmd, skill in self.DISPATCH.items():
            body = self._path(cmd).read_text()
            assert skill in body, f"skills/{cmd} should name skill: {skill}"

    def test_status_calls_backend(self) -> None:
        body = self._path("status").read_text()
        assert '"${CLAUDE_PLUGIN_ROOT}/scripts/forge.sh" status' in body

    def test_inline_commands_name_no_skills(self) -> None:
        for name in self.INLINE:
            body = self._path(name).read_text()
            for skill in self.SKILL_NAMES:
                assert skill not in body, f"skills/{name} should not name skill: {skill}"

    def test_stop_and_the_pane_say_the_same_thing(self) -> None:
        said = "halt signal sent. The run stops before its next experiment"
        assert said in self._path("stop").read_text()
        assert said in (REPO_ROOT / "hooks" / "register.tsx").read_text(encoding="utf-8")


class TestSkillSindriStart:
    PATH = _skill_path("sindri-start")

    def test_exists(self) -> None:
        assert self.PATH.is_file()

    def test_frontmatter_has_name_and_description(self) -> None:
        fm = _parse_frontmatter(self.PATH)
        assert fm.get("name") == "sindri-start"
        assert fm.get("description", "").strip()

    def test_cli_calls_are_known_subcommands(self) -> None:
        for cmd in _cli_calls(self.PATH.read_text()):
            assert cmd in VALID_CLI_SUBCOMMANDS, f"unknown subcommand: {cmd}"

    def test_references_scaffold_benchmark_subflow(self) -> None:
        body = self.PATH.read_text()
        assert "sindri-scaffold-benchmark" in body


class TestSkillSindriScaffoldBenchmark:
    PATH = _skill_path("sindri-scaffold-benchmark")

    def test_exists(self) -> None:
        assert self.PATH.is_file()

    def test_frontmatter(self) -> None:
        fm = _parse_frontmatter(self.PATH)
        assert fm.get("name") == "sindri-scaffold-benchmark"
        assert fm.get("description", "").strip()

    def test_cli_calls_are_known(self) -> None:
        for cmd in _cli_calls(self.PATH.read_text()):
            assert cmd in VALID_CLI_SUBCOMMANDS

    def test_mentions_metric_output_contract(self) -> None:
        body = self.PATH.read_text()
        assert "METRIC" in body


class TestSkillSindriLoop:
    """The loop skill only starts the backend driver and acts on its exit —
    the loop itself is `sindri run` (ADR-002)."""

    PATH = _skill_path("sindri-loop")

    def test_exists(self) -> None:
        assert self.PATH.is_file()

    def test_frontmatter(self) -> None:
        fm = _parse_frontmatter(self.PATH)
        assert fm.get("name") == "sindri-loop"
        assert fm.get("description", "").strip()

    def test_starts_the_driver_in_the_background(self) -> None:
        body = self.PATH.read_text()
        assert '"$FORGE" run' in body
        assert "run_in_background" in body
        assert "--max-ticks 1" in body, "the single-experiment form must be documented"

    def test_handles_every_driver_exit(self) -> None:
        body = self.PATH.read_text()
        for key in ("auto_finalize", "backoff", "error", "interrupted"):
            assert f'"{key}"' in body, f"driver summary key not handled: {key}"

    def test_references_finalize_skill(self) -> None:
        assert "sindri-finalize" in self.PATH.read_text()

    def test_does_not_orchestrate(self) -> None:
        """No tick logic may creep back into prose: the skill must not call the
        per-tick backend verbs the driver owns."""
        body = self.PATH.read_text()
        for verb in ("pick-next", "commit-kept", "reset-tree", "verify-candidate",
                     "acquire-lock", "record-terminated", "check-termination"):
            assert verb not in body, f"sindri-loop must not sequence `{verb}` — the driver does"


class TestSkillSindriFinalize:
    PATH = _skill_path("sindri-finalize")

    def test_exists(self) -> None:
        assert self.PATH.is_file()

    def test_frontmatter(self) -> None:
        fm = _parse_frontmatter(self.PATH)
        assert fm.get("name") == "sindri-finalize"
        assert fm.get("description", "").strip()

    def test_cli_calls_are_known(self) -> None:
        for cmd in _cli_calls(self.PATH.read_text()):
            assert cmd in VALID_CLI_SUBCOMMANDS

    def test_mentions_gh_pr_create(self) -> None:
        body = self.PATH.read_text()
        assert "gh pr create" in body

    def test_mentions_git_push(self) -> None:
        body = self.PATH.read_text()
        assert "git push" in body

    def test_mentions_archive(self) -> None:
        body = self.PATH.read_text()
        assert "archive" in body.lower()


class TestExperimentPrompt:
    """The experiment prompt ships inside the Python package, because the backend
    renders it (rendering itself is covered in test_agent.py)."""

    PATH = REPO_ROOT / "src" / "sindri" / "prompts" / "experiment.md"

    def test_exists_in_the_package_not_the_plugin(self) -> None:
        assert self.PATH.is_file()
        assert not (REPO_ROOT / "prompts").exists(), "the plugin no longer carries the prompt"

    def test_declares_output_contract(self) -> None:
        body = self.PATH.read_text()
        for field in ("metric_value", "reps_used", "confidence_ratio", "status", "files_modified"):
            assert field in body, f"output contract missing field: {field}"
        for status in ("improved", "regressed", "inconclusive", "check_failed", "errored", "timeout"):
            assert status in body, f"status value missing: {status}"

    def test_has_exactly_one_context_placeholder(self) -> None:
        assert self.PATH.read_text().count("{{CONTEXT_JSON}}") == 1

    def test_prohibits_commit_push_and_sindri_writes(self) -> None:
        body = self.PATH.read_text().lower()
        assert re.search(r"(do|must) not\W+(`?git )?commit", body), "must prohibit git commit"
        assert re.search(r"(do|must) not\W+(`?git )?push", body), "must prohibit git push"
        assert ".sindri/" in body


class TestPlatformConformance:
    """Guards that the prompt artifacts use the plugin platform's real contract.

    Each of these was a live defect: skills told the model to *deduce* the plugin
    root (several wasted turns per backend call), carried a `tools:` key that
    skills do not support, named a tool signature that does not exist, and the
    contributor installer relied on a discovery path Claude Code does not scan.
    """

    SKILLS = ("sindri-start", "sindri-loop", "sindri-finalize", "sindri-scaffold-benchmark")
    LAUNCHER = "${CLAUDE_PLUGIN_ROOT}/scripts/forge.sh"

    def _backend_callers(self) -> list[Path]:
        return [_skill_path(s) for s in (*self.SKILLS, "status")]

    def test_backend_launcher_resolved_via_plugin_root(self) -> None:
        for path in self._backend_callers():
            text = path.read_text()
            assert self.LAUNCHER in text, f"{path} must name the launcher as {self.LAUNCHER}"
            assert "<plugin-root>" not in text, f"{path} still asks the model to deduce the plugin root"

    def test_skills_carry_no_unsupported_tools_key(self) -> None:
        for name in self.SKILLS:
            fm = _parse_frontmatter(_skill_path(name))
            assert "tools" not in fm, f"{name}: `tools` is not a skill frontmatter field (it is ignored)"

    def test_internal_skills_hidden_from_slash_menu(self) -> None:
        for name in self.SKILLS:
            fm = _parse_frontmatter(_skill_path(name))
            assert fm.get("user-invocable") is False, (
                f"{name}: internal skills must set `user-invocable: false` so the "
                "/sindri: menu lists only the eight commands"
            )

    def test_nothing_schedules_wakeups_or_dispatches_subagents(self) -> None:
        """The backend drives the loop. A skill or command that reschedules itself
        or dispatches an experiment subagent has reintroduced the old design."""
        files = sorted((REPO_ROOT / "skills").glob("*/SKILL.md"))
        for path in files:
            text = path.read_text()
            assert "ScheduleWakeup(" not in text, f"{path.parent.name} schedules a wakeup"
            assert "Agent(" not in text and "Task(" not in text, f"{path.parent.name} dispatches a subagent"

    def test_no_symlink_installer(self) -> None:
        assert not (REPO_ROOT / "scripts" / "install-plugin.sh").exists(), (
            "Claude Code does not discover plugins symlinked into ~/.claude/plugins; "
            "contributors load a checkout with `claude --plugin-dir`"
        )
        for doc in ("README.md", "docs/DOGFOOD.md"):
            text = (REPO_ROOT / doc).read_text()
            assert "install-plugin.sh" not in text, f"{doc} still points at the removed installer"
            assert "--plugin-dir" in text, f"{doc} must document `claude --plugin-dir`"


class TestRunPane:
    """The live run pane (hooks/register.tsx). Its behaviour is tested by
    `claude plugin test .` (hooks/*.test.ts*, run in CI); these guard what the
    plugin promises about it from the outside."""

    MODULE = REPO_ROOT / "hooks" / "register.tsx"
    VIEW = REPO_ROOT / "hooks" / "view.ts"

    def _manifest(self) -> dict:
        return json.loads((REPO_ROOT / ".claude-plugin" / "plugin.json").read_text())

    def test_hooks_json_names_a_module_that_exists(self) -> None:
        hooks = json.loads((REPO_ROOT / "hooks" / "hooks.json").read_text())
        assert hooks == {"modules": ["./register.tsx"]}
        assert self.MODULE.is_file()

    def test_manifest_names_the_state_contract(self) -> None:
        types = self._manifest()["types"]
        assert (REPO_ROOT / types).is_file()

    def test_manifest_states_the_oldest_claude_code_it_runs_on(self) -> None:
        # The pane needs mods (2.1.287). Without this, an older Claude Code
        # installs a plugin whose pane silently never appears.
        assert self._manifest()["engines"] == {"claude-code": ">=2.1.287"}

    def test_every_option_has_a_title_and_a_description(self) -> None:
        options = self._manifest()["userConfig"]
        assert "auto_open_pane" in options
        for name, spec in options.items():
            assert spec.get("title") and spec.get("description"), name
            assert spec.get("type") in {"string", "number", "boolean", "directory", "file"}, name

    def test_the_pane_reads_the_same_files_the_backend_writes(self) -> None:
        from sindri.core.lock import LOCK_FILENAME

        view = self.VIEW.read_text(encoding="utf-8")
        assert "export const CURRENT = '.sindri/current'" in view
        for name in ("sindri.md", "sindri.jsonl", LOCK_FILENAME, "HALT"):
            assert f"`${{CURRENT}}/{name}`" in view, name

    def test_the_only_thing_the_pane_writes_is_the_stop_file(self) -> None:
        """`.sindri/current/` is the driver's protected state: any other write
        there during an experiment aborts the run as tampering."""
        source = self.MODULE.read_text(encoding="utf-8") + self.VIEW.read_text(encoding="utf-8")
        assert re.findall(r"\$\.fs\.write\(([^,)]*)", source) == ["HALT_PATH"]
        for call in ("$.fs.remove", "$.fs.rename", "$.fs.copy", "$.process.", "$.http."):
            assert call not in source, f"the pane must not call {call}"

    def test_the_pane_sends_no_names_to_telemetry(self) -> None:
        """Run events go to the user's own collector. They carry numbers and
        status words; candidate names, goals and branches stay on the machine."""
        source = self.MODULE.read_text(encoding="utf-8")
        blocks = re.findall(r"attributes: \{(.*?)\n\s*\},\n\s*\}\)", source, flags=re.DOTALL)
        assert len(blocks) == 2
        for block in blocks:
            for leaked in ("name", "goal", "branch", "metric:", "files"):
                assert leaked not in block, f"telemetry attributes mention {leaked!r}"


class TestSkillChecks:
    """The cases under evals/ run the skills against a real model
    (`./scripts/run-plugin-evals.sh`). That costs money, so pytest only checks
    the suite is well-formed; a malformed case fails the whole paid run."""

    EVALS = REPO_ROOT / "evals"
    RUNNER = REPO_ROOT / "scripts" / "run-plugin-evals.sh"
    PROMPT_KEYS = frozenset({
        "name", "description", "tags", "plugins", "runs", "expected_outcome", "model",
        "max_turns", "timeout_seconds", "allowed_tools", "disallowed_tools",
        "append_system_prompt", "env",
    })
    GRADER_TYPES = frozenset({"regex", "tool_used", "tool_order", "file_exists", "llm", "baseline"})
    # The only tools a case may pre-approve; anything else needs an operator grant.
    READ_ONLY = frozenset({"Read", "Glob", "Grep", "Skill"})

    def _cases(self) -> list[Path]:
        return sorted(p for p in self.EVALS.iterdir() if p.is_dir() and p.name != "results")

    def test_there_are_cases(self) -> None:
        assert len(self._cases()) >= 4

    def test_each_case_has_a_prompt_with_known_fields(self) -> None:
        for case in self._cases():
            prompt = case / "prompt.md"
            assert prompt.is_file(), f"{case.name}: missing prompt.md"
            fm = _parse_frontmatter(prompt)
            assert set(fm) <= self.PROMPT_KEYS, f"{case.name}: unknown prompt fields"
            assert fm.get("description"), f"{case.name}: say what the case checks"
            assert set(fm.get("allowed_tools", [])) <= self.READ_ONLY, case.name
            assert prompt.read_text().split("---\n", 2)[2].strip(), f"{case.name}: empty prompt"

    def test_each_case_is_graded(self) -> None:
        for case in self._cases():
            graders = sorted((case / "graders").glob("*.md"))
            assert graders, f"{case.name}: a case with no grader cannot fail"
            for grader in graders:
                fm = _parse_frontmatter(grader)
                assert fm.get("type") in self.GRADER_TYPES, f"{case.name}/{grader.name}"

    def test_the_runner_keeps_reports_local_and_caps_the_spend(self) -> None:
        text = self.RUNNER.read_text()
        assert self.RUNNER.stat().st_mode & 0o111, "the runner must be executable"
        assert "--no-publish" in text, "without it the report is published to claude.ai"
        assert "--max-cost-usd" in text

    def test_results_are_not_committed(self) -> None:
        assert "evals/results/" in (REPO_ROOT / ".gitignore").read_text()
