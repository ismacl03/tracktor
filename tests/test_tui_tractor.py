"""The tractor of the terminal interface (tui/tractor.py): its frames fit, move and come back to the start."""
import os, sys, unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

from tracktor.tui import tractor
from tracktor.tui.tractor import LOOP, MAX_ROWS, MIN_SIZE, PARKED, SKID, frame


def yellow(lines):
    """The columns with the tractor in them."""
    return [col for _, styles in lines for a, b, name in styles if name == "tractor" for col in range(a, b)]


class Frames(unittest.TestCase):
    def test_every_frame_fits(self):
        for width, height in (MIN_SIZE, (60, 9), (88, 17), (150, 45)):
            for n in range(LOOP):
                lines = frame(n, width, height)
                self.assertEqual(len(lines), height)
                for text, styles in lines:
                    self.assertIn(len(text), (0, width))
                    self.assertTrue(all(0 <= a < b <= width for a, b, _ in styles))

    def test_no_room_no_tractor(self):
        self.assertEqual(frame(0, MIN_SIZE[0] - 1, 20), [])
        self.assertEqual(frame(0, 80, MIN_SIZE[1] - 1), [])
        self.assertEqual(frame(0, 0, 0), [])

    def test_it_comes_in_parks_in_the_middle_and_leaves(self):
        self.assertEqual(yellow(frame(0, 90, 18)), [])
        self.assertLess(max(yellow(frame(10, 90, 18))), 45)
        parked = yellow(frame(PARKED - 1, 90, 18))
        self.assertAlmostEqual((min(parked) + max(parked)) / 2, 45, delta=2)
        self.assertEqual(yellow(frame(LOOP - 1, 90, 18)), [])
        self.assertEqual(frame(LOOP + 10, 90, 18), frame(10, 90, 18))

    def test_the_skid_turns_it_and_raises_dust(self):
        shapes = {tuple(text for text, _ in frame(n, 90, 18)) for n in range(tractor.DRIVE, SKID)}
        self.assertGreater(len(shapes), 15)
        self.assertTrue(any(name == "dust" for _, styles in frame(30, 90, 18) for _, _, name in styles))

    def test_not_bigger_than_its_most(self):
        rows = [text for text, _ in frame(PARKED - 1, 200, 60) if text]
        self.assertEqual(len(rows), MAX_ROWS + 1)               # and the ground


if __name__ == "__main__":
    unittest.main()
