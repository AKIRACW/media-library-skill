'use strict';
const fs = require('fs');
const src = require('C:/Users/AMZ/WorkBuddy/spaces/2026_11_26_11-52-54/media-organizer-webui/lib/incoming-source.js');

const DS = { account: '3', rootFid: '986f3b54a98b4ba2b9a7f5f8d60b3d5a', rootPath: '/Media', name: '夸克网盘' };
const REL = 'TV Shows/咒术回战 (呪術廻戦) (2020) [tmdbid-95479]/Season 01';
const APPLY = process.argv.includes('--apply');
const LOG = 'C:/Users/AMZ/WorkBuddy/spaces/2026_11_26_11-52-54/.tmp/fix-jujutsu-subs-log.jsonl';
const RB = 'C:/Users/AMZ/WorkBuddy/spaces/2026_11_26_11-52-54/.tmp/fix-jujutsu-subs-rollback.json';

(async () => {
  const fsx = src.createFs(DS);
  const entries = await fsx.listDir(REL);
  const subs = entries.filter((e) => !e.isDir && /\.ass$/i.test(e.name));
  const ops = [];
  for (const f of subs) {
    const m = f.name.match(/\.S01E(\d{2})\./);
    if (!m) continue;
    const ep = Number(m[1]);
    if (ep < 49 || ep > 71) continue;
    const targetEp = ep - 24;
    const newName = f.name.replace(/\.S01E\d{2}\./, '.S01E' + String(targetEp).padStart(2, '0') + '.');
    ops.push({ id: f.id, ep, targetEp, from: f.name, to: newName });
  }
  ops.sort((a, b) => a.ep - b.ep || a.from.localeCompare(b.from));
  console.log((APPLY ? 'APPLY' : 'DRY-RUN') + ' 待改名 ' + ops.length + ' 个字幕');
  for (const o of ops) console.log('  E' + o.ep + ' -> E' + String(o.targetEp).padStart(2, '0') + '  ' + o.from);

  if (!APPLY) { console.log('预演结束，未改动任何文件。'); return; }

  const log = [];
  let ok = 0, fail = 0;
  for (const o of ops) {
    try {
      await fsx.rename(o.id, o.to);
      ok++;
      log.push({ at: new Date().toISOString(), from: o.from, to: o.to, ep: o.ep, targetEp: o.targetEp, ok: true });
    } catch (e) {
      fail++;
      log.push({ at: new Date().toISOString(), from: o.from, to: o.to, ep: o.ep, targetEp: o.targetEp, ok: false, error: String(e && e.message || e) });
      console.error('FAIL', o.from, String(e && e.message || e));
    }
  }
  fs.appendFileSync(LOG, log.map((x) => JSON.stringify(x)).join('\n') + '\n', 'utf8');
  fs.writeFileSync(RB, JSON.stringify({ generatedAt: new Date().toISOString(), dir: REL, ops }, null, 2), 'utf8');
  console.log('完成：' + ok + ' 成功 / ' + fail + ' 失败');
  console.log('日志：' + LOG);
  console.log('回滚：' + RB);
})().catch((e) => { console.error(e); process.exit(1); });
