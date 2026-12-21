#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Meowlix FreeGP 自动续期（Cookie 注入修复版）
动态读取 Cookie 名称，严格验证会话有效性，并执行续期。
"""

from __future__ import annotations

import os
import time
import asyncio
import socket
import requests
from typing import Any

from patchright.async_api import async_playwright, Page, BrowserContext

# ---------- 配置 ----------
SERVER_ID = os.environ.get("SERVER_ID", "1161ba23").strip()
TG_BOT_TOKEN = os.environ.get("TG_BOT_TOKEN", "").strip()
TG_CHAT_ID = os.environ.get("TG_CHAT_ID", "").strip()

# Cookie 配置：动态名称与值
COOKIE_NAME = os.environ.get("COOKIE_NAME", "pterodactyl_session").strip()
COOKIE_VALUE = os.environ.get("COOKIE_VALUE", "").strip()

BASE_URL = "https://freegp.meowlix.cc"
SERVER_URL = f"{BASE_URL}/server/{SERVER_ID}/overview"
CLIENT_API_URL = f"{BASE_URL}/api/client"  # 用于验证登录状态

IS_PROXY = os.environ.get("IS_PROXY", "false").lower() == "true"
PROXY_SERVER = os.environ.get("PROXY_SERVER", "http://127.0.0.1:1081").strip()


# ---------- 通知与截图 ----------
def send_tg(icon: str, title: str, detail: str = "") -> None:
    if not TG_BOT_TOKEN or not TG_CHAT_ID:
        return
    ts = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(time.time() + 8 * 3600))
    text = f"🚀 Meowlix FreeGP 通知\n\n{icon} {title}\n🖥️ 服务器: {SERVER_ID}\n⏱️ 时间: {ts}\n{detail}"
    try:
        requests.post(
            f"https://api.telegram.org/bot{TG_BOT_TOKEN}/sendMessage",
            json={"chat_id": TG_CHAT_ID, "text": text},
            timeout=15,
        )
    except Exception as e:
        print(f"⚠️ TG 异常: {e}")


async def shot(page: Page, name: str, push: bool = False) -> None:
    try:
        await page.screenshot(path=name, full_page=False)
        print(f"📷 截图: {name}")
        if push:
            send_tg("📸", f"截图已保存: {name}")
    except Exception as e:
        print(f"⚠️ 截图失败: {e}")


# ---------- Cookie 注入 ----------
async def inject_cookie(context: BrowserContext) -> bool:
    if not COOKIE_VALUE:
        print("❌ 未配置 COOKIE_VALUE，无法注入")
        return False

    # 构造 Cookie，domain 使用前导点以覆盖子域名，path 设为根路径
    cookie = {
        "name": COOKIE_NAME,
        "value": COOKIE_VALUE,
        "domain": ".meowlix.cc",
        "path": "/",
        "httpOnly": True,
        "secure": True,
        "sameSite": "Lax",
    }
    try:
        await context.add_cookies([cookie])
        print(f"✅ 已注入 Cookie: {COOKIE_NAME} (domain=.meowlix.cc)")
        return True
    except Exception as e:
        print(f"⚠️ 注入 Cookie 失败: {e}")
        return False


# ---------- 严格验证登录态 ----------
async def verify_login(page: Page) -> bool:
    """
    通过请求 /api/client 接口来验证会话是否有效。
    返回 200 且非 JSON 错误信息，才算真正登录。
    """
    try:
        await page.goto(CLIENT_API_URL, wait_until="domcontentloaded", timeout=30000)
        await asyncio.sleep(2)
        url = page.url.lower()

        # 如果被重定向到登录页，说明 Cookie 无效
        if "/auth/login" in url:
            print("❌ Cookie 无效：访问 API 时被重定向到登录页")
            return False

        # 检查响应内容
        body = await page.evaluate("() => document.body.innerText || ''")
        if '"error"' in body.lower() or 'unauthorized' in body.lower():
            print(f"❌ API 返回错误: {body[:200]}")
            return False

        if '"data"' in body or 'object' in body.lower():
            print("✅ Cookie 有效：成功访问 /api/client")
            return True

        print(f"⚠️ API 响应异常，无法确认登录状态: {body[:200]}")
        return False
    except Exception as e:
        print(f"⚠️ 验证登录态异常: {e}")
        return False


# ---------- 续期核心逻辑（保持不变） ----------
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
        print("❌ 会话已过期，无法续期")
        return False

    await shot(page, "renew_before.png")

    try:
        info = await page.evaluate(_FIND_RENEW_JS)
        print(f"🔍 Renew 按钮检测: {info}")
    except Exception as e:
        print(f"⚠️ 检测 Renew 按钮失败: {e}")
        info = None

    if not info or not info.get("count"):
        print("ℹ️ 未找到 Renew 按钮。可能尚未进入续期窗口（通常为到期前 3 天）。")
        send_tg("ℹ️", "未找到续期按钮", f"服务器 {SERVER_ID} 可能未进入续期窗口")
        await shot(page, "renew_no_button.png")
        return False

    if not info.get("enabled"):
        print("⏳ Renew 按钮存在但被禁用（尚未进入续期窗口）。")
        send_tg("⏳", "续期按钮不可用", "尚未进入续期窗口，请在到期前 3 天内重试")
        return False

    print("🖱️ 点击 Renew 按钮...")
    clicked = await page.evaluate(_CLICK_RENEW_JS)
    print(f"  · JS 点击结果: {clicked}")

    if not clicked or not clicked.get("clicked"):
        print("❌ 未能点击 Renew 按钮")
        await shot(page, "renew_click_fail.png")
        return False

    await asyncio.sleep(2.5)

    # 处理可能出现的确认弹窗
    for _ in range(3):
        res = await page.evaluate(_CLICK_CONFIRM_JS)
        print(f"  · 确认弹窗点击: {res}")
        if res and res.get("clicked"):
            await asyncio.sleep(3)
            break
        await asyncio.sleep(0.5)

    await asyncio.sleep(5)
    await shot(page, "renew_after.png")

    page_text = (await page.evaluate("(() => (document.body && document.body.innerText) || '')()") or "").lower()
    success_keywords = ["renewed", "extended", "续期成功", "已续期", "renewal successful", "successfully renewed"]
    if any(kw in page_text for kw in success_keywords):
        print("✅ 检测到续期成功提示。")
        send_tg("✅", "续期成功", f"服务器 {SERVER_ID} 已续期。")
        return True

    try:
        after_info = await page.evaluate(_FIND_RENEW_JS)
        print(f"🔍 续期后按钮状态: {after_info}")
        if after_info and after_info.get("count") and not after_info.get("enabled"):
            print("✅ Renew 按钮已重新禁用，续期很可能已成功。")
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
    print("  Meowlix FreeGP Auto Renew (Cookie 严格验证版)")
    print("#" * 36)

    if not COOKIE_VALUE:
        print("❌ 请设置 COOKIE_VALUE 环境变量")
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
            # 1. 注入 Cookie
            if not await inject_cookie(context):
                raise SystemExit(1)

            # 2. 严格验证登录态
            if not await verify_login(page):
                print("\n❌ Cookie 验证失败，无法继续。")
                await shot(page, "cookie_invalid.png", push=True)
                send_tg("❌", "Cookie 无效", f"名称: {COOKIE_NAME} 未被面板认可")
                raise SystemExit(1)

            # 3. 执行续期
            success = await do_renew(page)
            if success:
                print("\n✅ 续期流程完成")
            else:
                print("\n⚠️ 续期未完成，请查看日志和截图")
                raise SystemExit(1)

        except SystemExit:
            raise
        except Exception as e:
            print(f"\n❌ 异常: {e}")
            await shot(page, "error.png", push=True)
            send_tg("❌", "脚本异常", str(e)[:200])
            raise SystemExit(1)
        finally:
            await context.close()


if __name__ == "__main__":
    asyncio.run(main())
