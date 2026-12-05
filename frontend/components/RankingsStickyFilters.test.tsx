import { describe, expect, it } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import { RankingsStickyFilters } from './RankingsStickyFilters';

function barClasses(visible: boolean): string[] {
  const html = renderToStaticMarkup(
    <RankingsStickyFilters region="national" ageGroup="u13" gender="male" visible={visible} onChangeClick={() => {}} />
  );
  const container = document.createElement('div');
  container.innerHTML = html;
  return Array.from(container.querySelector('[data-testid="rankings-sticky-filters"]')!.classList);
}

describe('RankingsStickyFilters', () => {
  it('is invisible while hidden, not only moved up under the header', () => {
    expect(barClasses(false)).toEqual(expect.arrayContaining(['-translate-y-full', 'invisible']));
  });

  it('is visible while shown', () => {
    const classes = barClasses(true);

    expect(classes).toEqual(expect.arrayContaining(['translate-y-0', 'visible']));
    expect(classes).not.toContain('invisible');
  });

  it('animates the translate the slide sets, alongside the visibility switch', () => {
    expect(barClasses(false)).toContain('transition-[translate,visibility]');
  });
});
