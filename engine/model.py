"""Plain data structures shared by the analysis engine.

Nothing in this package imports Django. Everything is serialisable to JSON so a
per-file extraction can be cached by content hash and reused on rescans.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

ANALYZER_VERSION = "1.0.0"

# Confidence classes (see docs/ARCHITECTURE.md §5 for the exact rules).
VERIFIED = "verified"      # name binding traced statically to one definition / file
HIGH = "high"              # static rule with a known runtime caveat (e.g. self.method dispatch)
LOW = "low"                # heuristic match (e.g. unique method name across the project)
UNRESOLVED = "unresolved"  # the analyzer could not establish a target

CONFIDENCES = [VERIFIED, HIGH, LOW, UNRESOLVED]

# Target scope of a relation
INTERNAL = "internal"
EXTERNAL = "external"
UNKNOWN = "unknown"


@dataclass
class Loc:
    line: int
    col: int = 0
    end_line: int = 0
    end_col: int = 0


@dataclass
class SymbolDef:
    kind: str                 # module|class|function|method|interface|type|enum|component|variable
    name: str
    qualname: str             # dotted inside the file, e.g. "Order.total"
    line: int
    end_line: int
    col: int = 0
    end_col: int = 0
    parent: str | None = None  # qualname of the enclosing symbol
    bases: list[str] = field(default_factory=list)        # raw base expressions
    implements: list[str] = field(default_factory=list)   # TS implements / interface extends
    decorators: list[str] = field(default_factory=list)
    exported: bool = False
    is_default_export: bool = False
    metrics: dict[str, Any] = field(default_factory=dict)  # complexity, length, nesting, params
    body_hash: str = ""        # structural hash for duplicate / change detection
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass
class ImportStmt:
    module: str               # specifier as written ("os.path", "./util", "react")
    names: list[list[str]]    # [[imported_name, local_alias]]; [["*", "*"]] for star
    line: int
    col: int = 0
    level: int = 0            # Python relative level
    kind: str = "import"      # import|from|esm|require|dynamic|reexport|reexport_all
    is_type_only: bool = False
    text: str = ""            # source line as evidence


@dataclass
class CallSite:
    caller: str               # qualname of enclosing symbol or "<module>"
    callee: str               # dotted expression ("foo", "mod.fn", "self.m", "<expr>")
    line: int
    col: int = 0
    text: str = ""


@dataclass
class Diagnostic:
    severity: str             # error|warning|info|limitation
    line: int
    message: str
    code: str = ""


@dataclass
class FileAnalysis:
    path: str
    language: str
    parse_status: str = "parsed"     # parsed|partial|failed
    loc: int = 0
    sloc: int = 0
    symbols: list[SymbolDef] = field(default_factory=list)
    imports: list[ImportStmt] = field(default_factory=list)
    calls: list[CallSite] = field(default_factory=list)
    exports: list[list[str]] = field(default_factory=list)   # [[exported_name, local_name]]
    names_used: list[str] = field(default_factory=list)      # identifiers read anywhere
    attrs_used: list[str] = field(default_factory=list)      # attribute / property names read
    diagnostics: list[Diagnostic] = field(default_factory=list)
    framework: dict[str, Any] = field(default_factory=dict)  # e.g. django urlpatterns / models
    line_texts: dict[int, str] = field(default_factory=dict) # evidence lines (only those referenced)

    def to_dict(self) -> dict:
        return asdict(self)

    @staticmethod
    def from_dict(d: dict) -> "FileAnalysis":
        fa = FileAnalysis(path=d["path"], language=d["language"])
        fa.parse_status = d.get("parse_status", "parsed")
        fa.loc = d.get("loc", 0); fa.sloc = d.get("sloc", 0)
        fa.symbols = [SymbolDef(**s) for s in d.get("symbols", [])]
        fa.imports = [ImportStmt(**s) for s in d.get("imports", [])]
        fa.calls = [CallSite(**s) for s in d.get("calls", [])]
        fa.exports = d.get("exports", [])
        fa.names_used = d.get("names_used", [])
        fa.attrs_used = d.get("attrs_used", [])
        fa.diagnostics = [Diagnostic(**s) for s in d.get("diagnostics", [])]
        fa.framework = d.get("framework", {})
        fa.line_texts = {int(k): v for k, v in d.get("line_texts", {}).items()}
        return fa


@dataclass
class Relation:
    kind: str                       # imports|calls|inherits|implements|defines|references|routes_to|db_relation|renders|reexports
    src_path: str
    line: int
    confidence: str
    method: str                     # analysis method id, e.g. "python-ast/import-resolution"
    evidence: str = ""              # the source line that establishes the relation
    reason: str = ""                # human explanation
    src_symbol: str | None = None   # qualname in src file
    dst_path: str | None = None
    dst_symbol: str | None = None
    dst_line: int | None = None
    target_text: str = ""           # raw target as written (for unresolved / external)
    scope: str = INTERNAL           # internal|external|unknown
    col: int = 0


@dataclass
class AnalysisResult:
    root: str
    files: list[dict]                       # inventory records
    analyses: dict[str, FileAnalysis]       # path -> analysis (parsed files only)
    relations: list[Relation]
    discovery: dict
    coverage: dict
    stats: dict
    cycles: list[list[str]]
    routes: list[dict]
    db_models: list[dict]
    limitations: list[dict]
