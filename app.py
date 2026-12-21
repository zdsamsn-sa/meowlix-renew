#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Meowlix FreeGP 自动登录 / 开机 / 续期
过盾: uc_gui_click_captcha（纯 UC Mode，对齐 Host-Ship）
续期: 概览页 Renew → 禁用态判断 → 确认弹窗 → 结果校验
"""

from __future__ import annotations

import os
import re
import time
import socket
import subprocess

import requests
from seleniumbase import SB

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

# ---------- JS ----------
_EXPAND_JS = """
(function() {
    var ts = document.querySelector('input[name="cf-turnstile-response"]');
    if (ts) {
        var el = ts;
        for (var i = 0; i < 20; i++) {
            el = el.parentElement;
            if (!el) break;
            var s = window.getComputedStyle(el);
            if (s.overflow === 'hidden' || s.overflowX === 'hidden' || s.overflowY === 'hidden')
                el.style.overflow = 'visible';
            el.style.minWidth = 'max-content';
        }
    }
    document.querySelectorAll('iframe').forEach(function(f){
        var s = (f.src || '');
        if (s.indexOf('challenges.cloudflare.com') !== -1 || s.indexOf('turnstile') !== -1) {
            f.style.width = '300px';
            f.style.height = '65px';
            f.style.minWidth = '300px';
            f.style.visibility = 'visible';
            f.style.opacity = '1';
            f.style.pointerEvents = 'auto';
        }
    });
    document.querySelectorAll('.cf-turnstile, [data-sitekey]').forEach(function(el){
        el.style.visibility = 'visible';
        el.style.opacity = '1';
        el.style.pointerEvents = 'auto';
    });
    return 'done';
})()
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

# 纯 UC Mode 下可用 arguments，但统一写成 IIFE 表达式更稳妥
_FILL_JS = """
(function(email, password) {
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
})('%s', '%s')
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


def _turnstile_exists(sb) -> bool:
    try:
        if sb.execute_script(_EXISTS_JS):
            return True
    except Exception:
        pass
    src = (sb.get_page_source() or "").lower()
    return ("verify you are human" in src or "cf-turnstile" in src or "success!" in src)


def handle_turnstile(sb, force: bool = False) -> bool:
    """纯 UC Mode 过盾：uc_gui_click_captcha 为主，uc_gui_handle_captcha 兜底。"""
    print("🔍 处理 Cloudflare Turnstile（纯 UC Mode）...")
    time.sleep(2)

    if _is_solved(sb):
        print("✅ 已静默通过")
        return True

    if not _turnstile_exists(sb) and not force:
        print("ℹ️ 未发现 Turnstile 标记")
        return True

    for _ in range(4):
        try:
            sb.execute_script(_EXPAND_JS)
        except Exception:
            pass
        time.sleep(0.4)

    for attempt in range(8):
        if _is_solved(sb):
            print(f"✅ Turnstile 通过（第 {attempt} 次前）")
            return True

        print(f"🖱️ 第 {attempt + 1}/8 次 uc_gui_click_captcha...")
        try:
            sb.uc_gui_click_captcha()
        except Exception as e:
            print(f"  ⚠️ uc_gui_click_captcha 异常: {e}")

        # 等待 token 或 Success
        for _ in range(16):
            time.sleep(0.5)
            if _is_solved(sb):
                print(f"✅ Turnstile 通过（第 {attempt + 1} 次）")
                return True

        # 备选：键盘方式
        if attempt in (1, 4, 6):
            print("  · 尝试 uc_gui_handle_captcha（键盘兜底）...")
            try:
                sb.uc_gui_handle_captcha()
            except Exception:
                pass
            for _ in range(10):
                time.sleep(0.5)
                if _is_solved(sb):
                    print("✅ 通过（uc_gui_handle_captcha）")
                    return True

        try:
            sb.execute_script(_EXPAND_JS)
        except Exception:
            pass

        if attempt in (2, 5):
            shot(sb, f"ts_round_{attempt + 1}.png", f"Turnstile 第{attempt + 1}轮", push=False)

    print("❌ Turnstile 8 轮均未通过")
    return _is_solved(sb)


def fill_login_form(sb, email: str, password: str) -> bool:
    if not email or not password:
        print(f"❌ 环境变量为空 EMAIL={bool(email)} PASSWORD={bool(password)}")
        return False

    try:
        # 安全转义，避免引号破坏 JS
        e = email.replace("\\", "\\\\").replace("'", "\\'")
        p = password.replace("\\", "\\\\").replace("'", "\\'")
        result = sb.execute_script(_FILL_JS % (e, p))
        print(f"📝 JS 填写: {result}")
        if result and result.get("ok"):
            return True
    except Exception as e:
        print(f"⚠️ JS 填表异常: {e}")

    # 回退：SeleniumBase 原生输入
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
        print(f"⚠️ 填密码异常: {e}")
    return False


def _click_sign_in(sb) -> None:
    for text in ["Sign in", "Login", "Log in", "登录"]:
        try:
            btn = f'button:contains("{text}")'
            if sb.is_element_present(btn):
                sb.click(btn)
                print(f"✅ 点击提交: {text}")
                return
        except Exception:
            continue
    try:
        t = sb.execute_script(
            """
            (function(){
                var btns = Array.from(document.querySelectorAll('button, input[type="submit"]'));
                for (var i = 0; i < btns.length; i++) {
                    var t = (btns[i].innerText || btns[i].value || '').trim();
                    if (/^sign in$/i.test(t) || /^log\\s*in$/i.test(t) || /^login$/i.test(t)) {
                        btns[i].click(); return t;
                    }
                }
                return null;
            })()
            """
        )
        if t:
            print(f"✅ JS 提交: {t}")
            return
    except Exception:
        pass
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
        return False

    if not fill_login_form(sb, EMAIL, PASSWORD):
        print("⚠️ 首次填表失败，再等 5s...")
        time.sleep(5)
        if not _wait_login_form(sb, timeout=10) or not fill_login_form(sb, EMAIL, PASSWORD):
            shot(sb, "login_no_form.png", "❌ 填表失败")
            return False

    print("✅ 已填账号密码")
    time.sleep(2)

    # 强制过盾（即使 _EXISTS_JS 暂时没检测到，也强制试一轮）
    print("🛡️ 强制 uc_gui_click_captcha 过盾...")
    ok = handle_turnstile(sb, force=True)
    if not ok and "success!" not in (sb.get_page_source() or "").lower():
        print("⚠️ 首次过盾未确认，再试一轮...")
        ok = handle_turnstile(sb, force=True)
    if not ok and "success!" not in (sb.get_page_source() or "").lower():
        print("⚠️ 过盾未确认，仍尝试提交一次")

    print("🖱️ 提交登录...")
    _click_sign_in(sb)
    time.sleep(3)

    # 提交后可能再次触发盾
    if _turnstile_exists(sb) and not _is_solved(sb):
        print("🔐 提交后再次出现 Turnstile，处理中...")
        if not handle_turnstile(sb, force=True):
            shot(sb, "login_turnstile_after_submit.png", "❌ 提交后 Turnstile 失败")
            return False
        _click_sign_in(sb)
        time.sleep(2)

    print("⏳ 等待登录成功...")
    for _ in range(30):
        time.sleep(1)
        url = (sb.get_current_url() or "").lower()
        src = (sb.get_page_source() or "").lower()

        if any(k in src for k in (
            "invalid credentials",
            "incorrect password",
            "invalid email or password",
            "these credentials do not match",
        )):
            print("❌ 账号或密码错误")
            shot(sb, "login_bad.png", "❌ Invalid credentials")
            return False

        if "/auth/login" in url:
            if "success!" in src:
                print("⏳ 盾已 Success，再次提交...")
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
    shot(sb, "server_page.png", "🖥️ 服务器 Overview", push=False)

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
                shot(sb, "after_start.png", f"⚡ 已点开机 {name}", push=False)
                send_tg("⚡", "已尝试开机", name)
                return
        except Exception:
            continue

    print("⚠️ 未找到 Start 按钮")
    shot(sb, "no_start.png", "⚠️ 未找到开机按钮", push=True)


# ---------- 续期逻辑（精确匹配 Renew）----------
def _find_renew_button_js(sb):
    js = """
    (function(){
        function visible(el){
            var r = el.getBoundingClientRect();
            return r.width > 0 && r.height > 0;
        }
        var els = Array.from(document.querySelectorAll('button, a, [role="button"]'));
        var found = [];
        for (var i = 0; i < els.length; i++) {
            var el = els[i];
            if (!visible(el)) continue;
            var txt = (el.innerText || el.textContent || '').trim().replace(/\\s+/g, ' ');
            var low = txt.toLowerCase();
            if (low === 'renew' || (low.indexOf('renew') !== -1 && low.indexOf(' in ') === -1 && low.indexOf('renew in') === -1)) {
                var disabled = !!(el.disabled
                    || el.getAttribute('disabled') !== null
                    || el.getAttribute('aria-disabled') === 'true'
                    || el.classList.contains('disabled'));
                found.push({ text: txt, disabled: disabled, tag: el.tagName.toLowerCase() });
            }
        }
        return { count: found.length, enabled: found.some(function(x){ return !x.disabled; }), items: found };
    })()
    """
    return sb.execute_script(js)


def _click_renew_button_js(sb):
    js = """
    (function(){
        function visible(el){
            var r = el.getBoundingClientRect();
            return r.width > 0 && r.height > 0;
        }
        var els = Array.from(document.querySelectorAll('button, a, [role="button"]'));
        for (var i = 0; i < els.length; i++) {
            var el = els[i];
            if (!visible(el)) continue;
            var txt = (el.innerText || el.textContent || '').trim().replace(/\\s+/g, ' ');
            var low = txt.toLowerCase();
            if (low === 'renew' || (low.indexOf('renew') !== -1 && low.indexOf(' in ') === -1 && low.indexOf('renew in') === -1)) {
                var disabled = !!(el.disabled
                    || el.getAttribute('disabled') !== null
                    || el.getAttribute('aria-disabled') === 'true'
                    || el.classList.contains('disabled'));
                if (disabled) continue;
                try { el.scrollIntoView({block: 'center', inline: 'center'}); } catch(e) {}
                el.click();
                return { clicked: true, text: txt };
            }
        }
        return { clicked: false };
    })()
    """
    return sb.execute_script(js)


def _click_confirm_dialog_js(sb):
    js = """
    (function(){
        var words = ['confirm', 'yes', 'renew', 'ok', 'continue', '确认', '确定', '继续'];
        var els = Array.from(document.querySelectorAll('button, a, [role="button"]'));
        for (var i = 0; i < els.length; i++) {
            var el = els[i];
            var r = el.getBoundingClientRect();
            if (r.width === 0 || r.height === 0) continue;
            if (el.disabled || el.getAttribute('aria-disabled') === 'true') continue;
            var t = (el.innerText || el.textContent || '').trim().toLowerCase();
            if (words.indexOf(t) !== -1) {
                el.click();
                return { clicked: true, text: t };
            }
        }
        return { clicked: false };
    })()
    """
    try:
        return sb.execute_script(js)
    except Exception:
        return {"clicked": False}


def do_renew(sb) -> bool:
    print(f"\n🔄 前往服务器概览页执行续期: {SERVER_URL}")
    sb.open(SERVER_URL)
    time.sleep(4)

    url_now = (sb.get_current_url() or "").lower()
    if "/auth/login" in url_now:
        print("❌ 会话已过期，请重新登录")
        shot(sb, "renew_session_expired.png", "❌ 续期时会话过期", push=True)
        return False

    shot(sb, "renew_overview_before.png", "📄 续期前概览页", push=False)

    info = None
    try:
        info = _find_renew_button_js(sb)
        print(f"🔍 Renew 按钮检测: {info}")
    except Exception as e:
        print(f"⚠️ 检测 Renew 按钮失败: {e}")

    if not info or not info.get("count"):
        print("ℹ️ 未找到 Renew 按钮。可能未进入续期窗口（到期前3天），或需 Discord Boost。")
        send_tg("ℹ️", "未找到续期按钮", f"服务器 {SERVER_ID} 可能未进入续期窗口。")
        shot(sb, "renew_no_button.png", "ℹ️ 未找到 Renew 按钮")
        return False

    if not info.get("enabled"):
        print("⏳ Renew 按钮存在但被禁用（尚未进入续期窗口）。")
        send_tg("⏳", "续期按钮不可用", "尚未进入续期窗口，请在到期前3天内重试。")
        return False

    print("🖱️ 点击 Renew 按钮...")
    clicked = _click_renew_button_js(sb)
    print(f"  · JS 点击结果: {clicked}")

    if not clicked or not clicked.get("clicked"):
        print("❌ 未能点击 Renew 按钮")
        shot(sb, "renew_click_fail.png", "❌ 点击 Renew 失败")
        return False

    time.sleep(2.5)

    # 续期点击后可能触发 Turnstile
    if _turnstile_exists(sb) and not _is_solved(sb):
        print("🔐 续期点击后触发 Turnstile，处理中...")
        if not handle_turnstile(sb, force=True):
            print("⚠️ 续期 Turnstile 未通过，但继续检查确认弹窗/结果")

    # 处理确认弹窗
    for _ in range(2):
        res = _click_confirm_dialog_js(sb)
        print(f"  · 确认弹窗点击: {res}")
        if res and res.get("clicked"):
            time.sleep(3)
            break
        time.sleep(0.5)

    time.sleep(5)
    shot(sb, "renew_overview_after.png", "📄 续期后概览页")

    page_text = (sb.get_page_source() or "").lower()
    success_keywords = [
        "renewed", "extended", "续期成功", "已续期",
        "renewal successful", "successfully renewed",
    ]
    if any(kw in page_text for kw in success_keywords):
        print("✅ 检测到续期成功提示。")
        send_tg("✅", "续期成功", f"服务器 {SERVER_ID} 已续期。")
        return True

    # 二次检查：按钮是否重新禁用
    try:
        after_info = _find_renew_button_js(sb)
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


def main() -> None:
    print("#" * 36)
    print("  Meowlix FreeGP Auto Renew (UC Mode)")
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

    # 关键：外部 xvfb-run 已提供 DISPLAY 时，不再嵌套启动 Xvfb
    use_xvfb = not bool(os.environ.get("DISPLAY"))
    print(f"🖥️ 内部 Xvfb: {use_xvfb}, DISPLAY={os.environ.get('DISPLAY')}")

    # 纯 UC Mode，不激活 CDP Mode
    with SB(
        uc=True,
        test=True,
        headed=True,
        headless=False,
        xvfb=use_xvfb,
        xvfb_metrics="1920,1080",
        proxy=proxy,
        locale_code="en",
    ) as sb:
        try:
            sb.set_window_size(1920, 1080)
        except Exception:
            pass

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
