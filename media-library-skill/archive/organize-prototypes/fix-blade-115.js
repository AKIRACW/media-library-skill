/**
 * 修复 115 上《银翼杀手 2099》：删重复 E01、目录与文件改规范中文名。
 * 默认预演；--apply 执行。
 */
const path = require('path');
const dir = path.join(__dirname, '..', 'media-organizer-webui', 'lib');
const { createFs } = require(path.join(dir, 'incoming-source'));
const ds = require(path.join(dir, 'ds-browser'));
const rules = require(path.join(dir, 'rules'));
const naming = require(path.join(dir, 'naming'));

const ROOT_FID = '3096695335783759549';
const SHOW = 'TV Shows/Blade Runner 2099 (2026) [tmdbid-171802]';
const NEW_DIR = '银翼杀手 2099 (Blade Runner 2099) (2026) [tmdbid-171802]';
const META = {
  localized_title: '银翼杀手 2099',
  original_title: 'Blade Runner 2099',
  release_year: '2026',
  verified: true,
  tmdb_id: 171802
};

function tagOf(name) {
  const base = name.replace(/\.[a-z0-9]+$/i, '');
  const m = base.match(/S\d{1,2}E\d{1,3}/i);
  if (!m) return '';
  return base.slice(m.index + m[0].length).replace(/^[.\s_-]+/, '');
}

(async () => {
  const apply = process.argv.includes('--apply');
  const api = createFs({ account: '1', rootFid: ROOT_FID });
  const rootEntries = await api.listDir('TV Shows');
  const show = rootEntries.find((e) => e.isDir && e.name === 'Blade Runner 2099 (2026) [tmdbid-171802]');
  if (!show) {
    console.log('未找到原目录，可能已经改过名');
    process.exit(1);
  }

  const s1 = await api.listDir(SHOW + '/Season 01');
  const vids = s1.filter((e) => !e.isDir && /\.(mkv|mp4)$/i.test(e.name));
  const dup = vids.find((e) => /\(1\)\.mkv$/i.test(e.name));
  const baseE01 = vids.find((e) => /S01E01/i.test(e.name) && !/\(1\)/.test(e.name));

  const plan = [];
  if (dup && baseE01) {
    plan.push({
      act: 'delete',
      name: dup.name,
      size: dup.size,
      note: dup.size === baseE01.size ? '与原 E01 同大小，确认重复' : '大小不同，需人工确认'
    });
  }
  plan.push({ act: 'renameDir', from: SHOW, to: NEW_DIR });

  for (const v of vids) {
    if (/\(1\)\.mkv$/i.test(v.name)) continue;
    const eps = rules.parseEpisodes(v.name);
    if (!eps || !eps.episodes || !eps.episodes.length) {
      plan.push({ act: 'skip', name: v.name, note: '无 SxxEyy' });
      continue;
    }
    const ext = path.extname(v.name);
    const newName = naming.episodeFileName(META, eps.season, eps.episodes, tagOf(v.name), ext, '2026');
    plan.push({ act: 'rename', from: v.name, to: newName });
  }

  console.log(JSON.stringify(plan, null, 2));
  if (!apply) {
    console.log('\n预演结束（未修改）。加 --apply 执行。');
    return;
  }

  if (dup && baseE01) {
    if (dup.size !== baseE01.size) throw new Error('重复文件大小不一致，停止');
    await ds.deleteFiles('1', [dup.id]);
    await new Promise((r) => setTimeout(r, 2000));
    const after = await api.listDir(SHOW + '/Season 01');
    if (after.some((e) => e.name === dup.name)) throw new Error('删除未生效');
    console.log('已删除重复：' + dup.name);
  }

  const dirFid = await api.fidOf(SHOW);
  await ds.renameFile('1', dirFid, path.basename(NEW_DIR));
  console.log('已重命名目录 → ' + path.basename(NEW_DIR));
  await new Promise((r) => setTimeout(r, 1500));

  const api2 = createFs({ account: '1', rootFid: ROOT_FID });
  const s1b = await api2.listDir(NEW_DIR + '/Season 01');
  let ok = 0, fail = 0;
  for (const v of s1b) {
    if (v.isDir || !/\.(mkv|mp4)$/i.test(v.name)) continue;
    const eps = rules.parseEpisodes(v.name);
    if (!eps || !eps.episodes || !eps.episodes.length) continue;
    const ext = path.extname(v.name);
    const newName = naming.episodeFileName(META, eps.season, eps.episodes, tagOf(v.name), ext, '2026');
    if (!newName || newName === v.name) { ok++; continue; }
    try {
      await ds.renameFile('1', v.id, newName);
      ok++;
      console.log('改名 ' + v.name + '\n  → ' + newName);
    } catch (e) {
      fail++;
      console.log('失败 ' + v.name + '：' + e.message);
    }
  }
  console.log('完成：改名 ' + ok + ' 个，失败 ' + fail + ' 个。');
})();
