"use client";

import { createContext, useContext, useState, type ReactNode } from "react";

// The folio someone reads under the stamp. The invoice asks for it and the spreadsheet further down uses it.
export type FolioValue = "1846" | "1848" | null;

const FolioContext = createContext<[FolioValue, (folio: FolioValue) => void]>([null, () => {}]);

export function FolioProvider({ children }: { children: ReactNode }) {
  return <FolioContext.Provider value={useState<FolioValue>(null)}>{children}</FolioContext.Provider>;
}

export const useFolio = () => useContext(FolioContext);

/** The cell of the spreadsheet: under the highlighter until someone answers. */
export function SheetFolio() {
  const [folio] = useFolio();
  return folio ? <>{folio}</> : <mark>184?</mark>;
}
