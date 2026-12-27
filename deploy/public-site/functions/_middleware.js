/* The lock on the preview of the public site: HTTP Basic Auth, for every file.
   Cloudflare Pages runs this in front of the static files when scripts/deploy_site.sh
   uploads it with them (`preview`). It is not part of the site itself, and `public` leaves
   it out. The password is the Pages secret SITE_PASSWORD; without one nothing is shown. */

const NEVER_INDEX = { "X-Robots-Tag": "noindex, nofollow", "Cache-Control": "private, no-store" };

/* Same time whatever is given: both sides are hashed, then every byte is compared. */
async function same(a, b) {
  const bytes = (text) => crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  const [x, y] = (await Promise.all([bytes(a), bytes(b)])).map((d) => new Uint8Array(d));
  let different = 0;
  for (let i = 0; i < x.length; i++) different |= x[i] ^ y[i];
  return different === 0;
}

/* The password of an Authorization header; the user name may be anything. */
function given(header) {
  const match = /^Basic ([A-Za-z0-9+/=]+)$/i.exec(header || "");
  if (!match) return null;
  try {
    const text = new TextDecoder().decode(Uint8Array.from(atob(match[1]), (c) => c.charCodeAt(0)));
    const colon = text.indexOf(":");
    return colon < 0 ? null : text.slice(colon + 1);
  } catch {
    return null;
  }
}

export async function onRequest({ request, env, next }) {
  const address = new URL(request.url);
  if (address.protocol === "http:") {             // the password is only ever asked for over HTTPS
    address.protocol = "https:";
    return new Response(null, { status: 301, headers: { Location: address.href, ...NEVER_INDEX } });
  }
  if (!env.SITE_PASSWORD) {
    return new Response("This preview has no password set, so it stays closed.", { status: 503, headers: NEVER_INDEX });
  }
  const password = given(request.headers.get("Authorization"));
  if (password === null || !(await same(password, env.SITE_PASSWORD))) {
    return new Response("This preview needs a password.", {
      status: 401,
      headers: { "WWW-Authenticate": 'Basic realm="Living Evidence preview", charset="UTF-8"', ...NEVER_INDEX },
    });
  }
  const page = await next();
  const answer = new Response(page.body, page);   // its headers can only be changed on a copy
  for (const [name, value] of Object.entries(NEVER_INDEX)) answer.headers.set(name, value);
  answer.headers.set("X-Content-Type-Options", "nosniff");
  answer.headers.set("Referrer-Policy", "strict-origin-when-cross-origin");
  return answer;
}
