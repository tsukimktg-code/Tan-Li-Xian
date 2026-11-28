-- ============================================================
-- TikTok upgrade — run ONCE in Supabase → SQL Editor
--
-- ✅ Safe to re-run. Deletes nothing. Adds the columns TikTok (and
--    小红书) need. If you already ran xhs_upgrade.sql, this just adds `views`.
--    安全可重复跑,不删任何数据。跑过 xhs_upgrade.sql 的,这里只会多加 views。
--
-- Must be run BEFORE the first TikTok sync, otherwise the TikTok step
-- fails with "column ... does not exist". (Instagram is unaffected.)
-- ============================================================

alter table posts add column if not exists views      bigint  default 0;   -- 播放量 / plays
alter table posts add column if not exists collects   integer default 0;   -- 收藏 / saves
alter table posts add column if not exists shares     integer default 0;   -- 分享 / shares
alter table posts add column if not exists author_url text;                -- 主页 / profile link

create index if not exists posts_tracker_idx on posts (tracker);

-- ↓↓↓ Add your TikTok competitors here (tracker must be 'TT') ↓↓↓
--     username = @handle, handle, or profile link
--     ✅ mamee_my    ✅ @mamee_my    ✅ https://www.tiktok.com/@mamee_my
--     ❌ a video link (tiktok.com/@x/video/...)
--
-- insert into competitors (username, tracker, active) values
--   ('换成TikTok账号1', 'TT', true),
--   ('换成TikTok账号2', 'TT', true)
-- on conflict do nothing;
