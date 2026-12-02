'use client';

import { useState, useEffect, useRef, Suspense } from 'react';
import Link from 'next/link';
import { useSearchParams } from 'next/navigation';
import { Check, Zap, Crown, Shield, TrendingUp, Star, Pencil, BarChart3, Eye, ArrowRight } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardFooter, CardHeader, CardTitle } from '@/components/ui/card';
import { Badge } from '@/components/ui/badge';
import { Skeleton } from '@/components/ui/skeleton';
import { safeTeamPath } from '@/lib/auth/emailTokens';
import { hasPremiumPlan } from '@/lib/plan';
import { startCheckout } from '@/lib/stripe/client';
import { useUser } from '@/hooks/useUser';
import { useLivePromotion } from '@/hooks/useLivePromotion';
import { attributionFromParams, mergeAttribution, readAttribution, sanitizeAttribution } from '@/lib/attribution';
import { formatCountdown, isInSaleAudience } from '@/lib/promotions';
import { trackUpgradePageViewed, trackPlanSelected, trackCheckoutInitiated, trackPromotionEvent } from '@/lib/events';
import { api } from '@/lib/api';
import { cn, formatCountShort } from '@/lib/utils';
import { FALLBACK_STATS } from '@/lib/stats';
import { formatGender } from '@/lib/constants';

// Price IDs from Stripe Dashboard (configured via environment variables)
const PRICE_IDS = {
  MONTHLY: process.env.NEXT_PUBLIC_STRIPE_PRICE_MONTHLY || '',
  YEARLY: process.env.NEXT_PUBLIC_STRIPE_PRICE_YEARLY || '',
};

const FEATURES = [
  {
    icon: TrendingUp,
    title: 'Full Rankings Access',
    text: "See every team's PowerScore, national & state rank across all age groups",
  },
  { icon: Star, title: 'Team Comparisons', text: 'Head-to-head comparison tool with win probability predictions' },
  { icon: BarChart3, title: 'AI Insights', text: 'Season Truth, consistency scores, and team persona analysis' },
  { icon: Eye, title: 'Watchlist', text: 'Track your favorite teams with real-time rank change alerts' },
  { icon: Pencil, title: 'Edit Access', text: 'Merge duplicate teams and find missing game history' },
];

function FeatureList() {
  return (
    <ul className="space-y-3">
      {FEATURES.map((feature, index) => (
        <li key={index} className="flex items-start gap-3">
          <div className="flex-shrink-0 w-5 h-5 rounded-full bg-primary/10 flex items-center justify-center mt-0.5">
            <Check className="w-3 h-3 text-primary" />
          </div>
          <div>
            <span className="text-sm font-medium">{feature.title}</span>
            <p className="text-xs text-muted-foreground">{feature.text}</p>
          </div>
        </li>
      ))}
    </ul>
  );
}

function Processing() {
  return (
    <span className="flex items-center gap-2">
      <span className="animate-spin">&#9696;</span>
      Processing...
    </span>
  );
}

/**
 * The attribution a sale checkout sends to Stripe: the URL's values, then the session's stored ones,
 * and the page's own source when neither recorded one. The sale's `offer_view` and `checkout_started`
 * events take their `source` from it too, each resolved when it fires. A banner claim on /upgrade
 * after the view rewrites the stored source, so the checkout is credited to the banner unless this
 * page's URL names its own source, which wins.
 */
function saleAttribution(searchParams: URLSearchParams, pageSource: string) {
  return sanitizeAttribution({
    source: pageSource,
    ...mergeAttribution(attributionFromParams(searchParams), readAttribution()),
  });
}

const MEMBER_FORWARD_KEY = 'pitchrank_member_forward';
const MEMBER_FORWARD_WINDOW_MS = 60_000;

/**
 * Opens the team a signed-in member tapped, with a full load so the server checks their plan.
 * Not back to the team it last forwarded to within the past minute: when middleware cannot
 * confirm a session the browser still holds (Supabase Auth timing out, say), it sends the member
 * straight back here, and forwarding again would bounce between the two pages for as long as
 * that lasts.
 */
function forwardMemberOnce(teamPath: string) {
  try {
    const last = JSON.parse(window.sessionStorage.getItem(MEMBER_FORWARD_KEY) ?? 'null');
    if (last?.path === teamPath && Date.now() - last.at < MEMBER_FORWARD_WINDOW_MS) return;
    window.sessionStorage.setItem(MEMBER_FORWARD_KEY, JSON.stringify({ path: teamPath, at: Date.now() }));
  } catch {
    return;
  }
  window.location.replace(teamPath);
}

export default function UpgradePage() {
  return (
    // Holds the page's height while search params resolve, so the footer does not jump.
    <Suspense fallback={<div className="min-h-screen" aria-hidden />}>
      <UpgradePageContent />
    </Suspense>
  );
}

function UpgradePageContent() {
  // `error` below is the checkout's; the profile's goes to the sale audience check only.
  const { user, profile, isLoading: userLoading, error: profileError } = useUser();
  const searchParams = useSearchParams();
  const { promotion, state: promotionState, isLive, preview, remainingMs } = useLivePromotion({ profile });
  const sale =
    isLive && promotion && isInSaleAudience({ user, profile, isLoading: userLoading, error: profileError, preview })
      ? promotion
      : null;
  const campaign = searchParams.get('campaign');
  const saleEndedNotice =
    promotion && promotionState === 'ended' && campaign === promotion.campaign ? promotion.copy.endedNotice : null;
  const [loadingPlan, setLoadingPlan] = useState<'monthly' | 'yearly' | 'promotion' | null>(null);
  const [error, setError] = useState<string | null>(null);
  const errorBanner = useRef<HTMLDivElement>(null);
  const [selectedPlan, setSelectedPlan] = useState<'monthly' | 'yearly'>('yearly');
  // Set only by the plan buttons: a tap on a card must not move that card out from under the finger.
  const [yearlyFirstOnPhones, setYearlyFirstOnPhones] = useState(true);
  const [teamsRanked, setTeamsRanked] = useState(formatCountShort(FALLBACK_STATS.totalTeams));
  const [gamesAnalyzed, setGamesAnalyzed] = useState(formatCountShort(FALLBACK_STATS.totalGames));

  // Live counts, same source as the homepage counter.
  useEffect(() => {
    api
      .getDbStats()
      .then(({ totalTeams, totalGames }) => {
        if (totalTeams) setTeamsRanked(formatCountShort(totalTeams));
        if (totalGames) setGamesAnalyzed(formatCountShort(totalGames));
      })
      .catch(() => {});
  }, []);

  const socialProofStats = [
    { value: gamesAnalyzed, label: 'Games Analyzed' },
    { value: teamsRanked, label: 'Teams Ranked' },
    { value: '50', label: 'States Covered' },
  ];

  const source = searchParams.get('next') || searchParams.get('source') || 'direct';
  const pageViewTracked = useRef(false);

  // The team the parent tapped, named so the paywall does not look like a wrong link.
  const tappedTeamPath = safeTeamPath(searchParams.get('next'));
  const tappedTeamId = tappedTeamPath?.slice('/teams/'.length) ?? null;
  // Keyed by id, so a banner loaded for one team is never shown for another destination.
  const [loadedTeam, setLoadedTeam] = useState<{
    id: string;
    team: Awaited<ReturnType<typeof api.getPaywallTeamPreview>>;
  } | null>(null);
  const tappedTeam = loadedTeam && loadedTeam.id === tappedTeamId ? loadedTeam.team : null;
  const tappedTeamLoading = tappedTeamId !== null && loadedTeam?.id !== tappedTeamId;
  useEffect(() => {
    if (!tappedTeamId) return;
    let cancelled = false;
    api
      .getPaywallTeamPreview(tappedTeamId)
      .then((team) => {
        if (!cancelled) setLoadedTeam({ id: tappedTeamId, team });
      })
      .catch(() => {
        if (!cancelled) setLoadedTeam({ id: tappedTeamId, team: null });
      });
    return () => {
      cancelled = true;
    };
  }, [tappedTeamId]);

  // An admin previewing a sale stays, to see the sale line in the tapped-team banner.
  useEffect(() => {
    if (tappedTeamPath && hasPremiumPlan(profile?.plan) && !preview) forwardMemberOnce(tappedTeamPath);
  }, [profile, tappedTeamPath, preview]);

  // Track page view once per mount, regardless of param changes
  useEffect(() => {
    if (pageViewTracked.current) return;
    pageViewTracked.current = true;
    trackUpgradePageViewed({ source });
  }, [source]);

  const offerViewTracked = useRef(false);
  useEffect(() => {
    if (!sale || offerViewTracked.current) return;
    offerViewTracked.current = true;
    trackPromotionEvent(sale, 'offer_view', {
      source: saleAttribution(searchParams, source).source,
      price: sale.display.amountCents / 100,
    });
  }, [sale, source, searchParams]);

  // The banner sits above the plan cards, so a failure from a button further down would otherwise show nothing.
  useEffect(() => {
    errorBanner.current?.scrollIntoView({ block: 'center' });
  }, [error]);

  const handleUpgrade = async (plan: 'monthly' | 'yearly' | 'promotion') => {
    const price = { monthly: 6.99, yearly: 69.99, promotion: sale ? sale.display.amountCents / 100 : null }[plan];
    // Wait for auth state to resolve (user or null); the sale card's price is null once the sale has gone.
    if (userLoading || price === null) return;

    // A sale is the yearly price with a first-year discount, so the funnel counts it as yearly.
    const trackedPlan = plan === 'monthly' ? 'monthly' : 'yearly';
    trackPlanSelected({
      plan: trackedPlan,
      price,
      source,
    });

    setLoadingPlan(plan);
    setError(null);

    try {
      const priceId = plan === 'monthly' ? PRICE_IDS.MONTHLY : PRICE_IDS.YEARLY;
      if (!priceId) {
        console.error('[UpgradePage] Missing Stripe price ID for plan:', plan, {
          monthly: !!PRICE_IDS.MONTHLY,
          yearly: !!PRICE_IDS.YEARLY,
        });
        throw new Error('Pricing is not configured. Please contact support.');
      }
      trackCheckoutInitiated({ plan: trackedPlan, price });
      if (plan === 'promotion' && sale) {
        // Resolved once, so the browser event and the purchase Stripe records name the same source.
        const attribution = saleAttribution(searchParams, source);
        trackPromotionEvent(sale, 'checkout_started', { source: attribution.source, price });
        await startCheckout(priceId, tappedTeamPath, { promotion: sale.id, attribution });
      } else {
        await startCheckout(priceId, tappedTeamPath);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Something went wrong');
      setLoadingPlan(null);
    }
  };

  return (
    <div className="min-h-screen bg-gradient-to-b from-background to-muted/30">
      <div className="container mx-auto px-4 py-12 md:py-16">
        {/* Rendered before the session resolves, so the link appearing does not push the page down. */}
        <p className="text-right text-sm mb-4 min-h-5">
          {!userLoading && !user && (
            <>
              <span className="text-muted-foreground">Already a member? </span>
              <Link
                href={`/login?next=${encodeURIComponent(tappedTeamId ? `/teams/${tappedTeamId}` : '/upgrade')}`}
                className="text-primary font-medium hover:underline"
              >
                Sign in
              </Link>
            </>
          )}
        </p>

        {saleEndedNotice && (
          <div
            role="status"
            className="max-w-xl mx-auto mb-8 rounded-lg border bg-muted/50 p-4 text-center text-sm font-medium"
          >
            {saleEndedNotice}
          </div>
        )}

        {(tappedTeam || tappedTeamLoading) && (
          <div className="max-w-xl mx-auto mb-8 rounded-lg border border-primary/30 bg-primary/5 p-4 text-center">
            <p className="text-xs uppercase tracking-wide text-muted-foreground mb-1">You were looking at</p>
            {tappedTeam ? (
              <>
                <p className="text-lg font-bold font-display">{tappedTeam.team_name}</p>
                <p className="text-sm text-muted-foreground">
                  {[
                    tappedTeam.club_name,
                    tappedTeam.age ? `U${tappedTeam.age}` : null,
                    tappedTeam.gender ? formatGender(tappedTeam.gender) : null,
                    tappedTeam.rank_in_cohort_final ? `#${tappedTeam.rank_in_cohort_final} nationally` : null,
                  ]
                    .filter(Boolean)
                    .join(' · ')}
                </p>
              </>
            ) : (
              <div data-testid="tapped-team-placeholder" aria-hidden>
                <div className="py-0.5">
                  <Skeleton className="h-6 w-48 max-w-full mx-auto" />
                </div>
                <div className="py-0.5">
                  <Skeleton className="h-4 w-64 max-w-full mx-auto" />
                </div>
              </div>
            )}
            <p className="text-sm mt-2">
              {sale ? sale.copy.upgradeHeaderLine : <>Start your free trial to open this team&apos;s full page.</>}
            </p>
          </div>
        )}

        {/* Header */}
        <div className="text-center mb-10">
          <Badge variant="secondary" className="mb-4">
            <Crown className="w-3 h-3 mr-1" />
            Premium
          </Badge>
          <h1 className="text-4xl md:text-5xl font-bold font-display mb-4">
            Stop guessing where your team really stands.
          </h1>
          <p className="text-lg text-muted-foreground max-w-2xl mx-auto">
            Real game data on every team your kid plays — across every league. PitchRank+ gives you the full picture for
            a $10,000+ club decision.
          </p>
        </div>

        {/* Social Proof Bar */}
        <div className="flex items-center justify-center gap-8 md:gap-12 mb-10">
          {socialProofStats.map((stat) => (
            <div key={stat.label} className="text-center">
              <div className="text-2xl md:text-3xl font-bold font-display text-primary">{stat.value}</div>
              <div className="text-xs text-muted-foreground">{stat.label}</div>
            </div>
          ))}
        </div>

        {/* Error Message */}
        {error && (
          <div
            ref={errorBanner}
            className="max-w-md mx-auto mb-8 p-4 bg-destructive/10 border border-destructive/20 rounded-lg text-center"
          >
            <p className="text-destructive text-sm">{error}</p>
          </div>
        )}

        {/* Plan Buttons */}
        <div className="flex items-center justify-center gap-2 mb-8">
          <button
            onClick={() => {
              setSelectedPlan('monthly');
              setYearlyFirstOnPhones(false);
            }}
            className={`px-4 py-2 rounded-lg text-sm font-medium transition-colors ${
              selectedPlan === 'monthly'
                ? 'bg-primary text-primary-foreground'
                : 'bg-muted text-muted-foreground hover:bg-muted/80'
            }`}
          >
            Monthly
          </button>
          <button
            onClick={() => {
              setSelectedPlan('yearly');
              setYearlyFirstOnPhones(true);
            }}
            className={`px-4 py-2 rounded-lg text-sm font-medium transition-colors relative ${
              selectedPlan === 'yearly'
                ? 'bg-primary text-primary-foreground'
                : 'bg-muted text-muted-foreground hover:bg-muted/80'
            }`}
          >
            Yearly
            <span className="absolute -top-2 -right-2 bg-green-700 text-white text-xs px-1.5 py-0.5 rounded-full font-bold">
              -17%
            </span>
          </button>
        </div>

        {/* Pricing Cards */}
        <div className={cn('grid md:grid-cols-2 gap-8 mx-auto', sale ? 'lg:grid-cols-3 max-w-6xl' : 'max-w-4xl')}>
          {/* Monthly Plan */}
          <Card
            variant="elevated"
            interactive
            className={cn('relative', selectedPlan === 'monthly' && 'ring-2 ring-primary')}
            onClick={() => setSelectedPlan('monthly')}
          >
            <CardHeader>
              <CardTitle className="text-2xl">Monthly</CardTitle>
              <CardDescription>Month-to-month flexibility</CardDescription>
            </CardHeader>
            <CardContent>
              <div className="mb-2">
                <span className="text-4xl font-bold">$6.99</span>
                <span className="text-muted-foreground">/month</span>
              </div>
              <p className="text-sm text-green-700 font-medium mb-1">7-day free trial</p>
              <p className="text-xs text-muted-foreground mb-4">After trial: $6.99/month. Cancel anytime.</p>
              <FeatureList />
            </CardContent>
            <CardFooter className="flex flex-col gap-2">
              <Button
                className="w-full"
                size="lg"
                variant={selectedPlan === 'monthly' ? 'default' : 'outline'}
                onClick={(e) => {
                  e.stopPropagation();
                  handleUpgrade('monthly');
                }}
                disabled={loadingPlan !== null || userLoading}
              >
                {loadingPlan === 'monthly' ? (
                  <Processing />
                ) : (
                  <>
                    Start Free Trial
                    <ArrowRight className="w-4 h-4 ml-2" />
                  </>
                )}
              </Button>
              <p className="text-xs text-muted-foreground">7-day free trial · Cancel anytime</p>
            </CardFooter>
          </Card>

          {/* Sale Plan: between the two on computers; above them on tablets, so they keep their two-column width; first on phones */}
          {sale && (
            <Card
              id="sale"
              variant="primary"
              className="relative order-first lg:order-0 md:col-span-2 md:mx-auto md:w-full md:max-w-md lg:col-span-1 lg:max-w-none ring-4 ring-accent shadow-xl lg:scale-105 scroll-mt-[calc(var(--site-header-height)+1.5rem)]"
            >
              <div className="absolute -top-3 left-1/2 -translate-x-1/2">
                <Badge className="bg-accent text-accent-foreground shadow-lg">{sale.display.percentOff} OFF</Badge>
              </div>
              <CardHeader>
                <CardTitle className="text-2xl font-display">{sale.copy.cardLabel}</CardTitle>
                <CardDescription className="tabular-nums">Ends in {formatCountdown(remainingMs)}</CardDescription>
              </CardHeader>
              <CardContent>
                <div className="mb-2">
                  <span className="text-4xl font-bold">{sale.display.monthlyPrice}</span>
                  <span className="text-muted-foreground">/mo</span>
                  <div className="text-sm text-muted-foreground mt-1">
                    <span className="font-semibold text-foreground">{sale.display.firstYearPrice}</span> billed today
                    for your first year
                  </div>
                  <div className="text-sm mt-1">
                    <span className="line-through text-muted-foreground">{sale.display.listPrice}</span>
                    <span className="text-green-700 font-medium ml-1">{sale.display.percentOff} OFF</span>
                  </div>
                </div>
                <p className="text-sm text-green-700 font-medium mb-1">Premium access starts immediately</p>
                <p className="text-xs text-muted-foreground mb-4">
                  Renews at {sale.display.listPrice}/year. Cancel anytime.
                </p>
                <FeatureList />
              </CardContent>
              <CardFooter className="flex flex-col gap-2">
                <Button
                  className="w-full"
                  size="lg"
                  onClick={() => handleUpgrade('promotion')}
                  disabled={loadingPlan !== null || userLoading}
                >
                  {loadingPlan === 'promotion' ? (
                    <Processing />
                  ) : (
                    <>
                      <Zap className="w-4 h-4 mr-2" />
                      {sale.copy.cta}
                    </>
                  )}
                </Button>
              </CardFooter>
            </Card>
          )}

          {/* Yearly Plan */}
          <Card
            variant="primary"
            interactive
            className={cn(
              'relative',
              yearlyFirstOnPhones && 'order-first md:order-0',
              selectedPlan === 'yearly' && 'ring-2 ring-primary'
            )}
            onClick={() => setSelectedPlan('yearly')}
          >
            <div className="absolute -top-3 left-1/2 -translate-x-1/2">
              <Badge className="bg-green-700 text-white shadow-lg">Best Value — 2 Months Free</Badge>
            </div>
            <CardHeader>
              <CardTitle className="text-2xl">Yearly</CardTitle>
              <CardDescription>Best value for serious soccer families</CardDescription>
            </CardHeader>
            <CardContent>
              <div className="mb-2">
                <span className="text-4xl font-bold">$69.99</span>
                <span className="text-muted-foreground">/year</span>
                <div className="text-sm text-muted-foreground mt-1">
                  That&apos;s just <span className="font-semibold text-foreground">$5.83/mo</span>{' '}
                  <span className="line-through">$83.88</span>
                  <span className="text-green-700 font-medium ml-1">Save $13.89</span>
                </div>
                <p className="text-xs text-muted-foreground mt-2 italic">
                  Less than one tournament weekend — for a full year of clarity on a $10,000+ decision.
                </p>
              </div>
              <p className="text-sm text-green-700 font-medium mb-1">7-day free trial</p>
              <p className="text-xs text-muted-foreground mb-4">After trial: $69.99/year. Cancel anytime.</p>
              <FeatureList />
            </CardContent>
            <CardFooter className="flex flex-col gap-2">
              <Button
                className="w-full"
                size="lg"
                onClick={(e) => {
                  e.stopPropagation();
                  handleUpgrade('yearly');
                }}
                disabled={loadingPlan !== null || userLoading}
              >
                {loadingPlan === 'yearly' ? (
                  <Processing />
                ) : (
                  <>
                    <Crown className="w-4 h-4 mr-2" />
                    Start Free Trial — Best Value
                  </>
                )}
              </Button>
              <p className="text-xs text-muted-foreground">7-day free trial · Cancel anytime</p>
            </CardFooter>
          </Card>
        </div>

        {/* Trust Badges */}
        <div className="mt-10 text-center">
          <p className="text-sm text-muted-foreground mb-4">Secure payment powered by Stripe</p>
          <div className="flex items-center justify-center gap-6 text-muted-foreground">
            <div className="flex items-center gap-2">
              <Shield className="w-4 h-4" />
              <span className="text-xs">SSL Encrypted</span>
            </div>
            <div className="flex items-center gap-2">
              <Check className="w-4 h-4" />
              <span className="text-xs">Cancel Anytime</span>
            </div>
            <div className="flex items-center gap-2">
              <Zap className="w-4 h-4" />
              <span className="text-xs">Instant Access</span>
            </div>
          </div>
          {!userLoading && !user && (
            <p className="mt-6 text-xs text-muted-foreground">
              Already a PitchRank+ member?{' '}
              <Link href="/login?next=/upgrade" className="text-primary hover:underline">
                Sign in to manage your subscription
              </Link>
            </p>
          )}
        </div>

        {/* Feature Comparison: Free vs Premium */}
        <div className="mt-16 max-w-2xl mx-auto">
          <h2 className="text-2xl font-bold text-center mb-8 font-display">Free vs PitchRank+</h2>
          <div className="border rounded-lg overflow-hidden">
            <div className="grid grid-cols-3 bg-muted/50 px-4 py-3 text-sm font-medium">
              <span>Feature</span>
              <span className="text-center">Free</span>
              <span className="text-center text-primary">PitchRank+</span>
            </div>
            {[
              { feature: 'View Rankings', free: true, premium: true },
              { feature: 'Team Detail Pages', free: false, premium: true },
              { feature: 'AI Insights', free: false, premium: true },
              { feature: 'Team Comparisons', free: false, premium: true },
              { feature: 'Watchlist', free: false, premium: true },
              { feature: 'Match Predictions', free: false, premium: true },
              { feature: 'Edit/Merge Teams', free: false, premium: true },
            ].map((row, index) => (
              <div
                key={index}
                className={`grid grid-cols-3 px-4 py-3 text-sm ${index % 2 === 0 ? 'bg-background' : 'bg-muted/20'}`}
              >
                <span>{row.feature}</span>
                <span className="text-center">
                  {row.free ? (
                    <Check className="w-4 h-4 text-green-700 mx-auto" />
                  ) : (
                    <span className="text-muted-foreground">-</span>
                  )}
                </span>
                <span className="text-center">
                  <Check className="w-4 h-4 text-primary mx-auto" />
                </span>
              </div>
            ))}
          </div>
        </div>

        {/* FAQ Section */}
        <div className="mt-16 max-w-2xl mx-auto">
          <h2 className="text-2xl font-bold text-center mb-8 font-display">Frequently Asked Questions</h2>
          <div className="space-y-6">
            <div>
              <h3 className="font-semibold mb-2">Can I cancel anytime?</h3>
              <p className="text-muted-foreground text-sm">
                Yes! You can cancel your subscription at any time. Your premium access will continue until the end of
                your current billing period. No questions asked.
              </p>
            </div>
            <div>
              <h3 className="font-semibold mb-2">What payment methods do you accept?</h3>
              <p className="text-muted-foreground text-sm">
                We accept all major credit cards (Visa, MasterCard, American Express) through our secure payment
                processor, Stripe.
              </p>
            </div>
            <div>
              <h3 className="font-semibold mb-2">Will I be charged automatically?</h3>
              <p className="text-muted-foreground text-sm">
                Yes, your subscription will automatically renew at the end of each billing period. You&apos;ll receive
                an email reminder before each renewal.
              </p>
            </div>
            <div>
              <h3 className="font-semibold mb-2">How often are rankings updated?</h3>
              <p className="text-muted-foreground text-sm">
                Rankings are recalculated every Monday using our proprietary rating engine. We process data from{' '}
                {teamsRanked} teams and {gamesAnalyzed} games across all major youth soccer platforms.
              </p>
            </div>
            <div>
              <h3 className="font-semibold mb-2">Can I switch between monthly and yearly?</h3>
              <p className="text-muted-foreground text-sm">
                Yes! You can switch plans at any time from your account settings. If you switch to yearly, you&apos;ll
                receive a prorated credit for any remaining time on your monthly plan.
              </p>
            </div>
          </div>
        </div>

        {/* Final CTA */}
        <div className="mt-16 text-center pb-8">
          <h2 className="text-2xl md:text-3xl font-bold font-display mb-4">
            Don&apos;t make a $10K club decision on a hunch.
          </h2>
          <p className="text-muted-foreground mb-6 max-w-lg mx-auto">
            Start your free 7-day trial. See where your team really stands before next tryouts.
          </p>
          <Button
            size="lg"
            onClick={() => handleUpgrade(selectedPlan)}
            disabled={loadingPlan !== null || userLoading}
            className="px-8"
          >
            <Crown className="w-4 h-4 mr-2" />
            Start Free 7-Day Trial
            <ArrowRight className="w-4 h-4 ml-2" />
          </Button>
          <p className="text-xs text-muted-foreground mt-3">
            7-day free trial. Cancel anytime. No commitment required.
          </p>
          <p className="text-sm text-muted-foreground mt-6">
            Not ready?{' '}
            <Link href="/report-card" className="text-primary font-medium hover:underline">
              Get a free team report card →
            </Link>
          </p>
        </div>
      </div>
    </div>
  );
}
