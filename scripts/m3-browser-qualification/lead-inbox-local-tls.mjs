import { createHash, X509Certificate } from 'node:crypto';
import { checkServerIdentity } from 'node:tls';
import { request } from 'node:https';

const LOOPBACK = new Set(['127.0.0.1', 'localhost', '[::1]']);
const PIN = /^[A-Za-z0-9+/]{43}=$/;
const leafPin = (leaf) => createHash('sha256').update(
  new X509Certificate(leaf).publicKey.export({ type: 'spki', format: 'der' })
).digest('base64');

export function pinnedOrigins(entries) {
  if (!Array.isArray(entries) || entries.length !== 3) throw Error('m3_tls_invalid_origin_count');
  const values = entries.map(([value, pin]) => {
    const url = new URL(value);
    if (!LOOPBACK.has(url.hostname) || url.protocol !== 'https:' || !url.port ||
        url.pathname !== '/' || url.username || url.password || url.search || url.hash ||
        typeof pin !== 'string' || !PIN.test(pin) ||
        Buffer.from(pin, 'base64').toString('base64') !== pin) {
      throw Error('m3_tls_invalid_pinned_origin');
    }
    return [url.origin, pin];
  });
  if (new Set(values.map(([origin]) => origin)).size !== 3 ||
      new Set(values.map(([, pin]) => pin)).size !== 3) throw Error('m3_tls_duplicate_scope');
  return values;
}

export function verifyLocalTls(origin, pin) {
  const url = new URL(origin);
  if (!LOOPBACK.has(url.hostname) || url.protocol !== 'https:') {
    return Promise.reject(Error('m3_tls_invalid_probe_origin'));
  }
  return new Promise((resolve, reject) => {
    const probe = request(url, {
      method: 'HEAD',
      agent: false,
      rejectUnauthorized: true,
      checkServerIdentity(host, cert) {
        if (checkServerIdentity(host, cert) || !cert.raw || leafPin(cert.raw) !== pin) {
          return Error('m3_tls_peer_mismatch');
        }
      },
    }, (response) => {
      // Never follow redirects. Any valid HTTP response proves only the peer/connection.
      response.resume();
      resolve();
    });
    probe.setTimeout(3000, () => probe.destroy());
    probe.once('error', () => reject(Error('m3_tls_peer_unverified')));
    probe.end();
  });
}
