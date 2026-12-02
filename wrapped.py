#!/usr/bin/env python3
"""Git Wrapped: a year-in-review poster built from your real GitHub commits.

Uses the GitHub CLI (`gh`) for auth, so no tokens are stored or needed here.
Standard library only. Python 3.9+.
"""
from __future__ import annotations

import argparse
import base64
import collections
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

HERE = Path(__file__).resolve().parent
TEMPLATE = HERE / "template.html"
WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


# ---------- helpers ----------

def log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def gh(args: list[str], retries: int = 2) -> str:
    """Run a gh command and return stdout. Retries on transient failures."""
    last = ""
    for _ in range(retries + 1):
        p = subprocess.run(["gh", *args], capture_output=True, text=True)
        if p.returncode == 0:
            return p.stdout
        last = p.stderr.strip()
        # Empty repos answer 409, missing or blocked ones 404/403: no point retrying.
        if any(code in last for code in ("HTTP 409", "HTTP 404", "HTTP 403", "HTTP 451")):
            break
    raise RuntimeError(last or "gh command failed")


def gh_json(args: list[str]):
    return json.loads(gh(args) or "null")


def local_tz() -> str:
    tz = os.environ.get("TZ")
    if tz:
        return tz
    try:
        link = os.path.realpath("/etc/localtime")
        if "zoneinfo/" in link:
            return link.split("zoneinfo/", 1)[1]
    except OSError:
        pass
    return "UTC"


def parse_date(s: str) -> dt.date:
    return dt.date.fromisoformat(s)


# ---------- data collection ----------

def list_owner_repos(owner: str) -> list[dict]:
    fields = "nameWithOwner,pushedAt,createdAt,isFork,isPrivate"
    try:
        return gh_json(["repo", "list", owner, "--limit", "2000", "--json", fields]) or []
    except RuntimeError as e:
        log(f"  ! could not list repos for {owner}: {str(e)[:120]}")
        return []


def contributed_repos(start: dt.date, end: dt.date) -> list[str]:
    """Repos outside your own orgs that GitHub counts as commit contributions (e.g. open source)."""
    q = """query($from: DateTime!, $to: DateTime!) { viewer { contributionsCollection(from: $from, to: $to) {
      commitContributionsByRepository(maxRepositories: 100) { repository { nameWithOwner } } } } }"""
    # GitHub caps this query at one year.
    frm = max(start, end - dt.timedelta(days=364))
    try:
        out = gh_json(["api", "graphql", "-f", f"query={q}",
                       "-f", f"from={frm.isoformat()}T00:00:00Z", "-f", f"to={end.isoformat()}T23:59:59Z"])
        items = out["data"]["viewer"]["contributionsCollection"]["commitContributionsByRepository"]
        return [i["repository"]["nameWithOwner"] for i in items]
    except Exception as e:  # noqa: BLE001
        log(f"  ! could not read contribution repos: {str(e)[:120]}")
        return []


def repo_meta(name: str) -> dict | None:
    try:
        r = gh_json(["api", f"repos/{name}"])
        return {"nameWithOwner": r["full_name"], "pushedAt": r["pushed_at"], "createdAt": r["created_at"],
                "isFork": r["fork"], "isPrivate": r["private"]}
    except Exception:  # noqa: BLE001
        return None


def fetch_commits(repo: str, user: str, since: str, until: str) -> tuple[str, list[dict], str]:
    jq = '.[] | {sha, date: .commit.author.date}'
    try:
        out = gh(["api", "--paginate",
                  f"repos/{repo}/commits?author={user}&since={since}&until={until}&per_page=100",
                  "--jq", jq])
    except RuntimeError as e:
        msg = str(e)
        quiet = any(c in msg for c in ("HTTP 409", "HTTP 404", "HTTP 451"))
        return repo, [], "" if quiet else msg[:120]
    rows = [json.loads(line) for line in out.splitlines() if line.strip()]
    for r in rows:
        r["repo"] = repo
    return repo, rows, ""


def fetch_languages(repo: str) -> tuple[str, dict]:
    try:
        return repo, gh_json(["api", f"repos/{repo}/languages"]) or {}
    except RuntimeError:
        return repo, {}


def fetch_avatar(url: str) -> str:
    try:
        with urllib.request.urlopen(url + ("&" if "?" in url else "?") + "s=320", timeout=20) as r:
            kind = r.headers.get_content_type() or "image/png"
            return f"data:{kind};base64," + base64.b64encode(r.read()).decode()
    except Exception:  # noqa: BLE001
        return ""


# ---------- stats ----------

def build_stats(commits: list[dict], repos: dict[str, dict], langs: dict[str, dict],
                tz: ZoneInfo, start: dt.date, end: dt.date, top_n: int, show_private: bool = False) -> dict:
    for c in commits:
        c["local"] = dt.datetime.fromisoformat(c["date"].replace("Z", "+00:00")).astimezone(tz)
    commits = [c for c in commits if start <= c["local"].date() <= end]
    if not commits:
        raise SystemExit("No commits found in that window. Check --user, --owners and the dates.")

    n = len(commits)
    by_day = collections.Counter(c["local"].date() for c in commits)
    by_hour = collections.Counter(c["local"].hour for c in commits)
    by_wd = collections.Counter(c["local"].strftime("%a") for c in commits)
    by_repo = collections.defaultdict(list)
    for c in commits:
        by_repo[c["repo"]].append(c["local"])

    # every month in the window, including empty ones
    months, y, m = {}, start.year, start.month
    while (y, m) <= (end.year, end.month):
        months[f"{y}-{m:02d}"] = 0
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    for c in commits:
        months[c["local"].strftime("%Y-%m")] += 1

    days = sorted(by_day)
    best = cur = 1
    b_start = b_end = s = days[0]
    for a, b in zip(days, days[1:]):
        if (b - a).days == 1:
            cur += 1
        else:
            cur, s = 1, b
        if cur > best:
            best, b_start, b_end = cur, s, b

    weights = collections.Counter()
    for r, ts in by_repo.items():
        L = langs.get(r) or {}
        total = sum(L.values())
        for name, size in L.items():
            weights[name] += len(ts) * size / total
    wsum = sum(weights.values()) or 1
    lang_list = [[k, round(100 * v / wsum, 1)] for k, v in weights.most_common(5)]
    other = round(100 - sum(v for _, v in lang_list), 1)
    if lang_list and other >= 0.5:
        lang_list.append(["Other", other])

    ranked = sorted(by_repo.items(), key=lambda kv: -len(kv[1]))
    top = []
    for r, ts in ranked[:top_n]:
        L = langs.get(r) or {}
        hidden = repos.get(r, {}).get("isPrivate", True) and not show_private
        top.append({"name": "Private repo" if hidden else r.split("/", 1)[1],
                    "owner": "" if hidden else r.split("/", 1)[0], "commits": len(ts),
                    "lang": max(L, key=L.get) if L else "", "days": len({t.date() for t in ts}),
                    "private": hidden})

    busiest = max(by_day.items(), key=lambda kv: kv[1])
    return {
        "commits": n,
        "activeDays": len(by_day),
        "repos": len(by_repo),
        "streak": best,
        "streakRange": [b_start.isoformat(), b_end.isoformat()],
        "months": months,
        "weekdays": {d: by_wd.get(d, 0) for d in WEEKDAYS},
        "busiest": [busiest[0].isoformat(), busiest[1]],
        "peakHour": max(range(24), key=lambda h: by_hour.get(h, 0)),
        "langs": lang_list,
        "topRepos": top,
        "topShare": round(100 * sum(t["commits"] for t in top) / n, 1),
        "daily": [[d.isoformat(), by_day[d]] for d in days],
        "privatePct": round(100 * sum(len(ts) for r, ts in by_repo.items()
                                       if repos.get(r, {}).get("isPrivate")) / n, 1),
    }


def collect(args) -> dict:
    if shutil.which("gh") is None:
        raise SystemExit("The GitHub CLI (gh) is required. Install it from https://cli.github.com and run `gh auth login`.")
    me = gh_json(["api", "user"])
    user = args.user or me["login"]
    is_me = user.lower() == me["login"].lower()
    profile = me if is_me else gh_json(["api", f"users/{user}"])

    end = parse_date(args.to) if args.to else dt.date.today()
    start = parse_date(args.from_) if args.from_ else end - dt.timedelta(days=365)
    tz = ZoneInfo(args.tz or local_tz())
    since = dt.datetime.combine(start, dt.time.min, tz).astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    until = dt.datetime.combine(end, dt.time.max, tz).astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    if args.owners:
        owners = [o.strip() for o in args.owners.split(",") if o.strip()]
    else:
        orgs = gh_json(["api", "user/orgs" if is_me else f"users/{user}/orgs", "--paginate"]) or []
        owners = [user] + [o["login"] for o in orgs]
    log(f"User @{user}, {start} to {end} ({tz.key})")
    log(f"Owners: {', '.join(owners)}")

    repos: dict[str, dict] = {}
    for o in owners:
        for r in list_owner_repos(o):
            repos[r["nameWithOwner"]] = r
    if is_me and not args.owners:
        for name in contributed_repos(start, end):
            if name not in repos and (meta := repo_meta(name)):
                repos[name] = meta

    active = [r for r in repos.values()
              if (r.get("pushedAt") or "") >= start.isoformat() and (args.forks or not r.get("isFork"))]
    log(f"Scanning {len(active)} repos pushed since {start} ...")

    commits, errors = [], []
    with ThreadPoolExecutor(args.workers) as ex:
        for i, (name, rows, err) in enumerate(ex.map(lambda r: fetch_commits(r["nameWithOwner"], user, since, until), active), 1):
            commits += rows
            if err:
                errors.append((name, err))
            if i % 25 == 0:
                log(f"  {i}/{len(active)} repos, {len(commits)} commits so far")
    for name, err in errors:
        log(f"  ! skipped {name}: {err}")

    # Count each commit once. When a repo was created with another repo's history
    # copied in, the same SHA shows up in both: keep it in the older repo.
    by_sha: dict[str, list[dict]] = collections.defaultdict(list)
    for c in commits:
        by_sha[c["sha"]].append(c)
    dupes = sum(len(v) - 1 for v in by_sha.values())
    commits = [min(v, key=lambda c: repos.get(c["repo"], {}).get("createdAt") or "") for v in by_sha.values()]
    log(f"Found {len(commits)} commits ({dupes} duplicate copies removed)")

    touched = sorted({c["repo"] for c in commits})
    with ThreadPoolExecutor(args.workers) as ex:
        langs = dict(ex.map(fetch_languages, touched))

    stats = build_stats(commits, repos, langs, tz, start, end, args.top, args.show_private)
    if args.show_private:
        owner_label = owners
    else:
        # Org memberships can be private too, so only name the user unless asked.
        others = len(owners) - (1 if user in owners else 0)
        owner_label = [user] + ([f"{others} org{'s' if others != 1 else ''}"] if others else [])
    stats.update({
        "login": profile["login"],
        "name": profile.get("name") or profile["login"],
        "avatar": fetch_avatar(profile.get("avatar_url", "")) if profile.get("avatar_url") else "",
        "start": start.isoformat(),
        "end": end.isoformat(),
        "tz": tz.key,
        "owners": owner_label,
        "dupes": dupes,
    })
    return stats


def demo_data() -> dict:
    """Made-up numbers for previewing the design without a GitHub login."""
    import random
    rnd = random.Random(7)
    end = dt.date.today()
    start = end - dt.timedelta(days=365)
    daily, d = [], start
    while d <= end:
        if d.weekday() < 5 and rnd.random() < 0.85 or rnd.random() < 0.2:
            daily.append([d.isoformat(), rnd.randint(1, 40) + (d - start).days // 12])
        d += dt.timedelta(days=1)
    months: dict[str, int] = collections.Counter()
    for k, v in daily:
        months[k[:7]] += v
    total = sum(v for _, v in daily)
    top = [("api-server", 912, "TypeScript", 160), ("mobile-app", 604, "Swift", 98), ("data-pipeline", 511, "Python", 77),
           ("design-system", 388, "TypeScript", 90), ("docs-site", 240, "MDX", 64), ("infra", 198, "HCL", 41),
           ("cli-tools", 160, "Go", 38), ("dotfiles", 95, "Shell", 30)]
    busiest = max(daily, key=lambda x: x[1])
    return {
        "login": "octocat", "name": "Example User", "avatar": "",
        "commits": total, "activeDays": len(daily), "repos": 42, "streak": 23,
        "streakRange": [(end - dt.timedelta(days=120)).isoformat(), (end - dt.timedelta(days=98)).isoformat()],
        "months": dict(sorted(months.items())), "weekdays": {"Mon": 900, "Tue": 1100, "Wed": 1040, "Thu": 980, "Fri": 700, "Sat": 120, "Sun": 90},
        "busiest": busiest, "peakHour": 15,
        "langs": [["TypeScript", 48.0], ["Python", 18.5], ["Swift", 12.0], ["Go", 8.2], ["CSS", 6.1], ["Other", 7.2]],
        "topRepos": [{"name": n, "owner": "example", "commits": c, "lang": l, "days": dd} for n, c, l, dd in top],
        "topShare": 64.0, "daily": daily, "privatePct": 0,
        "start": start.isoformat(), "end": end.isoformat(), "tz": "UTC", "owners": ["example"], "dupes": 0, "demo": True,
    }


# ---------- output ----------

def render(stats: dict, out_dir: Path, png: bool) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    # Escape so names or repo titles can never close the <script> block.
    data = (json.dumps(stats).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
            .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"))
    page = TEMPLATE.read_text().replace("__DATA__", data)
    html_path = out_dir / "wrapped.html"
    html_path.write_text(page)
    log(f"Wrote {html_path}")
    if png:
        render_pngs(page, out_dir)


def find_chrome() -> str | None:
    candidates = [os.environ.get("CHROME_PATH"),
                  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                  "/Applications/Chromium.app/Contents/MacOS/Chromium",
                  shutil.which("google-chrome"), shutil.which("google-chrome-stable"),
                  shutil.which("chromium"), shutil.which("chromium-browser"), shutil.which("chrome")]
    return next((c for c in candidates if c and Path(c).exists()), None)


def render_pngs(page: str, out_dir: Path) -> None:
    chrome = find_chrome()
    if not chrome:
        log("No Chrome or Chromium found, skipping PNGs (set CHROME_PATH to enable).")
        return
    with tempfile.TemporaryDirectory() as tmp:
        for theme in ("dark", "light"):
            for card, suffix in ((1, ""), (2, "-repos")):
                variant = page.replace('<html lang="en">', f'<html lang="en" class="export only-{card}" data-force="{theme}">', 1)
                src = Path(tmp) / f"{theme}{suffix}.html"
                src.write_text(variant)
                dst = out_dir / f"wrapped-{theme}{suffix}.png"
                for _ in range(2):  # headless Chrome occasionally crashes on first launch
                    p = subprocess.run([chrome, "--headless=new", "--disable-gpu", "--hide-scrollbars",
                                        "--force-device-scale-factor=1", "--window-size=1080,1920",
                                        "--virtual-time-budget=5000", f"--screenshot={dst}", src.as_uri()],
                                       capture_output=True)
                    if p.returncode == 0 and dst.exists():
                        break
                log(f"Wrote {dst}" if dst.exists() else f"  ! could not render {dst.name}")


def main() -> None:
    ap = argparse.ArgumentParser(description="Make a Git Wrapped poster from your real GitHub commits.")
    ap.add_argument("--user", help="GitHub login (default: the account gh is signed in as)")
    ap.add_argument("--from", dest="from_", metavar="YYYY-MM-DD", help="start date (default: 365 days before --to)")
    ap.add_argument("--to", metavar="YYYY-MM-DD", help="end date (default: today)")
    ap.add_argument("--tz", help="IANA time zone for days and hours, e.g. America/Chicago (default: system zone)")
    ap.add_argument("--owners", help="comma-separated users/orgs to scan (default: you plus every org you belong to)")
    ap.add_argument("--forks", action="store_true", help="include forked repos (skipped by default)")
    ap.add_argument("--show-private", action="store_true",
                    help="show private repo and org names on the cards (hidden as 'Private repo' by default)")
    ap.add_argument("--top", type=int, default=8, help="how many repos on the Top Repos card (default 8)")
    ap.add_argument("--out", default="out", help="output folder (default: ./out)")
    ap.add_argument("--no-png", action="store_true", help="skip the PNG exports")
    ap.add_argument("--json", action="store_true", help="also save the computed stats as stats.json")
    ap.add_argument("--workers", type=int, default=8, help="parallel GitHub requests (default 8)")
    ap.add_argument("--demo", action="store_true", help="render made-up sample data, no GitHub needed")
    args = ap.parse_args()

    try:
        if args.tz:
            ZoneInfo(args.tz)
    except ZoneInfoNotFoundError:
        raise SystemExit(f"Unknown time zone: {args.tz}")

    stats = demo_data() if args.demo else collect(args)
    out = Path(args.out)
    if args.json:
        out.mkdir(parents=True, exist_ok=True)
        (out / "stats.json").write_text(json.dumps({k: v for k, v in stats.items() if k != "avatar"}, indent=1))
    render(stats, out, png=not args.no_png)


if __name__ == "__main__":
    main()
