from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "skills" / "book-publisher" / "scripts"
INIT = SCRIPTS / "init_project.py"
VALIDATE = SCRIPTS / "validate_project.py"
TEMPLATE_BRIEF = ROOT / "skills" / "book-publisher" / "assets" / "templates" / "brief.md"
STAGES = ("brief", "research", "plan", "draft", "qa", "release")


def run_script(script: Path, *args: object) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(script), *(str(arg) for arg in args)],
        check=False,
        capture_output=True,
        text=True,
    )


class WorkflowRegressionTests(unittest.TestCase):
    def test_init_refuses_nonempty_directory_without_partial_writes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary) / "book"
            target.mkdir()
            sentinel = target / "keep.txt"
            sentinel.write_text("keep", encoding="utf-8")

            result = run_script(INIT, target)

            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(sentinel.read_text(encoding="utf-8"), "keep")
            self.assertEqual([path.name for path in target.iterdir()], ["keep.txt"])

    def test_complete_stages_reject_empty_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary) / "book"
            self.assertEqual(run_script(INIT, target).returncode, 0)
            state_path = target / "book-project.json"
            state = json.loads(state_path.read_text(encoding="utf-8"))
            state["stages"] = {stage: "complete" for stage in STAGES}
            state_path.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")

            result = run_script(VALIDATE, target)

            self.assertNotEqual(result.returncode, 0)
            self.assertIn("complete stage requires evidence.brief", result.stderr)
            self.assertIn("complete release requires at least one file", result.stderr)

    def test_complete_project_with_evidence_and_outputs_passes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary) / "book"
            self.assertEqual(run_script(INIT, target, "--title", "Example Book").returncode, 0)

            files = {
                "manuscript/chapter-01.md": "# Chapter 1\n",
                "plan/approved-plan.md": "# Approved plan\n",
                "qa/editorial-report.md": "# Editorial report\n\nPASS\n",
                "dist/release.txt": "release artifact\n",
            }
            for relative, content in files.items():
                path = target / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content, encoding="utf-8")

            state_path = target / "book-project.json"
            state = json.loads(state_path.read_text(encoding="utf-8"))
            state.update(
                {
                    "audience": "Adult learners",
                    "purpose": "Build a practical publishing workflow",
                    "writing_style": "Clear and example-led",
                    "status": "complete",
                    "stages": {stage: "complete" for stage in STAGES},
                    "evidence": {
                        "brief": ["brief.md"],
                        "research": ["research/sources.md"],
                        "plan": ["plan/approved-plan.md"],
                        "draft": ["manuscript/chapter-01.md"],
                        "qa": ["qa/editorial-report.md"],
                        "release": ["dist/release.txt"],
                    },
                }
            )
            state_path.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")

            result = run_script(VALIDATE, target)

            self.assertEqual(result.returncode, 0, result.stderr)


def update_state(target: Path, **changes: object) -> None:
    state_path = target / "book-project.json"
    state = json.loads(state_path.read_text(encoding="utf-8"))
    state.update(changes)
    state_path.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")


def fill_project(target: Path) -> None:
    update_state(
        target,
        title="Example Book",
        audience="Adult learners",
        purpose="Build a practical publishing workflow",
        writing_style="Define terms early; describe the history before the method",
    )
    lines = []
    for line in TEMPLATE_BRIEF.read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith(("#", "-")):
            line = "Chapter 3 will describe the history of the working title."
        lines.append(line)
    (target / "brief.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


class ValidatorRobustnessTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.target = Path(temporary.name) / "book"
        self.assertEqual(run_script(INIT, self.target).returncode, 0)

    def assert_clean_error(self, result: subprocess.CompletedProcess[str], text: str) -> None:
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertNotIn("Traceback", result.stderr)
        self.assertIn("ERROR: ", result.stderr)
        self.assertIn(text, result.stderr)

    def test_strict_passes_filled_project_with_template_headings(self) -> None:
        fill_project(self.target)

        result = run_script(VALIDATE, self.target, "--strict")

        self.assertEqual(result.returncode, 0, result.stderr)

    def test_strict_reports_every_untouched_init_placeholder(self) -> None:
        result = run_script(VALIDATE, self.target, "--strict")

        self.assertEqual(result.returncode, 1)
        for field in ("title", "audience", "purpose", "writing_style"):
            self.assertIn(f"ERROR: {field} still contains a placeholder", result.stderr)
        template_lines = TEMPLATE_BRIEF.read_text(encoding="utf-8").splitlines()
        for number, line in enumerate(template_lines, start=1):
            if line.strip() and not line.startswith(("#", "-")):
                self.assertIn(f"brief.md line {number} still contains a placeholder", result.stderr)

    def test_unreadable_inputs_report_errors_instead_of_tracebacks(self) -> None:
        state_path = self.target / "book-project.json"
        cases = {
            "[]": "must contain a JSON object, not an array",
            "null": "must contain a JSON object, not null",
        }
        for content, message in cases.items():
            with self.subTest(content=content):
                state_path.write_text(content, encoding="utf-8")
                self.assert_clean_error(run_script(VALIDATE, self.target), message)
        state_path.write_bytes(b'{"title": "\xff"}')
        self.assert_clean_error(run_script(VALIDATE, self.target), "not valid UTF-8")
        self.assert_clean_error(
            run_script(VALIDATE, self.target / "brief.md"), "project path is not a directory"
        )
        self.assert_clean_error(
            run_script(VALIDATE, self.target.parent / "missing"), "project directory does not exist"
        )

    def test_brief_directory_is_reported_under_strict(self) -> None:
        fill_project(self.target)
        (self.target / "brief.md").unlink()
        (self.target / "brief.md").mkdir()

        result = run_script(VALIDATE, self.target, "--strict")

        self.assert_clean_error(result, "brief.md must be a file")

    def test_utf8_bom_state_file_is_accepted(self) -> None:
        state_path = self.target / "book-project.json"
        state_path.write_bytes(b"\xef\xbb\xbf" + state_path.read_bytes())

        result = run_script(VALIDATE, self.target)

        self.assertEqual(result.returncode, 0, result.stderr)

    def test_nested_manuscript_counts_for_complete_draft(self) -> None:
        chapter = self.target / "manuscript" / "part-1" / "chapter-01.md"
        chapter.parent.mkdir()
        chapter.write_text("# Chapter 1\n", encoding="utf-8")
        update_state(
            self.target,
            stages={**{stage: "not_started" for stage in STAGES}, "draft": "complete"},
            evidence={**{stage: [] for stage in STAGES}, "draft": ["manuscript/part-1/chapter-01.md"]},
        )

        result = run_script(VALIDATE, self.target)

        self.assertEqual(result.returncode, 0, result.stderr)

    def test_unknown_stage_key_is_a_warning(self) -> None:
        update_state(self.target, stages={**{stage: "not_started" for stage in STAGES}, "drafts": "complete"})

        result = run_script(VALIDATE, self.target)

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("WARNING: unknown stages key ignored: 'drafts'", result.stderr)

    def test_init_rejects_empty_title(self) -> None:
        result = run_script(INIT, self.target.parent / "other", "--title", " ")

        self.assertEqual(result.returncode, 2)
        self.assertIn("must not be empty", result.stderr)
        self.assertFalse((self.target.parent / "other").exists())


def write_files(target: Path, files: dict[str, str]) -> None:
    for relative, content in files.items():
        path = target / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")


class EvidenceOutputsAndProgressTests(unittest.TestCase):
    """Evidence shapes, nested QA reports, partial placeholders, output checks, progress lines."""

    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.target = Path(temporary.name) / "book"
        self.assertEqual(run_script(INIT, self.target).returncode, 0)

    def released(self, outputs: dict[str, bool], dist: dict[str, str]) -> subprocess.CompletedProcess[str]:
        write_files(self.target, {
            "manuscript/chapter-01.md": "# Chapter 1\n",
            "qa/editorial-report.md": "# Report\n",
            "dist/book.pdf": "pdf\n",
            **dist,
        })
        update_state(
            self.target,
            outputs={"manuscript": True, "presentation": False, "website": False, **outputs},
            stages={stage: "complete" for stage in STAGES},
            status="complete",
            evidence={
                "brief": ["brief.md"], "research": ["research/sources.md"],
                "plan": ["plan/chapter-brief-template.md"], "draft": ["manuscript/chapter-01.md"],
                "qa": ["qa/editorial-report.md"], "release": ["dist/book.pdf"],
            },
        )
        return run_script(VALIDATE, self.target)

    def test_single_evidence_path_may_be_a_string(self) -> None:
        update_state(
            self.target,
            stages={**{stage: "not_started" for stage in STAGES}, "brief": "complete"},
            evidence={**{stage: [] for stage in STAGES}, "brief": "brief.md"},
        )
        result = run_script(VALIDATE, self.target)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_string_evidence_is_still_checked(self) -> None:
        update_state(self.target, evidence={**{stage: [] for stage in STAGES}, "brief": "missing.md"})
        result = run_script(VALIDATE, self.target)
        self.assertEqual(result.returncode, 1)
        self.assertIn("evidence.brief file does not exist: missing.md", result.stderr)
        update_state(self.target, evidence={**{stage: [] for stage in STAGES}, "brief": 3})
        result = run_script(VALIDATE, self.target)
        self.assertIn("evidence.brief must be a relative file path or a list of them", result.stderr)

    def test_qa_report_in_subfolder_counts(self) -> None:
        write_files(self.target, {"qa/passes/structure.md": "# Structure pass\n"})
        update_state(
            self.target,
            stages={**{stage: "not_started" for stage in STAGES}, "qa": "complete"},
            evidence={**{stage: [] for stage in STAGES}, "qa": ["qa/passes/structure.md"]},
        )
        result = run_script(VALIDATE, self.target)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_nested_open_issues_alone_does_not_count(self) -> None:
        write_files(self.target, {"qa/archive/open-issues.md": "# Old issues\n"})
        update_state(
            self.target,
            stages={**{stage: "not_started" for stage in STAGES}, "qa": "complete"},
            evidence={**{stage: [] for stage in STAGES}, "qa": ["qa/open-issues.md"]},
        )
        result = run_script(VALIDATE, self.target)
        self.assertIn("complete qa requires a QA report other than open-issues.md", result.stderr)

    def test_strict_catches_lightly_edited_placeholder(self) -> None:
        fill_project(self.target)
        update_state(self.target, title="Working title (draft 2)")
        result = run_script(VALIDATE, self.target, "--strict")
        self.assertEqual(result.returncode, 1)
        self.assertIn("title still contains a placeholder: 'Working title (draft 2)'", result.stderr)

    def test_strict_keeps_real_titles_that_mention_the_words(self) -> None:
        fill_project(self.target)
        update_state(self.target, title="Working Title: Notes from a Copy Desk")
        result = run_script(VALIDATE, self.target, "--strict")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_requested_outputs_missing_from_dist_warn(self) -> None:
        result = self.released({"presentation": True, "website": True}, {})
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("WARNING: outputs.presentation is true but dist/ has no deck", result.stderr)
        self.assertIn("WARNING: outputs.website is true but dist/ has no site build", result.stderr)

    def test_requested_outputs_found_in_dist(self) -> None:
        result = self.released(
            {"presentation": True, "website": True},
            {"dist/talk.pptx": "deck\n", "dist/website/index.html": "<!doctype html>\n"},
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("WARNING", result.stderr)
        result = self.released(
            {"presentation": True, "website": True},
            {"dist/presentation/talk.pdf": "pdf\n", "dist/site/about.html": "<p>\n"},
        )
        self.assertNotIn("WARNING", result.stderr)

    def test_slides_index_html_is_not_a_website(self) -> None:
        result = self.released({"presentation": True, "website": True},
                               {"dist/presentation/index.html": "<!doctype html>\n"})
        self.assertNotIn("outputs.presentation", result.stderr)
        self.assertIn("WARNING: outputs.website is true but dist/ has no site build", result.stderr)

    def test_uppercase_md_qa_report_counts(self) -> None:
        write_files(self.target, {"qa/passes/STRUCTURE.MD": "# Structure pass\n"})
        update_state(
            self.target,
            stages={**{stage: "not_started" for stage in STAGES}, "qa": "complete"},
            evidence={**{stage: [] for stage in STAGES}, "qa": "qa/passes/STRUCTURE.MD"},
        )
        result = run_script(VALIDATE, self.target)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_outputs_not_checked_before_release(self) -> None:
        update_state(self.target, outputs={"manuscript": True, "presentation": True, "website": True})
        result = run_script(VALIDATE, self.target)
        self.assertNotIn("WARNING", result.stderr)

    def test_pass_reports_stages_and_next_stage(self) -> None:
        update_state(
            self.target,
            stages={**{stage: "not_started" for stage in STAGES}, "brief": "complete", "research": "blocked"},
            evidence={**{stage: [] for stage in STAGES}, "brief": ["brief.md"]},
        )
        result = run_script(VALIDATE, self.target)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Stages: brief complete, research blocked, plan not_started", result.stdout)
        self.assertIn("Next: research (blocked; see qa/open-issues.md)", result.stdout)

    def test_pass_output_is_ascii_safe(self) -> None:
        if not str(self.target).isascii():
            self.skipTest("temporary path is not ASCII; the PASS line repeats the path")
        env = {**os.environ, "PYTHONIOENCODING": "ascii"}
        result = subprocess.run([sys.executable, str(VALIDATE), str(self.target)],
                                capture_output=True, text=True, env=env, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Next: brief", result.stdout)

    def test_pass_reports_all_complete(self) -> None:
        result = self.released({}, {})
        self.assertIn("Next: all stages complete", result.stdout)


if __name__ == "__main__":
    unittest.main()
