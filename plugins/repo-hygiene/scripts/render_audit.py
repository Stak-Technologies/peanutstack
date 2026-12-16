#!/usr/bin/env python3
"""Render the audit.json written by `hygiene.py worktrees` into the prune / flag / keep HTML report.

  render_audit.py AUDIT_JSON OUT_HTML [--overrides FILE] [--date YYYY-MM-DD]

Verdicts come from audit.json. The optional overrides file is keyed by worktree folder name:
{"<name>": {"work": "...", "evidence": "...", "verdict": "flag" | "keep"}}. An override may move a row
out of prune, never into it. All text is HTML-escaped.
"""
import argparse
import datetime
import html
import json
import re
import shlex
import sys
from pathlib import Path

TEMPLATE = Path(__file__).resolve().parent.parent / "skills" / "worktree-prune-audit" / "assets" / "template.html"
VERDICTS = ("prune", "flag", "keep")


def esc(text):
    return html.escape(str(text), quote=True)


def fmt(kb):
    if kb >= 1048576:
        return "%.1f GB" % (kb / 1048576)
    return "%d KB" % kb if kb < 1024 else "%d MB" % round(kb / 1024)


def work_text(item):
    facts = item.get("facts") or {}
    return facts.get("work_summary") or facts.get("last_commit") or "No commits of its own."


def row_id(repo_name, item):
    return repo_name + "/" + re.sub("^" + re.escape(repo_name) + "-", "", item["name"])


def removal_command(item):
    cmd = "cd %s && git worktree remove %s" % (shlex.quote(item["repo"]), shlex.quote(item["path"]))
    if item.get("branch"):
        cmd += " && git branch -d %s" % shlex.quote(item["branch"])
    return cmd


def apply_override(item, override):
    verdict = override.get("verdict", item["audit_verdict"])
    if verdict not in VERDICTS:
        sys.exit("override for %s: verdict must be one of %s" % (item["name"], ", ".join(VERDICTS)))
    if verdict == "prune" and item["audit_verdict"] != "prune":
        sys.exit("override for %s: cannot promote a %s row to prune; only the engine's proof makes a prune"
                 % (item["name"], item["audit_verdict"]))
    return verdict, override.get("evidence", item["audit_evidence"]), override.get("work") or work_text(item)


def render_row(item, rid, verdict, evidence, work):
    branch = esc(item["branch"]) if item.get("branch") else "detached · " + esc((item.get("head") or "")[:8])
    if verdict == "prune":
        lead = ('<tr data-id="%s"><td class="ck"><input type="checkbox" checked data-kb="%d" data-cmd="%s"></td>'
                % (esc(rid), item.get("size_kb") or 0, esc(removal_command(item))))
    else:
        lead = '<tr class="dim" data-id="%s">' % esc(rid)
    return (lead + '<td class="path">%s<span class="branch">%s</span><span class="work">%s</span></td>'
            '<td class="evidence">%s</td><td class="verdict"><span class="chip %s">%s</span></td>'
            '<td class="notes"><textarea class="noterow" data-id="%s" rows="2" placeholder="note or question…">'
            '</textarea></td></tr>') % (esc(item["name"]), branch, esc(work), esc(evidence), verdict, verdict, esc(rid))


def group(sid, kind, title, head, rows, tool=""):
    if not rows:
        return ""
    data_group = ' data-group="%s-%s"' % (sid, kind) if kind == "prune" else ""
    return ('<div class="group %s"><div class="group-head"><span class="group-title">%s</span>%s</div>'
            '<div class="tablewrap"><table><thead><tr>%s</tr></thead><tbody%s>%s</tbody></table></div></div>'
            % (kind, title, tool, head, data_group, "".join(rows)))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("audit")
    ap.add_argument("out")
    ap.add_argument("--overrides")
    ap.add_argument("--date", default=datetime.date.today().isoformat())
    a = ap.parse_args(argv)
    audit = json.loads(Path(a.audit).read_text())
    overrides = json.loads(Path(a.overrides).read_text()) if a.overrides else {}
    template = TEMPLATE.read_text()

    by_repo = {}
    for item in audit["items"]:
        if item.get("category") == "worktrees":
            by_repo.setdefault(item["repo"], []).append(item)

    counts = dict.fromkeys(VERDICTS, 0)
    total_kb, per_repo, sections = 0, {}, []
    for repo, items in sorted(by_repo.items()):
        name = Path(repo).name
        sid = "repo-" + re.sub(r"[^A-Za-z0-9_-]", "-", name)
        rows = {v: [] for v in VERDICTS}
        kb_repo = 0
        for item in sorted(items, key=lambda i: i["name"]):
            verdict, evidence, work = apply_override(item, overrides.get(item["name"], {}))
            if verdict == "prune":
                kb_repo += item.get("size_kb") or 0
            rows[verdict].append(render_row(item, row_id(name, item), verdict, evidence, work))
            counts[verdict] += 1
        total_kb += kb_repo
        per_repo[name] = fmt(kb_repo)
        tally = "%d worktrees · %s reclaimable · %d prune · %d flag · %d keep" % (
            len(items), fmt(kb_repo), len(rows["prune"]), len(rows["flag"]), len(rows["keep"]))
        select_all = ('<button class="grouptool" data-scope="%s" data-kind="prune" data-action="all">select all</button>'
                      % sid)
        sections.append(
            '<section class="repo" id="%s"><div class="repo-head"><h2>%s</h2><span class="repo-tally">%s</span></div>'
            % (sid, esc(name), tally)
            + group(sid, "prune", "Prune — proven safe",
                    "<th></th><th>worktree</th><th>evidence</th><th>verdict</th><th>your notes</th>",
                    rows["prune"], select_all)
            + group(sid, "flag", "Needs your read — no checkbox",
                    "<th>worktree</th><th>evidence</th><th>verdict</th><th>your notes</th>", rows["flag"])
            + group(sid, "keep", "Keep — active, leave alone",
                    "<th>worktree</th><th>why</th><th>verdict</th><th>your notes</th>", rows["keep"])
            + "</section>")

    start = template.index("  <!-- REPEAT FOR EACH REPO")
    end = template.index("-->", template.index("  <!-- END REPEAT-FOR-EACH-REPO")) + 3
    page = template[:start] + "".join(sections) + template[end:]
    page = re.sub(r"^<!--.*?-->\s*", "", page, count=1, flags=re.S)
    repo_names = ", ".join(esc(Path(r).name) for r in sorted(by_repo)) or "no repos"
    for placeholder, value in (("REPO_A &amp; REPO_B", repo_names), ("origin/TRUNK", "each repo's integration branch"),
                               ("TRUNK", "the integration branch"), ("DATE", a.date),
                               ("N_PRUNE", str(counts["prune"])), ("N_FLAG", str(counts["flag"])),
                               ("N_KEEP", str(counts["keep"])), ("N_GB", fmt(total_kb))):
        page = page.replace(placeholder, value)
    page = re.sub(r"\[Add any caveats here[^\]]*\]",
                  "Prune means the cleanup_scan engine proved it: every commit upstream, no uncommitted or unique "
                  "data, nothing running inside. Everything else is flag or keep.", page)
    Path(a.out).write_text(page)
    print(json.dumps({"counts": counts, "reclaimable": fmt(total_kb), "per_repo": per_repo, "html": str(a.out)}))


if __name__ == "__main__":
    main()
