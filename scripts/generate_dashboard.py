#!/usr/bin/env python3
"""Generate dark-dashboard SVG assets for the ift2abir GitHub profile README.

Fetches live user statistics, contribution calendar, and repository language
breakdowns from the GitHub GraphQL API and renders five cohesive SVG panels
into ``assets/``.
"""

from __future__ import annotations

import datetime as dt
import html
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

USERNAME = os.environ.get("GITHUB_USERNAME", "ift2abir")
REPO_ROOT = Path(__file__).resolve().parent.parent
ASSETS_DIR = REPO_ROOT / "assets"

GRAPHQL_QUERY = """
query($login: String!) {
  user(login: $login) {
    login
    name
    createdAt
    followers { totalCount }
    following { totalCount }
    contributionsCollection {
      totalCommitContributions
      totalIssueContributions
      totalPullRequestContributions
      totalPullRequestReviewContributions
      restrictedContributionsCount
      contributionCalendar {
        totalContributions
        weeks {
          contributionDays {
            contributionCount
            date
          }
        }
      }
    }
    repositories(
      first: 50
      ownerAffiliations: OWNER
      privacy: PUBLIC
      orderBy: {field: STARGAZERS, direction: DESC}
    ) {
      totalCount
      nodes {
        name
        description
        url
        homepageUrl
        stargazerCount
        forkCount
        isFork
        languages(first: 10, orderBy: {field: SIZE, direction: DESC}) {
          edges {
            size
            node {
              name
              color
            }
          }
        }
      }
    }
  }
}
"""


def get_github_token() -> str:
    """Resolve GitHub API token from environment or local gh CLI."""
    for env_var in ("GH_TOKEN", "GITHUB_TOKEN"):
        token = os.environ.get(env_var, "").strip()
        if token:
            return token
    try:
        out = subprocess.check_output(
            ["gh", "auth", "token"],
            stderr=subprocess.DEVNULL,
            text=True,
        ).strip()
        if out:
            return out
    except (OSError, subprocess.CalledProcessError):
        pass
    raise RuntimeError(
        "No GitHub token found. Set GITHUB_TOKEN / GH_TOKEN or authenticate with `gh auth login`."
    )


def fetch_github_data(username: str, token: str) -> dict[str, Any]:
    """Query the GitHub GraphQL API for user metrics and repositories."""
    payload = json.dumps({"query": GRAPHQL_QUERY, "variables": {"login": username}}).encode("utf-8")
    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=payload,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": f"{username}-profile-dashboard",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"GitHub GraphQL HTTP {exc.code}: {detail}") from exc

    if "errors" in body:
        raise RuntimeError(f"GitHub GraphQL error: {body['errors']}")
    user = body.get("data", {}).get("user")
    if not user:
        raise RuntimeError(f"User '{username}' not found in GitHub GraphQL response.")
    return user


def compute_streaks(days: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute current streak, longest streak, active days, and peak day."""
    parsed = sorted(
        [(dt.date.fromisoformat(d["date"]), int(d["contributionCount"])) for d in days],
        key=lambda x: x[0],
    )
    if not parsed:
        return {
            "current_streak": 0,
            "current_range": "No activity yet",
            "longest_streak": 0,
            "longest_range": "No activity yet",
            "active_days": 0,
            "peak_count": 0,
            "peak_date": "—",
        }

    active_days = sum(1 for _, c in parsed if c > 0)
    peak_date, peak_count = max(parsed, key=lambda x: (x[1], x[0]))

    longest = 0
    longest_start = None
    longest_end = None
    run = 0
    run_start = None
    prev_date = None

    for day, count in parsed:
        if count > 0:
            if run > 0 and prev_date and (day - prev_date).days == 1:
                run += 1
            else:
                run = 1
                run_start = day
            if run >= longest:
                longest = run
                longest_start = run_start
                longest_end = day
        else:
            run = 0
            run_start = None
        prev_date = day

    # Current streak: allow today to have 0 commits if yesterday had > 0
    today = parsed[-1][0]
    by_date = dict(parsed)
    cursor = today if by_date.get(today, 0) > 0 else today - dt.timedelta(days=1)
    current = 0
    current_end = cursor if by_date.get(cursor, 0) > 0 else None
    current_start = None
    while by_date.get(cursor, 0) > 0:
        current += 1
        current_start = cursor
        cursor -= dt.timedelta(days=1)

    def fmt_range(start: dt.date | None, end: dt.date | None) -> str:
        if not start or not end:
            return "No active streak"
        if start == end:
            return start.strftime("%b %d, %Y")
        if start.year == end.year:
            return f"{start.strftime('%b %d')} – {end.strftime('%b %d, %Y')}"
        return f"{start.strftime('%b %d, %Y')} – {end.strftime('%b %d, %Y')}"

    return {
        "current_streak": current,
        "current_range": fmt_range(current_start, current_end),
        "longest_streak": longest,
        "longest_range": fmt_range(longest_start, longest_end),
        "active_days": active_days,
        "peak_count": peak_count,
        "peak_date": peak_date.strftime("%b %d") if peak_count > 0 else "—",
    }


def compute_languages(repos: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Aggregate language byte totals across non-fork public repositories."""
    totals: dict[str, dict[str, Any]] = {}
    palette_overrides = {
        "TypeScript": "#38BDF8",
        "Python": "#10B981",
        "HTML": "#F97316",
        "CSS": "#A855F7",
        "JavaScript": "#FACC15",
        "Java": "#F59E0B",
        "C": "#60A5FA",
        "Dockerfile": "#64748B",
    }
    for repo in repos:
        if repo.get("isFork"):
            continue
        for edge in repo.get("languages", {}).get("edges", []):
            name = edge["node"]["name"]
            size = int(edge["size"])
            color = palette_overrides.get(name, edge["node"].get("color") or "#94A3B8")
            if name not in totals:
                totals[name] = {"name": name, "size": 0, "color": color}
            totals[name]["size"] += size

    grand_total = sum(v["size"] for v in totals.values()) or 1
    ordered = sorted(totals.values(), key=lambda x: x["size"], reverse=True)
    result = []
    for item in ordered[:5]:
        pct = (item["size"] / grand_total) * 100.0
        result.append({**item, "pct": pct})
    remainder = sum(item["size"] for item in ordered[5:])
    if remainder > 0:
        result.append(
            {"name": "Other", "size": remainder, "color": "#475569", "pct": (remainder / grand_total) * 100.0}
        )
    return result


def esc(text: Any) -> str:
    """Escape XML special characters safely."""
    return html.escape(str(text), quote=True)


def render_hero_header() -> str:
    """Render the animated developer telemetry hero banner (900x250)."""
    return """<svg xmlns="http://www.w3.org/2000/svg" width="900" height="250" viewBox="0 0 900 250" role="img" aria-label="Ifta Abir — Software Engineering Student and Aspiring Data Science Engineer">
  <defs>
    <linearGradient id="heroBg" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#070B12"/>
      <stop offset="55%" stop-color="#0D131D"/>
      <stop offset="100%" stop-color="#091018"/>
    </linearGradient>
    <linearGradient id="accentLine" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="#10B981"/>
      <stop offset="50%" stop-color="#38BDF8"/>
      <stop offset="100%" stop-color="#10B981"/>
    </linearGradient>
    <linearGradient id="nameGrad" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="#F8FAFC"/>
      <stop offset="70%" stop-color="#E2E8F0"/>
      <stop offset="100%" stop-color="#38BDF8"/>
    </linearGradient>
    <radialGradient id="glowEmerald" cx="15%" cy="20%" r="55%">
      <stop offset="0%" stop-color="#10B981" stop-opacity="0.16"/>
      <stop offset="100%" stop-color="#10B981" stop-opacity="0"/>
    </radialGradient>
    <radialGradient id="glowBlue" cx="88%" cy="80%" r="50%">
      <stop offset="0%" stop-color="#38BDF8" stop-opacity="0.14"/>
      <stop offset="100%" stop-color="#38BDF8" stop-opacity="0"/>
    </radialGradient>
    <pattern id="microGrid" width="24" height="24" patternUnits="userSpaceOnUse">
      <path d="M 24 0 L 0 0 0 24" fill="none" stroke="#1E293B" stroke-width="0.6" stroke-opacity="0.4"/>
    </pattern>
    <clipPath id="heroClip">
      <rect x="1" y="1" width="898" height="248" rx="14"/>
    </clipPath>
    <style>
      .mono { font-family: 'JetBrains Mono', 'SFMono-Regular', Menlo, Consolas, 'Liberation Mono', monospace; }
      .sans { font-family: 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif; }
      @keyframes pulseDot {
        0%, 100% { opacity: 1; transform: scale(1); }
        50% { opacity: 0.45; transform: scale(0.85); }
      }
      @keyframes blinkCursor {
        0%, 49% { opacity: 1; }
        50%, 100% { opacity: 0; }
      }
      @keyframes scanSweep {
        0% { transform: translateX(-220px); opacity: 0; }
        25% { opacity: 0.7; }
        75% { opacity: 0.7; }
        100% { transform: translateX(920px); opacity: 0; }
      }
      @keyframes waveShift {
        0% { transform: translateX(0); }
        100% { transform: translateX(-180px); }
      }
      .pulse { animation: pulseDot 2.2s ease-in-out infinite; transform-origin: 650px 31px; }
      .cursor { animation: blinkCursor 1.05s steps(1, end) infinite; }
      .sweep { animation: scanSweep 5.5s ease-in-out infinite; }
      .wave { animation: waveShift 7s linear infinite; }
    </style>
  </defs>

  <g clip-path="url(#heroClip)">
    <rect x="0" y="0" width="900" height="250" fill="url(#heroBg)"/>
    <rect x="0" y="0" width="900" height="250" fill="url(#microGrid)"/>
    <rect x="0" y="0" width="900" height="250" fill="url(#glowEmerald)"/>
    <rect x="0" y="0" width="900" height="250" fill="url(#glowBlue)"/>

    <!-- Top accent hairline + animated sweep -->
    <rect x="0" y="0" width="900" height="3" fill="url(#accentLine)" opacity="0.85"/>
    <rect class="sweep" x="0" y="0" width="180" height="3" fill="#FFFFFF" opacity="0.55"/>

    <!-- Top status bar -->
    <text x="36" y="35" class="mono" font-size="11" font-weight="600" letter-spacing="1.4" fill="#38BDF8">// GITHUB ENGINEERING DASHBOARD</text>
    <circle cx="650" cy="31" r="4.5" fill="#10B981" class="pulse"/>
    <text x="662" y="35" class="mono" font-size="11" fill="#94A3B8">DHAKA, BD  ·  ACTIVE DEVELOPER</text>

    <!-- Main Identity -->
    <text x="36" y="96" class="sans" font-size="38" font-weight="800" letter-spacing="-0.8" fill="url(#nameGrad)">Ifta Abir</text>
    <rect x="206" y="72" width="92" height="24" rx="12" fill="#10B981" fill-opacity="0.12" stroke="#10B981" stroke-opacity="0.4"/>
    <text x="252" y="88" text-anchor="middle" class="mono" font-size="12" font-weight="600" fill="#34D399">@ift2abir</text>

    <!-- Animated Role Prompt -->
    <rect x="36" y="114" width="520" height="34" rx="8" fill="#0D1420" stroke="#1E293B" stroke-width="1"/>
    <text x="50" y="135" class="mono" font-size="12.5" fill="#10B981">&gt;_</text>
    <text x="74" y="135" class="sans" font-size="12.5" font-weight="500" fill="#E2E8F0">Software Engineering Student  ·  Aspiring Data Science Engineer  ·  Developer</text>
    <rect x="536" y="123" width="7" height="15" rx="1" fill="#38BDF8" class="cursor"/>

    <!-- Domain Interest Pills -->
    <g transform="translate(36, 166)">
      <rect x="0" y="0" width="110" height="26" rx="6" fill="#111827" stroke="#1E293B"/>
      <circle cx="13" cy="13" r="3" fill="#10B981"/>
      <text x="23" y="17" class="sans" font-size="11" font-weight="500" fill="#CBD5E1">Data Science</text>

      <rect x="118" y="0" width="144" height="26" rx="6" fill="#111827" stroke="#1E293B"/>
      <circle cx="131" cy="13" r="3" fill="#38BDF8"/>
      <text x="141" y="17" class="sans" font-size="11" font-weight="500" fill="#CBD5E1">Artificial Intelligence</text>

      <rect x="270" y="0" width="130" height="26" rx="6" fill="#111827" stroke="#1E293B"/>
      <circle cx="283" cy="13" r="3" fill="#10B981"/>
      <text x="293" y="17" class="sans" font-size="11" font-weight="500" fill="#CBD5E1">Web Development</text>

      <rect x="408" y="0" width="146" height="26" rx="6" fill="#111827" stroke="#1E293B"/>
      <circle cx="421" cy="13" r="3" fill="#38BDF8"/>
      <text x="431" y="17" class="sans" font-size="11" font-weight="500" fill="#CBD5E1">Software Engineering</text>
    </g>

    <!-- Right Telemetry Metadata Card -->
    <rect x="606" y="48" width="258" height="168" rx="10" fill="#0B1018" stroke="#1E293B" stroke-width="1"/>
    <text x="622" y="69" class="mono" font-size="10" font-weight="700" letter-spacing="1.2" fill="#64748B">ACADEMIC &amp; TEAM TELEMETRY</text>
    <line x1="622" y1="77" x2="848" y2="77" stroke="#1E293B" stroke-width="1"/>

    <text x="622" y="96" class="mono" font-size="9.5" fill="#64748B">UNIVERSITY</text>
    <text x="622" y="111" class="sans" font-size="12" font-weight="600" fill="#F1F5F9">Daffodil International University</text>

    <text x="622" y="131" class="mono" font-size="9.5" fill="#64748B">DEPARTMENT</text>
    <text x="622" y="146" class="sans" font-size="12" font-weight="600" fill="#CBD5E1">Software Engineering</text>

    <text x="622" y="166" class="mono" font-size="9.5" fill="#64748B">TEAM</text>
    <text x="622" y="181" class="sans" font-size="12" font-weight="600" fill="#38BDF8">DIU Neural Forge</text>

    <text x="622" y="198" class="mono" font-size="9.5" fill="#64748B">RECOGNITION</text>
    <text x="622" y="211" class="sans" font-size="11.5" font-weight="600" fill="#34D399">Idea to Unicorn Finalist</text>

    <!-- Subtle animated telemetry signal wave along bottom -->
    <g class="wave" opacity="0.45">
      <path d="M0,234 Q45,222 90,234 T180,234 T270,234 T360,234 T450,234 T540,234 T630,234 T720,234 T810,234 T900,234 T990,234 T1080,234" fill="none" stroke="url(#accentLine)" stroke-width="1.5"/>
    </g>
  </g>
  <rect x="0.5" y="0.5" width="899" height="249" rx="14" fill="none" stroke="#1E293B" stroke-width="1"/>
</svg>
"""


def render_tech_stack() -> str:
    """Render the Core Technologies & Ecosystem Exposure SVG card (900x295)."""
    # Row 1: C, Python, Java (3 cards x 272px wide, gap 18px, padding 24px -> 24+272+18+272+18+272+24 = 900)
    # Row 2: HTML5, CSS3, Git, GitHub (4 cards x 200px wide, gap 17px -> 24+200+17+200+17+200+17+200+25 = 900)
    return """<svg xmlns="http://www.w3.org/2000/svg" width="900" height="295" viewBox="0 0 900 295" role="img" aria-label="Core Technologies: C, Python, Java, HTML5, CSS3, Git, GitHub">
  <defs>
    <linearGradient id="stackBg" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#090D14"/>
      <stop offset="100%" stop-color="#0D131D"/>
    </linearGradient>
    <linearGradient id="topBarStack" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="#38BDF8"/>
      <stop offset="100%" stop-color="#10B981"/>
    </linearGradient>
    <style>
      .mono { font-family: 'JetBrains Mono', 'SFMono-Regular', Menlo, Consolas, monospace; }
      .sans { font-family: 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif; }
    </style>
  </defs>

  <rect x="0" y="0" width="900" height="295" rx="14" fill="url(#stackBg)" stroke="#1E293B" stroke-width="1"/>
  <rect x="24" y="0" width="160" height="2.5" rx="1" fill="url(#topBarStack)"/>

  <!-- Header -->
  <text x="26" y="33" class="mono" font-size="11.5" font-weight="700" letter-spacing="1.4" fill="#F8FAFC">CORE ENGINEERING STACK</text>
  <text x="874" y="33" text-anchor="end" class="mono" font-size="11" fill="#64748B">LANGUAGES · WEB · VERSION CONTROL</text>

  <!-- ROW 1: C, Python, Java -->
  <!-- Card 1: C -->
  <g transform="translate(24, 50)">
    <rect width="272" height="84" rx="10" fill="#101622" stroke="#1E293B"/>
    <rect x="0" y="16" width="3" height="52" rx="1.5" fill="#38BDF8"/>
    <g transform="translate(22, 22)">
      <path d="M20 2 L35.6 11 V29 L20 38 L4.4 29 V11 Z" fill="#00599C"/>
      <path d="M20 2 L35.6 11 L20 20 L4.4 11 Z" fill="#659AD2" fill-opacity="0.35"/>
      <path d="M25.5 16.3 A7.5 7.5 0 1 0 25.5 23.7 L23.2 22.1 A4.7 4.7 0 1 1 23.2 17.9 Z" fill="#FFFFFF"/>
    </g>
    <text x="76" y="38" class="sans" font-size="16" font-weight="700" fill="#F8FAFC">C</text>
    <text x="76" y="56" class="sans" font-size="11.5" fill="#94A3B8">Structured &amp; Systems Programming</text>
    <rect x="206" y="20" width="52" height="18" rx="5" fill="#38BDF8" fill-opacity="0.1" stroke="#38BDF8" stroke-opacity="0.35"/>
    <text x="232" y="32.5" text-anchor="middle" class="mono" font-size="9.5" font-weight="600" fill="#38BDF8">CORE</text>
  </g>

  <!-- Card 2: Python -->
  <g transform="translate(314, 50)">
    <rect width="272" height="84" rx="10" fill="#101622" stroke="#1E293B"/>
    <rect x="0" y="16" width="3" height="52" rx="1.5" fill="#10B981"/>
    <g transform="translate(22, 22) scale(1.65)">
      <path d="M11.9 1.5c-4.9 0-4.6 2.1-4.6 2.1v2.2h4.7v.7H5.5S2.4 6.1 2.4 11c0 4.9 2.7 4.7 2.7 4.7h1.6v-2.3s-.1-2.7 2.7-2.7h4.6s2.6.04 2.6-2.5V4.1s.4-2.6-4.7-2.6zm-2.5 1.5a.9.9 0 1 1 0 1.8.9.9 0 0 1 0-1.8z" fill="#38BDF8"/>
      <path d="M12.1 22.5c4.9 0 4.6-2.1 4.6-2.1v-2.2H12v-.7h6.5s3.1.4 3.1-4.5c0-4.9-2.7-4.7-2.7-4.7h-1.6v2.3s.1 2.7-2.7 2.7H10s-2.6-.04-2.6 2.5v4.1s-.4 2.6 4.7 2.6zm2.5-1.5a.9.9 0 1 1 0-1.8.9.9 0 0 1 0 1.8z" fill="#FACC15"/>
    </g>
    <text x="76" y="38" class="sans" font-size="16" font-weight="700" fill="#F8FAFC">Python</text>
    <text x="76" y="56" class="sans" font-size="11.5" fill="#94A3B8">Data Science, AI &amp; Backend APIs</text>
    <rect x="196" y="20" width="62" height="18" rx="5" fill="#10B981" fill-opacity="0.12" stroke="#10B981" stroke-opacity="0.4"/>
    <text x="227" y="32.5" text-anchor="middle" class="mono" font-size="9.5" font-weight="600" fill="#34D399">PRIMARY</text>
  </g>

  <!-- Card 3: Java -->
  <g transform="translate(604, 50)">
    <rect width="272" height="84" rx="10" fill="#101622" stroke="#1E293B"/>
    <rect x="0" y="16" width="3" height="52" rx="1.5" fill="#38BDF8"/>
    <g transform="translate(22, 22)">
      <!-- Steam + Cup -->
      <path d="M18 4 C15 8, 22 10, 18 14" fill="none" stroke="#F59E0B" stroke-width="2" stroke-linecap="round"/>
      <path d="M24 3 C21 7, 27 10, 23 14" fill="none" stroke="#F59E0B" stroke-width="2" stroke-linecap="round"/>
      <path d="M10 17 H29 V23 C29 28 24.5 31 19.5 31 C14.5 31 10 28 10 23 Z" fill="#38BDF8"/>
      <path d="M29 18.5 H32 C34 18.5 35 19.8 35 21.5 C35 23.2 34 24.5 32 24.5 H29" fill="none" stroke="#38BDF8" stroke-width="2.2"/>
      <path d="M7 34 Q19.5 37 32 34" fill="none" stroke="#F59E0B" stroke-width="2.4" stroke-linecap="round"/>
    </g>
    <text x="76" y="38" class="sans" font-size="16" font-weight="700" fill="#F8FAFC">Java</text>
    <text x="76" y="56" class="sans" font-size="11.5" fill="#94A3B8">OOP &amp; Software Architecture</text>
    <rect x="206" y="20" width="52" height="18" rx="5" fill="#38BDF8" fill-opacity="0.1" stroke="#38BDF8" stroke-opacity="0.35"/>
    <text x="232" y="32.5" text-anchor="middle" class="mono" font-size="9.5" font-weight="600" fill="#38BDF8">OOP</text>
  </g>

  <!-- ROW 2: HTML5, CSS3, Git, GitHub -->
  <!-- Card 4: HTML5 -->
  <g transform="translate(24, 150)">
    <rect width="200" height="84" rx="10" fill="#101622" stroke="#1E293B"/>
    <g transform="translate(18, 22) scale(1.6)">
      <path d="M3 2l1.6 18.1L12 22l7.4-1.9L21 2H3z" fill="#E34F26"/>
      <path d="M12 3.5v16.9l6-1.6L19.3 3.5H12z" fill="#EF652A"/>
      <path d="M12 10.1H8.7l-.2-2.4H12V5.4H6.1l.6 6.9H12v-2.2zm0 5.9l-2.6-.7-.2-1.9H6.9l.3 3.7 4.8 1.3V16z" fill="#EBEBEB"/>
      <path d="M12 10.1v2.2h3l-.3 3.1-2.7.7v2.3l4.9-1.3.7-7H12zm0-4.7v2.3h5.7l.2-2.3H12z" fill="#FFFFFF"/>
    </g>
    <text x="66" y="38" class="sans" font-size="15.5" font-weight="700" fill="#F8FAFC">HTML5</text>
    <text x="66" y="56" class="sans" font-size="11" fill="#94A3B8">Semantic Web Markup</text>
  </g>

  <!-- Card 5: CSS3 -->
  <g transform="translate(241, 150)">
    <rect width="200" height="84" rx="10" fill="#101622" stroke="#1E293B"/>
    <g transform="translate(18, 22) scale(1.6)">
      <path d="M3 2l1.6 18.1L12 22l7.4-1.9L21 2H3z" fill="#1572B6"/>
      <path d="M12 3.5v16.9l6-1.6L19.3 3.5H12z" fill="#38BDF8"/>
      <path d="M12 10.1H7l.2 2.2H12v-2.2zm0-4.7H6.6l.2 2.3H12V5.4zm0 10.6l-2.6-.7-.2-1.9H6.9l.3 3.7 4.8 1.3V16z" fill="#EBEBEB"/>
      <path d="M12 10.1v2.2h2.9l-.3 3.1-2.6.7v2.3l4.9-1.3.7-7H12zm0-4.7v2.3h5.5l-.2 2.4H12v2.2h5.1l.4-4.6L17.7 5.4H12z" fill="#FFFFFF"/>
    </g>
    <text x="66" y="38" class="sans" font-size="15.5" font-weight="700" fill="#F8FAFC">CSS3</text>
    <text x="66" y="56" class="sans" font-size="11" fill="#94A3B8">Responsive UI &amp; Layout</text>
  </g>

  <!-- Card 6: Git -->
  <g transform="translate(458, 150)">
    <rect width="200" height="84" rx="10" fill="#101622" stroke="#1E293B"/>
    <g transform="translate(18, 22) scale(1.6)">
      <path d="M21.62 11.11l-8.73-8.73a1.29 1.29 0 0 0-1.82 0L9.25 4.2l2.3 2.3a1.53 1.53 0 0 1 1.94 1.95l2.22 2.22a1.53 1.53 0 1 1-.92.87l-2.07-2.07v5.45a1.53 1.53 0 1 1-1.26-.05V9.31a1.53 1.53 0 0 1-.83-2.01L8.36 5.03l-5.98 5.98a1.29 1.29 0 0 0 0 1.82l8.73 8.73a1.29 1.29 0 0 0 1.82 0l8.69-8.69a1.29 1.29 0 0 0 0-1.76z" fill="#F05032"/>
    </g>
    <text x="66" y="38" class="sans" font-size="15.5" font-weight="700" fill="#F8FAFC">Git</text>
    <text x="66" y="56" class="sans" font-size="11" fill="#94A3B8">Version Control &amp; Flow</text>
  </g>

  <!-- Card 7: GitHub -->
  <g transform="translate(675, 150)">
    <rect width="201" height="84" rx="10" fill="#101622" stroke="#1E293B"/>
    <g transform="translate(18, 22) scale(1.6)">
      <path d="M12 .5A11.5 11.5 0 0 0 .5 12c0 5.08 3.29 9.38 7.86 10.9.58.1.79-.25.79-.55v-1.95c-3.2.7-3.87-1.54-3.87-1.54-.52-1.33-1.28-1.68-1.28-1.68-1.04-.71.08-.7.08-.7 1.15.08 1.76 1.18 1.76 1.18 1.03 1.76 2.7 1.25 3.36.96.1-.74.4-1.25.73-1.54-2.55-.29-5.24-1.28-5.24-5.68 0-1.25.45-2.28 1.18-3.08-.12-.29-.51-1.46.11-3.04 0 0 .97-.31 3.17 1.18a11 11 0 0 1 5.76 0c2.2-1.49 3.16-1.18 3.16-1.18.63 1.58.24 2.75.12 3.04.74.8 1.18 1.83 1.18 3.08 0 4.41-2.69 5.39-5.26 5.67.42.36.79 1.07.79 2.16v3.2c0 .31.21.66.8.55A11.5 11.5 0 0 0 23.5 12 11.5 11.5 0 0 0 12 .5z" fill="#F8FAFC"/>
    </g>
    <text x="66" y="38" class="sans" font-size="15.5" font-weight="700" fill="#F8FAFC">GitHub</text>
    <text x="66" y="56" class="sans" font-size="11" fill="#94A3B8">CI/CD &amp; Collaboration</text>
  </g>

  <!-- Project Ecosystem Footer Strip -->
  <rect x="24" y="250" width="852" height="30" rx="7" fill="#0D1420" stroke="#1E293B"/>
  <text x="38" y="269" class="mono" font-size="10.5" font-weight="700" fill="#64748B">PROJECT ECOSYSTEM:</text>
  <text x="184" y="269" class="mono" font-size="11" fill="#38BDF8">TypeScript</text>
  <text x="266" y="269" class="mono" font-size="11" fill="#475569">·</text>
  <text x="282" y="269" class="mono" font-size="11" fill="#34D399">FastAPI</text>
  <text x="342" y="269" class="mono" font-size="11" fill="#475569">·</text>
  <text x="358" y="269" class="mono" font-size="11" fill="#CBD5E1">React</text>
  <text x="406" y="269" class="mono" font-size="11" fill="#475569">·</text>
  <text x="422" y="269" class="mono" font-size="11" fill="#38BDF8">PostgreSQL</text>
  <text x="506" y="269" class="mono" font-size="11" fill="#475569">·</text>
  <text x="522" y="269" class="mono" font-size="11" fill="#CBD5E1">Docker</text>
  <text x="578" y="269" class="mono" font-size="11" fill="#475569">·</text>
  <text x="594" y="269" class="mono" font-size="11" fill="#34D399">Vercel</text>
  <text x="860" y="269" text-anchor="end" class="mono" font-size="10.5" fill="#64748B">VERIFIED IN REPOS</text>
</svg>
"""


def render_metrics_overview(user: dict[str, Any], streaks: dict[str, Any], langs: list[dict[str, Any]]) -> str:
    """Render the two-column GitHub Metrics & Streak Dashboard SVG (900x316)."""
    contrib = user["contributionsCollection"]
    cal = contrib["contributionCalendar"]
    total_contribs = int(cal["totalContributions"])
    total_commits = int(contrib["totalCommitContributions"])
    repos = user["repositories"]["nodes"]
    public_repos = int(user["repositories"]["totalCount"])
    total_stars = sum(int(r["stargazerCount"]) for r in repos)
    total_forks = sum(int(r["forkCount"]) for r in repos)

    created_year = user["createdAt"][:7]  # YYYY-MM

    # Build stacked language bar (width = 376px)
    bar_w = 376.0
    bar_segments = []
    cursor_x = 0.0
    for idx, lang in enumerate(langs):
        seg_w = (lang["pct"] / 100.0) * bar_w
        if idx == len(langs) - 1:
            seg_w = max(0.0, bar_w - cursor_x)
        if seg_w > 0.5:
            bar_segments.append(
                f'<rect x="{cursor_x:.2f}" y="0" width="{seg_w:.2f}" height="10" fill="{esc(lang["color"])}"/>'
            )
        cursor_x += seg_w

    # Language legend (2 columns x up to 3 rows)
    legend_items = []
    for idx, lang in enumerate(langs[:6]):
        col = idx % 2
        row = idx // 2
        lx = 24 + col * 194
        ly = 236 + row * 22
        legend_items.append(
            f'<circle cx="{lx}" cy="{ly - 4}" r="4" fill="{esc(lang["color"])}"/>'
            f'<text x="{lx + 11}" y="{ly}" class="sans" font-size="11.5" font-weight="600" fill="#E2E8F0">{esc(lang["name"])}</text>'
            f'<text x="{lx + 172}" y="{ly}" text-anchor="end" class="mono" font-size="11" fill="#94A3B8">{lang["pct"]:.1f}%</text>'
        )

    # Weekly sparkline from last 16 weeks
    weeks = cal["weeks"][-16:]
    weekly_totals = [sum(int(d["contributionCount"]) for d in w["contributionDays"]) for w in weeks]
    max_w = max(weekly_totals) if any(weekly_totals) else 1
    spark_w = 376.0
    spark_h = 54.0
    step_x = spark_w / max(len(weekly_totals) - 1, 1)
    pts = []
    for i, val in enumerate(weekly_totals):
        px = i * step_x
        py = spark_h - ((val / max_w) * (spark_h - 10)) - 4
        pts.append((px, py))

    polyline_pts = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
    area_pts = f"0,{spark_h} " + polyline_pts + f" {spark_w:.1f},{spark_h}"
    last_x, last_y = pts[-1] if pts else (spark_w, spark_h - 4)

    # Ring dashoffset for longest streak badge (circumference = 2 * pi * 30 = 188.5)
    ring_c = 188.5
    ring_fill = min(1.0, max(0.18, streaks["longest_streak"] / 14.0))
    ring_offset = ring_c * (1.0 - ring_fill)

    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="900" height="316" viewBox="0 0 900 316" role="img" aria-label="GitHub Metrics and Contribution Streak Dashboard">
  <defs>
    <linearGradient id="cardDark" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#090D14"/>
      <stop offset="100%" stop-color="#0D131D"/>
    </linearGradient>
    <linearGradient id="ringGrad" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#10B981"/>
      <stop offset="100%" stop-color="#38BDF8"/>
    </linearGradient>
    <linearGradient id="sparkFill" x1="0%" y1="0%" x2="0%" y2="100%">
      <stop offset="0%" stop-color="#38BDF8" stop-opacity="0.35"/>
      <stop offset="100%" stop-color="#10B981" stop-opacity="0.02"/>
    </linearGradient>
    <clipPath id="langBarClip">
      <rect x="0" y="0" width="376" height="10" rx="5"/>
    </clipPath>
    <style>
      .mono {{ font-family: 'JetBrains Mono', 'SFMono-Regular', Menlo, Consolas, monospace; }}
      .sans {{ font-family: 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif; }}
      @keyframes pulseLast {{
        0%, 100% {{ r: 4; opacity: 1; }}
        50% {{ r: 6; opacity: 0.6; }}
      }}
      .dotPulse {{ animation: pulseLast 2s ease-in-out infinite; }}
    </style>
  </defs>

  <!-- LEFT PANEL: GITHUB TELEMETRY & LANGUAGES -->
  <g transform="translate(0, 0)">
    <rect x="0.5" y="0.5" width="440" height="315" rx="14" fill="url(#cardDark)" stroke="#1E293B"/>
    <rect x="24" y="0" width="120" height="2.5" rx="1" fill="#10B981"/>
    <text x="24" y="32" class="mono" font-size="11.5" font-weight="700" letter-spacing="1.3" fill="#F8FAFC">GITHUB TELEMETRY</text>
    <text x="416" y="32" text-anchor="end" class="mono" font-size="10.5" fill="#64748B">SINCE {esc(created_year)}</text>

    <!-- 2x2 KPI Grid -->
    <g transform="translate(24, 48)">
      <!-- KPI 1 -->
      <rect x="0" y="0" width="190" height="60" rx="9" fill="#101622" stroke="#1E293B"/>
      <text x="14" y="21" class="mono" font-size="10" fill="#64748B">CONTRIBUTIONS (1Y)</text>
      <text x="14" y="47" class="sans" font-size="22" font-weight="800" fill="#34D399">{total_contribs}</text>

      <!-- KPI 2 -->
      <rect x="202" y="0" width="190" height="60" rx="9" fill="#101622" stroke="#1E293B"/>
      <text x="216" y="21" class="mono" font-size="10" fill="#64748B">COMMITS</text>
      <text x="216" y="47" class="sans" font-size="22" font-weight="800" fill="#38BDF8">{total_commits}</text>

      <!-- KPI 3 -->
      <rect x="0" y="70" width="190" height="60" rx="9" fill="#101622" stroke="#1E293B"/>
      <text x="14" y="91" class="mono" font-size="10" fill="#64748B">PUBLIC REPOS</text>
      <text x="14" y="117" class="sans" font-size="22" font-weight="800" fill="#F8FAFC">{public_repos}</text>

      <!-- KPI 4 -->
      <rect x="202" y="70" width="190" height="60" rx="9" fill="#101622" stroke="#1E293B"/>
      <text x="216" y="91" class="mono" font-size="10" fill="#64748B">STARS &amp; FORKS</text>
      <text x="216" y="117" class="sans" font-size="22" font-weight="800" fill="#F8FAFC">{total_stars} <tspan font-size="13" fill="#34D399">★</tspan> <tspan font-size="15" fill="#64748B">/</tspan> {total_forks} <tspan font-size="12" fill="#38BDF8">FORK</tspan></text>
    </g>

    <!-- Language Distribution -->
    <text x="24" y="204" class="mono" font-size="10.5" font-weight="700" letter-spacing="1.1" fill="#94A3B8">REPOSITORY LANGUAGE MIX</text>
    <g transform="translate(24, 212)" clip-path="url(#langBarClip)">
      <rect x="0" y="0" width="376" height="10" fill="#1E293B"/>
      {''.join(bar_segments)}
    </g>
    {''.join(legend_items)}
  </g>

  <!-- RIGHT PANEL: STREAK & VELOCITY -->
  <g transform="translate(459, 0)">
    <rect x="0.5" y="0.5" width="440" height="315" rx="14" fill="url(#cardDark)" stroke="#1E293B"/>
    <rect x="24" y="0" width="120" height="2.5" rx="1" fill="#38BDF8"/>
    <text x="24" y="32" class="mono" font-size="11.5" font-weight="700" letter-spacing="1.3" fill="#F8FAFC">STREAK &amp; VELOCITY</text>
    <text x="416" y="32" text-anchor="end" class="mono" font-size="10.5" fill="#34D399">PEAK: {streaks["peak_count"]}/DAY ({esc(streaks["peak_date"])})</text>

    <!-- 3-Column Streak Block -->
    <g transform="translate(24, 48)">
      <!-- Current Streak -->
      <rect x="0" y="0" width="124" height="130" rx="10" fill="#101622" stroke="#1E293B"/>
      <text x="62" y="24" text-anchor="middle" class="mono" font-size="10" fill="#64748B">CURRENT</text>
      <text x="62" y="66" text-anchor="middle" class="sans" font-size="30" font-weight="800" fill="#38BDF8">{streaks["current_streak"]}</text>
      <text x="62" y="84" text-anchor="middle" class="mono" font-size="10.5" fill="#94A3B8">DAYS</text>
      <text x="62" y="112" text-anchor="middle" class="sans" font-size="10" fill="#64748B">{esc(streaks["current_range"])}</text>

      <!-- Longest Streak (Featured Ring) -->
      <rect x="134" y="0" width="124" height="130" rx="10" fill="#0F1724" stroke="#10B981" stroke-opacity="0.45"/>
      <text x="196" y="24" text-anchor="middle" class="mono" font-size="10" font-weight="700" fill="#34D399">LONGEST</text>
      <circle cx="196" cy="64" r="30" fill="none" stroke="#1E293B" stroke-width="5"/>
      <circle cx="196" cy="64" r="30" fill="none" stroke="url(#ringGrad)" stroke-width="5" stroke-linecap="round"
              stroke-dasharray="{ring_c:.1f}" stroke-dashoffset="{ring_offset:.1f}" transform="rotate(-90 196 64)"/>
      <text x="196" y="72" text-anchor="middle" class="sans" font-size="22" font-weight="800" fill="#F8FAFC">{streaks["longest_streak"]}</text>
      <text x="196" y="112" text-anchor="middle" class="sans" font-size="10" fill="#94A3B8">{esc(streaks["longest_range"])}</text>

      <!-- Active Days -->
      <rect x="268" y="0" width="124" height="130" rx="10" fill="#101622" stroke="#1E293B"/>
      <text x="330" y="24" text-anchor="middle" class="mono" font-size="10" fill="#64748B">ACTIVE DAYS</text>
      <text x="330" y="66" text-anchor="middle" class="sans" font-size="30" font-weight="800" fill="#10B981">{streaks["active_days"]}</text>
      <text x="330" y="84" text-anchor="middle" class="mono" font-size="10.5" fill="#94A3B8">DAYS</text>
      <text x="330" y="112" text-anchor="middle" class="sans" font-size="10" fill="#64748B">Last 52 Weeks</text>
    </g>

    <!-- 16-Week Velocity Sparkline -->
    <text x="24" y="204" class="mono" font-size="10.5" font-weight="700" letter-spacing="1.1" fill="#94A3B8">16-WEEK CONTRIBUTION VELOCITY</text>
    <g transform="translate(24, 218)">
      <rect x="0" y="0" width="392" height="76" rx="8" fill="#0B1018" stroke="#1E293B"/>
      <line x1="8" y1="22" x2="384" y2="22" stroke="#1E293B" stroke-dasharray="3 4" stroke-width="0.8"/>
      <line x1="8" y1="44" x2="384" y2="44" stroke="#1E293B" stroke-dasharray="3 4" stroke-width="0.8"/>
      <g transform="translate(8, 10)">
        <polygon points="{area_pts}" fill="url(#sparkFill)"/>
        <polyline points="{polyline_pts}" fill="none" stroke="url(#ringGrad)" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>
        <circle cx="{last_x:.1f}" cy="{last_y:.1f}" r="4" fill="#38BDF8" class="dotPulse"/>
      </g>
    </g>
  </g>
</svg>
"""


def render_contribution_graph(user: dict[str, Any]) -> str:
    """Render the 52-week Emerald & Electric Blue Contribution Matrix SVG (900x215)."""
    cal = user["contributionsCollection"]["contributionCalendar"]
    total_contribs = int(cal["totalContributions"])
    weeks = cal["weeks"][-53:]

    def cell_fill(count: int) -> tuple[str, str]:
        if count <= 0:
            return "#141B24", "#1C2533"
        if count == 1:
            return "#065F46", "#047857"
        if count <= 3:
            return "#10B981", "#34D399"
        if count <= 6:
            return "#0EA5E9", "#38BDF8"
        return "#38BDF8", "#7DD3FC"

    start_x = 56
    start_y = 66
    cell = 12
    gap = 3.2
    step = cell + gap

    cells_svg = []
    month_labels = []
    seen_months: set[tuple[int, int]] = set()

    for w_idx, week in enumerate(weeks):
        wx = start_x + w_idx * step
        days = week["contributionDays"]
        if days:
            first_date = dt.date.fromisoformat(days[0]["date"])
            ym = (first_date.year, first_date.month)
            if ym not in seen_months and first_date.day <= 7:
                seen_months.add(ym)
                month_labels.append(
                    f'<text x="{wx:.1f}" y="54" class="mono" font-size="10" fill="#64748B">{first_date.strftime("%b")}</text>'
                )

        for d_idx, day in enumerate(days):
            wy = start_y + d_idx * step
            count = int(day["contributionCount"])
            fill, stroke = cell_fill(count)
            cells_svg.append(
                f'<rect x="{wx:.1f}" y="{wy:.1f}" width="{cell}" height="{cell}" rx="2.5" fill="{fill}" stroke="{stroke}" stroke-width="0.6"/>'
            )

    now_str = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d UTC")

    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="900" height="215" viewBox="0 0 900 215" role="img" aria-label="52-Week GitHub Contribution Matrix">
  <defs>
    <linearGradient id="matrixBg" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#090D14"/>
      <stop offset="100%" stop-color="#0D131D"/>
    </linearGradient>
    <style>
      .mono {{ font-family: 'JetBrains Mono', 'SFMono-Regular', Menlo, Consolas, monospace; }}
      .sans {{ font-family: 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif; }}
    </style>
  </defs>

  <rect x="0.5" y="0.5" width="899" height="214" rx="14" fill="url(#matrixBg)" stroke="#1E293B"/>
  <rect x="24" y="0" width="160" height="2.5" rx="1" fill="#10B981"/>

  <text x="26" y="32" class="mono" font-size="11.5" font-weight="700" letter-spacing="1.4" fill="#F8FAFC">CONTRIBUTION MATRIX</text>
  <text x="874" y="32" text-anchor="end" class="mono" font-size="11" font-weight="600" fill="#34D399">{total_contribs} CONTRIBUTIONS IN THE LAST YEAR</text>

  <!-- Weekday labels -->
  <text x="26" y="{start_y + 1*step + 9.5:.1f}" class="mono" font-size="9.5" fill="#64748B">Mon</text>
  <text x="26" y="{start_y + 3*step + 9.5:.1f}" class="mono" font-size="9.5" fill="#64748B">Wed</text>
  <text x="26" y="{start_y + 5*step + 9.5:.1f}" class="mono" font-size="9.5" fill="#64748B">Fri</text>

  <!-- Month labels -->
  {''.join(month_labels)}

  <!-- Heatmap Grid -->
  {''.join(cells_svg)}

  <!-- Footer Legend -->
  <text x="26" y="196" class="mono" font-size="10" fill="#64748B">AUTO-SYNCED TELEMETRY  ·  LAST UPDATED {esc(now_str)}</text>
  <text x="748" y="196" class="mono" font-size="10" fill="#64748B">Less</text>
  <rect x="780" y="186" width="11" height="11" rx="2" fill="#141B24" stroke="#1C2533" stroke-width="0.6"/>
  <rect x="795" y="186" width="11" height="11" rx="2" fill="#065F46" stroke="#047857" stroke-width="0.6"/>
  <rect x="810" y="186" width="11" height="11" rx="2" fill="#10B981" stroke="#34D399" stroke-width="0.6"/>
  <rect x="825" y="186" width="11" height="11" rx="2" fill="#0EA5E9" stroke="#38BDF8" stroke-width="0.6"/>
  <rect x="840" y="186" width="11" height="11" rx="2" fill="#38BDF8" stroke="#7DD3FC" stroke-width="0.6"/>
  <text x="857" y="196" class="mono" font-size="10" fill="#64748B">More</text>
</svg>
"""


def render_featured_project(user: dict[str, Any]) -> str:
    """Render the Featured Project Showcase SVG for NagorikBondhu (900x245)."""
    repos_by_name = {r["name"]: r for r in user["repositories"]["nodes"]}
    backend_repo = repos_by_name.get("_NagorikBondhu_", {})
    stars = int(backend_repo.get("stargazerCount", 2))
    forks = int(backend_repo.get("forkCount", 1))

    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="900" height="245" viewBox="0 0 900 245" role="img" aria-label="Featured Project: NagorikBondhu (CivicSphere AI)">
  <defs>
    <linearGradient id="projBg" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#080D15"/>
      <stop offset="55%" stop-color="#0E1623"/>
      <stop offset="100%" stop-color="#09131C"/>
    </linearGradient>
    <linearGradient id="projAccent" x1="0%" y1="0%" x2="100%" y2="0%">
      <stop offset="0%" stop-color="#10B981"/>
      <stop offset="100%" stop-color="#38BDF8"/>
    </linearGradient>
    <radialGradient id="projGlow" cx="85%" cy="22%" r="48%">
      <stop offset="0%" stop-color="#10B981" stop-opacity="0.16"/>
      <stop offset="100%" stop-color="#10B981" stop-opacity="0"/>
    </radialGradient>
    <style>
      .mono {{ font-family: 'JetBrains Mono', 'SFMono-Regular', Menlo, Consolas, monospace; }}
      .sans {{ font-family: 'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif; }}
    </style>
  </defs>

  <rect x="0.5" y="0.5" width="899" height="244" rx="14" fill="url(#projBg)" stroke="#1E293B"/>
  <rect x="0.5" y="0.5" width="899" height="244" rx="14" fill="url(#projGlow)"/>
  <rect x="28" y="0" width="200" height="2.5" rx="1" fill="url(#projAccent)"/>

  <!-- Badges Row -->
  <rect x="28" y="24" width="134" height="22" rx="6" fill="#38BDF8" fill-opacity="0.12" stroke="#38BDF8" stroke-opacity="0.4"/>
  <text x="95" y="38.5" text-anchor="middle" class="mono" font-size="10" font-weight="700" fill="#38BDF8">FEATURED PROJECT</text>

  <rect x="172" y="24" width="194" height="22" rx="6" fill="#10B981" fill-opacity="0.14" stroke="#10B981" stroke-opacity="0.5"/>
  <text x="269" y="38.5" text-anchor="middle" class="mono" font-size="10" font-weight="700" fill="#34D399">IDEA TO UNICORN FINALIST</text>

  <rect x="376" y="24" width="176" height="22" rx="6" fill="#111827" stroke="#1E293B"/>
  <text x="464" y="38.5" text-anchor="middle" class="mono" font-size="10" font-weight="600" fill="#CBD5E1">TEAM: DIU NEURAL FORGE</text>

  <text x="872" y="39" text-anchor="end" class="mono" font-size="11" fill="#94A3B8">{stars} ★  ·  {forks} FORK</text>

  <!-- Title & Summary -->
  <text x="28" y="82" class="sans" font-size="25" font-weight="800" fill="#F8FAFC">NagorikBondhu <tspan font-weight="500" fill="#38BDF8">(CivicSphere AI)</tspan></text>
  <text x="28" y="106" class="sans" font-size="13" fill="#94A3B8">AI-powered citizen assistance, Bangla-first grievance drafting, and public expenditure transparency platform for Bangladesh.</text>

  <!-- 4 Feature Modules -->
  <g transform="translate(28, 126)">
    <rect x="0" y="0" width="202" height="50" rx="8" fill="#0D1420" stroke="#1E293B"/>
    <circle cx="14" cy="18" r="3" fill="#10B981"/>
    <text x="24" y="21.5" class="sans" font-size="11.5" font-weight="600" fill="#F1F5F9">Bangla-First AI Drafting</text>
    <text x="24" y="38" class="sans" font-size="10.5" fill="#64748B">Formal civic complaints</text>

    <rect x="214" y="0" width="202" height="50" rx="8" fill="#0D1420" stroke="#1E293B"/>
    <circle cx="228" cy="18" r="3" fill="#38BDF8"/>
    <text x="238" y="21.5" class="sans" font-size="11.5" font-weight="600" fill="#F1F5F9">100m GIS Deduplication</text>
    <text x="238" y="38" class="sans" font-size="10.5" fill="#64748B">Geospatial hazard clustering</text>

    <rect x="428" y="0" width="202" height="50" rx="8" fill="#0D1420" stroke="#1E293B"/>
    <circle cx="442" cy="18" r="3" fill="#10B981"/>
    <text x="452" y="21.5" class="sans" font-size="11.5" font-weight="600" fill="#F1F5F9">BOQ Cost Auditing</text>
    <text x="452" y="38" class="sans" font-size="10.5" fill="#64748B">LGED / PWD rate checks</text>

    <rect x="642" y="0" width="202" height="50" rx="8" fill="#0D1420" stroke="#1E293B"/>
    <circle cx="656" cy="18" r="3" fill="#38BDF8"/>
    <text x="666" y="21.5" class="sans" font-size="11.5" font-weight="600" fill="#F1F5F9">Consumer Rights Tools</text>
    <text x="666" y="38" class="sans" font-size="10.5" fill="#64748B">Statutory reward calculator</text>
  </g>

  <!-- Footer Tech + Live URL CTA -->
  <line x1="28" y1="194" x2="872" y2="194" stroke="#1E293B"/>
  <text x="28" y="219" class="mono" font-size="11" fill="#94A3B8">Python  ·  TypeScript  ·  FastAPI  ·  PostgreSQL  ·  Leaflet  ·  Vercel</text>

  <rect x="620" y="203" width="252" height="26" rx="6" fill="#10B981" fill-opacity="0.14" stroke="#10B981" stroke-opacity="0.5"/>
  <text x="746" y="220" text-anchor="middle" class="mono" font-size="10.5" font-weight="700" fill="#34D399">LIVE ↗ civic-sphere-ai-ccog.vercel.app</text>
</svg>
"""


def validate_and_write(path: Path, content: str) -> None:
    """Validate SVG XML syntax and write to disk."""
    ET.fromstring(content)
    path.write_text(content, encoding="utf-8")


def main() -> int:
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    token = get_github_token()
    user = fetch_github_data(USERNAME, token)

    days = [
        d
        for w in user["contributionsCollection"]["contributionCalendar"]["weeks"]
        for d in w["contributionDays"]
    ]
    streaks = compute_streaks(days)
    langs = compute_languages(user["repositories"]["nodes"])

    outputs = {
        ASSETS_DIR / "hero-header.svg": render_hero_header(),
        ASSETS_DIR / "tech-stack.svg": render_tech_stack(),
        ASSETS_DIR / "metrics-overview.svg": render_metrics_overview(user, streaks, langs),
        ASSETS_DIR / "contribution-graph.svg": render_contribution_graph(user),
        ASSETS_DIR / "project-nagorikbondhu.svg": render_featured_project(user),
    }

    for out_path, svg in outputs.items():
        validate_and_write(out_path, svg)
        print(f"Generated {out_path.relative_to(REPO_ROOT)}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
