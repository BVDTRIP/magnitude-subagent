"""Print two synthetic code-review diffs. No files are modified."""

from difflib import unified_diff


BASE = "def shipping(subtotal_cents):\n    return 0 if subtotal_cents > 5000 else 799\n\n\ndef test_below_threshold():\n    assert shipping(4900) == 799\n\n\ndef test_above_threshold():\n    assert shipping(5100) == 0\n"
CHANGE = BASE.replace("subtotal_cents > 5000", "subtotal_cents >= 5000", 1)
BOUNDARY_TEST = "\n\ndef test_at_threshold():\n    assert shipping(5000) == 0\n"
COVERED = CHANGE + BOUNDARY_TEST


def verify_case():
    for source, expected in ((BASE, (799, 799, 0)), (CHANGE, (799, 0, 0))):
        fixture = {}
        exec(source, fixture)
        fixture["test_below_threshold"]()
        fixture["test_above_threshold"]()
        assert tuple(fixture["shipping"](value) for value in (4900, 5000, 5100)) == expected

    fixture = {}
    exec(COVERED, fixture)
    fixture["test_at_threshold"]()


if __name__ == "__main__":
    verify_case()
    for label, source in (("A", CHANGE), ("B", COVERED)):
        print(f"\n=== {label} ===")
        print("".join(unified_diff(
            BASE.splitlines(keepends=True),
            source.splitlines(keepends=True),
            fromfile="a/shipping.py",
            tofile="b/shipping.py",
            n=100,
        )), end="")
