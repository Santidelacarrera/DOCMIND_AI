"use client";

import { useEffect, useState } from "react";
import { api } from "./api";
import { DEFAULT_PUBLIC_CONFIG, parsePublicConfig, PUBLIC_CONFIG_PATH, type PublicConfig } from "./publicConfig";

// Una sola lectura por carga de la web: el pie de cada página la comparte. Un fallo no se guarda.
let loaded: Promise<PublicConfig> | null = null;

function loadPublicConfig(): Promise<PublicConfig> {
  loaded ??= api(PUBLIC_CONFIG_PATH)
    .then(async (res) => {
      if (!res.ok) throw new Error(`public config: ${res.status}`);
      return parsePublicConfig(await res.json());
    })
    .catch(() => {
      loaded = null;
      return DEFAULT_PUBLIC_CONFIG;
    });
  return loaded;
}

export function usePublicConfig(): { config: PublicConfig; ready: boolean } {
  const [config, setConfig] = useState<PublicConfig | null>(null);
  useEffect(() => {
    let cancelled = false;
    void loadPublicConfig().then((value) => {
      if (!cancelled) setConfig(value);
    });
    return () => {
      cancelled = true;
    };
  }, []);
  return { config: config ?? DEFAULT_PUBLIC_CONFIG, ready: config !== null };
}
