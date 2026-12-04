import { vi } from 'vitest';

const LOOKBEHIND_GROUP = /\(\?<[=!]/;

/**
 * Stubs the global `RegExp` as Safari before 16.4 builds one: a pattern holding a lookbehind throws, whether called
 * with `new` or without (React's own code calls it without). Undo with `vi.unstubAllGlobals()`.
 */
export function stubRegExpWithoutLookbehind(): void {
  const RealRegExp = RegExp;
  const refuseLookbehind = (source: unknown) => {
    const text = source instanceof RealRegExp ? source.source : String(source);
    if (LOOKBEHIND_GROUP.test(text)) throw new SyntaxError('Invalid regular expression: invalid group specifier name');
  };
  vi.stubGlobal(
    'RegExp',
    new Proxy(RealRegExp, {
      construct(target, args, newTarget) {
        refuseLookbehind(args[0]);
        return Reflect.construct(target, args, newTarget);
      },
      apply(target, thisArg, args) {
        refuseLookbehind(args[0]);
        return Reflect.apply(target, thisArg, args);
      },
    })
  );
}
