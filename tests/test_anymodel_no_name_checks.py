"""anymodel slice A -- no shipping code decides by a model's NAME.

Plan: docs/PLANS/rebuild-engine/2026-10-25-anymodel-every-new-model-works-with-no-code.md
Lesson: docs/PLANS/game-plans/LESSONS.md row 119.

The rule (CLAUDE.md sec-4.6): behaviour that depends on what a model can do
reads the RESOLVED capability profile (server/engine_rebuild/capabilities/),
never a list of model names. This test is its enforcer. It scans the shipping
code once, finds every place a model id (or a model-id-shaped prefix) is used
to DECIDE something, and fails on any such place that is not in
tests/anymodel_name_checks_allowed.json. The allowlist may only shrink: an
entry whose code is gone fails as stale, so a fixed hit leaves the list in the
same change.

What counts as a hit (Python by its syntax tree, JavaScript by a small lexer):
  substring   "gemini-3" in model_id            (also `not in`, f-strings, "x" + v)
  equals      model == "gpt-4o"  /  case "gpt-4o":  (JS: === == !== !=)
  startswith  m.startswith("gpt-5") / (("o1", "o3")) / (A_BOUND_NAME)
  endswith    the same, at the end
  membership  m in ("a", "b")  /  TABLE["gpt-4o"]  /  set.has("gpt-4o")
  collection  a tuple / list / set / dict (keys AND values) holding model ids,
              frozenset(...) / set(...) calls included
  default     a parameter default, `x or "id"`, `.get(k, "id")`, `model="id"`,
              `return "id"`, a ternary arm (JS: `= 'id'`, `|| 'id'`, `?? 'id'`)
  assigned    NAME = "id"  (a bound model id, later compared or sent)
  regex       /^gpt-5/.test(model)  (JS)

Never a hit: comments, docstrings, log and print calls, exception messages,
an id passed as a plain call argument (`getElementById('claude-code-x')`).

The model-id vocabulary is DERIVED from the manifest's own keys, never typed
(plan fold 4): a family is the alphabetic stem of a key that carries a version
(`claude-opus-5-5` -> `claude`; a stem glued to its digit keeps the digit:
`o4-mini` -> `o4`); `default` and bare tier words are never families, but a
tier word followed by `-<digit>` (`opus-4`) looks like an id and is a hit. A
bare stem (`"gpt"`) is a hit only when compared against something named
`model` (class routing). So is a name SPLIT INTO PIECES (reasonday-d3): a bare
tier word (`"opus"`, derived from the keys like the stems) or a bare version
(`"4.5"`, `"4-5"`, `"45"`) tested against something named `model` -- the shape
`model.includes('opus') && model.includes('4.5')`, which names no whole id.

Not scanned, each with its reason:
  server/engine/                       the frozen Stable engine (CLAUDE.md sec-16;
                                       read-only, retires at Sprint 13)
  server/engine_rebuild/capabilities/  the resolver package: where model
                                       knowledge BELONGS (manifest, adapters
                                       that parse provider lists; plan fold 5)
  tools/                               the loop's tooling; its price tables keyed
                                       by model id are price data the provider
                                       publishes per id (plan fold 8)
  tests/, verification/, docs/         not shipping code
  *.bak, *.orig, BACKUP-* folders      backup copies (plan fold 1)
A shipping file that does not parse FAILS the test (it is reported, never
silently skipped -- plan fold 1).
"""

from __future__ import annotations

import ast
import json
import re
import time
from collections import Counter
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

import pytest

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "server" / "engine_rebuild" / "capabilities" / "manifest_data.json"
ALLOWLIST = Path(__file__).resolve().parent / "anymodel_name_checks_allowed.json"

CLASSES = {"capability", "default-model", "routing", "names-a-model"}
SLICES = {"argonrow", "C", "D", "E", "F", "G", "permanent"}
FIX_HINT = (
    "read the resolved capability profile instead "
    "(server/engine_rebuild/capabilities/resolver.py; CLAUDE.md sec-4.6). "
    "Code whose job is to OFFER one named model (a preset, a first-run "
    "default) goes in tests/anymodel_name_checks_allowed.json as class "
    "names-a-model with its reason."
)


class Hit(NamedTuple):
    file: str
    scope: str
    kind: str
    text: str


# ---------------------------------------------------------------------------
# The vocabulary: derived from the manifest's keys
# ---------------------------------------------------------------------------


class Vocab(NamedTuple):
    stems: frozenset   # families written stem-then-version: claude, gpt, gemini
    glued: frozenset   # families whose stem is glued to its digit: o1, o3, o4
    tiers: frozenset   # stem-tier pairs from versioned keys: claude-opus, grok-code
    named: frozenset   # versionless full ids the manifest names: deepseek-chat


def derive_vocab(keys):
    stems, glued, tiers, named = set(), set(), set(), set()
    for key in keys:
        k = str(key).lower().strip()
        head = re.match(r"[a-z]+", k)
        if not head or head.group(0) == "default":
            continue
        stem, rest = head.group(0), k[head.end():]
        if not re.search(r"\d", k):
            # A versionless key is a family only through its versioned
            # siblings; a full one (`deepseek-chat`) is still a real id.
            if rest.startswith("-") and len(rest) > 1:
                named.add(k)
            continue
        if rest[:1].isdigit():
            glued.add(stem + re.match(r"\d+", rest).group(0))
            continue
        stems.add(stem)
        segs = rest.lstrip("-").split("-")
        if len(segs) > 1 and segs[0].isalpha():
            tiers.add(stem + "-" + segs[0])
    named = {k for k in named if k.split("-")[0] in stems}
    return Vocab(frozenset(stems), frozenset(glued), frozenset(tiers), frozenset(named))


def _alt(words):
    return "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True))


@lru_cache(maxsize=8)
def _patterns(vocab):
    stem = re.compile(r"(?<![a-z0-9])(%s)(?=[-\d])" % _alt(vocab.stems)) if vocab.stems else None
    glued = re.compile(r"(?<![a-z0-9])(?:%s)(?![a-z0-9])" % _alt(vocab.glued)) if vocab.glued else None
    words = {t.split("-", 1)[1] for t in vocab.tiers}
    tier = re.compile(r"(?<![a-z0-9])(?:%s)-\d" % _alt(words)) if words else None
    return stem, glued, tier


@lru_cache(maxsize=8)
def _tier_words(vocab):
    return frozenset(t.split("-", 1)[1] for t in vocab.tiers)


# A bare version piece: `4.5`, `4-5`, `45`, `3_7`.
_VERSION_PIECE = re.compile(r"\d+(?:[._-]\d+)*")


@lru_cache(maxsize=8)
def _prefilter(vocab):
    """Matches any text `classify` could call an id, a stem or a piece, and
    more: a file it does not match has no hit, so its walk is skipped (speed
    only)."""
    words = _tier_words(vocab)
    alts = [_alt(vocab.stems | vocab.glued)] if vocab.stems | vocab.glued else []
    if words:
        alts.append(r"(?:%s)(?![a-z0-9])" % _alt(words))
    alts.append(r"(?<=['\"`])\d+(?:[._-]\d+)*(?=['\"`])")
    return re.compile(r"(?<![a-z0-9])(?:%s)" % "|".join(alts))


def mentions_a_model(source, vocab):
    pre = _prefilter(vocab)
    return bool(pre and pre.search(source.lower()))


def classify(text, vocab):
    """'id' when `text` looks like a model id or id prefix, 'stem' for a bare
    family stem (`"gpt"`), 'piece' for a bare tier word (`"opus"`) or a bare
    version (`"4.5"`) -- a stem or a piece is a hit only against something
    named `model` -- else None. Case-insensitive; `{}` stands for an
    interpolated part of an f-string or template literal. An id is one token:
    a string with whitespace inside (a sentence, an HTML template) is not."""
    t = text.strip().lower() if text else ""
    if not t or any(c.isspace() for c in t):
        return None
    stem_re, glued_re, tier_re = _patterns(vocab)
    for m in (stem_re.finditer(t) if stem_re else ()):
        rest = t[m.end():]
        if rest[0].isdigit():
            return "id"
        tail = re.match(r"[a-z0-9.{}-]*", rest[1:]).group(0)
        segs = tail.split("-")
        if (tail == "" or segs[0] == "{}" or f"{m.group(1)}-{segs[0]}" in vocab.tiers
                or any(c.isdigit() for c in tail)):
            return "id"
        full = m.group(1) + "-" + tail
        if any(full == k or full.startswith(k + "-") for k in vocab.named):
            return "id"
    if (glued_re and glued_re.search(t)) or (tier_re and tier_re.search(t)):
        return "id"
    if t in vocab.stems:
        return "stem"
    if t in _tier_words(vocab) or _VERSION_PIECE.fullmatch(t):
        return "piece"
    return None


# ---------------------------------------------------------------------------
# Python: one pass over the syntax tree
# ---------------------------------------------------------------------------

_LOG_ATTRS = {"debug", "info", "warning", "warn", "error", "exception", "critical",
              "log", "fatal"}
_COLL_CALLS = {"frozenset", "set", "tuple", "list", "dict"}
_COLL_NODES = (ast.Tuple, ast.List, ast.Set, ast.Dict)
_RE_DECIDING = {"match", "search", "fullmatch", "compile", "findall", "finditer"}


def regex_names_a_model(body, vocab):
    """True when a regular expression's text names a model id or family."""
    b = body.lower()
    if classify(re.sub(r"\\[dws]", "0", b), vocab) == "id":
        return True
    words = set(re.findall(r"[a-z]+\d*", re.sub(r"\\[a-z]", " ", b)))
    return bool(words & (vocab.stems | vocab.glued))


class _PyScan(ast.NodeVisitor):
    def __init__(self, relpath, vocab, bound):
        self.rel, self.vocab, self.bound = relpath, vocab, bound
        self.scope, self.hits, self.done = [], [], set()

    # -- helpers -----------------------------------------------------------
    def _where(self, suffix=None):
        s = ".".join(self.scope) or "<module>"
        return f"{s}:{suffix}" if suffix else s

    def _text(self, node):
        """(reported text, string value) for a string-shaped node, else None."""
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return node.value, node.value
        if isinstance(node, ast.JoinedStr):
            s = "".join(v.value if isinstance(v, ast.Constant) and isinstance(v.value, str)
                        else "{}" for v in node.values)
            return s, s
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            left = self._text(node.left)
            if left and not isinstance(node.left, ast.Name):
                right = self._text(node.right)
                s = left[1] + (right[1] if right and not isinstance(node.right, ast.Name) else "{}")
                return s, s
            return None
        if isinstance(node, ast.Name) and node.id in self.bound:
            return node.id, self.bound[node.id]
        return None

    def _hit(self, node, kind, other=None, suffix=None):
        if id(node) in self.done:
            return
        self.done.add(id(node))
        got = self._text(node)
        if not got:
            return
        cls = classify(got[1], self.vocab)
        if cls is None:
            return
        if cls in ("stem", "piece") and (other is None or "model" not in ast.unparse(other).lower()):
            return
        self.hits.append(Hit(self.rel, self._where(suffix), kind, got[0]))

    def _is_coll_call(self, node):
        return (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id in _COLL_CALLS and bool(node.args))

    def _is_coll(self, node):
        return isinstance(node, _COLL_NODES) or self._is_coll_call(node)

    def _items(self, node):
        if isinstance(node, ast.Dict):
            kids = [k for k in node.keys if k is not None] + list(node.values)
        elif isinstance(node, (ast.Tuple, ast.List, ast.Set)):
            kids = node.elts
        elif self._is_coll_call(node):
            kids = node.args
        else:
            return
        self.done.add(id(node))
        for kid in kids:
            if self._is_coll(kid):
                yield from self._items(kid)
            elif not isinstance(kid, ast.Name):
                yield kid

    def _collection(self, node, kind="collection", other=None, suffix=None):
        for item in list(self._items(node)):
            self._hit(item, kind, other=other, suffix=suffix)

    def _value(self, node, kind, suffix=None):
        """A value position: an assignment, a return, a default."""
        if isinstance(node, ast.IfExp):
            self._value(node.body, kind, suffix)
            self._value(node.orelse, kind, suffix)
        elif self._is_coll(node):
            if id(node) not in self.done:
                self._collection(node, suffix=suffix)
        elif not isinstance(node, ast.Name) and self._text(node):
            self._hit(node, kind, suffix=suffix)

    @staticmethod
    def _is_log(node):
        f = node.func
        if isinstance(f, ast.Name):
            return f.id == "print"
        if isinstance(f, ast.Attribute) and f.attr in _LOG_ATTRS:
            recv = ast.unparse(f.value).lower()
            return "log" in recv or recv == "warnings"
        return False

    # -- scopes ------------------------------------------------------------
    def _def(self, node):
        self.scope.append(node.name)
        if not isinstance(node, ast.ClassDef):
            for d in node.args.defaults + [d for d in node.args.kw_defaults if d is not None]:
                self._value(d, "default")
        self.generic_visit(node)
        self.scope.pop()

    visit_FunctionDef = visit_AsyncFunctionDef = visit_ClassDef = _def

    # -- value positions ---------------------------------------------------
    def visit_Assign(self, node):
        self._value(node.value, "assigned", ast.unparse(node.targets[0]))
        self.generic_visit(node)

    def visit_AnnAssign(self, node):
        if node.value is not None:
            self._value(node.value, "assigned", ast.unparse(node.target))
        self.generic_visit(node)

    def visit_Return(self, node):
        if node.value is not None:
            self._value(node.value, "default")
        self.generic_visit(node)

    def visit_BoolOp(self, node):
        if isinstance(node.op, ast.Or):
            for v in node.values:
                if not isinstance(v, ast.Name) and self._text(v):
                    self._hit(v, "default")
        self.generic_visit(node)

    # -- decisions ---------------------------------------------------------
    def visit_Compare(self, node):
        left = node.left
        for op, right in zip(node.ops, node.comparators):
            if isinstance(op, (ast.In, ast.NotIn)):
                if self._is_coll(right):
                    self._collection(right, "membership", other=left)
                else:
                    self._hit(left, "substring", other=right)
            elif isinstance(op, (ast.Eq, ast.NotEq, ast.Is, ast.IsNot)):
                self._hit(left, "equals", other=right)
                self._hit(right, "equals", other=left)
            left = right
        self.generic_visit(node)

    def visit_Call(self, node):
        if self._is_log(node):
            return
        f = node.func
        if self._is_coll_call(node) and id(node) not in self.done:
            self._collection(node)
        if isinstance(f, ast.Attribute):
            if f.attr in ("startswith", "endswith") and node.args:
                arg = node.args[0]
                items = list(self._items(arg)) if self._is_coll(arg) else [arg]
                for item in items:
                    self._hit(item, f.attr, other=f.value)
            elif (f.attr in _RE_DECIDING and isinstance(f.value, ast.Name)
                  and f.value.id == "re" and node.args):
                got = self._text(node.args[0])
                if got and regex_names_a_model(got[1], self.vocab):
                    self.done.add(id(node.args[0]))
                    self.hits.append(Hit(self.rel, self._where(), "regex", got[0]))
            elif f.attr == "get" and len(node.args) >= 2:
                self._value(node.args[1], "default")
        for kw in node.keywords:
            if kw.arg and "model" in kw.arg.lower():
                self._value(kw.value, "default")
        self.generic_visit(node)

    def visit_Subscript(self, node):
        self._hit(node.slice, "membership", other=node.value)
        self.generic_visit(node)

    def visit_MatchValue(self, node):
        self._hit(node.value, "equals")
        self.generic_visit(node)

    def _literal(self, node):
        if id(node) not in self.done:
            self._collection(node)
        self.generic_visit(node)

    visit_Tuple = visit_List = visit_Set = visit_Dict = _literal


def scan_python(source, relpath, vocab):
    """(hits, error). A file that does not parse returns its error, never []."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError) as exc:
        return [], (f"{relpath}: does not parse ({exc}) -- the name-check scan "
                    f"cannot see it; fix the file")
    if not mentions_a_model(source, vocab):
        return [], None
    bound = {}
    for n in ast.walk(tree):
        target = value = None
        if isinstance(n, ast.Assign) and len(n.targets) == 1:
            target, value = n.targets[0], n.value
        elif isinstance(n, ast.AnnAssign):
            target, value = n.target, n.value
        if (isinstance(target, ast.Name) and isinstance(value, ast.Constant)
                and isinstance(value.value, str) and classify(value.value, vocab) == "id"):
            bound[target.id] = value.value
    scan = _PyScan(relpath, vocab, bound)
    scan.visit(tree)
    return scan.hits, None


# ---------------------------------------------------------------------------
# JavaScript: a small lexer (comments, strings, templates, regex literals)
# ---------------------------------------------------------------------------

_RE_PREV_OPS = set("(,=:[!&|?{};+-*%<>~^") | {
    "=>", "&&", "||", "??", "===", "!==", "==", "!=", "<=", ">=", "+=", "-=",
    "*=", "/=", "%=", "&=", "|=", "^=", "**", "...",
}
_RE_PREV_WORDS = {"return", "typeof", "case", "do", "else", "in", "of", "new",
                  "delete", "void", "throw", "instanceof", "yield", "await"}
_JS_OPS = ("===", "!==", "...", "**=", "<<=", ">>=", ">>>", "==", "!=", "<=",
           ">=", "&&", "||", "??", "?.", "=>", "++", "--", "+=", "-=", "*=",
           "/=", "%=", "&=", "|=", "^=", "**", "<<", ">>")
_JS_METHODS = {"includes": "substring", "indexOf": "substring",
               "startsWith": "startswith", "endsWith": "endswith", "has": "membership"}
_JS_EQ = {"===", "==", "!==", "!="}


def _js_template(src, i):
    buf, n = [], len(src)
    while i < n:
        ch = src[i]
        if ch == "\\":
            buf.append(src[i + 1:i + 2])
            i += 2
            continue
        if ch == "`":
            return "end", "".join(buf), i + 1
        if ch == "$" and src[i + 1:i + 2] == "{":
            return "interp", "".join(buf), i + 2
        buf.append(ch)
        i += 1
    return "end", "".join(buf), n


def _js_lex(src):
    """Tokens [type, value, start, end]; type is str / re / name / num / op.
    A template literal is one `str` token whose interpolations read `{}`; the
    code inside an interpolation is lexed as code, in place."""
    toks, i, n = [], 0, len(src)
    open_tpl = []                  # [token, parts, brace depth] per open ${
    while i < n:
        c = src[i]
        if c in " \t\r\n":
            i += 1
        elif src.startswith("//", i):
            j = src.find("\n", i)
            i = n if j < 0 else j
        elif src.startswith("/*", i):
            j = src.find("*/", i + 2)
            i = n if j < 0 else j + 2
        elif c in "'\"":
            j, buf = i + 1, []
            while j < n and src[j] != c and src[j] != "\n":
                if src[j] == "\\":
                    buf.append(src[j + 1:j + 2])
                    j += 2
                    continue
                buf.append(src[j])
                j += 1
            toks.append(["str", "".join(buf), i, j + 1])
            i = j + 1
        elif c == "`":
            tok = ["str", None, i, None]
            toks.append(tok)
            kind, text, i = _js_template(src, i + 1)
            if kind == "end":
                tok[1], tok[3] = text, i
            else:
                open_tpl.append([tok, [text], 0])
        elif c == "}" and open_tpl and open_tpl[-1][2] == 0:
            entry = open_tpl[-1]
            kind, text, i = _js_template(src, i + 1)
            entry[1] += ["{}", text]
            if kind == "end":
                open_tpl.pop()
                entry[0][1], entry[0][3] = "".join(entry[1]), i
        elif c == "/" and _regex_may_start(toks):
            j, in_class = i + 1, False
            while j < n and src[j] != "\n":
                ch = src[j]
                if ch == "\\":
                    j += 2
                    continue
                if ch == "[":
                    in_class = True
                elif ch == "]":
                    in_class = False
                elif ch == "/" and not in_class:
                    break
                j += 1
            if j < n and src[j] == "/":
                body, j = src[i + 1:j], j + 1
                while j < n and src[j].isalpha():
                    j += 1
                toks.append(["re", body, i, j])
                i = j
            else:
                toks.append(["op", "/", i, i + 1])
                i += 1
        elif c.isalpha() or c in "_$":
            j = i + 1
            while j < n and (src[j].isalnum() or src[j] in "_$"):
                j += 1
            toks.append(["name", src[i:j], i, j])
            i = j
        elif c.isdigit():
            j = i + 1
            while j < n and (src[j].isalnum() or src[j] in "._"):
                j += 1
            toks.append(["num", src[i:j], i, j])
            i = j
        else:
            op = next((o for o in _JS_OPS if src.startswith(o, i)), c)
            if open_tpl and op == "{":
                open_tpl[-1][2] += 1
            elif open_tpl and op == "}":
                open_tpl[-1][2] -= 1
            toks.append(["op", op, i, i + len(op)])
            i += len(op)
    for tok, parts, _ in open_tpl:      # unterminated template: keep what we saw
        tok[1], tok[3] = "".join(parts), n
    return toks


def _regex_may_start(toks):
    if not toks:
        return True
    typ, val = toks[-1][0], toks[-1][1]
    return (typ == "op" and val in _RE_PREV_OPS) or (typ == "name" and val in _RE_PREV_WORDS)


def _tok(toks, k):
    return toks[k] if 0 <= k < len(toks) else [None, None, 0, 0]


def _is(tok, typ, *vals):
    return tok[0] == typ and (not vals or tok[1] in vals)


def _chain(toks, i, step):
    """The names of the operand that ends (step -1) or starts (step 1) at
    token i: `a.b?.c(x).d` -- names, dots and balanced brackets only."""
    names, depth = [], 0
    opens, closes = ("(", "["), (")", "]")
    if step < 0:
        opens, closes = closes, opens
    while 0 <= i < len(toks):
        typ, val = toks[i][0], toks[i][1]
        if typ == "op" and val in opens:
            depth += 1
        elif typ == "op" and val in closes:
            if depth == 0:
                break
            depth -= 1
        elif depth == 0 and not (typ == "name" or (typ == "op" and val in (".", "?."))):
            break
        if typ == "name":
            names.append(val)
        i += step
    return names


def _js_kind(toks, k, top, cls):
    tok = toks[k]
    p1, p2, p3 = _tok(toks, k - 1), _tok(toks, k - 2), _tok(toks, k - 3)
    j = next((x for x in range(k + 1, len(toks)) if toks[x][2] >= tok[3]), len(toks))
    nxt = _tok(toks, j)

    def names_model(names):        # a bare stem counts only against a model
        return cls == "id" or any("model" in n.lower() for n in names)

    if _is(p1, "op", "(") and _is(p2, "name", *_JS_METHODS) and _is(p3, "op", ".", "?."):
        return _JS_METHODS[p2[1]] if names_model(_chain(toks, k - 4, -1)) else None
    if _is(p1, "op", *_JS_EQ):
        return "equals" if names_model(_chain(toks, k - 2, -1)) else None
    if _is(nxt, "op", *_JS_EQ):
        return "equals" if names_model(_chain(toks, j + 1, 1)) else None
    if cls != "id":
        return None
    if _is(p1, "name", "case"):
        return "equals"
    if _is(p1, "op", "||", "??", "=", "?") or _is(p1, "name", "return"):
        return "default"
    if _is(p1, "op", ":") and top != "{":
        return "default"
    if top == "[" and _is(p1, "op", "[", ","):
        return "collection"
    if top == "{" and (_is(p1, "op", ":") or (_is(p1, "op", "{", ",") and _is(nxt, "op", ":"))):
        return "collection"
    return None


def _js_regex_hit(toks, k, vocab):
    body = toks[k][1].lower()
    nxt1, nxt2 = _tok(toks, k + 1), _tok(toks, k + 2)
    p1, p2, p3 = _tok(toks, k - 1), _tok(toks, k - 2), _tok(toks, k - 3)
    deciding = ((_is(nxt1, "op", ".") and _is(nxt2, "name", "test", "exec"))
                or (_is(p1, "op", "(") and _is(p2, "name", "match", "search")
                    and _is(p3, "op", ".", "?.")))
    return deciding and regex_names_a_model(body, vocab)


def scan_js(source, relpath, vocab):
    if not mentions_a_model(source, vocab):
        return []
    toks = _js_lex(source)
    hits, stack, scope = [], [], "<module>"
    for k, tok in enumerate(toks):
        typ, val = tok[0], tok[1]
        if typ == "op" and val in ("(", "[", "{"):
            console = (val == "(" and _is(_tok(toks, k - 3), "name", "console")
                       and _is(_tok(toks, k - 2), "op", ".", "?."))
            stack.append((val, console))
            continue
        if typ == "op" and val in (")", "]", "}"):
            if stack:
                stack.pop()
            continue
        if typ == "name":
            nxt = _tok(toks, k + 1)
            if not stack and val in ("function", "class", "const", "let", "var") \
                    and nxt[0] == "name":
                scope = nxt[1]
            continue
        if any(console for _, console in stack):
            continue
        if typ == "re":
            if _js_regex_hit(toks, k, vocab):
                hits.append(Hit(relpath, scope, "regex", f"/{val}/"))
            continue
        if typ != "str" or not val:
            continue
        cls = classify(val, vocab)
        if cls is None:
            continue
        kind = _js_kind(toks, k, stack[-1][0] if stack else None, cls)
        if kind:
            hits.append(Hit(relpath, scope, kind, val))
    return hits


_SCRIPT = re.compile(r"<script\b([^>]*)>(.*?)</script\s*>", re.I | re.S)
_JS_TYPES = {"", "text/javascript", "application/javascript", "module"}


def scan_html(source, relpath, vocab):
    """Inline <script> blocks only; markup ids and attributes are not code."""
    hits = []
    for m in _SCRIPT.finditer(source):
        attrs = m.group(1).lower()
        kind = re.search(r"type\s*=\s*['\"]([^'\"]*)['\"]", attrs)
        if "src=" in attrs.replace(" ", "") or (kind and kind.group(1).strip() not in _JS_TYPES):
            continue
        hits.extend(scan_js(m.group(2), relpath, vocab))
    return hits


# ---------------------------------------------------------------------------
# Scope and the allowlist
# ---------------------------------------------------------------------------

_NOT_SHIPPING_DIRS = {"tests", "test", "__pycache__", "node_modules"}


def in_scope(relpath):
    parts = relpath.replace("\\", "/").split("/")
    low = [p.lower() for p in parts]
    name = low[-1]
    if any(d.startswith("backup") for d in low[:-1]) or ".bak" in name or ".orig" in name:
        return False
    if len(parts) == 1:
        return name.endswith(".html") or (
            name.endswith(".py") and name != "conftest.py" and not name.startswith("test_"))
    if low[0] not in ("server", "js") or _NOT_SHIPPING_DIRS & set(low[:-1]):
        return False
    if low[:2] == ["server", "engine"] or low[:3] == ["server", "engine_rebuild", "capabilities"]:
        return False
    return name.endswith((".py", ".js", ".html"))


def _key(e):
    return Hit(e["file"], e["scope"], e["kind"], e["text"])


def _show(h):
    return f"{h.file} [{h.scope}] {h.kind} {h.text!r}"


def compare(hits, entries):
    found = Counter(hits)
    allowed = {_key(e): e["count"] for e in entries}
    problems = []
    for h, n in sorted(found.items()):
        if h not in allowed:
            problems.append(f"NEW NAME CHECK: {_show(h)} (x{n}) -- {FIX_HINT}")
        elif n > allowed[h]:
            problems.append(f"MORE COPIES: {_show(h)} appears {n} times, the allowlist "
                            f"allows {allowed[h]} -- {FIX_HINT}")
    for h, want in sorted(allowed.items()):
        n = found.get(h, 0)
        if n == 0:
            problems.append(f"STALE allowlist entry: {_show(h)} is no longer in the code -- "
                            f"remove it from tests/{ALLOWLIST.name} (the list only shrinks)")
        elif n < want:
            problems.append(f"STALE count: {_show(h)} appears {n} times, its entry says "
                            f"count {want} -- lower the count to {n} (the list only shrinks)")
    return problems


_FIELDS = ("file", "scope", "kind", "text", "count", "class", "slice", "reason")


def validate_entries(entries):
    problems, seen = [], set()
    for i, e in enumerate(entries):
        where = f"allowlist entry {i} ({e.get('file')} {e.get('text')!r})"
        missing = [f for f in _FIELDS if f not in e]
        if missing:
            problems.append(f"{where}: missing {missing}")
            continue
        if e["class"] not in CLASSES:
            problems.append(f"{where}: class {e['class']!r} is not one of {sorted(CLASSES)}")
        if e["slice"] not in SLICES:
            problems.append(f"{where}: slice {e['slice']!r} is not one of {sorted(SLICES)}")
        if e["class"] in ("capability", "default-model") and e["slice"] == "permanent":
            problems.append(f"{where}: a {e['class']} entry needs the slice that removes it")
        if not str(e["reason"]).strip():
            problems.append(f"{where}: needs a one-line reason")
        if not isinstance(e["count"], int) or e["count"] < 1:
            problems.append(f"{where}: count must be a whole number of 1 or more")
        if _key(e) in seen:
            problems.append(f"{where}: duplicate entry")
        seen.add(_key(e))
    return problems


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

FIXTURE_KEYS = [
    "default", "opus", "sonnet", "haiku", "gemini", "claude-",
    "claude-opus-5-5", "claude-3-haiku", "gemini-2.5-pro", "gpt-4o",
    "o1", "o3-mini", "o4-", "deepseek-r1", "deepseek-chat", "grok-4",
]


@pytest.fixture(scope="module")
def vocab():
    return derive_vocab(FIXTURE_KEYS)


def _py(src, vocab):
    hits, err = scan_python(src, "server/x.py", vocab)
    assert err is None, err
    return {(h.kind, h.text) for h in hits}, hits


def _js(src, vocab):
    return {(h.kind, h.text) for h in scan_js(src, "js/x.js", vocab)}


# ---------------------------------------------------------------------------
# The vocabulary is derived, never typed
# ---------------------------------------------------------------------------


def test_families_derive_from_manifest_keys(vocab):
    assert vocab.stems >= {"claude", "gemini", "gpt", "deepseek", "grok"}
    assert vocab.glued >= {"o1", "o3", "o4"}
    assert "claude-opus" in vocab.tiers


def test_negative_default_and_bare_tier_words_are_never_families(vocab):
    for word in ("default", "opus", "sonnet", "haiku", "o"):
        assert word not in vocab.stems and word not in vocab.glued


def test_a_new_family_in_the_manifest_is_learned_with_no_code(vocab):
    future = derive_vocab(FIXTURE_KEYS + ["mistral-large-3"])
    assert "mistral" in future.stems
    assert classify("mistral-large-3", future) == "id"
    assert classify("mistral-large-3", vocab) is None


def test_a_tier_word_piece_is_derived_from_the_manifest_not_typed(vocab):
    future = derive_vocab(FIXTURE_KEYS + ["mistral-large-3"])
    assert classify("large", future) == "piece"
    assert classify("large", vocab) is None


def test_negative_unversioned_key_alone_is_not_a_family():
    assert "gemini" not in derive_vocab(["gemini", "default"]).stems


def test_real_manifest_yields_every_family_we_serve():
    keys = json.loads(MANIFEST.read_text(encoding="utf-8"))["entries"].keys()
    v = derive_vocab(keys)
    assert v.stems >= {"claude", "gemini", "gpt", "deepseek", "grok"}
    assert v.glued >= {"o1", "o3", "o4"}


@pytest.mark.parametrize("text,want", [
    ("gemini-3", "id"), ("gpt-", "id"), ("o1", "id"), ("o4-mini", "id"),
    ("claude3", "id"), ("models/gemini-2.0", "id"), ("opus-4", "id"),
    ("GPT-5", "id"), ("gpt", "stem"), ("gemini", "stem"),
    ("gemini_3_pro", None), ("opus", "piece"), ("OPUS", "piece"), ("4.5", "piece"),
    ("4-5", "piece"), ("45", "piece"), ("3_7", "piece"), ("opuses", None), ("v4.5", None),
    ("4.5x", None), ("geminis", None),
    ("o10", None), ("pro1", None), ("hello", None), ("", None),
    ("deepseek-chat", "id"), ("claude-opus", "id"), ("gemini-{}", "id"),
    ("claude-code-toolbar", None), ("claude-default", None),
    ("gemini-controls-{}", None), ("deepseek-chatter", None),
    ("use gpt-4o here", None), ("<div>\n gemini-3 </div>", None), (" gpt-5 ", "id"),
    ("claude-code", None), ("sdk://claude-code", None), ("/api/claude-code/status", None),
])
def test_classify(text, want, vocab):
    assert classify(text, vocab) == want


def test_a_tier_word_belongs_to_its_own_family():
    v = derive_vocab(["claude-opus-5", "grok-code-fast-1"])
    assert classify("grok-code", v) == "id"
    assert classify("claude-code", v) is None
    assert classify("claude-opus", v) == "id"


# ---------------------------------------------------------------------------
# Python: each pattern kind is caught (one test per operand)
# ---------------------------------------------------------------------------

PY_CAUGHT = [
    ("substring", 'def f(model_id):\n    return "gemini-3" in model_id.lower()\n',
     ("substring", "gemini-3")),
    ("not-in", 'def f(mid):\n    return "o1-mini" not in mid\n', ("substring", "o1-mini")),
    ("equals", 'def f(model):\n    return model == "gpt-4o"\n', ("equals", "gpt-4o")),
    ("equals-reversed", 'def f(m):\n    return "gpt-4o" != m\n', ("equals", "gpt-4o")),
    ("startswith", 'def f(m):\n    return m.lower().startswith("gpt-5")\n',
     ("startswith", "gpt-5")),
    ("startswith-tuple", 'def f(m):\n    return m.startswith(("o1", "o3"))\n',
     ("startswith", "o3")),
    ("endswith", 'def f(m):\n    return m.endswith("claude-3")\n', ("endswith", "claude-3")),
    ("startswith-bound-name", 'P = "claude-"\ndef f(m):\n    return m.startswith(P)\n',
     ("startswith", "P")),
    ("bound-name-itself", 'P = "claude-"\n', ("assigned", "claude-")),
    ("membership-literal", 'def f(m):\n    return m in ("deepseek-reasoner", "deepseek-r1")\n',
     ("membership", "deepseek-r1")),
    ("tuple-bound", 'X: tuple[str, ...] = ("claude-opus-4", "claude-sonnet-4")\n',
     ("collection", "claude-sonnet-4")),
    ("list-bound", 'X = ["gpt-3.5", "claude-2"]\n', ("collection", "gpt-3.5")),
    ("frozenset-call", 'X = frozenset({"claude-opus-5"})\n', ("collection", "claude-opus-5")),
    ("tuple-call", 'X = tuple(["grok-4"])\n', ("collection", "grok-4")),
    ("dict-key", 'X = {"claude-opus-5": 1.6}\n', ("collection", "claude-opus-5")),
    ("dict-value", 'X = {Provider.A: "claude-haiku-4-5"}\n', ("collection", "claude-haiku-4-5")),
    ("nested", 'X = (("claude-", 1), ("gpt-", 2))\n', ("collection", "gpt-")),
    ("fstring", 'def f(m, v):\n    return m.startswith(f"gemini-{v}")\n',
     ("startswith", "gemini-{}")),
    ("concat", 'def f(m, v):\n    return ("gemini-" + v) in m\n', ("substring", "gemini-{}")),
    ("param-default", 'def f(model: str = "claude-sonnet-4-6"):\n    pass\n',
     ("default", "claude-sonnet-4-6")),
    ("kwonly-default", 'def f(*, model="gpt-4o"):\n    pass\n', ("default", "gpt-4o")),
    ("get-default", 'def f(d):\n    return d.get("model", "gemini-2.0-flash-exp")\n',
     ("default", "gemini-2.0-flash-exp")),
    ("or-default", 'def f(m):\n    x = m or "gpt-4o"\n', ("default", "gpt-4o")),
    ("keyword-model", 'def f():\n    g(model="gemini-2.0-flash-exp")\n',
     ("default", "gemini-2.0-flash-exp")),
    ("return", 'def f():\n    return "grok-4"\n', ("default", "grok-4")),
    ("ternary", 'def f(a):\n    x = "gpt-4o" if a else None\n', ("assigned", "gpt-4o")),
    ("subscript", 'def f(t):\n    return t["gpt-4o"]\n', ("membership", "gpt-4o")),
    ("match-case", 'def f(m):\n    match m:\n        case "gpt-4o":\n            pass\n',
     ("equals", "gpt-4o")),
    ("tier-version", 'def f(m):\n    return "opus-4" in m\n', ("substring", "opus-4")),
    ("bare-stem-vs-model", 'def f(model):\n    return "gpt" in model.lower()\n',
     ("substring", "gpt")),
    ("bare-stem-eq-model", 'def f(model):\n    return model == "gemini"\n', ("equals", "gemini")),
    ("set-literal-in", 'def f(m):\n    return m in {"gpt-4o", "gpt-5"}\n', ("membership", "gpt-5")),
    ("upper", 'def f(m):\n    return "GPT-5" in m.upper()\n', ("substring", "GPT-5")),
    ("re-match", 'import re\ndef f(m):\n    return re.match(r"^gpt-5", m)\n',
     ("regex", "^gpt-5")),
    ("re-compile-bare-stem", 'import re\nR = re.compile(r"^(gemini|grok)\\b")\n',
     ("regex", "^(gemini|grok)\\b")),
    ("split-tier-vs-model", 'def f(model):\n    return "opus" in model.lower() and "4.5" in model\n',
     ("substring", "opus")),
    ("split-version-vs-model", 'def f(model_lower):\n    return "opus" in model_lower and "4-5" in model_lower\n',
     ("substring", "4-5")),
]


@pytest.mark.parametrize("name,src,want", PY_CAUGHT, ids=[c[0] for c in PY_CAUGHT])
def test_python_pattern_is_caught(name, src, want, vocab):
    got, _ = _py(src, vocab)
    assert want in got, got


PY_CLEAN = [
    ("comment", 'def f(m):\n    # if "gemini-3" in m: use levels\n    return m\n'),
    ("docstring", 'def f(m):\n    """Returns True when "gemini-3" in model_id."""\n    return m\n'),
    ("module-docstring", '"""m.startswith("gpt-5") was the old way."""\n'),
    ("log", 'def f(m):\n    logger.info("gemini-3 in use for %s", m)\n'),
    ("log-fstring", 'def f(m):\n    log.warning(f"model {m} is not gemini-3")\n'),
    ("log-extra", 'def f(m):\n    logger.info("x", extra={"model": "gpt-4o"})\n'),
    ("print", 'def f(m):\n    print("claude-3 ok", m == m)\n'),
    ("raise", 'def f(m):\n    raise ValueError("gpt-4o is not supported here")\n'),
    ("plain-call-arg", 'def f(d):\n    return d.getElementById("claude-code-toolbar")\n'),
    ("bare-stem-vs-provider", 'def f(provider):\n    return "gemini" in provider\n'),
    ("bare-stem-in-collection", 'X = ("gemini", "grok")\n'),
    ("bare-tier-word", 'def f(m):\n    return "opus" in m\n'),
    ("version-vs-not-a-model", 'def f(api_version):\n    return api_version == "1.0" or "4.5" in api_version\n'),
    ("pieces-in-a-collection", 'TIERS = ("opus", "sonnet", "4.5")\n'),
    ("not-an-id", 'def f(m):\n    return m == "gemini_3_pro" or "hello" in m\n'),
    ("keyword-not-model", 'def f():\n    g(label="gpt-4o")\n'),
    ("re-sub-display", 'import re\ndef f(m):\n    return re.sub(r"claude-", "", m)\n'),
    ("re-match-not-a-model", 'import re\ndef f(m):\n    return re.match(r"^v\\d+", m)\n'),
]


@pytest.mark.parametrize("name,src", PY_CLEAN, ids=[c[0] for c in PY_CLEAN])
def test_negative_python_non_decision_is_not_a_hit(name, src, vocab):
    got, _ = _py(src, vocab)
    assert got == set(), got


def test_python_scope_names_the_enclosing_def_and_bound_name(vocab):
    src = ('class K:\n    def pick(self, m):\n        return "gpt-5" in m\n'
           'TABLE = {"gpt-4o": 1}\n')
    _, hits = _py(src, vocab)
    scopes = {(h.scope, h.text) for h in hits}
    assert ("K.pick", "gpt-5") in scopes
    assert ("<module>:TABLE", "gpt-4o") in scopes


def test_python_membership_literal_is_not_double_counted(vocab):
    _, hits = _py('def f(m):\n    return m in ("gpt-4o",)\n', vocab)
    assert [h.kind for h in hits] == ["membership"]


def test_unparseable_python_is_reported_not_skipped(vocab):
    hits, err = scan_python("def f(:\n", "server/broken.py", vocab)
    assert hits == [] and err and "server/broken.py" in err


# ---------------------------------------------------------------------------
# JavaScript: each pattern kind is caught
# ---------------------------------------------------------------------------

JS_CAUGHT = [
    ("includes", "const g = modelLower.includes('gemini-3');", ("substring", "gemini-3")),
    ("optional-chain", "const g = m?.includes('gpt-5');", ("substring", "gpt-5")),
    ("indexOf", "if (m.indexOf(\"grok-3\") >= 0) {}", ("substring", "grok-3")),
    ("startsWith", "if (m.startsWith('gpt-5')) {}", ("startswith", "gpt-5")),
    ("endsWith", "if (m.endsWith('o1')) {}", ("endswith", "o1")),
    ("strict-equals", "if (m === 'gpt-4o') {}", ("equals", "gpt-4o")),
    ("equals-left", "if ('gpt-4o' !== m) {}", ("equals", "gpt-4o")),
    ("case", "switch (m) { case 'gpt-4o': break; }", ("equals", "gpt-4o")),
    ("set-has", "if (S.has('claude-opus-5')) {}", ("membership", "claude-opus-5")),
    ("array", "const L = ['gpt-4o', 'gpt-5'];", ("collection", "gpt-5")),
    ("new-set", "const S = new Set(['claude-3']);", ("collection", "claude-3")),
    ("object-key", "const T = { 'gpt-4o': 1, x: 2 };", ("collection", "gpt-4o")),
    ("object-value", "const T = { model: 'gpt-4o' };", ("collection", "gpt-4o")),
    ("or-default", "const m = sel?.value || 'claude-haiku-4-5';", ("default", "claude-haiku-4-5")),
    ("nullish-default", "const m = sel ?? 'claude-haiku-4-5';", ("default", "claude-haiku-4-5")),
    ("assign", "let m = 'gpt-4o';", ("default", "gpt-4o")),
    ("param-default", "function f(model = 'gpt-4o') {}", ("default", "gpt-4o")),
    ("return", "function f() { return 'grok-4'; }", ("default", "grok-4")),
    ("ternary", "const m = a ? 'gpt-4o' : 'gpt-5';", ("default", "gpt-5")),
    ("template", "if (m.startsWith(`gemini-${v}`)) {}", ("startswith", "gemini-{}")),
    ("template-interp-inner", "const s = `x ${m.includes('gpt-5') ? 1 : 2}`;",
     ("substring", "gpt-5")),
    ("regex-test", "if (/^gpt-5/i.test(model)) {}", ("regex", "/^gpt-5/")),
    ("regex-match", "if (model.match(/claude-3/)) {}", ("regex", "/claude-3/")),
    ("bare-stem-vs-model", "if (modelName.includes('gpt')) {}", ("substring", "gpt")),
    ("bare-stem-vs-model-chain", "const a = cfg.modelString.toLowerCase().includes('grok');",
     ("substring", "grok")),
    ("bare-stem-eq-model-right", "if ('gemini' === agent.modelId) {}", ("equals", "gemini")),
    ("after-url-string", "const u = 'https://x.y//z'; if (m === 'gpt-4o') {}",
     ("equals", "gpt-4o")),
    ("after-regex-with-quote", "const r = /'/g; if (m === 'gpt-4o') {}", ("equals", "gpt-4o")),
    ("after-division", "const h = a / 2; if (m === 'gpt-4o') {}", ("equals", "gpt-4o")),
    ("split-tier-vs-model",
     "const o = modelLower.includes('opus') && (modelLower.includes('4.5') || modelLower.includes('45'));",
     ("substring", "opus")),
    ("split-version-vs-model", "const o = modelLower.includes('opus') && modelLower.includes('4-5');",
     ("substring", "4-5")),
    ("split-version-eq-model", "if (agent.modelVersion === '4.5') {}", ("equals", "4.5")),
]


@pytest.mark.parametrize("name,src,want", JS_CAUGHT, ids=[c[0] for c in JS_CAUGHT])
def test_js_pattern_is_caught(name, src, want, vocab):
    got = _js(src, vocab)
    assert want in got, got


JS_CLEAN = [
    ("line-comment", "// if (m.includes('gemini-3')) {}\nconst a = 1;"),
    ("block-comment", "/* m === 'gpt-4o' */ const a = 1;"),
    ("jsdoc", "/**\n * modelLower.includes('gemini-3')\n */\nfunction f() {}"),
    ("console", "console.log('gemini-3 in use', m === m);"),
    ("console-default", "console.warn('x', a || 'gpt-4o');"),
    ("element-id", "document.getElementById('claude-code-toolbar');"),
    ("template-id", "const id = `gemini-controls-${ctx}`;"),
    ("bare-stem-vs-provider", "if (provider.includes('gemini')) {}"),
    ("bare-stem-in-array", "const P = ['gemini', 'grok'];"),
    ("not-an-id", "const T = { id: 'gemini_3_1_pro' }; if (x === 'opus') {}"),
    ("replace-display", "const s = m.replace('claude-', '');"),
    ("regex-provider-replace", "const s = m.replace(/claude-/, '');"),
    ("string-in-comment-url", "const u = 'a'; // see https://x/gpt-4o === m"),
    ("bare-stem-eq-provider-near-model",
     "const isA = modelLower.length > 0;\nif (provider === 'deepseek') { x = modelLower; }"),
    ("bare-stem-includes-provider-near-model",
     "const m = modelLower; if (provider.includes('grok')) {}"),
    ("pieces-vs-not-a-model", "if (apiVersion === '1.0' || tier.includes('opus')) {}"),
    ("pieces-in-an-array", "const T = ['opus', 'sonnet', '4.5'];"),
    ("piece-as-a-default", "const v = cfg.modelVersion || '4.5';"),
]


@pytest.mark.parametrize("name,src", JS_CLEAN, ids=[c[0] for c in JS_CLEAN])
def test_negative_js_non_decision_is_not_a_hit(name, src, vocab):
    assert _js(src, vocab) == set()


def test_js_scope_is_the_top_level_declaration(vocab):
    src = "function pick(m) {\n  return m === 'gpt-4o';\n}\nconst L = ['gpt-5'];\n"
    scopes = {(h.scope, h.text) for h in scan_js(src, "js/x.js", vocab)}
    assert scopes == {("pick", "gpt-4o"), ("L", "gpt-5")}


def test_html_inline_script_is_scanned_and_markup_is_not(vocab):
    src = ('<div id="claude-code-toolbar"></div>\n'
           '<script src="x.js"></script>\n'
           '<script>\n  if (m.includes("gemini-3")) {}\n</script>\n')
    got = {(h.kind, h.text) for h in scan_html(src, "index.html", vocab)}
    assert got == {("substring", "gemini-3")}


# ---------------------------------------------------------------------------
# Scan scope
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("path,want", [
    ("server/routes/external_ai.py", True),
    ("server/engine_rebuild/google_stream.py", True),
    ("server.py", True),
    ("rag_engine.py", True),
    ("js/components/cortex-panel.js", True),
    ("index.html", True),
    ("server/engine/stream.py", False),
    ("server/engine_rebuild/capabilities/resolver.py", False),
    ("server/engine_rebuild/capabilities/adapters/google.py", False),
    ("server/BACKUP-2026-01-01/x.py", False),
    ("js/old/backup-x/y.js", False),
    ("server/x.bak.py", False),
    ("server/x.orig.py", False),
    ("tests/test_x.py", False),
    ("tools/cc-relay/relay.py", False),
    ("verification/x.py", False),
    ("conftest.py", False),
    ("server/engine_rebuild/x.txt", False),
])
def test_scan_scope(path, want):
    assert in_scope(path) is want


# ---------------------------------------------------------------------------
# The allowlist logic
# ---------------------------------------------------------------------------

H1 = Hit("server/a.py", "f", "substring", "gemini-3")


def _entry(hit=H1, count=1, **kw):
    e = {"file": hit.file, "scope": hit.scope, "kind": hit.kind, "text": hit.text,
         "count": count, "class": "capability", "slice": "C", "reason": "r"}
    e.update(kw)
    return e


def test_an_allowed_hit_passes():
    assert compare([H1], [_entry()]) == []


def test_negative_an_unlisted_hit_fails_naming_file_text_and_the_fix():
    problems = compare([H1], [])
    assert len(problems) == 1
    p = problems[0]
    assert "server/a.py" in p and "gemini-3" in p and "resolved capability profile" in p


def test_negative_a_stale_entry_fails():
    problems = compare([], [_entry()])
    assert len(problems) == 1 and "stale" in problems[0].lower()


def test_negative_more_copies_than_the_count_fail():
    problems = compare([H1, H1], [_entry(count=1)])
    assert len(problems) == 1 and "2" in problems[0]


def test_negative_fewer_copies_than_the_count_fail_so_the_list_shrinks():
    problems = compare([H1], [_entry(count=2)])
    assert len(problems) == 1 and "count" in problems[0]


def test_negative_an_entry_needs_a_known_class_slice_and_reason():
    assert validate_entries([_entry()]) == []
    assert validate_entries([_entry(**{"class": "whatever"})])
    assert validate_entries([_entry(slice="Z")])
    assert validate_entries([_entry(reason="  ")])
    assert validate_entries([_entry(count=0)])


def test_negative_capability_and_default_model_entries_cannot_be_permanent():
    assert validate_entries([_entry(slice="permanent")])
    assert validate_entries([_entry(slice="permanent", **{"class": "default-model"})])
    assert validate_entries([_entry(slice="permanent", **{"class": "names-a-model"})]) == []


def test_negative_a_duplicate_entry_fails():
    assert validate_entries([_entry(), _entry()])


# ---------------------------------------------------------------------------
# The real tree
# ---------------------------------------------------------------------------


def shipping_files(root):
    """Every in-scope file: the root's own files, then server/ and js/ (the
    only folders in_scope admits, so nothing else is walked)."""
    out = []
    candidates = [p for p in root.iterdir() if p.is_file()]
    for top in ("server", "js"):
        if (root / top).is_dir():
            candidates.extend(p for p in (root / top).rglob("*") if p.is_file())
    for p in candidates:
        rel = p.relative_to(root).as_posix()
        if in_scope(rel):
            out.append((rel, p))
    return sorted(out)


def scan_tree(root, vocab):
    hits, errors = [], []
    for rel, path in shipping_files(root):
        src = path.read_text(encoding="utf-8-sig", errors="replace")
        if rel.endswith(".py"):
            got, err = scan_python(src, rel, vocab)
            if err:
                errors.append(err)
            hits.extend(got)
        elif rel.endswith(".js"):
            hits.extend(scan_js(src, rel, vocab))
        else:
            hits.extend(scan_html(src, rel, vocab))
    return hits, errors


def test_scan_tree_walks_only_shipping_files_and_reads_a_bom(tmp_path, vocab):
    files = {
        "server/a.py": '﻿def f(m):\n    return "gpt-5" in m\n',
        "server/engine/b.py": 'def f(m):\n    return "gpt-5" in m\n',
        "tests/test_c.py": 'def f(m):\n    return "gpt-5" in m\n',
        "docs/d.js": "if (m === 'gpt-4o') {}",
        "js/e.js": "if (m === 'gpt-4o') {}",
        "index.html": "<script>if (m === 'grok-4') {}</script>",
        "server/broken.py": "def f(:\n",
    }
    for rel, text in files.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text(text, encoding="utf-8")
    hits, errors = scan_tree(tmp_path, vocab)
    assert {(h.file, h.text) for h in hits} == {
        ("server/a.py", "gpt-5"), ("js/e.js", "gpt-4o"), ("index.html", "grok-4")}
    assert len(errors) == 1 and "server/broken.py" in errors[0]


def test_no_shipping_code_decides_by_a_model_name():
    keys = json.loads(MANIFEST.read_text(encoding="utf-8"))["entries"].keys()
    v = derive_vocab(keys)
    started = time.perf_counter()
    hits, errors = scan_tree(ROOT, v)
    elapsed = time.perf_counter() - started
    entries = json.loads(ALLOWLIST.read_text(encoding="utf-8"))["entries"]
    problems = errors + validate_entries(entries) + compare(hits, entries)
    print(f"anymodel scan: {len(hits)} hits, {len(entries)} allowlist entries, "
          f"{elapsed:.2f}s")
    assert not problems, "\n".join(problems)
