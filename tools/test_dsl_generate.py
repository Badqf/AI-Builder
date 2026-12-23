"""Tests for bounded model -> DSL -> diagnostics -> repair generation."""
from __future__ import annotations

import unittest

from dsl_generate import (
    GENERATION_SCHEMA,
    GenerationOutcome,
    SYSTEM_PROMPT,
    _fallback_script,
    _repair_prompt,
    extract_dsl,
    generate_dsl,
)
from blueprint_dsl import compile_script


VALID = _fallback_script()
INVALID = '''script "错误示例" version 1
palette {
    wall = smooth_sandstone
}
site 24 x 24 {
    ground = wall
}
module hall broken at (2, 0, 2) size (16, 10, 16) {
    walls material wall thickness 1
    windows along east every 4 width 3 height 2 material wall
    roof flat material wall
}
'''


class FakeChat:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def __call__(self, messages, **kwargs):
        self.calls.append(([dict(m) for m in messages], dict(kwargs)))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, tuple):
            return reply
        return reply, {"elapsed_s": 1.25, "model": "fake-local"}


class ExtractionTests(unittest.TestCase):
    def test_extracts_fenced_dsl(self):
        reply = "好的，下面是脚本：\n```mcdsl\n" + VALID + "```\n希望你喜欢。"
        self.assertEqual(extract_dsl(reply).strip(), VALID.strip())

    def test_extracts_raw_script_ignoring_surrounding_prose(self):
        reply = "说明文字\n\n" + VALID + "\n以上是完整脚本。"
        self.assertEqual(extract_dsl(reply).strip(), VALID.strip())

    def test_missing_or_non_string_reply_returns_empty(self):
        self.assertEqual(extract_dsl("抱歉，我无法生成。"), "")
        self.assertEqual(extract_dsl("```python\nprint('no')\n```"), "")
        self.assertEqual(extract_dsl(None), "")


class GenerationLoopTests(unittest.TestCase):
    def test_first_attempt_compiles_without_ranking(self):
        fake = FakeChat([("```mcdsl\n" + VALID + "```", {"elapsed_s": 2.5})])
        outcome = generate_dsl("一座暖色单厅小教堂", chat_fn=fake, temperature=0.45, max_tokens=1234)
        self.assertEqual(outcome.status, "compiled")
        self.assertFalse(outcome.fallback_used)
        self.assertIsNone(outcome.fallback_note)
        self.assertEqual(outcome.attempts_used, 1)
        self.assertEqual(len(fake.calls), 1)
        messages, kwargs = fake.calls[0]
        self.assertEqual(messages[0]["role"], "system")
        self.assertIn("Blueprint DSL v1", messages[0]["content"])
        self.assertIn("一座暖色单厅小教堂", messages[-1]["content"])
        self.assertEqual(kwargs, {"max_tokens": 1234, "temperature": 0.45, "json_mode": False, "thinking": False})
        self.assertEqual(outcome.attempts[0].meta["elapsed_s"], 2.5)
        self.assertEqual(outcome.report["style_bucket"], "symmetric/horizontal/ornate/warm/classical")
        self.assertFalse(outcome.report["calibrated"])
        self.assertFalse(outcome.report["ranking_eligible"])
        self.assertIsNone(outcome.report["total"])
        self.assertEqual(compile_script(outcome.script).blueprint.sx, 32)

    def test_silhouette_primitives_are_in_prompt_and_fallback(self):
        """New gable ornaments are requested by default, without dropping the rose window."""
        self.assertIn("最终脚本必须同时包含 `bargeboard`、`dormers` 与 `stringcourse`", SYSTEM_PROMPT)
        self.assertIn("绝不可因为加入封檐板或老虎窗而删掉玫瑰窗", SYSTEM_PROMPT)
        self.assertIn(
            "roof gable material roof height 12 ridge accent axis z eaves 1 "
            "bargeboard accent dormers 2 material roof glass glass",
            VALID,
        )
        self.assertIn("stringcourse trim at 5", VALID)
        orn = compile_script(VALID).report["modules"][0]["ornaments"]
        self.assertTrue(orn["bargeboard"])
        self.assertEqual(orn["dormers"], 4)
        self.assertTrue(orn["stringcourse"])
        self.assertEqual(orn["stringcourse_level"], 5)

    def test_oculi_crown_and_belltower_example_are_in_the_generation_prompt(self):
        """The generator teaches round windows, a focal dormer and an asymmetric massing."""
        self.assertIn("oculi along north every 8 size 5 at 9 material glass trim trim", SYSTEM_PROMPT)
        self.assertIn("`every` 至少为 size+3", SYSTEM_PROMPT)
        self.assertIn("`oculi` 与 `windows` 不能写在同一朝向", SYSTEM_PROMPT)
        self.assertIn("dormers 3 material roof glass glass crown", SYSTEM_PROMPT)
        self.assertIn("`crown` 只能配 dormers 3", SYSTEM_PROMPT)
        self.assertIn("偏置高塔 + 较低主堂 + 放大主老虎窗", SYSTEM_PROMPT)
        self.assertIn("若 brief 明确只要单厅就绝不能照抄其中的 tower", SYSTEM_PROMPT)
        self.assertIn("`pilasters along 朝向(可多个，空格分隔)", SYSTEM_PROMPT)
        self.assertIn("至少两条不同层的 `stringcourse`", SYSTEM_PROMPT)
        self.assertIn("窗顶山花 `hood <结构角色>`", SYSTEM_PROMPT)
        self.assertIn("必须 tier_spacing >= 窗高+4", SYSTEM_PROMPT)
        self.assertIn("塔楼支持 walls/windows/oculi/door/roof/buttresses/stringcourse/pilasters", SYSTEM_PROMPT)
        self.assertIn("主堂 size 5 圆窗一律写 `at 9`", SYSTEM_PROMPT)
        self.assertIn("多组窗户 `windows`", SYSTEM_PROMPT)
        self.assertIn("每个朝向（north/south/east/west）最多分配给一条 `windows` 行", SYSTEM_PROMPT)
        self.assertIn("随屋顶颜色的木山尖（不再默认镶金）", SYSTEM_PROMPT)
        self.assertIn("仅它的山尖用强调色金顶", SYSTEM_PROMPT)
        fake = FakeChat([("```mcdsl\n" + VALID + "```", {"elapsed_s": 1.0})])
        generate_dsl("一座带钟塔的晚钟圣堂", chat_fn=fake)
        messages = fake.calls[0][0]
        self.assertEqual([m["role"] for m in messages], ["system", "user", "assistant", "user", "assistant", "user"])
        self.assertIn("oculi along north every 8 size 5 at 9 material glass trim trim", messages[3]["content"])
        self.assertIn("dormers 3 material roof glass glass crown", messages[3]["content"])
        self.assertIn("module tower belltower", messages[4]["content"])
        self.assertIn("一座带钟塔的晚钟圣堂", messages[-1]["content"])
        compiled = compile_script(messages[4]["content"].split("```mcdsl\n", 1)[1].rsplit("```", 1)[0])
        self.assertEqual([m["kind"] for m in compiled.report["modules"]], ["hall", "tower", "hall"])
        gallery = compiled.report["modules"][2]
        self.assertEqual(gallery["roof"], "gable")
        self.assertEqual(gallery["size"], [14, 10, 40])
        self.assertEqual(gallery["specs"]["roof"]["axis"], "x")
        self.assertFalse(gallery["ornaments"]["rose"])
        self.assertEqual(gallery["ornaments"]["window_groups"], 2)
        self.assertEqual(gallery["specs"]["windows_groups"][1]["sides"], ["west"])
        self.assertEqual(gallery["specs"]["windows_groups"][1]["height"], 5)

    def test_staircase_prompt_and_fallback_teach_uphill_routes(self):
        self.assertIn("stair 必须是楼梯方块", SYSTEM_PROMPT)
        self.assertIn("`staircase <名称> at <x> <z> facing <north|south|east|west>", SYSTEM_PROMPT)
        self.assertIn("整份脚本最多 8 座", SYSTEM_PROMPT)
        self.assertIn("吊灯、长椅、书架、花槽、桌柜会自动避开", SYSTEM_PROMPT)
        self.assertIn("目标可为模块名或楼梯名", SYSTEM_PROMPT)
        self.assertIn("每座楼梯的最上层平台", SYSTEM_PROMPT)
        compiled = compile_script(VALID)
        stairs = [stair for module in compiled.report["modules"] for stair in module["staircases"]]
        self.assertEqual([(stair["id"], stair["module"]) for stair in stairs], [("nave_stair", "sanctuary")])
        targets = [
            target
            for route in compiled.report["navigation"]["routes"]
            for target in route["targets"]
        ]
        stair_target = next(target for target in targets if target["kind"] == "staircase")
        self.assertEqual(stair_target["id"], "nave_stair")
        self.assertTrue(stair_target["reachable"])

    def test_wall_relief_prompt_and_fallback_keep_pillars_clear_of_openings(self):
        self.assertIn("就整根跳过", SYSTEM_PROMPT)
        self.assertIn("编译器保证成品没有柱窗相撞", SYSTEM_PROMPT)
        self.assertIn("自动留缝规则", SYSTEM_PROMPT)
        self.assertIn("至少隔 1 格实墙", SYSTEM_PROMPT)
        self.assertIn("不会自动挪柱", SYSTEM_PROMPT)
        self.assertIn("pilasters along south every 12 offset 8", SYSTEM_PROMPT)
        self.assertNotIn("pilasters along south every 6 offset 2", SYSTEM_PROMPT)
        self.assertNotIn("buttresses along west east every 8 offset 4", SYSTEM_PROMPT)
        self.assertIn("buttresses along west east every 8 offset 9", VALID)
        orn = compile_script(VALID).report["modules"][0]["ornaments"]
        self.assertEqual(orn["buttresses"], 8)
        self.assertEqual(orn["buttresses_skipped"], 0)
        self.assertTrue(orn["stringcourse"])
        # The fallback spacing keeps all eight buttresses.  Even a pillar that
        # only touches a window frame is dropped whole; the compile succeeds,
        # and the generator feeds the skipped pillars back for a bounded retry.
        unsafe = VALID.replace(
            "buttresses along west east every 8 offset 9",
            "buttresses along west east every 8 offset 8",
        )
        self.assertNotEqual(unsafe, VALID)
        fake = FakeChat(["```mcdsl\n" + unsafe + "```", "```mcdsl\n" + VALID + "```"])
        outcome = generate_dsl("单厅", chat_fn=fake, max_attempts=2)
        self.assertEqual(outcome.status, "compiled")
        self.assertFalse(outcome.fallback_used)
        self.assertEqual(outcome.attempts_used, 2)
        first = outcome.attempts[0]
        self.assertTrue(first.compiled)
        self.assertEqual(first.diagnostics, [])
        self.assertEqual([n["code"] for n in first.review_notes], ["GEN_PILLAR_CLEARANCE"])
        self.assertIn("8 根扶壁", first.review_notes[0]["message"])
        self.assertIn("至少留 1 格实墙", first.review_notes[0]["message"])
        self.assertIn("`every 8 offset 9`（保留 8 根、跳过 0 根）", first.review_notes[0]["message"])
        self.assertIn("`buttresses along west east`", first.review_notes[0]["message"])
        feedback = fake.calls[1][0][-1]["content"]
        self.assertIn("编译后检查", feedback)
        self.assertIn("GEN_PILLAR_CLEARANCE", feedback)
        self.assertIn("整根跳过", feedback)
        self.assertIn("every 8 offset 9", feedback)
        self.assertIn("保留 8 根、跳过 0 根", feedback)
        self.assertEqual(outcome.attempts[1].review_notes, [])
        orn = compile_script(outcome.script).report["modules"][0]["ornaments"]
        self.assertEqual((orn["buttresses"], orn["buttresses_skipped"]), (8, 0))

    def test_quoin_base_is_taught_in_prompt_and_used_by_fallback(self):
        self.assertIn("隅石柱脚 `quoin_base <结构角色>`", SYSTEM_PROMPT)
        self.assertIn("quoins trim quoin_base trim", SYSTEM_PROMPT)
        self.assertIn("不能单独出现、不能换行或写在 quoins 前面", SYSTEM_PROMPT)
        self.assertIn("quoins trim quoin_base trim", VALID)
        orn = compile_script(VALID).report["modules"][0]["ornaments"]
        self.assertTrue(orn["quoins"])
        self.assertTrue(orn["quoin_base"])

    def test_gable_relief_is_taught_in_prompt_and_reference_example(self):
        self.assertIn("山墙浮雕 `gable bands <结构角色> [ring <结构角色>] [arches <结构角色>] [finial <结构角色>]`", SYSTEM_PROMPT)
        self.assertIn("只用于 hall 的 `roof gable`", SYSTEM_PROMPT)
        self.assertIn("`arches` 需要山墙跨度（axis z 为宽、axis x 为深）至少 27 格", SYSTEM_PROMPT)
        self.assertIn("窄山墙用 `gable bands trim ring trim finial accent`", SYSTEM_PROMPT)
        self.assertIn("gable bands trim ring trim arches trim finial accent", SYSTEM_PROMPT)
        fake = FakeChat([("```mcdsl\n" + VALID + "```", {"elapsed_s": 1.0})])
        generate_dsl("一座有玫瑰山墙的砂岩礼拜堂", chat_fn=fake, max_attempts=1)
        messages = fake.calls[0][0]
        reference = messages[3]["content"]
        self.assertIn("gable 山墙浮雕", reference)
        self.assertIn("gable bands trim ring trim arches trim finial accent", reference)
        compiled = compile_script(reference.split("```mcdsl\n", 1)[1].rsplit("```", 1)[0])
        orn = compiled.report["modules"][0]["ornaments"]
        self.assertTrue(orn["gable_relief"])
        self.assertTrue(orn["gable_rose_frame"])
        self.assertEqual(orn["gable_arches"], 4)
        self.assertTrue(orn["gable_finial"])

    def test_optional_low_side_aisle_is_taught_without_forcing_it_on_small_briefs(self):
        self.assertIn("可再沿主堂或塔后加一个低矮通长的 `hall` 作为侧廊", SYSTEM_PROMPT)
        self.assertIn("侧廊是可选的层次增强，不是每个设计都必须添加", SYSTEM_PROMPT)
        self.assertIn("若 brief 明确只要单厅就绝不能照抄其中的 tower 或侧廊", SYSTEM_PROMPT)
        fake = FakeChat([("```mcdsl\n" + VALID + "```", {"elapsed_s": 1.0})])
        generate_dsl("一座带低矮通长侧廊的砂岩礼拜堂", chat_fn=fake, max_attempts=1)
        reference = fake.calls[0][0][3]["content"]
        self.assertIn("可选的第三个低矮通长侧廊 hall", reference)
        self.assertIn("module hall gallery at (18, 0, 10) size (14, 10, 40)", reference)
        compiled = compile_script(reference.split("```mcdsl\n", 1)[1].rsplit("```", 1)[0])
        self.assertEqual([m["kind"] for m in compiled.report["modules"]], ["hall", "tower", "hall"])
        aisle = compiled.report["modules"][2]
        self.assertEqual((aisle["roof"], aisle["top_y"]), ("gable", 16))
        self.assertEqual(aisle["decor"]["chandeliers"], 0)
        self.assertFalse(aisle["ornaments"]["rose"])

    def test_shared_wall_openings_and_routes_are_taught_in_prompt_and_reference(self):
        self.assertIn("opening <名称> from <模块A> to <模块B>", SYSTEM_PROMPT)
        self.assertIn("route <名称> from entrance to <目标> [<目标> ...]", SYSTEM_PROMPT)
        self.assertIn("目标可为模块名或楼梯名", SYSTEM_PROMPT)
        self.assertIn("x 方向相邻的模块取 z，z 方向相邻的模块取 x", SYSTEM_PROMPT)
        self.assertIn("任一目标不可达都会编译失败", SYSTEM_PROMPT)
        self.assertIn("单厅、没有贴墙的模块或不需要内部连通时省略 opening 与 route", SYSTEM_PROMPT)
        fake = FakeChat([("```mcdsl\n" + VALID + "```", {"elapsed_s": 1.0})])
        generate_dsl("一座带侧廊与钟塔的砂岩礼拜堂", chat_fn=fake, max_attempts=1)
        reference = fake.calls[0][0][3]["content"]
        self.assertIn("opening gallery_chapel from gallery to chapel center 30 width 5 height 6 arch trim trim", reference)
        self.assertIn("opening gallery_tower from gallery to belltower center 39 width 3 height 6 arch trim trim", reference)
        self.assertIn("route procession from entrance to chapel gallery belltower", reference)
        compiled = compile_script(reference.split("```mcdsl\n", 1)[1].rsplit("```", 1)[0])
        navigation = compiled.report["navigation"]
        self.assertEqual(navigation["status"], "passed")
        self.assertEqual([opening["id"] for opening in navigation["openings"]], ["gallery_chapel", "gallery_tower"])
        self.assertTrue(all(target["reachable"] for target in navigation["routes"][0]["targets"]))

    def test_persistent_skipped_pillars_stay_compiled_with_notes_not_fallback(self):
        unsafe = VALID.replace(
            "buttresses along west east every 8 offset 9",
            "buttresses along west east every 8 offset 8",
        )
        fake = FakeChat(["```mcdsl\n" + unsafe + "```"] * 2)
        outcome = generate_dsl("单厅", chat_fn=fake, max_attempts=2)
        self.assertEqual(len(fake.calls), 2)
        self.assertEqual(outcome.status, "compiled_with_notes")
        self.assertFalse(outcome.fallback_used)
        self.assertIsNone(outcome.fallback_note)
        self.assertEqual(outcome.script.strip(), unsafe.strip())
        self.assertTrue(all(a.compiled for a in outcome.attempts))
        self.assertEqual(
            [[n["code"] for n in a.review_notes] for a in outcome.attempts],
            [["GEN_PILLAR_CLEARANCE"], ["GEN_PILLAR_CLEARANCE"]],
        )
        self.assertEqual(outcome.to_dict()["status"], "compiled_with_notes")
        self.assertFalse(outcome.report["ranking_eligible"])

    def test_compile_failure_is_fed_back_then_repaired(self):
        fake = FakeChat(["```mcdsl\n" + INVALID + "```", "```mcdsl\n" + VALID + "```"])
        outcome = generate_dsl("单厅", chat_fn=fake, max_attempts=3)
        self.assertEqual(outcome.status, "compiled")
        self.assertFalse(outcome.fallback_used)
        self.assertEqual(outcome.attempts_used, 2)
        self.assertEqual(len(fake.calls), 2)
        first, second = outcome.attempts
        self.assertFalse(first.compiled)
        self.assertTrue(first.diagnostics)
        self.assertTrue(all(d["code"].startswith("DSL") for d in first.diagnostics))
        self.assertTrue(second.compiled)
        self.assertEqual(second.diagnostics, [])
        second_messages = fake.calls[1][0]
        self.assertEqual(second_messages[-2], {"role": "assistant", "content": "```mcdsl\n" + INVALID + "```"})
        feedback = second_messages[-1]["content"]
        self.assertIn("未通过确定性编译", feedback)
        self.assertIn(first.diagnostics[0]["code"], feedback)
        self.assertIn("第", feedback)
        self.assertEqual(outcome.script.strip(), VALID.strip())

    def test_oculus_band_conflict_feedback_gives_exact_safe_layers(self):
        prompt = _repair_prompt([
            {"code": "DSL012", "line": 38, "message": "hall 'chapel' 的圆窗占据墙层 7..13，与腰线层 13 重叠"},
        ])
        self.assertIn("主堂 size 5 圆窗固定 at 9，腰线只能保留 at 4 和 at 13", prompt)
        self.assertIn("钟塔 size 5 圆窗固定 at 22", prompt)
        unrelated = _repair_prompt([{"code": "DSL001", "line": 3, "message": "未知命令"}])
        self.assertNotIn("确定修法", unrelated)

    def test_exhausted_attempts_degrade_to_labelled_template(self):
        fake = FakeChat(["```mcdsl\n" + INVALID + "```"] * 5)
        outcome = generate_dsl("单厅", chat_fn=fake, max_attempts=3)
        self.assertEqual(len(fake.calls), 3)
        self.assertEqual(outcome.attempts_used, 3)
        self.assertEqual(outcome.status, "fallback")
        self.assertTrue(outcome.fallback_used)
        self.assertIn("不代表满足原始 brief", outcome.fallback_note)
        self.assertIn("保底", outcome.fallback_note)
        self.assertTrue(all(not a.compiled and a.diagnostics for a in outcome.attempts))
        self.assertNotEqual(outcome.script, INVALID)
        self.assertEqual(outcome.script.strip(), VALID.strip())
        self.assertEqual(compile_script(outcome.script).blueprint.sx, 32)
        self.assertFalse(outcome.report["calibrated"])
        self.assertIsNone(outcome.report["total"])
        data = outcome.to_dict()
        self.assertEqual(data["schema"], GENERATION_SCHEMA)
        self.assertEqual(data["attempts_used"], 3)
        self.assertEqual(len(data["attempts"]), 3)
        self.assertEqual(data["script"].strip(), VALID.strip())

    def test_unparseable_reply_is_a_diagnostic_and_can_recover(self):
        fake = FakeChat(["我不会写这个。", "```mcdsl\n" + VALID + "```"])
        outcome = generate_dsl("单厅", chat_fn=fake)
        self.assertEqual(outcome.status, "compiled")
        self.assertEqual(outcome.attempts[0].diagnostics[0]["code"], "GEN_EXTRACT")
        self.assertIn("GEN_EXTRACT", fake.calls[1][0][-1]["content"])

    def test_transport_error_is_recorded_then_fallback_is_honest(self):
        fake = FakeChat([RuntimeError("cannot reach local model server")])
        outcome = generate_dsl("单厅", chat_fn=fake, max_attempts=3)
        self.assertEqual(len(fake.calls), 1)
        self.assertEqual(outcome.status, "fallback")
        self.assertTrue(outcome.fallback_used)
        self.assertEqual(outcome.attempts[0].diagnostics[0]["code"], "GEN_TRANSPORT")
        self.assertIn("本地模型调用失败", outcome.fallback_note)
        self.assertIsInstance(outcome, GenerationOutcome)

    def test_misaligned_path_is_fed_back_and_repaired(self):
        misaligned = VALID.replace("path from (16, 0, 43) to (16, 0, 38)", "path from (4, 0, 43) to (4, 0, 38)")
        self.assertNotEqual(misaligned, VALID)
        self.assertEqual(compile_script(misaligned).blueprint.sx, 32)  # still syntactically valid
        fake = FakeChat(["```mcdsl\n" + misaligned + "```", "```mcdsl\n" + VALID + "```"])
        outcome = generate_dsl("单厅", chat_fn=fake, max_attempts=3)
        self.assertEqual(outcome.status, "compiled")
        self.assertEqual(outcome.attempts_used, 2)
        first, second = outcome.attempts
        self.assertTrue(first.compiled)
        self.assertEqual(first.diagnostics, [])
        self.assertEqual([n["code"] for n in first.review_notes], ["GEN_PATH_ALIGN"])
        self.assertEqual(second.review_notes, [])
        feedback = fake.calls[1][0][-1]["content"]
        self.assertIn("编译后检查", feedback)
        self.assertIn("GEN_PATH_ALIGN", feedback)
        self.assertIn("中线对齐", feedback)
        self.assertEqual(outcome.script.strip(), VALID.strip())

    def test_persistent_review_notes_are_reported_without_false_fallback(self):
        misaligned = VALID.replace("path from (16, 0, 43) to (16, 0, 38)", "path from (4, 0, 43) to (4, 0, 38)")
        fake = FakeChat(["```mcdsl\n" + misaligned + "```"] * 3)
        outcome = generate_dsl("单厅", chat_fn=fake, max_attempts=3)
        self.assertEqual(len(fake.calls), 3)
        self.assertEqual(outcome.status, "compiled_with_notes")
        self.assertFalse(outcome.fallback_used)
        self.assertIsNone(outcome.fallback_note)
        self.assertEqual(outcome.script.strip(), misaligned.strip())
        self.assertTrue(all(a.compiled and a.review_notes for a in outcome.attempts))
        self.assertEqual(outcome.to_dict()["status"], "compiled_with_notes")
        self.assertFalse(outcome.report["ranking_eligible"])

    def test_aligned_but_disconnected_path_is_fed_back_as_gap(self):
        disconnected = VALID.replace("site 32 x 44", "site 40 x 54").replace(
            "path from (16, 0, 43) to (16, 0, 38)", "path from (16, 0, 53) to (16, 0, 46)"
        )
        self.assertEqual(compile_script(disconnected).blueprint.sz, 54)
        fake = FakeChat(["```mcdsl\n" + disconnected + "```", "```mcdsl\n" + VALID + "```"])
        outcome = generate_dsl("单厅", chat_fn=fake, max_attempts=3)
        self.assertEqual(outcome.status, "compiled")
        self.assertEqual(outcome.attempts_used, 2)
        first, second = outcome.attempts
        self.assertTrue(first.compiled)
        self.assertEqual(first.diagnostics, [])
        self.assertEqual([n["code"] for n in first.review_notes], ["GEN_PATH_GAP"])
        self.assertIn("未接到入口", first.review_notes[0]["message"])
        self.assertIn("断开 6 格", first.review_notes[0]["message"])
        self.assertEqual(second.review_notes, [])
        feedback = fake.calls[1][0][-1]["content"]
        self.assertIn("GEN_PATH_GAP", feedback)
        self.assertIn("z=40", feedback)
        self.assertEqual(outcome.script.strip(), VALID.strip())

    def test_misaligned_and_gapped_path_reports_both_actions_together(self):
        both = VALID.replace("site 32 x 44", "site 40 x 54").replace(
            "path from (16, 0, 43) to (16, 0, 38)", "path from (14, 0, 53) to (14, 0, 46)"
        )
        fake = FakeChat(["```mcdsl\n" + both + "```", "```mcdsl\n" + VALID + "```"])
        outcome = generate_dsl("单厅", chat_fn=fake, max_attempts=3)
        self.assertEqual(outcome.status, "compiled")
        self.assertEqual(outcome.attempts_used, 2)
        self.assertEqual([n["code"] for n in outcome.attempts[0].review_notes], ["GEN_PATH_ALIGN", "GEN_PATH_GAP"])
        feedback = fake.calls[1][0][-1]["content"]
        self.assertIn("GEN_PATH_ALIGN", feedback)
        self.assertIn("GEN_PATH_GAP", feedback)

    def test_invalid_inputs_are_rejected_before_calling_model(self):
        fake = FakeChat([])
        with self.assertRaises(ValueError):
            generate_dsl("   ", chat_fn=fake)
        for bad in (0, 11):
            with self.assertRaises(ValueError):
                generate_dsl("单厅", chat_fn=fake, max_attempts=bad)
        self.assertEqual(fake.calls, [])


if __name__ == "__main__":
    unittest.main()
