// A form field for a parameter's value.

/** Makes a field for {type, choices, minimum, maximum, step} that holds a value. */
export function valueInput({ type, choices, minimum, maximum, step }, value) {
  if (type === "choice") return select(choices.map((choice) => [choice, String(choice)]), value);
  if (type === "boolean") return select([[true, "Yes"], [false, "No"]], value);
  if (type === "string") {
    const area = document.createElement("textarea");
    area.rows = String(value).length > 60 ? 4 : 2;
    area.value = value;
    return area;
  }
  const input = document.createElement("input");
  input.type = "number";
  input.step = type === "integer" ? (step ?? 1) : "any";
  input.required = true;
  // Browsers count steps from the lowest value, so that has to be a multiple too.
  if (minimum != null) input.min = step ? Math.ceil(minimum / step) * step : minimum;
  if (maximum != null) input.max = maximum;
  input.value = value;
  return input;
}

/** The value in a field, in the type the API expects. An empty number is null. */
export function readValue(field) {
  if (field.values) return field.values[field.selectedIndex];
  if (field.type !== "number") return field.value;
  return field.value === "" ? null : Number(field.value);
}

function select(options, value) {
  const field = document.createElement("select");
  field.values = options.map(([option]) => option); // keeps types that text would lose
  field.append(...options.map(([, text]) => new Option(text)));
  field.selectedIndex = field.values.indexOf(value);
  return field;
}
