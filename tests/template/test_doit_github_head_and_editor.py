"""`doit pr_merge --match-head-commit` and the editor's fence handling (#1458)."""

import io
import json
import subprocess
from collections.abc import Callable
from unittest.mock import MagicMock, patch

import pytest
from rich.console import Console

from tools.doit.github import _get_pr_info, _strip_editor_comments, task_pr_merge

OID = "0123456789abcdef0123456789abcdef01234567"


@pytest.fixture(autouse=True)
def _no_real_branch_lookup(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep every test away from a real `git pull` (#891)."""
    monkeypatch.setattr("tools.doit.github._current_branch", lambda: None)


def _merge_action() -> Callable[..., None]:
    action: Callable[..., None] = task_pr_merge()["actions"][0]
    return action


def _pr(**overrides: object) -> dict[str, object]:
    info: dict[str, object] = {
        "number": 42,
        "title": "feat: add a thing",
        "body": "## Description\nx\n\nAddresses #7",
        "state": "OPEN",
    }
    info.update(overrides)
    return info


class TestMatchHeadCommit:
    def test_get_pr_info_requests_the_head_oid(self) -> None:
        with patch("tools.doit.github._run_gh_with_retry") as mock_gh:
            mock_gh.return_value = MagicMock(stdout=json.dumps({}))
            _get_pr_info("42", Console(file=io.StringIO()))

        cmd = mock_gh.call_args.args[0]
        assert "headRefOid" in cmd[cmd.index("--json") + 1].split(",")

    def test_merge_passes_the_oid_that_was_read(self) -> None:
        with (
            patch("tools.doit.github._get_pr_info", return_value=_pr(headRefOid=OID)),
            patch("tools.doit.github._run_gh_with_retry") as mock_gh,
        ):
            _merge_action()(pr="42")

        cmd = mock_gh.call_args.args[0]
        assert cmd[:5] == ["gh", "pr", "merge", "42", "--squash"]
        assert cmd[cmd.index("--match-head-commit") + 1] == OID

    @pytest.mark.parametrize("overrides", [{}, {"headRefOid": ""}, {"headRefOid": None}])
    def test_merge_leaves_the_option_out_without_an_oid(self, overrides: dict[str, object]) -> None:
        with (
            patch("tools.doit.github._get_pr_info", return_value=_pr(**overrides)),
            patch("tools.doit.github._run_gh_with_retry") as mock_gh,
        ):
            _merge_action()(pr="42")

        assert "--match-head-commit" not in mock_gh.call_args.args[0]

    @pytest.mark.parametrize(
        "stderr",
        [
            "X Pull request is not mergeable: the head branch was modified. Review the changes",
            "GraphQL: Head branch was modified. Review and try the merge again.",
            "expected head sha didn't match current head ref",
        ],
    )
    def test_a_moved_head_asks_for_a_review_and_changes_nothing(
        self, stderr: str, capsys: pytest.CaptureFixture[str]
    ) -> None:
        with (
            patch("tools.doit.github._get_pr_info", return_value=_pr(headRefOid=OID)),
            patch(
                "tools.doit.github._run_gh_with_retry",
                side_effect=subprocess.CalledProcessError(1, ["gh"], stderr=stderr),
            ),
            patch("tools.doit.github._close_linked_issues") as mock_close,
            patch("tools.doit.github._finish_branch_in_worktree") as mock_finish,
            patch("tools.doit.github._fast_forward_base") as mock_ff,
            patch("tools.doit.github._delete_remote_branch") as mock_delete,
            pytest.raises(SystemExit) as exc,
        ):
            _merge_action()(pr="42", auto_close=True)

        assert exc.value.code == 1
        out = " ".join(capsys.readouterr().out.split())
        assert "new commits on the PR" in out and "doit pr_merge" in out
        mock_close.assert_not_called()
        mock_finish.assert_not_called()
        mock_ff.assert_not_called()
        mock_delete.assert_not_called()

    def test_another_failure_does_not_claim_the_head_moved(
        self, capsys: pytest.CaptureFixture[str]
    ) -> None:
        with (
            patch("tools.doit.github._get_pr_info", return_value=_pr(headRefOid=OID)),
            patch(
                "tools.doit.github._run_gh_with_retry",
                side_effect=subprocess.CalledProcessError(1, ["gh"], stderr="not mergeable"),
            ),
            pytest.raises(SystemExit),
        ):
            _merge_action()(pr="42")

        assert "head moved" not in capsys.readouterr().out


class TestStripEditorComments:
    def test_drops_hash_lines_and_keeps_headers(self) -> None:
        assert _strip_editor_comments("# note\n## Header\ntext\n") == "## Header\ntext"

    def test_collapses_blank_runs_and_strips(self) -> None:
        assert _strip_editor_comments("\na\n\n\n\n# x\n\nb\n\n") == "a\n\nb"

    def test_html_comment_outside_a_fence_is_removed(self) -> None:
        assert _strip_editor_comments("a <!-- c --> b\n<!-- multi\nline -->\nc") == "a  b\n\nc"

    def test_a_hash_line_inside_a_comment_is_gone(self) -> None:
        assert _strip_editor_comments("a\n<!-- x\n## h\n-->\nb") == "a\n\nb"

    def test_fenced_shell_comment_is_kept(self) -> None:
        text = "intro\n```bash\n# install it\nmake\n```\n# dropped\nend"
        assert _strip_editor_comments(text) == "intro\n```bash\n# install it\nmake\n```\nend"

    def test_tilde_fence(self) -> None:
        assert _strip_editor_comments("~~~\n# kept\n~~~\n# gone") == "~~~\n# kept\n~~~"

    def test_indented_fence(self) -> None:
        text = "- item\n    ```\n    # kept\n    ```\n# gone"
        assert _strip_editor_comments(text) == "- item\n    ```\n    # kept\n    ```"

    def test_unclosed_fence_runs_to_the_end(self) -> None:
        assert _strip_editor_comments("```\n# a\n# b") == "```\n# a\n# b"

    def test_a_longer_fence_is_not_closed_by_a_shorter_one(self) -> None:
        text = "````\n```\n# kept\n```\n````\n# gone"
        assert _strip_editor_comments(text) == "````\n```\n# kept\n```\n````"

    def test_the_other_character_does_not_close_a_fence(self) -> None:
        assert _strip_editor_comments("```\n~~~\n# kept\n```\n# gone") == "```\n~~~\n# kept\n```"

    def test_a_closing_fence_carries_nothing_else(self) -> None:
        assert _strip_editor_comments("```\n``` x\n# kept\n```") == "```\n``` x\n# kept\n```"

    def test_html_comment_inside_a_fence_is_kept(self) -> None:
        text = "```html\n<!-- keep -->\n```"
        assert _strip_editor_comments(text) == text

    def test_inline_triple_backticks_do_not_open_a_fence(self) -> None:
        assert _strip_editor_comments("use ```x``` here\n# gone") == "use ```x``` here"

    def test_a_comment_spanning_a_fence_line_hides_it(self) -> None:
        text = "a\n<!-- start\n```\n# inside\n-->\n# gone\nb"
        assert _strip_editor_comments(text) == "a\n\nb"

    def test_a_fence_after_a_comment_closes_on_the_same_line(self) -> None:
        text = "<!-- c\n--> \n```\n# kept\n```"
        assert _strip_editor_comments(text) == "```\n# kept\n```"

    def test_an_unclosed_comment_hides_the_rest(self) -> None:
        assert _strip_editor_comments("a\n<!-- c\nb\n# d") == "a"
