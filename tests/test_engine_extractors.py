"""Unit tests for the per-file extractors (no Django)."""
from engine import lang_js, lang_python


def test_python_symbols_imports_calls():
    src = (
        "import os\nfrom . import models\nfrom .utils import helper as h\n"
        "class A(models.Model, Mixin):\n    @property\n    def m(self, x):\n"
        "        if x and self.y:\n            return h(x)\n        return super().m(x)\n"
        "def f():\n    importlib.import_module(name)\n"
    )
    fa = lang_python.analyze("pkg/mod.py", src)
    assert fa.parse_status == "parsed"
    kinds = {(s.kind, s.qualname) for s in fa.symbols}
    assert ("class", "A") in kinds and ("method", "A.m") in kinds and ("function", "f") in kinds
    a = next(s for s in fa.symbols if s.qualname == "A")
    assert a.bases == ["models.Model", "Mixin"]
    m = next(s for s in fa.symbols if s.qualname == "A.m")
    assert m.decorators == ["property"]
    assert m.metrics["complexity"] == 3          # 1 + if + 'and'
    assert m.metrics["params"] == 1              # self excluded
    assert m.line == 6 and m.end_line == 9
    imps = [(i.kind, i.module, i.level, i.names) for i in fa.imports]
    assert ("from", "utils", 1, [["helper", "h"]]) in imps
    callees = {(c.caller, c.callee) for c in fa.calls}
    assert ("A.m", "h") in callees and ("A.m", "super().m") in callees
    assert any(d.code == "dynamic-import" for d in fa.diagnostics)


def test_python_syntax_error_is_reported_not_hidden():
    fa = lang_python.analyze("bad.py", "def broken(:\n    pass\n")
    assert fa.parse_status == "failed"
    assert fa.diagnostics[0].code == "syntax-error" and fa.diagnostics[0].line == 1


def test_python_mccabe_counts_branches():
    src = "def g(a, b):\n    for x in a:\n        if x or b:\n            pass\n        elif x:\n            pass\n    try:\n        pass\n    except ValueError:\n        pass\n    return [y for y in a if y]\n"
    fa = lang_python.analyze("c.py", src)
    g = fa.symbols[0]
    # 1 + for + if + or + elif(if) + except + comprehension(1) + comprehension-if(1)
    assert g.metrics["complexity"] == 8


def test_python_django_urlpatterns_and_fields():
    src = ("from django.urls import path, include\nfrom . import views\n"
           "urlpatterns = [path('a/', views.index, name='idx'), path('b/', include('app.urls')), path('c/', views.V.as_view())]\n"
           "class M(models.Model):\n    owner = models.ForeignKey('auth.User', on_delete=models.CASCADE)\n")
    fa = lang_python.analyze("u.py", src)
    ups = fa.framework["urlpatterns"]
    assert ups[0]["view"] == "views.index" and ups[0]["name"] == "idx"
    assert ups[1]["include"] == "app.urls"
    assert ups[2]["view"] == "views.V" and ups[2]["view_kind"] == "class-based view"
    m = next(s for s in fa.symbols if s.name == "M")
    assert m.meta["model_fields"][0]["target"] == "auth.User"


def test_js_ts_extraction():
    src = (
        'import React, {useState as us} from "react";\nimport * as util from "./util";\n'
        'export { helper as h } from "./helpers";\nexport * from "./all";\nconst {a, b: bb} = require("../lib/x");\n'
        "export class Cart extends Base implements Iface { add(item){ if(item && item.ok){ this.save(); } util.log(item); } }\n"
        "export default function App(){ return <Cart.Item/>; }\nexport const sum = (a, b) => a + b;\n"
        "interface Iface extends Other { n: number }\nasync function load(){ await import(\"./lazy\"); import(name); }\n"
    )
    fa = lang_js.analyze("src/app.tsx", src)
    assert fa.language == "typescript" and fa.parse_status == "parsed"
    by = {s.qualname: s for s in fa.symbols}
    assert by["Cart"].bases == ["Base"] and by["Cart"].implements == ["Iface"]
    assert by["Cart.add"].kind == "method" and by["Cart.add"].metrics["complexity"] == 3
    assert by["App"].kind == "component" and by["App"].is_default_export
    assert by["sum"].kind == "function" and by["sum"].exported
    assert by["Iface"].kind == "interface" and by["Iface"].implements == ["Other"]
    imps = {(i.kind, i.module) for i in fa.imports}
    assert {("esm", "react"), ("esm", "./util"), ("reexport", "./helpers"), ("reexport_all", "./all"),
            ("require", "../lib/x"), ("dynamic", "./lazy")} <= imps
    assert ["default", "App"] in fa.exports and ["h", "@reexport:./helpers:helper"] in fa.exports
    assert ("Cart.add", "this.save") in {(c.caller, c.callee) for c in fa.calls}
    assert any(d.code == "dynamic-import" for d in fa.diagnostics)


def test_js_partial_parse_on_syntax_error():
    fa = lang_js.analyze("x.ts", "export function ok() { return 1; }\nexport function bad( { return 2 }\n")
    assert fa.parse_status == "partial"
    assert any(s.name == "ok" for s in fa.symbols)
