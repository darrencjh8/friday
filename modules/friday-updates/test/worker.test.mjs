import assert from 'node:assert/strict';
import worker from '../src/index.js';

const files = new Map([
  ['android/latest.json', '{"versionCode":101,"versionName":"0.2.0.1","apk":"friday-0.2.0.1.apk","sha256":"abc","size":3}'],
  ['android/friday-0.2.0.1.apk', 'APK'],
]);
const env = {
  ROUTER_PASSWORD: 'test-only-password',
  BUCKET: {
    async get(key) {
      const body = files.get(key);
      return body === undefined ? null : { body, size: body.length };
    },
  },
};
const call = (path, headers = {}, method = 'GET') =>
  worker.fetch(new Request(`https://updates.fridayos.fyi${path}`, { headers, method }), env);
const AUTH = { Authorization: 'Bearer test-only-password' };

// 401 for missing/wrong password, empty body.
for (const headers of [{}, { Authorization: 'Bearer wrong' }, { Authorization: 'Basic x' }]) {
  const res = await call('/android/latest.json', headers);
  assert.equal(res.status, 401);
  assert.equal(await res.text(), '');
}

// Happy paths.
const manifest = await call('/android/latest.json', AUTH);
assert.equal(manifest.status, 200);
assert.match(manifest.headers.get('Content-Type'), /application\/json/);
assert.equal(JSON.parse(await manifest.text()).versionCode, 101);

const apk = await call('/android/friday-0.2.0.1.apk', AUTH);
assert.equal(apk.status, 200);
assert.equal(await apk.text(), 'APK');

// Everything else 404: unknown paths, missing objects, bad names, non-GET.
for (const [path, method] of [
  ['/', 'GET'],
  ['/android/', 'GET'],
  ['/android/../latest.json', 'GET'],
  ['/android/missing.apk', 'GET'],
  ['/android/latest.json', 'POST'],
  ['/android/friday-0.2.0.1.apk?x=1', 'GET'], // query is fine for pathname routing; still serves
]) {
  const res = await call(path, AUTH, method);
  if (path.includes('?x=1')) assert.equal(res.status, 200);
  else assert.equal(res.status, 404, `${method} ${path}`);
}

console.log('worker.test.mjs: all assertions passed');
