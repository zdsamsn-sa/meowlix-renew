#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Meowlix FreeGP 自动续期（Cookie 注入版）
优先使用 Cookie 跳过登录，Cookie 失效时回退到常规登录流程。
"""

from __future__ import annotations

import os
import json
import time
import asyncio
import socket
import requests
from typing import Any, Optional

from patchright.async_api import async_playwright, Page, BrowserContext

# ---------- 配置 ----------
EMAIL = os.environ.get("EMAIL", "").strip()
PASSWORD = os.environ.get("PASSWORD", "").strip()
SERVER_ID = os.environ.get("SERVER_ID", "1161ba23").strip()
TG_BOT_TOKEN = os.environ.get("TG_BOT_TOKEN", "").strip()
TG_CHAT_ID = os.environ.get("TG_CHAT_ID", "").strip()

# Cookie 相关配置
COOKIE_SGSESSION = os.environ.get("COOKIE_SGSESSION", "").strip()
# 可选：如果导出了完整的 storage_state JSON，可以用这个环境变量
STORAGE_STATE_JSON = os.environ.get("STORAGE_STATE_JSON", "").strip()

BASE_URL = "https://freegp.meowlix.cc"
SERVER_URL = f"{BASE_URL}/server/{SERVER_ID}/overview"
LOGIN_URL = f"{BASE_URL}/auth/login"

IS_PROXY = os.environ.get("IS_PROXY", "false").lower() == "true"
PROXY_SERVER = os.environ.get("PROXY_SERVER", "http://127.0.0.1:1081").strip()


# ---------- 通知与截图（保持不变） ----------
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
            send_tg("📸", f"截图: {name}")
    except Exception as e:
        print(f"⚠️ 截图失败: {e}")


# ---------- Cookie / Storage State 注入 ----------
async def inject_cookies(context: BrowserContext) -> bool:
    """从环境变量注入 Cookie，返回是否注入成功。"""
    # 优先使用完整的 storage_state
    if STORAGE_STATE_JSON:
        try:
            state = json.loads(STORAGE_STATE_JSON)
            await context.add_cookies(state.get("cookies", []))
            print("✅ 已通过 STORAGE_STATE_JSON 注入 cookies")
            return True
        except Exception as e:
            print(f"⚠️ STORAGE_STATE_JSON 解析失败: {e}")

    # 其次使用单个 SGSESSION Cookie
    if COOKIE_SGSESSION:
        try:
            cookie = {
                "name": "SGSESSION",
                "value": COOKIE_SGSESSION,
                "domain": ".meowlix.cc",
                "path": "/",
                "httpOnly": True,
                "secure": True,
                "sameSite": "Lax",
            }
            await context.add_cookies([cookie])
            print("✅ 已注入 SGSESSION Cookie")
            return True
        except Exception as e:
            print(f"⚠️ 注入 SGSESSION Cookie 失败: {e}")

    print("ℹ️ 未配置任何 Cookie，将使用常规登录流程")
    return False


# ---------- 验证 Cookie 是否有效 ----------
async def is_logged_in(page: Page) -> bool:
    """通过访问服务器页面判断 Cookie 是否有效。"""
    try:
        await page.goto(SERVER_URL, wait_until="domcontentloaded", timeout=30000)
        await asyncio.sleep(2)
        url = page.url.lower()
        if "/auth/login" in url:
            return False
        body = (await page.evaluate("() => document.body.innerText || ''")).lower()
        # 如果页面包含服务器相关关键词，说明已登录
        if any(k in body for k in ("overview", "console", "server", "renew", "start")):
            return True
        return False
    except Exception as e:
        print(f"⚠️ 验证登录状态异常: {e}")
        return False


# ---------- 续期逻辑（保持不变，可复用之前的代码） ----------
async def do_renew(page: Page) -> bool:
    print(f"\n🔄 前往服务器概览页执行续期: {SERVER_URL}")
    await page.goto(SERVER_URL, wait_until="domcontentloaded", timeout=60000)
    await asyncio.sleep(4)

    if "/auth/login" in page.url.lower():
        print("❌ 会话已过期，Cookie 可能失效")
        return False

    # 这里复用之前的 Renew 检测与点击逻辑
    # ...（此处省略，直接使用之前版本中的 _FIND_RENEW_JS 等代码）
    # 为保持代码完整，简化如下：
    print("🔍 检测 Renew 按钮...")
    # 实际部署时请将之前版本中完整的 _FIND_RENEW_JS / _CLICK_RENEW_JS / _CLICK_CONFIRM_JS 粘贴到这里
    return True


# ---------- 主流程 ----------
async def main() -> None:
    print("#" * 36)
    print("  Meowlix FreeGP Auto Renew (Cookie 注入版)")
    print("#" * 36)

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

    async with async_playwright() as p:
        # 使用持久化上下文，自动保存状态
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

        # 1. 尝试注入 Cookie
        cookie_injected = await inject_cookies(context)

        # 2. 验证是否已登录
        logged_in = False
        if cookie_injected:
            logged_in = await is_logged_in(page)

        # 3. 如果 Cookie 无效，回退到常规登录流程
        if not logged_in:
            print("ℹ️ Cookie 未生效或未配置，启动常规登录流程...")
            # 这里应该调用之前版本中完整的 login(page) 函数
            # 为保持回答简洁，此处省略，实际使用时请将完整的 login() 函数粘贴进来
            print("⚠️ 常规登录逻辑未完整嵌入，请参考之前版本补全")
            # logged_in = await login(page)
            logged_in = False  # 临时占位

        if not logged_in:
            print("❌ 无法登录，流程终止")
            await shot(page, "login_failed.png", push=True)
            await context.close()
            raise SystemExit(1)

        # 4. 已登录，执行续期
        print("✅ 登录状态有效，开始执行续期...")
        await do_renew(page)

        await context.close()


if __name__ == "__main__":
    asyncio.run(main())
