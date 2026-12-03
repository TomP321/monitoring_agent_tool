"""sandboxctl: the parts of `test` that need no sandbox."""

import importlib.machinery
import importlib.util
import os
import unittest

PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "sandbox", "sandboxctl")
_loader = importlib.machinery.SourceFileLoader("sandboxctl", PATH)
ctl = importlib.util.module_from_spec(importlib.util.spec_from_loader("sandboxctl", _loader))
_loader.exec_module(ctl)


def result(answer, files, head="Task t-20261202-150345-2b97 · claude · message 1 · answer · ~$0.12 at API prices"):
    listing = [f"Files in out/ ({len(files)}):"] + [
        f"  {n}  {size}  https://localhost/files/home/x/{n}" for n, size in files
    ]
    return "\n".join([head, "", answer, ""] + (listing if files else ["No files in out/."]) + ["", "Continue with ..."])


class TestJobs(unittest.TestCase):
    def test_ten_jobs_each_with_files_to_check(self):
        self.assertEqual(len(ctl.TESTS), 10)
        self.assertEqual(len({t["name"] for t in ctl.TESTS}), 10)
        for t in ctl.TESTS:
            self.assertTrue(t["files"], t["name"])
            self.assertIn("out/", ctl.test_message(t, True))

    def test_headless_message_does_not_ask_for_the_desktop(self):
        for t in ctl.TESTS:
            self.assertNotIn("on the desktop", ctl.test_message(t, False), t["name"])
        self.assertIn("on the desktop", ctl.test_message(ctl.TESTS[3], True))

    def test_answer_and_files_pass(self):
        t = ctl.TESTS[0]
        answer, files, problems = ctl.check_result(
            t,
            result(
                "The roots are −1,8793852416, 0,3472963553 and 1,5320888862.",
                [("plot.png", "44.1 KB"), ("solution.md", "2.2 KB")],
            ),
        )
        self.assertEqual(problems, [])
        self.assertEqual(files, [("plot.png", "44.1 KB"), ("solution.md", "2.2 KB")])
        self.assertTrue(answer.startswith("The roots"))

    def test_missing_empty_and_counted_files(self):
        t = ctl.TESTS[7]
        _, _, problems = ctl.check_result(
            t,
            result(
                "done", [("report.md", "2.0 KB"), ("a.png", "1.0 KB"), ("charts/b.png", "3.0 KB"), ("c.png", "0 bytes")]
            ),
        )
        self.assertEqual(problems, ["out/sales_clean.csv: missing or empty", "out/*.png: 2 of 3 files"])
        _, _, problems = ctl.check_result(
            ctl.TESTS[8],
            result(
                "ok",
                [
                    ("sudoku.py", "5.0 KB"),
                    ("test_sudoku.py", "3.0 KB"),
                    ("examples/easy.txt", "90 bytes"),
                    ("examples/hard.txt", "90 bytes"),
                    ("examples/evil.txt", "90 bytes"),
                ],
            ),
        )
        self.assertEqual(problems, [])

    def test_no_answer_and_wrong_figure(self):
        _, _, problems = ctl.check_result(
            ctl.TESTS[9], result("", [], head="Task t-1 · claude · message 1 · exit code 1")
        )
        self.assertIn("the agent did not answer: exit code 1", problems)
        _, _, problems = ctl.check_result(
            ctl.TESTS[3], result("The payment is 1,023.40 a month.", [("mortgage.xlsx", "30.0 KB")])
        )
        self.assertEqual(len(problems), 1)
        _, _, problems = ctl.check_result(
            ctl.TESTS[3], result("Rata 990,55 €, interessi 97.164 €.", [("mortgage.xlsx", "30.0 KB")])
        )
        self.assertEqual(problems, [])

    def test_the_versions_of_an_image(self):
        pick = ctl.pick_image
        self.assertEqual(pick("tomp32/agent-sandbox:cpu"), "tomp32/agent-sandbox:cpu")
        self.assertEqual(pick("tomp32/agent-sandbox:cpu", cuda=True), "tomp32/agent-sandbox:cuda")
        self.assertEqual(pick("tomp32/agent-sandbox:cpu", headless=True), "tomp32/agent-sandbox:cpu-headless")
        self.assertEqual(pick("tomp32/agent-sandbox:cpu", True, True), "tomp32/agent-sandbox:cuda-headless")
        self.assertEqual(pick("tomp32/agent-sandbox:cuda", headless=True), "tomp32/agent-sandbox:cuda-headless")
        self.assertEqual(pick("tomp32/agent-sandbox:cpu-headless", cuda=True), "tomp32/agent-sandbox:cuda-headless")
        self.assertEqual(pick("registry.example.org:5000/box:1", cuda=True), "registry.example.org:5000/box:1-cuda")
        self.assertEqual(pick("agent-sandbox", headless=True), "agent-sandbox:headless")
        self.assertEqual(pick("tomp32/agent-sandbox:1.4.0-cpu", cuda=True), "tomp32/agent-sandbox:1.4.0-cuda")
        self.assertEqual(pick("tomp32/agent-sandbox:1.4.0-cpu", True, True), "tomp32/agent-sandbox:1.4.0-cuda-headless")
        self.assertEqual(
            pick("tomp32/agent-sandbox:1.4.0-cuda", headless=True), "tomp32/agent-sandbox:1.4.0-cuda-headless"
        )

    def test_one_version_for_the_tool_and_the_images(self):
        import sys

        sys.path.insert(0, os.path.dirname(os.path.dirname(PATH)))
        from pcctl import __version__

        self.assertEqual(ctl.VERSION, __version__)
        self.assertEqual(ctl.PUBLIC_IMAGE, f"tomp32/agent-sandbox:{__version__}-cpu")

    def test_sales_file_is_always_the_same(self):
        a, b = ctl._sales_csv(), ctl._sales_csv()
        self.assertEqual(a, b)
        self.assertEqual(a.splitlines()[0], "date,category,quantity,unit_price")
        self.assertGreater(len(a.splitlines()), 1400)


if __name__ == "__main__":
    unittest.main()
