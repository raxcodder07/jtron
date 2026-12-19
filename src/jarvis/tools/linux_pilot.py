"""Linux OpenUltron Pilot Mode — native AT-SPI2 desktop accessibility control (Wayland & X11)."""

from __future__ import annotations

import asyncio
import json
import re
import subprocess
from typing import Any

_SYSTEM_PYTHON = "/usr/bin/python3"

_SENSITIVE_FIELD_RE = re.compile(
    r"(password|passwd|secret|cvv|cvc|card.?number|credit.?card|pin|otp|token)",
    re.IGNORECASE,
)

_RISKY_CLICK_RE = re.compile(
    r"\b(delete|remove|erase|format|wipe|uninstall|pay|buy|purchase|checkout|send|post|publish|confirm order)\b",
    re.IGNORECASE,
)

_ATSPI_HELPER = r"""
import json, sys, gi
gi.require_version("Atspi", "2.0")
from gi.repository import Atspi

INTERACTIVE_ROLES = {
    "push button", "toggle button", "check box", "radio button",
    "menu item", "check menu item", "radio menu item", "page tab",
    "link", "text", "entry", "password text", "combo box", "spin button",
    "list item", "tree item", "icon",
}

def safe_name(obj):
    try: return (obj.get_name() or "").strip()
    except Exception: return ""

def safe_role(obj):
    try: return (obj.get_role_name() or "").strip().lower()
    except Exception: return ""

def get_desktop():
    return Atspi.get_desktop(0)

def find_app(desktop, query):
    q = (query or "").strip().lower()
    best = None
    for i in range(desktop.get_child_count()):
        app = desktop.get_child_at_index(i)
        if not app:
            continue
        aname = safe_name(app).lower()
        if q and q in aname:
            return app
        for w in range(app.get_child_count()):
            win = app.get_child_at_index(w)
            if win and q and q in safe_name(win).lower():
                return app
        if not q and best is None and app.get_child_count() > 0:
            best = app
    return best

def walk(node, limit=250, depth=0, max_depth=9):
    if depth > max_depth or limit <= 0:
        return []
    out = []
    stack = [(node, depth)]
    while stack and len(out) < limit:
        cur, d = stack.pop(0)
        if not cur or d > max_depth:
            continue
        out.append(cur)
        try:
            cc = cur.get_child_count()
        except Exception:
            cc = 0
        for i in range(min(cc, 80)):
            try:
                ch = cur.get_child_at_index(i)
                if ch:
                    stack.append((ch, d + 1))
            except Exception:
                continue
    return out

def cmd_windows(desktop):
    items = []
    for i in range(desktop.get_child_count()):
        app = desktop.get_child_at_index(i)
        if not app:
            continue
        aname = safe_name(app)
        wc = app.get_child_count()
        if wc == 0:
            continue
        wins = []
        for w in range(wc):
            win = app.get_child_at_index(w)
            if win:
                wins.append(safe_name(win) or "(untitled)")
        items.append({"app": aname or "(unnamed)", "windows": wins})
    return {"ok": True, "windows": items}

def cmd_elements(desktop, app_query, limit=40):
    app = find_app(desktop, app_query)
    if not app:
        return {"ok": False, "error": f"App/window not found: {app_query}"}
    found = []
    for node in walk(app, limit=500):
        role = safe_role(node)
        name = safe_name(node)
        if role not in INTERACTIVE_ROLES:
            continue
        if not name and role not in ("text", "entry"):
            continue
        has_action = False
        try:
            ai = node.get_action_iface()
            has_action = bool(ai and ai.get_n_actions() > 0)
        except Exception:
            pass
        found.append({"role": role, "name": name[:80], "action": has_action})
        if len(found) >= limit:
            break
    return {"ok": True, "app": safe_name(app), "elements": found}

def cmd_click(desktop, app_query, target):
    app = find_app(desktop, app_query)
    if not app:
        return {"ok": False, "error": f"App/window not found: {app_query}"}
    tq = target.strip().lower()
    exact, partial = None, None
    for node in walk(app, limit=600):
        role = safe_role(node)
        name = safe_name(node).lower()
        if not name:
            continue
        if role not in INTERACTIVE_ROLES:
            continue
        if name == tq:
            exact = node
            break
        if tq in name and partial is None:
            partial = node
    node = exact or partial
    if not node:
        return {"ok": False, "error": f"Element '{target}' not found in {safe_name(app)}"}
    try:
        ai = node.get_action_iface()
        if ai and ai.get_n_actions() > 0:
            ok = ai.do_action(0)
            return {"ok": bool(ok), "clicked": safe_name(node), "role": safe_role(node), "app": safe_name(app)}
        return {"ok": False, "error": f"Element '{safe_name(node)}' has no clickable AT-SPI action"}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}

def cmd_type(desktop, app_query, field_query, text):
    app = find_app(desktop, app_query)
    if not app:
        return {"ok": False, "error": f"App/window not found: {app_query}"}
    fq = (field_query or "").strip().lower()
    target_node = None
    for node in walk(app, limit=600):
        role = safe_role(node)
        name = safe_name(node).lower()
        if role == "password text":
            if fq and fq in name:
                return {"ok": False, "error": "Refused: password field detected."}
            continue
        if role in ("text", "entry", "spin button"):
            if not fq or fq in name:
                target_node = node
                break
    if not target_node:
        return {"ok": False, "error": f"Editable field '{field_query}' not found in {safe_name(app)}"}
    try:
        et = target_node.get_editable_text_iface()
        if not et:
            return {"ok": False, "error": "Field is not editable via AT-SPI."}
        ok = et.set_text_contents(text)
        return {"ok": bool(ok), "field": safe_name(target_node) or "input", "app": safe_name(app)}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}

def cmd_read(desktop, app_query, max_chars=2500):
    app = find_app(desktop, app_query)
    if not app:
        return {"ok": False, "error": f"App/window not found: {app_query}"}
    parts = []
    seen = set()
    total = 0
    for node in walk(app, limit=400):
        name = safe_name(node)
        if name and name not in seen and len(name) >= 2:
            seen.add(name)
            parts.append(name)
            total += len(name) + 1
            if total >= max_chars:
                break
    return {"ok": True, "app": safe_name(app), "text": "\n".join(parts)[:max_chars]}

def main():
    req = json.loads(sys.stdin.read())
    desktop = get_desktop()
    action = req.get("action")
    if action == "windows":
        res = cmd_windows(desktop)
    elif action == "elements":
        res = cmd_elements(desktop, req.get("app", ""), int(req.get("limit", 40)))
    elif action == "click":
        res = cmd_click(desktop, req.get("app", ""), req.get("target", ""))
    elif action == "type":
        res = cmd_type(desktop, req.get("app", ""), req.get("field", ""), req.get("text", ""))
    elif action == "read":
        res = cmd_read(desktop, req.get("app", ""), int(req.get("max_chars", 2500)))
    else:
        res = {"ok": False, "error": f"Unknown pilot action: {action}"}
    print(json.dumps(res))

main()
"""


def _run_atspi(payload: dict[str, Any], timeout_s: float = 10.0) -> dict[str, Any]:
    try:
        proc = subprocess.run(
            [_SYSTEM_PYTHON, "-c", _ATSPI_HELPER],
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            timeout=timeout_s,
        )
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout).strip()[:240]
            return {"ok": False, "error": f"AT-SPI2 error: {err}"}
        return json.loads(proc.stdout.strip())
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "AT-SPI2 call timed out."}
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


async def pilot_list_windows() -> tuple[bool, str]:
    data = await asyncio.to_thread(_run_atspi, {"action": "windows"})
    if not data.get("ok"):
        return False, str(data.get("error", "Failed to list windows."))
    rows = data.get("windows", [])
    if not rows:
        return True, "No accessible desktop windows found."
    lines = ["Open Linux Desktop Windows (AT-SPI2):"]
    for item in rows:
        wins = ", ".join(item["windows"][:3])
        lines.append(f"  • {item['app']}: {wins}")
    return True, "\n".join(lines)


async def pilot_list_elements(app: str, limit: int = 35) -> tuple[bool, str]:
    data = await asyncio.to_thread(_run_atspi, {"action": "elements", "app": app, "limit": limit})
    if not data.get("ok"):
        return False, str(data.get("error", "Element inspection failed."))
    els = data.get("elements", [])
    if not els:
        return True, f"No interactive elements exposed by {data.get('app', app)}."
    lines = [f"Controls in '{data.get('app', app)}' ({len(els)} shown):"]
    for i, el in enumerate(els, 1):
        act = " [clickable]" if el.get("action") else ""
        lines.append(f"  {i:>2}. ({el['role']}) {el['name']}{act}")
    return True, "\n".join(lines)


async def pilot_click(app: str, target: str, *, approver: Any = None) -> tuple[bool, str]:
    if _RISKY_CLICK_RE.search(target):
        if approver is None:
            return False, f"Approval required before clicking potentially risky button '{target}'."
        approved = await approver(f"Pilot CLICK '{target}' in {app}", "Irreversible/sensitive UI action")
        if not approved:
            return False, "Pilot click denied by user."
    data = await asyncio.to_thread(_run_atspi, {"action": "click", "app": app, "target": target})
    if not data.get("ok"):
        return False, str(data.get("error", "Click failed."))
    return True, f"Pilot clicked ({data.get('role')}) '{data.get('clicked')}' in {data.get('app')}."


async def pilot_type(app: str, field: str, text: str) -> tuple[bool, str]:
    if _SENSITIVE_FIELD_RE.search(field):
        return False, "Refused by security policy: JARVIS Pilot never types into password, card, or OTP fields."
    data = await asyncio.to_thread(
        _run_atspi, {"action": "type", "app": app, "field": field, "text": text}
    )
    if not data.get("ok"):
        return False, str(data.get("error", "Type failed."))
    return True, f"Pilot typed into '{data.get('field')}' in {data.get('app')}."


async def pilot_read_window(app: str = "", max_chars: int = 2500) -> tuple[bool, str]:
    data = await asyncio.to_thread(
        _run_atspi, {"action": "read", "app": app, "max_chars": max_chars}
    )
    if not data.get("ok"):
        return False, str(data.get("error", "Read failed."))
    return True, f"[Screen/Window Text via AT-SPI2 — {data.get('app')}]\n{data.get('text', '')}"
