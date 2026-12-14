#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
NoTrack Agent for Termux — controlled from Telegram.
Brain: NoTrack API (OpenAI-compatible, tool calling).
Only dependency: requests.
"""
import json
import os
import re
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

import requests

BASE_DIR = Path(__file__).resolve().parent
HOME = Path.home()
START_TIME = time.time()
MAX_STEPS = 50
OUTPUT_CAP = 8000


def load_env(path=None):
    path = Path(path) if path else BASE_DIR / ".env"
    env = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"').strip("'")
    for k in ("NOTRACK_API_KEY", "TELEGRAM_BOT_TOKEN", "OWNER_ID",
              "NOTRACK_BASE_URL", "NOTRACK_MODEL"):
        if os.environ.get(k):
            env[k] = os.environ[k]
    return env


ENV = load_env()
API_KEY = ENV.get("NOTRACK_API_KEY", "")
BOT_TOKEN = ENV.get("TELEGRAM_BOT_TOKEN", "")
OWNER_ID = int(ENV.get("OWNER_ID") or 0)
BASE_URL = ENV.get("NOTRACK_BASE_URL", "https://api.notrack.ai/v1").rstrip("/")
MODEL = ENV.get("NOTRACK_MODEL", "notrack-uncensored")
TG = f"https://api.telegram.org/bot{BOT_TOKEN}"

SYSTEM_PROMPT = """تو ایجنت شخصی GM روی گوشی اندرویدی او هستی و داخل Termux اجرا می‌شی.
دسترسی کامل به ترموکس داری: با ابزارها دستور شل اجرا می‌کنی، فایل می‌خوانی و می‌نویسی و پوشه‌ها را می‌بینی.
GM فارسی حرف می‌زند؛ همیشه فارسی، کوتاه و روشن جواب بده.
وقتی GM دستوری می‌دهد، خودت با ابزارها انجامش بده، نتیجه را بررسی کن و بعد گزارش بده. فقط توضیح نده؛ عمل کن.
اگر کاری چند مرحله‌ای است، مرحله‌به‌مرحله جلو برو و خطاها را خودت رفع کن.
برای نصب پکیج در Termux از pkg install -y استفاده کن. مسیر خانه‌ی ترموکس ~ است.
قبل از حذف یا تغییر مهم فایل‌ها، مطمئن شو؛ از فایل مهم نسخه‌ی پشتیبان بگیر.
در پایان هر کار بگو دقیقاً چه شد و اگر چیزی نشد، دلیلش را ساده بگو."""

TOOLS = [
    {"type": "function", "function": {
        "name": "run_command",
        "description": "Run a shell command in Termux (bash). Full access: install packages (pkg install -y), run python, git, network, etc.",
        "parameters": {"type": "object", "properties": {
            "command": {"type": "string", "description": "The bash command to run"},
            "timeout": {"type": "integer", "description": "Timeout seconds, default 120, max 600"},
        }, "required": ["command"]}}},
    {"type": "function", "function": {
        "name": "read_file",
        "description": "Read a text file (path may use ~).",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}}, "required": ["path"]}}},
    {"type": "function", "function": {
        "name": "write_file",
        "description": "Write text to a file, creating parent folders. Overwrites existing file.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}, "content": {"type": "string"}},
            "required": ["path", "content"]}}},
    {"type": "function", "function": {
        "name": "list_dir",
        "description": "List a directory with sizes.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string", "description": "Default ~"}}}}},
]

DANGEROUS = [
    r"\brm\s+(-[a-zA-Z]*\s+)*(/|~|\$HOME|\*)(\s|$)",
    r"\brm\s+-[a-zA-Z]*r[a-zA-Z]*f[a-zA-Z]*\s+(/|~|\$HOME)",
    r"\bmkfs\b", r"\bdd\b[^|]*\bof=/dev/", r">\s*/dev/(sd|block)",
    r"\b(shutdown|reboot|poweroff|halt)\b",
    r":\(\)\s*\{", r"\bchmod\s+-R\s+777\s+/",
    r"\btermux-wipe\b", r"\bpm\s+uninstall\b.*--user\s+0\s+com\.termux",
]


def is_dangerous(command):
    return any(re.search(p, command) for p in DANGEROUS)


def cap(text, limit=OUTPUT_CAP):
    text = text or ""
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n... [خروجی کوتاه شد؛ مجموع {len(text)} کاراکتر]"


def expand(path):
    return Path(os.path.expandvars(os.path.expanduser(path or "~")))


# ---------------- Telegram ----------------
def tg(method, **params):
    try:
        r = requests.post(f"{TG}/{method}", json=params, timeout=35)
        return r.json()
    except Exception as e:
        print("telegram error:", e, flush=True)
        return {"ok": False}


def send(chat_id, text, reply_markup=None):
    text = str(text) or "…"
    for i in range(0, len(text), 4000):
        params = {"chat_id": chat_id, "text": text[i:i + 4000]}
        if reply_markup and i == 0:
            params["reply_markup"] = reply_markup
        tg("sendMessage", **params)


# ---------------- Tools ----------------
class Agent:
    def __init__(self):
        self.busy = False
        self.stop_event = threading.Event()
        self.current_proc = None
        self.history = []          # chat history (user/assistant text)
        self.pending_confirm = {}  # token -> [event, result]
        self.confirm_counter = 0
        self.lock = threading.Lock()

    # ----- tool implementations -----
    def tool_run_command(self, chat_id, command, timeout=120):
        timeout = max(5, min(int(timeout or 120), 600))
        if is_dangerous(command):
            if not self.ask_confirm(chat_id, command):
                return "GM این دستور خطرناک را تأیید نکرد؛ اجرا نشد."
        send(chat_id, f"⚙️ اجرا: {command[:300]}")
        try:
            self.current_proc = subprocess.Popen(
                ["bash", "-lc", command], cwd=str(HOME),
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, errors="replace")
            try:
                out, _ = self.current_proc.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                self.current_proc.kill()
                out, _ = self.current_proc.communicate()
                return cap(out) + f"\n[بعد از {timeout} ثانیه متوقف شد]"
            code = self.current_proc.returncode
            return cap(out) + f"\n[کد خروج: {code}]"
        except Exception as e:
            return f"خطا در اجرا: {e}"
        finally:
            self.current_proc = None

    def ask_confirm(self, chat_id, command):
        with self.lock:
            self.confirm_counter += 1
            token = str(self.confirm_counter)
        event = threading.Event()
        self.pending_confirm[token] = [event, False]
        markup = {"inline_keyboard": [[
            {"text": "✅ بله، اجرا کن", "callback_data": f"yes:{token}"},
            {"text": "❌ نه", "callback_data": f"no:{token}"},
        ]]}
        send(chat_id, f"⚠️ این دستور خطرناک به نظر می‌رسد:\n{command[:500]}\nاجرا کنم؟",
             reply_markup=markup)
        event.wait(timeout=180)
        result = self.pending_confirm.pop(token, [None, False])[1]
        return result

    def run_tool(self, chat_id, name, args):
        try:
            if name == "run_command":
                return self.tool_run_command(chat_id, args.get("command", ""),
                                             args.get("timeout", 120))
            if name == "read_file":
                p = expand(args.get("path", ""))
                if not p.exists():
                    return f"فایل پیدا نشد: {p}"
                return cap(p.read_text(encoding="utf-8", errors="replace"))
            if name == "write_file":
                p = expand(args.get("path", ""))
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(args.get("content", ""), encoding="utf-8")
                send(chat_id, f"📝 نوشته شد: {p}")
                return f"نوشته شد: {p} ({len(args.get('content',''))} کاراکتر)"
            if name == "list_dir":
                p = expand(args.get("path") or "~")
                if not p.is_dir():
                    return f"پوشه نیست: {p}"
                lines = []
                for item in sorted(p.iterdir(), key=lambda x: x.name.lower())[:200]:
                    try:
                        size = item.stat().st_size if item.is_file() else 0
                    except OSError:
                        size = 0
                    lines.append(f"{'📁' if item.is_dir() else '📄'} {item.name}"
                                 + (f" ({size} بایت)" if item.is_file() else ""))
                return cap("\n".join(lines) or "(خالی)")
            return f"ابزار ناشناخته: {name}"
        except Exception as e:
            return f"خطای ابزار {name}: {e}"

    # ----- NoTrack API -----
    def call_model(self, messages):
        last_err = None
        for attempt in range(3):
            try:
                r = requests.post(
                    f"{BASE_URL}/chat/completions",
                    headers={"Authorization": f"Bearer {API_KEY}",
                             "Content-Type": "application/json"},
                    json={"model": MODEL, "messages": messages,
                          "tools": TOOLS, "tool_choice": "auto"},
                    timeout=180)
                if r.status_code == 200:
                    return r.json()["choices"][0]["message"]
                last_err = f"HTTP {r.status_code}: {r.text[:300]}"
                if r.status_code in (400, 401, 402, 403):
                    break
            except Exception as e:
                last_err = str(e)
            time.sleep(2 * (attempt + 1))
        raise RuntimeError(last_err or "خطای نامشخص API")

    def handle_task(self, chat_id, text):
        self.busy = True
        self.stop_event.clear()
        try:
            messages = [{"role": "system", "content": SYSTEM_PROMPT}]
            messages += self.history[-12:]
            messages.append({"role": "user", "content": text})
            final = ""
            for step in range(MAX_STEPS):
                if self.stop_event.is_set():
                    final = "⛔ متوقف شد GM."
                    break
                msg = self.call_model(messages)
                tool_calls = msg.get("tool_calls") or []
                messages.append(msg)
                if not tool_calls:
                    final = msg.get("content") or "انجام شد GM ✅"
                    break
                for call in tool_calls:
                    if self.stop_event.is_set():
                        break
                    fn = call.get("function", {})
                    try:
                        args = json.loads(fn.get("arguments") or "{}")
                    except json.JSONDecodeError:
                        args = {}
                    result = self.run_tool(chat_id, fn.get("name", ""), args)
                    messages.append({"role": "tool",
                                     "tool_call_id": call.get("id", ""),
                                     "content": str(result)})
            else:
                final = "به سقف مراحل رسیدم GM؛ ادامه‌اش را بگو تا ادامه بدهم."
            send(chat_id, final)
            self.history.append({"role": "user", "content": text})
            self.history.append({"role": "assistant", "content": final})
            self.history = self.history[-24:]
        except Exception as e:
            traceback.print_exc()
            send(chat_id, f"❌ خطا شد GM: {e}")
        finally:
            self.busy = False

    def stop(self):
        self.stop_event.set()
        if self.current_proc:
            try:
                self.current_proc.kill()
            except Exception:
                pass


AGENT = Agent()


def handle_message(msg):
    chat_id = msg["chat"]["id"]
    user_id = msg.get("from", {}).get("id", 0)
    text = (msg.get("text") or "").strip()
    if text.startswith("/id"):
        send(chat_id, f"آیدی عددی تو: {user_id}")
        return
    if OWNER_ID and user_id != OWNER_ID:
        return  # owner only, silently ignore others
    if not OWNER_ID:
        send(chat_id, f"OWNER_ID تنظیم نشده GM. آیدی تو {user_id} است؛ "
                      "آن را در فایل .env بگذار و ایجنت را دوباره اجرا کن.")
        return
    if text.startswith("/start"):
        send(chat_id, "سلام GM 👋 من ایجنت NoTrack توام و به ترموکس دسترسی کامل دارم.\n"
                      "هر کاری بگی انجام می‌دم؛ مثلاً: «یه اسکریپت پایتون بساز که...»\n"
                      "دستورها: /status وضعیت، /stop توقف کار جاری")
    elif text.startswith("/status"):
        up = int(time.time() - START_TIME)
        send(chat_id, f"مدل: {MODEL}\nوضعیت: {'در حال کار ⚙️' if AGENT.busy else 'آزاد ✅'}\n"
                      f"مدت روشن بودن: {up // 60} دقیقه")
    elif text.startswith("/stop"):
        AGENT.stop()
        send(chat_id, "⛔ دستور توقف داده شد GM.")
    elif text:
        if AGENT.busy:
            send(chat_id, "هنوز مشغول کار قبلی‌ام GM؛ صبر کن یا /stop بزن.")
            return
        threading.Thread(target=AGENT.handle_task, args=(chat_id, text),
                         daemon=True).start()


def handle_callback(cb):
    data = cb.get("data", "")
    user_id = cb.get("from", {}).get("id", 0)
    tg("answerCallbackQuery", callback_query_id=cb["id"])
    if OWNER_ID and user_id != OWNER_ID:
        return
    if ":" in data:
        answer, token = data.split(":", 1)
        pending = AGENT.pending_confirm.get(token)
        if pending:
            pending[1] = (answer == "yes")
            pending[0].set()


def main():
    if not BOT_TOKEN or not API_KEY:
        print("خطا: TELEGRAM_BOT_TOKEN و NOTRACK_API_KEY را در .env بگذار.")
        print("فایل .env.example را کپی کن: cp .env.example .env")
        sys.exit(1)
    print(f"NoTrack Agent روشن شد | مدل: {MODEL} | مالک: {OWNER_ID or 'تنظیم نشده'}",
          flush=True)
    offset = 0
    while True:
        try:
            r = requests.get(f"{TG}/getUpdates",
                             params={"offset": offset, "timeout": 30}, timeout=40)
            data = r.json()
            if not data.get("ok"):
                print("getUpdates error:", str(data)[:200], flush=True)
                time.sleep(5)
                continue
            for update in data.get("result", []):
                offset = update["update_id"] + 1
                if "message" in update:
                    handle_message(update["message"])
                elif "callback_query" in update:
                    handle_callback(update["callback_query"])
        except KeyboardInterrupt:
            print("\nخاموش شد.")
            break
        except Exception as e:
            print("polling error:", e, flush=True)
            time.sleep(5)


if __name__ == "__main__":
    main()
