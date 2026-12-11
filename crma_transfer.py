"""
Transfer CRM Analytics dashboards between orgs (engine for /transfer-assets --kind crma).

  package  — read-only on the source: dashboards + the datasets they read (fields, XMD, row count)
  plan     — read-only on both orgs: what would be created, reused, renamed or blocked, plus warnings
  run      — target only: app (folder) → datasets (rows + user XMD) → dashboards → verify
  verify   — read-only: row counts and measure sums match, every saql step runs in the target
  remove   — deletes only what the checkpoint says this transfer created

Checkpoint: demos/{slug}/{slug}_transfer_checkpoint.json (same file as the Tableau Next transfer, "kind": "crma").
Findings behind every rule here: demos/crma_transfer_spike/FINDINGS.md
"""

import copy
import csv
import html
import io
import json
import os
import re
import sys
import time
from decimal import Decimal

import aio_http as requests

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

from transfer_assets import (Org, AuthError, TransferError, _log, _step,  # noqa: F401
                             demo_dir, load_cp, save_cp)
import crma_uploader as cu
import crma_dashboard_builder as cdb

API = "v66.0"
PAGE = 50_000                 # rows per SAQL read (100,000 is accepted; this leaves headroom)
DEFAULT_MAX_ROWS = 2_000_000
LOAD_RETRIES = 30             # a cold dataset answers 503 / 308 "recovering your data"
ID_RE = re.compile(r"\b0F[bc][A-Za-z0-9]{12,15}\b")
# Keys a re-POST of a dashboard / user XMD GET rejects (spike findings 2, 7)
XMD_READONLY = ("createdBy", "createdDate", "lastModifiedBy", "lastModifiedDate", "url", "language", "type", "dataset")


# ── HTTP ──────────────────────────────────────────────────────────────────────

def wave(org, method, path, **kw):
    """`/services/data/v66.0/wave/{path}` with the org's token. Waits out the cold-dataset 503."""
    r = None
    for _ in range(LOAD_RETRIES):
        r = requests.request(method, f"{org.instance}/services/data/{API}/wave/{path}",
                             headers=org.headers(), timeout=300, **kw)
        if r.status_code == 503 and "308" in r.text:
            time.sleep(20)
            continue
        return r
    return r


def _ok(r, what):
    if not r.ok:
        try:
            msg = "; ".join(e.get("message", "") for e in r.json()) if isinstance(r.json(), list) else r.text[:300]
        except ValueError:
            msg = r.text[:300]
        raise TransferError(f"{what} failed ({r.status_code}): {msg}")
    return r


def saql(org, query):
    r = _ok(wave(org, "POST", "query", json={"query": query}), "A CRM Analytics query")
    return r.json()["results"]["records"]


def _paged(org, path, key):
    out, url = [], f"{path}{'&' if '?' in path else '?'}pageSize=200"
    while url:
        j = _ok(wave(org, "GET", url), f"Listing {key}").json()
        out.extend(j.get(key, []))
        nxt = j.get("nextPageUrl")
        url = nxt.split("/wave/", 1)[1] if nxt and "/wave/" in nxt else None
    return out


# ── list ──────────────────────────────────────────────────────────────────────

def list_dashboards(org):
    """[{id, name, label, folder, managed, lastModified}], managed = installed from a template/app."""
    out = []
    for d in _paged(org, "dashboards", "dashboards"):
        out.append({"id": d["id"], "name": d["name"], "label": html.unescape(d.get("label") or d["name"]),
                    "folder": {"id": (d.get("folder") or {}).get("id"),
                               "label": html.unescape((d.get("folder") or {}).get("label") or "")},
                    "managed": bool(d.get("templateSourceId")), "template": d.get("templateSourceId") or "",
                    "lastModified": d.get("lastModifiedDate", "")})
    return out


# ── refs: what a dashboard state points at ────────────────────────────────────

_LOAD_RE = re.compile(r'load\s+\\*"([^"\\]+)\\*"')


def _step_query_strings(step):
    q = step.get("query")
    if isinstance(q, dict):
        q = q.get("query")
    return html.unescape(q) if isinstance(q, str) else ""


def refs(state):
    """Every dataset, link, component and image a dashboard state references.
    {datasets: {name_or_id,...}, links: [{type, target}], components: [...], images: int}"""
    ds, links, comps, images = set(), [], set(), 0
    for st in (state.get("steps") or {}).values():
        for d in st.get("datasets") or []:
            ds.add(d.get("name") or d.get("id"))
        q = st.get("query")
        if isinstance(q, dict):
            for so in q.get("sources") or []:
                if so.get("name"):
                    ds.add(so["name"])
        for m in _LOAD_RE.findall(_step_query_strings(st)):
            ds.add(m.split("/")[0] if m.startswith("0Fb") else m)
    for f in state.get("filters") or []:
        d = f.get("dataset") if isinstance(f, dict) else None
        if isinstance(d, dict) and (d.get("name") or d.get("id")):
            ds.add(d.get("name") or d.get("id"))
        elif isinstance(d, str):
            ds.add(d)
    for w in (state.get("widgets") or {}).values():
        p = w.get("parameters") or {}
        t = w.get("type")
        if t == "link":
            dest = p.get("destinationLink") or {}
            links.append({"type": p.get("destinationType"), "target": dest.get("name") or dest.get("id") or ""})
        elif t == "component":
            src = (p.get("source") or {})
            if src.get("type") == "lightningComponent" and src.get("name"):
                comps.add(src["name"])
        elif t == "image":
            images += 1
    return {"datasets": sorted(x for x in ds if x), "links": links, "components": sorted(comps), "images": images}


# ── dataset fields (from the main XMD) ────────────────────────────────────────

def dataset_fields(xmd):
    """[(name, label, type, extra)] for the columns to copy; derived date parts are skipped."""
    derived, dates = set(), []
    for d in xmd.get("dates") or []:
        f = d.get("fields") or {}
        derived |= {v for k, v in f.items() if k != "fullField"}
        dates.append(d)
    date_names = {d["fields"]["fullField"] for d in dates if (d.get("fields") or {}).get("fullField")}
    out = []
    for d in dates:
        full = (d.get("fields") or {}).get("fullField")
        if full:
            out.append((full, d.get("label") or full, "Date", {"format": d.get("format") or "yyyy-MM-dd"}))
    for f in xmd.get("dimensions") or []:
        n = f["field"]
        if n in derived or n in date_names:
            continue
        out.append((n, f.get("label") or n, "Text", {"multi": bool(f.get("isMultiValue"))}))
    for f in xmd.get("measures") or []:
        n = f["field"]
        if n in derived:
            continue
        out.append((n, f.get("label") or n, "Numeric",
                    {"scale": (f.get("format") or {}).get("decimalDigits", 4)}))
    return out


def _upload_fields(fields):
    out = []
    for n, label, typ, extra in fields:
        if typ == "Date":
            out.append(cu.build_field(n, label, "Date", format=extra["format"]))
        elif typ == "Numeric":
            out.append(cu.build_field(n, label, "Numeric", precision=18, scale=extra.get("scale", 4)))
        else:
            out.append(cu.build_field(n, label, "Text"))
    return out


# ── package (source, read-only) ───────────────────────────────────────────────

def _dataset_info(org, key):
    """Dataset GET by name or id → everything the plan and the copy need (no rows)."""
    r = wave(org, "GET", f"datasets/{key}")
    if not r.ok:
        return None
    d = r.json()
    v = d.get("currentVersionId")
    xmd = _ok(wave(org, "GET", f"datasets/{d['id']}/versions/{v}/xmds/main"), f"Reading {d['name']}'s fields").json()
    user = wave(org, "GET", f"datasets/{d['id']}/versions/{v}/xmds/user")
    ver = wave(org, "GET", f"datasets/{d['id']}/versions/{v}")
    return {"id": d["id"], "name": d["name"], "label": d.get("label") or d["name"], "version": v,
            "type": d.get("datasetType") or "default", "rows": d.get("currentVersionTotalRowCount") or 0,
            "connector": (xmd.get("dataset") or {}).get("connector") or "",
            "fields": dataset_fields(xmd), "system_fields": sorted(
                {f["field"] for k in ("dimensions", "measures") for f in xmd.get(k, [])}),
            "multi_value": [f["field"] for f in xmd.get("dimensions", []) if f.get("isMultiValue")],
            "xmd_user": user.json() if user.ok else {},
            "predicate": (ver.json().get("predicate") if ver.ok else None) or ""}


def package(org, dashboard_ids, slug, on_progress=None):
    """Read each dashboard and the datasets it reads. Saves demos/{slug}/crma_package.json."""
    pkg = {"dashboards": {}, "datasets": {}, "source_instance": org.instance}
    for did in dashboard_ids:
        d = _ok(wave(org, "GET", f"dashboards/{did}"), "Reading the dashboard").json()
        st = d.get("state") or {}
        rf = refs(st)
        pkg["dashboards"][did] = {
            "id": did, "name": d["name"], "label": html.unescape(d.get("label") or d["name"]),
            "description": d.get("description") or "", "folder": d.get("folder") or {},
            "managed": bool(d.get("templateSourceId")), "template": d.get("templateSourceId") or "",
            "state": st, "refs": rf}
        _log(on_progress, f"  read dashboard {d['name']} ({len(rf['datasets'])} dataset(s))")
        for key in rf["datasets"]:
            if any(key in (v["name"], v["id"]) for v in pkg["datasets"].values()):
                continue
            info = _dataset_info(org, key)
            if info is None:
                pkg["dashboards"][did].setdefault("missing", []).append(key)
                continue
            pkg["datasets"][info["name"]] = info
    json.dump(pkg, open(os.path.join(demo_dir(slug), "crma_package.json"), "w"), indent=1, default=str)
    return pkg


# ── target lookups ────────────────────────────────────────────────────────────

def _created(cp):
    return cp.setdefault("created", {"folders": [], "datasets": [], "dashboards": [], "lenses": []})


def find_dataset(org, name):
    r = wave(org, "GET", "datasets", params={"q": name, "pageSize": 200})
    for d in (r.json().get("datasets", []) if r.ok else []):
        if d.get("name") == name:
            return d
    return None


def pick_dataset_name(org, name, cp):
    """(target_name, action). Never writes over a dataset this transfer didn't create (collision guard)."""
    ours = set(_created(cp)["datasets"])
    ex = find_dataset(org, name)
    if ex is None:
        return name, "create + copy rows"
    if ex["id"] in ours:
        return name, "update rows (this transfer)"
    i = 1
    while True:
        cand = f"{name}_copy" + ("" if i == 1 else str(i))
        ex = find_dataset(org, cand)
        if ex is None:
            return cand, f"copy as {cand}"
        if ex["id"] in ours:
            return cand, f"update rows (this transfer)"
        i += 1


def find_dashboard(org, name):
    return next((d for d in list_dashboards(org) if d["name"] == name), None)


def find_folder(org, label):
    for f in _paged(org, f"folders?q={requests.utils.quote(label)}", "folders"):
        if html.unescape(f.get("label") or "") == label:
            return f
    return None


def folder_name(label):
    n = re.sub(r"\W+", "_", label).strip("_") or "AIO_Transfer"
    return n if n[0].isalpha() else "A_" + n


# ── plan (read-only) ──────────────────────────────────────────────────────────

def analyze(pkg, tgt=None, keep_predicates=False, max_rows=DEFAULT_MAX_ROWS):
    """Warnings and blockers for a package; `tgt` (an Org) adds the LWC check."""
    warns, blocked = [], []
    for d in pkg["dashboards"].values():
        n = d["label"]
        if d["managed"]:
            blocked.append(f"{n}: this is a managed CRM Analytics app ({d['template']}). Its data comes from recipes "
                           "over CRM records, so copying it would give a static snapshot that doesn't match the "
                           "target's CRM. Install the app in the target org instead (or use Update Rev Intel).")
        for m in d.get("missing", []):
            blocked.append(f"{n}: reads dataset {m}, which can't be found in the source.")
        for c in d["refs"]["components"]:
            if tgt is not None:
                r = requests.get(f"{tgt.instance}/services/data/{API}/tooling/query", headers=tgt.headers(),
                                 params={"q": f"SELECT DeveloperName FROM LightningComponentBundle WHERE DeveloperName = '{c.split('__')[-1]}'"},
                                 timeout=60)
                if r.ok and r.json().get("totalSize", 0):
                    continue
            warns.append(f"{n}: widget uses the LWC {c}, which the target doesn't have; it will show as an error until you deploy it.")
        if d["refs"]["images"]:
            warns.append(f"{n}: {d['refs']['images']} image widget(s). Uploaded CRM Analytics images must be uploaded in the target.")
        for l in d["refs"]["links"]:
            if l["target"] and l["target"] not in pkg["dashboards"] and l["target"] not in {x["name"] for x in pkg["dashboards"].values()}:
                warns.append(f"{n}: a link widget points at {l['type']} {l['target']}, which isn't in this transfer. It's left as it is.")
    for ds in pkg["datasets"].values():
        n = ds["name"]
        if ds["type"] != "default":
            blocked.append(f"{n}: a {ds['type']} dataset ({ds['connector']}). Only plain datasets can be copied.")
        elif ds["connector"] == "datapool":
            warns.append(f"{n}: written by a recipe or dataflow. The copy is a static snapshot of its rows; it won't refresh.")
        if ds["multi_value"]:
            warns.append(f"{n}: has multi-value fields ({', '.join(ds['multi_value'][:4])}); copying them isn't verified.")
        if ds["predicate"]:
            warns.append(f"{n}: security predicate " + ("copied" if keep_predicates else "not copied") + f": {ds['predicate']}")
        if ds["rows"] > max_rows:
            blocked.append(f"{n}: {ds['rows']:,} rows is over the {max_rows:,} row cap (pass --max-rows to allow it).")
        if any(a.get("customActions") or a.get("salesforceActions") for a in
               (ds["xmd_user"].get("dimensions") or []) if isinstance(a, dict)):
            warns.append(f"{n}: record actions in the XMD need the same quick actions in the target.")
    return {"warnings": warns, "blocked": blocked}


def plan(source, target, dashboard_ids, slug, app_label, keep_predicates=False, max_rows=DEFAULT_MAX_ROWS,
         on_progress=None):
    src, tgt = Org(source), Org(target)
    cp = load_cp(slug)
    _step(on_progress, "package", "Reading the dashboards in the source")
    pkg = package(src, dashboard_ids, slug, on_progress)
    _step(on_progress, "package", done=True)
    _step(on_progress, "target", "Checking the target org")
    out = {"kind": "crma", "source": src.label, "target": tgt.label, "app": {"label": app_label}, "datasets": [], "dashboards": []}
    a = analyze(pkg, tgt, keep_predicates, max_rows)
    fo = find_folder(tgt, app_label)
    if fo and fo["id"] not in _created(cp)["folders"]:
        a["blocked"].append(f"An app named {app_label} already exists in the target. Pick another name.")
    out["app"]["action"] = "reuse (this transfer's)" if fo else "create"
    for name, ds in pkg["datasets"].items():
        done = (cp.get("datasets") or {}).get(name, {})
        tn, action = (done["target_name"], "already transferred") if done.get("done") else pick_dataset_name(tgt, name, cp)
        out["datasets"].append({"name": name, "target_name": tn, "action": action, "rows": ds["rows"],
                                "fields": len(ds["fields"])})
    for did, d in pkg["dashboards"].items():
        ex = find_dashboard(tgt, d["name"])
        mine = (cp.get("deployed") or {}).get(did, {}).get("target_id")
        if ex is None:
            act = "create"
        elif ex["id"] in _created(cp)["dashboards"] or ex["id"] == mine:
            act = "update in place"
        else:
            act = "blocked"
            a["blocked"].append(f"{d['label']}: the target already has a dashboard named {d['name']} that this "
                                "transfer didn't create. Rename or delete it in the target first.")
        out["dashboards"].append({"id": did, "name": d["name"], "label": d["label"], "action": act})
    out.update(a)
    _step(on_progress, "target", done=True)
    return out


# ── datasets: read rows, upload, XMD ──────────────────────────────────────────

def _unique_key(org, ref, fields, rows):
    """A field whose values are all different, to order paging by; else every field."""
    for n, _, typ, _ in fields:
        if typ != "Text":
            continue
        r = saql(org, f"q = load \"{ref}\";\nq = group q by all;\nq = foreach q generate unique('{n}') as 'u';")
        if r and r[0]["u"] == rows:
            return [n]
    return [n for n, *_ in fields]


def _cell(v):
    if v is None:
        return ""
    if isinstance(v, float):
        return format(Decimal(repr(v)), "f")
    return str(v)


def read_rows(org, ds, path, on_progress=None):
    """Page every row of a dataset through SAQL into a CSV file; returns the row count."""
    ref = f"{ds['id']}/{ds['version']}"
    names = [f[0] for f in ds["fields"]]
    sel = ", ".join(f"'{n}' as '{n}'" for n in names)
    order = ", ".join(f"'{n}' asc" for n in _unique_key(org, ref, ds["fields"], ds["rows"]))
    n, off = 0, 0
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(names)
        while True:
            recs = saql(org, f'q = load "{ref}";\nq = foreach q generate {sel};\n'
                             f'q = order q by ({order});\nq = offset q {off};\nq = limit q {PAGE};')
            for r in recs:
                w.writerow([_cell(r.get(c)) for c in names])
            n += len(recs)
            off += PAGE
            _log(on_progress, f"    read {n:,} / {ds['rows']:,} rows")
            if len(recs) < PAGE:
                return n


def copy_user_xmd(tgt, dataset_id, version, xmd_user, on_progress=None):
    """Labels, formats and member colours. Only fields the target's system XMD has (errorCode 291 otherwise)."""
    main = _ok(wave(tgt, "GET", f"datasets/{dataset_id}/versions/{version}/xmds/main"), "Reading the new dataset").json()
    have = {f["field"] for k in ("dimensions", "measures") for f in main.get(k, [])}
    body = {k: v for k, v in (xmd_user or {}).items() if k not in XMD_READONLY}
    for k in ("dimensions", "measures"):
        body[k] = [f for f in body.get(k, []) if f.get("field") in have]
    if not any(body.get(k) for k in ("dimensions", "measures", "dates", "derivedDimensions", "derivedMeasures")):
        return False
    r = wave(tgt, "PUT", f"datasets/{dataset_id}/versions/{version}/xmds/user", json=body)
    if not r.ok:
        _log(on_progress, f"    user XMD not copied ({r.status_code}): {r.text[:200]}")
    return r.ok


# ── dashboards: rewrite the state for the target ─────────────────────────────

def _rename_in_query(text, mapping):
    """`load "<name>"` / `load "<id>/<version>"` (also inside escaped JSON) → `load "<target name>"`."""
    def sub(m):
        key = m.group(2)
        key = key.split("/")[0] if key.startswith("0Fb") and "/" in key else key
        return m.group(1) + mapping.get(key, m.group(2)) + m.group(3)
    return re.sub(r'(load\s+\\*")([^"\\]+)(\\*")', sub, text)


def _walk(o, fn):
    if isinstance(o, dict):
        for k in list(o):
            o[k] = _walk(o[k], fn)
        return o
    if isinstance(o, list):
        return [_walk(x, fn) for x in o]
    return fn(o)


def rewrite_state(state, ds_map, id_map):
    """Source state → state to POST. ds_map {source name or id: {id, name}}; id_map {source id: target id}.
    Pure: no network."""
    st = copy.deepcopy(state)
    names = {k: v["name"] for k, v in ds_map.items()}
    renamed = {k: v["name"] for k, v in ds_map.items() if k != v["name"] and not k.startswith("0F")}
    for step in (st.get("steps") or {}).values():
        q = step.get("query")
        if isinstance(q, dict) and isinstance(q.get("query"), str):
            q["query"] = _rename_in_query(html.unescape(q["query"]), names)
        elif isinstance(q, str):
            step["query"] = _rename_in_query(html.unescape(q), names)
        if isinstance(q, dict):
            for so in q.get("sources") or []:
                if so.get("name") in names:
                    so["name"] = names[so["name"]]
        newds = []
        for d in step.get("datasets") or []:
            t = ds_map.get(d.get("name")) or ds_map.get(d.get("id"))
            newds.append({"id": t["id"], "name": t["name"]} if t else {"id": d.get("id"), "name": d.get("name")})
        if step.get("datasets") is not None:
            step["datasets"] = newds
    if renamed:
        for key in ("filters", "dataSourceLinksInfo"):
            if key in st:
                st[key] = _walk(st[key], lambda v: renamed.get(v, v) if isinstance(v, str) else v)
    for w in (st.get("widgets") or {}).values():
        p = w.get("parameters") or {}
        if w.get("type") == "table":
            p.pop("headerProperties", None)
            for k in ("evenRowColor", "oddRowColor"):
                if k in p and p[k] is None:
                    p.pop(k)
    text = json.dumps(st)
    for old in sorted(id_map, key=len, reverse=True):
        text = text.replace(old, id_map[old])
    st = json.loads(text)
    # null row colours can sit deeper than the widget parameters
    return _walk_nulls(st)


def _walk_nulls(o):
    if isinstance(o, dict):
        for k in ("evenRowColor", "oddRowColor"):
            if k in o and o[k] is None:
                o.pop(k)
        for v in o.values():
            _walk_nulls(v)
    elif isinstance(o, list):
        for v in o:
            _walk_nulls(v)
    return o


def leftover_ids(state, target_ids):
    """Dataset / version ids left in a rewritten state that aren't the target's own. Never post these."""
    return sorted(set(ID_RE.findall(json.dumps(state))) - set(target_ids))


# ── run ───────────────────────────────────────────────────────────────────────

def _ensure_app(tgt, label, cp, on_progress):
    c = _created(cp)
    if cp.get("folder", {}).get("id"):
        return cp["folder"]
    ex = find_folder(tgt, label)
    if ex:
        if ex["id"] in c["folders"]:
            cp["folder"] = {"id": ex["id"], "name": ex["name"], "label": label}
            return cp["folder"]
        raise TransferError(f"An app named {label} already exists in the target. Pick another name.")
    r = _ok(wave(tgt, "POST", "folders", json={"label": label, "name": folder_name(label)}), "Creating the app")
    f = r.json()
    c["folders"].append(f["id"])
    cp["folder"] = {"id": f["id"], "name": f["name"], "label": label}
    return cp["folder"]


def run(source, target, dashboard_ids, slug, app_label, keep_predicates=False, max_rows=DEFAULT_MAX_ROWS,
        on_progress=None):
    src, tgt = Org(source), Org(target)
    cp = load_cp(slug)
    cp.update({"kind": "crma", "source": source, "target": target, "dashboards": list(dashboard_ids)})
    cp.setdefault("id_map", {})
    cp.setdefault("datasets", {})
    cp.setdefault("deployed", {})
    _created(cp)
    save_cp(slug, cp)

    _step(on_progress, "package", "Reading the dashboards in the source")
    pkg = package(src, dashboard_ids, slug, on_progress)
    a = analyze(pkg, tgt, keep_predicates, max_rows)
    _step(on_progress, "package", done=True)
    if a["blocked"]:
        raise TransferError("Can't transfer: " + " ".join(a["blocked"]))
    for w in a["warnings"]:
        _log(on_progress, f"  warning: {w}")

    _step(on_progress, "app", f"App {app_label}")
    folder = _ensure_app(tgt, app_label, cp, on_progress)
    for d in pkg["dashboards"].values():
        if d["folder"].get("id"):
            cp["id_map"][d["folder"]["id"]] = folder["id"]
    save_cp(slug, cp)
    _step(on_progress, "app", done=True)

    _step(on_progress, "datasets", f"{len(pkg['datasets'])} dataset(s)")
    for i, (name, ds) in enumerate(pkg["datasets"].items(), 1):
        ent = cp["datasets"].get(name, {})
        if ent.get("done"):
            _log(on_progress, f"  [{i}/{len(pkg['datasets'])}] {name}: already transferred")
            continue
        tn = ent.get("target_name") or pick_dataset_name(tgt, name, cp)[0]
        ent = cp["datasets"][name] = {"target_name": tn, "rows": ds["rows"], **{k: v for k, v in ent.items()}}
        _log(on_progress, f"  [{i}/{len(pkg['datasets'])}] {name} → {tn} ({ds['rows']:,} rows)")
        if not ent.get("uploaded"):
            csv_path = os.path.join(demo_dir(slug), f"crma_{name}_transferred.csv")
            n = read_rows(src, ds, csv_path, on_progress)
            if n != ds["rows"]:
                raise TransferError(f"{name}: read {n:,} rows but the source says {ds['rows']:,}. Nothing was uploaded.")
            meta = cu.build_metadata(tn, ds["label"], _upload_fields(ds["fields"]))
            _, did = cu.upload_dataset(tgt.instance, tgt.token(), tn, ds["label"], meta,
                                       open(csv_path, "rb").read(), "Overwrite", folder["name"])
            if not did:
                raise TransferError(f"{name}: the upload finished but the new dataset wasn't found.")
            if did not in _created(cp)["datasets"]:
                _created(cp)["datasets"].append(did)
            ent.update(uploaded=True, target_id=did)
            save_cp(slug, cp)
        d = _ok(wave(tgt, "GET", f"datasets/{ent['target_id']}"), "Reading the new dataset").json()
        ent["target_version"] = d["currentVersionId"]
        copy_user_xmd(tgt, ent["target_id"], d["currentVersionId"], ds["xmd_user"], on_progress)
        if keep_predicates and ds["predicate"]:
            cu.set_security_predicate(tgt.instance, tgt.token(), ent["target_id"], ds["predicate"])
        cp["id_map"][ds["id"]] = ent["target_id"]
        cp["id_map"][ds["version"]] = d["currentVersionId"]
        ent["done"] = True
        save_cp(slug, cp)
    _step(on_progress, "datasets", done=True)

    _step(on_progress, "dashboards", f"{len(pkg['dashboards'])} dashboard(s)")
    ds_map = {}
    for name, ds in pkg["datasets"].items():
        t = {"id": cp["datasets"][name]["target_id"], "name": cp["datasets"][name]["target_name"]}
        ds_map[name] = ds_map[ds["id"]] = t
    target_ids = {v for k, v in cp["id_map"].items()}
    dash_ids = {did for did in pkg["dashboards"]}
    base_map = {k: v for k, v in cp["id_map"].items()}
    pending = []
    for i, (did, d) in enumerate(pkg["dashboards"].items(), 1):
        st = rewrite_state(d["state"], ds_map, base_map)
        left = [x for x in leftover_ids(st, target_ids) if x not in dash_ids]
        if left:
            raise TransferError(f"{d['label']}: still points at the source org ({', '.join(left[:5])}). Not posted.")
        ent = cp["deployed"].get(did)
        _log(on_progress, f"  [{i}/{len(pkg['dashboards'])}] {d['label']}")
        if ent and ent.get("target_id"):
            new = cdb.upsert_dashboard(tgt.instance, tgt.token(), d["label"], st, app_id=folder["id"],
                                       description=d["description"], dashboard_id=ent["target_id"], api_version=API)
        else:
            ex = find_dashboard(tgt, d["name"])
            if ex and ex["id"] not in _created(cp)["dashboards"]:
                raise TransferError(f"{d['label']}: the target already has a dashboard named {d['name']} "
                                    "that this transfer didn't create.")
            new = cdb.create_dashboard(tgt.instance, tgt.token(), d["label"], st, app_id=folder["id"],
                                       description=d["description"], name=d["name"], api_version=API)
        if not new:
            raise TransferError(f"{d['label']}: the dashboard couldn't be created. See the log above.")
        if new not in _created(cp)["dashboards"]:
            _created(cp)["dashboards"].append(new)
        cp["deployed"][did] = {"target_id": new, "name": d["name"], "url": f"{tgt.instance}/analytics/dashboard/{new}"}
        cp["id_map"][did] = new
        save_cp(slug, cp)
        pending.append(did)
    # second pass: links between transferred dashboards need the new dashboard ids
    for did in pending:
        d = pkg["dashboards"][did]
        if not any(o != did and o in json.dumps(d["state"]) for o in dash_ids):
            continue
        st = rewrite_state(d["state"], ds_map, cp["id_map"])
        cdb.upsert_dashboard(tgt.instance, tgt.token(), d["label"], st, app_id=folder["id"],
                             description=d["description"], dashboard_id=cp["deployed"][did]["target_id"], api_version=API)
    _step(on_progress, "dashboards", done=True)

    _step(on_progress, "verify", "Checking rows and queries against the source")
    verify(source, target, slug, on_progress)
    _step(on_progress, "verify", done=True)
    return load_cp(slug)


# ── verify (read-only) ────────────────────────────────────────────────────────

def _totals(org, dsid, ver, measures):
    agg = ", ".join(f"sum('{m}') as 's{i}'" for i, m in enumerate(measures))
    r = saql(org, f'q = load "{dsid}/{ver}";\nq = group q by all;\nq = foreach q generate count() as \'n\''
                  + (f", {agg}" if agg else "") + ";")
    r = r[0] if r else {"n": 0}
    return [r.get("n", 0)] + [round(r.get(f"s{i}") or 0, 4) for i in range(len(measures))]


def verify(source, target, slug, on_progress=None):
    src, tgt = Org(source), Org(target)
    cp = load_cp(slug)
    pkg = json.load(open(os.path.join(demo_dir(slug), "crma_package.json")))
    res = {"datasets": {}, "dashboards": {}}
    for name, ds in pkg["datasets"].items():
        ent = cp["datasets"].get(name, {})
        if not ent.get("done"):
            continue
        meas = [f[0] for f in ds["fields"] if f[2] == "Numeric"]
        want = _totals(src, ds["id"], ds["version"], meas)
        got = _totals(tgt, ent["target_id"], ent["target_version"], meas)
        res["datasets"][name] = want == got
        _log(on_progress, f"  {'✓' if want == got else '✕'} {name}: rows {want[0]:,} → {got[0]:,}")
    ds_target = {v["target_name"]: v for v in cp["datasets"].values() if v.get("done")}
    for did, dep in cp["deployed"].items():
        g = wave(tgt, "GET", f"dashboards/{dep['target_id']}")
        if not g.ok:
            res["dashboards"][dep["name"]] = False
            _log(on_progress, f"  ✕ {dep['name']}: can't read it in the target")
            continue
        bad = []
        for sn, step in (g.json().get("state", {}).get("steps") or {}).items():
            q = _step_query_strings(step)
            if step.get("type") == "saql" and q and "{{" not in q:
                for m in set(_LOAD_RE.findall(q)):
                    e = ds_target.get(m)
                    if e:
                        q = q.replace(f'"{m}"', f'"{e["target_id"]}/{e["target_version"]}"')
                try:
                    saql(tgt, q)
                except TransferError as ex:
                    bad.append(f"{sn}: {str(ex)[:120]}")
        res["dashboards"][dep["name"]] = not bad
        _log(on_progress, f"  {'✓' if not bad else '✕'} {dep['name']}" + (f": {'; '.join(bad)}" if bad else ""))
    cp["verify"] = {"at": time.strftime("%Y-%m-%d %H:%M"), **res}
    save_cp(slug, cp)
    return res


# ── remove ────────────────────────────────────────────────────────────────────

def remove(target, slug, on_progress=None):
    """Delete only what this transfer created: lenses → dashboards → datasets → the app (if empty)."""
    tgt = Org(target)
    cp = load_cp(slug)
    c = _created(cp)
    for kind, path in (("lenses", "lenses"), ("dashboards", "dashboards"), ("datasets", "datasets")):
        for i in list(c[kind]):
            r = wave(tgt, "DELETE", f"{path}/{i}")
            _log(on_progress, f"  delete {kind[:-1]} {i}: {r.status_code}")
            if r.ok or r.status_code == 404:
                c[kind].remove(i)
    for f in list(c["folders"]):
        left = wave(tgt, "GET", f"folders/{f}")
        r = wave(tgt, "DELETE", f"folders/{f}") if left.ok or left.status_code == 404 else left
        _log(on_progress, f"  delete app {f}: {r.status_code}")
        if r.ok or r.status_code == 404:
            c["folders"].remove(f)
            cp.pop("folder", None)
    if not c["dashboards"]:
        cp["deployed"] = {}
    if not c["datasets"]:
        cp["datasets"] = {}
        cp["id_map"] = {}
    save_cp(slug, cp)
