# -*- coding: utf-8 -*-
"""
Garena chat (chat.gws.garena.vn) + site cộng đồng Liên Quân (congdong.lienquan.garena.vn).

Luồng đã reverse từ bundle của congdong.lienquan.garena.vn:
  1) GET /auth/login/callback?code=...  -> set cookie session (đăng nhập bằng Garena OAuth)
  2) GET /api/chat/user                 -> {"accessToken": "..."}
  3) chat API: base https://chat.gws.garena.vn/public-api
     header: X-Api-Key: <accessToken>
     GET  /messages/{channelId}?messageTimestamp=...&prevLimit=20&nextLimit=0
     POST /messages/{channelId}     body {"message": "..."}  (gửi tin)
     PUT  /messages/{msgId}         body {"message": "...", "clientToken": "..."}
     DELETE /messages/{msgId}
     POST /channels/{channelId}/mark-messages-as-read
     GET  /channels/{channelId}/unread-count
  channelId = event.roomRoomChatId (lấy từ /api/event/search hoặc /api/event/detail)
"""
import json
import time
from urllib.parse import quote

import requests

CONGDONG_BASE = "https://congdong.lienquan.garena.vn"
CHAT_BASE = "https://chat.gws.garena.vn/public-api"

UA = ("Mozilla/5.0 (Linux; Android 13; SM-S918B) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Mobile Safari/537.36")


def _hdr(extra=None):
    h = {
        "User-Agent": UA,
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "vi-VN,vi;q=0.9,en;q=0.8",
        "Origin": CONGDONG_BASE,
        "Referer": CONGDONG_BASE + "/",
    }
    if extra:
        h.update(extra)
    return h


class ChatError(Exception):
    pass


class ChatSession:
    """Một acc đã đăng nhập: giữ cookie site cộng đồng + accessToken của chat."""

    def __init__(self, timeout=20):
        self.timeout = timeout
        self.http = requests.Session()
        self.http.headers.update(_hdr())
        self.chat_token = ""
        self.uid = ""
        self.profile = {}

    # ── 1. nhận session site cộng đồng từ redirect url (có ?code=...) ──────
    def open_from_redirect(self, redirect_url: str):
        if not redirect_url:
            raise ChatError("redirect_rong")
        r = self.http.get(redirect_url, timeout=self.timeout, allow_redirects=True)
        if r.status_code >= 400:
            raise ChatError("callback_loi_%s" % r.status_code)
        return r

    # ── 2. lấy chat accessToken ─────────────────────────────────────────────
    def fetch_chat_token(self):
        r = self.http.get(CONGDONG_BASE + "/api/chat/user", timeout=self.timeout)
        if r.status_code != 200:
            raise ChatError("chat_user_loi_%s" % r.status_code)
        try:
            data = r.json()
        except Exception:
            raise ChatError("chat_user_khong_phai_json")
        token = data.get("accessToken") or data.get("access_token") or ""
        if not token:
            raise ChatError("khong_co_accessToken")
        self.chat_token = token
        self.profile = data
        return token

    # ── 3. gọi chat API ─────────────────────────────────────────────────────
    def _chat_headers(self):
        return _hdr({
            "X-Api-Key": self.chat_token,
            "Content-Type": "application/json",
        })

    def _chat(self, method, path, **kw):
        url = CHAT_BASE + path
        r = self.http.request(method, url, headers=self._chat_headers(),
                              timeout=self.timeout, **kw)
        return r

    def get_messages(self, channel_id, prev=20, next_=0, ts=None):
        ts = ts or time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())
        path = "/messages/%s?messageTimestamp=%s&prevLimit=%d&nextLimit=%d" % (
            quote(str(channel_id), safe=""), quote(ts), prev, next_)
        r = self._chat("GET", path)
        if r.status_code != 200:
            raise ChatError("messages_loi_%s" % r.status_code)
        try:
            return r.json()
        except Exception:
            return {}

    def send_message(self, channel_id, text, base64_img=None):
        body = {"message": text}
        if base64_img:
            body["base64Img"] = base64_img
        path = "/messages/%s" % quote(str(channel_id), safe="")
        r = self._chat("POST", path, data=json.dumps(body, ensure_ascii=False).encode("utf-8"))
        if r.status_code in (401, 403):
            raise ChatError("token_het_han_%s" % r.status_code)
        if r.status_code >= 400:
            raise ChatError("gui_loi_%s" % r.status_code)
        try:
            return r.json()
        except Exception:
            return {"ok": True}

    def edit_message(self, msg_id, text, client_token="abc"):
        path = "/messages/%s" % quote(str(msg_id), safe="")
        body = {"message": text, "clientToken": client_token}
        r = self._chat("PUT", path, data=json.dumps(body, ensure_ascii=False).encode("utf-8"))
        if r.status_code >= 400:
            raise ChatError("sua_loi_%s" % r.status_code)
        try:
            return r.json()
        except Exception:
            return {}

    def delete_message(self, msg_id):
        path = "/messages/%s" % quote(str(msg_id), safe="")
        r = self._chat("DELETE", path)
        if r.status_code >= 400:
            raise ChatError("xoa_loi_%s" % r.status_code)
        return True

    def mark_read(self, channel_id):
        path = "/channels/%s/mark-messages-as-read" % quote(str(channel_id), safe="")
        return self._chat("POST", path).status_code

    def unread_count(self, channel_id):
        path = "/channels/%s/unread-count" % quote(str(channel_id), safe="")
        r = self._chat("GET", path)
        try:
            return r.json()
        except Exception:
            return {}

    # ── 4. site cộng đồng: tìm sự kiện -> roomRoomChatId (channel chat) ─────
    def event_search(self, params=None):
        q = ""
        if params:
            q = "?" + "&".join("%s=%s" % (k, quote(str(v))) for k, v in params.items())
        r = self.http.get(CONGDONG_BASE + "/api/event/search/" + q, timeout=self.timeout)
        if r.status_code != 200:
            raise ChatError("event_search_loi_%s" % r.status_code)
        try:
            return r.json()
        except Exception:
            return {}

    def my_events(self):
        r = self.http.get(CONGDONG_BASE + "/api/event/my-events", timeout=self.timeout)
        if r.status_code != 200:
            raise ChatError("my_events_loi_%s" % r.status_code)
        try:
            return r.json()
        except Exception:
            return {}

    def event_detail(self, event_id):
        r = self.http.get(CONGDONG_BASE + "/api/event/detail/?eventId=%s" % event_id,
                          timeout=self.timeout)
        if r.status_code != 200:
            raise ChatError("event_detail_loi_%s" % r.status_code)
        try:
            return r.json()
        except Exception:
            return {}


def extract_rooms(data):
    """Bóc các event có roomRoomChatId từ response event search / my-events."""
    rooms = []
    seen = set()

    def walk(node):
        if isinstance(node, dict):
            if "roomRoomChatId" in node and node.get("roomRoomChatId"):
                rid = str(node.get("roomRoomChatId"))
                if rid not in seen:
                    seen.add(rid)
                    rooms.append({
                        "channel": rid,
                        "eventId": node.get("id") or node.get("eventId"),
                        "name": node.get("name") or node.get("title") or "",
                        "startDate": node.get("startDate") or node.get("eventStartTime") or "",
                    })
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(data)
    return rooms
