"""Tests for install.py doit tasks."""

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from tools.doit.install import (
    task_deps_check,
    task_install_dev,
    task_install_direnv,
    task_install_gh,
    task_install_jq,
    task_install_project,
)


class TestTaskEnvCheck:
    """``task_deps_check`` wires the drift-warning helper as a doit task (#1033)."""

    def test_returns_valid_doit_task(self) -> None:
        result = task_deps_check()
        assert isinstance(result, dict)
        assert "actions" in result
        assert "title" in result

    def test_action_is_warn_if_env_drifted(self) -> None:
        from tools.doit.base import warn_if_env_drifted

        result = task_deps_check()
        assert result["actions"] == [warn_if_env_drifted]


class TestTaskInstall:
    """Tests for task_install_project function."""

    def test_returns_valid_doit_task(self) -> None:
        """Test that task_install_project returns a valid doit task dict."""
        result = task_install_project()
        assert isinstance(result, dict)
        assert "actions" in result
        assert "title" in result

    def test_actions_contain_uv_sync(self) -> None:
        """Test that actions include uv sync."""
        result = task_install_project()
        assert "uv sync" in result["actions"]


class TestTaskInstallDev:
    """Tests for task_install_dev function."""

    def test_returns_valid_doit_task(self) -> None:
        """Test that task_install_dev returns a valid doit task dict."""
        result = task_install_dev()
        assert isinstance(result, dict)
        assert "actions" in result
        assert "title" in result

    def test_actions_contain_uv_sync_all_extras(self) -> None:
        """Test that actions include uv sync with all extras and dev."""
        result = task_install_dev()
        assert "uv sync --all-extras --dev" in result["actions"]

    def test_no_assume_unchanged_action(self) -> None:
        """Test that the assume-unchanged workaround for _version.py is not present.

        Regression for the bug fixed in this PR: ``_version.py`` is gitignored
        and untracked upstream, so ``git update-index --assume-unchanged`` would
        fail (cannot mark an untracked file). The previous workaround dated to
        when the file was incorrectly tracked.
        """
        result = task_install_dev()
        for action in result["actions"]:
            assert "assume-unchanged" not in str(action), (
                f"obsolete assume-unchanged action present: {action!r}"
            )


class TestTaskInstallGh:
    """Tests for task_install_gh function."""

    def test_returns_valid_doit_task(self) -> None:
        """Test that task_install_gh returns a valid doit task dict."""
        result = task_install_gh()
        assert isinstance(result, dict)
        assert "actions" in result
        assert "title" in result
        assert len(result["actions"]) == 1
        assert callable(result["actions"][0])

    @patch("tools.doit.install_tools.install_tool")
    def test_action_calls_install_tool_with_correct_args(self, mock_install: MagicMock) -> None:
        """Test that the task action calls install_tool with gh-specific args."""
        result = task_install_gh()
        result["actions"][0]()

        mock_install.assert_called_once_with(
            name="gh",
            repo="cli/cli",
            asset_patterns={},
            version_cmd=["gh", "--version"],
            post_install_message=None,
            extract_binaries=["gh"],
            url_template={
                "linux": "https://github.com/cli/cli/releases/download/v{version}/gh_{version}_linux_{arch}.tar.gz",
                "darwin": "https://github.com/cli/cli/releases/download/v{version}/gh_{version}_macOS_{arch}.zip",
            },
            prefer_brew=False,
            sha256=None,
        )

    @patch("tools.doit.install_tools.install_tool")
    def test_uses_url_template_not_asset_patterns(self, mock_install: MagicMock) -> None:
        """Test that gh uses url_template with empty asset_patterns."""
        result = task_install_gh()
        result["actions"][0]()

        kwargs = mock_install.call_args.kwargs
        assert kwargs["asset_patterns"] == {}
        assert set(kwargs["url_template"]) == {"linux", "darwin"}
        for template in kwargs["url_template"].values():
            assert "{version}" in template
            assert "{arch}" in template

    @patch("tools.doit.install_tools.install_tool")
    def test_prefer_brew_is_false(self, mock_install: MagicMock) -> None:
        """Test that prefer_brew is False for consistent cross-platform behavior."""
        result = task_install_gh()
        result["actions"][0]()

        assert mock_install.call_args.kwargs["prefer_brew"] is False

    @patch("tools.doit.install_tools.install_tool")
    def test_extract_binaries_contains_gh(self, mock_install: MagicMock) -> None:
        """Test that extract_binaries is set to extract the gh binary."""
        result = task_install_gh()
        result["actions"][0]()

        assert mock_install.call_args.kwargs["extract_binaries"] == ["gh"]


class TestTaskInstallJq:
    """Tests for task_install_jq function."""

    def test_returns_valid_doit_task(self) -> None:
        """Test that task_install_jq returns a valid doit task dict."""
        result = task_install_jq()
        assert isinstance(result, dict)
        assert "actions" in result
        assert "title" in result
        assert len(result["actions"]) == 1
        assert callable(result["actions"][0])

    @patch("tools.doit.install_tools.install_tool")
    def test_action_calls_install_tool_with_correct_args(self, mock_install: MagicMock) -> None:
        """Test that the task action calls install_tool with jq-specific args."""
        result = task_install_jq()
        result["actions"][0]()

        mock_install.assert_called_once_with(
            name="jq",
            repo="jqlang/jq",
            asset_patterns={},
            version_cmd=["jq", "--version"],
            post_install_message=None,
            extract_binaries=None,
            url_template={
                "linux": "https://github.com/jqlang/jq/releases/download/{version}/jq-linux-{arch}",
                "darwin": "https://github.com/jqlang/jq/releases/download/{version}/jq-macos-{arch}",
            },
            prefer_brew=False,
            sha256=None,
        )

    @patch("tools.doit.install_tools.install_tool")
    def test_url_template_is_dict_with_linux_and_darwin_only(self, mock_install: MagicMock) -> None:
        """Test that url_template has only linux and darwin keys with placeholders."""
        result = task_install_jq()
        result["actions"][0]()

        url_template = mock_install.call_args.kwargs["url_template"]
        assert isinstance(url_template, dict)
        assert set(url_template) == {"linux", "darwin"}
        for url in url_template.values():
            assert "{version}" in url
            assert "{arch}" in url
            assert "/v{version}/" not in url

    @patch("tools.doit.install_tools.install_tool")
    def test_prefer_brew_is_false(self, mock_install: MagicMock) -> None:
        """Test that prefer_brew is False for consistent cross-platform behavior."""
        result = task_install_jq()
        result["actions"][0]()

        assert mock_install.call_args.kwargs["prefer_brew"] is False


# The asset names direnv/direnv v2.38.2 publishes, read with `gh release view` (#1460).
_DIRENV_ASSETS = {
    "direnv.linux-amd64",
    "direnv.linux-arm64",
    "direnv.darwin-amd64",
    "direnv.darwin-arm64",
}


class TestTaskInstallDirenv:
    """``install_direnv`` downloads the real asset for Linux and macOS, amd64 and arm64 (#1460)."""

    @pytest.mark.parametrize(
        ("system", "machine", "asset"),
        [
            ("Linux", "x86_64", "direnv.linux-amd64"),
            ("Linux", "aarch64", "direnv.linux-arm64"),
            ("Darwin", "x86_64", "direnv.darwin-amd64"),
            ("Darwin", "arm64", "direnv.darwin-arm64"),
        ],
    )
    def test_downloads_the_published_asset(
        self, tmp_path: Path, system: str, machine: str, asset: str
    ) -> None:
        assert asset in _DIRENV_ASSETS
        urls: list[str] = []

        def fake_download(url: str, dest: Path) -> None:
            urls.append(url)
            Path(dest).write_bytes(b"fake direnv")

        with (
            patch("tools.doit.install_tools.shutil.which", return_value=None),
            patch("tools.doit.install_tools.get_latest_github_release", return_value="2.38.2"),
            patch("tools.doit.install_tools.get_install_dir", return_value=tmp_path),
            patch("tools.doit.install_tools.platform.system", return_value=system),
            patch("tools.doit.install_tools.platform.machine", return_value=machine),
            patch("tools.doit.install_tools.subprocess.run") as run,
            patch("tools.doit.install_tools.urllib.request.urlretrieve", side_effect=fake_download),
        ):
            task_install_direnv()["actions"][0]()

        assert urls == [f"https://github.com/direnv/direnv/releases/download/v2.38.2/{asset}"]
        assert (tmp_path / "direnv").read_bytes() == b"fake direnv"
        run.assert_not_called()  # no brew: the same download on every system

    def test_unsupported_system_exits(self, tmp_path: Path) -> None:
        with (
            patch("tools.doit.install_tools.shutil.which", return_value=None),
            patch("tools.doit.install_tools.get_latest_github_release", return_value="2.38.2"),
            patch("tools.doit.install_tools.get_install_dir", return_value=tmp_path),
            patch("tools.doit.install_tools.platform.system", return_value="Windows"),
            pytest.raises(SystemExit),
        ):
            task_install_direnv()["actions"][0]()
