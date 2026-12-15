import { describe, expect, it } from 'vitest';
import {
  enhanceArticleImageHtml,
  installArticleImageFallbacks,
} from './articleImages';

describe('article image fallbacks', () => {
  it('keeps the original upload URL instead of guessing an ungenerated WebP variant', () => {
    const html = enhanceArticleImageHtml(
      '<figure><img src="/uploads/minato-extra1.jpg" alt="插图"></figure>'
    );

    expect(html).toContain('src="/uploads/minato-extra1.jpg"');
    expect(html).not.toContain('.jpg.webp');
    expect(html).not.toContain('data-original-src=');
  });

  it('restores the original image when the WebP request already failed', () => {
    document.body.innerHTML = [
      '<div class="post-content">',
      '<figure><img src="/uploads/minato-extra1.jpg.webp"',
      ' data-original-src="/uploads/minato-extra1.jpg" alt="插图"></figure>',
      '</div>',
    ].join('');

    const image = document.querySelector('.post-content img');
    Object.defineProperty(image, 'complete', { configurable: true, value: true });
    Object.defineProperty(image, 'naturalWidth', { configurable: true, value: 0 });

    installArticleImageFallbacks(document.querySelector('.post-content'));

    expect(image.getAttribute('src')).toBe('/uploads/minato-extra1.jpg');
    expect(image.hasAttribute('data-original-src')).toBe(false);
    expect(image.closest('figure').style.display).not.toBe('none');
  });
});
