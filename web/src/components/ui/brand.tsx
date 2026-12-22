import { Link } from "react-router";

/** The Twiggy wordmark, linking to the home page. */
export function Wordmark({ className = "" }: { className?: string }) {
  return (
    <Link to="/" className={`inline-flex min-h-11 items-center text-2xl font-bold tracking-[-0.035em] ${className}`}>
      Twiggy
    </Link>
  );
}
