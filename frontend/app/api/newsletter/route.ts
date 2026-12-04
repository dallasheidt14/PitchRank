import { createServerSupabase } from '@/lib/supabase/server';
import { sendWelcomeEmail } from '@/lib/email';
import { checkRateLimit, getClientIp } from '@/lib/api/rateLimit';
import { isValidEmail } from '@/lib/validation';
import { subscribeNewsletterSignup } from '@/lib/beehiiv';
import { NextRequest, NextResponse, after } from 'next/server';

const MAX_EMAIL_LENGTH = 254;

export async function POST(request: NextRequest) {
  try {
    const ip = getClientIp(request);

    // request.json() parses any body, so without this a page on another site could
    // post plain text from each visitor's browser with no CORS preflight.
    if (!request.headers.get('content-type')?.toLowerCase().startsWith('application/json')) {
      return NextResponse.json({ error: 'Content-Type must be application/json' }, { status: 415 });
    }

    if (!checkRateLimit(`newsletter:${ip}`)) {
      return NextResponse.json({ error: 'Too many requests. Please try again later.' }, { status: 429 });
    }

    const body = await request.json();
    const { email, source = 'blog' } = body;

    // Validate email
    if (!email || typeof email !== 'string') {
      return NextResponse.json({ error: 'Email is required' }, { status: 400 });
    }

    // Length first: the email pattern backtracks quadratically on a long malformed value.
    if (email.length > MAX_EMAIL_LENGTH || !isValidEmail(email)) {
      return NextResponse.json({ error: 'Please enter a valid email address' }, { status: 400 });
    }

    const supabase = await createServerSupabase();
    const normalizedEmail = email.toLowerCase().trim();

    const { error } = await supabase.from('newsletter_subscribers').insert([
      {
        email: normalizedEmail,
        source: source,
      },
    ]);

    if (error) {
      console.error('Newsletter subscription error:', error);

      // Check if it's a duplicate email error (unique constraint violation). Retry the
      // Beehiiv sync in case it failed on the first signup; it changes nothing for an email
      // Beehiiv already has.
      if (error.code === '23505') {
        after(subscribeNewsletterSignup(normalizedEmail));
        return NextResponse.json({ error: "You're already subscribed!" }, { status: 409 });
      }

      // Check if the table doesn't exist
      if (error.code === '42P01') {
        console.error('newsletter_subscribers table does not exist');
        return NextResponse.json(
          { error: 'Newsletter service is temporarily unavailable. Please try again later.' },
          { status: 503 }
        );
      }

      return NextResponse.json({ error: 'Failed to subscribe. Please try again.' }, { status: 500 });
    }

    after(
      sendWelcomeEmail(normalizedEmail).catch((err) => {
        console.error('Failed to send welcome email:', err);
      })
    );

    after(subscribeNewsletterSignup(normalizedEmail));

    return NextResponse.json({ success: true, message: "You're subscribed! Welcome to PitchRank." }, { status: 201 });
  } catch (error) {
    console.error('Newsletter API error:', error);
    return NextResponse.json({ error: 'An unexpected error occurred. Please try again.' }, { status: 500 });
  }
}
