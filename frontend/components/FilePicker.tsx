import type { ReactNode } from "react";

/** A file field in our own words: the browser's says "Choose Files" in the language of the browser. */
export default function FilePicker({
  label,
  button,
  multiple = false,
  onPick,
  children,
}: {
  /** What a screen reader announces. */
  label: string;
  button: string;
  multiple?: boolean;
  onPick: (files: FileList | null) => void;
  children?: ReactNode;
}) {
  return (
    <label className="file-picker">
      {children}
      <span className="btn btn-secondary">{button}</span>
      <input
        type="file"
        className="sr-only"
        aria-label={label}
        multiple={multiple}
        onChange={(e) => {
          onPick(e.target.files);
          e.target.value = ""; // so the same file can be picked again
        }}
      />
    </label>
  );
}
