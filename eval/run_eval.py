"""Batch evaluation for SourceLoop.

Runs every case in eval/cases.json through
  * the full pipeline (A/B/C review, cross-review, peer scoring) and
  * a single-model baseline (reviewer A only, same claims, sources and quote checks),
in two settings:
  * cited  - the claim is submitted with its source link (can SourceLoop read and judge the source?)
  * search - the claim is submitted with no link and search on (can SourceLoop FIND a source?)

Usage (from the project folder):
    .venv/bin/python eval/run_eval.py                    # everything
    .venv/bin/python eval/run_eval.py --settings cited   # only cited links
    .venv/bin/python eval/run_eval.py --ids A01,C04 --concurrency 2
    .venv/bin/python eval/run_eval.py --settings search --systems retrieval --merge
        # cheapest: only asks "does search find a source?" - no model calls, one search call per case

Real API calls are made and billed. Results go to eval/results/<timestamp>/ and the summary
shown on the app's Evaluation page is copied to eval/results/latest.json.
"""
from __future__ import annotations

import argparse
import asyncio
import csv
import json
import shutil
import sys
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import app as sl  # noqa: E402

# When a sentence is split into several claims, the sentence as a whole is only as good as its weakest part:
# one contradicted part makes it contradicted; an unverifiable part means it cannot be called supported.
SEVERITY = ["supported", "partially_supported", "insufficient_evidence", "unresolved", "contradicted"]


def sentence_verdict(assessments: list[dict]) -> str:
    verdicts = [a.get("verdict", "unresolved") for a in assessments] or ["unresolved"]
    return max(verdicts, key=lambda v: SEVERITY.index(v) if v in SEVERITY else SEVERITY.index("unresolved"))


def registrable(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower().removeprefix("www.")
    return ".".join(host.split(".")[-2:])


def tokens(calls: list[dict]) -> int:
    return sum(int((c.get("usage") or {}).get("total_tokens") or 0) for c in calls)


async def noop(*_args, **_kwargs):
    return None


async def run_retrieval(case: dict, row: dict) -> dict:
    """Search only, no model calls: does search find a readable source, and is it the reference site?"""
    started, warnings = time.monotonic(), []
    claim = {"id": "C1", "text": case["text"], "source_ids": []}
    found = await sl.search_claim_sources([claim], [], warnings)
    errors = [w for w in warnings if "could not finish" in w or "needs a DeepSeek" in w]
    row.update(predicted="error" if errors else "not_judged", correct=False, error="; ".join(errors),
               seconds=round(time.monotonic() - started, 1), calls=0, tokens=0,
               sources_total=len(found), sources_read=len(found),
               source_kinds=sorted({s.get("kind", "web") for s in found}), source_urls=[s["url"] for s in found],
               found_reference_domain=any(registrable(s["url"]) == registrable(case["url"]) for s in found),
               found_matching_kind=any(s.get("kind") == case["category"] for s in found))
    return row


async def run_one(case: dict, setting: str, system: str) -> dict:
    text = f"{case['text']} {case['url']}" if setting == "cited" else case["text"]
    search = setting == "search"
    row = {"id": case["id"], "category": case["category"], "setting": setting, "system": system,
           "expected": case["expected"], "claim": case["text"], "reference_url": case["url"]}
    if system == "retrieval":
        return await run_retrieval(case, row)
    started = time.monotonic()
    try:
        if system == "pipeline":
            result = await sl.run_check(text, noop, search_enabled=search, save=False)
        else:
            result = await sl.run_baseline(text, search_enabled=search)
    except Exception as exc:  # a failed run is a data point, not a crash
        row.update(predicted="error", correct=False, error=str(exc)[:300],
                   seconds=round(time.monotonic() - started, 1), calls=0, tokens=0, sources_total=0,
                   sources_read=0, source_kinds=[], found_reference_domain=False, source_urls=[])
        return row
    sources = result.get("sources", [])
    read = [s for s in sources if s.get("status") == "retrieved"]
    predicted = sentence_verdict(result["final"]["assessments"])
    row.update(predicted=predicted, correct=predicted == case["expected"], error="",
               seconds=result.get("elapsed_seconds", round(time.monotonic() - started, 1)),
               calls=len(result.get("calls", [])), tokens=tokens(result.get("calls", [])),
               sources_total=len(sources), sources_read=len(read),
               source_kinds=sorted({s.get("kind", "web") for s in read}),
               source_formats=sorted({s.get("format", "") for s in read if s.get("format")}),
               source_urls=[s["url"] for s in read],
               found_reference_domain=any(registrable(s["url"]) == registrable(case["url"]) for s in read),
               claims=len(result.get("claims", [])),
               verdicts=[a.get("verdict") for a in result["final"]["assessments"]])
    return row


def rate(part: int, whole: int) -> float | None:
    return round(part / whole, 3) if whole else None


def summarize(rows: list[dict]) -> list[dict]:
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for r in rows:
        groups[(r["setting"], r["system"], r["category"])].append(r)
        groups[(r["setting"], r["system"], "all")].append(r)
    out = []
    for (setting, system, category), items in sorted(groups.items()):
        ok = [r for r in items if r["predicted"] != "error"]
        judged = system != "retrieval"
        readable = [r for r in ok if r["sources_read"] > 0]
        not_supported = [r for r in ok if r["expected"] != "supported"]
        out.append({
            "setting": setting, "system": system, "category": category, "cases": len(items),
            "errors": len(items) - len(ok),
            # Did we get usable evidence at all? (cited: the link was readable; search: search found a readable page)
            "source_found_rate": rate(len(readable), len(ok)),
            "reference_domain_rate": rate(sum(r["found_reference_domain"] for r in ok), len(ok)),
            "kind_match_rate": rate(sum(r.get("found_matching_kind", False) for r in ok), len(ok)) if not judged else None,
            "accuracy": rate(sum(r["correct"] for r in items), len(items)) if judged else None,
            "accuracy_when_source_read": rate(sum(r["correct"] for r in readable), len(readable)) if judged else None,
            # The costly error for a fact-checker: calling a false or overstated claim "supported".
            "false_support_rate": rate(sum(r["predicted"] == "supported" for r in not_supported), len(not_supported)) if judged else None,
            "abstain_rate": None if not judged else rate(sum(r["predicted"] in ("unresolved", "insufficient_evidence") and r["expected"] not in ("insufficient_evidence",) for r in ok), len(ok)),
            "avg_seconds": round(sum(r["seconds"] for r in ok) / len(ok), 1) if ok else None,
            "avg_calls": round(sum(r["calls"] for r in ok) / len(ok), 1) if ok else None,
            "avg_tokens": round(sum(r["tokens"] for r in ok) / len(ok)) if ok else None,
        })
    return out


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--settings", default="cited,search")
    parser.add_argument("--systems", default="pipeline,baseline")
    parser.add_argument("--ids", default="", help="comma-separated case ids")
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--no-latest", action="store_true", help="do not update eval/results/latest.json")
    parser.add_argument("--merge", action="store_true",
                        help="keep the other settings/systems already in latest.json and replace only what this run covers")
    args = parser.parse_args()

    if not sl.public_config()["ready"]:
        sys.exit("Configure API_KEY and A/B/C_MODEL in .env first.")
    data = json.loads((HERE / "cases.json").read_text(encoding="utf-8"))
    cases = [c for c in data["cases"] if not args.ids or c["id"] in args.ids.split(",")]
    jobs = [(c, s, m) for s in args.settings.split(",") for m in args.systems.split(",") for c in cases]
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir = HERE / "results" / stamp
    out_dir.mkdir(parents=True, exist_ok=True)
    print(f"{len(jobs)} runs ({len(cases)} cases), concurrency {args.concurrency} -> {out_dir}")

    gate = asyncio.Semaphore(args.concurrency)
    rows: list[dict] = []
    started = time.monotonic()

    async def guarded(job):
        async with gate:
            row = await run_one(*job)
            rows.append(row)
            mark = "✓" if row["correct"] else ("!" if row["predicted"] == "error" else "✕")
            print(f"[{len(rows):3}/{len(jobs)}] {mark} {row['setting']:6} {row['system']:8} {row['id']} "
                  f"expected={row['expected']:22} got={row['predicted']:22} read={row['sources_read']} {row['seconds']}s",
                  flush=True)
            with (out_dir / "rows.jsonl").open("a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")

    await asyncio.gather(*(guarded(j) for j in jobs))
    latest = HERE / "results" / "latest.json"
    if args.merge and latest.is_file():
        covered = {(r["setting"], r["system"]) for r in rows}
        rows += [r for r in json.loads(latest.read_text(encoding="utf-8")).get("rows", [])
                 if (r["setting"], r["system"]) not in covered]
    rows.sort(key=lambda r: (r["setting"], r["system"], r["id"]))
    summary = summarize(rows)
    meta = {"created_at": datetime.now(timezone.utc).isoformat(), "cases": len({r["id"] for r in rows}),
            "runs": len(rows), "wall_seconds": round(time.monotonic() - started),
            "models": {r["role"]: r["model"] for r in sl.public_config()["roles"]},
            "distinct_models": sl.public_config()["distinct_models"],
            "dataset_version": data.get("version"), "labeling": data.get("labeling")}
    report = {**meta, "summary": summary, "rows": rows}
    (out_dir / "summary.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    with (out_dir / "rows.csv").open("w", newline="", encoding="utf-8") as f:
        fields = ["setting", "system", "id", "category", "expected", "predicted", "correct", "sources_read",
                  "sources_total", "found_reference_domain", "seconds", "calls", "tokens", "error", "claim"]
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    if not args.no_latest:
        shutil.copy(out_dir / "summary.json", latest)
    print("\nsetting system   category    n  found  acc   acc|read false+ avg_s calls")
    for s in summary:
        fmt = lambda v: "  -  " if v is None else f"{v:5.2f}"  # noqa: E731
        print(f"{s['setting']:7} {s['system']:8} {s['category']:10} {s['cases']:3} {fmt(s['source_found_rate'])} "
              f"{fmt(s['accuracy'])} {fmt(s['accuracy_when_source_read'])} {fmt(s['false_support_rate'])} "
              f"{s['avg_seconds']} {s['avg_calls']}  same-site {fmt(s['reference_domain_rate'])}")


if __name__ == "__main__":
    asyncio.run(main())
