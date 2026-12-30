// Shows whether a template suits the user's GPU.

import { formatSize } from "./format.js";

const LEVELS = { fits: "Fits your GPU", slow: "Slow on your GPU", blocked: "Blocked for your GPU", unknown: "Size unknown", works: "Works here" };

export function showFit(element, fit) {
  const time = fit.run_seconds === null ? "" : `, ${formatTime(fit.run_seconds)}`;
  const allowed = fit.level === "blocked" && fit.overridden ? ", allowed by you" : "";
  element.dataset.level = fit.level;
  element.querySelector("summary").textContent = LEVELS[fit.level] + time + allowed;
  element.querySelector(".reason").textContent = fit.reason;
  element.querySelector(".numbers").textContent = numbers(fit);
}

export function describeMachine(machine) {
  if (!machine) return "This computer's memory could not be read.";
  if (!machine.gpu) return `No GPU found, ${formatSize(machine.ram_bytes)} of RAM`;
  const ram = machine.ram_bytes ? `, ${formatSize(machine.ram_bytes)} of RAM` : "";
  return `${machine.gpu}, ${formatSize(machine.vram_bytes)} of memory${ram}`;
}

function numbers({ largest, machine, fits_up_to, slow_up_to }) {
  const parts = [];
  if (largest) parts.push(`Largest model: ${formatSize(largest.bytes)}.`);
  if (machine) parts.push(`This computer: fits up to ${formatSize(fits_up_to)}, slow up to ${formatSize(slow_up_to)}.`);
  return parts.join(" ");
}

function formatTime(seconds) {
  const whole = Math.round(seconds);
  return whole < 60 ? `${seconds.toFixed(1)} seconds` : `${Math.floor(whole / 60)} min ${whole % 60} s`;
}
