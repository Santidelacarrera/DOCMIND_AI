import { Fragment } from "react";
import { count, fieldLabel } from "../../lib/fieldLabels";

const SHOWN = 3;

/** What a person has to check in one document, with the highlighter over each field. */
export default function DoubtfulFields({ fields, issues }: { fields: string[]; issues: number }) {
  const shown = fields.slice(0, SHOWN);
  const rest = fields.length - shown.length;
  return (
    <span className="review-doubts">
      {fields.length === 0
        ? "Dale una mirada completa"
        : shown.map((name, i) => (
            <Fragment key={name}>
              {i === 0 ? "Confirma " : i === shown.length - 1 && rest === 0 ? " y " : ", "}
              <mark>{fieldLabel(name)}</mark>
            </Fragment>
          ))}
      {rest > 0 && ` y ${count(rest, "dato más", "datos más")}`}
      {issues > 0 && <span className="quiet"> ({count(issues, "observación", "observaciones")})</span>}
    </span>
  );
}
