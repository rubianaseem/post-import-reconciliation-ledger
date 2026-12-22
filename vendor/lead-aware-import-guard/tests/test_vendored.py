"""The vendored slice 3 must stay byte-identical to the pinned copy."""
import hashlib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class VendoredTest(unittest.TestCase):
    def test_pins(self):
        lines = (ROOT / "vendor" / "VENDOR.sha256").read_text().splitlines()
        self.assertGreater(len(lines), 100)
        pinned = set()
        for ln in lines:
            h, rel = ln.split("  ", 1)
            p = ROOT / "vendor" / (rel[2:] if rel.startswith("./") else rel)
            pinned.add(p.resolve())
            self.assertTrue(p.exists(), f"missing vendored file {rel}")
            self.assertEqual(hashlib.sha256(p.read_bytes()).hexdigest(), h, f"vendored file changed: {rel}")
        actual = {p.resolve() for p in (ROOT / "vendor" / "recurring-crm-import-guard").rglob("*")
                  if p.is_file() and "__pycache__" not in p.parts}
        self.assertEqual(actual - pinned, set(), "unpinned files inside the vendored folder")


if __name__ == "__main__":
    unittest.main()
