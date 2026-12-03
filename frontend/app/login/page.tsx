'use client';

import { Suspense, useState, useMemo } from 'react';
import { useSearchParams } from 'next/navigation';
import Link from 'next/link';
import { createClientSupabase } from '@/lib/supabase/client';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { CardContent, CardDescription, CardFooter, CardHeader, CardTitle } from '@/components/ui/card';
import { AuthCardShell, AUTH_SHELL_MIN_HEIGHT } from '@/components/auth/AuthCardShell';
import { Loader2, Mail, Lock, CheckCircle2 } from 'lucide-react';
import { safeNextPath } from '@/lib/auth/emailTokens';

export default function LoginPage() {
  return (
    // Holds the page's height while search params resolve, so the footer does not jump.
    <Suspense fallback={<div className={AUTH_SHELL_MIN_HEIGHT} aria-hidden />}>
      <LoginForm />
    </Suspense>
  );
}

function LoginForm() {
  const searchParams = useSearchParams();
  const supabase = useMemo(() => createClientSupabase(), []);
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(searchParams.get('error'));

  // Success message from auth callback (e.g., email confirmed)
  const successMessage = searchParams.get('message');

  const handleEmailLogin = async (e: React.FormEvent) => {
    e.preventDefault();
    setIsLoading(true);
    setError(null);

    try {
      const { error: signInError } = await supabase.auth.signInWithPassword({
        email: email.trim().toLowerCase(),
        password,
      });

      if (signInError) {
        throw signInError;
      }

      // Honor a same-origin ?next= target (e.g. the returning-subscriber
      // email links to /login?next=/upgrade). Default to /rankings, which is
      // accessible to all tiers — avoids the confusing redirect chain for
      // free users: login -> /watchlist -> middleware redirect -> /upgrade
      const nextPath = safeNextPath(searchParams.get('next'));
      // A full load, not router.push: the client router can keep the paywall
      // redirects it fetched for team links while signed out, and send a
      // member who taps those links after signing in back to /upgrade.
      window.location.assign(nextPath);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Login failed. Please try again.');
    } finally {
      setIsLoading(false);
    }
  };

  return (
    <AuthCardShell data-testid="login-card">
      <CardHeader className="space-y-1 text-center">
        <CardTitle className="text-2xl font-bold tracking-tight">Welcome back</CardTitle>
        <CardDescription>Sign in to your PitchRank account to access your watchlist</CardDescription>
      </CardHeader>
      <form onSubmit={handleEmailLogin}>
        <CardContent className="space-y-4">
          {successMessage && (
            <div
              data-testid="login-success"
              className="flex items-center gap-2 rounded-md bg-green-500/10 p-3 text-sm text-green-700 dark:text-green-400"
            >
              <CheckCircle2 className="h-4 w-4 shrink-0" />
              {successMessage}
            </div>
          )}
          {error && (
            <div data-testid="login-error" className="rounded-md bg-destructive/10 p-3 text-sm text-destructive">
              {error}
              <div className="mt-2">
                <Link
                  href="/forgot-password"
                  className="text-sm font-medium text-primary underline-offset-4 hover:underline"
                >
                  Set or reset your password →
                </Link>
              </div>
            </div>
          )}

          <div className="space-y-2">
            <Label htmlFor="email">Email</Label>
            <div className="relative">
              <Mail className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
              <Input
                id="email"
                type="email"
                placeholder="you@example.com"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                className="pl-10"
                required
                autoComplete="email"
              />
            </div>
          </div>

          <div className="space-y-2">
            <Label htmlFor="password">Password</Label>
            <div className="relative">
              <Lock className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted-foreground" />
              <Input
                id="password"
                type="password"
                placeholder="Your password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                className="pl-10"
                required
                autoComplete="current-password"
              />
            </div>
          </div>
          <div className="flex justify-end">
            <Link
              href="/forgot-password"
              className="inline-flex min-h-11 items-center text-sm font-medium text-primary underline-offset-4 hover:underline"
            >
              Forgot password?
            </Link>
          </div>
        </CardContent>
        <CardFooter className="flex flex-col gap-4">
          <Button data-testid="login-submit" type="submit" className="w-full" disabled={isLoading}>
            {isLoading ? (
              <>
                <Loader2 className="mr-2 h-4 w-4 animate-spin" />
                Signing in...
              </>
            ) : (
              'Sign in'
            )}
          </Button>

          <p className="text-center text-sm text-muted-foreground">
            Don&apos;t have an account?{' '}
            <Link href="/signup" className="font-medium text-primary underline-offset-4 hover:underline">
              Sign up
            </Link>
          </p>
        </CardFooter>
      </form>
    </AuthCardShell>
  );
}
