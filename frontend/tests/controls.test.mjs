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
      document.body.innerHTML = `<details class="preference-controls" open><summary>Personalisierung</summary>
        <label><input type="checkbox"> Bewertungen für die Sortierung verwenden</label></details>
        <label class="compact-results small"><input type="checkbox"> Gleiche Titel auch über Firmen hinweg bündeln</label>`;
      for (const input of document.querySelectorAll("input")) {
        const style = window.getComputedStyle(input);
        assert.equal(style.width, "18px");
        assert.equal(style.height, "18px");
        assert.equal(window.getComputedStyle(input.parentElement).display, "inline-flex");
        input.parentElement.click();
        assert.equal(input.checked, true);
      }
    } finally {
      await window.happyDOM.close();
    }
  });
}
