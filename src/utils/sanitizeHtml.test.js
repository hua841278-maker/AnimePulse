import { describe, expect, it } from 'vitest';
import { escapeHtml, sanitizeArticleHtml } from './sanitizeHtml';

describe('sanitizeArticleHtml', () => {
  it('removes executable markup and unsafe urls while keeping article tags', () => {
    const dirty = `
      <p onclick="steal()">Hello <strong>reader</strong></p>
      <script>alert('xss')</script>
      <img src="javascript:alert(1)" onerror="steal()" alt="cover">
      <a href="javascript:alert(2)">bad link</a>
      <iframe src="https://www.youtube.com/embed/demo" onload="steal()"></iframe>
    `;

    const clean = sanitizeArticleHtml(dirty);

    expect(clean).toContain('<p>Hello <strong>reader</strong></p>');
    expect(clean).toContain('<iframe src="https://www.youtube.com/embed/demo"></iframe>');
    expect(clean).not.toContain('<script');
    expect(clean).not.toContain('onclick');
    expect(clean).not.toContain('onerror');
    expect(clean).not.toContain('javascript:');
  });

  it('removes an untrusted iframe instead of leaving a blank player', () => {
    const clean = sanitizeArticleHtml(`
      <p>Before</p>
      <iframe src="https://attacker.example/embed/video"></iframe>
      <p>After</p>
    `);

    expect(clean).toContain('<p>Before</p>');
    expect(clean).toContain('<p>After</p>');
    expect(clean).not.toContain('<iframe');
  });
});

describe('escapeHtml', () => {
  it('escapes values inserted into generated html strings', () => {
    expect(escapeHtml('"><img src=x onerror=alert(1)>')).toBe('&quot;&gt;&lt;img src=x onerror=alert(1)&gt;');
  });
});
