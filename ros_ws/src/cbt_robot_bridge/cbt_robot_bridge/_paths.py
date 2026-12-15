"""Helpers for locating the repository root and default data/asset paths."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def find_repo_root() -> Path:
    """Locate the cbt-persona-robot repository root containing server/ and llm_core/."""
    env_root = os.environ.get("CBT_REPO_DIR", "").strip()
    if env_root:
        candidate = Path(env_root).expanduser().resolve()
        if (candidate / "server").is_dir() and (candidate / "llm_core").is_dir():
            return candidate

    search_bases = [Path(__file__).resolve(), Path.cwd().resolve()]
    for base in search_bases:
        for candidate in (base, *base.parents):
            if (candidate / "server").is_dir() and (candidate / "llm_core").is_dir():
                return candidate

    return Path.cwd().resolve()


def ensure_repo_on_sys_path() -> Path:
    """Add the repository root and llm_core/ to sys.path if not already present."""
    repo_root = find_repo_root()
    for path_str in (str(repo_root), str(repo_root / "llm_core")):
        if path_str not in sys.path:
            sys.path.insert(0, path_str)
    return repo_root


def default_data_dir(repo_root: Path | None = None) -> Path:
    """Return the external data directory (outside the repository)."""
    env_data = os.environ.get("CBT_DATA_DIR", "").strip()
    if env_data:
        return Path(env_data).expanduser().resolve()
    root = repo_root or find_repo_root()
    return root.parent / "cbt-data"


def default_assets_dir(repo_root: Path | None = None) -> Path:
    """Return the avatar assets directory inside the repository."""
    root = repo_root or find_repo_root()
    return root / "assets" / "avatars"


def default_test_data_dir(repo_root: Path | None = None) -> Path:
    """The pipeline's test data folder (cbt_pipeline.launch.py): <repo>/ros_ws/test_data, git-ignored.

    CBT_ROS_TEST_DATA_DIR replaces it. Never the study's data folder (default_data_dir)."""
    env_dir = os.environ.get("CBT_ROS_TEST_DATA_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    root = repo_root or find_repo_root()
    return root / "ros_ws" / "test_data"


def real_data_dirs(repo_root: Path | None = None) -> list[Path]:
    """The folders that hold participants' data: the pipeline refuses to write there."""
    root = repo_root or find_repo_root()
    return [default_data_dir(root), root.parent / "cbt-data"]


def pipeline_data_dir(value: str, allow_real: bool = False, repo_root: Path | None = None) -> Path:
    """The data folder of a pipeline node: the parameter, or the test folder; the real one is refused."""
    from cbt_robot_bridge.pipeline_logic import resolve_data_dir

    root = repo_root or find_repo_root()
    return resolve_data_dir(value, default_test_data_dir(root), real_data_dirs(root), allow_real)
