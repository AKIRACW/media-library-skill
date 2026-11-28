'use strict';
const fs = require('fs');
const path = require('path');
const src = require('C:/Users/AMZ/WorkBuddy/spaces/2026_11_26_11-52-54/media-organizer-webui/lib/incoming-source.js');

const APPLY = process.argv.includes('--apply');
const PLAN_PATH = path.join(__dirname, 'quark-organize-plan.json');
const LOG_PATH = path.join(__dirname, 'quark-organize-log.jsonl');
const RB_PATH = path.join(__dirname, 'quark-organize-rollback.json');
const plan = JSON.parse(fs.readFileSync(PLAN_PATH, 'utf8'));
const fsx = src.createFs(plan.ds);

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const byDir = (entries) => {
  const m = new Map();
  for (const e of entries) {
    const d = path.posix.dirname(e.target);
    if (!m.has(d)) m.set(d, []);
    m.get(d).push(e);
  }
  return m;
};

async function indexIncoming() {
  const map = new Map();
  async function rec(rel) {
    for (const e of await fsx.listDir(rel)) {
      const r = rel ? rel + '/' + e.name : e.name;
      if (e.isDir) await rec(r);
      else map.set(r, { id: e.id, name: e.name, size: e.size });
    }
  }
  await rec('Incoming');
  return map;
}

async function moveGroup(entries, index, log) {
  const dirRel = path.posix.dirname(entries[0].target);
  const dirFid = await fsx.ensureDir(dirRel);
  let ok = 0;
  for (const e of entries) {
    const hit = index.get(e.src);
    const want = path.posix.basename(e.target);
    if (!hit) {
      const already = await fsx.exists(e.target);
      log.push({ src: e.src, target: e.target, action: e.action, ok: already, note: already ? 'already-moved' : 'source-missing', at: new Date().toISOString() });
      if (already) ok++;
      continue;
    }
    if (await fsx.exists(e.target)) {
      log.push({ src: e.src, target: e.target, action: e.action, ok: false, error: 'target-exists', at: new Date().toISOString() });
      continue;
    }
    try {
      await fsx.move([hit.id], dirFid);
    } catch (err) {
      log.push({ src: e.src, target: e.target, action: e.action, ok: false, error: 'move: ' + String(err.message || err), at: new Date().toISOString() });
      continue;
    }
    if (want !== hit.name) {
      try {
        await fsx.rename(hit.id, want);
      } catch (err) {
        log.push({ src: e.src, target: e.target, action: e.action, ok: false, error: 'moved-but-rename: ' + String(err.message || err), at: new Date().toISOString() });
        continue;
      }
    }
    ok++;
    log.push({ src: e.src, target: e.target, action: e.action, ok: true, at: new Date().toISOString() });
  }
  return { dirRel, ok, failed: entries.length - ok };
}

(async () => {
  const moves = plan.entries.filter((e) => e.action === 'move');
  const junks = plan.entries.filter((e) => e.action === 'quarantine');
  console.log(`${APPLY ? 'EXECUTE' : 'DRY-RUN'} moves=${moves.length} quarantine=${junks.length}`);
  if (!APPLY) {
    console.log(JSON.stringify({ targetDirs: [...byDir(moves).keys()], junkDirs: [...byDir(junks).keys()].slice(0, 5) }, null, 2));
    return;
  }

  const index = await indexIncoming();
  const log = [];
  let moved = 0;
  let failed = 0;

  for (const [dirRel, group] of byDir(moves)) {
    const r = await moveGroup(group, index, log);
    moved += r.ok; failed += r.failed;
    console.log(`[move] ${dirRel}: ${r.ok}/${group.length}`);
  }
  for (const [dirRel, group] of byDir(junks)) {
    const r = await moveGroup(group, index, log);
    moved += r.ok; failed += r.failed;
    console.log(`[junk] ${dirRel}: ${r.ok}/${group.length}`);
  }

  fs.writeFileSync(LOG_PATH, log.map((l) => JSON.stringify(l)).join('\n') + '\n');
  fs.writeFileSync(RB_PATH, JSON.stringify(plan.entries.map((e) => ({ src: e.src, target: e.target, action: e.action })), null, 2));

  // remove empty dirs deepest-first under Incoming
  const dirs = [];
  async function collect(rel) {
    for (const e of await fsx.listDir(rel)) {
      if (!e.isDir) continue;
      const r = rel ? rel + '/' + e.name : e.name;
      dirs.push(r);
      await collect(r);
    }
  }
  await collect('Incoming');
  dirs.sort((a, b) => b.split('/').length - a.split('/').length);
  let removed = 0;
  for (const d of dirs) {
    try {
      if (await fsx.removeDir(d)) removed++;
      await sleep(60);
    } catch (e) {
      log.push({ dir: d, action: 'rmdir', ok: false, error: String(e.message || e), at: new Date().toISOString() });
    }
  }
  console.log(JSON.stringify({ moved, failed, removedDirs: removed, logPath: LOG_PATH, rollbackPath: RB_PATH }, null, 2));
})().catch((e) => { console.error('FAIL', e && e.stack || e); process.exit(1); });
