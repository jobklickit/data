import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { Window } from "happy-dom";

const css = readFileSync(new URL("../src/app.css", import.meta.url), "utf8");

for (const width of [320, 390, 1280]) {
  test(`search checkboxes stay beside their labels at ${width}px`, async () => {
    const window = new Window({ width });
    const document = window.document;
    try {
      document.head.innerHTML = `<style>${css}</style>`;
      document.body.innerHTML = `<label class="sort-switch">Bewertungen für die Sortierung nutzen<input type="checkbox" role="switch" class="switch"></label>
        <label class="compact-results">Gleiche Stellen auch über Firmen hinweg bündeln<input type="checkbox" role="switch" class="switch"></label>`;
      for (const input of document.querySelectorAll("input")) {
        const style = window.getComputedStyle(input);
        const sw = input.classList.contains("switch");
        assert.equal(style.width, sw ? "50px" : "18px");
        assert.equal(style.height, sw ? "30px" : "18px");
        assert.equal(window.getComputedStyle(input.parentElement).display, "flex");
        input.parentElement.click();
        assert.equal(input.checked, true);
      }
    } finally {
      await window.happyDOM.close();
    }
  });
}
