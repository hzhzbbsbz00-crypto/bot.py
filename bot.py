# -*- coding: utf-8 -*-
"""
VIP VIRAL VIDEOS — Telegram Bot (bot.py)

কী কী করে:
  1. /start               → ইউজারকে bot_users এ সেভ করে + ওয়েলকাম মেসেজ (App বাটন + Main Channel বাটন)
  2. /start video_ID      → ওই ভিডিওর লিংক থেকে এলে সরাসরি সেই ভিডিও খোলার বাটন দেয়
                            (এই ভিডিও মেসেজ ১০ সেকেন্ড পর অটো ডিলিট হয়)
  3. নতুন ভিডিও আপলোড     → অ্যাডমিন প্যানেলে যোগ করা সব চ্যানেলে ছবি + নাম + বাটন পোস্ট,
                             আর সব ইউজারের ইনবক্সে শুধু নোটিশ + চ্যানেল বাটন (ভিডিও লিংক যায় না)
                             (চ্যানেলে পোস্ট করতে বটকে প্রতিটা চ্যানেলে অ্যাডমিন বানাতে হবে)
  4. ১২ ঘন্টা (প্যানেলের সেটিং) পর → ইনবক্স থেকে ওই মেসেজ অটো ডিলিট (অ্যাডমিন প্যানেল বন্ধ থাকলেও)
  5. বট ব্লক করলে → ইউজারকে blocked মার্ক করে, পরে আর পাঠায় না

কোনো বাইরের লাইব্রেরি লাগে না (শুধু Python 3.8+)।

চালানোর নিয়ম:
  BOT_TOKEN=123:ABC python3 bot.py

Environment variables:
  BOT_TOKEN   (বাধ্যতামূলক)  BotFather এর টোকেন
  DB_URL      Firebase RTDB URL (ডিফল্ট নিচে দেওয়া আছে)
  DB_SECRET   (ঐচ্ছিক) RTDB rules লক করা থাকলে database secret
  WEBAPP_URL  (ঐচ্ছিক) VIP_VIRAL_VIDEOS.html যেখানে হোস্ট করা, যেমন https://yoursite.com/VIP_VIRAL_VIDEOS.html
              অ্যাডমিন সেটিংসে Bot App Link এ মিনি অ্যাপের সরাসরি লিংক (t.me/BOT/APP) থাকলে এটা লাগে না
  PORT        Render/হোস্টিংয়ের জন্য (হেলথ চেক পোর্ট), থাকলে নিজে থেকে চালু হয়
"""
import os
import sys
import json
import time
import html
import re
import threading
import traceback
import urllib.request
import urllib.error
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, HTTPServer

BOT_TOKEN = os.environ.get("BOT_TOKEN", "").strip()
DB_URL = os.environ.get("DB_URL", "https://golden-reword-default-rtdb.firebaseio.com").rstrip("/")
DB_SECRET = os.environ.get("DB_SECRET", "").strip()
WEBAPP_URL = os.environ.get("WEBAPP_URL", "").strip()
TG_API = os.environ.get("TG_API", "https://api.telegram.org").rstrip("/")
PORT = os.environ.get("PORT", "").strip()

VIDEO_CHECK_EVERY = int(os.environ.get('VIDEO_CHECK_EVERY', 20))      # সেকেন্ড: নতুন ভিডিও আছে কিনা দেখা
CLEAN_EVERY = int(os.environ.get('CLEAN_EVERY', 60))            # সেকেন্ড: মেয়াদ শেষ মেসেজ ডিলিট
START_VIDEO_TTL = 10        # সেকেন্ড: /start করে পাওয়া ভিডিও মেসেজ কতক্ষণ পর ডিলিট হবে
HEARTBEAT_EVERY = 30        # সেকেন্ড: "বট অনলাইন" সিগন্যাল (অ্যাডমিন প্যানেল এটা দেখে ডুপ্লিকেট পাঠায় না)
SEND_BATCH = 25             # এক সেকেন্ডে কতজনকে পাঠানো হবে (Telegram সীমা ~30/সেকেন্ড)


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
    """Telegram Bot API কল। সবসময় dict ফেরত দেয় (ok / error_code / description)।"""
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
    # https://t.me/BOT/APP  → true,   https://t.me/BOT → false
    parts = link.replace("https://", "").replace("http://", "").strip("/").split("/")
    return len(parts) >= 3 and parts[0].lower() in ("t.me", "telegram.me")


def video_link(vid, settings=None):
    """অ্যাডমিন প্যানেলের videoDeepLink() এর সাথে হুবহু মিল।"""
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
    """এক ক্লিকে মিনি অ্যাপ খোলার url (ফরওয়ার্ড করলেও থাকে)। সম্ভব না হলে খালি।"""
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
    """সবসময় url বাটন; শুধু /start-এর উত্তরে সরাসরি লিংক না থাকলে web_app।"""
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
    """নির্দিষ্ট সময় পর মেসেজ ডিলিট। queue-তেও রাখা হয়, যাতে বট রিস্টার্ট হলেও ক্লিনার ডিলিট করে।"""
    key = f"start_{chat_id}_{message_id}"
    db_put(f"inbox_queue/{key}", {"delete_at": int(time.time() * 1000) + seconds * 1000,
                                  "sent": {str(chat_id): message_id}})

    def run():
        res = tg("deleteMessage", {"chat_id": chat_id, "message_id": message_id})
        if res.get("ok"):
            db_delete(f"inbox_queue/{key}")   # ব্যর্থ হলে queue-তে থাকে, ক্লিনার আবার চেষ্টা করবে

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

    # ---- শেয়ার করা ভিডিও লিংক থেকে এলে ----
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

    # ---- সাধারণ ওয়েলকাম ----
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
    """শেয়ার বাটন: ছবি + ক্যাপশন + ভিডিও খোলার বাটন।"""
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
    """@username, -100... আইডি বা t.me/username → chat_id। অন্য কিছু হলে খালি।"""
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
    """ইনবক্স নোটিশের চ্যানেল লিংক; আলাদা সেট না থাকলে ওয়েলকামের চ্যানেল লিংক।"""
    link = (cfg.get("inbox_channel_link") or settings.get("channel_link") or "").strip()
    if link.startswith("@"):
        link = "https://t.me/" + link[1:]
    elif link.startswith("t.me/"):
        link = "https://" + link
    return link if link.startswith("http") else ""


def deliver(chat_id, text, markup, photo=None):
    """একটা মেসেজ পাঠায় (photo থাকলে ছবিসহ)। ফেরত: (সফল?, message_id বা ত্রুটি, error_code)"""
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
    """ইনবক্সে শুধু নোটিশ + চ্যানেল বাটন। কোনো ভিডিও লিংক যায় না।"""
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
    hours = min(47, max(0, int(cfg.get("channel_delete_hours") or 0)))   # 0 = ডিলিট হবে না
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
        post_to_channels(vid, video, cfg, settings, channels)   # আগে চ্যানেল, যেন নোটিশ পেয়ে ভিডিও পায়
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


def video_watcher():
    log("ভিডিও ওয়াচার চালু")
    # প্রথমবার চালালে পুরনো সব ভিডিও 'পাঠানো হয়েছে' ধরে নেয় (পুরনোগুলো যেন আবার না যায়)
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
                db_put(f"bot_state/notified/{k}", True)      # আগে মার্ক, যেন দুইবার না যায়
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


def heartbeat():
    while True:
        db_put("bot_state/heartbeat", int(time.time() * 1000))
        time.sleep(HEARTBEAT_EVERY)


# ===================== হেলথ সার্ভার (Render ইত্যাদির জন্য) =====================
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
    for fn in (heartbeat, video_watcher, cleaner):
        threading.Thread(target=fn, daemon=True).start()
    polling_loop()


if __name__ == "__main__":
    main()
