"""Cross-file symbol resolution.

Turns per-file syntax extractions into evidence-backed relations. Every relation records how it
was established (method), why (reason) and the source line (evidence). Rules for the confidence
classes are documented in docs/ARCHITECTURE.md §5 and implemented here:

- VERIFIED  : a name binding traced statically to one definition (or an import specifier to one file).
- HIGH      : static rule with a runtime caveat (self/this method dispatch, super(), re-export chains,
              star imports, literal dynamic imports).
- LOW       : heuristic (e.g. CommonJS member access when exports are not statically declared).
- UNRESOLVED: no target could be established. Kept and shown, never dropped silently.
"""
from __future__ import annotations

import builtins
import posixpath
import sys
from dataclasses import dataclass

from .model import EXTERNAL, HIGH, INTERNAL, LOW, UNKNOWN, UNRESOLVED, VERIFIED, FileAnalysis, Relation

PY_BUILTINS = set(dir(builtins)) | {"__file__", "__name__", "__doc__", "__package__", "__spec__"}
PY_STDLIB = set(sys.stdlib_module_names)
JS_GLOBALS = {
    "console", "Math", "JSON", "Object", "Array", "String", "Number", "Boolean", "Promise", "Symbol", "Map", "Set",
    "WeakMap", "WeakSet", "Date", "RegExp", "Error", "TypeError", "RangeError", "SyntaxError", "parseInt",
    "parseFloat", "isNaN", "isFinite", "setTimeout", "clearTimeout", "setInterval", "clearInterval", "queueMicrotask",
    "structuredClone", "fetch", "require", "module", "exports", "process", "Buffer", "globalThis", "window",
    "document", "navigator", "localStorage", "sessionStorage", "alert", "confirm", "Intl", "Reflect", "Proxy",
    "BigInt", "encodeURIComponent", "decodeURIComponent", "encodeURI", "decodeURI", "URL", "URLSearchParams",
    "FormData", "Blob", "File", "FileReader", "Headers", "Request", "Response", "AbortController", "Event",
    "CustomEvent", "EventTarget", "HTMLElement", "requestAnimationFrame", "cancelAnimationFrame", "atob", "btoa",
    "describe", "it", "test", "expect", "beforeEach", "afterEach", "beforeAll", "afterAll", "jest", "vi",
    "Function", "Uint8Array", "ArrayBuffer", "DataView", "TextEncoder", "TextDecoder", "crypto", "performance",
    "Iterator", "Generator", "AsyncGenerator", "undefined", "NaN", "Infinity", "eval",
}
NODE_BUILTINS = {"fs", "path", "os", "http", "https", "url", "util", "events", "stream", "crypto", "child_process",
                 "buffer", "assert", "zlib", "net", "tls", "dns", "readline", "querystring", "worker_threads",
                 "cluster", "module", "process", "timers", "vm", "perf_hooks", "string_decoder", "v8", "fs/promises",
                 "test", "async_hooks", "diagnostics_channel", "inspector", "punycode", "repl", "tty", "dgram"}
JS_EXTS = [".ts", ".tsx", ".d.ts", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts", ".json"]


@dataclass
class Binding:
    kind: str            # module|symbol|external|unresolved|namespace
    path: str | None = None
    qualname: str | None = None
    confidence: str = VERIFIED
    external: str = ""   # canonical external dotted name / package
    via: str = ""        # explanation for indirect bindings


def _norm_dep(name: str) -> str:
    return name.lower().replace("-", "_").replace(".", "_")


class Resolver:
    def __init__(self, root: str, analyses: dict[str, FileAnalysis], all_paths: set[str], discovery: dict):
        self.root = root
        self.an = analyses
        self.paths = all_paths
        self.disc = discovery
        self.relations: list[Relation] = []
        self.unresolved_counts = {"calls_unknown_receiver": 0, "external_calls": 0, "builtin_calls": 0}
        self.py_deps = {_norm_dep(d) for d in discovery.get("python_dependencies", [])}
        self.js_deps = set(discovery.get("js_dependencies", []))
        # python source roots: project root, src/, and every directory containing manage.py
        roots = [""]
        if any(p.startswith("src/") for p in all_paths):
            roots.append("src")
        for p in all_paths:
            if posixpath.basename(p) == "manage.py":
                d = posixpath.dirname(p)
                if d not in roots:
                    roots.append(d)
        self.py_roots = roots
        # When the project root is itself a package (e.g. analyzing a library folder), absolute
        # imports name it explicitly: "django.db" for root ".../django".
        self.root_pkg = posixpath.basename(root.rstrip("/\\")) if "__init__.py" in all_paths else None
        self.dirs = set()
        for p in all_paths:
            d = posixpath.dirname(p)
            while d:
                self.dirs.add(d)
                d = posixpath.dirname(d)
        self._bind_cache: dict[str, dict[str, Binding]] = {}
        self._binding_stack: set[str] = set()
        self.symbols_by_file: dict[str, dict[str, object]] = {
            p: {s.qualname: s for s in fa.symbols} for p, fa in analyses.items()}
        self.tsconfigs = self._load_tsconfigs()

    # ------------------------------------------------------------------ helpers
    def _rel(self, **kw):
        self.relations.append(Relation(**kw))

    def _evidence(self, path: str, line: int, fallback: str = "") -> str:
        fa = self.an.get(path)
        return (fa.line_texts.get(line) if fa else None) or fallback

    def sym(self, path: str, qual: str):
        return self.symbols_by_file.get(path, {}).get(qual)

    # ------------------------------------------------------------------ Python module resolution
    def py_module_file(self, mod: str) -> str | None:
        if not mod:
            return None
        if self.root_pkg and (mod == self.root_pkg or mod.startswith(self.root_pkg + ".")):
            if mod == self.root_pkg:
                return "__init__.py"
            inner = mod[len(self.root_pkg) + 1:].replace(".", "/")
            for cand in (inner + ".py", inner + "/__init__.py", inner + ".pyi"):
                if cand in self.paths:
                    return cand
        rel = mod.replace(".", "/")
        for r in self.py_roots:
            base = posixpath.join(r, rel) if r else rel
            for cand in (base + ".py", base + "/__init__.py", base + ".pyi"):
                if cand in self.paths:
                    return cand
        return None

    def py_is_package_dir(self, mod: str) -> bool:
        if self.root_pkg and mod.startswith(self.root_pkg + "."):
            if mod[len(self.root_pkg) + 1:].replace(".", "/") in self.dirs:
                return True
        rel = mod.replace(".", "/")
        return any((posixpath.join(r, rel) if r else rel) in self.dirs for r in self.py_roots)

    def py_relative_base(self, path: str, level: int) -> str:
        d = posixpath.dirname(path)
        for _ in range(level - 1):
            d = posixpath.dirname(d)
        return d

    def py_rel_file(self, base_dir: str, sub: str) -> str | None:
        rel = posixpath.join(base_dir, sub.replace(".", "/")) if sub else base_dir
        for cand in (rel + ".py", rel + "/__init__.py", rel + ".pyi"):
            if cand.lstrip("/") in self.paths:
                return cand.lstrip("/")
        return None

    def py_external_kind(self, mod: str) -> tuple[str, str, str]:
        top = mod.split(".")[0]
        if top in PY_STDLIB:
            return EXTERNAL, VERIFIED, "Python standard library module"
        if _norm_dep(top) in self.py_deps:
            return EXTERNAL, VERIFIED, "declared in the project's Python dependencies"
        return UNKNOWN, UNRESOLVED, ("not found in the project, the standard library or declared dependencies "
                                     "(may be an installed package whose import name differs from its distribution name)")

    # ------------------------------------------------------------------ Python bindings
    def py_bindings(self, path: str) -> dict[str, Binding]:
        if path in self._bind_cache:
            return self._bind_cache[path]
        if path in self._binding_stack:  # import cycle while computing bindings
            return {}
        self._binding_stack.add(path)
        fa = self.an[path]
        b: dict[str, Binding] = {}
        for imp in fa.imports:
            if imp.kind == "import":
                for name, alias in imp.names:
                    # `import a.b.c` binds `a`; `import a.b as x` binds `x` to a.b
                    target_mod = name.split(".")[0] if (alias == name.split(".")[0] and "." in name) else name
                    f = self.py_module_file(target_mod)
                    if f:
                        b[alias] = Binding("module", f, external=target_mod)
                    elif self.py_is_package_dir(target_mod):
                        b[alias] = Binding("namespace", None, external=target_mod)
                    else:
                        scope, conf, _ = self.py_external_kind(target_mod)
                        b[alias] = Binding("external" if scope == EXTERNAL else "unresolved", external=target_mod, confidence=conf)
            elif imp.kind == "from":
                if imp.level:
                    base = self.py_relative_base(path, imp.level)
                    mod_file = self.py_rel_file(base, imp.module)
                    sub_lookup = lambda n, base=base, m=imp.module: self.py_rel_file(base, f"{m}.{n}" if m else n)
                    canonical = None
                else:
                    mod_file = self.py_module_file(imp.module)
                    sub_lookup = lambda n, m=imp.module: self.py_module_file(f"{m}.{n}")
                    canonical = imp.module
                for name, alias in imp.names:
                    if name == "*":
                        if mod_file and mod_file in self.an:
                            for s in self.an[mod_file].symbols:
                                if s.parent is None and not s.name.startswith("_") and s.name not in b:
                                    b[s.name] = Binding("symbol", mod_file, s.qualname, HIGH, via=f"star import from {imp.module or '.'}")
                        continue
                    sub = sub_lookup(name)
                    if sub:
                        b[alias] = Binding("module", sub)
                        continue
                    if mod_file and mod_file in self.an:
                        b[alias] = self._py_lookup_name(mod_file, name)
                    elif mod_file:
                        b[alias] = Binding("unresolved", mod_file, confidence=UNRESOLVED, via="target module could not be parsed")
                    elif canonical and not imp.level:
                        scope, conf, _ = self.py_external_kind(canonical)
                        b[alias] = Binding("external" if scope == EXTERNAL else "unresolved",
                                           external=f"{canonical}.{name}", confidence=conf)
                    else:
                        b[alias] = Binding("unresolved", confidence=UNRESOLVED, external=f"{'.' * imp.level}{imp.module}.{name}")
        # local definitions override imports bound earlier (last binding wins at module level; simplified)
        for s in fa.symbols:
            if s.parent is None and s.kind in ("class", "function"):
                b[s.name] = Binding("symbol", path, s.qualname, VERIFIED)
            elif s.parent is None and s.kind == "variable" and s.name not in b:
                b[s.name] = Binding("symbol", path, s.qualname, VERIFIED)
        self._binding_stack.discard(path)
        self._bind_cache[path] = b
        return b

    def _py_lookup_name(self, mod_file: str, name: str, depth: int = 0) -> Binding:
        for s in self.an[mod_file].symbols:
            if s.parent is None and s.name == name and s.kind in ("class", "function", "variable"):
                return Binding("symbol", mod_file, s.qualname, VERIFIED if depth == 0 else HIGH,
                               via="" if depth == 0 else "re-exported through an intermediate module")
        if depth < 5:
            inner = self.py_bindings(mod_file).get(name)
            if inner is not None:
                if inner.kind == "symbol":
                    return Binding("symbol", inner.path, inner.qualname, HIGH, via=f"re-exported by {mod_file}")
                return inner
        return Binding("unresolved", mod_file, confidence=UNRESOLVED,
                       via=f"'{name}' is not defined at module level in {mod_file}")

    def py_resolve_expr(self, path: str, expr: str) -> Binding | None:
        """Resolve a dotted expression at module scope. None means 'not bound at module level'."""
        if not expr or expr == "<expr>":
            return None
        parts = expr.split(".")
        b = self.py_bindings(path).get(parts[0])
        if b is None:
            return None
        for i, part in enumerate(parts[1:], start=1):
            if b.kind == "module":
                sub = self.py_module_file(f"{self._py_modname(b.path)}.{part}") if b.path else None
                if sub:
                    b = Binding("module", sub); continue
                nb = self._py_lookup_name(b.path, part) if b.path in self.an else Binding("unresolved", b.path, confidence=UNRESOLVED)
                b = nb if b.confidence == VERIFIED else Binding(nb.kind, nb.path, nb.qualname, HIGH, via=nb.via)
            elif b.kind == "namespace":
                mod = f"{b.external}.{part}"
                f = self.py_module_file(mod)
                b = Binding("module", f) if f else (Binding("namespace", None, external=mod) if self.py_is_package_dir(mod)
                                                   else Binding("unresolved", confidence=UNRESOLVED, external=mod))
            elif b.kind == "symbol":
                s = self.sym(b.path, b.qualname)
                if s is not None and s.kind == "class":
                    m = self.py_find_method(b.path, b.qualname, part)
                    if m:
                        b = Binding("symbol", m[0], m[1], b.confidence); continue
                return Binding("attribute", b.path, b.qualname, LOW, via=f"attribute '{'.'.join(parts[i:])}' of {b.qualname}")
            elif b.kind == "external":
                return Binding("external", external=f"{b.external}.{'.'.join(parts[i:])}")
            else:
                return b
        return b

    def _py_modname(self, path: str) -> str:
        best = None
        for r in sorted(self.py_roots, key=len, reverse=True):
            if r and not path.startswith(r + "/"):
                continue
            rel = path[len(r) + 1:] if r else path
            best = rel
            break
        rel = best or path
        rel = rel[:-3] if rel.endswith(".py") else rel[:-4] if rel.endswith(".pyi") else rel
        if rel.endswith("/__init__"):
            rel = rel[:-9]
        return rel.replace("/", ".")

    def py_class_bases(self, path: str, qual: str, seen=None) -> list[tuple[str, str]]:
        """Resolved project base classes (path, qualname), depth-first."""
        seen = seen or set()
        s = self.sym(path, qual)
        out = []
        if s is None or (path, qual) in seen:
            return out
        seen.add((path, qual))
        for base in s.bases:
            r = self.py_resolve_expr(path, base) if path in self.an and self.an[path].language == "python" \
                else self.js_resolve_expr(path, base, None)
            if r is not None and r.kind == "symbol":
                out.append((r.path, r.qualname))
                out.extend(self.py_class_bases(r.path, r.qualname, seen))
        return out

    def py_find_method(self, path: str, cls_qual: str, name: str) -> tuple[str, str] | None:
        for p, q in [(path, cls_qual)] + self.py_class_bases(path, cls_qual):
            if self.sym(p, f"{q}.{name}") is not None:
                return p, f"{q}.{name}"
        return None

    def _enclosing_class(self, path: str, caller: str) -> str | None:
        parts = caller.split(".")
        for i in range(len(parts), 0, -1):
            q = ".".join(parts[:i])
            s = self.sym(path, q)
            if s is not None and (s.kind == "class" or (s.kind == "component" and s.bases)):
                return q
        return None

    # ------------------------------------------------------------------ Python pass
    def run_python(self, path: str):
        fa = self.an[path]
        binds = self.py_bindings(path)
        # imports
        for imp in fa.imports:
            ev = imp.text or self._evidence(path, imp.line)
            if imp.kind == "dynamic":
                f = self.py_module_file(imp.module)
                self._rel(kind="imports", src_path=path, line=imp.line, col=imp.col,
                          confidence=HIGH if f else UNRESOLVED, method="python-ast/dynamic-import-literal",
                          evidence=ev, dst_path=f, target_text=imp.module, scope=INTERNAL if f else UNKNOWN,
                          reason=("importlib.import_module with a literal name; executed only if this code path runs"
                                  if f else "literal dynamic import target not found in the project"))
                continue
            if imp.kind == "import":
                for name, _alias in imp.names:
                    f = self.py_module_file(name)
                    if f:
                        self._rel(kind="imports", src_path=path, line=imp.line, col=imp.col, confidence=VERIFIED,
                                  method="python-ast/import-resolution", evidence=ev, dst_path=f, target_text=name,
                                  reason=f"module '{name}' maps to {f}")
                    else:
                        self._py_unfound(path, imp, name, ev)
                continue
            # from-import
            if imp.level:
                base = self.py_relative_base(path, imp.level)
                mod_file = self.py_rel_file(base, imp.module)
                label = "." * imp.level + imp.module
            else:
                mod_file = self.py_module_file(imp.module)
                label = imp.module
            targets = []
            for name, alias in imp.names:
                b = binds.get(alias) if name != "*" else None
                if b is not None and b.kind == "module" and b.path:
                    targets.append((b.path, None, name))
                elif mod_file:
                    targets.append((mod_file, b, name))
            if not targets and not mod_file:
                if imp.level:
                    self._rel(kind="imports", src_path=path, line=imp.line, col=imp.col, confidence=UNRESOLVED,
                              method="python-ast/relative-import", evidence=ev, target_text=label, scope=INTERNAL,
                              reason=f"relative module '{label}' not found under {self.py_relative_base(path, imp.level) or '/'}")
                else:
                    self._py_unfound(path, imp, imp.module, ev)
                continue
            seen_files = set()
            for tgt, b, name in targets:
                if tgt not in seen_files:
                    seen_files.add(tgt)
                    self._rel(kind="imports", src_path=path, line=imp.line, col=imp.col, confidence=VERIFIED,
                              method="python-ast/import-resolution", evidence=ev, dst_path=tgt, target_text=label,
                              reason=f"'{label}' resolves to {tgt}")
                if b is not None and b.kind == "symbol":
                    s = self.sym(b.path, b.qualname)
                    self._rel(kind="references", src_path=path, line=imp.line, col=imp.col, confidence=b.confidence,
                              method="python-ast/import-binding", evidence=ev, dst_path=b.path, dst_symbol=b.qualname,
                              dst_line=getattr(s, "line", None), target_text=f"{label}.{name}",
                              reason=f"imports '{name}' defined in {b.path}" + (f" ({b.via})" if b.via else ""))
                elif b is not None and b.kind == "unresolved" and name != "*":
                    self._rel(kind="references", src_path=path, line=imp.line, col=imp.col, confidence=UNRESOLVED,
                              method="python-ast/import-binding", evidence=ev, dst_path=b.path, target_text=f"{label}.{name}",
                              scope=INTERNAL, reason=b.via or f"'{name}' not found in {b.path}")
        # inheritance
        for s in fa.symbols:
            if s.kind != "class":
                continue
            for base in s.bases:
                if base in ("object", "") or base.startswith(("Generic", "typing.Generic", "Protocol")):
                    continue
                r = self.py_resolve_expr(path, base)
                ev = self._evidence(path, s.line)
                if r is not None and r.kind == "symbol":
                    ds = self.sym(r.path, r.qualname)
                    self._rel(kind="inherits", src_path=path, src_symbol=s.qualname, line=s.line, confidence=r.confidence,
                              method="python-ast/base-class-resolution", evidence=ev, dst_path=r.path,
                              dst_symbol=r.qualname, dst_line=getattr(ds, "line", None), target_text=base,
                              reason=f"base '{base}' bound to {r.path}:{r.qualname}" + (f" ({r.via})" if r.via else ""))
                elif r is not None and r.kind == "external":
                    self._rel(kind="inherits", src_path=path, src_symbol=s.qualname, line=s.line, confidence=VERIFIED,
                              method="python-ast/base-class-resolution", evidence=ev, target_text=r.external,
                              scope=EXTERNAL, reason=f"base class comes from external module ({r.external})")
                elif base in PY_BUILTINS:
                    continue
                else:
                    self._rel(kind="inherits", src_path=path, src_symbol=s.qualname, line=s.line, confidence=UNRESOLVED,
                              method="python-ast/base-class-resolution", evidence=ev, target_text=base, scope=UNKNOWN,
                              reason=(r.via if r is not None and r.via else f"base '{base}' could not be bound to a definition"))
        # calls
        for c in fa.calls:
            self._py_call(path, c)

    def _py_unfound(self, path, imp, name, ev):
        scope, conf, why = self.py_external_kind(name)
        top = name.split(".")[0]
        if self.py_module_file(top) or self.py_is_package_dir(top):
            scope, conf, why = INTERNAL, UNRESOLVED, f"package '{top}' exists in the project but '{name}' was not found"
        self._rel(kind="imports", src_path=path, line=imp.line, col=imp.col, confidence=conf,
                  method="python-ast/import-resolution", evidence=ev, target_text=name, scope=scope, reason=why)

    def _py_call(self, path: str, c):
        callee = c.callee
        if callee in ("<expr>", "super"):
            return
        src_sym = None if c.caller == "<module>" else c.caller
        ev = c.text or self._evidence(path, c.line)
        parts = callee.split(".")
        target = None
        conf = VERIFIED
        method = "python-ast/call-resolution"
        reason = ""
        if parts[0] in ("self", "cls") and len(parts) == 2:
            cls = self._enclosing_class(path, c.caller)
            if cls:
                m = self.py_find_method(path, cls, parts[1])
                if m:
                    target, conf = m, HIGH
                    reason = f"{callee} resolved through the class hierarchy of {cls}; a subclass may override it at runtime"
            if target is None:
                self.unresolved_counts["calls_unknown_receiver"] += 1
                return
        elif parts[0] == "super()" and len(parts) == 2:
            cls = self._enclosing_class(path, c.caller)
            if cls:
                for bp, bq in self.py_class_bases(path, cls):
                    if self.sym(bp, f"{bq}.{parts[1]}") is not None:
                        target, conf = (bp, f"{bq}.{parts[1]}"), HIGH
                        reason = f"super().{parts[1]} resolved to the first project base class defining it (MRO simplified)"
                        break
            if target is None:
                self.unresolved_counts["calls_unknown_receiver"] += 1
                return
        else:
            b = self.py_resolve_expr(path, callee)
            if b is None:
                if len(parts) == 1 and parts[0] in PY_BUILTINS:
                    self.unresolved_counts["builtin_calls"] += 1
                    return
                if len(parts) == 1:
                    # local variable/parameter/closure: record as unresolved evidence
                    local = self._local_def(path, c.caller, parts[0])
                    if local:
                        target, conf, reason = (path, local), VERIFIED, f"'{callee}' is a nested definition in {c.caller}"
                    else:
                        self._rel(kind="calls", src_path=path, src_symbol=src_sym, line=c.line, col=c.col,
                                  confidence=UNRESOLVED, method=method, evidence=ev, target_text=callee, scope=UNKNOWN,
                                  reason="name is not bound at module level (likely a local variable, parameter or closure)")
                        return
                else:
                    self.unresolved_counts["calls_unknown_receiver"] += 1
                    return
            elif b.kind == "symbol":
                target, conf = (b.path, b.qualname), b.confidence
                reason = f"'{parts[0]}' bound to {b.path}" + (f" ({b.via})" if b.via else "")
            elif b.kind == "external":
                self.unresolved_counts["external_calls"] += 1
                return
            elif b.kind == "attribute":
                self.unresolved_counts["calls_unknown_receiver"] += 1
                return
            else:
                self._rel(kind="calls", src_path=path, src_symbol=src_sym, line=c.line, col=c.col, confidence=UNRESOLVED,
                          method=method, evidence=ev, target_text=callee, scope=UNKNOWN,
                          reason=b.via or f"'{callee}' could not be bound to a definition")
                return
        ds = self.sym(*target)
        if ds is not None and ds.kind == "class":
            reason = (reason + "; " if reason else "") + "instantiation (constructor call)"
        self._rel(kind="calls", src_path=path, src_symbol=src_sym, line=c.line, col=c.col, confidence=conf, method=method,
                  evidence=ev, dst_path=target[0], dst_symbol=target[1], dst_line=getattr(ds, "line", None),
                  target_text=callee, reason=reason)

    def _local_def(self, path, caller, name):
        q = f"{caller}.{name}"
        return q if self.sym(path, q) is not None else None

    # ------------------------------------------------------------------ JS / TS
    def _load_tsconfigs(self):
        out = {}
        for p, cfg in (self.disc.get("tsconfigs") or {}).items():
            co = (cfg or {}).get("compilerOptions", {}) or {}
            d = posixpath.dirname(p)
            base = posixpath.normpath(posixpath.join(d, co.get("baseUrl", "."))) if co.get("baseUrl") else None
            out[d] = {"baseUrl": None if base in (None,) else ("" if base == "." else base),
                      "paths": co.get("paths") or {}, "path": p}
        return out

    def _tsconfig_for(self, path):
        d = posixpath.dirname(path)
        while True:
            if d in self.tsconfigs:
                return self.tsconfigs[d]
            if not d:
                return self.tsconfigs.get("")
            d = posixpath.dirname(d)

    def _js_try(self, base: str) -> str | None:
        base = posixpath.normpath(base) if base else base
        if base.startswith("../") or base == "..":
            return None
        if base in self.paths:
            return base
        stem = base
        for ext in (".js", ".jsx", ".mjs", ".cjs"):
            if base.endswith(ext):
                stem = base[: -len(ext)]
                for alt in (".ts", ".tsx", ".mts", ".cts", ".d.ts"):
                    if stem + alt in self.paths:
                        return stem + alt
        for ext in JS_EXTS:
            if base + ext in self.paths:
                return base + ext
        for ext in JS_EXTS:
            cand = posixpath.join(base, "index" + ext)
            if cand in self.paths:
                return cand
        return None

    def js_resolve_spec(self, path: str, spec: str) -> tuple[str | None, str, str, str]:
        """Return (file, scope, confidence, reason)."""
        if spec.startswith(("./", "../")) or spec in (".", ".."):
            f = self._js_try(posixpath.join(posixpath.dirname(path), spec))
            if f:
                return f, INTERNAL, VERIFIED, f"relative specifier resolves to {f}"
            return None, INTERNAL, UNRESOLVED, f"relative specifier '{spec}' does not match a project file (extensions and index files tried)"
        if spec.startswith("/"):
            f = self._js_try(spec.lstrip("/"))
            return (f, INTERNAL, VERIFIED, f"root-relative specifier resolves to {f}") if f else \
                (None, INTERNAL, UNRESOLVED, "root-relative specifier not found")
        ts = self._tsconfig_for(path)
        if ts:
            for pattern, targets in ts["paths"].items():
                prefix = pattern.rstrip("*")
                if (pattern.endswith("*") and spec.startswith(prefix)) or spec == pattern:
                    rest = spec[len(prefix):] if pattern.endswith("*") else ""
                    for t in targets:
                        base_dir = ts["baseUrl"] if ts["baseUrl"] is not None else posixpath.dirname(ts["path"])
                        cand = posixpath.join(base_dir, t.replace("*", rest)) if base_dir else t.replace("*", rest)
                        f = self._js_try(cand)
                        if f:
                            return f, INTERNAL, VERIFIED, f"tsconfig paths '{pattern}' → {f} ({ts['path']})"
            if ts["baseUrl"] is not None:
                f = self._js_try(posixpath.join(ts["baseUrl"], spec) if ts["baseUrl"] else spec)
                if f:
                    return f, INTERNAL, VERIFIED, f"resolved via tsconfig baseUrl ({ts['path']})"
        pkg = spec.split("/")[0] if not spec.startswith("@") else "/".join(spec.split("/")[:2])
        bare = spec[5:] if spec.startswith("node:") else spec
        if spec.startswith("node:") or bare in NODE_BUILTINS or pkg in NODE_BUILTINS:
            return None, EXTERNAL, VERIFIED, "Node.js built-in module"
        if pkg in self.js_deps:
            return None, EXTERNAL, VERIFIED, "declared in package.json dependencies"
        return None, UNKNOWN, UNRESOLVED, "bare specifier not declared in package.json and not a project path"

    def js_bindings(self, path: str) -> dict[str, Binding]:
        if path in self._bind_cache:
            return self._bind_cache[path]
        if path in self._binding_stack:
            return {}
        self._binding_stack.add(path)
        fa = self.an[path]
        b: dict[str, Binding] = {}
        for imp in fa.imports:
            if imp.kind not in ("esm", "require"):
                continue
            f, scope, conf, why = self.js_resolve_spec(path, imp.module)
            for name, local in imp.names:
                if not local:
                    continue
                if f is None:
                    b[local] = Binding("external" if scope == EXTERNAL else "unresolved", external=imp.module,
                                       confidence=conf, via=why)
                elif name == "*":
                    b[local] = Binding("module", f, via="namespace import")
                elif imp.kind == "require":
                    r = self.js_resolve_export(f, name if name != "default" else "default")
                    b[local] = r if r.kind == "symbol" else Binding("module", f, confidence=LOW,
                                                                     via="CommonJS require: exports are not declared statically")
                else:
                    b[local] = self.js_resolve_export(f, name)
        for s in fa.symbols:
            if s.parent is None and s.kind != "variable":
                b[s.name] = Binding("symbol", path, s.qualname, VERIFIED)
            elif s.parent is None and s.name not in b:
                b[s.name] = Binding("symbol", path, s.qualname, VERIFIED)
        self._binding_stack.discard(path)
        self._bind_cache[path] = b
        return b

    def js_resolve_export(self, file: str, name: str, depth: int = 0) -> Binding:
        fa = self.an.get(file)
        if fa is None or fa.language not in ("javascript", "typescript"):
            return Binding("module", file, confidence=HIGH, via=f"{file} is not an analyzed JS/TS module")
        conf = VERIFIED if depth == 0 else HIGH
        for exported, local in fa.exports:
            if exported != name:
                continue
            if local.startswith("@reexport:"):
                _, spec, orig = local.split(":", 2)
                f, _, _, _ = self.js_resolve_spec(file, spec)
                if f and depth < 6:
                    r = self.js_resolve_export(f, orig, depth + 1)
                    return Binding(r.kind, r.path, r.qualname, HIGH if r.confidence == VERIFIED else r.confidence,
                                   via=f"re-exported by {file}")
                return Binding("unresolved", file, confidence=UNRESOLVED, via=f"re-export source '{spec}' not resolved")
            if local.startswith("*"):
                f, _, _, _ = self.js_resolve_spec(file, local[1:])
                return Binding("module", f, confidence=HIGH, via="namespace re-export") if f else \
                    Binding("unresolved", file, confidence=UNRESOLVED)
            s = next((s for s in fa.symbols if s.parent is None and (s.name == local or (local == "default" and s.is_default_export))), None)
            if s is not None:
                return Binding("symbol", file, s.qualname, conf)
            if depth < 6:
                inner = self.js_bindings(file).get(local)
                if inner is not None:
                    return Binding(inner.kind, inner.path, inner.qualname, HIGH if inner.kind == "symbol" else inner.confidence,
                                   external=inner.external, via=f"re-exported by {file}")
        if name == "default":
            s = next((s for s in fa.symbols if s.is_default_export), None)
            if s is not None:
                return Binding("symbol", file, s.qualname, conf)
        if depth < 6:
            for imp in fa.imports:
                if imp.kind == "reexport_all":
                    f, _, _, _ = self.js_resolve_spec(file, imp.module)
                    if f:
                        r = self.js_resolve_export(f, name, depth + 1)
                        if r.kind == "symbol":
                            return Binding("symbol", r.path, r.qualname, HIGH, via=f"export * from '{imp.module}' in {file}")
        return Binding("unresolved", file, confidence=UNRESOLVED, via=f"'{name}' is not exported by {file}")

    def js_resolve_expr(self, path: str, expr: str, caller: str | None) -> Binding | None:
        if not expr or expr == "<expr>":
            return None
        parts = expr.split(".")
        if parts[0] in ("this", "super") and caller is not None and len(parts) == 2:
            cls = self._enclosing_class(path, caller)
            if cls:
                chain = [(path, cls)] + self.py_class_bases(path, cls) if parts[0] == "this" else self.py_class_bases(path, cls)
                for p, q in chain:
                    if self.sym(p, f"{q}.{parts[1]}") is not None:
                        return Binding("symbol", p, f"{q}.{parts[1]}", HIGH,
                                       via=f"{expr} resolved through the class hierarchy; may be overridden at runtime")
            return Binding("attribute", confidence=LOW)
        b = self.js_bindings(path).get(parts[0])
        if b is None:
            return None
        for part in parts[1:]:
            if b.kind == "module" and b.path:
                nb = self.js_resolve_export(b.path, part)
                if nb.kind == "unresolved" and b.confidence == LOW:
                    return Binding("module", b.path, confidence=LOW, via=b.via)
                b = nb
            elif b.kind == "symbol":
                s = self.sym(b.path, b.qualname)
                if s is not None and s.kind in ("class", "component") and self.sym(b.path, f"{b.qualname}.{part}") is not None:
                    b = Binding("symbol", b.path, f"{b.qualname}.{part}", b.confidence)
                else:
                    return Binding("attribute", b.path, b.qualname, LOW)
            else:
                return b
        return b

    def run_js(self, path: str):
        fa = self.an[path]
        binds = self.js_bindings(path)
        for imp in fa.imports:
            ev = imp.text or self._evidence(path, imp.line)
            f, scope, conf, why = self.js_resolve_spec(path, imp.module)
            kind = "reexports" if imp.kind.startswith("reexport") else "imports"
            method = {"esm": "tree-sitter/esm-import", "require": "tree-sitter/commonjs-require",
                      "dynamic": "tree-sitter/dynamic-import-literal"}.get(imp.kind, "tree-sitter/re-export")
            if imp.kind == "dynamic" and f:
                conf, why = HIGH, why + "; loaded lazily with import() at runtime"
            self._rel(kind=kind, src_path=path, line=imp.line, col=imp.col, confidence=conf, method=method, evidence=ev,
                      dst_path=f, target_text=imp.module, scope=scope, reason=why + (" (type-only import)" if imp.is_type_only else ""))
            if f and imp.kind in ("esm", "require"):
                for name, local in imp.names:
                    b = binds.get(local)
                    if b is not None and b.kind == "symbol" and b.path != path:
                        s = self.sym(b.path, b.qualname)
                        self._rel(kind="references", src_path=path, line=imp.line, col=imp.col, confidence=b.confidence,
                                  method="tree-sitter/import-binding", evidence=ev, dst_path=b.path, dst_symbol=b.qualname,
                                  dst_line=getattr(s, "line", None), target_text=f"{imp.module}:{name}",
                                  reason=f"imports '{name}'" + (f" ({b.via})" if b.via else ""))
                    elif b is not None and b.kind == "unresolved" and name != "*":
                        self._rel(kind="references", src_path=path, line=imp.line, col=imp.col, confidence=UNRESOLVED,
                                  method="tree-sitter/import-binding", evidence=ev, dst_path=f, target_text=f"{imp.module}:{name}",
                                  reason=b.via)
        for s in fa.symbols:
            for base in s.bases:
                self._js_heritage(path, s, base, "inherits")
            for impl in s.implements:
                self._js_heritage(path, s, impl, "inherits" if s.kind == "interface" else "implements")
        for c in fa.calls:
            callee = c.callee
            src_sym = None if c.caller == "<module>" else c.caller
            ev = c.text or self._evidence(path, c.line)
            b = self.js_resolve_expr(path, callee, src_sym)
            if b is None:
                head = callee.split(".")[0]
                if head in JS_GLOBALS:
                    self.unresolved_counts["builtin_calls"] += 1
                    continue
                if "." in callee:
                    self.unresolved_counts["calls_unknown_receiver"] += 1
                    continue
                local = self._local_def(path, src_sym, callee) if src_sym else None
                if local:
                    b = Binding("symbol", path, local, VERIFIED, via="nested definition")
                else:
                    self._rel(kind="calls", src_path=path, src_symbol=src_sym, line=c.line, col=c.col, confidence=UNRESOLVED,
                              method="tree-sitter/call-resolution", evidence=ev, target_text=callee, scope=UNKNOWN,
                              reason="identifier not bound at module level (likely a local variable or parameter)")
                    continue
            if b.kind == "symbol":
                ds = self.sym(b.path, b.qualname)
                self._rel(kind="calls", src_path=path, src_symbol=src_sym, line=c.line, col=c.col, confidence=b.confidence,
                          method="tree-sitter/call-resolution", evidence=ev, dst_path=b.path, dst_symbol=b.qualname,
                          dst_line=getattr(ds, "line", None), target_text=callee,
                          reason=(b.via or f"'{callee.split('.')[0]}' bound to {b.path}") +
                                 ("; JSX element / instantiation" if ds is not None and ds.kind in ("class", "component") else ""))
            elif b.kind == "external":
                self.unresolved_counts["external_calls"] += 1
            elif b.kind in ("attribute", "module"):
                self.unresolved_counts["calls_unknown_receiver"] += 1
            else:
                self._rel(kind="calls", src_path=path, src_symbol=src_sym, line=c.line, col=c.col, confidence=UNRESOLVED,
                          method="tree-sitter/call-resolution", evidence=ev, target_text=callee, scope=UNKNOWN,
                          reason=b.via or "binding could not be resolved")

    def _js_heritage(self, path, s, expr, kind):
        ev = self._evidence(path, s.line)
        b = self.js_resolve_expr(path, expr, None)
        if b is not None and b.kind == "symbol":
            ds = self.sym(b.path, b.qualname)
            self._rel(kind=kind, src_path=path, src_symbol=s.qualname, line=s.line, confidence=b.confidence,
                      method="tree-sitter/heritage-resolution", evidence=ev, dst_path=b.path, dst_symbol=b.qualname,
                      dst_line=getattr(ds, "line", None), target_text=expr, reason=b.via or f"'{expr}' bound to {b.path}")
        elif b is not None and b.kind == "external":
            self._rel(kind=kind, src_path=path, src_symbol=s.qualname, line=s.line, confidence=VERIFIED,
                      method="tree-sitter/heritage-resolution", evidence=ev, target_text=f"{b.external}:{expr}", scope=EXTERNAL,
                      reason=f"from external package '{b.external}'")
        else:
            self._rel(kind=kind, src_path=path, src_symbol=s.qualname, line=s.line, confidence=UNRESOLVED,
                      method="tree-sitter/heritage-resolution", evidence=ev, target_text=expr, scope=UNKNOWN,
                      reason=(b.via if b is not None and b.via else f"'{expr}' is not bound in this module"))

    # ------------------------------------------------------------------ entry
    def run(self, cancel=None):
        for path in sorted(self.an):
            if cancel and cancel():
                raise InterruptedError("cancelled")
            fa = self.an[path]
            if fa.parse_status == "failed":
                continue
            if fa.language == "python":
                self.run_python(path)
            else:
                self.run_js(path)
        return self.relations
