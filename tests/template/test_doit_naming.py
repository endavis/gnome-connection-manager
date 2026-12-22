"""Tests for the doit task naming rule in tools/doit/naming.py (#1370)."""

from pathlib import Path

import pytest

from tools.doit import discover_tasks
from tools.doit.naming import (
    NAMING_EXCEPTIONS,
    NAMING_TARGETS,
    TARGET_SHAPE,
    name_follows_rule,
    project_extra_targets,
)

REPO_ROOT = Path(__file__).resolve().parents[2]

# The names the tasks had before they were renamed to ``<target>_<action>``.
OLD_TASK_NAMES = (
    "issue",
    "pr",
    "adr",
    "labels_sync",
    "env_create",
    "env_list",
    "publish_setup",
    "update_deps",
    "audit",
    "licenses",
    "sbom",
    "env_check",
    "release",
    "bump",
    "changelog",
    "build",
    "publish",
    "wheel_check",
    "completions",
    "completions_install",
    "check",
    "test",
    "coverage",
    "mutate",
    "lint",
    "format",
    "format_check",
    "type_check",
    "spell_check",
    "deadcode",
    "complexity",
    "maintainability",
    "security",
    "commit",
    "cleanup",
    "delegation_context",
    "skills_sync",
    "worktree",
    "fmt_pyproject",
    "install",
    "benchmark",
)


def _task_names() -> list[str]:
    return sorted(key.removeprefix("task_") for key in discover_tasks() if key.startswith("task_"))


class TestDiscoveredTasks:
    """Every task doit loads follows the rule."""

    def test_every_discovered_task_follows_rule(self) -> None:
        """Each ``task_*`` function is named ``<target>_<action>`` or is ``default``."""
        extra = project_extra_targets(REPO_ROOT / "pyproject.toml")
        offenders = [name for name in _task_names() if not name_follows_rule(name, extra)]
        assert not offenders, f"tasks that break the naming rule: {offenders}"

    def test_no_old_task_name_survives(self) -> None:
        """The old names are gone, with no alias left behind."""
        survivors = sorted(set(OLD_TASK_NAMES) & set(_task_names()))
        assert not survivors, f"old task names still defined: {survivors}"

    def test_default_is_the_only_exception(self) -> None:
        """``default`` is the one exception, and it is the task doit runs by default."""
        assert frozenset({"default"}) == NAMING_EXCEPTIONS
        assert discover_tasks()["DOIT_CONFIG"]["default_tasks"] == ["default"]


class TestNameFollowsRule:
    """``name_follows_rule`` accepts and rejects the right names."""

    @pytest.mark.parametrize(
        "name",
        [
            "default",
            "install_project",
            "benchmark_run",
            "code_check",
            "code_format_check",
            "pre_commit_run",
            "repo_actions_policy",
            "deps_sbom",
        ],
    )
    def test_accepts(self, name: str) -> None:
        """Names that lead with a target and carry an action pass."""
        assert name_follows_rule(name)

    @pytest.mark.parametrize(
        "name",
        [
            "check",
            "pr",
            "issue",
            "install",
            "benchmark",
            "update_deps",
            "labels_sync",
            "fmt_pyproject",
            "code",
            "code_",
            "foo_bar",
            "Code_Check",
        ],
    )
    def test_rejects(self, name: str) -> None:
        """Bare names, verb-first names, a lone target and unknown targets fail."""
        assert not name_follows_rule(name)

    def test_extra_target_is_accepted_only_when_given(self) -> None:
        """A project target makes ``web_build`` pass; without it the name fails."""
        assert not name_follows_rule("web_build")
        assert name_follows_rule("web_build", ("web",))

    def test_lone_extra_target_has_no_action(self) -> None:
        """A bare extra target is rejected, like a bare template target."""
        assert not name_follows_rule("web", ("web",))

    def test_multi_word_extra_target(self) -> None:
        """An extra target may hold underscores."""
        assert name_follows_rule("web_app_build", ("web_app",))

    def test_duplicate_extra_target_changes_nothing(self) -> None:
        """An extra target the template already has is harmless."""
        assert name_follows_rule("code_check", ("code",))


class TestProjectExtraTargets:
    """``project_extra_targets`` reads the project's own setting."""

    @staticmethod
    def _read(tmp_path: Path, text: str | None) -> tuple[str, ...]:
        pyproject = tmp_path / "pyproject.toml"
        if text is not None:
            pyproject.write_text(text, encoding="utf-8")
        return project_extra_targets(pyproject)

    @pytest.mark.parametrize(
        "text",
        [
            None,
            "",
            "[tool.other]\nx = 1\n",
            "[tool.pyproject-template.doit-naming]\n",
        ],
    )
    def test_nothing_set_means_no_targets(self, tmp_path: Path, text: str | None) -> None:
        """A missing file, table or key changes nothing."""
        assert self._read(tmp_path, text) == ()

    def test_valid_list_is_returned_in_order(self, tmp_path: Path) -> None:
        """The listed targets come back in file order."""
        text = '[tool.pyproject-template.doit-naming]\nextra-targets = ["web", "web_app"]\n'
        assert self._read(tmp_path, text) == ("web", "web_app")

    def test_template_target_is_accepted(self, tmp_path: Path) -> None:
        """A target already in NAMING_TARGETS raises nothing."""
        text = '[tool.pyproject-template.doit-naming]\nextra-targets = ["code", "web"]\n'
        assert self._read(tmp_path, text) == ("code", "web")

    @pytest.mark.parametrize(
        "text",
        [
            "not = [toml",
            "[tool]\npyproject-template = 1\n",
            "[tool.pyproject-template]\ndoit-naming = 1\n",
            '[tool.pyproject-template.doit-naming]\nextra-targets = "web"\n',
            "[tool.pyproject-template.doit-naming]\nextra-targets = [1]\n",
            '[tool.pyproject-template.doit-naming]\nextra-targets = [""]\n',
            '[tool.pyproject-template.doit-naming]\nextra-targets = ["Web"]\n',
            '[tool.pyproject-template.doit-naming]\nextra-targets = ["web-app"]\n',
            '[tool.pyproject-template.doit-naming]\nextra-targets = ["_web"]\n',
            '[tool.pyproject-template.doit-naming]\nextra-targets = ["web_"]\n',
            '[tool.pyproject-template.doit-naming]\nextra-targets = ["web__app"]\n',
            '[tool.pyproject-template.doit-naming]\nextra-targets = ["web app"]\n',
        ],
    )
    def test_malformed_setting_raises(self, tmp_path: Path, text: str) -> None:
        """Bad TOML, a wrong type or a wrong-shaped target raises, naming the file."""
        with pytest.raises(ValueError, match=r"pyproject\.toml"):
            self._read(tmp_path, text)

    def test_error_names_the_key(self, tmp_path: Path) -> None:
        """A malformed value names the key."""
        text = '[tool.pyproject-template.doit-naming]\nextra-targets = "web"\n'
        with pytest.raises(ValueError, match="extra-targets"):
            self._read(tmp_path, text)


def test_template_targets_match_target_shape() -> None:
    """Every template target fits the shape a project target must have."""
    assert all(TARGET_SHAPE.fullmatch(target) for target in NAMING_TARGETS)


def test_targets_are_unique_and_lowercase() -> None:
    """The target list has no duplicates and no uppercase letters."""
    assert len(set(NAMING_TARGETS)) == len(NAMING_TARGETS)
    assert all(target == target.lower() for target in NAMING_TARGETS)
