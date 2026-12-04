// Reviewed consumer-import adaptations only. Fixed upstream libraries retain
// their real package identities and are never edited by this hook.
const assert = require('node:assert/strict');
const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');

const digest = (content) => crypto.createHash('sha256').update(content).digest('hex');
const sha256 = (file) => digest(fs.readFileSync(file));

// Only the three reviewed import adaptations are permitted. The original
// patch files remain checked and both exact npm file digests stay unchanged.
const replacements = Object.freeze({
  '@eslint/eslintrc': ['import minimatch from "minimatch";', 'import * as minimatch from "minimatch";'],
  '@redocly/openapi-core': ['const minimatch = require("minimatch");', 'const { minimatch } = require("minimatch");'],
  'eslint-plugin-react': ["const minimatch = require('minimatch');", "const { minimatch } = require('minimatch');"],
});

function inspect(root, { allowUnpatched = false, allowOmitted = false } = {}) {
  const manifest = JSON.parse(
    fs.readFileSync(path.join(root, 'scripts/tooling-compatibility.json'))
  );
  assert.equal(manifest.version, 1, 'Unsupported tooling compatibility manifest');
  const patchesDirectory = path.join(root, 'patches');
  assert.deepEqual(
    fs.readdirSync(patchesDirectory).sort(),
    manifest.patches.map((patch) => patch.file).sort(),
    'Tooling patch inventory changed'
  );
  for (const patch of manifest.patches) {
    assert.equal(
      sha256(path.join(patchesDirectory, patch.file)),
      patch.sha256,
      `Changed patch: ${patch.file}`
    );
  }

  const installed = manifest.targets.map((target) => ({
    ...target,
    directory: path.join(root, 'node_modules', target.name),
    present: fs.existsSync(path.join(root, 'node_modules', target.name, 'package.json')),
  }));
  if (allowOmitted && installed.every((target) => !target.present)) return { omitted: true, installed };
  for (const target of installed) {
    assert.ok(target.present, `Missing tooling target: ${target.name}`);
    const pkg = JSON.parse(fs.readFileSync(path.join(target.directory, 'package.json')));
    assert.equal(pkg.name, target.name, `Unexpected target identity: ${target.name}`);
    assert.equal(pkg.version, target.version, `Review updated tooling target: ${target.name}`);
    for (const file of target.files) {
      const hash = sha256(path.join(target.directory, file.path));
      assert.ok(
        hash === file.after || (allowUnpatched && hash === file.before),
        `Unverified tooling consumer: ${target.name}/${file.path}`
      );
    }
  }
  return { omitted: false, installed };
}

function inspectCompatibility(root, options) {
  return { omitted: inspect(root, options).omitted };
}

function applyCompatibility(root, { allowOmitted = false } = {}) {
  const { omitted, installed } = inspect(root, { allowOmitted, allowUnpatched: true });
  if (omitted) return;
  const writes = [];
  for (const target of installed) {
    for (const file of target.files) {
      const destination = path.join(target.directory, file.path);
      const expectedLocation = path.join(fs.realpathSync(root), 'node_modules', target.name, file.path);
      assert.equal(fs.realpathSync(destination), expectedLocation, 'Cannot adapt linked tooling files');
      assert.ok(fs.lstatSync(destination).isFile(), 'Expected a regular tooling file');
      const original = fs.readFileSync(destination);
      if (digest(original) === file.after) continue;
      assert.equal(digest(original), file.before, 'Tooling source changed during adaptation');
      assert.ok(Object.hasOwn(replacements, target.name), 'Unsupported tooling adaptation');
      const [from, to] = replacements[target.name];
      const text = original.toString('utf8');
      const onlyMatch = text.indexOf(from);
      assert.ok(onlyMatch >= 0 && onlyMatch === text.lastIndexOf(from), 'Expected one reviewed import');
      const changed = Buffer.from(text.replace(from, to));
      assert.equal(digest(changed), file.after, 'Tooling adaptation differs from reviewed result');
      writes.push([destination, changed]);
    }
  }
  for (const [destination, changed] of writes) fs.writeFileSync(destination, changed);
  inspectCompatibility(root);
}

if (require.main === module) {
  const root = path.resolve(__dirname, '..');
  const args = process.argv.slice(2);
  try {
    if (args.length === 1 && args[0] === '--verify') {
      inspectCompatibility(root);
    } else {
      assert.equal(args.length, 0, 'Unsupported tooling compatibility command');
      const omitted = String(process.env.npm_config_omit || '').split(/[\s,]+/);
      applyCompatibility(root, {
        allowOmitted: omitted.includes('dev') || process.env.NODE_ENV === 'production',
      });
    }
  } catch (error) {
    process.stderr.write(`Tooling compatibility verification failed: ${error.message}\n`);
    process.exitCode = 1;
  }
}

module.exports = { inspectCompatibility, applyCompatibility };
