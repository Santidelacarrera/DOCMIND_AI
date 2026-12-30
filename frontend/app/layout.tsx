import type { Metadata } from "next";
import localFont from "next/font/local";
import { connection } from "next/server";
import { APP_NAME } from "../lib/brand";
import "./styles.css";

// Both families are SIL Open Font License 1.1 (licences in app/fonts) and served from this site, so
// the Content-Security-Policy needs no new origin.
// Alegreya Sans is the voice of the interface. It draws small for its size, hence size-adjust.
const voice = localFont({
  src: [
    { path: "./fonts/alegreya-sans-400-latin.woff2", weight: "400", style: "normal" },
    { path: "./fonts/alegreya-sans-400-italic-latin.woff2", weight: "400", style: "italic" },
    { path: "./fonts/alegreya-sans-500-latin.woff2", weight: "500", style: "normal" },
    { path: "./fonts/alegreya-sans-700-latin.woff2", weight: "700", style: "normal" },
    { path: "./fonts/alegreya-sans-800-latin.woff2", weight: "800", style: "normal" },
  ],
  declarations: [{ prop: "size-adjust", value: "114%" }],
  adjustFontFallback: false,
  variable: "--face-voice",
  display: "swap",
});

// Archivo is for what was printed on the paper: amounts, RUT, folios, dates, file data.
const printed = localFont({
  src: "./fonts/archivo-variable-latin.woff2",
  weight: "400 800",
  declarations: [{ prop: "font-stretch", value: "62% 125%" }],
  adjustFontFallback: false,
  variable: "--face-printed",
  display: "swap",
});

export const metadata: Metadata = {
  title: `${APP_NAME}: lee tus facturas y contratos`,
  description:
    "Sube facturas, contratos y expedientes. DocuMind saca los datos, te muestra de qué página salieron y te avisa cuando algo no se lee bien.",
};

export default async function Layout({ children }: { children: React.ReactNode }) {
  // Render per request: the script nonce in proxy.ts is new every time, and a page built ahead of
  // time would carry no nonce, so the browser would block its scripts.
  await connection();
  return (
    <html lang="es-CL" className={`${voice.variable} ${printed.variable}`}>
      <body>{children}</body>
    </html>
  );
}
