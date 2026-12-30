import { Fragment } from "react";
import { count, fieldLabel } from "../../lib/fieldLabels";

const SHOWN = 3;

/** What a person has to check in one document: each field under the highlighter, which already says «look here». */
export default function DoubtfulFields({ fields, issues }: { fields: string[]; issues: number }) {
  const shown = fields.slice(0, SHOWN);
  const rest = fields.length - shown.length;
  if (fields.length === 0) {
    return (
      <span className="review-doubts">{issues > 0 ? count(issues, "observación", "observaciones") : "Dale una mirada completa"}</span>
    );
  }
  return (
    <span className="review-doubts">
      <span className="sr-only">Confirma </span>
      {shown.map((name, i) => (
        <Fragment key={name}>
          {i > 0 && (i === shown.length - 1 && rest === 0 ? " y " : ", ")}
          <mark>{fieldLabel(name)}</mark>
        </Fragment>
      ))}
      {rest > 0 && ` y ${rest} más`}
    </span>
  );
}
