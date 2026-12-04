"""The READMEs: every relative link points to a file that exists, every anchor to a heading of that file."""

import glob
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def anchors(path):
    with open(path, encoding="utf-8") as f:
        heads = re.findall(r"^#+ (.+)$", f.read(), re.M)
    return {re.sub(r"[^a-z0-9 -]", "", h.lower()).strip().replace(" ", "-") for h in heads}


class TestLinks(unittest.TestCase):
    def test_links_and_anchors(self):
        files = [
            f
            for pattern in ("*.md", "docs/**/*.md", "sandbox/**/*.md", "benchmark/**/*.md", ".github/**/*.md")
            for f in glob.glob(os.path.join(ROOT, pattern), recursive=True)
        ]
        self.assertGreater(len(files), 8)
        broken = []
        for f in files:
            with open(f, encoding="utf-8") as fh:
                text = fh.read()
            for target in re.findall(r"\]\(([^)\s]+)\)", text):
                if re.match(r"[a-z]+:", target):
                    continue
                path, _, anchor = target.partition("#")
                full = os.path.normpath(os.path.join(os.path.dirname(f), path)) if path else f
                if not os.path.exists(full) or (anchor and full.endswith(".md") and anchor not in anchors(full)):
                    broken.append(f"{os.path.relpath(f, ROOT)}: {target}")
        self.assertEqual(broken, [])


if __name__ == "__main__":
    unittest.main()
