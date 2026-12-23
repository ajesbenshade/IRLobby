import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import ts from 'typescript';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const read = (rel) => readFileSync(path.resolve(__dirname, rel), 'utf8');

const load = (rel) => {
  const source = read(rel);
  const { outputText } = ts.transpileModule(source, {
    compilerOptions: {
      module: ts.ModuleKind.CommonJS,
      target: ts.ScriptTarget.ES2019,
      esModuleInterop: true,
    },
  });
  const module = { exports: {} };
  new Function('exports', 'module', outputText)(module.exports, module);
  return module.exports;
};

const {
  NetworkError,
  shouldRetryQuery,
  isTransientError,
  extractApiErrorMessage,
  errorMessage,
  statusOf,
} = load('../src/lib/apiErrors.ts');

test('reads retry only when the server did not answer, and never on a 4xx', () => {
  assert.equal(shouldRetryQuery(0, new NetworkError()), true);
  assert.equal(shouldRetryQuery(2, new NetworkError()), false);
  assert.equal(shouldRetryQuery(0, Object.assign(new Error('401: expired'), { status: 401 })), false);
  assert.equal(shouldRetryQuery(0, Object.assign(new Error('404: missing'), { status: 404 })), false);
  assert.equal(shouldRetryQuery(0, Object.assign(new Error('503: down'), { status: 503 })), true);
  assert.equal(isTransientError(Object.assign(new Error('nope'), { status: 400 })), false);
  assert.equal(statusOf(Object.assign(new Error('x'), { status: 409 })), 409);
});

test('error text drops HTML pages and status prefixes', () => {
  assert.equal(extractApiErrorMessage('<html>bad gateway</html>', 'Request failed'), 'Request failed');
  assert.equal(extractApiErrorMessage({ detail: 'Title is required.' }), 'Title is required.');
  assert.equal(extractApiErrorMessage({ description: ['This field may not be blank.'] }), 'This field may not be blank.');
  assert.equal(errorMessage(new Error('400: Title is required.'), 'fallback'), 'Title is required.');
  assert.equal(errorMessage(new NetworkError(), 'fallback'), new NetworkError().message);
});

test('reconnect delay grows and then caps', () => {
  const source = read('../src/lib/chatSocket.ts');
  assert.match(source, /Math\.min\(1000 \* 2 \*\* Math\.max\(0, attempt\), MAX_DELAY_MS\)/);
  assert.match(source, /CLOSE_NOT_ALLOWED = 4403/);
  assert.match(source, /getFreshAccessToken/);
  assert.match(source, /type: 'ping'/);
  assert.match(source, /visibilitychange/);
  assert.match(source, /socket\.onclose = null/);
});

test('profile imports the Franconia church name it searches for', () => {
  const profile = read('../src/pages/profile.tsx');
  assert.match(profile, /FRANCONIA_CHURCH_NAME/);
  assert.match(profile, /from '@\/lib\/profileForm'/);
});

test('voting hides create unless the member can post, and guards a double submit', () => {
  const list = read('../src/pages/voting-list.tsx');
  const ballot = read('../src/pages/voting-ballot.tsx');
  assert.match(list, /\{canCreate \? \(/);
  assert.match(ballot, /castingRef\.current/);
  assert.match(ballot, /void refresh\(\)/);
});

test('directory treats only a missing first page as unavailable', () => {
  const client = read('../src/lib/directoryClient.ts');
  assert.match(client, /fetched === 0 && isMissingDirectoryStatus/);
});

test('host form sends ISO times and uploads photos through the API client', () => {
  const host = read('../src/pages/foyer-host.tsx');
  assert.match(host, /type="datetime-local"/);
  assert.match(host, /localInputToIso/);
  assert.match(host, /apiRequest\('POST', `\/api\/activities\/\$\{saved\.id\}\/photos\/`, body\)/);
  assert.doesNotMatch(host, /fetch\(`\/api\/activities/);
});

test('a failed profile load stays signed in and offers a retry', () => {
  const app = read('../src/App.tsx');
  const auth = read('../src/hooks/useAuth.ts');
  assert.match(app, /token && !user && profileError/);
  assert.match(auth, /isAuthenticated: !!token && !!user/);
  assert.match(auth, /A refresh that got no answer leaves the session alone/);
});

test('service worker does not cache API responses', () => {
  const worker = read('../public/sw.js');
  assert.doesNotMatch(worker, /foyer-api/);
  assert.match(worker, /API calls always go to the network/);
  assert.match(worker, /API responses are never stored/);
});

test('member profiles use the profile card route', () => {
  const page = read('../src/pages/user-detail.tsx');
  assert.match(page, /fetchMemberCard/);
  assert.doesNotMatch(page, /`\/api\/users\/\$\{userId\}\/`/);
});
