import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import React, { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';

const TEAM_PATH = '/teams/11111111-1111-1111-1111-111111111111';

const { mockSignIn, state } = vi.hoisted(() => ({
  mockSignIn: vi.fn(),
  state: { query: {} as Record<string, string> },
}));

vi.mock('@/lib/supabase/client', () => ({
  createClientSupabase: () => ({ auth: { signInWithPassword: mockSignIn } }),
}));
vi.mock('next/navigation', () => ({ useSearchParams: () => new URLSearchParams(state.query) }));

import LoginPage from '../page';

let root: Root | null = null;
let container: HTMLDivElement | null = null;
const assign = vi.fn();

beforeEach(() => {
  state.query = {};
  vi.stubGlobal('location', { ...window.location, assign });
});

afterEach(async () => {
  await act(async () => root?.unmount());
  container?.remove();
  root = null;
  container = null;
  mockSignIn.mockReset();
  assign.mockReset();
  vi.unstubAllGlobals();
});

async function renderPage() {
  container = document.createElement('div');
  document.body.appendChild(container);
  root = createRoot(container);
  await act(async () => root!.render(React.createElement(LoginPage)));
}

async function type(id: string, value: string) {
  const input = container!.querySelector(`#${id}`) as HTMLInputElement;
  const setValue = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!;
  await act(async () => {
    setValue.call(input, value);
    input.dispatchEvent(new Event('input', { bubbles: true }));
  });
}

async function signIn() {
  await renderPage();
  await type('email', 'parent@example.com');
  await type('password', 'abcdefgh');
  await act(async () => {
    container!.querySelector('form')!.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
  });
}

describe('LoginPage after sign-in', () => {
  it('opens the team in ?next= with a full page load', async () => {
    state.query = { next: TEAM_PATH };
    mockSignIn.mockResolvedValue({ error: null });

    await signIn();

    expect(assign).toHaveBeenCalledWith(TEAM_PATH);
  });

  it('opens a safe ?next= that is not a team page, such as the returning-subscriber link', async () => {
    state.query = { next: '/upgrade' };
    mockSignIn.mockResolvedValue({ error: null });

    await signIn();

    expect(assign).toHaveBeenCalledWith('/upgrade');
  });

  it('opens the rankings when no ?next= was given', async () => {
    mockSignIn.mockResolvedValue({ error: null });

    await signIn();

    expect(assign).toHaveBeenCalledWith('/rankings');
  });

  it.each(['javascript:alert(1)', '//evil.example', '/..//evil.example', 'https://evil.example/teams'])(
    'opens the rankings instead of an off-site ?next= of %s',
    async (next) => {
      state.query = { next };
      mockSignIn.mockResolvedValue({ error: null });

      await signIn();

      expect(assign).toHaveBeenCalledWith('/rankings');
    }
  );

  it('stays on the page and shows the error when sign-in fails', async () => {
    state.query = { next: TEAM_PATH };
    mockSignIn.mockResolvedValue({ error: new Error('Invalid login credentials') });

    await signIn();

    expect(assign).not.toHaveBeenCalled();
    expect(container!.querySelector('[data-testid="login-error"]')!.textContent).toContain('Invalid login credentials');
    expect(container!.querySelector<HTMLButtonElement>('[data-testid="login-submit"]')!.disabled).toBe(false);
  });
});
