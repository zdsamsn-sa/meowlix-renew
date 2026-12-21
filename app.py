#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Meowlix FreeGP 自动登录 / 开机 / 续期
过盾: Patchright + deflare + 主世界 token 轮询/回调激活 + 鼠标轨迹兜底
"""

from __future__ import annotations

import os
import time
import math
import asyncio
import socket
from typing import Optional, Any

import requests
from patchright.async_api import async_playwright, Page, Browser, BrowserContext
from deflare import Solver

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


# ---------- 通知与截图 ----------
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


async def shot(page: Page, name: str, caption: str = "", push: bool = True) -> str:
    try:
        await page.screenshot(path=name, full_page=False)
        print(f"📷 截图: {name}")
        if push:
            send_tg_photo(name, caption or name)
        return name
    except Exception as e:
        print(f"⚠️ 截图失败 {name}: {e}")
        return ""


# ---------- 主世界 JS 求值辅助 ----------
async def eval_page(page: Page, script: str, arg: Any = None) -> Any:
    """优先在主世界执行，兼容 patchright 的 isolated_context 参数。"""
    try:
        if arg is not None:
            return await page.evaluate(script, arg, isolated_context=False)
        return await page.evaluate(script, isolated_context=False)
    except TypeError:
        if arg is not None:
            return await page.evaluate(script, arg)
        return await page.evaluate(script)


# ---------- Turnstile 相关 JS ----------
_EXPAND_JS = """
(() => {
    const iframes = document.querySelectorAll('iframe');
    iframes.forEach(f => {
        const s = f.src || '';
        if (s.includes('challenges.cloudflare.com') || s.includes('turnstile')) {
            f.style.width = '300px';
            f.style.height = '70px';
            f.style.minWidth = '300px';
            f.style.minHeight = '65px';
            f.style.visibility = 'visible';
            f.style.opacity = '1';
            f.style.pointerEvents = 'auto';
            let p = f.parentElement;
            for (let i = 0; i < 12 && p; i++) {
                try { p.style.overflow = 'visible'; p.style.zIndex = '2147483646'; } catch(e) {}
                p = p.parentElement;
            }
        }
    });
    document.querySelectorAll('.cf-turnstile, [data-sitekey]').forEach(el => {
        el.style.visibility = 'visible';
        el.style.opacity = '1';
        el.style.pointerEvents = 'auto';
    });
    const el = document.querySelector('iframe[src*="challenges.cloudflare.com"]')
            || document.querySelector('.cf-turnstile')
            || document.querySelector('[data-sitekey]');
    if (el) {
        try { el.scrollIntoView({ block: 'center', inline: 'center' }); } catch(e) {}
    }
    return true;
})()
"""

_GET_TOKEN_JS = """
(() => {
    let val = '';
    const inputs = document.querySelectorAll(
        'input[name="cf-turnstile-response"], textarea[name="cf-turnstile-response"]'
    );
    for (const i of inputs) {
        if (i && i.value && String(i.value).length > val.length) {
            val = String(i.value);
        }
    }
    if (!val && window.turnstile && typeof window.turnstile.getResponse === 'function') {
        try {
            const r = window.turnstile.getResponse();
            if (r) val = String(r);
        } catch(e) {}
    }
    return val;
})()
"""

_INJECT_TOKEN_JS = """
((tk) => {
    let filled = false;
    const inputs = document.querySelectorAll(
        'input[name="cf-turnstile-response"], textarea[name="cf-turnstile-response"]'
    );
    for (const el of inputs) {
        if (tk) el.value = tk;
        el.dispatchEvent(new Event('input', { bubbles: true }));
        el.dispatchEvent(new Event('change', { bubbles: true }));
        filled = true;
    }
    // 尝试触发常见回调
    const fns = [
        'turnstileCallback', 'onTurnstileSuccess', 'onTurnstileVerify',
        'turnstileSuccess', 'cfTurnstileCallback', 'onSuccess'
    ];
    for (const name of fns) {
        if (typeof window[name] === 'function') {
            try { window[name](tk); } catch(e) {}
        }
    }
    return { filled, tokenLen: tk ? tk.length : 0 };
})
"""


async def wait_for_turnstile_token(page: Page, timeout: int = 25) -> str:
    print(f"⏳ 等待 Turnstile token（最多 {timeout}s）...")
    loops = timeout * 2
    for i in range(loops):
        try:
            token = await eval_page(page, _GET_TOKEN_JS)
        except Exception:
            token = ""
        if token and len(token) > 20:
            print(f"✅ 已获取 Turnstile token，长度: {len(token)}（{i * 0.5:.1f}s）")
            return token
        await asyncio.sleep(0.5)
    print("❌ 等待 Turnstile token 超时，当前为空")
    return ""


async def inject_turnstile_token(page: Page, token: str) -> bool:
    try:
        res = await eval_page(page, _INJECT_TOKEN_JS, token)
        print(f"🧩 注入 token 结果: {res}")
        return bool(res and res.get("filled"))
    except Exception as e:
        print(f"⚠️ 注入 token 异常: {e}")
        return False


async def _is_turnstile_present(page: Page) -> bool:
    js = """
    (() => {
        if (document.querySelector('input[name="cf-turnstile-response"]')) return true;
        if (document.querySelector('.cf-turnstile, [data-sitekey]')) return true;
        for (const f of document.querySelectorAll('iframe')) {
            const s = f.src || '';
            if (s.includes('challenges.cloudflare.com') || s.includes('turnstile')) return true;
        }
        const body = (document.body && document.body.innerText) || '';
        return body.includes('Verify you are human') || body.includes('Success!');
    })()
    """
    try:
        if await eval_page(page, js):
            return True
    except Exception:
        pass
    for frame in page.frames:
        if "challenges.cloudflare.com" in frame.url:
            return True
    return False


# ---------- 鼠标轨迹点击兜底 ----------
async def human_click(page: Page, x: float, y: float, steps: int = 10) -> None:
    sx = max(1.0, x - 90 - (int(time.time() * 1000) % 50))
    sy = max(1.0, y - 45 - (int(time.time() * 1000) % 30))
    for i in range(steps + 1):
        t = i / steps
        cx = sx + (x - sx) * t
        cy = sy + (y - sy) * t + math.sin(t * math.pi) * 10
        await page.mouse.move(cx, cy)
        await asyncio.sleep(0.025)
    await asyncio.sleep(0.12)
    await page.mouse.click(x, y, delay=80)


async def fallback_click_turnstile(page: Page) -> bool:
    """通过 iframe bounding_box / frame_locator 兜底点击复选框。"""
    try:
        await eval_page(page, _EXPAND_JS)
    except Exception:
        pass
    await asyncio.sleep(0.5)

    # 1. 遍历 Cloudflare frame 直接点 checkbox / label
    for frame in page.frames:
        if "challenges.cloudflare.com" not in frame.url:
            continue
        for sel in ['input[type="checkbox"]', 'label', 'div[role="checkbox"]']:
            try:
                loc = frame.locator(sel).first
                if await loc.count() > 0 and await loc.is_visible():
                    await loc.click(timeout=3000)
                    print(f"  · frame 直接点击 {sel}")
                    await asyncio.sleep(2.0)
                    return True
            except Exception:
                continue

    # 2. 通过 iframe 外层 bounding_box 比例点击
    try:
        bbox = await eval_page(page, """
        (() => {
            const fs = document.querySelectorAll('iframe');
            for (const f of fs) {
                const s = f.src || '';
                if (s.includes('challenges.cloudflare.com') || s.includes('turnstile')) {
                    const r = f.getBoundingClientRect();
                    if (r.width > 50 && r.height > 30) {
                        return { left: r.left, top: r.top, width: r.width, height: r.height };
                    }
                }
            }
            const c = document.querySelector('.cf-turnstile, [data-sitekey]');
            if (c) {
                const r = c.getBoundingClientRect();
                if (r.width > 50 && r.height > 30) {
                    return { left: r.left, top: r.top, width: r.width, height: r.height };
                }
            }
            return null;
        })()
        """)
        if bbox:
            cx = bbox["left"] + max(24, bbox["width"] / 9)
            cy = bbox["top"] + bbox["height"] / 2
            print(f"  · bbox 鼠标轨迹点击 ({cx:.0f}, {cy:.0f})")
            await human_click(page, cx, cy)
            await asyncio.sleep(2.0)
            return True
    except Exception as e:
        print(f"  · bbox 兜底异常: {e}")

    return False


# ---------- Turnstile 总处理 ----------
async def handle_turnstile(page: Page, max_attempts: int = 4) -> str:
    """
    返回有效 token 字符串；失败返回空字符串。
    """
    print("🔍 处理 Cloudflare Turnstile (deflare + patchright)...")
    await asyncio.sleep(1.5)

    if not await _is_turnstile_present(page):
        print("ℹ️ 页面未检测到 Turnstile")
        # 再查一下是否存在已生成的 token
        return await wait_for_turnstile_token(page, timeout=2)

    # 先看是否已经有 token
    try:
        existing = await eval_page(page, _GET_TOKEN_JS)
        if existing and len(existing) > 20:
            print(f"✅ 进入时已有 token，长度: {len(existing)}")
            return existing
    except Exception:
        pass

    try:
        await eval_page(page, _EXPAND_JS)
    except Exception:
        pass
    await asyncio.sleep(0.6)

    for attempt in range(1, max_attempts + 1):
        print(f"🛡️ Turnstile 第 {attempt}/{max_attempts} 轮...")

        # 1. deflare 自动求解
        try:
            ok = await Solver.expectAndBypass(
                page,
                backend="patchright",
                wait_seconds=5,
                max_attempts=3,
            )
            print(f"  · deflare 返回: {ok}")
        except Exception as e:
            print(f"  · deflare 异常: {e}")

        # 2. 轮询等待真实 token
        token = await wait_for_turnstile_token(page, timeout=12)
        if token:
            await inject_turnstile_token(page, token)
            return token

        # 3. 如果无 token，尝试主世界触发回调 / 重新读取
        await inject_turnstile_token(page, "")
        await asyncio.sleep(1.5)
        token = await wait_for_turnstile_token(page, timeout=6)
        if token:
            await inject_turnstile_token(page, token)
            return token

        # 4. 鼠标轨迹兜底点击
        print("  · deflare 后仍无 token，尝试坐标/Frame 兜底点击...")
        if await fallback_click_turnstile(page):
            token = await wait_for_turnstile_token(page, timeout=12)
            if token:
                await inject_turnstile_token(page, token)
                return token

        if attempt in (2, 3):
            await shot(page, f"ts_round_{attempt}.png", f"Turnstile 第{attempt}轮", push=False)
        await asyncio.sleep(1.5)

    print("❌ Turnstile 多轮处理后仍无有效 token")
    return ""


# ---------- 登录表单填写 ----------
async def fill_login_form(page: Page, email: str, password: str) -> bool:
    print("📝 开始填写登录表单...")

    # 定位密码框
    pwd_loc = page.locator('input[type="password"]').first
    if await pwd_loc.count() == 0:
        print("❌ 未找到密码框")
        return False

    # 定位邮箱/用户名框：排除 password / hidden / checkbox
    email_loc = page.locator(
        'input[type="email"], '
        'input[name="email"], '
        'input[name="username"], '
        'input[placeholder*="email" i], '
        'input[placeholder*="user" i], '
        'input[type="text"]'
    ).first
    if await email_loc.count() == 0:
        print("❌ 未找到邮箱/用户名框")
        return False

    try:
        # 先填邮箱
        await email_loc.scroll_into_view_if_needed()
        await email_loc.click(timeout=5000)
        await email_loc.fill("")
        await asyncio.sleep(0.15)
        await email_loc.fill(email)
        await asyncio.sleep(0.15)

        # 再填密码
        await pwd_loc.click(timeout=5000)
        await pwd_loc.fill("")
        await asyncio.sleep(0.15)
        await pwd_loc.fill(password)
        await asyncio.sleep(0.2)

        # 校验
        ev = await email_loc.input_value()
        pv = await pwd_loc.input_value()
        print(f"🔎 校验: email={ev!r}, pwd_len={len(pv)}")

        if ev != email or password in ev:
            print("⚠️ 邮箱值异常，JS 强制重填...")
            js = """
            ((email, password) => {
                const inputs = Array.from(document.querySelectorAll('input'));
                const visible = inputs.filter(el => {
                    const t = (el.type || 'text').toLowerCase();
                    if (['hidden','submit','button','checkbox','radio','file'].includes(t)) return false;
                    const r = el.getBoundingClientRect();
                    return r.width > 0 && r.height > 0;
                });
                const pwd = visible.find(el => (el.type || '').toLowerCase() === 'password');
                let mail = visible.find(el => (el.type || '').toLowerCase() === 'email');
                if (!mail) {
                    mail = visible.find(el => {
                        const ph = (el.placeholder || '').toLowerCase();
                        const n = (el.name || '').toLowerCase();
                        return ph.includes('email') || ph.includes('user') || n.includes('email') || n.includes('user');
                    });
                }
                if (!mail) {
                    mail = visible.find(el => (el.type || '').toLowerCase() === 'text');
                }
                function setVal(el, val) {
                    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
                    el.focus();
                    if (setter) setter.call(el, val); else el.value = val;
                    el.dispatchEvent(new Event('input', { bubbles: true }));
                    el.dispatchEvent(new Event('change', { bubbles: true }));
                    el.dispatchEvent(new Event('keyup', { bubbles: true }));
                }
                if (mail) setVal(mail, email);
                if (pwd) setVal(pwd, password);
                return {
                    ok: !!(mail && pwd),
                    email: mail ? mail.value : '',
                    pwdLen: pwd ? pwd.value.length : 0
                };
            })
            """
            res = await eval_page(page, js, [email, password])
            print(f"🔎 JS 重填结果: {res}")
            if not (res and res.get("ok") and res.get("email") == email):
                return False

        if await pwd_loc.input_value() != password:
            # 再次用 Playwright 填密码
            await pwd_loc.fill("")
            await pwd_loc.fill(password)

        print("✅ 已填账号密码并校验通过")
        return True
    except Exception as e:
        print(f"⚠️ 填表异常: {e}")
        return False


async def _get_submit_button(page: Page):
    selectors = [
        'button[type="submit"]',
        'button:has-text("Sign in")',
        'button:has-text("Login")',
        'button:has-text("Log in")',
        'button:has-text("登录")',
        'input[type="submit"]',
    ]
    for sel in selectors:
        loc = page.locator(sel).first
        try:
            if await loc.count() > 0 and await loc.is_visible():
                return loc
        except Exception:
            continue
    return None


async def _click_sign_in(page: Page) -> bool:
    btn = await _get_submit_button(page)
    if btn is not None:
        try:
            await btn.scroll_into_view_if_needed()
            await btn.click(timeout=5000)
            print("✅ 已点击 Sign in")
            return True
        except Exception as e:
            print(f"⚠️ 点击 Sign in 异常: {e}")
    try:
        await page.keyboard.press("Enter")
        print("⌨️ 回车提交")
        return True
    except Exception:
        return False


# ---------- 登录流程 ----------
async def login(page: Page) -> bool:
    print(f"🌐 打开登录页: {LOGIN_URL}")
    await page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=60000)
    await asyncio.sleep(4)

    for i in range(30):
        if await page.locator('input[type="password"]').count() > 0:
            print(f"✅ 密码框出现（{i + 1}s）")
            break
        await asyncio.sleep(1)
    else:
        await shot(page, "login_wait.png", "⚠️ 等待登录表单超时")
        return False

    if not await fill_login_form(page, EMAIL, PASSWORD):
        await shot(page, "login_no_form.png", "❌ 填表失败")
        return False

    await asyncio.sleep(1.5)

    # 过盾并拿到 token
    token = ""
    if await _is_turnstile_present(page):
        token = await handle_turnstile(page)
        if not token:
            await shot(page, "login_turnstile_fail.png", "❌ 未获取到 Turnstile token")
            return False
    else:
        print("ℹ️ 登录页初始无 Turnstile")

    print("🖱️ 提交登录...")
    await _click_sign_in(page)
    await asyncio.sleep(3)

    # 提交后处理：可能再次出现 Turnstile / 按钮卡住
    for retry in range(1, 4):
        url = page.url.lower()
        if "/auth/login" not in url:
            break

        has_ts = await _is_turnstile_present(page)
        cur_token = await wait_for_turnstile_token(page, timeout=2)

        if has_ts and (not cur_token or len(cur_token) <= 20):
            print(f"🔐 提交后第 {retry} 次处理 Turnstile...")
            token = await handle_turnstile(page)
            if not token:
                print("⚠️ 仍未拿到 token，刷新登录页重试")
                await page.reload(wait_until="domcontentloaded")
                await asyncio.sleep(4)
                if await page.locator('input[type="password"]').count() == 0:
                    continue
                await fill_login_form(page, EMAIL, PASSWORD)
                token = await handle_turnstile(page)

            if token:
                await inject_turnstile_token(page, token)
                print("🖱️ token 就绪，再次提交...")
                await _click_sign_in(page)
                await asyncio.sleep(3)
            else:
                await shot(page, f"login_ts_retry_{retry}.png", f"❌ 第{retry}次无 token")
        else:
            # token 可能有，但没提交成功，再点一次
            if cur_token and len(cur_token) > 20:
                await inject_turnstile_token(page, cur_token)
                await _click_sign_in(page)
                await asyncio.sleep(3)
            else:
                await asyncio.sleep(2)

    print("⏳ 等待登录成功...")
    for _ in range(30):
        await asyncio.sleep(1)
        url = page.url.lower()
        body_text = (await eval_page(
            page,
            "(() => (document.body && document.body.innerText) || '')()"
        ) or "").lower()

        if any(k in body_text for k in (
            "invalid credentials", "incorrect password",
            "invalid email or password", "these credentials do not match",
        )):
            print("❌ 账号或密码错误")
            await shot(page, "login_bad.png", "❌ Invalid credentials")
            return False

        if "/auth/login" in url:
            if "success!" in body_text:
                tok = await wait_for_turnstile_token(page, timeout=2)
                if tok:
                    await inject_turnstile_token(page, tok)
                await _click_sign_in(page)
                await asyncio.sleep(2)
            continue

        if any(k in url for k in ("/server", "/account", "/dashboard")):
            print(f"✅ 登录成功: {page.url}")
            return True
        if any(k in body_text for k in ("sign out", "logout", "dashboard", "your servers")):
            print(f"✅ 登录成功: {page.url}")
            return True

    print(f"❌ 登录超时: {page.url}")
    await shot(page, "login_failed.png", "❌ 登录超时")
    return False


# ---------- 开机 ----------
async def check_and_power_on(page: Page) -> None:
    print(f"\n🖥️ 服务器页: {SERVER_URL}")
    await page.goto(SERVER_URL, wait_until="domcontentloaded", timeout=60000)
    await asyncio.sleep(5)
    await shot(page, "server_page.png", "🖥️ 服务器 Overview", push=False)

    body = (await eval_page(
        page,
        "(() => (document.body && document.body.innerText) || '')()"
    ) or "").lower()
    offline = any(k in body for k in ("offline", "stopped", "installing", "离线"))
    online = any(k in body for k in ("online", "running", "starting", "在线"))
    print(f"状态启发式 online={online} offline={offline}")

    if online and not offline:
        print("✅ 在线，跳过开机")
        return

    js_click = """
    (() => {
        const names = ['Start', 'Power On', '开机', 'Start Server'];
        const els = Array.from(document.querySelectorAll('button, a, [role="button"]'));
        for (const el of els) {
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
    try:
        name = await eval_page(page, js_click)
        if name:
            print(f"✅ 开机: {name}")
            await asyncio.sleep(6)
            await shot(page, "after_start.png", f"⚡ 已点开机 {name}", push=False)
            send_tg("⚡", "已尝试开机", str(name))
            return
    except Exception as e:
        print(f"  Start JS: {e}")

    for name in ["Start", "Power On", "开机", "Start Server"]:
        try:
            btn = page.locator(f'button:has-text("{name}")').first
            if await btn.count() > 0 and await btn.is_visible():
                await btn.click()
                print(f"✅ 开机: {name}")
                await asyncio.sleep(6)
                await shot(page, "after_start.png", f"⚡ 已点开机 {name}", push=False)
                send_tg("⚡", "已尝试开机", name)
                return
        except Exception:
            continue

    print("⚠️ 未找到 Start 按钮")
    await shot(page, "no_start.png", "⚠️ 未找到开机按钮", push=True)


# ---------- 续期 ----------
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
        if (words.includes(t) || /^add\\s+\\d+\\s+days?$/i.test(t)) {
            el.click();
            return { clicked: true, text: t };
        }
    }
    return { clicked: false };
})()
"""


async def do_renew(page: Page) -> bool:
    print(f"\n🔄 前往服务器概览页执行续期: {SERVER_URL}")
    await page.goto(SERVER_URL, wait_until="domcontentloaded", timeout=60000)
    await asyncio.sleep(4)

    if "/auth/login" in page.url.lower():
        print("❌ 会话已过期，请重新登录")
        await shot(page, "renew_session_expired.png", "❌ 续期时会话过期", push=True)
        return False

    await shot(page, "renew_overview_before.png", "📄 续期前概览页", push=False)

    try:
        info = await eval_page(page, _FIND_RENEW_JS)
        print(f"🔍 Renew 按钮检测: {info}")
    except Exception as e:
        print(f"⚠️ 检测 Renew 按钮失败: {e}")
        info = None

    if not info or not info.get("count"):
        print("ℹ️ 未找到 Renew 按钮。可能未进入续期窗口（到期前3天），或需 Discord Boost。")
        send_tg("ℹ️", "未找到续期按钮", f"服务器 {SERVER_ID} 可能未进入续期窗口。")
        await shot(page, "renew_no_button.png", "ℹ️ 未找到 Renew 按钮")
        return False

    if not info.get("enabled"):
        print("⏳ Renew 按钮存在但被禁用（尚未进入续期窗口）。")
        send_tg("⏳", "续期按钮不可用", "尚未进入续期窗口，请在到期前3天内重试。")
        return False

    print("🖱️ 点击 Renew 按钮...")
    clicked = await eval_page(page, _CLICK_RENEW_JS)
    print(f"  · JS 点击结果: {clicked}")

    if not clicked or not clicked.get("clicked"):
        print("❌ 未能点击 Renew 按钮")
        await shot(page, "renew_click_fail.png", "❌ 点击 Renew 失败")
        return False

    await asyncio.sleep(2.5)

    if await _is_turnstile_present(page):
        print("🔐 续期点击后触发 Turnstile，处理中...")
        token = await handle_turnstile(page)
        if token:
            await inject_turnstile_token(page, token)
        else:
            print("⚠️ 续期 Turnstile 未通过，但继续检查确认弹窗/结果")

    for _ in range(3):
        res = await eval_page(page, _CLICK_CONFIRM_JS)
        print(f"  · 确认弹窗点击: {res}")
        if res and res.get("clicked"):
            await asyncio.sleep(3)
            break
        await asyncio.sleep(0.5)

    await asyncio.sleep(5)
    await shot(page, "renew_overview_after.png", "📄 续期后概览页")

    page_text = (await eval_page(
        page,
        "(() => (document.body && document.body.innerText) || '')()"
    ) or "").lower()
    success_keywords = [
        "renewed", "extended", "续期成功", "已续期",
        "renewal successful", "successfully renewed",
    ]
    if any(kw in page_text for kw in success_keywords):
        print("✅ 检测到续期成功提示。")
        send_tg("✅", "续期成功", f"服务器 {SERVER_ID} 已续期。")
        return True

    try:
        after_info = await eval_page(page, _FIND_RENEW_JS)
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
async def main() -> None:
    print("#" * 36)
    print("  Meowlix FreeGP Auto Renew (Patchright + deflare)")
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

    async with async_playwright() as p:
        browser: Browser = await p.chromium.launch(
            headless=False,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
                "--disable-dev-shm-usage",
            ],
            proxy=proxy,
        )
        context: BrowserContext = await browser.new_context(
            no_viewport=True,
            locale="en-US",
        )
        page: Page = await context.new_page()

        try:
            if not await login(page):
                print("\n❌ 登录失败")
                send_tg("❌", "登录失败", "")
                raise SystemExit(1)

            send_tg("✅", "登录成功", "")
            await check_and_power_on(page)
            await do_renew(page)
            print("\n✅ 流程结束")
        except SystemExit:
            raise
        except Exception as e:
            print(f"\n❌ 异常: {e}")
            try:
                await shot(page, "error.png", f"❌ {str(e)[:200]}")
            except Exception:
                pass
            send_tg("❌", "脚本异常", str(e)[:200])
            raise SystemExit(1)
        finally:
            try:
                await context.close()
            except Exception:
                pass
            try:
                await browser.close()
            except Exception:
                pass


if __name__ == "__main__":
    asyncio.run(main())
