import { parseJsonBody } from '@/lib/api/parseJsonBody';
import { checkRateLimit, getClientIp } from '@/lib/api/rateLimit';
import { requirePremium } from '@/lib/api/requirePremium';
import { AppError } from '@/lib/errors';
import { buildLiveCompare } from '@/lib/compareRelease';
import { maybeLogMatchPredictionShadow } from '@/lib/matchPredictionShadow';
import { isValidUuid } from '@/lib/validation';
import { createServiceSupabase } from '@/lib/supabase/service';
import { NextRequest, NextResponse } from 'next/server';
import { predictionRuntime } from '@/lib/predictionRuntime';

export const dynamic = 'force-dynamic';
export const runtime = 'nodejs';

/** Metadata shares the customer prediction function's module instance and filesystem. */
export async function GET(request: NextRequest) {
  return NextResponse.json(
    await predictionRuntime(request.nextUrl.searchParams.get('model') === 'registered-v8' ? 'registered-v8' : 'live'),
    {
      headers: { 'Cache-Control': 'no-store', 'X-Robots-Tag': 'noindex' },
    }
  );
}

interface MatchPredictionRequest {
  teamAId?: string;
  teamBId?: string;
}

export async function POST(request: NextRequest) {
  try {
    const ip = getClientIp(request);
    if (!checkRateLimit(`match-prediction:${ip}`, 10, 60_000)) {
      return NextResponse.json({ error: 'Too many requests. Please try again later.' }, { status: 429 });
    }

    const body = await parseJsonBody<MatchPredictionRequest>(request);
    if (body.error) {
      return body.error;
    }

    const { teamAId, teamBId } = body.data;

    if (!teamAId || typeof teamAId !== 'string' || !isValidUuid(teamAId)) {
      return NextResponse.json({ error: 'Invalid Team A ID' }, { status: 400 });
    }

    if (!teamBId || typeof teamBId !== 'string' || !isValidUuid(teamBId)) {
      return NextResponse.json({ error: 'Invalid Team B ID' }, { status: 400 });
    }

    if (teamAId === teamBId) {
      return NextResponse.json({ error: 'Please choose two different teams.' }, { status: 400 });
    }

    const auth = await requirePremium();
    if (auth.error) {
      return auth.error;
    }

    // Service client for every read: a session cannot read games.source_url, which tells two copies of
    // one fixture apart, nor team_ranking_exclusions.
    const service = createServiceSupabase();
    const result = await buildLiveCompare(service, teamAId, teamBId, service);
    void maybeLogMatchPredictionShadow({
      userId: auth.user.id,
      requestIp: ip,
      teamAId,
      teamBId,
      response: result.response,
      shadowContext: result.shadowContext,
    });
    return NextResponse.json({ ...result.response, predictorVersion: result.shadowContext.predictorVersion });
  } catch (error) {
    if (error instanceof AppError && error.statusCode) {
      return NextResponse.json({ error: error.message, code: error.code }, { status: error.statusCode });
    }

    console.error('[api/match-prediction] Failed to build prediction:', error);
    return NextResponse.json({ error: 'Failed to generate match prediction' }, { status: 500 });
  }
}
