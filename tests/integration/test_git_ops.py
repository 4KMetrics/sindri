"""Integration tests for git subprocess wrappers — use real git in tmp repos."""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from sindri.core.git_ops import (
    GitError,
    branch_exists,
    commit_all_with_message,
    create_branch,
    current_branch,
    delete_branch,
    is_working_tree_clean,
    reset_hard_to_head,
)


class TestCurrentBranch:
    def test_returns_main(self, tmp_git_repo: Path) -> None:
        assert current_branch() == "main"

    def test_returns_feature_branch(self, tmp_git_repo: Path) -> None:
        subprocess.run(["git", "checkout", "-b", "feature/test"], check=True, cwd=tmp_git_repo, capture_output=True)
        assert current_branch() == "feature/test"


class TestIsWorkingTreeClean:
    def test_clean_after_init(self, tmp_git_repo: Path) -> None:
        assert is_working_tree_clean() is True

    def test_dirty_with_unstaged(self, tmp_git_repo: Path) -> None:
        (tmp_git_repo / "new.txt").write_text("hi")
        assert is_working_tree_clean() is False

    def test_dirty_with_modified_tracked(self, tmp_git_repo: Path) -> None:
        (tmp_git_repo / "README.md").write_text("# modified\n")
        assert is_working_tree_clean() is False


class TestCreateBranch:
    def test_creates_and_checks_out(self, tmp_git_repo: Path) -> None:
        create_branch("sindri/test-goal")
        assert current_branch() == "sindri/test-goal"

    def test_fails_if_name_exists(self, tmp_git_repo: Path) -> None:
        create_branch("sindri/first")
        with pytest.raises(GitError):
            create_branch("sindri/first")


class TestCommitAllWithMessage:
    def test_commits_staged_changes(self, tmp_git_repo: Path) -> None:
        (tmp_git_repo / "new.txt").write_text("content\n")
        sha = commit_all_with_message("kept: test change")
        assert len(sha) >= 7
        out = subprocess.run(
            ["git", "log", "-1", "--format=%s"], check=True, capture_output=True, text=True, cwd=tmp_git_repo,
        ).stdout.strip()
        assert out == "kept: test change"

    def test_raises_if_nothing_to_commit(self, tmp_git_repo: Path) -> None:
        with pytest.raises(GitError):
            commit_all_with_message("empty commit")


class TestResetHardToHead:
    def test_clears_uncommitted_changes(self, tmp_git_repo: Path) -> None:
        (tmp_git_repo / "README.md").write_text("# modified\n")
        (tmp_git_repo / "new.txt").write_text("untracked\n")
        assert is_working_tree_clean() is False
        reset_hard_to_head()
        assert (tmp_git_repo / "README.md").read_text() == "# test\n"
        # A reverted experiment's NEW files must go too — otherwise the next
        # experiment is measured with them and `git add -A` commits them.
        assert not (tmp_git_repo / "new.txt").exists()
        assert is_working_tree_clean() is True

    def test_removes_untracked_directories(self, tmp_git_repo: Path) -> None:
        (tmp_git_repo / "pkg" / "sub").mkdir(parents=True)
        (tmp_git_repo / "pkg" / "sub" / "mod.py").write_text("x = 1\n")
        reset_hard_to_head()
        assert not (tmp_git_repo / "pkg").exists()

    def test_keeps_gitignored_files(self, tmp_git_repo: Path) -> None:
        (tmp_git_repo / ".gitignore").write_text("node_modules/\n")
        subprocess.run(["git", "add", ".gitignore"], check=True, cwd=tmp_git_repo)
        subprocess.run(["git", "commit", "-qm", "ignore"], check=True, cwd=tmp_git_repo)
        (tmp_git_repo / "node_modules").mkdir()
        (tmp_git_repo / "node_modules" / "dep.js").write_text("1\n")
        reset_hard_to_head()
        assert (tmp_git_repo / "node_modules" / "dep.js").exists(), "dependency dirs must survive"

    def test_never_removes_run_state_even_when_not_gitignored(self, tmp_git_repo: Path) -> None:
        state = tmp_git_repo / ".sindri" / "current"
        state.mkdir(parents=True)
        (state / "sindri.md").write_text("state\n")
        reset_hard_to_head()
        assert (state / "sindri.md").exists(), "the run's own state must never be cleaned"


class TestDeleteBranch:
    def test_deletes_after_switch(self, tmp_git_repo: Path) -> None:
        create_branch("sindri/temp")
        subprocess.run(["git", "checkout", "main"], check=True, cwd=tmp_git_repo, capture_output=True)
        delete_branch("sindri/temp", force=True)
        branches = subprocess.run(
            ["git", "branch", "--format=%(refname:short)"],
            check=True, capture_output=True, text=True, cwd=tmp_git_repo,
        ).stdout.strip().splitlines()
        assert "sindri/temp" not in branches

    def test_cannot_delete_current_branch(self, tmp_git_repo: Path) -> None:
        create_branch("sindri/current-feature")
        with pytest.raises(GitError):
            delete_branch("sindri/current-feature", force=True)


class TestBranchExists:
    def test_main_exists(self, tmp_git_repo: Path) -> None:
        assert branch_exists("main") is True

    def test_nonexistent_returns_false(self, tmp_git_repo: Path) -> None:
        assert branch_exists("sindri/definitely-not-there") is False

    def test_after_create(self, tmp_git_repo: Path) -> None:
        assert branch_exists("sindri/fresh") is False
        create_branch("sindri/fresh")
        assert branch_exists("sindri/fresh") is True
