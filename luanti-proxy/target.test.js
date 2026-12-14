const test = require('node:test');
const assert = require('node:assert/strict');
const { isAllowedDestination } = require('./target');

const target = { host: '10.200.109.88', port: 30000 };

test('allows UDP only to the configured game server', () => {
  assert.equal(isAllowedDestination(target.host, target.port, target, true), true);
});

test('rejects other hosts and ports', () => {
  assert.equal(isAllowedDestination('127.0.0.1', target.port, target, true), false);
  assert.equal(isAllowedDestination(target.host, 53, target, true), false);
});

test('rejects traffic until the configured target has loaded', () => {
  assert.equal(isAllowedDestination(target.host, target.port, target, false), false);
});
