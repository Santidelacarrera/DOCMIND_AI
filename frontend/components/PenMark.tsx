// Marks made with a blue pen. They mean one thing across the app: a person did this.
// A value the machine read never gets one.

const TICKS = [
  "M3 15.5C5.2 16 7.6 19.6 8.9 22.6C11.6 15.2 18.4 6.6 27.4 2.4",
  "M4.2 13.2C6 14.9 7.4 18 8.6 21.8C10.4 16.4 15.6 8.4 25.8 3.8",
  "M2.6 16.8C4.9 16.2 7.9 18.9 9.6 22.2C12.6 13.8 19.8 7.4 28.2 4.4",
  "M3.6 14.4C5.9 15.8 8 18.4 9.2 23C11.2 14.6 17.2 7.8 24.6 1.8",
];

/** The same id always draws the same tick, and neighbours differ, as they would by hand. */
function pick(seed: string): string {
  let sum = 0;
  for (let i = 0; i < seed.length; i++) sum = (sum * 31 + seed.charCodeAt(i)) % 9973;
  return TICKS[sum % TICKS.length];
}

export function PenTick({ seed = "", label, draw = false }: { seed?: string; label?: string; draw?: boolean }) {
  return (
    <svg
      className={draw ? "pen-tick pen-draw" : "pen-tick"}
      viewBox="0 0 30 25"
      fill="none"
      role={label ? "img" : undefined}
      aria-label={label}
      aria-hidden={label ? undefined : true}
    >
      <path d={pick(seed)} pathLength={1} />
    </svg>
  );
}

/** A loop drawn around a value. The parent must be position: relative. */
export function PenCircle({ draw = false }: { draw?: boolean }) {
  return (
    <svg
      className={draw ? "pen-circle pen-draw" : "pen-circle"}
      viewBox="0 0 200 60"
      preserveAspectRatio="none"
      fill="none"
      aria-hidden="true"
    >
      <path
        d="M150 7C108 -1 38 3 14 19C-6 34 22 54 88 57C152 59 199 47 195 27C191 9 138 3 74 9"
        pathLength={1}
        vectorEffect="non-scaling-stroke"
      />
    </svg>
  );
}
