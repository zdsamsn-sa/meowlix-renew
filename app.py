#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Meowlix FreeGP 自动登录 / 开机 / 续期
修复: Token 注入后回调触发、隐藏域位置/字段名兼容、提交前校验
"""

from __future__ import annotations

import os
import time
import math
import asyncio
import socket
from typing import Any

import requests
from patchright.async_api import async_playwright, Page, BrowserContext
from deflare import Solver
from patchright_turnstile import solve_turnstile, watch_turnstile

# ---------- 配置 ----------
EMAIL = os.environ.get("EMAIL", "").strip()
PASSWORD = os.environ.get("PASSWORD", "").strip()
SERVER_ID = os.environ.get("SERVER_ID", "1161ba23").strip()
TG_BOT_TOKEN = os.environ.get("TG_BOT_TOKEN", "").strip()
TG_CHAT_ID = os.environ.get("TG_CHAT_ID", "").strip()
PEAK_API_KEY = os.environ.get("PEAK_API_KEY", "").strip()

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
    try:
        if arg is not None:
            return await page.evaluate(script, arg, isolated_context=False)
        return await page.evaluate(script, isolated_context=False)
    except TypeError:
        if arg is not None:
            return await page.evaluate(script, arg)
        return await page.evaluate(script)


# ---------- Turnstile 相关 JS（增强版） ----------
_GET_TOKEN_JS = """
(() => {
    let val = '';
    const inputs = document.querySelectorAll(
        'input[name="cf-turnstile-response"], textarea[name="cf-turnstile-response"], input[name="g-recaptcha-response"]'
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

# 注入 token + 自动触发回调 + 确保隐藏域在 form 内
_INJECT_TOKEN_JS = """
((tk) => {
    let filled = false;
    let callbackTriggered = false;
    let movedToForm = false;

    // 1. 写入所有可能的隐藏域
    const names = ['cf-turnstile-response', 'g-recaptcha-response'];
    for (const name of names) {
        const inputs = document.querySelectorAll(`input[name="${name}"], textarea[name="${name}"]`);
        for (const el of inputs) {
            if (tk) el.value = tk;
            el.dispatchEvent(new Event('input', { bubbles: true }));
            el.dispatchEvent(new Event('change', { bubbles: true }));
            filled = true;

            // 确保隐藏域在 form 内
            if (!el.closest('form')) {
                const form = document.querySelector('form');
                if (form) {
                    form.appendChild(el);
                    movedToForm = true;
                }
            }
        }
    }

    // 2. 自动发现并触发 data-callback 指定的回调
    const widget = document.querySelector('[data-callback]');
    if (widget) {
        const cbName = widget.getAttribute('data-callback');
        if (cbName && typeof window[cbName] === 'function') {
            try { window[cbName](tk); callbackTriggered = true; } catch(e) {}
        }
    }

    // 3. 尝试常见的全局回调名（覆盖 React/Vue 的 onVerify/onSuccess）
    const globalFns = [
        'turnstileCallback', 'onTurnstileSuccess', 'onTurnstileVerify',
        'turnstileSuccess', 'cfTurnstileCallback', 'onSuccess',
        'onVerify', 'turnstileOnSuccess'
    ];
    for (const name of globalFns) {
        if (typeof window[name] === 'function') {
            try { window[name](tk); callbackTriggered = true; } catch(e) {}
        }
    }

    // 4. 派发一个自定义事件，通知框架状态更新
    try {
        window.dispatchEvent(new CustomEvent('turnstile:success', { detail: { token: tk } }));
    } catch(e) {}

    return { filled, callbackTriggered, movedToForm, tokenLen: tk ? tk.length : 0 };
})
"""

# 提交前校验：模拟表单序列化，检查 token 是否会被携带
_VALIDATE_FORM_TOKEN_JS = """
(() => {
    const form = document.querySelector('form');
    if (!form) return { ok: false, reason: 'no-form' };

    const formData = new FormData(form);
    const cf = formData.get('cf-turnstile-response') || '';
    const gr = formData.get('g-recaptcha-response') || '';
    const token = cf || gr;

    return {
        ok: token.length > 20,
        cfLen: cf.length,
        grLen: gr.length,
        tokenLen: token.length,
        hasForm: true
    };
})()
"""


async def wait_for_turnstile_token(page: Page, timeout: int = 15) -> str:
    print(f"⏳ 等待 Turnstile token（最多 {timeout}s）...")
    for i in range(timeout * 2):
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


async def inject_turnstile_token(page: Page, token: str) -> dict:
    try:
        res = await eval_page(page, _INJECT_TOKEN_JS, token)
        print(f"🧩 注入 token 结果: {res}")
        return res or {}
    except Exception as e:
        print(f"⚠️ 注入 token 异常: {e}")
        return {}


async def _is_turnstile_present(page: Page) -> bool:
    js = """
    (() => {
        if (document.querySelector('input[name="cf-turnstile-response"], input[name="g-recaptcha-response"]')) return true;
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


# ---------- Turnstile 总处理 ----------
async def handle_turnstile(page: Page, max_attempts: int = 3) -> str:
    print("🔍 处理 Cloudflare Turnstile...")
    await asyncio.sleep(1.5)

    if not await _is_turnstile_present(page):
        print("ℹ️ 页面未检测到 Turnstile")
        return await wait_for_turnstile_token(page, timeout=2)

    try:
        existing = await eval_page(page, _GET_TOKEN_JS)
        if existing and len(existing) > 20:
            print(f"✅ 进入时已有 token，长度: {len(existing)}")
            return existing
    except Exception:
        pass

    # 阶段 1：deflare 点击尝试
    for attempt in range(1, 3):
        print(f"🛡️ [点击阶段] 第 {attempt}/2 轮...")
        try:
            await Solver.expectAndBypass(page, backend="patchright", wait_seconds=5, max_attempts=2)
        except Exception as e:
            print(f"  · deflare 异常: {e}")

        token = await wait_for_turnstile_token(page, timeout=12)
        if token:
            await inject_turnstile_token(page, token)
            return token
        print(f"  · 点击后仍无 token")

    # 阶段 2：patchright-turnstile 求解器兜底
    if PEAK_API_KEY:
        print(f"🔑 点击未拿到 token，启用求解器兜底（PEAK_API_KEY 已配置）...")
        try:
            solver_proxy = PROXY_SERVER if IS_PROXY and PROXY_SERVER else None
            token = await solve_turnstile(
                page,
                api_key=PEAK_API_KEY,
                proxy=solver_proxy,
                timeout=120.0,
            )
            if token and len(token) > 20:
                print(f"✅ 求解器返回 token，长度: {len(token)}")
                # 注入 token 并触发回调（方案三核心）
                inject_res = await inject_turnstile_token(page, token)
                if not inject_res.get("callbackTriggered"):
                    print("⚠️ 注入后未触发到已知回调，可能需要额外检查页面框架")
                await asyncio.sleep(1.5)
                return token
            else:
                print("❌ 求解器返回的 token 为空或过短")
        except Exception as e:
            print(f"⚠️ 求解器异常: {e}")
    else:
        print("⚠️ 未配置 PEAK_API_KEY，无法启用求解器兜底。")

    print("❌ Turnstile 处理失败，未能获取有效 token")
    return ""


# ---------- 登录表单填写 ----------
async def fill_login_form(page: Page, email: str, password: str) -> bool:
    print("📝 开始填写登录表单...")
    pwd_loc = page.locator('input[type="password"]').first
    if await pwd_loc.count() == 0:
        print("❌ 未找到密码框")
        return False

    email_loc = page.locator(
        'input[type="email"], input[name="email"], input[name="username"], '
        'input[placeholder*="email" i], input[placeholder*="user" i], input[type="text"]'
    ).first
    if await email_loc.count() == 0:
        print("❌ 未找到邮箱框")
        return False

    try:
        await email_loc.click(timeout=5000)
        await email_loc.fill("")
        await asyncio.sleep(0.15)
        await email_loc.fill(email)
        await asyncio.sleep(0.15)

        await pwd_loc.click(timeout=5000)
        await pwd_loc.fill("")
        await asyncio.sleep(0.15)
        await pwd_loc.fill(password)
        await asyncio.sleep(0.2)

        ev = await email_loc.input_value()
        pv = await pwd_loc.input_value()
        print(f"🔎 校验: email={ev!r}, pwd_len={len(pv)}")
        if ev != email or password in ev:
            print("⚠️ 邮箱值异常，尝试 JS 强制重填...")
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
                if (!mail) mail = visible.find(el => (el.type || '').toLowerCase() === 'text');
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
                return { ok: !!(mail && pwd), email: mail ? mail.value : '', pwdLen: pwd ? pwd.value.length : 0 };
            })
            """
            res = await eval_page(page, js, [email, password])
            print(f"🔎 JS 重填结果: {res}")
            if not (res and res.get("ok") and res.get("email") == email):
                return False
        print("✅ 已填账号密码并校验通过")
        return True
    except Exception as e:
        print(f"⚠️ 填表异常: {e}")
        return False


async def _get_submit_button(page: Page):
    selectors = [
        'button[type="submit"]', 'button:has-text("Sign in")',
        'button:has-text("Login")', 'button:has-text("Log in")',
        'button:has-text("登录")', 'input[type="submit"]',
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
            # 检查按钮是否被禁用
            disabled = await btn.is_disabled()
            if disabled:
                print("⚠️ 提交按钮当前为禁用状态，等待前端状态更新...")
                await asyncio.sleep(2)
                disabled = await btn.is_disabled()
                if disabled:
                    print("❌ 提交按钮仍为禁用，强制点击可能无效")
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
    try:
        await watch_turnstile(page)
        print("👀 watch_turnstile 已注入")
    except Exception as e:
        print(f"⚠️ watch_turnstile 注入异常: {e}")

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

    token = ""
    if await _is_turnstile_present(page):
        token = await handle_turnstile(page)
        if not token:
            await shot(page, "login_turnstile_fail.png", "❌ 未获取到 Turnstile token")
            return False
    else:
        print("ℹ️ 登录页初始无 Turnstile")

    # 提交前校验：确认 token 会随表单一起提交
    print("🔍 提交前校验表单 token 携带...")
    try:
        form_check = await eval_page(page, _VALIDATE_FORM_TOKEN_JS)
        print(f"  · 表单校验: {form_check}")
        if not form_check or not form_check.get("ok"):
            print("⚠️ 表单校验未通过，token 可能不在 form 内或字段名不匹配，尝试重新注入...")
            if token:
                await inject_turnstile_token(page, token)
                await asyncio.sleep(1)
                form_check = await eval_page(page, _VALIDATE_FORM_TOKEN_JS)
                print(f"  · 重新注入后校验: {form_check}")
    except Exception as e:
        print(f"  · 表单校验异常: {e}")

    print("🖱️ 提交登录...")
    await _click_sign_in(page)
    await asyncio.sleep(3)

    # 提交后处理可能再次出现的 Turnstile
    for retry in range(1, 4):
        if "/auth/login" not in page.url.lower():
            break

        has_ts = await _is_turnstile_present(page)
        cur_token = await wait_for_turnstile_token(page, timeout=2)

        if has_ts and (not cur_token or len(cur_token) <= 20):
            print(f"🔐 提交后第 {retry} 次处理 Turnstile...")
            token = await handle_turnstile(page)
            if token:
                await inject_turnstile_token(page, token)
                print("🖱️ token 就绪，再次提交...")
                await _click_sign_in(page)
                await asyncio.sleep(3)
            else:
                await shot(page, f"login_ts_retry_{retry}.png", f"❌ 第{retry}次无 token")
        else:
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
        body_text = (await eval_page(page, "(() => (document.body && document.body.innerText) || '')()") or "").lower()

        if any(k in body_text for k in ("invalid credentials", "incorrect password", "invalid email or password", "these credentials do not match")):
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


# ---------- 开机与续期（保持原有逻辑） ----------
async def check_and_power_on(page: Page) -> None:
    print(f"\n🖥️ 服务器页: {SERVER_URL}")
    await page.goto(SERVER_URL, wait_until="domcontentloaded", timeout=60000)
    await asyncio.sleep(5)
    await shot(page, "server_page.png", "🖥️ 服务器 Overview", push=False)

    body = (await eval_page(page, "(() => (document.body && document.body.innerText) || '')()") or "").lower()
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
                    if (r.width > 0 && r.height > 0) { el.click(); return t || n; }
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


_FIND_RENEW_JS = """
(() => {
    function visible(el) { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; }
    const els = Array.from(document.querySelectorAll('button, a, [role="button"]'));
    const found = [];
    for (const el of els) {
        if (!visible(el)) continue;
        const txt = (el.innerText || el.textContent || '').trim().replace(/\\s+/g, ' ');
        const low = txt.toLowerCase();
        if (low === 'renew' || (low.includes('renew') && !low.includes(' in ') && !low.includes('renew in'))) {
            const disabled = !!(el.disabled || el.getAttribute('disabled') !== null || el.getAttribute('aria-disabled') === 'true' || el.classList.contains('disabled'));
            found.push({ text: txt, disabled, tag: el.tagName.toLowerCase() });
        }
    }
    return { count: found.length, enabled: found.some(x => !x.disabled), items: found };
})()
"""

_CLICK_RENEW_JS = """
(() => {
    function visible(el) { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; }
    const els = Array.from(document.querySelectorAll('button, a, [role="button"]'));
    for (const el of els) {
        if (!visible(el)) continue;
        const txt = (el.innerText || el.textContent || '').trim().replace(/\\s+/g, ' ');
        const low = txt.toLowerCase();
        if (low === 'renew' || (low.includes('renew') && !low.includes(' in ') && !low.includes('renew in'))) {
            const disabled = !!(el.disabled || el.getAttribute('disabled') !== null || el.getAttribute('aria-disabled') === 'true' || el.classList.contains('disabled'));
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

    page_text = (await eval_page(page, "(() => (document.body && document.body.innerText) || '')()") or "").lower()
    success_keywords = ["renewed", "extended", "续期成功", "已续期", "renewal successful", "successfully renewed"]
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
    print("  Meowlix FreeGP Auto Renew (Patchright + deflare + Token回调修复)")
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
        context = await p.chromium.launch_persistent_context(
            user_data_dir="./patchright_profile",
            headless=False,
            no_viewport=True,
            locale="en-US",
            args=[
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
                "--disable-dev-shm-usage",
            ],
            proxy=proxy,
        )
        page = context.pages[0] if context.pages else await context.new_page()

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


if __name__ == "__main__":
    asyncio.run(main())
