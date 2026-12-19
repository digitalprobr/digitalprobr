#!/usr/bin/env python3
"""Regenerate the dynamic sections of README.md from the owner's real GitHub repos.

Sections are replaced between marker comments:
    <!--START_SECTION:stats-->  ...  <!--END_SECTION:stats-->
    <!--START_SECTION:langs-->  ...  <!--END_SECTION:langs-->
    <!--START_SECTION:repos-->  ...  <!--END_SECTION:repos-->

Env vars:
    GH_TOKEN      token (the workflow's GITHUB_TOKEN is enough)
    GH_USER       GitHub username          (default: digitalprobr)
    PROFILE_REPO  profile repo to ignore   (default: same as GH_USER)
    EXCLUDE_REPOS comma-separated repo names to hide
    EXCLUDE_LANGS comma-separated languages to hide (default: none)
"""
import json
import os
import re
import sys
import urllib.request
from datetime import datetime, timezone

USER = os.environ.get("GH_USER", "digitalprobr")
PROFILE_REPO = os.environ.get("PROFILE_REPO", USER)
TOKEN = os.environ.get("GH_TOKEN", "")
EXCLUDE_REPOS = {r.strip() for r in os.environ.get("EXCLUDE_REPOS", "").split(",") if r.strip()}
EXCLUDE_LANGS = {l.strip() for l in os.environ.get("EXCLUDE_LANGS", "").split(",") if l.strip()}
README = os.environ.get("README_PATH", "README.md")
API = "https://api.github.com"


def api_get(path):
    req = urllib.request.Request(API + path)
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("User-Agent", f"{USER}-profile-readme")
    if TOKEN:
        req.add_header("Authorization", f"Bearer {TOKEN}")
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.load(resp)


def fetch_repos():
    repos, page = [], 1
    while True:
        batch = api_get(f"/users/{USER}/repos?per_page=100&page={page}&type=owner&sort=pushed")
        repos.extend(batch)
        if len(batch) < 100:
            return repos
        page += 1


def fetch_languages(repos):
    totals = {}
    for r in repos:
        try:
            langs = api_get(f"/repos/{USER}/{r['name']}/languages")
        except Exception as exc:  # one bad repo should not break the run
            print(f"warn: languages for {r['name']}: {exc}", file=sys.stderr)
            continue
        for lang, size in langs.items():
            if lang not in EXCLUDE_LANGS:
                totals[lang] = totals.get(lang, 0) + size
    return totals


def fetch_private_count():
    """Number of private repositories, or None when the token cannot read /user."""
    if not TOKEN:
        return None
    try:
        me = api_get("/user")
    except Exception as exc:  # the Actions GITHUB_TOKEN cannot read the account
        print(f"warn: private repo count unavailable: {exc}", file=sys.stderr)
        return None
    if not isinstance(me, dict) or (me.get("login") or "").lower() != USER.lower():
        print("warn: token does not belong to GH_USER; private count hidden", file=sys.stderr)
        return None
    value = me.get("total_private_repos")
    return value if isinstance(value, int) else None


def fetch_private_repos():
    """Private repos owned by the account, or [] when the token cannot read /user."""
    if not TOKEN:
        return []
    repos, page = [], 1
    while True:
        try:
            batch = api_get(
                f"/user/repos?per_page=100&page={page}&affiliation=owner&visibility=private"
            )
        except Exception as exc:  # token without repo scope cannot list private repos
            print(f"warn: private repos unavailable: {exc}", file=sys.stderr)
            return []
        if not isinstance(batch, list) or not batch:
            return repos
        repos.extend(batch)
        if len(batch) < 100:
            return repos
        page += 1


def fetch_private_last_commit(private_repos):
    """Newest commit timestamp across private repos (commit search cannot see them)."""
    latest = None
    for r in private_repos:
        try:
            commits = api_get(
                f"/repos/{USER}/{r['name']}/commits?per_page=1&author={USER}"
            )
            if not commits:  # commit email not linked to the account: use branch head
                commits = api_get(f"/repos/{USER}/{r['name']}/commits?per_page=1")
        except Exception as exc:  # one bad or empty repo must not break the run
            print(f"warn: commits for {r['name']}: {exc}", file=sys.stderr)
            continue
        if not commits:
            continue
        login = (commits[0].get("author") or {}).get("login") or ""
        if login.endswith("[bot]"):
            continue
        commit = commits[0].get("commit") or {}
        date = (commit.get("author") or {}).get("date") or (commit.get("committer") or {}).get("date")
        if date and (latest is None or date > latest):
            latest = date
    return latest


def fetch_last_commit():
    """ISO timestamp of the most recent commit (public + private), or None."""
    candidates = []
    try:  # public commits: search index is the only way to span all repos cheaply
        data = api_get(
            f"/search/commits?q=author:{USER}&sort=author-date&order=desc&per_page=1"
        )
        items = data.get("items") if isinstance(data, dict) else None
        if items:
            commit = items[0].get("commit") or {}
            date = (commit.get("author") or {}).get("date") or (commit.get("committer") or {}).get("date")
            if date:
                candidates.append(date)
    except Exception as exc:  # rate limit or index unavailable: private part still runs
        print(f"warn: public last commit unavailable: {exc}", file=sys.stderr)
    private = fetch_private_last_commit(fetch_private_repos())
    if private:
        candidates.append(private)
    return max(candidates) if candidates else None


def fmt_utc(iso):
    if not iso:
        return "n/a"
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).strftime(
            "%Y-%m-%d %H:%M UTC"
        )
    except ValueError:  # unexpected format: keep date + hour from the raw string
        return iso[:16].replace("T", " ") + " UTC"


def render_stats(own, private_count, last_commit=None):
    stars = sum(r["stargazers_count"] for r in own)
    # last commit authored by the account; fall back to the newest repo push
    last_txt = fmt_utc(last_commit or max((r["pushed_at"] for r in own), default=None))
    hidden = str(private_count) if private_count is not None else "—"
    return "\n".join([
        '<table align="center">',
        "  <thead>",
        "    <tr>",
        '      <th align="center">📦 Public repos</th>',
        '      <th align="center">🔒 Hidden repos</th>',
        '      <th align="center">⭐ Stars</th>',
        '      <th align="center">🕒 Last commit</th>',
        "    </tr>",
        "  </thead>",
        "  <tbody>",
        "    <tr>",
        f'      <td align="center"><b>{len(own)}</b></td>',
        f'      <td align="center"><b>{hidden}</b></td>',
        f'      <td align="center"><b>{stars}</b></td>',
        f'      <td align="center"><b>{last_txt}</b></td>',
        "    </tr>",
        "  </tbody>",
        "</table>",
    ])


def render_langs(totals, top=6, width=25):
    total = sum(totals.values())
    if not total:
        return "_No language data yet._"
    ranked = sorted(totals.items(), key=lambda kv: kv[1], reverse=True)[:top]
    name_w = max(len(n) for n, _ in ranked)
    lines = []
    for name, size in ranked:
        pct = size / total * 100
        filled = round(pct / 100 * width)
        bar = "█" * filled + "░" * (width - filled)
        lines.append(f"{name.ljust(name_w)}  {bar}  {pct:5.2f} %")
    return "```txt\n" + "\n".join(lines) + "\n```"


def render_repos(own, limit=6):
    recent = sorted(own, key=lambda r: r["pushed_at"], reverse=True)[:limit]
    rows = ["| Project | What it is | Stack | Updated |", "|---|---|---|---|"]
    for r in recent:
        desc = (r.get("description") or "").replace("|", "\\|") or "—"
        lang = r.get("language") or "—"
        rows.append(f"| [**{r['name']}**]({r['html_url']}) | {desc} | {lang} | {r['pushed_at'][:10]} |")
    return "\n".join(rows)


def replace_section(text, name, content):
    pattern = re.compile(
        rf"(<!--START_SECTION:{name}-->)(.*?)(<!--END_SECTION:{name}-->)", re.DOTALL
    )
    if not pattern.search(text):
        print(f"warn: markers for '{name}' not found in README", file=sys.stderr)
        return text
    return pattern.sub(lambda m: f"{m.group(1)}\n{content}\n{m.group(3)}", text)


def build(all_repos, languages, private_count=None):
    own = [
        r for r in all_repos
        if not r["fork"] and not r["archived"]
        and r["name"] != PROFILE_REPO and r["name"] not in EXCLUDE_REPOS
    ]
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    return {
        "stats": render_stats(own, private_count, fetch_last_commit()),
        "langs": render_langs(languages) + f"\n<sub>Calculated from the code in my public repositories · updated {stamp}</sub>",
        "repos": render_repos(own),
    }, own


def main():
    all_repos = fetch_repos()
    own = [
        r for r in all_repos
        if not r["fork"] and not r["archived"]
        and r["name"] != PROFILE_REPO and r["name"] not in EXCLUDE_REPOS
    ]
    languages = fetch_languages(own)
    sections, _ = build(all_repos, languages, fetch_private_count())

    with open(README, encoding="utf-8") as fh:
        text = fh.read()
    for name, content in sections.items():
        text = replace_section(text, name, content)
    with open(README, "w", encoding="utf-8") as fh:
        fh.write(text)
    print(f"README updated from {len(own)} repositories.")


if __name__ == "__main__":
    main()
