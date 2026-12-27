#!/usr/bin/env python3
"""
Viral Posts Dashboard Generator
--------------------------------
Pulls the posts table from Supabase and bakes a static dashboard into
docs/index.html (radar) and docs/team.html (workbench) for GitHub Pages.

- Light theme only. Bilingual UI: English / 中文 toggle (remembered per browser).
- Platforms: Instagram ("IG"), Xiaohongshu / 小红书 ("XHS"), TikTok ("TT"), Facebook ("FB").
- IG, TikTok and Facebook posts play inline via the official embed players.
  XHS has no public embed, so XHS cards show the cover and open the note.
- Status writes go straight to Supabase from the browser using the anon key
  (baked into the page). RLS + a column-level grant limit anon to updating
  the status column only, so the key is safe to publish — no login needed.
  Status VALUES stay Chinese in the database (schema constraint); only the
  on-screen labels are translated.

Env: SUPABASE_URL, SUPABASE_ANON_KEY, SUPABASE_SERVICE_ROLE_KEY,
     BRAND, SYNC_DAY (Chinese footer text), SYNC_DAY_EN (English footer text).
"""

import json
import os
import re
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

SUPABASE_URL = (os.environ.get("SUPABASE_URL") or "").rstrip("/")
SUPABASE_ANON_KEY = os.environ.get("SUPABASE_ANON_KEY", "")  # public key, baked into the page
# Set on GitHub → Settings → Secrets and variables → Actions → Variables.
# Falls back to sensible defaults so the page still builds before they're set.
BRAND = os.environ.get("BRAND") or "爆款雷达"
SYNC_DAY = os.environ.get("SYNC_DAY") or "每周"
SYNC_DAY_EN = os.environ.get("SYNC_DAY_EN") or (SYNC_DAY if SYNC_DAY.isascii() else "weekly")
STATUSES = ["未处理", "拍摄中", "已处理", "跳过"]
PLATFORMS = {"IG": "IG", "XHS": "XHS", "TT": "TT", "FB": "FB"}

# comment-bait CTA patterns — require an explicit gated keyword:
# 留言「X」 / 评论区扣X / comment "X" / comment WORD below / comment the word X / drop a comment / type "X"
BAIT_RE = re.compile(
    r"留言"
    r"|评论区(?:扣|打|回复)"
    r"|(?i:comment)\s*[\"'“”‘’『「【]"        # comment "X"
    r"|(?i:comment)\s+[A-Z0-9]{2,}\b"          # comment WORD (all-caps keyword)
    r"|(?i:comment\s+the\s+word)\b"            # comment the word X
    r"|(?i:comment\s+\S{1,20}\s+below)\b"      # comment X below
    r"|(?i:drop\s+a\s+comment)"
    r"|(?i:type)\s*[\"'“”‘’]?\S{1,20}[\"'“”‘’]?(?i:\s+below)\b",
)

OUT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "docs", "index.html")


def fetch_posts(key):
    """Fetch all rows from the Supabase posts table (paginated)."""
    rows, offset, page = [], 0, 1000
    while True:
        url = f"{SUPABASE_URL}/rest/v1/posts?select=*&order=viral_score.desc.nullslast"
        req = urllib.request.Request(url, headers={
            "apikey": key, "Authorization": "Bearer " + key,
            "Range-Unit": "items", "Range": f"{offset}-{offset+page-1}",
        })
        with urllib.request.urlopen(req, timeout=60) as resp:
            batch = json.loads(resp.read())
        rows.extend(batch)
        if len(batch) < page:
            break
        offset += page
    return rows


def normalize(r):
    post_id = str(r.get("post_id") or "").strip()
    if not post_id:
        return None
    plat = (r.get("tracker") or "IG").strip().upper()
    plat = plat if plat in PLATFORMS else "IG"
    caption = (r.get("caption") or "")[:1000]
    tr = (r.get("transcript") or "")
    brk = (r.get("ai_breakdown") or "")
    er = r.get("engagement_rate") or 0
    comp = r.get("competitor") or ""
    if plat == "XHS":
        url = r.get("post_url") or f"https://www.xiaohongshu.com/explore/{post_id}"
        author = r.get("author_url") or ""
    elif plat == "FB":
        url = r.get("post_url") or ""
        author = r.get("author_url") or ""
    elif plat == "TT":
        url = r.get("post_url") or f"https://www.tiktok.com/@{comp}/video/{post_id}"
        author = r.get("author_url") or (f"https://www.tiktok.com/@{comp}" if comp else "")
    else:
        url = r.get("post_url") or f"https://www.instagram.com/p/{post_id}/"
        author = f"https://www.instagram.com/{comp}/" if comp else ""
    return {
        "id": post_id,
        "plat": plat,
        "competitor": comp,
        "author": author,
        "caption": caption,
        "transcript": tr if tr not in ("(转录失败)", "(视频不可用)", "(无口播内容)") else "",
        "brk": "" if brk.strip() == "(拆解失败)" else brk[:600],
        "tags": r.get("hashtags") or "",
        "bait": bool(BAIT_RE.search(caption)),
        "type": r.get("post_type") or "",
        "likes": r.get("likes") or 0,
        "comments": r.get("comments") or 0,
        "collects": r.get("collects") or 0,
        "shares": r.get("shares") or 0,
        "views": r.get("views") or 0,
        "er": round(float(er) * 100, 2),
        "followers": r.get("followers") or 0,
        "date": r.get("post_date") or "",
        "url": url,
        "thumb": (r.get("thumbnail_url") or "") if plat == "XHS" else "",
        "video": bool(r.get("is_video")) or (r.get("post_type") in ("Video", "Reel")) or bool(r.get("video_url")),
        "score": float(r.get("viral_score") or 0),
        "status": r.get("status") or "未处理",
    }


# ---------------------------------------------------------------------------
# Shared front-end pieces (light theme + i18n), injected into both pages
# ---------------------------------------------------------------------------

THEME_CSS = """
  :root {
    color-scheme: light;
    --bg: #f5f6fa;
    --card: #ffffff;
    --card-hi: #fafbfd;
    --sunk: #f3f5f9;
    --border: #e3e6ed;
    --border-hi: #c9d0dc;
    --text: #151a24;
    --muted: #556070;
    --faint: #8a93a3;
    --accent: #2563eb;
    --green: #128a52;
    --orange: #c2620a;
    --pink: #d63c74;
    --red: #d33a3a;
    --xhs: #ff2442;
    --fire1: #ff7a33;
    --fire2: #ff3d63;
    --shadow: 0 1px 2px rgba(16,24,40,.04), 0 1px 3px rgba(16,24,40,.06);
    --shadow-hi: 0 10px 28px rgba(16,24,40,.10);
    --font: 'Inter', -apple-system, 'Segoe UI', 'PingFang SC', 'Microsoft YaHei', sans-serif;
    --disp: 'Space Grotesk', 'Inter', -apple-system, 'PingFang SC', 'Microsoft YaHei', sans-serif;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  html { scrollbar-color: #cfd5df var(--bg); }
  body { background: var(--bg); color: var(--text); font-family: var(--font);
    -webkit-font-smoothing: antialiased; }
  ::selection { background: rgba(37,99,235,.18); }
  ::-webkit-scrollbar { width: 10px; height: 10px; }
  ::-webkit-scrollbar-track { background: var(--bg); }
  ::-webkit-scrollbar-thumb { background: #cfd5df; border-radius: 8px; }
  ::-webkit-scrollbar-thumb:hover { background: #b9c1ce; }
  :focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; border-radius: 6px; }
  .ic { width: 14px; height: 14px; stroke: currentColor; stroke-width: 2;
    stroke-linecap: round; stroke-linejoin: round; fill: none; flex: none; }
  .lang { font-family: var(--disp); font-weight: 600; letter-spacing: .3px; }
  .pf { display: inline-flex; align-items: center; justify-content: center; font-family: var(--disp);
    font-size: 9.5px; font-weight: 700; letter-spacing: .3px; border-radius: 5px; padding: 1.5px 5px;
    line-height: 1.3; color: #fff; flex: none; }
  .pf.IG { background: linear-gradient(135deg, #f58529, #dd2a7b 55%, #8134af); }
  .pf.XHS { background: var(--xhs); }
  .pf.FB { background: #1877f2; }
  .pf.TT { background: #111; box-shadow: inset 2px 0 0 #25f4ee, inset -2px 0 0 #fe2c55; }
"""

I18N_JS = r"""
const I18N = {
  zh: {
    langBtn: 'EN', langTip: 'Switch to English',
    plat_IG: 'Instagram', plat_XHS: '小红书', plat_TT: 'TikTok', plat_FB: 'Facebook', platShort_IG: 'IG', platShort_XHS: '小红书', platShort_TT: 'TikTok', platShort_FB: 'FB',
    st_未处理: '未处理', st_拍摄中: '拍摄中', st_已处理: '已处理', st_跳过: '跳过',
    search_ph: '搜文案 / hashtag / 账号', allPlat: '全部平台', allComp: '全部账号',
    sort_x: '按 爆款倍数 (vs 自家平均)', sort_score: '按 Viral Score', sort_er: '按 互动率',
    sort_comments: '按 评论数', sort_likes: '按 点赞数', sort_views: '按 播放量 (TikTok/FB)', sort_collects: '按 收藏数 (小红书/TikTok)', sort_date: '按 最新日期',
    videoOnly: '只看视频', team: '工作台', all: '全部', quick: '快筛',
    p_px: '真爆款 ×2+', p_pn: '近7天', p_ph: '黑马', p_pb: '引流帖', trends: '爆款热词',
    empty: '没有符合条件的帖子', more: '载入更多',
    footer: '数据来源 Supabase · {sync}自动更新 · 状态更改即时同步全团队 · IG、TikTok、Facebook 由官方 embed 播放 · 小红书点封面打开原帖',
    updated: '更新于 {t}', today: '今天', daysAgo: '{n}天前',
    bNew: '新帖', bHorse: '黑马', bBait: '引流', baitTip: '「留言XX」引流打法 — 评论被引流放大,漏斗设计值得学',
    hidden: '隐藏', dragTip: '拖到上方 tab 即可归类', status: '状态',
    copyCap: '文案', copyCapTip: '复制完整文案', mic: '口播', micTip: '复制视频口播逐字稿',
    briefTip: '复制拍摄 Brief(数据+Hook+文案+口播稿)', openTip: '打开原帖', openXhs: '在小红书打开',
    tLikes: '点赞', tComments: '评论', tCollects: '收藏', tShares: '分享', tViews: '播放量', tFollowers: '粉丝',
    tScore: 'Viral Score', tX: '是自家平均热度的多少倍', tEr: '互动率',
    aiTitle: '💡 AI 拆解', moved: '✓ {c} 已移到「{s}」', failUpd: '更新失败: ', badKey: ' — 密钥无效?',
    copiedCap: '✓ 文案已复制', copiedMic: '✓ 口播稿已复制', copiedBrief: '✓ Brief 已复制,可直接发给拍摄/剪辑',
    bfRef: '🎬 爆款参考', bfAvg: '(自家平均 ×{x})', bfAi: '——— AI 拆解 ———', bfTr: '——— 口播稿 ———', bfCap: '——— 完整文案 ———',
    bfPlat: '平台',
  },
  en: {
    langBtn: '中文', langTip: '切换到中文',
    plat_IG: 'Instagram', plat_XHS: 'Xiaohongshu', plat_TT: 'TikTok', plat_FB: 'Facebook', platShort_IG: 'IG', platShort_XHS: 'XHS', platShort_TT: 'TikTok', platShort_FB: 'FB',
    st_未处理: 'To review', st_拍摄中: 'In production', st_已处理: 'Done', st_跳过: 'Skipped',
    search_ph: 'Search caption / hashtag / account', allPlat: 'All platforms', allComp: 'All accounts',
    sort_x: 'Sort: viral multiple (vs own avg)', sort_score: 'Sort: Viral Score', sort_er: 'Sort: engagement rate',
    sort_comments: 'Sort: comments', sort_likes: 'Sort: likes', sort_views: 'Sort: views (TikTok/FB)', sort_collects: 'Sort: saves (Xiaohongshu/TikTok)', sort_date: 'Sort: newest',
    videoOnly: 'Videos only', team: 'Workbench', all: 'All', quick: 'Quick filters',
    p_px: 'True viral ×2+', p_pn: 'Last 7 days', p_ph: 'Dark horse', p_pb: 'Lead-gen posts', trends: 'Viral hashtags',
    empty: 'No posts match these filters', more: 'Load more',
    footer: 'Data from Supabase · auto-updated {sync} · status changes sync to the whole team instantly · IG, TikTok and Facebook play via their official embeds · click a Xiaohongshu cover to open the note',
    updated: 'Updated {t}', today: 'today', daysAgo: '{n}d ago',
    bNew: 'New', bHorse: 'Dark horse', bBait: 'Lead-gen', baitTip: '"Comment X" lead-gen play — comments are amplified by the funnel; study the funnel design',
    hidden: 'hidden', dragTip: 'Drag onto a tab above to file it', status: 'Status',
    copyCap: 'Caption', copyCapTip: 'Copy full caption', mic: 'Script', micTip: 'Copy the video voice-over transcript',
    briefTip: 'Copy shoot brief (stats + hook + caption + script)', openTip: 'Open original post', openXhs: 'Open on Xiaohongshu',
    tLikes: 'Likes', tComments: 'Comments', tCollects: 'Saves', tShares: 'Shares', tViews: 'Views', tFollowers: 'Followers',
    tScore: 'Viral Score', tX: 'How many times the account\'s own average', tEr: 'Engagement rate',
    aiTitle: '💡 AI breakdown', moved: '✓ {c} moved to "{s}"', failUpd: 'Update failed: ', badKey: ' — invalid key?',
    copiedCap: '✓ Caption copied', copiedMic: '✓ Script copied', copiedBrief: '✓ Brief copied — send it straight to your shoot/edit team',
    bfRef: '🎬 Viral reference', bfAvg: ' (own avg ×{x})', bfAi: '——— AI breakdown ———', bfTr: '——— Script ———', bfCap: '——— Full caption ———',
    bfPlat: 'Platform',
  }
};
let LANG = (() => {
  try { const s = localStorage.getItem('lang'); if (s === 'en' || s === 'zh') return s; } catch (e) {}
  return /^zh/i.test(navigator.language || '') ? 'zh' : 'en';
})();
const t = (k, vars) => {
  let s = (I18N[LANG] && I18N[LANG][k] !== undefined) ? I18N[LANG][k] : (I18N.zh[k] !== undefined ? I18N.zh[k] : k);
  if (vars) Object.keys(vars).forEach(v => { s = s.split('{' + v + '}').join(vars[v]); });
  return s;
};
const stLabel = s => t('st_' + s);
// AI breakdown is written in Chinese; in English mode translate its four line labels
const AI_LABELS = [['Hook类型', 'Hook type'], ['结构', 'Structure'], ['为什么火', 'Why it worked'], ['改编角度', 'Adaptation angle']];
const aiText = s => LANG === 'en' ? AI_LABELS.reduce((a, [zh, en]) => a.split(zh + ':').join(en + ':').split(zh + '\uff1a').join(en + ': '), s) : s;
function applyStatic() {
  document.documentElement.lang = LANG === 'zh' ? 'zh' : 'en';
  document.querySelectorAll('[data-i18n]').forEach(el => { el.textContent = t(el.dataset.i18n); });
  document.querySelectorAll('[data-i18n-ph]').forEach(el => { el.placeholder = t(el.dataset.i18nPh); });
  document.querySelectorAll('[data-i18n-title]').forEach(el => { el.title = t(el.dataset.i18nTitle); });
  const lb = document.getElementById('langBtn');
  if (lb) { lb.textContent = t('langBtn'); lb.title = t('langTip'); }
}
function setLang(l) {
  LANG = l;
  try { localStorage.setItem('lang', l); } catch (e) {}
  applyStatic();
  if (typeof onLang === 'function') onLang();
}
"""


HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="zh">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<meta name="color-scheme" content="light only">
<meta name="theme-color" content="#ffffff">
<title>__BRAND__</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=Space+Grotesk:wght@500;600;700&display=swap" rel="stylesheet">
<style>
__THEME__
  header { position: sticky; top: 0; z-index: 50; background: rgba(255,255,255,.9);
    backdrop-filter: blur(14px); -webkit-backdrop-filter: blur(14px);
    border-bottom: 1px solid var(--border); padding: 13px 20px 12px; }
  .hrow { display: flex; flex-wrap: wrap; gap: 9px; align-items: center; max-width: 1440px; margin: 0 auto; }
  .brand { display: flex; align-items: center; gap: 10px; margin-right: auto; }
  .mark { width: 31px; height: 31px; border-radius: 9px; display: grid; place-items: center;
    background: linear-gradient(135deg, var(--fire1), var(--fire2));
    box-shadow: 0 4px 14px rgba(255,80,70,.28); }
  .mark .ic { width: 17px; height: 17px; color: #fff; }
  h1 { font-family: var(--disp); font-size: 16.5px; font-weight: 700; letter-spacing: .2px; white-space: nowrap; line-height: 1.15; }
  h1 small { display: block; color: var(--faint); font-family: var(--font); font-weight: 400;
    font-size: 10.5px; letter-spacing: 0; }

  .search { position: relative; }
  .search > .ic { position: absolute; left: 11px; top: 50%; transform: translateY(-50%);
    color: var(--faint); width: 13.5px; pointer-events: none; }
  input#fSearch { background: var(--card); color: var(--text); border: 1px solid var(--border);
    border-radius: 10px; padding: 8px 12px 8px 32px; font-size: 13px; font-family: var(--font);
    width: 220px; transition: border-color .18s, background .18s; }
  input#fSearch:hover { border-color: var(--border-hi); }
  input#fSearch:focus { border-color: var(--accent); outline: none; box-shadow: 0 0 0 3px rgba(37,99,235,.12); }
  input#fSearch::placeholder { color: var(--faint); }

  select, .btn { background: var(--card); color: var(--text); border: 1px solid var(--border);
    border-radius: 10px; padding: 8px 11px; font-size: 13px; font-family: var(--font);
    cursor: pointer; transition: border-color .18s, background .18s, color .18s;
    display: inline-flex; align-items: center; gap: 6px; text-decoration: none; }
  select:hover, .btn:hover { border-color: var(--border-hi); background: var(--card-hi); }
  .btn:active { transform: scale(.97); }
  .btn.on { border-color: var(--accent); color: var(--accent); background: rgba(37,99,235,.06); }

  .tabs { display: flex; gap: 7px; flex-wrap: wrap; max-width: 1440px; margin: 12px auto 0; }
  .tab { display: inline-flex; align-items: center; gap: 7px; background: var(--card);
    border: 1px solid var(--border); border-radius: 999px; padding: 6.5px 14px;
    font-size: 13px; color: var(--muted); cursor: pointer; user-select: none;
    transition: border-color .18s, background .18s, color .18s, transform .18s; }
  .tab:hover { border-color: var(--border-hi); color: var(--text); }
  .tab .cnt { font-family: var(--disp); font-weight: 600; font-size: 11px;
    background: rgba(16,24,40,.06); padding: 1.5px 7.5px; border-radius: 99px;
    font-variant-numeric: tabular-nums; }
  .tab.on { color: #b8331c;
    background: linear-gradient(135deg, rgba(255,122,51,.10), rgba(255,61,99,.10));
    border-color: rgba(255,90,70,.45); }
  .tab.on .cnt { background: rgba(255,90,70,.16); }
  .ptabs .tab.on { color: var(--accent); background: rgba(37,99,235,.07); border-color: rgba(37,99,235,.45); }
  .ptabs .tab.on .cnt { background: rgba(37,99,235,.12); }
  body.dragging .tab.droppable { border-style: dashed; border-color: var(--accent); }
  .tab.over { background: rgba(37,99,235,.14); color: var(--text); transform: scale(1.07); }

  .chips { display: flex; gap: 6px; flex-wrap: wrap; max-width: 1440px; margin: 9px auto 0; align-items: center; }
  .chips .lbl { font-size: 12px; color: var(--faint); margin-right: 2px; }
  .chip2 { display: inline-flex; align-items: center; gap: 5.5px; background: var(--card);
    border: 1px solid var(--border); border-radius: 999px; padding: 4.5px 12px;
    font-size: 12px; color: var(--muted); cursor: pointer; user-select: none;
    transition: border-color .18s, color .18s, background .18s;
    font-variant-numeric: tabular-nums; }
  .chip2 .ic { width: 12.5px; height: 12.5px; }
  .chip2:hover { border-color: var(--border-hi); color: var(--text); }
  .chip2.on { border-color: rgba(194,98,10,.55); color: var(--orange); background: rgba(194,98,10,.07); }

  main { max-width: 1440px; margin: 22px auto; padding: 0 20px; }
  .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(305px, 1fr)); gap: 18px; }

  .card { position: relative; background: var(--card); border: 1px solid var(--border);
    border-radius: 16px; overflow: hidden; display: flex; flex-direction: column; box-shadow: var(--shadow);
    transition: transform .22s cubic-bezier(.2,.7,.3,1), border-color .22s, box-shadow .22s;
    animation: fadeUp .45s cubic-bezier(.2,.7,.3,1) both; }
  .card:hover { transform: translateY(-3px); border-color: var(--border-hi); box-shadow: var(--shadow-hi); }
  .card.outlier::before { content: ''; position: absolute; top: 0; left: 0; right: 0; height: 3px;
    background: linear-gradient(90deg, var(--fire1), var(--fire2)); z-index: 2; }
  .card[draggable] { cursor: grab; }
  .card.lifting { opacity: .45; }
  .card.saved { border-color: var(--green); }
  @keyframes fadeUp { from { opacity: 0; transform: translateY(10px); } to { opacity: 1; transform: none; } }

  .embed { position: relative; width: 100%; aspect-ratio: 4/5; background: var(--sunk); }
  .embed iframe { position: absolute; inset: 0; width: 100%; height: 100%; border: 0; background: #fff; }
  .embed .ph { position: absolute; inset: 0; display: grid; place-items: center;
    background: linear-gradient(110deg, #eef0f4 8%, #f7f8fb 18%, #eef0f4 33%);
    background-size: 200% 100%; animation: shimmer 1.5s linear infinite; }
  .embed .ph .ic { width: 30px; height: 30px; color: #c3c9d4; stroke-width: 1.6; }
  @keyframes shimmer { to { background-position-x: -200%; } }
  .xcover { position: absolute; inset: 0; display: block; overflow: hidden; background: var(--sunk); }
  .xcover img { width: 100%; height: 100%; object-fit: cover; display: block; transition: transform .35s; }
  .xcover:hover img { transform: scale(1.03); }
  .xcover .noimg { position: absolute; inset: 0; display: grid; place-items: center; color: #c3c9d4; }
  .xcover .noimg .ic { width: 34px; height: 34px; stroke-width: 1.5; }
  .xcover .play { position: absolute; top: 50%; left: 50%; transform: translate(-50%,-50%); width: 54px; height: 54px;
    border-radius: 50%; background: rgba(0,0,0,.45); display: grid; place-items: center; }
  .xcover .play .ic { width: 24px; height: 24px; color: #fff; fill: #fff; stroke: none; }
  .xcover .open { position: absolute; left: 10px; bottom: 10px; display: inline-flex; align-items: center; gap: 6px;
    background: rgba(255,255,255,.94); color: var(--xhs); border-radius: 999px; padding: 5px 11px;
    font-size: 11.5px; font-weight: 600; box-shadow: 0 2px 8px rgba(0,0,0,.15); }
  .xcover .open .ic { width: 12px; height: 12px; }

  .meta { padding: 13px 15px 14px; display: flex; flex-direction: column; gap: 9px; }
  .row1 { display: flex; align-items: center; gap: 7px; font-size: 13px; flex-wrap: wrap; }
  .handle { color: #b3bac7; cursor: grab; display: inline-flex; }
  .handle .ic { width: 13px; height: 13px; }
  .who { font-weight: 600; color: var(--accent); text-decoration: none; max-width: 150px; overflow: hidden;
    text-overflow: ellipsis; white-space: nowrap; }
  .who:hover { text-decoration: underline; }
  .badge { display: inline-flex; align-items: center; gap: 4px; font-size: 10.5px; font-weight: 500;
    padding: 2.5px 8px; border-radius: 999px; border: 1px solid var(--border); color: var(--muted); }
  .badge .ic { width: 10.5px; height: 10.5px; }
  .badge.bnew { color: var(--pink); border-color: rgba(214,60,116,.4); background: rgba(214,60,116,.06); }
  .badge.bhorse { color: var(--orange); border-color: rgba(194,98,10,.4); background: rgba(194,98,10,.06); }
  .badge.bbait { color: var(--accent); border-color: rgba(37,99,235,.35); background: rgba(37,99,235,.06); }
  .date { margin-left: auto; color: var(--faint); font-size: 11px; font-variant-numeric: tabular-nums; }

  .nums { display: flex; gap: 6px; flex-wrap: wrap; }
  .num { display: inline-flex; align-items: center; gap: 5px; background: var(--sunk);
    border: 1px solid var(--border); border-radius: 9px; padding: 5px 9px;
    font-size: 11px; color: var(--muted); }
  .num .ic { width: 11.5px; height: 11.5px; }
  .num b { font-family: var(--disp); color: var(--text); font-size: 12.5px; font-weight: 600;
    font-variant-numeric: tabular-nums; }
  .num.hot { border-color: rgba(232,90,40,.3); background: rgba(232,90,40,.05); }
  .num.hot .ic, .num.hot b { color: #d9480f; }
  .num.x { border-color: rgba(194,98,10,.3); background: rgba(194,98,10,.05); }
  .num.x .ic, .num.x b { color: var(--orange); }
  .num.er .ic, .num.er b { color: var(--green); }
  .num.col .ic, .num.col b { color: var(--xhs); }

  .cap { color: var(--muted); font-size: 12.5px; line-height: 1.55; display: -webkit-box;
    -webkit-line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden; cursor: pointer; }
  .cap.open { -webkit-line-clamp: unset; }
  .cap b { color: var(--text); font-weight: 600; }
  .ai { border-left: 2px solid var(--orange); background: rgba(194,98,10,.06);
    padding: 8px 11px; border-radius: 0 10px 10px 0; font-size: 12px; line-height: 1.65;
    color: var(--muted); }
  .ai b { color: var(--orange); font-weight: 600; }

  .srow { display: flex; align-items: center; gap: 7px; flex-wrap: wrap; }
  .srow label { font-size: 12px; color: var(--faint); white-space: nowrap; }
  .status { flex: 1 1 128px; min-width: 128px; padding: 6px 9px; font-size: 12.5px; }
  .status.s未处理 { color: var(--muted); }
  .status.s拍摄中 { color: var(--orange); border-color: rgba(194,98,10,.45); }
  .status.s已处理 { color: var(--green); border-color: rgba(18,138,82,.45); }
  .status.s跳过 { color: var(--red); border-color: rgba(211,58,58,.45); }
  .abtn { display: inline-flex; align-items: center; gap: 5px; background: var(--sunk);
    color: var(--muted); border: 1px solid var(--border); border-radius: 9px;
    padding: 6px 10px; font-size: 11.5px; font-family: var(--font); cursor: pointer; white-space: nowrap;
    text-decoration: none; transition: color .18s, border-color .18s, transform .1s; }
  .abtn .ic { width: 12px; height: 12px; }
  .abtn:hover { color: var(--accent); border-color: rgba(37,99,235,.45); }
  .abtn:active { transform: scale(.95); }

  .more { text-align: center; margin: 28px 0 44px; }
  .more button { background: var(--card); color: var(--accent); border: 1px solid var(--border);
    border-radius: 12px; padding: 11px 30px; font-size: 14px; font-family: var(--font);
    cursor: pointer; transition: border-color .18s, background .18s; box-shadow: var(--shadow); }
  .more button:hover { border-color: var(--border-hi); background: var(--card-hi); }

  .empty { color: var(--faint); text-align: center; padding: 70px 0; display: flex;
    flex-direction: column; align-items: center; gap: 12px; font-size: 14px; }
  .empty .ic { width: 34px; height: 34px; stroke-width: 1.5; color: #c3c9d4; }

  footer { color: var(--faint); font-size: 11px; text-align: center; padding: 22px; }

  #toast { position: fixed; bottom: 26px; left: 50%; transform: translateX(-50%) translateY(8px);
    background: var(--card); color: var(--text); border: 1px solid var(--border-hi); border-radius: 11px;
    padding: 11px 20px; font-size: 13px; display: none; z-index: 99; opacity: 0;
    box-shadow: var(--shadow-hi); transition: opacity .2s, transform .2s; }
  #toast.show { display: block; opacity: 1; transform: translateX(-50%) translateY(0); }

  @media (prefers-reduced-motion: reduce) {
    * { animation: none !important; transition: none !important; }
  }
</style>
</head>
<body>
<svg style="display:none" xmlns="http://www.w3.org/2000/svg">
  <symbol id="i-flame" viewBox="0 0 24 24"><path d="M8.5 14.5A2.5 2.5 0 0 0 11 12c0-1.38-.5-2-1-3-1.072-2.143-.224-4.054 2-6 .5 2.5 2 4.9 4 6.5 2 1.6 3 3.5 3 5.5a7 7 0 1 1-14 0c0-1.153.433-2.294 1-3a2.5 2.5 0 0 0 2.5 2.5z"/></symbol>
  <symbol id="i-search" viewBox="0 0 24 24"><circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/></symbol>
  <symbol id="i-heart" viewBox="0 0 24 24"><path d="M19 14c1.49-1.46 3-3.21 3-5.5A5.5 5.5 0 0 0 16.5 3c-1.76 0-3 .5-4.5 2-1.5-1.5-2.74-2-4.5-2A5.5 5.5 0 0 0 2 8.5c0 2.29 1.51 4.04 3 5.5l7 7Z"/></symbol>
  <symbol id="i-msg" viewBox="0 0 24 24"><path d="M7.9 20A9 9 0 1 0 4 16.1L2 22Z"/></symbol>
  <symbol id="i-users" viewBox="0 0 24 24"><path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/></symbol>
  <symbol id="i-trend" viewBox="0 0 24 24"><path d="M22 7l-8.5 8.5-5-5L2 17"/><path d="M16 7h6v6"/></symbol>
  <symbol id="i-zap" viewBox="0 0 24 24"><path d="M13 2 3 14h9l-1 8 10-12h-9l1-8z"/></symbol>
  <symbol id="i-star" viewBox="0 0 24 24"><path d="M12 2l2.9 6.9 7.1.6-5.4 4.7 1.6 7-6.2-3.7-6.2 3.7 1.6-7L2 9.5l7.1-.6z"/></symbol>
  <symbol id="i-magnet" viewBox="0 0 24 24"><path d="m6 15-4-4 6.75-6.77a7.79 7.79 0 0 1 11 11L13 22l-4-4 6.39-6.36a2.14 2.14 0 0 0-3-3L6 15"/><path d="m5 8 4 4"/><path d="m12 15 4 4"/></symbol>
  <symbol id="i-copy" viewBox="0 0 24 24"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></symbol>
  <symbol id="i-clip" viewBox="0 0 24 24"><rect x="8" y="2" width="8" height="4" rx="1"/><path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2"/><path d="M9 12h6"/><path d="M9 16h6"/></symbol>
  <symbol id="i-ext" viewBox="0 0 24 24"><path d="M15 3h6v6"/><path d="M10 14 21 3"/><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/></symbol>
  <symbol id="i-video" viewBox="0 0 24 24"><path d="m10 8 6 4-6 4Z"/><rect x="2" y="4" width="20" height="16" rx="3"/></symbol>
  <symbol id="i-image" viewBox="0 0 24 24"><rect x="3" y="3" width="18" height="18" rx="2"/><circle cx="9" cy="9" r="2"/><path d="m21 15-5-5L5 21"/></symbol>
  <symbol id="i-layers" viewBox="0 0 24 24"><path d="M12 2 2 7l10 5 10-5-10-5z"/><path d="m2 17 10 5 10-5"/><path d="m2 12 10 5 10-5"/></symbol>
  <symbol id="i-grip" viewBox="0 0 24 24"><circle cx="9" cy="5" r="1"/><circle cx="9" cy="12" r="1"/><circle cx="9" cy="19" r="1"/><circle cx="15" cy="5" r="1"/><circle cx="15" cy="12" r="1"/><circle cx="15" cy="19" r="1"/></symbol>
  <symbol id="i-pct" viewBox="0 0 24 24"><path d="M19 5 5 19"/><circle cx="6.5" cy="6.5" r="2.5"/><circle cx="17.5" cy="17.5" r="2.5"/></symbol>
  <symbol id="i-mic" viewBox="0 0 24 24"><path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3z"/><path d="M19 10v2a7 7 0 0 1-14 0v-2"/><path d="M12 19v3"/></symbol>
  <symbol id="i-bookmark" viewBox="0 0 24 24"><path d="m19 21-7-4-7 4V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2v16z"/></symbol>
  <symbol id="i-share" viewBox="0 0 24 24"><path d="M4 12v8a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-8"/><path d="m16 6-4-4-4 4"/><path d="M12 2v13"/></symbol>
  <symbol id="i-eye" viewBox="0 0 24 24"><path d="M2 12s3.6-7 10-7 10 7 10 7-3.6 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/></symbol>
  <symbol id="i-playf" viewBox="0 0 24 24"><path d="M7 4.5v15l13-7.5z"/></symbol>
  <symbol id="i-globe" viewBox="0 0 24 24"><circle cx="12" cy="12" r="10"/><path d="M2 12h20"/><path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z"/></symbol>
</svg>
<header>
  <div class="hrow">
    <div class="brand">
      <div class="mark"><svg class="ic"><use href="#i-flame"/></svg></div>
      <h1>__BRAND__<small id="updated"></small></h1>
    </div>
    <div class="search"><svg class="ic"><use href="#i-search"/></svg>
      <input id="fSearch" data-i18n-ph="search_ph"></div>
    <select id="fComp"></select>
    <select id="fSort">
      <option value="x" data-i18n="sort_x"></option>
      <option value="score" data-i18n="sort_score"></option>
      <option value="er" data-i18n="sort_er"></option>
      <option value="comments" data-i18n="sort_comments"></option>
      <option value="likes" data-i18n="sort_likes"></option>
      <option value="views" data-i18n="sort_views"></option>
      <option value="collects" data-i18n="sort_collects"></option>
      <option value="date" data-i18n="sort_date"></option>
    </select>
    <button class="btn" id="fVideo"><svg class="ic"><use href="#i-video"/></svg><span data-i18n="videoOnly"></span></button>
    <a class="btn" href="team.html" target="_top" data-i18n-title="team"><svg class="ic"><use href="#i-users"/></svg><span data-i18n="team"></span></a>
    <button class="btn lang" id="langBtn"></button>
  </div>
  <div class="tabs ptabs" id="ptabs"></div>
  <div class="tabs" id="tabs"></div>
  <div class="chips" id="presets"></div>
  <div class="chips" id="trends"></div>
</header>
<main>
  <div class="grid" id="grid"></div>
  <div class="empty" id="empty" style="display:none"><svg class="ic"><use href="#i-search"/></svg><span data-i18n="empty"></span></div>
  <div class="more" id="moreWrap" style="display:none"><button id="moreBtn" data-i18n="more"></button></div>
</main>
<footer id="foot"></footer>
<div id="toast"></div>
<script id="data" type="application/json">__DATA__</script>
<script>
__I18N__
const DATA = JSON.parse(document.getElementById('data').textContent);
const SUPA = '__SUPA_URL__';
const ANON = '__SUPA_ANON__';
const STATUSES = __STATUSES__;
const SYNC = { zh: '__SYNC_DAY__', en: '__SYNC_DAY_EN__' };
const UPDATED = '__UPDATED__';
const PAGE = 48;
let shown = PAGE;
let videoOnly = false;
let curTab = '__ALL__';
let curPlat = '';

const $ = id => document.getElementById(id);
const fmt = n => n >= 1e6 ? (n/1e6).toFixed(1)+'M' : n >= 1e3 ? (n/1e3).toFixed(1)+'K' : String(n);
const I = n => '<svg class="ic"><use href="#i-' + n + '"/></svg>';
const esc = s => String(s).replace(/[&<>"']/g, ch => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));
const safeUrl = u => /^https?:\\/\\//i.test(u || '') ? u : '#';
const who = d => (d.plat === 'IG' || d.plat === 'TT' ? '@' : '') + d.competitor;
const pf = p => '<span class="pf ' + p + '">' + esc(t('platShort_' + p)) + '</span>';
const byRec = {}; DATA.forEach(d => byRec[d.id] = d);
const TRENDS = __TRENDS__;
DATA.forEach(d => {
  d.days = d.date ? Math.max(0, Math.floor((Date.now() - new Date(d.date + 'T00:00:00')) / 864e5)) : null;
  d.horse = d.followers > 0 && d.followers < 50000 && ((d.x || 0) >= 2 || d.score >= 10);
});
const PRESETS = [
  { k: 'px', icon: 'trend', f: d => (d.x || 0) >= 2 },
  { k: 'pn', icon: 'star', f: d => d.days !== null && d.days <= 7 },
  { k: 'ph', icon: 'zap', f: d => d.horse },
  { k: 'pb', icon: 'magnet', f: d => d.bait },
];
const presetOn = {};

function toast(msg, ok) {
  const el = $('toast'); el.textContent = msg; el.classList.add('show');
  el.style.borderColor = ok ? 'var(--green)' : 'var(--red)';
  clearTimeout(el._h); el._h = setTimeout(() => el.classList.remove('show'), 2600);
}

// account filter (rebuilt on language change / platform change)
function buildCompSelect() {
  const sel = $('fComp'), keep = sel.value;
  const seen = {};
  DATA.forEach(d => { if (!curPlat || d.plat === curPlat) seen[d.plat + '|' + d.competitor] = [d.plat, d.competitor]; });
  sel.innerHTML = '';
  const o0 = document.createElement('option'); o0.value = ''; o0.textContent = t('allComp'); sel.appendChild(o0);
  Object.values(seen).sort((a, b) => (a[0] + a[1].toLowerCase()).localeCompare(b[0] + b[1].toLowerCase())).forEach(([p, c]) => {
    const o = document.createElement('option'); o.value = p + '|' + c;
    o.textContent = t('platShort_' + p) + ' · ' + (p === 'IG' || p === 'TT' ? '@' : '') + c; sel.appendChild(o);
  });
  sel.value = [...sel.options].some(o => o.value === keep) ? keep : '';
}

function matchQ(d) {
  const q = ($('fSearch').value || '').trim().toLowerCase();
  return !q || (d.caption + ' ' + (d.tags || '') + ' ' + (d.transcript || '') + ' ' + (d.brk || '') + ' ' + d.competitor).toLowerCase().includes(q);
}

function platPool() {
  const c = $('fComp').value;
  return DATA.filter(d => (!c || (d.plat + '|' + d.competitor) === c) && (!videoOnly || d.video)
    && matchQ(d) && PRESETS.every(p => !presetOn[p.k] || p.f(d)));
}
function basePool() { return platPool().filter(d => !curPlat || d.plat === curPlat); }

function filtered() {
  const s = $('fSort').value;
  let arr = basePool().filter(d => curTab === '__ALL__' || d.status === curTab);
  if (s === 'date') arr.sort((a,b) => (b.date||'').localeCompare(a.date||''));
  else arr.sort((a,b) => (b[s]||0) - (a[s]||0));
  return arr;
}

let dragRec = null;

function renderPlatTabs() {
  const pool = platPool();
  const wrap = $('ptabs'); wrap.innerHTML = '';
  [['', I('globe') + esc(t('allPlat'))], ...['IG', 'XHS', 'TT', 'FB'].map(p => [p, pf(p) + esc(t('plat_' + p))])].forEach(([p, label]) => {
    const n = p ? pool.filter(d => d.plat === p).length : pool.length;
    const el = document.createElement('div');
    el.className = 'tab' + (curPlat === p ? ' on' : '');
    el.innerHTML = label + ' <span class="cnt">' + n + '</span>';
    el.onclick = () => { curPlat = p; shown = PAGE; buildCompSelect(); render(); };
    wrap.appendChild(el);
  });
}

function renderTabs() {
  const pool = basePool();
  const counts = { '__ALL__': pool.length };
  STATUSES.forEach(s => counts[s] = pool.filter(d => d.status === s).length);
  $('tabs').innerHTML = '';
  ['__ALL__', ...STATUSES].forEach(name => {
    const el = document.createElement('div');
    el.className = 'tab' + (curTab === name ? ' on' : '') + (name !== '__ALL__' ? ' droppable' : '');
    el.innerHTML = esc(name === '__ALL__' ? t('all') : stLabel(name)) + ' <span class="cnt">' + counts[name] + '</span>';
    el.onclick = () => { curTab = name; shown = PAGE; render(); };
    if (name !== '__ALL__') {
      el.ondragover = e => { if (dragRec) { e.preventDefault(); el.classList.add('over'); } };
      el.ondragleave = () => el.classList.remove('over');
      el.ondrop = e => {
        e.preventDefault(); el.classList.remove('over');
        const d = byRec[dragRec]; dragRec = null;
        if (d && d.status !== name) setStatus(d, name);
      };
    }
    $('tabs').appendChild(el);
  });
}

const io = new IntersectionObserver(entries => {
  entries.forEach(e => {
    if (e.isIntersecting) {
      const el = e.target, pid = el.dataset.pid;
      if (!el.querySelector('iframe')) {
        const f = document.createElement('iframe');
        f.src = el.dataset.plat === 'TT'
          ? 'https://www.tiktok.com/player/v1/' + pid + '?description=0&music_info=0&rel=0&native_context_menu=0'
          : el.dataset.plat === 'FB'
          ? 'https://www.facebook.com/plugins/' + (el.dataset.video ? 'video' : 'post') + '.php?href=' + encodeURIComponent(el.dataset.url) + '&show_text=false&width=500'
          : 'https://www.instagram.com/p/' + pid + '/embed/';
        f.loading = 'lazy'; f.allow = 'autoplay; encrypted-media; fullscreen; picture-in-picture';
        f.allowFullscreen = true;
        el.appendChild(f);
      }
      io.unobserve(el);
    }
  });
}, { rootMargin: '400px' });

async function setStatus(d, val) {
  try {
    const r = await fetch(SUPA + '/rest/v1/posts?post_id=eq.' + encodeURIComponent(d.id), {
      method: 'PATCH',
      headers: { 'apikey': ANON, 'Authorization': 'Bearer ' + ANON, 'Content-Type': 'application/json', 'Prefer': 'return=minimal' },
      body: JSON.stringify({ status: val })
    });
    if (!r.ok) throw new Error('HTTP ' + r.status);
    d.status = val;
    cacheStatus(d.id, val);
    toast(t('moved', { c: who(d), s: stLabel(val) }), true);
  } catch (e) {
    toast(t('failUpd') + e.message + (String(e.message).includes('401') || String(e.message).includes('403') ? t('badKey') : ''), false);
  }
  render();
}

function media(d, typeIcon) {
  if (d.plat === 'FB') {
    return '<div class="embed" data-plat="FB" data-pid="' + esc(d.id) + '" data-url="' + esc(safeUrl(d.url)) + '"' + (d.video ? ' data-video="1"' : '')
      + ' style="background:#fff"><div class="ph">' + I(typeIcon) + '</div></div>';
  }
  if (d.plat === 'IG' || d.plat === 'TT') {
    return '<div class="embed" data-plat="' + d.plat + '" data-pid="' + esc(d.id) + '"' + (d.plat === 'TT' ? ' style="aspect-ratio:9/16;background:#000"' : '')
      + '><div class="ph">' + I(typeIcon) + '</div></div>';
  }
  const img = d.thumb
    ? '<img src="' + esc(safeUrl(d.thumb)) + '" alt="" loading="lazy" referrerpolicy="no-referrer" onerror="this.remove()">'
    : '';
  return '<div class="embed" style="aspect-ratio:3/4"><a class="xcover" href="' + esc(safeUrl(d.url)) + '" target="_blank" rel="noopener">'
    + '<div class="noimg">' + I(typeIcon) + '</div>' + img
    + (d.video ? '<span class="play">' + I('playf') + '</span>' : '')
    + '<span class="open">' + I('ext') + esc(t('openXhs')) + '</span></a></div>';
}

function card(d, idx) {
  const el = document.createElement('div');
  el.className = 'card' + ((d.x || 0) >= 2 ? ' outlier' : '');
  el.style.animationDelay = Math.min(idx % PAGE, 14) * 30 + 'ms';
  el.draggable = true;
  el.ondragstart = e => {
    dragRec = d.id;
    e.dataTransfer.effectAllowed = 'move';
    el.classList.add('lifting');
    document.body.classList.add('dragging');
  };
  el.ondragend = () => {
    el.classList.remove('lifting');
    document.body.classList.remove('dragging');
    dragRec = null;
  };
  const typeIcon = d.video ? 'video' : (d.type === 'Carousel' ? 'layers' : 'image');
  const days = d.days, horse = d.horse;
  const ago = days === null ? '' : (days === 0 ? t('today') : t('daysAgo', { n: days }));
  const lines = (d.caption || '').split('\\n').map(l => l.trim()).filter(Boolean);
  const hook = lines[0] || '';
  const tr = d.transcript || '';
  const xhs = d.plat === 'XHS', tt = d.plat === 'TT', fb = d.plat === 'FB', social = xhs || tt;
  el.innerHTML = media(d, typeIcon) + `
    <div class="meta">
      <div class="row1">
        <span class="handle" title="${esc(t('dragTip'))}">${I('grip')}</span>
        ${pf(d.plat)}
        <a class="who" href="${esc(safeUrl(d.author || d.url))}" target="_blank" rel="noopener" title="${esc(who(d))}">${esc(who(d))}</a>
        <span class="badge">${esc(d.type || '-')}</span>
        ${days !== null && days <= 7 ? '<span class="badge bnew">' + I('star') + esc(t('bNew')) + '</span>' : ''}
        ${horse ? '<span class="badge bhorse">' + I('zap') + esc(t('bHorse')) + '</span>' : ''}
        ${d.bait ? '<span class="badge bbait" title="' + esc(t('baitTip')) + '">' + I('magnet') + esc(t('bBait')) + '</span>' : ''}
        <span class="date" title="${esc(d.date || '')}">${esc(ago)}</span>
      </div>
      <div class="nums">
        <span class="num hot" title="${esc(t('tScore'))}">${I('flame')}<b>${d.score}</b></span>
        ${(d.x || 0) >= 2 ? '<span class="num x" title="' + esc(t('tX')) + '">' + I('trend') + '<b>×' + d.x + '</b></span>' : ''}
        ${(tt || d.plat === 'FB') && d.views ? '<span class="num" title="' + esc(t('tViews')) + '">' + I('eye') + '<b>' + fmt(d.views) + '</b></span>' : ''}
        <span class="num er" title="${esc(t('tEr'))}">${I('pct')}<b>${d.er}%</b></span>
        <span class="num" title="${esc(t('tLikes'))}">${I('heart')}<b>${d.likes > 0 ? fmt(d.likes) : esc(t('hidden'))}</b></span>
        <span class="num" title="${esc(t('tComments'))}">${I('msg')}<b>${fmt(d.comments)}</b></span>
        ${social ? '<span class="num col" title="' + esc(t('tCollects')) + '">' + I('bookmark') + '<b>' + fmt(d.collects) + '</b></span>' : ''}
        ${(social || fb) && d.shares ? '<span class="num" title="' + esc(t('tShares')) + '">' + I('share') + '<b>' + fmt(d.shares) + '</b></span>' : ''}
        <span class="num" title="${esc(t('tFollowers'))}">${I('users')}<b>${fmt(d.followers)}</b></span>
      </div>
      <div class="cap" onclick="this.classList.toggle('open')"></div>
      ${d.brk ? '<div class="ai"></div>' : ''}
      <div class="srow"><label>${esc(t('status'))}</label><select class="status btn s${d.status}"></select>
        <button class="abtn copy" title="${esc(t('copyCapTip'))}">${I('copy')}${esc(t('copyCap'))}</button>
        ${tr ? '<button class="abtn mic" title="' + esc(t('micTip')) + '">' + I('mic') + esc(t('mic')) + '</button>' : ''}
        <button class="abtn brief" title="${esc(t('briefTip'))}">${I('clip')}Brief</button>
        <a class="abtn" href="${esc(safeUrl(d.url))}" target="_blank" rel="noopener" title="${esc(t('openTip'))}">${I('ext')}</a></div>
    </div>`;
  const capEl = el.querySelector('.cap');
  const restTxt = lines.slice(1).join('\\n');
  capEl.innerHTML = hook ? '<b>' + esc(hook) + '</b>' + (restTxt ? '<br>' + esc(restTxt).replace(/\\n/g, '<br>') : '') : '';
  const aiEl = el.querySelector('.ai');
  if (aiEl) aiEl.innerHTML = '<b>' + esc(t('aiTitle')) + '</b><br>' + esc(aiText(d.brk)).split(String.fromCharCode(10)).join('<br>');
  const sel = el.querySelector('.status');
  STATUSES.forEach(s => { const o = document.createElement('option'); o.value = s; o.textContent = stLabel(s); sel.appendChild(o); });
  sel.value = d.status;
  sel.onchange = () => setStatus(d, sel.value);
  el.querySelector('.copy').onclick = () =>
    navigator.clipboard.writeText(d.caption || '').then(() => toast(t('copiedCap'), true));
  const micBtn = el.querySelector('.mic');
  if (micBtn) micBtn.onclick = () =>
    navigator.clipboard.writeText(tr).then(() => toast(t('copiedMic'), true));
  el.querySelector('.brief').onclick = () => {
    const NL = String.fromCharCode(10);
    const parts = [t('bfRef') + ' ' + who(d) + ' · ' + t('plat_' + d.plat) + ((d.x || 0) >= 2 ? t('bfAvg', { x: d.x }) : ''),
      '📊 🔥' + d.score + ' | ER ' + d.er + '% | ❤️ ' + (d.likes > 0 ? fmt(d.likes) : t('hidden')) +
      ((tt || fb) && d.views ? ' | ▶️ ' + fmt(d.views) : '') + (fb && d.shares ? ' | ↗️ ' + fmt(d.shares) : '') + ' | 💬 ' + fmt(d.comments) + (social ? ' | ⭐ ' + fmt(d.collects) + ' | ↗️ ' + fmt(d.shares) : '') + ' | 👥 ' + fmt(d.followers) + (ago ? ' | ' + ago : ''),
      '🔗 ' + d.url, '✍️ Hook: ' + hook];
    if (d.brk) parts.push(t('bfAi'), aiText(d.brk));
    if (tr) parts.push(t('bfTr'), tr);
    parts.push(t('bfCap'), d.caption || '');
    navigator.clipboard.writeText(parts.join(NL)).then(() => toast(t('copiedBrief'), true));
  };
  const emb = el.querySelector('.embed[data-pid]');
  if (emb) io.observe(emb);
  return el;
}

function render() {
  renderPlatTabs();
  renderTabs();
  const arr = filtered();
  const grid = $('grid'); grid.innerHTML = '';
  arr.slice(0, shown).forEach((d, i) => grid.appendChild(card(d, i)));
  $('empty').style.display = arr.length ? 'none' : '';
  $('moreWrap').style.display = arr.length > shown ? '' : 'none';
}

function applyStatusCache() {
  try {
    const c = JSON.parse(localStorage.getItem('st_cache') || '{}');
    Object.keys(c).forEach(rid => { const d = byRec[rid]; if (d) d.status = c[rid]; });
  } catch (e) {}
}

function cacheStatus(rid, val) {
  try {
    const c = JSON.parse(localStorage.getItem('st_cache') || '{}');
    c[rid] = val; localStorage.setItem('st_cache', JSON.stringify(c));
  } catch (e) {}
}

// live status refresh (so weekly-baked page shows current statuses)
async function refreshStatuses() {
  applyStatusCache(); render();  // last-known statuses first
  let last = 0; try { last = +localStorage.getItem('st_ts') || 0; } catch (e) {}
  if (Date.now() - last < 600000) return;  // 10-min throttle
  try { localStorage.setItem('st_ts', String(Date.now())); } catch (e) {}
  const fresh = {};
  try {
    const r = await fetch(SUPA + '/rest/v1/posts?select=post_id,status', { headers: { 'apikey': ANON, 'Authorization': 'Bearer ' + ANON } });
    if (!r.ok) return;
    (await r.json()).forEach(row => {
      const d = byRec[row.post_id];
      if (d) d.status = row.status || '未处理';
      if (row.status && row.status !== '未处理') fresh[row.post_id] = row.status;
    });
    try { localStorage.setItem('st_cache', JSON.stringify(fresh)); } catch (e) {}
    render();
  } catch (e) {}
}

function renderChrome() {
  $('updated').textContent = t('updated', { t: UPDATED });
  $('foot').textContent = t('footer', { sync: SYNC[LANG] });
  document.title = '__BRAND__';
  $('presets').innerHTML = '<span class="lbl">' + esc(t('quick')) + '</span>';
  PRESETS.forEach(p => {
    const c = document.createElement('span'); c.className = 'chip2' + (presetOn[p.k] ? ' on' : '');
    c.innerHTML = I(p.icon) + esc(t('p_' + p.k));
    c.onclick = () => { presetOn[p.k] = !presetOn[p.k]; c.classList.toggle('on', presetOn[p.k]); shown = PAGE; render(); };
    $('presets').appendChild(c);
  });
  if (TRENDS.length) {
    $('trends').innerHTML = '<span class="lbl">' + esc(t('trends')) + '</span>';
    TRENDS.forEach(([tag, n]) => {
      const c = document.createElement('span'); c.className = 'chip2';
      c.textContent = '#' + tag + ' ' + n;
      c.onclick = () => { $('fSearch').value = $('fSearch').value === tag ? '' : tag; shown = PAGE; render(); };
      $('trends').appendChild(c);
    });
  } else { $('trends').style.display = 'none'; }
  buildCompSelect();
}
function onLang() { renderChrome(); render(); }

['fComp','fSort'].forEach(id => $(id).onchange = () => { shown = PAGE; render(); });
$('fSearch').oninput = () => { shown = PAGE; render(); };
$('fVideo').onclick = () => { videoOnly = !videoOnly; $('fVideo').classList.toggle('on', videoOnly); shown = PAGE; render(); };
$('moreBtn').onclick = () => { shown += PAGE; render(); };
$('langBtn').onclick = () => setLang(LANG === 'zh' ? 'en' : 'zh');
// keep in step when the workbench (parent page) switches language
window.addEventListener('storage', e => { if (e.key === 'lang' && (e.newValue === 'en' || e.newValue === 'zh') && e.newValue !== LANG) setLang(e.newValue); });

applyStatic();
renderChrome();
render();
refreshStatuses();
</script>
</body>
</html>
"""


TEAM_TEMPLATE = """<!DOCTYPE html>
<html lang="zh">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<meta name="color-scheme" content="light only">
<meta name="theme-color" content="#ffffff">
<title>Workbench · 工作台</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=Space+Grotesk:wght@500;600;700&display=swap" rel="stylesheet">
<style>
__THEME__
  header { position:sticky; top:0; z-index:50; background:rgba(255,255,255,.9);
    backdrop-filter:blur(14px); -webkit-backdrop-filter:blur(14px); border-bottom:1px solid var(--border); padding:13px 20px; }
  .hrow { display:flex; flex-wrap:wrap; gap:10px; align-items:center; max-width:1200px; margin:0 auto; }
  .brand { display:flex; align-items:center; gap:10px; margin-right:auto; }
  .mark { width:31px; height:31px; border-radius:9px; display:grid; place-items:center;
    background:linear-gradient(135deg,var(--fire1),var(--fire2)); box-shadow:0 4px 14px rgba(255,80,70,.28); }
  .mark .ic { width:17px; height:17px; color:#fff; }
  h1 { font-family:var(--disp); font-size:16.5px; font-weight:700; line-height:1.15; }
  h1 small { display:block; color:var(--faint); font-family:var(--font); font-weight:400; font-size:10.5px; }
  .me, .lbtn { display:flex; align-items:center; gap:8px; font-size:13px; color:var(--muted); cursor:pointer;
    background:var(--card); border:1px solid var(--border); border-radius:10px; padding:7px 12px;
    transition:border-color .18s; font-family:var(--font); }
  .me:hover, .lbtn:hover { border-color:var(--border-hi); }
  .me b { color:var(--text); }
  .lbtn { color:var(--text); }

  nav { display:flex; gap:7px; max-width:1200px; margin:12px auto 0; flex-wrap:wrap; }
  .ntab { display:inline-flex; align-items:center; gap:7px; background:var(--card);
    border:1px solid var(--border); border-radius:999px; padding:7px 16px; font-size:13.5px;
    color:var(--muted); cursor:pointer; user-select:none; transition:all .18s; }
  .ntab:hover { border-color:var(--border-hi); color:var(--text); }
  .ntab.on { color:#b8331c; background:linear-gradient(135deg,rgba(255,122,51,.10),rgba(255,61,99,.10));
    border-color:rgba(255,90,70,.45); }

  main { max-width:1200px; margin:22px auto; padding:0 20px; }
  .page { display:none; } .page.on { display:block; }

  .stats { display:flex; gap:10px; flex-wrap:wrap; margin-bottom:18px; }
  .stat { flex:1; min-width:130px; background:var(--card); border:1px solid var(--border);
    border-radius:14px; padding:14px 16px; box-shadow:var(--shadow); }
  .stat .v { font-family:var(--disp); font-size:26px; font-weight:700; font-variant-numeric:tabular-nums; }
  .stat .l { color:var(--faint); font-size:12px; margin-top:2px; }
  .stat .sub { color:var(--faint); font-size:11px; margin-top:4px; display:flex; gap:8px; }
  .stat.sh .v { color:var(--orange); } .stat.dn .v { color:var(--green); } .stat.pd .v { color:var(--accent); }

  section { background:var(--card); border:1px solid var(--border); border-radius:16px;
    padding:16px 18px; margin-bottom:16px; box-shadow:var(--shadow); }
  section h2 { font-size:14px; font-weight:600; display:flex; align-items:center; gap:8px; margin-bottom:12px; flex-wrap:wrap; }
  section h2 .ic { color:var(--orange); }
  section h2 small { color:var(--faint); font-weight:400; font-size:11.5px; margin-left:auto; }
  .row { display:flex; align-items:center; gap:10px; padding:10px 0; border-top:1px solid var(--border);
    font-size:13px; flex-wrap:wrap; }
  .row .hookline { flex:1; min-width:200px; color:var(--text); overflow:hidden; text-overflow:ellipsis;
    white-space:nowrap; }
  .row .hookline small { color:var(--faint); display:block; font-size:11px; margin-top:1px; }
  .row .who2 { color:var(--accent); text-decoration:none; font-weight:600; font-size:12px; white-space:nowrap;
    max-width:160px; overflow:hidden; text-overflow:ellipsis; }
  .xb { font-family:var(--disp); font-weight:600; font-size:11px; color:var(--orange);
    border:1px solid rgba(194,98,10,.35); background:rgba(194,98,10,.06); border-radius:99px;
    padding:2px 8px; white-space:nowrap; }
  .pill { display:inline-flex; align-items:center; gap:4px; background:var(--sunk); color:var(--muted);
    border:1px solid var(--border); border-radius:9px; padding:5.5px 10px; font-size:11.5px;
    cursor:pointer; text-decoration:none; font-family:var(--font); transition:all .18s; white-space:nowrap; }
  .pill .ic { width:11px; height:11px; }
  .pill:hover { color:var(--accent); border-color:rgba(37,99,235,.45); }
  .pill.ok:hover { color:var(--green); border-color:rgba(18,138,82,.45); }
  .pill.bad:hover { color:var(--red); border-color:rgba(211,58,58,.45); }
  .none { color:var(--faint); font-size:13px; padding:14px 0 6px; }

  #radarWrap { height:calc(100vh - 150px); min-height:500px; border:1px solid var(--border);
    border-radius:16px; overflow:hidden; background:var(--bg); }
  #radarWrap iframe { width:100%; height:100%; border:0; }

  .sop { max-width:820px; }
  .sop h3 { font-size:15px; margin:4px 0 10px; display:flex; gap:8px; align-items:center; }
  .sop h3 .ic { color:var(--orange); }
  .sop ol { margin:0 0 8px 22px; color:var(--muted); font-size:13.5px; line-height:1.9; }
  .sop ol b, .sop p b { color:var(--text); }
  .sop p { color:var(--muted); font-size:13px; line-height:1.7; margin-bottom:6px; }
  .sop table { border-collapse:collapse; font-size:13px; margin:8px 0; }
  .sop td, .sop th { border:1px solid var(--border); padding:7px 14px; color:var(--muted); text-align:left; }
  .sop th { color:var(--text); background:var(--sunk); }
  .sop code { background:var(--sunk); border:1px solid var(--border); border-radius:5px; padding:1px 5px; font-size:12px; }

  #mission { border:1px solid rgba(255,90,70,.3); border-radius:16px; padding:15px 18px;
    margin-bottom:14px; background:linear-gradient(135deg,rgba(255,122,51,.07),rgba(255,61,99,.07)); }
  #mission .mt { font-weight:600; font-size:14px; display:flex; gap:8px; align-items:center; }
  #mission .mt .ic { color:var(--orange); }
  #mission .md { color:var(--muted); font-size:12.5px; margin-top:5px; line-height:1.6; }
  #mission .md b { color:var(--text); font-family:var(--disp); }
  #overlay { position:fixed; inset:0; background:rgba(20,24,33,.38); backdrop-filter:blur(6px);
    z-index:200; display:none; place-items:center; }
  #overlay.show { display:grid; }
  .obox { background:var(--card); border:1px solid var(--border); border-radius:18px;
    padding:28px 30px; width:min(92vw,380px); box-shadow:var(--shadow-hi); }
  .obox h2 { font-family:var(--disp); font-size:18px; margin-bottom:6px; }
  .obox p { color:var(--muted); font-size:13px; margin-bottom:16px; }
  .obox input, .obox select { width:100%; background:var(--sunk); color:var(--text);
    border:1px solid var(--border); border-radius:10px; padding:10px 13px; font-size:14px;
    font-family:var(--font); margin-bottom:11px; }
  .obox input:focus, .obox select:focus { border-color:var(--accent); outline:none; background:#fff; }
  .obox button { width:100%; background:linear-gradient(135deg,var(--fire1),var(--fire2));
    color:#fff; border:0; border-radius:10px; padding:11px; font-size:14px; font-weight:600;
    font-family:var(--font); cursor:pointer; }
  .obox button:active { transform:scale(.98); }

  #toast { position:fixed; bottom:26px; left:50%; transform:translateX(-50%) translateY(8px);
    background:var(--card); color:var(--text); border:1px solid var(--border-hi); border-radius:11px;
    padding:11px 20px; font-size:13px; display:none; z-index:300; opacity:0;
    box-shadow:var(--shadow-hi); transition:opacity .2s, transform .2s; }
  #toast.show { display:block; opacity:1; transform:translateX(-50%) translateY(0); }
  @media (prefers-reduced-motion: reduce) { * { animation:none!important; transition:none!important; } }
</style>
</head>
<body>
<svg style="display:none" xmlns="http://www.w3.org/2000/svg">
  <symbol id="i-flame" viewBox="0 0 24 24"><path d="M8.5 14.5A2.5 2.5 0 0 0 11 12c0-1.38-.5-2-1-3-1.072-2.143-.224-4.054 2-6 .5 2.5 2 4.9 4 6.5 2 1.6 3 3.5 3 5.5a7 7 0 1 1-14 0c0-1.153.433-2.294 1-3a2.5 2.5 0 0 0 2.5 2.5z"/></symbol>
  <symbol id="i-user" viewBox="0 0 24 24"><path d="M19 21v-2a4 4 0 0 0-4-4H9a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/></symbol>
  <symbol id="i-clock" viewBox="0 0 24 24"><circle cx="12" cy="12" r="10"/><path d="M12 6v6l4 2"/></symbol>
  <symbol id="i-check" viewBox="0 0 24 24"><path d="M20 6 9 17l-5-5"/></symbol>
  <symbol id="i-x" viewBox="0 0 24 24"><path d="M18 6 6 18"/><path d="m6 6 12 12"/></symbol>
  <symbol id="i-ext" viewBox="0 0 24 24"><path d="M15 3h6v6"/><path d="M10 14 21 3"/><path d="M18 13v6a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h6"/></symbol>
  <symbol id="i-video" viewBox="0 0 24 24"><path d="m10 8 6 4-6 4Z"/><rect x="2" y="4" width="20" height="16" rx="3"/></symbol>
  <symbol id="i-book" viewBox="0 0 24 24"><path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20"/><path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"/></symbol>
  <symbol id="i-radar" viewBox="0 0 24 24"><path d="M19.07 4.93A10 10 0 0 0 6.99 3.34"/><path d="M4 6h.01"/><path d="M2.29 9.62A10 10 0 1 0 21.31 8.35"/><path d="M16.24 7.76A6 6 0 1 0 8.23 16.67"/><path d="M12 18h.01"/><path d="M17.99 11.66A6 6 0 0 1 15.77 16.67"/><circle cx="12" cy="12" r="2"/><path d="m13.41 10.59 5.66-5.66"/></symbol>
  <symbol id="i-arrow" viewBox="0 0 24 24"><path d="M5 12h14"/><path d="m12 5 7 7-7 7"/></symbol>
</svg>
<header>
  <div class="hrow">
    <div class="brand">
      <div class="mark"><svg class="ic"><use href="#i-flame"/></svg></div>
      <h1><span data-i18n="title"></span><small id="updated"></small></h1>
    </div>
    <button class="lbtn lang" id="langBtn"></button>
    <div class="me" id="meBtn" data-i18n-title="meTip">
      <svg class="ic"><use href="#i-user"/></svg><span id="meLabel"></span>
    </div>
  </div>
  <nav>
    <div class="ntab on" data-p="work"><svg class="ic"><use href="#i-clock"/></svg><span data-i18n="navWork"></span></div>
    <div class="ntab" data-p="radar"><svg class="ic"><use href="#i-radar"/></svg><span data-i18n="navRadar"></span></div>
    <div class="ntab" data-p="sop"><svg class="ic"><use href="#i-book"/></svg>SOP</div>
  </nav>
</header>
<main>
  <div class="page on" id="p-work">
    <div id="mission"></div>
    <div class="stats">
      <div class="stat pd"><div class="v" id="stPending">–</div><div class="l" data-i18n="stPend"></div><div class="sub" id="subPending"></div></div>
      <div class="stat sh"><div class="v" id="stShoot">–</div><div class="l" data-i18n="stShoot"></div><div class="sub" id="subShoot"></div></div>
      <div class="stat dn"><div class="v" id="stDone">–</div><div class="l" data-i18n="stDone"></div><div class="sub" id="subDone"></div></div>
    </div>
    <section id="secShoot">
      <h2><svg class="ic"><use href="#i-video"/></svg><span data-i18n="secShoot"></span><small data-i18n="secShootTip"></small></h2>
      <div id="shootList"></div>
    </section>
    <section id="secPick">
      <h2><svg class="ic"><use href="#i-flame"/></svg><span data-i18n="secPick"></span><small data-i18n="secPickTip"></small></h2>
      <div id="pickList"></div>
    </section>
  </div>
  <div class="page" id="p-radar"><div id="radarWrap"></div></div>
  <div class="page sop" id="p-sop"><div id="sopBody"></div></div>
</main>
<div id="overlay"><div class="obox">
  <h2 data-i18n="oTitle"></h2>
  <p data-i18n="oDesc"></p>
  <input id="oName" data-i18n-ph="oName" maxlength="20">
  <select id="oRole">
    <option value="Marketer" data-i18n="rMarketer"></option>
    <option value="Content Creator" data-i18n="rCreator"></option>
    <option value="Boss" data-i18n="rBoss"></option>
  </select>
  <button id="oSave" data-i18n="oSave"></button>
</div></div>
<div id="toast"></div>
<script id="data" type="application/json">__DATA__</script>
<script>
__I18N__
Object.assign(I18N.zh, {
  title: '工作台', meTip: '点击修改身份', unreg: '未登记', navWork: '今日工作', navRadar: '爆款雷达',
  updated: '数据更新于 {t}', stPend: '未处理(待挑选)', stShoot: '拍摄中', stDone: '已处理',
  secShoot: '拍摄中队列', secShootTip: '做完一条,点「完成」',
  secPick: '本周待挑选爆款 Top 8', secPickTip: '看中就点「选中拍摄」,细看去爆款雷达',
  oTitle: '👋 你是谁?', oDesc: '登记一次,方便团队知道是谁在操作。', oName: '你的名字', oSave: '进入工作台',
  rMarketer: 'Marketer(选题/投放)', rCreator: 'Content Creator(拍摄/剪辑)', rBoss: 'Boss',
  role_Marketer: 'Marketer', 'role_Content Creator': 'Content Creator', role_Boss: 'Boss',
  mMarketer: '{n},任务:从待挑选里选出值得拍的', mMarketerD: '待挑选 <b>{p}</b> 条(其中真爆款 ×2+ 有 <b>{h}</b> 条) · 从下面清单直接选,或去雷达细看',
  mCreator: '{n},任务:清空拍摄中队列', mCreatorD: '队列还有 <b>{q}</b> 条待做 · 已完成共 <b>{d}</b> 条',
  mTeam: '团队概览', mTeamD: '待挑选 <b>{p}</b> 条 · 拍摄中 <b>{q}</b> 条 · 已完成 <b>{d}</b> 条',
  noShoot: '队列是空的 — Marketer 去爆款雷达挑几条拖进「拍摄中」', noPick: '暂时没有 ×2 以上的未处理爆款 — 等周一自动抓新数据',
  orig: '原帖', done: '完成', back: '退回', pick: '选中拍摄', skip: '跳过', noCap: '(无文案)',
  okMove: '✓ {c} → {s}', fail: '失败: ',
});
Object.assign(I18N.en, {
  title: 'Workbench', meTip: 'Click to change who you are', unreg: 'Not signed in', navWork: 'Today', navRadar: 'Viral Radar',
  updated: 'Data updated {t}', stPend: 'To review (pick from these)', stShoot: 'In production', stDone: 'Done',
  secShoot: 'Production queue', secShootTip: 'Finished one? Click "Done"',
  secPick: 'This week\\'s top 8 to pick from', secPickTip: 'Like one? Click "Pick to shoot" — open the radar for detail',
  oTitle: '👋 Who are you?', oDesc: 'Sign in once so the team can see who did what.', oName: 'Your name', oSave: 'Enter workbench',
  rMarketer: 'Marketer (ideas / ads)', rCreator: 'Content Creator (shoot / edit)', rBoss: 'Boss',
  role_Marketer: 'Marketer', 'role_Content Creator': 'Content Creator', role_Boss: 'Boss',
  mMarketer: '{n}, your task: pick the posts worth shooting', mMarketerD: '<b>{p}</b> to review (<b>{h}</b> of them true viral ×2+) · pick from the list below, or open the radar for detail',
  mCreator: '{n}, your task: clear the production queue', mCreatorD: '<b>{q}</b> left in the queue · <b>{d}</b> done so far',
  mTeam: 'Team overview', mTeamD: '<b>{p}</b> to review · <b>{q}</b> in production · <b>{d}</b> done',
  noShoot: 'Queue is empty — Marketer: pick a few in the radar and drag them to "In production"', noPick: 'No unreviewed ×2+ viral posts right now — new data arrives every Monday',
  orig: 'Post', done: 'Done', back: 'Send back', pick: 'Pick to shoot', skip: 'Skip', noCap: '(no caption)',
  okMove: '✓ {c} → {s}', fail: 'Failed: ',
});

const SOP = {
zh: `
<section><h3>__IC_flame__SOP-01 · Marketer 每周选题流程(周一,约30分钟)</h3><ol>
<li>打开<b>爆款雷达</b>,点快筛「<b>真爆款 ×2+</b>」+「<b>近7天</b>」</li>
<li>用顶部的平台切换分别看 <b>Instagram</b>、<b>小红书</b>、<b>TikTok</b>、<b>Facebook</b>(各平台口味不同,分开挑)</li>
<li>看「爆款热词」确认本周主题方向(热词越多的主题越优先)</li>
<li>挑 <b>3–5 条</b>适合改编的。标准:话题跟我们相关 / Hook 可复制 / 我们拍得出来</li>
<li>每条点「<b>Brief</b>」复制 → 发到拍摄群</li>
<li>把选中的卡片<b>拖到「拍摄中」</b></li>
<li>明显不适合的拖「跳过」,保持未处理越少越好</li></ol></section>
<section><h3>__IC_video__SOP-02 · Content Creator 拍摄改编流程(每条 ≤1天)</h3><ol>
<li>打开工作台「<b>今日工作</b>」,看拍摄中队列,从最旧的开始</li>
<li>打开原帖看 <b>3 遍</b>:第1遍看整体 / 第2遍拆 Hook(前3秒为什么让人停下) / 第3遍记结构(几个镜头、什么节奏)</li>
<li><b>改编不照抄</b>:换成我们的案例、口吻、行业。保留结构,替换内容</li>
<li>拍摄 → 剪辑。<b>前3秒必须有钩子</b>,字幕开头即出</li>
<li>发布后回到工作台,该条点「<b>完成</b>」</li></ol></section>
<section><h3>__IC_book__SOP-03 · 状态定义(团队统一语言)</h3><table>
<tr><th>状态</th><th>意思</th><th>谁负责改</th></tr>
<tr><td>未处理</td><td>还没人筛选过</td><td>Marketer 每周清理</td></tr>
<tr><td>拍摄中</td><td>已选中,正在改编/拍摄/剪辑</td><td>Marketer 选中时拖入</td></tr>
<tr><td>已处理</td><td>已发布或已完成改编</td><td>Creator 完成时点</td></tr>
<tr><td>跳过</td><td>不适合我们,不再考虑</td><td>任何人</td></tr></table></section>
<section><h3>__IC_radar__SOP-04 · 看到「引流」标签的帖子怎么学</h3>
<p>带「引流」标的帖子,重点<b>不是内容,是漏斗</b>。记录三件事:</p><ol>
<li>留言<b>关键词</b>是什么?(例:留言「Start」/ 评论区扣1)</li>
<li>送的<b>诱饵</b>是什么?(模板 / 课程 / 清单)</li>
<li>之后导去<b>哪里</b>?(DM 自动回复 → 链接 → 报名页)</li></ol>
<p>好的打法直接抄结构,用我们的 GHL / ManyChat 实现。</p></section>
<section><h3>__IC_user__SOP-05 · 竞对名单管理(发现好账号就加进来)</h3><ol>
<li>打开 Supabase「<b>competitors</b>」表,加一行</li>
<li><b>Instagram</b>:username 填账号名或 IG <b>主页</b>链接(带 ?igsh= 参数没关系;不要贴帖子链接),tracker 填 <code>IG</code></li>
<li><b>小红书</b>:username 填博主<b>主页链接</b>(xiaohongshu.com/user/profile/…)或 24 位用户 ID,tracker 填 <code>XHS</code></li>
<li><b>TikTok</b>:username 填 @账号名 或主页链接(tiktok.com/@…),tracker 填 <code>TT</code></li>
<li><b>Facebook</b>:username 填公开<b>专页链接</b>(facebook.com/…),tracker 填 <code>FB</code>(个人号抓不到)</li>
<li><b>Active</b>:打勾✅ — <b>没勾不会抓</b></li>
<li>每周一自动生效;停止追踪 = 取消勾,不用删行</li></ol>
<p>加账号的标准:跟我们领域相关 / 内容有爆款相 / 值得学。发现雷达里某账号长期没爆款,把它 Active 取消,腾出额度换新的。</p></section>
<section><h3>__IC_user__SOP-06 · 第一次设置 & 常见问题</h3><ol>
<li><b>登记身份:</b>第一次打开工作台会弹「你是谁」→ 输名字、选角色。这决定你看到的任务卡和排版</li>
<li><b>直接改状态:</b>雷达里把卡片拖到上方分类,或用卡片下拉选。看到绿色 ✓ 就成了。<b>不需要输任何密钥</b> —— 这套系统只允许改状态,改不了别的数据,所以安全无需登录</li>
<li><b>语言:</b>右上角 <b>EN / 中文</b> 按钮切换,每台设备记住自己的选择</li></ol>
<p><b>常见问题:</b></p><table>
<tr><th>现象</th><th>原因</th><th>解决</th></tr>
<tr><td>改了状态没反应 / 报错</td><td>网络断了,或页面是旧版</td><td>刷新页面(Ctrl+Shift+R)再试</td></tr>
<tr><td>队友改的状态我看不到</td><td>页面最多 10 分钟同步一次</td><td>刷新页面即可;自己的改动是即时的</td></tr>
<tr><td>小红书封面不显示</td><td>小红书图片链接过期或被拦截</td><td>点卡片仍可打开原帖;下周同步会刷新封面</td></tr>
<tr><td>网页打不开 / 数据是空的</td><td>每周自动更新那天可能还在跑</td><td>等 1 小时后再开;还不行找老板看 GitHub Actions</td></tr></table>
<p>状态存在云端(Supabase),换电脑、关机都不会丢,全团队实时共享。</p></section>`,
en: `
<section><h3>__IC_flame__SOP-01 · Marketer weekly topic picking (Monday, ~30 min)</h3><ol>
<li>Open the <b>Viral Radar</b> and turn on the quick filters "<b>True viral ×2+</b>" + "<b>Last 7 days</b>"</li>
<li>Use the platform switch at the top to review <b>Instagram</b>, <b>Xiaohongshu</b>, <b>TikTok</b> and <b>Facebook</b> separately (each audience behaves differently)</li>
<li>Check "Viral hashtags" to set this week's theme (the more a tag appears, the higher the priority)</li>
<li>Pick <b>3–5 posts</b> worth adapting. Criteria: topic fits us / hook is reusable / we can actually shoot it</li>
<li>Click "<b>Brief</b>" on each to copy it → send it to the shoot group</li>
<li><b>Drag</b> the chosen cards to "<b>In production</b>"</li>
<li>Drag clear misfits to "Skipped" — keep "To review" as short as possible</li></ol></section>
<section><h3>__IC_video__SOP-02 · Content Creator adaptation (≤1 day per post)</h3><ol>
<li>Open the workbench "<b>Today</b>" page and work the production queue, oldest first</li>
<li>Watch the original <b>3 times</b>: 1st for the whole / 2nd to break down the hook (why the first 3 seconds stop the scroll) / 3rd to note the structure (shots, pacing)</li>
<li><b>Adapt, don't copy</b>: swap in our cases, our voice, our industry. Keep the structure, replace the content</li>
<li>Shoot → edit. <b>The first 3 seconds must hook</b>; subtitles from the first frame</li>
<li>After publishing, come back and click "<b>Done</b>" on that item</li></ol></section>
<section><h3>__IC_book__SOP-03 · Status definitions (one team language)</h3><table>
<tr><th>Status</th><th>Meaning</th><th>Who changes it</th></tr>
<tr><td>To review</td><td>Nobody has screened it yet</td><td>Marketer clears weekly</td></tr>
<tr><td>In production</td><td>Picked; being adapted / shot / edited</td><td>Marketer, when picking</td></tr>
<tr><td>Done</td><td>Published or adaptation finished</td><td>Creator, when finished</td></tr>
<tr><td>Skipped</td><td>Not a fit for us; no longer considered</td><td>Anyone</td></tr></table></section>
<section><h3>__IC_radar__SOP-04 · How to learn from "Lead-gen" posts</h3>
<p>For posts tagged "Lead-gen", the point is <b>the funnel, not the content</b>. Note three things:</p><ol>
<li>What is the comment <b>keyword</b>? (e.g. comment "Start" / 评论区扣1)</li>
<li>What is the <b>bait</b>? (template / course / checklist)</li>
<li>Where does it lead <b>next</b>? (DM auto-reply → link → sign-up page)</li></ol>
<p>Copy the structure of good plays and build it with our GHL / ManyChat.</p></section>
<section><h3>__IC_user__SOP-05 · Managing the competitor list (add good accounts when you find them)</h3><ol>
<li>Open the Supabase "<b>competitors</b>" table and add a row</li>
<li><b>Instagram</b>: username = the handle or the IG <b>profile</b> link (an ?igsh= tail is fine; not a post link), tracker = <code>IG</code></li>
<li><b>Xiaohongshu</b>: username = the creator's <b>profile link</b> (xiaohongshu.com/user/profile/…) or the 24-character user ID, tracker = <code>XHS</code></li>
<li><b>TikTok</b>: username = the @handle or the profile link (tiktok.com/@…), tracker = <code>TT</code></li>
<li><b>Facebook</b>: username = the public <b>Page link</b> (facebook.com/…), tracker = <code>FB</code> (personal profiles can't be scraped)</li>
<li><b>Active</b>: tick ✅ — <b>unticked accounts are not scraped</b></li>
<li>Takes effect every Monday; to stop tracking, untick — no need to delete the row</li></ol>
<p>Add accounts that are in our space, have viral potential and are worth learning from. If an account goes a long time without a viral post, untick it to free the budget for a new one.</p></section>
<section><h3>__IC_user__SOP-06 · First-time setup & FAQ</h3><ol>
<li><b>Sign in:</b> the first time you open the workbench it asks "Who are you?" → enter your name and role. This sets your task card and layout</li>
<li><b>Change status directly:</b> drag a card onto a tab in the radar, or use the card's dropdown. A green ✓ means it saved. <b>No key needed</b> — the system only allows status changes, nothing else, so it's safe without a login</li>
<li><b>Language:</b> use the <b>EN / 中文</b> button at the top right; each device remembers its own choice</li></ol>
<p><b>FAQ:</b></p><table>
<tr><th>Symptom</th><th>Cause</th><th>Fix</th></tr>
<tr><td>Status change does nothing / errors</td><td>Network dropped, or the page is an old version</td><td>Hard refresh (Ctrl+Shift+R) and retry</td></tr>
<tr><td>I can't see a teammate's change</td><td>The page syncs at most every 10 minutes</td><td>Refresh; your own changes are instant</td></tr>
<tr><td>Xiaohongshu cover not showing</td><td>The image link expired or was blocked</td><td>The card still opens the note; next week's sync refreshes covers</td></tr>
<tr><td>Page won't load / no data</td><td>The weekly update may still be running</td><td>Try again in an hour; if still broken, check GitHub Actions</td></tr></table>
<p>Statuses live in the cloud (Supabase): switching computers or shutting down loses nothing, and the whole team shares them live.</p></section>`
};

const DATA = JSON.parse(document.getElementById('data').textContent);
const SUPA = '__SUPA_URL__';
const ANON = '__SUPA_ANON__';
const UPDATED = '__UPDATED__';

const $ = id => document.getElementById(id);
const I = n => '<svg class="ic"><use href="#i-' + n + '"/></svg>';
const esc = s => String(s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const fmt = n => n >= 1e6 ? (n/1e6).toFixed(1)+'M' : n >= 1e3 ? (n/1e3).toFixed(1)+'K' : String(n);
const safeUrl = u => /^https?:\\/\\//i.test(u || '') ? u : '#';
const firstLine = c => ((c || '').split('\\n').map(l => l.trim()).filter(Boolean)[0] || t('noCap'));
const who = d => (d.plat === 'IG' || d.plat === 'TT' ? '@' : '') + d.competitor;
const pf = p => '<span class="pf ' + p + '">' + esc(t('platShort_' + p)) + '</span>';
const byRec = {}; DATA.forEach(d => byRec[d.id] = d);
const ls = (k, v) => { try { if (v === undefined) return localStorage.getItem(k); localStorage.setItem(k, v); } catch (e) { return null; } };

function toast(msg, ok) {
  const el = $('toast'); el.textContent = msg; el.classList.add('show');
  el.style.borderColor = ok ? 'var(--green)' : 'var(--red)';
  clearTimeout(el._h); el._h = setTimeout(() => el.classList.remove('show'), 2600);
}

// ---- mission card ----
function renderMission() {
  const role = ls('tm_role') || '';
  const name = esc(ls('tm_name') || '');
  const pend = DATA.filter(d => d.status === '未处理').length;
  const hot = DATA.filter(d => d.status === '未处理' && (d.x || 0) >= 2).length;
  const queue = DATA.filter(d => d.status === '拍摄中').length;
  const done = DATA.filter(d => d.status === '已处理').length;
  const v = { n: name, p: pend, h: hot, q: queue, d: done };
  const m = $('mission');
  if (role === 'Marketer') m.innerHTML = '<div class="mt">' + I('flame') + t('mMarketer', v) + '</div><div class="md">' + t('mMarketerD', v) + '</div>';
  else if (role === 'Content Creator') m.innerHTML = '<div class="mt">' + I('video') + t('mCreator', v) + '</div><div class="md">' + t('mCreatorD', v) + '</div>';
  else m.innerHTML = '<div class="mt">' + I('flame') + t('mTeam') + '</div><div class="md">' + t('mTeamD', v) + '</div>';
}

function orderSections() {
  if ((ls('tm_role') || '') === 'Marketer') $('secShoot').parentNode.insertBefore($('secPick'), $('secShoot'));
  else $('secPick').parentNode.insertBefore($('secShoot'), $('secPick'));
}

// ---- identity ----
function meLabel() {
  const n = ls('tm_name'), r = ls('tm_role');
  $('meLabel').innerHTML = n ? '<b>' + esc(n) + '</b>&nbsp;· ' + esc(t('role_' + (r || '')) || r || '') : esc(t('unreg'));
}
function showOverlay() {
  $('oName').value = ls('tm_name') || '';
  $('oRole').value = ls('tm_role') || 'Marketer';
  $('overlay').classList.add('show');
}
$('oSave').onclick = () => {
  const n = $('oName').value.trim();
  if (!n) { $('oName').focus(); return; }
  ls('tm_name', n); ls('tm_role', $('oRole').value);
  $('overlay').classList.remove('show');
  meLabel(); orderSections(); renderMission();
  refreshStatuses();
};
$('meBtn').onclick = showOverlay;

// ---- tabs ----
document.querySelectorAll('.ntab').forEach(tb => tb.onclick = () => {
  document.querySelectorAll('.ntab').forEach(x => x.classList.toggle('on', x === tb));
  document.querySelectorAll('.page').forEach(p => p.classList.toggle('on', p.id === 'p-' + tb.dataset.p));
  if (tb.dataset.p === 'radar' && !$('radarWrap').querySelector('iframe')) {
    const f = document.createElement('iframe'); f.src = 'index.html'; $('radarWrap').appendChild(f);
  }
});

// ---- status write ----
async function setStatus(d, val) {
  try {
    const r = await fetch(SUPA + '/rest/v1/posts?post_id=eq.' + encodeURIComponent(d.id), {
      method: 'PATCH',
      headers: { 'apikey': ANON, 'Authorization': 'Bearer ' + ANON, 'Content-Type': 'application/json', 'Prefer': 'return=minimal' },
      body: JSON.stringify({ status: val })
    });
    if (!r.ok) throw new Error('HTTP ' + r.status);
    d.status = val;
    cacheStatus(d.id, val);
    toast(t('okMove', { c: who(d), s: stLabel(val) }), true);
  } catch (e) {
    toast(t('fail') + e.message, false);
  }
  renderWork();
}

// ---- 今日工作 / Today ----
const pillBtn = (cls, icon, label) => '<button class="pill ' + cls + '">' + I(icon) + esc(label) + '</button>';
const split = arr => ['IG', 'XHS', 'TT', 'FB'].map(p => [p, arr.filter(d => d.plat === p).length]).filter(x => x[1])
  .map(([p, n]) => pf(p) + ' ' + n).join(' ');

function renderWork() {
  const pend = DATA.filter(d => d.status === '未处理');
  const shoot = DATA.filter(d => d.status === '拍摄中');
  const done = DATA.filter(d => d.status === '已处理');
  $('stPending').textContent = pend.length; $('subPending').innerHTML = split(pend);
  $('stShoot').textContent = shoot.length; $('subShoot').innerHTML = split(shoot);
  $('stDone').textContent = done.length; $('subDone').innerHTML = split(done);

  const sl = $('shootList'); sl.innerHTML = '';
  if (!shoot.length) sl.innerHTML = '<div class="none">' + esc(t('noShoot')) + '</div>';
  shoot.forEach(d => {
    const r = document.createElement('div'); r.className = 'row';
    r.innerHTML = pf(d.plat) + '<a class="who2" href="' + esc(safeUrl(d.author || d.url)) + '" target="_blank" rel="noopener">' + esc(who(d)) + '</a>'
      + ((d.x || 0) >= 2 ? '<span class="xb">×' + d.x + '</span>' : '')
      + '<span class="hookline">' + esc(firstLine(d.caption)) + '</span>'
      + '<a class="pill" href="' + esc(safeUrl(d.url)) + '" target="_blank" rel="noopener">' + I('ext') + esc(t('orig')) + '</a>'
      + pillBtn('ok', 'check', t('done')) + pillBtn('bad', 'x', t('back'));
    const btns = r.querySelectorAll('button');
    btns[0].onclick = () => setStatus(d, '已处理');
    btns[1].onclick = () => setStatus(d, '未处理');
    sl.appendChild(r);
  });

  const picks = pend.filter(d => (d.x || 0) >= 2).sort((a, b) => (b.x || 0) - (a.x || 0)).slice(0, 8);
  const pl = $('pickList'); pl.innerHTML = '';
  if (!picks.length) pl.innerHTML = '<div class="none">' + esc(t('noPick')) + '</div>';
  picks.forEach(d => {
    const r = document.createElement('div'); r.className = 'row';
    r.innerHTML = '<span class="xb">×' + d.x + '</span>' + pf(d.plat)
      + '<a class="who2" href="' + esc(safeUrl(d.author || d.url)) + '" target="_blank" rel="noopener">' + esc(who(d)) + '</a>'
      + '<span class="hookline">' + esc(firstLine(d.caption))
      + '<small>🔥' + d.score + ' · ER ' + d.er + '% · 💬' + fmt(d.comments) + (d.plat === 'TT' && d.views ? ' · ▶️' + fmt(d.views) : '') + (d.plat === 'XHS' || d.plat === 'TT' ? ' · ⭐' + fmt(d.collects) : '') + '</small></span>'
      + '<a class="pill" href="' + esc(safeUrl(d.url)) + '" target="_blank" rel="noopener">' + I('ext') + esc(t('orig')) + '</a>'
      + pillBtn('ok', 'video', t('pick')) + pillBtn('bad', 'x', t('skip'));
    const btns = r.querySelectorAll('button');
    btns[0].onclick = () => setStatus(d, '拍摄中');
    btns[1].onclick = () => setStatus(d, '跳过');
    pl.appendChild(r);
  });
  renderMission();
}

function applyStatusCache() {
  try {
    const c = JSON.parse(localStorage.getItem('st_cache') || '{}');
    Object.keys(c).forEach(rid => { const d = byRec[rid]; if (d) d.status = c[rid]; });
  } catch (e) {}
}
function cacheStatus(rid, val) {
  try {
    const c = JSON.parse(localStorage.getItem('st_cache') || '{}');
    c[rid] = val; localStorage.setItem('st_cache', JSON.stringify(c));
  } catch (e) {}
}

// ---- live statuses from Supabase ----
async function refreshStatuses() {
  applyStatusCache(); renderWork();
  if (Date.now() - (+ls('st_ts') || 0) < 600000) return;  // 10-min throttle
  ls('st_ts', String(Date.now()));
  const fresh = {};
  try {
    const r = await fetch(SUPA + '/rest/v1/posts?select=post_id,status', { headers: { 'apikey': ANON, 'Authorization': 'Bearer ' + ANON } });
    if (!r.ok) return;
    (await r.json()).forEach(row => {
      const d = byRec[row.post_id];
      if (d) d.status = row.status || '未处理';
      if (row.status && row.status !== '未处理') fresh[row.post_id] = row.status;
    });
    ls('st_cache', JSON.stringify(fresh));
    renderWork();
  } catch (e) {}
}

function renderSop() {
  $('sopBody').innerHTML = SOP[LANG].replace(/__IC_(\\w+)__/g, (_, n) => I(n));
}
function onLang() {
  $('updated').textContent = t('updated', { t: UPDATED });
  meLabel(); renderSop(); renderWork();
  // the embedded radar listens for the 'storage' event and re-renders itself
}
$('langBtn').onclick = () => setLang(LANG === 'zh' ? 'en' : 'zh');

applyStatic();
onLang();
orderSections();
if (!ls('tm_name')) showOverlay();
refreshStatuses();
</script>
</body>
</html>
"""


def main():
    svc = (os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or SUPABASE_ANON_KEY or "").strip()
    if not svc:
        print("ERROR: SUPABASE_SERVICE_ROLE_KEY is not set.")
        sys.exit(1)
    if not SUPABASE_ANON_KEY:
        print("ERROR: SUPABASE_ANON_KEY is not set (needed for browser reads/writes).")
        sys.exit(1)
    if not SUPABASE_URL:
        print("ERROR: SUPABASE_URL is not set.")
        sys.exit(1)

    print("Fetching posts from Supabase...")
    rows = fetch_posts(svc)
    print(f"  {len(rows)} rows")
    build(rows)


def build(rows):
    posts = [normalize(r) for r in rows]
    posts = [p for p in posts if p]

    # de-dup by post id (keep first)
    seen, unique = set(), []
    for p in posts:
        if p["id"] not in seen:
            seen.add(p["id"])
            unique.append(p)

    # outlier multiplier: post score vs the account's own median score
    # (keyed by platform + account, so an IG and an XHS account never mix)
    import statistics
    by_comp = {}
    for p in unique:
        by_comp.setdefault((p["plat"], p["competitor"]), []).append(p["score"] or 0)
    for p in unique:
        scores = [s for s in by_comp[(p["plat"], p["competitor"])] if s > 0]
        med = statistics.median(scores) if len(scores) >= 3 else 0
        p["x"] = round((p["score"] or 0) / med, 1) if med > 0 else 0

    # trending hashtags among outlier posts
    from collections import Counter
    cnt = Counter()
    for p in unique:
        if (p.get("x") or 0) >= 2 or (p["score"] or 0) >= 10:
            for tag in re.split(r"[,，\s]+", p.get("tags") or ""):
                tag = tag.strip().lstrip("#").lower()
                if len(tag) >= 2:
                    cnt[tag] += 1
    trends = [[t, n] for t, n in cnt.most_common(15) if n >= 2][:10]

    myt = timezone(timedelta(hours=8))
    updated = datetime.now(myt).strftime("%Y-%m-%d %H:%M") + " (GMT+8)"
    payload = json.dumps(unique, ensure_ascii=False).replace("</", "<\\/")

    def js_str(s):  # value going inside a single-quoted JS string
        return str(s).replace("\\", "\\\\").replace("'", "\\'").replace("</", "<\\/")

    def fill(tpl):
        return (
            tpl
            .replace("__THEME__", THEME_CSS)
            .replace("__I18N__", I18N_JS)
            .replace("__SYNC_DAY_EN__", js_str(SYNC_DAY_EN))
            .replace("__SYNC_DAY__", js_str(SYNC_DAY))
            .replace("__UPDATED__", updated)
            .replace("__SUPA_URL__", SUPABASE_URL)
            .replace("__SUPA_ANON__", SUPABASE_ANON_KEY)
            .replace("__STATUSES__", json.dumps(STATUSES, ensure_ascii=False))
            .replace("__TRENDS__", json.dumps(trends, ensure_ascii=False))
            .replace("<title>__BRAND__", "<title>" + BRAND.replace("<", "&lt;"))
            .replace("<h1>__BRAND__", "<h1>" + BRAND.replace("<", "&lt;"))
            .replace("'__BRAND__'", "'" + js_str(BRAND) + "'")
            .replace("__DATA__", payload)   # last: data must never be re-scanned
        )

    os.makedirs(os.path.dirname(OUT_PATH), exist_ok=True)
    with open(OUT_PATH, "w", encoding="utf-8") as f:
        f.write(fill(HTML_TEMPLATE))
    print(f"\nWrote {OUT_PATH} with {len(unique)} posts "
          f"(IG {sum(p['plat'] == 'IG' for p in unique)}, XHS {sum(p['plat'] == 'XHS' for p in unique)}, "
          f"TT {sum(p['plat'] == 'TT' for p in unique)}, FB {sum(p['plat'] == 'FB' for p in unique)}).")

    team_path = os.path.join(os.path.dirname(OUT_PATH), "team.html")
    with open(team_path, "w", encoding="utf-8") as f:
        f.write(fill(TEAM_TEMPLATE))
    print(f"Wrote {team_path}")


if __name__ == "__main__":
    main()
