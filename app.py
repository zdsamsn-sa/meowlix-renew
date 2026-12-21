#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Meowlix FreeGP 自动登录 / 开机 / 续期
过盾: Playwright + CDP 轨迹 + FrameLocator 穿透多层 iframe / Shadow DOM
"""

from __future__ import annotations

import os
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


# ---------- Telegram 通知 ----------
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


# ---------- CDP 拟人化点击 ----------
def cdp_human_click(page: Page, target_x: float, target_y: float, steps: int = 12) -> None:
    """通过 CDP 发送带轨迹的鼠标移动 + 点击，提升事件熵值"""
    cdp = page.context.new_cdp_session(page)
    start_x = target_x - 100 - (int(time.time() * 1000) % 60)
    start_y = target_y - 50 - (int(time.time() * 1000) % 35)

    for i in range(steps + 1):
        t = i / steps
        cx = start_x + (target_x - start_x) * t
        cy = start_y + (target_y - start_y) * t + math.sin(t * math.pi) * 15
        cdp.send("Input.dispatchMouseEvent", {
            "type": "mouseMoved",
            "x": round(cx, 1),
            "y": round(cy, 1),
            "button": "none",
            "buttons": 0,
        })
        time.sleep(0.02)

    time.sleep(0.12)
    cdp.send("Input.dispatchMouseEvent", {
        "type": "mousePressed",
        "x": target_x,
        "y": target_y,
        "button": "left",
        "buttons": 1,
        "clickCount": 1,
    })
    time.sleep(0.08)
    cdp.send("Input.dispatchMouseEvent", {
        "type": "mouseReleased",
        "x": target_x,
        "y": target_y,
        "button": "left",
        "buttons": 0,
        "clickCount": 1,
    })


# ---------- Turnstile 状态与求解 ----------
_SOLVED_JS = """
(() => {
    const i = document.querySelector('input[name="cf-turnstile-response"]');
    if (i && i.value && String(i.value).length > 20) return true;
    const body = (document.body && document.body.innerText) || '';
    if (body.includes('Success!')) return true;
    return false;
})()
"""

_EXISTS_JS = """
(() => {
    if (document.querySelector('input[name="cf-turnstile-response"]')) return true;
    if (document.querySelector('.cf-turnstile, [data-sitekey]')) return true;
    const ifr = document.querySelectorAll('iframe');
    for (const f of ifr) {
        const s = f.src || '';
        if (s.includes('challenges.cloudflare.com') || s.includes('turnstile')) return true;
    }
    const body = (document.body && document.body.innerText) || '';
    return body.includes('Verify you are human') || body.includes('Success!');
})()
"""


def is_turnstile_present(page: Page) -> bool:
    try:
        if page.evaluate(_EXISTS_JS):
            return True
    except Exception:
        pass
    for frame in page.frames:
        if "challenges.cloudflare.com" in frame.url:
            return True
    return False


def is_turnstile_solved(page: Page) -> bool:
    try:
        if page.evaluate(_SOLVED_JS):
            return True
    except Exception:
        pass
    for frame in page.frames:
        try:
            # 在 Turnstile 的 iframe 内检查成功状态或隐藏 token
            if "challenges.cloudflare.com" in frame.url:
                body = frame.evaluate("() => (document.body && document.body.innerText) || ''")
                if "Success!" in body or "Success" in body:
                    return True
        except Exception:
            continue
    return False


def _solve_via_frame_locator(page: Page) -> bool:
    """方案 A：通过 FrameLocator 穿透嵌套 iframe + closed shadow root"""
    print("  [A] 尝试 FrameLocator 穿透复选框...")
    # 覆盖单层 iframe、双层嵌套 iframe、以及直接 checkbox
    candidates = [
        'iframe[src*="challenges.cloudflare.com"] >> input[type="checkbox"]',
        'iframe[src*="challenges.cloudflare.com"] >> iframe >> input[type="checkbox"]',
        'iframe[src*="challenges.cloudflare.com"] >> iframe >> label',
        '[data-sitekey] iframe >> input[type="checkbox"]',
    ]
    for sel in candidates:
        try:
            loc = page.locator(sel).first
            loc.wait_for(state="visible", timeout=3000)
            loc.scroll_into_view_if_needed()
            time.sleep(0.2)
            loc.click(timeout=3000)
            print(f"  ✅ 命中并点击: {sel}")
            time.sleep(2.5)
            return True
        except Exception:
            continue

    # 遍历所有 challenges.cloudflare.com 子 frame
    for frame in page.frames:
        if "challenges.cloudflare.com" not in frame.url:
            continue
        for inner_sel in ['input[type="checkbox"]', 'label']:
            try:
                loc = frame.locator(inner_sel).first
                if loc.count() > 0 and loc.is_visible():
                    loc.click(timeout=3000)
                    print(f"  ✅ 通过 frame 直接点击 {inner_sel}")
                    time.sleep(2.5)
                    return True
            except Exception:
                continue
    return False


def _get_widget_bbox(page: Page) -> Optional[dict]:
    """定位 Turnstile 外层容器/iframe 的 bounding box"""
    js = """
    (() => {
        const iframes = document.querySelectorAll('iframe');
        for (const f of iframes) {
            const s = f.src || '';
            if (s.includes('challenges.cloudflare.com') || s.includes('turnstile')) {
                const r = f.getBoundingClientRect();
                if (r.width > 50 && r.height > 30) {
                    return { left: r.left, top: r.top, width: r.width, height: r.height };
                }
            }
        }
        // 兜底：外层 widget 容器
        const container = document.querySelector('.cf-turnstile, [data-sitekey]');
        if (container) {
            const r = container.getBoundingClientRect();
            if (r.width > 50 && r.height > 30) {
                return { left: r.left, top: r.top, width: r.width, height: r.height };
            }
        }
        return null;
    })()
    """
    try:
        return page.evaluate(js)
    except Exception:
        return None


def _solve_via_bbox(page: Page) -> bool:
    """方案 B：通过 Playwright 的 bounding_box + 比例坐标点击"""
    print("  [B] 尝试 iframe 外包容器 bounding-box 点击...")
    try:
        page.evaluate("""() => {
            const el = document.querySelector('iframe[src*="challenges.cloudflare.com"]')
                    || document.querySelector('.cf-turnstile');
            if (el) el.scrollIntoView({ block: 'center', inline: 'center' });
        }""")
    except Exception:
        pass
    time.sleep(0.5)

    bbox = _get_widget_bbox(page)
    if not bbox:
        print("  · 仍未获取到 bbox")
        return False

    # 复选框位于 widget 左侧偏内，比例约为 width/9 或左侧 24~30px
    click_x = bbox["left"] + max(24, bbox["width"] / 9)
    click_y = bbox["top"] + bbox["height"] / 2
    print(f"  · bbox={bbox}, 点击({click_x:.0f}, {click_y:.0f})")

    cdp_human_click(page, click_x, click_y)
    time.sleep(2.5)
    return True


def _solve_via_solve_captcha(page: Page) -> bool:
    """方案 C：SeleniumBase 集成接口兜底"""
    print("  [C] 尝试 sb.solve_captcha() / 内置求解器...")
    if hasattr(page, "solve_captcha"):
        try:
            page.solve_captcha()
            time.sleep(2.5)
            return True
        except Exception:
            pass
    return False


def handle_turnstile(page: Page, max_attempts: int = 6) -> bool:
    """逐层尝试过盾：A(FrameLocator) → B(BBox点击) → C(内置求解器)"""
    print("🔍 处理 Cloudflare Turnstile...")
    time.sleep(1.5)

    if not is_turnstile_present(page):
        print("ℹ️ 未检测到 Turnstile 标记")
        return True
    if is_turnstile_solved(page):
        print("✅ 进入时已通过")
        return True

    for attempt in range(1, max_attempts + 1):
        if is_turnstile_solved(page):
            print(f"✅ Turnstile 通过（第 {attempt} 轮前）")
            return True

        print(f"🖱️ 第 {attempt}/{max_attempts} 轮过盾...")

        # 层 1：穿透嵌套 FrameLocator（最精准，优先使用）
        if _solve_via_frame_locator(page):
            for _ in range(10):
                time.sleep(0.5)
                if is_turnstile_solved(page):
                    print("✅ FrameLocator 过盾成功")
                    return True

        # 层 2：通过 Playwright 获取 iframe 的 bounding_box 后使用比例坐标点击
        if _solve_via_bbox(page):
            for _ in range(10):
                time.sleep(0.5)
                if is_turnstile_solved(page):
                    print("✅ BBox 比例点击过盾成功")
                    return True

        # 层 3：后备求解器
        if _solve_via_solve_captcha(page):
            if is_turnstile_solved(page):
                print("✅ 求解器过盾成功")
                return True

        if attempt in (2, 4):
            shot(page, f"ts_round_{attempt}.png", f"Turnstile 第{attempt}轮", push=False)

    print("❌ Turnstile 多轮尝试仍未通过")
    return is_turnstile_solved(page)


# ---------- 表单填写与登录 ----------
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
        if (setter) setter.call(el, val); else el.value = val;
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
        if (t === 'email' || ph.includes('email') || ph.includes('user') ||
            n.includes('email') || n.includes('user')) emailEl = el;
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
    try:
        result = page.evaluate(_FILL_JS, [email, password])
        print(f"📝 JS 填写: {result}")
        if result and result.get("ok"):
            return True
    except Exception as e:
        print(f"⚠️ JS 填表异常: {e}")

    # Playwright 回退
    try:
        email_loc = page.locator('input[type="email"], input[type="text"], input[name="username"], input[name="email"]').first
        if email_loc.count() > 0:
            email_loc.click()
            email_loc.fill(email)
        pwd_loc = page.locator('input[type="password"]').first
        if pwd_loc.count() > 0:
            pwd_loc.click()
            pwd_loc.fill(password)
            return True
    except Exception as e:
        print(f"⚠️ Playwright 填表异常: {e}")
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

    print("🛡️ 检查并处理 Turnstile...")
    if is_turnstile_present(page):
        if not handle_turnstile(page):
            shot(page, "login_turnstile_fail.png", "❌ 登录页 Turnstile 失败")
            return False

    print("🖱️ 提交登录...")
    _click_sign_in(page)
    time.sleep(3)

    if is_turnstile_present(page) and not is_turnstile_solved(page):
        print("🔐 提交后再次出现 Turnstile，处理中...")
        if not handle_turnstile(page):
            shot(page, "login_turnstile_after_submit.png", "❌ 提交后 Turnstile 失败")
            return False
        _click_sign_in(page)
        time.sleep(2)

    print("⏳ 等待登录成功...")
    for _ in range(30):
        time.sleep(1)
        url = page.url.lower()
        body_text = page.evaluate("document.body ? document.body.innerText.toLowerCase() : ''")

        if any(k in body_text for k in (
            "invalid credentials", "incorrect password",
            "invalid email or password", "these credentials do not match",
        )):
            print("❌ 账号或密码错误")
            shot(page, "login_bad.png", "❌ Invalid credentials")
            return False

        if "/auth/login" in url:
            if "success!" in body_text:
                print("⏳ 盾已 Success，再次提交...")
                _click_sign_in(page)
                time.sleep(2)
            continue

        if any(k in url for k in ("/server", "/account", "/dashboard")):
            print(f"✅ 登录成功: {page.url}")
            return True
        if any(k in body_text for k in ("sign out", "logout", "dashboard", "your servers")):
            print(f"✅ 登录成功: {page.url}")
            return True

    print(f"❌ 登录超时: {page.url}")
    shot(page, "login_failed.png", "❌ 登录超时")
    return False


# ---------- 开机与续期 ----------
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

    body = page.evaluate("document.body ? document.body.innerText.toLowerCase() : ''")
    offline = any(k in body for k in ("offline", "stopped", "installing", "离线"))
    online = any(k in body for k in ("online", "running", "starting", "在线"))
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

    print("⚠️ 未找到 Start 按钮")
    shot(page, "no_start.png", "⚠️ 未找到开机按钮", push=True)


_FIND_RENEW_JS = """
(() => {
    function visible(el) {
        const r = el.getBoundingClientRect();
        return r.width > 0 && r.height > 0;
    }
    const els = Array.from(document.querySelectorAll('button, a, [role="button"]'));
    const found = [];
    for (const el of els) {
        if (!visible(el)) continue;
        const txt = (el.innerText || el.textContent || '').trim().replace(/\\s+/g, ' ');
        const low = txt.toLowerCase();
        if (low === 'renew' || (low.includes('renew') && !low.includes(' in ') && !low.includes('renew in'))) {
            const disabled = !!(
                el.disabled ||
                el.getAttribute('disabled') !== null ||
                el.getAttribute('aria-disabled') === 'true' ||
                el.classList.contains('disabled')
            );
            found.push({ text: txt, disabled, tag: el.tagName.toLowerCase() });
        }
    }
    return { count: found.length, enabled: found.some(x => !x.disabled), items: found };
})()
"""

_CLICK_RENEW_JS = """
(() => {
    function visible(el) {
        const r = el.getBoundingClientRect();
        return r.width > 0 && r.height > 0;
    }
    const els = Array.from(document.querySelectorAll('button, a, [role="button"]'));
    for (const el of els) {
        if (!visible(el)) continue;
        const txt = (el.innerText || el.textContent || '').trim().replace(/\\s+/g, ' ');
        const low = txt.toLowerCase();
        if (low === 'renew' || (low.includes('renew') && !low.includes(' in ') && !low.includes('renew in'))) {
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
    }
    return { clicked: false };
})()
"""

_CLICK_CONFIRM_JS = """
(() => {
    const words = ['confirm', 'yes', 'renew', 'ok', 'continue', '确认', '确定', '继续'];
    const els = Array.from(document.querySelectorAll('button, a, [role="button"]'));
    for (const el of els) {
        const r = el.getBoundingClientRect();
        if (r.width === 0 || r.height === 0) continue;
        if (el.disabled || el.getAttribute('aria-disabled') === 'true') continue;
        const t = (el.innerText || el.textContent || '').trim().toLowerCase();
        if (words.includes(t)) {
            el.click();
            return { clicked: true, text: t };
        }
    }
    return { clicked: false };
})()
"""


def do_renew(page: Page) -> bool:
    print(f"\n🔄 前往服务器概览页执行续期: {SERVER_URL}")
    page.goto(SERVER_URL, wait_until="domcontentloaded", timeout=60000)
    time.sleep(4)

    if "/auth/login" in page.url.lower():
        print("❌ 会话已过期，请重新登录")
        shot(page, "renew_session_expired.png", "❌ 续期时会话过期", push=True)
        return False

    shot(page, "renew_overview_before.png", "📄 续期前概览页", push=False)

    try:
        info = page.evaluate(_FIND_RENEW_JS)
        print(f"🔍 Renew 按钮检测: {info}")
    except Exception as e:
        print(f"⚠️ 检测 Renew 按钮失败: {e}")
        info = None

    if not info or not info.get("count"):
        print("ℹ️ 未找到 Renew 按钮。可能未进入续期窗口（到期前3天），或需 Discord Boost。")
        send_tg("ℹ️", "未找到续期按钮", f"服务器 {SERVER_ID} 可能未进入续期窗口。")
        shot(page, "renew_no_button.png", "ℹ️ 未找到 Renew 按钮")
        return False

    if not info.get("enabled"):
        print("⏳ Renew 按钮存在但被禁用（尚未进入续期窗口）。")
        send_tg("⏳", "续期按钮不可用", "尚未进入续期窗口，请在到期前3天内重试。")
        return False

    print("🖱️ 点击 Renew 按钮...")
    clicked = page.evaluate(_CLICK_RENEW_JS)
    print(f"  · JS 点击结果: {clicked}")

    if not clicked or not clicked.get("clicked"):
        print("❌ 未能点击 Renew 按钮")
        shot(page, "renew_click_fail.png", "❌ 点击 Renew 失败")
        return False

    time.sleep(2.5)

    if is_turnstile_present(page) and not is_turnstile_solved(page):
        print("🔐 续期点击后触发 Turnstile，处理中...")
        if not handle_turnstile(page):
            print("⚠️ 续期 Turnstile 未通过，但继续检查确认弹窗/结果")

    for _ in range(2):
        res = page.evaluate(_CLICK_CONFIRM_JS)
        print(f"  · 确认弹窗点击: {res}")
        if res and res.get("clicked"):
            time.sleep(3)
            break
        time.sleep(0.5)

    time.sleep(5)
    shot(page, "renew_overview_after.png", "📄 续期后概览页")

    page_text = (page.evaluate("document.body ? document.body.innerText.toLowerCase() : ''") or "").lower()
    success_keywords = [
        "renewed", "extended", "续期成功", "已续期",
        "renewal successful", "successfully renewed",
    ]
    if any(kw in page_text for kw in success_keywords):
        print("✅ 检测到续期成功提示。")
        send_tg("✅", "续期成功", f"服务器 {SERVER_ID} 已续期。")
        return True

    try:
        after_info = page.evaluate(_FIND_RENEW_JS)
        print(f"🔍 续期后按钮状态: {after_info}")
        if after_info and after_info.get("count") and not after_info.get("enabled"):
            print("✅ Renew 按钮已重新禁用（通常表示续期已完成）。")
            send_tg("✅", "续期成功", f"服务器 {SERVER_ID} Renew 按钮已重新禁用。")
            return True
    except Exception:
        pass

    print("⚠️ 未检测到明确成功提示，续期结果待确认。")
    send_tg("⚠️", "续期结果待确认", f"服务器 {SERVER_ID} 续期操作已执行，请手动检查。")
    return False


# ---------- 主流程 ----------
def main() -> None:
    print("#" * 36)
    print("  Meowlix FreeGP Auto Renew (Playwright + CDP)")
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

        page.add_init_script("""
            Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
            window.chrome = { runtime: {} };
            Object.defineProperty(navigator, 'plugins', { get: () => [1, 2, 3, 4, 5] });
            Object.defineProperty(navigator, 'languages', { get: () => ['en-US', 'en'] });
        """)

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
            print(f"\n❌ 异常: {e}")
            try:
                shot(page, "error.png", f"❌ {str(e)[:200]}")
            except Exception:
                pass
            send_tg("❌", "脚本异常", str(e)[:200])
            raise SystemExit(1)
        finally:
            try:
                context.close()
            except Exception:
                pass
            try:
                browser.close()
            except Exception:
                pass


if __name__ == "__main__":
    main()
