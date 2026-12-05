from __future__ import annotations

import contextlib
import functools
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

SCRIPTS_DIRECTORY = Path(__file__).parents[1]
CREATE_RELEASE = SCRIPTS_DIRECTORY / "create-github-release.py"
sys.path.insert(0, str(SCRIPTS_DIRECTORY))


@functools.lru_cache(maxsize=1)
def _create_release_module():
    spec = importlib.util.spec_from_file_location("_test_create_github_release", CREATE_RELEASE)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _run_fake_gh(args: list[str], cwd: Path, env: dict[str, str], stdin_text: str | None) -> tuple[int, str, str]:
    with (cwd / "gh-calls").open("a", encoding="utf-8") as calls:
        calls.write(json.dumps(args) + "\n")
    published = cwd / "published-notes"
    if args[:2] == ["release", "view"]:
        error = env.get("GH_LOOKUP_ERROR")
        if error or not published.exists():
            return 1, "", (error or "release not found") + "\n"
        return 0, "", ""
    if args[:3] == ["pr", "view", "42"]:
        return (
            0,
            json.dumps(
                {
                    "title": "feat(api): retain release behavior",
                    "author": {"login": "pr-author"},
                    "labels": [{"name": "bug"}],
                }
            )
            + "\n",
            "",
        )
    if args[:2] == ["api", "graphql"]:
        return (
            0,
            json.dumps(
                [
                    {
                        "data": {
                            "repository": {
                                "pullRequest": {
                                    "commits": {
                                        "nodes": [
                                            {
                                                "commit": {
                                                    "id": "commit-id",
                                                    "authors": {
                                                        "totalCount": 1,
                                                        "nodes": [{"user": {"login": "coauthor"}}],
                                                    },
                                                }
                                            }
                                        ]
                                    }
                                }
                            }
                        }
                    }
                ]
            )
            + "\n",
            "",
        )
    if args[:3] == ["api", "--paginate", "--slurp"] and args[-1] == "repos/owner/repo/pulls/42/reviews":
        error = env.get("GH_REVIEW_ERROR")
        if error:
            return 1, "", error + "\n"
        return 0, json.dumps([[{"user": {"login": "reviewer"}, "state": "APPROVED"}]]) + "\n", ""
    if args[:2] == ["release", "create"]:
        error = env.get("GH_CREATE_ERROR")
        if error or published.exists():
            return 1, "", (error or "release already exists") + "\n"
        published.write_text(stdin_text or "", encoding="utf-8")
        return 0, "", ""
    raise AssertionError(f"Unexpected GitHub command: {args}")


def _run_create_release(
    args: list[str],
    *,
    cwd: Path,
    env: dict[str, str],
    check: bool = False,
    fake_gh: bool = False,
) -> subprocess.CompletedProcess[str]:
    module = _create_release_module()
    stdout = io.StringIO()
    stderr = io.StringIO()
    previous_cwd = os.getcwd()
    previous_argv = sys.argv
    previous_env = os.environ.copy()
    real_run = subprocess.run
    returncode = 0

    def intercepted_run(command, *run_args, **kwargs):
        if fake_gh and command and command[0] == "gh":
            rc, out, err = _run_fake_gh(list(command[1:]), cwd, env, kwargs.get("input"))
            if not kwargs.get("capture_output") and kwargs.get("stdout") is None:
                stdout.write(out)
            if not kwargs.get("capture_output") and kwargs.get("stderr") is None:
                stderr.write(err)
            if kwargs.get("check") and rc != 0:
                raise subprocess.CalledProcessError(rc, command, output=out, stderr=err)
            return subprocess.CompletedProcess(command, rc, stdout=out, stderr=err)
        return real_run(command, *run_args, **kwargs)

    try:
        os.chdir(cwd)
        os.environ.clear()
        os.environ.update(env)
        sys.argv = [str(CREATE_RELEASE), *args]
        if fake_gh:
            subprocess.run = intercepted_run  # type: ignore[assignment]
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            module.main()
    except SystemExit as exc:
        if isinstance(exc.code, int):
            returncode = exc.code
        elif exc.code is None:
            returncode = 0
        else:
            stderr.write(f"{exc.code}\n")
            returncode = 1
    finally:
        subprocess.run = real_run  # type: ignore[assignment]
        sys.argv = previous_argv
        os.environ.clear()
        os.environ.update(previous_env)
        os.chdir(previous_cwd)
    result = subprocess.CompletedProcess(
        [sys.executable, str(CREATE_RELEASE), *args],
        returncode,
        stdout.getvalue(),
        stderr.getvalue(),
    )
    if check and returncode != 0:
        raise subprocess.CalledProcessError(returncode, result.args, output=result.stdout, stderr=result.stderr)
    return result


from release_notes import (  # noqa: E402
    COMPONENT_PATHS,
    INITIAL_NOTES,
    DependencyChange,
    ReleaseChange,
    build_release_command,
    collect_dependency_changes,
    collect_release_changes,
    component_paths,
    load_pull_request_metadata,
    previous_release_tag,
    read_manual_release_notes,
    release_notes_path,
    release_tag,
    render_release_notes,
)


@pytest.mark.parametrize(
    ("component", "expected"),
    [
        ("a13n-harness", "release/a13n-harness-v1.2.3"),
        ("a13n-harness-ui", "release/a13n-harness-ui-v1.2.3"),
        ("a13n-logging", "release/a13n-logging-v1.2.3"),
        ("a13n-service", "release/a13n-service-v1.2.3"),
        ("a13n-envd", "release/a13n-envd-v1.2.3"),
    ],
)
def test_builds_canonical_channel_tag(component: str, expected: str) -> None:
    assert release_tag(component, "1.2.3") == expected


def test_finds_highest_lower_stable_version_in_same_channel() -> None:
    tags = [
        "release/a13n-service-v1.9.0",
        "release/a13n-service-v1.10.0",
        "release/a13n-service-v2.0.0-rc.1",
        "release/a13n-service-v2.0.0-rc.2",
        "release/a13n-service-v2.0.0",
        "release/a13n-service-vnot-a-version",
        "release/a13n-envd-v1.99.0",
        "release/a13n-logging-v1.99.0",
    ]

    assert previous_release_tag("a13n-service", "2.0.0", tags) == "release/a13n-service-v1.10.0"


def test_rc_release_uses_previous_rc_in_the_same_channel() -> None:
    tags = [
        "release/a13n-service-v1.10.0",
        "release/a13n-service-v2.0.0-rc.1",
        "release/a13n-service-v2.0.0-rc.2",
        "release/a13n-harness-v2.0.0-rc.2",
        "release/a13n-harness-ui-v2.0.0-rc.2",
    ]

    assert previous_release_tag("a13n-service", "2.0.0-rc.2", tags) == "release/a13n-service-v2.0.0-rc.1"
    assert previous_release_tag("a13n-service", "2.0.0-rc.1", tags) == "release/a13n-service-v1.10.0"


def test_logging_release_notes_do_not_follow_service_tags() -> None:
    tags = ["release/a13n-service-v9.8.7"]
    assert previous_release_tag("a13n-logging", "1.0.0", tags) is None
    tags.extend(["release/a13n-logging-v1.0.0", "release/a13n-logging-v1.1.0-rc.1"])
    assert previous_release_tag("a13n-logging", "1.1.0", tags) == "release/a13n-logging-v1.0.0"
    assert previous_release_tag("a13n-logging", "1.1.0-rc.2", tags) == "release/a13n-logging-v1.1.0-rc.1"
    command = build_release_command(
        component="a13n-logging",
        version="1.0.0-rc.1",
        repository="converge-ai-labs/agent-foundation",
        title="a13n Logging 1.0.0-rc.1",
        assets=[],
    )
    assert "--prerelease" in command
    assert command[-2:] == ["--notes-file", "-"]


def test_harness_and_harness_ui_release_notes_are_independent() -> None:
    tags = [
        "release/a13n-harness-v1.2.2",
        "release/a13n-harness-ui-v9.8.7",
    ]

    assert previous_release_tag("a13n-harness", "1.2.3", tags) == "release/a13n-harness-v1.2.2"
    assert previous_release_tag("a13n-harness-ui", "9.8.8", tags) == "release/a13n-harness-ui-v9.8.7"


def test_first_rc_ignores_abandoned_rc_train() -> None:
    tags = [
        "release/a13n-service-v1.5.0",
        "release/a13n-service-v1.6.0-rc.3",
    ]

    assert previous_release_tag("a13n-service", "2.0.0-rc.1", tags) == "release/a13n-service-v1.5.0"


def test_first_channel_release_has_no_previous_tag() -> None:
    tags = [
        "release/a13n-service-v1.0.0",
        "release/a13n-envd-v0.0.0",
        "release/a13n-logging-v0.0.0",
    ]

    assert previous_release_tag("a13n-service", "0.0.0", tags) is None


def test_builds_release_command_with_notes_on_stdin() -> None:
    command = build_release_command(
        component="a13n-logging",
        version="1.2.3",
        repository="converge-ai-labs/agent-foundation",
        title="a13n Logging 1.2.3",
        assets=["dist/package.whl", "dist/package.tar.gz"],
    )

    assert command == [
        "gh",
        "release",
        "create",
        "release/a13n-logging-v1.2.3",
        "dist/package.whl",
        "dist/package.tar.gz",
        "--repo",
        "converge-ai-labs/agent-foundation",
        "--verify-tag",
        "--title",
        "a13n Logging 1.2.3",
        "--notes-file",
        "-",
    ]


def test_marks_rc_github_release_as_prerelease() -> None:
    command = build_release_command(
        component="a13n-service",
        version="1.2.3-rc.4",
        repository="converge-ai-labs/agent-foundation",
        title="a13n Service 1.2.3-rc.4",
        assets=["dist/package.tar.gz"],
    )

    assert "--prerelease" in command
    assert command[-2:] == ["--notes-file", "-"]


def test_builds_initial_release_command_without_cross_channel_notes() -> None:
    command = build_release_command(
        component="a13n-envd",
        version="0.0.0",
        repository="converge-ai-labs/agent-foundation",
        title="a13n Envd 0.0.0",
        assets=[],
    )

    assert "--generate-notes" not in command
    assert "--notes-start-tag" not in command
    assert command[-2:] == ["--notes-file", "-"]
    assert (
        render_release_notes(component="a13n-envd", version="0.0.0", repository="owner/repo", previous_tag=None).strip()
        == INITIAL_NOTES["a13n-envd"]
    )


def test_prepends_manual_notes_to_generated_notes() -> None:
    manual_notes = "## Highlights\n\n- Add Windows binaries."

    notes = render_release_notes(
        component="a13n-envd",
        version="1.2.3",
        repository="converge-ai-labs/agent-foundation",
        previous_tag="release/a13n-envd-v1.2.2",
        manual_notes=manual_notes,
    )

    assert notes.startswith(manual_notes + "\n\n## What's Changed")
    assert "No component-scoped changelog entries" in notes
    assert "release%2Fa13n-envd-v1.2.2...release%2Fa13n-envd-v1.2.3" in notes


def test_uses_only_manual_notes_for_first_channel_release() -> None:
    manual_notes = "## Highlights\n\n- First release."

    notes = render_release_notes(
        component="a13n-service",
        version="0.0.0",
        repository="converge-ai-labs/agent-foundation",
        previous_tag=None,
        manual_notes=manual_notes,
    )

    assert notes == manual_notes + "\n"


def test_reads_optional_versioned_release_notes(tmp_path: Path) -> None:
    assert read_manual_release_notes(tmp_path, "a13n-service", "1.2.3") is None

    relative_path = release_notes_path("a13n-service", "1.2.3")
    path = tmp_path / relative_path
    path.parent.mkdir(parents=True)
    path.write_text("\n## Highlights\n\n- New release.\n", encoding="utf-8")

    assert read_manual_release_notes(tmp_path, "a13n-service", "1.2.3") == ("## Highlights\n\n- New release.")


def test_treats_empty_versioned_release_notes_as_absent(tmp_path: Path) -> None:
    path = tmp_path / release_notes_path("a13n-envd", "1.2.3")
    path.parent.mkdir(parents=True)
    path.write_text("\n", encoding="utf-8")

    assert read_manual_release_notes(tmp_path, "a13n-envd", "1.2.3") is None


def _fi_data(text: str) -> str:
    encoded = text.encode("utf-8")
    return f"data {len(encoded)}\n{text}\n"


def _fast_import_repo(root: Path, stream: str, *, bare: bool = False) -> Path:
    init_args = ["init", "--quiet", "--bare"] if bare else ["init", "--quiet", "--initial-branch=main"]
    _git(root, *init_args)
    subprocess.run(["git", "fast-import", "--quiet"], cwd=root, input=stream, text=True, check=True)
    return root


@pytest.fixture(scope="module", autouse=True)
def _cli_scopes_process(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory):
    """Start the real create-github-release CLI subprocess immediately so it overlaps with earlier tests."""
    module_path = Path(__file__).resolve()
    needed = any(
        Path(item.path).resolve() == module_path
        and item.originalname == "test_cli_scopes_generated_notes_to_previous_channel_tag"
        for item in request.session.items
    )
    if not needed:
        yield None
        return
    work = tmp_path_factory.mktemp("cli-scopes-release")
    _fast_import_repo(
        work,
        "".join(
            [
                "commit refs/heads/main\n",
                "mark :1\n",
                "committer Release Test <release-test@example.com> 1700000000 +0000\n",
                _fi_data("test release"),
                "M 100644 inline README.md\n",
                _fi_data("release test\n"),
                "reset refs/tags/release/a13n-logging-v0.0.0\nfrom :1\n",
                "reset refs/tags/release/a13n-logging-v0.0.1\nfrom :1\n",
                "reset refs/tags/release/a13n-envd-v9.9.9\nfrom :1\n",
            ]
        ),
    )
    asset = work / "package.whl"
    asset.write_bytes(b"wheel")
    manual_notes_path = work / release_notes_path("a13n-logging", "0.0.1")
    manual_notes_path.parent.mkdir(parents=True)
    manual_notes_path.write_text("Curated Logging release notes.\n", encoding="utf-8")
    fake_bin = work / "bin"
    fake_bin.mkdir()
    arguments_file = work / "gh-arguments"
    fake_gh = fake_bin / "gh"
    fake_gh.write_text(
        "#!/bin/sh\n"
        'if [ "$1 $2" = "release view" ]; then echo "release not found" >&2; exit 1; fi\n'
        'printf "%s\\n" "$@" > "$GH_ARGUMENTS_FILE"\ncat > "$GH_NOTES_FILE"\n',
        encoding="utf-8",
    )
    fake_gh.chmod(0o755)
    environment = os.environ.copy()
    environment.update(
        {
            "GH_ARGUMENTS_FILE": str(arguments_file),
            "GH_NOTES_FILE": str(work / "gh-notes"),
            "GITHUB_ACTOR": "tag-pusher",
            "GITHUB_TRIGGERING_ACTOR": "rerun-initiator",
            "GITHUB_REF_NAME": "release/a13n-logging-v0.0.1",
            "GITHUB_REPOSITORY": "converge-ai-labs/agent-foundation",
            "PATH": f"{fake_bin}{os.pathsep}{environment['PATH']}",
        }
    )
    process = subprocess.Popen(
        [
            sys.executable,
            str(CREATE_RELEASE),
            "a13n-logging",
            "0.0.1",
            "a13n Logging 0.0.1",
            str(asset),
        ],
        cwd=work,
        env=environment,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        yield process, work, arguments_file, environment
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=10)


@pytest.mark.parametrize(
    ("subject", "body", "category", "title"),
    [
        ("feat(ui): add previews (#12)", "", "Features", "**ui**: add previews"),
        ("fix(runtime): retain errors", "", "Bug fixes", "**runtime**: retain errors"),
        ("revert(logging): restore defaults", "", "Bug fixes", "restore defaults"),
        ("security: document policy", "", "Other changes", "security: document policy"),
        ("perf: reduce allocations", "", "Performance", "reduce allocations"),
        ("docs: explain migration", "", "Documentation", "explain migration"),
        ("test: exercise Windows paths", "", "Other changes", "exercise Windows paths"),
        ("feat(api)!: remove legacy fields", "", "Breaking changes", "**api**: remove legacy fields"),
        ("fix: change defaults", "BREAKING CHANGE: update config", "Breaking changes", "change defaults"),
        ("fix: change defaults", "BREAKING-CHANGE: update config", "Breaking changes", "change defaults"),
        ("An ordinary commit", "", "Other changes", "An ordinary commit"),
        ("Merge pull request #12 from owner/topic", "feat: add previews\n\nDetails", "Features", "add previews"),
    ],
)
def test_renders_conventional_changes_without_github_labels(subject, body, category, title):
    notes = render_release_notes(
        component="a13n-logging",
        version="0.1.1",
        repository="owner/repo",
        previous_tag="release/a13n-logging-v0.1.0",
        changes=[ReleaseChange("a" * 40, subject, body)],
    )
    assert f"### {category}\n\n- {title}" in notes
    if "#12" in subject:
        assert "[#12](https://github.com/owner/repo/pull/12)" in notes
    else:
        assert f"[aaaaaaa](https://github.com/owner/repo/commit/{'a' * 40})" in notes
    assert "(repository comparison)" in notes


def test_rendering_escapes_titles_and_preserves_category_order():
    notes = render_release_notes(
        component="a13n-logging",
        version="0.1.1",
        repository="owner/repo",
        previous_tag="release/a13n-logging-v0.1.0",
        changes=[
            ReleaseChange("a" * 40, "fix: handle <input> and [links]"),
            ReleaseChange("b" * 40, "feat: add details"),
        ],
    )
    assert notes.index("### Features") < notes.index("### Bug fixes")
    assert r"handle \<input\> and \[links\]" in notes


def _git(root: Path, *arguments: str) -> str:
    return subprocess.run(
        ["git", *arguments],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


_COMPONENT_PATH_CASES = [
    ("a13n-harness", "packages/a13n-harness/a13n_harness/environment/api.py"),
    ("a13n-harness", "packages/a13n-harness/api.py"),
    ("a13n-harness", "packages/a13n-stream-protocol/api.py"),
    ("a13n-harness-ui", "packages/a13n-harness-ui/api.py"),
    ("a13n-harness-ui", "frontend/apps/a13n-harness-ui/app.tsx"),
    ("a13n-harness-ui", "scripts/prepare-a13n-harness-ui-assets.py"),
    ("a13n-harness-ui", "scripts/prepare_a13n_harness_ui_assets.py"),
    ("a13n-harness-ui", "frontend/packages/a13n-ui/button.tsx"),
    ("a13n-logging", "packages/a13n-logging/api.py"),
    ("a13n-service", "packages/a13n-service/api.py"),
    ("a13n-service", "proto/a13n-service/openapi.json"),
    ("a13n-envd", "proto/a13n-envd/eip/v1/eip.proto"),
    ("a13n-service", "frontend/apps/a13n-console/app.tsx"),
    ("a13n-service", "deploy/docker/images/a13n-service/Dockerfile"),
    ("a13n-service", "deploy/docker/compose/a13n-service.yaml"),
    ("a13n-service", "deploy/docker/compose/a13n-service-browser.yaml"),
    ("a13n-service", "deploy/kubernetes/helm/a13n-service/values.yaml"),
    ("a13n-service", "deploy/monitoring/alerts.yaml"),
    ("a13n-envd", "crates/a13n-envd/src/lib.rs"),
    ("a13n-envd", "packages/a13n-envd-client/api.py"),
    ("a13n-envd", "scripts/install-a13n-envd.ps1"),
    ("a13n-envd", "deploy/docker/images/sandbox/Dockerfile"),
    ("a13n-envd", "packages/a13n-service/a13n_service/providers/environment/desktop_guest.py"),
]

_IGNORED_PATH_CASES = [
    ("a13n-harness", "packages/a13n-harness/tests/test_local_envd.py"),
    ("a13n-harness", "spec/a13n-stream-protocol/README.md"),
    ("a13n-harness-ui", "frontend/apps/a13n-harness-ui/src/stream.test.ts"),
    ("a13n-harness-ui", "frontend/packages/a13n-ui/tests/helper.ts"),
    ("a13n-service", "frontend/apps/a13n-console/editor.spec.tsx"),
    ("a13n-service", "deploy/monitoring/tests/alerts.test.yaml"),
    ("a13n-service", "deploy/kubernetes/kind-local.yaml"),
    ("a13n-service", "spec/a13n-service/README.md"),
    ("a13n-logging", ".github/workflows/release-a13n-logging.yml"),
    ("a13n-envd", "packages/a13n-envd-client/tests/test_session.py"),
]


@pytest.fixture(scope="module")
def _component_path_repo(tmp_path_factory: pytest.TempPathFactory):
    root = tmp_path_factory.mktemp("release-notes-paths")
    _git(root, "init", "--quiet", "--bare")

    def _data(text: str) -> str:
        encoded = text.encode("utf-8")
        return f"data {len(encoded)}\n{text}\n"

    stream: list[str] = [
        "commit refs/heads/base\n",
        "mark :1\n",
        "committer Release Test <release-test@example.com> 1700000000 +0000\n",
        _data("initial repository"),
        "M 100644 inline README.md\n",
        _data("initial repository\n"),
    ]
    mark = 2
    for idx, (_component, path) in enumerate(_COMPONENT_PATH_CASES):
        ref = f"refs/heads/pos-{idx}"
        for parent, file_path, subject in (
            (1, path, "fix(unrelated-scope): relevant implementation (#7)"),
            (mark, "unrelated/file.txt", "feat: unrelated implementation (#8)"),
            (mark + 1, path, "feat: not released yet (#9)"),
        ):
            stream.extend(
                [
                    f"commit {ref}\n",
                    f"mark :{mark}\n",
                    f"committer Release Test <release-test@example.com> {1700000000 + mark} +0000\n",
                    _data(subject),
                    f"from :{parent}\n",
                    f"M 100644 inline {file_path}\n",
                    _data(subject + "\n"),
                ]
            )
            mark += 1
    for idx, (_component, path) in enumerate(_IGNORED_PATH_CASES):
        ref = f"refs/heads/ign-{idx}"
        subject = "feat!: ignored path"
        stream.extend(
            [
                f"commit {ref}\n",
                f"mark :{mark}\n",
                f"committer Release Test <release-test@example.com> {1700000000 + mark} +0000\n",
                _data(subject),
                "from :1\n",
                f"M 100644 inline {path}\n",
                _data(subject + "\n"),
            ]
        )
        mark += 1

    subprocess.run(["git", "fast-import", "--quiet"], cwd=root, input="".join(stream), text=True, check=True)
    refs_to_resolve = ["refs/heads/base"]
    for idx in range(len(_COMPONENT_PATH_CASES)):
        refs_to_resolve.extend([f"refs/heads/pos-{idx}~2", f"refs/heads/pos-{idx}~1"])
    for idx in range(len(_IGNORED_PATH_CASES)):
        refs_to_resolve.append(f"refs/heads/ign-{idx}")
    shas = _git(root, "rev-parse", *refs_to_resolve).splitlines()
    base = shas[0]
    pos_map: dict[tuple[str, str], tuple[str, str]] = {}
    offset = 1
    for case in _COMPONENT_PATH_CASES:
        pos_map[case] = (shas[offset], shas[offset + 1])
        offset += 2
    ign_map: dict[tuple[str, str], str] = {}
    for case in _IGNORED_PATH_CASES:
        ign_map[case] = shas[offset]
        offset += 1
    return root, base, pos_map, ign_map


@pytest.fixture(scope="module")
def _component_path_results(request: pytest.FixtureRequest, _component_path_repo) -> dict[str, list[ReleaseChange]]:
    root, base, pos_map, ign_map = _component_path_repo
    module_path = Path(__file__).resolve()
    tasks: list[tuple[str, str, str]] = []
    for item in request.session.items:
        if Path(item.path).resolve() != module_path:
            continue
        if item.originalname == "test_collects_actual_component_paths_not_title_scopes":
            component = item.callspec.params["component"]
            path = item.callspec.params["path"]
            _, current = pos_map[(component, path)]
            tasks.append((item.nodeid, component, current))
        elif item.originalname == "test_ignores_non_product_paths_even_with_breaking_title":
            component = item.callspec.params["component"]
            path = item.callspec.params["path"]
            head = ign_map[(component, path)]
            tasks.append((item.nodeid, component, head))
    if not tasks:
        return {}
    with ThreadPoolExecutor(max_workers=min(8, len(tasks))) as pool:
        futures = {
            nodeid: pool.submit(collect_release_changes, root, component, base, head)
            for nodeid, component, head in tasks
        }
        return {nodeid: future.result() for nodeid, future in futures.items()}


@pytest.fixture(scope="module")
def _history_repo(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, dict[str, str]]:
    """Build all read-only history & dependency-delta topologies in one git fast-import."""
    root = tmp_path_factory.mktemp("release-notes-history")
    stream = [
        "commit refs/heads/main\n",
        "mark :1\n",
        "committer Release Test <release-test@example.com> 1700000000 +0000\n",
        _fi_data("initial repository"),
        "M 100644 inline README.md\n",
        _fi_data("initial repository\n"),
        # 1. merge PR topology
        "commit refs/heads/merge-base\n",
        "mark :10\n",
        "committer Release Test <release-test@example.com> 1700000010 +0000\n",
        _fi_data("feat: initial logging"),
        "from :1\n",
        "M 100644 inline packages/a13n-logging/api.py\n",
        _fi_data("feat: initial logging\n"),
        "commit refs/heads/merge-topic\n",
        "mark :11\n",
        "committer Release Test <release-test@example.com> 1700000011 +0000\n",
        _fi_data("work in progress"),
        "from :10\n",
        "M 100644 inline packages/a13n-logging/api.py\n",
        _fi_data("work in progress\n"),
        "commit refs/heads/merge-topic\n",
        "mark :12\n",
        "committer Release Test <release-test@example.com> 1700000012 +0000\n",
        _fi_data("unrelated UI work"),
        "from :11\n",
        "M 100644 inline packages/a13n-harness-ui/api.py\n",
        _fi_data("unrelated UI work\n"),
        "commit refs/heads/merge-head\n",
        "mark :13\n",
        "committer Release Test <release-test@example.com> 1700000013 +0000\n",
        _fi_data("Merge pull request #42 from owner/topic\n\nfix: retain errors"),
        "from :10\n",
        "merge :12\n",
        "M 100644 inline packages/a13n-logging/api.py\n",
        _fi_data("work in progress\n"),
        "M 100644 inline packages/a13n-harness-ui/api.py\n",
        _fi_data("unrelated UI work\n"),
        # 2. rename out of component
        "commit refs/heads/rename-out-base\n",
        "mark :20\n",
        "committer Release Test <release-test@example.com> 1700000020 +0000\n",
        _fi_data("feat: initial API"),
        "from :1\n",
        "M 100644 inline packages/a13n-logging/api.py\n",
        _fi_data("feat: initial API\n"),
        "commit refs/heads/rename-out-head\n",
        "mark :21\n",
        "committer Release Test <release-test@example.com> 1700000021 +0000\n",
        _fi_data("refactor!: move API"),
        "from :20\n",
        "D packages/a13n-logging/api.py\n",
        "M 100644 inline moved.py\n",
        _fi_data("feat: initial API\n"),
        # 3. service export
        "commit refs/heads/service-export\n",
        "mark :30\n",
        "committer Release Test <release-test@example.com> 1700000030 +0000\n",
        _fi_data("fix: update the Service contract"),
        "from :1\n",
        "M 100644 inline proto/a13n-service/openapi.json\n",
        _fi_data("fix: update the Service contract\n"),
        # 4. shared-only
        "commit refs/heads/shared-only\n",
        "mark :40\n",
        "committer Release Test <release-test@example.com> 1700000040 +0000\n",
        _fi_data("fix(ui): retain events"),
        "from :1\n",
        "M 100644 inline frontend/packages/a13n-ui/src/display.ts\n",
        _fi_data("changed\n"),
        "M 100644 inline frontend/apps/a13n-harness-ui/src/stream.test.ts\n",
        _fi_data("changed\n"),
        "M 100644 inline frontend/apps/a13n-console/src/stream.ts\n",
        _fi_data("changed\n"),
        "commit refs/heads/shared-only\n",
        "mark :41\n",
        "committer Release Test <release-test@example.com> 1700000041 +0000\n",
        _fi_data("docs: document providers"),
        "from :40\n",
        "M 100644 inline docs/environments/cloud-providers.md\n",
        _fi_data("docs: document providers\n"),
        # 5. rename to excluded path
        "commit refs/heads/rename-excl-base\n",
        "mark :50\n",
        "committer Release Test <release-test@example.com> 1700000050 +0000\n",
        _fi_data("fix: expose API"),
        "from :1\n",
        "M 100644 inline packages/a13n-logging/api.py\n",
        _fi_data("fix: expose API\n"),
        "commit refs/heads/rename-excl-head\n",
        "mark :51\n",
        "committer Release Test <release-test@example.com> 1700000051 +0000\n",
        _fi_data("refactor!: remove API"),
        "from :50\n",
        "D packages/a13n-logging/api.py\n",
        "M 100644 inline packages/a13n-logging/tests/test_api.py\n",
        _fi_data("fix: expose API\n"),
        # 6. dependency delta: tagged blobs
        "commit refs/heads/dep-tagged-legacy\n",
        "mark :60\n",
        "committer Release Test <release-test@example.com> 1700000060 +0000\n",
        _fi_data("chore(release): update dependency declarations"),
        "from :1\n",
        "M 100644 inline packages/a13n-harness-ui/pyproject.toml\n",
        _fi_data('[tool.a13n.release-dependencies]\nz = "==1.0.0"\na = ">=1.0.0,<2.0.0"\nb = "==1.0.0"\n'),
        "reset refs/tags/release/a13n-harness-ui-v1.0.0\nfrom :60\n",
        "commit refs/heads/dep-tagged-current\n",
        "mark :61\n",
        "committer Release Test <release-test@example.com> 1700000061 +0000\n",
        _fi_data("chore(release): update dependency declarations"),
        "from :60\n",
        "M 100644 inline release-dependencies.toml\n",
        _fi_data('[a13n-harness-ui]\nb = "==1.0.0"\nz = "==1.1.0"\nc = "==1.0.0"\n[a13n-service]\nz = "==9.0.0"\n'),
        "reset refs/tags/release/a13n-harness-ui-v1.0.1\nfrom :61\n",
        # 7. dependency delta: legacy tables at both tags
        "commit refs/heads/dep-legacy-base\n",
        "mark :70\n",
        "committer Release Test <release-test@example.com> 1700000070 +0000\n",
        _fi_data("chore(release): update dependency declarations"),
        "from :1\n",
        "M 100644 inline packages/a13n-service/pyproject.toml\n",
        _fi_data('[tool.a13n.release-dependencies]\na = "==1.0.0"\n'),
        "commit refs/heads/dep-legacy-current\n",
        "mark :71\n",
        "committer Release Test <release-test@example.com> 1700000071 +0000\n",
        _fi_data("chore(release): update dependency declarations"),
        "from :70\n",
        "M 100644 inline packages/a13n-service/pyproject.toml\n",
        _fi_data('[tool.a13n.release-dependencies]\na = "==1.1.0"\n'),
        # 8. dependency delta: ignores other tables & formatting
        "commit refs/heads/dep-fmt-base\n",
        "mark :80\n",
        "committer Release Test <release-test@example.com> 1700000080 +0000\n",
        _fi_data("chore(release): update dependency declarations"),
        "from :1\n",
        "M 100644 inline release-dependencies.toml\n",
        _fi_data('[a13n-service]\na = "==1.0.0"\n'),
        "commit refs/heads/dep-fmt-current\n",
        "mark :81\n",
        "committer Release Test <release-test@example.com> 1700000081 +0000\n",
        _fi_data("chore(release): update dependency declarations"),
        "from :80\n",
        "M 100644 inline release-dependencies.toml\n",
        _fi_data('[a13n-harness]\na = "==2.0.0"\n[a13n-service]\n# unchanged declaration\na="==1.0.0"\n'),
        # 9. dependency delta: malformed tagged data
        "commit refs/heads/dep-malformed-0\n",
        "mark :90\n",
        "committer Release Test <release-test@example.com> 1700000090 +0000\n",
        _fi_data("chore(release): update dependency declarations"),
        "from :1\n",
        "M 100644 inline release-dependencies.toml\n",
        _fi_data("[a13n-service\n"),
        "commit refs/heads/dep-malformed-1\n",
        "mark :91\n",
        "committer Release Test <release-test@example.com> 1700000091 +0000\n",
        _fi_data("chore(release): update dependency declarations"),
        "from :1\n",
        "M 100644 inline release-dependencies.toml\n",
        _fi_data("a13n-service = 42\n"),
        "commit refs/heads/dep-malformed-2\n",
        "mark :92\n",
        "committer Release Test <release-test@example.com> 1700000092 +0000\n",
        _fi_data("chore(release): update dependency declarations"),
        "from :1\n",
        "M 100644 inline release-dependencies.toml\n",
        _fi_data("[a13n-service]\na = 42\n"),
    ]
    _fast_import_repo(root, "".join(stream))
    # Malformed working tree data verifies previews read tagged blobs rather than checkout files.
    (root / "release-dependencies.toml").write_text("malformed working tree data", encoding="utf-8")
    ref_names = [
        "refs/heads/main",
        "refs/heads/merge-base",
        "refs/heads/merge-head",
        "refs/heads/rename-out-base",
        "refs/heads/rename-out-head",
        "refs/heads/service-export",
        "refs/heads/shared-only",
        "refs/heads/rename-excl-base",
        "refs/heads/rename-excl-head",
        "refs/heads/dep-tagged-legacy",
        "refs/heads/dep-tagged-current",
        "refs/heads/dep-legacy-base",
        "refs/heads/dep-legacy-current",
        "refs/heads/dep-fmt-base",
        "refs/heads/dep-fmt-current",
        "refs/heads/dep-malformed-0",
        "refs/heads/dep-malformed-1",
        "refs/heads/dep-malformed-2",
    ]
    shas = _git(root, "rev-parse", *ref_names).splitlines()
    return root, dict(zip(ref_names, shas, strict=True))


@pytest.mark.parametrize(("component", "path"), _COMPONENT_PATH_CASES)
def test_collects_actual_component_paths_not_title_scopes(
    request: pytest.FixtureRequest, _component_path_repo, _component_path_results, component, path
):
    _, _, pos_map, _ = _component_path_repo
    selected, _ = pos_map[(component, path)]
    changes = _component_path_results[request.node.nodeid]
    assert [change.commit for change in changes] == [selected]


def test_all_release_channels_have_scopes():
    from release_version import COMPONENTS

    assert set(COMPONENT_PATHS) == set(COMPONENTS)
    assert all(component_paths(component) for component in COMPONENTS)


def test_merge_pr_is_one_entry_without_branch_commit_duplicates(_history_repo):
    root, refs = _history_repo
    base = refs["refs/heads/merge-base"]
    merge = refs["refs/heads/merge-head"]
    changes = collect_release_changes(root, "a13n-logging", base, merge)
    assert [change.commit for change in changes] == [merge]
    assert changes[0].body.strip() == "fix: retain errors"


def test_rename_out_of_component_is_included(_history_repo):
    root, refs = _history_repo
    changes = collect_release_changes(
        root, "a13n-logging", refs["refs/heads/rename-out-base"], refs["refs/heads/rename-out-head"]
    )
    assert len(changes) == 1
    assert changes[0].subject == "refactor!: move API"


def test_missing_history_does_not_silently_generate_empty_notes(_history_repo):
    root, _ = _history_repo
    with pytest.raises(ValueError, match="Cannot collect component changes"):
        collect_release_changes(root, "a13n-logging", "missing-tag", "HEAD")


@pytest.fixture(scope="module")
def _first_release_tagged_repo(tmp_path_factory: pytest.TempPathFactory) -> Path:
    repo = tmp_path_factory.mktemp("first-release-tagged") / "repo"
    repo.mkdir()
    stream = [
        "commit refs/heads/main\n",
        "mark :1\n",
        "committer Release Test <release-test@example.com> 1700000000 +0000\n",
        _fi_data("initial repository"),
        "M 100644 inline README.md\n",
        _fi_data("initial repository\n"),
        *(f"reset refs/tags/{release_tag(component, '0.1.0')}\nfrom :1\n" for component in COMPONENT_PATHS),
    ]
    return _fast_import_repo(repo, "".join(stream))


@pytest.mark.parametrize("component", COMPONENT_PATHS)
@pytest.mark.parametrize("actor", [None, "tag-pusher"])
def test_first_release_preview_mentions_tag_pusher_when_available(_first_release_tagged_repo, component, actor):
    root = _first_release_tagged_repo
    environment = {**os.environ, "GITHUB_REPOSITORY": "owner/repo", "GITHUB_TRIGGERING_ACTOR": "rerun-initiator"}
    environment.pop("GITHUB_ACTOR", None)
    if actor is not None:
        environment["GITHUB_ACTOR"] = actor
    result = _run_create_release(
        [component, "0.1.0", "Initial release", "--dry-run"],
        cwd=root,
        env=environment,
        check=True,
    )
    expected = INITIAL_NOTES[component] + "\n"
    if actor is not None:
        expected = f"Release initiated by @{actor}.\n\n{expected}\n## Contributors\n\n@{actor}\n"
    assert result.stdout == expected


def test_dry_run_ignores_tags_outside_target_ancestry(tmp_path: Path):
    root = _fast_import_repo(
        tmp_path,
        "".join(
            [
                "commit refs/heads/main\n",
                "mark :1\n",
                "committer Release Test <release-test@example.com> 1700000000 +0000\n",
                _fi_data("initial repository"),
                "M 100644 inline README.md\n",
                _fi_data("initial repository\n"),
                "reset refs/tags/release/a13n-logging-v0.1.0\nfrom :1\n",
                "commit refs/heads/unreleased\n",
                "mark :2\n",
                "committer Release Test <release-test@example.com> 1700000001 +0000\n",
                _fi_data("feat: not on main"),
                "from :1\n",
                "M 100644 inline packages/a13n-logging/api.py\n",
                _fi_data("feat: not on main\n"),
                "reset refs/tags/release/a13n-logging-v0.1.1\nfrom :2\n",
                "commit refs/heads/main\n",
                "mark :3\n",
                "committer Release Test <release-test@example.com> 1700000002 +0000\n",
                _fi_data("fix: on main"),
                "from :1\n",
                "M 100644 inline packages/a13n-logging/api.py\n",
                _fi_data("fix: on main\n"),
                "reset refs/tags/release/a13n-logging-v0.1.2\nfrom :3\n",
            ]
        ),
    )
    environment = {**os.environ, "GITHUB_REPOSITORY": "owner/repo"}
    environment.pop("GITHUB_REF_NAME", None)
    result = _run_create_release(
        ["a13n-logging", "0.1.2", "Logging", "--dry-run"],
        cwd=root,
        env=environment,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "release%2Fa13n-logging-v0.1.0...release%2Fa13n-logging-v0.1.2" in result.stdout
    assert "on main" in result.stdout
    assert "not on main" not in result.stdout


@pytest.mark.parametrize(
    ("labels", "category"),
    [
        (("bug",), "Bug fixes"),
        (("enhancement",), "Features"),
        (("documentation",), "Documentation"),
        (("bug", "enhancement"), "Features"),
        (("chore", "breaking-change"), "Breaking changes"),
        (("skip-changelog", "breaking-change"), "Breaking changes"),
        (("chore",), None),
        (("skip-changelog", "bug"), None),
        (("help wanted",), "Other changes"),
    ],
)
def test_labels_classify_and_exclude_component_changes(labels, category):
    notes = render_release_notes(
        component="a13n-logging",
        version="0.1.1",
        repository="owner/repo",
        previous_tag="release/a13n-logging-v0.1.0",
        changes=[ReleaseChange("a" * 40, "An ordinary change (#42)", labels=labels)],
    )
    if category is None:
        assert "#42" not in notes
        assert "No component-scoped changelog entries" in notes
    else:
        assert f"### {category}" in notes
        assert "[#42]" in notes


def test_labels_override_title_classification():
    notes = render_release_notes(
        component="a13n-logging",
        version="0.1.1",
        repository="owner/repo",
        previous_tag="release/a13n-logging-v0.1.0",
        changes=[ReleaseChange("a" * 40, "feat: repair an existing behavior (#42)", labels=("bug",))],
    )
    assert "### Bug fixes" in notes
    assert "### Features" not in notes


def test_metadata_queries_are_only_for_relevant_pr_numbers_and_are_reused(monkeypatch):
    calls = []
    responses = iter(
        [
            {
                "title": "fix(api): retain errors",
                "labels": [{"name": "bug"}, {"name": "help wanted"}],
                "author": {"login": "pr-author"},
            },
            [
                {
                    "data": {
                        "repository": {
                            "pullRequest": {
                                "commits": {
                                    "nodes": [
                                        {
                                            "commit": {
                                                "id": "commit-id",
                                                "authors": {
                                                    "totalCount": 3,
                                                    "nodes": [
                                                        {"user": {"login": "coauthor"}},
                                                        {"user": {"login": "PR-author"}},
                                                        {"user": None},
                                                    ],
                                                },
                                            }
                                        },
                                    ]
                                }
                            }
                        }
                    }
                }
            ],
            [
                [
                    {"user": {"login": "reviewer"}, "state": "APPROVED"},
                    {"user": {"login": "reviewer"}, "state": "COMMENTED"},
                    {"user": {"login": "draft-reviewer"}, "state": "PENDING"},
                    {"user": None, "state": "DISMISSED"},
                ]
            ],
        ]
    )

    def run(command, **kwargs):
        calls.append(command)
        return subprocess.CompletedProcess(command, 0, stdout=json.dumps(next(responses)))

    monkeypatch.setattr("release_notes.subprocess.run", run)
    changes = [
        ReleaseChange("a" * 40, "fix: first (#42)"),
        ReleaseChange("b" * 40, "Merge pull request #42 from owner/topic"),
        ReleaseChange("c" * 40, "fix: direct commit"),
    ]
    enriched = load_pull_request_metadata(changes, "owner/repo")
    assert len(calls) == 3
    assert calls[0] == ["gh", "pr", "view", "42", "--repo", "owner/repo", "--json", "labels,title,author"]
    assert calls[1][:5] == ["gh", "api", "graphql", "--paginate", "--slurp"]
    assert calls[2] == ["gh", "api", "--paginate", "--slurp", "repos/owner/repo/pulls/42/reviews"]
    assert enriched[0].labels == enriched[1].labels == ("bug", "help wanted")
    assert enriched[0].title == enriched[1].title == "fix(api): retain errors"
    assert enriched[0].authors == enriched[1].authors == ("coauthor", "pr-author")
    assert enriched[0].reviewers == enriched[1].reviewers == ("reviewer",)
    assert enriched[2] == changes[2]
    assert changes[0].labels == ()


def test_release_notes_format_pr_titles_and_deduplicate_only_listed_contributors():
    notes = render_release_notes(
        component="a13n-logging",
        version="0.1.1",
        repository="owner/repo",
        previous_tag="release/a13n-logging-v0.1.0",
        releaser="Publisher",
        manual_notes="## Highlights\n\nCurated release notes.",
        changes=[
            ReleaseChange(
                "a" * 40,
                "fix: old merge subject (#42)",
                labels=("enhancement",),
                title="feat(api): preserve [titles] and <values>",
                authors=("Alice", "Bob"),
                reviewers=("alice", "Reviewer"),
            ),
            ReleaseChange("b" * 40, "fix: another PR (#43)", authors=("bob", "publisher"), reviewers=("reviewer",)),
            ReleaseChange("c" * 40, "chore: omitted PR (#44)", labels=("chore",), authors=("not-in-release",)),
        ],
    )
    assert notes.startswith("Release initiated by @Publisher.\n\n## Highlights")
    assert r"- **api**: preserve \[titles\] and \<values\> — by @Alice, @Bob; reviewed by @Reviewer" in notes
    assert "old merge subject" not in notes
    assert "reviewed by @alice" not in notes
    assert "not-in-release" not in notes
    assert notes.endswith("## Contributors\n\n@Alice @Bob @Publisher @Reviewer\n")
    assert "[#42](https://github.com/owner/repo/pull/42)" in notes
    assert "### Features" in notes


def test_metadata_paginates_commits_coauthors_and_reviewers(monkeypatch):
    calls = []
    responses = iter(
        [
            {"title": "feat: add a feature", "labels": [], "author": None},
            [
                {
                    "data": {
                        "repository": {
                            "pullRequest": {
                                "commits": {
                                    "nodes": [
                                        {
                                            "commit": {
                                                "id": "many-authors",
                                                "authors": {"totalCount": 2, "nodes": [{"user": {"login": "first"}}]},
                                            }
                                        },
                                    ]
                                }
                            }
                        }
                    }
                },
                {
                    "data": {
                        "repository": {
                            "pullRequest": {
                                "commits": {
                                    "nodes": [
                                        {
                                            "commit": {
                                                "id": "late-commit",
                                                "authors": {
                                                    "totalCount": 1,
                                                    "nodes": [{"user": {"login": "late-author"}}],
                                                },
                                            }
                                        },
                                    ]
                                }
                            }
                        }
                    }
                },
            ],
            [
                {"data": {"node": {"authors": {"nodes": [{"user": {"login": "first"}}]}}}},
                {"data": {"node": {"authors": {"nodes": [{"user": {"login": "late-coauthor"}}]}}}},
            ],
            [
                [{"user": {"login": "reviewer"}, "state": "APPROVED"}],
                [{"user": {"login": "late-reviewer"}, "state": "CHANGES_REQUESTED"}],
            ],
        ]
    )

    def run(command, **kwargs):
        calls.append(command)
        return subprocess.CompletedProcess(command, 0, stdout=json.dumps(next(responses)))

    monkeypatch.setattr("release_notes.subprocess.run", run)
    change = load_pull_request_metadata([ReleaseChange("a" * 40, "feat: feature (#42)")], "owner/repo")[0]
    assert change.authors == ("first", "late-author", "late-coauthor")
    assert change.reviewers == ("late-reviewer", "reviewer")
    assert "--paginate" in calls[1] and "--slurp" in calls[1]
    assert "after: $endCursor" in calls[1][6]
    assert calls[2][-2:] == ["-F", "id=many-authors"]
    assert "--paginate" in calls[2] and "after: $endCursor" in calls[2][6]
    assert "--paginate" in calls[3] and "--slurp" in calls[3]


@pytest.mark.parametrize("failed_query", [0, 1, 2])
@pytest.mark.parametrize("malformed_json", [False, True])
def test_metadata_failures_never_silently_drop_contributors(monkeypatch, failed_query, malformed_json):
    responses = [
        {"title": "fix: repair", "labels": [], "author": {"login": "author"}},
        [{"data": {"repository": {"pullRequest": {"commits": {"nodes": []}}}}}],
        [],
    ]
    calls = []

    def run(command, **kwargs):
        index = len(calls)
        calls.append(command)
        if index == failed_query:
            if malformed_json:
                return subprocess.CompletedProcess(command, 0, stdout="invalid JSON")
            raise subprocess.CalledProcessError(1, command)
        return subprocess.CompletedProcess(command, 0, stdout=json.dumps(responses[index]))

    monkeypatch.setattr("release_notes.subprocess.run", run)
    with pytest.raises(ValueError, match="Cannot read metadata for PR #42"):
        load_pull_request_metadata([ReleaseChange("a" * 40, "fix: repair (#42)")], "owner/repo")
    assert len(calls) == failed_query + 1


def _github_calls(root: Path) -> list[list[str]]:
    return [json.loads(line) for line in (root / "gh-calls").read_text().splitlines()]


@pytest.fixture(scope="module")
def _metadata_cli_template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    repo = tmp_path_factory.mktemp("release-cli-metadata-template") / "repo"
    repo.mkdir()
    return _fast_import_repo(
        repo,
        "".join(
            [
                "commit refs/heads/main\n",
                "mark :1\n",
                "committer Release Test <release-test@example.com> 1700000000 +0000\n",
                _fi_data("initial repository"),
                "M 100644 inline README.md\n",
                _fi_data("initial repository\n"),
                "reset refs/tags/release/a13n-logging-v0.1.0\nfrom :1\n",
                "commit refs/heads/main\n",
                "mark :2\n",
                "committer Release Test <release-test@example.com> 1700000001 +0000\n",
                _fi_data("feat: repair existing behavior (#42)"),
                "from :1\n",
                "M 100644 inline packages/a13n-logging/api.py\n",
                _fi_data("feat: repair existing behavior (#42)\n"),
                "commit refs/heads/main\n",
                "mark :3\n",
                "committer Release Test <release-test@example.com> 1700000002 +0000\n",
                _fi_data("feat: unrelated UI change (#99)"),
                "from :2\n",
                "M 100644 inline packages/a13n-harness-ui/api.py\n",
                _fi_data("feat: unrelated UI change (#99)\n"),
                "reset refs/tags/release/a13n-logging-v0.1.1\nfrom :3\n",
            ]
        ),
    )


@pytest.mark.parametrize("dry_run", [False, True])
def test_release_cli_reads_metadata_before_rendering_and_dry_run_never_publishes(
    tmp_path: Path, _metadata_cli_template: Path, dry_run
):
    root = tmp_path / "repo"
    shutil.copytree(_metadata_cli_template, root)
    environment = {
        **os.environ,
        "GITHUB_REPOSITORY": "owner/repo",
        "GITHUB_REF_NAME": "release/a13n-logging-v0.1.1",
    }
    args = ["a13n-logging", "0.1.1", "Logging"]
    if dry_run:
        args.append("--dry-run")
    result = _run_create_release(args, cwd=root, env=environment, check=True, fake_gh=True)
    calls = _github_calls(root)
    if not dry_run:
        assert calls.pop(0) == [
            "release",
            "view",
            "release/a13n-logging-v0.1.1",
            "--repo",
            "owner/repo",
            "--json",
            "tagName",
        ]
    assert calls[0][:5] == ["pr", "view", "42", "--repo", "owner/repo"]
    assert len(calls) == (3 if dry_run else 4)
    assert (root / "published-notes").exists() is not dry_run
    notes = result.stdout if dry_run else (root / "published-notes").read_text()
    assert "### Bug fixes" in notes
    assert "### Features" not in notes
    assert "#99" not in notes
    assert "**api**: retain release behavior — by @coauthor, @pr-author; reviewed by @reviewer" in notes
    assert "## Contributors\n\n@coauthor @pr-author @reviewer" in notes
    if not dry_run:
        assert calls[-1][:3] == ["release", "create", "release/a13n-logging-v0.1.1"]
        assert calls[-1][-2:] == ["--notes-file", "-"]


@pytest.fixture(scope="module")
def _release_cli_templates(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    templates: dict[str, Path] = {}
    root_dir = tmp_path_factory.mktemp("release-cli-templates")
    for version in ("0.5.1", "0.6.0-rc.1"):
        repo = root_dir / version
        repo.mkdir()
        tag = release_tag("a13n-harness", version)
        _fast_import_repo(
            repo,
            "".join(
                [
                    "commit refs/heads/main\n",
                    "mark :1\n",
                    "committer Release Test <release-test@example.com> 1700000000 +0000\n",
                    _fi_data("initial repository"),
                    "M 100644 inline README.md\n",
                    _fi_data("initial repository\n"),
                    "reset refs/tags/release/a13n-harness-v0.5.0\nfrom :1\n",
                    "commit refs/heads/main\n",
                    "mark :2\n",
                    "committer Release Test <release-test@example.com> 1700000001 +0000\n",
                    _fi_data("fix: retain release behavior (#42)"),
                    "from :1\n",
                    "M 100644 inline packages/a13n-harness/api.py\n",
                    _fi_data("fix: retain release behavior (#42)\n"),
                    f"reset refs/tags/{tag}\nfrom :2\n",
                ]
            ),
        )
        templates[version] = repo
    return templates


@pytest.fixture(params=["0.5.1", "0.6.0-rc.1"])
def release_cli(tmp_path, _release_cli_templates, request):
    version = request.param
    root = tmp_path / "repo"
    shutil.copytree(_release_cli_templates[version], root)
    tag = release_tag("a13n-harness", version)
    environment = {
        **os.environ,
        "GITHUB_REPOSITORY": "owner/repo",
        "GITHUB_REF_NAME": tag,
        "GITHUB_ACTOR": "tag-pusher",
        "GITHUB_TRIGGERING_ACTOR": "tag-pusher",
        "GH_LOOKUP_ERROR": "",
        "GH_CREATE_ERROR": "",
        "GH_REVIEW_ERROR": "",
    }
    args = ["a13n-harness", version, f"Harness {version}"]
    return root, environment, args


def test_release_cli_retry_preserves_existing_release_and_dry_run_still_previews(release_cli):
    root, environment, args = release_cli
    asset = root / "package.whl"
    asset.write_bytes(b"wheel")
    args.append(str(asset))
    first = _run_create_release(args, cwd=root, env=environment, check=True, fake_gh=True)
    assert "Generating release notes" in first.stdout
    notes = (root / "published-notes").read_text()
    assert "### Bug fixes" in notes
    assert notes.startswith("Release initiated by @tag-pusher.\n\n")
    assert notes.endswith("## Contributors\n\n@coauthor @pr-author @reviewer @tag-pusher\n")

    environment["GITHUB_TRIGGERING_ACTOR"] = "rerun-initiator"
    asset.unlink()
    retry = _run_create_release(args, cwd=root, env=environment, check=True, fake_gh=True)
    assert "already exists; leaving its notes and assets unchanged" in retry.stdout
    assert (root / "published-notes").read_text() == notes
    calls = _github_calls(root)
    tag = environment["GITHUB_REF_NAME"]
    assert calls[-1] == ["release", "view", tag, "--repo", "owner/repo", "--json", "tagName"]
    assert len(calls) == 6  # Initial lookup, three metadata queries, create, retry lookup.

    preview = _run_create_release([*args[:-1], "--dry-run"], cwd=root, env=environment, check=True, fake_gh=True)
    assert preview.stdout == notes
    assert (root / "published-notes").read_text() == notes
    assert _github_calls(root) == [*calls, *calls[1:4]]


def test_release_cli_metadata_failure_never_publishes_partial_notes(release_cli):
    root, environment, args = release_cli
    environment["GH_REVIEW_ERROR"] = "HTTP 403: Forbidden"
    result = _run_create_release(args, cwd=root, env=environment, check=False, fake_gh=True)
    assert result.returncode != 0
    assert "Cannot read metadata for PR #42" in result.stderr
    assert not (root / "published-notes").exists()
    assert _github_calls(root)[-1] == ["api", "--paginate", "--slurp", "repos/owner/repo/pulls/42/reviews"]


@pytest.mark.parametrize("error", ["HTTP 401: Bad credentials", "HTTP 403: Forbidden", "HTTP 500: Server error"])
def test_release_cli_lookup_errors_do_not_create_or_skip_a_release(release_cli, error):
    root, environment, args = release_cli
    environment["GH_LOOKUP_ERROR"] = error
    result = _run_create_release(args, cwd=root, env=environment, check=False, fake_gh=True)
    assert result.returncode != 0
    assert "Cannot read GitHub Release" in result.stderr
    assert error in result.stderr
    assert len(_github_calls(root)) == 1
    assert not (root / "published-notes").exists()


def test_release_cli_still_reports_creation_failures(release_cli):
    root, environment, args = release_cli
    environment["GH_CREATE_ERROR"] = "upload failed"
    result = _run_create_release(args, cwd=root, env=environment, check=False, fake_gh=True)
    assert result.returncode == 1
    assert "upload failed" in result.stderr
    assert not (root / "published-notes").exists()


def test_release_cli_validates_tag_before_skipping_an_existing_release(release_cli):
    root, environment, args = release_cli
    (root / "published-notes").write_text("Existing release notes")
    environment["GITHUB_REF_NAME"] = "release/a13n-harness-v9.9.9"
    result = _run_create_release(args, cwd=root, env=environment, check=False, fake_gh=True)
    assert result.returncode != 0
    assert "Expected release tag" in result.stderr
    assert not (root / "gh-calls").exists()


def test_service_exports_do_not_enter_envd_release_notes(_history_repo):
    root, refs = _history_repo
    base = refs["refs/heads/main"]
    change = refs["refs/heads/service-export"]
    assert collect_release_changes(root, "a13n-envd", base, change) == []
    assert [item.commit for item in collect_release_changes(root, "a13n-service", base, change)] == [change]


@pytest.mark.parametrize(("component", "path"), _IGNORED_PATH_CASES)
def test_ignores_non_product_paths_even_with_breaking_title(
    request: pytest.FixtureRequest, _component_path_results, component, path
):
    assert _component_path_results[request.node.nodeid] == []


def test_shared_only_is_channel_local_and_ignores_primary_test_files(_history_repo):
    root, refs = _history_repo
    base = refs["refs/heads/main"]
    docs = refs["refs/heads/shared-only"]
    for component, expected in (
        ("a13n-harness-ui", [("fix(ui): retain events", True)]),
        ("a13n-service", [("docs: document providers", True), ("fix(ui): retain events", False)]),
        ("a13n-harness", [("docs: document providers", True)]),
        ("a13n-envd", []),
        ("a13n-logging", []),
    ):
        changes = collect_release_changes(root, component, base, docs)
        assert [(item.subject, item.shared_only) for item in changes] == expected


def test_rename_to_an_excluded_path_keeps_the_runtime_removal(_history_repo):
    root, refs = _history_repo
    [item] = collect_release_changes(
        root, "a13n-logging", refs["refs/heads/rename-excl-base"], refs["refs/heads/rename-excl-head"]
    )
    assert item.subject == "refactor!: remove API"
    assert not item.shared_only


@pytest.mark.parametrize(
    ("subject", "body", "title", "labels", "shared_only", "section", "summary"),
    [
        (
            "fix: old (#42)",
            "",
            "feat(A13N-Harness-UI)!: Require ACP",
            ("skip-changelog",),
            False,
            "Breaking changes",
            "Require ACP",
        ),
        (
            "fix(a13n-stream-protocol)!: old (#42)",
            "",
            "fix(a13n-stream-protocol)!: Adopt v2",
            ("chore", "bug"),
            True,
            "Breaking changes",
            "**stream-protocol**: Adopt v2",
        ),
        (
            "Merge pull request #42 from owner/topic",
            "fix(service)!: Old wording\n\nDetails",
            "fix(service): Restore v2",
            ("bug",),
            True,
            "Shared changes",
            "**service**: Restore v2",
        ),
        (
            "Merge pull request #42 from owner/topic",
            "fix(WebUI)!: Replace API\n\nDetails",
            None,
            ("skip-changelog",),
            True,
            "Breaking changes",
            "**WebUI**: Replace API",
        ),
        (
            "fix: old (#42)",
            "BREAKING-CHANGE: migrate",
            "fix(a13n-harness-ui): update e2e",
            ("enhancement", "skip-changelog"),
            False,
            "Breaking changes",
            "update e2e",
        ),
        (
            "fix: old (#42)",
            "",
            "perf(ui): keep ACP fast",
            ("enhancement",),
            False,
            "Performance",
            "**ui**: keep ACP fast",
        ),
        ("fix: old (#42)", "", "perf: keep ACP fast", ("enhancement", "bug"), False, "Features", "keep ACP fast"),
        (
            "fix: old (#42)",
            "",
            "perf: keep ACP fast",
            ("enhancement", "documentation"),
            False,
            "Features",
            "keep ACP fast",
        ),
        ("fix: old (#42)", "", "perf: keep ACP fast", ("documentation",), False, "Documentation", "keep ACP fast"),
        ("fix: old (#42)", "", "fix(acp): Keep ACP fast", ("bug",), True, "Shared changes", "**acp**: Keep ACP fast"),
        ("fix: old (#42)", "", "fix(ui): preserve behavior", ("skip-changelog",), True, None, None),
        ("fix: old (#42)", "", "fix(ui): preserve behavior", ("chore",), True, None, None),
        ("fix: old (#42)", "", "security: Keep [details]", (), False, "Other changes", r"security: Keep \[details\]"),
        (
            "fix: old (#42)",
            "",
            "fix(scope_name): Keep [details]",
            (),
            False,
            "Bug fixes",
            r"**scope\_name**: Keep \[details\]",
        ),
        (
            "fix: old (#42)",
            "",
            "fix(<scope>): Keep behavior",
            (),
            False,
            "Bug fixes",
            r"**\<scope\>**: Keep behavior",
        ),
    ],
)
def test_classifies_before_rendering_live_pr_titles(subject, body, title, labels, shared_only, section, summary):
    notes = render_release_notes(
        component="a13n-harness-ui",
        version="1.0.1",
        repository="owner/repo",
        previous_tag="release/a13n-harness-ui-v1.0.0",
        changes=[ReleaseChange("a" * 40, subject, body, labels, title, shared_only=shared_only)],
    )
    if section is None:
        assert "No component-scoped changelog entries" in notes
        assert "[#42]" not in notes
    else:
        assert f"### {section}\n\n- {summary} ([#42]" in notes


def test_dependency_delta_reads_tagged_blobs_and_only_the_current_channel(_history_repo):
    root, refs = _history_repo
    component = "a13n-harness-ui"
    legacy = refs["refs/heads/dep-tagged-legacy"]
    current = refs["refs/heads/dep-tagged-current"]
    assert collect_dependency_changes(
        root, component, "release/a13n-harness-ui-v1.0.0", "release/a13n-harness-ui-v1.0.1"
    ) == [
        DependencyChange("a", ">=1.0.0,<2.0.0", None),
        DependencyChange("c", None, "==1.0.0"),
        DependencyChange("z", "==1.0.0", "==1.1.0"),
    ]
    assert collect_dependency_changes(root, "a13n-service", legacy, current) == []
    assert collect_dependency_changes(root, "a13n-envd", legacy, current) == []


def test_dependency_delta_accepts_legacy_tables_at_both_tags(_history_repo):
    root, refs = _history_repo
    assert collect_dependency_changes(
        root, "a13n-service", refs["refs/heads/dep-legacy-base"], refs["refs/heads/dep-legacy-current"]
    ) == [DependencyChange("a", "==1.0.0", "==1.1.0")]


def test_dependency_delta_ignores_other_tables_and_formatting(_history_repo):
    root, refs = _history_repo
    assert (
        collect_dependency_changes(
            root, "a13n-service", refs["refs/heads/dep-fmt-base"], refs["refs/heads/dep-fmt-current"]
        )
        == []
    )


@pytest.mark.parametrize("malformed", ["[a13n-service\n", "a13n-service = 42\n", "[a13n-service]\na = 42\n"])
def test_dependency_delta_reports_malformed_tagged_data(_history_repo, malformed):
    root, refs = _history_repo
    ref_index = {"[a13n-service\n": 0, "a13n-service = 42\n": 1, "[a13n-service]\na = 42\n": 2}[malformed]
    current = refs[f"refs/heads/dep-malformed-{ref_index}"]
    with pytest.raises(ValueError, match=r"release-dependencies\.toml"):
        collect_dependency_changes(root, "a13n-service", f"{current}^", current)


def test_dependency_only_preview_uses_release_comparison_base(tmp_path: Path):
    stream = [
        "commit refs/heads/main\n",
        "mark :1\n",
        "committer Release Test <release-test@example.com> 1700000000 +0000\n",
        _fi_data("initial repository"),
        "M 100644 inline README.md\n",
        _fi_data("initial repository\n"),
    ]
    parent = 1
    for idx, (version, requirement) in enumerate(
        (
            ("1.0.0", "1.0.0"),
            ("1.1.0-rc.1", "1.1.0rc1"),
            ("1.1.0-rc.2", "1.1.0rc2"),
            ("1.1.0", "1.1.0"),
        ),
        start=2,
    ):
        stream.extend(
            [
                "commit refs/heads/main\n",
                f"mark :{idx}\n",
                f"committer Release Test <release-test@example.com> {1700000000 + idx} +0000\n",
                _fi_data("chore(release): update dependency declarations"),
                f"from :{parent}\n",
                "M 100644 inline release-dependencies.toml\n",
                _fi_data(f'[a13n-service]\na13n-harness = "=={requirement}"\n'),
                f"reset refs/tags/release/a13n-service-v{version}\nfrom :{idx}\n",
            ]
        )
        parent = idx
    root = _fast_import_repo(tmp_path, "".join(stream))
    for version, before, after in (("1.1.0-rc.2", "1.1.0rc1", "1.1.0rc2"), ("1.1.0", "1.0.0", "1.1.0")):
        preview = _run_create_release(
            ["a13n-service", version, "Service", "--dry-run"],
            cwd=root,
            env={**os.environ, "GITHUB_REPOSITORY": "owner/repo"},
            check=True,
        )
        assert f"### Dependencies\n\n- `a13n-harness`: `=={before}` → `=={after}`" in preview.stdout
        assert "No component-scoped changelog entries" not in preview.stdout


def test_cli_scopes_generated_notes_to_previous_channel_tag(_cli_scopes_process) -> None:
    assert _cli_scopes_process is not None
    process, work, arguments_file, environment = _cli_scopes_process
    stdout, stderr = process.communicate(timeout=30)
    assert process.returncode == 0, stderr
    assert "Prepending curated notes from" in stdout
    assert "release/a13n-logging-v0.0.0...release/a13n-logging-v0.0.1" in stdout
    arguments = arguments_file.read_text(encoding="utf-8").splitlines()
    assert arguments[-2:] == ["--notes-file", "-"]
    assert "--generate-notes" not in arguments
    notes = (work / "gh-notes").read_text(encoding="utf-8")
    assert notes.startswith("Release initiated by @tag-pusher.\n\nCurated Logging release notes.\n")
    assert notes.endswith("## Contributors\n\n@tag-pusher\n")
    assert "rerun-initiator" not in notes
    assert "release%2Fa13n-logging-v0.0.0...release%2Fa13n-logging-v0.0.1" in notes
    assert "release/a13n-envd-v9.9.9" not in notes

    arguments_file.unlink()
    preview = _run_create_release(
        ["a13n-logging", "0.0.1", "Logging", "--dry-run"],
        cwd=work,
        env=environment,
        check=False,
    )
    assert preview.returncode == 0, preview.stderr
    assert preview.stdout == notes
    assert not arguments_file.exists()
