#!/usr/bin/env python3
"""Deterministic bloat gate for Cognithor merges.

Usage:
    python3 scripts/bloat_check.py <survivor_app_id> <deleted_csv> [base_ref]

    <survivor_app_id>  apps/<id>/ of the enriched survivor
    <deleted_csv>      comma-separated app ids the merge deleted (empty if SPEC-only)
    [base_ref]         git ref to compare against (default: HEAD)

Budgets (rationale: today's baselines are handler median 513 LOC / p90 728,
params median 9 / p90 13 / max 18; survivors must be at or better than p90):
    MODES_MAX   = 8    # distinct mode/stage enum values in survivor manifest
    PARAMS_MAX  = 14   # entries in survivor manifest parameters[]
    HANDLER_MAX = 900  # lines in survivor handler.py
    DELETED_MIN = 2    # folded app dirs that must be gone
    NET_MIN     = 1    # deleted_created must shrink the catalog by >= 1

Also enforced: no new third-party imports (stdlib + requirements.txt only),
SPEC-only changes (no app dirs touched) auto-PASS.

Prints one line per check plus a final  BLOAT: PASS  /  BLOAT: FAIL  line.
Exit code 0 on PASS, 1 on FAIL.
"""

import ast
import os
import subprocess
import sys

MODES_MAX = 8
PARAMS_MAX = 14
HANDLER_MAX = 900
DELETED_MIN = 2
NET_MIN = 1

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def git(*args):
    r = subprocess.run(["git", "-C", REPO, *args], capture_output=True, text=True)
    return r.stdout.strip()


def load_manifest(app_id):
    path = os.path.join(REPO, "apps", app_id, "manifest.py")
    tree = ast.parse(open(path).read())
    for node in tree.body:
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", None) == "MANIFEST":
            return ast.literal_eval(node.value)
    raise ValueError(f"no MANIFEST in {path}")


def allowed_third_party():
    req = os.path.join(REPO, "requirements.txt")
    names = set()
    for line in open(req):
        line = line.strip().lower()
        if line and not line.startswith("#"):
            names.add(line.split("==")[0].split(">=")[0].split("[")[0].strip().replace("-", "_"))
    return names


def main():
    if len(sys.argv) < 3:
        print("usage: bloat_check.py <survivor_app_id> <deleted_csv> [base_ref]")
        return 2
    survivor, deleted_csv = sys.argv[1], sys.argv[2]
    base = sys.argv[3] if len(sys.argv) > 3 else "HEAD"
    ok = True

    def check(name, passed, detail):
        nonlocal ok
        print(f"[{'PASS' if passed else 'FAIL'}] {name}: {detail}")
        ok = ok and passed

    surv_dir = os.path.join(REPO, "apps", survivor)
    if not os.path.isdir(surv_dir):
        print(f"[FAIL] survivor dir missing: apps/{survivor}")
        print("BLOAT: FAIL")
        return 1

    # SPEC-only change (no app dirs touched vs base)? auto-PASS.
    changed = git("diff", "--name-only", base, "--", "apps/") or ""
    touched = [l for l in changed.splitlines() if l.startswith("apps/")]
    deleted = [d for d in deleted_csv.split(",") if d.strip()]
    if not touched and not deleted:
        print("[PASS] SPEC-only change: no app dirs touched")
        print("BLOAT: PASS")
        return 0

    try:
        man = load_manifest(survivor)
    except Exception as e:  # noqa: BLE001
        print(f"[FAIL] manifest unparsable: {e}")
        print("BLOAT: FAIL")
        return 1

    params = man.get("parameters", [])
    modes = 1
    for p in params:
        enum = p.get("enum") if isinstance(p, dict) else None
        if enum:
            modes = max(modes, len(enum))
    check("modes<=8", modes <= MODES_MAX, f"{modes} mode values (max {MODES_MAX})")
    check("params<=14", len(params) <= PARAMS_MAX, f"{len(params)} params (max {PARAMS_MAX})")

    hpath = os.path.join(surv_dir, "handler.py")
    loc = sum(1 for _ in open(hpath))
    check("handler<=900LOC", loc <= HANDLER_MAX, f"{loc} lines (max {HANDLER_MAX})")

    # No new third-party imports.
    stdlib = set(sys.stdlib_module_names)
    allowed = allowed_third_party()
    bad = set()
    htree = ast.parse(open(hpath).read())
    for node in ast.walk(htree):
        if isinstance(node, ast.Import):
            for a in node.names:
                bad |= {a.name.split(".")[0]} - stdlib - allowed - {"apps", "core"}
        elif isinstance(node, ast.ImportFrom) and node.module:
            top = node.module.split(".")[0]
            if top not in stdlib and top not in allowed and top not in {"apps", "core"}:
                bad.add(top)
    check("no-new-deps", not bad, f"offending imports: {sorted(bad)}" if bad else "stdlib+requirements only")

    gone = [d for d in deleted if not os.path.isdir(os.path.join(REPO, "apps", d))]
    is_new = not git("ls-files", f"apps/{survivor}/")
    created = 1 if is_new else 0
    net = len(gone) - created
    check("deleted>=2", len(gone) >= DELETED_MIN, f"{len(gone)} dirs gone: {gone}")
    check("net-decrease>=1", net >= NET_MIN, f"deleted={len(gone)} created={created} net={net}")

    print(f"BLOAT: {'PASS' if ok else 'FAIL'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
