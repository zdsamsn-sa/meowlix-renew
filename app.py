#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Meowlix FreeGP 自动登录 / 开机 / 续期
修复: 填表串值、Patchright 隔离上下文、Turnstile token 携带、提交按钮真实点击
"""

from __future__ import annotations

import os
import time
import asyncio
import socket
import requests
from typing import Optional

from patchright.async_api import async_playwright, Page, Browser, BrowserContext
from deflare import Solver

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


# ---------- 填表（严格分离） ----------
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

    // 1. 先找密码框
    let pwdEl = visible.find(el => (el.type || '').toLowerCase() === 'password');
    // 2. 再找邮箱框：优先 type=email，其次 placeholder/name 包含 email/user，最后首个文本输入
    let emailEl = visible.find(el => (el.type || '').toLowerCase() === 'email');
    if (!emailEl) {
        emailEl = visible.find(el => {
            const ph = (el.placeholder || '').toLowerCase();
            const n = (el.name || '').toLowerCase();
            return ph.includes('email') || ph.includes('user') || n.includes('email') || n.includes('user');
        });
    }
    if (!emailEl) {
        emailEl = visible.find(el => (el.type || 'text').toLowerCase() === 'text');
    }

    if (!emailEl || !pwdEl) {
        return { ok: false, hasEmail: !!emailEl, hasPwd: !!pwdEl, visibleCount: visible.length };
    }

    // 清空后重新填
    setVal(emailEl, '');
    setVal(pwdEl, '');
    setVal(emailEl, email);
    setVal(pwdEl, password);

    return {
        ok: true,
        emailTag: emailEl.tagName,
        emailType: emailEl.type,
        emailVal: String(emailEl.value || ''),
        pwdLen: String(pwdEl.value || '').length
    };
})
"""


async def fill_login_form(page: Page, email: str, password: str) -> bool:
    # 优先使用 JS 一次性填好
    try:
        result = await page.evaluate(_FILL_JS, [email, password])
        print(f"📝 JS 填写: {result}")
        if result and result.get("ok"):
            # 二次校验：确认没有串值
            email_val = result.get("emailVal", "")
            if email_val == email:
                print("✅ 填表校验通过：邮箱独立、密码长度正常")
                return True
            else:
                print(f"⚠️ 填表后邮箱值异常: {email_val!r}，尝试 Playwright 回退")
    except Exception as e:
        print(f"⚠️ JS 填表异常: {e}")

    # Playwright 回退：先密码，再邮箱，避免误填
    try:
        pwd = page.locator('input[type="password"]').first
        if await pwd.count() > 0:
            await pwd.click()
            await pwd.fill("")
            await pwd.fill(password)

        email_input = page.locator('input[type="email"]').first
        if await email_input.count() == 0:
            email_input = page.locator('input[type="text"], input[name="username"], input[name="email"]').first
        if await email_input.count() > 0:
            await email_input.click()
            await email_input.fill("")
            await email_input.fill(email)
            print("✅ Playwright 回退填表完成")
            return True
    except Exception as e:
        print(f"⚠️ Playwright 回退填表异常: {e}")
    return False


# ---------- Turnstile 处理 ----------
async def handle_turnstile(page: Page, max_attempts: int = 6) -> bool:
    print("🔍 处理 Cloudflare Turnstile (deflare + patchright)...")
    await asyncio.sleep(1.5)

    # 使用 deflare 原生方法
    try:
        success = await Solver.expectAndBypass(
            page,
            backend="patchright",
            wait_seconds=5,
            max_attempts=max_attempts,
        )
        if success:
            print("✅ deflare 过盾成功")
            # 过盾后稍等 token 落盘
            await asyncio.sleep(2)
            return True
    except Exception as e:
        print(f"⚠️ deflare 过盾异常: {e}")

    # 兜底：直接点击 challenge frame 内的 checkbox
    for attempt in range(1, 4):
        print(f"🖱️ 兜底尝试 {attempt}/3: 遍历 frame 点击...")
        for frame in page.frames:
            if "challenges.cloudflare.com" not in frame.url:
                continue
            try:
                checkbox = frame.locator('input[type="checkbox"]').first
                if await checkbox.count() > 0 and await checkbox.is_visible():
                    await checkbox.click(timeout=3000)
                    print("  ✅ 通过 frame 直接点击 checkbox")
                    await asyncio.sleep(2.5)
                    return True
            except Exception:
                continue
        await asyncio.sleep(1)

    print("❌ Turnstile 多次尝试仍未通过")
    return False


# ---------- 登录流程 ----------
async def login(page: Page) -> bool:
    print(f"🌐 打开登录页: {LOGIN_URL}")
    await page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=60000)
    await asyncio.sleep(4)

    # 等待密码框出现
    for i in range(30):
        if await page.locator('input[type="password"]').count() > 0:
            print(f"✅ 密码框出现（{i + 1}s）")
            break
        await asyncio.sleep(1)
    else:
        await shot(page, "login_wait.png", "⚠️ 等待登录表单超时")
        return False

    # 填表
    if not await fill_login_form(page, EMAIL, PASSWORD):
        await shot(page, "login_no_form.png", "❌ 填表失败")
        return False
    print("✅ 已填账号密码")
    await asyncio.sleep(2)

    # 检查并过盾
    if await Solver.is_challenge_present(page, backend="patchright"):
        if not await handle_turnstile(page):
            await shot(page, "login_turnstile_fail.png", "❌ 登录页 Turnstile 失败")
            return False
    else:
        print("ℹ️ 当前未检测到 Turnstile 挑战")

    # 提交前确认 token 存在且有效（在页面主世界读取）
    try:
        token_len = await page.evaluate(
            """() => {
                const i = document.querySelector('input[name="cf-turnstile-response"]');
                return i && i.value ? String(i.value).length : 0;
            }""",
            isolated_context=False,
        )
        print(f"🔑 提交前 Turnstile token 长度: {token_len}")
    except Exception:
        pass

    # 真实点击提交按钮
    print("🖱️ 提交登录...")
    submit_btn = page.locator('button[type="submit"], button:has-text("Sign in"), button:has-text("Login")').first
    if await submit_btn.count() > 0:
        await submit_btn.click()
        print("✅ 已点击 Sign in")
    else:
        await page.keyboard.press("Enter")
        print("⌨️ 回车提交")

    await asyncio.sleep(3)

    # 提交后可能再次出现 Turnstile
    if await Solver.is_challenge_present(page, backend="patchright"):
        print("🔐 提交后再次出现 Turnstile，处理中...")
        if not await handle_turnstile(page):
            await shot(page, "login_turnstile_after_submit.png", "❌ 提交后 Turnstile 失败")
            return False
        # 再次真实点击提交
        await submit_btn.click()
        await asyncio.sleep(2)

    # 等待登录成功
    print("⏳ 等待登录成功...")
    for _ in range(30):
        await asyncio.sleep(1)
        url = page.url.lower()
        body_text = await page.evaluate(
            "document.body ? document.body.innerText.toLowerCase() : ''",
            isolated_context=False,
        )

        if any(k in body_text for k in (
            "invalid credentials", "incorrect password",
            "invalid email or password", "these credentials do not match",
        )):
            print("❌ 账号或密码错误")
            await shot(page, "login_bad.png", "❌ Invalid credentials")
            return False

        if "/auth/login" in url:
            # 如果还在登录页，但 token 已 Success，再点一次
            if "success!" in body_text:
                print("⏳ 盾已 Success，再次点击提交...")
                if await submit_btn.count() > 0:
                    await submit_btn.click()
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


# ---------- 开机与续期（保持原逻辑，略作适配） ----------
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


async def check_and_power_on(page: Page) -> None:
    print(f"\n🖥️ 服务器页: {SERVER_URL}")
    await page.goto(SERVER_URL, wait_until="domcontentloaded", timeout=60000)
    await asyncio.sleep(5)
    await shot(page, "server_page.png", "🖥️ 服务器 Overview", push=False)

    body = await page.evaluate(
        "document.body ? document.body.innerText.toLowerCase() : ''",
        isolated_context=False,
    )
    offline = any(k in body for k in ("offline", "stopped", "installing", "离线"))
    online = any(k in body for k in ("online", "running", "starting", "在线"))
    print(f"状态启发式 online={online} offline={offline}")

    if online and not offline:
        print("✅ 在线，跳过开机")
        return

    try:
        name = await page.evaluate(_CLICK_START_JS, isolated_context=False)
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
        info = await page.evaluate(_FIND_RENEW_JS, isolated_context=False)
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
    clicked = await page.evaluate(_CLICK_RENEW_JS, isolated_context=False)
    print(f"  · JS 点击结果: {clicked}")

    if not clicked or not clicked.get("clicked"):
        print("❌ 未能点击 Renew 按钮")
        await shot(page, "renew_click_fail.png", "❌ 点击 Renew 失败")
        return False

    await asyncio.sleep(2.5)

    if await Solver.is_challenge_present(page, backend="patchright"):
        print("🔐 续期点击后触发 Turnstile，处理中...")
        if not await handle_turnstile(page):
            print("⚠️ 续期 Turnstile 未通过，但继续检查确认弹窗/结果")

    for _ in range(2):
        res = await page.evaluate(_CLICK_CONFIRM_JS, isolated_context=False)
        print(f"  · 确认弹窗点击: {res}")
        if res and res.get("clicked"):
            await asyncio.sleep(3)
            break
        await asyncio.sleep(0.5)

    await asyncio.sleep(5)
    await shot(page, "renew_overview_after.png", "📄 续期后概览页")

    page_text = (
        await page.evaluate(
            "document.body ? document.body.innerText.toLowerCase() : ''",
            isolated_context=False,
        )
        or ""
    ).lower()
    success_keywords = [
        "renewed", "extended", "续期成功", "已续期",
        "renewal successful", "successfully renewed",
    ]
    if any(kw in page_text for kw in success_keywords):
        print("✅ 检测到续期成功提示。")
        send_tg("✅", "续期成功", f"服务器 {SERVER_ID} 已续期。")
        return True

    try:
        after_info = await page.evaluate(_FIND_RENEW_JS, isolated_context=False)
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


async def main() -> None:
    print("#" * 36)
    print("  Meowlix FreeGP Auto Renew (修复版)")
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
        # 遵循 Patchright 最佳实践：不自定义 UA、不设 viewport、不注入 init_script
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
            no_viewport=True,          # 避免固定视口被指纹识别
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
