"""Main window: Telegram commands, report buttons, and linked agent conversations.

Only messages from the chat connected in Settings are answered. Agent turns have their own worker."""
import html, os, shlex, threading, time

from .. import agent, agent_input, agent_media, agent_progress, telegram as tg
from ..config import S, date_str
from ..local import fmt_dt, history, local_exit_text, running_jobs
from ..report import collect, icon, local_run, send_plots
from ..slurm import info_script, parse_info, resolve_logs, slurm_end_text
from ..ssh import ssh_run
from ..storage import DU_EVERY, STORAGE_EVERY, fmt_kb, fullness, keep_du, limit_of, parse_storage, storage_script
from ..usage import (aggregate, billed_jobs, billing_periods, by_account, current_tier, fmt_h, group_script,
                     parse_accounts, parse_group, parse_usage, pricing, usage_script)
from .usage_tab import account_line

LIST_MAX = 40            # lines of a list answer
LOG_LINES = 40           # default lines of /log
USAGE_MAX_AGE = 600      # s: older usage data is read again from sacct
CONVERSATION_BUTTONS = 24
HELP = ("🚜 <b>Tracktor</b> answers while it runs on your computer.\n\n"
        + "\n".join(f"/{c} — {html.escape(d)}" for c, d in tg.COMMANDS)
        + "\n\nA job is given by its id (e.g. <code>123456</code>, <code>123456_7</code>) or by part of its name; "
          "local jobs by their label.")


def ago(t):
    return fmt_dt(time.time() - t) + " ago" if t else ""


class TelegramBotMixin:
    def tg_bot_init(self, logo_jpg):
        self.tg_logo, self.tg_refs, self.tg_next_ref = logo_jpg, {}, 0
        self.tg_agent, self.tg_agent_threads = agent.AgentRunner(), {}
        self.tg_agent_input = agent_input.AgentInput()
        try:
            self.tg_agent_input.start()
        except OSError as exc:
            self.tg_errors.append(f"Could not start the agent question relay: {exc}")
        threading.Thread(target=self.tg_listen, daemon=True).start()

    # ── the loop ──
    def tg_listen(self):
        state = {"offset": None}
        while True:
            try:
                self.tg_listen_once(state)
            except Exception as e:                           # never let the thread die
                self.tg_errors.append(f"bot: {type(e).__name__}: {e}")
                time.sleep(30)

    def tg_listen_once(self, state):
        """One long poll of the bot's messages (or a short wait when the bot is off)."""
        offset = state["offset"]
        sec = tg.load_secret()
        if not tg.ready(sec) or tg.LISTEN_PAUSE.is_set() or not S["tg_commands"]:
            state["offset"] = None; time.sleep(3); return
        if sec.get("profile") != tg.PROFILE_VERSION:      # photo, description and menu of commands, once
            try:
                tg.set_profile(sec["token"], self.tg_logo)
                sec["profile"] = tg.PROFILE_VERSION; tg.save_secret(sec)
            except tg.TelegramError as e:
                self.tg_errors.append(f"bot profile: {e}")
                sec["profile"] = tg.PROFILE_VERSION; tg.save_secret(sec)
        try:
            ups = tg.call(sec["token"], "getUpdates", {"timeout": 25, "offset": offset,
                                                       "allowed_updates": ["message", "callback_query"]},
                          timeout=40)
        except tg.TelegramError:
            time.sleep(10); return
        for u in ups:
            state["offset"] = u["update_id"] + 1
            try:
                self.tg_update(sec, u)
            except tg.TelegramError:
                pass
            except Exception as e:                       # a bug in one answer must not stop the bot
                try:
                    tg.send_text(sec, f"⚠️ {html.escape(type(e).__name__)}: {html.escape(str(e)[:300])}")
                except tg.TelegramError:
                    pass

    def tg_update(self, sec, u):
        if "callback_query" in u:
            q = u["callback_query"]
            chat = (q.get("message") or {}).get("chat", {})
            if chat.get("id") != sec["chat"]:
                return
            data = q.get("data") or ""
            if data.startswith(("conversation:", "agent-input:")):
                if not S["tg_commands"] or not agent.private_message(sec, {"chat": chat, "from": q.get("from", {})}):
                    return
                if data.startswith("conversation:"):
                    tg.answer_button(sec, q["id"])
                    self.tg_cmd_conversation(sec, [data.split(":", 1)[1]])
                else:
                    ref, _, number = data[len("agent-input:"):].partition(":")
                    result = self.tg_agent_input.answer(sec, ref, choice=int(number)) if number in "01234567" and number \
                        else "This question has closed."
                    tg.answer_button(sec, q["id"], result)
                return
            tg.answer_button(sec, q["id"])
            self.tg_button(sec, data)
            return
        m = u.get("message") or {}
        if m.get("chat", {}).get("id") != sec["chat"]:
            return                                        # not the owner's chat: ignored
        text = (m.get("text") or "").strip()
        if not S["tg_commands"]:
            return
        if agent.private_message(sec, m):
            answer = self.tg_agent_input.text_reply(sec, m)
            if answer is not None:
                tg.send_text(sec, answer)
                return
        if not text:
            tg.send_text(sec, HELP)
            return
        if not text.startswith("/"):
            if not self.tg_agent_prompt(sec, m, text):
                tg.send_text(sec, HELP)
            return
        head, *rest = text.split(maxsplit=1)
        cmd = head[1:].split("@")[0].lower()
        prompt = rest[0] if rest else ""
        if cmd == "ask":
            self.tg_agent_prompt(sec, m, prompt, explicit=True)
            return
        if cmd == "conversation" and not agent.private_message(sec, m):
            return
        fn = getattr(self, f"tg_cmd_{cmd}", None)
        if not fn:
            tg.send_text(sec, f"Unknown command /{html.escape(cmd)}.\n\n" + HELP); return
        fn(sec, prompt.split())

    def tg_cmd_agent(self, sec, args):
        link = agent.linked_agent(sec)
        if not link:
            self.tg_cmd_conversation(sec, [])
            return
        provider = agent.PROVIDERS[link["provider"]]
        tg.send_text(sec, f"<b>{link['name']}</b>\n{provider} · {html.escape(link['cwd'])}\n"
                     "Use /conversation to switch.")

    def tg_cmd_conversation(self, sec, args):
        if args:
            if len(args) != 1:
                tg.send_text(sec, "Use <code>/conversation NAME</code> to switch.")
                return
            try:
                link = agent.select_agent(sec, args[0].strip("\"'"))
            except agent.AgentError as exc:
                tg.send_text(sec, html.escape(str(exc)))
                return
            tg.send_text(sec, f"Active conversation is now <b>{link['name']}</b>.")
            return
        state = agent.conversations(sec)
        if not state["conversations"]:
            tg.send_text(sec, "Link a conversation on your computer with "
                         "<code>tracktor agent link codex SESSION_ID --name NAME</code> (or use <code>claude</code>).")
            return
        active = state["active"]
        heading = f"Active conversation is <b>{active}</b>." if active else "Choose an active conversation."
        rows = [[(f"✓ {name}" if name == active else name, f"conversation:{name}")]
                for name in sorted(state["conversations"])]
        for start in range(0, len(rows), CONVERSATION_BUTTONS):
            tg.send_text(sec, heading if start == 0 else "More conversations",
                         buttons=rows[start:start + CONVERSATION_BUTTONS])

    def tg_agent_prompt(self, sec, message, prompt, explicit=False):
        if not agent.private_message(sec, message):
            if explicit:
                tg.send_text(sec, "Open your private chat with this bot to message the agent.")
            return False
        if not prompt:
            tg.send_text(sec, "Send <code>/ask your message</code> or type a message by itself.")
            return True
        link, claimed = agent.claim_message(sec, message)
        if not link:
            if explicit or agent.conversations(sec)["conversations"]:
                self.tg_cmd_conversation(sec, [])
                return True
            return False
        if claimed:
            key = agent.session_key(link)
            self.tg_agent_threads = {k: worker for k, worker in self.tg_agent_threads.items() if worker.is_alive()}
            if key in self.tg_agent_threads:
                tg.send_text(sec, f"{link['name']}: The agent is still working. Send your message again after it replies.")
            else:
                worker = threading.Thread(target=self.tg_agent_turn, args=(sec, link, message, prompt), daemon=True)
                self.tg_agent_threads[key] = worker
                worker.start()
        return True

    def tg_agent_turn(self, sec, link, message, prompt):
        name = link["name"]
        reply_to = message["message_id"]
        try:
            tg.call(sec["token"], "sendChatAction", {"chat_id": sec["chat"], "action": "typing"}, timeout=5)
        except tg.TelegramError:
            pass
        complete = False
        progress = None
        try:
            with self.tg_agent_input.turn(sec, link) as turn:
                progress = agent_progress.AgentProgress(sec, link, reply_to, turn)
                threading.Thread(target=progress.run, daemon=True).start()
                reply = self.tg_agent.run(link, prompt, turn, report=progress.report)
            complete = True
        except (agent.AgentError, OSError) as exc:
            reply = str(exc)
        finally:
            if progress is not None:
                progress.finish(complete)
        if not S["tg_commands"] or not agent.is_linked(link):
            return
        text = f"{name}: {reply}"
        try:
            if len(text.encode("utf-16-le")) <= 2 * tg.TEXT_MAX:
                tg.call(sec["token"], "sendMessage", {"chat_id": sec["chat"], "text": text,
                        "disable_web_page_preview": True,
                        "reply_parameters": tg.reply_parameters(reply_to)})
            else:
                tg.send_file(sec, f"{name}-reply.txt", text.encode("utf-8"), caption=f"{name}: Reply attached.",
                             reply_to=reply_to)
        except tg.TelegramError:
            self.tg_errors.append(f"{name} reply: Telegram did not accept the message.")
            return
        if complete:
            for path, label in agent_media.figure_links(reply, link["cwd"]):
                if not S["tg_commands"] or not agent.is_linked(link):
                    break
                try:
                    if agent_media.send_figure(sec, path, f"{name}: {label}", reply_to):
                        continue
                except (OSError, tg.TelegramError):
                    pass
                self.tg_errors.append(f"{name}: Could not attach {path.name}.")

    # ── finding jobs ──
    def tg_find(self, q):
        """A job by id or by (part of) its name: running first, then the newest finished.
        -> dict(kind="cluster"/"local", c, id, name, running, row) or None."""
        ql = q.lower()
        found = []
        for c in self.clusters:
            s = self.cstate.get(c["name"])
            if not s:
                continue
            for r in s.running:
                found.append((0, -(time.time()), dict(kind="cluster", c=c, id=r["id"], name=r["name"], running=True,
                                                      row=r)))
            for h in s.hist:
                found.append((1, -(h.get("end") or 0), dict(kind="cluster", c=c, id=h["id"], name=h["name"],
                                                            running=False, row=h)))
        for j in running_jobs():
            found.append((0, -j["start"], dict(kind="local", id=j["label"], name=j["label"], running=True, row=j)))
        for r in history():
            found.append((1, -(r.get("end") or 0), dict(kind="local", id=r.get("label", ""), name=r.get("label", ""),
                                                        running=False, row=r)))
        exact = [f for f in found if f[2]["id"] == q]
        part = [f for f in found if ql in (f[2]["name"] or "").lower()]
        best = sorted(exact or part, key=lambda f: (f[0], f[1]))
        return best[0][2] if best else None

    def tg_job(self, j):
        """-> (job dict for report.collect / send_logs, run) of a found job."""
        if j["kind"] == "local":
            r = j["row"]
            run = local_run
            return dict(title=j["name"], where="Local", out=r.get("log"), err=None, wd=r.get("cwd"),
                        start=r.get("start"), end=r.get("end")), run
        c, s = j["c"], self.cstate.get(j["c"]["name"])
        run = lambda script: ssh_run(c["host"], script, timeout=120, pre=c.get("pre", ""))
        paths = (s.log_paths.get(j["id"]) if s else None) or {}
        if not paths.get("out"):
            try:
                paths = resolve_logs(c["host"], c.get("pre", ""), [j["id"]], live=j["running"], check=True).get(
                    j["id"]) or {}
            except OSError:
                paths = {}
            if s and paths:
                s.log_paths[j["id"]] = paths
        r = j["row"]
        return dict(title=j["name"], where=c["name"], out=paths.get("out"), err=paths.get("err"), wd=paths.get("wd"),
                    start=r.get("start"), end=r.get("end")), run

    def tg_ref(self, j):
        """A short reference for a button (callback data is limited to 64 bytes)."""
        self.tg_next_ref += 1
        self.tg_refs[str(self.tg_next_ref)] = j
        if len(self.tg_refs) > 500:
            for k in list(self.tg_refs)[:100]:
                del self.tg_refs[k]
        return str(self.tg_next_ref)

    def tg_report_buttons(self, j):
        ref = self.tg_ref(j)
        return [[("📄 Last 200 lines", f"log:{ref}"), ("🖼 All plots", f"plots:{ref}")]]

    # ── commands ──
    def tg_cmd_start(self, sec, args):
        tg.send_text(sec, HELP)

    tg_cmd_help = tg_cmd_start

    def tg_cmd_running(self, sec, args):
        out = []
        for c in self.clusters:
            s = self.cstate.get(c["name"])
            if not s:
                continue
            run = [r for r in s.running if r["state"] != "PENDING"]
            pend = [r for r in s.running if r["state"] == "PENDING"]
            head = f"<b>{html.escape(c['name'])}</b>: {len(run)} running, {len(pend)} queued"
            if not s.ok:
                head += f"  ⚠️ <i>{html.escape((s.err or 'no connection')[:80])}</i>"
            out.append(head)
            for r in run:
                out.append(f"▶️ {html.escape(r['name'])} · <code>{r['id']}</code> · {r['used']}"
                           + (f" / {r['limit']}" if r.get("limit") else "") + (f" · {html.escape(r['gpu'])}" if r.get("gpu") else ""))
            for r in pend:
                st = s.starts.get(r["id"])
                out.append(f"⏸ {html.escape(r['name'])} · <code>{r['id']}</code> · {html.escape(r.get('reason', ''))}"
                           + (f" · starts ~{time.strftime('%d/%m %H:%M', time.localtime(st))}" if st else ""))
        loc = running_jobs()
        out.append(f"<b>Local</b>: {len(loc)} running")
        for j in loc:
            out.append(f"▶️ {html.escape(j['label'])} · {fmt_dt(time.time() - j['start'])}")
        tg.send_text(sec, "\n".join(out[:LIST_MAX]) + ("\n…" if len(out) > LIST_MAX else ""))

    def tg_cmd_history(self, sec, args):
        since, items = time.time() - 86400, []
        for c in self.clusters:
            s = self.cstate.get(c["name"])
            for h in (s.hist if s else []):
                if (h.get("end") or 0) >= since:
                    txt = slurm_end_text(h["state"], h["exit"])
                    items.append((h["end"], f"{icon(txt)} {html.escape(h['name'])} · <code>{h['id']}</code> · "
                                            f"{html.escape(c['name'])} · {txt} · {ago(h['end'])}"))
        for r in history():
            if (r.get("end") or 0) >= since:
                txt = local_exit_text(r["exit"]) if r.get("exit") is not None else "finished"
                items.append((r["end"], f"{icon(txt)} {html.escape(r.get('label', '?'))} · Local · {txt} · "
                                        f"{ago(r['end'])}"))
        items.sort(reverse=True)
        tg.send_text(sec, "<b>Finished in the last 24 h</b>\n" + ("\n".join(t for _, t in items[:LIST_MAX])
                                                                   or "(none)"))

    def tg_log_reply(self, sec, args, stream):
        if not args:
            tg.send_text(sec, f"Which job?  /{'err' if stream == 'err' else 'log'} &lt;id or name&gt; [lines]"); return
        j = self.tg_find(args[0])
        if not j:
            tg.send_text(sec, f"No job «{html.escape(args[0])}» (running or in the history)."); return
        n = min(int(args[1]), 400) if len(args) > 1 and args[1].isdigit() else LOG_LINES
        job, run = self.tg_job(j)
        if not job.get("out"):
            tg.send_text(sec, f"Could not find the log of {html.escape(j['name'])}."); return
        out, err, _ = collect(job, run, n, max_plots=0)
        text = err if stream == "err" else out
        if stream == "err" and job.get("err") == job.get("out"):
            text = out
        name = os.path.basename(job.get("err" if stream == "err" else "out") or "")
        body = html.escape(text.rstrip()) or "(empty)"
        room = tg.TEXT_MAX - 200
        if len(body) > room:
            body = body[-room:].split("\n", 1)[-1]
        tg.send_text(sec, f"<b>{html.escape(j['name'])}</b> · <code>{html.escape(j['id'])}</code> · "
                          f"{html.escape(job['where'])}\n<i>{html.escape(name)}</i>, last {n} lines:\n<pre>{body}</pre>")

    def tg_cmd_log(self, sec, args):
        self.tg_log_reply(sec, args, "out")

    def tg_cmd_err(self, sec, args):
        self.tg_log_reply(sec, args, "err")

    def tg_cmd_plots(self, sec, args, j=None, max_plots=None):
        if j is None:
            if not args:
                tg.send_text(sec, "Which job?  /plots &lt;id or name&gt;"); return
            j = self.tg_find(args[0])
            if not j:
                tg.send_text(sec, f"No job «{html.escape(args[0])}»."); return
        job, run = self.tg_job(j)
        _, _, plots = collect(job, run, 1, max_plots=max_plots)
        if not plots:
            tg.send_text(sec, f"No plots found for {html.escape(j['name'])}: none announced with "
                              f"<code>TRACKTOR_PLOT:</code> and no new images in its folder."); return
        send_plots(sec, run, plots, silent=True)

    def tg_cluster_arg(self, sec, args):
        """The cluster named in args (or the only one) -> c, or None after answering."""
        if not self.clusters:
            tg.send_text(sec, "No clusters in Tracktor."); return None
        if not args:
            if len(self.clusters) == 1:
                return self.clusters[0]
            tg.send_text(sec, "Which cluster?  " + ", ".join(f"<code>{html.escape(c['name'])}</code>"
                                                             for c in self.clusters)); return None
        q = " ".join(args).lower()
        c = next((c for c in self.clusters if c["name"].lower() == q), None) or \
            next((c for c in self.clusters if c["name"].lower().startswith(q)), None)
        if not c:
            tg.send_text(sec, f"No cluster «{html.escape(q)}».  They are: "
                         + ", ".join(html.escape(c["name"]) for c in self.clusters))
        return c

    def tg_cmd_status(self, sec, args):
        c = self.tg_cluster_arg(sec, args)
        if not c:
            return
        ok, out, err = ssh_run(c["host"], info_script(), timeout=90, pre=c.get("pre", ""))
        if not ok:
            tg.send_text(sec, f"No connection to {html.escape(c['name'])}: {html.escape(err)}"); return
        info = parse_info(out)
        lines = [f"<b>{html.escape(c['name'])}</b>: free now (partition · idle nodes · free CPUs · free GPUs · "
                 f"mine R/PD)"]
        for p in info["parts"]:
            gpus = ", ".join(f"{v}/{p['gpu_tot'].get(k, 0)}" + (f" {k}" if k else "") for k, v in p["gpu_free"].items())
            lines.append(f"• <b>{html.escape(p['name'])}</b> · {p['idle']}/{p['nodes']} · {p['cpu_free']}/"
                         f"{p['cpu_tot']}" + (f" · {gpus}" if gpus else "") + f" · {p['my_run']}/{p['my_pend']}")
        tg.send_text(sec, "\n".join(lines[:LIST_MAX]))

    def tg_cmd_usage(self, sec, args):
        cl = [self.tg_cluster_arg(sec, args)] if args else self.clusters
        out = []
        for c in cl:
            if not c:
                return
            s = self.cstate.get(c["name"])
            if s is None:
                continue
            if s.usage is None or time.time() - (s.usage_t or 0) > USAGE_MAX_AGE:
                ok, text, err = ssh_run(c["host"], usage_script(), timeout=240, pre=c.get("pre", ""))
                if not ok:
                    out.append(f"<b>{html.escape(c['name'])}</b>: no connection ({html.escape(err)})"); continue
                s.usage, s.usage_t, s.assoc = parse_usage(text), time.time(), parse_accounts(text)
            u = c.get("usage", {})
            since = time.mktime(time.strptime(u["since"], "%Y-%m-%d")) if u.get("since") else None
            tot = aggregate(s.usage, since, "day")["summary"]
            line = (f"<b>{html.escape(c['name'])}</b> (since {u.get('since') or 'always'}): "
                    f"{fmt_h(tot['cpu_h'])} CPU·h, {fmt_h(tot['gpu_h'])} GPU·h; last 7 days "
                    f"{fmt_h(tot['last7']['cpu_h'])} CPU·h, {fmt_h(tot['last7']['gpu_h'])} GPU·h")
            if pricing(u) or by_account(u):
                line += "\n   " + self.tg_usage_cost(c, s, u, since)
            out.append(line)
        tg.send_text(sec, "\n".join(out) or "No clusters in Tracktor.")

    def tg_usage_cost(self, c, s, u, since):
        """One line: your cost and, when billed to an account, the account's hours and cost (read now if needed)."""
        now, cur = time.time(), html.escape(u.get("currency", "€"))
        if by_account(u):
            first = aggregate(billed_jobs(s.usage, u, s.assoc), since, "day", now)["summary"]["first"]
            periods = billing_periods(since if since is not None else (first or now), now, u.get("bill_start"))
            key = (u["account"], tuple(int(p) for p, _ in periods))
            if s.group_key != key or s.group is None or now - s.group_t > USAGE_MAX_AGE:
                ok, text, err = ssh_run(c["host"], group_script(u["account"], periods), timeout=120,
                                        pre=c.get("pre", ""))
                try:
                    if not ok:
                        raise OSError(err)
                    s.group, s.group_err = parse_group(text, u["account"]), ""
                except OSError as e:
                    s.group, s.group_err = None, str(e)
                s.group_key, s.group_t = key, time.time()
        _, bill, note, acct = self.usage_costs(None, c, s, u, since, "day", now)
        if note:
            return html.escape(note)
        head = account_line(u, acct) + "\n   " if acct is not None else ""
        if not bill:
            return head.rstrip() or "cost: not available"
        row_cost, periods = bill
        p = periods[-1]
        line = head + f"your cost: <b>{sum(row_cost.values()):,.2f} {cur}</b>"
        if u.get("bill_start"):
            line += f"; this billing period (since {date_str(p['start'])}): <b>{p['cost']:,.2f} {cur}</b>"
        if p["group"] is not None:
            line += f"; the account pays {p['group_cost']:,.2f} {cur}"
        if u.get("mode") == "tiers" and u.get("tiers"):
            n, f, left = current_tier(p["group"] if p["group"] is not None else p["mine"], u["tiers"])
            line += f", tier {n} (× {float(f):g})" + (f", {fmt_h(left)} h to the next" if left else "")
        return line

    def tg_cmd_disk(self, sec, args):
        cl = [self.tg_cluster_arg(sec, args)] if args else self.clusters
        out = []
        for c in cl:
            if not c:
                return
            s = self.cstate.get(c["name"])
            if s is None:
                continue
            if s.storage is None or time.time() - s.storage_t > STORAGE_EVERY:
                du = time.time() - s.du_t > DU_EVERY
                ok, text, err = ssh_run(c["host"], storage_script(du, c.get("storage_dirs", [])), timeout=150, pre=c.get("pre", ""))
                if not ok:
                    out.append(f"<b>{html.escape(c['name'])}</b>: no connection ({html.escape(err[:150])})"); continue
                areas = parse_storage(text)
                s.du = keep_du(areas, s.du)
                s.du_t = time.time() if du else s.du_t
                s.storage, s.storage_t, s.storage_err = areas, time.time(), ""
            lines = [f"<b>{html.escape(c['name'])}</b>"]
            for a in s.storage:
                pct, of = fullness(a)
                lim = limit_of(a)
                warn = "⚠ " if (of == "limit" and pct >= 90) or (of == "disk" and pct >= 95) else ""
                lines.append(f"  {warn}{html.escape(a['label'])}: {fmt_kb(a['used_kb'])}"
                             + (f" of {fmt_kb(lim)} ({pct:.0f} %)" if lim else
                                f", no quota; disk {pct:.0f} % full, {fmt_kb(a['disk_free_kb'])} free"))
            out.append("\n".join(lines if s.storage else lines + ["  no areas found"]))
        tg.send_text(sec, "\n\n".join(out) or "No clusters in Tracktor.")

    def tg_cmd_cancel(self, sec, args):
        if not args:
            tg.send_text(sec, "Which job?  /cancel &lt;id&gt;"); return
        j = self.tg_find(args[0])
        if not j or j["kind"] != "cluster" or not j["running"]:
            tg.send_text(sec, f"No running or queued cluster job «{html.escape(args[0])}»."); return
        ref = self.tg_ref(j)
        tg.send_text(sec, f"Cancel <b>{html.escape(j['name'])}</b> (<code>{html.escape(j['id'])}</code>) on "
                          f"{html.escape(j['c']['name'])}?", buttons=[[("Yes, cancel it", f"cancel:{ref}"),
                                                                       ("No", "noop:")]])

    # ── buttons ──
    def tg_button(self, sec, data):
        what, _, ref = data.partition(":")
        if what == "noop":
            return
        j = self.tg_refs.get(ref)
        if not j:
            tg.send_text(sec, "That button is no longer valid (already used, or Tracktor was restarted): use the commands, e.g. "
                              "/log &lt;id&gt;."); return
        if what == "log":
            self.tg_log_reply(sec, [j["id"], "200"], "out")
        elif what == "plots":
            self.tg_cmd_plots(sec, [], j=j, max_plots=30)
        elif what == "cancel":
            del self.tg_refs[ref]                         # only once
            c = j["c"]
            ok, out, err = ssh_run(c["host"], f"scancel {shlex.quote(j['id'])} 2>&1", timeout=30, pre=c.get("pre", ""))
            tg.send_text(sec, f"⛔ {html.escape(j['name'])} (<code>{html.escape(j['id'])}</code>) cancelled."
                         if ok and not out.strip() else f"scancel: {html.escape(out.strip() or err)}")
            s = self.cstate.get(c["name"])
            if s:
                s.t = 0                                    # query the cluster again at the next refresh
