# -*- coding: utf-8 -*-
"""
Garena MSDK login (Liên Quân Mobile VN - app_id 100054) + OAuth redirect code.
Port gọn từ bộ checker đã chạy được: LOGIN_PREPARE -> LOGIN -> CMD_APP_OAUTH_LOGIN.
"""
import hashlib
import os
import random
import socket
import struct
import time

# ── Protocol constants ───────────────────────────────────────────────────────
HOST = "mconnect.gxx.garenanow.com"
PORT = 19000

CLIENT_PLATFORM_ANDROID = 17
CLIENT_VERSION = 283
CLIENT_TYPE = 4352
CMD_LOGIN_PREPARE = 256
CMD_LOGIN = 257
CMD_APP_OAUTH_LOGIN = 439
CMD_C2S_REQUEST = 2
LIEN_QUAN_APP_ID = 100054
PACKET_VERSION = (CLIENT_PLATFORM_ANDROID << 24) + CLIENT_VERSION
CLIENT_ID_MASK = 4354
_pkt_counter = random.randint(0, 0x3FFFFF)

# redirect_uri dùng cho trang cộng đồng Liên Quân (lấy chat accessToken)
CONGDONG_REDIRECT = "https://congdong.lienquan.garena.vn/auth/login/callback"


def _next_id() -> int:
    global _pkt_counter
    _pkt_counter = (_pkt_counter + 1) & 0x7FFFFFFF
    return CLIENT_ID_MASK | _pkt_counter


# ── XTEA-CBC (little-endian blocks) ─────────────────────────────────────────
_XTEA_DELTA = 0x9E3779B9
_XTEA_ROUNDS = 32


def _mix(v: int) -> int:
    return ((v << 4) & 0xFFFFFFFF) ^ (v >> 5)


def _xtea_enc_block(v0: int, v1: int, key: bytes):
    k = struct.unpack('<4I', key)
    s = 0
    for _ in range(_XTEA_ROUNDS):
        v0 = (v0 + (((_mix(v1) + v1) & 0xFFFFFFFF) ^ ((s + k[s & 3]) & 0xFFFFFFFF))) & 0xFFFFFFFF
        s = (s + _XTEA_DELTA) & 0xFFFFFFFF
        v1 = (v1 + (((_mix(v0) + v0) & 0xFFFFFFFF) ^ ((s + k[(s >> 11) & 3]) & 0xFFFFFFFF))) & 0xFFFFFFFF
    return v0, v1


def _xtea_dec_block(v0: int, v1: int, key: bytes):
    k = struct.unpack('<4I', key)
    s = (_XTEA_DELTA * _XTEA_ROUNDS) & 0xFFFFFFFF
    for _ in range(_XTEA_ROUNDS):
        v1 = (v1 - (((_mix(v0) + v0) & 0xFFFFFFFF) ^ ((s + k[(s >> 11) & 3]) & 0xFFFFFFFF))) & 0xFFFFFFFF
        s = (s - _XTEA_DELTA) & 0xFFFFFFFF
        v0 = (v0 - (((_mix(v1) + v1) & 0xFFFFFFFF) ^ ((s + k[s & 3]) & 0xFFFFFFFF))) & 0xFFFFFFFF
    return v0, v1


def xtea_encrypt(data: bytes, key: bytes) -> bytes:
    pad = 8 - len(data) % 8
    data = data + bytes([pad] * pad)
    R = struct.unpack('<Q', os.urandom(8))[0]
    enc_R = struct.pack('<2I', *_xtea_enc_block(*struct.unpack('<2I', struct.pack('<Q', R)), key))
    prev = enc_R
    out = bytearray(enc_R)
    pt_sum = R
    last_ct = enc_R
    for i in range(0, len(data), 8):
        pt_block = data[i:i + 8]
        pt_sum = (pt_sum + struct.unpack('<Q', pt_block)[0]) & 0xFFFFFFFFFFFFFFFF
        blk = bytes(a ^ b for a, b in zip(pt_block, prev))
        v0, v1 = _xtea_enc_block(*struct.unpack('<2I', blk), key)
        prev = struct.pack('<2I', v0, v1)
        last_ct = prev
        out.extend(prev)
    last_ct_val = struct.unpack('<Q', last_ct)[0]
    check_bytes = struct.pack('<Q', last_ct_val ^ pt_sum)
    out.extend(struct.pack('<2I', *_xtea_enc_block(*struct.unpack('<2I', check_bytes), key)))
    return bytes(out)


def xtea_decrypt(data: bytes, key: bytes) -> bytes:
    if len(data) < 24 or len(data) % 8 != 0:
        return data
    iv = data[:8]
    body = data[8:-8]
    out = bytearray()
    prev = iv
    for i in range(0, len(body), 8):
        blk = body[i:i + 8]
        v0, v1 = _xtea_dec_block(*struct.unpack('<2I', blk), key)
        out.extend(bytes(a ^ b for a, b in zip(struct.pack('<2I', v0, v1), prev)))
        prev = blk
    if out:
        pad = out[-1]
        if 1 <= pad <= 8 and all(b == pad for b in out[-pad:]):
            out = out[:-pad]
    return bytes(out)


# ── Minimal protobuf ────────────────────────────────────────────────────────
def _varint_enc(n: int) -> bytes:
    out = bytearray()
    while n > 0x7F:
        out.append((n & 0x7F) | 0x80)
        n >>= 7
    out.append(n & 0x7F)
    return bytes(out)


def _pf_varint(tag: int, n: int) -> bytes:
    return _varint_enc((tag << 3) | 0) + _varint_enc(n)


def _pf_bytes(tag: int, b: bytes) -> bytes:
    return _varint_enc((tag << 3) | 2) + _varint_enc(len(b)) + b


def _pf_str(tag: int, s: str) -> bytes:
    return _pf_bytes(tag, s.encode('utf-8'))


def _proto_decode(data: bytes) -> dict:
    fields = {}
    pos = 0
    while pos < len(data):
        try:
            key = 0
            shift = 0
            while True:
                b = data[pos]
                pos += 1
                key |= (b & 0x7F) << shift
                if not (b & 0x80):
                    break
                shift += 7
            fn, wt = key >> 3, key & 7
            if wt == 0:
                val = 0
                shift = 0
                while True:
                    b = data[pos]
                    pos += 1
                    val |= (b & 0x7F) << shift
                    if not (b & 0x80):
                        break
                    shift += 7
                fields[fn] = val
            elif wt == 2:
                ln = 0
                shift = 0
                while True:
                    b = data[pos]
                    pos += 1
                    ln |= (b & 0x7F) << shift
                    if not (b & 0x80):
                        break
                    shift += 7
                fields[fn] = data[pos:pos + ln]
                pos += ln
            else:
                break
        except IndexError:
            break
    return fields


# ── TCP framing ─────────────────────────────────────────────────────────────
def _build_frame(cmd: int, body: bytes) -> bytes:
    hdr = (
        _pf_varint(1, PACKET_VERSION) +
        _pf_varint(2, _next_id()) +
        _pf_varint(3, CMD_C2S_REQUEST) +
        _pf_varint(4, cmd) +
        _pf_varint(6, int(time.time()))
    )
    payload = struct.pack('>H', len(hdr)) + hdr + body
    return struct.pack('<I', len(payload)) + payload


def _recvall(sock, n: int) -> bytes:
    buf = b''
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("Connection dropped")
        buf += chunk
    return buf


def _recv_frame(sock):
    size = struct.unpack('<I', _recvall(sock, 4))[0]
    payload = _recvall(sock, size)
    hdr_len = struct.unpack('>H', payload[:2])[0]
    hdr = _proto_decode(payload[2:2 + hdr_len])
    body = payload[2 + hdr_len:]
    return hdr, body


def _recv_cmd_frame(sock, target_cmd: int, max_tries: int = 5):
    last_hdr, last_body = {5: -1}, b''
    for _ in range(max_tries):
        hdr, body = _recv_frame(sock)
        last_hdr, last_body = hdr, body
        if hdr.get(4, 0) == target_cmd:
            return hdr, body
    return last_hdr, last_body


def _build_enc_frame(cmd: int, body: bytes, session_key: bytes) -> bytes:
    hdr = (
        _pf_varint(1, PACKET_VERSION) +
        _pf_varint(2, _next_id()) +
        _pf_varint(3, CMD_C2S_REQUEST) +
        _pf_varint(4, cmd) +
        _pf_varint(6, int(time.time()))
    )
    payload = struct.pack('>H', len(hdr)) + hdr + body
    enc_payload = xtea_encrypt(payload, session_key)
    return struct.pack('<I', len(enc_payload)) + enc_payload


def _recv_enc_frame(sock, session_key: bytes):
    size = struct.unpack('<I', _recvall(sock, 4))[0]
    payload = xtea_decrypt(_recvall(sock, size), session_key)
    hdr_len = struct.unpack('>H', payload[:2])[0]
    hdr = _proto_decode(payload[2:2 + hdr_len])
    body = payload[2 + hdr_len:]
    return hdr, body


def _send_cmd(sock, cmd: int, body: bytes, session_key: bytes, max_tries: int = 5):
    sock.sendall(_build_enc_frame(cmd, body, session_key))
    for _ in range(max_tries):
        hdr, resp_body = _recv_enc_frame(sock, session_key)
        if hdr.get(4, 0) == cmd:
            return hdr, resp_body
    return {5: -1}, b''


# ── Login messages ──────────────────────────────────────────────────────────
def _account_type(account: str) -> int:
    if account.isdigit():
        return 3
    if '@' in account:
        return 2
    return 1


def _build_login_prepare(account: str, rand_key: bytes, captcha_key: str = "", captcha: str = "") -> bytes:
    inner = (
        _pf_varint(1, 0) +
        _pf_varint(2, _account_type(account)) +
        _pf_str(3, account) +
        _pf_varint(4, CLIENT_TYPE) +
        _pf_varint(5, CLIENT_VERSION)
    )
    if captcha_key:
        inner += _pf_str(7, captcha_key)
    if captcha:
        inner += _pf_str(8, captcha)
    enc = xtea_encrypt(inner, rand_key)
    return _pf_bytes(1, rand_key) + _pf_bytes(2, enc)


def _derive_login_key(password: str, salt: str, verify_code: str):
    md5hex = hashlib.md5(password.encode('utf-8')).hexdigest()
    inner_raw = hashlib.sha256((md5hex + salt).encode('utf-8')).digest()
    inner_hex = inner_raw.hex()
    xtea_key = hashlib.sha256((inner_hex + verify_code).encode('utf-8')).digest()[:16]
    return xtea_key, md5hex.encode('ascii')


def _build_login(account: str, password: str, salt: str, verify_code: str):
    xtea_key, pw_hash = _derive_login_key(password, salt, verify_code)
    user_status_bytes = _pf_varint(2, 4608)
    device_id = os.urandom(16)
    inner = (
        _pf_bytes(1, pw_hash) +
        _pf_varint(2, 0) +
        _pf_bytes(3, user_status_bytes) +
        _pf_bytes(4, device_id)
    )
    return _pf_bytes(1, xtea_encrypt(inner, xtea_key)), xtea_key


def _get_app_redirect_url(sock, session_key: bytes, redirect_uri: str) -> str:
    body = (
        _pf_varint(1, LIEN_QUAN_APP_ID) +
        _pf_str(2, redirect_uri) +
        _pf_varint(3, 1) +
        _pf_str(4, "") +
        _pf_varint(5, 0) +
        _pf_varint(6, CLIENT_PLATFORM_ANDROID)
    )
    hdr, resp = _send_cmd(sock, CMD_APP_OAUTH_LOGIN, body, session_key)
    if hdr.get(5, 0) != 0:
        return ''
    fields = _proto_decode(resp)
    url = fields.get(2, b'')
    return url.decode('utf-8') if isinstance(url, bytes) else str(url)


RESULT_MAP = {
    1: "SAI_MAT_KHAU",
    2: "KHONG_TON_TAI",
    3: "CAPTCHA",
    4: "BI_KHOA",
    5: "LOCK_BAO_MAT",
}


class GarenaLoginError(Exception):
    pass


def login_garena(account: str, password: str, timeout: int = 15) -> dict:
    """Đăng nhập Garena (MSDK) -> uid + session_key + redirect url (code OAuth)."""
    sock = socket.create_connection((HOST, PORT), timeout=timeout)
    sock.settimeout(timeout)
    try:
        rand_key = os.urandom(16)
        sock.sendall(_build_frame(CMD_LOGIN_PREPARE, _build_login_prepare(account, rand_key)))
        hdr, body = _recv_cmd_frame(sock, CMD_LOGIN_PREPARE)
        rc = hdr.get(5, 0)
        if rc != 0:
            raise GarenaLoginError(RESULT_MAP.get(rc, "LOI_PREPARE_%s" % rc))

        prep_reply = _proto_decode(body)
        reply_key = prep_reply.get(1, b'')
        reply_data = prep_reply.get(2, b'')
        if not reply_key or not reply_data:
            raise GarenaLoginError("PREPARE_RONG")
        prep_data = _proto_decode(xtea_decrypt(reply_data, reply_key))
        salt = prep_data.get(1, b'')
        verify_code = prep_data.get(2, b'')
        salt = salt.decode('utf-8') if isinstance(salt, bytes) else str(salt)
        verify_code = verify_code.decode('utf-8') if isinstance(verify_code, bytes) else str(verify_code)

        login_body, xtea_key = _build_login(account, password, salt, verify_code)
        sock.sendall(_build_frame(CMD_LOGIN, login_body))
        hdr, body = _recv_cmd_frame(sock, CMD_LOGIN)
        rc = hdr.get(5, 0)
        if rc != 0:
            raise GarenaLoginError(RESULT_MAP.get(rc, "LOI_LOGIN_%s" % rc))

        login_reply = _proto_decode(body)
        enc_reply = login_reply.get(1, b'')
        if not enc_reply:
            raise GarenaLoginError("LOGIN_RONG")
        decoded = _proto_decode(xtea_decrypt(enc_reply, xtea_key))
        uid = decoded.get(1, 0)
        session_key = decoded.get(2, b'')
        if not uid or not session_key:
            raise GarenaLoginError("KHONG_LAY_DUOC_SESSION")

        redirect = _get_app_redirect_url(sock, session_key, CONGDONG_REDIRECT)
        return {
            "uid": uid,
            "session_key_hex": session_key.hex(),
            "redirect": redirect,
        }
    finally:
        try:
            sock.close()
        except Exception:
            pass
