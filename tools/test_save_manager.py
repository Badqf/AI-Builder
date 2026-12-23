"""Unit tests for the provenance-backed save library."""
from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

import nbtlib

import requirements
import save_manager as sm


def make_level(world: Path, name: str) -> None:
    world.mkdir(parents=True, exist_ok=True)
    level = nbtlib.File({"Data": nbtlib.Compound({"LevelName": nbtlib.String(name), "Version": nbtlib.Int(19133)})})
    level.save(world / "level.dat")


def make_card(title: str = "测试圣殿") -> dict:
    return requirements.normalize_card({"title": title, "summary": "用于存档库测试的摘要"}, "建一座测试圣殿")


class SaveManagerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.builds = root / "saves"
        self.jobs = root / "jobs"
        self.builds.mkdir()
        self.jobs.mkdir()
        self.world = self.builds / "测试圣殿-AI建筑"
        make_level(self.world, self.world.name)
        self.job_id = "a1b2c3d4e5f6"
        (self.jobs / self.job_id).mkdir()
        (self.jobs / self.job_id / "preview.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
        (self.jobs / self.job_id / "showcase.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
        self.card = make_card()
        self.design = {"name": "测试设计", "style": "celestial_temple"}
        self.stats = {"blocks_total": 1234, "materials": {"stone_bricks": 1000, "gold_block": 234}}
        self.report = {
            "world_dir": str(self.world), "world_name": self.world.name, "written_at": "2026-12-21T10:00:00+00:00",
            "requires_mods": [], "building_world_bounds": [1, 2, 3, 4, 5, 6],
        }
        self.marker = sm.stamp_save(
            self.world, build_job=self.job_id, plan_id="111122223333", card=self.card, design=self.design,
            stats=self.stats, report=self.report, save_id="abcdef123456",
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_name_validation(self) -> None:
        self.assertEqual(sm.validate_name("  新名字  "), "新名字")
        for bad in ["", "   ", ".hidden", "bad/name", "bad\\name", "..", "a:b", "CON", "nul.txt", "end.", "x" * 65, 123]:
            with self.subTest(bad=bad), self.assertRaises(sm.SaveError) as ctx:
                sm.validate_name(bad)
            self.assertEqual(ctx.exception.code, "invalid_name")

    def test_stamp_and_list_only_owned(self) -> None:
        (self.builds / "玩家自己的世界").mkdir()
        (self.builds / "玩家自己的世界" / "level.dat").write_bytes(b"player data")
        (self.builds / "无标记").mkdir()
        (self.builds / "坏标记").mkdir()
        (self.builds / "坏标记" / sm.ORIGIN_FILENAME).write_text('{"kind":"something-else"}', encoding="utf-8")
        saves = sm.list_saves(self.builds, self.jobs)
        self.assertEqual([item["name"] for item in saves], [self.world.name])
        info = saves[0]
        self.assertEqual(info["title"], "测试圣殿")
        self.assertEqual(info["blocks_total"], 1234)
        self.assertEqual(info["materials_count"], 2)
        self.assertTrue(info["has_snapshot"])
        self.assertEqual(info["build_job"], self.job_id)
        self.assertEqual(info["preview_url"], f"/api/saves/{self.job_id}/preview.png")
        self.assertFalse(info["renamed"])
        self.assertIn(sm.ORIGIN_FILENAME, [p.name for p in self.world.iterdir()])

    def test_restore_returns_detached_snapshot(self) -> None:
        snap = sm.restore_save(self.builds, self.jobs, self.world.name)
        self.assertEqual(snap["card"]["title"], "测试圣殿")
        self.assertEqual(snap["design"], self.design)
        snap["card"]["title"] = "被调用方篡改"
        snap["design"]["style"] = "changed"
        again = sm.restore_save(self.builds, self.jobs, self.world.name)
        self.assertEqual(again["card"]["title"], "测试圣殿")
        self.assertEqual(again["design"], self.design)

    def test_restore_rejects_missing_or_invalid_snapshot(self) -> None:
        marker = copy.deepcopy(self.marker)
        del marker["snapshot"]["design"]
        (self.world / sm.ORIGIN_FILENAME).write_text(json.dumps(marker, ensure_ascii=False), encoding="utf-8")
        with self.assertRaises(sm.SaveError) as ctx:
            sm.restore_save(self.builds, self.jobs, self.world.name)
        self.assertEqual(ctx.exception.code, "not_restorable")

    def test_unowned_worlds_are_never_managed(self) -> None:
        user_world = self.builds / "玩家世界"
        make_level(user_world, "玩家世界")
        original = (user_world / "level.dat").read_bytes()
        for action in ("restore", "rename", "delete"):
            with self.subTest(action=action), self.assertRaises(sm.SaveError) as ctx:
                if action == "restore":
                    sm.restore_save(self.builds, self.jobs, "玩家世界")
                elif action == "rename":
                    sm.rename_save(self.builds, self.jobs, "玩家世界", "改名")
                else:
                    sm.delete_save(self.builds, self.jobs, "玩家世界")
            self.assertEqual(ctx.exception.code, "not_owned")
        self.assertTrue(user_world.is_dir())
        self.assertEqual((user_world / "level.dat").read_bytes(), original)
        self.assertFalse((user_world / sm.ORIGIN_FILENAME).exists())
        with self.assertRaises(sm.SaveError) as ctx:
            sm.rename_save(self.builds, self.jobs, self.world.name, "../逃逸")
        self.assertEqual(ctx.exception.code, "invalid_name")
        self.assertTrue(self.world.is_dir())

    def test_rename_updates_folder_marker_and_level_name(self) -> None:
        result = sm.rename_save(self.builds, self.jobs, self.world.name, "  我的圣殿  ")
        self.assertTrue(result["renamed"])
        self.assertEqual(result["save"]["name"], "我的圣殿")
        self.assertEqual(result["save"]["original_name"], "测试圣殿-AI建筑")
        self.assertTrue(result["save"]["renamed"])
        new_world = self.builds / "我的圣殿"
        self.assertTrue(new_world.is_dir())
        self.assertFalse(self.world.exists())
        marker = json.loads((new_world / sm.ORIGIN_FILENAME).read_text(encoding="utf-8"))
        self.assertEqual(marker["name"], "我的圣殿")
        self.assertEqual(marker["original_name"], "测试圣殿-AI建筑")
        self.assertEqual(marker["save_id"], "abcdef123456")
        self.assertEqual(str(nbtlib.load(new_world / "level.dat")["Data"]["LevelName"]), "我的圣殿")
        self.assertEqual(sm.list_saves(self.builds, self.jobs)[0]["name"], "我的圣殿")
        snap = sm.restore_save(self.builds, self.jobs, "我的圣殿")
        self.assertEqual(snap["design"], self.design)

    def test_rename_conflict_and_same_name(self) -> None:
        other = self.builds / "已有名字"
        make_level(other, "已有名字")
        before = (self.world / "level.dat").read_bytes()
        with self.assertRaises(sm.SaveError) as ctx:
            sm.rename_save(self.builds, self.jobs, self.world.name, "已有名字")
        self.assertEqual(ctx.exception.code, "name_conflict")
        self.assertTrue(self.world.is_dir())
        self.assertEqual((self.world / "level.dat").read_bytes(), before)
        self.assertFalse((other / sm.ORIGIN_FILENAME).exists())
        same = sm.rename_save(self.builds, self.jobs, self.world.name, self.world.name)
        self.assertFalse(same["renamed"])
        self.assertTrue(self.world.is_dir())

    def test_delete_owned_only(self) -> None:
        user_world = self.builds / "玩家世界"
        make_level(user_world, "玩家世界")
        result = sm.delete_save(self.builds, self.jobs, self.world.name)
        self.assertEqual(result["deleted"], self.world.name)
        self.assertFalse(self.world.exists())
        self.assertTrue(user_world.is_dir())
        self.assertEqual([p.name for p in self.builds.iterdir()], ["玩家世界"])
        self.assertEqual(sm.list_saves(self.builds, self.jobs), [])
        with self.assertRaises(sm.SaveError) as ctx:
            sm.delete_save(self.builds, self.jobs, self.world.name)
        self.assertEqual(ctx.exception.code, "not_found")

    def test_backfill_only_with_matching_build_report(self) -> None:
        legacy = self.builds / "旧圣殿-AI建筑"
        make_level(legacy, legacy.name)
        job = self.jobs / self.job_id
        report = dict(self.report, world_dir=str(legacy), world_name=legacy.name)
        (job / "build_report.json").write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
        (job / "card.json").write_text(json.dumps({"title": "旧圣殿", "summary": "有施工记录"}, ensure_ascii=False), encoding="utf-8")
        (job / "design.json").write_text(json.dumps({"name": "旧设计"}), encoding="utf-8")
        unrelated = self.builds / "玩家自建-AI建筑"
        make_level(unrelated, unrelated.name)
        wrong_path = self.builds / "同名不同路径-AI建筑"
        make_level(wrong_path, wrong_path.name)
        calls: list[dict] = []

        def fake_stats(design: dict) -> tuple[None, dict]:
            calls.append(design)
            return None, {"blocks_total": 99, "materials": {"stone": 99}}

        first = sm.backfill_saves(self.builds, self.jobs, fake_stats)
        self.assertEqual(first["added"], ["旧圣殿-AI建筑"])
        self.assertEqual(calls, [{"name": "旧设计"}])
        self.assertIn("玩家自建-AI建筑", first["skipped"])
        self.assertIn("同名不同路径-AI建筑", first["skipped"])
        marker = json.loads((legacy / sm.ORIGIN_FILENAME).read_text(encoding="utf-8"))
        self.assertEqual(marker["build_job"], self.job_id)
        self.assertEqual(marker["save_id"], self.job_id)
        self.assertEqual(marker["blocks_total"], 99)
        self.assertFalse((unrelated / sm.ORIGIN_FILENAME).exists())
        self.assertFalse((wrong_path / sm.ORIGIN_FILENAME).exists())
        before = (legacy / sm.ORIGIN_FILENAME).read_bytes()
        second = sm.backfill_saves(self.builds, self.jobs, fake_stats)
        self.assertEqual(second["added"], [])
        self.assertIn("旧圣殿-AI建筑", second["existing"])
        self.assertEqual((legacy / sm.ORIGIN_FILENAME).read_bytes(), before)
        self.assertEqual(len(calls), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
