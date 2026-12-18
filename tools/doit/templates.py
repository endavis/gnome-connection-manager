"""Template parser for GitHub issue and PR templates, and ADR templates.

Reads templates from .github/ directory and docs/decisions/ and converts them
to editor-friendly markdown.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple

import yaml

if TYPE_CHECKING:
    from collections.abc import Iterator


class AdrTemplate(NamedTuple):
    """Parsed ADR template with editor content and metadata."""

    editor_template: str
    required_sections: list[str]
    all_sections: list[str]
    # The template's YAML frontmatter block, delimiters included; empty if it has none.
    frontmatter: str = ""
    # The frontmatter's `description`, which an ADR must replace; empty if it has none.
    placeholder_description: str = ""


# Instructions shown above the ADR template in the editor. `doit adr_create` removes
# these lines from what the editor saves, so they never reach the ADR.
ADR_EDITOR_HEADER = """\
# Lines starting with # are comments and will be ignored.
# Fill in the sections below, save, and exit.
# Sections marked <!-- Required --> must have content.

"""

# A YAML frontmatter block at the very start of a document: an opening and a
# closing line that are each exactly `---`. Group 1 is the YAML between them.
FRONTMATTER_PATTERN = re.compile(r"\A---[ \t]*\n(.*?)^---[ \t]*$\n?", re.DOTALL | re.MULTILINE)


class IssueTemplate(NamedTuple):
    """Parsed issue template with editor content and metadata."""

    name: str
    labels: str
    editor_template: str
    required_sections: list[str]
    # The sections without editor instructions, for `--print-template`; empty if none.
    skeleton: str = ""


# Map issue types to template filenames
ISSUE_TYPE_TO_FILE = {
    "feat": "feature_request.yml",
    "fix": "bug_report.yml",
    "refactor": "refactor.yml",
    "docs": "documentation.yml",
    "chore": "chore.yml",
}

# Issue type names used before they matched the PR-title types (#1229).
RENAMED_ISSUE_TYPES = {"feature": "feat", "bug": "fix"}

# Map YAML field IDs to section names for validation
FIELD_ID_TO_SECTION = {
    "problem": "Problem",
    "proposed-solution": "Proposed Solution",
    "success-criteria": "Success Criteria",
    "additional-context": "Additional Context",
    "bug-description": "Bug Description",
    "steps-to-reproduce": "Steps to Reproduce",
    "expected-vs-actual": "Expected vs Actual Behavior",
    "environment": "Environment",
    "error-output": "Error Output",
    "current-code-issue": "Current Code Issue",
    "proposed-improvement": "Proposed Improvement",
    "doc-type": "Documentation Type",
    "description": "Description",
    "location": "Suggested Location",
    "chore-type": "Chore Type",
    "proposed-changes": "Proposed Changes",
}


def _get_github_dir() -> Path:
    """Get the .github directory path."""
    # Find project root by looking for .github directory
    current = Path(__file__).resolve()
    for parent in [current, *list(current.parents)]:
        github_dir = parent / ".github"
        if github_dir.is_dir():
            return github_dir
    raise FileNotFoundError("Could not find .github directory")


def _parse_yaml_template(template_path: Path) -> dict[str, Any]:
    """Parse a YAML template file.

    Args:
        template_path: Path to the YAML template file

    Returns:
        Parsed YAML content as dict
    """
    with open(template_path, encoding="utf-8") as f:
        result: dict[str, Any] = yaml.safe_load(f)
        return result


def _template_fields(
    yaml_data: dict,
) -> Iterator[tuple[str, bool, str, str, list[str], str]]:
    """Yield the fillable fields of a YAML issue template.

    Args:
        yaml_data: Parsed YAML template data

    Yields:
        Tuples of (section_name, is_required, description, item_type, options, placeholder)
        for each textarea and dropdown item; markdown intro items are skipped
    """
    for item in yaml_data.get("body", []):
        item_type = item.get("type")
        if item_type not in ("textarea", "dropdown"):
            continue
        attrs = item.get("attributes", {})
        validations = item.get("validations", {})
        field_id = item.get("id", "")
        section_name = FIELD_ID_TO_SECTION.get(field_id) or attrs.get("label", "")
        yield (
            section_name,
            bool(validations.get("required", False)),
            attrs.get("description", ""),
            item_type,
            list(attrs.get("options", [])),
            attrs.get("placeholder", ""),
        )


def _field_lines(
    section_name: str,
    is_required: bool,
    description: str,
    item_type: str,
    options: list[str],
    placeholder: str,
) -> list[str]:
    """Build the markdown lines of one template section, ending with a blank line."""
    req_text = "Required" if is_required else "Optional"
    lines = [f"## {section_name}"]
    if description:
        lines.append(f"<!-- {req_text}: {description} -->")
    else:
        lines.append(f"<!-- {req_text} -->")

    if item_type == "dropdown":
        # For dropdowns, list options as choices
        lines.append(" / ".join(options))
    elif placeholder:
        # Clean up placeholder - remove leading pipe formatting
        lines.append(placeholder.strip())
    else:
        lines.append("")

    lines.append("")
    return lines


def _yaml_to_editor_markdown(yaml_data: dict) -> tuple[str, list[str]]:
    """Convert YAML template structure to editor-friendly markdown.

    Args:
        yaml_data: Parsed YAML template data

    Returns:
        Tuple of (editor_template, required_sections)
    """
    lines = [
        "# Lines starting with # are comments and will be ignored.",
        "# Fill in the sections below, save, and exit.",
        "# Delete the placeholder text and add your content.",
        "",
    ]
    required_sections: list[str] = []

    for field in _template_fields(yaml_data):
        section_name, is_required = field[0], field[1]
        if is_required and section_name:
            required_sections.append(section_name)
        lines.extend(_field_lines(*field))

    return "\n".join(lines), required_sections


def _yaml_to_skeleton(yaml_data: dict) -> str:
    """Convert YAML template structure to a body skeleton without editor instructions.

    Args:
        yaml_data: Parsed YAML template data

    Returns:
        The template's sections as markdown, ready to fill in and pass as ``--body-file``
    """
    lines: list[str] = []
    for field in _template_fields(yaml_data):
        lines.extend(_field_lines(*field))
    return "\n".join(lines)


def parse_issue_template(yaml_text: str, issue_type: str) -> IssueTemplate:
    """Parse issue template YAML text into an IssueTemplate.

    Args:
        yaml_text: The template file's YAML content
        issue_type: Used as the name when the template has none

    Returns:
        IssueTemplate with editor content and metadata

    Raises:
        ValueError: If the text is not a YAML mapping
        yaml.YAMLError: If the text is not valid YAML
    """
    yaml_data = yaml.safe_load(yaml_text)
    if not isinstance(yaml_data, dict):
        raise ValueError("Issue template is not a YAML mapping")

    name = yaml_data.get("name", issue_type)
    labels_list = yaml_data.get("labels", [])
    labels = ",".join(labels_list) if isinstance(labels_list, list) else str(labels_list)

    editor_template, required_sections = _yaml_to_editor_markdown(yaml_data)

    return IssueTemplate(
        name=name,
        labels=labels,
        editor_template=editor_template,
        required_sections=required_sections,
        skeleton=_yaml_to_skeleton(yaml_data),
    )


@lru_cache(maxsize=10)
def get_issue_template(issue_type: str) -> IssueTemplate:
    """Get the issue template for a given type.

    Args:
        issue_type: One of 'feat', 'fix', 'refactor', 'docs', 'chore'

    Returns:
        IssueTemplate with editor content and metadata

    Raises:
        ValueError: If issue_type is not valid
        FileNotFoundError: If template file doesn't exist
    """
    if issue_type not in ISSUE_TYPE_TO_FILE:
        valid_types = list(ISSUE_TYPE_TO_FILE.keys())
        raise ValueError(f"Invalid issue type: {issue_type}. Must be one of: {valid_types}")

    github_dir = _get_github_dir()
    template_file = github_dir / "ISSUE_TEMPLATE" / ISSUE_TYPE_TO_FILE[issue_type]

    if not template_file.exists():
        raise FileNotFoundError(f"Template file not found: {template_file}")

    return parse_issue_template(template_file.read_text(encoding="utf-8"), issue_type)


@lru_cache(maxsize=1)
def get_pr_template_body() -> str:
    """Get the raw PR template content, without editor instructions.

    Returns:
        PR template as markdown string

    Raises:
        FileNotFoundError: If PR template doesn't exist
    """
    github_dir = _get_github_dir()
    template_file = github_dir / "pull_request_template.md"

    if not template_file.exists():
        raise FileNotFoundError(f"PR template not found: {template_file}")

    return template_file.read_text(encoding="utf-8")


@lru_cache(maxsize=1)
def get_pr_template() -> str:
    """Get the PR template content.

    Returns:
        PR template as markdown string with editor comments added

    Raises:
        FileNotFoundError: If PR template doesn't exist
    """
    content = get_pr_template_body()

    # Add editor instructions at the top
    header = """\
# Lines starting with # are comments and will be ignored.
# Fill in the sections below, save, and exit.
# Delete the placeholder text and add your content.
# Mark checkboxes with [x] where applicable.

"""
    return header + content


def get_issue_labels(issue_type: str) -> str:
    """Get the labels for a given issue type.

    Args:
        issue_type: One of 'feat', 'fix', 'refactor', 'docs', 'chore'

    Returns:
        Comma-separated string of labels
    """
    template = get_issue_template(issue_type)
    return template.labels


def get_required_sections(issue_type: str) -> list[str]:
    """Get the required sections for a given issue type.

    Args:
        issue_type: One of 'feat', 'fix', 'refactor', 'docs', 'chore'

    Returns:
        List of required section names
    """
    template = get_issue_template(issue_type)
    return template.required_sections


def clear_template_cache() -> None:
    """Clear the template cache. Useful for testing."""
    get_issue_template.cache_clear()
    get_pr_template_body.cache_clear()
    get_pr_template.cache_clear()
    get_adr_template.cache_clear()


def _get_docs_dir() -> Path:
    """Get the docs directory path."""
    # Find project root by looking for docs directory
    current = Path(__file__).resolve()
    for parent in [current, *list(current.parents)]:
        docs_dir = parent / "docs"
        if docs_dir.is_dir():
            return docs_dir
    raise FileNotFoundError("Could not find docs directory")


def _parse_adr_template(template_path: Path) -> AdrTemplate:
    """Parse an ADR markdown template file.

    Extracts section headers, identifies required sections marked with
    <!-- Required --> comments, and keeps the frontmatter block that every ADR
    starts from.

    Args:
        template_path: Path to the ADR template file

    Returns:
        AdrTemplate with editor content and metadata
    """
    content = template_path.read_text(encoding="utf-8")

    all_sections: list[str] = []
    required_sections: list[str] = []

    # Find all ## headers and check for <!-- Required --> marker
    # Pattern: ## Section Name followed optionally by <!-- Required -->
    lines = content.split("\n")
    i = 0
    while i < len(lines):
        line = lines[i]
        # Check for ## header (but not ### or more)
        header_match = re.match(r"^##\s+(.+)$", line)
        if header_match:
            section_name = header_match.group(1).strip()
            all_sections.append(section_name)

            # Check next line for <!-- Required --> marker
            if i + 1 < len(lines):
                next_line = lines[i + 1].strip()
                if next_line == "<!-- Required -->":
                    required_sections.append(section_name)
        i += 1

    frontmatter = FRONTMATTER_PATTERN.match(content)
    meta = yaml.safe_load(frontmatter.group(1)) if frontmatter else None
    description = meta.get("description") if isinstance(meta, dict) else None

    return AdrTemplate(
        editor_template=ADR_EDITOR_HEADER + content,
        required_sections=required_sections,
        all_sections=all_sections,
        frontmatter=frontmatter.group(0) if frontmatter else "",
        placeholder_description=str(description) if description else "",
    )


@lru_cache(maxsize=1)
def get_adr_template() -> AdrTemplate:
    """Get the ADR template with parsed metadata.

    Returns:
        AdrTemplate with editor content and required sections

    Raises:
        FileNotFoundError: If template file doesn't exist
    """
    docs_dir = _get_docs_dir()
    template_file = docs_dir / "decisions" / "adr-template.md"

    if not template_file.exists():
        raise FileNotFoundError(f"ADR template not found: {template_file}")

    return _parse_adr_template(template_file)


def get_adr_required_sections() -> list[str]:
    """Get the required sections for ADRs.

    Returns:
        List of required section names
    """
    template = get_adr_template()
    return template.required_sections


def get_adr_all_sections() -> list[str]:
    """Get all sections defined in the ADR template.

    Returns:
        List of all section names
    """
    template = get_adr_template()
    return template.all_sections
