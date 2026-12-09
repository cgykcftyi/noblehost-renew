import json
import os
import random
import re
import socket
import sys
import time
import traceback
from datetime import datetime, timedelta, timezone

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

BASE = os.environ.get("BASE_URL", "https://game.noblehost.cc").rstrip("/")
EMAIL = os.environ.get("EMAIL", "")
PASSWORD = os.environ.get("PASSWORD", "")
STATE_ENV = os.environ.get("COOKIE", "")
STATE_FILE = os.environ.get("STATE_FILE", "state.json")
SERVER_FILTER = [s.strip() for s in os.environ.get("SERVER_IDS", "").split(",") if s.strip()]
THRESHOLD_H = float(os.environ.get("RENEW_THRESHOLD_H", "24"))
DRY_RUN = os.environ.get("DRY_RUN", "").lower() in ("1", "true", "yes")
HEADLESS = os.environ.get("HEADLESS", "").lower() in ("1", "true", "yes")
SHIELD_TIMEOUT = int(os.environ.get("SHIELD_TIMEOUT", "240"))
TG_TOKEN = os.environ.get("TG_BOT_TOKEN", "")
TG_CHAT = os.environ.get("TG_CHAT_ID", "")
IS_PROXY = os.environ.get("IS_PROXY", "").lower() in ("1", "true", "yes")
PROXY_SERVER = os.environ.get("PROXY_SERVER", "").strip()
SHOT_DIR = os.environ.get("SHOT_DIR", "screenshots")
DEBUG = os.environ.get("DEBUG", "").lower() in ("1", "true", "yes")
TZ = timezone(timedelta(hours=8))

PWD_SEL = "input[name=" + "pass" + "word]"

PAGE = {"page": None}


def log(msg):
    print(f"[{datetime.now(TZ).strftime('%H:%M:%S')}] {msg}", flush=True)


_shot_seq = 0


def shot(page, tag):
    global _shot_seq
    if page is None:
        return None
    try:
        os.makedirs(SHOT_DIR, exist_ok=True)
        _shot_seq += 1
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(tag))[:60]
        path = os.path.join(SHOT_DIR, f"{datetime.now(TZ).strftime('%H%M%S')}-{_shot_seq:02d}-{safe}.png")
        page.screenshot(path=path)
        log(f"screenshot: {path}")
        return path
    except Exception as e:
        log(f"screenshot failed ({tag}): {e}")
        return None


def debug_shot(page, tag):
    if DEBUG:
        shot(page, tag)


def mask_email(email):
    if not email:
        return "***"
    if "@" in email:
        name, _, domain = email.partition("@")
        if len(name) <= 2:
            return f"{name[:1]}***@{domain}"
        return f"{name[:2]}****{name[-2:]}@{domain}"
    return email[:2] + "****" + email[-2:]


def fmt_dt(seconds_from_now):
    if seconds_from_now is None:
        return "未知"
    dt = datetime.now(TZ) + timedelta(seconds=seconds_from_now)
    return dt.strftime("%Y-%m-%d %H:%M (UTC+8)")


def fmt_rem(seconds):
    if seconds is None:
        return "未知"
    if seconds <= 0:
        return "已到期"
    d, r = divmod(int(seconds), 86400)
    h, r = divmod(r, 3600)
    m = r // 60
    parts = []
    if d:
        parts.append(f"{d}d")
    if h or d:
        parts.append(f"{h}h")
    parts.append(f"{m}m")
    return " ".join(parts)


def parse_countdown(text):
    if not text:
        return None
    low = text.lower()
    if "expired" in low:
        return -1
    total = 0
    found = False
    for num, unit in re.findall(r"(\d+)\s*([dhm])", low):
        found = True
        total += int(num) * {"d": 86400, "h": 3600, "m": 60}[unit]
    return total if found else None


def tg_send(text):
    if not (TG_TOKEN and TG_CHAT):
        log("TG not configured, skip notification")
        return
    try:
        import requests

        r = requests.post(
            f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage",
            json={"chat_id": TG_CHAT, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True},
            timeout=20,
        )
        log(f"TG sent: {r.status_code}")
    except Exception as e:
        log(f"TG failed: {e}")


def proxy_alive(server):
    try:
        hostport = server.split("://", 1)[-1]
        host, _, port = hostport.rpartition(":")
        host = host.strip("[]") or "127.0.0.1"
        with socket.create_connection((host, int(port)), timeout=3):
            return True
    except Exception as e:
        log(f"proxy probe failed ({server}): {e}")
        return False


def launch(pw):
    profile = os.environ.get("PROFILE_DIR", ".chrome-profile")
    args = [
        "--disable-infobars",
        "--window-size=1280,800",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-dev-shm-usage",
    ]
    if os.environ.get("CI"):
        args.append("--no-sandbox")
    kwargs = dict(
        user_data_dir=os.path.abspath(profile),
        headless=HEADLESS,
        viewport=None,
        args=args,
    )
    if IS_PROXY and PROXY_SERVER and proxy_alive(PROXY_SERVER):
        kwargs["proxy"] = {"server": PROXY_SERVER}
        log(f"proxy: {PROXY_SERVER}")
    elif IS_PROXY and PROXY_SERVER:
        log(f"proxy {PROXY_SERVER} unreachable, fallback to direct")
    try:
        return pw.chromium.launch_persistent_context(channel="chrome", **kwargs)
    except Exception as e:
        log(f"channel=chrome launch failed ({e}), fallback to bundled chromium")
        return pw.chromium.launch_persistent_context(**kwargs)


def load_state(ctx):
    raw = STATE_ENV.strip()
    if not raw and os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                raw = f.read()
        except Exception:
            raw = ""
    if not raw:
        return False
    try:
        state = json.loads(raw)
        cookies = state.get("cookies") or []
        if cookies:
            ctx.add_cookies(cookies)
            log(f"loaded {len(cookies)} cookies from state")
            return True
    except Exception as e:
        log(f"state parse failed: {e}")
    return False


def save_state(ctx):
    try:
        ctx.storage_state(path=STATE_FILE)
        log(f"state saved to {STATE_FILE}")
    except Exception as e:
        log(f"state save failed: {e}")


def js_state(page):
    try:
        if page.locator("#loginForm").count() and page.locator("#loginForm").first.is_visible():
            return "login"
        if page.locator(".server-card-full-bg[data-server-id]").count():
            return "dash"
        if page.locator("#renewModal").count():
            return "dash"
    except Exception:
        pass
    return "wait"


def shield_nudge(page):
    """Mouse-only nudge; clicks only on a rendered Turnstile iframe."""
    try:
        box = None
        loc = page.locator(".cf-turnstile iframe, #turnstile-login iframe, #turnstile-renew-server iframe")
        if loc.count():
            box = loc.first.bounding_box()
        cdp = page.context.new_cdp_session(page)
        vp = page.viewport_size or {"width": 1280, "height": 800}
        if box:
            x = box["x"] + box["width"] * random.uniform(0.08, 0.22)
            y = box["y"] + box["height"] * random.uniform(0.4, 0.6)
        else:
            x = vp["width"] * random.uniform(0.3, 0.7)
            y = vp["height"] * random.uniform(0.35, 0.7)
        cdp.send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x - random.uniform(20, 60), "y": y - random.uniform(10, 40)})
        time.sleep(random.uniform(0.15, 0.4))
        cdp.send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y})
        if box:
            cdp.send("Input.dispatchMouseEvent", {"type": "mousePressed", "x": x, "y": y, "button": "left", "clickCount": 1})
            time.sleep(random.uniform(0.05, 0.12))
            cdp.send("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": x, "y": y, "button": "left", "clickCount": 1})
        cdp.detach()
    except Exception:
        pass


def wait_shield(page, timeout=SHIELD_TIMEOUT, label="shield"):
    t0 = time.time()
    last = None
    while time.time() - t0 < timeout:
        st = js_state(page)
        if st in ("login", "dash"):
            log(f"{label} passed in {time.time() - t0:.1f}s ({st})")
            return st
        try:
            title = page.title()
        except Exception:
            title = ""
        if title and title != last:
            log(f"{label} waiting... title={title!r} url={page.url[:90]}")
            last = title
        shield_nudge(page)
        time.sleep(random.uniform(1.6, 3.2))
    shot(page, f"shield-timeout-{label}")
    raise RuntimeError(f"{label} not passed within {timeout}s (title={page.title()!r})")


def api_status(page):
    try:
        r = page.evaluate("""async () => {
          try {
            const res = await fetch('/api/auth/status', {cache:'no-store'});
            return {code: res.status, body: await res.text()};
          } catch (e) { return {code: 0, body: String(e)}; }
        }""")
        body = (r.get("body") or "").strip()
        status = ""
        try:
            status = (json.loads(body) or {}).get("status", "")
        except Exception:
            pass
        return r.get("code"), status, body
    except Exception as e:
        return 0, "", str(e)


def turnstile_token(page, container=None, widget_var=None):
    expr = """(cfg) => {
      try {
        if (window.turnstile) {
          let id = null;
          if (cfg.widgetVar) { try { id = eval(cfg.widgetVar); } catch (e) {} }
          const t = (id !== null && id !== undefined) ? turnstile.getResponse(id)
                  : (cfg.container ? turnstile.getResponse(cfg.container) : turnstile.getResponse());
          if (t && t.length > 20) return t;
        }
      } catch (e) {}
      try {
        const sel = (cfg.container || 'body') + ' input[name="cf-turnstile-response"]';
        const el = document.querySelector(sel);
        if (el && el.value && el.value.length > 20) return el.value;
      } catch (e) {}
      return null;
    }"""
    try:
        t = page.evaluate(expr, {"container": container, "widgetVar": widget_var})
        if t:
            return t
    except Exception:
        pass
    try:
        for f in page.frames:
            if "challenges.cloudflare.com" in (f.url or ""):
                v = f.evaluate("""() => {
                  const el = document.querySelector('input[name="cf-turnstile-response"]');
                  return el && el.value && el.value.length > 20 ? el.value : null;
                }""")
                if v:
                    return v
    except Exception:
        pass
    return None


def wait_login_token(page, timeout=120):
    t0 = time.time()
    while time.time() - t0 < timeout:
        tok = turnstile_token(page, container="#turnstile-login")
        if tok:
            log(f"login turnstile token ready in {time.time() - t0:.1f}s (len={len(tok)})")
            return tok
        shield_nudge(page)
        time.sleep(1.5)
    shot(page, "login-turnstile-timeout")
    return None


def do_login(page):
    if not (EMAIL and PASSWORD):
        raise RuntimeError("EMAIL / PASSWORD not set and saved state is not authorized")
    log("logging in with credentials")
    page.fill("#username", EMAIL)
    time.sleep(random.uniform(0.5, 1.1))
    page.fill(PWD_SEL, PASSWORD)
    time.sleep(random.uniform(0.4, 0.9))
    try:
        page.evaluate("""() => { const el = document.getElementById('remember_me'); if (el && !el.checked) el.click(); }""")
    except Exception:
        pass
    if not wait_login_token(page):
        raise RuntimeError("login turnstile token not issued within 120s")
    page.click("#loginBtn")
    t0 = time.time()
    while time.time() - t0 < 90:
        time.sleep(2)
        try:
            if js_state(page) == "dash":
                log(f"login ok in {time.time() - t0:.1f}s, url={page.url}")
                debug_shot(page, "after-login")
                return
            code, status, body = api_status(page)
            if status == "authorized":
                log("login ok (api authorized)")
                debug_shot(page, "after-login")
                return
            if status == "suspended":
                shot(page, "account-suspended")
                raise RuntimeError("account suspended")
        except RuntimeError:
            raise
        except Exception:
            pass
    shot(page, "login-failed")
    raise RuntimeError(f"login did not complete, url={page.url}, title={page.title()!r}")


def get_servers(page):
    data = page.eval_on_selector_all(
        ".server-card-full-bg[data-server-id]",
        """cards => cards.map(c => {
          const badge = c.querySelector('[title="Expiration Countdown"]');
          const h = c.querySelector('h1, h2, h3, h4');
          return {
            id: c.getAttribute('data-server-id'),
            name: h ? h.innerText.trim() : '',
            countdown: badge ? badge.innerText.trim() : '',
            text: (c.innerText || '').slice(0, 200)
          };
        })""",
    )
    out = []
    for s in data:
        s["remaining"] = parse_countdown(s.get("countdown"))
        out.append(s)
    return out


def renew_one(page, server):
    sid = server["id"]
    log(f"renew start: {sid} ({server.get('name') or '?'}) remaining={fmt_rem(server.get('remaining'))}")
    result = {"resp": None}

    def on_response(resp):
        try:
            if resp.request.method == "POST" and f"/api/server/{sid}/renew" in resp.url:
                result["resp"] = resp
        except Exception:
            pass

    page.on("response", on_response)
    try:
        page.evaluate("(sid) => { try { window.scrollTo(0, 0); } catch(e) {} renewServer(sid); }", sid)
        debug_shot(page, f"renew-modal-{sid}")
        t0 = time.time()
        clicked_manual = False
        while time.time() - t0 < 150:
            if result["resp"] is not None:
                break
            tok = turnstile_token(page, container="#turnstile-renew-server", widget_var="renewTurnstileWidgetId")
            if tok and not clicked_manual and time.time() - t0 > 6:
                log("turnstile solved but callback not fired, submit manually")
                try:
                    page.evaluate("(t) => executeRenewWithToken(t)", tok)
                    clicked_manual = True
                except Exception as e:
                    log(f"manual submit failed: {e}")
            if not tok:
                shield_nudge(page)
            time.sleep(1.5)
        if result["resp"] is None:
            shot(page, f"renew-no-response-{sid}")
            raise RuntimeError("renew request not observed within 150s (turnstile may have failed)")
    finally:
        try:
            page.remove_listener("response", on_response)
        except Exception:
            pass

    resp = result["resp"]
    payload = None
    body = ""
    try:
        payload = resp.json()
    except Exception:
        try:
            body = resp.text()
        except Exception:
            body = ""
    log(f"renew http {resp.status}: {(json.dumps(payload, ensure_ascii=False) if payload is not None else body)[:400]}")
    if payload is not None and not payload.get("success"):
        shot(page, f"renew-rejected-{sid}")
        raise RuntimeError(f"renew rejected: {payload.get('error') or payload.get('message') or payload}")
    if payload is None and resp.status >= 400:
        shot(page, f"renew-http-{resp.status}-{sid}")
        raise RuntimeError(f"renew http {resp.status}: {body[:300]!r}")
    return payload


def run_flow(ctx, page):
    load_state(ctx)

    page.goto(BASE + "/", wait_until="domcontentloaded", timeout=90000)
    state = wait_shield(page, label="home shield")
    debug_shot(page, "after-home-shield")

    code, status, body = api_status(page)
    log(f"auth status: {code} {status or body[:120]}")

    if status != "authorized":
        if state != "login":
            page.goto(BASE + "/login", wait_until="domcontentloaded", timeout=90000)
            wait_shield(page, label="login shield")
        debug_shot(page, "login-page")
        do_login(page)
        code, status, _ = api_status(page)
        if status != "authorized":
            shot(page, "still-unauthorized")
            raise RuntimeError(f"still unauthorized after login: {code} {status}")
        save_state(ctx)

    if "/login" in page.url or js_state(page) != "dash":
        page.goto(BASE + "/", wait_until="domcontentloaded", timeout=90000)
        wait_shield(page, label="dashboard shield")

    servers = get_servers(page)
    debug_shot(page, "dashboard")
    if not servers:
        shot(page, "no-server-cards")
        raise RuntimeError("no server cards found on dashboard")
    if SERVER_FILTER:
        servers = [s for s in servers if s["id"] in SERVER_FILTER]
        if not servers:
            raise RuntimeError(f"configured SERVER_IDS not found: {SERVER_FILTER}")
    for s in servers:
        log(f"server {s['id']} {s.get('name') or ''}: {s.get('countdown')} -> {fmt_rem(s.get('remaining'))}")

    eligible = [s for s in servers if s.get("remaining") is None or s["remaining"] <= THRESHOLD_H * 3600]
    if not eligible:
        log(f"not time to renew (threshold {THRESHOLD_H}h)")
        for s in servers:
            log(f"  {s['id']}: {fmt_rem(s.get('remaining'))}")
        return 0

    if DRY_RUN:
        log(f"DRY_RUN: would renew {[s['id'] for s in eligible]}")
        return 0

    before = {s["id"]: s.get("remaining") for s in servers}
    lines = []
    failed = []
    for s in eligible:
        try:
            renew_one(page, s)
            page.goto(BASE + "/", wait_until="domcontentloaded", timeout=90000)
            wait_shield(page, label="post-renew dashboard")
            after = {x["id"]: x for x in get_servers(page)}
            debug_shot(page, f"after-renew-{s['id']}")
            new_rem = (after.get(s["id"]) or {}).get("remaining")
            old_rem = before.get(s["id"])
            delta = (new_rem - old_rem) if (new_rem is not None and old_rem is not None) else None
            log(f"verify {s['id']}: before={fmt_rem(old_rem)} after={fmt_rem(new_rem)} delta={fmt_rem(delta) if delta is not None else 'n/a'}")
            if delta is not None and delta < 6 * 86400:
                shot(page, f"renew-not-effective-{s['id']}")
                failed.append(f"{s['id']}: renewed but expiry did not extend (delta {fmt_rem(delta)})")
                lines.append(f"⚠️ {s['id']} 续期未生效（到期时间未增加）")
            else:
                lines.append(
                    f"✅ {s['id']} {s.get('name') or ''}\n"
                    f"   续期前: {fmt_dt(old_rem)} ({fmt_rem(old_rem)})\n"
                    f"   续期后: {fmt_dt(new_rem)} ({fmt_rem(new_rem)})"
                )
        except Exception as e:
            log(f"renew {s['id']} failed: {e}")
            shot(page, f"renew-fail-{s['id']}")
            failed.append(f"{s['id']}: {e}")
            lines.append(f"❌ {s['id']} {s.get('name') or ''}\n   {e}")

    ok = not failed
    icon = "✅" if ok else "❌"
    text = (
        f"🎰 <b>NobleHost 续期报告</b>\n"
        f"{icon} {'续期成功' if ok else '续期失败'}\n"
        f"📧 账号: {mask_email(EMAIL)}\n"
        + "\n".join(lines)
    )
    log(text.replace("<b>", "").replace("</b>", ""))
    tg_send(text)
    return 0 if ok else 1


def main():
    from patchright.sync_api import sync_playwright

    log(f"noblehost renew start, dry_run={DRY_RUN}, threshold={THRESHOLD_H}h, debug={DEBUG}")

    with sync_playwright() as pw:
        ctx = None
        page = None
        try:
            ctx = launch(pw)
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            PAGE["page"] = page
            page.on("dialog", lambda d: (log(f"dialog: {d.message}"), d.dismiss()))
            return run_flow(ctx, page)
        except Exception:
            if PAGE["page"] is not None:
                shot(PAGE["page"], "fatal")
            raise
        finally:
            if ctx is not None:
                try:
                    ctx.close()
                except Exception:
                    pass


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        log(f"FATAL: {e}")
        log(traceback.format_exc())
        tg_send(
            f"🎰 <b>NobleHost 续期报告</b>\n"
            f"❌ 执行失败\n"
            f"📧 账号: {mask_email(EMAIL)}\n"
            f"<code>{str(e)[:300]}</code>"
        )
        sys.exit(1)
