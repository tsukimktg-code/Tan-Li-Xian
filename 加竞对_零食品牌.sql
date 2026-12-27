-- ============================================================
-- 加竞对:零食品牌 (Instagram + Facebook + TikTok + 小红书) — Supabase → SQL Editor → 整段贴上 → Run
-- Add snack-brand competitors (Instagram + Facebook + TikTok + Xiaohongshu)
--
-- ✅ 安全可重复跑:不删任何数据;已存在的账号会跳过。
--    Safe to re-run: deletes nothing; accounts already in the list are skipped.
-- ✅ 第 1 部分顺便补上小红书/TikTok 需要的栏位(以前跑过也没关系)。
--    Part 1 also adds the columns XHS/TikTok need (harmless if already done).
-- ============================================================

-- 1) 小红书 / TikTok 栏位 / columns
alter table posts add column if not exists views      bigint  default 0;
alter table posts add column if not exists collects   integer default 0;
alter table posts add column if not exists shares     integer default 0;
alter table posts add column if not exists author_url text;
create index if not exists posts_tracker_idx on posts (tracker);

-- 2) TikTok 竞对 (tracker = 'TT') — 都已核实是官方账号 / all verified official accounts
insert into competitors (username, tracker, active, notes) values
  ('bika.my',           'TT', true, 'BIKA (Hua Huat Manufacturing) — cheese corn sticks, direct competitor'),
  ('misterpotatomy',    'TT', true, 'Mister Potato Malaysia (MAMEE)'),
  ('laysmalaysia',      'TT', true, 'Lay''s Malaysia (PepsiCo)'),
  ('mamee.my',          'TT', true, 'MAMEE Official (corporate)'),
  ('iammameemonster',   'TT', true, 'Mamee Monster (MAMEE)'),
  ('twisties.malaysia', 'TT', true, 'Twisties Malaysia — cheese snack (Mondelez)')
on conflict do nothing;

-- 3) Instagram 竞对 (tracker = 'IG')
insert into competitors (username, tracker, active, notes) values
  ('superringofficial', 'IG', true, 'Super Ring (Oriental Food Industries) — cheese ring, direct competitor'),
  ('bika.my',           'IG', true, 'BIKA official Instagram')
on conflict do nothing;

-- 4) Facebook 竞对 (tracker = 'FB') — 公开专页链接 / public Page links
insert into competitors (username, tracker, active, notes) values
  ('https://www.facebook.com/SuperRingOfficial/', 'FB', true, 'Super Ring official page (Oriental Food Industries)'),
  ('https://www.facebook.com/BIKA.MY/',           'FB', true, 'BIKA official page')
on conflict do nothing;

-- 5) 小红书竞对 (tracker = 'XHS')
insert into competitors (username, tracker, active, notes) values
  ('https://www.xiaohongshu.com/user/profile/64a275330000000011000e12', 'XHS', true,
   'BIKA official 小红书 (linked from bika.com.my)')
on conflict do nothing;

-- ↓↓↓ 其他小红书官方号:在小红书 App 打开主页 → 分享 → 复制链接,贴在下面,去掉 -- 再 Run ↓↓↓
--     Other XHS official accounts: open the profile in the app → Share → Copy link, paste below
-- insert into competitors (username, tracker, active, notes) values
--   ('https://www.xiaohongshu.com/user/profile/贴Mister Potato的ID', 'XHS', true, 'Mister Potato 薯片先生'),
--   ('https://www.xiaohongshu.com/user/profile/贴乐事中国的ID',      'XHS', true, '乐事 Lay''s China'),
--   ('https://www.xiaohongshu.com/user/profile/贴MAMEE的ID',         'XHS', true, 'MAMEE 妈咪')
-- on conflict do nothing;

-- 6) 检查结果 / check what's on the list now
select tracker, username, active, notes from competitors order by tracker, username;
