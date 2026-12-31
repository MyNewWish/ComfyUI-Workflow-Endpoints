// Lets the user choose what callers can set, and which nodes produce results.

import { readValue, valueInput } from "./value_input.js";

const $ = (id) => document.getElementById(id);

let options; // {tasks, kinds, inputs, outputs}: everything that can be chosen
let parameters;

export function showMapping(answer) {
  options = answer;
  parameters = structuredClone(answer.mapping.parameters);
  $("task").replaceChildren(...options.tasks.map((task) => new Option(task, task, false, task === answer.mapping.task)));
  $("outputs").replaceChildren(
    ...options.outputs.map(({ node, title }) => {
      const label = document.createElement("label");
      label.append(checkbox(answer.mapping.outputs.includes(node), node), ` ${title} (node ${node})`);
      return label;
    }),
  );
  showReview(answer.review ?? []);
  drawParameters();
  $("mapping").hidden = false;
}

/** Lists what changed when a mapping was carried over to a new version of its template. */
function showReview(review) {
  $("review").hidden = !review.length;
  $("review").querySelector("ul").replaceChildren(
    ...review.map(({ param, message }) => {
      const item = document.createElement("li");
      item.textContent = param ? `${param}: ${message}` : message;
      return item;
    }),
  );
}

export function readMapping() {
  return {
    task: $("task").value,
    parameters,
    outputs: [...$("outputs").querySelectorAll("input:checked")].map((box) => box.value),
  };
}

/** Marks the parameter that an error is about. */
export function markProblem(name) {
  for (const row of $("parameters").children) row.classList.toggle("problem", row.parameter.name === name);
  $("parameters").querySelector(".problem")?.scrollIntoView({ block: "nearest" });
}

function drawParameters() {
  $("parameters").replaceChildren(...parameters.map(parameterRow));
  $("no-parameters").hidden = parameters.length > 0;
  drawChoices();
}

function parameterRow(parameter) {
  const row = $("parameter").content.firstElementChild.cloneNode(true);
  const find = (selector) => row.querySelector(selector);
  row.parameter = parameter;

  find(".kind").textContent = parameter.kind ? `Shared: ${parameter.kind}` : "Only this template (extra)";
  find(".name").value = parameter.name;
  find(".name").addEventListener("input", (event) => (parameter.name = event.target.value.trim()));

  const shown = checkbox(!parameter.hidden);
  shown.addEventListener("change", () => (parameter.hidden = !shown.checked));
  find(".shown").prepend(shown);

  const type = typeOf(parameter);
  const isFile = type === "file";
  if (isFile) {
    find(".minimum-text").textContent = "Files needed";
    find(".minimum").max = parameter.targets.length;
    find(".minimum").step = 1;
    find(".minimum").min = 0;
    find(".add-target").textContent = "Accept another file";
    find(".writes").textContent = parameter.targets.length > 1 ? "Loaded by, in this order" : "Loaded by";
    parameter.minimum = Math.min(parameter.minimum ?? 0, parameter.targets.length);
  } else {
    const field = valueInput({ type, choices: choicesFor(parameter) }, parameter.default);
    field.addEventListener("input", () => (parameter.default = readValue(field)));
    find(".default").append(field);
  }
  find(".default").hidden = isFile;
  find(".shown").hidden = isFile;

  const isNumber = type === "integer" || type === "number";
  for (const limit of ["minimum", "maximum", "step"]) {
    const input = find(`.${limit}`);
    const applies = limit === "step" ? canHaveStep(parameter) : isNumber || (isFile && limit === "minimum");
    input.closest("label").hidden = !applies;
    input.value = parameter[limit] ?? "";
    input.addEventListener("input", () => (parameter[limit] = readValue(input)));
  }

  find(".targets").append(...parameter.targets.map((_, index) => targetRow(parameter, index)));
  const unused = candidatesFor(parameter).filter((input) => !isUsed(input));
  find(".add-target").hidden = !unused.length || kindOf(parameter)?.list === false;
  find(".add-target").addEventListener("click", () => {
    parameter.targets.push(targetFor(unused[0], parameter));
    suitStep(parameter, unused[0]);
    drawParameters();
  });
  find(".remove").setAttribute("aria-label", `Remove ${parameter.name}`);
  find(".remove").addEventListener("click", () => {
    parameters.splice(parameters.indexOf(parameter), 1);
    drawParameters();
  });
  return row;
}

function targetRow(parameter, index) {
  const row = $("target").content.firstElementChild.cloneNode(true);
  const target = parameter.targets[index];
  const inputs = candidatesFor(parameter).filter((input) => isSame(input, target) || !isUsed(input));
  const select = row.querySelector("select");
  select.append(...inputs.map((input) => new Option(describe(input))));
  select.selectedIndex = inputs.findIndex((input) => isSame(input, target));
  select.addEventListener("change", () => {
    const input = inputs[select.selectedIndex];
    parameter.targets[index] = targetFor(input, parameter);
    if (index === 0 && typeOf(parameter) !== "file") takeValue(parameter, input);
    else suitStep(parameter, input);
    drawParameters();
  });

  const convert = target.convert;
  const usesFps = parameters.some((other) => other.kind === "fps"); // which then sets the rate
  row.querySelector(".frames").hidden = convert?.to !== "frames" || usesFps;
  row.querySelector(".uses-fps").hidden = convert?.to !== "frames" || !usesFps;
  if (convert?.to === "frames" && !usesFps) {
    const fps = row.querySelector(".fps");
    fps.required = true;
    fps.value = convert.fps;
    fps.addEventListener("input", () => (convert.fps = readValue(fps)));
  }

  const remove = row.querySelector("button");
  remove.hidden = parameter.targets.length === 1;
  remove.addEventListener("click", () => {
    parameter.targets.splice(index, 1);
    drawParameters();
  });
  return row;
}

/** What can still be added: shared parameters first, then this template's own settings. */
function drawChoices() {
  const missing = options.kinds
    .filter((kind) => !parameters.some((parameter) => parameter.kind === kind.name))
    .map((kind) => ({ kind: kind.name, inputs: candidatesFor({ kind: kind.name, targets: [] }).filter((i) => !isUsed(i)) }))
    .filter(({ inputs }) => inputs.length);
  const own = options.inputs.filter((input) => !isUsed(input) && input.type !== "file");
  const choices = [
    ...missing.map(({ kind, inputs }) => ({ text: kind, group: "Shared parameters", kind, input: inputs[0] })),
    ...own.map((input) => ({ text: describe(input), group: "Settings of this template (extra)", kind: null, input })),
  ];
  const select = $("add-choice");
  const groups = Object.entries(Object.groupBy(choices, (choice) => choice.group)).map(([label, members]) => {
    const group = document.createElement("optgroup");
    group.label = label;
    group.append(...members.map((choice) => new Option(choice.text, choices.indexOf(choice))));
    return group;
  });
  select.replaceChildren(...groups);
  $("add").hidden = !choices.length;
  $("add-parameter").onclick = () => {
    const { kind, input } = choices[select.value];
    const parameter = { name: kind ?? newName(input.input), kind, minimum: null, maximum: null, step: null, hidden: false, targets: [] };
    parameter.targets.push(targetFor(input, parameter));
    if (input.type === "file") parameter.default = null;
    else takeValue(parameter, input);
    parameters.push(parameter);
    drawParameters();
    $("parameters").lastElementChild.querySelector(".name").focus();
  };
}

function newName(text) {
  const base = text.toLowerCase().replace(/[^a-z0-9]+/g, "_").replace(/^[^a-z]+/, "") || "setting";
  const taken = new Set([...options.kinds.map((kind) => kind.name), ...parameters.map((parameter) => parameter.name)]);
  let name = base;
  for (let number = 2; taken.has(name); number++) name = `${base}_${number}`;
  return name;
}

function kindOf(parameter) {
  return options.kinds.find((kind) => kind.name === parameter.kind);
}

function typeOf(parameter) {
  if (parameter.kind) return kindOf(parameter).type;
  return inputOf(parameter.targets[0])?.type;
}

function choicesFor(parameter) {
  return inputOf(parameter.targets[0])?.choices ?? [];
}

function candidatesFor(parameter) {
  const type = typeOf(parameter);
  if (type === "file") return options.inputs.filter((input) => input.accepts === kindOf(parameter).accepts);
  return options.inputs.filter((input) => input.type === type || (type === "number" && input.type === "integer"));
}

function targetFor(input, parameter) {
  const target = { node: input.node, input: input.input };
  if (typeOf({ ...parameter, targets: [target] }) === "number" && input.type === "integer") {
    target.convert = parameter.kind === "duration" && input.frames ? { ...input.frames } : { to: "integer" };
  }
  return target;
}

/** Starts from the template's own value, and from the step its node needs. */
function takeValue(parameter, input) {
  parameter.default = currentValue(parameter.targets[0], input);
  parameter.step = null;
  suitStep(parameter, input);
}

/** Makes the step suit another input too. */
function suitStep(parameter, input) {
  if (!canHaveStep(parameter) || !input.step) return;
  let step = input.step;
  while (step % (parameter.step ?? 1)) step += input.step;
  parameter.step = step;
}

function canHaveStep(parameter) {
  return typeOf(parameter) === "integer" && parameter.kind !== "seed";
}

function currentValue(target, input) {
  if (target.convert?.to !== "frames") return input.value;
  return Math.round((input.value / target.convert.fps) * 100) / 100;
}

function inputOf(target) {
  return options.inputs.find((input) => isSame(input, target));
}

function isSame(input, target) {
  return input.node === target.node && input.input === target.input;
}

function isUsed(input) {
  return parameters.some((parameter) => parameter.targets.some((target) => isSame(input, target)));
}

function describe(input) {
  const value = String(input.value);
  return `${input.title} (node ${input.node}), ${input.input}: ${value.length > 40 ? `${value.slice(0, 40)}...` : value}`;
}

function checkbox(checked, value = "") {
  const box = document.createElement("input");
  box.type = "checkbox";
  box.checked = checked;
  box.value = value;
  return box;
}
