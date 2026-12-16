import type { Metadata } from "next";
import "./styles.css";

export const metadata: Metadata = {
  title: "DocMind AI — Inteligencia Documental Empresarial",
  description:
    "Plataforma SaaS multiempresa para ingesta, extracción verificable, revisión humana y consulta documental con citas exactas.",
};

export default function Layout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="es-CL">
      <body>{children}</body>
    </html>
  );
}
