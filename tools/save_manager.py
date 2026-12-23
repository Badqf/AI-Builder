"""Provenance-backed save library for AI-Builder.

Only folders carrying our own marker file are recognised.  User-built worlds
are never listed, renamed, deleted or opened by this module.  Mutations run
under a process-wide lock and check for reparse points before touching disk.
"""
from __future__ import annotations

import copy
import json
import os
import re
import shutil
import stat
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

ORIGIN_FILENAME = ".ai-builder.json"
ORIGIN_KIND = "ai-builder-save"
ORIGIN_SCHEMA = 1
MAX_NAME_CHARS = 64
MAX_MARKER_BYTES = 2 * 1024 * 1024
SAVE_ID_RE = re.compile(r"^[0-9a-f]{12}$")
_MUTATION_LOCK = threading.RLock()


class SaveError(Exception):
    """A user-facing save library error with an HTTP status and stable code."""

    def __init__(self, message: str, status: int = 400, code: str = "bad_request") -> None:
        super().__init__(message)
        self.status = status
        self.code = code


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _is_reparse(path: Path) -> bool:
    try:
        st = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    attributes = getattr(st, "st_file_attributes", 0)
    return bool(attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


def _child_dir(builds_dir: Path, name: Any) -> Path:
    if not isinstance(name, str) or not name or name in {".", ".."} or Path(name).name != name:
        raise SaveError("存档名称无效。", 400, "invalid_name")
    if "/" in name or "\\" in name or "\x00" in name:
        raise SaveError("存档名称无效。", 400, "invalid_name")
    return builds_dir / name


def validate_name(name: Any) -> str:
    """Validate a human-facing save name that is also a safe Windows folder name."""
    if not isinstance(name, str):
        raise SaveError("存档名应为文字。", 400, "invalid_name")
    clean = name.strip()
    if not clean:
        raise SaveError("请给存档写一个名字。", 400, "invalid_name")
    if len(clean) > MAX_NAME_CHARS:
        raise SaveError(f"存档名最多 {MAX_NAME_CHARS} 个字符，请缩短一些。", 400, "invalid_name")
    if clean.startswith(".") or clean.endswith((".", " ")):
        raise SaveError("存档名不能以点号开头，也不能以点号或空格结尾。", 400, "invalid_name")
    if any(ch in clean for ch in '<>:"/\\|?*') or any(ord(ch) < 32 for ch in clean):
        raise SaveError('存档名不能包含 \\ / : * ? " < > | 或控制字符。', 400, "invalid_name")
    if re.match(r"^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(\..*)?$", clean, re.IGNORECASE):
        raise SaveError("这个名称被 Windows 保留，请换一个名字。", 400, "invalid_name")
    return clean


def _read_marker(save_dir: Path) -> dict[str, Any] | None:
    if _is_reparse(save_dir):
        return None
    marker_path = save_dir / ORIGIN_FILENAME
    if _is_reparse(marker_path) or not marker_path.is_file():
        return None
    try:
        if marker_path.stat().st_size > MAX_MARKER_BYTES:
            return None
        data = json.loads(marker_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict) or data.get("schema") != ORIGIN_SCHEMA or data.get("kind") != ORIGIN_KIND:
        return None
    if not isinstance(data.get("save_id"), str) or not SAVE_ID_RE.fullmatch(data["save_id"]):
        return None
    return data


def _atomic_write_text(path: Path, text: str) -> None:
    temp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with open(temp, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    finally:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass


def _write_marker(save_dir: Path, marker: dict[str, Any]) -> None:
    _atomic_write_text(save_dir / ORIGIN_FILENAME, json.dumps(marker, ensure_ascii=False, indent=2) + "\n")


def _artifact_url(jobs_dir: Path, build_job: Any, filename: str) -> str | None:
    if not isinstance(build_job, str) or not SAVE_ID_RE.fullmatch(build_job):
        return None
    path = jobs_dir / build_job / filename
    if not path.is_file() or _is_reparse(path):
        return None
    return f"/api/saves/{build_job}/{filename}"


def _snapshot_parts(marker: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]] | None:
    snapshot = marker.get("snapshot")
    if not isinstance(snapshot, dict):
        return None
    card, design = snapshot.get("card"), snapshot.get("design")
    if not isinstance(card, dict) or not isinstance(design, dict):
        return None
    return card, design


def _public_info(name: str, marker: dict[str, Any], jobs_dir: Path) -> dict[str, Any]:
    original_name = marker.get("original_name")
    return {
        "name": name,
        "title": str(marker.get("title") or name),
        "summary": str(marker.get("summary") or ""),
        "style_label": str(marker.get("style_label") or ""),
        "roof_style": str(marker.get("roof_style") or ""),
        "scale_label": str(marker.get("scale_label") or ""),
        "palette_direction": str(marker.get("palette_direction") or ""),
        "blocks_total": int(marker.get("blocks_total") or 0),
        "materials_count": int(marker.get("materials_count") or 0),
        "written_at": str(marker.get("written_at") or marker.get("added_at") or ""),
        "original_name": str(original_name or name),
        "renamed": isinstance(original_name, str) and original_name != name,
        "build_job": str(marker.get("build_job") or ""),
        "requires_mods": [str(item) for item in (marker.get("requires_mods") or [])],
        "has_snapshot": _snapshot_parts(marker) is not None,
        "preview_url": _artifact_url(jobs_dir, marker.get("build_job"), "preview.png"),
        "showcase_url": _artifact_url(jobs_dir, marker.get("build_job"), "showcase.png"),
    }


def _owned_save(builds_dir: Path, name: Any) -> tuple[Path, dict[str, Any]]:
    target = _child_dir(builds_dir, name)
    if _is_reparse(target) or not target.is_dir():
        raise SaveError("找不到这个工坊存档，它可能已被改名或删除。", 404, "not_found")
    marker = _read_marker(target)
    if marker is None:
        raise SaveError("只能管理 AI-Builder 工坊生成的存档；这个文件夹没有工坊标记，不会被改动。", 404, "not_owned")
    return target, marker


def stamp_save(
    world_dir: Path,
    *,
    build_job: str,
    plan_id: str | None = None,
    card: dict[str, Any],
    design: dict[str, Any],
    stats: dict[str, Any],
    report: dict[str, Any],
    save_id: str | None = None,
) -> dict[str, Any]:
    """Attach provenance and an editable snapshot to a freshly written world."""
    world_dir = Path(world_dir)
    if not world_dir.is_dir():
        raise SaveError("新存档目录不存在，无法写入工坊标记。", 500, "marker_failed")
    sid = save_id or uuid.uuid4().hex[:12]
    if not SAVE_ID_RE.fullmatch(sid) or not SAVE_ID_RE.fullmatch(str(build_job)):
        raise SaveError("存档来源编号无效。", 500, "marker_failed")
    now = _now()
    written_at = str(report.get("written_at") or now)
    name = world_dir.name
    marker: dict[str, Any] = {
        "schema": ORIGIN_SCHEMA,
        "kind": ORIGIN_KIND,
        "save_id": sid,
        "name": name,
        "original_name": name,
        "created_at": written_at,
        "written_at": written_at,
        "added_at": now,
        "build_job": build_job,
        "plan_id": plan_id if isinstance(plan_id, str) and SAVE_ID_RE.fullmatch(plan_id) else None,
        "title": str(card.get("title") or name),
        "summary": str(card.get("summary") or ""),
        "style_label": str(card.get("style_label") or ""),
        "roof_style": str(card.get("roof_style") or ""),
        "scale_label": str(card.get("scale_label") or ""),
        "palette_direction": str(card.get("palette_direction") or ""),
        "blocks_total": int(stats.get("blocks_total") or 0),
        "materials_count": len(stats.get("materials") or {}),
        "requires_mods": list(report.get("requires_mods") or []),
        "bounds": report.get("building_world_bounds"),
        "snapshot": {"version": 1, "card": copy.deepcopy(card), "design": copy.deepcopy(design)},
    }
    try:
        _write_marker(world_dir, marker)
    except OSError as exc:
        raise SaveError("存档已经写入，但写入工坊标记失败，请检查磁盘空间或文件占用。", 500, "marker_failed") from exc
    return marker


def list_saves(builds_dir: Path, jobs_dir: Path) -> list[dict[str, Any]]:
    builds_dir, jobs_dir = Path(builds_dir), Path(jobs_dir)
    if not builds_dir.is_dir():
        return []
    saves: list[dict[str, Any]] = []
    try:
        entries = list(os.scandir(builds_dir))
    except OSError as exc:
        raise SaveError("读取存档目录失败，请确认磁盘可访问。", 500, "read_failed") from exc
    for entry in entries:
        if entry.name.startswith(".") or not entry.is_dir(follow_symlinks=False):
            continue
        path = builds_dir / entry.name
        marker = _read_marker(path)
        if marker is not None:
            saves.append(_public_info(entry.name, marker, jobs_dir))
    saves.sort(key=lambda item: (item["written_at"], item["name"]), reverse=True)
    return saves


def get_save(builds_dir: Path, jobs_dir: Path, name: Any) -> dict[str, Any]:
    target, marker = _owned_save(Path(builds_dir), name)
    return _public_info(target.name, marker, Path(jobs_dir))


def restore_save(builds_dir: Path, jobs_dir: Path, name: Any) -> dict[str, Any]:
    """Return a detached copy of the saved requirement card and design."""
    with _MUTATION_LOCK:
        target, marker = _owned_save(Path(builds_dir), name)
        parts = _snapshot_parts(marker)
        if parts is None:
            raise SaveError("这个存档没有可编辑的设计快照，只能改名或删除。", 409, "not_restorable")
        card, design = parts
        return {
            "save": _public_info(target.name, marker, Path(jobs_dir)),
            "card": copy.deepcopy(card),
            "design": copy.deepcopy(design),
        }


def _atomic_level_name(save_dir: Path, name: str) -> None:
    import nbtlib

    level_path = save_dir / "level.dat"
    if not level_path.is_file() or _is_reparse(level_path):
        raise OSError("level.dat is missing")
    level = nbtlib.load(level_path)
    data = level["Data"]
    data["LevelName"] = nbtlib.String(name)
    temp = save_dir / f"level.dat.{uuid.uuid4().hex}.tmp"
    try:
        level.save(temp)
        os.replace(temp, level_path)
    finally:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass


def rename_save(builds_dir: Path, jobs_dir: Path, name: Any, new_name: Any) -> dict[str, Any]:
    """Rename one owned save on disk, keeping level.dat's display name in sync."""
    builds_dir, jobs_dir = Path(builds_dir), Path(jobs_dir)
    clean = validate_name(new_name)
    with _MUTATION_LOCK:
        target, marker = _owned_save(builds_dir, name)
        old_name = target.name
        if clean == old_name:
            return {"renamed": False, "save": _public_info(old_name, marker, jobs_dir)}
        dest = _child_dir(builds_dir, clean)
        case_only = clean.casefold() == old_name.casefold()
        if not case_only and os.path.lexists(dest):
            raise SaveError("存档库里已经有同名存档，请换一个名字。", 409, "name_conflict")
        try:
            os.rename(target, dest)
        except OSError as exc:
            raise SaveError("暂时无法改名：请先在游戏里退出这个存档，并关闭占用存档文件夹的程序。", 409, "save_in_use") from exc
        updated = copy.deepcopy(marker)
        updated["name"] = clean
        updated["updated_at"] = _now()
        try:
            _write_marker(dest, updated)
            _atomic_level_name(dest, clean)
        except Exception as exc:  # try hard to put the original save back
            try:
                _write_marker(dest, marker)
                _atomic_level_name(dest, old_name)
                os.rename(dest, target)
            except Exception:
                pass
            raise SaveError("改名没有完成，已尽量恢复原存档；请检查游戏是否正占用它。", 500, "rename_failed") from exc
        return {"renamed": True, "save": _public_info(clean, updated, jobs_dir)}


def delete_save(builds_dir: Path, jobs_dir: Path, name: Any) -> dict[str, Any]:
    """Permanently delete one owned save after moving it out of the visible library."""
    builds_dir, jobs_dir = Path(builds_dir), Path(jobs_dir)
    with _MUTATION_LOCK:
        target, _marker = _owned_save(builds_dir, name)
        original = target.name
        tombstone = builds_dir / f".deleting-{uuid.uuid4().hex}"
        try:
            os.rename(target, tombstone)
        except OSError as exc:
            raise SaveError("暂时无法删除：请先在游戏里退出这个存档，并关闭占用存档文件夹的程序。", 409, "save_in_use") from exc
        try:
            shutil.rmtree(tombstone)
        except OSError as exc:
            try:
                os.rename(tombstone, target)
            except OSError:
                pass
            raise SaveError("删除没有完成，请关闭占用存档的程序后重试。", 500, "delete_failed") from exc
        return {"deleted": original}


def backfill_saves(
    builds_dir: Path,
    jobs_dir: Path,
    stats_builder: Callable[[dict[str, Any]], tuple[Any, dict[str, Any]]] | None = None,
) -> dict[str, list[str]]:
    """Attach markers to legacy builds that have a matching build report.

    A save is only adopted when an actual completed build report points at this
    exact folder and both its card and design snapshots are readable.  Existing
    markers are never rewritten.  Worlds without proof of origin are ignored.
    """
    import requirements

    builds_dir, jobs_dir = Path(builds_dir), Path(jobs_dir)
    report: dict[str, list[str]] = {"added": [], "existing": [], "skipped": [], "errors": []}
    if not builds_dir.is_dir() or not jobs_dir.is_dir():
        return report
    if stats_builder is None:
        import architect

        stats_builder = architect.compile_design
    jobs: list[tuple[str, dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]]] = []
    for job_dir in jobs_dir.iterdir():
        if not job_dir.is_dir() or not SAVE_ID_RE.fullmatch(job_dir.name):
            continue
        try:
            build_report = json.loads((job_dir / "build_report.json").read_text(encoding="utf-8"))
            card = json.loads((job_dir / "card.json").read_text(encoding="utf-8"))
            design = json.loads((job_dir / "design.json").read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            continue
        if not all(isinstance(item, dict) for item in (build_report, card, design)):
            continue
        world_dir = build_report.get("world_dir")
        if not isinstance(world_dir, str) or not isinstance(build_report.get("world_name"), str):
            continue
        jobs.append((job_dir.name, build_report, card, design, {}))
    with _MUTATION_LOCK:
        for entry in sorted(builds_dir.iterdir(), key=lambda item: item.name):
            if entry.name.startswith(".") or not entry.is_dir() or _is_reparse(entry):
                continue
            if not (entry / "level.dat").is_file():
                continue
            if _read_marker(entry) is not None:
                report["existing"].append(entry.name)
                continue
            marker_path = entry / ORIGIN_FILENAME
            if marker_path.exists():
                report["skipped"].append(entry.name)
                continue
            try:
                resolved_entry = os.path.normcase(os.path.abspath(entry))
                matches = [
                    item for item in jobs
                    if item[1].get("world_name") == entry.name
                    and os.path.normcase(os.path.abspath(str(item[1].get("world_dir") or ""))) == resolved_entry
                ]
                if not matches:
                    report["skipped"].append(entry.name)
                    continue
                jid, build_report, raw_card, raw_design, _unused = max(
                    matches, key=lambda item: str(item[1].get("written_at") or "")
                )
                reference = raw_card.get("reference") if isinstance(raw_card.get("reference"), dict) else None
                card = requirements.normalize_card(raw_card, str(raw_card.get("original_text") or ""), reference=reference)
                _bp, stats = stats_builder(raw_design)
                marker = stamp_save(
                    entry, build_job=jid, plan_id=None, card=card, design=raw_design, stats=stats,
                    report=build_report, save_id=jid,
                )
                report["added"].append(marker["name"])
            except Exception as exc:  # one unreadable legacy save must not block the rest
                report["errors"].append(f"{entry.name}: {exc}")
    return report
