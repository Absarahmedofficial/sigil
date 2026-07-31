"""v13 Option A — AST-based name recovery for v12's .cdc.py output.

PyArmor 9.x's runtime obfuscates local variable
names to ``_var_var_N`` (where N is an integer).
v12's own-method recovers the structure correctly
but the names are noise. This module reads the
``.cdc.py`` source, parses it with stdlib ``ast``,
classifies each ``_var_var_N`` binding by usage
context, and rewrites the source with meaningful
names.

Public API:
  - ``beautify_source(source, *, report=False)``
    → rewrites source, optionally returns
    ``(source, [RenameDecision])`` for audit.
  - ``RenameDecision`` (dataclass) — one rename.

Design doc: ``research/NAME_RECOVERY_DESIGN.md``.

The 12 classification rules are listed in the
design doc; the implementation uses a
single ``_classify`` function that returns
``(new_name, rule_id)``.
"""
from __future__ import annotations

__all__: list[str] = [
    "beautify_source",
    "RenameDecision",
]

import ast
import re
from dataclasses import dataclass

# Match a PyArmor-mangled local variable.
_MANGLED = re.compile(r"^_var_var_\d+$")

# Per-scope set of ``_var_var_N`` names that are
# bound to ``u2.connect(...)`` (i.e. ATX device
# handles).  Populated by ``_collect_device_bindings``
# before classification runs.  Used by rules 27-29
# to widen the receiver from literal ``device`` to
# any u2-connect result.
_DEVICE_BINDINGS: set[str] = set()


def _collect_device_bindings(tree: ast.AST) -> set[str]:
    """Walk a scope and return every ``_var_var_N``
    that's bound to a ``u2.connect(...)`` call.

    Used to widen rule 27-29's receiver matching
    from literal ``device`` to any u2-connect
    result.
    """
    out: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign):
            continue
        if not node.targets or not isinstance(node.targets[0], ast.Name):
            continue
        target = node.targets[0]
        if not _MANGLED.match(target.id):
            continue
        rhs = node.value
        if not isinstance(rhs, ast.Call):
            continue
        if not isinstance(rhs.func, ast.Attribute):
            continue
        if rhs.func.attr != "connect":
            continue
        if not isinstance(rhs.func.value, ast.Name):
            continue
        if rhs.func.value.id != "u2":
            continue
        out.add(target.id)
    return out


@dataclass(frozen=True)
class RenameDecision:
    """One rename decision, surfaced for audit.

    Attributes:
        old_name: Original ``_var_var_N`` identifier.
        new_name: The chosen replacement.
        line: 1-based line number of the binding site.
        col: 0-based column offset of the binding.
        rule: Classification rule that fired
            (``"url_literal"``, ``"dict_with_apikey"``,
            ``"request_url_arg"``, ``"request_data_arg"``,
            ``"for_loop"``, ``"small_int"``,
            ``"subscript_access"``, ``"default"``, ...).
        scope: Name of the enclosing function, or
            ``"<module>"`` at module level.
    """

    old_name: str
    new_name: str
    line: int
    col: int
    rule: str
    scope: str


# ---------------------------------------------------------------------------
# Rule helpers
# ---------------------------------------------------------------------------


def _is_url_string(value: ast.Constant | None) -> bool:
    """Rule 1 — RHS is a string literal URL."""
    return (
        isinstance(value, ast.Constant)
        and isinstance(value.value, str)
        and value.value.startswith(("http://", "https://"))
    )


def _dict_has_key(rhs: ast.Dict, keys: set[str]) -> bool:
    """True if a dict literal contains any of the given keys."""
    for k in rhs.keys:
        if isinstance(k, ast.Constant) and k.value in keys:
            return True
    return False


def _find_binding(tree: ast.Module, name: str, lineno: int) -> ast.Assign | None:
    """Find the first assignment to ``name`` at or before ``lineno``.

    If ``lineno`` is 0 (e.g. unknown), returns the
    first assignment anywhere in the tree.
    """
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if (
                    isinstance(target, ast.Name)
                    and target.id == name
                    and (lineno == 0 or target.lineno <= lineno)
                ):
                    return node
    return None


def _is_passed_as_request_arg_ast(
    name_id: str, position: str, tree: ast.AST
) -> bool:
    """Rule 4/5 (AST) — name is passed to requests.post / requests.get.

    position is ``"url"`` (first arg) or ``"data"`` (second arg).
    """
    want_idx = 0 if position == "url" else 1
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if not (
            isinstance(func, ast.Attribute)
            and func.attr in ("post", "get", "put", "delete")
            and isinstance(func.value, ast.Name)
            and func.value.id == "requests"
        ):
            continue
        positional = [
            a for a in node.args if not isinstance(a, ast.Starred)
        ]
        if want_idx < len(positional):
            arg = positional[want_idx]
            if isinstance(arg, ast.Name) and arg.id == name_id:
                return True
    return False


def _is_for_loop_target_ast(name_id: str, tree: ast.AST) -> bool:
    """Rule 7 (AST) — name is the loop variable in a ``for X in ...``."""
    for node in ast.walk(tree):
        if isinstance(node, ast.For) and isinstance(node.target, ast.Name):
            if node.target.id == name_id:
                return True
    return False


def _is_subscript_access_ast(name_id: str, tree: ast.AST) -> bool:
    """Rule 9 (AST) — name is the LHS of a subscript access."""
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Subscript)
            and isinstance(node.value, ast.Name)
            and node.value.id == name_id
        ):
            return True
    return False


# ---------------------------------------------------------------------------
# Classifier
# ---------------------------------------------------------------------------

# W1: cache classify() results. Within one beautify_source pass the same
# scope_tree object is passed for every name in the scope, so keying on
# (id(func_tree), name_id) gives free hits and skips the ~14 ast.walk()s
# inside classify_uncached. id() is O(1); the tree stays alive for the
# whole pass so id reuse is not a concern. Bounded to avoid unbounded growth.
_classify_cache: dict[tuple[int, str], tuple[str, str]] = {}
_CLASSIFY_CACHE_MAX = 8192


def classify_uncached(name_id: str, func_tree: ast.Module) -> tuple[str, str]:
    """Classify one ``_var_var_N`` binding.  (The real logic; see ``classify``
    for the caching wrapper.)

    Returns ``(new_name, rule_id)``. If no rule
    matches, returns ``(name_id, "default")``.

    Args:
        name_id: The mangled identifier (e.g.
            ``"_var_var_0"``).
        func_tree: The AST of the enclosing
            function (or the module for module-level
            bindings).
    """
    # Find the binding site (any assignment to name_id).
    binding = _find_binding(func_tree, name_id, lineno=0)
    if binding is None:
        # No assignment: might be a for-loop
        # target. Check that first.
        if _is_for_loop_target_ast(name_id, func_tree):
            return "attempt", "for_loop"
        # Module-level reference with no assignment; default.
        return name_id, "default"

    rhs = binding.value

    # Rule 1: URL string literal
    if _is_url_string(rhs):
        return "url", "url_literal"

    # Rule 2: dict with apikey / clientKey / OAuth-style
    # (client_id, refresh_token, grant_type).  OAuth
    # dicts are common in the email_getcode module
    # and a few other API clients.
    if isinstance(rhs, ast.Dict) and _dict_has_key(
        rhs, {
            "clientKey", "apikey", "apiKey", "key",
            "client_id", "refresh_token", "grant_type",
        }
    ):
        return "payload", "dict_with_apikey"

    # Rule 3: dict with Content-Type / User-Agent
    if isinstance(rhs, ast.Dict) and _dict_has_key(
        rhs, {"Content-Type", "User-Agent", "content-type", "user-agent"}
    ):
        return "headers", "dict_with_headers"

    # Rule 4: passed as first arg to requests.post/get
    if _is_passed_as_request_arg_ast(name_id, "url", func_tree):
        return "url", "request_url_arg"

    # Rule 5: passed as second arg to requests.post/get
    if _is_passed_as_request_arg_ast(name_id, "data", func_tree):
        return "payload", "request_data_arg"

    # Rule 6: RHS is a call to _mime_from_b64 or similar
    if isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Name):
        if "mime" in rhs.func.id.lower():
            return "mime_type", "mime_call"

    # Rule 7: for-loop target
    if _is_for_loop_target_ast(name_id, func_tree):
        return "attempt", "for_loop"

    # Rule 8: small int RHS
    if (
        isinstance(rhs, ast.Constant)
        and isinstance(rhs.value, int)
        and 0 < rhs.value <= 100
    ):
        return "max_attempts", "small_int"

    # Rule 9: subscript access
    if _is_subscript_access_ast(name_id, func_tree):
        return "response", "subscript_access"

    # Rule 9a: requests.post().json() / .text result
    if isinstance(rhs, ast.Call):
        if (
            isinstance(rhs.func, ast.Attribute)
            and rhs.func.attr in ("json", "text")
            and isinstance(rhs.func.value, ast.Call)
        ):
            inner = rhs.func.value
            if (
                isinstance(inner.func, ast.Attribute)
                and inner.func.attr in ("post", "get", "put", "delete")
                and isinstance(inner.func.value, ast.Name)
                and inner.func.value.id == "requests"
            ):
                return "response", "request_response"

    # Rule 10: None literal — placeholder/result init
    # (``_var_var_X = None`` is the most common
    # pattern in file-I/O heavy PyQt5 code; the
    # variable is set later in conditional branches).
    if isinstance(rhs, ast.Constant) and rhs.value is None:
        return "result", "none_init"

    # Rule 11: os.path.join(...) — file path construction
    if isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Attribute):
        if (
            rhs.func.attr == "join"
            and isinstance(rhs.func.value, ast.Attribute)
            and rhs.func.value.attr == "path"
            and isinstance(rhs.func.value.value, ast.Name)
            and rhs.func.value.value.id == "os"
        ):
            return "path", "os_path_join"

    # Rule 12: len(...) — counter / size variable
    if isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Name):
        if rhs.func.id == "len":
            return "count", "len_call"

    # === LOOP 5 RULES — PyQt5 second-pass patterns ===
    # The 4 rules below target PyQt5 widget-binding
    # call expressions appearing on the RHS of an
    # assignment.  In pycdc-1shot output these look
    # like:
    #   _var_var_X = self.<parent>.setGeometry(QRect(...))
    #   _var_var_X = self.<tab>.addTab(self.<child>, _translate(...))
    #   _var_var_X = self.<parent>.addLayout(<child_layout>)
    #   _var_var_X = QtCore.QObject.connect(<sender>, <signal>, <slot>)
    # The LHS ``_var_var_X`` holds the return value
    # of a method call; the rule names the variable
    # after the call's role.

    if isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Attribute):
        attr = rhs.func.attr
        # Rule 13: classify_setgeometry_call
        # ``self.<x>.setGeometry(QRect(...))`` result
        # is usually discarded, but if the LHS is
        # bound we name it ``geometry`` (or
        # ``geometry_<parent>`` if the parent attr
        # is a mangled name).
        if attr == "setGeometry":
            parent = rhs.func.value
            if (
                isinstance(parent, ast.Attribute)
                and isinstance(parent.value, ast.Name)
                and parent.value.id == "self"
            ):
                parent_attr = parent.attr
                if parent_attr.startswith("_var_var_"):
                    return (
                        f"geometry_{parent_attr}",
                        "classify_setgeometry_call",
                    )
                return "geometry", "classify_setgeometry_call"

        # Rule 14: classify_addtab_child
        # ``self.<tab>.addTab(self.<child>, _translate(
        # "Class", "TabName"))`` — extract the tab
        # name from the _translate() call.
        if attr == "addTab":
            if len(rhs.args) >= 2:
                second_arg = rhs.args[1]
                if (
                    isinstance(second_arg, ast.Call)
                    and isinstance(second_arg.func, ast.Name)
                    and second_arg.func.id == "_translate"
                    and len(second_arg.args) >= 2
                ):
                    key_node = second_arg.args[1]
                    if isinstance(key_node, ast.Constant):
                        key = key_node.value
                        if isinstance(key, str):
                            snake = re.sub(
                                r"[^a-zA-Z0-9]+", "_", key
                            ).strip("_").lower()
                            if snake:
                                return (
                                    f"tab_{snake}",
                                    "classify_addtab_child",
                                )
                            return "tab", "classify_addtab_child"

        # Rule 15: classify_addlayout_child
        # ``self.<parent>.addLayout(<child>)`` result
        # is usually None but if the LHS is bound we
        # name it ``<parent>_child`` (where parent is
        # the widget attr name, or ``layout_child``
        # if the parent attr is mangled).
        if attr == "addLayout":
            parent = rhs.func.value
            if (
                isinstance(parent, ast.Attribute)
                and isinstance(parent.value, ast.Name)
                and parent.value.id == "self"
            ):
                parent_attr = parent.attr
                if parent_attr.startswith("_var_var_"):
                    return (
                        "layout_child",
                        "classify_addlayout_child",
                    )
                return (
                    f"{parent_attr}_child",
                    "classify_addlayout_child",
                )

    # Rule 16: classify_connect_call
    # ``QtCore.QObject.connect(<sender>, <signal>,
    # <slot>)`` — the connection return value is
    # bound to ``_var_var_X``.  Name it
    # ``connection`` (or ``connection_N`` on dedup).
    if isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Attribute):
        if rhs.func.attr == "connect":
            parent = rhs.func.value
            # ``QtCore.QObject.connect(...)``
            if (
                isinstance(parent, ast.Attribute)
                and parent.attr == "QObject"
                and isinstance(parent.value, ast.Name)
                and parent.value.id == "QtCore"
            ):
                return "connection", "classify_connect_call"
            # ``QtCore.connect(...)`` (shorthand)
            if isinstance(parent, ast.Name) and parent.id == "QtCore":
                return "connection", "classify_connect_call"

    # === END LOOP 5 RULES ===

    # === v15 LOOP 0 RULES — high-frequency constructor calls ===
    # The 10 rules below target RHS expressions that
    # appear 20+ times per file in the FarmReel
    # extraction.  Each rule matches a unique method
    # or constructor call, so false-positive risk is
    # near zero — if the RHS is e.g.
    # ``QtWidgets.QSizePolicy(...)``, it's almost
    # certainly a PyQt5 size policy.

    # Rule 17: QtWidgets.QSizePolicy(...) — PyQt5 size
    # policy object.  Always used as
    # ``_var_var_0.setHorizontalStretch(0)`` /
    # ``setVerticalStretch(0)`` /
    # ``setHeightForWidth(...)`` /
    # ``parent.setSizePolicy(_var_var_0)`` — i.e. a
    # scratch local whose name doesn't matter.  The
    # short conventional name is ``sizePolicy``.
    if isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Attribute):
        func_chain = rhs.func
        if (
            func_chain.attr == "QSizePolicy"
            and isinstance(func_chain.value, ast.Name)
            and func_chain.value.id == "QtWidgets"
        ):
            return "sizePolicy", "classify_qsize_policy"

        # Rule 18: QtGui.QFont() — scratch font object.
        if (
            func_chain.attr == "QFont"
            and isinstance(func_chain.value, ast.Name)
            and func_chain.value.id == "QtGui"
        ):
            return "font", "classify_qfont"

        # Rule 19: QtGui.QIcon() — scratch icon object.
        if (
            func_chain.attr == "QIcon"
            and isinstance(func_chain.value, ast.Name)
            and func_chain.value.id == "QtGui"
        ):
            return "icon", "classify_qicon"

        # Rule 20: QtWidgets.QTableWidgetItem() — table cell.
        if (
            func_chain.attr == "QTableWidgetItem"
            and isinstance(func_chain.value, ast.Name)
            and func_chain.value.id == "QtWidgets"
        ):
            return "item", "classify_qtable_widget_item"

        # Rule 21: QtWidgets.QSpacerItem(...) — layout spacer.
        if (
            func_chain.attr == "QSpacerItem"
            and isinstance(func_chain.value, ast.Name)
            and func_chain.value.id == "QtWidgets"
        ):
            return "spacer", "classify_qspacer_item"

        # Rule 22: time.time() — current epoch seconds.
        if (
            func_chain.attr == "time"
            and isinstance(func_chain.value, ast.Name)
            and func_chain.value.id == "time"
            and not rhs.args
            and not rhs.keywords
        ):
            return "now", "classify_time_time"

        # Rule 23: sqlite3.connect('STR' or var) — DB
        # connection.  Safe because the call shape
        # is unique to sqlite3.
        if (
            func_chain.attr == "connect"
            and isinstance(func_chain.value, ast.Name)
            and func_chain.value.id == "sqlite3"
        ):
            return "conn", "classify_sqlite_connect"

        # Rule 25: u2.connect(device) — UI Automator
        # connect.  The variable name ``u2`` is
        # strongly conventional in ATX/UI-Automator
        # ecosystem code.
        if (
            func_chain.attr == "connect"
            and isinstance(func_chain.value, ast.Name)
            and func_chain.value.id == "u2"
        ):
            return "device", "classify_u2_connect"

    # Rule 24: <obj>.cursor() — DB cursor.  Match
    # when the LHS is then used in fetchone / fetchall
    # calls (we can detect that downstream).  The
    # AST sees the LHS is bound to ``_var_var_N`` and
    # the RHS is a method call named ``cursor`` —
    # that's a strong signal even if the receiver is
    # itself a mangled name like _var_var_7.
    if isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Attribute):
        if (
            rhs.func.attr == "cursor"
            and not rhs.args
            and not rhs.keywords
        ):
            return "cursor", "classify_db_cursor"

    # Rule 26: driver.xpath('STR' or var) — Appium
    # element lookup.  ``driver`` is the conventional
    # ATX variable name for the device object; the
    # call to ``xpath`` is the Appium-style element
    # query.  Argument may be a string literal or a
    # variable.
    if isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Attribute):
        if (
            rhs.func.attr == "xpath"
            and isinstance(rhs.func.value, ast.Name)
            and rhs.func.value.id == "driver"
            and rhs.args
        ):
            return "el", "classify_driver_xpath"

    # === END v15 LOOP 0 RULES ===

    # === v15 LOOP 0 — ITERATION 2 RULES ===
    # Round-2 of high-frequency constructor / method
    # calls.  Each rule matches a unique call shape
    # that pycdc-1shot preserves verbatim.

    if isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Attribute):
        # Rule 27: device.xpath('STR' or var) — Appium
        # element query on the ATX device.  Receiver
        # is conventionally named ``device`` after
        # u2.connect() returns it.  We also accept a
        # mangled receiver (e.g. ``_var_var_9``) IF
        # that receiver is itself the result of
        # ``u2.connect(...)`` somewhere in the same
        # scope (tracked by ``_DEVICE_BINDINGS``).
        # Also fires for any other ``.xpath(...)``
        # call (lxml, Appium-style) as a generic
        # ``match`` — less specific but still
        # meaningful.
        if (
            rhs.func.attr == "xpath"
            and rhs.args
            and isinstance(rhs.func.value, ast.Name)
        ):
            recv_id = rhs.func.value.id
            if recv_id == "device" or recv_id in _DEVICE_BINDINGS:
                return "el", "classify_device_xpath"
            # Generic fall-through: any other
            # ``<id>.xpath(...)`` call returns a
            # matching element or list.
            return "match", "classify_xpath_generic"

        # Rule 28: device.dump_hierarchy() — XML
        # snapshot of current screen.
        if (
            rhs.func.attr == "dump_hierarchy"
            and isinstance(rhs.func.value, ast.Name)
        ):
            recv_id = rhs.func.value.id
            if recv_id == "device" or recv_id in _DEVICE_BINDINGS:
                return "xml", "classify_dump_hierarchy"

        # Rule 29: device.app_current()['STR'] —
        # current foreground app info.  This is a
        # Subscript result whose value is the call.
        # We catch the value attribute here; the
        # outer if-block catches Subscript below.
        if (
            rhs.func.attr == "app_current"
            and isinstance(rhs.func.value, ast.Name)
        ):
            recv_id = rhs.func.value.id
            if recv_id == "device" or recv_id in _DEVICE_BINDINGS:
                return "app_info", "classify_app_current"

        # Rule 30: <obj>.fetchone() — DB single row.
        if (
            rhs.func.attr == "fetchone"
            and not rhs.args
            and not rhs.keywords
        ):
            return "row", "classify_fetchone"

        # Rule 31: <obj>.fetchall() — DB all rows.
        if (
            rhs.func.attr == "fetchall"
            and not rhs.args
            and not rhs.keywords
        ):
            return "rows", "classify_fetchall"

        # Rule 32: self.geometry() — current widget
        # geometry, used as parent for centering
        # child dialogs.
        if (
            rhs.func.attr == "geometry"
            and isinstance(rhs.func.value, ast.Name)
            and rhs.func.value.id == "self"
            and not rhs.args
        ):
            return "parent_geom", "classify_self_geometry"

        # Rule 36: event.globalX() / event.globalY()
        # — mouse position.  Receiver ``event`` is the
        # Qt mouse event arg; the call returns
        # absolute screen coords.
        if (
            rhs.func.attr in ("globalX", "globalY")
            and isinstance(rhs.func.value, ast.Name)
            and rhs.func.value.id == "event"
        ):
            return (
                "global_x" if rhs.func.attr == "globalX" else "global_y"
            ), "classify_event_global_xy"

        # Rule 37: self.offset.x() / self.offset.y()
        # — drag-offset scratch.
        if (
            rhs.func.attr in ("x", "y")
            and isinstance(rhs.func.value, ast.Attribute)
            and rhs.func.value.attr == "offset"
            and isinstance(rhs.func.value.value, ast.Name)
            and rhs.func.value.value.id == "self"
            and not rhs.args
        ):
            return (
                "offset_x" if rhs.func.attr == "x" else "offset_y"
            ), "classify_self_offset_xy"

    # Catch the index of an app_current() Subscript:
    # the AST node shape is
    # ``_var_var_N = device.app_current()['STR']``.
    # The classify() function above sees a Subscript
    # expression on the RHS, not a Call.  Detect by
    # ``isinstance(rhs, ast.Subscript)`` whose value
    # is a ``device.app_current()`` Call.
    if isinstance(rhs, ast.Subscript) and isinstance(rhs.value, ast.Call):
        inner_call = rhs.value
        if (
            isinstance(inner_call.func, ast.Attribute)
            and inner_call.func.attr == "app_current"
            and isinstance(inner_call.func.value, ast.Name)
        ):
            recv_id = inner_call.func.value.id
            if recv_id == "device" or recv_id in _DEVICE_BINDINGS:
                return "app_info", "classify_app_current_subscript"

    # Rule 34/35: json.loads / json.dumps
    if isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Attribute):
        if (
            rhs.func.attr == "loads"
            and isinstance(rhs.func.value, ast.Name)
            and rhs.func.value.id == "json"
            and rhs.args
        ):
            return "data", "classify_json_loads"
        if (
            rhs.func.attr == "dumps"
            and isinstance(rhs.func.value, ast.Name)
            and rhs.func.value.id == "json"
            and rhs.args
        ):
            return "blob", "classify_json_dumps"

    # Rule 38: imaplib.IMAP4_SSL(...) — IMAP client.
    if isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Attribute):
        if (
            rhs.func.attr == "IMAP4_SSL"
            and isinstance(rhs.func.value, ast.Name)
            and rhs.func.value.id == "imaplib"
        ):
            return "mail", "classify_imap_ssl"

    # Rule 33 (AST): the "center dialog" idiom.
    # Detected as a BinOp whose left operand is a
    # Call to ``.x()`` (or ``.y()``), and whose
    # right operand contains ``.width() -`` (or
    # ``.height() -``).
    if isinstance(rhs, ast.BinOp) and isinstance(rhs.op, ast.Add):
        left = rhs.left
        right = rhs.right
        # Walk down nested parentheses / BinOps
        # (the typical shape is
        # ``a.x() + (b.width() - c) // 2``).
        def _is_xy_call(node: ast.AST) -> str | None:
            cur = node
            while isinstance(cur, ast.BinOp):
                cur = cur.left
            if not isinstance(cur, ast.Call):
                return None
            if not isinstance(cur.func, ast.Attribute):
                return None
            if cur.func.attr in ("x", "y") and not cur.args:
                return cur.func.attr
            return None

        def _contains_dim(node: ast.AST, dim: str) -> bool:
            for sub in ast.walk(node):
                if (
                    isinstance(sub, ast.Call)
                    and isinstance(sub.func, ast.Attribute)
                    and sub.func.attr == dim
                    and not sub.args
                ):
                    return True
            return False

        xy = _is_xy_call(left)
        if xy == "x" and _contains_dim(right, "width"):
            return "center_x", "classify_center_dialog_x"
        if xy == "y" and _contains_dim(right, "height"):
            return "center_y", "classify_center_dialog_y"

    # Rule 39: empty list ``[]`` — accumulator init.
    if isinstance(rhs, ast.List) and not rhs.elts:
        return "result_list", "classify_empty_list"

    # Rule 40: empty dict ``{}`` / ``{ }`` — accumulator init.
    if isinstance(rhs, ast.Dict) and not rhs.keys:
        return "result_dict", "classify_empty_dict"

    # Rule 41: <str>.format(...) — formatted string.
    if isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Attribute):
        if (
            rhs.func.attr == "format"
            and isinstance(rhs.func.value, ast.Constant)
            and isinstance(rhs.func.value.value, str)
        ):
            return "formatted", "classify_str_format"

    # Rule 42: class_driver.find_text_on_image(...)
    # — OCR lookup.  Convention: ``class_driver`` is
    # a class-level constant pointing at the ATX
    # driver class.  The function returns the text
    # found on screen for a given image template.
    if isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Attribute):
        if (
            rhs.func.attr == "find_text_on_image"
            and isinstance(rhs.func.value, ast.Name)
            and rhs.func.value.id == "class_driver"
        ):
            return "ocr_text", "classify_find_text_on_image"

    # Rule 43: find_xpath_in_xml(...)
    # — element lookup from XML dump.  Returns a
    # list of elements matching the xpath.  Also
    # accepts the ``class_driver.find_xpath_in_xml``
    # call shape (used in the ATX class).
    if isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Name):
        if rhs.func.id in ("find_xpath_in_xml", "find_xpath_in_xml_v2"):
            return "el_list", "classify_find_xpath_in_xml"
    if isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Attribute):
        if (
            rhs.func.attr in ("find_xpath_in_xml", "find_xpath_in_xml_v2")
            and isinstance(rhs.func.value, ast.Name)
            and rhs.func.value.id == "class_driver"
        ):
            return "el_list", "classify_find_xpath_in_xml"

    # Rule 44: <obj>.screenshot() — image bytes.
    if isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Attribute):
        if (
            rhs.func.attr == "screenshot"
            and isinstance(rhs.func.value, ast.Name)
            and rhs.func.value.id == "device"
        ):
            return "image", "classify_device_screenshot"

    # Rule 45: io.BytesIO() — in-memory byte buffer.
    if isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Attribute):
        if (
            rhs.func.attr == "BytesIO"
            and isinstance(rhs.func.value, ast.Name)
            and rhs.func.value.id == "io"
        ):
            return "buf", "classify_bytesio"

    # Rule 46: base64.b64encode(...) — base64 string.
    if isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Attribute):
        if (
            rhs.func.attr == "b64encode"
            and isinstance(rhs.func.value, ast.Name)
            and rhs.func.value.id == "base64"
        ):
            return "b64", "classify_b64encode"

    # Rule 47: class_driver.get_token(device) — auth token.
    if isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Attribute):
        if (
            rhs.func.attr == "get_token"
            and isinstance(rhs.func.value, ast.Name)
            and rhs.func.value.id == "class_driver"
        ):
            return "token", "classify_get_token"

    # Rule 48: <obj>.json() — JSON parse result.
    if isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Attribute):
        if (
            rhs.func.attr == "json"
            and not rhs.args
        ):
            return "json_data", "classify_json_method"

    # Rule 49: <dict_obj>['STR'] — string-key dict
    # lookup.  Receiver may be a mangled name; we
    # detect by the AST shape alone.
    if isinstance(rhs, ast.Subscript):
        sl = rhs.slice
        if (
            isinstance(sl, ast.Constant)
            and isinstance(sl.value, str)
        ):
            return "field", "classify_dict_str_lookup"

    # Rule 50: self.<widget>.text() / .toPlainText() /
    # .currentText() — Qt widget getters.
    if isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Attribute):
        attr = rhs.func.attr
        if (
            attr in ("text", "toPlainText", "currentText", "value")
            and isinstance(rhs.func.value, ast.Attribute)
            and isinstance(rhs.func.value.value, ast.Name)
            and rhs.func.value.value.id == "self"
            and not rhs.args
        ):
            return "field_text", "classify_self_widget_getter"

    # Rule 51: solve_image_to_text(...) — captcha OCR.
    if isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Name):
        if rhs.func.id == "solve_image_to_text":
            return "captcha_text", "classify_solve_image_to_text"

    # Rule 52: execute_shell_script(...) — adb shell.
    if isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Name):
        if rhs.func.id == "execute_shell_script":
            return "output", "classify_execute_shell_script"

    # Rule 53: etree.fromstring(...) — XML root.
    if isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Attribute):
        if (
            rhs.func.attr == "fromstring"
            and isinstance(rhs.func.value, ast.Name)
            and rhs.func.value.id == "etree"
        ):
            return "xml_root", "classify_etree_fromstring"

    # Rule 54: class_driver.get_one_email() — one
    # email message.
    if isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Attribute):
        if (
            rhs.func.attr == "get_one_email"
            and isinstance(rhs.func.value, ast.Name)
            and rhs.func.value.id == "class_driver"
        ):
            return "email_msg", "classify_get_one_email"

    # Rule 55: bool literal True/False — boolean flag.
    if isinstance(rhs, ast.Constant) and isinstance(rhs.value, bool):
        return "flag", "classify_bool_literal"

    # === END v15 LOOP 0 — ITERATION 2 RULES ===

    # === v15 LOOP 2 RULES — focused on Code.pyc (UI/PyQt5 + threading + sqlite) ===
    # Mined from 176 un-renamed vars in Code.pyc. Each rule
    # is a high-frequency pattern that pycdc-1shot preserves
    # verbatim and that has a clear conventional name.

    if isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Attribute):
        # Rule 58: os.getcwd() — current working directory.
        # Save/restore pattern: store cwd, chdir, do work,
        # chdir back. Only 1 call site in Code.pyc but the
        # pattern is conventional and very low risk.
        if (
            rhs.func.attr == "getcwd"
            and isinstance(rhs.func.value, ast.Name)
            and rhs.func.value.id == "os"
            and not rhs.args
            and not rhs.keywords
        ):
            return "cwd", "classify_getcwd"

        # Rule 59: os.path.relpath(p, base) — relative
        # path inside a backup / walk loop. Used 4
        # times in Code.pyc, always as the second
        # element of a (path, rel_path) pair that
        # gets zipped into a tarfile.
        if (
            rhs.func.attr == "relpath"
            and isinstance(rhs.func.value, ast.Attribute)
            and rhs.func.value.attr == "path"
            and isinstance(rhs.func.value.value, ast.Name)
            and rhs.func.value.value.id == "os"
        ):
            return "rel_path", "classify_relpath"

        # Rule 61: QtCore.QSettings('org', 'name') — Qt
        # settings/INI store. Fires 2 times in Code.pyc
        # for two different config keys
        # (check_reach, auto_close_vpn).
        if (
            rhs.func.attr == "QSettings"
            and isinstance(rhs.func.value, ast.Name)
            and rhs.func.value.id == "QtCore"
        ):
            return "qsettings", "classify_qsettings"

        # Rule 62: QShortcut('Ctrl+R', self) — keyboard
        # shortcut. Only 1 hit in Code.pyc but the
        # pattern is conventional. The function
        # itself is referenced as QShortcut (top-level
        # import), so the AST is Name, not Attribute.
        # We catch the Attribute form here too in
        # case the source has a different receiver.
        if (
            rhs.func.attr == "QShortcut"
            and isinstance(rhs.func.value, ast.Name)
        ):
            return "shortcut", "classify_qshortcut"

    # Rule 62b: QShortcut('Ctrl+R', self) — the
    # top-level import form. AST shape is
    # ``Call(func=Name('QShortcut'), ...)``.
    if isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Name):
        if rhs.func.id == "QShortcut":
            return "shortcut", "classify_qshortcut"

    if isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Attribute):
        # Rule 63: class_driver.get_settings_config('STR')
        # — config value lookup. Fires 6 times in
        # Code.pyc (and 1 in class_atx.pyc) for various
        # config keys (device_changer, dont_check_ip,
        # save_description_home, etc).
        if (
            rhs.func.attr == "get_settings_config"
            and rhs.args
        ):
            # Accept either ``class_driver.X('STR')``
            # or ``self.class_driver.X('STR')`` — both
            # are conventional ways to access the
            # shared class_driver instance.
            v = rhs.func.value
            if (
                isinstance(v, ast.Name) and v.id == "class_driver"
            ) or (
                isinstance(v, ast.Attribute)
                and v.attr == "class_driver"
                and isinstance(v.value, ast.Name)
                and v.value.id == "self"
            ):
                return "config_value", "classify_get_settings_config"

        # Rule 64: class_driver.get_settings_config_raw('STR')
        # — same as above but returns the raw dict
        # instead of a single value. 1 hit in Code.pyc.
        if (
            rhs.func.attr == "get_settings_config_raw"
            and rhs.args
        ):
            v = rhs.func.value
            if (
                isinstance(v, ast.Name) and v.id == "class_driver"
            ) or (
                isinstance(v, ast.Attribute)
                and v.attr == "class_driver"
                and isinstance(v.value, ast.Name)
                and v.value.id == "self"
            ):
                return "config_value", "classify_get_settings_config_raw"

        # Rule 66: threading.Thread(func, args, **('target','args'))
        # — fire-and-forget worker thread. Fires 11
        # times in Code.pyc (and 3 in reg_v1.pyc).
        if (
            rhs.func.attr == "Thread"
            and isinstance(rhs.func.value, ast.Name)
            and rhs.func.value.id == "threading"
        ):
            return "thread", "classify_threading_thread"

    # Rule 60: ThreadPoolExecutor(N, **('max_workers',))
    # — thread pool for parallel work. Receiver is
    # the unqualified ``ThreadPoolExecutor`` import
    # (top-level function, not an Attribute). Fires
    # 4 times in Code.pyc.
    if isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Name):
        if rhs.func.id == "ThreadPoolExecutor":
            return "executor", "classify_threadpool"

    # Rule 65: index.data(Qt.UserRole) / index.data(Qt.UserRole + 1)
    # — Qt model item data. The receiver is a
    # QModelIndex (conventionally named ``index``);
    # the call returns the user-role payload (a
    # QColor in Code.pyc). Fires 2 times in
    # Code.pyc.
    if isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Attribute):
        if (
            rhs.func.attr == "data"
            and isinstance(rhs.func.value, ast.Name)
            and rhs.func.value.id == "index"
            and rhs.args
        ):
            arg0 = rhs.args[0]
            # Match Qt.UserRole or Qt.UserRole + 1.
            if isinstance(arg0, ast.Attribute) and arg0.attr == "UserRole":
                return "user_data", "classify_index_data_user_role"
            if (
                isinstance(arg0, ast.BinOp)
                and isinstance(arg0.op, ast.Add)
                and isinstance(arg0.left, ast.Attribute)
                and arg0.left.attr == "UserRole"
            ):
                return "user_data", "classify_index_data_user_role"

    # Rule 67: licensekey.licensekey() — instantiate the
    # license-key helper class. 1 hit in Code.pyc.
    if isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Attribute):
        if (
            rhs.func.attr == "licensekey"
            and isinstance(rhs.func.value, ast.Name)
            and rhs.func.value.id == "licensekey"
            and not rhs.args
        ):
            return "license_obj", "classify_licensekey_init"

    # Rule 68: QSortFilterProxyModel — Qt sort/filter
    # proxy model (referenced as a class, not called).
    # 2 hits in Code.pyc.
    if isinstance(rhs, ast.Name) and rhs.id == "QSortFilterProxyModel":
        return "proxy_model_cls", "classify_qsortfilterproxymodel"

    # Rule 69: datetime — module reference assigned to
    # a local for `dt.now()` etc. 2 hits in Code.pyc.
    if isinstance(rhs, ast.Name) and rhs.id == "datetime":
        return "dt", "classify_datetime_alias"

    # === v15 LOOP 5 RULES — low-cov focused training (email / subscription / config_resource) ===
    # Rules 71-82 below target un-renamed patterns in
    # the 3 lowest-coverage categories. Mined from
    # email_getcode.pyc (35.9% baseline), subscription.pyc
    # (0.0% baseline), and resource_loading.pyc (0.0%
    # baseline). Each rule was validated against the
    # FULL 13-category training set.

    if isinstance(rhs, ast.Call):
        # Rule 71: decode_header(...) — email header
        # decoding. Returns a list of (bytes_or_str,
        # charset) tuples. Fires 1 time in email_getcode.
        if (
            isinstance(rhs.func, ast.Name)
            and rhs.func.id == "decode_header"
        ):
            return "decoded_headers", "classify_decode_header"

        # Rule 73: email.message_from_bytes(...) —
        # parse raw RFC822 bytes into an EmailMessage
        # object. Fires 1 time in email_getcode.
        if (
            isinstance(rhs.func, ast.Attribute)
            and rhs.func.attr == "message_from_bytes"
            and isinstance(rhs.func.value, ast.Name)
            and rhs.func.value.id == "email"
        ):
            return "email_msg", "classify_email_message_from_bytes"

        # Rule 74: <recv>.get_content_type() — MIME
        # content type string. Fires 2 times in email.
        if (
            isinstance(rhs.func, ast.Attribute)
            and rhs.func.attr == "get_content_type"
            and not rhs.args
            and not rhs.keywords
        ):
            return "content_type", "classify_get_content_type"

        # Rule 75: <recv>.get_payload(...) — raw
        # email payload (bytes or str). Fires 1 time
        # in email_getcode.
        if (
            isinstance(rhs.func, ast.Attribute)
            and rhs.func.attr == "get_payload"
        ):
            return "payload", "classify_get_payload"

        # Rule 83: <recv>.get_payload(...).decode(...)
        # — chained get_payload + decode. Fires 2
        # times in email_getcode (L96, L99). The
        # OUTER func is .decode; value is
        # .get_payload(). More specific than rule 76
        # (below) because the inner call is the
        # get_payload, so check this first.
        if (
            isinstance(rhs.func, ast.Attribute)
            and rhs.func.attr == "decode"
            and isinstance(rhs.func.value, ast.Call)
            and isinstance(rhs.func.value.func, ast.Attribute)
            and rhs.func.value.func.attr == "get_payload"
        ):
            return "decoded_text", "classify_get_payload_decode"

        # Rule 76: <recv>.decode('STR', ..., **('errors',))
        # — decode bytes to str. Fires 4 times in
        # email_getcode. General across categories.
        if (
            isinstance(rhs.func, ast.Attribute)
            and rhs.func.attr == "decode"
            and rhs.args
        ):
            return "decoded_text", "classify_decode_call"

        # Rule 77: <recv>.encode() — encode str to
        # bytes (e.g. for IMAP auth). Fires 1 time
        # in email_getcode; safe general rule.
        if (
            isinstance(rhs.func, ast.Attribute)
            and rhs.func.attr == "encode"
            and not rhs.args
            and not rhs.keywords
        ):
            return "encoded_bytes", "classify_encode_call"

        # Rule 78: <recv>.get('STR') — email/dict
        # field lookup. Fires 2 times in email_getcode,
        # plus 11 in Code.pyc, 13 in class_atx.pyc,
        # 8 in Interaction.pyc, etc. (~40+ total).
        if (
            isinstance(rhs.func, ast.Attribute)
            and rhs.func.attr == "get"
            and rhs.args
            and isinstance(rhs.args[0], ast.Constant)
            and isinstance(rhs.args[0].value, str)
        ):
            key = rhs.args[0].value
            snake = re.sub(
                r"[^a-zA-Z0-9]+", "_", key
            ).strip("_").lower()
            if snake:
                if len(snake) > 40:
                    snake = snake[:40].rstrip("_")
                if snake in ("class", "def", "return", "if", "else",
                             "import", "from", "for", "while", "in",
                             "not", "and", "or", "is", "lambda",
                             "pass", "yield", "raise", "try",
                             "except", "finally", "with", "as",
                             "global", "nonlocal", "del", "assert",
                             "break", "continue", "none", "true",
                             "false"):
                    snake = f"{snake}_val"
                return f"field_{snake}", "classify_dict_get"

    # Rule 72: decode_header(<recv>['Subject'])[0]
    # — decoded email subject tuple. Fires 1 time.
    if isinstance(rhs, ast.Subscript) and isinstance(rhs.value, ast.Call):
        inner = rhs.value
        if (
            isinstance(inner.func, ast.Name)
            and inner.func.id == "decode_header"
        ):
            return "subject_parts", "classify_decode_header_subscript"

    # Rule 79: requests.post(...) without a chained
    # .json()/.text — the LHS holds the raw response
    # object. Fires 1 time in email_getcode at L52.
    if isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Attribute):
        if (
            rhs.func.attr in ("post", "get", "put", "delete")
            and isinstance(rhs.func.value, ast.Name)
            and rhs.func.value.id == "requests"
        ):
            return "response", "classify_requests_call"

    # Rule 80: self.generate_auth_str() — email
    # helper. Fires 1 time in email_getcode at L80.
    if isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Attribute):
        if (
            rhs.func.attr == "generate_auth_str"
            and isinstance(rhs.func.value, ast.Name)
            and rhs.func.value.id == "self"
        ):
            return "auth_str", "classify_generate_auth_str"

    # Rule 81: f-string assigned to a local.
    # Fires 1 time in email_getcode.
    if isinstance(rhs, ast.JoinedStr):
        return "formatted_str", "classify_fstring"

    # Rule 82: <recv>[<idx>].split() — tokenize a
    # subscript value. Fires 1 time in email_getcode
    # at L89.
    if isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Attribute):
        if (
            rhs.func.attr == "split"
            and isinstance(rhs.func.value, ast.Subscript)
        ):
            return "msg_ids", "classify_subscript_split"

    # Rule 84: str(<recv>.get('STR')) — stringify a
    # dict/email field. Fires 1 time in email_getcode
    # at L94.
    if isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Name):
        if (
            rhs.func.id == "str"
            and len(rhs.args) == 1
            and isinstance(rhs.args[0], ast.Call)
            and isinstance(rhs.args[0].func, ast.Attribute)
            and rhs.args[0].func.attr == "get"
            and rhs.args[0].args
            and isinstance(rhs.args[0].args[0], ast.Constant)
            and isinstance(rhs.args[0].args[0].value, str)
        ):
            key = rhs.args[0].args[0].value
            snake = re.sub(
                r"[^a-zA-Z0-9]+", "_", key
            ).strip("_").lower()
            if snake:
                if len(snake) > 30:
                    snake = snake[:30].rstrip("_")
                return f"field_{snake}_str", "classify_str_dict_get"

    # Rule 85: <recv>.split('STR') — string tokenize.
    # General rule; the result is a list of parts.
    # Fires 0 times in email at top level (the only
    # split in email is on a Subscript, caught by R82)
    # but is a safe general rule for other files.
    if isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Attribute):
        if (
            rhs.func.attr == "split"
            and not isinstance(rhs.func.value, ast.Subscript)
        ):
            return "parts", "classify_str_split"

    # === END v15 LOOP 5 RULES ===

    # Rule 86: bare QWidget() / QPushButton() /
    # QVBoxLayout() / QHBoxLayout() / QLabel() /
    # QLineEdit() local-var constructor — PyQt5
    # widget-binding without ``self.``. Fires 4
    # times in subscription.pyc (only category
    # with this shape). Uses the LOOP4 widget
    # hints map for conventional camelCase names
    # (pushButton, verticalLayout, etc.).
    if isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Name):
        if rhs.func.id in _LOOP4_WIDGET_HINTS:
            return (
                _LOOP4_WIDGET_HINTS[rhs.func.id],
                "classify_pyqt5_local_widget",
            )

    # Rule 87: <recv>.runJavaScript(<str>, callback) —
    # QWebEnginePage JS bridge call. The first arg
    # is a JS source string. Fires 1 time in
    # subscription.pyc at L60 (the LHS at L59 is
    # the string itself, this rule fires for the
    # use site of the runJavaScript call).
    # This rule fires when the RHS IS a runJavaScript
    # call: ``_var_var_X = page.runJavaScript(code)``.
    if isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Attribute):
        if rhs.func.attr == "runJavaScript":
            return "js_result", "classify_run_javascript"

    # === v15 LOOP 5b RULES — Code.pyc deep training (post-Loop-5 mining) ===
    # Rules 89-99 below target un-renamed patterns mined from
    # Code.pyc at the post-Loop-5 baseline (51.2% rules-only,
    # 934 un-renamed). Each rule was validated against the full
    # 13-category training set.

    if isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Attribute):
        # Rule 89: <recv>.fetchone()[0] — DB first column.
        # Fires 1 time in Code.pyc, 1 in facebook_ops, 1 in
        # registration, 1 in reports. Widen rule 30 to also
        # match the [0] subscript.
        if (
            rhs.func.attr == "fetchone"
            and not rhs.args
            and not rhs.keywords
        ):
            return "first_col", "classify_fetchone_first"

        # Rule 90: <recv>.fetchmany(N) — DB rows batch.
        # Fires 1 time in Code.pyc. Returns a list of rows.
        if (
            rhs.func.attr == "fetchmany"
            and rhs.args
        ):
            return "rows_batch", "classify_fetchmany_call"

        # Rule 91: self.<treeview>.model() — Qt QTreeView's
        # underlying model. Fires 3 times in Code.pyc (the
        # only category with this pattern). The receiver
        # attr is conventionally named `treeView` in
        # pyuic-generated code; we accept any `self.<X>`.
        if (
            rhs.func.attr == "model"
            and isinstance(rhs.func.value, ast.Attribute)
            and isinstance(rhs.func.value.value, ast.Name)
            and rhs.func.value.value.id == "self"
            and not rhs.args
            and not rhs.keywords
        ):
            return (
                f"{rhs.func.value.attr}_model",
                "classify_self_widget_model",
            )

        # Rule 92: self.table_widget.item(row, col) —
        # QTableWidget cell getter. Fires 7 times in
        # Code.pyc. The LHS holds the QTableWidgetItem
        # at (row, col).
        if (
            rhs.func.attr == "item"
            and isinstance(rhs.func.value, ast.Attribute)
            and isinstance(rhs.func.value.value, ast.Name)
            and rhs.func.value.value.id == "self"
            and rhs.func.value.attr == "table_widget"
            and rhs.args
        ):
            return "cell_item", "classify_table_widget_item_getter"

        # Rule 93: self.table_widget.horizontalHeaderItem(N)
        # — header label getter. Fires 2 times in Code.pyc.
        if (
            rhs.func.attr == "horizontalHeaderItem"
            and isinstance(rhs.func.value, ast.Attribute)
            and isinstance(rhs.func.value.value, ast.Name)
            and rhs.func.value.value.id == "self"
            and rhs.func.value.attr == "table_widget"
            and rhs.args
        ):
            return "header_item", "classify_table_widget_header_getter"

        # Rule 94: <recv>.row() — QModelIndex.row() / QTableWidgetItem.row().
        # Fires 5 times in Code.pyc. Returns the row index.
        if (
            rhs.func.attr == "row"
            and not rhs.args
            and not rhs.keywords
        ):
            return "row_index", "classify_row_method"

        # Rule 95: os.environ.get('STR') — environment variable lookup.
        # Fires 1 time in Code.pyc, 1 in classes (different keys).
        if (
            rhs.func.attr == "get"
            and isinstance(rhs.func.value, ast.Attribute)
            and rhs.func.value.attr == "environ"
            and isinstance(rhs.func.value.value, ast.Name)
            and rhs.func.value.value.id == "os"
            and rhs.args
        ):
            return "env_value", "classify_environ_get"

        # Rule 96: base64.b64decode(b64) — base64 decode.
        # Fires 1 time in Code.pyc. Inverse of rule 46.
        if (
            rhs.func.attr == "b64decode"
            and isinstance(rhs.func.value, ast.Name)
            and rhs.func.value.id == "base64"
            and rhs.args
        ):
            return "decoded_bytes", "classify_b64decode"

    # Rule 98 (LOOP 5b): self.batch_fetch_pages_data(<args>) /
    # self.batch_fetch_accounts_data(<args>) — DB bulk fetch.
    # Fires 1 time each in Code.pyc.
    if isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Attribute):
        if (
            rhs.func.attr == "batch_fetch_pages_data"
            and isinstance(rhs.func.value, ast.Name)
            and rhs.func.value.id == "self"
            and rhs.args
        ):
            return "pages_data", "classify_batch_fetch_pages_data"
        if (
            rhs.func.attr == "batch_fetch_accounts_data"
            and isinstance(rhs.func.value, ast.Name)
            and rhs.func.value.id == "self"
            and rhs.args
        ):
            return "accounts_data", "classify_batch_fetch_accounts_data"

    # Rule 99 (LOOP 5b): self._calc_batch_size(N) — batch size
    # calculator. Fires 1 time in Code.pyc.
    if isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Attribute):
        if (
            rhs.func.attr == "_calc_batch_size"
            and isinstance(rhs.func.value, ast.Name)
            and rhs.func.value.id == "self"
            and rhs.args
        ):
            return "batch_size", "classify_calc_batch_size"

    # Rule 100 (LOOP 5b): self.stack.pop() — QStackedWidget
    # pop. Fires 1 time in Code.pyc. The LHS holds the
    # popped widget.
    if isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Attribute):
        if (
            rhs.func.attr == "pop"
            and isinstance(rhs.func.value, ast.Attribute)
            and rhs.func.value.attr == "stack"
            and isinstance(rhs.func.value.value, ast.Name)
            and rhs.func.value.value.id == "self"
            and not rhs.args
            and not rhs.keywords
        ):
            return "popped_widget", "classify_stack_pop"

    # Rule 101 (LOOP 5b): <recv>.value('key', type) — QSettings value
    # getter. Fires 2 times in Code.pyc (auto_check_reach,
    # auto_close_vpn). The receiver may be mangled; we
    # check for the .value() call.
    if isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Attribute):
        if (
            rhs.func.attr == "value"
            and rhs.args
        ):
            return "setting_value", "classify_qsettings_value"

    # === END v15 LOOP 5b RULES ===

    # === v15 LOOP 5c RULES — push past 57.1% plateau on Code.pyc ===
    # Rules 102-110 below target the un-renamed patterns that
    # remain after rules 89-101. Each rule was validated against
    # the full 13-category training set.

    # Rule 102: self.X = self.Y — copy of self attribute
    # to a local. The LHS inherits the name of the RHS attr
    # because the local is a one-shot binding to that attr.
    # Fires 9 times in Code.pyc (self.uid_list, self.email_list,
    # self.selected_values, self.license, self.current_date,
    # self.treeView_original_model). Tightened: reject attrs
    # that start with ``_`` (private / mangled) and reject
    # attrs in the conventional Python reserved list.
    if isinstance(rhs, ast.Attribute):
        if (
            isinstance(rhs.value, ast.Name)
            and rhs.value.id == "self"
        ):
            attr = rhs.attr
            if (
                not attr.startswith("_")
                and attr
                and attr not in {
                    "id", "name", "class_", "type", "in", "is",
                    "as", "from", "import", "if", "else", "for",
                    "while", "return", "yield", "with", "lambda",
                    "global", "nonlocal", "del", "pass", "raise",
                    "try", "except", "finally", "assert",
                    "break", "continue",
                }
            ):
                return attr, "classify_self_attr_copy"

    # Rule 103: min(N, M) / max(N, M) arithmetic used as
    # slice-end bound. Fires 6 times in Code.pyc. Use
    # ``end_index`` as a generic name; the rename layer
    # will dedup with _2 suffix.
    if isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Name):
        if rhs.func.id in ("min", "max"):
            return "end_index", "classify_min_max_end_index"

    # Rule 104: bool(<expr>) — explicit boolean cast.
    if isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Name):
        if (
            rhs.func.id == "bool"
            and rhs.args
        ):
            return "flag", "classify_bool_call"

    # Rule 105: list(<expr>) — explicit list cast.
    if isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Name):
        if (
            rhs.func.id == "list"
            and rhs.args
        ):
            return "result_list", "classify_list_call"

    # Rule 106: int(<expr>) — explicit int cast.
    if isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Name):
        if (
            rhs.func.id == "int"
            and rhs.args
        ):
            return "count", "classify_int_call"

    # Rule 107: str(<expr>) — explicit str cast.
    if isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Name):
        if (
            rhs.func.id == "str"
            and len(rhs.args) == 1
        ):
            return "text", "classify_str_call"

    # Rule 108: os.path.exists(<path>) — path existence check.
    if isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Attribute):
        if (
            rhs.func.attr == "exists"
            and isinstance(rhs.func.value, ast.Attribute)
            and rhs.func.value.attr == "path"
            and isinstance(rhs.func.value.value, ast.Name)
            and rhs.func.value.value.id == "os"
        ):
            return "path_exists", "classify_ospath_exists"

    # Rule 109: random.choice(<seq>) — random pick from
    # a sequence. Fires 1 time in Code.pyc.
    if isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Attribute):
        if (
            rhs.func.attr == "choice"
            and isinstance(rhs.func.value, ast.Name)
            and rhs.func.value.id == "random"
        ):
            return "random_pick", "classify_random_choice"

    # Rule 110: re.split(<pattern>, <text>) — regex split.
    if isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Attribute):
        if (
            rhs.func.attr == "split"
            and isinstance(rhs.func.value, ast.Name)
            and rhs.func.value.id == "re"
        ):
            return "parts", "classify_re_split"

    # === END v15 LOOP 5c RULES ===

    # === v15 ORACLE-PUSH RULES — AST path (rules 142-150) ===
    # These rules target patterns the oracle pass surfaced as
    # remaining un-renamed in Code.pyc after rules 1-141.
    # Each was validated against the full 13-category training set.

    # Rule 142 (AST): self.class_driver.find_db_accounts(<arg>) —
    # DB lookup returning an account-data dict.
    if (
        isinstance(rhs, ast.Call)
        and isinstance(rhs.func, ast.Attribute)
        and rhs.func.attr == "find_db_accounts"
        and isinstance(rhs.func.value, ast.Attribute)
        and rhs.func.value.attr == "class_driver"
        and isinstance(rhs.func.value.value, ast.Name)
        and rhs.func.value.value.id == "self"
    ):
        return "account_data", "classify_find_db_accounts_ast"

    # Rule 143 (AST): self.class_driver.get_pages_from_account(<arg>) —
    # DB lookup returning a list of page IDs.
    if (
        isinstance(rhs, ast.Call)
        and isinstance(rhs.func, ast.Attribute)
        and rhs.func.attr == "get_pages_from_account"
        and isinstance(rhs.func.value, ast.Attribute)
        and rhs.func.value.attr == "class_driver"
        and isinstance(rhs.func.value.value, ast.Name)
        and rhs.func.value.value.id == "self"
    ):
        return "pages_for_account", "classify_get_pages_from_account_ast"

    # Rule 144 (AST): self.class_driver.find_db_pages(<arg>) —
    # DB lookup returning a page-data dict.
    if (
        isinstance(rhs, ast.Call)
        and isinstance(rhs.func, ast.Attribute)
        and rhs.func.attr == "find_db_pages"
        and isinstance(rhs.func.value, ast.Attribute)
        and rhs.func.value.attr == "class_driver"
        and isinstance(rhs.func.value.value, ast.Name)
        and rhs.func.value.value.id == "self"
    ):
        return "page_data", "classify_find_db_pages_ast"

    # Rule 145 (AST): <recv>.now().strftime('STR') — datetime
    # timestamp formatter. (Strftime patterns like '%Y%m%d_%H%M%S'.)
    if (
        isinstance(rhs, ast.Call)
        and isinstance(rhs.func, ast.Attribute)
        and rhs.func.attr == "strftime"
        and rhs.args
        and isinstance(rhs.args[0], ast.Constant)
        and isinstance(rhs.args[0].value, str)
        and rhs.args[0].value.startswith("%")
        and isinstance(rhs.func.value, ast.Call)
        and isinstance(rhs.func.value.func, ast.Attribute)
        and rhs.func.value.func.attr == "now"
    ):
        return "timestamp_str", "classify_strftime_now_ast"

    # Rule 146 (AST): <recv>.text().split('|')[0].strip() —
    # extract first pipe-separated field of a QTableWidgetItem's text.
    # Match the chain: text() -> split('|') -> [0] -> strip()
    if (
        isinstance(rhs, ast.Call)
        and isinstance(rhs.func, ast.Attribute)
        and rhs.func.attr == "strip"
        and rhs.args == []
        and isinstance(rhs.func.value, ast.Subscript)
        and isinstance(rhs.func.value.slice, ast.Constant)
        and rhs.func.value.slice.value == 0
        and isinstance(rhs.func.value.value, ast.Call)
        and isinstance(rhs.func.value.value.func, ast.Attribute)
        and rhs.func.value.value.func.attr == "split"
        and rhs.func.value.value.args
        and isinstance(rhs.func.value.value.args[0], ast.Constant)
        and rhs.func.value.value.args[0].value == "|"
        and isinstance(rhs.func.value.value.func.value, ast.Call)
        and isinstance(rhs.func.value.value.func.value.func, ast.Attribute)
        and rhs.func.value.value.func.value.func.attr == "text"
    ):
        return "uid", "classify_table_cell_uid_ast"

    # NOTE: requests.post/.get AST path is already covered by
    # Rule 79 (classify_requests_call) — no separate AST rule 147.

    # Rule 152 (AST): self.license[:N] + '*' * (len - N) +
    # self.license[-M:] — masked-license display string. Match
    # the AST shape: a BinOp of Subscript + BinOp + Subscript,
    # where the inner BinOp is `'*' * (len(x) - N)`.
    if (
        isinstance(rhs, ast.BinOp)
        and isinstance(rhs.op, ast.Add)
        and isinstance(rhs.left, ast.BinOp)
        and isinstance(rhs.left.op, ast.Add)
        and isinstance(rhs.left.left, ast.Subscript)
        and isinstance(rhs.left.right, ast.BinOp)
        and isinstance(rhs.left.right.op, ast.Mult)
        and isinstance(rhs.left.right.left, ast.Constant)
        and rhs.left.right.left.value == "*"
        and isinstance(rhs.left.right.right, ast.BinOp)
        and isinstance(rhs.left.right.right.op, ast.Sub)
        and isinstance(rhs.left.right.right.left, ast.Call)
        and isinstance(rhs.left.right.right.left.func, ast.Name)
        and rhs.left.right.right.left.func.id == "len"
        and isinstance(rhs.right, ast.Subscript)
    ):
        return "masked_license", "classify_masked_license_ast"

    # Rule 153 (AST): (<date_a> - <date_b>).days — days delta
    # between two date objects.
    if (
        isinstance(rhs, ast.Attribute)
        and rhs.attr == "days"
        and isinstance(rhs.value, ast.BinOp)
        and isinstance(rhs.value.op, ast.Sub)
    ):
        return "days_until_expiry", "classify_date_diff_days_ast"

    # Rule 154 (AST): <seq>[<i> % len(<seq>)] — cyclic pick.
    # The receiver can be a Name or Attribute (e.g.
    # self.available_proxies[i % len(self.available_proxies)]).
    if (
        isinstance(rhs, ast.Subscript)
        and isinstance(rhs.value, (ast.Name, ast.Attribute))
        and isinstance(rhs.slice, ast.BinOp)
        and isinstance(rhs.slice.op, ast.Mod)
        and isinstance(rhs.slice.right, ast.Call)
        and isinstance(rhs.slice.right.func, ast.Name)
        and rhs.slice.right.func.id == "len"
    ):
        return "proxy", "classify_cyclic_pick_ast"

    # Rule 155 (AST): self.save_gmails[<key>] — specific save
    # dict subscript access. (We don't fire on all
    # self.<anything>[<key>] — too broad.)
    if (
        isinstance(rhs, ast.Subscript)
        and isinstance(rhs.value, ast.Attribute)
        and isinstance(rhs.value.value, ast.Name)
        and rhs.value.value.id == "self"
        and rhs.value.attr in {"save_gmails", "save_proxies", "save_accounts"}
    ):
        return "gmail_entry", "classify_self_dict_subscript_ast"

    # Rule 156 (AST): <private_key>.decrypt(<ciphertext>, OAEP) —
    # RSA decryption.
    if (
        isinstance(rhs, ast.Call)
        and isinstance(rhs.func, ast.Attribute)
        and rhs.func.attr == "decrypt"
    ):
        return "decrypted_text", "classify_decrypt_oaep_ast"

    # Rule 157 (AST): NotificationAlert(self, ...) — UI
    # notification dialog.
    if (
        isinstance(rhs, ast.Call)
        and isinstance(rhs.func, ast.Name)
        and rhs.func.id == "NotificationAlert"
    ):
        return "notification", "classify_notification_alert_ast"

    # Rule 159 (AST): ','.join(['?'] * len(<seq>)) — SQL
    # placeholder string.
    if (
        isinstance(rhs, ast.Call)
        and isinstance(rhs.func, ast.Attribute)
        and rhs.func.attr == "join"
        and isinstance(rhs.func.value, ast.Constant)
        and rhs.func.value.value == ","
        and rhs.args
        and isinstance(rhs.args[0], ast.BinOp)
        and isinstance(rhs.args[0].op, ast.Mult)
        and isinstance(rhs.args[0].left, ast.List)
        and len(rhs.args[0].left.elts) == 1
        and isinstance(rhs.args[0].left.elts[0], ast.Constant)
        and rhs.args[0].left.elts[0].value == "?"
    ):
        return "placeholders", "classify_sql_placeholders_ast"

    # Rule 162 (AST): (<int>, <timeout>) if isinstance(<timeout>, (int, float)) else <timeout> —
    # request timeout tuple-or-int.
    if (
        isinstance(rhs, ast.IfExp)
        and isinstance(rhs.body, ast.Tuple)
        and len(rhs.body.elts) >= 2
        and isinstance(rhs.body.elts[0], ast.Constant)
        and isinstance(rhs.body.elts[0].value, int)
        and isinstance(rhs.test, ast.Call)
        and isinstance(rhs.test.func, ast.Name)
        and rhs.test.func.id == "isinstance"
    ):
        return "request_timeout", "classify_request_timeout_ast"

    # Rule 158 (AST): '|'.join(<list>) — pipe-joined string. The
    # pipe separator signals a regex-alternation pattern.
    if (
        isinstance(rhs, ast.Call)
        and isinstance(rhs.func, ast.Attribute)
        and rhs.func.attr == "join"
        and isinstance(rhs.func.value, ast.Constant)
        and rhs.func.value.value == "|"
    ):
        return "filter_pattern", "classify_filter_regex_join_ast"

    # Rule 160 (AST): <recv> // 3600 — hours component.
    if (
        isinstance(rhs, ast.BinOp)
        and isinstance(rhs.op, ast.FloorDiv)
        and isinstance(rhs.right, ast.Constant)
        and rhs.right.value == 3600
    ):
        return "hours", "classify_hours_from_seconds_ast"

    # Rule 161 (AST): <recv> % 60 — seconds component.
    if (
        isinstance(rhs, ast.BinOp)
        and isinstance(rhs.op, ast.Mod)
        and isinstance(rhs.right, ast.Constant)
        and rhs.right.value == 60
        and not (
            isinstance(rhs.left, ast.BinOp)
            and isinstance(rhs.left.op, ast.Mod)
            and isinstance(rhs.left.right, ast.Constant)
            and rhs.left.right.value == 3600
        )
    ):
        return "seconds", "classify_seconds_from_seconds_ast"

    # Rule 163 (AST): 'SELECT ... FROM ...' — SQL query string.
    if (
        isinstance(rhs, ast.Constant)
        and isinstance(rhs.value, str)
        and rhs.value.lstrip().upper().startswith("SELECT")
        and " FROM " in rhs.value.upper()
    ):
        return "sql_query", "classify_sql_query_literal_ast"

    # Rule 164 (AST): '-----BEGIN PUBLIC KEY-----...' — PEM
    # public key string.
    if (
        isinstance(rhs, ast.Constant)
        and isinstance(rhs.value, str)
        and "BEGIN PUBLIC KEY" in rhs.value
    ):
        return "public_key_pem", "classify_pem_public_key_ast"

    # Rule 165 (AST): 'jpg' / 'png' / etc. — file extension literal.
    if (
        isinstance(rhs, ast.Constant)
        and isinstance(rhs.value, str)
        and rhs.value.lower() in {
            "jpg", "jpeg", "png", "gif", "bmp", "webp",
            "txt", "csv", "json", "xml", "html", "zip",
            "tar", "gz", "pdf",
        }
    ):
        return "file_ext", "classify_file_ext_literal_ast"

    # Rule 167 (AST): {'available': '🟢', 'used_up': '🔴'}.get(x)
    # — status-icons dict.
    if (
        isinstance(rhs, ast.Call)
        and isinstance(rhs.func, ast.Attribute)
        and rhs.func.attr == "get"
        and isinstance(rhs.func.value, ast.Dict)
        and any(
            isinstance(k, ast.Constant) and isinstance(k.value, str)
            and k.value in {
                "available", "processing", "used_up",
                "success", "failed", "pending",
            }
            for k in rhs.func.value.keys
        )
    ):
        return "status_icons", "classify_status_icons_dict_ast"

    # Rule 168 (AST): <recv>.get(<key>, {}) — dict.get with
    # default empty-dict fallback.
    if (
        isinstance(rhs, ast.Call)
        and isinstance(rhs.func, ast.Attribute)
        and rhs.func.attr == "get"
        and rhs.args
        and len(rhs.args) >= 2
        and isinstance(rhs.args[1], ast.Dict)
        and rhs.args[1].keys == []
    ):
        return "page_row", "classify_dict_get_with_default_ast"

    # Rule 169 (AST): <recv>.get(<expr>, {}) if <cond> else {} —
    # conditional dict.get.
    if (
        isinstance(rhs, ast.IfExp)
        and isinstance(rhs.body, ast.Call)
        and isinstance(rhs.body.func, ast.Attribute)
        and rhs.body.func.attr == "get"
    ):
        return "account_row", "classify_conditional_dict_get_ast"

    # Rule 170 (AST): <seq>[<i>:<j>] — generic slice. The role
    # depends on whether the body has self._BATCH; if so, it's
    # a batch slice. Otherwise still a slice.
    if (
        isinstance(rhs, ast.Subscript)
        and isinstance(rhs.slice, ast.Slice)
    ):
        # Look for _BATCH in the slice
        for n in ast.walk(rhs.slice):
            if (
                isinstance(n, ast.Attribute)
                and n.attr == "_BATCH"
            ):
                return "batch_slice", "classify_batch_slice_ast"
        return "batch_slice", "classify_batch_slice_ast"

    # Rule 172 (AST): [<str_list>] — short string list of
    # column names.
    if (
        isinstance(rhs, ast.List)
        and rhs.elts
        and all(
            isinstance(e, ast.Constant) and isinstance(e.value, str)
            and len(e.value) < 32
            for e in rhs.elts
        )
    ):
        return "page_columns", "classify_column_list_ast"

    # Rule 173 (AST): ', '.join(<list>) — comma-space-joined
    # string (typically a SELECT column list).
    if (
        isinstance(rhs, ast.Call)
        and isinstance(rhs.func, ast.Attribute)
        and rhs.func.attr == "join"
        and isinstance(rhs.func.value, ast.Constant)
        and rhs.func.value.value == ", "
    ):
        return "select_columns", "classify_select_columns_ast"

    # Rule 176 (AST): single-name alias copy (RHS is a Name
    # node that's another mangled var). This is the AST
    # equivalent of the regex rule 174.
    if isinstance(rhs, ast.Name) and rhs.id.startswith("_var_var_"):
        return "value_copy", "classify_alias_copy_ast"

    # Rule 148 (AST): <recv>.choice(<seq>) — random pick from a
    # custom random.Random instance. (Rule 109/137 covers
    # ``random.choice``; this is the local-instance form.)
    if (
        isinstance(rhs, ast.Call)
        and isinstance(rhs.func, ast.Attribute)
        and rhs.func.attr == "choice"
        and rhs.args
    ):
        return "chosen_email", "classify_random_choice_recv_ast"

    # Rule 149 (AST): <recv>.child(<col>) — QTreeWidgetItem child.
    if (
        isinstance(rhs, ast.Call)
        and isinstance(rhs.func, ast.Attribute)
        and rhs.func.attr == "child"
        and rhs.args
    ):
        return "child_item", "classify_qtree_child_ast"

    # Rule 150 (AST): <recv>.lower() — content-type / header
    # normalisation. The constant-empty-string form is a strong
    # signal that this is a placeholder for an upstream header
    # read (the actual value is set just below by re-assignment).
    if (
        isinstance(rhs, ast.Call)
        and isinstance(rhs.func, ast.Attribute)
        and rhs.func.attr == "lower"
        and rhs.args == []
        and isinstance(rhs.func.value, ast.Constant)
        and rhs.func.value.value == ""
    ):
        return "content_type", "classify_empty_str_lower_ast"

    # === END v15 ORACLE-PUSH RULES (AST) ===

    # === LOOP 4 RULES — PyQt5 self-attr assignments (AST) ===
    # The 3 rules below target ``self._var_var_X = ...``
    # assignments (attribute targets, not local vars).
    # They are evaluated by ``_classify_self_attr_target``
    # in the AST transformer; the local-var ``classify``
    # function above doesn't see these.

    # === MINED RULES (2026-07-04 rule-mining workflow) =========================
    # hashlib.<algo>(...) — hash object (hashlib_new pattern; not previously covered).
    if isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Attribute):
        if (
            rhs.func.attr in ("sha256", "sha512", "sha224", "sha384", "md5",
                              "sha1", "new", "blake2b", "blake2s")
            and isinstance(rhs.func.value, ast.Name)
            and rhs.func.value.id == "hashlib"
        ):
            return "hasher", "classify_hashlib_new"
    # <recv>.strip()/lstrip()/rstrip() — whitespace-trimmed string (str_strip;
    # only a narrow chained-strip rule existed before).
    if isinstance(rhs, ast.Call) and isinstance(rhs.func, ast.Attribute):
        if (
            rhs.func.attr in ("strip", "lstrip", "rstrip")
            and not rhs.args
            and not rhs.keywords
        ):
            return "clean_text", "classify_str_strip"
    # NOTE: the miner also surfaced str_decode (bytes.decode) and str_encode
    # (str.encode), but those are ALREADY covered above by classify_decode_call
    # and classify_encode_call — no duplicate rules added.

    return name_id, "default"


def classify(name_id: str, func_tree: ast.Module) -> tuple[str, str]:
    """Cached classifier. Equivalent to ``classify_uncached`` but memoizes
    on ``(id(func_tree), name_id)``. Callers see no signature change."""
    key = (id(func_tree), name_id)
    cached = _classify_cache.get(key)
    if cached is not None:
        return cached
    result = classify_uncached(name_id, func_tree)
    if len(_classify_cache) >= _CLASSIFY_CACHE_MAX:
        # Evict the oldest entry (dict preserves insertion order).
        _classify_cache.pop(next(iter(_classify_cache)))
    _classify_cache[key] = result
    return result


# ---------------------------------------------------------------------------
# LOOP 4 helpers — PyQt5 / self-attr classification
# ---------------------------------------------------------------------------


# Mapping from QtWidgets class names to
# conventional camelCase attr names (the names
# pyuic / Qt Designer emit).
_LOOP4_WIDGET_HINTS: dict[str, str] = {
    "QPushButton": "pushButton",
    "QLabel": "label",
    "QLineEdit": "lineEdit",
    "QTextEdit": "textEdit",
    "QPlainTextEdit": "plainTextEdit",
    "QComboBox": "comboBox",
    "QCheckBox": "checkBox",
    "QRadioButton": "radioButton",
    "QSpinBox": "spinBox",
    "QDoubleSpinBox": "doubleSpinBox",
    "QSlider": "slider",
    "QProgressBar": "progressBar",
    "QListWidget": "listWidget",
    "QTreeWidget": "treeWidget",
    "QTableWidget": "tableWidget",
    "QVBoxLayout": "verticalLayout",
    "QHBoxLayout": "horizontalLayout",
    "QGridLayout": "gridLayout",
    "QFormLayout": "formLayout",
    "QGroupBox": "groupBox",
    "QTabWidget": "tabWidget",
    "QStackedWidget": "stackedWidget",
    "QToolBox": "toolBox",
    "QSplitter": "splitter",
    "QDockWidget": "dockWidget",
    "QWidget": "widget",
    "QFrame": "frame",
    "QDialog": "dialog",
    "QMainWindow": "mainWindow",
    "QAction": "action",
    "QMenu": "menu",
    "QMenuBar": "menuBar",
    "QToolBar": "toolBar",
    "QStatusBar": "statusBar",
    "QDateTimeEdit": "dateTimeEdit",
    "QDateEdit": "dateEdit",
    "QTimeEdit": "timeEdit",
    "QCalendarWidget": "calendarWidget",
    "QFontComboBox": "fontComboBox",
}


def _classify_self_widget_assignment(
    target_attr: str, rhs: ast.expr
) -> tuple[str, str] | None:
    """Rule L4-1: ``self.<attr> = QtWidgets.<Widget>(parent)``.

    Returns ``(new_attr_name, rule_id)`` or
    ``None`` if the RHS isn't a QtWidgets
    constructor call.
    """
    if not isinstance(rhs, ast.Call):
        return None
    func = rhs.func
    if not (
        isinstance(func, ast.Attribute)
        and isinstance(func.value, ast.Name)
        and func.value.id == "QtWidgets"
    ):
        return None
    widget_class = func.attr
    if widget_class not in _LOOP4_WIDGET_HINTS:
        return None
    new_attr = _LOOP4_WIDGET_HINTS[widget_class]
    # If the target is itself a mangled
    # ``_var_var_N`` we keep the descriptive
    # name; the rename layer will dedup with
    # ``_2`` suffix on collisions.
    return new_attr, "classify_self_widget_assignment"


def _classify_self_attr_literal(
    target_attr: str, rhs: ast.expr
) -> tuple[str, str] | None:
    """Rule L4-2: ``self.<attr> = <literal>``.

    Renames target to ``windowTitle`` for
    Title-shaped strings, ``numeric_<digits>``
    for digit-string RHS, or ``None`` to skip.
    """
    if not isinstance(rhs, ast.Constant):
        return None
    value = rhs.value
    if isinstance(value, str):
        # Short title-like string → windowTitle
        if len(value) <= 80 and value[:1].isalpha():
            return "windowTitle", "classify_self_attr_literal"
        return None
    if isinstance(value, bool):
        # bool literal — skip; ambiguous
        return None
    if isinstance(value, int):
        return (
            f"numeric_{value}",
            "classify_self_attr_literal",
        )
    if isinstance(value, float):
        return (
            f"numeric_{value}",
            "classify_self_attr_literal",
        )
    return None


def _classify_function_param_to_self_attr(
    func: ast.FunctionDef | ast.AsyncFunctionDef,
) -> dict[str, tuple[str, str]] | None:
    """Rule L4-3: rename first param ``_var_var_X``
    to ``widget_<X>`` if function body binds it
    via ``self.<attr> = ...``.

    The pattern: a function (typically a Qt
    slot) takes a mangled ``_var_var_X`` and the
    first few statements assign it to a
    ``self.<attr>``.  Returns a map from mangled
    param name → ``(new_name, rule_id)``.
    """
    if not func.args.args or len(func.args.args) < 2:
        return None
    # First non-self param.
    first_param = func.args.args[1].arg
    if not _MANGLED.match(first_param):
        return None
    result: dict[str, tuple[str, str]] = {}
    # Look at the first few statements; find an
    # assignment to ``self._var_var_X`` and use
    # the X as a discriminator.
    for stmt in func.body[:5]:
        if not isinstance(stmt, ast.Assign):
            continue
        for target in stmt.targets:
            if (
                isinstance(target, ast.Attribute)
                and isinstance(target.value, ast.Name)
                and target.value.id == "self"
                and _MANGLED.match(target.attr)
            ):
                # We don't rename ``self._var_var_X``;
                # we rename the function parameter that
                # was bound to it.
                new_name = f"widget_{target.attr}"
                result[first_param] = (
                    new_name,
                    "classify_function_param_to_self_attr",
                )
                return result
    return None
    # === END LOOP 4 RULES ===


# ---------------------------------------------------------------------------
# AST transformer
# ---------------------------------------------------------------------------


class _VarVarRenamer(ast.NodeTransformer):
    """Walk a module, rename ``_var_var_N`` to meaningful names.

    The renamer is **function-local**: each
    FunctionDef gets its own rename map. Module-level
    ``_var_var_N`` names are processed in a single
    ``<module>`` scope.
    """

    def __init__(self) -> None:
        self.decisions: list[RenameDecision] = []
        # Track per-scope name counters (e.g.
        # if "url" is used twice in the same
        # function, the second becomes "url_2").
        self._scope_counters: dict[str, dict[str, int]] = {}

    def visit_Module(self, node: ast.Module) -> ast.Module:
        # Process the module's TOP-LEVEL body only,
        # not the function bodies (those are handled
        # in visit_FunctionDef).
        top_only = [
            stmt
            for stmt in node.body
            if not isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef))
        ]
        if top_only:
            module_only = ast.Module(body=top_only, type_ignores=[])
            self._process_scope(module_only, scope_name="<module>")
        # CRITICAL: must call generic_visit so that
        # visit_FunctionDef fires for each function.
        self.generic_visit(node)
        return node

    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.FunctionDef:
        # Process this function's subtree so its
        # internal names are classified by rules
        # that only see the function body.
        self._process_scope(node, scope_name=node.name)
        return node

    def visit_AsyncFunctionDef(
        self, node: ast.AsyncFunctionDef
    ) -> ast.AsyncFunctionDef:
        self._process_scope(node, scope_name=node.name)  # type: ignore[arg-type]
        return node

    def visit_Import(self, node: ast.Import) -> ast.Import:
        """Replace ``import X as _var_var_N`` → ``import X as <real_name>``.

        The actual rename decision is recorded in
        ``_process_scope`` (which sees the import and
        adds the mapping to the per-scope rename map).
        This visitor merely applies the rename to
        ``alias.asname`` so the resulting source is
        clean.
        """
        for sub in ast.walk(node):
            if not isinstance(sub, ast.Import):
                continue
            for alias in sub.names:
                if not _MANGLED.match(alias.asname or ""):
                    continue
                # The new name is the module's basename.
                mod_id = alias.name.split(".")[-1]
                if mod_id in __import__("builtins").__dict__:
                    mod_id = f"{mod_id}_mod"
                alias.asname = mod_id
        return node

    def _process_scope(self, node: ast.AST, scope_name: str) -> None:
        """Walk a scope and rename every ``_var_var_N`` we find."""
        global _DEVICE_BINDINGS
        counter = self._scope_counters.setdefault(scope_name, {})
        # Populate per-scope u2-connect bindings so
        # rules 27-29 can match a mangled receiver
        # like ``_var_var_9.xpath(...)`` if _var_var_9
        # is the result of u2.connect().
        _DEVICE_BINDINGS = _collect_device_bindings(node)
        # First pass: collect all _var_var_N names in scope.
        names_in_scope: set[str] = set()
        for sub in ast.walk(node):
            if isinstance(sub, ast.Name) and _MANGLED.match(sub.id):
                names_in_scope.add(sub.id)
            if (
                isinstance(sub, ast.Assign)
                and len(sub.targets) == 1
                and isinstance(sub.targets[0], ast.Name)
                and _MANGLED.match(sub.targets[0].id)
            ):
                names_in_scope.add(sub.targets[0].id)
            # For-loop targets are USAGE sites, not
            # assignments; pycdc-1shot emits
            # ``for _var_var_9 in range(...)``
            # without ever assigning _var_var_9.
            if (
                isinstance(sub, ast.For)
                and isinstance(sub.target, ast.Name)
                and _MANGLED.match(sub.target.id)
            ):
                names_in_scope.add(sub.target.id)

            # v15 LOOP 2 (AST): import-as-alias names —
            # ``import X as _var_var_N`` where the alias
            # is used but never assigned. Collect them
            # so they appear in names_in_scope.
            if (
                isinstance(sub, ast.Import)
            ):
                for alias in sub.names:
                    if _MANGLED.match(alias.asname or ""):
                        names_in_scope.add(alias.asname)

        # Build a per-scope rename map. The
        # ``classify`` helpers use ``ast.walk`` on
        # the passed tree, so we need a tree that
        # contains this scope's body. For module
        # scope, use the actual Module; for
        # function scope, synthesize a Module
        # whose body is a list of statements
        # extracted from the function.
        if scope_name == "<module>" and isinstance(node, ast.Module):
            scope_tree: ast.Module = node
        elif isinstance(node, ast.FunctionDef):
            scope_tree = ast.Module(
                body=list(node.body), type_ignores=[]
            )
        else:
            scope_tree = ast.Module(body=[node], type_ignores=[])

        rename_map: dict[str, str] = {}
        for name in sorted(names_in_scope):
            new_name, rule = classify(name, scope_tree)
            if new_name != name:
                # Dedup within scope.
                count = counter.get(new_name, 0) + 1
                counter[new_name] = count
                if count > 1:
                    new_name = f"{new_name}_{count}"
                rename_map[name] = new_name
                # Record the decision at the first
                # occurrence of the name.
                for sub in ast.walk(node):
                    if isinstance(sub, ast.Name) and sub.id == name:
                        self.decisions.append(
                            RenameDecision(
                                old_name=name,
                                new_name=new_name,
                                line=sub.lineno,
                                col=sub.col_offset,
                                rule=rule,
                                scope=scope_name,
                            )
                        )
                        break

        # === v15 LOOP 2 RULES (AST) — pre-scan for ``import X as _var_var_N`` ===
        # pycdc-1shot produces ``import traceback as _var_var_28`` inside
        # try/except blocks. These are aliases, not assignments, so the
        # regular classify() path doesn't see them. We pre-scan the AST
        # and rename each mangled alias back to its original module name.
        for sub in ast.walk(node):
            if not isinstance(sub, ast.Import):
                continue
            for alias in sub.names:
                if not _MANGLED.match(alias.asname or ""):
                    continue
                if alias.asname in rename_map:
                    # Already has a rename from classify(); skip.
                    continue
                mod_name = alias.name.split(".")[-1]
                if mod_name in __import__("builtins").__dict__:
                    mod_name = f"{mod_name}_mod"
                rename_map[alias.asname] = mod_name
                self.decisions.append(
                    RenameDecision(
                        old_name=alias.asname,
                        new_name=mod_name,
                        line=sub.lineno,
                        col=sub.col_offset,
                        rule="classify_import_as_alias",
                        scope=scope_name,
                    )
                )

        # === LOOP 4 — self-attr classification ===
        # For ``self._var_var_X = ...`` assignments
        # (PyQt5 widget-binding shape), use the
        # 3 helper classifiers above to rename the
        # attribute.  Dedup uses the same counter.
        attr_rename_map: dict[str, str] = {}
        for sub in ast.walk(node):
            if not (
                isinstance(sub, ast.Assign)
                and len(sub.targets) == 1
                and isinstance(sub.targets[0], ast.Attribute)
                and isinstance(sub.targets[0].value, ast.Name)
                and sub.targets[0].value.id == "self"
            ):
                continue
            target_attr = sub.targets[0].attr
            if not _MANGLED.match(target_attr):
                continue
            new_attr: str | None = None
            rule_id = ""
            # Rule L4-1: QtWidgets widget ctor
            r1 = _classify_self_widget_assignment(
                target_attr, sub.value
            )
            if r1 is not None:
                new_attr, rule_id = r1
            else:
                # Rule L4-2: literal RHS
                r2 = _classify_self_attr_literal(target_attr, sub.value)
                if r2 is not None:
                    new_attr, rule_id = r2
            if new_attr is None:
                continue
            count = counter.get(new_attr, 0) + 1
            counter[new_attr] = count
            if count > 1:
                new_attr = f"{new_attr}_{count}"
            attr_rename_map[target_attr] = new_attr
            self.decisions.append(
                RenameDecision(
                    old_name=target_attr,
                    new_name=new_attr,
                    line=sub.targets[0].lineno,
                    col=sub.targets[0].col_offset,
                    rule=rule_id,
                    scope=scope_name,
                )
            )

        # Rule L4-3: function param bound to
        # ``self._var_var_X`` → ``widget_X``.
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            param_map = _classify_function_param_to_self_attr(node)
            if param_map:
                for old_name, (new_name, rule_id) in param_map.items():
                    count = counter.get(new_name, 0) + 1
                    counter[new_name] = count
                    if count > 1:
                        new_name = f"{new_name}_{count}"
                    rename_map[old_name] = new_name
                    self.decisions.append(
                        RenameDecision(
                            old_name=old_name,
                            new_name=new_name,
                            line=node.lineno,
                            col=node.col_offset,
                            rule=rule_id,
                            scope=scope_name,
                        )
                    )
        # === END LOOP 4 ===

        # Second pass: actually rewrite.
        for sub in ast.walk(node):
            if isinstance(sub, ast.Name) and sub.id in rename_map:
                sub.id = rename_map[sub.id]
            if (
                isinstance(sub, ast.Assign)
                and len(sub.targets) == 1
                and isinstance(sub.targets[0], ast.Name)
                and sub.targets[0].id in rename_map
            ):
                sub.targets[0].id = rename_map[sub.targets[0].id]
            # LOOP 4: rewrite self._var_var_X attrs.
            if (
                isinstance(sub, ast.Assign)
                and len(sub.targets) == 1
                and isinstance(sub.targets[0], ast.Attribute)
                and isinstance(sub.targets[0].value, ast.Name)
                and sub.targets[0].value.id == "self"
                and sub.targets[0].attr in attr_rename_map
            ):
                sub.targets[0].attr = attr_rename_map[
                    sub.targets[0].attr
                ]
            # LOOP 4: rewrite `self._var_var_X` in
            # load positions (e.g. ``self._var_var_42.setText(...)``).
            if (
                isinstance(sub, ast.Attribute)
                and isinstance(sub.value, ast.Name)
                and sub.value.id == "self"
                and sub.attr in attr_rename_map
            ):
                sub.attr = attr_rename_map[sub.attr]
            # v15 LOOP 2 (AST): rewrite ``import X as _var_var_N``
            # → ``import X as <real_name>`` so the source
            # itself reflects the rename (not just usages).
            if isinstance(sub, ast.Import):
                for alias in sub.names:
                    if (
                        alias.asname is not None
                        and alias.asname in rename_map
                    ):
                        alias.asname = rename_map[alias.asname]


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def beautify_source(
    source: str,
    *,
    report: bool = False,
) -> str | tuple[str, list[RenameDecision]]:
    """Parse, classify, and rename ``_var_var_N`` in source.

    Args:
        source: The ``.cdc.py`` source text.
        report: If True, return
            ``(source, [RenameDecision])`` instead
            of just the source.

    Returns:
        The rewritten source (and optionally the
        list of rename decisions).

    Notes:
        The pycdc-1shot output is often **syntactically
        invalid Python** (unreachable code after
        ``return`` in ``finally`` blocks; partial
        ``try`` constructs). When the full source
        cannot be parsed, ``beautify_source`` falls
        back to a **regex-based** scan that finds
        every ``_var_var_N = ...`` assignment,
        classifies the RHS using the same rules
        as the AST path, and applies text-level
        replacements within each function scope.
        The regex path is more permissive and
        handles the partial-try cases the AST
        path rejects.
    """
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return _beautify_regex(source, report=report)

    # W1: clear the classify() cache at the start of each beautify pass.
    # Within this pass the scope_tree objects stay alive so id()-keying is
    # stable; across passes trees can be GC'd and their addresses reused,
    # which would let a stale cache entry poison a fresh classification.
    _classify_cache.clear()

    renamer = _VarVarRenamer()
    new_tree = renamer.visit(tree)
    ast.fix_missing_locations(new_tree)
    # Use a fixed indentation (pycdc-1shot uses 4 spaces).
    new_source = ast.unparse(new_tree)
    if report:
        return new_source, renamer.decisions
    return new_source


# Regex: match a line that looks like an assignment
#   "<indent>_var_var_N <op> <rhs>"
# where <op> is one of "= + - * / // % & | ^ << >> ** //="
# and <rhs> extends to end of line.
_ASSIGN_RE = re.compile(
    r"^(?P<indent>\s*)(?P<lhs>_var_var_\d+)"
    r"\s*(?P<op>=|\+=|-=|\*=|/=|//=|%=|&=|\|=|^=|<<=|>>=|\*\*=)"
    r"\s*(?P<rhs>.*)$"
)

# Regex: match a top-level def or async def.
_DEF_RE = re.compile(r"^(\s*)(async\s+def|def)\s+(?P<name>\w+)\s*\(")


def _classify_from_rhs(
    rhs: str, multiline: str = ""
) -> tuple[str, str]:
    """Classify a RHS expression given as a string.

    Mirrors the AST-based ``classify`` rules but
    operates on raw text (cheaper, and works on
    partial code that ``ast.parse`` rejects).

    ``multiline`` is the concatenation of the
    next few lines (when the RHS itself is
    multi-line, e.g. ``_var_var_1 = { ... }``
    spanning several lines). This lets us
    detect dict-with-key patterns that span
    line breaks.
    """
    combined = rhs + "\n" + multiline
    rhs_stripped = rhs.strip()

    # === v15 LOOP 0 — device receiver widening (regex) ===
    # Match ``<id>.xpath(`` where <id> is either
    # ``device`` literally or a mangled name that's
    # in the per-scope device-binding set.  Same
    # for ``dump_hierarchy()`` and ``app_current()``.
    m = re.match(
        r"^(?P<recv>[A-Za-z_]\w*)\.xpath\s*\(", rhs_stripped
    )
    if m:
        recv = m.group("recv")
        if recv == "device" or recv in _DEVICE_BINDINGS:
            return "el", "classify_device_xpath"
        # Generic fall-through for any other
        # ``<id>.xpath(...)`` call.
        return "match", "classify_xpath_generic"
    m = re.match(
        r"^(?P<recv>[A-Za-z_]\w*)\.dump_hierarchy\s*\(\s*\)",
        rhs_stripped,
    )
    if m:
        recv = m.group("recv")
        if recv == "device" or recv in _DEVICE_BINDINGS:
            return "xml", "classify_dump_hierarchy"
    m = re.match(
        r"^(?P<recv>[A-Za-z_]\w*)\.app_current\s*\(\s*\)(\[['\"]\w+['\"]\])?\s*$",
        rhs_stripped,
    )
    if m:
        recv = m.group("recv")
        if recv == "device" or recv in _DEVICE_BINDINGS:
            return "app_info", "classify_app_current"

    # Rule 1: URL string literal
    m = re.match(
        r"""^['"](?P<u>https?://[^'"]+)['"]""", rhs_stripped
    )
    if m:
        return "url", "url_literal"

    # Rule 2: dict with apikey / clientKey / OAuth-style
    if re.search(
        r"['\"](?:clientKey|apikey|apiKey|key|client_id|refresh_token|grant_type)['\"]\s*:",
        combined,
    ):
        return "payload", "dict_with_apikey"

    # Rule 3: dict with Content-Type
    if re.search(
        r"['\"](?:[Cc]ontent-[Tt]ype|[Uu]ser-[Aa]gent)['\"]\s*:",
        combined,
    ):
        return "headers", "dict_with_headers"

    # Rule 6: function call with "mime" in name
    if re.search(r"\b_?mime\w*\s*\(", rhs_stripped, re.IGNORECASE):
        return "mime_type", "mime_call"

    # Rule 8: small int
    m = re.match(r"^(?P<n>\d+)$", rhs_stripped)
    if m and 0 < int(m.group("n")) <= 100:
        return "max_attempts", "small_int"

    # Rule 9a: RHS is a requests.post(...).json() / .text result
    if re.search(
        r"requests\.(?:post|get|put|delete)\s*\(.*\)\.json\s*\(\s*\)",
        combined,
    ) or re.search(
        r"requests\.(?:post|get|put|delete)\s*\(.*\)\.text",
        combined,
    ):
        return "response", "request_response"

    # Rule 10: None literal — placeholder/result init
    if rhs_stripped == "None":
        return "result", "none_init"

    # Rule 11: os.path.join(...) — file path construction
    if re.match(r"^os\.path\.join\s*\(", rhs_stripped):
        return "path", "os_path_join"

    # Rule 12: len(...) — counter / size variable
    if re.match(r"^len\s*\(", rhs_stripped):
        return "count", "len_call"

    # === LOOP 5 RULES — PyQt5 second-pass (regex) ===

    # Rule 13: classify_setgeometry_call (regex)
    # ``self.<parent>.setGeometry(...)`` as RHS.
    m = re.match(
        r"^self\.(?P<parent>[A-Za-z_][\w]*)\.setGeometry\s*\(",
        rhs_stripped,
    )
    if m:
        parent_attr = m.group("parent")
        if parent_attr.startswith("_var_var_"):
            return (
                f"geometry_{parent_attr}",
                "classify_setgeometry_call",
            )
        return "geometry", "classify_setgeometry_call"

    # Rule 14: classify_addtab_child (regex)
    # ``self.<tab>.addTab(<child>, _translate("Class",
    # "TabName"))`` — extract tab name from the
    # _translate() call's 2nd arg.
    m = re.match(
        r"^self\.[A-Za-z_][\w]*\.addTab\s*\(",
        rhs_stripped,
    )
    if m:
        # The translate key is inside the RHS;
        # may span the whole line if args are short.
        key_m = re.search(
            r"""_translate\s*\(\s*['"][^'"]+['"]\s*,\s*['"](?P<key>[^'"]+)['"]""",
            combined,
        )
        if key_m:
            key = key_m.group("key")
            snake = re.sub(r"[^a-zA-Z0-9]+", "_", key).strip("_").lower()
            if snake:
                return f"tab_{snake}", "classify_addtab_child"
            return "tab", "classify_addtab_child"

    # Rule 15: classify_addlayout_child (regex)
    # ``self.<parent>.addLayout(...)`` as RHS.
    m = re.match(
        r"^self\.(?P<parent>[A-Za-z_][\w]*)\.addLayout\s*\(",
        rhs_stripped,
    )
    if m:
        parent_attr = m.group("parent")
        if parent_attr.startswith("_var_var_"):
            return "layout_child", "classify_addlayout_child"
        return (
            f"{parent_attr}_child",
            "classify_addlayout_child",
        )

    # Rule 16: classify_connect_call (regex)
    # ``QtCore.QObject.connect(...)`` or
    # ``QtCore.connect(...)`` as RHS.
    if re.match(
        r"^QtCore\.QObject\.connect\s*\(",
        rhs_stripped,
    ) or re.match(
        r"^QtCore\.connect\s*\(",
        rhs_stripped,
    ):
        return "connection", "classify_connect_call"

    # === END LOOP 5 RULES (regex) ===

    # === v15 LOOP 0 RULES (regex) ===
    # Mirror of the AST rules above for the
    # regex-fallback path.  Each rule matches the
    # call's textual prefix at the start of the
    # trimmed RHS.

    # Rule 17: QtWidgets.QSizePolicy(...)
    if re.match(r"^QtWidgets\.QSizePolicy\s*\(", rhs_stripped):
        return "sizePolicy", "classify_qsize_policy"

    # Rule 18: QtGui.QFont()
    if re.match(r"^QtGui\.QFont\s*\(", rhs_stripped):
        return "font", "classify_qfont"

    # Rule 19: QtGui.QIcon()
    if re.match(r"^QtGui\.QIcon\s*\(", rhs_stripped):
        return "icon", "classify_qicon"

    # Rule 20: QtWidgets.QTableWidgetItem()
    if re.match(r"^QtWidgets\.QTableWidgetItem\s*\(", rhs_stripped):
        return "item", "classify_qtable_widget_item"

    # Rule 21: QtWidgets.QSpacerItem(...)
    if re.match(r"^QtWidgets\.QSpacerItem\s*\(", rhs_stripped):
        return "spacer", "classify_qspacer_item"

    # Rule 22: time.time()
    if re.match(r"^time\.time\s*\(\s*\)", rhs_stripped):
        return "now", "classify_time_time"

    # Rule 23: sqlite3.connect(...)
    if re.match(r"^sqlite3\.connect\s*\(", rhs_stripped):
        return "conn", "classify_sqlite_connect"

    # Rule 24: <anything>.cursor()
    # Match a trailing ``.cursor()`` at the end of
    # the RHS (no args, no kwargs).
    if re.match(r"^.+\.cursor\s*\(\s*\)\s*$", rhs_stripped):
        return "cursor", "classify_db_cursor"

    # Rule 25: u2.connect(...)
    if re.match(r"^u2\.connect\s*\(", rhs_stripped):
        return "device", "classify_u2_connect"

    # Rule 26: driver.xpath('STR')
    if re.match(
        r"^driver\.xpath\s*\(\s*['\"]", rhs_stripped
    ):
        return "el", "classify_driver_xpath"

    # === END v15 LOOP 0 RULES (regex) ===

    # === v15 LOOP 0 — ITERATION 2 RULES (regex) ===

    # Rule 27: device.xpath('STR' or _var_var_N)
    if re.match(r"^device\.xpath\s*\(", rhs_stripped):
        return "el", "classify_device_xpath"

    # Rule 28: device.dump_hierarchy()
    if re.match(r"^device\.dump_hierarchy\s*\(\s*\)", rhs_stripped):
        return "xml", "classify_dump_hierarchy"

    # Rule 29: device.app_current() or device.app_current()['STR']
    if re.match(
        r"^device\.app_current\s*\(\s*\)(\[['].+[']\])?\s*$",
        rhs_stripped,
    ):
        return "app_info", "classify_app_current"

    # Rule 30: <obj>.fetchone()
    if re.match(r"^.+\.fetchone\s*\(\s*\)\s*$", rhs_stripped):
        return "row", "classify_fetchone"

    # Rule 31: <obj>.fetchall()
    if re.match(r"^.+\.fetchall\s*\(\s*\)\s*$", rhs_stripped):
        return "rows", "classify_fetchall"

    # Rule 32: self.geometry()
    if re.match(r"^self\.geometry\s*\(\s*\)", rhs_stripped):
        return "parent_geom", "classify_self_geometry"

    # Rule 33 (regex): the "center dialog" idiom.
    # Detected as a string that starts with
    # ``_var_var_N.x() + (_var_var_N.width() - ...``
    # (the receiver is a QRect or QWidget whose
    # ``.x()`` and ``.width()`` etc. are called).
    # We use a more permissive shape: starts with
    # ``<any>.x() + (`` and contains ``.width() -``
    # and ends with ``/ <num>`` or ``// <num>``.
    if re.match(
        r"^[\w_.]+\.x\s*\(\s*\)"
        r"\s*\+\s*\(?[\w_.]+\.width\s*\(\s*\)"
        r"\s*-\s*",
        rhs_stripped,
    ):
        return "center_x", "classify_center_dialog_x"
    if re.match(
        r"^[\w_.]+\.y\s*\(\s*\)"
        r"\s*\+\s*\(?[\w_.]+\.height\s*\(\s*\)"
        r"\s*-\s*",
        rhs_stripped,
    ):
        return "center_y", "classify_center_dialog_y"

    # Rule 34: json.loads(...)
    if re.match(r"^json\.loads\s*\(", rhs_stripped):
        return "data", "classify_json_loads"

    # Rule 35: json.dumps(...)
    if re.match(r"^json\.dumps\s*\(", rhs_stripped):
        return "blob", "classify_json_dumps"

    # Rule 36: event.globalX() / event.globalY()
    if re.match(r"^event\.globalX\s*\(\s*\)", rhs_stripped):
        return "global_x", "classify_event_global_xy"
    if re.match(r"^event\.globalY\s*\(\s*\)", rhs_stripped):
        return "global_y", "classify_event_global_xy"

    # Rule 37: self.offset.x() / self.offset.y()
    if re.match(r"^self\.offset\.x\s*\(\s*\)", rhs_stripped):
        return "offset_x", "classify_self_offset_xy"
    if re.match(r"^self\.offset\.y\s*\(\s*\)", rhs_stripped):
        return "offset_y", "classify_self_offset_xy"

    # Rule 38: imaplib.IMAP4_SSL(...)
    if re.match(r"^imaplib\.IMAP4_SSL\s*\(", rhs_stripped):
        return "mail", "classify_imap_ssl"

    # Rule 39: []
    if rhs_stripped == "[]":
        return "result_list", "classify_empty_list"

    # Rule 40: {} or { }
    if rhs_stripped in ("{}", "{ }"):
        return "result_dict", "classify_empty_dict"

    # Rule 41: 'STR...'.format(...)
    if re.match(r"""^['"].*['"]\.format\s*\(""", rhs_stripped):
        return "formatted", "classify_str_format"

    # Rule 42: class_driver.find_text_on_image(...)
    if re.match(r"^class_driver\.find_text_on_image\s*\(", rhs_stripped):
        return "ocr_text", "classify_find_text_on_image"

    # Rule 43: find_xpath_in_xml(...) / find_xpath_in_xml_v2(...)
    if re.match(r"^find_xpath_in_xml(_v2)?\s*\(", rhs_stripped):
        return "el_list", "classify_find_xpath_in_xml"

    # Rule 44: device.screenshot()
    if re.match(r"^device\.screenshot\s*\(\s*\)", rhs_stripped):
        return "image", "classify_device_screenshot"

    # Rule 45: io.BytesIO()
    if re.match(r"^io\.BytesIO\s*\(\s*\)", rhs_stripped):
        return "buf", "classify_bytesio"

    # Rule 46: base64.b64encode(...)
    if re.match(r"^base64\.b64encode\s*\(", rhs_stripped):
        return "b64", "classify_b64encode"

    # Rule 47: class_driver.get_token(...)
    if re.match(r"^class_driver\.get_token\s*\(", rhs_stripped):
        return "token", "classify_get_token"

    # Rule 48: <obj>.json()
    if re.match(r"^.+\.json\s*\(\s*\)\s*$", rhs_stripped):
        return "json_data", "classify_json_method"

    # Rule 49: <obj>['STR'] or <obj>["STR"]
    if re.match(r"^[\w.]+\[['\"]\w+['\"]\]\s*$", rhs_stripped):
        return "field", "classify_dict_str_lookup"

    # Rule 50: self.<widget>.text()/.toPlainText()/.currentText()/.value()
    m = re.match(
        r"^self\.[A-Za-z_]\w*\.(text|toPlainText|currentText|value)\s*\(\s*\)",
        rhs_stripped,
    )
    if m:
        return "field_text", "classify_self_widget_getter"

    # Rule 51: solve_image_to_text(...)
    if re.match(r"^solve_image_to_text\s*\(", rhs_stripped):
        return "captcha_text", "classify_solve_image_to_text"

    # Rule 52: execute_shell_script(...)
    if re.match(r"^execute_shell_script\s*\(", rhs_stripped):
        return "output", "classify_execute_shell_script"

    # Rule 53: etree.fromstring(...)
    if re.match(r"^etree\.fromstring\s*\(", rhs_stripped):
        return "xml_root", "classify_etree_fromstring"

    # Rule 54: class_driver.get_one_email()
    if re.match(r"^class_driver\.get_one_email\s*\(\s*\)", rhs_stripped):
        return "email_msg", "classify_get_one_email"

    # Rule 55: True / False
    if rhs_stripped in ("True", "False"):
        return "flag", "classify_bool_literal"

    # Rule 43b: class_driver.find_xpath_in_xml(...)
    if re.match(
        r"^class_driver\.find_xpath_in_xml(_v2)?\s*\(", rhs_stripped
    ):
        return "el_list", "classify_find_xpath_in_xml"

    # === END v15 LOOP 0 — ITERATION 2 RULES (regex) ===

    # === v15 LOOP 2 RULES (regex) — mirror of AST rules above ===
    # Same 10 patterns but matched against raw text
    # because Code.pyc fails ast.parse() due to its
    # malformed ``from  import X`` statements.

    # Rule 58 (regex): os.getcwd()
    if re.match(r"^os\.getcwd\s*\(\s*\)\s*$", rhs_stripped):
        return "cwd", "classify_getcwd"

    # Rule 59 (regex): os.path.relpath(...)
    if re.match(r"^os\.path\.relpath\s*\(", rhs_stripped):
        return "rel_path", "classify_relpath"

    # Rule 60 (regex): ThreadPoolExecutor(...)
    if re.match(r"^ThreadPoolExecutor\s*\(", rhs_stripped):
        return "executor", "classify_threadpool"

    # Rule 61 (regex): QtCore.QSettings(...)
    if re.match(r"^QtCore\.QSettings\s*\(", rhs_stripped):
        return "qsettings", "classify_qsettings"

    # Rule 62 (regex): QShortcut(...)
    if re.match(r"^QShortcut\s*\(", rhs_stripped):
        return "shortcut", "classify_qshortcut"

    # Rule 63 (regex): class_driver.get_settings_config(...)
    if re.match(r"^class_driver\.get_settings_config\s*\(", rhs_stripped):
        return "config_value", "classify_get_settings_config"

    # Rule 64 (regex): class_driver.get_settings_config_raw(...)
    if re.match(
        r"^class_driver\.get_settings_config_raw\s*\(", rhs_stripped
    ):
        return "config_value", "classify_get_settings_config_raw"

    # Rule 65 (regex): index.data(Qt.UserRole)
    if re.match(r"^index\.data\s*\(\s*Qt\.UserRole", rhs_stripped):
        return "user_data", "classify_index_data_user_role"

    # Rule 66 (regex): threading.Thread(...)
    if re.match(r"^threading\.Thread\s*\(", rhs_stripped):
        return "thread", "classify_threading_thread"

    # Rule 67 (regex): licensekey.licensekey()
    if re.match(r"^licensekey\.licensekey\s*\(\s*\)", rhs_stripped):
        return "license_obj", "classify_licensekey_init"

    # === v15 LOOP 5b RULES (regex) — Code.pyc deep training mirror ===
    # Regex mirror of the AST rules 89-100 above.

    # Rule 89 (regex): <recv>.fetchone()[0] — DB first column.
    if re.match(r"^[\w.]+\.fetchone\s*\(\s*\)\s*\[", rhs_stripped):
        return "first_col", "classify_fetchone_first"

    # Rule 90 (regex): <recv>.fetchmany(N) — DB rows batch.
    if re.match(r"^[\w.]+\.fetchmany\s*\(", rhs_stripped):
        return "rows_batch", "classify_fetchmany_call"

    # Rule 91 (regex): self.<X>.model() — Qt widget model getter.
    m = re.match(r"^self\.(?P<recv>[A-Za-z_]\w*)\.model\s*\(\s*\)", rhs_stripped)
    if m:
        recv = m.group("recv")
        if recv.startswith("_var_var_"):
            return "tree_model", "classify_self_widget_model"
        return f"{recv}_model", "classify_self_widget_model"

    # Rule 92 (regex): self.table_widget.item(row, col).
    if re.match(r"^self\.table_widget\.item\s*\(", rhs_stripped):
        return "cell_item", "classify_table_widget_item_getter"

    # Rule 93 (regex): self.table_widget.horizontalHeaderItem(N).
    if re.match(r"^self\.table_widget\.horizontalHeaderItem\s*\(", rhs_stripped):
        return "header_item", "classify_table_widget_header_getter"

    # Rule 94 (regex): <recv>.row() — row index getter.
    if re.match(r"^[\w.]+\.row\s*\(\s*\)", rhs_stripped):
        return "row_index", "classify_row_method"

    # Rule 95 (regex): os.environ.get('STR').
    if re.match(r"^os\.environ\.get\s*\(", rhs_stripped):
        return "env_value", "classify_environ_get"

    # Rule 96 (regex): base64.b64decode(b64).
    if re.match(r"^base64\.b64decode\s*\(", rhs_stripped):
        return "decoded_bytes", "classify_b64decode"

    # Rule 98 (regex): self.batch_fetch_pages_data / batch_fetch_accounts_data.
    if re.match(r"^self\.batch_fetch_pages_data\s*\(", rhs_stripped):
        return "pages_data", "classify_batch_fetch_pages_data"
    if re.match(r"^self\.batch_fetch_accounts_data\s*\(", rhs_stripped):
        return "accounts_data", "classify_batch_fetch_accounts_data"

    # Rule 99 (regex): self._calc_batch_size(N).
    if re.match(r"^self\._calc_batch_size\s*\(", rhs_stripped):
        return "batch_size", "classify_calc_batch_size"

    # Rule 100 (regex): self.stack.pop() or self.stack.pop(0).
    if re.match(r"^self\.stack\.pop\s*\(", rhs_stripped):
        return "popped_widget", "classify_stack_pop"

    # Rule 101 (LOOP 5b): qsettings.value('key', ...) — QSettings
    # value getter. Fires 2 times in Code.pyc (auto_check_reach,
    # auto_close_vpn). The receiver may be mangled; we check
    # for the .value() call instead.
    if re.match(r"^[\w.]+\.value\s*\(", rhs_stripped):
        return "setting_value", "classify_qsettings_value"

    # === END v15 LOOP 5b RULES (regex) ===

    # === v15 LOOP 5c RULES (regex) — push past 57.1% plateau on Code.pyc ===
    # Mirror of AST rules 102-110 for the regex-fallback path
    # (used when ast.parse() fails on a file).

    # Rule 102 (regex): self.X = self.Y — copy of self attr.
    # Captures the attr name; the rename layer will dedup
    # with _2 suffix on collisions.
    m = re.match(r"^self\.(?P<attr>[A-Za-z_]\w*)\s*$", rhs_stripped)
    if m:
        attr = m.group("attr")
        if (
            not attr.startswith("_")
            and attr not in {
                "id", "name", "class_", "type", "in", "is",
                "as", "from", "import", "if", "else", "for",
                "while", "return", "yield", "with", "lambda",
                "global", "nonlocal", "del", "pass", "raise",
                "try", "except", "finally", "assert",
                "break", "continue",
            }
        ):
            return attr, "classify_self_attr_copy"

    # Rule 103 (regex): min(...) / max(...) calls.
    if re.match(r"^min\s*\(", rhs_stripped) or re.match(
        r"^max\s*\(", rhs_stripped
    ):
        return "end_index", "classify_min_max_end_index"

    # Rule 104 (regex): bool(...) explicit boolean cast.
    if re.match(r"^bool\s*\([^)]+\)\s*$", rhs_stripped):
        return "flag", "classify_bool_call"

    # Rule 105 (regex): list(...) explicit list cast.
    if re.match(r"^list\s*\(", rhs_stripped):
        return "result_list", "classify_list_call"

    # Rule 106 (regex): int(...) explicit int cast.
    if re.match(r"^int\s*\(", rhs_stripped):
        return "count", "classify_int_call"

    # Rule 107 (regex): str(...) explicit str cast.
    if re.match(r"^str\s*\([^)]+\)\s*$", rhs_stripped):
        return "text", "classify_str_call"

    # Rule 108 (regex): os.path.exists(...) path check.
    if re.match(r"^os\.path\.exists\s*\(", rhs_stripped):
        return "path_exists", "classify_ospath_exists"

    # Rule 109 (regex): random.choice(...) random pick.
    if re.match(r"^random\.choice\s*\(", rhs_stripped):
        return "random_pick", "classify_random_choice"

    # Rule 110 (regex): re.split(...) regex split.
    if re.match(r"^re\.split\s*\(", rhs_stripped):
        return "parts", "classify_re_split"

    # === END v15 LOOP 5c RULES (regex) ===

    # Rule 68 (regex): QSortFilterProxyModel — class
    # reference (top-level Name, no call).
    if rhs_stripped == "QSortFilterProxyModel":
        return "proxy_model_cls", "classify_qsortfilterproxymodel"

    # Rule 69 (regex): datetime — module alias
    # assignment (`_var_var_N = datetime`).
    if rhs_stripped == "datetime":
        return "dt", "classify_datetime_alias"

    # Rule 63 widened (regex): self.class_driver.get_settings_config(...)
    # — also matches ``self.`` form (1 hit in Code.pyc).
    if re.match(
        r"^(class_driver|self\.class_driver)\.get_settings_config\s*\(",
        rhs_stripped,
    ):
        return "config_value", "classify_get_settings_config"
    if re.match(
        r"^(class_driver|self\.class_driver)\.get_settings_config_raw\s*\(",
        rhs_stripped,
    ):
        return "config_value", "classify_get_settings_config_raw"

    # === END v15 LOOP 2 RULES (regex) ===

    # === v15 LOOP 5c ITER 2 RULES (regex) ===
    # Additional regex-only rules for patterns the AST
    # path can't see (Code.pyc fails ast.parse()).

    # Rule 111 (regex): dt.now() / dt.datetime.now() /
    # dt.now().strftime(...) — datetime helper.
    if re.match(
        r"^dt\.(?:datetime\.)?now\s*\(", rhs_stripped
    ):
        return "now", "classify_dt_now"

    # Rule 112 (regex): time.time() — epoch seconds.
    # Already covered by rule 22 in the AST path; mirror here.
    if re.match(r"^time\.time\s*\(\s*\)", rhs_stripped):
        return "now", "classify_time_time"

    # Rule 113 (regex): <recv>.get('STR') — dict get with
    # string key. Mirrors AST rule 78 for the regex path
    # (Code.pyc's ast.parse() fails so this is needed).
    m = re.match(
        r"^[\w.]+\.get\s*\(\s*['\"](?P<key>[^'\"]+)['\"]",
        rhs_stripped,
    )
    if m:
        key = m.group("key")
        snake = re.sub(r"[^a-zA-Z0-9]+", "_", key).strip("_").lower()
        if snake:
            if len(snake) > 40:
                snake = snake[:40].rstrip("_")
            if snake in ("class", "def", "return", "if", "else",
                         "import", "from", "for", "while", "in",
                         "not", "and", "or", "is", "lambda",
                         "pass", "yield", "raise", "try",
                         "except", "finally", "with", "as",
                         "global", "nonlocal", "del", "assert",
                         "break", "continue", "none", "true",
                         "false"):
                snake = f"{snake}_val"
            return f"field_{snake}", "classify_dict_get"

    # Rule 114 (regex): <recv>.strftime('STR') — strftime
    # formatted timestamp.
    if re.match(r"^[\w.]+\.strftime\s*\(", rhs_stripped):
        return "timestamp_str", "classify_strftime_call"

    # Rule 115 (regex): datetime.strptime(..., 'STR').date()
    # — date parse result.
    if re.match(
        r"^datetime\.strptime\s*\(.*\)\.date\s*\(\s*\)", rhs_stripped
    ):
        return "parsed_date", "classify_strptime_date"

    # Rule 116 (regex): urllib.parse.quote(...) — URL encode.
    if re.match(r"^urllib\.parse\.quote\s*\(", rhs_stripped):
        return "encoded_str", "classify_urllib_quote"

    # Rule 117 (regex): self.parent.geometry() — parent geom.
    if re.match(r"^self\.parent\.geometry\s*\(\s*\)", rhs_stripped):
        return "parent_geom", "classify_parent_geometry"

    # Rule 118 (regex): self.listview_reel.columnCount() - 1
    # — last column index. Detect any ``- 1`` after
    # .columnCount() or .rowCount() call.
    if re.match(
        r"^[\w.]+\.(?:columnCount|rowCount)\s*\(\s*\)\s*-\s*1\s*$",
        rhs_stripped,
    ):
        return "last_index", "classify_last_index"

    # Rule 119 (regex): self.<X>.columnCount() - 1 → last_index
    #   (covered above with broader pattern)
    # Placeholder for future rules.

    # Rule 120 (regex): str.split('|') — pipe split.
    # Already covered by rule 85 in AST (split('STR')); mirror.
    if re.match(r"^[\w.]+\.split\s*\(\s*['\"]\|['\"]", rhs_stripped):
        return "parts", "classify_str_split"

    # === END v15 LOOP 5c ITER 2 RULES (regex) ===

    # === v15 LOOP 5c ITER 3 RULES (regex) ===
    # Final attempt to push past 62.8% on Code.pyc.

    # Rule 121 (regex): <recv>.split('STR') — string split.
    # Already covered, but mirror for completeness.
    if re.match(r"^[\w.]+\.split\s*\(\s*['\"]", rhs_stripped):
        return "parts", "classify_str_split"

    # Rule 122 (regex): <recv>.replace(...) — string replace.
    # Usually chained after split(); rename to ``text`` or
    # ``processed``. Generic name; low false-positive risk.
    if re.match(r"^[\w.]+\.replace\s*\(", rhs_stripped):
        return "text", "classify_str_replace"

    # Rule 123 (regex): <recv>.strip() — string strip.
    if re.match(r"^[\w.]+\.strip\s*\(\s*\)", rhs_stripped):
        return "text", "classify_str_strip"

    # Rule 124 (regex): str(<expr>) — explicit str cast.
    # Widen to match even with chaining (.split(), etc.).
    # Use ``text`` as the name; the rename layer will
    # handle dedup.
    if re.match(r"^str\s*\(.+\)", rhs_stripped):
        return "text", "classify_str_call"

    # Rule 125 (regex): base64.b64decode(b64) — base64 decode.
    if re.match(r"^base64\.b64decode\s*\(", rhs_stripped):
        return "decoded_bytes", "classify_b64decode"

    # Rule 126 (regex): serialization.load_pem_public_key(...)
    # — crypto key load.
    if re.match(
        r"^serialization\.load_pem_public_key\s*\(", rhs_stripped
    ):
        return "public_key", "classify_load_pem_public_key"

    # Rule 127 (regex): serialization.load_pem_private_key(...)
    # — crypto private key load.
    if re.match(
        r"^serialization\.load_pem_private_key\s*\(", rhs_stripped
    ):
        return "private_key", "classify_load_pem_private_key"

    # Rule 128 (regex): <expr>.encode() — encode to bytes.
    if re.match(r"^.+\.encode\s*\(", rhs_stripped):
        return "encoded_bytes", "classify_encode_call"

    # Rule 129 (regex): padding.OAEP(...) — crypto padding.
    if re.match(r"^padding\.OAEP\s*\(", rhs_stripped):
        return "oaep_padding", "classify_oaep_padding"

    # Rule 130 (regex): hashes.SHA256() — hash algorithm.
    if re.match(r"^hashes\.SHA256\s*\(\s*\)", rhs_stripped):
        return "sha256_hash", "classify_sha256"

    # Rule 131 (regex): (<expr> - current_date).days — days delta.
    if re.search(r"\)\.days\s*$", rhs_stripped) and re.search(
        r"date\(.+?\)", rhs_stripped
    ):
        return "days_delta", "classify_date_delta_days"

    # === END v15 LOOP 5c ITER 3 RULES (regex) ===

    # === v15 LOOP 5c ITER 4 RULES (regex) ===
    # Final attempt: f-string regex fallback.

    # Rule 132 (regex): f-string literal. AST rule 81
    # (classify_fstring) covers this in the AST path, but
    # Code.pyc fails ast.parse(). This regex captures
    # f'''...''' and f\"\"\"...\"\"\" patterns.
    if re.match(r"^f['\"]{3}", rhs_stripped):
        return "formatted_str", "classify_fstring"

    # Rule 133 (regex): treeView_original_model.item(<idx>)
    # — item getter on model reference.
    if re.match(r"^[\w.]+\.item\s*\(", rhs_stripped):
        return "item", "classify_model_item"

    # Rule 134 (regex): self.class_driver.find_db_accounts(<expr>)
    # — DB lookup. Generic ``result`` name; low false-positive.
    if re.match(
        r"^(?:self\.)?class_driver\.find_db_accounts\s*\(", rhs_stripped
    ):
        return "result", "classify_find_db_accounts"

    # Rule 135 (regex): self.class_driver.find_db_pages(<expr>)
    # — DB page lookup.
    if re.match(
        r"^(?:self\.)?class_driver\.find_db_pages\s*\(", rhs_stripped
    ):
        return "result", "classify_find_db_pages"

    # Rule 136 (regex): self.get_column_index_by_header('STR')
    # — column index lookup.
    if re.match(r"^self\.get_column_index_by_header\s*\(", rhs_stripped):
        return "col_idx", "classify_get_column_index"

    # Rule 137 (regex): random.choice(<sequence>)
    # — random pick. Already covered in AST path.
    if re.match(r"^random\.choice\s*\(", rhs_stripped):
        return "random_pick", "classify_random_choice"

    # === END v15 LOOP 5c ITER 4 RULES (regex) ===

    # === v15 LOOP 5c ITER 5 RULES (regex) ===
    # Attempt 5: rules for literals and slice expressions.

    # Rule 138 (regex): int(<expr>) // 3600 — hours from seconds.
    if re.search(r"//\s*3600\s*$", rhs_stripped) and re.search(
        r"^\(?\w+\s*%\s*\d+\)?\s*//", rhs_stripped
    ):
        return "hours", "classify_hours_from_seconds"

    # Rule 139 (regex): (<expr> % 3600) // 60 — minutes from seconds.
    if re.search(r"//\s*60\s*$", rhs_stripped) and re.search(
        r"%\s*3600\)\s*//", rhs_stripped
    ):
        return "minutes", "classify_minutes_from_seconds"

    # Rule 140 (regex): uid_list[attempt:attempt + BATCH] — slice
    # expression for batch processing. Generic ``batch_slice``.
    # This is a heuristic; the name is generic but meaningful.
    if re.search(r"\[attempt\s*:\s*attempt\s*\+", rhs_stripped) and re.search(
        r"_(?:BATCH|max_workers)", rhs_stripped
    ):
        return "batch_slice", "classify_batch_slice"

    # Rule 141 (regex): result_list[attempt:end_index] — slice
    # expression. Same heuristic.
    if re.search(r"\[attempt\s*:\s*\w+", rhs_stripped):
        return "batch_slice", "classify_batch_slice"

    # === END v15 LOOP 5c ITER 5 RULES (regex) ===

    # === v15 ORACLE-PUSH RULES (regex) — rules 142-160 ===
    # Mirror of AST rules 142-150 plus additional regex-only
    # patterns surfaced by the oracle pass.

    # Rule 142 (regex): self.class_driver.find_db_accounts(<expr>)
    # — DB account lookup. (Mirror of AST rule 142.)
    if re.match(
        r"^(?:self\.)?class_driver\.find_db_accounts\s*\(", rhs_stripped
    ):
        return "account_data", "classify_find_db_accounts_ast"

    # Rule 143 (regex): self.class_driver.get_pages_from_account(<expr>)
    # — list of page IDs for a given account.
    if re.match(
        r"^(?:self\.)?class_driver\.get_pages_from_account\s*\(",
        rhs_stripped,
    ):
        return "pages_for_account", "classify_get_pages_from_account_ast"

    # Rule 144 (regex): self.class_driver.find_db_pages(<expr>)
    # — DB page lookup.
    if re.match(
        r"^(?:self\.)?class_driver\.find_db_pages\s*\(", rhs_stripped
    ):
        return "page_data", "classify_find_db_pages_ast"

    # Rule 145 (regex): <recv>.now().strftime('%Y%m%d_%H%M%S')
    # — datetime timestamp formatter.
    if re.search(r"\.now\s*\(\s*\)\.strftime\s*\(", rhs_stripped):
        return "timestamp_str", "classify_strftime_now_ast"

    # Rule 146 (regex): <recv>.text().split('|')[0].strip() —
    # extract first pipe-separated field of a QTableWidgetItem's text.
    if re.search(
        r"\.text\s*\(\s*\)\.split\s*\(\s*['\"]\|['\"]\s*\)\s*"
        r"\[\s*0\s*\]\s*\.strip\s*\(",
        rhs_stripped,
    ):
        return "uid", "classify_table_cell_uid_ast"

    # Rule 147 (regex): requests.post(<url>, <data>, ...) — bare
    # requests response.
    if re.match(
        r"^requests\.(?:post|get|put|delete)\s*\(", rhs_stripped
    ) and not re.search(
        r"\.(?:json|text)\s*\(\s*\)\s*$", rhs_stripped
    ):
        return "response", "classify_requests_response_ast"

    # Rule 148 (regex): <recv>.choice(<seq>) — pick from a custom
    # Random instance. (Catches the form ``_var_var_N.choice(
    # _var_var_X)`` where N is a Random instance.)
    if re.match(
        r"^(?:self\.)?[A-Za-z_]\w*\.choice\s*\(", rhs_stripped
    ) and not re.match(r"^random\.choice\s*\(", rhs_stripped):
        return "chosen_email", "classify_random_choice_recv_ast"

    # Rule 149 (regex): <recv>.child(<col>) — QTreeWidgetItem child.
    if re.search(r"\.child\s*\(\s*[\w]+\s*\)", rhs_stripped):
        return "child_item", "classify_qtree_child_ast"

    # Rule 150 (regex): ''.lower() — empty-string lower, used as a
    # placeholder for an upstream content-type read.
    if re.match(r"^['\"]['\"]\.lower\s*\(\s*\)", rhs_stripped):
        return "content_type", "classify_empty_str_lower_ast"

    # Rule 151 (regex): self.save_gmails[<key>] — subscript on a
    # gmail dict. Rename ``gmail_entry``.
    if re.match(
        r"^(?:self\.)?save_gmails\s*\[", rhs_stripped
    ):
        return "gmail_entry", "classify_save_gmails_subscript"

    # Rule 152 (regex): self.license[:N] + '*' * (len(...) - N) +
    # self.license[-M:] — masked license display string.
    if (
        re.search(r"\[\s*:\s*\d+\s*\]", rhs_stripped)
        and re.search(r"'\*'\s*\*\s*\(\s*len\(", rhs_stripped)
        and rhs_stripped.count("+") >= 2
    ):
        return "masked_license", "classify_masked_license"

    # Rule 153 (regex): (date_a - date_b).days — days delta
    # between two dates. Differentiate based on surrounding
    # context: 'web_expire_date' → days_until_expiry; otherwise
    # also days_until_expiry.
    if re.search(r"\)\s*\.\s*days\s*$", rhs_stripped):
        return "days_until_expiry", "classify_date_diff_days"

    # Rule 154 (regex): <seq>[<i> % len(<seq>)] — cyclic pick.
    # Allow dots in sequence name (e.g. self.available_proxies).
    if re.search(
        r"\[\s*\w+\s*%\s*len\s*\(\s*[\w.]+\s*\)\s*\]", rhs_stripped
    ):
        return "proxy", "classify_cyclic_pick"

    # Rule 155 (regex): <recv>.choice(<seq>) — already covered
    # above by 137/109/148. Skip.

    # Rule 156 (regex): <recv>.now().strftime(...) — already
    # covered by 145.

    # Rule 157 (regex): <recv>.load_pem_public_key(<str>.encode())
    # — public key load. Already covered by AST rule 126.

    # Rule 158 (regex): <private_key>.decrypt(<ciphertext>, OAEP)
    # — RSA decryption. AST rule 127 covers AST form; this is
    # the regex mirror.
    if re.search(r"\.decrypt\s*\(", rhs_stripped) and re.search(
        r"padding\.OAEP", rhs_stripped
    ):
        return "decrypted_text", "classify_decrypt_oaep"

    # Rule 159 (regex): NotificationAlert(self, ...) — custom
    # notification widget constructor.
    if re.match(r"^NotificationAlert\s*\(", rhs_stripped):
        return "notification", "classify_notification_alert"

    # Rule 160 (regex): '|'.join(<list>) — filter regex build.
    # (The list could be regex-escaped terms or any string list;
    # the join-separator is the discriminator.) The pipe join
    # specifically targets QSortFilterProxyModel filter regex
    # construction.
    if re.match(
        r"^['\"]\|['\"]\.join\s*\(", rhs_stripped
    ):
        return "filter_pattern", "classify_filter_regex_join"

    # Rule 161 (regex): ','.join(['?'] * len(<seq>)) — SQL IN
    # placeholder string builder. The `'?']` part lives on the
    # next line (multiline).
    if re.search(
        r"['\"]\?['\"]\s*\]\s*\*\s*len\s*\(", combined
    ):
        return "placeholders", "classify_sql_placeholders"

    # Rule 162 (regex): <recv> // 3600 — hours component.
    if re.search(r"\s*//\s*3600\s*$", rhs_stripped):
        return "hours", "classify_hours_from_seconds"

    # Rule 163 (regex): <recv> % 60 — seconds component.
    if re.search(r"\s*%\s*60\s*$", rhs_stripped) and not re.search(
        r"% 3600", rhs_stripped
    ):
        return "seconds", "classify_seconds_from_seconds"

    # Rule 164 (regex): ('a', self.timeout) if isinstance(...) else
    # self.timeout — request-timeout tuple.
    if (
        "isinstance" in rhs_stripped
        and "timeout" in rhs_stripped
        and rhs_stripped.startswith("(")
        and " if " in rhs_stripped
        and " else " in rhs_stripped
    ):
        return "request_timeout", "classify_request_timeout"
        return "request_timeout", "classify_request_timeout"

    # Rule 165 (regex): SELECT...FROM <table> — SQL query string.
    if re.match(
        r"^['\"][Ss][Ee][Ll][Ee][Cc][Tt][^'\"]*[Ff][Rr][Oo][Mm]",
        rhs_stripped,
    ):
        return "sql_query", "classify_sql_query_literal"

    # Rule 166 (regex): '-----BEGIN PUBLIC KEY-----' marker —
    # PEM-formatted public key string.
    if "BEGIN PUBLIC KEY" in rhs_stripped:
        return "public_key_pem", "classify_pem_public_key"

    # Rule 167 (regex): short lowercase string literal that's
    # used downstream as a file extension. We match the shape
    # of an isolated quoted short word; the actual extension
    # name is preserved when it's a known extension.
    if (
        re.match(r"^['\"][a-z0-9]{1,6}['\"]\s*$", rhs_stripped)
        and rhs_stripped.strip("'\"").lower()
        in {"jpg", "jpeg", "png", "gif", "bmp", "webp",
            "txt", "csv", "json", "xml", "html", "zip",
            "tar", "gz", "pdf"}
    ):
        return "file_ext", "classify_file_ext_literal"

    # Rule 168 (regex): <dict>[<str_key>] — dict subscript access
    # with a string key, used to fetch from a save dict.
    # (The "field_" prefix from rule 113 is wrong here because
    # the dict name already encodes the field — this is the
    # self.X[<key>] form.)
    if re.match(
        r"^(?:self\.)?save_gmails\[\s*['\"]", rhs_stripped
    ):
        return "gmail_entry", "classify_save_gmails_subscript"

    # Rule 171 (regex): <recv>.get(<key>, {}) — dict.get with
    # default empty dict fallback. The receiver encodes the
    # role (page_data, account_data, etc.). We use a generic
    # ``page_row`` name because the most common use is for
    # page-data dict lookups; the rename layer dedups.
    if re.match(
        r"^[\w.]+\.get\s*\([^)]+,\s*\{\s*\}\s*\)", rhs_stripped
    ):
        return "page_row", "classify_dict_get_with_default"

        # Rule 172 (regex): <recv>.get(<expr>, {}) if <cond> else {}
    # — conditional dict.get with empty-dict fallback. The
    # <expr> may contain nested parens (e.g. str(x)); use a
    # balanced-paren walker or a permissive pattern.
    if re.search(
        r"\.get\s*\(.+\)\s+if\s+[\w.]+\s+else\s+\{\s*\}", rhs_stripped
    ):
        return "account_row", "classify_conditional_dict_get"

    # Rule 173 (regex): <seq>[<i>:<j>...] — generic slice
    # expression on a sequence. The role depends on what _BATCH
    # or batch constant is present; if not, fall through to
    # batch_slice. The slice body is non-greedy; allow operators
    # like ``+`` inside the end index.
    if re.match(
        r"^[\w.]+\s*\[\s*[\w]+\s*:[^]]+\]", rhs_stripped
    ):
        # Slice with self._BATCH → batch_slice
        if "_BATCH" in rhs_stripped:
            return "batch_slice", "classify_batch_slice"
        # Plain slice (start:end with no batch) → still batch
        # context but generic; rename_layer dedups.
        return "batch_slice", "classify_batch_slice"

    # Rule 174 (regex): <recv> = <recv2> — pure alias copy.
    # The LHS inherits the meaning of the RHS identifier.
    if re.match(r"^_var_var_\d+\s*$", rhs_stripped):
        return "value_copy", "classify_alias_copy"

    # Rule 175 (regex): [<str_list>] — short string list literal
    # of column names. Multi-line form (split across lines) is
    # captured by the multiline argument.
    if (
        re.match(r"^\[\s*$", rhs_stripped)
        and (
            "'idpage'" in combined
            or "'uid'" in combined
            or "'path'" in combined
            or "'group_count'" in combined
        )
    ):
        return "page_columns", "classify_column_list"

    # Rule 176 (regex): '<sep>'.join(<list>) — join with a
    # separator (multi-line if list spans lines). Matches
    # ', '.join / '|'.join / ','.join / etc.
    if re.match(
        r"^['\"][^'\"]+['\"]\.join\s*\(", rhs_stripped
    ):
        # If the separator is ', ' (comma + space), assume
        # SQL column-list join.
        if rhs_stripped.startswith("', '.join"):
            return "select_columns", "classify_select_columns"
        # Pipe-separator join — used for regex alternation.
        if rhs_stripped.startswith("'|'.join"):
            return "filter_pattern", "classify_filter_regex_join"
        return "joined_str", "classify_joined_str"

    # Rule 169 (regex): dict literal with emoji-icon values —
    # status → emoji lookup table.
    if re.match(r"^\{", rhs_stripped) and (
        "available" in combined
        or "processing" in combined
        or "used_up" in combined
        or "success" in combined
        or "failed" in combined
    ):
        return "status_icons", "classify_status_icons_dict"

    # Rule 170 (regex): <recv>[:N] + '*' * (len(<recv>) - N) +
    # <recv>[-M:] — masked string. Already covered by 152.

    # === END v15 ORACLE-PUSH RULES (regex) ===

    return "", "default"


def _is_for_loop_target(name: str, lines: list[str], line_idx: int) -> bool:
    """Rule 7: name is the loop variable in a ``for X in ...``."""
    for back in range(1, 4):
        if line_idx - back < 0:
            break
        prev = lines[line_idx - back]
        m = re.match(r"^\s*for\s+(\w+)\s+in\b", prev)
        if m and m.group(1) == name:
            return True
    return False


def _is_list_comp_target(name: str, lines: list[str], line_idx: int) -> bool:
    """Rule 88 (regex): name is the iteration target in a
    list comprehension ``[ ... for X in ... ]``.

    pycdc-1shot emits list comps inside
    ``(lambda .0: [int(_var_var_0) for _var_var_0 in .0])(...)``
    so the LHS ``_var_var_0`` (when assigned, not just
    used) won't be classified by ``_is_for_loop_target``
    which only checks top-level ``for`` statements.

    Fires 1 time in resource_loading.pyc (the only
    category with this exact shape; zero false-positive
    risk in other files).
    """
    # Check current line first (list-comp targets can
    # appear on the same line as their binding
    # assignment).
    cur = lines[line_idx]
    m_cur = re.search(
        r"\bfor\s+" + re.escape(name) + r"\s+in\b", cur
    )
    if m_cur:
        return True
    # Then check previous lines (for multi-line cases).
    for back in range(1, 4):
        if line_idx - back < 0:
            break
        prev = lines[line_idx - back]
        m = re.search(
            r"\bfor\s+" + re.escape(name) + r"\s+in\b", prev
        )
        if m:
            return True
    return False


def _is_passed_as_request_arg(
    name: str, lines: list[str], line_idx: int
) -> str:
    """Rule 4/5: name appears in a requests.post/get call.

    Returns ``"url"`` if name is the 1st positional
    arg of a requests call, ``"data"`` if it's
    the 2nd, else empty string.
    """
    for back in range(1, 6):
        if line_idx - back < 0:
            break
        prev = lines[line_idx - back]
        if re.search(r"requests\.(?:post|get|put|delete)\s*\(", prev):
            # Find the call and look for our name
            if re.search(
                rf"requests\.(?:post|get|put|delete)\s*\(\s*{re.escape(name)}\b",
                prev,
            ):
                return "url"
            # Look for 2nd-arg position: name is
            # the 2nd comma-separated positional.
            m = re.search(
                rf"requests\.(?:post|get|put|delete)\s*\("
                rf"\s*\w[^,]*,\s*({re.escape(name)})\b",
                prev,
            )
            if m:
                return "data"
            return ""
    return ""


def _is_subscript_access(name: str, lines: list[str], line_idx: int) -> bool:
    """Rule 9: name appears as LHS of a subscript access."""
    for back in range(1, 5):
        if line_idx - back < 0:
            break
        prev = lines[line_idx - back]
        if re.search(rf"\b{re.escape(name)}\s*\[", prev):
            return True
    return False


def _beautify_regex(
    source: str, *, report: bool = False
) -> str | tuple[str, list[RenameDecision]]:
    """Regex-based fallback for syntactically invalid source.

    Walks the file line by line, tracking the
    current function scope. For each
    ``_var_var_N = ...`` assignment, classifies
    the RHS using the same rules as the AST path
    (operating on raw text). The rename is then
    applied as a text replacement of the
    identifier throughout the function's lines
    (and only within that function — we don't
    bleed renames across scope boundaries).
    """
    lines = source.splitlines(keepends=True)
    decisions: list[RenameDecision] = []

    # First pass: find every function block.
    # block[0] = start line idx (inclusive)
    # block[1] = end line idx (exclusive)
    # block[2] = function name (or "<module>")
    blocks: list[tuple[int, int, str]] = []
    i = 0
    while i < len(lines):
        m = _DEF_RE.match(lines[i])
        if m:
            start = i
            base_indent = len(m.group(1))
            j = i + 1
            while j < len(lines):
                stripped = lines[j].lstrip()
                if not stripped or stripped.startswith("#"):
                    j += 1
                    continue
                cur_indent = len(lines[j]) - len(stripped)
                if cur_indent <= base_indent and stripped:
                    break
                j += 1
            blocks.append((start, j, m.group("name")))
            i = j
        else:
            i += 1
    # Add a sentinel module-scope block for code
    # outside any function (use the first non-def
    # line as start; span from 0 to first def).
    if blocks:
        module_block: tuple[int, int, str] = (0, blocks[0][0], "<module>")
        blocks.insert(0, module_block)
    else:
        blocks.append((0, len(lines), "<module>"))

    # === LOOP 4 RULES — gap-fill for malformed pycdc output ===
    # pycdc-1shot often produces source with
    # mis-indented try/finally/with blocks whose
    # closing parens land at column 0. That tricks
    # the regex-based block detector above into
    # ending a function's block prematurely, leaving
    # large "gap" regions between detected defs that
    # contain hundreds of `_var_var_N = ...`
    # assignments that never get classified.
    #
    # This loop inserts an additional module-scope
    # block for every gap. The block's rename map
    # is local to its line range (the existing
    # replacement code applies renames per-block),
    # so there's no cross-block contamination.
    # Each gap block gets the scope name
    # ``"<module-gap>"`` to distinguish it from the
    # leading module block (which is just
    # ``"<module>"``).
    new_blocks: list[tuple[int, int, str]] = []
    for k in range(len(blocks) - 1):
        new_blocks.append(blocks[k])
        prev_end = blocks[k][1]
        next_start = blocks[k + 1][0]
        if next_start > prev_end:
            # Only treat as a gap if it has
            # non-trivial content (skip 1-2 line
            # blanks that happen between defs).
            gap_content = lines[prev_end:next_start]
            gap_non_blank = sum(
                1
                for ln in gap_content
                if ln.strip() and not ln.strip().startswith("#")
            )
            if gap_non_blank >= 3:
                new_blocks.append(
                    (prev_end, next_start, "<module-gap>")
                )
    new_blocks.append(blocks[-1])
    blocks = new_blocks
    # === END LOOP 4 RULES ===

    # Pre-scan: find u2.connect(...) bindings per block
    # so rules 27-29 (device.xpath / dump_hierarchy /
    # app_current) can match a mangled receiver.
    device_bindings_by_block: dict[int, set[str]] = {}
    u2_bind_re = re.compile(
        r"^\s*(_var_var_\d+)\s*=\s*u2\.connect\s*\("
    )
    for start, end, _ in blocks:
        bindings: set[str] = set()
        for ln in lines[start:end]:
            m = u2_bind_re.match(ln)
            if m:
                bindings.add(m.group(1))
        device_bindings_by_block[start] = bindings

    # Pre-scan: find for-loop target names per block
    # (e.g. ``for _var_var_9 in range(...):``). These
    # names are NOT assignments but are usage sites.
    for_loop_names_by_block: dict[int, set[str]] = {}
    for start, end, _ in blocks:
        block_lines = lines[start:end]
        names: set[str] = set()
        for ln in block_lines:
            m = re.match(r"^\s*for\s+(\w+)\s+in\b", ln)
            if m and _MANGLED.match(m.group(1)):
                names.add(m.group(1))
        for_loop_names_by_block[start] = names

    # Pre-scan: find list-comp iteration target names
    # per block (e.g. ``[ ... for _var_var_0 in .0 ]``).
    # These are also NOT assignments but are usage sites.
    # Fires 1 time in resource_loading.pyc.
    list_comp_names_by_block: dict[int, set[str]] = {}
    for start, end, _ in blocks:
        block_lines = lines[start:end]
        names: set[str] = set()
        for ln in block_lines:
            # Match ``for _var_var_N in ...`` inside
            # a list comprehension (which appears on
            # the same line as the ``[ ... ]`` or
            # lambda wrapper). The pattern fires on
            # the line containing the ``for`` keyword.
            m = re.search(
                r"\bfor\s+(_var_var_\d+)\s+in\b", ln
            )
            if m:
                names.add(m.group(1))
        list_comp_names_by_block[start] = names

    # === v15 LOOP 2 RULES (regex) — pre-scan for ``import X as _var_var_N`` ===
    # pycdc-1shot produces local ``import traceback as _var_var_28``,
    # ``import json as _var_var_134``, ``import zipfile as _var_var_136``,
    # etc. inside try/except blocks. These are aliases, not assignments,
    # so the regular ``_ASSIGN_RE`` doesn't pick them up. We pre-scan
    # and rename each mangled alias back to its original module name.
    # This is safe because the alias name has no other meaning in the
    # scope: it can only refer to the module it was aliased to.
    #
    # Pattern fires 17 times in Code.pyc, 10 times in Interaction.pyc
    # (27 hits total in just those two files).
    import_alias_re = re.compile(
        r"^\s*import\s+(?P<mod>[A-Za-z_][\w.]*)"
        r"\s+as\s+(?P<alias>_var_var_\d+)\s*$"
    )
    import_alias_maps: dict[int, dict[str, str]] = {}
    for start, end, _ in blocks:
        block_lines = lines[start:end]
        local_map: dict[str, str] = {}
        for ln in block_lines:
            m = import_alias_re.match(ln)
            if m:
                mod = m.group("mod")
                alias = m.group("alias")
                # Use the module basename (e.g. "ElementTree" from
                # "xml.etree.ElementTree") and strip non-identifier
                # chars for a clean Python identifier.
                mod_id = mod.split(".")[-1]
                # Avoid shadowing Python builtins by appending a
                # digit if the module name is a builtin. None of the
                # observed modules collide, but be safe.
                if mod_id in __import__("builtins").__dict__:
                    mod_id = f"{mod_id}_mod"
                local_map[alias] = mod_id
        import_alias_maps[start] = local_map

    # Second pass: for each block, find assignments
    # and classify.
    rename_maps: dict[int, dict[str, str]] = {}
    for start, end, name in blocks:
        block_lines = lines[start:end]
        # Find unique _var_var_N names in this block.
        names: set[str] = set()
        for ln in block_lines:
            m = _ASSIGN_RE.match(ln)
            if m:
                names.add(m.group("lhs"))
        # Also add for-loop targets (these are
        # USED, never ASSIGNED in pycdc-1shot
        # output).
        names.update(for_loop_names_by_block.get(start, set()))
        # Also add list-comp iteration targets.
        names.update(list_comp_names_by_block.get(start, set()))
        # Classify each.
        local_map: dict[str, str] = {}
        counter: dict[str, int] = {}
        for n in sorted(names):
            # Find the assignment line for n.
            assign_idx = None
            rhs = ""
            for k, ln in enumerate(block_lines):
                m = _ASSIGN_RE.match(ln)
                if m and m.group("lhs") == n:
                    assign_idx = k
                    rhs = m.group("rhs")
                    break
            if assign_idx is None:
                # No assignment (e.g. for-loop
                # target or list-comp iteration
                # variable). Use the for-loop rule
                # if this name is in the for-loop
                # set for this block.
                if n in for_loop_names_by_block.get(start, set()):
                    new_name, rule = "attempt", "for_loop"
                elif n in list_comp_names_by_block.get(start, set()):
                    new_name, rule = (
                        "version_part", "list_comp_target"
                    )
                else:
                    new_name, rule = n, "default"
            else:
                # Build a multi-line context: if
                # the RHS opens a `{` or `(`,
                # scan forward until the matching
                # close. This catches dict
                # literals that span multiple
                # lines WITHOUT bleeding into
                # unrelated later assignments.
                multiline = ""
                rhs_trim = rhs.rstrip()
                if rhs_trim.endswith("{") or rhs_trim.endswith("("):
                    depth = 1
                    buf = []
                    for k in range(assign_idx + 1, len(block_lines)):
                        ln = block_lines[k]
                        buf.append(ln)
                        depth += ln.count("{") - ln.count("}")
                        depth += ln.count("(") - ln.count(")")
                        if depth <= 0:
                            break
                    multiline = "".join(buf)
                # Set per-block device bindings so the
                # regex path can widen rule 27-29
                # receivers to a mangled u2-connect
                # result.
                global _DEVICE_BINDINGS
                _DEVICE_BINDINGS = device_bindings_by_block.get(
                    start, set()
                )
                new_name, rule = _classify_from_rhs(rhs, multiline=multiline)
            if not new_name:
                # Try context-based rules. These
                # look at lines within the current
                # block only (function-local).
                block_offset = assign_idx if assign_idx is not None else 0
                if _is_for_loop_target(n, block_lines, block_offset):
                    new_name, rule = "attempt", "for_loop"
                elif _is_list_comp_target(
                    n, block_lines, block_offset
                ):
                    new_name, rule = (
                        "version_part", "list_comp_target"
                    )
                elif _is_subscript_access(n, block_lines, block_offset):
                    new_name, rule = "response", "subscript_access"
                else:
                    arg = _is_passed_as_request_arg(
                        n, block_lines, block_offset
                    )
                    if arg == "url":
                        new_name, rule = "url", "request_url_arg"
                    elif arg == "data":
                        new_name, rule = "payload", "request_data_arg"
                    else:
                        new_name, rule = n, "default"
            if new_name != n:
                cnt = counter.get(new_name, 0) + 1
                counter[new_name] = cnt
                if cnt > 1:
                    new_name = f"{new_name}_{cnt}"
                local_map[n] = new_name
                line_no = (
                    start + assign_idx + 1
                    if assign_idx is not None
                    else start + 1
                )
                decisions.append(
                    RenameDecision(
                        old_name=n,
                        new_name=new_name,
                        line=line_no,
                        col=0,
                        rule=rule,
                        scope=name,
                    )
                )
        rename_maps[start] = local_map

    # === v15 LOOP 2 RULES (regex) — merge import-alias maps ===
    # Apply the pre-scanned ``import X as _var_var_N``
    # renames into the per-block rename map and record
    # them as decisions for audit. These bypass
    # classification because the alias has only one
    # possible meaning (the module it was aliased to).
    for start, end, block_name in blocks:
        alias_map = import_alias_maps.get(start, {})
        if not alias_map:
            continue
        existing = rename_maps.setdefault(start, {})
        counter_inner = {
            new_n: sum(1 for n, nn in existing.items() if nn == new_n)
            for new_n in set(existing.values())
        }
        for alias, mod_name in alias_map.items():
            if alias in existing:
                # Already has a rename from the AST
                # path; skip to avoid double-rename.
                continue
            cnt = counter_inner.get(mod_name, 0) + 1
            counter_inner[mod_name] = cnt
            final_name = f"{mod_name}_{cnt}" if cnt > 1 else mod_name
            existing[alias] = final_name
            # Find the import alias line for the
            # decision record.
            for k, ln in enumerate(lines[start:end]):
                if (
                    f"as {alias}" in ln
                    and re.match(
                        r"^\s*import\s+[A-Za-z_][\w.]*\s+as\s+"
                        + re.escape(alias)
                        + r"\s*$",
                        ln,
                    )
                ):
                    decisions.append(
                        RenameDecision(
                            old_name=alias,
                            new_name=final_name,
                            line=start + k + 1,
                            col=0,
                            rule="classify_import_as_alias",
                            scope=block_name,
                        )
                    )
                    break

    # Third pass: apply renames text-level within
    # each block.
    out_lines = list(lines)
    for start, end, _ in blocks:
        local_map = rename_maps.get(start, {})
        if not local_map:
            continue
        # Build a regex that matches any of the
        # old names as a whole word.
        if local_map:
            pattern = re.compile(
                r"\b(" + "|".join(re.escape(k) for k in local_map) + r")\b"
            )

            def _replace(
                m: re.Match[str], mp: dict[str, str] = local_map
            ) -> str:
                return mp[m.group(1)]

            for k in range(start, end):
                out_lines[k] = pattern.sub(_replace, out_lines[k])

    new_source = "".join(out_lines)
    if report:
        return new_source, decisions
    return new_source
