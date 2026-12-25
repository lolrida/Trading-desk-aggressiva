// La cifratura: HKDF-SHA256 per ricavare le chiavi, AES-256-GCM per aprire e chiudere. Le stesse regole di desk/monitor/phone.py.

type Bytes = Uint8Array<ArrayBuffer>;
const utf = new TextEncoder();
export const unb64 = (s: string): Bytes => Uint8Array.from(atob(s.replaceAll('-', '+').replaceAll('_', '/')), c => c.charCodeAt(0));
const b64 = (b: ArrayBuffer | Bytes) => btoa(String.fromCharCode(...new Uint8Array(b)));
export const b64u = (b: ArrayBuffer | Bytes) => b64(b).replaceAll('+', '-').replaceAll('/', '_').replace(/=+$/, '');
export const random = (n: number): Bytes => crypto.getRandomValues(new Uint8Array(n));

export async function derive(raw: Bytes, what: string): Promise<Bytes> {
  const k = await crypto.subtle.importKey('raw', raw, 'HKDF', false, ['deriveBits']);
  return new Uint8Array(await crypto.subtle.deriveBits({ name: 'HKDF', hash: 'SHA-256', salt: new Uint8Array(0), info: utf.encode('trading-desk ' + what) }, k, 256));
}
export const opener = (raw: Bytes) => crypto.subtle.importKey('raw', raw, 'AES-GCM', false, ['decrypt']);
/** Il nome fa parte della cifratura: un documento non si può spacciare per un altro. */
export async function unbox(k: CryptoKey, name: string, s: string) {
  const b = unb64(s);
  return crypto.subtle.decrypt({ name: 'AES-GCM', iv: b.subarray(0, 12), additionalData: utf.encode(name) }, k, b.subarray(12));
}
export async function box(raw: Bytes, name: string, plain: Bytes) {
  const iv = random(12), k = await crypto.subtle.importKey('raw', raw, 'AES-GCM', false, ['encrypt']);
  const c = new Uint8Array(await crypto.subtle.encrypt({ name: 'AES-GCM', iv, additionalData: utf.encode(name) }, k, plain)), out = new Uint8Array(12 + c.length);
  out.set(iv); out.set(c, 12);
  return b64(out);
}
export const sha256 = async (s: string) => [...new Uint8Array(await crypto.subtle.digest('SHA-256', utf.encode(s)))].map(x => x.toString(16).padStart(2, '0')).join('');
export const gunzip = (b: ArrayBuffer) => new Response(new Blob([b]).stream().pipeThrough(new DecompressionStream('gzip'))).json();
