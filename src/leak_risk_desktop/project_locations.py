"""Per-user project import location; never stored in project calculation data."""
from __future__ import annotations

import os
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QStandardPaths

from .visual_theme import settings


IMPORT_ROOT_KEY = 'projects/import_root'


@dataclass(frozen=True)
class ImportRootResolution:
    path: Path
    notice: str | None = None


def _documents_root() -> Path:
    value = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
    base = Path(value) if value else Path.home() / 'Documents'
    return base / '井站风险评价项目'


def _is_within(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
        return True
    except (OSError, ValueError):
        return False


def _directory_problem(path: Path) -> str | None:
    try:
        if not path.exists():
            return '目录不存在'
        if not path.is_dir():
            return '该路径不是文件夹'
        if not os.access(path, os.R_OK | os.W_OK | os.X_OK):
            return '目录不可访问或不可写'
        # os.access() may report a Windows ACL-protected directory as writable.
        # Import needs real create permission, so verify it without retaining data.
        flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, 'O_TEMPORARY', 0)
        for _ in range(3):
            probe = path / ('.wellstation-write-test-' + uuid4().hex)
            try:
                fd = os.open(probe, flags, 0o600)
            except FileExistsError:
                continue
            os.close(fd)
            if not hasattr(os, 'O_TEMPORARY'):
                probe.unlink()
            return None
        return '目录写入检查文件重名，请重试'
    except OSError as exc:
        return f'目录不可访问：{exc}'


def _fallback_candidates(current_project=None):
    project = Path(current_project).expanduser().resolve() if current_project else None
    if project is not None:
        yield project.parent
    yield _documents_root().resolve()
    yield (Path.home() / '井站风险评价项目').resolve()


def _usable_fallback(current_project=None) -> Path:
    executable_dir = Path(sys.executable).resolve().parent
    temp_dir = Path(tempfile.gettempdir()).resolve()
    problems = []
    for candidate in dict.fromkeys(_fallback_candidates(current_project)):
        if getattr(sys, 'frozen', False) and _is_within(candidate, executable_dir):
            problems.append(f'{candidate} 位于程序目录')
            continue
        if _is_within(candidate, temp_dir):
            problems.append(f'{candidate} 位于临时目录')
            continue
        try:
            candidate.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            problems.append(f'{candidate} 无法创建：{exc}')
            continue
        problem = _directory_problem(candidate)
        if problem is None:
            return candidate
        problems.append(f'{candidate}：{problem}')
    raise OSError('没有可用的项目工作目录：' + '；'.join(problems))


def resolve_import_root(current_project=None) -> ImportRootResolution:
    store = settings()
    saved = str(store.value(IMPORT_ROOT_KEY, '') or '').strip()
    if saved:
        saved_root = Path(saved).expanduser().resolve()
        problem = _directory_problem(saved_root)
        if problem is None:
            return ImportRootResolution(saved_root)
        fallback = _usable_fallback(current_project)
        write_import_root(fallback)
        return ImportRootResolution(
            fallback,
            f'原导入位置不可用（{saved_root}：{problem}），已回退到可用项目工作目录。',
        )
    root = _usable_fallback(current_project)
    write_import_root(root)
    return ImportRootResolution(root)


def read_import_root(current_project=None) -> Path:
    return resolve_import_root(current_project).path


def write_import_root(path) -> Path:
    root = Path(path).expanduser().resolve()
    store = settings();store.setValue(IMPORT_ROOT_KEY, str(root));store.sync()
    if store.status().name != 'NoError':
        raise OSError('无法保存项目工作目录用户设置。')
    return root
