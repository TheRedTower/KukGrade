import { Field } from "./Field";

/** A DBN's stripes from before KukGrade, as a whole number typed in. */
export function StripesBeforeField({
  value,
  onChange,
  error,
  disabled,
}: {
  value: string;
  onChange: (value: string) => void;
  error: string | null;
  disabled: boolean;
}) {
  return (
    <Field
      label="Stripes before KukGrade"
      error={error}
      hint="Stripes they earned before KukGrade. Correct this any time until their first DBN grading here has its final decision."
    >
      {(control) => (
        <input
          {...control}
          type="number"
          inputMode="numeric"
          min={0}
          max={99}
          step={1}
          placeholder="0"
          value={value}
          onChange={(e) => onChange(e.target.value)}
          disabled={disabled}
        />
      )}
    </Field>
  );
}
