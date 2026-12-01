'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');

const { shouldRedact, redactEnvMap } = require('../lib/redact');

test('redaction covers mixed-case default secret names and preserves safe values', () => {
  const candidate = Object.freeze({
    Jwt_Secret: 'fixture-secret',
    POSTGRES_PASSWORD: 'fixture-password',
    refresh_Token: 'fixture-token',
    API_KEY: 'fixture-key',
    token_pepper: 'fixture-pepper',
    WEBSITE_DOMAIN: 'example.test',
    PORT: '8080',
  });
  const projected = redactEnvMap(candidate);
  assert.deepEqual(projected, {
    Jwt_Secret: '<redacted>',
    POSTGRES_PASSWORD: '<redacted>',
    refresh_Token: '<redacted>',
    API_KEY: '<redacted>',
    token_pepper: '<redacted>',
    WEBSITE_DOMAIN: 'example.test',
    PORT: '8080',
  });
  assert.equal(candidate.POSTGRES_PASSWORD, 'fixture-password');
  for (const value of Object.values(candidate).filter((item) => item.startsWith('fixture-'))) {
    assert.equal(JSON.stringify(projected).includes(value), false, 'private fixture escaped projection');
  }
});

test('redaction can use an explicit keyword inventory without hiding unrelated fields', () => {
  assert.equal(shouldRedact(null), false);
  assert.equal(shouldRedact('smtp-cookie', ['COOKIE']), true);
  assert.equal(shouldRedact('smtp-host', ['COOKIE']), false);
  assert.deepEqual(redactEnvMap({
    SESSION_COOKIE: 'ignored-fixture',
    DB_PASSWORD_PRESENT: 'true',
  }, ['COOKIE']), {
    SESSION_COOKIE: '<redacted>',
    DB_PASSWORD_PRESENT: 'true',
  });
});
