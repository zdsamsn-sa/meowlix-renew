#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Meowlix FreeGP 自动续期（Cookie 自动刷新 + TG 截图推送版）
- 优先使用 Cookie 登录，跳过 Turnstile
- 冷却期（如 7d 1h Renew now）识别为未到时间，正常退出 exit 0
- 每次运行后保存 state.json 并提取最新 Cookie 供 Workflow 自动更新 Secret
- 关键节点自动将截图上传推送到 Telegram
"""

from __future__ import annotations

import os
import re
import json
import time
import asyncio
import socket
from typing import Optional

import requests
from patchright.async_api import async_playwright, Page, BrowserContext

# ---------- 配置 ----------
SERVER_ID = os.environ.get("SERVER_ID", "1161ba23").strip()
TG_BOT_TOKEN = os.environ.get("TG_BOT_TOKEN", "").strip()
TG_CHAT_ID = os.environ.get("TG_CHAT_ID", "").strip()

COOKIE_NAME = os.environ.get("COOKIE_NAME", "SGSESSION").strip()
COOKIE_VALUE = os.environ.get("COOKIE_VALUE", "").strip()

BASE_URL = "https://freegp.meowlix.cc"
SERVER_URL = f"{BASE_URL}/server/{SERVER_ID}/overview"
CLIENT_API_URL = f"{BASE_URL}/api/client"

IS_PROXY = os.environ.get("IS_PROXY", "false").lower() == "true"
PROXY_SERVER = os.environ.get("PROXY_SERVER", "http://127.0.0.1:1081").strip()

STATE_FILE = "state.json"
NEW_COOKIE_FILE = "new_cookie.txt"


# ---------- 通知与截图 ----------
def format_tg_detail(title: str, detail: str = "") -> str:
    ts = time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(time.time() + 8 * 3600))
    text = (
        f"🚀 Meowlix FreeGP 通知\n\n"
        f"{title}\n"
        f"🖥️ 服务器: {SERVER_ID}\n"
        f"⏱️ 时间: {ts}"
    )
    if detail:
        text += f"\n{detail}"
    return text


def send_tg(icon: str, title: str, detail: str = "") -> None:
    if not TG_BOT_TOKEN or not TG_CHAT_ID:
        print("ℹ️ 未配置 TG，跳过推送")
        return
    text = format_tg_detail(f"{icon} {title}", detail)
    try:
        r = requests.post(
            f"https://api.telegram.org/bot{TG_BOT_TOKEN}/sendMessage",
            json={"chat_id": TG_CHAT_ID, "text": text},
            timeout=15,
        )
        if r.status_code != 200:
            print(f"⚠️ TG 文本推送失败: {r.text[:200]}")
    except Exception as e:
        print(f"⚠️ TG 文本异常: {e}")


def send_tg_photo(path: str, caption: str = "") -> None:
    if not TG_BOT_TOKEN or not TG_CHAT_ID or not path or not os.path.isfile(path):
        return
    try:
        with open(path, "rb") as f:
            r = requests.post(
                f"https://api.telegram.org/bot{TG_BOT_TOKEN}/sendPhoto",
                data={
                    "chat_id": TG_CHAT_ID,
                    "caption": (caption or path)[:1024],
                },
                files={"photo": f},
                timeout=60,
            )
        if r.status_code == 200:
            print(f"📸 截图已推送到 TG: {path}")
        else:
            print(f"⚠️ TG 截图推送失败: {r.text[:200]}")
    except Exception as e:
        print(f"⚠️ TG 截图推送异常: {e}")


async def shot(page: Page, name: str, caption: str = "", push: bool = False) -> None:
    try:
        await page.screenshot(path=name, full_page=False)
        print(f"📷 截图: {name}")
        if push:
            send_tg_photo(name, caption or f"📸 {name}")
    except Exception as e:
        print(f"⚠️ 截图失败 {name}: {e}")


# ---------- Cookie 加载与保存 ----------
async def load_state_and_cookie(context: BrowserContext) -> None:
    """优先恢复 state.json，再注入环境变量 COOKIE_VALUE"""
    if os.path.isfile(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            cookies = data.get("cookies", [])
            if cookies:
                await context.add_cookies(cookies)
                print(f"📂 已从 {STATE_FILE} 恢复 {len(cookies)} 个 Cookie")
        except Exception as e:
            print(f"⚠️ 读取 {STATE_FILE} 失败: {e}")

    if COOKIE_VALUE:
        try:
            await context.add_cookies([{
                "name": COOKIE_NAME,
                "value": COOKIE_VALUE,
                "domain": ".meowlix.cc",
                "path": "/",
                "httpOnly": True,
                "secure": True,
                "sameSite": "Lax",
            }])
            print(f"✅ 已注入环境变量 Cookie: {COOKIE_NAME} (domain=.meowlix.cc)")
        except Exception as e:
            print(f"⚠️ 注入环境变量 Cookie 失败: {e}")


async def save_state_and_cookie(context: BrowserContext) -> None:
    """保存完整 storage_state，并提取最新 Cookie 写入 new_cookie.txt"""
    try:
        await context.storage_state(path=STATE_FILE)
        print(f"💾 已保存浏览器状态: {STATE_FILE}")
    except Exception as e:
        print(f"⚠️ 保存 {STATE_FILE} 失败: {e}")
        return

    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        cookies = data.get("cookies", [])
        target: Optional[dict] = None

        # 1. 按 COOKIE_NAME + 域名匹配
        for c in cookies:
            if c.get("name") == COOKIE_NAME and "meowlix.cc" in (c.get("domain") or "").lower():
                target = c
                break
        if not target:
            for c in cookies:
                if c.get("name") == COOKIE_NAME:
                    target = c
                    break

        # 2. 按域名 + session/remember/token 关键字匹配
        if not target:
            for c in cookies:
                dom = (c.get("domain") or "").lower()
                nm = (c.get("name") or "").lower()
                if "meowlix.cc" in dom and ("session" in nm or "remember" in nm or "token" in nm):
                    target = c
                    break

        # 3. 兜底：域名下值最长的 Cookie
        if not target:
            meowlix_cookies = [
                c for c in cookies if "meowlix.cc" in (c.get("domain") or "").lower()
            ]
            if meowlix_cookies:
                target = max(meowlix_cookies, key=lambda x: len(str(x.get("value") or "")))

        if target and target.get("value"):
            val = str(target["value"])
            with open(NEW_COOKIE_FILE, "w", encoding="utf-8") as f:
                f.write(val)
            print(f"🍪 已提取最新 Cookie ({target.get('name')}), 长度={len(val)} -> {NEW_COOKIE_FILE}")
        else:
            print("⚠️ 未能在 state.json 中找到有效的 meowlix.cc Cookie")
    except Exception as e:
        print(f"⚠️ 提取 Cookie 失败: {e}")


# ---------- 登录态验证 ----------
async def verify_login(page: Page) -> bool:
    """请求 /api/client 验证 Cookie 是否有效"""
    try:
        await page.goto(CLIENT_API_URL, wait_until="domcontentloaded", timeout=30000)
        await asyncio.sleep(2)
        url = page.url.lower()
        if "/auth/login" in url:
            print("❌ Cookie 无效：访问 API 时被重定向到登录页")
            return False

        body = await page.evaluate("() => document.body.innerText || ''")
        if '"error"' in body.lower() or 'unauthorized' in body.lower():
            print(f"❌ API 返回错误: {body[:200]}")
            return False
        if '"data"' in body or '"object"' in body:
            print("✅ Cookie 有效：成功访问 /api/client")
            return True

        print(f"⚠️ API 响应异常: {body[:200]}")
        return False
    except Exception as e:
        print(f"⚠️ 验证登录态异常: {e}")
        return False


# ---------- 冷却期识别 ----------
def is_cooldown_text(text: str) -> bool:
    """识别未到续期时间的倒计时文案，如 '7d 1h Renew now'、'Renew in 2 days'"""
    if not text:
        return False
    t = text.lower()
    if re.search(r"\b\d+\s*[dhms]\b", t):
        return True
    if re.search(r"\d+\s*(day|days|hour|hours|minute|minutes|second|seconds)\b", t):
        return True
    if any(k in t for k in ("available in", "renew in", "cooldown", "not yet", "too early", "冷却")):
        return True
    return False


# ---------- 续期 JS ----------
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
        const txt = (el.innerText || el.textContent || el.getAttribute('aria-label') || el.getAttribute('title') || '')
            .trim().replace(/\\s+/g, ' ');
        const low = txt.toLowerCase();
        if (low.includes('renew') || txt.includes('续期')) {
            const disabled = !!(
                el.disabled ||
                el.getAttribute('disabled') !== null ||
                el.getAttribute('aria-disabled') === 'true' ||
                el.classList.contains('disabled')
            );
            found.push({ text: txt, disabled, tag: el.tagName.toLowerCase() });
        }
    }
    return {
        count: found.length,
        enabled: found.some(x => !x.disabled),
        items: found
    };
})()
"""

_CLICK_RENEW_JS = """
(() => {
    function visible(el) {
        const r = el.getBoundingClientRect();
        return r.width > 0 && r.height > 0;
    }
    function hasCountdown(t) {
        return /\\b\\d+\\s*[dhms]\\b/i.test(t)
            || /\\d+\\s*(day|days|hour|hours|minute|minutes|second|seconds)\\b/i.test(t);
    }
    const els = Array.from(document.querySelectorAll('button, a, [role="button"]'));
    for (const el of els) {
        if (!visible(el)) continue;
        const txt = (el.innerText || el.textContent || el.getAttribute('aria-label') || '')
            .trim().replace(/\\s+/g, ' ');
        const low = txt.toLowerCase();
        if (!(low.includes('renew') || txt.includes('续期'))) continue;
        const disabled = !!(
            el.disabled ||
            el.getAttribute('disabled') !== null ||
            el.getAttribute('aria-disabled') === 'true' ||
            el.classList.contains('disabled')
        );
        if (disabled || hasCountdown(txt)) continue;
        try { el.scrollIntoView({ block: 'center', inline: 'center' }); } catch(e) {}
        el.click();
        return { clicked: true, text: txt };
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
        await shot(
            page,
            "renew_session_expired.png",
            caption=format_tg_detail("❌ 会话已过期", "无法进入概览页，请更新 Cookie"),
            push=True,
        )
        return False

    await shot(page, "renew_before.png")

    try:
        info = await page.evaluate(_FIND_RENEW_JS)
        print(f"🔍 Renew 按钮检测: {info}")
    except Exception as e:
        print(f"⚠️ 检测 Renew 按钮失败: {e}")
        info = None

    if not info or not info.get("count"):
        print("ℹ️ 未找到 Renew 按钮，当前无需续期或尚未开放")
        await shot(
            page,
            "renew_no_button.png",
            caption=format_tg_detail("ℹ️ 未找到续期按钮", f"服务器 {SERVER_ID}"),
            push=True,
        )
        return True

    items = info.get("items") or []
    cooldown_items = [
        x for x in items
        if is_cooldown_text(x.get("text", "")) or x.get("disabled")
    ]
    actionable_items = [
        x for x in items
        if not is_cooldown_text(x.get("text", "")) and not x.get("disabled")
    ]

    # 冷却期 / 禁用：未到续期时间，正常退出并推送带图通知
    if cooldown_items and not actionable_items:
        txt = cooldown_items[0].get("text", "")
        print(f"⏳ 未到续期时间（冷却中）: {txt}，正常结束")
        await shot(
            page,
            "renew_cooldown.png",
            caption=format_tg_detail("⏳ 未到续期时间", f"当前按钮: {txt}"),
            push=True,
        )
        return True

    if not actionable_items:
        print(f"⏳ 续期按钮不可用: {items}")
        await shot(
            page,
            "renew_disabled.png",
            caption=format_tg_detail("⏳ 续期按钮不可用", str(items)[:200]),
            push=True,
        )
        return True

    print("🖱️ 点击 Renew 按钮...")
    clicked = await page.evaluate(_CLICK_RENEW_JS)
    print(f"  · JS 点击结果: {clicked}")

    if not clicked or not clicked.get("clicked"):
        print("⚠️ 未能点击 Renew 按钮，可能已进入冷却或状态已变化")
        await shot(
            page,
            "renew_click_fail.png",
            caption=format_tg_detail("⚠️ 未能点击 Renew 按钮", "可能已进入冷却或状态变化"),
            push=True,
        )
        return True

    await asyncio.sleep(2.5)

    # 处理确认弹窗 / Add N days
    for _ in range(3):
        res = await page.evaluate(_CLICK_CONFIRM_JS)
        print(f"  · 确认弹窗点击: {res}")
        if res and res.get("clicked"):
            await asyncio.sleep(3)
            break
        await asyncio.sleep(0.5)

    await asyncio.sleep(5)

    # 检查成功文案
    page_text = (
        await page.evaluate("(() => (document.body && document.body.innerText) || '')()") or ""
    ).lower()
    success_keywords = [
        "renewed", "extended", "续期成功", "已续期",
        "renewal successful", "successfully renewed",
    ]
    if any(kw in page_text for kw in success_keywords):
        print("✅ 检测到续期成功提示")
        await shot(
            page,
            "renew_after.png",
            caption=format_tg_detail("✅ 续期成功", f"服务器 {SERVER_ID} 已续期"),
            push=True,
        )
        return True

    # 二次校验：按钮是否变成冷却倒计时或重新禁用
    try:
        after_info = await page.evaluate(_FIND_RENEW_JS)
        print(f"🔍 续期后按钮状态: {after_info}")
        after_items = (after_info or {}).get("items") or []
        if after_items and any(
            is_cooldown_text(x.get("text", "")) or x.get("disabled")
            for x in after_items
        ):
            print("✅ Renew 按钮已进入冷却/禁用，续期成功")
            await shot(
                page,
                "renew_after.png",
                caption=format_tg_detail("✅ 续期成功", f"服务器 {SERVER_ID} 已进入新周期"),
                push=True,
            )
            return True
    except Exception:
        pass

    print("⚠️ 未检测到明确成功提示，但流程已执行")
    await shot(
        page,
        "renew_after.png",
        caption=format_tg_detail("⚠️ 续期结果待确认", f"服务器 {SERVER_ID} 已点击，请手动检查"),
        push=True,
    )
    return True


# ---------- 主流程 ----------
async def main() -> None:
    print("#" * 36)
    print("  Meowlix FreeGP Auto Renew (Cookie 自动刷新 + TG 截图版)")
    print("#" * 36)

    if not COOKIE_VALUE and not os.path.isfile(STATE_FILE):
        print("❌ 请配置 COOKIE_VALUE 或提供 state.json")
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
            # 1. 加载历史状态 + 注入环境变量 Cookie
            await load_state_and_cookie(context)

            # 2. 验证登录态
            if not await verify_login(page):
                print("❌ Cookie 无效或已过期，终止执行")
                await shot(
                    page,
                    "cookie_invalid.png",
                    caption=format_tg_detail("❌ Cookie 无效", f"请重新获取 {COOKIE_NAME}"),
                    push=True,
                )
                raise SystemExit(1)

            # 3. 执行续期（冷却期会返回 True 正常退出）
            ok = await do_renew(page)
            if not ok:
                raise SystemExit(1)

            print("\n✅ 流程结束")

        except SystemExit:
            raise
        except Exception as e:
            print(f"\n❌ 异常: {e}")
            await shot(
                page,
                "error.png",
                caption=format_tg_detail("❌ 脚本异常", str(e)[:200]),
                push=True,
            )
            raise SystemExit(1)
        finally:
            # 无论成功还是未到时间，都保存并提取最新 Cookie
            await save_state_and_cookie(context)
            try:
                await context.close()
            except Exception:
                pass


if __name__ == "__main__":
    asyncio.run(main())
