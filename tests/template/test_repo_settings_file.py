"""Tests for the settings file reader in tools/doit/repo_settings_file.py (#1487)."""

from pathlib import Path

import pytest

from tools.doit.repo_settings_file import (
    DEFAULT_SETTINGS_FILE,
    FORBIDDEN_KEYS,
    REPOSITORY_KEYS,
    load_repo_settings,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "repo-settings.toml"
    path.write_text(text, encoding="utf-8")
    return path


def _error(tmp_path: Path, text: str) -> str:
    with pytest.raises(ValueError) as info:
        load_repo_settings(_write(tmp_path, text))
    return str(info.value)


def test_committed_file_loads() -> None:
    path = REPO_ROOT / DEFAULT_SETTINGS_FILE
    if not path.is_file():
        pytest.skip("the settings file was removed")
    settings = load_repo_settings(path)
    assert set(settings.repository) <= set(REPOSITORY_KEYS)


def test_empty_file_manages_nothing(tmp_path: Path) -> None:
    settings = load_repo_settings(_write(tmp_path, ""))
    assert settings.repository == {}
    assert settings.actions == {}
    assert settings.rulesets == ()


def test_missing_file_names_it(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="does not exist") as info:
        load_repo_settings(tmp_path / "absent.toml")
    assert "absent.toml" in str(info.value)


def test_invalid_toml_names_the_file(tmp_path: Path) -> None:
    assert "repo-settings.toml" in _error(tmp_path, "[repository\n")


def test_unknown_table_and_key(tmp_path: Path) -> None:
    message = _error(tmp_path, "[nope]\na = 1\n[repository]\nhas_nothing = true\n")
    assert "nope" in message
    assert "[repository].has_nothing" in message


@pytest.mark.parametrize("value", ["1", '"yes"'])
def test_boolean_must_be_a_boolean(tmp_path: Path, value: str) -> None:
    assert "[repository].has_issues" in _error(tmp_path, f"[repository]\nhas_issues = {value}\n")


def test_bad_enum_value(tmp_path: Path) -> None:
    message = _error(tmp_path, '[repository]\nmerge_commit_title = "PR_BODY"\n')
    assert "[repository].merge_commit_title" in message


def test_security_and_code_scanning_and_pages_values(tmp_path: Path) -> None:
    message = _error(
        tmp_path,
        '[security]\nsecret_scanning = "on"\n[code_scanning]\ndefault_setup = "configured"\n'
        '[pages]\npath = "/site"\n',
    )
    for key in ("[security].secret_scanning", "[code_scanning].default_setup", "[pages].path"):
        assert key in message


def test_vulnerability_alerts_is_accepted_and_validated(tmp_path: Path) -> None:
    text = '[security]\nvulnerability_alerts = "enabled"\n'
    settings = load_repo_settings(_write(tmp_path, text))
    assert settings.security == {"vulnerability_alerts": "enabled"}
    assert "[security].vulnerability_alerts" in _error(
        tmp_path, '[security]\nvulnerability_alerts = "on"\n'
    )


@pytest.mark.parametrize("key", sorted(FORBIDDEN_KEYS))
def test_forbidden_keys(tmp_path: Path, key: str) -> None:
    in_table = _error(tmp_path, f'[repository]\n{key} = "x"\n')
    assert f"[repository].{key}" in in_table
    assert "never managed" in in_table
    top = _error(tmp_path, f'{key} = "x"\n')
    assert "never managed" in top


def test_ruleset_problems(tmp_path: Path) -> None:
    message = _error(
        tmp_path,
        '[[rulesets]]\nname = "a"\ntarget = "branch"\nenforcement = "active"\nextra = 1\n'
        "[[rulesets.rules]]\nparameters = {}\n"
        '[[rulesets]]\nname = "a"\ntarget = "branch"\nenforcement = "active"\nrules = []\n',
    )
    assert "rulesets[0].extra" in message
    assert "rulesets[0].rules[0].type" in message
    assert "rulesets[1].name" in message


def test_all_errors_are_reported_together(tmp_path: Path) -> None:
    message = _error(tmp_path, "[repository]\nhas_issues = 1\nhas_wiki = 2\n")
    assert "[repository].has_issues" in message
    assert "[repository].has_wiki" in message


def test_rule_parameters_pass_through(tmp_path: Path) -> None:
    settings = load_repo_settings(
        _write(
            tmp_path,
            '[[rulesets]]\nname = "a"\ntarget = "branch"\nenforcement = "active"\n'
            '[[rulesets.rules]]\ntype = "new_rule"\n[rulesets.rules.parameters]\nanything = [1]\n',
        )
    )
    assert settings.rulesets[0]["rules"][0]["parameters"] == {"anything": [1]}


@pytest.mark.parametrize(
    "value",
    [
        "first_time_contributors_new_to_github",
        "first_time_contributors",
        "all_external_contributors",
    ],
)
def test_fork_pr_approval_values_are_accepted(tmp_path: Path, value: str) -> None:
    settings = load_repo_settings(_write(tmp_path, f'[actions]\nfork_pr_approval = "{value}"\n'))
    assert settings.actions == {"fork_pr_approval": value}


@pytest.mark.parametrize("value", ['"everyone"', "true", '["first_time_contributors"]'])
def test_fork_pr_approval_rejects_other_values(tmp_path: Path, value: str) -> None:
    message = _error(tmp_path, f"[actions]\nfork_pr_approval = {value}\n")
    assert "[actions].fork_pr_approval must be one of" in message


def test_actions_unknown_key_and_non_table(tmp_path: Path) -> None:
    assert "[actions].nope is not a known setting" in _error(tmp_path, "[actions]\nnope = 1\n")
    assert "[actions] must be a table" in _error(tmp_path, "actions = 1\n")
