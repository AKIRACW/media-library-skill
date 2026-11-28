const path = require('path');
const dir = path.join(__dirname, '..', 'media-organizer-webui', 'lib');
const ds = require(path.join(dir, 'ds-browser'));
const rules = require(path.join(dir, 'rules'));
const naming = require(path.join(dir, 'naming'));

const SHOW_FID = '3571657857432552504';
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
  const show = await ds.listDir('1', SHOW_FID, true);
  const season = show.dirs.find((d) => d.name === 'Season 01');
  if (!season) throw new Error('找不到 Season 01');
  const files = (await ds.listDir('1', season.id, true)).files;
  const plan = [];
  for (const f of files) {
    const eps = rules.parseEpisodes(f.name);
    if (!eps || !eps.episodes || !eps.episodes.length) continue;
    const newName = naming.episodeFileName(
      META, eps.season, eps.episodes, tagOf(f.name), path.extname(f.name), '2026'
    );
    if (newName && newName !== f.name) plan.push({ id: f.id, from: f.name, to: newName });
  }
  console.log(JSON.stringify(plan, null, 2));
  if (!apply) { console.log('\n预演结束。'); return; }
  let ok = 0, fail = 0;
  for (const p of plan) {
    try {
      await ds.renameFile('1', p.id, p.to);
      ok++;
      console.log('OK ' + p.to);
    } catch (e) {
      fail++;
      console.log('FAIL ' + p.from + '：' + e.message);
    }
  }
  console.log('完成：' + ok + ' 成功 / ' + fail + ' 失败');
})();
