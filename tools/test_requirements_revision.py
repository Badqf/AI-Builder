"""Offline contract tests for reference-image cards and incremental revisions.

Run from the project root or from tools/:
    tools\\.venv\\Scripts\\python.exe tools\\test_requirements_revision.py
    tools\\.venv\\Scripts\\python.exe -m unittest discover -s tools -p "test_requirements_revision.py"

Only the standard unittest framework is used; ask_model.chat is always mocked.
"""
from __future__ import annotations

import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

TOOLS_DIR = Path(__file__).resolve().parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import requirements  # noqa: E402

HEURISTIC_NOTE = "参考图只按离线图像特征提取了主色与构图线索，未做深度语义识别。"
TOWER_NOTE = "双塔占据正立面，本方案自动省略正门柱廊。"
ORIGINAL_TEXT = "想要一座薄雾里的林中圣所，白墙配青绿屋顶"

BASE_RAW = {
    "title": "晨雾圣所",
    "summary": "想要一座薄雾中的林中圣所",
    "style": "forest_sanctuary",
    "roof_style": "dome",
    "scale": "balanced",
    "towers": False,
    "portico": True,
    "buttresses": False,
    "rose_window": True,
    "fountain": True,
    "trees": 4,
    "flowers": 6,
    "lanterns": 6,
    "vision": "薄雾里一座白墙青顶的圣所静静立在林间",
    "palette_direction": "海晶青绿屋顶、石英白墙与暖金点缀",
    "highlights": ["白墙青顶", "晨雾花园"],
    "garden_theme": "薄雾环绕的对称花园与灯柱",
    "interior": {"enabled": True, "furniture": True, "decor": True, "lighting": True},
    "crypt": {"enabled": False, "depth": 9},
    "assumptions": ["沿用均衡规模"],
    "unsupported": [],
}

LEVEL_LABELS = {"mood": "配色与氛围", "style": "风格与母题", "layout": "体量与布局"}
PROVIDER_LABELS = {"vlm": "本地视觉模型分析", "heuristic": "离线图像特征（未启动视觉模型）"}
REFERENCE_KEYS = {"image_name", "width", "height", "sha256", "level", "level_label",
                  "provider", "provider_label", "observation", "notes"}
OBSERVATION_KEYS = {"summary", "scene_type", "style_tags", "palette", "motifs", "composition",
                    "architecture", "landscape", "uncertainties", "confidence"}


def base_raw(**overrides):
    raw = copy.deepcopy(BASE_RAW)
    raw.update(overrides)
    return raw


def make_card(raw=None, text=ORIGINAL_TEXT, reference=None):
    return requirements.normalize_card(raw if raw is not None else base_raw(), text, reference=reference)


def image_reference(provider="heuristic", level="mood", **overrides):
    ref = {
        "image_name": "ref.jpg",
        "width": 1080,
        "height": 691,
        "sha256": "a" * 64,
        "level": level,
        "level_label": LEVEL_LABELS[level],
        "provider": provider,
        "provider_label": PROVIDER_LABELS[provider],
        "observation": {
            "summary": "暮色中的尖顶教堂，正立面大致对称，前方有庭院与灯柱",
            "scene_type": "church",
            "style_tags": ["哥特", "庄严"],
            "palette": ["暮蓝", "暖金", "石白"],
            "motifs": ["尖拱窗", "玫瑰窗", "飞扶壁"],
            "composition": "正面中央对称，入口位于中轴，两侧体量逐级后退",
            "architecture": "高耸尖顶山墙与双塔轮廓",
            "landscape": "前庭有对称花坛、修剪树篱与石径",
            "uncertainties": ["图中灯光的具体色温无法确认", "侧廊细节较模糊"],
            "confidence": "medium",
        },
        "notes": ["仅按配色与气质参考，不代表逐块还原"],
    }
    ref.update(overrides)
    return ref


def reply(payload):
    return json.dumps(payload, ensure_ascii=False)


def meta(**extra):
    data = {"elapsed_s": 0.25, "model": "stub-model", "finish_reason": "stop"}
    data.update(extra)
    return data


class NormalizeCompatibilityTests(unittest.TestCase):
    def test_plain_text_card_keeps_legacy_shape_and_gets_neutral_metadata(self):
        card = requirements.normalize_card(base_raw(), ORIGINAL_TEXT)
        self.assertEqual(card["title"], "晨雾圣所")
        self.assertEqual(card["style"], "forest_sanctuary")
        self.assertEqual(card["style_label"], "森语圣所")
        self.assertEqual(card["roof_style"], "dome")
        self.assertEqual(card["scale"], "balanced")
        self.assertEqual(card["trees"], 4)
        self.assertEqual(card["layout"]["hall_width"], 19)
        self.assertEqual(card["assumptions"], ["沿用均衡规模"])
        self.assertEqual(card["unsupported"], [])
        self.assertEqual(card["original_text"], ORIGINAL_TEXT)
        self.assertIn("scope_note", card)
        # Additive metadata for text mode.
        self.assertEqual(card["input_mode"], "text")
        self.assertEqual(card["reference_level"], "")
        self.assertEqual(card["reference_label"], "")
        self.assertIsNone(card["reference"])
        self.assertEqual(card["revision_number"], 1)
        self.assertIsNone(card["revision"])
        self.assertNotIn(HEURISTIC_NOTE, card["assumptions"])
        # Legacy one-argument call remains valid.
        self.assertEqual(requirements.normalize_card(base_raw())["style"], "forest_sanctuary")

    def test_revision_number_is_loosely_converted_and_clamped(self):
        cases = [(None, 1), ("7", 7), (12, 12), (0, 1), (-8, 1), (150, 99), ("1000", 99),
                 (True, 1), ("abc", 1), (3.6, 4)]
        for value, expected in cases:
            with self.subTest(value=value):
                raw = base_raw(revision_number=value)
                card = requirements.normalize_card(raw)
                self.assertEqual(card["revision_number"], expected)
        # Missing key defaults to 1.
        raw = base_raw()
        raw.pop("revision_number", None)
        self.assertEqual(requirements.normalize_card(raw)["revision_number"], 1)

    def test_revision_record_is_json_safe_copy_or_none(self):
        old = {"version": 1, "parent_version": 1, "feedback": "上一轮",
               "changes": [{"field": "fountain", "before": "有", "after": "无"}],
               "notes": ["去掉了喷泉"], "extra": {"nested": [1, 2, 3]}}
        card = requirements.normalize_card(base_raw(revision=old))
        self.assertEqual(card["revision"], old)
        self.assertIsNot(card["revision"], old)
        self.assertIsNot(card["revision"]["changes"], old["changes"])
        old["notes"].append("mutated")
        old["extra"]["nested"].append(4)
        self.assertNotIn("mutated", card["revision"]["notes"])
        self.assertEqual(card["revision"]["extra"]["nested"], [1, 2, 3])
        # Non-dict values are dropped, non-JSON leaves become None.
        weird = {"ok": [1, {"a": "b"}], "bad": object()}
        cleaned = requirements.normalize_card(base_raw(revision=weird))["revision"]
        self.assertEqual(cleaned, {"ok": [1, {"a": "b"}], "bad": None})
        json.dumps(cleaned, allow_nan=False)
        for not_dict in (None, "v1", 3, ["x"]):
            with self.subTest(not_dict=not_dict):
                self.assertIsNone(requirements.normalize_card(base_raw(revision=not_dict))["revision"])

    def test_reference_is_cleaned_deep_copied_and_keep_list_only(self):
        ref = image_reference()
        ref["injected"] = "drop-me"
        ref["observation"]["secret_prompt"] = "drop-me-too"
        ref["observation"]["confidence"] = "certain"  # invalid enum gets cleaned
        original = copy.deepcopy(ref)
        card = requirements.normalize_card(base_raw(), "补充文字", reference=ref)
        self.assertEqual(card["input_mode"], "image")
        self.assertEqual(card["reference_level"], "mood")
        self.assertEqual(card["reference_label"], "配色与氛围")
        kept = card["reference"]
        self.assertEqual(set(kept), REFERENCE_KEYS)
        self.assertEqual(set(kept["observation"]), OBSERVATION_KEYS)
        self.assertNotIn("injected", kept)
        self.assertNotIn("secret_prompt", kept["observation"])
        self.assertEqual(kept["image_name"], "ref.jpg")
        self.assertEqual((kept["width"], kept["height"]), (1080, 691))
        self.assertEqual(kept["sha256"], "a" * 64)
        self.assertEqual(kept["provider"], "heuristic")
        self.assertEqual(kept["provider_label"], PROVIDER_LABELS["heuristic"])
        self.assertEqual(kept["observation"]["summary"], ref["observation"]["summary"])
        self.assertEqual(kept["observation"]["palette"], ["暮蓝", "暖金", "石白"])
        self.assertEqual(kept["observation"]["confidence"], "")
        self.assertEqual(kept["notes"], ["仅按配色与气质参考，不代表逐块还原"])
        # Deep copy: mutating the caller's object after normalization changes nothing.
        self.assertEqual(ref, original)
        ref["observation"]["palette"].append("篡改")
        ref["notes"].append("篡改")
        self.assertEqual(kept["observation"]["palette"], ["暮蓝", "暖金", "石白"])
        self.assertEqual(kept["notes"], ["仅按配色与气质参考，不代表逐块还原"])
        # Cleaned reference is JSON serializable and safe for the frontend.
        json.dumps(card, ensure_ascii=False, allow_nan=False)
        # Non-dict or empty reference means text mode.
        for empty in (None, {}, [], "ref.jpg", 123):
            with self.subTest(empty=empty):
                plain = requirements.normalize_card(base_raw(), "文字", reference=empty)
                self.assertEqual(plain["input_mode"], "text")
                self.assertIsNone(plain["reference"])
                self.assertEqual(plain["reference_level"], "")

    def test_heuristic_adds_one_honest_assumption_vlm_does_not(self):
        heuristic = make_card(base_raw(), reference=image_reference(provider="heuristic"))
        self.assertEqual(heuristic["assumptions"], ["沿用均衡规模", HEURISTIC_NOTE])
        # Re-normalizing an already normalized card (as a later revision does)
        # must not duplicate the disclaimer.
        again = requirements.normalize_card(heuristic, heuristic["original_text"],
                                            reference=heuristic["reference"])
        self.assertEqual(again["assumptions"].count(HEURISTIC_NOTE), 1)
        self.assertEqual(again["assumptions"], heuristic["assumptions"])
        # Even a model that already wrote the disclaimer gets it only once.
        prescient = make_card(base_raw(assumptions=[HEURISTIC_NOTE, "保留晨雾氛围"]),
                              reference=image_reference(provider="heuristic"))
        self.assertEqual(prescient["assumptions"].count(HEURISTIC_NOTE), 1)
        # The disclaimer survives when the assumptions list is full.
        crowded = make_card(base_raw(assumptions=["一", "二", "三", "四", "五", "六"]),
                            reference=image_reference(provider="heuristic"))
        self.assertIn(HEURISTIC_NOTE, crowded["assumptions"])
        self.assertLessEqual(len(crowded["assumptions"]), 6)
        # VLM analysis is real semantic observation: no offline disclaimer.
        vlm = make_card(base_raw(), reference=image_reference(provider="vlm"))
        self.assertEqual(vlm["assumptions"], ["沿用均衡规模"])
        self.assertNotIn(HEURISTIC_NOTE, vlm["assumptions"])
        self.assertEqual(vlm["reference"]["provider"], "vlm")
        self.assertEqual(vlm["reference"]["provider_label"], PROVIDER_LABELS["vlm"])

    def test_unknown_reference_provider_and_level_are_sanitized(self):
        ref = image_reference()
        ref["provider"] = "mystery"
        ref["level"] = "copy_exact"
        ref["level_label"] = ""
        ref["provider_label"] = ""
        card = requirements.normalize_card(base_raw(), "", reference=ref)
        self.assertEqual(card["input_mode"], "image")
        self.assertEqual(card["reference_level"], "")
        self.assertEqual(card["reference_label"], "")
        self.assertEqual(card["reference"]["provider"], "")
        self.assertEqual(card["reference"]["provider_label"], "")
        self.assertNotIn(HEURISTIC_NOTE, card["assumptions"])
        self.assertEqual(card["original_text"], "")


class ParseMessagesAndParseRequirementsTests(unittest.TestCase):
    def test_plain_parse_messages_is_unchanged(self):
        messages = requirements.parse_messages("想要一座圣所")
        self.assertEqual(messages, [
            {"role": "system", "content": requirements._system_prompt()},
            {"role": "user", "content": "请把下面这段需求整理成需求卡：\n\n想要一座圣所"},
        ])

    def test_image_messages_include_observation_level_rules_and_template(self):
        for level, keyword in (("mood", "主色"), ("style", "不要照搬图中的布局"), ("layout", "前后层次")):
            with self.subTest(level=level):
                ref = image_reference(provider="vlm", level=level)
                messages = requirements.parse_messages("", reference=ref)
                self.assertEqual([m["role"] for m in messages], ["system", "user"])
                self.assertIn("【输出 JSON 模板】", messages[0]["content"])
                self.assertIn('"roof_style":"dome 或 gable"', messages[0]["content"])
                user = messages[1]["content"]
                obs = ref["observation"]
                for expected in (obs["summary"], "哥特", "暮蓝", "尖拱窗", "正面中央对称",
                                 "高耸尖顶山墙与双塔轮廓", "前庭有对称花坛", "image_name", "ref.jpg",
                                 LEVEL_LABELS[level], keyword):
                    self.assertIn(expected, user)
                # The observation is framed as an unverified inference, not a command.
                for rule in ("待验证的推断", "不是用户明确指令", "补充文字优先于图片推断",
                             "不要编造", "逐块复刻", "同一份需求卡 JSON 模板"):
                    self.assertIn(rule, user)
                # Provider books and raw hash are not needed by the text model.
                self.assertNotIn("provider_label", user)
                self.assertNotIn("a" * 64, user)
        self.assertIn("建筑形制可以自由发挥", requirements.parse_messages("", reference=image_reference(level="mood"))[1]["content"])
        self.assertIn("材料感觉", requirements.parse_messages("", reference=image_reference(level="style"))[1]["content"])
        self.assertIn("绝不声称逐块复刻参考图", requirements.parse_messages("", reference=image_reference(level="layout"))[1]["content"])

    def test_image_mode_lets_text_be_empty_but_keeps_length_limit(self):
        ref = image_reference()
        with patch("requirements.ask_model.chat", return_value=(reply(base_raw()), meta())) as chat:
            card, info = requirements.parse_requirements("   ", reference=ref)
        self.assertEqual(chat.call_count, 1)
        self.assertEqual(card["input_mode"], "image")
        self.assertEqual(card["reference_level"], "mood")
        self.assertEqual(card["reference_label"], "配色与氛围")
        self.assertEqual(card["original_text"], "")
        self.assertEqual(info["attempt"], 1)
        self.assertEqual(info["input_mode"], "image")
        self.assertEqual(info["elapsed_s"], 0.25)
        sent = chat.call_args.args[0][1]["content"]
        self.assertIn("没有另写补充文字", sent)
        self.assertIn(ref["observation"]["summary"], sent)
        # Overlong supplement is still rejected even in image mode.
        with patch("requirements.ask_model.chat", return_value=(reply(base_raw()), meta())) as chat:
            with self.assertRaises(ValueError) as ctx:
                requirements.parse_requirements("字" * (requirements.MAX_REQUEST_CHARS + 1), reference=ref)
        self.assertEqual(str(ctx.exception), "需求最多写 1000 个字符，请精简后再试")
        self.assertEqual(chat.call_count, 0)

    def test_text_mode_requires_text_and_parse_success_has_text_meta(self):
        with self.assertRaises(ValueError) as ctx:
            requirements.parse_requirements("   ")
        self.assertEqual(str(ctx.exception), "请先写下你的建筑想法")
        with self.assertRaises(ValueError):
            requirements.parse_requirements("字" * (requirements.MAX_REQUEST_CHARS + 1))
        with patch("requirements.ask_model.chat", return_value=(reply(base_raw(title="青岚圣所")), meta())) as chat:
            card, info = requirements.parse_requirements("  想要一座林中圣所  ")
        self.assertEqual(chat.call_count, 1)
        self.assertEqual(card["title"], "青岚圣所")
        self.assertEqual(card["original_text"], "想要一座林中圣所")
        self.assertEqual(card["input_mode"], "text")
        self.assertIsNone(card["reference"])
        self.assertEqual(card["revision_number"], 1)
        self.assertEqual(info["attempt"], 1)
        self.assertEqual(info["input_mode"], "text")
        kwargs = chat.call_args.kwargs
        self.assertEqual(kwargs["max_tokens"], 1350)
        self.assertTrue(kwargs["json_mode"])
        self.assertEqual(chat.call_args.args[0][1]["content"], "请把下面这段需求整理成需求卡：\n\n想要一座林中圣所")

    def test_image_parse_prompt_puts_supplement_first_and_writes_card_log(self):
        ref = image_reference(provider="heuristic")
        with tempfile.TemporaryDirectory() as tmp, \
                patch("requirements.ask_model.chat", return_value=(reply(base_raw(style="forest_sanctuary")), meta())) as chat:
            card, info = requirements.parse_requirements("  屋顶要青绿色，去掉双塔  ", reference=ref, log_dir=tmp)
            log = Path(tmp) / "card-raw-attempt1.txt"
            self.assertTrue(log.is_file())
            self.assertEqual(log.read_text(encoding="utf-8"), reply(base_raw(style="forest_sanctuary")))
            # The raw model payload is only logged; it never carries input metadata.
            self.assertNotIn("revision_number", json.loads(log.read_text(encoding="utf-8")))
        user = chat.call_args.args[0][1]["content"]
        self.assertIn("屋顶要青绿色，去掉双塔", user)
        self.assertIn("优先于图片推断", user)
        self.assertIn(ref["observation"]["summary"], user)
        self.assertLess(user.index("【参考图观察卡"), user.index("【用户补充要求"))
        self.assertEqual(card["original_text"], "屋顶要青绿色，去掉双塔")
        self.assertEqual(card["input_mode"], "image")
        self.assertIn(HEURISTIC_NOTE, card["assumptions"])
        self.assertEqual(info["input_mode"], "image")
        # The supplement is in the conversation, not magically in the mock's card.
        self.assertEqual(card["style"], "forest_sanctuary")

    def test_parse_requirements_retries_in_image_mode_and_names_logs_per_attempt(self):
        ref = image_reference()
        first = "这不是 JSON"
        second = reply(base_raw(fountain=False, title="无泉圣所"))
        with tempfile.TemporaryDirectory() as tmp, \
                patch("requirements.ask_model.chat", side_effect=[(first, meta()), (second, meta())]) as chat:
            card, info = requirements.parse_requirements("去掉喷泉", reference=ref, log_dir=tmp)
            self.assertEqual((Path(tmp) / "card-raw-attempt1.txt").read_text(encoding="utf-8"), first)
            self.assertEqual((Path(tmp) / "card-raw-attempt2.txt").read_text(encoding="utf-8"), second)
        self.assertEqual(chat.call_count, 2)
        self.assertAlmostEqual(chat.call_args_list[0].kwargs["temperature"], 0.55)
        self.assertAlmostEqual(chat.call_args_list[1].kwargs["temperature"], 0.35)
        self.assertIn(ref["observation"]["summary"], chat.call_args_list[1].args[0][1]["content"])
        self.assertEqual(info["attempt"], 2)
        self.assertEqual(info["input_mode"], "image")
        self.assertEqual(card["fountain"], False)
        self.assertEqual(card["input_mode"], "image")
        self.assertEqual(card["reference_level"], "mood")


class DiffCardsTests(unittest.TestCase):
    EXPECTED_FIELDS = [
        "title", "summary", "style", "roof_style", "scale", "towers", "portico",
        "buttresses", "rose_window", "fountain", "trees", "flowers", "lanterns",
        "vision", "palette_direction", "highlights", "garden_theme",
        "interior.enabled", "interior.furniture", "interior.decor", "interior.lighting",
        "crypt.enabled", "crypt.depth",
    ]

    def test_diff_reports_every_adjustable_field_in_stable_chinese_order(self):
        before = make_card(base_raw())
        after_raw = base_raw(
            title="霜月大教堂", summary="想要一座月下的王庭大教堂",
            style="royal_cathedral", roof_style="gable", scale="grand",
            towers=True, portico=False, buttresses=True, rose_window=False, fountain=False,
            trees=8, flowers=3, lanterns=0,
            vision="霜月之下双塔高耸的大教堂俯瞰对称花园",
            palette_direction="深板岩灰、氧化铜绿与暖金点缀",
            highlights=["双塔尖顶", "飞扶壁", "彩窗玫瑰窗"],
            garden_theme="对称石径与花坛衬托庄严立面",
            interior={"enabled": False, "furniture": False, "decor": False, "lighting": False},
            crypt={"enabled": True, "depth": 12},
        )
        after = make_card(after_raw)
        changes = requirements.diff_cards(before, after)
        self.assertEqual([c["field"] for c in changes], self.EXPECTED_FIELDS)
        by_field = {c["field"]: c for c in changes}
        expected = {
            "title": ("建筑名", "晨雾圣所", "霜月大教堂"),
            "summary": ("需求摘要", "想要一座薄雾中的林中圣所", "想要一座月下的王庭大教堂"),
            "style": ("风格", "森语圣所", "王庭大教堂"),
            "roof_style": ("屋顶形制", "穹顶", "尖顶山墙"),
            "scale": ("规模", "均衡", "宏伟"),
            "towers": ("正立面双塔", "无", "有"),
            "portico": ("正门柱廊", "有", "无"),
            "buttresses": ("飞扶壁", "无", "有"),
            "rose_window": ("玫瑰窗", "有", "无"),
            "fountain": ("中央喷泉", "有", "无"),
            "trees": ("花园乔木", "4 棵", "8 棵"),
            "flowers": ("花簇", "6 簇", "3 簇"),
            "lanterns": ("灯柱", "6 盏", "0 盏"),
            "vision": ("整体意象", "薄雾里一座白墙青顶的圣所静静立在林间", "霜月之下双塔高耸的大教堂俯瞰对称花园"),
            "palette_direction": ("配色方向", "海晶青绿屋顶、石英白墙与暖金点缀", "深板岩灰、氧化铜绿与暖金点缀"),
            "highlights": ("设计亮点", "白墙青顶 / 晨雾花园", "双塔尖顶 / 飞扶壁 / 彩窗玫瑰窗"),
            "garden_theme": ("花园氛围", "薄雾环绕的对称花园与灯柱", "对称石径与花坛衬托庄严立面"),
            "interior.enabled": ("室内陈设", "开启", "关闭"),
            "interior.furniture": ("室内家具", "有", "无"),
            "interior.decor": ("室内装饰", "有", "无"),
            "interior.lighting": ("室内照明", "有", "无"),
            "crypt.enabled": ("地下石墓室", "关闭", "开启"),
            "crypt.depth": ("墓室深度", "9 级台阶", "12 级台阶"),
        }
        for field, (label, bv, av) in expected.items():
            with self.subTest(field=field):
                self.assertEqual(by_field[field],
                                 {"field": field, "label": label, "before": bv, "after": av})
        self.assertEqual(set(by_field), set(self.EXPECTED_FIELDS))

    def test_diff_empty_for_equal_cards_and_ignores_derived_fields(self):
        before = make_card(base_raw())
        self.assertEqual(requirements.diff_cards(before, copy.deepcopy(before)), [])
        derived_only = copy.deepcopy(before)
        derived_only["layout"]["hall_width"] = 999
        derived_only["layout"]["wall_height"] = 999
        derived_only["assumptions"].append("只改了派生说明")
        derived_only["style_note"] = "派生说明"
        self.assertEqual(requirements.diff_cards(before, derived_only), [])
        # Highlights display falls back to 无 when empty, and single-field diffs still work.
        self.assertEqual(requirements.diff_cards({"highlights": ["甲", "乙"]}, {"highlights": []}),
                         [{"field": "highlights", "label": "设计亮点", "before": "甲 / 乙", "after": "无"}])
        self.assertEqual(requirements.diff_cards({"crypt": {"enabled": True, "depth": 9}},
                                                 {"crypt": {"enabled": True, "depth": 10}}),
                         [{"field": "crypt.depth", "label": "墓室深度", "before": "9 级台阶", "after": "10 级台阶"}])


class ReviseValidationAndProtocolTests(unittest.TestCase):
    def test_empty_whitespace_and_overlong_feedback_are_rejected_before_any_model_call(self):
        card = make_card()
        with patch("requirements.ask_model.chat") as chat:
            for bad in ("", "   ", "\n\t  "):
                with self.subTest(bad=bad), self.assertRaises(ValueError) as ctx:
                    requirements.revise_card(card, bad)
                self.assertEqual(str(ctx.exception), "请写下想修改的地方")
            over = "改" * (requirements.MAX_FEEDBACK_CHARS + 1)
            with self.assertRaises(ValueError) as ctx:
                requirements.revise_card(card, over)
            self.assertEqual(str(ctx.exception), "修改意见最多写 500 个字符，请精简后再试")
            with self.assertRaises(ValueError) as ctx:
                requirements.revise_card(card, "  " + over + "  ")
            self.assertEqual(str(ctx.exception), "修改意见最多写 500 个字符，请精简后再试")
            self.assertEqual(chat.call_count, 0)
        self.assertEqual(requirements.MAX_FEEDBACK_CHARS, 500)
        with self.assertRaises(ValueError):
            requirements.revise_card(["not", "a", "card"], "去掉喷泉")

    def test_feedback_of_exactly_500_chars_is_accepted_and_stripped_in_revision(self):
        card = make_card()
        feedback = "改" * 500
        with patch("requirements.ask_model.chat",
                   return_value=(reply({"patch": {"fountain": False}, "notes": ["去掉喷泉"]}), meta())) as chat:
            after, _ = requirements.revise_card(card, "  " + feedback + "  ")
        self.assertEqual(len(feedback), 500)
        self.assertEqual(after["revision"]["feedback"], feedback)
        self.assertEqual(after["fountain"], False)
        self.assertEqual(chat.call_count, 1)

    def test_revise_prompt_contains_brief_labels_ranges_and_feedback(self):
        card = make_card()
        feedback = "去掉中央喷泉，把灯柱数量改成 8"
        with patch("requirements.ask_model.chat",
                   return_value=(reply({"patch": {"fountain": False, "lanterns": 8}, "notes": ["已去掉喷泉并调整灯柱数量"]}), meta())) as chat:
            after, info = requirements.revise_card(card, feedback, url="http://stub.local/v1", model="stub-rev")
        messages = chat.call_args.args[0]
        self.assertEqual([m["role"] for m in messages], ["system", "user"])
        system, user = messages[0]["content"], messages[1]["content"]
        # design_brief is embedded with all adjustable fields.
        self.assertIn("design_brief", user)
        for field in requirements.design_brief(card):
            self.assertIn(f'"{field}"', user)
        for value_text in ("晨雾圣所", "forest_sanctuary", "森语圣所", "dome", "balanced", "均衡", "海晶青绿屋顶"):
            self.assertIn(value_text, user)
        self.assertIn(feedback, user)
        self.assertIn("级台阶", requirements._REVISION_SYSTEM_PROMPT)
        for rule in ("只输出变化的 patch", "不要重复未改动字段", "去掉喷泉", "灯更暖/更亮",
                     "屋顶再高一点", "不得编造新的高度数值", "写进 unsupported", "不要假称支持",
                     "interior.enabled", "crypt.depth", "notes", '"patch": {}'):
            self.assertIn(rule, system)
        for enum in ("celestial_temple", "forest_sanctuary", "royal_cathedral", "moonlit_observatory",
                     "dome", "gable", "compact", "balanced", "grand", "0–8", "8–12"):
            self.assertIn(enum, system)
        kwargs = chat.call_args.kwargs
        self.assertEqual(kwargs["url"], "http://stub.local/v1")
        self.assertEqual(kwargs["model"], "stub-rev")
        self.assertEqual(kwargs["max_tokens"], 900)
        self.assertAlmostEqual(kwargs["temperature"], 0.25)
        self.assertTrue(kwargs["json_mode"])
        self.assertEqual(info["attempt"], 1)
        self.assertEqual(info["input_mode"], "text")
        self.assertEqual(info["elapsed_s"], 0.25)
        self.assertEqual(info["model"], "stub-model")
        self.assertEqual(after["lanterns"], 8)

    def test_retry_sequence_within_three_attempts(self):
        card = make_card()
        bad_json = "完全不是 JSON"
        bad_object = reply({"notes": ["没有 patch"]})
        bad_patch = reply({"patch": {"layout": {"hall_width": 21}, "roof_height": 99}})
        good = reply({"patch": {"fountain": False}, "notes": ["已去掉中央喷泉"]})
        # Attempt 1: parse failure. Attempt 2: missing patch object. Attempt 3: succeeds.
        with tempfile.TemporaryDirectory() as tmp, \
                patch("requirements.ask_model.chat",
                      side_effect=[(bad_json, meta()), (bad_object, meta()), (good, meta(elapsed_s=0.75))]) as chat:
            after, info = requirements.revise_card(card, "去掉喷泉", log_dir=tmp)
            self.assertEqual((Path(tmp) / "revision-raw-attempt1.txt").read_text(encoding="utf-8"), bad_json)
            self.assertEqual((Path(tmp) / "revision-raw-attempt2.txt").read_text(encoding="utf-8"), bad_object)
            self.assertEqual((Path(tmp) / "revision-raw-attempt3.txt").read_text(encoding="utf-8"), good)
            self.assertFalse((Path(tmp) / "revision-raw-attempt4.txt").exists())
            self.assertFalse((Path(tmp) / "card-raw-attempt1.txt").exists())
        self.assertEqual(chat.call_count, 3)
        temps = [call.kwargs["temperature"] for call in chat.call_args_list]
        self.assertEqual(temps, [0.25, 0.15, 0.15])
        for call in chat.call_args_list:
            self.assertEqual(call.kwargs["max_tokens"], 900)
            self.assertTrue(call.kwargs["json_mode"])
        self.assertEqual(info["attempt"], 3)
        self.assertEqual(info["elapsed_s"], 0.75)
        self.assertEqual(info["input_mode"], "text")
        self.assertEqual(after["fountain"], False)
        self.assertEqual(after["revision_number"], 2)
        # Retry history reminds the model about the JSON contract without resending feedback differently.
        third_messages = chat.call_args_list[2].args[0]
        self.assertEqual(third_messages[2], {"role": "assistant", "content": bad_json})
        self.assertIn("修订 JSON", third_messages[3]["content"])
        self.assertEqual(third_messages[1]["content"], chat.call_args_list[0].args[0][1]["content"])

    def test_unknown_only_or_non_dict_patch_is_retried_and_bounded_to_three(self):
        card = make_card()
        before_copy = copy.deepcopy(card)
        replies = [(reply({"patch": {"layout": {"hall_width": 21}, "evil": True}}), meta()),
                   (reply({"patch": ["fountain"]}), meta()),
                   (reply({"patch": "fountain=false"}), meta())]
        with patch("requirements.ask_model.chat", side_effect=replies) as chat:
            with self.assertRaises(RuntimeError) as ctx:
                requirements.revise_card(card, "改成四塔")
            self.assertIn("没能给出可应用的修订", str(ctx.exception))
        self.assertEqual(chat.call_count, 3)
        self.assertEqual(card, before_copy)
        self.assertEqual(card["revision_number"], 1)

    def test_model_connection_errors_retry_three_times_then_raise_runtime_error(self):
        card = make_card()
        with patch("requirements.ask_model.chat", side_effect=RuntimeError("cannot reach local model server")) as chat:
            with self.assertRaises(RuntimeError) as ctx:
                requirements.revise_card(card, "去掉喷泉")
        self.assertEqual(chat.call_count, 3)
        self.assertIn("cannot reach local model server", str(ctx.exception))


class ReviseMergeTests(unittest.TestCase):
    def test_patch_merges_enums_booleans_counts_and_crypt_with_chinese_changes(self):
        before = make_card()
        snapshot = copy.deepcopy(before)
        patch_values = {
            "style": "royal_cathedral", "roof_style": "gable", "scale": "grand",
            "towers": True, "portico": False, "buttresses": True, "rose_window": False,
            "fountain": False, "trees": 8, "flowers": 3, "lanterns": 0,
            "crypt.enabled": True, "crypt.depth": 30,  # 30 is clamped to 12 by loose integer conversion
        }
        notes = ["改成王庭大教堂的双塔山墙与宏伟规模", "去掉喷泉、玫瑰窗并调整花园数量", "开启 12 级地下石墓室"]
        with patch("requirements.ask_model.chat",
                   return_value=(reply({"patch": patch_values, "notes": notes}), meta(elapsed_s=0.6))) as chat:
            after, info = requirements.revise_card(before, "改成王庭大教堂，要大而宏伟，开地下墓室")
        self.assertEqual(chat.call_count, 1)
        self.assertEqual(before, snapshot)  # caller/current card is not mutated
        self.assertEqual(after["style"], "royal_cathedral")
        self.assertEqual(after["style_label"], "王庭大教堂")
        self.assertEqual(after["roof_style"], "gable")
        self.assertEqual(after["scale"], "grand")
        self.assertEqual(after["scale_label"], "宏伟")
        self.assertEqual((after["towers"], after["portico"], after["buttresses"], after["rose_window"], after["fountain"]),
                         (True, False, True, False, False))
        self.assertEqual((after["trees"], after["flowers"], after["lanterns"]), (8, 3, 0))
        self.assertEqual(after["crypt"], {"enabled": True, "depth": 12})
        self.assertEqual(after["interior"], {"enabled": True, "furniture": True, "decor": True, "lighting": True})
        # Profile-derived layout is rebuilt from the patched enums.
        self.assertEqual(after["layout"]["roof_style"], "gable")
        self.assertEqual(after["layout"]["hall_width"], 21)
        self.assertEqual(after["layout"]["hall_length"], 31)
        self.assertEqual(after["layout"]["wall_height"], 18)
        self.assertEqual(after["layout"]["garden"], {"trees": 8, "flowers": 3, "lanterns": 0})
        self.assertFalse(after["layout"]["fountain"])
        # Version chain and revision record are this turn only.
        self.assertEqual(after["revision_number"], 2)
        self.assertEqual(after["revision"]["version"], 2)
        self.assertEqual(after["revision"]["parent_version"], 1)
        self.assertEqual(after["revision"]["feedback"], "改成王庭大教堂，要大而宏伟，开地下墓室")
        self.assertEqual(after["revision"]["notes"], notes)
        changes = after["revision"]["changes"]
        self.assertEqual(changes, requirements.diff_cards(before, after))
        by_field = {c["field"]: c for c in changes}
        self.assertEqual(by_field["style"], {"field": "style", "label": "风格", "before": "森语圣所", "after": "王庭大教堂"})
        self.assertEqual(by_field["roof_style"], {"field": "roof_style", "label": "屋顶形制", "before": "穹顶", "after": "尖顶山墙"})
        self.assertEqual(by_field["scale"], {"field": "scale", "label": "规模", "before": "均衡", "after": "宏伟"})
        self.assertEqual(by_field["towers"], {"field": "towers", "label": "正立面双塔", "before": "无", "after": "有"})
        self.assertEqual(by_field["portico"], {"field": "portico", "label": "正门柱廊", "before": "有", "after": "无"})
        self.assertEqual(by_field["fountain"], {"field": "fountain", "label": "中央喷泉", "before": "有", "after": "无"})
        self.assertEqual(by_field["trees"], {"field": "trees", "label": "花园乔木", "before": "4 棵", "after": "8 棵"})
        self.assertEqual(by_field["flowers"], {"field": "flowers", "label": "花簇", "before": "6 簇", "after": "3 簇"})
        self.assertEqual(by_field["lanterns"], {"field": "lanterns", "label": "灯柱", "before": "6 盏", "after": "0 盏"})
        self.assertEqual(by_field["crypt.enabled"], {"field": "crypt.enabled", "label": "地下石墓室", "before": "关闭", "after": "开启"})
        self.assertEqual(by_field["crypt.depth"], {"field": "crypt.depth", "label": "墓室深度", "before": "9 级台阶", "after": "12 级台阶"})
        # Fields not touched by the patch are absent from changes.
        for untouched in ("title", "summary", "vision", "palette_direction", "highlights", "garden_theme",
                          "interior.enabled", "interior.lighting", "layout", "assumptions", "style_note"):
            self.assertNotIn(untouched, by_field)
        self.assertEqual(info["attempt"], 1)
        self.assertEqual(info["elapsed_s"], 0.6)
        self.assertEqual(info["input_mode"], "text")

    def test_loose_conversions_and_invalid_enum_values_are_ignored(self):
        before = make_card()
        patch_values = {"fountain": "false", "trees": "7", "flowers": 20, "crypt.enabled": "是",
                        "crypt.depth": "11", "rose_window": 0, "style": "不存在的风格",
                        "roof_style": "spire", "scale": " gigantic"}
        with patch("requirements.ask_model.chat",
                   return_value=(reply({"patch": patch_values, "notes": ["宽松转换测试"]}), meta())):
            after, _ = requirements.revise_card(before, "去掉喷泉和玫瑰窗，树改为七棵，花尽量多，开地下墓室")
        self.assertIs(after["fountain"], False)
        self.assertIs(after["rose_window"], False)
        self.assertEqual(after["trees"], 7)
        self.assertEqual(after["flowers"], 8)
        self.assertEqual(after["crypt"], {"enabled": True, "depth": 11})
        # Invalid enum strings never corrupt the existing style/roof/scale.
        self.assertEqual((after["style"], after["roof_style"], after["scale"]),
                         ("forest_sanctuary", "dome", "balanced"))
        fields = [c["field"] for c in after["revision"]["changes"]]
        self.assertEqual(fields, ["rose_window", "fountain", "trees", "flowers", "crypt.enabled", "crypt.depth"])

    def test_reopening_interior_restores_all_three_parts(self):
        before = make_card(base_raw(interior={"enabled": False, "furniture": False, "decor": False, "lighting": False}))
        self.assertEqual(before["interior"], {"enabled": False, "furniture": False, "decor": False, "lighting": False})
        with patch("requirements.ask_model.chat",
                   return_value=(reply({"patch": {"interior.enabled": True}, "notes": ["重新打开整套室内陈设"]}), meta())):
            after, _ = requirements.revise_card(before, "把室内陈设重新打开")
        self.assertEqual(after["interior"], {"enabled": True, "furniture": True, "decor": True, "lighting": True})
        self.assertEqual(after["revision"]["changes"], [
            {"field": "interior.enabled", "label": "室内陈设", "before": "关闭", "after": "开启"},
            {"field": "interior.furniture", "label": "室内家具", "before": "无", "after": "有"},
            {"field": "interior.decor", "label": "室内装饰", "before": "无", "after": "有"},
            {"field": "interior.lighting", "label": "室内照明", "before": "无", "after": "有"},
        ])
        self.assertEqual(after["revision_number"], 2)

    def test_explicit_interior_part_suppresses_auto_restore(self):
        before = make_card(base_raw(interior={"enabled": True, "furniture": True, "decor": False, "lighting": False}))
        with patch("requirements.ask_model.chat",
                   return_value=(reply({"patch": {"interior.enabled": True, "interior.furniture": False},
                                        "notes": ["关掉室内家具"]}), meta())):
            after, _ = requirements.revise_card(before, "不要室内家具，室内总开关保持开启")
        self.assertEqual(after["interior"], {"enabled": True, "furniture": False, "decor": False, "lighting": False})
        self.assertEqual(after["revision"]["changes"], [
            {"field": "interior.furniture", "label": "室内家具", "before": "有", "after": "无"},
        ])

    def test_closing_and_toggling_single_interior_parts(self):
        before = make_card()
        with patch("requirements.ask_model.chat",
                   return_value=(reply({"patch": {"interior.enabled": False}, "notes": ["关闭整套室内陈设"]}), meta())):
            after, _ = requirements.revise_card(before, "室内做成空壳，不要任何陈设")
        self.assertEqual(after["interior"], {"enabled": False, "furniture": False, "decor": False, "lighting": False})
        self.assertEqual([c["field"] for c in after["revision"]["changes"]],
                         ["interior.enabled", "interior.furniture", "interior.decor", "interior.lighting"])
        self.assertEqual(after["revision"]["changes"][0]["before"], "开启")
        self.assertEqual(after["revision"]["changes"][0]["after"], "关闭")
        with patch("requirements.ask_model.chat",
                   return_value=(reply({"patch": {"interior.lighting": False}, "notes": ["关闭室内照明，保留家具与装饰"]}), meta())):
            dim, _ = requirements.revise_card(before, "室内不要灯")
        self.assertEqual(dim["interior"], {"enabled": True, "furniture": True, "decor": True, "lighting": False})
        self.assertEqual(dim["revision"]["changes"], [
            {"field": "interior.lighting", "label": "室内照明", "before": "有", "after": "无"},
        ])
        # Interior already off: disabling an already-off part is a real no-op and must raise.
        already_off = after
        with patch("requirements.ask_model.chat",
                   return_value=(reply({"patch": {"interior.lighting": False}, "notes": ["照明已经是关闭的"]}), meta())) as chat:
            with self.assertRaises(ValueError) as ctx:
                requirements.revise_card(already_off, "再关一次灯")
        self.assertTrue(str(ctx.exception).startswith("没有可应用的改动："))
        self.assertEqual(chat.call_count, 1)

    def test_crypt_enable_depth_clamp_and_lower_bound(self):
        before = make_card()
        with patch("requirements.ask_model.chat",
                   return_value=(reply({"patch": {"crypt.enabled": True, "crypt.depth": 5}, "notes": ["开启地下石墓室"]}), meta())):
            after, _ = requirements.revise_card(before, "加一个地下墓室")
        self.assertEqual(after["crypt"], {"enabled": True, "depth": 8})
        by_field = {c["field"]: c for c in after["revision"]["changes"]}
        self.assertEqual(set(by_field), {"crypt.enabled", "crypt.depth"})
        self.assertEqual(by_field["crypt.enabled"], {"field": "crypt.enabled", "label": "地下石墓室", "before": "关闭", "after": "开启"})
        self.assertEqual(by_field["crypt.depth"], {"field": "crypt.depth", "label": "墓室深度", "before": "9 级台阶", "after": "8 级台阶"})
        with patch("requirements.ask_model.chat",
                   return_value=(reply({"patch": {"crypt.enabled": True, "crypt.depth": 12}, "notes": ["开更深的地下石墓室"]}), meta())):
            deep, _ = requirements.revise_card(after, "地下墓室再挖深一些")
        self.assertEqual(deep["crypt"], {"enabled": True, "depth": 12})
        self.assertEqual(deep["revision_number"], 3)
        self.assertEqual(deep["revision"]["parent_version"], 2)
        self.assertEqual(deep["revision"]["changes"], [
            {"field": "crypt.depth", "label": "墓室深度", "before": "8 级台阶", "after": "12 级台阶"},
        ])

    def test_title_summary_vision_palette_highlights_and_garden_text_update(self):
        before = make_card()
        patch_values = {
            "title": "晨光花庭", "summary": "想要一座更明快的花庭圣所",
            "vision": "晨光穿过白墙与青绿屋顶，照亮对称花庭",
            "palette_direction": "清晨暖金、海晶青绿与石英白",
            "highlights": ["晨光白墙", "青绿屋顶", "对称花庭"],
            "garden_theme": "清晨薄雾里的对称花庭与暖色灯柱",
        }
        with patch("requirements.ask_model.chat",
                   return_value=(reply({"patch": patch_values, "notes": ["文案更偏向清晨花园的氛围"]}), meta())):
            after, _ = requirements.revise_card(before, "名字和整体感觉更清新、更有晨光花园感")
        for key, value in patch_values.items():
            self.assertEqual(after[key], value, key)
        self.assertEqual([c["field"] for c in after["revision"]["changes"]],
                         ["title", "summary", "vision", "palette_direction", "highlights", "garden_theme"])
        by_field = {c["field"]: c for c in after["revision"]["changes"]}
        self.assertEqual(by_field["title"], {"field": "title", "label": "建筑名", "before": "晨雾圣所", "after": "晨光花庭"})
        self.assertEqual(by_field["highlights"], {"field": "highlights", "label": "设计亮点",
                                                  "before": "白墙青顶 / 晨雾花园", "after": "晨光白墙 / 青绿屋顶 / 对称花庭"})

    def test_assumptions_and_unsupported_are_replaced_when_lists_are_given(self):
        before = make_card(base_raw(
            style="royal_cathedral", roof_style="gable", towers=True, buttresses=True, portico=False,
            assumptions=["原有假设甲", "原有假设乙"], unsupported=["原有不支持X"],
        ))
        self.assertEqual(before["assumptions"], ["原有假设甲", "原有假设乙"])
        self.assertEqual(before["unsupported"], ["原有不支持X"])
        with patch("requirements.ask_model.chat",
                   return_value=(reply({"patch": {"fountain": False},
                                        "assumptions": ["花园改为更对称的布局"],
                                        "unsupported": ["暂不支持指定灯光的色温与亮度数值"],
                                        "notes": ["去掉中央喷泉；指定灯光的色温做不到"]}), meta())):
            after, _ = requirements.revise_card(before, "去掉喷泉，把灯光改成偏暖的色温")
        self.assertEqual(after["fountain"], False)
        self.assertEqual(after["assumptions"], ["花园改为更对称的布局"])
        self.assertEqual(after["unsupported"], ["暂不支持指定灯光的色温与亮度数值"])
        self.assertEqual(after["revision"]["changes"], [
            {"field": "fountain", "label": "中央喷泉", "before": "有", "after": "无"},
        ])

    def test_missing_assumption_lists_fall_back_to_before_and_auto_notes_are_not_duplicated(self):
        before = make_card(base_raw(
            style="royal_cathedral", roof_style="gable", towers=True, buttresses=True, portico=True,
            assumptions=["原有假设甲", "原有假设乙"], unsupported=["原有不支持X"],
        ))
        # Twin towers occupy the facade, so normalize added the automatic note once.
        self.assertEqual(before["portico"], False)
        self.assertEqual(before["assumptions"], [TOWER_NOTE, "原有假设甲", "原有假设乙"])
        with patch("requirements.ask_model.chat",
                   return_value=(reply({"patch": {"trees": 5}, "notes": ["花园乔木增加到五棵"]}), meta())):
            after, _ = requirements.revise_card(before, "花园里再加一棵树")
        self.assertEqual(after["trees"], 5)
        self.assertEqual(after["assumptions"], before["assumptions"])
        self.assertEqual(after["assumptions"].count(TOWER_NOTE), 1)
        self.assertEqual(after["unsupported"], ["原有不支持X"])
        self.assertEqual(after["revision"]["changes"], [
            {"field": "trees", "label": "花园乔木", "before": "4 棵", "after": "5 棵"},
        ])
        # Non-list values also fall back rather than crash or erase the lists.
        non_list_reply = reply({"patch": {"trees": 6}, "assumptions": "不是列表", "unsupported": "不是列表"})
        with patch("requirements.ask_model.chat", return_value=(non_list_reply, meta())):
            again, _ = requirements.revise_card(after, "花园乔木改成六棵")
        self.assertEqual(again["trees"], 6)
        self.assertEqual(again["assumptions"], before["assumptions"])
        self.assertEqual(again["unsupported"], ["原有不支持X"])
        self.assertEqual(again["revision_number"], 3)

    def test_assumptions_truncated_by_model_are_cleaned_and_limits_hold(self):
        before = make_card()
        with patch("requirements.ask_model.chat",
                   return_value=(reply({"patch": {"fountain": False},
                                        "assumptions": ["一", "二", "三", "四", "五", "六", "七", "八"],
                                        "notes": ["一", "二", "三", "四", "五", "六"]}), meta())):
            after, _ = requirements.revise_card(before, "去掉喷泉")
        self.assertLessEqual(len(after["assumptions"]), 6)
        self.assertEqual(after["assumptions"], ["一", "二", "三", "四", "五", "六"])
        self.assertEqual(after["revision"]["notes"], ["一", "二", "三", "四"])
        self.assertEqual(len(after["revision"]["notes"]), 4)


class ReviseReferenceAndSecurityTests(unittest.TestCase):
    def test_revision_preserves_reference_and_original_text_across_versions(self):
        ref = image_reference(provider="heuristic", level="mood")
        before = make_card(reference=ref)
        # Simulate a card already at version 3 with an old revision record.
        before["revision_number"] = 3
        before["revision"] = {"version": 3, "parent_version": 2, "feedback": "上一轮的反馈",
                              "changes": [{"field": "trees", "label": "花园乔木", "before": "4 棵", "after": "6 棵"}],
                              "notes": ["旧修订说明"]}
        before_snapshot = copy.deepcopy(before)
        payload = {"patch": {"fountain": False, "trees": 6}, "notes": ["去掉喷泉，并把乔木增加到六棵"]}
        with patch("requirements.ask_model.chat", return_value=(reply(payload), meta())) as chat:
            after, info = requirements.revise_card(before, "再改一版：去掉喷泉，树加到六棵")
        self.assertEqual(before, before_snapshot)
        self.assertEqual(after["revision_number"], 4)
        self.assertEqual(after["revision"]["version"], 4)
        self.assertEqual(after["revision"]["parent_version"], 3)
        self.assertEqual(after["revision"]["feedback"], "再改一版：去掉喷泉，树加到六棵")
        self.assertEqual(after["revision"]["changes"], [
            {"field": "fountain", "label": "中央喷泉", "before": "有", "after": "无"},
            {"field": "trees", "label": "花园乔木", "before": "4 棵", "after": "6 棵"},
        ])
        self.assertEqual(after["revision"]["notes"], ["去掉喷泉，并把乔木增加到六棵"])
        # No stale revision fields from the previous version leak into the new record.
        self.assertNotIn("previous", after["revision"])
        self.assertNotEqual(after["revision"], before["revision"])
        self.assertNotIn("上一轮的反馈", json.dumps(after["revision"], ensure_ascii=False))
        self.assertNotIn("旧修订说明", json.dumps(after["revision"], ensure_ascii=False))
        # Reference metadata and original text survive without re-uploading anything.
        self.assertEqual(after["input_mode"], "image")
        self.assertEqual(after["reference"], before["reference"])
        self.assertIsNot(after["reference"], before["reference"])
        self.assertIsNot(after["reference"]["observation"], before["reference"]["observation"])
        self.assertEqual(after["reference_level"], "mood")
        self.assertEqual(after["reference_label"], "配色与氛围")
        self.assertEqual(after["original_text"], ORIGINAL_TEXT)
        self.assertEqual(after["assumptions"].count(HEURISTIC_NOTE), 1)
        self.assertIn(HEURISTIC_NOTE, after["assumptions"])
        self.assertEqual(after["layout"]["garden"]["trees"], 6)
        self.assertEqual(after["layout"]["fountain"], False)
        self.assertEqual(after["fountain"], False)
        self.assertEqual(info["input_mode"], "image")
        # The model received the current brief and the image context as background only.
        user = chat.call_args.args[0][1]["content"]
        self.assertIn("当前需求卡 design_brief（版本 v3", user)
        self.assertIn(ref["observation"]["summary"], user)
        self.assertIn("再改一版：去掉喷泉，树加到六棵", user)
        self.assertNotIn("data:image", user)
        json.dumps(after, ensure_ascii=False, allow_nan=False)

    def test_vlm_reference_is_preserved_without_heuristic_disclaimer(self):
        before = make_card(reference=image_reference(provider="vlm", level="layout"))
        self.assertEqual(before["reference_level"], "layout")
        self.assertEqual(before["reference_label"], "体量与布局")
        self.assertNotIn(HEURISTIC_NOTE, before["assumptions"])
        with patch("requirements.ask_model.chat",
                   return_value=(reply({"patch": {"lanterns": 8}, "notes": ["增加花园灯柱数量"]}), meta())):
            after, info = requirements.revise_card(before, "多放几盏花园灯柱")
        self.assertEqual(after["input_mode"], "image")
        self.assertEqual(after["reference_level"], "layout")
        self.assertEqual(after["reference_label"], "体量与布局")
        self.assertEqual(after["reference"], before["reference"])
        self.assertEqual(after["reference"]["provider"], "vlm")
        self.assertEqual(after["original_text"], ORIGINAL_TEXT)
        self.assertNotIn(HEURISTIC_NOTE, after["assumptions"])
        self.assertEqual(info["input_mode"], "image")

    def test_updated_assumption_list_cannot_drop_the_heuristic_disclaimer(self):
        before = make_card(reference=image_reference(provider="heuristic"))
        response = {"patch": {"trees": 6}, "assumptions": ["只保留晨雾花园氛围"],
                    "notes": ["把花园乔木增加到六棵"]}
        with patch("requirements.ask_model.chat", return_value=(reply(response), meta())):
            after, _ = requirements.revise_card(before, "树多一点，花园保持安静")
        self.assertEqual(after["assumptions"], ["只保留晨雾花园氛围", HEURISTIC_NOTE])
        self.assertEqual(after["assumptions"].count(HEURISTIC_NOTE), 1)
        self.assertEqual(after["trees"], 6)
        self.assertEqual(after["revision"]["changes"], [
            {"field": "trees", "label": "花园乔木", "before": "4 棵", "after": "6 棵"},
        ])

    def test_malicious_card_and_patch_cannot_inject_layout_or_unknown_fields(self):
        # Browser-supplied card with forged derived fields and oversized layout values.
        malicious = base_raw(
            style="celestial_temple", roof_style="dome", scale="balanced",
            layout={"hall_width": 999, "hall_length": 999, "wall_height": 999,
                    "roof_style": "gable", "roof_height": 999, "towers": {"enabled": True},
                    "fountain": False},
            style_label="伪造风格", scale_label="伪造规模", scope_note="伪造范围",
            input_mode="text", reference_level="layout", revision_number=1,
            injected="<script>alert(1)</script>",
        )
        malicious_snapshot = copy.deepcopy(malicious)
        payload = {
            "patch": {
                "layout": {"hall_width": 21, "wall_length": 31, "wall_height": 18, "roof_height": 999},
                "roof_height": 99, "dome": {"height": 99}, "walls": 10, "injected": True,
                "fountain": False,
            },
            "notes": ["去掉喷泉（patch 中的 layout 等非白名单键被忽略）"],
            "injected": "drop",
        }
        with patch("requirements.ask_model.chat", return_value=(reply(payload), meta())):
            after, info = requirements.revise_card(malicious, "去掉喷泉")
        # Caller's untrusted object is untouched.
        self.assertEqual(malicious, malicious_snapshot)
        # Normalized from scratch: forged labels and layout values are gone.
        self.assertEqual(after["title"], "晨雾圣所")
        self.assertEqual(after["style"], "celestial_temple")
        self.assertEqual(after["style_label"], "星穹圣殿")
        self.assertEqual(after["scale_label"], "均衡")
        self.assertEqual(after["towers"], False)
        self.assertEqual(after["portico"], True)
        self.assertEqual(after["fountain"], False)
        self.assertEqual(after["layout"]["hall_width"], 19)
        self.assertEqual(after["layout"]["hall_length"], 27)
        self.assertEqual(after["layout"]["wall_height"], 14)
        self.assertEqual(after["layout"]["roof_style"], "dome")
        self.assertEqual(after["layout"]["roof_height"], 10)
        self.assertEqual(after["layout"]["towers"]["enabled"], False)
        self.assertEqual(after["layout"]["portico"], True)
        self.assertFalse(after["layout"]["fountain"])
        for forbidden in ("roof_height", "dome", "walls", "evil", "injected"):
            self.assertNotIn(forbidden, after)
        self.assertEqual([c["field"] for c in after["revision"]["changes"]], ["fountain"])
        self.assertEqual(after["revision"]["changes"][0]["before"], "有")
        self.assertEqual(after["revision"]["changes"][0]["after"], "无")
        self.assertNotIn("injected", after["revision"])
        self.assertEqual(info["input_mode"], "text")

    def test_patch_with_only_unknown_keys_never_applies_and_non_object_patch_retries(self):
        card = make_card()
        # A normal whitelisted edit still works after attempts that only carried junk.
        replies = [
            (reply({"patch": {"layout": {"hall_width": 21}, "roof_height": 99}, "notes": ["试图改布局"]}), meta()),
            (reply({"patch": "fountain=false", "notes": ["错误类型"]}), meta()),
            (reply({"patch": {"fountain": False}, "notes": ["去掉喷泉"]}), meta()),
        ]
        with patch("requirements.ask_model.chat", side_effect=replies) as chat:
            after, info = requirements.revise_card(card, "去掉喷泉")
        self.assertEqual(chat.call_count, 3)
        self.assertEqual(info["attempt"], 3)
        self.assertEqual(after["layout"], make_card(base_raw(fountain=False))["layout"])
        self.assertEqual(after["fountain"], False)
        self.assertEqual(after["revision_number"], 2)
        self.assertEqual(card["revision_number"], 1)
        self.assertTrue(card["fountain"])


class SummaryConsistencyTests(unittest.TestCase):
    def test_enabling_crypt_repairs_stale_no_basement_summary(self):
        before = make_card(base_raw(
            title="霜顶圣殿", summary="哥特童话圣殿，室内长椅暖光，无地下室。",
            style="royal_cathedral", roof_style="gable", towers=True, buttresses=True, portico=False,
            crypt={"enabled": False, "depth": 9},
        ))
        with patch("requirements.ask_model.chat",
                   return_value=(reply({"patch": {"crypt.enabled": True, "crypt.depth": 10}, "notes": ["增加 10 级石墓室"]}), meta())):
            after, _ = requirements.revise_card(before, "增加可探索的 10 级地下石墓室")
        self.assertTrue(after["crypt"]["enabled"])
        self.assertEqual(after["crypt"]["depth"], 10)
        self.assertNotIn("无地下室", after["summary"])
        self.assertIn("10 级台阶", after["summary"])
        self.assertIn("可探索地下石墓室", after["summary"])
        fields = [c["field"] for c in after["revision"]["changes"]]
        self.assertIn("summary", fields)
        self.assertEqual(fields[:2], ["summary", "crypt.enabled"])

    def test_reopening_interior_repairs_bare_shell_summary(self):
        before = make_card(base_raw(
            summary="一座朴素空壳教堂，不设室内陈设。",
            interior={"enabled": False, "furniture": False, "decor": False, "lighting": False},
        ))
        with patch("requirements.ask_model.chat",
                   return_value=(reply({"patch": {"interior.enabled": True}, "notes": ["恢复整套室内陈设"]}), meta())):
            after, _ = requirements.revise_card(before, "把室内家具、装饰和灯都恢复")
        self.assertTrue(after["interior"]["enabled"])
        self.assertNotIn("朴素空壳", after["summary"])
        self.assertIn("风格化室内陈设与照明", after["summary"])
        fields = [c["field"] for c in after["revision"]["changes"]]
        self.assertIn("summary", fields)
        self.assertIn("interior.enabled", fields)

    def test_consistent_summary_is_not_overwritten_by_the_guard(self):
        before = make_card()
        original = before["summary"]
        with patch("requirements.ask_model.chat",
                   return_value=(reply({"patch": {"trees": 7}, "notes": ["增加花园乔木"]}), meta())):
            after, _ = requirements.revise_card(before, "花园树多一点")
        self.assertEqual(after["summary"], original)
        self.assertEqual([c["field"] for c in after["revision"]["changes"]], ["trees"])

    def test_scale_change_repairs_stale_small_scale_summary(self):
        before = make_card(base_raw(
            scale="compact",
            summary="一座精致规模的月影观星台，深蓝穹顶配银白墙体，神秘梦幻。",
            interior={"enabled": True, "furniture": True, "decor": True, "lighting": True},
        ))
        self.assertEqual(before["scale"], "compact")
        with patch("requirements.ask_model.chat",
                   return_value=(reply({"patch": {"scale": "grand", "crypt.enabled": True, "crypt.depth": 10},
                                        "notes": ["规模改为宏伟", "新增可探索的 10 级地下石墓室"]}), meta())):
            after, _ = requirements.revise_card(before, "规模改为宏伟，并增加可探索的10级地下石墓室")
        self.assertEqual(after["scale"], "grand")
        self.assertNotIn("精致", after["summary"])
        self.assertIn("宏伟", after["summary"])
        self.assertIn("可探索地下石墓室", after["summary"])
        self.assertIn("10 级台阶", after["summary"])
        fields = [c["field"] for c in after["revision"]["changes"]]
        self.assertEqual(fields[0], "summary")
        self.assertIn("scale", fields)
        self.assertIn("crypt.enabled", fields)

    def test_disabled_decoration_is_not_reported_as_an_unsupported_wish(self):
        before = make_card()
        claims = [
            "去掉挂毯和花槽装饰：工坊按风格模板程序化生成室内装饰，无法逐件关闭特定装饰类型",
            "无法指定灯色或色温数值",
            "无法逐件定制装饰造型",
        ]
        with patch("requirements.ask_model.chat",
                   return_value=(reply({"patch": {"interior.decor": False}, "unsupported": claims, "notes": ["关闭装饰类，保留长椅和暖光"]}), meta())):
            after, _ = requirements.revise_card(before, "去掉挂毯和花槽，保留长椅和暖光")
        self.assertFalse(after["interior"]["decor"])
        self.assertTrue(after["interior"]["furniture"])
        self.assertTrue(after["interior"]["lighting"])
        self.assertEqual(after["unsupported"], claims[1:])

    def test_enabled_crypt_drops_flat_cannot_generate_claim_but_keeps_real_limits(self):
        before = make_card()
        claims = ["无法生成地下室", "无法生成超过 12 级的任意地下室", "无法指定灯色或色温数值"]
        with patch("requirements.ask_model.chat",
                   return_value=(reply({"patch": {"crypt.enabled": True}, "unsupported": claims, "notes": ["开启地下石墓室"]}), meta())):
            after, _ = requirements.revise_card(before, "增加地下墓室")
        self.assertTrue(after["crypt"]["enabled"])
        self.assertEqual(after["unsupported"], claims[1:])

    def test_enabled_crypt_does_not_refuse_the_template_it_just_enabled(self):
        before = make_card()
        claims = [
            "可探索的地下石墓室：工坊仅程序化生成风格模板，不是自由设计的可探索户型",
            "自由设计的可探索户型：工坊仅程序化生成风格模板，不是任意户型",
            "无法生成超过 12 级的任意地下室",
            "无法指定灯色或色温数值",
        ]
        notes = [
            "规模由均衡改为宏伟，已同步更新 assumptions。",
            "新增10级地下石墓室，已开启 crypt.enabled 并设 depth=10。",
            "室内暖光保持开启，未做改动。",
            "关于‘可探索’：工坊只生成风格模板，不做自由可探索户型，已记入 unsupported。",
        ]
        with patch("requirements.ask_model.chat",
                   return_value=(reply({"patch": {"scale": "grand", "crypt.enabled": True, "crypt.depth": 10},
                                        "unsupported": claims, "notes": notes}), meta())):
            after, _ = requirements.revise_card(before, "规模改为宏伟，并增加可探索的10级地下石墓室，保留室内暖光。")
        self.assertEqual(after["scale"], "grand")
        self.assertEqual(after["crypt"], {"enabled": True, "depth": 10})
        self.assertEqual(after["unsupported"], claims[1:])
        self.assertEqual(after["revision"]["notes"][:3], notes[:3])
        self.assertIn("程序化石墓模板", after["revision"]["notes"][3])
        self.assertNotIn("不做自由可探索", after["revision"]["notes"][3])
        self.assertNotIn("已记入 unsupported", after["revision"]["notes"][3])


class NoChangeTests(unittest.TestCase):
    def test_empty_patch_raises_without_bumping_version_or_retrying(self):
        before = make_card()
        snapshot = copy.deepcopy(before)
        response = {"patch": {}, "notes": ["“更暖的灯光”只能调整文字氛围，或开关室内照明，无法在这里直接改成具体灯色"],
                    "unsupported": ["不能指定灯光的色温或亮度数值"]}
        with patch("requirements.ask_model.chat", return_value=(reply(response), meta())) as chat:
            with self.assertRaises(ValueError) as ctx:
                requirements.revise_card(before, "把灯的色温调暖到 3000K")
        message = str(ctx.exception)
        self.assertTrue(message.startswith("没有可应用的改动："), message)
        self.assertIn(response["notes"][0], message)
        self.assertIn("当前做不到：", message)
        self.assertIn(response["unsupported"][0], message)
        # A semantic no-op is final for this turn: it is not retried and no version is produced.
        self.assertEqual(chat.call_count, 1)
        self.assertEqual(before, snapshot)
        self.assertEqual(before["revision_number"], 1)
        self.assertIsNone(before["revision"])

    def test_empty_patch_without_notes_still_gives_a_readable_reason(self):
        before = make_card()
        with patch("requirements.ask_model.chat", return_value=(reply({"patch": {}}), meta())) as chat:
            with self.assertRaises(ValueError) as ctx:
                requirements.revise_card(before, "没什么具体要改的")
        self.assertTrue(str(ctx.exception).startswith("没有可应用的改动："))
        self.assertEqual(chat.call_count, 1)

    def test_patch_that_only_repeats_current_values_counts_as_no_change(self):
        before = make_card()
        snapshot = copy.deepcopy(before)
        response = {"patch": {"fountain": True, "roof_style": "dome", "crypt.enabled": False, "interior.enabled": True},
                    "notes": ["这些字段已经和当前卡一致，没有可应用的改动"]}
        with patch("requirements.ask_model.chat", return_value=(reply(response), meta())) as chat:
            with self.assertRaises(ValueError) as ctx:
                requirements.revise_card(before, "保持原样")
        self.assertTrue(str(ctx.exception).startswith("没有可应用的改动："), str(ctx.exception))
        self.assertIn("没有可应用的改动", str(ctx.exception))
        self.assertEqual(chat.call_count, 1)
        self.assertEqual(before, snapshot)
        self.assertEqual(before["revision_number"], 1)

    def test_repeated_feedback_after_successful_revision_can_still_be_a_noop(self):
        before = make_card()
        with patch("requirements.ask_model.chat",
                   return_value=(reply({"patch": {"fountain": False}, "notes": ["已去掉喷泉"]}), meta())):
            after, _ = requirements.revise_card(before, "去掉喷泉")
        self.assertEqual(after["revision_number"], 2)
        snapshot = copy.deepcopy(after)
        # The same feedback again yields an empty patch from the model: raise, keep version 2.
        with patch("requirements.ask_model.chat",
                   return_value=(reply({"patch": {}, "notes": ["中央喷泉已经是关闭状态，无需再改"]}), meta())) as chat:
            with self.assertRaises(ValueError) as ctx:
                requirements.revise_card(after, "去掉喷泉")
        self.assertTrue(str(ctx.exception).startswith("没有可应用的改动："), str(ctx.exception))
        self.assertIn("无需再改", str(ctx.exception))
        self.assertEqual(chat.call_count, 1)
        self.assertEqual(after, snapshot)
        self.assertEqual(after["revision_number"], 2)
        self.assertEqual(after["revision"]["version"], 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
