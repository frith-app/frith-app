"""Contract tests for the Code-mode "send while a reply is running" queue (static/code.js).

A running reply must not block the next message: send turns into "queue", a separate stop button
appears beside it, the draft is held in a strip above the composer, and it goes out on its own once
the session goes idle. This mirrors the chat-mode queue (static/app.js + #chatQueue) and locks the
structure so it can't regress. These read the file as text only, so they need no server or config.

Run:  venv/bin/python -m unittest tests.test_code_queue_ui -v"""
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
CODE_JS = (ROOT / "static" / "code.js").read_text(encoding="utf-8")
CHAT_CSS = (ROOT / "static" / "chat.css").read_text(encoding="utf-8")


class SplitSendStopButtonTests(unittest.TestCase):
    def test_a_dedicated_icon_only_stop_button_is_built_hidden(self):
        self.assertIn(
            'els.stopSend = h("button", { type: "button", class: "icon-btn stop-inline", '
            '"aria-label": "Stop", "data-tooltip": "Stop", hidden: true',
            CODE_JS)
        self.assertIn("els.stopSend.onclick = () => stop();", CODE_JS)

    def test_stop_and_send_share_a_box_actions_cell_like_the_chat_composer(self):
        self.assertIn('h("div", { class: "box-actions" }, els.stopSend, els.send)', CODE_JS)

    def test_queue_strip_sits_between_the_thread_and_the_composer(self):
        self.assertIn(
            'els.queued = h("section", { class: "chat-queue", "aria-label": "Queued messages", hidden: true })',
            CODE_JS)
        self.assertIn("root.replaceChildren(els.banner, els.thread, els.queued, els.form);", CODE_JS)


class PaintSendSplitTests(unittest.TestCase):
    def test_busy_with_a_draft_moves_stop_out_and_turns_send_into_queue(self):
        self.assertIn("const split = busy && draft;", CODE_JS)
        self.assertIn("els.stopSend.hidden = !split;", CODE_JS)
        # the arrow stays (not the stop square) whenever there is something to send
        self.assertIn('els.send.classList.toggle("busy", busy && !draft);', CODE_JS)
        self.assertIn('els.send.setAttribute("aria-label", "Queue message");', CODE_JS)
        self.assertIn('window.Tooltip?.set(els.send, "Queue");', CODE_JS)

    def test_busy_with_an_empty_composer_keeps_send_as_stop(self):
        self.assertIn('els.send.setAttribute("aria-label", "Stop");', CODE_JS)
        self.assertIn('window.Tooltip?.set(els.send, "Stop");', CODE_JS)

    def test_send_stays_enabled_while_busy_with_a_draft(self):
        # the fix itself: a drafted message can be sent (queued) while a reply runs. Only an
        # in-flight upload blocks it; the old code disabled send for the whole busy window.
        self.assertIn(
            "els.send.disabled = st.loading || st.sending || (busy ? draft && waiting :",
            CODE_JS)


class SubmitRoutingTests(unittest.TestCase):
    def test_submit_queues_a_draft_or_stops_when_busy_and_sends_when_idle(self):
        self.assertIn("if (st.busy) { hasDraft() ? queueDraft() : stop(); }", CODE_JS)
        self.assertIn("else send();", CODE_JS)
        # Enter routes through the same form submit, so it queues too
        self.assertIn("els.form.requestSubmit();", CODE_JS)


class QueueFunctionTests(unittest.TestCase):
    def test_the_queue_helpers_exist(self):
        for fn in ("queueDraft", "paintQueued", "editQueued", "removeQueued",
                   "restoreDraft", "flushQueued", "filesSummary"):
            self.assertRegex(CODE_JS, rf"function {fn}\(", f"code.js should define {fn}()")

    def test_send_accepts_a_queued_item_and_leaves_the_composer_alone(self):
        self.assertRegex(CODE_JS, r"async function send\(from = null\)")
        self.assertIn(
            'const text = from ? String(from.text || "") : els.input.value.trim();', CODE_JS)
        self.assertIn('if (!from) { els.input.value = ""; autosize(); }', CODE_JS)
        self.assertRegex(CODE_JS, r"return ok;", "send() should report whether the prompt was accepted")

    def test_render_paints_the_strip_and_drains_the_queue(self):
        # render() runs every frame: it repaints the strip and, when idle, flushes the queue
        self.assertRegex(CODE_JS, r"paintSend\(\);\s*paintQueued\(\);\s*paintHead\(\);")
        self.assertRegex(CODE_JS, r"paintScrolled\(\);\s*flushQueued\(\);\s*\}")

    def test_flush_cannot_reenter_and_backs_off_after_a_failure(self):
        self.assertRegex(CODE_JS, r"if \(flushBusy \|\| !st\.sid \|\| st\.busy \|\| st\.sending")
        self.assertIn("flushBusy = true;", CODE_JS)
        # a rejected prompt must not be retried in a tight loop from render()
        self.assertRegex(CODE_JS, r"Date\.now\(\) - flushFailedAt < 3000")

    def test_queued_drafts_are_keyed_per_session(self):
        self.assertIn("const queues = new Map();", CODE_JS)
        self.assertRegex(CODE_JS, r"queues\.get\(st\.sid\)")
        self.assertRegex(CODE_JS, r"queues\.set\(st\.sid, q\)")


class QueueStripMarkupTests(unittest.TestCase):
    def test_the_strip_reuses_the_shared_chat_queue_classes(self):
        # no new CSS: the strip is built from the same .cq-* classes chat mode uses. Match each
        # class inside a class attribute (some carry several classes, e.g. "cq-btn cq-more").
        for cls in ("cq-head", "cq-status", "cq-dot", "cq-list", "cq-item",
                    "cq-num", "cq-text", "cq-preview", "cq-meta", "cq-tools", "cq-btn", "cq-more"):
            self.assertTrue(
                re.search(rf'class:\s*"[^"]*\b{re.escape(cls)}\b[^"]*"', CODE_JS),
                f"queue strip should use .{cls} in code.js")
            self.assertTrue(
                re.search(rf'\.{re.escape(cls)}\b', CHAT_CSS),
                f".{cls} should be defined in chat.css")

    def test_queue_actions_are_icon_only_with_short_tooltips(self):
        self.assertIn('"aria-label": "Edit queued message", "data-tooltip": "Edit"', CODE_JS)
        self.assertIn('"aria-label": "Remove queued message", "data-tooltip": "Remove"', CODE_JS)
        self.assertIn('"aria-label": "Queued message actions"', CODE_JS)
        self.assertIn('"data-tooltip": "Actions"', CODE_JS)

    def test_no_button_uses_a_title_attribute(self):
        for line in CODE_JS.splitlines():
            if re.search(r'h\(\s*"button"', line):
                self.assertNotRegex(line, r'\btitle\s*:', "buttons must use data-tooltip, not title")


if __name__ == "__main__":
    unittest.main()