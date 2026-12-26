"""A cold start reads source text, identifies missing inputs, and leaves the Home alone."""

from pathlib import Path
from unittest.mock import patch
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "code" / "personal-agent-os" / "scripts"))
from paos_context import _linked_task_texts, guidance_text, read_context, read_current_task
from paos_guidance import DELIVERY_GUIDE, RESUME_GUIDE, guide_excerpt, resolve_guide_ref, with_guidance_hint
from paos_todo import render_todo


class ContextReadTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.home = self.root / "Workstations" / "S001"
        (self.home / "mailbox").mkdir(parents=True)
        self.ref = dict(
            project_root=str(self.root),
            home_path=str(self.home),
            home_id="S001",
            home_kind="project_agent",
        )
        (self.root / "AGENTS.md").write_text("[共同背景](background.md)", encoding="utf8")
        (self.root / "INDEX.md").write_text("Business outcome\n", encoding="utf8")
        (self.root / "TEAM.md").write_text("### S001\nReview\n### S002\nOther role\n", encoding="utf8")
        (self.root / "background.md").write_text("Why it matters", encoding="utf8")
        (self.home / "ENTRY.md").write_text("Start here", encoding="utf8")
        (self.home / "TODO.md").write_text(
            render_todo(
                home_kind="project_agent",
                home_id="S001",
                project_id="3002",
                objective="Read",
                next_action="Use the original",
                tasks=[
                    dict(id="T1", title="Read first message", source_refs=["mail:one"], state="doing"),
                    dict(id="T2", title="Other responsibility", state="todo"),
                ],
            ),
            encoding="utf8",
        )
        self.source = self.home / "mailbox" / "one.md"
        self.source.write_text("The actual request", encoding="utf8")

    def test_phase_includes_current_role_and_original_not_other_task(self):
        before = {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        got = read_context(self.ref, staff_number="S001", task_id="T1", reason="compact")
        self.assertTrue(got["ok"], got["missing"])
        bodies = {d["kind"]: d["body"] for d in got["documents"]}
        self.assertEqual(bodies["input"], "The actual request")
        self.assertIn("Review", bodies["role"])
        self.assertNotIn("Other role", bodies["role"])
        self.assertIn("S002", bodies["team"])
        self.assertIn("Other role", bodies["team"])
        self.assertIn("T1", bodies["task"])
        self.assertNotIn("Other responsibility", "\n".join(bodies.values()))
        self.assertEqual(
            before,
            {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob("*") if p.is_file()},
        )

    def test_recovery_lists_named_task_collaborators_and_project_team(self):
        self.team = self.root / "TEAM.md"
        self.team.write_text(
            "## 当前成员\n"
            "### S001\n"
            "- 成员状态：在队。\n"
            "- 职责/专长：复核。\n"
            "- Harness：OpenCode。\n"
            "- 工位与联系：[ENTRY](Workstations/S001/ENTRY.md)。\n"
            "### S002\n"
            "- 成员状态：在队。\n"
            "- 职责/专长：Other role\n"
            "- Harness：OpenCode。\n"
            "### S902\n"
            "- 成员状态：在队。\n"
            "- 职责/专长：视频裁切。\n"
            "- Harness：DSH web。\n"
            "- 工位与联系：[ENTRY](Workstations/S902/ENTRY.md)。\n"
            "### S903\n"
            "- 成员状态：在队。\n"
            "- 职责/专长：字幕整理。\n"
            "- Harness：DSH web。\n"
            "### S904\n"
            "- 成员状态：暂停保留。\n"
            "- 职责/专长：旧视频任务。\n"
            "- Harness：DSH web。\n",
            encoding="utf8",
        )
        (self.root / "Works").mkdir()
        (self.root / "Works" / "intent.md").write_text(
            "## now\n本任务由 S903 整理字幕。\n## past\nS908 旧工作。\n", encoding="utf8"
        )
        (self.root / "PROJECTS.md").write_text(
            "# 项目名册\n\n## 其他项目\n项目 9001：[项目首页](<file:///example/INDEX.md>)\n\n"
            "| 员工 | 职责 | 运行端 | 当前工作 |\n"
            "| --- | --- | --- | --- |\n"
            "| [S905](<file:///example/Workstations/S905/ENTRY.md>) | 视频观察 | DSH web | "
            "[待办](<file:///example/Workstations/S905/TODO.md>) |\n",
            encoding="utf8",
        )
        path = self.home / "TODO.md"
        path.write_text(path.read_text("utf8").replace(
            "Read first message",
            "Read first message\n视频交 S902；跨项目咨询 S905。\n"
            "- [意图](../../Works/intent.md#now)\n- [外部](../outside.md)",
        ), encoding="utf8")

        got = read_context(self.ref, staff_number="S001", task_id="T1", reason="compact")
        self.assertTrue(got["ok"], got["missing"])
        team = next(document["body"] for document in got["documents"] if document["kind"] == "team")
        self.assertIn("本次约定（仅结构化分工）", team)
        self.assertIn("本任务无结构化分工记录", team)
        self.assertIn("普通提及（仅实职、状态与出处，不作派工）", team)
        self.assertIn("S902（3002 · DSH web）", team)
        self.assertIn("视频交 S902", team)
        self.assertIn("视频裁切", team)
        self.assertNotIn("约定依据", team.split("S902（", 1)[1].splitlines()[0])
        self.assertIn("S903（3002 · DSH web）", team)
        self.assertIn("字幕整理", team)
        self.assertNotIn("S908", team)
        self.assertIn("S905（9001 · DSH web）", team)
        self.assertIn("视频观察", team)
        self.assertIn("S002 · OpenCode · Other role", team)
        inactive = team.split("本项目 TEAM 非在队成员（按原态列出）：", 1)[1].split("本项目在队成员：", 1)[0]
        self.assertIn("旧视频任务", inactive)
        active = team.split("本项目在队成员：", 1)[1]
        self.assertNotIn("S904", active)
        self.assertIn("名册入口", team)
        self.assertIn("PROJECTS.md", team)
        turn = read_context(self.ref, staff_number="S001", task_id="T1", reason="turn")
        self.assertFalse(any(document["kind"] == "team" for document in turn["documents"]))

    def test_recovery_without_named_contact_gives_roster_entry_not_keyword_guess(self):
        self.team = self.root / "TEAM.md"
        self.team.write_text(
            "## 当前成员\n"
            "### S001\n"
            "- 成员状态：在队。\n"
            "- 职责/专长：复核。\n"
            "### S902\n"
            "- 成员状态：在队。\n"
            "- 职责/专长：视频裁切。\n"
            "- Harness：DSH web。\n",
            encoding="utf8",
        )
        path = self.home / "TODO.md"
        path.write_text(path.read_text("utf8").replace(
            "Read first message", "Read first message\n需要视频切片，但没有指定联系人。",
        ), encoding="utf8")
        got = read_context(self.ref, staff_number="S001", task_id="T1", reason="compact")
        self.assertTrue(got["ok"], got["missing"])
        team = next(document["body"] for document in got["documents"] if document["kind"] == "team")
        self.assertIn("本任务无结构化分工记录", team)
        self.assertIn("普通提及（仅实职、状态与出处，不作派工）", team)
        self.assertNotIn("约定依据：", team)
        self.assertNotIn("S902（", team)
        self.assertIn("名册入口", team)
        self.assertIn("PROJECTS.md", team)

    def test_recovery_marks_unknown_contact_and_missing_original_without_blocking(self):
        from paos_todo import parse_todo

        self.team = self.root / "TEAM.md"
        self.team.write_text(
            "## 当前成员\n"
            "### S001\n"
            "- 成员状态：在队。\n"
            "- 职责/专长：复核。\n",
            encoding="utf8",
        )
        path = self.home / "TODO.md"
        path.write_text(path.read_text("utf8").replace(
            "Read first message", "Read first message\n视频交 S999；原件 Works/missing.md。",
        ), encoding="utf8")
        todo = parse_todo(path.read_text("utf8"))
        todo["tasks"][0]["source_refs"].append("Works/missing.md")
        path.write_text(render_todo(
            home_kind=todo["home_kind"], home_id=todo["home_id"], project_id=todo["project_id"],
            tasks=todo["tasks"], **todo["current"],
        ), encoding="utf8")
        got = read_context(self.ref, staff_number="S001", task_id="T1", reason="compact")
        self.assertTrue(got["ok"], got["missing"])
        team = next(document["body"] for document in got["documents"] if document["kind"] == "team")
        self.assertIn("[地址/工号待核实: S999]", team)
        self.assertIn("missing.md", team)
        self.assertIn("名册入口", team)
        self.assertIn("PROJECTS.md", team)

    def test_recovery_links_are_home_relative_sectioned_and_project_local(self):
        project = self.root / "project"
        home = project / "Workstations" / "S901"
        home.mkdir(parents=True)
        (project / "Works").mkdir(parents=True)
        (project / "Works" / "story.md").write_text(
            "## now\n当前 S902 接手\n## past\nS908 旧工作\n", encoding="utf8"
        )
        (self.root / "outside.md").write_text("S907 unrelated\n", encoding="utf8")
        home_relative, home_missing = _linked_task_texts(
            "[稿](../../Works/story.md#now)", home, project
        )
        self.assertEqual(home_missing, [])
        self.assertTrue(any("S902" in text and "S908" not in text for text in home_relative))
        project_relative, project_missing = _linked_task_texts(
            "[稿](Works/story.md#now)", home, project
        )
        self.assertEqual(project_missing, [])
        self.assertTrue(any("S902" in text and "S908" not in text for text in project_relative))
        outside_texts, outside_missing = _linked_task_texts(
            "[稿](../outside.md)", home, project
        )
        self.assertEqual(outside_texts, [])
        self.assertIn("../outside.md", outside_missing)

    def test_recovery_keeps_team_role_and_rejects_similar_or_absent_staff(self):
        from paos_todo import parse_todo

        self.team = self.root / "TEAM.md"
        self.team.write_text(
            "## 当前成员\n"
            "### S001\n- 成员状态：在队。\n- 职责/专长：复核。\n"
            "### S902\n- 成员状态：在队。\n- 职责/专长：本库实职。\n"
            "- Harness：OpenCode。\n"
            "### S903\n- 成员状态：不在队。\n- 职责/专长：旧岗。\n",
            encoding="utf8",
        )
        (self.root / "PROJECTS.md").write_text(
            "## 项目 3002\n"
            "| 员工 | 职责 | 运行端 | 当前工作 |\n"
            "| --- | --- | --- | --- |\n"
            "| [S902](<file:///example/ENTRY.md>) | 旧名册 | DSH | - |\n",
            encoding="utf8",
        )
        path = self.home / "TODO.md"
        path.write_text(path.read_text("utf8").replace(
            "Read first message", "Read first message\nS9020 旧记录\n当前 S902 接手",
        ), encoding="utf8")
        todo = parse_todo(path.read_text("utf8"))
        todo["tasks"][0]["source_refs"].append("Works/S902/report.md")
        path.write_text(render_todo(
            home_kind=todo["home_kind"], home_id=todo["home_id"], project_id=todo["project_id"],
            tasks=todo["tasks"], **todo["current"],
        ), encoding="utf8")
        got = read_context(self.ref, staff_number="S001", task_id="T1", reason="compact")
        self.assertTrue(got["ok"], got["missing"])
        team = next(document["body"] for document in got["documents"] if document["kind"] == "team")
        s902 = next(line for line in team.splitlines() if line.startswith("- S902（"))
        self.assertIn("本库实职", s902)
        self.assertNotIn("旧名册", s902)
        self.assertNotIn("S9020", s902)
        self.assertIn("旧岗", team)
        active = team.split("本项目在队成员：", 1)[1]
        self.assertNotIn("S903", active)
        self.assertIn("S9020", team)

    def test_recovery_never_infers_staff_from_task_or_legacy_id(self):
        from paos_context import _structured_refs
        raw = ["assign:rooter-001/T-S901-pilot", "assign:3002-s002/job-S903"]
        direct = "assign:S902/T-S907"
        self.assertEqual(_structured_refs(raw + [direct]), ([("S902", direct)], raw))

    def test_recovery_only_uses_summary_and_two_trailing_journal_sections(self):
        from paos_context import _linked_task_texts
        (self.root / "journal.md").write_text(
            "S901 summary\n## old\nS902 past\n## recent\nS903 copy\n## last\nS904 edit",
            encoding="utf8")
        texts, missing = _linked_task_texts("[journal](journal.md)", self.home, self.root)
        self.assertFalse(missing)
        self.assertNotIn("S902", texts[0])
        for staff in ("S901", "S903", "S904"):
            self.assertIn(staff, texts[0])
        selected, _ = _linked_task_texts("[old](journal.md#old)", self.home, self.root)
        self.assertEqual(selected, ["## old\nS902 past"])

    def test_recovery_only_structured_assignments_are_agreements(self):
        from paos_todo import parse_todo

        self.team = self.root / "TEAM.md"
        self.team.write_text(
            "## 当前成员\n"
            "### S001\n- 成员状态：在队。\n- 职责/专长：复核。\n"
            "### S902\n- 成员状态：在队。\n- 职责/专长：本库实职。\n"
            "- Harness：OpenCode。\n"
            "### S903\n- 成员状态：暂停保留。\n- 职责/专长：旧岗。\n",
            encoding="utf8",
        )
        (self.root / "PROJECTS.md").write_text(
            "项目 3002\n| S903 | 旧名册角色 | DSH | - |\n", encoding="utf8"
        )
        path = self.home / "TODO.md"
        path.write_text(path.read_text("utf8").replace(
            "Read first message", "Read first message\nS902 参与讨论，S903 待定。",
        ), encoding="utf8")
        todo = parse_todo(path.read_text("utf8"))
        todo["tasks"][0]["source_refs"] += [
            "assign:S902/T2",
            "team-member:S903",
        ]
        path.write_text(render_todo(
            home_kind=todo["home_kind"], home_id=todo["home_id"], project_id=todo["project_id"],
            tasks=todo["tasks"], **todo["current"],
        ), encoding="utf8")
        got = read_context(self.ref, staff_number="S001", task_id="T1", reason="compact")
        self.assertTrue(got["ok"], got["missing"])
        team = next(document["body"] for document in got["documents"] if document["kind"] == "team")
        agreement = team.split("本次约定（仅结构化分工）：", 1)[1].split(
            "普通提及（仅实职、状态与出处，不作派工）：", 1
        )[0]
        self.assertIn("约定依据：assign:S902/T2", agreement)
        self.assertNotIn("S902 参与讨论", agreement)
        self.assertIn("team-member:S903", agreement)
        self.assertIn("状态：暂停保留", agreement)
        self.assertNotIn("旧名册角色", agreement)
        mention = team.split("普通提及（仅实职、状态与出处，不作派工）：", 1)[1]
        self.assertNotIn("S902（", mention.split("本项目 TEAM", 1)[0])
        self.assertNotIn("S903（", mention.split("本项目 TEAM", 1)[0])

    def test_links_and_bold_prose_keep_the_decision_and_structured_fields(self):
        path = self.home / "TODO.md"
        original = path.read_text("utf8")
        notes = "- [讲稿](Works/讲稿.md)\n- [[第四章]]\n  - **决定** 第四章通过\n整套待看"
        path.write_text(original.replace("Read first message", "Read first message\n" + notes), encoding="utf8")
        view = read_context(self.ref, staff_number="S001", reason="request", task_id="T1")
        self.assertTrue(view["ok"], view["missing"])
        body = next(d["body"] for d in view["documents"] if d["kind"] == "task")
        self.assertIn(notes, body)
        self.assertIn("mail:one", body)
        self.assertNotIn("Other responsibility", body)
        for invalid in ("- [ ] **T3** broken", "  - **Waiting: lost"):
            path.write_text(original.replace("Read first message", "Read first message\n" + invalid), encoding="utf8")
            self.assertFalse(read_context(self.ref, staff_number="S001", task_id="T1")["ok"])

    def test_project_section_is_exact_and_ambiguous_anchors_fail(self):
        path = self.root / "draft.md"
        text = "## Before\nignored\n## My title\noriginal\n### Child\ndecision\n~~~\n## My title\n~~~\n## End\nignored"
        for reason in ("request", "turn", "resume"):
            for suffix, error in (("", ""), ("\n## My title", "section_ambiguous")):
                path.write_text(text + suffix, encoding="utf8")
                result = read_context(self.ref, staff_number="S001", reason=reason,
                                      sources=["draft.md#My%20title"])
                if error:
                    self.assertEqual(result["missing"][0]["reason"], error)
                else:
                    original = next(d["body"] for d in result["documents"] if d["kind"] == "input")
                    self.assertIn("decision", original)
                    self.assertNotIn("ignored", original)
        missing = read_context(self.ref, staff_number="S001", reason="request", sources=["draft.md#Gone"])
        self.assertEqual(missing["missing"][0]["reason"], "section_missing")

    def test_turn_reads_current_task_and_navigation_without_default_guide_bodies(self):
        guide_root = self.root / "Guide"
        guide_root.mkdir()
        for file, heading, body in (
            ("ops-entry.md", "### 恢复、收件与记录", "CLI command"),
            ("guide-project-work-world.md", "## 日常顺手维护", "Library rule"),
        ):
            (guide_root / file).write_text(f"{heading}\n\n{body}\n\n## Other\nSKIP ME", encoding="utf8")
        (self.root / "AGENTS.md").unlink()
        got = read_context(self.ref, staff_number="S001", task_id="T1", reason="turn", guide_root=guide_root)
        self.assertTrue(got["ok"], got["missing"])
        self.assertEqual(got["references"], ["mail:one"])
        self.assertEqual([d["kind"] for d in got["documents"]], ["current", "task", "navigation"])
        navigation = got["documents"][-1]["body"]
        for path in (self.home / "ENTRY.md", self.root / "INDEX.md", guide_root.resolve() / "README.md"):
            self.assertIn(f"<{path.as_posix()}>", navigation)
        self.assertIn('paos library search "问题"', navigation)
        bodies = "\n".join(d["body"] for d in got["documents"])
        self.assertIn("Read first message", bodies)
        for text in ("CLI command", "Library rule", "SKIP ME", "The actual request", "Other responsibility", "# Pinned"):
            self.assertNotIn(text, bodies)

    def test_default_hints_and_explicit_sections_follow_the_installed_guide_sources(self):
        guide = self.root.resolve() / "Guide"
        guide.mkdir()
        reference = guide / "Reference"
        for old, new, section, node in (
            ("ops-entry.md", "ops-entry.md", "恢复、收件与记录", ""),
            ("input-cleanup.md", "input-cleanup.md", "阶段交付与回信收尾", "stage"),
            ("guide-project-work-world.md", "project-work-world-full.md", "日常顺手维护", "result"),
            ("mint-checkpoints.md", "mint-checkpoints-full.md", RESUME_GUIDE.split("#")[1], ""),
            ("mint-checkpoints.md", "mint-checkpoints-full.md", DELIVERY_GUIDE.split("#")[1], ""),
        ):
            with self.subTest(old=old, heading=section):
                for folder, name, rule in ((guide, old, "旧布局规则。"), (reference, new, "现行原件规则。")):
                    folder.mkdir(exist_ok=True)
                    original = folder / name
                    original.write_text(f"## {section}\n\n{rule}\n\n## Other\nSKIP ME", encoding="utf8")
                    if folder == reference:
                        (guide / old).write_text(f"[转到原件](Reference/{new})", encoding="utf8")
                    resolved = resolve_guide_ref(f"{old}#{section}", guide)
                    self.assertEqual(resolved, (original, section))
                    self.assertIn(rule, guide_excerpt(resolved))
                    if node:
                        with patch("paos_guidance.GUIDE_ROOT", guide):
                            hint = with_guidance_hint({"ok": True}, node)["guidance_hint"]
                        self.assertEqual(hint["guide_ref"], f"{original.as_posix()}#{section}")
                        self.assertEqual(hint["excerpt"], rule)
                got = read_context(self.ref, staff_number="S001", reason="turn", guide_root=guide,
                                   sources=[f"{guide / old}#{section}", f"file:{reference / new}#{section}"])
                self.assertTrue(got["ok"], got["missing"])
                selected = [d for d in got["documents"] if d["kind"] == "work_guidance"]
                self.assertEqual([(d["path"], d["body"]) for d in selected],
                                 [(str(reference / new), f"## {section}\n\n现行原件规则。")])
                (reference / new).unlink()

    def test_start_guidance_uses_installed_todo_and_mint_section(self):
        guide = self.root / "Guide"
        guide.mkdir()
        original = guide / "TODO-AND-MINT.md"
        original.write_text("## 开工对齐\n\n```paoe-ssot\n阅读原始任务。\n```\n\n## 其他\n不得带入。", encoding="utf8")
        with patch("paos_guidance.GUIDE_ROOT", guide):
            hint = with_guidance_hint({"ok": True}, "claim")["guidance_hint"]
        self.assertEqual(hint["guide_ref"], f"{original.resolve().as_posix()}#开工对齐")
        self.assertEqual(hint["excerpt"], "阅读原始任务。")

    def test_guide_prefix_resolves_same_section_as_guide_relative_path(self):
        guide = self.root / "Guide"
        guide.mkdir()
        original = guide / "TODO-AND-MINT.md"
        original.write_text("## 查看本段收尾\n\n```paoe-ssot\n核对实际成果。\n```\n", encoding="utf8")
        plain = resolve_guide_ref("TODO-AND-MINT.md#查看本段收尾", guide)
        prefixed = resolve_guide_ref("Guide/TODO-AND-MINT.md#查看本段收尾", guide)
        self.assertEqual(prefixed, plain)
        self.assertEqual(guide_excerpt(prefixed), guide_excerpt(plain))
        self.assertIsNone(resolve_guide_ref("Guide/../private.md#查看本段收尾", guide))

    def test_turn_loads_only_the_selected_workflow_chapter(self):
        workflow = self.root / "workflow"
        workflow.mkdir()
        original = workflow / "organization.md"
        original.write_text("## One\n\nFirst section\n\n## Two\n\nSecond section\n", encoding="utf8")
        got = read_context(self.ref, staff_number="S001", reason="turn", workflow_root=workflow,
                           sources=["workflow:organization.md#One", str(original) + "#Two"])
        self.assertTrue(got["ok"], got["missing"])
        sections = [doc for doc in got["documents"] if doc["kind"] == "work_guidance"]
        self.assertEqual([(doc["section"], doc["body"]) for doc in sections],
                         [("One", "## One\n\nFirst section"), ("Two", "## Two\n\nSecond section")])

    def test_rule_blocks_respect_sections_and_ordinary_fences(self):
        legacy = "## Old\n\nPlain text.\n~~~text\n```paoe-ssot\nFake rule\n```\n~~~\n"
        self.assertEqual(guidance_text(legacy), legacy)
        marked = (legacy + "\n## One\nPRD note\n```paoe-ssot\nOne [link](guide.md).\n```\n"
                  "### Child\n```paoe-ssot\nChild rule.\n```\n"
                  "## Two\n```paoe-ssot\nSecond rule.\n```\n")
        self.assertEqual(guidance_text(marked, "One"), "## One\n\nOne [link](guide.md).\n\n### Child\n\nChild rule.")
        self.assertEqual(guidance_text(marked, "Old"), "")
        self.assertIn("Second rule.", guidance_text(marked))
        self.assertNotIn("Fake rule", guidance_text(marked))
        self.assertNotIn("PRD note", guidance_text(marked))

    def test_reference_only_guide_pages_are_never_injected(self):
        guide = self.root / "Guide"
        experiment = self.root / "Guide-Experiment"
        experiment.mkdir()
        (experiment / "Examples").mkdir()
        sources = []
        for name in ("SYSTEM-OVERVIEW.md", "README.md", "MIGRATION-MAP.md", "EXTENSIONS.md", "Examples/Sample.md"):
            path = experiment / name
            path.write_text("Descriptive only", encoding="utf-8")
            sources.append(str(path))
        for reason in ("resume", "turn"):
            got = read_context(self.ref, staff_number="S001", reason=reason, sources=sources, guide_root=guide)
            self.assertTrue(got["ok"])
            self.assertTrue(set(sources).issubset(got["references"]))
            self.assertFalse(any(d["body"] == "Descriptive only" for d in got["documents"]))

    def test_mint_guide_sections_stay_inside_the_system_guide_roots(self):
        guide = self.root / "Guide"
        for locator in ("../private.md#Secret", "https://example.com/original.md#Title",
                        "Examples/Sample.md#Example", "README.md#Introduction", "no-heading.md"):
            self.assertIsNone(resolve_guide_ref(locator, guide))
        self.assertEqual(resolve_guide_ref("Guide-Experiment/TEST.md#%E6%94%B6%E5%B0%BE", guide),
                         (self.root.resolve() / "Guide-Experiment/TEST.md", "收尾"))

    def test_stable_restore_keeps_original_inputs_without_old_current_or_task_text(self):
        got = read_context(self.ref, staff_number="S001", task_id="T1", reason="compact", stable=True)
        self.assertTrue(got["ok"], got["missing"])
        self.assertEqual(got["task_id"], "")
        bodies = {d["kind"]: d["body"] for d in got["documents"]}
        self.assertEqual(bodies["input"], "The actual request")
        self.assertEqual(bodies["background"], "Why it matters")
        self.assertNotIn("current", bodies)
        self.assertNotIn("task", bodies)

    def test_late_reminder_only_skips_mail_with_a_completed_cleanup_receipt(self):
        import json
        from paos_input_cleanup import deletion_path, SCHEMA

        self.source.unlink()
        marker = deletion_path(self.home, "mail", "one")
        marker.parent.mkdir()
        record = dict(schema=SCHEMA, home_id="S001", source_kind="mail", source_ref="one")
        def read(reason):
            return read_context(self.ref, staff_number="S001", reason=reason, sources=["mail:one"])

        self.assertFalse(read("request")["ok"])
        for seen, handled in [(False, False), (True, False), (True, True)]:
            marker.write_text(json.dumps(dict(record, was_read=seen, was_handled=handled)), encoding="utf8")
            got = read("request")
            self.assertEqual(got["ok"], seen and handled)
        self.assertIn("mail_already_handled", [i["reason"] for i in got["omitted"]])
        self.assertFalse(read("resume")["ok"])
        for disposition in ("transferred", "read_only", "withdrawn", "superseded"):
            with self.subTest(disposition=disposition):
                marker.write_text(json.dumps(dict(record, was_read=True, was_handled=False,
                                  disposition=disposition, preserved_ref="note.md#^one")), encoding="utf8")
                late = read("request")
                self.assertTrue(late["ok"], late["missing"])
                item = next(i for i in late["omitted"] if i["reason"] == "mail_filed")
                self.assertEqual(item["preserved_ref"], "note.md#^one")
                self.assertEqual(item["disposition"], disposition)
                self.assertFalse(read("resume")["ok"])
        marker.write_text(json.dumps(dict(record, was_read=False, was_handled=False,
                                          disposition="transferred")), encoding="utf8")
        self.assertFalse(read("request")["ok"])

    def test_missing_original_is_actionable_and_not_a_load_receipt(self):
        self.source.unlink()
        (self.home / "AGENTS.md").write_text("", encoding="utf8")
        got = read_context(self.ref, staff_number="S001", task_id="T1")
        self.assertTrue(got["ok"])
        self.assertEqual({x["kind"] for x in got["omitted"]}, {"home_rules", "input"})
        got = read_context(self.ref, staff_number="S001", task_id="T1", sources=["mail:one.md"])
        self.assertFalse(got["ok"])
        self.assertEqual(
            got["missing"], [{"kind": "input", "path": str(self.source), "reason": "missing"}]
        )
        self.assertTrue(any(d["kind"] == "background" for d in got["documents"]))

    def test_only_the_planning_owner_loads_the_full_work_lead_guide(self):
        from paos_todo import parse_todo
        guide = self.root / "WORK-LEAD.md"
        guide.write_text("# Work lead\nSpecific alignment and closeout rules", encoding="utf8")
        path = self.home / "TODO.md"
        todo = parse_todo(path.read_text(encoding="utf8"))
        todo["tasks"][0]["source_refs"] += ["team-plan:plan.md#Scope", "work-group:Guide", "cat-room:room-one"]
        path.write_text(render_todo(home_kind=todo["home_kind"], home_id=todo["home_id"],
            project_id=todo["project_id"], tasks=todo["tasks"], **todo["current"]), encoding="utf8")
        before = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        got = read_context(self.ref, staff_number="S001", task_id="T1")
        self.assertTrue(got["ok"], got["missing"])
        self.assertEqual([d["body"] for d in got["documents"] if d["kind"] == "work_lead"],
                         [guide.read_text(encoding="utf8")])
        ordinary = read_context(self.ref, staff_number="S001", task_id="T2")
        self.assertFalse(any(d["kind"] == "work_lead" for d in ordinary["documents"]))
        self.assertEqual(before, {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()})
        guide.unlink()
        missing = read_context(self.ref, staff_number="S001", task_id="T1")
        self.assertFalse(missing["ok"])
        self.assertEqual(missing["missing"][0]["kind"], "work_lead")

    def test_installation_home_has_no_project_team_or_index(self):
        rooter = dict(
            home_kind="rooter", home_id="rooter-001", home_path=str(self.home), project_root=""
        )
        (self.home / "AGENTS.md").write_text("[共同背景](../..//background.md)", encoding="utf8")
        (self.home / "TODO.md").write_text(
            render_todo(
                home_kind="rooter", home_id="rooter-001", objective="Maintain", next_action="Read"
            ),
            encoding="utf8",
        )
        got = read_context(rooter, staff_number="S035", sources=["mail:one.md"])
        self.assertTrue(got["ok"], got["missing"])
        self.assertEqual(
            {x["kind"] for x in got["documents"]}, {"guide", "entry", "current", "background", "input"}
        )

    def test_hook_follows_the_single_current_task_anchor(self):
        from paos_todo import update_todo_current

        update_todo_current(self.home / "TODO.md", {"context_refs": ["task:T1"]})
        got = read_context(self.ref, staff_number="S001")
        self.assertEqual(got["task_id"], "T1")
        self.assertTrue(
            any(d["kind"] == "task" and "Read first message" in d["body"] for d in got["documents"])
        )

    def test_unresolved_current_leaves_original_tasks_readable_for_owner_repair(self):
        from paos_todo import update_todo_current

        path = self.home / "TODO.md"
        update_todo_current(path, {"context_refs": ["task:T1（已归档）"]})
        before = path.read_bytes()
        got = read_context(self.ref, staff_number="S001")
        self.assertTrue(got["ok"], got["missing"])
        self.assertEqual(got["task_id"], "")
        self.assertEqual(got["task_selection"], {
            "state": "unresolved", "context_refs": ["task:T1（已归档）"],
        })
        recovery = next(d for d in got["documents"] if d["kind"] == "task_recovery")
        self.assertEqual(recovery["body"], "# Tasks" + path.read_text(encoding="utf8").split("# Tasks", 1)[1].rstrip())
        self.assertFalse(any(d["kind"] == "task" for d in got["documents"]))
        self.assertNotIn("The actual request", "\n".join(d["body"] for d in got["documents"]))
        self.assertEqual(path.read_bytes(), before)
        from paos_phase_stop import on_stop
        stopped = on_stop(self.root / "Data", self.ref, staff="S001", event="repair-ends",
                          task_id=got["task_id"], interrupted=False, reentry=False, waiting_human=False)
        self.assertEqual(stopped["action"], "stop")
        self.assertEqual(stopped["reason"], "automatic_continuation_retired")
        update_todo_current(path, {"context_refs": ["task:T1"]})
        repaired = read_context(self.ref, staff_number="S001")
        self.assertTrue(repaired["ok"])
        self.assertEqual(repaired["task_id"], "T1")
        self.assertTrue(any(d["kind"] == "input" and d["body"] == "The actual request" for d in repaired["documents"]))

    def test_multiple_current_task_refs_do_not_guess_a_business_task(self):
        from paos_todo import update_todo_current

        update_todo_current(self.home / "TODO.md", {"context_refs": ["task:T1", "task:T2"]})
        got = read_context(self.ref, staff_number="S001")
        self.assertTrue(got["ok"])
        self.assertEqual(got["task_id"], "")
        self.assertEqual(got["task_selection"]["state"], "unresolved")
        self.assertTrue(any(d["kind"] == "task_recovery" for d in got["documents"]))

    def test_terminal_current_anchor_does_not_load_history_automatically(self):
        from paos_todo import parse_todo

        path = self.home / "TODO.md"
        guide = self.root / "Guide"
        guide.mkdir()
        old = guide / "old.md"
        old.write_text("# Previous guide\n\nOld guidance", encoding="utf8")
        todo = parse_todo(path.read_text(encoding="utf8"))
        todo["current"]["context_refs"] = ["task:T1"]
        todo["tasks"][0]["source_refs"] = [str(old)]
        for state in ("done", "cancelled"):
            with self.subTest(state=state):
                todo["tasks"][0]["state"] = state
                path.write_text(render_todo(home_kind=todo["home_kind"], home_id=todo["home_id"],
                    project_id=todo["project_id"], tasks=todo["tasks"], **todo["current"]), encoding="utf8")
                before = path.read_bytes()
                self.assertEqual(read_current_task(self.ref), {"ok": True, "task_id": ""})
                got = read_context(self.ref, staff_number="S001", reason="turn", guide_root=guide)
                self.assertTrue(got["ok"], got["missing"])
                self.assertEqual(got["task_id"], "")
                self.assertNotIn("task_selection", got)
                self.assertEqual([d["kind"] for d in got["documents"]], ["current", "navigation"])
                self.assertEqual(got["references"], [])
                history = read_context(
                    self.ref, staff_number="S001", reason="turn", task_id="T1", guide_root=guide,
                )
                self.assertTrue(history["ok"], history["missing"])
                self.assertEqual(history["task_id"], "T1")
                self.assertTrue(any("Old guidance" in d["body"] for d in history["documents"]))
                self.assertEqual(path.read_bytes(), before)

    def test_terminal_anchor_does_not_obscure_one_waiting_task(self):
        from paos_todo import parse_todo

        path = self.home / "TODO.md"
        todo = parse_todo(path.read_text(encoding="utf8"))
        todo["current"]["context_refs"] = ["task:T1", "task:T2"]
        todo["tasks"][0]["state"] = "done"
        todo["tasks"][1].update(state="waiting", waiting="Await the original review")
        path.write_text(render_todo(home_kind=todo["home_kind"], home_id=todo["home_id"],
            project_id=todo["project_id"], tasks=todo["tasks"], **todo["current"]), encoding="utf8")

        self.assertEqual(read_current_task(self.ref), {"ok": True, "task_id": "T2"})
        got = read_context(self.ref, staff_number="S001", reason="turn")
        self.assertTrue(got["ok"], got["missing"])
        self.assertEqual(got["task_id"], "T2")
        self.assertIn("Await the original review", next(d["body"] for d in got["documents"] if d["kind"] == "task"))

    def test_explicit_missing_task_still_fails(self):
        got = read_context(self.ref, staff_number="S001", task_id="T1（已归档）")
        self.assertFalse(got["ok"])
        self.assertEqual(got["missing"], [{"kind": "task", "path": str(self.home / "TODO.md"), "reason": "task_missing"}])
        self.assertFalse(any(d["kind"] == "task_recovery" for d in got["documents"]))

    def test_current_repair_does_not_hide_required_missing_originals(self):
        from paos_todo import update_todo_current

        update_todo_current(self.home / "TODO.md", {"context_refs": ["task:gone"]})
        (self.home / "ENTRY.md").unlink()
        got = read_context(self.ref, staff_number="S001")
        self.assertFalse(got["ok"])
        self.assertEqual(got["missing"], [{"kind": "entry", "path": str(self.home / "ENTRY.md"), "reason": "missing"}])
