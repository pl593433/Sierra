"""Extensible polyglot programming language, library, CS, database,
distributed-systems, security, and teaching knowledge engine for Sierra.

Prioritizes live introspection of installed Python/Node libraries so Sierra
never fabricates non-existent functions, modules, or parameters.
"""

from __future__ import annotations

import importlib
import importlib.metadata
import inspect
from typing import Any

from core.prog_env import LANGUAGE_CATEGORIES, normalize_language

# ── Language Knowledge Profiles ───────────────────────────────────────────────

_LANG_PROFILES: dict[str, dict[str, Any]] = {
    "python": {
        "category": "core",
        "paradigm": ["object-oriented", "procedural", "functional"],
        "typing": "dynamic, strong; static type hints (PEP 484/585/695)",
        "memory": "Reference counting + cyclic generational garbage collector",
        "concurrency": "threading (GIL except 3.13+ free-threaded opt-in), multiprocessing, asyncio",
        "versions": {"recommended": "3.12+", "key_features": ["match/case (3.10)", "ExceptionGroup (3.11)", "type statement & generic syntax (3.12)", "stdlib tomllib (3.11)"]},
        "deprecated": ["imp (use importlib)", "distutils (use setuptools/packaging)", "asyncio.coroutine (use async def)", "pkg_resources (use importlib.metadata)"],
        "security_risks": ["eval/exec/pickle deserialization RCE", "yaml.load without SafeLoader", "subprocess shell=True command injection", "mutable default arguments"],
        "pitfalls": ["Late binding closures in loops", "GIL CPU contention under threads", "Floating-point exact equality checks"],
        "build_tools": ["venv", "pip", "uv", "pytest", "ruff", "mypy"],
    },
    "c": {
        "category": "core",
        "paradigm": ["procedural", "structured"],
        "typing": "static, weak/manifest",
        "memory": "Manual stack/heap management (malloc/calloc/realloc/free)",
        "concurrency": "POSIX pthreads, C11 <threads.h>, <stdatomic.h>",
        "versions": {"recommended": "C17 / C23", "key_features": ["_Generic", "<stdatomic.h>", "constexpr & nullptr (C23)"]},
        "deprecated": ["gets() (removed in C11)", "strcpy/strcat/sprintf without bounds (prefer snprintf/strlcpy)"],
        "security_risks": ["Buffer overflows", "Use-after-free & double-free", "Signed integer overflow UB", "Format string vulnerabilities", "Uninitialized stack reads"],
        "pitfalls": ["Dangling pointers", "Null dereference", "Strict aliasing violations", "Missing null terminator"],
        "build_tools": ["clang", "gcc", "make", "cmake", "lldb", "AddressSanitizer (-fsanitize=address,undefined)"],
    },
    "cpp": {
        "category": "core",
        "paradigm": ["object-oriented", "generic", "functional", "procedural"],
        "typing": "static, strong",
        "memory": "RAII deterministic destructors, smart pointers (unique_ptr, shared_ptr, weak_ptr), manual new/delete",
        "concurrency": "std::thread, std::jthread (C++20), std::async, atomics, mutex/shared_mutex, coroutines",
        "versions": {"recommended": "C++20 / C++23", "key_features": ["concepts & ranges (C++20)", "std::format (C++20)", "std::expected & print (C++23)", "smart pointers (C++11+)"]},
        "deprecated": ["std::auto_ptr (removed C++17)", "raw owning new/delete", "throw() dynamic exception spec (removed C++17)"],
        "security_risks": ["Iterator invalidation", "Use-after-free / dangling references (string_view lifetime)", "Out-of-bounds vector[] access", "Data races (UB)"],
        "pitfalls": ["Object slicing", "Missing virtual destructor in base classes", "Rule of 0/3/5 violations"],
        "build_tools": ["clang++", "g++", "cmake", "ninja", "conan", "vcpkg", "GoogleTest", "Catch2"],
    },
    "java": {
        "category": "core",
        "paradigm": ["object-oriented", "functional (Streams/lambdas)"],
        "typing": "static, strong",
        "memory": "JVM managed heap with G1/ZGC garbage collectors",
        "concurrency": "Threads, ExecutorService, CompletableFuture, Virtual Threads (Java 21 Project Loom)",
        "versions": {"recommended": "Java 21 LTS", "key_features": ["Records (16)", "Sealed classes (17)", "Pattern matching for switch & Virtual Threads (21)"]},
        "deprecated": ["Thread.stop/suspend", "SecurityManager", "finalize() (deprecated for removal)"],
        "security_risks": ["Unsafe ObjectInputStream deserialization", "SQL injection via raw Statement", "XXE in DocumentBuilderFactory"],
        "pitfalls": ["String == comparison instead of .equals()", "NullPointerException", "Unclosed JDBC/IO resources (use try-with-resources)"],
        "build_tools": ["maven", "gradle", "junit5"],
    },
    "csharp": {
        "category": "core",
        "paradigm": ["object-oriented", "functional (LINQ)", "event-driven"],
        "typing": "static, strong, nullable reference types",
        "memory": "CLR generational GC + Span<T>/stackalloc zero-alloc primitives",
        "concurrency": "async/await Task Parallel Library (TPL), Channels",
        "versions": {"recommended": ".NET 8 / C# 12", "key_features": ["primary constructors", "records", "Span<T>", "pattern matching"]},
        "deprecated": ["BinaryFormatter (insecure/removed)", "WebClient (use HttpClient)"],
        "security_risks": ["BinaryFormatter RCE", "Async void unhandled exceptions", "SQL string interpolation"],
        "pitfalls": [".Result/.Wait() deadlock on SynchronizationContext", "Capturing loop vars or disposed scopes"],
        "build_tools": ["dotnet", "nuget", "xunit"],
    },
    "rust": {
        "category": "core",
        "paradigm": ["systems", "functional", "procedural"],
        "typing": "static, strong, affine ownership & lifetimes",
        "memory": "Compile-time ownership, borrowing (&T / &mut T), RAII Drop without GC",
        "concurrency": "Fearless concurrency (Send/Sync traits), std::thread, Rayon, Tokio async",
        "versions": {"recommended": "Edition 2021 / 2024", "key_features": ["async fn in traits", "let-else", "Cargo workspaces"]},
        "deprecated": ["try! macro (use ?)", "std::mem::uninitialized (use MaybeUninit)"],
        "security_risks": ["Unchecked unsafe blocks violating aliasing/validity invariants", "Integer wrap differences debug vs release"],
        "pitfalls": ["Borrow checker self-referential structs", "Blocking calls inside Tokio async tasks"],
        "build_tools": ["cargo", "rustc", "clippy", "rustfmt"],
    },
    "go": {
        "category": "core",
        "paradigm": ["procedural", "concurrent (CSP)"],
        "typing": "static, structural interfaces, generics (1.18+)",
        "memory": "Escape-analysis stack allocation + low-latency concurrent GC",
        "concurrency": "Goroutines, channels, select, sync.WaitGroup, context.Context",
        "versions": {"recommended": "Go 1.22+", "key_features": ["per-iteration loop variable scoping (1.22)", "range over int/func", "slog structured logging"]},
        "deprecated": ["ioutil package (moved to io/os in 1.16)"],
        "security_risks": ["Goroutine leaks without context cancellation", "Concurrent map read/write panic", "Path traversal without filepath.Clean checks"],
        "pitfalls": ["Typed nil interface != nil", "Forgetting resp.Body.Close()"],
        "build_tools": ["go test", "go mod", "golangci-lint"],
    },
    "zig": {
        "category": "core",
        "paradigm": ["systems", "procedural"],
        "typing": "static, comptime metaprogramming",
        "memory": "Explicit Allocator passing, no hidden allocations",
        "concurrency": "OS threads & explicit synchronization",
        "versions": {"recommended": "0.13+", "key_features": ["comptime", "error unions", "C ABI interop"]},
        "deprecated": ["stage1 compiler"],
        "security_risks": ["Manual allocator leaks", "@ptrCast alignment assumptions"],
        "pitfalls": ["Using stack slice after function return"],
        "build_tools": ["zig build", "zig test"],
    },
    "javascript": {
        "category": "web",
        "paradigm": ["event-driven", "functional", "prototype-OOP"],
        "typing": "dynamic, weak coercion",
        "memory": "V8/JSC mark-sweep + generational GC",
        "concurrency": "Single-threaded Event Loop, microtask queue (Promises), Worker threads / Web Workers",
        "versions": {"recommended": "ES2023+ / Node 22+", "key_features": ["ESM import/export", "async/await", "optional chaining ?.", "structuredClone"]},
        "deprecated": ["var (prefer const/let)", "arguments object (prefer rest ...args)", "CommonJS for new libs (prefer ESM)"],
        "security_risks": ["XSS via innerHTML", "Prototype pollution", "eval / new Function", "ReDoS regex"],
        "pitfalls": ["this binding loss", "== coercion quirks", "Unhandled promise rejections", "Floating-point money math"],
        "build_tools": ["node", "npm", "vite", "eslint", "vitest", "jest"],
    },
    "typescript": {
        "category": "web",
        "paradigm": ["object-oriented", "functional", "event-driven"],
        "typing": "static structural gradual typing compiled to JS",
        "memory": "Inherited from target JS engine",
        "concurrency": "Inherited JS Event Loop + typed Promises/Workers",
        "versions": {"recommended": "TS 5.x", "key_features": ["satisfies operator", "const type parameters", "strictNullChecks"]},
        "deprecated": ["namespace modules (use ES modules)", "legacy experimentalDecorators vs ES decorators"],
        "security_risks": ["Runtime input bypassing static types (use Zod/runtime validators)", "Abuse of `any` defeating type safety"],
        "pitfalls": ["Type erasure at runtime", "Unsafe `as` assertions"],
        "build_tools": ["tsc", "tsx", "vitest", "eslint"],
    },
    "swift": {
        "category": "mobile_desktop",
        "paradigm": ["protocol-oriented", "object-oriented", "functional"],
        "typing": "static, strong, value types + optionals",
        "memory": "Automatic Reference Counting (ARC) — watch strong retain cycles",
        "concurrency": "Swift Concurrency (async/await, actors, Sendable, TaskGroup)",
        "versions": {"recommended": "Swift 6", "key_features": ["Strict concurrency checking", "SwiftData", "Macros", "Typed throws"]},
        "deprecated": ["DispatchQueue patterns superseded by Actors/Tasks for new code"],
        "security_risks": ["Force-unwrap (!) crashes", "UnsafePointer misuse"],
        "pitfalls": ["Retain cycles in closures (use [weak self])", "UI updates off @MainActor"],
        "build_tools": ["swiftc", "swift package", "xcodebuild"],
    },
    "sql": {
        "category": "database_query",
        "paradigm": ["declarative", "relational set-based"],
        "typing": "schema-enforced (STRICT tables in SQLite, typed columns in Postgres/MySQL)",
        "memory": "Buffer pools, B-tree / LSM-tree page caches managed by DBMS",
        "concurrency": "MVCC / Locks + ACID isolation levels (Read Committed, Repeatable Read, Serializable)",
        "versions": {"recommended": "ANSI SQL + dialect specifics (SQLite 3.45+, PostgreSQL 16+)", "key_features": ["CTEs (WITH / RECURSIVE)", "Window functions (OVER PARTITION BY)", "JSONB operators"]},
        "deprecated": ["Implicit comma joins without explicit JOIN syntax"],
        "security_risks": ["SQL injection from string concatenation (ALWAYS use parameterized ? / $1 placeholders)"],
        "pitfalls": ["NULL three-valued logic (= NULL vs IS NULL)", "N+1 queries", "Missing indexes on FK/filter columns"],
        "build_tools": ["sqlite3", "psql", "Alembic", "Prisma"],
    },
    "bash": {
        "category": "scripting_automation",
        "paradigm": ["shell command pipeline"],
        "typing": "untyped strings / integer arithmetic $((...))",
        "memory": "Subshell processes & pipes",
        "concurrency": "Background jobs, wait, named pipes",
        "versions": {"recommended": "Bash 5+ / Zsh 5+ (macOS default)", "key_features": ["set -euo pipefail", "arrays", "process substitution"]},
        "deprecated": ["backticks `...` (use $(...))", "[ ... ] where [[ ... ]] is safer"],
        "security_risks": ["Unquoted $var word splitting & globbing", "eval on untrusted strings"],
        "pitfalls": ["macOS default /bin/bash is 3.2 (GPLv2); interactive shell on macOS is Zsh"],
        "build_tools": ["shellcheck", "shfmt"],
    },
}

# Generate baseline structured entries for remaining categories so every language category
# requested in Domain 3 has grounded architectural knowledge (without inventing runtime execution).
_EXTRA_LANGUAGE_SUMMARIES: dict[str, tuple[str, str, str]] = {
    "html": ("web", "Declarative markup (HTML5 semantic tags, ARIA accessibility, DOM tree)", "XSS if untrusted strings injected unescaped"),
    "css": ("web", "Cascading style rules (Flexbox, CSS Grid, custom properties, container queries)", "Specificity wars; prefer logical layout primitives"),
    "jsx": ("web", "JavaScript XML syntax extension compiled to React/UI element calls", "Escape dynamic attrs; key props in lists"),
    "tsx": ("web", "Typed JSX with TypeScript interfaces for props & hooks", "Validate external API props at runtime"),
    "php": ("web", "Server-side dynamic scripting (PHP 8.2+ types, Composer, PDO)", "SQL injection, include path traversal, type juggling"),
    "webassembly": ("web", "Portable sandboxed stack VM binary format (Wasm/WAT) with linear memory", "Linear memory bounds; host/ABI marshaling"),
    "dart": ("mobile_desktop", "Sound null-safe OOP compiled to native ARM/x64 or JS for Flutter", "Isolate message passing (no shared mutable memory)"),
    "kotlin": ("mobile_desktop", "JVM/Multiplatform null-safe OOP + Coroutines structured concurrency", "Platform nullability from Java interop"),
    "objective_c": ("mobile_desktop", "Dynamic message-passing C superset with ARC on Apple platforms", "Selector safety, nil messaging masks logic bugs"),
    "qml": ("mobile_desktop", "Qt declarative UI language with JS bindings and C++/PyQt backend", "Signal binding loops"),
    "zsh": ("scripting_automation", "macOS default shell with rich globbing, arrays, associative maps", "Quote variables safely; setopt differences from bash"),
    "shell": ("scripting_automation", "POSIX sh portable shell subset", "Avoid bashisms for /bin/sh scripts"),
    "powershell": ("scripting_automation", "Object-pipeline shell built on .NET", "Injection in Invoke-Expression"),
    "lua": ("scripting_automation", "Embeddable register-VM dynamic language with 1-based indexing and tables", "Global variables by default unless `local`"),
    "perl": ("scripting_automation", "Text/regex-centric scripting with sigils and CPAN", "Always use `use strict; use warnings;`"),
    "ruby": ("scripting_automation", "Pure OOP scripting with blocks/closures and GC", "Symbol DoS in old versions; YAML.load safety"),
    "applescript": ("scripting_automation", "macOS OSA application automation scripting", "Needs Automation/Accessibility permissions"),
    "postgresql": ("database_query", "MVCC object-relational SQL with JSONB, GiST/GIN indexes, CTEs, window functions", "VACUUM/bloat & lock timeouts"),
    "mysql": ("database_query", "InnoDB clustered-index SQL dialect", "utf8 vs utf8mb4, implicit commits on DDL"),
    "sqlite": ("database_query", "Embedded serverless SQL engine in single file with WAL mode & FTS5", "Write concurrency lock without WAL/busy_timeout"),
    "plsql": ("database_query", "Oracle procedural SQL blocks & cursors", "Bind variables required for cursor cache"),
    "tsql": ("database_query", "SQL Server procedural dialect with transactions & TRY/CATCH", "SARGability in WHERE clauses"),
    "graphql": ("database_query", "Typed API query/mutation language with single endpoint schema", "N+1 resolver queries & depth DoS attacks"),
    "cypher": ("database_query", "Declarative property-graph pattern matching language (Neo4j)", "Unbounded variable-length path traversals"),
    "sparql": ("database_query", "RDF triple-store semantic graph query language", "Cartesian joins across optional patterns"),
    "r": ("scientific_math", "Vectorized statistical computing with data.frame and CRAN packages", "Copy-on-modify memory spikes"),
    "julia": ("scientific_math", "Multiple-dispatch LLVM JIT technical computing language", "Type instability kills JIT specialization"),
    "matlab": ("scientific_math", "Matrix-first numerical computing language (1-based indexing)", "Preallocate arrays to avoid quadratic reallocs"),
    "octave": ("scientific_math", "Open-source MATLAB-compatible numerical computing", "Vectorize inner loops"),
    "wolfram": ("scientific_math", "Symbolic term-rewriting & mathematical computation language", "Evaluate precision bounds"),
    "haskell": ("functional", "Pure lazy statically-typed Hindley-Milner functional language with monads", "Space leaks from lazy thunks (use strict foldl')"),
    "scala": ("functional", "JVM/Native hybrid functional + OOP with pattern matching and implicits/givens", "Binary version incompatibility across major releases"),
    "elixir": ("functional", "Immutable functional language on BEAM Erlang VM (actor model, OTP supervision)", "Do not saturate atoms table dynamically"),
    "erlang": ("functional", "Fault-tolerant telecom-grade actor VM (BEAM) with hot code upgrades", "Unbounded mailbox queues"),
    "clojure": ("functional", "Hosted Lisp on JVM with persistent immutable data structures & STM", "Lazy sequence retention holding head"),
    "fsharp": ("functional", ".NET functional-first ML-family language with discriminated unions", "Interfacing cleanly with nullable C# APIs"),
    "ocaml": ("functional", "Fast native ML functional language with algebraic data types & modules", "Tail recursion for deep lists"),
    "lisp": ("functional", "Homoiconic S-expression family (Common Lisp / Scheme)", "Dynamic vs lexical scope nuances"),
    "assembly": ("systems_hardware", "Low-level CPU instruction mnemonics, registers, calling conventions, stack frames", "ABI alignment, register preservation, no bounds safety"),
    "arm64_assembly": ("systems_hardware", "AArch64 fixed 32-bit RISC instructions (Apple Silicon M-series ABI: x0-x7 args, 16-byte SP align)", "Memory ordering barriers (dmb)"),
    "x86_64_assembly": ("systems_hardware", "64-bit CISC registers (rax, rdi, rsi, rdx), SysV vs Windows ABI, SIMD SSE/AVX", "Red zone & stack alignment"),
    "cuda": ("systems_hardware", "NVIDIA SIMT GPU kernel programming (warps, shared memory, coalesced global loads)", "Warp divergence & bank conflicts"),
    "opencl": ("systems_hardware", "Cross-vendor heterogeneous compute kernels (CPU/GPU/FPGA)", "Work-group size tuning"),
    "metal": ("systems_hardware", "Apple GPU compute & graphics shading language (MSL, unified memory on Apple Silicon)", "Threadgroup memory limits"),
    "verilog": ("systems_hardware", "Hardware description language for RTL synthesis & testbenches", "Blocking (=) vs non-blocking (<=) assignments causing races"),
    "systemverilog": ("systems_hardware", "Extended Verilog with interfaces, assertions, and verification constructs", "Latch inference in incomplete always_comb"),
    "vhdl": ("systems_hardware", "Strongly-typed hardware description language for FPGA/ASIC synthesis", "Signal vs variable update timing"),
    "cobol": ("legacy", "Fixed/free-format business record-processing mainframe language (DECIMAL fixed-point)", "Numeric truncation & EBCDIC encodings"),
    "fortran": ("legacy", "Column-major scientific numerical array language with OpenMP/MPI", "Column-major cache stride ordering"),
    "pascal": ("legacy", "Structured strongly-typed imperative language", "ShortString 255-byte bounds"),
    "basic": ("legacy", "Educational/legacy imperative line or structured BASIC", "Global state & GOTO spaghetti"),
    "json": ("config_infra", "Strict key-value interchange format (no trailing commas or comments)", "Preserve 64-bit integer precision across JS parsers"),
    "yaml": ("config_infra", "Indentation-sensitive structured config (anchors/aliases, multi-doc)", "Norway problem (`no` -> false in YAML 1.1); always safe_load"),
    "toml": ("config_infra", "Explicit typed config standard (pyproject.toml, Cargo.toml)", "Duplicate section table errors"),
    "xml": ("config_infra", "Hierarchical tagged document format with XSD/XPath", "Disable external entity resolution (XXE)"),
    "ini": ("config_infra", "Flat section/key=value configuration format", "No nested lists/type standard across parsers"),
    "markdown": ("config_infra", "Lightweight documentation markup (CommonMark / GFM)", "Sanitize embedded HTML before rendering"),
    "dockerfile": ("config_infra", "Declarative container image layer build instructions", "Pin base digests, multi-stage builds, non-root USER, avoid secrets in layers"),
    "hcl": ("config_infra", "HashiCorp Configuration Language for Terraform infrastructure-as-code", "Never commit state files containing secrets"),
    "makefile": ("config_infra", "Target/dependency build DAG (tab-indented recipes!)", ".PHONY targets and race conditions under -j"),
    "cmake": ("config_infra", "Cross-platform C/C++ meta-build configuration generator", "Target-based modern CMake vs global variables"),
    "protobuf": ("config_infra", "Binary schema evolution format (proto3 field numbers never reused)", "Changing field tags breaks wire compatibility"),
    "openapi": ("config_infra", "Machine-readable HTTP REST API contract specification (v3.0/3.1)", "Keep schema synced with FastAPI/server validators"),
}

# ── CS, Database, Distributed Systems, Security, Performance Knowledge ─────────

_CS_SYSTEM_TOPICS: dict[str, dict[str, Any]] = {
    "databases": {
        "engines_19": [
            "PostgreSQL", "MySQL", "MariaDB", "SQLite", "Oracle", "SQL Server",
            "MongoDB", "Redis", "Cassandra", "DynamoDB", "Elasticsearch",
            "ClickHouse", "DuckDB", "Snowflake", "BigQuery", "Neo4j",
            "TimescaleDB", "InfluxDB", "Qdrant/Vector DB",
        ],
        "core_concepts": {
            "acid": "Atomicity (all-or-nothing), Consistency (invariants/constraints), Isolation (concurrent tx visibility), Durability (WAL/fsync).",
            "isolation_levels": ["Read Uncommitted (dirty reads)", "Read Committed (non-repeatable reads)", "Repeatable Read (phantom reads possible unless MVCC snapshot)", "Serializable (strictest, SSI or 2PL)"],
            "normalization": ["1NF (atomic columns)", "2NF (no partial key dependency)", "3NF (no transitive non-key dependency)", "BCNF (every determinant is a candidate key)"],
            "indexing": {"B+ Tree": "Range & equality O(log N) balanced disk/page index", "LSM Tree": "High write throughput append+compaction (RocksDB/Cassandra)", "Hash Index": "O(1) equality only", "GIN/Inverted": "Full-text / JSONB / array search", "HNSW": "Approximate nearest-neighbor vector search"},
            "replication_sharding": "Leader-follower async vs sync replication, consistent hashing for horizontal partitioning, read replicas vs CQRS.",
        },
    },
    "distributed_systems": {
        "cap_pacelc": "Under partition (P), choose Consistency (CP) or Availability (AP); Else (E) trade Latency (L) vs Consistency (C).",
        "consensus": "Raft (leader election + replicated log quorum) and Multi-Paxos require (N/2 + 1) quorum.",
        "resilience_patterns": ["Circuit Breaker (Closed -> Open -> Half-Open)", "Idempotency Keys", "Exponential Backoff + Full Jitter", "Transactional Outbox", "Rate Limiting (Token Bucket / Sliding Window)", "Consistent Hashing with virtual nodes"],
    },
    "os_architecture_networking": {
        "os": ["Virtual memory, page tables, TLB, copy-on-write fork", "Process vs thread vs coroutine scheduling", "Deadlock Coffman conditions (mutual exclusion, hold-and-wait, no preemption, circular wait)", "Syscalls & user/kernel context switch"],
        "cpu_memory": ["L1 (~1ns) < L2 (~4ns) < L3 (~15ns) < RAM (~80ns) < NVMe (~20us)", "False sharing on 64-byte cache lines", "Branch misprediction penalty"],
        "networking": ["TCP 3-way handshake, congestion control, head-of-line blocking", "TLS 1.3 1-RTT handshake", "HTTP/2 multiplexing vs HTTP/3 QUIC", "DNS resolution, Load balancing L4 vs L7, WebSockets vs SSE vs gRPC"],
    },
    "hft_low_latency_research": {
        "note": "Conceptual architecture & systems optimization patterns (read-only research; Sierra financial policy prevents live order execution).",
        "patterns": ["Lock-free SPSC Ring Buffer (cache-line padded head/tail)", "Zero-copy parsing / memory-mapped IPC", "Preallocated object pools (avoiding hot-path malloc/GC pauses)", "SIMD vectorized indicators", "SoA (Structure of Arrays) over AoS for cache prefetching"],
    },
    "security_owasp": {
        "owasp_top_10_checks": [
            "Broken Access Control (IDOR, missing authz checks)",
            "Cryptographic Failures (MD5/SHA1 for passwords; prefer Argon2/bcrypt + AES-GCM/ChaCha20-Poly1305)",
            "Injection (SQLi, shell command injection, SSTI, prompt injection from untrusted data)",
            "Insecure Design & SSRF",
            "Security Misconfiguration (debug=True in prod, CORS *, hardcoded credentials)",
            "Deserialization (pickle/yaml.unsafe_load)",
        ],
    },
}

_STATIC_LIBRARY_CATALOG: dict[str, dict[str, Any]] = {
    "fastapi": {"ecosystem": "python", "purpose": "Typed async REST API framework built on Starlette & Pydantic", "notes": "Use Depends() for DI, Annotated schemas, async endpoints for I/O or sync def for threadpool"},
    "pydantic": {"ecosystem": "python", "purpose": "Runtime data validation & settings via Python type hints (v2 uses pydantic-core Rust engine)", "notes": "v2 replaces .dict()/.parse_obj() with .model_dump()/.model_validate()"},
    "numpy": {"ecosystem": "python", "purpose": "Vectorized N-dimensional homogeneous arrays & BLAS linear algebra", "notes": "Avoid Python loops over ndarrays; watch float32 vs float64 precision"},
    "pandas": {"ecosystem": "python", "purpose": "Tabular DataFrame/Series time-series and ETL library", "notes": "Prefer vectorized ops / .loc over iterrows(); watch SettingWithCopyWarning / CoW in 2.x"},
    "react": {"ecosystem": "javascript", "purpose": "Component UI library with virtual DOM and hooks", "notes": "Respect Rules of Hooks; keys must be stable unique IDs, not array indexes for dynamic lists"},
    "nextjs": {"ecosystem": "javascript", "purpose": "Full-stack React framework (App Router Server/Client Components, SSR, API routes)"},
    "express": {"ecosystem": "nodejs", "purpose": "Minimalist HTTP middleware/router for Node.js"},
    "quantlib": {"ecosystem": "scientific", "purpose": "Quantitative finance library (also integrated in Sierra's core/quant_* modules — inspect existing quant_math first)"},
    "tokio": {"ecosystem": "rust", "purpose": "Multi-threaded async runtime for Rust networking & tasks"},
    "gin": {"ecosystem": "go", "purpose": "High-throughput HTTP web framework for Go"},
    "spring_boot": {"ecosystem": "java", "purpose": "Opinionated production framework on Spring DI, WebMVC/WebFlux, JPA"},
    "flutter": {"ecosystem": "mobile_desktop", "purpose": "Cross-platform Skia/Impeller UI framework in Dart (Riverpod/BLoC state management)"},
    "swiftui": {"ecosystem": "mobile_desktop", "purpose": "Apple declarative UI framework with @State/@Observable property wrappers"},
}


def get_language_knowledge(language: str) -> dict[str, Any]:
    """Return structured, version-aware knowledge for any supported or custom language."""
    lang = normalize_language(language)
    if not lang:
        return {"status": "error", "message": "Provide a programming language name."}

    if lang in _LANG_PROFILES:
        return {"status": "ok", "language": lang, "verified": True, **_LANG_PROFILES[lang]}

    if lang in _EXTRA_LANGUAGE_SUMMARIES:
        cat, summary, risk = _EXTRA_LANGUAGE_SUMMARIES[lang]
        return {
            "status": "ok",
            "language": lang,
            "category": cat,
            "summary": summary,
            "key_risks": [risk],
            "verified": True,
        }

    # Check dynamic custom registry
    from core.prog_env import _load_custom_languages
    custom = _load_custom_languages()
    if lang in custom:
        return {"status": "ok", "language": lang, "verified": True, "custom": True, **custom[lang]}

    return {
        "status": "not_indexed",
        "language": lang,
        "supported_categories": LANGUAGE_CATEGORIES,
        "message": f"Language '{language}' is not in the built-in catalog yet; register dynamically with register_custom_language().",
    }


def lookup_library(library_name: str, symbol: str | None = None) -> dict[str, Any]:
    """Retrieve verified library metadata & exact live signatures (no fabricated APIs!)."""
    lib = (library_name or "").strip()
    if not lib:
        return {"status": "error", "message": "Provide a library or module name."}

    norm_pkg = lib.lower().replace("_", "-")
    live_version: str | None = None
    live_meta: dict[str, Any] = {}

    try:
        dist = importlib.metadata.distribution(norm_pkg)
        live_version = dist.version
        live_meta = {
            "name": dist.metadata.get("Name"),
            "version": dist.version,
            "summary": dist.metadata.get("Summary"),
            "license": dist.metadata.get("License"),
            "requires_python": dist.metadata.get("Requires-Python"),
        }
    except importlib.metadata.PackageNotFoundError:
        pass

    # Live Python module inspection (exact truth from installed module!)
    live_module_info: dict[str, Any] | None = None
    symbol_info: dict[str, Any] | None = None
    mod_name = lib.replace("-", "_")
    try:
        mod = importlib.import_module(mod_name)
        public_attrs = [a for a in dir(mod) if not a.startswith("_")][:40]
        live_module_info = {
            "imported": True,
            "module": mod.__name__,
            "file": getattr(mod, "__file__", None),
            "version": getattr(mod, "__version__", live_version),
            "sample_exports": public_attrs,
        }
        if symbol:
            if hasattr(mod, symbol):
                obj = getattr(mod, symbol)
                try:
                    sig = str(inspect.signature(obj))
                except Exception:
                    sig = None
                doc = inspect.getdoc(obj) or ""
                symbol_info = {
                    "symbol": symbol,
                    "exists": True,
                    "type": type(obj).__name__,
                    "signature": sig,
                    "doc_excerpt": doc[:600],
                    "verification_status": "verified_live_introspection",
                }
            else:
                symbol_info = {
                    "symbol": symbol,
                    "exists": False,
                    "verification_status": "not_found_in_installed_module",
                    "warning": f"Symbol '{symbol}' does NOT exist on installed module '{mod_name}' ({live_version or 'stdlib'}).",
                }
    except Exception:
        live_module_info = {"imported": False}

    static_entry = _STATIC_LIBRARY_CATALOG.get(lib.lower())
    if live_version or (live_module_info and live_module_info.get("imported")):
        return {
            "status": "ok",
            "library": lib,
            "installed": True,
            "verification_status": "verified_installed",
            "metadata": live_meta or None,
            "live_module": live_module_info,
            "symbol_inspection": symbol_info,
            "guidance": static_entry,
        }

    if static_entry:
        return {
            "status": "ok",
            "library": lib,
            "installed": False,
            "verification_status": "catalog_reference_only",
            "symbol_inspection": {"symbol": symbol, "exists": None, "verification_status": "cannot_verify_uninstalled"} if symbol else None,
            "guidance": static_entry,
            "note": f"'{lib}' is not installed in the active Python venv; do not claim exact runtime signatures without installing or reading target repo manifest.",
        }

    return {
        "status": "unverified",
        "library": lib,
        "installed": False,
        "verification_status": "not_found",
        "message": f"'{lib}' is neither installed locally nor in the static library directory. Refuse to invent APIs.",
    }


def query_cs_domain(topic: str) -> dict[str, Any]:
    """Query CS fundamentals, Databases (19 engines), Distributed Systems, HFT architecture, or Security."""
    q = (topic or "").strip().lower()
    if not q:
        return {"status": "ok", "domains": list(_CS_SYSTEM_TOPICS.keys())}
    for key, data in _CS_SYSTEM_TOPICS.items():
        if q in key or key in q or any(tok in q for tok in key.split("_")):
            return {"status": "ok", "domain": key, "content": data}
    if any(tok in q for tok in ("sql", "db", "acid", "index", "postgres", "redis", "mongo", "shard", "normal")):
        return {"status": "ok", "domain": "databases", "content": _CS_SYSTEM_TOPICS["databases"]}
    if any(tok in q for tok in ("cap", "raft", "consensus", "circuit", "idempoten", "hash")):
        return {"status": "ok", "domain": "distributed_systems", "content": _CS_SYSTEM_TOPICS["distributed_systems"]}
    if any(tok in q for tok in ("owasp", "xss", "inject", "crypto", "security")):
        return {"status": "ok", "domain": "security_owasp", "content": _CS_SYSTEM_TOPICS["security_owasp"]}
    if any(tok in q for tok in ("hft", "latency", "ring buffer", "lock-free", "simd")):
        return {"status": "ok", "domain": "hft_low_latency_research", "content": _CS_SYSTEM_TOPICS["hft_low_latency_research"]}
    return {"status": "ok", "domain": "all", "content": _CS_SYSTEM_TOPICS}


def teach_concept(topic: str, *, level: str = "intermediate", language: str = "python") -> dict[str, Any]:
    """Structured beginner/intermediate/advanced programming teaching guide."""
    lvl = level if level in ("beginner", "intermediate", "advanced") else "intermediate"
    lang_info = get_language_knowledge(language)
    cs_info = query_cs_domain(topic)
    return {
        "status": "ok",
        "topic": topic,
        "level": lvl,
        "language": normalize_language(language),
        "teaching_structure": {
            "beginner": ["Intuition & everyday analogy", "Minimal runnable 5-line example", "Common beginner mistake & how to spot it"],
            "intermediate": ["Core mechanics & memory/execution model", "Trade-offs vs alternatives", "Small dry-run trace + unit test"],
            "advanced": ["Edge cases, concurrency/memory invariants, asymptotic & cache complexity", "Production failure modes", "Benchmarks & compiler/runtime behavior"],
        }[lvl],
        "language_context": lang_info if lang_info.get("status") == "ok" else None,
        "domain_context": cs_info.get("content"),
    }
