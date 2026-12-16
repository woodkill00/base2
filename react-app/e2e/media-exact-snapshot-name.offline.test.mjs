import assert from 'node:assert/strict';
import { exactMediaSnapshotName, MEDIA_003_OLD_SHA, MEDIA_003_NEW_SHA } from './media-exact-snapshot-name.ts';

const logical = 'sequence-media-library-003.png';
const binding = { state: 'media-library', project: 'chromium-landscape-touch', environmentHash: 'a'.repeat(64) };
const oldDigest = () => MEDIA_003_OLD_SHA;
const mustNotRead = () => { throw Error('must not read default for ordinary cases'); };
assert.equal(exactMediaSnapshotName(logical, binding, MEDIA_003_NEW_SHA, true, oldDigest),
             `sequence-media-library-003-env-${binding.environmentHash}.png`);
assert.equal(exactMediaSnapshotName(logical, binding, MEDIA_003_NEW_SHA, false, mustNotRead), logical);
assert.equal(exactMediaSnapshotName(logical, binding, MEDIA_003_OLD_SHA, true, mustNotRead), logical);
for (const [name, scope] of [
  [logical, { ...binding, project: 'chromium-desktop' }],
  [logical, { ...binding, state: 'media-picker' }],
  ['sequence-media-library-002.png', binding],
  ['../sequence-media-library-003.png', binding],
]) assert.equal(exactMediaSnapshotName(name, scope, MEDIA_003_NEW_SHA, true, mustNotRead), name);
assert.throws(() => exactMediaSnapshotName(logical,binding,'b'.repeat(64),true,mustNotRead), /unapproved exact/);
assert.throws(() => exactMediaSnapshotName(logical,binding,MEDIA_003_NEW_SHA,true,()=> 'b'.repeat(64)), /unapproved exact/);
assert.throws(() => exactMediaSnapshotName(logical,{...binding,environmentHash:'../not-an-env'},MEDIA_003_NEW_SHA,true,mustNotRead), /unapproved exact/);
assert.throws(() => exactMediaSnapshotName(logical,binding,MEDIA_003_NEW_SHA,true,()=>{ throw Error('missing old file'); }), /missing old file/);
console.log('11 exact Media snapshot selector assertions passed');
