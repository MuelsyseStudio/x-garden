"""Offline CLI coverage for portable publishing materials. No account or browser."""
import base64
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/garden.py"
SAMPLE = ROOT / "examples/book.json"


class ReaderStructure(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.tags = {}
        self.feed(text)
        self.close()

    def handle_starttag(self, tag, attrs):
        self.tags.setdefault(tag, []).append(dict(attrs))


class EditionTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.home = self.folder / "private"
        self.src = self.folder / "新源稿.json"
        self.dest = self.folder / "图文 v01"
        self.sample = json.loads(SAMPLE.read_text(encoding="utf-8"))

    def run_cli(self, *args, ok=True, bare=False):
        cmd = [sys.executable, "-B", "-X", "utf8"] + (["-S"] if bare else [])
        r = subprocess.run([*cmd, str(SCRIPT), "--home", str(self.home), *map(str, args)],
                           encoding="utf-8", capture_output=True, cwd=self.folder, timeout=45,
                           env={**os.environ, "SRW_RESEARCH_DIR": str(self.folder / "absent")})
        self.assertFalse(self.home.exists(), "editorial command created a social account database")
        if not ok:
            self.assertNotEqual(r.returncode, 0)
            self.assertNotIn("Traceback", r.stderr)
            return r.stderr
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def write_book(self):
        self.src.write_text(json.dumps(self.sample, ensure_ascii=False), encoding="utf-8-sig")

    def test_new_host_does_not_execute_candidate(self):
        self.assertEqual(self.run_cli("doctor", bare=True)["srw_candidates"], [])
        root = self.folder / "本机助手"
        (root / "scripts").mkdir(parents=True)
        (root / "SKILL.md").write_text("example", encoding="utf-8")
        candidate = root / "scripts/workbench.cjs"
        candidate.write_text('require("fs").writeFileSync("ran","no");', encoding="utf-8")
        info = self.run_cli("doctor", "--srw-dir", root, "--fonts", self.folder, bare=True)
        self.assertEqual(info["srw_candidates"], [str(candidate.resolve())])
        self.assertEqual(len(info["missing_fonts"]), 3)
        self.assertFalse((self.folder / "ran").exists())

    def test_text_only_reader_and_copy_with_no_site_packages(self):
        self.sample["post"] = "换题测试<script>alert(1)</script>"
        self.sample["pages"][0]["alt"] = '" onerror="bad <img src=x>'
        self.write_book()
        report = self.run_cli("book", self.src, self.dest, "--theme", "html", bare=True)
        self.assertEqual(report["png_themes"], [])
        self.assertEqual(json.loads((self.dest / "book.json").read_text(encoding="utf-8")), self.sample)
        reader = (self.dest / "reader.html").read_text(encoding="utf-8")
        copy = (self.dest / "copy.md").read_text(encoding="utf-8")
        self.assertNotIn("<script>", reader)
        self.assertNotIn("<img", reader)
        self.assertIn("&lt;script&gt;", reader)
        self.assertIn("<table>", reader)
        for page in self.sample["pages"]:
            self.assertIn(page["alt"], copy)
        self.assertIn(self.sample["post"], copy)
        self.assertFalse(list(self.dest.rglob("*.png")))
        self.run_cli("book", SAMPLE, self.dest, "--theme", "html", ok=False)
        self.assertEqual(copy, (self.dest / "copy.md").read_text(encoding="utf-8"))

    def test_invalid_input_does_not_leave_partial_outputs(self):
        self.sample["pages"][-1]["alt"] = " "
        self.write_book()
        self.run_cli("book", self.src, self.dest, "--theme", "html", ok=False)
        self.assertFalse(self.dest.exists())
        self.sample["pages"][-1]["alt"] = "page"
        self.sample["pages"][-1]["left"].append(["unknown", 1])
        self.write_book()
        self.run_cli("book", self.src, self.dest, "--theme", "html", ok=False)
        self.assertFalse(self.dest.exists())
        self.assertIn("--theme html", self.run_cli("book", SAMPLE, self.dest, "--fonts",
                                                   self.folder, ok=False))
        self.assertFalse(self.dest.exists())

    def test_portable_manifest_checks_renames_edits_extra_and_missing(self):
        self.dest.mkdir()
        alt = self.dest / "alt.md"
        alt.write_text("A", encoding="utf-8")
        page = self.dest / "页"
        page.mkdir()
        pic = page / "01.png"
        pic.write_bytes(b"one")
        proof = self.folder / "v01.json"
        self.run_cli("proof", self.dest, "--version", "v01", "--save", self.dest / "private.json", ok=False)
        self.run_cli("proof", self.dest, "--version", "v01", "--save", proof)
        self.run_cli("proof", self.dest, "--version", "v02", "--save", proof, ok=False)
        self.run_cli("proof", self.dest, "--version", "v02", "--check", proof, ok=False)
        self.assertEqual(self.run_cli("proof", self.dest, "--check", proof)["files"], 2)
        alt.write_text("B", encoding="utf-8")
        self.assertIn("alt.md", self.run_cli("proof", self.dest, "--check", proof, ok=False))
        alt.write_text("A", encoding="utf-8")
        pic.rename(page / "02.png")
        diff = self.run_cli("proof", self.dest, "--check", proof, ok=False)
        self.assertIn("页/01.png", diff)
        self.assertIn("页/02.png", diff)
        (page / "02.png").unlink()
        self.assertIn("页/01.png", self.run_cli("proof", self.dest, "--check", proof, ok=False))
        pic.write_bytes(b"one")
        (self.dest / "new").touch()
        self.assertIn("new", self.run_cli("proof", self.dest, "--check", proof, ok=False))

    def test_pngs_and_proofs(self):
        info = self.run_cli("doctor")
        if not info["pillow_found"] or info["missing_fonts"]:
            self.skipTest("Optional local Pillow and Chinese fonts required for PNG checks")
        from PIL import Image
        self.run_cli("book", SAMPLE, self.dest, "--theme", "both")
        reader = (self.dest / "reader.html").read_text(encoding="utf-8")
        count = len(self.sample["pages"])
        tags = ReaderStructure(reader).tags
        self.assertEqual([t["for"] for t in tags["label"]], ["ink", "sage"])
        self.assertEqual([t["id"] for t in tags["input"]], ["ink", "sage"])
        self.assertEqual([t["href"] for t in tags["a"] if t["href"] != "#top"],
                         ["#" + t["id"] for t in tags["figure"]])
        self.assertEqual(len(tags["details"]), count)
        self.assertEqual(len(tags["summary"]), count)
        self.assertEqual(len(tags["img"]), 2 * count)
        self.assertNotIn("script", tags)
        for i, tag in enumerate(tags["img"]):
            self.assertEqual(tag["alt"], self.sample["pages"][i // 2]["alt"])
            file = self.dest / tag["class"] / f"{i // 2 + 1:02}.png"
            prefix, encoded = tag["src"].split(",", 1)
            self.assertEqual(prefix, "data:image/png;base64")
            self.assertEqual(base64.b64decode(encoded, validate=True), file.read_bytes())
        for theme in ("ink", "sage"):
            for n in range(1, count + 1):
                for file, size in [(f"{n:02}.png", (1640, 2050)),
                                   (f"proof/{n:02}-390.png", (390, 488)),
                                   (f"proof/{n:02}-820.png", (820, 1025))]:
                    with Image.open(self.dest / theme / file) as img:
                        self.assertEqual(img.size, size)
                        self.assertFalse(img.getexif())
        self.sample["pages"][1]["right"].append(["p", "内容过多，应另起一页。" * 62])
        self.write_book()
        bad = self.folder / "too_long"
        self.run_cli("book", self.src, bad, ok=False)
        self.assertFalse(bad.exists())

    def test_inconsistent_numbers_in_text_only_hand_off(self):
        block = next(b for b in self.sample["pages"][0]["left"] if b[0] == "track")
        block[2][0][1] += 1
        self.write_book()
        self.assertIn("时刻", self.run_cli("book", self.src, self.dest, "--theme", "html", ok=False, bare=True))
        self.assertFalse(self.dest.exists())
        block[2][0][1] -= 1
        table = next(b for b in self.sample["pages"][0]["right"] if b[0] == "table")
        table[2][0].pop()
        self.write_book()
        self.assertIn("表格", self.run_cli("book", self.src, self.dest, "--theme", "html", ok=False, bare=True))
        self.assertFalse(self.dest.exists())

    def test_local_document_targets_resolve(self):
        for md in [ROOT / "SKILL.md", ROOT / "README.md", ROOT / "README.en.md",
                   *sorted((ROOT / "references").glob("*.md"))]:
            for target in re.findall(r"\]\(([^)\s]+)\)", md.read_text(encoding="utf-8")):
                if target.startswith(("#", "http:", "https:", "mailto:")):
                    continue
                dest = (md.parent / target.split("#", 1)[0]).resolve()
                exists = dest.is_dir() if target.split("#", 1)[0].endswith("/") else dest.is_file()
                self.assertTrue(dest.is_relative_to(ROOT) and exists, f"{md.name} -> {target}")
