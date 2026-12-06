import { MetadataRoute } from 'next';
import { US_STATES, AGE_GROUPS, BASE_URL_WWW, PITCHRANK_TEAM_AUTHOR_PATH } from '@/lib/constants';
import { getAllBlogSlugs, getBlogPost } from '@/lib/blog';

/**
 * Dynamic sitemap generation for PitchRank
 * Generates URLs for all PUBLIC pages only
 *
 * NOTE: Auth-gated pages (/teams, /compare, /watchlist) are excluded
 * because Googlebot cannot authenticate and will get redirected.
 * This causes "Page with redirect" issues in Search Console.
 */
export default function sitemap(): MetadataRoute.Sitemap {
  const baseUrl = BASE_URL_WWW;

  // Age groups available in the system
  const ageGroups = AGE_GROUPS;

  // Genders (URL format)
  const genders = ['male', 'female'];

  // Regions: national + all US states
  const regions = ['national', ...US_STATES.map((state) => state.code)];

  // Static PUBLIC pages only (no auth-gated pages)
  const staticPages: MetadataRoute.Sitemap = [
    {
      url: baseUrl,
      changeFrequency: 'daily',
      priority: 1.0,
    },
    {
      url: `${baseUrl}/rankings`,
      changeFrequency: 'daily',
      priority: 0.9,
    },
    {
      url: `${baseUrl}/report-card`,
      changeFrequency: 'monthly',
      priority: 0.7,
    },
    // NOTE: /compare is auth-gated, excluded from sitemap
    {
      url: `${baseUrl}/methodology`,
      changeFrequency: 'monthly',
      priority: 0.6,
    },
    {
      url: `${baseUrl}/blog`,
      changeFrequency: 'weekly',
      priority: 0.7,
    },
    {
      url: `${baseUrl}/matchbalance`,
      changeFrequency: 'monthly',
      priority: 0.8,
    },
    {
      url: `${baseUrl}${PITCHRANK_TEAM_AUTHOR_PATH}`,
      changeFrequency: 'monthly',
      priority: 0.4,
    },
  ];

  // Only include lastModified when the content has a recorded publication or revision date.
  const blogSlugs = getAllBlogSlugs();
  const blogPages: MetadataRoute.Sitemap = blogSlugs.map((slug) => {
    const post = getBlogPost(slug);
    return {
      url: `${baseUrl}/blog/${slug}`,
      lastModified: post?.modifiedDate ?? post?.date,
      changeFrequency: 'monthly',
      priority: 0.6,
    };
  });

  // State/national landing pages (e.g., /rankings/ca, /rankings/national)
  // These are content-rich server-rendered overview pages — important for SEO
  const regionLandingPages: MetadataRoute.Sitemap = regions.map((region) => ({
    url: `${baseUrl}/rankings/${region}`,
    changeFrequency: 'weekly' as const,
    priority: region === 'national' ? 0.9 : 0.8,
  }));

  const ageLandingPages: MetadataRoute.Sitemap = ageGroups.map((ageGroup) => ({
    url: `${baseUrl}/rankings/age/${ageGroup}`,
    changeFrequency: 'weekly',
    priority: 0.8,
  }));

  // Generate all ranking page URLs (region × ageGroup × gender)
  const rankingPages: MetadataRoute.Sitemap = [];

  for (const region of regions) {
    for (const ageGroup of ageGroups) {
      for (const gender of genders) {
        rankingPages.push({
          url: `${baseUrl}/rankings/${region}/${ageGroup}/${gender}`,
          changeFrequency: 'weekly',
          priority: region === 'national' ? 0.8 : 0.7,
        });
      }
    }
  }

  // Combine all pages
  const allPages = [...staticPages, ...blogPages, ...regionLandingPages, ...ageLandingPages, ...rankingPages];

  return allPages;
}
