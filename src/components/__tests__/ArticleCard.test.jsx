import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { BrowserRouter } from 'react-router-dom';
import { afterEach, describe, it, expect, vi } from 'vitest';
import ArticleCard from '../ArticleCard';

// Since ArticleCard uses LanguageContext, we should mock it or wrap it in a provider.
// We'll mock the useLang hook.
vi.mock('../../context/LanguageContext', () => ({
  useLang: () => ({
    t: { 
      readMore: 'Read More',
      card: { minRead: 'min read' }
    },
    lang: 'zh'
  })
}));

afterEach(() => {
  vi.unstubAllGlobals();
  sessionStorage.clear();
});

describe('ArticleCard Component', () => {
  const mockArticle = {
    slug: 'test-article',
    title: 'Test Article Title',
    excerpt: 'This is a test excerpt.',
    date: '2026-05-23',
    coverImage: 'https://example.com/image.jpg',
    category: 'News'
  };

  it('renders article information correctly', () => {
    render(
      <BrowserRouter>
        <ArticleCard article={mockArticle} />
      </BrowserRouter>
    );

    // Check title
    expect(screen.getByText('Test Article Title')).toBeInTheDocument();
    
    // Check excerpt
    expect(screen.getByText('This is a test excerpt.')).toBeInTheDocument();
    
    // Check category
    expect(screen.getByText('News')).toBeInTheDocument();
    
    // Check if the link is correct
    const links = screen.getAllByRole('link');
    expect(links[0]).toHaveAttribute('href', '/zh/post/test-article');
    
    // Check image
    const img = screen.getByAltText('Test Article Title');
    expect(img).toHaveAttribute('src', 'https://example.com/image.jpg');
  });

  it('uses a deterministic placeholder image if coverImage is not provided', () => {
    const articleWithoutImage = { ...mockArticle, coverImage: null };
    render(
      <BrowserRouter>
        <ArticleCard article={articleWithoutImage} />
      </BrowserRouter>
    );

    const img = screen.getByAltText('Test Article Title');
    expect(img).toHaveAttribute('src', '/placeholders/1.png');
  });

  it('uses local upload images directly unless a real optimized variant is provided', () => {
    const localImageArticle = { ...mockArticle, coverImage: '/uploads/test-cover.png' };
    render(
      <BrowserRouter>
        <ArticleCard article={localImageArticle} />
      </BrowserRouter>
    );

    const img = screen.getByAltText('Test Article Title');
    expect(img).toHaveAttribute('src', '/uploads/test-cover.png');
  });

  it('falls back to the deterministic placeholder if the cover image fails to load', () => {
    render(
      <BrowserRouter>
        <ArticleCard article={mockArticle} />
      </BrowserRouter>
    );

    const img = screen.getByAltText('Test Article Title');
    fireEvent.error(img);

    expect(img).toHaveAttribute('src', '/placeholders/1.png');
  });

  it('prefetches the article detail when the card is likely to be opened', async () => {
    vi.stubGlobal('fetch', vi.fn(() => Promise.resolve({
      ok: true,
      json: () => Promise.resolve({
        success: true,
        article: { ...mockArticle, title: 'Prefetched Test Article' },
      }),
    })));

    render(
      <BrowserRouter>
        <ArticleCard article={mockArticle} />
      </BrowserRouter>
    );

    fireEvent.mouseEnter(screen.getAllByRole('link')[0]);

    await waitFor(() => {
      expect(fetch).toHaveBeenCalledWith(expect.stringContaining('/api/articles/test-article'));
    });
  });
});
