import { describe, expect, it } from 'vitest';
import { formatArticleContent } from './formatArticleContent';

describe('formatArticleContent', () => {
  it('keeps trailers private and lazy without forcing autoplay', () => {
    const html = formatArticleContent(
      '<iframe src="https://www.youtube.com/embed/demo" title="Trailer"></iframe>'
    );

    expect(html).toContain('youtube-nocookie.com/embed/demo');
    expect(html).toContain('loading="lazy"');
    expect(html).not.toContain('autoplay=');
  });

  it('removes unresolved trailer placeholders and invalid players', () => {
    const html = formatArticleContent(
      '<p>Story</p>[TRAILER]<iframe src="https://www.youtube.com/embed/undefined"></iframe>'
    );

    expect(html).toBe('<p>Story</p>');
  });

  it('repairs dangling quick-answer summaries from old generated posts', () => {
    const completeSentence = '\u300a\u732b\u4e0e\u9f99\u300b\u57fa\u7840\u653e\u9001\u60c5\u62a5\uff08\u901f\u89c8\u7248\uff09\u9996\u64ad\u65e5\u671f\u4e3a2025\u5e747\u67084\u65e5\uff0c\u603b\u96c6\u6570\u5c1a\u672a\u516c\u5e03\uff0c\u770b\u70b9\u805a\u7126\u4e00\u53ea\u732b\u4e0e\u4e00\u6761\u9f99\u5728\u5947\u5e7b\u4e16\u754c\u4e2d\u7ed3\u4e0b\u7f81\u7eca\u7684\u6545\u4e8b\u3002';
    const danglingSentence = '\u867d\u7136\u8be6\u7ec6\u5267\u60c5\u5c1a\u672a\u516c\u5f00\uff0c\u4f46\u4ece\u9884\u544a\u7247\u6765';

    const html = formatArticleContent(
      `<section class="seo-answer-block"><h2>\u5feb\u901f\u7ed3\u8bba</h2><p>${completeSentence}${danglingSentence}</p></section><p>Body stays.</p>`
    );

    expect(html).toContain(`<p>${completeSentence}</p>`);
    expect(html).not.toContain(danglingSentence);
    expect(html).toContain('<p>Body stays.</p>');
  });

  it('unwraps legacy nested image fragments from stored article HTML', () => {
    const html = formatArticleContent(
      '<p>Intro</p><figure><img src="<figure class="article-inline-image"><img src="/uploads/5-best-hard-sci-fi-anime-ever-made-extra1-5c2cb8d4.jpg" alt="Article img1" loading="lazy" decoding="async" /></figure>" alt="Cover collage"></figure><h2>1. Dr. Stone</h2>'
    );

    expect(html).toContain('<img src="/uploads/5-best-hard-sci-fi-anime-ever-made-extra1-5c2cb8d4.jpg" alt="Article img1" loading="lazy" decoding="async" />');
    expect(html).not.toContain('src="<figure');
    expect(html).not.toContain('" alt="Cover collage"');
    expect(html).toContain('<h2>1. Dr. Stone</h2>');
  });
});
