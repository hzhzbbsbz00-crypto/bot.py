# -*- coding: utf-8 -*-
"""
VIP VIRAL VIDEOS — Telegram Bot (bot.py) + Auto Withdraw Proof System
Total Withdrawals: Random 1 to 1000
"""
import os
import sys
import json
import time
import html
import re
import random
import threading
import traceback
import urllib.request
import urllib.error
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, HTTPServer
from PIL import Image, ImageDraw, ImageFont
import requests

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
DB_URL = os.environ.get("DB_URL", "https://golden-reword-default-rtdb.firebaseio.com").rstrip("/")
DB_SECRET = os.environ.get("DB_SECRET", "").strip()
WEBAPP_URL = os.environ.get("WEBAPP_URL", "").strip()
TG_API = os.environ.get("TG_API", "https://api.telegram.org").rstrip("/")
PORT = os.environ.get("PORT", "").strip()

# ===== পেমেন্ট প্রুফ কনফিগারেশন =====
PROOF_CHANNEL_ID = os.environ.get("PROOF_CHANNEL_ID", "@Payment_Prof6").strip()
PROOF_INTERVAL = int(os.environ.get("PROOF_INTERVAL", 60))  # ৬০ সেকেন্ড = ১ মিনিট

VIDEO_CHECK_EVERY = int(os.environ.get('VIDEO_CHECK_EVERY', 20))
CLEAN_EVERY = int(os.environ.get('CLEAN_EVERY', 60))
START_VIDEO_TTL = 10
HEARTBEAT_EVERY = 30
SEND_BATCH = 25


def log(*a):
    print(time.strftime("[%H:%M:%S]"), *a, flush=True)


# ===================== HTTP helpers =====================
def _request(url, data=None, method=None, timeout=35):
    body = json.dumps(data).encode("utf-8") if data is not None else None
    req = urllib.request.Request(url, data=body, method=method,
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read().decode("utf-8") or "null"
        return json.loads(raw)


def tg(method, payload=None, timeout=35):
    try:
        return _request(f"{TG_API}/bot{BOT_TOKEN}/{method}", payload or {}, "POST", timeout)
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read().decode("utf-8"))
        except Exception:
            return {"ok": False, "error_code": e.code, "description": str(e)}
    except Exception as e:
        return {"ok": False, "error_code": 0, "description": str(e)}


def db_url(path, extra=""):
    q = []
    if DB_SECRET:
        q.append("auth=" + urllib.parse.quote(DB_SECRET))
    if extra:
        q.append(extra)
    return f"{DB_URL}/{path.strip('/')}.json" + ("?" + "&".join(q) if q else "")


def db_get(path, extra=""):
    try:
        return _request(db_url(path, extra), method="GET")
    except Exception as e:
        log("db_get error", path, e)
        return None


def db_put(path, value):
    try:
        return _request(db_url(path), value, "PUT")
    except Exception as e:
        log("db_put error", path, e)


def db_patch(path, value):
    try:
        return _request(db_url(path), value, "PATCH")
    except Exception as e:
        log("db_patch error", path, e)


def db_delete(path):
    try:
        return _request(db_url(path), method="DELETE")
    except Exception as e:
        log("db_delete error", path, e)


# ===================== Settings / links =====================
def get_settings():
    return db_get("settings") or {}


def clean_id(vid):
    vid = str(vid)
    return vid[1:] if vid.startswith("-") else vid


def has_app_path(link):
    parts = link.replace("https://", "").replace("http://", "").strip("/").split("/")
    return len(parts) >= 3 and parts[0].lower() in ("t.me", "telegram.me")


def video_link(vid, settings=None):
    settings = settings or get_settings()
    base = (settings.get("bot_app_link") or "").strip().rstrip("/")
    cid = clean_id(vid)
    if not base:
        return ""
    if has_app_path(base.split("?")[0]):
        return f"{base}?startapp=video_{cid}"
    return f"{base}?start=video_{cid}"


_me = {}


def direct_link(vid, settings):
    base = (settings.get("bot_app_link") or "").strip().rstrip("/").split("?")[0]
    if base and has_app_path(base):
        return f"{base}?startapp=video_{clean_id(vid)}"
    if not _me:
        _me.update(tg("getMe").get("result") or {})
    if _me.get("has_main_web_app"):
        return f"https://t.me/{_me.get('username')}?startapp=video_{clean_id(vid)}"
    return ""


def share_link(vid, settings):
    link = direct_link(vid, settings)
    if link:
        return link
    return f"https://t.me/{_me.get('username')}?start=video_{clean_id(vid)}"


def open_button_for_video(vid, settings, private=False):
    link = direct_link(vid, settings)
    if not link and private and WEBAPP_URL:
        sep = "&" if "?" in WEBAPP_URL else "?"
        return {"text": "🎥 Watch Full Video", "web_app": {"url": f"{WEBAPP_URL}{sep}video={clean_id(vid)}"}}
    return {"text": "🎥 Watch Full Video", "url": link or share_link(vid, settings)}


def open_button_app(settings):
    base = (settings.get("bot_app_link") or "").strip().rstrip("/")
    if base and has_app_path(base):
        return {"text": "▶️ Open App", "url": base}
    if WEBAPP_URL:
        return {"text": "▶️ Open App", "web_app": {"url": WEBAPP_URL}}
    return None


# ===================== Users =====================
def upsert_user(u, started=True):
    uid = str(u.get("id"))
    if not uid or uid == "None":
        return
    name = " ".join(x for x in [u.get("first_name"), u.get("last_name")] if x) or "User"
    rec = {"id": uid, "name": name, "username": u.get("username") or "",
           "last_seen": int(time.time() * 1000), "blocked": False}
    if started:
        rec["started"] = True
    db_patch(f"bot_users/{uid}", rec)
    if db_get(f"bot_users/{uid}/first_seen") is None:
        db_put(f"bot_users/{uid}/first_seen", int(time.time() * 1000))


def mark_blocked(uid, blocked=True):
    db_patch(f"bot_users/{uid}", {"blocked": blocked})


# ===================== /start & updates =====================
def delete_later(chat_id, message_id, seconds):
    key = f"start_{chat_id}_{message_id}"
    db_put(f"inbox_queue/{key}", {"delete_at": int(time.time() * 1000) + seconds * 1000,
                                  "sent": {str(chat_id): message_id}})

    def run():
        res = tg("deleteMessage", {"chat_id": chat_id, "message_id": message_id})
        if res.get("ok"):
            db_delete(f"inbox_queue/{key}")

    t = threading.Timer(seconds, run)
    t.daemon = True
    t.start()


def handle_start(msg):
    chat_id = msg["chat"]["id"]
    user = msg.get("from") or {}
    upsert_user(user)
    settings = get_settings()
    text = (msg.get("text") or "").strip()
    param = text.split(" ", 1)[1].strip() if " " in text else ""

    vid = None
    if param.startswith("video_"):
        vid = param[len("video_"):]
    elif param.startswith("file_"):
        vid = param[len("file_"):]
    if vid:
        videos = db_get("videos") or {}
        key = next((k for k in (vid, "-" + vid) if k in videos), None)
        if key:
            v = videos[key]
            btn = open_button_for_video(key, settings, private=True)
            rows = [[btn]] if btn else []
            sent = tg("sendPhoto", {
                "chat_id": chat_id,
                "photo": v.get("image_url", ""),
                "caption": f"🎬 <b>{html.escape(v.get('name', ''))}</b>\n\n🎥 <a href=\"{share_link(key, settings)}\">Watch Full Video</a>",
                "parse_mode": "HTML",
                "reply_markup": {"inline_keyboard": rows} if rows else None,
            })
            if not sent.get("ok"):
                sent = tg("sendMessage", {
                    "chat_id": chat_id,
                    "text": f"🎬 <b>{html.escape(v.get('name', ''))}</b>\n\nভিডিওটি দেখতে নিচের বাটনে চাপুন 👇",
                    "parse_mode": "HTML",
                    "reply_markup": {"inline_keyboard": rows} if rows else None,
                })
            if sent.get("ok"):
                delete_later(chat_id, sent["result"]["message_id"], START_VIDEO_TTL)
            return

    brand = settings.get("welcome_brand") or "VIP VIRAL VIDEOS"
    body = settings.get("welcome_text") or "স্বাগতম! নতুন নতুন ভাইরাল ভিডিও দেখতে নিচের বাটনে চাপুন 👇"
    rows = []
    b = open_button_app(settings)
    if b:
        rows.append([b])
    ch = (settings.get("channel_link") or "").strip()
    if ch.startswith("http"):
        rows.append([{"text": "📢 Main Channel", "url": ch}])
    tg("sendMessage", {
        "chat_id": chat_id,
        "text": f"👋 <b>{html.escape(brand)}</b>\n\n{html.escape(body)}",
        "parse_mode": "HTML",
        "reply_markup": {"inline_keyboard": rows} if rows else None,
    })


def handle_inline(q):
    m = re.match(r"^video_(.+)$", (q.get("query") or "").strip())
    results = []
    if m:
        videos = db_get("videos") or {}
        key = next((k for k in (m.group(1), "-" + m.group(1)) if k in videos), None)
        if key:
            v = videos[key]
            settings = get_settings()
            link = share_link(key, settings)
            name = v.get("name", "") or "Video"
            markup = {"inline_keyboard": [[{"text": "🎥 Watch Full Video", "url": link}]]}
            image = v.get("image_url", "")
            if image.startswith("http"):
                results = [{"type": "photo", "id": clean_id(key)[:60], "photo_url": image,
                            "thumbnail_url": image, "caption": name, "reply_markup": markup}]
            else:
                results = [{"type": "article", "id": clean_id(key)[:60], "title": name,
                            "input_message_content": {"message_text": name}, "reply_markup": markup}]
    res = tg("answerInlineQuery", {"inline_query_id": q["id"], "results": results, "cache_time": 30})
    if not res.get("ok"):
        log("inline ত্রুটি:", res.get("description"))


def handle_update(up):
    try:
        if "inline_query" in up:
            handle_inline(up["inline_query"])
        elif "message" in up:
            m = up["message"]
            if m.get("chat", {}).get("type") == "private":
                text = (m.get("text") or "")
                if text.startswith("/start"):
                    handle_start(m)
                else:
                    upsert_user(m.get("from") or {}, started=True)
        elif "my_chat_member" in up:
            c = up["my_chat_member"]
            if c.get("chat", {}).get("type") == "private":
                status = c.get("new_chat_member", {}).get("status")
                uid = c["chat"]["id"]
                if status in ("kicked", "left"):
                    mark_blocked(uid, True)
                elif status == "member":
                    mark_blocked(uid, False)
    except Exception:
        traceback.print_exc()


def polling_loop():
    offset = 0
    log("polling শুরু")
    while True:
        res = tg("getUpdates", {"offset": offset, "timeout": 25,
                                "allowed_updates": ["message", "my_chat_member", "inline_query"]}, timeout=40)
        if not res.get("ok"):
            if res.get("error_code") == 409:
                log("❌ 409: একই টোকেনে আরেকটা বট/স্ক্রিপ্ট চলছে। পুরনো bot.py বন্ধ করুন।")
            else:
                log("getUpdates error:", res.get("description"))
            time.sleep(5)
            continue
        for up in res.get("result", []):
            offset = up["update_id"] + 1
            handle_update(up)


# ===================== নতুন ভিডিও → সবার ইনবক্সে =====================
def resolve_buttons(cfg, vid, settings):
    link = video_link(vid, settings)
    rows = []
    for b in (cfg.get("buttons") or []):
        text, url = (b.get("text") or "").strip(), (b.get("url") or "").strip()
        if not text or not url:
            continue
        if url in ("{VIDEO_LINK}", link):
            btn = open_button_for_video(vid, settings)
            rows.append([{**btn, "text": text}])
            continue
        url = url.replace("{VIDEO_LINK}", link).replace("{ID}", clean_id(vid))
        if url.startswith("http://") or url.startswith("https://"):
            rows.append([{"text": text, "url": url}])
    if not rows:
        btn = open_button_for_video(vid, settings)
        if btn:
            rows.append([btn])
    return rows


DEFAULT_INBOX_TEXT = "🔥 নতুন ভিডিও আপলোড করা হয়েছে!\n\nদেখতে নিচের চ্যানেলে যান 👇"


def normalize_chat(s):
    s = str(s or "").strip()
    m = re.match(r"^(?:https?://)?(?:t\.me|telegram\.me)/([A-Za-z0-9_]{4,})/?$", s)
    if m:
        return "@" + m.group(1)
    return s if re.match(r"^(-\d+|@[A-Za-z0-9_]{4,})$", s) else ""


def channel_list(cfg):
    out = []
    for c in (cfg.get("channels") or []):
        chat = normalize_chat(c)
        if chat and chat not in out:
            out.append(chat)
    return out


def inbox_link(cfg, settings):
    link = (cfg.get("inbox_channel_link") or settings.get("channel_link") or "").strip()
    if link.startswith("@"):
        link = "https://t.me/" + link[1:]
    elif link.startswith("t.me/"):
        link = "https://" + link
    return link if link.startswith("http") else ""


def deliver(chat_id, text, markup, photo=None):
    res = {}
    for _ in range(3):
        if photo is None:
            res = tg("sendMessage", {"chat_id": chat_id, "text": text, "parse_mode": "HTML",
                                     "reply_markup": markup})
        else:
            res = tg("sendPhoto", {"chat_id": chat_id, "photo": photo, "caption": text,
                                   "parse_mode": "HTML", "has_spoiler": True, "reply_markup": markup})
            d = (res.get("description") or "").lower()
            if not res.get("ok") and any(x in d for x in ("wrong type", "failed to get", "wrong file", "photo_")):
                res = tg("sendMessage", {"chat_id": chat_id, "text": text, "parse_mode": "HTML",
                                         "reply_markup": markup})
        if res.get("ok"):
            return True, res["result"]["message_id"], 0
        if res.get("error_code") != 429:
            return False, res.get("description"), res.get("error_code")
        time.sleep(int((res.get("parameters") or {}).get("retry_after", 2)) + 1)
    return False, "rate limit", 429


def send_channel_post(chat_id, vid, video, cfg, settings):
    caption = html.escape(video.get("name", ""))
    if cfg.get("caption_extra"):
        caption += "\n\n" + html.escape(cfg["caption_extra"])
    rows = resolve_buttons(cfg, vid, settings)
    caption += f'\n\n🎥 <a href="{html.escape(share_link(vid, settings))}">Watch Full Video</a>'
    return deliver(chat_id, caption, {"inline_keyboard": rows} if rows else None,
                   video.get("image_url", ""))


def send_inbox_notice(uid, cfg, settings):
    text = html.escape(cfg.get("inbox_text") or DEFAULT_INBOX_TEXT)
    link = inbox_link(cfg, settings)
    label = cfg.get("inbox_button_text") or "📢 চ্যানেলে দেখুন"
    markup = {"inline_keyboard": [[{"text": label, "url": link}]]} if link else None
    good, info, code = deliver(uid, text, markup)
    if not good:
        d = str(info or "").lower()
        if code == 403 or "chat not found" in d or "deactivated" in d:
            mark_blocked(uid, True)
    return good, info


def queue_delete(key, hours, title):
    db_patch(f"inbox_queue/{key}", {"delete_at": int(time.time() * 1000) + hours * 3600 * 1000,
                                    "title": title})


def post_to_channels(vid, video, cfg, settings, channels):
    hours = min(47, max(0, int(cfg.get("channel_delete_hours") or 0)))
    if hours:
        queue_delete(f"{vid}_ch", hours, video.get("name", ""))
    ok = 0
    for chat in channels:
        good, info, _ = send_channel_post(chat, vid, video, cfg, settings)
        if good:
            ok += 1
            if hours:
                db_patch(f"inbox_queue/{vid}_ch/sent", {chat: info})
        else:
            log(f"❌ চ্যানেল {chat}: {info}")
        time.sleep(0.1)
    log(f"📢 চ্যানেলে পোস্ট: {ok}/{len(channels)}")


def broadcast_video(vid, video):
    cfg = db_get("notify_config") or {}
    channels = channel_list(cfg)
    inbox_on = bool(cfg.get("enabled"))
    if not channels and not inbox_on:
        log("চ্যানেল নেই ও ইনবক্স নোটিফিকেশন বন্ধ, স্কিপ:", vid)
        return
    settings = get_settings()
    if channels:
        post_to_channels(vid, video, cfg, settings, channels)
    if not inbox_on:
        return
    if not inbox_link(cfg, settings):
        log("⚠️ চ্যানেল লিংক সেট করা নেই, নোটিশ বাটন ছাড়া যাবে")
    users = db_get("bot_users") or {}
    uids = [u for u, r in users.items() if not (isinstance(r, dict) and r.get("blocked") is True)]
    hours = min(47, max(1, int(cfg.get("delete_hours") or 12)))
    log(f"📨 {vid} → {len(uids)} জনকে নোটিশ পাঠানো শুরু ({hours} ঘন্টা পর ডিলিট)")
    queue_delete(vid, hours, video.get("name", ""))
    ok = fail = 0
    errs = {}
    with ThreadPoolExecutor(max_workers=SEND_BATCH) as ex:
        for i in range(0, len(uids), SEND_BATCH):
            chunk = uids[i:i + SEND_BATCH]
            t0 = time.time()
            results = list(ex.map(lambda u: send_inbox_notice(u, cfg, settings), chunk))
            sent = {}
            for u, (good, info) in zip(chunk, results):
                if good:
                    ok += 1
                    sent[u] = info
                else:
                    fail += 1
                    k = str(info)[:70]
                    errs[k] = errs.get(k, 0) + 1
            if sent:
                db_patch(f"inbox_queue/{vid}/sent", sent)
            time.sleep(max(0, 1.05 - (time.time() - t0)))
    log(f"✅ শেষ: সফল {ok}, ব্যর্থ {fail}", errs or "")


def new_push_key():
    chars = "-0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ_abcdefghijklmnopqrstuvwxyz"
    now, stamp = int(time.time() * 1000), ""
    for _ in range(8):
        stamp = chars[now % 64] + stamp
        now //= 64
    return stamp + "".join(chars[x % 64] for x in os.urandom(12))


def scheduler():
    log("শিডিউলার চালু")
    while True:
        try:
            now = int(time.time() * 1000)
            items = db_get("scheduled_videos") or {}
            for sid, v in sorted(items.items(), key=lambda x: x[1].get("publish_at", 0)):
                if not v.get("publish_at") or v["publish_at"] > now:
                    continue
                video = dict(v, created_at=int(time.time() * 1000))
                video.pop("publish_at")
                if db_patch("", {f"videos/{new_push_key()}": video,
                                 f"scheduled_videos/{sid}": None}) is not None:
                    log("⏰ শিডিউল ভিডিও পোস্ট:", video.get("name"))
        except Exception:
            traceback.print_exc()
        time.sleep(30)


def video_watcher():
    log("ভিডিও ওয়াচার চালু")
    if db_get("bot_state/initialized") is None:
        keys = (db_get("videos", "shallow=true") or {}).keys()
        db_patch("bot_state/notified", {k: True for k in keys})
        db_put("bot_state/initialized", True)
        log(f"প্রথম রান: {len(list(keys))} টি পুরনো ভিডিও স্কিপ")
    while True:
        try:
            keys = list((db_get("videos", "shallow=true") or {}).keys())
            done = db_get("bot_state/notified", "shallow=true") or {}
            for k in keys:
                if k in done:
                    continue
                db_put(f"bot_state/notified/{k}", True)
                v = db_get(f"videos/{k}")
                if v and v.get("image_url"):
                    broadcast_video(k, v)
        except Exception:
            traceback.print_exc()
        time.sleep(VIDEO_CHECK_EVERY)


# ===================== মেয়াদ শেষ মেসেজ ডিলিট =====================
def cleaner():
    log("ক্লিনার চালু")
    while True:
        try:
            q = db_get("inbox_queue") or {}
            now = int(time.time() * 1000)
            for vid, e in q.items():
                if not isinstance(e, dict) or (e.get("delete_at") or 0) > now:
                    continue
                items = list((e.get("sent") or {}).items())
                for i in range(0, len(items), SEND_BATCH):
                    t0 = time.time()
                    for uid, mid in items[i:i + SEND_BATCH]:
                        tg("deleteMessage", {"chat_id": uid, "message_id": mid})
                    time.sleep(max(0, 1.05 - (time.time() - t0)))
                db_delete(f"inbox_queue/{vid}")
                log(f"🗑️ {vid}: {len(items)} টি মেসেজ ডিলিট হয়েছে")
        except Exception:
            traceback.print_exc()
        time.sleep(CLEAN_EVERY)


# ===================== পেমেন্ট Approve → ক্রেতার ইনবক্সে ভিডিও লিংক =====================
BUY_LINK_TTL = 3600   # ১ ঘন্টা পর মেসেজ ডিলিট
_retry_at = {}


def send_purchase(uid, vid):
    v = db_get(f"videos/{vid}") or {}
    link = str(v.get("download_link") or "").strip()
    if not link.startswith("http"):
        log(f"❌ ভিডিও {vid}: সঠিক লিংক নেই")
        return False
    rows = [[{"text": "🎥 ভিডিও দেখুন", "url": link}]]
    channel = SALES_CHANNEL_LINK
    if not channel and SALES_CHANNEL_ID.startswith("@"):
        channel = "https://t.me/" + SALES_CHANNEL_ID[1:]
    if channel.startswith("http"):
        rows.append([{"text": "📢 অর্ডার চ্যানেল", "url": channel}])
    res = tg("sendMessage", {
        "chat_id": uid,
        "text": f"✅ <b>পেমেন্ট Approve হয়েছে!</b>\n\n🎬 {html.escape(v.get('name', ''))}\n\n"
                "⏳ এই মেসেজটি ১ ঘন্টা পর ডিলিট হয়ে যাবে।",
        "parse_mode": "HTML",
        "protect_content": True,
        "reply_markup": {"inline_keyboard": rows},
    })
    if not res.get("ok"):
        log(f"❌ {uid} কে লিংক পাঠানো যায়নি: {res.get('description')}")
        return False
    mid = res["result"]["message_id"]
    db_put(f"inbox_queue/buy_{uid}_{vid}",
           {"delete_at": int(time.time() * 1000) + BUY_LINK_TTL * 1000, "sent": {str(uid): mid}})
    return True


def check_purchases():
    # _request ব্যবহার করা হয়েছে যাতে ডাটাবেস ত্রুটিকে "খালি" ধরে না নেয়
    owned = _request(db_url("owned"), method="GET") or {}
    if not _request(db_url("bot_state/delivered_init"), method="GET"):
        old = {f"{u}/{v}": True for u, vs in owned.items() for v in vs}
        if old:
            _request(db_url("bot_state/delivered"), old, "PATCH")
        _request(db_url("bot_state/delivered_init"), True, "PUT")
        return
    done = _request(db_url("bot_state/delivered"), method="GET") or {}
    for uid, vids in owned.items():
        for vid in vids:
            key = f"{uid}/{vid}"
            if vid in (done.get(uid) or {}) or _retry_at.get(key, 0) > time.time():
                continue
            if send_purchase(uid, vid):
                db_put(f"bot_state/delivered/{key}", True)
            else:
                _retry_at[key] = time.time() + 300


# ===================== SMS মিলিয়ে অটো Approve =====================
SMS_KEY = os.getenv("SMS_KEY", "").strip()   # Rules-এ দেওয়া গোপন নাম
MONEY = r"([\d,]+(?:\.\d+)?)"


def parse_sms(sender_id, text):
    """টাকা পাওয়ার SMS হলে (পরিমাণ, প্রেরক, TrxID) দেয়, নাহলে None।"""
    who = str(sender_id or "").strip().lower()
    if who == "bkash":
        m = re.match(r"\s*You have received Tk\s*" + MONEY + r" from (01\d{9})\b", text)
        t = re.search(r"\bTrxID\s+([A-Z0-9]{6,})", text)
    elif who == "nagad":
        m = re.match(r"\s*Money Received\.\s*Amount:\s*Tk\s*" + MONEY + r"\s*Sender:\s*(01\d{9})\b", text)
        t = re.search(r"\bTxnID:\s*([A-Z0-9]{6,})", text)
    else:
        return None
    if not (m and t):
        return None
    return float(m.group(1).replace(",", "")), m.group(2), t.group(1)


def auto_approve():
    if not SMS_KEY:
        return
    reqs = _request(db_url("purchase_requests"), method="GET") or {}
    if not reqs:
        return
    inbox = _request(db_url(f"sms_inbox/{SMS_KEY}"), method="GET") or {}
    payments = {}
    for sms_id, sms in inbox.items():
        parsed = parse_sms(sms.get("from"), str(sms.get("text", "")))
        if parsed:
            # একই TrxID-র কোনো কপি আগে ব্যবহার হলে পুরো TrxID বাতিল
            item = payments.setdefault(parsed[2], (sms_id, parsed, bool(sms.get("used"))))
            if sms.get("used"):
                payments[parsed[2]] = (item[0], item[1], True)
    for key, r in reqs.items():
        trx = str(r.get("trx", "")).upper()
        if trx not in payments:
            continue
        sms_id, (amount, sender, _), used = payments[trx]
        price = float((db_get(f"videos/{r.get('videoId')}") or {}).get("price") or 0)
        phone = re.sub(r"\D", "", str(r.get("sender", "")))[-11:]
        if used or price <= 0 or amount < price or phone != sender:
            continue
        if _request(db_url(f"used_trx/{trx}"), method="GET"):
            continue
        # আগে SMS-টা ব্যবহৃত চিহ্নিত করা (এই জায়গা বাইরের কেউ পড়তে/বদলাতে পারে না)
        _request(db_url(f"sms_inbox/{SMS_KEY}/{sms_id}/used"), key, "PUT")
        payments[trx] = (sms_id, payments[trx][1], True)
        _request(db_url(f"owned/{r['uid']}/{r['videoId']}"), True, "PUT")
        video = db_get(f"videos/{r['videoId']}") or {}
        _request(db_url(f"used_trx/{trx}"), {
            "key": key, "uid": str(r["uid"]), "videoId": r["videoId"], "title": video.get("name", ""),
            "method": r.get("method", ""), "sender": sender, "amount": amount,
            "t": int(time.time() * 1000)}, "PUT")
        _request(db_url(f"purchase_requests/{key}"), method="DELETE")
        log(f"✅ অটো Approve: {key} ({trx})")


# ===================== বিক্রি: ডুপ্লিকেট TrxID রিজেক্ট + চ্যানেলে বিস্তারিত =====================
SALES_CHANNEL_ID = os.environ.get("SALES_CHANNEL_ID", "@VIP_VIRAL_VIDEO_ORDERS").strip()
SALES_CHANNEL_LINK = os.environ.get("SALES_CHANNEL_LINK", "").strip()


def clean_trx(trx):
    return re.sub(r"[^A-Z0-9]", "", str(trx or "").upper())


def mask_number(number):
    n = re.sub(r"\D", "", str(number or ""))[-11:]
    return f"{n[:5]}xxx{n[-3:]}" if len(n) == 11 else "xxx"


def reject_duplicates():
    """আগে ব্যবহৃত বা অন্য রিকোয়েস্টে থাকা TrxID আবার দিলে রিজেক্ট।"""
    reqs = _request(db_url("purchase_requests"), method="GET") or {}
    if not reqs:
        return
    used = _request(db_url("used_trx"), method="GET") or {}
    seen = set()
    for key, r in sorted(reqs.items(), key=lambda x: (x[1].get("t") or 0, x[0])):
        trx = clean_trx(r.get("trx"))
        if not trx:
            continue
        if trx not in used and trx not in seen:
            seen.add(trx)
            continue
        old = used.get(trx)
        owner = old.get("key") if isinstance(old, dict) else old
        _request(db_url(f"purchase_requests/{key}"), method="DELETE")
        if owner == key:  # আগেই Approve হয়েছে, শুধু বাকি থাকা রিকোয়েস্ট মোছা
            continue
        tg("sendMessage", {
            "chat_id": r.get("uid"),
            "text": f"❌ পেমেন্ট রিজেক্ট হয়েছে।\n\nTransaction ID {trx} আগে ব্যবহার করা হয়েছে।",
        })
        log(f"⛔ ডুপ্লিকেট TrxID রিজেক্ট: {key} ({trx})")


def sale_text(trx, s):
    name = db_get(f"bot_users/{s.get('uid')}/name") or "User"
    when = time.strftime("%d-%m-%Y, %I:%M %p", time.gmtime(int(s.get("t") or 0) / 1000 + 6 * 3600))
    return ("🛒 <b>নতুন ভিডিও বিক্রি</b>\n"
            "━━━━━━━━━━━━━━━━━━\n"
            f"👤 <b>নাম:</b> {html.escape(str(name))}\n"
            f"📱 <b>নাম্বার:</b> {mask_number(s.get('sender'))}\n"
            f"💳 <b>মেথড:</b> {html.escape(str(s.get('method') or ''))}\n"
            f"🧾 <b>Transaction ID:</b> <code>{html.escape(trx)}</code>\n"
            f"💰 <b>টাকা:</b> ৳{float(s.get('amount') or 0):g}\n"
            f"🎬 <b>ভিডিও:</b> {html.escape(str(s.get('title') or ''))}\n"
            f"🕒 <b>সময়:</b> {when}")


def post_sales():
    if not SALES_CHANNEL_ID:
        return
    used = _request(db_url("used_trx", "shallow=true"), method="GET") or {}
    posted = _request(db_url("bot_state/sales_posted", "shallow=true"), method="GET") or {}
    for trx in used:
        if trx in posted or _retry_at.get("sale/" + trx, 0) > time.time():
            continue
        try:
            path = urllib.parse.quote(trx)
            s = _request(db_url(f"used_trx/{path}"), method="GET")
            if isinstance(s, dict):
                res = tg("sendMessage", {"chat_id": SALES_CHANNEL_ID, "text": sale_text(trx, s),
                                         "parse_mode": "HTML", "reply_markup": {"inline_keyboard": [[
                    {"text": "📂 ALL VIDEO", "url": "https://t.me/+897AG2d4kOY4M2I1"}]]}})
                if not res.get("ok"):
                    log("❌ বিক্রির তথ্য চ্যানেলে যায়নি:", res.get("description"))
                    _retry_at["sale/" + trx] = time.time() + 300
                    continue
            # পুরনো (শুধু লেখা) রেকর্ড পোস্ট হয় না, শুধু চিহ্নিত হয়
            _request(db_url(f"bot_state/sales_posted/{path}"), True, "PUT")
        except Exception:
            traceback.print_exc()
            _retry_at["sale/" + trx] = time.time() + 300


def purchase_watcher():
    log("পারচেজ ওয়াচার চালু")
    if not SALES_CHANNEL_ID:
        log("⚠️ SALES_CHANNEL_ID সেট করা নেই, বিক্রির তথ্য চ্যানেলে যাবে না")
    while True:
        for job in (reject_duplicates, auto_approve, check_purchases, post_sales):
            try:
                job()
            except Exception:
                traceback.print_exc()
        time.sleep(3)


def heartbeat():
    while True:
        db_put("bot_state/heartbeat", int(time.time() * 1000))
        time.sleep(HEARTBEAT_EVERY)


# ===================== অটো উইথড্র প্রুফ সিস্টেম (র‍্যান্ডম) =====================
NAMES_LIST = [
    "Washim", "Md Masum", "Rakib Hasan", "Sumon Ahmed",
    "Tanvir Islam", "Sabbir Hossain", "Nayeem Khan", "Arif Chowdhury",
    "Mehedi Hasan", "Shakil Ahmed", "Rasel Mahmud", "Jahidul Islam"
]

METHODS_LIST = ["Nagad", "bKash", "Rocket"]

TASKS_LIST = [
    "FB Cookie: 98", "FB Cookie: 99", "TikTok Task: 50",
    "YouTube Like: 80", "App Install: 120", "Ad Watch: 60"
]

AMOUNTS_LIST = ["50.0", "100.0", "150.0", "200.0", "250.0", "300.0"]

WORK_BUTTON_URL = "https://t.me/Gem_Match_Questl_bot"


def get_random_proof_data():
    prefix = random.choice(["013", "014", "015", "016", "017", "018", "019"])
    suffix = f"{random.randint(10, 99)}"
    number = f"{prefix}***{suffix}"

    return {
        "name": random.choice(NAMES_LIST),
        "amount": random.choice(AMOUNTS_LIST),
        "method": random.choice(METHODS_LIST),
        "number": number,
        "task": random.choice(TASKS_LIST),
        "total_wd": random.randint(1, 1000)
    }


def generate_proof_image():
    img = Image.new('RGB', (800, 800), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)

    try:
        f_big = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 52)
        f_med = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 32)
        f_btn = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 36)
    except:
        f_big = f_med = f_btn = ImageFont.load_default()

    draw.ellipse((280, 40, 520, 280), outline=(230, 230, 230), width=12)
    draw.line((350, 160, 390, 200, 460, 120), fill=(34, 150, 34), width=18, joint="curve")

    draw.text((400, 380), "Withdraw Approved", fill=(30, 30, 30), font=f_big, anchor="mm")
    draw.text((400, 460), "User Withdraw Request Has Been", fill=(50, 50, 50), font=f_med, anchor="mm")
    draw.text((400, 510), "Successfully Approved", fill=(50, 50, 50), font=f_med, anchor="mm")

    draw.rounded_rectangle((260, 580, 540, 680), radius=12, fill=(34, 160, 34))
    draw.text((400, 630), "OK", fill=(255, 255, 255), font=f_btn, anchor="mm")

    img.save("proof.jpg", quality=95)
    return "proof.jpg"


def send_proof_to_channel():
    img_path = generate_proof_image()
    d = get_random_proof_data()

    caption = (
        f"🎉 <b>New Withdrawal Successful!</b> 🎉\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"👤 <b>Name:</b> {d['name']}\n"
        f"💰 <b>Total Amount:</b> {d['amount']} ৳\n"
        f"💳 <b>Method:</b> {d['method']}\n"
        f"📱 <b>Number:</b> {d['number']}\n\n"
        f"📊 <b>Tasks Done:</b>\n"
        f"- {d['task']}\n\n"
        f"🏆 <b>Total Withdrawals:</b> {d['total_wd']} times\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"🔥 <i>Keep working and earning!</i>"
    )

    markup = {
        "inline_keyboard": [
            [{"text": "Start Work", "url": WORK_BUTTON_URL}],
            [{"text": "Refer and Earn", "url": WORK_BUTTON_URL}]
        ]
    }

    url = f"{TG_API}/bot{BOT_TOKEN}/sendPhoto"
    try:
        with open(img_path, "rb") as photo:
            r = requests.post(
                url,
                data={
                    "chat_id": PROOF_CHANNEL_ID,
                    "caption": caption,
                    "parse_mode": "HTML",
                    "reply_markup": json.dumps(markup)
                },
                files={"photo": photo},
                timeout=30
            )
        log("📤 প্রুফ পাঠানো হয়েছে:", r.status_code)
    except Exception as e:
        log("❌ প্রুফ পাঠাতে সমস্যা:", e)


def proof_watcher():
    log("উইথড্র প্রুফ ওয়াচার চালু →", PROOF_CHANNEL_ID)
    time.sleep(5)
    while True:
        try:
            send_proof_to_channel()
        except Exception:
            traceback.print_exc()
        time.sleep(PROOF_INTERVAL)


# ===================== হেলথ সার্ভার =====================
class Health(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write(b"VIP VIRAL VIDEOS bot is running")

    def log_message(self, *a):
        pass


def start_health():
    if not PORT:
        return
    srv = HTTPServer(("0.0.0.0", int(PORT)), Health)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    log("health server port", PORT)


def main():
    if not BOT_TOKEN:
        print("BOT_TOKEN দিন:  BOT_TOKEN=123:ABC python3 bot.py")
        sys.exit(1)
    me = tg("getMe")
    if not me.get("ok"):
        print("❌ BOT_TOKEN ভুল:", me.get("description"))
        sys.exit(1)
    log("বট চালু: @" + me["result"].get("username", ""))
    tg("deleteWebhook", {"drop_pending_updates": False})
    start_health()
    # এখানে scheduler সহ সব থ্রেড চালু করা হলো
    for fn in (heartbeat, video_watcher, cleaner, scheduler, proof_watcher, purchase_watcher):
        threading.Thread(target=fn, daemon=True).start()
    polling_loop()


if __name__ == "__main__":
    main()
