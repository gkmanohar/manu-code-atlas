"""Python analyzer based on the standard library `ast` module (no code execution).

Per-file extraction only. Cross-file resolution happens in resolve.py.
"""
from __future__ import annotations

import ast
import hashlib
import io
import tokenize

from .model import CallSite, Diagnostic, FileAnalysis, ImportStmt, SymbolDef

BRANCH_NODES = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.IfExp, ast.ExceptHandler, ast.Assert)
NEST_NODES = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith, ast.Try, ast.Match) \
    if hasattr(ast, "Match") else (ast.If, ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith, ast.Try)
try:
    NEST_NODES = NEST_NODES + (ast.TryStar,)  # type: ignore[attr-defined]
except AttributeError:
    pass

DJANGO_URL_FUNCS = {"path", "re_path", "url"}
DJANGO_REL_FIELDS = {"ForeignKey": "many-to-one", "OneToOneField": "one-to-one", "ManyToManyField": "many-to-many"}


def dotted(node: ast.AST) -> str:
    """Render Name/Attribute chains as 'a.b.c'. Calls like super() become 'super()'."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = dotted(node.value)
        return f"{base}.{node.attr}" if base else ""
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "super":
        return "super()"
    if isinstance(node, ast.Subscript):
        return dotted(node.value)
    return ""


def mccabe(fn: ast.AST) -> int:
    """McCabe cyclomatic complexity: 1 + decision points.

    Decision points: if/elif, for, async for, while, conditional expression, except handler,
    assert, each extra operand in a boolean operation, each comprehension `if`, each match case.
    Nested function bodies are excluded (they are measured on their own).
    """
    total = 1
    stack = list(ast.iter_child_nodes(fn))
    while stack:
        n = stack.pop()
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
            continue
        if isinstance(n, BRANCH_NODES):
            total += 1
        elif isinstance(n, ast.BoolOp):
            total += len(n.values) - 1
        elif isinstance(n, ast.comprehension):
            total += len(n.ifs) + 1
        elif hasattr(ast, "match_case") and isinstance(n, ast.match_case):
            total += 1
        stack.extend(ast.iter_child_nodes(n))
    return total


def nesting(fn: ast.AST) -> int:
    best = 0

    def walk(n, depth):
        nonlocal best
        for c in ast.iter_child_nodes(n):
            if isinstance(c, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
                continue
            d = depth + 1 if isinstance(c, NEST_NODES) else depth
            best = max(best, d)
            walk(c, d)
    walk(fn, 0)
    return best


def body_hash(node: ast.AST) -> str:
    """Structural hash ignoring positions and the symbol's own name."""
    dump = ast.dump(node, annotate_fields=False, include_attributes=False)
    name = getattr(node, "name", "")
    if name:
        dump = dump.replace(repr(name), "'<self>'", 1)
    return hashlib.sha1(dump.encode()).hexdigest()


def count_sloc(text: str) -> int:
    """Lines with at least one token that is not a comment/newline/indent."""
    lines = set()
    try:
        for tok in tokenize.generate_tokens(io.StringIO(text).readline):
            if tok.type in (tokenize.COMMENT, tokenize.NL, tokenize.NEWLINE, tokenize.INDENT,
                            tokenize.DEDENT, tokenize.ENDMARKER, tokenize.ENCODING):
                continue
            for ln in range(tok.start[0], tok.end[0] + 1):
                lines.add(ln)
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return sum(1 for l in text.splitlines() if l.strip() and not l.strip().startswith("#"))
    return len(lines)


class _Extractor(ast.NodeVisitor):
    def __init__(self, fa: FileAnalysis, lines: list[str]):
        self.fa = fa
        self.lines = lines
        self.scope: list[tuple[str, str]] = []   # (kind, qualname)
        self.names_used: set[str] = set()
        self.attrs_used: set[str] = set()
        self.in_try_import = 0

    # ---- helpers
    def text(self, line: int) -> str:
        t = self.lines[line - 1].strip() if 0 < line <= len(self.lines) else ""
        self.fa.line_texts[line] = t[:240]
        return t[:240]

    def current(self) -> str:
        return self.scope[-1][1] if self.scope else "<module>"

    def qual(self, name: str) -> str:
        return f"{self.current()}.{name}" if self.scope else name

    # ---- imports
    def visit_Import(self, node: ast.Import):
        for a in node.names:
            self.fa.imports.append(ImportStmt(module=a.name, names=[[a.name, a.asname or a.name.split(".")[0]]],
                                              line=node.lineno, col=node.col_offset, kind="import",
                                              text=self.text(node.lineno)))
        if self.scope:
            self.fa.diagnostics.append(Diagnostic("info", node.lineno, "import inside a function or class (local binding)", "local-import"))

    def visit_ImportFrom(self, node: ast.ImportFrom):
        names = [[a.name, a.asname or a.name] for a in node.names]
        self.fa.imports.append(ImportStmt(module=node.module or "", names=names, line=node.lineno,
                                          col=node.col_offset, level=node.level or 0, kind="from",
                                          text=self.text(node.lineno)))
        if any(n[0] == "*" for n in names):
            self.fa.diagnostics.append(Diagnostic("limitation", node.lineno,
                                                  f"star import from '{'.' * (node.level or 0)}{node.module or ''}': bound names are resolved only through the target module's definitions",
                                                  "star-import"))

    # ---- definitions
    def _decorators(self, node) -> list[str]:
        out = []
        for d in node.decorator_list:
            out.append(dotted(d.func if isinstance(d, ast.Call) else d) or ast.unparse(d)[:80])
        return out

    def visit_ClassDef(self, node: ast.ClassDef):
        q = self.qual(node.name)
        bases = [dotted(b) or ast.unparse(b)[:80] for b in node.bases]
        sym = SymbolDef(kind="class", name=node.name, qualname=q, line=node.lineno,
                        end_line=getattr(node, "end_lineno", node.lineno), col=node.col_offset,
                        end_col=getattr(node, "end_col_offset", 0) or 0,
                        parent=self.current() if self.scope else None, bases=bases,
                        decorators=self._decorators(node), body_hash=body_hash(node))
        sym.metrics = {"length": sym.end_line - sym.line + 1,
                       "methods": sum(isinstance(c, (ast.FunctionDef, ast.AsyncFunctionDef)) for c in node.body)}
        self.text(node.lineno)
        fields = self._django_fields(node)
        if fields:
            sym.meta["model_fields"] = fields
        meta_db = self._django_meta(node)
        if meta_db:
            sym.meta.update(meta_db)
        self.fa.symbols.append(sym)
        for b in node.bases:
            self._collect_names(b)
        for d in node.decorator_list:
            self.visit(d)
        self.scope.append(("class", q))
        for stmt in node.body:
            self.visit(stmt)
        self.scope.pop()

    def _func(self, node):
        parent_kind = self.scope[-1][0] if self.scope else None
        kind = "method" if parent_kind == "class" else "function"
        q = self.qual(node.name)
        args = node.args
        params = len(args.posonlyargs) + len(args.args) + len(args.kwonlyargs) + (1 if args.vararg else 0) + (1 if args.kwarg else 0)
        if kind == "method" and args.args and args.args[0].arg in ("self", "cls"):
            params -= 1
        sym = SymbolDef(kind=kind, name=node.name, qualname=q, line=node.lineno,
                        end_line=getattr(node, "end_lineno", node.lineno), col=node.col_offset,
                        end_col=getattr(node, "end_col_offset", 0) or 0,
                        parent=self.current() if self.scope else None,
                        decorators=self._decorators(node), body_hash=body_hash(node))
        sym.metrics = {"complexity": mccabe(node), "nesting": nesting(node), "params": params,
                       "length": sym.end_line - sym.line + 1}
        if isinstance(node, ast.AsyncFunctionDef):
            sym.meta["async"] = True
        self.fa.symbols.append(sym)
        self.text(node.lineno)
        for d in node.decorator_list:
            self.visit(d)
        for default in args.defaults + [d for d in args.kw_defaults if d is not None]:
            self.visit(default)
        self.scope.append((kind, q))
        for stmt in node.body:
            self.visit(stmt)
        self.scope.pop()

    visit_FunctionDef = _func
    visit_AsyncFunctionDef = _func

    def visit_Assign(self, node: ast.Assign):
        # module-level variables + __all__ + django urlpatterns
        if not self.scope:
            for t in node.targets:
                if isinstance(t, ast.Name):
                    if t.id == "__all__" and isinstance(node.value, (ast.List, ast.Tuple)):
                        for e in node.value.elts:
                            if isinstance(e, ast.Constant) and isinstance(e.value, str):
                                self.fa.exports.append([e.value, e.value])
                    elif t.id == "urlpatterns":
                        self._django_urls(node.value, node.lineno)
                    elif t.id in ("ROOT_URLCONF",) and isinstance(node.value, ast.Constant):
                        self.fa.framework["root_urlconf"] = node.value.value
                    elif t.id in ("INSTALLED_APPS", "MIDDLEWARE") and isinstance(node.value, (ast.List, ast.Tuple)):
                        self.fa.framework[t.id.lower()] = [e.value for e in node.value.elts
                                                            if isinstance(e, ast.Constant) and isinstance(e.value, str)]
                    else:
                        self.fa.symbols.append(SymbolDef(kind="variable", name=t.id, qualname=t.id,
                                                         line=node.lineno, end_line=getattr(node, "end_lineno", node.lineno),
                                                         col=t.col_offset))
        self.generic_visit(node)

    def visit_AugAssign(self, node: ast.AugAssign):
        if not self.scope and isinstance(node.target, ast.Name) and node.target.id == "urlpatterns":
            self._django_urls(node.value, node.lineno, append=True)
        self.generic_visit(node)

    # ---- calls and names
    def visit_Call(self, node: ast.Call):
        callee = dotted(node.func) or "<expr>"
        self.fa.calls.append(CallSite(caller=self.current(), callee=callee, line=node.lineno,
                                      col=node.col_offset, text=self.text(node.lineno)))
        if callee in ("importlib.import_module", "import_module", "__import__"):
            arg = node.args[0] if node.args else None
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                self.fa.imports.append(ImportStmt(module=arg.value, names=[], line=node.lineno, col=node.col_offset,
                                                  kind="dynamic", text=self.text(node.lineno)))
            else:
                self.fa.diagnostics.append(Diagnostic("limitation", node.lineno,
                                                      "dynamic import with a non-literal module name; target cannot be resolved statically",
                                                      "dynamic-import"))
        elif callee in ("getattr", "setattr") and len(node.args) >= 2 and not isinstance(node.args[1], ast.Constant):
            self.fa.diagnostics.append(Diagnostic("limitation", node.lineno,
                                                  f"{callee}() with a computed attribute name (reflection)", "reflection"))
        elif callee in ("eval", "exec"):
            self.fa.diagnostics.append(Diagnostic("limitation", node.lineno, f"{callee}() executes code built at runtime", "eval"))
        self.generic_visit(node)

    def visit_Name(self, node: ast.Name):
        if isinstance(node.ctx, ast.Load):
            self.names_used.add(node.id)

    def visit_Attribute(self, node: ast.Attribute):
        if isinstance(node.ctx, ast.Load):
            self.attrs_used.add(node.attr)
        self.generic_visit(node)

    def visit_Constant(self, node: ast.Constant):
        # string references such as "app.Model" or "module.func" in settings are recorded as attrs
        if isinstance(node.value, str) and 0 < len(node.value) < 120 and node.value.replace(".", "").replace("_", "").isalnum():
            for part in node.value.split("."):
                if part:
                    self.attrs_used.add(part)

    def _collect_names(self, node):
        for n in ast.walk(node):
            if isinstance(n, ast.Name):
                self.names_used.add(n.id)
            elif isinstance(n, ast.Attribute):
                self.attrs_used.add(n.attr)

    # ---- Django specifics (syntax-level; resolution happens later)
    def _django_urls(self, value, line, append=False):
        entries = self.fa.framework.setdefault("urlpatterns", [])
        if not isinstance(value, (ast.List, ast.Tuple)):
            self.fa.diagnostics.append(Diagnostic("limitation", line,
                                                  "urlpatterns is built dynamically; routes in it are not listed", "dynamic-urls"))
            return
        for e in value.elts:
            if not isinstance(e, ast.Call):
                self.fa.diagnostics.append(Diagnostic("limitation", getattr(e, "lineno", line),
                                                      "urlpatterns entry is not a direct path()/re_path() call", "dynamic-urls"))
                continue
            fn = dotted(e.func).split(".")[-1]
            if fn not in DJANGO_URL_FUNCS:
                continue
            pattern = e.args[0].value if e.args and isinstance(e.args[0], ast.Constant) else None
            view = e.args[1] if len(e.args) > 1 else None
            name = None
            for kw in e.keywords:
                if kw.arg == "name" and isinstance(kw.value, ast.Constant):
                    name = kw.value.value
                if kw.arg == "view":
                    view = kw.value
            entry = {"func": fn, "pattern": pattern, "name": name, "line": e.lineno, "text": self.text(e.lineno)}
            if isinstance(view, ast.Call) and dotted(view.func).split(".")[-1] == "include":
                arg = view.args[0] if view.args else None
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    entry["include"] = arg.value
                elif isinstance(arg, ast.Tuple) and arg.elts and isinstance(arg.elts[0], ast.Constant):
                    entry["include"] = arg.elts[0].value
                else:
                    entry["include_expr"] = dotted(arg) if arg is not None else ""
            elif isinstance(view, ast.Call) and isinstance(view.func, ast.Attribute) and view.func.attr == "as_view":
                entry["view"] = dotted(view.func.value); entry["view_kind"] = "class-based view"
            elif view is not None:
                entry["view"] = dotted(view) or ast.unparse(view)[:80]; entry["view_kind"] = "function view"
            entries.append(entry)

    def _django_fields(self, node: ast.ClassDef) -> list[dict]:
        out = []
        for stmt in node.body:
            if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name) \
                    and isinstance(stmt.value, ast.Call):
                ftype = dotted(stmt.value.func)
                short = ftype.split(".")[-1]
                if not short.endswith("Field") and short not in DJANGO_REL_FIELDS:
                    continue
                f = {"name": stmt.targets[0].id, "type": short, "line": stmt.lineno}
                if short in DJANGO_REL_FIELDS:
                    f["relation"] = DJANGO_REL_FIELDS[short]
                    tgt = stmt.value.args[0] if stmt.value.args else None
                    for kw in stmt.value.keywords:
                        if kw.arg == "to":
                            tgt = kw.value
                    if isinstance(tgt, ast.Constant) and isinstance(tgt.value, str):
                        f["target"] = tgt.value
                    elif tgt is not None:
                        f["target"] = dotted(tgt)
                    self.text(stmt.lineno)
                out.append(f)
        return out

    def _django_meta(self, node: ast.ClassDef) -> dict:
        for stmt in node.body:
            if isinstance(stmt, ast.ClassDef) and stmt.name == "Meta":
                d = {}
                for s in stmt.body:
                    if isinstance(s, ast.Assign) and isinstance(s.targets[0], ast.Name):
                        if s.targets[0].id == "db_table" and isinstance(s.value, ast.Constant):
                            d["db_table"] = s.value.value
                        if s.targets[0].id == "abstract" and isinstance(s.value, ast.Constant):
                            d["abstract"] = bool(s.value.value)
                return d
        return {}


def analyze(path: str, text: str) -> FileAnalysis:
    fa = FileAnalysis(path=path, language="python")
    lines = text.splitlines()
    fa.loc = len(lines)
    fa.sloc = count_sloc(text)
    try:
        tree = ast.parse(text, filename=path, type_comments=False)
    except SyntaxError as e:
        fa.parse_status = "failed"
        fa.diagnostics.append(Diagnostic("error", e.lineno or 0, f"SyntaxError: {e.msg}", "syntax-error"))
        return fa
    except (ValueError, RecursionError) as e:
        fa.parse_status = "failed"
        fa.diagnostics.append(Diagnostic("error", 0, f"{e.__class__.__name__}: {e}", "parse-error"))
        return fa
    ex = _Extractor(fa, lines)
    try:
        ex.visit(tree)
    except RecursionError:
        fa.parse_status = "partial"
        fa.diagnostics.append(Diagnostic("error", 0, "nesting too deep for the analyzer; extraction is partial", "recursion"))
    fa.names_used = sorted(ex.names_used)
    fa.attrs_used = sorted(ex.attrs_used)
    if fa.exports:
        names = {e[0] for e in fa.exports}
        for s in fa.symbols:
            if s.parent is None and s.name in names:
                s.exported = True
    # module-level "if __name__ == '__main__'" marks a script entry point
    for node in tree.body:
        if isinstance(node, ast.If) and isinstance(node.test, ast.Compare) and dotted(node.test.left) == "__name__":
            fa.framework["main_guard_line"] = node.lineno
    return fa
