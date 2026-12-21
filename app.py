#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Meowlix FreeGP 自动登录 / 开机 / 续期（CDP Mode 过盾版）
面板: https://freegp.meowlix.cc
"""

from __future__ import annotations

import os
import time
import socket
import subprocess

import requests
from seleniumbase import SB
from selenium.webdriver.common.by import By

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

# ---------- JS（保留，用于填表和状态检测）----------
_FILL_JS = """
return (function(email, password) {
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
        if (t === 'email' || ph.includes('email') || ph.includes('user') ||
            n.includes('email') || n.includes('user')) emailEl = el;
    }
    if (!emailEl) {
        for (const el of visible) {
            const t = (el.type || 'text').toLowerCase();
            if (t === 'text' || t === 'email' || t === '') { emailEl = el; break; }
        }
    }
    if (!emailEl || !pwdEl) return { ok: false, email: !!emailEl, password: !!pwdEl, visible: visible.length };
    setVal(emailEl, email);
    setVal(pwdEl, password);
    return { ok: true, filledEmail: String(emailEl.value || ''), filledPwdLen: (password || '').length };
})(arguments[0], arguments[1]);
"""

_EXISTS_JS = """
(function(){
    if (document.querySelector('input[name="cf-turnstile-response"]')) return true;
    if (document.querySelector('.cf-turnstile, [data-sitekey]')) return true;
    var ifr = document.querySelectorAll('iframe');
    for (var i = 0; i < ifr.length; i++) {
        var s = ifr[i].src || '';
        if (s.indexOf('challenges.cloudflare.com') !== -1 || s.indexOf('turnstile') !== -1) return true;
    }
    var body = (document.body && document.body.innerText) || '';
    if (body.indexOf('Verify you are human') !== -1) return true;
    if (body.indexOf('Success!') !== -1) return true;
    return false;
})()
"""

_SOLVED_JS = """
(function(){
    var i = document.querySelector('input[name="cf-turnstile-response"]');
    if (i && i.value && String(i.value).length > 20) return true;
    var body = (document.body && document.body.innerText) || '';
    if (body.indexOf('Success!') !== -1) return true;
    var nodes = document.querySelectorAll('div, span, label, p');
    for (var n = 0; n < nodes.length; n++) {
        var t = (nodes[n].innerText || nodes[n].textContent || '').trim();
        if (t === 'Success!' || t === 'Success') return true;
    }
    if (document.querySelector('[data-state="success"]')) return true;
    return false;
})()
"""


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


def shot(sb, name: str, caption: str = "", push: bool = True) -> str:
    try:
        sb.save_screenshot(name)
        print(f"📷 截图: {name}")
        if push:
            send_tg_photo(name, caption or name)
        return name
    except Exception as e:
        print(f"⚠️ 截图失败 {name}: {e}")
        return ""


def _is_solved(sb) -> bool:
    try:
        return bool(sb.execute_script(_SOLVED_JS))
    except Exception:
        return False


def handle_turnstile(sb) -> bool:
    """
    CDP Mode 过盾入口。
    优先使用 sb.solve_captcha()，失败后尝试 CDP 级 gui_click_element 兜底。
    """
    print("🔍 处理 Cloudflare Turnstile (CDP Mode)...")
    time.sleep(2)

    # 1. 检查页面是否真的存在 Turnstile
    try:
        exists = sb.execute_script(_EXISTS_JS)
    except Exception:
        exists = False
    src = (sb.get_page_source() or "").lower()
    if not exists and "verify you are human" not in src and "cf-turnstile" not in src and "success!" not in src:
        print("ℹ️ 页面无 Turnstile 控件")
        return True

    if _is_solved(sb):
        print("✅ 进入时已通过")
        return True

    # 2. 首选：SeleniumBase CDP 官方过盾
    for attempt in range(4):
        print(f"🖱️ CDP solve_captcha 尝试 {attempt + 1}/4")
        try:
            sb.solve_captcha()
        except Exception as e:
            print(f"  solve_captcha 异常: {e}")

        time.sleep(2)
        if _is_solved(sb):
            print("✅ solve_captcha 通过")
            return True

        # 3. 兜底：CDP 级点击 Turnstile 外层容器
        try:
            sb.cdp.gui_click_element("#turnstile-widget div")
        except Exception:
            try:
                sb.cdp.gui_click_element("#turnstile-captcha div")
            except Exception:
                pass

        time.sleep(2)
        if _is_solved(sb):
            print("✅ CDP gui_click_element 通过")
            return True

    # 4. 最后等待 token 生成
    for _ in range(15):
        time.sleep(1)
        if _is_solved(sb):
            print("✅ 等待后通过")
            return True

    print("❌ Turnstile 多次尝试仍未通过")
    return False


def fill_login_form(sb, email: str, password: str) -> bool:
    if not email or not password:
        print(f"❌ 环境变量为空 EMAIL={bool(email)} PASSWORD={bool(password)}")
        return False
    try:
        result = sb.execute_script(_FILL_JS, email, password)
        print(f"📝 JS 填写: {result}")
        if result and result.get("ok"):
            return True
    except Exception as e:
        print(f"⚠️ JS 填表: {e}")

    for sel in [
        'input[placeholder*="email" i]',
        'input[placeholder*="Username" i]',
        'input[type="email"]',
        'input[type="text"]',
        'input[name="username"]',
        'input[name="email"]',
    ]:
        try:
            if sb.is_element_present(sel):
                sb.click(sel)
                time.sleep(0.2)
                try:
                    sb.clear(sel)
                except Exception:
                    pass
                sb.type(sel, email)
                print(f"✅ type 邮箱: {sel}")
                break
        except Exception:
            continue
    try:
        if sb.is_element_present("input[type='password']"):
            sb.click("input[type='password']")
            time.sleep(0.2)
            try:
                sb.clear("input[type='password']")
            except Exception:
                pass
            sb.type("input[type='password']", password)
            print("✅ type 密码")
            return True
    except Exception as e:
        print(f"⚠️ 填密码: {e}")
    return False


def _click_sign_in(sb) -> None:
    for text in ["Sign in", "Login", "Log in", "登录"]:
        try:
            btn = f'button:contains("{text}")'
            if sb.is_element_present(btn):
                sb.click(btn)
                print(f"✅ 点击: {text}")
                return
        except Exception as e:
            print(f"  点按钮失败 {text}: {e}")
    try:
        sb.press_keys("input[type='password']", "\n")
        print("⌨️ 回车提交")
    except Exception:
        pass


def _wait_login_form(sb, timeout: int = 30) -> bool:
    for i in range(timeout):
        if sb.is_element_present("input[type='password']"):
            print(f"✅ 密码框出现（{i + 1}s）")
            return True
        src = (sb.get_page_source() or "").lower()
        if "sign in" in src and "password" in src:
            time.sleep(1)
            if sb.is_element_present("input[type='password']"):
                print(f"✅ 密码框出现（文案后 {i + 1}s）")
                return True
        time.sleep(1)
    return False


def login(sb) -> bool:
    print(f"🌐 打开登录页: {LOGIN_URL}")

    for open_try in range(2):
        try:
            sb.uc_open_with_reconnect(LOGIN_URL, reconnect_time=8)
        except Exception as e:
            print(f"⚠️ 打开异常: {e}")
        time.sleep(4)
        if _wait_login_form(sb, timeout=25):
            break
        print(f"⚠️ 第 {open_try + 1} 次未等到登录表单，重试...")
        shot(sb, f"login_wait_{open_try + 1}.png", "⚠️ 等待登录表单", push=False)
    else:
        shot(sb, "login_wait.png", "⚠️ 等待登录表单超时")

    if not fill_login_form(sb, EMAIL, PASSWORD):
        print("⚠️ 首次填表失败，再等 5s...")
        time.sleep(5)
        if not _wait_login_form(sb, timeout=10) or not fill_login_form(sb, EMAIL, PASSWORD):
            shot(sb, "login_no_form.png", "❌ 填表失败")
            return False
    print("✅ 已填账号密码")
    time.sleep(1.5)

    print("⏳ 检查登录页 Turnstile...")
    if sb.execute_script(_EXISTS_JS) or "verify you are human" in (sb.get_page_source() or "").lower():
        if not handle_turnstile(sb):
            shot(sb, "login_turnstile_fail.png", "❌ 登录页 Turnstile 失败")
            return False
    else:
        print("ℹ️ 登录页无 Turnstile")

    print("🖱️ 提交登录...")
    _click_sign_in(sb)
    time.sleep(3)

    # 提交后可能再次出现 Turnstile（部分面板会在提交时动态加载）
    if sb.execute_script(_EXISTS_JS) and not _is_solved(sb):
        print("🔐 提交后出现 Turnstile，再次处理...")
        if not handle_turnstile(sb):
            shot(sb, "login_turnstile_after_submit.png", "❌ 提交后 Turnstile 失败")
            return False
        _click_sign_in(sb)
        time.sleep(2)

    print("⏳ 等待登录成功...")
    for _ in range(30):
        time.sleep(1)
        url = (sb.get_current_url() or "").lower()
        src = (sb.get_page_source() or "").lower()

        if any(k in src for k in ("invalid credentials", "incorrect password", "these credentials do not match")):
            print("❌ 账号或密码错误")
            shot(sb, "login_bad.png", "❌ Invalid credentials")
            return False

        if "/auth/login" in url:
            if "success!" in src:
                print("⏳ 盾已 Success，再次点击 Sign in...")
                _click_sign_in(sb)
                time.sleep(2)
            continue

        if any(k in url for k in ("/server", "/account", "/dashboard")):
            print(f"✅ 登录成功: {sb.get_current_url()}")
            return True
        if any(k in src for k in ("sign out", "logout", "dashboard", "your servers")):
            print(f"✅ 登录成功: {sb.get_current_url()}")
            return True

    print(f"❌ 登录超时: {sb.get_current_url()}")
    shot(sb, "login_failed.png", "❌ 登录超时")
    return False


def check_and_power_on(sb) -> None:
    print(f"\n🖥️ 服务器页: {SERVER_URL}")
    sb.open(SERVER_URL)
    time.sleep(5)
    shot(sb, "server_page.png", "🖥️ 服务器 Overview")

    src = (sb.get_page_source() or "").lower()
    offline = any(k in src for k in ("offline", "stopped", "installing", "离线"))
    online = any(k in src for k in ("online", "running", "starting", "在线"))
    print(f"状态启发式 online={online} offline={offline}")

    if online and not offline:
        print("✅ 在线，跳过开机")
        return

    for name in ["Start", "Power On", "开机", "Start Server"]:
        try:
            sel = f'button:contains("{name}")'
            if sb.is_element_visible(sel, timeout=2):
                sb.click(sel)
                print(f"✅ 开机: {name}")
                time.sleep(6)
                shot(sb, "after_start.png", f"⚡ 已点开机 {name}")
                send_tg("⚡", "已尝试开机", name)
                return
        except Exception:
            continue
    print("⚠️ 未找到 Start 按钮")
    shot(sb, "no_start.png", "⚠️ 未找到开机按钮", push=True)


def do_renew(sb) -> bool:
    """
    聚焦概览页的精确续期流程。返回 True 表示续期成功。
    """
    print(f"\n🔄 前往服务器概览页执行续期: {SERVER_URL}")
    sb.open(SERVER_URL)
    time.sleep(4)

    url_now = (sb.get_current_url() or "").lower()
    if "/auth/login" in url_now:
        print("❌ 会话已过期，请重新登录")
        shot(sb, "renew_session_expired.png", "❌ 续期时会话过期", push=True)
        return False

    shot(sb, "renew_overview_before.png", "📄 续期前概览页", push=False)

    renew_btn_found = False
    renew_btn_enabled = False
    btn = None

    def _is_enabled(el):
        try:
            dis = el.get_attribute("disabled")
            if dis is None:
                return True
            return str(dis).strip().lower() in ("false", "")
        except Exception:
            return False

    # 精确匹配文本为 renew 的 button/a
    try:
        xpath_exact = (
            "//button[normalize-space(translate(., 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'))='renew']"
            " | //a[normalize-space(translate(., 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'))='renew']"
        )
        btn = sb.driver.find_element(By.XPATH, xpath_exact)
        renew_btn_found = True
        renew_btn_enabled = _is_enabled(btn)
        print(f"🔍 找到 Renew 按钮，可用状态: {renew_btn_enabled}")
    except Exception:
        print("🔍 未找到精确的 'Renew' 按钮")

    # 模糊匹配：包含 renew 但不包含 " in "（排除 "Renew in 2 days"）
    if not renew_btn_found:
        try:
            xpath_fuzzy = (
                "//button[contains(translate(normalize-space(.), 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), 'renew') "
                "and not(contains(translate(normalize-space(.), 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), ' in '))]"
                " | //a[contains(translate(normalize-space(.), 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), 'renew') "
                "and not(contains(translate(normalize-space(.), 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'), ' in '))]"
            )
            btn = sb.driver.find_element(By.XPATH, xpath_fuzzy)
            renew_btn_found = True
            renew_btn_enabled = _is_enabled(btn)
            print(f"🔍 模糊匹配找到 Renew 元素，可用状态: {renew_btn_enabled}")
        except Exception:
            pass

    if not renew_btn_found or btn is None:
        print("ℹ️ 未找到 Renew 按钮。续期窗口可能尚未开放（到期前3天），或需 Discord Boost。")
        send_tg("ℹ️", "未找到续期按钮", f"服务器 {SERVER_ID} 可能未进入续期窗口。")
        shot(sb, "renew_no_button.png", "ℹ️ 未找到 Renew 按钮")
        return False

    if not renew_btn_enabled:
        print("⏳ Renew 按钮被禁用（尚未进入续期窗口）。")
        send_tg("⏳", "续期按钮不可用", "尚未进入续期窗口，请于到期前3天内重试。")
        return False

    print("🖱️ 点击 Renew 按钮...")
    try:
        btn.click()
    except Exception:
        try:
            sb.driver.execute_script("arguments[0].click();", btn)
        except Exception as e:
            print(f"❌ 点击 Renew 失败: {e}")
            shot(sb, "renew_click_fail.png", "❌ 点击 Renew 失败")
            return False
    time.sleep(2)

    # 续期点击后可能触发 Turnstile
    if sb.execute_script(_EXISTS_JS) and not _is_solved(sb):
        print("🔐 续期操作触发 Turnstile，处理中...")
        if not handle_turnstile(sb):
            print("⚠️ Turnstile 未通过，续期可能失败")

    # 查找确认按钮
    confirm_clicked = False
    for confirm_text in ["Confirm", "Yes", "Renew", "确认", "确定", "继续"]:
        try:
            xpath_confirm = (
                f"//button[normalize-space(translate(., 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'))='{confirm_text.lower()}']"
                f" | //a[normalize-space(translate(., 'ABCDEFGHIJKLMNOPQRSTUVWXYZ', 'abcdefghijklmnopqrstuvwxyz'))='{confirm_text.lower()}']"
            )
            elems = sb.driver.find_elements(By.XPATH, xpath_confirm)
            for el in elems:
                if el.is_displayed():
                    el.click()
                    confirm_clicked = True
                    print(f"✅ 点击确认按钮: {confirm_text}")
                    time.sleep(3)
                    break
            if confirm_clicked:
                break
        except Exception:
            continue

    if not confirm_clicked:
        print("ℹ️ 未出现确认弹窗，续期可能已直接提交。")

    time.sleep(5)
    shot(sb, "renew_overview_after.png", "📄 续期后概览页")

    page_text = (sb.get_page_source() or "").lower()
    success_keywords = ["renewed", "extended", "续期成功", "已续期", "renewal successful"]
    if any(kw in page_text for kw in success_keywords):
        print("✅ 检测到续期成功提示。")
        send_tg("✅", "续期成功", f"服务器 {SERVER_ID} 已续期。")
        return True

    print("⚠️ 未检测到明确成功提示，续期结果待确认。")
    send_tg("⚠️", "续期结果待确认", f"服务器 {SERVER_ID} 续期操作已执行，请手动检查。")
    return False


def main() -> None:
    print("#" * 36)
    print("  Meowlix FreeGP Auto Renew (CDP Mode)")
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
                proxy = PROXY_SERVER
                print(f"🔗 代理可用: {proxy}")
        except Exception as e:
            print(f"⚠️ 代理不可用 ({e})，改用直连")
            proxy = None
    else:
        print("🌐 直连")

    # 关键改动：使用 xvfb=True + xvfb_metrics，并激活 CDP Mode
    with SB(
        uc=True,
        headed=True,               # 有头模式配合 Xvfb，不要用 headless
        xvfb=True,
        xvfb_metrics="1920,1080",
        proxy=proxy,
        locale_code="en",
        incognito=True,            # 避免残留 profile 被检测
        disable_csp=True,
    ) as sb:
        try:
            sb.set_window_size(1920, 1080)
        except Exception:
            pass

        # 激活 CDP Mode —— 这是过盾的关键
        try:
            sb.activate_cdp_mode(LOGIN_URL)
            sb.cdp.maximize()
        except Exception as e:
            print(f"⚠️ activate_cdp_mode 异常: {e}")

        try:
            if not login(sb):
                print("\n❌ 登录失败")
                send_tg("❌", "登录失败", "")
                raise SystemExit(1)

            send_tg("✅", "登录成功", "")
            check_and_power_on(sb)
            do_renew(sb)
            print("\n✅ 流程结束")
        except SystemExit:
            raise
        except Exception as e:
            print(f"\n❌ 异常: {e}")
            try:
                shot(sb, "error.png", f"❌ {str(e)[:200]}")
            except Exception:
                pass
            send_tg("❌", "脚本异常", str(e)[:200])
            raise SystemExit(1)


if __name__ == "__main__":
    main()
