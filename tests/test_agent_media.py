from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tracktor import agent_media, telegram as tg


class AgentMediaTests(unittest.TestCase):
    def setUp(self):
        area = tempfile.TemporaryDirectory()
        self.addCleanup(area.cleanup)
        self.root = Path(area.name).resolve() / "project"
        self.root.mkdir()

    def file(self, name, data=b""):
        path = self.root / name
        path.write_bytes(data)
        return path

    def test_find_local_figures_and_deduplicate_paths(self):
        image = self.file("comparison (B4).png")
        pdf = self.file("scaling.pdf")
        self.file("report.pdf")
        reply = (
            '![Continuation comparison](comparison%20\\(B4\\).png "Plot title")\n'
            f"![Same figure](<{image}>)\n"
            "[Scaling plot](scaling.pdf)\n"
            "[Full report](report.pdf)\n"
        )
        self.assertEqual(list(agent_media.figure_links(reply, self.root)),
                         [(image, "Continuation comparison"), (pdf, "Scaling plot")])

    def test_file_urls_work_with_percent_encoded_paths(self):
        image = self.file("plot (1).png")
        reply = f"![Plot]({image.as_uri()})"
        self.assertEqual(list(agent_media.figure_links(reply, self.root)), [(image, "Plot")])

    def test_ignore_examples_remote_files_and_paths_outside_the_project(self):
        inside = self.file("inside.png")
        outside = self.file("../outside.png").resolve()
        (self.root / "escape.png").symlink_to(outside)
        reply = (
            "![Example](inside.png)\n"
            "\x60![Inline example](inside.png)\x60\n"
            "\x60\x60\x60\n![Fenced example](inside.png)\n\x60\x60\x60\n"
            "![Remote](https://example.net/example.png)\n"
            "![Foreign host](file://somewhere/inside.png)\n"
            "![Traversal](../outside.png)\n"
            "![Symlink](escape.png)\n"
        )
        self.assertEqual(list(agent_media.figure_links(reply, self.root)), [(inside, "Example")])
        self.assertEqual(list(agent_media.figure_links(reply.split("\n", 1)[1], self.root)), [])

    def test_sends_photo_with_label_and_original_telegram_message(self):
        image = self.file("plot.png", b"\x89PNG\r\n\x1a\noriginal")
        owner = {"token": "test", "chat": 75}
        with (patch.object(agent_media, "as_photo", return_value=("plot.png", b"preview")),
              patch.object(tg, "call") as call):
            self.assertTrue(agent_media.send_figure(owner, image, "simulations: Plot", 46))
        _, method, params, attachments = call.call_args.args
        self.assertEqual(method, "sendPhoto")
        self.assertEqual(params["caption"], "simulations: Plot")
        self.assertEqual(params["reply_parameters"]["message_id"], 46)
        self.assertEqual(attachments, [("photo", "plot.png", b"preview")])

    def test_falls_back_to_original_when_telegram_rejects_the_photo(self):
        data = b"\x89PNG\r\n\x1a\noriginal"
        image = self.file("plot.png", data)
        owner = {"token": "test", "chat": 75}
        with (patch.object(agent_media, "as_photo", return_value=("plot.png", b"preview")),
              patch.object(tg, "send_photos", side_effect=tg.TelegramError("invalid dimensions", 400)),
              patch.object(tg, "send_file") as send):
            self.assertTrue(agent_media.send_figure(owner, image, "tracktor: Plot", 46))
        send.assert_called_once_with(owner, "plot.png", data, caption="tracktor: Plot", reply_to=46)

    def test_vector_figures_travel_as_files_and_mislabeled_files_are_ignored(self):
        owner = {"token": "test", "chat": 75}
        pdf = self.file("figure.pdf", b"%PDF-1.7\n")
        bad = self.file("bad.png", b"this is not an image")
        with patch.object(tg, "send_file") as send:
            self.assertTrue(agent_media.send_figure(owner, pdf, "tracktor: Figure", 46))
            self.assertFalse(agent_media.send_figure(owner, bad, "tracktor: Bad file", 46))
        send.assert_called_once_with(owner, "figure.pdf", b"%PDF-1.7\n", caption="tracktor: Figure", reply_to=46)
