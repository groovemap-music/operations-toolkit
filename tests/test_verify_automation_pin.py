"""Offline tests for the automation pin verifier, run on recorded `git ls-remote` output."""

from pathlib import Path

import pytest

from scripts import verify_automation_pin as verifier
from scripts.verify_automation_pin import Pin, PinError


SHA = "8e00573c94eac5e4f9a5cad6b989b51f6572fde5"
TAG_OBJECT = "1127a8f8" + "0" * 32
OTHER = "233a6a1d2c29f8c8fe6a7c36b19dc385936a044c"
USES = f"groovemap-music/automation/.github/workflows/reusable-ci.yml@{SHA} # v0.1.0"
ANNOTATED = f"{TAG_OBJECT}\trefs/tags/v0.1.0\n{SHA}\trefs/tags/v0.1.0^{{}}\n"
LIGHTWEIGHT = f"{SHA}\trefs/tags/v0.1.0\n"
PIN = Pin("ci.yml", 3, "reusable-ci.yml", SHA, "v0.1.0")


def parse(text: str | bytes) -> list[Pin]:
    data = text if isinstance(text, bytes) else text.encode()
    return verifier.parse_workflow_text("ci.yml", data)


def test_well_formed_pin_parses() -> None:
    pins = parse(
        f"jobs:\n  required:\n    uses: {USES}\n  other:\n    steps:\n      - uses: groovemap-music/automation/.github/workflows/reusable-release.yml@{SHA} # v0.1.0\n"
    )
    assert [(pin.workflow, pin.sha, pin.tag, pin.line) for pin in pins] == [
        ("reusable-ci.yml", SHA, "v0.1.0", 3),
        ("reusable-release.yml", SHA, "v0.1.0", 6),
    ]


def test_other_actions_are_ignored() -> None:
    assert parse("steps:\n  - uses: actions/checkout@" + SHA + " # v7.0.1\n  - uses: ./local\n") == []


@pytest.mark.parametrize(
    "line",
    [
        f"    uses: groovemap-music/automation/.github/workflows/reusable-ci.yml@{SHA}",
        f"    uses: groovemap-music/automation/.github/workflows/reusable-ci.yml@{SHA}  # v0.1.0",
        f"    uses: groovemap-music/automation/.github/workflows/reusable-ci.yml@{SHA} #v0.1.0",
        f"    uses: groovemap-music/automation/.github/workflows/reusable-ci.yml@{SHA} # v0.1",
        f"    uses: groovemap-music/automation/.github/workflows/reusable-ci.yml@{SHA} # v0.1.0 ",
        f"    uses: groovemap-music/automation/.github/workflows/reusable-ci.yml@{SHA.upper()} # v0.1.0",
        f"    uses: groovemap-music/automation/.github/workflows/reusable-ci.yml@{SHA[:39]} # v0.1.0",
        "    uses: groovemap-music/automation/.github/workflows/reusable-ci.yml@main # v0.1.0",
        f"    uses: Groovemap-Music/Automation/.github/workflows/reusable-ci.yml@{SHA} # v0.1.0",
        f"    uses:\tgroovemap-music/automation/.github/workflows/reusable-ci.yml@{SHA} # v0.1.0\u00a0",
        f"    # uses: {USES}",
        f"    name: {USES}",
        f"    uses: groovemap-music/automation/.github/workflows/reusable-ci.yml@{SHA} # v0.1.0 # again",
        "    uses: groovemap-music/automation",
    ],
)
def test_malformed_references_fail_closed(line: str) -> None:
    with pytest.raises(PinError):
        parse(f"jobs:\n  required:\n{line}\n")


@pytest.mark.parametrize(
    ("_label", "text"),
    [
        ("backslash", f"run: echo \\\n    uses: {USES}\n"),
        ("backslash in run", "run: |\n  echo a\\b\n"),
        ("bare CR", f"a: b\rc: d\n    uses: {USES}\n"),
        ("NEL", "a: b\u0085c\n"),
        ("line separator", "a: b\u2028c\n"),
        ("NUL", "a: b\x00\n"),
        ("not utf-8", b"a: \xff\n"),
        ("double quoted", f'    "uses": {USES}\n'),
        ("single quoted", f"    'uses': {USES}\n"),
        ("quoted value", f'    uses: "{USES}"\n'),
        ("flow mapping", f"    - {{uses: {USES}}}\n"),
        ("flow sequence", f"    steps: [{{ uses: {USES} }}]\n"),
        ("anchor on value", f"    uses: &pin {USES}\n"),
        ("alias value", "    uses: *pin\n"),
        ("tag on value", f"    uses: !!str {USES}\n"),
        ("block scalar", f"    uses: |\n      {USES}\n"),
        ("folded scalar", f"    uses: >-\n      {USES}\n"),
        ("empty value then next line", f"    uses:\n      {USES.split(' #')[0]} # v0.1.0\n"),
        ("complex key", f"    ? uses\n    : {USES}\n"),
        ("uppercase key", f"    USES: {USES}\n"),
        ("tab-indented fake block", f"    run: |\n\tuses: {USES} extra\n"),
        ("dedented uses after block", f"    run: |\n      echo hi\n  uses: {USES}x\n"),
    ],
)
def test_escapes_and_hiding_syntax_are_rejected(_label: str, text: str | bytes) -> None:
    with pytest.raises(PinError):
        parse(text)


def test_crlf_lines_are_accepted() -> None:
    assert len(parse(f"jobs:\r\n  required:\r\n    uses: {USES}\r\n")) == 1


def test_directory_without_pins_is_an_error(tmp_path: Path) -> None:
    (tmp_path / "ci.yml").write_text("name: CI\n")
    with pytest.raises(PinError, match="no groovemap-music/automation pin"):
        verifier.parse_workflows(tmp_path)


def test_directory_parsing_reads_yml_and_yaml_only(tmp_path: Path) -> None:
    (tmp_path / "ci.yml").write_text(f"    uses: {USES}\n")
    (tmp_path / "late.yaml").write_text(f"    uses: {USES}\n")
    (tmp_path / "notes.txt").write_text("uses: groovemap-music/automation@main\n")
    assert len(verifier.parse_workflows(tmp_path)) == 2


def test_annotated_tag_matches_through_the_peeled_line() -> None:
    verifier.verify_pin(PIN, ANNOTATED)


def test_lightweight_tag_matches_through_the_direct_line() -> None:
    verifier.verify_pin(PIN, LIGHTWEIGHT)


def test_mismatched_sha_is_rejected() -> None:
    with pytest.raises(PinError, match="peels to " + OTHER):
        verifier.verify_pin(PIN, f"{TAG_OBJECT}\trefs/tags/v0.1.0\n{OTHER}\trefs/tags/v0.1.0^{{}}\n")


def test_pinning_the_annotated_tag_object_is_rejected() -> None:
    with pytest.raises(PinError):
        verifier.verify_pin(Pin("ci.yml", 3, "reusable-ci.yml", TAG_OBJECT, "v0.1.0"), ANNOTATED)


def test_missing_tag_is_rejected() -> None:
    with pytest.raises(PinError, match="does not exist"):
        verifier.verify_pin(PIN, "")


@pytest.mark.parametrize(
    "output",
    [
        f"{SHA}\trefs/heads/refs/tags/v0.1.0\n",
        f"{SHA}\trefs/tags/v0.1.0-rc1\n",
        f"{SHA} refs/tags/v0.1.0\n",
        "garbage\n",
    ],
)
def test_unexpected_ls_remote_output_is_rejected(output: str) -> None:
    with pytest.raises(PinError, match="unexpected ls-remote output"):
        verifier.verify_pin(PIN, output)


def test_ls_remote_rejects_malformed_tags_without_running_git() -> None:
    with pytest.raises(PinError, match="malformed tag"):
        verifier.ls_remote("--upload-pack=x")


def test_ls_remote_reads_only_the_automation_repository(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []

    class Done:
        returncode = 0
        stdout = ANNOTATED
        stderr = ""

    def run(command: list[str], **_: object) -> Done:
        calls.append(command)
        return Done()

    monkeypatch.setattr(verifier.subprocess, "run", run)
    assert verifier.ls_remote("v0.1.0") == ANNOTATED
    assert calls == [["git", "ls-remote", verifier.AUTOMATION_URL, "refs/tags/v0.1.0", "refs/tags/v0.1.0^{}"]]


def test_ls_remote_failure_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    class Failed:
        returncode = 128
        stdout = ""
        stderr = "network down"

    monkeypatch.setattr(verifier.subprocess, "run", lambda *_, **__: Failed())
    with pytest.raises(PinError, match="network down"):
        verifier.ls_remote("v0.1.0")


def test_pin_for_requires_exactly_one_commit() -> None:
    other = Pin("release.yml", 1, "reusable-ci.yml", OTHER, "v0.1.0")
    assert verifier.pin_for([PIN], "reusable-ci.yml") == SHA
    with pytest.raises(PinError):
        verifier.pin_for([PIN, other], "reusable-ci.yml")
    with pytest.raises(PinError):
        verifier.pin_for([PIN], "reusable-release.yml")


def write_workflows(tmp_path: Path) -> Path:
    (tmp_path / "ci.yml").write_text(f"    uses: {USES}\n")
    return tmp_path


def test_cli_offline_prints_the_pin_without_contacting_anything(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(verifier, "ls_remote", lambda _: pytest.fail("offline mode must not use the network"))
    assert verifier.main(["--offline", "--workflows", str(write_workflows(tmp_path)), "--print", "reusable-ci.yml"]) == 0
    assert capsys.readouterr().out == SHA + "\n"


def test_cli_verifies_each_tag_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "release.yml").write_text(f"    uses: {USES}\n")
    calls: list[str] = []
    monkeypatch.setattr(verifier, "ls_remote", lambda tag: calls.append(tag) or ANNOTATED)
    assert verifier.main(["--workflows", str(write_workflows(tmp_path))]) == 0
    assert calls == ["v0.1.0"]


def test_cli_fails_on_a_mismatch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(verifier, "ls_remote", lambda _: LIGHTWEIGHT.replace(SHA, OTHER))
    assert verifier.main(["--workflows", str(write_workflows(tmp_path))]) == 2
    assert "peels to" in capsys.readouterr().err


def test_repository_workflows_pass_the_offline_check() -> None:
    workflows = Path(__file__).resolve().parents[1] / ".github/workflows"
    assert verifier.main(["--offline", "--workflows", str(workflows), "--print", "reusable-ci.yml"]) == 0
