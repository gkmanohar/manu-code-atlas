"""JavaScript / TypeScript analyzer using Tree-sitter grammars (syntax extraction only).

Cross-file resolution (module specifiers, tsconfig paths, export chains) happens in resolve.py.
"""
from __future__ import annotations

import hashlib
import re
from functools import lru_cache

from tree_sitter import Language, Node, Parser

from .model import CallSite, Diagnostic, FileAnalysis, ImportStmt, SymbolDef


@lru_cache(maxsize=None)
def _language(kind: str) -> Language:
    if kind == "javascript":
        import tree_sitter_javascript as m
        return Language(m.language())
    import tree_sitter_typescript as m
    return Language(m.language_tsx() if kind == "tsx" else m.language_typescript())


def grammar_for(path: str) -> str:
    low = path.lower()
    if low.endswith(".tsx"):
        return "tsx"
    if low.endswith((".ts", ".mts", ".cts")):
        return "typescript"
    return "javascript"  # the JS grammar includes JSX


BRANCH_TYPES = {"if_statement", "for_statement", "for_in_statement", "while_statement", "do_statement",
                "catch_clause", "ternary_expression", "conditional_expression"}
NEST_TYPES = {"if_statement", "for_statement", "for_in_statement", "while_statement", "do_statement",
              "try_statement", "switch_statement"}
FUNC_TYPES = {"function_declaration", "generator_function_declaration", "function_expression", "function",
              "arrow_function", "method_definition", "generator_function"}


def _t(node: Node | None, src: bytes) -> str:
    return src[node.start_byte:node.end_byte].decode("utf-8", "replace") if node is not None else ""


def _strip_quotes(s: str) -> str:
    return s[1:-1] if len(s) >= 2 and s[0] in "'\"`" and s[-1] == s[0] else s


def complexity(node: Node, src: bytes) -> int:
    """McCabe-style: 1 + if/loops/catch/ternary + non-default switch cases + && || ?? operands."""
    total = 1
    stack = list(node.children)
    while stack:
        n = stack.pop()
        if n.type in FUNC_TYPES or n.type in ("class_declaration", "class"):
            continue
        if n.type in BRANCH_TYPES:
            total += 1
        elif n.type == "switch_case":
            total += 1
        elif n.type == "binary_expression":
            op = n.child_by_field_name("operator")
            if op is not None and _t(op, src) in ("&&", "||", "??"):
                total += 1
        stack.extend(n.children)
    return total


def nesting(node: Node) -> int:
    best = 0

    def walk(n, d):
        nonlocal best
        for c in n.children:
            if c.type in FUNC_TYPES or c.type in ("class_declaration", "class"):
                continue
            nd = d + 1 if c.type in NEST_TYPES else d
            best = max(best, nd)
            walk(c, nd)
    walk(node, 0)
    return best


def _contains_jsx(node: Node) -> bool:
    stack = [node]
    while stack:
        n = stack.pop()
        if n.type in ("jsx_element", "jsx_self_closing_element", "jsx_fragment"):
            return True
        if n is not node and n.type in FUNC_TYPES:
            continue
        stack.extend(n.children)
    return False


def _norm_hash(text: str) -> str:
    return hashlib.sha1(re.sub(r"\s+", " ", text).strip().encode()).hexdigest()


def dotted(node: Node | None, src: bytes) -> str:
    if node is None:
        return ""
    if node.type in ("identifier", "property_identifier", "type_identifier", "shorthand_property_identifier"):
        return _t(node, src)
    if node.type == "this":
        return "this"
    if node.type == "super":
        return "super"
    if node.type == "member_expression":
        obj = dotted(node.child_by_field_name("object"), src)
        prop = node.child_by_field_name("property")
        if obj and prop is not None and prop.type in ("property_identifier", "private_property_identifier"):
            return f"{obj}.{_t(prop, src)}"
        return ""
    if node.type == "nested_type_identifier":
        return _t(node, src)
    if node.type in ("generic_type",):
        return dotted(node.child_by_field_name("name") or (node.children[0] if node.children else None), src)
    if node.type == "parenthesized_expression" and node.named_child_count == 1:
        return dotted(node.named_children[0], src)
    return ""


class _Walker:
    def __init__(self, fa: FileAnalysis, src: bytes, lines: list[str]):
        self.fa, self.src, self.lines = fa, src, lines
        self.scope: list[tuple[str, str]] = []
        self.names: set[str] = set()
        self.attrs: set[str] = set()

    def text_line(self, line: int) -> str:
        t = self.lines[line - 1].strip()[:240] if 0 < line <= len(self.lines) else ""
        self.fa.line_texts[line] = t
        return t

    def cur(self) -> str:
        return self.scope[-1][1] if self.scope else "<module>"

    def qual(self, name: str) -> str:
        return f"{self.cur()}.{name}" if self.scope else name

    def add_symbol(self, kind, name, node: Node, decl: Node | None = None, **kw) -> SymbolDef:
        decl = decl or node
        q = self.qual(name)
        s = SymbolDef(kind=kind, name=name, qualname=q, line=decl.start_point[0] + 1, end_line=decl.end_point[0] + 1,
                      col=decl.start_point[1], end_col=decl.end_point[1],
                      parent=self.cur() if self.scope else None, body_hash=_norm_hash(_t(node, self.src)), **kw)
        self.text_line(s.line)
        self.fa.symbols.append(s)
        return s

    # ---- walk
    def walk(self, node: Node, exported: bool = False, default: bool = False):
        t = node.type
        handler = getattr(self, "on_" + t, None)
        if handler is not None:
            if handler(node, exported, default) is not False:
                return
        for c in node.children:
            self.walk(c)

    def on_ERROR(self, node, *_):
        ln = node.start_point[0] + 1
        self.fa.diagnostics.append(Diagnostic("error", ln, "syntax error (Tree-sitter ERROR node); constructs inside are skipped", "syntax-error"))
        self.fa.parse_status = "partial"
        return True

    def on_comment(self, node, *_):
        return True

    # imports / exports
    def on_import_statement(self, node, *_):
        src_node = node.child_by_field_name("source")
        spec = _strip_quotes(_t(src_node, self.src))
        names: list[list[str]] = []
        type_only = _t(node, self.src).startswith("import type")
        for c in node.children:
            if c.type == "import_clause":
                for cc in c.children:
                    if cc.type == "identifier":
                        names.append(["default", _t(cc, self.src)])
                    elif cc.type == "namespace_import":
                        ids = [x for x in cc.children if x.type == "identifier"]
                        if ids:
                            names.append(["*", _t(ids[0], self.src)])
                    elif cc.type == "named_imports":
                        for spec_n in cc.children:
                            if spec_n.type == "import_specifier":
                                nm = spec_n.child_by_field_name("name"); al = spec_n.child_by_field_name("alias")
                                names.append([_t(nm, self.src), _t(al, self.src) if al else _t(nm, self.src)])
        ln = node.start_point[0] + 1
        self.fa.imports.append(ImportStmt(module=spec, names=names, line=ln, col=node.start_point[1], kind="esm",
                                          is_type_only=type_only, text=self.text_line(ln)))
        return True

    def on_export_statement(self, node, *_):
        ln = node.start_point[0] + 1
        src_node = node.child_by_field_name("source")
        decl = node.child_by_field_name("declaration")
        is_default = any(c.type == "default" for c in node.children)
        if src_node is not None:  # re-export
            spec = _strip_quotes(_t(src_node, self.src))
            clause = next((c for c in node.children if c.type == "export_clause"), None)
            if clause is None:
                ns = next((c for c in node.children if c.type == "namespace_export"), None)
                if ns is not None:
                    ids = [x for x in ns.children if x.type in ("identifier", "string")]
                    alias = _t(ids[0], self.src) if ids else "*"
                    self.fa.imports.append(ImportStmt(module=spec, names=[["*", alias]], line=ln, kind="reexport", text=self.text_line(ln)))
                    self.fa.exports.append([alias, f"*{spec}"])
                else:
                    self.fa.imports.append(ImportStmt(module=spec, names=[["*", "*"]], line=ln, kind="reexport_all", text=self.text_line(ln)))
            else:
                names = []
                for s in clause.children:
                    if s.type == "export_specifier":
                        nm = s.child_by_field_name("name"); al = s.child_by_field_name("alias")
                        names.append([_t(nm, self.src), _t(al, self.src) if al else _t(nm, self.src)])
                self.fa.imports.append(ImportStmt(module=spec, names=names, line=ln, kind="reexport", text=self.text_line(ln)))
                for orig, alias in names:
                    self.fa.exports.append([alias, f"@reexport:{spec}:{orig}"])
            return True
        if decl is not None:
            before = len(self.fa.symbols)
            self.walk(decl, exported=True, default=is_default)
            for s in self.fa.symbols[before:]:
                if s.parent is None:
                    s.exported = True
                    s.is_default_export = is_default
                    self.fa.exports.append(["default" if is_default else s.name, s.name])
            return True
        clause = next((c for c in node.children if c.type == "export_clause"), None)
        if clause is not None:
            for s in clause.children:
                if s.type == "export_specifier":
                    nm = s.child_by_field_name("name"); al = s.child_by_field_name("alias")
                    local = _t(nm, self.src)
                    self.fa.exports.append([_t(al, self.src) if al else local, local])
            return True
        if is_default:
            val = node.child_by_field_name("value") or (node.named_children[-1] if node.named_children else None)
            if val is not None and val.type == "identifier":
                self.fa.exports.append(["default", _t(val, self.src)])
            elif val is not None:
                before = len(self.fa.symbols)
                if val.type in ("arrow_function", "function_expression", "function"):
                    self._function("default", val, val, kind_hint=None)
                    self.fa.symbols[-1].exported = True; self.fa.symbols[-1].is_default_export = True
                    self.fa.exports.append(["default", "default"])
                elif val.type == "class":
                    self.on_class_declaration(val, True, True, name_override="default")
                    self.fa.exports.append(["default", "default"])
                else:
                    self.walk(val)
                for s in self.fa.symbols[before:]:
                    if s.parent is None:
                        s.exported = True
            return True
        return False

    # definitions
    def _function(self, name, node, decl, kind_hint=None):
        kind = kind_hint or ("method" if self.scope and self.scope[-1][0] in ("class", "interface") else "function")
        body = node.child_by_field_name("body") or node
        if kind == "function" and name[:1].isupper() and _contains_jsx(body):
            kind = "component"
        params = node.child_by_field_name("parameters")
        pcount = sum(1 for c in params.named_children if c.type != "comment") if params is not None else (
            1 if node.child_by_field_name("parameter") is not None else 0)
        s = self.add_symbol(kind, name, node, decl)
        s.metrics = {"complexity": complexity(body, self.src), "nesting": nesting(body), "params": pcount,
                     "length": s.end_line - s.line + 1}
        if _t(node, self.src).lstrip().startswith("async"):
            s.meta["async"] = True
        self.scope.append((kind, s.qualname))
        for c in node.children:
            self.walk(c)
        self.scope.pop()
        return s

    def on_function_declaration(self, node, *_):
        name = _t(node.child_by_field_name("name"), self.src) or "<anonymous>"
        self._function(name, node, node)
        return True

    on_generator_function_declaration = on_function_declaration

    def on_method_definition(self, node, *_):
        name = _t(node.child_by_field_name("name"), self.src)
        self._function(name, node, node, kind_hint="method")
        return True

    def on_class_declaration(self, node, exported=False, default=False, name_override=None):
        name = name_override or _t(node.child_by_field_name("name"), self.src) or "<anonymous>"
        bases, impls = [], []
        for c in node.children:
            if c.type == "class_heritage":
                for h in c.children:
                    if h.type == "extends_clause":
                        v = h.child_by_field_name("value") or (h.named_children[0] if h.named_children else None)
                        bases.append(dotted(v, self.src) or _t(v, self.src)[:80])
                    elif h.type == "implements_clause":
                        impls += [dotted(x, self.src) or _t(x, self.src) for x in h.named_children]
                    elif h.type not in ("extends", ","):  # JS grammar: class_heritage -> expression
                        if h.is_named:
                            bases.append(dotted(h, self.src) or _t(h, self.src)[:80])
        for ref in bases + impls:
            if ref:
                self.names.add(ref.split(".")[0].split("<")[0])
        s = self.add_symbol("class", name, node, node, bases=bases, implements=impls)
        body = node.child_by_field_name("body")
        s.metrics = {"length": s.end_line - s.line + 1,
                     "methods": sum(1 for c in body.named_children if c.type == "method_definition") if body else 0}
        if any(b.split(".")[-1] in ("Component", "PureComponent") for b in bases):
            s.kind = "component"
        self.scope.append(("class", s.qualname))
        if body is not None:
            for c in body.children:
                self.walk(c)
        self.scope.pop()
        return True

    on_abstract_class_declaration = on_class_declaration

    def on_interface_declaration(self, node, *_):
        name = _t(node.child_by_field_name("name"), self.src)
        ext = []
        for c in node.children:
            if c.type == "extends_type_clause":
                ext += [dotted(x, self.src) or _t(x, self.src) for x in c.named_children]
        for ref in ext:
            if ref:
                self.names.add(ref.split(".")[0].split("<")[0])
        s = self.add_symbol("interface", name, node, node, implements=ext)
        s.metrics = {"length": s.end_line - s.line + 1}
        return True

    def on_type_alias_declaration(self, node, *_):
        self.add_symbol("type", _t(node.child_by_field_name("name"), self.src), node)
        return True

    def on_enum_declaration(self, node, *_):
        self.add_symbol("enum", _t(node.child_by_field_name("name"), self.src), node)
        return True

    def on_variable_declarator(self, node, *_):
        name_node = node.child_by_field_name("name")
        value = node.child_by_field_name("value")
        if name_node is not None and name_node.type == "identifier" and value is not None:
            name = _t(name_node, self.src)
            if value.type in ("arrow_function", "function_expression", "function", "generator_function"):
                self._function(name, value, node.parent if node.parent is not None else node)
                return True
            if value.type == "class":
                self.on_class_declaration(value, name_override=name)
                return True
            # require('x')
            if value.type == "call_expression" and _t(value.child_by_field_name("function"), self.src) == "require":
                self._require(value, [["default", name]])
                return True
            if not self.scope:
                self.add_symbol("variable", name, node)
        elif name_node is not None and name_node.type == "object_pattern" and value is not None \
                and value.type == "call_expression" and _t(value.child_by_field_name("function"), self.src) == "require":
            names = []
            for p in name_node.named_children:
                if p.type == "shorthand_property_identifier_pattern":
                    names.append([_t(p, self.src), _t(p, self.src)])
                elif p.type == "pair_pattern":
                    names.append([_t(p.child_by_field_name("key"), self.src), _t(p.child_by_field_name("value"), self.src)])
            self._require(value, names)
            return True
        return False

    def _require(self, call: Node, names):
        args = call.child_by_field_name("arguments")
        ln = call.start_point[0] + 1
        arg = args.named_children[0] if args is not None and args.named_children else None
        if arg is not None and arg.type == "string":
            self.fa.imports.append(ImportStmt(module=_strip_quotes(_t(arg, self.src)), names=names, line=ln,
                                              kind="require", text=self.text_line(ln)))
        else:
            self.fa.diagnostics.append(Diagnostic("limitation", ln, "require() with a non-literal argument; target unresolved", "dynamic-import"))

    # calls & names
    def on_call_expression(self, node, *_):
        fn = node.child_by_field_name("function")
        ln = node.start_point[0] + 1
        if fn is not None and fn.type == "import":
            args = node.child_by_field_name("arguments")
            arg = args.named_children[0] if args is not None and args.named_children else None
            if arg is not None and arg.type == "string":
                self.fa.imports.append(ImportStmt(module=_strip_quotes(_t(arg, self.src)), names=[], line=ln,
                                                  kind="dynamic", text=self.text_line(ln)))
            else:
                self.fa.diagnostics.append(Diagnostic("limitation", ln, "import() with a non-literal specifier; target unresolved", "dynamic-import"))
        else:
            callee = dotted(fn, self.src) or "<expr>"
            if callee == "require":
                self._require(node, [])
            else:
                self.fa.calls.append(CallSite(caller=self.cur(), callee=callee, line=ln, col=node.start_point[1],
                                              text=self.text_line(ln)))
                if callee == "eval" or callee.endswith(".eval"):
                    self.fa.diagnostics.append(Diagnostic("limitation", ln, "eval() executes code built at runtime", "eval"))
        return False  # keep walking children (nested calls, callbacks)

    def on_new_expression(self, node, *_):
        ctor = node.child_by_field_name("constructor")
        callee = dotted(ctor, self.src)
        if callee:
            ln = node.start_point[0] + 1
            self.fa.calls.append(CallSite(caller=self.cur(), callee=callee, line=ln, col=node.start_point[1], text=self.text_line(ln)))
        return False

    def on_identifier(self, node, *_):
        self.names.add(_t(node, self.src)); return True

    def on_type_identifier(self, node, *_):
        self.names.add(_t(node, self.src)); return True

    def on_property_identifier(self, node, *_):
        self.attrs.add(_t(node, self.src)); return True

    def on_shorthand_property_identifier(self, node, *_):
        self.names.add(_t(node, self.src)); return True

    def on_jsx_opening_element(self, node, *_):
        name = node.child_by_field_name("name")
        if name is not None:
            tag = _t(name, self.src)
            if tag[:1].isupper():
                ln = node.start_point[0] + 1
                self.names.add(tag.split(".")[0])
                self.fa.calls.append(CallSite(caller=self.cur(), callee=tag, line=ln, col=node.start_point[1], text=self.text_line(ln)))
        return False

    on_jsx_self_closing_element = on_jsx_opening_element


def analyze(path: str, text: str) -> FileAnalysis:
    lang = "typescript" if grammar_for(path) in ("typescript", "tsx") else "javascript"
    fa = FileAnalysis(path=path, language=lang)
    src = text.encode("utf-8")
    lines = text.splitlines()
    fa.loc = len(lines)
    parser = Parser(_language(grammar_for(path)))
    tree = parser.parse(src)
    root = tree.root_node
    # SLOC: lines covered by non-comment tokens
    covered = set()
    stack = [root]
    while stack:
        n = stack.pop()
        if n.type == "comment":
            continue
        if n.child_count == 0:
            for ln in range(n.start_point[0], n.end_point[0] + 1):
                covered.add(ln)
        else:
            stack.extend(n.children)
    fa.sloc = len(covered)
    w = _Walker(fa, src, lines)
    try:
        w.walk(root)
    except RecursionError:
        fa.parse_status = "partial"
        fa.diagnostics.append(Diagnostic("error", 0, "nesting too deep for the analyzer; extraction is partial", "recursion"))
    if root.has_error and fa.parse_status == "parsed":
        fa.parse_status = "partial"
        fa.diagnostics.append(Diagnostic("error", 0, "file contains syntax errors (missing tokens); extraction may be partial", "syntax-error"))
    fa.names_used = sorted(w.names)
    fa.attrs_used = sorted(w.attrs)
    return fa
