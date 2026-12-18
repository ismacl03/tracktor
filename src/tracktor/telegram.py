"""Telegram: messages, photos and files sent by your own bot (Bot API over HTTPS, standard library only).

Each user makes a bot with @BotFather and pastes its token in Settings > Notifications; Tracktor learns the chat to
write to when the user presses Start in the bot.  The token and the chat are kept in ~/.config/tracktor/telegram.json,
readable only by the user."""
import html, json, mimetypes, os, re, secrets, threading, time, urllib.error, urllib.request, uuid

from .config import CONF_DIR

API = "https://api.telegram.org/bot{token}/{method}"
SECRET_FILE = os.path.join(CONF_DIR, "telegram.json")
TEXT_MAX = 4096          # characters of a message
CAPTION_MAX = 1024       # characters of a photo / file caption
ALBUM_MAX = 10           # photos in one album
PHOTO_MAX = 10 * 2 ** 20  # bytes of a photo
FILE_MAX = 50 * 2 ** 20   # bytes of a file
PROFILE_VERSION = 4       # bump when the bot's photo, description or commands change
COMMANDS = [               # (command, description) shown in the bot's menu
    ("running", "Jobs running and queued (all clusters and local)"),
    ("history", "Jobs finished in the last 24 h"),
    ("log", "End of a job's log:  /log <id or name> [lines]"),
    ("err", "End of a cluster job's .err:  /err <id>"),
    ("plots", "Plots of a job:  /plots <id or name>"),
    ("status", "Free nodes / GPUs of a cluster:  /status <cluster>"),
    ("usage", "Hours used and cost:  /usage [cluster]"),
    ("disk", "Disk space and quotas:  /disk [cluster]"),
    ("cancel", "Cancel a cluster job (asks first):  /cancel <id>"),
    ("agent", "Show the active agent and project"),
    ("conversation", "List or switch linked conversations"),
    ("ask", "Send a prompt to the active conversation"),
    ("help", "What the bot can do"),
]
DESCRIPTION = ("Tracktor's notifications: tells you when your jobs (local or on Slurm clusters) finish, with the log "
               "and the plots, and answers /running, /log, /usage… while Tracktor runs on your computer.")
SHORT_DESCRIPTION = "Your jobs (local and Slurm clusters): finished, logs, plots."
# paused while Settings connects a bot (two programs reading the same bot's messages make Telegram refuse one)
LISTEN_PAUSE = threading.Event()


class TelegramError(Exception):
    def __init__(self, message, code=None):
        super().__init__(message)
        self.code = code


# ── token and chat ──
def load_secret():
    """-> {"token": …, "chat": id, "chat_name": …, "bot": username} (empty if not set up)."""
    try:
        with open(SECRET_FILE) as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_secret(d):
    os.makedirs(CONF_DIR, exist_ok=True)
    tmp = SECRET_FILE + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(d, f, indent=1)
    os.replace(tmp, SECRET_FILE)


def ready(sec=None):
    sec = load_secret() if sec is None else sec
    return bool(sec.get("token") and sec.get("chat"))


# ── Bot API ──
def _multipart(fields, files):
    """-> (body, content type).  files: [(field, filename, bytes)]."""
    b = uuid.uuid4().hex
    out = []
    for k, v in fields.items():
        out += [f"--{b}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n".encode(), str(v).encode(), b"\r\n"]
    for field, name, data in files:
        ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
        safe = name.replace('"', "'").replace("\r", " ").replace("\n", " ")
        out += [f"--{b}\r\nContent-Disposition: form-data; name=\"{field}\"; filename=\"{safe}\"\r\n"
                f"Content-Type: {ctype}\r\n\r\n".encode(), data, b"\r\n"]
    out.append(f"--{b}--\r\n".encode())
    return b"".join(out), f"multipart/form-data; boundary={b}"


def call(token, method, params=None, files=(), timeout=60):
    """One Bot API call -> its "result".  Raises TelegramError with Telegram's own explanation."""
    params = {k: (json.dumps(v) if isinstance(v, (list, dict)) else v) for k, v in (params or {}).items()
              if v is not None}
    if files:
        body, ctype = _multipart(params, files)
    else:
        body, ctype = json.dumps(params).encode(), "application/json"
    req = urllib.request.Request(API.format(token=token, method=method), data=body,
                                 headers={"Content-Type": ctype})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            res = json.load(r)
    except urllib.error.HTTPError as e:
        try:
            res = json.load(e)
        except ValueError:
            raise TelegramError(f"HTTP {e.code}", e.code) from e
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise TelegramError(f"no connection to Telegram ({getattr(e, 'reason', e)})") from e
    if not res.get("ok"):
        desc = res.get("description", "unknown error")
        if res.get("error_code") == 401:
            desc = "the token is not valid (copy it again from @BotFather)"
        raise TelegramError(desc, res.get("error_code"))
    return res["result"]


def bot_name(token):
    """-> the bot's @username (checks the token)."""
    return call(token, "getMe", timeout=20)["username"]


def start_code():
    return secrets.token_hex(4)


def wait_for_start(token, code, timeout_s=300, stop=lambda: False):
    """Wait until someone presses Start in the bot (from the link t.me/<bot>?start=<code>, or after finding the bot
    by its username: then Telegram sends a plain /start) -> (chat id, their name), or None.  Network hiccups (VPN,
    a cut long poll) are retried until the time is up."""
    end, offset = time.time() + timeout_s, None
    call(token, "deleteWebhook", timeout=20)          # getUpdates does not work while a webhook is set
    while time.time() < end and not stop():
        try:
            ups = call(token, "getUpdates", {"timeout": 10, "offset": offset, "allowed_updates": ["message"]},
                       timeout=30)
        except TelegramError as e:
            if "no connection" not in str(e) and "Conflict" not in str(e):
                raise
            time.sleep(3); continue
        for u in ups:
            offset = u["update_id"] + 1
            m = u.get("message") or {}
            text = (m.get("text") or "").strip()
            if text == "/start" or text.startswith("/start ") and text.split()[1] == code:
                ch = m["chat"]
                try:
                    call(token, "getUpdates", {"offset": offset, "timeout": 0}, timeout=20)   # mark as read
                except TelegramError:
                    pass
                return ch["id"], " ".join(x for x in (ch.get("first_name"), ch.get("last_name")) if x) or \
                    ch.get("title") or str(ch["id"])
    return None


def cut(text, n):
    return text if len(text) <= n else text[:n - 1] + "…"


def send_text(sec, html_text, silent=False, buttons=None):
    """buttons: [[(label, callback data ≤ 64 bytes), …], …] -> an inline keyboard under the message."""
    kb = {"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in row] for row in buttons]} if buttons else None
    params = {"chat_id": sec["chat"], "text": cut(html_text, TEXT_MAX), "parse_mode": "HTML",
              "disable_web_page_preview": True, "disable_notification": silent, "reply_markup": kb}
    try:
        return call(sec["token"], "sendMessage", params)
    except TelegramError as e:
        if "parse entities" not in str(e):
            raise
        # Telegram did not accept the formatting: send the same text without it rather than nothing
        plain = html.unescape(re.sub(r"<[^>]+>", "", html_text))
        return call(sec["token"], "sendMessage", dict(params, text=cut(plain, TEXT_MAX), parse_mode=None))


def answer_button(sec, callback_id, text=""):
    call(sec["token"], "answerCallbackQuery", {"callback_query_id": callback_id, "text": text}, timeout=20)


def set_profile(token, photo_jpg=None):
    """The bot's menu of commands, its description and (if given) its photo: Tracktor's logo."""
    call(token, "setMyCommands", {"commands": [{"command": c, "description": d} for c, d in COMMANDS]})
    call(token, "setMyDescription", {"description": DESCRIPTION})
    call(token, "setMyShortDescription", {"short_description": SHORT_DESCRIPTION})
    if photo_jpg:
        call(token, "setMyProfilePhoto", {"photo": {"type": "static", "photo": "attach://logo"}},
             [("logo", "tracktor.jpg", photo_jpg)], timeout=120)


def reply_parameters(message_id):
    return {"message_id": message_id, "allow_sending_without_reply": True} if message_id is not None else None


def send_photos(sec, photos, silent=False, *, reply_to=None):
    """photos: [(filename, bytes, caption)]; up to 10 per album (one alone goes as a plain photo)."""
    for k in range(0, len(photos), ALBUM_MAX):
        chunk = photos[k:k + ALBUM_MAX]
        if len(chunk) == 1:
            name, data, cap = chunk[0]
            call(sec["token"], "sendPhoto", {"chat_id": sec["chat"], "caption": cut(cap, CAPTION_MAX),
                                             "disable_notification": silent, "reply_parameters": reply_parameters(reply_to)},
                 [("photo", name, data)], timeout=180)
            continue
        media = [{"type": "photo", "media": f"attach://p{i}", "caption": cut(cap, CAPTION_MAX)}
                 for i, (_, _, cap) in enumerate(chunk)]
        call(sec["token"], "sendMediaGroup", {"chat_id": sec["chat"], "media": media, "disable_notification": silent,
                                            "reply_parameters": reply_parameters(reply_to)},
             [(f"p{i}", name, data) for i, (name, data, _) in enumerate(chunk)], timeout=300)


def send_file(sec, name, data, caption="", silent=True, *, reply_to=None):
    call(sec["token"], "sendDocument", {"chat_id": sec["chat"], "caption": cut(caption, CAPTION_MAX),
                                        "disable_notification": silent, "reply_parameters": reply_parameters(reply_to)},
         [("document", name, data)], timeout=300)
