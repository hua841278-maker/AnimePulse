const SENTENCE_END_PATTERN =
  /[\u3002\uff01\uff1f!?.][\u201d\u2019"')\]]*$/u;
const SENTENCE_BOUNDARY_PATTERN =
  /[\u3002\uff01\uff1f!?.][\u201d\u2019"')\]]*/gu;

function trimDanglingSentence(text = '', minLength = 50) {
  const normalized = text.trim();
  if (!normalized || SENTENCE_END_PATTERN.test(normalized)) {
    return text;
  }

  let boundaryEnd = -1;
  for (const match of normalized.matchAll(SENTENCE_BOUNDARY_PATTERN)) {
    const end = match.index + match[0].length;
    if (end >= minLength) {
      boundaryEnd = end;
    }
  }

  return boundaryEnd > 0 ? normalized.slice(0, boundaryEnd) : text;
}

function repairDanglingSeoAnswerBlock(html = '') {
  return html.replace(
    /(<section\b[^>]*class=["'][^"']*\bseo-answer-block\b[^"']*["'][^>]*>[\s\S]*?<p\b[^>]*>)([\s\S]*?)(<\/p>[\s\S]*?<\/section>)/i,
    (match, open, body, close) => {
      if (/<[a-z][\s\S]*>/i.test(body)) {
        return match;
      }
      return `${open}${trimDanglingSentence(body)}${close}`;
    }
  );
}

function repairNestedImageFragments(html = '') {
  return html.replace(
    /<figure>\s*<img\s+src=(["'])(<figure\b[\s\S]*?<\/figure>)\1\s+alt=(["'])[^"']*\3\s*>\s*<\/figure>/gi,
    '$2'
  );
}

export function formatArticleContent(content = '') {
  if (!content) return '';

  let cleanContent = content
    .replace(/<script type="application\/ld\+json">[\s\S]*?<\/script>/gi, '')
    .replace(
      /<iframe[^>]*src=["'](?:https?:\/\/(?:www\.)?youtube(?:-nocookie)?\.com\/embed\/)?(?:undefined|null|)["'][^>]*>[\s\S]*?<\/iframe>/gi,
      ''
    )
    .replace(/\[TRAILER\]/gi, '')
    .replace(/youtube\.com\/embed\//gi, 'youtube-nocookie.com/embed/');

  cleanContent = cleanContent.replace(
    /<iframe\b([^>]*\bsrc=["']https?:\/\/(?:www\.)?youtube-nocookie\.com\/embed\/[^"']+["'][^>]*)>/gi,
    (match, attrs) => (
      /\bloading\s*=/i.test(attrs)
        ? match
        : `<iframe${attrs} loading="lazy">`
    )
  );

  if (/<[a-z][\s\S]*>/i.test(cleanContent)) {
    return repairDanglingSeoAnswerBlock(repairNestedImageFragments(cleanContent)).trim();
  }

  return cleanContent
    .replace(/^## (.*$)/gm, '<h2>$1</h2>')
    .replace(/^### (.*$)/gm, '<h3>$1</h3>')
    .replace(/^- \*\*(.*?)\*\*(.*)$/gm, '<li><strong>$1</strong>$2</li>')
    .replace(/^\d\. \*\*(.*?)\*\*(.*)$/gm, '<li><strong>$1</strong>$2</li>')
    .replace(/\*\*(.*?)\*\*/g, '<strong>$1</strong>')
    .replace(/\n\n/g, '</p><p>')
    .replace(/^/g, '<p>')
    .replace(/$/g, '</p>')
    .trim();
}
