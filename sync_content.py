#!/usr/bin/env python3
"""
Viral Content Sync — Supabase edition
--------------------------------------
Scrapes one tracker's competitors via Apify (profiles for follower counts,
then recent posts), keeps the standout posts, and UPSERTS into the Supabase
`posts` table.

A post is kept when it clears a small noise floor AND passes ANY of three
tests (OR, not AND -- the old AND rule starved small and large accounts
alike):
  1. engagement rate  >= MIN_ER
  2. comments         >= MIN_COMMENTS
  3. engagements      >= OUTLIER_X x that account's OWN median engagements
     (median taken over the posts scraped this run -- a real baseline, so a
     5k-follower account is judged against itself, not against a 300k one)
On top of that, every account always contributes its TOP_N_PER_COMP best
posts, so a quiet week still fills the dashboard instead of showing zero.

Widening the filter costs NOTHING extra on Apify: the scrape already pulls
every post, the filter only decides what gets stored.

Upsert notes: existing posts get their metrics/video URL refreshed (fresh
CDN links let previously skipped videos transcribe); status / transcript /
ai_breakdown are never in the payload, so worked rows are never clobbered.
engagement_rate and viral_score are generated columns — never written.

Trackers: "IG" (Instagram), "XHS" (Xiaohongshu / 小红书), "TT" (TikTok) and
"FB" (Facebook pages). Run once per tracker -- the Sync Content workflow runs
IG, then XHS, then TT, then FB.

Env (required): TRACKER ("IG", "XHS", "TT" or "FB"), APIFY_TOKEN, SUPABASE_URL,
                SUPABASE_SERVICE_ROLE_KEY
Env (tuning, all optional -- set as GitHub Actions *Variables*):
     MIN_ER (0.02)  MIN_COMMENTS (15)  MIN_ENGAGE (20)  OUTLIER_X (1.5)
     TOP_N_PER_COMP (3)  MAX_PER_COMP (15)  DAYS_BACK (60)
     RESULTS_LIMIT (50)  MAX_ROWS (2500)
Env (XHS only, optional):
     XHS_ACTOR (clover_folktale~xiaohongshu-scraper)  XHS_RESULTS_LIMIT (30)
     XHS_INPUT_JSON -- full actor input for a different actor; the text
       __USERS__ is replaced by the JSON list of profiles and __LIMIT__ by
       the total item cap, e.g.
       {"mode":"user","users":__USERS__,"maxResults":__LIMIT__}
Env (TT only, optional):
     TIKTOK_ACTOR (clockworks~tiktok-scraper)  TIKTOK_RESULTS_LIMIT (30)
     TIKTOK_DOWNLOAD_VIDEOS (false) -- "true" stores the video so the voice-over
       can be transcribed; costs extra Apify credit
     TIKTOK_INPUT_JSON -- full actor input override; __USERS__ / __LIMIT__ replaced
Env (FB only, optional):
     FB_RESULTS_LIMIT (30) -- posts per page (costs $)
     FB_POSTS_ACTOR (apify~facebook-posts-scraper)
     FB_PAGES_ACTOR (apify~facebook-pages-scraper) -- follower counts
"""

import json
import re
import os
import statistics
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

TRACKER = (os.environ.get("TRACKER") or "AI").strip().upper()
SUPABASE_URL = (os.environ.get("SUPABASE_URL") or "").rstrip("/")

POLL_INTERVAL = 30
POLL_TIMEOUT = 900
PROTECTED = ("拍摄中", "已处理")


def _envf(name, default):
    try:
        return float(os.environ.get(name) or default)
    except ValueError:
        return float(default)


def _envi(name, default):
    try:
        return int(float(os.environ.get(name) or default))
    except ValueError:
        return int(default)


# --- tuning knobs (GitHub Actions Variables; defaults are the loose set) ---
MIN_ER         = _envf("MIN_ER", 0.02)        # 2% engagement rate
MIN_COMMENTS   = _envi("MIN_COMMENTS", 15)    # absolute comment count
MIN_ENGAGE     = _envi("MIN_ENGAGE", 20)      # noise floor: likes+comments
OUTLIER_X      = _envf("OUTLIER_X", 1.5)      # x the account's own median
TOP_N_PER_COMP = _envi("TOP_N_PER_COMP", 3)   # always keep each account's best N
MAX_PER_COMP   = _envi("MAX_PER_COMP", 15)    # cap per account, so one big
                                              # account cannot flood the board
DAYS_BACK      = _envi("DAYS_BACK", 60)       # lookback window (free volume)
RESULTS_LIMIT  = _envi("RESULTS_LIMIT", 50)   # posts scraped per account (costs $)
MAX_ROWS       = _envi("MAX_ROWS", 2500)      # dashboard payload cap


# ---------------------------------------------------------------------------
# HTTP helpers
# ---------------------------------------------------------------------------


def _request(url, method="GET", data=None, headers=None, timeout=60):
    hdrs = headers or {}
    body = None
    if data is not None:
        body = json.dumps(data).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            try:
                return json.loads(raw)
            except (json.JSONDecodeError, ValueError):
                return raw
    except urllib.error.HTTPError as exc:
        print(f"  HTTP {exc.code} for {method} {url[:100]}")
        print(f"  Response: {exc.read().decode('utf-8', errors='replace')[:400]}")
        raise


def sb(path, method="GET", data=None, prefer=None):
    key = os.environ["SUPABASE_SERVICE_ROLE_KEY"]
    headers = {"apikey": key, "Authorization": "Bearer " + key}
    if prefer:
        headers["Prefer"] = prefer
    return _request(f"{SUPABASE_URL}/rest/v1/{path}", method, data, headers, 60)


# ---------------------------------------------------------------------------
# Competitors (self-service list in Supabase)
# ---------------------------------------------------------------------------


def fetch_competitors():
    rows = sb(f"competitors?select=username&tracker=eq.{TRACKER}&active=is.true")
    names = []
    for r in rows:
        n = (r.get("username") or "").strip()
        if "instagram.com" in n:
            parts = [p for p in urllib.parse.urlparse(n).path.split("/") if p]
            if not parts or parts[0] in ("p", "reel", "reels", "stories", "tv"):
                print(f"  WARNING: skipping non-profile link: {n[:60]}")
                continue
            n = parts[0]
        n = n.lstrip("@").strip()
        if n:
            names.append(n)
    return names


def suggest_competitors(profile_items):
    """Rolling shortlist: replace last week's un-adopted suggestions with
    this week's most frequent unseen related profiles."""
    existing = {(r.get("username") or "").lower().lstrip("@")
                for r in sb("competitors?select=username")}
    counts = {}
    for prof in profile_items:
        for rp in (prof.get("relatedProfiles") or []):
            u = (rp.get("username") or "").strip().lower()
            if u and u not in existing:
                counts[u] = counts.get(u, 0) + 1
    top = sorted(counts.items(), key=lambda x: -x[1])[:8]
    if not top:
        print("[Suggest] no new related profiles this run")
        return
    # clear old un-adopted suggestions for this tracker
    pat = urllib.parse.quote("系统推荐*")
    sb(f"competitors?tracker=eq.{TRACKER}&active=is.false&notes=like.{pat}",
       method="DELETE", prefer="return=minimal")
    today = datetime.now(timezone.utc).date().isoformat()
    sb("competitors", method="POST", prefer="return=minimal", data=[
        {"username": u, "tracker": TRACKER, "active": False,
         "notes": f"系统推荐 {today}(相关度 {n})— 觉得好就把 active 打勾"}
        for u, n in top
    ])
    print(f"[Suggest] refreshed shortlist: {', '.join(u for u, _ in top)}")


# ---------------------------------------------------------------------------
# Apify
# ---------------------------------------------------------------------------


def run_actor(token, actor_id, actor_input, label):
    print(f"[{label}] {actor_id}...")
    result = _request(f"https://api.apify.com/v2/acts/{actor_id}/runs?token={token}",
                      "POST", actor_input, timeout=120)
    run_id = result["data"]["id"]
    print(f"  run {run_id}")
    deadline = time.time() + POLL_TIMEOUT
    while time.time() < deadline:
        time.sleep(POLL_INTERVAL)
        st = _request(f"https://api.apify.com/v2/actor-runs/{run_id}?token={token}",
                      timeout=30)["data"]
        print(f"  {st['status']}")
        if st["status"] == "SUCCEEDED":
            items = _request(
                f"https://api.apify.com/v2/datasets/{st['defaultDatasetId']}/items"
                f"?token={token}&clean=true", timeout=120)
            return items if isinstance(items, list) else []
        if st["status"] in ("FAILED", "ABORTED", "TIMED-OUT"):
            raise RuntimeError(f"Apify run ended: {st['status']}")
    # abort so a run nobody will fetch stops billing
    try:
        _request(f"https://api.apify.com/v2/actor-runs/{run_id}/abort?token={token}",
                 "POST", timeout=30)
        print(f"  aborted {run_id} to stop billing")
    except Exception as exc:
        print(f"  WARNING: could not abort {run_id}: {exc}")
    raise TimeoutError(f"run {run_id} exceeded {POLL_TIMEOUT}s — fewer competitors "
                       f"or a higher POLL_TIMEOUT needed")


# ---------------------------------------------------------------------------
# Transform
# ---------------------------------------------------------------------------


def parse_date(v):
    if isinstance(v, str) and v.strip().isdigit():
        v = int(v.strip())
    if isinstance(v, (int, float)):
        if v > 1e12:          # milliseconds (XHS)
            v = v / 1000
        return datetime.fromtimestamp(v, tz=timezone.utc).date().isoformat()
    if isinstance(v, str):
        try:
            return datetime.fromisoformat(v.replace("Z", "+00:00")).date().isoformat()
        except ValueError:
            pass
    return None


def post_type(p):
    m = {"Image": "Image", "Video": "Video", "Sidecar": "Carousel", "Reel": "Reel"}
    return m.get((p.get("type") or "").strip(),
                 "Video" if p.get("isVideo") else "Image")


def to_rows(posts, followers_map, today):
    """Group the scrape by account, judge each account against ITSELF, and
    guarantee every account contributes its best few posts."""
    by_comp, nofol, broken = {}, 0, 0
    for p in posts:
        if p.get("error") or not p.get("shortCode"):
            broken += 1
            continue
        u = (p.get("ownerUsername") or (p.get("owner") or {}).get("username") or "")
        u = u.lower().strip()
        fol = followers_map.get(u, 0)
        if not fol:
            nofol += 1
            continue
        likes = int(p.get("likesCount") or p.get("likes") or 0)
        comments = int(p.get("commentsCount") or p.get("comments") or 0)
        pt = post_type(p)
        tags = p.get("hashtags") or []
        by_comp.setdefault(u, []).append({
            "row": {
                "post_id": p["shortCode"],
                "tracker": TRACKER,
                "competitor": u,
                "caption": (p.get("caption") or "")[:5000],
                "post_type": pt,
                "likes": likes,
                "comments": comments,
                "followers": fol,
                "post_date": parse_date(p.get("timestamp")),
                "post_url": f"https://www.instagram.com/p/{p['shortCode']}/",
                "thumbnail_url": p.get("displayUrl") or p.get("imageUrl") or None,
                "video_url": p.get("videoUrl") or None,
                "hashtags": ", ".join(tags) if isinstance(tags, list) else str(tags),
                "is_video": bool(p.get("isVideo") or pt in ("Video", "Reel")),
                "last_synced": today,
            },
            "eng": likes + comments,
            "er": (likes + comments) / fol,
            "comments": comments,
            # same weighting the dashboard sorts by, so "top N" means the same thing
            "score": (likes + comments * 3) / fol * 100,
        })
    return select_rows(by_comp, nofol, broken)


def select_rows(by_comp, nofol, broken):
    """Judge each account against ITSELF and guarantee every account
    contributes its best few posts. by_comp: account -> list of records
    {row, eng, er, comments, score}. Shared by IG and XHS."""
    rows, below_total, rescued_total = [], 0, 0
    print(f"  {'账号':<24}{'抓到':>5}{'入选':>5}{'补位':>5}  基准/中位互动")
    for u in sorted(by_comp):
        recs = by_comp[u]
        engs = [r["eng"] for r in recs]
        med = statistics.median(engs) if len(engs) >= 3 else 0
        keep_ids, kept = set(), []
        for r in recs:
            if r["eng"] < MIN_ENGAGE:
                continue
            if (r["er"] >= MIN_ER
                    or r["comments"] >= MIN_COMMENTS
                    or (med > 0 and r["eng"] >= OUTLIER_X * med)):
                keep_ids.add(r["row"]["post_id"])
                kept.append(r)
        passed = len(kept)
        # safety net: a quiet account still contributes its best posts
        rescued = 0
        if passed < TOP_N_PER_COMP:
            for r in sorted(recs, key=lambda r: -r["score"]):
                if r["row"]["post_id"] in keep_ids:
                    continue
                keep_ids.add(r["row"]["post_id"])
                kept.append(r)
                rescued += 1
                if len(kept) >= TOP_N_PER_COMP:
                    break
        # cap: keep the best MAX_PER_COMP so one large account cannot flood
        capped = 0
        if len(kept) > MAX_PER_COMP:
            kept.sort(key=lambda r: -r["score"])
            capped = len(kept) - MAX_PER_COMP
            kept = kept[:MAX_PER_COMP]
        below_total += len(recs) - passed
        rescued_total += rescued
        rows.extend(r["row"] for r in kept)
        note = f" · 超额截掉 {capped}" if capped else ""
        label = recs[0]["row"]["competitor"] if TRACKER in ("XHS", "FB") else "@" + recs[0]["row"]["competitor"]
        print(f"  {label[:23]:<24}{len(recs):>5}{len(kept):>5}{rescued:>5}  "
              f"中位 {int(med)} 互动 · {recs[0]['row']['followers']:,} 粉{note}")

    print(f"  ── 合计 {len(rows)} 条入库 "
          f"({len(rows) - rescued_total} 达标 + {rescued_total} 补位) | "
          f"{below_total} 条未达标 | {nofol} 条缺粉丝数 | {broken} 条抓取失败")
    if len(rows) < 20:
        print("  提示: 内容偏少。到仓库 Settings → Variables 调松阈值，例如")
        print("        MIN_ER=0.01  MIN_COMMENTS=8  OUTLIER_X=1.2  TOP_N_PER_COMP=5")
        print("        想要每个账号更多条 → 调大 MAX_PER_COMP")
        print("        或在 Supabase 的 competitors 表多加几个竞对账号。")
    return rows


# ---------------------------------------------------------------------------
# Xiaohongshu / 小红书 (TRACKER=XHS)
#
# There is no official Apify actor for XHS, so the actor is configurable
# (XHS_ACTOR / XHS_INPUT_JSON) and the parser below accepts the common field
# names used by the community actors. Default: clover_folktale's scraper in
# "user" mode, which returns one profile record (followers) plus the
# creator's recent notes in a single run.
# ---------------------------------------------------------------------------

XHS_ACTOR = (os.environ.get("XHS_ACTOR") or "clover_folktale~xiaohongshu-scraper").strip().replace("/", "~")
XHS_RESULTS_LIMIT = _envi("XHS_RESULTS_LIMIT", 30)   # notes per creator (costs $)
XHS_PROFILE_RE = re.compile(r"xiaohongshu\.com/user/profile/([0-9a-zA-Z]+)")
XHS_ID_RE = re.compile(r"^[0-9a-f]{24}$", re.I)


def xhs_competitors():
    """competitors.username for XHS = profile link or 24-char user id."""
    rows = sb("competitors?select=username&tracker=eq.XHS&active=is.true")
    out = []
    for r in rows:
        raw = (r.get("username") or "").strip()
        m = XHS_PROFILE_RE.search(raw)
        uid = m.group(1) if m else raw.lstrip("@").strip()
        if not uid:
            continue
        if not XHS_ID_RE.match(uid):
            print(f"  WARNING: '{raw[:60]}' is not a profile link / 24-char user id "
                  f"— passing it to the actor as-is")
        out.append(uid)
    return out


def _dig(obj, *paths):
    """First non-empty value among dotted paths, e.g. 'interactInfo.likedCount'."""
    for path in paths:
        cur = obj
        for part in path.split("."):
            if isinstance(cur, dict):
                cur = cur.get(part)
            elif isinstance(cur, list) and part.isdigit() and int(part) < len(cur):
                cur = cur[int(part)]
            else:
                cur = None
                break
        if cur not in (None, "", [], {}):
            return cur
    return None


def cn_num(v):
    """'1.2万' -> 12000, '10万+' -> 100000, '3,456' -> 3456, '2k' -> 2000."""
    if v is None or isinstance(v, bool):
        return 0
    if isinstance(v, (int, float)):
        return int(v)
    t = str(v).strip().replace(",", "").replace("+", "").lower()
    mult = 1
    for suf, m in (("亿", 1e8), ("万", 1e4), ("w", 1e4), ("k", 1e3), ("m", 1e6)):
        if t.endswith(suf):
            t, mult = t[: -len(suf)], m
            break
    try:
        return int(float(t) * mult)
    except ValueError:
        return 0


def xhs_is_profile(it):
    kind = str(it.get("type") or it.get("itemType") or it.get("recordType") or "").lower()
    if kind in ("user", "profile", "creator"):
        return True
    if kind in ("note", "post"):
        return False
    return not _dig(it, "noteId", "note_id") and _dig(it, "followers", "fans", "fansCount") is not None


def xhs_tags(it):
    raw = _dig(it, "hashtags", "tags", "tagList", "tag_list") or []
    if isinstance(raw, str):
        return raw
    out = []
    for t in raw:
        name = t.get("name") if isinstance(t, dict) else t
        if name:
            out.append(str(name).strip().lstrip("#"))
    return ", ".join(out)


def xhs_to_rows(items, today):
    profiles = [it for it in items if isinstance(it, dict) and xhs_is_profile(it)]
    notes = [it for it in items if isinstance(it, dict) and not xhs_is_profile(it)]
    followers, names, links = {}, {}, {}
    for pr in profiles:
        uid = str(_dig(pr, "userId", "user_id", "id", "basicInfo.userId") or "").strip()
        if not uid:
            continue
        followers[uid] = cn_num(_dig(pr, "followers", "fans", "fansCount", "followerCount",
                                     "interactions.fans"))
        names[uid] = str(_dig(pr, "nickname", "name", "basicInfo.nickname") or uid)
        links[uid] = _dig(pr, "url", "profileUrl") or f"https://www.xiaohongshu.com/user/profile/{uid}"
    print(f"  {len(profiles)} profile records (followers for "
          f"{sum(1 for v in followers.values() if v)}), {len(notes)} notes")

    from datetime import timedelta
    cutoff = (datetime.now(timezone.utc) - timedelta(days=DAYS_BACK)).date().isoformat()
    by_comp, nofol, broken, old = {}, 0, 0, 0
    for n in notes:
        nid = str(_dig(n, "noteId", "note_id", "id") or "").strip()
        if not nid or n.get("error"):
            broken += 1
            continue
        uid = str(_dig(n, "authorId", "userId", "user.userId", "user.user_id", "author.userId",
                       "user_id") or "").strip()
        fol = followers.get(uid) or cn_num(_dig(n, "authorFollowers", "user.fans", "author.followers"))
        if not fol:
            nofol += 1
            continue
        date = parse_date(_dig(n, "publishedAt", "publishTime", "time", "createTime", "timestamp", "date"))
        if date and date < cutoff:
            old += 1
            continue
        likes = cn_num(_dig(n, "likes", "likedCount", "liked_count", "interactInfo.likedCount"))
        comments = cn_num(_dig(n, "comments", "commentCount", "comment_count", "interactInfo.commentCount"))
        collects = cn_num(_dig(n, "collects", "collectedCount", "collected_count", "interactInfo.collectedCount"))
        shares = cn_num(_dig(n, "shares", "shareCount", "share_count", "interactInfo.shareCount"))
        ntype = str(_dig(n, "noteType", "note_type", "type") or "").lower()
        is_video = ntype == "video" or bool(_dig(n, "videoUrl", "video.url", "durationSeconds"))
        title = str(_dig(n, "title", "displayTitle", "display_title") or "").strip()
        desc = str(_dig(n, "desc", "description", "content", "text") or "").strip()
        caption = title + ("\n" + desc if desc and desc != title else "") if title else desc
        name = names.get(uid) or str(_dig(n, "authorName", "nickname", "user.nickname",
                                          "user.nick_name", "author.name") or uid or "?")
        url = _dig(n, "url", "noteUrl", "link") or f"https://www.xiaohongshu.com/explore/{nid}"
        key = uid or name
        by_comp.setdefault(key, []).append({
            "row": {
                "post_id": nid,
                "tracker": "XHS",
                "competitor": name,
                "caption": caption[:5000],
                "post_type": "Video" if is_video else "Image",
                "likes": likes,
                "comments": comments,
                "collects": collects,
                "shares": shares,
                "followers": fol,
                "post_date": date,
                "post_url": url,
                "author_url": links.get(uid) or (f"https://www.xiaohongshu.com/user/profile/{uid}" if uid else None),
                "thumbnail_url": _dig(n, "coverUrl", "cover.url", "cover.urlDefault", "cover",
                                      "imageList.0.url", "images.0") or None,
                "video_url": _dig(n, "videoUrl", "video.url") or None,
                "hashtags": xhs_tags(n),
                "is_video": is_video,
                "last_synced": today,
            },
            # saves (收藏) are XHS's strongest intent signal -> count them as engagement
            "eng": likes + comments + collects,
            "er": (likes + comments + collects) / fol,
            "comments": comments,
            "score": (likes + comments * 3 + collects * 2) / fol * 100,
        })
    if old:
        print(f"  {old} notes older than {DAYS_BACK} days skipped")
    return select_rows(by_comp, nofol, broken)


def sync_xhs(token, today):
    ids = xhs_competitors()
    if not ids:
        print("No active XHS competitors in Supabase — nothing to do.")
        return []
    print(f"[XHS] {len(ids)} creators: {', '.join(ids[:6])}" + (" ..." if len(ids) > 6 else ""))
    limit = XHS_RESULTS_LIMIT * len(ids) + len(ids)   # notes + one profile record each
    tpl = (os.environ.get("XHS_INPUT_JSON") or "").strip()
    if tpl:
        actor_input = json.loads(tpl.replace("__USERS__", json.dumps(ids)).replace("__LIMIT__", str(limit)))
    else:
        actor_input = {"mode": "user", "users": ids, "maxResults": limit}
    items = run_actor(token, XHS_ACTOR, actor_input, "XHS notes")
    print(f"  scraped {len(items)} items")
    if items and isinstance(items[0], dict):
        print(f"  sample item keys: {', '.join(sorted(items[0].keys())[:25])}")
    return xhs_to_rows(items, today)


# ---------------------------------------------------------------------------
# TikTok (TRACKER=TT) — Apify's clockworks TikTok scraper by default
# ---------------------------------------------------------------------------

TIKTOK_ACTOR = (os.environ.get("TIKTOK_ACTOR") or "clockworks~tiktok-scraper").strip().replace("/", "~")
TIKTOK_RESULTS_LIMIT = _envi("TIKTOK_RESULTS_LIMIT", 30)     # videos per account (costs $)
TIKTOK_DOWNLOAD_VIDEOS = (os.environ.get("TIKTOK_DOWNLOAD_VIDEOS") or "").strip().lower() in ("1", "true", "yes")
TT_PROFILE_RE = re.compile(r"tiktok\.com/@([A-Za-z0-9_.]+)")


def tt_competitors():
    """competitors.username for TT = @handle, handle, or profile link."""
    rows = sb("competitors?select=username&tracker=eq.TT&active=is.true")
    out = []
    for r in rows:
        raw = (r.get("username") or "").strip()
        m = TT_PROFILE_RE.search(raw)
        name = m.group(1) if m else raw.lstrip("@").strip()
        if "/" in name or not name:
            print(f"  WARNING: skipping '{raw[:60]}' — use the @handle or the profile link")
            continue
        if name.lower() not in (n.lower() for n in out):
            out.append(name)
    return out


def tt_to_rows(items, today):
    from datetime import timedelta
    cutoff = (datetime.now(timezone.utc) - timedelta(days=DAYS_BACK)).date().isoformat()
    by_comp, nofol, broken, old = {}, 0, 0, 0
    for v in items:
        if not isinstance(v, dict):
            continue
        vid = str(_dig(v, "id", "videoId", "aweme_id") or "").strip()
        if not vid or v.get("error") or not vid.isdigit():
            broken += 1
            continue
        handle = str(_dig(v, "authorMeta.name", "authorMeta.uniqueId", "author.uniqueId",
                          "authorUsername") or "").strip()
        fol = cn_num(_dig(v, "authorMeta.fans", "authorMeta.followers", "authorStats.followerCount"))
        if not handle:
            broken += 1
            continue
        if not fol:
            nofol += 1
            continue
        date = parse_date(_dig(v, "createTimeISO", "createTime", "createTimeUnix"))
        if date and date < cutoff:
            old += 1
            continue
        likes = cn_num(_dig(v, "diggCount", "likes", "stats.diggCount"))
        comments = cn_num(_dig(v, "commentCount", "comments", "stats.commentCount"))
        shares = cn_num(_dig(v, "shareCount", "shares", "stats.shareCount"))
        collects = cn_num(_dig(v, "collectCount", "collects", "stats.collectCount"))
        views = cn_num(_dig(v, "playCount", "views", "stats.playCount"))
        slideshow = bool(_dig(v, "isSlideshow")) or bool(_dig(v, "slideshowImageLinks"))
        media = _dig(v, "mediaUrls.0", "videoMeta.downloadAddr") if TIKTOK_DOWNLOAD_VIDEOS else None
        tags = xhs_tags(v)
        u = handle.lower()
        by_comp.setdefault(u, []).append({
            "row": {
                "post_id": vid,
                "tracker": "TT",
                "competitor": u,
                "caption": str(_dig(v, "text", "desc", "description") or "")[:5000],
                "post_type": "Carousel" if slideshow else "Video",
                "likes": likes,
                "comments": comments,
                "collects": collects,
                "shares": shares,
                "views": views,
                "followers": fol,
                "post_date": date,
                "post_url": _dig(v, "webVideoUrl", "url") or f"https://www.tiktok.com/@{u}/video/{vid}",
                "author_url": _dig(v, "authorMeta.profileUrl") or f"https://www.tiktok.com/@{u}",
                "thumbnail_url": _dig(v, "videoMeta.coverUrl", "covers.0") or None,
                "video_url": media if (media and str(media).startswith("http")) else None,
                "hashtags": tags,
                "is_video": not slideshow,
                "last_synced": today,
            },
            "eng": likes + comments + shares + collects,
            "er": (likes + comments + shares + collects) / fol,
            "comments": comments,
            # shares and saves signal reach on TikTok, weight them like comments/saves on XHS
            "score": (likes + comments * 3 + shares * 3 + collects * 2) / fol * 100,
        })
    if old:
        print(f"  {old} videos older than {DAYS_BACK} days skipped")
    return select_rows(by_comp, nofol, broken)


def sync_tt(token, today):
    names = tt_competitors()
    if not names:
        print("No active TT competitors in Supabase — nothing to do.")
        return []
    print(f"[TT] {len(names)} accounts: {', '.join(names[:8])}" + (" ..." if len(names) > 8 else ""))
    tpl = (os.environ.get("TIKTOK_INPUT_JSON") or "").strip()
    if tpl:
        actor_input = json.loads(tpl.replace("__USERS__", json.dumps(names))
                                 .replace("__LIMIT__", str(TIKTOK_RESULTS_LIMIT)))
    else:
        actor_input = {
            "profiles": names,
            "resultsPerPage": TIKTOK_RESULTS_LIMIT,
            "profileScrapeSections": ["videos"],
            "profileSorting": "latest",
            "excludePinnedPosts": False,
            "shouldDownloadVideos": TIKTOK_DOWNLOAD_VIDEOS,
            "shouldDownloadCovers": False,
            "shouldDownloadSubtitles": False,
            "shouldDownloadSlideshowImages": False,
            "shouldDownloadAvatars": False,
        }
    items = run_actor(token, TIKTOK_ACTOR, actor_input, "TT videos")
    print(f"  scraped {len(items)} items")
    if items and isinstance(items[0], dict):
        print(f"  sample item keys: {', '.join(sorted(items[0].keys())[:25])}")
    return tt_to_rows(items, today)


# ---------------------------------------------------------------------------
# Facebook pages (TRACKER=FB) — Apify's official Facebook scrapers.
# The posts scraper has no follower count, so the pages scraper runs first
# (one cheap record per page) to get followers for the engagement rate.
# ---------------------------------------------------------------------------

FB_RESULTS_LIMIT = _envi("FB_RESULTS_LIMIT", 30)   # posts per page (costs $)
FB_POSTS_ACTOR = (os.environ.get("FB_POSTS_ACTOR") or "apify~facebook-posts-scraper").strip().replace("/", "~")
FB_PAGES_ACTOR = (os.environ.get("FB_PAGES_ACTOR") or "apify~facebook-pages-scraper").strip().replace("/", "~")
FB_PAGE_RE = re.compile(r"facebook\.com/(?:pg/)?([A-Za-z0-9_.\-]+)", re.I)


def fb_slug(u):
    m = FB_PAGE_RE.search(u or "")
    return (m.group(1) if m else (u or "").strip().strip("/@")).lower()


def fb_competitors():
    """competitors.username for FB = page link or page name (facebook.com/<name>)."""
    rows = sb("competitors?select=username&tracker=eq.FB&active=is.true")
    out, seen = [], set()
    for r in rows:
        raw = (r.get("username") or "").strip()
        slug = fb_slug(raw)
        if not slug or slug in ("profile.php", "people", "groups", "watch", "reel", "share"):
            print(f"  WARNING: skipping '{raw[:60]}' — use the public PAGE link, e.g. facebook.com/SuperRingOfficial")
            continue
        if slug not in seen:
            seen.add(slug)
            out.append(f"https://www.facebook.com/{slug}/")
    return out


def fb_to_rows(posts, followers, names, today):
    from datetime import timedelta
    cutoff = (datetime.now(timezone.utc) - timedelta(days=DAYS_BACK)).date().isoformat()
    by_comp, nofol, broken, old = {}, 0, 0, 0
    for p in posts:
        if not isinstance(p, dict):
            continue
        pid = str(_dig(p, "postId", "id") or "").strip()
        url = _dig(p, "url", "topLevelUrl", "facebookUrl")
        if not pid or not url or p.get("error"):
            broken += 1
            continue
        slug = fb_slug(_dig(p, "inputUrl", "facebookUrl", "pageUrl", "user.profileUrl") or "")
        if slug not in followers:   # profile URLs can be numeric ids — fall back to the page name
            pn = str(_dig(p, "pageName", "user.name") or "").lower()
            slug = next((k for k, t in names.items() if pn and pn in (k, t.lower())), slug)
        fol = followers.get(slug, 0)
        if not fol:
            nofol += 1
            continue
        date = parse_date(_dig(p, "time", "timestamp", "date"))
        if date and date < cutoff:
            old += 1
            continue
        likes = cn_num(_dig(p, "likes", "reactionsCount", "topReactionsCount"))
        comments = cn_num(_dig(p, "comments", "commentsCount"))
        shares = cn_num(_dig(p, "shares", "sharesCount"))
        views = cn_num(_dig(p, "viewsCount", "videoViewCount"))
        media = p.get("media") or []
        is_video = bool(views) or bool(_dig(p, "isVideo")) or any(
            isinstance(m, dict) and ("video" in str(m.get("__typename", "")).lower() or m.get("video_url"))
            for m in media)
        ptype = "Video" if is_video else ("Carousel" if len(media) > 1 else "Image")
        caption = str(_dig(p, "text", "message", "caption") or "")
        by_comp.setdefault(slug, []).append({
            "row": {
                "post_id": "fb_" + pid,          # prefix keeps FB ids apart from TikTok's numeric ids
                "tracker": "FB",
                "competitor": names.get(slug) or slug,
                "caption": caption[:5000],
                "post_type": ptype,
                "likes": likes,
                "comments": comments,
                "collects": 0,
                "shares": shares,
                "views": views,
                "followers": fol,
                "post_date": date,
                "post_url": url,
                "author_url": f"https://www.facebook.com/{slug}/",
                "thumbnail_url": _dig(p, "media.0.thumbnail", "media.0.photo_image.uri", "full_picture") or None,
                "video_url": None,
                "hashtags": ", ".join(re.findall(r"#(\w+)", caption)),
                "is_video": is_video,
                "last_synced": today,
            },
            "eng": likes + comments + shares,
            "er": (likes + comments + shares) / fol,
            "comments": comments,
            "score": (likes + comments * 3 + shares * 3) / fol * 100,
        })
    if old:
        print(f"  {old} posts older than {DAYS_BACK} days skipped")
    return select_rows(by_comp, nofol, broken)


def sync_fb(token, today):
    pages = fb_competitors()
    if not pages:
        print("No active FB competitors in Supabase — nothing to do.")
        return []
    print(f"[FB] {len(pages)} pages: {', '.join(fb_slug(u) for u in pages)}")
    followers, names = {}, {}
    try:
        info = run_actor(token, FB_PAGES_ACTOR, {"startUrls": [{"url": u} for u in pages]}, "FB pages")
        for it in info:
            if not isinstance(it, dict):
                continue
            slug = fb_slug(_dig(it, "inputUrl", "pageUrl", "facebookUrl", "url") or "")
            if slug:
                followers[slug] = cn_num(_dig(it, "followers", "followersCount", "likes"))
                names[slug] = str(_dig(it, "title", "pageName", "name") or slug)
    except Exception as exc:
        print(f"  WARNING: page follower lookup failed ({exc}) — posts will be skipped")
    print(f"  followers: " + ", ".join(f"{k} {v:,}" for k, v in followers.items()))
    posts = run_actor(token, FB_POSTS_ACTOR, {
        "startUrls": [{"url": u} for u in pages],
        "resultsLimit": FB_RESULTS_LIMIT,
        "onlyPostsNewerThan": f"{DAYS_BACK} days",
        "captionText": False,
    }, "FB posts")
    print(f"  scraped {len(posts)} posts")
    if posts and isinstance(posts[0], dict):
        print(f"  sample item keys: {', '.join(sorted(posts[0].keys())[:25])}")
    return fb_to_rows(posts, followers, names, today)


# ---------------------------------------------------------------------------
# Cleanup (dashboard weight, not Supabase limits — free tier holds 500MB)
# ---------------------------------------------------------------------------


def cleanup():
    rows = sb("posts?select=post_id,status,last_synced&order=last_synced.asc.nullsfirst")
    if len(rows) <= MAX_ROWS:
        print(f"[Cleanup] {len(rows)} rows <= {MAX_ROWS}, nothing removed")
        return
    overflow = len(rows) - MAX_ROWS
    victims = [r["post_id"] for r in rows if r.get("status") not in PROTECTED][:overflow]
    if not victims:
        print(f"[Cleanup] WARNING: {overflow} over cap but all rows carry work")
        return
    for i in range(0, len(victims), 100):
        chunk = ",".join(victims[i:i+100])  # IG shortcodes are URL-safe
        sb(f"posts?post_id=in.({chunk})",
           method="DELETE", prefer="return=minimal")
    print(f"[Cleanup] removed {len(victims)} oldest unworked rows")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def main():
    token = (os.environ.get("APIFY_TOKEN") or "").strip()
    if not token or not SUPABASE_URL or not os.environ.get("SUPABASE_SERVICE_ROLE_KEY"):
        print("ERROR: APIFY_TOKEN / SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY required")
        sys.exit(1)

    today = datetime.now(timezone.utc).date().isoformat()
    if TRACKER in ("XHS", "TT", "FB"):
        actor = {"XHS": XHS_ACTOR, "TT": TIKTOK_ACTOR, "FB": FB_POSTS_ACTOR}[TRACKER]
        print(f"  filter: ER>={MIN_ER:.1%} OR comments>={MIN_COMMENTS} OR "
              f"engagements>={OUTLIER_X}x own median | floor {MIN_ENGAGE} | "
              f"keep {TOP_N_PER_COMP}-{MAX_PER_COMP} per account | actor {actor}")
        rows = {"XHS": sync_xhs, "TT": sync_tt, "FB": sync_fb}[TRACKER](token, today)
        upsert(rows, today)
        try:
            cleanup()
        except Exception as exc:
            print(f"[Cleanup] skipped ({exc})")
        print("Done.")
        return

    names = fetch_competitors()
    if not names:
        print(f"No active {TRACKER} competitors in Supabase — nothing to do.")
        return
    print(f"[{TRACKER}] {len(names)} competitors: {', '.join(names[:8])}"
          + (" ..." if len(names) > 8 else ""))
    print(f"  filter: ER>={MIN_ER:.1%} OR comments>={MIN_COMMENTS} OR "
          f"engagements>={OUTLIER_X}x own median | floor {MIN_ENGAGE} | "
          f"keep {TOP_N_PER_COMP}-{MAX_PER_COMP} per account")

    profiles = run_actor(token, "apify~instagram-profile-scraper",
                         {"usernames": names}, "Step 1 profiles")
    followers = {}
    for pr in profiles:
        u = (pr.get("username") or "").lower().strip()
        c = pr.get("followersCount") or pr.get("followers") or 0
        if u and c:
            followers[u] = int(c)
    print(f"  followers for {len(followers)}/{len(names)}")

    try:
        suggest_competitors(profiles)
    except Exception as exc:
        print(f"[Suggest] skipped ({exc})")

    posts = run_actor(token, "apify~instagram-post-scraper",
                      {"username": names, "resultsLimit": RESULTS_LIMIT,
                       "onlyPostsNewerThan": f"{DAYS_BACK} days"}, "Step 2 posts")
    print(f"  scraped {len(posts)} posts (last {DAYS_BACK} days, "
          f"<= {RESULTS_LIMIT}/account)")

    rows = to_rows(posts, followers, today)
    upsert(rows, today)

    try:
        cleanup()
    except Exception as exc:
        print(f"[Cleanup] skipped ({exc})")

    print("Done.")


def upsert(rows, today):
    if rows:
        for i in range(0, len(rows), 100):
            sb("posts?on_conflict=post_id", method="POST", data=rows[i:i+100],
               prefer="resolution=merge-duplicates,return=minimal")
        print(f"[Upsert] {len(rows)} rows written")

        # An IG 403 usually means the CDN signature expired, not that the video
        # is gone. This sync just refreshed those URLs — clear the fail marks so
        # transcription gets another shot with the fresh links.
        mark = urllib.parse.quote("(转录失败)")
        sb(f"posts?transcript=eq.{mark}&last_synced=eq.{today}",
           method="PATCH", data={"transcript": None}, prefer="return=minimal")
        print("[Upsert] reopened previously-failed transcripts with fresh URLs")
    else:
        print("[Upsert] nothing passed the filter — check the per-account table "
              "above, then loosen the Variables or add more competitors")


if __name__ == "__main__":
    main()
