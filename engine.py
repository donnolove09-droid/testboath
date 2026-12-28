# -*- coding: utf-8 -*-
"""Quản lý acc (đăng nhập Garena -> chat token) + engine gửi tin."""

import json
import os
import re
import threading
import time
import uuid

from chat_api import ChatSession, ChatError, extract_rooms
from garena_login import login_garena, GarenaLoginError


LOG_LIMIT = 400
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ACCOUNTS_FILE = os.path.join(BASE_DIR, "accounts.json")


def now_ts():
    return time.strftime("%H:%M:%S")


class Account:
    def __init__(self, user, password):
        self.id = uuid.uuid4().hex[:8]
        self.user = user
        self.password = password
        self.status = "cho"        # cho | dang_dang_nhap | san_sang | loi
        self.error = ""
        self.uid = 0
        self.chat_token = ""
        self.sent = 0
        self.failed = 0
        self.session = None        # ChatSession

    def public(self):
        return {
            "id": self.id,
            "user": self.user,
            "status": self.status,
            "error": self.error,
            "uid": self.uid,
            "has_token": bool(self.chat_token),
            "sent": self.sent,
            "failed": self.failed,
        }


class Engine:
    def __init__(self):
        self.lock = threading.RLock()
        self.accounts = []          # list[Account]
        self.logs = []              # list[dict]
        self.spam = {
            "running": False,
            "channel": "",
            "sent": 0,
            "failed": 0,
            "started_at": 0,
            "texts": [],
        }
        self._stop_evt = threading.Event()
        self._worker = None
        self._login_threads = {}
        self._login_sem = threading.Semaphore(5)
        self._pending_spam = None
        self._load_accounts()

    # ── lưu acc ra file ────────────────────────────────────────────────────
    def _load_accounts(self):
        try:
            with open(ACCOUNTS_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            for it in data or []:
                u = (it.get("user") or "").strip()
                p = it.get("password") or ""
                if u:
                    self.accounts.append(Account(u, p))
        except Exception:
            pass

    def _save_accounts(self):
        try:
            data = [{"user": a.user, "password": a.password} for a in self.accounts]
            tmp = ACCOUNTS_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
            os.replace(tmp, ACCOUNTS_FILE)
        except Exception:
            pass

    # ── logs ────────────────────────────────────────────────────────────────
    def log(self, level, msg):
        with self.lock:
            self.logs.append({"t": now_ts(), "ts": time.time(), "level": level, "msg": msg})
            if len(self.logs) > LOG_LIMIT:
                self.logs = self.logs[-LOG_LIMIT:]

    # ── accounts ────────────────────────────────────────────────────────────
    def parse_and_add(self, text):
        added = 0
        lines = (text or "").replace("\r", "\n").split("\n")
        pat = re.compile(r"^\s*([^\s|:\t;]+)\s*[|:\t; ]\s*([^\s]+)\s*$")
        with self.lock:
            exist = {a.user.lower() for a in self.accounts}
            for ln in lines:
                ln = ln.strip()
                if not ln or ln.startswith("#"):
                    continue
                m = pat.match(ln)
                if not m:
                    continue
                u, p = m.group(1), m.group(2)
                if u.lower() in exist:
                    continue
                exist.add(u.lower())
                self.accounts.append(Account(u, p))
                added += 1
        if added:
            self._save_accounts()
            self.log("info", "Đã thêm %d acc" % added)
        return added

    def list_accounts(self):
        with self.lock:
            return [a.public() for a in self.accounts]

    def clear_accounts(self):
        with self.lock:
            if self.spam["running"]:
                return False
            self.accounts = []
            self._save_accounts()
        return True

    def delete_account(self, aid):
        with self.lock:
            self.accounts = [a for a in self.accounts if a.id != aid]
            self._save_accounts()

    def _get_account(self, aid):
        for a in self.accounts:
            if a.id == aid:
                return a
        return None

    # ── login ───────────────────────────────────────────────────────────────
    def login_all(self, ids=None):
        with self.lock:
            targets = [a for a in self.accounts if a.status in ("cho", "loi")]
            if ids:
                targets = [a for a in targets if a.id in ids]
        for a in targets:
            if a.id in self._login_threads and self._login_threads[a.id].is_alive():
                continue
            t = threading.Thread(target=self._login_one, args=(a,), daemon=True)
            self._login_threads[a.id] = t
            t.start()
        return len(targets)

    def _login_one(self, acc):
        with self.lock:
            acc.status = "dang_dang_nhap"
            acc.error = ""
        self._login_sem.acquire()
        try:
            res = login_garena(acc.user, acc.password, timeout=20)
            sess = ChatSession(timeout=20)
            sess.open_from_redirect(res.get("redirect", ""))
            sess.fetch_chat_token()
            with self.lock:
                acc.uid = res.get("uid", 0)
                acc.chat_token = sess.chat_token
                acc.session = sess
                acc.status = "san_sang"
                acc.error = ""
            self.log("ok", "Đăng nhập OK: %s (uid %s)" % (acc.user, acc.uid))
        except (GarenaLoginError, ChatError) as e:
            with self.lock:
                acc.status = "loi"
                acc.error = str(e)
            self.log("err", "Đăng nhập lỗi %s: %s" % (acc.user, e))
        except Exception as e:
            with self.lock:
                acc.status = "loi"
                acc.error = "loi_ket_noi: %s" % e
            self.log("err", "Đăng nhập lỗi %s: %s" % (acc.user, e))
        finally:
            try:
                self._login_sem.release()
            except Exception:
                pass
            self._try_pending_spam()

    # ── channel helpers ─────────────────────────────────────────────────────
    def _first_session(self):
        with self.lock:
            for a in self.accounts:
                if a.status == "san_sang" and a.session:
                    return a
        return None

    def find_channels(self, keyword=""):
        acc = self._first_session()
        if not acc:
            raise ChatError("chua_co_acc_dang_nhap")
        out = []
        try:
            data = acc.session.event_search()
            out.extend(extract_rooms(data))
        except Exception as e:
            self.log("err", "event/search lỗi: %s" % e)
        try:
            data2 = acc.session.my_events()
            out.extend(extract_rooms(data2))
        except Exception as e:
            self.log("err", "my-events lỗi: %s" % e)
        seen = set()
        uniq = []
        for r in out:
            if r["channel"] in seen:
                continue
            seen.add(r["channel"])
            uniq.append(r)
        return uniq

    def probe_channel(self, channel_id):
        """Thử đọc tin của 1 channel -> trả về ít tin gần nhất."""
        acc = self._first_session()
        if not acc:
            raise ChatError("chua_co_acc_dang_nhap")
        data = acc.session.get_messages(channel_id, prev=10, next_=0)
        msgs = data.get("messages") if isinstance(data, dict) else data
        return msgs or []

    WORLD_CANDIDATES = [
        "world", "thegioi", "the-gioi", "the_gioi", "global", "all",
        "chung", "congdong", "lienquan", "lienquan-world", "lienquan_the_gioi",
        "aov-world", "aov-vn-world", "vn-world", "world-chat", "worldchat",
        "world_chat", "global-chat", "1", "0",
    ]

    def scan_channels(self, extra=None):
        """Thử một loạt channelId ứng viên, trả về cái nào đọc được."""
        acc = self._first_session()
        if not acc:
            raise ChatError("chua_co_acc_dang_nhap")
        cands = list(self.WORLD_CANDIDATES)
        for x in (extra or []):
            if x and str(x) not in cands:
                cands.append(str(x))
        found = []
        for cid in cands:
            try:
                data = acc.session.get_messages(cid, prev=1, next_=1)
                msgs = data.get("messages") if isinstance(data, dict) else data
                found.append({"channel": cid, "ok": True,
                              "count": len(msgs or []),
                              "last": (msgs or [{}])[0].get("message", "") if msgs else ""})
            except Exception as e:
                found.append({"channel": cid, "ok": False, "error": str(e)})
        return found

    # ── spam ────────────────────────────────────────────────────────────────
    def start_spam(self, channel, texts, interval_ms=1500, count=0, ids=None):
        with self.lock:
            if self.spam["running"]:
                return False, "dang_chay"
            ready = [a for a in self.accounts if a.status == "san_sang" and a.session]
            if ids:
                ready = [a for a in ready if a.id in ids]
            if not ready:
                if self.accounts:
                    self._pending_spam = {
                        "channel": channel, "texts": texts,
                        "interval_ms": interval_ms, "count": count, "ids": ids,
                    }
                    self.log("info", "Chưa có acc sẵn sàng — tự đăng nhập rồi sẽ tự gửi")
                    self.login_all(ids)
                    return False, "dang_dang_nhap_se_tu_gui"
                return False, "chua_co_acc_san_sang"
            texts = [t for t in (texts or []) if str(t).strip()]
            if not texts:
                return False, "chua_co_noi_dung"
            if not channel:
                return False, "chua_co_channel"
            self.spam.update({
                "running": True,
                "channel": str(channel),
                "sent": 0,
                "failed": 0,
                "started_at": time.time(),
                "texts": texts,
                "interval_ms": max(200, int(interval_ms)),
                "count": int(count or 0),
            })
            self._stop_evt.clear()
            self._worker = threading.Thread(
                target=self._spam_loop, args=(ready, str(channel), texts,
                                              max(200, int(interval_ms)), int(count or 0)),
                daemon=True)
            self._worker.start()
        self.log("info", "Bắt đầu gửi vào kênh %s (%d acc)" % (channel, len(ready)))
        return True, "ok"

    def _try_pending_spam(self):
        with self.lock:
            p = self._pending_spam
            if not p:
                return
            ready = [a for a in self.accounts if a.status == "san_sang" and a.session]
            if p.get("ids"):
                ready = [a for a in ready if a.id in p["ids"]]
            pending_login = any(a.status == "dang_dang_nhap" for a in self.accounts)
            if not ready and pending_login:
                return
            self._pending_spam = None
        if ready:
            self.start_spam(channel=p["channel"], texts=p["texts"],
                           interval_ms=p["interval_ms"], count=p["count"], ids=p.get("ids"))
        else:
            self.log("err", "Không có acc nào đăng nhập được — huỷ gửi")

    def stop_spam(self):
        with self.lock:
            if not self.spam["running"]:
                return False
            self.spam["running"] = False
        self._stop_evt.set()
        self.log("info", "Đã dừng gửi tin")
        return True

    def _spam_loop(self, accs, channel, texts, interval_ms, count):
        i = 0
        idx = 0
        try:
            while not self._stop_evt.is_set():
                if count and i >= count:
                    break
                acc = accs[i % len(accs)]
                text = texts[idx % len(texts)]
                try:
                    acc.session.send_message(channel, text)
                    with self.lock:
                        acc.sent += 1
                        self.spam["sent"] += 1
                    self.log("ok", "[%s] gửi: %s" % (acc.user, text[:60]))
                except ChatError as e:
                    with self.lock:
                        acc.failed += 1
                        self.spam["failed"] += 1
                    self.log("err", "[%s] lỗi gửi: %s" % (acc.user, e))
                    if "token_het_han" in str(e):
                        self.log("err", "[%s] token hết hạn — tự đăng nhập lại" % acc.user)
                        with self.lock:
                            acc.status = "cho"
                        threading.Thread(target=self._login_one, args=(acc,),
                                         daemon=True).start()
                except Exception as e:
                    with self.lock:
                        acc.failed += 1
                        self.spam["failed"] += 1
                    self.log("err", "[%s] lỗi: %s" % (acc.user, e))
                i += 1
                idx += 1
                self._stop_evt.wait(interval_ms / 1000.0)
        finally:
            with self.lock:
                self.spam["running"] = False
            self.log("info", "Vòng gửi đã kết thúc (tổng %s tin)" % self.spam["sent"])

    def status(self):
        with self.lock:
            return {
                "spam": {
                    "running": self.spam["running"],
                    "channel": self.spam["channel"],
                    "sent": self.spam["sent"],
                    "failed": self.spam["failed"],
                    "started_at": self.spam["started_at"],
                    "interval_ms": self.spam.get("interval_ms", 0),
                },
                "accounts": [
                    {"id": a.id, "user": a.user, "status": a.status,
                     "error": a.error, "uid": a.uid, "sent": a.sent, "failed": a.failed}
                    for a in self.accounts
                ],
                "logs": self.logs[-120:],
            }
