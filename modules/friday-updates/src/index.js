// friday-updates Worker: serves the Dots Android self-update manifest and APKs
// from the private R2 bucket `friday-updates` on updates.fridayos.fyi.
//
// The only lock is the shared password: Authorization: Bearer <ROUTER_PASSWORD>
// (the router manager password; set with `wrangler secret put ROUTER_PASSWORD`,
// never in code). There is deliberately no Cloudflare Access app on this
// hostname — the phone cannot do the browser login — and no CORS, no listing.
//
// Allowed requests: GET only (everything else 404):
//   /android/latest.json   -> android/latest.json from R2
//   /android/<name>.apk    -> android/<name>.apk from R2
//                             (<name>: letters, digits, dot, dash, underscore)

const APK_NAME = /^[A-Za-z0-9._-]+\.apk$/;

// Constant-time string equality (no early exit on mismatch position/length).
function secretEqual(provided, expected) {
  const a = new TextEncoder().encode(provided ?? '');
  const b = new TextEncoder().encode(expected ?? '');
  let diff = a.length ^ b.length;
  const n = Math.max(a.length, b.length);
  for (let i = 0; i < n; i++) {
    diff |= (a[i] ?? 0) ^ (b[i] ?? 0);
  }
  return diff === 0;
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);

    const auth = request.headers.get('Authorization') ?? '';
    const token = auth.startsWith('Bearer ') ? auth.slice('Bearer '.length) : '';
    if (!env.ROUTER_PASSWORD || !secretEqual(token, env.ROUTER_PASSWORD)) {
      return new Response(null, { status: 401 });
    }

    if (request.method !== 'GET') {
      return new Response(null, { status: 404 });
    }

    let key = null;
    let contentType = null;
    if (url.pathname === '/android/latest.json') {
      key = 'android/latest.json';
      contentType = 'application/json';
    } else if (url.pathname.startsWith('/android/')) {
      const name = url.pathname.slice('/android/'.length);
      if (APK_NAME.test(name)) {
        key = `android/${name}`;
        contentType = 'application/vnd.android.package-archive';
      }
    }
    if (key === null) {
      return new Response(null, { status: 404 });
    }

    const object = await env.BUCKET.get(key);
    if (object === null) {
      return new Response(null, { status: 404 });
    }
    return new Response(object.body, {
      headers: {
        'Content-Type': contentType,
        'Content-Length': String(object.size),
      },
    });
  },
};
