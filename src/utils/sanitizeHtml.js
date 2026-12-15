const ALLOWED_TAGS = new Set([
  'a', 'blockquote', 'br', 'code', 'div', 'em', 'figcaption', 'figure',
  'h2', 'h3', 'h4', 'hr', 'iframe', 'img', 'li', 'nav', 'ol', 'p', 'pre',
  'span', 'strong', 'table', 'tbody', 'td', 'th', 'thead', 'tr', 'ul'
]);

const ALLOWED_ATTRS = {
  a: new Set(['href', 'title', 'target', 'rel']),
  img: new Set(['src', 'alt', 'title', 'loading', 'width', 'height', 'data-original-src']),
  iframe: new Set(['src', 'title', 'allow', 'allowfullscreen', 'loading', 'width', 'height']),
  '*': new Set(['class', 'id'])
};

const SAFE_URL_PROTOCOLS = new Set(['http:', 'https:', 'mailto:']);
const SAFE_IFRAME_HOSTS = new Set([
  'www.youtube.com',
  'youtube.com',
  'www.youtube-nocookie.com',
  'youtube-nocookie.com'
]);

export function escapeHtml(value = '') {
  return String(value)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function getBaseOrigin() {
  if (typeof window !== 'undefined' && window.location?.origin) return window.location.origin;
  return 'https://example.com';
}

function isSafeUrl(value, { iframe = false } = {}) {
  if (!value) return false;
  const trimmed = value.trim();
  if (trimmed.startsWith('/') && !trimmed.startsWith('//')) return true;
  if (trimmed.startsWith('#')) return true;

  try {
    const url = new URL(trimmed, getBaseOrigin());
    if (!SAFE_URL_PROTOCOLS.has(url.protocol)) return false;
    if (iframe && !SAFE_IFRAME_HOSTS.has(url.hostname.toLowerCase())) return false;
    return true;
  } catch {
    return false;
  }
}

function sanitizeElement(element) {
  const tag = element.tagName.toLowerCase();

  if (!ALLOWED_TAGS.has(tag)) {
    if (['script', 'style', 'template', 'object', 'embed', 'link', 'meta'].includes(tag)) {
      element.remove();
      return;
    }

    const parent = element.parentNode;
    while (element.firstChild) parent.insertBefore(element.firstChild, element);
    element.remove();
    return;
  }

  if (tag === 'iframe' && !isSafeUrl(element.getAttribute('src'), { iframe: true })) {
    element.remove();
    return;
  }

  const allowedAttrs = new Set([
    ...(ALLOWED_ATTRS['*'] || []),
    ...(ALLOWED_ATTRS[tag] || [])
  ]);

  for (const attr of Array.from(element.attributes)) {
    const name = attr.name.toLowerCase();
    const value = attr.value;

    if (name.startsWith('on') || !allowedAttrs.has(name)) {
      element.removeAttribute(attr.name);
      continue;
    }

    if ((name === 'href' || name === 'src') && !isSafeUrl(value, { iframe: tag === 'iframe' })) {
      element.removeAttribute(attr.name);
    }
  }

  if (tag === 'a') {
    element.setAttribute('rel', 'noopener noreferrer');
  }

  for (const child of Array.from(element.children)) {
    sanitizeElement(child);
  }
}

export function sanitizeArticleHtml(html = '') {
  if (!html || typeof DOMParser === 'undefined') return '';

  const document = new DOMParser().parseFromString(`<body>${html}</body>`, 'text/html');
  for (const child of Array.from(document.body.children)) {
    sanitizeElement(child);
  }
  return document.body.innerHTML;
}
