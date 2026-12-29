#!/usr/bin/env python3
"""A pretend Telegram with several people, for the test computer only: one small web server on 127.0.0.1:9900. Start the wizard and the server watch with
WIZ_TELEGRAM=http://127.0.0.1:9900 and any token.

    python3 phone.py                                          run
    curl 'localhost:9900/say?who=77&name=Kim&text=hello'      somebody writes to the bot
    curl 'localhost:9900/tap?who=77&name=Kim&data=w:see:..'   somebody presses a button
    curl 'localhost:9900/heard?who=77'                        what the bot said to them

With more than one bot: &bot=7654321, the number in front of its token. Without it a message goes to whichever bot asks first.
"""
import json
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

QUEUE, HEARD, N = [], [], [int(time.time())]
LONGEST, NAP = 25, .3                      # how long a question may stay open, and how often it looks


def number():
    N[0] += 1
    return N[0]


def form(raw):
    """A message with a picture in it comes as a form."""
    out = {}
    for part in raw.split(raw.split(b"\r\n", 1)[0])[1:-1]:
        head, _, body = part.partition(b"\r\n\r\n")
        name = head.split(b'name="', 1)[1].split(b'"')[0].decode()
        out[name] = f"a file of {len(body) - 2} bytes" if b"filename=" in head else body[:-2].decode()
    return out


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def out(self, body):
        body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        url = urllib.parse.urlsplit(self.path)
        q = dict(urllib.parse.parse_qsl(url.query))
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if raw:
            q |= json.loads(raw) if raw[:1] == b"{" else form(raw) if raw[:2] == b"--" else dict(urllib.parse.parse_qsl(raw.decode()))
        if url.path.startswith("/bot"):
            return self.telegram(url.path.rsplit("/", 1)[1], q, url.path[4:].split(":")[0])
        who = int(q.get("who", 0))
        frm = {"id": who, "is_bot": False, "first_name": q.get("name", "Owner")}
        if url.path == "/say":
            QUEUE.append({"bot": q.get("bot"), "update_id": number(), "message": {"message_id": number(), "date": int(time.time()), "from": frm, "chat": {"id": who, "type": "private"}, "text": q["text"],
                          **({"entities": [{"type": "bot_command", "offset": 0, "length": len(q["text"].split()[0])}]} if q["text"].startswith("/") else {})}})
        elif url.path == "/tap":
            QUEUE.append({"bot": q.get("bot"), "update_id": number(), "callback_query": {"id": str(number()), "from": frm, "data": q["data"]}})
        self.out([h for h in HEARD if not who or h["who"] in (who, None)] if url.path == "/heard" else {"ok": True})

    do_POST = do_GET

    def telegram(self, method, q, bot):
        if method == "getMe":
            return self.out({"ok": True, "result": {"id": 1, "is_bot": True, "first_name": "Test", "username": f"pretend_{bot}_bot"}})
        if method == "getUpdates":
            end, offset = time.time() + min(int(q.get("timeout") or 0), LONGEST), int(q.get("offset") or 0)
            QUEUE[:] = [u for u in QUEUE if u["update_id"] >= offset or u["bot"] not in (None, bot)]        # dealt with, so never again, like the real one
            while not (res := [u for u in QUEUE if u["update_id"] >= offset and u["bot"] in (None, bot)]) and time.time() < end:
                time.sleep(NAP)
            return self.out({"ok": True, "result": res})
        if isinstance(q.get("reply_markup"), str):                    # some programs send it as text
            q["reply_markup"] = json.loads(q["reply_markup"])
        if method.startswith("send") or method == "answerCallbackQuery":
            HEARD.append({"bot": bot, "who": int(q["chat_id"]) if "chat_id" in q else None, "how": method, "text": q.get("text") or q.get("caption") or "", "photo": q.get("photo", ""),
                          "buttons": [b for row in (q.get("reply_markup") or {}).get("inline_keyboard", []) for b in row]})
        self.out({"ok": True, "result": {"message_id": number(), "date": int(time.time()), "chat": {"id": int(q["chat_id"]), "type": "private"}} if method.startswith("send") else True})


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", 9900), H).serve_forever()
