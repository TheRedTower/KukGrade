import type { components } from "./api/schema";

type Student = Pick<components["schemas"]["Student"], "stripes_label" | "readiness_percent" | "short_of_readiness">;

/** A DBN's stripes and readiness beside their rank, as the server words
 * them; nothing for any other rank. */
export function DbnStanding({ student }: { student: Student }) {
  if (student.stripes_label === null) return null;
  return (
    <small className="meta">
      {" · "}
      {student.stripes_label}
      {" · "}
      {student.readiness_percent === null ? (
        "No grading yet"
      ) : (
        <span className={student.short_of_readiness ? "meta--warning" : undefined}>
          {student.readiness_percent}% ready
          {student.short_of_readiness ? " · below what a national testing needs" : ""}
        </span>
      )}
    </small>
  );
}
