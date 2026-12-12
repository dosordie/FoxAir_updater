"""v0.5.5 Variante B: after C36E 5 the hook removes only the C36E breakpoint.

C36E 5 comes only from the new, self-checked board firmware and is followed by
identical repeats (RE d30daa3 section 13). Clearing the uart485 breakpoint
before resuming means gdbserver never has to step that thread over it
(Issue #71 field hang). The fota-thread breakpoints must stay armed.
"""
from pathlib import Path
import re
import unittest

PAYLOAD = Path(__file__).resolve().parents[1] / "updater/dtu_ota/payload"
CASES = (
    ("phnix_ota_runtime_hook", "0x1ba04", ("0x191c0", "0x1da3c", "0x1d748")),
    ("phnix_ota_runtime_hook_v10", "0x1b434", ()),
)


class C36E5BreakpointClearTests(unittest.TestCase):
    def test_clear_only_after_status_five_in_both_paths(self):
        for name, site, fota in CASES:
            text = (PAYLOAD / name).read_text()
            blocks = re.findall(
                r"if \\\$board_success_seen == 1\n\s*clear \*(0x[0-9a-f]+)\n", text)
            self.assertEqual(blocks, [site, site], name)
            # never a blanket delete after the OTA started
            main = text[text.index("$START_TO_FIRST_C36E"):]
            self.assertNotIn("delete breakpoints", main, name)
            self.assertNotIn("delete 3", main, name)
            for keep in fota:
                self.assertIn(f"break *{keep}", main, name)

    def test_success_flag_requires_exact_status_five_frame(self):
        for name, site, _ in CASES:
            text = (PAYLOAD / name).read_text()
            self.assertGreaterEqual(text.count(
                "if *(unsigned char *)\\$r0 == 0 && *(unsigned char *)(\\$r0+1) == 0x63 "
                "&& *(unsigned char *)(\\$r0+3) == 5\n"), 2, name)


if __name__ == "__main__":
    unittest.main()
