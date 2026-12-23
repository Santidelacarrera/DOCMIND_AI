import type { Metadata } from "next";
import { connection } from "next/server";
import "./styles.css";

export const metadata: Metadata = {
  title: "DocMind AI — Inteligencia Documental Empresarial",
  description:
    "Plataforma SaaS multiempresa para ingesta, extracción verificable, revisión humana y consulta documental con citas exactas.",
};

export default async function Layout({ children }: { children: React.ReactNode }) {
  // Render per request: the script nonce in proxy.ts is new every time, and a page built ahead of
  // time would carry no nonce, so the browser would block its scripts.
  await connection();
  return (
    <html lang="es-CL">
      <body>{children}</body>
    </html>
  );
}
