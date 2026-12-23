"""The window's job tables: the rows of rows.py drawn with its colours (needs PyQt6, not a display)."""
import importlib.util, unittest

HAVE_QT = importlib.util.find_spec("PyQt6") is not None


@unittest.skipUnless(HAVE_QT, "PyQt6 is not installed (only the window needs it)")
class Colours(unittest.TestCase):
    def test_the_state_column_takes_the_colour_named_by_the_row(self):
        from PyQt6.QtCore import Qt
        from PyQt6.QtWidgets import QTreeWidgetItem

        from tracktor.rows import RUN_COLS
        from tracktor.ui import common
        from tracktor.ui.tables import TablesMixin

        class Tree:                       # what TablesMixin._update uses of a QTreeWidget
            _xcols, _color_col = (), 5

            def __init__(self, items):
                self._items = items

            def headerItem(self):
                return QTreeWidgetItem(RUN_COLS)

        items = {k: common.JobItem([""] * len(RUN_COLS)) for k in ("queued", "running")}
        rows = [("queued", ["● ViT  [7]", "", "", "", "", "PD", "", "short"], {"kind": "cluster"}, "grey"),
                ("running", ["● CvT  [8]", "1:00", "", "", "", "R", "", "short"], {"kind": "cluster"}, None)]
        TablesMixin._update(None, Tree(items), rows)
        self.assertEqual(items["queued"].foreground(5).color(), common.GREY)
        self.assertIsNone(items["queued"].data(0, Qt.ItemDataRole.ForegroundRole))
        self.assertIsNone(items["running"].data(5, Qt.ItemDataRole.ForegroundRole))


if __name__ == "__main__":
    unittest.main()
