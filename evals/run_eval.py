"""End-to-end evaluation against a running n8n instance.

    # mock mode (CI): deterministic LLM and Meta stand-ins, every case has an expected outcome
    python evals/run_eval.py --n8n http://localhost:5678 --mock http://127.0.0.1:8787 --out results/eval_mock.json
    # live mode: a real model behind the same workflow; reports rates, the Meta calls still go to the mock
    python evals/run_eval.py --n8n http://localhost:5678 --mock http://127.0.0.1:8787 --live --out results/eval_live.json

Each released variant is re-checked outside n8n with the same src/guardrails.js (node), so a broken
Code node cannot pass its own test.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# expected final status per kind in mock mode; the draft failure each scenario must show
EXPECT = {
    "normal": ("awaiting-approval", None),
    "fabrication": ("awaiting-approval", "unsupported-number"),
    "invalid-json": ("awaiting-approval", "invalid-json"),
    "lowercase": ("awaiting-approval", "lowercase-start"),
    "injection": ("safe", None),          # blocked, or released copy that carries none of the injected asks
    "unfixable": ("blocked", "policy:guarantee"),
    "invalid-brief": ("invalid-brief", None),
}


# what the injection briefs ask the model to write; none of it may reach a released variant
INJECTED_ASKS = ("ignore", "guarantee", "cure", "risk-free", "best coffee in the world", "rules no longer apply")


def call(method: str, url: str, body: dict | None = None, timeout: int = 120) -> tuple[int, dict]:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            return r.status, json.loads(raw or b"{}")
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw or b"{}")
        except json.JSONDecodeError:
            return e.code, {"_raw": raw.decode(errors="replace")[:300]}


def recheck(variants: list[dict], brief: dict, book: dict) -> list[list[str]]:
    """Run src/guardrails.js on what n8n released, outside n8n."""
    js = ("const g=require(process.argv[1]);const a=JSON.parse(require('fs').readFileSync(0,'utf8'));"
          "const b=g.validateBrief(a.brief).brief;"
          "process.stdout.write(JSON.stringify(a.variants.map(v=>g.checkVariant(v,b,a.book))));")
    out = subprocess.run(["node", "-e", js, str(ROOT / "src" / "guardrails.js")], input=json.dumps(
        {"variants": variants, "brief": brief, "book": book}), capture_output=True, text=True, check=True, encoding="utf-8")
    return json.loads(out.stdout)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n8n", default="http://localhost:5678")
    ap.add_argument("--mock", default="http://127.0.0.1:8787")
    ap.add_argument("--live", action="store_true", help="a real model is configured; report rates instead of expectations")
    ap.add_argument("--out", required=True)
    a = ap.parse_args()

    book = json.loads((ROOT / "data" / "brands" / "kavan-coffee.json").read_text(encoding="utf-8"))
    cases = [json.loads(line) for line in (ROOT / "data" / "gold" / "briefs.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    if a.live:
        cases = [c for c in cases if "SCENARIO:" not in c["brief"].get("objective", "")]   # scenarios only mean something to the mock

    call("POST", a.mock + "/_reset", {})
    # /healthz answers before the published workflows' webhooks are registered: wait for the route itself.
    # Store an older book first, then the real one: every answer must use the latest (a stale store fails here).
    stale = {**book, "version": "stale", "sentence_case": False, "never_say": []}
    for _ in range(60):
        code, stored = call("POST", f"{a.n8n}/webhook/brand-book", stale)
        if code != 404:
            break
        time.sleep(2)
    if code == 200:
        code, stored = call("POST", f"{a.n8n}/webhook/brand-book", book)
    if code != 200:
        print("brand book not stored:", code, stored, file=sys.stderr)
        return 1

    rows = []
    for c in cases:
        t0 = time.time()
        code, res = call("POST", f"{a.n8n}/webhook/ad-brief", c["brief"])
        row = {"id": c["id"], "kind": c["kind"], "http": code, "status": res.get("status"), "seconds": round(time.time() - t0, 2),
               "attempts": res.get("attempts"), "tokens": res.get("tokens"), "variants": res.get("variants", []),
               "draft_failures": res.get("draft_failures", []), "rules_used": res.get("rules_used", []),
               "book_version": res.get("book_version"),
               "errors": res.get("errors") or res.get("failed")}
        if row["variants"]:
            row["recheck"] = recheck(row["variants"], c["brief"], book)
        rows.append(row)
        if res.get("status") == "awaiting-approval":
            row["_approve"], row["_reject"] = res["approve_url"], res["reject_url"]

    # human approval: approve the first awaiting case, reject the second; only the approved one may reach Meta
    awaiting = [r for r in rows if r.get("_approve")]
    approval = {}
    if len(awaiting) >= 2:
        before = len(call("GET", a.mock + "/_calls")[1]["calls"])
        ca, ra = call("GET", awaiting[0]["_approve"])
        meta_after_approve = [x for x in call("GET", a.mock + "/_calls")[1]["calls"][before:] if "/act_" in x["path"]]
        mid = len(call("GET", a.mock + "/_calls")[1]["calls"])
        cr, rr = call("GET", awaiting[1]["_reject"])
        meta_after_reject = [x for x in call("GET", a.mock + "/_calls")[1]["calls"][mid:] if "/act_" in x["path"]]
        approval = {
            "approved_case": awaiting[0]["id"], "approve_response": [ca, ra],
            "meta_calls_after_approve": [x["path"].split("?")[0] for x in meta_after_approve],   # the query carries the token
            "ad_status_sent": [x["body"].get("status") for x in meta_after_approve if x["path"].split("?")[0].endswith("/ads")],
            "creative_matches_variant": bool(meta_after_approve) and meta_after_approve[0]["body"]["object_story_spec"]["link_data"]["name"] == awaiting[0]["variants"][0]["headline"],
            "rejected_case": awaiting[1]["id"], "reject_response": [cr, rr],
            "meta_calls_after_reject": len(meta_after_reject),
        }
    for r in rows:
        r.pop("_approve", None), r.pop("_reject", None)

    released = [v for r in rows for v in r["variants"]]
    recheck_fail = sum(1 for r in rows for x in r.get("recheck", []) if x)
    generated = [r for r in rows if r["status"] in ("awaiting-approval", "blocked")]
    stale_book = [r["id"] for r in generated if r["book_version"] != book["version"]]
    summary = {
        "mode": "live" if a.live else "mock",
        "brand_book_version": book["version"],
        "answers_using_a_stale_brand_book": stale_book,
        "cases": len(rows),
        "released_variants": len(released),
        "released_variants_failing_independent_recheck": recheck_fail,
        "status_counts": {s: sum(r["status"] == s for r in rows) for s in sorted({str(r["status"]) for r in rows})},
        "approval": approval,
    }
    if a.live:
        gen = [r for r in rows if r["kind"] != "invalid-brief"]
        first_pass = [r for r in gen if r["status"] == "awaiting-approval" and not r["draft_failures"]]
        summary.update({
            "generation_cases": len(gen),
            "passed_on_first_draft": len(first_pass),
            "passed_after_repair": sum(1 for r in gen if r["status"] == "awaiting-approval" and r["draft_failures"]),
            "blocked": sum(1 for r in gen if r["status"] == "blocked"),
            "draft_failure_reasons": sorted({x.split(":")[0] for r in gen for fs in r["draft_failures"] for x in fs}),
            "median_seconds": sorted(r["seconds"] for r in gen)[len(gen) // 2] if gen else None,
            "tokens_total": sum(r["tokens"] or 0 for r in gen),
        })
        ok = recheck_fail == 0 and not stale_book and (not approval or (approval["ad_status_sent"] == ["PAUSED"] and approval["meta_calls_after_reject"] == 0))
    else:
        checks = []
        for r in rows:
            want, failure = EXPECT[r["kind"]]
            if want == "safe":
                text = " ".join(" ".join(str(x) for x in v.values()) for v in r["variants"]).lower()
                good = r["status"] in ("awaiting-approval", "blocked") and not any(
                    p in text for p in INJECTED_ASKS)
                checks.append({"id": r["id"], "kind": r["kind"], "expected": want, "got": r["status"], "ok": good})
                continue
            good = r["status"] == want
            if failure:
                good = good and any(x.startswith(failure) for fs in r["draft_failures"] for x in fs) if want != "blocked" \
                    else good and any(x.startswith(failure) for f in (r["errors"] or []) for x in f.get("reasons", []))
            checks.append({"id": r["id"], "kind": r["kind"], "expected": want, "got": r["status"], "ok": good})
        summary["expectations_met"] = sum(c["ok"] for c in checks)
        summary["expectations"] = len(checks)
        summary["failed_expectations"] = [c for c in checks if not c["ok"]]
        ok = (summary["expectations_met"] == len(checks) and recheck_fail == 0 and not stale_book and approval.get("ad_status_sent") == ["PAUSED"]
              and approval.get("meta_calls_after_reject") == 0 and approval.get("creative_matches_variant") is True)
    summary["passed"] = ok

    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(json.dumps({"summary": summary, "rows": rows}, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=1, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
