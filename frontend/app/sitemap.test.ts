import { describe, it, expect } from 'vitest';
import { readFileSync } from 'fs';
import path from 'path';
import sitemap from './sitemap';

describe('public page discovery', () => {
  it('lists the report card and the current age rankings linked from archives', () => {
    const paths = sitemap().map(({ url }) => new URL(url).pathname);
    expect(paths).toContain('/report-card');
    expect(paths).toContain('/rankings/age/u11');
    expect(paths).toContain('/rankings/age/u13');
    expect(new Set(paths).size).toBe(paths.length);
  });

  it('uses editorial dates for articles and omits unverified ranking dates', () => {
    const entries = sitemap();
    const entry = (path: string) => entries.find(({ url }) => new URL(url).pathname === path);
    expect(entry('/blog/what-is-powerscore-youth-soccer')?.lastModified).toBe('2026-12-05T00:00:00Z');
    expect(entry('/rankings/az/u13/male')).toBeDefined();
    expect(entry('/rankings/az/u13/male')?.lastModified).toBeUndefined();
  });

  it('lists /matchbalance in the sitemap', () => {
    const urls = sitemap().map((entry) => entry.url);

    expect(urls.some((url) => url.endsWith('/matchbalance'))).toBe(true);
  });

  it('lists /matchbalance under Core Content in the committed llms.txt', () => {
    // The CI drift gate cannot catch an omitted line: the generator and the
    // committed file would then agree with each other.
    const llms = readFileSync(path.join(__dirname, '..', 'public', 'llms.txt'), 'utf-8');
    const coreContent = llms.split('## Core Content')[1]?.split('\n## ')[0] ?? '';

    expect(coreContent).toMatch(/^- \[MatchBalance\]\(https?:\/\/[^)]+\/matchbalance\): /m);
  });
});
