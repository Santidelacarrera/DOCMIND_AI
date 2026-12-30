// A small sheet in the colour of its copy: invoices are pink, contracts sky blue, and so on.
const COPY: Record<string, string> = {
  invoice: "var(--copy-pink)",
  receipt: "var(--copy-pink)",
  contract: "var(--copy-sky)",
  policy: "var(--copy-green)",
  spreadsheet: "var(--copy-yellow)",
  financial_report: "var(--copy-yellow)",
};

/** Decoration beside a name; the kind of document is always written out next to it. */
export default function PaperIcon({ category }: { category: string | null | undefined }) {
  const fill = (category && COPY[category.toLowerCase()]) || "var(--paper)";
  return (
    <svg className="paper-icon" width="22" height="28" viewBox="0 0 22 28" aria-hidden="true">
      <path d="M1 1h13.5L21 7.5V27H1z" fill={fill} stroke="var(--border-strong)" />
      <path d="M14.5 1v6.5H21" fill="var(--paper)" stroke="var(--border-strong)" strokeLinejoin="round" />
      <path d="M5 13h12M5 17h12M5 21h7" stroke="var(--ink-tertiary)" strokeWidth="1.2" />
    </svg>
  );
}
