'use strict';
const fs = require('fs');
const path = require('path');
const src = require('C:/Users/AMZ/WorkBuddy/spaces/2026_11_26_11-52-54/media-organizer-webui/lib/incoming-source.js');

const DS = { account: '3', rootFid: '986f3b54a98b4ba2b9a7f5f8d60b3d5a', rootPath: '/Media', name: '夸克网盘' };
const TV_DIR = '咒术回战 (呪術廻戦) (2020) [tmdbid-95479]';
const TV_SEASON = 'Season 01';

function epName(n, tag, ext) {
  return `咒术回战.呪術廻戦.2020.S01E${String(n).padStart(2, '0')}.${tag}.${ext}`;
}

function walk(fsx) {
  const files = [];
  async function rec(rel) {
    for (const e of await fsx.listDir(rel)) {
      const r = rel ? rel + '/' + e.name : e.name;
      if (e.isDir) await rec(r);
      else files.push({ rel: r, name: e.name, size: e.size, id: e.id });
    }
  }
  return rec('Incoming').then(() => files);
}

(async () => {
  const fsx = src.createFs(DS);
  const files = await walk(fsx);
  const byRel = new Map(files.map((f) => [f.rel, f]));
  const entries = [];
  const used = new Set();

  const S1_VIDEO = /^Incoming\/[^/]+\/第一季\/\[YE\] 咒术回战\s*\[(\d{2})\]/;
  const S2_VIDEO = /^Incoming\/[^/]+\/第二季\/\[YE\] 咒术回战 S2\s*\[(\d{2})\]/;
  const CULLING = /^Incoming\/Z【动漫】咒术回战 死灭回游 前篇最新4K高清完整版\/(\d{2})最新4K高清完整版\.mp4$/;
  const S1_SUB = /第一季\/外挂字幕文件[^/]*\/Jujutsu\.Kaisen\.S01E(\d{2})\./;
  const S2_SUB = /第二季\/字幕\/Jujutsu Kaisen S2 BeanSub&amp;FZSD Subs\/(sc|tc)\/[^/]* - (\d{2}) /;

  for (const f of files) {
    let m;
    if ((m = f.rel.match(S1_VIDEO))) {
      const n = Number(m[1]);
      const target = `TV Shows/${TV_DIR}/${TV_SEASON}/${epName(n, '2160p.Ma10p.x265.flac.aac', 'mkv')}`;
      entries.push({ action: 'move', src: f.rel, target, kind: 'video', ep: n });
      used.add(f.rel);
    } else if ((m = f.rel.match(S2_VIDEO))) {
      const n = 24 + Number(m[1]);
      const target = `TV Shows/${TV_DIR}/${TV_SEASON}/${epName(n, '2160p.Ma10p.x265.flac', 'mkv')}`;
      entries.push({ action: 'move', src: f.rel, target, kind: 'video', ep: n });
      used.add(f.rel);
    } else if ((m = f.rel.match(CULLING))) {
      const n = 47 + Number(m[1]);
      const target = `TV Shows/${TV_DIR}/${TV_SEASON}/${epName(n, '2160p', 'mp4')}`;
      entries.push({ action: 'move', src: f.rel, target, kind: 'video', ep: n });
      used.add(f.rel);
    } else if ((m = f.rel.match(S1_SUB))) {
      const n = Number(m[1]);
      const stem = epName(n, '2160p.Ma10p.x265.flac.aac', 'mkv').replace(/\.mkv$/, '');
      const target = `TV Shows/${TV_DIR}/${TV_SEASON}/${stem}.zh-CN.ass`;
      entries.push({ action: 'move', src: f.rel, target, kind: 'sub', ep: n });
      used.add(f.rel);
    } else if ((m = f.rel.match(S2_SUB))) {
      const n = 24 + Number(m[2]);
      const stem = epName(n, '2160p.Ma10p.x265.flac', 'mkv').replace(/\.mkv$/, '');
      const target = `TV Shows/${TV_DIR}/${TV_SEASON}/${stem}.${m[1] === 'sc' ? 'zh-CN' : 'zh-TW'}.ass`;
      entries.push({ action: 'move', src: f.rel, target, kind: 'sub', ep: n, lang: m[1] });
      used.add(f.rel);
    }
  }

  for (const f of files) {
    if (used.has(f.rel)) continue;
    const tail = f.rel.replace(/^Incoming\//, '');
    entries.push({ action: 'quarantine', src: f.rel, target: `_junk/Incoming/${tail}`, kind: 'junk', size: f.size });
  }

  const targets = entries.map((e) => e.target);
  const dup = targets.filter((t, i) => targets.indexOf(t) !== i);
  const conflicts = [];
  for (const t of [...new Set(targets)]) {
    if (await fsx.exists(t)) conflicts.push(t);
  }
  const counts = entries.reduce((a, e) => {
    const k = e.kind + ':' + e.action;
    a[k] = (a[k] || 0) + 1;
    return a;
  }, {});
  const bytesMove = entries.filter((e) => e.action === 'move')
    .reduce((n, e) => n + (byRel.get(e.src).size || 0), 0);
  const bytesQuar = entries.filter((e) => e.action === 'quarantine')
    .reduce((n, e) => n + (byRel.get(e.src).size || 0), 0);

  const plan = {
    generatedAt: new Date().toISOString(),
    root: '/Media',
    ds: DS,
    counts,
    bytesMove,
    bytesQuarantine: bytesQuar,
    duplicates: dup,
    conflicts,
    entries
  };
  fs.writeFileSync(path.join(__dirname, 'quark-organize-plan.json'), JSON.stringify(plan, null, 2));
  console.log(JSON.stringify({
    counts,
    bytesMoveGiB: (bytesMove / 2 ** 30).toFixed(2),
    bytesQuarantineGiB: (bytesQuar / 2 ** 30).toFixed(2),
    duplicates: dup,
    conflicts,
    episodes: entries.filter((e) => e.kind === 'video').map((e) => e.ep).sort((a, b) => a - b)
  }, null, 2));
  console.log('sample moves:');
  for (const e of entries.filter((x) => x.action === 'move').slice(0, 4)) console.log(' ', e.src, '->', e.target);
  for (const e of entries.filter((x) => x.action === 'quarantine').slice(0, 6)) console.log(' Q', e.src, '->', e.target);
})().catch((e) => { console.error('FAIL', e && e.stack || e); process.exit(1); });
