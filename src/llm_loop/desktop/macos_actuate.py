"""M4 actuation: AX actions (primary) + CGEvent fallback channels (narrow).

A-level channel facts that shaped this module (2026-10-31 probe log §11.7):

- ``AXPress`` on a native AXCloseButton: delivered, err=0, window 1→0 (PROVEN).
- ``AXSetAttributeValue(kAXValue)`` on AXTextArea: write + readback identical
  (PROVEN).  This is the ONLY typing path M4 exposes — see next point.
- CGEvent keyboard letters: delivered but POLLUTED by the active input method
  (com.apple.inputmethod.SCIM pinyin-ABC splits "asd" into "a␣s␣d"; pure
  unicode events produce nothing).  Therefore M4 deliberately does NOT offer
  letter/character CGEvent typing: ``press_key`` accepts a closed set of
  non-IME-polluted named keys only (Enter/Escape/arrows/…).  For the same
  reason there is no CGEvent "type" fallback at all — AX set-value or refuse.

Element addressing reuses the M3 ``ax_ref`` index-path contract (path from
the APP root: first index = window index in AXWindows, then AXChildren
indexes), so a target id from a ``desktop_perceive(action=snapshot)`` receipt
resolves to the same element here.  Resolution is act-time exact addressing
(§6.1 T5): re-resolved from a live tree, never trusted from the request text.

Ownership (R3): ``resolve_window_element`` returns an INDEPENDENT wrapper
``MacAxElement(cf_retain(bound.ref))`` — the +1 retain travels with the
return value, while the internal candidate list (including the matched
element's old wrapper) is fully released before the caller sees it, so the
returned element stays alive until the caller releases it (the historical
bug returned the old wrapper whose ``release()`` zeroes ``_ref`` — dead on
arrival, 100% ``ax_ref_not_found`` on real machines).
``resolve_element_by_axref`` descends through ``attr("AXChildren")`` lists
(which retain the WHOLE sibling layer): it keeps exactly the path element,
releases the remaining siblings immediately, and releases each parent once
the next level is retained; the caller owns (and must ``release()``) the
returned element. Refcounts stay balanced on every path — no dangling refs,
no leaks, no double release.
"""

from __future__ import annotations

import contextlib
import ctypes
import hashlib
import os
import stat
import time
from typing import Any
from urllib.parse import unquote, urlsplit

from llm_loop.desktop.macos_ax import (
    MacAxElement,
    app_element,
    ax_read_attr,
    element_bounds,
    match_ax_windows_ex,
)
from llm_loop.desktop.macos_cf import (
    CFTypeRef,
    CGPoint,
    cf_array_count,
    cf_array_item,
    cf_release,
    cf_retain,
    cf_to_str,
    load_framework,
    make_cfstr,
)
from llm_loop.desktop.models import (
    ActOutcome,
    AxNode,
    BoundsPt,
    DesktopErrorCode,
    DispatchBasis,
    DispatchState,
    EffectState,
    VerificationState,
    WindowInfo,
    ax_error_reason,
    ax_error_to_code,
)

_ACT_READY = False


def _asf() -> ctypes.CDLL:
    global _ACT_READY
    lib = load_framework("ApplicationServices")
    if not _ACT_READY:
        lib.AXUIElementPerformAction.argtypes = [CFTypeRef, CFTypeRef]
        lib.AXUIElementPerformAction.restype = ctypes.c_int32
        lib.AXUIElementSetAttributeValue.argtypes = [
            CFTypeRef,
            CFTypeRef,
            CFTypeRef,
        ]
        lib.AXUIElementSetAttributeValue.restype = ctypes.c_int32
        lib.AXUIElementIsAttributeSettable.argtypes = [
            CFTypeRef, CFTypeRef, ctypes.POINTER(ctypes.c_bool),
        ]
        lib.AXUIElementIsAttributeSettable.restype = ctypes.c_int32
        _ACT_READY = True
    return lib


def _cg() -> ctypes.CDLL:
    lib = load_framework("CoreGraphics")
    lib.CGEventCreateMouseEvent.argtypes = [
        CFTypeRef,
        ctypes.c_uint32,
        CGPoint,
        ctypes.c_uint32,
    ]
    lib.CGEventCreateMouseEvent.restype = CFTypeRef
    lib.CGEventPost.argtypes = [ctypes.c_uint32, CFTypeRef]
    lib.CGEventPost.restype = None
    lib.CGEventPostToPid.argtypes = [ctypes.c_int32, CFTypeRef]
    lib.CGEventPostToPid.restype = None
    lib.CGEventCreateScrollWheelEvent.argtypes = [
        CFTypeRef,
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.c_int32,
    ]
    lib.CGEventCreateScrollWheelEvent.restype = CFTypeRef
    lib.CGEventCreateKeyboardEvent.argtypes = [CFTypeRef, ctypes.c_uint32, ctypes.c_bool]
    lib.CGEventCreateKeyboardEvent.restype = CFTypeRef
    lib.CGEventSetFlags.argtypes = [CFTypeRef, ctypes.c_uint64]
    lib.CGEventSetFlags.restype = None
    return lib


# CGEvent 常量（无 pyobjc，数值按 CGEventTypes.h 固定）
K_CGEVENT_TAP_HID = 0  # kCGHIDEventTap：与真实输入同层投递
K_CGEVENT_LEFT_MOUSE_DOWN = 1
K_CGEVENT_LEFT_MOUSE_UP = 2
K_CGSCROLL_EVENT_UNIT_LINE = 1
K_CGEVENT_FLAG_MASK_CONTROL = 0x1_0000
K_CGEVENT_FLAG_MASK_SHIFT = 0x2_0000
K_CGEVENT_FLAG_MASK_ALTERNATE = 0x8_0000


def _parse_ax_ref(ax_ref: str) -> list[int] | None:
    """ax_ref 索引路径（"0.2.1"）→ 索引列表；格式非法 → None。"""
    parts = str(ax_ref or "").strip().split(".")
    if not parts or any(not part.isdigit() for part in parts):
        return None
    return [int(part) for part in parts]


def _ax_window_candidates(app_ref: int) -> tuple[list[MacAxElement], int]:
    """读 app 的 AXWindows；返回 (retain 后的窗口元素列表, AX err)。

    S7（R1）：构造中途抛异常时，已 retain 的元素先释放再传播——不静默泄漏。
    """
    err, value = ax_read_attr(app_ref, "AXWindows")
    if err != 0 or not value:
        return [], err
    elements: list[MacAxElement] = []
    try:
        count = cf_array_count(value)
        for i in range(count):
            elements.append(MacAxElement(cf_retain(cf_array_item(value, i))))
        return elements, 0
    except BaseException:
        for el in elements:
            with contextlib.suppress(Exception):
                el.release()
        raise
    finally:
        cf_release(value)


def _release_ax_children(children: list[Any]) -> None:
    """释放 attr("AXChildren") 返回的兄弟元素层（R3 审计）。

    MacAxElement.attr() 的数组契约是**整层兄弟都被 retain**（所有权移交调用方）。
    调用方只要其中路径上的一个时，其余兄弟必须就地释放——否则每解析一层就
    泄漏一整层 retain。fake 元素无 release() 则跳过（与 traverse 的 _release 同口径）。
    """
    for item in children:
        release = getattr(item, "release", None)
        if callable(release):
            with contextlib.suppress(Exception):
                release()


def resolve_window_element(window: WindowInfo) -> tuple[MacAxElement | None, str | None]:
    """D4 匹配（复用 M3 match_ax_windows_ex）→ 唯一命中的窗口元素（调用方释放）。

    返回 (element, failure)；failure ∈ {"ax_unavailable","ax_window_unbound",
    "window_ambiguous"}，与 M3 AxView.failure 同口径。

    所有权约定（R3 修复）：返回**独立的新包装** ``MacAxElement(cf_retain(bound.ref))``，
    其 +1 retain 计数随返回值移交调用方；finally 释放 ``elements`` 全员（含 bound 的
    旧包装）。旧包装 release() 把自身 _ref 置 0 只影响旧包装对象——新包装持有同一
    条 CF 引用的独立 retain，依旧有效。调用方对新包装 release() 即完成计数守恒：
    不泄漏（旧包装各自 -1 抵各自的 +1）、不悬垂（返回值自带 +1）、不二次释放
    （新旧是两个对象，各 release 各自的计数）。历史缺陷：这里曾直接 ``return bound``
    ——bound 在 elements 里，finally 对它 release() 后调用方拿到 _ref=0 的死元素
    （真机 100% "ax_ref_not_found" → 误报 window_unbound），回归测试已钉死该行为。
    """
    app = app_element(window.pid)
    if app is None:
        return None, "ax_unavailable"
    try:
        elements, err = _ax_window_candidates(app.ref)
    finally:
        app.release()  # AXWindows 已读出并逐个 retain，app 元素即可释放
    try:
        if err != 0:
            return None, "ax_unavailable"
        if not elements:
            return None, "ax_window_unbound"
        candidates: list[tuple[int, str | None, BoundsPt]] = []
        for ax_index, el in enumerate(elements):
            bounds = element_bounds(el)
            if bounds is None:
                continue
            title = el.attr("AXTitle")
            candidates.append(
                (ax_index, title if isinstance(title, str) else None, bounds)
            )
        hits, _ = match_ax_windows_ex(window, candidates)
        if not hits:
            return None, "ax_window_unbound"
        if len(hits) > 1:
            return None, "window_ambiguous"
        bound = elements[hits[0]]
        # 独立新包装接管 +1（见 docstring）；finally 对 elements（含 bound 旧包装）
        # 的 release 不再影响返回给调用方的元素。
        return MacAxElement(cf_retain(bound.ref)), None
    finally:
        for el in elements:
            el.release()


def resolve_element_by_axref(window: WindowInfo, ax_ref: str) -> tuple[MacAxElement | None, str | None]:
    """act-time exact addressing：按 ax_ref 索引路径解析到活元素（调用方释放）。

    所有权（R3 审计修复）：每层 ``attr("AXChildren")`` retain 整层兄弟——只保留
    路径上的一个，其余兄弟选定下一级后立即释放；早退/异常分支释放当前整层。
    path[0] 的窗口元素包装由 ``resolve_window_element`` 交付，末级元素交调用方，
    全程 retain/release 计数守恒（修复前未选中兄弟层每次解析泄漏一组）。
    """
    path = _parse_ax_ref(ax_ref)
    if not path:
        return None, "ax_ref_invalid"
    el, failure = resolve_window_element(window)
    if el is None:
        return None, failure
    children: list[Any] = []
    try:
        for index in path[1:]:
            value = el.attr("AXChildren")
            children = value if isinstance(value, list) else []
            if not isinstance(value, list) or index >= len(value):
                _release_ax_children(children)
                el.release()  # S7（R1）：早退分支同样释放当前持有元素，不泄漏
                return None, "ax_ref_not_found"
            child = value.pop(index)  # 选定者移出：剩余兄弟下方统一释放（R3：不再泄漏兄弟层）
            _release_ax_children(value)
            children = []
            el.release()  # 上一级用完即放
            el = child
        return el, None
    except Exception:  # noqa: BLE001 - 解析失败按未命中，不猜
        with contextlib.suppress(Exception):
            _release_ax_children(children)
        with contextlib.suppress(Exception):
            el.release()
        return None, "ax_ref_not_found"


def _validated_ax_file_url(raw: Any) -> str | None:
    """Only a real, local, existing, non-symlink file:// Host document."""
    if not isinstance(raw, str) or not raw or len(raw) > 8192:
        return None
    parsed = urlsplit(raw)
    if (
        parsed.scheme != "file"
        or parsed.netloc not in ("", "localhost")
        or parsed.query
        or parsed.fragment
    ):
        return None
    try:
        path = unquote(parsed.path, encoding="utf-8", errors="strict")
        if (
            not path.startswith("/")
            or "\0" in path
            or os.path.realpath(path) != path
            or not os.path.isfile(path)
        ):
            return None
    except (OSError, UnicodeError, ValueError):
        return None
    return path


def _ax_value_is_settable(el: MacAxElement) -> bool:
    """Positive macOS AXValue settable evidence; AXRole is not sufficient."""
    try:
        lib = _asf()
        attr = make_cfstr("AXValue")
        try:
            result = ctypes.c_bool(False)
            err = int(lib.AXUIElementIsAttributeSettable(
                ctypes.c_void_p(el.ref), attr, ctypes.byref(result),
            ))
            return err == 0 and bool(result.value)
        finally:
            cf_release(attr)
    except Exception:  # noqa: BLE001 - unreadable Host proof must HOLD
        return False


def ax_editor_document_path(window: WindowInfo, ax_ref: str) -> str | None:
    """Read an exact editable AX target's file:// document from the live Host.

    No model-provided path, window title or inferred IDE tab name is accepted.
    A missing/remote/non-file document, symlink, or non-editable target stays
    HOLD. The caller must still verify the signed project file scope and
    re-read this Host evidence immediately before AXSetValue delivery.
    """
    el, _failure = resolve_element_by_axref(window, ax_ref)
    if el is None:
        return None
    try:
        if (
            el.attr("AXRole") not in ("AXTextArea", "AXTextField", "AXTextView")
            or el.attr("AXEditable") is not True
            or el.attr("AXEnabled") is False
        ):
            return None
        return _validated_ax_file_url(el.attr("AXDocument") or el.attr("AXURL"))
    finally:
        el.release()


def ax_editor_os_attested_document_path(window: WindowInfo, ax_ref: str) -> str | None:
    """Xcode/VS Code: bind a focused OS-writable editor to its Host window document.

    Some real editors expose file:// AXDocument only on AXWindow, and omit
    AXEditable on the AXTextArea. Never infer editability from role/title:
    require a positive native AXValue-settable query and editor ancestry.
    This is not available for terminals, other apps, or AXEditable=False.
    """
    bundle = str(window.bundle_id or "").lower()
    if bundle not in ("com.microsoft.vscode", "com.apple.dt.xcode"):
        return None
    parts = _parse_ax_ref(ax_ref)
    if parts is None or len(parts) < 2 or parts[0] != 0:
        return None

    root, _ = resolve_window_element(window)
    if root is None:
        return None
    try:
        if root.attr("AXRole") != "AXWindow":
            return None
        path = _validated_ax_file_url(root.attr("AXDocument") or root.attr("AXURL"))
    finally:
        root.release()
    if path is None:
        return None

    target, _ = resolve_element_by_axref(window, ax_ref)
    if target is None:
        return None
    saw_target_document = False
    try:
        if (
            target.attr("AXRole") not in ("AXTextArea", "AXTextField", "AXTextView")
            or target.attr("AXEditable") is not None
            or target.attr("AXEnabled") is False
            or target.attr("AXFocused") is not True
            or not _ax_value_is_settable(target)
        ):
            return None
        description = target.attr("AXDescription")
        if bundle == "com.microsoft.vscode":
            if (
                description != os.path.basename(path)
                or str(target.attr("AXRoleDescription") or "").strip().lower()
                not in ("editor", "编辑器")
            ):
                return None
        elif description != "Source Editor":
            return None
        # A target's explicit document identity must never disagree with the
        # signed window document, even if the filenames are identical.
        for name in ("AXDocument", "AXURL"):
            raw = target.attr(name)
            if raw not in (None, ""):
                if _validated_ax_file_url(raw) != path:
                    return None
                saw_target_document = True
    finally:
        target.release()

    # Host ancestry, not the model's target label, proves this is an editor
    # rather than an integrated terminal inside the same trusted IDE window.
    saw_editor = False
    prefixes = ax_ref.split(".")
    for depth in range(1, len(prefixes)):
        ancestor, _ = resolve_element_by_axref(window, ".".join(prefixes[:depth]))
        if ancestor is None:
            return None
        try:
            fields = tuple(str(ancestor.attr(name) or "") for name in (
                "AXRole", "AXSubrole", "AXTitle", "AXDescription", "AXIdentifier",
            ))
            ancestor_documents = tuple(
                ancestor.attr(name) for name in ("AXDocument", "AXURL")
            )
        finally:
            ancestor.release()
        for raw in ancestor_documents:
            if raw not in (None, ""):
                if _validated_ax_file_url(raw) != path:
                    return None
                if depth > 1:  # AXWindow alone does not bind a VS Code tab.
                    saw_target_document = True
        if any(
            marker in field.lower()
            for field in fields
            for marker in ("terminal", "xterm", "shell", "console", "pty")
        ):
            return None
        if bundle == "com.microsoft.vscode":
            saw_editor |= fields[3] == os.path.basename(path)
        else:
            saw_editor |= fields[4] == "editor context"
    # VS Code's Electron AXWindow path alone cannot distinguish two tabs with
    # the same filename. Missing full-path target/ancestor evidence stays HOLD.
    if bundle == "com.microsoft.vscode" and not saw_target_document:
        return None
    return path if saw_editor else None


def _xcode_focused_window_matches(window: WindowInfo) -> bool:
    """OS AXFocusedWindow must be the exact D4-bound Xcode window."""
    if str(window.bundle_id or "").lower() != "com.apple.dt.xcode":
        return False
    app = app_element(window.pid)
    if app is None:
        return False
    focused = 0
    bound = None
    try:
        if app.attr("AXFrontmost") is not True:
            return False
        err, focused = ax_read_attr(app.ref, "AXFocusedWindow")
        bound, _ = resolve_window_element(window)
        if err != 0 or not focused or bound is None:
            return False
        core = load_framework("CoreFoundation")
        core.CFEqual.argtypes = [CFTypeRef, CFTypeRef]
        core.CFEqual.restype = ctypes.c_bool
        return bool(core.CFEqual(ctypes.c_void_p(focused), ctypes.c_void_p(bound.ref)))
    except Exception:  # noqa: BLE001 - unreadable Host focus is HOLD
        return False
    finally:
        if focused:
            cf_release(focused)  # AXUIElementCopyAttributeValue returns owned +1
        if bound is not None:
            bound.release()
        app.release()


def _is_exact_xcode_save_item(item: MacAxElement) -> bool:
    """Reject Save All / Save As / arbitrary File menu actions."""
    return (
        item.attr("AXRole") == "AXMenuItem"
        and item.attr("AXIdentifier") == "ide_saveDocument:"
        and item.attr("AXMenuItemCmdChar") == "S"
        and item.attr("AXMenuItemCmdModifiers") == 0
        and item.attr("AXEnabled") is True
    )


def _xcode_press_exact_save_menu(window: WindowInfo) -> tuple[int | None, str]:
    """AXPress only File→Save (never global HID / Cmd+S / Save All)."""
    app = app_element(window.pid)
    if app is None:
        return None, "xcode_ax_app_unavailable"
    bar = None
    bar_items: list[Any] = []
    menus: list[Any] = []
    entries: list[Any] = []
    try:
        err, bar_ref = ax_read_attr(app.ref, "AXMenuBar")
        if err != 0 or not bar_ref:
            return None, "xcode_menu_bar_unavailable"
        # AXUIElementCopyAttributeValue follows CoreFoundation Copy (+1);
        # MacAxElement owns that copy, so an extra CFRetain would leak it.
        bar = MacAxElement(bar_ref)
        if bar.attr("AXRole") != "AXMenuBar":
            return None, "xcode_menu_bar_invalid"
        bar_items = bar.attr("AXChildren") or []
        files = [item for item in bar_items if (
            item.attr("AXRole") == "AXMenuBarItem"
            and item.attr("AXTitle") in ("File", "文件")
        )]
        if len(files) != 1:
            return None, "xcode_file_menu_ambiguous"
        menus = files[0].attr("AXChildren") or []
        if len(menus) != 1 or menus[0].attr("AXRole") != "AXMenu":
            return None, "xcode_file_menu_unavailable"
        entries = menus[0].attr("AXChildren") or []
        saves = [item for item in entries if _is_exact_xcode_save_item(item)]
        if len(saves) != 1:
            return None, "xcode_save_item_unavailable"
        # AXPress on the app menu acts on the *currently focused* document.
        # Rebind after menu discovery, immediately before the irreversible press.
        if not _xcode_focused_window_matches(window):
            return None, "xcode_focus_changed_before_press"
        try:
            return ax_press(saves[0]), ""
        except Exception:  # noqa: BLE001 - AXPress may already have dispatched
            return -1, "xcode_save_press_uncertain"
    except Exception:  # noqa: BLE001 - never substitute keyboard fallback
        return None, "xcode_save_menu_probe_failed"
    finally:
        _release_ax_children(entries)
        _release_ax_children(menus)
        _release_ax_children(bar_items)
        if bar is not None:
            bar.release()
        app.release()


def _xcode_save_hold(reason: str, *, dispatched: bool = False) -> ActOutcome:
    # EVO-20261128-e9aa6f51 R1：attempted 拆开 not_dispatched 两义——
    # dispatched=False 是「未进入投递」（前置校验失败）→ attempted=False；
    # dispatched=True 是「已投递但影响不确定」→ attempted=True + AX 通道 basis。
    return ActOutcome(
        ok=False,
        error=DesktopErrorCode.BACKEND_ERROR,
        detail=f"Xcode 精确文档保存 HOLD: {reason}（未放宽全局键盘权限）",
        verified=False if dispatched else None,
        dispatch_state=DispatchState.DISPATCHED if dispatched else DispatchState.NOT_DISPATCHED,
        effect_state=EffectState.UNKNOWN if dispatched else EffectState.NOT_OBSERVED,
        verification_state=VerificationState.FAILED if dispatched else VerificationState.UNAVAILABLE,
        verification_reason=reason,
        attempted=dispatched,  # R3-P0（REVISE subagent_3cec3f4079dd）：与上方注释极性一致
        dispatch_basis=DispatchBasis.AX_ACCEPTED if dispatched else None,
    )


def _xcode_live_document_path(window: WindowInfo, ax_ref: str) -> str | None:
    """Only a focused exact Xcode editor may be saved, regardless of AXEditable flavor."""
    editor, _ = resolve_element_by_axref(window, ax_ref)
    if editor is None:
        return None
    try:
        if editor.attr("AXFocused") is not True:
            return None
    finally:
        editor.release()
    return ax_editor_os_attested_document_path(window, ax_ref)


def _xcode_read_exact_regular_file(path: str) -> bytes | None:
    """Read-only O_NOFOLLOW + fstat; never follow a swapped document symlink."""
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > 1_048_576:
            return None
        data = source.read(1_048_577)
    return data if len(data) <= 1_048_576 else None


def ax_save_xcode_document(
    window: WindowInfo, ax_ref: str, expected_path: str, pre_save_sha256: str,
) -> ActOutcome:
    """Signed Task Xcode only: exact AX editor → AXPress File/Save → disk SHA.

    Caller must have checked Task Lease app+file, Lane/CAS, TCC, D4/D7 and
    fresh Host document binding. This native last-mile rechecks OS evidence;
    never accepts a model-supplied path, keyboard shortcut or arbitrary menu.
    """
    if (
        str(window.bundle_id or "").lower() != "com.apple.dt.xcode"
        or not isinstance(expected_path, str)
        or not expected_path.startswith("/")
        or os.path.realpath(expected_path) != expected_path
        or os.path.islink(expected_path)
        or len(pre_save_sha256) != 64
        or any(ch not in "0123456789abcdef" for ch in pre_save_sha256)
        or not _xcode_focused_window_matches(window)
        or _xcode_live_document_path(window, ax_ref) != expected_path
    ):
        return _xcode_save_hold("xcode_host_document_or_focus_changed")
    editor, _ = resolve_element_by_axref(window, ax_ref)
    if editor is None:
        return _xcode_save_hold("xcode_editor_unavailable")
    try:
        value = ax_read_value_string(editor)
    finally:
        editor.release()
    if not isinstance(value, str) or len(value.encode("utf-8")) > 1_048_576:
        return _xcode_save_hold("xcode_editor_text_unreadable_or_too_large")
    try:
        info = os.stat(expected_path, follow_symlinks=False)
        if not stat.S_ISREG(info.st_mode) or info.st_size > 1_048_576:
            return _xcode_save_hold("xcode_document_not_regular_or_too_large")
    except OSError:
        return _xcode_save_hold("xcode_document_stat_failed")
    try:
        disk_preimage = _xcode_read_exact_regular_file(expected_path)
    except OSError:
        return _xcode_save_hold("xcode_disk_preimage_unreadable")
    if (
        disk_preimage is None
        or hashlib.sha256(disk_preimage).hexdigest() != pre_save_sha256
        or not _xcode_focused_window_matches(window)
        or _xcode_live_document_path(window, ax_ref) != expected_path
    ):
        return _xcode_save_hold("xcode_document_preimage_or_identity_changed")
    err, reason = _xcode_press_exact_save_menu(window)
    if err is None:
        return _xcode_save_hold(reason)
    if err == -1:
        # D1（EVO-20261128-ec93bc32）：AXPress 抛异常 = 结果不可判定（可能已
        # 投递）。不得写「未投递成功」——对不可逆写盘动作，该文案会诱导不安全
        # 重试（T-05：不得把可能已发生改写成「从未发生」）。reason 原文保留。
        return ActOutcome(
            ok=False,
            error=DesktopErrorCode.BACKEND_ERROR,
            detail=f"Xcode File/Save AXPress 结果不可判定（可能已投递）：{reason}",
            ax_error=-1,
            dispatch_state=DispatchState.UNKNOWN,
            effect_state=EffectState.UNKNOWN,
            dispatch_basis=None,  # R3-P2.1：不可判定不声称 AX_ACCEPTED
        )
    if err != 0:
        return act_outcome_from_ax_err(err, "Xcode File/Save AXPress")
    # After a successful AXPress, a focus/document switch makes the effect
    # uncertain even if the originally bound file later has matching bytes.
    if (
        not _xcode_focused_window_matches(window)
        or _xcode_live_document_path(window, ax_ref) != expected_path
    ):
        return _xcode_save_hold("xcode_focus_or_document_changed_after_press", dispatched=True)
    expected_sha = hashlib.sha256(value.encode("utf-8")).digest()
    deadline = time.monotonic() + 8
    while True:
        try:
            saved = _xcode_read_exact_regular_file(expected_path)
            if saved is not None and hashlib.sha256(saved).digest() == expected_sha:
                return ActOutcome(
                    ok=True, verified=True, dispatch_state=DispatchState.DISPATCHED,
                    effect_state=EffectState.CONFIRMED, verification_state=VerificationState.PASSED,
                    verification_reason="xcode_exact_file_saved_to_disk",
                    dispatch_basis=DispatchBasis.AX_ACCEPTED,
                )
        except OSError:
            pass
        if time.monotonic() >= deadline:
            return _xcode_save_hold("xcode_disk_save_not_verified", dispatched=True)
        time.sleep(0.2)


def ax_press(el: MacAxElement) -> int:
    """AXUIElementPerformAction(el, "AXPress") → AX err。"""
    lib = _asf()
    action = make_cfstr("AXPress")
    try:
        return int(lib.AXUIElementPerformAction(ctypes.c_void_p(el.ref), action))
    finally:
        cf_release(action)


def ax_scroll_to_visible(el: MacAxElement) -> int:
    """AXUIElementPerformAction(el, "AXScrollToVisible") → AX err。

    scroll_into_view 专用：请求滚动容器把目标元素滚入可视区（滚动可逆，
    风险等级 act，不进 irreversible）。与 ax_press 同构——同走
    AXUIElementPerformAction，错误映射复用 act_outcome_from_ax_err。
    """
    lib = _asf()
    action = make_cfstr("AXScrollToVisible")
    try:
        return int(lib.AXUIElementPerformAction(ctypes.c_void_p(el.ref), action))
    finally:
        cf_release(action)


def ax_set_value(el: MacAxElement, text: str) -> int:
    """AXUIElementSetAttributeValue(el, "AXValue", CFString) → AX err（已实测通道）。"""
    lib = _asf()
    attr = make_cfstr("AXValue")
    value = make_cfstr(text)
    try:
        return int(
            lib.AXUIElementSetAttributeValue(ctypes.c_void_p(el.ref), attr, ctypes.c_void_p(value))
        )
    finally:
        cf_release(attr)
        cf_release(value)


def ax_read_value_string(el: MacAxElement) -> str | None:
    err, value_ref = ax_read_attr(el.ref, "AXValue")
    if err != 0 or not value_ref:
        return None
    try:
        return cf_to_str(value_ref)
    finally:
        cf_release(value_ref)


def cg_post_click(x_pt: float, y_pt: float) -> None:
    """全局点（单位=点）左键点击：HID tap 层 down+up。

    S4（R1）：CGEventCreateMouseEvent 返回空事件时不投递（与 cg_post_key 对齐），
    只释放已创建的事件句柄。
    P2-6（R2）：down/up **先成对创建成功，再开始投递**（all-or-nothing）——
    消除「down 已投递、up 创建失败 ⇒ 按钮卡在按下态」的部分失败窗口：
    任一事件创建失败 → 不投递任何事件（半点击比无点击危险，无需补偿），
    释放已建句柄并抛 OSError（投递层映射确定性错误码 + 审计行）。
    down 已投递而 up 投递异常时做一次补偿性重投（补偿释放）；仍失败则
    异常上抛。CGEventPost 无返回值、投递失败不可观测——该残余登记为
    未验证边界（见 dev report）。
    """
    lib = _cg()
    where = CGPoint(float(x_pt), float(y_pt))
    down = lib.CGEventCreateMouseEvent(None, K_CGEVENT_LEFT_MOUSE_DOWN, where, 0)
    up = lib.CGEventCreateMouseEvent(None, K_CGEVENT_LEFT_MOUSE_UP, where, 0)
    try:
        if not down or not up:
            raise OSError("CGEventCreateMouseEvent 未成对创建 down/up（点击未投递，无半点击）")
        lib.CGEventPost(K_CGEVENT_TAP_HID, down)
        try:
            lib.CGEventPost(K_CGEVENT_TAP_HID, up)
        except Exception:  # noqa: BLE001 - down 已投递：补偿性重投 up（释放按钮），仍失败则上抛
            lib.CGEventPost(K_CGEVENT_TAP_HID, up)
    finally:
        for event in (down, up):
            if event:
                cf_release(event)


def cg_post_scroll_to_pid(pid: int, lines: int) -> None:
    """滚轮事件定向投递到目标进程（不挪动用户光标）。lines 正=向上、负=向下。"""
    lib = _cg()
    event = lib.CGEventCreateScrollWheelEvent(
        None, K_CGSCROLL_EVENT_UNIT_LINE, 1, ctypes.c_int32(int(lines))
    )
    if not event:
        raise OSError("CGEventCreateScrollWheelEvent 返回空事件")
    try:
        lib.CGEventPostToPid(ctypes.c_int32(int(pid)), event)
    finally:
        cf_release(event)


def cg_post_key(keycode: int, flags: int) -> None:
    """命名键（闭合键集、非字母）keydown+keyup；flags 为 CGEventFlagMask 组合。

    P2-6（R2，与 cg_post_click 同缺陷类）：down/up 先成对创建成功再投递
    （all-or-nothing）——keydown 已投递而 keyup 创建失败会造成按键卡住
    （自动重复），该部分失败窗口必须消除；任一创建失败 → 不投递 + 抛
    OSError；up 投递异常做一次补偿性重投，仍失败则上抛。
    """
    lib = _cg()
    down = lib.CGEventCreateKeyboardEvent(None, ctypes.c_uint32(keycode), True)
    up = lib.CGEventCreateKeyboardEvent(None, ctypes.c_uint32(keycode), False)
    try:
        if not down or not up:
            raise OSError("CGEventCreateKeyboardEvent 未成对创建 down/up（按键未投递，无半按键）")
        lib.CGEventSetFlags(down, ctypes.c_uint64(flags))
        lib.CGEventSetFlags(up, ctypes.c_uint64(flags))
        lib.CGEventPost(K_CGEVENT_TAP_HID, down)
        try:
            lib.CGEventPost(K_CGEVENT_TAP_HID, up)
        except Exception:  # noqa: BLE001 - down 已投递：补偿性重投 up（释放按键），仍失败则上抛
            lib.CGEventPost(K_CGEVENT_TAP_HID, up)
    finally:
        for event in (down, up):
            if event:
                cf_release(event)


def act_outcome_from_ax_err(err: int, what: str) -> ActOutcome:
    """AX err → 确定性 ActOutcome（未知码按 backend_error，带原始原因文本）。

    D2（EVO-20261128-ec93bc32）：错误码走 models.ax_error_to_code 契约——
    已知码 → AX_UNAVAILABLE，未知码 → BACKEND_ERROR（兑现 docstring 承诺）。
    """
    if err == 0:
        return ActOutcome(
            ok=True, dispatch_state=DispatchState.DISPATCHED,
            dispatch_basis=DispatchBasis.AX_ACCEPTED,
        )
    reason = ax_error_reason(err)
    return ActOutcome(
        ok=False,
        error=ax_error_to_code(err),
        detail=f"{what} 未投递成功：{reason}",
        ax_error=err,
        dispatch_state=DispatchState.UNKNOWN,  # AX 返回错误码：已尝试、结果不可判定（§5.3）
        effect_state=EffectState.UNKNOWN,
        dispatch_basis=None,  # R3-P2.1：AX 报错=未接受，不得挂 AX_ACCEPTED
    )


def ax_fingerprint_nodes(nodes: tuple[AxNode, ...]) -> str:
    """节点指纹原料：ax_ref|role|title 序列（不含 value——type 写入会改 value）。"""
    return ";".join(f"{n.ax_ref}|{n.role or ''}|{n.title or ''}" for n in nodes)
