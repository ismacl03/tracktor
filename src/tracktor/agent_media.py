"""Send the local figures explicitly linked in an agent's Telegram reply."""
import os
from pathlib import Path
import re
import stat
from urllib.parse import unquote, urlsplit

from . import telegram as tg
from .report import PLOT_EXTS, as_photo

FENCE = re.compile(r"^[ \t]{0,3}(~{3,}|\x60{3,})(.*)$")
INLINE_CODE = re.compile(r"(\x60+).*?\1(?!\x60)")
LINK = re.compile(
    r"(?<!\\)(?P<image>!)?\[(?P<label>[^\]\r\n]*)\]\("
    r"(?:<(?P<bracketed>[^>\r\n]+)>|(?P<plain>(?:\\.|[^\\()\r\n]|\([^()\r\n]*\))+?))"
    r"""(?:[ \t]+(?:"[^"\r\n]*"|'[^'\r\n]*'))?[ \t]*\)"""
)
SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
PDF_LABEL = re.compile(r"\b(?:figure|fig|plot|chart|diagram)\b", re.IGNORECASE)
IMAGE_HEADERS = {".png": b"\x89PNG\r\n\x1a\n", ".jpg": b"\xff\xd8\xff",
                 ".jpeg": b"\xff\xd8\xff", ".gif": b"GIF8", ".webp": b"RIFF"}


def _markdown_links(reply):
    fence = None
    for line in reply.splitlines():
        marker = FENCE.match(line)
        if marker is not None:
            run, trailing = marker.groups()
            if fence is None:
                fence = run
            elif run.startswith(fence) and not trailing.strip():
                fence = None
            continue
        if fence is None:
            yield from LINK.finditer(INLINE_CODE.sub("", line))


def figure_links(reply, directory):
    """Yield distinct local figure paths inside the linked project's working folder."""
    try:
        root = Path(directory).resolve(strict=True)
    except (OSError, RuntimeError, ValueError):
        return
    seen = set()
    for match in _markdown_links(reply):
        label = match.group("label").strip()
        destination = (match.group("bracketed") or match.group("plain")).strip()
        destination = re.sub(r"\\([ ()\\])", r"\1", destination)
        if destination.lower().startswith("file:"):
            try:
                uri = urlsplit(destination)
            except ValueError:
                continue
            if uri.netloc.lower() not in ("", "localhost"):
                continue
            destination = uri.path
        elif SCHEME.match(destination) or destination.startswith("//"):
            continue
        path = root / unquote(destination)
        extension = path.suffix.lower()
        if extension not in (*PLOT_EXTS, ".svg"):
            continue
        if extension == ".pdf" and not (match.group("image") or PDF_LABEL.search(label)):
            continue
        try:
            path = path.resolve(strict=True)
            if not path.is_relative_to(root) or path.suffix.lower() != extension or path in seen or not path.is_file():
                continue
        except (OSError, RuntimeError, ValueError):
            continue
        seen.add(path)
        yield path, label or path.name


def send_figure(sec, path, caption, reply_to):
    """Send an inline photo or a figure document. Return whether anything was sent."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > tg.FILE_MAX:
            return False
        data = stream.read(tg.FILE_MAX + 1)
    if not data or len(data) > tg.FILE_MAX:
        return False
    extension = path.suffix.lower()
    if extension == ".pdf":
        valid = b"%PDF-" in data[:1024]
    elif extension == ".svg":
        valid = re.search(rb"<svg(?:\s|>)", data[:4096]) is not None
    else:
        header = IMAGE_HEADERS.get(extension)
        valid = header is not None and data.startswith(header) and (extension != ".webp" or data[8:12] == b"WEBP")
    if not valid:
        return False
    if extension in IMAGE_HEADERS:
        photo = as_photo(path.name, data, reencode=extension in (".webp", ".gif"))
        if photo:
            try:
                tg.send_photos(sec, [(photo[0], photo[1], caption)], silent=True, reply_to=reply_to)
                return True
            except tg.TelegramError as exc:
                if exc.code not in (400, 413):
                    raise
    tg.send_file(sec, path.name, data, caption=caption, reply_to=reply_to)
    return True
