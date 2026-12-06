import { RankingsPageContent } from '@/components/RankingsPageContent';
import type { Metadata } from 'next';
import { notFound, permanentRedirect } from 'next/navigation';
import { US_STATES, AGE_GROUPS, BASE_URL, formatGender } from '@/lib/constants';
import { api } from '@/lib/api';
import { formatPowerScore, publishedRank } from '@/lib/utils';
import { boardTeamName, clubBesideName } from '@/lib/rankingsBoardName';
import { safeJsonLd } from '@/lib/schema-utils';
import { computeCohortModules, getRelatedGuide } from '@/lib/cohort-seo';
import { CohortSEOContent, CohortFAQ } from '@/components/CohortSEOContent';

// Revalidate every hour for ISR caching
export const revalidate = 3600;

// Pre-generate popular state/age/gender combos at build time (196 pages).
// Remaining pages render on-demand with ISR.
export async function generateStaticParams() {
  const popularStates = ['national', 'ca', 'tx', 'fl', 'az', 'ny', 'nj', 'md', 'ga', 'pa', 'co', 'oh', 'nc', 'il'];
  const ageGroups = ['u10', 'u11', 'u12', 'u13', 'u14', 'u15', 'u16'];
  const genders = ['male', 'female'];
  return popularStates.flatMap((region) =>
    ageGroups.flatMap((ageGroup) => genders.map((gender) => ({ region, ageGroup, gender })))
  );
}

// The boards the sitemap lists. Anything else is not a board, so it must not render as one.
const VALID_REGIONS: ReadonlySet<string> = new Set(['national', ...US_STATES.map((state) => state.code)]);
const VALID_AGE_GROUPS: ReadonlySet<string> = new Set(AGE_GROUPS);
const VALID_GENDERS: ReadonlySet<string> = new Set(['male', 'female']);

interface RankingsPageProps {
  params: Promise<{
    region: string;
    ageGroup: string;
    gender: string;
  }>;
}

/**
 * Format age group for display (e.g., "u12" -> "U12")
 */
function formatAgeGroup(ageGroup: string): string {
  return ageGroup.toUpperCase();
}

/**
 * Get state name from code
 */
function getStateName(stateCode: string): string {
  const state = US_STATES.find((s) => s.code.toLowerCase() === stateCode.toLowerCase());
  return state ? state.name : stateCode.toUpperCase();
}

/**
 * Generate metadata for rankings pages
 */
export async function generateMetadata({ params }: RankingsPageProps): Promise<Metadata> {
  try {
    // In Next.js 16, params is a Promise - await it
    const resolvedParams = await params;
    const { region, ageGroup, gender } = resolvedParams;

    const canonicalUrl = `${BASE_URL}/rankings/${region}/${ageGroup}/${gender}`;

    const formattedAgeGroup = formatAgeGroup(ageGroup);
    const formattedGender = formatGender(gender);
    const isNational = region.toLowerCase() === 'national';
    const locationText = isNational ? 'National' : getStateName(region);

    const title = `${locationText} ${formattedAgeGroup} ${formattedGender} Soccer Rankings | PitchRank`;
    const description = `${locationText} ${formattedAgeGroup} ${formattedGender} youth soccer rankings — see where your team stands. Browse top-ranked teams, compare PowerScores, and track weekly changes. Free, updated every Monday.`;

    return {
      title,
      description,
      alternates: {
        canonical: canonicalUrl,
      },
      openGraph: {
        title,
        description,
        url: canonicalUrl,
        siteName: 'PitchRank',
        type: 'website',
        images: [
          {
            url: '/logos/icon-512.png',
            width: 512,
            height: 512,
            alt: 'PitchRank Logo',
          },
        ],
      },
      twitter: {
        card: 'summary_large_image',
        title,
        description,
        images: ['/logos/pitchrank-wordmark.svg'],
      },
    };
  } catch (error) {
    console.error('Error generating metadata for rankings page:', error);
    // Return fallback metadata
    return {
      title: 'Soccer Rankings | PitchRank',
      description:
        'Youth soccer rankings by PowerScore — browse top-ranked clubs, compare teams, and track weekly changes. Free, updated every Monday.',
    };
  }
}

export default async function RankingsPage({ params }: RankingsPageProps) {
  // In Next.js 16, params is a Promise - await it
  const resolvedParams = await params;
  const { region, ageGroup, gender } = resolvedParams;

  // U18 teams are ranked on the U19 board, so /u18/ is folded into /u19/.
  const canonical = [region.toLowerCase(), ageGroup.toLowerCase().replace(/^u18$/, 'u19'), gender.toLowerCase()];
  if (!VALID_REGIONS.has(canonical[0]) || !VALID_AGE_GROUPS.has(canonical[1]) || !VALID_GENDERS.has(canonical[2])) {
    notFound();
  }
  // An upper-case or /u18/ URL is the same board as its canonical URL; send it there instead of serving a duplicate.
  if (canonical[0] !== region || canonical[1] !== ageGroup || canonical[2] !== gender) {
    permanentRedirect(`/rankings/${canonical.join('/')}`);
  }

  // key prop forces React to unmount/remount the component when route params change
  // This ensures fresh data fetching on client-side navigation between different rankings pages
  const routeKey = `${region}-${ageGroup}-${gender}`;

  // Server-side fetch all teams for SEO content modules + top-25 sr-only list.
  // ISR caches for 1 hour so this runs at most once/hour/page.
  const genderForAPI = (gender === 'male' ? 'M' : gender === 'female' ? 'F' : null) as 'M' | 'F' | null;
  const regionForAPI = region.toLowerCase() === 'national' ? null : region;
  let allTeams: Awaited<ReturnType<typeof api.getRankings>> = [];
  let activeCount: number | null = null;
  try {
    [allTeams, activeCount] = await Promise.all([
      api.getRankings(regionForAPI, ageGroup, genderForAPI, { limit: 2000 }),
      api.getActiveRankingsCount(regionForAPI, ageGroup, genderForAPI),
    ]);
  } catch (e) {
    console.warn(`[ISR] Failed to fetch teams for ${region}/${ageGroup}/${gender}:`, e);
    // After the build, a failed hourly refresh must throw: Next then keeps serving the last good page and
    // retries on the next visit, where returning an empty board would replace it and cache the blank for
    // an hour. The build has no earlier page to keep, so it still tolerates the failure.
    if (process.env.NEXT_PHASE !== 'phase-production-build') throw e;
  }
  // Ranked teams only, numbered by their published rank: a state board's rows arrive in PowerScore order with
  // unranked teams mixed in.
  const rankOf = (team: (typeof allTeams)[number]) => publishedRank(team, regionForAPI);
  const topTeams = allTeams
    .filter((team) => rankOf(team) != null)
    .sort((a, b) => rankOf(a)! - rankOf(b)!)
    .slice(0, 25);

  // Prepare structured data for SEO
  const formattedAgeGroup = formatAgeGroup(ageGroup);
  const formattedGender = formatGender(gender);
  const isNational = region.toLowerCase() === 'national';
  const locationText = isNational ? 'National' : getStateName(region);

  const leader = topTeams[0];
  const calculatedAt = leader?.last_calculated ? new Date(leader.last_calculated) : null;
  const division = `${formattedAgeGroup} ${formattedGender.toLowerCase()}`;
  let intro = `Browse ${isNational ? 'national' : locationText} ${division} soccer rankings. PitchRank updates these rankings weekly using game results and strength of schedule.`;
  if (
    leader &&
    rankOf(leader) === 1 &&
    calculatedAt &&
    Number.isFinite(calculatedAt.getTime()) &&
    Number.isFinite(leader.power_score_final)
  ) {
    const date = calculatedAt.toLocaleDateString('en-US', { dateStyle: 'long', timeZone: 'UTC' });
    const club = clubBesideName(leader);
    const name = boardTeamName(leader).label + (club ? ` (${club})` : '');
    const regionLabel = isNational ? 'nationally' : `in ${locationText}`;
    intro = `As of ${date} (UTC), PitchRank ranks ${name} No. 1 ${regionLabel} for ${division} soccer, with a PowerScore of ${formatPowerScore(leader.power_score_final)} out of 100.`;
  }

  // Sanitize route params to prevent XSS via </script> injection in JSON-LD
  const safeRegion = region.replace(/[<>"'&]/g, '');
  const safeAgeGroup = ageGroup.replace(/[<>"'&]/g, '');
  const safeGender = gender.replace(/[<>"'&]/g, '');

  const structuredData = {
    '@context': 'https://schema.org',
    '@type': 'RankingTable',
    name: `${locationText} ${formattedAgeGroup} ${formattedGender} Soccer Rankings`,
    description: 'Youth soccer team rankings by PowerScore rating, updated weekly',
    url: `${BASE_URL}/rankings/${safeRegion}/${safeAgeGroup}/${safeGender}`,
  };

  const jsonLd = safeJsonLd(structuredData);

  // Compute programmatic SEO content modules from the full team set
  const cohortData =
    allTeams.length > 0
      ? computeCohortModules(
          allTeams,
          activeCount,
          locationText,
          formattedAgeGroup,
          formattedGender,
          isNational,
          safeRegion,
          gender
        )
      : null;

  // The visible <Breadcrumbs /> inside RankingsPageContent emits this page's BreadcrumbList.
  return (
    <>
      <script type="application/ld+json" dangerouslySetInnerHTML={{ __html: jsonLd }} />

      {/* Server-rendered SEO content — H1 and intro visible, team list hidden (duplicates interactive table) */}
      <section className="container mx-auto px-4 pt-4 pb-4 sm:pt-8">
        <h1 className="font-display text-2xl sm:text-3xl font-bold uppercase tracking-wide mb-2">
          {locationText} {formattedAgeGroup} {formattedGender} Soccer Rankings
        </h1>
        <p className="text-muted-foreground text-sm mb-4">{intro}</p>
      </section>

      {/* Top teams in DOM for Googlebot but visually hidden — the interactive table shows the same data */}
      {topTeams.length > 0 && (
        <div className="sr-only">
          <h2>
            Top {locationText} {formattedAgeGroup} {formattedGender} Teams
          </h2>
          <ol>
            {topTeams.map((team) => {
              const club = clubBesideName(team);
              return (
                <li key={team.team_id_master}>
                  {rankOf(team)}. {boardTeamName(team).label}
                  {club && ` (${club})`} — {formatPowerScore(team.power_score_final)}
                </li>
              );
            })}
          </ol>
        </div>
      )}

      <RankingsPageContent
        key={routeKey}
        region={region}
        ageGroup={ageGroup}
        gender={gender}
        initialRankings={allTeams}
      />

      {/* Programmatic SEO content modules — visible, unique per page; after the table so the list leads at every width */}
      {cohortData && <CohortSEOContent data={cohortData} />}

      {/* Related Guide — links ranking page to matching state pillar blog */}
      {(() => {
        const guide = !isNational ? getRelatedGuide(region) : null;
        return guide ? (
          <section className="container mx-auto px-4 pb-4">
            <p className="text-sm text-muted-foreground">
              Read our complete guide:{' '}
              <a
                href={`/blog/${guide.slug}`}
                className="font-medium text-primary underline underline-offset-2 hover:text-primary/80"
              >
                {guide.title} &rarr;
              </a>
            </p>
          </section>
        ) : null;
      })()}

      {/* FAQ below the interactive table — JSON-LD tells Google it exists regardless of position */}
      {cohortData && <CohortFAQ data={cohortData} />}
    </>
  );
}
