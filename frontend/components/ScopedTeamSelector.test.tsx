import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import React, { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';

import { ScopedTeamSelector } from './ScopedTeamSelector';

const REBELS = {
  team_id_master: 'team-rebels',
  team_name: 'Rebels SC 2014',
  club_name: 'Rebels SC',
  age_group: 'u13',
  gender: 'Female',
  state_code: 'AZ',
  state: 'AZ',
};
const REBELS_BLUE = { ...REBELS, team_id_master: 'team-rebels-blue', team_name: 'Rebels SC 2014 Blue' };

const mockFetch = vi.fn();

let root: Root | null = null;
let container: HTMLDivElement | null = null;

function respondWith(match: string) {
  mockFetch.mockResolvedValue({ ok: true, json: async () => ({ teams: [REBELS, REBELS_BLUE], match }) });
}

async function mount() {
  await act(async () => {
    root!.render(
      React.createElement(ScopedTeamSelector, {
        ageGroup: 'u13',
        gender: 'Female',
        stateCode: 'az',
        value: null,
        onChange: vi.fn(),
      })
    );
  });
  return container!.querySelector('input') as HTMLInputElement;
}

const setValue = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value')!.set!;

/** Types each value in its own act(), as separate keystrokes, without waiting for the searches. */
async function type(input: HTMLInputElement, ...values: string[]) {
  for (const value of values) {
    await act(async () => {
      setValue.call(input, value);
      input.dispatchEvent(new Event('input', { bubbles: true }));
    });
  }
}

async function settle() {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 0));
  });
}

/** Records every node the box adds, so a state that lasts one render is seen, not just the last one. */
function watch() {
  const added: Element[] = [];
  const keep = (records: MutationRecord[]) => {
    for (const r of records) r.addedNodes.forEach((node) => node instanceof Element && added.push(node));
  };
  const observer = new MutationObserver(keep);
  observer.observe(container!, { childList: true, subtree: true });
  return () => {
    keep(observer.takeRecords());
    observer.disconnect();
    return added;
  };
}

const neverAnswers = () => new Promise(() => {});
const abortable = (_url: string, init: { signal: AbortSignal }) =>
  new Promise((_resolve, reject) => {
    init.signal.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')));
  });
const texts = (nodes: Element[]) => nodes.map((n) => n.textContent ?? '');

async function renderAndType(query: string) {
  const input = await mount();
  await type(input, query);
  await settle();
  return input;
}

beforeEach(() => {
  vi.stubGlobal('fetch', mockFetch);
  container = document.createElement('div');
  document.body.appendChild(container);
  root = createRoot(container);
});

afterEach(async () => {
  await act(async () => root?.unmount());
  container?.remove();
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

describe('ScopedTeamSelector search', () => {
  it.each([
    ['exact', false],
    ['similar', true],
    ['relaxed', true],
  ])('labels %s results as close matches: %s', async (match, labelled) => {
    respondWith(match);

    await renderAndType('rebles');

    expect(container!.textContent).toContain('Rebels SC 2014');
    expect(container!.textContent?.includes('Showing close matches')).toBe(labelled);
  });

  it('scrolls the row the arrow keys highlight into view', async () => {
    const scrolled: Element[] = [];
    const original = HTMLElement.prototype.scrollIntoView;
    HTMLElement.prototype.scrollIntoView = function (this: HTMLElement) {
      scrolled.push(this);
    };
    try {
      respondWith('similar');
      const input = await renderAndType('rebles');

      await act(async () => {
        input.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }));
      });

      expect(scrolled.at(-1)?.tagName).toBe('BUTTON');
      expect(scrolled.at(-1)?.textContent).toContain('Rebels SC 2014 Blue');
    } finally {
      HTMLElement.prototype.scrollIntoView = original;
    }
  });

  // Focus stays in the box while the arrows move, so a screen reader learns the highlighted team
  // only through aria-activedescendant naming that option.
  it('points the search box at the listbox and at the option the arrow keys highlight', async () => {
    respondWith('exact');
    const input = await renderAndType('rebels');

    await act(async () => {
      input.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowDown', bubbles: true }));
    });

    const options = Array.from(container!.querySelectorAll('[role="option"]'));
    expect(options.map((option) => option.getAttribute('aria-selected'))).toEqual(['false', 'true']);
    expect(input.getAttribute('aria-expanded')).toBe('true');
    expect(input.getAttribute('aria-controls')).toBe(container!.querySelector('[role="listbox"]')!.id);
    expect(input.getAttribute('aria-activedescendant')).toBe(options[1].id);
  });

  // Each keystroke's search cancels the one before; fetch rejects a cancelled request with AbortError.
  it('keeps showing the loading message while a newer search runs after an older one is cancelled', async () => {
    mockFetch.mockImplementation(
      (_url: string, init: { signal: AbortSignal }) =>
        new Promise((_resolve, reject) => {
          init.signal.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')));
        })
    );
    const input = await renderAndType('rebels');
    const setValue = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value')!.set!;
    await act(async () => {
      setValue.call(input, 'rebels sc');
      input.dispatchEvent(new Event('input', { bubbles: true }));
    });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
    });

    expect(mockFetch).toHaveBeenCalledTimes(2);
    expect(container!.textContent).toContain('Searching your group...');
    expect(container!.textContent).not.toContain('No teams matching');
  });

  // The search starts in an effect, after the render that first sees two letters; that render must not
  // read the empty results as "no match".
  it('never shows "No teams matching" before the first search has answered', async () => {
    mockFetch.mockImplementation(neverAnswers);
    const input = await mount();
    const seen = watch();
    await type(input, 'r', 're');
    await settle();

    expect(mockFetch).toHaveBeenCalledTimes(1);
    expect(container!.textContent).toContain('Searching your group...');
    expect(texts(seen()).filter((t) => t.includes('No teams matching'))).toEqual([]);
  });

  // Dropping below two letters clears the results; typing the same two letters again searches again.
  it('shows the loading message, not "No teams matching", when the same query is typed again', async () => {
    respondWith('exact');
    const input = await renderAndType('re');
    expect(container!.textContent).toContain('Rebels SC 2014');

    mockFetch.mockImplementation(neverAnswers);
    const seen = watch();
    await type(input, 'r', 're');
    await settle();

    expect(mockFetch).toHaveBeenCalledTimes(2);
    expect(container!.textContent).toContain('Searching your group...');
    expect(texts(seen()).filter((t) => t.includes('No teams matching'))).toEqual([]);
  });

  // A failed search answers its query; searching that query again must show loading, not the old failure.
  it('shows the loading message while a failed query is searched again', async () => {
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => {});
    mockFetch.mockResolvedValue({ ok: false, status: 500, json: async () => ({}) });
    const input = await renderAndType('re');
    expect(container!.textContent).toContain('No teams matching "re" in this group.');

    mockFetch.mockImplementation(abortable);
    await type(input, 'reb');
    await settle();
    await type(input, 're');
    await settle();

    expect(container!.textContent).toContain('Searching your group...');
    expect(container!.textContent).not.toContain('No teams matching');
    consoleError.mockRestore();
  });

  // A cancelled search must not answer the query that replaced it, even when the two read the same once trimmed.
  it('keeps loading when a search is cancelled by the same query with a trailing space', async () => {
    mockFetch.mockImplementation(abortable);
    const input = await mount();
    await type(input, 're');
    await settle();
    await type(input, 're ');
    await settle();

    expect(mockFetch).toHaveBeenCalledTimes(2);
    expect(container!.textContent).toContain('Searching your group...');
    expect(container!.textContent).not.toContain('No teams matching');
  });

  // One letter padded with a space is still one letter: no search is sent, so none can be shown as running.
  it('opens no results panel for one letter padded with a space', async () => {
    mockFetch.mockImplementation(neverAnswers);
    const input = await mount();
    await type(input, 'r ');
    await settle();

    expect(mockFetch).not.toHaveBeenCalled();
    expect(container!.textContent).not.toContain('Searching your group...');
  });

  it('stops loading when the search fails', async () => {
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => {});
    mockFetch.mockResolvedValue({ ok: false, status: 500, json: async () => ({}) });

    await renderAndType('rebels');

    expect(container!.textContent).not.toContain('Searching your group...');
    expect(container!.textContent).toContain('No teams matching "rebels" in this group.');
    consoleError.mockRestore();
  });

  // The previous search's rows are still held while the next one loads, but the listbox is not drawn.
  it('reports the list closed while the next search loads, so the box never points at a missing list', async () => {
    respondWith('exact');
    const input = await renderAndType('rebels');
    expect(input.getAttribute('aria-expanded')).toBe('true');

    mockFetch.mockReturnValue(new Promise(() => {}));
    const setValue = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value')!.set!;
    await act(async () => {
      setValue.call(input, 'rebels sc');
      input.dispatchEvent(new Event('input', { bubbles: true }));
    });

    expect(container!.textContent).toContain('Searching your group...');
    expect(container!.querySelector('[role="listbox"]')).toBeNull();
    expect(input.getAttribute('aria-expanded')).toBe('false');
    expect(input.hasAttribute('aria-activedescendant')).toBe(false);
  });
});
