/**
 * 浏览器兼容工具：在公网 HTTP（非安全上下文）与 HTTPS 下均稳定可用。
 *
 * 注意：浏览器规范中 `crypto.randomUUID()` 与 `navigator.clipboard` 仅在
 * Secure Context（HTTPS / localhost）下可用，公网 IP 通过 HTTP 访问时会报
 * `crypto.randomUUID is not a function` 或剪贴板不可用。
 */

function bytesToUuidV4(bytes: Uint8Array): string {
  // 按 RFC 4122 设置 version=4 与 variant=10xx
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, '0'));
  return [
    hex.slice(0, 4).join(''),
    hex.slice(4, 6).join(''),
    hex.slice(6, 8).join(''),
    hex.slice(8, 10).join(''),
    hex.slice(10, 16).join(''),
  ].join('-');
}

export function generateRequestId(): string {
  const cryptoObj = typeof globalThis !== 'undefined' ? globalThis.crypto : undefined;
  if (cryptoObj && typeof cryptoObj.randomUUID === 'function') {
    return cryptoObj.randomUUID();
  }
  if (cryptoObj && typeof cryptoObj.getRandomValues === 'function') {
    const bytes = new Uint8Array(16);
    cryptoObj.getRandomValues(bytes);
    return bytesToUuidV4(bytes);
  }
  const bytes = new Uint8Array(16);
  const now = Date.now();
  for (let i = 0; i < 16; i += 1) {
    bytes[i] = Math.floor((Math.random() * 256 + (now >> ((i % 4) * 8))) % 256);
  }
  return bytesToUuidV4(bytes);
}

export async function copyTextToClipboard(text: string): Promise<boolean> {
  if (typeof navigator !== 'undefined' && navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {
      // 非安全上下文或权限受限时继续回退到 execCommand
    }
  }
  if (typeof document === 'undefined' || !document.body) {
    return false;
  }
  const textarea = document.createElement('textarea');
  textarea.value = text;
  textarea.setAttribute('readonly', 'true');
  textarea.style.position = 'fixed';
  textarea.style.top = '-9999px';
  textarea.style.left = '-9999px';
  textarea.style.opacity = '0';
  document.body.appendChild(textarea);
  textarea.focus();
  textarea.select();
  try {
    return typeof document.execCommand === 'function' ? document.execCommand('copy') : false;
  } catch {
    return false;
  } finally {
    document.body.removeChild(textarea);
  }
}
