"""Regression tests: the analyzer must find the relationships planted in the fixture, and must
report the intentionally unresolved ones as unresolved (not drop or invent them)."""
import pytest

from engine import pipeline


@pytest.fixture(scope="module")
def result(fixture_root):
    return pipeline.run(str(fixture_root))


def rel(result, kind, src, dst=None, src_sym=None, dst_sym=None):
    out = []
    for r in result.relations:
        if r["kind"] != kind or r["src_path"] != src:
            continue
        if dst is not None and r["dst_path"] != dst:
            continue
        if src_sym is not None and r["src_symbol"] != src_sym:
            continue
        if dst_sym is not None and r["dst_symbol"] != dst_sym:
            continue
        out.append(r)
    return out


def test_discovery(result):
    d = result.discovery
    assert {"Django", "React", "TypeScript"} <= set(d["frameworks"])
    assert any(e["path"] == "manage.py" for e in d["entry_points"])
    assert any(e["path"] == "frontend/src/index.ts" and e["kind"] == "package.json main" for e in d["entry_points"])
    excluded = {x["path"] for x in d["excluded_dirs"]}
    assert ".venv" in excluded and "node_modules" in excluded
    assert not any(f["path"].startswith(("node_modules/", ".venv/")) for f in result.files)


def test_coverage_reports_failures(result):
    c = result.coverage
    assert c["files_failed"] == 1            # catalog/broken.py
    assert c["files_partially_parsed"] == 1  # frontend/src/broken.ts
    statuses = {f["path"]: f["status"] for f in result.files}
    assert statuses["catalog/broken.py"] == "failed" and statuses["frontend/src/broken.ts"] == "partial"


@pytest.mark.parametrize("src,dst", [
    ("catalog/services.py", "catalog/helpers.py"), ("catalog/services.py", "catalog/base.py"),
    ("catalog/services.py", "catalog/models.py"), ("catalog/views.py", "catalog/services.py"),
    ("catalog/urls.py", "catalog/views.py"), ("catalog/cycle_a.py", "catalog/cycle_b.py"),
    ("catalog/cycle_b.py", "catalog/cycle_a.py"), ("shop/urls.py", "catalog/urls.py"),
    ("frontend/src/index.ts", "frontend/src/app.tsx"), ("frontend/src/app.tsx", "frontend/src/utils/format.ts"),
    ("frontend/src/app.tsx", "frontend/src/components/Button.tsx"), ("frontend/src/cart.ts", "frontend/src/baseCart.ts"),
    ("frontend/src/legacy.js", "frontend/src/utils/format.ts"),
])
def test_known_imports_verified(result, src, dst):
    rs = rel(result, "imports", src, dst)
    assert rs, f"missing import {src} -> {dst}"
    assert all(r["confidence"] == "verified" for r in rs)
    assert rs[0]["evidence"]


def test_tsconfig_paths_and_reexport_chain(result):
    r = rel(result, "imports", "frontend/src/app.tsx", "frontend/src/utils/format.ts")[0]
    assert "tsconfig" in r["reason"]
    # `add` is re-exported from math.ts through `export *` → high confidence, not verified
    refs = rel(result, "references", "frontend/src/app.tsx", "frontend/src/utils/math.ts", dst_sym="add")
    assert refs and refs[0]["confidence"] == "high"


@pytest.mark.parametrize("kind,src,src_sym,dst,dst_sym,conf", [
    ("calls", "catalog/services.py", "list_products", "catalog/helpers.py", "normalize", "verified"),
    ("calls", "catalog/views.py", "index", "catalog/services.py", "list_products", "verified"),
    ("calls", "catalog/views.py", "ProductDetailView.get", "catalog/services.py", "PriceCalculator", "verified"),
    ("calls", "catalog/services.py", "PriceCalculator.total", "catalog/base.py", "BaseService.tax", "high"),
    ("calls", "catalog/services.py", "PriceCalculator.label", "catalog/base.py", "BaseService.describe", "high"),
    ("calls", "catalog/helpers.py", "factorial", "catalog/helpers.py", "factorial", "verified"),   # recursion
    ("inherits", "catalog/services.py", "PriceCalculator", "catalog/base.py", "BaseService", "verified"),
    ("calls", "frontend/src/app.tsx", "mount", "frontend/src/cart.ts", "Cart", "verified"),
    ("calls", "frontend/src/cart.ts", "Cart.addItem", "frontend/src/baseCart.ts", "BaseCart.log", "high"),
    ("inherits", "frontend/src/cart.ts", "Cart", "frontend/src/baseCart.ts", "BaseCart", "verified"),
    ("implements", "frontend/src/cart.ts", "Cart", "frontend/src/types.ts", "Priced", "verified"),
    ("inherits", "frontend/src/types.ts", "Discounted", "frontend/src/types.ts", "Priced", "verified"),
    ("calls", "frontend/src/app.tsx", "mount", "frontend/src/components/Button.tsx", "Button", "verified"),
])
def test_known_symbol_relations(result, kind, src, src_sym, dst, dst_sym, conf):
    rs = rel(result, kind, src, dst, src_sym=src_sym, dst_sym=dst_sym)
    assert rs, f"missing {kind} {src}:{src_sym} -> {dst}:{dst_sym}"
    assert rs[0]["confidence"] == conf
    assert rs[0]["line"] > 0 and rs[0]["method"] and rs[0]["reason"]


def test_external_bases_marked_external(result):
    rs = rel(result, "inherits", "catalog/models.py", src_sym="Product")
    assert rs[0]["scope"] == "external" and rs[0]["target_text"] == "django.db.models.Model"


@pytest.mark.parametrize("kind,src,target", [
    ("imports", "catalog/missing_import.py", "catalog.does_not_exist"),
    ("imports", "catalog/missing_import.py", "yaml_not_declared"),
    ("imports", "frontend/src/unresolved.ts", "./missing"),
    ("imports", "frontend/src/unresolved.ts", "left-pad"),
    ("calls", "catalog/views.py", "undefined_function"),
])
def test_intentionally_unresolved(result, kind, src, target):
    rs = [r for r in rel(result, kind, src) if r["target_text"] == target]
    assert rs and rs[0]["confidence"] == "unresolved" and rs[0]["dst_path"] is None


def test_dynamic_constructs_reported(result):
    codes = {(l["path"], l["code"]) for l in result.limitations}
    assert ("catalog/plugins.py", "dynamic-import") in codes
    assert ("frontend/src/unresolved.ts", "dynamic-import") in codes
    lit = rel(result, "imports", "frontend/src/unresolved.ts", "frontend/src/utils/math.ts")
    assert lit and lit[0]["confidence"] == "high"   # literal import() → high, not verified


def test_cycles(result):
    cyc = {frozenset(c) for c in result.cycles}
    assert frozenset({"catalog/cycle_a.py", "catalog/cycle_b.py"}) in cyc
    assert frozenset({"frontend/src/ring1.ts", "frontend/src/ring2.ts"}) in cyc
    assert len(result.cycles) == 2


def test_django_routes_and_models(result):
    routes = {(r["pattern"], r["view_symbol"], r["confidence"]) for r in result.routes}
    assert ("/", "index", "verified") in routes
    assert ("/p/<int:pk>/", "ProductDetailView", "verified") in routes
    models = {m["name"]: m for m in result.db_models}
    assert set(models) == {"Category", "Product", "Review"}
    db = {(r["src_symbol"], r["dst_symbol"], r["confidence"]) for r in result.relations if r["kind"] == "db_relation"}
    assert ("Product", "Category", "verified") in db
    assert ("Review", "Product", "high") in db        # 'catalog.Product' string reference
    assert ("Review", "Review", "verified") in db     # 'self'
    assert ("Review", None, "unresolved") in db       # auth.User lives outside the project


def test_dead_code_candidates(result):
    cands = {(d["path"], d["qualname"]) for d in result.dead_code}
    assert ("catalog/helpers.py", "unused_helper") in cands
    assert ("frontend/src/utils/math.ts", "unusedMath") in cands
    # used symbols must never be candidates
    for used in [("catalog/helpers.py", "normalize"), ("catalog/services.py", "list_products"),
                 ("catalog/views.py", "index"), ("frontend/src/baseCart.ts", "BaseCart.log"),
                 ("catalog/views.py", "ProductDetailView.get")]:
        assert used not in cands
    assert all(d["reasons"] for d in result.dead_code)


def test_duplicates(result):
    groups = [{m["qualname"] for m in g["members"]} for g in result.duplicates]
    assert {"clean", "tidy"} in groups


def test_cache_roundtrip_gives_identical_relations(fixture_root):
    store = {}
    first = pipeline.run(str(fixture_root), cache_get=lambda s, l, v: store.get((s, l, v)),
                         cache_put=lambda s, l, v, p: store.__setitem__((s, l, v), p))
    second = pipeline.run(str(fixture_root), cache_get=lambda s, l, v: store.get((s, l, v)), cache_put=None)
    assert second.coverage["files_reused_from_cache"] == first.coverage["files_parsed"] + first.coverage["files_partially_parsed"]
    key = lambda r: (r["kind"], r["src_path"], r["line"], r["dst_path"], r["dst_symbol"], r["confidence"])
    assert sorted(map(key, first.relations)) == sorted(map(key, second.relations))


def test_generated_files_flagged(result):
    assert any(d.code == "generated" for d in result.analyses["catalog/migrations/0001_initial.py"].diagnostics)
    assert not any(d["path"].startswith("catalog/migrations/") for d in result.dead_code)


def test_minified_and_root_package(tmp_path):
    lib = tmp_path / "mylib"
    (lib / "sub").mkdir(parents=True)
    (lib / "__init__.py").write_text("")
    (lib / "sub" / "__init__.py").write_text("")
    (lib / "sub" / "a.py").write_text("def f():\n    return 1\n")
    (lib / "b.py").write_text("from mylib.sub.a import f\n\n\ndef g():\n    return f()\n")
    (lib / "app.min.js").write_text("var a=1;" * 10)
    (lib / "big.js").write_text(("x" * 400 + "\n") * 80)
    r = pipeline.run(str(lib))
    st = {f["path"]: (f["status"], f["reason"]) for f in r.files}
    assert st["app.min.js"][0] == "skipped" and "minified" in st["app.min.js"][1]
    assert st["big.js"][0] == "skipped"
    calls = [x for x in r.relations if x["kind"] == "calls" and x["src_symbol"] == "g"]
    assert calls and calls[0]["dst_path"] == "sub/a.py" and calls[0]["confidence"] == "verified"
