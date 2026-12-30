import Link from "next/link";
import { APP_NAME } from "../lib/brand";

/** The name inside a red box, like the box with the RUT and folio at the top of every Chilean invoice. */
export default function Brand({ href }: { href: string }) {
  return (
    <Link href={href} className="brand-mark">
      {APP_NAME}
    </Link>
  );
}
