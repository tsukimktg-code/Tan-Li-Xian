-- ============================================================
-- 小红书升级 / Xiaohongshu upgrade — run ONCE in Supabase → SQL Editor
--
-- ✅ Safe to re-run. Deletes nothing. Only adds 3 columns that
--    Xiaohongshu notes need (saves / shares / creator profile link).
--    安全可重复跑,不删任何数据,只加 3 个小红书用的栏位。
--
-- Must be run BEFORE the first Xiaohongshu sync, otherwise the XHS
-- step fails with "column ... does not exist". (Instagram is unaffected.)
-- ============================================================

alter table posts add column if not exists collects   integer default 0;   -- 收藏 / saves
alter table posts add column if not exists shares     integer default 0;   -- 分享 / shares
alter table posts add column if not exists author_url text;                -- 博主主页 / creator profile link

create index if not exists posts_tracker_idx on posts (tracker);

-- ↓↓↓ Add your Xiaohongshu competitors here (tracker must be 'XHS') ↓↓↓
--     username = creator PROFILE LINK or the 24-character user id
--     ✅ https://www.xiaohongshu.com/user/profile/63ebbadf00000000260055d5
--     ✅ 63ebbadf00000000260055d5
--     ❌ a note link (xiaohongshu.com/explore/...)   ❌ the 小红书号 number
--
-- insert into competitors (username, tracker, active) values
--   ('https://www.xiaohongshu.com/user/profile/换成博主ID1', 'XHS', true),
--   ('https://www.xiaohongshu.com/user/profile/换成博主ID2', 'XHS', true)
-- on conflict do nothing;
