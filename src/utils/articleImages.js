export function enhanceArticleImageHtml(html = '') {
  if (!html || typeof html !== 'string') return html;

  return html;
}

export function installArticleImageFallbacks(root) {
  if (!root) return () => {};

  const cleanups = [];
  root.querySelectorAll('img').forEach((image) => {
    const hideImage = () => {
      const container = image.closest('figure') || image.closest('.article-inline-image');
      if (container) container.style.display = 'none';
      else image.style.display = 'none';
    };

    const recoverOrHide = () => {
      const originalSrc = image.getAttribute('data-original-src');
      if (originalSrc) {
        image.removeAttribute('data-original-src');
        image.setAttribute('src', originalSrc);
        return;
      }
      hideImage();
    };

    const handleLoad = () => {
      if (image.naturalWidth <= 10) recoverOrHide();
    };

    image.addEventListener('error', recoverOrHide);
    image.addEventListener('load', handleLoad);
    cleanups.push(() => {
      image.removeEventListener('error', recoverOrHide);
      image.removeEventListener('load', handleLoad);
    });

    if (image.complete && image.naturalWidth <= 10) {
      recoverOrHide();
    }
  });

  return () => cleanups.forEach((cleanup) => cleanup());
}
