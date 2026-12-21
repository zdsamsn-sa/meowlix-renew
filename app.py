#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Meowlix FreeGP 自动登录 / 开机 / 续期
面板: https://freegp.meowlix.cc
过盾: Playwright + CDP 鼠标轨迹点击 Turnstile
续期: overview 页查找 Renew/Extend/Claim → 弹窗确认（含 Add N days）
说明: 免费档资源也可能依赖 Discord 邀请/Boost 维持；面板无按钮时会明确通知。
"""

from __future__ import annotations

import os
import re
import time
import math
import socket
from typing import Optional

import requests
from playwright.sync_api import sync_playwright, Page, Browser, BrowserContext

# ---------- 配置 ----------
EMAIL = os.environ.get("EMAIL", "").strip()
PASSWORD = os.environ.get("PASSWORD", "").strip()
SERVER_ID = os.environ.get("SERVER_ID", "1161ba23").strip()
TG_BOT_TOKEN = os.environ.get("TG_BOT_TOKEN", "").strip()
TG_CHAT_ID = os.environ.get("TG_CHAT_ID", "").strip()

BASE_URL = "https://freegp.meowlix.cc"
SERVER_URL = f"{BASE_URL}/server/{SERVER_ID}/overview"
LOGIN_URL = f"{BASE_URL}/auth/login"

IS_PROXY = os.environ.get("IS_PROXY", "false").lower() == "true"
PROXY_SERVER = os.environ.get("PROXY_SERVER", "http://127.0.0.1:1081").strip()


# ---------- Telegram ----------
def send_tg(icon: str, title: str, detail: str = "") -> None:
    if not TG_BOT_TOKEN or not TG_CHAT_ID:
        print("ℹ️ 未配置 TG，跳过推送")
        return
    ts = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(time.time() + 8 * 3600))
    masked = EMAIL
    if "@" in EMAIL:
        n, d = EMAIL.split("@", 1)
        masked = f"{n[:2]}****{n[-2:]}@{d}" if len(n) > 4 else EMAIL
    text = (
        f"🚀 Meowlix FreeGP 通知\n\n{icon} {title}\n"
        f"👤 账户: {masked}\n🖥️ 服务器: {SERVER_ID}\n⏱️ 时间: {ts}\n{detail}"
    )
    try:
        r = requests.post(
            f"https://api.telegram.org/bot{TG_BOT_TOKEN}/sendMessage",
            json={"chat_id": TG_CHAT_ID, "text": text},
            timeout=15,
        )
        print("📩 TG 成功" if r.status_code == 200 else f"⚠️ TG 失败: {r.text[:200]}")
    except Exception as e:
        print(f"⚠️ TG 异常: {e}")


def send_tg_photo(path: str, caption: str = "") -> None:
    if not TG_BOT_TOKEN or not TG_CHAT_ID or not path or not os.path.isfile(path):
        return
    try:
        with open(path, "rb") as f:
            r = requests.post(
                f"https://api.telegram.org/bot{TG_BOT_TOKEN}/sendPhoto",
                data={"chat_id": TG_CHAT_ID, "caption": (caption or path)[:1000]},
                files={"photo": f},
                timeout=60,
            )
        print(f"📸 截图已推送: {path}" if r.status_code == 200 else f"⚠️ 截图失败: {r.text[:120]}")
    except Exception as e:
        print(f"⚠️ 截图推送异常: {e}")


def shot(page: Page, name: str, caption: str = "", push: bool = True) -> str:
    try:
        page.screenshot(path=name, full_page=False)
        print(f"📷 截图: {name}")
        if push:
            send_tg_photo(name, caption or name)
        return name
    except Exception as e:
        print(f"⚠️ 截图失败 {name}: {e}")
        return ""


# ---------- CDP 轨迹点击 ----------
def cdp_human_click(page: Page, target_x: float, target_y: float, steps: int = 12) -> None:
    cdp = page.context.new_cdp_session(page)
    start_x = target_x - 120 - (hash(str(time.time())) % 80)
    start_y = target_y - 60 - (hash(str(time.time())) % 40)

    for i in range(steps + 1):
        t = i / steps
        cx = start_x + (target_x - start_x) * t
        cy = start_y + (target_y - start_y) * t + math.sin(t * math.pi) * 20
        cdp.send(
            "Input.dispatchMouseEvent",
            {
                "type": "mouseMoved",
                "x": round(cx, 1),
                "y": round(cy, 1),
                "button": "none",
                "buttons": 0,
            },
        )
        time.sleep(0.025 + (hash(str(i)) % 15) * 0.002)

    time.sleep(0.12 + (hash(str(time.time())) % 80) * 0.001)
    cdp.send(
        "Input.dispatchMouseEvent",
        {
            "type": "mousePressed",
            "x": target_x,
            "y": target_y,
            "button": "left",
            "buttons": 1,
            "clickCount": 1,
        },
    )
    time.sleep(0.08 + (hash(str(time.time())) % 50) * 0.001)
    cdp.send(
        "Input.dispatchMouseEvent",
        {
            "type": "mouseReleased",
            "x": target_x,
            "y": target_y,
            "button": "left",
            "buttons": 0,
            "clickCount": 1,
        },
    )


# ---------- Turnstile ----------
_EXISTS_JS = """
(() => {
    if (document.querySelector('input[name="cf-turnstile-response"]')) return true;
    if (document.querySelector('.cf-turnstile, [data-sitekey]')) return true;
    const ifr = document.querySelectorAll('iframe');
    for (let i = 0; i < ifr.length; i++) {
        const s = ifr[i].src || '';
        if (s.includes('challenges.cloudflare.com') || s.includes('turnstile')) return true;
    }
    const body = (document.body && document.body.innerText) || '';
    return body.includes('Verify you are human') || body.includes('Success!');
})()
"""

_SOLVED_JS = """
(() => {
    const i = document.querySelector('input[name="cf-turnstile-response"]');
    if (i && i.value && String(i.value).length > 20) return true;
    const body = (document.body && document.body.innerText) || '';
    if (body.includes('Success!')) return true;
    const nodes = document.querySelectorAll('div, span, label, p');
    for (const n of nodes) {
        const t = (n.innerText || n.textContent || '').trim();
        if (t === 'Success!' || t === 'Success') return true;
    }
    if (document.querySelector('[data-state="success"]')) return true;
    return false;
})()
"""

_SCROLL_TURNSTILE_JS = """
(() => {
    const f = document.querySelector('iframe[src*="challenges.cloudflare.com"]')
           || document.querySelector('iframe[src*="turnstile"]')
           || document.querySelector('.cf-turnstile iframe')
           || document.querySelector('.cf-turnstile')
           || document.querySelector('[data-sitekey]');
    if (f) {
        try { f.scrollIntoView({block: 'center', inline: 'center'}); } catch(e) {}
        return true;
    }
    return false;
})()
"""

_GET_TURNSTILE_RECT_JS = """
(() => {
    function rectOf(el) {
        const r = el.getBoundingClientRect();
        return { left: r.left, top: r.top, width: r.width, height: r.height };
    }
    const iframes = document.querySelectorAll('iframe');
    for (const f of iframes) {
        const s = (f.src || '');
        if (s.includes('challenges.cloudflare.com') || s.includes('turnstile')) {
            return rectOf(f);
        }
    }
    const widgets = document.querySelectorAll('.cf-turnstile, [data-sitekey]');
    for (const w of widgets) {
        const r = rectOf(w);
        if (r.width > 10) return r;
    }
    // 无 src 的小 iframe 也可能是盾
    for (const f of iframes) {
        const r = f.getBoundingClientRect();
        if (r.width > 50 && r.width < 400 && r.height > 40 && r.height < 120) {
            return { left: r.left, top: r.top, width: r.width, height: r.height };
        }
    }
    return null;
})()
"""


def is_turnstile_present(page: Page) -> bool:
    try:
        return bool(page.evaluate(_EXISTS_JS))
    except Exception:
        return False


def is_turnstile_solved(page: Page) -> bool:
    try:
        return bool(page.evaluate(_SOLVED_JS))
    except Exception:
        return False


def handle_turnstile(page: Page, max_attempts: int = 8, force: bool = False) -> bool:
    """CDP 轨迹点击 Turnstile。force=True 时即使 EXISTS 误判也尝试点击。"""
    print("🔍 处理 Cloudflare Turnstile (CDP)...")
    time.sleep(1.5)

    if is_turnstile_solved(page):
        print("✅ 进入时已通过")
        return True

    present = is_turnstile_present(page)
    if not present and not force:
        print("ℹ️ 无 Turnstile 控件")
        return True
    if not present and force:
        print("ℹ️ EXISTS 未命中，仍强制尝试定位/点击（force）")

    try:
        page.evaluate(_SCROLL_TURNSTILE_JS)
    except Exception:
        pass
    time.sleep(0.6)

    for attempt in range(max_attempts):
        if is_turnstile_solved(page):
            print(f"✅ Turnstile 已通过（第 {attempt} 次前）")
            return True

        print(f"🖱️ 第 {attempt + 1}/{max_attempts} 次 CDP 轨迹点击...")
        try:
            page.evaluate(_SCROLL_TURNSTILE_JS)
            rect = page.evaluate(_GET_TURNSTILE_RECT_JS)
        except Exception:
            rect = None

        if not rect or rect.get("width", 0) < 10:
            print("  · 未获取到 Turnstile 位置，等待...")
            time.sleep(1.5)
            # 相对 Sign in 上方盲点（登录卡居中）
            try:
                vp = page.viewport_size or {"width": 1920, "height": 1080}
                cx = vp["width"] / 2 - 80
                cy = vp["height"] / 2 + 40
                print(f"  · 盲点点击 ({cx:.0f},{cy:.0f})")
                cdp_human_click(page, cx, cy)
            except Exception as e:
                print(f"  · 盲点异常: {e}")
        else:
            click_x = rect["left"] + 28
            click_y = rect["top"] + rect["height"] / 2
            print(f"  · 目标坐标: ({click_x:.0f}, {click_y:.0f})")
            try:
                cdp_human_click(page, click_x, click_y)
            except Exception as e:
                print(f"  · CDP 点击异常: {e}")

        for _ in range(16):
            time.sleep(0.5)
            if is_turnstile_solved(page):
                print(f"✅ Turnstile 通过（第 {attempt + 1} 次）")
                return True

        if attempt in (2, 5):
            shot(page, f"ts_round_{attempt + 1}.png", f"Turnstile 第{attempt + 1}轮", push=False)

    print("❌ Turnstile 多轮未通过")
    return is_turnstile_solved(page)


# ---------- 登录填表 ----------
_FILL_JS = """
((email, password) => {
    const all = Array.from(document.querySelectorAll('input'));
    const visible = all.filter(el => {
        const t = (el.type || 'text').toLowerCase();
        if (['hidden','submit','button','checkbox','radio','file'].includes(t)) return false;
        const r = el.getBoundingClientRect();
        return r.width > 0 && r.height > 0;
    });
    function setVal(el, val) {
        const setter = Object.getOwnPropertyDescriptor(
            window.HTMLInputElement.prototype, 'value'
        ).set;
        el.focus();
        if (setter) setter.call(el, val);
        else el.value = val;
        el.dispatchEvent(new Event('input', { bubbles: true }));
        el.dispatchEvent(new Event('change', { bubbles: true }));
        el.dispatchEvent(new KeyboardEvent('keyup', { bubbles: true }));
        el.dispatchEvent(new Event('blur', { bubbles: true }));
    }
    let emailEl = null, pwdEl = null;
    for (const el of visible) {
        const t = (el.type || '').toLowerCase();
        const ph = (el.placeholder || '').toLowerCase();
        const n = (el.name || '').toLowerCase();
        if (t === 'password') { pwdEl = el; continue; }
        if (t === 'email' || n === 'username' || n.includes('email') || n.includes('user') ||
            ph.includes('email') || ph.includes('user')) emailEl = el;
    }
    if (!emailEl) {
        for (const el of visible) {
            const t = (el.type || 'text').toLowerCase();
            if (t === 'text' || t === 'email' || t === '') { emailEl = el; break; }
        }
    }
    if (!emailEl || !pwdEl) return { ok: false, email: !!emailEl, password: !!pwdEl };
    setVal(emailEl, email);
    setVal(pwdEl, password);
    return { ok: true, filledEmail: String(emailEl.value || ''), filledPwdLen: (password || '').length };
})
"""


def fill_login_form(page: Page, email: str, password: str) -> bool:
    if not email or not password:
        print(f"❌ 环境变量为空 EMAIL={bool(email)} PASSWORD={bool(password)}")
        return False
    try:
        result = page.evaluate(_FILL_JS, [email, password])
        print(f"📝 JS 填写: {result}")
        if result and result.get("ok"):
            return True
    except Exception as e:
        print(f"⚠️ JS 填表异常: {e}")

    for sel in [
        'input[name="username"]',
        'input[placeholder*="email" i]',
        'input[placeholder*="Username" i]',
        'input[type="email"]',
        'input[type="text"]',
        'input[name="email"]',
    ]:
        try:
            el = page.locator(sel).first
            if el.count() > 0:
                el.click()
                el.fill(email)
                print(f"✅ 填写邮箱: {sel}")
                break
        except Exception:
            continue

    try:
        pwd = page.locator('input[type="password"]').first
        if pwd.count() > 0:
            pwd.click()
            pwd.fill(password)
            print("✅ 填写密码")
            return True
    except Exception as e:
        print(f"⚠️ 填密码异常: {e}")
    return False


def _click_sign_in(page: Page) -> None:
    for text in ["Sign in", "Login", "Log in", "登录"]:
        try:
            btn = page.locator(f'button:has-text("{text}")').first
            if btn.count() > 0 and btn.is_visible():
                btn.click()
                print(f"✅ 点击提交: {text}")
                return
        except Exception:
            continue
    try:
        page.keyboard.press("Enter")
        print("⌨️ 回车提交")
    except Exception:
        pass


def login(page: Page) -> bool:
    print(f"🌐 打开登录页: {LOGIN_URL}")
    page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=60000)
    time.sleep(4)

    for i in range(30):
        if page.locator('input[type="password"]').count() > 0:
            print(f"✅ 密码框出现（{i + 1}s）")
            break
        time.sleep(1)
    else:
        shot(page, "login_wait.png", "⚠️ 等待登录表单超时")
        return False

    if not fill_login_form(page, EMAIL, PASSWORD):
        shot(page, "login_no_form.png", "❌ 填表失败")
        return False
    print("✅ 已填账号密码")
    time.sleep(2)

    # 登录页实测始终带 cf-turnstile-response，强制过盾
    print("🛡️ 强制处理 Turnstile（登录页）...")
    for wait_i in range(8):
        if is_turnstile_present(page) or is_turnstile_solved(page):
            break
        time.sleep(0.5)
    ok = handle_turnstile(page, force=True)
    if not ok and not is_turnstile_solved(page):
        print("⚠️ 首次过盾未确认，再试一轮...")
        ok = handle_turnstile(page, force=True)
    if not ok and "success!" not in (page.evaluate("document.body ? document.body.innerText : ''") or "").lower():
        shot(page, "login_turnstile_fail.png", "❌ 登录页 Turnstile 失败")
        print("⚠️ 过盾未确认，仍尝试提交一次")

    print("🖱️ 提交登录...")
    _click_sign_in(page)
    time.sleep(3)

    if is_turnstile_present(page) and not is_turnstile_solved(page):
        print("🔐 提交后再次出现 Turnstile...")
        if handle_turnstile(page, force=True) or is_turnstile_solved(page):
            _click_sign_in(page)
            time.sleep(2)
        else:
            shot(page, "login_turnstile_after_submit.png", "❌ 提交后 Turnstile 失败")
            return False

    print("⏳ 等待登录成功...")
    for tick in range(35):
        time.sleep(1)
        url = page.url.lower()
        body_text = page.evaluate("document.body ? document.body.innerText.toLowerCase() : ''") or ""

        if any(
            k in body_text
            for k in (
                "invalid credentials",
                "incorrect password",
                "invalid email or password",
                "these credentials do not match",
            )
        ):
            print("❌ 账号或密码错误")
            shot(page, "login_bad.png", "❌ Invalid credentials")
            return False

        if "/auth/login" in url:
            if "success!" in body_text or is_turnstile_solved(page):
                if tick % 4 == 0:
                    print("⏳ 盾已 Success，再次提交...")
                    _click_sign_in(page)
            continue

        if any(k in url for k in ("/server", "/account", "/dashboard", "/servers")):
            print(f"✅ 登录成功: {page.url}")
            return True
        if any(k in body_text for k in ("sign out", "logout", "dashboard", "your servers", "overview")):
            print(f"✅ 登录成功: {page.url}")
            return True
        # 根路径且已离开 login
        if url.rstrip("/").endswith("freegp.meowlix.cc") and "/auth/" not in url:
            print(f"✅ 登录成功(根路径): {page.url}")
            return True

    print(f"❌ 登录超时: {page.url}")
    shot(page, "login_failed.png", "❌ 登录超时")
    return False


# ---------- 开机 ----------
_CLICK_START_JS = """
(() => {
    const nodes = Array.from(document.querySelectorAll('button, a, [role="button"]'));
    const names = ['Start', 'Power On', '开机', 'Start Server'];
    for (const el of nodes) {
        const t = (el.innerText || el.textContent || el.getAttribute('aria-label') || '').trim();
        for (const n of names) {
            if (t === n || t.toLowerCase() === n.toLowerCase()) {
                const r = el.getBoundingClientRect();
                if (r.width > 0 && r.height > 0) {
                    el.click();
                    return t || n;
                }
            }
        }
    }
    return null;
})()
"""


def check_and_power_on(page: Page) -> None:
    print(f"\n🖥️ 服务器页: {SERVER_URL}")
    page.goto(SERVER_URL, wait_until="domcontentloaded", timeout=60000)
    time.sleep(5)
    shot(page, "server_page.png", "🖥️ 服务器 Overview", push=False)

    body = page.evaluate("document.body ? document.body.innerText.toLowerCase() : ''") or ""
    offline = any(k in body for k in ("offline", "stopped", "installing", "离线"))
    online = any(k in body for k in ("online", "running", "starting", "在线", "uptime"))
    print(f"状态启发式 online={online} offline={offline}")

    if online and not offline:
        print("✅ 在线，跳过开机")
        return

    try:
        name = page.evaluate(_CLICK_START_JS)
        if name:
            print(f"✅ 开机: {name}")
            time.sleep(6)
            shot(page, "after_start.png", f"⚡ 已点开机 {name}", push=False)
            send_tg("⚡", "已尝试开机", str(name))
            return
    except Exception as e:
        print(f"  Start JS: {e}")

    for name in ["Start", "Power On", "开机", "Start Server"]:
        try:
            btn = page.locator(f'button:has-text("{name}")').first
            if btn.count() > 0 and btn.is_visible():
                btn.click()
                print(f"✅ 开机: {name}")
                time.sleep(6)
                shot(page, "after_start.png", f"⚡ 已点开机 {name}", push=False)
                send_tg("⚡", "已尝试开机", name)
                return
        except Exception:
            continue

    print("⚠️ 未找到 Start 按钮（可能已在运行）")
    shot(page, "no_start.png", "⚠️ 未找到开机按钮", push=True)


# ---------- 续期 ----------
_LIST_BUTTONS_JS = """
(() => {
    return Array.from(document.querySelectorAll('button, a, [role="button"]'))
        .filter(el => {
            const r = el.getBoundingClientRect();
            return r.width > 0 && r.height > 0;
        })
        .map(el => {
            const t = (el.innerText || el.textContent || '').replace(/\\s+/g, ' ').trim();
            const disabled = !!(el.disabled || el.getAttribute('aria-disabled') === 'true');
            return { text: t, disabled, tag: el.tagName.toLowerCase() };
        })
        .filter(x => x.text)
        .slice(0, 60);
})()
"""

_FIND_ACTION_JS = """
(() => {
    function visible(el) {
        const r = el.getBoundingClientRect();
        return r.width > 0 && r.height > 0;
    }
    // 精确匹配优先，再模糊
    const exact = ['renew', 'extend', 'claim', 'keep alive', '续期', '延长', '领取'];
    const soft = ['renew', 'extend', 'claim', '续期'];
    const els = Array.from(document.querySelectorAll('button, a, [role="button"]'));
    const found = [];
    for (const el of els) {
        if (!visible(el)) continue;
        const txt = (el.innerText || el.textContent || '').trim().replace(/\\s+/g, ' ');
        const low = txt.toLowerCase();
        // 排除 "renew in" / "expires in" 等状态文案
        if (low.includes('renew in') || low.includes('expires') || low.includes('expire')) continue;
        let hit = exact.includes(low);
        if (!hit) {
            for (const k of soft) {
                if (low === k || (low.startsWith(k + ' ') && low.length < 24)) { hit = true; break; }
            }
        }
        if (!hit) continue;
        const disabled = !!(
            el.disabled ||
            el.getAttribute('disabled') !== null ||
            el.getAttribute('aria-disabled') === 'true' ||
            el.classList.contains('disabled') ||
            el.classList.contains('opacity-50')
        );
        found.push({ text: txt, disabled, tag: el.tagName.toLowerCase() });
    }
    return { count: found.length, enabled: found.some(x => !x.disabled), items: found };
})()
"""

_CLICK_ACTION_JS = """
(() => {
    function visible(el) {
        const r = el.getBoundingClientRect();
        return r.width > 0 && r.height > 0;
    }
    const exact = ['renew', 'extend', 'claim', 'keep alive', '续期', '延长', '领取'];
    const soft = ['renew', 'extend', 'claim', '续期'];
    const els = Array.from(document.querySelectorAll('button, a, [role="button"]'));
    for (const el of els) {
        if (!visible(el)) continue;
        const txt = (el.innerText || el.textContent || '').trim().replace(/\\s+/g, ' ');
        const low = txt.toLowerCase();
        if (low.includes('renew in') || low.includes('expires') || low.includes('expire')) continue;
        let hit = exact.includes(low);
        if (!hit) {
            for (const k of soft) {
                if (low === k || (low.startsWith(k + ' ') && low.length < 24)) { hit = true; break; }
            }
        }
        if (!hit) continue;
        const disabled = !!(
            el.disabled ||
            el.getAttribute('disabled') !== null ||
            el.getAttribute('aria-disabled') === 'true' ||
            el.classList.contains('disabled')
        );
        if (disabled) continue;
        try { el.scrollIntoView({ block: 'center', inline: 'center' }); } catch(e) {}
        el.click();
        return { clicked: true, text: txt };
    }
    return { clicked: false };
})()
"""

# 弹窗确认：Confirm / Add N days / Yes / OK
_CLICK_CONFIRM_JS = """
(() => {
    const els = Array.from(document.querySelectorAll('button, a, [role="button"]'));
    for (const el of els) {
        const r = el.getBoundingClientRect();
        if (r.width === 0 || r.height === 0) continue;
        if (el.disabled || el.getAttribute('aria-disabled') === 'true') continue;
        const t = (el.innerText || el.textContent || '').replace(/\\s+/g, ' ').trim();
        const low = t.toLowerCase();
        if (/^add\\s+\\d+\\s+days?$/i.test(t)) {
            el.click(); return { clicked: true, text: t };
        }
        if (['confirm', 'yes', 'ok', 'continue', 'renew', '确认', '确定', '继续'].includes(low)) {
            el.click(); return { clicked: true, text: t };
        }
    }
    // 次选：含 add+day，排除 cancel/upgrade
    for (const el of els) {
        const r = el.getBoundingClientRect();
        if (r.width === 0 || r.height === 0) continue;
        const t = (el.innerText || el.textContent || '').replace(/\\s+/g, ' ').trim();
        const low = t.toLowerCase();
        if (/add/.test(low) && /day/.test(low) && !/cancel/.test(low) && !/upgrade/.test(low)) {
            el.click(); return { clicked: true, text: t };
        }
    }
    return { clicked: false };
})()
"""


def do_renew(page: Page) -> bool:
    print(f"\n🔄 续期 overview: {SERVER_URL}")
    page.goto(SERVER_URL, wait_until="domcontentloaded", timeout=60000)
    time.sleep(4)

    if "/auth/login" in page.url.lower():
        print("❌ 会话已过期")
        shot(page, "renew_session_expired.png", "❌ 续期时会话过期", push=True)
        return False

    shot(page, "renew_overview_before.png", "📄 续期前概览页", push=False)

    # 打印可见按钮，便于对照面板真实文案
    try:
        buttons = page.evaluate(_LIST_BUTTONS_JS)
        print(f"🧭 overview 可见按钮: {buttons}")
    except Exception as e:
        print(f"  列表按钮: {e}")
        buttons = []

    try:
        info = page.evaluate(_FIND_ACTION_JS)
        print(f"🔍 续期动作检测: {info}")
    except Exception as e:
        print(f"⚠️ 检测失败: {e}")
        info = None

    if not info or not info.get("count"):
        print(
            "ℹ️ 未找到 Renew/Extend/Claim。\n"
            "  Meowlix FreeGP 可能：① 未进入可续期窗口；"
            "② 免费档靠 Discord 邀请/Boost 维持（/reward claim），面板本身无每日续期按钮。"
        )
        send_tg(
            "ℹ️",
            "未找到续期按钮",
            f"服务器 {SERVER_ID}\n请检查 overview 是否有 Renew，或 Discord 奖励是否仍有效。",
        )
        shot(page, "renew_no_button.png", "ℹ️ 未找到 Renew/Extend/Claim")
        return False

    if not info.get("enabled"):
        print("⏳ 找到续期相关按钮但均被禁用。")
        send_tg("⏳", "续期按钮不可用", "按钮存在但禁用，可能未到续期窗口。")
        shot(page, "renew_disabled.png", "⏳ 续期按钮禁用")
        return False

    print("🖱️ 点击续期动作按钮...")
    clicked = page.evaluate(_CLICK_ACTION_JS)
    print(f"  · JS 点击结果: {clicked}")

    if not clicked or not clicked.get("clicked"):
        # Playwright 兜底
        for text in ["Renew", "Extend", "Claim", "续期"]:
            try:
                btn = page.locator(f'button:has-text("{text}")').first
                if btn.count() > 0 and btn.is_visible() and btn.is_enabled():
                    btn.click()
                    print(f"✅ Playwright 点击: {text}")
                    clicked = {"clicked": True, "text": text}
                    break
            except Exception:
                continue

    if not clicked or not clicked.get("clicked"):
        print("❌ 未能点击续期按钮")
        shot(page, "renew_click_fail.png", "❌ 点击续期失败")
        return False

    time.sleep(2.5)

    if is_turnstile_present(page) and not is_turnstile_solved(page):
        print("🔐 续期后触发 Turnstile...")
        handle_turnstile(page, force=True)

    # 弹窗确认（Add N days / Confirm / Yes）
    confirmed = False
    for i in range(3):
        res = page.evaluate(_CLICK_CONFIRM_JS)
        print(f"  · 确认弹窗点击: {res}")
        if res and res.get("clicked"):
            confirmed = True
            time.sleep(3)
            break
        time.sleep(0.8)

    if not confirmed:
        # 文案里若已有 Add N days
        src = page.content() or ""
        m = re.search(r"Add\s+(\d+)\s+days?", src, re.I)
        if m:
            print(f"ℹ️ 页面出现 Add {m.group(1)} days，尝试选择器点击")
            try:
                page.locator(f'button:has-text("Add {m.group(1)} days")').first.click()
                confirmed = True
                time.sleep(3)
            except Exception as e:
                print(f"  · 选择器: {e}")

    time.sleep(4)
    shot(page, "renew_overview_after.png", "📄 续期后概览页")

    page_text = (page.evaluate("document.body ? document.body.innerText.toLowerCase() : ''") or "").lower()
    success_keywords = [
        "renewed",
        "extended",
        "续期成功",
        "已续期",
        "renewal successful",
        "successfully renewed",
        "claim successful",
    ]
    if any(kw in page_text for kw in success_keywords):
        print("✅ 检测到续期成功提示")
        send_tg("✅", "续期成功", f"服务器 {SERVER_ID} 已续期。")
        return True

    try:
        after_info = page.evaluate(_FIND_ACTION_JS)
        print(f"🔍 续期后按钮状态: {after_info}")
        if after_info and after_info.get("count") and not after_info.get("enabled"):
            print("✅ 续期按钮已重新禁用（通常表示已完成）")
            send_tg("✅", "续期成功", f"服务器 {SERVER_ID} 按钮已重新禁用。")
            return True
    except Exception:
        pass

    if confirmed:
        print("⚠️ 已点确认，结果待人工核对")
        send_tg("⚠️", "续期已操作，结果待确认", f"服务器 {SERVER_ID}")
        return True

    print("⚠️ 未检测到明确成功提示")
    send_tg("⚠️", "续期结果待确认", f"服务器 {SERVER_ID}")
    return False


def main() -> None:
    print("#" * 36)
    print("  Meowlix FreeGP Auto Renew")
    print("  Playwright + CDP Turnstile")
    print("#" * 36)

    if not EMAIL or not PASSWORD:
        print("❌ 请设置 Secrets: EMAIL / PASSWORD")
        raise SystemExit(1)

    proxy = None
    if IS_PROXY and PROXY_SERVER:
        try:
            host, port = "127.0.0.1", 1081
            if "://" in PROXY_SERVER:
                part = PROXY_SERVER.split("://", 1)[1]
                if ":" in part:
                    host, port_s = part.rsplit(":", 1)
                    port = int(port_s.split("/")[0])
            with socket.create_connection((host, port), timeout=2):
                proxy = {"server": PROXY_SERVER}
                print(f"🔗 代理可用: {PROXY_SERVER}")
        except Exception as e:
            print(f"⚠️ 代理不可用 ({e})，改用直连")
            proxy = None
    else:
        print("🌐 直连")

    with sync_playwright() as p:
        browser: Browser = p.chromium.launch(
            headless=False,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--window-size=1920,1080",
            ],
            proxy=proxy,
        )
        context: BrowserContext = browser.new_context(
            viewport={"width": 1920, "height": 1080},
            locale="en-US",
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/120.0.0.0 Safari/537.36"
            ),
        )
        page: Page = context.new_page()
        page.add_init_script(
            """
            Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
            window.chrome = { runtime: {} };
            Object.defineProperty(navigator, 'plugins', { get: () => [1, 2, 3, 4, 5] });
            Object.defineProperty(navigator, 'languages', { get: () => ['en-US', 'en'] });
            """
        )

        try:
            if not login(page):
                print("\n❌ 登录失败")
                send_tg("❌", "登录失败", "")
                raise SystemExit(1)

            send_tg("✅", "登录成功", "")
            check_and_power_on(page)
            do_renew(page)
            print("\n✅ 流程结束")
        except SystemExit:
            raise
        except Exception as e:
            print(f"❌ {e}")
            try:
                shot(page, "error.png", f"❌ {e}")
            except Exception:
                pass
            send_tg("❌", "脚本异常", str(e)[:200])
            raise SystemExit(1)
        finally:
            try:
                context.close()
                browser.close()
            except Exception:
                pass


if __name__ == "__main__":
    main()
