import { NextResponse, type NextRequest } from "next/server";
import { isPublicPath } from "@/lib/publicPaths";

/** Pages are only handed to a browser that holds a session cookie; everyone else is sent to the sign-in page before any
 * app code is served. This checks presence only: the API validates the session on every data request. */
export function middleware(req: NextRequest) {
  const { pathname, search } = req.nextUrl;
  if (isPublicPath(pathname) || req.cookies.has("session") || req.cookies.has("__Host-session")) return NextResponse.next();
  // relative Location: behind the reverse proxy Next would otherwise build the redirect from its own bind address (localhost:3000)
  return new NextResponse(null, { status: 307, headers: { Location: `/login?next=${encodeURIComponent(pathname + search)}` } });
}

// not for the API (it answers 401 itself), framework files or the icon
export const config = { matcher: ["/((?!api/|_next/|icon.svg).*)"] };
