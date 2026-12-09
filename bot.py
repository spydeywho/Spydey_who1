# bot.py — Free Fire Like Telegram Bot
# accounts.txt থেকে auto UID/Pass নেয়
# Command: /like <target_uid>

import time
import json
import random
import asyncio
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
import requests
import urllib3
import binascii
import os
from Crypto.Cipher import AES
from Crypto.Util.Padding import pad
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# ─── CONFIG ───────────────────────────────────────────────────────────────────
BOT_TOKEN = os.environ.get("BOT_TOKEN", "")
ACCOUNTS_FILE    = "accounts.txt"      # uid:password প্রতি লাইনে
RELEASE_VERSION  = "OB55"
# ──────────────────────────────────────────────────────────────────────────────


class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"OK")

    def log_message(self, format, *args):
        pass


def start_keep_alive():
    port = int(os.environ.get("PORT", 10000))
    server = HTTPServer(("0.0.0.0", port), HealthHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()


# ════════════════════════════════════════════════════════
#  Accounts loader
# ════════════════════════════════════════════════════════

def load_accounts():
    """accounts.txt পড়ে list of (uid, pwd) return করে"""
    if not os.path.exists(ACCOUNTS_FILE):
        return []
    accounts = []
    with open(ACCOUNTS_FILE, "r") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split(":", 1)
            if len(parts) == 2:
                accounts.append((parts[0].strip(), parts[1].strip()))
    return accounts


def pick_account():
    """accounts list থেকে random একটা account নেয়"""
    accounts = load_accounts()
    if not accounts:
        return None, None
    uid, pwd = random.choice(accounts)
    return uid, pwd


# ════════════════════════════════════════════════════════
#  Protobuf helpers
# ════════════════════════════════════════════════════════

def vr(n):
    d = []
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            b |= 0x80
        d.append(b)
        if not n:
            break
    return bytes(d)


def pb(F):
    p = bytearray()
    for f, v in F.items():
        if isinstance(v, bool):
            p.extend(vr((f << 3) | 0))
            p.extend(vr(1 if v else 0))
        elif isinstance(v, int):
            p.extend(vr((f << 3) | 0))
            p.extend(vr(v))
        elif isinstance(v, str):
            d = v.encode()
            p.extend(vr((f << 3) | 2))
            p.extend(vr(len(d)))
            p.extend(d)
        elif isinstance(v, (bytes, bytearray)):
            d = bytes(v)
            p.extend(vr((f << 3) | 2))
            p.extend(vr(len(d)))
            p.extend(d)
    return bytes(p)


def rv(data, pos):
    r = 0
    s = 0
    while pos < len(data):
        b = data[pos]
        pos += 1
        r |= (b & 0x7F) << s
        if not (b & 0x80):
            break
        s += 7
    return r, pos


def parse_pb(data):
    f = {}
    pos = 0
    n = len(data)
    while pos < n:
        try:
            k, pos = rv(data, pos)
        except Exception:
            break
        fn = k >> 3
        wt = k & 7
        try:
            if wt == 0:
                v, pos = rv(data, pos)
            elif wt == 2:
                ln, pos = rv(data, pos)
                v = data[pos:pos + ln]
                pos += ln
            elif wt == 5:
                v = data[pos:pos + 4]
                pos += 4
            elif wt == 1:
                v = data[pos:pos + 8]
                pos += 8
            else:
                break
        except Exception:
            break
        f.setdefault(fn, []).append(v)
    return f


def enc(k, i, p):
    pl = 16 - (len(p) % 16)
    return AES.new(k, AES.MODE_CBC, i).encrypt(p + bytes([pl]) * pl)


def enc_hex(data):
    key = b'Yg&tc%DEuh6%Zc^8'
    iv  = b'6oyZDr22E3ychjM%'
    cipher = AES.new(key, AES.MODE_CBC, iv)
    padded = pad(data, AES.block_size)
    return binascii.hexlify(cipher.encrypt(padded)).decode()


def strip_prefix(b):
    if len(b) <= 64:
        return b
    try:
        if 8 in parse_pb(b):
            return b
    except Exception:
        pass
    try:
        if 8 in parse_pb(b[64:]):
            return b[64:]
    except Exception:
        pass
    return b[64:]


# ════════════════════════════════════════════════════════
#  Garena OAuth + JWT
# ════════════════════════════════════════════════════════

def oauth(uid, pwd):
    try:
        R = requests.post(
            "https://100067.connect.garena.com/api/v2/oauth/guest/token:grant",
            headers={
                "User-Agent": "GarenaMSDK/4.0.19P4(G011A ;Android 9;en;US;)",
                "Content-Type": "application/json; charset=utf-8",
            },
            json={
                "client_id": 100067,
                "client_secret": "2ee44819e9b4598845141067b281621874d0d5d7af9d8f7e00c1e54715b7d1e3",
                "client_type": 2,
                "device_id": "",
                "password": pwd,
                "response_type": "token",
                "uid": int(uid),
            },
            verify=False,
            timeout=20,
        )
    except Exception:
        return None
    if R.status_code not in (200, 201):
        return None
    try:
        J = R.json()
    except Exception:
        return None
    if J.get("code") != 0:
        return None
    d = J.get("data", {})
    if not d.get("access_token") or not d.get("open_id"):
        return None
    return d


def get_jwt(uid, pwd):
    acc = oauth(uid, pwd)
    if not acc:
        return None
    P = {}
    P[3]  = time.strftime("%Y-%m-%d %H:%M:%S")
    P[4]  = "free fire"
    P[5]  = 1
    P[7]  = "1.132.9"
    P[8]  = "Android OS 14 / API-34 (UP1A.231005.007/V816.0.15.0.UNQMIXM)"
    P[9]  = "Handheld"
    P[10] = "Grameenphone"
    P[11] = "CarrierDataNetwork"
    P[12] = 1666
    P[13] = 750
    P[14] = "352"
    P[15] = "ARM64 FP ASIMD AES | 2400 | 8"
    P[16] = 5563
    P[17] = "Mali-G57 MC2"
    P[18] = "OpenGL ES 3.2 v1.r32p1-01eac0.0a0b917d9265b4c01be9925306306139"
    P[19] = "Google|9cc73f7a-91f6-40f6-87ec-5b67e597eb8c"
    P[20] = "59.152.5.188"
    P[21] = "en"
    P[22] = acc["open_id"]
    P[23] = "8"
    P[24] = "Handheld"
    P[25] = "Xiaomi 2312DRAABI"
    P[26] = "BD"
    P[29] = acc["access_token"]
    P[30] = 1
    P[41] = "Grameenphone"
    P[42] = "Cellular"
    P[57] = "7428b253defc164018c604a1ebbfebdf"
    P[60] = 109685
    P[61] = 58294
    P[62] = 797
    P[63] = 18000
    P[64] = 58818
    P[65] = 109685
    P[66] = 58818
    P[67] = 109685
    P[73] = 2
    P[74] = "/data/app/~~cqQgpdMykLQEM3odipXatw==/com.dts.freefireth-G6e5yOt1dtuXG5Ambhj18g==/lib/arm64"
    P[76] = 1
    P[77] = "b8e0cd5e295eee42f5860d3c86e483dd|/data/app/~~cqQgpdMykLQEM3odipXatw==/com.dts.freefireth-G6e5yOt1dtuXG5Ambhj18g==/base.apk"
    P[78] = 3
    P[79] = 2
    P[81] = "64"
    P[83] = "2019121229"
    P[85] = 3
    P[86] = "OpenGLES2"
    P[87] = 4095
    P[88] = 8
    P[89] = b"FwQVTgUPX1UaUllDDwcWCRBpWAUOUgsvA1snWlBaO1kFYg=="
    P[90] = "Dhaka"
    P[91] = "C"
    P[92] = 8043
    P[93] = "android"
    P[94] = "KqsHT4XbSZhqerDNUhjbS3DxG/4+I62zQU2tZFJN91kBUICAlZ5yujshLKvjlk/KiShfKfis8EeB1PMhFHIodWPncZC4fCHYF3TcTwNj95aWY/S3"
    P[95] = 111207
    P[96] = '{"cur_rate":[60,90,120],"support_etc2":false}'
    P[97] = 1
    P[98] = 1
    P[99] = "4"
    P[100] = "4"
    P[102] = "GQ]        e"
    P[103] = 1
    P[104] = 45174
    P[105] = 1
    P[106] = "https://dl-bs.ggpolarbear.com/live/ABHotUpdates/|https://core-bs.ggpolarbear.com/live/ABHotUpdates/|a4332cb1c1a84e51dd77441e4856ed5a"
    P[107] = "1.9393e7b8e53e8aeb"

    try:
        R = requests.post(
            "https://loginbp.ppmainecoonghj.com/MajorLogin",
            headers={
                "User-Agent": "UnityPlayer/2018.4.12f1 (UnityWebRequest/1.0, libcurl/8.5.0-DEV)",
                "Accept": "/",
                "Accept-Encoding": "deflate, gzip",
                "X-GA-SV": str(int(time.time())),
                "Authorization": "Bearer ",
                "X-GA": "v1 1",
                "ReleaseVersion": RELEASE_VERSION,
                "Content-Type": "application/x-www-form-urlencoded",
                "X-Unity-Version": "2018.4.12f1",
            },
            data=enc(b"Yg&tc%DEuh6%Zc^8", b"6oyZDr22E3ychjM%", pb(P)),
            verify=False,
            timeout=20,
        )
    except Exception:
        return None

    if R.status_code not in (200, 201) or not R.content:
        return None

    f = parse_pb(strip_prefix(R.content))
    j = f.get(8, [None])[0]
    s = f.get(10, [None])[0]
    if not isinstance(j, bytes):
        return None
    server = s.decode() if isinstance(s, bytes) else "https://clientbp.ppmainecoonghj.com"
    if not server.startswith("http"):
        server = "https://" + server
    return j.decode(), server


# ════════════════════════════════════════════════════════
#  Player Info fetch
# ════════════════════════════════════════════════════════

def fetch_player_info(target_uid, jwt, server):
    encrypted = enc_hex(pb({1: int(target_uid), 2: 1}))
    url = server + "/GetPlayerPersonalShow"
    headers = {
        "User-Agent": "Dalvik/2.1.0 (Linux; U; Android 9; ASUS_Z01QD Build/PI)",
        "Connection": "Keep-Alive",
        "Accept-Encoding": "gzip",
        "Authorization": f"Bearer {jwt}",
        "Content-Type": "application/x-www-form-urlencoded",
        "Expect": "100-continue",
        "X-Unity-Version": "2018.4.11f1",
        "X-GA": "v1 1",
        "ReleaseVersion": RELEASE_VERSION,
    }
    try:
        r = requests.post(
            url, data=bytes.fromhex(encrypted),
            headers=headers, verify=False, timeout=15,
        )
        if not r.content:
            return None
        parsed = parse_pb(r.content)
        acct_raw = parsed.get(1, [None])[0]
        if not isinstance(acct_raw, bytes):
            return None
        acct = parse_pb(acct_raw)

        def gs(fields, key):
            v = fields.get(key, [None])[0]
            if isinstance(v, bytes):
                return v.decode("utf-8", errors="replace")
            return str(v) if v is not None else ""

        def gi(fields, key):
            v = fields.get(key, [None])[0]
            if isinstance(v, int):
                return v
            if isinstance(v, bytes):
                try:
                    return int.from_bytes(v, "little")
                except Exception:
                    return 0
            return 0

        return {
            "uid":    gi(acct, 1),
            "name":   gs(acct, 3),
            "region": gs(acct, 5),
            "level":  gi(acct, 6),
            "likes":  gi(acct, 21),
        }
    except Exception:
        return None


# ════════════════════════════════════════════════════════
#  Send Like
# ════════════════════════════════════════════════════════

def send_like(jwt, target_uid, server):
    H = {
        "Expect": "100-continue",
        "Authorization": f"Bearer {jwt}",
        "X-Unity-Version": "2018.4.11f1",
        "X-GA": "v1 1",
        "ReleaseVersion": RELEASE_VERSION,
        "Content-Type": "application/x-www-form-urlencoded",
        "User-Agent": "Dalvik/2.1.0 (Linux; U; Android 11; SM-A305F Build/RP1A.200720.012)",
        "Host": server.replace("https://", "").replace("http://", "").split("/")[0],
        "Connection": "Keep-Alive",
        "Accept-Encoding": "gzip",
    }
    p = enc(b"Yg&tc%DEuh6%Zc^8", b"6oyZDr22E3ychjM%", pb({1: int(target_uid), 2: "ME"}))
    url = server + "/LikeProfile"
    for _ in range(3):
        try:
            R = requests.post(url, data=p, headers=H, timeout=10, verify=False)
            if R.status_code == 200:
                return True, None
            err = f"code={R.status_code}"
        except Exception as e:
            err = str(e)
        time.sleep(1)
    return False, err


# ════════════════════════════════════════════════════════
#  Main like flow
# ════════════════════════════════════════════════════════

def do_like(target_uid):
    sender_uid, sender_pwd = pick_account()
    if not sender_uid:
        return {"ok": False, "error": "accounts.txt খালি বা নেই"}

    res = get_jwt(sender_uid, sender_pwd)
    if not res:
        return {"ok": False, "error": f"JWT নেওয়া যায়নি (account: {sender_uid})"}
    jwt, server = res

    info_before  = fetch_player_info(target_uid, jwt, server)
    before_likes = info_before["likes"] if info_before else 0

    ok, err = send_like(jwt, target_uid, server)

    info_after = fetch_player_info(target_uid, jwt, server)

    if info_after:
        after_likes = info_after["likes"]
        gained      = after_likes - before_likes
        return {
            "ok":           ok,
            "error":        err,
            "sender_uid":   sender_uid,
            "name":         info_after["name"]   or "Unknown",
            "uid":          info_after["uid"]    or target_uid,
            "level":        info_after["level"]  or 0,
            "region":       info_after["region"] or "BD",
            "before_likes": before_likes,
            "after_likes":  after_likes,
            "gained":       gained,
        }
    else:
        return {
            "ok":           ok,
            "error":        err,
            "sender_uid":   sender_uid,
            "name":         "—",
            "uid":          target_uid,
            "level":        "—",
            "region":       "BD",
            "before_likes": before_likes,
            "after_likes":  before_likes,
            "gained":       0,
        }


# ════════════════════════════════════════════════════════
#  Telegram Bot Commands
# ════════════════════════════════════════════════════════

async def start_command(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    total = len(load_accounts())
    await update.message.reply_text(
        "🔫 Free Fire Like Bot\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "লাইক দিতে নিচের command ব্যবহার করুন:\n\n"
        "/like <Target_UID>\n\n"
        "📌 উদাহরণ:\n"
        "/like 10397520851\n\n"
        f"📦 Loaded accounts: {total}\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "📢 Creator: @spydey_who",
    )


async def help_command(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "📖 Help\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "/like <target_uid> — লাইক পাঠান\n\n"
        "Bot নিজে থেকে accounts.txt থেকে account নেবে।\n\n"
        "📌 উদাহরণ:\n"
        "/like 10397520851\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
        "📢 @spydey_who",
    )


async def accounts_command(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    """কতটা account আছে দেখায়"""
    accounts = load_accounts()
    await update.message.reply_text(
        f"📦 Accounts Status\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"✅ মোট accounts: {len(accounts)}\n"
        f"📄 File: {ACCOUNTS_FILE}\n"
        f"━━━━━━━━━━━━━━━━━━━━",
    )


async def like_command(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    args = ctx.args

    if len(args) < 1:
        await update.message.reply_text(
            "❌ ব্যবহার:\n/like <target_uid>\n\n"
            "📌 উদাহরণ:\n/like 10397520851",
        )
        return

    target_uid = args[0].strip()

    if not target_uid.isdigit():
        await update.message.reply_text(
            "❌ Target UID শুধু সংখ্যা হতে হবে।",
        )
        return

    if not load_accounts():
        await update.message.reply_text(
            "❌ accounts.txt নেই বা খালি!\n\n"
            "📄 accounts.txt ফাইলে এরকম করে account যোগ করুন:\n"
            "uid:password\n"
            "uid:password",
        )
        return

    loading = await update.message.reply_text(
        f"⏳ লাইক পাঠানো হচ্ছে...\n"
        f"🎯 Target: {target_uid}\n"
        f"_অপেক্ষা করুন..._",
    )

    loop = asyncio.get_event_loop()
    result = await loop.run_in_executor(None, do_like, target_uid)

    if result["ok"]:
        gained = result["gained"]
        status_txt = "লাইক গেছে ✅" if gained > 0 else "লাইক গেছে ✅ (limit এ ছিল)"
        await loading.edit_text(
            f"✅ লাইক সফলভাবে দেওয়া হয়েছে!\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"👤 নাম: {result['name']}\n"
            f"🆔 UID: {result['uid']}\n"
            f"🌍 Region: {result['region']}\n"
            f"⭐ Level: {result['level']}\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"❤️ লাইক (আগে): {result['before_likes']}\n"
            f"💖 লাইক (পরে): {result['after_likes']}\n"
            f"🎁 API দিয়েছে: {gained}\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"📌 Status: {status_txt}\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"🤖 Powered by @spydey_who\n"
            f"📢 @spydey_who",
        )
    else:
        await loading.edit_text(
            f"❌ লাইক দেওয়া যায়নি\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"🎯 Target UID: {target_uid}\n"
            f"⚠️ Error: {result.get('error', 'Unknown')}\n\n"
            f"💡 সম্ভাব্য কারণ:\n"
            f"• Account ভুল\n"
            f"• লাইক limit শেষ\n"
            f"• Server সমস্যা\n"
            f"━━━━━━━━━━━━━━━━━━━━\n"
            f"📢 @spydey_who",
        )


# ════════════════════════════════════════════════════════
#  Main
# ════════════════════════════════════════════════════════

async def main():
    start_keep_alive()
    app = Application.builder().token(BOT_TOKEN).build()
    app.add_handler(CommandHandler("start",    start_command))
    app.add_handler(CommandHandler("help",     help_command))
    app.add_handler(CommandHandler("like",     like_command))
    app.add_handler(CommandHandler("accounts", accounts_command))
    print("🤖 SPYDEY LIKE চালু হচ্ছে...")
    async with app:
        await app.start()
        await app.updater.start_polling(allowed_updates=Update.ALL_TYPES)
        await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(main())
