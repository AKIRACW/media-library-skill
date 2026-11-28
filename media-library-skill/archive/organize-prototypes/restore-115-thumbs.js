'use strict';

/**
 * 把 mfetch 误判为垃圾的剧集缩略图从 _junk 移回 Season 01。
 * 默认预演；--apply 执行。
 */
const path = require('path');
const { createFs } = require(path.join(__dirname, '..', 'media-organizer-webui', 'lib', 'incoming-source'));

const APPLY = process.argv.includes('--apply');
const SHOW = 'TV Shows/喜人奇妙夜 (2024) [tmdbid-257161]';
const JUNK = '_junk/Mfetch/tv@115/喜人奇妙夜 (2024) [tmdbid-257161]';

(async () => {
  const fs = createFs({ account: '1', rootFid: '3096695335783759549', rootPath: '/MEDIA' });
  const season = (await fs.listDir(SHOW)).find((e) => e.isDir && /^Season 01$/i.test(e.name));
  if (!season) throw new Error('找不到 Season 01');
  const files = (await fs.listDir(JUNK)).filter((e) => !e.isDir);
  const seasonNames = new Set((await fs.listDir(SHOW + '/Season 01')).map((e) => e.name));
  console.log(`${APPLY ? 'APPLY' : 'DRY-RUN'} 计划移回 ${files.length} 个缩略图`);
  for (const f of files) {
    if (seasonNames.has(f.name)) { console.log(`  跳过（同名已存在）：${f.name}`); continue; }
    console.log(`  ${f.name} → ${SHOW}/Season 01/`);
    if (!APPLY) continue;
    try {
      await fs.move([f.id], season.id);
    } catch (e) {
      console.log(`  ✗ ${f.name}: ${e.message}`);
    }
  }
})().catch((e) => { console.error(e); process.exit(1); });
